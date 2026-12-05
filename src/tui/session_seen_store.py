"""Local SQLite seen-receipt store for OMH `/sessions` unseen-activity tracking.

Receipts are isolated by ``(os_user, authority_root, profile, store_dev, store_ino,
conversation_id)`` with lineage alias resolution, a durable row anchor
``(seen_row_id, seen_message_uid, seen_display_identity)``, and atomic monotonic
updates keyed on positive ``seen_first_id`` (the original message allocation ID
resolved in the local store, never a compaction-copy ID).

Reads and writes are bounded and can run off the input loop via a single-worker
executor. Missing, legacy, or unverifiable stores/anchors fail closed.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
import getpass
import json
import os
from pathlib import Path
import sqlite3
import stat
import threading
import time
from typing import Any, TypeGuard, TypeVar

from ..plugin_bundle.omh import sqlite_readonly
from .bot_board import _no_connection_open
from .history import history_path

DEFAULT_DB_SUBDIR = "tui"
DEFAULT_DB_NAME = "session_seen.db"
_BUSY_TIMEOUT_MS = 2000
_SQLITE_TIMEOUT_S = 2.0
_SQLITE_INT_MAX = (1 << 63) - 1
_T = TypeVar("_T")

_REQUIRED_RECEIPT_COLUMNS = frozenset({
    "os_user",
    "authority_root",
    "profile",
    "store_dev",
    "store_ino",
    "conversation_id",
    "seen_row_id",
    "seen_first_id",
    "seen_message_uid",
    "seen_display_identity",
    "seen_at",
})
_REQUIRED_ALIAS_COLUMNS = frozenset({
    "os_user",
    "authority_root",
    "profile",
    "store_dev",
    "store_ino",
    "alias_id",
    "conversation_id",
})

_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS seen_receipts (
        os_user TEXT NOT NULL,
        authority_root TEXT NOT NULL,
        profile TEXT NOT NULL,
        store_dev TEXT NOT NULL,
        store_ino TEXT NOT NULL,
        conversation_id TEXT NOT NULL,
        seen_row_id INTEGER NOT NULL,
        seen_first_id INTEGER NOT NULL,
        seen_message_uid TEXT NOT NULL,
        seen_display_identity BLOB NOT NULL,
        seen_at REAL NOT NULL,
        PRIMARY KEY (os_user, authority_root, profile, store_dev, store_ino, conversation_id)
    ) WITHOUT ROWID
    """,
    """
    CREATE TABLE IF NOT EXISTS seen_aliases (
        os_user TEXT NOT NULL,
        authority_root TEXT NOT NULL,
        profile TEXT NOT NULL,
        store_dev TEXT NOT NULL,
        store_ino TEXT NOT NULL,
        alias_id TEXT NOT NULL,
        conversation_id TEXT NOT NULL,
        PRIMARY KEY (os_user, authority_root, profile, store_dev, store_ino, alias_id)
    ) WITHOUT ROWID
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_seen_aliases_conv
        ON seen_aliases (os_user, authority_root, profile, store_dev, store_ino, conversation_id)
    """,
)

DisplayIdentity = bytes | str


@dataclass(frozen=True)
class SeenWatermark:
    """Comparable durable visible-message watermark backed by local store lineage."""

    row_id: int
    first_id: int
    message_uid: str
    display_identity: DisplayIdentity


@dataclass(frozen=True)
class SeenReceipt:
    """Persisted monotonic seen receipt for one conversation in one verified store."""

    conversation_id: str
    store_dev: int
    store_ino: int
    row_id: int
    first_id: int
    message_uid: str
    display_identity: DisplayIdentity
    seen_at: float


@dataclass(frozen=True)
class SeenScope:
    """Authority/profile/store namespace for seen-receipt lookups and acks."""

    os_user: str
    authority_root: str
    profile: str
    store_dev: int
    store_ino: int


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_valid_store_identity(store_dev: object, store_ino: object) -> bool:
    return _is_int(store_dev) and _is_int(store_ino) and store_ino >= 0


def _encode_store_id(value: int) -> str:
    return str(value)


def is_valid_display_identity(value: object) -> bool:
    if isinstance(value, bytes):
        return len(value) > 0
    if isinstance(value, str):
        return bool(value.strip())
    return False


