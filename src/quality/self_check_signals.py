"""Bounded, read-only field observations for a single explicitly selected profile.

Only static codes and aggregate counts cross this boundary. In particular, a
recorded symptom is never a reproduction or an attribution of fault to OMH.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing, contextmanager
from itertools import count
import json
from pathlib import Path
import sqlite3
from statistics import median

from ..plugin_bundle.omh.sqlite_readonly import connect_readonly
from ..system.local_store import is_directory_link
from .agent_debug_report import _argument_digests
from .hermes_state import hermes_epoch

# A passed count is the number of eligible samples. A suspect count is the
# number of affected samples, not the number of separate bugs.
_RULES = {
    "tool_loop": ("distinct_progress", "identical_calls"),
    "missing_reply": ("visible_reply", "silent_turn"),
    "reply_latency": ("stable_reply_time", "slow_shift"),
    "incomplete_run": ("terminal", "unknown_outcome"),
    "cron_execution": ("completed", "failed_or_missed"),
    "cron_duplicate": ("one_completion_per_occurrence", "duplicate_completion"),
    "cron_delivery": ("delivered", "delivery_failed"),
    "plugin_hooks": ("observed", "hook_blocked"),
}
SIGNAL_RULES = tuple(_RULES)
_EXCLUDED = {
    "user_cancel": ("cancelled", "canceled", "interrupted", "user_cancelled", "user_interrupt"),
    "policy_block": ("policy_block", "blocked", "denied", "content_filter", "refusal"),
    "provider_failure": ("provider_error", "api_error", "rate_limit", "rate_limited", "model_unreachable"),
}
_MESSAGE_LIMIT = 512
_CALL_BYTES = 8192
_EXECUTION_LIMIT = 256
_JOURNAL_BYTES = 256 * 1024


def _excluded(reason: object) -> str | None:
    return next((key for key, codes in _EXCLUDED.items() if reason in codes), None)


def _regular(home: Path, path: Path) -> bool:
    # Symlinks above the explicitly selected home (e.g. macOS /var) are
    # normal. Never traverse a link at or below that boundary.
    for part in reversed(path.relative_to(home).parents):
        if is_directory_link(home / part):
            raise OSError("linked source directory")
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise OSError("unsafe observation source")
    return path.is_file()


@contextmanager
def _reader(home: Path, path: Path):
    if not _regular(home, path):
        raise FileNotFoundError("store unavailable")
    sidecars = [Path(str(path) + suffix) for suffix in ("-wal", "-shm", "-journal")]
    for sidecar in sidecars:
        if sidecar.is_symlink() or (sidecar.exists() and not sidecar.is_file()):
            raise OSError("unsafe sidecar")
    # A read-only WAL open can create missing sidecars. Read an apparently
    # checkpointed file only when it stays unchanged and sidecar-free across
    # the whole read. Never use immutable on an active or partial WAL pair.
    before = path.stat()
    with path.open("rb") as stream:
        wal = b"\x02" in stream.read(20)[18:20]
    checkpointed = wal and not any(sidecar.exists() for sidecar in sidecars)
    if wal and not checkpointed and not all(p.is_file() for p in sidecars[:2]):
        raise OSError("unavailable WAL")
    with closing(connect_readonly(path, timeout=0.2, immutable=checkpointed)) as db:
        db.row_factory = sqlite3.Row
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 2**20)
        ticks = count()
        db.set_progress_handler(lambda: next(ticks) >= 2000, 1000)
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("BEGIN")
        yield db
    if checkpointed:
        after = path.stat()
        if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns) or any(
            p.exists() or p.is_symlink() for p in sidecars
        ):
            raise OSError("store changed during read")


def _columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


def _messages(db: sqlite3.Connection) -> list[sqlite3.Row]:
    sessions, messages = _columns(db, "sessions"), _columns(db, "messages")
    source = "s.source"
    if not {"id", "source", "end_reason"} <= sessions or not {
        "id", "session_id", "role", "content", "tool_call_id", "tool_name", "tool_calls", "timestamp"
    } <= messages:
        return []
    if "created_source" in sessions:
        source = "CASE WHEN s.source='local' THEN coalesce(s.created_source, s.source) ELSE s.source END"
    filters = [f"{source} IN ('local','cli','tui','desktop')"]
    for column in ("hidden", "archived"):
        if column in sessions:
            filters.append(f"coalesce(s.{column},0)=0")
    for column, value in (("active", 1), ("compacted", 0), ("_compressed_summary", 0)):
        if column in messages:
            filters.append(f"m.{column}={value}")
    optional = [
        f"m.{name}" if name in messages else f"NULL AS {name}"
        for name in ("finish_reason", "effect_disposition")
    ]
    # No message body crosses SQLite. Bound argument bytes before parsing and
    # compare only the in-memory digests, as in agent-debug.
    return db.execute(f"""
        SELECT m.session_id, m.role, m.timestamp, m.tool_call_id, m.tool_name,
               s.end_reason, {', '.join(optional)},
               CASE WHEN m.role='assistant' THEN
                    coalesce(trim(m.content, char(9,10,13,32)),'') IN ('','[]') END AS blank,
               CASE WHEN m.role='assistant' AND length(CAST(m.tool_calls AS BLOB)) <= ?
                    THEN m.tool_calls END AS calls,
               m.tool_calls IS NOT NULL AS has_field
        FROM messages m JOIN sessions s ON s.id=m.session_id
        WHERE m.id IN (SELECT id FROM messages ORDER BY id DESC LIMIT ?)
          AND {' AND '.join(filters)}
        ORDER BY m.id
    """, (_CALL_BYTES, _MESSAGE_LIMIT)).fetchall()


def _loop(turn: list[sqlite3.Row]) -> bool | None:
    """Three consecutive identical single-call rounds with distinct result ids."""
    seen: set[str] = set()
    previous = None
    consecutive = 0
    for request, result in zip(turn, turn[1:]):
        if request["role"] == "tool" and result["role"] == "assistant":
            continue
        if request["role"] != "assistant" or result["role"] != "tool":
            consecutive = 0
            continue
        ident = result["tool_call_id"]
        if not ident or not result["tool_name"] or not request["calls"] or result["effect_disposition"]:
            consecutive = 0
            continue
        try:
            calls = json.loads(request["calls"])
            digest = _argument_digests(calls).get(ident)
        except (ValueError, TypeError, RecursionError):
            digest = None
        if not digest or not isinstance(calls, list) or len(calls) != 1 or ident in seen:
            consecutive = 0
            continue
        seen.add(ident)
        current = (result["tool_name"], digest)
        consecutive = consecutive + 1 if current == previous else 1
        previous = current
        if consecutive >= 3:
            return True
    return False if seen else None


def _sessions(db: sqlite3.Connection, samples: dict, exclusions: Counter) -> None:
    # Ownership loss on restart is a recovery signal, not proof that
    # execution failed. Never infer failure from a running or queued row.
    for table in ("session_admissions", "worker_executions"):
        if "status" in _columns(db, table):
            for (status,) in db.execute(f"SELECT status FROM {table} ORDER BY rowid DESC LIMIT ?", (_EXECUTION_LIMIT,)):
                if status in ("unknown", "terminal"):
                    samples["incomplete_run"].append(status == "unknown")
    groups = defaultdict(list)
    for row in _messages(db):
        groups[row["session_id"]].append(row)
    for rows in groups.values():
        if rows[0]["end_reason"] == "compression":
            continue
        # Start only at an observed user turn, never midway through the tail.
        boundaries = [i for i, row in enumerate(rows) if row["role"] == "user"]
        latencies = []
        for start, end in zip(boundaries, boundaries[1:] + [len(rows)]):
            turn = rows[start:end]
            last = turn[-1]
            reason = _excluded(last["finish_reason"]) or (
                _excluded(last["end_reason"]) if end == len(rows) else None
            )
            if reason:
                exclusions[reason] += 1
                continue
            loop = _loop(turn)
            if loop is not None:
                samples["tool_loop"].append(loop)
            if last["role"] != "assistant" or last["finish_reason"] not in (None, "stop", "end_turn"):
                continue
            if last["has_field"] and last["calls"] not in ("[]", "null", ""):
                continue
            if last["finish_reason"] is None and end == len(rows) and not last["end_reason"]:
                continue  # A live turn might still be streaming.
            if len(turn) >= 3 and turn[-2]["role"] == "tool" and not turn[-2]["effect_disposition"]:
                samples["missing_reply"].append(bool(last["blank"]))
            if len(turn) == 2 and not last["blank"]:
                a, b = hermes_epoch(turn[0]["timestamp"]), hermes_epoch(last["timestamp"])
                if a is not None and b is not None and 0 < b - a <= 3600:
                    latencies.append(b - a)
        # Compare like with like: direct replies in one session only, excluding
        # tools and nonpositive (e.g. batched persistence) timestamp gaps.
        if len(latencies) >= 8:
            baseline, recent = median(latencies[-8:-3]), median(latencies[-3:])
            samples["reply_latency"].append(recent >= max(10, 3 * baseline))


def _cron(db: sqlite3.Connection, samples: dict, exclusions: Counter) -> None:
    columns = _columns(db, "executions")
    optional = [name if name in columns else f"NULL AS {name}" for name in ("scheduled_instant", "delivery_outcome")]
    completed = Counter()
    for job, status, instant, delivery in db.execute(
        f"SELECT job_id, status, {', '.join(optional)} FROM executions ORDER BY rowid DESC LIMIT ?",
        (_EXECUTION_LIMIT,),
    ):
        if status == "cancelled":
            exclusions["user_cancel"] += 1
            continue
        if status in ("completed", "failed", "missed"):
            samples["cron_execution"].append(status != "completed")
        if status == "completed" and job and instant:
            completed[job, instant] += 1
        if delivery in ("delivered", "failed"):
            samples["cron_delivery"].append(delivery == "failed")
    samples["cron_duplicate"].extend(n > 1 for n in completed.values())


def _hooks(home: Path) -> list[bool]:
    path = home / "runtime" / "plugin_host_observations.jsonl"
    if not _regular(home, path):
        raise FileNotFoundError("journal unavailable")
    with path.open("rb") as stream:
        offset = max(0, stream.seek(0, 2) - _JOURNAL_BYTES)
        stream.seek(max(0, offset - 1))
        partial = offset > 0 and stream.read(1) not in (b"\r", b"\n")
        lines = stream.read(_JOURNAL_BYTES).splitlines()
    results = []
    gap = False
    if partial:
        lines = lines[1:]
    for line in lines[-100:]:
        if not line.strip():
            continue
        record = json.loads(line)
        if not isinstance(record, dict) or record.get("schema_version") != "omh_plugin_host_observation/v1":
            raise ValueError("unknown journal record")
        if record.get("event") == "hook_call":
            status = record.get("status")
            if status in ("observed", "blocked"):
                results.append(status == "blocked")
            else:
                gap = True
    # A known gap prevents a clean verdict, without hiding a blocked call.
    return [] if gap and not any(results) else results


def collect_signals(*, hermes_home: Path, omh_home: Path | None = None) -> list[dict]:
    """Observe tail windows only. Do not discover sibling profiles or infer clean runs from missing data."""
    samples: dict[str, list[bool]] = defaultdict(list)
    exclusions: Counter[str] = Counter()
    unavailable = {}
    for path, observe, rules in (
        (hermes_home / "state.db", _sessions, ("tool_loop", "missing_reply", "reply_latency", "incomplete_run")),
        (hermes_home / "cron" / "executions.db", _cron, ("cron_execution", "cron_duplicate", "cron_delivery")),
    ):
        bucket = defaultdict(list)
        omitted = Counter()
        try:
            with _reader(hermes_home, path) as db:
                observe(db, bucket, omitted)
        except FileNotFoundError:
            unavailable.update(dict.fromkeys(rules, "source_missing"))
            continue
        except (OSError, sqlite3.Error, ValueError):
            unavailable.update(dict.fromkeys(rules, "source_unreadable"))
            continue
        samples.update(bucket)
        exclusions.update(omitted)
    if omh_home is not None:
        try:
            samples["plugin_hooks"] = _hooks(omh_home)
        except FileNotFoundError:
            unavailable["plugin_hooks"] = "source_missing"
        except (OSError, ValueError, RecursionError):
            unavailable["plugin_hooks"] = "source_unreadable"
    rows = []
    for rule, (expected, failure) in _RULES.items():
        values = samples[rule]
        failures = sum(values)
        rows.append({
            "rule": rule,
            "status": "suspect" if failures else "passed" if values else "unobserved",
            "expected": expected,
            "actual": failure if failures else expected if values else unavailable.get(rule, "no_observations"),
            "count": failures or len(values),
        })
    for rule, total in sorted(exclusions.items()):
        rows.append({"rule": rule, "status": "excluded", "expected": "outside_scope", "actual": rule, "count": total})
    return rows
