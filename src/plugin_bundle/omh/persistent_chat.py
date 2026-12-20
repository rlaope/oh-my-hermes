"""The authenticated messenger endpoint for the shared persistent Kanban worker.

Bind the active card to a digest of the original source and profile. A board
switch must never redirect a subsequent control. Only Hermes mutates its board.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Any

from . import persistent_background, persistent_input, persistent_objectives, runtime_paths
from .awareness_delivery import LOCK_MECHANISM_NONE, _awareness_delivery_lock, _write_delivery_record

_BOARD = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_TASK = re.compile(r"t_[a-f0-9]{4,64}")
_KEY = re.compile(persistent_objectives.PREFIX + r"[a-f0-9]{64}")
_SCHEMA = "omh_persistent_chat/v1"
_MISSING = "No persistent task in this chat. Send /persistent start <objective>."
_BUSY = "This chat has unfinished work. Check /persistent status before changing it."
_HELD = "Cannot resume this task. Check /persistent status and the Kanban card before retrying."


def _host():
    from hermes_cli import kanban_db, kanban_db_connect
    return kanban_db, kanban_db_connect


def _read(path: Path, limit: int) -> str | None:
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Linked persistent metadata")
    try:
        with path.open(encoding="utf-8-sig") as stream:
            text = stream.read(limit + 1)
    except FileNotFoundError:
        return None
    if len(text) > limit:
        raise ValueError("Oversized persistent metadata")
    return text


def _board(kb, root: Path, *, pinned: str = "", dispatch: bool = True) -> str:
    """Do not let a stale selector silently route an autonomous worker to default."""
    board = pinned
    if not board:
        slug = os.environ.get("HERMES_KANBAN_BOARD", "").strip() or _read(root / "kanban" / "current", 128)
        board = (slug or "").strip().lower() or "default"
    if not _BOARD.fullmatch(board):
        raise ValueError("Invalid board")
    directory = root / "kanban" / "boards" / board
    database = (root if board == "default" else directory) / "kanban.db"
    if (database.is_symlink() or (root / "kanban").is_symlink() or directory.parent.is_symlink()
            or kb.kanban_db_path(board=board).resolve() != database.resolve()):
        raise ValueError("Unexpected board path")
    marker = _read(directory / "board.json", 65536)
    if marker is None and board != "default":
        raise ValueError("Missing board")
    meta = json.loads(marker) if marker is not None else {}
    if (not isinstance(meta, dict) or meta.get("archived")
            or (dispatch and meta.get("dispatch_enabled", True) is not True)):
        raise ValueError("Unavailable board")
    return board


def _selection(path: Path, scope: str) -> tuple[str, str, str] | None:
    raw = _read(path, 2048)
    if raw is None:
        return None
    ref = json.loads(raw)
    if (not isinstance(ref, dict) or ref.get("schema") != _SCHEMA or ref.get("scope") != scope
            or not _BOARD.fullmatch(ref["board"]) or not _KEY.fullmatch(ref["key"])
            or not re.fullmatch("[a-f0-9]{64}", ref["objective_hash"])):
        raise ValueError("Invalid persistent binding")
    return ref["board"], ref["key"], ref["objective_hash"]


def _notify(conn, home: Path, source, profile: str, task_id: str) -> bool:
    """Use only the native, passive DM notification. Never wake an agent or send to a channel."""
    if source.chat_type != "dm":
        return False
    try:
        from hermes_cli import kanban_db_notify
        text = _read(home / "config.yaml", 2_097_152) or ""
        setting = runtime_paths.config_scalar_text(text, ("kanban", "auto_subscribe_on_create"))
        if setting is not None and setting.lower() not in ("true", "yes", "on", "1"):
            return False
        kanban_db_notify.add_notify_sub(
            conn, task_id=task_id, platform=source.platform.value, chat_id=str(source.chat_id),
            thread_id=getattr(source, "thread_id", None) or None, chat_type="dm", user_id=str(source.user_id),
            notifier_profile=profile, delivery_mode="notify",
        )
        return True
    except (AttributeError, ImportError, OSError, ValueError, TypeError, RuntimeError, sqlite3.Error):
        return False


def _lookup(kb, conn, profile: str, key: str, record: dict):
    task_id = record["task_id"]
    if not task_id:
        # Creation may have committed just before a gateway restart. Only adopt a unique exact match.
        ids = [row[0] for row in conn.execute("SELECT id FROM tasks WHERE idempotency_key = ? LIMIT 2", (key,))]
        if len(ids) > 1:
            raise ValueError("Ambiguous task history")
        if not ids:
            return None
        task_id = ids[0]
    if not _TASK.fullmatch(task_id):
        raise ValueError("Invalid task identity")
    task = kb.get_task(conn, task_id)
    if (task is None or task.id != task_id or task.assignee != profile
            or persistent_objectives.digest(task.body or "") != record["body"]
            or task.idempotency_key != key or not task.goal_mode or task.workspace_kind != "scratch"):
        raise ValueError("The task no longer belongs to this chat")
    return task


def _status(task, record: dict[str, Any]) -> str:
    state = record["state"]
    if task.status == "done" and state != "completed":
        state = "unverified"
    elif task.status == "blocked" and state not in ("stopped", "completed"):
        state = "paused"
    strategy = record["strategy"]
    if not re.fullmatch("[a-z0-9_ -]{1,64}", strategy) or not re.fullmatch("[a-z_]{1,20}", task.status):
        raise ValueError("Invalid persistent status")
    runs, sessions = len(record["runs"]), len(record["sessions"])
    details = (f"Persistent task {task.id} · {state} · Kanban {task.status}. "
               f"Strategy {strategy} · {runs} DAG run{'s' if runs != 1 else ''} "
               f"· {sessions} session{'s' if sessions != 1 else ''} · {record['turns']}/{record['max_turns']} turns.")
    if state == "paused":
        return details + " Use /persistent resume or /persistent stop."
    if state in ("running", "queued"):
        return details + " Use /persistent pause or /persistent stop."
    return details


def _create(kb, conn, profile, board, args, body, key):
    def value(name: str) -> str:
        return args[args.index(name) + 1]

    return kb.create_task(
        conn, title=args[1], body=body, assignee=profile, board=board,
        workspace_kind=value("--workspace"), goal_mode="--goal" in args,
        goal_max_turns=int(value("--goal-max-turns")), max_runtime_seconds=int(value("--max-runtime")),
        max_retries=int(value("--max-retries")), idempotency_key=key,
    )


def _control(kb, conn, home, board, key, action, task, record):
    """Commit the fence before calling the native board. A failed unblock restores that fence."""
    if action == "status":
        return _status(task, record)
    if action == "resume":
        if task.status != "blocked" or record["state"] in ("completed", "stopped"):
            return _HELD
        try:
            budget = persistent_background.limits(home)
        except ValueError:
            return _HELD
        if record["max_turns"] > budget["rounds"] or record["max_seconds"] > budget["minutes"] * 60:
            return _HELD
        if record["state"] != "paused":
            persistent_objectives.control(home, board, key, "pause")
        try:
            record = persistent_objectives.control(home, board, key, action)
        except ValueError:
            return _HELD
        resumed = False
        try:
            resumed = kb.unblock_task(conn, task.id)
        finally:
            if not resumed:
                persistent_objectives.control(home, board, key, "pause")
        if not resumed:
            return _HELD
    elif action in ("pause", "stop"):
        if record["state"] == "completed" or task.status in ("done", "archived"):
            return _status(task, record)
        record = persistent_objectives.control(home, board, key, action)
        if action == "stop":
            if not kb.archive_task(conn, task.id):
                raise ValueError("Unconfirmed archive")
        elif task.status in ("ready", "running"):
            if not kb.block_task(conn, task.id, reason="Persistent task paused by its owner."):
                raise ValueError("Unconfirmed pause")
    else:
        raise ValueError("Unknown control")
    return _status(_lookup(kb, conn, record["profile"], key, record), record)


def _existing(kb, db, root, home, profile, scope, ref, action, digest) -> str | None:
    board, key, previous = ref
    _board(kb, root, pinned=board, dispatch=action == "resume")
    record = persistent_objectives.snapshot(home, board, key)
    if not record or record["source"] != persistent_objectives.digest(scope) or record["profile"] != profile:
        raise ValueError("Incorrect persistent binding")
    starting = action in ("start", "background")
    with db.connect_closing(board=board) as conn:
        task = _lookup(kb, conn, profile, key, record)
        if task is None:
            # The last process may have stopped between reservation and create.
            # Never retry on a status check or restart, only a new explicit start.
            return None if starting else "No confirmed Kanban receipt. Check the board before starting again."
        if not record["task_id"]:
            record = persistent_objectives.bind(home, board, key, task.id)
        if not starting:
            return _control(kb, conn, home, board, key, action, task, record)
        if previous == digest:
            return _status(task, record)
        if task.status not in ("done", "archived"):
            return _BUSY
    return None


def execute(home: Path, source: object, scope: str, action: str, objective: str) -> str:
    """Only invoked by the authorized slash handler with an attested chat binding."""
    if (not re.fullmatch("[a-f0-9]{64}", scope) or runtime_paths.default_hermes_home() != home.resolve()
            or any(os.environ.get(name) for name in ("HERMES_KANBAN_TASK", "HERMES_KANBAN_DB",
                                                      "HERMES_KANBAN_RUN_ID", "HERMES_DELEGATED_CHILD_CONTEXT"))):
        raise ValueError("Invalid profile scope")
    profile = home.name if home.parent.name == "profiles" else "default"
    root = home.parent.parent if profile != "default" else home
    kb, db = _host()
    if kb.kanban_home().resolve() != root.resolve():
        raise ValueError("Unexpected board home")
    path = home / "omh-persistent" / "chats" / (scope + ".json")
    if path.parent.is_symlink() or path.parent.parent.is_symlink():
        raise ValueError("Linked persistent index")
    digest = persistent_objectives.digest(objective.strip())
    with _awareness_delivery_lock(path, timeout_seconds=1) as mechanism:
        if mechanism == LOCK_MECHANISM_NONE:
            raise ValueError("Cannot lock persistent index")
        if action in ("start", "background", "resume") and persistent_input.policy(home) == "off":
            return persistent_input.DISABLED
        ref = _selection(path, scope)
        if ref:
            result = _existing(kb, db, root, home, profile, scope, ref, action, digest)
            if result is not None:
                return result
        if action not in ("start", "background"):
            return _MISSING
        board = _board(kb, root)
        args, body = persistent_background.prepare(home, profile, scope, objective, board=board)
        key = args[args.index("--idempotency-key") + 1]
        # Write the durable join before creating the task. On restart a missing receipt can be
        # recovered from the exact native key, even if someone has since changed the current board.
        _write_delivery_record(path, {"schema": _SCHEMA, "scope": scope, "board": board,
                                      "key": key, "objective_hash": digest})
        with db.connect_closing(board=board) as conn:
            task_id = _create(kb, conn, profile, board, args, body, key)
            record = persistent_objectives.snapshot(home, board, key)
            if not record or record["task_id"] not in ("", task_id):
                raise ValueError("Unconfirmed persistent binding")
            task = _lookup(kb, conn, profile, key, dict(record, task_id=task_id))
            record = persistent_objectives.bind(home, board, key, task.id)
            notify = _notify(conn, home, source, profile, task.id)
            delivery = "Hermes notifications enabled." if notify else "Check /persistent status for updates."
            return (f"{_status(task, record)} {delivery} Keep the Hermes gateway running. "
                    "Scratch files are deleted on completion.")
