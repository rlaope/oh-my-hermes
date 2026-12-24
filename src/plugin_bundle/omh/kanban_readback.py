"""Bound and label Hermes Kanban board readback before it enters context.

Native ``kanban_show`` returns a task's full ``runs[]`` (``summary``,
``error``, ``metadata``) and ``comments[]`` with no size cap, and
``kanban_complete`` / ``kanban_comment`` write those fields with no cap either
(``tools/kanban_tools.py``, ``hermes_cli/kanban_db.py``). A worker that pastes
a 50 KB log into its completion summary therefore lands 50 KB in the main
session's context on the next ``kanban_show``. The board bridge
(``agent_board_bridge.py``) correlates the call but discards the result text,
and the wrapper-side message gate has no plugin-hook caller, so the only seam
that sees the string on its way into context is ``transform_tool_result``.
This module is that pass.

Two jobs, both fail-open:

* **Bound.** Long text fields are cut to ``READBACK_FIELD_CEILING`` and old
  rows are dropped first, always keeping the latest run. The entire serialized
  output, including its label and metadata, must fit ``READBACK_PAYLOAD_CEILING``
  characters. Otherwise an explicitly disclosed core-field projection preserves
  native task/latest-run identities and states without chopping serialized JSON.
  This is a character ceiling, not a byte, token, or peak-memory guarantee.
* **Label.** A run outcome of ``completed`` is the executor's own report about
  itself; OMH observed the claim, never the result. The label line names that
  with the evidence vocabulary (``reported done``), and a task with no runs is
  ``not run``. Nothing here is execution, verification, review, CI, or merge
  evidence.

The bundle cannot import ``omh.evidence.labels``, so the confidence words are a
hand mirror kept equal by the parity test in ``tests/test_kanban_readback.py``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Final, NamedTuple

from .kanban_receipt_store import load_lifecycle_receipt, load_lifecycle_recorded_head_sha

KANBAN_READBACK_SCHEMA_VERSION: Final = "omh_kanban_readback/v1"
KANBAN_READBACK_KEY: Final = "omh_readback"
KANBAN_READBACK_TOOLS: Final[frozenset[str]] = frozenset(
    {"kanban_show", "kanban_list", "kanban_attachments"}
)

READBACK_FIELD_CEILING: Final = 2_000
READBACK_PAYLOAD_CEILING: Final = 24_000
READBACK_LIST_ROW_CEILING: Final = 50
# A heuristic reserve for ordinary row dropping, NOT the final-size guarantee.
# The fully serialized label + payload + metadata is measured before return;
# an oversized result falls back to an explicitly disclosed core projection.
_PAYLOAD_RESERVE: Final = 512

_TRUNCATION_MARKER: Final = "...[truncated by omh]"
_LABEL_PREFIX: Final = "[OMH board readback]"
# The label is one line and is read before the body, so every value quoted in
# it is cut to this many characters with the marker inside the cut: a bare
# 64-character prefix of an id reads as the id, which is the second identity
# `_core_record` refuses to manufacture.
_LABEL_VALUE_CEILING: Final = 64
_OMITTED_LABEL_VALUE: Final = "<omitted: too long>"
_MALFORMED_ROWS_NOTE: Final = "malformed row list"
_MALFORMED_RUNS_PROSE: Final = (
    "the run history could not be read; nothing here says a run happened"
)

# Text fields on the task row that a worker can grow without bound
# (`kanban_complete` writes `result`; `kanban_create` writes `body`).
_TASK_TEXT_FIELDS: Final[tuple[str, ...]] = ("body", "result", "last_failure_error")
# `metadata` is a dict on the wire (`Run.metadata: Optional[dict]`); it is
# serialised before it is measured so a large dict is cut the same way as text.
_RUN_TEXT_FIELDS: Final[tuple[str, ...]] = ("summary", "error", "metadata")
_COMMENT_TEXT_FIELDS: Final[tuple[str, ...]] = ("body",)
# Every `kanban_show` key whose value is a list of rows, in label order.
_SHOW_ROW_KEYS: Final[tuple[str, ...]] = ("runs", "comments", "events")
# `build_worker_context` re-embeds the body and the comments verbatim (capped
# on the Hermes side, but by its own budget); leaving it uncut would re-admit
# what the field cut above removed.
_SHOW_TEXT_FIELDS: Final[tuple[str, ...]] = ("worker_context",)

# Hand mirror of `omh.evidence.labels` confidence words and prose.
_CONFIDENCE_NOT_RUN: Final = "not run"
_CONFIDENCE_RUNNING: Final = "running"
_CONFIDENCE_REPORTED_DONE: Final = "reported done"
_CONFIDENCE_FAILED: Final = "failed"
_CONFIDENCE_VERIFIED: Final = "verified"
_CONFIDENCE_BLOCKED: Final = "blocked"
_CONFIDENCE_CANCELLED: Final = "cancelled"
_CONFIDENCE_PROSE: Final[dict[str, str]] = {
    _CONFIDENCE_NOT_RUN: "ready to run, nothing has run yet",
    _CONFIDENCE_RUNNING: "running now",
    _CONFIDENCE_REPORTED_DONE: "the executor reported it done; the result was not checked",
    _CONFIDENCE_FAILED: "failed",
    _CONFIDENCE_VERIFIED: "checked and passed",
    _CONFIDENCE_BLOCKED: "blocked; something is in the way",
    _CONFIDENCE_CANCELLED: "cancelled before it finished",
}

# Native run outcomes -- every `outcome=` literal an `_end_run` /
# `_end_or_synthesize_run` caller writes in `hermes_cli/kanban_db.py` and
# `hermes_cli/kanban_db_dispatch.py` (v0.21.3) -- mapped onto the confidence
# axis. `dependency_wait` and `block_loop_detected` are event kinds, not run
# outcomes: the run they close carries `blocked`. Every outcome a worker
# reports about its own work is `reported done`; anything unlisted fails
# closed to `not run`, the way `omh.evidence.labels.confidence_label` does,
# because an unrecognised state must never render as work that happened. The
# hand list in `tests/test_kanban_readback.py` is what turns a new host outcome
# into a failing test instead of a silent `not run`.
_CONFIDENCE_BY_RUN_OUTCOME: Final[dict[str, str]] = {
    "completed": _CONFIDENCE_REPORTED_DONE,
    "review_requested": _CONFIDENCE_REPORTED_DONE,
    "changes_requested": _CONFIDENCE_REPORTED_DONE,
    "blocked": _CONFIDENCE_BLOCKED,
    # Parked by the host until a time gate opens (`schedule_task`): the run
    # ended and the task is not dispatchable, so something is in the way.
    "scheduled": _CONFIDENCE_BLOCKED,
    "crashed": _CONFIDENCE_FAILED,
    "spawn_failed": _CONFIDENCE_FAILED,
    "timed_out": _CONFIDENCE_FAILED,
    # The dispatcher's failure limit was reached: terminal, not "never ran".
    "gave_up": _CONFIDENCE_FAILED,
    "reclaimed": _CONFIDENCE_CANCELLED,
    "stale": _CONFIDENCE_CANCELLED,
    # A quota wall ended the run and the task was requeued; the host records
    # it apart from `crashed` so history shows no phantom crash.
    "rate_limited": _CONFIDENCE_CANCELLED,
}


def transform_kanban_readback(
    tool_name: object,
    result: object,
    *,
    omh_home: str | Path | None = None,
    board: str = "",
) -> str | None:
    """Return the bounded, labelled readback, or ``None`` to leave it alone.

    Fail-open by seam contract: a tool outside ``KANBAN_READBACK_TOOLS``, a
    result that is not a JSON object, or a within-budget object already carrying
    ``KANBAN_READBACK_KEY`` passes through untouched. Oversized annotated JSON
    is reprocessed; an annotation cannot exempt it from the ceiling. The returned string is
    one label line followed by the JSON payload; it is not itself JSON, so a
    second pass over it declines, which keeps the transform idempotent.

    Every tier is measured after it is rendered, including the projections:
    a projection is bounded by its own field sets rather than by the input, and
    measuring is what turns a later widening of those sets into an oversized
    string this function refuses rather than one it returns.
    """
    name = str(tool_name or "")
    if name not in KANBAN_READBACK_TOOLS:
        return None
    if not isinstance(result, str) or not result:
        return None
    try:
        parsed = json.loads(result)
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(parsed, dict):
        return None
    if KANBAN_READBACK_KEY in parsed:
        if len(result) <= READBACK_PAYLOAD_CEILING:
            return None
        # A pre-existing annotation is not permission for oversized raw JSON.
        # Recompute its claims from the actual task/runs rather than trusting it.
        parsed.pop(KANBAN_READBACK_KEY)
    if name == "kanban_show":
        readback = _bound_show(parsed, omh_home=omh_home, board=board)
    elif name == "kanban_list":
        readback = _bound_list(parsed)
    else:
        readback = _bound_attachments(parsed)
    parsed[KANBAN_READBACK_KEY] = readback
    try:
        rendered = _render_readback(parsed, readback)
        if len(rendered) <= READBACK_PAYLOAD_CEILING:
            return rendered
        for shape in (_CORE_SHAPE, _IDENTITY_SHAPE):
            # Each tier projects the untouched payload onto its own copy of the
            # annotation, so a tier that does not fit leaves no counters behind
            # in the next one.
            projection = dict(readback)
            rendered = _render_readback(
                _core_projection(name, parsed, projection, shape), projection
            )
            if len(rendered) <= READBACK_PAYLOAD_CEILING:
                return rendered
        return None
    except (TypeError, ValueError):
        return None


# --- kanban_show -----------------------------------------------------------


def _bound_show(
    parsed: dict[str, Any],
    *,
    omh_home: str | Path | None = None,
    board: str = "",
) -> dict[str, Any]:
    malformed = _malformed_row_keys(parsed, _SHOW_ROW_KEYS)
    truncated_fields = 0
    task = parsed.get("task")
    if isinstance(task, dict):
        truncated_fields += _cut_fields(task, _TASK_TEXT_FIELDS)
    truncated_fields += _cut_fields(parsed, _SHOW_TEXT_FIELDS)
    runs = _dict_rows(parsed, "runs")
    for run in runs:
        truncated_fields += _cut_fields(run, _RUN_TEXT_FIELDS)
    comments = _dict_rows(parsed, "comments")
    for comment in comments:
        truncated_fields += _cut_fields(comment, _COMMENT_TEXT_FIELDS)

    # Oldest first: Hermes lists comments by id ASC and runs by started_at ASC,
    # so dropping from the front keeps the newest, and the latest run is never
    # dropped because it is the one the label reads. The payload is measured
    # once and each drop subtracts its own row, so a comment-heavy task costs
    # one serialisation per dropped row rather than one per row per drop.
    size = _payload_size(parsed)
    size, dropped_comments = _drop_oldest(size, comments)
    size, dropped_runs = _drop_oldest(size, runs, keep=1)
    events = _dict_rows(parsed, "events")
    size, dropped_events = _drop_oldest(size, events)

    confidence = _run_confidence(
        runs,
        events=() if "events" in malformed else events,
        task=task if isinstance(task, dict) else None,
        omh_home=omh_home,
        board=board or str(parsed.get("board") or (task.get("board") if isinstance(task, dict) else "") or ""),
    )
    label = _show_label(task, runs, confidence, malformed)
    truncated = bool(truncated_fields or dropped_comments or dropped_runs or dropped_events)
    if truncated:
        label += "; bounded: " + _bound_summary(
            truncated_fields,
            ("comments", dropped_comments),
            ("runs", dropped_runs),
            ("events", dropped_events),
        )
    readback: dict[str, Any] = {
        "schema_version": KANBAN_READBACK_SCHEMA_VERSION,
        "truncated": truncated,
        "label": label,
        "confidence": confidence,
        "dropped_comments": dropped_comments,
        "dropped_runs": dropped_runs,
        "dropped_events": dropped_events,
        "truncated_fields": truncated_fields,
    }
    if malformed:
        readback["malformed_rows"] = malformed
    return readback


def _show_label(
    task: object,
    runs: list[dict[str, Any]],
    confidence: str,
    malformed: Sequence[str] = (),
) -> str:
    """The label line, reading only what the body beside it carries."""
    task_id = _label_value(task, "id")
    status = _label_value(task, "status")
    head = f"task {task_id or '?'} status={status or '?'}; "
    if "runs" in malformed:
        # Neither a count nor `no runs` is a fact about a list this module
        # could not read, and `nothing has run yet` would be a claim about
        # work rather than about the shape that arrived.
        head += f"runs not read ({_MALFORMED_ROWS_NOTE}) -> {confidence}"
        prose = _MALFORMED_RUNS_PROSE
    elif runs:
        head += f"latest run outcome={_label_value(runs[-1], 'outcome') or '?'} -> {confidence}"
        prose = _CONFIDENCE_PROSE[confidence]
    else:
        head += f"no runs -> {confidence}"
        prose = _CONFIDENCE_PROSE[confidence]
    label = f"{head} ({prose})"
    other = [key for key in malformed if key != "runs"]
    if other:
        label += f"; {', '.join(other)} not read ({_MALFORMED_ROWS_NOTE})"
    return label


_VERIFICATION_RECEIPT_SCHEMA: Final = "kanban_verification_receipt/v1"
_SHA1_HEX_RE: Final = re.compile(r"[0-9a-f]{40}")
_SHA256_HEX_RE: Final = re.compile(r"[0-9a-f]{64}")
_UTC_ISO_RE: Final = re.compile(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})Z")
_VALID_SNAPSHOT_MODES: Final = frozenset({"detached_commit", "clean_worktree"})
_VALID_CHECK_TIERS: Final = frozenset({"unit", "integration", "ui_preview"})
_VALID_CHECK_STATUSES: Final = frozenset({"passed", "failed"})


def _valid_verified_at(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    match = _UTC_ISO_RE.fullmatch(value)
    if match is None:
        return False
    year, month, day, hour, minute, second = (int(part) for part in match.groups())
    try:
        datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)
    except ValueError:
        return False
    return True


def _latest_head_sha(latest: dict[str, Any], task: dict[str, Any] | None) -> str:
    for container in (latest, task):
        if not isinstance(container, dict):
            continue
        for key in ("head_sha", "commit_sha"):
            candidate = container.get(key)
            if isinstance(candidate, str) and _SHA1_HEX_RE.fullmatch(candidate):
                return candidate
    metadata = latest.get("metadata")
    if isinstance(metadata, str) and metadata.strip():
        try:
            metadata = json.loads(metadata)
        except (ValueError, TypeError, RecursionError):
            metadata = None
    if isinstance(metadata, dict):
        for key in ("head_sha", "commit_sha"):
            candidate = metadata.get(key)
            if isinstance(candidate, str) and _SHA1_HEX_RE.fullmatch(candidate):
                return candidate
    return ""


def _receipt_payload(event: dict[str, Any]) -> dict[str, Any] | None:
    raw = event.get("payload")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            decoded = json.loads(raw)
        except (ValueError, TypeError, RecursionError):
            return None
        return decoded if isinstance(decoded, dict) else None
    return None


def _expected_verified_run_id(
    events: Sequence[dict[str, Any]],
    latest: dict[str, Any],
) -> int | None:
    """Resolve the run_id a verification receipt must match for ``latest``.

    Normally this is ``latest['id']``. When ``latest`` is a review approval or
    reviewer run (``metadata.source_status == 'review'`` or a ``claimed`` event
    for ``latest['id']`` carrying ``source_status == 'review'``), Hermes' FCG-3
    gate verifies the reviewed implementer run recorded on the newest
    ``review_requested`` event, provided that implementer run predates
    ``latest['id']``.
    """
    latest_run_id = latest.get("id")
    if not isinstance(latest_run_id, int) or isinstance(latest_run_id, bool):
        return None
    meta = latest.get("metadata")
    if isinstance(meta, str) and meta.strip():
        try:
            meta = json.loads(meta)
        except (ValueError, TypeError, RecursionError):
            meta = None
    is_review_run = isinstance(meta, dict) and meta.get("source_status") == "review"
    if not is_review_run:
        for event in reversed(events):
            if _short(event.get("kind")) != "claimed":
                continue
            if event.get("run_id") == latest_run_id:
                claimed_payload = _receipt_payload(event)
                if claimed_payload is not None and claimed_payload.get("source_status") == "review":
                    is_review_run = True
                break
    if not is_review_run:
        return latest_run_id
    for event in reversed(events):
        if _short(event.get("kind")) == "review_requested":
            req_run_id = event.get("run_id")
            if isinstance(req_run_id, int) and not isinstance(req_run_id, bool) and req_run_id < latest_run_id:
                return req_run_id
            break
    return latest_run_id


def _card_metadata(task: dict[str, Any] | None) -> dict[str, Any]:
    meta = task.get("metadata") if isinstance(task, dict) else None
    if isinstance(meta, str) and meta.strip():
        try:
            meta = json.loads(meta)
        except (ValueError, TypeError, RecursionError):
            meta = None
    return meta if isinstance(meta, dict) else {}


def _contract_checks(task: dict[str, Any] | None) -> list[str] | None:
    """The card's declared check ids (``metadata.contract_checks``), or None when the card declares none."""
    checks = _card_metadata(task).get("contract_checks")
    return [str(c) for c in checks] if isinstance(checks, list) else None


