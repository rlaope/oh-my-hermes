"""Read-only cron schedule and proactive-policy audit for ``omh cron audit`` and ``omh doctor``.

Reads ``config.yaml``, ``cron/jobs.json``, ``cron/suggestions.json``,
``cron/executions.db``, and ``<omh_home>/cron-allowlist.json`` strictly
read-only. Never creates, modifies, or deletes cron jobs or config files.
"""

from __future__ import annotations

from collections.abc import Mapping
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Final

from ..plugin_bundle.omh import cron_policy_gate, open_goals, runtime_paths
from ..plugin_bundle.omh.sqlite_readonly import connect_readonly

CRON_AUDIT_SCHEMA: Final[str] = "omh_cron_audit/v1"

_CONFIG_MAX_BYTES: Final[int] = 2 * 1024 * 1024
_JOBS_MAX_BYTES: Final[int] = 8 * 1024 * 1024
_SUGGESTIONS_MAX_BYTES: Final[int] = 2 * 1024 * 1024
_FAILING_STREAK_THRESHOLD: Final[int] = 2
_EXECUTIONS_LOOKBACK: Final[int] = 20

_PROACTIVE_OFF: Final[frozenset[str]] = frozenset({"off", "false", "0", "no"})
_PROACTIVE_ON: Final[frozenset[str]] = frozenset({"on", "true", "1", "yes"})
_FAILED_STATUSES: Final[frozenset[str]] = frozenset({"failed", "error"})
_CRON_NON_MAPPING_RE: Final[re.Pattern[str]] = re.compile(r"^cron\s*:\s*\S+", re.MULTILINE)


def _read_bounded_bytes(path: Path, max_bytes: int) -> tuple[bytes | None, bool, str]:
    try:
        if path.is_symlink():
            return None, True, "symlink_refused"
        if not path.exists():
            return None, False, ""
        with path.open("rb") as handle:
            raw = handle.read(max_bytes + 1)
    except OSError as exc:
        return None, True, f"{type(exc).__name__}: {exc}"
    if len(raw) > max_bytes:
        return None, True, "file_too_large"
    return raw, True, ""


def read_proactive_policy(hermes_home: Path) -> tuple[str, str]:
    """Read ``cron.proactive`` matching Hermes ``cron/suggestions.py:suggestion_policy()``.

    Returns ``(policy, error)`` where policy is ``"on"``, ``"off"``, or ``"unavailable"``.
    Unset defaults to ``"on"``.
    """
    cfg_path = Path(hermes_home) / "config.yaml"
    raw, present, err = _read_bounded_bytes(cfg_path, _CONFIG_MAX_BYTES)
    if not present:
        return "on", ""
    if err or raw is None:
        return "unavailable", f"config.yaml: {err}"
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        return "unavailable", f"config.yaml: {type(exc).__name__}: {exc}"

    # Detect non-mapping scalar `cron: ...` (excluding YAML comments).
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not line[0].isspace() and _CRON_NON_MAPPING_RE.match(line):
            after = line.split(":", 1)[1].strip()
            if after and not after.startswith("#") and after not in ("{}", "null", "~"):
                return "unavailable", "config.yaml: cron is not a mapping"

    try:
        value = runtime_paths.config_scalar_text(text, ("cron", "proactive"))
    except (ValueError, runtime_paths.RuntimeBindingError) as exc:
        return "unavailable", f"config.yaml: {exc}"
    if value is None:
        return "on", ""
    norm = value.strip().lower()
    if norm in _PROACTIVE_OFF:
        return "off", ""
    if norm in _PROACTIVE_ON:
        return "on", ""
    return "unavailable", f"config.yaml: unrecognized cron.proactive value {value!r}"


