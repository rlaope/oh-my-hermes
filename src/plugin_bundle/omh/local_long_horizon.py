"""Long-horizon coding guards for local/open-weight model sessions.

Standalone stdlib-only module (no ``omh.*`` imports, no network, no LLM calls).
It keeps a small in-memory state per ``session_id`` (bounded LRU, thread-safe)
and exposes three hooks for the local middleware / tool hooks to call:

1. ``record_local_tool_outcome`` after every tool result: counts identical
   ``(tool_name, canonical_args)`` calls (reset by file-mutation tools), and
   classifies test/verification runs as passed or failed.
2. ``build_long_horizon_guidance`` before a model request: returns a short
   reminder only when a repeat loop, an unaddressed failed test, or >75%
   context pressure is present; otherwise ``None`` (zero prompt bloat).
3. ``check_false_completion`` on a final assistant message: returns a
   corrective notice when the model claims completion while the last test run
   failed and no passing re-run has been recorded, unless the message honestly
   reports the failure/blocker.

Callers decide whether a session is local; this module never inspects models.
"""

from __future__ import annotations

import json
import re
import threading
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

LOOP_THRESHOLD: Final = 3
CONTEXT_PRESSURE_RATIO: Final = 0.75
CHARS_PER_TOKEN: Final = 4
MAX_SESSIONS: Final = 64
GUARD_PREFIX: Final = "[OMH local guard]"

_MUTATION_TOOL_RE: Final = re.compile(
    r"(?:^|_)(?:patch|apply_patch|write_file|edit_file|edit|multi_edit|"
    r"str_replace|str_replace_editor|create_file)$",
    re.IGNORECASE,
)
_EVIDENCE_TOOL_RE: Final = re.compile(r"(?:^|_)gather_evidence$", re.IGNORECASE)
_COMMAND_TOOL_RE: Final = re.compile(
    r"(?:^|_)(?:terminal|shell|bash|run_command|execute_command|execute_code)$",
    re.IGNORECASE,
)
_TEST_COMMAND_RE: Final = re.compile(
    r"\b(?:pytest|unittest|cargo\s+test|(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?test|"
    r"vitest|jest|go\s+test|tox|nox)\b",
    re.IGNORECASE,
)
_EXIT_CODE_RE: Final = re.compile(r"\"?exit_code\"?\s*[:=]\s*(-?\d+)")
# Test-runner failure summaries: authoritative even when a pipe hides the exit code.
_FAIL_SUMMARY_RE: Final = re.compile(
    r"\bFAILED\b|^FAIL\b|^FAIL:|--- FAIL|\b[1-9]\d* (?:failed|errors?)\b",
    re.MULTILINE,
)
# Weaker failure hints: only trusted when no exit code or pass signal is present.
_FAIL_HINT_RE: Final = re.compile(
    r"\bAssertionError\b|Traceback \(most recent call last\)|\bERROR:",
)
MAX_TRACKED_CALLS: Final = 512
_PASS_TEXT_RE: Final = re.compile(
    r"^OK\b|\b\d+ passed\b|test result: ok\b|^ok\s|^PASS\b",
    re.MULTILINE,
)

_COMPLETION_CLAIM_RE: Final = re.compile(
    r"\ball (?:the )?(?:tests?|checks?) (?:now )?pass|\btests? (?:are |now )*pass(?:ing|es|ed)?\b|"
    r"\b(?:completed?|done|fixed|resolved|finished)\b|\bready (?:to|for) (?:merge|review)\b|"
    r"\bsuccessfully\b|완료|해결|통과|수정했|고쳤",
    re.IGNORECASE,
)
_ACKNOWLEDGE_RE: Final = re.compile(
    r"\btests? (?:still )?fail|\bstill (?:fail|failing|broken|red)\b|\bfails\b|"
    r"\b(?:is|are|was|were|keeps?) (?:still )?failing\b|\b[1-9]\d* (?:tests? )?fail|\bblock(?:ed|er|ing)\b|\bnot (?:yet )?(?:pass|passing|fixed|done|complete|resolved)\b|"
    r"\bunable to\b|\bcould not\b|\bcouldn't\b|\bcannot\b|\bcan't\b|\bdid(?: not|n't) pass\b|"
    r"\bunresolved\b|\bpersists?\b|\bremaining (?:failure|error|issue)s?\b|"
    r"실패|아직|막혀|막힘|막혔|차단|못\s*(?:했|함|하|합|해)|안\s*(?:됩|됨|돼|되)|에러|오류|남아\s*있",
    re.IGNORECASE,
)