def _contract_digest(task: dict[str, Any] | None) -> str:
    """The card's declared ``metadata.checks_digest`` (64 hex), or ``""`` when it declares none."""
    digest = _card_metadata(task).get("checks_digest")
    return digest if isinstance(digest, str) and _SHA256_HEX_RE.fullmatch(digest) else ""


def receipt_matches_contract(
    payload: dict[str, Any], contract_checks: list[str] | None, contract_digest: str = ""
) -> bool:
    """A receipt counts only when its sha is not the worker's own claim and it matches the declared contract.

    A declared digest must equal the receipt's ``checks_digest`` (else the receipt is stale); declared check
    ids must equal the receipt's, every one a non-empty string (checked before sorting).
    """
    if payload.get("sha_source") == "worker":
        return False
    if contract_digest and payload.get("checks_digest") != contract_digest:
        return False
    if contract_checks is None:
        return True
    checks = payload.get("checks")
    if not isinstance(checks, list):
        return False
    ids = [c.get("check_id") if isinstance(c, dict) else None for c in checks]
    if any(not isinstance(i, str) or not i for i in ids):
        return False
    return sorted(ids) == sorted(contract_checks)


def _has_matching_verified_receipt(
    events: Sequence[dict[str, Any]],
    latest: dict[str, Any],
    task: dict[str, Any] | None,
    runs: Sequence[dict[str, Any]] = (),
    *,
    omh_home: str | Path | None = None,
    board: str = "",
) -> bool:
    """Return True iff a matching verification receipt exists (OMH ledger or Hermes event) and passes."""
    expected_run_id = _expected_verified_run_id(events, latest)
    if expected_run_id is None:
        return False
    expected_task_id = str(task.get("id") or "") if isinstance(task, dict) else ""
    expected_sha = _latest_head_sha(latest, task)
    if not expected_sha and expected_run_id != latest.get("id"):
        for run in reversed(runs):
            if run.get("id") == expected_run_id:
                expected_sha = _latest_head_sha(run, task)
                break
    if not expected_sha and omh_home and expected_task_id:
        expected_sha = load_lifecycle_recorded_head_sha(
            omh_home, board=board, task_id=expected_task_id, run_id=expected_run_id
        )

    ledger_receipt = (
        load_lifecycle_receipt(omh_home, board=board, task_id=expected_task_id)
        if omh_home and expected_task_id
        else None
    )
    latest_event: dict[str, Any] | None = None
    if ledger_receipt is not None:
        payload: dict[str, Any] | None = ledger_receipt
    else:
        for event in reversed(events):
            if _short(event.get("kind")) == "verification_receipt":
                latest_event = event
                break
        if latest_event is None:
            return False
        payload = _receipt_payload(latest_event)
    if payload is None:
        return False
    outer_run_id = latest_event.get("run_id") if latest_event is not None else None
    if outer_run_id is not None and (
        not isinstance(outer_run_id, int) or isinstance(outer_run_id, bool) or outer_run_id != expected_run_id
    ):
        return False
    outer_task_id = latest_event.get("task_id") if latest_event is not None else None
    if outer_task_id is not None and (not isinstance(outer_task_id, str) or outer_task_id != payload.get("task_id")):
        return False
    return receipt_verifies(payload, task, run_id=expected_run_id, head_sha=expected_sha)


