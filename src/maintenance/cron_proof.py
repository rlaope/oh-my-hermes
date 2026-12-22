"""`omh hermes cron-proof`: read-only multi-profile Hermes cron proof (`omh_cron_proof/v1`).

Discovers `default` and `profiles/*` under the resolved Hermes root, joins
`cron/jobs.json`, `cron/executions.db` (newest 10 executions per job plus
`cron_incidents`), optional `cron/deliveries.db` (missing = empty queue), and
bounded `cron/output/<job_id>/monitor_last_output.txt` (<=16 KiB) to detect
tick-2+ silent-green failures.

Read-only and deterministic:
- Never passes `immutable=1` to `connect_readonly` on live Hermes DBs.
- Probes `PRAGMA table_info(...)` before selecting columns so older schemas
  degrade cleanly without `OperationalError`.
- Guards `is_symlink()` on every profile dir, `cron/`, `output/`, DBs,
  `jobs.json`, and sidecar files (`-wal`, `-shm`, `-journal`,
  `monitor_last_output.txt`).
- Never reads `.env` or token files; scrubs secrets and control characters.
- Enforces `< 1 MiB` serialized payload via `_fit()`.
- Zero subprocess or network imports; narrow exceptions only.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Final

from ..install.skill_registration import hermes_profile_dirs
from ..plugin_bundle.omh.sqlite_readonly import connect_readonly
from .gateway_health import DEFAULT_PROFILE, hermes_root
from .hermes_gateway_formats import bounded_reason, iso_utc, strip_controls

CRON_PROOF_SCHEMA: Final = "omh_cron_proof/v1"
OUTPUT_MAX: Final = 1 << 20  # 1 MiB
MONITOR_OUTPUT_MAX_BYTES: Final = 16 << 10  # 16 KiB
JOBS_JSON_MAX_BYTES: Final = 8 << 20  # 8 MiB
EXECUTIONS_PER_JOB: Final = 10
INCIDENTS_PER_JOB: Final = 10
REASON_CHARS: Final = 300
NAME_CHARS: Final = 120

PROFILE_STATES: Final = ("ok", "no_ledger", "needs_hermes", "unreadable", "refused")
HEALTH_STATES: Final = (
    "healthy_quiet",
    "retrying_transient",
    "needs_action",
    "paused",
    "never_ran",
    "unreadable",
)

_JOB_ID_RE: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_MONITOR_ERROR_RE: Final = re.compile(r"^error reason=([a-z_]{1,40})(?:\s|$)")
_MONITOR_STOP_WATCH_RE: Final = re.compile(r"^next=stop_watch reason=([a-z_]{1,40})(?:\s|$)")
# The reasons pr_watch.py stops a watch on its own (`stop_watch` for a merged or closed PR, or the deadline): the
# watch ended, it did not fail. `state_unreadable` (and any other reason) stays a silent failure. Same set as the
# omher bridge's WATCH_ENDED.
_WATCH_ENDED_REASONS: Final = frozenset({"merged", "closed", "deadline"})

_EXECUTION_COLS: Final = (
    "id",
    "job_id",
    "source",
    "status",
    "handoff_pending",
    "claimed_at",
    "started_at",
    "finished_at",
    "error",
    "delivery_outcome",
    "scheduled_instant",
    "progress_at",
)
_INCIDENT_COLS: Final = (
    "id",
    "job_id",
    "error_sig",
    "state",
    "failure_type",
    "first_seen_at",
    "last_seen_at",
    "acked_at",
    "alerted_at",
    "closed_at",
    "error",
)
_DELIVERY_COLS: Final = ("execution_id", "for_failure", "status", "created_at", "finished_at", "error")
_TOMBSTONE_COLS: Final = ("execution_id", "terminal_status", "finished_at")

_SIDECAR_SUFFIXES: Final = ("-wal", "-shm", "-journal")
_OPEN_INCIDENT_STATES: Final = frozenset({"detected", "alerted", "open", "escalated", "reopened"})
_TRANSIENT_FAILURE_TYPES: Final = frozenset({"transient", "rate_limit", "timeout", "network"})
_PROOF_BOUNDARY: Final = {
    "read_only": True,
    "local_ledger_only": True,
    "missing_row_meaning": "no_recorded_execution_not_proof_of_non_execution",
    "execution_separate_from_delivery": True,
}


def _has_symlink(path: Path) -> bool:
    try:
        return path.is_symlink()
    except OSError:
        return False


def _db_or_sidecar_is_symlink(db_path: Path) -> bool:
    if _has_symlink(db_path):
        return True
    return any(_has_symlink(Path(f"{db_path}{suffix}")) for suffix in _SIDECAR_SUFFIXES)


def _valid_job_id(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    if value in (".", "..") or not _JOB_ID_RE.fullmatch(value):
        return ""
    return value


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {str(row[1]) for row in rows if len(row) > 1}


def _bounded_text(value: Any, limit: int = REASON_CHARS) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return bounded_reason(text, limit) if text else ""


def _clean_name(value: Any, limit: int = NAME_CHARS) -> str:
    if value is None:
        return ""
    return strip_controls(str(value))[:limit]


def _schedule_display(job: dict[str, Any]) -> str:
    disp = job.get("schedule_display")
    if isinstance(disp, str) and disp.strip():
        return _clean_name(disp, 80)
    sched = job.get("schedule")
    if isinstance(sched, dict):
        for key in ("display", "expr", "kind"):
            val = sched.get(key)
            if isinstance(val, str) and val.strip():
                return _clean_name(val, 80)
    elif isinstance(sched, str) and sched.strip():
        return _clean_name(sched, 80)
    return ""


def _read_jobs_json(jobs_path: Path) -> tuple[list[dict[str, Any]], str]:
    try:
        with jobs_path.open("rb") as handle:
            raw = handle.read(JOBS_JSON_MAX_BYTES + 1)
    except OSError as exc:
        return [], _bounded_text(f"{type(exc).__name__}: {exc}")
    if len(raw) > JOBS_JSON_MAX_BYTES:
        return [], "jobs_json_too_large"
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        return [], _bounded_text(f"{type(exc).__name__}: {exc}")
    if not isinstance(data, dict) or not isinstance(data.get("jobs", []), list):
        return [], "invalid_jobs_json_shape"
    jobs = [item for item in data.get("jobs", []) if isinstance(item, dict)]
    return jobs, ""


def _read_executions_db(
    db_path: Path,
    job_ids: list[str],
) -> tuple[str, str, dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    """Return (status, error, executions_by_job, incidents_by_job)."""
    executions_by_job: dict[str, list[dict[str, Any]]] = {}
    incidents_by_job: dict[str, list[dict[str, Any]]] = {}
    try:
        conn = connect_readonly(db_path, timeout=0.25, immutable=False)
    except sqlite3.Error as exc:
        return "unreadable", _bounded_text(f"{type(exc).__name__}: {exc}"), executions_by_job, incidents_by_job

    try:
        conn.execute("PRAGMA query_only=ON")
        exec_cols = _table_columns(conn, "executions")
        if not exec_cols or not {"id", "job_id", "status"}.issubset(exec_cols):
            return "needs_hermes", "missing_executions_schema", executions_by_job, incidents_by_job

        selected_exec_cols = [col for col in _EXECUTION_COLS if col in exec_cols]
        order_clause = "claimed_at DESC, id DESC" if "claimed_at" in exec_cols else "rowid DESC"
        cols_sql = ", ".join(selected_exec_cols)

        for job_id in job_ids:
            rows = conn.execute(
                f"SELECT {cols_sql} FROM executions WHERE job_id = ? ORDER BY {order_clause} LIMIT ?",
                (job_id, EXECUTIONS_PER_JOB),
            ).fetchall()
            if rows:
                executions_by_job[job_id] = [
                    _format_execution(dict(zip(selected_exec_cols, row, strict=True)))
                    for row in rows
                ]

        inc_cols = _table_columns(conn, "cron_incidents")
        if inc_cols and {"id", "job_id", "state"}.issubset(inc_cols):
            selected_inc_cols = [col for col in _INCIDENT_COLS if col in inc_cols]
            inc_order = "last_seen_at DESC, id DESC" if "last_seen_at" in inc_cols else "rowid DESC"
            inc_sql = ", ".join(selected_inc_cols)
            for job_id in job_ids:
                rows = conn.execute(
                    f"SELECT {inc_sql} FROM cron_incidents WHERE job_id = ? ORDER BY {inc_order} LIMIT ?",
                    (job_id, INCIDENTS_PER_JOB),
                ).fetchall()
                if rows:
                    incidents_by_job[job_id] = [
                        _format_incident(dict(zip(selected_inc_cols, row, strict=True)))
                        for row in rows
                    ]
        return "ok", "", executions_by_job, incidents_by_job
    except sqlite3.Error as exc:
        return "unreadable", _bounded_text(f"{type(exc).__name__}: {exc}"), {}, {}
    finally:
        conn.close()


def _format_execution(raw: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": _clean_name(raw.get("id"), 64),
        "status": _clean_name(raw.get("status"), 32).lower() or "unknown",
    }
    for key in ("source", "claimed_at", "started_at", "finished_at", "delivery_outcome", "scheduled_instant", "progress_at"):
        if key in raw and raw[key] is not None:
            out[key] = _clean_name(raw[key], 64)
    if "handoff_pending" in raw:
        out["handoff_pending"] = bool(raw["handoff_pending"])
    if raw.get("error"):
        out["error"] = _bounded_text(raw["error"], REASON_CHARS)
    return out


def _format_incident(raw: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": _clean_name(raw.get("id"), 64),
        "state": _clean_name(raw.get("state"), 32).lower() or "unknown",
        "failure_type": _clean_name(raw.get("failure_type"), 32).lower() or "unknown",
    }
    for key in ("error_sig", "first_seen_at", "last_seen_at", "acked_at", "alerted_at", "closed_at"):
        if key in raw and raw[key] is not None:
            out[key] = _clean_name(raw[key], 64)
    if raw.get("error"):
        out["error"] = _bounded_text(raw["error"], REASON_CHARS)
    return out


def _read_deliveries_db(
    db_path: Path,
) -> tuple[str, str, dict[str, int], dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Return (status, error, queue_counts, deliveries_by_exec, tombstones_by_exec)."""
    queue_counts = {"pending": 0, "delivering": 0, "failed": 0, "unknown": 0}
    deliveries_by_exec: dict[str, dict[str, Any]] = {}
    tombstones_by_exec: dict[str, dict[str, Any]] = {}

    if not db_path.exists():
        return "ok", "", queue_counts, deliveries_by_exec, tombstones_by_exec

    try:
        conn = connect_readonly(db_path, timeout=0.25, immutable=False)
    except sqlite3.Error as exc:
        return "unreadable", _bounded_text(f"deliveries_db: {type(exc).__name__}: {exc}"), queue_counts, {}, {}

    try:
        conn.execute("PRAGMA query_only=ON")
        deliv_cols = _table_columns(conn, "deliveries")
        if deliv_cols and {"execution_id", "status"}.issubset(deliv_cols):
            selected = [col for col in _DELIVERY_COLS if col in deliv_cols]
            sql = ", ".join(selected)
            for row in conn.execute(f"SELECT {sql} FROM deliveries").fetchall():
                item = dict(zip(selected, row, strict=True))
                exec_id = _clean_name(item.get("execution_id"), 64)
                status = _clean_name(item.get("status"), 32).lower() or "unknown"
                if status in queue_counts:
                    queue_counts[status] += 1
                if exec_id:
                    formatted: dict[str, Any] = {"status": status}
                    if item.get("error"):
                        formatted["error"] = _bounded_text(item["error"], REASON_CHARS)
                    if item.get("finished_at"):
                        formatted["finished_at"] = _clean_name(item["finished_at"], 64)
                    deliveries_by_exec[exec_id] = formatted

        tomb_cols = _table_columns(conn, "delivery_tombstones")
        if tomb_cols and {"execution_id", "terminal_status"}.issubset(tomb_cols):
            selected_t = [col for col in _TOMBSTONE_COLS if col in tomb_cols]
            sql_t = ", ".join(selected_t)
            for row in conn.execute(f"SELECT {sql_t} FROM delivery_tombstones").fetchall():
                item = dict(zip(selected_t, row, strict=True))
                exec_id = _clean_name(item.get("execution_id"), 64)
                if exec_id:
                    tombstones_by_exec[exec_id] = {
                        "status": _clean_name(item.get("terminal_status"), 32).lower() or "unknown",
                        "finished_at": _clean_name(item.get("finished_at"), 64),
                    }
        return "ok", "", queue_counts, deliveries_by_exec, tombstones_by_exec
    except sqlite3.Error as exc:
        return "unreadable", _bounded_text(f"deliveries_db: {type(exc).__name__}: {exc}"), queue_counts, {}, {}
    finally:
        conn.close()


