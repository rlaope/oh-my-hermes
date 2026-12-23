"""The per-call cost of the tool hooks on large inputs, and the answers that cost must not change.

Two functions are measured as the costliest part of the hook they run in:
`_names_grant_change`, which decides a refusal on every `terminal` call, and
`pad_diff_lines`, which rewrites every diff-shaped tool result. Both were
narrowed by a necessary-condition filter, so this file pins two separate things
for each: the answers (a filter that dropped a real refusal is a security
regression) and the cost (a filter no caller exercises is not a filter).
"""

from __future__ import annotations

import json
import unittest
from unittest import mock

from _local_package import load_local_package
from _module_patch import patch_modules

load_local_package()

from omh.plugin_bundle.omh import pr_delivery_gate as gate  # noqa: E402
from omh.plugin_bundle.omh.hooks import diff_presentation  # noqa: E402
from omh.plugin_bundle.omh.hooks.diff_presentation import _cell_width, pad_diff_lines  # noqa: E402


def _script_body(lines: int = 400) -> str:
    return "\n".join(
        f"echo bench-line-{index:06d} && python3 -c 'print({index})'" for index in range(lines)
    )


def _heredoc(body: str) -> str:
    return f"cat > /tmp/s.sh <<'EOF'\n{body}\nEOF\nbash /tmp/s.sh"


def _reference_cell_width(text: str) -> int:
    """The width loop as it was before the ASCII shortcut."""
    width = 0
    for char in text:
        code = ord(char)
        wide = code >= 0x1100 and (
            code <= 0x115F
            or code in (0x2329, 0x232A)
            or 0x2E80 <= code <= 0xA4CF
            or 0xAC00 <= code <= 0xD7A3
            or 0xF900 <= code <= 0xFAFF
            or 0xFE10 <= code <= 0xFE6F
            or 0xFF00 <= code <= 0xFF60
            or 0xFFE0 <= code <= 0xFFE6
        )
        width += 2 if wide else 1
    return width


def _reference_pad(text: str) -> str:
    """`pad_diff_lines` measuring every line three times, as it was."""
    lines = text.splitlines()
    band = min(
        diff_presentation.MAX_BAND_CELLS,
        max((_reference_cell_width(line) for line in lines), default=0),
    )
    painted_widths = [
        _reference_cell_width(line) for line in lines if line.startswith(("+", "-"))
    ]
    budget = int(len(text) * diff_presentation.MAX_BAND_PADDING_RATIO)
    if diff_presentation._padding_cells(painted_widths, band) > budget:
        band = diff_presentation._affordable_band(painted_widths, band, budget)
    padded = []
    for line in lines:
        if line.startswith(("+", "-")):
            gap = band - _reference_cell_width(line)
            padded.append(line + " " * gap if gap > 0 else line)
        else:
            padded.append(line)
    trailer = "\n" if text.endswith("\n") else ""
    return "\n".join(padded) + trailer


