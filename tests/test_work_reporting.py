from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from _assertions import assert_contains, assert_excludes, assert_fields
from _local_package import load_local_package

load_local_package()
from omh.external_effect_receipts import read_external_effect_receipts
from omh.paths import resolve_paths
from omh.surfaces.work_artifact_copy import (
    WORK_ARTIFACT_COPY_MANIFEST_SCHEMA_VERSION,
    build_work_artifact_copy_manifest,
    select_work_artifact,
)
from omh.wrapper.briefing import build_coding_briefing
from omh.work_reporting import (
    build_background_completion_report,
    build_markdown_export,
    build_work_observation_summary,
    build_work_observation_summary_from_status,
    format_check_rollup,
    render_status_report,
    render_blocker_report,
    render_completion_report,
    render_progress_report,
    validate_markdown_export,
    validate_work_observation_summary,
)


class CheckRollupCitationHonestyMixin:
    """A check row may print no link, and may not imply a citation it lacks.

    Check rows are scraped from an executor's `gh pr checks` transcript. Nothing
    observed them, so no receipt exists for them: rendering a raw URL breaks
    AC3, and rendering a `ref-<digest>` handle under a receipt-sounding name
    claims a citation `omh runtime receipts` would never list.
    """

    def assertNoLinkOrFakeCitation(self, rendered: str) -> None:
        assert_excludes(self, rendered, "https://", "http://")
        self.assertNotIn("receipt", rendered.casefold())
        self.assertNotRegex(rendered, r"\bref-[0-9a-f]{6,}")


