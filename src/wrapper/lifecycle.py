from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Mapping

from ..plugin_bundle.omh.run_records import (
    CI_FILE,
    CODING_DELEGATION_FILE,
    DELEGATION_FILE,
    EVENTS_FILE,
    MERGE_FILE,
    REVIEW_FILE,
    RUN_FILE,
    WRAPPER_FILE,
)
from ..coding.handoff_contract import (
    HandoffContractError,
    build_handoff_contract_receipt,
    contract_verification_observed,
)
from ..context_safety import build_coding_progress_reporting_policy
from ..coding_delegation import build_coding_delegation_payload, coding_delegation_record_payload
from ..executor_progress import (
    ExecutorProgressError,
    build_progress_binding,
    build_safe_progress_signal,
    observe_executor_progress,
    read_progress_binding,
    refresh_binding_freshness,
)
from ..paths import OmhPaths
from ..memory import memory_recall_pack_for_handoff, memory_surface_for_source, record_attached_recall_usage
from ..runtime.artifacts import (
    append_event,
    create_prepared_coding_delegation_run,
    locked_run,
    stored_handoff_contract,
    summarize_delegated_coding_status,
    validate_runtime,
    write_coding_delegation,
    write_delegation,
    write_handoff_contract_receipt,
    write_wrapper_contract,
)
from ..runtime.records import OBSERVED_RESULTS


LIFECYCLE_SCHEMA_VERSION = "coding_lifecycle/v1"


class CodingLifecycleError(ValueError):
    pass


@contextmanager
def _locked_run(paths: OmhPaths, run_id: str, *, proof: tuple[str, str, object]) -> Iterator[Path]:
    try:
        with locked_run(paths, run_id, proof=proof) as run_dir:
            yield run_dir
    except TimeoutError as exc:
        raise CodingLifecycleError(str(exc)) from exc


def start_codex_delegation_lifecycle(
    paths: OmhPaths,
    message: str,
    *,
    source: str = "generic",
    source_metadata: dict[str, str] | None = None,
    limit: int = 3,
    include_message: bool = False,
    context_pack: dict[str, object] | None = None,
    memory_recall_pack: dict[str, object] | None = None,
    preferred_workflow: str | None = None,
    preferred_workflow_score: int | None = None,
    force_coding_handoff: bool = False,
    handoff_contract: dict[str, object] | None = None,
    hermes_session_id: str = "",
) -> dict[str, object]:
    if memory_recall_pack is None:
        memory_recall_pack = memory_recall_pack_for_handoff(
            paths,
            message,
            executor_target="codex",
            surface_class=memory_surface_for_source(source),
            hermes_session_id=hermes_session_id,
        )
    payload = build_coding_delegation_payload(
        message,
        source=source,
        limit=limit,
        include_message=include_message,
        source_metadata=source_metadata,
        executor_target="codex",
        context_pack=context_pack,
        memory_recall_pack=memory_recall_pack,
        preferred_workflow=preferred_workflow,
        preferred_workflow_score=preferred_workflow_score,
        force_coding_handoff=force_coding_handoff,
        capability_snapshot_directory=paths.omh_home / "coding" / "executor-capability-snapshots",
        handoff_contract=handoff_contract,
    )
    delegation = payload.get("delegation")
    if not isinstance(delegation, dict):
        raise CodingLifecycleError("coding lifecycle payload is missing delegation")
    record_attached_recall_usage(paths, payload)
    run = create_prepared_coding_delegation_run(
        paths,
        {
            "skill": str(delegation["recommended_workflow"]),
            "harness": str(delegation["recommended_harness"]),
            "trigger": f"coding-lifecycle:{source}:{delegation['action']}",
            "privacy": "metadata_only",
            "inputs_summary": f"{source} Codex lifecycle request; message_length={len(message)}",
            "outputs_summary": f"prepared {delegation['action']} for {delegation['recommended_workflow']}",
            "verification_summary": "prepared_not_observed; Codex work is not observed by omh",
        },
    )
    run_dir = paths.runtime_runs_dir / str(run["run_id"])
    record = write_coding_delegation(
        run_dir,
        coding_delegation_record_payload(payload, message, source_metadata=source_metadata),
    )
    status = report_codex_delegation_lifecycle(paths, str(run["run_id"]))
    result: dict[str, object] = {
        "schema_version": LIFECYCLE_SCHEMA_VERSION,
        "run": run,
        "coding_delegation": record,
        "status": status,
    }
    if include_message:
        result["message"] = message
        if "executor_handoff_prompt" in payload:
            result["executor_handoff_prompt"] = payload["executor_handoff_prompt"]
    return result


