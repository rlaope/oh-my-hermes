"""Contract tests for the metadata-only critical-path health projection."""

from __future__ import annotations

from dataclasses import replace
import unittest

import _load_local_omh  # noqa: F401

from omh.runtime.critical_path_health import (  # noqa: E402
    CRITICAL_PATH_HEALTH_SCHEMA_VERSION,
    CriticalPathHealthEvent,
    compare_critical_path_health,
    project_critical_path_health,
)


def _event(
    task_id: str,
    event: str,
    at_ms: int,
    *,
    revision: str = "rev-1",
    dependencies: tuple[str, ...] = (),
    resource_class: str = "cpu",
    phase: str = "execution",
    retry: int = 0,
    terminal_status: str = "",
    reused: bool = False,
    executor: str = "codex",
    model: str = "model-1",
    environment: str = "env-1",
) -> CriticalPathHealthEvent:
    return CriticalPathHealthEvent(
        task_id=task_id,
        event=event,
        at_ms=at_ms,
        revision=revision,
        executor=executor,
        model=model,
        environment=environment,
        dependencies=dependencies,
        resource_class=resource_class,
        phase=phase,
        retry=retry,
        terminal_status=terminal_status,
        reused=reused,
    )


def _span(
    task_id: str,
    queued_at_ms: int,
    started_at_ms: int,
    finished_at_ms: int,
    terminal_status: str = "succeeded",
    **kwargs: object,
) -> tuple[CriticalPathHealthEvent, ...]:
    return (
        _event(task_id, "queued", queued_at_ms, **kwargs),
        _event(task_id, "started", started_at_ms, **kwargs),
        _event(task_id, "finished", finished_at_ms, terminal_status=terminal_status, **kwargs),
    )


class CriticalPathMetricTests(unittest.TestCase):
    def test_diamond_counts_shared_work_once_and_attributes_phase_and_resource(self) -> None:
        events = (
            *_span("a", 0, 0, 100, phase="plan", resource_class="io"),
            *_span("b", 100, 100, 300, dependencies=("a",), resource_class="cpu"),
            *_span("c", 100, 100, 400, dependencies=("a",), resource_class="gpu"),
            *_span("d", 400, 400, 500, dependencies=("b", "c"), phase="cleanup", resource_class="io"),
        )

        projection = project_critical_path_health(events)

        self.assertEqual(projection.schema_version, CRITICAL_PATH_HEALTH_SCHEMA_VERSION)
        self.assertEqual(projection.evidence_gaps, ())
        self.assertEqual(
            projection.metrics.to_dict(),
            {
                "wall_clock_ms": 500,
                "active_ms": 700,
                "queue_ms": 0,
                "critical_path_ms": 500,
                "peak_concurrency": 2,
                "overlap_savings_ms": 200,
                "repeated_cost_ms": 0,
                "stale_count": 0,
                "cleanup_tail_ms": 100,
                "reused_task_count": 0,
            },
        )
        self.assertEqual(projection.phase_attribution[0].to_dict(), {"name": "cleanup", "active_ms": 100, "queue_ms": 0, "repeated_cost_ms": 0, "task_count": 1})
        self.assertEqual(projection.resource_attribution[1].to_dict(), {"name": "gpu", "active_ms": 300, "queue_ms": 0, "repeated_cost_ms": 0, "task_count": 1})

    def test_serial_work_has_zero_overlap_and_retries_and_reuse_are_counted(self) -> None:
        events = (
            *_span("a", 0, 0, 100),
            *_span("b", 100, 100, 300, dependencies=("a",)),
            *_span("b", 300, 300, 350, dependencies=("a",), retry=1),
            *_span("c", 350, 350, 350, dependencies=("b",), reused=True),
            *_span("d", 350, 350, 400, dependencies=("c",), terminal_status="stale"),
        )

        projection = project_critical_path_health(events)

        self.assertEqual(projection.evidence_gaps, ())
        self.assertEqual(projection.metrics.to_dict()["overlap_savings_ms"], 0)
        self.assertEqual(projection.metrics.to_dict()["repeated_cost_ms"], 50)
        self.assertEqual(projection.metrics.to_dict()["reused_task_count"], 1)
        self.assertEqual(projection.metrics.to_dict()["stale_count"], 1)


    def test_sequential_retries_keep_the_path_within_the_wall_clock(self) -> None:
        for retry_start in (100, 110):
            with self.subTest(retry_start=retry_start):
                projection = project_critical_path_health(
                    (
                        *_span("a", 0, 0, 100, "failed"),
                        *_span("a", 100, retry_start, 120, retry=1),
                        *_span("b", 0, 10, 90),
                    )
                )
                self.assertEqual(projection.evidence_gaps, ())
                self.assertEqual(projection.metrics.wall_clock_ms, 120)
                self.assertEqual(projection.metrics.critical_path_ms, 220 - retry_start)
                self.assertEqual(projection.metrics.peak_concurrency, 2)

    def test_cleanup_tail_is_never_negative(self) -> None:
        for other_finish, expected_tail in ((100, 0), (30, 0), (20, 10)):
            with self.subTest(other_finish=other_finish):
                projection = project_critical_path_health(
                    (
                        *_span("short", 0, 0, 10),
                        *_span("short-clean", 10, 10, 30, phase="cleanup", dependencies=("short",)),
                        *_span("long", 0, 0, other_finish),
                    )
                )
                self.assertEqual(projection.evidence_gaps, ())
                self.assertEqual(projection.metrics.cleanup_tail_ms, expected_tail)