def receipt_verifies(
    payload: Any,
    task: dict[str, Any] | None,
    *,
    run_id: int | None,
    head_sha: str = "",
) -> bool:
    """Readback's verdict: ``payload`` is a passing receipt for ``task`` at ``run_id`` (and ``head_sha`` if known).

    The one place a receipt is judged; every surface that says ``verified`` asks this.
    """
    if not isinstance(payload, dict) or not isinstance(run_id, int) or isinstance(run_id, bool):
        return False
    expected_task_id = str(task.get("id") or "") if isinstance(task, dict) else ""
    if payload.get("schema_version") != _VERIFICATION_RECEIPT_SCHEMA:
        return False
    if payload.get("dirty") is not False or payload.get("ok") is not True:
        return False
    receipt_run_id = payload.get("run_id")
    if not isinstance(receipt_run_id, int) or isinstance(receipt_run_id, bool) or receipt_run_id != run_id:
        return False
    commit_sha = payload.get("commit_sha")
    if not isinstance(commit_sha, str) or not _SHA1_HEX_RE.fullmatch(commit_sha):
        return False
    if head_sha and commit_sha != head_sha:
        return False
    task_id = payload.get("task_id")
    if not isinstance(task_id, str) or not task_id or (expected_task_id and task_id != expected_task_id):
        return False
    snapshot_mode = payload.get("snapshot_mode")
    if not isinstance(snapshot_mode, str) or snapshot_mode not in _VALID_SNAPSHOT_MODES:
        return False
    checks_digest = payload.get("checks_digest")
    if not isinstance(checks_digest, str) or not _SHA256_HEX_RE.fullmatch(checks_digest):
        return False
    if not _valid_verified_at(payload.get("verified_at")):
        return False
    if not receipt_matches_contract(payload, _contract_checks(task), _contract_digest(task)):
        return False
    checks = payload.get("checks")
    if not isinstance(checks, list) or not checks:
        return False
    for check in checks:
        if not isinstance(check, dict):
            return False
        if not isinstance(check.get("check_id"), str) or not check.get("check_id"):
            return False
        tier = check.get("tier")
        if not isinstance(tier, str) or tier not in _VALID_CHECK_TIERS:
            return False
        if check.get("status") != "passed":
            return False
        exit_code = check.get("exit_code")
        if not isinstance(exit_code, int) or isinstance(exit_code, bool) or exit_code != 0:
            return False
        if not isinstance(check.get("artifact_refs"), list):
            return False
    return True


