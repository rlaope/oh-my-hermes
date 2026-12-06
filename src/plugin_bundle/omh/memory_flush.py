"""Save the turns Hermes has not reviewed yet, before a session boundary drops them.

Hermes reviews memory every ``memory.nudge_interval`` user turns. On ``/new``,
a reset or a gateway idle/LRU release it only calls the provider's
``on_session_end`` -- no model turn -- so whatever was said since the last
review is never looked at. This module's ``post_llm_call`` hook forks the
session once per review window (``ctx.fork_session``, capability
``llm.session_fork``) with a short prompt that saves lasting facts through
``omh_memory`` (action ``capture``) and otherwise answers ``NO_REPLY``.

The gate (`flush_due`) is pure. The hook adds three things around it:

- The per-session window (`_WINDOWS`, memory only, no disk): after a fork
  starts at ``user_turns_since_memory_review == N``, no further fork until that
  counter drops below ``N`` (Hermes ran its own review and reset it). A fork
  that did not start (``None`` or an exception) leaves the window open.
- Token sharing: ``side_question_token`` backs ONE side request per turn,
  shared by every plugin, and the first redeemer spends it. OMH itself spends
  it nowhere else. When the person's message asks for Jev, the flush stands
  down so a Jev-class plugin's ``post_llm_call`` (see `jev_sidekick`) keeps
  the token; when another plugin already spent it, Hermes returns ``None`` and
  the flush is a no-op.
- The profile switch ``plugins.entries.omh.settings.memory_flush``: ``auto``
  (default) or ``off``, read fresh on each call like `memory_recall_settings`.

The hook never waits on the fork handle and never logs user text.
"""

from __future__ import annotations

import logging
import math
import threading
from collections import OrderedDict
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from . import runtime_paths
from .jev_consent import MESSAGING_ATTENDED_PLATFORMS, message_requests_jev
from .local_runtime import local_flush_deferred
from .memory_recall_settings import _read_setting

_LOG = logging.getLogger(__name__)

MEMORY_FLUSH_SETTING = "memory_flush"
MEMORY_FLUSH_MODES = ("auto", "on", "off")
DEFAULT_MEMORY_FLUSH_MODE = "auto"

FLUSH_TOOLS = ("omh_memory",)
FLUSH_MAX_ITERATIONS = 4
MIN_UNREVIEWED_TURNS = 2
CONTEXT_RATIO_TRIGGER = 0.8
# Platforms where the gateway can release an idle session at any moment, so
# every window is at risk; a console session is at risk only near compression.
GATEWAY_PLATFORMS = MESSAGING_ATTENDED_PLATFORMS
_MAX_TRACKED_SESSIONS = 256

FLUSH_PROMPT = (
    "Background memory check before this session may end. Look only at the turns since the last "
    "memory review. If they hold a lasting fact, decision or preference worth keeping across "
    "sessions, save each one with the omh_memory tool, action=capture, one short summary per "
    "call. Do not re-save anything already shown in the recalled memory block, and do not save "
    "transient task state, secrets or credentials. If nothing qualifies, reply exactly NO_REPLY "
    "and call no tool."
)

_WINDOWS: OrderedDict[str, int] = OrderedDict()
_WINDOWS_LOCK = threading.Lock()
_LOGGED: set[str] = set()


def flush_due(
    review_signals: Mapping[str, Any] | None,
    state: Mapping[str, Any] | None,
    *,
    platform: str,
    context_ratio: float | None,
) -> tuple[bool, str]:
    """``(due, reason)`` for one finished turn; no side effects.

    ``state`` is this session's window, ``{"flushed_at": N}`` after a fork
    started at ``N`` unreviewed turns, or ``None``. ``context_ratio`` is the
    context fill relative to the compression threshold, ``None`` when unread.
    """
    if not isinstance(review_signals, Mapping):
        return False, "no_review_signals"
    if review_signals.get("memory_review_due"):
        return False, "hermes_review_due"
    if not review_signals.get("background_review_enabled"):
        return False, "background_review_disabled"
    turns = _int(review_signals.get("user_turns_since_memory_review"))
    if turns < MIN_UNREVIEWED_TURNS:
        return False, "too_few_turns"
    flushed_at = _int((state or {}).get("flushed_at"), default=-1)
    if flushed_at >= 0 and turns >= flushed_at:
        return False, "window_already_flushed"
    if str(platform or "").strip().casefold() in GATEWAY_PLATFORMS:
        return True, "gateway_platform"
    if context_ratio is not None and context_ratio >= CONTEXT_RATIO_TRIGGER:
        return True, "context_near_compression"
    return False, "no_boundary_risk"


def configured_flush_mode(hermes_home: str | Path | None) -> str:
    """``auto`` or ``off`` for this profile; an unknown value keeps ``auto``."""
    return str(_read_setting(hermes_home, MEMORY_FLUSH_SETTING, MEMORY_FLUSH_MODES, DEFAULT_MEMORY_FLUSH_MODE)["value"])


_CONTEXT_RATIO_KEYS = ("context_ratio", "context_usage_ratio", "context_fill_ratio")
_CONTEXT_PERCENT_KEYS = ("context_percent",)
_CONTEXT_TOKEN_PAIRS = (
    ("context_tokens", "max_context_tokens"),
    ("prompt_tokens", "context_window"),
    ("context_tokens", "context_window"),
    ("prompt_tokens", "max_context_tokens"),
)
_MAX_CONTEXT_RATIO = 1.5


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return numeric if math.isfinite(numeric) else None


