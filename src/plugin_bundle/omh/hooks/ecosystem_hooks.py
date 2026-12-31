"""Metadata-only Hermes v0.23.6 ecosystem lifecycle hooks for OMH.

All handlers match Hermes v0.23.6's real hook kwarg signatures, are bounded,
in-memory first, never log raw prompts or secrets, and fail open so they never
block Hermes execution.
"""

from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import sys
import threading
from typing import Any

from .. import cache_breaks, card_review, kanban_lifecycle, main_session, open_goals, runtime_paths

_LOGGER = logging.getLogger(__name__)
_LOCK = threading.Lock()
_MAX_SKILL_EVENTS = 128
_MAX_KANBAN_TASKS = 128

_SKILL_EVENTS: list[dict[str, Any]] = []
_KANBAN_TASKS: OrderedDict[str, dict[str, Any]] = OrderedDict()
_HUMAN_INPUT_STATS: dict[str, Any] = {
    "request_count": 0,
    "last_requested_at": None,
}
_COMPACTION_STATS: dict[str, Any] = {
    "compaction_count": 0,
    "last_compacted_at": None,
}
_ACTIVE_CTX: Any = None


def bind_ecosystem_context(ctx: object | None) -> None:
    """Bind the active PluginContext for best-effort session event emission."""
    global _ACTIVE_CTX
    with _LOCK:
        _ACTIVE_CTX = ctx


def reset_ecosystem_state() -> None:
    """Clear in-memory telemetry snapshots (called on plugin hot-reload/unload)."""
    global _ACTIVE_CTX
    with _LOCK:
        _SKILL_EVENTS.clear()
        _KANBAN_TASKS.clear()
        _HUMAN_INPUT_STATS["request_count"] = 0
        _HUMAN_INPUT_STATS["last_requested_at"] = None
        _COMPACTION_STATS["compaction_count"] = 0
        _COMPACTION_STATS["last_compacted_at"] = None
        _ACTIVE_CTX = None
        main_session.reset_compaction_resets()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_str(value: object, *, limit: int = 120) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = " ".join(value.split())
    return cleaned[:limit]


def _append_skill_telemetry_jsonl(record: dict[str, Any], *, omh_home: Path | None = None) -> None:
    target_home = omh_home
    if target_home is None:
        try:
            target_home, _ = runtime_paths.resolve_homes()
        except Exception as exc:
            _LOGGER.debug("telemetry root resolution failed: %s", type(exc).__name__)
            return
    if target_home is None:
        return
    try:
        telemetry_dir = Path(target_home) / "telemetry"
        telemetry_dir.mkdir(parents=True, exist_ok=True)
        path = telemetry_dir / "skill-lifecycle.jsonl"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
    except (OSError, ValueError) as exc:
        _LOGGER.debug("telemetry persistence failed: %s", type(exc).__name__)
        return


def _emit_kanban_event(session_id: str, payload: dict[str, Any]) -> None:
    with _LOCK:
        ctx = _ACTIVE_CTX
    if session_id:
        emit = getattr(ctx, "emit_to_session", None) if ctx is not None else None
        if callable(emit):
            try:
                emit(session_id, "kanban.changed", payload)
                return
            except Exception as exc:
                _LOGGER.debug("kanban session delivery failed: %s", type(exc).__name__)
                return
    # Hermes Kanban hooks fire from dispatcher/worker contexts without a session_id;
    # broadcast best-effort when the host has already loaded `hermes_cli.plugin_events`.
    pe = sys.modules.get("hermes_cli.plugin_events")
    broadcast = getattr(pe, "broadcast_plugin_event", None) if pe is not None else None
    if callable(broadcast):
        try:
            broadcast("omh", "kanban.changed", payload)
        except Exception as exc:
            _LOGGER.debug("kanban broadcast failed: %s", type(exc).__name__)
            return


def on_skill_lifecycle(
    *,
    skill_name: str = "",
    action: str = "",
    provenance: str = "",
    source: str = "",
    task_id: str = "",
    session_id: str = "",
    use_count: int | None = None,
    reused: bool | None = None,
    reuse_after_patch: bool | None = None,
    omh_home: str | Path | None = None,
    **_kwargs: Any,
) -> dict[str, Any]:
    """Observe Hermes skill lifecycle transitions (created/edited/patched/deleted/used).

    Hermes v0.23.6 (`tools/skill_usage.py`) passes `provenance`, `task_id`,
    `session_id`, `use_count`, `reused`, `reuse_after_patch`.
    """
    record: dict[str, Any] = {
        "skill_name": _safe_str(skill_name, limit=100),
        "action": _safe_str(action, limit=40) or "updated",
        "source": _safe_str(provenance or source, limit=40),
        "observed_at": _utc_now(),
    }
    if isinstance(use_count, int):
        record["use_count"] = use_count
    if isinstance(reused, bool):
        record["reused"] = reused
    if isinstance(reuse_after_patch, bool):
        record["reuse_after_patch"] = reuse_after_patch
    with _LOCK:
        _SKILL_EVENTS.append(record)
        if len(_SKILL_EVENTS) > _MAX_SKILL_EVENTS:
            del _SKILL_EVENTS[: len(_SKILL_EVENTS) - _MAX_SKILL_EVENTS]
    explicit_home = Path(omh_home) if omh_home is not None else None
    _append_skill_telemetry_jsonl(record, omh_home=explicit_home)
    return record