def _run_confidence(
    runs: list[dict[str, Any]],
    *,
    events: Sequence[dict[str, Any]] = (),
    task: dict[str, Any] | None = None,
    omh_home: str | Path | None = None,
    board: str = "",
) -> str:
    """Confidence for the latest run, fail-closed to ``not run``."""
    if not runs:
        return _CONFIDENCE_NOT_RUN
    latest = runs[-1]
    outcome = _short(latest.get("outcome"))
    if outcome:
        confidence = _CONFIDENCE_BY_RUN_OUTCOME.get(outcome, _CONFIDENCE_NOT_RUN)
        if confidence == _CONFIDENCE_REPORTED_DONE and _has_matching_verified_receipt(
            events, latest, task, runs=runs, omh_home=omh_home, board=board
        ):
            return _CONFIDENCE_VERIFIED
        return confidence
    if _short(latest.get("status")) == "running" or latest.get("ended_at") is None:
        return _CONFIDENCE_RUNNING
    return _CONFIDENCE_NOT_RUN


# --- kanban_list -----------------------------------------------------------


# The listing labels, shared by the ordinary path and by both projections so
# a projection cannot quietly word a count differently from the pass above it.
_ROW_LISTING_VERBS: Final[dict[str, str]] = {"tasks": "shown", "attachments": "listed"}
_ROW_EVIDENCE_CLAUSES: Final[dict[str, str]] = {
    "tasks": (
        "; statuses are the board's own records: done means "
        f"{_CONFIDENCE_REPORTED_DONE}, not verified"
    ),
    "attachments": "; a listing is not evidence any file was read",
}


