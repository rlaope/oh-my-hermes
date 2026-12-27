from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
import hashlib
import json
import re
import secrets
from typing import Any
import unicodedata

from ..coding.fanout_failure_diagnostics import FailureDiagnostic, read_failure_diagnostic
from ..coding.fanout_executor_sessions import bound_session_fields
from ..coding.fanout_capacity import read_capacity_fields
from ..coding.fanout_repair import (
    REPAIR_ATTEMPT_OBSERVED_EVENT,
    REPAIR_ATTEMPT_STARTED_EVENT,
    REPAIR_BLOCKED_REASONS,
    bounded_repair_attempt,
    bounded_repair_checks,
)

from ..system.local_store import append_jsonl_locked, read_jsonl_objects, read_runtime_record, utc_now
from ..plugin_bundle.omh.run_records import (
    CI_FILE,
    CODING_DELEGATION_FILE,
    DELEGATION_FILE,
    LIFECYCLE_PROJECTION_SCHEMA_VERSION,
    OBSERVATION_EVENT_SCHEMA_VERSION,
    REVIEW_FILE,
)
from ..system.paths import OmhPaths


OBSERVATION_PRIVACY = "metadata_only"
# `cancelled` is a member because the projection below already produces it:
# `project_run_lifecycle` sets `observation_status` to "cancelled" from the
# `cancelled` event, and `_terminal_status` already ranks it beside blocked and
# failed. Without it here the status could be *projected* but never *recorded*,
# so the one state that says "someone stopped this deliberately" could only
# arrive as a side effect of an event whose own status said something else.
OBSERVATION_STATUSES = ("observed", "blocked", "cancelled", "failed", "not_observed")
CANONICAL_OBSERVATION_EVENTS = (
    "prepared_handoff_created",
    "plan_artifact_created",
    "plan_accepted",
    "plan_revised",
    "plan_cancelled",
    "runtime_start_observed",
    "worktree_creation_observed",
    "executor_dispatch_observed",
    "executor_result_observed",
    # A shape-validation receipt for an executor-reported unit sidecar. It is
    # not verification and therefore does not participate in PROJECTION_ORDER.
    "unit_result_validated",
    "executor_session_observed",
    "capacity_admission_observed",
    "unit_result_missing",
    "unit_result_invalid",
    # Per-unit dispatcher evidence. This is deliberately distinct from the
    # run-level verification_result_observed event and its projection field.
    "unit_verification_observed",
    # A receipt, not a lifecycle rung: the dispatcher ran a reproduction unit's
    # declared command and saw it exit nonzero (`observed`) or zero
    # (`not_observed`: the failure was not observed).
    # It releases the fanout reproduction hold and advances nothing here.
    "reproduction_failure_observed",
    # Receipts, not lifecycle rungs: the fanout repair loop's per-attempt
    # records (`coding/fanout_repair.py`). `started` counts a repair spawn;
    # `observed` carries the verdict of the unit's checks after an attempt
    # (`observed` passed, `failed` still failing, `blocked` budget spent).
    # The attempt count a later dispatch continues from is read off these.
    "repair_attempt_started",
    "repair_attempt_observed",
    "verification_result_observed",
    "review_result_observed",
    "ci_result_observed",
    "merge_gate_observed",
    "merge_observed",
    # A receipt, not a lifecycle rung: it records what a partially failed
    # worktree creation removed or deliberately left behind, so a stopped
    # dispatch says what state the repository is in. It is intentionally
    # absent from `PROJECTION_ORDER` -- cleanup advances nothing.
    "worktree_cleanup",
    "blocked",
    "failed",
    "cancelled",
)
OBSERVATION_EVENT_ALIASES = {
    "coding_handoff_prepared": "prepared_handoff_created",
    "handoff_prepared": "prepared_handoff_created",
    "runtime_start": "runtime_start_observed",
    "worktree_creation": "worktree_creation_observed",
    "worker_dispatch": "executor_dispatch_observed",
    "executor_dispatch": "executor_dispatch_observed",
    "worker_result": "executor_result_observed",
    "executor_result": "executor_result_observed",
    "verification": "verification_result_observed",
    "review": "review_result_observed",
    "ci": "ci_result_observed",
    "merge_readiness": "merge_gate_observed",
    "merge_gate": "merge_gate_observed",
    "merge": "merge_observed",
}
# The steps of a run in order: each one's flag in the projection, and its rung of `PROJECTION_ORDER`.
_STEPS = {
    "prepared_handoff_created": ("prepared_handoff", "prepared_not_observed"),
    "runtime_start_observed": ("runtime_start_observed", "runtime_start_observed"),
    "worktree_creation_observed": ("worktree_observed", "worktree_creation_observed"),
    "executor_dispatch_observed": ("prompt_dispatched", "dispatch_observed"),
    "executor_result_observed": ("execution_observed", "execution_observed"),
    # A unit receipt is projected for fanout consumers, but it is no rung of the run.
    "unit_verification_observed": ("unit_verification_observed", ""),
    "verification_result_observed": ("verification_observed", "verification_observed"),
    "review_result_observed": ("review_observed", "review_observed"),
    "ci_result_observed": ("ci_observed", "ci_observed"),
    "merge_gate_observed": ("merge_gate_observed", "merge_gate_observed"),
    "merge_observed": ("merge_observed", "merge_observed"),
}
PROJECTION_ORDER = tuple(rung for _flag, rung in _STEPS.values() if rung)
RUN_STOPS = ("blocked", "failed", "cancelled")
RUN_FILE_SOURCE = "run_file"  # a line that repeats what one of the run's own files says


