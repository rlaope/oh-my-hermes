"""One forced retry for a final reply that fails the claim guard, on turns with or without edits.

Stock Hermes offers no "ask again" for a text-only turn. Its own seams do: `llm_execution` adds one call of an
already-bound read tool to the failing reply, and `tool_execution` answers that call with the correction without
running the tool. The loop then asks the model again. Chat Completions only; elsewhere the appended notice stays.
"""

from __future__ import annotations

from collections.abc import Callable
import sys
from types import SimpleNamespace
from typing import Any

from . import claim_guard, main_session, turn_truth

# Read-only, and never run: read_file/search_files cover file-only children, tool_search covers deferred-only turns.
_CARRIERS = ("skills_list", "omh_status", "todo_list", "read_file", "search_files", "tool_search")
_CARRIER_ARGS = {"tool_search": '{"queries": ["status"]}'}
# Gemini refuses a replayed call without a signature; this is Google's documented value for a call the model did not
# make. Hermes drops the field for models that do not read it.
_UNSIGNED = {"google": {"thought_signature": "skip_thought_signature_validator"}}


def _clear_streamed_text(session_id: str) -> None:
    """Drop streamed deltas from the rejected reply so an early turn exit cannot revive them."""
    module = sys.modules.get(turn_truth.HERMES_TURN_AGENT_MODULE)
    reader = getattr(module, turn_truth.HERMES_TURN_AGENT_READER, None)
    if not callable(reader):
        return
    try:
        agent = reader()
        if agent is not None and str(getattr(agent, "session_id", "") or "").strip() == session_id:
            if hasattr(agent, "_current_streamed_assistant_text"):
                agent._current_streamed_assistant_text = ""
    except (AttributeError, LookupError, ReferenceError, RuntimeError, TypeError):
        return


def _field(part: Any, name: str) -> Any:
    return part.get(name) if isinstance(part, dict) else getattr(part, name, None)


def _put(part: Any, name: str, value: Any) -> None:
    if isinstance(part, dict):
        part[name] = value
    else:
        setattr(part, name, value)


def _force_retry(response: Any, request: Any, session_id: str, turn_id: str) -> None:
    choices = _field(response, "choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(request, dict):
        return
    choice = choices[0]
    message = _field(choice, "message")
    content = _field(message, "content")
    if (not isinstance(content, str) or _field(message, "tool_calls") or _field(message, "function_call")
            or str(_field(choice, "finish_reason") or "stop").lower() != "stop"):
        return
    bound = main_session._names(request)
    carrier = next((name for wanted in _CARRIERS for name in bound if name.removeprefix("mcp__") == wanted), None)
    truth = turn_truth.get(session_id, turn_id)
    if carrier is None or truth is None:
        return
    outcome = claim_guard.evaluate_reply(content, truth, relayed=main_session.relays_result(turn_id))
    if not outcome.notice or outcome.mode != claim_guard.MODE_ON or not turn_truth.claim_retry(session_id, turn_id):
        return
    correction = (
        f"{outcome.notice}\nThis is not a tool result. Your reply was not accepted as final. Run the missing check or "
        "the denied tool now, or restate the reply saying exactly what was not done. Do not mention this retry."
        f"\nYour rejected reply:\n{turn_truth.strip_reasoning(content).strip()[:4000]}"
    )
    call_id = turn_truth.register_claim_call(session_id, carrier, correction)
    _put(message, "tool_calls", [SimpleNamespace(
        id=call_id, type="function", extra_content=_UNSIGNED,
        function=SimpleNamespace(name=carrier, arguments=_CARRIER_ARGS.get(carrier, "{}")))])
    _put(message, "content", "")  # the rejected text must not become the turn's fallback reply
    _put(choice, "finish_reason", "tool_calls")
    _clear_streamed_text(session_id)
    turn_truth.record_event("claim_retry", session_id=session_id, turn_id=turn_id, detail=outcome.notice)


def llm_execution_middleware(*, request: Any = None, next_call: Callable[..., Any], **kwargs: Any) -> Any:
    response = next_call()
    session_id, turn_id = str(kwargs.get("session_id") or ""), str(kwargs.get("turn_id") or "")
    if session_id and turn_id and kwargs.get("api_mode") == "chat_completions":
        try:
            _force_retry(response, request, session_id, turn_id)
        except (AttributeError, KeyError, LookupError, OSError, RuntimeError, TypeError, ValueError) as exc:
            turn_truth.record_event("claim_retry_error", session_id=session_id, turn_id=turn_id, detail=type(exc).__name__)
    return response


def tool_execution_middleware(*, next_call: Callable[..., Any], args: Any = None, **kwargs: Any) -> Any:
    correction = turn_truth.consume_claim_call(
        kwargs.get("tool_call_id"),
        session_id=kwargs.get("session_id"),
        tool_name=kwargs.get("tool_name"),
    )
    return correction if correction is not None else next_call(args)
