"""Disposable incremental SQLite sidecar index (FTS5 + optional vector RRF).

JSON files under ``<omh_home>/memory/records/`` and ``reviews/`` remain the
100% canonical source of truth. ``<omh_home>/memory/index.sqlite`` is strictly
a derived, self-healing cache:

- Warm turns scan only directory metadata (``os.scandir`` ``mtime_ns`` +
  ``size``) and read unchanged records/reviews from SQLite in a single query,
  avoiding O(N) per-file opens and ``json.loads`` on every turn.
- If ``index.sqlite`` is deleted, locked, read-only, symlinked, or corrupted,
  OMH recovers or falls back cleanly to direct JSON reads with zero data loss.
- FTS5 indexing stores both ASCII (raw + stemmed) and CJK bigrams so Korean,
  Japanese, and Chinese queries work accurately. If this Python's SQLite build
  lacks FTS5, the index degrades gracefully without failing.
- Embedding generation and vector cosine scoring are strictly opt-in: zero
  network calls ever run unless ``OMH_MEMORY_EMBEDDING_URL`` is explicitly set
  or an explicit ``embed_fn`` / ``semantic_scores`` is passed by the caller.

Stdlib only; no imports from the ``omh`` control plane (Hermes loads this
directory with its own interpreter).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import stat
import struct
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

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
SQLITE_INDEX_SCHEMA_VERSION = "omh_memory_sqlite_index/v1"
SQLITE_BUSY_TIMEOUT_MS = 500
EMBEDDING_URL_ENV = "OMH_MEMORY_EMBEDDING_URL"
EMBEDDING_MODEL_ENV = "OMH_MEMORY_EMBEDDING_MODEL"
EMBEDDING_API_KEY_ENV = "OMH_MEMORY_EMBEDDING_API_KEY"
DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_TIMEOUT_SECONDS = 1.5
MAX_EMBEDDING_TIMEOUT_SECONDS = 1.5
DEFAULT_SEMANTIC_THRESHOLD = 0.55
DEFAULT_HYBRID_RRF_K = 60

EmbedFn = Callable[[str], Sequence[float] | None]

_SIDECAR_SUFFIXES = ("", "-wal", "-shm")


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
    """True only when an explicit embedding provider or env endpoint is configured."""
    if embed_fn is not None:
        return True
    return bool(os.environ.get(EMBEDDING_URL_ENV, "").strip())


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


def fetch_embedding(
    text: str,
    *,
    url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    timeout: float = EMBEDDING_TIMEOUT_SECONDS,
) -> tuple[float, ...] | None:
    """Request one embedding vector via stdlib ``urllib.request``.

    Strictly opt-in: returns ``None`` with zero network activity unless ``url``
    or ``OMH_MEMORY_EMBEDDING_URL`` is explicitly configured. Failures and
    timeouts are non-fatal and return ``None``.
    """
    endpoint = str(url if url is not None else os.environ.get(EMBEDDING_URL_ENV, "")).strip()
    if not endpoint:
        return None
    parsed = urllib.parse.urlparse(endpoint)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    normalized_text = str(text or "").strip()
    if not normalized_text:
        return None
    resolved_model = str(
        model if model is not None else os.environ.get(EMBEDDING_MODEL_ENV, DEFAULT_EMBEDDING_MODEL)
    ).strip() or DEFAULT_EMBEDDING_MODEL
    resolved_key = str(api_key if api_key is not None else os.environ.get(EMBEDDING_API_KEY_ENV, "")).strip()
    bounded_timeout = min(max(float(timeout), 0.1), MAX_EMBEDDING_TIMEOUT_SECONDS)
    body = json.dumps({"input": normalized_text, "model": resolved_model}).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if resolved_key:
        headers["Authorization"] = f"Bearer {resolved_key}"
    request = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=bounded_timeout) as response:
            raw = response.read(2 * 1024 * 1024)
        payload = json.loads(raw.decode("utf-8"))
    except (OSError, TimeoutError, urllib.error.URLError, UnicodeDecodeError, ValueError):
        return None
    return _extract_embedding_vector(payload)


def _extract_embedding_vector(payload: Any) -> tuple[float, ...] | None:
    if not isinstance(payload, dict):
        return None
    raw_vector: Any = None
    data = payload.get("data")
    if isinstance(data, list) and data and isinstance(data[0], dict):
        raw_vector = data[0].get("embedding")
    elif isinstance(payload.get("embedding"), list):
        raw_vector = payload.get("embedding")
    elif isinstance(payload.get("embeddings"), list) and payload["embeddings"] and isinstance(payload["embeddings"][0], list):
        raw_vector = payload["embeddings"][0]
    return _normalize_vector(raw_vector)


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
    url: str | None = None,
    model: str | None = None,
    timeout: float = EMBEDDING_TIMEOUT_SECONDS,
) -> tuple[float, ...] | None:
    if embed_fn is not None:
        try:
            return _normalize_vector(embed_fn(text))
        except Exception:
            return None
    return fetch_embedding(text, url=url, model=model, timeout=timeout)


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


def _scan_json_dir_metadata(
    directory: Path,
) -> tuple[list[tuple[str, int, int]], list[str], bool]:
    """Scan ``directory`` with ``os.scandir`` for regular ``*.json`` files only.

    Returns ``(entries, unreadable_names, directory_missing)`` where ``entries``
    are sorted ``(filename, mtime_ns, size)`` tuples matching ``hermes_memory``.
    Raises ``OSError`` when the directory exists but cannot be listed.
    """
    entries: list[tuple[str, int, int]] = []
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
                entries.append((entry.name, int(info.st_mtime_ns), int(info.st_size)))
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


def _unlink_corrupt_sidecars(db_path: Path) -> bool:
    """Safely remove a corrupt SQLite file and its WAL/SHM sidecars if regular files."""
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


def _has_fts5_table(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'records_fts'"
    ).fetchone()
    return row is not None


def _ensure_schema(conn: sqlite3.Connection) -> bool:
    """Create schema tables if missing; returns whether FTS5 is enabled."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS index_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS indexed_files (
            kind TEXT NOT NULL,
            filename TEXT NOT NULL,
            mtime_ns INTEGER NOT NULL,
            size INTEGER NOT NULL,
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
    except sqlite3.OperationalError:
        return False
    return row is not None and str(row[0]) == SQLITE_INDEX_SCHEMA_VERSION


