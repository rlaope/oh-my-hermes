from __future__ import annotations

from dataclasses import dataclass
import json
from json import JSONDecodeError
from pathlib import Path
from typing import Any, Callable, Mapping

from ..plugin_bundle.omh.run_records import CODING_DELEGATION_FILE, EVENTS_FILE, EXECUTOR_SESSION_FILE
from ..coding.maestro import (
    HermesNativeSelectionError,
    Maestro,
    PreparedExternalHandoff,
)
from ..context_safety import MAX_SUMMARY_CHARS, compact_context_refs, compact_progress_events, compact_visible_text
from ..codex_progress import build_codex_session_observation
from ..executor_progress import (
    ExecutorProgressError,
    build_progress_binding,
    build_safe_progress_signal,
    latest_progress_event,
    latest_progress_report,
    observe_executor_progress,
    read_progress_binding,
    refresh_binding_freshness,
)
from ..executors import CODING_EXECUTOR_TARGETS, executor_label
from ..coding.hermes_harness import build_hermes_coding_harness
from ..coding.executor_capability_snapshots import validate_executor_capability_snapshot
from ..local_store import ensure_dir, ensure_file, read_json_object, read_runtime_record, utc_now
from ..system.record_revision import (
    DuplicateMutationReplay,
    guarded_record_update,
    require_not_terminal,
    revision_field_errors,
)
from ..paths import OmhPaths
from ..runtime.artifacts import (
    read_runtime_observations_result,
    runtime_observations_for_target,
    summarize_runtime_observation_status,
    write_runtime_observation,
)
from ..runtime.records import build_event_record
from .lifecycle import (
    CodingLifecycleError,
    record_codex_dispatch,
    record_codex_result,
    report_codex_delegation_lifecycle,
)


EXECUTOR_SESSION_SCHEMA_VERSION = "executor_session/v1"
EXECUTOR_SESSION_STATUS_SCHEMA_VERSION = "executor_session_status/v1"
EXECUTOR_LAUNCH_SCHEMA_VERSION = "executor_launch/v1"
EXECUTOR_SESSION_RECORD_TYPE = "executor_session"
# Additive: `cancelled` joins both tuples and nothing else moves, so every
# executor-session record written before it existed still validates unchanged.
# The wrapper's own `session["status"] == "cancelled"` is a different fact and
# stays where it is -- that one cancels a PREPARED PLAN before any executor ran,
# and `record_executor_session_result` still refuses to file a result on such a
# session. This one is an observed executor cancellation, which can only exist
# after a dispatch was observed.
EXECUTOR_SESSION_STATUSES = ("not_started", "prepared", "running", "completed", "blocked", "cancelled", "failed")
EXECUTOR_SESSION_RESULTS = ("not_observed", "completed", "blocked", "cancelled", "failed")
EXECUTOR_SESSION_OBSERVED_RESULTS = ("completed", "blocked", "cancelled", "failed")
EXECUTOR_SESSION_VERIFICATION_STATUSES = ("not_requested", "requested", "observed")
EXECUTOR_SESSION_ACTION_IDS = (
    "prepare_worktree",
    "open_executor_session",
    "attach_executor_session",
    "refresh_executor_status",
    "record_executor_completed",
    "record_executor_blocked",
    "record_executor_cancelled",
    "record_executor_failed",
    "ask_hermes_verify",
)


class ExecutorSessionError(ValueError):
    pass


@dataclass(frozen=True)
class _ExecutorSessionStatusAdapter:
    paths: OmhPaths
    session: dict[str, Any]

    def status_for(self, handoff: PreparedExternalHandoff) -> Mapping[str, object]:
        _require_matching_maestro_handoff(self.session, handoff)
        return build_executor_session_status(self.paths, self.session)


@dataclass(frozen=True)
class _ExecutorSessionObservationAdapter:
    paths: OmhPaths
    session: dict[str, Any]

    def observations_for(
        self,
        handoff: PreparedExternalHandoff,
    ) -> tuple[Mapping[str, object], ...]:
        _require_matching_maestro_handoff(self.session, handoff)
        status = build_executor_session_status(self.paths, self.session)
        observations: list[Mapping[str, object]] = []
        if status.get("dispatch") == "observed":
            observations.append(
                {
                    "event": "dispatch",
                    "status": "observed",
                    "evidence_refs": _status_evidence_refs(status),
                }
            )
        result = str(status.get("result", "not_observed"))
        if result in EXECUTOR_SESSION_OBSERVED_RESULTS:
            observations.append(
                {
                    "event": "result",
                    "status": result,
                    "evidence_refs": _status_evidence_refs(status),
                }
            )
        if status.get("verification") == "observed":
            observations.append(
                {
                    "event": "verification",
                    "status": "observed",
                    "evidence_refs": _status_evidence_refs(status),
                }
            )
        return tuple(observations)


def maestro_for_executor_session(paths: OmhPaths, session: dict[str, Any]) -> Maestro:
    """Bind an external wrapper session to symmetric Maestro read adapters."""

    profile = str(session.get("selected_executor_profile", ""))
    if profile == "hermes":
        raise HermesNativeSelectionError(
            "Hermes-native selection bypasses maestro; use the Hermes runtime path."
        )
    if profile not in CODING_EXECUTOR_TARGETS or profile == "choose":
        raise ExecutorSessionError(f"unsupported Maestro executor session profile: {profile}")
    return Maestro(
        status_adapter=_ExecutorSessionStatusAdapter(paths, session),
        observation_adapter=_ExecutorSessionObservationAdapter(paths, session),
    )


def _require_matching_maestro_handoff(
    session: dict[str, Any],
    handoff: PreparedExternalHandoff,
) -> None:
    profile = str(session.get("selected_executor_profile", ""))
    if handoff.capability.profile != profile:
        raise ExecutorSessionError(
            f"Maestro handoff profile {handoff.capability.profile} does not match wrapper session {profile}"
        )


def _status_evidence_refs(status: Mapping[str, object]) -> list[str]:
    record = status.get("record")
    if not isinstance(record, dict):
        return []
    refs = record.get("evidence_refs", [])
    return [str(item) for item in refs] if isinstance(refs, list) else []


def build_fanout_session_followup(paths: OmhPaths, *, fanout_id: str, unit_id: str) -> dict[str, object]:
    """Explicit selected-unit continuation projection; never launch or borrow wrapper refs."""
    from ..coding.fanout_status import project_fanout_status

    roster = project_fanout_status(paths, fanout_id, unit_id=unit_id)
    unit = roster['units'][0]
    followup: dict[str, object] = {
        'fanout_id': fanout_id, 'unit_id': unit_id,
        'executor_session': unit.get('executor_session'), 'resume': unit['resume'],
        'execution_policy': 'copy_only',
    }
    for key in ('clarification', 'clarification_state'):
        if key in unit:
            followup[key] = unit[key]
    return followup


