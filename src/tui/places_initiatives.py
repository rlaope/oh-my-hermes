"""Deterministic zero-LLM initiative engine, local dismiss/mute store, and Ctrl+S urgency ranking.

Invariants enforced here:
- Scoped incident identity: ``(profile, connection_epoch, canonical_lineage, source, incident_key)``.
- Repeated refresh/replay of identical inputs is inert (bit-for-bit identical output).
- Repeated occurrences of an existing incident update in place without duplicating cards.
- Distinct ``execution_id``s with identical error/body text remain distinct entries (never collapsed by body hash).
- A green recovery event carrying a different commit SHA (or missing SHA when the incident has one) NEVER resolves an active incident.
- Unstructured CI/log reports remain attributed raw summaries with ``structured_diagnosis=False`` and ZERO fabricated diagnosis.
- A dismissal hides one occurrence of a card; a mute hides its rule until the person takes it back.
- Local dismiss/mute state never writes to Hermes SQLite databases or external channels.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence, Set as AbstractSet
from contextlib import suppress
from dataclasses import dataclass, replace
from enum import IntEnum
import json
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time
from typing import Literal

from ..system.local_store import atomic_write_json, file_lock, is_directory_link
from .places_store import (
    MAX_LINES,
    MAX_PENDING_SUGGESTIONS,
    MAX_TEXT,
    PLACES_ORDER,
    InboxProjection,
    PlaceName,
    SignalsProjection,
    parse_strict_iso_timestamp,
    sanitize_inert_text,
    sanitize_inline,
)

MAX_PREFERENCES_BYTES = 256 * 1024
MAX_VISITS_BYTES = 4096
SNOOZE_SECONDS = 24 * 3600
PREFERENCES_LOCK_SECONDS = 2.0  # another TUI holds it for one small read and write
DEFAULT_PREFERENCES_SUBDIR = "tui"
PREFERENCES_DIR_NAME = "places-preferences"
_PROFILE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
InitiativeStatus = Literal["active", "resolved", "dismissed", "muted"]

_FAILURE_EXECUTION_STATUSES = frozenset({"failed", "unknown", "missed"})
_FAILED_DELIVERY_OUTCOMES = frozenset({"failed", "error", "undelivered", "timeout"})
_SOURCE_STATE_NAMES = {
    "watch": "watches",
    "cron_incident": "cron_incidents",
    "cron_execution": "cron_executions",
    "suggestion": "cron_suggestions",
    "conduit_inbox": "conduit_inbox",
    "plugin_dag": "plugin_dag",
    "plugin_work_board": "plugin_work_board",
}
_MAX_PLUGIN_CARDS = 20
_WAITING_STATES = frozenset({"waiting", "review", "held", "paused", "parked", "needs_input", "needs_you", "blocked"})
_FINISHED_RUN_STATES = frozenset({"done", "cancelled", "stopped"})


class UrgencyTier(IntEnum):
    FAILURE_OR_WATCH = 1
    WAITING_OR_REVIEW = 2
    UNREAD_INBOX = 3
    NONE = 99


@dataclass(frozen=True)
class InitiativeCard:
    id: str
    incident_key: str
    source: str
    place: Literal["inbox", "signals"]
    urgency: int
    title: str
    summary: str
    attribution: str
    profile: str = "default"
    connection_epoch: str = ""
    canonical_lineage: str = ""
    execution_ids: tuple[str, ...] = ()
    commit_sha: str = ""
    structured_diagnosis: bool = False
    status: InitiativeStatus = "active"
    occurrences: int = 1
    first_seen_at: float | None = None
    last_seen_at: float | None = None
    dismissed: bool = False
    muted: bool = False
    snoozed_until: float = 0.0
    session_id: str = ""
    job_id: str = ""


@dataclass(frozen=True)
class RecoverySignal:
    source: str
    incident_key: str = ""
    job_id: str = ""
    commit_sha: str = ""
    execution_id: str = ""
    recovered_at: float | None = None
    profile: str = "default"
    connection_epoch: str = ""
    canonical_lineage: str = ""


@dataclass(frozen=True)
class UnstructuredReport:
    report_id: str
    source: str
    raw_text: str
    execution_id: str = ""
    observed_at: float | None = None
    commit_sha: str = ""
    profile: str = "default"


@dataclass(frozen=True)
class LandingDecision:
    place: PlaceName
    target_id: str | None
    urgency: int
    reason: str


def preferences_path(omh_home: Path | str | None, profile: str) -> Path | None:
    """Return the OMH-owned profile-scoped preference metadata path, or ``None`` if unset or invalid."""
    if omh_home is None:
        return None
    raw_home = str(omh_home).strip()
    clean_profile = profile.strip()
    if (
        not raw_home
        or not clean_profile
        or clean_profile in (".", "..")
        or not _PROFILE_NAME_RE.fullmatch(clean_profile)
    ):
        return None
    return Path(raw_home).expanduser() / DEFAULT_PREFERENCES_SUBDIR / PREFERENCES_DIR_NAME / f"{clean_profile}.json"


def _has_symlink_boundary(path: Path) -> bool:
    if path.is_symlink() or is_directory_link(path.parent):
        return True
    if path.parent.name == PREFERENCES_DIR_NAME and is_directory_link(path.parent.parent):
        return True
    return False


_ReadState = Literal["ok", "absent", "damaged", "refused"]


def _read_metadata(path: Path, limit: int) -> tuple[_ReadState, dict[str, object]]:
    """Bound the read itself, even if a writer replaces a small file during the open."""
    try:
        if _has_symlink_boundary(path):
            return "refused", {}
        # Nonblocking: a named pipe put here would hold a plain open until something wrote to it.
        flags = os.O_RDONLY
        for name in ("O_NOFOLLOW", "O_BINARY", "O_NONBLOCK"):
            flags |= getattr(os, name, 0)
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return "refused", {}
            raw = handle.read(limit + 1)
    except FileNotFoundError:
        return "absent", {}
    except OSError:
        return "refused", {}
    try:
        data = json.loads(raw.decode("utf-8")) if len(raw) <= limit else None
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        return "damaged", {}
    return "ok", data


def _read_preferences(path: Path) -> tuple[_ReadState, dict[str, float], set[str]]:
    state, data = _read_metadata(path, MAX_PREFERENCES_BYTES)
    if state != "ok":
        return state, {}, set()
    saved, keys = data.get("dismissed"), data.get("muted_keys")
    dismissed = {key: parse_strict_iso_timestamp(seen) for key, seen in saved.items()} if isinstance(saved, dict) else {}
    muted = {key for key in keys if isinstance(key, str)} if isinstance(keys, list) else set()
    return "ok", {key: seen for key, seen in dismissed.items() if seen is not None}, muted


@dataclass(frozen=True)
class _Restore:
    through: float


def visits_path(preferences: Path) -> Path:
    # A profile can be named "work.visits", but cannot start with a dot.
    return preferences.with_name(f".{preferences.stem}.visits.json")


def _visit_stamps(data: Mapping[str, object]) -> dict[str, float]:
    now = time.time()
    return {place: float(at) for place, at in data.items()
            if place in PLACES_ORDER and type(at) in (int, float) and 0 < at <= now}


def read_visits(path: Path) -> dict[str, float]:
    """Invalid or missing visits leave the corresponding Place without a baseline."""
    _, data = _read_metadata(path, MAX_VISITS_BYTES)
    return _visit_stamps(data)


def write_visits(path: Path, stamps: Mapping[str, float]) -> None:
    """Merge under the same cross-process lock as preferences. A late save cannot move a visit back."""
    incoming = _visit_stamps(stamps)
    if not incoming:
        return
    with suppress(OSError):
        sidecar = path.with_name(f".{path.name}.lock")
        if _has_symlink_boundary(path) or sidecar.is_symlink() or (sidecar.exists() and not sidecar.is_file()):
            return
        with file_lock(path, private=True, timeout_seconds=PREFERENCES_LOCK_SECONDS) as lock:
            if not lock["enforced"]:
                return
            state, data = _read_metadata(path, MAX_VISITS_BYTES)
            if state == "refused":
                return
            visits = _visit_stamps(data)
            for place, at in incoming.items():
                visits[place] = max(visits.get(place, 0.0), at)
            atomic_write_json(path, visits, private=True)


def _snooze(entry: str) -> tuple[str, float] | None:
    """Read only the ASCII epoch seconds this store writes and the clock can display."""
    head, _, rest = entry.partition(":")
    at, _, key = rest.partition(":")
    if head != "snooze" or not key or len(at) > 10 or not at.isascii() or not at.isdecimal():
        return None
    until = parse_strict_iso_timestamp(int(at))
    if not until:
        return None
    try:
        time.localtime(until)
    except (OverflowError, OSError, ValueError):
        return None
    return key, until


def _active_snoozes(muted: AbstractSet[str], now: float) -> dict[str, float]:
    """Two open windows may snooze the same card independently. Keep the later expiry."""
    snoozes: dict[str, float] = {}
    for entry in muted:
        if found := _snooze(entry):
            key, until = found
            if now < until <= now + SNOOZE_SECONDS:
                snoozes[key] = max(snoozes.get(key, 0.0), until)
    return snoozes


class InitiativePreferenceStore:
    """This profile's dismissals and mutes: in memory, and in one JSON file every open TUI shares.

    A dismissal is a card's key and when the occurrence it hides was last seen, so a newer one shows again. What this
    process changed since the file last took it is kept apart (``_unsaved_*``) and laid over the file's own content on
    each read and write: two TUIs add to each other's choices, and one's unmute is not brought back by the other.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # One read or write of the file at a time in this process; never taken on the render thread.
        self._file_lock = threading.Lock()
        self._dismissed: dict[str, float] = {}
        self._muted: set[str] = set()
        self._unsaved_dismissed: dict[str, float | _Restore] = {}
        self._unsaved_muted: dict[str, bool] = {}  # False: taken back

    def dismiss(self, key: str, seen_at: float | None) -> bool:
        """Hide the occurrence of ``key`` last seen at ``seen_at`` (0 for a source that says no time), and older ones."""
        seen = seen_at or 0.0
        with self._lock:
            if not key or self._dismissed.get(key, -1.0) >= seen:
                return False
            self._dismissed[key] = self._unsaved_dismissed[key] = seen
            return True

    def restore(self, key: str) -> bool:
        """Take a dismissal or a snooze back."""
        with self._lock:
            woken = self._drop_snoozes(lambda named, _at: named == key)
            if key not in self._dismissed:
                return woken
            self._unsaved_dismissed[key] = _Restore(self._dismissed.pop(key))
            return True

    def snooze(self, key: str, until: float) -> bool:
        """Hide ``key``, new occurrences included, until ``until``. Kept beside the mutes as
        ``snooze:<until>:<key>``, which no rule key matches, so the file's shape does not change."""
        now = time.time()
        if not key or type(until) not in (int, float) or not now < until <= now + SNOOZE_SECONDS:
            return False
        deadline = int(until)
        entry = f"snooze:{deadline}:{key}"
        if deadline <= now or not _snooze(entry):
            return False
        with self._lock:
            if _active_snoozes(self._muted, now).get(key, 0.0) >= deadline:
                return False
            self._drop_snoozes(lambda named, at: named == key or at <= now)
            self._muted.add(entry)
            self._unsaved_muted[entry] = True
            return True

    def _drop_snoozes(self, gone: Callable[[str, float], bool]) -> bool:
        """Drop the snoozes ``gone`` picks; the caller holds ``_lock``."""
        found = [entry for entry in self._muted if (snooze := _snooze(entry)) and gone(*snooze)]
        for entry in found:
            self._muted.discard(entry)
            self._unsaved_muted[entry] = False
        return bool(found)

    def mute(self, key: str) -> bool:
        with self._lock:
            if not key or key in self._muted:
                return False
            self._muted.add(key)
            self._unsaved_muted[key] = True
            return True

    def unmute(self, key: str) -> bool:
        with self._lock:
            if key not in self._muted:
                return False
            self._muted.discard(key)
            self._unsaved_muted[key] = False
            return True

    def snapshot(self) -> tuple[dict[str, float], frozenset[str]]:
        with self._lock:
            return dict(self._dismissed), frozenset(self._muted)

    def _lay_unsaved_over(self, dismissed: dict[str, float], muted: set[str]) -> None:
        """This process's unsaved changes over what the file holds; the caller holds ``_lock``."""
        for key, seen in self._unsaved_dismissed.items():
            if isinstance(seen, _Restore):
                # Another window may already have dismissed a more recent occurrence.
                if dismissed.get(key, 0.0) <= seen.through:
                    dismissed.pop(key, None)
            else:
                dismissed[key] = max(dismissed.get(key, seen), seen)
        for key, on in self._unsaved_muted.items():
            (muted.add if on else muted.discard)(key)

    def sync(self, path: Path) -> None:
        """Take what the file says now, another TUI's changes included; one that cannot be read changes nothing."""
        with self._file_lock:
            state, dismissed, muted = _read_preferences(path)
            if state in ("ok", "absent"):
                with self._lock:
                    self._lay_unsaved_over(dismissed, muted)
                    self._dismissed, self._muted = dismissed, muted

    def save(self, path: Path) -> bool:
        """Merge the unsaved changes into the file, under a lock every TUI takes. False: they stay in memory only."""
        try:
            with self._file_lock:
                if _has_symlink_boundary(path):
                    return False
                path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                sidecar = path.with_name(f".{path.name}.lock")
                if _has_symlink_boundary(path) or sidecar.is_symlink() or (sidecar.exists() and not sidecar.is_file()):
                    return False
                with file_lock(path, private=True, timeout_seconds=PREFERENCES_LOCK_SECONDS) as lock:
                    return bool(lock["enforced"]) and self._merge_into(path)
        except OSError:  # the lock's timeout is one too
            return False

    def _merge_into(self, path: Path) -> bool:
        state, dismissed, muted = _read_preferences(path)
        if state == "refused":
            return False
        with self._lock:
            if state == "damaged":  # nothing to merge with: what this process knows is all there is
                dismissed, muted = dict(self._dismissed), set(self._muted)
            taken_dismissed, taken_muted = dict(self._unsaved_dismissed), dict(self._unsaved_muted)
            self._lay_unsaved_over(dismissed, muted)
        snoozes = _active_snoozes(muted, time.time())
        muted = {entry for entry in muted if not entry.startswith("snooze:")}
        muted.update(f"snooze:{int(until)}:{key}" for key, until in snoozes.items())
        payload = {"version": 1, "dismissed": dismissed, "muted_keys": sorted(muted)}
        encoded = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
        if len(encoded) > MAX_PREFERENCES_BYTES:
            return False  # the next read would refuse it, so the last readable file stays
        unique = f"{os.getpid()}.{secrets.token_hex(6)}"
        tmp_path = path.with_name(f".{path.name}.tmp.{unique}")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        try:
            with os.fdopen(os.open(tmp_path, flags, 0o600), "wb") as handle:
                handle.write(encoded)
            if state == "damaged":  # someone's choices may still be readable in it by hand
                kept = path.with_name(f"{path.name}.unreadable.{unique}")
                os.replace(path, kept)
            os.replace(tmp_path, path)
        finally:
            tmp_path.unlink(missing_ok=True)
        if state == "damaged":
            older = re.compile(re.escape(f"{path.name}.unreadable.") + r"\d+\.[0-9a-f]{12}")
            with suppress(OSError):  # the save is done; a copy left over goes with the next one
                for entry in path.parent.iterdir():
                    if entry != kept and older.fullmatch(entry.name):
                        entry.unlink(missing_ok=True)
        with self._lock:
            # A choice made while this was writing is still unsaved; its own save follows.
            for key, seen in taken_dismissed.items():
                if self._unsaved_dismissed.get(key) == seen:
                    del self._unsaved_dismissed[key]
            for key, on in taken_muted.items():
                if self._unsaved_muted.get(key) is on:
                    del self._unsaved_muted[key]
            self._lay_unsaved_over(dismissed, muted)
            self._dismissed, self._muted = dismissed, muted
        return True