def _rows_label(key: str, shown: int, listed: int, dropped: int, malformed: bool) -> str:
    """The count clause for a row listing, or the reason it has no count."""
    if malformed:
        head = f"{key} not read ({_MALFORMED_ROWS_NOTE})"
    else:
        head = f"{shown} of {listed} {key} {_ROW_LISTING_VERBS[key]}"
        if dropped:
            head += f" ({dropped} dropped)"
    return head + _ROW_EVIDENCE_CLAUSES[key]


def _bound_list(parsed: dict[str, Any]) -> dict[str, Any]:
    malformed = _malformed_row_keys(parsed, ("tasks",))
    tasks = _dict_rows(parsed, "tasks")
    listed = len(tasks)
    dropped_tasks = 0
    if len(tasks) > READBACK_LIST_ROW_CEILING:
        dropped_tasks = len(tasks) - READBACK_LIST_ROW_CEILING
        del tasks[READBACK_LIST_ROW_CEILING:]
    _, dropped_by_size = _drop_oldest(_payload_size(parsed), tasks, newest_first=True)
    dropped_tasks += dropped_by_size
    readback: dict[str, Any] = {
        "schema_version": KANBAN_READBACK_SCHEMA_VERSION,
        "truncated": dropped_tasks > 0,
        "label": _rows_label("tasks", len(tasks), listed, dropped_tasks, bool(malformed)),
        "dropped_comments": 0,
        "dropped_runs": 0,
        "dropped_tasks": dropped_tasks,
    }
    if malformed:
        readback["malformed_rows"] = malformed
    return readback