def build_executor_session_status(
    paths: OmhPaths,
    session: dict[str, Any],
    *,
    linked_status: dict[str, Any] | None = None,
    runtime_status: dict[str, Any] | None = None,
    fanout_id: str | None = None,
    unit_id: str | None = None,
) -> dict[str, object]:
    session_id = str(session.get("session_id", ""))
    record, record_error = read_executor_session_result(_session_dir(paths, session_id))
    record_found = record is not None and record_error is None
    record = record if record_found else _default_executor_session(session)
    if linked_status is None:
        linked_status, linked_status_error = _linked_status_result(paths, session)
    else:
        linked_status_error = None
    if runtime_status is None:
        runtime_status = _runtime_status(paths, session)
    dispatch_observed = _dispatch_observed(record, linked_status, runtime_status, linked_status_error=linked_status_error)
    result_status = _result_status(record, linked_status, linked_status_error=linked_status_error)
    verification_status = _verification_status(record, linked_status, linked_status_error=linked_status_error)
    agent_state = _agent_state(record, dispatch_observed, result_status)
    executor = _selected_executor(session, record)
    attached = bool(record.get("attached", False))
    status_blocker = record_error or linked_status_error or ""
    isolation_status = _isolation_status(paths, session, linked_status, runtime_status)
    codex_session = record.get("codex_session", {}) if isinstance(record.get("codex_session"), dict) else {}
    codex_progress = record.get("codex_progress", {}) if isinstance(record.get("codex_progress"), dict) else {}
    status = {
        "schema_version": EXECUTOR_SESSION_STATUS_SCHEMA_VERSION,
        "session_id": session_id,
        "selected_executor_profile": executor,
        "executor_label": _surface_executor_label(executor, handoff_state=_handoff_state(session)),
        "session_kind": _session_kind(session),
        "coding_agent": f"{agent_state}({executor})",
        "executor_session": "attached" if attached else "not_attached",
        "handoff": _handoff_state(session),
        "dispatch": "observed" if dispatch_observed else "not_observed",
        "result": result_status,
        "verification": verification_status,
        "workspace_isolation": isolation_status,
        "external_session_ref": str(record.get("external_session_ref", "")),
        "actions": build_executor_session_actions(
            session,
            record,
            dispatch_observed=dispatch_observed,
            result_status=result_status,
            status_blocker=status_blocker,
            isolation_status=isolation_status,
        ),
        "status_lines": [
            f"coding-agent: {agent_state}({executor})",
            f"workspace-isolation: {isolation_status['strategy']}({isolation_status['status']})",
            f"executor-session: {'attached' if attached else 'not_attached'}",
            f"handoff: {_handoff_state(session)}",
            f"dispatch: {'observed' if dispatch_observed else 'not_observed'}",
            f"result: {result_status}",
            f"verification: {verification_status}",
            *_codex_status_lines(codex_session, codex_progress),
        ],
        "display_status_lines": _display_status_lines(
            executor=executor,
            agent_state=agent_state,
            attached=attached,
            handoff_state=_handoff_state(session),
            dispatch_observed=dispatch_observed,
            result_status=result_status,
            verification_status=verification_status,
            status_blocker=status_blocker,
            isolation_status=isolation_status,
            codex_session=codex_session,
            codex_progress=codex_progress,
        ),
        "claim_boundary": (
            "Executor session status is wrapper/operator metadata. It does not prove execution, "
            "result, verification, review, CI, or merge unless the matching observed evidence is recorded."
        ),
    }
    if fanout_id is not None or unit_id is not None:
        if not fanout_id or not unit_id:
            raise ExecutorSessionError('fanout follow-up requires explicit fanout_id and unit_id')
        status['fanout_followup'] = build_fanout_session_followup(paths, fanout_id=fanout_id, unit_id=unit_id)
    capability_snapshot = _executor_capability_snapshot(paths, session)
    if capability_snapshot:
        status["executor_capability_snapshot"] = capability_snapshot
    hermes_harness = build_hermes_coding_harness(
        session=session,
        runtime_handoff=session.get("runtime_handoff") if isinstance(session.get("runtime_handoff"), dict) else {},
        runtime_observation=runtime_status,
        executor_status=status,
    )
    if hermes_harness:
        status["hermes_coding_harness"] = hermes_harness
        status["status_lines"].extend(f"hermes-harness: {line}" for line in hermes_harness["safe_status_lines"])
        status["display_status_lines"].extend(hermes_harness["safe_status_lines"])
    if codex_session:
        status["codex_session"] = codex_session
    if codex_progress:
        status["codex_progress"] = codex_progress
        progress_events, omitted_progress_events = _progress_events_from_codex_summary(codex_progress)
        if progress_events:
            status["progress_reporting"] = _progress_reporting_from_codex_summary(codex_progress)
            status["progress_events"] = progress_events
            status["latest_progress_event"] = progress_events[-1]
            status["omitted_progress_event_count"] = omitted_progress_events
    executor_progress = _executor_progress_status(paths, session_id)
    if executor_progress:
        status["executor_progress"] = executor_progress
        latest_report = executor_progress.get("latest_report", {}) if isinstance(executor_progress.get("latest_report"), dict) else {}
        latest_summary = str(latest_report.get("summary", "")).strip()
        if latest_summary:
            status["status_lines"].append(f"executor-progress: {latest_summary}")
            status["display_status_lines"].append(latest_summary)
    if record_found and record.get("schema_version") == EXECUTOR_SESSION_SCHEMA_VERSION:
        status["record"] = record
    if record_error:
        status["executor_session_error"] = record_error
    if linked_status_error:
        status["linked_lifecycle_error"] = linked_status_error
    if linked_status:
        status["linked_lifecycle_status"] = {
            "run_id": linked_status.get("run_id", ""),
            "next_action": linked_status.get("next_action", ""),
            "lifecycle_status": linked_status.get("lifecycle_status", ""),
        }
    if runtime_status:
        status["runtime_observation"] = runtime_status
    return status


def build_executor_session_actions(
    session: dict[str, Any],
    record: dict[str, Any] | None = None,
    *,
    dispatch_observed: bool | None = None,
    result_status: str | None = None,
    status_blocker: str = "",
    isolation_status: dict[str, object] | None = None,
) -> list[dict[str, object]]:
    record = record or _default_executor_session(session)
    executor = _selected_executor(session, record)
    session_id = str(session.get("session_id", ""))
    attached = bool(record.get("attached", False))
    if dispatch_observed is None:
        dispatch_observed = bool(record.get("dispatch_observed", False))
    result_status = result_status or str(record.get("result", "not_observed"))
    isolation_status = isolation_status or _default_isolation_status()
    isolation_next_action = str(isolation_status.get("next_action", ""))
    isolation_strategy = str(isolation_status.get("strategy", "same_workspace_ok"))
    open_blocker = status_blocker
    if isolation_strategy == "worktree_required" and isolation_next_action == "prepare_worktree":
        open_blocker = open_blocker or "Workspace isolation is required before starting the coding session."
    base_payload = {
        "schema_version": "executor_session_action/v1",
        "session_id": session_id,
        "selected_executor_profile": executor,
        "executor_label": _surface_executor_label(executor, handoff_state=_handoff_state(session)),
        "claim_boundary": (
            "Hermes or the wrapper must call the backend action after it observes the corresponding "
            "coding-session event. This contract records observations; it does not secretly execute the coding agent."
        ),
    }
    if _handoff_state(session) != "prepared":
        return [
            _action(
                "refresh_executor_status",
                "Refresh status",
                "secondary",
                enabled=True,
                payload={**base_payload, "backend_action": "status"},
            )
        ]
    isolation_action = _isolation_action(session, base_payload, isolation_status, status_blocker=status_blocker, result_status=result_status)
    return [
        *([isolation_action] if isolation_action else []),
        _action(
            "open_executor_session",
            _open_label(executor),
            "secondary" if isolation_next_action == "prepare_worktree" else "primary",
            enabled=(
                not open_blocker
                and _handoff_state(session) == "prepared"
                and result_status == "not_observed"
                and not attached
                and not dispatch_observed
            ),
            payload={
                **base_payload,
                "backend_action": "open-executor",
                "disabled_reason": open_blocker,
                "launch": _executor_launch_contract(executor, session, isolation_status=isolation_status),
            },
        ),
        _action(
            "attach_executor_session",
            "Attach coding session",
            "secondary",
            enabled=not status_blocker and _handoff_state(session) == "prepared" and result_status == "not_observed",
            payload={
                **base_payload,
                "backend_action": "attach-executor",
                "disabled_reason": status_blocker,
                "input_schema": {
                    "type": "object",
                    "required": ["external_session_ref"],
                    "properties": {
                        "external_session_ref": {
                            "type": "string",
                            "title": "Executor session reference",
                            "description": "Codex thread id, Claude Code session id, tmux pane, or another operator-visible executor reference.",
                        },
                        "evidence_ref": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Optional evidence refs showing where the wrapper observed the attachment.",
                        },
                    },
                },
            },
        ),
        _action(
            "refresh_executor_status",
            "Refresh status",
            "secondary",
            enabled=True,
            payload={**base_payload, "backend_action": "status"},
        ),
        _action(
            "record_executor_completed",
            "Record completed",
            "secondary",
            enabled=not status_blocker and bool(attached or dispatch_observed) and result_status == "not_observed",
            payload={**base_payload, "backend_action": "record-executor", "result": "completed", "disabled_reason": status_blocker},
        ),
        _action(
            "record_executor_blocked",
            "Record blocked",
            "secondary",
            enabled=not status_blocker and bool(attached or dispatch_observed) and result_status == "not_observed",
            payload={**base_payload, "backend_action": "record-executor", "result": "blocked", "disabled_reason": status_blocker},
        ),
        _action(
            "record_executor_cancelled",
            "Record cancelled",
            "secondary",
            enabled=not status_blocker and bool(attached or dispatch_observed) and result_status == "not_observed",
            payload={**base_payload, "backend_action": "record-executor", "result": "cancelled", "disabled_reason": status_blocker},
        ),
        _action(
            "record_executor_failed",
            "Record failed",
            "secondary",
            enabled=not status_blocker and bool(attached or dispatch_observed) and result_status == "not_observed",
            payload={**base_payload, "backend_action": "record-executor", "result": "failed", "disabled_reason": status_blocker},
        ),
        _action(
            "ask_hermes_verify",
            "Ask Hermes to verify",
            "secondary",
            enabled=not status_blocker and result_status == "completed",
            payload={**base_payload, "backend_action": "request-verification", "disabled_reason": status_blocker},
        ),
    ]


def build_executor_launch_contract(
    executor: str,
    *,
    session_id: str = "worktree-binding",
    handoff_state: str = "prepared",
    isolation_status: dict[str, object] | None = None,
) -> dict[str, object]:
    """Build a wrapper-facing launch contract without creating a session record."""
    return _executor_launch_contract(
        executor,
        {
            "session_id": session_id,
            "status": handoff_state,
            "selected_executor_profile": executor,
        },
        isolation_status=isolation_status,
    )


def read_executor_session(paths: OmhPaths, session_id: str) -> dict[str, Any] | None:
    record, error = read_executor_session_result(_session_dir(paths, session_id))
    return None if error else record