def _read_monitor_signal(output_dir: Path, job_id: str) -> dict[str, Any] | None:
    if not output_dir.exists():
        return None
    job_dir = output_dir / job_id
    if _has_symlink(job_dir):
        return {"kind": "refused", "reason": "symlink", "silent_green": False}
    out_file = job_dir / "monitor_last_output.txt"
    if _has_symlink(out_file):
        return {"kind": "refused", "reason": "symlink", "silent_green": False}
    try:
        if not out_file.is_file():
            return None
        with out_file.open("rb") as handle:
            raw = handle.read(MONITOR_OUTPUT_MAX_BYTES)
        text = raw.decode("utf-8", errors="replace")
    except (OSError, UnicodeDecodeError):
        return {"kind": "unreadable", "reason": "read_error", "silent_green": False}

    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r")
        err_match = _MONITOR_ERROR_RE.match(line)
        if err_match:
            return {"kind": "error", "reason": err_match.group(1), "silent_green": True}
        stop_match = _MONITOR_STOP_WATCH_RE.match(line)
        if stop_match:
            reason = stop_match.group(1)
            return {"kind": "stop_watch", "reason": reason, "silent_green": reason not in _WATCH_ENDED_REASONS}
    return None


def _resolve_delivery_state(
    job: dict[str, Any],
    newest_exec: dict[str, Any] | None,
    deliveries_by_exec: dict[str, dict[str, Any]],
    tombstones_by_exec: dict[str, dict[str, Any]],
) -> str:
    if newest_exec is not None:
        exec_id = newest_exec.get("id", "")
        if exec_id and exec_id in deliveries_by_exec:
            return str(deliveries_by_exec[exec_id]["status"])
        if exec_id and exec_id in tombstones_by_exec:
            return str(tombstones_by_exec[exec_id]["status"])
        if newest_exec.get("delivery_outcome"):
            return str(newest_exec["delivery_outcome"])
    if job.get("last_delivery_error"):
        return "failed"
    if job.get("last_delivery_queued"):
        return "pending"
    if job.get("last_delivery_unverified"):
        return "unknown"
    return "none"


