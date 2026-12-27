"""End-to-end tests for pure-OMH unified Kanban lifecycle on stock Hermes.

Proves that without any Hermes core patch:
1. ``omh coding compile-dag --register`` emits stock-Hermes-compatible
   ``kanban_create`` / ``kanban_link`` actions (no custom verify parameters)
   and persists per-node verification contracts in the OMH runtime ledger.
2. ``post_tool_call`` binds created task IDs and linked parents to registered
   contracts without touching Hermes' SQLite database.
3. ``pre_tool_call`` fails closed on ``kanban_complete`` / ``kanban_request_review``
   when a contracted task has no receipt, a dirty worktree, a stale commit,
   a stale run_id, or missing parent commit ancestry.
4. ``omh coding verify-task`` runs contract checks in the task worktree via the
   allowlisted evidence runner, verifies clean worktree and parent ancestry,
   mints a tamper-resistant ``kanban_verification_receipt/v1`` in OMH's guarded
   runtime ledger, and refuses dirty or failing worktrees.
5. Once verified, ``pre_tool_call`` permits completion/review and all OMH
   read-only surfaces (board reader, lane reader, readback transform, TUI
   KanbanClient, and ``omh hermes kanban``) project ``verified`` with the
   exact commit SHA without creating SQLite sidecars.
6. Manual/out-of-band review approval binds verification to the reviewed
   implementer run (FCG-3), and post-verify edits or tampered receipts fail
   closed immediately.
7. ``evidence_store_guard`` blocks model file writes into the lifecycle ledger.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _local_package import load_local_package
from _platform_support import requires_posix, requires_posix_permissions, requires_secure_dir_io

load_local_package()

from omh.cli import main as omh_cli_main  # noqa: E402
from omh.maintenance.kanban_board import kanban_board_payload  # noqa: E402
from omh.plugin_bundle.omh.hooks import llm_hooks, nudge_budget, session_attendance  # noqa: E402
from omh.plugin_bundle.omh.hooks.tool_hooks import post_tool_call, pre_tool_call  # noqa: E402
from omh.plugin_bundle.omh.kanban_board_reader import read_kanban_board, read_kanban_lanes  # noqa: E402
from omh.plugin_bundle.omh import kanban_lifecycle  # noqa: E402
from omh.plugin_bundle.omh.kanban_lifecycle import (  # noqa: E402
    KANBAN_LIFECYCLE_STORE_DIR,
    register_compiled_dag_contracts,
    register_task_contract,
    validate_verification_argv,
    verify_kanban_task,
    worker_lineage_context_line,
)
from omh.plugin_bundle.omh.kanban_readback import transform_kanban_readback  # noqa: E402
from omh.plugin_bundle.omh.kanban_receipt_store import lifecycle_board_ref  # noqa: E402
from omh.tui.kanban_actions import KanbanClient  # noqa: E402
from omh.workflows.agent_board import compile_dag_plan  # noqa: E402

_STOCK_KANBAN_CREATE_KEYS = frozenset(
    {
        "title",
        "body",
        "assignee",
        "parents",
        "tenant",
        "priority",
        "workspace_kind",
        "workspace_path",
        "project",
        "triage",
        "idempotency_key",
        "max_runtime_seconds",
        "skills",
        "model",
        "provider",
        "goal_mode",
        "goal_max_turns",
        "completion_contract",
        "initial_status",
        "board",
    }
)

_STOCK_SCHEMA_SQL = """
CREATE TABLE tasks (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'ready',
    assignee TEXT NOT NULL DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 0,
    workspace_kind TEXT NOT NULL DEFAULT 'scratch',
    workspace_path TEXT,
    branch_name TEXT,
    idempotency_key TEXT,
    completion_contract TEXT DEFAULT 'local-only',
    block_kind TEXT,
    claim_lock TEXT,
    worker_pid INTEGER,
    current_run_id INTEGER,
    model_override TEXT,
    provider_override TEXT,
    session_id TEXT,
    last_failure_error TEXT,
    result TEXT,
    created_at REAL NOT NULL DEFAULT 1000.0,
    started_at REAL,
    completed_at REAL,
    updated_at REAL NOT NULL DEFAULT 1000.0,
    last_heartbeat_at REAL,
    skills TEXT NOT NULL DEFAULT '[]',
    reasoning_effort TEXT
);
CREATE TABLE task_links (
    parent_id TEXT NOT NULL,
    child_id TEXT NOT NULL,
    PRIMARY KEY (parent_id, child_id)
);
CREATE TABLE task_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    profile TEXT NOT NULL DEFAULT 'builder',
    status TEXT NOT NULL DEFAULT 'running',
    outcome TEXT,
    summary TEXT,
    error TEXT,
    metadata TEXT,
    started_at REAL NOT NULL DEFAULT 1000.0,
    ended_at REAL
);
CREATE TABLE task_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    run_id INTEGER,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL DEFAULT 1000.0
);
CREATE TABLE task_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT 'operator',
    body TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL DEFAULT 1000.0
);
"""


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "test_app.py").write_text(
        "import unittest\n"
        "import app\n\n"
        "class AppTest(unittest.TestCase):\n"
        "    def test_value(self):\n"
        "        self.assertGreaterEqual(app.VALUE, 1)\n",
        encoding="utf-8",
    )
    _git(repo, "add", "app.py", "test_app.py")
    _git(repo, "commit", "-m", "initial")
    return _git(repo, "rev-parse", "HEAD")


def _commit_file(repo: Path, rel: str, content: str, message: str) -> str:
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _git(repo, "add", rel)
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


class PureOmhUnifiedKanbanLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.omh_home = self.root / "omh"
        self.hermes_home = self.root / "hermes"
        self.omh_home.mkdir(parents=True)
        self.hermes_home.mkdir(parents=True)
        self.db_path = self.hermes_home / "kanban.db"
        self._init_db()
        self.repo = self.root / "repo"
        self.base_sha = _init_repo(self.repo)
        session_attendance.reset_session_attendance()
        nudge_budget.reset_nudge_budget()
        self._env = mock.patch.dict(
            os.environ,
            {
                "OMH_HOME": str(self.omh_home),
                "HERMES_HOME": str(self.hermes_home),
                "HERMES_KANBAN_HOME": "",
                "HERMES_KANBAN_BOARD": "",
                "HERMES_KANBAN_TASK": "",
                "TERMINAL_CWD": str(self.repo),
            },
        )
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        session_attendance.reset_session_attendance()
        nudge_budget.reset_nudge_budget()

    @requires_posix
    def test_a_warning_git_prints_is_neither_a_change_nor_a_commit(self) -> None:
        shim = self.root / "bin" / "git"
        shim.parent.mkdir()
        shim.write_text(f'#!/bin/sh\necho "warning: a setting git does not know" >&2\nexec "{shutil.which("git")}" "$@"\n', encoding="utf-8")
        shim.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{shim.parent}{os.pathsep}{os.environ['PATH']}"}):
            self.assertIn("warning:", kanban_lifecycle._evidence_tool.run_verification_command(
                ["git", "status"], workdir=self.repo, timeout=10)["output"])  # the shim is what runs
            self.assertEqual(kanban_lifecycle._git_is_clean(self.repo), (True, ""))
            self.assertEqual(kanban_lifecycle._git_head_sha(self.repo), self.base_sha)
            (self.repo / "scratch.txt").write_text("untracked\n", encoding="utf-8")
            self.assertEqual(kanban_lifecycle._git_is_clean(self.repo), (False, "dirty_worktree"))

    def _init_db(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            conn.executescript(_STOCK_SCHEMA_SQL)
            conn.commit()
        finally:
            conn.close()

    def _exec(self, sql: str, params: tuple = ()) -> int:
        conn = sqlite3.connect(self.db_path)
        try:
            cur = conn.execute(sql, params)
            conn.commit()
            return int(cur.lastrowid or 0)
        finally:
            conn.close()

    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        import io
        from contextlib import redirect_stderr, redirect_stdout

        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = omh_cli_main(["--omh-home", str(self.omh_home), "--hermes-home", str(self.hermes_home), *argv])
        return code, out.getvalue(), err.getvalue()

    def _pre(self, tool_name: str, args: dict) -> dict | None:
        return pre_tool_call(
            tool_name=tool_name,
            args=args,
            session_id="20261210_120000_pureomh",
            task_id="20261210_120000_pureomh",
            turn_id="turn-1",
            omh_home=str(self.omh_home),
            hermes_home=str(self.hermes_home),
        )

    def _post(self, tool_name: str, args: dict, result: str, *, status: str = "ok") -> None:
        post_tool_call(
            tool_name=tool_name,
            args=args,
            result=result,
            status=status,
            session_id="20261210_120000_pureomh",
            task_id="20261210_120000_pureomh",
            turn_id="turn-1",
            omh_home=str(self.omh_home),
            hermes_home=str(self.hermes_home),
        )

    def test_full_pure_omh_lifecycle_compile_gate_verify_lineage_and_readonly_projection(self) -> None:
        dag_spec = {
            "dag_id": "pure-omh-e2e",
            "nodes": [
                {
                    "node_id": "builder",
                    "title": "Build feature",
                    "body": "Done means unit tests pass.",
                    "lane_role": "builder",
                    "verify_required": True,
                    "verify_commands": [
                        {
                            "check_id": "unit",
                            "tier": "unit",
                            "argv": ["python3", "-B", "-m", "unittest", "test_app.py"],
                            "timeout_s": 30,
                        }
                    ],
                },
                {
                    "node_id": "verifier",
                    "title": "Verify feature",
                    "body": "Done means verifier passes on builder ancestry.",
                    "lane_role": "verifier",
                    "depends_on": ["builder"],
                    "verify_required": True,
                    "verify_commands": [
                        {
                            "check_id": "verify-unit",
                            "tier": "integration",
                            "argv": ["python3", "-B", "-m", "unittest", "test_app.py"],
                            "timeout_s": 30,
                        }
                    ],
                },
            ],
        }
        spec_path = self.root / "dag.json"
        spec_path.write_text(json.dumps(dag_spec), encoding="utf-8")

        # 1. Compile and register contracts via CLI; emitted create args stay strictly stock-Hermes-compatible.
        code, stdout, stderr = self._run_cli(
            ["coding", "compile-dag", "--spec", str(spec_path), "--board", "default", "--profile", "builder", "--register", "--json"]
        )
        self.assertEqual(code, 0, stderr)
        plan = json.loads(stdout)
        self.assertEqual(plan["contracts_registered"], 2)
        create_actions = [a for a in plan["actions"] if a["tool_name"] == "kanban_create"]
        self.assertEqual(len(create_actions), 2)
        for action in create_actions:
            unknown = set(action["arguments"]) - _STOCK_KANBAN_CREATE_KEYS
            self.assertEqual(unknown, set(), f"non-stock kanban_create args leaked: {unknown}")

        # 2. Simulate stock Hermes creating the two tasks + post_tool_call binding.
        builder_tid = "t_1111aaaa"
        verifier_tid = "t_2222bbbb"
        builder_args = create_actions[0]["arguments"]
        verifier_args = create_actions[1]["arguments"]

        builder_wt = self.root / "wt-builder"
        _git(self.repo, "worktree", "add", "-b", f"wt/{builder_tid}", str(builder_wt), "HEAD")
        self._exec(
            "INSERT INTO tasks (id, title, body, status, assignee, workspace_kind, workspace_path, branch_name, idempotency_key, current_run_id) "
            "VALUES (?, ?, ?, 'running', 'builder', 'worktree', ?, ?, ?, 1)",
            (builder_tid, builder_args["title"], builder_args["body"], str(builder_wt), f"wt/{builder_tid}", builder_args["idempotency_key"]),
        )
        builder_run_id = self._exec(
            "INSERT INTO task_runs (id, task_id, profile, status, started_at) VALUES (1, ?, 'builder', 'running', 1000.0)",
            (builder_tid,),
        )
        self._post("kanban_create", builder_args, json.dumps({"ok": True, "task_id": builder_tid}))

        # 3. Builder tries to complete without a receipt -> pre_tool_call blocks fail-closed.
        builder_sha = _commit_file(builder_wt, "app.py", "VALUE = 2\n", "builder feature commit")
        blocked = self._pre("kanban_complete", {"task_id": builder_tid, "board": "default", "summary": "done"})
        self.assertIsNotNone(blocked)
        assert blocked is not None
        self.assertEqual(blocked["action"], "block")
        self.assertIn("missing_receipt", blocked["message"])

        # 4. Dirty worktree fails verification and keeps gate closed.
        (builder_wt / "scratch.txt").write_text("untracked\n", encoding="utf-8")
        v_code, v_out, v_err = self._run_cli(["coding", "verify-task", "--board", "default", "--task-id", builder_tid, "--json"])
        self.assertEqual(v_code, 1, v_err)
        dirty_payload = json.loads(v_out)
        self.assertFalse(dirty_payload["ok"])
        self.assertTrue(dirty_payload["dirty"])
        blocked_dirty = self._pre("kanban_complete", {"task_id": builder_tid, "board": "default", "summary": "done"})
        self.assertIsNotNone(blocked_dirty)
        assert blocked_dirty is not None
        self.assertIn("dirty_worktree", blocked_dirty["message"])
        (builder_wt / "scratch.txt").unlink()

        # 5. Clean worktree verification succeeds and unlocks kanban_complete.
        v_code, v_out, v_err = self._run_cli(["coding", "verify-task", "--board", "default", "--task-id", builder_tid, "--json"])
        self.assertEqual(v_code, 0, f"stderr={v_err!r} stdout={v_out!r}")
        ok_payload = json.loads(v_out)
        self.assertTrue(ok_payload["ok"])
        self.assertEqual(ok_payload["commit_sha"], builder_sha)
        self.assertEqual(ok_payload["run_id"], builder_run_id)
        self.assertFalse(ok_payload["dirty"])

        allowed = self._pre("kanban_complete", {"task_id": builder_tid, "board": "default", "summary": "done"})
        self.assertIsNone(allowed)

        # Commit after verify -> stale_receipt_commit blocks again.
        builder_sha2 = _commit_file(builder_wt, "app.py", "VALUE = 3\n", "post-verify tweak")
        blocked_stale = self._pre("kanban_complete", {"task_id": builder_tid, "board": "default", "summary": "done"})
        self.assertIsNotNone(blocked_stale)
        assert blocked_stale is not None
        self.assertIn("stale_receipt_commit", blocked_stale["message"])

        # Re-verify latest commit -> allowed, mark builder done in stock DB, observe completion.
        v_code, _, v_err = self._run_cli(["coding", "verify-task", "--board", "default", "--task-id", builder_tid, "--json"])
        self.assertEqual(v_code, 0, v_err)
        self.assertIsNone(self._pre("kanban_complete", {"task_id": builder_tid, "board": "default", "summary": "done"}))
        self._exec("UPDATE tasks SET status = 'done', current_run_id = NULL, completed_at = 1100.0 WHERE id = ?", (builder_tid,))
        self._exec(
            "UPDATE task_runs SET status = 'completed', outcome = 'completed', ended_at = 1100.0 WHERE id = ?",
            (builder_run_id,),
        )
        self._post(
            "kanban_complete",
            {"task_id": builder_tid, "board": "default", "summary": "done"},
            json.dumps({"ok": True, "task_id": builder_tid}),
        )

        # 6. Verifier task starts on stock Hermes (branched from main HEAD, WITHOUT builder_sha yet).
        verifier_wt = self.root / "wt-verifier"
        _git(self.repo, "worktree", "add", "-b", f"wt/{verifier_tid}", str(verifier_wt), "HEAD")
        self._exec(
            "INSERT INTO tasks (id, title, body, status, assignee, workspace_kind, workspace_path, branch_name, idempotency_key, current_run_id) "
            "VALUES (?, ?, ?, 'running', 'verifier', 'worktree', ?, ?, ?, 2)",
            (verifier_tid, verifier_args["title"], verifier_args["body"], str(verifier_wt), f"wt/{verifier_tid}", verifier_args["idempotency_key"]),
        )
        self._exec("INSERT INTO task_links (parent_id, child_id) VALUES (?, ?)", (builder_tid, verifier_tid))
        verifier_run_id = self._exec(
            "INSERT INTO task_runs (id, task_id, profile, status, started_at) VALUES (2, ?, 'verifier', 'running', 1200.0)",
            (verifier_tid,),
        )
        self._post("kanban_create", verifier_args, json.dumps({"ok": True, "task_id": verifier_tid}))
        self._post(
            "kanban_link",
            {"parent_id": builder_tid, "child_id": verifier_tid, "board": "default"},
            json.dumps({"ok": True}),
        )

        # Dispatched worker receives parent commit lineage reminder via llm_hooks.
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": verifier_tid, "HERMES_KANBAN_BOARD": "default"}):
            lineage_line = worker_lineage_context_line(omh_home=self.omh_home, hermes_home=self.hermes_home)
        self.assertIn(builder_tid, lineage_line)
        self.assertIn(builder_sha2[:12], lineage_line)

        # Verifier without builder_sha2 in HEAD ancestry fails both verify-task and completion gate.
        v_code, v_out, _ = self._run_cli(["coding", "verify-task", "--board", "default", "--task-id", verifier_tid, "--json"])
        self.assertEqual(v_code, 1)
        self.assertIn("parent_lineage_missing", json.loads(v_out)["refusal_reason"])
        blocked_lineage = self._pre("kanban_request_review", {"task_id": verifier_tid, "board": "default", "summary": "ready"})
        self.assertIsNotNone(blocked_lineage)
        assert blocked_lineage is not None
        self.assertIn("parent_lineage_missing", blocked_lineage["message"])

        # Worker integrates builder's verified commit into verifier worktree -> verify passes.
        _git(verifier_wt, "merge", "--no-ff", builder_sha2, "-m", "integrate builder commit")
        verifier_sha = _commit_file(verifier_wt, "verify_note.txt", "checked\n", "verifier check")
        v_code, v_out, v_err = self._run_cli(["coding", "verify-task", "--board", "default", "--task-id", verifier_tid, "--json"])
        self.assertEqual(v_code, 0, v_err)
        ver_payload = json.loads(v_out)
        self.assertTrue(ver_payload["ok"])
        self.assertEqual(ver_payload["commit_sha"], verifier_sha)
        self.assertEqual(ver_payload["lineage_parents"], {builder_tid: builder_sha2})

        # Request review allowed; simulate review -> manual approval synthesized run (FCG-3).
        self.assertIsNone(self._pre("kanban_request_review", {"task_id": verifier_tid, "board": "default", "summary": "ready"}))
        self._exec("UPDATE tasks SET status = 'review', current_run_id = NULL WHERE id = ?", (verifier_tid,))
        self._exec(
            "UPDATE task_runs SET status = 'completed', outcome = 'review_requested', ended_at = 1300.0 WHERE id = ?",
            (verifier_run_id,),
        )
        self._exec(
            "INSERT INTO task_events (task_id, run_id, kind, payload, created_at) VALUES (?, ?, 'review_requested', ?, 1300.0)",
            (verifier_tid, verifier_run_id, json.dumps({"summary": "ready", "implementer": "verifier"})),
        )
        # Manual approval creates synthesized approval run id=3 with source_status=review.
        self._exec("UPDATE tasks SET status = 'done', current_run_id = NULL, completed_at = 1400.0 WHERE id = ?", (verifier_tid,))
        self._exec(
            "INSERT INTO task_runs (id, task_id, profile, status, outcome, metadata, started_at, ended_at) "
            "VALUES (3, ?, 'operator', 'completed', 'completed', ?, 1400.0, 1400.0)",
            (verifier_tid, json.dumps({"source_status": "review", "approval": "manual"})),
        )

        # 7. Every OMH read-only surface projects verified with exact SHAs and creates no SQLite sidecars.
        board_snap = read_kanban_board(self.hermes_home, board="default", omh_home=self.omh_home)
        self.assertEqual(board_snap["read_status"], "read")
        by_id = {t["id"]: t for t in board_snap["tasks"]}
        self.assertEqual(by_id[builder_tid]["verification_status"], "verified")
        self.assertEqual(by_id[builder_tid]["verified_commit_sha"], builder_sha2)
        self.assertEqual(by_id[verifier_tid]["verification_status"], "verified")
        self.assertEqual(by_id[verifier_tid]["verified_commit_sha"], verifier_sha)

        lanes = read_kanban_lanes(self.hermes_home, board="default", now=1405.0, omh_home=self.omh_home)
        lanes_by_id = {r["full_task_id"]: r for r in lanes["rows"]}
        self.assertEqual(lanes_by_id[builder_tid]["verification_status"], "verified")
        self.assertEqual(lanes_by_id[verifier_tid]["verification_status"], "verified")

        cli_board = kanban_board_payload(self.hermes_home, board="default", now=1405.0, omh_home=self.omh_home)
        cli_by_id = {t["id"]: t for t in cli_board["tasks"]}
        self.assertEqual(cli_by_id[builder_tid]["evidence"], "verified")
        self.assertEqual(cli_by_id[verifier_tid]["evidence"], "verified")

        client = KanbanClient({"HERMES_HOME": str(self.hermes_home), "OMH_HOME": str(self.omh_home)})
        tui_tickets = client.list("default")
        tui_by_id = {t.ref.id: t for t in tui_tickets}
        self.assertEqual(tui_by_id[builder_tid].verification_status, "verified")
        self.assertEqual(tui_by_id[builder_tid].verified_commit_sha, builder_sha2)
        self.assertEqual(tui_by_id[verifier_tid].verification_status, "verified")
        self.assertEqual(tui_by_id[verifier_tid].verified_commit_sha, verifier_sha)

        show_payload = json.dumps(
            {
                "task": {"id": verifier_tid, "status": "done"},
                "runs": [
                    {"id": verifier_run_id, "status": "completed", "outcome": "review_requested"},
                    {
                        "id": 3,
                        "status": "completed",
                        "outcome": "completed",
                        "metadata": json.dumps({"source_status": "review", "approval": "manual"}),
                    },
                ],
                "events": [{"kind": "review_requested", "run_id": verifier_run_id, "payload": {}}],
            }
        )
        readback = transform_kanban_readback("kanban_show", show_payload, omh_home=self.omh_home, board="default")
        self.assertIsNotNone(readback)
        assert readback is not None
        self.assertIn("verified", readback.splitlines()[0])

        for suffix in ("-wal", "-shm", "-journal"):
            self.assertFalse(Path(f"{self.db_path}{suffix}").exists(), f"unexpected sqlite sidecar {suffix}")

    def test_uncontracted_tasks_pass_through_and_evidence_guard_protects_lifecycle_ledger(self) -> None:
        # Uncontracted task is unaffected by the completion gate.
        tid = "t_3333cccc"
        self._exec(
            "INSERT INTO tasks (id, title, status, assignee, current_run_id) VALUES (?, 'Ad-hoc task', 'running', 'builder', 1)",
            (tid,),
        )
        self._exec("INSERT INTO task_runs (id, task_id, profile, status) VALUES (1, ?, 'builder', 'running')", (tid,))
        self.assertIsNone(self._pre("kanban_complete", {"task_id": tid, "board": "default", "summary": "done"}))

        # Model trying to write directly into OMH's kanban_lifecycle ledger is blocked by evidence_store_guard.
        bref = lifecycle_board_ref("default")
        forged_receipt = self.omh_home / "runtime" / KANBAN_LIFECYCLE_STORE_DIR / bref / "receipts" / f"{tid}.json"
        blocked = self._pre("write_file", {"path": str(forged_receipt), "content": '{"ok": true}\n'})
        self.assertIsNotNone(blocked)
        assert blocked is not None
        self.assertEqual(blocked["action"], "block")
        self.assertIn("Do not retry", blocked["message"])

    def test_failed_check_and_tampered_receipt_fail_closed(self) -> None:
        tid = "t_4444dddd"
        wt = self.root / "wt-fail"
        _git(self.repo, "worktree", "add", "-b", f"wt/{tid}", str(wt), "HEAD")
        _commit_file(wt, "app.py", "VALUE = 0\n", "break test")
        self._exec(
            "INSERT INTO tasks (id, title, status, assignee, workspace_kind, workspace_path, current_run_id) "
            "VALUES (?, 'Broken task', 'running', 'builder', 'worktree', ?, 1)",
            (tid, str(wt)),
        )
        self._exec("INSERT INTO task_runs (id, task_id, profile, status) VALUES (1, ?, 'builder', 'running')", (tid,))
        register_task_contract(
            omh_home=self.omh_home,
            board="default",
            task_id=tid,
            verify_required=True,
            verify_commands=[
                {"check_id": "unit", "tier": "unit", "argv": ["python3", "-B", "-m", "unittest", "test_app.py"]}
            ],
            hermes_home=self.hermes_home,
        )

        # Failing unit test persists a failed receipt and keeps completion blocked.
        result = verify_kanban_task(omh_home=self.omh_home, hermes_home=self.hermes_home, board="default", task_id=tid)
        self.assertFalse(result["ok"])
        self.assertEqual(result["refusal_reason"], "checks_failed")
        blocked = self._pre("kanban_complete", {"task_id": tid, "board": "default", "summary": "done"})
        self.assertIsNotNone(blocked)
        assert blocked is not None
        self.assertIn("checks_failed", blocked["message"])

        # Board reader surfaces failed status.
        snap = read_kanban_board(self.hermes_home, board="default", omh_home=self.omh_home)
        task_row = next(t for t in snap["tasks"] if t["id"] == tid)
        self.assertEqual(task_row["verification_status"], "failed")

        # Tampering the receipt file to claim ok=True while check exit_code=1 still fails closed.
        bref = lifecycle_board_ref("default")
        receipt_path = self.omh_home / "runtime" / KANBAN_LIFECYCLE_STORE_DIR / bref / "receipts" / f"{tid}.json"
        envelope = json.loads(receipt_path.read_text(encoding="utf-8"))
        envelope["receipt"]["ok"] = True
        receipt_path.write_text(json.dumps(envelope), encoding="utf-8")

        blocked_tamper = self._pre("kanban_complete", {"task_id": tid, "board": "default", "summary": "done"})
        self.assertIsNotNone(blocked_tamper)
        assert blocked_tamper is not None
        self.assertIn("checks_failed", blocked_tamper["message"])

        snap_tamper = read_kanban_board(self.hermes_home, board="default", omh_home=self.omh_home)
        task_row_tamper = next(t for t in snap_tamper["tasks"] if t["id"] == tid)
        self.assertNotEqual(task_row_tamper["verification_status"], "verified")

    def test_verify_command_safety_rejects_shell_and_mutating_git(self) -> None:
        with self.assertRaisesRegex(ValueError, "forbidden_program:bash"):
            register_task_contract(
                omh_home=self.omh_home,
                board="default",
                task_id="t_5555eeee",
                verify_commands=[{"check_id": "bad", "tier": "unit", "argv": ["bash", "-c", "true"]}],
            )
        with self.assertRaisesRegex(ValueError, "forbidden_git_verb:push"):
            register_task_contract(
                omh_home=self.omh_home,
                board="default",
                task_id="t_5555eeee",
                verify_commands=[{"check_id": "bad", "tier": "unit", "argv": ["git", "push", "origin", "main"]}],
            )
        with self.assertRaisesRegex(ValueError, "inline_code_not_allowed:python3"):
            register_task_contract(
                omh_home=self.omh_home,
                board="default",
                task_id="t_5555eeee",
                verify_commands=[{"check_id": "bad", "tier": "unit", "argv": ["python3", "-c", "pass"]}],
            )

    def test_compile_dag_plan_keeps_stock_hermes_schema_clean(self) -> None:
        plan = compile_dag_plan(
            {
                "dag_id": "stock-schema-check",
                "nodes": [
                    {
                        "node_id": "n1",
                        "title": "Build",
                        "lane_role": "builder",
                        "verify_required": True,
                        "verify_commands": [{"check_id": "u", "tier": "unit", "argv": ["python3", "-m", "unittest"]}],
                    }
                ],
            },
            board="default",
            profile="builder",
        )
        create_args = plan["actions"][0]["arguments"]
        self.assertNotIn("verify_required", create_args)
        self.assertNotIn("verify_commands", create_args)
        self.assertTrue(plan["node_bindings"]["n1"]["verify_required"])
        self.assertEqual(len(plan["node_bindings"]["n1"]["verify_commands"]), 1)

    def test_llm_hooks_zero_context_for_non_worker_sessions(self) -> None:
        # Outside a dispatched Kanban worker session, worker_lineage_context_line adds 0 chars.
        self.assertEqual(worker_lineage_context_line(omh_home=self.omh_home, hermes_home=self.hermes_home), "")
        _ = llm_hooks  # ensure module imports cleanly with kanban_lifecycle wired

    def _compiled_task_without_create_hook(
        self, tid: str, *, break_tests: bool = False, checks: list[dict] | None = None,
    ) -> Path:
        """A compiled, registered node whose `kanban_create` this session never observed."""
        plan = compile_dag_plan(
            {
                "dag_id": f"oob-{tid}",
                "nodes": [
                    {
                        "node_id": "n",
                        "title": "Build",
                        "lane_role": "builder",
                        "verify_commands": checks or [
                            {"check_id": "u", "tier": "unit", "argv": ["python3", "-B", "-m", "unittest", "test_app.py"]}
                        ],
                    }
                ],
            },
            board="default",
            profile="builder",
        )
        register_compiled_dag_contracts(
            omh_home=self.omh_home,
            board="default",
            dag_id=f"oob-{tid}",
            node_bindings=plan["node_bindings"],
            hermes_home=self.hermes_home,
        )
        wt = self.root / f"wt-{tid}"
        _git(self.repo, "worktree", "add", "-b", f"wt/{tid}", str(wt), "HEAD")
        if break_tests:
            _commit_file(wt, "app.py", "VALUE = 0\n", "break test")
        self._exec(
            "INSERT INTO tasks (id, title, status, assignee, workspace_kind, workspace_path, idempotency_key, current_run_id) "
            "VALUES (?, 'Build', 'running', 'builder', 'worktree', ?, ?, 1)",
            (tid, str(wt), plan["node_bindings"]["n"]["idempotency_key"]),
        )
        self._exec("INSERT INTO task_runs (id, task_id, profile, status) VALUES (1, ?, 'builder', 'running')", (tid,))
        return wt

    def test_reject_ambiguous_deliverables_before_registration(self) -> None:
        for path in (None, [], "", " ", ".", "../out", "a/../out", "a/./out", "/out", "C:\\out", "a//out", ".git/config", "out\0"):
            check = {"check_id": "build", "tier": "integration", "argv": ["git", "status"], "deliverable": path}
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    register_task_contract(omh_home=self.omh_home, board="default", task_id="t_7777aaaa", verify_commands=[check])
                with self.assertRaises(ValueError):
                    compile_dag_plan(
                        {"dag_id": "d", "nodes": [{"node_id": "n", "title": "Build", "verify_commands": [check]}]},
                        board="default", profile="builder",
                    )

    def test_compiled_node_without_deliverables_keeps_explicit_workdir(self) -> None:
        tid = "t_7777aaaa"
        self._compiled_task_without_create_hook(tid, break_tests=True)
        task = dict(omh_home=self.omh_home, hermes_home=self.hermes_home, board="default", task_id=tid)
        self.assertFalse(verify_kanban_task(**task)["ok"])
        receipt = verify_kanban_task(**task, workdir_override=self.repo)
        self.assertTrue(receipt["ok"])
        self.assertEqual(receipt["commit_sha"], self.base_sha)

    @requires_secure_dir_io
    def test_compiled_deliverable_binds_binary_bytes_and_fresh_claims(self) -> None:
        tid = "t_7777aaaa"
        path = "dist/result.bin"
        check = {"check_id": "build", "tier": "integration", "argv": ["git", "ls-files", "--error-unmatch", path]}
        commands = [{**check, "deliverable": path}, {**check, "check_id": "legacy"}]
        wt = self._compiled_task_without_create_hook(tid, checks=commands)
        task = dict(omh_home=self.omh_home, hermes_home=self.hermes_home, board="default", task_id=tid)
        self.assertFalse(verify_kanban_task(**task)["ok"])
        data = b"private binary payload\x00\xff" * 48_000
        (wt / "dist").mkdir()
        (wt / path).write_bytes(data)
        _git(wt, "add", path)
        _git(wt, "commit", "-m", "deliver")
        code, out, err = self._run_cli(["coding", "verify-task", "--board", "default", "--task-id", tid, "--json"])
        self.assertEqual(code, 0, err)
        self.assertNotIn("private binary payload", out)
        self.assertNotIn(str(wt), out)
        receipt = json.loads(out)
        ref = {"path": path, "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        self.assertEqual(receipt["checks"][0]["artifact_refs"], [ref])
        self.assertEqual(receipt["checks"][1]["artifact_refs"], [])
        self.assertEqual(receipt["commit_sha"], _git(wt, "rev-parse", "HEAD"))
        self.assertEqual(receipt["run_id"], 1)
        self.assertEqual(receipt, kanban_lifecycle.load_task_receipt(**task))
        self.assertEqual(receipt["checks_digest"], kanban_lifecycle.compute_checks_digest(commands))
        self.assertNotEqual(receipt["checks_digest"], kanban_lifecycle.compute_checks_digest([check, commands[1]]))
        self.assertIsNone(self._pre("kanban_request_review", {"task_id": tid, "summary": "ready"}))
        self._exec("INSERT INTO task_runs (id, task_id, profile, status) VALUES (2, ?, 'builder', 'running')", (tid,))
        self._exec("UPDATE tasks SET current_run_id = 2 WHERE id = ?", (tid,))
        self.assertEqual(kanban_lifecycle.evaluate_completion_gate(**task, tool_name="kanban_complete")[1], "stale_receipt_run")
        newer = verify_kanban_task(**task)
        self.assertTrue(newer["ok"])
        self.assertEqual(newer["run_id"], 2)
        self.assertEqual(newer["checks"], receipt["checks"])
        self.assertIsNone(self._pre("kanban_complete", {"task_id": tid, "summary": "done"}))

    @requires_secure_dir_io
    def test_completion_rechecks_declared_bytes_and_rejects_forged_refs(self) -> None:
        tid = "t_7777bbbb"
        check = {"check_id": "c", "tier": "unit", "argv": ["git", "status"], "deliverable": "app.py"}
        wt = self._compiled_task_without_create_hook(tid, checks=[check])
        task = dict(omh_home=self.omh_home, hermes_home=self.hermes_home, board="default", task_id=tid)
        receipt = verify_kanban_task(**task)
        original = receipt["checks"][0]["artifact_refs"][0]
        for refs in ([], ["app.py"], [original, original], [{**original, "path": "other"}],
                     [{**original, "size_bytes": True}], [{**original, "sha256": "a" * 64}]):
            forged = {**receipt, "checks": [{**receipt["checks"][0], "artifact_refs": refs}]}
            with self.subTest(refs=refs), mock.patch.object(kanban_lifecycle, "load_task_receipt", return_value=forged):
                self.assertFalse(kanban_lifecycle.evaluate_completion_gate(**task, tool_name="kanban_complete")[0])
        with self.assertRaisesRegex(ValueError, "deliverable_workspace_mismatch"):
            verify_kanban_task(**task, workdir_override=self.repo)
        _git(wt, "update-index", "--assume-unchanged", "app.py")
        (wt / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
        self.assertEqual(_git(wt, "status", "--porcelain"), "")
        for tool in ("kanban_complete", "kanban_request_review"):
            self.assertEqual(kanban_lifecycle.evaluate_completion_gate(**task, tool_name=tool)[1], "deliverable_changed")
        self.assertFalse(verify_kanban_task(**task)["ok"])

    @requires_secure_dir_io
    def test_missing_untracked_linked_and_special_outputs_fail_even_when_command_passes(self) -> None:
        tid = "t_7777cccc"
        wt = self._compiled_task_without_create_hook(tid)
        _commit_file(wt, ".gitignore", "ignored/\n", "ignore temporary files")
        ignored = wt / "ignored"
        ignored.mkdir()
        (ignored / "private").write_text("private content", encoding="utf-8")
        (ignored / "link").symlink_to(self.repo / "app.py")
        (ignored / "dir").symlink_to(self.repo, target_is_directory=True)
        os.mkfifo(ignored / "pipe")
        os.link(wt / "app.py", ignored / "hardlink")
        task = dict(omh_home=self.omh_home, hermes_home=self.hermes_home, board="default", task_id=tid)
        for path in ("missing", "ignored", "ignored/private", "ignored/link", "ignored/dir/app.py", "ignored/pipe", "app.py"):
            with self.subTest(path=path):
                register_task_contract(**task, verify_commands=[
                    {"check_id": "x", "tier": "integration", "argv": ["git", "status"], "deliverable": path},
                ])
                receipt = verify_kanban_task(**task)
                self.assertFalse(receipt["ok"])
                self.assertFalse(receipt["dirty"])
                self.assertEqual(receipt["checks"][0]["status"], "failed")
                self.assertEqual(receipt["checks"][0]["artifact_refs"], [])
                self.assertNotIn("private content", json.dumps(receipt))

    @requires_secure_dir_io
    def test_deliverable_replaced_during_later_check_and_failed_command_output_are_refused(self) -> None:
        tid = "t_7777dddd"
        commands = [
            {"check_id": "build", "tier": "unit", "argv": ["git", "status"], "deliverable": "app.py"},
            {"check_id": "later", "tier": "unit", "argv": ["git", "ls-files"]},
        ]
        wt = self._compiled_task_without_create_hook(tid, checks=commands)
        task = dict(omh_home=self.omh_home, hermes_home=self.hermes_home, board="default", task_id=tid)
        runner = kanban_lifecycle._evidence_tool.run_verification_command

        def swap(argv, *, workdir, timeout):
            if argv == commands[1]["argv"]:
                replacement = wt / "replacement"
                replacement.write_bytes((wt / "app.py").read_bytes())
                replacement.replace(wt / "app.py")
            return runner(argv, workdir=workdir, timeout=timeout)

        with mock.patch.object(kanban_lifecycle._evidence_tool, "run_verification_command", side_effect=swap):
            receipt = verify_kanban_task(**task)
        self.assertFalse(receipt["ok"])
        self.assertFalse(receipt["dirty"])
        self.assertEqual(receipt["checks"][0]["artifact_refs"], [])
        # A failing command can print the entire file. Keep those bytes out of the receipt.
        register_task_contract(**task, verify_commands=[
            {**commands[0], "argv": ["git", "diff", "--exit-code", "--no-index", "test_app.py", "app.py"]},
        ])
        rejected = verify_kanban_task(**task)
        self.assertFalse(rejected["ok"])
        self.assertNotIn("VALUE = 1", json.dumps(rejected))

    def test_failed_verify_run_does_not_open_gate_for_out_of_band_task(self) -> None:
        tid = "t_6666aaaa"
        self._compiled_task_without_create_hook(tid, break_tests=True)
        self.assertIsNotNone(self._pre("kanban_complete", {"task_id": tid, "summary": "done"}))
        receipt = verify_kanban_task(omh_home=self.omh_home, hermes_home=self.hermes_home, board="default", task_id=tid)
        self.assertFalse(receipt["ok"])
        # verify-task wrote a bare binding (run heads only); it must not hide the contract.
        blocked = self._pre("kanban_complete", {"task_id": tid, "summary": "done"})
        self.assertIsNotNone(blocked)
        assert blocked is not None
        self.assertIn("checks_failed", blocked["message"])

    def test_completion_observer_binding_does_not_open_gate(self) -> None:
        tid = "t_6666bbbb"
        self._compiled_task_without_create_hook(tid)
        # An operator-side review request succeeded; the observer stamps the head into a bare binding.
        self._post("kanban_request_review", {"task_id": tid, "summary": "s"}, json.dumps({"ok": True}))
        blocked = self._pre("kanban_complete", {"task_id": tid, "summary": "done"})
        self.assertIsNotNone(blocked)
        assert blocked is not None
        self.assertIn("missing_receipt", blocked["message"])

    def test_a_look_that_ran_no_check_leaves_the_passed_receipt(self) -> None:
        tid = "t_6666dddd"
        wt = self._compiled_task_without_create_hook(tid)
        task = dict(omh_home=self.omh_home, hermes_home=self.hermes_home, board="default", task_id=tid)
        passed = verify_kanban_task(**task)
        self.assertTrue(passed["ok"])
        self._exec("UPDATE tasks SET status = 'done', current_run_id = NULL WHERE id = ?", (tid,))
        self._exec("UPDATE task_runs SET status = 'completed', outcome = 'completed' WHERE task_id = ?", (tid,))
        stray = wt / "stray.txt"
        stray.touch()
        dirty = verify_kanban_task(**task)
        self.assertEqual((dirty["ok"], dirty["dirty"], dirty["refusal_reason"]), (False, True, "dirty_worktree"))
        self.assertEqual(kanban_lifecycle.load_task_receipt(**task), passed)
        stray.unlink()
        with mock.patch.object(kanban_lifecycle, "_check_parent_lineage", return_value=(False, "parent_lineage_missing:t_1:abc", {})):
            self.assertEqual(verify_kanban_task(**task)["refusal_reason"], "parent_lineage_missing:t_1:abc")
        self.assertEqual(kanban_lifecycle.load_task_receipt(**task), passed)
        (row,) = read_kanban_board(self.hermes_home, board="default", omh_home=self.omh_home)["tasks"]
        self.assertEqual(row["verification_status"], "verified")

    def test_a_folder_that_changes_while_the_gate_looks_does_not_close_on_the_old_pass(self) -> None:
        """Mutation: the gate reads the stored receipt after its own look was refused."""
        tid = "t_6666eeee"
        wt = self._compiled_task_without_create_hook(tid)
        task = dict(omh_home=self.omh_home, hermes_home=self.hermes_home, board="default", task_id=tid)
        self.assertTrue(verify_kanban_task(**task)["ok"])
        contract = {**kanban_lifecycle.load_task_contract(**task), "reads": True}
        verify = kanban_lifecycle.verify_kanban_task

        def meanwhile(**look: object) -> dict:
            (wt / "stray.txt").touch()
            own = verify(**look)
            (wt / "stray.txt").unlink()
            self.assertTrue(verify(**task)["ok"])  # another look that passes does not undo this refusal
            return own

        with mock.patch.object(kanban_lifecycle, "load_task_contract", return_value=contract):
            self.assertTrue(kanban_lifecycle.evaluate_completion_gate(**task, tool_name="kanban_complete")[0])
            with mock.patch.object(kanban_lifecycle, "verify_kanban_task", meanwhile):
                self.assertFalse(kanban_lifecycle.evaluate_completion_gate(**task, tool_name="kanban_complete")[0])

    def test_a_later_look_that_says_no_while_the_gate_looks_keeps_the_card_open(self) -> None:
        """Mutation: the gate judges its own pass and not what is stored when it decides."""
        tid = "t_6666ffff"
        wt = self._compiled_task_without_create_hook(tid)
        task = dict(omh_home=self.omh_home, hermes_home=self.hermes_home, board="default", task_id=tid)
        contract = {**kanban_lifecycle.load_task_contract(**task), "reads": True}
        verify = kanban_lifecycle.verify_kanban_task

        def a_check_fails() -> None:
            with mock.patch.object(kanban_lifecycle, "run_check", return_value={"outcome": "completed", "exit_code": 1, "output": ""}):
                self.assertFalse(verify(**task)["ok"])

        def the_folder_is_dirty() -> None:
            (wt / "stray.txt").touch()
            self.assertFalse(verify(**task)["ok"])

        for later in (a_check_fails, the_folder_is_dirty):
            def look(**kwargs: object) -> dict:
                own = verify(**kwargs)
                self.assertTrue(own["ok"])
                later()
                return own

            with self.subTest(later=later.__name__), mock.patch.object(kanban_lifecycle, "load_task_contract", return_value=contract), \
                    mock.patch.object(kanban_lifecycle, "verify_kanban_task", look):
                self.assertFalse(kanban_lifecycle.evaluate_completion_gate(**task, tool_name="kanban_complete")[0])

    def test_the_gate_drops_only_the_refusals_it_saw(self) -> None:
        """Mutation: drop every refusal that is there at the end, or keep one file for all: one that came meanwhile is lost."""
        self.enterContext(mock.patch.object(kanban_lifecycle, "_utc_now", return_value="2026-12-28T00:00:00Z"))
        tid = "t_7777aaaa"
        wt = self._compiled_task_without_create_hook(tid)
        task = dict(omh_home=self.omh_home, hermes_home=self.hermes_home, board="default", task_id=tid)
        self.assertTrue(verify_kanban_task(**task)["ok"])
        receipt = kanban_lifecycle._receipt_path(self.omh_home, "default", tid, self.hermes_home)
        valid = kanban_lifecycle._receipt_is_structurally_valid

        def refused_look() -> None:
            (wt / "stray.txt").touch()
            self.assertFalse(verify_kanban_task(**task)["ok"])
            (wt / "stray.txt").unlink()

        def refused_meanwhile(*args: object, **kwargs: object) -> bool:
            refused_look()
            return valid(*args, **kwargs)

        for before in range(3):
            with self.subTest(before=before):
                for _ in range(before):
                    refused_look()
                with mock.patch.object(kanban_lifecycle, "_receipt_is_structurally_valid", refused_meanwhile):
                    self.assertTrue(kanban_lifecycle.evaluate_completion_gate(**task, tool_name="kanban_complete")[0])
                self.assertEqual(len(kanban_lifecycle._refusals(receipt)), 1)
                self.assertTrue(kanban_lifecycle.evaluate_completion_gate(**task, tool_name="kanban_complete")[0])
                self.assertEqual(kanban_lifecycle._refusals(receipt), [])

    def test_a_look_that_passes_keeps_a_refusal_that_came_meanwhile(self) -> None:
        """Mutation: list the refusals once the pass is written: the later refusal is gone and the card closes."""
        tid = "t_7777bbbb"
        wt = self._compiled_task_without_create_hook(tid)
        task = dict(omh_home=self.omh_home, hermes_home=self.hermes_home, board="default", task_id=tid)
        path = kanban_lifecycle._receipt_path(self.omh_home, "default", tid, self.hermes_home)
        write = kanban_lifecycle._atomic_write_json

        def refused_right_after(target: Path, value: object) -> None:
            write(target, value)
            if target == path and not (wt / "stray.txt").exists():
                (wt / "stray.txt").touch()
                self.assertFalse(verify_kanban_task(**task)["ok"])

        with mock.patch.object(kanban_lifecycle, "_atomic_write_json", refused_right_after):
            self.assertTrue(verify_kanban_task(**task)["ok"])
        self.assertEqual(len(kanban_lifecycle._refusals(path)), 1)
        (wt / "stray.txt").unlink()
        self.assertTrue(verify_kanban_task(**task)["ok"])
        self.assertEqual(kanban_lifecycle._refusals(path), [])

    def test_a_check_that_failed_drops_no_refusal(self) -> None:
        """Mutation: every look that ran its checks drops them: an older pass that is written last closes the card."""
        tid = "t_7777cccc"
        wt = self._compiled_task_without_create_hook(tid)
        task = dict(omh_home=self.omh_home, hermes_home=self.hermes_home, board="default", task_id=tid)
        path = kanban_lifecycle._receipt_path(self.omh_home, "default", tid, self.hermes_home)
        write, waiting = kanban_lifecycle._atomic_write_json, [True]

        def two_looks_say_no_first(target: Path, value: object) -> None:
            if target == path and waiting:
                waiting.clear()
                (wt / "stray.txt").touch()
                self.assertFalse(verify_kanban_task(**task)["ok"])
                (wt / "stray.txt").unlink()
                with mock.patch.object(kanban_lifecycle, "run_check", return_value={"outcome": "completed", "exit_code": 1, "output": ""}):
                    self.assertFalse(verify_kanban_task(**task)["ok"])
            write(target, value)

        with mock.patch.object(kanban_lifecycle, "_atomic_write_json", two_looks_say_no_first):
            self.assertTrue(verify_kanban_task(**task)["ok"])
        self.assertEqual(len(kanban_lifecycle._refusals(path)), 1)

    @requires_posix_permissions
    def test_a_receipts_folder_that_cannot_be_listed_closes_no_card(self) -> None:
        """Mutation: take a failed listing for an empty one."""
        tid = "t_7777dddd"
        wt = self._compiled_task_without_create_hook(tid)
        task = dict(omh_home=self.omh_home, hermes_home=self.hermes_home, board="default", task_id=tid)
        contract = {**kanban_lifecycle.load_task_contract(**task), "card": True, "reads": True}
        folder = kanban_lifecycle._receipt_path(self.omh_home, "default", tid, self.hermes_home).parent
        passed = verify_kanban_task(**task)
        self.assertTrue(passed["ok"])
        (wt / "stray.txt").touch()
        self.assertFalse(verify_kanban_task(**task)["ok"])
        (wt / "stray.txt").unlink()
        self.addCleanup(folder.chmod, 0o700)
        folder.chmod(0o111)
        with mock.patch.object(kanban_lifecycle, "load_task_contract", return_value=contract), \
                mock.patch.object(kanban_lifecycle, "verify_kanban_task", side_effect=TimeoutError), \
                mock.patch.object(kanban_lifecycle, "_note_check"), \
                mock.patch.object(kanban_lifecycle, "_block_card", return_value=True):
            self.assertFalse(kanban_lifecycle.evaluate_completion_gate(**task, tool_name="kanban_complete")[0])
            wt.rename(wt.with_name("gone"))
            self.assertIn("reopened", kanban_lifecycle.reopen_unverified_card(**task, run_id=passed["run_id"]))

    def test_a_refusal_that_cannot_be_read_keeps_the_card_open(self) -> None:
        """Mutation: skip a listed refusal that does not read: the card closes on the pass before it."""
        tid = "t_7777eeee"
        wt = self._compiled_task_without_create_hook(tid)
        task = dict(omh_home=self.omh_home, hermes_home=self.hermes_home, board="default", task_id=tid)
        registered = kanban_lifecycle.load_task_contract(**task)
        receipt = kanban_lifecycle._receipt_path(self.omh_home, "default", tid, self.hermes_home)
        verify = kanban_lifecycle.verify_kanban_task

        def broken_refusal() -> None:
            (wt / "stray.txt").touch()
            self.assertFalse(verify(**task)["ok"])
            (wt / "stray.txt").unlink()
            for refusal in kanban_lifecycle._refusals(receipt):
                refusal.write_text("{", encoding="utf-8")

        def passes_first(**look: object) -> dict:
            own = verify(**look)
            broken_refusal()
            return own

        for look, reads in ((TimeoutError, True), (passes_first, True), (verify, False)):
            with self.subTest(look=look.__name__, reads=reads), \
                    mock.patch.object(kanban_lifecycle, "load_task_contract", return_value={**registered, "reads": reads}), \
                    mock.patch.object(kanban_lifecycle, "verify_kanban_task", side_effect=look):
                self.assertTrue(verify(**task)["ok"])
                broken_refusal()
                allowed, code, _ = kanban_lifecycle.evaluate_completion_gate(**task, tool_name="kanban_complete")
                self.assertEqual((allowed, code), (False, "receipts_unreadable"))
                self.assertTrue(verify(**task)["ok"])  # a new check that passes settles it
                self.assertEqual(kanban_lifecycle._refusals(receipt), [])

    def test_a_contract_that_cannot_be_read_keeps_the_card_open(self) -> None:
        """Mutation: take a broken contract or binding for none: a task without a contract closes freely."""
        tid = "t_7777ffff"
        self._compiled_task_without_create_hook(tid)
        task = dict(omh_home=self.omh_home, hermes_home=self.hermes_home, board="default", task_id=tid)
        self.assertTrue(verify_kanban_task(**task)["ok"])
        self.assertIsNone(self._pre("kanban_complete", {"task_id": tid, "summary": "done"}))
        (contract,) = kanban_lifecycle._receipt_path(self.omh_home, "default", tid, self.hermes_home).parents[1].glob("contracts/*.json")
        for path in (contract, kanban_lifecycle._binding_path(self.omh_home, "default", tid, self.hermes_home)):
            with self.subTest(broken=path.parent.name):
                stored = path.read_bytes()
                path.write_text("{", encoding="utf-8")
                blocked = self._pre("kanban_complete", {"task_id": tid, "summary": "done"})
                self.assertIn("contract_unreadable", (blocked or {}).get("message", ""))
                with self.assertRaisesRegex(ValueError, "contract_unreadable"):
                    verify_kanban_task(**task)
                self.assertEqual(path.read_text(encoding="utf-8"), "{")
                path.write_bytes(stored)
        self.assertIsNone(self._pre("kanban_complete", {"task_id": tid, "summary": "done"}))

    def test_a_refused_look_is_still_known_when_the_scratch_folder_is_gone(self) -> None:
        tid = "t_77770000"
        wt = self._compiled_task_without_create_hook(tid)
        gone = wt.with_name(f"{wt.name}-gone")
        task = dict(omh_home=self.omh_home, hermes_home=self.hermes_home, board="default", task_id=tid)
        contract = {**kanban_lifecycle.load_task_contract(**task), "card": True}
        for settled_by, reopened in (("nothing", True), ("a new check", False), ("the close gate", False)):
            with self.subTest(settled_by=settled_by), \
                    mock.patch.object(kanban_lifecycle, "load_task_contract", return_value=contract), \
                    mock.patch.object(kanban_lifecycle, "_note_check") as note, \
                    mock.patch.object(kanban_lifecycle, "_block_card", return_value=True) as block:
                passed = verify_kanban_task(**task)
                self.assertTrue(passed["ok"])
                (wt / "stray.txt").touch()
                self.assertEqual(verify_kanban_task(**task)["refusal_reason"], "dirty_worktree")
                self.assertEqual(kanban_lifecycle.load_task_receipt(**task), passed)
                (wt / "stray.txt").unlink()
                if settled_by == "a new check":
                    self.assertTrue(verify_kanban_task(**task)["ok"])
                if settled_by == "the close gate":
                    self.assertTrue(kanban_lifecycle.evaluate_completion_gate(**task, tool_name="kanban_complete")[0])
                wt.rename(gone)
                self.assertEqual(bool(kanban_lifecycle.reopen_unverified_card(**task, run_id=passed["run_id"])), reopened)
                self.assertEqual((block.call_count, note.call_count), (1, 0) if reopened else (0, 1))
                gone.rename(wt)

    def test_verify_task_honours_declared_timeout(self) -> None:
        tid = "t_6666cccc"
        wt = self.root / "wt-timeout"
        _git(self.repo, "worktree", "add", "-b", f"wt/{tid}", str(wt), "HEAD")
        self._exec(
            "INSERT INTO tasks (id, title, status, assignee, workspace_kind, workspace_path, current_run_id) "
            "VALUES (?, 'Slow', 'running', 'builder', 'worktree', ?, 1)",
            (tid, str(wt)),
        )
        self._exec("INSERT INTO task_runs (id, task_id, profile, status) VALUES (1, ?, 'builder', 'running')", (tid,))
        register_task_contract(
            omh_home=self.omh_home,
            board="default",
            task_id=tid,
            verify_commands=[
                {"check_id": "u", "tier": "unit", "timeout_s": 900, "argv": ["python3", "-B", "-m", "unittest", "test_app.py"]}
            ],
            hermes_home=self.hermes_home,
        )
        seen: list[int] = []
        real = kanban_lifecycle._evidence_tool.run_verification_command

        def spy(argv, *, workdir, timeout):
            if argv[0] != "git":
                seen.append(timeout)
            return real(argv, workdir=workdir, timeout=timeout)

        with mock.patch.object(kanban_lifecycle._evidence_tool, "run_verification_command", side_effect=spy):
            receipt = verify_kanban_task(omh_home=self.omh_home, hermes_home=self.hermes_home, board="default", task_id=tid)
        self.assertTrue(receipt["ok"])
        self.assertEqual(seen, [900])

    def test_verify_argv_rejects_git_global_options_and_exec_wrappers(self) -> None:
        for argv in (
            ["git", "-c", "user.name=x", "push", "origin"],
            ["git", "-C", "/tmp", "commit", "-m", "x"],
            ["git", "--git-dir=/x", "log"],
            ["env", "sh", "-c", "echo"],
            ["xargs", "rm"],
            ["python3.12", "-c", "print(1)"],
        ):
            self.assertIsNotNone(validate_verification_argv(argv), argv)
        for argv in (["git", "diff", "--stat"], ["python3", "-m", "unittest"], ["git", "log", "-1"]):
            self.assertIsNone(validate_verification_argv(argv), argv)

    def test_compile_refuses_verify_required_without_commands(self) -> None:
        with self.assertRaisesRegex(ValueError, "verify_required_needs_verify_commands"):
            compile_dag_plan(
                {"dag_id": "d", "nodes": [{"node_id": "n", "title": "x", "lane_role": "builder", "verify_required": True}]},
                board="default",
                profile="builder",
            )


if __name__ == "__main__":
    unittest.main()
