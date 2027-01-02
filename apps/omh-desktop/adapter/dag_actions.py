"""Scoped DAG inspection and explicit, single-use native Hermes repair requests."""

from __future__ import annotations

import json
import re
import secrets
import time

from omh.plugin_bundle.omh import dag_pause, dag_run, delegation_backend_mode, hermes_delegation
from omh.plugin_bundle.omh.delegation_routing import read_config_snapshot, delegation_config_path
from omh.plugin_bundle.omh.tools.delegate_route_tool import reachable_positions
from omh.tui.gateway import GatewayCallError, GatewayTimeout

from dag_evidence import commands_for
from routing import routing
from task_views import dag_snapshot, payload, text


def _native_category_routes(home) -> bool:
    # An explicit default_route takes priority over the record's category in route_task.
    config, _, error = read_config_snapshot(delegation_config_path(home))
    if error:
        return False
    try:
        section = delegation_backend_mode.delegation_section(config) or {}
        return not section.get("backends", {}).get("omh", {}).get("default_route")
    except (AttributeError, ValueError):
        return False


def _alternatives(state, data, category, backend):
    rows = sorted(data["rows"], key=lambda row: row["category"] != category)
    chains = {row["category"]: [(e["model"], e["reasoning_effort"]) for e in row["effective"]] for row in rows}
    if backend == "default":
        candidates = [pair for chain in chains.values() for pair in chain]
        # Include configured aliases even when not yet part of any category.
        candidates += [(m["model"], "") for m in data["models"] if m["pinned"]]
        for _, effort, provider, wire in reachable_positions(candidates, state.home, state.omh):
            yield {"category": category, "provider": provider, "model": wire, "effort": effort}
    elif backend == "omh" and _native_category_routes(state.home):
        for lane, chain in chains.items():
            positions = reachable_positions(chain, state.home, state.omh)
            if positions:
                _, effort, provider, wire = positions[0]
                yield {"category": lane, "provider": provider, "model": wire, "effort": effort}
    elif backend == "model_map":
        mode = delegation_backend_mode.read_backend_mode(state.home)
        routes, _ = hermes_delegation.load_model_provider_routes(state.omh)
        options = {item["name"]: item for item in mode["options"]}
        for lane, names in delegation_backend_mode.category_options(mode, chains, routes).items():
            if names:
                item = options[names[0]]
                yield {"category": lane, "option": names[0], "provider": item["provider"],
                       "model": item["model"], "effort": item["reasoning_effort"]}


def _picker(state, env, record, entry):
    info = getattr(state, "info", {})
    scoped = info.get("project") == "folder" and info.get("cwd")
    data = routing(env, "routing.get", {"session_id": state.sid} if scoped else {}, info)
    category = hermes_delegation.canonical_mixture_category(entry["category"])
    backend = data["backend"]
    choices = [{"category": category}]
    pinned = (entry.get("identity") or entry.get("local") or entry.get("owner")
              or (record.get("default_build_owner") and dag_run.is_coding(entry))
              or entry["id"] in dag_run.parent_nodes(record)
              or (backend == "omh" and dag_run.node_role(entry) == "review"))
    if not pinned:
        seen = set()
        for choice in _alternatives(state, data, category, backend):
            key = choice["provider"], choice["model"]
            if not key[1] or key in seen:
                continue
            if all(re.fullmatch(r"[a-zA-Z0-9_/.:+@-]{0,180}", value) for value in choice.values()):
                choices.append(choice)
                seen.add(key)
    return {"backend": backend, "choices": choices, "revision": data["revision"]}


