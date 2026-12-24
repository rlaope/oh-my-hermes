"""Foreground-only, read-only session inventory over registered Hermes homes."""

from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from time import monotonic
from typing import Any, TypeVar

from ..plugin_bundle.omh.live_session import conversation_segments
from ..plugin_bundle.omh.sqlite_readonly import connect_readonly
from .bot_board import _columns, _no_connection_open, board_homes
from .gateway_contract import STRIPPED_GATEWAY_ENV
from .history import history_path
from .markdown import clean_text
from .session_picker import SessionRow, session_rows
from .session_seen_store import (
    SeenReceipt,
    SeenScope,
    SeenWatermark,
    SessionSeenStore,
    authority_root_for_environ,
    current_os_user,
    display_identity_matches,
    is_valid_display_identity,
    seen_db_path,
)
from .stock_session_projection import (
    ProjectedRow,
    project_stock_row,
    proof_matches_projected_row,
)

_PROFILE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")  # Hermes' named profile IDs
_NOISE = ("acp", "cron", "kanban", "oneshot", "subagent", "tool")  # same as the gateway picker
_ROW_LIMIT = 500
_PAGE_LIMIT = 500
_TEXT_LIMIT = 8192
_TIP_PROBE_LIMIT = 64
_TIP_PROBE_MAX_BATCHES = 128
_T = TypeVar("_T")

_REQUIRED_MESSAGE_COLUMNS = frozenset({
    "id",
    "session_id",
    "role",
    "content",
    "timestamp",
    "active",
    "compacted",
    "_compressed_summary",
    "display_kind",
    "display_metadata",
    "display_identity",
    "message_uid",
})


@dataclass(frozen=True)
class RenderedRowProof:
    row_id: int
    role: str = ""
    text: str = ""
    display_kind: str = ""
    truncated: bool = False


def _has_seen_schema(db: sqlite3.Connection) -> bool:
    return _REQUIRED_MESSAGE_COLUMNS.issubset(_columns(db, "messages"))


def _coerce_display_identity(value: object) -> bytes | str | None:
    if isinstance(value, memoryview):
        value = bytes(value)
    if isinstance(value, (bytes, str)) and is_valid_display_identity(value):
        return value
    return None


def _project_db_row(
    row: tuple[Any, ...],
    *,
    truncated: bool = False,
) -> ProjectedRow | None:
    (
        msg_id,
        role,
        content,
        display_kind,
        display_metadata,
        compressed_summary,
        active,
        compacted,
    ) = row
    return project_stock_row(
        int(msg_id),
        role,
        content,
        display_kind=display_kind,
        display_metadata=display_metadata,
        compressed_summary=compressed_summary,
        active=active,
        compacted=compacted,
        truncated=truncated,
    )


def _session_lineage(db: sqlite3.Connection, sid: str, *, receipt_ids: bool) -> set[str]:
    segments = conversation_segments(db, sid)
    lineage = segments.copy()
    if receipt_ids:
        lineage.update(row[0] for row in db.execute("""
        SELECT j.value FROM sessions s JOIN state_meta r ON r.key = 'gateway.local_policy.v1:' || s.chat_id,
        json_each(CASE WHEN json_valid(r.value) THEN r.value ELSE '{}' END, '$.lineage') j
        WHERE s.id IN (SELECT value FROM json_each(?)) AND s.source = 'local' AND j.type = 'text'
        AND json_extract(CASE WHEN json_valid(r.value) THEN r.value ELSE '{}' END, '$.session_id') = s.chat_id
        AND EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid(r.value) THEN r.value ELSE '{}' END,
                                           '$.lineage') WHERE value = s.id) LIMIT 64
        """, (json.dumps(sorted(segments)),)))
    return lineage


def _homes(environ: Mapping[str, str]) -> Iterator[tuple[str, Path]]:
    """The bot board's homes (`board_homes`: the root as `default`, then each named profile with a marker file and no
    tombstone, the TUI's own runtime profile left out, at most `PROFILE_CAP`), so `/sessions` and `/bots` list the same
    bots. This reader also refuses a linked profiles directory and skips a linked or oddly named profile, because it
    opens each one's `state.db`."""
    _current, homes = board_homes(environ)
    if not homes:
        return
    root = homes[0][1]
    if (root / "profiles").is_symlink():
        raise OSError("linked profiles directory")
    for number, (name, home) in enumerate(homes):
        if number and (not _PROFILE.fullmatch(name) or home.is_symlink()):
            continue
        yield name, home


