"""Disposable incremental SQLite sidecar index (FTS5 + optional vector RRF).

JSON files under ``<omh_home>/memory/records/`` and ``reviews/`` remain the
100% canonical source of truth. ``<omh_home>/memory/index.sqlite`` is strictly
a derived, self-healing cache:

- Warm turns normally scan directory metadata (``mtime_ns``,
  ``size``, ``ino``, ``ctime_ns``) and read unchanged records/reviews from
  SQLite in a single query, avoiding O(N) per-file opens. A count-only
  refresh can skip materializing unchanged JSON objects in Python.
  Coarse POSIX change times also require a byte check before reuse.
- If ``index.sqlite`` is deleted, locked, read-only, symlinked, or corrupted,
  OMH recovers or falls back cleanly to direct JSON reads with zero data loss.
  Lock contention / transient ``OperationalError`` never unlinks an active DB.
- FTS5 indexing stores both ASCII (raw + stemmed) and CJK bigrams so Korean,
  Japanese, and Chinese queries work accurately. If this Python's SQLite build
  lacks FTS5, the index degrades gracefully without failing.
- Embedding generation and vector cosine scoring are strictly opt-in and
  offline-safe: core ``omh`` imports zero network client modules and makes
  zero network calls; callers/hosts explicitly pass an injectable ``embed_fn``
  or precomputed ``semantic_scores`` when hybrid semantic recall is desired.

Stdlib only; no imports from the ``omh`` control plane (Hermes loads this
directory with its own interpreter).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack, closing
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import stat
import struct
import sys
import time
from typing import Any

from . import _memory_darwin
from . import memory_store_io as store
from ._memory_capture_origin import capture_origins
from ._memory_capture_scan import CaptureSeed, _MAX_FILES, absence_check, restore_filters
from .memory_recall_support import (
    _memory_index_terms,
    _memory_query_split,
    _memory_token_list,
    _normalize_tags,
    _stem_memory_token,
    record_subject,
)
from .memory_store_io import _is_link_stat, guard_store_write
from .sqlite_readonly import connect_readonly

SQLITE_INDEX_FILENAME = "index.sqlite"
SQLITE_INDEX_SCHEMA_VERSION = "omh_memory_sqlite_index/v2"
SQLITE_BUSY_TIMEOUT_MS = 500
DEFAULT_EMBEDDING_MODEL = "custom"
DEFAULT_LIVE_MAX_UNCACHED_EMBEDS = 16
DEFAULT_LIVE_EMBED_TIME_BUDGET_S = 2.0
DEFAULT_SEMANTIC_THRESHOLD = 0.55
DEFAULT_HYBRID_RRF_K = 60

EmbedFn = Callable[[str], Sequence[float] | None]

_SIDECAR_SUFFIXES = ("", "-wal", "-shm")
_CORRUPTION_MARKERS = (
    "not a database",
    "malformed",
    "corrupt",
    "file is encrypted",
)


@dataclass(frozen=True)
class SyncIndexResult:
    """Outcome of syncing or rebuilding ``<memory_dir>/index.sqlite``."""

    index_path: Path
    rebuilt: bool
    indexed_records: int
    indexed_reviews: int
    unreadable: tuple[str, ...]
    fts5_enabled: bool
    embedding_count: int
    elapsed_ms: float
    used_sqlite: bool = True


@dataclass(frozen=True)
class HybridQueryScores:
    """Per-record lexical FTS5, optional semantic cosine, and fused RRF scores."""

    fts_scores: dict[str, float]
    semantic_scores: dict[str, float]
    fused_scores: dict[str, float]
    fts5_used: bool = False
    semantic_used: bool = False


def sqlite_index_path(memory_dir: Path) -> Path:
    """Location of the derived SQLite sidecar for one ``<omh_home>/memory`` store."""
    return Path(memory_dir) / SQLITE_INDEX_FILENAME


def embedding_configured(embed_fn: EmbedFn | None = None) -> bool:
    """True only when an explicit caller-supplied ``embed_fn`` provider is present."""
    return embed_fn is not None


def pack_vector(vector: Sequence[float]) -> bytes:
    """Pack floats into compact little-endian IEEE 754 float32 bytes."""
    if not vector:
        return b""
    values = [float(value) for value in vector]
    if not all(math.isfinite(value) for value in values):
        raise ValueError("embedding vector contains non-finite values")
    return struct.pack(f"<{len(values)}f", *values)


def unpack_vector(blob: bytes | bytearray | memoryview) -> tuple[float, ...]:
    """Unpack little-endian IEEE 754 float32 bytes into a tuple of floats."""
    raw = bytes(blob)
    if not raw or len(raw) % 4 != 0:
        return ()
    count = len(raw) // 4
    return struct.unpack(f"<{count}f", raw)


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    """Cosine similarity in ``[-1.0, 1.0]``; returns ``0.0`` on empty/zero/mismatched inputs."""
    if not left or len(left) != len(right):
        return 0.0
    dot = 0.0
    norm_left = 0.0
    norm_right = 0.0
    for a, b in zip(left, right):
        fa = float(a)
        fb = float(b)
        dot += fa * fb
        norm_left += fa * fa
        norm_right += fb * fb
    if norm_left <= 0.0 or norm_right <= 0.0:
        return 0.0
    score = dot / math.sqrt(norm_left * norm_right)
    if not math.isfinite(score):
        return 0.0
    return max(-1.0, min(1.0, score))


def _normalize_vector(value: Any) -> tuple[float, ...] | None:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)) or not value:
        return None
    result: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            return None
        fval = float(item)
        if not math.isfinite(fval):
            return None
        result.append(fval)
    return tuple(result) if result else None


def _call_embed(
    text: str,
    *,
    embed_fn: EmbedFn | None = None,
) -> tuple[float, ...] | None:
    if embed_fn is None:
        return None
    try:
        return _normalize_vector(embed_fn(text))
    except (ValueError, TypeError, RuntimeError, OSError, LookupError, ArithmeticError):
        return None


def build_fts_tokens(text: str) -> str:
    """Space-separated ASCII + stemmed + CJK bigram tokens for FTS5 indexing."""
    raw_tokens = _memory_token_list(str(text or ""))
    if not raw_tokens:
        return ""
    tokens: list[str] = []
    for token in raw_tokens:
        tokens.append(token)
        stemmed = _stem_memory_token(token)
        if stemmed != token:
            tokens.append(stemmed)
    return " ".join(tokens)


def record_fts_text(record: Mapping[str, Any]) -> str:
    """Indexable FTS5 token text for one memory record."""
    summary = str(record.get("summary", "") or "")
    tags = " ".join(_normalize_tags(record.get("tags", [])))
    subject = record_subject(record)
    subject_words = subject.replace("-", " ") if subject else ""
    record_type = str(record.get("record_type", "") or "")
    combined = " ".join(part for part in (summary, tags, subject, subject_words, record_type) if part)
    return build_fts_tokens(combined)


def record_embedding_text(record: Mapping[str, Any]) -> str:
    """Canonical natural-language text used to embed one memory record."""
    summary = " ".join(str(record.get("summary", "") or "").split())
    tags = _normalize_tags(record.get("tags", []))
    subject = record_subject(record)
    parts: list[str] = []
    if summary:
        parts.append(summary)
    if subject:
        parts.append(f"subject: {subject.replace('-', ' ')}")
    if tags:
        parts.append(f"tags: {', '.join(tags)}")
    return "\n".join(parts)


def record_content_hash(record: Mapping[str, Any]) -> str:
    """SHA-256 digest of a record's embedding text for incremental embedding cache invalidation."""
    return hashlib.sha256(record_embedding_text(record).encode("utf-8")).hexdigest()


