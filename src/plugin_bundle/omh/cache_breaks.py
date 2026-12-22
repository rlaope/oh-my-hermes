"""Observe consecutive LLM API requests per session and record bounded interactive cache breaks.

Standalone stdlib-only module inside the plugin bundle (no ``omh.*`` imports, no
network or subprocess calls, fail-open on every hook).

Hermes fires:
- ``pre_api_request`` with ``session_id``, ``platform``, ``model``, ``provider``,
  ``system_prompt``, ``tool_count``, ``request``, ``started_at``, ``api_request_id``;
- ``post_api_request`` with normalized ``usage`` (``input_tokens``,
  ``cache_read_tokens``, ``cache_write_tokens``, ``cache_write_by_ttl``),
  ``session_id``, ``platform``, ``model``, ``provider``, ``started_at``, ``ended_at``;
- ``post_compaction`` with ``session_id``, ``old_session_id``, ``kind``, ``reason``;
- ``on_session_finalize`` / ``on_session_reset`` with ``session_id``.

When a human-paced session's ``cache_read_tokens`` drops sharply against its
previous warm request, this module appends one bounded, metadata-only JSONL row
to ``<omh_home>/runtime/cache_breaks/breaks.jsonl``. Only hashes, counts,
timestamps, model/provider labels, and cause names are stored — never prompt
text, message content, or tool arguments (#4098).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from . import runtime_paths

CACHE_BREAK_SCHEMA_VERSION: Final = "omh_cache_break/v1"
STORE_DIRNAME: Final = "cache_breaks"
EVENTS_FILENAME: Final = "breaks.jsonl"

# Reuse Hermes' `CACHE_BREAK_CAUSES` names (`hermes_cli/observability/shared_metrics_contract.py`),
# plus `unknown` when none of the locally observable signals changed.
EXPECTED_CAUSES: Final[frozenset[str]] = frozenset({"compression", "cache_expired"})
AVOIDABLE_CAUSES: Final[frozenset[str]] = frozenset(
    {"model_switch", "system_prompt_rebuild", "toolset_change", "unknown"}
)
ALL_CAUSES: Final[frozenset[str]] = EXPECTED_CAUSES | AVOIDABLE_CAUSES

# Keep aligned with `src/maintenance/cache_report.py` (`agent/prompt_caching.py`).
MACHINE_PACED_SOURCES: Final[frozenset[str]] = frozenset(
    {
        "subagent", "cron", "oneshot", "webhook", "kanban", "api", "api_server", "tool", "batch",
        "curator", "a2a", "msgraph_webhook", "gateway_hygiene",
    }
)

_TTL_SECONDS: Final[Mapping[str, float]] = {
    "5m": 300.0,
    "30m": 1800.0,
    "1h": 3600.0,
    "12h": 43200.0,
}
DEFAULT_CACHE_TTL_SECONDS: Final = 300.0
MIN_WARM_CACHE_TOKENS: Final = 100
SHARP_DROP_RATIO: Final = 0.5

_MAX_SESSIONS: Final = 128
_MAX_LOG_BYTES: Final = 512 * 1024
_TRIM_KEEP_LINES: Final = 800

_LOCK = threading.Lock()
_SESSIONS: OrderedDict[str, dict[str, Any]] = OrderedDict()


def events_path(omh_home: str | Path) -> Path:
    """Path to the bounded interactive cache-break JSONL log for ``omh_home``."""
    return Path(omh_home).expanduser() / "runtime" / STORE_DIRNAME / EVENTS_FILENAME


def reset_state() -> None:
    """Drop all in-memory per-session observation state (used on plugin unload and tests)."""
    with _LOCK:
        _SESSIONS.clear()


def forget_session(**kwargs: Any) -> None:
    """``on_session_finalize`` / ``on_session_reset``: drop one session's in-memory state."""
    sid = str(kwargs.get("session_id") or "").strip()
    if not sid:
        return
    with _LOCK:
        _SESSIONS.pop(sid, None)


def _session_slot(session_id: str) -> dict[str, Any]:
    slot = _SESSIONS.get(session_id)
    if slot is None:
        slot = {
            "prompt_ref": None,
            "prompt_len": -1,
            "prompt_hash": None,
            "tools_ref": None,
            "tools_len": -1,
            "tools_hash": None,
            "pending": None,
            "last": None,
            "compacted": False,
        }
        _SESSIONS[session_id] = slot
    else:
        _SESSIONS.move_to_end(session_id)
    while len(_SESSIONS) > _MAX_SESSIONS:
        _SESSIONS.popitem(last=False)
    return slot


