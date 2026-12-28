from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from _cli_harness import run_cli
from _local_package import load_local_package
from _platform_support import requires_enforced_file_lock
from test_runtime_artifacts import race

load_local_package()
from omh.coding_lifecycle import (
    CodingLifecycleError,
    record_codex_dispatch,
    record_codex_result,
    record_codex_verification,
    report_codex_delegation_lifecycle,
    start_codex_delegation_lifecycle,
)
from omh.memory import capture_project_memory_candidate, memory_recall_pack_for_handoff
from omh.plugin_bundle.omh.memory_session_lens import SURFACE_OPERATOR_CONSOLE
from project_identity_fixture import memory_paths as resolve_paths
from omh.profiles.setup import write_setup_profile
from omh.runtime import artifacts
from omh.runtime.artifacts import show_run
from omh.system import local_store
from omh.wrapper import lifecycle
from omh.wrapper.executor_sessions import ExecutorSessionError, open_executor_session, record_executor_session_result
from omh.wrapper.sessions import (
    create_or_resume_wrapper_session,
    prepare_wrapper_session_handoff,
    record_plan_decision,
    select_wrapper_session_executor,
)
from omh.coding.executor_capability_snapshots import (
    build_executor_capability_snapshot,
    executor_capability_snapshot_path,
    write_executor_capability_snapshot,
)


def _write_local_workflow_snapshot(directory: Path, recorded: tuple[str, str, str]) -> None:
    profile, skill_id, status = recorded
    snapshot = build_executor_capability_snapshot(
        executor="codex",
        recorded_at="2026-08-02T12:00:01+09:00",
        capabilities={"local_workflow": {
            "status": status,
            "scope": {"profile": profile, "skill_id": skill_id, "environment": "test-host"},
            "observed_at": "2026-08-02T12:00:00+09:00",
            "evidence_ref": "operator:task3-lifecycle",
        }},
    )
    write_executor_capability_snapshot(executor_capability_snapshot_path(directory, "codex"), snapshot)