def _extract_context_ratio(review_signals: Mapping[str, Any] | None, kwargs: Mapping[str, Any] | None) -> float | None:
    """Read context fill ratio from hook kwargs or ``review_signals``, or None when absent/invalid."""
    sources: tuple[Mapping[str, Any], ...] = tuple(
        source for source in (kwargs, review_signals) if isinstance(source, Mapping)
    )
    if not sources:
        return None
    for key in _CONTEXT_RATIO_KEYS:
        for source in sources:
            if key not in source:
                continue
            value = _finite_number(source.get(key))
            if value is not None and 0.0 <= value <= _MAX_CONTEXT_RATIO:
                return value
    for key in _CONTEXT_PERCENT_KEYS:
        for source in sources:
            if key not in source:
                continue
            value = _finite_number(source.get(key))
            if value is not None and 0.0 <= value <= 100.0:
                return value / 100.0
    for used_key, limit_key in _CONTEXT_TOKEN_PAIRS:
        used = None
        limit = None
        for source in sources:
            if used is None and used_key in source:
                used = _finite_number(source.get(used_key))
            if limit is None and limit_key in source:
                limit = _finite_number(source.get(limit_key))
        if used is not None and limit is not None and used >= 0.0 and limit > 0.0:
            ratio = used / limit
            if math.isfinite(ratio):
                return min(ratio, _MAX_CONTEXT_RATIO)
    return None


def post_llm_call(
    ctx: Any,
    session_id: Any = None,
    user_message: Any = None,
    platform: Any = None,
    side_question_token: Any = None,
    review_signals: Any = None,
    **kwargs: Any,
) -> None:
    """Fork the session once per window to save unreviewed turns; every failure is a no-op."""
    if not isinstance(review_signals, Mapping):
        return
    key = str(session_id or "")
    turns = _int(review_signals.get("user_turns_since_memory_review"))
    # Read the window before the token check: a turn without a token (another
    # plugin's, or Hermes' own review turn) still carries the counter reset
    # that re-arms the window, and skipping it would leave the session flushed.
    state = _window(key, turns)
    if not side_question_token:
        return
    platform_id = str(platform or "").strip().casefold()
    context_ratio = _extract_context_ratio(review_signals, kwargs)
    due, _reason = flush_due(review_signals, state, platform=platform_id, context_ratio=context_ratio)
    if not due:
        return
    if message_requests_jev(user_message, messaging=platform_id in MESSAGING_ATTENDED_PLATFORMS):
        # The person asked for Jev this turn: leave the one shared token to it.
        return
    try:
        home = _hermes_home()
    except ValueError:  # RuntimeBindingError / UnattributableSessionError
        _log_once("home", "omh memory flush skipped: profile home unresolved")
        return
    flush_mode = configured_flush_mode(home)
    if flush_mode == "off":
        return
    if flush_mode == "auto" and local_flush_deferred(
        home,
        model=kwargs.get("model"),
        provider=kwargs.get("provider"),
        base_url=kwargs.get("base_url"),
    ):
        # Single-slot local servers (Ollama/llama.cpp/MLX) stall or evict the
        # active session's KV prefix cache if a background fork runs mid-turn.
        _log_once("local_single_slot", "omh memory flush deferred on single-slot local runtime")
        return
    fork = getattr(ctx, "fork_session", None)
    if not callable(fork):
        _log_once("no_fork", "omh memory flush skipped: host has no fork_session")
        return
    try:
        handle = fork(side_question_token, FLUSH_PROMPT, tools=list(FLUSH_TOOLS), max_iterations=FLUSH_MAX_ITERATIONS)
    except Exception as exc:  # health: allow BLE001 -- an optional, experimental host call; any failure means "no fork"
        _log_once("raised", "omh memory flush fork raised %s; no fork", type(exc).__name__)
        return
    if handle is None:
        _log_once("refused", "omh memory flush fork refused by host (no grant, spent token or tool not allowed)")
        return
    _remember_flush(key, turns)


def reset_windows() -> None:
    """Forget every session's window (tests, and a plugin reload)."""
    with _WINDOWS_LOCK:
        _WINDOWS.clear()
    _LOGGED.clear()


def _hermes_home() -> Path:
    return runtime_paths.default_hermes_home()


def _window(key: str, turns: int) -> dict[str, int] | None:
    """This session's window; a counter that dropped below the last flush re-arms it."""
    with _WINDOWS_LOCK:
        flushed_at = _WINDOWS.get(key)
        if flushed_at is None:
            return None
        if turns < flushed_at:
            del _WINDOWS[key]
            return None
        return {"flushed_at": flushed_at}


def _remember_flush(key: str, turns: int) -> None:
    with _WINDOWS_LOCK:
        _WINDOWS.pop(key, None)
        _WINDOWS[key] = turns
        while len(_WINDOWS) > _MAX_TRACKED_SESSIONS:
            _WINDOWS.popitem(last=False)


def _log_once(kind: str, message: str, *args: object) -> None:
    if kind in _LOGGED:
        return
    _LOGGED.add(kind)
    _LOG.debug(message, *args)


def _int(value: Any, *, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    return default
