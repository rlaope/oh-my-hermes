"""Ticket evidence drilldown, staged triage capture, shaping forms, and guarded mutations."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from typing import Generic, TypeVar
import uuid

from ..plugin_bundle.omh.sqlite_readonly import connect_readonly
from .composer import Composer
from .history import history_path
from .kanban_actions import (
    IO_ERRORS,
    SLUG,
    TASK_ID,
    Action,
    KanbanError,
    Ticket,
    TicketRef,
)
from .kanban_guards import (
    CapabilityProbe,
    GuardedHermesClient,
    PreconditionPin,
    TypedReceipt,
    clean_cli_message,
    parse_json_stdout,
)
from .kanban_query import BoardInfo, read_board_info
from .kanban_view import ActionOption, KanbanView, SubpageHandler, default_action_options
from .keys import (
    BACKSPACE,
    CHAR,
    DOWN,
    ENTER,
    ESCAPE,
    LEFT,
    PAGE_DOWN,
    PAGE_UP,
    RIGHT,
    TAB,
    UP,
    Key,
    Paste,
)
from .markdown import clean_text
from .style import Line, Span, Style
from .theme import Theme
from .width import truncate_line

T = TypeVar("T")

DEFAULT_COMMENTS_LIMIT = 20
DEFAULT_LINKS_LIMIT = 25
DEFAULT_RUNS_LIMIT = 15
DEFAULT_ATTACHMENTS_LIMIT = 25
DEFAULT_DIAGNOSTICS_LIMIT = 20
DEFAULT_LOG_TAIL_BYTES = 8192
DEFAULT_LOG_MAX_LINES = 80
MAX_COMMENT_CHARS = 500
MAX_SUMMARY_CHARS = 240
MAX_CONTEXT_CHARS = 4000

DRILLDOWN_ACTION = Action("drilldown", "Inspect evidence", "Read-only comments, links, runs, context & attachments", "Inspect")
EDIT_ACTION = Action("edit", "Edit ticket & priority", "Update title, body or priority with preconditions", "Edit")
LINK_ACTION = Action("link", "Manage dependencies", "Link or unlink parent/child tasks", "Dependencies")
ATTACH_ACTION = Action("attach", "Manage attachments", "Attach local files or remove attachments", "Attachments")
REASONING_UNSUPPORTED = Action("set-reasoning-effort", "Set reasoning effort", "Per-task reasoning effort", "Reasoning")
RESTORE_UNSUPPORTED = Action("restore-archived", "Restore archived", "Restore an archived task", "Restore")


def _clean_env(environ: Mapping[str, str] | None) -> dict[str, str]:
    return dict(os.environ if environ is None else environ)


def _is_fenced_worker_env(environ: Mapping[str, str]) -> bool:
    return any(
        environ.get(key)
        for key in ("HERMES_KANBAN_TASK", "HERMES_DELEGATED_CHILD_CONTEXT", "HERMES_KANBAN_DB")
    )


def _resolve_root(environ: Mapping[str, str]) -> Path:
    history = history_path(environ)
    home = history.parent.expanduser() if history else Path.home() / ".hermes"
    base_home = home.parent.parent if home.parent.name == "profiles" else home
    return Path(environ.get("HERMES_KANBAN_HOME", "").strip() or base_home).expanduser().absolute()


def _line(text: str, style: Style) -> Line:
    return (Span(clean_text(text), style),)


def _clip(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[: max(0, limit - 1)].rstrip() + "…", True


@dataclass(frozen=True)
class BoundedSlice(Generic[T]):
    items: tuple[T, ...]
    total: int
    limit: int
    has_more: bool
    unavailable_reason: str = ""


@dataclass(frozen=True)
class TicketComment:
    id: int
    author: str
    body: str
    created_at: int
    truncated: bool = False


@dataclass(frozen=True)
class TicketLink:
    task_id: str
    title: str
    status: str
    assignee: str = ""


@dataclass(frozen=True)
class TicketRun:
    id: int
    profile: str
    status: str
    outcome: str
    started_at: int
    ended_at: int | None
    summary: str
    error: str


@dataclass(frozen=True)
class TicketAttachment:
    id: int
    filename: str
    content_type: str
    size: int
    uploaded_by: str
    created_at: int
    stored_path: str


@dataclass(frozen=True)
class TicketDiagnostic:
    code: str
    severity: str
    message: str
    detail: str = ""


@dataclass(frozen=True)
class BoundedLog:
    text: str
    total_bytes: int
    truncated: bool
    available: bool
    source: str = ""


@dataclass(frozen=True)
class BoundedContext:
    text: str
    total_chars: int
    truncated: bool


@dataclass(frozen=True)
class TicketSnapshot:
    ref: TicketRef
    title: str
    body: str
    status: str
    priority: int
    assignee: str
    block_kind: str | None
    claimed: bool
    claim_lock: str
    worker_pid: int | None
    current_run_id: int | None
    model_override: str
    provider_override: str
    reasoning_effort: str
    workspace_kind: str
    workspace_path: str
    branch_name: str
    project_id: str
    tenant: str
    completion_contract: str
    scheduled_until: int | None
    revision: str = ""


@dataclass(frozen=True)
class TicketEvidence:
    snapshot: TicketSnapshot
    comments: BoundedSlice[TicketComment]
    parents: BoundedSlice[TicketLink]
    children: BoundedSlice[TicketLink]
    runs: BoundedSlice[TicketRun]
    log_tail: BoundedLog
    context: BoundedContext
    diagnostics: BoundedSlice[TicketDiagnostic]
    attachments: BoundedSlice[TicketAttachment]
    pin: PreconditionPin


@dataclass(frozen=True)
class QueueAdmissionPreview:
    board: str
    mode: str
    would_status: str
    effective_assignee: str
    dispatch_enabled: bool | None
    would_dispatch: bool
    summary: str
    ok: bool = True
    outcome: str = "dry_run"
    conflict_code: str | None = None
    owner_source: str = ""
    owner_claimable: bool | None = None
    policy_status: str = ""
    policy_digest: str = ""
    idempotency_key: str = ""
    idempotent_replay: bool = False
    existing_task_id: str | None = None
    gateway_running: bool | None = None
    gateway_message: str = ""
    dispatch_eligibility_note: str = ""
    draft_title: str = ""
    draft_body: str = ""
    draft_priority: int = 0
    draft_parents: tuple[str, ...] = ()
    draft_assignee: str = ""


@dataclass(frozen=True)
class CaptureResult:
    ok: bool
    outcome: str
    board: str
    task_id: str | None
    status: str
    assignee: str
    message: str
    preview: QueueAdmissionPreview | None = None
    conflict_code: str | None = None
    idempotency_key: str = ""
    idempotent_replay: bool = False
    db_committed: bool | None = None
    receipt: TypedReceipt | None = None


class TicketEvidenceReader:
    """Bounded, read-only SQLite + log + diagnostics inspector for a Kanban ticket."""

    def __init__(
        self,
        environ: Mapping[str, str] | None = None,
        *,
        root: Path | None = None,
        guarded_client: GuardedHermesClient | None = None,
    ) -> None:
        self.environ = _clean_env(environ)
        self.root = root if root is not None else _resolve_root(self.environ)
        self.guarded_client = guarded_client

    def _board_dir(self, board: str) -> Path:
        if not SLUG.fullmatch(board):
            raise KanbanError(f"Invalid board slug: {board!r}")
        boards_root = self.root / "kanban" / "boards"
        board_dir = boards_root / board
        if board_dir.is_symlink():
            raise KanbanError("Refusing symlinked Kanban board directory.")
        return board_dir

    def _board_db(self, board: str) -> Path:
        if board == "default":
            root_db = self.root / "kanban.db"
            if root_db.is_symlink():
                raise KanbanError("Refusing symlinked Kanban database.")
            if root_db.is_file():
                return root_db
        db_path = self._board_dir(board) / "kanban.db"
        if db_path.is_symlink():
            raise KanbanError("Refusing symlinked Kanban database.")
        if not db_path.is_file():
            raise KanbanError(f"Kanban board database not found for {board!r}.")
        return db_path

    def _log_path(self, ref: TicketRef) -> Path | None:
        candidates = [
            self.root / "kanban" / "boards" / ref.board / "logs" / f"{ref.id}.log",
            self.root / "kanban" / "logs" / f"{ref.id}.log",
        ]
        for cand in candidates:
            if cand.is_symlink():
                continue
            if cand.is_file():
                return cand
        return None

    def _read_log_tail(
        self,
        ref: TicketRef,
        *,
        tail_bytes: int = DEFAULT_LOG_TAIL_BYTES,
        max_lines: int = DEFAULT_LOG_MAX_LINES,
    ) -> BoundedLog:
        path = self._log_path(ref)
        if path is None:
            return BoundedLog(text="", total_bytes=0, truncated=False, available=False)
        try:
            size = path.stat().st_size
            truncated = size > tail_bytes
            with open(path, "rb") as fh:
                if truncated:
                    fh.seek(max(0, size - tail_bytes))
                    probe = fh.tell()
                    if not fh.readline().endswith(b"\n") and fh.tell() >= size:
                        fh.seek(probe)
                raw = fh.read()
            decoded = raw.decode("utf-8", errors="replace")
            lines = decoded.splitlines()
            if len(lines) > max_lines:
                lines = lines[-max_lines:]
                truncated = True
            return BoundedLog(
                text="\n".join(lines),
                total_bytes=size,
                truncated=truncated,
                available=True,
                source=str(path),
            )
        except OSError:
            return BoundedLog(text="", total_bytes=0, truncated=False, available=False)

    def _read_diagnostics(
        self,
        ref: TicketRef,
        *,
        limit: int = DEFAULT_DIAGNOSTICS_LIMIT,
    ) -> BoundedSlice[TicketDiagnostic]:
        # Stock `hermes kanban diagnostics` may init/migrate boards; never invoke
        # it from read-only browsing. Provide an honest copy-only command hint.
        if not SLUG.fullmatch(ref.board):
            return BoundedSlice(
                items=(),
                total=0,
                limit=limit,
                has_more=False,
                unavailable_reason=f"Diagnostics unavailable: invalid board slug {ref.board!r}.",
            )
        return BoundedSlice(
            items=(),
            total=0,
            limit=limit,
            has_more=False,
            unavailable_reason=(
                "Live diagnostics are not invoked during read-only browsing (stock Hermes CLI may init/migrate). "
                f"Run manually: hermes kanban --board {ref.board} diagnostics --task {ref.id}"
            ),
        )

    def read_evidence(
        self,
        ref: TicketRef,
        *,
        comments_limit: int = DEFAULT_COMMENTS_LIMIT,
        links_limit: int = DEFAULT_LINKS_LIMIT,
        runs_limit: int = DEFAULT_RUNS_LIMIT,
        attachments_limit: int = DEFAULT_ATTACHMENTS_LIMIT,
        log_tail_bytes: int = DEFAULT_LOG_TAIL_BYTES,
        log_max_lines: int = DEFAULT_LOG_MAX_LINES,
        include_diagnostics: bool = True,
        for_write: bool = False,
    ) -> TicketEvidence:
        # Get the native pin first. A change before/during the later display
        # read must conflict at submit, not bless an older draft with a newer pin.
        pin = PreconditionPin()
        if for_write and self.guarded_client is not None:
            doc = self.guarded_client.show_snapshot(ref.board, ref.id)
            native = doc.get("snapshot") if doc is not None else None
            if isinstance(native, Mapping) and native.get("task_id") == ref.id:
                pin = PreconditionPin.from_snapshot(native)
        db_path = self._board_db(ref.board)
        conn = connect_readonly(db_path, timeout=0.25)
        try:
            conn.execute("BEGIN")
            tables = {
                str(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            cols = {
                str(r[1])
                for r in conn.execute("PRAGMA table_info(tasks)").fetchall()
            }
            select_cols = [
                "id", "title", "status",
                "body" if "body" in cols else "'' AS body",
                "priority" if "priority" in cols else "0 AS priority",
                "assignee" if "assignee" in cols else "'' AS assignee",
                "block_kind" if "block_kind" in cols else "NULL AS block_kind",
                "claim_lock" if "claim_lock" in cols else "'' AS claim_lock",
                "worker_pid" if "worker_pid" in cols else "NULL AS worker_pid",
                "current_run_id" if "current_run_id" in cols else "NULL AS current_run_id",
                "model_override" if "model_override" in cols else "'' AS model_override",
                "provider_override" if "provider_override" in cols else "'' AS provider_override",
                "reasoning_effort" if "reasoning_effort" in cols else "'' AS reasoning_effort",
                "workspace_kind" if "workspace_kind" in cols else "'scratch' AS workspace_kind",
                "workspace_path" if "workspace_path" in cols else "'' AS workspace_path",
                "branch_name" if "branch_name" in cols else "'' AS branch_name",
                "project_id" if "project_id" in cols else "'' AS project_id",
                "tenant" if "tenant" in cols else "'' AS tenant",
                "completion_contract" if "completion_contract" in cols else "'' AS completion_contract",
                "scheduled_until" if "scheduled_until" in cols else "NULL AS scheduled_until",
            ]
            row = conn.execute(
                f"SELECT {', '.join(select_cols)} FROM tasks WHERE id = ?",
                (ref.id,),
            ).fetchone()
            if row is None:
                raise KanbanError(f"Ticket {ref.id} was not found on board {ref.board!r}.")
            (
                tid, title, status, body, priority, assignee, block_kind,
                claim_lock, worker_pid, current_run_id, model_override,
                provider_override, reasoning_effort, workspace_kind, workspace_path,
                branch_name, project_id, tenant, completion_contract, scheduled_until,
            ) = row

            claimed = bool(claim_lock or worker_pid)
            snapshot = TicketSnapshot(
                ref=ref,
                title=str(title or ""),
                body=str(body or ""),
                status=str(status or ""),
                priority=int(priority or 0),
                assignee=str(assignee or ""),
                block_kind=str(block_kind) if block_kind else None,
                claimed=claimed,
                claim_lock=str(claim_lock or ""),
                worker_pid=int(worker_pid) if worker_pid is not None else None,
                current_run_id=int(current_run_id) if current_run_id is not None else None,
                model_override=str(model_override or ""),
                provider_override=str(provider_override or ""),
                reasoning_effort=str(reasoning_effort or ""),
                workspace_kind=str(workspace_kind or "scratch"),
                workspace_path=str(workspace_path or ""),
                branch_name=str(branch_name or ""),
                project_id=str(project_id or ""),
                tenant=str(tenant or ""),
                completion_contract=str(completion_contract or ""),
                scheduled_until=int(scheduled_until) if scheduled_until is not None else None,
            )

            comments = self._read_comments(conn, tables, ref.id, comments_limit)
            parents, children = self._read_links(conn, tables, ref.id, links_limit)
            runs = self._read_runs(conn, tables, ref.id, runs_limit)
            attachments = self._read_attachments(conn, tables, ref.id, attachments_limit)
            context = self._build_bounded_context(conn, tables, snapshot, comments)
        finally:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            conn.close()

        if pin.expected_revision:
            snapshot = replace(snapshot, revision=pin.expected_revision)
        log_tail = self._read_log_tail(ref, tail_bytes=log_tail_bytes, max_lines=log_max_lines)
        diagnostics = (
            self._read_diagnostics(ref)
            if include_diagnostics
            else BoundedSlice(items=(), total=0, limit=DEFAULT_DIAGNOSTICS_LIMIT, has_more=False)
        )
        return TicketEvidence(
            snapshot=snapshot,
            comments=comments,
            parents=parents,
            children=children,
            runs=runs,
            log_tail=log_tail,
            context=context,
            diagnostics=diagnostics,
            attachments=attachments,
            pin=pin,
        )

    def _read_comments(
        self, conn: sqlite3.Connection, tables: set[str], task_id: str, limit: int
    ) -> BoundedSlice[TicketComment]:
        if "task_comments" not in tables:
            return BoundedSlice((), 0, limit, False, "Comments table unavailable.")
        total = int(
            conn.execute("SELECT COUNT(*) FROM task_comments WHERE task_id = ?", (task_id,)).fetchone()[0]
        )
        rows = conn.execute(
            "SELECT id, author, body, created_at FROM task_comments "
            "WHERE task_id = ? ORDER BY id DESC LIMIT ?",
            (task_id, limit),
        ).fetchall()
        items = []
        for cid, author, cbody, created_at in rows:
            clipped, trunc = _clip(str(cbody or ""), MAX_COMMENT_CHARS)
            items.append(
                TicketComment(
                    id=int(cid),
                    author=str(author or "user"),
                    body=clipped,
                    created_at=int(created_at or 0),
                    truncated=trunc,
                )
            )
        return BoundedSlice(tuple(items), total, limit, total > limit)

    def _read_links(
        self, conn: sqlite3.Connection, tables: set[str], task_id: str, limit: int
    ) -> tuple[BoundedSlice[TicketLink], BoundedSlice[TicketLink]]:
        if "task_links" not in tables:
            empty = BoundedSlice((), 0, limit, False, "Links table unavailable.")
            return empty, empty
        p_total = int(
            conn.execute("SELECT COUNT(*) FROM task_links WHERE child_id = ?", (task_id,)).fetchone()[0]
        )
        p_rows = conn.execute(
            "SELECT l.parent_id, COALESCE(t.title, ''), COALESCE(t.status, 'unknown'), COALESCE(t.assignee, '') "
            "FROM task_links l LEFT JOIN tasks t ON t.id = l.parent_id "
            "WHERE l.child_id = ? ORDER BY l.parent_id ASC LIMIT ?",
            (task_id, limit),
        ).fetchall()
        parents = BoundedSlice(
            tuple(TicketLink(str(pid), str(t), str(s), str(a)) for pid, t, s, a in p_rows),
            p_total,
            limit,
            p_total > limit,
        )
        c_total = int(
            conn.execute("SELECT COUNT(*) FROM task_links WHERE parent_id = ?", (task_id,)).fetchone()[0]
        )
        c_rows = conn.execute(
            "SELECT l.child_id, COALESCE(t.title, ''), COALESCE(t.status, 'unknown'), COALESCE(t.assignee, '') "
            "FROM task_links l LEFT JOIN tasks t ON t.id = l.child_id "
            "WHERE l.parent_id = ? ORDER BY l.child_id ASC LIMIT ?",
            (task_id, limit),
        ).fetchall()
        children = BoundedSlice(
            tuple(TicketLink(str(cid), str(t), str(s), str(a)) for cid, t, s, a in c_rows),
            c_total,
            limit,
            c_total > limit,
        )
        return parents, children

    def _read_runs(
        self, conn: sqlite3.Connection, tables: set[str], task_id: str, limit: int
    ) -> BoundedSlice[TicketRun]:
        if "task_runs" not in tables:
            return BoundedSlice((), 0, limit, False, "Runs table unavailable.")
        total = int(
            conn.execute("SELECT COUNT(*) FROM task_runs WHERE task_id = ?", (task_id,)).fetchone()[0]
        )
        rows = conn.execute(
            "SELECT id, profile, status, outcome, started_at, ended_at, summary, error "
            "FROM task_runs WHERE task_id = ? ORDER BY id DESC LIMIT ?",
            (task_id, limit),
        ).fetchall()
        items = []
        for rid, profile, rstatus, outcome, started_at, ended_at, summary, error in rows:
            s_text, _ = _clip(str(summary or ""), MAX_SUMMARY_CHARS)
            e_text, _ = _clip(str(error or ""), MAX_SUMMARY_CHARS)
            items.append(
                TicketRun(
                    id=int(rid),
                    profile=str(profile or ""),
                    status=str(rstatus or ""),
                    outcome=str(outcome or ""),
                    started_at=int(started_at or 0),
                    ended_at=int(ended_at) if ended_at is not None else None,
                    summary=s_text,
                    error=e_text,
                )
            )
        return BoundedSlice(tuple(items), total, limit, total > limit)

    def _read_attachments(
        self, conn: sqlite3.Connection, tables: set[str], task_id: str, limit: int
    ) -> BoundedSlice[TicketAttachment]:
        if "task_attachments" not in tables:
            return BoundedSlice((), 0, limit, False, "Attachments table unavailable on this host.")
        total = int(
            conn.execute("SELECT COUNT(*) FROM task_attachments WHERE task_id = ?", (task_id,)).fetchone()[0]
        )
        rows = conn.execute(
            "SELECT id, filename, content_type, size, uploaded_by, created_at, stored_path "
            "FROM task_attachments WHERE task_id = ? ORDER BY id DESC LIMIT ?",
            (task_id, limit),
        ).fetchall()
        items = tuple(
            TicketAttachment(
                id=int(aid),
                filename=str(fname or ""),
                content_type=str(ctype or ""),
                size=int(size or 0),
                uploaded_by=str(uploaded_by or ""),
                created_at=int(created_at or 0),
                stored_path=str(stored_path or ""),
            )
            for aid, fname, ctype, size, uploaded_by, created_at, stored_path in rows
        )
        return BoundedSlice(items, total, limit, total > limit)

    def _build_bounded_context(
        self,
        conn: sqlite3.Connection,
        tables: set[str],
        snapshot: TicketSnapshot,
        comments: BoundedSlice[TicketComment],
    ) -> BoundedContext:
        parts = [
            f"Task: {snapshot.ref.id} ({snapshot.status}, priority={snapshot.priority})",
            f"Title: {snapshot.title}",
        ]
        if snapshot.assignee:
            parts.append(f"Assignee: {snapshot.assignee}")
        if snapshot.workspace_kind != "scratch" or snapshot.workspace_path:
            parts.append(
                f"Workspace: {snapshot.workspace_kind}"
                + (f" {snapshot.workspace_path}" if snapshot.workspace_path else "")
                + (f" [{snapshot.branch_name}]" if snapshot.branch_name else "")
            )
        if snapshot.body:
            parts.append(f"Body:\n{snapshot.body}")
        if "task_links" in tables:
            parent_rows = conn.execute(
                "SELECT t.id, t.title, t.status, COALESCE(t.result, '') "
                "FROM task_links l JOIN tasks t ON t.id = l.parent_id "
                "WHERE l.child_id = ? ORDER BY l.parent_id ASC LIMIT 10",
                (snapshot.ref.id,),
            ).fetchall()
            if parent_rows:
                parts.append("Parent context:")
                for pid, ptitle, pstatus, presult in parent_rows:
                    res_clip, _ = _clip(str(presult or ""), 200)
                    line = f"- {pid} [{pstatus}] {ptitle}"
                    if res_clip:
                        line += f" -> {res_clip}"
                    parts.append(line)
        if comments.items:
            parts.append("Recent comments:")
            for c in reversed(comments.items[:5]):
                parts.append(f"- {c.author}: {c.body}")
        full = "\n".join(parts)
        clipped, trunc = _clip(full, MAX_CONTEXT_CHARS)
        return BoundedContext(text=clipped, total_chars=len(full), truncated=trunc)


class TicketMutator:
    """Guarded ticket capture, queue preview, edit, priority, links, and attachments."""

    def __init__(
        self,
        guarded_client: GuardedHermesClient | None = None,
        *,
        environ: Mapping[str, str] | None = None,
        root: Path | None = None,
    ) -> None:
        self.environ = _clean_env(environ)
        self.root = root if root is not None else _resolve_root(self.environ)
        self.guarded = guarded_client or GuardedHermesClient(
            self.environ, kanban_home=str(self.root)
        )

    def probe_capabilities(self, *, force_refresh: bool = False) -> CapabilityProbe:
        return self.guarded.probe_capabilities(force_refresh=force_refresh)

    def preview_queue_admission(
        self,
        board: str,
        *,
        title: str,
        assignee: str = "",
        parents: Sequence[str] = (),
        triage: bool = False,
        board_info: BoardInfo | None = None,
    ) -> QueueAdmissionPreview:
        """Pure read-only advisory preview; never writes to SQLite or dispatches."""
        clean_title = title.strip()
        clean_parents = tuple(p.strip() for p in parents if p.strip())
        explicit_owner = assignee.strip()
        if triage:
            return QueueAdmissionPreview(
                board=board,
                mode="triage",
                would_status="triage",
                effective_assignee="",
                dispatch_enabled=None,
                would_dispatch=False,
                owner_source="none",
                summary=f"Triage capture on {board}: parks in triage without dispatch.",
                draft_title=clean_title,
                draft_parents=clean_parents,
                draft_assignee="",
            )
        would_status = "todo" if clean_parents else "ready"
        owner_source = "explicit" if explicit_owner else "hermes_default"
        owner_label = explicit_owner or "Hermes default (determined on apply)"
        return QueueAdmissionPreview(
            board=board,
            mode="queue",
            would_status=would_status,
            effective_assignee=explicit_owner,
            dispatch_enabled=None,
            would_dispatch=False,
            owner_source=owner_source,
            summary=(
                f"Advisory queue preview on {board}: expected status~{would_status}, "
                f"owner={owner_label} (no worker launched by OMH)."
            ),
            draft_title=clean_title,
            draft_parents=clean_parents,
            draft_assignee=explicit_owner,
        )

    def capture_triage(
        self,
        board: str,
        title: str,
        *,
        body: str = "",
        priority: int = 0,
        parents: Sequence[str] = (),
        idempotency_key: str | None = None,
        board_info: BoardInfo | None = None,
    ) -> CaptureResult:
        """Capture a ticket into triage without dispatch, even if board has default_assignee."""
        clean_title = title.strip()
        if not clean_title:
            return CaptureResult(
                ok=False,
                outcome="invalid_argument",
                board=board,
                task_id=None,
                status="",
                assignee="",
                message="Title is required.",
            )
        if not SLUG.fullmatch(board):
            return CaptureResult(
                ok=False,
                outcome="invalid_argument",
                board=board,
                task_id=None,
                status="",
                assignee="",
                message=f"Invalid board slug: {board!r}",
            )
        if _is_fenced_worker_env(self.environ):
            return CaptureResult(
                ok=False,
                outcome="unsupported",
                board=board,
                task_id=None,
                status="",
                assignee="",
                message="Inside a running Kanban worker; triage capture is disabled.",
            )
        preview = self.preview_queue_admission(
            board, title=clean_title, parents=parents, triage=True, board_info=board_info
        )
        probe = self.guarded.probe_capabilities()
        if not probe.supported:
            return CaptureResult(
                ok=False,
                outcome="unsupported",
                board=board,
                task_id=None,
                status="",
                assignee="",
                message=probe.reason or "Host Hermes CLI does not support guarded triage capture.",
                preview=preview,
            )
        idem = idempotency_key or f"omh-triage-{uuid.uuid4().hex[:12]}"
        args = [
            "--board", board, "create",
            "--triage",
            "--priority", str(int(priority)),
            "--idempotency-key", idem,
            "--json",
        ]
        if body.strip():
            args.append(f"--body={body}")
        for parent in parents:
            if parent.strip():
                args.append(f"--parent={parent.strip()}")
        args.extend(["--", clean_title])
        try:
            proc = self.guarded._run_raw(*args)
        except FileNotFoundError as exc:
            return CaptureResult(
                ok=False,
                outcome="unsupported",
                board=board,
                task_id=None,
                status="",
                assignee="",
                message=str(exc),
                preview=preview,
            )
        except subprocess.TimeoutExpired:
            return CaptureResult(
                ok=False,
                outcome="unknown",
                board=board,
                task_id=None,
                status="",
                assignee="",
                message="Hermes timed out during triage capture; refresh before retrying.",
                preview=preview,
            )
        except OSError as exc:
            return CaptureResult(
                ok=False,
                outcome="unknown",
                board=board,
                task_id=None,
                status="",
                assignee="",
                message=f"Failed to invoke Hermes ({exc}).",
                preview=preview,
            )
        if proc.returncode != 0:
            msg = clean_cli_message(proc.stdout, proc.stderr, fallback=f"exit code {proc.returncode}")
            return CaptureResult(
                ok=False,
                outcome="unknown",
                board=board,
                task_id=None,
                status="",
                assignee="",
                message=f"{msg} Refresh to check the result before retrying.",
                preview=preview,
            )
        try:
            payload = parse_json_stdout(proc.stdout)
        except json.JSONDecodeError:
            return CaptureResult(
                ok=False,
                outcome="unknown",
                board=board,
                task_id=None,
                status="",
                assignee="",
                message="Hermes returned invalid JSON for triage capture.",
                preview=preview,
            )
        if not isinstance(payload, Mapping):
            return CaptureResult(
                ok=False,
                outcome="unknown",
                board=board,
                task_id=None,
                status="",
                assignee="",
                message="Hermes returned malformed JSON for triage capture.",
                preview=preview,
            )
        tid = str(payload.get("id") or "")
        status = str(payload.get("status") or "")
        assignee = str(payload.get("assignee") or "")
        if status != "triage":
            return CaptureResult(
                ok=False,
                outcome="unexpected_status",
                board=board,
                task_id=tid or None,
                status=status,
                assignee=assignee,
                message=f"Expected triage status, got {status!r}.",
                preview=preview,
            )
        return CaptureResult(
            ok=True,
            outcome="applied",
            board=board,
            task_id=tid,
            status=status,
            assignee=assignee,
            message=f"Captured {tid} in triage (no dispatch).",
            preview=preview,
            idempotency_key=idem,
            db_committed=True,
        )

    @staticmethod
    def _dispatch_eligibility_note(
        *,
        would_status: str,
        effective_assignee: str,
        owner_source: str = "",
    ) -> str:
        if would_status == "todo":
            return (
                "Advisory: parent dependencies are open (expected todo). "
                "OMH does not launch a worker or verify gateway dispatch eligibility/liveness."
            )
        if owner_source == "hermes_default" or not effective_assignee:
            return (
                "Advisory: owner uses Hermes profile config default (determined on apply). "
                "OMH does not launch a worker or verify gateway dispatch eligibility/liveness."
            )
        return (
            "Advisory: creating the ticket does not launch a worker. "
            "OMH does not verify gateway dispatch eligibility or liveness."
        )

    def _board_db_optional(self, board: str) -> Path | None:
        if board == "default":
            root_db = self.root / "kanban.db"
            if root_db.is_symlink():
                return None
            if root_db.is_file():
                return root_db
            return None
        board_dir = self.root / "kanban" / "boards" / board
        if board_dir.is_symlink():
            return None
        db_path = board_dir / "kanban.db"
        if db_path.is_file() and not db_path.is_symlink():
            return db_path
        return None

    def _board_exists_for_queue(self, board: str) -> bool:
        if board == "default":
            return True
        board_dir = self.root / "kanban" / "boards" / board
        if not board_dir.is_dir() or board_dir.is_symlink():
            return False
        db_path = board_dir / "kanban.db"
        meta_path = board_dir / "board.json"
        return (db_path.is_file() and not db_path.is_symlink()) or (
            meta_path.is_file() and not meta_path.is_symlink()
        )

    def preview_queue_for_hermes(
        self,
        board: str,
        title: str,
        *,
        body: str = "",
        priority: int = 0,
        parents: Sequence[str] = (),
        assignee: str = "",
        idempotency_key: str | None = None,
    ) -> QueueAdmissionPreview:
        """Read-only OMH Queue for Hermes preview (zero writes, works on stock Hermes)."""
        clean_title = title.strip()
        if not clean_title:
            return QueueAdmissionPreview(
                board=board,
                mode="queue",
                would_status="",
                effective_assignee="",
                dispatch_enabled=None,
                would_dispatch=False,
                summary="Title is required to preview Queue for Hermes.",
                ok=False,
                outcome="invalid_argument",
                conflict_code="invalid_argument",
            )
        if not SLUG.fullmatch(board):
            return QueueAdmissionPreview(
                board=board,
                mode="queue",
                would_status="",
                effective_assignee="",
                dispatch_enabled=None,
                would_dispatch=False,
                summary=f"Invalid board slug: {board!r}",
                ok=False,
                outcome="invalid_argument",
                conflict_code="invalid_argument",
            )
        if _is_fenced_worker_env(self.environ):
            return QueueAdmissionPreview(
                board=board,
                mode="queue",
                would_status="",
                effective_assignee="",
                dispatch_enabled=None,
                would_dispatch=False,
                summary="Inside a running Kanban worker; Queue for Hermes is disabled.",
                ok=False,
                outcome="unsupported",
                conflict_code="fenced_worker",
            )
        probe = self.guarded.probe_capabilities()
        refusal = probe.refusal_reason("queue-admission")
        if refusal is not None:
            return QueueAdmissionPreview(
                board=board,
                mode="queue",
                would_status="",
                effective_assignee="",
                dispatch_enabled=None,
                would_dispatch=False,
                summary=refusal,
                ok=False,
                outcome="unsupported",
                conflict_code="unsupported",
            )
        clean_parents = tuple(p.strip() for p in parents if p.strip())
        for pid in clean_parents:
            if not TASK_ID.fullmatch(pid):
                return QueueAdmissionPreview(
                    board=board,
                    mode="queue",
                    would_status="",
                    effective_assignee="",
                    dispatch_enabled=None,
                    would_dispatch=False,
                    summary=f"Invalid parent task ID: {pid!r}",
                    ok=False,
                    outcome="invalid_argument",
                    conflict_code="invalid_argument",
                )
        idem = idempotency_key or f"omh-queue-{uuid.uuid4().hex[:12]}"
        if not self._board_exists_for_queue(board):
            return QueueAdmissionPreview(
                board=board,
                mode="queue",
                would_status="",
                effective_assignee="",
                dispatch_enabled=None,
                would_dispatch=False,
                summary=f"Board {board!r} does not exist.",
                ok=False,
                outcome="conflict",
                conflict_code="board_not_found",
                idempotency_key=idem,
            )
        info = read_board_info(self.root, board, current_slug=board)
        if info.is_archived:
            return QueueAdmissionPreview(
                board=board,
                mode="queue",
                would_status="",
                effective_assignee="",
                dispatch_enabled=info.dispatch_enabled,
                would_dispatch=False,
                summary=f"Board {board!r} is archived; cannot queue new tickets.",
                ok=False,
                outcome="conflict",
                conflict_code="board_archived",
                idempotency_key=idem,
            )

        explicit_owner = assignee.strip()
        if explicit_owner:
            eff_owner = explicit_owner
            owner_source = "explicit"
        else:
            eff_owner = ""
            owner_source = "hermes_default"

        parent_statuses: dict[str, str] = {}
        idempotent_replay = False
        existing_task_id: str | None = None
        existing_status = ""
        existing_owner = ""

        db_path = self._board_db_optional(board)
        if db_path is not None:
            try:
                conn = connect_readonly(db_path, timeout=0.25)
                try:
                    conn.execute("BEGIN")
                    tables = {
                        str(r[0])
                        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                    }
                    if "tasks" in tables:
                        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
                        if "idempotency_key" in cols:
                            dup = conn.execute(
                                "SELECT id, status, assignee FROM tasks "
                                "WHERE idempotency_key = ? AND status != 'archived' LIMIT 1",
                                (idem,),
                            ).fetchone()
                            if dup is not None:
                                idempotent_replay = True
                                existing_task_id = str(dup[0])
                                existing_status = str(dup[1] or "")
                                existing_owner = str(dup[2] or "")
                        for pid in clean_parents:
                            prow = conn.execute(
                                "SELECT status FROM tasks WHERE id = ?",
                                (pid,),
                            ).fetchone()
                            if prow is None:
                                return QueueAdmissionPreview(
                                    board=board,
                                    mode="queue",
                                    would_status="",
                                    effective_assignee=eff_owner,
                                    dispatch_enabled=info.dispatch_enabled,
                                    would_dispatch=False,
                                    summary=f"Parent task {pid} was not found on board {board!r}.",
                                    ok=False,
                                    outcome="conflict",
                                    conflict_code="missing_parent",
                                    owner_source=owner_source,
                                    idempotency_key=idem,
                                )
                            parent_statuses[pid] = str(prow[0] or "unknown")
                finally:
                    conn.close()
            except (OSError, sqlite3.Error) as exc:
                return QueueAdmissionPreview(
                    board=board,
                    mode="queue",
                    would_status="",
                    effective_assignee=eff_owner,
                    dispatch_enabled=info.dispatch_enabled,
                    would_dispatch=False,
                    summary=f"Could not read board {board!r}: {exc}",
                    ok=False,
                    outcome="unknown",
                    idempotency_key=idem,
                )
        elif clean_parents:
            return QueueAdmissionPreview(
                board=board,
                mode="queue",
                would_status="",
                effective_assignee=eff_owner,
                dispatch_enabled=info.dispatch_enabled,
                would_dispatch=False,
                summary=f"Parent task {clean_parents[0]} was not found on board {board!r}.",
                ok=False,
                outcome="conflict",
                conflict_code="missing_parent",
                owner_source=owner_source,
                idempotency_key=idem,
            )

        if idempotent_replay:
            predicted_status = existing_status or "ready"
            eff_owner = existing_owner
            owner_source = "existing"
        else:
            has_open_parent = any(st not in ("done", "archived") for st in parent_statuses.values())
            predicted_status = "todo" if has_open_parent else "ready"

        disp_enabled = None
        would_dispatch = False
        if idempotent_replay:
            policy_status = "idempotent_replay"
        elif predicted_status == "todo":
            policy_status = "advisory_parent_gated"
        elif explicit_owner:
            policy_status = "advisory_explicit_owner"
        else:
            policy_status = "advisory_hermes_default"

        digest_payload = {
            "board": board,
            "is_archived": info.is_archived,
            "effective_assignee": eff_owner,
            "owner_source": owner_source,
            "predicted_status": predicted_status,
            "parents": parent_statuses,
            "idempotent_replay": idempotent_replay,
            "existing_task_id": existing_task_id or "",
            "draft_title": clean_title,
            "draft_body": body,
            "draft_priority": int(priority),
            "draft_parents": list(clean_parents),
            "draft_assignee": explicit_owner,
        }
        policy_digest = "omh:" + hashlib.sha256(
            json.dumps(digest_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()[:16]

        note = self._dispatch_eligibility_note(
            would_status=predicted_status,
            effective_assignee=eff_owner,
            owner_source=owner_source,
        )
        owner_label = eff_owner or "Hermes default (determined on apply)"
        summary = (
            f"Advisory replay preview: existing {existing_task_id} ({predicted_status}, owner={eff_owner or '-'})."
            if idempotent_replay
            else f"Advisory preview: expected status={predicted_status!r}, owner={owner_label}."
        )
        return QueueAdmissionPreview(
            board=board,
            mode="queue",
            would_status=predicted_status,
            effective_assignee=eff_owner,
            dispatch_enabled=disp_enabled,
            would_dispatch=would_dispatch,
            summary=summary,
            ok=True,
            outcome="dry_run",
            conflict_code=None,
            owner_source=owner_source,
            owner_claimable=bool(eff_owner) if explicit_owner or idempotent_replay else None,
            policy_status=policy_status,
            policy_digest=policy_digest,
            idempotency_key=idem,
            idempotent_replay=idempotent_replay,
            existing_task_id=existing_task_id,
            gateway_running=None,
            gateway_message="",
            dispatch_eligibility_note=note,
            draft_title=clean_title,
            draft_body=body,
            draft_priority=int(priority),
            draft_parents=clean_parents,
            draft_assignee=explicit_owner,
        )

    def queue_for_hermes(
        self,
        board: str,
        title: str,
        *,
        body: str = "",
        priority: int = 0,
        parents: Sequence[str] = (),
        assignee: str = "",
        preview: QueueAdmissionPreview,
    ) -> CaptureResult:
        """Deliberate Queue for Hermes admission using stock ``hermes kanban create``."""
        clean_title = title.strip()
        if not clean_title:
            return CaptureResult(
                ok=False, outcome="invalid_argument", board=board, task_id=None,
                status="", assignee="", message="Title is required.", preview=preview, db_committed=False,
            )
        if not SLUG.fullmatch(board):
            return CaptureResult(
                ok=False, outcome="invalid_argument", board=board, task_id=None,
                status="", assignee="", message=f"Invalid board slug: {board!r}", preview=preview, db_committed=False,
            )
        if _is_fenced_worker_env(self.environ):
            return CaptureResult(
                ok=False, outcome="unsupported", board=board, task_id=None,
                status="", assignee="", message="Inside a running Kanban worker; Queue for Hermes is disabled.",
                preview=preview, db_committed=False,
            )
        if (
            not preview.ok
            or preview.board != board
            or preview.mode != "queue"
            or not preview.policy_digest
            or not preview.would_status
            or not preview.idempotency_key
        ):
            return CaptureResult(
                ok=False, outcome="invalid_argument", board=board, task_id=None,
                status="", assignee="",
                message="Valid Queue for Hermes preview with policy digest and predicted status is required.",
                preview=preview, db_committed=False,
            )
        probe = self.guarded.probe_capabilities()
        refusal = probe.refusal_reason("queue-admission")
        if refusal is not None:
            return CaptureResult(
                ok=False, outcome="unsupported", board=board, task_id=None,
                status="", assignee="", message=refusal, preview=preview, db_committed=False,
            )

        clean_parents = tuple(p.strip() for p in parents if p.strip())
        explicit_owner = assignee.strip()
        if (
            preview.draft_title != clean_title
            or preview.draft_body != body
            or preview.draft_priority != int(priority)
            or preview.draft_parents != clean_parents
            or preview.draft_assignee != explicit_owner
        ):
            return CaptureResult(
                ok=False,
                outcome="conflict",
                board=board,
                task_id=None,
                status="",
                assignee="",
                message="Draft changed since Queue for Hermes preview; refresh preview before queuing.",
                preview=preview,
                conflict_code="draft_drift",
                idempotency_key=preview.idempotency_key,
                db_committed=False,
            )

        # Re-verify read-only preview immediately before calling stock `hermes kanban create`.
        fresh = self.preview_queue_for_hermes(
            board,
            clean_title,
            body=body,
            priority=priority,
            parents=parents,
            assignee=assignee,
            idempotency_key=preview.idempotency_key,
        )
        if not fresh.ok:
            return CaptureResult(
                ok=False,
                outcome=fresh.outcome,
                board=board,
                task_id=None,
                status="",
                assignee="",
                message=fresh.summary,
                preview=fresh,
                conflict_code=fresh.conflict_code,
                idempotency_key=preview.idempotency_key,
                db_committed=False,
            )
        if (
            fresh.policy_digest != preview.policy_digest
            or fresh.would_status != preview.would_status
            or fresh.effective_assignee != preview.effective_assignee
        ):
            return CaptureResult(
                ok=False,
                outcome="conflict",
                board=board,
                task_id=None,
                status="",
                assignee="",
                message="Board policy or parent state changed since preview; refresh preview before queuing.",
                preview=fresh,
                conflict_code="policy_drift",
                idempotency_key=preview.idempotency_key,
                db_committed=False,
            )

        args = [
            "--board", board, "create",
            "--priority", str(int(priority)),
            "--idempotency-key", preview.idempotency_key,
            "--json",
        ]
        target_owner = assignee.strip() or preview.effective_assignee
        if target_owner:
            args.append(f"--assignee={target_owner}")
        if body.strip():
            args.append(f"--body={body}")
        for parent in parents:
            if parent.strip():
                args.append(f"--parent={parent.strip()}")
        args.extend(["--", clean_title])
        try:
            proc = self.guarded._run_raw(*args)
        except (PermissionError, FileNotFoundError) as exc:
            return CaptureResult(
                ok=False, outcome="unsupported", board=board, task_id=None,
                status="", assignee="", message=str(exc), preview=preview,
                idempotency_key=preview.idempotency_key, db_committed=False,
            )
        except subprocess.TimeoutExpired:
            return CaptureResult(
                ok=False, outcome="unknown", board=board, task_id=None,
                status="", assignee="",
                message="Hermes timed out during Queue for Hermes; refresh state before retrying — the write may have landed.",
                preview=preview, idempotency_key=preview.idempotency_key, db_committed=None,
            )
        except OSError as exc:
            return CaptureResult(
                ok=False, outcome="unknown", board=board, task_id=None,
                status="", assignee="",
                message=f"Could not invoke Hermes ({exc}); refresh state before retrying.",
                preview=preview, idempotency_key=preview.idempotency_key, db_committed=None,
            )

        if proc.returncode != 0:
            msg = clean_cli_message(proc.stdout, proc.stderr, fallback=f"exit code {proc.returncode}")
            return CaptureResult(
                ok=False,
                outcome="unknown",
                board=board,
                task_id=None,
                status="",
                assignee="",
                message=f"{msg} Refresh to check the result before retrying.",
                preview=preview,
                idempotency_key=preview.idempotency_key,
                db_committed=None,
            )

        try:
            parsed = parse_json_stdout(proc.stdout)
        except json.JSONDecodeError:
            return CaptureResult(
                ok=False, outcome="unknown", board=board, task_id=None,
                status="", assignee="",
                message="Hermes returned invalid JSON for Queue for Hermes; refresh before retrying.",
                preview=preview, idempotency_key=preview.idempotency_key, db_committed=None,
            )
        if not isinstance(parsed, Mapping):
            return CaptureResult(
                ok=False, outcome="unknown", board=board, task_id=None,
                status="", assignee="",
                message="Hermes returned malformed JSON for Queue for Hermes; refresh before retrying.",
                preview=preview, idempotency_key=preview.idempotency_key, db_committed=None,
            )

        task_id = str(parsed.get("id") or "").strip() or None
        status = str(parsed.get("status") or "").strip()
        assignee_out = str(parsed.get("assignee") or "").strip()
        if task_id is None or not TASK_ID.fullmatch(task_id) or not status:
            return CaptureResult(
                ok=False, outcome="unknown", board=board, task_id=task_id,
                status="", assignee="",
                message="Hermes returned an incomplete task payload; refresh before retrying.",
                preview=preview, idempotency_key=preview.idempotency_key, db_committed=None,
            )

        replay = bool(fresh.idempotent_replay and fresh.existing_task_id == task_id)
        outcome = "idempotent_replay" if replay else "applied"
        receipt = TypedReceipt(
            ok=True,
            outcome=outcome,
            action="create",
            board=board,
            task_id=task_id,
            message=f"Queued {task_id}",
            after=dict(parsed),
            db_committed=(not replay),
            comment_written=False,
        )
        discrepancies: list[str] = []
        if preview.would_status and status != preview.would_status:
            discrepancies.append(f"expected status {preview.would_status}, got {status}")
        if preview.effective_assignee and assignee_out != preview.effective_assignee:
            discrepancies.append(f"expected owner {preview.effective_assignee}, got {assignee_out or '-'}")
        discrepancy_suffix = f" [discrepancy: {'; '.join(discrepancies)}]" if discrepancies else ""

        if replay:
            msg = (
                f"Idempotent replay: {task_id} (status={status}, owner={assignee_out or '-'}; "
                f"no worker launched by OMH).{discrepancy_suffix}"
            )
        else:
            msg = (
                f"Queued {task_id} (status={status}, owner={assignee_out or '-'}; "
                f"no worker launched by OMH).{discrepancy_suffix}"
            )
        return CaptureResult(
            ok=True,
            outcome=outcome,
            board=board,
            task_id=task_id,
            status=status,
            assignee=assignee_out,
            message=msg,
            preview=preview,
            conflict_code=None,
            idempotency_key=preview.idempotency_key,
            idempotent_replay=replay,
            db_committed=(not replay),
            receipt=receipt,
        )

    def _execute_guarded(
        self, board: str, action: str, args: Sequence[str], *, task_id: str, pin: PreconditionPin,
    ) -> TypedReceipt:
        if not pin.expected_revision or not pin.expected_status:
            return TypedReceipt(
                ok=False, outcome="unsupported", action=action, board=board, task_id=task_id,
                message="Nothing was submitted: reopen the ticket to obtain a native guarded revision.",
                db_committed=False, comment_written=False,
            )
        return self.guarded.execute_guarded(board, action, args, task_id=task_id, pin=pin)

    def edit_ticket(
        self,
        board: str,
        task_id: str,
        *,
        title: str | None = None,
        body: str | None = None,
        priority: int | None = None,
        pin: PreconditionPin,
    ) -> TypedReceipt:
        if title is None and body is None and priority is None:
            return TypedReceipt(
                ok=False,
                outcome="invalid_argument",
                action="edit",
                board=board,
                task_id=task_id,
                message="Provide at least one field to edit (title, body, or priority).",
                db_committed=False,
                comment_written=False,
            )
        args: list[str] = []
        if title is not None:
            args.append(f"--title={title}")
        if body is not None:
            args.append(f"--body={body}")
        if priority is not None:
            args.extend(["--priority", str(int(priority))])
        args.extend(["--", task_id])
        return self._execute_guarded(board, "edit", args, task_id=task_id, pin=pin)

    def set_priority(
        self, board: str, task_id: str, priority: int, *, pin: PreconditionPin
    ) -> TypedReceipt:
        return self.edit_ticket(board, task_id, priority=int(priority), pin=pin)

    def link_dependency(
        self, board: str, parent_id: str, child_id: str, *, pin: PreconditionPin
    ) -> TypedReceipt:
        if not TASK_ID.fullmatch(parent_id) or not TASK_ID.fullmatch(child_id):
            return TypedReceipt(
                ok=False,
                outcome="invalid_argument",
                action="link",
                board=board,
                task_id=child_id,
                message="Both parent and child must be valid Kanban task IDs.",
                db_committed=False,
                comment_written=False,
            )
        return self._execute_guarded(
            board, "link", ["--", parent_id, child_id], task_id=child_id, pin=pin
        )

    def unlink_dependency(
        self, board: str, parent_id: str, child_id: str, *, pin: PreconditionPin
    ) -> TypedReceipt:
        if not TASK_ID.fullmatch(parent_id) or not TASK_ID.fullmatch(child_id):
            return TypedReceipt(
                ok=False,
                outcome="invalid_argument",
                action="unlink",
                board=board,
                task_id=child_id,
                message="Both parent and child must be valid Kanban task IDs.",
                db_committed=False,
                comment_written=False,
            )
        return self._execute_guarded(
            board, "unlink", ["--", parent_id, child_id], task_id=child_id, pin=pin
        )

    def attach_file(
        self,
        board: str,
        task_id: str,
        file_path: str | Path,
        *,
        name: str | None = None,
        content_type: str | None = None,
        author: str | None = None,
        pin: PreconditionPin,
    ) -> TypedReceipt:
        src = Path(file_path).expanduser()
        if not src.is_file():
            return TypedReceipt(
                ok=False,
                outcome="invalid_argument",
                action="attach",
                board=board,
                task_id=task_id,
                message=f"Attachment file does not exist: {src}",
                db_committed=False,
                comment_written=False,
            )
        args: list[str] = []
        if name:
            args.append(f"--name={name}")
        if content_type:
            args.append(f"--content-type={content_type}")
        if author:
            args.append(f"--author={author}")
        args.extend(["--", task_id, str(src)])
        return self._execute_guarded(board, "attach", args, task_id=task_id, pin=pin)

    def remove_attachment(
        self, board: str, task_id: str, attachment_id: int, *, pin: PreconditionPin
    ) -> TypedReceipt:
        att_id = int(attachment_id)
        db_path = self._board_db_optional(board)
        if db_path is None:
            return TypedReceipt(
                ok=False,
                outcome="conflict",
                action="attach-rm",
                board=board,
                task_id=task_id,
                message=f"Cannot verify attachment [{att_id}] ownership for {task_id}: board DB not found.",
                conflict_code="attachment_ownership_unverified",
                db_committed=False,
                comment_written=False,
            )
        try:
            with closing(connect_readonly(db_path, timeout=0.25)) as conn:
                conn.execute("BEGIN")
                row = conn.execute(
                    "SELECT task_id FROM task_attachments WHERE id = ?",
                    (att_id,),
                ).fetchone()
                conn.execute("ROLLBACK")
        except (sqlite3.Error, *IO_ERRORS) as exc:
            return TypedReceipt(
                ok=False,
                outcome="conflict",
                action="attach-rm",
                board=board,
                task_id=task_id,
                message=f"Cannot verify attachment [{att_id}] ownership for {task_id}: {exc}",
                conflict_code="attachment_ownership_unverified",
                db_committed=False,
                comment_written=False,
            )
        if row is None:
            return TypedReceipt(
                ok=False,
                outcome="conflict",
                action="attach-rm",
                board=board,
                task_id=task_id,
                message=f"Attachment [{att_id}] not found on {board}; refusing attach-rm.",
                conflict_code="attachment_not_found",
                db_committed=False,
                comment_written=False,
            )
        owner_task = str(row[0] or "")
        if owner_task != task_id:
            return TypedReceipt(
                ok=False,
                outcome="conflict",
                action="attach-rm",
                board=board,
                task_id=task_id,
                message=f"Attachment [{att_id}] belongs to {owner_task or '?'}, not pinned ticket {task_id}; refusing attach-rm.",
                conflict_code="attachment_ownership_mismatch",
                db_committed=False,
                comment_written=False,
            )
        return self._execute_guarded(
            board, "attach-rm", ["--", str(att_id)], task_id=task_id, pin=pin
        )


def ticket_action_options(
    ticket: Ticket,
    board_info: BoardInfo | None = None,
    *,
    probe: CapabilityProbe | None = None,
) -> tuple[ActionOption, ...]:
    """Build action options including bounded drilldown, shaping, and explicit unsupported cases."""
    options: list[ActionOption] = list(default_action_options(ticket, board_info))
    options.append(ActionOption(action=DRILLDOWN_ACTION, enabled=True, category="inspect"))

    def _guarded_opt(action: Action, op_name: str, *, category: str = "shape", confirm: bool = True) -> ActionOption:
        if probe is None:
            return ActionOption(
                action=action,
                enabled=False,
                disabled_reason="Hermes capability probe has not run; guarded writes are disabled.",
                category=category,
                confirm=confirm,
            )
        reason = probe.refusal_reason(op_name)
        if reason is not None:
            return ActionOption(
                action=action,
                enabled=False,
                disabled_reason=reason,
                category=category,
                confirm=confirm,
            )
        return ActionOption(action=action, enabled=True, category=category, confirm=confirm)

    options.append(_guarded_opt(EDIT_ACTION, "edit"))
    options.append(_guarded_opt(LINK_ACTION, "link"))
    options.append(_guarded_opt(ATTACH_ACTION, "attach"))

    if probe is not None:
        if "set-reasoning-effort" in probe.unsupported:
            options.append(
                ActionOption(
                    action=REASONING_UNSUPPORTED,
                    enabled=False,
                    disabled_reason=probe.unsupported["set-reasoning-effort"],
                    category="unsupported",
                )
            )
        if ticket.status == "archived" and "restore-archived" in probe.unsupported:
            options.append(
                ActionOption(
                    action=RESTORE_UNSUPPORTED,
                    enabled=False,
                    disabled_reason=probe.unsupported["restore-archived"],
                    category="unsupported",
                )
            )
    return tuple(options)


def render_ticket_detail(ev: TicketEvidence, cols: int, theme: Theme) -> list[Line]:
    """Render previously loaded ticket evidence without reading the board."""
    lines: list[Line] = []
    snap = ev.snapshot
    meta = f"  {snap.ref.id} · {snap.status} · prio:{snap.priority}"
    if snap.assignee:
        meta += f" · @{snap.assignee}"
    lines.append(truncate_line(_line(meta, theme.heading), cols))
    if snap.body:
        first_body = snap.body.splitlines()[0]
        lines.append(truncate_line(_line(f"  {first_body}", theme.text), cols))
    counts = (
        f"  comments:{ev.comments.total}  links:{ev.parents.total}↑/{ev.children.total}↓  "
        f"runs:{ev.runs.total}  attachments:{ev.attachments.total}"
    )
    lines.append(truncate_line(_line(counts, theme.muted), cols))
    if ev.comments.items:
        latest = ev.comments.items[0]
        lines.append(truncate_line(_line(f"  Latest ({latest.author}): {latest.body}", theme.muted), cols))
    return lines


_DRILLDOWN_TABS = (
    "overview",
    "comments",
    "links",
    "runs",
    "context",
    "diagnostics",
    "attachments",
)


class TicketDrilldownSubpage(SubpageHandler):
    """Read-only tabbed drilldown for bounded comments, links, runs/logs, context, diagnostics, attachments."""

    name = "ticket_drilldown"

    def __init__(self, evidence: TicketEvidence) -> None:
        self.evidence = evidence
        self.tab_index = 0
        self.scroll = 0

    @property
    def active_tab(self) -> str:
        return _DRILLDOWN_TABS[self.tab_index]

    def _tab_lines(self, cols: int, theme: Theme) -> list[Line]:
        snap = self.evidence.snapshot
        tab = self.active_tab
        out: list[Line] = []
        if tab == "overview":
            out.append(truncate_line(_line(f"  {snap.ref.id} · {snap.title}", theme.heading), cols))
            out.append(truncate_line(_line(
                f"  status={snap.status}  priority={snap.priority}  assignee={snap.assignee or '-'}",
                theme.text,
            ), cols))
            if snap.model_override or snap.provider_override:
                out.append(truncate_line(_line(
                    f"  model={snap.model_override or '-'}  provider={snap.provider_override or '-'}",
                    theme.muted,
                ), cols))
            if snap.body:
                for raw in snap.body.splitlines()[:20]:
                    out.append(truncate_line(_line(f"  {raw}", theme.text), cols))
        elif tab == "comments":
            c_slice = self.evidence.comments
            if c_slice.unavailable_reason:
                out.append(truncate_line(_line(f"  {c_slice.unavailable_reason}", theme.muted), cols))
            elif not c_slice.items:
                out.append(truncate_line(_line("  No comments.", theme.muted), cols))
            else:
                out.append(truncate_line(_line(
                    f"  Showing {len(c_slice.items)} of {c_slice.total} comments"
                    + (" (more available)" if c_slice.has_more else ""),
                    theme.muted,
                ), cols))
                for c in c_slice.items:
                    suffix = " [truncated]" if c.truncated else ""
                    out.append(truncate_line(_line(f"  [{c.id}] {c.author}: {c.body}{suffix}", theme.text), cols))
        elif tab == "links":
            p_slice = self.evidence.parents
            c_slice = self.evidence.children
            out.append(truncate_line(_line(f"  Parents ({len(p_slice.items)}/{p_slice.total}):", theme.heading), cols))
            for p in p_slice.items:
                out.append(truncate_line(_line(f"    ↑ {p.task_id} [{p.status}] {p.title}", theme.text), cols))
            if not p_slice.items:
                out.append(truncate_line(_line("    (none)", theme.muted), cols))
            out.append(truncate_line(_line(f"  Children ({len(c_slice.items)}/{c_slice.total}):", theme.heading), cols))
            for ch in c_slice.items:
                out.append(truncate_line(_line(f"    ↓ {ch.task_id} [{ch.status}] {ch.title}", theme.text), cols))
            if not c_slice.items:
                out.append(truncate_line(_line("    (none)", theme.muted), cols))
        elif tab == "runs":
            r_slice = self.evidence.runs
            out.append(truncate_line(_line(f"  Runs ({len(r_slice.items)}/{r_slice.total}):", theme.heading), cols))
            for r in r_slice.items:
                out.append(truncate_line(_line(
                    f"    #{r.id} {r.outcome or r.status} · {r.profile or '-'} · {r.summary or r.error}",
                    theme.text,
                ), cols))
            if not r_slice.items:
                out.append(truncate_line(_line("    (no runs)", theme.muted), cols))
            log = self.evidence.log_tail
            out.append(truncate_line(_line(
                f"  Worker log ({'available' if log.available else 'none'}"
                + (f", {log.total_bytes}B, truncated" if log.truncated else "")
                + "):",
                theme.heading,
            ), cols))
            if log.available and log.text:
                for ln in log.text.splitlines():
                    out.append(truncate_line(_line(f"    {ln}", theme.muted), cols))
        elif tab == "context":
            ctx = self.evidence.context
            out.append(truncate_line(_line(
                f"  Worker context ({ctx.total_chars} chars" + (", truncated" if ctx.truncated else "") + "):",
                theme.heading,
            ), cols))
            for ln in ctx.text.splitlines():
                out.append(truncate_line(_line(f"  {ln}", theme.text), cols))
        elif tab == "diagnostics":
            d_slice = self.evidence.diagnostics
            if d_slice.unavailable_reason:
                out.append(truncate_line(_line(f"  {d_slice.unavailable_reason}", theme.muted), cols))
            elif not d_slice.items:
                out.append(truncate_line(_line("  No active diagnostics.", theme.muted), cols))
            else:
                for d in d_slice.items:
                    out.append(truncate_line(_line(f"  [{d.severity}] {d.code}: {d.message}", theme.text), cols))
        elif tab == "attachments":
            a_slice = self.evidence.attachments
            if a_slice.unavailable_reason:
                out.append(truncate_line(_line(f"  {a_slice.unavailable_reason}", theme.muted), cols))
            elif not a_slice.items:
                out.append(truncate_line(_line("  No attachments.", theme.muted), cols))
            else:
                for a in a_slice.items:
                    out.append(truncate_line(_line(
                        f"  [{a.id}] {a.filename} ({a.size}B, {a.content_type or '-'}, by {a.uploaded_by or '-'})",
                        theme.text,
                    ), cols))
        return out

    def handle_key(self, event: Key | Paste, rows: int) -> bool:
        if isinstance(event, Paste):
            return True
        if event.name == ESCAPE:
            return False
        if event.name in (TAB, RIGHT):
            self.tab_index = (self.tab_index + 1) % len(_DRILLDOWN_TABS)
            self.scroll = 0
            return True
        if event.name == LEFT:
            self.tab_index = (self.tab_index - 1) % len(_DRILLDOWN_TABS)
            self.scroll = 0
            return True
        if event.name == CHAR and event.char in "1234567":
            self.tab_index = int(event.char) - 1
            self.scroll = 0
            return True
        if event.name in (DOWN, PAGE_DOWN):
            self.scroll += 1 if event.name == DOWN else max(1, rows - 2)
            return True
        if event.name in (UP, PAGE_UP):
            self.scroll = max(0, self.scroll - (1 if event.name == UP else max(1, rows - 2)))
            return True
        return True

    def render_lines(self, cols: int, room: int, theme: Theme) -> list[Line]:
        tabs_bar = "  " + "  ".join(
            f"[{i + 1}:{name}]" if i == self.tab_index else f"{i + 1}:{name}"
            for i, name in enumerate(_DRILLDOWN_TABS)
        )
        header = truncate_line(_line(tabs_bar, theme.heading), cols)
        body = self._tab_lines(cols, theme)
        visible_room = max(1, room - 1)
        max_scroll = max(0, len(body) - visible_room)
        if self.scroll > max_scroll:
            self.scroll = max_scroll
        return [header, *body[self.scroll : self.scroll + visible_room]]

    def hints(self) -> tuple[str, ...]:
        return ("Read-only · 1-7/Tab switch · ↑↓ scroll · Esc back",)


class TriageCaptureSubpage(SubpageHandler):
    """Staged triage capture form with separate queue preview and explicit confirmation."""

    name = "triage_capture"

    def __init__(
        self,
        board: str,
        board_info: BoardInfo | None,
        mutator: TicketMutator,
        *,
        on_created: Callable[[CaptureResult], None] | None = None,
        run_background: Callable[[str, Callable[[], object], Callable[[object], None]], None] | None = None,
    ) -> None:
        self.board = board
        self.board_info = board_info
        self.mutator = mutator
        self.on_created = on_created
        self.run_background = run_background
        self.title_composer = Composer(records_history=False)
        self.body_composer = Composer(records_history=False)
        self.priority_text = "0"
        self.field_index = 0  # 0=title, 1=body, 2=priority
        self.preview_open = False
        self.confirming = False
        self.queue_confirming = False
        self.queue_preview_loading = False
        self.queue_applying = False
        self.triage_applying = False
        self.queue_preview: QueueAdmissionPreview | None = None
        self._preview_seq = 0
        self.status_message = ""
        self.last_result: CaptureResult | None = None
        self._submit_locked = False

    def current_preview(self) -> QueueAdmissionPreview:
        return self.mutator.preview_queue_admission(
            self.board,
            title=self.title_composer.text or "(untitled)",
            triage=True,
            board_info=self.board_info,
        )

    def current_queue_preview(self) -> QueueAdmissionPreview:
        return self.mutator.preview_queue_admission(
            self.board,
            title=self.title_composer.text or "(untitled)",
            triage=False,
            board_info=self.board_info,
        )

    def _parsed_priority(self) -> int:
        try:
            return int(self.priority_text or "0")
        except ValueError:
            return 0

    def cancel_pending_preview(self) -> None:
        self._preview_seq += 1
        self.queue_preview_loading = False
        self.status_message = "Queue for Hermes preview cancelled (draft preserved)."

    def on_work_error(self, message: str, *, refresh_required: bool = False) -> None:
        was_applying = self.queue_applying or self.triage_applying
        self.queue_preview_loading = False
        self.queue_applying = False
        self.triage_applying = False
        self.queue_confirming = False
        self.confirming = False
        self.status_message = message
        if refresh_required or was_applying:
            self._submit_locked = True

    def _on_queue_preview_loaded(self, seq: int, res: object) -> None:
        if seq != self._preview_seq:
            return
        self.queue_preview_loading = False
        if not isinstance(res, QueueAdmissionPreview):
            self.status_message = "Invalid preview response."
            return
        self.queue_preview = res
        if res.ok:
            self.queue_confirming = True
            self.status_message = ""
        else:
            self.queue_confirming = False
            self.status_message = res.summary

    def _on_queue_applied(self, res: object) -> bool:
        self.queue_applying = False
        if not isinstance(res, CaptureResult):
            self.queue_confirming = False
            self._submit_locked = True
            self.status_message = "Invalid queue admission receipt."
            return True
        self.last_result = res
        self.queue_confirming = False
        self.status_message = res.message
        if res.outcome in {"unknown", "partial", "unexpected_status"}:
            self._submit_locked = True
        if res.ok:
            if self.on_created is not None:
                self.on_created(res)
            return False
        return True

    def _on_triage_applied(self, res: object) -> bool:
        self.triage_applying = False
        if not isinstance(res, CaptureResult):
            self.confirming = False
            self._submit_locked = True
            self.status_message = "Invalid triage capture receipt."
            return True
        self.last_result = res
        self.confirming = False
        self.status_message = res.message
        if res.outcome in {"unknown", "unexpected_status"}:
            self._submit_locked = True
        if res.ok:
            if self.on_created is not None:
                self.on_created(res)
            return False
        return True

    def handle_key(self, event: Key | Paste, rows: int) -> bool:
        if self._submit_locked:
            return not (isinstance(event, Key) and event.name == ESCAPE)
        if self.queue_applying or self.triage_applying or self.queue_preview_loading:
            if isinstance(event, Key) and event.name == ESCAPE and self.queue_preview_loading:
                self.cancel_pending_preview()
            return True
        if isinstance(event, Paste):
            if self.queue_confirming or self.confirming:
                return True
            if self.field_index == 0:
                self.title_composer.handle(event)
            elif self.field_index == 1:
                self.body_composer.handle(event)
            return True
        if self.queue_confirming:
            if event.name == CHAR and not event.ctrl and not event.alt and event.char.lower() == "y":
                preview = self.queue_preview
                if preview is None or not preview.ok:
                    self.queue_confirming = False
                    return True
                prio = self._parsed_priority()
                if self.run_background is not None:
                    self.queue_applying = True
                    self.status_message = "Queuing for Hermes..."
                    self.run_background(
                        "queue_apply",
                        lambda: self.mutator.queue_for_hermes(
                            self.board,
                            self.title_composer.text,
                            body=self.body_composer.text,
                            priority=prio,
                            preview=preview,
                        ),
                        lambda res: (self._on_queue_applied(res), None)[1],
                    )
                    return True
                res = self.mutator.queue_for_hermes(
                    self.board,
                    self.title_composer.text,
                    body=self.body_composer.text,
                    priority=prio,
                    preview=preview,
                )
                return self._on_queue_applied(res)
            if event.name in {ESCAPE, ENTER} or (event.name == CHAR and event.char.lower() == "n"):
                self.queue_confirming = False
                self.queue_preview = None
                self.status_message = "Queue for Hermes cancelled (draft preserved)."
                return True
            return True
        if event.name == ESCAPE:
            if self.confirming:
                self.confirming = False
                self.status_message = "Capture cancelled."
                return True
            return False
        if self.confirming:
            if event.name == ENTER:
                prio = self._parsed_priority()
                if self.run_background is not None:
                    self.triage_applying = True
                    self.status_message = "Capturing triage ticket..."
                    self.run_background(
                        "write",
                        lambda: self.mutator.capture_triage(
                            self.board,
                            self.title_composer.text,
                            body=self.body_composer.text,
                            priority=prio,
                            board_info=self.board_info,
                        ),
                        lambda res: (self._on_triage_applied(res), None)[1],
                    )
                    return True
                res = self.mutator.capture_triage(
                    self.board,
                    self.title_composer.text,
                    body=self.body_composer.text,
                    priority=prio,
                    board_info=self.board_info,
                )
                return self._on_triage_applied(res)
            return True
        if event.name == TAB:
            self.field_index = (self.field_index + 1) % 3
            return True
        if event.name == CHAR and event.char == "p" and self.field_index == 2:
            self.preview_open = not self.preview_open
            return True
        if event.name == CHAR and event.ctrl and event.char == "p":
            self.preview_open = not self.preview_open
            return True
        if event.name == CHAR and event.ctrl and event.char == "q":
            if not self.title_composer.text.strip():
                self.status_message = "Title is required to Queue for Hermes."
                return True
            self._preview_seq += 1
            seq = self._preview_seq
            prio = self._parsed_priority()
            if self.run_background is not None:
                self.queue_preview_loading = True
                self.queue_preview = None
                self.status_message = "Loading Queue for Hermes preview..."
                self.run_background(
                    "queue_preview",
                    lambda: self.mutator.preview_queue_for_hermes(
                        self.board,
                        self.title_composer.text,
                        body=self.body_composer.text,
                        priority=prio,
                    ),
                    lambda res: self._on_queue_preview_loaded(seq, res),
                )
            else:
                res = self.mutator.preview_queue_for_hermes(
                    self.board,
                    self.title_composer.text,
                    body=self.body_composer.text,
                    priority=prio,
                )
                self._on_queue_preview_loaded(seq, res)
            return True
        if event.name == ENTER:
            if not self.title_composer.text.strip():
                self.status_message = "Title is required for triage capture."
                return True
            self.confirming = True
            self.status_message = "Confirm triage capture (no dispatch)?"
            return True
        if self.field_index == 0:
            self.title_composer.handle(event)
        elif self.field_index == 1:
            self.body_composer.handle(event)
        elif self.field_index == 2:
            if event.name == BACKSPACE:
                self.priority_text = self.priority_text[:-1]
            elif event.name == CHAR and (event.char.isdigit() or (event.char == "-" and not self.priority_text)):
                self.priority_text += event.char
        return True

    def render_lines(self, cols: int, room: int, theme: Theme) -> list[Line]:
        if self.queue_confirming and self.queue_preview is not None:
            qp = self.queue_preview
            if qp.effective_assignee:
                owner_txt = f"{qp.effective_assignee} ({qp.owner_source})" if qp.owner_source else qp.effective_assignee
            elif qp.owner_source == "hermes_default":
                owner_txt = "Hermes default (determined on apply)"
            else:
                owner_txt = "(none)"
            lines: list[Line] = [
                truncate_line(_line(f"  Queue for Hermes · {self.board} (advisory admission)", theme.heading), cols),
                truncate_line(_line(f"  Title: {self.title_composer.text.strip()} · Priority: {self._parsed_priority()}", theme.text), cols),
                truncate_line(_line(f"  Predicted status: {qp.would_status or '-'} · Owner: {owner_txt}", theme.text), cols),
                truncate_line(_line(
                    f"  Policy: {qp.policy_status or '-'} · Digest: {qp.policy_digest[:16]}",
                    theme.muted,
                ), cols),
                truncate_line(_line(f"  {qp.dispatch_eligibility_note or qp.summary}", theme.muted), cols),
                truncate_line(_line("  Confirm Queue for Hermes? [y] queue · [n/Enter/Esc] cancel (default Cancel)", theme.heading), cols),
            ]
            return lines[: max(1, room)]
        lines = [
            truncate_line(_line(f"  New Triage Ticket · {self.board} (no dispatch)", theme.heading), cols),
            truncate_line(_line(
                f"  {'› ' if self.field_index == 0 else '  '}Title: {self.title_composer.text or '_'}",
                theme.text,
            ), cols),
            truncate_line(_line(
                f"  {'› ' if self.field_index == 1 else '  '}Body: {self.body_composer.text or '(optional)'}",
                theme.text,
            ), cols),
            truncate_line(_line(
                f"  {'› ' if self.field_index == 2 else '  '}Priority: {self.priority_text or '0'}",
                theme.text,
            ), cols),
        ]
        triage_prev = self.current_preview()
        lines.append(truncate_line(_line(f"  Capture: {triage_prev.summary}", theme.muted), cols))
        if self.preview_open:
            q_prev = self.current_queue_preview()
            lines.append(truncate_line(_line(f"  Queue preview: {q_prev.summary}", theme.muted), cols))
        if self.confirming:
            lines.append(truncate_line(_line("  Confirm triage capture? Enter submit · Esc cancel", theme.heading), cols))
        elif self.status_message:
            lines.append(truncate_line(_line(f"  {self.status_message}", theme.error), cols))
        return lines[: max(1, room)]

    def hints(self) -> tuple[str, ...]:
        if self._submit_locked:
            return ("Outcome uncertain · Esc back · refresh before retrying",)
        if self.queue_applying:
            return ("Queuing for Hermes...",)
        if self.triage_applying:
            return ("Capturing triage ticket...",)
        if self.queue_preview_loading:
            return ("Loading Queue for Hermes preview · Esc cancel",)
        if self.queue_confirming:
            return ("y confirm Queue for Hermes · n/Enter/Esc cancel (default Cancel)",)
        if self.confirming:
            return ("Enter confirm triage capture · Esc cancel",)
        return ("Tab next field · Ctrl+P queue preview · Ctrl+Q queue for Hermes · Enter triage capture · Esc cancel",)


class TicketEditSubpage(SubpageHandler):
    """Guarded ticket edit & priority form with explicit confirmation."""

    name = "ticket_edit"

    def __init__(
        self,
        evidence: TicketEvidence,
        mutator: TicketMutator,
        *,
        on_applied: Callable[[TypedReceipt], None] | None = None,
        run_background: Callable[[str, Callable[[], object], Callable[[object], None]], None] | None = None,
    ) -> None:
        self.evidence = evidence
        self.mutator = mutator
        self.on_applied = on_applied
        self.run_background = run_background
        self.title_composer = Composer(records_history=False)
        self.title_composer.replace(0, 0, evidence.snapshot.title)
        self.body_composer = Composer(records_history=False)
        self.body_composer.replace(0, 0, evidence.snapshot.body)
        self.priority_text = str(evidence.snapshot.priority)
        self.field_index = 0
        self.confirming = False
        self.writing = False
        self.status_message = ""
        self.last_receipt: TypedReceipt | None = None
        self._submit_locked = False

    def on_work_error(self, message: str, *, refresh_required: bool = False) -> None:
        self.writing = False
        self.confirming = False
        self.status_message = message
        if refresh_required:
            self._submit_locked = True

    def _on_edit_applied(self, receipt: object) -> bool:
        self.writing = False
        if not isinstance(receipt, TypedReceipt):
            self.confirming = False
            self._submit_locked = True
            self.status_message = "Invalid edit receipt."
            return True
        self.last_receipt = receipt
        self.confirming = False
        self._submit_locked = receipt.is_unknown or receipt.is_conflict or receipt.is_partial
        self.status_message = receipt.message
        if receipt.ok:
            if self.on_applied is not None:
                self.on_applied(receipt)
            return False
        return True

    def handle_key(self, event: Key | Paste, rows: int) -> bool:
        if self._submit_locked:
            return not (isinstance(event, Key) and event.name == ESCAPE)
        if self.writing:
            return True
        if isinstance(event, Paste):
            if self.field_index == 0:
                self.title_composer.handle(event)
            elif self.field_index == 1:
                self.body_composer.handle(event)
            return True
        if event.name == ESCAPE:
            if self.confirming:
                self.confirming = False
                self.status_message = "Edit cancelled."
                return True
            return False
        if self.confirming:
            if event.name == ENTER:
                snap = self.evidence.snapshot
                new_title = self.title_composer.text.strip()
                new_body = self.body_composer.text
                try:
                    new_prio = int(self.priority_text or "0")
                except ValueError:
                    new_prio = snap.priority
                if self.run_background is not None:
                    self.writing = True
                    self.status_message = "Applying guarded edit..."
                    self.run_background(
                        "write",
                        lambda: self.mutator.edit_ticket(
                            snap.ref.board,
                            snap.ref.id,
                            title=new_title if new_title and new_title != snap.title else None,
                            body=new_body if new_body != snap.body else None,
                            priority=new_prio if new_prio != snap.priority else None,
                            pin=self.evidence.pin,
                        ),
                        lambda rec: (self._on_edit_applied(rec), None)[1],
                    )
                    return True
                receipt = self.mutator.edit_ticket(
                    snap.ref.board,
                    snap.ref.id,
                    title=new_title if new_title and new_title != snap.title else None,
                    body=new_body if new_body != snap.body else None,
                    priority=new_prio if new_prio != snap.priority else None,
                    pin=self.evidence.pin,
                )
                return self._on_edit_applied(receipt)
            return True
        if event.name == TAB:
            self.field_index = (self.field_index + 1) % 3
            return True
        if event.name == ENTER:
            self.confirming = True
            self.status_message = "Confirm guarded edit?"
            return True
        if self.field_index == 0:
            self.title_composer.handle(event)
        elif self.field_index == 1:
            self.body_composer.handle(event)
        elif self.field_index == 2:
            if event.name == BACKSPACE:
                self.priority_text = self.priority_text[:-1]
            elif event.name == CHAR and (event.char.isdigit() or (event.char == "-" and not self.priority_text)):
                self.priority_text += event.char
        return True

    def render_lines(self, cols: int, room: int, theme: Theme) -> list[Line]:
        snap = self.evidence.snapshot
        lines: list[Line] = [
            truncate_line(_line(f"  Edit {snap.ref.id} · {snap.status}", theme.heading), cols),
            truncate_line(_line(f"  {'› ' if self.field_index == 0 else '  '}Title: {self.title_composer.text}", theme.text), cols),
            truncate_line(_line(f"  {'› ' if self.field_index == 1 else '  '}Body: {self.body_composer.text}", theme.text), cols),
            truncate_line(_line(f"  {'› ' if self.field_index == 2 else '  '}Priority: {self.priority_text}", theme.text), cols),
        ]
        if self.confirming:
            lines.append(truncate_line(_line("  Confirm guarded edit? Enter submit · Esc cancel", theme.heading), cols))
        elif self.status_message:
            lines.append(truncate_line(_line(f"  {self.status_message}", theme.error), cols))
        return lines[: max(1, room)]

    def hints(self) -> tuple[str, ...]:
        if self._submit_locked:
            return ("Esc back · reopen ticket before retrying",)
        return ("Tab field · Enter confirm edit · Esc cancel",)


class TicketLinksSubpage(SubpageHandler):
    """Guarded dependency link/unlink subpage with explicit confirmation and Esc cancellation."""

    name = "ticket_links"

    def __init__(
        self,
        evidence: TicketEvidence,
        mutator: TicketMutator,
        *,
        on_applied: Callable[[TypedReceipt], None] | None = None,
        run_background: Callable[[str, Callable[[], object], Callable[[object], None]], None] | None = None,
    ) -> None:
        self.evidence = evidence
        self.mutator = mutator
        self.on_applied = on_applied
        self.run_background = run_background
        self.parent_composer = Composer(records_history=False)
        self.selected_unlink = 0
        self.confirming: str | None = None  # "link" or "unlink"
        self.writing = False
        self.status_message = ""
        self.last_receipt: TypedReceipt | None = None
        self._submit_locked = False

    def on_work_error(self, message: str, *, refresh_required: bool = False) -> None:
        self.writing = False
        self.confirming = None
        self.status_message = message
        if refresh_required:
            self._submit_locked = True

    def _on_link_applied(self, receipt: object) -> bool:
        self.writing = False
        if not isinstance(receipt, TypedReceipt):
            self.confirming = None
            self._submit_locked = True
            self.status_message = "Invalid link receipt."
            return True
        self.last_receipt = receipt
        self.confirming = None
        self._submit_locked = receipt.is_unknown or receipt.is_conflict or receipt.is_partial
        self.status_message = receipt.message
        if receipt.ok and self.on_applied is not None:
            self.on_applied(receipt)
        return not receipt.ok

    def handle_key(self, event: Key | Paste, rows: int) -> bool:
        if self._submit_locked:
            return not (isinstance(event, Key) and event.name == ESCAPE)
        if self.writing:
            return True
        if isinstance(event, Paste):
            self.parent_composer.handle(event)
            return True
        if event.name == ESCAPE:
            if self.confirming is not None:
                self.confirming = None
                self.status_message = "Link action cancelled."
                return True
            return False
        parents = self.evidence.parents.items
        if self.confirming == "link":
            if event.name == ENTER:
                snap = self.evidence.snapshot
                pid = self.parent_composer.text.strip()
                if self.run_background is not None:
                    self.writing = True
                    self.status_message = "Linking dependency..."
                    self.run_background(
                        "write",
                        lambda: self.mutator.link_dependency(
                            snap.ref.board, pid, snap.ref.id, pin=self.evidence.pin
                        ),
                        lambda rec: (self._on_link_applied(rec), None)[1],
                    )
                    return True
                receipt = self.mutator.link_dependency(
                    snap.ref.board, pid, snap.ref.id, pin=self.evidence.pin
                )
                return self._on_link_applied(receipt)
            return True
        if self.confirming == "unlink":
            if event.name == ENTER and parents:
                snap = self.evidence.snapshot
                target = parents[self.selected_unlink]
                if self.run_background is not None:
                    self.writing = True
                    self.status_message = "Unlinking dependency..."
                    self.run_background(
                        "write",
                        lambda: self.mutator.unlink_dependency(
                            snap.ref.board, target.task_id, snap.ref.id, pin=self.evidence.pin
                        ),
                        lambda rec: (self._on_link_applied(rec), None)[1],
                    )
                    return True
                receipt = self.mutator.unlink_dependency(
                    snap.ref.board, target.task_id, snap.ref.id, pin=self.evidence.pin
                )
                return self._on_link_applied(receipt)
            return True
        if event.name == DOWN and parents:
            self.selected_unlink = (self.selected_unlink + 1) % len(parents)
            return True
        if event.name == UP and parents:
            self.selected_unlink = (self.selected_unlink - 1) % len(parents)
            return True
        if event.name == CHAR and event.char == "u" and parents and not self.parent_composer.text:
            self.confirming = "unlink"
            self.status_message = f"Confirm unlink parent {parents[self.selected_unlink].task_id}?"
            return True
        if event.name == ENTER:
            if not self.parent_composer.text.strip():
                self.status_message = "Enter a parent task ID to link."
                return True
            self.confirming = "link"
            self.status_message = f"Confirm link {self.parent_composer.text.strip()} -> {self.evidence.snapshot.ref.id}?"
            return True
        self.parent_composer.handle(event)
        return True

    def render_lines(self, cols: int, room: int, theme: Theme) -> list[Line]:
        snap = self.evidence.snapshot
        lines: list[Line] = [
            truncate_line(_line(f"  Dependencies for {snap.ref.id}", theme.heading), cols),
            truncate_line(_line(f"  Add parent ID: {self.parent_composer.text or '_'}", theme.text), cols),
        ]
        parents = self.evidence.parents.items
        for idx, p in enumerate(parents):
            prefix = "› " if idx == self.selected_unlink else "  "
            lines.append(truncate_line(_line(f"  {prefix}↑ {p.task_id} [{p.status}] {p.title}", theme.text), cols))
        if not parents:
            lines.append(truncate_line(_line("  (no parent dependencies)", theme.muted), cols))
        if self.confirming:
            lines.append(truncate_line(_line(f"  {self.status_message} Enter confirm · Esc cancel", theme.heading), cols))
        elif self.status_message:
            lines.append(truncate_line(_line(f"  {self.status_message}", theme.error), cols))
        return lines[: max(1, room)]

    def hints(self) -> tuple[str, ...]:
        if self._submit_locked:
            return ("Esc back · reopen ticket before retrying",)
        return ("Enter link parent · u unlink selected · Esc cancel",)


class TicketAttachmentsSubpage(SubpageHandler):
    """Guarded attachment add/remove subpage with explicit confirmation and Esc cancellation."""

    name = "ticket_attachments"

    def __init__(
        self,
        evidence: TicketEvidence,
        mutator: TicketMutator,
        *,
        on_applied: Callable[[TypedReceipt], None] | None = None,
        run_background: Callable[[str, Callable[[], object], Callable[[object], None]], None] | None = None,
    ) -> None:
        self.evidence = evidence
        self.mutator = mutator
        self.on_applied = on_applied
        self.run_background = run_background
        self.path_composer = Composer(records_history=False)
        self.selected_idx = 0
        self.confirming: str | None = None  # "attach" or "remove"
        self.writing = False
        self.status_message = ""
        self.last_receipt: TypedReceipt | None = None
        self._submit_locked = False

    def on_work_error(self, message: str, *, refresh_required: bool = False) -> None:
        self.writing = False
        self.confirming = None
        self.status_message = message
        if refresh_required:
            self._submit_locked = True

    def _on_attach_applied(self, receipt: object) -> bool:
        self.writing = False
        if not isinstance(receipt, TypedReceipt):
            self.confirming = None
            self._submit_locked = True
            self.status_message = "Invalid attachment receipt."
            return True
        self.last_receipt = receipt
        self.confirming = None
        self._submit_locked = receipt.is_unknown or receipt.is_conflict or receipt.is_partial
        self.status_message = receipt.message
        if receipt.ok and self.on_applied is not None:
            self.on_applied(receipt)
        return not receipt.ok

    def handle_key(self, event: Key | Paste, rows: int) -> bool:
        if self._submit_locked:
            return not (isinstance(event, Key) and event.name == ESCAPE)
        if self.writing:
            return True
        if isinstance(event, Paste):
            self.path_composer.handle(event)
            return True
        if event.name == ESCAPE:
            if self.confirming is not None:
                self.confirming = None
                self.status_message = "Attachment action cancelled."
                return True
            return False
        atts = self.evidence.attachments.items
        if self.confirming == "attach":
            if event.name == ENTER:
                snap = self.evidence.snapshot
                path_text = self.path_composer.text.strip()
                if self.run_background is not None:
                    self.writing = True
                    self.status_message = "Attaching file..."
                    self.run_background(
                        "write",
                        lambda: self.mutator.attach_file(
                            snap.ref.board, snap.ref.id, path_text, pin=self.evidence.pin
                        ),
                        lambda rec: (self._on_attach_applied(rec), None)[1],
                    )
                    return True
                receipt = self.mutator.attach_file(
                    snap.ref.board, snap.ref.id, path_text, pin=self.evidence.pin
                )
                return self._on_attach_applied(receipt)
            return True
        if self.confirming == "remove":
            if event.name == ENTER and atts:
                snap = self.evidence.snapshot
                target = atts[self.selected_idx]
                if self.run_background is not None:
                    self.writing = True
                    self.status_message = "Removing attachment..."
                    self.run_background(
                        "write",
                        lambda: self.mutator.remove_attachment(
                            snap.ref.board, snap.ref.id, target.id, pin=self.evidence.pin
                        ),
                        lambda rec: (self._on_attach_applied(rec), None)[1],
                    )
                    return True
                receipt = self.mutator.remove_attachment(
                    snap.ref.board, snap.ref.id, target.id, pin=self.evidence.pin
                )
                return self._on_attach_applied(receipt)
            return True
        if event.name == DOWN and atts:
            self.selected_idx = (self.selected_idx + 1) % len(atts)
            return True
        if event.name == UP and atts:
            self.selected_idx = (self.selected_idx - 1) % len(atts)
            return True
        if event.name == CHAR and event.char == "d" and atts and not self.path_composer.text:
            self.confirming = "remove"
            self.status_message = f"Confirm delete attachment [{atts[self.selected_idx].id}] {atts[self.selected_idx].filename}?"
            return True
        if event.name == ENTER:
            if not self.path_composer.text.strip():
                self.status_message = "Enter a local file path to attach."
                return True
            self.confirming = "attach"
            self.status_message = f"Confirm attach {self.path_composer.text.strip()}?"
            return True
        self.path_composer.handle(event)
        return True

    def render_lines(self, cols: int, room: int, theme: Theme) -> list[Line]:
        snap = self.evidence.snapshot
        lines: list[Line] = [
            truncate_line(_line(f"  Attachments for {snap.ref.id}", theme.heading), cols),
            truncate_line(_line(f"  Attach file path: {self.path_composer.text or '_'}", theme.text), cols),
        ]
        atts = self.evidence.attachments.items
        for idx, a in enumerate(atts):
            prefix = "› " if idx == self.selected_idx else "  "
            lines.append(truncate_line(_line(f"  {prefix}[{a.id}] {a.filename} ({a.size}B)", theme.text), cols))
        if not atts:
            lines.append(truncate_line(_line("  (no attachments)", theme.muted), cols))
        if self.confirming:
            lines.append(truncate_line(_line(f"  {self.status_message} Enter confirm · Esc cancel", theme.heading), cols))
        elif self.status_message:
            lines.append(truncate_line(_line(f"  {self.status_message}", theme.error), cols))
        return lines[: max(1, room)]

    def hints(self) -> tuple[str, ...]:
        if self._submit_locked:
            return ("Esc back · reopen ticket before retrying",)
        return ("Enter attach path · d delete selected · Esc cancel",)


@dataclass
class TicketIntegration:
    """Callable integration hooks connecting KanbanView with Lane D ticket evidence & shaping."""

    reader: TicketEvidenceReader
    mutator: TicketMutator

    def load_detail(self, ticket: Ticket) -> Callable[[int, Theme], list[Line]]:
        try:
            evidence = self.reader.read_evidence(ticket.ref, include_diagnostics=False)
        except (KanbanError, *IO_ERRORS) as exc:
            message = f"  Evidence unavailable: {exc}"
            return lambda cols, theme: [truncate_line(_line(message, theme.error), cols)]
        return lambda cols, theme: render_ticket_detail(evidence, cols, theme)

    def action_provider(
        self, ticket: Ticket, board_info: BoardInfo | None = None
    ) -> tuple[ActionOption, ...]:
        probe = self.mutator.probe_capabilities()
        return ticket_action_options(ticket, board_info, probe=probe)

    def on_create(self, view: KanbanView) -> None:
        board = view.board or view.client.board()

        def on_created(res: CaptureResult) -> None:
            view.message = res.message
            view.close_subpage()
            view.request_refresh()

        handler = TriageCaptureSubpage(
            board,
            view.board_info,
            self.mutator,
            on_created=on_created,
            run_background=view.run_subpage_work,
        )
        view.open_subpage(handler, back_page="list")

    def open_action(self, view: KanbanView, ref: TicketRef, key: str) -> bool:
        if key == "drilldown":
            view.load_subpage(lambda: TicketDrilldownSubpage(self.reader.read_evidence(ref)))
            return True
        editor = {"edit": TicketEditSubpage, "link": TicketLinksSubpage, "attach": TicketAttachmentsSubpage}.get(key)
        if editor is None:
            return False

        def on_applied(rec: TypedReceipt) -> None:
            view.message = rec.message
            view.close_subpage()
            view.request_refresh()

        def load() -> SubpageHandler:
            evidence = self.reader.read_evidence(ref, for_write=True, include_diagnostics=False)
            return editor(
                evidence,
                self.mutator,
                on_applied=on_applied,
                run_background=view.run_subpage_work,
            )

        view.load_subpage(load)
        return True


def create_ticket_integration(
    environ: Mapping[str, str] | None = None,
    *,
    root: Path | None = None,
    guarded_client: GuardedHermesClient | None = None,
) -> TicketIntegration:
    env = _clean_env(environ)
    resolved_root = root if root is not None else _resolve_root(env)
    g_client = guarded_client or GuardedHermesClient(env, kanban_home=str(resolved_root))
    reader = TicketEvidenceReader(env, root=resolved_root, guarded_client=g_client)
    mutator = TicketMutator(g_client, environ=env, root=resolved_root)
    return TicketIntegration(reader=reader, mutator=mutator)
