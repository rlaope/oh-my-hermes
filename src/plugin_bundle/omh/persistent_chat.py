"""The authenticated messenger endpoint for the shared persistent Kanban worker.

Bind the active card to a digest of the original source and profile. A board
switch must never redirect a subsequent control. Only Hermes mutates its board.
"""

from __future__ import annotations

from contextlib import suppress
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Any

from . import dag_run, kanban_lifecycle, persistent_background, persistent_input, persistent_objectives, runtime_paths
from .awareness_delivery import LOCK_MECHANISM_NONE, _awareness_delivery_lock, _write_delivery_record
from .kanban_board_reader import conversation_session_ids
from .kanban_dag_guard import dispatch_binding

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
    # Hermes subscriptions have no workspace field. A Slack chat ID alone is insufficient.
    if source.chat_type != "dm" or source.platform.value not in ("discord", "telegram"):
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


def _current_worker(kb, board: str, task, record: dict[str, Any], now: float) -> bool:
    """A replacement can claim the card before its first turn updates the checkpoint."""
    run_id = getattr(task, "current_run_id", None)
    expires = getattr(task, "claim_expires", None)
    if (type(run_id) is not int or run_id <= 0 or not getattr(task, "claim_lock", None)
            or (expires is not None and (type(expires) not in (float, int) or not expires > now))):
        return False
    return record["dispatch"] == dispatch_binding(
        board=board, db=kb.kanban_db_path(board=board), task_id=task.id, kanban_run_id=run_id)


def _dag_progress(home: Path, record: dict[str, Any], now: float) -> str:
    """Read one linked plan in this worker's dispatch. A previous attempt is never a fallback."""
    session = record.get("active_session")
    if not session or not record["runs"] or os.environ.get("OMH_SUBAGENT_GRAPH", "").strip().lower() == "off":
        return ""
    link = record["runs"][-1]
    source = link["session"]
    if "successor" in link or (source != session and source not in conversation_session_ids(home, session)):
        return ""
    try:
        store, _ = runtime_paths.resolve_homes(hermes_home=home)
        path = dag_run.record_path(store, source, link["run"])
        plan = None if path.parent.is_symlink() else dag_run.read_run(path)
        if (not plan or not link.get("defined_at") or not link.get("digest")
                or plan.get("kanban_dispatch") != record["dispatch"]
                or plan.get("session_id") != source or plan["run"] != link["run"]
                or link.get("defined_at") != plan.get("defined_at") or link.get("digest") != plan.get("digest")):
            return ""
        # Only settled outcomes are counted. A dispatch or a prepared replacement proves no work ran.
        derived = dag_run.derive(plan, [], now)
        state = dag_run.run_state(plan, derived)
        if state not in ("running", "needs_repair"):
            return ""
        counts = dag_run.counts(plan, derived)
        if not any(node["attempts"] for node in plan["nodes"]):
            noun = "task" if counts["total"] == 1 else "tasks"
            return f"{dag_run.DAG_CHAT_LABEL} · {counts['total']} {noun} planned"
        detail = f" · {counts['failed']} failed" if counts["failed"] else ""
        return f"{dag_run.DAG_CHAT_LABEL} · {counts['done']}/{counts['total']} done{detail}"
    except (OSError, ValueError, KeyError, TypeError, IndexError, RuntimeError, OverflowError, dag_run.DagRefusal):
        return ""  # The authorized objective still has a status even when its plan is unreadable.


def _resume_hold(kb, home: Path, board: str, task, record: dict[str, Any]) -> str:
    """A reason to withhold the resume action, based on the same checks as the command."""
    if record["pending"]:
        return "a previous tool result needs confirmation in Hermes Kanban"
    if persistent_objectives.exhausted(record, time.time()):
        return "the time or turn limit was reached"
    exhausted = {
        "Strategy limit reached. Review the remaining criteria.": "the strategy limit was reached",
        "Verification or review missing and no extension remains": "verification still needs review in Hermes Kanban",
        "Persistent session limit reached.": "the session limit was reached",
    }
    if record["reason"] in exhausted:
        return exhausted[record["reason"]]
    if task.status != "blocked" or record["state"] in ("completed", "stopped"):
        if record["reason"].startswith("This task needs a human decision."):
            return "approval needed in Hermes Kanban"
        return "check the current card in Hermes Kanban"
    try:
        root = kb.kanban_home().resolve()
        _board(kb, root, pinned=board)
        budget = persistent_background.limits(home)
    except (ValueError, OSError):
        return "check the board and profile settings in Hermes Kanban"
    if record["max_turns"] > budget["rounds"] or record["max_seconds"] > budget["minutes"] * 60:
        return "the profile limits have changed"
    return ""


