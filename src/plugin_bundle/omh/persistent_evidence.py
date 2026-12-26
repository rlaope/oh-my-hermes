"""Read existing Hermes usage and DAG receipts before another foreground turn is admitted."""
from __future__ import annotations

from collections.abc import Mapping
import math
import os
from pathlib import Path
import sqlite3
from typing import Any

from . import dag_run, delegation_graph, kanban_dag_evidence
from .kanban_board_reader import conversation_session_ids
from .runtime_reader import reading_session_id
from .tools import dag_tool


def _segments(hermes: Path, session: str) -> list[str]:
    durable = reading_session_id(hermes, session)
    if not durable:
        raise ValueError("unknown parent")
    return sorted({durable, *conversation_session_ids(hermes, durable)})


def spend_hold(hermes: Path, home: Path, session: str, cap: float) -> str:
    """Conservative ceiling on recorded session + child usage, including work before activation."""
    unknown = "Spend evidence incomplete"
    if cap == 0:
        return "Spend limit reached"
    try:
        segments = _segments(hermes, session)
        children = dag_tool._children(home, segments, hermes)
        usage = delegation_graph.run_usage(hermes, [session, *(c["child_session_id"] for c in children)])
        if (not usage or usage.get("cost_partial") or usage.get("children_unrecorded")
                or usage.get("children_unread") or usage.get("priced") != usage.get("children")):
            return unknown
        cost = usage.get("cost_usd")
        if type(cost) not in (int, float) or not math.isfinite(cost) or cost < 0:
            return unknown
        return "Spend limit reached" if cost >= cap else ""
    except (OSError, ValueError, TypeError, RuntimeError, KeyError, sqlite3.Error):
        return unknown


def _reviewed(record: Mapping[str, Any], derived: Mapping[str, Any], since: float) -> bool:
    """Cover every current producer with an accepted, independently returned read-only review."""
    nodes = record["nodes"]
    builders = {n["id"] for n in nodes if dag_run.is_producer(n) and derived[n["id"]]["state"] != "superseded"}
    writers = {(derived[key].get("child") or {}).get("child_session_id") for key in builders}
    reviewers = []
    for node in nodes:
        row = derived[node["id"]]
        if (dag_run.node_role(node) != "review" or node["write_scope"] or row["state"] != "accepted"
                or dag_run.handoff_unchecked(node)):
            continue
        attempt = node["attempts"][-1]
        child = row.get("child") or {}
        identity = child.get("child_session_id")
        if (not identity or identity in writers or not dag_run._observed_return(attempt, child)
                or attempt.get("handed_out_at", 0) < since):
            continue
        reviewers.append(node)
    skipped = {key for key, row in derived.items() if row["state"] == "superseded"}
    return bool(reviewers) and not dag_run.verification_misses(nodes, reviewers, skip=skipped)


def assess(hermes: Path, home: Path, session: str, runs: list[str], now: float,
           since: float, *, allow_replan: bool = False) -> tuple[str, str, str]:
    """Return a hold, a next step or a verified verdict. Never infer success from assistant text."""
    try:
        segments = _segments(hermes, session)
        children = dag_tool._children(home, segments, hermes)
        action = ""
        review = "passed"
        for run in runs:
            found = dag_tool._find(home, segments, run)
            if not found:
                return "hold", "Run evidence unavailable", "pending"
            record, path = found
            if (record.get("session_id") not in segments
                    or path != dag_run.record_path(home, record["session_id"], run)):
                return "hold", "Session mismatch", "pending"
            derived = dag_tool.derive_for_dispatch(record, children, now, home)
            state = dag_run.run_state(record, derived)
            if state in ("paused", "cancelled") or dag_run.stopped_nodes(record, derived):
                return "hold", "Run paused or stopped", "pending"
            if any(row["state"] == "running" for row in derived.values()):
                return "wait", "Waiting for delegated work", "pending"
            if any(row["state"] == "parked" for row in derived.values()) and not dag_run.offerable(record, derived, now):
                return "wait", "Waiting for an external result", "pending"
            if state != "done" and dag_tool._spend_blocked_reason(hermes, record, children):
                return "hold", "Check the DAG spending limit and recorded usage", "pending"
            if state == "stopped":
                if allow_replan and dag_run.unresolved_diagnostics(record, derived)["exhausted_roots"]:
                    return "replan", record["session_id"], "pending"
                available = dag_run.continuation_status(record, derived)
                if not available["available"]:
                    return "hold", f"Run stopped ({available['reason']})", "pending"
                action = dag_run.continuation_guidance(run)
                review = "pending"
            elif state == "done":
                verified = dag_run.goal_verdict(record, derived)[0] == "verified"
                if verified and any(c.get("check") for c in dag_run.run_criteria(record)):
                    for node in record["nodes"]:
                        if not dag_run.is_verification(node) or derived[node["id"]]["state"] != "accepted":
                            continue
                        reason, _, _ = kanban_dag_evidence.verify_observed_criteria(
                            record, node, omh_home=home, workspace=record.get("workspace_root") or os.getcwd(),
                            board=os.environ.get("HERMES_KANBAN_BOARD", ""),
                            task_id=os.environ.get("HERMES_KANBAN_TASK", ""),
                            kanban_run_id=os.environ.get("HERMES_KANBAN_RUN_ID", ""),
                            hermes_home=hermes)
                        if reason:
                            return "hold", "Declared check evidence is no longer current", "pending"
                checked = _reviewed(record, derived, since)
                if not (verified and checked):
                    if dag_run.extend_rounds_left(record) <= 0 or len(record["nodes"]) >= dag_run.MAX_NODES:
                        return "hold", "Verification or review missing and no extension remains", "pending"
                    review = "passed" if checked and review == "passed" else "pending"
                    action = (f"Check omh_dag action=status run={run}. Extend that run for the missing independent "
                              "read-only review or verification, respecting the remaining limits.")
            else:
                review = "pending"
                action = (f"Read omh_dag action=status run={run}. Settle any returned work first. "
                          "Continue the next safe step without duplicating a dispatch.")
        if action:
            return "continue", action, review
        return "verified", "Verification and independent review passed", review
    except (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError, sqlite3.Error, dag_run.DagRefusal):
        return "hold", "Could not verify the current run", "pending"
