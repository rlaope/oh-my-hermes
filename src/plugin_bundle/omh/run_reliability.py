"""Bounded recovery guidance over native host observations, never a retry engine.

No model/provider special cases. A host-aborted request cannot be resumed by
an observer hook: its metadata receipt informs the next user-started turn.
OMH_RUN_BUDGET_SECONDS is an explicit per-turn wall-time budget, not a timeout.
Recovery defaults to bounded memory; OMH_RUN_RECOVERY_PERSIST=1 opts into
private metadata-only restart receipts on platforms supporting safe dir-fd I/O.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from contextlib import contextmanager
import hashlib
import json
import math
import os
import secrets
import stat
from pathlib import Path
from threading import RLock
import time

from . import runtime_paths

_MAX_SESSIONS = 128
_LOCK = RLock()
_STATES: OrderedDict[str, "_State"] = OrderedDict()
_RECOVERY: OrderedDict[str, str] = OrderedDict()
_NOTES = {
    "repetition": "Repeated output was observed. Inspect the current files and last tool result, then take a different, smaller action; do not replay completed commands.",
    "empty": "The model returned no usable content or tool call. Resume from observed files and results with one concrete next action; do not treat the empty response as completion.",
    "length": "The response reached its output limit. Use a smaller edit or focused tool call, avoid restating the plan, and validate the minimal change before expanding scope.",
    "no_progress": "The same tool, arguments and result recurred without observed progress. Stop that unchanged action; inspect the blocker and change the approach or report the concrete blocker.",
    "interrupted": "The prior request has no observed completion. Inspect existing files and recorded tool results before continuing; preserve completed work and do not assume the failed request made changes.",
}


@dataclass
class _State:
    model: str
    turn: str
    started: float
    budget: float | None
    receipt: Path | None
    key: str = ""
    repeat_limit: int = 3
    pending: list[str] = field(default_factory=list)
    emitted: set[str] = field(default_factory=set)
    response_digest: str = ""
    response_repeats: int = 0
    tool_digest: str = ""
    tool_repeats: int = 0


def _digest(value: object) -> str:
    remaining = 65536

    def bounded(item: object, depth: int = 0) -> object:
        nonlocal remaining
        remaining -= len(item) if isinstance(item, str) else 1
        if remaining < 0:
            raise ValueError("oversized observation")
        if depth > 5:
            raise ValueError("deep observation")
        if item is None or type(item) in (bool, int, float):
            return item
        if isinstance(item, str) and len(item) <= 16384:
            return item
        if isinstance(item, (list, tuple)) and len(item) <= 32:
            return [bounded(v, depth + 1) for v in item]
        if isinstance(item, dict) and len(item) <= 32 and all(isinstance(k, str) and len(k) <= 256 for k in item):
            return {k: bounded(v, depth + 1) for k, v in item.items()}
        raise ValueError("oversized or unsupported observation")
    try:
        raw = json.dumps(bounded(value), sort_keys=True)
    except (ValueError, TypeError):
        return ""
    return hashlib.sha256(raw.encode()).hexdigest() if len(raw) <= 65536 else ""


@contextmanager
def _store(path: Path):
    """Descriptor-relative store; unsupported platforms remain memory-only."""
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        raise OSError("safe receipt store unavailable")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    fd = os.open(path.anchor, flags)
    try:
        for part in path.parent.parts[1:]:
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                os.mkdir(part, 0o700, dir_fd=fd)
                child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _clear(state: _State) -> None:
    _RECOVERY.pop(state.key, None)
    if state.receipt is not None:
        try:
            with _store(state.receipt) as fd:
                os.unlink(state.receipt.name, dir_fd=fd)
        except OSError:
            pass


def _budget() -> float | None:
    try:
        value = float(os.environ.get("OMH_RUN_BUDGET_SECONDS", ""))
    except ValueError:
        return None
    return value if math.isfinite(value) and 1 <= value <= 604800 else None


def _receipt(session: str, model: str, home: object) -> Path | None:
    if os.environ.get("OMH_RUN_RECOVERY_PERSIST") != "1":
        return None
    try:
        root = runtime_paths.plugin_home(home)
    except (runtime_paths.RuntimeBindingError, OSError, RuntimeError):
        return None
    return root / "runtime" / "run_reliability" / (_digest([session, model]) + ".json")


def _save(state: _State, reason: str) -> None:
    _RECOVERY[state.key] = reason
    _RECOVERY.move_to_end(state.key)
    while len(_RECOVERY) > _MAX_SESSIONS:
        _RECOVERY.popitem(last=False)
    path = state.receipt
    if path is None:
        return
    try:
        with _store(path) as fd:
            temporary = ".receipt-" + secrets.token_hex(16)
            out = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            try:
                with os.fdopen(out, "w") as stream:
                    json.dump({"schema": "omh_run_reliability/v1", "reason": reason, "at": time.time()}, stream)
                os.replace(temporary, path.name, src_dir_fd=fd, dst_dir_fd=fd)
            finally:
                try:
                    os.unlink(temporary, dir_fd=fd)
                except FileNotFoundError:
                    pass
    except OSError:
        pass  # Guidance remains available in memory when persistence is unavailable.


def _queue(state: _State, reason: str) -> None:
    if reason not in state.pending and reason not in state.emitted:
        state.pending.append(reason)
        _save(state, reason)


def end_tracking(session_id: str) -> None:
    """Do not let an inactive or opted-out turn consume a prior turn's feedback."""
    with _LOCK:
        _STATES.pop(session_id, None)


