"""Represent only user-visible history and observed Hermes tool facts."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

import protocol


class ActivityHistory(unittest.TestCase):
    def test_private_blocks_excluded_and_actual_duration_retained(self):
        rows = protocol.history({"messages": [
            {"role": "assistant", "content": [
                {"type": "reasoning", "text": "private"},
                {"type": "thinking", "text": "private"},
                {"type": "text", "text": "Visible"},
            ]},
            {"role": "tool", "tool_id": "call-1", "duration_s": 0.031, "content": "result"},
        ]})
        self.assertEqual(rows, [
            {"role": "assistant", "content": "Visible"},
            {"role": "tool", "tool_id": "call-1", "duration_s": 0.031, "content": "result"},
        ])

    def test_compact_tool_previews_are_limited_to_tool_rows(self):
        args = {"path": "/repo/docs/file.md"}
        preview = {"args": args, "context": "file.md", "ignored": "private"}
        rows = protocol.history({"messages": [
            {"role": "user", "text": "Question", **preview},
            {"role": "assistant", "text": "Answer", **preview},
            {"role": "tool", "name": "read_file", **preview},
            {"role": "function", "name": "terminal", "content": None,
             "args": '{"command":"pwd"}', "context": "pwd"},
        ]})
        self.assertEqual(rows[:2], [{"role": "user", "content": "Question"},
                                     {"role": "assistant", "content": "Answer"}])
        self.assertEqual(rows[2], {"role": "tool", "name": "read_file", "content": "",
                                   "args": args, "context": "file.md"})
        self.assertEqual(rows[3], {"role": "function", "name": "terminal", "content": "",
                                   "args": '{"command":"pwd"}', "context": "pwd"})

    def test_a_message_sent_during_work_shows_only_what_was_typed(self):
        text = "[OUT-OF-BAND USER MESSAGE — a direct message from the user]\nStop here.\nThen test.\n[/OUT-OF-BAND USER MESSAGE]"
        show = lambda **row: protocol.history({"messages": [{"role": "user", "content": text, **row}]})[0]["content"]
        self.assertEqual(show(display_kind="steer"), "Stop here.\nThen test.")
        self.assertEqual(show(), text)

    def test_automatic_notices_keep_the_label_that_folds_them(self):
        for kind in ("process_complete", "internal_notification", "async_delegation_complete"):
            self.assertEqual(protocol.history({"messages": [{"role": "user", "display_kind": kind, "content": "x"}]}),
                             [{"role": "user", "display_kind": kind, "content": "x"}])
        self.assertEqual(protocol.history({"messages": [{"role": "user", "display_kind": "unknown", "content": "x"}]}),
                         [{"role": "user", "content": "x"}])

    def test_synthetic_history_uses_only_display_flags_and_retains_command_identity(self):
        prompt = "[System note: Your previous turn was interrupted mid-run]"
        args = {"command": "printf '%s' " + "x" * 200}
        rows = protocol.history({"messages": [
            {"role": "user", "content": prompt},
            {"role": "user", "display_kind": "hidden", "text": "private"},
            {"role": "user", "_compressed_summary": True, "text": "private"},
            {"role": "user", "display_metadata": {"model_only": True}, "text": "private"},
            {"role": "user", "display_metadata": {"compaction_inflight_task_restatement": True}, "text": "private"},
            {"role": "user", "display_kind": "auto_continue", "text": "Continuing"},
            {"role": "assistant", "display_kind": "failed_turn", "text": "Stopped"},
            {"role": "user", "display_kind": "skill_invocation", "text": "/dag task"},
            {"role": "tool", "name": "terminal", "context": "short preview", "tool_call_id": "abc", "args": args},
        ], "stored_messages": [{"role": "tool", "tool_call_id": "abc", "content": "private"}]})
        self.assertEqual(rows, [
            {"role": "user", "content": prompt},
            {"role": "user", "display_kind": "auto_continue", "content": "Continuing"},
            {"role": "assistant", "display_kind": "failed_turn", "content": "Stopped"},
            {"role": "user", "display_kind": "skill_invocation", "content": "/dag task"},
            {"role": "tool", "name": "terminal", "context": "short preview", "tool_call_id": "abc",
             "args": args, "content": ""},
        ])
