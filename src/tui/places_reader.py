"""Event-driven, off-render-thread ``PlacesReader`` with strict identity/generation fencing.

Guarantees:
- Max 1 in-flight fetch per Place view; concurrent invalidations coalesce into at most one follow-up fetch.
- Every local SQLite and file-content read runs off the UI thread (scope ``stat`` calls run on the
  caller); zero polling loops.
- ``on_snapshot`` may run on a worker thread. A UI caller passes ``call_soon`` (run this on the UI
  thread) so a queued follow-up never sends its RPC from a worker.
- Every RPC and worker callback is fenced by ``(profile, principal, connection_epoch, generation)``;
  late or closed-view callbacks are silently discarded.
- ``stop()`` / ``close()`` halts future reads immediately without blocking the UI thread; zero
  background reads happen while closed.
- Explicit separation of ``ok``, ``no_change``, ``hold``, ``source_unavailable``, and ``absent``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
import threading
import time
from typing import Any, Literal

from .places_initiatives import (
    PREFERENCES_DIR_NAME,
    InitiativeCard,
    InitiativePreferenceStore,
    LandingDecision,
    durable_card_key,
    mute_rule_key,
    preferences_path,
    project_initiatives,
    rank_ctrl_s_landing,
)
from .places_store import (
    DB_BUSY_TIMEOUT_SECONDS,
    DEFAULT_INBOX_LIMIT,
    ArtifactsProjection,
    InboxProjection,
    InspectionVerdict,
    PlaceName,
    SignalsProjection,
    SourceState,
    SourceStatus,
    inspect_canonical_scope,
    parse_inbox_rpc_result,
    read_artifacts_local,
    read_inbox_sqlite,
    read_signals_local,
    sanitize_inline,
)

PlacesRpcRequester = Callable[
    [str, dict[str, Any], Callable[[dict[str, Any]], None], Callable[[str], None]],
    int | None,
]

_EVENT_TO_VIEWS: Mapping[str, tuple[PlaceName, ...]] = {
    "cron.changed": ("signals", "inbox"),
    "sessions.changed": ("inbox", "artifacts"),
    "bot_relay.outbox.pending": ("signals",),
    "plugin.card": ("signals", "artifacts"),
    "plugin.omh.dag.changed": ("signals",),
    "plugin.omh.kanban.changed": ("signals", "artifacts", "board"),
}

_FALLBACK_REASONS = frozenset({
    "source_unavailable",
    "method_not_found",
    "param_rejected",
    "request_timeout",
    "request_failed",
    "-32601",
    "4000",
})


@dataclass(frozen=True)
class ReaderFence:
    profile: str
    principal: str
    connection_epoch: str
    generation: int
    view: PlaceName


@dataclass(frozen=True)
class PlacesSnapshot:
    view: PlaceName
    fence: ReaderFence
    inspection: InspectionVerdict
    status: SourceStatus
    banner: str = ""
    inbox: InboxProjection | None = None
    signals: SignalsProjection | None = None
    initiatives: tuple[InitiativeCard, ...] = ()
    artifacts: ArtifactsProjection | None = None
    source_states: tuple[SourceState, ...] = ()
    fetched_at: float = 0.0


def is_rpc_fallback_error(reason: str) -> bool:
    """Return True when an optional RPC refusal warrants read-only local fallback.

    ``permission_denied`` is not a fallback reason: an authorization refusal is shown,
    never bypassed by reading the database directly.
    """
    return str(reason or "").strip().lower() in _FALLBACK_REASONS


def _overall_status(
    states: tuple[SourceState, ...],
    *,
    label: str,
    core: tuple[str, ...] = (),
    optional: tuple[str, ...] = (),
) -> tuple[SourceStatus, str]:
    """``source_unavailable`` when every source that exists failed: a locked store never reads as empty."""
    optional_set = set(optional)
    non_optional = [s for s in states if s.source not in optional_set]
    judged = [s for s in non_optional if not core or s.source in core]
    present = [s for s in judged if s.status != "absent"] or [
        s for s in non_optional if s.status != "absent"
    ]
    optional_ok = [s for s in states if s.source in optional_set and s.status == "ok"]
    failed = ", ".join(
        s.source
        for s in non_optional
        if s.status == "source_unavailable" or (s.status == "ok" and s.reason)
    )
    if not present:
        return ("ok", "") if optional_ok else ("absent", "")
    if all(s.status == "source_unavailable" for s in present):
        return "source_unavailable", f"{label} unavailable: {failed}"
    return "ok", f"Partial {label.lower()} sources unavailable: {failed}" if failed else ""


class PlacesReader:
    """Bounded, fenced, event-driven projection reader for the Places Hub."""

    def __init__(
        self,
        *,
        home: Path | None,
        profile: str = "default",
        principal: str = "",
        connection_epoch: str = "",
        session_id: str = "",
        rpc_request: PlacesRpcRequester | None = None,
        preferences: InitiativePreferenceStore | None = None,
        preferences_path: Path | None = None,
        on_snapshot: Callable[[PlacesSnapshot], None] | None = None,
        expected_inode: tuple[int, int] | None = None,
        profile_subdir: bool = False,
        db_timeout: float = DB_BUSY_TIMEOUT_SECONDS,
        inbox_limit: int = DEFAULT_INBOX_LIMIT,
        call_soon: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._home = home
        self._profile = profile
        self._principal = principal
        self._connection_epoch = connection_epoch
        self._expected_epoch = connection_epoch
        self._session_id = session_id
        self._rpc_request = rpc_request
        self._preferences = preferences if preferences is not None else InitiativePreferenceStore()
        self._preferences_path = preferences_path
        self._preferences_loaded = preferences_path is None
        self._on_snapshot = on_snapshot
        self._expected_inode = expected_inode
        self._profile_subdir = profile_subdir
        self._db_timeout = db_timeout
        self._inbox_limit = inbox_limit

        self._closed = True
        self._active_view: PlaceName | None = None
        self._generation = 0
        self._in_flight: dict[PlaceName, int] = {}
        self._pending_refresh: set[PlaceName] = set()
        self._latest: dict[PlaceName, PlacesSnapshot] = {}
        self._last_digest: dict[PlaceName, Any] = {}
        self._last_initiatives: tuple[InitiativeCard, ...] = ()
        self._hold_reason: str = ""
        self._threads: set[threading.Thread] = set()
        self._call_soon = call_soon
        self._local_signals: tuple[ReaderFence, InspectionVerdict, SignalsProjection] | None = None
        self._plugin: dict[str, tuple[Mapping[str, Any] | None, SourceState]] = {}
        self._plugin_in_flight: dict[str, int] = {}
        self._plugin_again: set[str] = set()

    @property
    def preferences(self) -> InitiativePreferenceStore:
        with self._lock:
            return self._preferences

    @property
    def preferences_path(self) -> Path | None:
        with self._lock:
            return self._preferences_path

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    @property
    def active_view(self) -> PlaceName | None:
        with self._lock:
            return None if self._closed else self._active_view

    def current_fence(self) -> ReaderFence | None:
        with self._lock:
            if self._closed or self._active_view is None:
                return None
            return ReaderFence(
                profile=self._profile,
                principal=self._principal,
                connection_epoch=self._connection_epoch,
                generation=self._generation,
                view=self._active_view,
            )

    def is_in_flight(self, view: PlaceName) -> bool:
        with self._lock:
            return view in self._in_flight

    def set_hold(self, reason: str) -> PlacesSnapshot | None:
        """Mark the active view explicitly held (e.g. quiet hours / policy hold), distinct from no_change/unavailable."""
        clean_reason = reason.strip()
        callback: Callable[[PlacesSnapshot], None] | None = None
        snapshot: PlacesSnapshot | None = None
        with self._lock:
            self._hold_reason = clean_reason
            if self._closed or self._active_view is None:
                return None
            view = self._active_view
            fence = ReaderFence(
                profile=self._profile,
                principal=self._principal,
                connection_epoch=self._connection_epoch,
                generation=self._generation,
                view=view,
            )
            prior = self._latest.get(view)
            if prior is not None and prior.status == "source_unavailable":
                return prior  # a hold never hides a failed source
            inspection = (
                prior.inspection
                if prior is not None
                else inspect_canonical_scope(
                    self._home,
                    profile=self._profile,
                    principal=self._principal,
                    connection_epoch=self._connection_epoch,
                    expected_epoch=self._expected_epoch,
                    expected_inode=self._expected_inode,
                    profile_subdir=self._profile_subdir,
                )
            )
            if clean_reason:
                snapshot = PlacesSnapshot(
                    view=view,
                    fence=fence,
                    inspection=inspection,
                    status="hold",
                    banner=clean_reason,
                    inbox=prior.inbox if prior else None,
                    signals=prior.signals if prior else None,
                    initiatives=prior.initiatives if prior else (),
                    artifacts=prior.artifacts if prior else None,
                    source_states=prior.source_states if prior else (),
                    fetched_at=time.time(),
                )
                self._last_digest.pop(view, None)
                self._latest[view] = snapshot
                callback = self._on_snapshot
        if snapshot is not None and callback is not None:
            callback(snapshot)
        return snapshot

    def clear_hold(self) -> None:
        with self._lock:
            self._hold_reason = ""
            self._last_digest.clear()

    def open(self, view: PlaceName) -> ReaderFence:
        """Open (or switch to) ``view``, bump generation, and trigger one bounded read."""
        with self._lock:
            previous_view = self._active_view
            self._closed = False
            self._active_view = view
            self._generation += 1
            if previous_view is not None and previous_view != view:
                self._in_flight = {k: v for k, v in self._in_flight.items() if k == view}
                self._pending_refresh.intersection_update({view})
                if previous_view == "signals":
                    self._local_signals = None
                    self._plugin.clear()
            self._pending_refresh.discard(view)
            fence = ReaderFence(
                profile=self._profile,
                principal=self._principal,
                connection_epoch=self._connection_epoch,
                generation=self._generation,
                view=view,
            )
            already_running = view in self._in_flight
            if already_running:
                self._pending_refresh.add(view)
            else:
                self._in_flight[view] = fence.generation
        if not already_running:
            self._dispatch_fetch(fence)
        return fence

    def set_scope(
        self,
        *,
        profile: str | None = None,
        principal: str | None = None,
        connection_epoch: str | None = None,
        expected_epoch: str | None = None,
        session_id: str | None = None,
        home: Path | None = None,
        expected_inode: tuple[int, int] | None = None,
    ) -> int:
        """Update identity/epoch scope and immediately invalidate all prior in-flight callbacks."""
        with self._lock:
            profile_changed = profile is not None and profile != self._profile
            moved = home is not None or profile_changed
            if moved:
                self._expected_inode = None
            if profile is not None:
                self._profile = profile
            if profile_changed and self._preferences_path is not None and self._preferences_path.parent.name == PREFERENCES_DIR_NAME:
                self._preferences_path = preferences_path(self._preferences_path.parent.parent.parent, self._profile)
                self._preferences = InitiativePreferenceStore()
                self._preferences_loaded = self._preferences_path is None
            if principal is not None:
                self._principal = principal
            if connection_epoch is not None:
                self._connection_epoch = connection_epoch
                self._expected_epoch = connection_epoch
            if expected_epoch is not None:
                self._expected_epoch = expected_epoch
            if session_id is not None:
                self._session_id = session_id
            if home is not None:
                self._home = home
            if expected_inode is not None:
                self._expected_inode = expected_inode
            self._generation += 1
            self._in_flight.clear()
            self._pending_refresh.clear()
            self._last_digest.clear()
            self._latest.clear()
            self._last_initiatives = ()
            self._local_signals = None
            self._plugin.clear()
            return self._generation

    def refresh(self, view: PlaceName | None = None) -> bool:
        """Trigger one bounded fetch for ``view`` (default active view). Enforces max 1 in-flight per view."""
        with self._lock:
            if self._closed:
                return False
            target = view if view is not None else self._active_view
            if target is None:
                return False
            if target in self._in_flight:
                self._pending_refresh.add(target)
                return False
            fence = ReaderFence(
                profile=self._profile,
                principal=self._principal,
                connection_epoch=self._connection_epoch,
                generation=self._generation,
                view=target,
            )
            self._in_flight[target] = fence.generation
        self._dispatch_fetch(fence)
        return True

    def invalidate(self, event_type: str) -> bool:
        """Handle a native gateway/plugin change event for the currently open view."""
        affected = _EVENT_TO_VIEWS.get(event_type, ())
        if not affected:
            return False
        with self._lock:
            if self._closed or self._active_view not in affected:
                return False
            target = self._active_view
        return self.refresh(target)

    def stop(self) -> None:
        """Stop all future reads and discard any in-flight callbacks immediately (non-blocking)."""
        with self._lock:
            self._closed = True
            self._active_view = None
            self._generation += 1
            self._in_flight.clear()
            self._pending_refresh.clear()
            self._local_signals = None
            self._plugin.clear()

    def close(self) -> None:
        """Alias for ``stop()``."""
        self.stop()

    def take(self, view: PlaceName | None = None) -> PlacesSnapshot | None:
        """Non-blocking retrieval of the latest accepted snapshot."""
        with self._lock:
            target = view if view is not None else self._active_view
            if target is None:
                return None
            return self._latest.get(target)

    def landing_decision(self, *, last_place: PlaceName | None = None) -> LandingDecision:
        """Compute Decision 2 Ctrl+S landing from the latest cached Inbox/Signals projections."""
        with self._lock:
            inbox_snap = self._latest.get("inbox")
            signals_snap = self._latest.get("signals")
            inbox_proj = inbox_snap.inbox if inbox_snap else None
            initiatives = signals_snap.initiatives if signals_snap else self._last_initiatives
        return rank_ctrl_s_landing(inbox=inbox_proj, initiatives=initiatives, last_place=last_place)

    def wait_idle(self, timeout: float = 2.0) -> bool:
        """Wait for spawned local worker threads to finish (for tests, never call on UI render loop)."""
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            with self._lock:
                live = [t for t in self._threads if t.is_alive()]
                if not live and not self._in_flight:
                    return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            if live:
                live[0].join(timeout=min(remaining, 0.05))
            else:
                time.sleep(min(remaining, 0.01))

    def _fence_matches_locked(self, fence: ReaderFence) -> bool:
        return (
            not self._closed
            and self._profile == fence.profile
            and self._principal == fence.principal
            and self._connection_epoch == fence.connection_epoch
            and self._generation == fence.generation
        )

    def _finish_and_commit(
        self,
        fence: ReaderFence,
        snapshot: PlacesSnapshot,
        digest: Any,
    ) -> bool:
        """Commit ``snapshot`` iff ``fence`` is still live; coalesce at most one queued refresh."""
        with self._lock:
            owned = self._release_slot_locked(fence)
            committed = self._commit_locked(fence, snapshot, digest)
            follow_up = self._follow_up_locked(fence.view) if owned else None
        self._deliver(committed)
        self._start_follow_up(follow_up)
        return committed is not None

    def _release_slot_locked(self, fence: ReaderFence) -> bool:
        if self._in_flight.get(fence.view) != fence.generation:
            return False
        del self._in_flight[fence.view]
        return True

    def _commit_locked(self, fence: ReaderFence, snapshot: PlacesSnapshot, digest: Any) -> PlacesSnapshot | None:
        if not self._fence_matches_locked(fence):
            return None
        if snapshot.status == "source_unavailable":
            self._last_digest.pop(fence.view, None)
        elif self._hold_reason:
            snapshot = replace(snapshot, status="hold", banner=self._hold_reason)
        elif snapshot.status == "ok" and fence.view in self._last_digest and self._last_digest[fence.view] == digest:
            snapshot = replace(snapshot, status="no_change")
        else:
            self._last_digest[fence.view] = digest
        if fence.view == "signals" and snapshot.signals is not None:
            self._last_initiatives = snapshot.initiatives
        self._latest[fence.view] = snapshot
        return snapshot

    def _follow_up_locked(self, view: PlaceName) -> ReaderFence | None:
        """The one queued refetch, under the current scope: a superseded fetch must not strand it."""
        if self._closed or view not in self._pending_refresh or view in self._in_flight:
            return None
        self._pending_refresh.discard(view)
        fence = ReaderFence(
            profile=self._profile,
            principal=self._principal,
            connection_epoch=self._connection_epoch,
            generation=self._generation,
            view=view,
        )
        self._in_flight[view] = fence.generation
        return fence

    def _deliver(self, snapshot: PlacesSnapshot | None) -> None:
        if snapshot is not None and self._on_snapshot is not None:
            self._on_snapshot(snapshot)

    def _start_follow_up(self, fence: ReaderFence | None) -> None:
        if fence is None:
            return
        if self._call_soon is None:
            self._dispatch_fetch(fence)
        else:
            self._call_soon(lambda: self._dispatch_fetch(fence))

    def _spawn_worker(self, fence: ReaderFence, target: Callable[[], None]) -> None:
        def runner() -> None:
            finished = False
            try:
                target()
                finished = True
            finally:
                committed: PlacesSnapshot | None = None
                follow_up: ReaderFence | None = None
                with self._lock:
                    self._threads.discard(threading.current_thread())
                    if not finished:  # an unexpected error must not leave the view stuck loading
                        owned = self._release_slot_locked(fence)
                        if self._fence_matches_locked(fence):
                            verdict = InspectionVerdict(
                                outcome="UNAVAILABLE",
                                profile=fence.profile,
                                principal=fence.principal,
                                connection_epoch=fence.connection_epoch,
                                reason="worker_failed",
                            )
                            snap = PlacesSnapshot(
                                view=fence.view,
                                fence=fence,
                                inspection=verdict,
                                status="source_unavailable",
                                banner=f"{fence.view.title()} unavailable: worker failed.",
                                source_states=(
                                    SourceState(
                                        source=f"{fence.view}_worker",
                                        status="source_unavailable",
                                        reason="worker_failed",
                                    ),
                                ),
                                fetched_at=time.time(),
                            )
                            committed = self._commit_locked(fence, snap, ("worker_failed", fence.view))
                        follow_up = self._follow_up_locked(fence.view) if owned else None
                self._deliver(committed)
                self._start_follow_up(follow_up)

        thread = threading.Thread(target=runner, name="omh-places-reader", daemon=True)
        with self._lock:
            self._threads.add(thread)
        thread.start()

    def _request_plugin_signals(
        self,
        fence: ReaderFence,
        rpc_request: PlacesRpcRequester,
        session_id: str,
        only: str | None = None,
    ) -> None:
        """Ask the optional ``plugin.omh.*`` methods; the local snapshot never waits for them."""
        for source, method, params in (
            ("plugin_status", "plugin.omh.status", {"session_id": session_id}),
            ("plugin_dag", "plugin.omh.dag_state", {"session_id": session_id, "limit": 20}),
            ("plugin_work_board", "plugin.omh.work_board", {"session_id": session_id}),
        ):
            if only is not None and source != only:
                continue
            with self._lock:
                if self._plugin_in_flight.get(source) == fence.generation:
                    self._plugin_again.add(source)  # slow gateway: ask once more after it answers
                    continue
                self._plugin_in_flight[source] = fence.generation
                self._plugin_again.discard(source)

            def on_result(payload: dict[str, Any], source: str = source) -> None:
                error = sanitize_inline(payload.get("error"), max_chars=80)
                state = SourceState(source=source, status="source_unavailable" if error else "ok", reason=error)
                self._accept_plugin(fence, source, None if error else payload, state)

            def on_unavailable(reason: str, source: str = source) -> None:
                state = SourceState(source=source, status="source_unavailable", reason=sanitize_inline(reason))
                self._accept_plugin(fence, source, None, state)

            try:
                rpc_request(method, params, on_result, on_unavailable)
            except ValueError:  # the client contract refused the call before sending it
                on_unavailable("invalid_request")

    def _accept_plugin(
        self, fence: ReaderFence, source: str, payload: Mapping[str, Any] | None, state: SourceState
    ) -> None:
        with self._lock:
            if not self._fence_matches_locked(fence):
                return
            self._plugin_in_flight.pop(source, None)
            again = source in self._plugin_again
            self._plugin_again.discard(source)
            rpc_request, session_id = self._rpc_request, self._session_id
            self._plugin[source] = (payload, state)
            committed = self._commit_signals_locked()
        self._deliver(committed)
        if again and rpc_request is not None:
            self._request_plugin_signals(fence, rpc_request, session_id, only=source)

    def _ensure_preferences_loaded(self) -> None:
        """Load persisted preferences off the render thread once per store/path and merge into memory."""
        with self._lock:
            if self._preferences_loaded or self._preferences_path is None:
                return
            path = self._preferences_path
            store = self._preferences
        loaded = InitiativePreferenceStore.load(path)
        store.merge(loaded)
        with self._lock:
            if self._preferences_path == path and self._preferences is store:
                self._preferences_loaded = True

    def _start_preference_save(
        self,
        path: Path,
        store: InitiativePreferenceStore,
        *,
        on_save_error: Callable[[], None] | None = None,
    ) -> None:
        def run() -> None:
            try:
                self._ensure_preferences_loaded()
                ok = store.save(path)
                if not ok and on_save_error is not None:
                    if self._call_soon is not None:
                        self._call_soon(on_save_error)
                    else:
                        on_save_error()
            finally:
                with self._lock:
                    self._threads.discard(thread)

        thread = threading.Thread(target=run, name="omh-places-prefs-save", daemon=True)
        with self._lock:
            self._threads.add(thread)
        thread.start()

    def apply_preference(
        self,
        action: Literal["dismiss", "mute"],
        card: InitiativeCard,
        *,
        deliver: bool = True,
        on_save_error: Callable[[], None] | None = None,
    ) -> PlacesSnapshot | None:
        """Apply a confirmed local dismiss/mute, re-project Signals, and persist off the render thread."""
        key = durable_card_key(card) if action == "dismiss" else mute_rule_key(card)
        with self._lock:
            changed = self._preferences.dismiss(key) if action == "dismiss" else self._preferences.mute(key)
            if not changed:
                return None
            path = self._preferences_path
            store = self._preferences
            committed = self._commit_signals_locked()
            if committed is None and not self._closed:
                latest = self._latest.get("signals")
                if latest is not None and self._fence_matches_locked(latest.fence):
                    dismissed_ids, muted_keys = store.snapshot()
                    initiatives = project_initiatives(
                        latest.signals,
                        previous=latest.initiatives,
                        dismissed_ids=dismissed_ids,
                        muted_keys=muted_keys,
                        profile=latest.fence.profile,
                        connection_epoch=latest.fence.connection_epoch,
                        canonical_lineage=latest.fence.principal,
                    )
                    updated = replace(latest, initiatives=initiatives, fetched_at=time.time())
                    committed = self._commit_locked(
                        latest.fence,
                        updated,
                        ("signals", updated.status, initiatives, updated.source_states),
                    )
        if path is not None:
            self._start_preference_save(path, store, on_save_error=on_save_error)
        if deliver:
            self._deliver(committed)
        return committed

    def _commit_signals_locked(self) -> PlacesSnapshot | None:
        """Join the last local read with whatever the plugin has answered, and commit if still live."""
        if self._local_signals is None:
            return None
        fence, verdict, local = self._local_signals
        if not self._fence_matches_locked(fence):
            return None
        answered = sorted(self._plugin.items())
        payloads = {source: entry[0] for source, entry in answered}
        signals = replace(
            local,
            plugin_status=payloads.get("plugin_status"),
            plugin_dag_state=payloads.get("plugin_dag"),
            plugin_work_board=payloads.get("plugin_work_board"),
            source_states=(*local.source_states, *(entry[1] for _, entry in answered)),
        )
        dismissed_ids, muted_keys = self._preferences.snapshot()
        initiatives = project_initiatives(
            signals,
            previous=self._last_initiatives,
            dismissed_ids=dismissed_ids,
            muted_keys=muted_keys,
            profile=fence.profile,
            connection_epoch=fence.connection_epoch,
            canonical_lineage=fence.principal,
        )
        status, banner = _overall_status(
            signals.source_states,
            label="Signals",
            core=("watches", "cron_incidents", "cron_executions", "cron_suggestions"),
            optional=("plugin_status", "plugin_dag", "plugin_work_board"),
        )
        # Cards kept from a plugin method that stopped answering are stale, and say so.
        stale = sorted(
            {card.source for card in initiatives if card.status == "active"}
            & {source for source, (_, state) in answered if state.status == "source_unavailable"}
        )
        if stale:
            if status == "absent":
                status = "source_unavailable"
            banner = f"{banner} Last read cards kept; unavailable: {', '.join(stale)}".strip()
        snapshot = PlacesSnapshot(
            view="signals",
            fence=fence,
            inspection=verdict,
            status=status,
            banner=banner,
            signals=signals,
            initiatives=initiatives,
            source_states=signals.source_states,
            fetched_at=time.time(),
        )
        return self._commit_locked(fence, snapshot, ("signals", status, initiatives, signals.source_states))

    def _dispatch_fetch(self, fence: ReaderFence) -> None:
        with self._lock:
            live = self._fence_matches_locked(fence)
            follow_up = None
            if not live and self._release_slot_locked(fence):
                follow_up = self._follow_up_locked(fence.view)
            home = self._home
            expected_epoch = self._expected_epoch
            expected_inode = self._expected_inode
            profile_subdir = self._profile_subdir
            rpc_request = self._rpc_request
            inbox_limit = self._inbox_limit
            session_id = self._session_id
        if not live:  # queued before the view was left or the scope moved: read nothing
            self._start_follow_up(follow_up)
            return

        verdict = inspect_canonical_scope(
            home,
            profile=fence.profile,
            principal=fence.principal,
            connection_epoch=fence.connection_epoch,
            expected_epoch=expected_epoch,
            expected_inode=expected_inode,
            profile_subdir=profile_subdir,
        )
        if not verdict.ok:
            status: SourceStatus = "absent" if verdict.outcome == "ABSENT" else "source_unavailable"
            snap = PlacesSnapshot(
                view=fence.view,
                fence=fence,
                inspection=verdict,
                status=status,
                banner=f"Canonical scope {verdict.outcome}: {verdict.reason or 'unavailable'}",
                source_states=(SourceState(source="canonical_scope", status=status, reason=verdict.reason),),
                fetched_at=time.time(),
            )
            self._finish_and_commit(fence, snap, (verdict.outcome, verdict.reason))
            return

        assert verdict.resolved_root is not None
        root = verdict.resolved_root

        if fence.view == "inbox" and rpc_request is not None:
            self._fetch_inbox_rpc_first(fence, verdict, root, rpc_request, inbox_limit)
            return

        if fence.view == "signals" and rpc_request is not None and session_id:
            self._request_plugin_signals(fence, rpc_request, session_id)
        self._spawn_worker(fence, lambda: self._run_local_worker(fence, verdict, root))

    def _fetch_inbox_rpc_first(
        self,
        fence: ReaderFence,
        verdict: InspectionVerdict,
        root: Path,
        rpc_request: PlacesRpcRequester,
        inbox_limit: int,
    ) -> None:
        params: dict[str, Any] = {"limit": inbox_limit}
        if fence.profile and fence.profile != "default":
            params["profile"] = fence.profile

        def on_result(payload: dict[str, Any]) -> None:
            proj = parse_inbox_rpc_result(payload, profile=fence.profile, limit=inbox_limit)
            status = proj.source_state.status
            banner = "" if status == "ok" else f"Inbox unavailable: {proj.source_state.reason}"
            snap = PlacesSnapshot(
                view="inbox",
                fence=fence,
                inspection=verdict,
                status=status,
                banner=banner,
                inbox=proj,
                source_states=(proj.source_state,),
                fetched_at=time.time(),
            )
            self._finish_and_commit(fence, snap, ("inbox_rpc", proj.items, proj.unread_count))

        def on_unavailable(reason: str) -> None:
            with self._lock:
                live = self._fence_matches_locked(fence)
                follow_up = None
                if not live and self._release_slot_locked(fence):
                    follow_up = self._follow_up_locked(fence.view)
            if not live:
                self._start_follow_up(follow_up)
                return
            if is_rpc_fallback_error(reason):
                self._spawn_worker(fence, lambda: self._run_inbox_sqlite_fallback(fence, verdict, root, reason))
                return
            state = SourceState(source="inbox_rpc", status="source_unavailable", reason=reason)
            proj = InboxProjection(items=(), unread_count=0, source_state=state, profile=fence.profile)
            snap = PlacesSnapshot(
                view="inbox",
                fence=fence,
                inspection=verdict,
                status="source_unavailable",
                banner=f"Inbox unavailable: {reason}",
                inbox=proj,
                source_states=(state,),
                fetched_at=time.time(),
            )
            self._finish_and_commit(fence, snap, ("inbox_refused", reason))

        try:
            rpc_request("inbox.list", params, on_result, on_unavailable)
        except ValueError:  # the client contract refused the call before sending it
            on_unavailable("invalid_request")

    def _run_inbox_sqlite_fallback(
        self,
        fence: ReaderFence,
        verdict: InspectionVerdict,
        root: Path,
        rpc_reason: str,
    ) -> None:
        proj = read_inbox_sqlite(
            root,
            profile=fence.profile,
            limit=self._inbox_limit,
            timeout=self._db_timeout,
        )
        st = proj.source_state.status
        if st == "source_unavailable":
            banner = (
                f"Inbox unavailable ({rpc_reason}; local state.db {proj.source_state.reason or 'unreadable'})."
            )
        elif st == "absent":
            banner = "Read-only local fallback: no local state.db found."
        else:
            banner = proj.source_state.read_only_notice
        snap = PlacesSnapshot(
            view="inbox",
            fence=fence,
            inspection=verdict,
            status=st,
            banner=banner,
            inbox=proj,
            source_states=(proj.source_state,),
            fetched_at=time.time(),
        )
        self._finish_and_commit(fence, snap, ("inbox_sqlite", st, proj.items, proj.unread_count))

    def _run_local_worker(
        self,
        fence: ReaderFence,
        verdict: InspectionVerdict,
        root: Path,
    ) -> None:
        if fence.view == "inbox":
            self._run_inbox_sqlite_fallback(fence, verdict, root, "standalone_stdio")
            return

        if fence.view == "signals":
            self._ensure_preferences_loaded()
            signals = read_signals_local(root, profile=fence.profile, timeout=self._db_timeout)
            with self._lock:
                owned = self._release_slot_locked(fence)
                committed = None
                if self._fence_matches_locked(fence):
                    self._local_signals = (fence, verdict, signals)
                    committed = self._commit_signals_locked()
                follow_up = self._follow_up_locked(fence.view) if owned else None
            self._deliver(committed)
            self._start_follow_up(follow_up)
            return

        if fence.view == "artifacts":
            artifacts = read_artifacts_local(root, profile=fence.profile, timeout=self._db_timeout)
            status, banner = _overall_status(artifacts.source_states, label="Artifacts")
            snap = PlacesSnapshot(
                view="artifacts",
                fence=fence,
                inspection=verdict,
                status=status,
                banner=banner,
                artifacts=artifacts,
                source_states=artifacts.source_states,
                fetched_at=time.time(),
            )
            self._finish_and_commit(fence, snap, ("artifacts", status, artifacts.items, artifacts.source_states))
            return

        # Board and Bots delegate their heavy data reads to existing kanban_query / BoardReader.
        snap = PlacesSnapshot(
            view=fence.view,
            fence=fence,
            inspection=verdict,
            status="ok",
            source_states=(SourceState(source="canonical_scope", status="ok"),),
            fetched_at=time.time(),
        )
        self._finish_and_commit(fence, snap, (fence.view, verdict.root_inode))