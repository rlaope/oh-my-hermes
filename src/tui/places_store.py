"""Bounded, read-only local projections and canonical-scope fencing for the Places Hub.

Direct SQLite reads use ``connect_readonly`` (URI-quoted ``mode=ro``, 0.25s
busy timeout, with no sidecars created for idle stores). Every persisted timestamp is parsed through
``strict_fromisoformat``. Every displayed string from local stores or RPCs is stripped
of terminal escape sequences, control characters, and bidi controls and bounded by
``MAX_TEXT`` / ``MAX_LINES``. Nothing here writes to any database or runtime file.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timezone
import html
import json
import math
import mimetypes
import os
from pathlib import Path
import re
import sqlite3
import stat
from typing import Any, Literal

from ..maintenance.cron_proof import cron_proof_payload
from ..maintenance.watch_view import build_watches_view
from ..plugin_bundle.omh.iso_datetime import strict_fromisoformat
from ..plugin_bundle.omh.sqlite_readonly import connect_readonly
from .bot_board import _no_connection_open
from .escapes import strip_escapes
from .markdown import clean_text
from .profile_sessions import visible_session

DB_BUSY_TIMEOUT_SECONDS: float = 0.25
MAX_TEXT: int = 4096
MAX_LINES: int = 40
MAX_ATTACHMENT_BYTES: int = 25 * 1024 * 1024  # 25 MiB metadata/preview cap
DEFAULT_INBOX_LIMIT: int = 50
MAX_INBOX_ITEMS: int = 200
MAX_INCIDENTS: int = 100
MAX_EXECUTIONS: int = 100
MAX_PENDING_SUGGESTIONS: int = 5
MAX_ARTIFACTS: int = 100
MAX_TRANSCRIPT_MESSAGES_SCAN: int = 200
MAX_CONDUIT_EVENTS: int = 50
MAX_CONDUIT_PAGES: int = 50
MAX_JSON_BYTES: int = 512 * 1024
MAX_FILE_PREVIEW_BYTES: int = 64 * 1024

INBOX_MARKER = "cron_inbox"
INBOX_CONTINUED_MARKER = "cron_inbox_continued"

_EPOCH_MIN = 946_684_800.0  # 2000-01-01T00:00:00Z
_EPOCH_MAX = 4_102_444_800.0  # 2100-01-01T00:00:00Z

_PROFILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_BOARD_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
# Blanks before MEDIA: never cross a line: with `\s*` a run of empty lines was rescanned from each of them. The rest of
# the line is one run, its blanks stripped by the caller: two runs that both take blanks are quadratic when `$` fails.
_MEDIA_LINE_RE = re.compile(r"(?m)^[^\S\r\n]*MEDIA:([^\r\n]+)")
_FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
# An unclosed script or style runs to the end, as in a browser, so no opening tag is ever scanned twice.
_HTML_SCRIPT_STYLE_RE = re.compile(r"(?is)<(script|style)\b[^>]*(?:>.*?(?:</\1\s*>|\Z)|\Z)")
_HTML_TAG_RE = re.compile(r"(?s)<[^>]+>")
_TEXT_CONTENT_TYPES = frozenset({
    "application/json",
    "application/toml",
    "application/x-yaml",
    "application/xml",
    "application/yaml",
})
_TEXT_EXTENSIONS = frozenset({
    ".csv", ".json", ".log", ".md", ".py", ".rst", ".sh", ".sql", ".toml", ".txt", ".xml", ".yaml", ".yml",
})
_TOMBSTONE_NAMES = (".deleted", "deleted")

PlaceName = Literal["inbox", "signals", "artifacts", "board", "bots"]
PLACES_ORDER: tuple[PlaceName, ...] = ("inbox", "signals", "artifacts", "board", "bots")
InspectionOutcome = Literal["RESOLVED", "ABSENT", "INVALID", "REPLACED", "UNAVAILABLE", "ROTATED"]
SourceStatus = Literal["ok", "no_change", "hold", "source_unavailable", "absent"]


@dataclass(frozen=True)
class InspectionVerdict:
    outcome: InspectionOutcome
    profile: str
    principal: str
    connection_epoch: str
    resolved_root: Path | None = None
    root_inode: tuple[int, int] | None = None
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.outcome == "RESOLVED"


@dataclass(frozen=True)
class SourceState:
    source: str
    status: SourceStatus
    reason: str = ""
    fallback_active: bool = False
    read_only_notice: str = ""


@dataclass(frozen=True)
class InboxEntry:
    id: str
    session_id: str
    job_id: str
    job_name: str
    delivered_at: float
    preview: str
    unread: bool
    running: bool
    continued: bool = False
    source: str = "gateway"
    can_mark_read: bool = True
    can_continue: bool = False
    profile: str = "default"


@dataclass(frozen=True)
class InboxProjection:
    items: tuple[InboxEntry, ...]
    unread_count: int
    source_state: SourceState
    read_only_fallback: bool = False
    profile: str = "default"


@dataclass(frozen=True)
class IncidentRecord:
    id: str
    job_id: str
    error_sig: str
    state: str
    failure_type: str
    first_seen_at: float | None
    last_seen_at: float | None
    error: str
    output_file: str = ""
    commit_sha: str = ""
    profile: str = "default"


@dataclass(frozen=True)
class ExecutionRecord:
    execution_id: str
    job_id: str
    status: str
    source: str
    started_at: float | None
    ended_at: float | None
    error: str = ""
    delivery_outcome: str = ""
    scheduled_instant: str = ""
    commit_sha: str = ""
    profile: str = "default"


@dataclass(frozen=True)
class SuggestionRecord:
    id: str
    title: str
    description: str
    source: str
    dedup_key: str
    status: str
    created_at: float | None
    profile: str = "default"


@dataclass(frozen=True)
class WatchSignalRecord:
    id: str
    job_id: str
    job_name: str
    health: str
    summary: str
    profile: str = "default"
    last_run_at: float | None = None


@dataclass(frozen=True)
class ConduitInboxRecord:
    id: str
    device: str
    kind: str
    source: str
    title: str
    text: str
    at_utc: float | None
    encrypted_or_unavailable: bool = False


@dataclass(frozen=True)
class SignalsProjection:
    watches: tuple[WatchSignalRecord, ...] = ()
    incidents: tuple[IncidentRecord, ...] = ()
    executions: tuple[ExecutionRecord, ...] = ()
    suggestions: tuple[SuggestionRecord, ...] = ()
    conduit_events: tuple[ConduitInboxRecord, ...] = ()
    plugin_status: Mapping[str, Any] | None = None
    plugin_dag_state: Mapping[str, Any] | None = None
    plugin_work_board: Mapping[str, Any] | None = None
    source_states: tuple[SourceState, ...] = ()
    profile: str = "default"


@dataclass(frozen=True)
class ArtifactEntry:
    id: str
    kind: Literal["transcript_media", "tool_output", "kanban_attachment", "conduit_page"]
    title: str
    source: str
    created_at: float | None
    content_type: str = "text/plain"
    size_bytes: int | None = None
    oversized: bool = False
    preview_text: str = ""
    preview_truncated: bool = False
    reference_path: str = ""
    session_id: str = ""
    task_id: str = ""
    profile: str = "default"


@dataclass(frozen=True)
class ArtifactsProjection:
    items: tuple[ArtifactEntry, ...] = ()
    source_states: tuple[SourceState, ...] = ()
    profile: str = "default"


def sanitize_inert_text(
    text: Any,
    *,
    max_chars: int = MAX_TEXT,
    max_lines: int = MAX_LINES,
) -> tuple[str, bool]:
    """Strip terminal escapes, control chars, NUL, and bidi controls; enforce char/line caps."""
    if text is None:
        return "", False
    raw = strip_escapes(str(text))
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = normalized.split("\n")
    truncated = False
    if len(raw_lines) > max_lines:
        raw_lines = raw_lines[:max_lines]
        truncated = True
    cleaned_lines = [clean_text(line) for line in raw_lines]
    joined = "\n".join(cleaned_lines)
    if len(joined) > max_chars:
        joined = joined[:max_chars]
        truncated = True
    return joined, truncated


def sanitize_inline(text: Any, *, max_chars: int = 240) -> str:
    """Return a single-line inert display string."""
    if text is None:
        return ""
    cleaned = clean_text(strip_escapes(str(text)).replace("\r", " ").replace("\n", " "))
    collapsed = " ".join(cleaned.split())
    if len(collapsed) > max_chars:
        return collapsed[:max_chars]
    return collapsed


def parse_strict_iso_timestamp(value: Any) -> float | None:
    """Parse a Unix epoch number or strict ISO-8601 timestamp into a UTC epoch float."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            num = float(value)
        except OverflowError:  # a JSON integer past what a float holds
            return None
        if not math.isfinite(num):
            return None
        if num == 0.0:
            return 0.0
        return num if _EPOCH_MIN <= num <= _EPOCH_MAX else None
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        # Numeric string fallback only when purely decimal.
        try:
            num = float(raw)
        except ValueError:
            num = math.nan
        if math.isfinite(num):
            if num == 0.0:
                return 0.0
            return num if _EPOCH_MIN <= num <= _EPOCH_MAX else None
        iso_text = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
        try:
            parsed = strict_fromisoformat(iso_text)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        try:
            ts = parsed.timestamp()
        except (OSError, OverflowError, ValueError):
            return None
        return ts if math.isfinite(ts) and _EPOCH_MIN <= ts <= _EPOCH_MAX else None
    return None


