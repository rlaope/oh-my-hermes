"""Off-UI-thread reader and pinned-identity types for `/dag` persisted run history."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
import threading
import time
from typing import Any

DAG_HISTORY_REFRESH_SECONDS = 5.0


@dataclass(frozen=True)
class DagRunPin:
    """Exact identity of one persisted DAG run in a conversation."""

    omh_home: str
    canonical_root: str
    owner_session_id: str
    run_id: str


@dataclass(frozen=True)
class DagHistoryContext:
    """The TUI session/profile context a history read belongs to."""

    omh_home: str
    hermes_home: str
    session_id: str


@dataclass(frozen=True)
class DagHistorySnapshot:
    """One bounded history + pinned-graph read from `DagHistoryReader`."""

    generation: int
    context: DagHistoryContext
    requested_pin: DagRunPin | None
    resolved_pin: DagRunPin | None
    status: str  # "ok" | "empty" | "unavailable" | "missing"
    error: str
    runs: tuple[dict[str, Any], ...]
    truncated: bool
    graph: dict[str, Any] | None
    read_at: float


def context_valid(context: DagHistoryContext | None) -> bool:
    return (
        context is not None
        and bool(context.omh_home)
        and bool(context.hermes_home)
        and bool(context.session_id)
    )


def pin_from_run(run: Mapping[str, Any]) -> DagRunPin | None:
    owner = str(run.get("owner_session_id") or "")
    run_id = str(run.get("run") or "")
    if not owner or not run_id:
        return None
    return DagRunPin(
        omh_home=str(run.get("omh_home") or ""),
        canonical_root=str(run.get("canonical_root") or ""),
        owner_session_id=owner,
        run_id=run_id,
    )


def pin_from_graph(
    graph: Mapping[str, Any],
    *,
    default_omh_home: str = "",
    default_root: str = "",
) -> DagRunPin | None:
    run_id = str(graph.get("dag_run") or "")
    owner = str(graph.get("owner_session_id") or "")
    if not run_id or not owner:
        return None
    return DagRunPin(
        omh_home=str(graph.get("omh_home") or default_omh_home),
        canonical_root=str(graph.get("canonical_root") or default_root),
        owner_session_id=owner,
        run_id=run_id,
    )


def pins_match(a: DagRunPin | None, b: DagRunPin | None) -> bool:
    if a is None or b is None:
        return False
    if a.owner_session_id != b.owner_session_id or a.run_id != b.run_id:
        return False
    if a.omh_home and b.omh_home and a.omh_home != b.omh_home:
        return False
    if a.canonical_root and b.canonical_root and a.canonical_root != b.canonical_root:
        return False
    return True


def _default_list_runs(omh_home: Path, hermes_home: Path, session_id: str) -> Mapping[str, Any]:
    from ..plugin_bundle.omh.delegation_graph import list_dag_history

    return list_dag_history(omh_home, hermes_home, session_id)


def _default_build_graph(
    omh_home: Path,
    hermes_home: Path,
    session_id: str,
    *,
    owner_session_id: str,
    run_id: str,
    expected_omh_home: str = "",
    expected_root: str = "",
    exact: bool = True,
) -> Mapping[str, Any]:
    from ..plugin_bundle.omh.delegation_graph import build_dag_history_graph

    return build_dag_history_graph(
        omh_home,
        hermes_home,
        session_id,
        owner_session_id=owner_session_id,
        run_id=run_id,
        expected_omh_home=expected_omh_home,
        expected_root=expected_root,
        exact=exact,
    )


class DagHistoryReader:
    """Single-worker background reader for `/dag` persisted run history.

    Coalesces burst requests, never blocks the UI thread on `take()`, and
    discards stale results whenever generation, context, or pinned identity
    changes or the pager closes.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.time,
        list_runs: Callable[..., Mapping[str, Any]] | None = None,
        build_graph: Callable[..., Mapping[str, Any]] | None = None,
        refresh_seconds: float = DAG_HISTORY_REFRESH_SECONDS,
    ) -> None:
        self._clock = clock
        self._list_runs = list_runs or _default_list_runs
        self._build_graph = build_graph or _default_build_graph
        self._refresh_seconds = refresh_seconds
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._closing = threading.Event()
        self._thread: threading.Thread | None = None
        self._open = False
        self._context: DagHistoryContext | None = None
        self._pin: DagRunPin | None = None
        self._generation = 0
        self._dirty_request = False
        self._pending: DagHistorySnapshot | None = None
        self.on_snapshot: Callable[[], None] | None = None

    def generation(self) -> int:
        with self._lock:
            return self._generation

    def start(
        self,
        context: DagHistoryContext,
        *,
        pin: DagRunPin | None = None,
        wake: Callable[[], None] | None = None,
    ) -> int:
        self.on_snapshot = wake
        with self._lock:
            self._open = True
            self._context = context
            self._pin = pin
            self._generation += 1
            self._dirty_request = True
            self._pending = None
            gen = self._generation
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="omh-dag-history", daemon=True)
            self._thread.start()
        self._wake.set()
        return gen

    def select(self, context: DagHistoryContext, *, pin: DagRunPin | None = None) -> int:
        with self._lock:
            if self._open and self._context == context and self._pin == pin:
                return self._generation
            self._context = context
            self._pin = pin
            self._generation += 1
            self._dirty_request = True
            self._pending = None
            gen = self._generation
        self._wake.set()
        return gen

    def refresh(self) -> int:
        with self._lock:
            if not self._open:
                return self._generation
            self._dirty_request = True
            gen = self._generation
        self._wake.set()
        return gen

    def stop(self) -> None:
        with self._lock:
            self._open = False
            self._generation += 1
            self._dirty_request = False
            self._pending = None

    def close(self) -> None:
        self.stop()
        self._closing.set()
        self._wake.set()

    def take(
        self,
        *,
        expected_context: DagHistoryContext | None = None,
        min_generation: int = 0,
    ) -> DagHistorySnapshot | None:
        """Return newest untaken snapshot if it still matches current pin/context/generation."""
        with self._lock:
            snapshot, self._pending = self._pending, None
            if snapshot is None or not self._open:
                return None
            if snapshot.generation < min_generation or snapshot.generation != self._generation:
                return None
            if self._context is None or snapshot.context != self._context:
                return None
            if expected_context is not None and snapshot.context != expected_context:
                return None
            if self._pin != snapshot.requested_pin:
                return None
        return snapshot

    def poll_once(self) -> None:
        with self._lock:
            open_now = self._open
            context = self._context
            pin = self._pin
            generation = self._generation
            self._dirty_request = False
        if not open_now or not context_valid(context):
            return
        assert context is not None
        omh_path = Path(context.omh_home)
        hermes_path = Path(context.hermes_home)

        try:
            listed = self._list_runs(omh_path, hermes_path, context.session_id)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
            snapshot = DagHistorySnapshot(
                generation=generation,
                context=context,
                requested_pin=pin,
                resolved_pin=pin,
                status="unavailable",
                error=f"unreadable:{type(error).__name__}",
                runs=(),
                truncated=False,
                graph=None,
                read_at=self._clock(),
            )
            self._store_if_current(snapshot)
            return

        list_status = str(listed.get("status") or "unavailable")
        list_error = str(listed.get("error") or "")
        raw_runs = listed.get("runs")
        runs = tuple(dict(item) for item in raw_runs if isinstance(item, Mapping)) if isinstance(raw_runs, (list, tuple)) else ()
        truncated = bool(listed.get("runs_truncated"))

        with self._lock:
            if not self._open or generation != self._generation or context != self._context or pin != self._pin:
                return

        target_pin = pin
        if target_pin is None:
            if list_status != "ok":
                snapshot = DagHistorySnapshot(
                    generation=generation,
                    context=context,
                    requested_pin=pin,
                    resolved_pin=None,
                    status="unavailable",
                    error=list_error or "unavailable",
                    runs=runs,
                    truncated=truncated,
                    graph=None,
                    read_at=self._clock(),
                )
                self._store_if_current(snapshot)
                return
            if not runs:
                snapshot = DagHistorySnapshot(
                    generation=generation,
                    context=context,
                    requested_pin=pin,
                    resolved_pin=None,
                    status="empty",
                    error="",
                    runs=(),
                    truncated=truncated,
                    graph=None,
                    read_at=self._clock(),
                )
                self._store_if_current(snapshot)
                return
            target_pin = pin_from_run(runs[0])
            if target_pin is None:
                snapshot = DagHistorySnapshot(
                    generation=generation,
                    context=context,
                    requested_pin=pin,
                    resolved_pin=None,
                    status="unavailable",
                    error="invalid_run_entry",
                    runs=runs,
                    truncated=truncated,
                    graph=None,
                    read_at=self._clock(),
                )
                self._store_if_current(snapshot)
                return

        try:
            graph = self._build_graph(
                omh_path,
                hermes_path,
                context.session_id,
                owner_session_id=target_pin.owner_session_id,
                run_id=target_pin.run_id,
                expected_omh_home=target_pin.omh_home,
                expected_root=target_pin.canonical_root,
                exact=True,
            )
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
            snapshot = DagHistorySnapshot(
                generation=generation,
                context=context,
                requested_pin=pin,
                resolved_pin=target_pin,
                status="unavailable",
                error=f"unreadable:{type(error).__name__}",
                runs=runs,
                truncated=truncated,
                graph=None,
                read_at=self._clock(),
            )
            self._store_if_current(snapshot)
            return

        if graph.get("missing"):
            status = "missing"
            error = str(graph.get("unavailable_reason") or "not_found")
            graph_out = None
        elif graph.get("unavailable"):
            status = "unavailable"
            error = str(graph.get("unavailable_reason") or "unavailable")
            graph_out = None
        elif graph.get("status") in ("active", "settled"):
            status = "ok"
            error = ""
            graph_out = dict(graph)
        else:
            status = "unavailable"
            error = str(graph.get("unavailable_reason") or graph.get("status") or "unavailable")
            graph_out = None

        snapshot = DagHistorySnapshot(
            generation=generation,
            context=context,
            requested_pin=pin,
            resolved_pin=target_pin,
            status=status,
            error=error,
            runs=runs,
            truncated=truncated,
            graph=graph_out,
            read_at=self._clock(),
        )
        self._store_if_current(snapshot)

    def _store_if_current(self, snapshot: DagHistorySnapshot) -> None:
        with self._lock:
            if (
                not self._open
                or snapshot.generation != self._generation
                or snapshot.context != self._context
                or snapshot.requested_pin != self._pin
            ):
                return
            self._pending = snapshot
        if self.on_snapshot is not None:
            self.on_snapshot()

    def _run(self) -> None:
        while not self._closing.is_set():
            self._wake.clear()
            with self._lock:
                reading = self._open
            if reading:
                self.poll_once()
                with self._lock:
                    more = self._open and self._dirty_request
                if more:
                    continue
                self._wake.wait(self._refresh_seconds)
            else:
                self._wake.wait()