def _connect_writable(
    memory_dir: Path,
    *,
    strict_guard: bool = False,
) -> tuple[sqlite3.Connection, bool, bool] | None:
    """Open or initialize ``<memory_dir>/index.sqlite`` in WAL mode with auto-recovery.

    Returns ``(conn, fts5_enabled, rebuilt)`` or ``None`` when the directory is
    unwritable or SQLite cannot be opened. When ``strict_guard=True``, symlink
    violations propagate ``OSError`` from ``guard_store_write``.
    """
    db_path = sqlite_index_path(memory_dir)
    if strict_guard:
        guard_store_write(db_path)
        for sidecar in _sidecar_paths(db_path):
            if not _is_safe_regular_or_absent(sidecar):
                guard_store_write(sidecar)
    else:
        if not _dir_writable_without_chmod(memory_dir, db_path):
            return None
        try:
            guard_store_write(db_path)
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
            # Verify file integrity cheaply via schema read without writing.
            fts5_enabled = _has_fts5_table(conn)
            return conn, fts5_enabled, attempt > 0
        except sqlite3.DatabaseError:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            if attempt == 0 and _unlink_corrupt_sidecars(db_path):
                existed = False
                continue
            return None
        except sqlite3.Error:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            return None
    return None


def _try_readonly_cached_dir(
    db_path: Path,
    kind: str,
    directory: Path,
    entries: list[tuple[str, int, int]],
    stat_unreadable: list[str],
    unreadable: list[str] | None,
) -> list[dict[str, Any]] | None:
    """Read an existing DB without writing, reading any delta files directly from disk.

    Used both for intentionally read-only directories and for callers that
    explicitly request ``write_cache=False`` (e.g. read-only recall tools).
    """
    if not db_path.is_file() or not _is_safe_regular_or_absent(db_path):
        return None
    wal_path = db_path.with_name(f"{db_path.name}-wal")
    if wal_path.exists():
        # Uncheckpointed WAL in a read-only dir cannot safely use immutable=1.
        return None
    conn: sqlite3.Connection | None = None
    try:
        conn = connect_readonly(db_path, timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0, immutable=True)
        if not _schema_is_current(conn):
            return None
        rows = conn.execute(
            "SELECT filename, mtime_ns, size, status, payload_json FROM indexed_files WHERE kind = ?",
            (kind,),
        ).fetchall()
    except sqlite3.Error:
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    cached = {
        str(filename): (int(mtime_ns), int(size), str(status), str(payload_json))
        for filename, mtime_ns, size, status, payload_json in rows
    }
    results: list[dict[str, Any]] = []
    unreadable_names = list(stat_unreadable)
    for filename, mtime_ns, size in entries:
        row = cached.get(filename)
        if row is not None and row[0] == mtime_ns and row[1] == size:
            if row[2] != "ok":
                unreadable_names.append(filename)
                continue
            try:
                data = json.loads(row[3])
            except ValueError:
                data = None
            else:
                if isinstance(data, dict):
                    results.append(data)
                continue
        path = directory / filename
        try:
            if path.is_symlink() or not path.is_file():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            unreadable_names.append(filename)
            continue
        if isinstance(data, dict):
            results.append(data)
    if unreadable is not None and unreadable_names:
        key = _name_sort_key()
        unreadable.extend(sorted(unreadable_names, key=key) if key is not None else sorted(unreadable_names))
    return results


