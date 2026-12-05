"""Bounded off-loop replay resolver for inline saved DAG snapshots on resume/switch."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
import re
import threading
import time
from typing import Any, Final

from .dag_history import (
    DagHistoryContext,
    DagRunPin,
    _default_build_graph,
    _default_list_runs,
    context_valid,
    pin_from_graph,
    pin_from_run,
    pins_match,
)

DAG_RESUME_TOOL_NAME: Final = "omh_dag"
DAG_RUN_CHANGING_ACTIONS: Final = frozenset({"define", "repair", "extend", "settle", "cancel"})
DAG_RESUME_MAX_CANDIDATES: Final = 16
# Matches `omh.plugin_bundle.omh.dag_run._ID` without eagerly importing `plugin_bundle` on TUI import.
_DAG_ID_RE: Final = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")


def _valid_dag_id(value: object) -> bool:
    return isinstance(value, str) and bool(_DAG_ID_RE.fullmatch(value))


@dataclass(frozen=True)
class DagResumeAnchor:
    """One eligible structured `omh_dag` tool call from main-session replay."""

    anchor_id: str
    tool_call_id: str
    action: str
    run_id: str
    owner_session_id: str = ""


@dataclass(frozen=True)
class DagResumeItem:
    """Resolution outcome for one deduplicated replay anchor."""

    anchor: DagResumeAnchor
    status: str  # "ok" | "missing" | "ambiguous" | "indeterminate" | "unavailable"
    reason: str
    resolved_pin: DagRunPin | None
    graph: dict[str, Any] | None


@dataclass(frozen=True)
class DagResumeSnapshot:
    """One bounded batch resolution result from `DagResumeReader`."""

    generation: int
    context: DagHistoryContext
    status: str  # "ok" | "empty" | "unavailable"
    error: str
    items: tuple[DagResumeItem, ...]
    dropped_candidates: int
    read_at: float


def extract_eligible_dag_call(
    message: Mapping[str, Any],
    *,
    anchor_id: str = "",
) -> DagResumeAnchor | None:
    """Return a `DagResumeAnchor` iff `message` is a structured run-changing `omh_dag` call.

    Fails closed on compacted no-args rows, query-only actions (`status`, `ready`,
    `export`), invalid run IDs, or non-mapping args. Never infers identity from
    `context`, `content`, or prose.
    """
    if not isinstance(message, Mapping):
        return None
    if message.get("role") != "tool" or message.get("name") != DAG_RESUME_TOOL_NAME:
        return None
    args = message.get("args")
    if not isinstance(args, Mapping):
        return None
    action = args.get("action")
    if not isinstance(action, str) or action not in DAG_RUN_CHANGING_ACTIONS:
        return None
    run_id = args.get("run")
    if not isinstance(run_id, str) or not run_id or not _valid_dag_id(run_id):
        return None
    owner_raw = args.get("owner_session_id")
    if owner_raw is None:
        owner_session_id = ""
    elif isinstance(owner_raw, str) and owner_raw == owner_raw.strip():
        owner_session_id = owner_raw
    else:
        return None
    tool_call_id_raw = message.get("tool_call_id")
    tool_call_id = tool_call_id_raw if isinstance(tool_call_id_raw, str) else ""
    resolved_anchor_id = anchor_id or tool_call_id
    return DagResumeAnchor(
        anchor_id=resolved_anchor_id,
        tool_call_id=tool_call_id,
        action=action,
        run_id=run_id,
        owner_session_id=owner_session_id,
    )


def _dedupe_and_bound_anchors(
    anchors: Sequence[DagResumeAnchor],
    *,
    max_candidates: int = DAG_RESUME_MAX_CANDIDATES,
) -> tuple[tuple[DagResumeAnchor, ...], int]:
    """Keep the latest anchor per `(run_id, owner_session_id)` up to `max_candidates`."""
    latest: dict[tuple[str, str], DagResumeAnchor] = {}
    for anchor in anchors:
        key = (anchor.run_id, anchor.owner_session_id)
        if key in latest:
            del latest[key]
        latest[key] = anchor
    ordered = list(latest.values())
    cap = max(1, max_candidates)
    if len(ordered) > cap:
        dropped = len(ordered) - cap
        return tuple(ordered[-cap:]), dropped
    return tuple(ordered), 0


def extract_eligible_dag_anchors(
    messages: Sequence[Mapping[str, Any]],
    *,
    max_candidates: int = DAG_RESUME_MAX_CANDIDATES,
) -> tuple[tuple[DagResumeAnchor, ...], int]:
    """Extract deduplicated, tail-bounded eligible anchors from replay `messages`."""
    extracted: list[DagResumeAnchor] = []
    for index, message in enumerate(messages):
        if not isinstance(message, Mapping):
            continue
        anchor = extract_eligible_dag_call(
            message,
            anchor_id=str(message.get("tool_call_id") or f"msg-{index}"),
        )
        if anchor is not None:
            extracted.append(anchor)
    return _dedupe_and_bound_anchors(extracted, max_candidates=max_candidates)


def resolve_dag_resume_anchors(
    context: DagHistoryContext,
    anchors: Sequence[DagResumeAnchor],
    *,
    generation: int = 0,
    clock: Callable[[], float] = time.time,
    list_runs: Callable[..., Mapping[str, Any]] | None = None,
    build_graph: Callable[..., Mapping[str, Any]] | None = None,
    max_candidates: int = DAG_RESUME_MAX_CANDIDATES,
    is_cancelled: Callable[[], bool] | None = None,
) -> DagResumeSnapshot | None:
    """Resolve a bounded batch of replay anchors against saved DAG history.

    Returns `None` if `is_cancelled()` becomes true mid-batch.
    """
    if not context_valid(context):
        return DagResumeSnapshot(
            generation=generation,
            context=context,
            status="unavailable",
            error="invalid_context",
            items=(),
            dropped_candidates=0,
            read_at=clock(),
        )

    bounded, dropped = _dedupe_and_bound_anchors(anchors, max_candidates=max_candidates)
    if not bounded:
        return DagResumeSnapshot(
            generation=generation,
            context=context,
            status="empty",
            error="",
            items=(),
            dropped_candidates=0,
            read_at=clock(),
        )

    list_fn = list_runs or _default_list_runs
    build_fn = build_graph or _default_build_graph
    omh_path = Path(context.omh_home)
    hermes_path = Path(context.hermes_home)

    needs_list = any(not anchor.owner_session_id for anchor in bounded)
    list_status = "ok"
    list_error = ""
    listed_omh_home = ""
    listed_root = ""
    lineage_complete = False
    owners_by_run: dict[str, list[DagRunPin]] = {}

    if needs_list:
        try:
            listed = list_fn(omh_path, hermes_path, context.session_id)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
            list_status = "unavailable"
            list_error = f"unreadable:{type(error).__name__}"
        else:
            list_status = str(listed.get("status") or "unavailable")
            list_error = str(listed.get("error") or "")
            listed_omh_home = str(listed.get("omh_home") or "")
            listed_root = str(listed.get("canonical_root") or "")
            truncated = bool(listed.get("runs_truncated"))
            complete_flag = bool(listed.get("complete", not truncated))
            lineage_complete = (list_status == "ok") and (not truncated) and complete_flag
            raw_runs = listed.get("runs")
            if isinstance(raw_runs, (list, tuple)):
                for entry in raw_runs:
                    if not isinstance(entry, Mapping):
                        continue
                    pin = pin_from_run(entry)
                    if pin is not None:
                        owners_by_run.setdefault(pin.run_id, []).append(pin)

    if is_cancelled is not None and is_cancelled():
        return None

    items: list[DagResumeItem] = []
    for anchor in bounded:
        if is_cancelled is not None and is_cancelled():
            return None
        if (
            not anchor.run_id
            or not _valid_dag_id(anchor.run_id)
            or anchor.action not in DAG_RUN_CHANGING_ACTIONS
        ):
            items.append(
                DagResumeItem(
                    anchor=anchor,
                    status="unavailable",
                    reason="invalid_anchor",
                    resolved_pin=None,
                    graph=None,
                )
            )
            continue

        target_pin: DagRunPin | None = None
        if anchor.owner_session_id:
            target_pin = DagRunPin(
                omh_home=listed_omh_home if needs_list and list_status == "ok" else "",
                canonical_root=listed_root if needs_list and list_status == "ok" else "",
                owner_session_id=anchor.owner_session_id,
                run_id=anchor.run_id,
            )
        else:
            if list_status != "ok":
                items.append(
                    DagResumeItem(
                        anchor=anchor,
                        status="unavailable",
                        reason=list_error or "unavailable",
                        resolved_pin=None,
                        graph=None,
                    )
                )
                continue
            if not lineage_complete:
                items.append(
                    DagResumeItem(
                        anchor=anchor,
                        status="indeterminate",
                        reason="incomplete_lineage",
                        resolved_pin=None,
                        graph=None,
                    )
                )
                continue
            matches = owners_by_run.get(anchor.run_id, ())
            if not matches:
                items.append(
                    DagResumeItem(
                        anchor=anchor,
                        status="missing",
                        reason="not_found",
                        resolved_pin=None,
                        graph=None,
                    )
                )
                continue
            distinct_owners = {pin.owner_session_id for pin in matches}
            if len(distinct_owners) > 1 or len(matches) > 1:
                items.append(
                    DagResumeItem(
                        anchor=anchor,
                        status="ambiguous",
                        reason="duplicate_run_id",
                        resolved_pin=None,
                        graph=None,
                    )
                )
                continue
            target_pin = matches[0]

        try:
            graph = build_fn(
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
            items.append(
                DagResumeItem(
                    anchor=anchor,
                    status="unavailable",
                    reason=f"unreadable:{type(error).__name__}",
                    resolved_pin=target_pin,
                    graph=None,
                )
            )
            continue

        if is_cancelled is not None and is_cancelled():
            return None

        if graph.get("missing"):
            items.append(
                DagResumeItem(
                    anchor=anchor,
                    status="missing",
                    reason=str(graph.get("unavailable_reason") or "not_found"),
                    resolved_pin=target_pin,
                    graph=None,
                )
            )
        elif graph.get("unavailable"):
            items.append(
                DagResumeItem(
                    anchor=anchor,
                    status="unavailable",
                    reason=str(graph.get("unavailable_reason") or "unavailable"),
                    resolved_pin=target_pin,
                    graph=None,
                )
            )
        elif graph.get("status") in ("active", "settled"):
            graph_pin = pin_from_graph(
                graph,
                default_omh_home=target_pin.omh_home,
                default_root=target_pin.canonical_root,
            )
            if not pins_match(target_pin, graph_pin):
                items.append(
                    DagResumeItem(
                        anchor=anchor,
                        status="unavailable",
                        reason="pin_mismatch",
                        resolved_pin=target_pin,
                        graph=None,
                    )
                )
            else:
                items.append(
                    DagResumeItem(
                        anchor=anchor,
                        status="ok",
                        reason="",
                        resolved_pin=graph_pin or target_pin,
                        graph=dict(graph),
                    )
                )
        else:
            items.append(
                DagResumeItem(
                    anchor=anchor,
                    status="unavailable",
                    reason=str(graph.get("unavailable_reason") or graph.get("status") or "unavailable"),
                    resolved_pin=target_pin,
                    graph=None,
                )
            )

    return DagResumeSnapshot(
        generation=generation,
        context=context,
        status="ok",
        error="",
        items=tuple(items),
        dropped_candidates=dropped,
        read_at=clock(),
    )


class DagResumeReader:
    """Single-worker background resolver for replay DAG snapshots.

    Coalesces burst requests, never blocks the UI thread on `take()`, and
    discards stale results whenever generation or context changes or `cancel()`
    is called (e.g. on `/switch` or rewind).
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.time,
        list_runs: Callable[..., Mapping[str, Any]] | None = None,
        build_graph: Callable[..., Mapping[str, Any]] | None = None,
        max_candidates: int = DAG_RESUME_MAX_CANDIDATES,
    ) -> None:
        self._clock = clock
        self._list_runs = list_runs or _default_list_runs
        self._build_graph = build_graph or _default_build_graph
        self._max_candidates = max(1, max_candidates)
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._closing = threading.Event()
        self._thread: threading.Thread | None = None
        self._active = False
        self._context: DagHistoryContext | None = None
        self._anchors: tuple[DagResumeAnchor, ...] = ()
        self._generation = 0
        self._dirty_request = False
        self._pending: DagResumeSnapshot | None = None
        self.on_snapshot: Callable[[], None] | None = None

    def generation(self) -> int:
        with self._lock:
            return self._generation

    def request(
        self,
        context: DagHistoryContext,
        anchors: Sequence[DagResumeAnchor],
        *,
        wake: Callable[[], None] | None = None,
    ) -> int:
        """Schedule a bounded replay resolution batch, superseding any prior request."""
        if wake is not None:
            self.on_snapshot = wake
        bounded, _ = _dedupe_and_bound_anchors(anchors, max_candidates=self._max_candidates)
        with self._lock:
            if self._closing.is_set():
                return 0
            self._context = context
            self._anchors = bounded
            self._generation += 1
            self._pending = None
            active = bool(bounded) and context_valid(context)
            self._active = active
            self._dirty_request = active
            gen = self._generation
            start_thread: threading.Thread | None = None
            if active and self._thread is None:
                start_thread = threading.Thread(target=self._run, name="omh-dag-resume", daemon=True)
                self._thread = start_thread
        if start_thread is not None:
            start_thread.start()
        if active:
            self._wake.set()
        return gen

    def cancel(self) -> int:
        """Invalidate any in-flight or pending result (e.g. on `/switch` or rewind)."""
        with self._lock:
            self._active = False
            self._anchors = ()
            self._generation += 1
            self._dirty_request = False
            self._pending = None
            return self._generation

    def close(self, *, timeout: float = 2.0) -> None:
        """Shut down the background worker and drop any pending result."""
        self.cancel()
        with self._lock:
            self._closing.set()
            thread = self._thread
        self._wake.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)

    def take(
        self,
        *,
        expected_context: DagHistoryContext | None = None,
        min_generation: int = 0,
    ) -> DagResumeSnapshot | None:
        """Return newest untaken snapshot if it still matches current context/generation."""
        with self._lock:
            snapshot, self._pending = self._pending, None
            if snapshot is None or not self._active:
                return None
            if snapshot.generation < min_generation or snapshot.generation != self._generation:
                return None
            if self._context is None or snapshot.context != self._context:
                return None
            if expected_context is not None and snapshot.context != expected_context:
                return None
        return snapshot

    def poll_once(self) -> None:
        """Execute one pending resolution batch synchronously (also used by tests)."""
        with self._lock:
            active_now = self._active
            context = self._context
            anchors = self._anchors
            generation = self._generation
            self._dirty_request = False
        if not active_now or context is None or not context_valid(context) or not anchors:
            return

        def _cancelled() -> bool:
            with self._lock:
                return not self._active or self._generation != generation or self._context != context

        snapshot = resolve_dag_resume_anchors(
            context,
            anchors,
            generation=generation,
            clock=self._clock,
            list_runs=self._list_runs,
            build_graph=self._build_graph,
            max_candidates=self._max_candidates,
            is_cancelled=_cancelled,
        )
        if snapshot is None:
            return
        self._store_if_current(snapshot)

    def _store_if_current(self, snapshot: DagResumeSnapshot) -> None:
        with self._lock:
            if (
                not self._active
                or snapshot.generation != self._generation
                or snapshot.context != self._context
            ):
                return
            self._pending = snapshot
        if self.on_snapshot is not None:
            self.on_snapshot()

    def _run(self) -> None:
        while not self._closing.is_set():
            self._wake.clear()
            with self._lock:
                pending_work = self._active and self._dirty_request
            if pending_work:
                self.poll_once()
                continue
            self._wake.wait()