def canonical_observation_event(event: str) -> str:
    value = str(event).strip()
    return OBSERVATION_EVENT_ALIASES.get(value, value)


def _diagnostic_identity(value: object) -> str | None:
    if (isinstance(value, str) and 0 < len(value) <= 2048
            and not any(unicodedata.category(ch).startswith("C") for ch in value)):
        return value
    return None


def project_bound_failure_diagnostic(
    record: Mapping[str, object], *, fanout_id: str, unit_id: str | None, run_ref: str,
) -> FailureDiagnostic | None:
    """Read optional diagnostic data against OUTER identity, never its own claims.

    Missing attempt identity on a unit is legacy/unavailable. Optional workspace
    observations, when present, must agree too. This performs no artifact I/O.
    """
    attempt = _diagnostic_identity(record.get("attempt_id"))
    if attempt is None and (unit_id is not None or "attempt_id" not in record or record["attempt_id"] is not None):
        return None
    for key, expected in (("fanout_id", fanout_id), ("unit_id", unit_id),
                          ("worker_ref", unit_id), ("run_ref", run_ref),
                          ("run_id", run_ref), ("target_id", run_ref)):
        if key in record and record[key] != expected:
            return None
    diagnostic = read_failure_diagnostic(
        record.get("failure_diagnostic"), fanout_id=fanout_id, unit_id=unit_id, attempt_id=attempt,
    )
    if diagnostic is None or diagnostic["run_ref"] != run_ref:
        return None
    owner = record.get("owner", record.get("runtime_profile"))
    if diagnostic["owner"] != owner:
        return None
    for key in ("worktree_ref", "base_sha", "observed_revision"):
        if key in record and record[key] != diagnostic[key]:
            return None
    if "worktree_path" in record and record["worktree_path"] != diagnostic["worktree_ref"]:
        return None
    if diagnostic["phase"] == "worker" and "exit_code" in record:
        if type(record["exit_code"]) is not int or record["exit_code"] != diagnostic["returncode"]:
            return None
    name = record.get("event", record.get("event_type"))
    if name is not None:
        if record.get("status") not in ("failed", "blocked") and name not in (
            "failed", "blocked", "unit_result_missing", "unit_result_invalid",
        ):
            return None
    elif (record.get("process_succeeded") or record.get("status") in ("completed", "already_completed")):
        if diagnostic["phase"] not in ("unit_result", "verification", "dispatcher"):
            return None
    return diagnostic


