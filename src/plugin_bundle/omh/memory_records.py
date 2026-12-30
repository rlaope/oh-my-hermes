"""Reviewed project-memory records as a prefetch section.

The reviewed store (`memory/records/`, `project_memory_record/v2`) and the
provider used to be two products that never met. `omh memory recall` ranked the
records into a pack for a coding handoff, and the Hermes provider served only
memory blocks, so a record the reviewer admitted never reached a Hermes turn --
measured on a machine three weeks into daily use: zero records rendered, ever.

This module is the bridge, and it no longer ranks anything itself. The first
version carried a reduced ranker -- query overlap, then recency -- which meant
a record about another project or another executor reached every Hermes turn,
and pins, usage, attention, lifecycle and character budgets that the handoff
honoured were silently ignored here. Selection now goes through
`memory_recall_selector.select_memory_recall`, the same contract the handoff
uses, fed with the same store snapshots (records, immutable reviews, operation
states, usage counters, pins) read from the provider's homes. This module
reads the snapshot, states the explicit scope allowlist, renders the selected
records into one bounded section, and reports exactly which records that
section carries. No model call, no network, no import of the `omh` control
plane (the Hermes process cannot import it).

It also writes the two per-record counters: `served.json`, one count per
record a prefetch returned to Hermes, which nothing ranks on, and
`usage.json`, the counter the ranking reads, which a model confirmation adds
to beside the control plane's handoff attachments.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import hashlib
import json
import marshal
from pathlib import Path
import re
import sys
from typing import Any
import zlib

from .awareness_delivery import _awareness_delivery_lock
from .hermes_memory import (
    ExpiryReadWindow,
    PRINCIPAL_PROJECT_MEMORY_RECORD_SCHEMA_VERSION,
    PROJECT_MEMORY_RECORD_SCHEMA_VERSION,
    RECORDS_DIRECTORY_LABEL,
    REVIEWS_DIRECTORY_LABEL,
    _read_reviews as _direct_read_reviews,
    _reviewed_records as _direct_reviewed_records,
    read_reviewed_records,
)
from .memory_recall_selector import LiveReplayMemo, MemoryRecallSelection, select_memory_recall
from .memory_recall_support import PROJECT_MEMORY_RECALL_PACK_SCHEMA_VERSION, point_in_time_cue, query_names_record_topic, record_attention_tier
from .memory_sqlite_index import DEFAULT_SEMANTIC_THRESHOLD, directory_fingerprint, load_cached_json_dir, restore_owner_filters
from .memory_store_io import atomic_write_json, guard_store_write
from .memory_subject_reviews import subject_review_guards

DEFAULT_RECORD_RENDER_BUDGET_CHARS = 2400
DEFAULT_RECORD_LIMIT = 6
RECORD_SUMMARY_LIMIT_CHARS = 500
# A recalled point-in-time snapshot ("As of 2026-10-30 (v0.1.7), nanran has
# ...") is marked on its element, with one shared line per section saying what
# the mark asks. Capture's `point_in_time` advice reaches only the session that
# saved the record; the state usually changes weeks later in another session,
# which sees the record only here. The cue is capture's own
# (`point_in_time_cue`), narrowed to facts and decisions: an episode is an
# event, which never changes, so a mark there would invite a wrong `replaces`.
# Every byte is replayed per turn, so the mark is one attribute and the rule is
# one line, never per record. The mark is advisory: records are admitted
# exactly as without it, and it is added only when the whole section still fits.
SNAPSHOT_RECORD_ATTRIBUTE = ' snapshot="as-of"'
SNAPSHOT_RECORD_TYPES = ("fact", "decision")
SNAPSHOT_RULE = (
    'Records marked snapshot="as-of" describe something as it stood on a date or version, and still hold until it '
    "changes. When that same thing changes, save its new state with replaces set to that id; something newly added "
    "is its own record, saved without replaces."
)
SNAPSHOT_RECALL_LINE = f"  <snapshots>{SNAPSHOT_RULE}</snapshots>"
# The live provider serves the Hermes session itself, so the perspective lens
# is Hermes: records observed about another executor stay out of the turn.
PREFETCH_EXECUTOR_TARGET = "hermes"
# Sidecar schemas the control plane writes (`omh.workflows.memory`); the plugin
# reads them with the same identifiers so a foreign or older sidecar is ignored
# rather than misread. `test_memory_prefetch_canonical` pins both to the
# control-plane constants.
MEMORY_RECALL_USAGE_SCHEMA_VERSION = "omh_memory_recall_usage/v1"
MEMORY_PINS_SCHEMA_VERSION = "omh_memory_pins/v1"
# How often a prefetch actually handed a record to Hermes. A separate file from
# `usage.json` on purpose: the ranking reads `usage.json` and nothing else, so
# a served count can never raise the rank that earns the next serve.
MEMORY_SERVED_SCHEMA_VERSION = "omh_memory_served/v1"
# Each served entry also keeps the distinct questions that served it, as
# `query_keys`: the first 12 hex chars of the sha256 of the normalized prefetch
# query (lowercase, whitespace collapsed, stripped), newest last, at most 8.
# A serve count alone says how often a record rode a pack, not how many
# different questions needed it, and the dreaming brief's promote rows need the
# second. A key is a digest, never query text; 8 keys keep an entry under
# ~150 bytes, so the 500-entry cap below still bounds the file.
SERVED_QUERY_KEYS_MAX = 8
SERVED_QUERY_KEY_HEX_CHARS = 12
# The control plane's cap on usage entries (`_RECALL_USAGE_MAX_ENTRIES`),
# shared by both counters so neither file grows without bound.
COUNTER_MAX_ENTRIES = 500
# Both counters are hints, so a count dropped under contention is the right
# outcome; the control plane waits the same 1s on `usage.json`.
COUNTER_LOCK_TIMEOUT_SECONDS = 1.0
# The same reference shape the control plane accepts for operation ids, so an
# unsafe id is classified `invalid` here exactly as the handoff classifies it.
_SAFE_REF = re.compile(r"^[A-Za-z0-9_.:-]{1,120}$")


def has_open_resolution(record: dict[str, Any]) -> bool:
    """A necessary marker only. Eligibility and the deadline still decide."""
    raw = record.get("staleness")
    return isinstance(raw, dict) and raw.get("resolution") == "open"


@dataclass(frozen=True, repr=False, slots=True)
class _DecodedOwnerRows:
    """Static inputs for one private v2 store with no per-record lenses.

    Ownership of both the records and the winning review map stays with
    one decoded read window. No query, scope decision or ranking is cached.
    """

    records: tuple[dict[str, Any], ...]
    owners: tuple[tuple[str, Path], ...]
    slots: tuple[tuple[str, str], ...]
    open_rows: tuple[dict, ...]
    origins: tuple[dict, ...]

    def size(self) -> int:
        # These tuples only reference existing values. Count the new
        # containers, including each (id, owner) and (review, tier) pair.
        # Decline retention on interpreters without object sizing.
        size = sys.getsizeof(self, 0)
        if not size:
            return 0
        return (
            size + sum(map(sys.getsizeof, (self.records, self.owners, self.slots, self.open_rows, self.origins)))
            + sum(map(sys.getsizeof, self.owners)) + sum(map(sys.getsizeof, self.slots))
        )

    @classmethod
    def build(cls, directory: Path, records: list[dict], reviews: dict) -> _DecodedOwnerRows | None:
        if not records:
            return None
        owners: dict[str, Path] = {}
        slots = []
        used_reviews = set()
        for row in records:
            rid = row.get("record_id")
            if (
                type(rid) is not str or not rid or rid in owners
                or row.get("schema_version") != PROJECT_MEMORY_RECORD_SCHEMA_VERSION
                or "identity" in row or "perspective" in row or row.get("subject") or row.get("operation_id")
            ):
                return None
            admission = row.get("admission")
            review_id = admission.get("review_id") if isinstance(admission, dict) else None
            if type(review_id) is not str or not review_id or review_id in used_reviews:
                return None
            review = reviews.get(review_id)
            tier = record_attention_tier(row)
            if not isinstance(review, dict) or review.get("review_id") != review_id or tier == "archive":
                return None
            used_reviews.add(review_id)
            owners[rid] = directory
            slots.append((review_id, tier))
        return cls(
            tuple(records), tuple(owners.items()), tuple(slots),
            tuple(record for record in records if has_open_resolution(record)),
            tuple(record for record in records if record.get("source_ref")),
        )


@dataclass(frozen=True)
class RecordStoreSnapshot:
    """What the selector needs from the stores, read once, never written."""

    records: tuple[dict[str, Any], ...]
    reviews: dict[str, dict[str, object]]
    operation_states: dict[str, str]
    usage: dict[str, dict[str, object]]
    pins: frozenset[str]
    home_digests: tuple[str, ...]
    # Basenames of record and review files the reader skipped as unreadable
    # or unparseable, plus a directory label for a directory it could not
    # list. Names only, never content. Empty means every file was read.
    unreadable: tuple[str, ...] = ()
    # True when a records or reviews directory could not be listed at all: the
    # store may be full, and this snapshot cannot say.
    store_read_error: bool = False
    # Resolved `<home>/memory` directories backing this snapshot (for optional
    # sidecar embedding lookup).
    memory_dirs: tuple[Path, ...] = ()
    # Whether this snapshot permits writing back to derived SQLite caches.
    write_cache: bool = True
    # Owning `<home>/memory` directory per winning record_id (multi-home safe).
    record_memory_dirs: tuple[tuple[str, Path], ...] = ()
    # A prior review can withhold obsolete facts, never supply a record.
    subject_guards: tuple[dict[str, Any], ...] = ()
    _replay_memo: LiveReplayMemo | None = field(default=None, repr=False, compare=False)
    _owner_rows: _DecodedOwnerRows | None = field(default=None, repr=False, compare=False)
    _packed_pair_keys: list[bytes | None] | None = field(default=None, repr=False, compare=False)
    _digest_sources: dict[Path, tuple[bytes, list[dict[str, Any]]]] = field(
        default_factory=dict, repr=False, compare=False,
    )

    def digest_records(self, home: Path) -> list[dict[str, Any]] | None:
        """An owner digest counts every file, even outside the recall lens.

        Reuse only the unmerged rows from this render. A partial directory,
        legacy records or v3's extra validation require the ordinary scanner.
        """
        source = self._digest_sources.get(home)
        if source is None:
            return None
        stamp, rows = source
        if any(row.get("schema_version") != PROJECT_MEMORY_RECORD_SCHEMA_VERSION for row in rows):
            return None
        if directory_fingerprint(home / "memory" / "records", max_files=_MAX_WINDOW_ROWS) != stamp:
            return None
        return rows


def _read_reviews(
    directory: Path,
    *,
    unreadable: list[str] | None = None,
    write_cache: bool = True,
    compact: bool = False,
) -> dict[str, dict[str, object]]:
    """Read reviews incrementally via ``index.sqlite``, falling back to direct JSON scan."""
    cached = load_cached_json_dir(
        directory.parent,
        "reviews",
        directory,
        unreadable=unreadable,
        directory_label=REVIEWS_DIRECTORY_LABEL,
        write_cache=write_cache,
        compact=compact,
    )
    if cached is None:
        return _direct_read_reviews(directory, unreadable=unreadable)
    reviews: dict[str, dict[str, object]] = {}
    for review in cached:
        if isinstance(review, dict) and isinstance(review.get("review_id"), str):
            reviews[review["review_id"]] = review
    return reviews


def _reviewed_records(
    home: Path,
    reviews: dict[str, dict[str, object]],
    *,
    unreadable: list[str] | None = None,
    write_cache: bool = True,
    compact: bool = False,
    missing_reviews: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Read v2/v3 reviewed records incrementally via ``index.sqlite``, falling back to JSON scan."""
    cached = load_cached_json_dir(
        home,
        "records",
        home / "records",
        unreadable=unreadable,
        directory_label=RECORDS_DIRECTORY_LABEL,
        write_cache=write_cache,
        compact=compact,
    )
    if cached is None:
        return _direct_reviewed_records(home, reviews, unreadable=unreadable, missing_reviews=missing_reviews)
    records: list[dict[str, Any]] = []
    for data in cached:
        if not isinstance(data, dict) or data.get("schema_version") not in (
            PROJECT_MEMORY_RECORD_SCHEMA_VERSION,
            PRINCIPAL_PROJECT_MEMORY_RECORD_SCHEMA_VERSION,
        ):
            continue
        admission = data.get("admission") if isinstance(data.get("admission"), dict) else {}
        review_id = admission.get("review_id") if isinstance(admission, dict) else None
        if isinstance(review_id, str) and review_id in reviews:
            records.append(data)
        elif missing_reviews is not None and data.get("subject"):
            missing_reviews.append(data)
    return records


