"""Exercise the registered local request, execution, tool result and status callbacks."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from _local_package import load_local_package
from _platform_support import requires_secure_dir_io

load_local_package()

from omh.plugin_bundle.omh import local_session_status, register  # noqa: E402


class _Host:
    def __init__(self):
        self.hooks = {}
        self.middleware = {}
        self.tools = {}

    def register_tool(self, name, toolset, schema, handler, **kwargs):
        self.tools[name] = handler

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_middleware(self, name, callback):
        self.middleware[name] = callback


class LocalSessionStatusTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = root / "hermes"
        self.home.mkdir()
        (self.home / "config.yaml").write_text(
            "model:\n  provider: ollama\n  context_length: 32768\n", encoding="utf-8",
        )
        self.enterContext(mock.patch.dict(os.environ, {
            "HERMES_HOME": str(self.home), "OMH_HOME": str(root / "omh"),
            "OMH_LOCAL_MIDDLEWARE": "auto", "OMH_LOCAL_PROFILE": "auto",
        }))
        self.host = _Host()
        register(self.host)
        self.session = "local-status-test"
        self.addCleanup(self.host.hooks["on_session_finalize"], session_id=self.session)

    def _request(self, model="qwen:7b", provider="ollama", sid=None):
        kwargs = {
            "session_id": self.session if sid is None else sid, "model": model, "provider": provider,
            "request": {"model": model, "messages": [{"role": "user", "content": "private-input"}]},
        }
        self.host.middleware["llm_request"](**kwargs)
        return kwargs

    def _respond(self, response, **overrides):
        kwargs = self._request(**overrides)
        downstream = mock.Mock(return_value=response)
        self.assertIs(self.host.middleware["llm_execution"](next_call=downstream, **kwargs), response)
        downstream.assert_called_once_with()

    def _status(self, sid=None, args=None):
        result = self.host.tools["omh_status"](
            args or {}, session_id=self.session if sid is None else sid,
        )
        return json.loads(result).get("local_session")

    def _tool(self, name, result, *, command=None, status="ok"):
        self.host.hooks["transform_tool_result"](
            session_id=self.session, tool_name=name, status=status,
            args={"command": command} if command else {"path": "private-path.txt"},
            result=json.dumps(result),
        )

    def _run(self, output, code=0, command="python -m pytest -q"):
        self._tool("terminal", {"output": output, "exit_code": code}, command=command)

    def _start_edit(self, text, *, model="qwen:7b", provider="ollama"):
        self.host.hooks["pre_llm_call"](session_id=self.session, platform="cli", user_message=text)
        self._request(model=model, provider=provider)
        self._tool("write_file", {"bytes_written": 8})

    def _stop(self, paths, answer="Done.", attempt=0, platform="cli", coding=True):
        return self.host.hooks["pre_verify"](
            session_id=self.session, coding=coding, platform=platform, final_response=answer,
            changed_paths=paths, attempt=attempt,
        )

    def test_stop_reconciles_explicit_report_once_without_echoing_private_paths(self):
        from omh.plugin_bundle.omh.hooks import verify_hooks

        root = self.home.resolve()
        self._start_edit("Edit a file. Return JSON with changed_paths. Write JSON to `report.json`.")
        with mock.patch.object(verify_hooks, "turn_root", return_value=str(root)):
            result = self._stop(["private-name.txt"])
            self.assertEqual(result["action"], "continue")
            self.assertNotIn("private-name", result["message"])
            self.assertNotIn(verify_hooks.ROUND_END_SENTINEL, result["message"])
            self.assertIsNone(self._stop(["private-name.txt"], attempt=1))
            self.assertIsNone(self._stop(["private-name.txt"]))
        check = self._status()["first_stop_check"]
        self.assertEqual(check["findings"], ["deliverable_unobserved"])
        self.assertFalse(check["edited_since"])
        self._request()
        self._tool("write_file", {"bytes_written": 8})
        self.assertTrue(self._status()["first_stop_check"]["edited_since"])
        self._start_edit("Review the document.")
        self.assertIsNone(self._status()["first_stop_check"])
        self.assertIsNone(self._stop(["private-name.txt"]))

    @requires_secure_dir_io
    def test_stop_compares_the_observed_set_without_claiming_coverage(self):
        from omh.plugin_bundle.omh.hooks import verify_hooks

        root = self.home.resolve()
        (root / "one.txt").write_text("edited", encoding="utf-8")
        with mock.patch.object(verify_hooks, "turn_root", return_value=str(root)):
            for name in ("two.txt", "one.txt"):
                self._start_edit("Return JSON with changed_paths. Write JSON to `report.json`.")
                (root / "report.json").write_text(json.dumps({"changed_paths": [name]}), encoding="utf-8")
                result = self._stop(["one.txt", "report.json"])
                self.assertEqual(result is None, name == "one.txt")
                status = self._status()
                self.assertEqual(status["first_stop_check"]["findings"], [] if result is None else ["scope_mismatch"])
                self.assertEqual(status["target_coverage"], "unknown")

    def _snapshot_edit(self, name, before, after):
        from omh.plugin_bundle.omh import consistency_trigger

        root = self.home.resolve()
        path = root / name
        path.write_text(before, encoding="utf-8")
        with mock.patch.object(consistency_trigger, "_workspace_root", return_value=str(root)):
            consistency_trigger.snapshot_before_edit(
                {"session_id": self.session, "turn_id": "turn", "tool_name": "write_file"},
                {"path": str(path), "content": after},
            )
        path.write_text(after, encoding="utf-8")

    @requires_secure_dir_io
    def test_one_local_stop_reports_the_unedited_importer_and_the_requested_report(self):
        root = self.home.resolve()
        (root / "public.py").write_text('from prices import old_fee\n__all__ = ["old_fee"]\n', encoding="utf-8")
        (root / "consumer.py").write_text("from public import old_fee\nvalue = old_fee(2)\n", encoding="utf-8")
        self._start_edit("Rename old_fee. Return JSON with changed_paths. Write JSON to report.json.")
        self._snapshot_edit("prices.py", "def old_fee(x): return x + 1", "def fee(x): return x + 1")
        message = self._stop(["prices.py"])["message"]
        self.assertIn("public.py:1", message)
        self.assertIn("consumer.py:1", message)
        self.assertIn("changed_paths", message)
        self.assertNotIn(str(root), message)
        check = self._status()["first_stop_check"]
        self.assertEqual(check["findings"], ["stale_python_reference", "deliverable_unobserved"])
        self.assertNotIn("prices.py", json.dumps(check))
        self.assertIsNone(self._stop(["prices.py"], attempt=1))

    @requires_secure_dir_io
    def test_regression_and_protected_line_findings_are_advisory_and_not_test_results(self):
        self._start_edit("Fix the cost. Add a regression test. Preserve comments and string literals.")
        before = 'rates = {1: 3, 2: 9}\n# old note\ndef cost(q, unit): return q * rates[unit]\n'
        self._snapshot_edit("cost.py", before, before.replace(" * rates[unit]", "").replace("old note", "private"))
        message = self._stop(["cost.py"])["message"]
        self.assertIn("cost.py:2 comment", message)
        self.assertNotIn("private", message)
        self.assertNotIn("old note", message)
        status = self._status()
        self.assertCountEqual(status["first_stop_check"]["findings"],
                              ["lookup_factor_removed", "comments_changed", "regression_test_edit_missing"])
        self.assertNotEqual(status["post_edit_test"], "passed")

    def test_ordinary_edits_and_cloud_requests_do_not_trigger_regression_checks(self):
        with mock.patch.object(local_session_status.local_regression, "inspect_regression") as regressions:
            self._start_edit("Change the fee rules.")
            self._stop(["rates.py"])
            self._start_edit("Add regression tests.", model="remote-model", provider="openai")
            with mock.patch.object(local_session_status.local_references, "inspect_references") as references:
                self._stop(["rates.py"])
                references.assert_not_called()
            regressions.assert_not_called()

    def test_test_claim_needs_positive_evidence_after_the_latest_edit(self):
        self._start_edit("Fix the error.")
        self._run("1 passed in 1.0s")
        self._tool("patch", {"success": True})
        result = self._stop(["notes.txt"], "Tests passed.")
        self.assertIn("No passing test", result["message"])
        self.assertEqual(self._status()["first_stop_check"]["findings"], ["unverified_test_claim"])
        self._start_edit("Fix the error.")
        self._run("2 passed in 1.0s")
        self.assertIsNone(self._stop(["notes.txt"], "Tests passed."))
        self._start_edit("Fix the error.")
        self.assertIsNone(self._stop(["notes.txt"], "I cannot confirm whether tests passed."))

    def test_failed_check_blocks_an_unqualified_completion_but_allows_an_honest_stop(self):
        self._start_edit("Fix the error.")
        self._run("1 failed in 0.2s", 1)
        note = self._stop(["notes.txt"], "Fixed.")
        self.assertIn("last observed test run failed", note["message"])
        self._start_edit("Fix the error.")
        self._run("1 failed in 0.2s", 1)
        self.assertIsNone(self._stop(["notes.txt"], "The tests still fail."))

    def test_stop_requires_current_local_edits_and_an_interactive_coding_turn(self):
        request = "Write JSON to `report.json`."
        self._start_edit(request)
        self.assertIsNone(self._stop(["one.txt"], platform="subagent"))
        self.assertIsNone(self._stop(["one.txt"], coding=False))
        self.assertIsNone(self._stop([]))
        self.host.hooks["pre_llm_call"](session_id=self.session, platform="cli", user_message=request)
        self._request()
        self.assertIsNone(self._stop(["one.txt"]))
        self._start_edit(request, provider="openai", model="gpt-4o")
        self.assertIsNone(self._stop(["one.txt"]))
        self.host.hooks["on_session_reset"](session_id=self.session)
        self._request()
        self._tool("write_file", {"bytes_written": 5})
        self.assertIsNone(self._stop(["one.txt"]))

    def test_distinguishes_config_request_server_and_missing_metadata(self):
        self._respond({"model": "group/qwen-v2", "context_length": 8192, "usage": {"prompt_tokens": 12}})
        status = self._status()
        self.assertEqual(status["requested_model"], "qwen:7b")
        self.assertEqual(status["reported_model"], "group/qwen-v2")
        self.assertIs(status["model_match"], False)
        self.assertEqual(status["configured_context_tokens"], 32768)
        self.assertEqual(status["reported_context_tokens"], 8192)
        self.assertEqual(status["response_status"], "received")
        self._respond(SimpleNamespace(model="qwen:7b", usage={"total_tokens": 27}))
        status = self._status()
        self.assertIs(status["model_match"], True)
        self.assertIsNone(status["reported_context_tokens"])
        self._respond({"usage": {"prompt_tokens": 1024}, "max_tokens": 4096})
        status = self._status()
        self.assertIsNone(status["model_match"])
        self.assertIsNone(status["reported_model"])
        self.assertIsNone(status["reported_context_tokens"])

    def test_interrupted_request_stream_and_late_reply_do_not_reuse_an_earlier_result(self):
        self._respond({"model": "prior", "num_ctx": 1024})
        kwargs = self._request()
        with self.assertRaises(TimeoutError):
            self.host.middleware["llm_execution"](next_call=mock.Mock(side_effect=TimeoutError), **kwargs)
        self.assertIsNone(self._status()["reported_model"])
        self.assertEqual(self._status()["response_status"], "failed")
        self._respond({"error": {"message": "private-error"}, "model": "failed", "num_ctx": 8192})
        self.assertEqual(self._status()["response_status"], "failed")
        self.assertIsNone(self._status()["reported_context_tokens"])
        self.assertIsNone(self._status()["reported_model"])
        stream = iter(["chunk"])
        self._respond(stream)
        self.assertEqual(next(stream), "chunk")
        self.assertIsNone(self._status()["reported_model"])

        def late_reply():
            self._respond({"model": "new-response"}, model="new")
            return {"model": "stale"}

        self.host.middleware["llm_execution"](next_call=late_reply, **self._request())
        self.assertEqual(self._status()["reported_model"], "new-response")

    def test_later_model_does_not_take_credit_for_a_previous_edit(self):
        self._respond({"model": "editor-actual"}, model="editor")
        self._tool("patch", {"success": True, "files_modified": ["private-source"]})
        self._respond({"model": "reviewer-actual"}, model="reviewer")
        status = self._status()
        self.assertEqual(status["last_edit_requested_model"], "editor")
        self.assertEqual(status["last_edit_reported_model"], "editor-actual")
        self.assertEqual(status["reported_model"], "reviewer-actual")

    def test_stale_execution_and_tool_callback_never_attribute_a_change_to_a_newer_model(self):
        old = dict(self._request(model="previous"), api_request_id="old")
        current = dict(self._request(model="new"), api_request_id="new")
        self.host.middleware["llm_request"](**current)
        self.host.middleware["llm_execution"](next_call=lambda: {"model": "new"}, **current)
        self.host.middleware["llm_execution"](next_call=lambda: {"model": "previous"}, **old)
        self.host.hooks["transform_tool_result"](
            api_request_id="old", session_id=self.session, tool_name="patch", status="ok",
            args={"path": "private-path.txt"}, result=json.dumps({"success": True, "files_modified": ["x"]}),
        )
        status = self._status()
        self.assertEqual(status["reported_model"], "new")
        self.assertIsNone(status["last_edit_reported_model"])
        self.assertIsNone(status["last_edit_requested_model"])

    def test_tracks_only_test_outcomes_after_an_observed_edit_across_turns(self):
        self._request()
        self._tool("read_file", {"content": "private-source", "total_lines": 1})
        self._run("1 passed in 1s")
        self.assertEqual(self._status()["last_successful_file_tool"], "read_file")
        self.assertEqual(self._status()["post_edit_test"], "no_edit_observed")
        self._tool("patch", {"success": True, "files_modified": ["private-source"]})
        self.assertEqual(self._status()["post_edit_test"], "not_observed")
        self._run("1 failed in 1s", 1)
        self.assertEqual(self._status()["post_edit_test"], "failed")
        self._request()
        self._run("Ran 2 tests in 0.003s\n\nOK", command="PYTHONPATH=tests uv run python -m unittest tests.test_local_setup")
        self.assertEqual(self._status()["post_edit_test"], "passed")
        self.assertEqual(self._status()["target_coverage"], "unknown")
        self._tool("patch", {"success": True, "no_change": True})
        self._tool("patch", {"success": False, "error": "old_string did not match"}, status="error")
        self._tool("lsp_rename", {"applied": False, "ok": True})
        self.assertEqual(self._status()["post_edit_test"], "passed")
        self._tool("write_file", {"bytes_written": 15})
        self.assertEqual(self._status()["last_edit_tool"], "write_file")
        self.assertEqual(self._status()["post_edit_test"], "not_observed")
        self._run("3 passed in 1s")
        self.assertEqual(self._status()["post_edit_test"], "passed")
        self._tool("lsp_rename", {"applied": True, "ok": True})
        self.assertEqual(self._status()["last_edit_tool"], "lsp_rename")
        self.assertEqual(self._status()["post_edit_test"], "not_observed")
        self.assertNotIn("private-", json.dumps(self._status()))

    def test_plain_text_shell_exit_code_and_zero_tests_cannot_establish_a_pass(self):
        self._request()
        self._tool("patch", {"success": True, "diff": "private-source"})
        for output, code, command in (
            ("OK", 0, "pytest"),
            ("Ran 0 tests in 0s\n\nOK", 0, "python -m unittest"),
            ("1 passed\nRan 0 tests in 0s\n\nOK", 0, "python -m unittest discover"),
            ("1 passed\n1 skipped in 0.1s", 0, "pytest -s"),
            ("Ran 3 tests in 1s\nOK\nRan 0 tests in 0s\nOK", 0, "python -m unittest"),
            ("Ran 1 test in 0s\n\nOK (skipped=1)", 0, "python -m unittest"),
            ("0 passed", 0, "pytest"),
            ("expected text contained 1 passed in 1s\nno tests ran", 0, "pytest"),
            ("1 passed", None, "pytest"),
            ("1 passed", 0, "echo pytest"),
            ("1 passed", 0, "pytest || echo '1 passed'"),
            ("1 passed", 1, "pytest"),
            ("1 failed, 1 passed", 0, "pytest"),
        ):
            with self.subTest(output=output, code=code, command=command):
                self._run(output, code, command)
                self.assertNotEqual(self._status()["post_edit_test"], "passed")

    def test_host_session_and_profile_own_the_record_and_teardown_clears_it(self):
        self._respond({"model": "original"})
        spoof = {"observation": {"session_id": self.session}, "session_id": self.session}
        self.assertIsNone(self._status(sid="another", args=spoof))
        self.assertIsNone(self._status(sid="", args=spoof))
        with mock.patch.dict(os.environ, {"HERMES_HOME": str(self.home.parent / "another-profile")}):
            self.assertIsNone(self._status())
            self._respond({"model": "second"})
            self.assertEqual(self._status()["reported_model"], "second")
            self.host.hooks["on_session_finalize"](session_id=self.session)
            self.assertIsNone(self._status())
        self.assertEqual(self._status()["reported_model"], "original")
        self.host.hooks["on_session_reset"](session_id=self.session)
        self.assertIsNone(self._status())
        self._request()
        self._request(model="claude", provider="anthropic")
        self.assertIsNone(self._status())

    def test_sensitive_labels_and_untrusted_context_lengths_stay_out_of_status(self):
        for label in ("sk-not-a-real-key", "https://host/a?token=private", "/home/private/models", "secret-key",
                      "owner/SK-private", "bearer:private", "api-key-private", "A" * 64):
            self._respond({"model": label, "num_ctx": True}, model=label)
            status = self._status()
            self.assertIsNone(status["reported_model"])
            self.assertIsNone(status["requested_model"])
            self.assertIsNone(status["reported_context_tokens"])

    def test_bounded_session_history_drops_oldest(self):
        self._request()
        with mock.patch.object(local_session_status, "MAX_SESSIONS", 2):
            self._request(sid="child")
            self._request(sid="other")
            self.addCleanup(self.host.hooks["on_session_finalize"], session_id="child")
            self.addCleanup(self.host.hooks["on_session_finalize"], session_id="other")
            self.assertIsNone(self._status())
            self.assertEqual(self._status(sid="child")["requested_model"], "qwen:7b")