def open_executor_session(
    paths: OmhPaths,
    session_id: str,
    *,
    observed: bool = False,
    external_session_ref: str = "",
    evidence_refs: list[str] | tuple[str, ...] | None = None,
    summary: str = "",
    codex_session_ref: str = "",
    codex_thread_ref: str = "",
    codex_progress_summary: dict[str, object] | None = None,
) -> dict[str, object]:
    if external_session_ref.strip() and not observed:
        raise ExecutorSessionError("open-executor --external-session-ref requires --observed")
    session = _existing_session(paths, session_id)
    require_not_terminal(
        session,
        "status",
        ("cancelled",),
        "open an executor session for this wrapper session",
        error_type=ExecutorSessionError,
    )
    _require_prepared_handoff(session)
    patch = {
        "status": "running" if observed else "prepared",
        "open_action": "observed" if observed else "prepared",
        "attached": bool(observed and external_session_ref),
        "external_session_ref": external_session_ref,
        "dispatch_observed": observed,
        "evidence_refs": list(evidence_refs or []),
        "summary": summary or _open_summary(session, observed=observed),
    }
    patch.update(
        _codex_observation_patch(
            session,
            external_session_ref=external_session_ref,
            codex_session_ref=codex_session_ref,
            codex_thread_ref=codex_thread_ref,
            evidence_refs=evidence_refs or [],
            progress_summary=codex_progress_summary,
        )
    )
    record = _start_executor_session(paths, session, patch, summary=summary)
    if observed:
        _record_session_progress(
            paths,
            session,
            record,
            event_type="executor_dispatched",
            summary=summary or "Wrapper observed opening the selected coding executor.",
            evidence_refs=list(evidence_refs or []),
            codex_progress_summary=codex_progress_summary,
            codex_session_ref=codex_session_ref,
            codex_thread_ref=codex_thread_ref,
        )
    _append_executor_event(paths, session_id, "executor_session_opened", record)
    return {"schema_version": "executor_session_result/v1", "executor_session": record, "status": build_executor_session_status(paths, session)}


def attach_executor_session(
    paths: OmhPaths,
    session_id: str,
    *,
    external_session_ref: str,
    evidence_refs: list[str] | tuple[str, ...] | None = None,
    summary: str = "",
    codex_session_ref: str = "",
    codex_thread_ref: str = "",
    codex_progress_summary: dict[str, object] | None = None,
) -> dict[str, object]:
    if not external_session_ref.strip():
        raise ExecutorSessionError("attach-executor requires --external-session-ref")
    session = _existing_session(paths, session_id)
    require_not_terminal(
        session,
        "status",
        ("cancelled",),
        "attach an executor session to this wrapper session",
        error_type=ExecutorSessionError,
    )
    _require_prepared_handoff(session)
    patch = {
        "status": "running",
        "open_action": "observed",
        "attached": True,
        "external_session_ref": external_session_ref,
        "dispatch_observed": True,
        "evidence_refs": list(evidence_refs or []),
        "summary": summary or "Wrapper attached an observed executor session reference.",
    }
    patch.update(
        _codex_observation_patch(
            session,
            external_session_ref=external_session_ref,
            codex_session_ref=codex_session_ref,
            codex_thread_ref=codex_thread_ref,
            evidence_refs=evidence_refs or [],
            progress_summary=codex_progress_summary,
        )
    )
    record = _start_executor_session(paths, session, patch, summary=summary)
    _record_session_progress(
        paths,
        session,
        record,
        event_type="executor_dispatched",
        summary=summary or "Wrapper attached an observed executor session reference.",
        evidence_refs=list(evidence_refs or []),
        codex_progress_summary=codex_progress_summary,
        codex_session_ref=codex_session_ref,
        codex_thread_ref=codex_thread_ref,
    )
    _append_executor_event(paths, session_id, "executor_session_attached", record)
    return {"schema_version": "executor_session_result/v1", "executor_session": record, "status": build_executor_session_status(paths, session)}


def record_executor_session_result(
    paths: OmhPaths,
    session_id: str,
    *,
    result: str,
    evidence_refs: list[str] | tuple[str, ...] | None = None,
    summary: str = "",
    codex_progress_summary: dict[str, object] | None = None,
) -> dict[str, object]:
    if result not in EXECUTOR_SESSION_OBSERVED_RESULTS:
        raise ExecutorSessionError("executor result must be completed, blocked, cancelled, or failed")
    session = _existing_session(paths, session_id)
    require_not_terminal(
        session,
        "status",
        ("cancelled",),
        "record an executor result for this wrapper session",
        error_type=ExecutorSessionError,
    )
    _require_prepared_handoff(session)
    refs = list(evidence_refs or [])
    summary = summary or f"Wrapper recorded executor result: {result}."

    def result_patch(current: dict[str, Any]) -> dict[str, Any]:
        linked_status, linked_status_error = _linked_status_result(paths, session)
        if linked_status_error:
            raise ExecutorSessionError(linked_status_error)
        if not _dispatch_observed(current, linked_status, _runtime_status(paths, session)) and not bool(current.get("attached", False)):
            raise ExecutorSessionError("cannot record executor result before an executor session is opened or attached")
        recorded = _result_status({}, linked_status)
        if recorded not in ("not_observed", result):
            raise ExecutorSessionError(f"cannot record executor result {result}: the linked run is already recorded as {recorded}")
        _record_codex_result_if_needed(paths, session, result=result, evidence_refs=refs)
        patch = {"status": result, "result": result, "result_observed": True, "evidence_refs": refs, "summary": summary}
        if isinstance(codex_progress_summary, dict):
            patch["codex_progress"] = codex_progress_summary
            patch["codex_session"] = build_codex_session_observation(
                selected_executor_profile=_selected_executor(session, current),
                external_session_ref=str(current.get("external_session_ref", "")),
                codex_session_ref=_nested_string(current, "codex_session", "session_ref"),
                codex_thread_ref=_nested_string(current, "codex_session", "thread_ref"),
                evidence_refs=refs,
                progress_summary=codex_progress_summary,
            )
        return patch

    record = _update_executor_session(paths, session, result_patch)
    _record_session_progress(
        paths,
        session,
        record,
        event_type=_progress_event_for_result(result),
        summary=summary,
        evidence_refs=refs,
        codex_progress_summary=codex_progress_summary,
    )
    _append_executor_event(paths, session_id, f"executor_session_{result}", record)
    return {"schema_version": "executor_session_result/v1", "executor_session": record, "status": build_executor_session_status(paths, session)}


def request_executor_session_verification(
    paths: OmhPaths,
    session_id: str,
    *,
    evidence_refs: list[str] | tuple[str, ...] | None = None,
    summary: str = "",
) -> dict[str, object]:
    session = _existing_session(paths, session_id)
    _require_prepared_handoff(session)

    def request_patch(current: dict[str, Any]) -> dict[str, Any]:
        linked_status, linked_status_error = _linked_status_result(paths, session)
        if linked_status_error:
            raise ExecutorSessionError(linked_status_error)
        if _result_status(current, linked_status) != "completed":
            raise ExecutorSessionError("cannot request Hermes verification before executor completion is recorded")
        return {
            "verification": "requested",
            "verification_requested": True,
            "evidence_refs": list(evidence_refs or []),
            "summary": summary or "Hermes verification was requested; verification evidence is not observed yet.",
        }

    record = _update_executor_session(paths, session, request_patch)
    _append_executor_event(paths, session_id, "executor_session_verification_requested", record)
    return {"schema_version": "executor_session_result/v1", "executor_session": record, "status": build_executor_session_status(paths, session)}


def enhance_chat_response_with_executor_session(
    response: dict[str, object],
    executor_status: dict[str, object],
) -> dict[str, object]:
    updated = dict(response)
    state = dict(updated.get("state", {})) if isinstance(updated.get("state"), dict) else {}
    session_status = {
        "schema_version": executor_status.get("schema_version", EXECUTOR_SESSION_STATUS_SCHEMA_VERSION),
        "coding_agent": executor_status.get("coding_agent", ""),
        "executor_session": executor_status.get("executor_session", ""),
        "workspace_isolation": executor_status.get("workspace_isolation", {}),
        "dispatch": executor_status.get("dispatch", ""),
        "result": executor_status.get("result", ""),
        "verification": executor_status.get("verification", ""),
    }
    capability_snapshot = executor_status.get("executor_capability_snapshot")
    if isinstance(capability_snapshot, dict) and capability_snapshot:
        session_status["executor_capability_snapshot"] = capability_snapshot
    codex_session = executor_status.get("codex_session")
    if isinstance(codex_session, dict) and codex_session:
        session_status["codex_session"] = codex_session
    codex_progress = executor_status.get("codex_progress")
    if isinstance(codex_progress, dict) and codex_progress:
        session_status["codex_progress"] = codex_progress
    executor_progress = executor_status.get("executor_progress")
    if isinstance(executor_progress, dict) and executor_progress:
        session_status["executor_progress"] = executor_progress
    hermes_harness = executor_status.get("hermes_coding_harness")
    if isinstance(hermes_harness, dict) and hermes_harness:
        session_status["hermes_coding_harness"] = hermes_harness
        updated["hermes_coding_harness"] = hermes_harness
    for key in ("progress_reporting", "progress_events", "latest_progress_event", "omitted_progress_event_count"):
        value = executor_status.get(key)
        if value:
            session_status[key] = value
    state["executor_session_status"] = session_status
    updated["state"] = state
    actions = [action for action in updated.get("actions", []) if isinstance(action, dict)]
    action_ids = {str(action.get("id", "")) for action in actions}
    for action in _executor_surface_actions(executor_status):
        action_id = str(action.get("id", ""))
        if action_id in action_ids:
            continue
        actions.append(action)
        action_ids.add(action_id)
    updated["actions"] = actions
    status_lines = executor_status.get("status_lines")
    if isinstance(status_lines, list):
        updated["executor_status_lines"] = status_lines
    status_card = updated.get("status_card")
    if isinstance(status_card, dict):
        updated["status_card"] = enhance_status_card_with_executor_session(status_card, executor_status)
    return updated


