"""Plan a different, bounded DAG for an observed failure of a persistent objective.

The caller owns the objective lock and binds the two sessions to that objective.
Here a stopped plan remains intact. Its successor has no offers or settlements:
the parent still has to request ready and dispatch through the usual DAG tool.
"""
from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Any

from . import dag_run, dag_workspace, persistent_input
from .awareness_delivery import LOCK_MECHANISM_NONE
from .hooks.nudge_budget import session_is_delegated
from .kanban_board_reader import conversation_session_ids
from .runtime_reader import reading_session_id
from .tools import dag_tool

STRATEGIES = ("isolate-regression", "change-design")


def _refuse(reason: str) -> dag_run.DagRefusal:
    return dag_run.DagRefusal(reason, f"Persistent replan held ({reason}). Check the previous run before continuing.")


def _targets(record: Mapping[str, Any], derived: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    if (dag_run.run_state(record, derived) != "stopped" or record.get("paused_at") is not None
            or dag_run.stopped_nodes(record, derived) or dag_workspace.pending(record)):
        raise _refuse("replan_not_safe")
    stall = dag_run.unresolved_diagnostics(record, derived)
    if not stall["exhausted_roots"] or stall["open_roots"]:
        raise _refuse("repair_evidence_missing")
    # A missing child, a question for the operator, or an outage isn't a diagnosed failure.
    nodes = {node["id"]: node for node in record["nodes"]}
    for key in dag_run.open_failures(record, derived):
        node = nodes[key]
        last = node["attempts"][-1]
        child = derived[key].get("child")
        if child and child.get("resumed_at"):
            # Hermes may reuse the verifier session for a new attempt. Its original start predates this repair.
            child = {**child, "started_at": child["resumed_at"]}
        returned = dag_run._observed_return(last, child)
        if (last.get("outcome") != "failed" or last.get("child_interrupted") or last.get("provider_error")
                or last.get("stop_asked") or last.get("verify_ran") is False
                or dag_run._number(last.get("settled_at")) is None
                or (child and not returned)):
            raise _refuse("failure_not_actionable")
        # Attempt-token-matched criterion lines are also available to parent-lane verifiers.
        observed = (dag_run.is_verification(node) and last.get("token") and last.get("criteria")
                    and "unmet" in last["criteria"].values())
        if not observed and not returned:
            raise _refuse("repair_evidence_missing")
    view = dag_run.criteria_view(record, derived)
    unresolved = ([item["id"] for item in view["items"] if item["status"] != "met"]
                  if view else stall["exhausted_roots"])
    if not unresolved or (not view and not record.get("goal")):
        raise _refuse("unresolved_target_missing")
    if view and not view["unmet"]:
        # A missing observation can justify a fresh inspection, never another edit on its own.
        return unresolved, []
    return unresolved, stall["producer_dependencies"]


def _graph(record: Mapping[str, Any], derived: Mapping[str, Any], targets: list[str],
           producers: list[str], attempt: int) -> list[dict[str, Any]]:
    nodes = record["nodes"]
    writers = [node for node in nodes if node["id"] in producers]
    scope = sorted({path for node in writers for path in node["write_scope"]})
    owners = {node.get("owner") for node in writers}
    if len(owners) > 1:
        raise _refuse("mixed_repair_owners")
    # Never transfer sensitive work to a remote model, or discard explicit stop conditions.
    contract = {key: sorted({line for node in nodes for line in node.get(key, [])}) for key in ("forbidden", "stop")}
    local = any(node.get("local") for node in nodes)
    target = ", ".join(targets)
    graph: list[dict[str, Any]] = []

    def add(key: str, role: str, category: str, task: str, deliverable: str, check: str,
            *, edits: bool = False) -> None:
        write = scope if edits else []
        node = dict(id=key, label=key.replace("-", " ").capitalize(), role=role, category=category,
                    depends_on=[graph[-1]["id"]] if graph else [], write_scope=write,
                    read_only=not write, local=bool(local),
                    prompt=(f"TASK: {task}\nDELIVERABLE: {deliverable}\n"
                            f"SCOPE: {'Only the declared paths' if write else 'Read only, except your handoff'}. "
                            "Protect completed work. Never repeat a side effect.\n"
                            f"VERIFY: {check}\nSTOP WHEN: Report the evidence or block on uncertainty, missing access "
                            "or a decision. Never broaden scope."), **contract)
        if write:
            node["review_focus"] = "Check the corrected outcome and confirm earlier working behavior is preserved."
            if writers[0].get("owner"):
                node["owner"] = writers[0]["owner"]
        graph.append(node)

    if attempt == 1:
        add("isolate", "baseline", "forensics",
            f"Isolate the smallest reproducible failure for {target} after run {record['run']}. "
            "Inspect existing changes before proposing any edit.",
            "A minimal failing case, cause and discriminating check.", "Show why the earlier approach failed.")
        correction = "Use the isolated case to fix the cause first, then test the boundary."
    else:
        add("redesign", "build", "architect",
            f"Reconsider the design for {target} after run {record['run']}. Do not repeat the earlier local patch.",
            "Two alternative designs and their risks.", "Compare each against the surviving behavior.")
        add("challenge", "build", "ultrabrain", "Try to disprove each design using independent counterexamples.",
            "A decision with a falsifiable prediction.", "Reject designs that simply repeat a previous attempt.")
        correction = "Apply the surviving alternative or block if neither works. Test the counterexamples."
    add("resolve", "build", "deep" if attempt == 1 else "deep-work",
        f"Resolve only {target}. {correction}", "The minimal correction and evidence.",
        "Demonstrate the changed outcome and check earlier successes.", edits=True)
    # Preserve unstarted downstream work behind a fresh check of the dependency that failed.
    # A reference to some other run's handoff needs the original parent to resolve it.
    held = [n for n in nodes if derived[n["id"]]["state"] == "held"]
    if held:
        failed = set(dag_run.open_failures(record, derived))
        waiting = {node["id"] for node in held}
        add("checkpoint", "verify", "unspecified-high",
            "Recheck the failed dependency before releasing any later work.",
            "Current results against the original criteria.", "Repeat the failed checks.")
        for node in held:
            if (node["attempts"] or node.get("repairs") or "{{handoff:" in node["prompt"]
                    or any(dep not in failed | waiting for dep in node["depends_on"])):
                raise _refuse("dependent_work_pending")
            follow = {key: node[key] for key in dag_run.NODE_FIELDS if key in node}
            follow["depends_on"] = ["checkpoint" if dep in failed else dep for dep in node["depends_on"]]
            graph.append(follow)
    add("final-review" if held else "review", "review", "review-deep" if attempt == 1 else "review-wide",
        "Independently inspect the correction and all retained work against the original goal.",
        "A read-only review with concrete findings.", "Check regressions, missing work and scope boundaries.")
    if held:
        graph[-1]["depends_on"] = [n["id"] for n in held]
    add("final-verify" if held else "verify", "verify", "unspecified-high",
        "Verify the whole goal again, including outcomes that previously passed.",
        "Fresh evidence for each outcome.", "Run the original checks. Never reuse earlier passes.")
    return graph


def checkpoint_digest(record: Mapping[str, Any]) -> str:
    """The original DAG digest covers only the definition. Bind later criteria and settlements too."""
    return hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()


def plan(record: Mapping[str, Any], derived: Mapping[str, Any], *, run: str, session: str,
         attempt: int, now: float, remaining: int | None = None) -> dict[str, Any]:
    """Build a validated, still-unoffered successor. Only the change set shrinks, never the acceptance contract."""
    dag_run.valid_id(run, "invalid_run_id", "Use a fresh DAG run id.")
    previous = record.get("persistent_replan")
    if (type(attempt) is not int or not 1 <= attempt <= len(STRATEGIES)
            or (previous is not None and (not isinstance(previous, Mapping) or previous.get("attempt") != attempt - 1))):
        raise _refuse("replan_budget_exhausted")
    if not session or run == record.get("run"):
        raise _refuse("replan_identity")
    unresolved, producers = _targets(record, derived)
    graph = _graph(record, derived, unresolved, producers, attempt)
    successor = dag_run.new_record(
        session, run, f"Persistent {STRATEGIES[attempt - 1]}", record.get("goal"), graph, now,
        criteria=dag_run.run_criteria(record), oneshot_limit=remaining,
        owners=(*dag_run.EXTERNAL_OWNERS, *record.get("registered_owners", [])),
        max_repair_cycles=dag_run.repair_limit(record))
    for field in ("workspace_root", "owners", "registered_owners", "default_build_owner"):
        if field in record:
            successor[field] = record[field]
    successor["persistent_replan"] = {
        "prior_session": record["session_id"], "prior": record["run"], "prior_digest": record["digest"],
        "prior_defined_at": record["defined_at"], "attempt": attempt, "strategy": STRATEGIES[attempt - 1],
        "prior_checkpoint": checkpoint_digest(record), "unresolved": unresolved,
    }
    return successor


def _workspace(record: Mapping[str, Any], hermes: Path, moved: bool) -> None:
    if record.get("backend") or record.get("handoff_root") or dag_tool.terminal_backend():
        raise _refuse("remote_workspace")
    if dag_tool.worktree_isolation_on(hermes):
        raise _refuse("worktree_isolation_on")
    original = record.get("workspace_root")
    current = os.path.realpath(dag_tool._workspace_root("default") or os.getcwd())
    if ((original and (os.path.normcase(current) != os.path.normcase(original) or not Path(original).is_dir()))
            or (moved and (not original or not record.get("kanban_dispatch"))
                and any(dag_run.is_producer(node) for node in record["nodes"]))):
        raise _refuse("workspace_changed")


def create(hermes: Path, home: Path, session: str, prior: str, *, run: str, attempt: int, now: float,
           prior_session: str = "", kanban_dispatch: str = "") -> dict[str, Any]:
    """Commit the successor once. The objective supplies the bound predecessor and a stable destination id."""
    try:
        durable = reading_session_id(hermes, session)
        source = prior_session or durable
        dag_run.valid_id(prior, "invalid_run_id", "Invalid prior run id.")
        dag_run.valid_id(run, "invalid_run_id", "Invalid successor run id.")
        if not durable or run == prior or session_is_delegated(session, omh_home=str(home)):
            raise _refuse("replan_identity")
        if kanban_dispatch and not re.fullmatch("[a-f0-9]{64}", kanban_dispatch):
            raise _refuse("dispatch_mismatch")
        segments = sorted({durable, *conversation_session_ids(hermes, durable)})
        old = dag_run.record_path(home, source, prior)
        # A retry after compression may find the original successor in an earlier segment.
        found = dag_tool._find(home, segments, run)
        destination = dag_tool._validated_run_session(found[0]) if found else durable
        new = dag_run.record_path(home, destination, run)
        if destination not in segments or (found and found[1] != new):
            raise _refuse("dag_store_unreadable")
        with dag_run.admission_lock(new.parent) as locks:
            for path in sorted((old, new)):
                if path.parent.is_symlink() or locks.enter_context(dag_run.locked(path)) == LOCK_MECHANISM_NONE:
                    raise _refuse("dag_store_unavailable")
            record = dag_tool._definition_record(old, source)
            if not record:
                raise _refuse("run_not_found")
            if record.get("kanban_dispatch") and not kanban_dispatch:
                raise _refuse("dispatch_mismatch")
            if persistent_input.policy(hermes) == "off":
                raise _refuse("persistent_disabled")
            standing = record.get("default_build_owner")
            if standing and dag_tool.default_build_owner(home) != standing:
                raise _refuse("owner_changed")
            _workspace(record, hermes, source not in segments)
            earlier = segments if source in segments else sorted({source, *conversation_session_ids(hermes, source)})
            children = dag_tool._children(home, earlier, hermes)
            if reason := dag_tool._spend_blocked_reason(hermes, record, children):
                raise _refuse(reason)
            derived = dag_tool.derive_for_dispatch(record, children, now, home)
            budget = dag_tool.oneshot_budget(hermes, segments)
            candidate = plan(record, derived, run=run, session=durable, attempt=attempt, now=now,
                             remaining=budget["remaining"] if budget else None)
            if kanban_dispatch:
                candidate["kanban_dispatch"] = kanban_dispatch
            existing = dag_tool._definition_record(new, destination)
            if existing:
                if (existing.get("persistent_replan") != candidate["persistent_replan"]
                        or existing.get("digest") != candidate["digest"]
                        or existing.get("kanban_dispatch") != candidate.get("kanban_dispatch")
                        or existing.get("cancelled_at") is not None or existing.get("paused_at") is not None):
                    raise _refuse("run_exists")
                return existing
            if found or dag_tool._find(home, segments, run):
                raise _refuse("run_exists")
            # Retention could otherwise delete the very evidence that admitted this successor.
            if len(dag_run.session_runs(home, durable)) >= dag_run.MAX_RUNS_PER_SESSION:
                raise _refuse("too_many_runs")
            folder = new.with_suffix("")
            if folder.is_symlink() or (folder.exists() and any(folder.iterdir())):
                raise _refuse("handoff_directory_in_use")
            folder.mkdir(mode=0o700, exist_ok=True)
            dag_run.write_run(new, candidate)
            return candidate
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError, KeyError, IndexError, OverflowError,
            sqlite3.Error) as exc:
        raise _refuse("dag_store_unavailable") from exc
