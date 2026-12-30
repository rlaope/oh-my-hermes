"""Profile-local Hermes accounting. No credentials, prompts or network lookups."""

from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import math
import re
import sqlite3
import time

from omh.tui import profile_sessions as stores

from gateway_profiles import _home, _stamp


_ROW_LIMIT = 50_000
_MODEL_LIMIT = 512
_PROVIDER_LIMIT = 96
_COUNTERS = ("api_call_count", "input_tokens", "output_tokens",
             "cache_read_tokens", "cache_write_tokens", "reasoning_tokens")
_AMOUNTS = ("actual_cost_usd", "estimated_cost_usd")
_LABEL = re.compile(r"[\w][\w./:+ -]{0,191}")


def _label(raw):
    # Route names are display labels, never an endpoint, auth value or local path.
    if not isinstance(raw, str) or not _LABEL.fullmatch(raw) or "://" in raw:
        return "unknown"
    if raw.lower().startswith(("sk-", "ghp_", "gsk_", "aiza", "bearer ")):
        return "unknown"
    return raw.strip()


def _projection(columns):
    # Fixed identifiers only. Cap even malformed labels before they reach Python.
    fields = [f"substr({name}, 1, 193)" if name in columns else "NULL"
              for name in ("billing_provider", "model", "billing_mode", "cost_status")]
    fields += [name if name in columns else "NULL" for name in (*_AMOUNTS, *_COUNTERS)]
    return ", ".join(fields)


def _rows(db, profile):
    # A store is local to a profile, including older rows without an owner stamp.
    # Keep all primary, archived and delegated work. Never read a transcript.
    db.execute("PRAGMA trusted_schema=OFF")
    tables = {name for name, in db.execute(
        "SELECT name FROM sqlite_schema WHERE type='table' AND name IN ('sessions', 'session_model_usage')")}
    sessions = stores._columns(db, "sessions") if "sessions" in tables else set()
    details = stores._columns(db, "session_model_usage") if "session_model_usage" in tables else set()
    if (sessions and "id" not in sessions) or (
        details and ("session_id" not in details or not details.intersection((*_COUNTERS, *_AMOUNTS)))
    ):
        raise ValueError("Unsupported Hermes accounting schema")
    owner = "(profile_name IS NULL OR trim(profile_name) IN ('', :profile))" if "profile_name" in sessions else "1"
    queries = []
    if details:
        scope = f" WHERE session_id IN (SELECT id FROM sessions WHERE {owner})" if owner != "1" else ""
        queries.append(f"SELECT session_id AS sid, {_projection(details)} FROM session_model_usage{scope}")
    if sessions and sessions.intersection((*_COUNTERS, *_AMOUNTS)):
        # Per-call route deltas already cover the session's main-loop summary.
        # Hermes tags voice_chat main turns too. Auxiliary calls (vision,
        # compression, etc.) live only in the detail table, so an auxiliary-only
        # entry must not hide a legacy main loop.
        where = [owner, "(" + " OR ".join(
            f"{name} > 0" for name in (*_COUNTERS, *_AMOUNTS) if name in sessions) + ")"]
        if details:
            main = " AND COALESCE(task, '') IN ('', 'voice_chat')" if "task" in details else ""
            where.append("id NOT IN (SELECT session_id FROM session_model_usage WHERE session_id IS NOT NULL" + main + ")")
        queries.append(f"SELECT id AS sid, {_projection(sessions)} FROM sessions WHERE " + " AND ".join(where))
    if not queries:
        raise ValueError("No Hermes accounting")
    # Keep session IDs inside SQLite. Each ephemeral ordinal groups all routes
    # for one session so one switch or auxiliary call never inflates the count.
    names = ", ".join(("provider", "model", "mode", "status", *_AMOUNTS, *_COUNTERS))
    return db.execute(f"""
        WITH usage(sid, {names}) AS ({" UNION ALL ".join(queries)} LIMIT :rows)
        SELECT dense_rank() OVER (ORDER BY sid), {names} FROM usage ORDER BY sid
    """, {"profile": profile, "rows": _ROW_LIMIT + 1})


