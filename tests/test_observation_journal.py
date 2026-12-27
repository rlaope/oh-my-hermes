from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from _local_package import load_local_package

load_local_package()

from omh.paths import resolve_paths  # noqa: E402
from omh.workflows.observation_journal import (  # noqa: E402
    CANONICAL_OBSERVATION_EVENTS,
    append_observation_event,
    build_observation_event,
    merge_lifecycle_projection,
    project_run_lifecycle,
    read_observation_events,
)


class ObservationJournalUnitStatusTests(unittest.TestCase):
    def test_unit_verification_event_folds_without_overloading_run_verification(self) -> None:
        event = build_observation_event(
            {
                "target_type": "run",
                "target_id": "run-core",
                "run_id": "run-core",
                "event": "unit_verification_observed",
                "status": "observed",
                "worker_ref": "core",
                "summary": "dispatcher observed unit verification",
            }
        )

        projection = project_run_lifecycle([event], run_id="run-core")

        self.assertIn("unit_verification_observed", CANONICAL_OBSERVATION_EVENTS)
        self.assertTrue(projection["unit_verification_observed"])
        self.assertFalse(projection["verification_observed"])

    def test_unit_result_failure_receipts_are_canonical_but_not_lifecycle_rungs(self) -> None:
        for event_name in ("unit_result_missing", "unit_result_invalid"):
            with self.subTest(event=event_name):
                event = build_observation_event(
                    {
                        "target_type": "run",
                        "target_id": "run-core",
                        "run_id": "run-core",
                        "event": event_name,
                        "status": "observed",
                        "worker_ref": "core",
                        "summary": f"sidecar receipt: {event_name}",
                    }
                )
                projection = project_run_lifecycle([event], run_id="run-core")

                self.assertIn(event_name, CANONICAL_OBSERVATION_EVENTS)
                self.assertFalse(projection["execution_observed"])
                self.assertFalse(projection["unit_verification_observed"])
                self.assertEqual(projection["observation_status"], "unknown")

    def test_merge_lifecycle_projection_preserves_legacy_run_verification(self) -> None:
        merged = merge_lifecycle_projection(
            {"verification_observed": True, "observation_status": "verification_observed"},
            project_run_lifecycle([], run_id="run-core"),
        )

        self.assertTrue(merged["verification_observed"])
        self.assertFalse(merged["unit_verification_observed"])
        self.assertEqual(merged["observation_status"], "verification_observed")


DONE = ("worker_dispatch", "worker_result", "verification")


class OneFoldTests(unittest.TestCase):
    """What the journal accepts and what it shows come from one reading of its lines."""

    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = resolve_paths(Path(tmp.name) / ".omh", Path(tmp.name) / ".hermes")

    def _record(self, run_id: str, *lines: str) -> dict[str, object]:
        """Append `event` or `event:status` lines and return how the run reads after them."""
        for line in lines:
            event, _, status = line.partition(":")
            append_observation_event(self.paths, {"run_id": run_id, "event": event, "status": status or "observed"})
        return project_run_lifecycle(read_observation_events(self.paths, run_id=run_id), run_id=run_id)

    def _assert_refused(self, run_id: str, event: str, missing: str) -> None:
        with self.assertRaises(ValueError) as caught:
            self._record(run_id, event)
        self.assertEqual(str(caught.exception), missing)

    def test_a_retried_and_merged_run_does_not_read_failed(self) -> None:
        retried = self._record("run", "worker_dispatch", "worker_result:failed", "worker_dispatch", "worker_result")
        self.assertEqual((retried["failed"], retried["observation_status"]), (False, "execution_observed"))

        merged = self._record("run", "verification", "review", "ci", "merge_readiness", "merge")
        self.assertEqual((merged["failed"], merged["observation_status"]), (False, "merge_observed"))

    def test_a_merge_gate_needs_the_latest_check_to_pass(self) -> None:
        shown = self._record("run", *DONE, "review", "ci", "ci:failed", "verification:failed")
        self.assertEqual((shown["verification_observed"], shown["ci_observed"], shown["failed"]), (False, False, True))
        self._assert_refused(
            "run", "merge_readiness",
            "merge_gate_observed requires verification_result_observed, review_result_observed, and ci_result_observed",
        )

        # The check passes again. The review and the CI before the failure do not come back with it.
        self._record("run", "verification")
        self._assert_refused("run", "merge_readiness", "merge_gate_observed requires review_result_observed and ci_result_observed")
        self.assertTrue(self._record("run", "review", "ci", "merge_readiness", "merge")["merge_observed"])

    def test_a_gate_does_not_outlive_a_failure_before_the_merge(self) -> None:
        self._record("run", *DONE, "ci", "merge_readiness", "ci:failed")
        self._assert_refused("run", "merge", "merge_observed requires ci_result_observed and merge_gate_observed")

    def test_a_stop_after_a_merge_does_not_make_the_run_failed(self) -> None:
        for index, late in enumerate((
            ("worker_dispatch",), ("worker_dispatch", "worker_result:failed"), ("ci:failed",), ("blocked",), ("cancelled",), ("failed",),
        )):
            with self.subTest(late=late):
                shown = self._record(f"run-{index}", *DONE, "ci", "merge_readiness", "merge", *late)
                self.assertEqual(shown["observation_status"], "merge_observed")
                self.assertTrue(shown["execution_observed"] and shown["ci_observed"])
                self.assertFalse(shown["blocked"] or shown["failed"] or shown["cancelled"])

    def test_a_failed_ci_or_review_has_to_pass_again_before_a_merge(self) -> None:
        between = {"failed verification": ("verification:failed", "verification"), "new dispatch": DONE}
        for gate in ("ci", "review"):
            for name, lines in between.items():
                with self.subTest(gate=gate, between=name):
                    run_id = f"{gate}-{name.replace(' ', '-')}"
                    self._record(run_id, *DONE, f"{gate}:failed", *lines)
                    self._assert_refused(run_id, "merge_readiness", f"merge_gate_observed requires {gate}_result_observed")
                    self._assert_refused(
                        run_id, "merge", f"merge_observed requires {gate}_result_observed and merge_gate_observed"
                    )
                    way_through = ("ci",) if gate == "ci" else ("review", "ci")
                    self.assertTrue(self._record(run_id, *way_through, "merge_readiness", "merge")["merge_observed"])

    def test_a_not_observed_line_takes_nothing_back(self) -> None:
        shown = self._record(
            "run", *DONE, "ci", "worker_dispatch:not_observed", "worker_result:not_observed", "ci:not_observed", "blocked:not_observed"
        )
        self.assertEqual((shown["observation_status"], shown["blocked"]), ("ci_observed", False))


if __name__ == "__main__":
    unittest.main()
