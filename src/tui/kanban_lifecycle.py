"""Operator lifecycle, review, and handoff-only policy & guarded dispatch for Hermes Kanban.

This module implements Lane E of the Full Hermes Kanban workspace:
- Single direct/details action policy (`lifecycle_action_options`) across the compact
  activity strip and the expanded `/kanban` workspace.
- Contextual disabled reasons (never silent hiding for blocked-by-state actions where
  the operator expects to see why a verb is unavailable).
- Native parent/claim/parked-vs-active-review state distinctions.
- Form specifications (`LifecycleFormSpec`) and native CLI arg builders (`build_cli_args`).
- Guarded execution through `GuardedHermesClient` (`src/tui/kanban_guards.py`)
  with pre-submit read-only SQLite snapshot pin verification (no CAS claim) and honest
  typed receipts (`applied`, `conflict`, `not_found`, `partial`, `unknown`,
  `unsupported`, `refused`, `invalid_argument`) — never `--force` fallback, never generic
  `complete` for non-review/empty-evidence tasks, and never retrying `unknown` outcomes.
- Explicit disclosure that `reply+unblock` (`unblock`) is not atomic.
- Handoff-only (disabled inline) markers for `reclaim`, `reassign`, `request-changes`,
  `archive`, `block`, and `schedule`, and explicit unsupported markers for
  `set-reasoning-effort` and `restore-archived`.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
import re
from typing import Any

from .kanban_actions import (
    ASSIGN,
    COMMENT,
    INPUT_LIMIT,
    MODEL,
    SEND_BACK,
    SLUG,
    UNBLOCK,
    Action,
    KanbanClient,
    KanbanError,
    RefreshRequired,
    Ticket,
    TicketRef,
)
from .kanban_guards import (
    CapabilityProbe,
    GuardedHermesClient,
    PreconditionPin,
    TypedReceipt,
)
from .kanban_query import BoardInfo

# ---------------------------------------------------------------------------
# Lifecycle Action Catalog
# ---------------------------------------------------------------------------

REASSIGN = Action(
    "reassign",
    "Reclaim & reassign",
    "Release live claim and assign another local Hermes profile.",
    "Local profile name",
)
UNASSIGN = Action(
    "unassign",
    "Unassign bot",
    "Clear the assigned bot so the task returns to unassigned.",
    "Confirmation",
)
EFFORT = Action(
    "effort",
    "Set reasoning effort",
    "Adjust per-task reasoning effort.",
    "Reasoning effort",
)
BLOCK = Action(
    "block",
    "Block ticket",
    "Park ticket as blocked (needs_input, capability, dependency, or transient).",
    "Block reason",
)
SCHEDULE = Action(
    "schedule",
    "Schedule / snooze",
    "Defer ticket until a future time or ISO/relative deadline.",
    "Deadline (e.g. 2h or ISO)",
)
WAKE = Action(
    "wake",
    "Wake / unblock now",
    "Return a scheduled or blocked ticket to the queue now.",
    "Wake note",
)
PROMOTE = Action(
    "promote",
    "Promote to ready",
    "Promote a todo or blocked ticket to ready (requires satisfied parents).",
    "Promotion note",
)
REQUEST_REVIEW = Action(
    "request_review",
    "Request review",
    "Move an unclaimed ready ticket into review.",
    "Review summary",
)
APPROVE_REVIEW = Action(
    "approve_review",
    "Approve & complete",
    "Approve a parked review ticket and mark it done (requires satisfied parents).",
    "Approval note",
)
REQUEST_CHANGES = Action(
    "request_changes",
    "Request changes",
    "Close an active review run and return it to the implementer.",
    "Requested changes",
)
RECLAIM = Action(
    "reclaim",
    "Reclaim claim",
    "Release a running claim and terminate its host-local worker.",
    "Reclaim reason",
)
ARCHIVE = Action(
    "archive",
    "Archive ticket",
    "Archive this ticket (terminates any running worker after commit).",
    "Archive confirmation",
)
RESTORE = Action(
    "restore",
    "Restore archived",
    "Restore an archived ticket back to active status.",
    "Restore note",
)

# Map UI Action.key -> native Hermes CLI subcommand (used for capabilities & guarded dispatch).
NATIVE_CLI_ACTION: Mapping[str, str] = {
    COMMENT.key: "comment",
    ASSIGN.key: "assign",
    UNASSIGN.key: "assign",
    REASSIGN.key: "reassign",
    MODEL.key: "set-model",
    EFFORT.key: "set-reasoning-effort",
    BLOCK.key: "block",
    SCHEDULE.key: "schedule",
    UNBLOCK.key: "unblock",
    WAKE.key: "unblock",
    PROMOTE.key: "promote",
    REQUEST_REVIEW.key: "request-review",
    APPROVE_REVIEW.key: "complete",
    SEND_BACK.key: "reopen-review",
    REQUEST_CHANGES.key: "request-changes",
    RECLAIM.key: "reclaim",
    ARCHIVE.key: "archive",
    RESTORE.key: "restore-archived",
}

VALID_BLOCK_KINDS: tuple[str, ...] = ("needs_input", "capability", "dependency", "transient")
_ISO_DEADLINE_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)?$"
)

# Actions disabled for inline execution in stock Hermes (handoff-only).
_HANDOFF_ONLY_REASONS: Mapping[str, str] = {
    RECLAIM.key: "Reclaim is handoff-only: stock Hermes cannot pin the worker run to reclaim.",
    REASSIGN.key: "Worker reassignment is handoff-only: stock Hermes cannot pin the worker run.",
    REQUEST_CHANGES.key: "Request changes is handoff-only: stock Hermes cannot pin the review run.",
    ARCHIVE.key: "Archive is handoff-only: Hermes may terminate a worker that claims this ticket.",
    BLOCK.key: "Block is handoff-only: stock Hermes can clear an active claim if claimed after preflight.",
    SCHEDULE.key: "Schedule is handoff-only: stock Hermes can clear an active claim if claimed after preflight.",
}


# ---------------------------------------------------------------------------
# Form Specifications
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FormFieldSpec:
    name: str
    label: str
    required: bool = True
    placeholder: str = ""
    choices: tuple[str, ...] = ()
    max_length: int = INPUT_LIMIT


@dataclass(frozen=True)
class LifecycleFormSpec:
    action: Action
    native_action: str
    title: str
    fields: tuple[FormFieldSpec, ...]
    requires_confirm: bool = False
    confirm_prompt: str = ""
    uses_profile_picker: bool = False


LIFECYCLE_FORM_SPECS: Mapping[str, LifecycleFormSpec] = {
    COMMENT.key: LifecycleFormSpec(
        action=COMMENT,
        native_action="comment",
        title="Add comment",
        fields=(FormFieldSpec("body", "Comment", required=True, placeholder="Operator note"),),
    ),
    ASSIGN.key: LifecycleFormSpec(
        action=ASSIGN,
        native_action="assign",
        title="Assign bot",
        fields=(FormFieldSpec("profile", "Local profile", required=True),),
        uses_profile_picker=True,
    ),
    UNASSIGN.key: LifecycleFormSpec(
        action=UNASSIGN,
        native_action="assign",
        title="Unassign bot",
        fields=(),
        requires_confirm=True,
        confirm_prompt="Clear assigned bot (set assignee to none)?",
    ),
    REASSIGN.key: LifecycleFormSpec(
        action=REASSIGN,
        native_action="reassign",
        title="Reclaim & reassign",
        fields=(
            FormFieldSpec("profile", "Local profile", required=True),
            FormFieldSpec("reason", "Reclaim reason", required=False, placeholder="Optional reason"),
        ),
        requires_confirm=True,
        confirm_prompt="Reclaim live worker claim and reassign? Host-local worker will be terminated.",
        uses_profile_picker=True,
    ),
    MODEL.key: LifecycleFormSpec(
        action=MODEL,
        native_action="set-model",
        title="Set next-run model",
        fields=(
            FormFieldSpec(
                "model_spec",
                "Model (provider::model or none)",
                required=True,
                max_length=200,
                placeholder="openrouter::vendor/model or none",
            ),
        ),
    ),
    EFFORT.key: LifecycleFormSpec(
        action=EFFORT,
        native_action="set-reasoning-effort",
        title="Set reasoning effort",
        fields=(
            FormFieldSpec(
                "effort",
                "Reasoning effort",
                required=True,
                choices=("low", "medium", "high", "none"),
            ),
        ),
    ),
    BLOCK.key: LifecycleFormSpec(
        action=BLOCK,
        native_action="block",
        title="Block ticket",
        fields=(
            FormFieldSpec(
                "kind",
                "Block kind",
                required=False,
                choices=VALID_BLOCK_KINDS,
                placeholder="needs_input",
            ),
            FormFieldSpec("reason", "Reason", required=True, placeholder="Why is this ticket blocked?"),
        ),
    ),
    SCHEDULE.key: LifecycleFormSpec(
        action=SCHEDULE,
        native_action="schedule",
        title="Schedule / snooze",
        fields=(
            FormFieldSpec("until", "Until (ISO8601, e.g. 2026-12-10T09:00Z)", required=True, placeholder="2026-12-10T09:00Z"),
            FormFieldSpec("reason", "Reason", required=False, placeholder="Optional snooze note"),
        ),
    ),
    UNBLOCK.key: LifecycleFormSpec(
        action=UNBLOCK,
        native_action="unblock",
        title="Reply & unblock (not atomic)",
        fields=(
            FormFieldSpec(
                "reason",
                "Reply (comment + unblock not atomic)",
                required=True,
                placeholder="Reply to unblock",
            ),
        ),
    ),
    WAKE.key: LifecycleFormSpec(
        action=WAKE,
        native_action="unblock",
        title="Wake / unblock now",
        fields=(FormFieldSpec("reason", "Wake note", required=False, placeholder="Optional wake note"),),
    ),
    PROMOTE.key: LifecycleFormSpec(
        action=PROMOTE,
        native_action="promote",
        title="Promote to ready",
        fields=(FormFieldSpec("reason", "Promotion note", required=False, placeholder="Optional note"),),
    ),
    REQUEST_REVIEW.key: LifecycleFormSpec(
        action=REQUEST_REVIEW,
        native_action="request-review",
        title="Request review",
        fields=(
            FormFieldSpec("summary", "Review summary", required=True, placeholder="Handoff summary / evidence"),
            FormFieldSpec("reviewer", "Reviewer profile", required=False, placeholder="Optional reviewer profile"),
        ),
    ),
    APPROVE_REVIEW.key: LifecycleFormSpec(
        action=APPROVE_REVIEW,
        native_action="complete",
        title="Approve & complete",
        fields=(FormFieldSpec("result", "Approval note", required=False, placeholder="Optional approval note"),),
        requires_confirm=True,
        confirm_prompt="Approve parked review and mark ticket done?",
    ),
    SEND_BACK.key: LifecycleFormSpec(
        action=SEND_BACK,
        native_action="reopen-review",
        title="Send back",
        fields=(FormFieldSpec("reason", "What needs to change?", required=True, placeholder="Required feedback"),),
    ),
    REQUEST_CHANGES.key: LifecycleFormSpec(
        action=REQUEST_CHANGES,
        native_action="request-changes",
        title="Request changes (active review)",
        fields=(FormFieldSpec("reason", "Requested changes", required=True, placeholder="Required feedback"),),
    ),
    RECLAIM.key: LifecycleFormSpec(
        action=RECLAIM,
        native_action="reclaim",
        title="Reclaim claim",
        fields=(FormFieldSpec("reason", "Reclaim reason", required=False, placeholder="Optional reason"),),
        requires_confirm=True,
        confirm_prompt="Release running claim and terminate host-local worker?",
    ),
    ARCHIVE.key: LifecycleFormSpec(
        action=ARCHIVE,
        native_action="archive",
        title="Archive ticket",
        fields=(),
        requires_confirm=True,
        confirm_prompt="Archive this ticket? Any running worker will be terminated after commit.",
    ),
    RESTORE.key: LifecycleFormSpec(
        action=RESTORE,
        native_action="restore-archived",
        title="Restore archived",
        fields=(),
    ),
}


# ---------------------------------------------------------------------------
# Native State & Claim Context
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TicketLifecycleContext:
    """Native metadata extracted from a `show --json` snapshot or read-only DB query.

    Defaults preserve compatibility when callers only have a lightweight `Ticket`
    from the activity strip or a fixture board.
    """

    status: str
    claimed: bool = False
    claim_lock: str | None = None
    current_run_id: int | None = None
    block_kind: str | None = None
    assignee: str = ""
    parents_satisfied: bool | None = None
    unsatisfied_parents: tuple[str, ...] = ()
    active_review_run: bool | None = None
    has_implementer_provenance: bool | None = None
    revision: str = ""

    @classmethod
    def from_ticket_and_snapshot(
        cls,
        ticket: Ticket,
        snapshot_doc: Mapping[str, Any] | None = None,
        *,
        parent_statuses: Mapping[str, str] | None = None,
    ) -> TicketLifecycleContext:
        if snapshot_doc is None:
            return cls(
                status=ticket.status,
                claimed=ticket.claimed,
                block_kind=ticket.block_kind,
                assignee=ticket.assignee,
            )
        snap = snapshot_doc.get("snapshot") if isinstance(snapshot_doc.get("snapshot"), Mapping) else snapshot_doc
        if not isinstance(snap, Mapping):
            snap = {}
        status = str(snap.get("status") or ticket.status)
        claim_lock = snap.get("claim_lock")
        raw_run_id = snap.get("current_run_id")
        current_run_id = int(raw_run_id) if isinstance(raw_run_id, int) and not isinstance(raw_run_id, bool) else None
        claimed = bool(claim_lock or current_run_id is not None or snap.get("worker_pid"))
        block_kind = snap.get("block_kind")
        if block_kind is None:
            block_kind = ticket.block_kind
        assignee = str(snap.get("assignee") or ticket.assignee or "")

        # Parent satisfaction (may appear on snapshot_doc["parents"] or snap["unsatisfied_parents"]).
        unsatisfied: tuple[str, ...] = ()
        parents_satisfied: bool | None = None
        raw_unsat = snap.get("unsatisfied_parents")
        if raw_unsat is None and isinstance(snapshot_doc.get("unsatisfied_parents"), Sequence):
            raw_unsat = snapshot_doc.get("unsatisfied_parents")
        if isinstance(raw_unsat, Sequence) and not isinstance(raw_unsat, (str, bytes)):
            unsatisfied = tuple(str(p) for p in raw_unsat if p)
            parents_satisfied = len(unsatisfied) == 0
        else:
            raw_parents = snapshot_doc.get("parents")
            if raw_parents is None:
                raw_parents = snap.get("parents")
            if isinstance(raw_parents, Sequence) and not isinstance(raw_parents, (str, bytes)):
                if not raw_parents:
                    parents_satisfied = True
                elif all(isinstance(p, Mapping) for p in raw_parents):
                    bad = [
                        str(p.get("id"))
                        for p in raw_parents
                        if isinstance(p, Mapping) and p.get("status") not in ("done", "archived") and p.get("id")
                    ]
                    unsatisfied = tuple(bad)
                    parents_satisfied = len(unsatisfied) == 0
                elif parent_statuses is not None:
                    bad = [
                        str(pid)
                        for pid in raw_parents
                        if pid and parent_statuses.get(str(pid)) not in ("done", "archived")
                    ]
                    unsatisfied = tuple(bad)
                    parents_satisfied = len(unsatisfied) == 0
                else:
                    parents_satisfied = None

        # Active review run vs ordinary running implementation run.
        active_review_run: bool | None = None
        has_implementer_provenance: bool | None = None
        if isinstance(snap.get("active_review_run"), bool):
            active_review_run = snap["active_review_run"]
        elif isinstance(snapshot_doc.get("active_review_run"), bool):
            active_review_run = snapshot_doc["active_review_run"]
        elif status == "running" and current_run_id is not None:
            events = snapshot_doc.get("events")
            if isinstance(events, Sequence):
                active_review_run = False
                for ev in reversed(events):
                    if not isinstance(ev, Mapping):
                        continue
                    if ev.get("kind") == "claimed" and ev.get("run_id") == current_run_id:
                        payload = ev.get("payload")
                        if isinstance(payload, Mapping) and payload.get("source_status") == "review":
                            active_review_run = True
                        break
                    if ev.get("kind") == "review_requested":
                        payload = ev.get("payload")
                        if isinstance(payload, Mapping) and payload.get("implementer"):
                            has_implementer_provenance = True

        if has_implementer_provenance is None and isinstance(snapshot_doc.get("events"), Sequence):
            for ev in reversed(snapshot_doc["events"]):
                if isinstance(ev, Mapping) and ev.get("kind") == "review_requested":
                    payload = ev.get("payload")
                    has_implementer_provenance = bool(
                        isinstance(payload, Mapping) and str(payload.get("implementer") or "").strip()
                    )
                    break

        return cls(
            status=status,
            claimed=claimed,
            claim_lock=str(claim_lock) if claim_lock else None,
            current_run_id=current_run_id,
            block_kind=str(block_kind) if block_kind is not None else None,
            assignee=assignee,
            parents_satisfied=parents_satisfied,
            unsatisfied_parents=unsatisfied,
            active_review_run=active_review_run,
            has_implementer_provenance=has_implementer_provenance,
            revision=str(snapshot_doc.get("revision") or snap.get("revision") or ""),
        )


# ---------------------------------------------------------------------------
# Action Eligibility Policy (Single Policy for Direct & Details)
# ---------------------------------------------------------------------------


def _probe_refusal(probe: CapabilityProbe | None, ui_action_key: str) -> str | None:
    if probe is None:
        return None
    native = NATIVE_CLI_ACTION.get(ui_action_key)
    if not native:
        return f"Action {ui_action_key!r} has no native Hermes CLI mapping."
    return probe.refusal_reason(native)


def _option(
    action: Action,
    category: str,
    probe: CapabilityProbe | None,
    reason: str | None = None,
    *,
    confirm: bool = False,
) -> dict[str, Any]:
    """Only a locally enabled action needs a capability check."""
    if reason is None and probe is not None:
        reason = _probe_refusal(probe, action.key)
    return {
        "action": action,
        "enabled": reason is None,
        "disabled_reason": "" if reason is None else reason,
        "category": category,
        "confirm": confirm,
    }


def evaluate_lifecycle_options(
    ticket: Ticket,
    board_info: BoardInfo | None = None,
    *,
    probe: CapabilityProbe | None = None,
    context: TicketLifecycleContext | None = None,
) -> tuple[dict[str, Any], ...]:
    """Return raw option specs for every offered lifecycle action on `ticket`.

    Use `lifecycle_action_options(...)` to obtain `ActionOption` instances for
    `KanbanView(action_provider=...)`.
    """
    ctx = context or TicketLifecycleContext.from_ticket_and_snapshot(ticket, None)
    status = ctx.status
    claimed = ctx.claimed
    is_archived = status == "archived"
    is_running = status == "running"
    is_review = status == "review"
    is_blocked = status == "blocked"
    is_scheduled = status == "scheduled"
    is_todo = status == "todo"
    is_ready = status == "ready"

    options: list[dict[str, Any]] = []

    # 1. Reply & unblock (needs_you) / Wake (scheduled or blocked)
    if is_blocked and not claimed and ticket.needs_you:
        options.append(_option(UNBLOCK, "triage", probe, confirm=True))
    elif (is_scheduled or is_blocked) and not claimed:
        options.append(_option(WAKE, "timing", probe))

    # 2. Review actions: distinguish parked `review` vs active review run vs non-review
    if is_review:
        if claimed:
            options.append(_option(
                SEND_BACK, "review", probe,
                "Ticket has an active claim; reclaim before sending back.",
            ))
            options.append(_option(
                APPROVE_REVIEW, "review", probe,
                "Ticket has an active claim; wait or reclaim before approving.",
                confirm=True,
            ))
        else:
            options.append(_option(SEND_BACK, "review", probe))
            if ctx.parents_satisfied is False:
                parent_list = ", ".join(ctx.unsatisfied_parents) or "unfinished parents"
                options.append(_option(
                    APPROVE_REVIEW, "review", probe,
                    f"Blocked by unsatisfied parent dependencies ({parent_list}).",
                    confirm=True,
                ))
            else:
                options.append(_option(APPROVE_REVIEW, "review", probe, confirm=True))
    elif is_running and claimed and ctx.active_review_run is True:
        req_changes_reason = _probe_refusal(probe, REQUEST_CHANGES.key) or _HANDOFF_ONLY_REASONS[REQUEST_CHANGES.key]
        options.append(_option(REQUEST_CHANGES, "review", probe, req_changes_reason))

    # 3. Request review (unclaimed ready only, parent-gated)
    if is_ready and not claimed:
        if ctx.parents_satisfied is False:
            parent_list = ", ".join(ctx.unsatisfied_parents) or "unfinished parents"
            options.append(_option(
                REQUEST_REVIEW, "review", probe,
                f"Unsatisfied parent dependencies ({parent_list}).",
            ))
        else:
            options.append(_option(REQUEST_REVIEW, "review", probe))
    elif is_running:
        options.append(_option(
            REQUEST_REVIEW, "review", probe,
            "Worker owns active run; cannot request review from operator UI without worker ownership.",
        ))

    # 4. Promote (todo or blocked -> ready, parent-gated)
    if is_todo or is_blocked:
        if claimed:
            options.append(_option(PROMOTE, "lifecycle", probe, "Cannot promote while claimed."))
        elif ctx.parents_satisfied is False:
            parent_list = ", ".join(ctx.unsatisfied_parents) or "unfinished parents"
            options.append(_option(
                PROMOTE, "lifecycle", probe,
                f"Unsatisfied parent dependencies ({parent_list}); complete or unlink parents first.",
            ))
        else:
            options.append(_option(PROMOTE, "lifecycle", probe))

    # 5. Assignment / Reassignment / Unassignment
    assign_action = replace(ASSIGN, label="Reassign bot") if ctx.assignee else ASSIGN
    if is_archived:
        options.append(_option(
            assign_action, "assignment", probe,
            "Archived tickets are read-only; restore is unsupported here.",
        ))
    elif is_running and claimed:
        options.append(_option(
            assign_action, "assignment", probe,
            "Running under a live claim; use Reclaim & reassign or Reclaim first.",
        ))
        reassign_reason = _probe_refusal(probe, REASSIGN.key) or _HANDOFF_ONLY_REASONS[REASSIGN.key]
        options.append(_option(REASSIGN, "assignment", probe, reassign_reason, confirm=True))
        options.append(_option(
            UNASSIGN, "assignment", probe,
            "Running under a live claim; reclaim first before unassigning.",
            confirm=True,
        ))
    else:
        options.append(_option(assign_action, "assignment", probe, confirm=True))
        if ctx.assignee:
            options.append(_option(UNASSIGN, "assignment", probe, confirm=True))

    # 6. Next-run model / provider override & reasoning effort
    if is_archived:
        options.append(_option(MODEL, "model", probe, "Cannot set model override on an archived ticket."))
    else:
        # Allowed on running too: applies on next dispatch (rate-limit recovery flow).
        options.append(_option(MODEL, "model", probe))

    effort_reason = _probe_refusal(probe, EFFORT.key) or (
        "Per-task reasoning effort has no guarded Hermes CLI command on this host."
    )
    options.append(_option(EFFORT, "model", probe, effort_reason))

    # 7. Block & Schedule (timing — handoff-only in stock Hermes)
    block_reason = _probe_refusal(probe, BLOCK.key) or _HANDOFF_ONLY_REASONS[BLOCK.key]
    schedule_reason = _probe_refusal(probe, SCHEDULE.key) or _HANDOFF_ONLY_REASONS[SCHEDULE.key]
    if (is_ready and not claimed) or (is_running and claimed):
        options.append(_option(BLOCK, "timing", probe, block_reason))
        options.append(_option(SCHEDULE, "timing", probe, schedule_reason))
    elif is_blocked and not claimed and ctx.block_kind is None:
        # Untyped breaker-parked block: keep handoff-only in stock Hermes.
        options.append(_option(BLOCK, "timing", probe, block_reason))
    elif is_todo:
        options.append(_option(SCHEDULE, "timing", probe, schedule_reason))

    # 8. Reclaim (running / claimed — handoff-only in stock Hermes)
    if is_running or claimed:
        reclaim_reason = _probe_refusal(probe, RECLAIM.key) or _HANDOFF_ONLY_REASONS[RECLAIM.key]
        options.append(_option(RECLAIM, "worker", probe, reclaim_reason, confirm=True))

    # 9. Comment (allowed on any non-archived ticket)
    if not is_archived:
        options.append(_option(COMMENT, "comment", probe))

    # 10. Archive / Restore
    if is_archived:
        restore_reason = _probe_refusal(probe, RESTORE.key) or (
            "Restoring an archived ticket has no guarded Hermes CLI command on this host."
        )
        options.append(_option(RESTORE, "archive", probe, restore_reason))
    else:
        archive_reason = _probe_refusal(probe, ARCHIVE.key) or _HANDOFF_ONLY_REASONS[ARCHIVE.key]
        options.append(_option(ARCHIVE, "archive", probe, archive_reason, confirm=True))

    return tuple(options)


def lifecycle_action_options(
    ticket: Ticket,
    board_info: BoardInfo | None = None,
    *,
    probe: CapabilityProbe | None = None,
    context: TicketLifecycleContext | None = None,
) -> tuple[Any, ...]:
    """Return `ActionOption` tuple for `KanbanView(action_provider=...)`."""
    from .kanban_view import ActionOption

    return tuple(
        ActionOption(**spec)
        for spec in evaluate_lifecycle_options(ticket, board_info, probe=probe, context=context)
    )


# ---------------------------------------------------------------------------
# Input Validation & Native CLI Argument Builders
# ---------------------------------------------------------------------------


def parse_model_override_input(value: str) -> tuple[str, str]:
    """Parse `<model>`, `<provider>::<model>`, or `none`. Returns `(provider, model)`."""
    raw = value.strip()
    if not raw or len(raw) > 200 or "\x00" in raw:
        raise KanbanError("Enter a model ID, provider::model, or 'none'.")
    provider, delim, model = raw.partition("::")
    if not delim:
        model, provider = provider, ""
    if (
        not model
        or model.startswith("-")
        or any(ch.isspace() for ch in raw)
        or (delim and (not SLUG.fullmatch(provider) or model.lower() in {"none", "null"}))
    ):
        raise KanbanError("Enter a model ID, provider::model, or 'none'.")
    return provider, model


def build_cli_args(
    action: Action,
    ticket: Ticket,
    payload: str | Mapping[str, str],
    *,
    profiles: Sequence[str] = (),
) -> tuple[str, list[str]]:
    """Validate operator input and build `(native_cli_action, argv)` for `execute_guarded`.

    Raises `KanbanError` on invalid input or unsupported actions.
    """
    task_id = ticket.ref.id
    if isinstance(payload, Mapping):
        fields = {str(k): str(v).strip() for k, v in payload.items()}
        text = fields.get("reason") or fields.get("body") or fields.get("result") or fields.get("summary") or ""
    else:
        text = payload.strip()
        fields = {}

    if "\x00" in text or any("\x00" in v for v in fields.values()):
        raise KanbanError("Input contains invalid null bytes.")

    native = NATIVE_CLI_ACTION.get(action.key)
    if native is None:
        raise KanbanError(f"Action {action.label!r} is not supported by Hermes.")

    if action.key == EFFORT.key:
        raise KanbanError("Per-task reasoning effort has no Hermes CLI command.")
    if action.key == RESTORE.key:
        raise KanbanError("Restoring an archived ticket has no Hermes CLI command.")
    if action.key in _HANDOFF_ONLY_REASONS:
        raise KanbanError(_HANDOFF_ONLY_REASONS[action.key])

    if action.key == COMMENT.key:
        body = fields.get("body", text)
        if not body or len(body) > INPUT_LIMIT:
            raise KanbanError(f"Enter comment (1–{INPUT_LIMIT} characters).")
        return native, ["--author", "operator", "--", task_id, body]

    if action.key == ASSIGN.key:
        profile = fields.get("profile", text)
        if not profile:
            raise KanbanError("Select a local Hermes profile.")
        if profile == ticket.assignee:
            raise KanbanError(f"This ticket is already assigned to {profile}.")
        if profiles and profile not in profiles:
            raise KanbanError("Enter the name of an installed local Hermes profile.")
        return native, ["--", task_id, profile]

    if action.key == UNASSIGN.key:
        if not ticket.assignee:
            raise KanbanError("This ticket is already unassigned.")
        return native, ["--", task_id, "none"]

    if action.key == REASSIGN.key:
        profile = fields.get("profile", text)
        if not profile:
            raise KanbanError("Select a local Hermes profile to reassign to.")
        if profiles and profile not in profiles:
            raise KanbanError("Enter the name of an installed local Hermes profile.")
        argv = ["--reclaim"]
        reason = fields.get("reason", "")
        if reason:
            if len(reason) > INPUT_LIMIT:
                raise KanbanError(f"Reclaim reason must be at most {INPUT_LIMIT} characters.")
            argv.append(f"--reason={reason}")
        argv.extend(["--", task_id, profile])
        return native, argv

    if action.key == MODEL.key:
        model_spec = fields.get("model_spec", text)
        provider, model = parse_model_override_input(model_spec)
        argv: list[str] = []
        if provider:
            argv.append("--provider=" + provider)
        argv.extend(["--", task_id, model])
        return native, argv

    if action.key == BLOCK.key:
        reason = fields.get("reason", text)
        kind = fields.get("kind", "needs_input") or "needs_input"
        if kind not in VALID_BLOCK_KINDS:
            raise KanbanError(f"Block kind must be one of {', '.join(VALID_BLOCK_KINDS)}.")
        if not reason or len(reason) > INPUT_LIMIT:
            raise KanbanError(f"Enter block reason (1–{INPUT_LIMIT} characters).")
        return native, ["--kind", kind, "--", task_id, reason]

    if action.key == SCHEDULE.key:
        until = fields.get("until", "").strip()
        reason = fields.get("reason", "").strip()
        if not until and text:
            first, _, rest = text.partition(" ")
            until, reason = first.strip(), rest.strip()
        if not until or not _ISO_DEADLINE_RE.fullmatch(until):
            raise KanbanError("Enter an ISO8601 deadline (e.g. 2026-12-10T09:00Z or 2026-12-10).")
        if len(reason) > INPUT_LIMIT:
            raise KanbanError(f"Schedule reason must be at most {INPUT_LIMIT} characters.")
        argv = ["--until", until, "--", task_id]
        if reason:
            argv.append(reason)
        return native, argv

    if action.key == UNBLOCK.key:
        reason = fields.get("reason", text)
        if not reason or len(reason) > INPUT_LIMIT:
            raise KanbanError(f"Enter reply (1–{INPUT_LIMIT} characters).")
        return native, ["--reason=" + reason, "--", task_id]

    if action.key == WAKE.key:
        reason = fields.get("reason", text)
        if len(reason) > INPUT_LIMIT:
            raise KanbanError(f"Wake note must be at most {INPUT_LIMIT} characters.")
        argv = ["--", task_id]
        if reason:
            argv = ["--reason=" + reason, "--", task_id]
        return native, argv

    if action.key == PROMOTE.key:
        reason = fields.get("reason", text)
        if len(reason) > INPUT_LIMIT:
            raise KanbanError(f"Promotion note must be at most {INPUT_LIMIT} characters.")
        argv = ["--", task_id]
        if reason:
            argv.append(reason)
        return native, argv

    if action.key == REQUEST_REVIEW.key:
        summary = fields.get("summary", text)
        if not summary or len(summary) > INPUT_LIMIT:
            raise KanbanError(f"Enter review summary (1–{INPUT_LIMIT} characters).")
        argv = [f"--summary={summary}"]
        reviewer = fields.get("reviewer", "").strip()
        if reviewer:
            if profiles and reviewer not in profiles:
                raise KanbanError("Reviewer must be an installed local Hermes profile.")
            argv.append(f"--reviewer={reviewer}")
        argv.extend(["--", task_id])
        return native, argv

    if action.key == APPROVE_REVIEW.key:
        if ticket.status != "review" or ticket.claimed:
            raise KanbanError("Approve & complete is only available on a parked review ticket.")
        note = fields.get("result", text)
        if len(note) > INPUT_LIMIT:
            raise KanbanError(f"Approval note must be at most {INPUT_LIMIT} characters.")
        argv = []
        if note:
            argv.append(f"--result={note}")
        argv.extend(["--", task_id])
        return native, argv

    if action.key == SEND_BACK.key:
        reason = fields.get("reason", text)
        if not reason or len(reason) > INPUT_LIMIT:
            raise KanbanError(f"Enter what needs to change (1–{INPUT_LIMIT} characters).")
        return native, ["--reason=" + reason, "--", task_id]

    if action.key == REQUEST_CHANGES.key:
        reason = fields.get("reason", text)
        if not reason or len(reason) > INPUT_LIMIT:
            raise KanbanError(f"Enter requested changes (1–{INPUT_LIMIT} characters).")
        return native, ["--", task_id, reason]

    if action.key == RECLAIM.key:
        reason = fields.get("reason", text)
        if len(reason) > INPUT_LIMIT:
            raise KanbanError(f"Reclaim reason must be at most {INPUT_LIMIT} characters.")
        argv = []
        if reason:
            argv.append(f"--reason={reason}")
        argv.extend(["--", task_id])
        return native, argv

    if action.key == ARCHIVE.key:
        return native, ["--", task_id]

    raise KanbanError(f"Action {action.label!r} is not supported.")


# ---------------------------------------------------------------------------
# Receipt Formatting & Guarded Lifecycle Executor
# ---------------------------------------------------------------------------

OUTCOME_STALE_CONFLICT = "stale-conflict"
OUTCOME_UNKNOWN = "unknown"
OUTCOME_PARTIAL = "partial"


def classify_write_outcome(receipt_or_outcome: TypedReceipt | str | None) -> str:
    """Normalize write outcomes into distinct operator classes.

    Maps ``conflict`` / ``not_found`` -> ``stale-conflict``, ``unknown`` -> ``unknown``,
    and ``partial`` -> ``partial``; passes through other outcomes (e.g. ``applied``).
    """
    if receipt_or_outcome is None:
        return OUTCOME_UNKNOWN
    raw = (
        receipt_or_outcome.outcome
        if isinstance(receipt_or_outcome, TypedReceipt)
        else str(receipt_or_outcome)
    ).strip()
    if raw in ("conflict", "not_found", OUTCOME_STALE_CONFLICT):
        return OUTCOME_STALE_CONFLICT
    if raw == OUTCOME_UNKNOWN:
        return OUTCOME_UNKNOWN
    if raw == OUTCOME_PARTIAL:
        return OUTCOME_PARTIAL
    return raw or OUTCOME_UNKNOWN


class WriteOutcomeError(RefreshRequired):
    """Refresh-required write outcome that preserves classification, receipt, and retry bounds."""

    def __init__(
        self,
        message: str,
        *,
        outcome_kind: str,
        receipt: TypedReceipt | None = None,
    ) -> None:
        super().__init__(message)
        self.outcome_kind = classify_write_outcome(outcome_kind)
        self.receipt = receipt
        self.keep_receipt = self.outcome_kind in (OUTCOME_UNKNOWN, OUTCOME_PARTIAL)
        self.allow_reconfirm_after_refresh = self.outcome_kind == OUTCOME_STALE_CONFLICT
        self.auto_retry_allowed = False
        if self.outcome_kind == OUTCOME_STALE_CONFLICT:
            self.next_step = "Refresh read-only and confirm again."
        elif self.outcome_kind in (OUTCOME_UNKNOWN, OUTCOME_PARTIAL):
            self.next_step = "Keep receipt and check state first; never auto-retry a second write."
        else:
            self.next_step = "Refresh read-only before continuing."

    @property
    def is_stale_conflict(self) -> bool:
        return self.outcome_kind == OUTCOME_STALE_CONFLICT

    @property
    def is_unknown(self) -> bool:
        return self.outcome_kind == OUTCOME_UNKNOWN

    @property
    def is_partial(self) -> bool:
        return self.outcome_kind == OUTCOME_PARTIAL


def format_receipt_message(action: Action, receipt: TypedReceipt) -> str:
    """Format an honest, user-readable receipt message from a `TypedReceipt`."""
    after_status = str((receipt.after or {}).get("status") or "")
    status_suffix = f" · now {after_status}" if after_status else ""

    if receipt.outcome == "applied" and receipt.ok:
        if action.key == COMMENT.key:
            return f"Comment posted{status_suffix}"
        if action.key == UNBLOCK.key:
            return f"Reply posted & unblocked{status_suffix}"
        if action.key == WAKE.key:
            return f"Woke ticket{status_suffix}"
        if action.key == SEND_BACK.key:
            return f"Sent back to implementer{status_suffix}"
        if action.key == REQUEST_CHANGES.key:
            return f"Changes requested{status_suffix}"
        if action.key == REQUEST_REVIEW.key:
            return f"Review requested{status_suffix}"
        if action.key == APPROVE_REVIEW.key:
            return f"Approved & completed{status_suffix}"
        if action.key == PROMOTE.key:
            return f"Promoted to ready{status_suffix}"
        if action.key == BLOCK.key:
            return f"Blocked{status_suffix}"
        if action.key == SCHEDULE.key:
            return f"Scheduled{status_suffix}"
        if action.key in (ASSIGN.key, UNASSIGN.key, REASSIGN.key):
            assignee = str((receipt.after or {}).get("assignee") or "unassigned")
            return f"Assigned to {assignee}{status_suffix}"
        if action.key == MODEL.key:
            model = str((receipt.after or {}).get("model_override") or "")
            provider = str((receipt.after or {}).get("provider_override") or "")
            label = ":".join(filter(None, (provider, model))) or "profile default"
            return f"Next-run model: {label}"
        if action.key == RECLAIM.key:
            sig = receipt.worker_signal if isinstance(receipt.worker_signal, Mapping) else {}
            sig_status = sig.get("status")
            sig_note = f" (worker signal: {sig_status})" if sig_status else ""
            return f"Reclaimed claim{sig_note}{status_suffix}"
        if action.key == ARCHIVE.key:
            return f"Archived{status_suffix}"
        return receipt.message or f"Updated{status_suffix}"

    if receipt.is_partial:
        detail = receipt.message or "check ticket state"
        if receipt.db_committed is True and receipt.worker_signal is not None:
            prefix = (
                f"Partial write ({action.label}): DB committed, but post-commit worker signal "
                f"did not complete ({detail})."
            )
        elif receipt.comment_written is True and receipt.db_committed is False:
            prefix = (
                f"Partial write ({action.label}): comment was written, but the status change "
                f"did not finish ({detail})."
            )
        elif receipt.db_committed is True:
            prefix = (
                f"Partial write ({action.label}): DB committed, but a follow-up step did not "
                f"complete ({detail})."
            )
        else:
            prefix = f"Partial write ({action.label}): write finished only partially ({detail})."
        return f"{prefix} Keep this receipt and check state first; never auto-retry a second write."
    if receipt.is_unknown:
        detail = f" ({receipt.message})" if receipt.message else ""
        return (
            f"Write outcome unknown for {action.label}{detail}. "
            "Keep this receipt and check state first; never auto-retry a second write."
        )
    if receipt.is_conflict:
        code = f"[{receipt.conflict_code}] " if receipt.conflict_code else ""
        return (
            f"Stale ticket conflict {code}for {action.label} — nothing was committed. "
            "Refresh read-only and confirm again."
        )
    if receipt.outcome == "unsupported":
        return receipt.message or f"{action.label} is not supported on this Hermes host."
    if receipt.outcome == "invalid_argument":
        return receipt.message or "Missing precondition pin; refresh ticket before submitting."
    return receipt.message or f"Hermes refused {action.label}."


@dataclass(frozen=True)
class LifecycleExecutionResult:
    receipt: TypedReceipt
    message: str
    ticket: Ticket | None = None

    @property
    def outcome_kind(self) -> str:
        return classify_write_outcome(self.receipt)

    @property
    def auto_retry_allowed(self) -> bool:
        return False


class GuardedLifecycleExecutor:
    """Routes Lane E lifecycle/review/archive mutations through `GuardedHermesClient`.

    Reads remain on `KanbanClient` (read-only SQLite) and `GuardedHermesClient.show_snapshot`
    (to obtain `PreconditionPin` + revision + parent/claim metadata). Never falls back to
    un-guarded writes or `--force`.
    """

    def __init__(
        self,
        read_client: KanbanClient,
        guard_client: GuardedHermesClient,
    ) -> None:
        self.read_client = read_client
        self.guard_client = guard_client

    def capabilities(self, *, force_refresh: bool = False) -> CapabilityProbe:
        return self.guard_client.probe_capabilities(force_refresh=force_refresh)

    def _resolve_parent_statuses(self, board: str, doc: Mapping[str, Any] | None) -> dict[str, str] | None:
        if doc is None:
            return None
        snap = doc.get("snapshot") if isinstance(doc.get("snapshot"), Mapping) else doc
        raw_parents = doc.get("parents")
        if raw_parents is None and isinstance(snap, Mapping):
            raw_parents = snap.get("parents")
        if not isinstance(raw_parents, Sequence) or isinstance(raw_parents, (str, bytes)):
            return None
        ids = [
            str(p.get("id") if isinstance(p, Mapping) else p)
            for p in raw_parents
            if (p.get("id") if isinstance(p, Mapping) else p)
        ]
        if not ids:
            return {}
        statuses: dict[str, str] = {}
        for pid in ids:
            try:
                parent_ticket = self.read_client.state(TicketRef(board, pid))
                statuses[pid] = parent_ticket.status
            except KanbanError:
                statuses[pid] = "unknown"
        return statuses

    def inspect_context(self, ticket: Ticket) -> tuple[TicketLifecycleContext, PreconditionPin | None]:
        doc = self.guard_client.show_snapshot(ticket.ref.board, ticket.ref.id)
        parent_statuses = self._resolve_parent_statuses(ticket.ref.board, doc)
        ctx = TicketLifecycleContext.from_ticket_and_snapshot(
            ticket, doc, parent_statuses=parent_statuses
        )
        if doc is None:
            return ctx, None
        snap = doc.get("snapshot") if isinstance(doc.get("snapshot"), Mapping) else doc
        if not isinstance(snap, Mapping):
            return ctx, None
        merged = dict(snap)
        if "revision" not in merged and doc.get("revision") is not None:
            merged["revision"] = doc["revision"]
        if "parents" not in merged and isinstance(doc.get("parents"), Sequence):
            merged["parents"] = [
                str(p.get("id") if isinstance(p, Mapping) else p)
                for p in doc["parents"]
                if (p.get("id") if isinstance(p, Mapping) else p)
            ]
        pin = PreconditionPin.from_snapshot(merged)
        return ctx, (None if pin.is_empty() else pin)

    def action_options(self, ticket: Ticket, board_info: BoardInfo | None = None) -> tuple[Any, ...]:
        probe = self.capabilities()
        ctx, _ = self.inspect_context(ticket)
        return lifecycle_action_options(ticket, board_info, probe=probe, context=ctx)

    def refresh_readonly(
        self,
        ticket: Ticket,
        board_info: BoardInfo | None = None,
    ) -> tuple[Ticket, PreconditionPin | None, tuple[Any, ...]]:
        """Reload ticket state, precondition pin, and options read-only (never writes)."""
        refreshed = self.read_client.state(ticket.ref)
        probe = self.capabilities()
        ctx, pin = self.inspect_context(refreshed)
        options = lifecycle_action_options(refreshed, board_info, probe=probe, context=ctx)
        return refreshed, pin, options

    def execute(
        self,
        shown: Ticket,
        action: Action,
        payload: str | Mapping[str, str],
        *,
        pin: PreconditionPin | None = None,
        profiles: Sequence[str] = (),
    ) -> LifecycleExecutionResult:
        if getattr(self.read_client, "fenced", False):
            raise KanbanError("Kanban is unavailable in a fenced worker environment.")

        probe = self.capabilities()
        native_action, argv = build_cli_args(action, shown, payload, profiles=profiles)
        refusal = probe.refusal_reason(native_action)
        if refusal is not None:
            receipt = TypedReceipt(
                ok=False,
                outcome="unsupported",
                action=native_action,
                board=shown.ref.board,
                task_id=shown.ref.id,
                message=refusal,
                db_committed=False,
                comment_written=False,
            )
            return LifecycleExecutionResult(receipt=receipt, message=format_receipt_message(action, receipt))

        active_pin = pin
        if active_pin is None:
            ctx, active_pin = self.inspect_context(shown)
            if active_pin is None:
                raise RefreshRequired(
                    "Nothing was submitted: could not obtain a precondition snapshot from Hermes."
                )
            # Re-check policy against fresh snapshot before sending CLI write.
            options = lifecycle_action_options(shown, probe=probe, context=ctx)
            matching = next((o for o in options if o.action.key == action.key), None)
            if matching is not None and not matching.enabled:
                reason = matching.disabled_reason or "ticket state no longer allows this action"
                raise WriteOutcomeError(
                    f"Stale ticket conflict for {action.label} — nothing was committed ({reason}). "
                    "Refresh read-only and confirm again.",
                    outcome_kind=OUTCOME_STALE_CONFLICT,
                    receipt=None,
                )

        # Single guarded attempt only: never auto-retry on conflict, unknown, or partial.
        receipt = self.guard_client.execute_guarded(
            shown.ref.board,
            native_action,
            argv,
            task_id=shown.ref.id,
            pin=active_pin,
        )
        msg = format_receipt_message(action, receipt)

        if receipt.is_conflict:
            raise WriteOutcomeError(msg, outcome_kind=OUTCOME_STALE_CONFLICT, receipt=receipt)
        if receipt.is_unknown:
            raise WriteOutcomeError(msg, outcome_kind=OUTCOME_UNKNOWN, receipt=receipt)
        if receipt.is_partial:
            raise WriteOutcomeError(msg, outcome_kind=OUTCOME_PARTIAL, receipt=receipt)
        if not receipt.ok:
            raise KanbanError(msg)

        refreshed: Ticket | None = None
        try:
            refreshed = self.read_client.state(shown.ref)
        except KanbanError:
            refreshed = _ticket_from_receipt(shown.ref, shown, receipt)
        return LifecycleExecutionResult(receipt=receipt, message=msg, ticket=refreshed)


def _ticket_from_receipt(ref: TicketRef, prior: Ticket, receipt: TypedReceipt) -> Ticket:
    after = receipt.after or {}
    if any(k in after for k in ("claim_lock", "current_run_id", "worker_pid", "claimed")):
        claimed = bool(
            after.get("claim_lock")
            or after.get("current_run_id")
            or after.get("worker_pid")
            or after.get("claimed")
        )
    else:
        claimed = prior.claimed
    model = str(after.get("model_override") or "") if "model_override" in after else prior.model
    provider = str(after.get("provider_override") or "") if "provider_override" in after else prior.provider
    return replace(
        prior,
        ref=ref,
        status=str(after.get("status") or prior.status),
        assignee=str(after.get("assignee") if after.get("assignee") is not None else prior.assignee),
        block_kind=after.get("block_kind") if "block_kind" in after else prior.block_kind,
        claimed=claimed,
        model=model,
        provider=provider,
    )


def make_lifecycle_action_provider(
    guard_client: GuardedHermesClient,
) -> Callable[[Ticket, BoardInfo | None], tuple[Any, ...]]:
    """Bind each rendered action to the exact native snapshot that offered it."""

    def provider(ticket: Ticket, board_info: BoardInfo | None = None) -> tuple[Any, ...]:
        probe = guard_client.probe_capabilities()
        doc = guard_client.show_snapshot(ticket.ref.board, ticket.ref.id) if probe.supported else None
        ctx = TicketLifecycleContext.from_ticket_and_snapshot(ticket, doc)
        pin = None
        if doc is not None:
            snap = doc.get("snapshot") if isinstance(doc.get("snapshot"), Mapping) else doc
            if isinstance(snap, Mapping):
                merged = dict(snap)
                if "revision" not in merged and doc.get("revision") is not None:
                    merged["revision"] = doc["revision"]
                pin = PreconditionPin.from_snapshot(merged)
        options = lifecycle_action_options(ticket, board_info, probe=probe, context=ctx)
        return tuple(
            replace(option, pin=pin) if pin is not None or not option.enabled
            else replace(option, enabled=False, disabled_reason="Could not obtain a guarded snapshot. Reopen actions.")
            for option in options
        )

    return provider
