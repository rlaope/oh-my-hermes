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
