"""Tests for opt-in observed test receipts on Kanban-bound DAG criteria (#3629)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from _delegation_state import PARENT, homes
from _module_patch import patch_modules
from test_dag_tool import call, handoff, node, slots_table
from test_kanban_lifecycle_e2e import _STOCK_SCHEMA_SQL, _commit_file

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
    lifecycle_command_digest,
    lifecycle_workdir_ref,
    load_lifecycle_receipt,
)
from omh.plugin_bundle.omh.tools import evidence_tool


PASSING = "import unittest\n\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n"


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

    def test_two_verify_nodes_with_one_check_both_keep_their_receipt(self) -> None:
        """Mutation: leave the node out of the receipt's path: the second node's receipt replaces the first's."""
        (self.repo / "test_fixture.py").write_text(PASSING, encoding="utf-8")
        check = "python -m unittest test_fixture"
        defined = call(action="define", run="two", criteria=[{"id": "suite", "text": "Tests pass", "check": check}],
                       nodes=[node("build", scope=("test_fixture.py",)),
                              *(dict(node(name, depends_on=("build",), role="verify"), local=False)
                                for name in ("unit", "docs"))])
        self.assertEqual(defined["status"], "ok", defined)
        handoff(self.home, "two", "build")
        call(action="settle", run="two", node="build", outcome="accepted")
        for name in ("unit", "docs"):
            self.assertTrue(self._run_evidence(check)["all_pass"])
            handoff(self.home, "two", name, text=f"CRITERION suite #{self._token('two', name)}: met - ran it")
            settled = call(action="settle", run="two", node=name, outcome="accepted")
            self.assertEqual(settled["status"], "ok", settled)
        self.assertIsNone(self._complete())

    def test_a_receipt_of_the_release_before_still_counts(self) -> None:
        """Mutation: read only the node's own file. The receipt lay at `<run>/<criterion>.json`."""
        (self.repo / "test_fixture.py").write_text(PASSING, encoding="utf-8")
        self._define_observed(run="old", prose=False)
        handoff(self.home, "old", "build")
        call(action="settle", run="old", node="build", outcome="accepted")
        self.assertTrue(self._run_evidence("python -m unittest test_fixture")["all_pass"])
        store = self.home.omh / "runtime" / kanban_dag_evidence.EVIDENCE_STORE_DIR
        receipt, = store.glob("*/old/*.json")
        receipt.rename(receipt.with_name("suite.json"))
        handoff(self.home, "old", "verify", text=f"CRITERION suite #{self._token('old')}: met - ran it")
        self.assertEqual(call(action="settle", run="old", node="verify", outcome="accepted")["status"], "ok")
        self.assertIsNone(self._complete())

    def test_the_later_of_two_releases_receipts_counts(self) -> None:
        """Mutation: order the two files by their clocks, or read the shared one only without the node's own: what an
        older OMH saw afterwards is not read. A new check settles it."""
        (self.repo / "test_fixture.py").write_text(PASSING, encoding="utf-8")
        self._define_observed(run="old", prose=False)
        handoff(self.home, "old", "build")
        call(action="settle", run="old", node="build", outcome="accepted")

        def verdict() -> str:
            record = dag_run.read_run(dag_run.record_path(self.home.omh, PARENT, "old"))
            return kanban_dag_evidence.verify_observed_criteria(
                record, next(item for item in record["nodes"] if item["id"] == "verify"), omh_home=self.home.omh, workspace=self.repo)[0]

        def checked() -> str:
            self.assertTrue(self._run_evidence("python -m unittest test_fixture")["all_pass"])
            return verdict()

        self.assertEqual(checked(), "")
        own, = (self.home.omh / "runtime" / kanban_dag_evidence.EVIDENCE_STORE_DIR).glob("*/old/*.json")
        receipt, shared = json.loads(own.read_text(encoding="utf-8")), own.with_name("suite.json")
        for changes, reason in (
                ({"status": "failed"}, "criteria_evidence_failed"),
                ({"status": "failed", "observed_at": "2000-01-01T00:00:00+00:00"}, "criteria_evidence_failed"),  # a clock set back
                ({"status": "failed", "observed_at": "2999-01-01T00:00:00+00:00"}, "criteria_evidence_failed"),
                # Another node's result, good or bad, took the place of whatever stood there for this one.
                ({"status": "failed", "node": "another"}, "criteria_evidence_stale"),
                ({"node": "another"}, "criteria_evidence_stale"),
                ({"status": "?"}, "criteria_evidence_missing")):  # one nobody can read
            with self.subTest(changes=changes):
                shared.write_text(json.dumps({**receipt, **changes}), encoding="utf-8")
                self.assertEqual((verdict(), checked()), (reason, ""))
                if "node" not in changes:  # the same bytes once more, as two failures within a second write them
                    shared.write_bytes(shared.read_bytes())
                    self.assertEqual((verdict(), checked()), (reason, ""))
        # A pass of the older OMH that came while this version wrote its failure.
        own.write_text(json.dumps({**receipt, "status": "failed"}), encoding="utf-8")
        shared.write_text(json.dumps(receipt), encoding="utf-8")
        self.assertEqual((verdict(), checked()), ("criteria_evidence_failed", ""))

    def test_a_failed_recheck_is_no_pass_for_the_release_before_either(self) -> None:
        """Up to 7.0.0 OMH reads only the shared file, where its own earlier pass can stand. Mutation: write what is no pass
        only to the node's own file, or there first, where a broken off write leaves that pass."""
        (self.repo / "test_fixture.py").write_text(PASSING, encoding="utf-8")
        self._define_observed(run="old", prose=False)
        handoff(self.home, "old", "build")
        call(action="settle", run="old", node="build", outcome="accepted")
        self.assertTrue(self._run_evidence("python -m unittest test_fixture")["all_pass"])
        own, = (self.home.omh / "runtime" / kanban_dag_evidence.EVIDENCE_STORE_DIR).glob("*/old/*.json")
        receipt, shared = json.loads(own.read_text(encoding="utf-8")), own.with_name("suite.json")
        bound = {key: receipt[key] for key in ("run", "node", "attempt_token", "criterion", "check", "tree_digest", "source")}
        for status in ("failed", "skipped"):
            with self.subTest(status=status):
                shared.write_text(json.dumps(receipt), encoding="utf-8")
                with patch.object(kanban_dag_evidence, "_write_json_atomic", wraps=kanban_dag_evidence._write_json_atomic) as writes:
                    kanban_dag_evidence.record_observed_receipt(
                        self.home.omh, dispatch_digest=receipt["kanban_dispatch"], status=status, **bound)
                self.assertEqual([item.args[0] for item in writes.call_args_list], [shared, own])
                self.assertEqual(json.loads(shared.read_text(encoding="utf-8"))["status"], status)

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

    @property
    def _lifecycle_receipt_path(self) -> Path:
        return (self.home.omh / "runtime" / KANBAN_LIFECYCLE_STORE_DIR / lifecycle_board_ref("dev")
                / "receipts" / "t_12345678.json")

    def _lifecycle_receipt(self) -> dict:
        return json.loads(self._lifecycle_receipt_path.read_text(encoding="utf-8"))["receipt"]

    def _write_lifecycle_receipt(self, receipt: dict) -> None:
        """Store ``receipt`` in the envelope `kanban_lifecycle._persist_and_return_receipt` writes."""
        path = self._lifecycle_receipt_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "schema_version": kanban_lifecycle.RECEIPT_LEDGER_SCHEMA_VERSION,
                    "board": "dev",
                    "task_id": "t_12345678",
                    "recorded_at": "2026-12-24T00:00:00Z",
                    "receipt": receipt,
                }
            ),
            encoding="utf-8",
        )

    def _settle_reused(self) -> dict:
        return call(action="settle", run="reused", node="verify", outcome="accepted")

    def _assert_not_reused(self) -> None:
        refused = self._settle_reused()
        self.assertEqual((refused["status"], refused.get("reason")), ("refused", "criteria_evidence_missing"), refused)

    def _observed(self, **changes: str) -> tuple[str, list[str], dict[str, dict[str, str]]]:
        """The verdict alone, so one wrongly accepted receipt does not settle the node for the next case."""
        record = dag_run.read_run(dag_run.record_path(self.home.omh, PARENT, "reused"))
        assert record is not None
        return kanban_dag_evidence.verify_observed_criteria(
            record,
            next(item for item in record["nodes"] if item["id"] == "verify"),
            omh_home=self.home.omh,
            workspace=self.repo,
            **{"board": "dev", "task_id": "t_12345678", "kanban_run_id": "42", **changes},
        )

    def _define_reused_run(self) -> None:
        """A bound run whose verify handoff claims the check, with no runner receipt of its own."""
        self._define_observed(run="reused", check="python -m unittest test_fixture", prose=False)
        handoff(self.home, "reused", "build")
        self.assertEqual(call(action="settle", run="reused", node="build", outcome="accepted")["status"], "ok")
        tok = self._token("reused", "verify")
        handoff(self.home, "reused", "verify", text=f"CRITERION suite #{tok}: met - reused host receipt")

    def _prepare_lifecycle_reuse(self) -> None:
        contract = self._register_contract()
        self._define_reused_run()
        self._write_lifecycle_receipt(
            {
                "schema_version": RECEIPT_SCHEMA_VERSION,
                "task_id": "t_12345678",
                "run_id": 42,
                "commit_sha": self.head_sha,
                "snapshot_mode": "clean_worktree",
                "workdir_ref": lifecycle_workdir_ref(self.repo),
                "checks_digest": contract["checks_digest"],
                "verified_at": "2026-12-24T00:00:00Z",
                "dirty": False,
                "ok": True,
                "checks": [
                    {
                        "check_id": "suite-tests",
                        "command_digest": lifecycle_command_digest("python -m unittest test_fixture"),
                        "tier": "unit",
                        "status": "passed",
                        "exit_code": 0,
                        "artifact_refs": [],
                    }
                ],
                "lineage_parents": {},
            }
        )

    def _create_board(self, idempotency_key: str = "") -> None:
        """A stock board with the dispatched card."""
        db = self.home.hermes / "kanban" / "boards" / "dev" / "kanban.db"
        db.parent.mkdir(parents=True)
        conn = sqlite3.connect(db)
        try:
            conn.executescript(_STOCK_SCHEMA_SQL)
            conn.execute(
                "INSERT INTO tasks (id, title, status, assignee, workspace_kind, workspace_path, current_run_id, idempotency_key) "
                "VALUES ('t_12345678', 'Build', 'running', 'builder', 'worktree', ?, 42, ?)",
                (str(self.repo), idempotency_key),
            )
            conn.execute("INSERT INTO task_runs (id, task_id, profile, status) VALUES (42, 't_12345678', 'builder', 'running')")
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _contract_commands(*more: list[str]) -> list[dict]:
        """The declared check and ``more``. Its id differs from the command: only the command line can match the criterion."""
        return [
            {"check_id": "suite-tests", "tier": "unit", "argv": ["python", "-m", "unittest", "test_fixture"]},
            *({"check_id": f"more-{index}", "tier": "unit", "argv": argv} for index, argv in enumerate(more)),
        ]

    def _register_contract(self, *more: list[str]) -> dict:
        return kanban_lifecycle.register_task_contract(
            omh_home=self.home.omh,
            hermes_home=self.home.hermes,
            board="dev",
            task_id="t_12345678",
            verify_commands=self._contract_commands(*more),
        )

    def _register_lifecycle_task(self, *more: list[str]) -> None:
        self._create_board()
        self._register_contract(*more)

    def _mint_lifecycle_receipt(self, **options: object) -> dict:
        return kanban_lifecycle.verify_kanban_task(
            omh_home=self.home.omh, hermes_home=self.home.hermes, board="dev", task_id="t_12345678", **options
        )

    def _commit_passing_fixture(self) -> None:
        self.head_sha = _commit_file(
            self.repo,
            "test_fixture.py",
            "import unittest\n\nclass T(unittest.TestCase):\n    def test_pass(self):\n        self.assertEqual(1, 1)\n",
            "make the fixture pass",
        )

    def test_receipt_minted_by_verify_kanban_task_satisfies_the_observed_criterion(self) -> None:
        """Writer to reader with no hand-written receipt in between."""
        self._commit_passing_fixture()
        self._register_lifecycle_task()
        self._define_reused_run()
        self._assert_not_reused()

        minted = self._mint_lifecycle_receipt()
        self.assertEqual((minted["ok"], minted["dirty"], minted["commit_sha"]), (True, False, self.head_sha), minted)
        settled = self._settle_reused()
        self.assertEqual(settled["status"], "ok", settled.get("reason"))
        self.assertEqual(
            minted["checks"][0]["command_digest"], lifecycle_command_digest("python -m unittest test_fixture"))
        self.assertIsNone(self._complete())

        reason, failing, summary = self._observed()
        self.assertEqual((reason, failing), ("", []))
        self.assertEqual(summary["suite"]["source"], "kanban_lifecycle")
        # The receipt speaks for one commit: the next one, just as clean, needs its own.
        _commit_file(self.repo, "notes.txt", "later\n", "later work")
        self.assertEqual(self._observed(), ("criteria_evidence_missing", ["suite"], {}))

    def test_lifecycle_reuse_forwards_explicit_hermes_home_when_env_differs(self) -> None:
        self._commit_passing_fixture()
        self._register_lifecycle_task()
        self._define_reused_run()
        minted = self._mint_lifecycle_receipt()
        self.assertTrue(minted["ok"], minted)
        settled = self._settle_reused()
        self.assertEqual(settled["status"], "ok", settled.get("reason"))

        record = dag_run.read_run(dag_run.record_path(self.home.omh, PARENT, "reused"))
        assert record is not None
        verify_node = next(item for item in record["nodes"] if item["id"] == "verify")
        other_home = self.home.hermes.parent / "other-hermes"
        other_home.mkdir(exist_ok=True)
        with patch.dict(os.environ, {"HERMES_HOME": str(other_home)}):
            reason, failing, summary = kanban_dag_evidence.verify_observed_criteria(
                record,
                verify_node,
                omh_home=self.home.omh,
                workspace=self.repo,
                board="dev",
                task_id="t_12345678",
                kanban_run_id="42",
                hermes_home=self.home.hermes,
            )
            self.assertEqual((reason, failing), ("", []))
            self.assertEqual(summary["suite"]["source"], "kanban_lifecycle")
            self.assertIsNone(self._complete())

    def test_refused_receipts_minted_by_verify_kanban_task_are_not_reused(self) -> None:
        self._register_lifecycle_task()
        self._define_reused_run()
        failed = self._mint_lifecycle_receipt()
        self.assertEqual((failed["ok"], failed["dirty"], failed["refusal_reason"]), (False, False, "checks_failed"))
        self._assert_not_reused()

        self._commit_passing_fixture()
        stray = self.repo / "stray.txt"
        stray.touch()
        dirty = self._mint_lifecycle_receipt()
        self.assertEqual((dirty["ok"], dirty["dirty"], dirty["commit_sha"]), (False, True, self.head_sha))
        stray.unlink()  # clean again at the recorded commit: the receipt itself must refuse
        self._assert_not_reused()

        self.assertTrue(self._mint_lifecycle_receipt()["ok"])
        self.assertEqual(self._settle_reused()["status"], "ok")

    def test_an_unsafe_check_records_its_command_digest_too(self) -> None:
        self._register_lifecycle_task()
        with patch.object(kanban_lifecycle, "validate_verification_argv", side_effect=[None, "refused"]):
            receipt = self._mint_lifecycle_receipt()
        self.assertFalse(receipt["ok"])
        self.assertEqual(
            (receipt["checks"][0]["failure_excerpt"], receipt["checks"][0]["command_digest"]),
            ("refused", lifecycle_command_digest("python -m unittest test_fixture")),
        )

    def test_hand_written_receipt_has_the_fields_of_a_minted_one(self) -> None:
        """The tests below edit a hand-written receipt; it must not drift from what the writer stores."""
        self._commit_passing_fixture()
        self._register_lifecycle_task()
        self._mint_lifecycle_receipt()
        minted_envelope = json.loads(self._lifecycle_receipt_path.read_text(encoding="utf-8"))
        self._prepare_lifecycle_reuse()
        written_envelope = json.loads(self._lifecycle_receipt_path.read_text(encoding="utf-8"))
        minted, written = minted_envelope["receipt"], written_envelope["receipt"]
        self.assertEqual(set(written_envelope), set(minted_envelope))
        self.assertEqual(set(written), set(minted))
        self.assertEqual(written["checks"], minted["checks"])

    def test_lifecycle_reuse_fails_closed_on_every_bound_field(self) -> None:
        self._prepare_lifecycle_reuse()
        original = self._lifecycle_receipt()
        check = original["checks"][0]
        command = "python -m unittest test_fixture"
        lint = {**check, "check_id": "lint", "command_digest": lifecycle_command_digest("ruff check")}

        def without(source: dict, *keys: str) -> dict:
            return {key: value for key, value in source.items() if key not in keys}

        cases = {
            "ok false": {**original, "ok": False},
            "ok truthy but no bool": {**original, "ok": 1},
            "ok missing": without(original, "ok"),
            "dirty true": {**original, "dirty": True},
            "dirty falsy but no bool": {**original, "dirty": 0},
            "dirty null": {**original, "dirty": None},
            "dirty missing": without(original, "dirty"),
            "other commit": {**original, "commit_sha": "0" * 40},
            "commit missing": without(original, "commit_sha"),
            "other run": {**original, "run_id": 41},
            "run id as text": {**original, "run_id": "42"},
            "folder snapshot": {**original, "snapshot_mode": "folder"},
            "detached snapshot": {**original, "snapshot_mode": "detached_commit"},
            "snapshot mode missing": without(original, "snapshot_mode"),
            "checks digest missing": without(original, "checks_digest"),
            "checks digest malformed": {**original, "checks_digest": "a" * 63},
            "verified_at missing": without(original, "verified_at"),
            "verified_at impossible": {**original, "verified_at": "2026-13-41T00:00:00Z"},
            "sha claimed by the worker": {**original, "sha_source": "worker"},
            "other workdir": {**original, "workdir_ref": lifecycle_workdir_ref(self.repo / "sub")},
            "workdir missing": without(original, "workdir_ref"),
            "another check failed": {
                **original, "checks": [check, {**lint, "status": "failed"}]},
            "another check exited 1": {
                **original, "checks": [check, {**lint, "exit_code": 1}]},
            "another check is no object": {**original, "checks": [check, "lint"]},
            "check id missing": {**original, "checks": [without(check, "check_id")]},
            "check tier unknown": {**original, "checks": [{**check, "tier": "smoke"}]},
            "artifact refs missing": {**original, "checks": [without(check, "artifact_refs")]},
            "snapshot mode is a list": {**original, "snapshot_mode": ["clean_worktree"]},
            "check tier is an object": {**original, "checks": [{**check, "tier": {"unit": True}}]},
            "command digest missing": {**original, "checks": [without(check, "command_digest")]},
            "command digest of another command": {**original, "checks": [lint]},
            "command digest in a list": {**original, "checks": [{**check, "command_digest": [check["command_digest"]]}]},
            "command in place of its digest": {**original, "checks": [{**check, "command_digest": command}]},
            "command in plain text": {**original, "checks": [{**without(check, "command_digest"), "command": command}]},
            "command only as check id": {
                **original, "checks": [{**without(check, "command_digest"), "check_id": command}]},
            "check failed": {**original, "checks": [{**check, "status": "failed"}]},
            "exit code missing": {**original, "checks": [without(check, "exit_code")]},
            "no checks": {**original, "checks": []},
            "fields no writer ever wrote": {
                **without(original, "commit_sha", "ok", "dirty"),
                "head_sha": self.head_sha, "overall_status": "verified"},
        }
        for name, receipt in cases.items():
            with self.subTest(name):
                self._write_lifecycle_receipt(receipt)
                self.assertEqual(self._observed(), ("criteria_evidence_missing", ["suite"], {}))
        self._write_lifecycle_receipt(original)
        self.assertEqual(self._settle_reused()["status"], "ok")

    def test_lifecycle_reuse_needs_the_dispatch_the_run_was_defined_under(self) -> None:
        """A later dispatch of the same card has a receipt of its own; it says nothing for the earlier run."""
        self._prepare_lifecycle_reuse()
        original = self._lifecycle_receipt()
        for name, env, receipt in (
            ("next run", {"HERMES_KANBAN_RUN_ID": "43"}, {**original, "run_id": 43}),
            ("other database", {"HERMES_KANBAN_DB": str(self.home.hermes / "other.db")}, original),
        ):
            with self.subTest(name), patch.dict(os.environ, env):
                self._write_lifecycle_receipt(receipt)
                self.assertEqual(self._observed(kanban_run_id=os.environ["HERMES_KANBAN_RUN_ID"])[0],
                                 "criteria_evidence_missing")
                self._assert_not_reused()
        self._write_lifecycle_receipt({**original, "run_id": 43})
        with self.subTest("run id that is not this dispatch's"):
            self.assertEqual(self._observed(kanban_run_id="43")[0], "criteria_evidence_missing")
        self._write_lifecycle_receipt(original)
        with self.subTest("a child that only inherited the environment"), \
                patch.object(self.context, "owned_kanban_task", lambda: ""):
            self._assert_not_reused()
        self.assertEqual(self._settle_reused()["status"], "ok")

    def test_receipt_from_another_folder_of_the_same_commit_is_not_reused(self) -> None:
        """`verify-task --workdir` runs the same command line on other tests there: these pass, the declared ones fail."""
        passing = "import unittest\n\nclass T(unittest.TestCase):\n    def test_pass(self):\n        pass\n"
        self.head_sha = _commit_file(self.repo, "sub/test_fixture.py", passing, "a passing test elsewhere")
        self._register_lifecycle_task()
        self._define_reused_run()
        elsewhere = self._mint_lifecycle_receipt(workdir_override=self.repo / "sub")
        self.assertEqual((elsewhere["ok"], elsewhere["dirty"], elsewhere["commit_sha"]), (True, False, self.head_sha))
        self._assert_not_reused()
        self.assertFalse(self._mint_lifecycle_receipt()["ok"])
        self._assert_not_reused()

    def test_receipt_names_its_folder_without_the_path(self) -> None:
        self._commit_passing_fixture()
        self._register_lifecycle_task()
        self._define_reused_run()
        with tempfile.TemporaryDirectory() as directory:
            link = Path(directory) / "link"
            try:
                link.symlink_to(self.repo, target_is_directory=True)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"directory symlinks unavailable: {exc}")
            minted = self._mint_lifecycle_receipt(workdir_override=link)
        self.assertEqual(minted["workdir_ref"], lifecycle_workdir_ref(self.repo))
        self.assertNotIn(str(self.repo), json.dumps(minted))
        self.assertEqual(self._settle_reused()["status"], "ok")

    def test_a_receipt_shows_no_word_of_a_registered_command(self) -> None:
        """`verify-task --json` prints the receipt, and an argument may be a token, a local path or very long."""
        self._commit_passing_fixture()
        self._register_lifecycle_task(
            ["git", "ls-files", "--", "api_key=hunter2hunter2"],
            ["git", "ls-files", "--", str(self.repo / "test_fixture.py")],
            ["git", "ls-files", "--", "x" * 5_000],
        )
        self._define_reused_run()
        minted = self._mint_lifecycle_receipt()
        self.assertTrue(minted["ok"], minted)
        shown = json.dumps(minted)
        for word in ("hunter2", json.dumps(str(self.repo))[1:-1], "x" * 100, "test_fixture"):
            with self.subTest(word=word):
                self.assertNotIn(word, shown)
        for check in minted["checks"]:
            self.assertRegex(check["command_digest"], r"\A[0-9a-f]{64}\Z")
        self.assertEqual(self._settle_reused()["status"], "ok")

    def test_receipt_of_a_superseded_contract_is_not_reused(self) -> None:
        self._commit_passing_fixture()
        self._register_lifecycle_task()
        self._define_reused_run()
        self.assertTrue(self._mint_lifecycle_receipt()["ok"])
        self.assertEqual(self._observed()[0], "")
        with self.subTest("a check was added"):
            self._register_contract(["git", "status"])
            self.assertEqual(self._observed(), ("criteria_evidence_missing", ["suite"], {}))
        with self.subTest("the contract asks for no check any more"):
            kanban_lifecycle.register_task_contract(
                omh_home=self.home.omh, hermes_home=self.home.hermes, board="dev", task_id="t_12345678", verify_required=False)
            self.assertEqual(self._observed(), ("criteria_evidence_missing", ["suite"], {}))
        binding_path = (
            self.home.omh / "runtime" / KANBAN_LIFECYCLE_STORE_DIR / lifecycle_board_ref("dev")
            / "bindings" / "t_12345678.json"
        )
        with self.subTest("the contract binding is unreadable"):
            binding_path.write_text("{broken json", encoding="utf-8")
            self.assertEqual(self._observed(), ("criteria_evidence_missing", ["suite"], {}))
        with self.subTest("the contract binding is missing"):
            binding_path.unlink()
            self.assertEqual(self._observed(), ("criteria_evidence_missing", ["suite"], {}))
        self._register_contract(["git", "status"])
        self.assertTrue(self._mint_lifecycle_receipt()["ok"])
        self.assertEqual(self._settle_reused()["status"], "ok")

    def test_receipt_is_held_to_a_contract_only_the_board_leads_to(self) -> None:
        """A compiled DAG's contract is found by the card's idempotency key; the task's own binding names none."""

        def compiled(*more: list[str]) -> None:
            kanban_lifecycle.register_compiled_dag_contracts(
                omh_home=self.home.omh, hermes_home=self.home.hermes, board="dev", dag_id="d",
                node_bindings={"n": {"idempotency_key": "omh-dag-n", "verify_commands": self._contract_commands(*more)}})

        self._commit_passing_fixture()
        self._create_board("omh-dag-n")
        compiled()
        self._define_reused_run()
        self.assertTrue(self._mint_lifecycle_receipt()["ok"])
        self.assertEqual(self._observed()[0], "")
        with self.subTest("the board cannot be read"), tempfile.TemporaryDirectory() as elsewhere, \
                patch.dict(os.environ, {"HERMES_KANBAN_HOME": elsewhere}):
            self.assertEqual(self._observed()[0], "criteria_evidence_missing")
        with self.subTest("compiled again with another check"):
            compiled(["git", "status"])
            self.assertEqual(self._observed()[0], "criteria_evidence_missing")
        compiled()
        self.assertEqual(self._settle_reused()["status"], "ok")

    def test_the_fields_for_reuse_never_cost_a_receipt_its_readers(self) -> None:
        """Every reader drops a file over the limit whole, so these fields go, the digests first, before the verdict does."""

        def persist(padding: int, digest: dict[str, str]) -> tuple[dict, int]:
            check = {"check_id": "x" * padding, **digest, "tier": "unit", "status": "passed", "exit_code": 0, "artifact_refs": []}
            receipt = kanban_lifecycle._persist_and_return_receipt(
                omh_home=self.home.omh, hermes_home=self.home.hermes, board="dev", task_id="t_12345678", run_id=42,
                commit_sha=self.head_sha, checks_digest="a" * 64, dirty=False, ok=True, checks=[check],
                lineage_parents={}, workdir_ref="e" * 64)
            stored = self._lifecycle_receipt_path.read_text(encoding="utf-8")
            return receipt, len(stored) + stored.count("\n")  # Windows stores a line end as two bytes

        digest = {"command_digest": "d" * 64}
        room = 262_144 - persist(0, digest)[1]
        digest_line = persist(0, digest)[1] - persist(0, {})[1]
        for over, kept in ((0, {"command_digest", "workdir_ref"}), (1, {"workdir_ref"}), (digest_line, {"workdir_ref"}),
                           (digest_line + 1, set())):
            with self.subTest(over=over):
                receipt, size = persist(room + over, digest)
                self.assertLessEqual(size, 262_144)
                self.assertEqual({"command_digest", "workdir_ref"} & {*receipt, *receipt["checks"][0]}, kept)
                self.assertEqual(load_lifecycle_receipt(self.home.omh, board="dev", task_id="t_12345678"), receipt)

    def test_lifecycle_reuse_requires_the_receipt_task_to_match(self) -> None:
        self._prepare_lifecycle_reuse()
        original = self._lifecycle_receipt()
        for task in ("t_87654321", None):
            self._write_lifecycle_receipt(dict(original, task_id=task))
            self._assert_not_reused()
        self._write_lifecycle_receipt(original)
        self.assertEqual(self._settle_reused()["status"], "ok")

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
        receipt = self._lifecycle_receipt()
        check = receipt["checks"][0]
        for checks in ([dict(check, exit_code=1)], [dict(check, exit_code=False)], 42):
            self._write_lifecycle_receipt(dict(receipt, checks=checks))
            self._assert_not_reused()
        self._write_lifecycle_receipt(receipt)
        self.assertEqual(self._settle_reused()["status"], "ok")

    def test_lifecycle_receipt_does_not_require_local_runner_admission(self) -> None:
        with patch.object(evidence_tool, "_allowlist", return_value=("git diff --check",)):
            self._prepare_lifecycle_reuse()
            result = call(action="settle", run="reused", node="verify", outcome="accepted")
            self.assertEqual(result["status"], "ok", result)
            self.assertIsNone(self._complete())

    def test_reuses_existing_lifecycle_receipt_on_clean_head_and_blocks_receipt_forgery(self) -> None:
        # Clean worktree matching an existing OMH kanban_verification_receipt/v1 satisfies the check without running handoff commands.
        self._prepare_lifecycle_reuse()
        self.assertEqual(call(action="settle", run="reused", node="verify", outcome="accepted")["status"], "ok")
        self.assertIsNone(self._complete())

        # Model write_file into runtime/kanban_dag_evidence/ is blocked by evidence_store_guard.
        dispatch = worker_binding()
        forged_target = receipt_path(self.home.omh, dispatch, "reused", "verify", "suite")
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
