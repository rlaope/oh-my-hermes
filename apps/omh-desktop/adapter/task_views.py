"""Read-only session projections. A checklist and a dependency graph have separate authorities."""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import re
import time
from typing import Any

from omh.plugin_bundle.omh import dag_run, delegation_graph, todo_store
from omh.system.metadata_safety import redact_metadata_text
from omh.system.secure_regular_file import SecureFileError, open_regular_read, read_bounded
from omh.plugin_bundle.omh.native_tools import NATIVE_CANCELLED_REASON

_TODO_STATES = {
    "pending": "pending", "in_progress": "in_progress", "completed": "completed",
    "cancelled": "cancelled", "canceled": "cancelled", "blocked": "blocked",
    "active": "in_progress", "done": "completed",
}
_SUMMARY_LIMIT = 80  # delegation_graph's first clause can end in the middle of a word.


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


def _lane_summary(lane: dict) -> str:
    """Use only OMH's short task clause. Never fall back to a prompt or a handoff."""
    summary = text(lane.get("summary"))
    if not summary or not summary.isprintable() or "```" in summary:
        return ""
    # A lone opaque identifier is not a description. Keep unspaced natural-language text.
    if re.fullmatch(r"[a-zA-Z0-9_./:-]+", summary):
        return ""
    if re.search(r"@|/Users/|/home/|/private/|~/|[A-Za-z]:[\\/]|api-key|--(?:pass|key|auth)\b", summary, re.I):
        return ""
    summary = " ".join(redact_metadata_text(summary, limit=_SUMMARY_LIMIT).split()).rstrip(".")
    title = " ".join(text(lane.get("title")).split()).rstrip(".")
    if summary == "[redacted]" or summary.casefold() == title.casefold():
        return ""
    if len(summary) == _SUMMARY_LIMIT:
        head = summary.rpartition(" ")[0]
        return (head if len(head) >= _SUMMARY_LIMIT // 2 else summary[:-1]).rstrip() + "…"
    return summary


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
    repairs = {}
    for edge in graph.get("edges", []):
        if edge.get("from") not in ids or edge.get("to") not in ids:
            continue
        if edge.get("kind") == "depends_on":
            deps[edge["to"]].append(ids[edge["from"]])
        elif edge.get("kind") == "repair":
            repairs[edge["to"]] = ids[edge["from"]]
    nodes = []
    for lane in lanes:
        status = {"done": "completed", "failed": "failed", "running": "running",
                  "interrupted": "cancelled"}.get(lane.get("state"), "pending")
        if lane.get("status") in ("blocked", "held"):
            status = "blocked"
        node = {"id": lane["dag_node"], "title": lane["title"], "status": status,
                "depends_on": deps[lane["id"]], "role": lane.get("role", ""),
                "reason": lane.get("wait_reason") or lane.get("status", "")}
        if summary := _lane_summary(lane):
            node["summary"] = summary
        if lane["id"] in repairs:
            node["repair_from"] = repairs[lane["id"]]
        if lane.get("session_tail"):
            node["worker"] = lane["session_tail"]
            if lane.get("model") and lane["model"] != "?":
                node["model"] = lane["model"]
                for field in ("effort", "route_backend", "route_label", "route_origin"):
                    if text(lane.get(field)):
                        node[field] = text(lane[field])[:100]
                if lane.get("category_source") in ("route_model_mismatch", "route_option_mismatch"):
                    node["route_mismatch"] = True
        for field in ("elapsed_seconds", "cycle", "handoff_checked", "output_tokens", "ledger_pruned"):
            if field in lane:
                node[field] = lane[field]
        nodes.append(node)
    state = graph.get("dag_state", entry["state"])
    return {"run_id": entry["run"], "name": entry.get("name", ""), "nodes": nodes,
            "verdict": text(graph.get("dag_verdict")), "criteria": text(graph.get("dag_criteria")),
            "status": {"done": "completed", "needs_repair": "blocked", "stopped": "failed"}.get(state, state)}


def read_dag(omh: Path, home: Path, stored: str) -> dict | None:
    return dag_snapshot(omh, home, stored)[0]


def dag_snapshot(omh: Path, home: Path, stored: str) -> tuple[dict | None, dict | None]:
    """The second return value stays in the adapter. Never serialize a raw run to the renderer."""
    if not stored:
        return None, None
    history = delegation_graph.list_dag_history(omh, home, stored, limit=1)
    if history.get("status") != "ok" or not history.get("runs"):
        return None, None
    entry = history["runs"][0]
    graph = delegation_graph.build_dag_history_graph(
        omh, home, stored, owner_session_id=entry["owner_session_id"], run_id=entry["run"],
        expected_omh_home=entry["omh_home"], expected_root=entry["canonical_root"])
    view = dag_view(graph, entry)
    return view, _attempts(omh, graph, view) if view else None


def _attempts(omh: Path, graph: dict, view: dict) -> dict | None:
    """Append observed attempt facts only from the same revision as the authenticated graph."""
    owner, run = graph["owner_session_id"], graph["dag_run"]
    try:
        with open_regular_read(dag_run.record_path(omh, owner, run)) as fd:
            raw = read_bounded(fd, dag_run.MAX_RECORD_BYTES)
            record = json.loads(raw)
    except (OSError, SecureFileError, ValueError, RecursionError):
        return None
    if (not isinstance(record, dict) or record.get("schema_version") != dag_run.DAG_SCHEMA_VERSION
            or record.get("session_id") != owner or record.get("run") != run
            or record.get("updated_at") != graph.get("updated_at") or not dag_run._record_shape_ok(record)):
        return None
    targets = set()
    if graph.get("dag_state") == "needs_repair" and len(record["nodes"]) < dag_run.MAX_NODES:
        # Only settled failures can be repaired. Held dependents and exhausted cycles are ineligible.
        targets = set(dag_run.repair_targets(record, dag_run.derive(record, [], time.time())))
    revision = sha256(raw).digest()
    # Only a cheap hint for the button. On demand, dag_followup rechecks the actual
    # children, budgets, parent lane and available slots against this exact run.
    lanes = [n for n in graph.get("nodes", []) if n.get("dag_node")]
    statuses = {n.get("status") for n in lanes}
    parent_open = set(dag_run.parent_lane_open(record)) if "handed out" in statuses else set()
    settled = any(e["attempts"] and e["attempts"][-1].get("settled_at") for e in record["nodes"])
    if (graph.get("dag_state") == "running" and not any(
            n.get("state") == "running" or (n.get("status") == "handed out" and n["dag_node"] not in parent_open)
            for n in lanes)
            and not statuses.intersection({"stopped", "parked"})
            and ("returned" in statuses or (settled and ("ready" in statuses or parent_open)))):
        view["continue_handle"] = revision.hex()
    rows = {node["id"]: node for node in view["nodes"]}
    for entry in record.get("nodes") or []:
        node = rows.get(entry.get("id"))
        if not node:
            continue
        # The plan owns the category. A model and its outcome need an actual worker.
        node["category"] = entry["category"]
        attempts = entry.get("attempts")
        if not attempts or not isinstance(attempts, list):
            continue
        latest = payload(attempts[-1])
        if type(latest.get("n")) is int and latest["n"] > 0:
            node["attempt"] = latest["n"]
            if text(latest.get("outcome")):
                node["outcome"] = latest["outcome"]
            if type(latest.get("handoff_checked")) is bool:
                node["handoff_checked"] = latest["handoff_checked"]
            if text(latest.get("reason")):
                node["reason"] = redact_metadata_text(latest["reason"], limit=300)
            if dag_run.is_verification(entry) and record.get("criteria"):
                node["checks"] = _checks(record, latest)
                if dag_run.attempt_token(entry) and any(c["check"] for c in node["checks"]):
                    node["runner_checks"] = True
            if node.get("worker") or node.get("runner_checks") or node["id"] in targets:
                node["handle"] = sha256(revision + node["id"].encode()).hexdigest()
            if node["id"] in targets and node["status"] in ("failed", "blocked"):
                node["repairable"] = True
            ended = payload(latest.get("child_exit"))
            if text(ended.get("exit_reason")):
                node["exit"] = ended["exit_reason"][:100]
            if ended.get("truncated") is True:
                node["truncated"] = True
            if latest.get("provider_error") is True:
                node["provider_error"] = True
            if type(latest.get("verify_ran")) is bool:
                node["verify_ran"] = latest["verify_ran"]
            tools = payload(latest.get("child_tools"))
            if tools:
                node["tools"] = {name[:60]: n for name, n in list(tools.items())[:24] if type(n) is int and n > 0}
    return record


def _checks(record: dict, attempt: dict) -> list[dict]:
    """A reported pass on a checked criterion needs an accepted, tree-bound receipt."""
    reads = payload(attempt.get("criteria")) if attempt.get("handoff_checked") is not False else {}
    checks = []
    for item in dag_run.run_criteria(record):
        status = dag_run.checked_status(item, attempt, reads.get(item["id"], "unobserved"))
        checks.append({"id": item["id"], "text": redact_metadata_text(item["text"], limit=400),
                       "check": redact_metadata_text(item.get("check", ""), limit=600),
                       "status": status if status in ("met", "unmet") else "unobserved"})
    return checks