def _extract_retry_pending(job: dict[str, Any]) -> dict[str, Any] | None:
    raw = job.get("unreachable_retry")
    if not isinstance(raw, dict):
        return None
    at = _clean_name(raw.get("at") or "", 64)
    cause = _clean_name(raw.get("cause") or "", 40).lower()
    attempt_raw = raw.get("attempt")
    attempt = attempt_raw if isinstance(attempt_raw, int) and not isinstance(attempt_raw, bool) and attempt_raw >= 0 else 0
    if not at and not cause and attempt == 0:
        return None
    return {"attempt": attempt, "at": at, "cause": cause}


def _classify_health_state(
    job: dict[str, Any],
    executions: list[dict[str, Any]],
    incidents: list[dict[str, Any]],
    monitor_signal: dict[str, Any] | None,
    delivery_state: str,
    retry_pending: dict[str, Any] | None = None,
) -> str:
    if monitor_signal is not None and monitor_signal.get("kind") in ("refused", "unreadable"):
        return "unreadable"

    enabled = job.get("enabled", True)
    job_state_word = str(job.get("state") or "").strip().lower()
    if enabled is False or job.get("paused_at") or job.get("paused_reason") or job_state_word == "paused":
        return "paused"

    if monitor_signal is not None and monitor_signal.get("silent_green"):
        return "needs_action"

    if retry_pending is not None and retry_pending.get("at"):
        return "retrying_transient"

    open_incidents = [
        inc for inc in incidents
        if not inc.get("closed_at") and inc.get("state") in _OPEN_INCIDENT_STATES
    ]
    non_transient_open = [
        inc for inc in open_incidents
        if inc.get("failure_type") not in _TRANSIENT_FAILURE_TYPES
    ]
    if non_transient_open:
        return "needs_action"

    last_status = str(job.get("last_status") or "").strip().lower()
    failure_streak = int(job.get("failure_streak") or 0) if isinstance(job.get("failure_streak"), int) else 0
    newest_status = executions[0]["status"] if executions else ""
    next_run_at = str(job.get("next_run_at") or "").strip()
    last_run_at = str(job.get("last_run_at") or "").strip()

    transient_open = [
        inc for inc in open_incidents
        if inc.get("failure_type") in _TRANSIENT_FAILURE_TYPES
    ]
    if transient_open:
        return "retrying_transient"

    if last_status in ("error", "failed", "retrying") or newest_status in ("failed", "missed"):
        if 0 < failure_streak < 3 and next_run_at:
            return "retrying_transient"
        if last_status == "retrying" and next_run_at:
            return "retrying_transient"
        return "needs_action"

    if delivery_state == "failed":
        return "needs_action"
    if delivery_state in ("pending", "delivering") and job.get("last_delivery_error"):
        return "retrying_transient"

    if not executions and not last_run_at and not last_status:
        return "never_ran"

    return "healthy_quiet"