def display_identity_matches(left: object, right: object) -> bool:
    if not is_valid_display_identity(left) or not is_valid_display_identity(right):
        return False
    return type(left) is type(right) and left == right


def valid_watermark(watermark: SeenWatermark | None) -> SeenWatermark | None:
    if not isinstance(watermark, SeenWatermark):
        return None
    if not _is_int(watermark.row_id) or not (1 <= watermark.row_id <= _SQLITE_INT_MAX):
        return None
    if not _is_int(watermark.first_id) or not (1 <= watermark.first_id <= _SQLITE_INT_MAX):
        return None
    if not isinstance(watermark.message_uid, str) or not watermark.message_uid.strip():
        return None
    if not is_valid_display_identity(watermark.display_identity):
        return None
    return watermark


def current_os_user(environ: Mapping[str, str]) -> str:
    for key in ("USER", "LOGNAME", "USERNAME"):
        raw = (environ.get(key) or "").strip()
        if raw:
            return raw
    try:
        user = getpass.getuser().strip()
        if user:
            return user
    except (OSError, KeyError, RuntimeError):
        pass
    return "unknown"


def normalize_profile(profile: str | None) -> str:
    cleaned = (profile or "").strip()
    return cleaned or "default"


def normalize_authority_root(root: Path | str | None) -> str:
    if root is None:
        return ""
    text = str(root).strip()
    if not text:
        return ""
    path = Path(text)
    try:
        return str(path.resolve())
    except (OSError, RuntimeError):
        return str(path)


def authority_root_for_environ(environ: Mapping[str, str]) -> str:
    """Resolve the registered Hermes root home for `environ`, matching `board_homes`."""
    history = history_path(environ)
    if history is None:
        return ""
    current = history.parent
    root = current.parent.parent if current.parent.name == "profiles" else current
    return normalize_authority_root(root)


def seen_db_path(omh_home: Path | str | None) -> Path | None:
    if omh_home is None:
        return None
    text = str(omh_home).strip()
    if not text:
        return None
    return Path(text) / DEFAULT_DB_SUBDIR / DEFAULT_DB_NAME


def _safe_regular_target(path: Path, *, create_parent: bool) -> bool:
    if path.is_symlink():
        return False
    parent = path.parent
    if parent.is_symlink() or parent.parent.is_symlink():
        return False
    if create_parent and not parent.exists():
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.exists():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            return False
    return True


def _has_wal_sidecar(path: Path) -> bool:
    return (
        path.with_name(path.name + "-wal").exists()
        or path.with_name(path.name + "-shm").exists()
    )