class WorkReportingTests(CheckRollupCitationHonestyMixin, unittest.TestCase):
    def test_plain_text_reports_are_default_and_not_json_or_code_fences(self) -> None:
        summary = build_work_observation_summary(
            work_id="run-123",
            title="Observation reporting vertical slice",
            report_kind="progress",
            status="in_progress",
            workflow="ultragoal",
            harness="goal-execution",
            source_message="private user request with token-secret-123",
            progress_events=[
                {
                    "event_type": "workflow_started",
                    "status": "running",
                    "summary": "Implementation is underway and scoped to reporting contracts.",
                    "evidence_refs": ["tests/test_work_reporting.py"],
                }
            ],
            next_action="run_targeted_tests",
        )

        progress = render_progress_report(summary)
        completion = render_completion_report({**summary, "report_kind": "completion", "status": "completed"})

        self.assertEqual(validate_work_observation_summary(summary), [])
        self.assertEqual(summary["user_report"]["default_format"], "plain_text")
        self.assertFalse(summary["user_report"]["json_default"])
        self.assertFalse(summary["user_report"]["code_block_default"])
        status_report = render_status_report(summary)

        for rendered in (progress, completion, status_report):
            assert_excludes(self, rendered, "```", "{", "}", "schema_version", "token-secret-123")

    def test_structured_summary_is_metadata_only_with_evidence_boundaries(self) -> None:
        secret_message = "ship the reporting feature with private-token-456"
        summary = build_work_observation_summary(
            work_id="runtime:abc",
            title="Runtime observation",
            report_kind="completion",
            status="completed",
            workflow="agent-ops-review",
            harness="agent-ops-review",
            source_message=secret_message,
            evidence_refs=["runtime/run.json", "runtime/runtime_observations.jsonl"],
            prepared_refs=["coding_runtime_handoff/v1:runtime:abc"],
            observed_events=[
                {"event_type": "worker_result", "status": "observed", "evidence_refs": ["runtime/runtime_observations.jsonl"]},
                {"event_type": "verification", "status": "observed", "evidence_refs": ["pytest"]},
            ],
        )

        serialized = json.dumps(summary, sort_keys=True)

        self.assertEqual(validate_work_observation_summary(summary), [])
        self.assertEqual(summary["schema_version"], "work_observation_summary/v1")
        self.assertTrue(summary["privacy"]["metadata_only"])
        self.assertFalse(summary["privacy"]["raw_prompt_stored"])
        self.assertFalse(summary["privacy"]["raw_logs_stored"])
        self.assertEqual(summary["source"]["message_length"], len(secret_message))
        self.assertRegex(summary["source"]["message_sha256"], r"^[0-9a-f]{64}$")
        self.assertIn("prepared_not_observed", summary["evidence_boundary"]["not_evidence_until_observed"])
        self.assertIn("review", summary["evidence_boundary"]["not_evidence_until_observed"])
        self.assertIn("runtime/run.json", summary["observations"]["evidence_refs"])
        self.assertNotIn(secret_message, serialized)
        assert_excludes(self, serialized, "private-token-456", "source_message")

        mutated = json.loads(json.dumps(summary))
        mutated["source"]["raw_message_stored"] = True
        self.assertIn("source raw message must not be stored", validate_work_observation_summary(mutated))

    def test_markdown_export_is_opt_in_secondary_wiki_shape(self) -> None:
        summary = build_work_observation_summary(
            work_id="run-456",
            title="Progress package",
            report_kind="progress",
            status="blocked",
            blockers=["CI evidence has not been observed."],
            evidence_refs=["runtime/ci.json"],
            next_action="record_ci_evidence",
        )

        self.assertNotIn("markdown", summary)
        self.assertEqual(summary["exports"]["markdown"]["default"], False)
        self.assertEqual(summary["exports"]["markdown"]["intended_surface"], "wiki_or_markdown")

        export = build_markdown_export(summary)
        markdown = export["markdown"]

        self.assertEqual(export["schema_version"], "work_report_markdown_export/v1")
        self.assertEqual(validate_markdown_export(export), [])
        self.assertEqual(export["export_mode"], "opt_in")
        self.assertIn("# Progress package", markdown)
        self.assertIn("## Evidence", markdown)
        self.assertIn("runtime/ci.json", markdown)
        assert_excludes(self, markdown, "```", "schema_version")

    def test_learning_hints_are_bounded_and_sanitized(self) -> None:
        long_note = "```raw``` " + "A" * 400
        summary = build_work_observation_summary(
            work_id="run-learning",
            title="Learning candidate",
            report_kind="completion",
            status="completed",
            workflow="workflow-learning",
            harness="workflow-learning",
            learning_candidate=True,
            learning_notes=long_note,
            evidence_refs=[f"evidence-{index}" for index in range(20)],
        )

        learning = summary["learning"]

        self.assertTrue(learning["candidate"])
        self.assertLessEqual(len(learning["notes"]), 180)
        self.assertNotIn("```", learning["notes"])
        self.assertEqual(len(learning["evidence_refs"]), 8)
        self.assertEqual(learning["omitted"]["evidence_ref_count"], 12)
        self.assertFalse(learning["raw_logs_included"])
        self.assertFalse(learning["raw_prompt_included"])
        self.assertEqual(validate_work_observation_summary(summary), [])

    def test_status_integration_keeps_prepared_boundaries_plain(self) -> None:
        status_payload = {
            "schema_version": "delegated_coding_status/v1",
            "run_id": "run-prepared",
            "prepared": {
                "workflow": "plan",
                "harness": "coding-handling",
                "status": "prepared_not_observed",
                "executor_target": "codex",
            },
            "execution": {"observed": False, "status": "not_observed", "evidence_refs": []},
            "verification": {"observed": False, "expected": ["pytest"]},
            "review": {"required": True, "status": "not_observed", "evidence_refs": []},
            "ci": {"status": "not_observed", "evidence_refs": []},
            "merge": {"status": "not_observed", "evidence_refs": []},
            "runtime_observation": {
                "observed_events": [],
                "missing_events": ["worker_result", "verification", "review", "ci", "merge"],
            },
            "next_action": "dispatch_to_executor",
            "safe_summary": "Coding handoff is prepared, but execution is not observed.",
        }

        summary = build_work_observation_summary_from_status(status_payload, report_kind="progress")
        rendered = render_blocker_report({**summary, "report_kind": "blocker", "status": "blocked"})

        self.assertEqual(validate_work_observation_summary(summary), [])
        self.assertEqual(summary["status"], "prepared_not_observed")
        self.assertEqual(summary["observations"]["prepared_refs"], ["delegated_coding_status/v1:run-prepared"])
        self.assertIn("not observed", rendered.lower())
        self.assertIn("dispatch_to_executor", summary["next_action"])
        self.assertIn("execution", summary["evidence_boundary"]["not_evidence_until_observed"])
        assert_excludes(self, rendered, "```", "{")

    def test_status_projection_advances_after_dispatch_even_if_prepared_status_remains(self) -> None:
        status_payload = {
            "schema_version": "delegated_coding_status/v1",
            "run_id": "run-dispatched",
            "prepared": {
                "workflow": "plan",
                "harness": "coding-handling",
                "status": "prepared_not_observed",
                "executor_target": "codex",
            },
            "wrapper": {"prompt_dispatched": True, "completion_status": "started"},
            "execution": {"observed": False, "status": "not_observed", "evidence_refs": []},
            "verification": {"observed": False, "status": "not_observed", "satisfied": False, "expected": ["pytest"]},
            "review": {"required": False, "observed": True, "status": "not_required", "satisfied": True, "evidence_refs": []},
            "ci": {"required": False, "observed": True, "status": "not_required", "satisfied": True, "evidence_refs": []},
            "merge": {"required": False, "observed": True, "status": "not_required", "satisfied": True, "evidence_refs": []},
            "next_action": "wait_for_executor_evidence",
            "lifecycle_status": "dispatched",
            "safe_summary": "A codex coding handoff was dispatched, but executor completion is not observed yet.",
        }

        summary = build_work_observation_summary_from_status(status_payload, report_kind="progress")
        rendered = render_progress_report(summary)

        self.assertEqual(validate_work_observation_summary(summary), [])
        self.assertEqual(summary["status"], "in_progress")
        self.assertIn("in progress", rendered)
        self.assertNotIn("prepared but not observed", rendered)
        self.assertIn("execution", summary["evidence_boundary"]["not_evidence_until_observed"])

    def test_status_projection_advances_after_executor_result_even_if_prepared_status_remains(self) -> None:
        status_payload = {
            "schema_version": "delegated_coding_status/v1",
            "run_id": "run-awaiting-verification",
            "prepared": {
                "workflow": "plan",
                "harness": "coding-handling",
                "status": "prepared_not_observed",
                "executor_target": "codex",
            },
            "wrapper": {"prompt_dispatched": True, "completion_status": "started"},
            "execution": {"observed": True, "status": "completed", "evidence_refs": ["executor-result.json"]},
            "verification": {"observed": False, "status": "not_observed", "satisfied": False, "expected": ["pytest"]},
            "review": {"required": False, "observed": True, "status": "not_required", "satisfied": True, "evidence_refs": []},
            "ci": {"required": False, "observed": True, "status": "not_required", "satisfied": True, "evidence_refs": []},
            "merge": {"required": False, "observed": True, "status": "not_required", "satisfied": True, "evidence_refs": []},
            "next_action": "record_verification_evidence",
            "lifecycle_status": "awaiting_verification",
            "safe_summary": "The codex executor is observed as completed, but verification evidence is not observed yet.",
        }

        summary = build_work_observation_summary_from_status(status_payload, report_kind="progress")
        rendered = render_progress_report(summary)

        self.assertEqual(validate_work_observation_summary(summary), [])
        self.assertEqual(summary["status"], "in_progress")
        self.assertEqual(summary["observations"]["evidence_refs"], ["executor-result.json"])
        assert_contains(self, rendered, "in progress", "executor-result.json")
        self.assertNotIn("prepared but not observed", rendered)

    def test_status_projection_does_not_complete_or_render_unobserved_refs(self) -> None:
        status_payload = {
            "schema_version": "delegated_coding_status/v1",
            "run_id": "run-overclaim",
            "prepared": {
                "workflow": "plan",
                "harness": "coding-handling",
                "status": "prepared_not_observed",
                "executor_target": "codex",
            },
            "execution": {"observed": False, "status": "not_observed", "evidence_refs": ["unobserved-exec.log"]},
            "verification": {"observed": False, "expected": ["pytest"]},
            "review": {"required": True, "observed": False, "status": "pending", "evidence_refs": ["pending-review.md"]},
            "ci": {"required": True, "observed": False, "status": "pending", "evidence_refs": ["pending-ci"]},
            "merge": {"required": True, "observed": False, "status": "not_observed", "evidence_refs": ["pending-merge"]},
            "next_action": "report_completion_with_evidence",
            "lifecycle_status": "reportable",
            "safe_summary": "Terminal labels are inconsistent with observed evidence.",
        }

        summary = build_work_observation_summary_from_status(status_payload, report_kind="completion")
        rendered = render_completion_report(summary)

        self.assertEqual(validate_work_observation_summary(summary), [])
        self.assertEqual(summary["status"], "prepared_not_observed")
        self.assertEqual(summary["observations"]["evidence_refs"], [])
        self.assertIn("Completion is not observed yet", rendered)
        assert_excludes(self, rendered, "Completed:", "unobserved-exec.log", "pending-review.md", "pending-ci")

    def test_status_projection_completes_only_with_observed_stage_evidence(self) -> None:
        status_payload = {
            "schema_version": "delegated_coding_status/v1",
            "run_id": "run-complete",
            "prepared": {
                "workflow": "plan",
                "harness": "coding-handling",
                "status": "prepared_not_observed",
                "executor_target": "codex",
            },
            "execution": {"observed": True, "status": "completed", "evidence_refs": ["executor-result.json"]},
            "verification": {"observed": True, "status": "passed", "satisfied": True, "expected": ["pytest"]},
            "review": {"required": False, "observed": True, "status": "not_required", "satisfied": True, "evidence_refs": []},
            "ci": {"required": False, "observed": True, "status": "not_required", "satisfied": True, "evidence_refs": []},
            "merge": {"required": False, "observed": True, "status": "not_required", "satisfied": True, "evidence_refs": []},
            "next_action": "report_completion_with_evidence",
            "lifecycle_status": "reportable",
        }

        summary = build_work_observation_summary_from_status(status_payload, report_kind="completion")
        rendered = render_completion_report(summary)

        self.assertEqual(summary["status"], "completed")
        self.assertEqual(summary["observations"]["evidence_refs"], ["executor-result.json"])
        assert_contains(self, rendered, "Completed: Work status for run-complete.", "executor-result.json")

    def test_completion_report_does_not_render_default_boundaries_as_active_gaps(self) -> None:
        summary = build_work_observation_summary(
            work_id="run-complete-boundary",
            title="Completed runtime report",
            report_kind="completion",
            status="completed",
            observed_events=[
                {"event_type": "execution", "status": "observed", "evidence_refs": ["executor-result.json"]},
                {"event_type": "verification", "status": "observed", "evidence_refs": ["pytest"]},
            ],
        )

        rendered = render_completion_report(summary)

        self.assertEqual(validate_work_observation_summary(summary), [])
        self.assertIn("execution", summary["evidence_boundary"]["not_evidence_until_observed"])
        self.assertEqual(summary["evidence_boundary"]["active_not_observed_gaps"], [])
        assert_contains(self, rendered, "Completed: Completed runtime report.", "Claim rule:")
        assert_excludes(self, rendered, "Still waiting on observed proof", "prepared_not_observed")

    def test_status_report_renders_only_actual_unobserved_gaps(self) -> None:
        summary = build_work_observation_summary(
            work_id="run-ci-gap",
            title="Runtime report with CI gap",
            report_kind="status",
            status="in_progress",
            observed_events=[
                {"event_type": "execution", "status": "observed", "evidence_refs": ["executor-result.json"]},
                {"event_type": "ci", "status": "not_observed", "evidence_refs": ["ci-placeholder"]},
            ],
            next_action="record_ci_evidence",
        )

        rendered = render_status_report(summary)

        self.assertEqual(validate_work_observation_summary(summary), [])
        self.assertEqual(summary["evidence_boundary"]["active_not_observed_gaps"], ["ci"])
        self.assertIn("Still waiting on observed proof for: ci.", rendered)
        self.assertNotIn("Still waiting on observed proof for: prepared_not_observed", rendered)
        self.assertNotIn("execution, verification, review", rendered)
        self.assertNotIn("ci-placeholder", rendered)

    def test_status_projection_rejects_terminal_completion_when_verification_failed(self) -> None:
        status_payload = {
            "schema_version": "delegated_coding_status/v1",
            "run_id": "run-failed-verification",
            "prepared": {
                "workflow": "plan",
                "harness": "coding-handling",
                "status": "prepared_not_observed",
                "executor_target": "codex",
            },
            "execution": {"observed": True, "status": "completed", "evidence_refs": ["executor-result.json"]},
            "verification": {
                "observed": True,
                "status": "failed",
                "satisfied": False,
                "expected": ["pytest"],
                "evidence_refs": ["pytest-failed"],
            },
            "review": {"required": False, "observed": True, "status": "not_required", "satisfied": True, "evidence_refs": []},
            "ci": {"required": False, "observed": True, "status": "not_required", "satisfied": True, "evidence_refs": []},
            "merge": {"required": False, "observed": True, "status": "not_required", "satisfied": True, "evidence_refs": []},
            "next_action": "report_completion_with_evidence",
            "lifecycle_status": "reportable",
            "safe_summary": "Verification failed after executor completion.",
        }

        summary = build_work_observation_summary_from_status(status_payload, report_kind="completion")
        rendered = render_completion_report(summary)

        self.assertEqual(validate_work_observation_summary(summary), [])
        self.assertEqual(summary["status"], "failed")
        self.assertEqual(summary["observations"]["evidence_refs"], ["executor-result.json", "pytest-failed"])
        assert_contains(self, rendered, "Completion is not observed yet", "pytest-failed")
        self.assertNotIn("Completed:", rendered)

    def test_runtime_observed_start_counts_as_progress_not_prepared_only(self) -> None:
        status_payload = {
            "schema_version": "delegated_coding_status/v1",
            "run_id": "run-runtime-started",
            "prepared": {"status": "prepared_not_observed", "workflow": "team", "harness": "coding"},
            "execution": {"observed": False, "status": "not_observed", "evidence_refs": []},
            "verification": {"observed": False, "status": "not_observed", "evidence_refs": []},
            "runtime_observation": {
                "observed_events": ["runtime_start"],
                "blocked_events": [],
                "failed_events": [],
                "not_observed_events": [],
                "missing_events": ["worker_result", "verification"],
                "latest": {
                    "runtime_start": {
                        "status": "observed",
                        "summary": "runtime started",
                        "evidence_refs": ["runtime/runtime_observations.jsonl#runtime_start"],
                    }
                },
            },
            "next_action": "wait_for_executor_evidence",
            "lifecycle_status": "running",
        }

        summary = build_work_observation_summary_from_status(status_payload, report_kind="progress")
        rendered = render_progress_report(summary)

        self.assertEqual(validate_work_observation_summary(summary), [])
        self.assertEqual(summary["status"], "in_progress")
        self.assertIn("runtime/runtime_observations.jsonl#runtime_start", summary["observations"]["evidence_refs"])
        self.assertIn("runtime/runtime_observations.jsonl#runtime_start", rendered)
        self.assertNotIn("prepared but not observed", rendered)

    def test_runtime_explicit_not_observed_events_remain_active_gaps(self) -> None:
        status_payload = {
            "schema_version": "delegated_coding_status/v1",
            "run_id": "run-runtime-gap",
            "prepared": {"status": "prepared_not_observed", "workflow": "team", "harness": "coding"},
            "runtime_observation": {
                "observed_events": [],
                "blocked_events": [],
                "failed_events": [],
                "not_observed_events": ["runtime_start"],
                "missing_events": ["worktree_creation"],
                "next_action": "record_runtime_observation:runtime_start",
                "latest": {"runtime_start": {"status": "not_observed", "summary": "runtime start not observed"}},
            },
            "next_action": "wait_for_executor_evidence",
            "lifecycle_status": "running",
        }

        summary = build_work_observation_summary_from_status(status_payload, report_kind="status")
        rendered = render_status_report(summary)

        self.assertEqual(validate_work_observation_summary(summary), [])
        self.assertIn("runtime_start", summary["observations"]["not_observed_events"])
        self.assertIn("worktree_creation", summary["observations"]["not_observed_events"])
        assert_contains(self, rendered, "Still waiting on observed proof for", "runtime_start")

    def test_legacy_completed_status_ignores_absent_runtime_missing_ladder(self) -> None:
        status_payload = {
            "schema_version": "delegated_coding_status/v1",
            "run_id": "run-legacy-complete",
            "prepared": {"status": "prepared_not_observed", "workflow": "plan", "harness": "coding"},
            "execution": {"observed": True, "status": "completed", "evidence_refs": ["exec"]},
            "verification": {"observed": True, "status": "passed", "satisfied": True, "evidence_refs": ["pytest"]},
            "runtime_observation": {
                "observed_events": [],
                "blocked_events": [],
                "failed_events": [],
                "not_observed_events": [],
                "missing_events": ["runtime_start", "worktree_creation", "worker_result", "verification"],
                "latest": {},
            },
            "next_action": "report_completion_with_evidence",
            "lifecycle_status": "reportable",
        }

        summary = build_work_observation_summary_from_status(status_payload, report_kind="completion")
        rendered = render_completion_report(summary)

        self.assertEqual(validate_work_observation_summary(summary), [])
        self.assertEqual(summary["status"], "completed")
        self.assertEqual(summary["observations"]["not_observed_events"], [])
        assert_excludes(self, rendered, "runtime_start", "worker_result", "Still waiting on observed proof for")

    def test_runtime_observation_terminal_events_override_in_progress_status(self) -> None:
        for field, event_status, expected_status in (
            ("failed_events", "failed", "failed"),
            ("blocked_events", "blocked", "blocked"),
        ):
            with self.subTest(field=field):
                status_payload = {
                    "schema_version": "delegated_coding_status/v1",
                    "run_id": f"run-runtime-{event_status}",
                    "prepared": {
                        "workflow": "team",
                        "harness": "coding-handling",
                        "status": "prepared_not_observed",
                        "executor_target": "omx-runtime",
                    },
                    "wrapper": {"prompt_dispatched": True, "completion_status": "started"},
                    "execution": {"observed": False, "status": "not_observed", "evidence_refs": []},
                    "verification": {"observed": False, "status": "not_observed", "satisfied": False, "evidence_refs": []},
                    "review": {"required": False, "observed": True, "status": "not_required", "satisfied": True},
                    "ci": {"required": False, "observed": True, "status": "not_required", "satisfied": True},
                    "merge": {"required": False, "observed": True, "status": "not_required", "satisfied": True},
                    "runtime_observation": {
                        "observed_events": [],
                        field: ["worker_result"],
                        "latest": {
                            "worker_result": {
                                "event_type": "worker_result",
                                "status": event_status,
                                "summary": f"worker result is {event_status}",
                                "evidence_refs": [f"runtime/runtime_observations.jsonl#{event_status}"],
                            },
                        },
                    },
                    "next_action": "wait_for_executor_evidence",
                    "lifecycle_status": "running",
                    "safe_summary": f"Runtime observation is {event_status}.",
                }

                summary = build_work_observation_summary_from_status(status_payload, report_kind="status")

                self.assertEqual(validate_work_observation_summary(summary), [])
                self.assertEqual(summary["status"], expected_status)
                self.assertIn(f"runtime/runtime_observations.jsonl#{event_status}", summary["observations"]["evidence_refs"])

    def test_status_projection_preserves_runtime_latest_event_evidence(self) -> None:
        status_payload = {
            "schema_version": "delegated_coding_status/v1",
            "run_id": "run-runtime-latest",
            "prepared": {
                "workflow": "team",
                "harness": "coding-handling",
                "status": "prepared_not_observed",
                "executor_target": "omx-runtime",
            },
            "wrapper": {"prompt_dispatched": True, "completion_status": "started"},
            "execution": {"observed": False, "status": "not_observed", "evidence_refs": []},
            "verification": {"observed": False, "status": "not_observed", "satisfied": False, "evidence_refs": []},
            "review": {"required": False, "observed": True, "status": "not_required", "satisfied": True, "evidence_refs": []},
            "ci": {"required": True, "observed": False, "status": "pending", "evidence_refs": []},
            "merge": {"required": True, "observed": False, "status": "not_observed", "evidence_refs": []},
            "runtime_observation": {
                "observed_events": ["worker_result", "verification"],
                "blocked_events": [],
                "failed_events": [],
                "not_observed_events": ["ci"],
                "missing_events": ["review", "merge"],
                "latest": {
                    "worker_result": {
                        "event_type": "worker_result",
                        "status": "observed",
                        "summary": "worker reported completion metadata",
                        "evidence_refs": ["runtime/runtime_observations.jsonl#worker_result"],
                    },
                    "verification": {
                        "event_type": "verification",
                        "status": "observed",
                        "summary": "focused tests passed",
                        "evidence_refs": ["pytest tests/test_work_reporting.py -v"],
                    },
                    "ci": {
                        "event_type": "ci",
                        "status": "not_observed",
                        "summary": "CI is pending",
                        "evidence_refs": ["ci-placeholder"],
                    },
                },
            },
            "next_action": "record_ci_evidence",
            "lifecycle_status": "awaiting_ci",
            "safe_summary": "Runtime handoff has worker and verification observations; CI is not observed.",
        }

        summary = build_work_observation_summary_from_status(status_payload, report_kind="progress")
        rendered = render_progress_report(summary)
        events = {event["event_type"]: event for event in summary["observations"]["events"]}

        self.assertEqual(validate_work_observation_summary(summary), [])
        self.assertEqual(summary["status"], "in_progress")
        self.assertEqual(
            summary["observations"]["evidence_refs"],
            ["runtime/runtime_observations.jsonl#worker_result", "pytest tests/test_work_reporting.py -v"],
        )
        self.assertEqual(events["worker_result"]["summary"], "worker reported completion metadata")
        self.assertEqual(events["worker_result"]["evidence_refs"], ["runtime/runtime_observations.jsonl#worker_result"])
        self.assertEqual(events["verification"]["evidence_refs"], ["pytest tests/test_work_reporting.py -v"])
        self.assertEqual(events["ci"]["status"], "not_observed")
        self.assertEqual(events["ci"]["evidence_refs"], [])
        self.assertIn("ci", summary["observations"]["not_observed_events"])
        self.assertIn("runtime/runtime_observations.jsonl#worker_result", rendered)
        self.assertIn("pytest tests/test_work_reporting.py -v", rendered)
        self.assertNotIn("ci-placeholder", summary["observations"]["evidence_refs"])
        self.assertNotIn("ci-placeholder", rendered)

    def test_not_observed_event_refs_do_not_render_as_evidence(self) -> None:
        summary = build_work_observation_summary(
            work_id="run-event-boundary",
            title="Runtime event boundary",
            report_kind="status",
            status="blocked",
            observed_events=[
                {"event_type": "worker_result", "status": "observed", "evidence_refs": ["runtime/result.json"]},
                {"event_type": "verification", "status": "failed", "evidence_refs": ["pytest-failed"]},
                {"event_type": "ci", "status": "not_observed", "evidence_refs": ["ci-placeholder"]},
            ],
            next_action="record_ci_evidence",
        )
        rendered = render_status_report(summary)

        ci_event = next(event for event in summary["observations"]["events"] if event["event_type"] == "ci")

        self.assertEqual(validate_work_observation_summary(summary), [])
        self.assertEqual(summary["observations"]["evidence_refs"], ["runtime/result.json", "pytest-failed"])
        self.assertEqual(ci_event["evidence_refs"], [])
        self.assertIn("ci", summary["observations"]["not_observed_events"])
        assert_contains(self, rendered, "runtime/result.json", "pytest-failed")
        self.assertNotIn("ci-placeholder", summary["observations"]["evidence_refs"])
        self.assertNotIn("ci-placeholder", rendered)

    def test_pending_observation_status_does_not_promote_placeholder_evidence(self) -> None:
        summary = build_work_observation_summary(
            work_id="run-pending-ci",
            title="Pending CI",
            observed_events=[{"event_type": "ci", "status": "pending", "evidence_refs": ["ci-placeholder"]}],
        )
        rendered = render_status_report(summary)
        ci_event = next(event for event in summary["observations"]["events"] if event["event_type"] == "ci")

        self.assertEqual(validate_work_observation_summary(summary), [])
        assert_fields(self, ci_event, status="not_observed", evidence_refs=[])
        self.assertIn("ci", summary["observations"]["not_observed_events"])
        self.assertNotIn("ci-placeholder", summary["observations"]["evidence_refs"])
        self.assertNotIn("ci-placeholder", rendered)

    def test_minimal_completed_status_payload_does_not_report_absent_optional_gates_as_gaps(self) -> None:
        status_payload = {
            "run_id": "run-minimal-complete",
            "prepared": {"status": "prepared_not_observed", "workflow": "plan", "harness": "coding"},
            "execution": {"observed": True, "status": "completed", "evidence_refs": ["exec"]},
            "verification": {"observed": True, "status": "passed", "satisfied": True, "evidence_refs": ["pytest"]},
            "next_action": "report_completion_with_evidence",
            "lifecycle_status": "reportable",
        }

        summary = build_work_observation_summary_from_status(status_payload, report_kind="completion")
        rendered = render_completion_report(summary)

        self.assertEqual(validate_work_observation_summary(summary), [])
        self.assertEqual(summary["status"], "completed")
        self.assertNotIn("review", summary["observations"]["not_observed_events"])
        self.assertNotIn("ci", summary["observations"]["not_observed_events"])
        self.assertNotIn("merge", summary["observations"]["not_observed_events"])
        self.assertNotIn("Still waiting on observed proof for", rendered)

    def test_runtime_observation_only_completion_overrides_legacy_stage_gaps(self) -> None:
        status_payload = {
            "run_id": "run-runtime-complete",
            "prepared": {"status": "prepared_not_observed", "workflow": "team", "harness": "coding"},
            "execution": {"observed": False, "status": "not_observed", "evidence_refs": []},
            "verification": {"observed": False, "status": "not_observed", "evidence_refs": []},
            "runtime_observation": {
                "observed_events": ["worker_result", "verification"],
                "blocked_events": [],
                "failed_events": [],
                "not_observed_events": [],
                "missing_events": [],
                "next_action": "report_runtime_observed",
                "latest": {
                    "worker_result": {
                        "status": "observed",
                        "summary": "runtime worker completed",
                        "evidence_refs": ["runtime/result.jsonl#worker_result"],
                    },
                    "verification": {
                        "status": "passed",
                        "summary": "runtime verification passed",
                        "evidence_refs": ["runtime/result.jsonl#verification"],
                    },
                },
            },
            "next_action": "wait_for_executor_evidence",
            "lifecycle_status": "awaiting_executor",
        }

        summary = build_work_observation_summary_from_status(status_payload, report_kind="completion")
        rendered = render_completion_report(summary)

        self.assertEqual(validate_work_observation_summary(summary), [])
        self.assertEqual(summary["status"], "completed")
        self.assertEqual(summary["observations"]["not_observed_events"], [])
        self.assertIn("runtime/result.jsonl#worker_result", summary["observations"]["evidence_refs"])
        self.assertIn("runtime/result.jsonl#verification", summary["observations"]["evidence_refs"])
        self.assertNotIn("Still waiting on observed proof for", rendered)

    def test_empty_successful_background_completion_is_silent(self) -> None:
        rendered = build_background_completion_report(
            output="[Background process proc_b05484479563 finished with exit code 0~ Here's the final output:]",
        )

        self.assertIsNone(rendered)

    def test_background_check_output_renders_compact_rollup_not_watch_transcript(self) -> None:
        raw_watch_output = "\n".join(
            [
                "Refreshing checks status every 10 seconds. Press Ctrl+C to quit.",
                "DCO\tpass\t4s\thttps://github.example/checks/dco",
                "unit tests\tpass\t2m10s\thttps://github.example/checks/tests",
                "Codex review\tpending\t\thttps://github.example/checks/review",
                "Refreshing checks status every 10 seconds. Press Ctrl+C to quit.",
                "DCO\tpass\t4s\thttps://github.example/checks/dco",
                "unit tests\tpass\t2m10s\thttps://github.example/checks/tests",
                "Codex review\tpending\t\thttps://github.example/checks/review",
            ]
        )

        rendered = build_background_completion_report(
            exit_code=0,
            command="gh pr checks --watch",
            output=raw_watch_output,
        )

        self.assertIsNotNone(rendered)
        assert rendered is not None
        self.assertIn("Checks: 1 pending, 2 pass.", rendered)
        self.assertIn("- DCO: pass (4s).", rendered)
        self.assertIn("- unit tests: pass (2m10s).", rendered)
        self.assertIn("- Codex review: pending.", rendered)
        self.assertNoLinkOrFakeCitation(rendered)
        assert_excludes(self, rendered,
            "Refreshing checks status", "Press Ctrl+C", "Background process", "Here's the final output",
        )

    def test_check_rollup_loose_parser_uses_status_tokens_not_name_substrings(self) -> None:
        rendered = build_background_completion_report(
            exit_code=0,
            command="gh pr checks --watch",
            output="\n".join(
                [
                    "compass pending https://github.example/checks/compass",
                    "failover tests pass https://github.example/checks/failover",
                ]
            ),
        )

        self.assertIsNotNone(rendered)
        assert rendered is not None
        assert_contains(self, rendered, "- compass: pending.", "- failover tests: pass.")
        self.assertNoLinkOrFakeCitation(rendered)
        assert_excludes(self, rendered, "- com: pass", "- over tests: fail")

    def test_check_name_cleanup_preserves_names_starting_with_x(self) -> None:
        rendered = format_check_rollup(
            "\n".join(
                [
                    "xcodebuild\tpass\t1m\thttps://github.example/checks/xcodebuild",
                    "x86 tests\tpass\t2m\thttps://github.example/checks/x86",
                    "x legacy marker\tfail\t3m\thttps://github.example/checks/legacy",
                ]
            )
        )

        self.assertIn("- xcodebuild: pass (1m).", rendered)
        self.assertIn("- x86 tests: pass (2m).", rendered)
        self.assertIn("- legacy marker: fail (3m).", rendered)
        self.assertNoLinkOrFakeCitation(rendered)
        assert_excludes(self, rendered, "- codebuild", "- 86 tests")

    def test_background_check_output_ignores_github_summary_prose(self) -> None:
        rendered = build_background_completion_report(
            exit_code=1,
            command="gh pr checks --watch",
            output="\n".join(
                [
                    "Some checks were not successful",
                    "1 failing, 0 successful, 0 skipped, 0 pending",
                    "unit tests\tfail\t2m10s\thttps://github.example/checks/tests",
                ]
            ),
        )

        self.assertIsNotNone(rendered)
        assert rendered is not None
        assert_contains(self, rendered, "Checks: 1 fail.", "- unit tests: fail (2m10s).")
        self.assertNoLinkOrFakeCitation(rendered)
        assert_excludes(self, rendered, "Some checks were not: pass", "1: fail")

    def test_background_completion_does_not_mislabel_plain_command_output_as_checks(self) -> None:
        rendered = build_background_completion_report(
            exit_code=0,
            command="pytest tests/test_work_reporting.py",
            output="1 passed in 0.2s",
        )

        self.assertIsNotNone(rendered)
        assert rendered is not None
        assert_contains(self, rendered, "completed successfully", "1 passed in 0.2s")
        assert_excludes(self, rendered, "Checks:", "Checks: 1 pass")

    def test_background_completion_can_summarize_tabular_check_output_without_command_hint(self) -> None:
        rendered = build_background_completion_report(
            exit_code=0,
            output="DCO\tpass\t4s\thttps://github.example/checks/dco",
        )

        self.assertIsNotNone(rendered)
        assert rendered is not None
        assert_contains(self, rendered, "Checks: 1 pass.", "- DCO: pass (4s).")
        self.assertNoLinkOrFakeCitation(rendered)

    def test_structured_check_rollup_keeps_status_and_duration_without_a_citation(self) -> None:
        rendered = format_check_rollup(
            [
                {
                    "name": "DCO",
                    "status": "completed",
                    "conclusion": "success",
                    "duration": "3s",
                    "url": "https://github.example/checks/dco",
                },
                {
                    "name": "integration tests",
                    "status": "in_progress",
                    "duration": "1m",
                    "url": "https://github.example/checks/integration",
                },
            ]
        )

        self.assertIn("Checks: 1 pending, 1 pass.", rendered)
        self.assertIn("- DCO: pass (3s).", rendered)
        self.assertIn("- integration tests: pending (1m).", rendered)
        self.assertNoLinkOrFakeCitation(rendered)

    def test_structured_check_completed_without_success_conclusion_is_unknown(self) -> None:
        rendered = format_check_rollup(
            [
                {
                    "name": "lint",
                    "status": "completed",
                    "duration": "5s",
                    "url": "https://github.example/checks/lint",
                }
            ]
        )

        assert_contains(self, rendered, "Checks: 1 unknown.", "- lint: unknown (5s).")
        self.assertNoLinkOrFakeCitation(rendered)
        assert_excludes(self, rendered, "1 pass", "lint: pass")

    def test_a_check_rollup_cites_nothing_because_it_mints_nothing(self) -> None:
        """The defect this replaces: rows printed `ref-<digest>` under a key
        named `receipt_ref` while `omh runtime receipts` listed nothing. A
        rollup is scraped text -- it observes no external effect, so it mints no
        receipt and must claim no citation."""
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")

            rendered = format_check_rollup(
                "DCO\tpass\t4s\thttps://github.example/checks/dco\n"
                "unit tests\tfail\t2m\thttps://github.example/checks/tests"
            )

            assert_contains(self, rendered, "- DCO: pass (4s).", "- unit tests: fail (2m).")
            self.assertNoLinkOrFakeCitation(rendered)
            self.assertEqual(read_external_effect_receipts(paths), [])

    def test_same_named_checks_with_different_links_stay_separate_rows(self) -> None:
        """Dropping the rendered handle must not collapse distinct matrix jobs:
        the folded link survives as an internal dedupe key only."""
        rendered = format_check_rollup(
            [
                {"name": "build", "status": "completed", "conclusion": "success", "url": "https://ci.example/1"},
                {"name": "build", "status": "completed", "conclusion": "failure", "url": "https://ci.example/2"},
            ]
        )

        assert_contains(self, rendered, "Checks: 1 fail, 1 pass.", "- build: pass.", "- build: fail.")
        self.assertNoLinkOrFakeCitation(rendered)

    def test_friendly_korean_progress_report_uses_channel_voice(self) -> None:
        summary = build_work_observation_summary(
            work_id="run-ko-friendly",
            title="PR #259",
            report_kind="progress",
            status="in_progress",
            safe_summary="CI는 통과했고, 지금은 리뷰만 다시 확인 중이야.",
            progress_events=[
                {
                    "event_type": "status_update",
                    "status": "observed",
                    "summary": "CI는 통과했고, 지금은 리뷰만 다시 확인 중이야.",
                }
            ],
            evidence_refs=["https://github.example/checks/tests"],
            next_action="record_review_evidence",
        )

        rendered = render_progress_report(summary, locale="ko", voice="friendly")

        self.assertIn("PR #259 작업은 진행 중이야.", rendered)
        self.assertIn("CI는 통과했고, 지금은 리뷰만 다시 확인 중이야.", rendered)
        self.assertIn("확인한 근거: https://github.example/checks/tests.", rendered)
        self.assertIn("다음은 record_review_evidence 쪽을 볼게.", rendered)
        assert_excludes(self, rendered, "Progress:", "Next:", "Evidence boundary", "한다")

    def test_korean_progress_report_voice_is_explicit_and_deterministic(self) -> None:
        summary = build_work_observation_summary(
            work_id="run-ko-voice",
            title="PR #259",
            report_kind="progress",
            status="in_progress",
            safe_summary="CI는 통과했고, 리뷰 결과를 다시 확인 중입니다.",
            progress_events=[
                {
                    "event_type": "status_update",
                    "status": "observed",
                    "summary": "CI는 통과했고, 리뷰 결과를 다시 확인 중입니다.",
                }
            ],
            evidence_refs=["https://github.example/checks/tests"],
            next_action="record_review_evidence",
        )

        friendly = render_progress_report(summary, locale="ko", voice="friendly")
        polite = render_progress_report(summary, locale="ko", voice="polite")
        formal = render_progress_report(summary, locale="ko", voice="formal")
        default_ko = render_progress_report(summary, locale="ko")

        self.assertIn("PR #259 작업은 진행 중이야.", friendly)
        self.assertIn("다음은 record_review_evidence 쪽을 볼게.", friendly)
        self.assertIn("PR #259 작업은 진행 중입니다.", polite)
        self.assertIn("다음은 record_review_evidence 항목을 확인하겠습니다.", polite)
        self.assertEqual(formal, polite)
        self.assertEqual(default_ko, polite)
        assert_excludes(self, polite, "진행 중이야", "볼게", "Progress:")

    def test_background_completion_preserves_meaningful_output_when_scrubbing_omh_rails(self) -> None:
        rendered = build_background_completion_report(
            exit_code=1,
            command="gh pr checks --watch",
            output="\n".join(
                [
                    "[OMH Awareness] internal route hint",
                    "unit tests\tfail\t2m10s\thttps://github.example/checks/tests",
                ]
            ),
        )

        self.assertIsNotNone(rendered)
        assert rendered is not None
        assert_contains(self, rendered, "Checks: 1 fail.", "- unit tests: fail (2m10s).")
        self.assertNoLinkOrFakeCitation(rendered)
        assert_excludes(self, rendered, "OMH Awareness", "internal route hint")

    def test_user_report_scrubs_awareness_and_native_bridge_context(self) -> None:
        internal_context = """
        [OMH Awareness]
        ## OMH Awareness Primer
        [OMH] Native bridge status context.
        Evidence boundary: prepared handoffs are not execution, review, CI, merge-readiness, or merge evidence.
        Latest runtime run: run-raw.
        """
        summary = build_work_observation_summary(
            work_id="run-internal-rails",
            title="Native bridge context",
            report_kind="progress",
            status="in_progress",
            safe_summary=internal_context,
            progress_events=[
                {
                    "event_type": "status_update",
                    "status": "observed",
                    "summary": internal_context,
                }
            ],
        )

        rendered = render_progress_report(summary, locale="ko", voice="friendly")

        self.assertIn("내부 OMH 상태는 확인했고", rendered)
        self.assertNotIn("[OMH Awareness]", rendered)
        self.assertNotIn("Native bridge status context", rendered)
        self.assertNotIn("Evidence boundary: prepared handoffs", rendered)