def _build_job_record(
    job: dict[str, Any],
    job_id: str,
    executions: list[dict[str, Any]],
    incidents: list[dict[str, Any]],
    deliveries_by_exec: dict[str, dict[str, Any]],
    tombstones_by_exec: dict[str, dict[str, Any]],
    output_dir: Path,
) -> dict[str, Any]:
    newest_exec = executions[0] if executions else None
    execution_state = newest_exec["status"] if newest_exec is not None else "no_recorded_execution"
    delivery_state = _resolve_delivery_state(job, newest_exec, deliveries_by_exec, tombstones_by_exec)
    monitor_signal = _read_monitor_signal(output_dir, job_id)
    retry_pending = _extract_retry_pending(job)
    health_state = _classify_health_state(job, executions, incidents, monitor_signal, delivery_state, retry_pending)

    return {
        "id": job_id,
        "name": _clean_name(job.get("name") or job_id, NAME_CHARS),
        "enabled": bool(job.get("enabled", True)),
        "schedule": _schedule_display(job),
        "deliver": _clean_name(job.get("deliver") or "", NAME_CHARS),
        "monitor_script": _clean_name(job.get("monitor_script") or "", NAME_CHARS),
        "health_state": health_state,
        "execution_state": execution_state,
        "delivery_state": delivery_state,
        "last_status": _clean_name(job.get("last_status") or "", 32).lower(),
        "last_run_at": _clean_name(job.get("last_run_at") or "", 64),
        "next_run_at": _clean_name(job.get("next_run_at") or "", 64),
        "failure_streak": int(job.get("failure_streak") or 0) if isinstance(job.get("failure_streak"), int) else 0,
        "last_error": _bounded_text(job.get("last_error") or job.get("last_fire_error") or job.get("last_failure")),
        "last_delivery_error": _bounded_text(job.get("last_delivery_error")),
        "paused_at": _clean_name(job.get("paused_at") or "", 64),
        "paused_reason": _bounded_text(job.get("paused_reason")),
        "retry_pending": retry_pending,
        "monitor_signal": monitor_signal,
        "executions": executions,
        "incidents": incidents,
    }


