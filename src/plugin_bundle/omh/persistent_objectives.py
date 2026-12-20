"""A profile-local, locked checkpoint for one explicitly enrolled Kanban objective.

Hermes owns the card body, execution and delivery. Only opaque identities,
budgets and links to observed work belong here. The same path must be visible
to the terminal, desktop, gateway and a replacement worker after restart.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import math
from pathlib import Path
import re
import time
from typing import Any, Iterator

from . import persistent_input
from .awareness_delivery import LOCK_MECHANISM_NONE, _awareness_delivery_lock, _write_delivery_record

SCHEMA = "omh_persistent_objective/v1"
PREFIX = "omh-persistent-v2-"
_STATES = {"queued", "running", "paused", "stopped", "completed"}
_UNAVAILABLE = "Persistent checkpoint unavailable. Check the task in Hermes Kanban."
_MAX_SIZE = 131072


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _path(home: str | Path, board: str, key: str) -> Path:
    if (not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", board)
            or not re.fullmatch(PREFIX + "[0-9a-f]{64}", key)):
        raise ValueError("Invalid objective binding.")
    path = Path(home) / "omh-persistent" / (digest(board + "\0" + key) + ".json")
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError(_UNAVAILABLE)
    return path


def _validate(row: dict, identifier: str) -> None:
    try:
        valid = (
            isinstance(row, dict) and row["schema_version"] == SCHEMA and row["id"] == identifier
            and row["state"] in _STATES and isinstance(row["profile"], str)
            and re.fullmatch(r"(?:t_[0-9a-f]{4,64})?", row["task_id"])
            and all(re.fullmatch("[0-9a-f]{64}", row[k]) for k in ("source", "body"))
            and all(type(row[k]) is int and 0 <= row[k] <= limit for k, limit in (
                ("attempts", 2), ("turns", 500), ("max_turns", 500), ("max_seconds", 86400)))
            and row["max_turns"] and row["max_seconds"]
            and all(type(row[k]) in (float, int) and math.isfinite(row[k]) and row[k] >= 0
                    for k in ("started", "last_write"))
            and all(isinstance(row[k], list) and len(row[k]) <= 48 for k in ("runs", "sessions", "pending"))
            and all(isinstance(v, str) and len(v) <= 256 for v in row["sessions"] + row["pending"])
            and ("active_session" not in row or row["active_session"] in row["sessions"])
            and all(isinstance(run, dict) and run["session"] in row["sessions"]
                    and re.fullmatch("[a-z0-9][a-z0-9-]{0,31}", run["run"]) for run in row["runs"])
            and type(row["code"]) is bool and isinstance(row["strategy"], str)
            and isinstance(row["reason"], str) and isinstance(row["dispatch"], str)
        )
    except (TypeError, KeyError, OverflowError):
        valid = False
    if not valid:
        raise ValueError(_UNAVAILABLE)


def snapshot(home: str | Path, board: str, key: str) -> dict | None:
    path = _path(home, board, key)
    try:
        with path.open("rb") as handle:
            raw = handle.read(_MAX_SIZE + 1)
        if len(raw) > _MAX_SIZE:
            raise ValueError(_UNAVAILABLE)
        row = json.loads(raw)
        _validate(row, path.stem)
        return row
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        raise ValueError(_UNAVAILABLE) from None


@contextmanager
def checkpoint(home: str | Path, board: str, key: str, *, initial: dict | None = None) -> Iterator[dict[str, Any]]:
    """Commit mutations only on normal return. Refuse to work without a cross-process lock."""
    path = _path(home, board, key)
    try:
        with _awareness_delivery_lock(path, timeout_seconds=1) as mechanism:
            if mechanism == LOCK_MECHANISM_NONE:
                raise ValueError(_UNAVAILABLE)
            row = snapshot(home, board, key)
            before = json.dumps(row, sort_keys=True)
            if row is None:
                if initial is None:
                    raise ValueError(_UNAVAILABLE)
                row = dict(initial, id=path.stem, schema_version=SCHEMA)
            yield row
            _validate(row, path.stem)
            after = json.dumps(row, sort_keys=True)
            if len(after) > _MAX_SIZE:
                raise ValueError(_UNAVAILABLE)
            if before != after:
                _write_delivery_record(path, row)
    except (OSError, RecursionError):
        raise ValueError(_UNAVAILABLE) from None


def enrol(home: Path, board: str, key: str, profile: str, session: str, body: str, limits: dict) -> None:
    """Reserve before submission. A repeated create cannot refresh a budget or revive a stopped job."""
    initial = dict(profile=profile, source=digest(session), body=digest(body), task_id="", state="queued",
                   strategy="initial", attempts=0, sessions=[], runs=[], dispatch="", reason="", pending=[],
                   max_turns=limits["rounds"], max_seconds=limits["minutes"] * 60, turns=0,
                   started=0, code=False, last_write=0)
    with checkpoint(home, board, key, initial=initial) as row:
        if any(row[k] != initial[k] for k in ("source", "profile", "body")):
            raise ValueError(_UNAVAILABLE)
        if row["state"] == "stopped":
            raise ValueError("This objective was stopped. Enter a new objective to start again.")


def bind(home: str | Path, board: str, key: str, task_id: str) -> dict:
    with checkpoint(home, board, key) as row:
        if not task_id or row["task_id"] not in ("", task_id):
            raise ValueError("Persistent task identity changed. Check Hermes Kanban.")
        row["task_id"] = task_id
    return row


def exhausted(row: dict, now: float) -> bool:
    return row["turns"] >= row["max_turns"] or bool(
        row["started"] and not 0 <= now - row["started"] < row["max_seconds"])


def control(home: str | Path, board: str, key: str, action: str) -> dict:
    with checkpoint(home, board, key) as row:
        if action == "stop" and row["state"] != "completed":
            row.update(state="stopped", reason="Stopped by user")
        elif action == "pause" and row["state"] in ("running", "queued", "paused"):
            row.update(state="paused", reason="Paused by user")
        elif (action == "resume" and row["state"] == "paused" and not row["pending"]
              and not exhausted(row, time.time()) and persistent_input.policy(home) != "off"):
            row.update(state="queued", reason="")
        else:
            raise ValueError("Cannot change this objective. Check its budget, pending work and status in Kanban.")
    return row
