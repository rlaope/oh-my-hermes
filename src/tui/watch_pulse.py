"""Off-thread cron/watch pulse reader: event-driven with a polling fallback.

Stats `<profile>/cron/{jobs.json,executions.db,executions.db-wal}` across the
root Hermes home and its profiles, calling `cron_proof_payload()` only when at
least one cron file exists and the stat fingerprint changed. Never imports
`omh.tui.bot_board` at module load and never blocks the render or input loop.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import os
from pathlib import Path
import stat
import threading
import time
from typing import Any

from ..skin_pack import TUI_PROFILE
from .style import Line, Span
from .theme import Theme

INTERVAL_SECONDS = 60.0
MAX_BACKOFF_SECONDS = 300.0
MIN_GAP_SECONDS = 2.0
# Every ledger `cron_proof_payload` reads: a delivery that turns `failed` only writes `deliveries.db`.
_CRON_FILES = ("jobs.json", "executions.db", "executions.db-wal", "deliveries.db", "deliveries.db-wal")
_DEFAULT_PROFILE = "default"
_DELETED_PROFILES = ".deleted"
_PROFILE_CAP = 64
_PROFILE_MARKERS = ("config.yaml", ".env", "SOUL.md", "profile.yaml", "auth.json", "state.db")

Fingerprint = tuple[tuple[str, str, int, int], ...]


@dataclass(frozen=True)
class WatchPulseState:
    """Latest watch alert count and the stat fingerprint it came from."""

    needs_action: int = 0
    fingerprint: Fingerprint = ()


def watch_chip(needs_action: int, theme: Theme) -> Line:
    """Alert-only info-line chip (`! N watch(es) · Ctrl+S` in `theme.warn`); empty when healthy."""
    return places_chip(theme, watches=needs_action)


def places_chip(theme: Theme, *, watches: int = 0, inbox: int = 0, signals: int = 0) -> Line:
    """One quiet Ctrl+S hint; zero or unavailable counts need no space."""
    parts = []
    if watches > 0:
        parts.append(f"! {watches} {'watch' if watches == 1 else 'watches'}")
    if signals > 0:
        parts.append(f"{signals} {'signal' if signals == 1 else 'signals'}")
    if inbox > 0:
        parts.append(f"{inbox} unread")
    if not parts:
        return ()
    return (Span(" · ".join([*parts, "Ctrl+S"]), theme.warn if watches > 0 else theme.muted),)


def watch_pulse_home(environ: Mapping[str, str]) -> Path | None:
    """Resolve the bots' Hermes home for watch polling without importing `bot_board`."""
    explicit = environ.get("OMH_TUI_BOTS_HOME") or environ.get("HERMES_HOME")
    if explicit:
        return Path(explicit).expanduser()
    home = environ.get("HOME")
    if home:
        return Path(home) / ".hermes"
    return None


def _board_homes(hermes_home: Path) -> list[tuple[str, Path]]:
    root = hermes_home.parent.parent if hermes_home.parent.name == "profiles" else hermes_home
    homes: list[tuple[str, Path]] = [(_DEFAULT_PROFILE, root)]
    profiles_dir = root / "profiles"
    try:
        if profiles_dir.is_symlink():
            entries = []
        else:
            entries = sorted(profiles_dir.iterdir())
    except OSError:
        entries = []
    for entry in entries:
        if len(homes) > _PROFILE_CAP:
            break
        try:
            if entry.is_symlink():
                continue
            if entry.name.startswith(".") or entry.name == TUI_PROFILE or not entry.is_dir():
                continue
            if (entry.parent / _DELETED_PROFILES / entry.name).exists():
                continue
            if not any((entry / marker).is_file() for marker in _PROFILE_MARKERS):
                continue
        except OSError:
            continue
        homes.append((entry.name, entry))
    return homes


def _safe_lstat(path: Path) -> os.stat_result | None:
    try:
        st = path.lstat()
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode):
        return None
    return st