# --- kanban_attachments ----------------------------------------------------


def _bound_attachments(parsed: dict[str, Any]) -> dict[str, Any]:
    malformed = _malformed_row_keys(parsed, ("attachments",))
    attachments = _dict_rows(parsed, "attachments")
    listed = len(attachments)
    _, dropped_attachments = _drop_oldest(_payload_size(parsed), attachments)
    readback: dict[str, Any] = {
        "schema_version": KANBAN_READBACK_SCHEMA_VERSION,
        "truncated": dropped_attachments > 0,
        "label": _rows_label(
            "attachments", len(attachments), listed, dropped_attachments, bool(malformed)
        ),
        "dropped_comments": 0,
        "dropped_runs": 0,
        "dropped_attachments": dropped_attachments,
    }
    if malformed:
        readback["malformed_rows"] = malformed
    return readback


# --- last-resort final-size projection -------------------------------------

# Fixed field sets and at most 256 serialized characters per scalar keep show
# projections below the ceiling even with worst-case escaping. List rows share
# a 12k serialized-character budget, leaving space for labels/metadata/root.
_CORE_TASK_FIELDS: Final = ("id", "title", "status", "assignee", "body", "result")
_CORE_RUN_FIELDS: Final = (
    "id", "task_id", "profile", "status", "outcome", "session_id",
    "started_at", "ended_at", "exit_code", "summary", "error",
)
_CORE_ATTACHMENT_FIELDS: Final = ("id", "task_id", "filename", "content_type", "size", "path")
_CORE_ROOT_FIELDS: Final = ("ok", "error", "task_id", "board", "count", "total", "limit", "truncated", "has_more")
_PREVIEW_FIELDS: Final = frozenset({"title", "body", "result", "summary", "error"})


class _ProjectionShape(NamedTuple):
    """One projection tier: which fields survive it and what it discloses."""

    projection: str
    disclosure: str
    root_fields: tuple[str, ...]
    task_fields: tuple[str, ...]
    run_fields: tuple[str, ...]
    attachment_fields: tuple[str, ...]
    row_budget: int


