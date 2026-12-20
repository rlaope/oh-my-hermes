"""Identify an enrolled objective from a live Hermes worker claim, never the model's arguments."""
from __future__ import annotations

from contextlib import closing
import os
from pathlib import Path
from typing import NamedTuple

from . import persistent_objectives as objectives
from .kanban_board_reader import kanban_db_path
from .sqlite_readonly import connect_readonly


class Claim(NamedTuple):
    board: str
    key: str
    task: str
    run: str
    db: str
    live: bool
    status: str


def _owned() -> str:
    try:
        from agent.delegation_context import owned_kanban_task
    except ImportError:
        return ""
    return owned_kanban_task()


def current(home: Path, *, settled: bool = False) -> Claim | None:
    if not os.environ.get("HERMES_KANBAN_TASK"):
        return None
    task = _owned()
    if not task:
        return None
    board = os.environ.get("HERMES_KANBAN_BOARD", "")
    db = os.environ.get("HERMES_KANBAN_DB", "")
    run = os.environ.get("HERMES_KANBAN_RUN_ID", "")
    lock = os.environ.get("HERMES_KANBAN_CLAIM_LOCK", "")
    if not (db and board and run.isascii() and run.isdecimal() and lock):
        if (home / "omh-persistent").is_dir() and os.getenv("HERMES_KANBAN_GOAL_MODE"):
            raise ValueError("Missing worker identity")
        return None
    expected = kanban_db_path(home, board)
    if not expected or expected.resolve() != Path(db).resolve():
        raise ValueError("Worker board mismatch")
    with closing(connect_readonly(expected, timeout=0.35)) as conn:
        record = conn.execute(
            "SELECT idempotency_key, status, current_run_id, claim_lock, assignee, goal_mode, body "
            "FROM tasks WHERE id = ?", (task,)).fetchone()
    if not record or not str(record[0]).startswith(objectives.PREFIX):
        return None
    key, status, active, token, owner, goal_mode, body = record
    row = objectives.snapshot(home, board, key)
    if (not row or row["task_id"] not in ("", task) or owner != row["profile"] or not goal_mode
            or objectives.digest(body or "") != row["body"]):
        raise ValueError("Unrecognized persistent objective")
    live = status == "running" and str(active) == run and lock == token
    if not live and not (settled and status in ("done", "blocked", "review", "archived")):
        raise ValueError("Worker claim expired")
    return Claim(board, key, task, run, db, live, status)