def _read_pending_suggestions(hermes_home: Path) -> tuple[list[dict[str, Any]], str]:
    path = Path(hermes_home) / "cron" / "suggestions.json"
    raw, present, err = _read_bounded_bytes(path, _SUGGESTIONS_MAX_BYTES)
    if not present:
        return [], ""
    if err or raw is None:
        return [], f"suggestions.json: {err}"
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        return [], f"suggestions.json: {type(exc).__name__}: {exc}"
    items: object
    if isinstance(data, Mapping) and isinstance(data.get("suggestions"), list):
        items = data["suggestions"]
    elif isinstance(data, list):
        items = data
    else:
        return [], "suggestions.json: invalid shape"

    pending: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        if str(item.get("status") or "").strip().lower() != "pending":
            continue
        pending.append(
            {
                "id": str(item.get("id") or "")[:64],
                "title": str(item.get("title") or "")[:120],
                "source": str(item.get("source") or "")[:32],
                "dedup_key": str(item.get("dedup_key") or "")[:120],
            }
        )
    return pending, ""


def _read_jobs(hermes_home: Path) -> tuple[list[dict[str, Any]], str]:
    path = Path(hermes_home) / "cron" / "jobs.json"
    raw, present, err = _read_bounded_bytes(path, _JOBS_MAX_BYTES)
    if not present:
        return [], ""
    if err or raw is None:
        return [], f"jobs.json: {err}"
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        return [], f"jobs.json: {type(exc).__name__}: {exc}"
    if isinstance(data, Mapping) and isinstance(data.get("jobs"), list):
        return [item for item in data["jobs"] if isinstance(item, dict)], ""
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)], ""
    return [], "jobs.json: invalid shape"


def _read_failure_streaks(hermes_home: Path, job_ids: list[str]) -> tuple[dict[str, int], str]:
    db_path = Path(hermes_home) / "cron" / "executions.db"
    if not job_ids or not db_path.exists():
        return {}, ""
    if db_path.is_symlink():
        return {}, "executions.db: symlink_refused"
    try:
        conn = connect_readonly(db_path, timeout=0.25, immutable=False)
    except sqlite3.Error as exc:
        return {}, f"executions.db: {type(exc).__name__}: {exc}"

    streaks: dict[str, int] = {}
    try:
        conn.execute("PRAGMA query_only=ON")
        cols = {row[1] for row in conn.execute("PRAGMA table_info(executions)").fetchall()}
        if not cols or not {"job_id", "status"}.issubset(cols):
            return {}, ""
        order = "claimed_at DESC, id DESC" if {"claimed_at", "id"}.issubset(cols) else "rowid DESC"
        for job_id in job_ids:
            rows = conn.execute(
                f"SELECT status FROM executions WHERE job_id = ? ORDER BY {order} LIMIT ?",
                (job_id, _EXECUTIONS_LOOKBACK),
            ).fetchall()
            streak = 0
            for (status_raw,) in rows:
                status = str(status_raw or "").strip().lower()
                if status in _FAILED_STATUSES:
                    streak += 1
                else:
                    break
            if streak > 0:
                streaks[job_id] = streak
        return streaks, ""
    except sqlite3.Error as exc:
        return {}, f"executions.db: {type(exc).__name__}: {exc}"
    finally:
        conn.close()


def _schedule_display(job: Mapping[str, Any]) -> str:
    display = job.get("schedule_display")
    if isinstance(display, str) and display.strip():
        return display.strip()[:80]
    sched = job.get("schedule")
    if isinstance(sched, Mapping):
        if isinstance(sched.get("display"), str) and sched["display"].strip():
            return sched["display"].strip()[:80]
        if isinstance(sched.get("expr"), str) and sched["expr"].strip():
            return sched["expr"].strip()[:80]
        if sched.get("kind") == "interval" and sched.get("minutes") is not None:
            return f"every {sched['minutes']}m"
        return str(sched.get("kind") or "")[:32]
    if isinstance(sched, str):
        return sched.strip()[:80]
    return ""