def inspect_canonical_scope(
    home: Path | None,
    *,
    profile: str = "default",
    principal: str = "",
    connection_epoch: str = "",
    expected_epoch: str = "",
    expected_inode: tuple[int, int] | None = None,
    profile_subdir: bool = False,
) -> InspectionVerdict:
    """Fail-closed canonical root, profile, and epoch inspection fencing."""
    clean_profile = profile if isinstance(profile, str) else ""
    if not clean_profile or not _PROFILE_RE.fullmatch(clean_profile):
        return InspectionVerdict(
            outcome="INVALID",
            profile=clean_profile,
            principal=principal,
            connection_epoch=connection_epoch,
            reason="invalid_profile_name",
        )
    if expected_epoch and connection_epoch != expected_epoch:
        return InspectionVerdict(
            outcome="ROTATED",
            profile=clean_profile,
            principal=principal,
            connection_epoch=connection_epoch,
            reason="connection_epoch_rotated",
        )
    if home is None:
        return InspectionVerdict(
            outcome="UNAVAILABLE",
            profile=clean_profile,
            principal=principal,
            connection_epoch=connection_epoch,
            reason="home_unset",
        )

    target = home / "profiles" / clean_profile if (profile_subdir and clean_profile != "default") else home
    named_path = (profile_subdir and clean_profile != "default") or target.parent.name == "profiles"
    if named_path:
        try:
            # lstat preserves permission errors that Path.is_symlink can suppress.
            linked = False
            for component in (target.parent, target):
                try:
                    linked = stat.S_ISLNK(component.lstat().st_mode)
                except FileNotFoundError:
                    break
                if linked:
                    break
            if target.name != clean_profile or linked:
                return InspectionVerdict(
                    outcome="INVALID",
                    profile=clean_profile,
                    principal=principal,
                    connection_epoch=connection_epoch,
                    reason="invalid_profile_topology",
                )
        except OSError:
            return InspectionVerdict(
                outcome="UNAVAILABLE",
                profile=clean_profile,
                principal=principal,
                connection_epoch=connection_epoch,
                reason="profile_stat_failed",
            )

    canonical_tombstone: Path | None = None
    if named_path:
        canonical_tombstone = target.parent / ".deleted" / clean_profile

    try:
        st = os.stat(target)
    except FileNotFoundError:
        if canonical_tombstone is not None:
            try:
                canonical_tombstone.lstat()
            except FileNotFoundError:
                pass
            except OSError:
                return InspectionVerdict(
                    outcome="UNAVAILABLE",
                    profile=clean_profile,
                    principal=principal,
                    connection_epoch=connection_epoch,
                    reason="tombstone_check_failed",
                )
            else:
                return InspectionVerdict(
                    outcome="ABSENT", profile=clean_profile, principal=principal,
                    connection_epoch=connection_epoch, reason="profile_deleted_tombstone",
                )
        return InspectionVerdict(
            outcome="ABSENT",
            profile=clean_profile,
            principal=principal,
            connection_epoch=connection_epoch,
            reason="root_absent",
        )
    except OSError as exc:
        return InspectionVerdict(
            outcome="UNAVAILABLE",
            profile=clean_profile,
            principal=principal,
            connection_epoch=connection_epoch,
            reason=f"root_unreadable:{type(exc).__name__}",
        )

    if not stat.S_ISDIR(st.st_mode):
        return InspectionVerdict(
            outcome="INVALID",
            profile=clean_profile,
            principal=principal,
            connection_epoch=connection_epoch,
            reason="root_not_directory",
        )

    tombstone_paths: list[Path] = [target / name for name in _TOMBSTONE_NAMES]
    if canonical_tombstone is not None:
        tombstone_paths.append(canonical_tombstone)
    for tombstone_path in tombstone_paths:
        try:
            tombstone_path.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            return InspectionVerdict(
                outcome="UNAVAILABLE",
                profile=clean_profile,
                principal=principal,
                connection_epoch=connection_epoch,
                reason="tombstone_check_failed",
            )
        return InspectionVerdict(
            outcome="ABSENT", profile=clean_profile, principal=principal,
            connection_epoch=connection_epoch, reason="profile_deleted_tombstone",
        )

    try:
        target = target.resolve(strict=True)
    except (OSError, RuntimeError):
        return InspectionVerdict(
            outcome="UNAVAILABLE", profile=clean_profile, principal=principal,
            connection_epoch=connection_epoch, reason="root_resolution_failed",
        )
    inode = (st.st_dev, st.st_ino)
    if expected_inode is not None and inode != expected_inode:
        return InspectionVerdict(
            outcome="REPLACED",
            profile=clean_profile,
            principal=principal,
            connection_epoch=connection_epoch,
            resolved_root=target,
            root_inode=inode,
            reason="root_inode_replaced",
        )

    return InspectionVerdict(
        outcome="RESOLVED",
        profile=clean_profile,
        principal=principal,
        connection_epoch=connection_epoch,
        resolved_root=target,
        root_inode=inode,
    )


def _db_sidecars(path: Path) -> set[str]:
    sidecars = set()
    for suffix in ("-wal", "-shm", "-journal"):
        try:
            info = path.with_name(path.name + suffix).lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode):
            raise OSError("not a regular SQLite sidecar")
        sidecars.add(suffix)
    return sidecars


