"""Carry all open DAG obligations across strategy changes, without handing out a node."""
from __future__ import annotations

import hashlib
from pathlib import Path
import sqlite3

from . import dag_run, persistent_evidence, persistent_replan
from .tools import dag_tool


def _successor_id(objective: str, session: str, run: str, attempt: int) -> str:
    material = f"{objective}\0{session}\0{run}\0{attempt}"
    return "p-" + hashlib.sha256(material.encode()).hexdigest()[:22]


def _lineage(hermes: Path, home: Path, links: list[dict], objective: str, now: float) -> bool:
    """Match each skipped run to one later successor of this objective, in creation order.

    Independent roots can stop in any order. The attempt number therefore belongs to
    each newly appended successor, not the position of its parent in the history.
    """
    if not objective or not 1 <= len(links) <= 48:
        return False
    waiting: dict[str, dict] = {}
    seen: set[tuple[str, str]] = set()
    count = 0
    for link in links:
        source, run = link["session"], link["run"]
        dag_run.valid_id(run, "invalid_run_id", "Invalid persistent run id.")
        if not isinstance(source, str) or not source.strip() or (source, run) in seen:
            return False
        seen.add((source, run))
        parent = waiting.pop(run, None)
        # Ordinary roots are read once, by assess below. Reserved successor ids
        # still need checking if their incoming link or strategy went missing.
        if (parent is None and not {"successor", "strategy", "unresolved"}.intersection(link)
                and not run.startswith("p-")):
            continue
        segments = persistent_evidence._segments(hermes, source)
        found = dag_tool._find(home, segments, run)
        if not found:
            return False
        record, path = found
        sid = dag_tool._validated_run_session(record)
        if sid not in segments or path != dag_run.record_path(home, sid, run) or path.parent.is_symlink():
            return False
        info = record.get("persistent_replan")
        if parent is None:
            if info is not None or "strategy" in link or "unresolved" in link:
                return False
        else:
            count += 1
            if count > len(persistent_replan.STRATEGIES) or not isinstance(info, dict):
                return False
            original = dag_run.run_criteria(parent)
            strategy = persistent_replan.STRATEGIES[count - 1]
            if (run != _successor_id(objective, parent["session_id"], parent["run"], count)
                    or link.get("digest") != record["digest"] or link.get("defined_at") != record["defined_at"]
                    or info.get("prior") != parent["run"] or info.get("prior_session") != parent["session_id"]
                    or info.get("prior_digest") != parent["digest"] or info.get("prior_defined_at") != parent["defined_at"]
                    or info.get("prior_checkpoint") != persistent_replan.checkpoint_digest(parent)
                    or type(info.get("attempt")) is not int or info["attempt"] != count
                    or info.get("strategy") != strategy or link.get("strategy") != strategy
                    or not info.get("unresolved") or link.get("unresolved") != info["unresolved"]
                    or record.get("goal") != parent.get("goal")
                    or dag_run.run_criteria(record)[:len(original)] != original):
                return False
        if "successor" in link:
            child = link["successor"]
            if (not isinstance(child, str) or not child or child in waiting or child == run
                    or record.get("paused_at") is not None
                    or dag_run.run_state(record, dag_run.derive(record, [], now)) != "stopped"):
                return False
            waiting[child] = record
    return not waiting


def advance(hermes: Path, home: Path, session: str, links: list[dict], now: float, since: float, *,
            objective: str, dispatch: str = "", may_replan: bool = True) -> tuple[str, str, str]:
    """One successor per decision, under the caller's objective lock. Keep the complete history."""
    try:
        valid = _lineage(hermes, home, links, objective, now)
    except (OSError, KeyError, ValueError, TypeError, RuntimeError, AttributeError, IndexError,
            OverflowError, sqlite3.Error, dag_run.DagRefusal):
        valid = False
    if not valid:
        return "hold", "Could not verify the persistent DAG history. Check the original runs.", "pending"
    result = ("verified", "Verification and independent review passed", "passed")
    exhausted = None
    for link in links:
        if "successor" in link:
            continue
        prior = link["run"]
        source = link["session"]
        decision, message, review = persistent_evidence.assess(
            hermes, home, source, [prior], now, since, allow_replan=True)
        if decision in ("hold", "wait"):
            return decision, message, review
        if decision == "replan":
            exhausted = (link, message)
        elif decision == "continue":
            if dispatch and source not in persistent_evidence._segments(hermes, session):
                return "hold", "Check unfinished work from the previous worker before retrying", "pending"
            if "strategy" in link:
                message = (f"Strategy {link['strategy']}. {message} If status confirms no node has been offered yet, "
                           f"use omh_dag action=ready run={prior}. Keep prior work and verify the original criteria.")
            result = (decision, message, review)
    if not exhausted:
        return result
    if not may_replan:
        return "hold", "No budget left to change strategy", "pending"
    link, prior_session = exhausted
    attempt = 1 + sum("successor" in item for item in links)
    if len(links) >= 48 or attempt > len(persistent_replan.STRATEGIES):
        return "hold", "Strategy limit reached. Review the remaining criteria.", "pending"
    # A crash between the two writes must rediscover the same unoffered DAG.
    name = _successor_id(objective, prior_session, link["run"], attempt)
    try:
        successor = persistent_replan.create(hermes, home, session, link["run"], run=name,
                                            prior_session=prior_session, attempt=attempt, now=now,
                                            kanban_dispatch=dispatch)
    except dag_run.DagRefusal as exc:
        return "hold", exc.say, "pending"
    except (OSError, KeyError, ValueError, TypeError, RuntimeError, sqlite3.Error):
        return "hold", "Could not confirm a safe successor DAG", "pending"
    detail = successor["persistent_replan"]
    link["successor"] = name
    links.append({"session": successor["session_id"], "run": name, "strategy": detail["strategy"],
                  "digest": successor["digest"], "defined_at": successor["defined_at"],
                  "unresolved": detail["unresolved"]})
    return ("continue", f"Strategy changed to {detail['strategy']}. Use omh_dag action=ready run={name}. "
            "Keep prior work and verify the original criteria.", "pending")