@dataclass
class _SessionState:
    # A process-local advisory fingerprint, never a cache of tool data.
    call_counts: dict[tuple[str, int], tuple[int | None, int]] = field(default_factory=dict)
    repeat_count: int = 0
    last_repeat_tool: str = ""
    loop_detected: bool = False
    last_test_failed: bool = False
    edited_since_last_test: bool = False
    turn_calls: int = 0

    def reset_repeats(self) -> None:
        self.call_counts.clear()
        self.repeat_count = 0
        self.last_repeat_tool = ""
        self.loop_detected = False

    def snapshot(self) -> dict[str, Any]:
        return {
            "repeat_count": self.repeat_count,
            "loop_detected": self.loop_detected,
            "last_test_failed": self.last_test_failed,
            "edited_since_last_test": self.edited_since_last_test,
            "turn_calls": self.turn_calls,
        }


_LOCK = threading.Lock()
_SESSIONS: OrderedDict[str, _SessionState] = OrderedDict()


def _session(session_id: str, *, create: bool) -> _SessionState | None:
    """Return the session state (LRU-touched). Caller must hold ``_LOCK``."""
    state = _SESSIONS.get(session_id)
    if state is not None:
        _SESSIONS.move_to_end(session_id)
        return state
    if not create:
        return None
    state = _SessionState()
    _SESSIONS[session_id] = state
    while len(_SESSIONS) > MAX_SESSIONS:
        _SESSIONS.popitem(last=False)
    return state


def _args_key(name: str, args: Mapping[str, Any] | None) -> int:
    if not args:
        return hash("{}")
    # Preserve whitespace in paths, patterns, quoted commands and source code.
    # Only the existing outer search padding convention is insignificant.
    if name == "search_files" and isinstance(pattern := args.get("pattern"), str):
        args = {**args, "pattern": pattern.strip()}
    return hash(json.dumps(args if isinstance(args, dict) else dict(args), sort_keys=True, default=str, ensure_ascii=False))


def _command_text(args: Mapping[str, Any] | None) -> str:
    if not args:
        return ""
    parts: list[str] = []
    for key in ("command", "commands", "cmd", "code"):
        value = args.get(key)
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, (list, tuple)):
            parts.extend(str(v) for v in value)
    return "\n".join(parts)


def _is_test_call(tool_name: str, args: Mapping[str, Any] | None) -> bool:
    if _EVIDENCE_TOOL_RE.search(tool_name):
        return True
    if _COMMAND_TOOL_RE.search(tool_name):
        return bool(_TEST_COMMAND_RE.search(_command_text(args)))
    return False


def _classify_test_result(result_text: str, is_error: bool) -> bool | None:
    """Return True for failed, False for passed, None when the result is unclear."""
    if is_error:
        return True
    text = result_text or ""
    exit_codes = _EXIT_CODE_RE.findall(text)
    if any(code.lstrip("-0") for code in exit_codes) or _FAIL_SUMMARY_RE.search(text):
        return True
    if exit_codes or _PASS_TEXT_RE.search(text):
        return False
    if _FAIL_HINT_RE.search(text):
        return True
    return None


def record_local_tool_outcome(
    session_id: str,
    tool_name: str,
    args: Mapping[str, Any] | None,
    result_text: str,
    *,
    is_error: bool = False,
) -> dict[str, Any]:
    """Record one tool result for a local session and return its guard state.

    Returns ``{"repeat_count", "loop_detected", "last_test_failed",
    "edited_since_last_test", "turn_calls"}``. ``repeat_count`` is how many
    times the call has repeated this turn since the last successful mutation
    or a changed read/search result.
    """
    name = str(tool_name or "")
    mutation = _MUTATION_TOOL_RE.search(name)
    # Serialize outside the shared lock. Never retain source or tool results.
    key = None if mutation else (name, _args_key(name, args))
    observation = hash(result_text) if name in ("read_file", "search_files") else None
    with _LOCK:
        state = _session(str(session_id), create=True)
        assert state is not None
        state.turn_calls += 1
        if key is None:
            if not is_error:
                state.reset_repeats()
                state.edited_since_last_test = True
            return state.snapshot()

        previous = state.call_counts.get(key)
        if previous is None and len(state.call_counts) >= MAX_TRACKED_CALLS:
            state.call_counts.clear()
        count = previous[1] + 1 if previous and previous[0] == observation else 1
        state.call_counts[key] = observation, count
        state.repeat_count = count
        state.last_repeat_tool = name
        state.loop_detected = count >= LOOP_THRESHOLD

        if _is_test_call(name, args):
            failed = _classify_test_result(result_text, is_error)
            if failed is not None:
                state.last_test_failed = failed
                state.edited_since_last_test = False
        return state.snapshot()


