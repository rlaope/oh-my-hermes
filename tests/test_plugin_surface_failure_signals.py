from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from _local_package import load_local_package
from _module_patch import patch_module_stubs

load_local_package()

from omh.plugin_bundle.omh import native_surfaces, rpc_surface
from omh.plugin_bundle.omh.dashboard import plugin_api
from omh.plugin_bundle.omh.hooks import ecosystem_hooks


class FailureSignalsTests(unittest.TestCase):
    def tearDown(self) -> None:
        ecosystem_hooks.reset_ecosystem_state()
        rpc_surface.reset_rpc_state()

    def assert_private_details_absent(self, captured) -> None:
        self.assertIn("RuntimeError", "\n".join(captured.output))
        self.assertNotIn("PRIVATE_FAILURE_DETAIL", "\n".join(captured.output))

    def test_dag_uses_existing_runtime_resolver_and_preserves_success_payload(self) -> None:
        with TemporaryDirectory() as tmp:
            home, hermes = Path(tmp)/"omh", Path(tmp)/"hermes"
            with patch.object(rpc_surface._runtime_paths, "resolve_homes", return_value=(home, hermes)):
                with patch.object(rpc_surface._desktop_runs, "list_runs", return_value={"runs": [{"id": "run"}]}) as reader:
                    payload = rpc_surface._rpc_dag_state({"limit": 200}, session_id=None)
        self.assertEqual(payload["dag"], {"runs": [{"id": "run"}]})
        self.assertNotIn("error", payload)
        reader.assert_called_once_with(home, hermes, session="", limit=100)

    def test_dag_read_failure_is_not_reported_as_empty_success(self) -> None:
        with patch.object(rpc_surface._runtime_paths, "resolve_homes", return_value=(Path("omh"), Path("hermes"))):
            with patch.object(rpc_surface._desktop_runs, "list_runs", side_effect=RuntimeError("PRIVATE_FAILURE_DETAIL")):
                payload = rpc_surface._rpc_dag_state(session_id="session")
        self.assertEqual(payload.get("error"), "RuntimeError")
        self.assertEqual(payload["dag"], {"runs": []})
        self.assertNotIn("PRIVATE_FAILURE_DETAIL", json.dumps(payload))

    def test_dag_rejects_non_object_reader_results(self) -> None:
        with patch.object(rpc_surface._runtime_paths, "resolve_homes", return_value=(Path("omh"), Path("hermes"))):
            for malformed in [[], "[]", None]:
                with self.subTest(value=malformed):
                    with patch.object(rpc_surface._desktop_runs, "list_runs", return_value=malformed):
                        payload = rpc_surface._rpc_dag_state()
                    self.assertEqual(payload.get("error"), "TypeError")

    def test_successful_empty_dag_remains_distinct_from_failure(self) -> None:
        with patch.object(rpc_surface._runtime_paths, "resolve_homes", return_value=(Path("omh"), Path("hermes"))):
            with patch.object(rpc_surface._desktop_runs, "list_runs", return_value={"runs": []}):
                payload = rpc_surface._rpc_dag_state()
        self.assertEqual(payload["dag"], {"runs": []})
        self.assertNotIn("error", payload)

    def test_optional_session_and_card_failures_log_only_exception_class(self) -> None:
        context = SimpleNamespace(emit_to_session=Mock(side_effect=RuntimeError("PRIVATE_FAILURE_DETAIL")),
                                  post_card=Mock(side_effect=RuntimeError("PRIVATE_FAILURE_DETAIL")))
        with self.assertLogs(rpc_surface.__name__, level="DEBUG") as captured:
            self.assertFalse(rpc_surface.emit_session_update(context, "session", "updated"))
            self.assertFalse(rpc_surface.post_omh_card(context, {"kind": "notice"}))
        self.assert_private_details_absent(captured)

    def test_unsupported_host_and_explicit_card_refusal_remain_false(self) -> None:
        with self.assertNoLogs(rpc_surface.__name__, level="DEBUG"):
            self.assertFalse(rpc_surface.emit_session_update(object(), "session", "updated"))
            self.assertFalse(rpc_surface.post_omh_card(object(), {}))
            self.assertFalse(rpc_surface.post_omh_card(SimpleNamespace(post_card=lambda *_a, **_k: {"ok": False}), {}))

    def test_skill_hook_without_explicit_home_persists_to_resolved_store(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(ecosystem_hooks.runtime_paths, "resolve_homes", return_value=(root, root/"hermes")) as resolver:
                record = ecosystem_hooks.on_skill_lifecycle(skill_name="review", action="updated")
            path = root/"telemetry"/"skill-lifecycle.jsonl"
            self.assertTrue(path.is_file())
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), record)
            resolver.assert_called_once_with()

    def test_telemetry_root_failure_logs_only_class_and_keeps_hook_state(self) -> None:
        with patch.object(ecosystem_hooks.runtime_paths, "resolve_homes", side_effect=RuntimeError("PRIVATE_FAILURE_DETAIL")):
            with self.assertLogs(ecosystem_hooks.__name__, level="DEBUG") as captured:
                record = ecosystem_hooks.on_skill_lifecycle(skill_name="review")
        self.assertEqual(record["skill_name"], "review")
        self.assert_private_details_absent(captured)

    def test_telemetry_write_failure_is_logged_without_path_or_raw_text(self) -> None:
        with TemporaryDirectory() as tmp:
            not_directory = Path(tmp)/"not-a-directory"
            not_directory.write_text("fixture", encoding="utf-8")
            with self.assertRaises(OSError) as observed:
                (not_directory/"telemetry").mkdir(parents=True, exist_ok=True)
            with self.assertLogs(ecosystem_hooks.__name__, level="DEBUG") as captured:
                result = ecosystem_hooks.on_skill_lifecycle(skill_name="review", omh_home=not_directory)
        self.assertEqual(result["skill_name"], "review")
        text = "\n".join(captured.output)
        self.assertIn(type(observed.exception).__name__, text)
        self.assertNotIn(str(not_directory), text)

    def test_invalid_telemetry_path_is_classified_without_breaking_public_hook(self) -> None:
        with self.assertLogs(ecosystem_hooks.__name__, level="DEBUG") as captured:
            result = ecosystem_hooks.on_skill_lifecycle(skill_name="review", omh_home="PRIVATE_FAILURE_DETAIL\x00")
        self.assertEqual(result["skill_name"], "review")
        self.assertIn("ValueError", "\n".join(captured.output))
        self.assertNotIn("PRIVATE_FAILURE_DETAIL", "\n".join(captured.output))

    def test_kanban_emit_and_broadcast_failures_keep_the_recorded_transition(self) -> None:
        context = SimpleNamespace(emit_to_session=Mock(side_effect=RuntimeError("PRIVATE_FAILURE_DETAIL")))
        ecosystem_hooks.bind_ecosystem_context(context)
        with self.assertLogs(ecosystem_hooks.__name__, level="DEBUG") as captured:
            result = ecosystem_hooks.kanban_task_claimed(task_id="task", session_id="session")
        self.assertEqual(result["state"], "claimed")
        self.assert_private_details_absent(captured)
        broadcast = SimpleNamespace(broadcast_plugin_event=Mock(side_effect=RuntimeError("PRIVATE_FAILURE_DETAIL")))
        with patch_module_stubs({"hermes_cli.plugin_events": broadcast}):
            with self.assertLogs(ecosystem_hooks.__name__, level="DEBUG") as captured:
                result = ecosystem_hooks.kanban_task_completed(task_id="task")
        self.assertEqual(result["state"], "completed")
        self.assert_private_details_absent(captured)

    def test_warm_reviewer_home_and_fork_failures_are_classified_without_model_call(self) -> None:
        with patch.object(native_surfaces._runtime_paths, "default_hermes_home", side_effect=RuntimeError("PRIVATE_FAILURE_DETAIL")):
            with self.assertLogs(native_surfaces.__name__, level="DEBUG") as captured:
                self.assertIsNone(native_surfaces._safe_default_hermes_home())
        self.assert_private_details_absent(captured)
        context = SimpleNamespace(fork_session=Mock(side_effect=RuntimeError("PRIVATE_FAILURE_DETAIL")))
        with patch.object(native_surfaces, "configured_warm_reviewer_mode", return_value="on"):
            with self.assertLogs(native_surfaces.__name__, level="DEBUG") as captured:
                self.assertFalse(native_surfaces.maybe_run_warm_reviewer(context, side_question_token=object(), hermes_home="fixture"))
        self.assert_private_details_absent(captured)
        context.fork_session.assert_called_once()

    def test_warm_review_result_failure_is_classified_without_leaking_findings(self) -> None:
        def failing_wait(timeout=0):
            raise RuntimeError("PRIVATE_FAILURE_DETAIL")
        with self.assertLogs(native_surfaces.__name__, level="DEBUG") as captured:
            native_surfaces._deliver_warm_review(object(), "session", SimpleNamespace(wait=failing_wait))
        self.assert_private_details_absent(captured)

    def test_workspace_reader_failures_are_logged_before_standalone_fallback(self) -> None:
        context = SimpleNamespace(session_cwd=Mock(side_effect=RuntimeError("PRIVATE_FAILURE_DETAIL")))
        parent = ModuleType("agent")
        child = ModuleType("agent.runtime_cwd")
        child.resolve_context_cwd = Mock(side_effect=RuntimeError("PRIVATE_FAILURE_DETAIL"))
        child.resolve_agent_cwd = Mock(side_effect=RuntimeError("PRIVATE_FAILURE_DETAIL"))
        parent.runtime_cwd = child
        with TemporaryDirectory() as tmp:
            with patch_module_stubs({"agent": parent, "agent.runtime_cwd": child}), patch.object(native_surfaces.os, "getcwd", return_value=tmp):
                with self.assertLogs(native_surfaces.__name__, level="DEBUG") as captured:
                    result = native_surfaces._resolve_workspace_root(None, context)
            self.assertEqual(result, Path(tmp))
        self.assert_private_details_absent(captured)

    def test_dashboard_profile_fallback_failure_is_classified(self) -> None:
        parent = ModuleType("omh_desktop_bundle")
        parent.runtime_paths = SimpleNamespace(default_omh_home=Mock(side_effect=RuntimeError("PRIVATE_FAILURE_DETAIL")))
        with TemporaryDirectory() as tmp:
            home = Path(tmp) / "hermes"
            with (
                patch.object(plugin_api, "load_reader"),
                patch.object(plugin_api, "resolve_hermes_home", return_value=home),
                patch_module_stubs({"omh_desktop_bundle": parent}),
            ):
                with self.assertLogs(plugin_api.__name__, level="DEBUG") as captured:
                    self.assertIsNone(plugin_api._resolve_profile_omh_home(home, Path(tmp) / "bundle"))
                parent.runtime_paths.default_omh_home.assert_called_once_with()
        self.assert_private_details_absent(captured)