@contextmanager
def _store(home: Path) -> Iterator[tuple[sqlite3.Connection, tuple[int, int]]]:
    path = home / "state.db"
    info = path.lstat()
    if home.is_symlink() or not stat.S_ISREG(info.st_mode):
        raise OSError("not a regular session store")
    # Idle WAL databases must not acquire sidecars. A live reader participates in the existing WAL.
    sidecars = set()
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = path.with_name(path.name + suffix)
        try:
            mode = sidecar.lstat().st_mode
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(mode):
            raise OSError("not a regular session store sidecar")
        sidecars.add(suffix)
    if sidecars and sidecars != {"-wal", "-shm"}:
        raise OSError("session store has an incomplete WAL pair or requires recovery")
    # Recheck just before open in case the last writer already closed. Like the bot board,
    # SQLite owns synchronization once connected; the sidecar check and open are not atomic.
    idle = not sidecars or _no_connection_open(path)
    with closing(connect_readonly(path, timeout=0.2, immutable=idle)) as db:
        db.text_factory = lambda raw: raw.decode("utf-8", "replace")
        deadline = monotonic() + 0.75
        db.set_progress_handler(lambda: int(monotonic() >= deadline), 1000)
        db.execute("BEGIN")  # revalidation and messages share one read transaction
        yield db, (info.st_dev, info.st_ino)


def visible_session(columns: set[str]) -> str:
    """The ` AND ...` a query over `sessions s` adds to leave out hidden, archived and delegated sessions."""
    visible = "".join(f" AND COALESCE(s.{flag}, 0) = 0" for flag in ("hidden", "archived") if flag in columns)
    if "model_config" in columns:
        visible += (" AND json_extract(CASE WHEN json_valid(s.model_config) THEN s.model_config ELSE '{}' END, "
                    "'$._delegate_from') IS NULL")
    return visible


def _eligibility(columns: set[str]) -> str:
    marks = ",".join("?" for _ in _NOISE)
    return (f"lower(trim(COALESCE(s.source, ''))) NOT IN ({marks}) AND s.message_count > 0{visible_session(columns)} "
            "AND EXISTS (SELECT 1 FROM messages WHERE session_id = s.id)")


def _rows(db: sqlite3.Connection, profile: str) -> tuple[list[tuple[SessionRow, str]], bool]:
    columns = _columns(db, "sessions")
    eligible = _eligibility(columns)
    latest_message = "(SELECT max(timestamp) FROM messages WHERE session_id = s.id)"
    active = latest_message
    if "last_activity_at" in columns:
        active = f"max(COALESCE(s.last_activity_at, 0), COALESCE({latest_message}, 0))"
    source = "COALESCE(NULLIF(s.created_source, ''), s.source)" if "created_source" in columns else "s.source"
    recent = db.execute(f"""
        SELECT s.id, substr(s.title, 1, 240), (SELECT substr(m.content, 1, 240) FROM messages m
            WHERE m.session_id = s.id AND m.role = 'user' AND m.content IS NOT NULL
            ORDER BY m.timestamp, m.id LIMIT 1), s.started_at, s.message_count, {source},
            COALESCE(NULLIF({active}, 0), s.started_at)
        FROM sessions s WHERE {eligible}
        ORDER BY 7 DESC, s.started_at DESC, s.id DESC LIMIT ?
        """, (*_NOISE, _ROW_LIMIT + 1)).fetchall()

    # Hermes' canonical local reset receipt groups its segments separately from compression.
    # Only accept an alias backed by this row's own receipt membership in this store.
    receipt_ids = "chat_id" in columns and db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='state_meta'").fetchone()
    segment_aliases: dict[str, set[str]] = {}
    group_by_alias: dict[str, int] = {}
    groups: dict[int, set[str]] = {}
    for number, (sid, *_) in enumerate(recent[:_ROW_LIMIT]):
        lineage = segment_aliases.get(sid)
        if lineage is None:
            segments = conversation_segments(db, sid)
            lineage = segments.copy()
            if receipt_ids:
                lineage.update(row[0] for row in db.execute("""
                SELECT j.value FROM sessions s JOIN state_meta r ON r.key = 'gateway.local_policy.v1:' || s.chat_id,
                json_each(CASE WHEN json_valid(r.value) THEN r.value ELSE '{}' END, '$.lineage') j
                WHERE s.id IN (SELECT value FROM json_each(?)) AND s.source = 'local' AND j.type = 'text'
                AND json_extract(CASE WHEN json_valid(r.value) THEN r.value ELSE '{}' END, '$.session_id') = s.chat_id
                AND EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid(r.value) THEN r.value ELSE '{}' END,
                                                   '$.lineage') WHERE value = s.id) LIMIT 64
                """, (json.dumps(sorted(segments)),)))
            for segment in segments:
                segment_aliases[segment] = lineage
        # Fold overlapping reset and compression aliases before picking the newest representative.
        overlaps = {group_by_alias[alias] for alias in lineage if alias in group_by_alias}
        first = min(overlaps, default=number)
        merged = lineage.union(*(groups.pop(group) for group in overlaps))
        groups[first] = merged
        group_by_alias.update((alias, first) for alias in merged)

    result = []
    for number, lineage in sorted(groups.items()):
        sid, title, preview, started, count, source, activity = recent[number]
        fields = dict(id=sid, title=title, preview=preview, started_at=started, message_count=count,
                      source=source, activity_at=activity)
        for row in session_rows({"sessions": [fields]}):
            token = object()
            result.append((SessionRow("", " ".join(clean_text(row.title).split()),
                                      " ".join(clean_text(row.preview).split()) or clean_text(sid),
                                      row.started_at, row.message_count, row.activity_at, resumable=False,
                                      source=row.source, profile=profile, lineage=frozenset(lineage), local=token), sid))
    return result, len(recent) > _ROW_LIMIT