def scoped_card_id(
    *,
    profile: str,
    connection_epoch: str,
    canonical_lineage: str,
    source: str,
    incident_key: str,
) -> str:
    """Build deterministic scoped identity for an initiative card."""
    return f"{profile}|{connection_epoch}|{canonical_lineage}|{source}|{incident_key}"


def durable_card_key(card: InitiativeCard) -> str:
    """The card's identity without the connection epoch: a dismissal under this survives a reconnect."""
    return f"{card.profile}|{card.canonical_lineage}|{card.source}|{card.incident_key}"


def cron_job_names(signals: SignalsProjection) -> dict[tuple[str, str], str]:
    """``(profile, job_id)`` to the job's name, for the jobs that have one."""
    return {(w.profile, w.job_id): w.job_name for w in signals.watches if w.job_name != w.job_id}


def cron_title(names: Mapping[tuple[str, str], str], profile: str, job_id: str, at: float | None, error: str) -> str:
    """Job name, time, first error line. The time leads: many runs of a job share that line."""
    when = ""
    if at:
        with suppress(OverflowError, OSError, ValueError):
            when = time.strftime("%m-%d %H:%M", time.localtime(at))
    line = sanitize_inline(error.strip().partition("\n")[0], max_chars=80)
    return " · ".join(filter(None, (names.get((profile, job_id), "Unnamed cron job"), when, line)))