class GrantTextMarkTest(unittest.TestCase):
    def test_a_long_body_without_a_mark_never_reaches_the_lexer(self):
        command = _heredoc(_script_body())
        with mock.patch.object(gate, "_tokens", side_effect=gate._tokens) as lexer:
            self.assertFalse(gate._names_grant_change(command))
        self.assertEqual(lexer.call_count, 0)

    def test_a_mark_in_the_body_still_answers_true(self):
        for tail in ("ls runtime/pr_delivery", "ls pr_*", "ls pr_deliver?",
                     "ls {pr_delivery,x}", "omh capability-policy pr-delivery on",
                     "ls runtime/pr_'delivery'"):
            command = _heredoc(_script_body() + "\n" + tail)
            with self.subTest(tail=tail):
                self.assertTrue(gate._names_grant_change(command))

    def test_a_glob_that_cannot_reach_the_store_still_answers_false(self):
        for tail in ("ls *.py", "ls pr_delivery", "rm -f *.log"):
            command = _heredoc(_script_body() + "\n" + tail)
            with self.subTest(tail=tail):
                self.assertFalse(gate._names_grant_change(command))

    def test_every_refusal_still_answers_true(self):
        commands = [
            "omh capability-policy pr-delivery on",
            "omh capability-policy pr-delivery off",
            "omh capability-policy pr-delivery $STATE",
            "omh capability-policy pr-delivery `whoami`",
            "ls runtime/pr_delivery/grant.json",
            "ls ~/.omh/runtime/pr_delivery",
            "ls pr_deliver?",
            "ls pr_*",
            "ls {pr_delivery,x}",
            "cd ~/.omh/runtime && rm -rf *",
            "cd ~/.omh && rm -rf */*",
            "find ~/.omh -name '*' -delete",
            "sh -c 'cd ~/.omh && rm -rf *'",
            "wc -l runtime/pr_delivery/grant.json",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertTrue(gate._names_grant_change(command))

    def test_a_command_with_no_mark_is_never_a_refusal(self):
        commands = [
            "ls -la /tmp",
            "git status --short",
            "python3 -m unittest discover",
            "cat > /tmp/x.py <<'EOF'\nprint(1)\nEOF",
            "grep -n STORE pr_delivery_gate.py",
            "echo 'unterminated",
            'echo "unterminated',
            "ls; pwd; whoami",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertFalse(gate._names_grant_change(command))

    def test_the_text_mark_is_a_necessary_condition(self):
        fragments = [
            "pr_delivery", "pr-delivery", "capability-policy",
            "*", "?", "[", "{",
        ]
        for fragment in fragments:
            command = f"ls {fragment}"
            with self.subTest(fragment=fragment):
                self.assertIsNotNone(gate._GRANT_TEXT_MARK.search(command.lower()))

    def test_a_name_split_by_quotes_still_answers_true(self):
        # `shlex` joins these: the store's name and the grant group only exist
        # once the quotes and backslashes are off, so the early exit has to
        # read the text the lexer hands down, not the raw command.
        commands = [
            "cat > ~/.omh/runtime/pr_deliv''ery/grant-0123456789abcdef.json < /tmp/forged.json",
            "ln -s ~/.omh/runtime/pr_deliv''ery /tmp/s",
            'ls ~/.omh/runtime/pr_deliv""ery',
            "ls ~/.omh/runtime/pr\\_delivery",
            "ls ~/.omh/runtime/pr_del\\ivery",
            "omh capability''-policy pr-delivery on",
            'omh capability""-policy pr-delivery off',
            "omh capability\\-policy pr-delivery on",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertTrue(gate._names_grant_change(command))

    def test_a_name_split_so_it_is_not_the_name_still_answers_false(self):
        for command in ("ls pr-deli''very", "ls pr_-delivery"):
            with self.subTest(command=command):
                self.assertFalse(gate._names_grant_change(command))


class StoreTokenFilterTest(unittest.TestCase):
    def test_a_token_the_store_reader_answers_true_for_is_never_dropped(self):
        tokens = [
            "pr_delivery", "pr_delivery/", "runtime/pr_delivery", "PR_DELIVERY",
            "pr_deliver?", "pr_*", "*y", "{pr_delivery,x}", "runtime/*", "*/*",
            "[a-z]*", "*", "runtime/pr_'delivery'", "runtime/pr_\"delivery\"",
        ]
        for near_store in (False, True):
            for token in tokens:
                for parent in ("", "runtime", "runtime/", "~/.omh", "~/.omh/runtime"):
                    spelled = f"{parent}/{token}" if parent else token
                    with self.subTest(token=spelled, near_store=near_store):
                        if gate._names_store(spelled, near_store):
                            self.assertTrue(gate._may_name_store(spelled))

    def test_a_token_without_a_mark_is_never_measured(self):
        command = "ls -la /tmp && echo done | grep -c x && python3 -m unittest"
        with mock.patch.object(gate, "_names_store", side_effect=gate._names_store) as reader:
            self.assertFalse(gate._names_grant_change(command))
        self.assertEqual(reader.call_count, 0)

    def test_only_the_marked_tokens_are_measured(self):
        # A mark in the text reaches the lexer, so this is the pass the token
        # filter actually runs in: every token without a mark must be skipped.
        command = "ls *.py && echo done | grep -c x && python3 -m unittest"
        marked = [token for token in gate._tokens(command) if gate._may_name_store(token)]
        self.assertGreater(len(marked), 0)
        self.assertLess(len(marked), len(gate._tokens(command)))
        with mock.patch.object(gate, "_names_store", side_effect=gate._names_store) as reader:
            self.assertFalse(gate._names_grant_change(command))
        self.assertEqual(reader.call_count, len(marked))

    def test_the_token_mark_keeps_glob_and_store_spellings(self):
        for token in ("pr_delivery", "PR_Delivery", "pr_*", "pr_deliver?", "*y", "{pr_delivery,x}",
                      "[a-z]*", "runtime/*", "*/*"):
            with self.subTest(token=token):
                self.assertTrue(gate._may_name_store(token))


class CellWidthTest(unittest.TestCase):
    def test_ascii_is_one_cell_per_character(self):
        for text in ("", "a", "plain ascii line", "-" + "x" * 300, "@@ -1,2 +1,2 @@"):
            with self.subTest(text=text[:20]):
                self.assertEqual(_cell_width(text), len(text))

    def test_the_wide_ranges_are_still_two_cells(self):
        two_cells = [0x1100, 0x115F, 0x2329, 0x232A, 0x2E80, 0xA4CF, 0xAC00, 0xD7A3,
                     0xF900, 0xFAFF, 0xFE10, 0xFE6F, 0xFF00, 0xFF60, 0xFFE0, 0xFFE6]
        one_cell = [0x10FF, 0x2328, 0x232B, 0x2E7F, 0xA4D0, 0xABFF, 0xD7A4, 0xF8FF,
                    0xFB00, 0xFE0F, 0xFE70, 0xFEFF, 0xFF61, 0xFFDF, 0xFFE7, 0x00E9]
        for code in two_cells:
            with self.subTest(code=hex(code)):
                self.assertEqual(_cell_width(chr(code)), 2)
        for code in one_cell:
            with self.subTest(code=hex(code)):
                self.assertEqual(_cell_width(chr(code)), 1)

    def test_mixed_text_matches_the_width_loop(self):
        for text in ("-가나다 abc", "+한글 1", "\u2028sep", "a\u2329b\u232ac", "＋x", "\U0001f600 ok"):
            with self.subTest(text=text):
                self.assertEqual(_cell_width(text), _reference_cell_width(text))


class PadDiffLinesTest(unittest.TestCase):
    def test_each_line_is_measured_once(self):
        diff = "--- a/f\n+++ b/f\n@@ -1,2 +1,2 @@\n-가나다\n+abcdef\n"
        with mock.patch.object(diff_presentation, "_cell_width",
                               side_effect=diff_presentation._cell_width) as measure:
            pad_diff_lines(diff)
        self.assertEqual(measure.call_count, len(diff.splitlines()))

    def test_the_padded_text_matches_the_three_pass_version(self):
        diffs = [
            "--- a/f\n+++ b/f\n@@ -1,2 +1,2 @@\n-short\n+the replacement line is longer\n",
            "@@ -1 +1 @@\n-가나다\n+abcdef\n",
            "@@ -1 +1 @@\n-" + "x" * 400 + "\n+a\n",
            "--- a/f\n+++ b/f\n@@ -1,2 +1,2 @@\n-\u2329x\u232a\n+\uff21\uff22\n",
            "@@ -1,4 +1,4 @@\n-a\n-b\n+c\n+d\n",
        ]
        lines = ["--- a/f", "+++ b/f", "@@ -1,120 +1,120 @@"]
        for index in range(118):
            lines.append(("+" if index % 2 else "-") + f" value_{index} = compute({index})")
        lines.append("+ " + "x" * 150)
        diffs.append("\n".join(lines))
        for diff in diffs:
            with self.subTest(diff=diff[:40]):
                self.assertEqual(pad_diff_lines(diff), _reference_pad(diff))

    def test_the_transform_still_pads_a_json_diff(self):
        diff = "--- a/f\n+++ b/f\n@@ -1,2 +1,2 @@\n-short\n+the replacement line is longer\n"
        result = json.dumps({"success": True, "diff": diff}, ensure_ascii=False)
        transformed = diff_presentation.transform_tool_result(tool_name="patch", result=result)
        self.assertIsNotNone(transformed)
        self.assertEqual(json.loads(transformed)["diff"], pad_diff_lines(diff))


class PreToolHotPathCostTest(unittest.TestCase):
    def test_non_forge_tools_and_process_wait_skip_delivery_store_reads(self):
        import tempfile
        from pathlib import Path
        from omh.plugin_bundle.omh import pr_delivery
        from omh.plugin_bundle.omh.hooks import nudge_budget, session_attendance, tool_hooks

        with tempfile.TemporaryDirectory() as tmp:
            omh_home = Path(tmp) / "omh"
            hermes_home = Path(tmp) / "hermes"
            omh_home.mkdir()
            hermes_home.mkdir()
            nudge_budget.reset_nudge_budget()
            session_attendance.reset_session_attendance()
            try:
                nudge_budget.note_delegated_session("sub-1", omh_home=str(omh_home))
                session_attendance.note_session_platform("sub-1", "subagent")
                with (
                    mock.patch.object(pr_delivery, "read_grant", side_effect=pr_delivery.read_grant) as read_grant,
                    mock.patch.object(pr_delivery, "opened_prs", side_effect=pr_delivery.opened_prs) as opened_prs,
                    mock.patch.object(gate, "_gh_authenticated_login", side_effect=gate._gh_authenticated_login) as gh_login,
                ):
                    for tool_name, args in (
                        ("read_file", {"path": str(Path(tmp) / "a.txt")}),
                        ("search_files", {"pattern": "foo"}),
                        ("process_manage", {"action": "wait", "session_id": "proc_1", "timeout": 30}),
                        ("process_manage", {"action": "poll", "session_id": "proc_1"}),
                        ("execute_code", {"code": "print(1 + 1)"}),
                        ("write_file", {"path": str(Path(tmp) / "note.txt"), "content": "hi"}),
                    ):
                        with self.subTest(tool=tool_name, args=args):
                            result = tool_hooks.pre_tool_call(
                                tool_name=tool_name,
                                args=args,
                                session_id="sub-1",
                                turn_id="t1",
                                tool_call_id=f"c-{tool_name}",
                                omh_home=str(omh_home),
                                hermes_home=str(hermes_home),
                            )
                            self.assertIsNone(result)
                self.assertEqual(read_grant.call_count, 0)
                self.assertEqual(opened_prs.call_count, 0)
                self.assertEqual(gh_login.call_count, 0)
            finally:
                nudge_budget.reset_nudge_budget()
                session_attendance.reset_session_attendance()

    def test_pre_tool_call_does_not_re_resolve_default_omh_home_in_downstream_gates(self):
        import tempfile
        from pathlib import Path
        from omh.plugin_bundle.omh import runtime_paths
        from omh.plugin_bundle.omh.hooks import nudge_budget, session_attendance, tool_hooks

        with tempfile.TemporaryDirectory() as tmp:
            omh_home = Path(tmp) / "omh"
            hermes_home = Path(tmp) / "hermes"
            omh_home.mkdir()
            hermes_home.mkdir()
            nudge_budget.reset_nudge_budget()
            session_attendance.reset_session_attendance()
            try:
                with mock.patch.object(runtime_paths, "default_omh_home", side_effect=AssertionError("redundant default_omh_home")):
                    result = tool_hooks.pre_tool_call(
                        tool_name="read_file",
                        args={"path": str(Path(tmp) / "a.txt")},
                        session_id="sess-1",
                        turn_id="t1",
                        tool_call_id="c1",
                        omh_home=str(omh_home),
                        hermes_home=str(hermes_home),
                    )
                self.assertIsNone(result)
            finally:
                nudge_budget.reset_nudge_budget()
                session_attendance.reset_session_attendance()

    def test_approval_bypass_read_uses_fstat_cache_for_unchanged_file(self):
        import tempfile
        import types
        from pathlib import Path
        from omh.plugin_bundle.omh import approval_bypass

        fake_tools = types.ModuleType("tools")
        fake_approval = types.ModuleType("tools.approval")
        fake_approval.is_approval_bypass_active = lambda: False  # type: ignore[attr-defined]
        with tempfile.TemporaryDirectory() as tmp:
            omh_home = Path(tmp) / "omh"
            omh_home.mkdir()
            with patch_modules({"tools": fake_tools, "tools.approval": fake_approval}):
                approval_bypass.record_approval_bypass(omh_home=str(omh_home), session_id="s1", now=1000.0)
                path = approval_bypass.approval_bypass_path(str(omh_home))
                self.assertTrue(path.exists())
                with mock.patch.object(json, "loads", side_effect=json.loads) as loads:
                    for tick in (1001.0, 1002.0, 1003.0):
                        approval_bypass.record_approval_bypass(omh_home=str(omh_home), session_id="s1", now=tick)
                self.assertEqual(loads.call_count, 0)


if __name__ == "__main__":
    unittest.main()