@dataclass
class Inventory:
    profiles: list[str] = field(default_factory=list)
    rows: list[SessionRow] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    _targets: dict[object, tuple[str, Path, str, tuple[int, int]]] = field(default_factory=dict, repr=False)

    @classmethod
    def read(cls, environ: Mapping[str, str]) -> "Inventory":
        inventory = cls()
        omh_home = (environ.get("OMH_HOME") or "").strip()
        seen_path = seen_db_path(omh_home)
        seen_store = SessionSeenStore(seen_path) if seen_path is not None and seen_path.exists() else None
        os_user = current_os_user(environ) if seen_store is not None else ""
        authority_root = authority_root_for_environ(environ) if seen_store is not None else ""
        try:
            for name, home in _homes(environ):
                inventory.profiles.append(name)
                try:
                    with _store(home) as (db, identity):
                        rows, limited = _rows(db, name)
                        if seen_store is not None and authority_root and rows and _has_seen_schema(db):
                            _mark_unseen_rows(db, seen_store, os_user, authority_root, name, identity, rows)
                except FileNotFoundError:  # an installed profile may not have started a session yet
                    continue
                except (OSError, sqlite3.Error, ValueError, OverflowError):
                    inventory.problems.append(f"{name}: session store unavailable")
                    continue
                if limited:
                    inventory.problems.append(f"{name}: newest {_ROW_LIMIT} stored segments shown")
                for row, sid in rows:
                    inventory.rows.append(row)
                    inventory._targets[row.local] = (name, home, sid, identity)
        except OSError:
            inventory.problems.append("Profile discovery incomplete")
        return inventory

    def transcript(self, environ: Mapping[str, str], handle: object) -> dict[str, Any]:
        """Look up a picker-issued handle; the UI supplies neither a store path nor a database ID."""
        target = self._targets.get(handle)
        if target is None:
            return {"problem": "Local history selection expired"}
        profile, home, sid, original = target
        try:
            if not any(name == profile and entry == home for name, entry in _homes(environ)):
                return {"problem": "Local profile is no longer registered"}
            with _store(home) as (db, identity):
                if identity != original:
                    return {"problem": "Local session store changed; reopen /sessions"}
                eligible = _eligibility(_columns(db, "sessions"))
                if not db.execute(f"SELECT 1 FROM sessions s WHERE s.id = ? AND {eligible}", (sid, *_NOISE)).fetchone():
                    return {"problem": "Local session is no longer available in the picker"}
                seen_ready = _has_seen_schema(db)
                if seen_ready:
                    raw_rows = db.execute("""
                        SELECT id, role, content, display_kind, display_metadata,
                               _compressed_summary, active, compacted
                        FROM messages
                        WHERE session_id = ?
                          AND (COALESCE(active, 0) = 1 OR COALESCE(compacted, 0) = 1)
                          AND role IN ('user', 'assistant') AND content IS NOT NULL
                          AND COALESCE(display_kind, '') != 'hidden'
                          AND COALESCE(_compressed_summary, 0) = 0
                        ORDER BY timestamp DESC, id DESC LIMIT ?
                        """, (sid, _PAGE_LIMIT + 1)).fetchall()
                    filtered = []
                    for row in raw_rows[:_PAGE_LIMIT]:
                        projected = _project_db_row(row)
                        if projected is None:
                            continue
                        text = projected.text
                        cut = len(text) > _TEXT_LIMIT
                        if cut:
                            text = text[:_TEXT_LIMIT]
                        entry: dict[str, Any] = {
                            "row_id": projected.row_id,
                            "role": projected.role,
                            "text": text,
                            "truncated": cut,
                        }
                        if projected.display_kind:
                            entry["display_kind"] = projected.display_kind
                        filtered.append(entry)
                    return {
                        "rows": list(reversed(filtered)),
                        "older": len(raw_rows) > _PAGE_LIMIT,
                        "profile": profile,
                        "session_id": sid,
                        "store_identity": identity,
                    }
                rows = db.execute("""
                    SELECT role, substr(content, 1, ?), length(content) > ? FROM messages
                    WHERE session_id = ? AND role IN ('user', 'assistant') AND content IS NOT NULL
                    ORDER BY timestamp DESC, id DESC LIMIT ?
                    """, (_TEXT_LIMIT, _TEXT_LIMIT, sid, _PAGE_LIMIT + 1)).fetchall()
        except (OSError, sqlite3.Error, ValueError, OverflowError):
            return {"problem": "Local session history unavailable"}
        return {"rows": [{"role": role, "text": text, "truncated": bool(cut)}
                         for role, text, cut in reversed(rows[:_PAGE_LIMIT])], "older": len(rows) > _PAGE_LIMIT}


