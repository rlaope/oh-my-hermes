"""Read-only session projections. A checklist and a dependency graph have separate authorities."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from omh.plugin_bundle.omh import dag_run, delegation_graph, todo_store
from omh.system.secure_regular_file import SecureFileError, open_regular_read, read_bounded
from omh.plugin_bundle.omh.native_tools import NATIVE_CANCELLED_REASON

_TODO_STATES = {
    "pending": "pending", "in_progress": "in_progress", "completed": "completed",
    "cancelled": "cancelled", "canceled": "cancelled", "blocked": "blocked",
    "active": "in_progress", "done": "completed",
}


def text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def payload(value: Any) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return {}
    return value if isinstance(value, dict) else {}


class Checklist:
    """Never merge tool.start arguments. A revisioned clear also outranks older disk records."""

    def __init__(self):
        self.rows: list[dict] = []
        self.revision = -1
        self.native = False

    def update(self, result: Any) -> bool:
        data = payload(result)
        todos = data.get("todos")
        if not isinstance(todos, list) or data.get("error") or data.get("success") is False:
            return False
        revision = data.get("revision")
        if revision is not None and (type(revision) is not int or revision < 0):
            return False
        if revision == 0 and not todos:
            return False
        if self.revision >= 0 and (revision is None or revision <= self.revision):
            return False
        rows, ids = [], set()
        for item in todos:
            if not isinstance(item, dict):
                return False
            content = text(item.get("content"))
            status = _TODO_STATES.get(text(item.get("status")))
            key = text(item.get("id"))
            if not content or not status or not key or key in ids:
                return False
            ids.add(key)
            row = {"id": key, "content": content, "status": status}
            if parent := text(item.get("parent")):
                row["parent"] = parent
            if reason := text(item.get("blocked_reason")):
                row["reason"] = reason
            rows.append(row)
        self.native = True
        self.rows = rows
        if revision is not None:
            self.revision = revision
        return True

    def restore(self, history: list, snapshot: Any) -> None:
        if self.update(snapshot):
            return
        for row in history:
            if (isinstance(row, dict) and row.get("role") == "tool" and not row.get("is_error")
                    and row.get("name") in ("todo", "todo_list")):
                self.update(row.get("result", row.get("content")))

    def project(self, omh: Path, home: Path, stored: str) -> None:
        if not stored or self.native:
            return
        record = todo_store.read_todo_record(omh, stored, hermes_home=home)
        self.rows = []
        if (not record or record.get("schema_version") != todo_store.TODO_SCHEMA_VERSION
                or record.get("session_ref") not in todo_store.todo_session_lineage(stored, hermes_home=home)):
            return
        try:
            items = todo_store.validate_todo_items(record.get("items"))
        except (ValueError, TypeError):
            return
        rows: list[dict] = []
        ancestors = {}
        for pos, item in enumerate(items):
            key = f"omh-{pos + 1}"
            state = _TODO_STATES.get(item["state"], "pending")
            reason = item.get("blocked_reason")
            if reason == NATIVE_CANCELLED_REASON:
                state = "cancelled"
            elif reason and state != "completed":
                state = "blocked"
            row = {"id": key, "content": item["text"], "status": state}
            if reason:
                row["reason"] = reason
            depth = item.get("depth", 0)
            if depth and depth - 1 in ancestors:
                row["parent"] = ancestors[depth - 1]
            ancestors[depth] = key
            rows.append(row)
        self.rows = rows


def dag_view(graph: dict, entry: dict) -> dict | None:
    """Keep real dependency edges. A returned child still awaits its parent's verdict."""
    if (graph.get("missing") or graph.get("dag_run") != entry["run"]
            or graph.get("owner_session_id") != entry["owner_session_id"]):
        return None
    lanes = [n for n in graph.get("nodes", []) if n.get("dag_node")]
    ids = {n["id"]: n["dag_node"] for n in lanes}
    if not lanes:
        return None
    deps: dict[str, list[str]] = {key: [] for key in ids}
    for edge in graph.get("edges", []):
        if edge.get("kind") == "depends_on" and edge.get("from") in ids and edge.get("to") in ids:
            deps[edge["to"]].append(ids[edge["from"]])
    nodes = []
    for lane in lanes:
        status = {"done": "completed", "failed": "failed", "running": "running",
                  "interrupted": "cancelled"}.get(lane.get("state"), "pending")
        if lane.get("status") in ("blocked", "held"):
            status = "blocked"
        node = {"id": lane["dag_node"], "title": lane["title"], "status": status,
                "depends_on": deps[lane["id"]], "role": lane.get("role", ""),
                "reason": lane.get("wait_reason") or lane.get("status", "")}
        if lane.get("session_tail"):
            node["worker"] = lane["session_tail"]
            if lane.get("model") and lane["model"] != "?":
                node["model"] = lane["model"]
        for field in ("elapsed_seconds", "cycle", "handoff_checked", "output_tokens", "ledger_pruned"):
            if field in lane:
                node[field] = lane[field]
        nodes.append(node)
    state = graph.get("dag_state", entry["state"])
    return {"run_id": entry["run"], "name": entry.get("name", ""), "nodes": nodes,
            "status": {"done": "completed", "needs_repair": "blocked", "stopped": "failed"}.get(state, state)}


def read_dag(omh: Path, home: Path, stored: str) -> dict | None:
    if not stored:
        return None
    history = delegation_graph.list_dag_history(omh, home, stored, limit=1)
    if history.get("status") != "ok" or not history.get("runs"):
        return None
    entry = history["runs"][0]
    graph = delegation_graph.build_dag_history_graph(
        omh, home, stored, owner_session_id=entry["owner_session_id"], run_id=entry["run"],
        expected_omh_home=entry["omh_home"], expected_root=entry["canonical_root"])
    view = dag_view(graph, entry)
    if view:
        _attempts(omh, graph, view)
    return view


def _attempts(omh: Path, graph: dict, view: dict) -> None:
    """Append observed attempt facts only from the same revision as the authenticated graph."""
    owner, run = graph["owner_session_id"], graph["dag_run"]
    try:
        with open_regular_read(dag_run.record_path(omh, owner, run)) as fd:
            record = json.loads(read_bounded(fd, dag_run.MAX_RECORD_BYTES))
    except (OSError, SecureFileError, ValueError, RecursionError):
        return
    if (not isinstance(record, dict) or record.get("schema_version") != dag_run.DAG_SCHEMA_VERSION
            or record.get("session_id") != owner or record.get("run") != run
            or record.get("updated_at") != graph.get("updated_at")):
        return
    rows = {node["id"]: node for node in view["nodes"]}
    for entry in record.get("nodes") or []:
        node = rows.get(entry.get("id"))
        attempts = entry.get("attempts")
        if not node or not attempts or not isinstance(attempts, list):
            continue
        latest = payload(attempts[-1])
        if type(latest.get("n")) is int and latest["n"] > 0:
            node["attempt"] = latest["n"]
            if text(latest.get("outcome")):
                node["outcome"] = latest["outcome"]
            if type(latest.get("handoff_checked")) is bool:
                node["handoff_checked"] = latest["handoff_checked"]
            if text(latest.get("reason")):
                node["reason"] = latest["reason"][:300]
