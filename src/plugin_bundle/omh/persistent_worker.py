"""Apply one objective's authority, budgets and evidence to its owned Hermes worker.

All clocks and continuations are Hermes'. No scheduling or synthetic tool
receipts. Only real tool calls may add a DAG or authorize a terminal handoff.
"""
from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path
import sqlite3
import time

from . import dag_run, persistent, persistent_background, persistent_claim, persistent_evidence, persistent_input
from . import persistent_objectives as objectives
from . import persistent_progress, runtime_paths
from .kanban_dag_guard import GUARDED_TOOLS, dispatch_binding
from .runtime_reader import reading_session_id
from .tools import dag_tool

_FAULTS = (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError, OverflowError, sqlite3.Error, dag_run.DagRefusal)
_HOLD = "Persistent checkpoint or claim unavailable. Check this card in Hermes Kanban before continuing."


def _block(message: str) -> dict[str, str]:
    return {"action": "block", "message": message}


def _pause(row: dict, reason: str) -> dict[str, str]:
    row.update(state="paused", reason=reason)
    return _block(reason)


def _binding(claim: persistent_claim.Claim) -> str:
    return dispatch_binding(board=claim.board, db=claim.db, task_id=claim.task, kanban_run_id=claim.run)


def _policy(row: dict, hermes: Path, now: float) -> str:
    if row["state"] not in ("queued", "running"):
        return "Persistent objective is on hold or closed. Check the card before continuing."
    try:
        limits = persistent_background.limits(hermes)
    except ValueError as exc:
        return str(exc)
    row["max_turns"] = min(row["max_turns"], limits["rounds"])
    row["max_seconds"] = min(row["max_seconds"], limits["minutes"] * 60)
    if row["started"] and not 0 <= now - row["started"] < row["max_seconds"]:
        return "Persistent objective time limit reached."
    if row["turns"] > row["max_turns"]:
        return "Persistent objective turn limit reached."
    return ""


def _assess(row: dict, hermes: Path, home: Path, session: str, now: float) -> tuple[str, str]:
    if not row["runs"]:
        if row["code"]:
            return "continue", "Use omh_dag for the changes, independent read-only review and verification."
        return "report", ""
    action, message, review = persistent_progress.advance(
        hermes, home, session, row["runs"], now, row["last_write"] or row["started"],
        objective=row["id"], dispatch=row["dispatch"], may_replan=not objectives.exhausted(row, now))
    row["review"] = review
    row["attempts"] = sum("successor" in link for link in row["runs"])
    if row["attempts"]:
        row["strategy"] = next((link["strategy"] for link in reversed(row["runs"]) if "strategy" in link), "initial")
    return action, message


def turn(hermes_home: str, omh_home: str, session: str, turn_id: object) -> dict[str, str] | None:
    if not os.environ.get("HERMES_KANBAN_TASK"):
        return None
    try:
        hermes = Path(hermes_home)
        claim = persistent_claim.current(hermes)
        if not claim:
            return None
        durable = reading_session_id(hermes, session)
        if not durable or not turn_id:
            return _block(_HOLD)
        binding = _binding(claim)
        stamp = objectives.digest(f"{binding}\0{turn_id}")
        now = time.time()
        with objectives.checkpoint(hermes, claim.board, claim.key) as row:
            if problem := _policy(row, hermes, now):
                return _pause(row, problem) if row["state"] in ("running", "queued") else _block(problem)
            if row["pending"]:
                return _pause(row, "Previous tool delivery is uncertain. Inspect the card before retrying.")
            if row.get("turn") != stamp:
                if objectives.exhausted(row, now):
                    return _pause(row, "Persistent objective budget exhausted.")
                row["turns"] += 1
                row["turn"] = stamp
            if durable not in row["sessions"]:
                if len(row["sessions"]) >= 48:
                    return _pause(row, "Persistent session limit reached.")
                row["sessions"].append(durable)
            replacing = bool(row["dispatch"] and row["dispatch"] != binding)
            if replacing and row["code"] and not row["runs"]:
                return _pause(row, "Check previous changes before starting a replacement worker.")
            row.update(dispatch=binding, task_id=claim.task, active_session=durable,
                       started=row["started"] or now, state="running")
            action, next_step = _assess(row, hermes, Path(omh_home), durable, now)
            if action == "hold":
                return _pause(row, next_step)
            resumed = " Recovered after an interruption. Inspect prior work before acting. Do not repeat it." if replacing else ""
            return {"context": (
                f"Persistent objective {row['id'][:12]} · {row['turns']}/{row['max_turns']} turns · "
                f"{len(row['sessions'])} sessions · {len(row['runs'])} DAGs · strategy {row['strategy']}."
                f"{resumed} {persistent.CYCLE_GUIDANCE}{next_step} If approval or a required tool is missing, use kanban_block kind=needs_input. Do not create another goal.")}
    except _FAULTS:
        return _block(_HOLD)


def settlement_hint(hermes_home: str, omh_home: str, session: str, prior: str) -> str:
    """Prefer the new plan over another repair of a verifier that already spent its allowance."""
    if not os.environ.get("HERMES_KANBAN_TASK"):
        return ""
    try:
        hermes = Path(hermes_home)
        claim = persistent_claim.current(hermes)
        if not claim or persistent_input.policy(hermes) == "off":
            return ""
        row = objectives.snapshot(hermes, claim.board, claim.key)
        if (not row or row["state"] != "running" or row["dispatch"] != _binding(claim)
                or row["pending"] or objectives.exhausted(row, time.time())):
            return ""
        segments = persistent_evidence._segments(hermes, session)
        for item in row["runs"]:
            if item["run"] != prior or item["session"] not in segments or not item.get("successor"):
                continue
            child = dag_tool._find(Path(omh_home), segments, item["successor"])
            if (child and child[0].get("kanban_dispatch") == row["dispatch"]
                    and child[0].get("persistent_replan", {}).get("prior") == prior
                    and not any(node["attempts"] for node in child[0]["nodes"])
                    and child[0].get("cancelled_at") is None and child[0].get("paused_at") is None):
                return (f"An independent plan now covers the unmet criteria. Strategy {row['strategy']}. "
                        f"Continue with omh_dag action=ready run={item['successor']}. Keep completed work intact.")
    except _FAULTS:
        return ""
    return ""


