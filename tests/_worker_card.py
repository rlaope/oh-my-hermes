"""A chat Hermes stored, and a card filed from it through OMH's own hook, as Hermes calls it after `kanban_create`."""

from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import time
from unittest.mock import patch

from omh.plugin_bundle.omh.hooks.tool_hooks import post_tool_call
from test_kanban_lifecycle_e2e import _STOCK_SCHEMA_SQL


def store_session(hermes: Path, session: str, source: str, origin: object = None, created: str | None = None, *,
                  title: str | None = None, parent: str | None = None, made_as_bot_chat: bool = False) -> None:
    """One `sessions` row and the record Hermes keeps of its creation; no write-ahead log, so the reader finds no missing sidecar."""
    with closing(sqlite3.connect(hermes / "state.db")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, source TEXT, origin_json TEXT, created_source TEXT, title TEXT, parent_session_id TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS state_meta (key TEXT PRIMARY KEY, value TEXT)")
        db.execute("INSERT OR REPLACE INTO sessions VALUES (?, ?, ?, ?, ?, ?)",
                   (session, source, origin if isinstance(origin, str) or origin is None else json.dumps(origin), created, title, parent))
        request = json.dumps({"source": source, **({"follow_profile_config": True} if made_as_bot_chat else {})})
        db.execute("INSERT OR REPLACE INTO state_meta VALUES (?, ?)", (f"gateway.local_policy.v1:{session}", json.dumps({"policy": {"request_json": request}})))


def store_card(hermes: Path, card: str, *, stamped: str | None = None, age: float = 0, board_db: Path | None = None, key: str = "") -> None:
    """The board row Hermes writes; `stamped` is its `session_id`: the calling session, NULL from the CLI, or one a chat chose."""
    with closing(sqlite3.connect(board_db or hermes / "kanban.db")) as board, board:
        if not board.execute("SELECT 1 FROM sqlite_master WHERE name = 'tasks'").fetchone():
            board.executescript(_STOCK_SCHEMA_SQL)
        board.execute("INSERT INTO tasks (id, title, session_id, created_at, idempotency_key, status) VALUES (?, 'x', ?, ?, ?, 'ready')",
                      (card, stamped, int(time.time() - age), key or None))
        board.execute("INSERT INTO task_events (task_id, kind, created_at) VALUES (?, 'created', ?)", (card, int(time.time() - age)))


def delete_card(hermes: Path, card: str) -> None:
    """`hermes_cli.kanban_db.delete_task`: the row and all that names it."""
    with closing(sqlite3.connect(hermes / "kanban.db")) as board, board:
        board.execute("DELETE FROM tasks WHERE id = ?", (card,))
        board.execute("DELETE FROM task_events WHERE task_id = ?", (card,))


def created(home: Path, hermes: Path, card: str, session: str, *, worker_of: str = "", board_db: Path | None = None, **args: object) -> None:
    """Hermes' `post_tool_call` for a `kanban_create` that returned this card, in the worker of another card when named."""
    with patch.dict(os.environ, {"HERMES_KANBAN_TASK": worker_of, "HERMES_KANBAN_HOME": "", "HERMES_KANBAN_BOARD": "", "HERMES_KANBAN_DB": str(board_db or "")}):
        post_tool_call(tool_name="kanban_create", args={"title": "x", "assignee": "default", **args}, result=json.dumps({"ok": True, "task_id": card}),
                       status="ok", session_id=session, omh_home=str(home), hermes_home=str(hermes))


def file_card(home: Path, hermes: Path, card: str, session: str, *, stamped: str = "", **options: object) -> None:
    store_card(hermes, card, stamped=stamped or session)
    created(home, hermes, card, session, **options)
