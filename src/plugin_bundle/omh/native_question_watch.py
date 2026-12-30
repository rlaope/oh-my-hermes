"""An operator-enrolled local question subscription, reconciled by the existing goals job."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any

from . import card_contract, kanban_board_reader
from .memory_state_files import state_file_lock, write_text_atomic
from .sqlite_readonly import connect_readonly

SCHEMA = "omh_native_question_watch/v1"
FILE = "native_question_watch.json"
_FIELDS = ("platform", "chat_id", "thread_id", "user_id", "user_id_alt", "chat_type", "notifier_profile", "delivery_mode", "created_at", "delivery_metadata")


def _path(home: Path) -> Path:
    path = home / "runtime" / FILE
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Question watch state must be a local profile file.")
    return path


def read(home: Path) -> dict[str, Any] | None:
    path = _path(home)
    if not path.exists():
        return None
    if path.stat().st_size > 8192:
        raise ValueError("Question watch state is oversized.")
    result = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(result, dict) or result.get("schema_version") != SCHEMA
            or result.get("home") != str(home.resolve()) or not isinstance(result.get("binding"), dict)):
        raise ValueError("Question watch state does not match this profile.")
    return result


def binding(conn: sqlite3.Connection, task: str, chat: str, thread: str, profile: str) -> dict[str, Any]:
    card = conn.execute("SELECT id, created_at, goal_mode, status, idempotency_key FROM tasks WHERE id = ?", (task,)).fetchone()
    if (not card or not card["goal_mode"] or card["status"] in ("archived", "done")
            or str(card["idempotency_key"] or "").startswith("omh-persistent-")
            or conn.execute("SELECT 1 FROM task_events WHERE task_id = ? AND kind = ? LIMIT 1", (task, card_contract.GOAL)).fetchone()):
        raise ValueError("Choose an active native Hermes goal that OMH has not adopted.")
    subs = conn.execute("SELECT * FROM kanban_notify_subs WHERE task_id = ?", (task,)).fetchall()
    if len(subs) != 1:
        raise ValueError("Question recovery requires exactly one existing local wake subscription.")
    sub = dict(subs[0])
    if (sub["platform"] != "local" or sub["chat_id"] != chat or (sub["thread_id"] or "") != thread
            or sub["chat_type"] != "dm"
            or sub["delivery_mode"] not in ("wake", "notify+wake")
            or sub["notifier_profile"] and sub["notifier_profile"] != profile):
        raise ValueError("The existing local wake subscription does not match the selected profile and chat.")
    return {"board_path": str(Path(conn.execute("PRAGMA database_list").fetchone()[2]).resolve()),
            "task_created_at": card["created_at"], **{key: sub[key] or "" for key in ("chat_id", "thread_id")},
            "subscription_digest": hashlib.sha256(json.dumps({key: sub[key] for key in _FIELDS}, sort_keys=True).encode()).hexdigest()}


def control(home: Path, action: str, *, board: str = "default", task: str = "", chat: str = "", thread: str = "",
            profile: str = "default", confirm: bool = False) -> dict[str, Any]:
    home = home.resolve()
    if action not in ("enable", "disable", "status"):
        raise ValueError("Unknown question watch action.")
    path = _path(home)
    if action == "status":
        saved = read(home)
        return {"schema_version": SCHEMA, "enabled": saved is not None, "watch": saved}
    if action == "enable" and (not board or board != board.strip()):
        raise ValueError("Use a nonempty canonical board name without surrounding whitespace.")
    if action == "enable" and (not confirm or not task or not chat or any(len(x) > 256 or any(c in x for c in "|\n\r\x00") for x in (task, chat, thread, profile, board))):
        raise ValueError("Enable requires bounded task and chat IDs and --confirm.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with state_file_lock(path):
        if action == "disable":
            path.unlink(missing_ok=True)
            return {"schema_version": SCHEMA, "enabled": False}
        if card_contract.setting(home, "main_session") != "free" or not (home / "scripts" / "omh-goals-by-oh-my-hermes.py").is_file():
            raise ValueError("Enable main_session free and open a personal chat to register the existing goals job first.")
        db = kanban_board_reader.kanban_db_path(home, board)
        if db is None or not db.is_file():
            raise ValueError("The selected Hermes board is unavailable.")
        with closing(connect_readonly(db, timeout=0.25)) as conn:
            conn.row_factory = sqlite3.Row
            bound = binding(conn, task, chat, thread, profile)
        record = {"schema_version": SCHEMA, "home": str(home), "board": board, "task": task,
                  "profile": profile, "binding": bound}
        previous = read(home)
        if previous is not None and {key: value for key, value in previous.items() if key != "initialized_event"} != record:
            raise ValueError("Disable the current question watch before enrolling another task or subscription.")
        record = previous or record
        write_text_atomic(path, json.dumps(record, sort_keys=True) + "\n")
        return {"schema_version": SCHEMA, "enabled": True, "watch": record}


def reconcile(home: Path, now: float) -> list[str]:
    """Only rewind an opted-in question. Hermes retains every task and scheduling decision."""
    from hermes_cli import kanban_db, kanban_db_notify, profiles

    path = _path(home)
    if not path.exists():
        return []
    # Disable serializes with the last write, so no retry occurs after it returns.
    with state_file_lock(path):
        record = read(home)
        if record is None or record["profile"] != profiles.current_profile_name("default"):
            return []
        board, task, expected = record["board"], record["task"], record["binding"]
        db = kanban_board_reader.kanban_db_path(home, board)
        if db is None or not db.is_file():
            return []
        # mode=rw never creates or migrates a deleted/older board.
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=rw", uri=True, timeout=0.25)) as conn, kanban_db.write_txn(conn):
            conn.row_factory = sqlite3.Row
            try:
                actual = binding(conn, task, expected["chat_id"], expected["thread_id"], record["profile"])
            except ValueError:
                return []
            if actual != expected:
                return []
            card = conn.execute("SELECT status, block_kind FROM tasks WHERE id = ?", (task,)).fetchone()
            if card["status"] not in ("blocked", "triage") or card["block_kind"] != "needs_input":
                return []
            event, payload, _ = open_goals._stands(conn, task, now)
            if not event or event["kind"] not in main_session._QUESTIONS or not payload.get("reason"):
                return []
            sub = kanban_db_notify.list_notify_subs(conn, task)[0]
            if sub["last_event_id"] != event["id"]:
                return []
            # Enrollment allows a first observation of a claimed native event to
            # start the grace period. The existing ledger spends at most one retry.
            if event["id"] > record.get("initialized_event", 0):
                # Persist first: a lost delivery ledger must not rearm this event.
                record["initialized_event"] = event["id"]
                write_text_atomic(path, json.dumps(record, sort_keys=True) + "\n")
                open_goals._retry_question(sub, board, task, event["id"])
            if not open_goals._retry_question(sub, board, task, event["id"], now):
                return []
            # Hermes' rewind wrapper opens its own non-nestable transaction.
            # Keep identity validation and the same cursor CAS in this transaction.
            moved = conn.execute(
                "UPDATE kanban_notify_subs SET last_event_id = ? WHERE task_id = ? "
                "AND platform = 'local' AND chat_id = ? AND COALESCE(thread_id, '') = ? AND last_event_id = ?",
                (event["id"] - 1, task, sub["chat_id"], sub["thread_id"] or "", event["id"]),
            ).rowcount > 0
            return [f"- native question {task}: retry queued for the enrolled local chat"] if moved else []


# Bind siblings before Hermes evicts plugin modules after registration.
from . import main_session, open_goals
