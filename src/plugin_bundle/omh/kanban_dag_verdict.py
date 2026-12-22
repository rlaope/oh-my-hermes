"""Read-only Kanban-dispatch DAG verdict lookup for coordinating profiles.

Resolves an authorized Kanban board, task, and dispatch run under the caller's
Hermes root, locates the exact bound DAG run without reading worker
conversations or importing another profile's plugin code, and returns only run
identity, sanitized dispatch binding, derived state, goal verdict, and reason
codes. Messages, handoffs, prompts, session ids, and raw filesystem paths are
never exposed.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Final

from . import dag_run, runtime_paths
from .kanban_board_reader import (
    DEFAULT_BOARD,
    DEFAULT_PROFILE,
    conversation_session_ids,
    current_board,
    hermes_root,
    kanban_db_path,
)
from .kanban_dag_guard import dispatch_binding
from .sqlite_readonly import connect_readonly

KANBAN_DAG_VERDICT_SCHEMA: Final = "omh_kanban_dag_verdict/v1"
_BOARD_SLUG_RE: Final = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
_PROFILE_ID_RE: Final = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
_TASK_ID_RE: Final = re.compile(r"t_[0-9a-f]{8}\Z")
_DAG_RUN_ID_RE: Final = re.compile(r"[a-z0-9][a-z0-9-]{0,31}\Z")
_METADATA_MAX_BYTES: Final = 16_384


def _reject(
    error_code: str,
    reason_codes: list[str],
    *,
    board: str,
    task_id: str,
    kanban_run_id: int | None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": KANBAN_DAG_VERDICT_SCHEMA,
        "status": "rejected",
        "error_code": error_code,
        "reason_codes": list(reason_codes),
        "binding": {
            "board": board,
            "task_id": task_id,
            "kanban_run_id": kanban_run_id,
        },
        "claim_boundary": dag_run.VERDICT_CLAIM_BOUNDARY,
    }
    if extra:
        payload.update(extra)
    return payload


def _parse_kanban_run_id(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        text = value.strip()
        if text.isascii() and text.isdecimal():
            parsed = int(text)
            return parsed if parsed > 0 else None
    return None


def _parse_metadata(raw: object) -> dict[str, Any]:
    if not isinstance(raw, str) or not raw or len(raw) > _METADATA_MAX_BYTES:
        return {}
    try:
        parsed = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _worker_profile_home(root: Path, assignee: str) -> Path | None:
    name = assignee.strip().lower()
    if not name or name == DEFAULT_PROFILE:
        candidate = root
    elif _PROFILE_ID_RE.fullmatch(name):
        profiles = root / "profiles"
        if profiles.is_symlink():
            return None
        candidate = profiles / name
    else:
        return None
    if candidate.is_symlink() or not candidate.is_dir():
        return None
    return candidate


def _candidate_omh_homes(
    *,
    hermes_home: Path,
    omh_home: str | Path | None,
    worker_home: Path | None,
) -> list[Path]:
    candidates: list[Path] = []
    if worker_home is not None:
        configured = runtime_paths._standalone_configured_home(worker_home)
        if configured is not runtime_paths._MISSING:
            try:
                candidates.append(runtime_paths.expand_path(configured, hermes_home=worker_home, relative_to=worker_home))
            except (OSError, ValueError):
                pass
    try:
        resolved, _ = runtime_paths.resolve_homes(omh_home, hermes_home)
        candidates.append(resolved)
    except (OSError, ValueError):
        if omh_home is not None:
            try:
                candidates.append(runtime_paths.expand_path(omh_home, hermes_home=hermes_home))
            except (OSError, ValueError):
                pass
    deduped: list[Path] = []
    seen: set[str] = set()
    for store in candidates:
        if store.is_symlink() or not store.is_dir():
            continue
        key = os.path.realpath(store)
        if key not in seen:
            seen.add(key)
            deduped.append(store)
    return deduped


def _read_dispatch_row(
    db: Path,
    *,
    task_id: str,
    kanban_run_id: int,
) -> tuple[str | None, dict[str, Any] | None]:
    """Read only the task assignee and requested/latest run metadata from kanban.db."""
    try:
        conn = connect_readonly(db, timeout=0.25)
    except sqlite3.Error:
        return "board_unavailable", None
    try:
        task_cols = {str(row[1]) for row in conn.execute('PRAGMA table_info("tasks")')}
        run_cols = {str(row[1]) for row in conn.execute('PRAGMA table_info("task_runs")')}
        if not {"id", "assignee", "status"} <= task_cols or not {"id", "task_id"} <= run_cols:
            return "board_unavailable", None
        task_row = conn.execute(
            "SELECT id, assignee, status FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
        if task_row is None:
            return "unknown_task", None
        meta_col = "metadata" if "metadata" in run_cols else "NULL"
        order_col = "COALESCE(started_at, 0) DESC, id DESC" if "started_at" in run_cols else "id DESC"
        run_row = conn.execute(
            f"SELECT id, {meta_col} FROM task_runs WHERE task_id = ? AND id = ?",
            (task_id, kanban_run_id),
        ).fetchone()
        if run_row is None:
            return "unknown_kanban_run", None
        latest_row = conn.execute(
            f"SELECT id FROM task_runs WHERE task_id = ? ORDER BY {order_col} LIMIT 1",
            (task_id,),
        ).fetchone()
        latest_run_id = int(latest_row[0]) if latest_row is not None else kanban_run_id
        return None, {
            "assignee": str(task_row[1] or ""),
            "task_status": str(task_row[2] or ""),
            "metadata": _parse_metadata(run_row[1]),
            "latest_run_id": latest_run_id,
        }
    except sqlite3.Error:
        return "board_unavailable", None
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass


def lookup_kanban_dag_verdict(
    *,
    hermes_home: str | Path,
    omh_home: str | Path | None = None,
    board: str = "",
    task_id: str,
    kanban_run_id: str | int,
    dag_run_id: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """Look up the existing derived DAG state and goal verdict for one Kanban dispatch."""
    home = Path(hermes_home).expanduser()
    raw_board = str(board or "").strip()
    if raw_board:
        if raw_board != DEFAULT_BOARD and not _BOARD_SLUG_RE.fullmatch(raw_board):
            return _reject("unauthorized", ["invalid_board"], board="", task_id="", kanban_run_id=None)
        slug = raw_board
    else:
        slug = current_board(home)

    clean_task = str(task_id or "").strip()
    run_int = _parse_kanban_run_id(kanban_run_id)
    if not _TASK_ID_RE.fullmatch(clean_task):
        return _reject("unauthorized", ["invalid_task_id"], board=slug, task_id="", kanban_run_id=run_int)
    if run_int is None:
        return _reject("unauthorized", ["invalid_kanban_run_id"], board=slug, task_id=clean_task, kanban_run_id=None)

    clean_dag = str(dag_run_id or "").strip()
    if clean_dag and not _DAG_RUN_ID_RE.fullmatch(clean_dag):
        return _reject("unauthorized", ["invalid_dag_run_id"], board=slug, task_id=clean_task, kanban_run_id=run_int)

    db = kanban_db_path(home, slug)
    if db is None or not db.is_file():
        return _reject("unauthorized", ["board_unavailable"], board=slug, task_id=clean_task, kanban_run_id=run_int)

    err, row = _read_dispatch_row(db, task_id=clean_task, kanban_run_id=run_int)
    if err is not None or row is None:
        return _reject("unauthorized", [err or "board_unavailable"], board=slug, task_id=clean_task, kanban_run_id=run_int)

    if row["latest_run_id"] != run_int:
        return _reject("stale", ["superseded_kanban_run"], board=slug, task_id=clean_task, kanban_run_id=run_int)

    root = hermes_root(home)
    worker_home = _worker_profile_home(root, row["assignee"])
    stores = _candidate_omh_homes(hermes_home=home, omh_home=omh_home, worker_home=worker_home)

    expected_bindings = {
        dispatch_binding(board=slug, db=db, task_id=clean_task, kanban_run_id=run_int),
        dispatch_binding(board=slug, db=db.resolve(), task_id=clean_task, kanban_run_id=run_int),
    }

    worker_session = str(row["metadata"].get("worker_session_id") or "").strip()
    allowed_sessions: set[str] | None = None
    if worker_session:
        allowed_sessions = {worker_session}
        if worker_home is not None:
            allowed_sessions |= conversation_session_ids(worker_home, worker_session)

    matched: list[dict[str, Any]] = []
    seen_records: set[tuple[str, str, str]] = set()
    unauthorized_session_hit = False

    for store in stores:
        for record, path in dag_run.every_run(store):
            if record.get("kanban_dispatch") not in expected_bindings:
                continue
            run_name = str(record.get("run") or "")
            session_id = str(record.get("session_id") or "")
            if not run_name or not session_id or path.stem != run_name:
                continue
            if dag_run.session_dir(store, session_id) != path.parent:
                continue
            if clean_dag and run_name != clean_dag:
                continue
            if allowed_sessions is not None and session_id not in allowed_sessions:
                unauthorized_session_hit = True
                continue
            dedupe_key = (session_id, run_name, str(record.get("digest") or ""))
            if dedupe_key in seen_records:
                continue
            seen_records.add(dedupe_key)
            matched.append(record)

    active = [item for item in matched if item.get("cancelled_at") is None]
    cancelled = [item for item in matched if item.get("cancelled_at") is not None]

    if not active:
        if cancelled:
            return _reject("stale", ["dag_run_cancelled"], board=slug, task_id=clean_task, kanban_run_id=run_int)
        if unauthorized_session_hit:
            return _reject("unauthorized", ["session_mismatch"], board=slug, task_id=clean_task, kanban_run_id=run_int)
        return _reject("missing", ["dag_run_not_found"], board=slug, task_id=clean_task, kanban_run_id=run_int)

    if len(active) > 1:
        return _reject(
            "ambiguous",
            ["multiple_dag_runs"],
            board=slug,
            task_id=clean_task,
            kanban_run_id=run_int,
            extra={
                "match_count": len(active),
                "runs": sorted({str(item["run"]) for item in active}),
            },
        )

    record = active[0]
    ts = time.time() if now is None else float(now)
    # Post-run acceptance reads recorded settlements only; child activity cannot accept a node.
    derived = dag_run.derive(record, [], ts)
    state = dag_run.run_state(record, derived)
    verdict, reason_codes = dag_run.goal_verdict(record, derived)

    return {
        "schema_version": KANBAN_DAG_VERDICT_SCHEMA,
        "status": "ok",
        "run": str(record["run"]),
        "digest": str(record.get("digest") or ""),
        "binding": {
            "board": slug,
            "task_id": clean_task,
            "kanban_run_id": run_int,
            "dispatch_digest": str(record["kanban_dispatch"]),
        },
        "state": state,
        "verdict": verdict,
        "reason_codes": list(reason_codes),
        "claim_boundary": dag_run.VERDICT_CLAIM_BOUNDARY,
    }
