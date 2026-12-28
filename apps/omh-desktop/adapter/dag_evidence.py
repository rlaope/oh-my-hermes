"""Read commands only for the exact child bound to the selected attempt, on demand."""

from __future__ import annotations

import json
import re
import sqlite3

from omh.plugin_bundle.omh import dag_run, delegation_graph, delegation_ledger, kanban_dag_evidence
from omh.system.metadata_safety import redact_metadata_text
from omh.tui import profile_sessions

from task_views import payload, text


def _child(state, record: dict, entry: dict, node: dict) -> str:
    owner, run = record["session_id"], record["run"]
    ledger = delegation_ledger.read_ledger(state.omh, owner)
    if not ledger or not node.get("worker"):
        return ""
    attempt = entry["attempts"][-1]
    bound = dag_run.bound_children(ledger["children"], run)
    child = dag_run.attempt_child(attempt, bound.get(entry["id"], []))
    if not child or child.get("parent_session_id") != owner:
        return ""
    sid = child["child_session_id"]
    if (child["dag"].get("attempt", attempt["n"]) != attempt["n"] or sid == owner
            or delegation_graph.session_tail(sid) != node["worker"]):
        return ""
    return sid


def _safe(value: str, limit: int) -> str:
    # Keep common credentials out of previews even when they occur outside the visible excerpt.
    if re.search(r"(?i)api-key|--(?:pass|key|auth)\b|://[^/\s]+@|-----BEGIN .*PRIVATE KEY", value):
        return "[redacted]"
    return redact_metadata_text(value, limit=limit)


def _preview(tool: str, command: str, result: dict) -> dict:
    code = result.get("exit_code")
    output = text(result.get("output_tail")) or text(result.get("output")) or text(result.get("error"))
    return {"tool": tool, "command": _safe(command, 600), "exit": code if type(code) is int else None,
            "passed": result["passed"] if type(result.get("passed")) is bool else None,
            "output": _safe(output, len(output))[-1200:]}


def _calls(raw: str) -> dict[str, str]:
    try:
        calls = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        return {}
    pending = {}
    for call in calls if isinstance(calls, list) else []:
        item = payload(call)
        fn = payload(item.get("function")) or item
        if fn.get("name") == "terminal" and (key := text(item.get("id") or item.get("call_id"))):
            pending[key] = text(payload(fn.get("arguments") or fn.get("args")).get("command"))
    return pending


def _rows(db, sid: str, owner: str) -> list[dict]:
    # Hermes versions differ in whether parent_session_id is populated for delegates.
    # Require an independent parent binding from state.db, and reject contradictory bindings.
    columns = {r[1] for r in db.execute("PRAGMA table_info(sessions)")}
    parent = "parent_session_id" if "parent_session_id" in columns else "NULL"
    config = "substr(model_config,1,65536)" if "model_config" in columns else "NULL"
    row = db.execute(f"SELECT {parent}, {config} FROM sessions WHERE id = ?", (sid,)).fetchone()
    if not row or {v for v in (text(row[0]), text(payload(row[1]).get("_delegate_from"))) if v} != {owner}:
        return []
    rows = db.execute("""
        SELECT role, substr(tool_calls,1,65536), tool_call_id, tool_name,
               CASE WHEN role = 'tool' THEN substr(content,1,65536) END
        FROM messages WHERE session_id = ? AND
             ((role = 'assistant' AND tool_calls IS NOT NULL) OR
              (role = 'tool' AND tool_name IN ('terminal','omh_gather_evidence')))
        ORDER BY id DESC LIMIT 96
    """, (sid,)).fetchall()
    commands, pending = [], {}
    for role, raw, key, tool, content in reversed(rows):
        if role == "assistant":
            pending.update(_calls(raw))
        elif tool == "terminal":
            if command := pending.pop(key, ""):
                commands.append(_preview(tool, command, payload(content)))
        else:
            results = payload(content).get("results")
            for result in results if isinstance(results, list) else []:
                if command := text(payload(result).get("command")):
                    commands.append(_preview(tool, command, result))
    return commands[-24:]


def _receipts(state, record, entry):
    """A fast parent lane has no child transcript. Show only its own attempt's recorded checks."""
    dispatch = kanban_dag_evidence._binding(record, entry["id"])
    for item in dag_run.run_criteria(record):
        if not item.get("check"):
            continue
        receipt = kanban_dag_evidence.read_observed_receipt(
            state.omh, dispatch_digest=dispatch, run=record["run"], criterion_id=item["id"])
        if (not receipt or receipt.get("kanban_dispatch") != dispatch or receipt.get("run") != record["run"]
                or receipt.get("node") != entry["id"] or receipt.get("attempt_token") != dag_run.attempt_token(entry)
                or receipt.get("criterion") != item["id"] or receipt.get("check") != item["check"].strip()):
            continue
        row = _preview(receipt["source"], item["check"], receipt)
        row["receipt"] = receipt["status"]
        yield row


def commands_for(state, record: dict, entry: dict, node: dict) -> list[dict]:
    sid = _child(state, record, entry, node)
    rows = []
    if sid:
        try:
            with profile_sessions._store(state.home) as (db, _):
                rows = _rows(db, sid, record["session_id"])
        except (sqlite3.Error, OSError):
            rows = []  # The independent runner receipt can survive a pruned or unavailable child store.
    if node.get("runner_checks"):
        recorded = {row["command"] for row in rows if row["tool"] == "omh_gather_evidence"}
        rows.extend(row for row in _receipts(state, record, entry) if row["command"] not in recorded)
    return rows