def watch_fingerprint(hermes_home: Path) -> Fingerprint:
    """Stat fingerprint of `<profile>/cron/{jobs.json,executions.db,executions.db-wal}` and monitor outputs."""
    entries: list[tuple[str, str, int, int]] = []
    for name, home in _board_homes(hermes_home):
        if _safe_lstat(home) is None:
            continue
        cron_dir = home / "cron"
        cron_st = _safe_lstat(cron_dir)
        if cron_st is None or not stat.S_ISDIR(cron_st.st_mode):
            continue
        for filename in _CRON_FILES:
            st = _safe_lstat(cron_dir / filename)
            if st is None or not stat.S_ISREG(st.st_mode):
                continue
            entries.append((name, filename, st.st_mtime_ns, st.st_size))
        output_dir = cron_dir / "output"
        out_st = _safe_lstat(output_dir)
        if out_st is not None and stat.S_ISDIR(out_st.st_mode):
            entries.append((name, "output", out_st.st_mtime_ns, out_st.st_size))
            try:
                job_dirs = sorted(output_dir.iterdir())
            except OSError:
                job_dirs = []
            for job_dir in job_dirs[:128]:
                jd_st = _safe_lstat(job_dir)
                if jd_st is None or not stat.S_ISDIR(jd_st.st_mode):
                    continue
                mon_st = _safe_lstat(job_dir / "monitor_last_output.txt")
                if mon_st is not None and stat.S_ISREG(mon_st.st_mode):
                    entries.append((name, f"output/{job_dir.name}", mon_st.st_mtime_ns, mon_st.st_size))
    return tuple(entries)


def read_watch_pulse(
    hermes_home: Path,
    *,
    previous: WatchPulseState | None = None,
    payload_reader: Callable[[Path], Mapping[str, Any]] | None = None,
) -> WatchPulseState:
    """Read `needs_action` count when cron files exist and their stat fingerprint changed."""
    fp = watch_fingerprint(hermes_home)
    if not fp:
        return WatchPulseState(needs_action=0, fingerprint=())
    if previous is not None and fp == previous.fingerprint:
        return previous
    if payload_reader is None:
        from ..maintenance.cron_proof import cron_proof_payload

        payload = cron_proof_payload(hermes_home)
    else:
        payload = payload_reader(hermes_home)
    from ..maintenance.watch_view import build_watches_view

    view = build_watches_view(payload)
    needs_action = int(view.get("counts", {}).get("needs_action", 0))
    return WatchPulseState(needs_action=needs_action, fingerprint=fp)


class WatchPulsePoller:
    """Off-thread poller for `WatchPulseState`: immediate initial read, 60s cadence, backoff when unchanged."""

    def __init__(
        self,
        hermes_home: Path | None,
        *,
        read: Callable[[Path, WatchPulseState | None], WatchPulseState] | None = None,
        interval: float = INTERVAL_SECONDS,
        max_backoff: float = MAX_BACKOFF_SECONDS,
        min_gap: float = MIN_GAP_SECONDS,
    ) -> None:
        self.hermes_home = hermes_home
        self.state = WatchPulseState()
        self._read = read or (lambda home, prev: read_watch_pulse(home, previous=prev))
        self._interval = interval
        self._max_backoff = max_backoff
        self._min_gap = min_gap
        self._lock = threading.Lock()
        self._changed = False
        self._polling = True
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None
        self.on_change: Callable[[], None] | None = None

    def start(self, wake: Callable[[], None] | None = None) -> None:
        """Start the polling thread; `wake` is called on that thread when `needs_action` changes."""
        self.on_change = wake
        if self.hermes_home is None or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="omh-watch-pulse", daemon=True)
        self._thread.start()

    def set_polling(self, enabled: bool) -> None:
        """Switch the existing worker between periodic fallback and event-only reads."""
        with self._lock:
            if self._polling == enabled:
                return
            self._polling = enabled
            self._wake.set()

    def refresh(self) -> None:
        """Ask the worker to re-stat soon (throttled by `min_gap`)."""
        self._wake.set()

    def take(self) -> bool:
        """Return whether `needs_action` changed since the last `take()`."""
        with self._lock:
            changed, self._changed = self._changed, False
            return changed

    def stop(self, timeout: float = 1.0) -> None:
        """Signal the polling thread to stop and wait up to `timeout` seconds."""
        self._stopping.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self) -> None:
        assert self.hermes_home is not None
        backoff = self._interval
        while not self._stopping.is_set():
            self._wake.clear()
            read_at = time.monotonic()
            with self._lock:
                prev = self.state
            try:
                nxt = self._read(self.hermes_home, prev)
            except (OSError, ValueError, RuntimeError):
                nxt = prev
            if nxt != prev and not self._stopping.is_set():
                alert_changed = nxt.needs_action != prev.needs_action
                with self._lock:
                    self.state = nxt
                    if alert_changed:
                        self._changed = True
                backoff = self._interval
                if alert_changed and self.on_change is not None:
                    self.on_change()
            else:
                backoff = min(backoff * 2.0, self._max_backoff)
            with self._lock:
                interval = backoff if self._polling else None
            if self._wake.wait(interval):
                backoff = self._interval
            self._stopping.wait(max(self._min_gap - (time.monotonic() - read_at), 0.0))