def _token(kwargs: dict) -> str:
    return objectives.digest(str(kwargs.get("turn_id") or "") + "\0" + str(kwargs.get("tool_call_id") or ""))


def approval_hold(kwargs: dict) -> dict[str, str] | None:
    """An unattended approval can proceed without a second pre-hook. Require an attended decision."""
    if not os.environ.get("HERMES_KANBAN_TASK"):
        return None
    try:
        hermes = Path(runtime_paths.plugin_home(kwargs.get("hermes_home"), hermes=True))
        claim = persistent_claim.current(hermes)
        if not claim:
            return None
        with objectives.checkpoint(hermes, claim.board, claim.key) as row:
            if row["dispatch"] != _binding(claim) or row["state"] != "running":
                return _block(_HOLD)
            return _pause(row, "This task needs a human decision. Use kanban_block kind=needs_input and request approval.")
    except _FAULTS:
        return _block(_HOLD)


def before(hermes_home: str, omh_home: str, kwargs: dict, args: object) -> dict[str, str] | None:
    if not os.environ.get("HERMES_KANBAN_TASK"):
        return None
    try:
        hermes = Path(hermes_home)
        claim = persistent_claim.current(hermes)
        if not claim:
            return None
        tool = str(kwargs.get("tool_name") or "")
        session = reading_session_id(hermes, str(kwargs.get("session_id") or ""))
        if isinstance(args, Mapping) and tool.startswith("kanban_") and args.get("task_id") not in ("", None, claim.task):
            return _block("A persistent worker can control only its own task.")
        if tool == "kanban_block":
            return None
        now = time.time()
        with objectives.checkpoint(hermes, claim.board, claim.key) as row:
            if (row["dispatch"] != _binding(claim) or not session or session not in row["sessions"]
                    or row["state"] != "running"):
                return _block(_HOLD)
            if problem := _policy(row, hermes, now):
                return _pause(row, problem)
            if tool in GUARDED_TOOLS:
                if row["pending"]:
                    return _block("Wait for pending work to settle before completing this objective.")
                action, reason = _assess(row, hermes, Path(omh_home), session, now)
                if action not in ("verified", "report"):
                    return _block(reason)
                row["review"] = "passed" if action == "verified" else "unverified"
            elif tool in ("kanban_create", "kanban_reclaim", "kanban_unblock", "kanban_archive", "kanban_schedule"):
                return _block("Use the current objective. Do not create, restart or reschedule unattended work.")
            elif tool == "omh_dag" or persistent.may_write(tool, args, [v["run"] for v in row["runs"]]):
                token = _token(kwargs)
                if token in row["pending"]:
                    return _block("This tool call is already pending.")
                row["pending"].append(token)
    except _FAULTS:
        return _block(_HOLD)
    return None


def after(hermes_home: str, omh_home: str, kwargs: dict, args: object) -> None:
    if not os.environ.get("HERMES_KANBAN_TASK"):
        return
    try:
        hermes, home = Path(hermes_home), Path(omh_home)
        tool = str(kwargs.get("tool_name") or "")
        claim = persistent_claim.current(hermes, settled=tool in GUARDED_TOOLS or tool == "kanban_block")
        if not claim:
            return
        session = reading_session_id(hermes, str(kwargs.get("session_id") or ""))
        with objectives.checkpoint(hermes, claim.board, claim.key) as row:
            if row["dispatch"] != _binding(claim) or row["state"] != "running" or session not in row["sessions"]:
                return
            if claim.status == "done" and tool == "kanban_complete" and row.get("review") in ("passed", "unverified"):
                row.update(state="completed", reason="Native completion observed")
                return
            if not claim.live:
                _pause(row, "Check the current card state.")
                return
            token = _token(kwargs)
            if token not in row["pending"]:
                return
            result = persistent._payload(kwargs.get("result"))
            now = time.time()
            if tool == "omh_dag":
                if result.get("schema_version") != "omh_dag_result/v1":
                    _pause(row, "Missing DAG receipt. Inspect the card.")
                    return
                if result.get("status") == "ok" and result.get("action") != "status":
                    run = dag_run.valid_id(result.get("run"), "invalid_run", "Invalid DAG run.")
                    found = dag_tool._find(home, persistent_evidence._segments(hermes, session), run)
                    if not found or found[0].get("kanban_dispatch") != row["dispatch"]:
                        _pause(row, "The DAG does not belong to this task.")
                        return
                    source = found[0]["session_id"]
                    if source not in row["sessions"]:
                        row["sessions"].append(source)
                    if not any(v["session"] == source and v["run"] == run for v in row["runs"]):
                        row["runs"].append({"session": source, "run": run, "digest": found[0].get("digest"),
                                            "defined_at": found[0].get("defined_at")})
                    if result.get("state") == "stopped" and persistent_input.policy(hermes) != "off":
                        _assess(row, hermes, home, session, now)
            elif not result.get("no_change"):
                row.update(code=True, last_write=now, review="pending")
            row["pending"].remove(token)
    except _FAULTS:
        # A reserved call remains unconfirmed. Neither restart nor completion can consume it.
        return