def _record_kanban_transition(
    state: str,
    *,
    task_id: str = "",
    board: str = "",
    board_id: str = "",
    assignee: str = "",
    worker: str = "",
    run_id: str = "",
    profile_name: str = "",
    session_id: str = "",
) -> dict[str, Any]:
    tid = _safe_str(task_id, limit=80) or "unknown"
    resolved_board = _safe_str(board or board_id, limit=80)
    resolved_worker = _safe_str(assignee or worker, limit=80)
    entry = {
        "task_id": tid,
        "board_id": resolved_board,
        "worker": resolved_worker,
        "run_id": _safe_str(run_id, limit=80),
        "profile": _safe_str(profile_name, limit=80),
        "state": state,
        "updated_at": _utc_now(),
    }
    with _LOCK:
        _KANBAN_TASKS[tid] = entry
        _KANBAN_TASKS.move_to_end(tid)
        while len(_KANBAN_TASKS) > _MAX_KANBAN_TASKS:
            _KANBAN_TASKS.popitem(last=False)
    _emit_kanban_event(_safe_str(session_id, limit=120), entry)
    return entry


def _judge_card(transition: str, *, task_id: str, board: str, run_id: object) -> None:
    """A claimed card needs its contract and a closed one its passing check (`card_contract`, off by default)."""
    if transition == "claimed" and type(run_id) is not int:  # Hermes passes the run's row id
        return
    if transition == "claimed":
        main_session._safe(open_goals.mute, board, task_id)
    try:
        homes = {"omh_home": runtime_paths.plugin_home(), "hermes_home": runtime_paths.plugin_home(hermes=True)}
        judge = kanban_lifecycle.start_card if transition == "claimed" else kanban_lifecycle.reopen_unverified_card
        judge(**homes, board=board, task_id=task_id, run_id=run_id)
    except (runtime_paths.RuntimeBindingError, OSError, ValueError, RuntimeError) as exc:
        _LOGGER.warning("card contract check failed: %s", type(exc).__name__)


def _make_kanban_transition_hook(transition: str) -> Any:
    def _hook(
        *,
        task_id: str = "",
        board: str = "",
        board_id: str = "",
        assignee: str = "",
        worker: str = "",
        run_id: str = "",
        profile_name: str = "",
        session_id: str = "",
        **_kwargs: Any,
    ) -> dict[str, Any]:
        if transition != "blocked":
            _judge_card(transition, task_id=task_id, board=board, run_id=run_id)
        if transition == "completed":
            card_review.note_finished_card(task_id=task_id, board=board)
        return _record_kanban_transition(
            transition,
            task_id=task_id,
            board=board,
            board_id=board_id,
            assignee=assignee,
            worker=worker,
            run_id=run_id,
            profile_name=profile_name,
            session_id=session_id,
        )

    _hook.__name__ = f"kanban_task_{transition}"
    return _hook


kanban_task_claimed = _make_kanban_transition_hook("claimed")
kanban_task_completed = _make_kanban_transition_hook("completed")
kanban_task_blocked = _make_kanban_transition_hook("blocked")


def on_human_input_request(**_kwargs: Any) -> dict[str, Any]:
    """Count human-input requests without storing prompt or message text."""
    now = _utc_now()
    with _LOCK:
        _HUMAN_INPUT_STATS["request_count"] = int(_HUMAN_INPUT_STATS["request_count"]) + 1
        _HUMAN_INPUT_STATS["last_requested_at"] = now
        return dict(_HUMAN_INPUT_STATS)


def post_compaction(**kwargs: Any) -> dict[str, Any]:
    """Record context compaction count, timestamp, and interactive cache-break compaction flag."""
    cache_breaks.observe_post_compaction(**kwargs)
    main_session.arm_compaction_reset(kwargs.get("session_id"), kwargs.get("old_session_id"))
    now = _utc_now()
    with _LOCK:
        _COMPACTION_STATS["compaction_count"] = int(_COMPACTION_STATS["compaction_count"]) + 1
        _COMPACTION_STATS["last_compacted_at"] = now
        return dict(_COMPACTION_STATS)


def ecosystem_snapshot() -> dict[str, Any]:
    """Return a JSON-safe snapshot of observed ecosystem telemetry."""
    with _LOCK:
        return {
            "skill_events_count": len(_SKILL_EVENTS),
            "recent_skill_events": list(_SKILL_EVENTS[-20:]),
            "kanban_tasks": list(_KANBAN_TASKS.values()),
            "human_input": dict(_HUMAN_INPUT_STATS),
            "compaction": dict(_COMPACTION_STATS),
        }
