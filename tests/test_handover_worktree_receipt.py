"""A Handover card follows the checkout Hermes dispatches, not the caller's."""

from contextlib import chdir
from pathlib import Path
import json
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from _kanban_stock import isolated_stock_command, isolated_stock_env

from test_card_contract import CARD, ON, CardBoard, TASK
from test_kanban_lifecycle_e2e import _commit_file, _git, _init_repo

from omh.plugin_bundle.omh import kanban_lifecycle as lifecycle, main_session

import _run_temp  # noqa: F401  (private temp directory for this run)


class HandoverWorktreeTests(CardBoard):
    def setUp(self) -> None:
        super().setUp()
        self.claim()
        self.dev = self.repo.parent / "dev"
        _git(self.repo, "worktree", "add", "-b", "development", str(self.dev))
        self.sha = _commit_file(self.dev, "app.py", "VALUE = 2\n", "development")
        self.args = dict(omh_home=self.omh, hermes_home=self.hermes, board="default", task_id=TASK)

    def test_same_commit_in_another_checkout_cannot_replace_receipt(self) -> None:
        _git(self.repo, "merge", "--ff-only", self.sha)
        self.assertEqual(_git(self.repo, "rev-parse", "HEAD"), self.sha)
        receipt = lifecycle.verify_kanban_task(**self.args)
        self.assertTrue(receipt["ok"])
        with self.assertRaisesRegex(ValueError, "workspace_mismatch"):
            lifecycle.verify_kanban_task(**self.args, workdir_override=self.dev)
        self.assertEqual(lifecycle.load_task_receipt(**self.args), receipt)
        self.assertEqual(self.refusal("kanban_complete", {"task_id": TASK, "summary": "done"}), "")

    def test_dir_card_cannot_mint_an_unusable_receipt(self) -> None:
        with self.assertRaisesRegex(ValueError, "workspace_mismatch"):
            lifecycle.verify_kanban_task(**self.args, workdir_override=self.dev)
        self.assertIsNone(lifecycle.load_task_receipt(**self.args))

    def test_native_worktree_owns_both_checks_even_when_original_passes(self) -> None:
        # Hermes replaces the repo anchor with the dispatched checkout before the worker runs.
        self.sql("UPDATE tasks SET workspace_kind = 'worktree', workspace_path = ? WHERE id = ?", str(self.dev), TASK)
        self.fix()
        self.assertNotEqual(_git(self.repo, "rev-parse", "HEAD"), self.sha)
        receipt = lifecycle.verify_kanban_task(**self.args)
        self.assertTrue(receipt["ok"])
        self.assertEqual(receipt["commit_sha"], self.sha)
        with self.assertRaisesRegex(ValueError, "workspace_mismatch"):
            lifecycle.verify_kanban_task(**self.args, workdir_override=self.repo)
        self.assertEqual(lifecycle.load_task_receipt(**self.args), receipt)
        for action in ("kanban_complete", "kanban_request_review"):
            self.assertEqual(self.refusal(action, {"task_id": TASK, "summary": "done"}), "")
        _commit_file(self.dev, "later", "changed", "later")
        self.assertIn("stale_receipt_commit", self.refusal("kanban_complete", {"task_id": TASK, "summary": "done"}))
        updated = lifecycle.verify_kanban_task(**self.args, workdir_override=self.dev)
        self.assertTrue(updated["ok"])
        self.assertEqual(updated["commit_sha"], _git(self.dev, "rev-parse", "HEAD"))
        self.close()
        self.assertEqual(self.status(), "done")

    def test_handover_distinguishes_isolated_git_changes_from_in_place_jobs(self) -> None:
        with mock.patch.object(main_session.runtime_paths, "runtime_cwd", return_value=self.repo):
            note = main_session._hand_over(self.hermes)
        self.assertIn("workspace_kind worktree", note)
        self.assertIn("in place use dir", note)
        self.assertIn(f"workspace_path {self.repo}", note)
        self.assertIn("HERMES_KANBAN_WORKSPACE", str(self.worker_turn()))
    def test_dir_accepts_relative_alias_but_not_a_relative_assignment(self) -> None:
        self.fix()
        with chdir(self.repo.parent):
            self.assertTrue(lifecycle.verify_kanban_task(**self.args, workdir_override="repo/../repo")["ok"])
            self.sql("UPDATE tasks SET workspace_path = ? WHERE id = ?", "repo", TASK)
            with self.assertRaisesRegex(ValueError, "workspace_unavailable"):
                lifecycle.verify_kanban_task(**self.args)
            self.assertIn("workspace_unavailable", self.refusal("kanban_complete", {"task_id": TASK, "summary": "done"}))

    def test_missing_or_deleted_assignment_never_falls_back_to_override(self) -> None:
        deleted = self.repo.parent / "deleted"
        deleted.mkdir()
        deleted.rmdir()
        for path in (None, str(deleted)):
            with self.subTest(path=path):
                self.sql("UPDATE tasks SET workspace_path = ? WHERE id = ?", path, TASK)
                with self.assertRaisesRegex(ValueError, "workspace_unavailable"):
                    lifecycle.verify_kanban_task(**self.args, workdir_override=self.dev)
                self.assertIsNone(lifecycle.load_task_receipt(**self.args))

    def test_symlink_alias_is_checked_but_never_used_as_the_working_directory(self) -> None:
        self.fix()
        link = self.repo.parent / "alias"
        try:
            link.symlink_to(self.repo, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"directory symlinks unavailable: {exc}")
        receipt = lifecycle.verify_kanban_task(**self.args, workdir_override=link)
        self.assertTrue(receipt["ok"])
        link.unlink()
        link.symlink_to(self.dev, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "workspace_mismatch"):
            lifecycle.verify_kanban_task(**self.args, workdir_override=link)
        self.assertEqual(lifecycle.load_task_receipt(**self.args), receipt)