def _request(record, entry, backend, choice):
    run, node = record["run"], entry["id"]
    category = choice["category"]
    summary = f"Retry {node} in {run}"
    route = "Preserve this lane's original routing constraints."
    if model := choice.get("model"):
        summary += f" with {model}"
        if backend == "default":
            args = {"action": "set", "category": category, "model": model, "provider": choice["provider"]}
            if choice.get("effort"):
                args["reasoning_effort"] = choice["effort"]
            route = (f"For just that repair node call omh_delegate_route {json.dumps(args)} immediately before "
                     "its delegate_task in the same turn. Require status=routed and matching applied model/provider. "
                     "Do not dispatch on mismatch or refusal. Restore normal routing for any required verification.")
        elif backend == "model_map":
            route = (f"Require the returned model_map task option {choice['option']} for {model}. "
                     "Pass that exact option to delegate_task. Stop if unavailable or mismatched.")
        elif backend == "omh":
            route = (f"Use native OMH routing by category {category} for {model}. Preserve the returned DAG marker "
                     "on delegate_task and omit omh_tier and omh_role overrides.")
    command = (
        f"/dag {summary}. First check omh_dag action=status run={run}. Stop if {node} attempt "
        f"{entry['attempts'][-1]['n']} is no longer the current eligible failure. Use omh_dag action=repair "
        f"run={run} node={node} with exactly one new repair node, category={category}, a changed strategy "
        "based on the failure and only the original scope. Keep all owner, local, identity, read-only, "
        "verification and approval restrictions. Never redefine the run, edit routing preferences, retry "
        f"unrelated nodes or broaden permissions. {route} Do not silently substitute another route. "
        "Use the returned task and handoff, settle on evidence, then run only required verification. "
        "Report the observed route and outcome, or the blocker if any step is refused."
    )
    return command, summary


def _idle(controller):
    if (controller.busy or controller.plan or controller.draft or controller.ticket is not None
            or payload(controller.view()).get("status") in ("running", "armed")):
        raise ValueError("Use an idle session with no pending input or active Persistent run.")


def _continue(state, record, handle, params):
    from omh.plugin_bundle.omh.dag_open_run_nudge import dag_followup

    if not handle or not record or state.dag.get("continue_handle") != handle:
        raise ValueError("This DAG has changed. Reopen it to review the next step.")
    pending = getattr(state, "dag_confirmation", None)
    state.dag_confirmation = None
    _idle(state.controller)
    state.controller.verify_idle()
    run = record["run"]
    step = dag_followup(session_id=state.stored, omh_home=str(state.omh), hermes_home=str(state.home), run=run,
                        expected_path=dag_run.record_path(state.omh, record["session_id"], run))
    if not step or step[0] != run or getattr(state, "last_dag_step", None) == step[:2]:
        raise ValueError("No safe continuation is available. Refresh the DAG and check its workers or limits.")
    if "confirmed" not in params and "confirmation" not in params:
        token = secrets.token_urlsafe(24)
        state.dag_confirmation = (token, handle, step, time.monotonic() + 120)
        return {"preview": step[2], "confirmation": token}
    if (params.get("confirmed") is not True or not pending or time.monotonic() >= pending[3]
            or pending[:3] != (params.get("confirmation"), handle, step)):
        raise ValueError("Review the current DAG step again before continuing.")
    receipt = state.controller.call("prompt.submit", {"session_id": state.sid, "text": step[2]})
    ticket, status, ref = text(receipt.get("admission_id")), receipt.get("status"), receipt.get("ref")
    if ((status not in ("started", "streaming") and not (status == "queued" and ticket))
            or (ref is not None and payload(ref).get("session_id") != state.sid)):
        raise ValueError("Continuation admission was not confirmed. Check the conversation.")
    state.last_dag_step = step[:2]
    return {"submitted": True, "admission_id": ticket, "request": "Continue DAG " + run}


def _pause_run(state, record, params):
    if params.get("confirmed") is not True:
        raise ValueError("Confirm pausing this DAG run.")
    if not record:
        raise ValueError("No active DAG run was found for this conversation.")
    res = dag_pause.pause_run(state.omh, state.home, state.stored, record["run"])
    if res.get("status") != "paused":
        raise ValueError(text(res.get("say")) or "Could not pause this DAG run.")
    interrupted: list[str] = []
    failed: list[str] = []
    for child in res.get("children") or []:
        sub_id = text(child.get("subagent_id")) if isinstance(child, dict) else ""
        if not sub_id:
            continue
        try:
            state.controller.call("subagent.interrupt", {"session_id": state.sid, "subagent_id": sub_id})
            interrupted.append(sub_id)
        except (GatewayCallError, GatewayTimeout, ValueError):
            failed.append(sub_id)
    state.refresh()
    return {
        "status": "paused",
        "run": res.get("run", record["run"]),
        "interrupted": interrupted,
        "interrupt_failed": failed,
        "already": bool(res.get("already")),
    }