def build_long_horizon_guidance(
    session_id: str,
    *,
    estimated_prompt_chars: int = 0,
    context_limit_tokens: int | None = None,
    turn_calls: int | None = None,
) -> str | None:
    """Return a short guard reminder, or ``None`` when the session is healthy.

    ``turn_calls``, when given, is the caller's count of tool calls in the
    current turn; ``0`` means a new turn started, so a repeat loop recorded in
    an earlier turn is treated as stale and not repeated in the prompt.
    """
    notes: list[str] = []
    with _LOCK:
        state = _session(str(session_id), create=False)
        if state is not None:
            if turn_calls == 0:
                state.reset_repeats()
                state.turn_calls = 0
            elif state.loop_detected:
                notes.append(
                    f"You have made the same `{state.last_repeat_tool}` call "
                    f"{state.repeat_count} times with identical arguments; stop repeating it, "
                    "act on the result you already have, and edit the file or run the tests."
                )
            if state.last_test_failed and not state.edited_since_last_test:
                notes.append(
                    "The last test run failed; fix the failure and re-run the tests before concluding."
                )
    if context_limit_tokens and context_limit_tokens > 0 and estimated_prompt_chars > 0:
        estimated_tokens = estimated_prompt_chars / CHARS_PER_TOKEN
        if estimated_tokens > context_limit_tokens * CONTEXT_PRESSURE_RATIO:
            notes.append(
                "Context is over 75% full; summarize findings and finish the remaining edit + test directly."
            )
    if not notes:
        return None
    return f"{GUARD_PREFIX} " + " ".join(notes)


def claims_completion(text: str) -> bool:
    """Does the answer claim completion without acknowledging a blocker?"""
    return bool(_COMPLETION_CLAIM_RE.search(text) and not _ACKNOWLEDGE_RE.search(text))


def check_false_completion(
    session_id: str,
    assistant_text: str,
    *,
    has_tool_calls: bool = False,
) -> str | None:
    """Return a corrective notice if the final message falsely claims completion.

    Flags only when the last recorded test run failed with no passing re-run
    since, the text claims completion, and the text does not acknowledge the
    failure or a blocker. A final message (``has_tool_calls=False``) also ends
    the turn, resetting ``turn_calls``.
    """
    if has_tool_calls:
        return None
    with _LOCK:
        state = _session(str(session_id), create=False)
        if state is None:
            return None
        state.turn_calls = 0
        state.reset_repeats()
        last_failed = state.last_test_failed
        edited = state.edited_since_last_test
    if not last_failed:
        return None
    if not claims_completion(assistant_text or ""):
        return None
    if edited:
        detail = "files were edited after the last failed test run, but the tests were not re-run"
    else:
        detail = "the last test run failed and nothing has been changed since"
    return (
        f"{GUARD_PREFIX} Completion is not verified: {detail}. "
        "Re-run the tests and confirm they pass, or report the failure as an open blocker."
    )


def reset_session(session_id: str | None = None) -> None:
    """Forget one session's guard state, or every session when ``session_id`` is None."""
    with _LOCK:
        if session_id is None:
            _SESSIONS.clear()
        else:
            _SESSIONS.pop(str(session_id), None)


__all__ = [
    "CONTEXT_PRESSURE_RATIO",
    "GUARD_PREFIX",
    "LOOP_THRESHOLD",
    "MAX_SESSIONS",
    "build_long_horizon_guidance",
    "check_false_completion",
    "record_local_tool_outcome",
    "reset_session",
]
