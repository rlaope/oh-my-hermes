"""`omh hermes kanban` (`omh_kanban_board/v1`): every task on one Hermes Kanban board, read-only.

The boards here are built from Hermes v0.23.5's own schema: `SCHEMA_SQL`'s `CREATE TABLE` statements for the four
tables the read touches, copied from `git show v0.23.5:hermes_cli/kanban_db.py`, plus the one `ALTER TABLE` its
`init_db` migration (`kanban_db_connect._LATER_TASK_COLUMNS`) runs for `completion_contract`, which `SCHEMA_SQL`
itself does not declare. They are hand-built rather than written through Hermes' `kanban_db`: its writer refuses a
`delegate_task` child context, and these tests must not depend on a Hermes install. v0.23.3's tables are the same
(`git diff v0.23.3 v0.23.5` touches no kanban schema), so the `needs_hermes` board is one without the PR contract
and typed block columns, the shape before v0.22.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from _local_package import load_local_package

load_local_package()

from omh.commands.main import build_parser  # noqa: E402
from omh.evidence import labels  # noqa: E402
from omh.maintenance import kanban_board  # noqa: E402
from omh.plugin_bundle.omh import kanban_board_reader as reader  # noqa: E402

NOW = 1_800_000_000

# Hermes v0.23.5 `SCHEMA_SQL` (comments dropped), the tables the board read opens.
SCHEMA_0235 = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, body TEXT, assignee TEXT, status TEXT NOT NULL,
    priority INTEGER DEFAULT 0, created_by TEXT, created_at INTEGER NOT NULL, started_at INTEGER,
    completed_at INTEGER, workspace_kind TEXT NOT NULL DEFAULT 'scratch', workspace_path TEXT, branch_name TEXT,
    project_id TEXT, claim_lock TEXT, claim_expires INTEGER, tenant TEXT, result TEXT, idempotency_key TEXT,
    consecutive_failures INTEGER NOT NULL DEFAULT 0, worker_pid INTEGER, worker_started_at INTEGER,
    last_failure_error TEXT, max_runtime_seconds INTEGER, last_heartbeat_at INTEGER, current_run_id INTEGER,
    workflow_template_id TEXT, current_step_key TEXT, skills TEXT, model_override TEXT, provider_override TEXT,
    reasoning_effort TEXT, max_retries INTEGER, goal_mode INTEGER NOT NULL DEFAULT 0, goal_max_turns INTEGER,
    session_id TEXT, block_kind TEXT, block_recurrences INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS task_links (
    parent_id TEXT NOT NULL, child_id TEXT NOT NULL, PRIMARY KEY (parent_id, child_id)
);
CREATE TABLE IF NOT EXISTS task_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, run_id INTEGER, kind TEXT NOT NULL,
    payload TEXT, created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS task_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, profile TEXT, step_key TEXT, status TEXT NOT NULL,
    claim_lock TEXT, claim_expires INTEGER, worker_pid INTEGER, worker_started_at INTEGER,
    max_runtime_seconds INTEGER, last_heartbeat_at INTEGER, started_at INTEGER NOT NULL, ended_at INTEGER,
    outcome TEXT, summary TEXT, metadata TEXT, error TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_task ON task_events(task_id, created_at);
CREATE INDEX IF NOT EXISTS idx_runs_task ON task_runs(task_id, started_at);
"""
# `init_db`'s migration: `_LATER_TASK_COLUMNS` adds the PR contract on every board.
MIGRATION_0235 = "ALTER TABLE tasks ADD COLUMN completion_contract TEXT;"
# The same board before the PR contract and typed blocks (`block_kind`, `block_recurrences`).
SCHEMA_OLD = SCHEMA_0235.replace(", block_kind TEXT, block_recurrences INTEGER NOT NULL DEFAULT 0", "")

SESSIONS_DDL = """
CREATE TABLE sessions (
    id TEXT PRIMARY KEY, source TEXT NOT NULL, model TEXT, model_config TEXT, started_at REAL NOT NULL,
    ended_at REAL, message_count INTEGER DEFAULT 0, tool_call_count INTEGER DEFAULT 0,
    api_call_count INTEGER DEFAULT 0, input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0,
    cwd TEXT, title TEXT, estimated_cost_usd REAL, actual_cost_usd REAL, cost_status TEXT
);
"""


def _insert(connection: sqlite3.Connection, table: str, row: dict) -> int:
    cursor = connection.execute(
        f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})", tuple(row.values())
    )
    return int(cursor.lastrowid)


