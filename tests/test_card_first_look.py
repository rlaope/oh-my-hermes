"""The one line on a card whose check already passed before the work began (`card_contract: on`)."""

from __future__ import annotations

import errno
import os
import sqlite3
import time
import unittest
from unittest import mock

from _local_package import load_local_package
from test_card_contract import CARD, CHECK, TASK, CardBoard
from test_kanban_lifecycle_e2e import _commit_file, _git

load_local_package()

from omh.plugin_bundle.omh import kanban_lifecycle  # noqa: E402


class FirstLookTests(CardBoard):
    def card(self, check: str, run: int = 1) -> None:
        self.claim(CARD.replace("git grep -q \"VALUE = 2\" -- app.py", check), run=run)

    def lines(self) -> list[str]:
        return [f"{author}: {body}" for author, body in self.sql("SELECT author, body FROM task_comments ORDER BY id")]

    def script(self, text: str) -> None:
        """A committed Python file that is the check: it starts on Windows too."""
        _commit_file(self.repo, "check.py", text, "check")

    def own_folder(self) -> None:
        """Hermes names the worktree or the scratch folder it makes for a card after the card."""
        self.repo = self.repo.rename(self.repo.with_name(TASK))

    def assert_quiet(self, answer: dict | None) -> None:
        self.assertNotEqual((answer or {}).get("action"), "block")
        self.assertEqual((self.status(), self.lines(), _git(self.repo, "status", "--porcelain")), ("running", [], ""))

    def test_a_check_that_passes_before_the_work_is_named_once(self) -> None:
        self.fix()
        self.claim()
        self.assertEqual(self.lines(), [])  # the claim holds Hermes' dispatch lock
        self.worker_turn()
        self.worker_turn()
        self.assertEqual(self.lines(), [f"omh: This card's check already passed before the work began (`{CHECK}`), so passing it again proves nothing new."])
        self.assertEqual((self.status(), _git(self.repo, "status", "--porcelain")), ("running", ""))

    def test_a_check_that_fails_or_cannot_run_yet_gets_no_line(self) -> None:
        for run, check in enumerate((CHECK, "python3 -m unittest test_new.py", "python3 check.py", "pytest -q", "python3 -m unittest discover -s empty"), 1):
            with self.subTest(check=check):
                self.card(check, run=run)
                self.assert_quiet(self.worker_turn(run))

    def test_a_check_outside_the_commit_gets_no_line(self) -> None:
        _commit_file(self.repo, ".gitignore", "check.py\n", "ignore it")
        (self.repo / "check.py").write_text("", encoding="utf-8")
        self.card("python3 check.py")
        self.assert_quiet(self.worker_turn())

    def test_only_the_state_before_the_work_counts(self) -> None:
        self.claim()
        self.worker_turn()
        self.fix()
        self.sql("UPDATE task_runs SET started_at = started_at - 60")
        self.card("git grep -q \"= 2\" -- app.py", run=2)
        self.assert_quiet(self.worker_turn(run=2))

    def test_uncommitted_files_at_the_start_get_no_line_and_stay(self) -> None:
        self.fix()
        (self.repo / "notes.txt").write_text("mine\n", encoding="utf-8")
        self.claim()
        self.worker_turn()
        (self.repo / "notes.txt").unlink()
        self.assert_quiet(self.worker_turn())

    def test_a_changed_card_gets_its_new_check_looked_at(self) -> None:
        self.claim("just do it")
        self.assertEqual(self.status(), "blocked")
        self.claim(run=2)
        self.worker_turn(run=2)
        self.assertEqual(self.lines(), [])
        self.card("git grep -q VALUE -- app.py", run=3)
        self.worker_turn(run=3)
        self.assertEqual(len(self.lines()), 1)

    def test_what_a_check_changes_is_put_back_and_gets_no_line(self) -> None:
        """A snapshot written before the work would judge the work later."""
        self.own_folder()
        self.script("import pathlib\npathlib.Path('app.py').write_text('VALUE = 3\\n')\npathlib.Path('new').mkdir()\npathlib.Path('new/x.snap').write_text('old')\n")
        self.card("python3 check.py")
        self.assert_quiet(self.worker_turn())
        self.assertEqual((self.repo / "app.py").read_text(encoding="utf-8"), "VALUE = 1\n")
        self.assertFalse((self.repo / "new").exists())

    def test_in_a_shared_folder_nothing_is_put_back(self) -> None:
        """Another card or a person may have saved or committed there while the check ran."""
        self.fix()
        run_check = kanban_lifecycle.run_check

        def meanwhile(*args, **kwargs):
            _commit_file(self.repo, "theirs.py", "THEIRS = 1\n", "their commit")
            (self.repo / "theirs.py").write_text("THEIRS = 2\n", encoding="utf-8")
            return run_check(*args, **kwargs)

        self.claim()
        with mock.patch.object(kanban_lifecycle, "run_check", side_effect=meanwhile):
            self.worker_turn()
        self.assertEqual((self.status(), self.lines()), ("running", []))
        self.assertEqual(_git(self.repo, "log", "-1", "--format=%s"), "their commit")
        self.assertEqual((self.repo / "theirs.py").read_text(encoding="utf-8"), "THEIRS = 2\n")

    def test_a_check_that_commits_is_put_back_too(self) -> None:
        self.own_folder()
        self.script("import subprocess\nsubprocess.run(['git', '-c', 'user.name=x', '-c', 'user.email=x@example.com', 'commit', '-q', '--allow-empty', '-m', 'x'], check=True)\n")
        head = _git(self.repo, "rev-parse", "HEAD")
        self.card("python3 check.py")
        self.assert_quiet(self.worker_turn())
        self.assertEqual(_git(self.repo, "rev-parse", "HEAD"), head)

    def test_a_slow_check_holds_the_worker_for_the_limit_only(self) -> None:
        self.own_folder()
        self.script("import pathlib, time\npathlib.Path('app.py').write_text('')\ntime.sleep(30)\n")
        self.card("python3 check.py")
        with mock.patch.object(kanban_lifecycle, "_FIRST_LOOK_SECONDS", 1):
            began = time.monotonic()
            answer = self.worker_turn()
        self.assertLess(time.monotonic() - began, 6)
        self.assert_quiet(answer)

    def test_the_limit_is_for_all_checks_together(self) -> None:
        self.script("import time\ntime.sleep(0.7)\n")
        self.card("python3 check.py` and `python3 ./check.py")
        with mock.patch.object(kanban_lifecycle, "_FIRST_LOOK_SECONDS", 1):
            self.assert_quiet(self.worker_turn())

    def test_a_card_that_ended_meanwhile_gets_no_line(self) -> None:
        self.fix()
        run_check = kanban_lifecycle.run_check
        for run, status in enumerate(("archived", "done", "blocked"), 1):
            def end(*args, now=status, **kwargs):
                self.sql("UPDATE tasks SET status = ?", now)
                return run_check(*args, **kwargs)

            with self.subTest(status=status), mock.patch.object(kanban_lifecycle, "run_check", side_effect=end) as ran:
                self.card(f"git grep -q -e \"VALUE = 2\" -e {status} -- app.py", run=run)
                self.worker_turn(run)
                self.assertEqual((ran.call_count, self.lines()), (1, []))

    def test_no_failure_stops_the_worker(self) -> None:
        self.fix()
        for run, (name, failure) in enumerate((
                ("_atomic_write_json", OSError(errno.ENOSPC, "No space left on device")), ("_git_head_sha", PermissionError(errno.EACCES, "denied")),
                ("run_check", UnicodeDecodeError("utf-8", b"\xff", 0, 1, "x")), ("_git_is_clean", RuntimeError("can't start new thread"))), 1):
            with self.subTest(name=name):
                self.card(f"git grep -q -e \"VALUE = 2\" -e {name} -- app.py", run=run)
                with mock.patch.object(kanban_lifecycle, name, side_effect=failure) as failed:
                    self.assert_quiet(self.worker_turn(run))
                self.assertTrue(failed.called)
        self.host.board.add_comment = mock.Mock(side_effect=sqlite3.OperationalError("database is locked"))
        self.claim(run=9)
        self.assert_quiet(self.worker_turn(run=9))
        self.assertTrue(self.host.board.add_comment.called)

    def test_a_folder_without_git_or_a_missing_one_gets_no_line(self) -> None:
        self.claim()
        for run, path in enumerate((str(self.omh), str(self.omh / "gone"), "", None), 1):
            with self.subTest(path=path), mock.patch.object(kanban_lifecycle, "run_check") as ran:
                self.sql("UPDATE tasks SET workspace_path = ?", path)
                for record in (self.omh / "runtime").rglob(f"{TASK}.json"):
                    record.write_text(record.read_text(encoding="utf-8").replace("card_looked_at", f"was_{run}"), encoding="utf-8")
                self.assert_quiet(self.worker_turn())
                self.assertFalse(ran.called)

    def test_switched_off_nothing_runs(self) -> None:
        self.fix()
        self.claim()
        self.switch("plugins:\n  enabled: [omh]\n")
        with mock.patch.object(kanban_lifecycle, "run_check") as ran:
            self.assert_quiet(self.worker_turn())
        self.assertFalse(ran.called)

    def test_a_folder_inside_the_repository_is_put_back_as_well(self) -> None:
        self.own_folder()
        _commit_file(self.repo, "sub/check.py", "import pathlib\npathlib.Path('../app.py').write_text('')\npathlib.Path('../new').write_text('')\n", "check")
        self.card("python3 check.py")
        self.sql("UPDATE tasks SET workspace_path = ?", str(self.repo / "sub"))
        self.assert_quiet(self.worker_turn())
        self.assertFalse(os.path.exists(self.repo / "new"))


if __name__ == "__main__":
    unittest.main()
