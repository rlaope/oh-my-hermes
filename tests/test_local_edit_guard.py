"""Local file-tool proposals and observed results through the registered plugin."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _module_patch import patch_modules
from _platform_support import requires_secure_dir_io, requires_symlinks
from test_local_session_status import _Host

load_local_package()

from omh.plugin_bundle.omh import consistency_trigger, local_session_status, register  # noqa: E402

_REPORT = "Return JSON with changed_paths. Write JSON to report.json."
_RENAME = "Rename cost to price. Preserve comments and string literals."
_SOURCE = '# cost\nmsg = "cost"\nvalue = cost()\n'
_CHANGED = _SOURCE.replace("cost", "price")


@requires_secure_dir_io
class LocalEditGuardTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "hermes"
        self.home.mkdir()
        (self.home / "config.yaml").write_text("model:\n  provider: ollama\n", encoding="utf-8")
        self.enterContext(patch.dict(os.environ, {
            "HERMES_HOME": str(self.home), "OMH_HOME": str(self.root / "omh"),
            "OMH_LOCAL_MIDDLEWARE": "auto", "OMH_LOCAL_PROFILE": "auto",
            "TERMINAL_CWD": str(self.root),
        }))
        self.backend = SimpleNamespace(
            _resolve_base_dir=lambda task, container_paths: self.root,
            _terminal_env_type_for_task=lambda task: "local", _uses_container_paths=lambda task: False,
        )
        self.enterContext(patch_modules({"tools.file_tools_paths": self.backend}))
        self.enterContext(patch.object(consistency_trigger, "_workspace_root", return_value=str(self.root)))
        self.host = _Host()
        register(self.host)
        self.ids = {"session_id": "local-guard", "turn_id": "edit", "task_id": "guard"}
        self.addCleanup(self.host.hooks["on_session_finalize"], **self.ids)
        self.addCleanup(consistency_trigger.discard_snapshots, self.ids["session_id"])
        (self.root / "fees.py").write_text(_SOURCE, encoding="utf-8")

    def start(self, text, *, provider="ollama", **options):
        self.host.hooks["pre_llm_call"](**self.ids, user_message=text, **{"platform": "cli", **options})
        self.host.middleware["llm_request"](
            **self.ids, request={"model": "x", "messages": []}, model="x", provider=provider,
        )

    def propose(self, name, args, **options):
        return self.host.middleware["tool_request"](tool_name=name, args=args, **{**self.ids, **options})

    def write(self, path, content):
        args = {"path": path, "content": content}
        proposal = self.propose("write_file", args)
        effective = proposal["args"] if proposal else args
        self.assertEqual(args["content"], content)
        self.assertEqual(effective["path"], path)
        consistency_trigger.snapshot_before_edit({**self.ids, "tool_name": "write_file"}, effective)
        size = (self.root / path).write_bytes(effective["content"].encode())
        hint = self.host.hooks["transform_tool_result"](
            **self.ids, tool_name="write_file", args=effective, result=json.dumps({"bytes_written": size}), status="ok",
        )
        return hint or ""

    def stop(self, files):
        return local_session_status.first_stop_note(self.ids["session_id"], files, str(self.root), "Done.")

    def next_request(self, *, role="tool", call=2, **options):
        messages = [{"role": role, "content": "original"}]
        response = self.host.middleware["llm_request"](
            **{**self.ids, **options}, request={"model": "x", "messages": messages},
            model="x", provider="ollama", api_call_count=call,
        )
        self.assertEqual(messages, [{"role": role, "content": "original"}])
        return response["request"]["messages"][-1]["content"] if response else "original"

    def read(self, path, content, **options):
        return self.host.hooks["transform_tool_result"](
            **{**self.ids, **options}, tool_name="read_file", args={"path": path},
            result=json.dumps({"content": content}), status="ok",
        ) or ""

    def test_rename_preview_requires_a_complete_same_turn_read_of_the_named_file(self):
        source = "def cost(x):\n    return x + 1\n"
        (self.root / "fees.py").write_bytes(source.encode())
        (self.root / "client.py").write_bytes(b"from fees import cost\nprint(cost(1))\n")
        request = "Rename the module-level function cost in fees.py to price. Preserve comments and strings."
        self.start(request)
        for path, value in [("client.py", source), ("fees.py", "1|def cost(x):"),
                            ("fees.py", source.replace("x + 1", "[redacted]"))]:
            self.assertNotIn("Before editing", self.read(path, value))
        self.assertNotIn("Before editing", self.read("fees.py", source, turn_id="another"))
        self.backend._terminal_env_type_for_task = lambda task: "ssh"
        self.assertNotIn("Before editing", self.read("fees.py", source))
        self.backend._terminal_env_type_for_task = lambda task: "local"
        note = self.read("fees.py", "1|def cost(x):\n2|    return x + 1")
        self.assertIn("client.py:1 import", note)
        self.assertIn("client.py:2 use", note)
        self.assertNotIn("Before editing", self.read("fees.py", source))
        self.assertEqual(self.stop(["fees.py"]), "")
        self.start(request)
        self.assertIn("Before editing", self.read("fees.py", source))

    def test_verified_example_requires_regression_request_and_respects_scope(self):
        source = ('import re\nRX = re.compile(r"^([0-9]+)([pb])$")\nFACTORS = {"p": 6, "b": 4}\n'
                  'def cost(s):\n    m = RX.match(s)\n    return int(m.group(1)) * FACTORS[m.group(2)]\n')
        (self.root / "fees.py").write_bytes(source.encode())
        request = "cost('3p') in fees.py returns 18, but it must return 6. Fix it."
        for tail in ["", " Add a regression test. Only edit `checks.py`."]:
            self.start(request + tail)
            self.assertNotIn("original multiplication", self.read("fees.py", source))
        self.start(request + " Add a regression test.")
        self.assertIn("'p' from 6 to 2", self.read("fees.py", source))
        self.assertNotIn("original multiplication", self.read("fees.py", source))

    def start_correction(self, report='{"changed_paths":["fees.py"],"note":"private"}'):
        self.start(_REPORT)
        self.write("fees.py", _CHANGED)
        self.write("report.json", report)
        self.stop(["fees.py", "report.json"])
        return self.write("client.py", "import fees")

    def test_correction_batch_shows_one_final_inventory_only_on_the_next_tool_request(self):
        first = self.start_correction()
        second = self.write("consumer.py", "import client")
        self.assertIn("stale", first)
        self.assertNotIn("stale", second)
        for hint in (first, second):
            self.assertNotIn("client.py", hint)
        for opts in [{"role": "user"}, {"call": 1}, {"turn_id": "other"}, {"session_id": "another"}]:
            self.assertNotIn("client.py", self.next_request(**opts))
        tail = self.next_request()
        self.assertIn('{"changed_paths": ["client.py", "consumer.py", "fees.py"]}', tail)
        self.assertNotIn("private", tail)
        self.assertNotIn("client.py", self.next_request())
        self.assertEqual(json.loads((self.root / "report.json").read_bytes())["changed_paths"], ["fees.py"])

    def test_large_batch_spends_one_reminder_and_can_target_explicit_dotfile(self):
        self.start("Return JSON with changed_paths. Write JSON to `.changes.json`.")
        self.write(".changes.json", '{"changed_paths":[]}')
        self.stop([".changes.json"])
        for name in "abcd":
            self.write(name + ".py", "x = 1")
        tail = self.next_request()
        self.assertIn(".changes.json", tail)
        self.assertIn('["a.py", "b.py", "c.py", "d.py"]', tail)
        for name in "ef":
            self.write(name + ".py", "x = 1")
            self.assertIn(name + ".py", self.next_request())
        self.write("g.py", "x = 1")
        self.assertNotIn("g.py", self.next_request())

    def test_correction_never_advertises_an_implicit_hidden_source(self):
        self.start_correction()
        self.write(".hidden.py", "import client")
        self.assertNotIn("hidden", self.next_request())

    def test_correction_does_not_repeat_a_manual_update_or_superseded_claim(self):
        self.start_correction()
        self.write("report.json", '{"changed_paths":["client.py","fees.py"]}')
        self.assertNotIn("client.py", self.next_request())
        self.write("later.py", "import client")
        (self.root / "report.json").write_bytes(b'{"changed_paths":["unseen.py"]}')
        self.assertNotIn("later.py", self.next_request())

    def test_unknown_claim_or_untracked_operation_prevents_correction(self):
        hint = self.start_correction('{"changed_paths":["other.py"]}')
        self.assertIn("unfinished edits", hint)
        self.assertNotIn("client.py", self.next_request())
        self.write("report.json", '{"changed_paths":["client.py","fees.py"]}')
        self.write("later.py", "import fees")
        self.propose("terminal", {"command": "pwd"})
        self.assertNotIn("later.py", self.next_request())

    def test_rename_repair_precedes_approval_and_does_not_write(self):
        self.start(_RENAME)
        proposed = self.propose("patch", {"file_path": "fees.py", "old_str": _SOURCE, "new_str": _CHANGED})
        self.assertIn("preserve_python_text", proposed["reason"])
        self.assertEqual(proposed["args"], {
            "path": "fees.py", "old_string": _SOURCE, "new_string": _SOURCE.replace("cost()", "price()"),
        })
        self.assertEqual((self.root / "fees.py").read_bytes(), _SOURCE.encode())
        self.assertEqual(self.stop(["fees.py"]), "")

    def test_no_repair_for_other_turn_profile_or_child(self):
        args = {"path": "fees.py", "content": _CHANGED}
        self.start(_RENAME)
        for option in [{"turn_id": "other"}, {"hermes_home": str(self.root / "another")}, {"session_id": "unknown"}]:
            self.assertIsNone(self.propose("write_file", args, **option))
        for option in [{"platform": "subagent"}, {"parent_session_id": "parent"}, {"provider": "openai"}]:
            self.start(_RENAME, **option)
            self.assertIsNone(self.propose("write_file", args))
        self.start("Rename cost to price.")
        self.assertIsNone(self.propose("write_file", args))
        self.start(_RENAME)
        self.host.hooks["on_session_reset"](**self.ids)
        self.assertIsNone(self.propose("write_file", args))

    def test_host_must_confirm_a_local_filesystem_before_any_repair(self):
        args = {"path": "fees.py", "content": _CHANGED}
        self.start(_RENAME + " " + _REPORT)
        for name in ("ssh", "device", "docker", "unknown"):
            self.backend._terminal_env_type_for_task = lambda task: name
            self.assertIsNone(self.propose("write_file", args))
        self.backend._terminal_env_type_for_task = lambda task: "local"
        self.backend._uses_container_paths = lambda task: True
        self.assertIsNone(self.propose("write_file", args))
        with patch_modules({"tools.file_tools_paths": None}):
            self.assertIsNone(self.propose("write_file", args))

    def test_repair_requires_confirmed_observation_and_known_claims(self):
        self.start(_REPORT)
        raw = {"path": "report.json", "content": '{"changed_paths":[]}'}
        self.assertIsNone(self.propose("write_file", raw))
        self.host.hooks["transform_tool_result"](
            **self.ids, tool_name="write_file", args=raw, result='{"error":"denied"}', status="error",
        )
        self.write("fees.py", _CHANGED)
        untracked = '{"changed_paths":["external.py"]}'
        self.write("report.json", untracked)
        self.assertEqual((self.root / "report.json").read_text(), untracked)
        self.assertIn("changed_paths", self.stop(["fees.py", "report.json"]))

    def test_failed_patch_is_excluded_without_losing_earlier_edits(self):
        self.start(_REPORT)
        self.write("fees.py", _CHANGED)
        self.write("report.json", '{"changed_paths":["fees.py"]}')
        args = {"path": "exports.py", "old_string": "previous", "new_string": "current"}
        self.propose("patch", args)
        self.host.hooks["transform_tool_result"](
            **self.ids, tool_name="patch", args=args, result='{"success":false}', status="error",
        )
        self.write("cases.py", "checks = 2")
        self.write("report.json", '{"changed_paths":["exports.py", "cases.py"]}')
        self.assertEqual(json.loads((self.root / "report.json").read_text()),
                         {"changed_paths": ["cases.py", "fees.py"]})

    def test_stale_feedback_tracks_each_distinct_batch_inventory_with_a_bound(self):
        self.start(_REPORT)
        self.write("report.json", '{"changed_paths":[]}')
        self.assertIn('["a.py"]', self.write("a.py", "a = 1"))
        self.assertNotIn("stale", self.write("a.py", "a = 2"))
        self.assertIn('["a.py", "b.py"]', self.write("b.py", "b = 2"))
        self.assertIn("stale", self.write("c.py", "c = 3"))
        self.assertNotIn("stale", self.write("d.py", "d = 4"))

    def test_stale_report_shows_a_bounded_field_update_without_echoing_the_report(self):
        self.start(_REPORT)
        self.write("fees.py", _CHANGED)
        report = '{"changed_paths":["fees.py"],"note":"internal summary"}'
        self.write("report.json", report)
        hint = self.write("caller.py", "from fees import price")
        self.assertIn("call write_file again", hint)
        self.assertIn('{"changed_paths": ["caller.py", "fees.py"]}', hint)
        self.assertNotIn("internal summary", hint)
        self.assertEqual((self.root / "report.json").read_text(), report)
        sensitive = self.write("sk-abcdefgh.py", "x = 1")
        self.assertNotIn("sk-abcdefgh", sensitive)
        self.assertNotIn('{"changed_paths":', sensitive)

    def test_unobserved_claim_is_not_treated_as_a_previous_matching_report(self):
        self.start(_REPORT)
        self.write("fees.py", _CHANGED)
        self.write("report.json", '{"changed_paths":["fees.py"]}')
        raw = '{"changed_paths":["fees.py","pending.py"]}'
        for hint in [self.write("report.json", raw), self.write("caller.py", "value = 1")]:
            self.assertIn("unfinished edits", hint)
            for value in ("write_file", "changed_paths =", "fees.py", "pending.py", "caller.py", "report.json"):
                self.assertNotIn(value, hint)
        self.assertEqual((self.root / "report.json").read_text(), raw)

    def test_missing_report_feedback_uses_only_known_non_sensitive_paths(self):
        self.start(_REPORT)
        self.write("fees.py", _CHANGED)
        self.assertIn('changed_paths = ["fees.py"]', self.stop(["fees.py"]))
        self.start(_REPORT)
        self.write("fees.py", _SOURCE)
        self.assertNotIn("fees.py", self.stop(["external.py", "fees.py"]))
        self.start(_REPORT)
        self.write("sk-abcdefgh.py", "x = 1")
        self.assertNotIn("sk-abcdefgh", self.stop(["sk-abcdefgh.py"]))

    def test_later_restoration_invalidates_the_report_and_correction_excludes_the_file(self):
        self.start(_REPORT)
        self.write("fees.py", _CHANGED)
        self.write("other.py", "")
        self.write("report.json", '{"changed_paths":["fees.py","other.py"]}')
        paths = ["report.json", "other.py", "fees.py"]
        self.assertEqual(self.stop(paths), "")
        consistency_trigger.discard_snapshots(self.ids["session_id"])
        hint = self.write("fees.py", _SOURCE)
        self.assertIn("stale", hint)
        self.write("report.json", '{"note":"ok", "changed_paths":["fees.py", "other.py"]}')
        self.assertEqual((self.root / "report.json").read_text(), '{"note":"ok", "changed_paths":["other.py"]}')
        status = local_session_status.snapshot(**self.ids)["first_stop_check"]
        self.assertEqual(status, {"observed_path_count": 3, "findings": [], "edited_since": True})

    def test_restored_test_does_not_satisfy_request_and_restored_writes_still_count_for_scope(self):
        self.start("Add a regression test. Only edit `fees.py`. " + _REPORT)
        (self.root / "test_fees.py").write_bytes(b"")
        self.write("test_fees.py", "def test_cost(): assert price() == 2\n")
        self.write("test_fees.py", "")
        self.write("report.json", '{"changed_paths":["test_fees.py"]}')
        self.assertEqual(json.loads((self.root / "report.json").read_text()), {"changed_paths": []})
        self.stop(["test_fees.py", "report.json"])
        status = local_session_status.snapshot(**self.ids)["first_stop_check"]
        self.assertCountEqual(status["findings"], ["outside_requested_paths", "regression_test_edit_missing"])

    def test_other_mutators_disable_automatic_inventory_repair(self):
        for name, args in [("terminal", {"command": "build"}), ("other_tool", {}), ("patch", {"patch": "unknown"})]:
            self.start(_REPORT)
            self.write("fees.py", _CHANGED)
            self.propose(name, args)
            self.assertIsNone(self.propose("write_file", {"path": "report.json", "content": '{"changed_paths":[]}'}))

    @requires_symlinks
    def test_unsafe_report_target_is_never_repaired(self):
        self.start(_REPORT)
        self.write("fees.py", _CHANGED)
        (self.root / "report.json").symlink_to(self.root / "fees.py")
        self.assertIsNone(self.propose("write_file", {"path": "report.json", "content": '{"changed_paths":[]}'}))

    def test_warns_once_per_regression_risk_after_observed_write(self):
        old = "rates = {1: 3, 2: 9}\ndef cost(q, unit): return q * rates[unit]\n"
        (self.root / "fees.py").write_text(old)
        self.start("Add regression tests.")
        changed = old.replace(" * rates[unit]", "")
        self.assertIn("scaling lookup", self.write("fees.py", changed))
        self.assertNotIn("scaling lookup", self.write("fees.py", changed + "\n"))
        self.assertIn("scaling lookup", self.stop(["fees.py"]))
        self.assertNotIn("original bytes", self.write("fees.py", old))

    def test_restored_lookup_warns_once_before_the_requested_report_is_written(self):
        old = "rates = {1: 3, 2: 9}\ndef cost(q, unit): return q * rates[unit]\n"
        (self.root / "fees.py").write_text(old)
        self.start("Add a regression test. " + _REPORT)
        with patch("omh.plugin_bundle.omh.local_deliverable.inspect_deliverable") as inspect:
            self.assertIn("scaling lookup", self.write("fees.py", old.replace(" * rates[unit]", "")))
            hint = self.write("fees.py", old)
            self.assertIn("original bytes", hint)
            self.assertIn("regression test", hint)
            self.assertIn("JSON", hint)
            self.assertNotIn("fees.py", hint)
            self.assertNotIn("rates", hint)
            self.assertNotIn("original bytes", self.write("fees.py", old))
            inspect.assert_not_called()
        self.assertFalse((self.root / "report.json").exists())

    def test_restoring_a_calculation_can_restore_the_original_defect(self):
        old = "rates = {1: 3, 2: 9}\ndef cost(q, unit): return q * rates[unit]\n"
        (self.root / "fees.py").write_text(old)
        self.start("Add a regression test. " + _REPORT)
        self.write("fees.py", old.replace(" * rates[unit]", ""))
        self.write("report.json", '{"changed_paths":["fees.py"]}')
        (self.root / "other.py").write_bytes(b"")
        self.assertNotIn("original bytes", self.write("other.py", ""))
        hint = self.write("fees.py", old)
        self.assertIn("original bytes", hint)
        self.assertIn("changed_paths = []", hint)
        self.assertNotIn("original bytes", self.write("fees.py", old))

    def leave_stale_caller(self):
        self.start(_RENAME + " " + _REPORT)
        (self.root / "fees.py").write_bytes(b"def cost(): return 1\n")
        (self.root / "caller.py").write_bytes(b"from fees import cost\ncharge = cost()\n")
        self.write("fees.py", "def price(): return 1\n")

    def test_first_report_exposes_missed_callers_before_the_single_verification_stop(self):
        self.leave_stale_caller()
        report = '{"changed_paths":["fees.py"],"note":"keep"}'
        self.assertIn("caller.py:2", self.write("report.json", report))
        self.assertNotIn("caller.py", self.write("report.json", report))
        note = self.stop(["fees.py", "report.json"])
        self.assertIn("caller.py:2", note)
        self.assertIn("call write_file again as your last tool action", note)
        self.assertNotIn("report.json", note)
        self.assertNotIn('["fees.py"]', note)
        consistency_trigger.discard_snapshots(self.ids["session_id"])
        self.write("caller.py", "from fees import price\ncharge = price()\n")
        self.assertEqual((self.root / "report.json").read_text(), report)
        self.write("report.json", report)
        self.assertEqual(json.loads((self.root / "report.json").read_text()),
                         {"changed_paths": ["caller.py", "fees.py"], "note": "keep"})
        self.assertEqual(self.stop(["fees.py", "caller.py", "report.json"]), "")

    def test_unmatched_report_with_stale_caller_keeps_scope_guidance(self):
        self.leave_stale_caller()
        self.write("report.json", '{"changed_paths":["external.py"]}')
        note = self.stop(["fees.py", "report.json"])
        self.assertIn("caller.py:2", note)
        self.assertIn("List every file you changed", note)
        self.assertNotIn("call write_file again", note)

    def test_ordinary_report_does_not_spend_an_early_reference_scan(self):
        self.start(_REPORT)
        with patch("omh.plugin_bundle.omh.local_references.inspect_references") as inspect:
            self.write("report.json", '{"changed_paths":[]}')
            inspect.assert_not_called()
