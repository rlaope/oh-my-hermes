"""Negative filters for capture's flat-file scans.

Never reuse a record, a scope decision or an approval. Re-list the directory
and check the file identity on every scan. A hit can only avoid reading a
file whose previous keys rule out a match. Any possible match is read again
and goes through the admission or recall code as usual. The portable reader
uses the same predicates on fresh rows without retaining any keys.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import struct
from typing import Any, Generic, TypeVar
import zlib

from . import memory_store_io as store
from ._memory_capture_origin import FILE_ID, CaptureOrigins, read_filter
from .memory_recall_support import (
    _approval_order,
    _redact_admitted_text,
    _string_list,
    memory_summary_terms,
    normalized_summary_key,
    record_subject,
)

# Filters contain only hashes, file identities and conservative bounds.
# Never serialize untrusted Python objects or persist eligibility decisions.
_MAX_FILES = 131_072
# Preserve every component rather than reducing file identity to a hash.
# A single 48-byte key avoids retaining a tuple and six Python integers.
_DIRECTORY_KEY = struct.Struct("<q")
_Row = dict[str, Any]
_T = TypeVar("_T")


@dataclass
class _Memo(Generic[_T]):
    entries: dict[bytes, _T] = field(default_factory=dict)


def _pack_stamp(info: os.stat_result, directory_key: int) -> bytes | None:
    # A coarse timestamp cannot distinguish an in-place edit from the old
    # file when its length and mtime were preserved.
    if not stat.S_ISREG(info.st_mode) or not info.st_ino or info.st_ctime_ns % 1000 == 0:
        return None
    try:
        return _DIRECTORY_KEY.pack(directory_key) + FILE_ID.pack(
            info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
        )
    except (OverflowError, struct.error):
        return None


def _stamp(fd: int, name: str, directory_key: int) -> bytes | None:
    try:
        return _pack_stamp(os.stat(name, dir_fd=fd, follow_symlinks=False), directory_key)
    except OSError:
        return None


def _matching_files(
    home: Path, section: str, memo: _Memo[_T], project: Callable[[_Row], _T], matches: Callable[[_T], bool],
) -> Iterator[tuple[_Row, str]]:
    directory = store.memory_dir(home) / section
    directory_key = hash(directory.absolute())
    # Publish one bounded snapshot after a successful scan. This avoids
    # clearing a hot prefix in large stores, and discards deleted files.
    previous = memo.entries
    current: dict[bytes, _T] = {}

    def read_at(fd: int, name: str) -> _Row | None:
        # Past the limit, read the uncached tail directly. Do not spend
        # metadata calls on a key that cannot enter this bounded snapshot.
        can_retain = len(current) < _MAX_FILES
        if previous and can_retain:
            stamp = _stamp(fd, name, directory_key)
            if stamp is not None and (cached := previous.get(stamp)) is not None:
                current[stamp] = cached
                return store._read_object_at(fd, name) if matches(cached) else None
        opened: list[os.stat_result] = []
        row = store._read_object_at(fd, name, opened=opened)
        if row is None:
            return None
        keys = project(row)
        if can_retain and opened:
            stamp = _pack_stamp(opened[0], directory_key)
            if stamp is not None and _stamp(fd, name, directory_key) == stamp:
                current[stamp] = keys
        return row if matches(keys) else None

    native = store._CAN_SCAN_AT and not directory.is_symlink()
    for row, name in store._iter_memory_json_files(home, directory, read_at=read_at if native else None):
        if row is not None and (native or matches(project(row))):
            yield row, name
    memo.entries = current


@dataclass(frozen=True, slots=True)
class _RecordKeys:
    record_id: int
    subject: int
    summary: int
    displayed: int
    term_count: int
    term_mask: int
    order: int
    possible_expiry: bool


_records = _Memo[_RecordKeys]()
_candidates = _Memo[int]()
_reviews = _Memo[int]()


def _digest(value: str) -> int:
    # Unlike hash(), the filter must compare equal across interpreter seeds.
    raw = value.encode("utf-8", "surrogatepass")
    return int.from_bytes(hashlib.blake2b(raw, digest_size=8).digest(), "little")


def _possible_expiry(record: _Row) -> bool:
    # Over-include both sources, even when ttl overrides retention.
    for section in ("ttl", "retention"):
        value = record.get(section)
        if isinstance(value, dict) and value.get("expires_at") not in (None, ""):
            return True
    return False


def _mask(terms: frozenset[str]) -> int:
    bits = 0
    for term in terms:
        bits |= 1 << (zlib.crc32(term.encode("utf-8", "surrogatepass")) & 255)
    return bits


_MINTED_ID = re.compile(r"mem_([0-9a-f]{2})[0-9a-f]{14}")


def _order_bucket(record: _Row) -> int:
    """A strict difference proves newest_record's order, a tie proves nothing.

    Use only the UTC second and the first byte of a minted id (smaller
    wins). Read noncanonical ids and subsecond or missing dates in full.
    """
    match = _MINTED_ID.fullmatch(str(record.get("record_id", "")))
    if not match:
        return 0
    _, stamp = _approval_order(record)
    if stamp is None or stamp.microsecond:
        return 0
    second = ((stamp.toordinal() * 24 + stamp.hour) * 60 + stamp.minute) * 60 + stamp.second
    return second * 256 + 255 - int(match[1], 16)


def _record_keys(record: _Row) -> _RecordKeys:
    summary = str(record.get("summary", ""))
    key = _digest(normalized_summary_key(summary))
    # Selection clips unusually long summaries. A protected value can
    # coalesce only with "[redacted]", which always uses the full reader.
    terms = memory_summary_terms(summary) if len(summary) <= 500 else None
    displayed = key if terms is not None else _digest(normalized_summary_key(_redact_admitted_text(summary)))
    return _RecordKeys(
        _digest(str(record.get("record_id", ""))),
        _digest(record_subject(record)),
        key,
        displayed,
        len(terms) if terms is not None else -1,
        _mask(terms) if terms is not None else 0,
        _order_bucket(record),
        _possible_expiry(record),
    )


_RECORD = struct.Struct("<40sQQQQh32sQ?")
_REVIEW = struct.Struct("<40sQ")


def restore_filters(conn: sqlite3.Connection, root: Path) -> bool:
    """Restore only metadata. The next scan re-lists and re-stats every file."""
    records = read_filter(conn, root / "records", maximum=_MAX_FILES * _RECORD.size)
    reviews = read_filter(conn, root / "reviews", maximum=_MAX_FILES * _REVIEW.size)
    if not records or not reviews or len(records) % _RECORD.size or len(reviews) % _REVIEW.size:
        return False
    prefix = _DIRECTORY_KEY.pack(hash((root / "records").absolute()))
    _records.entries = {
        prefix + identity: _RecordKeys(rid, subject, summary, displayed, count, int.from_bytes(bits, "little"), order, expiry)
        for identity, rid, subject, summary, displayed, count, bits, order, expiry in _RECORD.iter_unpack(records)
    }
    prefix = _DIRECTORY_KEY.pack(hash((root / "reviews").absolute()))
    _reviews.entries = {prefix + identity: key for identity, key in _REVIEW.iter_unpack(reviews)}
    return True


def absence_check(directory: Path) -> Callable[[int, str, os.stat_result, bytes | None], bool]:
    """A clock-aligned, edited or newly added file must speak for itself."""
    keys = _records.entries
    directory_key = hash(directory.absolute())

    def check(fd: int, name: str, info: os.stat_result, data: bytes | None) -> bool:
        stamp = _pack_stamp(info, directory_key)
        if stamp is not None and (cached := keys.get(stamp)) is not None:
            return not cached.possible_expiry
        if data is not None:
            # Coarse clocks must inspect exactly the fingerprinted bytes.
            text = data.decode("utf-8")
        else:
            if stamp is None or info.st_size > 1024 * 1024:
                return False
            text, opened = store._read_text_at(fd, name)
            if _pack_stamp(opened, directory_key) != stamp:
                return False
        row = json.loads(text)
        return isinstance(row, dict) and not _possible_expiry(row)

    return check


class CaptureSeed:
    """Only fresh canonical reads or their exact authenticated bytes supply keys."""

    def __init__(self, directory: Path, origins: CaptureOrigins | None) -> None:
        self.directory = directory
        self.origins = origins
        self.directory_key = hash(directory.absolute())
        self.prefix = _DIRECTORY_KEY.pack(self.directory_key)
        self.records = directory.name == "records"
        self.memo = _records if self.records else _reviews
        self.current: dict[bytes, Any] = {}

    def _add(self, stamp: bytes, data: _Row) -> None:
        keys = self.memo.entries.get(stamp)
        if keys is None:
            keys = _record_keys(data) if self.records else _digest(str(data.get("review_id", "")))
        self.current[stamp] = keys

    def cached(self, entry: tuple[str, int, int, int, int], text: str, data: _Row) -> bool:
        # A coarse clock still needs a fresh read at capture, so skip it.
        if self.origins is None or not entry[3] or entry[4] % 1000 == 0:
            return True
        identity = self.origins.verify(entry, text)
        if identity is None:
            return False
        self._add(self.prefix + identity, data)
        return True

    @contextmanager
    def reader(self, decode: Callable[[str], Any]) -> Iterator[Callable[[str], tuple[str, Any]]]:
        def read(name: str) -> tuple[str, Any]:
            text, info = store._read_text_at(fd, name)
            data = decode(text)
            if isinstance(data, dict) and len(self.current) < _MAX_FILES:
                stamp = _pack_stamp(info, self.directory_key)
                if stamp is not None and _stamp(fd, name, self.directory_key) == stamp:
                    self._add(stamp, data)
                    if self.origins is not None:
                        self.origins.observe(name, info, text)
            return text, data

        with store._open_flat_section(self.directory.parent, self.directory.name) as fd:
            yield read

    def has_filter(self, conn: sqlite3.Connection) -> bool:
        layout = _RECORD if self.records else _REVIEW
        data = read_filter(conn, self.directory, maximum=_MAX_FILES * layout.size)
        return bool(data) and len(data) % layout.size == 0

    def packed(self) -> bytes:
        # Omit the directory prefix, which uses this process's hash seed.
        if not self.records:
            return b"".join(_REVIEW.pack(stamp[8:], key) for stamp, key in self.current.items())
        return b"".join(
            _RECORD.pack(
                stamp[8:], key.record_id, key.subject, key.summary, key.displayed, key.term_count,
                key.term_mask.to_bytes(32, "little"), key.order, key.possible_expiry,
            )
            for stamp, key in self.current.items()
        )

    def publish(self) -> None:
        self.memo.entries = self.current


def matching_records(
    home: Path, candidate: _Row, threshold: int, *, admits: Callable[[_Row], bool] | None = None,
) -> list[_Row]:
    """Keep a superset of all duplicates, subject holders and similarity hints."""
    summary = str(candidate.get("summary", ""))
    normalized = normalized_summary_key(summary)
    key = _digest(normalized)
    subject = record_subject(candidate)
    subject_key = _digest(subject) if subject else None
    terms = memory_summary_terms(summary)
    mask = _mask(terms)
    best_shared, best_union, best_order = threshold, 100, 0

    def possible(other: _RecordKeys) -> bool:
        if key == other.summary or subject_key == other.subject or other.term_count < 0:
            return True
        # An absent bit proves at least one query term is absent. A hash
        # collision can only increase this upper bound on the intersection.
        shared = min(other.term_count, len(terms) - (mask & ~other.term_mask).bit_count())
        union = len(terms) + other.term_count - shared
        delta = shared * best_union - union * best_shared
        return delta > 0 or (delta == 0 and (not other.order or other.order >= best_order))

    files = _matching_files(home, "records", _records, _record_keys, possible)
    if admits is None:
        return store._classify_record_files(files)[0]

    # Only the confined skip-on-duplicate path can tighten the bound. A
    # reviewer must still see copies from outside the candidate's scope.
    skip = {"", *_string_list(candidate.get("derived_from", []))}
    rows = []
    for row, name in files:
        if not store._classify_record_files(((row, name),))[0] or not admits(row):
            continue
        rows.append(row)
        if not terms or str(row.get("record_id", "")) in skip:
            continue
        text = str(row.get("summary", ""))
        # An exact copy still needs its review checked by admission. An
        # orphan, or a fully redacted row, cannot establish a lower bound.
        if normalized_summary_key(text) in {"", "[redacted]", normalized}:
            continue
        other = memory_summary_terms(text)
        shared = len(terms & other)
        union = len(terms) + len(other) - shared
        delta = shared * best_union - union * best_shared
        if delta >= 0:
            order = _order_bucket(row)
            if delta > 0 or order > best_order:
                best_shared, best_union, best_order = shared, union, order
    return rows


def matching_candidates(home: Path, key: str) -> Iterator[_Row]:
    wanted = hash(key)

    def project(row: _Row) -> int:
        return hash(normalized_summary_key(str(row.get("summary", ""))))

    for row, _ in _matching_files(home, "candidates", _candidates, project, lambda value: value == wanted):
        yield row


def matching_reviews(home: Path, review_ids: set[str]) -> dict[str, _Row]:
    wanted = set(map(_digest, review_ids))

    def project(row: _Row) -> int:
        return _digest(str(row.get("review_id", "")))

    return store.index_project_memory_reviews([
        row for row, _ in _matching_files(home, "reviews", _reviews, project, wanted.__contains__)
        if str(row.get("review_id", "")) in review_ids
    ])


def unique_hint_records(home: Path, wanted: set[str]) -> list[_Row] | None:
    """Only the named rows when no duplicate or subject could change the verdict."""
    ids = set(map(_digest, wanted))
    counts: Counter[int] = Counter()

    def include(keys: _RecordKeys) -> bool:
        counts[keys.displayed] += 1
        return keys.record_id in ids

    rows = [
        row for row, _ in _matching_files(home, "records", _records, _record_keys, include)
        if str(row.get("record_id", "")) in wanted
    ]
    if len(rows) != len(wanted) or {str(row.get("record_id", "")) for row in rows} != wanted:
        return None
    for row in rows:
        displayed = normalized_summary_key(_redact_admitted_text(str(row.get("summary", ""))))
        if record_subject(row) or row.get("operation_id") or displayed == "[redacted]" or counts[_digest(displayed)] != 1:
            return None
    return rows
