from __future__ import annotations

import json
import unittest

from _test_temp_root import temporary_omh_paths
from _local_package import load_local_package

load_local_package()
from omh.coding.executor_capability_snapshots import (
    build_executor_capability_snapshot,
    executor_capability_snapshot_path,
    write_executor_capability_snapshot,
)
from omh.coding_lifecycle import record_codex_dispatch, record_codex_result, record_codex_verification
from omh.paths import resolve_paths
from omh.runtime_artifacts import summarize_delegated_coding_status, validate_runtime
from omh.wrapper_sessions import (
    build_wrapper_session_status,
    create_or_resume_wrapper_session,
    prepare_wrapper_session_handoff,
    record_plan_decision,
    select_wrapper_session_executor,
    validate_wrapper_sessions,
)


class RuntimeLifecycleInvariantTests(unittest.TestCase):
    def test_local_workflow_metadata_never_proves_execution(self) -> None:
        with temporary_omh_paths(resolve_paths) as paths:
            snapshot = build_executor_capability_snapshot(
                executor="codex",
                capabilities={
                    "local_workflow": {
                        "status": "host_observed",
                        "scope": {
                            "profile": "codex",
                            "skill_id": "ai-slop-cleaner",
                            "environment": "test_host",
                        },
                        "evidence_ref": "operator:lifecycle-probe",
                        "observed_at": "2026-08-02T00:00:00Z",
                    }
                },
                recorded_at="2026-08-02T00:00:01Z",
            )
            snapshot_path = executor_capability_snapshot_path(
                paths.omh_home / "coding" / "executor-capability-snapshots",
                "codex",
            )
            write_executor_capability_snapshot(snapshot_path, snapshot)
            message = "$ai-slop-cleaner clean delegation code"
            started = create_or_resume_wrapper_session(paths, message, source="discord")
            session_id = str(started["session"]["session_id"])
            record_plan_decision(paths, session_id, "accept")
            select_wrapper_session_executor(paths, session_id, "codex")

            prepared = prepare_wrapper_session_handoff(paths, session_id, message)
            run_id = str(prepared["session"]["current_run_id"])
            binding = prepared["handoff"]["coding_delegation"]["executor_handoff"]["executor_local_workflow"]
            status = summarize_delegated_coding_status(paths, run_id)

            self.assertEqual(binding["status"], "observed_available")
            self.assertTrue(binding["dispatchability"]["candidate_invocation_dispatchable"])
            self.assertFalse(status["execution"]["observed"])
            self.assertFalse(status["verification"]["observed"])
            self.assertEqual(status["next_action"], "dispatch_to_executor")
            self.assertTrue(validate_runtime(paths, run_id)["ok"])

    def test_local_workflow_wrong_lane_profile_and_replay_are_safe(self) -> None:
        with temporary_omh_paths(resolve_paths) as paths:
            message = "$ultrawork complete the goal"
            started = create_or_resume_wrapper_session(paths, message, source="slack")
            session_id = str(started["session"]["session_id"])
            record_plan_decision(paths, session_id, "accept")
            select_wrapper_session_executor(paths, session_id, "hermes")
            prepare_wrapper_session_handoff(paths, session_id, message)

            first = build_wrapper_session_status(paths, session_id)
            second = build_wrapper_session_status(paths, session_id)

            self.assertEqual(first, second)
            self.assertEqual(first["current_run_id"], "")
            self.assertEqual(validate_runtime(paths)["runs"], [])

            session_path = paths.runtime_wrapper_sessions_dir / session_id / "session.json"
            session = json.loads(session_path.read_text(encoding="utf-8"))
            session["runtime_handoff"]["executor_local_workflow"]["profile"] = "codex"
            session_path.write_text(json.dumps(session, sort_keys=True), encoding="utf-8")

            validation = validate_wrapper_sessions(paths, session_id)
            replay = build_wrapper_session_status(paths, session_id)

            self.assertFalse(validation["ok"])
            self.assertIn("profile", json.dumps(validation))
            self.assertNotIn(
                "executor_local_workflow",
                replay["coding_briefing"]["work_summary"]["handoff_contract"],
            )
            self.assertEqual(replay["current_run_id"], "")

    def test_codex_session_link_preserves_prepared_not_observed_boundary(self) -> None:
        with temporary_omh_paths(resolve_paths) as paths:
            message = "risky refactor with private-token-123"
            started = create_or_resume_wrapper_session(paths, message, source="discord")
            session_id = str(started["session"]["session_id"])
            record_plan_decision(paths, session_id, "accept")
            select_wrapper_session_executor(paths, session_id, "codex")

            prepared = prepare_wrapper_session_handoff(paths, session_id, message)

            run_id = str(prepared["session"]["current_run_id"])
            status = summarize_delegated_coding_status(paths, run_id)
            self.assertTrue(status["prepared"]["available"])
            self.assertEqual(status["prepared"]["status"], "prepared_not_observed")
            self.assertFalse(status["wrapper"]["prompt_dispatched"])
            self.assertFalse(status["execution"]["observed"])
            self.assertFalse(status["verification"]["observed"])
            self.assertEqual(status["verification"]["status"], "not_observed")
            self.assertFalse(status["verification"]["satisfied"])
            self.assertEqual(status["next_action"], "dispatch_to_executor")
            policy = status["progress_reporting_policy"]
            self.assertTrue(policy["metadata_only"])
            self.assertFalse(policy["raw_content_included"])
            self.assertTrue(policy["final_only_silence_rejected"])
            self.assertIn("raw_log_dumping", policy["forbidden_patterns"])
            self.assertTrue(validate_runtime(paths, run_id)["ok"])
            self.assertNotIn(message, json.dumps(prepared))
            self.assertNotIn(message, json.dumps(policy))

            run_path = paths.runtime_runs_dir / run_id / "run.json"
            run = json.loads(run_path.read_text(encoding="utf-8"))
            run["observation_status"] = "observed"
            run_path.write_text(json.dumps(run, indent=2, sort_keys=True), encoding="utf-8")

            validation = validate_runtime(paths, run_id)
            self.assertFalse(validation["ok"])
            self.assertIn("linked run must preserve prepared_not_observed boundary", json.dumps(validation))

    def test_prompt_only_and_runtime_handoff_paths_do_not_create_lifecycle_runs(self) -> None:
        with temporary_omh_paths(resolve_paths) as paths:

            prompt_only = create_or_resume_wrapper_session(paths, "risky refactor", source="discord")
            prompt_only_id = str(prompt_only["session"]["session_id"])
            record_plan_decision(paths, prompt_only_id, "accept")
            select_wrapper_session_executor(paths, prompt_only_id, "claude-code")
            prompt_handoff = prepare_wrapper_session_handoff(paths, prompt_only_id, "risky refactor")

            self.assertEqual(prompt_handoff["session"]["status"], "prompt_handoff_prepared")
            self.assertEqual(prompt_handoff["session"]["current_run_id"], "")
            self.assertEqual(prompt_handoff["handoff"]["runtime"]["run_created"], False)
            self.assertEqual(validate_runtime(paths)["runs"], [])

            runtime = create_or_resume_wrapper_session(paths, "safe feature implementation plan", source="slack")
            runtime_id = str(runtime["session"]["session_id"])
            record_plan_decision(paths, runtime_id, "accept")
            select_wrapper_session_executor(paths, runtime_id, "hermes")
            runtime_handoff = prepare_wrapper_session_handoff(paths, runtime_id, "safe feature implementation plan")

            self.assertEqual(runtime_handoff["session"]["status"], "runtime_handoff_prepared")
            self.assertEqual(runtime_handoff["session"]["current_run_id"], "")
            self.assertEqual(runtime_handoff["handoff"]["runtime"]["run_created"], False)
            self.assertEqual(runtime_handoff["handoff"]["runtime_handoff"]["runtime_profile"]["runtime_family"], "omh")
            self.assertIn("worktree_creation", runtime_handoff["handoff"]["runtime_handoff"]["evidence_contract"]["prepared_is_not"])
            self.assertEqual(validate_runtime(paths)["runs"], [])

    def test_legacy_prompt_and_runtime_handoffs_without_local_capability_strategy_validate(self) -> None:
        with temporary_omh_paths(resolve_paths) as paths:

            prompt_only = create_or_resume_wrapper_session(paths, "risky refactor", source="discord")
            prompt_only_id = str(prompt_only["session"]["session_id"])
            record_plan_decision(paths, prompt_only_id, "accept")
            select_wrapper_session_executor(paths, prompt_only_id, "claude-code")
            prepare_wrapper_session_handoff(paths, prompt_only_id, "risky refactor")
            prompt_session_path = paths.runtime_wrapper_sessions_dir / prompt_only_id / "session.json"
            prompt_session = json.loads(prompt_session_path.read_text(encoding="utf-8"))
            del prompt_session["prompt_handoff"]["executor_local_capability_strategy"]
            prompt_session_path.write_text(json.dumps(prompt_session, sort_keys=True), encoding="utf-8")

            runtime = create_or_resume_wrapper_session(paths, "safe feature implementation plan", source="slack")
            runtime_id = str(runtime["session"]["session_id"])
            record_plan_decision(paths, runtime_id, "accept")
            select_wrapper_session_executor(paths, runtime_id, "hermes")
            prepare_wrapper_session_handoff(paths, runtime_id, "safe feature implementation plan")
            runtime_session_path = paths.runtime_wrapper_sessions_dir / runtime_id / "session.json"
            runtime_session = json.loads(runtime_session_path.read_text(encoding="utf-8"))
            del runtime_session["runtime_handoff"]["executor_local_capability_strategy"]
            runtime_session_path.write_text(json.dumps(runtime_session, sort_keys=True), encoding="utf-8")

            validation = validate_runtime(paths)

            self.assertTrue(validation["ok"], validation)
            self.assertEqual(validation["runs"], [])

    def test_runtime_completion_claim_waits_for_dispatch_result_and_verification(self) -> None:
        with temporary_omh_paths(resolve_paths) as paths:
            message = "safely add a feature to this repo"
            started = create_or_resume_wrapper_session(paths, message, source="discord")
            session_id = str(started["session"]["session_id"])
            record_plan_decision(paths, session_id, "accept")
            select_wrapper_session_executor(paths, session_id, "codex")
            prepared = prepare_wrapper_session_handoff(paths, session_id, message)
            run_id = str(prepared["session"]["current_run_id"])

            self.assertEqual(summarize_delegated_coding_status(paths, run_id)["next_action"], "dispatch_to_executor")

            record_codex_dispatch(paths, run_id)
            self.assertEqual(summarize_delegated_coding_status(paths, run_id)["next_action"], "wait_for_executor_evidence")

            record_codex_result(paths, run_id, result="completed", evidence_refs=["codex-log"])
            self.assertEqual(summarize_delegated_coding_status(paths, run_id)["next_action"], "record_verification_evidence")

            record_codex_verification(paths, run_id)
            status = summarize_delegated_coding_status(paths, run_id)
            self.assertEqual(status["next_action"], "report_completion_with_evidence")
            self.assertTrue(status["execution"]["observed"])
            self.assertTrue(status["verification"]["observed"])
            self.assertEqual(status["verification"]["status"], "passed")
            self.assertTrue(status["verification"]["satisfied"])
            self.assertTrue(validate_runtime(paths, run_id)["ok"])


if __name__ == "__main__":
    unittest.main()