@dataclass(frozen=True)
class RenderedRecordSection:
    """The section text and the records it actually carries, in order."""

    text: str
    rendered: tuple[dict[str, str], ...]
    omissions: dict[str, int]
    budget_chars: int = DEFAULT_RECORD_RENDER_BUDGET_CHARS
    indexed: tuple[str, ...] = ()


@dataclass(frozen=True)
class PreparedPrefetch:
    """One selection and its rendering under one clock; input to the receipt."""

    selection: MemoryRecallSelection
    section: RenderedRecordSection
    clock: datetime


def read_project_memory_records(
    homes: list[Path] | tuple[Path, ...],
    *,
    unreadable: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Reviewed v2 records from every home, first home wins on a shared record id.

    No replay prefilter: supersession, expiry and review staleness are the
    selector's verdicts at the caller's clock, so the live receipt can name
    them exactly as the handoff does. Legacy display-only records and records
    without a resolvable review never enter the snapshot. ``unreadable``
    collects what the reader skipped (see ``read_reviewed_records``).
    """
    seen: set[str] = set()
    records: list[dict[str, Any]] = []
    for home in homes:
        for record in read_reviewed_records(home, unreadable=unreadable):
            record_id = str(record.get("record_id", "") or "")
            if not record_id or record_id in seen:
                continue
            seen.add(record_id)
            records.append(record)
    return records


# The provider owns the only references to this window, under its render
# lock. Other callers, in particular diagnostics and admission, always read
# their own snapshot. Decoded JSON and timeless replay checks are tied to
# the same window. Scopes, pins, operations and time-sensitive decisions
# are re-evaluated even when both directories are unchanged.
_DECODED_WINDOW_ROWS = 16_384
_MAX_WINDOW_ROWS = 131_072
_MAX_PACKED_INPUT_BYTES = 320 * 1024 * 1024
_PACKED_PAGE_ROWS = 256
_MAX_WINDOW_BYTES = 24 * 1024 * 1024
_PARALLEL_STAMP_ROWS = 2048


@dataclass(frozen=True, repr=False)
class _DecodedHome:
    stamp: tuple[bytes, bytes]
    reviews: dict[str, dict[str, object]]
    records: list[dict[str, Any]]
    missing: list[dict[str, Any]]
    size: int
    covers_all_records: bool
    owner_rows: _DecodedOwnerRows | None = None
    owner_checked: bool = False


def _unpack_pages(pages: tuple[bytes, ...]) -> list[dict[str, Any]]:
    # Only private bytes created by _pack_home in this process. Never
    # unmarshal bytes from the filesystem, a caller or the SQLite sidecar.
    rows = []
    for page in pages:
        rows.extend(marshal.loads(zlib.decompress(page)))
    return rows


@dataclass(frozen=True, repr=False)
class _PackedHome:
    """Bounded immutable pages instead of retaining a large decoded tree."""

    stamp: tuple[bytes, bytes]
    review_pages: tuple[bytes, ...]
    record_pages: tuple[bytes, ...]
    missing_pages: tuple[bytes, ...]
    size: int
    input_size: int
    covers_all_records: bool
    # One reference per record into the bounded replay memo. The keys
    # themselves are already charged to that memo. No expanded row survives.
    pair_keys: list[bytes | None] = field(compare=False)

    @property
    def reviews(self) -> dict[str, dict[str, object]]:
        return {row["review_id"]: row for row in _unpack_pages(self.review_pages)}

    @property
    def records(self) -> list[dict[str, Any]]:
        return _unpack_pages(self.record_pages)

    @property
    def missing(self) -> list[dict[str, Any]]:
        return _unpack_pages(self.missing_pages)


def _decoded_size(home: _DecodedHome, remaining: int) -> int | None:
    """Both row and byte limits can require the packed representation."""
    if max(len(home.records) + len(home.missing), len(home.reviews)) > _DECODED_WINDOW_ROWS:
        return None
    size = 0
    for rows in (home.records, home.missing, home.reviews.values()):
        for row in rows:
            size += len(marshal.dumps(row, 2))
            if size > remaining:
                return None
    return size


def _pack_home(
    home: _DecodedHome, *, remaining: int, input_remaining: int,
) -> _PackedHome | None:
    # Page boundaries bound temporary buffers and let expiry read just
    # the section it needs. Format 4 shares repeated metadata strings
    # within a page. Neither format nor byte stream leaves this process.
    sections = []
    size = input_size = 0
    for rows in (list(home.reviews.values()), home.records, home.missing):
        pages = []
        for offset in range(0, len(rows), _PACKED_PAGE_ROWS):
            raw = marshal.dumps(rows[offset:offset + _PACKED_PAGE_ROWS], 4)
            input_size += len(raw)
            if input_size > input_remaining:
                return None
            page = zlib.compress(raw, level=1)
            size += len(page)
            if size > remaining:
                return None
            pages.append(page)
        sections.append(tuple(pages))
    return _PackedHome(home.stamp, *sections, size, input_size, home.covers_all_records, [None] * len(home.records))


def _home_stamp(directory: Path, *, file_count: list[int] | None = None) -> tuple[bytes, bytes] | None:
    records = directory_fingerprint(directory / "records", max_files=_MAX_WINDOW_ROWS, file_count=file_count)
    reviews = directory_fingerprint(directory / "reviews", max_files=_MAX_WINDOW_ROWS) if records is not None else None
    return (records, reviews) if records is not None and reviews is not None else None


def _recheck_stamp(directory: Path, home: _DecodedHome | _PackedHome) -> tuple[bytes, bytes] | None:
    rows = home.pair_keys if isinstance(home, _PackedHome) else home.records
    return _window_stamp(directory, row_count=len(rows))


def _window_stamp(
    directory: Path, *, row_count: int | None = None, file_count: list[int] | None = None,
) -> tuple[bytes, bytes] | None:
    """Join both full scans before reading, retaining or reusing a window."""
    if sys.platform != "darwin" or sys.maxsize <= 2**32:
        return _home_stamp(directory, file_count=file_count)
    if row_count is None:
        # On APFS the directory link count includes its children. Use it
        # only as a scheduling hint before the first read. A different
        # filesystem can undercount, and non-JSON entries can inflate it.
        try:
            row_count = (directory / "records").lstat().st_nlink - 2
        except (OSError, ValueError):
            return _home_stamp(directory, file_count=file_count)
    if row_count < _PARALLEL_STAMP_ROWS:
        return _home_stamp(directory, file_count=file_count)

    from concurrent.futures import ThreadPoolExecutor

    # Only fingerprints cross this boundary. The worker opens its own
    # directory descriptor and never accesses the window or its replay memo.
    with ThreadPoolExecutor(max_workers=1) as worker:
        try:
            pending = worker.submit(directory_fingerprint, directory / "reviews", max_files=_MAX_WINDOW_ROWS)
        except (RuntimeError, OSError):
            # A constrained host may refuse a new thread.
            return _home_stamp(directory, file_count=file_count)
        if file_count is None:
            records = directory_fingerprint(directory / "records", max_files=_MAX_WINDOW_ROWS)
        else:
            records = directory_fingerprint(directory / "records", max_files=_MAX_WINDOW_ROWS, file_count=file_count)
        reviews = pending.result()
    return (records, reviews) if records is not None and reviews is not None else None


@dataclass(repr=False)
class RecordReadWindow:
    """One local owner session, with a bounded serialized input footprint."""

    _homes: dict[Path, _DecodedHome | _PackedHome] = field(default_factory=dict)
    memo: LiveReplayMemo = field(default_factory=LiveReplayMemo)

    def clear(self) -> None:
        self._homes.clear()
        self.memo = LiveReplayMemo()

    def _owner_rows(self, directory: Path) -> _DecodedOwnerRows | None:
        """Derive private read indexes only after both directory stamps matched."""
        home = self._homes.get(directory)
        if not isinstance(home, _DecodedHome) or not home.covers_all_records or home.missing:
            return None
        if home.owner_checked:
            return home.owner_rows
        rows = _DecodedOwnerRows.build(directory, home.records, home.reviews)
        extra = rows.size() if rows is not None else 0
        if not extra or extra + sum(item.size for item in self._homes.values()) > _MAX_WINDOW_BYTES:
            rows, extra = None, 0
        self._homes[directory] = replace(home, owner_rows=rows, owner_checked=True, size=home.size + extra)
        return rows

    def prime_capture(self, directory: Path, expiry: ExpiryReadWindow) -> None:
        """Prepare a large owner's first write without selecting a queryless pack."""
        restored, stamp = restore_owner_filters(directory)
        if restored:
            if stamp is not None:
                expiry.checked = (stamp, None)
            return
        # A new or unverified store needs a canonical load. Keep its bounded
        # snapshot available to expiry and the first real query.
        if (directory / "records").is_dir():
            self._read(directory, [])

    def complete_records(
        self, directory: Path, stamp: bytes, *, _borrow: bool = False,
    ) -> list[dict[str, Any]] | None:
        """Expiry also counts legacy records and considers unreviewed deadlines.

        One decoded record can come from at most one file. Reuse these rows
        only if they cover the entire directory at the caller's fresh stamp.
        """
        home = self._homes.get(directory)
        if home is None or not home.covers_all_records or home.stamp[0] != stamp:
            return None
        return deepcopy(home.records) if not _borrow and isinstance(home, _DecodedHome) else home.records

    def current_reviews(
        self, directory: Path, *, _borrow: bool = False,
    ) -> dict[str, dict[str, object]] | None:
        home = self._homes.get(directory)
        if home is None or directory_fingerprint(directory / "reviews", max_files=_MAX_WINDOW_ROWS) != home.stamp[1]:
            return None
        return deepcopy(home.reviews) if not _borrow and isinstance(home, _DecodedHome) else home.reviews

    def reviewed_rows(self, directory: Path) -> tuple[list[dict[str, Any]], dict[str, dict[str, object]]] | None:
        """Return this home's own reviewed rows only while both inputs still match."""
        home = self._homes.get(directory)
        if home is None or _home_stamp(directory) != home.stamp:
            return None
        pair = home.records, home.reviews
        return deepcopy(pair) if isinstance(home, _DecodedHome) else pair

    def read(
        self, directory: Path, unreadable: list[str],
    ) -> tuple[dict[str, dict[str, object]], list[dict[str, Any]], list[dict[str, Any]]]:
        """Detach caller-visible rows, including nested review and attention fields.

        Packed pages already restore independent rows. The decoded store
        relies on private immutable objects for both its replay and indexes.
        """
        rows = self._read(directory, unreadable)
        return deepcopy(rows) if isinstance(self._homes.get(directory), _DecodedHome) else rows

    def _read(
        self, directory: Path, unreadable: list[str],
    ) -> tuple[dict[str, dict[str, object]], list[dict[str, Any]], list[dict[str, Any]]]:
        cached = self._homes.get(directory)
        before = _recheck_stamp(directory, cached) if cached is not None else _window_stamp(directory)
        if cached is not None and before == cached.stamp:
            return cached.reviews, cached.records, cached.missing
        if cached is not None:
            del self._homes[directory]
            self.memo = LiveReplayMemo()
        prior_errors = len(unreadable)
        reviews = _read_reviews(directory / "reviews", unreadable=unreadable, compact=True)
        missing: list[dict[str, Any]] = []
        records = _reviewed_records(directory, reviews, unreadable=unreadable, missing_reviews=missing, compact=True)
        if (
            before is not None and len(unreadable) == prior_errors
            and max(len(records) + len(missing), len(reviews)) <= _MAX_WINDOW_ROWS
        ):
            remaining = _MAX_WINDOW_BYTES - sum(home.size for home in self._homes.values())
            file_count: list[int] = []
            if before != _window_stamp(directory, row_count=len(records), file_count=file_count):
                return reviews, records, missing
            complete = file_count == [len(records)]
            try:
                home = _DecodedHome(before, reviews, records, missing, 0, complete)
                size = _decoded_size(home, remaining)
                if size is not None:
                    self._homes[directory] = _DecodedHome(before, reviews, records, missing, size, complete)
                else:
                    available = _MAX_PACKED_INPUT_BYTES - sum(
                        item.input_size for item in self._homes.values() if isinstance(item, _PackedHome)
                    )
                    packed = _pack_home(home, remaining=remaining, input_remaining=available)
                    if packed is not None:
                        self._homes[directory] = packed
            except (ValueError, OverflowError, RecursionError, zlib.error):
                # Retention is optional. The normal snapshot is still complete.
                return reviews, records, missing
        return reviews, records, missing


def read_record_store_snapshot(
    homes: list[Path] | tuple[Path, ...],
    *,
    write_cache: bool = True,
    _window: RecordReadWindow | None = None,
    _provider_render: bool = False,
) -> RecordStoreSnapshot:
    """Records, reviews, operation states, usage and pins from every home.

    First home wins on a shared record id, review id or usage entry, matching
    `read_project_memory_records`; pins are a union because a pin in either
    store is a delivery-priority hint, never an eligibility input.
    """
    # Each home's reviews are read once, for its records' review check and for
    # the snapshot (a live turn renders from this, so a second read of every
    # review cost every turn); records are `read_project_memory_records`'.
    unreadable: list[str] = []
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    reviews: dict[str, dict[str, object]] = {}
    usage: dict[str, dict[str, object]] = {}
    memory_dirs: list[Path] = []
    record_memory_dirs: list[tuple[str, Path]] = []
    guards: list[dict[str, Any]] = []
    if _window is not None:
        expected = {Path(home).expanduser() / "memory" for home in homes}
        if not _window._homes.keys() <= expected:
            _window.clear()
    digest_sources = {}
    memoizable = _window is not None and write_cache
    owner_rows = None
    for home in homes:
        memory_dir = Path(home).expanduser() / "memory"
        memory_dirs.append(memory_dir)
        if _window is not None and write_cache:
            read = _window._read if _provider_render else _window.read
            home_reviews, local_records, missing = read(memory_dir, unreadable)
            retained = _window._homes.get(memory_dir)
            if retained is not None and retained.covers_all_records:
                digest_sources[memory_dir.parent] = (retained.stamp[0], local_records)
            # The private single-home projection has already checked for
            # duplicate IDs, subjects, operations and missing reviews. Pins
            # and usage remain live inputs on every turn.
            if _provider_render and len(homes) == 1:
                owner_rows = _window._owner_rows(memory_dir)
                if owner_rows is not None:
                    reviews = home_reviews
                    usage = _read_usage(memory_dir / "usage.json")
                    continue
            if retained is None and (home_reviews or local_records or missing):
                memoizable = False
        else:
            home_reviews = _read_reviews(memory_dir / "reviews", unreadable=unreadable, write_cache=write_cache)
            missing: list[dict[str, Any]] = []
            local_records = _reviewed_records(
                memory_dir, home_reviews, unreadable=unreadable, write_cache=write_cache, missing_reviews=missing,
            )
        guards.extend(subject_review_guards(
            memory_dir.parent, local_records + missing if missing else local_records, home_reviews, write_cache=write_cache,
        ))
        for record in local_records:
            record_id = str(record.get("record_id", "") or "")
            if record_id and record_id not in seen:
                seen.add(record_id)
                records.append(record)
                record_memory_dirs.append((record_id, memory_dir))
        for review_id, review in home_reviews.items():
            reviews.setdefault(review_id, review)
        for record_id, entry in _read_usage(memory_dir / "usage.json").items():
            usage.setdefault(record_id, entry)
    pair_keys = None
    if _window is not None and memoizable:
        packed = any(isinstance(home, _PackedHome) for home in _window._homes.values())
        if packed != _window.memo.packed:
            _window.memo = LiveReplayMemo(packed=packed)
        # Only the provider consumes freshly restored rows itself, in store
        # order, under its render lock. A public snapshot may be edited, and
        # merging homes could supply another winner for the same review ID.
        # Both cases must keep hashing the complete pair at lookup.
        if _provider_render and len(memory_dirs) == 1:
            source = _window._homes.get(memory_dirs[0])
            if isinstance(source, _PackedHome) and len(source.pair_keys) == len(records):
                pair_keys = source.pair_keys
    return RecordStoreSnapshot(
        records=owner_rows.records if owner_rows else tuple(records),
        reviews=reviews,
        operation_states={} if owner_rows else _operation_states(homes, records),
        usage=usage,
        pins=frozenset(read_record_pins(homes)),
        home_digests=tuple(_sha256(str(Path(home).expanduser().resolve())) for home in homes),
        unreadable=tuple(unreadable),
        store_read_error=any(name in (RECORDS_DIRECTORY_LABEL, REVIEWS_DIRECTORY_LABEL) for name in unreadable),
        memory_dirs=tuple(memory_dirs),
        write_cache=write_cache,
        record_memory_dirs=owner_rows.owners if owner_rows else tuple(record_memory_dirs),
        _owner_rows=owner_rows,
        # The selector resolves these after scope, principal and perspective.
        # An unrelated same-ID record in another home cannot clear a guard.
        subject_guards=tuple(guards),
        _replay_memo=_window.memo if _provider_render and _window is not None and memoizable else None,
        _packed_pair_keys=pair_keys,
        _digest_sources=digest_sources,
    )


def prefetch_scope_allowlist(
    *,
    project_identity: str,
    session_id: str = "",
    principal_ref: str = "",
    include_legacy_personal: bool = True,
    channel_ref: str = "",
) -> list[dict[str, str]]:
    """Explicit user-global, current project, principal, channel and current thread labels.

    Nothing is inferred from a stored record, and nothing ever widens to a
    wildcard. A blank project identity drops the project label rather than
    the whole allowlist, on a nonshared surface only (owner decision
    2026-10-13). Before that it yielded an empty allowlist and an empty pack,
    and a capture made outside a repository defaults to user scope, so every
    such fact was written and then never recalled where it was stated. The
    project label is what keeps one repository's records out of another; with
    none resolved, no project record is admitted at all, and what remains is
    a subset of the allowlist the same session would get inside any
    repository. A shared surface reads no user-global record, so its
    allowlist stays empty and fails closed as before, unless it names a
    principal or a messenger channel (`channel_ref`): those labels admit
    only records bound to that principal or scoped to that channel, so they
    need no repository either.
    `prefetch_required_scope_kinds` is the matching requirement.
    """
    identity = str(project_identity or "").strip()
    if not identity and not include_legacy_personal and not principal_ref and not channel_ref:
        return []
    scopes = ([{"kind": "user-global", "ref": "default"}] if include_legacy_personal else [])
    if identity:
        scopes.append({"kind": "project", "ref": identity})
    if principal_ref:
        scopes.append({"kind": "user", "ref": principal_ref})
    if channel_ref:
        scopes.append({"kind": "channel", "ref": channel_ref})
    thread = str(session_id or "").strip()
    if thread:
        scopes.append({"kind": "thread", "ref": thread})
    return scopes


def prefetch_required_scope_kinds(project_identity: str) -> tuple[str, ...]:
    """A project label is required exactly when one resolved; see `prefetch_scope_allowlist`."""
    return ("project",) if str(project_identity or "").strip() else ()


def select_prefetch_records(
    snapshot: RecordStoreSnapshot,
    query: str = "",
    *,
    allowed_scopes: list[dict[str, str]] | tuple[dict[str, str], ...],
    session_id: str = "",
    executor_target: str = PREFETCH_EXECUTOR_TARGET,
    limit: int = DEFAULT_RECORD_LIMIT,
    max_chars: int | None = None,
    now: datetime | None = None,
    policy: dict[str, object] | None = None,
    query_intent: str | None = None,
    principal_context: dict[str, object] | None = None,
    shared_surface: bool = False,
    required_scope_kinds: tuple[str, ...] = ("project",),
    query_fallback: bool = True,
    session_served: Mapping[str, str] | None = None,
    semantic_scores: Mapping[str, float] | None = None,
    embed_fn: Callable[[str], Sequence[float] | None] | None = None,
    semantic_threshold: float = DEFAULT_SEMANTIC_THRESHOLD,
    _live_receipt: bool = False,
) -> MemoryRecallSelection:
    """The canonical selection for a live prefetch: delivery mode, never inspection."""
    return select_memory_recall(
        list(snapshot.records),
        str(query or ""),
        allowed_scopes=list(allowed_scopes),
        required_scope_kinds=required_scope_kinds,
        inspection=False,
        review_resolver=snapshot.reviews,
        subject_guards=snapshot.subject_guards,
        operation_states=snapshot.operation_states,
        policy=policy,
        usage=snapshot.usage,
        pins=set(snapshot.pins),
        executor_target=executor_target,
        session_id=session_id,
        limit=limit,
        max_chars=max_chars,
        now=now,
        query_intent=query_intent,
        principal_context=principal_context,
        shared_surface=shared_surface,
        query_fallback=query_fallback,
        session_served=session_served,
        semantic_scores=semantic_scores,
        embed_fn=embed_fn,
        semantic_threshold=semantic_threshold,
        _live_receipt=_live_receipt,
        _replay_memo=snapshot._replay_memo,
        _packed_pair_keys=snapshot._packed_pair_keys,
        _decoded_slots=(
            snapshot._owner_rows.slots
            if snapshot._owner_rows is not None and snapshot.records is snapshot._owner_rows.records else None
        ),
        memory_dirs=snapshot.memory_dirs,
        record_memory_dirs=dict(snapshot.record_memory_dirs) if snapshot.record_memory_dirs else None,
        write_cache=snapshot.write_cache,
    )


def prepare_prefetch_records(
    snapshot: RecordStoreSnapshot,
    query: str = "",
    *,
    allowed_scopes: list[dict[str, str]] | tuple[dict[str, str], ...],
    session_id: str = "",
    executor_target: str = PREFETCH_EXECUTOR_TARGET,
    limit: int = DEFAULT_RECORD_LIMIT,
    max_chars: int | None = None,
    budget_chars: int = DEFAULT_RECORD_RENDER_BUDGET_CHARS,
    now: datetime | None = None,
    policy: dict[str, object] | None = None,
    query_intent: str | None = None,
    principal_context: dict[str, object] | None = None,
    shared_surface: bool = False,
    required_scope_kinds: tuple[str, ...] = ("project",),
    query_fallback: bool = True,
    session_served: Mapping[str, str] | None = None,
    index_fallback: bool = False,
    full_text_ids: frozenset[str] | set[str] = frozenset(),
    index_unqueried: bool = False,
    semantic_scores: Mapping[str, float] | None = None,
    embed_fn: Callable[[str], Sequence[float] | None] | None = None,
    semantic_threshold: float = DEFAULT_SEMANTIC_THRESHOLD,
    _live_receipt: bool = False,
) -> PreparedPrefetch:
    """Select, then render, under one clock. The receipt is built from this."""
    clock = now if now is not None else _utc_now()
    selection = select_prefetch_records(
        snapshot,
        query,
        allowed_scopes=allowed_scopes,
        session_id=session_id,
        executor_target=executor_target,
        limit=limit,
        max_chars=max_chars,
        now=clock,
        policy=policy,
        query_intent=query_intent,
        principal_context=principal_context,
        shared_surface=shared_surface,
        required_scope_kinds=required_scope_kinds,
        query_fallback=query_fallback,
        session_served=session_served,
        semantic_scores=semantic_scores,
        embed_fn=embed_fn,
        semantic_threshold=semantic_threshold,
        _live_receipt=_live_receipt,
    )
    shown = frozenset(full_text_ids)
    if index_fallback and "query_fallback" in selection.pack:
        # The fallback readmits a record that met the query only through a
        # suffix rule with its own score (every other readmitted record
        # scores 1). When that stemmed word is one of the record's own topic
        # words ("tickets" for subject `ticket-tool-db-choice`), the message
        # names its subject in another form and it is shown as the singular
        # would be; a hit only in the summary ("Write a commit message" on
        # "50 writes per day") stays withheld.
        by_id = {str(record.get("record_id", "")): record for record in snapshot.records}
        shown |= {
            str(item.get("record_id", ""))
            for item in selection.pack.get("included_records", [])
            if isinstance(item, dict)
            and isinstance(item.get("score"), int) and not isinstance(item.get("score"), bool) and item["score"] > 1
            and query_names_record_topic(by_id.get(str(item.get("record_id", "")), {}), query)
        }
    effective_index_unqueried = index_unqueried and not bool(
        selection.configuration.get("graph_expansion") or selection.configuration.get("hybrid_semantic")
    )
    return PreparedPrefetch(selection, render_selected_memory_records(
        selection, snapshot.records, budget_chars=budget_chars, index_fallback=index_fallback, full_text_ids=shown,
        index_unqueried=effective_index_unqueried,
    ), clock)


def render_selected_memory_records(
    selection: MemoryRecallSelection,
    records: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    *,
    budget_chars: int = DEFAULT_RECORD_RENDER_BUDGET_CHARS,
    index_fallback: bool = False,
    full_text_ids: frozenset[str] | set[str] = frozenset(),
    index_unqueried: bool = False,
) -> RenderedRecordSection:
    """Render the canonical selection in its order, bounded by the section budget.

    Selection already applied the record and character budgets; the only cut
    this renderer makes is the serialized section bound, and it reports that
    cut as `render_budget_exhausted` beside the selector's own `over_budget`
    count so the pack can still say "this is not everything". The rendered
    tuple names exactly the records inside the returned text, each with the
    digest of its stored summary -- the same digest an incident anchors on.

    With ``index_fallback``, a pack the active-tier fallback served shows only
    ``full_text_ids`` and withholds the rest: they leave no trace in the text,
    and ``indexed`` names them for the receipt. ``index_unqueried`` does the
    same for a pack whose query had no terms at all, which selects every
    in-scope record unranked: the caller says so, since the pack cannot.
    """
    pack = selection.pack
    if pack.get("schema_version") != PROJECT_MEMORY_RECALL_PACK_SCHEMA_VERSION:
        raise ValueError("incompatible recall pack schema for prefetch rendering")
    included = pack.get("included_records")
    if not isinstance(included, list):
        raise ValueError("incompatible recall pack: included_records is not a list")
    by_id = {str(record.get("record_id", "")): record for record in records}
    items: list[dict[str, Any]] = []
    for item in included:
        if not isinstance(item, dict):
            raise ValueError("incompatible recall pack: included record is not an object")
        record_id = str(item.get("record_id", ""))
        if record_id not in by_id:
            raise ValueError("incompatible recall pack: selected record is absent from the snapshot")
        items.append(item)
    indexed: tuple[str, ...] = ()
    if index_fallback and ("query_fallback" in pack or index_unqueried):
        full_items = [item for item in items if str(item["record_id"]) in full_text_ids]
        index_items = [by_id[str(item["record_id"])] for item in items if str(item["record_id"]) not in full_text_ids]
        text, rendered_items = _render_full_text_bounded(
            full_items, budget_chars=budget_chars,
            over_budget=int(selection.exclusion_reason_counts.get("over_budget", 0)),
        )
        indexed = tuple(str(record["record_id"]) for record in index_items)
    else:
        text, rendered_items = _render_bounded(
            items,
            budget_chars=budget_chars,
            limit=None,
            omissions={"render_budget_exhausted": 0, "over_budget": int(selection.exclusion_reason_counts.get("over_budget", 0))},
            preserve_prefix=True,
        )
    rendered = tuple(
        {
            "record_id": str(item.get("record_id", "")),
            "content_digest": _sha256(str(by_id[str(item.get("record_id", ""))].get("summary", "") or "")),
        }
        for item in rendered_items
    )
    omissions = {
        "render_budget_exhausted": len(items) - len(rendered_items) - len(indexed),
        "over_budget": int(selection.exclusion_reason_counts.get("over_budget", 0)),
    }
    return RenderedRecordSection(text=text, rendered=rendered, omissions=omissions, budget_chars=max(budget_chars, 0), indexed=indexed)


def _render_full_text_bounded(
    full_items: list[dict[str, Any]], *, budget_chars: int, over_budget: int,
) -> tuple[str, list[dict[str, Any]]]:
    """The longest full-text prefix within the bound; nothing at all without one.

    An unanswered pack names none of the records it withholds. An English
    line naming them, under Hermes' "should inform all responses" fence,
    turned a Korean user's replies to English (2026-11-08, persona with no
    reply language: 14/20 Korean replies without it, 5/20 with it, Fisher
    p=0.010), and no measured turn read a listed record. The model reaches a
    stored record by `omh_remember` recall, which never withholds.
    """
    if not full_items:
        return "", []

    def section(count: int, mark: bool = False) -> str:
        lines = ["<memory_records>", *(_render_record(record, mark=mark) for record in full_items[:count])]
        unresolved = sum(1 for record in full_items[:count] if _is_open(record))
        if unresolved:
            lines.append(_unresolved_line(unresolved))
        if mark and any(snapshot_marked(record) for record in full_items[:count]):
            lines.append(SNAPSHOT_RECALL_LINE)
        omitted = len(full_items) - count
        if omitted:
            lines.append(f'  <omitted count="{omitted}" reason="render_budget_exhausted" />')
        if over_budget:
            lines.append(f'  <omitted count="{over_budget}" reason="over_budget" />')
        lines.append("</memory_records>")
        return "\n".join(lines)

    # Work backwards so the first fit is the longest full-text prefix.
    for count in range(len(full_items), -1, -1):
        text = section(count)
        if len(text) <= max(budget_chars, 0):
            marked = section(count, mark=True)
            return (marked if len(marked) <= max(budget_chars, 0) else text), full_items[:count]
    return "", []


def origin_record_ids(
    records: list[dict[str, Any]] | tuple[dict[str, Any], ...], session_ids: set[str] | frozenset[str] | list[str] | tuple[str, ...],
) -> frozenset[str]:
    """Records captured in these conversation segments, never inferred from scope."""
    sources = {f"hermes-session:{session_id}" for session_id in session_ids if session_id}
    return frozenset(str(record["record_id"]) for record in records if record.get("source_ref") in sources)


def render_memory_records(
    records: list[dict[str, Any]],
    *,
    budget_chars: int = DEFAULT_RECORD_RENDER_BUDGET_CHARS,
    limit: int = DEFAULT_RECORD_LIMIT,
) -> tuple[str, int]:
    """Bound the entire section, including escaped text and aggregate omissions.

    Return no section when even its omission report cannot fit. The count
    includes only complete record elements, never omission metadata. This is
    the bounded renderer on its own, for callers that already hold an ordered
    list; the provider goes through `render_selected_memory_records`.
    """
    text, rendered = _render_bounded(
        records,
        budget_chars=budget_chars,
        limit=limit,
        omissions={"render_budget_exhausted": 0, "record_limit_reached": 0},
    )
    return text, len(rendered)


def _render_bounded(
    records: list[dict[str, Any]],
    *,
    budget_chars: int,
    limit: int | None,
    omissions: dict[str, int],
    preserve_prefix: bool = False,
) -> tuple[str, list[dict[str, Any]]]:
    if not records:
        return "", []
    rendered: list[dict[str, Any]] = []
    omissions = dict(omissions)
    closing = "</memory_records>"
    used = len("<memory_records>") + 1 + len(closing)
    # Reserve every possible report once, at the largest count it can carry,
    # not an unbounded line per record.
    reserve = sum(
        len(f'\n  <omitted count="{max(len(records), count)}" reason="{reason}" />')
        for reason, count in omissions.items()
    )
    reserve_needed = len(records) > 1 or any(omissions.values())
    # The one-line unresolved summary has its own reserve, at the largest
    # count it can carry, taken whenever ANY record is open regardless of
    # count. It is separate from the omission reserve on purpose: a lone
    # record with nothing omitted skips that reserve so it fits at its exact
    # serialized boundary, but the summary line IS emitted for a lone open
    # record -- so skipping its reserve admitted the record and then blanked
    # the whole section at the closing tag, while folding it into the
    # omission reserve would cut the lone record short of its boundary.
    unresolved_reserve = len("\n" + _unresolved_line(len(records))) if any(_is_open(record) for record in records) else 0
    for record in records:
        if limit is not None and len(rendered) >= max(limit, 0):
            omissions["record_limit_reached"] += 1
            continue
        element = _render_record(record)
        if (preserve_prefix and omissions["render_budget_exhausted"]) or (
            used + 1 + len(element) + (reserve if reserve_needed else 0) + unresolved_reserve > max(budget_chars, 0)
        ):
            omissions["render_budget_exhausted"] += 1
            continue
        used += 1 + len(element)
        rendered.append(record)

    def section(mark: bool) -> str:
        lines = ["<memory_records>", *(_render_record(record, mark=mark) for record in rendered)]
        unresolved = sum(1 for record in rendered if _is_open(record))
        if unresolved:
            lines.append(_unresolved_line(unresolved))
        if mark and any(snapshot_marked(record) for record in rendered):
            lines.append(SNAPSHOT_RECALL_LINE)
        lines.extend(f'  <omitted count="{count}" reason="{reason}" />' for reason, count in omissions.items() if count)
        lines.append(closing)
        return "\n".join(lines)

    text = section(False)
    if len(text) > max(budget_chars, 0):
        return "", []
    marked = section(True)
    return (marked if len(marked) <= max(budget_chars, 0) else text), rendered


def _is_open(record: dict[str, Any]) -> bool:
    return str(record.get("resolution", "") or "") == "open"


def snapshot_marked(record: Mapping[str, Any]) -> bool:
    """Whether recall marks this record as a point-in-time snapshot (pack and tool recall alike)."""
    record_type = str(record.get("record_type", "") or "")
    return record_type in SNAPSHOT_RECORD_TYPES and point_in_time_cue(str(record.get("summary", "") or ""), record_type)


def _unresolved_line(count: int) -> str:
    """One summary line per section, never a banner per record."""
    return f'  <unresolved count="{count}">{count} unresolved records delivered</unresolved>'


def _render_record(record: dict[str, Any], *, mark: bool = False) -> str:
    summary = str(record.get("summary", "") or "")[:RECORD_SUMMARY_LIMIT_CHARS]
    approved = str(record.get("approved_at", "") or "")[:10]
    # An open record carries its delivery marker on the element itself, so a
    # model reading the section sees `open · N days unresolved` beside the
    # summary and cannot read the record as decided. Settled records render
    # exactly as before.
    marker = str(record.get("resolution_marker", "") or "") if _is_open(record) else ""
    resolution = f' resolution="{_attribute(marker)}"' if marker else ""
    snapshot = SNAPSHOT_RECORD_ATTRIBUTE if mark and snapshot_marked(record) else ""
    return (
        f'  <record id="{_attribute(record.get("record_id", ""))}" type="{_attribute(record.get("record_type", ""))}"'
        f' approved="{_attribute(approved)}"{resolution}{snapshot}>{_text(summary)}</record>'
    )


def _read_usage(path: Path) -> dict[str, dict[str, object]]:
    data = _read_json_object(path)
    if data is None or data.get("schema_version") != MEMORY_RECALL_USAGE_SCHEMA_VERSION:
        return {}
    entries = data.get("records")
    if not isinstance(entries, dict):
        return {}
    usage: dict[str, dict[str, object]] = {}
    for record_id, entry in entries.items():
        if not isinstance(entry, dict):
            continue
        times = entry.get("times_recalled")
        usage[str(record_id)] = {
            "times_recalled": times if isinstance(times, int) and not isinstance(times, bool) and times > 0 else 0,
            "last_recalled_at": str(entry.get("last_recalled_at", "")),
        }
    return usage


def read_served_counts(omh_home: Path) -> dict[str, dict[str, object]]:
    """Per-record serve counters; a missing or foreign file reads as empty."""
    data = _read_json_object(Path(omh_home).expanduser() / "memory" / "served.json")
    if data is None or data.get("schema_version") != MEMORY_SERVED_SCHEMA_VERSION:
        return {}
    entries = data.get("records")
    if not isinstance(entries, dict):
        return {}
    served: dict[str, dict[str, object]] = {}
    for record_id, entry in entries.items():
        if not isinstance(entry, dict) or not _SAFE_REF.fullmatch(str(record_id)):
            continue
        times = entry.get("times_served")
        served[str(record_id)] = {
            "times_served": times if isinstance(times, int) and not isinstance(times, bool) and times > 0 else 0,
            "last_served_at": str(entry.get("last_served_at", "")),
            # A file written before the field existed reads as no keys.
            "query_keys": (query_keys := _query_keys(entry.get("query_keys"))),
            # When each key last served this record, so a window counts only the
            # questions asked inside it, not every key the record ever kept.
            "query_key_seen": _query_key_seen(entry.get("query_key_seen"), query_keys),
        }
    return served


def served_query_key(query: str) -> str:
    """The served counter's key for one prefetch query; "" for a query with no text."""
    normalized = " ".join(str(query or "").lower().split())
    return _sha256(normalized)[:SERVED_QUERY_KEY_HEX_CHARS] if normalized else ""


def record_served(omh_home: Path, record_ids: list[str] | tuple[str, ...], *, now: str, query: str = "") -> int:
    """Count one serve per record a prefetch handed to Hermes, and the query that served it. Ranking never reads it."""
    path = Path(omh_home).expanduser() / "memory" / "served.json"
    return _bump_counter(
        path, MEMORY_SERVED_SCHEMA_VERSION, ("times_served", "last_served_at"), record_ids, now, query_key=served_query_key(query)
    )


def record_used(omh_home: Path, record_ids: list[str] | tuple[str, ...], *, now: str) -> int:
    """Count one use in ``usage.json``, the counter the ranking's usage weight reads.

    The same file, schema and lock sidecar the control plane's
    ``record_recall_usage`` writes, so a handoff attachment and a model
    confirmation add to one count.
    """
    path = Path(omh_home).expanduser() / "memory" / "usage.json"
    return _bump_counter(path, MEMORY_RECALL_USAGE_SCHEMA_VERSION, ("times_recalled", "last_recalled_at"), record_ids, now)


def _bump_counter(
    path: Path,
    schema_version: str,
    keys: tuple[str, str],
    record_ids: list[str] | tuple[str, ...],
    now: str,
    *,
    query_key: str = "",
) -> int:
    count_key, stamp_key = keys
    bumped = list(dict.fromkeys(str(record_id) for record_id in record_ids if _SAFE_REF.fullmatch(str(record_id))))
    if not bumped:
        return 0
    # The lock chmods its sidecar's directory by path: check the store chain first.
    guard_store_write(path)
    with _awareness_delivery_lock(path, timeout_seconds=COUNTER_LOCK_TIMEOUT_SECONDS):
        # The raw entries, not a reader's projection: a key this build does not
        # know (another writer's field) survives the rewrite.
        data = _read_json_object(path)
        entries = data.get("records") if data is not None and data.get("schema_version") == schema_version else None
        counters: dict[str, dict[str, object]] = {
            str(key): dict(value) for key, value in (entries.items() if isinstance(entries, dict) else ()) if isinstance(value, dict)
        }
        for record_id in bumped:
            entry = counters.get(record_id, {})
            count = entry.get(count_key)
            previous = count if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 0
            counters[record_id] = {**entry, count_key: previous + 1, stamp_key: now}
            if query_key:
                # Only `served.json` passes a key: a repeat moves to the end, the oldest falls off.
                kept_keys = [key for key in _query_keys(entry.get("query_keys")) if key != query_key]
                query_keys = [*kept_keys, query_key][-SERVED_QUERY_KEYS_MAX:]
                seen = _query_key_seen(entry.get("query_key_seen"), query_keys)
                seen[query_key] = now
                counters[record_id]["query_keys"] = query_keys
                counters[record_id]["query_key_seen"] = {key: seen[key] for key in query_keys if key in seen}
        if len(counters) > COUNTER_MAX_ENTRIES:
            # Never evict a just-counted id; the oldest stamps go first.
            kept = sorted(
                ((key, value) for key, value in counters.items() if key not in bumped),
                key=lambda item: (str(item[1].get(stamp_key, "")), item[0]),
                reverse=True,
            )[: max(COUNTER_MAX_ENTRIES - len(bumped), 0)]
            counters = dict(kept + [(key, counters[key]) for key in bumped])
        atomic_write_json(path, {"schema_version": schema_version, "updated_at": now, "records": dict(sorted(counters.items()))})
    return len(bumped)


def _query_keys(value: object) -> list[str]:
    """Well-formed served query keys, in order, without repeats, at most the cap."""
    keys: list[str] = []
    for item in value if isinstance(value, list) else []:
        if (
            isinstance(item, str)
            and len(item) == SERVED_QUERY_KEY_HEX_CHARS
            and all(char in "0123456789abcdef" for char in item)
            and item not in keys
        ):
            keys.append(item)
    return keys[-SERVED_QUERY_KEYS_MAX:]


def _query_key_seen(value: object, query_keys: list[str]) -> dict[str, str]:
    """Last-serve stamps for the kept keys only; anything else (a dropped key, a non-string) is ignored."""
    if not isinstance(value, dict):
        return {}
    return {key: str(value[key])[:40] for key in query_keys if isinstance(value.get(key), str) and value.get(key)}


def read_record_pins(homes: Sequence[Path]) -> set[str]:
    """Read the same union as a full snapshot without opening unrelated stores."""
    return {record_id for home in homes for record_id in _read_pins(Path(home).expanduser() / "memory" / "pins.json")}


def _read_pins(path: Path) -> set[str]:
    data = _read_json_object(path)
    if data is None or data.get("schema_version") != MEMORY_PINS_SCHEMA_VERSION:
        return set()
    record_ids = data.get("record_ids")
    if not isinstance(record_ids, list):
        return set()
    return {str(record_id) for record_id in record_ids if str(record_id)}


def _operation_states(homes: list[Path] | tuple[Path, ...], records: list[dict[str, Any]]) -> dict[str, str]:
    """State per cited operation, first home that holds the file wins."""
    states: dict[str, str] = {}
    for record in records:
        operation_id = record.get("operation_id")
        if not isinstance(operation_id, str) or not operation_id or operation_id in states:
            continue
        if not _SAFE_REF.fullmatch(operation_id):
            states[operation_id] = "invalid"
            continue
        states[operation_id] = "unavailable"
        for home in homes:
            operation = _read_json_object(Path(home).expanduser() / "memory" / "operations" / f"{operation_id}.json")
            if operation is not None:
                states[operation_id] = str(operation.get("state", ""))
                break
    return states


def _read_json_object(path: Path) -> dict[str, Any] | None:
    try:
        if path.is_symlink() or not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _attribute(value: object) -> str:
    return _text(str(value or "")).replace('"', "&quot;")


def _text(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


__all__ = [
    "DEFAULT_RECORD_LIMIT",
    "DEFAULT_RECORD_RENDER_BUDGET_CHARS",
    "MEMORY_PINS_SCHEMA_VERSION",
    "MEMORY_RECALL_USAGE_SCHEMA_VERSION",
    "MEMORY_SERVED_SCHEMA_VERSION",
    "PREFETCH_EXECUTOR_TARGET",
    "PreparedPrefetch",
    "RECORD_SUMMARY_LIMIT_CHARS",
    "RecordStoreSnapshot",
    "RenderedRecordSection",
    "SERVED_QUERY_KEYS_MAX",
    "SERVED_QUERY_KEY_HEX_CHARS",
    "SNAPSHOT_RULE",
    "has_open_resolution",
    "origin_record_ids",
    "prefetch_required_scope_kinds",
    "prefetch_scope_allowlist",
    "prepare_prefetch_records",
    "read_project_memory_records",
    "read_record_store_snapshot",
    "read_served_counts",
    "record_served",
    "record_used",
    "served_query_key",
    "render_memory_records",
    "render_selected_memory_records",
    "select_prefetch_records",
    "snapshot_marked",
]