def observation_failure_diagnostic(record: Mapping[str, object]) -> FailureDiagnostic | None:
    """Validate a fanout observation using its canonical run/unit naming boundary."""
    run_ref = record.get("run_id", record.get("target_id"))
    if not isinstance(run_ref, str):
        return None
    match = re.fullmatch(r"(fanout-[0-9a-f]{12})(?:-(.+))?", run_ref)
    if match is None:
        return None
    return project_bound_failure_diagnostic(
        record, fanout_id=match[1], unit_id=match[2], run_ref=run_ref,
    )


def project_run_failure_diagnostic(
    events: Sequence[Mapping[str, object]], *, run_id: str,
) -> dict[str, object]:
    """Select in journal append order; late old attempts cannot retake ownership.

    Sidecar receipts without attempt metadata do not hide a worker failure.
    A legacy dispatch boundary clears it; no old spill reference is resolved.
    """
    current: str | None = None
    seen: set[str] = set()
    selected: FailureDiagnostic | None = None
    for event in events:
        if event.get("run_id") != run_id:
            continue
        attempt = _diagnostic_identity(event.get("attempt_id"))
        name = canonical_observation_event(str(event.get("event", "")))
        if attempt is not None and attempt != current:
            if attempt in seen:
                continue
            seen.add(attempt)
            current, selected = attempt, None
        elif attempt is None and name in ("executor_dispatch_observed", "runtime_start_observed", "worktree_creation_observed"):
            current, selected = None, None
        if attempt != current:
            continue
        diagnostic = observation_failure_diagnostic(event)
        if diagnostic is not None:
            # Intake follows worker exit; its secondary failure must not hide
            # the more informative process failure from the same attempt.
            if selected is None or diagnostic["phase"] != "unit_result":
                selected = diagnostic
    result: dict[str, object] = {}
    if current is not None:
        result["attempt_id"] = current
    if selected is not None:
        result["failure_diagnostic"] = selected
    return result


def project_run_executor_session(events: Sequence[Mapping[str, object]], *, run_id: str) -> dict[str, object]:
    """Current-attempt receipts in append order; stale replay never retakes ownership."""
    match = re.fullmatch(r'(fanout-[0-9a-f]{12})-(.+)', run_id)
    if match is None:
        return {}
    current: object = None
    seen: set[str] = set()
    result: dict[str, object] = {}
    for event in events:
        if event.get('run_id') != run_id:
            continue
        attempt = event.get('attempt_id')
        name = canonical_observation_event(str(event.get('event', '')))
        if isinstance(attempt, str) and attempt != current:
            if attempt in seen:
                continue
            seen.add(attempt)
            current, result = attempt, {}
        elif attempt is None and name in ('executor_dispatch_observed', 'worktree_creation_observed'):
            current, result = None, {}
        if attempt == current and name == 'executor_session_observed':
            fields = bound_session_fields(event, fanout_id=match[1], unit_id=match[2], run_ref=run_id)
            if fields:
                result = {'attempt_id': current, **fields}
    return result


def failure_diagnostic_text(diagnostic: FailureDiagnostic) -> str:
    """Render only closed diagnostic data, with explicit separate provenance."""
    streams = "; ".join(
        f"{stream['stream']}: {' '.join(stream['text'].splitlines())}"
        for stream in diagnostic["streams"] if stream["text"]
    )
    label = f"{diagnostic['phase']}/{diagnostic['reason']} (exit {diagnostic['returncode']}, {diagnostic['exit_code_source']})"
    return f"{label}; {streams}" if streams else label