def _sync_kind_on_connection(
    conn: sqlite3.Connection,
    *,
    kind: str,
    directory: Path,
    entries: list[tuple[str, int, int]],
    stat_unreadable: list[str],
    fts5_enabled: bool,
    unreadable: list[str] | None,
) -> list[dict[str, Any]]:
    """Incrementally sync one directory kind (``records`` or ``reviews``) inside ``conn``."""
    existing_rows = conn.execute(
        "SELECT filename, mtime_ns, size, status, payload_json FROM indexed_files WHERE kind = ?",
        (kind,),
    ).fetchall()
    cached: dict[str, tuple[int, int, str, str]] = {
        str(filename): (int(mtime_ns), int(size), str(status), str(payload_json))
        for filename, mtime_ns, size, status, payload_json in existing_rows
    }
    disk_names = {filename for filename, _, _ in entries}
    deleted = sorted(set(cached) - disk_names)

    to_upsert: list[tuple[str, str, int, int, str, str]] = []
    fts_delete_filenames: list[str] = list(deleted)
    fts_insert_rows: list[tuple[str, str, str]] = []
    deleted_record_ids: list[str] = []

    if kind == "records" and deleted:
        for filename in deleted:
            old_row = cached.get(filename)
            if old_row and old_row[2] == "ok" and old_row[3]:
                try:
                    old_data = json.loads(old_row[3])
                except ValueError:
                    old_data = None
                if isinstance(old_data, dict):
                    old_id = str(old_data.get("record_id", "") or "")
                    if old_id:
                        deleted_record_ids.append(old_id)

    parsed_by_name: dict[str, dict[str, Any] | None] = {}
    unreadable_names: list[str] = list(stat_unreadable)

    for filename, mtime_ns, size in entries:
        old = cached.get(filename)
        if old is not None and old[0] == mtime_ns and old[1] == size:
            if old[2] != "ok":
                unreadable_names.append(filename)
                continue
            try:
                data = json.loads(old[3])
            except ValueError:
                data = None
            else:
                parsed_by_name[filename] = data if isinstance(data, dict) else None
                continue
        # New or modified file (or corrupt cached payload): read from canonical JSON.
        path = directory / filename
        try:
            if path.is_symlink() or not path.is_file():
                continue
            raw_text = path.read_text(encoding="utf-8")
            data = json.loads(raw_text)
        except (OSError, UnicodeDecodeError, ValueError):
            unreadable_names.append(filename)
            to_upsert.append((kind, filename, mtime_ns, size, "unreadable", ""))
            if kind == "records":
                fts_delete_filenames.append(filename)
            continue
        to_upsert.append((kind, filename, mtime_ns, size, "ok", raw_text))
        if isinstance(data, dict):
            parsed_by_name[filename] = data
            if kind == "records":
                fts_delete_filenames.append(filename)
                record_id = str(data.get("record_id", "") or "")
                if record_id:
                    fts_insert_rows.append((record_id, filename, record_fts_text(data)))
        else:
            parsed_by_name[filename] = None
            if kind == "records":
                fts_delete_filenames.append(filename)

    if deleted or to_upsert:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        with conn:
            if deleted:
                conn.executemany(
                    "DELETE FROM indexed_files WHERE kind = ? AND filename = ?",
                    [(kind, filename) for filename in deleted],
                )
            if to_upsert:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO indexed_files
                        (kind, filename, mtime_ns, size, status, payload_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    to_upsert,
                )
            if kind == "records" and fts5_enabled:
                if fts_delete_filenames:
                    conn.executemany(
                        "DELETE FROM records_fts WHERE filename = ?",
                        [(filename,) for filename in fts_delete_filenames],
                    )
                if fts_insert_rows:
                    conn.executemany(
                        "INSERT INTO records_fts (record_id, filename, tokens) VALUES (?, ?, ?)",
                        fts_insert_rows,
                    )
            if deleted_record_ids:
                conn.executemany(
                    "DELETE FROM record_embeddings WHERE record_id = ?",
                    [(record_id,) for record_id in deleted_record_ids],
                )

    if unreadable is not None and unreadable_names:
        key = _name_sort_key()
        unreadable.extend(sorted(unreadable_names, key=key) if key is not None else sorted(unreadable_names))

    results: list[dict[str, Any]] = []
    for filename, _, _ in entries:
        item = parsed_by_name.get(filename)
        if isinstance(item, dict):
            results.append(item)
    return results