def _clean_str(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _int_or_none(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return int(value)
    return None


def _float_or_none(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)) and math.isfinite(value):
        return float(value)
    return None


def _hash_system_prompt(slot: dict[str, Any], prompt: object) -> str | None:
    """Full SHA-256 hex matching Hermes' ``system_prompts.hash``, skipped when identity+length match."""
    if not isinstance(prompt, str) or not prompt:
        return None
    if prompt is slot["prompt_ref"] and len(prompt) == slot["prompt_len"] and slot["prompt_hash"]:
        return str(slot["prompt_hash"])
    digest = hashlib.sha256(prompt.encode("utf-8", errors="surrogatepass")).hexdigest()
    slot["prompt_ref"] = prompt
    slot["prompt_len"] = len(prompt)
    slot["prompt_hash"] = digest
    return digest


def _extract_tools_sequence(kwargs: Mapping[str, Any]) -> Any:
    for key in ("tools", "tool_names"):
        candidate = kwargs.get(key)
        if isinstance(candidate, (list, tuple)):
            return candidate
    request = kwargs.get("request")
    if isinstance(request, Mapping):
        body = request.get("body")
        if isinstance(body, Mapping) and isinstance(body.get("tools"), (list, tuple)):
            return body["tools"]
        if isinstance(request.get("tools"), (list, tuple)):
            return request["tools"]
    return None


def _tool_name(item: object) -> str:
    if isinstance(item, str):
        return item
    if isinstance(item, Mapping):
        fn = item.get("function")
        if isinstance(fn, Mapping) and isinstance(fn.get("name"), str):
            return fn["name"]
        if isinstance(item.get("name"), str):
            return item["name"]
    return ""


def _hash_tools(slot: dict[str, Any], tools: Any) -> tuple[str | None, int | None]:
    if not isinstance(tools, (list, tuple)):
        return None, None
    count = len(tools)
    if tools is slot["tools_ref"] and count == slot["tools_len"] and slot["tools_hash"] is not None:
        return str(slot["tools_hash"]), count
    names = [_tool_name(item) for item in tools]
    digest = hashlib.sha256("\0".join(names).encode("utf-8", errors="surrogatepass")).hexdigest()[:16]
    slot["tools_ref"] = tools
    slot["tools_len"] = count
    slot["tools_hash"] = digest
    return digest, count


def _ttl_from_usage(usage: Mapping[str, Any]) -> float | None:
    tiers = usage.get("cache_write_by_ttl")
    if not isinstance(tiers, (list, tuple)):
        return None
    found: list[float] = []
    for entry in tiers:
        if isinstance(entry, (list, tuple)) and len(entry) == 2:
            tier = str(entry[0] or "").strip().lower()
            tokens = _int_or_none(entry[1]) or 0
            if tokens > 0 and tier in _TTL_SECONDS:
                found.append(_TTL_SECONDS[tier])
    return min(found) if found else None


def _resolve_omh_home(explicit: object) -> Path | None:
    try:
        return Path(runtime_paths.plugin_home(explicit))
    except (runtime_paths.RuntimeBindingError, OSError, RuntimeError):
        return None


def _usage_mapping(kwargs: Mapping[str, Any]) -> Mapping[str, Any] | None:
    usage = kwargs.get("usage")
    if isinstance(usage, Mapping):
        return usage
    response = kwargs.get("response")
    if isinstance(response, Mapping) and isinstance(response.get("usage"), Mapping):
        return response["usage"]
    return None


def observe_pre_api_request(**kwargs: object) -> None:
    """``pre_api_request`` observer: capture request metadata without retaining prompt/tool text."""
    try:
        session_id = _clean_str(kwargs.get("session_id"))
        if not session_id:
            return
        platform = _clean_str(kwargs.get("platform")).lower()
        if platform in MACHINE_PACED_SOURCES:
            return
        started_at = _float_or_none(kwargs.get("started_at"))
        if started_at is None:
            started_at = time.time()
        model = _clean_str(kwargs.get("model"))
        provider = _clean_str(kwargs.get("provider"))
        request_id = _clean_str(kwargs.get("api_request_id"))
        explicit_count = _int_or_none(kwargs.get("tool_count"))
        tools_seq = _extract_tools_sequence(kwargs)
        with _LOCK:
            slot = _session_slot(session_id)
            prompt_hash = _hash_system_prompt(slot, kwargs.get("system_prompt"))
            tools_hash, seq_count = _hash_tools(slot, tools_seq)
            tool_count = explicit_count if explicit_count is not None else seq_count
            slot["pending"] = {
                "api_request_id": request_id,
                "platform": platform,
                "model": model,
                "provider": provider,
                "system_prompt_hash": prompt_hash,
                "tool_list_hash": tools_hash,
                "tool_count": tool_count,
                "started_at": started_at,
                "omh_home": kwargs.get("omh_home"),
            }
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return


def observe_post_compaction(**kwargs: object) -> None:
    """``post_compaction`` observer: mark that the session compacted before its next request."""
    try:
        session_id = _clean_str(kwargs.get("session_id"))
        old_session_id = _clean_str(kwargs.get("old_session_id"))
        if not session_id and not old_session_id:
            return
        with _LOCK:
            target_id = session_id or old_session_id
            slot = _session_slot(target_id)
            if old_session_id and old_session_id != target_id:
                old_slot = _SESSIONS.get(old_session_id)
                if old_slot is not None and slot["last"] is None and old_slot.get("last") is not None:
                    slot["last"] = dict(old_slot["last"])
            slot["compacted"] = True
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return


def _classify_cause(
    *,
    prev: Mapping[str, Any],
    curr_model: str,
    curr_provider: str,
    curr_prompt_hash: str | None,
    curr_tool_hash: str | None,
    curr_tool_count: int | None,
    compacted: bool,
    idle_seconds: float,
    ttl_seconds: float,
) -> str:
    if compacted:
        return "compression"
    prev_model = str(prev.get("model") or "")
    prev_provider = str(prev.get("provider") or "")
    if (curr_model and prev_model and curr_model != prev_model) or (
        curr_provider and prev_provider and curr_provider != prev_provider
    ):
        return "model_switch"
    prev_prompt_hash = prev.get("system_prompt_hash")
    if curr_prompt_hash and prev_prompt_hash and curr_prompt_hash != prev_prompt_hash:
        return "system_prompt_rebuild"
    prev_tool_hash = prev.get("tool_list_hash")
    prev_tool_count = prev.get("tool_count")
    if curr_tool_hash and prev_tool_hash:
        if curr_tool_hash != prev_tool_hash:
            return "toolset_change"
    elif curr_tool_count is not None and prev_tool_count is not None and curr_tool_count != prev_tool_count:
        return "toolset_change"
    if idle_seconds >= ttl_seconds:
        return "cache_expired"
    return "unknown"


def _append_event(omh_home: Path, record: Mapping[str, Any]) -> None:
    path = events_path(omh_home)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line)
    try:
        size = path.stat().st_size
    except OSError:
        return
    if size <= _MAX_LOG_BYTES:
        return
    # Trim atomically to the newest lines so storage stays strictly bounded.
    raw_lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    kept = "\n".join(raw_lines[-_TRIM_KEEP_LINES:]) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".cache-breaks-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp_handle:
            tmp_handle.write(kept)
        os.replace(tmp_name, path)
    except OSError:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass


def observe_post_api_request(**kwargs: object) -> None:
    """``post_api_request`` observer: detect sharp cache-read drops and persist one bounded row."""
    try:
        session_id = _clean_str(kwargs.get("session_id"))
        if not session_id:
            return
        usage = _usage_mapping(kwargs)
        if usage is None:
            return
        curr_input = max(0, _int_or_none(usage.get("input_tokens")) or 0)
        curr_read = max(0, _int_or_none(usage.get("cache_read_tokens")) or 0)
        curr_write = max(0, _int_or_none(usage.get("cache_write_tokens")) or 0)
        now = time.time()
        curr_started = _float_or_none(kwargs.get("started_at"))
        curr_ended = _float_or_none(kwargs.get("ended_at"))
        req_id = _clean_str(kwargs.get("api_request_id"))
        record_to_write: dict[str, Any] | None = None
        omh_home_hint: object = kwargs.get("omh_home")

        with _LOCK:
            slot = _session_slot(session_id)
            pending = slot.get("pending")
            if isinstance(pending, Mapping):
                p_req_id = str(pending.get("api_request_id") or "")
                if req_id and p_req_id and req_id != p_req_id:
                    pending = None
            else:
                pending = None
            slot["pending"] = None

            platform = _clean_str(kwargs.get("platform")).lower() or str((pending or {}).get("platform") or "")
            if platform in MACHINE_PACED_SOURCES:
                return
            if omh_home_hint is None and pending is not None:
                omh_home_hint = pending.get("omh_home")

            curr_model = (
                _clean_str(kwargs.get("model"))
                or str((pending or {}).get("model") or "")
                or _clean_str(kwargs.get("response_model"))
            )
            curr_provider = _clean_str(kwargs.get("provider")) or str((pending or {}).get("provider") or "")
            curr_prompt_hash = (pending or {}).get("system_prompt_hash")
            curr_tool_hash = (pending or {}).get("tool_list_hash")
            curr_tool_count = (pending or {}).get("tool_count")
            if curr_started is None:
                curr_started = _float_or_none((pending or {}).get("started_at")) or now
            if curr_ended is None:
                curr_ended = curr_started

            prev = slot.get("last")
            compacted = bool(slot.get("compacted"))
            slot["compacted"] = False

            if isinstance(prev, Mapping):
                prev_warm = int(prev.get("warm_tokens") or 0)
                prev_ended = float(prev.get("ended_at") or curr_started)
                idle_seconds = max(0.0, curr_started - prev_ended)
                ttl_seconds = float(prev.get("ttl_seconds") or DEFAULT_CACHE_TTL_SECONDS)
                if prev_warm >= MIN_WARM_CACHE_TOKENS and curr_read < prev_warm * SHARP_DROP_RATIO:
                    cause = _classify_cause(
                        prev=prev,
                        curr_model=curr_model,
                        curr_provider=curr_provider,
                        curr_prompt_hash=curr_prompt_hash,
                        curr_tool_hash=curr_tool_hash,
                        curr_tool_count=curr_tool_count,
                        compacted=compacted,
                        idle_seconds=idle_seconds,
                        ttl_seconds=ttl_seconds,
                    )
                    resent = curr_input + curr_write
                    if resent <= 0:
                        resent = max(0, prev_warm - curr_read)
                    record_to_write = {
                        "schema_version": CACHE_BREAK_SCHEMA_VERSION,
                        "ts": round(curr_ended, 3),
                        "session_id": session_id,
                        "source": platform or "local",
                        "model": curr_model or "?",
                        "provider": curr_provider,
                        "prev_model": str(prev.get("model") or ""),
                        "prev_provider": str(prev.get("provider") or ""),
                        "cause": cause,
                        "expected": cause in EXPECTED_CAUSES,
                        "idle_seconds": round(idle_seconds, 1),
                        "prev_cache_read_tokens": prev_warm,
                        "cache_read_tokens": curr_read,
                        "cache_write_tokens": curr_write,
                        "input_tokens": curr_input,
                        "resent_tokens": resent,
                        "from_prompt_hash": str(prev.get("system_prompt_hash") or ""),
                        "to_prompt_hash": str(curr_prompt_hash or ""),
                        "prev_tool_count": prev.get("tool_count"),
                        "tool_count": curr_tool_count,
                    }

            reported_ttl = _ttl_from_usage(usage)
            prev_ttl = prev.get("ttl_seconds") if isinstance(prev, Mapping) else None
            slot["last"] = {
                "platform": platform,
                "model": curr_model,
                "provider": curr_provider,
                "system_prompt_hash": curr_prompt_hash if curr_prompt_hash is not None else (
                    prev.get("system_prompt_hash") if isinstance(prev, Mapping) else None
                ),
                "tool_list_hash": curr_tool_hash if curr_tool_hash is not None else (
                    prev.get("tool_list_hash") if isinstance(prev, Mapping) else None
                ),
                "tool_count": curr_tool_count if curr_tool_count is not None else (
                    prev.get("tool_count") if isinstance(prev, Mapping) else None
                ),
                "ended_at": curr_ended,
                "cache_read_tokens": curr_read,
                "cache_write_tokens": curr_write,
                "warm_tokens": max(curr_read, curr_write),
                "ttl_seconds": reported_ttl or prev_ttl or DEFAULT_CACHE_TTL_SECONDS,
            }

        if record_to_write is not None:
            omh_home = _resolve_omh_home(omh_home_hint)
            if omh_home is not None:
                _append_event(omh_home, record_to_write)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return