def _inspect_profile(profile_name: str, profile_home: Path, *, home_may_be_link: bool = False) -> dict[str, Any]:
    empty_queue = {"pending": 0, "delivering": 0, "failed": 0, "unknown": 0}
    base: dict[str, Any] = {
        "profile": profile_name,
        "home": str(profile_home),
        "state": "no_ledger",
        "error": "",
        "deliveries_present": False,
        "deliveries_queue": empty_queue,
        "jobs": [],
    }

    # The Hermes root itself is the user's chosen home (a dotfiles `~/.hermes`
    # link is common); only a link under `profiles/` escapes the tree.
    if not home_may_be_link and _has_symlink(profile_home):
        base["state"] = "refused"
        base["error"] = "profile_dir_symlink"
        return base

    cron_dir = profile_home / "cron"
    if _has_symlink(cron_dir):
        base["state"] = "refused"
        base["error"] = "cron_dir_symlink"
        return base

    jobs_path = cron_dir / "jobs.json"
    executions_db = cron_dir / "executions.db"
    deliveries_db = cron_dir / "deliveries.db"
    output_dir = cron_dir / "output"

    if (
        _has_symlink(jobs_path)
        or _has_symlink(output_dir)
        or _db_or_sidecar_is_symlink(executions_db)
        or _db_or_sidecar_is_symlink(deliveries_db)
    ):
        base["state"] = "refused"
        base["error"] = "cron_artifact_symlink"
        return base

    if not cron_dir.exists() or (not jobs_path.exists() and not executions_db.exists()):
        return base

    raw_jobs: list[dict[str, Any]] = []
    if jobs_path.exists():
        raw_jobs, jobs_err = _read_jobs_json(jobs_path)
        if jobs_err:
            base["state"] = "unreadable"
            base["error"] = jobs_err
            return base

    valid_jobs: list[tuple[str, dict[str, Any]]] = []
    for job in raw_jobs:
        jid = _valid_job_id(job.get("id"))
        if jid:
            valid_jobs.append((jid, job))
    job_ids = [jid for jid, _ in valid_jobs]

    if not executions_db.exists():
        base["state"] = "needs_hermes"
        base["error"] = "missing_executions_db"
        base["jobs"] = [
            _build_job_record(job, jid, [], [], {}, {}, output_dir)
            for jid, job in valid_jobs
        ]
        return base

    exec_status, exec_err, executions_by_job, incidents_by_job = _read_executions_db(executions_db, job_ids)
    if exec_status != "ok":
        base["state"] = exec_status
        base["error"] = exec_err
        return base

    deliv_status, deliv_err, queue_counts, deliveries_by_exec, tombstones_by_exec = _read_deliveries_db(deliveries_db)
    base["deliveries_present"] = deliveries_db.exists()
    base["deliveries_queue"] = queue_counts
    if deliv_status != "ok":
        base["state"] = deliv_status
        base["error"] = deliv_err
        return base

    base["state"] = "ok"
    base["jobs"] = [
        _build_job_record(
            job,
            jid,
            executions_by_job.get(jid, []),
            incidents_by_job.get(jid, []),
            deliveries_by_exec,
            tombstones_by_exec,
            output_dir,
        )
        for jid, job in valid_jobs
    ]
    return base