def _price(mode, status, actual, estimate):
    # Hermes uses zero for both absent and explicitly priced zero. Auxiliary
    # estimates and early stores can have a positive amount but no status.
    def priced(value, known):
        return isinstance(value, (int, float)) and math.isfinite(value) and (value > 0 or value == 0 and status == known)

    included = status == "included" or mode == "subscription_included"
    kind = "subscription" if included else mode if mode in ("subscription", "api_key") else "unknown"
    if priced(actual, "actual"):
        return kind, "actual_usd", actual
    if included:
        return kind, "included", 1
    if priced(estimate, "estimated"):
        return kind, "estimated_usd", estimate
    return kind, "unpriced", 1


def _bucket(**labels):
    return {**labels, "billing_mode": None, "sessions": 0, "calls": 0, "input_tokens": 0, "output_tokens": 0,
            "actual_usd": [], "estimated_usd": [], "unpriced": 0, "included": 0}


def _aggregate(rows):
    providers, models = {}, {}
    truncated = False
    for index, (sid, provider, model, mode, status, actual, estimate, calls, inputs, outputs, *other) in enumerate(rows):
        if index >= _ROW_LIMIT:
            truncated = True
            break
        counts = [n or 0 for n in (calls, inputs, outputs, *other)]
        if any(type(n) is not int or n < 0 for n in counts):
            truncated = True
            continue
        kind, field, amount = _price(mode, status, actual, estimate)
        if not any(counts) and field == "unpriced" and not actual and not estimate:
            continue
        provider, model = _label(provider).lower(), _label(model)
        if provider not in providers:
            if len(providers) >= _PROVIDER_LIMIT:
                truncated = True
                continue
            providers[provider] = _bucket(provider=provider, models=[])
        group = providers[provider]
        key = provider, model
        if key not in models and len(models) < _MODEL_LIMIT:
            models[key] = _bucket(model=model)
            group["models"].append(models[key])
        # Keep provider totals even when individual model labels are capped.
        if key not in models:
            truncated = True
        for row in (group, models.get(key)):
            if row is None:
                continue
            if row.get("_last") != sid:
                row["sessions"] += 1
                row["_last"] = sid
            row["billing_mode"] = kind if row["billing_mode"] in (None, kind) else "mixed"
            row["calls"] += counts[0]
            row["input_tokens"] += counts[1]
            row["output_tokens"] += counts[2]
            if field in ("actual_usd", "estimated_usd"):
                row[field].append(amount)
            else:
                row[field] += amount
    for row in (*models.values(), *providers.values()):
        del row["_last"]
        for field in ("actual_usd", "estimated_usd"):
            row[field] = math.fsum(row[field]) if row[field] else None
    for group in providers.values():
        group["models"].sort(key=lambda row: (-row["calls"], row["model"]))
    return sorted(providers.values(), key=lambda row: (-row["calls"], row["provider"])), truncated


@lru_cache(maxsize=8)
def _snapshot(home, _stamp_key, _period):
    profile = home.name if home.parent.name == "profiles" else "default"
    as_of = time.time()
    # The desktop's existing read-only helper bounds lock waits and query time,
    # refuses linked stores, and never creates sidecars for an idle WAL database.
    with stores._store(home) as (db, _):
        providers, truncated = _aggregate(_rows(db, profile))
    return {"providers": providers, "truncated": truncated, "unavailable": False, "as_of": as_of}


def provider_spend(home):
    """Recorded USD only. A provider label cannot identify a historical account."""
    try:
        home = _home({"home": home})
        stamp = _stamp(home)
        if not stamp:
            raise ValueError("No local store")
        result = deepcopy(_snapshot(home, stamp, int(time.monotonic() // 15)))
        result["stale"] = _stamp(home) != stamp
        return result
    except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError):
        return {"providers": [], "truncated": False, "unavailable": True, "as_of": None, "stale": False}
