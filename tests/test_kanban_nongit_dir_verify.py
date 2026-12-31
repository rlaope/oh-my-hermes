"""A `dir` card in a folder without Git closes on its passing check; a Git workspace still needs a clean commit."""

from __future__ import annotations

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


def test_dir_workspace_without_git_verifies_and_completes() -> None:
    """The one command in the card's `Done when` names this function."""
    board = PlainFolderTests("folder")
    board.setUp()
    try:
        board.folder()
        board.claim(PLAIN)
        assert board.verify()
        assert board.closing() == ""
        board.close()
        assert board.status() == "done"
    finally:
        board.doCleanups()
