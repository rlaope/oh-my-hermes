"""Small, display-only Persistent history beside the authoritative checkpoint."""

from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path

from omh.plugin_bundle.omh import persistent_input
from omh.plugin_bundle.omh.awareness_delivery import (
    LOCK_MECHANISM_NONE,
    _awareness_delivery_lock,
    _write_delivery_record,
)

_SCHEMA = "omh_desktop_timeline/v1"
_STATES = {"armed", "active", "waiting", "paused", "done", "stopped"}
_MAX_EVENTS = 96


def session_cost(home: Path, omh: Path, stored: str) -> dict:
    """Use the same parent and delegated sessions as the foreground spend guard."""
    from omh.plugin_bundle.omh import delegation_graph, persistent_evidence
    from omh.plugin_bundle.omh.tools import dag_tool

    try:
        sessions = persistent_evidence._segments(home, stored)
        children = dag_tool._children(omh, sessions, home)
        usage = delegation_graph.run_usage(home, [stored, *(c["child_session_id"] for c in children)])
        amount = (usage or {}).get("cost_usd")
        if type(amount) in (int, float) and math.isfinite(amount) and amount >= 0:
            return {"usd": amount, "estimated": bool(usage.get("cost_estimated")),
                    "partial": any(usage.get(k) for k in ("cost_partial", "children_unrecorded", "children_unread"))}
    except (OSError, ValueError, TypeError, RuntimeError, KeyError, OverflowError, sqlite3.Error):
        pass
    return {}


def _event(row: dict) -> dict:
    # Only allow non-sensitive transition metadata back across the IPC boundary.
    if not isinstance(row, dict) or row.get("state") not in _STATES:
        raise ValueError("Unknown transition")
    result = {"state": row["state"]}
    for name in ("round", "elapsed", "steps", "revision"):
        value = row.get(name)
        if type(value) is not int or not 0 <= value < 2**53:
            raise ValueError("Invalid counter")
        result[name] = value
    cost = row.get("cost")
    if isinstance(cost, dict):
        usd = cost.get("usd")
        if type(usd) in (int, float) and math.isfinite(usd) and usd >= 0:
            result["cost"] = {"usd": usd, "partial": cost.get("partial") is True,
                              "estimated": cost.get("estimated") is True}
    return result


class Timeline:
    def __init__(self, omh, home, stored):
        self.omh, self.home, self.stored = omh, home, stored
        self.key = None
        self.events = []
        self.cost = {}
        self.saved = True

    def _merge(self, checkpoint: Path, started, row, restoring) -> list:
        path = checkpoint.with_suffix(".desktop-history")
        if any(p.is_symlink() for p in (path, path.parent, path.parent.parent, checkpoint)):
            raise ValueError("Unsafe history path")
        with _awareness_delivery_lock(path, timeout_seconds=0.1) as mechanism:
            if mechanism == LOCK_MECHANISM_NONE:
                raise ValueError("History unavailable")
            try:
                with path.open("rb") as stream:
                    data = json.loads(stream.read(32769))
                if not isinstance(data, dict) or data.get("schema_version") != _SCHEMA:
                    raise ValueError("Invalid history")
            except FileNotFoundError:
                data = {}
            rows = []
            if data.get("started") == started:
                rows = [_event(r) for r in data["events"][-_MAX_EVENTS:]]
            # Opening an old checkpoint cannot establish when that goal finished.
            if restoring or (rows and rows[-1]["revision"] >= row["revision"]):
                return rows
            with checkpoint.open("rb") as stream:
                current = json.loads(stream.read(32769))
            if (current.get("started"), current.get("revision")) != (started, row["revision"]):
                raise ValueError("Checkpoint changed")
            rows.append(row)
            rows = rows[-_MAX_EVENTS:]
            _write_delivery_record(path, {"schema_version": _SCHEMA, "started": started, "events": rows}, compact=True)
            return rows

    def project(self, mode, view, *, restoring=False):
        if not view or not self.omh or not self.home or not self.stored:
            return view
        record = getattr(mode, "_record", {})
        started = record.get("started")
        state = view.get("state")
        if started is None or state not in _STATES:
            return view
        revision = record.get("revision", 0)
        key = (started, state, view["rounds"], record.get("steps", 0))
        if key != self.key:
            previous = self.key
            if not previous or previous[0] != started:
                self.events = []
            if restoring and state in ("done", "stopped"):
                self.cost = {}
            elif not previous or previous[:3] != key[:3]:
                self.cost = session_cost(self.home, self.omh, self.stored)
            self.key = key
            row = {"round": view["rounds"], "state": state, "elapsed": view["elapsed_seconds"],
                   "steps": key[-1], "revision": revision}
            if self.cost:
                row["cost"] = self.cost
            try:
                path = persistent_input.state_path(self.omh, self.home, self.stored)
                self.events = self._merge(path, started, row, restoring)
                self.saved = True
            except (OSError, KeyError, TypeError, ValueError, AttributeError, RecursionError, OverflowError):
                self.saved = False
                if not restoring:
                    self.events = [*self.events, row][-_MAX_EVENTS:]
        result = {**view, "timeline": self.events, "timeline_saved": self.saved, "session_cost": self.cost,
                  "spend_limit": record.get("limits", {}).get("spend")}
        if state in ("done", "stopped"):
            end = self.events[-1] if self.events else {}
            matching = end.get("revision") == revision and end.get("state") == state
            result["duration_seconds"] = end.get("elapsed") if matching else None
            result["session_cost"] = end.get("cost", {}) if matching else {}
            result["elapsed_seconds"] = result["duration_seconds"]
        return result
