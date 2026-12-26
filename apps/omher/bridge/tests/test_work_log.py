"""Completed work under a reopened chat answer, projected from Hermes' own transcript."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import omher_bridge as ob  # noqa: E402


def call(cid, tool, args):
    return {"id": cid, "function": {"name": tool, "arguments": args}}


def result(cid, **fields):
    return {"role": "tool", "tool_call_id": cid, **fields}


def batch(*calls):
    return {"role": "assistant", "tool_calls": list(calls)}


def turn(path):
    return [{"role": "user", "content": "Read it", "message_id": path},
            batch(call("same-call-id", "read_file", {"path": path})), result("same-call-id"),
            {"role": "assistant", "content": "Done"}]


class WorkLog(unittest.TestCase):
    def test_only_owned_admissions_receive_an_opaque_key(self):
        rows = turn("admission-A")
        self.assertNotIn("admission_key", ob.chat_messages(rows)[0])
        owned = ob.chat_messages(rows, work_receipts={})
        self.assertEqual(owned[0]["admission_key"], ob._work_hash("admission-A")[:24])
        self.assertNotIn("admission_key", owned[-1])
        self.assertNotIn("admission-A", owned[0].values())
        self.assertEqual(ob._admission_key(None), {})
        self.assertEqual(ob._admission_key("x" * 513), {})

    def test_command_boundary_only_for_a_verified_leading_comment(self):
        def command(text):
            return ob._work_step("step", {"name": "terminal", "arguments": {"command": text}}, {})

        step = command("# 검사 🎯 token=private\r\nprintf ready")
        self.assertNotIn("private", str(step))
        self.assertEqual(step["detail"][step["command_at"]:], "printf ready")
        for raw in ("# just a comment", "#!/bin/sh\nprintf ready", "#" + "z" * 200 + "\ncmd", "printf ok"):
            self.assertNotIn("command_at", command(raw))

    def test_resumed_work_requires_the_exact_started_visible_turn(self):
        current = {"admission_id": "current", "status": "started", "execution_generation": 8}
        rows = turn("previous") + turn("current")[:-1] + [
            {"role": "user", "display_kind": "steer", "text": "Also check this"},
            batch(call("unconfirmed", "terminal", {"command": "# Running token=private\nprintf private"})),
        ]
        snap = {"pending": [current, dict(current, steering=True)], "messages": rows, "execution_generation": 8}
        active = ob._resumed_work(snap, {})
        self.assertEqual(active["active_label"], "Running token=••••")
        self.assertNotIn("private", json.dumps(active))
        self.assertEqual([s["detail"] for s in active["active_work"]["steps"]], ["current"])
        self.assertNotIn("ok", active["active_work"]["steps"][0])
        for pending in ([], [dict(current, status="unknown")], [dict(current, status="queued")],
                        [dict(current, execution_generation=7)], [dict(current, admission_id="previous")],
                        [current, dict(current, admission_id="other")], [dict(current, steering=True)]):
            self.assertEqual(ob._resumed_work(dict(snap, pending=pending), {}), {})
        for extra in ({"display_kind": "hidden", "message_id": "current"}, {"message_id": "new"}):
            self.assertEqual(ob._resumed_work(dict(snap, messages=[*rows, {"role": "user", **extra}]), {}), {})
        for change in ({"prompts": [{"prompt_id": "ask"}]}, {"open_requests": [{"method": "clarify"}]},
                       {"messages": [*rows, result("unconfirmed", display_kind="hidden")]},
                       {"messages": [*rows[:-1], dict(rows[-1], display_kind="hidden")]},
                       {"messages": [*rows, batch(call("x", "terminal", {"command": "printf private"}))]}):
            self.assertEqual(ob._resumed_work({**snap, **change}, {}), {"active_work": active["active_work"]})

    def test_running_and_previous_turns_share_the_step_budget(self):
        rows = turn("old") + turn("second") + turn("active")[:-1]
        snap = {"messages": rows, "pending": [{"admission_id": "active", "status": "started"}]}
        with mock.patch.object(ob, "WORK_LOG_STEPS", 2):
            active = ob._resumed_work(snap, {})["active_work"]["steps"]
            previous = ob.chat_messages(rows, running=True, work_receipts={}, active_steps=len(active))
            self.assertEqual([s["detail"] for m in previous for s in m.get("work_log", {}).get("steps", [])], ["second"])
            self.assertEqual([s["detail"] for s in active], ["active"])

    def test_only_matched_calls_in_original_order_on_the_final_answer(self):
        rows = [{"role": "user", "content": "Check"},
                batch(call("a", "read_file", json.dumps({"path": "one"})),
                      call("b", "read_file", {"file_path": "two"}), call("missing", "read_file", {"path": "lost"})),
                result("b", content="raw output"), result("a", is_error=False),
                batch(call("c", "terminal", {"command": "# Checking versions\nprintf ready"})),
                result("c", content=json.dumps({"output": "private", "exit_code": 0, "error": None})),
                batch(call("d", "terminal", {"command": "false"})),
                result("d", content='{"exit_code":1,"error":"private error"}'),
                {"role": "assistant", "text": "Finished", "row_id": 81}]
        self.assertNotIn("work_log", ob.chat_messages(rows)[-1])
        opened = ob.chat_messages(rows, work_receipts={})
        self.assertEqual([m["text"] for m in opened], ["Check", "Finished"])
        self.assertNotIn("work_log", opened[0])
        self.assertEqual(opened, ob.chat_messages(rows, work_receipts={}))
        work = opened[-1]["work_log"]
        self.assertEqual(work["approvals"], [])
        self.assertEqual(len({s["id"] for s in work["steps"]}), 4)
        self.assertEqual([{k: v for k, v in s.items() if k != "id"} for s in work["steps"]], [
            {"name": "read_file", "detail": "one", "ok": True},
            {"name": "read_file", "detail": "two"},
            {"name": "terminal", "detail": "# Checking versions printf ready", "label": "Checking versions",
             "command_at": len("# Checking versions "), "ok": True},
            {"name": "terminal", "detail": "false", "ok": False},
        ])

    def test_a_saved_rename_reads_as_the_live_step_did(self):
        args = {"path": "pkg/core.py", "line": 3, "symbol": "LIMIT", "new_name": "CAP", "apply": False}
        step = ob._work_step("step", {"name": "lsp_rename", "arguments": json.dumps(args)}, {"content": "raw output"})
        self.assertEqual(step["detail"], ob.tool_detail("lsp_rename", args, "pkg/core.py"))
        self.assertEqual(step["detail"], "LIMIT → CAP (preview)")
        self.assertEqual(set(step), {"id", "name", "detail"})

    def test_no_cross_turn_matching_or_hidden_arguments(self):
        rows = turn("first") + [
            {"role": "user", "content": "Next"},
            batch(call("orphan", "terminal", {"command": "never"})),
            {"role": "user", "display_kind": "hidden", "text": "new turn"},
            result("orphan"), {"role": "assistant", "text": "Hidden work"},
            {"role": "user", "content": "Unmatched"},
            dict(batch(call("a", "terminal", {"command": "hidden"})), display_kind="hidden"),
            result("a"), batch(call("b", "terminal", {"command": "private"})), result("b", display_kind="hidden"),
            batch(call("c", "terminal", {"command": "mismatch"})), result("c", tool_name="computer_use"),
            {"role": "assistant", "text": "Nothing"},
        ] + turn("last")
        opened = ob.chat_messages(rows, work_receipts={})
        self.assertEqual([m["work_log"]["steps"][0]["detail"] for m in opened if "work_log" in m], ["first", "last"])
        self.assertNotIn("same-call-id", json.dumps(opened))

    def test_steers_do_not_split_work_or_reassign_approvals_to_a_clarify_preface(self):
        rows = turn("before")[:-1] + [
            {"role": "user", "content": "Also this", "display_kind": "steer"},
            {"role": "user", "text": "[OUT-OF-BAND USER MESSAGE]Now[/OUT-OF-BAND USER MESSAGE]"},
            {"role": "assistant", "text": "Please confirm"},
            result("clarification", tool_name="clarify"),
            batch(call("after", "terminal", {"command": "pwd"})), result("after"),
            {"role": "assistant", "content": "Finished"},
        ]
        for partial, running in ((rows[:-1], False), (rows, True)):
            self.assertFalse(any("work_log" in m for m in ob.chat_messages(partial, running=running, work_receipts={})))
        receipts = {"observed": True}
        with mock.patch.object(ob, "_work_approvals", return_value=[{"choice": "once", "command": "pwd"}]) as read:
            opened = ob.chat_messages(rows, work_receipts=receipts)
        self.assertEqual([m["text"] for m in opened if "work_log" in m], ["Finished"])
        work = opened[-1]["work_log"]
        self.assertEqual([s["detail"] for s in work["steps"]], ["before", "pwd"])
        read.assert_called_once_with(receipts, rows[0], work["steps"])
        self.assertEqual(work["approvals"], [{"choice": "once", "command": "pwd"}])

    def test_only_public_browser_and_computer_fields_and_masked_previews(self):
        calls = [call("a", "computer_use", {"action": "type", "app": "Editor", "text": "private"}),
                 call("b", "browser_exec", {"code": "# Open the tab\nprivate"}),
                 call("c", "browser_cdp", {"method": "Page.navigate", "params": {"url": "private"}}),
                 call("d", "browser_dialog", {"action": "dismiss", "prompt_text": "private"}),
                 call("e", "terminal", {"command": "# Check token=private\npassword=private"}),
                 call("f", "web_search", {"query": "token=private"}),
                 call("g", "unknown_tool", {"context": "private", "secret": "private"})]
        rows = [{"role": "user", "content": "Check"}, batch(*calls),
                *(result(c["id"], content="private") for c in calls), {"role": "assistant", "content": "Done"}]
        work = ob.chat_messages(rows, work_receipts={})[-1]["work_log"]
        self.assertNotIn("private", json.dumps(work))
        self.assertEqual([(s["detail"], s.get("action")) for s in work["steps"]], [
            ("Editor", "type"), ("Open the tab", None), ("Page.navigate", None), ("", "dismiss"),
            ("# Check token=•••• password=••••", None), ("token=••••", None), ("", None)])
        self.assertEqual(work["steps"][4]["label"], "Check token=••••")

    def test_malformed_or_oversized_json_never_prevents_reopening_or_implies_success(self):
        for raw in ("[", "[" * 10000, '{"command":"private","exit_code":0}' + " " * ob.WORK_LOG_JSON):
            rows = [batch(call("x", "terminal", raw)), result("x", content=raw), {"role": "assistant", "text": "Done"}]
            step = ob.chat_messages(rows, work_receipts={})[-1]["work_log"]["steps"][0]
            self.assertEqual(step["detail"], "")
            self.assertNotIn("ok", step)

    def test_one_large_batch_keeps_only_the_newest_masked_previews(self):
        calls = [call(str(n), "terminal", {"command": f"{n} " + "a" * 146 + " password=private-long-value"})
                 for n in range(4)]
        rows = [batch(*calls), *(result(str(n)) for n in range(4)), {"role": "assistant", "text": "Done"}]
        with mock.patch.object(ob, "WORK_LOG_STEPS", 2):
            steps = ob.chat_messages(rows, work_receipts={})[-1]["work_log"]["steps"]
        self.assertEqual([s["detail"][0] for s in steps], ["2", "3"])
        self.assertTrue(all(len(s["detail"]) == ob.TOOL_DETAIL_MAX for s in steps))
        self.assertNotIn("private", json.dumps(steps))

    def test_newest_steps_win_without_shrinking_the_message_window_or_losing_receipts(self):
        rows = turn("out-of-window") + turn("receipt-only") + turn("newer") + turn("newest")
        receipt = [{"choice": "deny", "command": ""}]
        with mock.patch.object(ob, "WORK_LOG_STEPS", 2), mock.patch.object(ob, "MAX_OPEN_MESSAGES", 6), \
                mock.patch.object(ob, "_work_approvals", return_value=receipt) as read:
            opened = ob.chat_messages(rows, work_receipts={})
        self.assertEqual(len(opened), 6)
        self.assertEqual(read.call_count, 3)
        self.assertEqual(opened[1]["work_log"], {"steps": [], "approvals": receipt})
        self.assertEqual([m["work_log"]["steps"][0]["detail"] for m in opened[3::2]], ["newer", "newest"])
