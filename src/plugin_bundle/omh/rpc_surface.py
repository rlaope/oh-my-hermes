"""OMH native Hermes plugin JSON-RPC surface (`plugin.omh.*`) & session helpers.

Registers read-only RPC handlers through ``ctx.register_rpc(...)`` on Hermes
v0.23.6+ hosts:
- ``plugin.omh.status``: plugin bundle metadata & active runtime posture summary
- ``plugin.omh.dag_state``: active DAG/team metadata snapshot
- ``plugin.omh.work_board``: live Kanban & ecosystem telemetry snapshot
- ``plugin.omh.hooks_status``: declared vs observed hook summary

Also provides safe, fail-open helpers for ``ctx.emit_to_session`` and
``ctx.post_card``.
"""

from __future__ import annotations

import json
import threading
from typing import Any

from .hooks.ecosystem_hooks import ecosystem_snapshot
from .metadata import PROVIDED_HOOKS, PROVIDED_TOOLS
from .tools import dag_tool as _dag_tool

_LOCK = threading.Lock()
_REGISTERED_METHODS: list[str] = []


def reset_rpc_state() -> None:
    with _LOCK:
        _REGISTERED_METHODS.clear()


def emit_session_update(
    ctx: object,
    session_id: str,
    event: str,
    payload: dict[str, Any] | None = None,
) -> bool:
    """Push ``plugin.omh.<event>`` to ``session_id`` when supported by the host."""
    if not session_id or not event:
        return False
    emit = getattr(ctx, "emit_to_session", None)
    if not callable(emit):
        return False
    try:
        return bool(emit(session_id, event, payload or {}))
    except Exception:
        return False


def post_omh_card(
    ctx: object,
    card: dict[str, Any],
    *,
    session_key: str | None = None,
    origin: dict[str, Any] | None = None,
) -> bool:
    """Post a structured Hermes conversation card when ``conversation.cards`` is granted."""
    post = getattr(ctx, "post_card", None)
    if not callable(post) or not isinstance(card, dict):
        return False
    try:
        post(card, session_key=session_key, origin=origin)
        return True
    except Exception:
        return False


def _rpc_status(params: dict[str, Any] | None = None, *, session_id: str = "", **_kwargs: Any) -> dict[str, Any]:
    snap = ecosystem_snapshot()
    return {
        "schema_version": "omh_plugin_rpc_status/v1",
        "plugin": "omh",
        "session_id": session_id,
        "tools_count": len(PROVIDED_TOOLS),
        "hooks_count": len(PROVIDED_HOOKS),
        "compaction": snap["compaction"],
        "human_input": snap["human_input"],
    }


def _rpc_dag_state(params: dict[str, Any] | None = None, *, session_id: str = "", **_kwargs: Any) -> dict[str, Any]:
    try:
        raw = _dag_tool.omh_dag_handler({"action": "list"})
        parsed = json.loads(raw) if isinstance(raw, str) else {}
    except Exception:
        parsed = {}
    return {
        "schema_version": "omh_plugin_rpc_dag_state/v1",
        "session_id": session_id,
        "dag": parsed if isinstance(parsed, dict) else {},
    }


def _rpc_work_board(params: dict[str, Any] | None = None, *, session_id: str = "", **_kwargs: Any) -> dict[str, Any]:
    snap = ecosystem_snapshot()
    return {
        "schema_version": "omh_plugin_rpc_work_board/v1",
        "session_id": session_id,
        "kanban_tasks": snap["kanban_tasks"],
        "skill_events_count": snap["skill_events_count"],
        "recent_skill_events": snap["recent_skill_events"],
    }


def _rpc_hooks_status(params: dict[str, Any] | None = None, *, session_id: str = "", **_kwargs: Any) -> dict[str, Any]:
    snap = ecosystem_snapshot()
    with _LOCK:
        rpc_methods = list(_REGISTERED_METHODS)
    return {
        "schema_version": "omh_plugin_rpc_hooks_status/v1",
        "session_id": session_id,
        "declared_hooks": list(PROVIDED_HOOKS),
        "registered_rpc_methods": rpc_methods,
        "compaction": snap["compaction"],
        "human_input": snap["human_input"],
    }


_RPC_HANDLERS = (
    ("status", _rpc_status),
    ("dag_state", _rpc_dag_state),
    ("work_board", _rpc_work_board),
    ("hooks_status", _rpc_hooks_status),
)


def register_omh_rpc_surface(ctx: object) -> list[str]:
    """Register all ``plugin.omh.*`` RPC methods when the host offers ``register_rpc``."""
    reg = getattr(ctx, "register_rpc", None)
    if not callable(reg):
        return []
    registered: list[str] = []
    for name, handler in _RPC_HANDLERS:
        try:
            reg(name, handler)
            registered.append(f"plugin.omh.{name}")
        except (TypeError, ValueError, RuntimeError):
            continue
    with _LOCK:
        _REGISTERED_METHODS[:] = registered
    return registered