def _first_id_for_identity(
    db: sqlite3.Connection,
    lineage_json: str,
    display_identity: bytes | str,
    fallback_id: int,
) -> int:
    first_row = db.execute(
        "SELECT MIN(id) FROM messages"
        " WHERE session_id IN (SELECT value FROM json_each(?))"
        "   AND (COALESCE(active, 0) = 1 OR COALESCE(compacted, 0) = 1)"
        "   AND display_identity = ?"
        "   AND typeof(display_identity) = ?",
        (lineage_json, display_identity, "blob" if isinstance(display_identity, bytes) else "text"),
    ).fetchone()
    return int(first_row[0]) if first_row and first_row[0] is not None else int(fallback_id)


def _is_valid_receipt_anchor(
    db: sqlite3.Connection,
    lineage: set[str] | frozenset[str],
    receipt: SeenReceipt,
) -> bool:
    if (receipt.first_id <= 0 or receipt.row_id <= 0 or receipt.first_id > receipt.row_id
            or not receipt.message_uid.strip() or not is_valid_display_identity(receipt.display_identity)):
        return False
    anchor = db.execute(
        "SELECT id, session_id, role, content, display_kind, display_metadata,"
        "       _compressed_summary, active, compacted, display_identity, message_uid"
        " FROM messages WHERE id = ?",
        (receipt.row_id,),
    ).fetchone()
    if anchor is None:
        return False
    (anchor_id, anchor_sid, anchor_role, anchor_content, anchor_kind, anchor_meta,
     anchor_compressed, _anchor_active, anchor_compacted, anchor_identity, anchor_uid) = anchor
    if anchor_sid not in lineage:
        return False
    anchor_identity = _coerce_display_identity(anchor_identity)
    if anchor_uid != receipt.message_uid or not display_identity_matches(anchor_identity, receipt.display_identity):
        return False
    return project_stock_row(
        int(anchor_id),
        anchor_role,
        anchor_content,
        display_kind=anchor_kind,
        display_metadata=anchor_meta,
        compressed_summary=anchor_compressed,
        active=1,
        compacted=anchor_compacted,
    ) is not None


