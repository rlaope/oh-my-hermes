"""The local stop check uses public instructions and observed edits only."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _platform_support import requires_secure_dir_io, requires_symlinks

load_local_package()

from omh.plugin_bundle.omh import consistency_trigger as trigger  # noqa: E402
from omh.plugin_bundle.omh import local_change_scope as scope  # noqa: E402


class ScopeInstructionTests(unittest.TestCase):
    def test_specific_affirmative_instructions(self):
        self.assertEqual(scope.parse_scope("Fix the conversion and add a regression test."),
                         scope.Scope(add_regression=True))
        self.assertEqual(scope.parse_scope("Fix the index. Add regression tests."),
                         scope.Scope(add_regression=True))
        self.assertEqual(scope.parse_scope("회귀 테스트를 추가해 주세요. 주석과 문자열은 유지해줘."),
                         scope.Scope(add_regression=True, keep_strings=True, keep_comments=True))
        self.assertEqual(scope.parse_scope("Keep the unrelated A.call, string literals and comments unchanged."),
                         scope.Scope(keep_comments=True, keep_strings=True))
        self.assertEqual(scope.parse_scope("Preserve comments."), scope.Scope(keep_comments=True))

    def test_does_not_infer_constraints_from_mentions_or_ambiguous_lists(self):
        for request in (
            None, {}, "Don't add a regression test.", "Run regression tests.", "회귀 테스트 추가하지 마세요.",
            "Should we add a regression test?", "Keep the docs up to date.", "Review comments and string literals.",
            "Only edit `a.py`, and anything else you need.", "Only edit `../app.py`.", "Only edit `/app.py`.",
            "Only edit `a.py`. Only edit `b.py`.", "```\nAdd regression tests.\n```", "X" * 33000,
        ):
            with self.subTest(request=str(request)[:60]):
                self.assertIsNone(scope.parse_scope(request))

    def test_scope_does_not_retain_the_rest_of_the_request(self):
        spec = scope.parse_scope("Only edit `src/x.py`, `tests/test_x.py`. Extra private context.")
        self.assertEqual(spec, scope.Scope(only_paths=frozenset({"src/x.py", "tests/test_x.py"})))

    def test_inline_fence_discussion_does_not_hide_the_following_request(self):
        request = "Use a fenced ```json example.\n```text\nKeep comments unchanged.\n```\nAdd a regression test."
        self.assertEqual(scope.parse_scope(request), scope.Scope(add_regression=True))


class ScopeObservationTests(unittest.TestCase):
    sid = "scope-check"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.enterContext(patch.object(trigger, "_workspace_root", return_value=str(self.root)))
        trigger.reset()
        self.addCleanup(trigger.reset)

    def change(self, name: str, before: str, after: str) -> Path:
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        if before:
            path.write_text(before, encoding="utf-8")
        trigger.snapshot_before_edit({"session_id": self.sid, "turn_id": "t1", "tool_name": "write_file"},
                                     {"path": str(path), "content": after})
        path.write_text(after, encoding="utf-8")
        return path

    def test_checks_actual_observed_paths_and_excludes_the_report(self):
        self.change("src/x.py", "a = 1", "a = 2")
        spec = scope.Scope(add_regression=True, only_paths=frozenset({"src/x.py", "tests/test_x.py"}))
        observed = ["src/x.py", "answer.json"]
        self.assertEqual(scope.inspect_scope(spec, self.sid, observed, deliverable="answer.json"),
                         ("regression_test_edit_missing",))
        self.change("tests/test_x.py", "", "def test_x():\n    assert x.a == 2\n")
        observed.append("tests/test_x.py")
        self.assertEqual(scope.inspect_scope(spec, self.sid, observed, deliverable="answer.json"), ())
        observed.append("src/also.py")
        self.assertEqual(scope.inspect_scope(spec, self.sid, observed, deliverable="answer.json"),
                         ("outside_requested_paths",))

    @requires_secure_dir_io
    def test_comment_and_literal_changes_are_independent_and_content_is_never_echoed(self):
        self.change("source.py", '# retain\nx = "before"\n', '# private note\nx = "private value"\n')
        for comments, strings, expected in (
            (True, False, ("comments_changed",)),
            (False, True, ("string_literals_changed",)),
            (True, True, ("comments_changed", "string_literals_changed")),
        ):
            codes = scope.inspect_scope(scope.Scope(keep_comments=comments, keep_strings=strings),
                                        self.sid, ["source.py"])
            self.assertEqual(codes, expected)
            self.assertTrue(scope.explain(codes))
            self.assertNotIn("private", scope.explain(codes))
        self.assertEqual(scope.explain(("untrusted text",)), "")

    @requires_secure_dir_io
    def test_changed_literal_hint_contains_only_the_relative_location(self):
        self.change("src/note.py", 'n = 1\nlabel = "old"\n', 'n = 1\n\nlabel = "new"\n')
        hints = []
        result = scope.inspect_scope(scope.Scope(keep_strings=True), self.sid, ["src/note.py"], locations=hints)
        self.assertEqual(result, ("string_literals_changed",))
        self.assertEqual(hints, ["src/note.py:3 literal"])

    @requires_secure_dir_io
    def test_a_line_number_change_does_not_change_the_literal(self):
        hints = []
        self.change("src/moved.py", 'n = 1\nlabel = "old"\n', 'n = 1\n\nlabel = "old"\n')
        self.assertEqual(scope.inspect_scope(scope.Scope(keep_strings=True), self.sid, ["src/moved.py"],
                                             locations=hints), ())
        self.assertEqual(hints, [])

    @requires_secure_dir_io
    def test_references_inside_f_strings_and_export_declarations_can_change(self):
        before = '__all__ = ["load"]\n# load the user\ndef label():\n    return f"user={load()}"\n'
        after = before.replace('"load"', '"fetch"').replace("load()", "fetch()")
        self.change("api.py", before, after)
        spec = scope.Scope(keep_comments=True, keep_strings=True)
        self.assertEqual(scope.inspect_scope(spec, self.sid, ["api.py"]), ())
        self.change("api.py", after, after.replace("user=", "user id="))
        self.assertEqual(scope.inspect_scope(spec, self.sid, ["api.py"]), ("string_literals_changed",))

    def test_missing_snapshot_invalid_input_and_escaping_paths_are_unknown(self):
        spec = scope.Scope(keep_comments=True, keep_strings=True)
        self.change("a.py", "pass", "pass")
        for changed in (["missing.py"], ["../outside.py"], ["a.py"] * 129, "a.py", None, [1]):
            with self.subTest(changed=str(changed)[:40]), patch.object(scope, "read_workspace_text") as read:
                self.assertEqual(scope.inspect_scope(spec, self.sid, changed), ("scope_unchecked",))
                read.assert_not_called()
        self.assertEqual(scope.inspect_scope(spec, "unseen", ["a.py"]), ("scope_unchecked",))

    @requires_symlinks
    def test_symlink_replacement_is_not_compared(self):
        path = self.change("source.py", '# before\n', '# after\n')
        with tempfile.TemporaryDirectory() as other:
            external = Path(other) / "elsewhere.py"
            external.write_text("# unrelated\n", encoding="utf-8")
            path.unlink()
            os.symlink(external, path)
            self.assertEqual(scope.inspect_scope(scope.Scope(keep_comments=True), self.sid, ["source.py"]),
                             ("scope_unchecked",))

    def test_malformed_or_oversize_files_do_not_break_the_hook(self):
        spec = scope.Scope(keep_strings=True)
        for name, content in (("invalid.py", "x = ("), ("big.py", "#" * 65537)):
            self.change(name, "pass\n", content)
            self.assertEqual(scope.inspect_scope(spec, self.sid, [name]), ("scope_unchecked",))

    def test_string_literal_comparison_follows_source_order_across_ast_depth_changes(self):
        before = 'msg = "hello"\nother = "world"\n'
        after = 'msg = str("hello")\nother = "world"\n'
        self.assertEqual(scope._string_sites(before), [(1, "hello"), (2, "world")])
        self.assertEqual(scope._string_sites(after), [(1, "hello"), (2, "world")])
        self.assertIsNone(scope._first_difference(scope._string_sites(before), scope._string_sites(after)))
        # A genuine change still reports the changed literal's own line number even when depth shifts.
        changed = 'msg = str("hi")\nother = "world"\n'
        self.assertEqual(scope._first_difference(scope._string_sites(before), scope._string_sites(changed)), 1)

    def test_no_python_reads_for_path_only_checks(self):
        self.change("main.py", "pass", "pass")
        with patch.object(scope, "read_workspace_text") as read:
            status = scope.inspect_scope(scope.Scope(add_regression=True), self.sid, ["main.py"])
            self.assertEqual(status, ("regression_test_edit_missing",))
            read.assert_not_called()
