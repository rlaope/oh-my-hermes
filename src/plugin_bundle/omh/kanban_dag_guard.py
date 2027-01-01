"""Opt-in verification guard for DAGs defined by a dispatched Hermes Kanban worker."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any
import time

from . import dag_run, persistent_claim, persistent_objectives, runtime_paths
from .kanban_board_reader import conversation_session_ids
from .kanban_dag_evidence import verify_observed_criteria
from .runtime_reader import reading_session_id


def dispatch_binding(*, board: str, db: str | Path, task_id: str, kanban_run_id: str | int) -> str:
    """Deterministic SHA-256 fingerprint for one native Kanban dispatch."""
    canonical_db = os.path.realpath(str(db)) if str(db) else ""
    return hashlib.sha256(json.dumps([str(board), canonical_db, str(task_id), str(kanban_run_id)]).encode()).hexdigest()


def worker_binding(args: Mapping[str, object] | None = None, *, hermes_home: str | Path | None = None) -> str:
    """Fingerprint the native dispatch, never a run id supplied in tool arguments.

    Hermes pins worker calls to HERMES_KANBAN_DB even for an explicit board.
    Its ownership helper excludes child and cron contexts that inherit that pin.
    Older hosts without the helper cannot establish a binding.
    """
    if os.environ.get("OMH_KANBAN_DAG_GUARD", "").strip().lower() != "on":
        if not os.environ.get("HERMES_KANBAN_TASK"):
            return ""
        try:
            home = Path(hermes_home) if hermes_home else runtime_paths.default_hermes_home()
            claim = persistent_claim.current(home)
            target = str((args or {}).get("task_id") or "").strip()
            if not claim or (target and target != claim.task):
                return ""
            return dispatch_binding(board=claim.board, db=claim.db, task_id=claim.task, kanban_run_id=claim.run)
        except (ValueError, OSError, sqlite3.Error):
            return ""
    try:
        from agent.delegation_context import owned_kanban_task
    except ImportError:
        return ""
    task = owned_kanban_task()
    run = os.environ.get("HERMES_KANBAN_RUN_ID", "").strip()
    board = os.environ.get("HERMES_KANBAN_BOARD", "").strip()
    db = os.environ.get("HERMES_KANBAN_DB", "").strip()
    if not task or not run.isascii() or not run.isdecimal() or not board or not db:
        return ""
    target = str((args or {}).get("task_id") or "").strip()
    if target and target != task:
        return ""
    return dispatch_binding(board=board, db=db, task_id=task, kanban_run_id=run)


# The two worker calls that hand the card's final artifact on: completion, and
# the review handoff that ends the worker turn and wakes the reviewer (#3649).
GUARDED_TOOLS = frozenset({"kanban_complete", "kanban_request_review"})


def completion_directive(
    *, tool_input: object, session_id: str, omh_home: str, hermes_home: str, tool_name: str = "kanban_complete",
) -> dict[str, str] | None:
    """Only the live verify nodes of runs bound at define can hold completion or the final review handoff."""
    if tool_name not in GUARDED_TOOLS:
        return None
    binding = worker_binding(tool_input if isinstance(tool_input, Mapping) else {}, hermes_home=hermes_home)
    if not binding or not session_id:
        return None

    durable = reading_session_id(hermes_home, session_id)
    if not durable:
        return None
    # The objective gate below this one checks every replacement, including
    # its independent review and the original criteria. An unrelated DAG
    # or an unconfirmed successor can never retire a verification obligation.
    retired = set()
    try:
        claim = persistent_claim.current(Path(hermes_home))
        if claim:
            row = persistent_objectives.snapshot(hermes_home, claim.board, claim.key)
            if row and row["dispatch"] == binding:
                retired = {(r["session"], r["run"]) for r in row["runs"] if r.get("successor")}
    except (OSError, ValueError, sqlite3.Error):
        return {"action": "block", "message": "Could not confirm the current persistent claim."}
    for segment in sorted({durable, *conversation_session_ids(hermes_home, durable)}):
        for record, path in dag_run.session_runs(Path(omh_home), segment):
            if (segment, record.get("run")) in retired:
                continue
            if (record.get("kanban_dispatch") != binding or record.get("cancelled_at") is not None
                    or record.get("session_id") != segment or path.stem != record["run"]):
                continue
            refusal = _verification_refusal(
                record, tool_name=tool_name, omh_home=omh_home, hermes_home=hermes_home,
                board_slug=os.environ.get("HERMES_KANBAN_BOARD", "").strip(),
                task_id=os.environ.get("HERMES_KANBAN_TASK", "").strip(),
                kanban_run=os.environ.get("HERMES_KANBAN_RUN_ID", "").strip(),
                workspace=str(record.get("workspace_root") or "") or os.getcwd(),
            )
            if refusal:
                return refusal
    return None


def recovery_allowed(
    *, omh_home: Path, hermes_home: Path, board: str, db: Path, task_id: str, run_id: int, workspace: str,
) -> bool:
    """The loop has no worker environment. Match the original dispatch across session changes."""
    binding = dispatch_binding(board=board, db=db, task_id=task_id, kanban_run_id=run_id)
    root = omh_home / "runtime" / dag_run.DAG_DIRNAME
    try:
        root.lstat()
    except FileNotFoundError:
        return True  # no DAG store in this home
    if root.is_symlink():
        return False
    for record, path in dag_run._home_runs(omh_home):
        if record is None:
            return False  # the ordinary listing would discard an unreadable obligation
        if record.get("kanban_dispatch") != binding or record.get("cancelled_at") is not None:
            continue
        if not record.get("session_id") or path != dag_run.record_path(omh_home, record["session_id"], record["run"]):
            return False
        if _verification_refusal(
            record, tool_name="kanban_complete", omh_home=str(omh_home), hermes_home=str(hermes_home),
            board_slug=board, task_id=task_id, kanban_run=str(run_id), workspace=record.get("workspace_root") or workspace,
        ):
            return False
    return True


def _verification_refusal(
    record: dict[str, Any], *, tool_name: str, omh_home: str, hermes_home: str,
    board_slug: str, task_id: str, kanban_run: str, workspace: str,
) -> dict[str, str] | None:
    # Child activity cannot accept a node. Only a recorded settlement can.
    states = dag_run.derive(record, [], time.time())
    has_observed = any(item.get("check") for item in dag_run.run_criteria(record))
    for node in record["nodes"]:
        if not dag_run.is_verification(node):
            continue
        node_state = states[node["id"]]["state"]
        if node_state not in ("accepted", "superseded"):
            return {
                "action": "block",
                "message": (
                    f"OMH blocked {tool_name}. Run {record['run']} still needs an accepted attempt "
                    f"for verification node {node['id']}. Check omh_dag action=status run={record['run']} "
                    "and settle the verifier before retrying. If it cannot run, report the hold with kanban_block kind=needs_input."
                ),
            }
        if node_state == "accepted" and has_observed:
            ev_reason, ev_ids, _ = verify_observed_criteria(
                record,
                node,
                omh_home=omh_home,
                workspace=workspace,
                board=board_slug,
                task_id=task_id,
                kanban_run_id=kanban_run,
                hermes_home=hermes_home,
            )
            if ev_reason:
                return {
                    "action": "block",
                    "message": (
                        f"OMH blocked {tool_name}. Run {record['run']} verification node {node['id']} "
                        f"lacks valid observed runner evidence for criteria {', '.join(ev_ids)} ({ev_reason}) "
                        "on the current workspace tree. Re-run the declared checks through a trusted runner "
                        "for the current attempt and settle again, or report the hold with kanban_block kind=needs_input."
                    ),
                }
    return None
