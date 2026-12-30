"""Exercise Hermes hook sequences with fresh homes and ordinary project tasks."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import _load_local_omh  # noqa: F401
from omh.plugin_bundle.omh.hooks import llm_hooks, result_transforms, tool_hooks, verify_hooks


class ChangeChecks(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {
            "OMH_HOME": str(tmp / "omh"), "HERMES_HOME": str(tmp / "hermes"),
            "OMH_LOCAL_PROFILE": "off", "OMH_SOURCE_POLICY": "off", "OMH_RUN_BUDGET_SECONDS": "",
        }))
        self.session = self.id()
        self.turn = "initial"

    def begin(self, message="Implement a timeout and optional page limit for the listing API", **extra):
        return (llm_hooks.pre_llm_call(
            session_id=self.session, turn_id=self.turn, user_message=message,
            platform="oneshot", model="custom", **extra,
        ) or {}).get("context", "")

    def tool(self, name, args, result, **extra):
        original = json.dumps(result)
        out = result_transforms.transform_tool_result(
            session_id=self.session, turn_id=self.turn, tool_name=name, args=args,
            result=original, **extra,
        )
        return json.loads(out or original).get("omh_run_check", "")

    def edit(self, path="src/listing.ts"):
        return self.tool("write_file", {"path": path}, {"bytes_written": 813, "files_modified": [path]})

    def stop(self, attempt=0, coding=False):
        answer = verify_hooks.pre_verify(session_id=self.session, platform="oneshot", model="custom",
                                         coding=coding, attempt=attempt, changed_paths=["src/listing.ts"])
        return (answer or {}).get("message", "")

    def test_fresh_home_uses_observed_imports_and_checks_contract_even_without_coding_posture(self):
        self.begin()
        self.tool("read_file", {"path": "ui/page.ts"}, {"content": "import {list} from '../src/listing';"})
        self.tool("read_file", {"path": "tests/listing.spec.ts"}, {"content": "private file text"})
        self.tool("read_file", {"path": "../other.ts"}, {"content": "import * from 'listing'"})
        note = self.edit()
        for expected in ("ui/page.ts", "tests/listing.spec.ts", "beyond the limit", "omitted", "cleanup", "typecheck"):
            self.assertIn(expected, note)
        self.assertNotIn("private file text", note)
        self.assertNotIn("other.ts", note)
        self.assertEqual(self.edit(), "")
        stop = self.stop()
        self.assertIn("public behavior", stop)
        self.assertIn("Test evidence is missing", stop)
        self.assertEqual(self.stop(1), "")

    def test_new_turn_discards_prior_request_and_old_results(self):
        self.begin()
        self.edit()
        self.turn = "later"
        self.begin("Explain this change")
        self.assertEqual(self.stop(), "")

    def test_masked_failure_is_not_a_pass_or_a_known_baseline(self):
        self.begin("Fix the listing API")
        self.edit()
        self.tool("terminal", {"command": "pytest | tail"}, {"output": "1 failed, 2 passed", "exit_code": 0})
        stop = self.stop(coding=True)
        self.assertIn("Test evidence is failed", stop)
        self.assertIn("pre-edit baseline", stop)
        self.assertNotIn("Do not re-run tests", stop)

    def test_successful_edit_after_passing_test_invalidates_it(self):
        self.begin()
        self.edit()
        self.edit("tests/listing.spec.ts")
        self.tool("terminal", {"command": "npx vitest run"}, {"output": "Tests  3 passed", "exit_code": 0})
        self.assertEqual(self.stop(), "")
        self.edit()
        self.assertIn("stale", self.stop())

    def test_opaque_shell_command_invalidates_pass_but_read_only_command_does_not(self):
        self.begin("Fix the listing function")
        self.edit()
        self.tool("terminal", {"command": "pytest"}, {"exit_code": 0, "output": "3 passed"})
        self.tool("terminal", {"command": "git status"}, {"exit_code": 0, "output": "clean"})
        self.assertEqual(self.stop(), "")
        self.tool("terminal", {"command": "sed -i s/20/10/ src/listing.ts"}, {"exit_code": 0, "output": ""})
        self.assertIn("stale", self.stop())

    def test_shell_only_edit_gets_a_behavior_check_on_the_native_command_result(self):
        self.begin()
        with patch.object(verify_hooks, "shell_changed_files", return_value=("listing.py",)):
            note = verify_hooks.shell_round_end_note(self.session, self.turn)
        self.assertIn("public behavior", note)
        self.assertIn("pytest", note)

    def test_shell_only_fix_gets_one_recheck_even_without_import_hints(self):
        self.begin("Fix the listing function")
        with patch.object(verify_hooks, "shell_changed_files", return_value=("listing.py",)):
            self.assertIn("runner exit", verify_hooks.shell_round_end_note(self.session, self.turn))
            self.assertEqual(verify_hooks.shell_round_end_note(self.session, self.turn), "")

    def test_native_probe_is_not_misreported_as_missing(self):
        self.begin("Fix the listing function")
        self.edit("listing.py")
        self.tool("omh_gather_evidence", {"commands": ["pytest"]}, {
            "schema_version": "omh_evidence_probe/v1",
            "results": [{"evidence_type": "observed_local_command", "output_tail": "3 passed",
                         "exit_code": 0, "command": "pytest"}],
        })
        self.assertEqual(self.stop(), "")

    def test_no_change_and_error_are_not_mutations(self):
        self.begin()
        for result in ({"error": "bad path"}, {"success": True, "no_change": True}, {"success": False}):
            self.assertEqual(self.tool("patch", {"path": "page.go"}, result), "")
        self.assertEqual(self.stop(), "")

    def test_quoted_requirement_opt_out_and_child_boundaries(self):
        for options in ({"parent_session_id": "main"}, {"include_omh_awareness": False}):
            self.begin(**options)
            self.assertEqual(self.edit(), "")
            self.assertEqual(self.stop(), "")
        self.begin("Add a function but do not run tests")
        self.assertEqual(self.edit(), "")
        self.assertEqual(self.stop(), "")
        self.begin("Explain this example\n```\nImplement a feature\n```")
        self.assertEqual(self.edit(), "")

    def test_policy_applies_before_tool_dispatch(self):
        with patch.dict(os.environ, {"OMH_SOURCE_POLICY": "repo-first"}):
            blocked = tool_hooks.pre_tool_call(session_id=self.session, tool_name="terminal",
                                               args={"command": "curl https://example.org"})
            self.assertEqual(blocked["action"], "block")

    def test_budget_and_model_failures_are_delivered_to_tool_results(self):
        with patch.dict(os.environ, {"OMH_RUN_BUDGET_SECONDS": "60"}):
            self.assertIn("60 seconds", self.begin())
        ids = dict(session_id=self.session, model="custom", turn_id=self.turn)
        verify_hooks.pre_api_request(**ids)
        verify_hooks.post_api_request(**ids, response={"assistant_message": {"content": "partial"}}, finish_reason="length")
        note = self.tool("terminal", {"command": "pwd"}, {"exit_code": 0, "output": "/workspace"})
        self.assertIn("output limit", note)
        verify_hooks.api_request_error(**ids, error={"message": "repetition detected"})
        self.assertIn("Repeated output", self.stop())