class WorkArtifactCopyTests(unittest.TestCase):
    """The copy/export manifest lists what exists and hands back only source text.

    Selecting a block is a read: it must return the exact persisted text, keep
    the prepared boundary attached, report a missing source as unavailable, and
    never upgrade a prepared artifact into an observed claim.
    """

    PROMPT_TEMPLATE = "Implement the copy/export surface for {message}."

    def _session(self) -> dict[str, object]:
        return {
            "session_id": "wsession-1245",
            "thread_key": "discord:1245",
            "source": "discord",
            "status": "prompt_handoff_prepared",
            "selected_executor_profile": "claude-code",
            "plan": {"status": "accepted", "recommended_workflow": "ultrawork"},
            "prompt_handoff": {
                "schema_version": "coding_prompt_handoff/v1",
                "selected_executor_profile": "claude-code",
                "prompt_template": self.PROMPT_TEMPLATE,
                "acceptance_criteria": ["Stable ids list", "Exact selected text"],
                "verification": ["PYTHONPATH=tests uv run python -m unittest tests/test_work_reporting.py"],
            },
        }

    def _briefing(self, **overrides: object) -> dict[str, object]:
        briefing = build_coding_briefing(self._session())
        briefing.update(overrides)
        return briefing

    def test_manifest_selects_exact_artifact_with_boundary(self) -> None:
        # Given a prepared wrapper briefing carrying a prompt handoff.
        briefing = self._briefing()

        # When the manifest is built and the handoff prompt is selected by id.
        manifest = build_work_artifact_copy_manifest(briefing, prompt_handoff=self._session()["prompt_handoff"])
        selection = select_work_artifact(manifest, "handoff_prompt")

        # Then the entry ids are stable and the selection is exact source text.
        self.assertEqual(manifest["schema_version"], WORK_ARTIFACT_COPY_MANIFEST_SCHEMA_VERSION)
        self.assertEqual(
            [str(entry["artifact_id"]) for entry in manifest["artifacts"]],
            [
                "handoff_prompt",
                "acceptance_and_verification",
                "status_brief",
                "evidence_gaps",
                "next_action",
                "issue_pr_followup",
            ],
        )
        assert_fields(self, selection, availability="available", boundary="prepared_not_observed")
        self.assertEqual(selection["text"], self.PROMPT_TEMPLATE)
        self.assertEqual(
            selection["claim_boundary"],
            "Copying this artifact is not dispatch, execution, verification, review, CI, "
            "merge-readiness, or merge evidence.",
        )

    def test_missing_source_is_unavailable_and_never_synthesized(self) -> None:
        # Given a briefing with no prompt handoff and no recorded evidence gaps.
        briefing = self._briefing(work_summary={}, pending_gaps=[])

        # When the manifest is built.
        manifest = build_work_artifact_copy_manifest(briefing)
        prompt = select_work_artifact(manifest, "handoff_prompt")
        gaps = select_work_artifact(manifest, "evidence_gaps")

        # Then missing sources report unavailable with empty text.
        assert_fields(self, prompt, availability="unavailable", text="")
        assert_fields(self, gaps, availability="unavailable", text="")

    def test_unknown_artifact_id_is_unavailable_not_an_error(self) -> None:
        # Given a manifest built from a prepared briefing.
        manifest = build_work_artifact_copy_manifest(self._briefing(), prompt_handoff=self._session()["prompt_handoff"])

        # When an id outside the stable set is selected.
        selection = select_work_artifact(manifest, "chat_transcript")

        # Then the surface reports it unavailable rather than inventing content.
        assert_fields(self, selection, availability="unavailable", reason="unknown_artifact_id", text="")

    def test_copying_never_introduces_an_observed_claim(self) -> None:
        # Given a prepared-only briefing whose evidence gaps are unobserved.
        briefing = self._briefing()

        # When every listed artifact is selected.
        manifest = build_work_artifact_copy_manifest(briefing, prompt_handoff=self._session()["prompt_handoff"])
        selections = [select_work_artifact(manifest, str(entry["artifact_id"])) for entry in manifest["artifacts"]]

        # Then no selection claims observed evidence.
        for selection in selections:
            self.assertEqual(selection["boundary"], "prepared_not_observed")
            self.assertNotIn("observed_evidence", selection)


if __name__ == "__main__":
    unittest.main()