def mute_rule_key(card: InitiativeCard) -> str:
    """Build a profile-scoped rule mute key for an initiative card."""
    clean_profile = card.profile.strip() or "default"
    clean_job = card.job_id.strip()
    if clean_job:
        return f"profile:{clean_profile}|job:{clean_job}"
    clean_inc = card.incident_key.strip()
    if clean_inc:
        return f"profile:{clean_profile}|{clean_inc}"
    return durable_card_key(card)


def mute_keys(card: InitiativeCard) -> tuple[str, ...]:
    """Every key that mutes ``card``: the one Places writes (`mute_rule_key`), and those a hand-edited file may use."""
    job = (card.job_id, f"job:{card.job_id}") if card.job_id else ()
    return (mute_rule_key(card), card.id, durable_card_key(card), card.incident_key, *job)


def _merge_timestamps(
    prev_first: float | None,
    prev_last: float | None,
    new_first: float | None,
    new_last: float | None,
) -> tuple[float | None, float | None]:
    first_candidates = [ts for ts in (prev_first, new_first, new_last) if ts is not None]
    last_candidates = [ts for ts in (prev_last, new_last, new_first) if ts is not None]
    return (
        min(first_candidates) if first_candidates else None,
        max(last_candidates) if last_candidates else None,
    )