def cron_audit_payload(omh_home: Path, hermes_home: Path) -> dict[str, Any]:
    """Build the read-only ``omh_cron_audit/v1`` payload for one Hermes/OMH store pair."""
    omh_path = Path(omh_home)
    hermes_path = Path(hermes_home)
    errors: list[str] = []

    proactive_policy, proactive_err = read_proactive_policy(hermes_path)
    if proactive_err:
        errors.append(proactive_err)
    proactive_off = proactive_policy == "off"

    pending_items, suggestions_err = _read_pending_suggestions(hermes_path)
    if suggestions_err:
        errors.append(suggestions_err)

    allow_entries, allow_present, allow_err = cron_policy_gate.load_allowlist(omh_path)
    if allow_err:
        errors.append(f"cron-allowlist.json: {allow_err}")

    jobs, jobs_err = _read_jobs(hermes_path)
    if jobs_err:
        errors.append(jobs_err)

    enabled_jobs = [job for job in jobs if job.get("enabled", True) is not False and not job.get("paused", False)]
    enabled_ids = [str(job.get("id") or "").strip() for job in enabled_jobs if str(job.get("id") or "").strip()]
    streaks, db_err = _read_failure_streaks(hermes_path, enabled_ids)
    if db_err:
        errors.append(db_err)

    unallowlisted_unbounded_jobs: list[dict[str, Any]] = []
    failing_streak_jobs: list[dict[str, Any]] = []
    over_budget_frequency_jobs: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []

    if not proactive_off:
        findings.append(
            {
                "kind": "proactive_not_off",
                "severity": "warning",
                "detail": f"cron.proactive is {proactive_policy!r}; set `cron.proactive: off` to disable unsolicited suggestions.",
            }
        )

    if pending_items:
        findings.append(
            {
                "kind": "pending_suggestions",
                "severity": "warning",
                "count": len(pending_items),
                "detail": f"{len(pending_items)} pending cron suggestion(s) in cron/suggestions.json.",
            }
        )

    for job in enabled_jobs:
        jid = str(job.get("id") or "").strip()
        jname = str(job.get("name") or "").strip()
        is_script = bool(job.get("no_agent")) and bool(str(job.get("script") or "").strip())
        job_type = "script" if is_script else "agent"
        sched_disp = _schedule_display(job)
        parsed = cron_policy_gate.parse_schedule_spec(job.get("schedule"))

        raw_repeat = job.get("repeat")
        repeat_raw = raw_repeat.get("times") if isinstance(raw_repeat, Mapping) else raw_repeat
        repeat_times, _valid = cron_policy_gate.normalize_repeat_value(repeat_raw)

        allow_entry = cron_policy_gate.find_allowlist_entry(allow_entries, job_id=jid, name=jname)
        allow_unbounded = bool(allow_entry and allow_entry.allow_unbounded and allow_entry.max_repeat is None)

        # The explicit goals switch permits only OMH's own local half-hour script.
        if not allow_entry and open_goals.managed_job(hermes_path, job):
            allow_unbounded = open_goals.loop_opt_in(hermes_path, omh_path)

        is_recurring = parsed is None or parsed.kind != "once"
        if is_recurring and repeat_times is None and not allow_unbounded:
            row = {
                "id": jid,
                "name": jname,
                "type": job_type,
                "schedule": sched_disp,
                "repeat_times": None,
            }
            unallowlisted_unbounded_jobs.append(row)
            findings.append(
                {
                    "kind": "unallowlisted_unbounded",
                    "severity": "warning",
                    "job_id": jid,
                    "name": jname,
                    "detail": f"Enabled {job_type} job {jname or jid!r} has unbounded repeat.times and is not allowlisted.",
                }
            )

        streak = streaks.get(jid, 0)
        if streak >= _FAILING_STREAK_THRESHOLD:
            row = {
                "id": jid,
                "name": jname,
                "type": job_type,
                "schedule": sched_disp,
                "consecutive_errors": streak,
            }
            failing_streak_jobs.append(row)
            findings.append(
                {
                    "kind": "failing_streak",
                    "severity": "warning",
                    "job_id": jid,
                    "name": jname,
                    "consecutive_errors": streak,
                    "detail": f"Enabled {job_type} job {jname or jid!r} has {streak} consecutive failed runs.",
                }
            )

        if parsed is not None and parsed.kind != "once":
            budget = (
                cron_policy_gate.DEFAULT_MAX_SCRIPT_RUNS_PER_DAY
                if is_script
                else cron_policy_gate.DEFAULT_MAX_AGENT_RUNS_PER_DAY
            )
            if parsed.max_runs_per_day > budget:
                row = {
                    "id": jid,
                    "name": jname,
                    "type": job_type,
                    "schedule": sched_disp,
                    "estimated_runs_per_day": round(parsed.max_runs_per_day, 2),
                    "budget_runs_per_day": int(budget),
                    "min_interval_minutes": round(parsed.min_interval_minutes, 2)
                    if parsed.min_interval_minutes is not None
                    else None,
                }
                over_budget_frequency_jobs.append(row)
                findings.append(
                    {
                        "kind": "over_budget_frequency",
                        "severity": "warning",
                        "job_id": jid,
                        "name": jname,
                        "estimated_runs_per_day": row["estimated_runs_per_day"],
                        "budget_runs_per_day": int(budget),
                        "detail": (
                            f"Enabled {job_type} job {jname or jid!r} runs ~{row['estimated_runs_per_day']}/day "
                            f"(budget <= {int(budget)}/day)."
                        ),
                    }
                )

    ok = (
        proactive_off
        and len(pending_items) == 0
        and len(unallowlisted_unbounded_jobs) == 0
        and len(failing_streak_jobs) == 0
        and len(over_budget_frequency_jobs) == 0
        and not errors
    )

    return {
        "schema_version": CRON_AUDIT_SCHEMA,
        "read_only": True,
        "hermes_home": str(hermes_path),
        "omh_home": str(omh_path),
        "proactive_policy": proactive_policy,
        "proactive_off": proactive_off,
        "pending_suggestions": len(pending_items),
        "pending_suggestion_items": pending_items,
        "total_jobs": len(jobs),
        "enabled_jobs": len(enabled_jobs),
        "unallowlisted_unbounded": len(unallowlisted_unbounded_jobs),
        "unallowlisted_unbounded_jobs": unallowlisted_unbounded_jobs,
        "failing_streaks": len(failing_streak_jobs),
        "failing_streak_jobs": failing_streak_jobs,
        "over_budget_frequency": len(over_budget_frequency_jobs),
        "over_budget_frequency_jobs": over_budget_frequency_jobs,
        "allowlist": {
            "path": str(omh_path / cron_policy_gate.ALLOWLIST_FILENAME),
            "present": allow_present,
            "valid": not bool(allow_err),
            "count": len(allow_entries),
            "error": allow_err,
        },
        "findings": findings,
        "errors": errors,
        "ok": ok,
    }


def format_cron_audit_text(payload: Mapping[str, Any]) -> str:
    """Render a compact human-readable summary of ``omh cron audit``."""
    lines = [
        f"Cron audit ({'OK' if payload.get('ok') else 'FINDINGS'}):",
        f"  proactive policy: {payload.get('proactive_policy')} (proactive_off={payload.get('proactive_off')})",
        f"  pending suggestions: {payload.get('pending_suggestions', 0)}",
        f"  jobs: {payload.get('enabled_jobs', 0)} enabled / {payload.get('total_jobs', 0)} total",
        f"  unallowlisted unbounded: {payload.get('unallowlisted_unbounded', 0)}",
        f"  failing streaks (>=2): {payload.get('failing_streaks', 0)}",
        f"  over-budget frequency: {payload.get('over_budget_frequency', 0)}",
    ]
    for finding in payload.get("findings") or ():
        if isinstance(finding, Mapping) and finding.get("detail"):
            lines.append(f"  - [{finding.get('kind')}] {finding['detail']}")
    for err in payload.get("errors") or ():
        lines.append(f"  ! error: {err}")
    return "\n".join(lines)