def _classify_sqlite_error(error: sqlite3.Error) -> str:
    code = getattr(error, "sqlite_errorcode", None)
    if code is not None and (code & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        return "database_locked"
    msg = str(error).lower()
    if "locked" in msg or "busy" in msg:
        return "database_locked"
    if "not a database" in msg or "malformed" in msg or "corrupt" in msg:
        return "database_corrupt"
    if "no such table" in msg:
        return "schema_missing"
    if code is not None and (code & 0xFF) == sqlite3.SQLITE_READONLY:  # a crashed writer's journal to roll back
        return "database_requires_recovery"
    return "database_unavailable"


def _open_readonly_db(
    path: Path,
    *,
    timeout: float = DB_BUSY_TIMEOUT_SECONDS,
) -> tuple[sqlite3.Connection | None, str, SourceStatus]:
    """Open an existing regular SQLite database read-only, by the bot board's rule (`_no_connection_open`).

    Immutable when nothing has it open. Half a WAL pair is refused, since a ``mode=ro`` open would create the
    other half; a ``-journal`` alone is a rollback-journal writer at work, which SQLite's own locks handle.
    """
    try:
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None, "file_absent", "absent"
        if stat.S_ISLNK(info.st_mode):
            return None, "symlink_rejected", "source_unavailable"
        if not stat.S_ISREG(info.st_mode):
            return None, "not_a_regular_file", "source_unavailable"
        sidecars = _db_sidecars(path)
        if len(sidecars & {"-wal", "-shm"}) == 1:
            return None, "database_requires_recovery", "source_unavailable"
        conn = connect_readonly(path, timeout=timeout, immutable=_no_connection_open(path))
    except OSError:
        return None, "file_unreadable", "source_unavailable"
    except sqlite3.Error as error:
        return None, _classify_sqlite_error(error), "source_unavailable"
    conn.text_factory = lambda raw: raw.decode("utf-8", "replace")
    return conn, "", "ok"


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    return {str(row[1]) for row in rows}


def _bounded_read_text(path: Path, *, max_bytes: int = MAX_JSON_BYTES) -> tuple[str | None, str]:
    """Read a regular non-symlink file up to ``max_bytes``."""
    try:
        if path.is_symlink():
            return None, "symlink_rejected"
        if not path.exists():
            return None, "file_absent"
        if not path.is_file():
            return None, "not_a_regular_file"
        with path.open("rb") as handle:
            raw = handle.read(max_bytes + 1)
    except OSError:
        return None, "file_unreadable"
    if len(raw) > max_bytes:
        return None, "file_too_large"
    return raw.decode("utf-8", "replace"), ""


def _html_to_inert_text(raw_html: str) -> str:
    """Convert untrusted HTML into plain text before escape/control stripping."""
    without_scripts = _HTML_SCRIPT_STYLE_RE.sub(" ", raw_html)
    # Past the last ">" no tag can close; looking for one from every "<" there would be quadratic.
    end = without_scripts.rfind(">") + 1
    return html.unescape(_HTML_TAG_RE.sub(" ", without_scripts[:end]) + without_scripts[end:])


def parse_inbox_rpc_result(
    payload: Mapping[str, Any],
    *,
    profile: str = "default",
    limit: int = DEFAULT_INBOX_LIMIT,
) -> InboxProjection:
    """Normalize a stock Hermes ``inbox.list`` RPC response into inert ``InboxEntry`` items."""
    clamped_limit = min(max(1, int(limit)), MAX_INBOX_ITEMS)
    raw_items = payload.get("items")
    if not isinstance(raw_items, list):
        return InboxProjection(
            items=(),
            unread_count=0,
            source_state=SourceState(
                source="inbox_rpc",
                status="source_unavailable",
                reason="invalid_rpc_payload",
            ),
            read_only_fallback=False,
            profile=profile,
        )

    entries: list[InboxEntry] = []
    for raw in raw_items[:clamped_limit]:
        if not isinstance(raw, Mapping):
            continue
        session_id = sanitize_inline(raw.get("session_id"), max_chars=160)
        if not session_id:
            continue
        job_id = sanitize_inline(raw.get("job_id"), max_chars=160)
        job_name = sanitize_inline(raw.get("job_name") or job_id or session_id, max_chars=160)
        delivered_at = parse_strict_iso_timestamp(raw.get("delivered_at"))
        preview, _ = sanitize_inert_text(raw.get("preview"), max_chars=MAX_TEXT, max_lines=MAX_LINES)
        unread = bool(raw.get("unread"))
        running = bool(raw.get("running"))
        entries.append(
            InboxEntry(
                id=session_id,
                session_id=session_id,
                job_id=job_id,
                job_name=job_name,
                delivered_at=delivered_at if delivered_at is not None else 0.0,
                preview=preview,
                unread=unread,
                running=running,
                continued=False,
                source="gateway",
                can_mark_read=True,
                can_continue=False,
                profile=profile,
            )
        )

    entries.sort(key=lambda item: (-item.delivered_at, item.id))
    raw_unread = payload.get("unread_count")
    if isinstance(raw_unread, int) and not isinstance(raw_unread, bool) and raw_unread >= 0:
        unread_count = raw_unread
    else:
        unread_count = sum(1 for item in entries if item.unread)

    return InboxProjection(
        items=tuple(entries),
        unread_count=unread_count,
        source_state=SourceState(source="inbox_rpc", status="ok"),
        read_only_fallback=False,
        profile=profile,
    )


def read_inbox_sqlite(
    home: Path,
    *,
    profile: str = "default",
    limit: int = DEFAULT_INBOX_LIMIT,
    timeout: float = DB_BUSY_TIMEOUT_SECONDS,
) -> InboxProjection:
    """Bounded read-only ``state.db`` fallback for Cron Inbox when gateway RPC is unavailable."""
    clamped_limit = min(max(1, int(limit)), MAX_INBOX_ITEMS)
    notice = "Read-only local fallback: mark-read requires a connected gateway."
    db_path = home / "state.db"
    conn, reason, status = _open_readonly_db(db_path, timeout=timeout)
    if conn is None:
        return InboxProjection(
            items=(),
            unread_count=0,
            source_state=SourceState(
                source="inbox_sqlite",
                status=status,
                reason=reason,
                fallback_active=True,
                read_only_notice=notice,
            ),
            read_only_fallback=True,
            profile=profile,
        )

    try:
        cols = _table_columns(conn, "sessions")
        if not cols:
            return InboxProjection(
                items=(),
                unread_count=0,
                source_state=SourceState(
                    source="inbox_sqlite",
                    status="absent",
                    reason="no_sessions_table",
                    fallback_active=True,
                    read_only_notice=notice,
                ),
                read_only_fallback=True,
                profile=profile,
            )
        if "id" not in cols or "model_config" not in cols:
            return InboxProjection(
                items=(),
                unread_count=0,
                source_state=SourceState(
                    source="inbox_sqlite",
                    status="source_unavailable",
                    reason="sessions_schema_incompatible",
                    fallback_active=True,
                    read_only_notice=notice,
                ),
                read_only_fallback=True,
                profile=profile,
            )

        msg_cols = _table_columns(conn, "messages")
        has_msg_ts = "session_id" in msg_cols and "timestamp" in msg_cols

        select_parts = [
            "id",
            "model_config",
            "started_at" if "started_at" in cols else "NULL AS started_at",
            "ended_at" if "ended_at" in cols else "NULL AS ended_at",
            "last_activity_at" if "last_activity_at" in cols else "NULL AS last_activity_at",
            "last_read_at" if "last_read_at" in cols else "NULL AS last_read_at",
        ]
        marker_json = f"json_extract((CASE WHEN json_valid(model_config) THEN model_config ELSE json_object() END), '$.{INBOX_MARKER}')"
        where_parts = [f"{marker_json} IS NOT NULL"]
        if "end_reason" in cols:
            where_parts.append("COALESCE(end_reason, '') != 'compression'")
        order_expr = "started_at" if "started_at" in cols else "id"  # stock `recent_model_config_key_ids`
        sql = (
            f"SELECT {', '.join(select_parts)} FROM sessions "
            f"WHERE {' AND '.join(where_parts)} "
            f"ORDER BY {order_expr} DESC LIMIT ?"
        )
        rows = conn.execute(sql, (MAX_INBOX_ITEMS,)).fetchall()

        latest_msg_ts: dict[str, float] = {}
        if has_msg_ts and rows:
            sids = [str(row[0]) for row in rows if row[0]]
            if sids:
                placeholders = ",".join("?" for _ in sids)
                # Hermes recency includes archived messages and ignores damaged timestamp cells.
                msg_sql = (
                    f"SELECT session_id, MAX(timestamp) FROM messages "
                    f"WHERE session_id IN ({placeholders}) AND typeof(timestamp) IN ('real', 'integer') "
                    "AND timestamp BETWEEN ? AND ? GROUP BY session_id"
                )
                for sid, ts in conn.execute(msg_sql, (*sids, _EPOCH_MIN, _EPOCH_MAX)).fetchall():
                    parsed_ts = parse_strict_iso_timestamp(ts)
                    if parsed_ts is not None:
                        latest_msg_ts[str(sid)] = parsed_ts
    except sqlite3.Error as error:
        return InboxProjection(
            items=(),
            unread_count=0,
            source_state=SourceState(
                source="inbox_sqlite",
                status="source_unavailable",
                reason=_classify_sqlite_error(error),
                fallback_active=True,
                read_only_notice=notice,
            ),
            read_only_fallback=True,
            profile=profile,
        )
    finally:
        conn.close()

    entries: list[InboxEntry] = []
    for sid_raw, mc_raw, started_raw, ended_raw, last_act_raw, last_read_raw in rows:
        session_id = sanitize_inline(sid_raw, max_chars=160)
        if not session_id or not isinstance(mc_raw, str):
            continue
        try:
            mc = json.loads(mc_raw)
        except (ValueError, RecursionError):
            continue
        if not isinstance(mc, Mapping):
            continue
        marker = mc.get(INBOX_MARKER)
        if not isinstance(marker, Mapping):
            continue

        continued = bool(mc.get(INBOX_CONTINUED_MARKER))
        started_ts = parse_strict_iso_timestamp(started_raw)
        last_act_ts = parse_strict_iso_timestamp(last_act_raw)
        msg_ts = latest_msg_ts.get(str(sid_raw))
        activity_candidates = [ts for ts in (last_act_ts, msg_ts) if ts is not None and ts > 0.0]
        freshest = max(activity_candidates, default=started_ts or 0.0)

        last_read_ts = parse_strict_iso_timestamp(last_read_raw)
        if continued:
            # Stock `session_inbox._item`: a continued item is unread only after an explicit mark-unread (0).
            unread = last_read_ts == 0.0
        elif last_read_raw is None or last_read_ts is None:
            unread = False
        elif last_read_ts == 0.0:
            unread = True
        else:
            unread = freshest > last_read_ts

        delivered_ts = parse_strict_iso_timestamp(marker.get("delivered_at"))
        job_id = sanitize_inline(marker.get("job_id"), max_chars=160)
        job_name = sanitize_inline(marker.get("job_name") or job_id or session_id, max_chars=160)
        preview, _ = sanitize_inert_text(marker.get("preview"), max_chars=MAX_TEXT, max_lines=MAX_LINES)
        running = ended_raw is None and not continued

        entries.append(
            InboxEntry(
                id=session_id,
                session_id=session_id,
                job_id=job_id,
                job_name=job_name,
                delivered_at=delivered_ts if delivered_ts is not None else freshest,
                preview=preview,
                unread=unread,
                running=running,
                continued=continued,
                source="sqlite_fallback",
                can_mark_read=False,
                can_continue=False,
                profile=profile,
            )
        )

    entries.sort(key=lambda item: (-item.delivered_at, item.id))
    unread_count = sum(1 for item in entries if item.unread)
    return InboxProjection(
        items=tuple(entries[:clamped_limit]),
        unread_count=unread_count,
        source_state=SourceState(
            source="inbox_sqlite",
            status="ok",
            fallback_active=True,
            read_only_notice=notice,
        ),
        read_only_fallback=True,
        profile=profile,
    )


def _cron_db_path(home: Path) -> tuple[Path | None, str, SourceStatus]:
    cron_dir = home / "cron"
    try:
        if cron_dir.is_symlink():
            return None, "cron_dir_symlink", "source_unavailable"
        if not cron_dir.exists():
            return None, "cron_dir_absent", "absent"
        if not cron_dir.is_dir():
            return None, "cron_not_directory", "source_unavailable"
    except OSError:
        return None, "cron_dir_unreadable", "source_unavailable"
    return cron_dir / "executions.db", "", "ok"


def read_cron_incidents(
    home: Path,
    *,
    profile: str = "default",
    limit: int = MAX_INCIDENTS,
    timeout: float = DB_BUSY_TIMEOUT_SECONDS,
) -> tuple[tuple[IncidentRecord, ...], SourceState]:
    """Read durable ``cron_incidents`` rows from ``<home>/cron/executions.db`` read-only."""
    clamped = min(max(1, int(limit)), MAX_INCIDENTS)
    db_path, reason, status = _cron_db_path(home)
    if db_path is None:
        return (), SourceState(source="cron_incidents", status=status, reason=reason)
    conn, reason, status = _open_readonly_db(db_path, timeout=timeout)
    if conn is None:
        return (), SourceState(source="cron_incidents", status=status, reason=reason)

    try:
        cols = _table_columns(conn, "cron_incidents")
        if not cols:
            return (), SourceState(source="cron_incidents", status="absent", reason="no_cron_incidents_table")
        required = {"id", "job_id", "error_sig", "state"}
        if not required.issubset(cols):
            return (), SourceState(
                source="cron_incidents",
                status="source_unavailable",
                reason="cron_incidents_schema_incomplete",
            )
        select_cols = [
            "id",
            "job_id",
            "error_sig",
            "state",
            "failure_type" if "failure_type" in cols else "'unknown' AS failure_type",
            "first_seen_at" if "first_seen_at" in cols else "NULL AS first_seen_at",
            "last_seen_at" if "last_seen_at" in cols else "NULL AS last_seen_at",
            "error" if "error" in cols else "'' AS error",
            "output_file" if "output_file" in cols else "'' AS output_file",
            "commit_sha" if "commit_sha" in cols else "'' AS commit_sha",
        ]
        order_col = "last_seen_at" if "last_seen_at" in cols else "id"
        sql = f"SELECT {', '.join(select_cols)} FROM cron_incidents ORDER BY {order_col} DESC LIMIT ?"
        rows = conn.execute(sql, (clamped,)).fetchall()
    except sqlite3.Error as error:
        return (), SourceState(
            source="cron_incidents",
            status="source_unavailable",
            reason=_classify_sqlite_error(error),
        )
    finally:
        conn.close()

    records: list[IncidentRecord] = []
    for inc_id, job_id, error_sig, state, failure_type, first_seen, last_seen, error_text, output_file, commit_sha in rows:
        clean_id = sanitize_inline(inc_id, max_chars=160)
        if not clean_id:
            continue
        clean_err, _ = sanitize_inert_text(error_text, max_chars=MAX_TEXT, max_lines=MAX_LINES)
        records.append(
            IncidentRecord(
                id=clean_id,
                job_id=sanitize_inline(job_id, max_chars=160),
                error_sig=sanitize_inline(error_sig, max_chars=160),
                state=sanitize_inline(state, max_chars=40).lower() or "detected",
                failure_type=sanitize_inline(failure_type, max_chars=60) or "unknown",
                first_seen_at=parse_strict_iso_timestamp(first_seen),
                last_seen_at=parse_strict_iso_timestamp(last_seen),
                error=clean_err,
                output_file=sanitize_inline(output_file, max_chars=260),
                commit_sha=sanitize_inline(commit_sha, max_chars=80),
                profile=profile,
            )
        )
    return tuple(records), SourceState(source="cron_incidents", status="ok")


def read_cron_executions(
    home: Path,
    *,
    profile: str = "default",
    limit: int = MAX_EXECUTIONS,
    timeout: float = DB_BUSY_TIMEOUT_SECONDS,
) -> tuple[tuple[ExecutionRecord, ...], SourceState]:
    """Read durable cron ``executions`` ledger read-only, preserving distinct ``execution_id``s."""
    clamped = min(max(1, int(limit)), MAX_EXECUTIONS)
    db_path, reason, status = _cron_db_path(home)
    if db_path is None:
        return (), SourceState(source="cron_executions", status=status, reason=reason)
    conn, reason, status = _open_readonly_db(db_path, timeout=timeout)
    if conn is None:
        return (), SourceState(source="cron_executions", status=status, reason=reason)

    try:
        cols = _table_columns(conn, "executions")
        if not cols:
            return (), SourceState(source="cron_executions", status="absent", reason="no_executions_table")
        if not {"id", "job_id", "status"}.issubset(cols):
            return (), SourceState(
                source="cron_executions",
                status="source_unavailable",
                reason="executions_schema_incomplete",
            )
        end_col = "finished_at" if "finished_at" in cols else ("ended_at" if "ended_at" in cols else None)
        select_cols = [
            "id",
            "job_id",
            "status",
            "source" if "source" in cols else "'' AS source",
            "started_at" if "started_at" in cols else "NULL AS started_at",
            f"{end_col} AS ended_at" if end_col else "NULL AS ended_at",
            "error" if "error" in cols else "'' AS error",
            "delivery_outcome" if "delivery_outcome" in cols else "'' AS delivery_outcome",
            "scheduled_instant" if "scheduled_instant" in cols else "'' AS scheduled_instant",
            "commit_sha" if "commit_sha" in cols else "'' AS commit_sha",
        ]
        if end_col and "started_at" in cols:
            order_col = f"COALESCE({end_col}, started_at)"
        elif end_col:
            order_col = end_col
        elif "started_at" in cols:
            order_col = "started_at"
        else:
            order_col = "id"
        sql = f"SELECT {', '.join(select_cols)} FROM executions ORDER BY {order_col} DESC LIMIT ?"
        rows = conn.execute(sql, (clamped,)).fetchall()
    except sqlite3.Error as error:
        return (), SourceState(
            source="cron_executions",
            status="source_unavailable",
            reason=_classify_sqlite_error(error),
        )
    finally:
        conn.close()

    records: list[ExecutionRecord] = []
    for exec_id, job_id, st, src, started, ended, err, delivery, scheduled, commit_sha in rows:
        clean_id = sanitize_inline(exec_id, max_chars=160)
        if not clean_id:
            continue
        clean_err, _ = sanitize_inert_text(err, max_chars=MAX_TEXT, max_lines=MAX_LINES)
        records.append(
            ExecutionRecord(
                execution_id=clean_id,
                job_id=sanitize_inline(job_id, max_chars=160),
                status=sanitize_inline(st, max_chars=40).lower(),
                source=sanitize_inline(src, max_chars=60),
                started_at=parse_strict_iso_timestamp(started),
                ended_at=parse_strict_iso_timestamp(ended),
                error=clean_err,
                delivery_outcome=sanitize_inline(delivery, max_chars=60).lower(),
                scheduled_instant=sanitize_inline(scheduled, max_chars=64),
                commit_sha=sanitize_inline(commit_sha, max_chars=80),
                profile=profile,
            )
        )
    return tuple(records), SourceState(source="cron_executions", status="ok")


def read_cron_suggestions(
    home: Path,
    *,
    profile: str = "default",
    max_pending: int = MAX_PENDING_SUGGESTIONS,
) -> tuple[tuple[SuggestionRecord, ...], SourceState]:
    """Read pending consent-first suggestions from ``<home>/cron/suggestions.json`` (cap 5)."""
    cap = min(max(1, int(max_pending)), MAX_PENDING_SUGGESTIONS)
    cron_dir = home / "cron"
    try:
        if cron_dir.is_symlink():
            return (), SourceState(source="cron_suggestions", status="source_unavailable", reason="cron_dir_symlink")
    except OSError:
        return (), SourceState(source="cron_suggestions", status="source_unavailable", reason="cron_dir_unreadable")

    path = cron_dir / "suggestions.json"
    raw_text, reason = _bounded_read_text(path, max_bytes=MAX_JSON_BYTES)
    if raw_text is None:
        status: SourceStatus = "absent" if reason == "file_absent" else "source_unavailable"
        return (), SourceState(source="cron_suggestions", status=status, reason=reason)

    try:
        parsed = json.loads(raw_text)
    except (ValueError, RecursionError):
        return (), SourceState(
            source="cron_suggestions",
            status="source_unavailable",
            reason="malformed_suggestions_json",
        )

    if isinstance(parsed, list):
        items = parsed
    elif isinstance(parsed, Mapping) and isinstance(parsed.get("suggestions"), list):
        items = parsed["suggestions"]
    else:
        return (), SourceState(
            source="cron_suggestions",
            status="source_unavailable",
            reason="unexpected_suggestions_shape",
        )

    pending: list[SuggestionRecord] = []
    for entry in items:
        if not isinstance(entry, Mapping):
            continue
        status_str = sanitize_inline(entry.get("status") or "pending", max_chars=32).lower()
        if status_str != "pending":
            continue
        sid = sanitize_inline(entry.get("id"), max_chars=160)
        title = sanitize_inline(entry.get("title"), max_chars=200)
        if not sid or not title:
            continue
        desc, _ = sanitize_inert_text(entry.get("description"), max_chars=MAX_TEXT, max_lines=MAX_LINES)
        pending.append(
            SuggestionRecord(
                id=sid,
                title=title,
                description=desc,
                source=sanitize_inline(entry.get("source"), max_chars=40) or "catalog",
                dedup_key=sanitize_inline(entry.get("dedup_key") or sid, max_chars=160),
                status="pending",
                created_at=parse_strict_iso_timestamp(entry.get("created_at")),
                profile=profile,
            )
        )
        if len(pending) >= cap:
            break
    return tuple(pending), SourceState(source="cron_suggestions", status="ok")


def read_watches_signals(
    home: Path,
    *,
    profile: str = "default",
) -> tuple[tuple[WatchSignalRecord, ...], SourceState]:
    """Project existing OMH cron-proof / watch health without duplicating monitor semantics."""
    try:
        payload = cron_proof_payload(home)
        raw_profiles = payload.get("profiles") if isinstance(payload, Mapping) else ()
        available_names = {
            str(entry.get("profile") or "")
            for entry in (raw_profiles or ())
            if isinstance(entry, Mapping)
        }
        if home.parent.name == "profiles" and home.name in available_names:
            filter_profile: str | None = home.name
        elif profile in available_names:
            filter_profile = profile
        elif profile != "default" and (home.parent.name == "profiles" or (home / "profiles").is_dir()):
            return (), SourceState(source="watches", status="absent", reason="profile_watches_absent")
        elif "default" in available_names:
            filter_profile = "default"
        else:
            filter_profile = None
        view = build_watches_view(payload, profile=filter_profile)
    except (OSError, ValueError, sqlite3.Error, KeyError, TypeError):
        return (), SourceState(
            source="watches",
            status="source_unavailable",
            reason="watches_projection_failed",
        )

    profiles_list = view.get("profiles") if isinstance(view, Mapping) else None
    if not isinstance(profiles_list, Sequence) or isinstance(profiles_list, (str, bytes)):
        return (), SourceState(source="watches", status="absent", reason="no_watch_profiles")

    watches: list[WatchSignalRecord] = []
    unreadable_reasons: list[str] = []
    saw_ledger = False
    relabel_profile = filter_profile == "default" and profile != "default"

    for prof in profiles_list:
        if not isinstance(prof, Mapping):
            continue
        prof_state = str(prof.get("state") or "")
        if prof_state == "unreadable":
            unreadable_reasons.append(sanitize_inline(prof.get("error") or "watches_unreadable", max_chars=120))
            continue
        if prof_state == "ok":
            saw_ledger = True
        jobs = prof.get("jobs")
        if not isinstance(jobs, Sequence) or isinstance(jobs, (str, bytes)):
            continue
        for job in jobs:
            if len(watches) >= MAX_INCIDENTS:
                break
            if not isinstance(job, Mapping):
                continue
            job_id = sanitize_inline(job.get("id") or job.get("job_id"), max_chars=160)
            job_name = sanitize_inline(job.get("name") or job_id, max_chars=160)
            if not job_id and not job_name:
                continue
            health = sanitize_inline(
                job.get("consumer_health") or job.get("health_state") or "healthy_quiet",
                max_chars=40,
            )
            summary = sanitize_inline(
                job.get("subtext") or job.get("last_error") or health,
                max_chars=240,
            )
            raw_prof = sanitize_inline(job.get("profile") or prof.get("profile") or profile, max_chars=64)
            job_profile = profile if relabel_profile else (raw_prof or profile)
            last_run = parse_strict_iso_timestamp(job.get("last_run_at") or job.get("last_run"))
            watches.append(
                WatchSignalRecord(
                    id=f"{job_profile}:{job_id or job_name}",
                    job_id=job_id or job_name,
                    job_name=job_name or job_id,
                    health=health,
                    summary=summary,
                    profile=job_profile,
                    last_run_at=last_run,
                )
            )

    if unreadable_reasons and not watches:
        return (), SourceState(
            source="watches",
            status="source_unavailable",
            reason=unreadable_reasons[0],
        )
    if not watches and not saw_ledger:
        return (), SourceState(source="watches", status="absent", reason="no_cron_ledger")
    return tuple(watches), SourceState(
        source="watches",
        status="ok",
        reason=unreadable_reasons[0] if unreadable_reasons else "",
    )


def read_conduit_inbox(
    home: Path,
    *,
    profile: str = "default",
    limit: int = MAX_CONDUIT_EVENTS,
    timeout: float = DB_BUSY_TIMEOUT_SECONDS,
) -> tuple[tuple[ConduitInboxRecord, ...], SourceState]:
    """Optional read-only projection of ``<home>/conduit-inbox.sqlite3`` when present."""
    clamped = min(max(1, int(limit)), MAX_CONDUIT_EVENTS)
    db_path = home / "conduit-inbox.sqlite3"
    conn, reason, status = _open_readonly_db(db_path, timeout=timeout)
    if conn is None:
        return (), SourceState(source="conduit_inbox", status=status, reason=reason)

    try:
        cols = _table_columns(conn, "events")
        if not cols:
            return (), SourceState(source="conduit_inbox", status="absent", reason="no_events_table")
        if not {"device", "id"}.issubset(cols):
            return (), SourceState(
                source="conduit_inbox",
                status="source_unavailable",
                reason="conduit_events_schema_incomplete",
            )
        select_cols = [
            "device",
            "id",
            "kind" if "kind" in cols else "'' AS kind",
            "at_utc" if "at_utc" in cols else "NULL AS at_utc",
            "source" if "source" in cols else "'' AS source",
            "title" if "title" in cols else "'' AS title",
            "text" if "text" in cols else "'' AS text",
        ]
        order_col = "at_utc" if "at_utc" in cols else "id"
        sql = f"SELECT {', '.join(select_cols)} FROM events ORDER BY {order_col} DESC LIMIT ?"
        rows = conn.execute(sql, (clamped,)).fetchall()
    except sqlite3.Error as error:
        return (), SourceState(
            source="conduit_inbox",
            status="source_unavailable",
            reason=_classify_sqlite_error(error),
        )
    finally:
        conn.close()

    records: list[ConduitInboxRecord] = []
    for device, ev_id, kind, at_utc, src, title, text in rows:
        dev_str = sanitize_inline(device, max_chars=80)
        id_str = sanitize_inline(ev_id, max_chars=120)
        if not dev_str or not id_str:
            continue
        is_binary_sealed = isinstance(text, (bytes, bytearray))
        if is_binary_sealed:
            inert_text = "[encrypted conduit payload]"
        else:
            inert_text, _ = sanitize_inert_text(text, max_chars=MAX_TEXT, max_lines=MAX_LINES)
        records.append(
            ConduitInboxRecord(
                id=f"{dev_str}:{id_str}",
                device=dev_str,
                kind=sanitize_inline(kind, max_chars=40),
                source=sanitize_inline(src, max_chars=80),
                title=sanitize_inline(title, max_chars=200),
                text=inert_text,
                at_utc=parse_strict_iso_timestamp(at_utc),
                encrypted_or_unavailable=is_binary_sealed,
            )
        )
    return tuple(records), SourceState(source="conduit_inbox", status="ok")


def read_signals_local(
    home: Path,
    *,
    profile: str = "default",
    plugin_status: Mapping[str, Any] | None = None,
    plugin_dag_state: Mapping[str, Any] | None = None,
    plugin_work_board: Mapping[str, Any] | None = None,
    extra_source_states: Sequence[SourceState] = (),
    timeout: float = DB_BUSY_TIMEOUT_SECONDS,
) -> SignalsProjection:
    """Read all local Signal sources (watches, incidents, executions, suggestions, optional Conduit)."""
    watches, watches_state = read_watches_signals(home, profile=profile)
    incidents, incidents_state = read_cron_incidents(home, profile=profile, timeout=timeout)
    executions, executions_state = read_cron_executions(home, profile=profile, timeout=timeout)
    suggestions, suggestions_state = read_cron_suggestions(home, profile=profile)
    conduit_events, conduit_state = read_conduit_inbox(home, profile=profile, timeout=timeout)

    states = (
        watches_state,
        incidents_state,
        executions_state,
        suggestions_state,
        conduit_state,
        *tuple(extra_source_states),
    )
    return SignalsProjection(
        watches=watches,
        incidents=incidents,
        executions=executions,
        suggestions=suggestions,
        conduit_events=conduit_events,
        plugin_status=plugin_status,
        plugin_dag_state=plugin_dag_state,
        plugin_work_board=plugin_work_board,
        source_states=states,
        profile=profile,
    )


def _extract_media_refs(content: str) -> list[str]:
    """Extract MEDIA: lines outside fenced/inline code, rejecting NUL bytes."""
    masked = _FENCED_CODE_RE.sub("", content)
    masked = _INLINE_CODE_RE.sub("", masked)
    seen: set[str] = set()
    refs: list[str] = []
    for match in _MEDIA_LINE_RE.finditer(masked):
        candidate = match.group(1).strip()
        if not candidate or "\x00" in candidate:
            continue
        clean_ref = sanitize_inline(candidate, max_chars=260)
        if clean_ref and clean_ref not in seen:
            seen.add(clean_ref)
            refs.append(clean_ref)
    return refs


def read_transcript_artifacts(
    home: Path,
    *,
    profile: str = "default",
    limit: int = MAX_ARTIFACTS,
    timeout: float = DB_BUSY_TIMEOUT_SECONDS,
) -> tuple[tuple[ArtifactEntry, ...], SourceState]:
    """Read bounded ``MEDIA:`` lines and tool outputs from ``<home>/state.db`` ``messages``."""
    clamped = min(max(1, int(limit)), MAX_ARTIFACTS)
    db_path = home / "state.db"
    conn, reason, status = _open_readonly_db(db_path, timeout=timeout)
    if conn is None:
        return (), SourceState(source="transcript_artifacts", status=status, reason=reason)

    try:
        cols = _table_columns(conn, "messages")
        if not cols or not {"id", "session_id", "role", "content"}.issubset(cols):
            return (), SourceState(
                source="transcript_artifacts",
                status="absent" if not cols else "source_unavailable",
                reason="messages_schema_incompatible",
            )
        select_cols = [
            "id",
            "session_id",
            "role",
            "substr(content, 1, 16384) AS content",
            "length(CAST(content AS BLOB)) AS content_bytes",
            "tool_name" if "tool_name" in cols else "'' AS tool_name",
            "timestamp" if "timestamp" in cols else "NULL AS timestamp",
        ]
        where_parts = ["content IS NOT NULL", "content != ''"]
        if "active" in cols:
            where_parts.append("active = 1")
        where_parts.append("(role = 'tool' OR content LIKE '%MEDIA:%')")
        # What the session picker hides stays out of here too. Its source list does not apply: a scheduled run's
        # output belongs in Places.
        session_cols = _table_columns(conn, "sessions")
        shown = visible_session(session_cols)
        if "created_source" in session_cols:
            # Hermes' `_DELEGATE_CHILD_SQL`: an older subagent row has this and no `_delegate_from`. One the person
            # switched onto or continued with /new is their own chat.
            own = " AND ".join(
                "json_extract(CASE WHEN json_valid(s.model_config) THEN s.model_config ELSE '{}' END, "
                f"'$.{marker}') IS NULL" for marker in ("_reset_from", "_chat_adopted")
            ) if "model_config" in session_cols else "1"
            shown += f" AND NOT (COALESCE(s.created_source, '') = 'subagent' AND {own})"
        where_parts.append(f"EXISTS (SELECT 1 FROM sessions s WHERE s.id = messages.session_id{shown})")
        sql = (
            f"SELECT {', '.join(select_cols)} FROM messages "
            f"WHERE {' AND '.join(where_parts)} "
            f"ORDER BY id DESC LIMIT ?"
        )
        rows = conn.execute(sql, (MAX_TRANSCRIPT_MESSAGES_SCAN,)).fetchall()
    except sqlite3.Error as error:
        return (), SourceState(
            source="transcript_artifacts",
            status="source_unavailable",
            reason=_classify_sqlite_error(error),
        )
    finally:
        conn.close()

    artifacts: list[ArtifactEntry] = []
    for msg_id, sid, role, content, content_bytes, tool_name, ts in rows:
        if len(artifacts) >= clamped:
            break
        if not isinstance(content, str):
            continue
        clean_sid = sanitize_inline(sid, max_chars=160)
        created_at = parse_strict_iso_timestamp(ts)

        media_refs = _extract_media_refs(content)
        for idx, ref in enumerate(media_refs):
            if len(artifacts) >= clamped:
                break
            title = Path(ref).name or ref
            artifacts.append(
                ArtifactEntry(
                    id=f"transcript:{clean_sid}:{msg_id}:media:{idx}",
                    kind="transcript_media",
                    title=sanitize_inline(title, max_chars=160),
                    source="state.db",
                    created_at=created_at,
                    content_type=_guess_content_type(title),
                    preview_text=f"MEDIA: {ref}",
                    preview_truncated=False,
                    reference_path=ref,
                    session_id=clean_sid,
                    profile=profile,
                )
            )

        if str(role) == "tool" and len(artifacts) < clamped:
            clean_tool = sanitize_inline(tool_name or "tool", max_chars=120)
            preview, truncated = sanitize_inert_text(content, max_chars=MAX_TEXT, max_lines=MAX_LINES)
            artifacts.append(
                ArtifactEntry(
                    id=f"tool:{clean_sid}:{msg_id}",
                    kind="tool_output",
                    title=f"{clean_tool} output",
                    source="state.db",
                    created_at=created_at,
                    content_type="text/plain",
                    size_bytes=content_bytes,
                    preview_text=preview,
                    preview_truncated=truncated,
                    session_id=clean_sid,
                    profile=profile,
                )
            )

    return tuple(artifacts), SourceState(source="transcript_artifacts", status="ok")


def _guess_content_type(name: str, stored: Any = None) -> str:
    explicit = sanitize_inline(stored, max_chars=80)
    if explicit:
        return explicit
    guessed, _ = mimetypes.guess_type(name, strict=False)
    return sanitize_inline(guessed, max_chars=80) or "application/octet-stream"


def _probe_kanban_db(
    db_path: Path,
    slug: str,
    root: Path,
    seen: set[Path],
    *,
    shared: bool,
    dbs: list[tuple[str, Path, Path, bool]],
    errors: list[str],
) -> None:
    try:
        info = db_path.lstat()
    except FileNotFoundError:
        return
    except OSError:
        errors.append("kanban_db_unreadable")
        return
    if stat.S_ISLNK(info.st_mode):
        errors.append("symlink_rejected")
        return
    if not stat.S_ISREG(info.st_mode):
        errors.append("not_a_regular_file")
        return
    try:
        resolved = db_path.resolve(strict=True)
    except OSError:
        errors.append("kanban_db_unreadable")
        return
    if resolved not in seen:
        seen.add(resolved)
        dbs.append((slug, db_path, root, shared))


def _discover_kanban_dbs_in_root(
    root: Path,
    seen: set[Path],
    *,
    shared: bool = False,
) -> tuple[list[tuple[str, Path, Path, bool]], list[str]]:
    dbs: list[tuple[str, Path, Path, bool]] = []
    errors: list[str] = []
    _probe_kanban_db(root / "kanban.db", "default", root, seen, shared=shared, dbs=dbs, errors=errors)

    kanban_dir = root / "kanban"
    try:
        kinfo = kanban_dir.lstat()
    except FileNotFoundError:
        return dbs, errors
    except OSError:
        errors.append("kanban_dir_unreadable")
        return dbs, errors
    if stat.S_ISLNK(kinfo.st_mode):
        errors.append("kanban_dir_symlink")
        return dbs, errors
    if not stat.S_ISDIR(kinfo.st_mode):
        return dbs, errors

    boards_dir = kanban_dir / "boards"
    try:
        binfo = boards_dir.lstat()
    except FileNotFoundError:
        return dbs, errors
    except OSError:
        errors.append("kanban_boards_unreadable")
        return dbs, errors
    if stat.S_ISLNK(binfo.st_mode):
        errors.append("kanban_boards_symlink")
        return dbs, errors
    if not stat.S_ISDIR(binfo.st_mode):
        return dbs, errors

    try:
        children = sorted(boards_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        errors.append("kanban_boards_unreadable")
        return dbs, errors

    for entry in children:
        slug = entry.name
        if slug.startswith("_") or not _BOARD_SLUG_RE.fullmatch(slug):
            continue
        try:
            einfo = entry.lstat()
        except OSError:
            errors.append("board_dir_unreadable")
            continue
        if stat.S_ISLNK(einfo.st_mode):
            errors.append("board_dir_symlink")
            continue
        if not stat.S_ISDIR(einfo.st_mode):
            continue
        _probe_kanban_db(entry / "kanban.db", slug, root, seen, shared=shared, dbs=dbs, errors=errors)
    return dbs, errors


def _discover_kanban_dbs(home: Path) -> tuple[list[tuple[str, Path, Path, bool]], list[str]]:
    """Discover local and (for named profiles) shared-root Kanban SQLite databases."""
    seen: set[Path] = set()
    dbs, errors = _discover_kanban_dbs_in_root(home, seen, shared=False)
    try:
        if (
            home.parent.name == "profiles"
            and not home.parent.is_symlink()
            and not home.parent.parent.is_symlink()
            and home.parent.parent.is_dir()
        ):
            shared_dbs, shared_errors = _discover_kanban_dbs_in_root(home.parent.parent, seen, shared=True)
            dbs.extend(shared_dbs)
            errors.extend(shared_errors)
    except OSError:
        errors.append("shared_kanban_unreadable")
    return dbs, errors


def _safe_attachment_preview(
    home: Path,
    stored_path: str,
    content_type: str,
    filename: str,
    size_bytes: int | None,
    *,
    board: str,
) -> tuple[str, bool, bool]:
    """Return ``(preview_text, truncated, oversized)`` for a Kanban attachment without unsafe reads."""
    if size_bytes is not None and (size_bytes < 0 or size_bytes > MAX_ATTACHMENT_BYTES):
        return "Attachment exceeds 25 MiB metadata cap; preview omitted.", False, True

    lower_ct = content_type.lower().split(";", 1)[0].strip()
    ext = Path(filename).suffix.lower()
    is_text = lower_ct.startswith("text/") or lower_ct in _TEXT_CONTENT_TYPES or ext in _TEXT_EXTENSIONS
    if not is_text or not stored_path or "\x00" in stored_path:
        return "", False, False

    raw_path = Path(stored_path)
    candidate = raw_path if raw_path.is_absolute() else (home / raw_path)
    try:
        if candidate.is_symlink():
            return "", False, False
        resolved_home = home.resolve(strict=True)
        resolved_file = candidate.resolve(strict=True)
        # Stock Hermes isolates attachments from workspaces, logs and other boards.
        kanban = resolved_home / "kanban"
        attachment_root = kanban / "attachments" if board == "default" else kanban / "boards" / board / "attachments"
        if attachment_root.resolve(strict=True) != attachment_root:
            return "", False, False
        resolved_file.relative_to(attachment_root)
        info = resolved_file.lstat()
        if not stat.S_ISREG(info.st_mode):
            return "", False, False
    except (OSError, RuntimeError, ValueError):
        return "", False, False

    if info.st_size > MAX_ATTACHMENT_BYTES:
        return "Attachment exceeds 25 MiB metadata cap; preview omitted.", False, True

    try:
        with resolved_file.open("rb") as handle:
            chunk = handle.read(MAX_FILE_PREVIEW_BYTES + 1)
    except OSError:
        return "", False, False

    read_truncated = len(chunk) > MAX_FILE_PREVIEW_BYTES
    if read_truncated:
        chunk = chunk[:MAX_FILE_PREVIEW_BYTES]
    if b"\x00" in chunk:
        return "", False, False
    text, text_truncated = sanitize_inert_text(
        chunk.decode("utf-8", "replace"),
        max_chars=MAX_TEXT,
        max_lines=MAX_LINES,
    )
    return text, (read_truncated or text_truncated), False


def read_kanban_attachments(
    home: Path,
    *,
    profile: str = "default",
    limit: int = MAX_ARTIFACTS,
    timeout: float = DB_BUSY_TIMEOUT_SECONDS,
) -> tuple[tuple[ArtifactEntry, ...], SourceState]:
    """Read bounded Kanban ``task_attachments`` metadata (25 MiB cap) across local boards."""
    clamped = min(max(1, int(limit)), MAX_ARTIFACTS)
    dbs, discovery_errors = _discover_kanban_dbs(home)
    last_error = discovery_errors[0] if discovery_errors else ""
    if not dbs:
        if last_error:
            return (), SourceState(source="kanban_attachments", status="source_unavailable", reason=last_error)
        return (), SourceState(source="kanban_attachments", status="absent", reason="no_kanban_db")

    entries: list[ArtifactEntry] = []
    for slug, db_path, root_dir, is_shared in dbs:
        if len(entries) >= clamped:
            break
        conn, reason, status = _open_readonly_db(db_path, timeout=timeout)
        if conn is None:
            if status == "source_unavailable" and not last_error:
                last_error = reason
            continue
        try:
            cols = _table_columns(conn, "task_attachments")
            if not cols:
                continue
            if not {"id", "task_id", "filename", "stored_path"}.issubset(cols):
                last_error = last_error or "task_attachments_schema_incomplete"
                continue
            select_cols = [
                "id",
                "task_id",
                "filename",
                "stored_path",
                "content_type" if "content_type" in cols else "NULL AS content_type",
                "size" if "size" in cols else "NULL AS size",
                "created_at" if "created_at" in cols else "NULL AS created_at",
            ]
            order_col = "created_at" if "created_at" in cols else "id"
            sql = f"SELECT {', '.join(select_cols)} FROM task_attachments ORDER BY {order_col} DESC LIMIT ?"
            rows = conn.execute(sql, (clamped - len(entries),)).fetchall()
        except sqlite3.Error as error:
            last_error = last_error or _classify_sqlite_error(error)
            continue
        finally:
            conn.close()

        scope_slug = f"shared:{slug}" if is_shared else slug
        for att_id, task_id, filename, stored_path, content_type, size_val, created_at in rows:
            clean_id = sanitize_inline(att_id, max_chars=120)
            clean_name = sanitize_inline(filename, max_chars=180)
            if not clean_id or not clean_name:
                continue
            clean_ct = _guess_content_type(clean_name, content_type)
            clean_task = sanitize_inline(task_id, max_chars=120)
            size_int: int | None = None
            if isinstance(size_val, int) and not isinstance(size_val, bool):
                size_int = size_val
            preview, truncated, oversized = _safe_attachment_preview(
                root_dir,
                str(stored_path or ""),
                clean_ct,
                clean_name,
                size_int,
                board=slug,
            )
            entries.append(
                ArtifactEntry(
                    id=f"kanban:{scope_slug}:{clean_id}",
                    kind="kanban_attachment",
                    title=clean_name,
                    source=f"kanban:{scope_slug}",
                    created_at=parse_strict_iso_timestamp(created_at),
                    content_type=clean_ct,
                    size_bytes=size_int,
                    oversized=oversized,
                    preview_text=preview,
                    preview_truncated=truncated,
                    reference_path=sanitize_inline(stored_path, max_chars=260),
                    task_id=clean_task,
                    profile=profile,
                )
            )

    if not entries and last_error:
        return (), SourceState(source="kanban_attachments", status="source_unavailable", reason=last_error)
    if last_error:
        return tuple(entries), SourceState(source="kanban_attachments", status="ok", reason=last_error)
    return tuple(entries), SourceState(source="kanban_attachments", status="ok")


def read_conduit_pages(
    home: Path,
    *,
    profile: str = "default",
    limit: int = MAX_CONDUIT_PAGES,
) -> tuple[tuple[ArtifactEntry, ...], SourceState]:
    """Optional read-only inert preview of ``<home>/conduit-pages/<page_id>/`` when present."""
    clamped = min(max(1, int(limit)), MAX_CONDUIT_PAGES)
    pages_dir = home / "conduit-pages"
    try:
        if pages_dir.is_symlink():
            return (), SourceState(source="conduit_pages", status="source_unavailable", reason="conduit_pages_symlink")
        if not pages_dir.exists():
            return (), SourceState(source="conduit_pages", status="absent", reason="no_conduit_pages")
        if not pages_dir.is_dir():
            return (), SourceState(source="conduit_pages", status="source_unavailable", reason="conduit_pages_not_dir")
        def _dir_mtime(path: Path) -> tuple[float, str]:
            for probe in (path / "meta.json", path):
                try:
                    info = probe.lstat()
                    if not stat.S_ISLNK(info.st_mode):
                        return (-info.st_mtime, path.name)
                except OSError:
                    continue
            return (0.0, path.name)

        children = sorted(pages_dir.iterdir(), key=_dir_mtime)[: max(clamped * 4, MAX_CONDUIT_PAGES * 4)]
    except OSError:
        return (), SourceState(source="conduit_pages", status="source_unavailable", reason="conduit_pages_unreadable")

    candidates: list[tuple[float | None, str, int, str, str, Path]] = []
    last_error = ""
    for page_dir in children:
        try:
            pinfo = page_dir.lstat()
        except OSError:
            last_error = last_error or "conduit_page_unreadable"
            continue
        if stat.S_ISLNK(pinfo.st_mode):
            last_error = last_error or "conduit_page_symlink"
            continue
        if not stat.S_ISDIR(pinfo.st_mode):
            continue
        meta_text, meta_err = _bounded_read_text(page_dir / "meta.json", max_bytes=MAX_JSON_BYTES)
        if meta_text is None:
            if meta_err != "file_absent":  # a directory without meta.json is not a page
                last_error = last_error or (meta_err or "conduit_meta_unreadable")
            continue
        try:
            meta = json.loads(meta_text)
        except (ValueError, RecursionError):
            last_error = last_error or "malformed_conduit_meta"
            continue
        if not isinstance(meta, Mapping):
            last_error = last_error or "unexpected_conduit_meta"
            continue
        page_id = sanitize_inline(meta.get("id") or page_dir.name, max_chars=120)
        if not page_id:
            continue
        title = sanitize_inline(meta.get("title") or page_id, max_chars=180)
        kind = sanitize_inline(meta.get("kind") or "html", max_chars=24).lower()
        current_ver = meta.get("current")
        ver_num = current_ver if isinstance(current_ver, int) and not isinstance(current_ver, bool) and current_ver > 0 else 1
        ext = "ui" if kind == "card" else "html"
        updated_at = parse_strict_iso_timestamp(meta.get("updated_at") or meta.get("created_at"))
        candidates.append((updated_at, page_id, ver_num, title, ext, page_dir))

    candidates.sort(key=lambda item: (-(item[0] or 0.0), f"conduit:{item[1]}:v{item[2]}"))
    entries: list[ArtifactEntry] = []
    for updated_at, page_id, ver_num, title, ext, page_dir in candidates[:clamped]:
        content_path = page_dir / f"v{ver_num}.{ext}"
        raw_content, content_err = _bounded_read_text(content_path, max_bytes=MAX_FILE_PREVIEW_BYTES)
        if raw_content is None and content_err == "file_too_large":
            try:
                if not content_path.is_symlink() and content_path.is_file():
                    with content_path.open("rb") as handle:
                        raw_content = handle.read(MAX_FILE_PREVIEW_BYTES).decode("utf-8", "replace")
            except OSError:
                raw_content = None
        inert_source = _html_to_inert_text(raw_content) if (raw_content and ext == "html") else (raw_content or "")
        preview, truncated = sanitize_inert_text(inert_source, max_chars=MAX_TEXT, max_lines=MAX_LINES)
        if content_err == "file_too_large":
            truncated = True
        entries.append(
            ArtifactEntry(
                id=f"conduit:{page_id}:v{ver_num}",
                kind="conduit_page",
                title=title,
                source="conduit-pages",
                created_at=updated_at,
                content_type="text/plain",
                preview_text=preview,
                preview_truncated=truncated,
                reference_path=sanitize_inline(str(content_path), max_chars=260),
                profile=profile,
            )
        )
    if not entries and last_error:
        return (), SourceState(source="conduit_pages", status="source_unavailable", reason=last_error)
    if last_error:
        return tuple(entries), SourceState(source="conduit_pages", status="ok", reason=last_error)
    return tuple(entries), SourceState(source="conduit_pages", status="ok")


def read_artifacts_local(
    home: Path,
    *,
    profile: str = "default",
    limit: int = MAX_ARTIFACTS,
    timeout: float = DB_BUSY_TIMEOUT_SECONDS,
) -> ArtifactsProjection:
    """Self-contained read-only projection of transcript, Kanban, and optional Conduit artifacts."""
    clamped = min(max(1, int(limit)), MAX_ARTIFACTS)
    transcript_items, transcript_state = read_transcript_artifacts(home, profile=profile, limit=clamped, timeout=timeout)
    kanban_items, kanban_state = read_kanban_attachments(home, profile=profile, limit=clamped, timeout=timeout)
    conduit_items, conduit_state = read_conduit_pages(home, profile=profile, limit=min(clamped, MAX_CONDUIT_PAGES))

    combined = sorted(
        (*transcript_items, *kanban_items, *conduit_items),
        key=lambda item: (-(item.created_at or 0.0), item.id),
    )
    return ArtifactsProjection(
        items=tuple(combined[:clamped]),
        source_states=(transcript_state, kanban_state, conduit_state),
        profile=profile,
    )