def _merge_in_place(existing: InitiativeCard, incoming: InitiativeCard) -> InitiativeCard:
    """Update an existing card in place while keeping identical replay strictly inert."""
    merged_exec_ids = tuple(dict.fromkeys((*existing.execution_ids, *incoming.execution_ids)))
    first_ts, last_ts = _merge_timestamps(
        existing.first_seen_at,
        existing.last_seen_at,
        incoming.first_seen_at,
        incoming.last_seen_at,
    )
    has_new_execution = len(merged_exec_ids) > len(existing.execution_ids)
    incoming_is_older = (
        incoming.last_seen_at is not None
        and existing.last_seen_at is not None
        and incoming.last_seen_at < existing.last_seen_at
    )
    has_newer_timestamp = (
        incoming.last_seen_at is not None
        and (existing.last_seen_at is None or incoming.last_seen_at > existing.last_seen_at)
    )
    is_recurrence = has_new_execution or has_newer_timestamp
    occurrences = existing.occurrences + (1 if is_recurrence else 0)
    base = existing if incoming_is_older else incoming
    commit_sha = (
        (existing.commit_sha or incoming.commit_sha)
        if incoming_is_older
        else (incoming.commit_sha or existing.commit_sha)
    )
    status: InitiativeStatus = (
        "resolved"
        if (existing.status == "resolved" and not is_recurrence and base.status == "active")
        else base.status
    )
    return replace(
        base,
        status=status,
        execution_ids=merged_exec_ids,
        commit_sha=commit_sha,
        occurrences=occurrences,
        first_seen_at=first_ts,
        last_seen_at=last_ts,
    )


def _recovery_resolves_card(card: InitiativeCard, recovery: RecoverySignal) -> bool:
    """Return True iff ``recovery`` validly resolves ``card`` under strict SHA and scope rules."""
    if card.status == "resolved" or (recovery.profile and recovery.profile != card.profile):
        return False
    if recovery.connection_epoch and card.connection_epoch and recovery.connection_epoch != card.connection_epoch:
        return False
    if recovery.canonical_lineage and card.canonical_lineage and recovery.canonical_lineage != card.canonical_lineage:
        return False
    if recovery.source and recovery.source != card.source:
        # Allow cron execution recovery to resolve cron incident on matching job_id.
        if not (recovery.source == "cron_execution" and card.source == "cron_incident"):
            return False

    key_match = bool(recovery.incident_key and recovery.incident_key == card.incident_key)
    job_match = bool(recovery.job_id and card.job_id and recovery.job_id == card.job_id)
    if not (key_match or job_match):
        return False

    # Critical SHA invariant: if the incident is pinned to a commit SHA, a recovery on a
    # different SHA (or without a matching SHA) MUST NOT resolve the incident.
    if card.commit_sha:
        if not recovery.commit_sha or recovery.commit_sha.strip() != card.commit_sha.strip():
            return False

    # A stale recovery timestamped earlier than the incident's last occurrence cannot resolve it.
    if recovery.recovered_at is not None and card.last_seen_at is not None:
        if recovery.recovered_at < card.last_seen_at:
            return False

    return True


