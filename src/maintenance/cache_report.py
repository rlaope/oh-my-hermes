"""Prompt-cache report over a Hermes profile's ``state.db`` and OMH cache-break log, opened read-only.

``omh cache`` answers why a profile's prompt cache goes cold for both interactive
(human-paced) sessions and cron jobs: how much of each source's and each
interactive model/provider's input came from cache, how long people pause between
messages, which observed interactive cache breaks were expected vs avoidable, and,
per cron job, where its cache writes came from. Nothing here sends a model request
or writes anything; ``state.db`` is opened with ``mode=ro`` and every column is
probed before it is read, like ``delegation_graph``'s usage reader.

The cron write split classifies each model run's write against an estimate of
the job's stable prefix, ``P`` = the smallest write any of the job's model runs
made in the window (a run writes at least its prefix when the cache is cold):

- cold: ``min(write, P)`` of a run that starts more than an hour after the
  job's previous model run (or is its first in the window). The 1h cache tier
  has expired by then, so this write is unavoidable at the run's cadence.
- churn: ``min(write, P)`` of a run within an hour of the previous one whose
  ``system_prompt_hash`` changed. The prefix was still warm but the prompt
  moved, so the write is fixable by keeping the prompt stable.
- other: everything else, ``write - min(write, P)`` of every run plus the
  prefix part of a warm, unchanged run (in-run growth such as tool loops).
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import statistics
import time
from collections import defaultdict
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..plugin_bundle.omh.cache_breaks import (
    AVOIDABLE_CAUSES,
    EXPECTED_CAUSES,
    events_path as cache_break_events_path,
)

# Hermes `agent/prompt_caching.py` MACHINE_PACED_SOURCES: every other source is paced by a person.
MACHINE_PACED_SOURCES = frozenset(
    {
        "subagent", "cron", "oneshot", "webhook", "kanban", "api", "api_server", "tool", "batch",
        "curator", "a2a", "msgraph_webhook", "gateway_hygiene",
    }
)
COLD_GAP_SECONDS = 3600
GAP_BUCKETS = ("<5m", "5-60m", ">1h")
LINE_LIMIT = 160
JOB_SEPARATOR = " · "
EXPECTED_BREAK_CAUSES = ("compression", "cache_expired")
AVOIDABLE_BREAK_CAUSES = ("model_switch", "system_prompt_rebuild", "toolset_change", "unknown")
_LOW_INTERACTIVE_SHARE = 0.80
_LOW_INTERACTIVE_MIN_UNCACHED = 1_000
_MAX_BREAK_LOG_READ_BYTES = 1024 * 1024
_MAX_REPORTED_BREAK_EVENTS = 50
_SECRET = re.compile(
    r"(?i)(sk-[A-Za-z0-9_\-]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|xox[abpr]-[A-Za-z0-9\-]{8,}"
    r"|\b(?:api[_-]?key|token|secret|password)\b\s*[:=]\s*\S+|[A-Za-z0-9+/_\-]{40,})"
)


class CacheReportError(RuntimeError):
    """The profile has no readable ``state.db`` or it lacks the ``sessions`` table."""


def _connect(state_db: Path, *, timeout: float = 0.25) -> sqlite3.Connection:
    if not state_db.is_file():
        raise CacheReportError(f"no state.db at {state_db}")
    try:
        return sqlite3.connect(f"file:{quote(str(state_db))}?mode=ro", uri=True, timeout=timeout)
    except sqlite3.Error as exc:
        raise CacheReportError(f"cannot open {state_db} read-only: {exc}") from exc


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in connection.execute(f'PRAGMA table_info("{table}")')}


def _col(columns: set[str], name: str, fallback: str = "NULL") -> str:
    return name if name in columns else fallback


def job_key(title: str | None) -> str:
    """The cron job a session belongs to: its title before ``' · '``, ``'?'`` when the title has none."""
    if not title or JOB_SEPARATOR not in title:
        return "?"
    return title.split(JOB_SEPARATOR, 1)[0]


def redact_line(line: str, limit: int = LINE_LIMIT) -> str:
    """One prompt line safe to print: secret-shaped runs masked, then cut to ``limit`` characters."""
    masked = _SECRET.sub("[redacted]", line.strip())
    return masked if len(masked) <= limit else masked[: limit - 1] + "…"


def _share(read: int, total: int) -> float | None:
    return round(read / total, 4) if total else None


def build_cache_report(
    hermes_home: str | Path,
    *,
    days: float = 7,
    now: float | None = None,
    omh_home: str | Path | None = None,
) -> dict[str, Any]:
    clock = time.time() if now is None else now
    since = clock - float(days) * 86400
    connection = _connect(Path(hermes_home) / "state.db")
    try:
        columns = _columns(connection, "sessions")
        if "source" not in columns or "started_at" not in columns:
            raise CacheReportError("state.db has no sessions table with source/started_at")
        sources = _read_share_by_source(connection, columns, since)
        idle_gaps = _idle_gaps(connection, since)
        cron = _cron(connection, columns, since)
        interactive = {
            "models": _interactive_models(connection, columns, since),
            "breaks": _interactive_breaks(connection, columns, omh_home, since, clock),
        }
        return {
            "window": {"days": days, "since": since, "until": clock},
            "sources": sources,
            "idle_gaps": idle_gaps,
            "interactive": interactive,
            "cron": cron,
            "suggestions": suggestions(
                cron["split"],
                interactive=interactive,
                cron_sessions=cron["sessions"],
            ),
        }
    except sqlite3.Error as exc:
        raise CacheReportError(f"state.db read failed: {exc}") from exc
    finally:
        connection.close()


def _read_share_by_source(connection: sqlite3.Connection, columns: set[str], since: float) -> list[dict[str, Any]]:
    rows = connection.execute(
        f"""SELECT source, COUNT(*), SUM(COALESCE({_col(columns, 'input_tokens', '0')}, 0)),
                   SUM(COALESCE({_col(columns, 'cache_read_tokens', '0')}, 0)),
                   SUM(COALESCE({_col(columns, 'cache_write_tokens', '0')}, 0))
            FROM sessions WHERE started_at >= ? GROUP BY source""",
        (since,),
    ).fetchall()
    out = []
    for source, count, uncached, read, write in rows:
        uncached, read, write = int(uncached or 0), int(read or 0), int(write or 0)
        reported = read > 0 or write > 0
        out.append(
            {
                "source": source or "?",
                "sessions": int(count),
                "input_tokens": uncached,
                "cache_read_tokens": read,
                "cache_write_tokens": write,
                "cache_reported": reported,
                "read_share": _share(read, uncached + read + write) if reported else None,
                "human": (source or "") not in MACHINE_PACED_SOURCES,
            }
        )
    out.sort(key=lambda item: -(item["input_tokens"] + item["cache_read_tokens"] + item["cache_write_tokens"]))
    return out


def _provider_column(columns: set[str]) -> str:
    if "billing_provider" in columns:
        return "billing_provider"
    if "provider" in columns:
        return "provider"
    return "NULL"


def _interactive_models(connection: sqlite3.Connection, columns: set[str], since: float) -> list[dict[str, Any]]:
    """Per-model and provider read share for human-paced sessions from ``session_model_usage`` (fallback ``sessions``)."""
    machine = ",".join("?" * len(MACHINE_PACED_SOURCES))
    machine_args = tuple(sorted(MACHINE_PACED_SOURCES))
    session_provider = _provider_column(columns)
    session_rows = connection.execute(
        f"""SELECT {_col(columns, 'id')}, {_col(columns, 'model')}, {session_provider},
                   COALESCE({_col(columns, 'input_tokens', '0')}, 0),
                   COALESCE({_col(columns, 'cache_read_tokens', '0')}, 0),
                   COALESCE({_col(columns, 'cache_write_tokens', '0')}, 0)
            FROM sessions
            WHERE started_at >= ? AND COALESCE(source, '') NOT IN ({machine})""",
        (since, *machine_args),
    ).fetchall()
    if not session_rows:
        return []

    buckets: dict[tuple[str, str], dict[str, Any]] = {}

    def _add(model: object, provider: object, sid: str, uncached: int, read: int, write: int) -> None:
        m = str(model or "").strip() or "?"
        p = str(provider or "").strip()
        slot = buckets.get((m, p))
        if slot is None:
            slot = {
                "model": m,
                "provider": p,
                "sessions": set(),
                "input_tokens": 0,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
            }
            buckets[(m, p)] = slot
        slot["sessions"].add(sid)
        slot["input_tokens"] += uncached
        slot["cache_read_tokens"] += read
        slot["cache_write_tokens"] += write

    accounted: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    smu_cols = _columns(connection, "session_model_usage")
    if {"session_id", "model", "input_tokens", "cache_read_tokens", "cache_write_tokens"} <= smu_cols:
        smu_provider = _provider_column(smu_cols)
        task_filter = "AND COALESCE(u.task, '') = ''" if "task" in smu_cols else ""
        smu_rows = connection.execute(
            f"""SELECT u.session_id, u.model, {('u.' + smu_provider) if smu_provider != 'NULL' else 'NULL'},
                       COALESCE(u.input_tokens, 0),
                       COALESCE(u.cache_read_tokens, 0),
                       COALESCE(u.cache_write_tokens, 0)
                FROM session_model_usage u
                JOIN sessions s ON s.id = u.session_id
                WHERE s.started_at >= ? AND COALESCE(s.source, '') NOT IN ({machine}) {task_filter}""",
            (since, *machine_args),
        ).fetchall()
        for sid, model, provider, uncached, read, write in smu_rows:
            sid_s = str(sid or "")
            u_i, r_i, w_i = max(0, int(uncached or 0)), max(0, int(read or 0)), max(0, int(write or 0))
            if not (u_i or r_i or w_i):
                continue
            totals = accounted[sid_s]
            totals[0] += u_i
            totals[1] += r_i
            totals[2] += w_i
            _add(model, provider, sid_s, u_i, r_i, w_i)

    # Reconcile sessions absent from session_model_usage (or carrying residual aggregate tokens).
    for sid, model, provider, uncached, read, write in session_rows:
        sid_s = str(sid or "")
        u_i, r_i, w_i = max(0, int(uncached or 0)), max(0, int(read or 0)), max(0, int(write or 0))
        if sid_s in accounted:
            prev_u, prev_r, prev_w = accounted[sid_s]
            rem_u, rem_r, rem_w = max(0, u_i - prev_u), max(0, r_i - prev_r), max(0, w_i - prev_w)
            if rem_u or rem_r or rem_w:
                _add(model, provider, sid_s, rem_u, rem_r, rem_w)
        else:
            _add(model, provider, sid_s, u_i, r_i, w_i)

    out: list[dict[str, Any]] = []
    for item in buckets.values():
        uncached = int(item["input_tokens"])
        read = int(item["cache_read_tokens"])
        write = int(item["cache_write_tokens"])
        reported = read > 0 or write > 0
        out.append(
            {
                "model": item["model"],
                "provider": item["provider"],
                "sessions": len(item["sessions"]),
                "input_tokens": uncached,
                "cache_read_tokens": read,
                "cache_write_tokens": write,
                "cache_reported": reported,
                "read_share": _share(read, uncached + read + write) if reported else None,
            }
        )
    out.sort(
        key=lambda row: (
            -(row["input_tokens"] + row["cache_read_tokens"] + row["cache_write_tokens"]),
            row["model"],
            row["provider"],
        )
    )
    return out


def _read_break_events(omh_home: str | Path | None, since: float, until: float) -> list[dict[str, Any]]:
    if omh_home is None:
        return []
    path = cache_break_events_path(omh_home)
    try:
        if not path.is_file():
            return []
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size > _MAX_BREAK_LOG_READ_BYTES:
                handle.seek(size - _MAX_BREAK_LOG_READ_BYTES)
                handle.readline()
            raw = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    events: list[dict[str, Any]] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(row, dict):
            continue
        ts = row.get("ts")
        if isinstance(ts, bool) or not isinstance(ts, (int, float)) or not math.isfinite(ts):
            continue
        if ts < since or ts > until:
            continue
        source = str(row.get("source") or "").strip().lower()
        if source in MACHINE_PACED_SOURCES:
            continue
        cause = str(row.get("cause") or "").strip()
        if cause not in EXPECTED_CAUSES and cause not in AVOIDABLE_CAUSES:
            continue
        resent = row.get("resent_tokens")
        resent_int = int(resent) if isinstance(resent, int) and not isinstance(resent, bool) and resent >= 0 else 0
        idle = row.get("idle_seconds")
        idle_val = float(idle) if isinstance(idle, (int, float)) and not isinstance(idle, bool) and math.isfinite(idle) else 0.0
        events.append(
            {
                "ts": float(ts),
                "session_id": str(row.get("session_id") or ""),
                "source": source or "local",
                "model": str(row.get("model") or "?"),
                "provider": str(row.get("provider") or ""),
                "cause": cause,
                "expected": cause in EXPECTED_CAUSES,
                "resent_tokens": resent_int,
                "idle_seconds": round(max(0.0, idle_val), 1),
                "from_prompt_hash": str(row.get("from_prompt_hash") or ""),
                "to_prompt_hash": str(row.get("to_prompt_hash") or ""),
            }
        )
    events.sort(key=lambda item: item["ts"])
    return events


def _interactive_breaks(
    connection: sqlite3.Connection,
    columns: set[str],
    omh_home: str | Path | None,
    since: float,
    until: float,
) -> dict[str, Any]:
    events = _read_break_events(omh_home, since, until)
    expected_causes = {name: {"count": 0, "resent_tokens": 0} for name in EXPECTED_BREAK_CAUSES}
    avoidable_causes = {name: {"count": 0, "resent_tokens": 0} for name in AVOIDABLE_BREAK_CAUSES}
    top_rebuild: dict[str, Any] | None = None
    for event in events:
        cause = event["cause"]
        resent = event["resent_tokens"]
        if cause in expected_causes:
            expected_causes[cause]["count"] += 1
            expected_causes[cause]["resent_tokens"] += resent
        else:
            avoidable_causes[cause]["count"] += 1
            avoidable_causes[cause]["resent_tokens"] += resent
            if (
                cause == "system_prompt_rebuild"
                and event["from_prompt_hash"]
                and event["to_prompt_hash"]
                and (top_rebuild is None or resent > top_rebuild["resent_tokens"])
            ):
                top_rebuild = event

    top_prompt_diff: dict[str, Any] | None = None
    if top_rebuild is not None:
        top_prompt_diff = {
            "session_id": top_rebuild["session_id"],
            "model": top_rebuild["model"],
            "provider": top_rebuild["provider"],
            **_first_difference(connection, columns, top_rebuild["from_prompt_hash"], top_rebuild["to_prompt_hash"]),
        }

    expected_count = sum(item["count"] for item in expected_causes.values())
    expected_tokens = sum(item["resent_tokens"] for item in expected_causes.values())
    avoidable_count = sum(item["count"] for item in avoidable_causes.values())
    avoidable_tokens = sum(item["resent_tokens"] for item in avoidable_causes.values())
    public_events = [
        {
            "ts": event["ts"],
            "session_id": event["session_id"],
            "source": event["source"],
            "model": event["model"],
            "provider": event["provider"],
            "cause": event["cause"],
            "expected": event["expected"],
            "resent_tokens": event["resent_tokens"],
            "idle_seconds": event["idle_seconds"],
            "from_prompt_hash": event["from_prompt_hash"][:8],
            "to_prompt_hash": event["to_prompt_hash"][:8],
        }
        for event in events[-_MAX_REPORTED_BREAK_EVENTS:]
    ]
    return {
        "total": expected_count + avoidable_count,
        "resent_tokens": expected_tokens + avoidable_tokens,
        "expected": {
            "count": expected_count,
            "resent_tokens": expected_tokens,
            "causes": expected_causes,
        },
        "avoidable": {
            "count": avoidable_count,
            "resent_tokens": avoidable_tokens,
            "causes": avoidable_causes,
        },
        "events": public_events,
        "top_prompt_diff": top_prompt_diff,
    }


def _idle_gaps(connection: sqlite3.Connection, since: float) -> dict[str, Any]:
    """Seconds between consecutive user messages inside each human-paced session started in the window."""
    buckets = dict.fromkeys(GAP_BUCKETS, 0)
    if not {"session_id", "role", "timestamp"} <= _columns(connection, "messages"):
        return {"buckets": buckets, "gaps": 0}
    machine = ",".join("?" * len(MACHINE_PACED_SOURCES))
    rows = connection.execute(
        f"""SELECT m.session_id, m.timestamp FROM messages m JOIN sessions s ON s.id = m.session_id
            WHERE s.started_at >= ? AND COALESCE(s.source, '') NOT IN ({machine}) AND m.role = 'user'
            ORDER BY m.session_id, m.timestamp""",
        (since, *sorted(MACHINE_PACED_SOURCES)),
    )
    previous: tuple[Any, float] | None = None
    for session_id, stamp in rows:
        if stamp is None:
            continue
        stamp = float(stamp)
        if previous is not None and previous[0] == session_id:
            gap = stamp - previous[1]
            buckets["<5m" if gap < 300 else "5-60m" if gap <= COLD_GAP_SECONDS else ">1h"] += 1
        previous = (session_id, stamp)
    return {"buckets": buckets, "gaps": sum(buckets.values())}


def _cron(connection: sqlite3.Connection, columns: set[str], since: float) -> dict[str, Any]:
    rows = connection.execute(
        f"""SELECT {_col(columns, 'title')}, started_at, COALESCE({_col(columns, 'message_count', '0')}, 0),
                   COALESCE({_col(columns, 'cache_write_tokens', '0')}, 0), {_col(columns, 'system_prompt_hash')},
                   {_col(columns, 'id')}
            FROM sessions WHERE source = 'cron' AND started_at >= ? ORDER BY started_at""",
        (since,),
    ).fetchall()
    jobs: dict[str, list[tuple[Any, ...]]] = defaultdict(list)
    for row in rows:
        jobs[job_key(row[0])].append(row)
    totals = {"cold": 0, "churn": 0, "other": 0}
    table = []
    churn_pairs: dict[str, tuple[str, str]] = {}
    for key, runs in jobs.items():
        model = [run for run in runs if int(run[2] or 0) > 0]
        write = sum(int(run[3] or 0) for run in runs)
        gaps = [float(b[1]) - float(a[1]) for a, b in zip(model, model[1:])]
        split = {"cold": 0, "churn": 0, "other": 0}
        prefix = min((int(run[3] or 0) for run in model), default=0)
        for index, run in enumerate(model):
            run_write = int(run[3] or 0)
            first = min(run_write, prefix)
            if index == 0 or gaps[index - 1] > COLD_GAP_SECONDS:
                split["cold"] += first
            elif run[4] != model[index - 1][4]:
                split["churn"] += first
                churn_pairs[key] = (model[index - 1][4], run[4])
            else:
                split["other"] += first
            split["other"] += run_write - first
        for name in totals:
            totals[name] += split[name]
        table.append(
            {
                "job": key,
                "runs": len(runs),
                "model_runs": len(model),
                "write_tokens": write,
                "median_gap_minutes": round(statistics.median(gaps) / 60, 1) if gaps else None,
                "prompt_hashes": len({run[4] for run in model}),
                "prefix_estimate": prefix,
                "split": split,
            }
        )
    table.sort(key=lambda item: (-item["write_tokens"], item["job"]))
    total_write = sum(item["write_tokens"] for item in table)
    split_out = {
        name: {"tokens": tokens, "share": _share(tokens, total_write)} for name, tokens in totals.items()
    }
    churn = None
    ranked = sorted((item for item in table if item["split"]["churn"]), key=lambda item: -item["split"]["churn"])
    if ranked:
        top = ranked[0]["job"]
        churn = {"job": top, **_first_difference(connection, columns, *churn_pairs[top])}
    return {
        "sessions": len(rows),
        "model_runs": sum(item["model_runs"] for item in table),
        "write_tokens": total_write,
        "jobs": table,
        "split": split_out,
        "top_churn": churn,
    }


def _prompt(connection: sqlite3.Connection, columns: set[str], digest: str | None) -> str | None:
    if not digest:
        return None
    if {"hash", "prompt"} <= _columns(connection, "system_prompts"):
        row = connection.execute("SELECT prompt FROM system_prompts WHERE hash = ?", (digest,)).fetchone()
        if row and row[0]:
            return str(row[0])
    if "system_prompt" in columns and "system_prompt_hash" in columns:
        row = connection.execute(
            "SELECT system_prompt FROM sessions WHERE system_prompt_hash = ? AND system_prompt IS NOT NULL LIMIT 1",
            (digest,),
        ).fetchone()
        if row and row[0]:
            return str(row[0])
    return None


def _first_difference(connection: sqlite3.Connection, columns: set[str], old: str, new: str) -> dict[str, Any]:
    before, after = _prompt(connection, columns, old), _prompt(connection, columns, new)
    result: dict[str, Any] = {"from_hash": (old or "")[:8], "to_hash": (new or "")[:8]}
    if before is None or after is None:
        return {**result, "line": None, "before": None, "after": None}
    a, b = before.splitlines(), after.splitlines()
    index = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return {
        **result,
        "line": index + 1,
        "before": redact_line(a[index]) if index < len(a) else None,
        "after": redact_line(b[index]) if index < len(b) else None,
    }


def _model_label(model: str, provider: str) -> str:
    return f"{model} ({provider})" if provider else model


def suggestions(
    split: dict[str, dict[str, Any]],
    *,
    interactive: Mapping[str, Any] | None = None,
    cron_sessions: int | None = None,
) -> list[str]:
    """Plain next steps ordered by largest avoidable interactive cause or cron write class."""
    cron_advice = {
        "cold": "Most cron cache writes are cold starts after more than an hour idle; the cache cannot stay warm at "
        "that cadence, so run fewer or batched jobs, or shrink the prompt each run rebuilds.",
        "churn": "Some runs rewrote a still-warm prefix because the system prompt changed between them; keep "
        "volatile lines (dates, memory usage headers, skill lists) out of the prompt or at its end.",
        "other": "Much of the write is growth inside a run (tool loops, long tool output); trim tool output and "
        "the turns per run.",
    }
    break_advice = {
        "model_switch": "Interactive cache breaks were driven by model/provider switches mid-session; stay on one "
        "model per conversation when possible so the cached prefix stays reusable.",
        "system_prompt_rebuild": "Interactive cache breaks were driven by system prompt changes mid-session; keep "
        "volatile lines (dates, memory headers, dynamic skill lists) stable or at the end of the prompt.",
        "toolset_change": "Interactive cache breaks were driven by tool-list changes mid-session; keep the active "
        "toolset and MCP tools steady within a conversation.",
        "unknown": "Interactive cache reads dropped with no observed local change; "
        "check provider cache retention or upstream relay routing.",
    }
    out: list[str] = []

    if interactive is not None:
        breaks = interactive.get("breaks") or {}
        avoidable = (breaks.get("avoidable") or {}).get("causes") or {}
        ranked_avoidable = [
            name
            for name in sorted(
                avoidable,
                key=lambda cause: (
                    -int(avoidable[cause].get("resent_tokens") or 0),
                    -int(avoidable[cause].get("count") or 0),
                    cause,
                ),
            )
            if int(avoidable[name].get("count") or 0) > 0
        ]
        for cause in ranked_avoidable:
            if cause in break_advice:
                out.append(break_advice[cause])

        models = list(interactive.get("models") or [])
        if not ranked_avoidable and models:
            low_models = [
                row
                for row in models
                if row.get("cache_reported")
                and row.get("read_share") is not None
                and float(row["read_share"]) < _LOW_INTERACTIVE_SHARE
                and int(row.get("input_tokens") or 0) >= _LOW_INTERACTIVE_MIN_UNCACHED
            ]
            if low_models:
                low_models.sort(key=lambda row: -int(row["input_tokens"]))
                worst = low_models[0]
                label = _model_label(str(worst["model"]), str(worst.get("provider") or ""))
                out.append(
                    f"Interactive sessions on {label} read {_pct(worst['read_share'])} from cache "
                    f"({_n(int(worst['input_tokens']))} uncached input tokens); avoid mid-session model, prompt, "
                    "or toolset changes and inspect observed breaks once sessions run with the OMH plugin."
                )

    ranked_cron = [name for name in sorted(split, key=lambda name: -split[name]["tokens"]) if split[name]["tokens"]]
    out.extend(cron_advice[name] for name in ranked_cron)

    if out:
        return out
    if interactive is not None and interactive.get("models"):
        expected_count = int(((interactive.get("breaks") or {}).get("expected") or {}).get("count") or 0)
        unreported = [row for row in interactive["models"] if not row.get("cache_reported") and row.get("input_tokens")]
        cron_note = "Cron was not in use in this window" if (cron_sessions or 0) == 0 else "No cron cache writes in this window"
        if expected_count > 0:
            return [
                f"{cron_note}. Observed interactive cache breaks were all expected (compaction or idle expiry), "
                "so no configuration change is indicated."
            ]
        if unreported and len(unreported) == len(interactive["models"]):
            return [
                f"{cron_note}. Interactive providers in this window did not report cache read/write tokens."
            ]
        return [f"{cron_note}; interactive sessions showed no avoidable cache breaks."]
    return ["No cron cache writes in this window; nothing to change."]


def main_read_share(hermes_home: str | Path, *, hours: float = 24, now: float | None = None) -> dict[str, Any] | None:
    """Cache read share of the main sessions (human-paced, no parent) active in the last ``hours``; the HUD's field.

    One aggregate query over at most 500 recent sessions, through the effective-activity index when the column
    exists. Returns None when the window has no input. The read never waits on a lock (``timeout=0``): a writer
    holding state.db makes it raise ``sqlite3.OperationalError`` at once, which the HUD takes as "leave it out".
    """
    since = (time.time() if now is None else now) - hours * 3600
    connection = _connect(Path(hermes_home) / "state.db", timeout=0)
    try:
        columns = _columns(connection, "sessions")
        activity = "COALESCE(last_activity_at, started_at)" if "last_activity_at" in columns else "started_at"
        parent = "AND parent_session_id IS NULL" if "parent_session_id" in columns else ""
        machine = ",".join("?" * len(MACHINE_PACED_SOURCES))
        row = connection.execute(
            f"""SELECT COUNT(*), SUM(u), SUM(r), SUM(w) FROM (
                    SELECT COALESCE(input_tokens, 0) u, COALESCE(cache_read_tokens, 0) r,
                           COALESCE(cache_write_tokens, 0) w
                    FROM sessions WHERE {activity} >= ? AND COALESCE(source, '') NOT IN ({machine}) {parent}
                    ORDER BY {activity} DESC LIMIT 500)""",
            (since, *sorted(MACHINE_PACED_SOURCES)),
        ).fetchone()
    finally:
        connection.close()
    count, uncached, read, write = (int(value or 0) for value in row)
    if read == 0 and write == 0:
        return None
    share = _share(read, uncached + read + write)
    if share is None:
        return None
    return {"window_hours": hours, "sessions": count, "read_share": share}


def _n(value: int) -> str:
    return f"{value:,}"


def _pct(share: float | None) -> str:
    return "-" if share is None else f"{share * 100:.1f}%"


def _share_cell(item: Mapping[str, Any]) -> str:
    if not item.get("cache_reported", True):
        if int(item.get("input_tokens") or 0) > 0 or int(item.get("sessions") or 0) > 0:
            return "not reported"
        return "-"
    return _pct(item.get("read_share"))


def _duration(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.0f}s"
    if seconds < 3600:
        return f"{seconds / 60:.1f}m"
    return f"{seconds / 3600:.1f}h"


def render_cache_report(report: dict[str, Any]) -> str:
    window = report["window"]
    fmt = "%Y-%m-%d %H:%M %Z"
    lines = [
        f"omh cache · last {window['days']:g}d ({time.strftime(fmt, time.localtime(window['since']))} → "
        f"{time.strftime(fmt, time.localtime(window['until']))}) · state.db read-only",
        "",
        "Read share by source (cache read / all input tokens)",
    ]
    for item in report["sources"]:
        lines.append(
            f"  {item['source']:<10} {_share_cell(item):>12}  sessions {item['sessions']:>4}  "
            f"read {_n(item['cache_read_tokens'])}  write {_n(item['cache_write_tokens'])}"
        )

    interactive = report.get("interactive") or {}
    models = interactive.get("models") or []
    if models:
        lines += ["", "Read share by model (human-paced sessions)"]
        for item in models:
            label = _model_label(str(item["model"]), str(item.get("provider") or ""))
            lines.append(
                f"  {label[:34]:<34} {_share_cell(item):>12}  sessions {item['sessions']:>4}  "
                f"read {_n(item['cache_read_tokens'])}  write {_n(item['cache_write_tokens'])}  "
                f"uncached {_n(item['input_tokens'])}"
            )

    gaps = report["idle_gaps"]["buckets"]
    lines += ["", "Idle gaps between user messages (human sources): " + " · ".join(f"{k} {gaps[k]}" for k in GAP_BUCKETS)]

    breaks = interactive.get("breaks") or {}
    if int(breaks.get("total") or 0) > 0:
        expected = breaks["expected"]
        avoidable = breaks["avoidable"]
        exp_parts = [
            f"{cause} {info['count']} ({_n(info['resent_tokens'])})"
            for cause, info in expected["causes"].items()
            if info["count"]
        ]
        av_parts = [
            f"{cause} {info['count']} ({_n(info['resent_tokens'])})"
            for cause, info in avoidable["causes"].items()
            if info["count"]
        ]
        lines += [
            "",
            f"Interactive cache breaks (observed): {breaks['total']} · re-sent {_n(breaks['resent_tokens'])} tokens",
            f"  expected  {expected['count']} ({_n(expected['resent_tokens'])} tokens): "
            + (" · ".join(exp_parts) if exp_parts else "none"),
            f"  avoidable {avoidable['count']} ({_n(avoidable['resent_tokens'])} tokens): "
            + (" · ".join(av_parts) if av_parts else "none"),
        ]
        for event in breaks.get("events", [])[-10:]:
            stamp = time.strftime("%m-%d %H:%M", time.localtime(event["ts"]))
            kind = "expected" if event["expected"] else "avoidable"
            label = _model_label(str(event["model"]), str(event.get("provider") or ""))
            lines.append(
                f"    {stamp}  {event['cause']:<22} [{kind:<9}]  {label[:28]:<28}  "
                f"re-sent {_n(event['resent_tokens']):>9}  idle {_duration(event['idle_seconds'])}"
            )
        diff = breaks.get("top_prompt_diff")
        if diff:
            lines += [
                "",
                f"Top interactive prompt change ({_model_label(str(diff['model']), str(diff.get('provider') or ''))}): "
                f"{diff['from_hash']} → {diff['to_hash']}",
            ]
            if diff["line"] is None:
                lines.append("  (system prompt text not stored)")
            else:
                lines += [
                    f"  first differing line {diff['line']}:",
                    f"  - {diff['before'] or ''}",
                    f"  + {diff['after'] or ''}",
                ]

    cron = report["cron"]
    if cron["sessions"] == 0:
        lines += ["", "Cron: 0 sessions (cron not in use in this window)"]
    else:
        lines += [
            "",
            f"Cron: {_n(cron['sessions'])} sessions · {cron['model_runs']} model runs · write {_n(cron['write_tokens'])}",
        ]
    for item in cron["jobs"]:
        gap = "-" if item["median_gap_minutes"] is None else f"{item['median_gap_minutes']:g}m"
        lines.append(
            f"  {item['job'][:40]:<40} runs {item['runs']:>3}  model {item['model_runs']:>3}  "
            f"write {_n(item['write_tokens']):>10}  median gap {gap:>7}  prompts {item['prompt_hashes']}"
        )
    split = cron["split"]
    lines += [
        "",
        "Write split: " + " · ".join(f"{name} {_n(split[name]['tokens'])} ({_pct(split[name]['share'])})" for name in split),
        "  cold  = prefix write of a run more than 1h after the job's previous run (cache expired; unavoidable)",
        "  churn = prefix write of a run within 1h whose system prompt hash changed (fixable)",
        "  other = growth inside runs plus warm unchanged prefixes; prefix = the job's smallest run write",
    ]
    churn = cron["top_churn"]
    if churn:
        lines += ["", f"Top churn job {churn['job']}: {churn['from_hash']} → {churn['to_hash']}"]
        if churn["line"] is None:
            lines.append("  (system prompt text not stored)")
        else:
            lines += [f"  first differing line {churn['line']}:", f"  - {churn['before'] or ''}", f"  + {churn['after'] or ''}"]
    lines += ["", "Suggestions:"] + [f"  {i}. {text}" for i, text in enumerate(report["suggestions"], 1)]
    return "\n".join(lines)