class CriticalPathEvidenceGapTests(unittest.TestCase):
    def test_overlapping_retries_of_one_task_are_a_gap(self) -> None:
        cases = {
            "partial": (*_span("a", 0, 0, 100, "failed"), *_span("a", 10, 10, 120, retry=1)),
            "nested": (*_span("a", 0, 0, 100, "failed"), *_span("a", 10, 10, 50, retry=1)),
            "third attempt": (
                *_span("a", 0, 0, 100, "failed"),
                *_span("a", 100, 100, 200, "failed", retry=1),
                *_span("a", 199, 199, 220, retry=2),
            ),
        }
        for name, events in cases.items():
            with self.subTest(name=name):
                projection = project_critical_path_health(tuple(sorted(events, key=lambda event: event.at_ms)))
                self.assertIsNone(projection.metrics)
                self.assertEqual(projection.phase_attribution, ())
                self.assertEqual([gap.to_dict() for gap in projection.evidence_gaps], [{"task_id": "a", "code": "overlapping_retry"}])

    def test_metadata_that_changes_within_one_attempt_is_a_gap(self) -> None:
        for position in range(3):
            for change in ({"dependencies": ("missing",)}, {"resource_class": "gpu"}, {"phase": "review"}):
                with self.subTest(position=position, change=change):
                    events = list(_span("a", 0, 5, 100))
                    events[position] = replace(events[position], **change)
                    projection = project_critical_path_health(events)
                    self.assertIsNone(projection.metrics)
                    self.assertIn("attempt_metadata_mismatch", [gap.code for gap in projection.evidence_gaps])

        withdrawn = list(_span("a", 0, 5, 100, reused=True))
        withdrawn[2] = replace(withdrawn[2], reused=False)
        self.assertIsNone(project_critical_path_health(withdrawn).metrics)

    def test_equivalent_attempt_metadata_is_not_a_gap(self) -> None:
        upstream = (*_span("a", 0, 0, 10), *_span("b", 0, 0, 10))
        events = list(_span("c", 10, 10, 20, dependencies=("a", "b")))
        # Dependency order carries no meaning, and the emitter sets reuse only on finish.
        events[1] = replace(events[1], dependencies=("b", "a"))
        events[2] = replace(events[2], reused=True)
        projection = project_critical_path_health((*upstream, *events))
        self.assertEqual(projection.evidence_gaps, ())
        self.assertEqual(projection.metrics.reused_task_count, 1)

    def test_adversarial_lifecycles_are_gaps_not_normalized_metrics(self) -> None:
        cases = {
            "cycle": (*_span("a", 0, 0, 1, dependencies=("b",)), *_span("b", 1, 1, 2, dependencies=("a",))),
            "invalid_event_order": (_event("a", "started", 0), _event("a", "queued", 1), _event("a", "finished", 2, terminal_status="succeeded")),
            "missing_terminal": (_event("a", "queued", 0), _event("a", "started", 1)),
            "duplicate_terminal": (*_span("a", 0, 0, 1), _event("a", "finished", 2, terminal_status="succeeded")),
            "revision_mismatch": (_event("a", "queued", 0, revision="rev-1"), _event("a", "started", 1, revision="rev-2"), _event("a", "finished", 2, revision="rev-2", terminal_status="succeeded")),
        }
        for expected_gap, events in cases.items():
            with self.subTest(expected_gap=expected_gap):
                projection = project_critical_path_health(events)
                self.assertIsNone(projection.metrics)
                self.assertIn(expected_gap, tuple(gap.code for gap in projection.evidence_gaps))


class CriticalPathComparisonAndPrivacyTests(unittest.TestCase):
    def test_comparison_requires_the_same_task_revision_and_execution_identity(self) -> None:
        baseline = project_critical_path_health(_span("a", 0, 0, 10))
        candidate = project_critical_path_health(_span("a", 0, 0, 11))
        comparison = compare_critical_path_health(baseline, candidate)
        self.assertEqual(comparison["wall_clock_delta_ms"], 1)

        for replacement in (
            _span("b", 0, 0, 11),
            _span("a", 0, 0, 11, revision="rev-2"),
            _span("a", 0, 0, 11, executor="claude-code"),
            _span("a", 0, 0, 11, model="model-2"),
            _span("a", 0, 0, 11, environment="env-2"),
        ):
            with self.subTest(replacement=replacement[0].task_id):
                with self.assertRaisesRegex(ValueError, "incompatible"):
                    compare_critical_path_health(baseline, project_critical_path_health(replacement))

    def test_events_reject_private_or_payload_shaped_metadata(self) -> None:
        aws_access_key = "AKIA" + "IOSFODNN7EXAMPLE"
        for forbidden in (
            "command",
            "output",
            "source",
            "prompt",
            "credential",
            "private",
            "payload",
            aws_access_key,
        ):
            with self.subTest(forbidden=forbidden):
                with self.assertRaisesRegex(ValueError, "metadata"):
                    _event(f"task-{forbidden}", "queued", 0)

        safe = _event("task-a", "queued", 0)
        with self.assertRaisesRegex(ValueError, "privacy"):
            replace(safe, privacy="raw_payload")


if __name__ == "__main__":
    unittest.main()
