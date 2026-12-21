"""Read-only SQLite keyset query, board discovery, and lens/filter helpers for Hermes Kanban."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sqlite3
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .kanban_actions import Ticket, TicketRef

LENSES: tuple[tuple[str, str], ...] = (
    ("all", "All"),
    ("needs", "Needs You"),
    ("review", "Review"),
    ("running", "Running"),
    ("scheduled", "Scheduled"),
    ("archive", "Archive"),
)

HUMAN_BLOCKS = ("", "needs_input", "capability")
DEFAULT_PAGE_SIZE = 50
_BOARD_JSON_LIMIT = 65536


@dataclass(frozen=True)
class BoardInfo:
    slug: str
    path: Path
    is_current: bool = False
    is_archived: bool = False
    dispatch_enabled: bool | None = None
    default_assignee: str | None = None


@dataclass(frozen=True)
class BoardQuery:
    board: str
    lens: str = "all"
    search: str = ""
    status_filter: str = ""
    owner_filter: str = ""
    project_filter: str = ""
    tenant_filter: str = ""
    limit: int = DEFAULT_PAGE_SIZE
    cursor: tuple[int, int | float, int | float, str] | None = None
    generation: int = 0

    def normalized_lens(self) -> str:
        return "all" if self.lens in ("", "board") else self.lens

    def has_filters(self) -> bool:
        return bool(
            self.search.strip()
            or self.status_filter.strip()
            or self.owner_filter.strip()
            or self.project_filter.strip()
            or self.tenant_filter.strip()
        )


@dataclass(frozen=True)
class PageResult:
    board: str
    board_info: BoardInfo | None
    tickets: list[Ticket]
    total_matching: int
    board_total: int
    needs_you_count: int
    archive_count: int
    next_cursor: tuple[int, int | float, int | float, str] | None = None
    has_more: bool = False
    exact_totals: bool = True
    generation: int = 0


def _read_board_meta(board_dir: Path) -> tuple[bool, bool | None, str | None]:
    meta_path = board_dir / "board.json"
    if not meta_path.is_file() or meta_path.is_symlink():
        return False, None, None
    try:
        with meta_path.open(encoding="utf-8") as stream:
            raw = stream.read(_BOARD_JSON_LIMIT + 1)
        if len(raw) > _BOARD_JSON_LIMIT:
            return False, None, None
        data = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return False, None, None
    if not isinstance(data, dict):
        return False, None, None
    archived = data.get("archived") is True
    dispatch_raw = data.get("dispatch_enabled")
    dispatch_enabled = dispatch_raw if isinstance(dispatch_raw, bool) else None
    assignee_raw = data.get("default_assignee")
    default_assignee = assignee_raw.strip() if isinstance(assignee_raw, str) else None
    return archived, dispatch_enabled, default_assignee


def read_board_info(root: Path, slug: str, current_slug: str) -> BoardInfo:
    directory = root if slug == "default" else root / "kanban" / "boards" / slug
    # Hermes keeps every board's board.json under kanban/boards/<slug>/, `default` included; only default's
    # database stays at the root (`hermes_cli.kanban_db.board_dir`).
    archived, dispatch_enabled, default_assignee = _read_board_meta(root / "kanban" / "boards" / slug)
    return BoardInfo(
        slug=slug,
        path=directory / "kanban.db",
        is_current=(slug == current_slug),
        is_archived=archived,
        dispatch_enabled=dispatch_enabled,
        default_assignee=default_assignee,
    )


def discover_boards(root: Path, current_slug: str, slug_re: re.Pattern[str]) -> list[BoardInfo]:
    boards: list[BoardInfo] = []
    seen: set[str] = set()
    default_db = root / "kanban.db"
    if default_db.is_file() and not default_db.is_symlink():
        boards.append(read_board_info(root, "default", current_slug))
        seen.add("default")
    boards_dir = root / "kanban" / "boards"
    if boards_dir.is_dir() and not boards_dir.is_symlink():
        try:
            entries = sorted(boards_dir.iterdir(), key=lambda p: p.name)
        except OSError:
            entries = []
        for entry in entries:
            slug = entry.name
            if slug.startswith("_") or slug in seen or not slug_re.fullmatch(slug):
                continue
            if not entry.is_dir() or entry.is_symlink():
                continue
            db_path = entry / "kanban.db"
            meta_path = entry / "board.json"
            if (db_path.is_file() and not db_path.is_symlink()) or (meta_path.is_file() and not meta_path.is_symlink()):
                info = read_board_info(root, slug, current_slug)
                if not info.is_archived:
                    boards.append(info)
                    seen.add(slug)
    if current_slug not in seen and slug_re.fullmatch(current_slug):
        boards.append(read_board_info(root, current_slug, current_slug))
    boards.sort(key=lambda b: (not b.is_current, b.slug != "default", b.slug))
    return boards


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _lens_sql(lens: str, has_scheduled_until: bool, has_current_run_id: bool) -> tuple[str, list[object]]:
    run_idle = " AND COALESCE(current_run_id,'') = ''" if has_current_run_id else ""
    run_busy = " OR COALESCE(current_run_id,'') != ''" if has_current_run_id else ""
    if lens == "needs":
        return (
            "status = 'blocked' AND COALESCE(block_kind,'') IN ('','needs_input','capability') "
            f"AND COALESCE(claim_lock,'') = '' AND worker_pid IS NULL{run_idle}",
            [],
        )
    if lens == "review":
        return "status = 'review'", []
    if lens == "running":
        return (
            "(status IN ('running', 'claimed') OR COALESCE(claim_lock,'') != '' "
            f"OR worker_pid IS NOT NULL{run_busy}) AND status != 'archived'",
            [],
        )
    if lens == "scheduled":
        if has_scheduled_until:
            return "(status = 'scheduled' OR (scheduled_until IS NOT NULL AND scheduled_until > 0)) AND status != 'archived'", []
        return "status = 'scheduled'", []
    if lens == "archive":
        return "status = 'archived'", []
    return "status != 'archived'", []


def _sort_bucket_sql(lens: str) -> str:
    if lens == "all":
        return (
            "CASE WHEN status = 'blocked' AND COALESCE(block_kind,'') IN ('','needs_input','capability') "
            "THEN 0 WHEN status = 'review' THEN 1 ELSE 2 END"
        )
    return "0"


def query_board_sqlite(
    db: sqlite3.Connection,
    query: BoardQuery,
    board_info: BoardInfo | None,
    task_id_re: re.Pattern[str],
    ticket_cls: type[Ticket],
    ref_cls: type[TicketRef],
) -> PageResult:
    db.row_factory = sqlite3.Row
    db.execute("BEGIN")
    columns = {row[1] for row in db.execute("PRAGMA table_info(tasks)")}
    required = {"block_kind", "claim_lock", "worker_pid", "model_override", "provider_override"}
    if not required <= columns:
        raise ValueError("This Hermes version does not expose the Kanban state needed here.")

    has_priority = "priority" in columns
    has_created_at = "created_at" in columns
    has_body = "body" in columns
    has_project = "project_id" in columns
    has_tenant = "tenant" in columns
    has_scheduled = "scheduled_until" in columns
    has_current_run_id = "current_run_id" in columns

    lens = query.normalized_lens()
    # Validate before LIMIT so a malformed row cannot consume the entire page.
    db.create_function("omh_valid_ticket", 1, lambda value: isinstance(value, str) and bool(task_id_re.fullmatch(value)))
    clauses: list[str] = ["omh_valid_ticket(id)"]
    params: list[object] = []

    lens_clause, lens_params = _lens_sql(lens, has_scheduled, has_current_run_id)
    clauses.append(lens_clause)
    params.extend(lens_params)

    if query.status_filter.strip():
        clauses.append("LOWER(status) = LOWER(?)")
        params.append(query.status_filter.strip())
    if query.owner_filter.strip():
        owner = query.owner_filter.strip()
        if owner == "(unassigned)":
            clauses.append("COALESCE(assignee, '') = ''")
        else:
            clauses.append("LOWER(COALESCE(assignee, '')) = LOWER(?)")
            params.append(owner)
    if (query.project_filter.strip() and not has_project) or (query.tenant_filter.strip() and not has_tenant):
        clauses.append("0")
    if query.project_filter.strip() and has_project:
        clauses.append("LOWER(COALESCE(project_id, '')) = LOWER(?)")
        params.append(query.project_filter.strip())
    if query.tenant_filter.strip() and has_tenant:
        clauses.append("LOWER(COALESCE(tenant, '')) = LOWER(?)")
        params.append(query.tenant_filter.strip())

    search = query.search.strip()
    if search:
        pattern = f"%{_escape_like(search.lower())}%"
        search_cols = ["LOWER(id) LIKE ? ESCAPE '\\'", "LOWER(title) LIKE ? ESCAPE '\\'",
                       "LOWER(COALESCE(assignee,'')) LIKE ? ESCAPE '\\'"]
        search_params = [pattern, pattern, pattern]
        if has_body:
            search_cols.append("LOWER(COALESCE(body,'')) LIKE ? ESCAPE '\\'")
            search_params.append(pattern)
        if has_project:
            search_cols.append("LOWER(COALESCE(project_id,'')) LIKE ? ESCAPE '\\'")
            search_params.append(pattern)
        if has_tenant:
            search_cols.append("LOWER(COALESCE(tenant,'')) LIKE ? ESCAPE '\\'")
            search_params.append(pattern)
        clauses.append("(" + " OR ".join(search_cols) + ")")
        params.extend(search_params)

    where_sql = " AND ".join(clauses)
    total_matching = db.execute(f"SELECT COUNT(*) FROM tasks WHERE {where_sql}", params).fetchone()[0]
    board_total = db.execute("SELECT COUNT(*) FROM tasks WHERE status != 'archived' AND omh_valid_ticket(id)").fetchone()[0]
    run_idle = " AND COALESCE(current_run_id,'') = ''" if has_current_run_id else ""
    needs_you_count = db.execute(
        "SELECT COUNT(*) FROM tasks WHERE status = 'blocked' AND omh_valid_ticket(id) "
        "AND COALESCE(block_kind,'') IN ('','needs_input','capability') "
        f"AND COALESCE(claim_lock,'') = '' AND worker_pid IS NULL{run_idle}"
    ).fetchone()[0]
    archive_count = db.execute("SELECT COUNT(*) FROM tasks WHERE status = 'archived' AND omh_valid_ticket(id)").fetchone()[0]

    bucket_expr = _sort_bucket_sql(lens)
    prio_expr = "COALESCE(priority, 0)" if has_priority else "0"
    created_expr = "COALESCE(created_at, 0)" if has_created_at else "0"

    page_clauses = list(clauses)
    page_params = list(params)
    if query.cursor is not None:
        c_bucket, c_prio, c_created, c_id = query.cursor
        page_clauses.append(
            f"({bucket_expr} > ? OR ({bucket_expr} = ? AND ({prio_expr} < ? OR ({prio_expr} = ? "
            f"AND ({created_expr} < ? OR ({created_expr} = ? AND id > ?))))))"
        )
        page_params.extend([c_bucket, c_bucket, c_prio, c_prio, c_created, c_created, c_id])

    page_where = " AND ".join(page_clauses)
    limit = max(1, query.limit)
    run_col = "current_run_id" if has_current_run_id else "NULL AS current_run_id"
    rows = db.execute(
        f"SELECT id, title, status, assignee, block_kind, claim_lock, worker_pid, {run_col}, "
        f"model_override, provider_override, {bucket_expr} AS _bucket, {prio_expr} AS _prio, "
        f"{created_expr} AS _created "
        f"FROM tasks WHERE {page_where} "
        f"ORDER BY _bucket ASC, _prio DESC, _created DESC, id ASC LIMIT ?",
        [*page_params, limit + 1],
    ).fetchall()

    has_more = len(rows) > limit
    page_rows = rows[:limit]
    tickets: list[Ticket] = []
    next_cursor: tuple[int, int | float, int | float, str] | None = None
    for row in page_rows:
        ticket = ticket_cls(
            ref_cls(query.board, row["id"]),
            row["title"],
            row["status"],
            row["assignee"] or "",
            row["block_kind"],
            bool(row["claim_lock"] or row["worker_pid"] or row["current_run_id"]),
            (
                row["title"], row["status"], row["assignee"] or "", row["block_kind"],
                row["claim_lock"], row["worker_pid"], row["current_run_id"],
                row["model_override"], row["provider_override"], None,
            ),
            model=row["model_override"] or "",
            provider=row["provider_override"] or "",
        )
        tickets.append(ticket)
        next_cursor = (int(row["_bucket"]), row["_prio"], row["_created"], row["id"])

    return PageResult(
        board=query.board,
        board_info=board_info,
        tickets=tickets,
        total_matching=total_matching,
        board_total=board_total,
        needs_you_count=needs_you_count,
        archive_count=archive_count,
        next_cursor=next_cursor if has_more else None,
        has_more=has_more,
        exact_totals=True,
        generation=query.generation,
    )


def matches_lens(ticket: Ticket, lens: str) -> bool:
    if lens == "needs":
        return ticket.needs_you
    if lens == "review":
        return ticket.status == "review"
    if lens == "running":
        return (ticket.claimed or ticket.status in ("running", "claimed")) and ticket.status != "archived"
    if lens == "scheduled":
        return ticket.status == "scheduled"
    if lens == "archive":
        return ticket.status == "archived"
    return ticket.status != "archived"


def query_tickets_memory(
    tickets: Sequence[Ticket],
    query: BoardQuery,
    board_info: BoardInfo | None = None,
    *,
    exact_totals: bool = True,
) -> PageResult:
    lens = query.normalized_lens()
    search = query.search.strip().lower()
    status_f = query.status_filter.strip().lower()
    owner_f = query.owner_filter.strip().lower()

    matching: list[Ticket] = []
    board_total = 0
    needs_you_count = 0
    archive_count = 0

    for t in tickets:
        if t.status == "archived":
            archive_count += 1
        else:
            board_total += 1
        if t.needs_you:
            needs_you_count += 1
        # In-memory tickets carry neither project_id nor tenant.
        if query.project_filter.strip() or query.tenant_filter.strip():
            continue
        if not matches_lens(t, lens):
            continue
        if status_f and t.status.lower() != status_f:
            continue
        if owner_f:
            if owner_f == "(unassigned)":
                if t.assignee:
                    continue
            elif t.assignee.lower() != owner_f:
                continue
        if search:
            haystack = f"{t.ref.id} {t.title} {t.assignee} {t.detail}".lower()
            if search not in haystack:
                continue
        matching.append(t)

    start = 0
    if query.cursor is not None:
        last_id = query.cursor[3]
        for idx, t in enumerate(matching):
            if t.ref.id == last_id:
                start = idx + 1
                break
    limit = max(1, query.limit)
    page = matching[start:start + limit]
    has_more = start + limit < len(matching)
    next_cursor = (0, 0, 0, page[-1].ref.id) if has_more and page else None
    return PageResult(
        board=query.board,
        board_info=board_info,
        tickets=page,
        total_matching=len(matching),
        board_total=board_total,
        needs_you_count=needs_you_count,
        archive_count=archive_count,
        next_cursor=next_cursor,
        has_more=has_more,
        exact_totals=exact_totals,
        generation=query.generation,
    )