def _build_fts_match_expression(query: str) -> str:
    content, listed = _memory_query_split(query)
    terms: list[str] = []
    seen: set[str] = set()
    for token in [*content, *listed]:
        for candidate in (token, _stem_memory_token(token)):
            cleaned = candidate.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                escaped = cleaned.replace('"', '""')
                terms.append(f'"{escaped}"')
    if not terms:
        for token in _memory_index_terms(query):
            cleaned = token.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                escaped = cleaned.replace('"', '""')
                terms.append(f'"{escaped}"')
    return " OR ".join(terms[:64])


def _name_sort_key() -> Callable[[str], str] | None:
    return None if os.path.normcase("Aa") == "Aa" else str.lower


def _is_json_filename(name: str) -> bool:
    return name.lower().endswith(".json") if os.name == "nt" else name.endswith(".json")


def _compact_decoder() -> Callable[[str], Any]:
    """Share common short JSON strings inside one scan, never mutable values.

    Each decoded file ordinarily owns another copy of every metadata key.
    Limit the temporary pool even when every row has a different shape.
    The decoder and its pool leave scope together at the end of this read.
    """
    strings: dict[str, str] = {}

    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        # At most one key and one value per pair can enter this pool.
        # Once full, keep sharing what we know without growing or clearing.
        share = strings.setdefault if len(strings) + 2 * len(items) <= 512 else strings.get
        result = {}
        for key, value in items:
            if len(key) <= 64:
                key = share(key, key)
            if isinstance(value, str) and len(value) <= 64:
                value = share(value, value)
            result[key] = value
        return result

    return json.JSONDecoder(object_pairs_hook=pairs).decode


def _read_json_file(path: Path, decode: Callable[[str], Any]) -> tuple[str, Any]:
    """Read and parse one canonical JSON file from disk (seamed for deterministic cache-hit tests)."""
    raw_text = path.read_text(encoding="utf-8")
    return raw_text, decode(raw_text)


# A fixed-width prefix and a NUL-terminated filesystem name keep the hash
# unambiguous even for arbitrary bytes or separators in a POSIX filename.
_FILE_ID = struct.Struct("<QQqqq")


def _file_id(info: os.stat_result) -> bytes:
    return _FILE_ID.pack(info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)


def _coarse_clock(ctime_ns: int) -> bool:
    # An in-place edit with a restored mtime may keep the old ctime too.
    # Even on a fine clock, treat a microsecond-aligned sample conservatively.
    return os.name == "posix" and ctime_ns % 1000 == 0


def _checked_bytes(name: str | Path, *, dir_fd: int | None = None) -> bytes | None:
    """A coarse-clock cache hit needs a bounded, no-follow content check."""
    if not getattr(os, "O_NOFOLLOW", 0):
        return None
    try:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(name, flags, dir_fd=dir_fd), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 * 1024:
                return None
            data = stream.read(info.st_size + 1)
            return data if len(data) == info.st_size else None
    except OSError:
        return None