def build(db: Path, *, tasks=(), links=(), events=(), runs=(), old: bool = False) -> None:
    db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db)) as connection, connection:
        connection.executescript(SCHEMA_OLD if old else SCHEMA_0235 + MIGRATION_0235)
        for row in tasks:
            _insert(connection, "tasks", row)
        for parent, child in links:
            connection.execute("INSERT INTO task_links VALUES (?, ?)", (parent, child))
        for row in runs:
            _insert(connection, "task_runs", row)
        for task_id, kind, payload in events:
            _insert(connection, "task_events",
                    {"task_id": task_id, "kind": kind, "payload": json.dumps(payload), "created_at": NOW - 10})


def task(identity: str, status: str, **fields) -> dict:
    row = {"id": identity, "title": f"Task {identity}", "assignee": "kami", "status": status, "created_at": NOW - 600}
    row.update(fields)
    return row


def run(task_id: str, outcome: str | None, **fields) -> dict:
    row = {"task_id": task_id, "profile": "kami", "status": "done" if outcome else "running", "started_at": NOW - 500,
           "ended_at": NOW - 100 if outcome else None, "outcome": outcome}
    row.update(fields)
    return row


class KanbanBoardCli(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hermes = Path(tmp.name) / ".hermes"
        self.hermes.mkdir()
        env = mock.patch.dict(os.environ, {"HERMES_KANBAN_HOME": "", "HERMES_KANBAN_BOARD": ""})
        env.start()
        self.addCleanup(env.stop)

    def payload(self, board: str = "") -> dict:
        return kanban_board.kanban_board_payload(self.hermes, board=board, now=NOW)

    def cli(self, *extra: str) -> dict:
        args = build_parser().parse_args(["--hermes-home", str(self.hermes), "hermes", "kanban", *extra])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(args.func(args), 0)
        return json.loads(out.getvalue())

    def test_missing_board_is_no_board_and_empty(self) -> None:
        got = self.cli()
        self.assertEqual(got["schema_version"], "omh_kanban_board/v1")
        self.assertEqual((got["state"], got["tasks"], got["board"]), ("no_board", [], "default"))
        self.assertTrue(got["hermes_version_ok"])
        self.assertEqual(got["boards"], ["default"])

    def test_empty_board(self) -> None:
        build(self.hermes / "kanban.db")
        got = self.cli()
        self.assertEqual((got["state"], got["tasks"], got["selection_capped"]), ("ok", [], False))
        self.assertEqual(set(got["counts"]), set(kanban_board.STATUSES))
        self.assertEqual(sum(got["counts"].values()), 0)

    def test_three_statuses_keep_hermes_words_ids_links_and_epochs(self) -> None:
        build(self.hermes / "kanban.db",
              tasks=[task("t_aaaa0001", "ready", created_at=NOW - 300),
                     task("t_aaaa0002", "running", assignee="Friren", started_at=NOW - 200, worker_pid=7,
                          last_heartbeat_at=NOW - 5, created_at=NOW - 200),
                     task("t_aaaa0003", "todo", created_at=NOW - 100)],
              links=[("t_aaaa0001", "t_aaaa0003"), ("t_aaaa0002", "t_aaaa0003")],
              runs=[run("t_aaaa0002", None)])
        got = self.cli()
        rows = {row["id"]: row for row in got["tasks"]}
        self.assertEqual([row["id"] for row in got["tasks"]], ["t_aaaa0003", "t_aaaa0002", "t_aaaa0001"])  # newest first
        self.assertEqual({k: v["status"] for k, v in rows.items()},
                         {"t_aaaa0001": "ready", "t_aaaa0002": "running", "t_aaaa0003": "todo"})
        self.assertEqual(rows["t_aaaa0002"]["lane"], "running")
        self.assertEqual(rows["t_aaaa0002"]["evidence"], labels.CONFIDENCE_RUNNING)
        self.assertEqual(rows["t_aaaa0001"]["evidence"], labels.CONFIDENCE_NOT_RUN)
        self.assertEqual(rows["t_aaaa0002"]["assignee"], "friren")
        self.assertEqual(rows["t_aaaa0003"]["parents"], ["t_aaaa0001", "t_aaaa0002"])
        self.assertEqual(rows["t_aaaa0001"]["children"], ["t_aaaa0003"])
        self.assertEqual(rows["t_aaaa0002"]["created_at"], NOW - 200)
        self.assertEqual(rows["t_aaaa0002"]["updated_at"], NOW - 5)
        self.assertEqual((got["counts"]["ready"], got["counts"]["running"], got["counts"]["todo"]), (1, 1, 1))
        self.assertEqual(got["dispatcher_presence"], "observed")

    def test_blocked_names_its_reason_and_where_it_came_from(self) -> None:
        token = "xoxb-" + "1" * 12 + "-abcdefghij"
        build(self.hermes / "kanban.db",
              tasks=[task("t_bbbb0001", "blocked", block_kind="needs_input"),
                     task("t_bbbb0002", "blocked", last_failure_error="usage limit; resets 18:00"),
                     task("t_bbbb0003", "triage", block_kind="transient"),
                     task("t_bbbb0004", "triage")],
              runs=[run("t_bbbb0001", "blocked"), run("t_bbbb0002", "gave_up"), run("t_bbbb0003", "blocked")],
              events=[("t_bbbb0001", "blocked", {"reason": "old reason", "kind": "needs_input"}),
                      ("t_bbbb0001", "blocked", {"reason": f"CI on #3300 {token}", "kind": "needs_input"}),
                      ("t_bbbb0003", "block_loop_detected", {"reason": "flaky", "kind": "transient", "limit": 2})])
        rows = {row["id"]: row for row in self.cli()["tasks"]}
        first = rows["t_bbbb0001"]
        self.assertTrue(first["block_reason"].startswith("CI on #3300"), first)  # the latest event
        self.assertNotIn(token, first["block_reason"])  # a credential never leaves
        self.assertEqual((first["block_reason_source"], first["block_kind"]), ("blocked", "needs_input"))
        self.assertEqual(first["evidence"], labels.CONFIDENCE_BLOCKED)
        # the failure breaker parks a card untyped with no event: Hermes' failure text is the reason
        self.assertEqual((rows["t_bbbb0002"]["block_reason"], rows["t_bbbb0002"]["block_reason_source"]),
                         ("usage limit; resets 18:00", "last_failure_error"))
        self.assertEqual(rows["t_bbbb0002"]["evidence"], labels.CONFIDENCE_FAILED)
        self.assertEqual((rows["t_bbbb0003"]["block_reason"], rows["t_bbbb0003"]["block_reason_source"]),
                         ("flaky", "block_loop_detected"))
        self.assertNotIn("block_reason", rows["t_bbbb0004"])  # a new triage card is not blocked

    def test_done_with_a_pr_contract(self) -> None:
        url = "https://github.com/rlaope/oh-my-hermes/pull/3300"
        build(self.hermes / "kanban.db",
              tasks=[task("t_cccc0001", "done", completion_contract=url, completed_at=NOW - 50),
                     task("t_cccc0002", "done", completion_contract="rlaope/oh-my-hermes", completed_at=NOW - 50),
                     task("t_cccc0003", "running", completion_contract="rlaope/oh-my-hermes")],
              runs=[run("t_cccc0001", "completed"), run("t_cccc0002", "completed"), run("t_cccc0003", None)],
              events=[("t_cccc0001", "pr_acceptance",
                       {"ok": True, "classification": "success", "pr_url": url, "head_sha": "a" * 40}),
                      ("t_cccc0002", "pr_acceptance", {"ok": False, "classification": "pending", "pr_url": None})])
        rows = {row["id"]: row for row in self.cli()["tasks"]}
        self.assertEqual(rows["t_cccc0001"]["contract"],
                         {"kind": "pr", "repo": "rlaope/oh-my-hermes", "pr_url": url, "pr_number": 3300, "ci": "success"})
        self.assertEqual(rows["t_cccc0001"]["evidence"], labels.CONFIDENCE_VERIFIED)  # Hermes' own exact-head receipt
        self.assertEqual(rows["t_cccc0002"]["contract"]["kind"], "repo")
        self.assertEqual(rows["t_cccc0002"]["contract"]["ci"], "pending")
        self.assertEqual(rows["t_cccc0002"]["evidence"], labels.CONFIDENCE_REPORTED_DONE)
        self.assertEqual(rows["t_cccc0003"]["contract"]["ci"], "")  # no receipt yet

    def test_done_without_a_contract_is_reported_done(self) -> None:
        build(self.hermes / "kanban.db",
              tasks=[task("t_dddd0001", "done", completed_at=NOW - 50),
                     task("t_dddd0002", "done", completion_contract="local-only", completed_at=NOW - 50),
                     task("t_dddd0003", "archived", completed_at=NOW - 50)],
              runs=[run("t_dddd0001", "completed"), run("t_dddd0002", "completed")])
        rows = {row["id"]: row for row in self.cli()["tasks"]}
        self.assertIsNone(rows["t_dddd0001"]["contract"])
        self.assertEqual(rows["t_dddd0002"]["contract"]["kind"], "local")
        for identity in rows:
            self.assertEqual(rows[identity]["evidence"], labels.CONFIDENCE_REPORTED_DONE, identity)
            self.assertEqual(rows[identity]["lane"], "done")

    def test_a_linked_worker_reports_its_model_and_tokens(self) -> None:
        build(self.hermes / "kanban.db",
              tasks=[task("t_eeee0001", "running", started_at=NOW - 300, worker_pid=9, last_heartbeat_at=NOW - 2)],
              runs=[run("t_eeee0001", None, started_at=NOW - 300,
                        metadata=json.dumps({"worker_session_id": "sess-1"}))])
        state = self.hermes / "profiles" / "kami" / "state.db"
        state.parent.mkdir(parents=True)
        with closing(sqlite3.connect(state)) as connection, connection:
            connection.executescript(SESSIONS_DDL)
            _insert(connection, "sessions", {"id": "sess-1", "source": "kanban", "model": "gpt-5.6-sol",
                                             "started_at": float(NOW - 290), "api_call_count": 3,
                                             "tool_call_count": 4, "input_tokens": 1000, "output_tokens": 234})
        worker = self.cli()["tasks"][0]["worker"]
        self.assertEqual((worker["model"], worker["tokens"], worker["turns"], worker["tools"], worker["match"]),
                         ("gpt-5.6-sol", 1234, 3, 4, "worker_session_id"))

    def test_a_named_board_and_a_refused_slug(self) -> None:
        build(self.hermes / "kanban" / "boards" / "ops" / "kanban.db", tasks=[task("t_ffff0001", "todo")])
        got = self.cli("--board", "ops")
        self.assertEqual((got["state"], got["board"], [r["id"] for r in got["tasks"]]), ("ok", "ops", ["t_ffff0001"]))
        self.assertEqual(got["boards"], ["default", "ops"])
        self.assertEqual(self.cli("--board", "nope")["state"], "no_board")
        for bad in ("../x", "Ops Board", "a/b"):
            refused = self.cli("--board", bad)
            self.assertEqual((refused["state"], refused["board"], refused["tasks"]), ("refused", "", []), bad)
        # the current board follows Hermes' own switch
        (self.hermes / "kanban" / "current").write_text("ops\n", encoding="utf-8")
        self.assertEqual(self.cli()["board"], "ops")

    def test_a_board_older_than_the_contract_needs_hermes(self) -> None:
        build(self.hermes / "kanban.db", tasks=[task("t_9999aaaa", "ready")], old=True)
        got = self.cli()
        self.assertEqual((got["state"], got["hermes_version_ok"], got["min"], got["tasks"]),
                         ("needs_hermes", False, "0.23.5", []))

    def test_six_hundred_tasks_are_capped_at_five_hundred_newest_first(self) -> None:
        build(self.hermes / "kanban.db",
              tasks=[task(f"t_{i:08x}", "todo", created_at=NOW - 10_000 + i, title="x" * 400) for i in range(600)])
        got = self.cli()
        self.assertEqual(len(got["tasks"]), reader.BOARD_TASK_LIMIT)
        self.assertTrue(got["selection_capped"])
        self.assertEqual(got["tasks"][0]["id"], f"t_{599:08x}")
        self.assertLessEqual(len(got["tasks"][0]["title"]), 160)  # clipped
        self.assertLess(len(json.dumps(got).encode("utf-8")), kanban_board.OUTPUT_MAX)

    def test_the_board_is_opened_read_only(self) -> None:
        db = self.hermes / "kanban.db"
        build(db, tasks=[task("t_aaaa0001", "ready")])
        before = db.stat().st_mtime_ns
        with mock.patch.object(reader, "connect_readonly", wraps=reader.connect_readonly) as opened:
            self.payload()
        self.assertGreater(opened.call_count, 0)
        self.assertEqual(db.stat().st_mtime_ns, before)
        self.assertEqual(sorted(p.name for p in self.hermes.iterdir()), ["kanban.db"])


if __name__ == "__main__":
    unittest.main()