def record_codex_dispatch(paths: OmhPaths, run_id: str) -> dict[str, object]:
    with _locked_run(paths, run_id, proof=(WRAPPER_FILE, "completion_status", "started")) as run_dir:
        status = summarize_delegated_coding_status(paths, run_id)
        next_action = str(status.get("next_action", ""))
        if next_action not in {"dispatch_to_executor", "wait_for_executor_evidence"}:
            raise CodingLifecycleError(f"cannot dispatch Codex handoff while next_action is {next_action}")
        wrapper = write_wrapper_contract(
            run_dir,
            {
                "prompt_dispatched": True,
                "hermes_response_observed": True,
                "verification_observed": False,
                "completion_status": "started",
            },
        )
    _record_run_progress(
        paths,
        run_id,
        event_type="executor_dispatched",
        summary="Codex dispatch was observed; no executor result is recorded yet.",
    )
    return {
        "schema_version": LIFECYCLE_SCHEMA_VERSION,
        "wrapper": wrapper,
        "status": report_codex_delegation_lifecycle(paths, run_id),
    }


def record_codex_result(
    paths: OmhPaths,
    run_id: str,
    *,
    result: str,
    participants: list[str] | tuple[str, ...] | None = None,
    evidence_refs: list[str] | tuple[str, ...] | None = None,
) -> dict[str, object]:
    with _locked_run(paths, run_id, proof=(DELEGATION_FILE, "observed", True)) as run_dir:
        status = summarize_delegated_coding_status(paths, run_id)
        if str(status.get("next_action")) != "wait_for_executor_evidence":
            raise CodingLifecycleError(f"cannot record Codex result while next_action is {status.get('next_action')}")
        if result not in OBSERVED_RESULTS:
            raise CodingLifecycleError("executor result must be completed, blocked, failed, or cancelled")
        delegation = write_delegation(
            run_dir,
            {
                "requested": True,
                "observed": True,
                "participants": list(participants or ["codex"]),
                "result": result,
                "evidence_refs": list(evidence_refs or []),
            },
        )
    _record_run_progress(
        paths,
        run_id,
        event_type=_progress_event_for_result(result),
        summary=f"Codex result was recorded as {result}.",
        evidence_refs=list(evidence_refs or []),
    )
    return {
        "schema_version": LIFECYCLE_SCHEMA_VERSION,
        "delegation": delegation,
        "status": report_codex_delegation_lifecycle(paths, run_id),
    }


