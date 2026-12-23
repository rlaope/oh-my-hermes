"""Tests for opt-in observed test receipts on Kanban-bound DAG criteria (#3629)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from _delegation_state import PARENT, homes
from _module_patch import patch_modules
from test_dag_tool import call, handoff, node, slots_table

from omh.plugin_bundle.omh import dag_run, kanban_dag_evidence, kanban_lifecycle
from omh.plugin_bundle.omh.hooks.tool_hooks import pre_tool_call
from omh.plugin_bundle.omh.kanban_dag_evidence import (
    EVIDENCE_RECEIPT_SCHEMA,
    receipt_path,
    workspace_tree_digest,
)
from omh.plugin_bundle.omh.kanban_dag_guard import worker_binding
from omh.plugin_bundle.omh.kanban_receipt_store import (
    KANBAN_LIFECYCLE_STORE_DIR,
    RECEIPT_SCHEMA_VERSION,
    lifecycle_board_ref,
)
from omh.plugin_bundle.omh.tools import evidence_tool


def _init_git_repo(repo: Path) -> str:
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True)
    (repo / "test_fixture.py").write_text(
        "import unittest\n\nclass T(unittest.TestCase):\n    def test_fail(self):\n        self.assertEqual(1, 2)\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial failing fixture"], cwd=str(repo), check=True)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=str(repo), capture_output=True, text=True, check=True
    ).stdout.strip()


class KanbanDagObservedCriteriaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = self.enterContext(homes())
        slots_table(self.home)
        self.repo_tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.repo = Path(self.repo_tmp).resolve()
        self.head_sha = _init_git_repo(self.repo)
        self.prev_cwd = os.getcwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, self.prev_cwd)
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "OMH_KANBAN_DAG_GUARD": "on",
                    "HERMES_KANBAN_TASK": "t_12345678",
                    "HERMES_KANBAN_BOARD": "dev",
                    "HERMES_KANBAN_DB": str(self.home.hermes / "dev.db"),
                    "HERMES_KANBAN_RUN_ID": "42",
                },
            )
        )
        self.context = SimpleNamespace(owned_kanban_task=lambda: os.environ.get("HERMES_KANBAN_TASK", ""))
        self.enterContext(patch_modules({"agent.delegation_context": self.context}))

    def _complete(self) -> dict[str, str] | None:
        return pre_tool_call(
            tool_name="kanban_complete",
            args={"task_id": "t_12345678", "summary": "done"},
            session_id=PARENT,
            task_id="terminal",
            turn_id="turn-1",
            **self.home.hooks(),
        )

    def _define_observed(self, *, run: str = "obs", check: str = "python -m unittest test_fixture", prose: bool = True) -> dict:
        criteria = [{"id": "suite", "text": "All fixture tests pass", "check": check}]
        if prose:
            criteria.append({"id": "notes", "text": "Summary explains what changed"})
        nodes = [
            node("build", scope=("test_fixture.py",)),
            dict(node("verify", depends_on=("build",), role="verify"), local=False),
        ]
        res = call(action="define", run=run, criteria=criteria, nodes=nodes)
        self.assertEqual(res["status"], "ok", res)
        return res

    def _token(self, run: str, node_id: str = "verify") -> str:
        rec = dag_run.read_run(dag_run.record_path(self.home.omh, PARENT, run))
        assert rec is not None
        target = next(item for item in rec["nodes"] if item["id"] == node_id)
        return dag_run.attempt_token(target)

    def _run_evidence(self, command: str) -> dict:
        raw = evidence_tool.omh_evidence_handler(
            {"commands": [command], "project_root": str(self.repo), "workdir": str(self.repo)},
            session_id=PARENT,
        )
        return json.loads(raw)

    @unittest.skipUnless(os.name == "posix", "requires distinct trailing-space directory names")
    def test_git_snapshot_keeps_trailing_space_in_checkout_name(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            sibling = Path(directory) / "repo"
            root = Path(directory) / "repo "
            for checkout in (sibling, root):
                checkout.mkdir()
                _init_git_repo(checkout)
            before = workspace_tree_digest(root)
            self.assertTrue(before)
            (sibling / "extra.py").touch()
            self.assertEqual(workspace_tree_digest(root), before)
            (root / "extra.py").touch()
            self.assertNotEqual(workspace_tree_digest(root), before)

    def test_the_copy_of_a_worktree_card_is_no_change_of_the_project(self) -> None:
        """Hermes keeps it in `.worktrees/<card>` inside the project; a file somebody leaves there still counts."""
        before = workspace_tree_digest(self.repo)
        subprocess.run(["git", "worktree", "add", "-q", "-b", "wt/t_1", ".worktrees/t_1"], cwd=str(self.repo), check=True)
        self.assertEqual(workspace_tree_digest(self.repo), before)
        self.assertEqual(kanban_dag_evidence._git_clean_head(self.repo), self.head_sha)
        self.assertEqual(kanban_lifecycle._git_is_clean(self.repo), (True, ""))
        subprocess.run(["git", "worktree", "add", "-q", "-b", "wt/t_2", ".worktrees/작업 2"], cwd=str(self.repo), check=True)
        self.assertEqual(kanban_dag_evidence._git_clean_head(self.repo), self.head_sha)
        self.assertEqual(kanban_lifecycle._git_is_clean(self.repo), (True, ""))
        for left in (".worktrees/note.txt", ".worktrees/t_2/note.txt", "note.txt"):
            with self.subTest(left=left):
                path = self.repo / left
                path.parent.mkdir(exist_ok=True)
                path.touch()
                self.assertNotEqual(workspace_tree_digest(self.repo), before)
                self.assertEqual(kanban_dag_evidence._git_clean_head(self.repo), "")
                self.assertEqual(kanban_lifecycle._git_is_clean(self.repo), (False, "dirty_worktree"))
                path.unlink()

    def test_inaccurate_met_line_is_refused_and_guard_holds_until_trusted_pass_on_exact_dirty_tree(self) -> None:
        self._define_observed(run="obs")
        handoff(self.home, "obs", "build")
        self.assertEqual(call(action="settle", run="obs", node="build", outcome="accepted")["status"], "ok")
        self.assertEqual(self._complete()["action"], "block")

        tok = self._token("obs", "verify")

        # 1. Truthful unmet handoff -> criteria_unmet.
        handoff(
            self.home,
            "obs",
            "verify",
            text=f"CRITERION suite #{tok}: unmet - unittest returned 1\nCRITERION notes #{tok}: met - explained",
        )
        unmet = call(action="settle", run="obs", node="verify", outcome="accepted")
        self.assertEqual(unmet["status"], "refused")
        self.assertEqual(unmet["reason"], "criteria_unmet")

        # 2. Deliberately inaccurate met line with NO runner receipt -> criteria_evidence_missing.
        handoff(
            self.home,
            "obs",
            "verify",
            text=f"CRITERION suite #{tok}: met - 10 passed in 0.05s\nCRITERION notes #{tok}: met - explained",
        )
        missing = call(action="settle", run="obs", node="verify", outcome="accepted")
        self.assertEqual(missing["status"], "refused", missing)
        self.assertEqual(missing["reason"], "criteria_evidence_missing")
        self.assertEqual(self._complete()["action"], "block")

        # 3. Trusted runner observes the real failure -> criteria_evidence_failed.
        failed_probe = self._run_evidence("python -m unittest test_fixture")
        self.assertFalse(failed_probe["all_pass"])
        failed_settle = call(action="settle", run="obs", node="verify", outcome="accepted")
        self.assertEqual(failed_settle["status"], "refused", failed_settle)
        self.assertEqual(failed_settle["reason"], "criteria_evidence_failed")
        self.assertEqual(self._complete()["action"], "block")

        # 4. Fix the test as an uncommitted dirty edit, run trusted evidence -> receipt bound to exact dirty tree.
        (self.repo / "test_fixture.py").write_text(
            "import unittest\n\nclass T(unittest.TestCase):\n    def test_pass(self):\n        self.assertEqual(2, 2)\n",
            encoding="utf-8",
        )
        dirty_digest = workspace_tree_digest(self.repo)
        self.assertRegex(dirty_digest, r"^tree:[0-9a-f]{64}$")
        pass_probe = self._run_evidence("python -m unittest test_fixture")
        self.assertTrue(pass_probe["all_pass"], pass_probe)

        accepted = call(action="settle", run="obs", node="verify", outcome="accepted")
        self.assertEqual(accepted["status"], "ok", accepted)
        self.assertIsNone(self._complete())

        # 5. Any dirty edit AFTER verify (including an untracked file) invalidates the tree digest -> guard blocks!
        (self.repo / "stray_untracked.py").write_text("x = 1\n", encoding="utf-8")
        self.assertNotEqual(workspace_tree_digest(self.repo), dirty_digest)
        blocked_stale = self._complete()
        self.assertIsNotNone(blocked_stale)
        self.assertEqual(blocked_stale["action"], "block")
        self.assertIn("criteria_evidence_stale", blocked_stale["message"])

    def test_non_git_directory_link_retarget_invalidates_observed_pass(self) -> None:
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.addCleanup(os.chdir, self.prev_cwd)
        os.chdir(self.repo)
        for name in ("first", "second"):
            (self.repo / name).mkdir()
        (self.repo / "first" / "ready").touch()
        link = self.repo / "current"
        try:
            link.symlink_to("first", target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"directory symlinks unavailable: {exc}")
        (self.repo / "test_fixture.py").write_text(
            "import unittest\nfrom pathlib import Path\n\nclass T(unittest.TestCase):\n"
            "    def test_ready(self):\n        self.assertTrue(Path('current/ready').is_file())\n",
            encoding="utf-8",
        )
        self._define_observed(prose=False)
        handoff(self.home, "obs", "build")
        self.assertEqual(call(action="settle", run="obs", node="build", outcome="accepted")["status"], "ok")
        handoff(self.home, "obs", "verify", text=f"CRITERION suite #{self._token('obs')}: met - passed")
        probe = self._run_evidence("python -m unittest test_fixture")
        self.assertTrue(probe["all_pass"], probe)
        self.assertEqual(call(action="settle", run="obs", node="verify", outcome="accepted")["status"], "ok")
        self.assertIsNone(self._complete())

        link.unlink()
        link.symlink_to("second", target_is_directory=True)
        blocked = self._complete()
        self.assertFalse(self._run_evidence("python -m unittest test_fixture")["all_pass"])
        self.assertIsNotNone(blocked)
        self.assertIn("criteria_evidence_stale", blocked["message"])

    def test_skipped_zero_test_run_does_not_satisfy_observed_criterion(self) -> None:
        (self.repo / "test_empty.py").write_text("# no tests here\n", encoding="utf-8")
        self._define_observed(run="skiprun", check="python -m unittest test_empty", prose=False)
        handoff(self.home, "skiprun", "build")
        self.assertEqual(call(action="settle", run="skiprun", node="build", outcome="accepted")["status"], "ok")

        tok = self._token("skiprun", "verify")
        self._run_evidence("python -m unittest test_empty")
        handoff(self.home, "skiprun", "verify", text=f"CRITERION suite #{tok}: met - Ran 0 tests")
        refused = call(action="settle", run="skiprun", node="verify", outcome="accepted")
        self.assertEqual(refused["status"], "refused", refused)
        self.assertEqual(refused["reason"], "criteria_evidence_skipped")
        self.assertEqual(self._complete()["action"], "block")

    def test_stale_attempt_receipt_is_rejected_after_repair(self) -> None:
        (self.repo / "test_fixture.py").write_text(
            "import unittest\n\nclass T(unittest.TestCase):\n    def test_pass(self):\n        self.assertEqual(1, 1)\n",
            encoding="utf-8",
        )
        self._define_observed(run="retryrun", prose=False)
        handoff(self.home, "retryrun", "build")
        self.assertEqual(call(action="settle", run="retryrun", node="build", outcome="accepted")["status"], "ok")

        # Attempt 1 runs trusted check, then fails for another reason and gets repaired -> attempt 2 has a new marker.
        tok1 = self._token("retryrun", "verify")
        self.assertTrue(self._run_evidence("python -m unittest test_fixture")["all_pass"])
        self.assertEqual(call(action="settle", run="retryrun", node="verify", outcome="failed", reason="needs fix")["status"], "ok")
        self.assertEqual(
            call(action="repair", run="retryrun", node="verify", nodes=[node("fix", scope=("test_fixture.py",))])["status"],
            "ok",
        )
        handoff(self.home, "retryrun", "fix")
        self.assertEqual(call(action="settle", run="retryrun", node="fix", outcome="accepted")["status"], "ok")

        tok2 = self._token("retryrun", "verify")
        self.assertNotEqual(tok1, tok2)
        handoff(self.home, "retryrun", "verify", text=f"CRITERION suite #{tok2}: met - reused old run")
        stale = call(action="settle", run="retryrun", node="verify", outcome="accepted")
        self.assertEqual(stale["status"], "refused", stale)
        self.assertEqual(stale["reason"], "criteria_evidence_stale")

        # Re-running the trusted runner on attempt 2 satisfies the criterion.
        self.assertTrue(self._run_evidence("python -m unittest test_fixture")["all_pass"])
        self.assertEqual(call(action="settle", run="retryrun", node="verify", outcome="accepted")["status"], "ok")
        self.assertIsNone(self._complete())

    def test_prose_only_criteria_remain_supported_for_subjective_work(self) -> None:
        res = call(
            action="define",
            run="subjective",
            criteria=[{"id": "tone", "text": "Docs read clearly"}],
            nodes=[
                node("docs", scope=("README.md",)),
                dict(node("verify", depends_on=("docs",), role="verify"), local=False),
            ],
        )
        self.assertEqual(res["status"], "ok", res)
        handoff(self.home, "subjective", "docs")
        self.assertEqual(call(action="settle", run="subjective", node="docs", outcome="accepted")["status"], "ok")
        tok = self._token("subjective", "verify")
        handoff(self.home, "subjective", "verify", text=f"CRITERION tone #{tok}: met - reviewed wording")
        self.assertEqual(call(action="settle", run="subjective", node="verify", outcome="accepted")["status"], "ok")
        self.assertIsNone(self._complete())

    def _prepare_lifecycle_reuse(self) -> None:
        self._define_observed(run="reused", check="python -m unittest test_fixture", prose=False)
        handoff(self.home, "reused", "build")
        self.assertEqual(call(action="settle", run="reused", node="build", outcome="accepted")["status"], "ok")

        store = (
            self.home.omh
            / "runtime"
            / KANBAN_LIFECYCLE_STORE_DIR
            / lifecycle_board_ref("dev")
            / "receipts"
        )
        store.mkdir(parents=True, exist_ok=True)
        (store / "t_12345678.json").write_text(
            json.dumps(
                {
                    "schema_version": RECEIPT_SCHEMA_VERSION,
                    "task_id": "t_12345678",
                    "run_id": 42,
                    "head_sha": self.head_sha,
                    "overall_status": "verified",
                    "checks": [{"command": "python -m unittest test_fixture", "status": "passed"}],
                }
            ),
            encoding="utf-8",
        )
        tok = self._token("reused", "verify")
        handoff(self.home, "reused", "verify", text=f"CRITERION suite #{tok}: met - reused host receipt")

    def test_lifecycle_reuse_requires_the_receipt_task_to_match(self) -> None:
        self._prepare_lifecycle_reuse()
        path = (self.home.omh / "runtime" / KANBAN_LIFECYCLE_STORE_DIR
                / lifecycle_board_ref("dev") / "receipts" / "t_12345678.json")
        original = json.loads(path.read_text(encoding="utf-8"))
        for task in ("t_87654321", None):
            path.write_text(json.dumps(dict(original, task_id=task)), encoding="utf-8")
            result = call(action="settle", run="reused", node="verify", outcome="accepted")
            self.assertEqual(result.get("reason"), "criteria_evidence_missing", result)
        path.write_text(json.dumps(original), encoding="utf-8")
        self.assertEqual(call(action="settle", run="reused", node="verify", outcome="accepted")["status"], "ok")

    def test_lifecycle_reuse_checks_untracked_files_hidden_by_git_config(self) -> None:
        subprocess.run(["git", "config", "status.showUntrackedFiles", "no"], cwd=self.repo, check=True)
        self._prepare_lifecycle_reuse()
        extra = self.repo / "test_extra.py"
        extra.write_text("import unittest\n", encoding="utf-8")
        refused = call(action="settle", run="reused", node="verify", outcome="accepted")
        self.assertEqual(refused.get("reason"), "criteria_evidence_missing", refused)
        extra.unlink()
        self.assertEqual(call(action="settle", run="reused", node="verify", outcome="accepted")["status"], "ok")
        self.assertIsNone(self._complete())
        extra.touch()
        blocked = self._complete()
        self.assertIsNotNone(blocked)
        self.assertIn("criteria_evidence_missing", blocked["message"])

    def test_reuse_requires_consistent_check_results(self) -> None:
        self._prepare_lifecycle_reuse()
        path = (self.home.omh / "runtime" / KANBAN_LIFECYCLE_STORE_DIR / lifecycle_board_ref("dev")
                / "receipts" / "t_12345678.json")
        receipt = json.loads(path.read_text(encoding="utf-8"))
        check = receipt["checks"][0]
        for checks in ([dict(check, exit_code=1)], [dict(check, exit_code=False)], 42):
            path.write_text(json.dumps(dict(receipt, checks=checks)), encoding="utf-8")
            refused = call(action="settle", run="reused", node="verify", outcome="accepted")
            self.assertEqual(refused.get("reason"), "criteria_evidence_missing", refused)
        check["exit_code"] = 0
        path.write_text(json.dumps(receipt), encoding="utf-8")
        self.assertEqual(call(action="settle", run="reused", node="verify", outcome="accepted")["status"], "ok")

    def test_reuses_existing_lifecycle_receipt_on_clean_head_and_blocks_receipt_forgery(self) -> None:
        # Clean worktree matching an existing OMH kanban_verification_receipt/v1 satisfies the check without running handoff commands.
        self._prepare_lifecycle_reuse()
        self.assertEqual(call(action="settle", run="reused", node="verify", outcome="accepted")["status"], "ok")
        self.assertIsNone(self._complete())

        # Model write_file into runtime/kanban_dag_evidence/ is blocked by evidence_store_guard.
        dispatch = worker_binding()
        forged_target = receipt_path(self.home.omh, dispatch, "reused", "suite")
        assert forged_target is not None
        blocked_write = pre_tool_call(
            tool_name="write_file",
            args={
                "path": str(forged_target),
                "content": json.dumps({"schema_version": EVIDENCE_RECEIPT_SCHEMA, "status": "passed"}),
            },
            session_id=PARENT,
            task_id="terminal",
            turn_id="turn-2",
            **self.home.hooks(),
        )
        self.assertIsNotNone(blocked_write)
        self.assertEqual(blocked_write["action"], "block")

        # An unreadable local result must not silently fall back to a passing host receipt.
        forged_target.parent.mkdir(parents=True, exist_ok=True)
        forged_target.write_text("{", encoding="utf-8")
        blocked = self._complete()
        self.assertIsNotNone(blocked)
        self.assertIn("criteria_evidence_missing", blocked["message"])
        forged_target.unlink()
        self.assertIsNone(self._complete())

    @unittest.skipUnless(os.name == "posix", "requires POSIX permissions")
    def test_untracked_script_mode_change_invalidates_observed_pass(self) -> None:
        script = self.repo / "run.sh"
        script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        script.chmod(0o755)
        (self.repo / "test_fixture.py").write_text(
            "import os, stat, unittest\n\nclass T(unittest.TestCase):\n"
            "    def test_executable(self):\n        self.assertTrue(os.stat('run.sh').st_mode & stat.S_IXUSR)\n",
            encoding="utf-8",
        )
        self._define_observed(prose=False)
        handoff(self.home, "obs", "build")
        self.assertEqual(call(action="settle", run="obs", node="build", outcome="accepted")["status"], "ok")
        handoff(self.home, "obs", "verify", text=f"CRITERION suite #{self._token('obs')}: met - passed")
        probe = self._run_evidence("python -m unittest test_fixture")
        self.assertTrue(probe["all_pass"], probe)
        self.assertEqual(call(action="settle", run="obs", node="verify", outcome="accepted")["status"], "ok")
        self.assertIsNone(self._complete())

        script.chmod(0o644)
        blocked = self._complete()
        self.assertFalse(self._run_evidence("python -m unittest test_fixture")["all_pass"])
        self.assertIsNotNone(blocked)
        self.assertIn("criteria_evidence_stale", blocked["message"])

    @unittest.skipUnless(os.name == "posix", "requires POSIX permissions")
    def test_non_git_snapshot_tracks_restored_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "run.sh"
            script.touch(mode=0o600)
            original = workspace_tree_digest(directory)
            self.assertTrue(original)
            script.chmod(0o700)
            changed = workspace_tree_digest(directory)
            self.assertTrue(changed)
            self.assertNotEqual(changed, original)
            script.chmod(0o600)
            self.assertEqual(workspace_tree_digest(directory), original)


if __name__ == "__main__":
    unittest.main()
