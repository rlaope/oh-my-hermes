"""Board-pinned operator actions; all local I/O runs off the UI thread."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
from typing import Any

from ..plugin_bundle.omh.kanban_board_reader import (
    _evaluate_verification_event,
    _run_head_sha,
    _verification_expected_target,
)
from ..plugin_bundle.omh.kanban_receipt_store import (
    load_lifecycle_receipt,
    load_lifecycle_recorded_head_sha,
)
from ..plugin_bundle.omh.sqlite_readonly import connect_readonly
from .bot_board import _no_connection_open, board_homes
from .history import history_path
from .kanban_query import (
    AllBoardsNeedsYouResult,
    BoardInfo,
    BoardQuery,
    DEFAULT_PER_BOARD_NEEDS_LIMIT,
    PageResult,
    count_needs_you_sqlite,
    discover_boards,
    extract_block_reason,
    format_age,
    load_block_reasons_sqlite,
    parse_timestamp,
    query_all_boards_needs_you,
    query_board_sqlite,
    read_board_info,
    row_summary_text,
)

SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
TASK_ID = re.compile(r"t(?:_[0-9a-f]{8}|-[0-9]{4,8})\Z")
HUMAN_BLOCKS = (None, "", "needs_input", "capability")
BOARD_LIMIT = 500
INPUT_LIMIT = 4000
TITLE_LIMIT = 200
BODY_LIMIT = 16000
IDEMPOTENCY_KEY_LIMIT = 200
WORKER_FENCE_VARS = (
    "HERMES_KANBAN_TASK",
    "HERMES_DELEGATED_CHILD_CONTEXT",
    "HERMES_KANBAN_DB",
    "HERMES_CRON_SESSION",
    "_HERMES_CRON_WORKER_BOOT",
)
GATEWAY_MARKERS = ("_HERMES_GATEWAY", "HERMES_GATEWAY", "HERMES_GATEWAY_MODE")


IO_ERRORS = (OSError, sqlite3.Error, subprocess.SubprocessError)


class KanbanError(ValueError):
    pass


class UnanchoredBoard(KanbanError):
    """The board has no project and no default_workdir, so it can hold no worktree ticket."""


class RefreshRequired(KanbanError):
    """The snapshot is stale or the outcome cannot safely be retried."""


@dataclass(frozen=True)
class TicketRef:
    board: str
    id: str

    def __post_init__(self) -> None:
        if not SLUG.fullmatch(self.board) or not TASK_ID.fullmatch(self.id):
            raise KanbanError("Hermes did not supply a full board and ticket ID.")


@dataclass(frozen=True)
class Ticket:
    ref: TicketRef
    title: str
    status: str
    assignee: str = ""
    block_kind: str | None = None
    claimed: bool = False
    checkpoint: tuple = ()
    detail: str = ""
    updates: tuple[str, ...] = ()
    model: str = ""
    provider: str = ""
    profiles: tuple[str, ...] = ()
    verification_status: str = ""
    verified_commit_sha: str = ""
    created_at: float | None = None
    updated_at: float | None = None
    scheduled_until: float | None = None
    age: str = ""
    summary: str = ""

    @property
    def needs_you(self) -> bool:
        return not self.claimed and self.status == "blocked" and self.block_kind in HUMAN_BLOCKS


@dataclass(frozen=True)
class Action:
    key: str
    label: str
    hint: str
    field: str


COMMENT = Action("comment", "Add comment", "Leave a note without changing status.", "Comment")
UNBLOCK = Action("unblock", "Reply & unblock", "Post your reply and return this ticket to Hermes' queue.", "Reply")
SEND_BACK = Action("send_back", "Send back", "Return the ticket to its implementer for changes.", "What needs to change?")
ASSIGN = Action("assign", "Assign bot", "Hermes may pick up a ready ticket once it has an owner.", "Local profile name")
MODEL = Action("model", "Set next-run model", "Enter a model ID, provider::model, or none to reset.", "Model override")


def actions(ticket: Ticket) -> tuple[Action, ...]:
    if ticket.claimed or ticket.status in ("running", "archived"):
        return ()
    if ticket.status == "review":
        return (SEND_BACK, COMMENT)
    if ticket.needs_you:
        return (UNBLOCK, COMMENT)
    if ticket.status == "ready":
        assign = replace(ASSIGN, label="Reassign bot") if ticket.assignee else ASSIGN
        return (assign, MODEL, COMMENT)
    return (COMMENT,)


class KanbanClient:
    def __init__(self, environ: Mapping[str, str]) -> None:
        history = history_path(environ)
        home = history.parent.expanduser() if history else Path.home() / ".hermes"
        self.home = home.parent.parent if home.parent.name == "profiles" else home
        self.root = Path(environ.get("HERMES_KANBAN_HOME", "").strip() or self.home).expanduser().absolute()
        raw_omh_home = environ.get("OMH_HOME", "").strip()
        self.omh_home = Path(raw_omh_home).expanduser().absolute() if raw_omh_home else (Path.home() / ".omh")
        self.env = dict(environ)
        self.path = environ.get("PATH")
        # Do not turn a fenced worker environment into an operator environment.
        self.fenced = any(environ.get(key) for key in WORKER_FENCE_VARS)

    def board(self, *, for_create: bool = False) -> str:
        """Browsing can fall back to default. An autonomous task must never move to another board."""
        if self.fenced:
            raise KanbanError("Kanban is unavailable in a fenced worker environment.")
        current = self.root / "kanban" / "current"
        saved = ""
        if for_create and current.is_symlink():
            raise KanbanError("Check the Kanban board selection. No task queued.")
        if current.is_file() and not current.is_symlink():
            try:
                with current.open(encoding="utf-8-sig") as stream:
                    saved = stream.read(129)
            except (OSError, UnicodeError):
                if for_create:
                    raise KanbanError("Cannot read the Kanban board selection. No task queued.") from None
            if for_create and len(saved) > 128:
                raise KanbanError("Check the Kanban board selection. No task queued.")
        for candidate in (self.env.get("HERMES_KANBAN_BOARD", ""), saved):
            slug = candidate.strip().lower()
            if SLUG.fullmatch(slug):
                path = self._path(slug)
                markers = (path, path.with_name("board.json"))
                if slug == "default" or (not path.parent.is_symlink() and any(
                    p.is_file() and not p.is_symlink() for p in markers
                )):
                    return slug
            if for_create and slug:
                raise KanbanError("The configured Kanban board is unavailable. No task queued.")
        return "default"

    def ticket_board(self) -> str | None:
        """The current board a new ticket may go to, or None when there is no usable one."""
        try:
            board = self.board(for_create=True)
            if self.board_info(board).is_archived:
                return None
            try:
                self.validate_worktree_board_and_project(board)
            except UnanchoredBoard:
                pass  # a plain triage ticket needs no repository
            return board
        except (RuntimeError, ValueError, *IO_ERRORS):
            # A malformed or unexpandable project path must not hide unrelated Signals.
            return None

    def _path(self, board: str) -> Path:
        if not SLUG.fullmatch(board):
            raise KanbanError("Invalid board name.")
        directory = self.root if board == "default" else self.root / "kanban" / "boards" / board
        return directory / "kanban.db"

    def _read(self, board: str, ticket_id: str | None = None, *, details: bool = False) -> list[Ticket]:
        if self.fenced:
            raise KanbanError("Kanban is unavailable in a fenced worker environment.")
        path = self._path(board)
        if path.is_symlink() or path.parent.is_symlink():
            raise KanbanError("This board's database is a symlink.")
        if not path.is_file():
            return []
        db = connect_readonly(path, timeout=0.25, immutable=_no_connection_open(path))
        try:
            db.row_factory = sqlite3.Row
            # A single read snapshot binds ticket state and displayed context
            # to the checkpoint. This is not a lock held across an action.
            db.execute("BEGIN")
            columns = {row[1] for row in db.execute("PRAGMA table_info(tasks)")}
            required = {"block_kind", "claim_lock", "worker_pid", "current_run_id", "model_override", "provider_override"}
            if not required <= columns:
                raise KanbanError("This Hermes version does not expose the Kanban state needed here.")
            has_body = "body" in columns
            has_created_at = "created_at" in columns
            has_updated_at = "updated_at" in columns
            has_scheduled = "scheduled_until" in columns
            body_col = "substr(body,1,1000) AS body" if has_body else "NULL AS body"
            created_col = "created_at" if has_created_at else "NULL AS created_at"
            updated_col = "updated_at" if has_updated_at else "NULL AS updated_at"
            scheduled_col = "scheduled_until" if has_scheduled else "NULL AS scheduled_until"
            select_cols = (
                "id,title,status,assignee,block_kind,claim_lock,worker_pid,current_run_id,"
                f"model_override,provider_override,{body_col},{created_col},{updated_col},{scheduled_col}"
            )
            if ticket_id is None:
                rows = db.execute(
                    f"SELECT {select_cols} "
                    "FROM tasks WHERE status != 'archived' ORDER BY "
                    "CASE WHEN status = 'blocked' AND COALESCE(block_kind,'') IN ('','needs_input','capability') "
                    "THEN 0 WHEN status = 'review' THEN 1 ELSE 2 END, priority DESC, created_at DESC, id LIMIT ?",
                    (BOARD_LIMIT + 1,),
                ).fetchall()
            else:
                rows = db.execute(
                    f"SELECT {select_cols} FROM tasks WHERE id = ?", (ticket_id,),
                ).fetchall()
            tables = {
                row[0]
                for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            }
            has_runs = "task_runs" in tables
            has_events = "task_events" in tables
            # A board readable before previews were added must still list on older schemas.
            if details and ticket_id is None:
                details = (
                    has_runs and has_events and "task_comments" in tables
                    and {"body", "result", "last_failure_error"} <= columns
                    and {"id", "task_id", "summary", "started_at", "ended_at"}
                    <= {col[1] for col in db.execute("PRAGMA table_info(task_runs)")}
                    and {"id", "task_id", "author", "body", "created_at"}
                    <= {col[1] for col in db.execute("PRAGMA table_info(task_comments)")}
                )
            blocked_ids = [
                row["id"] for row in rows
                if row["status"] == "blocked" and TASK_ID.fullmatch(row["id"])
            ]
            block_reasons = load_block_reasons_sqlite(db, blocked_ids) if (has_events and blocked_ids) else {}
            tickets = []
            for row in rows:
                if not TASK_ID.fullmatch(row["id"]):
                    continue
                # Event IDs also distinguish a task that left and re-entered a
                # status before submit. They are not a compare-and-swap token.
                event = db.execute("SELECT MAX(id) FROM task_events WHERE task_id = ?", (row["id"],)).fetchone()[0] if (ticket_id and has_events) else None
                verification_status, verified_commit_sha = self._verification(
                    db,
                    row["id"],
                    has_runs=has_runs,
                    has_events=has_events,
                    board=board,
                    omh_home=self.omh_home,
                )
                created_ts = parse_timestamp(row["created_at"])
                updated_ts = parse_timestamp(row["updated_at"])
                scheduled_ts = parse_timestamp(row["scheduled_until"])
                age = format_age(updated_ts if updated_ts is not None else created_ts)
                reason = block_reasons.get(row["id"], "") if row["status"] == "blocked" else ""
                summary = row_summary_text(reason, row["body"])
                checkpoint = (
                    row["title"], row["status"], row["assignee"], row["block_kind"],
                    row["claim_lock"], row["worker_pid"], row["current_run_id"],
                    row["model_override"], row["provider_override"], event,
                )
                ticket = Ticket(
                    TicketRef(board, row["id"]), row["title"], row["status"], row["assignee"] or "",
                    row["block_kind"], bool(row["claim_lock"] or row["worker_pid"] or row["current_run_id"]),
                    checkpoint, model=row["model_override"] or "", provider=row["provider_override"] or "",
                    verification_status=verification_status, verified_commit_sha=verified_commit_sha,
                    created_at=created_ts, updated_at=updated_ts, scheduled_until=scheduled_ts,
                    age=age, summary=summary,
                )
                tickets.append(self._details(db, ticket) if details else ticket)
            return tickets
        finally:
            db.close()

    @staticmethod
    def _verification(
        db: sqlite3.Connection,
        task_id: str,
        *,
        has_runs: bool,
        has_events: bool,
        board: str = "default",
        omh_home: Path | None = None,
    ) -> tuple[str, str]:
        ledger_receipt = load_lifecycle_receipt(omh_home, board=board, task_id=task_id) if omh_home else None
        payload: object = ledger_receipt
        if payload is None:
            if not has_events:
                return ("none", "")
            ev_row = db.execute(
                "SELECT payload FROM task_events WHERE task_id = ? AND kind = 'verification_receipt' ORDER BY id DESC LIMIT 1",
                (task_id,),
            ).fetchone()
            if not ev_row or not ev_row[0]:
                return ("none", "")
            try:
                payload = json.loads(ev_row[0]) if isinstance(ev_row[0], str) else ev_row[0]
            except (ValueError, RecursionError):
                payload = {"raw": ev_row[0]}
        expected_run_id: int | None = None
        expected_head_sha = ""
        if has_runs:
            run_row = db.execute(
                "SELECT id, metadata FROM task_runs WHERE task_id = ? ORDER BY COALESCE(started_at, 0) DESC, id DESC LIMIT 1",
                (task_id,),
            ).fetchone()
            if run_row:
                raw_run_id = run_row[0]
                run_metadata = run_row[1]
                review_req_run_id: int | None = None
                review_req_head_sha = ""
                claimed_source_status: dict[int, str] = {}
                if has_events:
                    event_cols = {
                        str(col[1]) for col in db.execute("PRAGMA table_info(task_events)").fetchall()
                    }
                    if "run_id" in event_cols:
                        req_row = db.execute(
                            "SELECT run_id FROM task_events WHERE task_id = ? AND kind = 'review_requested' "
                            "AND run_id IS NOT NULL ORDER BY id DESC LIMIT 1",
                            (task_id,),
                        ).fetchone()
                        if req_row and isinstance(req_row[0], int) and not isinstance(req_row[0], bool):
                            review_req_run_id = req_row[0]
                            req_run_row = db.execute(
                                "SELECT metadata FROM task_runs WHERE id = ?",
                                (review_req_run_id,),
                            ).fetchone()
                            if req_run_row:
                                review_req_head_sha = _run_head_sha(req_run_row[0])
                        if isinstance(raw_run_id, int) and not isinstance(raw_run_id, bool):
                            claim_row = db.execute(
                                "SELECT payload FROM task_events WHERE task_id = ? AND kind = 'claimed' "
                                "AND run_id = ? ORDER BY id DESC LIMIT 1",
                                (task_id, raw_run_id),
                            ).fetchone()
                            if claim_row and isinstance(claim_row[0], str) and claim_row[0].strip():
                                try:
                                    claim_payload = json.loads(claim_row[0])
                                except (ValueError, RecursionError):
                                    claim_payload = None
                                if isinstance(claim_payload, dict) and claim_payload.get("source_status") == "review":
                                    claimed_source_status[raw_run_id] = "review"
                expected_run_id, expected_head_sha = _verification_expected_target(
                    {
                        "run_id": raw_run_id,
                        "run_metadata": run_metadata,
                        "review_requested_run_id": review_req_run_id,
                        "review_requested_head_sha": review_req_head_sha,
                        "claimed_source_status": claimed_source_status,
                    }
                )
        if not expected_head_sha and omh_home:
            expected_head_sha = load_lifecycle_recorded_head_sha(
                omh_home, board=board, task_id=task_id, run_id=expected_run_id
            )
        return _evaluate_verification_event(
            payload,
            expected_run_id=expected_run_id,
            expected_task_id=task_id,
            expected_head_sha=expected_head_sha,
        )

    @staticmethod
    def _details(db: sqlite3.Connection, ticket: Ticket) -> Ticket:
        args = (ticket.ref.id,)
        body, result, failure = db.execute(
            "SELECT substr(body,1,6000), substr(result,1,6000), substr(last_failure_error,1,6000) "
            "FROM tasks WHERE id = ?", args,
        ).fetchone()
        latest = db.execute(
            "SELECT substr(summary,1,6000) FROM task_runs WHERE task_id = ? AND COALESCE(summary,'') != '' "
            "ORDER BY COALESCE(ended_at,started_at) DESC, id DESC LIMIT 1", args,
        ).fetchone()
        reason = None
        if ticket.status == "blocked":
            block = db.execute(
                "SELECT payload FROM task_events WHERE task_id = ? AND kind = 'blocked' ORDER BY id DESC LIMIT 1",
                args,
            ).fetchone()
            if block and block[0]:
                reason = extract_block_reason(block[0], max_chars=6000) or None
        comments = db.execute(
            "SELECT substr(author,1,80), substr(body,1,600) FROM task_comments WHERE task_id = ? "
            "ORDER BY created_at DESC, id DESC LIMIT 3", args,
        ).fetchall()
        updates = tuple(f"{author}: {text}" for author, text in reversed(comments))
        text = reason or (latest[0] if latest else None) or result or failure or body or ""
        return replace(ticket, detail=text, updates=updates)

    def list(self, board: str, *, details: bool = False) -> list[Ticket]:
        return self._read(board, details=details)

    def needs_you_count(self, board: str | None = None) -> int | None:
        if self.fenced:
            return None
        try:
            target = self.board() if board is None else board
            path = self._path(target)
        except KanbanError:
            return None
        try:
            if path.is_symlink() or path.parent.is_symlink():
                return None
            if not path.exists():
                if target == "default":
                    return None if self.root.is_file() else 0
                meta = path.with_name("board.json")
                if meta.is_file() and not meta.is_symlink():
                    return 0
                return None
            if not path.is_file():
                return None
        except OSError:
            return None
        db: sqlite3.Connection | None = None
        try:
            db = connect_readonly(path, timeout=0.1, immutable=_no_connection_open(path))
            return count_needs_you_sqlite(db, TASK_ID)
        except (OSError, sqlite3.Error):
            return None
        finally:
            if db is not None:
                db.close()

    def all_boards_needs_you(
        self,
        *,
        per_board_limit: int = DEFAULT_PER_BOARD_NEEDS_LIMIT,
        now: float | None = None,
    ) -> AllBoardsNeedsYouResult:
        if self.fenced:
            raise KanbanError("Kanban is unavailable in a fenced worker environment.")
        return query_all_boards_needs_you(
            self.boards(),
            lambda path: connect_readonly(path, timeout=0.25, immutable=_no_connection_open(path)),
            TASK_ID,
            Ticket,
            TicketRef,
            per_board_limit=per_board_limit,
            now=now,
        )

    def boards(self) -> list[BoardInfo]:
        if self.fenced:
            raise KanbanError("Kanban is unavailable in a fenced worker environment.")
        return discover_boards(self.root, self.board(), SLUG)

    def board_info(self, board: str) -> BoardInfo:
        if self.fenced:
            raise KanbanError("Kanban is unavailable in a fenced worker environment.")
        if not SLUG.fullmatch(board):
            raise KanbanError("Invalid board name.")
        return read_board_info(self.root, board, self.board())

    def query(self, q: BoardQuery) -> PageResult:
        if self.fenced:
            raise KanbanError("Kanban is unavailable in a fenced worker environment.")
        path = self._path(q.board)
        if path.is_symlink() or path.parent.is_symlink():
            raise KanbanError("This board's database is a symlink.")
        info = read_board_info(self.root, q.board, self.board())
        if not path.is_file():
            return PageResult(
                board=q.board, board_info=info, tickets=[],
                total_matching=0, board_total=0, needs_you_count=0, archive_count=0,
                next_cursor=None, has_more=False, exact_totals=True, generation=q.generation,
            )
        db = connect_readonly(path, timeout=0.25, immutable=_no_connection_open(path))
        try:
            try:
                page = query_board_sqlite(db, q, info, TASK_ID, Ticket, TicketRef)
            except ValueError as error:
                raise KanbanError(str(error)) from None
            # The workspace list shows the same verification badge as the row actions (`_read`).
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            tickets = [
                replace(ticket, **dict(zip(("verification_status", "verified_commit_sha"), self._verification(
                    db, ticket.ref.id, has_runs="task_runs" in tables, has_events="task_events" in tables,
                    board=q.board, omh_home=self.omh_home,
                ))))
                for ticket in page.tickets
            ]
            return replace(page, tickets=tickets)
        finally:
            db.close()

    def state(self, ref: TicketRef) -> Ticket:
        rows = self._read(ref.board, ref.id)
        if not rows:
            raise KanbanError("This ticket is no longer on the selected board.")
        return rows[0]

    def _run(self, ref: TicketRef, *args: str) -> str:
        binary = shutil.which("hermes", path=self.path)
        if not binary:
            raise KanbanError("Hermes was not found on PATH.")
        result = subprocess.run(
            [binary, "kanban", "--board", ref.board, *args],
            # Pin the very same root as the read; the CLI may otherwise resolve
            # an implicit root differently after loading a profile.
            env={**self.env, "HERMES_KANBAN_HOME": str(self.root)},
            stdin=subprocess.DEVNULL, capture_output=True,
            encoding="utf-8", errors="replace", timeout=30, check=False,
        )
        if result.returncode:
            error = result.stderr.strip().splitlines()
            raise KanbanError(error[-1][:250] if error else "Hermes refused the request.")
        return result.stdout

    def persistent_task_status(self, profile: str, reference: str) -> str:
        from ..plugin_bundle.omh import persistent_background

        if self.fenced or not self.env.get("HERMES_HOME"):
            return "Persistent status needs a local Hermes profile."
        home = Path(self.env["HERMES_HOME"]).expanduser()
        owner = home.name if home.parent.name == "profiles" else "default"
        if len(reference.split()) == 1:
            try:
                reference = f"{reference} {self.board(for_create=True)}"
            except KanbanError:
                return "Check the selected Kanban board or specify its name after the task ID."
        return persistent_background.task_status(home, profile or owner, reference, board_root=self.root)

    def create_persistent_task(self, profile: str, session: str, objective: str) -> str:
        """Submit just the explicitly requested objective to the current board. Never start a worker."""
        from ..plugin_bundle.omh import persistent_background

        if self.fenced or self.env.get("HERMES_KANBAN_RUN_ID") or self.env.get("OMH_ISOLATED_HERMES_DEPTH", "0") != "0":
            return "A delegated worker cannot start a persistent background task."
        if not self.env.get("HERMES_HOME"):
            return "Background work needs the current Hermes home."
        home = Path(self.env["HERMES_HOME"]).expanduser()
        owner = home.name if home.parent.name == "profiles" else "default"
        if profile and profile != owner:
            return "The session profile does not match this Hermes home. No task queued."
        try:
            board = self.board(for_create=True)
            args, body = persistent_background.prepare(home, owner, session, objective, board=board)
        except ValueError as error:
            return str(error)
        info = read_board_info(self.root, board, board)
        if info.is_archived or info.dispatch_enabled is False or info.path.is_symlink():
            return "The selected Kanban board is unavailable for dispatch. No task queued."
        binary = shutil.which("hermes", path=self.path)
        if not binary:
            return "Hermes was not found on PATH. No task queued."
        env = {k: v for k, v in self.env.items() if k not in GATEWAY_MARKERS}
        # Explicit -p, even for default, prevents a sticky active_profile redirect.
        env["HERMES_HOME"] = str(self.home)
        env["HERMES_KANBAN_HOME"] = str(self.root)
        env["HERMES_DISABLE_LAZY_INSTALLS"] = "1"  # submitting a local card must not bootstrap optional plugins
        try:
            result = subprocess.run(
                [binary, "-p", owner, "kanban", "--board", board, *args],
                env=env, input=body, capture_output=True, encoding="utf-8", errors="replace",
                timeout=30, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return persistent_background.describe("", None, profile=owner, board=board)
        return persistent_background.describe(result.stdout, result.returncode, profile=owner, board=board)

    def profiles(self) -> tuple[str, ...]:
        _, homes = board_homes({**self.env, "HERMES_HOME": str(self.home)})
        return tuple(name for name, _ in homes if name != "none" and SLUG.fullmatch(name))

    def show(self, ref: TicketRef) -> Ticket:
        rows = self._read(ref.board, ref.id, details=True)
        if not rows:
            raise KanbanError("This ticket is no longer on the selected board.")
        ticket = rows[0]
        return replace(ticket, profiles=self.profiles()) if ticket.status == "ready" and not ticket.claimed else ticket

    def apply(self, shown: Ticket, action: Action, text: str) -> Ticket:
        ref = shown.ref
        try:
            current = self.state(ref)
        except (OSError, sqlite3.Error, KanbanError) as error:
            raise RefreshRequired(f"Nothing was submitted. Could not verify the ticket: {error}") from None
        if current.checkpoint != shown.checkpoint or action not in actions(current):
            raise RefreshRequired("Ticket changed. Nothing was submitted. Reopen actions to see its new state.")
        value = text.strip()
        if not value or len(value) > INPUT_LIMIT or "\x00" in value:
            raise KanbanError(f"Enter {action.field.lower()} (1–{INPUT_LIMIT} characters).")
        if action == COMMENT:
            argv = ("comment", ref.id, "--author", "operator", "--", value)
        elif action == UNBLOCK:
            argv = ("unblock", "--reason=" + value, ref.id)
        elif action == SEND_BACK:
            argv = ("reopen-review", "--reason=" + value, ref.id)
        elif action.key == ASSIGN.key:
            if value == current.assignee:
                raise KanbanError(f"This ticket is already assigned to {value}.")
            if value not in self.profiles():
                raise KanbanError("Enter the name of an installed local Hermes profile.")
            argv = ("assign", ref.id, value)
        elif action == MODEL:
            # Colons occur in ordinary model IDs (for example, vendor/model:free).
            provider, delim, model = value.partition("::")
            if not delim:
                model, provider = provider, ""
            if (not model or len(value) > 200 or model.startswith("-") or any(ch.isspace() for ch in value)
                    or (delim and (not SLUG.fullmatch(provider) or model.lower() in {"none", "null"}))):
                raise KanbanError("Enter a model ID, provider::model, or 'none'.")
            argv = ("set-model", ref.id, *(("--provider=" + provider,) if provider else ()), model)
        else:
            raise KanbanError("This action is not supported by Hermes here.")
        try:
            self._run(ref, *argv)
        except subprocess.TimeoutExpired:
            raise RefreshRequired("Hermes timed out. Refresh before retrying; the write may have landed.") from None
        except KanbanError as error:
            if action in (UNBLOCK, SEND_BACK):
                raise RefreshRequired(f"{error} Refresh to check status and comments before retrying.") from None
            raise
        try:
            return self.state(ref)
        except (OSError, sqlite3.Error, KanbanError):
            raise RefreshRequired("Hermes accepted the action, but the new state could not be read. Refresh before retrying.") from None

    def find_task_by_idempotency_key(self, board: str, idempotency_key: str) -> str | None:
        if self.fenced:
            raise KanbanError("Kanban is unavailable in a fenced worker environment.")
        if not SLUG.fullmatch(board):
            raise KanbanError("Invalid board name.")
        key = idempotency_key.strip()
        if not key:
            return None
        path = self._path(board)
        if path.is_symlink() or path.parent.is_symlink():
            raise KanbanError("This board's database is a symlink.")
        if not path.is_file():
            return None
        db = connect_readonly(path, timeout=0.25, immutable=_no_connection_open(path))
        try:
            columns = {row[1] for row in db.execute("PRAGMA table_info(tasks)")}
            if "idempotency_key" not in columns:
                return None
            row = db.execute(
                "SELECT id FROM tasks WHERE idempotency_key = ? AND status != 'archived' "
                "ORDER BY created_at DESC LIMIT 1",
                (key,),
            ).fetchone()
            if row and TASK_ID.fullmatch(str(row[0])):
                return str(row[0])
            return None
        finally:
            db.close()

    def validate_worktree_board_and_project(
        self,
        board: str,
        *,
        project: str | None = None,
    ) -> dict[str, Any]:
        if self.fenced:
            raise KanbanError("Kanban is unavailable in a fenced worker environment.")
        if not SLUG.fullmatch(board):
            raise KanbanError("Invalid board name.")
        db_path = self._path(board)
        # Hermes keeps every board's board.json under kanban/boards/<slug>/, `default` included,
        # although the default board's DB stays at <root>/kanban.db (hermes_cli.kanban_db.board_dir).
        board_json_path = self.root / "kanban" / "boards" / board / "board.json"
        if (db_path.is_symlink() or db_path.parent.is_symlink() or board_json_path.is_symlink()
                or board_json_path.parent.is_symlink()):
            raise KanbanError("This board's storage contains a symlink.")
        if board != "default" and not (db_path.is_file() or board_json_path.is_file()):
            raise KanbanError(f"Board {board!r} was not found under {self.root}.")

        board_project_id = ""
        board_default_workdir = ""
        if board_json_path.is_file():
            try:
                raw_meta = json.loads(board_json_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, ValueError, RecursionError) as exc:
                raise KanbanError(f"Could not read board metadata for {board!r}: {exc}") from None
            if not isinstance(raw_meta, dict):
                raise KanbanError(f"Board metadata for {board!r} is not a JSON object.")
            board_project_id = str(raw_meta.get("project_id") or "").strip()
            board_default_workdir = str(raw_meta.get("default_workdir") or "").strip()

        requested_project = (project or "").strip()
        if requested_project and (any(ch.isspace() for ch in requested_project) or "\x00" in requested_project):
            raise KanbanError("Invalid project identifier.")
        effective_project = requested_project or board_project_id
        if effective_project:
            projects_db = self.home / "projects.db"
            if projects_db.is_symlink() or projects_db.parent.is_symlink():
                raise KanbanError("Hermes projects.db path is a symlink.")
            if not projects_db.is_file():
                raise KanbanError(
                    f"Project {effective_project!r} could not be verified: projects.db not found at {projects_db}."
                )
            pdb = connect_readonly(projects_db, timeout=0.25, immutable=_no_connection_open(projects_db))
            try:
                pdb.row_factory = sqlite3.Row
                cols = {row[1] for row in pdb.execute("PRAGMA table_info(projects)")}
                if not {"id", "slug", "primary_path"} <= cols:
                    raise KanbanError("Hermes projects.db does not expose the project fields needed here.")
                fields = "id, slug, primary_path, archived" if "archived" in cols else "id, slug, primary_path, 0 AS archived"
                row = pdb.execute(f"SELECT {fields} FROM projects WHERE id = ?", (effective_project,)).fetchone()
                if row is None and requested_project:
                    row = pdb.execute(
                        f"SELECT {fields} FROM projects WHERE slug = ?", (effective_project.lower(),),
                    ).fetchone()
                if row is None or row["archived"]:
                    raise KanbanError(f"Project {effective_project!r} was not found or is archived.")
                repo_path = str(row["primary_path"] or "").strip()
                if not repo_path and "project_folders" in {
                    r[0] for r in pdb.execute("SELECT name FROM sqlite_master WHERE type='table'")
                }:
                    folder = pdb.execute(
                        "SELECT path FROM project_folders WHERE project_id = ? ORDER BY is_primary DESC, added_at ASC LIMIT 1",
                        (row["id"],),
                    ).fetchone()
                    if folder:
                        repo_path = str(folder["path"] or "").strip()
                if not repo_path or not Path(repo_path).expanduser().is_dir():
                    raise KanbanError(
                        f"Project {effective_project!r} has no existing primary repository directory."
                    )
                return {
                    "board": board,
                    "project_id": str(row["id"]),
                    "project_slug": str(row["slug"]),
                    "repo_path": str(Path(repo_path).expanduser()),
                    "source": "project",
                }
            finally:
                pdb.close()

        if board_default_workdir:
            workdir = Path(board_default_workdir).expanduser()
            if not workdir.is_dir():
                raise KanbanError(f"Board {board!r} default_workdir does not exist: {board_default_workdir}")
            return {
                "board": board,
                "project_id": None,
                "project_slug": None,
                "repo_path": str(workdir),
                "source": "board_default_workdir",
            }

        raise UnanchoredBoard(
            f"Board {board!r} has no linked project or default_workdir, and no --project was specified. "
            "Refusing to create an unanchored worktree ticket."
        )

    def create_triage_worktree_ticket(
        self,
        *,
        board: str,
        title: str,
        body: str,
        idempotency_key: str,
        project: str | None = None,
        assignee: str | None = None,
        require_worktree: bool = True,
    ) -> dict[str, Any]:
        if self.fenced:
            raise KanbanError("Kanban is unavailable in a fenced worker environment.")
        clean_title = title.strip()
        if not clean_title or len(clean_title) > TITLE_LIMIT or "\x00" in clean_title:
            raise KanbanError(f"Ticket title must be 1-{TITLE_LIMIT} characters.")
        clean_body = body.strip()
        if not clean_body or len(clean_body) > BODY_LIMIT or "\x00" in clean_body:
            raise KanbanError(f"Ticket body must be 1-{BODY_LIMIT} characters.")
        clean_key = idempotency_key.strip()
        if (
            not clean_key
            or len(clean_key) > IDEMPOTENCY_KEY_LIMIT
            or "\x00" in clean_key
            or any(ch.isspace() for ch in clean_key)
        ):
            raise KanbanError("Invalid idempotency key.")

        clean_assignee = (assignee or "").strip() or None
        if clean_assignee is not None:
            if not SLUG.fullmatch(clean_assignee) or clean_assignee not in self.profiles():
                raise KanbanError("Enter the name of an installed local Hermes profile for --assignee.")

        try:
            try:
                validated = self.validate_worktree_board_and_project(board, project=project)
            except UnanchoredBoard:
                if require_worktree:
                    raise
                validated = {"project_id": None, "repo_path": None}
            worktree = validated["repo_path"] is not None
            existing_id = self.find_task_by_idempotency_key(board, clean_key)
        except sqlite3.Error as exc:
            # A corrupt or locked projects.db / kanban.db: refuse with a message, never a traceback.
            raise KanbanError(f"Could not read Hermes project or board metadata: {exc}") from None

        binary = shutil.which("hermes", path=self.path)
        if not binary:
            raise KanbanError("Hermes was not found on PATH.")

        argv = [
            binary,
            "kanban",
            "--board",
            board,
            "create",
            clean_title,
            "--body-file",
            "-",
            *(("--workspace", "worktree") if worktree else ()),
            "--triage",
            "--idempotency-key",
            clean_key,
            "--json",
        ]
        project_id = validated["project_id"]
        if project_id is not None:
            argv.extend(["--project", project_id])
        if clean_assignee:
            argv.extend(["--assignee", clean_assignee])

        child_env = {k: v for k, v in self.env.items() if k not in GATEWAY_MARKERS}
        child_env["HERMES_KANBAN_HOME"] = str(self.root)
        child_env["HERMES_HOME"] = str(self.home)

        try:
            result = subprocess.run(
                argv,
                env=child_env,
                input=clean_body,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise RefreshRequired("Hermes timed out creating the Kanban ticket. Check the board before retrying.") from None

        if result.returncode:
            error = result.stderr.strip().splitlines()
            raise KanbanError(error[-1][:250] if error else "Hermes refused the Kanban ticket request.")

        try:
            payload = json.loads(result.stdout)
        except (ValueError, RecursionError):
            raise KanbanError("Hermes did not return valid JSON for the created Kanban ticket.") from None
        if not isinstance(payload, dict) or not TASK_ID.fullmatch(str(payload.get("id") or "")):
            raise KanbanError("Hermes did not return a valid Kanban ticket ID.")
        if worktree and str(payload.get("workspace_kind") or "") != "worktree":
            raise KanbanError("Hermes created a non-worktree ticket; expected workspace_kind='worktree'.")

        task_id = str(payload["id"])
        return {
            "task_id": task_id,
            "board": board,
            "status": str(payload.get("status") or "triage"),
            "workspace_kind": str(payload.get("workspace_kind") or ("worktree" if worktree else "")),
            "workspace_path": payload.get("workspace_path"),
            "branch_name": payload.get("branch_name"),
            "project_id": payload.get("project_id") or validated["project_id"],
            "repo_path": validated["repo_path"],
            "assignee": str(payload.get("assignee") or ""),
            "idempotency_key": clean_key,
            "deduplicated": bool(existing_id and existing_id == task_id),
        }