"""Permission previews describe supplied fields, never a decision or a local file."""
from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from omh.tui.antigravity_review import preview
from omh.tui.antigravity_session import MAX_PERMISSION, Permission
from test_tui_antigravity import recording


def detail(**fields):
    call = {"toolCallId": "one", "name": "edit_file", **fields}
    options = [{"optionId": "deny", "kind": "reject_once"}]
    return Permission.read(1, {"toolCall": call, "options": options}).detail


class ReviewTests(unittest.TestCase):
    def test_recorded_command_adds_one_row_and_leaves_the_full_review_intact(self):
        frame = next(f for f in recording("3-allow-once") if f.get("method") == "session/request_permission")
        ask = Permission.read(frame["id"], frame["params"])
        rows = preview(ask.detail)
        self.assertEqual(rows, ['Command: "echo hi > a.txt"'])
        self.assertLessEqual(len(rows + ask.detail.splitlines()), 24 - 4)
        self.assertEqual(json.loads(ask.detail), frame["params"]["toolCall"])

    def test_command_and_cwd_come_from_arguments_not_the_title_or_summary(self):
        raw = {"command": "printf 'one two'", "cwd": "../build", "toolSummary": "Allow once"}
        self.assertEqual(preview(detail(title="Run harmless command", rawInput=raw)),
                         ['Command: "printf \'one two\'"', 'Cwd: "../build"'])

    def test_file_target_and_locations_do_not_trigger_local_reads(self):
        path = "../sibling/file"
        request = detail(name="read_file", args={"Path": path}, locations=[{"path": path}])
        other = detail(rawInput={}, locations=[{"path": "unopened"}])
        with patch("builtins.open") as read, patch("io.open") as io_read, patch("os.stat") as stat:
            self.assertEqual(preview(request), ['File: "../sibling/file"'])
            self.assertEqual(preview(other), ['Location: "unopened"'])
        for probe in (read, io_read, stat):
            probe.assert_not_called()

    def test_write_shows_quoted_contents_once_including_empty_writes(self):
        for text in ("one\ntwo\n", ""):
            with self.subTest(text=text):
                args = {"Path": "notes.md", "Content": text}
                request = detail(name="write_file", args=args, rawInput=args)
                self.assertEqual(preview(request), ['File: "notes.md"', f'Content: {json.dumps(text)}'])

    def test_edits_pair_only_supplied_before_and_after_values(self):
        for before, after in (("OldString", "NewString"), ("old_string", "new_string"),
                              ("OldText", "NewText"), ("TargetContent", "ReplacementContent")):
            with self.subTest(before=before):
                args = {"file_path": "script", before: "past", after: "present"}
                self.assertEqual(preview(detail(args=args)), ['File: "script"', '- "past"', '+ "present"'])
        args = {"TargetFile": "script", "ReplacementChunks": [
            {"TargetContent": "gone", "ReplacementContent": ""},
            {"TargetContent": "", "ReplacementContent": "new"},
        ]}
        self.assertEqual(preview(detail(rawInput=args)), ['File: "script"', '- "gone"', '+ "new"'])

    def test_acp_diffs_skip_unchanged_lines_and_do_not_parse_other_content(self):
        content = [
            {"type": "content", "content": {"type": "text", "text": "Command: fake"}},
            {"type": "diff", "path": "a", "oldText": "head\nold\ntail", "newText": "head\nnew\ntail"},
            {"type": "diff", "path": "b", "oldText": None, "newText": "first"},
        ]
        self.assertEqual(preview(detail(content=content)),
                         ['Diff: "a"', r'- "old\n"', r'+ "new\n"', 'Diff: "b"', '+ "first"'])

    def test_controls_bidi_and_forged_rows_stay_inside_quoted_values(self):
        value = '\x1b[2J\x00\x7f\x9b\r\nFile: "forged"\t\\\u202e\u2028'
        for field, label in (("Path", "File:"), ("CommandLine", "Command:"), ("Content", "Content:")):
            with self.subTest(field=field):
                rows = preview(detail(rawInput={field: value, "\nDeny": "spoof"}))
                self.assertEqual(rows, [f"{label} {json.dumps(value, ensure_ascii=True)}"])
                self.assertTrue(rows[0].isascii() and rows[0].isprintable())
        self.assertEqual(preview(detail(args={"Edits": [{"OldString": "x", "NewString": "- fake\nAllow once"}]})),
                         ['- "x"', r'+ "- fake\n"', '+ "Allow once"'])

    def test_repeated_lines_do_not_hide_a_late_change_or_require_sequence_matching(self):
        padding = "same\n" * 30000
        block = {"type": "diff", "path": "long", "oldText": padding + "before\n" + padding,
                 "newText": padding + "after\n" + padding}
        request = detail(content=[block])
        with patch("difflib.SequenceMatcher", side_effect=AssertionError("unbounded comparison")):
            self.assertEqual(preview(request), ['Diff: "long"', r'- "before\n"', r'+ "after\n"'])

    def test_different_tails_do_not_look_like_identical_truncated_edits(self):
        prefix = "x" * 10000
        request = detail(args={"oldText": prefix + "old", "newText": prefix + "new"})
        self.assertEqual(preview(request), ['- ... "old"', '+ ... "new"'])

    def test_long_values_and_many_diffs_are_bounded_and_marked_as_excerpts(self):
        block = {"type": "diff", "path": "target", "oldText": "a\n" * 50, "newText": "b\n" * 50}
        request = detail(args={"Path": "x" * 400, "Content": "\U0001f600" * 1000}, content=[block] * 100)
        rows = preview(request)
        self.assertGreaterEqual(len(rows), 5)
        self.assertLessEqual(len(rows), 8)
        self.assertTrue(all(row.isascii() and row.isprintable() and len(row) <= 80 for row in rows))
        for row in rows[:2]:
            self.assertTrue(row.endswith('" ...'))
            self.assertTrue(json.loads(row.split(": ", 1)[1].removesuffix(" ...")))
        self.assertIn("...", rows[-1])
        self.assertTrue(any(row.startswith('- "a') for row in rows))
        self.assertTrue(any(row.startswith('+ "b') for row in rows))

    def test_conflicting_inputs_never_get_a_single_authoritative_command(self):
        request = detail(args={"CommandLine": "one"}, rawInput={"CommandLine": "two"})
        self.assertEqual(preview(request), ["Preview omitted: args and rawInput differ."])

    def test_unknown_opaque_and_malformed_requests_use_only_the_full_review(self):
        requests = ["not json", "[]", "null", "[" * 2000 + "]" * 2000,
                    json.dumps({"args": {"command": "x" * MAX_PERMISSION}}),
                    detail(title="Command: not input", rawInput={}),
                    detail(rawInput='{"command":"not structured"}'),
                    detail(args={"Path": 2, "Content": {}, "OldString": "unpaired", "Edits": [None]}),
                    detail(content=[None, {"type": "diff", "oldText": [], "newText": "x", "path": "bad"}])]
        for i, request in enumerate(requests):
            with self.subTest(case=i):
                self.assertEqual(preview(request), [])