def build_observation_event(event: dict[str, Any]) -> dict[str, Any]:
    canonical = canonical_observation_event(str(event.get("event", "")))
    observed_at = str(event.get("observed_at") or event.get("updated_at") or utc_now())
    evidence_refs = _evidence_refs(event)
    record: dict[str, Any] = {
        "schema_version": OBSERVATION_EVENT_SCHEMA_VERSION,
        "event_id": str(event.get("event_id") or _event_id(observed_at, event)),
        "target_type": str(event.get("target_type") or ("run" if event.get("run_id") else "runtime")),
        "target_id": str(event.get("target_id") or event.get("run_id") or event.get("session_id") or ""),
        "run_id": str(event.get("run_id") or ""),
        "workflow": str(event.get("workflow") or event.get("skill") or ""),
        "harness": str(event.get("harness") or ""),
        "phase": str(event.get("phase") or ""),
        "event": canonical,
        "status": str(event.get("status") or "observed"),
        "observed_at": observed_at,
        "source": str(event.get("source") or ""),
        "actor": str(event.get("actor") or ""),
        "runtime_profile": str(event.get("runtime_profile") or ""),
        "evidence_refs": evidence_refs,
        "summary": _bounded_summary(event.get("summary", "")),
        "privacy": OBSERVATION_PRIVACY,
    }
    for key in ("plan_artifact", "plan_status", "worktree_ref", "worker_ref"):
        if event.get(key):
            record[key] = str(event[key])
    for key in ("fanout_id", "attempt_id", "invocation_id", "base_sha", "observed_revision"):
        value = _diagnostic_identity(event.get(key))
        if value is not None:
            record[key] = value
    diagnostic = observation_failure_diagnostic(event)
    if diagnostic is not None:
        record["attempt_id"] = diagnostic["attempt_id"]
        record["failure_diagnostic"] = diagnostic
    if canonical == 'executor_session_observed':
        match = re.fullmatch(r'(fanout-[0-9a-f]{12})-(.+)', record['run_id'])
        if match is not None:
            record.update(bound_session_fields(event, fanout_id=match[1], unit_id=match[2], run_ref=record['run_id']))
    if canonical == 'capacity_admission_observed':
        record.update(read_capacity_fields(event))
    if canonical in (REPAIR_ATTEMPT_STARTED_EVENT, REPAIR_ATTEMPT_OBSERVED_EVENT):
        attempt = bounded_repair_attempt(event.get("repair_attempt"))
        checks = bounded_repair_checks(event.get("repair_checks"))
        if attempt is None or checks is None:
            raise ValueError(f"observation_event {canonical} requires a bounded repair_attempt and repair_checks")
        record["repair_attempt"] = attempt
        record["repair_checks"] = checks
        stop_reason = event.get("repair_stop_reason")
        if stop_reason is not None:
            if stop_reason not in REPAIR_BLOCKED_REASONS or canonical != REPAIR_ATTEMPT_OBSERVED_EVENT:
                raise ValueError(f"observation_event {canonical} carries an unsupported repair_stop_reason")
            record["repair_stop_reason"] = stop_reason
    errors = validate_observation_event(record)
    if errors:
        raise ValueError(errors[0])
    return record


def append_observation_event(paths: OmhPaths, event: dict[str, Any]) -> dict[str, Any]:
    record = build_observation_event(event)
    prior = run_timeline(_prior_events_for_record(paths, record), _run_file_results(paths, record["run_id"]))
    sequence_errors = _validate_observation_event_prerequisites(paths, record, prior)
    if sequence_errors:
        raise ValueError(sequence_errors[0])
    append_jsonl_locked(paths.runtime_journal_events_path, record)
    return record