def _connect_rw(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(
        path,
        timeout=_SQLITE_TIMEOUT_S,
        isolation_level=None,
    )
    ok = False
    try:
        conn.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        ok = True
    finally:
        if not ok:
            conn.close()
    return conn


def _connect_ro(path: Path, *, immutable: bool | None = None) -> sqlite3.Connection:
    use_immutable = (_no_connection_open(path) and not _has_wal_sidecar(path)) if immutable is None else immutable
    conn = sqlite_readonly.connect_readonly(
        path,
        timeout=_SQLITE_TIMEOUT_S,
        immutable=use_immutable,
    )
    ok = False
    try:
        conn.isolation_level = None
        conn.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
        ok = True
    finally:
        if not ok:
            conn.close()
    return conn


def _table_column_types(conn: sqlite3.Connection, table: str) -> dict[str, str]:
    info = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {str(row[1]): str(row[2] or "").strip().upper() for row in info}


def _has_current_schema(conn: sqlite3.Connection) -> bool:
    receipt_cols = _table_column_types(conn, "seen_receipts")
    if not (
        _REQUIRED_RECEIPT_COLUMNS.issubset(receipt_cols)
        and receipt_cols.get("store_dev") == "TEXT"
        and receipt_cols.get("store_ino") == "TEXT"
        and receipt_cols.get("seen_display_identity") == "BLOB"
    ):
        return False
    alias_cols = _table_column_types(conn, "seen_aliases")
    return (
        _REQUIRED_ALIAS_COLUMNS.issubset(alias_cols)
        and alias_cols.get("store_dev") == "TEXT"
        and alias_cols.get("store_ino") == "TEXT"
    )


def _receipt_from_row(row: tuple[Any, ...]) -> SeenReceipt:
    raw_ident = row[6]
    if isinstance(raw_ident, memoryview):
        raw_ident = bytes(raw_ident)
    if not is_valid_display_identity(raw_ident):
        raise ValueError("invalid seen_display_identity")
    store_dev = int(row[1])
    store_ino = int(row[2])
    if store_ino < 0:
        raise ValueError("invalid store_ino")
    return SeenReceipt(
        conversation_id=str(row[0]),
        store_dev=store_dev,
        store_ino=store_ino,
        row_id=int(row[3]),
        first_id=int(row[4]),
        message_uid=str(row[5]),
        display_identity=raw_ident,
        seen_at=float(row[7]),
    )


class SessionSeenStore:
    """Bounded, monotonic SQLite store for OMH session seen receipts."""

    def __init__(self, db_path: Path | str | None) -> None:
        self._path = Path(db_path) if db_path is not None and str(db_path).strip() else None
        self._lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None
        self._closed = False
        self._coalesced_gen: dict[object, int] = {}
        self._coalesced_fn: dict[object, Callable[[], Any]] = {}

    @property
    def path(self) -> Path | None:
        return self._path

    def close(self, *, wait: bool = True) -> None:
        with self._lock:
            self._closed = True
            executor = self._executor
            self._executor = None
        if executor is not None:
            executor.shutdown(wait=wait)

    def _ensure_schema(self, conn: sqlite3.Connection) -> None:
        if _has_current_schema(conn):
            return
        conn.execute("DROP TABLE IF EXISTS seen_aliases")
        conn.execute("DROP TABLE IF EXISTS seen_receipts")
        for stmt in _SCHEMA_STATEMENTS:
            conn.execute(stmt)

    def read_receipts_for_store(
        self,
        os_user: str,
        authority_root: str,
        profile: str,
        store_dev: int,
        store_ino: int,
        candidates_by_key: Mapping[_T, Iterable[str]],
    ) -> dict[_T, SeenReceipt]:
        """Bulk-read receipts for one `(os_user, authority_root, profile, store_dev, store_ino)`."""
        if self._path is None or not candidates_by_key:
            return {}
        if not _is_valid_store_identity(store_dev, store_ino):
            return {}
        dev_text = _encode_store_id(store_dev)
        ino_text = _encode_store_id(store_ino)
        norm_profile = normalize_profile(profile)
        entries: list[tuple[_T, list[str]]] = []
        for key, candidates in candidates_by_key.items():
            ids = [cid for cid in dict.fromkeys(str(c) for c in candidates if isinstance(c, str) and c)]
            if ids:
                entries.append((key, ids))
        if not entries:
            return {}

        try:
            if not self._path.exists() or not _safe_regular_target(self._path, create_parent=False):
                return {}
            use_immutable = _no_connection_open(self._path) and not _has_wal_sidecar(self._path)
            attempts = (True, False) if use_immutable else (False,)
            for attempt_idx, immutable_flag in enumerate(attempts):
                out: dict[_T, SeenReceipt] = {}
                try:
                    with closing(_connect_ro(self._path, immutable=immutable_flag)) as conn:
                        conn.execute("BEGIN")
                        try:
                            if not _has_current_schema(conn):
                                return {}
                            all_ids = sorted({cid for _, ids in entries for cid in ids})
                            ids_json = json.dumps(all_ids)
                            alias_to_conv: dict[str, str] = {}
                            for alias_id, conv_id in conn.execute(
                                "SELECT alias_id, conversation_id FROM seen_aliases"
                                " WHERE os_user = ? AND authority_root = ? AND profile = ?"
                                " AND store_dev = ? AND store_ino = ?"
                                " AND alias_id IN (SELECT value FROM json_each(?))",
                                (os_user, authority_root, norm_profile, dev_text, ino_text, ids_json),
                            ):
                                alias_to_conv[str(alias_id)] = str(conv_id)

                            conv_ids = sorted(set(all_ids) | set(alias_to_conv.values()))
                            receipts_by_conv: dict[str, SeenReceipt] = {}
                            for row in conn.execute(
                                "SELECT conversation_id, store_dev, store_ino, seen_row_id, seen_first_id,"
                                " seen_message_uid, seen_display_identity, seen_at"
                                " FROM seen_receipts"
                                " WHERE os_user = ? AND authority_root = ? AND profile = ?"
                                " AND store_dev = ? AND store_ino = ?"
                                " AND conversation_id IN (SELECT value FROM json_each(?))",
                                (os_user, authority_root, norm_profile, dev_text, ino_text, json.dumps(conv_ids)),
                            ):
                                receipt = _receipt_from_row(row)
                                receipts_by_conv[receipt.conversation_id] = receipt

                            for key, ids in entries:
                                best: SeenReceipt | None = None
                                for cid in ids:
                                    target = alias_to_conv.get(cid, cid)
                                    receipt = receipts_by_conv.get(target) or receipts_by_conv.get(cid)
                                    if receipt is not None and (best is None or receipt.first_id > best.first_id):
                                        best = receipt
                                if best is not None:
                                    out[key] = best
                        finally:
                            if conn.in_transaction:
                                conn.rollback()
                    return out
                except sqlite3.Error:
                    if attempt_idx + 1 < len(attempts):
                        continue
                    raise
            return {}
        except (OSError, sqlite3.Error, ValueError, OverflowError):
            return {}

    def ack(
        self,
        scope: SeenScope,
        conversation_id: str,
        watermark: SeenWatermark,
        *,
        lineage: Iterable[str] = (),
        seen_at: float | None = None,
    ) -> bool:
        """Atomically and monotonically acknowledge `watermark` keyed on positive `first_id`."""
        if self._path is None or not isinstance(conversation_id, str) or not conversation_id.strip():
            return False
        parsed = valid_watermark(watermark)
        if parsed is None:
            return False
        if not _is_valid_store_identity(scope.store_dev, scope.store_ino):
            return False
        dev_text = _encode_store_id(scope.store_dev)
        ino_text = _encode_store_id(scope.store_ino)
        profile = normalize_profile(scope.profile)
        stamp = float(time.time() if seen_at is None else seen_at)
        all_ids = sorted({
            conversation_id,
            *(cid for cid in lineage if isinstance(cid, str) and cid.strip()),
        })
        ids_json = json.dumps(all_ids)

        try:
            if not _safe_regular_target(self._path, create_parent=True):
                return False
            with self._lock:
                created = not self._path.exists()
                with closing(_connect_rw(self._path)) as conn:
                    if created:
                        try:
                            os.chmod(self._path, 0o600)
                        except OSError:
                            pass
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        self._ensure_schema(conn)
                        matched_convs = {
                            str(row[0])
                            for row in conn.execute(
                                "SELECT conversation_id FROM seen_aliases"
                                " WHERE os_user = ? AND authority_root = ? AND profile = ?"
                                " AND store_dev = ? AND store_ino = ?"
                                " AND alias_id IN (SELECT value FROM json_each(?))",
                                (scope.os_user, scope.authority_root, profile, dev_text, ino_text, ids_json),
                            )
                        }
                        matched_convs.update(
                            str(row[0])
                            for row in conn.execute(
                                "SELECT conversation_id FROM seen_receipts"
                                " WHERE os_user = ? AND authority_root = ? AND profile = ?"
                                " AND store_dev = ? AND store_ino = ?"
                                " AND conversation_id IN (SELECT value FROM json_each(?))",
                                (scope.os_user, scope.authority_root, profile, dev_text, ino_text, ids_json),
                            )
                        )
                        existing_rows: list[SeenReceipt] = []
                        if matched_convs:
                            existing_rows = [
                                _receipt_from_row(row)
                                for row in conn.execute(
                                    "SELECT conversation_id, store_dev, store_ino, seen_row_id, seen_first_id,"
                                    " seen_message_uid, seen_display_identity, seen_at"
                                    " FROM seen_receipts"
                                    " WHERE os_user = ? AND authority_root = ? AND profile = ?"
                                    " AND store_dev = ? AND store_ino = ?"
                                    " AND conversation_id IN (SELECT value FROM json_each(?))",
                                    (
                                        scope.os_user,
                                        scope.authority_root,
                                        profile,
                                        dev_text,
                                        ino_text,
                                        json.dumps(sorted(matched_convs)),
                                    ),
                                )
                            ]

                        best_existing = max(existing_rows, key=lambda r: r.first_id, default=None)
                        canonical_id = best_existing.conversation_id if best_existing is not None else conversation_id

                        stale_convs = [r.conversation_id for r in existing_rows if r.conversation_id != canonical_id]
                        if stale_convs:
                            stale_json = json.dumps(stale_convs)
                            conn.execute(
                                "UPDATE seen_aliases SET conversation_id = ?"
                                " WHERE os_user = ? AND authority_root = ? AND profile = ?"
                                " AND store_dev = ? AND store_ino = ?"
                                " AND conversation_id IN (SELECT value FROM json_each(?))",
                                (
                                    canonical_id,
                                    scope.os_user,
                                    scope.authority_root,
                                    profile,
                                    dev_text,
                                    ino_text,
                                    stale_json,
                                ),
                            )
                            conn.execute(
                                "DELETE FROM seen_receipts"
                                " WHERE os_user = ? AND authority_root = ? AND profile = ?"
                                " AND store_dev = ? AND store_ino = ?"
                                " AND conversation_id IN (SELECT value FROM json_each(?))",
                                (scope.os_user, scope.authority_root, profile, dev_text, ino_text, stale_json),
                            )

                        if best_existing is None or parsed.first_id > best_existing.first_id:
                            conn.execute(
                                "INSERT INTO seen_receipts ("
                                " os_user, authority_root, profile, store_dev, store_ino, conversation_id,"
                                " seen_row_id, seen_first_id, seen_message_uid, seen_display_identity, seen_at"
                                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                                " ON CONFLICT(os_user, authority_root, profile, store_dev, store_ino, conversation_id)"
                                " DO UPDATE SET"
                                " seen_row_id = excluded.seen_row_id,"
                                " seen_first_id = excluded.seen_first_id,"
                                " seen_message_uid = excluded.seen_message_uid,"
                                " seen_display_identity = excluded.seen_display_identity,"
                                " seen_at = excluded.seen_at"
                                " WHERE excluded.seen_first_id > seen_receipts.seen_first_id",
                                (
                                    scope.os_user,
                                    scope.authority_root,
                                    profile,
                                    dev_text,
                                    ino_text,
                                    canonical_id,
                                    parsed.row_id,
                                    parsed.first_id,
                                    parsed.message_uid,
                                    parsed.display_identity,
                                    stamp,
                                ),
                            )

                        conn.executemany(
                            "INSERT INTO seen_aliases ("
                            " os_user, authority_root, profile, store_dev, store_ino, alias_id, conversation_id"
                            ") VALUES (?, ?, ?, ?, ?, ?, ?)"
                            " ON CONFLICT(os_user, authority_root, profile, store_dev, store_ino, alias_id)"
                            " DO UPDATE SET conversation_id = excluded.conversation_id",
                            [
                                (
                                    scope.os_user,
                                    scope.authority_root,
                                    profile,
                                    dev_text,
                                    ino_text,
                                    alias_id,
                                    canonical_id,
                                )
                                for alias_id in all_ids
                            ],
                        )
                        conn.execute("COMMIT")
                    finally:
                        if conn.in_transaction:
                            conn.rollback()
            return True
        except (OSError, sqlite3.Error, ValueError, OverflowError):
            return False

    def submit(
        self,
        fn: Callable[[], _T],
        *,
        wake: Callable[[], None] | None = None,
    ) -> Future[_T] | None:
        """Run a bounded store operation off the input loop; None once closed."""
        with self._lock:
            if self._closed:
                return None
            if self._executor is None:
                self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="omh-seen-store")
            future = self._executor.submit(fn)
        if wake is not None:
            future.add_done_callback(lambda _finished: wake())
        return future

    def submit_coalesced(
        self,
        key: object,
        fn: Callable[[], _T],
        *,
        wake: Callable[[], None] | None = None,
    ) -> Future[_T] | None:
        """Coalesce queued operations sharing `key` so rapid bursts run only the latest call."""
        with self._lock:
            if self._closed:
                return None
            if self._executor is None:
                self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="omh-seen-store")
            gen = self._coalesced_gen.get(key, 0) + 1
            self._coalesced_gen[key] = gen
            self._coalesced_fn[key] = fn

            def _run_latest() -> Any:
                with self._lock:
                    if self._coalesced_gen.get(key) != gen:
                        return False
                    latest = self._coalesced_fn.pop(key, None)
                if latest is None:
                    return False
                return latest()

            future = self._executor.submit(_run_latest)
        if wake is not None:
            future.add_done_callback(lambda _finished: wake())
        return future