class InstalledWorktreeTests(unittest.TestCase):
    def test_dispatch_to_completion(self) -> None:
        stock = isolated_stock_command()
        if stock is None:
            self.skipTest("no stock Hermes checkout")
        command, extra = stock
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory).resolve()
            repo = home / "repo"
            _init_repo(repo)
            (home / "config.yaml").write_text(ON, encoding="utf-8")
            shutil.copytree(Path(lifecycle.__file__).parent, home / "plugins" / "omh", ignore=shutil.ignore_patterns("__pycache__"))
            env = isolated_stock_env(home, {**extra, "OMH_HOME": str(home / "omh")})

            def run(*args: str) -> str:
                result = subprocess.run(args, cwd=home, env=env, capture_output=True, text=True, timeout=120)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return result.stdout.strip()

            # Replace only the model worker launch. Hermes claims the card and records the checkout.
            run(command[0], "-P", "-c", """
from hermes_cli import kanban_db as db
import sys
from hermes_cli.kanban_db_connect import connect
from hermes_cli.kanban_db_dispatch import dispatch_once
db.init_db()
conn = connect()
task = db.create_task(conn, title="card", body=sys.argv[1], assignee="default",
                      workspace_kind="worktree", workspace_path=sys.argv[2])
result = dispatch_once(conn, spawn_fn=lambda *args, **kwargs: None)
assert result.spawned, result
card = db.get_task(conn, task)
assert card.status == "running" and card.workspace_path == result.spawned[0][2]
from pathlib import Path
import json
Path("assignment.json").write_text(json.dumps([task, card.workspace_path]), encoding="utf-8")
""", CARD, str(repo))
            task, path = json.loads((home / "assignment.json").read_text(encoding="utf-8"))
            workspace = Path(path)
            self.assertFalse(workspace.samefile(repo))
            sha = _commit_file(workspace, "app.py", "VALUE = 2\n", "two")
            args = dict(omh_home=home / "omh", hermes_home=home, board="default", task_id=task)
            receipt = lifecycle.verify_kanban_task(**args)
            self.assertTrue(receipt["ok"])
            self.assertEqual(receipt["commit_sha"], sha)
            self.assertTrue(lifecycle.evaluate_completion_gate(**args, tool_name="kanban_request_review")[0])
            run(*command, "kanban", "complete", task, "--summary", "done")
            shown = run(*command, "kanban", "show", task, "--json")
            self.assertEqual(json.loads(shown[shown.index("{"):])["task"]["status"], "done")