def _extract_plugin_waiting_cards(
    signals: SignalsProjection,
    *,
    profile: str,
    connection_epoch: str,
    canonical_lineage: str,
) -> list[InitiativeCard]:
    cards: list[InitiativeCard] = []

    dag = signals.plugin_dag_state
    if isinstance(dag, Mapping):
        dag_inner = dag.get("dag")
        runs = dag_inner.get("runs") if isinstance(dag_inner, Mapping) else None
        if isinstance(runs, Sequence) and not isinstance(runs, (str, bytes)):
            for run in runs:
                if len(cards) >= _MAX_PLUGIN_CARDS:
                    break
                if not isinstance(run, Mapping):
                    continue
                run_id = sanitize_inline(run.get("run") or run.get("id") or run.get("run_id"), max_chars=120)
                state = sanitize_inline(run.get("state") or run.get("status"), max_chars=40).lower()
                counts = run.get("counts") if isinstance(run.get("counts"), Mapping) else {}
                raw_waiting = counts.get("waiting") if "waiting" in counts else run.get("waiting")
                raw_parked = counts.get("parked", 0)
                raw_failed = counts.get("failed", 0)
                waiting_n = raw_waiting if isinstance(raw_waiting, int) and not isinstance(raw_waiting, bool) else 0
                parked_n = raw_parked if isinstance(raw_parked, int) and not isinstance(raw_parked, bool) else 0
                failed_n = raw_failed if isinstance(raw_failed, int) and not isinstance(raw_failed, bool) else 0
                is_failed = state == "failed" or failed_n > 0
                # `waiting` counts the nodes whose turn has not come, which every healthy run has: it is no reason
                # by itself. The person's own pause (`paused`) and a node parked on something outside are.
                is_waiting = state in _WAITING_STATES or (parked_n > 0 and state not in _FINISHED_RUN_STATES)
                if not run_id or (not is_failed and not is_waiting):
                    continue
                title = sanitize_inline(run.get("title") or run_id, max_chars=180)
                summary = sanitize_inline(
                    f"DAG run {state or 'waiting'} (failed={failed_n}, waiting={waiting_n}, parked={parked_n})"
                    if (failed_n or parked_n)
                    else f"DAG run {state or 'waiting'} (waiting={waiting_n})",
                    max_chars=240,
                )
                incident_key = f"dag:{run_id}"
                started_ts = parse_strict_iso_timestamp(run.get("started"))
                updated_ts = parse_strict_iso_timestamp(run.get("updated"))
                cards.append(
                    InitiativeCard(
                        id=scoped_card_id(
                            profile=profile,
                            connection_epoch=connection_epoch,
                            canonical_lineage=canonical_lineage,
                            source="plugin_dag",
                            incident_key=incident_key,
                        ),
                        incident_key=incident_key,
                        source="plugin_dag",
                        place="signals",
                        urgency=int(UrgencyTier.FAILURE_OR_WATCH if is_failed else UrgencyTier.WAITING_OR_REVIEW),
                        title=title,
                        summary=summary,
                        attribution=f"plugin.omh.dag_state/{profile}/{run_id}",
                        profile=profile,
                        connection_epoch=connection_epoch,
                        canonical_lineage=canonical_lineage,
                        structured_diagnosis=True,
                        first_seen_at=started_ts or updated_ts,
                        last_seen_at=updated_ts or started_ts,
                        session_id=sanitize_inline(run.get("session") or run.get("session_id"), max_chars=160),
                    )
                )

    board = signals.plugin_work_board
    if isinstance(board, Mapping):
        items = board.get("kanban_tasks")
        if isinstance(items, Sequence) and not isinstance(items, (str, bytes)):
            board_cards = 0
            for item in reversed(items):  # the plugin lists oldest first
                if board_cards >= _MAX_PLUGIN_CARDS:
                    break
                if not isinstance(item, Mapping):
                    continue
                item_id = sanitize_inline(item.get("id") or item.get("task_id"), max_chars=120)
                state = sanitize_inline(item.get("state") or item.get("status"), max_chars=40).lower()
                if not item_id or state not in _WAITING_STATES:
                    continue
                board_cards += 1
                title = sanitize_inline(item.get("title") or f"Task {item_id} ({state})", max_chars=180)
                worker = sanitize_inline(item.get("worker"), max_chars=80)
                default_summary = (
                    f"Work item {state} (worker={worker})"
                    if worker
                    else f"Work item {state}"
                )
                summary = sanitize_inline(item.get("summary") or default_summary, max_chars=240)
                incident_key = f"board:{item_id}"
                updated_ts = parse_strict_iso_timestamp(item.get("updated_at"))
                cards.append(
                    InitiativeCard(
                        id=scoped_card_id(
                            profile=profile,
                            connection_epoch=connection_epoch,
                            canonical_lineage=canonical_lineage,
                            source="plugin_work_board",
                            incident_key=incident_key,
                        ),
                        incident_key=incident_key,
                        source="plugin_work_board",
                        place="signals",
                        urgency=int(UrgencyTier.WAITING_OR_REVIEW),
                        title=title,
                        summary=summary,
                        attribution=f"plugin.omh.work_board/{profile}/{item_id}",
                        profile=profile,
                        connection_epoch=connection_epoch,
                        canonical_lineage=canonical_lineage,
                        structured_diagnosis=True,
                        first_seen_at=updated_ts,
                        last_seen_at=updated_ts,
                    )
                )
    return cards