def _resume_run(state, record):
    if not record:
        raise ValueError("No DAG run was found for this conversation.")
    res = dag_pause.resume_run(state.omh, state.home, state.stored, record["run"])
    if res.get("status") != "resumed":
        raise ValueError(text(res.get("say")) or "Could not resume this DAG run.")
    state.refresh()
    return {
        "status": "resumed",
        "run": res.get("run", record["run"]),
        "redo": list(res.get("redo") or []),
        "stopping": list(res.get("stopping") or []),
        "was_paused": bool(res.get("was_paused")),
    }


def _stop_node(state, record, node, params):
    if params.get("confirmed") is not True:
        raise ValueError("Confirm stopping this DAG node.")
    if not record or not node:
        raise ValueError("The DAG changed. Reopen its node to see the latest attempt.")
    sub_id = text(node.get("subagent_id") or params.get("subagent_id"))
    if not sub_id:
        raise ValueError("No active subagent worker is recorded for this node.")
    # Record the user's stop request first so Hermes' interrupt status is attributed cleanly.
    res = dag_pause.stop_node(state.omh, state.home, state.stored, record["run"], node["id"], sub_id)
    if res.get("status") != "recorded":
        raise ValueError(text(res.get("say")) or "Could not record stopping this node.")
    interrupted = False
    try:
        state.controller.call("subagent.interrupt", {"session_id": state.sid, "subagent_id": sub_id})
        interrupted = True
    except (GatewayCallError, GatewayTimeout, ValueError):
        interrupted = False
    state.refresh()
    return {
        "status": "recorded",
        "run": res.get("run", record["run"]),
        "node": node["id"],
        "subagent_id": sub_id,
        "interrupted": interrupted,
    }


def dag_action(state, current, method, params, env, workflow):
    if current != state.sid or not state.stored or not state.home or not state.omh:
        raise ValueError("Return to the attached conversation first.")
    allowed = {"session_id", "handle"}
    if method == "tasks.dag.retry":
        allowed.update({"confirmed", "confirmation", "choice"})
    elif method == "tasks.dag.continue":
        allowed.update({"confirmed", "confirmation"})
    elif method == "tasks.dag.pause":
        allowed.add("confirmed")
    elif method == "tasks.dag.stop_node":
        allowed.update({"confirmed", "subagent_id"})
    if set(params) - allowed:
        raise ValueError("Unexpected DAG parameters.")
    handle = text(params.get("handle"))
    state.dag, record = dag_snapshot(state.omh, state.home, state.stored)
    if method == "tasks.dag.continue":
        return _continue(state, record, handle, params)
    if method == "tasks.dag.pause":
        return _pause_run(state, record, params)
    if method == "tasks.dag.resume":
        return _resume_run(state, record)
    node = next((n for n in (state.dag or {}).get("nodes", []) if handle and n.get("handle") == handle), None)
    if not record or not node:
        raise ValueError("The DAG changed. Reopen its node to see the latest attempt.")
    if method == "tasks.dag.stop_node":
        return _stop_node(state, record, node, params)
    entry = next(e for e in record["nodes"] if e["id"] == node["id"])
    if method == "tasks.dag.commands":
        return {"commands": commands_for(state, record, entry, node)}
    if not node.get("repairable"):
        raise ValueError("Only an open failure with a remaining repair cycle can be retried.")
    controller = state.controller
    _idle(controller)
    picker = _picker(state, env, record, entry)
    if method == "tasks.dag.options":
        token = secrets.token_urlsafe(24)
        state.dag_confirmation = (token, handle, picker, time.monotonic() + 120)
        return {"choices": picker["choices"], "backend": picker["backend"], "confirmation": token}
    confirmation = getattr(state, "dag_confirmation", None)
    state.dag_confirmation = None
    index = params.get("choice")
    if (method != "tasks.dag.retry" or params.get("confirmed") is not True or not confirmation
            or confirmation[:3] != (params.get("confirmation"), handle, picker)
            or time.monotonic() >= confirmation[3] or type(index) is not int or not 0 <= index < len(picker["choices"])):
        raise ValueError("Reopen Retry and confirm the current route for this node.")
    controller.verify_idle()
    command, summary = _request(record, entry, picker["backend"], picker["choices"][index])
    result = workflow(state, command)
    return {**result, "request": summary}