def read_observation_events_result(paths: OmhPaths) -> tuple[list[dict[str, Any]], list[str]]:
    events, errors = read_jsonl_objects(paths.runtime_journal_events_path)
    for event in events:
        capacity = read_capacity_fields(event)
        event.pop('capacity', None)
        event.pop('capacity_lineage', None)
        event.update(capacity)
        diagnostic = observation_failure_diagnostic(event)
        if "failure_diagnostic" in event:
            del event["failure_diagnostic"]
        if diagnostic is not None:
            event["failure_diagnostic"] = diagnostic
        fields: dict[str, object] = {}
        match = re.fullmatch(r'(fanout-[0-9a-f]{12})-(.+)', str(event.get('run_id', '')))
        if match is not None and event.get('event') == 'executor_session_observed':
            fields = bound_session_fields(event, fanout_id=match[1], unit_id=match[2], run_ref=str(event['run_id']))
        event.pop('executor_session', None)
        event.pop('session_recovery_snapshot', None)
        event.update(fields)
    return events, errors


def read_observation_events(
    paths: OmhPaths,
    *,
    run_id: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    events, _ = read_observation_events_result(paths)
    if run_id is not None:
        events = [event for event in events if str(event.get("run_id", "")) == run_id]
    if target_type is not None:
        events = [event for event in events if str(event.get("target_type", "")) == target_type]
    if target_id is not None:
        events = [event for event in events if str(event.get("target_id", "")) == target_id]
    return _apply_limit(events, limit)


def validate_observation_event(event: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if event.get("schema_version") != OBSERVATION_EVENT_SCHEMA_VERSION:
        errors.append(f"observation_event schema_version must be {OBSERVATION_EVENT_SCHEMA_VERSION}")
    for key in ("event_id", "target_type", "target_id", "run_id", "event", "status", "observed_at", "privacy"):
        if not isinstance(event.get(key), str):
            errors.append(f"observation_event {key} must be a string")
    if event.get("event") not in CANONICAL_OBSERVATION_EVENTS:
        errors.append(f"observation_event event is unsupported: {event.get('event')!r}")
    if event.get("status") not in OBSERVATION_STATUSES:
        errors.append(f"observation_event status is unsupported: {event.get('status')!r}")
    if event.get("privacy") != OBSERVATION_PRIVACY:
        errors.append("observation_event privacy must be metadata_only")
    if not isinstance(event.get("evidence_refs"), list):
        errors.append("observation_event evidence_refs must be a list")
    else:
        for index, value in enumerate(event.get("evidence_refs", [])):
            if not isinstance(value, str):
                errors.append(f"observation_event evidence_refs[{index}] must be a string")
    if not isinstance(event.get("summary"), str):
        errors.append("observation_event summary must be a string")
    if event.get("target_type") == "run" and not event.get("run_id"):
        errors.append("observation_event target_type=run requires run_id")
    return errors


def validate_observation_journal(paths: OmhPaths, *, run_id: str | None = None) -> dict[str, Any]:
    events, errors = read_observation_events_result(paths)
    filtered: list[tuple[int, dict[str, Any]]] = []
    for index, event in enumerate(events, start=1):
        if run_id and str(event.get("run_id", "")) != run_id:
            continue
        filtered.append((index, event))
        errors.extend(
            f"{paths.runtime_journal_events_path}:{index}: {error}"
            for error in validate_observation_event(event)
        )
    errors.extend(_validate_observation_event_sequence(paths, filtered))
    return {
        "schema_version": "omh_observation_journal_validation/v1",
        "path": str(paths.runtime_journal_events_path),
        "ok": not errors,
        "event_count": len(filtered),
        "errors": errors,
    }


def _prior_events_for_record(paths: OmhPaths, record: dict[str, Any]) -> list[dict[str, Any]]:
    run_id = str(record.get("run_id", ""))
    if not run_id:
        return []
    events, _ = read_observation_events_result(paths)
    return [event for event in events if isinstance(event, dict) and str(event.get("run_id", "")) == run_id]


def _validate_observation_event_sequence(paths: OmhPaths, indexed_events: list[tuple[int, dict[str, Any]]]) -> list[str]:
    errors: list[str] = []
    prior_by_run: dict[str, list[dict[str, Any]]] = {}
    passed_by_run: dict[str, dict[str, dict[str, Any]]] = {}
    for index, event in indexed_events:
        run_id = str(event.get("run_id", ""))
        if run_id not in passed_by_run:  # a pass that only a file has is not missing
            results = _run_file_results(paths, run_id)
            passed_by_run[run_id] = {step: result for step, result in results.items() if _file_status(result) == "observed"}
        prior = prior_by_run.setdefault(run_id, [])
        for error in _validate_observation_event_prerequisites(paths, event, run_timeline(prior, passed_by_run[run_id])):
            errors.append(f"{paths.runtime_journal_events_path}:{index}: {error}")
        prior.append(event)
    return errors


def _validate_observation_event_prerequisites(
    paths: OmhPaths,
    event: dict[str, Any],
    prior_events: Sequence[Mapping[str, Any]],
) -> list[str]:
    run_id = str(event.get("run_id", ""))
    if not run_id or str(event.get("target_type", "")) != "run":
        return []
    event_name = canonical_observation_event(str(event.get("event", "")))
    if event_name not in _PREREQUISITES or str(event.get("status", "observed")) == "not_observed":
        return []
    steps = lifecycle_steps(prior_events)
    required = list(_PREREQUISITES[event_name])
    if event_name in {"ci_result_observed", "merge_gate_observed", "merge_observed"}:
        if "review_result_observed" in steps or _journal_review_required(paths, run_id):
            required.append("review_result_observed")
    if event_name in {"merge_gate_observed", "merge_observed"}:
        if "ci_result_observed" in steps or steps.get("review_result_observed") == "observed":
            required.append("ci_result_observed")
    if event_name == "merge_observed":
        required.append("merge_gate_observed")
    errors: list[str] = []
    _require_prerequisites(event_name, steps, required, errors)
    return errors


# What each step needs before it. Review, CI and the merge gate are added when the run has them.
_PREREQUISITES = {
    "executor_result_observed": ("executor_dispatch_observed",),
    "unit_verification_observed": ("executor_dispatch_observed", "executor_result_observed"),
    "verification_result_observed": ("executor_dispatch_observed", "executor_result_observed"),
    "review_result_observed": ("verification_result_observed",),
    "ci_result_observed": ("verification_result_observed",),
    "merge_gate_observed": ("executor_dispatch_observed", "executor_result_observed", "verification_result_observed"),
    "merge_observed": ("executor_dispatch_observed", "executor_result_observed", "verification_result_observed"),
}


def lifecycle_steps(events: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """The newest status of each step of one run: the one fold behind what is accepted and what is shown.

    A step that stops, and a new dispatch, take the later passes back but not the duty: such a step stays in the map
    as ``owed`` until it passes again. ``not_observed`` takes nothing back, and a recorded merge is the end.
    """
    order = list(_STEPS)
    steps: dict[str, str] = {}
    for event in events:
        name = canonical_observation_event(str(event.get("event", "")))
        status = str(event.get("status", "observed"))
        if steps.get("merge_observed") == "observed" or (status == "not_observed" and name in steps):
            continue
        dispatched = name == "executor_dispatch_observed" and status == "observed"
        if dispatched:  # the result, the receipts and the stops of the attempt before it are over
            steps = {step: value for step, value in steps.items() if step in _STEPS}
            if "executor_result_observed" in steps:
                steps["executor_result_observed"] = "owed"
        if dispatched or (name in _STEPS and status in RUN_STOPS):
            for step in order[order.index(name) + 1:]:
                if steps.get(step) == "observed":
                    steps[step] = "owed"
        steps.pop(name, None)  # the newest stop stands last
        steps[name] = name if name in RUN_STOPS and status == "observed" else status
    return steps


def run_timeline(events: Sequence[Mapping[str, Any]], files: Mapping[str, Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The journal's lines of one run, and among them each result that only its file has. The later one is the newer.

    A result is written to its file and then to the journal. The released version wrote the file alone, and the journal
    refuses a line when it does not hold the steps before it. Such a result goes in at the time of its file. Times are
    whole seconds: within one second a pass goes first and a stop goes last, so that no failure is hidden.
    """
    lines = list(events)
    for step, result in files.items():
        status, when = _file_status(result), str(result.get("updated_at", ""))
        own = [line for line in events if canonical_observation_event(str(line.get("event", ""))) == step]
        told = any(line.get("source") == RUN_FILE_SOURCE and str(line.get("observed_at", "")) >= when for line in own)
        first = status == "observed" and step != "merge_observed"
        if status and not told and (own or not first):  # a pass has nothing to end in a journal without that step
            times = [str(line.get("observed_at", "")) for line in lines]
            at = sum(time < when or (time == when and not first) for time in times)
            lines.insert(at, {"event": step, "status": status, "observed_at": when})
    return lines


def _file_status(result: Mapping[str, Any]) -> str:
    """A file's result in the words of the journal: "" when it says nothing about its step."""
    said = str(result.get("result") or result.get("status") or "")
    if said in {"completed", "passed", "merged"}:
        return "observed"
    return said if said in RUN_STOPS else "not_observed" if result.get("required") else ""


def _run_file_results(paths: OmhPaths, run_id: str) -> dict[str, dict[str, Any]]:
    return {
        "executor_result_observed": _run_file(paths, run_id, DELEGATION_FILE),
        "review_result_observed": _run_file(paths, run_id, REVIEW_FILE),
        "ci_result_observed": _run_file(paths, run_id, CI_FILE),
    } if run_id else {}


def _run_file(paths: OmhPaths, run_id: str, name: str) -> dict[str, Any]:
    try:
        record = read_runtime_record(paths.runtime_runs_dir / run_id / name)
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def _require_prerequisites(
    event_name: str,
    steps: Mapping[str, str],
    required_events: list[str],
    errors: list[str],
) -> None:
    missing = [required for required in required_events if steps.get(required) != "observed"]
    if missing:
        errors.append(f"{event_name} requires {_join_required_events(missing)}")


def _join_required_events(events: list[str]) -> str:
    if len(events) <= 1:
        return events[0] if events else ""
    if len(events) == 2:
        return f"{events[0]} and {events[1]}"
    return f"{', '.join(events[:-1])}, and {events[-1]}"


def _journal_review_required(paths: OmhPaths, run_id: str) -> bool:
    coding = _run_file(paths, run_id, CODING_DELEGATION_FILE)
    handoff = coding.get("executor_handoff")
    review = handoff.get("review") if isinstance(handoff, dict) and isinstance(handoff.get("review"), dict) else {}
    return bool(review.get("required", coding.get("review_required", False)))


def project_run_lifecycle(
    events: list[dict[str, Any]],
    *,
    run_id: str = "",
    workflow: str = "",
    harness: str = "",
    phase: str = "",
) -> dict[str, Any]:
    projection: dict[str, Any] = {
        "schema_version": LIFECYCLE_PROJECTION_SCHEMA_VERSION,
        "run_id": run_id,
        "workflow": workflow,
        "harness": harness,
        "phase": phase,
        "plan_artifact": "",
        "plan_status": "",
        "journal_event_count": 0,
        "latest_event_id": "",
        "latest_event": {},
    }
    own = [event for event in events if isinstance(event, dict)
           and (not run_id or str(event.get("run_id", "")) in ("", run_id))]
    for event in own:
        _fold_event(projection, event)
    steps = lifecycle_steps(own)
    projection.update({flag: steps.get(name) == "observed" for name, (flag, _rung) in _STEPS.items()})
    stops = [] if projection["merge_observed"] else [status for status in steps.values() if status in RUN_STOPS]
    projection.update({stop: stop in stops for stop in RUN_STOPS})
    rungs = [rung for flag, rung in _STEPS.values() if rung and projection[flag]]
    projection["observation_status"] = (stops or rungs or ["unknown"])[-1]
    projection.update(project_run_failure_diagnostic(events, run_id=run_id))
    return projection


def observation_status_from_projection(projection: dict[str, Any], fallback: str = "unknown") -> str:
    status = str(projection.get("observation_status") or "")
    return status if status and status != "unknown" else fallback


def merge_lifecycle_projection(
    legacy: dict[str, Any], journal: dict[str, Any], steps: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """The answer in `steps` for every step the journal holds, the run's own files for the rest."""
    if steps is None:
        steps = {name: "observed" for name, (flag, _rung) in _STEPS.items() if journal.get(flag)}
    held = {step: value for step, value in steps.items() if value != "not_observed"}
    status = str(legacy.get("observation_status", "unknown"))
    merged = {**legacy, **journal}
    rungs = []
    for name, (flag, rung) in _STEPS.items():
        merged[flag] = held[name] == "observed" if name in held else bool(legacy.get(flag))
        if rung and (merged[flag] or (name not in held and rung == status)):
            rungs.append(rung)
    stops = [] if merged["merge_observed"] else [value for value in held.values() if value in RUN_STOPS]
    for stop in RUN_STOPS:  # a merged run did not fail
        merged[stop] = stop in stops or (bool(legacy.get(stop)) and not merged["merge_observed"])
    for key in ("run_id", "workflow", "harness", "phase", "plan_artifact", "plan_status"):
        merged[key] = journal.get(key) or legacy.get(key, "")
    merged["observation_status"] = (stops or rungs or [status])[-1]
    return merged


def _fold_event(projection: dict[str, Any], event: dict[str, Any]) -> None:
    status = str(event.get("status", "observed"))
    event_name = canonical_observation_event(str(event.get("event", "")))
    projection["journal_event_count"] = int(projection.get("journal_event_count", 0)) + 1
    projection["latest_event_id"] = str(event.get("event_id", ""))
    projection["latest_event"] = {
        "event": event_name,
        "status": status,
        "summary": str(event.get("summary", "")),
        "observed_at": str(event.get("observed_at", "")),
    }
    if event.get("workflow") and not projection.get("workflow"):
        projection["workflow"] = str(event.get("workflow", ""))
    if event.get("harness") and not projection.get("harness"):
        projection["harness"] = str(event.get("harness", ""))
    if event.get("phase"):
        projection["phase"] = str(event.get("phase", ""))
    if event.get("plan_artifact"):
        projection["plan_artifact"] = str(event.get("plan_artifact", ""))
    if event.get("plan_status"):
        projection["plan_status"] = str(event.get("plan_status", ""))
    if event_name == "plan_accepted":
        projection["plan_status"] = "accepted"
    elif event_name == "plan_revised":
        projection["plan_status"] = "revised"
    elif event_name == "plan_cancelled":
        projection["plan_status"] = "cancelled"


def _event_id(observed_at: str, event: dict[str, Any]) -> str:
    base = json.dumps(
        {
            "observed_at": observed_at,
            "run_id": event.get("run_id", ""),
            "target_id": event.get("target_id", ""),
            "event": event.get("event", ""),
            "summary": event.get("summary", ""),
        },
        sort_keys=True,
    )
    digest = hashlib.sha256(base.encode("utf-8")).hexdigest()[:10]
    return f"{observed_at.replace(':', '').replace('-', '').replace('.', '')}-{digest}-{secrets.token_hex(2)}"


def _evidence_refs(event: dict[str, Any]) -> list[str]:
    refs = event.get("evidence_refs", event.get("evidence_ref", []))
    if isinstance(refs, str):
        refs = [refs]
    if not isinstance(refs, list):
        return []
    return [str(ref) for ref in refs if str(ref)]


def _bounded_summary(value: Any, limit: int = 500) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit]


def _apply_limit(events: list[dict[str, Any]], limit: int | None) -> list[dict[str, Any]]:
    if limit is None:
        return events
    if limit < 1:
        return []
    return events[-limit:]