def project_initiatives(
    signals: SignalsProjection | None = None,
    *,
    previous: Sequence[InitiativeCard] = (),
    recoveries: Sequence[RecoverySignal] = (),
    unstructured_reports: Sequence[UnstructuredReport] = (),
    dismissed: Mapping[str, float] | None = None,
    muted_keys: AbstractSet[str] = frozenset(),
    profile: str = "default",
    connection_epoch: str = "",
    canonical_lineage: str = "",
    now: float | None = None,
) -> tuple[InitiativeCard, ...]:
    """Deterministically project signals + previous state into deduplicated, replay-safe initiative cards."""
    by_id: dict[str, InitiativeCard] = {card.id: card for card in previous}

    emitted: set[str] = set()

    def upsert(incoming: InitiativeCard) -> None:
        emitted.add(incoming.id)
        existing = by_id.get(incoming.id)
        if existing is None:
            by_id[incoming.id] = incoming
        else:
            by_id[incoming.id] = _merge_in_place(existing, incoming)

    if signals is not None:
        names = cron_job_names(signals)
        # 1. Watch alerts (`needs_action`) -> UrgencyTier.FAILURE_OR_WATCH
        for watch in signals.watches:
            if watch.health != "needs_action":
                continue
            w_profile = watch.profile or profile
            incident_key = f"watch:{watch.job_id}"
            upsert(
                InitiativeCard(
                    id=scoped_card_id(
                        profile=w_profile,
                        connection_epoch=connection_epoch,
                        canonical_lineage=canonical_lineage,
                        source="watch",
                        incident_key=incident_key,
                    ),
                    incident_key=incident_key,
                    source="watch",
                    place="signals",
                    urgency=int(UrgencyTier.FAILURE_OR_WATCH),
                    title=f"Watch needs action: {watch.job_name}",
                    summary=watch.summary,
                    attribution=f"watch/{w_profile}/{watch.job_id}",
                    profile=w_profile,
                    connection_epoch=connection_epoch,
                    canonical_lineage=canonical_lineage,
                    structured_diagnosis=True,
                    first_seen_at=watch.last_run_at,
                    last_seen_at=watch.last_run_at,
                    job_id=watch.job_id,
                )
            )

        # 2. Durable cron incidents (open = detected/alerted; resolved/closed marks prior card resolved)
        for inc in signals.incidents:
            i_profile = inc.profile or profile
            incident_key = f"incident:{inc.job_id}:{inc.error_sig}"
            cid = scoped_card_id(
                profile=i_profile,
                connection_epoch=connection_epoch,
                canonical_lineage=canonical_lineage,
                source="cron_incident",
                incident_key=incident_key,
            )
            if inc.state in ("resolved", "closed"):
                if cid in by_id:
                    emitted.add(cid)
                    by_id[cid] = replace(by_id[cid], status="resolved")
                continue
            upsert(
                InitiativeCard(
                    id=cid,
                    incident_key=incident_key,
                    source="cron_incident",
                    place="signals",
                    urgency=int(UrgencyTier.FAILURE_OR_WATCH),
                    title=cron_title(names, inc.profile, inc.job_id, inc.last_seen_at or inc.first_seen_at, inc.error),
                    summary=inc.error or f"Incident {inc.state} for {inc.job_id}",
                    attribution=f"cron_incidents/{i_profile}/{inc.job_id}/{inc.id}",
                    profile=i_profile,
                    connection_epoch=connection_epoch,
                    canonical_lineage=canonical_lineage,
                    commit_sha=inc.commit_sha,
                    structured_diagnosis=True,
                    first_seen_at=inc.first_seen_at,
                    last_seen_at=inc.last_seen_at or inc.first_seen_at,
                    job_id=inc.job_id,
                )
            )

        # 3. Distinct cron executions (NEVER collapse distinct execution_ids by error/body hash!)
        for exe in signals.executions:
            failed = (
                exe.status in _FAILURE_EXECUTION_STATUSES
                or exe.delivery_outcome.strip().lower() in _FAILED_DELIVERY_OUTCOMES
            )
            if not failed:
                continue
            e_profile = exe.profile or profile
            incident_key = f"exec:{exe.job_id}:{exe.execution_id}"
            seen_ts = exe.ended_at or exe.started_at
            summary = exe.error or f"Execution {exe.execution_id} status={exe.status}"
            upsert(
                InitiativeCard(
                    id=scoped_card_id(
                        profile=e_profile,
                        connection_epoch=connection_epoch,
                        canonical_lineage=canonical_lineage,
                        source="cron_execution",
                        incident_key=incident_key,
                    ),
                    incident_key=incident_key,
                    source="cron_execution",
                    place="signals",
                    urgency=int(UrgencyTier.FAILURE_OR_WATCH),
                    title=cron_title(names, exe.profile, exe.job_id, seen_ts, exe.error),
                    summary=summary,
                    attribution=f"cron_executions/{e_profile}/{exe.job_id}/{exe.execution_id}",
                    profile=e_profile,
                    connection_epoch=connection_epoch,
                    canonical_lineage=canonical_lineage,
                    execution_ids=(exe.execution_id,),
                    commit_sha=exe.commit_sha,
                    structured_diagnosis=bool(exe.status in _FAILURE_EXECUTION_STATUSES),
                    first_seen_at=exe.started_at or seen_ts,
                    last_seen_at=seen_ts,
                    job_id=exe.job_id,
                )
            )

        # A later clean run of the same job closes a failed-run card (same SHA rules as any recovery).
        for exe in signals.executions:
            clean = exe.status == "completed" and exe.delivery_outcome.strip().lower() not in _FAILED_DELIVERY_OUTCOMES
            if not clean or exe.ended_at is None:
                continue
            recovery = RecoverySignal(
                source="cron_execution",
                job_id=exe.job_id,
                commit_sha=exe.commit_sha,
                recovered_at=exe.ended_at,
                profile=exe.profile or profile,
                connection_epoch=connection_epoch,
                canonical_lineage=canonical_lineage,
            )
            for cid, card in list(by_id.items()):
                if card.source == "cron_execution" and _recovery_resolves_card(card, recovery):
                    by_id[cid] = replace(card, status="resolved")

        # 4. Pending consent-first cron suggestions (cap 5) -> UrgencyTier.WAITING_OR_REVIEW
        pending = [sug for sug in signals.suggestions if sug.status == "pending"]
        for sug in pending[:MAX_PENDING_SUGGESTIONS]:
            s_profile = sug.profile or profile
            incident_key = f"suggestion:{sug.dedup_key}"
            upsert(
                InitiativeCard(
                    id=scoped_card_id(
                        profile=s_profile,
                        connection_epoch=connection_epoch,
                        canonical_lineage=canonical_lineage,
                        source="suggestion",
                        incident_key=incident_key,
                    ),
                    incident_key=incident_key,
                    source="suggestion",
                    place="signals",
                    urgency=int(UrgencyTier.WAITING_OR_REVIEW),
                    title=f"Pending suggestion: {sug.title}",
                    summary=sug.description or sug.title,
                    attribution=f"cron_suggestions/{s_profile}/{sug.source}/{sug.id}",
                    profile=s_profile,
                    connection_epoch=connection_epoch,
                    canonical_lineage=canonical_lineage,
                    structured_diagnosis=True,
                    first_seen_at=sug.created_at,
                    last_seen_at=sug.created_at,
                )
            )

        # 5. Optional plugin.omh.* waiting/review signals
        for plugin_card in _extract_plugin_waiting_cards(
            signals,
            profile=profile,
            connection_epoch=connection_epoch,
            canonical_lineage=canonical_lineage,
        ):
            upsert(plugin_card)

        # 6. Optional Conduit inbox signals
        for ev in signals.conduit_events:
            incident_key = f"conduit:{ev.id}"
            title = ev.title or f"Conduit {ev.kind or 'event'}"
            upsert(
                InitiativeCard(
                    id=scoped_card_id(
                        profile=profile,
                        connection_epoch=connection_epoch,
                        canonical_lineage=canonical_lineage,
                        source="conduit_inbox",
                        incident_key=incident_key,
                    ),
                    incident_key=incident_key,
                    source="conduit_inbox",
                    place="signals",
                    urgency=int(UrgencyTier.NONE),
                    title=title,
                    summary=ev.text or title,
                    attribution=f"conduit_inbox/{profile}/{ev.device}/{ev.source or ev.kind}",
                    profile=profile,
                    connection_epoch=connection_epoch,
                    canonical_lineage=canonical_lineage,
                    structured_diagnosis=False,
                    first_seen_at=ev.at_utc,
                    last_seen_at=ev.at_utc,
                )
            )

    # A card its source no longer reports is gone, but only when that source was actually read.
    if signals is not None:
        read_ok = {state.source for state in signals.source_states if state.status == "ok"}
        read_scope = (signals.profile or profile, connection_epoch, canonical_lineage)
        for cid, card in list(by_id.items()):
            if (card.profile, card.connection_epoch, card.canonical_lineage) != read_scope:
                continue
            if cid not in emitted and card.status != "resolved" and _SOURCE_STATE_NAMES.get(card.source) in read_ok:
                del by_id[cid]

    # 7. Unstructured reports: strictly attributed raw summaries, NEVER fabricated diagnosis or guessed SHA.
    for report in unstructured_reports:
        r_profile = report.profile or profile
        r_source = sanitize_inline(report.source or "unstructured_report", max_chars=80) or "unstructured_report"
        exec_id = sanitize_inline(report.execution_id, max_chars=160)
        rep_id = sanitize_inline(report.report_id, max_chars=160)
        if not rep_id and not exec_id:
            continue
        incident_key = f"report:{exec_id or rep_id}"
        raw_summary, _ = sanitize_inert_text(report.raw_text, max_chars=MAX_TEXT, max_lines=MAX_LINES)
        attr = f"{r_source}/{r_profile}/{exec_id or rep_id}"
        upsert(
            InitiativeCard(
                id=scoped_card_id(
                    profile=r_profile,
                    connection_epoch=connection_epoch,
                    canonical_lineage=canonical_lineage,
                    source=r_source,
                    incident_key=incident_key,
                ),
                incident_key=incident_key,
                source=r_source,
                place="signals",
                urgency=int(UrgencyTier.FAILURE_OR_WATCH),
                title=f"Unstructured report ({r_source})",
                summary=raw_summary,
                attribution=attr,
                profile=r_profile,
                connection_epoch=connection_epoch,
                canonical_lineage=canonical_lineage,
                execution_ids=(exec_id,) if exec_id else (),
                commit_sha=sanitize_inline(report.commit_sha, max_chars=80),
                structured_diagnosis=False,
                first_seen_at=report.observed_at,
                last_seen_at=report.observed_at,
            )
        )

    # 8. Apply recovery signals with strict SHA and scope fencing.
    for recovery in recoveries:
        for cid, card in list(by_id.items()):
            if _recovery_resolves_card(card, recovery):
                by_id[cid] = replace(card, status="resolved")

    # 9. Apply local dismiss/mute preferences without erasing underlying identity.
    final_cards: list[InitiativeCard] = []
    now = time.time() if now is None else now
    snoozes = _active_snoozes(muted_keys, now)
    for card in by_id.values():
        hidden_until = (dismissed or {}).get(durable_card_key(card))
        is_dismissed = hidden_until is not None and (card.last_seen_at or 0.0) <= hidden_until
        snoozed_until = snoozes.get(durable_card_key(card), 0.0)
        is_dismissed = is_dismissed or bool(snoozed_until)
        is_muted = any(key in muted_keys for key in mute_keys(card))
        if card.status == "resolved":
            status: InitiativeStatus = "resolved"
        elif is_muted:
            status = "muted"
        elif is_dismissed:
            status = "dismissed"
        else:
            status = "active"
        final_cards.append(
            replace(
                card,
                status=status,
                dismissed=is_dismissed,
                muted=is_muted,
                snoozed_until=snoozed_until,
            )
        )

    final_cards.sort(key=lambda c: (c.status != "active", c.urgency, -(c.last_seen_at or 0.0), c.id))
    return tuple(final_cards)