def enhance_status_card_with_executor_session(
    status_card: dict[str, object],
    executor_status: dict[str, object],
) -> dict[str, object]:
    updated = dict(status_card)
    updated["executor_session_status"] = _executor_status_summary(executor_status)
    capability_snapshot = executor_status.get("executor_capability_snapshot")
    if isinstance(capability_snapshot, dict) and capability_snapshot:
        updated["executor_capability_snapshot"] = capability_snapshot
    else:
        updated.pop("executor_capability_snapshot", None)
    updated["workspace_isolation"] = executor_status.get("workspace_isolation", {})
    for key in (
        "codex_session",
        "codex_progress",
        "executor_progress",
        "hermes_coding_harness",
        "progress_reporting",
        "progress_events",
        "latest_progress_event",
        "omitted_progress_event_count",
    ):
        value = executor_status.get(key)
        if isinstance(value, (dict, list)) and value:
            updated[key] = value
        elif isinstance(value, int) and value:
            updated[key] = value
        else:
            updated.pop(key, None)
    updated["executor_status_lines"] = list(executor_status.get("status_lines", [])) if isinstance(executor_status.get("status_lines"), list) else []
    updated["executor_display_status_lines"] = (
        list(executor_status.get("display_status_lines", [])) if isinstance(executor_status.get("display_status_lines"), list) else []
    )
    executor_next_action = _next_executor_action(executor_status)
    updated["executor_next_action"] = executor_next_action
    updated["executor_next_action_label"] = _executor_action_label(executor_status, executor_next_action)
    updated["executor_actions"] = _executor_surface_actions(executor_status)
    return updated


def build_executor_session_status_card(executor_status: dict[str, object]) -> dict[str, object]:
    result = str(executor_status.get("result", "not_observed"))
    dispatch = str(executor_status.get("dispatch", "not_observed"))
    verification = str(executor_status.get("verification", "not_requested"))
    next_action = _next_executor_action(executor_status)
    next_action_label = _executor_action_label(executor_status, next_action)
    card = {
        "schema_version": "status_card/v1",
        "run_id": "",
        "kind": "executor_session",
        "severity": _executor_status_card_severity(result, verification),
        "headline": "Executor session status",
        "summary": "Hermes can show the selected coding-agent session without claiming unobserved execution, verification, review, CI, or merge.",
        "next_action": next_action,
        "next_action_label": next_action_label,
        "primary_action": next_action,
        "primary_action_label": next_action_label,
        "steps": [
            _card_step("handoff", "Handoff", "complete" if executor_status.get("handoff") == "prepared" else "pending", "Executor handoff prepared by Hermes."),
            _card_step(
                "workspace_isolation",
                "Workspace",
                _isolation_step_state(executor_status.get("workspace_isolation")),
                "Worktree/session isolation guidance is prepared separately from observed worktree creation.",
            ),
            _card_step("dispatch", "Dispatch", "complete" if dispatch == "observed" else "pending", "Observed wrapper open or attach event."),
            _card_step("result", "Result", _result_step_state(result), "Observed executor result."),
            _card_step("verification", "Verification", _verification_step_state(verification), "Hermes verification request or observed verification evidence."),
        ],
        "claim_boundary": executor_status.get("claim_boundary", _claim_boundary()),
    }
    return enhance_status_card_with_executor_session(card, executor_status)


def _existing_session(paths: OmhPaths, session_id: str) -> dict[str, Any]:
    session = read_runtime_record(paths.runtime_wrapper_sessions_dir / session_id / "session.json")
    if not session:
        raise FileNotFoundError(session_id)
    return session


def _default_executor_session(session: dict[str, Any]) -> dict[str, Any]:
    executor = str(session.get("selected_executor_profile") or "choose")
    return {
        "schema_version": EXECUTOR_SESSION_SCHEMA_VERSION,
        "record_type": EXECUTOR_SESSION_RECORD_TYPE,
        "session_id": str(session.get("session_id", "")),
        "updated_at": str(session.get("updated_at", "")) or utc_now(),
        "selected_executor_profile": executor,
        "session_kind": _session_kind(session),
        "status": "prepared" if _handoff_state(session) == "prepared" else "not_started",
        "open_action": "not_observed",
        "attached": False,
        "external_session_ref": "",
        "dispatch_observed": False,
        "result": "not_observed",
        "result_observed": False,
        "verification": "not_requested",
        "verification_requested": False,
        "evidence_refs": [],
        "summary": "",
        "claim_boundary": _claim_boundary(),
    }


def _executor_capability_snapshot(paths: OmhPaths, session: dict[str, Any]) -> dict[str, object]:
    handoff = _session_handoff(paths, session)
    snapshot = handoff.get("executor_capability_snapshot") if isinstance(handoff, dict) else None
    if not isinstance(snapshot, dict) or validate_executor_capability_snapshot(snapshot):
        return {}
    if str(snapshot.get("executor", "")) != str(session.get("selected_executor_profile", "")):
        return {}
    return snapshot


def _session_handoff(paths: OmhPaths, session: dict[str, Any]) -> dict[str, Any]:
    for key in ("prompt_handoff", "runtime_handoff"):
        handoff = session.get(key)
        if isinstance(handoff, dict) and handoff:
            return handoff
    run_id = str(session.get("current_run_id", ""))
    if not run_id:
        return {}
    coding = read_runtime_record(paths.runtime_runs_dir / run_id / CODING_DELEGATION_FILE)
    handoff = coding.get("executor_handoff") if isinstance(coding, dict) else None
    return handoff if isinstance(handoff, dict) else {}


def _default_isolation_status() -> dict[str, object]:
    return {
        "schema_version": "worktree_session_isolation_status/v1",
        "status": "not_applicable",
        "strategy": "same_workspace_ok",
        "risk_level": "low",
        "next_action": "open_executor_session",
        "observed": False,
        "plan": {},
        "claim_boundary": "No workspace isolation claim is made without a prepared isolation plan.",
    }


def _executor_surface_actions(executor_status: dict[str, object]) -> list[dict[str, object]]:
    if str(executor_status.get("handoff", "")) != "prepared":
        return []
    return [action for action in executor_status.get("actions", []) if isinstance(action, dict)]


def _start_executor_session(paths: OmhPaths, session: dict[str, Any], patch: dict[str, Any], *, summary: str) -> dict[str, Any]:
    """Store an opened or attached session; refused once a result is recorded, and then no dispatch is recorded either."""

    def start_patch(current: dict[str, Any]) -> dict[str, Any]:
        _require_no_observed_result(paths, session, current)
        return patch

    def observe(record: dict[str, Any]) -> None:
        if patch["dispatch_observed"]:
            _observe_dispatch(paths, session, record, summary=summary, evidence_refs=patch["evidence_refs"])

    return _update_executor_session(paths, session, start_patch, before_write=observe)


def _update_executor_session(
    paths: OmhPaths,
    session: dict[str, Any],
    patch_for: Callable[[dict[str, Any]], dict[str, Any]],
    *,
    before_write: Callable[[dict[str, Any]], None] = lambda record: None,
) -> dict[str, Any]:
    """The one write of executor_session.json: ``patch_for`` decides on what is stored now, under the lock, or raises.

    ``before_write`` gets the valid new record, for what has to be on file before it.
    """
    session_id = str(session.get("session_id", ""))

    def merge(stored: dict[str, Any]) -> dict[str, Any]:
        # A stored record that is not valid counts as none, as it does for every reader.
        current = _default_executor_session(session) if validate_executor_session_record(stored) else stored
        merged = {
            **current,
            **patch_for(current),
            "schema_version": EXECUTOR_SESSION_SCHEMA_VERSION,
            "record_type": EXECUTOR_SESSION_RECORD_TYPE,
            "session_id": session_id,
            "selected_executor_profile": _selected_executor(session, current),
            "session_kind": _session_kind(session),
            "updated_at": utc_now(),
            "claim_boundary": _claim_boundary(),
        }
        merged["evidence_refs"] = _compact_list(merged.get("evidence_refs", []))
        merged["summary"] = compact_visible_text(merged.get("summary", ""), max_chars=MAX_SUMMARY_CHARS)
        errors = validate_executor_session_record(merged)
        if errors:
            raise ExecutorSessionError(errors[0])
        before_write(merged)
        return merged

    result = guarded_record_update(
        _executor_session_path(paths, session_id),
        mutate=merge,
        operation="write_executor_session",
        lock_name=EXECUTOR_SESSION_FILE,
        default={},
    )
    return result.record if isinstance(result, DuplicateMutationReplay) else result


