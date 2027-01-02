"""Pause endless jobs nobody allowlisted, however they were made (CLI and API skip the tool gate).

Runs from `pre_llm_call`; no job or watcher of its own. A pause is Hermes' own, so resume undoes it, and a job
swept once is never paused again: the person's resume wins. With no valid allowlist it does nothing.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any

from . import cron_policy_gate, open_goals
from .memory_state_files import state_file_lock, write_text_atomic

STATE_FILE = "cron-swept.json"
REASON = "OMH: endless recurring job, not in cron-allowlist.json"
_UNATTENDED = frozenset({"cron", "kanban", "subagent", "webhook", "api_server", "a2a", "acp"})


def _endless(job: dict[str, Any]) -> bool:
    schedule = job.get("schedule")
    times, valid = cron_policy_gate._stored_repeat_times(job)  # Hermes reads times <= 0 as unlimited
    return (job.get("enabled") is True and job.get("state") != "paused"
            and isinstance(schedule, dict) and schedule.get("kind") in ("cron", "interval")
            and valid and times is None)


def _read(path: Path) -> dict[str, Any]:
    state = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return {k: v for k, v in state.items() if isinstance(v, dict)} if isinstance(state, dict) else {}


def _row_state(row: dict[str, Any]) -> str:
    return str(row.get("state") or "paused")


def _key(home: str, job_id: str) -> str:
    return json.dumps([home, job_id], separators=(",", ":"))


def _scope(hermes_home: str | Path) -> str:
    return str(Path(hermes_home).resolve())


def sweep(omh_home: Path, cron_jobs: Any, hermes_home: Path) -> list[str]:
    """Pause what is new and return its ids."""
    path = Path(omh_home) / STATE_FILE
    paused: list[str] = []
    home = _scope(hermes_home)  # profiles may share one OMH home, each with its own cron store
    # Hermes' own store lock (reentrant), so no edit lands between the check and the pause.
    store_lock = getattr(cron_jobs, "_jobs_lock", contextlib.nullcontext)
    with state_file_lock(path), store_lock():
        entries, present, error = cron_policy_gate.load_allowlist(omh_home)  # read under the lock
        if not present or error:
            return []
        swept = _read(path)
        jobs = list(cron_jobs.load_jobs())
        reconciled = False
        for job in jobs:
            job_id = str(job.get("id") or "")
            if not job_id:
                continue
            key = _key(home, job_id)
            paused_here = job.get("state") == "paused" and job.get("paused_reason") == REASON
            legacy = swept.get(job_id)
            if legacy is not None and (legacy.get("home") == home or ("home" not in legacy and paused_here)):
                swept.setdefault(key, {**legacy, "home": home, "job_id": job_id})
                del swept[job_id]
                reconciled = True
            row = swept.get(key)
            if row is not None and _row_state(row) == "pausing":
                # A crash before confirmation is ambiguous once the job is active again. A resume wins:
                # never retry that mutation and never report it unless Hermes still shows our pause.
                row["state"] = "paused" if paused_here else "unconfirmed"
                reconciled = True
        if reconciled:
            write_text_atomic(path, json.dumps(swept, indent=1))

        for job in jobs:
            job_id, name = str(job.get("id") or ""), str(job.get("name") or "")
            key = _key(home, job_id)
            entry = cron_policy_gate.find_allowlist_entry(entries, job_id=job_id, name=name)
            if (not job_id or key in swept or not _endless(job) or open_goals.managed_job(Path(hermes_home), job)
                    or (entry is not None and entry.allow_unbounded and entry.max_repeat is None)):
                continue
            # Two-phase ledger: mark "pausing" first (hidden from report()), confirm "paused" after pause_job.
            row = {"name": name, "state": "pausing", "told": False, "home": home, "job_id": job_id}
            swept[key] = row
            write_text_atomic(path, json.dumps(swept, indent=1))
            if not cron_jobs.pause_job(job_id, reason=REASON):
                del swept[key]
                write_text_atomic(path, json.dumps(swept, indent=1))
                continue
            row["state"] = "paused"
            write_text_atomic(path, json.dumps(swept, indent=1))
            paused.append(job_id)
    return paused


def on_turn(omh_home: str | Path, hermes_home: str | Path) -> None:
    try:
        from cron import jobs as cron_jobs  # only inside Hermes

        with cron_jobs.use_cron_store(hermes_home):
            sweep(Path(omh_home), cron_jobs, Path(hermes_home))
    except (ImportError, KeyError, OSError, RuntimeError, TypeError, ValueError):
        return


def report(omh_home: str | Path, platform: object, hermes_home: str | Path | None = None) -> str:
    """The line an attended reply carries once for pauses not yet told, else ""."""
    if str(platform or "") in _UNATTENDED:
        return ""
    path = Path(omh_home) / STATE_FILE
    if not path.is_file():
        return ""
    try:
        with state_file_lock(path):
            swept = _read(path)
            mine = _scope(hermes_home if hermes_home is not None else omh_home)
            news = [row for row in swept.values() if row.get("home") == mine and row.get("job_id")
                    and _row_state(row) == "paused" and not row.get("told")]
            if not news:
                return ""
            listed = "; ".join(f"{row['name']} ({row['job_id']})" for row in news)
            for row in news:
                row["told"] = True
            write_text_atomic(path, json.dumps(swept, indent=1))
    except (KeyError, OSError, RuntimeError, TypeError, ValueError):
        return ""
    return f"[OMH cron] Paused, endless and not allowlisted: {listed}. Undo: `hermes cron resume <id>`."