def _aggregate_counts(profiles: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {
        "profiles": len(profiles),
        "jobs": 0,
        "healthy_quiet": 0,
        "retrying_transient": 0,
        "needs_action": 0,
        "paused": 0,
        "never_ran": 0,
        "unreadable": 0,
        "open_incidents": 0,
        "pending_deliveries": 0,
    }
    for prof in profiles:
        queue = prof.get("deliveries_queue") or {}
        counts["pending_deliveries"] += int(queue.get("pending", 0)) + int(queue.get("delivering", 0))
        for job in prof.get("jobs", []):
            counts["jobs"] += 1
            hs = job.get("health_state", "")
            if hs in counts:
                counts[hs] += 1
            for inc in job.get("incidents", []):
                if not inc.get("closed_at") and inc.get("state") in _OPEN_INCIDENT_STATES:
                    counts["open_incidents"] += 1
    return counts


def _overall_state(profiles: list[dict[str, Any]]) -> str:
    states = {prof.get("state", "no_ledger") for prof in profiles}
    if "ok" in states:
        return "ok"
    for candidate in ("refused", "unreadable", "needs_hermes", "no_ledger"):
        if candidate in states:
            return candidate
    return "no_ledger"


def _serialized_size(payload: dict[str, Any]) -> int:
    return len(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _item_size(item: Any) -> int:
    # One list element plus its separating comma in the compact encoding.
    return len(json.dumps(item, sort_keys=True, separators=(",", ":")).encode("utf-8")) + 1


def _fit(payload: dict[str, Any]) -> dict[str, Any]:
    """Enforce serialized payload < OUTPUT_MAX (1 MiB) by trimming oldest executions first.

    The whole payload is serialized once per pass, not once per trimmed row:
    each pass drops rows by their own encoded size until the measured excess
    is covered, then re-measures. A fleet of hundreds of jobs therefore fits in
    a few passes instead of thousands of full re-encodings.
    """
    payload["counts"] = _aggregate_counts(payload["profiles"])
    while (size := _serialized_size(payload)) >= OUTPUT_MAX:
        excess = size - OUTPUT_MAX + 1
        if _trim_bytes(payload, excess):
            payload["truncated"] = True
            payload["counts"] = _aggregate_counts(payload["profiles"])
            continue
        break
    payload["counts"] = _aggregate_counts(payload["profiles"])
    return payload


def _trim_bytes(payload: dict[str, Any], excess: int) -> bool:
    """Drop rows in the original priority order until about `excess` bytes are gone."""
    removed = 0
    trimmed = False
    while removed < excess:
        size = _trim_one(payload)
        if size is None:
            break
        removed += size
        trimmed = True
    return trimmed


def _trim_one(payload: dict[str, Any]) -> int | None:
    """Drop one row (oldest execution, then oldest incident, then a job); return its encoded size."""
    for key in ("executions", "incidents"):
        best_job: dict[str, Any] | None = None
        best_len = 0
        for prof in payload["profiles"]:
            for job in prof["jobs"]:
                if len(job[key]) > best_len:
                    best_len = len(job[key])
                    best_job = job
        if best_job is not None:
            return _item_size(best_job[key].pop())
    best_prof: dict[str, Any] | None = None
    best_jlen = 0
    for prof in payload["profiles"]:
        if len(prof["jobs"]) > best_jlen:
            best_jlen = len(prof["jobs"])
            best_prof = prof
    if best_prof is not None:
        return _item_size(best_prof["jobs"].pop())
    return None


def cron_proof_payload(hermes_home: Path, *, now: float | None = None) -> dict[str, Any]:
    """Read-only multi-profile Hermes cron proof payload (`omh_cron_proof/v1`)."""
    root = hermes_root(hermes_home)
    now_ts = time.time() if now is None else now
    profiles = [
        _inspect_profile(DEFAULT_PROFILE, root, home_may_be_link=True),
        *(_inspect_profile(name, home) for name, home in hermes_profile_dirs(root)),
    ]
    payload: dict[str, Any] = {
        "schema_version": CRON_PROOF_SCHEMA,
        "hermes_root": str(root),
        "generated_at": iso_utc(now_ts),
        "state": _overall_state(profiles),
        "truncated": False,
        "proof_boundary": dict(_PROOF_BOUNDARY),
        "counts": _aggregate_counts(profiles),
        "profiles": profiles,
    }
    return _fit(payload)
