"""A `dir` card in a folder without Git closes on its passing check; a Git workspace still needs a clean commit."""

from __future__ import annotations

from unittest import mock

from test_card_contract import CARD, TASK, CardBoard, _remove

from omh.plugin_bundle.omh import kanban_lifecycle

PLAIN = CARD.replace('`git grep -q "VALUE = 2" -- app.py`', "`python3 check.py`")


class PlainFolderTests(CardBoard):
    def folder(self) -> None:
        """A card folder no repository holds, with a check that passes while app.py says 2."""
        _remove(self.repo / ".git")
        (self.repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
        (self.repo / "check.py").write_text("from app import VALUE\nraise SystemExit(VALUE != 2)\n", encoding="utf-8")

    def closing(self) -> str:
        return self.refusal("kanban_complete", {"task_id": TASK, "summary": "done"})

    def test_a_file_changed_after_the_check_stops_the_close(self) -> None:
        self.folder()
        self.claim(PLAIN)
        self.assertTrue(self.verify())
        (self.repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
        self.assertIn("checks_failed", self.closing())

    def test_a_scratch_folder_without_git_is_still_refused(self) -> None:
        self.folder()
        self.claim(PLAIN)
        self.sql("UPDATE tasks SET workspace_kind = 'scratch' WHERE id = ?", TASK)
        with self.assertRaisesRegex(ValueError, "git_head_unreadable"):
            self.verify()
        self.assertIn("git init", self.closing())

    def test_a_dirty_git_dir_workspace_is_still_refused(self) -> None:
        self.claim()
        self.fix()
        (self.repo / "left.txt").write_text("x", encoding="utf-8")
        self.assertFalse(self.verify())
        self.assertIn("dirty_worktree", self.closing())

    def test_a_folder_inside_a_repository_is_not_plain(self) -> None:
        (self.repo / "sub").mkdir()
        self.assertFalse(kanban_lifecycle._no_git(self.repo / "sub"))

    def test_damaged_bare_repository_is_not_a_plain_folder(self) -> None:
        self.folder()
        (self.repo / "HEAD").write_text("unreadable", encoding="utf-8")
        (self.repo / "objects").mkdir()
        (self.repo / "refs").mkdir()
        self.assertFalse(kanban_lifecycle._no_git(self.repo))

    def test_a_timeout_cannot_preserve_a_stale_plain_folder_receipt(self) -> None:
        self.folder()
        self.claim(PLAIN)
        self.assertTrue(self.verify())
        with mock.patch.object(kanban_lifecycle, "verify_kanban_task", side_effect=TimeoutError):
            self.assertIn("check_not_run", self.closing())

    def test_dir_workspace_without_git_verifies_and_completes(self) -> None:
        self.folder()
        self.claim(PLAIN)
        self.assertTrue(self.verify())
        line = self.worker_turn()["context"]
        self.assertIn("do not run `git init`", line)
        self.assertNotIn("Work, commit", line)
        self.assertEqual(self.closing(), "")
        self.close()
        self.assertEqual(self.status(), "done")