def begin_turn(session_id: object = "", model: object = "", turn_id: object = "", omh_home: object = None, **_: object) -> str:
    """Call once at native pre_llm_call, not once per API request."""
    session = str(session_id or "")
    if not session or len(session) > 1024 or len(str(model or "")) > 1024:
        return ""
    with _LOCK:
        state = _State(str(model or ""), str(turn_id or ""), time.monotonic(), _budget(), _receipt(session, str(model or ""), omh_home))
        _STATES[session] = state
        _STATES.move_to_end(session)
        while len(_STATES) > _MAX_SESSIONS:
            _STATES.popitem(last=False)
        state.key = _digest([session, state.model])
        notes = []
        recovered = _RECOVERY.pop(state.key, "")
        path = state.receipt
        if path is not None:
            try:
                with _store(path) as fd:
                    source = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                    try:
                        info = os.fstat(source)
                        if stat.S_ISREG(info.st_mode) and info.st_size <= 1024 and info.st_nlink == 1:
                            record = json.loads(os.read(source, 1025))
                            if isinstance(record, dict) and record.get("schema") == "omh_run_reliability/v1" and record.get("reason") in _NOTES:
                                age = time.time() - float(record.get("at", 0))
                                if 0 <= age <= 86400:
                                    recovered = record["reason"]
                    finally:
                        os.close(source)
            except (OSError, ValueError, TypeError, OverflowError, RecursionError):
                pass
        _clear(state)
        if recovered:
            state.repeat_limit = 2
            notes.append("Previous interrupted/degraded turn: " + _NOTES[recovered] + " Use one small action at a time and inspect its result before the next; unchanged-action feedback now triggers after two repeats for this turn.")
        if state.budget is not None:
            notes.append(f"Configured turn budget: {state.budget:g} seconds. First complete the minimum useful change, reserve the last 25% for focused validation and a truthful handoff, and avoid optional exploration until that passes.")
        return "\n".join(notes)


def _state(session_id: object, model: object = "", turn_id: object = "") -> _State | None:
    state = _STATES.get(str(session_id or ""))
    if state is None:
        return None
    if model and state.model and str(model) != state.model:
        return None
    if turn_id and state.turn and str(turn_id) != state.turn:
        return None
    if model:
        if not state.model and state.receipt is not None:
            state.receipt = state.receipt.with_name(_digest([str(session_id or ""), str(model)]) + ".json")
        state.model = str(model)
        state.key = _digest([str(session_id or ""), state.model])
    if turn_id:
        state.turn = str(turn_id)
    return state


def observe_request(session_id: object = "", model: object = "", turn_id: object = "", **_: object) -> None:
    """Bind identifiers and checkpoint in-flight requests, including host hard stops."""
    with _LOCK:
        state = _state(session_id, model, turn_id)
        if state is not None:
            _save(state, "interrupted")


def observe_response(session_id: object = "", model: object = "", turn_id: object = "", response: object = None, finish_reason: object = "", **_: object) -> None:
    with _LOCK:
        state = _state(session_id, model, turn_id)
        if state is None or not isinstance(response, dict):
            return
        message = response.get("assistant_message")
        if not isinstance(message, dict):
            return
        _clear(state)
        content = message.get("content")
        calls = message.get("tool_calls")
        reason = finish_reason or response.get("finish_reason")
        if reason in ("length", "max_tokens", "max_output_tokens"):
            _queue(state, "length")
        elif not content and not calls:
            _queue(state, "empty")
        if content and not calls:
            digest = _digest(content)
            state.response_repeats = state.response_repeats + 1 if digest == state.response_digest else 1
            state.response_digest = digest
            if digest and state.response_repeats >= state.repeat_limit:
                _queue(state, "repetition")


def observe_error(session_id: object = "", model: object = "", turn_id: object = "", error: object = None, reason: object = "", **_: object) -> None:
    with _LOCK:
        state = _state(session_id, model, turn_id)
        if state is None:
            return
        text = (str(error) + " " + str(reason)).lower()
        category = "repetition" if "repetition" in text else "length" if "max_tokens" in text or "output limit" in text else "empty" if "empty" in text else "interrupted"
        _queue(state, category)


def pending_feedback(session_id: object = "", model: object = "", turn_id: object = "", **_: object) -> str:
    """Consume at most three distinct repair notes per turn; normal runs stay quiet."""
    with _LOCK:
        state = _state(session_id, model, turn_id)
        if state is None:
            return ""
        notes = []
        if state.budget is not None:
            remaining = max(0.0, state.budget - (time.monotonic() - state.started))
            phase = "expired" if remaining <= 0 else "validation" if remaining <= state.budget * .25 else ""
            if phase and phase not in state.emitted:
                state.emitted.add(phase)
                notes.append(f"Configured budget remaining: {remaining:.0f} seconds. " + ("Stop optional work and report observed changes, validation and remaining blockers." if phase == "expired" else "Finish the minimum change now and run focused validation; defer optional scope."))
        while state.pending and len(state.emitted - {"validation", "expired"}) < 3:
            reason = state.pending.pop(0)
            state.emitted.add(reason)
            notes.append(_NOTES[reason])
            _clear(state)
        return "\n".join(notes)


def tool_feedback(session_id: object = "", model: object = "", turn_id: object = "", tool_name: object = "", arguments: object = None, result: object = None, **kwargs: object) -> str:
    """Append to native post-tool result; equality includes output, so polling progress is quiet."""
    with _LOCK:
        state = _state(session_id, model, turn_id)
        if state is None:
            return ""
        args = arguments if arguments is not None else kwargs.get("tool_args", kwargs.get("args"))
        if tool_name and result is not None:
            digest = _digest([tool_name, args, result])
            state.tool_repeats = state.tool_repeats + 1 if digest == state.tool_digest else 1
            state.tool_digest = digest
            if digest and state.tool_repeats >= state.repeat_limit:
                _queue(state, "no_progress")
        return pending_feedback(session_id, model, turn_id)
