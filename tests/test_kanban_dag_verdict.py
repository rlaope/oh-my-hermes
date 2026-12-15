"""Tests for read-only Kanban-dispatch DAG verdict lookup (#3636)."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from _module_patch import patch_modules
from test_dag_tool import node

from omh import cli as omh_cli
from omh.plugin_bundle.omh import dag_run
from omh.plugin_bundle.omh.kanban_dag_verdict import (
    KANBAN_DAG_VERDICT_SCHEMA,
    lookup_kanban_dag_verdict,
)
from omh.plugin_bundle.omh.tools import dag_tool, evidence_tool


def _make_board_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(
            """
            CREATE TABLE tasks (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                assignee TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'done'
            );
            CREATE TABLE task_runs (
                id INTEGER PRIMARY KEY,
                task_id TEXT NOT NULL,
                status TEXT DEFAULT 'done',
                outcome TEXT DEFAULT 'completed',
                metadata TEXT DEFAULT '{}',
                started_at REAL DEFAULT 100.0,
                ended_at REAL DEFAULT 200.0
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


def _insert_task(db: Path, *, task_id: str, assignee: str = "worker", status: str = "done") -> None:
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(
            "INSERT OR REPLACE INTO tasks (id, title, assignee, status) VALUES (?, ?, ?, ?)",
            (task_id, "Prerequisite task", assignee, status),
        )
        conn.commit()
    finally:
        conn.close()


def _insert_run(
    db: Path,
    *,
    run_id: int,
    task_id: str,
    worker_session_id: str = "",
    started_at: float = 100.0,
) -> None:
    meta = json.dumps({"worker_session_id": worker_session_id}) if worker_session_id else "{}"
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(
            "INSERT OR REPLACE INTO task_runs (id, task_id, metadata, started_at) VALUES (?, ?, ?, ?)",
            (run_id, task_id, meta, started_at),
        )
        conn.commit()
    finally:
        conn.close()


class _DualProfileFixture:
    def __init__(self, tmp: Path) -> None:
        self.root = tmp / "hermes-root"
        self.coord_hermes = self.root / "profiles" / "coord"
        self.worker_hermes = self.root / "profiles" / "worker"
        self.coord_omh = tmp / "omh-coord"
        self.worker_omh = tmp / "omh-worker"
        for directory in (self.coord_hermes, self.worker_hermes, self.coord_omh, self.worker_omh):
            directory.mkdir(parents=True, exist_ok=True)
        (self.worker_hermes / "config.yaml").write_text(
            f"plugins:\n  entries:\n    omh:\n      settings:\n        omh_home: {self.worker_omh}\n",
            encoding="utf-8",
        )
        (self.coord_hermes / "config.yaml").write_text(
            f"plugins:\n  entries:\n    omh:\n      settings:\n        omh_home: {self.coord_omh}\n",
            encoding="utf-8",
        )
        self.board = "dev"
        self.db = self.root / "kanban" / "boards" / self.board / "kanban.db"
        _make_board_db(self.db)
        self.omh = self.worker_omh
        self.hermes = self.worker_hermes


class KanbanDagVerdictTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = self.enterContext(tempfile.TemporaryDirectory())
        self.fx = _DualProfileFixture(Path(self.tmp_dir))
        self.worker_session = "sess-worker-001"
        self.task_id = "t_12345678"
        self.kanban_run = 42
        _insert_task(self.fx.db, task_id=self.task_id, assignee="worker", status="done")
        _insert_run(
            self.fx.db,
            run_id=self.kanban_run,
            task_id=self.task_id,
            worker_session_id=self.worker_session,
            started_at=100.0,
        )
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "OMH_HOME": str(self.fx.worker_omh),
                    "HERMES_HOME": str(self.fx.worker_hermes),
                    "OMH_KANBAN_DAG_GUARD": "on",
                    "HERMES_KANBAN_BOARD": self.fx.board,
                    "HERMES_KANBAN_DB": str(self.fx.db),
                    "HERMES_KANBAN_TASK": self.task_id,
                    "HERMES_KANBAN_RUN_ID": str(self.kanban_run),
                },
            )
        )
        self.context = SimpleNamespace(owned_kanban_task=lambda: os.environ.get("HERMES_KANBAN_TASK", ""))
        self.enterContext(patch_modules({"agent.delegation_context": self.context}))

    def _call_dag(self, *, session: str | None = None, **args) -> dict:
        return json.loads(dag_tool.omh_dag_handler(args, session_id=session or self.worker_session))

    def _accept(self, run: str, node_id: str, text: str = "SECRET_HANDOFF_BODY") -> dict:
        path = dag_run.handoff_path(self.fx.worker_omh, self.worker_session, run, node_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        res = self._call_dag(action="settle", run=run, node=node_id, outcome="accepted")
        self.assertEqual(res["status"], "ok", res)
        return res

    def _lookup(self, **overrides) -> dict:
        params = {
            "hermes_home": self.fx.coord_hermes,
            "omh_home": self.fx.coord_omh,
            "board": self.fx.board,
            "task_id": self.task_id,
            "kanban_run_id": self.kanban_run,
        }
        params.update(overrides)
        return lookup_kanban_dag_verdict(**params)

    def test_separate_profiles_repaired_first_run_and_later_second_run_with_no_leaks(self) -> None:
        def _secret_prompt(tag: str) -> str:
            return f"TASK: {tag}\nDELIVERABLE: ok\nSCOPE: api.py\nVERIFY: run tests\nSTOP WHEN: green"

        # First bound run: build fails, repair supersedes it, final verify passes.
        first = self._call_dag(
            action="define",
            run="first",
            nodes=[
                node("build", scope=("api.py",), prompt=_secret_prompt("SECRET_PROMPT_ALPHA")),
                dict(node("verify", depends_on=("build",), role="verify", prompt=_secret_prompt("SECRET_VERIFY_PROMPT")), local=False),
            ],
        )
        self.assertEqual(first["status"], "ok", first)
        failed = self._call_dag(action="settle", run="first", node="build", outcome="failed", reason="compile error")
        self.assertEqual(failed["status"], "ok", failed)
        repaired = self._call_dag(
            action="repair",
            run="first",
            node="build",
            nodes=[node("fix", scope=("api.py",), prompt=_secret_prompt("SECRET_REPAIR_PROMPT"))],
        )
        self.assertEqual(repaired["status"], "ok", repaired)
        self._accept("first", "fix", text="SECRET_FIX_HANDOFF")
        self._accept("first", "verify", text="SECRET_VERIFY_HANDOFF")

        # Second bound run in the same conversation, newer than `first`.
        second = self._call_dag(
            action="define",
            run="second",
            nodes=[node("docs", scope=("README.md",))],
        )
        self.assertEqual(second["status"], "ok", second)
        self._accept("second", "docs", text="SECRET_DOCS_HANDOFF")

        # Without --dag-run, two active runs for the same dispatch are rejected as ambiguous.
        ambiguous = self._lookup()
        self.assertEqual(ambiguous["status"], "rejected")
        self.assertEqual(ambiguous["error_code"], "ambiguous")
        self.assertEqual(ambiguous["reason_codes"], ["multiple_dag_runs"])
        self.assertEqual(ambiguous["match_count"], 2)
        self.assertEqual(ambiguous["runs"], ["first", "second"])

        # Coordinator checks the first completion by dispatch binding and run name.
        verdict = self._lookup(dag_run_id="first")
        self.assertEqual(verdict["schema_version"], KANBAN_DAG_VERDICT_SCHEMA)
        self.assertEqual(verdict["status"], "ok")
        self.assertEqual(verdict["run"], "first")
        self.assertEqual(verdict["state"], "done")
        self.assertEqual(verdict["verdict"], "verified")
        self.assertEqual(verdict["reason_codes"], [])
        self.assertEqual(verdict["binding"]["board"], "dev")
        self.assertEqual(verdict["binding"]["task_id"], self.task_id)
        self.assertEqual(verdict["binding"]["kanban_run_id"], self.kanban_run)
        self.assertRegex(verdict["binding"]["dispatch_digest"], r"^[0-9a-f]{64}$")
        self.assertEqual(verdict["claim_boundary"], dag_run.VERDICT_CLAIM_BOUNDARY)

        # Second run is `done` but `unverified` under goal_verdict (no verify node).
        second_verdict = self._lookup(dag_run_id="second")
        self.assertEqual(second_verdict["status"], "ok")
        self.assertEqual(second_verdict["run"], "second")
        self.assertEqual(second_verdict["state"], "done")
        self.assertEqual(second_verdict["verdict"], "unverified")
        self.assertEqual(second_verdict["reason_codes"], ["no_verification_node"])

        # Privacy: no prompts, handoffs, session ids, or raw filesystem paths leak.
        for payload in (ambiguous, verdict, second_verdict):
            serialized = json.dumps(payload)
            for forbidden in (
                "SECRET_PROMPT_ALPHA",
                "SECRET_VERIFY_PROMPT",
                "SECRET_REPAIR_PROMPT",
                "SECRET_FIX_HANDOFF",
                "SECRET_VERIFY_HANDOFF",
                "SECRET_DOCS_HANDOFF",
                self.worker_session,
                str(self.fx.root),
                str(self.fx.db),
                str(self.fx.worker_omh),
                str(self.fx.coord_omh),
            ):
                self.assertNotIn(forbidden, serialized)

    def test_rejects_missing_stale_and_unauthorized_matches(self) -> None:
        # Missing: authorized dispatch exists on board, but no DAG run is bound yet.
        missing = self._lookup()
        self.assertEqual(missing["status"], "rejected")
        self.assertEqual(missing["error_code"], "missing")
        self.assertEqual(missing["reason_codes"], ["dag_run_not_found"])

        # Define and cancel a DAG run -> stale.
        defined = self._call_dag(action="define", run="cancelled-run", nodes=[node("api", scope=("api.py",))])
        self.assertEqual(defined["status"], "ok", defined)
        cancelled = self._call_dag(action="cancel", run="cancelled-run")
        self.assertEqual(cancelled["status"], "ok", cancelled)
        stale_cancelled = self._lookup(dag_run_id="cancelled-run")
        self.assertEqual(stale_cancelled["status"], "rejected")
        self.assertEqual(stale_cancelled["error_code"], "stale")
        self.assertEqual(stale_cancelled["reason_codes"], ["dag_run_cancelled"])

        # Define an active run, then supersede the Kanban dispatch with a newer task_runs.id -> stale.
        active = self._call_dag(action="define", run="live", nodes=[node("api", scope=("api.py",))])
        self.assertEqual(active["status"], "ok", active)
        _insert_run(
            self.fx.db,
            run_id=43,
            task_id=self.task_id,
            worker_session_id="sess-worker-002",
            started_at=200.0,
        )
        stale_superseded = self._lookup(dag_run_id="live")
        self.assertEqual(stale_superseded["status"], "rejected")
        self.assertEqual(stale_superseded["error_code"], "stale")
        self.assertEqual(stale_superseded["reason_codes"], ["superseded_kanban_run"])

        # Unauthorized: unknown task, unknown run, invalid board, invalid task/run id, session mismatch, symlink db.
        self.assertEqual(self._lookup(task_id="t_99999999")["error_code"], "unauthorized")
        self.assertEqual(self._lookup(kanban_run_id=999)["error_code"], "unauthorized")
        self.assertEqual(self._lookup(board="../etc")["error_code"], "unauthorized")
        self.assertEqual(self._lookup(task_id="bad-id")["error_code"], "unauthorized")
        self.assertEqual(self._lookup(kanban_run_id="not-a-num")["error_code"], "unauthorized")
        self.assertEqual(self._lookup(dag_run_id="../bad")["error_code"], "unauthorized")

        # Session mismatch: record bound to dispatch 43 written under a different session id.
        with patch.dict(os.environ, {"HERMES_KANBAN_RUN_ID": "43"}):
            foreign = self._call_dag(session="sess-foreign-999", action="define", run="spoof", nodes=[node("api", scope=("api.py",))])
            self.assertEqual(foreign["status"], "ok", foreign)
        mismatch = self._lookup(kanban_run_id=43, dag_run_id="spoof")
        self.assertEqual(mismatch["status"], "rejected")
        self.assertEqual(mismatch["error_code"], "unauthorized")
        self.assertEqual(mismatch["reason_codes"], ["session_mismatch"])

        # Symlinked board DB is rejected as unauthorized.
        sym_dir = self.fx.root / "kanban" / "boards" / "linked"
        sym_dir.mkdir(parents=True, exist_ok=True)
        (sym_dir / "kanban.db").symlink_to(self.fx.db)
        sym = self._lookup(board="linked")
        self.assertEqual(sym["status"], "rejected")
        self.assertEqual(sym["error_code"], "unauthorized")
        self.assertEqual(sym["reason_codes"], ["board_unavailable"])

    def test_cli_help_exit_codes_and_evidence_allowlist(self) -> None:
        defined = self._call_dag(
            action="define",
            run="ship",
            nodes=[
                node("build", scope=("a.py",)),
                dict(node("check", depends_on=("build",), role="verify"), local=False),
            ],
        )
        self.assertEqual(defined["status"], "ok", defined)
        self._accept("ship", "build")
        self._accept("ship", "check")

        help_buf = io.StringIO()
        with redirect_stdout(help_buf):
            with self.assertRaises(SystemExit) as cm:
                omh_cli.main(["hermes", "--help"])
        self.assertEqual(cm.exception.code, 0)
        self.assertIn("kanban-dag-verdict", help_buf.getvalue())

        ok_buf = io.StringIO()
        with redirect_stdout(ok_buf):
            rc = omh_cli.main([
                "--hermes-home", str(self.fx.coord_hermes),
                "--omh-home", str(self.fx.coord_omh),
                "hermes", "kanban-dag-verdict",
                "--board", self.fx.board,
                "--task", self.task_id,
                "--kanban-run", str(self.kanban_run),
                "--dag-run", "ship",
            ])
        self.assertEqual(rc, 0)
        parsed_ok = json.loads(ok_buf.getvalue())
        self.assertEqual(parsed_ok["status"], "ok")
        self.assertEqual(parsed_ok["verdict"], "verified")

        miss_buf = io.StringIO()
        with redirect_stdout(miss_buf):
            rc_miss = omh_cli.main([
                "--hermes-home", str(self.fx.coord_hermes),
                "--omh-home", str(self.fx.coord_omh),
                "hermes", "kanban-dag-verdict",
                "--board", self.fx.board,
                "--task", self.task_id,
                "--kanban-run", str(self.kanban_run),
                "--dag-run", "nope",
            ])
        self.assertEqual(rc_miss, 1)
        parsed_miss = json.loads(miss_buf.getvalue())
        self.assertEqual(parsed_miss["status"], "rejected")
        self.assertEqual(parsed_miss["error_code"], "missing")

        # Evidence tool allowlist accepts the read-only lookup and rejects path overrides.
        allowlist = evidence_tool._allowlist()
        self.assertIsNone(
            evidence_tool._allowlist_rejection(
                ["omh", "hermes", "kanban-dag-verdict", "--board", "dev", "--task", self.task_id, "--kanban-run", "42"],
                allowlist,
                Path(self.tmp_dir),
            )
        )
        self.assertIsNotNone(
            evidence_tool._allowlist_rejection(
                ["omh", "hermes", "kanban-dag-verdict", "--omh-home", "/tmp/other", "--task", self.task_id, "--kanban-run", "42"],
                allowlist,
                Path(self.tmp_dir),
            )
        )


if __name__ == "__main__":
    unittest.main()