def _codex_observation_patch(
    session: dict[str, Any],
    *,
    external_session_ref: str,
    codex_session_ref: str,
    codex_thread_ref: str,
    evidence_refs: list[str] | tuple[str, ...],
    progress_summary: dict[str, object] | None,
) -> dict[str, object]:
    executor = str(session.get("selected_executor_profile") or "choose")
    progress = progress_summary if isinstance(progress_summary, dict) else {}
    observation = build_codex_session_observation(
        selected_executor_profile=executor,
        external_session_ref=external_session_ref,
        codex_session_ref=codex_session_ref,
        codex_thread_ref=codex_thread_ref,
        evidence_refs=evidence_refs,
        progress_summary=progress,
    )
    if not observation:
        return {}
    patch: dict[str, object] = {"codex_session": observation}
    if progress:
        patch["codex_progress"] = progress
    return patch


def _write_executor_session(paths: OmhPaths, record: dict[str, Any]) -> dict[str, Any]:
    path = _executor_session_path(paths, str(record["session_id"]))

    def _validate(final: dict[str, Any]) -> None:
        errors = validate_executor_session_record(final)
        if errors:
            raise ExecutorSessionError(errors[0])

    result = guarded_record_update(
        path,
        mutate=lambda current: {
            **record,
            "record_revision": current.get("record_revision", 0),
            "applied_mutations": current.get("applied_mutations", {}),
            **(
                {"applied_mutations_floor_revision": current["applied_mutations_floor_revision"]}
                if "applied_mutations_floor_revision" in current
                else {}
            ),
        },
        operation="write_executor_session",
        lock_name=EXECUTOR_SESSION_FILE,
        validate=_validate,
        default={},
    )
    return result.record if isinstance(result, DuplicateMutationReplay) else result