def active_initiatives(cards: Sequence[InitiativeCard]) -> tuple[InitiativeCard, ...]:
    """Return only active (not resolved, dismissed, or muted) initiative cards."""
    return tuple(c for c in cards if c.status == "active")


def places_counts(
    *,
    inbox: InboxProjection | None = None,
    initiatives: Sequence[InitiativeCard] = (),
) -> tuple[int, int]:
    """Compute ``(unread_inbox_count, active_signals_count)`` for the quiet Chat chip."""
    unread_inbox = 0
    if inbox is not None and inbox.source_state.status == "ok":
        unread_inbox = max(0, int(inbox.unread_count))
    active_signals = sum(1 for card in initiatives if card.status == "active")
    return unread_inbox, active_signals


def rank_ctrl_s_landing(
    *,
    inbox: InboxProjection | None = None,
    initiatives: Sequence[InitiativeCard] = (),
    last_place: PlaceName | None = None,
    default_place: PlaceName = "bots",
) -> LandingDecision:
    """Compute Decision 2 Ctrl+S landing Place.

    Urgency order:
    1. Open failure incident or watch alert (``UrgencyTier.FAILURE_OR_WATCH``)
    2. Waiting or review signal (``UrgencyTier.WAITING_OR_REVIEW``)
    3. Unread Inbox run (``UrgencyTier.UNREAD_INBOX``)
    4. Last Place used, or ``default_place`` (``"bots"``) on first open.
    """
    active = sorted(
        (c for c in initiatives if c.status == "active"),
        key=lambda c: (c.urgency, -(c.last_seen_at or 0.0), c.id),
    )

    for card in active:
        if card.urgency == int(UrgencyTier.FAILURE_OR_WATCH):
            return LandingDecision(
                place="signals",
                target_id=card.id,
                urgency=int(UrgencyTier.FAILURE_OR_WATCH),
                reason="open_failure_or_watch",
            )

    for card in active:
        if card.urgency == int(UrgencyTier.WAITING_OR_REVIEW):
            return LandingDecision(
                place="signals",
                target_id=card.id,
                urgency=int(UrgencyTier.WAITING_OR_REVIEW),
                reason="waiting_or_review",
            )

    if inbox is not None and inbox.source_state.status == "ok":
        unread_items = [item for item in inbox.items if item.unread]
        # The count is authoritative: a bounded page may hold none of the unread runs.
        if unread_items or inbox.unread_count > 0:
            unread_items.sort(key=lambda item: (-item.delivered_at, item.id))
            return LandingDecision(
                place="inbox",
                target_id=unread_items[0].id if unread_items else None,
                urgency=int(UrgencyTier.UNREAD_INBOX),
                reason="unread_inbox",
            )

    if last_place in PLACES_ORDER:
        return LandingDecision(
            place=last_place,
            target_id=None,
            urgency=int(UrgencyTier.NONE),
            reason="last_place",
        )

    fallback_place: PlaceName = default_place if default_place in PLACES_ORDER else "bots"
    return LandingDecision(
        place=fallback_place,
        target_id=None,
        urgency=int(UrgencyTier.NONE),
        reason="first_open_default",
    )