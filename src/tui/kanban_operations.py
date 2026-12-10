"""Scoped board, bulk, worker recovery handoff, read-only diagnostics, and handoff operations for Hermes Kanban.

This module implements Lane F:
- Board administration, transfer, archive, and claim-sensitive recovery as non-executing
  native handoffs (copy-only; no inline execution)
- Read-only SQLite board stats, assignees, and diagnostics (zero subprocesses)
- Bulk operations over a frozen explicit selection with per-target typed receipts
  (pre-submit snapshot pin verification; no claim of CAS)
- Explicit disclosure that `reply+unblock` (`unblock`) is not atomic
- Explicit refusals for unsupported / system-owned capabilities
- Callable ``SubpageHandler`` UI API (``KanbanOperationsSubpage``) for ``KanbanView.open_subpage``
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field, replace
import shlex
import sqlite3
import time
from threading import Thread
from queue import Empty, SimpleQueue
from typing import Any

from ..plugin_bundle.omh.sqlite_readonly import connect_readonly
from .composer import Composer
from .kanban_actions import IO_ERRORS, SLUG, TASK_ID, Ticket
from .kanban_guards import (
    GuardedHermesClient,
    PreconditionPin,
    TypedReceipt,
)
from .kanban_view import KanbanView, SubpageHandler
from .keys import (
    CHAR,
    END,
    ENTER,
    ESCAPE,
    HOME,
    LEFT,
    RIGHT,
    Key,
    Paste,
    list_nav_step,
)
from .markdown import clean_text
from .style import Line, Span
from .theme import Theme
from .width import truncate_line, wrap_line


_FENCED_ENV_KEYS = ("HERMES_KANBAN_TASK", "HERMES_DELEGATED_CHILD_CONTEXT", "HERMES_KANBAN_DB")
_DISPOSITION_VALUES = (
    "read_only",
    "interactive",
    "guarded_write",
    "supported_native_handoff",
    "system_owned",
    "unsupported",
)


@dataclass(frozen=True)
class OperationSpec:
    key: str
    label: str
    category: str
    disposition: str
    description: str
    cli_template: str = ""
    requires_confirm: bool = False
    requires_typed_confirm: bool = False
    limitation: str = ""


OPERATIONS_CATALOG: tuple[OperationSpec, ...] = (
    # Read-only stats & diagnostics
    OperationSpec(
        key="stats",
        label="Board stats",
        category="diagnostics",
        disposition="read_only",
        description="Aggregate status counts and queue totals for the pinned board.",
        cli_template="hermes kanban --board {board} stats --json",
    ),
    OperationSpec(
        key="assignees",
        label="Assignees & workers",
        category="diagnostics",
        disposition="read_only",
        description="Assigned bots and workload breakdown on the pinned board.",
        cli_template="hermes kanban --board {board} assignees --json",
    ),
    OperationSpec(
        key="diagnostics",
        label="Board diagnostics",
        category="diagnostics",
        disposition="read_only",
        description="Read-only health check for stale claims, orphaned runs, and DB state.",
        cli_template="hermes kanban --board {board} diagnostics --json",
    ),
    OperationSpec(
        key="dispatch_dry_run",
        label="Board dispatch preview (dry-run handoff)",
        category="diagnostics",
        disposition="supported_native_handoff",
        description="Copy-only command to preview what a board-wide dispatch tick would admit.",
        cli_template="hermes kanban --board {board} dispatch --dry-run --json",
        limitation="Copy-only native handoff: board-wide dispatch dry-run uses Hermes scheduling rules.",
    ),
    # Board administration (no atomic native board-level preconditions)
    OperationSpec(
        key="board_create",
        label="Create board",
        category="board_admin",
        disposition="supported_native_handoff",
        description="Create a new named board under HERMES_KANBAN_HOME without switching global default.",
        cli_template="hermes kanban boards create {new_board}",
        limitation="No atomic board guard; run separately in Hermes if appropriate.",
    ),
    OperationSpec(
        key="board_rename",
        label="Rename board",
        category="board_admin",
        disposition="supported_native_handoff",
        description="Update the display name of the pinned board.",
        cli_template="hermes kanban boards rename {board} {name}",
        limitation="No atomic board guard; run separately in Hermes if appropriate.",
    ),
    OperationSpec(
        key="board_set_workdir",
        label="Set default workdir",
        category="board_admin",
        disposition="supported_native_handoff",
        description="Set or clear the default workspace directory for the pinned board.",
        cli_template="hermes kanban boards set-default-workdir {board} {path}",
        limitation="No atomic board guard; run separately in Hermes if appropriate.",
    ),
    OperationSpec(
        key="board_archive",
        label="Archive board",
        category="board_admin",
        disposition="supported_native_handoff",
        description="Move the pinned board to _archived (recoverable on disk; no hard delete). Archiving the active board clears the global board selection.",
        cli_template="hermes kanban boards rm {board}",
        limitation="No atomic board guard; run separately in Hermes if appropriate.",
    ),
    OperationSpec(
        key="board_export",
        label="Export board",
        category="import_export",
        disposition="supported_native_handoff",
        description="Export the pinned board tasks, comments, links, and attachments to an archive.",
        cli_template="hermes kanban boards export {board} -o {output} --json",
        limitation="No atomic board guard; run separately in Hermes if appropriate.",
    ),
    OperationSpec(
        key="board_import",
        label="Import board archive",
        category="import_export",
        disposition="supported_native_handoff",
        description="Import a .tar.gz archive as a new board without changing global kanban/current.",
        cli_template="hermes kanban boards import {archive} --json",
        limitation="Never passes --switch so global kanban/current remains unchanged.",
    ),
    # Bulk operations on frozen explicit selection
    OperationSpec(
        key="bulk_comment",
        label="Bulk comment (frozen selection)",
        category="bulk",
        disposition="guarded_write",
        description="Post a comment to each frozen selected ticket via guarded CLI.",
        requires_confirm=True,
    ),
    OperationSpec(
        key="bulk_assign",
        label="Bulk assign (frozen selection)",
        category="bulk",
        disposition="guarded_write",
        description="Assign each frozen selected ticket to a local profile via guarded CLI.",
        requires_confirm=True,
    ),
    OperationSpec(
        key="bulk_set_model",
        label="Bulk set next-run model (frozen selection)",
        category="bulk",
        disposition="guarded_write",
        description="Set next-run model override for each frozen selected ticket.",
        requires_confirm=True,
    ),
    OperationSpec(
        key="bulk_promote",
        label="Bulk promote (frozen selection)",
        category="bulk",
        disposition="guarded_write",
        description="Promote each frozen selected ticket with precondition pins.",
        requires_confirm=True,
    ),
    OperationSpec(
        key="bulk_archive",
        label="Bulk archive (handoff)",
        category="bulk",
        disposition="supported_native_handoff",
        description="Prepare a copy-only archive command for the frozen selection after typed confirmation.",
        cli_template="hermes kanban --board {board} archive {task_ids}",
        requires_confirm=True,
        requires_typed_confirm=True,
        limitation="Handoff-only (copy-only): stock Hermes archive_task terminates active workers if claimed after preflight.",
    ),
    # Worker recovery (copy-only handoff; stock CLI cannot pin active worker run)
    OperationSpec(
        key="worker_reclaim",
        label="Reclaim stalled worker (handoff)",
        category="worker_recovery",
        disposition="supported_native_handoff",
        description="Copy-only handoff to release a claim and signal worker termination in Hermes.",
        cli_template="hermes kanban --board {board} reclaim {task_id}",
        limitation="Claim-sensitive recovery is copy-only (non-executing handoff): stock Hermes cannot pin the worker run.",
    ),
    OperationSpec(
        key="worker_reassign",
        label="Reassign claimed worker (handoff)",
        category="worker_recovery",
        disposition="supported_native_handoff",
        description="Copy-only handoff to reclaim and reassign a claimed task in Hermes.",
        cli_template="hermes kanban --board {board} reassign --reclaim {task_id} {profile}",
        limitation="Claim-sensitive recovery is copy-only (non-executing handoff): stock Hermes cannot pin the worker run.",
    ),
    # Non-executing native handoffs
    OperationSpec(
        key="board_switch_global",
        label="Switch global default board (handoff)",
        category="handoff",
        disposition="supported_native_handoff",
        description="Change global kanban/current outside this TUI session.",
        cli_template="hermes kanban boards switch {board}",
        limitation="Local session pinning never mutates global kanban/current.",
    ),
    OperationSpec(
        key="board_delete",
        label="Hard delete board (handoff)",
        category="handoff",
        disposition="supported_native_handoff",
        description="Permanently delete a board and its database.",
        cli_template="hermes kanban boards rm --delete {board}",
        limitation="Irreversible hard delete stays a non-executing native handoff.",
    ),
    OperationSpec(
        key="dispatch_tick",
        label="Board-wide dispatch tick (handoff)",
        category="handoff",
        disposition="supported_native_handoff",
        description="Run a board-wide dispatch tick (not single-ticket execution).",
        cli_template="hermes kanban --board {board} dispatch",
        limitation="Board tick is dispatcher-owned; OMH provides dry-run preview and non-executing handoff.",
    ),
    OperationSpec(
        key="notify_subscribe",
        label="Subscribe ticket notifications (handoff)",
        category="notifications",
        disposition="supported_native_handoff",
        description="Subscribe a messaging chat/thread to ticket notifications.",
        cli_template="hermes kanban --board {board} notify-subscribe --platform {platform} --chat-id {chat_id} {task_id}",
        limitation="Requires messaging platform/chat target; non-executing handoff.",
    ),
    OperationSpec(
        key="notify_unsubscribe",
        label="Unsubscribe ticket notifications (handoff)",
        category="notifications",
        disposition="supported_native_handoff",
        description="Unsubscribe a messaging chat/thread from ticket notifications.",
        cli_template="hermes kanban --board {board} notify-unsubscribe --platform {platform} --chat-id {chat_id} {task_id}",
    ),
    OperationSpec(
        key="async_specify",
        label="AI specify task (handoff)",
        category="async",
        disposition="supported_native_handoff",
        description="Run LLM-backed specification on a ticket (incurs AI spend).",
        cli_template="hermes kanban --board {board} specify {task_id}",
        limitation="Long-running AI spend stays a non-executing native handoff.",
    ),
    OperationSpec(
        key="async_decompose",
        label="AI decompose task (handoff)",
        category="async",
        disposition="supported_native_handoff",
        description="Run LLM-backed task decomposition (incurs AI spend).",
        cli_template="hermes kanban --board {board} decompose {task_id}",
        limitation="Long-running AI spend stays a non-executing native handoff.",
    ),
    OperationSpec(
        key="async_swarm",
        label="Swarm launch (handoff)",
        category="async",
        disposition="supported_native_handoff",
        description="Launch multi-ticket swarm execution (incurs AI spend).",
        cli_template="hermes kanban --board {board} swarm",
        limitation="Long-running AI spend stays a non-executing native handoff.",
    ),
    OperationSpec(
        key="maintenance_init",
        label="Initialize kanban home (handoff)",
        category="handoff",
        disposition="supported_native_handoff",
        description="Initialize a Hermes Kanban board database.",
        cli_template="hermes kanban init",
    ),
    OperationSpec(
        key="maintenance_repair",
        label="Repair board database (handoff)",
        category="handoff",
        disposition="supported_native_handoff",
        description="Run native board database repair.",
        cli_template="hermes kanban --board {board} repair",
    ),
    OperationSpec(
        key="maintenance_gc",
        label="Garbage-collect board (handoff)",
        category="handoff",
        disposition="supported_native_handoff",
        description="Clean up orphaned workspaces and stale artifacts.",
        cli_template="hermes kanban --board {board} gc",
    ),
    OperationSpec(
        key="archive_purge",
        label="Purge archived tickets (handoff)",
        category="handoff",
        disposition="supported_native_handoff",
        description="Permanently purge archived tickets on the board.",
        cli_template="hermes kanban --board {board} archive-purge",
    ),
    # System-owned and unsupported (explicitly mapped, never executed)
    OperationSpec(
        key="worker_claim",
        label="Claim task (system-owned)",
        category="system_owned",
        disposition="system_owned",
        description="Worker reservation lock owned by Hermes workers/dispatcher.",
        limitation="System-owned: OMH operator UI never impersonates worker claim locks.",
    ),
    OperationSpec(
        key="worker_heartbeat",
        label="Worker heartbeat (system-owned)",
        category="system_owned",
        disposition="system_owned",
        description="Live worker lease heartbeat owned by running Hermes workers.",
        limitation="System-owned: OMH operator UI never emits worker heartbeats.",
    ),
    OperationSpec(
        key="set_reasoning_effort",
        label="Set reasoning effort (unsupported)",
        category="unsupported",
        disposition="unsupported",
        description="Per-task reasoning_effort override.",
        limitation="Unsupported on this Hermes host: no guarded CLI command exists.",
    ),
    OperationSpec(
        key="restore_archived",
        label="Restore archived task (unsupported)",
        category="unsupported",
        disposition="unsupported",
        description="Restore an archived task back to active status.",
        limitation="Unsupported on this Hermes host: no guarded CLI command exists.",
    ),
)

OPERATIONS_BY_KEY: dict[str, OperationSpec] = {spec.key: spec for spec in OPERATIONS_CATALOG}

PARITY_NOTES: dict[str, str] = {
    "local_board_scoping": (
        "Reads and guarded actions bind to the session-pinned board and HERMES_KANBAN_HOME. "
        "Browsing and pinning never change kanban/current. Board administration and transfer "
        "are non-executing handoffs; running a handoff in Hermes can change global state."
    ),
    "frozen_bulk_selection": (
        "Bulk operations freeze the explicit target list (board, task_id, PreconditionPin) before "
        "confirmation. Board refreshes or new matching tickets never enter a pending bulk batch."
    ),
    "default_cancel_and_typed_confirm": (
        "Every mutating confirmation defaults to Cancel (index 0). Pressing Enter without moving "
        "to Confirm cancels without side effects. Bulk archive requires typing the board and target count "
        "before revealing the copy-only handoff command (never executed inline)."
    ),
    "claim_sensitive_recovery_handoff": (
        "Worker reclaim, worker reassign (--reclaim), and archive are copy-only native handoffs "
        "(non-executing): stock Hermes cannot bind the worker run or prevent post-preflight claim races."
    ),
    "non_atomic_reply_unblock": (
        "Reply + unblock (`unblock`) is not atomic: comment and status transition are separate operations "
        "without CAS semantics (pre-submit SQLite snapshot pin verification only)."
    ),
    "unknown_async_and_timeout": (
        "Timeouts, malformed JSON, or lost async job handles map to outcome/status='unknown' with "
        "refresh_required=True and never retry automatically."
    ),
    "effect_free_handoffs": (
        "Hard delete, global board switch, board-wide dispatch tick, init/repair/gc/archive-purge, "
        "AI specify/decompose/swarm, and notification subscriptions produce scoped non-executing "
        "native CLI commands for copy/handoff without invoking a shell."
    ),
    "unsupported_capabilities": (
        "set-reasoning-effort and restore-archived remain explicitly disabled/unsupported when the "
        "host capability probe does not expose a guarded native CLI contract."
    ),
}


def render_parity_markdown() -> str:
    """Render deterministic parity and limitation notes for docs/handoffs."""
    lines = ["# Kanban Operations Parity & Limitations", ""]
    for key, note in PARITY_NOTES.items():
        lines.append(f"- **{key}**: {note}")
    lines.append("")
    lines.append("| Operation | Category | Disposition | Limitation |")
    lines.append("|---|---|---|---|")
    for spec in OPERATIONS_CATALOG:
        lim = spec.limitation or "—"
        lines.append(f"| `{spec.key}` | {spec.category} | `{spec.disposition}` | {lim} |")
    return "\n".join(lines)


@dataclass(frozen=True)
class BulkTarget:
    board: str
    task_id: str
    title: str
    pin: PreconditionPin
    status: str = ""
    run_id: int | None = None

    @classmethod
    def from_ticket(
        cls,
        ticket: Ticket,
        *,
        revision: str | None = None,
        run_id: int | None = None,
        parents: tuple[str, ...] = (),
    ) -> BulkTarget:
        if run_id is not None and run_id > 0:
            claim = f"run:{run_id}"
        elif ticket.claimed:
            claim = "claimed"
        else:
            claim = "none"
        pin = PreconditionPin(
            expected_status=ticket.status or None,
            expected_revision=revision,
            expected_claim=claim,
            expected_parents=parents,
        )
        return cls(
            board=ticket.ref.board,
            task_id=ticket.ref.id,
            title=ticket.title,
            pin=pin,
            status=ticket.status,
            run_id=run_id,
        )


@dataclass(frozen=True)
class TargetReceipt:
    board: str
    task_id: str
    action: str
    outcome: str
    ok: bool
    message: str
    conflict_code: str | None = None
    db_committed: bool | None = None
    comment_written: bool | None = None
    worker_signal: Any = None

    @classmethod
    def from_typed_receipt(cls, receipt: TypedReceipt) -> TargetReceipt:
        return cls(
            board=receipt.board,
            task_id=receipt.task_id,
            action=receipt.action,
            outcome=receipt.outcome,
            ok=receipt.ok,
            message=receipt.message,
            conflict_code=receipt.conflict_code,
            db_committed=receipt.db_committed,
            comment_written=receipt.comment_written,
            worker_signal=receipt.worker_signal,
        )


@dataclass(frozen=True)
class BulkResult:
    action: str
    board: str
    targets: tuple[BulkTarget, ...]
    receipts: tuple[TargetReceipt, ...]
    counts: Mapping[str, int]
    refresh_required: bool = False

    def summary_line(self) -> str:
        parts = [f"{k}:{v}" for k, v in self.counts.items() if v]
        return f"Bulk {self.action} ({len(self.targets)} targets): " + (", ".join(parts) or "none")


@dataclass(frozen=True)
class OperationReceipt:
    ok: bool
    outcome: str  # applied | refused | conflict | partial | unknown | unsupported | invalid_argument | cancelled | handoff
    operation: str
    board: str
    message: str
    data: Mapping[str, Any] = field(default_factory=dict)
    refresh_required: bool = False


@dataclass(frozen=True)
class AsyncOperationState:
    op_id: str
    operation: str
    board: str
    status: str  # pending | running | completed | failed | unknown
    message: str
    refresh_required: bool = False
    receipt: OperationReceipt | None = None

    @property
    def is_unknown(self) -> bool:
        return self.status == "unknown"


@dataclass(frozen=True)
class HandoffResult:
    operation: str
    board: str
    command: str
    reason: str
    copied: bool = False
    executed: bool = False


@dataclass(frozen=True)
class OperationPreview:
    operation: str
    label: str
    board: str
    disposition: str
    summary: str
    consequences: tuple[str, ...] = ()
    targets: tuple[BulkTarget, ...] = ()
    run_id: int | None = None
    handoff_command: str = ""
    default_cancel: bool = True
    requires_typed_confirm: bool = False
    expected_confirm_text: str = ""
    blocked_reason: str = ""


class KanbanOperationsService:
    """Fail-closed service for board admin, import/export, stats, bulk, worker recovery, and handoffs."""

    def __init__(
        self,
        environ: Mapping[str, str],
        *,
        kanban_home: str | None = None,
        hermes_cmd: Sequence[str] | None = None,
        timeout_s: float = 30.0,
        guarded_client: GuardedHermesClient | None = None,
        copy_fn: Callable[[str], bool] | None = None,
    ) -> None:
        self.env = dict(environ)
        if kanban_home is not None:
            self.env["HERMES_KANBAN_HOME"] = kanban_home
        self.kanban_home = self.env.get("HERMES_KANBAN_HOME", "").strip()
        self.hermes_cmd = tuple(hermes_cmd) if hermes_cmd else None
        self.timeout_s = timeout_s
        self.fenced = any(self.env.get(k) for k in _FENCED_ENV_KEYS)
        self.guarded = guarded_client or GuardedHermesClient(
            self.env,
            kanban_home=kanban_home,
            hermes_cmd=self.hermes_cmd,
            timeout_s=timeout_s,
        )
        self.copy_fn = copy_fn

    def _check_fenced(self, operation: str, board: str) -> OperationReceipt | None:
        if self.fenced:
            return OperationReceipt(
                ok=False,
                outcome="refused",
                operation=operation,
                board=board,
                message="Kanban operations are unavailable in a fenced worker environment.",
            )
        return None

    @staticmethod
    def _validate_board(board: str) -> str | None:
        if not board or not SLUG.fullmatch(board):
            return "Invalid board slug."
        return None

    # --- Read-only stats, assignees, diagnostics (SQLite read-only, zero subprocesses) ---

    def read_board_view(self, operation: str, board: str) -> OperationReceipt:
        if fenced := self._check_fenced(operation, board):
            return fenced
        if err := self._validate_board(board):
            return OperationReceipt(ok=False, outcome="invalid_argument", operation=operation, board=board, message=err)
        if operation == "dispatch_dry_run":
            return OperationReceipt(
                ok=False,
                outcome="unsupported",
                operation=operation,
                board=board,
                message="Board dispatch preview is copy-only (handoff). Use copy handoff instead of native CLI execution.",
            )
        if operation not in {"stats", "assignees", "diagnostics"}:
            return OperationReceipt(
                ok=False,
                outcome="invalid_argument",
                operation=operation,
                board=board,
                message=f"Unknown read-only operation {operation!r}.",
            )
        db_path = self.guarded._board_db(board)
        if db_path is None or db_path.is_symlink() or db_path.parent.is_symlink() or not db_path.is_file():
            return OperationReceipt(
                ok=False,
                outcome="refused",
                operation=operation,
                board=board,
                message=f"Board {board!r} has no database yet.",
            )
        try:
            with closing(connect_readonly(db_path, timeout=min(self.timeout_s, 5.0))) as conn:
                if operation == "stats":
                    data = self._read_stats_sqlite(conn, board)
                elif operation == "assignees":
                    data = self._read_assignees_sqlite(conn, board)
                else:
                    data = self._read_diagnostics_sqlite(conn, board)
        except sqlite3.OperationalError as exc:
            msg = str(exc)
            outcome = "unknown" if "locked" in msg.lower() else "refused"
            return OperationReceipt(
                ok=False,
                outcome=outcome,
                operation=operation,
                board=board,
                message=f"Failed to read {operation}: {msg}",
                refresh_required=(outcome == "unknown"),
            )
        except (sqlite3.DatabaseError, OSError) as exc:
            return OperationReceipt(
                ok=False,
                outcome="refused",
                operation=operation,
                board=board,
                message=f"Failed to read {operation}: {exc}",
            )
        return OperationReceipt(
            ok=True,
            outcome="applied",
            operation=operation,
            board=board,
            message=f"Loaded {operation} for board {board}.",
            data=data,
        )

    @staticmethod
    def _read_stats_sqlite(conn: sqlite3.Connection, board: str) -> dict[str, Any]:
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
        by_status: dict[str, int] = {}
        total = 0
        for row in conn.execute("SELECT status, COUNT(*) FROM tasks GROUP BY status").fetchall():
            status = str(row[0] or "")
            cnt = int(row[1] or 0)
            by_status[status] = cnt
            total += cnt
        claimed = 0
        if "claim_lock" in cols:
            claimed = int(
                conn.execute(
                    "SELECT COUNT(*) FROM tasks WHERE (claim_lock IS NOT NULL AND claim_lock != '') "
                    "OR (worker_pid IS NOT NULL AND worker_pid > 0)"
                ).fetchone()[0]
                or 0
            )
        return {
            "board": board,
            "total": total,
            "by_status": by_status,
            "claimed": claimed,
        }

    @staticmethod
    def _read_assignees_sqlite(conn: sqlite3.Connection, board: str) -> dict[str, Any]:
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
        if "assigned_profile" not in cols:
            return {"board": board, "assignees": []}
        rows = conn.execute(
            "SELECT COALESCE(NULLIF(assigned_profile, ''), '(unassigned)') AS profile, "
            "status, COUNT(*) AS cnt "
            "FROM tasks GROUP BY profile, status ORDER BY profile, status"
        ).fetchall()
        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            profile = str(row[0])
            status = str(row[1] or "")
            cnt = int(row[2] or 0)
            entry = grouped.setdefault(profile, {"profile": profile, "total": 0, "by_status": {}})
            entry["total"] += cnt
            entry["by_status"][status] = cnt
        return {"board": board, "assignees": list(grouped.values())}

    @staticmethod
    def _read_diagnostics_sqlite(conn: sqlite3.Connection, board: str) -> dict[str, Any]:
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
        now = time.time()
        expired_claims = 0
        if {"claim_lock", "claim_expires"}.issubset(cols):
            expired_claims = int(
                conn.execute(
                    "SELECT COUNT(*) FROM tasks "
                    "WHERE claim_lock IS NOT NULL AND claim_lock != '' "
                    "AND claim_expires IS NOT NULL AND claim_expires < ?",
                    (now,),
                ).fetchone()[0]
                or 0
            )
        blocked_count = int(
            conn.execute("SELECT COUNT(*) FROM tasks WHERE status = 'blocked'").fetchone()[0] or 0
        )
        running_count = int(
            conn.execute("SELECT COUNT(*) FROM tasks WHERE status = 'running'").fetchone()[0] or 0
        )
        missing_parent_links = 0
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "task_dependencies" in tables:
            missing_parent_links = int(
                conn.execute(
                    "SELECT COUNT(*) FROM task_dependencies d "
                    "LEFT JOIN tasks t ON t.id = d.parent_id WHERE t.id IS NULL"
                ).fetchone()[0]
                or 0
            )
        return {
            "board": board,
            "running": running_count,
            "blocked": blocked_count,
            "expired_claims": expired_claims,
            "missing_parent_links": missing_parent_links,
        }

    # --- Bulk operations over frozen explicit selection ---

    def pin_selection(self, board: str, targets: tuple[BulkTarget, ...]) -> tuple[BulkTarget, ...]:
        """Resolve the exact native revisions before showing a write confirmation."""
        pinned = []
        for target in targets:
            if target.board != board or not TASK_ID.fullmatch(target.task_id):
                raise ValueError("Target is not on the pinned board.")
            doc = self.guarded.show_snapshot(board, target.task_id)
            snapshot = doc.get("snapshot") if doc else None
            if not isinstance(snapshot, Mapping) or snapshot.get("task_id") != target.task_id:
                raise ValueError(f"Could not verify {target.task_id} on {board}.")
            pin = PreconditionPin.from_snapshot(snapshot)
            old = target.pin
            if not pin.expected_revision or not pin.expected_status:
                raise ValueError(f"Hermes did not supply a guarded revision for {target.task_id}.")
            if (
                (old.expected_status and old.expected_status != pin.expected_status)
                or (old.expected_revision and old.expected_revision != pin.expected_revision)
                or (old.expected_claim and old.expected_claim != pin.expected_claim
                    and not (old.expected_claim == "claimed" and (pin.expected_claim or "").startswith("run:")))
            ):
                raise ValueError(f"{target.task_id} changed. Refresh and reopen operations.")
            claim = pin.expected_claim or ""
            run_id = int(claim[4:]) if claim.startswith("run:") and claim[4:].isdigit() else None
            pinned.append(replace(target, pin=pin, status=pin.expected_status, run_id=run_id))
        return tuple(pinned)

    def execute_bulk(
        self,
        action: str,
        targets: Sequence[BulkTarget],
        *,
        value: str = "",
    ) -> BulkResult:
        board = targets[0].board if targets else "default"
        frozen_targets = tuple(targets)
        if not frozen_targets:
            return BulkResult(
                action=action,
                board=board,
                targets=(),
                receipts=(),
                counts={"refused": 0},
                refresh_required=False,
            )
        if self.fenced:
            receipts = tuple(
                TargetReceipt(
                    board=t.board,
                    task_id=t.task_id,
                    action=action,
                    outcome="refused",
                    ok=False,
                    message="Kanban operations are unavailable in a fenced worker environment.",
                    db_committed=False,
                )
                for t in frozen_targets
            )
            return BulkResult(
                action=action,
                board=board,
                targets=frozen_targets,
                receipts=receipts,
                counts={"refused": len(receipts)},
                refresh_required=False,
            )

        receipts_list: list[TargetReceipt] = []
        counts: dict[str, int] = {
            "applied": 0,
            "conflict": 0,
            "partial": 0,
            "unknown": 0,
            "unsupported": 0,
            "refused": 0,
        }
        refresh_required = False

        for target in frozen_targets:
            args = self._bulk_cli_args(action, target.task_id, value)
            if args is None:
                rec = TargetReceipt(
                    board=target.board,
                    task_id=target.task_id,
                    action=action,
                    outcome="invalid_argument",
                    ok=False,
                    message=f"Invalid argument for bulk {action}.",
                    db_committed=False,
                )
            else:
                typed = self.guarded.execute_guarded(
                    target.board,
                    action,
                    args,
                    task_id=target.task_id,
                    pin=target.pin,
                )
                rec = TargetReceipt.from_typed_receipt(typed)
            receipts_list.append(rec)
            bucket = "conflict" if rec.outcome in ("conflict", "not_found") else rec.outcome
            counts[bucket] = counts.get(bucket, 0) + 1
            if rec.outcome in ("unknown", "conflict", "not_found", "partial"):
                refresh_required = True

        return BulkResult(
            action=action,
            board=board,
            targets=frozen_targets,
            receipts=tuple(receipts_list),
            counts={k: v for k, v in counts.items() if v},
            refresh_required=refresh_required,
        )

    @staticmethod
    def _bulk_cli_args(action: str, task_id: str, value: str) -> list[str] | None:
        if not TASK_ID.fullmatch(task_id):
            return None
        val = value.strip()
        if action == "comment":
            if not val:
                return None
            return ["--author", "operator", "--", task_id, val]
        if action == "assign":
            if not val or not SLUG.fullmatch(val):
                return None
            return ["--", task_id, val]
        if action == "set-model":
            provider, delim, model = val.partition("::")
            if not delim:
                model = provider
            if not model or model.startswith("-") or any(ch.isspace() for ch in val):
                return None
            if delim:
                if not SLUG.fullmatch(provider):
                    return None
                return [f"--provider={provider}", "--", task_id, model]
            return ["--", task_id, model]
        if action == "block":
            if not val:
                return None
            return ["--kind", "needs_input", "--", task_id, val]
        if action == "unblock":
            if not val:
                return None
            return ["--reason=" + val, "--", task_id]
        if action in ("promote",):
            return ["--", task_id]
        return None

    # --- Worker recovery (disabled inline; copy-only handoff) ---

    def reclaim_worker(
        self,
        board: str,
        task_id: str,
        *,
        pin: PreconditionPin,
        expected_run_id: int | None = None,
        reason: str = "",
    ) -> TypedReceipt:
        return TypedReceipt(
            ok=False,
            outcome="unsupported",
            action="reclaim",
            board=board,
            task_id=task_id,
            message="Worker reclaim is copy-only (handoff): stock Hermes cannot pin the worker run.",
            db_committed=False,
        )

    def reassign_worker(
        self,
        board: str,
        task_id: str,
        new_profile: str,
        *,
        pin: PreconditionPin,
        expected_run_id: int | None = None,
        reclaim: bool = True,
        reason: str = "",
    ) -> TypedReceipt:
        return TypedReceipt(
            ok=False,
            outcome="unsupported",
            action="reassign",
            board=board,
            task_id=task_id,
            message="Worker reassign (--reclaim) is copy-only (handoff): stock Hermes cannot pin the worker run.",
            db_committed=False,
        )

    # --- Unknown / async state tracking ---

    @staticmethod
    def resolve_async_outcome(
        op_id: str,
        operation: str,
        board: str,
        receipt: OperationReceipt | TypedReceipt | None,
    ) -> AsyncOperationState:
        if receipt is None:
            return AsyncOperationState(
                op_id=op_id,
                operation=operation,
                board=board,
                status="unknown",
                message="Async operation state is unknown; refresh before retrying (never auto-retried).",
                refresh_required=True,
            )
        if receipt.outcome == "unknown":
            return AsyncOperationState(
                op_id=op_id,
                operation=operation,
                board=board,
                status="unknown",
                message=receipt.message or "Async operation outcome unknown; refresh before retrying.",
                refresh_required=True,
            )
        if receipt.ok:
            return AsyncOperationState(
                op_id=op_id,
                operation=operation,
                board=board,
                status="completed",
                message=receipt.message,
                refresh_required=False,
            )
        return AsyncOperationState(
            op_id=op_id,
            operation=operation,
            board=board,
            status="failed",
            message=receipt.message,
            refresh_required=bool(getattr(receipt, "refresh_required", False)),
        )

    # --- Effect-free native handoffs & unsupported/system-owned refusals ---

    def build_handoff(
        self,
        operation: str,
        board: str,
        *,
        task_id: str = "",
        task_ids: Sequence[str] = (),
        profile: str = "",
        platform: str = "",
        chat_id: str = "",
        copy: bool = False,
    ) -> HandoffResult:
        spec = OPERATIONS_BY_KEY.get(operation)
        if spec is None or spec.disposition != "supported_native_handoff":
            reason = spec.limitation if spec else f"Unknown handoff operation {operation!r}."
            return HandoffResult(operation=operation, board=board, command="", reason=reason, copied=False, executed=False)

        if not SLUG.fullmatch(board) or (operation == "board_archive" and board == "default"):
            return HandoffResult(
                operation=operation, board=board, command="", reason="Invalid target for this handoff.",
                copied=False, executed=False,
            )
        safe_board = board
        safe_task = task_id if TASK_ID.fullmatch(task_id) else "<task_id>"
        valid_ids = [tid for tid in task_ids if TASK_ID.fullmatch(tid)]
        safe_task_ids = " ".join(shlex.quote(tid) for tid in valid_ids) if valid_ids else shlex.quote(safe_task)
        safe_profile = shlex.quote(profile.strip()) if profile.strip() and SLUG.fullmatch(profile.strip()) else shlex.quote("<profile>")
        safe_plat = platform.strip() or "<platform>"
        safe_chat = chat_id.strip() or "<chat_id>"

        raw_cmd = spec.cli_template.format(
            board=shlex.quote(safe_board),
            task_id=shlex.quote(safe_task),
            task_ids=safe_task_ids,
            profile=safe_profile,
            platform=shlex.quote(safe_plat),
            chat_id=shlex.quote(safe_chat),
            new_board=shlex.quote("<new-board-slug>"),
            name=shlex.quote("<display-name>"),
            path=shlex.quote("<workspace-path>"),
            output=shlex.quote("<output-path>"),
            archive=shlex.quote("<archive-path>"),
        )
        if self.kanban_home:
            cmd = f"HERMES_KANBAN_HOME={shlex.quote(self.kanban_home)} {raw_cmd}"
        else:
            cmd = raw_cmd

        copied = False
        if copy and self.copy_fn is not None:
            copied = bool(self.copy_fn(cmd))
        return HandoffResult(
            operation=operation,
            board=safe_board,
            command=cmd,
            reason=(f"{spec.description} {spec.limitation}" if spec.limitation else spec.description),
            copied=copied,
            executed=False,
        )

    def preview_operation(
        self,
        operation: str,
        board: str,
        *,
        targets: Sequence[BulkTarget] = (),
        run_id: int | None = None,
        task_id: str = "",
    ) -> OperationPreview:
        spec = OPERATIONS_BY_KEY.get(operation)
        if spec is None:
            return OperationPreview(
                operation=operation,
                label=operation,
                board=board,
                disposition="unsupported",
                summary=f"Unknown operation {operation!r}.",
                blocked_reason=f"Unknown operation {operation!r}.",
            )
        if spec.disposition in ("system_owned", "unsupported"):
            return OperationPreview(
                operation=spec.key,
                label=spec.label,
                board=board,
                disposition=spec.disposition,
                summary=spec.description,
                blocked_reason=spec.limitation or f"{spec.label} is {spec.disposition}.",
            )
        if spec.disposition == "supported_native_handoff":
            task_ids = tuple(t.task_id for t in targets)
            handoff = self.build_handoff(spec.key, board, task_id=task_id, task_ids=task_ids, copy=False)
            consequences = ["Non-executing native handoff only; copying never runs a command."]
            if spec.requires_typed_confirm:
                consequences.extend(f"Target: {t.task_id} · {t.status or 'unknown'}" for t in targets[:3])
                if len(targets) > 3:
                    consequences.append(f"+{len(targets) - 3} more frozen targets")
            return OperationPreview(
                operation=spec.key,
                label=spec.label,
                board=board,
                disposition=spec.disposition,
                summary=spec.description,
                consequences=tuple(consequences),
                targets=tuple(targets) if spec.requires_typed_confirm else (),
                handoff_command=handoff.command,
                blocked_reason="" if handoff.command else handoff.reason,
                default_cancel=True,
                requires_typed_confirm=spec.requires_typed_confirm,
                expected_confirm_text=f"{board}/{len(targets)}" if spec.requires_typed_confirm else "",
            )
        consequences: list[str] = [f"Pinned board: {board} (global kanban/current unchanged)"]
        consequences.extend(f"Target: {t.task_id} · {t.status or 'unknown'}" for t in targets[:3])
        if len(targets) > 3:
            consequences.append(f"+{len(targets) - 3} more pinned targets")
        if spec.key == "worker_reclaim":
            consequences.append(f"Pinned run ID: {run_id if run_id is not None else 'claimed'}")
            consequences.append("Commits DB reclaim first, then signals live worker PID if still running.")
        elif spec.key == "worker_reassign":
            consequences.append(f"Pinned run ID: {run_id if run_id is not None else 'claimed'}")
            consequences.append("Reclaims pinned run and reassigns to target profile.")
        elif spec.category == "bulk":
            consequences.append(f"Frozen target count: {len(targets)} (new matches excluded).")
        return OperationPreview(
            operation=spec.key,
            label=spec.label,
            board=board,
            disposition=spec.disposition,
            summary=spec.description,
            consequences=tuple(consequences),
            targets=tuple(targets),
            run_id=run_id,
            default_cancel=True,
            requires_typed_confirm=spec.requires_typed_confirm,
            expected_confirm_text=f"{board}/{len(targets)}" if spec.requires_typed_confirm else "",
        )


class KanbanOperationsSubpage(SubpageHandler):
    """Callable UI subpage for Kanban board, bulk, worker recovery, and handoff operations."""

    name = "operations"

    def __init__(
        self,
        service: KanbanOperationsService,
        board: str,
        *,
        selection: Sequence[BulkTarget] = (),
        wake: Callable[[], None] | None = None,
        catalog: Sequence[OperationSpec] = OPERATIONS_CATALOG,
    ) -> None:
        self.service = service
        self.board = board
        self.frozen_selection: tuple[BulkTarget, ...] = tuple(selection)
        self.pinned_selection: tuple[BulkTarget, ...] = ()
        self.wake = wake or (lambda: None)
        self.catalog = tuple(catalog)
        self.menu_index = 0
        self.mode = "menu"  # menu | confirm | input | typed | handoff | result
        self.confirm_composer: Composer | None = None
        self.confirm_mismatch = False
        self.confirm_index = 0  # 0 = Cancel (always default!), 1 = Confirm
        self.active_spec: OperationSpec | None = None
        self.active_preview: OperationPreview | None = None
        self.input_composer: Composer | None = None
        self.input_prompt = ""
        self.pending = False
        self.result_lines: list[str] = []
        self.result_status = ""
        self.last_handoff: HandoffResult | None = None
        self.last_bulk_result: BulkResult | None = None
        self.last_receipt: OperationReceipt | TypedReceipt | None = None
        self._results: SimpleQueue[tuple[str, Any]] = SimpleQueue()

    def poll(self) -> bool:
        try:
            kind, value = self._results.get_nowait()
        except Empty:
            return False
        self.pending = False
        self.mode = "result"
        if kind == "pins":
            self.pinned_selection = value
            self._open_guarded_confirmation()
        elif kind == "bulk":
            self.last_bulk_result = value
            self.result_status = "ok" if not value.refresh_required else "warn"
            lines = [value.summary_line()]
            for rec in value.receipts:
                lines.append(f"  {rec.task_id}: {rec.outcome} — {rec.message}")
            self.result_lines = lines
        elif kind == "receipt":
            self.last_receipt = value
            self.result_status = "ok" if value.ok else "warn"
            lines = [f"{value.operation}: {value.outcome} — {value.message}"]
            if value.data:
                for k, v in list(value.data.items())[:12]:
                    lines.append(f"  {k}: {v}")
            self.result_lines = lines
        return True

    def _run_async(self, kind: str, fn: Callable[[], Any]) -> None:
        self.pending = True
        queue = self._results
        wake = self.wake

        def worker() -> None:
            try:
                res = fn()
            except (*IO_ERRORS, ValueError, TypeError, KeyError) as exc:
                res = OperationReceipt(
                    ok=False,
                    outcome="refused" if kind == "pins" else "unknown",
                    operation=self.active_spec.key if self.active_spec else "operation",
                    board=self.board,
                    message=(f"Nothing was submitted: {exc}" if kind == "pins"
                             else f"Operation failed ({exc}); refresh before retrying."),
                    refresh_required=True,
                )
                kind_out = "receipt"
            else:
                kind_out = kind
            queue.put((kind_out, res))
            wake()

        Thread(target=worker, name="omh-kanban-ops", daemon=True).start()

    def _open_selected(self) -> None:
        if not self.catalog:
            return
        spec = self.catalog[self.menu_index]
        self.active_spec = spec
        self.pinned_selection = ()
        self.input_composer = None
        self.confirm_composer = None
        self.confirm_mismatch = False
        run_id = self.frozen_selection[0].run_id if self.frozen_selection else None
        task_id = self.frozen_selection[0].task_id if self.frozen_selection else ""
        preview = self.service.preview_operation(
            spec.key,
            self.board,
            targets=self.frozen_selection,
            run_id=run_id,
            task_id=task_id,
        )
        self.active_preview = preview
        self.confirm_index = 0  # Always default to Cancel!

        if preview.blocked_reason:
            self.mode = "result"
            self.result_status = "warn"
            self.result_lines = [f"{spec.label} ({spec.disposition})", f"Refused: {preview.blocked_reason}"]
            return

        if spec.disposition == "supported_native_handoff":
            if spec.requires_typed_confirm:
                if not self.frozen_selection:
                    self.mode = "result"
                    self.result_status = "warn"
                    self.result_lines = ["Select targets first before preparing archive handoff."]
                    return
                self.mode = "confirm"
                return
            task_ids = tuple(t.task_id for t in self.frozen_selection)
            self.last_handoff = self.service.build_handoff(
                spec.key, self.board, task_id=task_id, task_ids=task_ids, copy=False
            )
            self.mode = "handoff"
            return

        if spec.disposition == "read_only":
            self._run_async("receipt", lambda: self.service.read_board_view(spec.key, self.board))
            return

        if not self.frozen_selection or (spec.category == "worker_recovery" and len(self.frozen_selection) != 1):
            self.mode = "result"
            self.result_status = "warn"
            self.result_lines = ["Select targets first (exactly one for worker recovery)."]
            return
        if self.service.fenced:
            self.mode = "result"
            self.result_status = "warn"
            self.result_lines = ["Kanban operations are unavailable in a fenced worker environment."]
            return
        self._run_async("pins", lambda: self.service.pin_selection(self.board, self.frozen_selection))

    def _open_guarded_confirmation(self) -> None:
        spec = self.active_spec
        if spec is None:
            return
        target = self.pinned_selection[0]
        self.active_preview = self.service.preview_operation(
            spec.key, self.board, targets=self.pinned_selection, run_id=target.run_id, task_id=target.task_id,
        )
        if spec.category == "worker_recovery" and target.pin.expected_claim == "none":
            self.result_status = "warn"
            self.result_lines = [f"{target.task_id} has no active claim. Nothing was submitted."]
            return
        if spec.key in ("bulk_comment", "bulk_assign", "bulk_set_model", "worker_reassign"):
            self.mode = "input"
            self.input_composer = Composer(records_history=False)
            self.input_prompt = {
                "bulk_comment": "Comment text for frozen targets",
                "bulk_assign": "Target profile slug",
                "bulk_set_model": "Model (or provider::model)",
                "worker_reassign": "Target profile slug",
            }[spec.key]
            return

        self.mode = "confirm"

    def _execute_confirmed(self) -> None:
        spec = self.active_spec
        preview = self.active_preview
        if self.pending or spec is None or preview is None:
            return
        if preview.requires_typed_confirm and (
            self.confirm_composer is None or self.confirm_composer.expanded() != preview.expected_confirm_text
        ):
            return
        if preview.disposition == "supported_native_handoff":
            task_id = self.frozen_selection[0].task_id if self.frozen_selection else ""
            task_ids = tuple(t.task_id for t in self.frozen_selection)
            self.last_handoff = self.service.build_handoff(
                spec.key, self.board, task_id=task_id, task_ids=task_ids, copy=False
            )
            self.confirm_composer = None
            self.confirm_mismatch = False
            self.mode = "handoff"
            return
        if not self.pinned_selection or preview.disposition != "guarded_write":
            return
        value = self.input_composer.expanded().strip() if self.input_composer else ""
        targets = self.pinned_selection
        if spec.category == "bulk":
            action = spec.key.removeprefix("bulk_").replace("set_model", "set-model")
            self._run_async("bulk", lambda: self.service.execute_bulk(action, targets, value=value))
        elif spec.key == "worker_reclaim":
            t = targets[0]
            self._run_async(
                "receipt",
                lambda: _typed_to_op_receipt(
                    self.service.reclaim_worker(t.board, t.task_id, pin=t.pin, expected_run_id=t.run_id)
                ),
            )
        elif spec.key == "worker_reassign":
            t = targets[0]
            self._run_async(
                "receipt",
                lambda: _typed_to_op_receipt(
                    self.service.reassign_worker(t.board, t.task_id, value, pin=t.pin, expected_run_id=t.run_id)
                ),
            )

    def handle_key(self, event: Key | Paste, rows: int) -> bool:
        self.poll()
        name = event.name if isinstance(event, Key) else ""
        unmodified = isinstance(event, Key) and not (event.ctrl or event.alt)
        char = event.char if isinstance(event, Key) and name == CHAR and unmodified else ""
        cancel = name == ESCAPE or (isinstance(event, Key) and event.ctrl and not event.alt and event.char == "c")
        plain = isinstance(event, Key) and unmodified and not event.shift
        enter = name == ENTER and plain
        step = list_nav_step(event) if isinstance(event, Key) else 0
        step = step or (1 if char == "j" else -1 if char == "k" else 0)

        if self.pending:
            return True

        if self.mode == "typed":
            assert self.confirm_composer is not None and self.active_preview is not None
            if cancel:
                self.confirm_composer = None
                self.confirm_mismatch = False
                self.confirm_index = 0
                self.mode = "confirm"
            elif enter:
                self.confirm_mismatch = self.confirm_composer.expanded() != self.active_preview.expected_confirm_text
                if not self.confirm_mismatch:
                    self._execute_confirmed()
            else:
                self.confirm_composer.handle(event)
                self.confirm_mismatch = False
            return True

        if self.mode == "input":
            assert self.input_composer is not None
            if cancel:
                self.mode = "menu"
                self.input_composer = None
                return True
            if enter:
                self.confirm_index = 0  # Default to Cancel!
                self.mode = "confirm"
                return True
            self.input_composer.handle(event)
            return True

        if cancel or (plain and name == LEFT) or char == "q":
            if self.mode == "menu":
                return False
            self.mode = "menu"
            self.confirm_index = 0
            return True

        if self.mode == "menu":
            if step:
                self.menu_index = min(max(0, self.menu_index + step), max(0, len(self.catalog) - 1))
            elif plain and name == HOME:
                self.menu_index = 0
            elif plain and name == END:
                self.menu_index = max(0, len(self.catalog) - 1)
            elif enter:
                self._open_selected()
            return True

        if self.mode == "confirm":
            if step or (plain and name in (LEFT, RIGHT)):
                delta = step or (1 if name == RIGHT else -1)
                self.confirm_index = (self.confirm_index + delta) % 2
            elif enter:
                if self.confirm_index == 0:
                    # Default Cancel: no side effects
                    self.mode = "menu"
                    self.result_lines = ["Cancelled (no changes made)."]
                elif self.active_preview and self.active_preview.requires_typed_confirm:
                    self.confirm_composer = Composer(records_history=False)
                    self.confirm_mismatch = False
                    self.mode = "typed"
                else:
                    self._execute_confirmed()
            return True

        if self.mode == "handoff":
            if char == "c" or enter:
                if self.active_spec and self.last_handoff:
                    task_id = self.frozen_selection[0].task_id if self.frozen_selection else ""
                    task_ids = tuple(t.task_id for t in self.frozen_selection)
                    self.last_handoff = self.service.build_handoff(
                        self.active_spec.key,
                        self.board,
                        task_id=task_id,
                        task_ids=task_ids,
                        copy=True,
                    )
            return True

        # result mode
        if enter:
            self.mode = "menu"
        return True

    def hints(self) -> tuple[str, ...]:
        if self.pending:
            return ("Running operation…", "Running…")
        if self.mode == "confirm":
            return ("←→/↑↓ Cancel/Confirm · Enter choose · Esc back", "Enter choose · Esc")
        if self.mode == "typed":
            return ("Enter submit exact confirmation · Esc cancel", "Enter submit · Esc")
        if self.mode == "input":
            return ("Enter review · Esc cancel", "Enter review · Esc")
        if self.mode == "handoff":
            return ("c/Enter copy command (non-executing) · Esc back", "c copy · Esc")
        if self.mode == "result":
            return ("Enter/Esc back to operations", "Esc back")
        return ("↑↓ choose operation · Enter open · Esc back", "Enter open · Esc")

    def render_lines(self, cols: int, room: int, theme: Theme) -> list[Line]:
        self.poll()
        if room < 1:
            return []
        head = truncate_line(
            (Span(clean_text(f"  Operations · {self.board} (frozen:{len(self.frozen_selection)})"), theme.heading),),
            cols,
        )
        if self.pending:
            return [head, (Span("    Running operation…", theme.hint),)][-room:]

        if self.mode == "menu":
            lines = [head]
            cap = max(1, room - 1)
            start = max(0, min(self.menu_index, max(0, len(self.catalog) - cap)))
            for i in range(start, min(len(self.catalog), start + cap)):
                spec = self.catalog[i]
                mark = "›" if i == self.menu_index else " "
                style = theme.menu_current if i == self.menu_index else theme.text
                tag = f"[{spec.disposition}]"
                lines.append(truncate_line((Span(clean_text(f"  {mark} {spec.label} {tag}"), style),), cols))
            return lines[:room]

        if self.mode == "typed" and self.confirm_composer is not None and self.active_preview is not None:
            text, at = self.confirm_composer.text, self.confirm_composer.caret
            expected = self.active_preview.expected_confirm_text
            prompt = f"{'Mismatch. Type' if self.confirm_mismatch else 'Type'} {expected} to archive."
            return [
                head,
                truncate_line((Span(clean_text(prompt), theme.warn if self.confirm_mismatch else theme.text),), cols),
                truncate_line((Span(clean_text(f"  > {text[:at]}▏{text[at:]}"), theme.text),), cols),
            ][-room:]

        if self.mode == "input" and self.input_composer is not None:
            text, at = self.input_composer.text, self.input_composer.caret
            return [
                head,
                truncate_line((Span(clean_text(f"  {self.input_prompt}:"), theme.text),), cols),
                truncate_line((Span(clean_text(f"  > {text[:at]}▏{text[at:]}"), theme.text),), cols),
            ][:room]

        if self.mode == "confirm" and self.active_preview is not None:
            p = self.active_preview
            lines = [
                head,
                truncate_line((Span(clean_text(f"  Confirm: {p.label}"), theme.heading),), cols),
            ]
            for c in p.consequences:
                lines.append(truncate_line((Span(clean_text(f"    • {c}"), theme.hint),), cols))
            cancel_style = theme.menu_current if self.confirm_index == 0 else theme.menu
            confirm_style = theme.menu_current if self.confirm_index == 1 else theme.menu
            lines.append(
                (
                    Span("    "),
                    Span(f"{'› ' if self.confirm_index == 0 else '  '}[Cancel]", cancel_style),
                    Span("   "),
                    Span(f"{'› ' if self.confirm_index == 1 else '  '}[Confirm]", confirm_style),
                )
            )
            return [*lines[:max(0, room - 1)], lines[-1]]

        if self.mode == "handoff" and self.last_handoff is not None:
            h = self.last_handoff
            lines = [
                head,
                truncate_line((Span(clean_text(f"  Native handoff (non-executing): {h.operation}"), theme.heading),), cols),
                truncate_line((Span(clean_text(f"  {h.reason}"), theme.hint),), cols),
                truncate_line((Span(clean_text(f"  $ {h.command}"), theme.text),), cols),
                truncate_line(
                    (Span(clean_text("  Copied to clipboard (not executed)." if h.copied else "  Press c to copy command."), theme.ok if h.copied else theme.hint),),
                    cols,
                ),
            ]
            return lines[:room]

        lines = [head]
        style = theme.ok if self.result_status == "ok" else theme.warn
        width = max(1, cols - 4)
        for line in self.result_lines:
            for row in wrap_line((Span(clean_text(line), style),), width):
                lines.append((Span("    "), *row))
        return lines[:room]


def _typed_to_op_receipt(receipt: TypedReceipt) -> OperationReceipt:
    return OperationReceipt(
        ok=receipt.ok,
        outcome=receipt.outcome,
        operation=receipt.action,
        board=receipt.board,
        message=receipt.message,
        data={
            "task_id": receipt.task_id,
            "conflict_code": receipt.conflict_code,
            "db_committed": receipt.db_committed,
            "worker_signal": receipt.worker_signal,
        },
        refresh_required=receipt.outcome in ("unknown", "conflict", "not_found", "partial"),
    )


def open_operations_subpage(
    view: KanbanView,
    service: KanbanOperationsService,
    *,
    board: str | None = None,
    selection: Sequence[BulkTarget] = (),
) -> KanbanOperationsSubpage:
    """Open the Kanban operations subpage on ``view`` without mutating global board state."""
    target_board = board or view.board or "default"
    handler = KanbanOperationsSubpage(
        service,
        target_board,
        selection=selection,
        wake=view.wake,
    )
    view.open_subpage(handler, back_page=view.page if view.page != "subpage" else "list")
    return handler