def _mark_unseen_rows(
    db: sqlite3.Connection,
    seen_store: SessionSeenStore,
    os_user: str,
    authority_root: str,
    profile: str,
    identity: tuple[int, int],
    rows: list[tuple[SessionRow, str]],
) -> None:
    candidates_by_key = {idx: row.lineage for idx, (row, _sid) in enumerate(rows) if row.lineage}
    if not candidates_by_key:
        return
    receipts = seen_store.read_receipts_for_store(
        os_user, authority_root, profile, identity[0], identity[1], candidates_by_key
    )
    if not receipts:
        return
    for idx, receipt in receipts.items():
        row, sid = rows[idx]
        if not _is_valid_receipt_anchor(db, row.lineage, receipt):
            continue

        lineage_json = json.dumps(sorted(row.lineage))
        cursor_id: int | None = None
        for _ in range(_TIP_PROBE_MAX_BATCHES):
            upper_sql = " AND id < ?" if cursor_id is not None else ""
            params: tuple[Any, ...] = (
                (sid, receipt.first_id, cursor_id, _TIP_PROBE_LIMIT)
                if cursor_id is not None
                else (sid, receipt.first_id, _TIP_PROBE_LIMIT)
            )
            tip_rows = db.execute(
                "SELECT id, role, content, display_kind, display_metadata,"
                "       _compressed_summary, active, compacted, display_identity"
                " FROM messages"
                f" WHERE session_id = ? AND active = 1 AND id > ?{upper_sql}"
                "   AND role IN ('user', 'assistant')"
                "   AND content IS NOT NULL"
                "   AND COALESCE(display_kind, '') != 'hidden'"
                "   AND COALESCE(_compressed_summary, 0) = 0"
                " ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
            if not tip_rows:
                break
            found_unseen = False
            for (msg_id, role, content, display_kind, display_metadata,
                 compressed_summary, active, compacted, raw_identity) in tip_rows:
                projected = project_stock_row(
                    int(msg_id),
                    role,
                    content,
                    display_kind=display_kind,
                    display_metadata=display_metadata,
                    compressed_summary=compressed_summary,
                    active=active,
                    compacted=compacted,
                )
                if projected is None:
                    continue
                msg_identity = _coerce_display_identity(raw_identity)
                if msg_identity is None:
                    continue
                first_id = _first_id_for_identity(db, lineage_json, msg_identity, int(msg_id))
                if first_id > receipt.first_id:
                    rows[idx] = (replace(row, unseen=True), sid)
                    found_unseen = True
                    break
            if found_unseen or len(tip_rows) < _TIP_PROBE_LIMIT:
                break
            cursor_id = int(tip_rows[-1][0])


def ack_rendered_rows(
    environ: Mapping[str, str],
    *,
    profile: str,
    session_id: str,
    row_ids: Sequence[int],
    row_proofs: Sequence[RenderedRowProof] | Mapping[int, RenderedRowProof] | None = None,
    require_active_home: bool = True,
    expected_identity: tuple[int, int] | None = None,
    seen_store: SessionSeenStore | None = None,
    requested_session_id: str | None = None,
    window_start_id: int | None = None,
    turn_candidates: Sequence[tuple[Sequence[int], Sequence[RenderedRowProof]]] | None = None,
) -> bool:
    """Resolve exact rendered `row_id`s to their canonical `first_id` in a verified local store and ack them."""
    if not isinstance(profile, str) or not profile.strip():
        return False
    if not isinstance(session_id, str) or not session_id.strip():
        return False
    valid_ids = sorted(
        {rid for rid in row_ids if isinstance(rid, int) and not isinstance(rid, bool) and rid > 0},
        reverse=True,
    )
    if not valid_ids:
        return False

    proof_by_id: dict[int, RenderedRowProof] | None = None
    if row_proofs is not None:
        items = row_proofs.values() if isinstance(row_proofs, Mapping) else row_proofs
        proof_by_id = {
            proof.row_id: proof
            for proof in items
            if isinstance(proof, RenderedRowProof) and proof.row_id > 0
        }
        if not proof_by_id or any(rid not in proof_by_id for rid in valid_ids):
            return False

    owned_store = seen_store is None
    store = seen_store
    if store is None:
        db_path = seen_db_path((environ.get("OMH_HOME") or "").strip())
        if db_path is None:
            return False
        store = SessionSeenStore(db_path)
    elif store.path is None:
        return False

    try:
        authority_root = authority_root_for_environ(environ)
        if not authority_root:
            return False

        try:
            home = next((entry for name, entry in _homes(environ) if name == profile), None)
        except OSError:
            return False
        if home is None:
            return False

        if require_active_home:
            if any((environ.get(key) or "").strip() for key in STRIPPED_GATEWAY_ENV):
                return False
            history = history_path(environ)
            if history is None or os.path.realpath(history.parent) != os.path.realpath(home):
                return False

        try:
            with _store(home) as (db, identity):
                if expected_identity is not None and identity != expected_identity:
                    return False
                if not _has_seen_schema(db):
                    return False
                if db.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
                    return False
                columns = _columns(db, "sessions")
                receipt_ids = bool(
                    "chat_id" in columns
                    and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='state_meta'").fetchone()
                )
                lineage = _session_lineage(db, session_id, receipt_ids=receipt_ids)
                if not lineage:
                    lineage = {session_id}
                if (
                    requested_session_id
                    and requested_session_id != session_id
                    and requested_session_id not in lineage
                    and db.execute("SELECT 1 FROM sessions WHERE id = ? LIMIT 1", (requested_session_id,)).fetchone()
                    is not None
                ):
                    return False
                lineage_json = json.dumps(sorted(lineage))
                ids_json = json.dumps(valid_ids)
                candidates = db.execute(
                    "SELECT id, role, content, display_kind, display_metadata,"
                    "       _compressed_summary, active, compacted, display_identity, message_uid"
                    " FROM messages"
                    " WHERE session_id IN (SELECT value FROM json_each(?))"
                    "   AND id IN (SELECT value FROM json_each(?))"
                    " ORDER BY id ASC",
                    (lineage_json, ids_json),
                ).fetchall()
                if proof_by_id is not None and len(candidates) != len(valid_ids):
                    return False
                proved_by_id: dict[int, SeenWatermark] = {}
                proved_identities: set[tuple[int, type[bytes] | type[str], bytes | str]] = set()
                for (msg_id, role, content, display_kind, display_metadata,
                     compressed_summary, active, compacted, raw_identity, message_uid) in candidates:
                    projected = project_stock_row(
                        int(msg_id),
                        role,
                        content,
                        display_kind=display_kind,
                        display_metadata=display_metadata,
                        compressed_summary=compressed_summary,
                        active=active,
                        compacted=compacted,
                    )
                    if projected is None:
                        continue
                    msg_identity = _coerce_display_identity(raw_identity)
                    if msg_identity is None:
                        if proof_by_id is not None:
                            return False
                        continue
                    if not isinstance(message_uid, str) or not message_uid.strip():
                        if proof_by_id is not None:
                            return False
                        continue
                    if proof_by_id is not None:
                        proof = proof_by_id.get(int(msg_id))
                        if proof is None or not proof_matches_projected_row(proof, projected):
                            return False
                    first_id = _first_id_for_identity(db, lineage_json, msg_identity, int(msg_id))
                    candidate = SeenWatermark(
                        row_id=int(msg_id),
                        first_id=first_id,
                        message_uid=message_uid,
                        display_identity=msg_identity,
                    )
                    proved_by_id[int(msg_id)] = candidate
                    proved_identities.add((first_id, type(msg_identity), msg_identity))
                if not proved_by_id:
                    return False

                if turn_candidates:
                    for mid_ids, mid_proofs in turn_candidates:
                        clean_mid = sorted({
                            rid for rid in mid_ids
                            if isinstance(rid, int) and not isinstance(rid, bool) and rid > 0 and rid not in proved_by_id
                        })
                        if not clean_mid or not mid_proofs:
                            continue
                        mid_rows = db.execute(
                            "SELECT id, role, content, display_kind, display_metadata,"
                            "       _compressed_summary, active, compacted, display_identity, message_uid"
                            " FROM messages"
                            " WHERE session_id = ? AND active = 1"
                            "   AND id IN (SELECT value FROM json_each(?))"
                            " ORDER BY id ASC",
                            (session_id, json.dumps(clean_mid)),
                        ).fetchall()
                        proof_idx = 0
                        for (msg_id, role, content, display_kind, display_metadata,
                             compressed_summary, active, compacted, raw_identity, message_uid) in mid_rows:
                            projected = project_stock_row(
                                int(msg_id),
                                role,
                                content,
                                display_kind=display_kind,
                                display_metadata=display_metadata,
                                compressed_summary=compressed_summary,
                                active=active,
                                compacted=compacted,
                            )
                            if projected is None:
                                continue
                            msg_identity = _coerce_display_identity(raw_identity)
                            if msg_identity is None or not isinstance(message_uid, str) or not message_uid.strip():
                                break
                            while proof_idx < len(mid_proofs) and not proof_matches_projected_row(mid_proofs[proof_idx], projected):
                                proof_idx += 1
                            if proof_idx >= len(mid_proofs):
                                break
                            proof_idx += 1
                            first_id = _first_id_for_identity(db, lineage_json, msg_identity, int(msg_id))
                            candidate = SeenWatermark(
                                row_id=int(msg_id),
                                first_id=first_id,
                                message_uid=message_uid,
                                display_identity=msg_identity,
                            )
                            proved_by_id[int(msg_id)] = candidate
                            proved_identities.add((first_id, type(msg_identity), msg_identity))

                scope = SeenScope(
                    os_user=current_os_user(environ),
                    authority_root=authority_root,
                    profile=profile,
                    store_dev=identity[0],
                    store_ino=identity[1],
                )
                prior_receipt = store.read_receipts_for_store(
                    scope.os_user,
                    scope.authority_root,
                    scope.profile,
                    scope.store_dev,
                    scope.store_ino,
                    {"target": lineage},
                ).get("target")
                prior_first_id = (
                    prior_receipt.first_id
                    if prior_receipt is not None and _is_valid_receipt_anchor(db, lineage, prior_receipt)
                    else 0
                )

                max_proved_id = max(proved_by_id)
                chosen: SeenWatermark | None = None
                hit_gap = False
                cursor_id = prior_first_id
                if (
                    isinstance(window_start_id, int)
                    and not isinstance(window_start_id, bool)
                    and window_start_id > 0
                    and (window_start_id - 1) > cursor_id
                ):
                    cursor_id = window_start_id - 1
                while cursor_id < max_proved_id:
                    batch = db.execute(
                        "SELECT id, role, content, display_kind, display_metadata,"
                        "       _compressed_summary, active, compacted, display_identity, message_uid"
                        " FROM messages"
                        " WHERE session_id = ? AND active = 1"
                        "   AND id > ? AND id <= ?"
                        " ORDER BY id ASC LIMIT ?",
                        (session_id, cursor_id, max_proved_id, _TIP_PROBE_LIMIT),
                    ).fetchall()
                    if not batch:
                        break
                    for (msg_id, role, content, display_kind, display_metadata,
                         compressed_summary, active, compacted, raw_identity, message_uid) in batch:
                        row_int_id = int(msg_id)
                        projected = project_stock_row(
                            row_int_id,
                            role,
                            content,
                            display_kind=display_kind,
                            display_metadata=display_metadata,
                            compressed_summary=compressed_summary,
                            active=active,
                            compacted=compacted,
                        )
                        if projected is None:
                            continue
                        msg_identity = _coerce_display_identity(raw_identity)
                        if msg_identity is None or not isinstance(message_uid, str) or not message_uid.strip():
                            hit_gap = True
                            break
                        first_id = _first_id_for_identity(db, lineage_json, msg_identity, row_int_id)
                        if first_id <= prior_first_id:
                            continue
                        if row_int_id in proved_by_id:
                            candidate = proved_by_id[row_int_id]
                            if chosen is None or (candidate.first_id, candidate.row_id) > (chosen.first_id, chosen.row_id):
                                chosen = candidate
                        elif (first_id, type(msg_identity), msg_identity) in proved_identities:
                            continue
                        else:
                            hit_gap = True
                            break
                    if hit_gap or len(batch) < _TIP_PROBE_LIMIT:
                        break
                    cursor_id = int(batch[-1][0])

                if chosen is None and not hit_gap:
                    max_proved = max(proved_by_id.values(), key=lambda w: (w.first_id, w.row_id))
                    if max_proved.first_id <= prior_first_id:
                        chosen = max_proved
                if chosen is None:
                    return False
        except (OSError, sqlite3.Error, ValueError, OverflowError):
            return False

        return store.ack(scope, session_id, chosen, lineage=lineage)
    finally:
        if owned_store:
            store.close(wait=True)


def background(read: Callable[[], _T], wake: Callable[[], None]) -> Future[_T]:
    """Run the bounded SQLite read away from the key/paint loop."""
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="omh-profile-sessions")
    try:
        future = worker.submit(read)
    finally:
        worker.shutdown(wait=False)
    future.add_done_callback(lambda _finished: wake())
    return future