_CORE_SHAPE: Final = _ProjectionShape(
    projection="core_fields_only",
    disclosure="; core fields only; other content omitted",
    root_fields=_CORE_ROOT_FIELDS,
    task_fields=_CORE_TASK_FIELDS,
    run_fields=_CORE_RUN_FIELDS,
    attachment_fields=_CORE_ATTACHMENT_FIELDS,
    row_budget=12_000,
)
# Reached only when the core tier itself is measured over the ceiling, which
# its own field sets keep it under today; a later widening of those sets is
# what arrives here. Every field below is an identity or a preview, each
# bounded to 256 serialized characters by `_core_record`, and no rows are
# kept, so this tier's size is fixed by the constants rather than by the
# input -- `tests/test_kanban_readback_ceiling.py` measures it against values
# sized to sit just under that cap at the worst escaping.
_IDENTITY_SHAPE: Final = _ProjectionShape(
    projection="identities_only",
    disclosure="; identities and counters only; every other record omitted",
    root_fields=("ok", "error", "task_id"),
    task_fields=("id", "status"),
    run_fields=("id", "outcome", "status"),
    attachment_fields=("id", "filename"),
    row_budget=0,
)


def _render_readback(parsed: dict[str, Any], readback: dict[str, Any]) -> str:
    return f"{_LABEL_PREFIX} {readback['label']}\n{json.dumps(parsed, ensure_ascii=False, default=str)}"