def _fingerprint_rows(
    fd: int, directory_info: os.stat_result, max_files: int | None,
    require: Callable[[int, str, os.stat_result, bytes | None], bool] | None,
) -> list[bytes] | None:
    # Directory size only chooses how to read metadata. Both paths inspect
    # every file. Callers that need the full stat_result take the usual path.
    if sys.platform == "darwin" and sys.maxsize > 2**32 and directory_info.st_size >= 8192 and require is None:
        rows = []
        try:
            with closing(_memory_darwin.json_entries(fd)) as entries:
                for name, device, inode, modified, changed, size in entries:
                    if max_files is not None and len(rows) >= max_files:
                        return None
                    identity = _FILE_ID.pack(device, inode, modified, changed, size) + name
                    if _coarse_clock(changed):
                        content = _checked_bytes(os.fsdecode(name[:-1]), dir_fd=fd)
                        if content is None:
                            return None
                        identity += hashlib.sha256(content).digest()
                    rows.append(identity)
            return rows
        except (ImportError, AttributeError, OSError, ValueError, OverflowError, struct.error):
            # The bulk reader owns a separate cursor. Discard even a long
            # partial result and restart at the first entry on the original fd.
            pass
    rows = []
    with os.scandir(fd) as files:
        for entry in files:
            if not _is_json_filename(entry.name):
                continue
            if max_files is not None and len(rows) >= max_files:
                return None
            info = entry.stat(follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or not info.st_ino:
                return None
            data = None
            identity_row = _file_id(info) + os.fsencode(entry.name) + b"\x00"
            if _coarse_clock(info.st_ctime_ns):
                data = _checked_bytes(entry.name, dir_fd=fd)
                if data is None:
                    return None
                identity_row += hashlib.sha256(data).digest()
            if require is not None and not require(fd, entry.name, info, data):
                return None
            rows.append(identity_row)
    return rows


def directory_fingerprint(
    directory: Path, *, max_files: int | None = None, file_count: list[int] | None = None,
    require: Callable[[int, str, os.stat_result, bytes | None], bool] | None = None,
) -> bytes | None:
    """Fingerprint a flat canonical JSON directory for a bounded read window.

    A reuse hint only. The caller must compare successful scans bracketing
    the original read, then recheck on reuse. No directory-mtime shortcut:
    an in-place edit need not touch the directory. Fail closed on platforms
    without reliable POSIX inode/change times and no-follow directory scans.
    A caller with a bounded window can stop at its input file limit. On
    success, an optional count reports every JSON file in this same scan,
    including legacy and unreviewed rows that a recall reader might omit.
    """
    if os.name != "posix" or os.scandir not in os.supports_fd or os.open not in os.supports_dir_fd:
        return None
    if not getattr(os, "O_DIRECTORY", 0) or not getattr(os, "O_NOFOLLOW", 0):
        return None
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        parent = os.open(directory.parent, flags)
        try:
            fd = os.open(directory.name, flags, dir_fd=parent)
        finally:
            os.close(parent)
        try:
            directory_info = os.fstat(fd)
            identity = _file_id(directory_info)
            rows = _fingerprint_rows(fd, directory_info, max_files, require)
            if rows is None:
                return None
            if not _is_safe_directory(directory.parent) or _file_id(directory.lstat()) != identity:
                return None
        finally:
            os.close(fd)
    except (OSError, ValueError, RecursionError, OverflowError, struct.error):
        return None
    digest = hashlib.sha256(identity)
    rows.sort()
    for row in rows:
        digest.update(row)
    if file_count is not None:
        file_count.append(len(rows))
    return digest.digest()


def _scan_json_dir_metadata(
    directory: Path,
) -> tuple[list[tuple[str, int, int, int, int]], list[str], bool]:
    """Scan ``directory`` for regular ``*.json`` files only.

    Returns ``(entries, unreadable_names, directory_missing)`` where ``entries``
    are sorted ``(filename, mtime_ns, size, ino, ctime_ns)`` tuples matching
    ``hermes_memory``. Raises ``OSError`` when the directory exists but cannot
    be listed.
    """
    # Match the fingerprint reader on large Darwin stores. No regular file
    # is skipped and cache hits still need the usual coarse-clock checks.
    # A link, bad entry or unsupported volume discards the entire batch so
    # the portable reader can report individual unreadable files as usual.
    if sys.platform == "darwin" and sys.maxsize > 2**32:
        try:
            info = directory.lstat()
            if info.st_size >= 8192 and stat.S_ISDIR(info.st_mode):
                fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    with closing(_memory_darwin.json_entries(fd)) as batch:
                        bulk = [
                            (os.fsdecode(name[:-1]), modified, size, inode, changed)
                            for name, _, inode, modified, changed, size in batch
                        ]
                    bulk.sort()
                    return bulk, [], False
                finally:
                    os.close(fd)
        except (ImportError, AttributeError, OSError, ValueError, OverflowError, struct.error):
            pass
    entries: list[tuple[str, int, int, int, int]] = []
    unreadable: list[str] = []
    try:
        with os.scandir(directory) as iterator:
            for entry in iterator:
                if not _is_json_filename(entry.name):
                    continue
                try:
                    if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                        continue
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    unreadable.append(entry.name)
                    continue
                entries.append(
                    (
                        entry.name,
                        int(info.st_mtime_ns),
                        int(info.st_size),
                        int(info.st_ino),
                        int(info.st_ctime_ns),
                    )
                )
    except FileNotFoundError:
        return [], [], True
    key = _name_sort_key()
    if key is None:
        entries.sort(key=lambda item: item[0])
        unreadable.sort()
    else:
        entries.sort(key=lambda item: key(item[0]))
        unreadable.sort(key=key)
    return entries, unreadable, False


def _sidecar_paths(db_path: Path) -> tuple[Path, ...]:
    return tuple(db_path.with_name(f"{db_path.name}{suffix}") for suffix in _SIDECAR_SUFFIXES)


def _is_safe_regular_or_absent(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return not _is_link_stat(info) and stat.S_ISREG(info.st_mode)


def _is_safe_directory(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return not _is_link_stat(info) and stat.S_ISDIR(info.st_mode)


def _guard_sidecars_strict(db_path: Path) -> None:
    """Verify the store root chain and every SQLite sidecar path; raises ``OSError`` on links."""
    guard_store_write(db_path)
    for sidecar in _sidecar_paths(db_path):
        guard_store_write(sidecar)


def _sidecars_safe_for_read(memory_dir: Path, db_path: Path) -> bool:
    if not _is_safe_directory(memory_dir):
        return False
    if not db_path.is_file():
        return False
    return all(_is_safe_regular_or_absent(sidecar) for sidecar in _sidecar_paths(db_path))


def _dir_writable_without_chmod(directory: Path, db_path: Path) -> bool:
    """Check writeability without mutating permissions on intentionally read-only directories."""
    if not _is_safe_directory(directory):
        return False
    if not os.access(directory, os.W_OK | os.X_OK):
        return False
    if db_path.exists():
        if not _is_safe_regular_or_absent(db_path):
            return False
        if not os.access(db_path, os.W_OK):
            return False
    return all(_is_safe_regular_or_absent(sidecar) for sidecar in _sidecar_paths(db_path))


def _chmod_private_file(path: Path) -> None:
    try:
        if _is_safe_regular_or_absent(path) and path.exists():
            path.chmod(0o600)
    except OSError:
        pass


def _is_corruption_error(exc: sqlite3.Error) -> bool:
    """True only for genuine SQLite file corruption, never for lock contention or readonly errors."""
    message = str(exc).lower()
    if any(marker in message for marker in _CORRUPTION_MARKERS):
        return True
    if isinstance(exc, sqlite3.OperationalError):
        return False
    return isinstance(exc, sqlite3.DatabaseError)


def _unlink_corrupt_sidecars(db_path: Path) -> bool:
    """Safely remove a corrupt SQLite file and its WAL/SHM sidecars if regular files."""
    if not all(_is_safe_regular_or_absent(sidecar) for sidecar in _sidecar_paths(db_path)):
        return False
    removed_any = False
    for sidecar in _sidecar_paths(db_path):
        try:
            info = os.lstat(sidecar)
        except FileNotFoundError:
            continue
        except OSError:
            return False
        if _is_link_stat(info) or not stat.S_ISREG(info.st_mode):
            return False
        try:
            sidecar.unlink()
            removed_any = True
        except OSError:
            return False
    return removed_any


def _may_read_immutable(db_path: Path) -> bool:
    """An immutable connection ignores journals. Defer whenever one might be active."""
    for suffix in ("-wal", "-shm", "-journal"):
        try:
            os.lstat(db_path.with_name(db_path.name + suffix))
        except FileNotFoundError:
            continue
        except OSError:
            return False
        return False
    return True


def _open_readonly_safe(
    memory_dir: Path,
    db_path: Path,
    *,
    no_disk_writes: bool = False,
) -> sqlite3.Connection | None:
    """Open ``db_path`` read-only after guarding ``memory_dir`` and all WAL/SHM sidecars.

    Uses ``immutable=True`` (never creating ``-shm``) when ``no_disk_writes=True``
    or the directory is read-only and no sidecar suggests an active writer.
    """
    if not _sidecars_safe_for_read(memory_dir, db_path):
        return None
    readonly_dir = not os.access(memory_dir, os.W_OK | os.X_OK)
    if no_disk_writes or readonly_dir:
        if not _may_read_immutable(db_path):
            return None
        try:
            return connect_readonly(db_path, timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0, immutable=True)
        except sqlite3.Error:
            return None
    try:
        return connect_readonly(db_path, timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0)
    except sqlite3.OperationalError:
        if not _may_read_immutable(db_path):
            return None
        try:
            return connect_readonly(db_path, timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0, immutable=True)
        except sqlite3.Error:
            return None
    except sqlite3.Error:
        return None


def restore_owner_filters(memory_dir: Path) -> tuple[bool, bytes | None]:
    """Skip decoding the corpus on a returning owner's first empty turn.

    A successful restore only supplies a negative filter. Check the entire
    records directory before declaring that expiry has nothing to count.
    """
    if os.name != "posix" or not store._CAN_SCAN_AT:
        return False, None
    conn = _open_readonly_safe(memory_dir, sqlite_index_path(memory_dir))
    if conn is None:
        return False, None
    try:
        if not _schema_is_current(conn) or not restore_filters(conn, memory_dir):
            return False, None
    except (OSError, sqlite3.Error, ValueError, struct.error):
        return False, None
    finally:
        conn.close()
    directory = memory_dir / "records"
    stamp = directory_fingerprint(directory, max_files=_MAX_FILES, require=absence_check(directory))
    return True, stamp


def _has_fts5_table(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'records_fts'"
    ).fetchone()
    return row is not None


def _ensure_schema(conn: sqlite3.Connection) -> bool:
    """Create or migrate schema tables; returns whether FTS5 is enabled."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS index_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    row = conn.execute(
        "SELECT value FROM index_meta WHERE key = 'schema_version'"
    ).fetchone()
    if row is not None and str(row[0]) != SQLITE_INDEX_SCHEMA_VERSION:
        # Cleanly recreate file cache + FTS tables on schema bump without unlinking DB.
        conn.execute("DROP TABLE IF EXISTS indexed_files")
        conn.execute("DROP TABLE IF EXISTS records_fts")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS indexed_files (
            kind TEXT NOT NULL,
            filename TEXT NOT NULL,
            mtime_ns INTEGER NOT NULL,
            size INTEGER NOT NULL,
            ino INTEGER NOT NULL DEFAULT 0,
            ctime_ns INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'ok',
            payload_json TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (kind, filename)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS record_embeddings (
            record_id TEXT PRIMARY KEY,
            content_hash TEXT NOT NULL,
            model TEXT NOT NULL,
            dims INTEGER NOT NULL,
            vector_blob BLOB NOT NULL
        )
        """
    )
    fts5_enabled = _has_fts5_table(conn)
    if not fts5_enabled:
        try:
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS records_fts USING fts5(
                    record_id UNINDEXED,
                    filename UNINDEXED,
                    tokens,
                    tokenize = 'unicode61 remove_diacritics 2'
                )
                """
            )
            fts5_enabled = True
        except sqlite3.OperationalError:
            fts5_enabled = False
    conn.execute(
        "INSERT OR REPLACE INTO index_meta (key, value) VALUES ('schema_version', ?)",
        (SQLITE_INDEX_SCHEMA_VERSION,),
    )
    conn.execute(
        "INSERT OR REPLACE INTO index_meta (key, value) VALUES ('fts5_enabled', ?)",
        ("1" if fts5_enabled else "0",),
    )
    return fts5_enabled


def _schema_is_current(conn: sqlite3.Connection) -> bool:
    try:
        row = conn.execute(
            "SELECT value FROM index_meta WHERE key = 'schema_version'"
        ).fetchone()
    except sqlite3.OperationalError as exc:
        if _is_corruption_error(exc):
            raise
        return False
    return row is not None and str(row[0]) == SQLITE_INDEX_SCHEMA_VERSION


def _connect_writable(
    memory_dir: Path,
    *,
    strict_guard: bool = False,
) -> tuple[sqlite3.Connection, bool, bool] | None:
    """Open or initialize ``<memory_dir>/index.sqlite`` in WAL mode with corruption recovery.

    Returns ``(conn, fts5_enabled, rebuilt)`` or ``None`` when the directory is
    unwritable or SQLite is locked/unavailable. Never unlinks an active DB on
    lock contention or transient ``OperationalError``.
    """
    db_path = sqlite_index_path(memory_dir)
    if strict_guard:
        _guard_sidecars_strict(db_path)
    else:
        if not _dir_writable_without_chmod(memory_dir, db_path):
            return None
        try:
            _guard_sidecars_strict(db_path)
        except OSError:
            return None
    existed = db_path.exists()
    for attempt in range(2):
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(str(db_path), timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0)
            conn.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
            if not existed or not _schema_is_current(conn):
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("PRAGMA synchronous = NORMAL")
                fts5_enabled = _ensure_schema(conn)
                conn.commit()
                _chmod_private_file(db_path)
                return conn, fts5_enabled, attempt > 0
            fts5_enabled = _has_fts5_table(conn)
            return conn, fts5_enabled, attempt > 0
        except sqlite3.Error as exc:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            if attempt == 0 and _is_corruption_error(exc) and _unlink_corrupt_sidecars(db_path):
                existed = False
                continue
            return None
    return None


def _cached_files(conn: sqlite3.Connection, kind: str, *, collect: bool) -> sqlite3.Cursor:
    """Stream rows. For counts, SQLite can tell objects from arrays or scalars.

    Fall back to Python for SQLite builds without JSON, and for payloads
    SQLite rejects (including malformed cache rows and Python's NaN).
    Never use a projected row as a replay payload.
    """
    if not collect:
        try:
            return conn.execute(
                """SELECT filename, mtime_ns, size, ino, ctime_ns, status,
                          CASE WHEN json_valid(payload_json) THEN json_type(payload_json) = 'object'
                               ELSE payload_json END
                     FROM indexed_files WHERE kind = ?""",
                (kind,),
            )
        except sqlite3.OperationalError as exc:
            if "no such function" not in str(exc).lower():
                raise
    return conn.execute(
        "SELECT filename, mtime_ns, size, ino, ctime_ns, status, payload_json FROM indexed_files WHERE kind = ?",
        (kind,),
    )


def _try_readonly_cached_dir(
    memory_dir: Path,
    db_path: Path,
    kind: str,
    directory: Path,
    entries: list[tuple[str, int, int, int, int]],
    stat_unreadable: list[str],
    unreadable: list[str] | None,
    *,
    compact: bool,
) -> list[dict[str, Any]] | None:
    """Read an existing DB without writing, reading any delta files directly from disk.

    Used both for intentionally read-only directories and for callers that
    explicitly request ``write_cache=False`` (e.g. read-only recall tools).
    """
    conn = _open_readonly_safe(memory_dir, db_path, no_disk_writes=True)
    if conn is None:
        return None
    try:
        if not _schema_is_current(conn):
            return None
        results, _ = _sync_kind_on_connection(
            conn,
            kind=kind,
            directory=directory,
            entries=entries,
            stat_unreadable=stat_unreadable,
            fts5_enabled=False,
            unreadable=unreadable,
            write_cache=False,
            compact=compact,
        )
        return results
    except sqlite3.Error:
        return None
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass


def _clear_fts_filenames(conn: sqlite3.Connection, filenames: list[str]) -> None:
    """Apply one scan of the unindexed FTS filename column per refresh."""
    if not filenames or not conn.execute("SELECT 1 FROM records_fts LIMIT 1").fetchone():
        return
    if len(filenames) <= 256:
        placeholders = ",".join("?" for _ in filenames)
        conn.execute(f"DELETE FROM records_fts WHERE filename IN ({placeholders})", filenames)
        return
    # Stay under SQLite's host parameter limit without scanning FTS once
    # per batch. The scratch relation lives only on this writer connection.
    conn.execute("CREATE TEMP TABLE changed_files(filename TEXT PRIMARY KEY) WITHOUT ROWID")
    conn.executemany("INSERT INTO temp.changed_files VALUES (?)", ((name,) for name in filenames))
    conn.execute("DELETE FROM records_fts WHERE filename IN (SELECT filename FROM temp.changed_files)")
    conn.execute("DROP TABLE temp.changed_files")


def _deleted_embedding_ids(conn: sqlite3.Connection, deleted: list[str]) -> list[str]:
    """Recover IDs only for removed rows, and only if there are vectors to prune."""
    if not conn.execute("SELECT 1 FROM record_embeddings LIMIT 1").fetchone():
        return []
    ids = []
    for offset in range(0, len(deleted), 256):
        filenames = deleted[offset : offset + 256]
        placeholders = ",".join("?" for _ in filenames)
        rows = conn.execute(
            "SELECT payload_json FROM indexed_files WHERE kind = 'records' AND status = 'ok' "
            f"AND filename IN ({placeholders})",
            filenames,
        )
        for (payload,) in rows:
            try:
                data = json.loads(payload)
            except (TypeError, ValueError, RecursionError):
                continue
            if isinstance(data, dict) and data.get("record_id"):
                ids.append(str(data["record_id"]))
    return ids


def _sync_kind_on_connection(
    conn: sqlite3.Connection,
    *,
    kind: str,
    directory: Path,
    entries: list[tuple[str, int, int, int, int]],
    stat_unreadable: list[str],
    fts5_enabled: bool,
    unreadable: list[str] | None,
    write_cache: bool = True,
    collect: bool = True,
    compact: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    """Return requested rows and the count of objects, optionally applying deltas."""
    # Cache row order is unrelated to canonical filename order, particularly
    # on Windows. Keep offsets rather than a second copy of every raw body.
    decode = _compact_decoder() if compact else json.loads
    pending = {entry[0]: index for index, entry in enumerate(entries)}
    ordered: list[dict[str, Any] | None] = [None] * len(entries) if collect else []
    count = 0
    deleted: list[str] = []
    deleted_record_ids: list[str] = []
    unreadable_names = list(stat_unreadable)
    owner = (
        compact and collect and bool(entries) and store._CAN_SCAN_AT
        and kind in {"records", "reviews"} and directory.name == kind
    )
    origins = capture_origins(conn, directory, len(entries), _MAX_FILES) if owner and write_cache else None
    seed = CaptureSeed(directory, origins) if origins is not None else None
    for row in _cached_files(conn, kind, collect=collect):
        filename = row[0]
        position = pending.get(filename)
        if position is None:
            if write_cache:
                deleted.append(filename)
            continue
        if row[:5] != entries[position]:
            continue
        if _coarse_clock(row[4]):
            if row[5] != "ok":
                # A same-length repair can make an unreadable file valid.
                continue
            # The compact count projection omits the text. Only fetch it
            # for a file whose change time cannot establish cache validity.
            body = row[6]
            if not collect and isinstance(body, int):
                stored = conn.execute(
                    "SELECT payload_json FROM indexed_files WHERE kind = ? AND filename = ?", (kind, filename),
                ).fetchone()
                body = stored[0] if stored else None
            if not isinstance(body, str) or _checked_bytes(directory / filename) != body.encode("utf-8"):
                continue
        if row[5] != "ok":
            unreadable_names.append(filename)
        elif not collect and isinstance(row[6], int):
            count += row[6]
        else:
            try:
                data = decode(row[6])
            except (ValueError, TypeError, RecursionError):
                continue  # Recover a malformed payload from canonical JSON.
            if isinstance(data, dict):
                # Missing provenance is a one-time canonical refresh, never
                # permission to manufacture a tag from an SQLite payload.
                if seed is not None and (not isinstance(row[6], str) or not seed.cached(entries[position], row[6], data)):
                    continue
                count += 1
                if collect:
                    ordered[position] = data
        del pending[filename]

    to_upsert: list[tuple[str, str, int, int, int, int, str, str]] = []
    fts_delete_filenames: list[str] = []
    fts_insert_rows: list[tuple[str, str, str]] = []
    if owner and seed is None and len(pending) == len(entries):
        seed = CaptureSeed(directory, None)
    with ExitStack() as stack:
        try:
            read_at = stack.enter_context(seed.reader(decode)) if seed is not None and pending else None
        except OSError:
            # The scanned section vanished or changed into a link. Do not
            # retry by pathname or publish a fabricated empty directory.
            if unreadable is not None:
                unreadable.extend(sorted([*stat_unreadable, *pending]))
            return [], 0
        for position in pending.values():
            filename, mtime_ns, size, ino, ctime_ns = entries[position]
            try:
                if read_at is not None:
                    raw_text, data = read_at(filename)
                else:
                    path = directory / filename
                    if path.is_symlink() or not path.is_file():
                        continue
                    raw_text, data = _read_json_file(path, decode)
            except (OSError, ValueError, RecursionError):
                unreadable_names.append(filename)
                if write_cache:
                    to_upsert.append((kind, filename, mtime_ns, size, ino, ctime_ns, "unreadable", ""))
                    if kind == "records":
                        fts_delete_filenames.append(filename)
                continue
            if isinstance(data, dict):
                count += 1
                if collect:
                    ordered[position] = data
            if write_cache:
                to_upsert.append((kind, filename, mtime_ns, size, ino, ctime_ns, "ok", raw_text))
                if kind == "records" and fts5_enabled:
                    fts_delete_filenames.append(filename)
                    record_id = str(data.get("record_id", "") or "") if isinstance(data, dict) else ""
                    if record_id:
                        fts_insert_rows.append((record_id, filename, record_fts_text(data)))

    if kind == "records" and deleted:
        fts_delete_filenames.extend(deleted)
        deleted_record_ids = _deleted_embedding_ids(conn, deleted)

    # An existing owner cache can have valid origin tags but no usable
    # filter after an upgrade or partial loss. Backfill it once even when
    # no canonical file changed.
    if deleted or to_upsert or (origins is not None and seed is not None and not seed.has_filter(conn)):
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        with conn:
            if origins is not None and seed is not None:
                origins.publish(conn, seed.packed())
            if deleted:
                conn.executemany(
                    "DELETE FROM indexed_files WHERE kind = ? AND filename = ?",
                    ((kind, filename) for filename in deleted),
                )
            if to_upsert:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO indexed_files
                        (kind, filename, mtime_ns, size, ino, ctime_ns, status, payload_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    to_upsert,
                )
            if kind == "records" and fts5_enabled:
                _clear_fts_filenames(conn, fts_delete_filenames)
                if fts_insert_rows:
                    conn.executemany(
                        "INSERT INTO records_fts (record_id, filename, tokens) VALUES (?, ?, ?)",
                        fts_insert_rows,
                    )
            if deleted_record_ids:
                conn.executemany(
                    "DELETE FROM record_embeddings WHERE record_id = ?",
                    ((record_id,) for record_id in deleted_record_ids),
                )

    if unreadable is not None and unreadable_names:
        key = _name_sort_key()
        unreadable.extend(sorted(unreadable_names, key=key) if key is not None else sorted(unreadable_names))

    if seed is not None:
        seed.publish()
    return [data for data in ordered if data is not None], count


def load_cached_json_dir(
    memory_dir: Path,
    kind: str,
    directory: Path,
    *,
    unreadable: list[str] | None = None,
    directory_label: str = "",
    write_cache: bool = True,
    compact: bool = False,
) -> list[dict[str, Any]] | None:
    """Incrementally load all JSON dicts from ``directory`` via ``index.sqlite``.

    Returns ``None`` when SQLite is unavailable (read-only directory without a
    matching cache, symlinked store, lock contention, or DB failure) so the
    caller can transparently fall back to direct JSON file scanning.
    Returns ``[]`` (never stale cached rows) when ``directory`` cannot be listed
    or does not exist; on listing errors appends ``directory_label`` to
    ``unreadable``. With ``write_cache=False``, never creates or mutates
    ``index.sqlite`` while still serving unchanged files from an existing cache.
    ``compact=True`` shares short immutable strings for long-lived snapshots.
    """
    memory_dir = Path(memory_dir)
    directory = Path(directory)
    try:
        entries, stat_unreadable, missing = _scan_json_dir_metadata(directory)
    except OSError:
        if unreadable is not None and directory_label:
            unreadable.append(directory_label)
        return []

    db_path = sqlite_index_path(memory_dir)
    if (missing or (not entries and not stat_unreadable)) and not db_path.exists():
        # Never materialize index.sqlite inside an empty or non-existent store.
        return []

    if not write_cache:
        return _try_readonly_cached_dir(
            memory_dir, db_path, kind, directory, entries, stat_unreadable, unreadable, compact=compact,
        )

    opened = _connect_writable(memory_dir, strict_guard=False)
    if opened is None:
        return _try_readonly_cached_dir(
            memory_dir, db_path, kind, directory, entries, stat_unreadable, unreadable, compact=compact,
        )

    conn, fts5_enabled, _rebuilt = opened
    try:
        results, _ = _sync_kind_on_connection(
            conn,
            kind=kind,
            directory=directory,
            entries=entries,
            stat_unreadable=stat_unreadable,
            fts5_enabled=fts5_enabled,
            unreadable=unreadable,
            compact=compact,
        )
        return results
    except sqlite3.Error as exc:
        try:
            conn.close()
        except sqlite3.Error:
            pass
        # Never unlink on lock contention or transient OperationalError; only on genuine corruption.
        if _is_corruption_error(exc) and _unlink_corrupt_sidecars(db_path):
            reopened = _connect_writable(memory_dir, strict_guard=False)
            if reopened is not None:
                conn2, fts5_2, _ = reopened
                try:
                    results, _ = _sync_kind_on_connection(
                        conn2,
                        kind=kind,
                        directory=directory,
                        entries=entries,
                        stat_unreadable=stat_unreadable,
                        fts5_enabled=fts5_2,
                        unreadable=unreadable,
                        compact=compact,
                    )
                    return results
                except sqlite3.Error:
                    return None
                finally:
                    try:
                        conn2.close()
                    except sqlite3.Error:
                        pass
        return None
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass


def sync_record_store_index(
    memory_dir: Path,
    *,
    unreadable: list[str] | None = None,
    rebuild: bool = False,
    include_embeddings: bool = False,
    embed_fn: EmbedFn | None = None,
) -> SyncIndexResult:
    """Sync or rebuild ``<memory_dir>/index.sqlite`` from canonical JSON files."""
    started = time.perf_counter()
    memory_dir = Path(memory_dir)
    db_path = sqlite_index_path(memory_dir)
    local_unreadable: list[str] = []

    if rebuild:
        # Guard store chain AND every sidecar (-wal, -shm) BEFORE unlinking anything.
        _guard_sidecars_strict(db_path)
        _unlink_corrupt_sidecars(db_path)

    reviews_dir = memory_dir / "reviews"
    records_dir = memory_dir / "records"

    reviews_error = False
    try:
        review_entries, review_stat_unreadable, _ = _scan_json_dir_metadata(reviews_dir)
    except OSError:
        reviews_error = True
        review_entries, review_stat_unreadable = [], []
        local_unreadable.append("memory/reviews")

    records_error = False
    try:
        record_entries, record_stat_unreadable, _ = _scan_json_dir_metadata(records_dir)
    except OSError:
        records_error = True
        record_entries, record_stat_unreadable = [], []
        local_unreadable.append("memory/records")

    opened = _connect_writable(memory_dir, strict_guard=rebuild)
    if opened is None:
        if unreadable is not None:
            unreadable.extend(local_unreadable)
        return SyncIndexResult(
            index_path=db_path,
            rebuilt=False,
            indexed_records=0,
            indexed_reviews=0,
            unreadable=tuple(local_unreadable),
            fts5_enabled=False,
            embedding_count=0,
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
            used_sqlite=False,
        )

    conn, fts5_enabled, auto_rebuilt = opened
    review_count = record_count = 0
    records: list[dict[str, Any]] = []
    embedding_count = 0
    try:
        if not reviews_error:
            _, review_count = _sync_kind_on_connection(
                conn,
                kind="reviews",
                directory=reviews_dir,
                entries=review_entries,
                stat_unreadable=review_stat_unreadable,
                fts5_enabled=fts5_enabled,
                unreadable=local_unreadable,
                collect=False,
            )
            review_entries.clear()
        if not records_error:
            records, record_count = _sync_kind_on_connection(
                conn,
                kind="records",
                directory=records_dir,
                entries=record_entries,
                stat_unreadable=record_stat_unreadable,
                fts5_enabled=fts5_enabled,
                unreadable=local_unreadable,
                collect=include_embeddings and embedding_configured(embed_fn),
            )
        row = conn.execute("SELECT COUNT(*) FROM record_embeddings").fetchone()
        embedding_count = int(row[0]) if row else 0
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass

    if include_embeddings and not records_error and embedding_configured(embed_fn):
        vectors = ensure_record_embeddings(
            memory_dir,
            records,
            embed_fn=embed_fn,
            write_cache=True,
            prune_missing=True,
            max_uncached=None,
            time_budget_s=None,
        )
        embedding_count = len(vectors)

    if unreadable is not None:
        unreadable.extend(local_unreadable)

    return SyncIndexResult(
        index_path=db_path,
        rebuilt=rebuild or auto_rebuilt,
        indexed_records=record_count,
        indexed_reviews=review_count,
        unreadable=tuple(local_unreadable),
        fts5_enabled=fts5_enabled,
        embedding_count=embedding_count,
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
        used_sqlite=True,
    )


def ensure_record_embeddings(
    memory_dir: Path | None,
    records: Sequence[Mapping[str, Any]],
    *,
    embed_fn: EmbedFn | None = None,
    model: str | None = None,
    write_cache: bool = True,
    prune_missing: bool = False,
    max_uncached: int | None = None,
    time_budget_s: float | None = None,
) -> dict[str, tuple[float, ...]]:
    """Ensure float32 embeddings exist for ``records`` when ``embed_fn`` is supplied.

    Only generates vectors for missing or content-changed records. Core OMH
    makes zero network calls; callers supply ``embed_fn`` explicitly.

    - ``write_cache=False``: strictly read-only cache lookup; never creates or
      mutates ``index.sqlite``.
    - ``prune_missing=False`` (default): never deletes embeddings for records
      outside ``records`` (e.g. other scopes during scoped recall). Only full
      store rebuilds pass ``prune_missing=True``.
    - ``max_uncached`` / ``time_budget_s``: optional bounds on uncached
      embedding generation for latency-sensitive live recall turns.
    """
    if not records and not (prune_missing and write_cache and memory_dir is not None):
        return {}
    if embed_fn is None:
        return {}
    resolved_model = str(model if model is not None else DEFAULT_EMBEDDING_MODEL).strip() or DEFAULT_EMBEDDING_MODEL

    cached: dict[str, tuple[str, str, tuple[float, ...]]] = {}
    conn: sqlite3.Connection | None = None
    writable = False

    if memory_dir is not None:
        resolved_dir = Path(memory_dir)
        db_path = sqlite_index_path(resolved_dir)
        if write_cache:
            opened = _connect_writable(resolved_dir, strict_guard=False)
            if opened is not None:
                conn, _, _ = opened
                writable = True
        if conn is None:
            conn = _open_readonly_safe(resolved_dir, db_path, no_disk_writes=not write_cache)
            writable = False
        if conn is not None:
            try:
                rows = conn.execute(
                    "SELECT record_id, content_hash, model, vector_blob FROM record_embeddings"
                ).fetchall()
                for rid, chash, rmodel, blob in rows:
                    vec = unpack_vector(blob)
                    if vec:
                        cached[str(rid)] = (str(chash), str(rmodel), vec)
            except sqlite3.Error:
                writable = False
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
                conn = None

    vectors: dict[str, tuple[float, ...]] = {}
    to_upsert: list[tuple[str, str, str, int, bytes]] = []
    live_ids: set[str] = set()
    uncached_count = 0
    started = time.monotonic()

    for record in records:
        record_id = str(record.get("record_id", "") or "")
        if not record_id:
            continue
        live_ids.add(record_id)
        chash = record_content_hash(record)
        hit = cached.get(record_id)
        if hit is not None and hit[0] == chash and hit[1] == resolved_model:
            vectors[record_id] = hit[2]
            continue
        if max_uncached is not None and uncached_count >= max_uncached:
            continue
        if time_budget_s is not None and (time.monotonic() - started) >= time_budget_s:
            continue
        text = record_embedding_text(record)
        if not text:
            continue
        uncached_count += 1
        vec = _call_embed(text, embed_fn=embed_fn)
        if vec is None:
            continue
        vectors[record_id] = vec
        if writable:
            try:
                blob = pack_vector(vec)
            except ValueError:
                continue
            to_upsert.append((record_id, chash, resolved_model, len(vec), blob))

    if conn is not None:
        try:
            stale_ids = sorted(set(cached) - live_ids) if prune_missing else []
            if writable and (to_upsert or stale_ids):
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("PRAGMA synchronous = NORMAL")
                with conn:
                    if stale_ids:
                        conn.executemany(
                            "DELETE FROM record_embeddings WHERE record_id = ?",
                            [(rid,) for rid in stale_ids],
                        )
                    if to_upsert:
                        conn.executemany(
                            """
                            INSERT OR REPLACE INTO record_embeddings
                                (record_id, content_hash, model, dims, vector_blob)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            to_upsert,
                        )
        except sqlite3.Error:
            pass
        finally:
            try:
                conn.close()
            except sqlite3.Error:
                pass

    return vectors


def query_fts_scores(
    memory_dir: Path,
    query: str,
    *,
    limit: int = 100,
) -> tuple[dict[str, float], bool]:
    """Run an FTS5 BM25 query against ``<memory_dir>/index.sqlite``.

    Returns ``(scores_by_record_id, fts5_used)`` where higher scores are better
    (negated SQLite FTS5 BM25). Gracefully returns ``({}, False)`` if the DB,
    sidecars, or FTS5 table are absent, symlinked, or unreadable.
    """
    match_expr = _build_fts_match_expression(query)
    if not match_expr:
        return {}, False
    resolved_dir = Path(memory_dir)
    db_path = sqlite_index_path(resolved_dir)
    conn = _open_readonly_safe(resolved_dir, db_path)
    if conn is None:
        return {}, False
    try:
        if not _has_fts5_table(conn):
            return {}, False
        rows = conn.execute(
            """
            SELECT record_id, bm25(records_fts) AS score
            FROM records_fts
            WHERE records_fts MATCH ?
            ORDER BY score ASC
            LIMIT ?
            """,
            (match_expr, max(int(limit), 1)),
        ).fetchall()
    except sqlite3.Error:
        return {}, False
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass
    scores: dict[str, float] = {}
    for record_id, raw_bm25 in rows:
        rid = str(record_id or "")
        if not rid:
            continue
        # SQLite FTS5 bm25() returns <= 0 (more negative = stronger match).
        magnitude = -float(raw_bm25) if raw_bm25 is not None else 0.0
        positive = magnitude if magnitude > 0.0 else 1e-6
        if rid not in scores or positive > scores[rid]:
            scores[rid] = positive
    return scores, True


def compute_semantic_scores(
    records: Sequence[Mapping[str, Any]],
    query: str,
    *,
    memory_dirs: Sequence[Path] = (),
    record_memory_dirs: Mapping[str, Path] | None = None,
    embed_fn: EmbedFn | None = None,
    model: str | None = None,
    write_cache: bool = True,
    max_uncached: int | None = DEFAULT_LIVE_MAX_UNCACHED_EMBEDS,
    time_budget_s: float | None = DEFAULT_LIVE_EMBED_TIME_BUDGET_S,
) -> dict[str, float]:
    """Compute cosine similarity between ``query`` and each record in ``records``.

    Strictly opt-in: returns ``{}`` when no ``embed_fn`` is provided. Respects
    multi-home ownership (reading/writing each record's embedding only in its
    own owning home's ``index.sqlite``), ``write_cache=False``, and live
    latency/count caps.
    """
    if not records or not str(query or "").strip() or embed_fn is None:
        return {}
    started = time.monotonic()
    query_vec = _call_embed(str(query), embed_fn=embed_fn)
    if query_vec is None:
        return {}

    normalized_dirs = tuple(Path(item) for item in memory_dirs)
    # Group records by owning memory_dir so multi-home stores never write home B's
    # record into home A's index.sqlite.
    grouped: dict[Path | None, list[Mapping[str, Any]]] = {}
    if record_memory_dirs:
        for record in records:
            rid = str(record.get("record_id", "") or "")
            owner = Path(record_memory_dirs[rid]) if rid in record_memory_dirs else None
            grouped.setdefault(owner, []).append(record)
    elif len(normalized_dirs) == 1:
        grouped[normalized_dirs[0]] = list(records)
    elif len(normalized_dirs) > 1:
        # Multi-home caller without per-record ownership map: read cached vectors
        # across homes read-only (first home wins) and embed misses in-memory only.
        record_vectors = _read_multi_home_embeddings(
            normalized_dirs,
            records,
            embed_fn=embed_fn,
            model=model,
            max_uncached=max_uncached,
            time_budget_s=time_budget_s,
            started=started,
        )
        return _cosine_map(records, query_vec, record_vectors)
    else:
        grouped[None] = list(records)

    record_vectors: dict[str, tuple[float, ...]] = {}
    remaining_uncached = max_uncached
    for owner_dir, group_records in grouped.items():
        remaining_budget = (
            max(0.0, time_budget_s - (time.monotonic() - started))
            if time_budget_s is not None
            else None
        )
        before_cached = _count_existing_cached(owner_dir, group_records) if remaining_uncached is not None else 0
        group_vecs = ensure_record_embeddings(
            owner_dir,
            group_records,
            embed_fn=embed_fn,
            model=model,
            write_cache=write_cache,
            prune_missing=False,
            max_uncached=remaining_uncached,
            time_budget_s=remaining_budget,
        )
        record_vectors.update(group_vecs)
        if remaining_uncached is not None:
            newly_embedded = max(0, len(group_vecs) - before_cached)
            remaining_uncached = max(0, remaining_uncached - newly_embedded)

    return _cosine_map(records, query_vec, record_vectors)


def _count_existing_cached(memory_dir: Path | None, records: Sequence[Mapping[str, Any]]) -> int:
    if memory_dir is None or not records:
        return 0
    conn = _open_readonly_safe(memory_dir, sqlite_index_path(memory_dir), no_disk_writes=True)
    if conn is None:
        return 0
    try:
        rows = conn.execute("SELECT record_id, content_hash FROM record_embeddings").fetchall()
    except sqlite3.Error:
        return 0
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass
    cached_hashes = {str(rid): str(chash) for rid, chash in rows}
    return sum(
        1
        for record in records
        if (rid := str(record.get("record_id", "") or "")) in cached_hashes
        and cached_hashes[rid] == record_content_hash(record)
    )


def _read_multi_home_embeddings(
    memory_dirs: Sequence[Path],
    records: Sequence[Mapping[str, Any]],
    *,
    embed_fn: EmbedFn | None,
    model: str | None,
    max_uncached: int | None,
    time_budget_s: float | None,
    started: float,
) -> dict[str, tuple[float, ...]]:
    resolved_model = str(model if model is not None else DEFAULT_EMBEDDING_MODEL).strip() or DEFAULT_EMBEDDING_MODEL
    cached: dict[str, tuple[str, str, tuple[float, ...]]] = {}
    for memory_dir in memory_dirs:
        conn = _open_readonly_safe(memory_dir, sqlite_index_path(memory_dir), no_disk_writes=True)
        if conn is None:
            continue
        try:
            rows = conn.execute(
                "SELECT record_id, content_hash, model, vector_blob FROM record_embeddings"
            ).fetchall()
            for rid, chash, rmodel, blob in rows:
                key = str(rid)
                if key in cached:
                    continue
                vec = unpack_vector(blob)
                if vec:
                    cached[key] = (str(chash), str(rmodel), vec)
        except sqlite3.Error:
            continue
        finally:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    vectors: dict[str, tuple[float, ...]] = {}
    uncached_count = 0
    for record in records:
        rid = str(record.get("record_id", "") or "")
        if not rid:
            continue
        chash = record_content_hash(record)
        hit = cached.get(rid)
        if hit is not None and hit[0] == chash and hit[1] == resolved_model:
            vectors[rid] = hit[2]
            continue
        if max_uncached is not None and uncached_count >= max_uncached:
            continue
        if time_budget_s is not None and (time.monotonic() - started) >= time_budget_s:
            continue
        text = record_embedding_text(record)
        if not text:
            continue
        uncached_count += 1
        vec = _call_embed(text, embed_fn=embed_fn)
        if vec is not None:
            vectors[rid] = vec
    return vectors


def _cosine_map(
    records: Sequence[Mapping[str, Any]],
    query_vec: Sequence[float],
    record_vectors: Mapping[str, Sequence[float]],
) -> dict[str, float]:
    scores: dict[str, float] = {}
    for record in records:
        rid = str(record.get("record_id", "") or "")
        vec = record_vectors.get(rid)
        if rid and vec is not None:
            scores[rid] = cosine_similarity(query_vec, vec)
    return scores


def fuse_rrf_scores(
    lexical_scores: Mapping[str, float],
    semantic_scores: Mapping[str, float],
    *,
    semantic_threshold: float = DEFAULT_SEMANTIC_THRESHOLD,
    rrf_k: int = DEFAULT_HYBRID_RRF_K,
    lexical_weight: float = 1.0,
    semantic_weight: float = 1.0,
) -> dict[str, float]:
    """Reciprocal Rank Fusion over lexical and above-threshold semantic scores."""
    lex_ranked = _float_competition_ranks(
        {rid: float(val) for rid, val in lexical_scores.items() if float(val) > 0.0}
    )
    sem_ranked = _float_competition_ranks(
        {
            rid: float(val)
            for rid, val in semantic_scores.items()
            if math.isfinite(float(val)) and float(val) >= semantic_threshold
        }
    )
    fused: dict[str, float] = {}
    for rid in sorted(set(lex_ranked) | set(sem_ranked)):
        total = 0.0
        if rid in lex_ranked:
            total += lexical_weight / (rrf_k + lex_ranked[rid])
        if rid in sem_ranked:
            total += semantic_weight / (rrf_k + sem_ranked[rid])
        fused[rid] = total
    return fused


def _float_competition_ranks(scores: Mapping[str, float]) -> dict[str, int]:
    ordered = sorted(scores.items(), key=lambda item: (-round(item[1], 6), item[0]))
    ranks: dict[str, int] = {}
    prev_val: float | None = None
    prev_rank = 1
    for position, (rid, value) in enumerate(ordered, start=1):
        rounded = round(value, 6)
        if rounded != prev_val:
            prev_rank = position
            prev_val = rounded
        ranks[rid] = prev_rank
    return ranks


def query_hybrid_scores(
    memory_dir: Path | None,
    query: str,
    records: Sequence[Mapping[str, Any]] | None = None,
    *,
    embed_fn: EmbedFn | None = None,
    semantic_scores: Mapping[str, float] | None = None,
    semantic_threshold: float = DEFAULT_SEMANTIC_THRESHOLD,
    rrf_k: int = DEFAULT_HYBRID_RRF_K,
    fts_weight: float = 1.0,
    semantic_weight: float = 1.0,
    limit: int = 100,
    write_cache: bool = True,
) -> HybridQueryScores:
    """Query FTS5 lexical scores and optional vector cosine scores, fused via RRF."""
    fts_scores: dict[str, float] = {}
    fts5_used = False
    if memory_dir is not None and str(query or "").strip():
        fts_scores, fts5_used = query_fts_scores(Path(memory_dir), query, limit=limit)

    resolved_semantic: dict[str, float] = {}
    semantic_used = False
    if semantic_scores is not None:
        semantic_used = True
        for rid, val in semantic_scores.items():
            if not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(float(val)):
                resolved_semantic[str(rid)] = max(-1.0, min(1.0, float(val)))
    elif str(query or "").strip() and embedding_configured(embed_fn):
        semantic_used = True
        if records is not None:
            resolved_semantic = compute_semantic_scores(
                records,
                query,
                memory_dirs=(Path(memory_dir),) if memory_dir is not None else (),
                embed_fn=embed_fn,
                write_cache=write_cache,
            )
        elif memory_dir is not None:
            resolved_semantic = _score_stored_embeddings(Path(memory_dir), query, embed_fn=embed_fn)

    fused = fuse_rrf_scores(
        fts_scores,
        resolved_semantic,
        semantic_threshold=semantic_threshold,
        rrf_k=rrf_k,
        lexical_weight=fts_weight,
        semantic_weight=semantic_weight,
    )
    return HybridQueryScores(
        fts_scores=fts_scores,
        semantic_scores=resolved_semantic,
        fused_scores=fused,
        fts5_used=fts5_used,
        semantic_used=semantic_used,
    )


def _score_stored_embeddings(
    memory_dir: Path,
    query: str,
    *,
    embed_fn: EmbedFn | None = None,
) -> dict[str, float]:
    resolved_dir = Path(memory_dir)
    db_path = sqlite_index_path(resolved_dir)
    if not _sidecars_safe_for_read(resolved_dir, db_path):
        return {}
    query_vec = _call_embed(query, embed_fn=embed_fn)
    if query_vec is None:
        return {}
    conn = _open_readonly_safe(resolved_dir, db_path)
    if conn is None:
        return {}
    try:
        rows = conn.execute("SELECT record_id, vector_blob FROM record_embeddings").fetchall()
    except sqlite3.Error:
        return {}
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass
    scores: dict[str, float] = {}
    for rid, blob in rows:
        vec = unpack_vector(blob)
        if vec:
            scores[str(rid)] = cosine_similarity(query_vec, vec)
    return scores


__all__ = [
    "DEFAULT_EMBEDDING_MODEL",
    "DEFAULT_HYBRID_RRF_K",
    "DEFAULT_LIVE_EMBED_TIME_BUDGET_S",
    "DEFAULT_LIVE_MAX_UNCACHED_EMBEDS",
    "DEFAULT_SEMANTIC_THRESHOLD",
    "EmbedFn",
    "HybridQueryScores",
    "SQLITE_BUSY_TIMEOUT_MS",
    "SQLITE_INDEX_FILENAME",
    "SQLITE_INDEX_SCHEMA_VERSION",
    "SyncIndexResult",
    "build_fts_tokens",
    "compute_semantic_scores",
    "cosine_similarity",
    "embedding_configured",
    "ensure_record_embeddings",
    "fuse_rrf_scores",
    "load_cached_json_dir",
    "pack_vector",
    "query_fts_scores",
    "query_hybrid_scores",
    "record_content_hash",
    "record_embedding_text",
    "record_fts_text",
    "sqlite_index_path",
    "sync_record_store_index",
    "unpack_vector",
]