class CodingLifecycleTests(unittest.TestCase):
    def test_matching_local_workflow_evidence_binds_before_prompt(self) -> None:
        # Given: matching task-scoped Codex evidence recorded before lifecycle preparation.
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            _write_local_workflow_snapshot(
                paths.omh_home / "coding" / "executor-capability-snapshots",
                ("codex", "ai-slop-cleaner", "host_observed"),
            )

            # When: the lifecycle builds and persists its prepared handoff.
            payload = start_codex_delegation_lifecycle(
                paths,
                "risky refactor",
                preferred_workflow="ai-slop-cleaner",
                preferred_workflow_score=10,
                force_coding_handoff=True,
            )

            # Then: one candidate authority controls metadata, prompt, and legacy dispatch fields.
            handoff = payload["coding_delegation"]["executor_handoff"]
            binding = handoff["executor_local_workflow"]
            self.assertEqual((binding["status"], binding["dispatchability"]["candidate_invocation_dispatchable"], handoff["dispatch_policy"], handoff["codex_skill"]), ("observed_available", True, "ask_before_dispatch", "$ai-slop-cleaner"))
            self.assertEqual(handoff["codex_invocation"]["skill"], handoff["codex_skill"])
            self.assertEqual(
                handoff["codex_invocation"]["dispatch_text_template"],
                binding["candidate"]["invocation"]["template"],
            )
            self.assertIn(binding["candidate"]["invocation"]["template"], handoff["prompt_template"])
            self.assertNotIn("risky refactor", json.dumps(payload))

    def test_unknown_unavailable_and_mismatched_workflows_never_inject_invocation(self) -> None:
        cases = (
            (None, "unknown"),
            (("codex", "ai-slop-cleaner", "unavailable"), "observed_unavailable"),
            (("hermes", "ai-slop-cleaner", "host_observed"), "unknown"),
            (("codex", "ultraqa", "host_observed"), "unknown"),
        )
        for recorded, expected_status in cases:
            with self.subTest(recorded=recorded), TemporaryDirectory() as tmp:
                # Given: absent, unavailable, wrong-profile, or wrong-skill persisted evidence.
                paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
                if recorded is not None:
                    directory = paths.omh_home / "coding" / "executor-capability-snapshots"
                    _write_local_workflow_snapshot(directory, recorded)

                # When: Codex lifecycle preparation resolves the selected profile.
                payload = start_codex_delegation_lifecycle(
                    paths,
                    "risky refactor",
                    preferred_workflow="ai-slop-cleaner",
                    preferred_workflow_score=10,
                    force_coding_handoff=True,
                )

                # Then: candidate metadata remains prepared and dispatch text stays generic.
                handoff = payload["coding_delegation"]["executor_handoff"]
                binding = handoff["executor_local_workflow"]
                actual = (binding["status"], binding["dispatchability"]["candidate_invocation_dispatchable"], handoff["codex_invocation"]["dispatch_text_template"])
                self.assertEqual(actual, (expected_status, False, "{message}"))
                self.assertNotIn("$ai-slop-cleaner", handoff["prompt_template"])

    def test_started_codex_lifecycle_exposes_progress_reporting_policy(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")

            payload = start_codex_delegation_lifecycle(paths, "diagnose installation health")

            policy = payload["status"]["progress_reporting_policy"]
            self.assertEqual(policy["schema_version"], "coding_progress_reporting_policy/v1")
            self.assertEqual(policy["mode"], "event_triggered")
            self.assertIn("workflow_started", policy["reportable_events"])
            self.assertIn("dispatch_to_executor", policy["reportable_events"])

    def test_progress_policy_guides_lifecycle_transitions_without_final_only_silence(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            started = start_codex_delegation_lifecycle(paths, "diagnose installation health")
            run_id = started["run"]["run_id"]

            prepared_policy = started["status"]["progress_reporting_policy"]
            self.assertTrue(prepared_policy["final_only_silence_rejected"])
            self.assertTrue(prepared_policy["raw_log_dumping_rejected"])
            self.assertEqual(prepared_policy["state_guidance"]["next_action"], "dispatch_to_executor")
            self.assertIn("workflow_started", prepared_policy["state_guidance"]["reportable_events"])
            self.assertIn("dispatch_to_executor", prepared_policy["state_guidance"]["reportable_events"])

            dispatched = record_codex_dispatch(paths, run_id)
            dispatched_policy = dispatched["status"]["progress_reporting_policy"]
            self.assertEqual(dispatched_policy["state_guidance"]["next_action"], "wait_for_executor_evidence")
            self.assertIn("blocker_encountered", dispatched_policy["state_guidance"]["reportable_events"])
            self.assertIn("targeted_tests_failed", dispatched_policy["state_guidance"]["reportable_events"])
            self.assertIn("targeted_tests_passed", dispatched_policy["state_guidance"]["reportable_events"])

            result = record_codex_result(paths, run_id, result="completed", evidence_refs=["codex-log"])
            result_policy = result["status"]["progress_reporting_policy"]
            self.assertEqual(result_policy["state_guidance"]["next_action"], "record_verification_evidence")
            self.assertIn("full_tests_started", result_policy["state_guidance"]["reportable_events"])

            verified = record_codex_verification(paths, run_id)
            verified_policy = verified["status"]["progress_reporting_policy"]
            self.assertEqual(verified_policy["state_guidance"]["next_action"], "report_completion_with_evidence")
            self.assertIn("full_tests_passed", verified_policy["state_guidance"]["reportable_events"])
            self.assertIn("workflow_completed", verified_policy["state_guidance"]["reportable_events"])

    def test_persisted_handoff_keeps_replay_evidence_without_runtime_use_claim(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            write_setup_profile(paths, memory_mode="auto-safe")
            capture_project_memory_candidate(
                paths,
                "Run diagnostics before changing installation health checks",
                record_type="procedure",
                tags=["diagnose", "installation"],
            )

            # A lifecycle a chat starts carries only what that chat may see
            # (#2088), and an identity-unbound record travels from the
            # operator console, so the console builds the pack it persists.
            message = "diagnose installation health"
            console_pack = memory_recall_pack_for_handoff(paths, message, executor_target="codex", surface_class=SURFACE_OPERATOR_CONSOLE)
            lifecycle = start_codex_delegation_lifecycle(paths, message, memory_recall_pack=console_pack)
            pack = lifecycle["coding_delegation"]["executor_handoff"]["memory_recall_pack"]
            item = pack["included_records"][0]
            evaluation = item["replay_evaluation"]

            self.assertEqual(evaluation["schema_version"], "omh_memory_replay_evaluation/v1")
            self.assertTrue(evaluation["eligible"])
            self.assertEqual(evaluation["reason_code"], "eligible")
            self.assertEqual(item["revision"], 1)
            self.assertEqual(item["admission_mode"], "approved_auto_safe")
            self.assertEqual(item["source_class"], "omh_local")
            self.assertEqual(item["retention_class"], "standard")
            self.assertNotIn("observed", evaluation)
            self.assertIn("not execution", pack["claim_boundary"])

    def test_start_codex_lifecycle_creates_prepared_handoff_without_raw_message(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            message = "risky refactor with private-token-123"

            payload = start_codex_delegation_lifecycle(paths, message, source="discord", source_metadata={"source_event_id": "m1"})

            run_id = payload["run"]["run_id"]
            record = payload["coding_delegation"]
            self.assertEqual(payload["schema_version"], "coding_lifecycle/v1")
            self.assertEqual(payload["status"]["lifecycle_status"], "prepared")
            self.assertEqual(payload["status"]["next_action"], "dispatch_to_executor")
            self.assertEqual(record["executor_handoff"]["executor_target"], "codex")
            strategy = record["executor_handoff"]["executor_local_capability_strategy"]
            self.assertEqual(strategy["schema_version"], "executor_local_capability_strategy/v1")
            self.assertEqual(strategy["profile"], "codex")
            self.assertFalse(strategy["installation_observed"])
            self.assertFalse(strategy["execution_observed"])
            self.assertIn("plain Codex", strategy["fallback"])
            self.assertFalse(payload["status"]["execution"]["observed"])
            self.assertNotIn(message, json.dumps(payload))
            self.assertTrue((paths.runtime_runs_dir / run_id / "coding_delegation.json").exists())

    def test_lifecycle_records_never_persist_raw_task_message(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            message = "diagnose installation health with private-token-123"

            started = start_codex_delegation_lifecycle(paths, message)
            run_id = started["run"]["run_id"]
            record_codex_dispatch(paths, run_id)
            record_codex_result(paths, run_id, result="completed", evidence_refs=["codex-log"])
            record_codex_verification(paths, run_id)

            run_dir = paths.runtime_runs_dir / run_id
            for artifact in ("coding_delegation.json", "wrapper.json", "delegation.json"):
                self.assertNotIn(message, (run_dir / artifact).read_text(encoding="utf-8"))

    def test_record_codex_dispatch_advances_to_waiting_for_executor_evidence(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            started = start_codex_delegation_lifecycle(paths, "diagnose installation health")

            payload = record_codex_dispatch(paths, started["run"]["run_id"])

            self.assertTrue(payload["wrapper"]["prompt_dispatched"])
            self.assertEqual(payload["status"]["next_action"], "wait_for_executor_evidence")
            self.assertEqual(payload["status"]["lifecycle_status"], "dispatched")
            self.assertFalse(payload["status"]["can_report_completion"])

    def test_record_codex_result_requires_dispatch_first(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            started = start_codex_delegation_lifecycle(paths, "diagnose installation health")

            with self.assertRaises(CodingLifecycleError):
                record_codex_result(paths, started["run"]["run_id"], result="completed")

    def test_blocked_codex_result_surfaces_blocker(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            started = start_codex_delegation_lifecycle(paths, "diagnose installation health")
            run_id = started["run"]["run_id"]
            record_codex_dispatch(paths, run_id)

            payload = record_codex_result(paths, run_id, result="blocked", evidence_refs=["codex-log"])

            self.assertEqual(payload["status"]["next_action"], "surface_executor_blocker")
            self.assertEqual(payload["status"]["lifecycle_status"], "blocked")
            self.assertFalse(payload["status"]["can_report_completion"])

    def test_review_required_blocks_completion_even_after_verification(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            started = start_codex_delegation_lifecycle(paths, "risky refactor")
            run_id = started["run"]["run_id"]
            record_codex_dispatch(paths, run_id)
            record_codex_result(paths, run_id, result="completed", evidence_refs=["codex-log"])

            payload = record_codex_verification(paths, run_id)

            self.assertTrue(payload["status"]["review"]["required"])
            self.assertEqual(payload["status"]["next_action"], "record_review_evidence")
            self.assertFalse(payload["status"]["can_report_completion"])
            self.assertIn("review evidence", payload["status"]["blocking_reason"])

    def test_completion_requires_dispatch_execution_and_verification(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            started = start_codex_delegation_lifecycle(paths, "diagnose installation health")
            run_id = started["run"]["run_id"]
            record_codex_dispatch(paths, run_id)
            record_codex_result(paths, run_id, result="completed", evidence_refs=["codex-log"])

            before = report_codex_delegation_lifecycle(paths, run_id)
            self.assertEqual(before["next_action"], "record_verification_evidence")
            self.assertFalse(before["can_report_completion"])

            after = record_codex_verification(paths, run_id)
            self.assertEqual(after["status"]["next_action"], "report_completion_with_evidence")
            self.assertTrue(after["status"]["can_report_completion"])

    def test_failed_or_gapped_verification_is_not_reportable(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            started = start_codex_delegation_lifecycle(paths, "diagnose installation health")
            run_id = started["run"]["run_id"]
            record_codex_dispatch(paths, run_id)
            record_codex_result(paths, run_id, result="completed", evidence_refs=["codex-log"])

            payload = record_codex_verification(paths, run_id, completion_status="failed", gaps=["tests failed"])

            self.assertFalse(payload["wrapper"]["verification_observed"])
            self.assertEqual(payload["wrapper"]["completion_status"], "failed")
            self.assertEqual(payload["status"]["verification"]["status"], "failed")
            self.assertFalse(payload["status"]["verification"]["satisfied"])
            self.assertEqual(payload["status"]["next_action"], "record_verification_evidence")
            self.assertFalse(payload["status"]["can_report_completion"])
            self.assertIn("tests failed", payload["status"]["wrapper"]["unobserved_gaps"])

    def test_verification_before_executor_result_is_rejected(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            started = start_codex_delegation_lifecycle(paths, "diagnose installation health")
            run_id = started["run"]["run_id"]
            record_codex_dispatch(paths, run_id)

            with self.assertRaises(CodingLifecycleError):
                record_codex_verification(paths, run_id)

    def test_a_later_gap_asks_for_verification_again(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run_id = start_codex_delegation_lifecycle(paths, "diagnose installation health")["run"]["run_id"]
            record_codex_dispatch(paths, run_id)
            record_codex_result(paths, run_id, result="completed", evidence_refs=["codex-log"])
            record_codex_verification(paths, run_id)

            later = record_codex_verification(paths, run_id, gaps=["the upgrade path was not run"])

            self.assertFalse(later["wrapper"]["verification_observed"])
            self.assertEqual(later["status"]["next_action"], "record_verification_evidence")

    @requires_enforced_file_lock
    def test_one_of_two_results_is_kept_and_the_other_caller_is_told(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run_id = start_codex_delegation_lifecycle(paths, "diagnose installation health")["run"]["run_id"]
            record_codex_dispatch(paths, run_id)

            outcomes = race(
                lifecycle,
                "write_delegation",
                lambda: record_codex_result(paths, run_id, result="completed", evidence_refs=["log:1"]),
                lambda: record_codex_result(paths, run_id, result="failed", evidence_refs=["log:2"]),
            )

            accepted = [outcome["delegation"] for outcome in outcomes if isinstance(outcome, dict)]
            self.assertEqual(accepted, [show_run(paths, run_id)["delegation"]])
            (refused,) = [outcome for outcome in outcomes if not isinstance(outcome, dict)]
            self.assertIsInstance(refused, ValueError)
            self.assertRegex(str(refused), "changed meanwhile|cannot record Codex result")

    @requires_enforced_file_lock
    def test_a_late_result_of_work_taken_back_is_not_the_result_of_the_new_work(self) -> None:
        """Mutation: record a result without `proof`: the old work's second answer closes the new dispatch."""
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run_id = start_codex_delegation_lifecycle(paths, "diagnose installation health")["run"]["run_id"]
            record_codex_dispatch(paths, run_id)
            record_codex_result(paths, run_id, result="completed", evidence_refs=["log:1"])
            lock = artifacts.file_lock

            def started_again(path, **options):
                with mock.patch.object(artifacts, "file_lock", lock):
                    with artifacts.locked_run(paths, run_id) as run_dir:
                        artifacts.write_delegation(run_dir, {"observed": False, "result": "not_observed", "participants": [], "evidence_refs": []})
                    record_codex_dispatch(paths, run_id)
                return lock(path, **options)

            with mock.patch.object(artifacts, "file_lock", started_again), self.assertRaisesRegex(ValueError, "changed meanwhile"):
                record_codex_result(paths, run_id, result="completed", evidence_refs=["log:1"])
            self.assertFalse(show_run(paths, run_id)["delegation"]["observed"])

    @requires_enforced_file_lock
    def test_a_late_dispatch_does_not_take_a_verification_back(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run_id = start_codex_delegation_lifecycle(paths, "diagnose installation health")["run"]["run_id"]
            record_codex_dispatch(paths, run_id)

            def finish() -> dict[str, object]:
                record_codex_result(paths, run_id, result="completed", evidence_refs=["log:1"])
                return record_codex_verification(paths, run_id)

            race(lifecycle, "write_wrapper_contract", lambda: record_codex_dispatch(paths, run_id), finish)

            self.assertTrue(show_run(paths, run_id)["wrapper"]["verification_observed"])
            self.assertEqual(
                report_codex_delegation_lifecycle(paths, run_id)["next_action"], "report_completion_with_evidence"
            )


@contextmanager
def busy(path: Path) -> Iterator[None]:
    """Another command holds ``path``, and whoever waits for it gives up at once."""
    acquire = local_store._acquire_os_file_lock
    with local_store.file_lock(path, private=True), mock.patch.object(
        local_store, "_acquire_os_file_lock", lambda *args, **kwargs: acquire(*args, **{**kwargs, "deadline": 0.0})
    ):
        yield


@requires_enforced_file_lock
class BusyRunTests(unittest.TestCase):
    """A run or a record another command holds is a plain error, and nothing of the refused call is stored."""

    def setUp(self) -> None:
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.paths = resolve_paths(self.home / ".omh", self.home / ".hermes")

    def lifecycle(self, step: str, run_id: str, *args: str) -> tuple[int, str]:
        homes = ["--omh-home", str(self.paths.omh_home), "--hermes-home", str(self.home / ".hermes")]
        code, _, stderr = run_cli([*homes, "coding", "lifecycle", step, "--run", run_id, *args])
        return code, stderr

    def stored(self, run_id: str) -> dict[str, bytes]:
        run_dir = self.paths.runtime_runs_dir / run_id
        return {path.name: path.read_bytes() for path in run_dir.iterdir() if path.is_file()}

    def test_a_verify_that_cannot_lock_the_wrapper_record_publishes_nothing(self) -> None:
        contract = {
            "postconditions": [{"id": "tests", "command": "python -m unittest"}],
            "output_shape": {"format": "json", "required_fields": ["status"]},
        }
        started = start_codex_delegation_lifecycle(
            self.paths, "Fix the failing parser test in src/parser.py", handoff_contract=contract
        )
        run_id = started["run"]["run_id"]
        record_codex_dispatch(self.paths, run_id)
        record_codex_result(self.paths, run_id, result="completed", evidence_refs=["log:1"])
        lifecycle.write_wrapper_contract(self.paths.runtime_runs_dir / run_id, {"verification_observed": True})
        before = self.stored(run_id)

        with busy(self.paths.runtime_runs_dir / run_id / "wrapper.json"):
            code, stderr = self.lifecycle("verify", run_id, "--gap", "missing", "--postcondition-exit", "tests=0")

        self.assertEqual(self.stored(run_id), before)
        next_action = report_codex_delegation_lifecycle(self.paths, run_id)["next_action"]
        self.assertEqual(next_action, "record_verification_evidence")
        self.assertEqual(code, 2)
        self.assertIn("wrapper.json", stderr)

    def test_a_busy_run_is_a_plain_error_at_every_step(self) -> None:
        run_id = start_codex_delegation_lifecycle(self.paths, "diagnose installation health")["run"]["run_id"]
        for step, args in (("dispatch", ()), ("result", ("--result", "completed")), ("verify", ())):
            with self.subTest(step=step):
                with busy(self.paths.runtime_runs_dir / run_id / "run.json"):
                    code, stderr = self.lifecycle(step, run_id, *args)
                self.assertEqual(code, 2)
                self.assertIn("run.json", stderr)
            self.assertEqual(self.lifecycle(step, run_id, *args)[0], 0)

    def test_an_executor_session_is_told_that_its_run_is_busy(self) -> None:
        started = create_or_resume_wrapper_session(self.paths, "risky refactor", source="discord")
        session_id = str(started["session"]["session_id"])
        record_plan_decision(self.paths, session_id, "accept")
        select_wrapper_session_executor(self.paths, session_id, "codex")
        prepared = prepare_wrapper_session_handoff(self.paths, session_id, "risky refactor")
        run_file = self.paths.runtime_runs_dir / str(prepared["session"]["current_run_id"]) / "run.json"
        steps = (
            lambda: open_executor_session(self.paths, session_id, observed=True, external_session_ref="thread-1"),
            lambda: record_executor_session_result(self.paths, session_id, result="completed", evidence_refs=["log:1"]),
        )
        for number, step in enumerate(steps):
            with self.subTest(step=number), busy(run_file), self.assertRaisesRegex(ExecutorSessionError, "run.json"):
                step()
            step()


if __name__ == "__main__":
    unittest.main()