def validate_executor_session_record(record: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    allowed = {
        "schema_version",
        "record_type",
        "session_id",
        "updated_at",
        "selected_executor_profile",
        "session_kind",
        "status",
        "open_action",
        "attached",
        "external_session_ref",
        "dispatch_observed",
        "result",
        "result_observed",
        "verification",
        "verification_requested",
        "evidence_refs",
        "summary",
        "codex_session",
        "codex_progress",
        "claim_boundary",
        "record_revision",
        "applied_mutations",
        # Present only once applied_mutations eviction has moved the floor.
        "applied_mutations_floor_revision",
    }
    extra = sorted(set(record) - allowed)
    if extra:
        errors.append(f"executor_session has unsupported keys: {extra}")
    if record.get("schema_version") != EXECUTOR_SESSION_SCHEMA_VERSION:
        errors.append("executor_session schema_version is invalid")
    if record.get("record_type") != EXECUTOR_SESSION_RECORD_TYPE:
        errors.append("executor_session record_type is invalid")
    for key in (
        "session_id",
        "updated_at",
        "selected_executor_profile",
        "session_kind",
        "status",
        "open_action",
        "external_session_ref",
        "result",
        "verification",
        "summary",
        "claim_boundary",
    ):
        if not isinstance(record.get(key), str):
            errors.append(f"executor_session {key} must be a string")
    if not str(record.get("session_id", "")).startswith("ws-"):
        errors.append("executor_session session_id must start with ws-")
    if record.get("selected_executor_profile") not in CODING_EXECUTOR_TARGETS:
        errors.append(f"executor_session selected_executor_profile is invalid: {record.get('selected_executor_profile')!r}")
    if record.get("status") not in EXECUTOR_SESSION_STATUSES:
        errors.append(f"executor_session status is invalid: {record.get('status')!r}")
    if record.get("result") not in EXECUTOR_SESSION_RESULTS:
        errors.append(f"executor_session result is invalid: {record.get('result')!r}")
    if record.get("verification") not in EXECUTOR_SESSION_VERIFICATION_STATUSES:
        errors.append(f"executor_session verification is invalid: {record.get('verification')!r}")
    for key in ("attached", "dispatch_observed", "result_observed", "verification_requested"):
        if not isinstance(record.get(key), bool):
            errors.append(f"executor_session {key} must be boolean")
    if not isinstance(record.get("evidence_refs"), list):
        errors.append("executor_session evidence_refs must be a list")
    else:
        for index, value in enumerate(record["evidence_refs"]):
            if not isinstance(value, str):
                errors.append(f"executor_session evidence_refs[{index}] must be a string")
    for key in ("codex_session", "codex_progress"):
        if key in record and not isinstance(record.get(key), dict):
            errors.append(f"executor_session {key} must be an object")
    if record.get("result") != "not_observed" and record.get("result_observed") is not True:
        errors.append("executor_session observed result requires result_observed=true")
    if record.get("verification") == "requested" and record.get("verification_requested") is not True:
        errors.append("executor_session requested verification requires verification_requested=true")
    errors.extend(revision_field_errors(record, "executor_session"))
    return errors


def read_executor_session_result(session_dir: Path) -> tuple[dict[str, Any] | None, str | None]:
    path = session_dir / EXECUTOR_SESSION_FILE
    try:
        record = read_json_object(path)
    except (OSError, JSONDecodeError, ValueError) as exc:
        return None, f"{path}: {exc}"
    if not record:
        return None, None
    errors = validate_executor_session_record(record)
    return record, f"{path}: {errors[0]}" if errors else None


def _observe_dispatch(
    paths: OmhPaths,
    session: dict[str, Any],
    record: dict[str, Any],
    *,
    summary: str,
    evidence_refs: list[str],
) -> None:
    run_id = str(session.get("current_run_id", ""))
    if run_id:
        try:
            status = report_codex_delegation_lifecycle(paths, run_id)
            if status.get("next_action") == "dispatch_to_executor":
                record_codex_dispatch(paths, run_id)
        except (CodingLifecycleError, FileNotFoundError) as exc:
            raise ExecutorSessionError(str(exc)) from exc
        return
    if session.get("status") != "runtime_handoff_prepared":
        return
    runtime_profile = _selected_executor(session, record)
    target_dir = _session_dir(paths, str(session.get("session_id", "")))
    observations, _errors = read_runtime_observations_result(target_dir)
    runtime_start = [
        item
        for item in runtime_observations_for_target(observations, "wrapper_session", str(session.get("session_id", "")))
        if item.get("event_type") == "runtime_start" and item.get("status") == "observed"
    ]
    if runtime_start:
        return
    write_runtime_observation(
        target_dir,
        {
            "target_type": "wrapper_session",
            "target_id": str(session.get("session_id", "")),
            "runtime_profile": runtime_profile,
            "event_type": "runtime_start",
            "status": "observed",
            "participants": [runtime_profile],
            "evidence_refs": evidence_refs,
            "summary": summary or "Hermes or the wrapper observed the runtime session start action.",
        },
    )


def _record_codex_result_if_needed(
    paths: OmhPaths,
    session: dict[str, Any],
    *,
    result: str,
    evidence_refs: list[str],
) -> None:
    run_id = str(session.get("current_run_id", ""))
    if not run_id:
        return
    try:
        status = report_codex_delegation_lifecycle(paths, run_id)
    except FileNotFoundError as exc:
        raise ExecutorSessionError(f"linked runtime run not found: {run_id}") from exc
    next_action = str(status.get("next_action", ""))
    if next_action == "dispatch_to_executor":
        raise ExecutorSessionError("cannot record Codex result before dispatch is observed")
    if next_action != "wait_for_executor_evidence":
        return
    try:
        record_codex_result(paths, run_id, result=result, participants=["codex"], evidence_refs=evidence_refs)
    except CodingLifecycleError as exc:
        raise ExecutorSessionError(str(exc)) from exc


def _record_session_progress(
    paths: OmhPaths,
    session: dict[str, Any],
    record: dict[str, Any],
    *,
    event_type: str,
    summary: str,
    evidence_refs: list[str] | tuple[str, ...] | None = None,
    codex_progress_summary: dict[str, object] | None = None,
    codex_session_ref: str = "",
    codex_thread_ref: str = "",
) -> None:
    executor = _selected_executor(session, record)
    if executor == "hermes":
        return
    try:
        binding = read_progress_binding(paths, "wrapper_session", str(session.get("session_id", "")))
        if binding is None:
            binding = build_progress_binding(
                target_type="wrapper_session",
                target_id=str(session.get("session_id", "")),
                executor_profile=executor,
                source="wrapper_session",
                channel_ref=str(session.get("channel_ref", "")),
                thread_ref=str(session.get("thread_ref", "")),
                delivery_target=str(session.get("source", "")),
                evidence_refs=list(evidence_refs or []),
                codex_session_ref=codex_session_ref
                or _nested_string(record, "codex_session", "session_ref")
                or (str(record.get("external_session_ref", "")) if executor == "codex" else ""),
                codex_thread_ref=codex_thread_ref or _nested_string(record, "codex_session", "thread_ref"),
                claude_session_ref=str(record.get("external_session_ref", "")) if executor == "claude-code" else "",
            )
        use_observed_codex_signal = executor == "codex" and event_type == "executor_dispatched" and isinstance(codex_progress_summary, dict)
        signal = build_safe_progress_signal(
            executor_profile=str(binding.get("executor_profile", executor)),
            codex_progress_summary=codex_progress_summary if executor == "codex" else None,
            explicit_event_type="" if use_observed_codex_signal else event_type,
            explicit_summary="" if use_observed_codex_signal else summary,
            evidence_refs=list(evidence_refs or []),
        )
        observe_executor_progress(paths, binding, signal)
    except (ExecutorProgressError, OSError, ValueError) as exc:
        _append_executor_event(
            paths,
            str(session.get("session_id", "")),
            "executor_progress_error",
            record,
            level="warning",
            message="executor progress metadata could not be recorded",
            extra_data={"progress_error": _progress_error_summary(str(exc))},
        )
        return


def _executor_progress_status(paths: OmhPaths, session_id: str) -> dict[str, object]:
    try:
        binding = read_progress_binding(paths, "wrapper_session", session_id)
    except (ExecutorProgressError, OSError, ValueError) as exc:
        return _executor_progress_error_status(exc)
    if not binding:
        return {}
    refreshed = refresh_binding_freshness(binding)
    event = latest_progress_event(paths, refreshed)
    report = latest_progress_report(paths, refreshed)
    return {
        "binding_id": refreshed.get("binding_id", ""),
        "instance_id": refreshed.get("instance_id", ""),
        "executor_profile": refreshed.get("executor_profile", ""),
        "state": refreshed.get("state", ""),
        "correlation_root": refreshed.get("correlation_root", ""),
        "latest_event": event,
        "latest_report": report,
        "last_observed_at": refreshed.get("last_observed_at", ""),
        "last_reported_at": refreshed.get("last_reported_at", ""),
        "claim_boundary": refreshed.get("claim_boundary", ""),
    }


def _executor_progress_error_status(exc: Exception) -> dict[str, object]:
    return {
        "state": "diagnostic_error",
        "diagnostic_only": True,
        "progress_error": "progress artifact I/O error" if isinstance(exc, OSError) else _progress_error_summary(str(exc)),
        "claim_boundary": "Progress diagnostics are not result, verification, review, CI, merge-readiness, or merge evidence.",
    }


def _nested_string(record: dict[str, Any], *keys: str) -> str:
    value: object = record
    for key in keys:
        if not isinstance(value, dict):
            return ""
        value = value.get(key)
    return str(value or "")


def _progress_event_for_result(result: str) -> str:
    return {
        "completed": "executor_completed",
        "blocked": "executor_blocked",
        "failed": "executor_failed",
        "cancelled": "executor_cancelled",
    }.get(result, "progress_observed")


def _linked_status_result(paths: OmhPaths, session: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    run_id = str(session.get("current_run_id", ""))
    if not run_id:
        return {}, None
    try:
        return report_codex_delegation_lifecycle(paths, run_id), None
    except FileNotFoundError:
        return {}, f"linked runtime run not found: {run_id}"


def _runtime_status(paths: OmhPaths, session: dict[str, Any]) -> dict[str, Any]:
    if session.get("status") != "runtime_handoff_prepared":
        return {}
    observations, _errors = read_runtime_observations_result(_session_dir(paths, str(session.get("session_id", ""))))
    return summarize_runtime_observation_status(
        runtime_observations_for_target(observations, "wrapper_session", str(session.get("session_id", "")))
    )


def _isolation_status(
    paths: OmhPaths,
    session: dict[str, Any],
    linked_status: dict[str, Any],
    runtime_status: dict[str, Any],
) -> dict[str, object]:
    plan = _isolation_plan_for_session(paths, session, linked_status)
    if not plan:
        return _default_isolation_status()
    strategy = str(plan.get("strategy", "same_workspace_ok"))
    observed_events = runtime_status.get("observed_events", []) if isinstance(runtime_status, dict) else []
    observed = isinstance(observed_events, list) and "worktree_creation" in observed_events
    if observed:
        status = "observed"
        next_action = "open_executor_session"
    elif strategy == "same_workspace_ok":
        status = "not_required"
        next_action = "open_executor_session"
    else:
        status = "prepared_not_observed"
        next_action = "prepare_worktree"
    return {
        "schema_version": "worktree_session_isolation_status/v1",
        "status": status,
        "strategy": strategy,
        "risk_level": str(plan.get("risk_level", "")),
        "next_action": next_action,
        "observed": observed,
        "plan": plan,
        "claim_boundary": (
            "Workspace isolation status is derived from prepared handoff metadata and observed runtime records. "
            "Prepared isolation is not proof that a worktree, branch, worker, or executor exists."
        ),
    }


def _isolation_plan_for_session(
    paths: OmhPaths,
    session: dict[str, Any],
    linked_status: dict[str, Any],
) -> dict[str, Any]:
    for key in ("prompt_handoff", "runtime_handoff"):
        handoff = session.get(key)
        if isinstance(handoff, dict) and isinstance(handoff.get("isolation_plan"), dict):
            return dict(handoff["isolation_plan"])
    run_id = str(session.get("current_run_id", "") or linked_status.get("run_id", ""))
    if run_id:
        coding = read_runtime_record(paths.runtime_runs_dir / run_id / CODING_DELEGATION_FILE)
        if isinstance(coding, dict):
            if isinstance(coding.get("isolation_plan"), dict):
                return dict(coding["isolation_plan"])
            handoff = coding.get("executor_handoff")
            if isinstance(handoff, dict) and isinstance(handoff.get("isolation_plan"), dict):
                return dict(handoff["isolation_plan"])
    return {}


def _dispatch_observed(
    record: dict[str, Any],
    linked_status: dict[str, Any],
    runtime_status: dict[str, Any],
    *,
    linked_status_error: str | None = None,
) -> bool:
    if linked_status_error:
        return False
    if bool(record.get("dispatch_observed", False)):
        return True
    if linked_status and str(linked_status.get("next_action", "")) != "dispatch_to_executor":
        return True
    if runtime_status and "runtime_start" in runtime_status.get("observed_events", []):
        return True
    return False


def _result_status(record: dict[str, Any], linked_status: dict[str, Any], *, linked_status_error: str | None = None) -> str:
    if linked_status_error:
        return "not_observed"
    linked_execution = linked_status.get("execution", {}) if linked_status else {}
    if isinstance(linked_execution, dict) and linked_execution.get("observed"):
        return str(linked_execution.get("status", "not_observed"))
    return str(record.get("result", "not_observed"))


def _verification_status(record: dict[str, Any], linked_status: dict[str, Any], *, linked_status_error: str | None = None) -> str:
    if linked_status_error:
        return "not_requested"
    linked_verification = linked_status.get("verification", {}) if linked_status else {}
    if isinstance(linked_verification, dict) and linked_verification.get("observed"):
        return "observed"
    return str(record.get("verification", "not_requested"))


def _agent_state(record: dict[str, Any], dispatch_observed: bool, result_status: str) -> str:
    if result_status in EXECUTOR_SESSION_OBSERVED_RESULTS:
        return result_status
    if dispatch_observed or bool(record.get("attached", False)):
        return "running"
    if str(record.get("status", "")) == "not_started":
        return "idle"
    return "prepared"


def _selected_executor(session: dict[str, Any], record: dict[str, Any]) -> str:
    return str(record.get("selected_executor_profile") or session.get("selected_executor_profile") or "choose")


def _handoff_state(session: dict[str, Any]) -> str:
    return "prepared" if session.get("status") in {"handoff_prepared", "prompt_handoff_prepared", "runtime_handoff_prepared"} else "not_prepared"


def _session_kind(session: dict[str, Any]) -> str:
    if session.get("current_run_id"):
        return "codex_lifecycle"
    if session.get("status") == "runtime_handoff_prepared":
        return "runtime_handoff"
    if session.get("status") == "prompt_handoff_prepared":
        return "prompt_only"
    return "wrapper_session"


def _require_prepared_handoff(session: dict[str, Any]) -> None:
    if _handoff_state(session) != "prepared":
        raise ExecutorSessionError("executor session actions require a prepared handoff")


def _require_no_observed_result(paths: OmhPaths, session: dict[str, Any], current: dict[str, Any]) -> None:
    linked_status, linked_status_error = _linked_status_result(paths, session)
    if linked_status_error:
        raise ExecutorSessionError(linked_status_error)
    if _result_status(current, linked_status) != "not_observed":
        raise ExecutorSessionError("cannot open or attach an executor session after executor result is recorded")


def _open_label(executor: str) -> str:
    if executor == "codex":
        return "Start Codex session"
    if executor == "claude-code":
        return "Start Claude Code session"
    if executor == "hermes":
        return "Start Hermes coding session"
    return f"Start {executor_label(executor)} session"


def _executor_launch_contract(
    executor: str,
    session: dict[str, Any],
    *,
    isolation_status: dict[str, object] | None = None,
) -> dict[str, object]:
    label = _surface_executor_label(executor, handoff_state=_handoff_state(session))
    prompt_placeholder = "{executor_prompt}"
    shell_placeholder = "{executor_prompt_shell_quoted}"
    workspace_placeholder = "{workspace_path}"
    workspace_shell_placeholder = "{workspace_path_shell_quoted}"
    templates = _launch_command_templates(
        executor,
        prompt_placeholder,
        shell_placeholder,
        workspace_placeholder,
        workspace_shell_placeholder,
    )
    isolation_status = isolation_status or _default_isolation_status()
    has_terminal_launch = any(str(template.get("shell_command_template", "")) for template in templates)
    return {
        "schema_version": EXECUTOR_LAUNCH_SCHEMA_VERSION,
        "selected_executor_profile": executor,
        "executor_label": label,
        "mode": "interactive_terminal_or_app",
        "session_start_owner": "hermes_or_wrapper",
        "decision_owner": "hermes_agent",
        "backend_action_owner": "wrapper",
        "configured_executor_profile": executor,
        "ui_only": True,
        "terminal_launch_available": has_terminal_launch,
        "execution_policy": "copyable_instruction_only",
        "session_start_capability": "terminal_command_available" if has_terminal_launch else "prompt_or_runtime_contract_only",
        "session_start_policy": (
            "Hermes or the wrapper may start a terminal/app session for the configured coding agent when "
            "terminal_launch_available is true, then call open-executor with observed evidence once that session exists."
        ),
        "not_backend_execution": True,
        "not_omh_backend_execution": True,
        "omh_execution_role": "contract_and_observation_only",
        "prompt_placeholder": prompt_placeholder,
        "prompt_source": "prepared handoff prompt or original chat message held by the wrapper at click time",
        "workspace_placeholder": workspace_placeholder,
        "workspace_shell_placeholder": workspace_shell_placeholder,
        "workspace_isolation": isolation_status,
        "workspace_hint": _workspace_hint(isolation_status),
        "command_templates": templates,
        "copy_blocks": _launch_copy_blocks(label, prompt_placeholder, templates),
        "resume_capability": _resume_capability_template(executor),
        "after_launch_backend_action": "open-executor",
        "observed_transition": "dispatch/open observed",
        "claim_boundary": (
            "This is a Hermes/wrapper session-start contract, not proof of execution. The local backend does not launch the coding agent itself; "
            "record observed dispatch/open only after Hermes or the wrapper actually starts or attaches the executor session."
        ),
    }


def _launch_command_templates(
    executor: str,
    prompt_placeholder: str,
    shell_placeholder: str,
    workspace_placeholder: str,
    workspace_shell_placeholder: str,
) -> list[dict[str, object]]:
    if executor == "codex":
        return [
            {
                "id": "codex_interactive_prompt",
                "label": "Open Codex with this prompt",
                "argv_template": ["codex", prompt_placeholder],
                "shell_command_template": f"codex {shell_placeholder}",
                "when_to_use": "Use when the current terminal is already in the target repository.",
            },
            {
                "id": "codex_interactive_workspace",
                "label": "Open Codex in a specific workspace",
                "argv_template": ["codex", "--cd", workspace_placeholder, prompt_placeholder],
                "shell_command_template": f"codex --cd {workspace_shell_placeholder} {shell_placeholder}",
                "when_to_use": "Use when the wrapper knows the repository path and wants Codex rooted there.",
            },
            {
                "id": "codex_resume_session",
                "label": "Resume an observed Codex session",
                "argv_template": ["codex", "exec", "resume", "{codex_session_ref}"],
                "shell_command_template": "codex exec resume {codex_session_ref_shell_quoted}",
                "when_to_use": "Use only after recorded status shows an observed Codex session_ref for this handoff or follow-up.",
            },
        ]
    if executor == "claude-code":
        return [
            {
                "id": "claude_code_interactive_prompt",
                "label": "Open Claude Code with this prompt",
                "argv_template": ["claude", prompt_placeholder],
                "shell_command_template": f"claude {shell_placeholder}",
                "when_to_use": "Use when the current terminal is already in the target repository.",
            },
            {
                "id": "claude_code_interactive_workspace",
                "label": "Open Claude Code with workspace access",
                "argv_template": ["claude", "--add-dir", workspace_placeholder, prompt_placeholder],
                "shell_command_template": f"claude --add-dir {workspace_shell_placeholder} {shell_placeholder}",
                "when_to_use": "Use when the wrapper knows the repository path and should grant Claude Code explicit workspace access.",
            },
        ]
    return [
        {
            "id": "copy_prompt_to_executor",
            "label": f"Copy prompt for {executor_label(executor)}",
            "argv_template": [prompt_placeholder],
            "launch_mode": "prompt_only",
            "when_to_use": "Use when this executor does not have a deterministic local launch command in OMH.",
        }
    ]


def _launch_copy_blocks(
    label: str,
    prompt_placeholder: str,
    templates: list[dict[str, object]],
) -> list[dict[str, object]]:
    blocks: list[dict[str, object]] = [
        {
            "id": "copy_prompt",
            "label": f"Copy prompt for {label}",
            "text_template": prompt_placeholder,
        }
    ]
    first_shell_template = str(templates[0].get("shell_command_template", "")) if templates else ""
    if first_shell_template:
        blocks.append(
            {
                "id": "copy_terminal_command",
                "label": f"Copy {label} terminal command",
                "text_template": first_shell_template,
            }
        )
    return blocks


def _resume_capability_template(executor: str) -> dict[str, object]:
    if executor != "codex":
        return {
            "available": False,
            "reason": "Resume command template is only defined for Codex executor sessions.",
        }
    return {
        "schema_version": "codex_resume_contract/v1",
        "available": True,
        "requires_observed_session_ref": True,
        "argv_template": ["codex", "exec", "resume", "{codex_session_ref}"],
        "shell_command_template": "codex exec resume {codex_session_ref_shell_quoted}",
        "execution_policy": "copyable_instruction_only",
        "backend_action_owner": "wrapper",
        "not_omh_backend_execution": True,
        "claim_boundary": (
            "This is a resume-capable launch contract for wrappers. The wrapper backend does not run Codex or claim "
            "resumed work until observed session or result evidence is recorded."
        ),
    }


def _isolation_action(
    session: dict[str, Any],
    base_payload: dict[str, object],
    isolation_status: dict[str, object],
    *,
    status_blocker: str,
    result_status: str,
) -> dict[str, object] | None:
    if str(isolation_status.get("next_action", "")) != "prepare_worktree":
        return None
    return _action(
        "prepare_worktree",
        "Prepare worktree",
        "primary",
        enabled=not status_blocker and _handoff_state(session) == "prepared" and result_status == "not_observed",
        payload={
            **base_payload,
            "backend_action": "prepare-worktree",
            "disabled_reason": status_blocker,
            "isolation_plan": isolation_status.get("plan", {}),
            "claim_boundary": isolation_status.get("claim_boundary", ""),
        },
    )


def _workspace_hint(isolation_status: dict[str, object]) -> str:
    strategy = str(isolation_status.get("strategy", "same_workspace_ok"))
    status = str(isolation_status.get("status", "not_applicable"))
    if status == "observed":
        return "Use the observed isolated workspace when opening or attaching the coding agent."
    if strategy == "worktree_required":
        return "Prepare an isolated worktree before starting the coding session."
    if strategy == "worktree_recommended":
        return "Prefer an isolated worktree before starting the coding session; reuse current workspace only by operator choice."
    return "The current workspace is acceptable unless the wrapper later observes parallel or risky edits."


def _isolation_step_state(value: object) -> str:
    if not isinstance(value, dict):
        return "pending"
    if value.get("status") in {"observed", "not_required"}:
        return "complete"
    if value.get("status") == "prepared_not_observed":
        return "pending"
    return "pending"


def _open_summary(session: dict[str, Any], *, observed: bool) -> str:
    if observed:
        return "Hermes or the wrapper observed an executor session start. This records dispatch/open only, not executor result."
    return "Hermes or the wrapper prepared an executor session start action. No executor dispatch/open is observed yet."


def _display_status_lines(
    *,
    executor: str,
    agent_state: str,
    attached: bool,
    handoff_state: str,
    dispatch_observed: bool,
    result_status: str,
    verification_status: str,
    status_blocker: str,
    isolation_status: dict[str, object],
    codex_session: dict[str, object],
    codex_progress: dict[str, object],
) -> list[str]:
    coding_agent_line = (
        "Coding agent is not selected yet."
        if executor == "choose" and handoff_state != "prepared"
        else f"Coding agent is {agent_state} in {executor_label(executor)}."
    )
    lines = [
        coding_agent_line,
        _isolation_display_line(isolation_status),
        "Executor session is attached." if attached else "Executor session is not attached yet.",
        "Handoff is ready." if handoff_state == "prepared" else "Handoff is not ready yet.",
        "Dispatch/open has been observed." if dispatch_observed else "Dispatch/open has not been observed yet.",
        _result_display_line(result_status),
        _verification_display_line(verification_status),
    ]
    if codex_session:
        lines.append(_codex_session_display_line(codex_session))
    if codex_progress:
        summary = str(codex_progress.get("chat_summary", "")).strip()
        if summary:
            lines.append(f"Codex observable activity summary: {summary}")
    if status_blocker:
        lines.append(f"Action is blocked until OMH can read valid evidence: {status_blocker}")
    return lines


def _isolation_display_line(isolation_status: dict[str, object]) -> str:
    strategy = str(isolation_status.get("strategy", "same_workspace_ok"))
    status = str(isolation_status.get("status", "not_applicable"))
    if status == "observed":
        return "Workspace isolation is observed."
    if status == "not_required":
        return "Workspace isolation is not required for this prepared handoff."
    if strategy == "worktree_required":
        return "Workspace isolation is required before starting the coding session."
    if strategy == "worktree_recommended":
        return "Workspace isolation is recommended before starting the coding session."
    return "Workspace isolation has no active requirement."


def _surface_executor_label(executor: str, *, handoff_state: str) -> str:
    if executor == "choose" and handoff_state != "prepared":
        return "Coding agent not selected"
    return executor_label(executor)


def _result_display_line(result_status: str) -> str:
    if result_status == "completed":
        return "Executor result is recorded as completed."
    if result_status == "blocked":
        return "Executor result is blocked."
    if result_status == "failed":
        return "Executor result is failed."
    return "Executor result has not been observed yet."


def _verification_display_line(verification_status: str) -> str:
    if verification_status == "observed":
        return "Hermes verification evidence is observed."
    if verification_status == "requested":
        return "Hermes verification has been requested."
    return "Hermes verification has not been requested yet."


def _codex_session_display_line(codex_session: dict[str, object]) -> str:
    session_ref = str(codex_session.get("session_ref", "")).strip()
    thread_ref = str(codex_session.get("thread_ref", "")).strip()
    event_count = int(codex_session.get("event_count", 0) or 0)
    refs = []
    if session_ref:
        refs.append(f"session {session_ref}")
    if thread_ref and thread_ref != session_ref:
        refs.append(f"thread {thread_ref}")
    ref_text = ", ".join(refs) if refs else "reference not recorded"
    return f"Observed Codex metadata: {ref_text}; event summaries={event_count}."


def _codex_status_lines(codex_session: dict[str, object], codex_progress: dict[str, object]) -> list[str]:
    if not codex_session and not codex_progress:
        return []
    lines = []
    if codex_session:
        session_ref = str(codex_session.get("session_ref", "")).strip()
        thread_ref = str(codex_session.get("thread_ref", "")).strip()
        lines.append(f"codex-session: {'observed' if codex_session.get('observed') else 'not_observed'}({session_ref or thread_ref})")
    if codex_progress:
        lines.append(f"codex-progress: {codex_progress.get('status', 'unknown')}; events={codex_progress.get('event_count', 0)}")
    return lines


def _claim_boundary() -> str:
    return (
        "Executor session records are metadata-only wrapper/operator observations. "
        "They never prove unrecorded code execution, verification, review, CI, merge readiness, or merge."
    )


def _compact_list(values: Any) -> list[str]:
    return compact_context_refs(values)[0]


def _action(action_id: str, label: str, style: str, *, enabled: bool = True, payload: dict[str, object] | None = None) -> dict[str, object]:
    if action_id not in EXECUTOR_SESSION_ACTION_IDS:
        raise ValueError(f"unsupported executor session action: {action_id}")
    return {"id": action_id, "label": label, "style": style, "enabled": enabled, "payload": payload or {}}


def _executor_status_summary(executor_status: dict[str, object]) -> dict[str, object]:
    summary = {
        "schema_version": executor_status.get("schema_version", EXECUTOR_SESSION_STATUS_SCHEMA_VERSION),
        "coding_agent": executor_status.get("coding_agent", ""),
        "executor_session": executor_status.get("executor_session", ""),
        "handoff": executor_status.get("handoff", ""),
        "workspace_isolation": executor_status.get("workspace_isolation", {}),
        "dispatch": executor_status.get("dispatch", ""),
        "result": executor_status.get("result", ""),
        "verification": executor_status.get("verification", ""),
    }
    codex_session = executor_status.get("codex_session")
    if isinstance(codex_session, dict) and codex_session:
        summary["codex_session"] = codex_session
    codex_progress = executor_status.get("codex_progress")
    if isinstance(codex_progress, dict) and codex_progress:
        summary["codex_progress"] = codex_progress
    for key in ("progress_reporting", "progress_events", "latest_progress_event", "omitted_progress_event_count"):
        value = executor_status.get(key)
        if value:
            summary[key] = value
    return summary


def _progress_events_from_codex_summary(codex_progress: dict[str, object]) -> tuple[list[dict[str, object]], int]:
    events = codex_progress.get("progress_events")
    if isinstance(events, list):
        return compact_progress_events(events)
    latest = codex_progress.get("latest_progress_event")
    if isinstance(latest, dict) and latest:
        return compact_progress_events([latest])
    return [], 0


def _progress_reporting_from_codex_summary(codex_progress: dict[str, object]) -> dict[str, object]:
    progress_reporting = codex_progress.get("progress_reporting")
    if isinstance(progress_reporting, dict) and progress_reporting:
        return progress_reporting
    return {
        "schema_version": "omh_progress_reporting/v1",
        "mode": "event_triggered",
        "timed_polling_required": False,
        "human_update_policy": "one_or_two_sentence_summary_only",
    }


def _next_executor_action(executor_status: dict[str, object]) -> str:
    if str(executor_status.get("handoff", "")) != "prepared":
        return "show_status"
    isolation_status = executor_status.get("workspace_isolation")
    if isinstance(isolation_status, dict) and isolation_status.get("next_action") == "prepare_worktree":
        return "prepare_worktree"
    dispatch = str(executor_status.get("dispatch", "not_observed"))
    result = str(executor_status.get("result", "not_observed"))
    verification = str(executor_status.get("verification", "not_requested"))
    if dispatch != "observed":
        return "open_executor_session"
    if result == "not_observed":
        return "refresh_executor_status"
    if result == "completed" and verification == "not_requested":
        return "ask_hermes_verify"
    return "show_status"


def _executor_action_label(executor_status: dict[str, object], action_id: str) -> str:
    for action in executor_status.get("actions", []):
        if isinstance(action, dict) and action.get("id") == action_id:
            return str(action.get("label") or action_id)
    if action_id == "show_status":
        return "Show status"
    return action_id.replace("_", " ").title()


def _executor_status_card_severity(result: str, verification: str) -> str:
    if result == "cancelled":
        return "cancelled"
    if result in {"blocked", "failed"}:
        return "blocked"
    if result == "completed" and verification == "observed":
        return "success"
    if result == "completed":
        return "attention"
    return "neutral"


def _card_step(step_id: str, label: str, state: str, detail: str) -> dict[str, object]:
    return {"id": step_id, "label": label, "state": state, "detail": detail}


def _result_step_state(result: str) -> str:
    # `cancelled` is its own card state, not a shade of `blocked`: the card is
    # exactly where #808 AC2 requires the four to stay apart.
    if result == "cancelled":
        return "cancelled"
    if result in {"blocked", "failed"}:
        return "blocked"
    if result == "completed":
        return "complete"
    return "pending"


def _verification_step_state(verification: str) -> str:
    if verification == "observed":
        return "complete"
    if verification == "requested":
        return "ready"
    return "pending"


def _progress_error_summary(message: str) -> str:
    lowered = message.casefold()
    if "unsupported executor profile" in lowered:
        return "unsupported executor profile for progress"
    if "invalid progress binding" in lowered:
        return "invalid progress binding"
    if "invalid progress event" in lowered:
        return "invalid progress event"
    if "invalid progress report" in lowered:
        return "invalid progress report"
    if "hermes orchestration" in lowered:
        return "hermes orchestration is not an active executor"
    if "hermes_local requires" in lowered:
        return "hermes_local requires observed local execution evidence"
    if "raw" in lowered or "hidden" in lowered or "reasoning" in lowered:
        return "progress metadata failed privacy validation"
    return "progress artifact validation failed"


def _append_executor_event(
    paths: OmhPaths,
    session_id: str,
    event: str,
    record: dict[str, Any],
    *,
    level: str = "info",
    message: str = "",
    extra_data: dict[str, Any] | None = None,
) -> None:
    session_dir = _session_dir(paths, session_id)
    events_path = session_dir / EVENTS_FILE
    ensure_dir(session_dir, private=True)
    ensure_file(events_path, private=True)
    data = {
        "selected_executor_profile": record.get("selected_executor_profile", ""),
        "dispatch_observed": record.get("dispatch_observed", False),
        "result": record.get("result", "not_observed"),
    }
    if extra_data:
        data.update(extra_data)
    item = build_event_record(
        {
            "event": event,
            "level": level,
            "message": message or f"executor session {record.get('status', 'unknown')}",
            "data": data,
        }
    )
    with events_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(item, sort_keys=True) + "\n")


def _executor_session_path(paths: OmhPaths, session_id: str) -> Path:
    return _session_dir(paths, session_id) / EXECUTOR_SESSION_FILE


def _session_dir(paths: OmhPaths, session_id: str) -> Path:
    return paths.runtime_wrapper_sessions_dir / session_id