def record_codex_verification(
    paths: OmhPaths,
    run_id: str,
    *,
    completion_status: str = "completed",
    gaps: list[str] | tuple[str, ...] | None = None,
    postcondition_exit_statuses: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """Record verification for a run; a declared contract decides it by exit status.

    Without a `handoff_contract/v1` on the run's handoff this is the existing
    completion-status record. With one, the recorded exit status of every
    declared postcondition is the only thing that can make verification
    observed: `completion_status="completed"` with no exit statuses writes a
    receipt that says `prepared_not_observed`, and verification stays pending.
    """
    passes = completion_status == "completed" and not gaps and not any((postcondition_exit_statuses or {}).values())
    with _locked_run(paths, run_id, proof=(WRAPPER_FILE, "verification_observed", passes or "failed")) as run_dir:
        status = summarize_delegated_coding_status(paths, run_id)
        execution = status.get("execution", {})
        if not isinstance(execution, dict) or not execution.get("observed"):
            raise CodingLifecycleError("cannot record verification before executor evidence is observed")
        if execution.get("status") in {"blocked", "cancelled", "failed"}:
            raise CodingLifecycleError(
                "cannot record successful verification for a blocked, cancelled, or failed executor result"
            )
        unobserved_gaps = list(gaps or [])
        verification_observed = completion_status == "completed" and not unobserved_gaps
        contract = stored_handoff_contract(run_dir)
        receipt: dict[str, object] | None = None
        if contract is None:
            if postcondition_exit_statuses:
                raise CodingLifecycleError(
                    "this run's handoff declares no handoff_contract/v1; exit statuses have no postcondition to record against"
                )
        else:
            try:
                receipt = build_handoff_contract_receipt(contract, dict(postcondition_exit_statuses or {}))
            except HandoffContractError as exc:
                raise CodingLifecycleError(str(exc)) from exc
            verification_observed = verification_observed and contract_verification_observed(contract, receipt)
        wrapper = write_wrapper_contract(
            run_dir,
            {
                "prompt_dispatched": True,
                "hermes_response_observed": True,
                "verification_observed": verification_observed,
                "completion_status": completion_status,
                "unobserved_gaps": unobserved_gaps,
            },
        )
        # Last: a check that failed ended the old receipt above, so one that breaks off here leaves no earlier pass.
        if receipt is not None:
            write_handoff_contract_receipt(run_dir, receipt)
    result: dict[str, object] = {
        "schema_version": LIFECYCLE_SCHEMA_VERSION,
        "wrapper": wrapper,
        "status": report_codex_delegation_lifecycle(paths, run_id),
    }
    if receipt is not None:
        result["handoff_contract_receipt"] = receipt
    return result


def report_codex_delegation_lifecycle(paths: OmhPaths, run_id: str) -> dict[str, object]:
    status = summarize_delegated_coding_status(paths, run_id)
    next_action = str(status.get("next_action", "unknown"))
    lifecycle_status = _lifecycle_status(next_action)
    completion_report_actions = {"report_completion_with_evidence"}
    terminal_report_actions = {"report_completion_with_evidence", "report_merge_ready", "report_merged"}
    report = dict(status)
    report.update(
        {
            "lifecycle_schema_version": LIFECYCLE_SCHEMA_VERSION,
            "lifecycle_status": lifecycle_status,
            "can_report_completion": next_action in completion_report_actions,
            "can_report_terminal_status": next_action in terminal_report_actions,
            "blocking_reason": "" if next_action in terminal_report_actions else _blocking_reason(next_action),
            "artifact_paths": _artifact_paths(paths, run_id),
            "runtime_validation": validate_runtime(paths, run_id),
            "executor_progress": _run_progress_status(paths, run_id),
            "progress_reporting_policy": build_coding_progress_reporting_policy(
                next_action=next_action,
                lifecycle_status=lifecycle_status,
            ),
        }
    )
    return report


def _record_run_progress(
    paths: OmhPaths,
    run_id: str,
    *,
    event_type: str,
    summary: str,
    evidence_refs: list[str] | tuple[str, ...] | None = None,
) -> None:
    try:
        binding = read_progress_binding(paths, "run", run_id)
        if binding is None:
            binding = build_progress_binding(
                target_type="run",
                target_id=run_id,
                executor_profile="codex",
                source="coding_lifecycle",
                evidence_refs=list(evidence_refs or []),
            )
        signal = build_safe_progress_signal(
            executor_profile="codex",
            explicit_event_type=event_type,
            explicit_summary=summary,
            evidence_refs=list(evidence_refs or []),
        )
        observe_executor_progress(paths, binding, signal)
    except (ExecutorProgressError, OSError, ValueError) as exc:
        _append_run_progress_warning(paths, run_id, exc)


def _run_progress_status(paths: OmhPaths, run_id: str) -> dict[str, object]:
    try:
        binding = read_progress_binding(paths, "run", run_id)
    except (ExecutorProgressError, OSError, ValueError) as exc:
        return _progress_error_status(exc)
    if not binding:
        return {}
    refreshed = refresh_binding_freshness(binding)
    return {
        "binding_id": refreshed.get("binding_id", ""),
        "instance_id": refreshed.get("instance_id", ""),
        "executor_profile": refreshed.get("executor_profile", ""),
        "state": refreshed.get("state", ""),
        "correlation_root": refreshed.get("correlation_root", ""),
        "last_observed_at": refreshed.get("last_observed_at", ""),
        "last_reported_at": refreshed.get("last_reported_at", ""),
        "claim_boundary": refreshed.get("claim_boundary", ""),
    }


def _append_run_progress_warning(paths: OmhPaths, run_id: str, exc: Exception) -> None:
    try:
        append_event(
            paths.runtime_runs_dir / run_id,
            {
                "event": "executor_progress_error",
                "level": "warning",
                "message": "Executor progress metadata could not be recorded; lifecycle evidence was preserved.",
                "data": {
                    "diagnostic_only": True,
                    "progress_error": _progress_error_summary(exc),
                    "claim_boundary": "Progress diagnostics are not result, verification, review, CI, merge-readiness, or merge evidence.",
                },
            },
        )
    except (OSError, ValueError):
        pass


def _progress_error_status(exc: Exception) -> dict[str, object]:
    return {
        "state": "diagnostic_error",
        "diagnostic_only": True,
        "progress_error": _progress_error_summary(exc),
        "claim_boundary": "Progress diagnostics are not result, verification, review, CI, merge-readiness, or merge evidence.",
    }


def _progress_error_summary(exc: Exception) -> str:
    text = str(exc)
    if "unsupported executor profile" in text:
        return "unsupported executor profile for progress"
    if "invalid progress binding" in text:
        return "invalid progress binding"
    if "invalid progress event" in text:
        return "invalid progress event"
    if "invalid progress report" in text:
        return "invalid progress report"
    if isinstance(exc, OSError):
        return "progress artifact I/O error"
    return "executor progress recording failed"


def _progress_event_for_result(result: str) -> str:
    return {
        "completed": "executor_completed",
        "blocked": "executor_blocked",
        "failed": "executor_failed",
        "cancelled": "executor_cancelled",
    }.get(result, "progress_observed")


def _lifecycle_status(next_action: str) -> str:
    return {
        "prepare_coding_delegation": "not_prepared",
        "route_coding_request": "needs_routing",
        "clarify_coding_request": "needs_clarification",
        "dispatch_to_executor": "prepared",
        "wait_for_executor_evidence": "dispatched",
        "surface_executor_blocker": "blocked",
        "surface_executor_cancellation": "cancelled",
        "surface_review_blocker": "blocked",
        "surface_ci_blocker": "blocked",
        "surface_merge_blocker": "blocked",
        "record_review_evidence": "awaiting_review",
        "record_ci_evidence": "awaiting_ci",
        "record_merge_readiness": "awaiting_merge_readiness",
        "record_verification_evidence": "awaiting_verification",
        "report_completion_with_evidence": "reportable",
        "report_merge_ready": "merge_ready",
        "report_merged": "merged",
    }.get(next_action, "unknown")


def _blocking_reason(next_action: str) -> str:
    return {
        "prepare_coding_delegation": "coding delegation is not prepared",
        "route_coding_request": "request must be routed before coding delegation",
        "clarify_coding_request": "request needs clarification before executor/runtime dispatch",
        "dispatch_to_executor": "executor/runtime dispatch is not observed",
        "wait_for_executor_evidence": "executor evidence is not observed",
        "surface_executor_blocker": "executor reported blocked or failed",
        "surface_executor_cancellation": "executor run was cancelled and must be re-dispatched or resumed before any outcome is claimed",
        "surface_review_blocker": "review failed or blocked completion",
        "surface_ci_blocker": "CI failed or blocked completion",
        "surface_merge_blocker": "merge is blocked",
        "record_review_evidence": "review evidence is required before completion can be reported",
        "record_ci_evidence": "CI evidence is required before merge readiness can be reported",
        "record_merge_readiness": "merge readiness evidence is required before merge-ready status can be reported",
        "record_verification_evidence": "verification evidence is required before completion can be reported",
    }.get(next_action, "lifecycle status is not reportable")


def _artifact_paths(paths: OmhPaths, run_id: str) -> dict[str, str]:
    run_dir = paths.runtime_runs_dir / run_id
    return {
        "run": str(run_dir / RUN_FILE),
        "events": str(run_dir / EVENTS_FILE),
        "coding_delegation": str(run_dir / CODING_DELEGATION_FILE),
        "delegation": str(run_dir / DELEGATION_FILE),
        "wrapper": str(run_dir / WRAPPER_FILE),
        "review": str(run_dir / REVIEW_FILE),
        "ci": str(run_dir / CI_FILE),
        "merge": str(run_dir / MERGE_FILE),
    }
