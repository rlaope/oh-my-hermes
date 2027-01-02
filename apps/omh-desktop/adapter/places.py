"""Read-only Places Hub projection (Signals, Work Board, Cron Inbox, Artifacts) for OMH Desktop."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from omh.tui.gateway import GatewayCallError, GatewayTimeout
from omh.tui.places_store import (
    inspect_canonical_scope,
    parse_inbox_rpc_result,
    read_artifacts_local,
    read_inbox_sqlite,
    read_signals_local,
    sanitize_inline,
)


def _source_state_dict(state: Any) -> dict[str, Any]:
    return {
        "source": str(getattr(state, "source", "")),
        "status": str(getattr(state, "status", "")),
        "reason": str(getattr(state, "reason", "")),
        "fallback_active": bool(getattr(state, "fallback_active", False)),
        "read_only_notice": str(getattr(state, "read_only_notice", "")),
    }


def _clean_work_board(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    out: dict[str, Any] = {}
    for key in ("status", "board", "summary", "profile"):
        if raw.get(key) is not None:
            out[key] = sanitize_inline(raw.get(key), max_chars=240)
    for list_key in ("units", "cards", "initiatives", "active", "blocked", "runs", "items"):
        entries = raw.get(list_key)
        if not isinstance(entries, list):
            continue
        cleaned = []
        for entry in entries[:60]:
            if not isinstance(entry, Mapping):
                continue
            item: dict[str, Any] = {}
            for field in ("id", "task_id", "run_id", "session_id", "title", "name", "status", "state", "column",
                          "owner", "agent", "model", "board", "reason", "updated_at", "created_at"):
                if entry.get(field) is not None:
                    item[field] = sanitize_inline(entry.get(field), max_chars=200)
            if item:
                cleaned.append(item)
        out[list_key] = cleaned
    return out if out else None


def places_snapshot(
    call: Callable[[str, dict[str, Any]], Any] | None,
    env: Mapping[str, str],
    profile: str = "default",
    *,
    limit: int = 40,
) -> dict[str, Any]:
    """Assemble bounded, inert Places data (Work Board, Signals, Cron Inbox, Artifacts)."""
    hermes_home = Path(env["HERMES_HOME"]) if env.get("HERMES_HOME") else None
    verdict = inspect_canonical_scope(hermes_home, profile=profile)
    if not verdict.ok or verdict.resolved_root is None:
        return {
            "profile": profile,
            "scope_outcome": verdict.outcome,
            "scope_reason": verdict.reason,
            "signals": {"watches": [], "incidents": [], "executions": [], "suggestions": [], "conduit_events": []},
            "work_board": None,
            "inbox": {"items": [], "unread_count": 0, "read_only_fallback": True},
            "artifacts": [],
            "source_states": [],
        }

    root = verdict.resolved_root
    clamped = min(max(1, int(limit)), 100)

    work_board = None
    work_board_state: dict[str, Any] = {"source": "work_board_rpc", "status": "absent", "reason": "offline"}
    if call is not None:
        try:
            wb_raw = call("plugin.omh.work_board", {})
            work_board = _clean_work_board(wb_raw)
            work_board_state = {"source": "work_board_rpc", "status": "ok" if work_board is not None else "absent",
                                "reason": "" if work_board is not None else "empty_work_board"}
        except (GatewayCallError, GatewayTimeout, ValueError):
            work_board_state = {"source": "work_board_rpc", "status": "source_unavailable",
                                "reason": "work_board_unavailable"}

    inbox = None
    if call is not None:
        try:
            inbox_raw = call("inbox.list", {"limit": clamped})
            if isinstance(inbox_raw, Mapping):
                parsed = parse_inbox_rpc_result(inbox_raw, profile=profile, limit=clamped)
                if parsed.source_state.status == "ok":
                    inbox = parsed
        except (GatewayCallError, GatewayTimeout, ValueError):
            inbox = None
    if inbox is None:
        inbox = read_inbox_sqlite(root, profile=profile, limit=clamped)

    signals = read_signals_local(root, profile=profile, plugin_work_board=work_board)
    artifacts = read_artifacts_local(root, profile=profile, limit=clamped)

    return {
        "profile": profile,
        "scope_outcome": verdict.outcome,
        "work_board": work_board,
        "signals": {
            "watches": [
                {
                    "id": w.id,
                    "job_id": w.job_id,
                    "job_name": w.job_name,
                    "health": w.health,
                    "summary": w.summary,
                    "last_run_at": w.last_run_at,
                }
                for w in signals.watches[:clamped]
            ],
            "incidents": [
                {
                    "id": inc.id,
                    "job_id": inc.job_id,
                    "state": inc.state,
                    "failure_type": inc.failure_type,
                    "error": inc.error[:320],
                    "last_seen_at": inc.last_seen_at,
                }
                for inc in signals.incidents[:clamped]
            ],
            "executions": [
                {
                    "execution_id": ex.execution_id,
                    "job_id": ex.job_id,
                    "status": ex.status,
                    "source": ex.source,
                    "started_at": ex.started_at,
                    "ended_at": ex.ended_at,
                    "error": ex.error[:240],
                }
                for ex in signals.executions[:clamped]
            ],
            "suggestions": [
                {
                    "id": sug.id,
                    "title": sug.title,
                    "description": sug.description[:300],
                    "source": sug.source,
                    "created_at": sug.created_at,
                }
                for sug in signals.suggestions[:10]
            ],
            "conduit_events": [
                {
                    "id": ev.id,
                    "device": ev.device,
                    "kind": ev.kind,
                    "source": ev.source,
                    "title": ev.title,
                    "text": ev.text[:280],
                    "at_utc": ev.at_utc,
                }
                for ev in signals.conduit_events[:clamped]
            ],
        },
        "inbox": {
            "unread_count": inbox.unread_count,
            "read_only_fallback": inbox.read_only_fallback,
            "items": [
                {
                    "id": item.id,
                    "session_id": item.session_id,
                    "job_id": item.job_id,
                    "job_name": item.job_name,
                    "delivered_at": item.delivered_at,
                    "preview": item.preview[:280],
                    "unread": item.unread,
                    "running": item.running,
                    "continued": item.continued,
                }
                for item in inbox.items[:clamped]
            ],
        },
        "artifacts": [
            {
                "id": art.id,
                "kind": art.kind,
                "title": art.title,
                "source": art.source,
                "created_at": art.created_at,
                "content_type": art.content_type,
                "size_bytes": art.size_bytes,
                "oversized": art.oversized,
                "preview_text": art.preview_text[:400],
                "session_id": art.session_id,
                "task_id": art.task_id,
            }
            for art in artifacts.items[:clamped]
        ],
        "source_states": [
            work_board_state,
            _source_state_dict(inbox.source_state),
            *(_source_state_dict(st) for st in signals.source_states),
            *(_source_state_dict(st) for st in artifacts.source_states),
        ],
    }