def load_cached_json_dir(
    memory_dir: Path,
    kind: str,
    directory: Path,
    *,
    unreadable: list[str] | None = None,
    directory_label: str = "",
    write_cache: bool = True,
) -> list[dict[str, Any]] | None:
    """Incrementally load all JSON dicts from ``directory`` via ``index.sqlite``.

    Returns ``None`` when SQLite is unavailable (read-only directory without a
    matching cache, symlinked store, lock contention, or DB failure) so the
    caller can transparently fall back to direct JSON file scanning.
    Returns ``[]`` (never stale cached rows) when ``directory`` cannot be listed
    or does not exist; on listing errors appends ``directory_label`` to
    ``unreadable``. With ``write_cache=False``, never creates or mutates
    ``index.sqlite`` while still serving unchanged files from an existing cache.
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
        return _try_readonly_cached_dir(db_path, kind, directory, entries, stat_unreadable, unreadable)

    opened = _connect_writable(memory_dir, strict_guard=False)
    if opened is None:
        return _try_readonly_cached_dir(db_path, kind, directory, entries, stat_unreadable, unreadable)

    conn, fts5_enabled, _rebuilt = opened
    try:
        return _sync_kind_on_connection(
            conn,
            kind=kind,
            directory=directory,
            entries=entries,
            stat_unreadable=stat_unreadable,
            fts5_enabled=fts5_enabled,
            unreadable=unreadable,
        )
    except sqlite3.DatabaseError:
        try:
            conn.close()
        except sqlite3.Error:
            pass
        # Attempt one clean unlink & rebuild on mid-query corruption.
        if _unlink_corrupt_sidecars(db_path):
            reopened = _connect_writable(memory_dir, strict_guard=False)
            if reopened is not None:
                conn2, fts5_2, _ = reopened
                try:
                    return _sync_kind_on_connection(
                        conn2,
                        kind=kind,
                        directory=directory,
                        entries=entries,
                        stat_unreadable=stat_unreadable,
                        fts5_enabled=fts5_2,
                        unreadable=unreadable,
                    )
                except sqlite3.Error:
                    return None
                finally:
                    try:
                        conn2.close()
                    except sqlite3.Error:
                        pass
        return None
    except sqlite3.Error:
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
        guard_store_write(db_path)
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
    reviews: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    embedding_count = 0
    try:
        if not reviews_error:
            reviews = _sync_kind_on_connection(
                conn,
                kind="reviews",
                directory=reviews_dir,
                entries=review_entries,
                stat_unreadable=review_stat_unreadable,
                fts5_enabled=fts5_enabled,
                unreadable=local_unreadable,
            )
        if not records_error:
            records = _sync_kind_on_connection(
                conn,
                kind="records",
                directory=records_dir,
                entries=record_entries,
                stat_unreadable=record_stat_unreadable,
                fts5_enabled=fts5_enabled,
                unreadable=local_unreadable,
            )
        row = conn.execute("SELECT COUNT(*) FROM record_embeddings").fetchone()
        embedding_count = int(row[0]) if row else 0
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass

    if include_embeddings and records and embedding_configured(embed_fn):
        vectors = ensure_record_embeddings(memory_dir, records, embed_fn=embed_fn)
        embedding_count = len(vectors)

    if unreadable is not None:
        unreadable.extend(local_unreadable)

    return SyncIndexResult(
        index_path=db_path,
        rebuilt=rebuild or auto_rebuilt,
        indexed_records=len(records),
        indexed_reviews=len(reviews),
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
    url: str | None = None,
    model: str | None = None,
    timeout: float = EMBEDDING_TIMEOUT_SECONDS,
) -> dict[str, tuple[float, ...]]:
    """Ensure cached float32 embeddings exist for ``records`` when embeddings are configured.

    Only generates vectors for missing or content-changed records. Never makes
    network calls unless ``embed_fn``, ``url``, or ``OMH_MEMORY_EMBEDDING_URL``
    is explicitly provided.
    """
    if not records or (embed_fn is None and not (url or os.environ.get(EMBEDDING_URL_ENV, "").strip())):
        return {}
    resolved_model = str(
        model
        if model is not None
        else ("custom" if embed_fn is not None else os.environ.get(EMBEDDING_MODEL_ENV, DEFAULT_EMBEDDING_MODEL))
    ).strip() or DEFAULT_EMBEDDING_MODEL

    cached: dict[str, tuple[str, str, tuple[float, ...]]] = {}
    conn: sqlite3.Connection | None = None
    writable = False

    if memory_dir is not None:
        opened = _connect_writable(Path(memory_dir), strict_guard=False)
        if opened is not None:
            conn, _, _ = opened
            writable = True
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
        text = record_embedding_text(record)
        if not text:
            continue
        vec = _call_embed(text, embed_fn=embed_fn, url=url, model=resolved_model, timeout=timeout)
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
            stale_ids = sorted(set(cached) - live_ids)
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
    (negated SQLite FTS5 BM25). Gracefully returns ``({}, False)`` if the DB or
    FTS5 table is absent or unreadable.
    """
    match_expr = _build_fts_match_expression(query)
    if not match_expr:
        return {}, False
    db_path = sqlite_index_path(memory_dir)
    if not db_path.is_file() or not _is_safe_regular_or_absent(db_path):
        return {}, False
    conn: sqlite3.Connection | None = None
    try:
        conn = connect_readonly(db_path, timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0)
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
        if conn is not None:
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
    embed_fn: EmbedFn | None = None,
    url: str | None = None,
    model: str | None = None,
    timeout: float = EMBEDDING_TIMEOUT_SECONDS,
) -> dict[str, float]:
    """Compute cosine similarity between ``query`` and each record in ``records``.

    Strictly opt-in: returns ``{}`` with zero network calls if neither
    ``embed_fn``, ``url``, nor ``OMH_MEMORY_EMBEDDING_URL`` is configured.
    """
    if not records or not str(query or "").strip():
        return {}
    if embed_fn is None and not (url or os.environ.get(EMBEDDING_URL_ENV, "").strip()):
        return {}
    query_vec = _call_embed(str(query), embed_fn=embed_fn, url=url, model=model, timeout=timeout)
    if query_vec is None:
        return {}
    cache_dir = Path(memory_dirs[0]) if memory_dirs else None
    record_vectors = ensure_record_embeddings(
        cache_dir,
        records,
        embed_fn=embed_fn,
        url=url,
        model=model,
        timeout=timeout,
    )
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
    db_path = sqlite_index_path(memory_dir)
    if not db_path.is_file() or not _is_safe_regular_or_absent(db_path):
        return {}
    query_vec = _call_embed(query, embed_fn=embed_fn)
    if query_vec is None:
        return {}
    conn: sqlite3.Connection | None = None
    try:
        conn = connect_readonly(db_path, timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0)
        rows = conn.execute("SELECT record_id, vector_blob FROM record_embeddings").fetchall()
    except sqlite3.Error:
        return {}
    finally:
        if conn is not None:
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
    "DEFAULT_SEMANTIC_THRESHOLD",
    "EMBEDDING_API_KEY_ENV",
    "EMBEDDING_MODEL_ENV",
    "EMBEDDING_TIMEOUT_SECONDS",
    "EMBEDDING_URL_ENV",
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
    "fetch_embedding",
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
