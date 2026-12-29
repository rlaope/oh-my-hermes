from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from omh.codegraph.scanner import build_codegraph

ROOT = Path(__file__).resolve().parent.parent


def _text(skill: str) -> str:
    return (ROOT / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")


class CodegraphLanguageCoverageTests(unittest.TestCase):
    """Keep the shipped descriptions aligned with the source types the scanner reads."""

    def test_a_mixed_repository_counts_only_supported_files(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app.ts").write_text("export const x = 1;\n", encoding="utf-8")
            (root / "page.tsx").write_text("export const Page = () => <main/>", encoding="utf-8")
            (root / "main.go").write_text("package main\n", encoding="utf-8")
            stats = build_codegraph(root)["stats"]
        self.assertEqual(stats["file_count"], 2)
        self.assertEqual(stats["python_file_count"], 0)
        self.assertEqual(stats["typescript_file_count"], 2)

    def test_the_skills_state_the_static_language_boundary(self):
        for skill in ("omh-codebase-uml", "omh-codegraph-refresh"):
            with self.subTest(skill=skill):
                content = _text(skill).casefold()
                for language in ("python", "typescript", "tsx"):
                    self.assertIn(language, content)
                self.assertRegex(content, r"static[^.\n]{0,80}relative[^.\n]{0,80}import")
                self.assertIn("re-export", content)


class DebuggingReferencesTests(unittest.TestCase):
    def test_native_debugging_names_the_instruments(self):
        text = (ROOT / "skills/omh-native-debugging/references/native-debug-loop.md").read_text(encoding="utf-8")
        for needle in ("-fsanitize=address", "Valgrind", "rr record", "core file", "lldb --batch", "gdb -batch"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)

    def test_lldb_batch_reads_the_crash_through_one_line_on_crash(self):
        """`-o` reads run at a breakpoint stop; at a crash only `-k` reads run, and `-k 'quit 1'` ends the session."""
        text = (ROOT / "skills/omh-native-debugging/references/native-debug-loop.md").read_text(encoding="utf-8")
        self.assertIn("-o bt -o 'frame variable' -k bt -k 'frame variable' -k 'quit 1'", text)
        self.assertIn("was not executed when it was written", text)
        self.assertNotIn("thread apply all bt`)", text.replace("gdb: `thread apply all bt`", ""))

    def test_the_required_checks_come_from_the_ruleset_and_a_missing_one_is_evidence_missing(self):
        text = _text("omh-verification-gate")
        self.assertIn("rules/branches/", text)
        self.assertIn("a required context with no result is missing evidence", text)

    def test_the_merge_commit_is_read_from_the_checkout_log(self):
        text = _text("omh-build-failure-triage")
        self.assertIn("HEAD is now at", text)
        self.assertIn("returns the PR head", text)
        self.assertIn("introduced` only after one rerun at head fails again", text)

    def test_bisect_exit_codes_are_stated(self):
        text = (ROOT / "skills/omh-git-workflow/references/git-repair-method.md").read_text(encoding="utf-8")
        self.assertIn("a build failure exits 125", text)
        self.assertIn("rerere.enabled", text)


if __name__ == "__main__":
    unittest.main()
