"""Read-only SQLite keyset query, board discovery, and lens/filter helpers for Hermes Kanban."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import timezone
import json
import math
from pathlib import Path
import re
import sqlite3
import time
from typing import TYPE_CHECKING

from ..plugin_bundle.omh.iso_datetime import strict_fromisoformat
from .fuzzy import search_key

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

FILTER_STATUSES: tuple[str, ...] = (
    "",
    "triage",
    "blocked",
    "review",
    "ready",
    "todo",
    "running",
    "claimed",
    "scheduled",
    "done",
    "archived",
)

HUMAN_BLOCKS = ("", "needs_input", "capability")
DEFAULT_PAGE_SIZE = 50
DEFAULT_PER_BOARD_NEEDS_LIMIT = 20
ROW_SUMMARY_LIMIT = 140
_BOARD_JSON_LIMIT = 65536
_PLACEHOLDER_BLOCK_REASONS = frozenset({"initial_status"})
_NEEDS_REQUIRED_COLUMNS = frozenset({"id", "status", "block_kind", "claim_lock", "worker_pid"})
_SQLITE_IN_CHUNK = 500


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
        return _normalize_lens(self.lens)

    def normalized_status_filter(self) -> str:
        return self.status_filter.strip().lower()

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


@dataclass(frozen=True)
class AllBoardsNeedsYouResult:
    tickets: dict[tuple[str, str], Ticket]
    unreadable_boards: tuple[str, ...] = ()
    truncated_boards: tuple[str, ...] = ()
    board_counts: dict[str, int] = field(default_factory=dict)

    @property
    def total_count(self) -> int:
        return sum(self.board_counts.values())


def _normalize_lens(lens: str) -> str:
    normalized = lens.strip().lower()
    return "all" if normalized in ("", "board") else normalized


def lens_accepts_status(lens: str, status_filter: str) -> bool:
    norm_lens = _normalize_lens(lens)
    norm_status = status_filter.strip().lower()
    if not norm_status:
        return True
    if norm_lens == "needs":
        return norm_status == "blocked"
    if norm_lens == "review":
        return norm_status == "review"
    if norm_lens == "archive":
        return norm_status == "archived"
    if norm_lens in ("running", "scheduled"):
        return norm_status != "archived"
    return True


def effective_lens(lens: str, status_filter: str = "") -> str:
    norm_lens = _normalize_lens(lens)
    norm_status = status_filter.strip().lower()
    if norm_lens == "all" and norm_status == "archived":
        return "archive"
    return norm_lens


def parse_timestamp(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
        if not math.isfinite(ts) or ts <= 0:
            return None
        return ts / 1000.0 if ts >= 1e12 else ts
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            ts = float(raw)
        except ValueError:
            try:
                parsed = strict_fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                return None
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            ts = parsed.timestamp()
            return ts if math.isfinite(ts) and ts > 0 else None
        if not math.isfinite(ts) or ts <= 0:
            return None
        return ts / 1000.0 if ts >= 1e12 else ts
    return None


def format_age(timestamp: float | int | str | None, *, now: float | None = None) -> str:
    ts = parse_timestamp(timestamp)
    if ts is None:
        return ""
    current = time.time() if now is None else float(now)
    if not math.isfinite(current):
        return ""
    delta = max(0.0, current - ts)
    if delta < 60:
        return f"{int(delta)}s"
    if delta < 3600:
        return f"{int(delta // 60)}m"
    if delta < 86400:
        return f"{int(delta // 3600)}h"
    if delta < 86400 * 365:
        return f"{int(delta // 86400)}d"
    return f"{int(delta // (86400 * 365))}y"


def clean_block_reason(reason: object) -> str:
    if not isinstance(reason, str):
        return ""
    text = reason.strip()
    if not text or text.lower() in _PLACEHOLDER_BLOCK_REASONS:
        return ""
    return text


def extract_block_reason(payload_raw: object, *, max_chars: int = 6000) -> str:
    payload: object = payload_raw
    if isinstance(payload_raw, str):
        if not payload_raw.strip():
            return ""
        try:
            payload = json.loads(payload_raw)
        except (ValueError, RecursionError):
            return ""
    if not isinstance(payload, dict):
        return ""
    reason = clean_block_reason(payload.get("reason"))
    if not reason:
        return ""
    return reason[:max_chars] if max_chars > 0 else reason


def first_summary_line(text: object, *, limit: int = ROW_SUMMARY_LIMIT) -> str:
    if not isinstance(text, str):
        return ""
    for raw_line in text.splitlines():
        line = " ".join(raw_line.split())
        if not line:
            continue
        if limit > 0 and len(line) > limit:
            if limit == 1:
                return line[:1]
            return f"{line[: limit - 1].rstrip()}…"
        return line
    return ""


def row_summary_text(reason: object = None, body: object = None, *, limit: int = ROW_SUMMARY_LIMIT) -> str:
    cleaned = clean_block_reason(reason)
    if cleaned:
        return first_summary_line(cleaned, limit=limit)
    return first_summary_line(body, limit=limit)


def load_block_reasons_sqlite(db: sqlite3.Connection, task_ids: Sequence[str]) -> dict[str, str]:
    unique_ids = list(dict.fromkeys(tid for tid in task_ids if isinstance(tid, str) and tid))
    if not unique_ids:
        return {}
    try:
        has_events = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'task_events'"
        ).fetchone()
        if not has_events:
            return {}
        reasons: dict[str, str] = {}
        seen: set[str] = set()
        for start in range(0, len(unique_ids), _SQLITE_IN_CHUNK):
            batch = unique_ids[start : start + _SQLITE_IN_CHUNK]
            placeholders = ",".join("?" for _ in batch)
            rows = db.execute(
                f"SELECT task_id, payload FROM task_events WHERE id IN ("
                f"SELECT MAX(id) FROM task_events "
                f"WHERE kind = 'blocked' AND task_id IN ({placeholders}) GROUP BY task_id)",
                batch,
            ).fetchall()
            for row in rows:
                task_id = row[0]
                if task_id in seen:
                    continue
                seen.add(task_id)
                reason = extract_block_reason(row[1])
                if reason:
                    reasons[task_id] = reason
        return reasons
    except sqlite3.Error:
        return {}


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


def count_needs_you_sqlite(db: sqlite3.Connection, task_id_re: re.Pattern[str]) -> int | None:
    try:
        columns = {row[1] for row in db.execute("PRAGMA table_info(tasks)")}
        if not _NEEDS_REQUIRED_COLUMNS <= columns:
            return None
        has_current_run_id = "current_run_id" in columns
        db.create_function(
            "omh_valid_ticket",
            1,
            lambda value: isinstance(value, str) and bool(task_id_re.fullmatch(value)),
        )
        lens_clause, lens_params = _lens_sql("needs", False, has_current_run_id)
        row = db.execute(
            f"SELECT COUNT(*) FROM tasks WHERE omh_valid_ticket(id) AND {lens_clause}",
            lens_params,
        ).fetchone()
        return int(row[0]) if row is not None else None
    except sqlite3.Error:
        return None


def query_board_sqlite(
    db: sqlite3.Connection,
    query: BoardQuery,
    board_info: BoardInfo | None,
    task_id_re: re.Pattern[str],
    ticket_cls: type[Ticket],
    ref_cls: type[TicketRef],
    *,
    now: float | None = None,
) -> PageResult:
    db.row_factory = sqlite3.Row
    started_tx = not db.in_transaction
    if started_tx:
        db.execute("BEGIN")
    try:
        columns = {row[1] for row in db.execute("PRAGMA table_info(tasks)")}
        required = {"block_kind", "claim_lock", "worker_pid", "model_override", "provider_override"}
        if not required <= columns:
            raise ValueError("This Hermes version does not expose the Kanban state needed here.")

        has_priority = "priority" in columns
        has_created_at = "created_at" in columns
        has_updated_at = "updated_at" in columns
        has_body = "body" in columns
        has_project = "project_id" in columns
        has_tenant = "tenant" in columns
        has_scheduled = "scheduled_until" in columns
        has_current_run_id = "current_run_id" in columns

        status_filter = query.normalized_status_filter()
        lens = effective_lens(query.lens, status_filter)
        # Validate before LIMIT so a malformed row cannot consume the entire page.
        db.create_function(
            "omh_valid_ticket", 1, lambda value: isinstance(value, str) and bool(task_id_re.fullmatch(value))
        )
        clauses: list[str] = ["omh_valid_ticket(id)"]
        params: list[object] = []

        lens_clause, lens_params = _lens_sql(lens, has_scheduled, has_current_run_id)
        clauses.append(lens_clause)
        params.extend(lens_params)

        if status_filter:
            clauses.append("LOWER(status) = LOWER(?)")
            params.append(status_filter)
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
            needle = search_key(search)
            # One call a row, not one a column: a board holds thousands of tickets.
            db.create_function("omh_search_hit", -1, lambda *values: any(
                needle in search_key(value) for value in values if isinstance(value, str)))
            present = ((has_body, "body"), (has_project, "project_id"), (has_tenant, "tenant"))
            columns_sql = ", ".join(("id", "title", "assignee", *(name for has, name in present if has)))
            clauses.append(f"omh_search_hit({columns_sql})")

        where_sql = " AND ".join(clauses)
        total_matching = db.execute(f"SELECT COUNT(*) FROM tasks WHERE {where_sql}", params).fetchone()[0]
        board_total = db.execute(
            "SELECT COUNT(*) FROM tasks WHERE status != 'archived' AND omh_valid_ticket(id)"
        ).fetchone()[0]
        needs_clause, needs_params = _lens_sql("needs", False, has_current_run_id)
        needs_you_count = db.execute(
            f"SELECT COUNT(*) FROM tasks WHERE omh_valid_ticket(id) AND {needs_clause}",
            needs_params,
        ).fetchone()[0]
        archive_count = db.execute(
            "SELECT COUNT(*) FROM tasks WHERE status = 'archived' AND omh_valid_ticket(id)"
        ).fetchone()[0]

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
        body_col = "substr(body, 1, 1000) AS body" if has_body else "NULL AS body"
        created_col = "created_at" if has_created_at else "NULL AS created_at"
        updated_col = "updated_at" if has_updated_at else "NULL AS updated_at"
        scheduled_col = "scheduled_until" if has_scheduled else "NULL AS scheduled_until"
        rows = db.execute(
            f"SELECT id, title, status, assignee, block_kind, claim_lock, worker_pid, {run_col}, "
            f"model_override, provider_override, {body_col}, {created_col}, {updated_col}, {scheduled_col}, "
            f"{bucket_expr} AS _bucket, {prio_expr} AS _prio, {created_expr} AS _created "
            f"FROM tasks WHERE {page_where} "
            f"ORDER BY _bucket ASC, _prio DESC, _created DESC, id ASC LIMIT ?",
            [*page_params, limit + 1],
        ).fetchall()

        has_more = len(rows) > limit
        page_rows = rows[:limit]
        blocked_ids = [row["id"] for row in page_rows if row["status"] == "blocked"]
        block_reasons = load_block_reasons_sqlite(db, blocked_ids) if blocked_ids else {}
        tickets: list[Ticket] = []
        next_cursor: tuple[int, int | float, int | float, str] | None = None
        for row in page_rows:
            created_ts = parse_timestamp(row["created_at"])
            updated_ts = parse_timestamp(row["updated_at"])
            scheduled_ts = parse_timestamp(row["scheduled_until"])
            age = format_age(updated_ts if updated_ts is not None else created_ts, now=now)
            reason = block_reasons.get(row["id"], "") if row["status"] == "blocked" else ""
            summary = row_summary_text(reason, row["body"])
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
                created_at=created_ts,
                updated_at=updated_ts,
                scheduled_until=scheduled_ts,
                age=age,
                summary=summary,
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
    finally:
        if started_tx and db.in_transaction:
            db.rollback()


def query_all_boards_needs_you(
    boards: Sequence[BoardInfo],
    connect_fn: Callable[[Path], sqlite3.Connection],
    task_id_re: re.Pattern[str],
    ticket_cls: type[Ticket],
    ref_cls: type[TicketRef],
    *,
    per_board_limit: int = DEFAULT_PER_BOARD_NEEDS_LIMIT,
    now: float | None = None,
) -> AllBoardsNeedsYouResult:
    limit = max(1, per_board_limit)
    tickets: dict[tuple[str, str], Ticket] = {}
    unreadable: list[str] = []
    truncated: list[str] = []
    board_counts: dict[str, int] = {}

    for info in boards:
        if info.slug in board_counts or info.slug in unreadable:
            continue
        if info.is_archived and not info.is_current:
            continue
        path = info.path
        try:
            if path.is_symlink() or path.parent.is_symlink():
                unreadable.append(info.slug)
                continue
            if not path.exists():
                board_counts[info.slug] = 0
                continue
            if not path.is_file():
                unreadable.append(info.slug)
                continue
        except OSError:
            unreadable.append(info.slug)
            continue
        db: sqlite3.Connection | None = None
        try:
            db = connect_fn(path)
            page = query_board_sqlite(
                db,
                BoardQuery(board=info.slug, lens="needs", limit=limit),
                info,
                task_id_re,
                ticket_cls,
                ref_cls,
                now=now,
            )
        except (OSError, sqlite3.Error, ValueError):
            unreadable.append(info.slug)
            continue
        finally:
            if db is not None:
                db.close()

        board_counts[info.slug] = page.needs_you_count
        if page.has_more:
            truncated.append(info.slug)
        for ticket in page.tickets:
            tickets[(info.slug, ticket.ref.id)] = ticket

    return AllBoardsNeedsYouResult(
        tickets=tickets,
        unreadable_boards=tuple(unreadable),
        truncated_boards=tuple(truncated),
        board_counts=board_counts,
    )


def matches_lens(ticket: Ticket, lens: str) -> bool:
    norm_lens = _normalize_lens(lens)
    if norm_lens == "needs":
        return ticket.needs_you
    if norm_lens == "review":
        return ticket.status == "review"
    if norm_lens == "running":
        return (ticket.claimed or ticket.status in ("running", "claimed")) and ticket.status != "archived"
    if norm_lens == "scheduled":
        has_future_schedule = ticket.scheduled_until is not None and ticket.scheduled_until > 0
        return (ticket.status == "scheduled" or has_future_schedule) and ticket.status != "archived"
    if norm_lens == "archive":
        return ticket.status == "archived"
    return ticket.status != "archived"


def matches_query_filters(ticket: Ticket, lens: str, status_filter: str = "") -> bool:
    norm_status = status_filter.strip().lower()
    eff_lens = effective_lens(lens, norm_status)
    if not matches_lens(ticket, eff_lens):
        return False
    if norm_status and ticket.status.lower() != norm_status:
        return False
    return True


def query_tickets_memory(
    tickets: Sequence[Ticket],
    query: BoardQuery,
    board_info: BoardInfo | None = None,
    *,
    exact_totals: bool = True,
) -> PageResult:
    lens = query.normalized_lens()
    search = search_key(query.search.strip())
    status_f = query.normalized_status_filter()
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
        if not matches_query_filters(t, lens, status_f):
            continue
        if owner_f:
            if owner_f == "(unassigned)":
                if t.assignee:
                    continue
            elif t.assignee.lower() != owner_f:
                continue
        if search:
            haystack = search_key(f"{t.ref.id} {t.title} {t.assignee} {t.summary} {t.detail}")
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