def _core_record(record: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    projected: dict[str, Any] = {}
    omitted: list[str] = []
    shortened: list[str] = []
    for key in fields:
        if key not in record:
            continue
        value = record[key]
        scalar = value is None or isinstance(value, (str, bool, int, float))
        small = scalar and (not isinstance(value, str) or len(value) <= 256)
        if small and len(json.dumps(value, ensure_ascii=False)) <= 256:
            projected[key] = value
        elif key in _PREVIEW_FIELDS and isinstance(value, str):
            projected[key] = value[:32] + _TRUNCATION_MARKER
            shortened.append(key)
        else:
            # Do not manufacture another identity by clipping an ID/path/status.
            omitted.append(key)
    if omitted:
        projected["omitted_fields"] = omitted
    if shortened:
        projected["truncated_fields"] = shortened
    omitted_extra = sum(key not in fields for key in record)
    if omitted_extra:
        projected["omitted_extra_fields"] = omitted_extra
    return projected


def _core_projection(
    name: str,
    parsed: dict[str, Any],
    readback: dict[str, Any],
    shape: _ProjectionShape = _CORE_SHAPE,
) -> dict[str, Any]:
    """A disclosed bounded view, not an arbitrarily chopped JSON document."""
    projected = _core_record(parsed, shape.root_fields)
    readback.update(truncated=True, projection=shape.projection)
    malformed: Sequence[str] = readback.get("malformed_rows", ())
    if name == "kanban_show":
        task = parsed.get("task")
        if isinstance(task, dict):
            projected["task"] = _core_record(task, shape.task_fields)
        runs = _dict_rows(parsed, "runs")
        if "runs" not in malformed:
            projected["runs"] = [_core_record(runs[-1], shape.run_fields)] if runs else []
            readback["dropped_runs"] += max(0, len(runs) - 1)
        for key, counter in (("comments", "dropped_comments"), ("events", "dropped_events")):
            # A row list this module could not read is left out of the body
            # rather than written back as `[]`: an empty list reports a board
            # with no rows where the host sent rows of an unknown shape. The
            # label names the key instead, and it is not counted as dropped.
            if key in malformed:
                continue
            readback[counter] += len(_dict_rows(parsed, key))
            projected[key] = []
        # Rebuild counters in the label, reading the projected records so the
        # label cannot name an identity the body beside it declares omitted;
        # the confidence stays tied to the latest observed row.
        readback["label"] = _show_label(
            projected.get("task"),
            projected.get("runs") or [],
            readback["confidence"],
            malformed,
        )
        readback["label"] += "; bounded: " + _bound_summary(
            readback["truncated_fields"],
            ("comments", readback["dropped_comments"]),
            ("runs", readback["dropped_runs"]),
            ("events", readback["dropped_events"]),
        )
    else:
        key = "tasks" if name == "kanban_list" else "attachments"
        counter = f"dropped_{key}"
        rows = _dict_rows(parsed, key)
        listed = len(rows) + readback[counter]
        fields = shape.task_fields if key == "tasks" else shape.attachment_fields
        budget = shape.row_budget
        kept = []
        for row in rows:
            core = _core_record(row, fields)
            size = _payload_size(core) + 2
            if size > budget:
                break
            kept.append(core)
            budget -= size
        if key not in malformed:
            readback[counter] += len(rows) - len(kept)
            projected[key] = kept
        readback["label"] = _rows_label(
            key, len(kept), listed, readback[counter], key in malformed
        )
    readback["label"] += shape.disclosure
    projected[KANBAN_READBACK_KEY] = readback
    projected.pop("omitted_extra_fields", None)
    projected["omitted_extra_fields"] = sum(key not in projected for key in parsed)
    return projected


# --- helpers ---------------------------------------------------------------


def _malformed_row_keys(parsed: dict[str, Any], keys: tuple[str, ...]) -> list[str]:
    """The named row keys the payload carries in a shape this module cannot read.

    ``_dict_rows`` answers ``[]`` for an absent key and for a list of the wrong
    shape alike, and only the second is a fact about the board: without the
    split a readback reports `0 of 0 tasks shown` over rows the host did send.
    An explicit ``null`` is the host's way of saying there are none, so it is
    absence, not a shape.
    """
    malformed: list[str] = []
    for key in keys:
        rows = parsed.get(key)
        if rows is None:
            continue
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            malformed.append(key)
    return malformed


def _dict_rows(parsed: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """The list under ``key`` when it is a list of objects, else ``[]``.

    A list of the wrong shape is left in place untouched rather than guessed
    at; the returned ``[]`` is not bound to ``parsed`` so nothing is rewritten.
    """
    rows = parsed.get(key)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        return []
    return rows


def _cut_fields(record: dict[str, Any], names: tuple[str, ...]) -> int:
    """Cut every named text field over the ceiling; mark the record; count cuts."""
    cut: list[str] = []
    for name in names:
        value = record.get(name)
        if value is None:
            continue
        if isinstance(value, (dict, list)):
            try:
                text = json.dumps(value, ensure_ascii=False, default=str)
            except (TypeError, ValueError):
                continue
        elif isinstance(value, str):
            text = value
        else:
            continue
        if len(text) <= READBACK_FIELD_CEILING:
            continue
        record[name] = text[: READBACK_FIELD_CEILING - len(_TRUNCATION_MARKER)] + _TRUNCATION_MARKER
        cut.append(name)
    if cut:
        record["truncated"] = True
        record["truncated_fields"] = cut
    return len(cut)


def _payload_size(parsed: dict[str, Any]) -> int:
    """Serialised length of the payload, or ``0`` when it cannot be measured.

    ``0`` is the fail-open value: an unserialisable payload drops nothing here
    and ``transform_kanban_readback`` declines it at the final dump.
    """
    try:
        return len(json.dumps(parsed, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return 0


def _drop_oldest(
    size: int, rows: list[dict[str, Any]], *, keep: int = 0, newest_first: bool = False
) -> tuple[int, int]:
    """Pop rows in place until ``size`` fits the ceiling; return (size, dropped).

    Each pop subtracts the row's own serialised length plus its list
    separator, so the running size stays an upper bound on the payload
    without re-serialising it; ``_PAYLOAD_RESERVE`` covers the separator the
    last row of a list does not have.
    """
    limit = READBACK_PAYLOAD_CEILING - _PAYLOAD_RESERVE
    dropped = 0
    candidates = reversed(rows) if newest_first else iter(rows)
    for row in candidates:
        remaining = len(rows) - dropped
        if size <= limit or remaining <= keep:
            break
        try:
            size -= len(json.dumps(row, ensure_ascii=False, default=str)) + (2 if remaining > 1 else 0)
        except (TypeError, ValueError):
            pass
        dropped += 1
    # Delete once: repeated pop(0) would shift the remaining rows quadratically.
    if dropped:
        if newest_first:
            del rows[-dropped:]
        else:
            del rows[:dropped]
    return size, dropped


def _bound_summary(truncated_fields: int, *dropped: tuple[str, int]) -> str:
    parts = [f"{count} {name} dropped" for name, count in dropped if count]
    if truncated_fields:
        parts.append(f"{truncated_fields} fields truncated")
    return ", ".join(parts)


def _label_value(record: object, key: str) -> str:
    """What the label may say about ``record[key]``, agreeing with the body.

    A value the body carries is rendered from that value; a value the body
    declares omitted is named as omitted rather than printed as a prefix of
    itself. Reading the key first keeps a host-supplied ``omitted_fields`` from
    hiding a field that is right there in the record.
    """
    if not isinstance(record, dict):
        return ""
    if key in record:
        return _short(record[key])
    omitted = record.get("omitted_fields")
    if isinstance(omitted, list) and key in omitted:
        return _OMITTED_LABEL_VALUE
    return ""


def _short(value: object) -> str:
    """A bounded single-line rendering of a scalar for the label line.

    A cut carries the marker inside the ceiling: without it a 64-character
    prefix of an id reads as the id, and `docs/KANBAN-READBACK-CEILING.md`
    promises an oversized id is never clipped into another identity.
    """
    if value is None:
        return ""
    text = " ".join(str(value).split())
    if len(text) <= _LABEL_VALUE_CEILING:
        return text
    return text[: _LABEL_VALUE_CEILING - len(_TRUNCATION_MARKER)] + _TRUNCATION_MARKER