def _status(kb, home: Path, board: str, task, record: dict[str, Any]) -> str:
    """A chat-safe summary. Never echo a board ID, a task body or a raw worker message."""
    prefix = "🟢 Persistent · "
    state = record["state"]
    if state == "stopped" or task.status == "archived":
        return prefix + "stopped."
    if task.status == "done":
        if state == "completed" and record.get("review") == "passed":
            return prefix + "completed · verification and independent review passed."
        return prefix + "finished · result unverified. Check Hermes Kanban."
    if task.status == "review":
        return prefix + "waiting for review in Hermes Kanban."
    if state == "completed":
        return prefix + "waiting for confirmation in Hermes Kanban."
    if state == "paused" or task.status == "blocked":
        hold = _resume_hold(kb, home, board, task, record)
        if hold:
            return prefix + f"paused · {hold}. Use /persistent stop to close this task."
        reason = {
            "Paused by user": "paused by you",
            "Run paused or stopped": "paused · a plan needs attention",
            "This task needs a human decision. Use kanban_block kind=needs_input and request approval.":
                "paused · approval needed",
        }.get(record["reason"])
        if not reason:
            reason = {
                "dependency": "paused · waiting on a dependency",
                "needs_input": "paused · your input is needed",
                "capability": "paused · a required tool is unavailable",
            }.get(getattr(task, "block_kind", None), "paused · check Hermes Kanban")
        return prefix + reason + ". Use /persistent resume or /persistent stop."
    parts = []
    if task.status == "running" and state == "running":
        now = time.time()
        if _current_worker(kb, board, task, record, now):
            if progress := _dag_progress(home, record, now):
                parts.append(progress)
            parts.append("running in the background")
            strategy = {"isolate-regression": "isolating the failure", "change-design": "trying a different design"}
            if record["strategy"] in strategy:
                parts.append(strategy[record["strategy"]])
        else:
            parts.append("waiting for worker confirmation")
    elif task.status in ("ready", "running", "todo", "triage"):
        parts.append("queued for background work")
    elif task.status == "scheduled":
        return prefix + "scheduled for later. Use /persistent stop to close this task."
    else:
        return prefix + "check the current card in Hermes Kanban."
    if record["turns"]:
        parts.append(f"{record['turns']}/{record['max_turns']} turns used")
    return prefix + " · ".join(parts) + ". Use /persistent pause or /persistent stop."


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
        return _status(kb, home, board, task, record)
    if action == "resume":
        if hold := _resume_hold(kb, home, board, task, record):
            return f"Cannot resume this task · {hold}."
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
            return _status(kb, home, board, task, record)
        record = persistent_objectives.control(home, board, key, action)
        if action == "stop":
            if not kb.archive_task(conn, task.id):
                raise ValueError("Unconfirmed archive")
        elif task.status in ("ready", "running"):
            if not kb.block_task(conn, task.id, reason="Persistent task paused by its owner."):
                raise ValueError("Unconfirmed pause")
    else:
        raise ValueError("Unknown control")
    return _status(kb, home, board, _lookup(kb, conn, record["profile"], key, record), record)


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
            return _status(kb, home, board, task, record)
        if task.status not in ("done", "archived"):
            return _BUSY
    return None


def execute(home: Path, source: object, scope: str, action: str, objective: str, session: str = "") -> str:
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
            written = conn.total_changes
            task_id = _create(kb, conn, profile, board, args, body, key)
            if conn.total_changes > written:  # else Hermes returned a card somebody had filed under this key
                with suppress(runtime_paths.RuntimeBindingError):  # without an OMH home the task runs all the same, only without a note
                    kanban_lifecycle.note_filing(
                        omh_home=runtime_paths.resolve_homes(hermes_home=home)[0], hermes_home=home,
                        board_db=kanban_lifecycle.pinned_board_db(home, board), task_id=task_id, session_id=session)
            record = persistent_objectives.snapshot(home, board, key)
            if not record or record["task_id"] not in ("", task_id):
                raise ValueError("Unconfirmed persistent binding")
            task = _lookup(kb, conn, profile, key, dict(record, task_id=task_id))
            record = persistent_objectives.bind(home, board, key, task.id)
            notify = _notify(conn, home, source, profile, task.id)
            delivery = "Hermes notifications enabled." if notify else "Check /persistent status for updates."
            return (f"{_status(kb, home, board, task, record)} {delivery} Keep the Hermes gateway running. "
                    "Scratch files are deleted on completion.")
