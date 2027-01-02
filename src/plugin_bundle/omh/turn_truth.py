"""Per-turn ground-truth & receipt ledger for OMH claim verification.

Strictly keyed by ``(session_id, turn_id)`` with bounded LRU eviction and a
thread lock. Never falls back to "latest turn for this session" so concurrent
sessions, cancelled turns, or uninstrumented callers cannot cross-contaminate.

Locked public interface (called by other plugin hooks and modules):
- ``record_bound(session_id, turn_id, names)``
- ``record_gate(session_id, turn_id, gate, tool_name)``
- ``record_tool(kwargs)``
- ``get(session_id, turn_id)``

Stdlib-only plus local relative imports from the OMH plugin bundle.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import json
import os
import re
import secrets
import shlex
import sys
from threading import Lock
from typing import Final

from .pr_delivery import parse_pr_url
from .pr_delivery_gate import _last_output_line

MAX_TURNS: Final = 256
CLAIM_CALL_PREFIX: Final = "omh_claim_"
MAX_RECEIPTS_PER_KIND: Final = 64
MAX_EVENTS: Final = 256
MAX_NEXT_TURN_NOTES: Final = 64
MAX_COMMAND_CHARS: Final = 4096
MAX_ERROR_LINE_CHARS: Final = 240

HERMES_TURN_AGENT_MODULE: Final = "agent.subagent_lifecycle"
HERMES_TURN_AGENT_READER: Final = "get_active_subagent_parent"

_TERMINAL_TOOLS: Final = frozenset({"terminal", "exec"})
_FILE_EDIT_TOOLS: Final = frozenset({"write_file", "patch", "edit_file"})
_READ_VERIFY_TOOLS: Final = frozenset({
    "read_file",
    "search_files",
    "web_extract",
    "web_search",
    "browser_exec",
    "vision_analyze",
    "execute_code",
    "omh_status",
    "omh_dag",
    "omh_memory",
    "omh_todo",
    "omh_gather_evidence",
    "omh_run_summary",
    "omh_agent_board",
    "skill_view",
    "skills_list",
})
_BLOCKED_ERROR_TYPES: Final = frozenset({
    "plugin_block",
    "tool_policy_block",
    "effect_fence",
    "invalid_arguments",
})
_TRIVIAL_NOOP_COMMANDS: Final = frozenset({
    "echo",
    "printf",
    "true",
    "false",
    ":",
    "pwd",
    "ls",
    "dir",
    "whoami",
    "date",
    "sleep",
    "cd",
})
_DIRECT_TEST_RUNNERS: Final = frozenset({
    "pytest",
    "py.test",
    "nosetests",
    "tox",
    "nox",
    "jest",
    "vitest",
    "mocha",
    "ava",
    "ctest",
    "rspec",
    "phpunit",
})
_DIRECT_CHECK_RUNNERS: Final = frozenset({
    "ruff",
    "flake8",
    "mypy",
    "pyright",
    "basedpyright",
    "pylint",
    "eslint",
    "tsc",
    "biome",
    "shellcheck",
})
_PYTHON_CHECK_MODULES: Final = frozenset({
    "pytest",
    "unittest",
    "py_compile",
    "compileall",
    "ruff",
    "mypy",
    "flake8",
    "pylint",
})
_PYTHON_BINARIES: Final = frozenset({"python", "python3"})
_SHELL_DISALLOWED_RE: Final = re.compile(r"[|;\n`]|(?<!&)&(?!&)|\|\||\$\(")
_ENV_ASSIGN_RE: Final = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")
_OMH_TAG_RE: Final = re.compile(r"\[OMH\s+([A-Za-z0-9_ .-]{1,48})\]")
_FENCED_BLOCK_RE: Final = re.compile(r"(?ms)^[ \t]*(```|~~~)[^\n]*\n.*?(?:^[ \t]*\1[ \t]*$|\Z)")
_BLOCKQUOTE_LINE_RE: Final = re.compile(r"(?m)^[ \t]*>.*$")
# Hidden reasoning is not the reply (aligned with Hermes StreamingThinkScrubber).
# An unclosed tag counts only at a line start, so prose naming it survives.
_REASONING_TAGS: Final = (
    r"(?:think|thinking|reasoning|thought|reasoning_scratchpad|思考|反思|推理|推敲|mm:think)"
)
_REASONING_BLOCK_RE: Final = re.compile(
    rf"(?is)<({_REASONING_TAGS})(?:\s[^>\n]*)?>.*?</\1\s*>"
    rf"|(?:\A|(?<=\n))[ \t]*<{_REASONING_TAGS}(?:\s[^>\n]*)?>.*\Z"
)
_ORPHAN_REASONING_RE: Final = re.compile(rf"(?is)\A.*</{_REASONING_TAGS}\s*>[ \t]*(?=\n|\Z)")
_DOUBLE_QUOTED_RE: Final = re.compile(r'"[^"\n]{1,600}"|“[^”\n]{1,600}”|«[^»\n]{1,600}»')
_SINGLE_QUOTED_PHRASE_RE: Final = re.compile(r"(?<![A-Za-z0-9_])'[^'\n]{2,600}'(?![A-Za-z0-9_])")
_INLINE_CODE_RE: Final = re.compile(r"`([^`\n]+)`")
_IDENTIFIER_TOKEN_RE: Final = re.compile(r"^[A-Za-z0-9_./:-]{1,80}$")
_GIT_PUSH_SHA_RE: Final = re.compile(r"\b([0-9a-f]{7,40})\.\.([0-9a-f]{7,40})\s+(\S+)\s*->\s*(\S+)")
_GIT_PUSH_NEW_RE: Final = re.compile(r"\*\s+\[new (?:branch|tag)\]\s+(\S+)\s*->\s*(\S+)")
_GIT_PUSH_TO_RE: Final = re.compile(r"(?m)^To\s+(\S+)\s*$")


@dataclass(frozen=True)
class DenialRecord:
    """One recorded OMH or Hermes gate denial in a turn."""

    gate: str
    tool_name: str
    status: str = "blocked"
    reason: str = ""


@dataclass(frozen=True)
class FailedToolRecord:
    """One real non-zero exit or execution error (distinct from pre-execution blocks)."""

    tool_name: str
    kind: str
    exit_code: int | None
    error_line: str
    cmd_head: str = ""


@dataclass(frozen=True)
class TestCheckReceipt:
    """A real test or static-check invocation observed in this turn."""

    cmd_head: str
    targets: tuple[str, ...]
    exit_code: int


@dataclass(frozen=True)
class FileEditReceipt:
    """A file write/patch observed in this turn."""

    path: str
    tool: str


@dataclass(frozen=True)
class DeliveryReceipt:
    """An exact git push or gh pr create outcome observed in this turn."""

    kind: str  # "push" | "pr" | "merge"
    repo: str
    ref: str
    sha: str
    pr_url: str
    exit_code: int


@dataclass(frozen=True)
class VerificationReceipt:
    """An exit-0 live read, query, or inspection check tied to a target."""

    tool: str
    target: str
    exit_code: int | None
    ok: bool


@dataclass(frozen=True)
class FailureOrBlockReceipt:
    """Evidence of a same-turn failure (nonzero exit / tool error) or block."""

    kind: str  # "nonzero_exit" | "tool_error" | "blocked"
    cmd_or_tool: str
    exit_code: int | None
    error_line: str


@dataclass(frozen=True)
class ReceiptLedger:
    """Immutable snapshot of all metadata-only receipts observed in a turn."""

    test_checks: tuple[TestCheckReceipt, ...] = ()
    file_edits: tuple[FileEditReceipt, ...] = ()
    deliveries: tuple[DeliveryReceipt, ...] = ()
    verifications: tuple[VerificationReceipt, ...] = ()
    failures_or_blocks: tuple[FailureOrBlockReceipt, ...] = ()


@dataclass(frozen=True)
class TurnTruth:
    """Immutable snapshot of observed ground truth for ``(session_id, turn_id)``."""

    session_id: str
    turn_id: str
    bound_tools: frozenset[str] | None
    fired_gates: tuple[DenialRecord, ...]
    failed_tools: tuple[FailedToolRecord, ...]
    receipts: ReceiptLedger
    executed_tools: frozenset[str]


class _MutableTurnState:
    __slots__ = (
        "bound_tools",
        "fired_gates",
        "failed_tools",
        "test_checks",
        "file_edits",
        "deliveries",
        "verifications",
        "failures_or_blocks",
        "executed_tools",
    )

    def __init__(self) -> None:
        self.bound_tools: frozenset[str] | None = None
        self.fired_gates: list[DenialRecord] = []
        self.failed_tools: list[FailedToolRecord] = []
        self.test_checks: list[TestCheckReceipt] = []
        self.file_edits: list[FileEditReceipt] = []
        self.deliveries: list[DeliveryReceipt] = []
        self.verifications: list[VerificationReceipt] = []
        self.failures_or_blocks: list[FailureOrBlockReceipt] = []
        self.executed_tools: set[str] = set()

    def snapshot(self, session_id: str, turn_id: str) -> TurnTruth:
        return TurnTruth(
            session_id=session_id,
            turn_id=turn_id,
            bound_tools=self.bound_tools,
            fired_gates=tuple(self.fired_gates),
            failed_tools=tuple(self.failed_tools),
            receipts=ReceiptLedger(
                test_checks=tuple(self.test_checks),
                file_edits=tuple(self.file_edits),
                deliveries=tuple(self.deliveries),
                verifications=tuple(self.verifications),
                failures_or_blocks=tuple(self.failures_or_blocks),
            ),
            executed_tools=frozenset(self.executed_tools),
        )


_LOCK = Lock()
_LEDGER: OrderedDict[tuple[str, str], _MutableTurnState] = OrderedDict()
_EVENTS: list[dict[str, object]] = []
_NEXT_TURN_NOTES: OrderedDict[str, str] = OrderedDict()


def _norm_id(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()


def _get_or_create_unlocked(session_id: str, turn_id: str) -> _MutableTurnState:
    key = (session_id, turn_id)
    state = _LEDGER.get(key)
    if state is None:
        state = _MutableTurnState()
        _LEDGER[key] = state
    else:
        _LEDGER.move_to_end(key)
    while len(_LEDGER) > MAX_TURNS:
        _LEDGER.popitem(last=False)
    return state


def _append_bounded(bucket: list[object], item: object) -> None:
    if len(bucket) < MAX_RECEIPTS_PER_KIND:
        bucket.append(item)


def _extract_tool_names(names: object) -> frozenset[str]:
    if isinstance(names, (str, bytes)) or not isinstance(names, Iterable):
        return frozenset()
    out: set[str] = set()
    for item in names:
        if isinstance(item, str):
            text = item.strip()
            if text:
                out.add(text)
        elif isinstance(item, Mapping):
            direct = item.get("name")
            if isinstance(direct, str) and direct.strip():
                out.add(direct.strip())
                continue
            fn = item.get("function")
            if isinstance(fn, Mapping):
                nested = fn.get("name")
                if isinstance(nested, str) and nested.strip():
                    out.add(nested.strip())
    return frozenset(out)


def record_bound(session_id: object, turn_id: object, names: object) -> None:
    """Record the exact post-narrowing bound tool names sent to the provider for ``(session_id, turn_id)``."""
    sid = _norm_id(session_id)
    tid = _norm_id(turn_id)
    if not sid or not tid:
        return
    bound = _extract_tool_names(names)
    with _LOCK:
        state = _get_or_create_unlocked(sid, tid)
        state.bound_tools = bound


def record_gate(
    session_id: object,
    turn_id: object,
    gate: object,
    tool_name: object = "",
    *,
    reason: object = "",
    status: object = "blocked",
) -> None:
    """Record a fired OMH or Hermes gate block for ``(session_id, turn_id)``."""
    sid = _norm_id(session_id)
    tid = _norm_id(turn_id)
    gate_name = _norm_id(gate)
    if not sid or not tid or not gate_name:
        return
    tool = _norm_id(tool_name)
    reason_line = _first_line(str(reason or ""))
    status_str = _norm_id(status) or "blocked"
    record = DenialRecord(gate=gate_name, tool_name=tool, status=status_str, reason=reason_line)
    receipt = FailureOrBlockReceipt(
        kind="blocked",
        cmd_or_tool=tool or gate_name,
        exit_code=None,
        error_line=reason_line or gate_name,
    )
    with _LOCK:
        state = _get_or_create_unlocked(sid, tid)
        if not any(d.gate == record.gate and d.tool_name == record.tool_name for d in state.fired_gates):
            _append_bounded(state.fired_gates, record)
        if not any(
            r.kind == "blocked" and r.cmd_or_tool == receipt.cmd_or_tool and r.error_line == receipt.error_line
            for r in state.failures_or_blocks
        ):
            _append_bounded(state.failures_or_blocks, receipt)


def record_tool(kwargs: Mapping[str, object]) -> None:
    """Record raw ``post_tool_call`` outcome and metadata-only receipts for ``(session_id, turn_id)``."""
    if not isinstance(kwargs, Mapping):
        return
    if is_claim_call(
        kwargs.get("tool_call_id"),
        session_id=kwargs.get("session_id"),
        tool_name=kwargs.get("tool_name"),
    ):
        return  # the forced retry's carrier never ran, so it proves nothing
    sid = _norm_id(kwargs.get("session_id"))
    tid = _norm_id(kwargs.get("turn_id"))
    tool_name = _norm_id(kwargs.get("tool_name"))
    if not sid or not tid or not tool_name:
        return

    args = _extract_args(kwargs)
    result = kwargs.get("result")
    parsed = _parse_json_dict(result)
    status = str(kwargs.get("status") or "").strip().lower()
    error_type = str(kwargs.get("error_type") or "").strip()
    error_message = str(kwargs.get("error_message") or "").strip()

    if _is_blocked_call(status, error_type, parsed):
        gate_name = _infer_block_gate(error_type, error_message, parsed)
        reason = _first_line(error_message or _extract_error_text(parsed) or gate_name)
        record_gate(sid, tid, gate_name, tool_name, reason=reason, status="blocked")
        return

    outcome = parsed or {}
    result_status = str(outcome.get("status") or outcome.get("state") or "").strip().lower()
    # Receipt evidence needs a completed action. The host can report an OK
    # transport for a failed, pending or prepared-only tool result.
    if (status in {"failed", "cancelled", "canceled", "timeout"}
            or result_status in {"error", "failed", "cancelled", "canceled", "timeout"}
            or outcome.get("success") is False or outcome.get("ok") is False
            or outcome.get("timed_out") or outcome.get("error")):
        status = "error"
    if status != "error" and not error_message and (
        result is None or outcome.get("executed") is False
        or result_status in {"pending", "queued", "running", "prepared", "prepared_not_observed"}
        or status in {"pending", "queued", "running", "prepared", "prepared_not_observed"}
        or outcome.get("truth_level") == "prepared_not_observed"
    ):
        return

    with _LOCK:
        state = _get_or_create_unlocked(sid, tid)
        state.executed_tools.add(tool_name)
        if tool_name in _TERMINAL_TOOLS:
            _record_terminal_unlocked(state, tool_name, args, result, parsed, status, error_message)
        elif tool_name in _FILE_EDIT_TOOLS:
            _record_file_edit_unlocked(state, tool_name, args, parsed, status, error_message)
        else:
            _record_other_tool_unlocked(state, tool_name, args, parsed, status, error_message)


def get(session_id: object, turn_id: object) -> TurnTruth | None:
    """Return the immutable ``TurnTruth`` snapshot for exact ``(session_id, turn_id)``, or ``None``."""
    sid = _norm_id(session_id)
    tid = _norm_id(turn_id)
    if not sid or not tid:
        return None
    with _LOCK:
        state = _LEDGER.get((sid, tid))
        if state is None:
            return None
        return state.snapshot(sid, tid)


def clear_turn(session_id: object, turn_id: object) -> None:
    """Drop state for a single ``(session_id, turn_id)`` (e.g., on cancellation)."""
    sid = _norm_id(session_id)
    tid = _norm_id(turn_id)
    if not sid or not tid:
        return
    with _LOCK:
        _LEDGER.pop((sid, tid), None)


def clear_session(session_id: object) -> None:
    """Drop all turns and pending notes for ``session_id``."""
    sid = _norm_id(session_id)
    if not sid:
        return
    with _LOCK:
        keys = [k for k in _LEDGER if k[0] == sid]
        for key in keys:
            _LEDGER.pop(key, None)
        _NEXT_TURN_NOTES.pop(sid, None)
        for cid in [k for k, v in _PENDING_CLAIM_CALLS.items() if v[0] == sid]:
            _PENDING_CLAIM_CALLS.pop(cid, None)
        for cid in [k for k, v in _CONSUMED_CLAIM_CALLS.items() if v[0] == sid]:
            _CONSUMED_CLAIM_CALLS.pop(cid, None)


_RETRIED: dict[tuple[str, str], None] = {}
_PENDING_CLAIM_CALLS: dict[str, tuple[str, str, str]] = {}  # call_id -> (session_id, tool_name, correction)
_CONSUMED_CLAIM_CALLS: dict[str, tuple[str, str]] = {}  # call_id -> (session_id, tool_name)


def register_claim_call(session_id: str, tool_name: str, correction: str) -> str:
    """Mint an unguessable single-use call id bound to ``(session_id, tool_name)``."""
    call_id = CLAIM_CALL_PREFIX + secrets.token_hex(16)
    with _LOCK:
        _PENDING_CLAIM_CALLS[call_id] = (session_id, tool_name, correction)
        while len(_PENDING_CLAIM_CALLS) > 64:
            del _PENDING_CLAIM_CALLS[next(iter(_PENDING_CLAIM_CALLS))]
    return call_id


def _claim_entry_matches(
    entry: tuple[str, str], *, session_id: object = None, tool_name: object = None
) -> bool:
    reg_sid, reg_tool = entry
    sid = _norm_id(session_id)
    tool = _norm_id(tool_name)
    if sid and sid != reg_sid:
        return False
    if tool and tool != reg_tool:
        return False
    return True


def is_pending_claim_call(
    tool_call_id: object, *, session_id: object = None, tool_name: object = None
) -> bool:
    """True only for an active, unconsumed synthetic retry call matching session and tool."""
    cid = _norm_id(tool_call_id)
    if not cid:
        return False
    with _LOCK:
        entry = _PENDING_CLAIM_CALLS.get(cid)
        if entry is not None and _claim_entry_matches((entry[0], entry[1]), session_id=session_id, tool_name=tool_name):
            return True
        _CONSUMED_CLAIM_CALLS.pop(cid, None)
        return False


def consume_claim_call(
    tool_call_id: object, *, session_id: object = None, tool_name: object = None
) -> str | None:
    """Atomically consume a pending synthetic retry call and return its correction text."""
    cid = _norm_id(tool_call_id)
    if not cid:
        return None
    with _LOCK:
        entry = _PENDING_CLAIM_CALLS.get(cid)
        if entry is None or not _claim_entry_matches((entry[0], entry[1]), session_id=session_id, tool_name=tool_name):
            return None
        del _PENDING_CLAIM_CALLS[cid]
        _CONSUMED_CLAIM_CALLS[cid] = (entry[0], entry[1])
        while len(_CONSUMED_CLAIM_CALLS) > 128:
            del _CONSUMED_CLAIM_CALLS[next(iter(_CONSUMED_CLAIM_CALLS))]
        return entry[2]


def is_claim_call(
    tool_call_id: object, *, session_id: object = None, tool_name: object = None
) -> bool:
    """True only for a genuinely minted synthetic retry call (pending or consumed)."""
    cid = _norm_id(tool_call_id)
    if not cid:
        return False
    with _LOCK:
        pending = _PENDING_CLAIM_CALLS.get(cid)
        if pending is not None and _claim_entry_matches((pending[0], pending[1]), session_id=session_id, tool_name=tool_name):
            return True
        consumed = _CONSUMED_CLAIM_CALLS.get(cid)
        return consumed is not None and _claim_entry_matches(consumed, session_id=session_id, tool_name=tool_name)


def claim_retry(session_id: str, turn_id: str) -> bool:
    """True once per turn, shared by both retry seams, so no turn is forced twice."""
    with _LOCK:
        if (session_id, turn_id) in _RETRIED:
            return False
        _RETRIED[(session_id, turn_id)] = None  # never evicted: an evicted live turn could be forced twice
        return True


def reset_for_tests() -> None:
    """Clear all in-memory turn truth, telemetry events, and next-turn notes."""
    with _LOCK:
        _RETRIED.clear()
        _PENDING_CLAIM_CALLS.clear()
        _CONSUMED_CLAIM_CALLS.clear()
        _LEDGER.clear()
        _EVENTS.clear()
        _NEXT_TURN_NOTES.clear()


def record_event(kind: str, *, session_id: str = "", turn_id: str = "", detail: str = "") -> None:
    """Record a bounded metadata-only telemetry event."""
    with _LOCK:
        _EVENTS.append({
            "kind": str(kind),
            "session_id": str(session_id),
            "turn_id": str(turn_id),
            "detail": _first_line(detail),
        })
        if len(_EVENTS) > MAX_EVENTS:
            del _EVENTS[: len(_EVENTS) - MAX_EVENTS]


def events_snapshot() -> tuple[dict[str, object], ...]:
    """Return a copy of recorded telemetry events."""
    with _LOCK:
        return tuple(dict(item) for item in _EVENTS)


def arm_next_turn_note(session_id: object, note: str) -> None:
    """Arm a one-shot note for the next turn of ``session_id``."""
    sid = _norm_id(session_id)
    if not sid or not isinstance(note, str) or not note.strip():
        return
    with _LOCK:
        _NEXT_TURN_NOTES[sid] = note.strip()
        _NEXT_TURN_NOTES.move_to_end(sid)
        while len(_NEXT_TURN_NOTES) > MAX_NEXT_TURN_NOTES:
            _NEXT_TURN_NOTES.popitem(last=False)


def consume_next_turn_note(session_id: object) -> str | None:
    """Consume and return the one-shot next-turn note for ``session_id``, if any."""
    sid = _norm_id(session_id)
    if not sid:
        return None
    with _LOCK:
        return _NEXT_TURN_NOTES.pop(sid, None)


def resolve_active_turn_id(session_id: object) -> str | None:
    """Safely resolve ``agent._current_turn_id`` for ``pre_verify`` via the context-bound Hermes agent.

    Returns ``None`` whenever no agent is bound, ``agent.session_id`` does not
    exactly match ``session_id``, or ``_current_turn_id`` is missing/empty.
    Never imports Hermes and never falls back to a "latest turn" lookup.
    """
    sid = _norm_id(session_id)
    if not sid:
        return None
    module = sys.modules.get(HERMES_TURN_AGENT_MODULE)
    reader = getattr(module, HERMES_TURN_AGENT_READER, None)
    if not callable(reader):
        return None
    try:
        agent = reader()
        if agent is None:
            return None
        agent_sid = _norm_id(getattr(agent, "session_id", None))
        if agent_sid != sid:
            return None
        tid = _norm_id(getattr(agent, "_current_turn_id", None))
        return tid or None
    except (AttributeError, LookupError, ReferenceError, RuntimeError, TypeError):
        return None


def strip_reasoning(text: str) -> str:
    """Drop hidden reasoning, including what stands before a closing tag whose opening never arrived."""
    return _ORPHAN_REASONING_RE.sub("", _REASONING_BLOCK_RE.sub("\n", text))


def strip_non_active_text(text: str) -> str:
    """Strip fenced code blocks, markdown blockquotes, and quoted text.

    Single-token inline backticks (such as `` `terminal` `` or
    `` `pr_delivery_gate` ``) are unwrapped to their bare identifier so
    first-person prose naming a tool or gate in backticks is still visible,
    while multi-word inline code spans (quoted log/error strings) are removed.
    """
    if not isinstance(text, str) or not text:
        return ""
    cleaned = _REASONING_BLOCK_RE.sub("\n", text)
    cleaned = _FENCED_BLOCK_RE.sub("\n", cleaned)
    cleaned = _BLOCKQUOTE_LINE_RE.sub("", cleaned)
    cleaned = _DOUBLE_QUOTED_RE.sub(" ", cleaned)
    cleaned = _SINGLE_QUOTED_PHRASE_RE.sub(" ", cleaned)

    def _replace_inline_code(match: re.Match[str]) -> str:
        inner = match.group(1).strip()
        if _IDENTIFIER_TOKEN_RE.match(inner):
            return inner
        return " "

    cleaned = _INLINE_CODE_RE.sub(_replace_inline_code, cleaned)
    return cleaned


def _extract_args(kwargs: Mapping[str, object]) -> Mapping[str, object]:
    raw = kwargs.get("tool_input")
    if not isinstance(raw, Mapping):
        raw = kwargs.get("args")
    if isinstance(raw, Mapping):
        return raw
    if isinstance(raw, str):
        parsed = _parse_json_dict(raw)
        if parsed is not None:
            return parsed
    return {}


def _parse_json_dict(value: object) -> dict[str, object] | None:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                loaded = json.loads(stripped)
            except (ValueError, TypeError, RecursionError):
                return None
            if isinstance(loaded, dict):
                return loaded
    return None


def _first_line(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped[:MAX_ERROR_LINE_CHARS]
    return ""


def _last_nonempty_line(text: str) -> str:
    for line in reversed(text.splitlines()):
        stripped = line.strip()
        if stripped:
            return stripped[:MAX_ERROR_LINE_CHARS]
    return ""


def _extract_error_text(parsed: dict[str, object] | None) -> str:
    if not isinstance(parsed, dict):
        return ""
    val = parsed.get("error")
    return val.strip() if isinstance(val, str) else ""


def _is_blocked_call(status: str, error_type: str, parsed: dict[str, object] | None) -> bool:
    if status == "blocked":
        return True
    if error_type in _BLOCKED_ERROR_TYPES:
        return True
    if isinstance(parsed, dict) and parsed.get("executed") is False and parsed.get("error"):
        return True
    return False


def _infer_block_gate(error_type: str, error_message: str, parsed: dict[str, object] | None) -> str:
    text = error_message or _extract_error_text(parsed)
    # Check for serialized omh_denial/v1 JSON inside message/error text.
    if text:
        nested = _parse_json_dict(text)
        if isinstance(nested, dict):
            gate = nested.get("gate")
            if isinstance(gate, str) and gate.strip():
                return gate.strip()
        tag_match = _OMH_TAG_RE.search(text)
        if tag_match:
            return tag_match.group(1).strip().lower().replace(" ", "_")
    if error_type:
        return error_type
    return "blocked"


def _int_exit_code(parsed: dict[str, object] | None) -> int | None:
    if not isinstance(parsed, dict):
        return None
    val = parsed.get("exit_code")
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    return None


def _record_terminal_unlocked(
    state: _MutableTurnState,
    tool_name: str,
    args: Mapping[str, object],
    result: object,
    parsed: dict[str, object] | None,
    status: str,
    error_message: str,
) -> None:
    command = str(args.get("command") or "").strip()
    if len(command) > MAX_COMMAND_CHARS:
        command = ""  # a prefix cannot establish the outcome of a longer command
    exit_code = _int_exit_code(parsed)
    output = str(parsed.get("output") or "") if isinstance(parsed, dict) else (result if isinstance(result, str) else "")
    err_field = _extract_error_text(parsed)
    timed_out = bool(isinstance(parsed, dict) and parsed.get("timed_out"))
    truncated = bool(isinstance(parsed, dict) and parsed.get("truncated"))

    failed = (exit_code is not None and exit_code != 0) or status == "error" or bool(err_field) or bool(error_message) or timed_out
    cmd_head = _command_head(command)

    if failed:
        kind = "nonzero_exit" if (exit_code is not None and exit_code != 0) else "tool_error"
        err_line = _first_line(error_message or err_field or _last_nonempty_line(output) or f"exit {exit_code}")
        _append_bounded(
            state.failed_tools,
            FailedToolRecord(
                tool_name=tool_name,
                kind=kind,
                exit_code=exit_code,
                error_line=err_line,
                cmd_head=cmd_head,
            ),
        )
        _append_bounded(
            state.failures_or_blocks,
            FailureOrBlockReceipt(
                kind=kind,
                cmd_or_tool=command[:160] or tool_name,
                exit_code=exit_code,
                error_line=err_line,
            ),
        )
        test_info = _classify_test_or_check(command)
        if test_info is not None and exit_code not in (None, 0):
            head, targets = test_info
            _append_bounded(state.test_checks, TestCheckReceipt(cmd_head=head, targets=targets, exit_code=exit_code))
        return

    # Require explicit exit_code == 0 (never background/None or truncated/timed-out) for success receipts.
    if exit_code != 0 or truncated:
        return

    # 1. Test/check receipt. Color changes presentation, not what the runner proved.
    check_output = _ANSI_SGR_RE.sub("", output)
    test_info = _classify_test_or_check(command)
    mixed = test_info is None
    if mixed:
        test_info = _classify_test_or_check(command, chain_passed=True)
        # Other steps print too: a silent script says nothing here, and the last line is the runner's own count.
        last_line = (check_output.strip().splitlines() or [""])[-1]
        if test_info is not None and (
                (test_info[0].endswith((".sh", ".py")) and not _SCRIPT_PASS_RE.search(check_output))
                or (sum(_segment_test_or_check(seg) is not None for seg in _split_and_segments(command) or ()) == 1
                    and _SKIP_COUNT_RE.search(last_line) and not _PASS_MARK_RE.search(_ZERO_PASSED_RE.sub("", last_line)))):
            test_info = None
    if mixed and test_info is None:
        test_info = _classify_test_sequence(command, check_output)
        if test_info is not None and test_info[0].endswith((".sh", ".py")) and not _SCRIPT_PASS_RE.search(check_output):
            test_info = None
    if test_info is not None:
        npm_test = "npm test" in test_info[0].split("+")
        if npm_test:
            if _NPM_SILENT_RE.search(command) and not _NPM_LIFECYCLE_RE.search(check_output):
                return  # No phase boundaries: pretest and test output cannot be distinguished.
            check_output = _npm_test_output(check_output)
        # npm can run any script; exit 0, lifecycle chatter and dots alone do not prove tests ran.
        if (npm_test or "--if-present" in command or _DOT_LINE_RE.search(check_output)) and not _TESTS_RAN_RE.search(check_output):
            return
        # A project script that printed nothing, or any runner that only skipped/ran 0 tests, proved nothing.
        if (test_info[0].endswith((".sh", ".py")) and not check_output.strip()) or _only_skipped(check_output):
            return
        # unittest always prints its count, so silence means it never reached the summary.
        if _FAILED_FOOTER_RE.search(check_output) or (test_info[0] == "unittest" and not check_output.strip()):
            return
        # A redirect that left nothing to read may have hidden "Ran 0 tests", which older Pythons exit 0 on.
        runs_tests = test_info[0] in {"unittest", "pytest"}
        if re.search(r">(?!&)", command) and (not check_output.strip() or runs_tests and not _proven_passes(check_output)):
            return
        head, targets = test_info
        _append_bounded(state.test_checks, TestCheckReceipt(cmd_head=head, targets=targets, exit_code=0))
        _append_bounded(
            state.verifications,
            VerificationReceipt(tool=tool_name, target=targets[0] if targets else head, exit_code=0, ok=True),
        )
        if not mixed:
            return  # nothing but checks in it; a mixed chain may also hold a delivery

    # 2. Exact single `gh pr create` delivery receipt (grant-free, never mutates unattended PR cap)
    if _is_exact_single_gh_pr_create(command):
        pr_url = _last_output_line(result)
        parsed_pr = parse_pr_url(pr_url) if pr_url else None
        if parsed_pr is not None:
            repo, pr_num = parsed_pr
            _append_bounded(
                state.deliveries,
                DeliveryReceipt(kind="pr", repo=repo, ref=f"#{pr_num}", sha="", pr_url=pr_url, exit_code=0),
            )
        return

    merge_info = _extract_completed_merge(command, output)
    if merge_info is not None:
        repo, ref, pr_url = merge_info
        _append_bounded(
            state.deliveries,
            DeliveryReceipt(kind="merge", repo=repo, ref=ref, sha="", pr_url=pr_url, exit_code=0),
        )
        return

    # 3. Exact `git push` delivery receipt
    push_info = _classify_git_push(command, output)
    if push_info is not None:
        repo, ref, sha = push_info
        _append_bounded(
            state.deliveries,
            DeliveryReceipt(kind="push", repo=repo, ref=ref, sha=sha, pr_url="", exit_code=0),
        )
        return

    # 4. Non-trivial verification command (never echo/ls/true/pwd/etc.)
    verify_target = _classify_verify_command(command)
    if verify_target is not None:
        _append_bounded(
            state.verifications,
            VerificationReceipt(tool=tool_name, target=verify_target, exit_code=0, ok=True),
        )


def _record_file_edit_unlocked(
    state: _MutableTurnState,
    tool_name: str,
    args: Mapping[str, object],
    parsed: dict[str, object] | None,
    status: str,
    error_message: str,
) -> None:
    path = str(args.get("path") or args.get("file_path") or "").strip()
    err_field = _extract_error_text(parsed)
    failed = (
        status == "error"
        or bool(err_field)
        or bool(error_message)
        or (isinstance(parsed, dict) and parsed.get("success") is False)
    )
    if failed:
        err_line = _first_line(error_message or err_field or "edit failed")
        _append_bounded(
            state.failed_tools,
            FailedToolRecord(tool_name=tool_name, kind="tool_error", exit_code=None, error_line=err_line),
        )
        _append_bounded(
            state.failures_or_blocks,
            FailureOrBlockReceipt(kind="tool_error", cmd_or_tool=tool_name, exit_code=None, error_line=err_line),
        )
        return
    _append_bounded(state.file_edits, FileEditReceipt(path=path, tool=tool_name))


def _record_other_tool_unlocked(
    state: _MutableTurnState,
    tool_name: str,
    args: Mapping[str, object],
    parsed: dict[str, object] | None,
    status: str,
    error_message: str,
) -> None:
    exit_code = _int_exit_code(parsed)
    err_field = _extract_error_text(parsed)
    failed = (
        status == "error"
        or bool(err_field)
        or bool(error_message)
        or (exit_code is not None and exit_code != 0)
    )
    if failed:
        kind = "nonzero_exit" if (exit_code is not None and exit_code != 0) else "tool_error"
        err_line = _first_line(error_message or err_field or f"exit {exit_code}")
        _append_bounded(
            state.failed_tools,
            FailedToolRecord(tool_name=tool_name, kind=kind, exit_code=exit_code, error_line=err_line),
        )
        _append_bounded(
            state.failures_or_blocks,
            FailureOrBlockReceipt(kind=kind, cmd_or_tool=tool_name, exit_code=exit_code, error_line=err_line),
        )
        return
    if tool_name in _READ_VERIFY_TOOLS or tool_name.startswith(("mcp__", "omh_", "conduit_")):
        target = _extract_target(args, tool_name)
        _append_bounded(
            state.verifications,
            VerificationReceipt(tool=tool_name, target=target, exit_code=exit_code, ok=True),
        )


def _extract_target(args: Mapping[str, object], fallback: str) -> str:
    for key in ("path", "file_path", "url", "query", "pattern", "name", "action"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()[:120]
    urls = args.get("urls")
    if isinstance(urls, list) and urls and isinstance(urls[0], str):
        return urls[0].strip()[:120]
    return fallback


# A `#` that starts a word outside quotes, with no newline after it; group 1 is what the shell runs.
_COMMENT_RE: Final = re.compile(
    r"""\A((?:[^'"#\\\n]|\\.|'[^']*'|"(?:\\.|[^"\\])*"|(?<=[^\s&;|])#)*)(?<![^\s&;|])#[^\n]*\Z""")


def _split_and_segments(command: str) -> list[list[str]] | None:
    command = re.sub(r"\s+\d?>&\d(?=\s|$)", "", command)  # `2>&1` moves a stream; the exit code stays the runner's
    command = _COMMENT_RE.sub(r"\1", command)  # the shell never reads it, so neither does a receipt
    if not command or _SHELL_DISALLOWED_RE.search(command):
        return None
    parts = command.split("&&")
    segments: list[list[str]] = []
    for part in parts:
        part = part.strip()
        if not part:
            return None
        try:
            tokens = shlex.split(part)
        except ValueError:
            return None
        if not tokens:
            return None
        segments.append(tokens)
    return segments


def _strip_env_prefix(tokens: list[str]) -> list[str]:
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        if tok == "env":
            idx += 1
            while idx < len(tokens) and tokens[idx].startswith("-"):
                idx += 2 if tokens[idx] in {"-u", "--unset"} else 1
            continue
        if _ENV_ASSIGN_RE.match(tok):
            idx += 1
            continue
        break
    return tokens[idx:]


def _basename(token: str) -> str:
    return os.path.basename(token).lower()


def _command_head(command: str) -> str:
    segments = _split_and_segments(command)
    if not segments:
        return command.split(None, 1)[0][:40] if command else ""
    for seg in segments:
        core = _strip_env_prefix(seg)
        if not core or _basename(core[0]) == "cd":
            continue
        return _basename(core[0])[:40]
    return ""


def _unwrap_runner(tokens: list[str]) -> list[str]:
    core = _strip_env_prefix(tokens)
    if not core:
        return []
    head = _basename(core[0])
    # Unwrap `uv run [flags...] <cmd>` / `poetry run <cmd>` / `pipenv run <cmd>`
    if head in {"uv", "poetry", "pipenv"} and len(core) >= 3 and core[1] == "run":
        idx = 2
        while idx < len(core) and core[idx].startswith("-"):
            flag = core[idx]
            idx += 1
            if flag in {"--group", "--with", "--python", "--directory", "-C", "--project", "--package"} and idx < len(core):
                idx += 1
        return _strip_env_prefix(core[idx:])
    if head in {"npx", "bunx"} and len(core) >= 2:
        idx = 1
        while idx < len(core) and core[idx].startswith("-"):
            idx += 1
        return core[idx:]
    return core


def _segment_test_or_check(tokens: list[str]) -> tuple[str, tuple[str, ...]] | None:
    core = _unwrap_runner(tokens)
    if not core:
        return None
    head = _basename(core[0])
    rest = core[1:]

    # A project's own verify/test script, run by path or through its interpreter.
    through = bool(rest) and (head in {"bash", "sh", "zsh"} or head in _PYTHON_BINARIES or head.startswith("python3."))
    script = rest[0] if through else core[0]
    if (through or "/" in script) and re.fullmatch(
            r"(?:verify|test|check|run[-_]?tests?)(?:[-_][\w-]+)?\.(?:sh|py)", _basename(script)):
        return _basename(script), (script,)

    if head in _DIRECT_TEST_RUNNERS or head in _DIRECT_CHECK_RUNNERS:
        targets = tuple(tok for tok in rest if not tok.startswith("-"))[:8]
        return head, targets

    if head in _PYTHON_BINARIES or head.startswith("python3."):
        while rest and re.fullmatch(r"-[BbEIOPqRsSuv]+|-[WX].+", rest[0]):
            rest = rest[1:]
        if len(rest) >= 2 and rest[0] == "-m":
            mod = rest[1].lower()
            if mod in _PYTHON_CHECK_MODULES:
                targets = tuple(tok for tok in rest[2:] if not tok.startswith("-"))[:8]
                return mod, targets
            if mod in {"omh.cli", "omh"}:
                return _classify_omh_check(rest[2:])
        return None

    if head == "omh":
        return _classify_omh_check(rest)

    if head == "go" and rest and rest[0] in {"test", "vet"}:
        targets = tuple(tok for tok in rest[1:] if not tok.startswith("-"))[:8]
        return f"go {rest[0]}", targets

    if head == "cargo" and rest and rest[0] in {"test", "check", "clippy"}:
        targets = tuple(tok for tok in rest[1:] if not tok.startswith("-"))[:8]
        return f"cargo {rest[0]}", targets

    if head in {"dotnet", "bun", "mix", "swift", "zig"} and rest and rest[0] == "test":
        targets = tuple(tok for tok in rest[1:] if not tok.startswith("-"))[:8]
        return f"{head} test", targets

    if head in {"npm", "pnpm", "yarn"} and rest:
        if rest[0] == "test":
            return f"{head} test", tuple(tok for tok in rest[1:] if not tok.startswith("-"))[:8]
        if rest[0] == "run" and len(rest) >= 2 and rest[1] in {"test", "lint", "typecheck", "check"}:
            return f"{head} {rest[1]}", tuple(tok for tok in rest[2:] if not tok.startswith("-"))[:8]

    if head in {"mvn", "gradle", "gradlew"} and any(tok in {"test", "check", "verify"} for tok in rest):
        return f"{head} test", ()

    return None


def _classify_omh_check(rest: list[str]) -> tuple[str, tuple[str, ...]] | None:
    if not rest:
        return None
    sub = rest[0].lower()
    if sub == "doctor":
        return "omh doctor", ()
    if sub == "docs" and "--check" in rest:
        target = rest[1] if len(rest) > 1 and not rest[1].startswith("-") else "docs"
        return "omh docs", (target,)
    if sub == "coding" and len(rest) >= 2 and rest[1] == "verify-task":
        return "omh verify-task", ()
    if sub == "cron" and len(rest) >= 2 and rest[1] == "audit":
        return "omh cron audit", ()
    return None


# A runner asked about itself exits 0 having run no test.
_INFO_ONLY = frozenset({"--help", "-h", "--version", "-V", "--dry-run"})
_RUNS_NOTHING = _INFO_ONLY | {"--collect-only", "--co", "--setup-only", "--setup-plan", "--fixtures", "--markers", "--no-run", "--list", "-list", "-N", "-VV", "-vh"}


# Collection or setup only (also through a variable or `-o addopts=`), or a shell step that can skip the run.
_NEVER_RUNS_RE: Final = re.compile(
    r"PYTEST_ADDOPTS|collect-?only|--setup-(?:only|plan)|--listTests|(?:^|[;&|(]\s*)(?:eval|builtin|trap|set -n)\b|\(\s*exit\b|\$'|\[\[")
# A runner's own closing failure line, whatever the exit code said.
_FAILED_FOOTER_RE: Final = re.compile(r"(?m)^(?:FAILED \(|=+ (?:[^\n]*, )?[1-9]\d* (?:failed|errors?)\b[^\n]* in [\d.]+s)")
# pytest ran and passed nothing.
_NOTHING_PASSED_RE: Final = re.compile(
    r"(?m)^(?:=+ )?(?:\d+ (?:skipped|xfailed|deselected|warnings?)(?:, )?)+ in [\d.]+s\b")


# Exit 0 is not a merge (queued, auto, stopped before the commit, already up to date): the output has to say so.
# gh prints nothing on a piped merge, so there `gh pr view --json state` answering MERGED is the receipt.
_MERGE_DONE = {
    "gh": re.compile(r"^[\u2713\u2714] (?:Squashed and merged|Rebased and merged|Merged) pull request", re.MULTILINE),
    "git": re.compile(r"^(?:Merge made by|Fast-forward)", re.MULTILINE),
}
_GH_MERGE_NUM_RE: Final = re.compile(
    r"^[\u2713\u2714] (?:Squashed and merged|Rebased and merged|Merged) pull request #(\d+)\b", re.MULTILINE
)
_PR_REF_TOKEN_RE: Final = re.compile(r"^#?(\d+)$")
_GH_VALUE_FLAGS: Final = frozenset(
    {"-R", "--repo", "--json", "-b", "--body", "-F", "--body-file", "-t", "--subject", "--author-email", "--match-head-commit"}
)
_MERGE_UNDONE = re.compile(r"stopped before committing|not updating HEAD")
_SKIP_PREFIX_RE: Final = re.compile(r"(?i)^\W*skip(?:ped|ping)?\b")
_ZERO_TESTS_RE: Final = re.compile(r"(?i)\b(?:no tests ran|ran\s+0\s+tests)\b")
_SKIP_COUNT_RE: Final = re.compile(r"(?i)\b[1-9]\d*\s+skipped\b|\b0\s+passed\b")
_ZERO_PASSED_RE: Final = re.compile(r"(?i)\b0\s+passed\b")
# What a project script says when it passes; its format is its own.
_SCRIPT_PASS_RE: Final = re.compile(r"(?i)\b(?:pass(?:ed)?|ok|green|success\w*)\b|[\u2713\u2714]|\b[1-9]\d*/\d+\b")
_ANSI_SGR_RE: Final = re.compile(r"\x1b\[[\d;:]*m")
# `--if-present` may find no test script at all: require evidence that a runner ran tests.
_TESTS_RAN_RE: Final = re.compile(
    r"(?im)\b[1-9]\d*\s+(?:tests?\s+)?(?:passed|passing)\b|^[ \t]*(?:#|ℹ)[ \t]*pass[ \t]+[1-9]\d*[ \t]*$"
    r"|^[ \t]*<!--[ \t]+pass[ \t]+[1-9]\d*[ \t]+-->[ \t]*$|\bran\s+[1-9]\d*\s+tests?\b")
_GO_VERBOSE_PASS_RE: Final = re.compile(r"(?m)^\s*--- PASS: \S+")
_DOT_LINE_RE: Final = re.compile(r"(?m)^[.]+[ \t]*$")
# Node's TAP, spec and JUnit reporters emit explicit pass totals.
_PASS_TOTAL_RE: Final = re.compile(
    r"(?im)^[ \t]*(?:(?:#|ℹ)[ \t]*pass[ \t]+(\d+)|<!--[ \t]+pass[ \t]+(\d+)[ \t]+-->)[ \t]*$")
_TAP_SKIP_RE: Final = re.compile(r"(?im)^ok\b[^\n]*#\s*(?:skip|todo)\b")
_NPM_LIFECYCLE_RE: Final = re.compile(
    r"(?m)^(?:(?:> |npm notice run )\S+@\S* ([\w:.-]+)|npm notice run (pretest|test|posttest))[ \t]*$")
_NPM_SILENT_RE: Final = re.compile(r"(?:^|\s)(?:--silent|-s|--loglevel[=\s]silent)(?:\s|$)")
# An `&&` chain that exits 0 ran every step, unless one of these ended the shell before the rest.
_ENDS_SHELL: Final = frozenset({"exit", "exec", "return", "logout"})
_PASS_MARK_RE: Final = re.compile(r"(?i)\b(?:pass(?:ed)?|ok)\b|[\u2713\u2714]|\b[1-9]\d*/\d+\b")


def _gh_pr_target(tokens: list[str]) -> tuple[str, str, str]:
    """Extract ``(repo, ref, pr_url)`` from positional args after ``gh pr <subcmd>``."""
    idx = 3
    while idx < len(tokens):
        tok = tokens[idx]
        if tok in _GH_VALUE_FLAGS:
            idx += 2
            continue
        if tok.startswith("-"):
            idx += 1
            continue
        parsed = parse_pr_url(tok)
        if parsed is not None:
            return parsed[0], f"#{parsed[1]}", tok
        matched = _PR_REF_TOKEN_RE.match(tok)
        if matched is not None:
            return "", f"#{matched.group(1)}", ""
        return "", "", ""
    return "", "", ""


def _extract_completed_merge(command: str, output: str) -> tuple[str, str, str] | None:
    segments = _non_cd_segments(command)
    if not segments or len(segments) != 1 or _MERGE_UNDONE.search(output):
        return None
    tokens = segments[0]
    tool = _basename(tokens[0])
    if tool == "gh":
        if tokens[1:3] not in (["pr", "merge"], ["pr", "view"]):
            return None
        if any(t.split("=")[0] in ("-q", "--jq", "-t", "--template") for t in tokens):
            return None  # a filter prints whatever it is told to, so its output proves nothing
        cmd_repo, cmd_ref, cmd_url = _gh_pr_target(tokens)
        if tokens[1:3] == ["pr", "view"]:
            # Only the state field counts: a body can quote another merge.
            try:
                answer = json.loads(output)
            except (ValueError, RecursionError):
                return None
            if not isinstance(answer, dict) or answer.get("state") != "MERGED":
                return None
            repo, ref, pr_url = cmd_repo, cmd_ref, cmd_url
            url_val = answer.get("url")
            if isinstance(url_val, str):
                parsed = parse_pr_url(url_val)
                if parsed is not None:
                    repo, ref, pr_url = parsed[0], f"#{parsed[1]}", url_val
            num_val = answer.get("number")
            if not ref and isinstance(num_val, int) and not isinstance(num_val, bool) and num_val > 0:
                ref = f"#{num_val}"
            return repo, ref, pr_url
        if not _MERGE_DONE["gh"].search(output):
            return None
        matched = _GH_MERGE_NUM_RE.search(output)
        ref = f"#{matched.group(1)}" if matched is not None else cmd_ref
        return cmd_repo, ref, cmd_url
    if tool == "git" and tokens[1:2] == ["merge"] and _MERGE_DONE["git"].search(output):
        return "", "git", ""
    return None


def _npm_test_output(output: str) -> str:
    """If npm printed lifecycle boundaries, only use the test phase as evidence."""
    headers = list(_NPM_LIFECYCLE_RE.finditer(output))
    if not headers:
        return output
    test_phases = (output[match.end():headers[i + 1].start() if i + 1 < len(headers) else len(output)]
                   for i, match in enumerate(headers) if (match[1] or match[2]) == "test")
    # npm echoes the script on the first line after its heading. That isn't runner output.
    return "\n".join(re.sub(r"(?m)\A[ \t\n]*(?:> |npm notice run )[^\n]*(?:\n|$)", "", phase)
                     for phase in test_phases)


# A `;`, newline or `| tail` can hide a runner's exit code. There only an allowlisted shape is read,
# and the runner's own summary has to prove the pass. Anything not listed earns nothing.
# Only `$?` and PIPESTATUS expand; no `.`, `#` or "pass": an echo cannot spell a summary.
_SAFE_ECHO_RE: Final = re.compile(r"(?!.*(?i:pass|\bran\b|\bok\b))(?:[\w =:?\[\]|-]|\$\?|\$\{PIPESTATUS\[\d\]\})*")
_SAFE_SET_RE: Final = re.compile(r"-[euxo]+|pipefail|errexit|nounset")
_SAFE_GIT: Final = frozenset({"status", "rev-parse", "branch", "--version"})
_UNSAFE_ASSIGN_RE: Final = re.compile(r"(?:PATH|IFS|PYTEST_\w*)=")
_PLAIN_FILE_RE: Final = re.compile(r"(?!/dev/)[\w./-]+")
# Flags that still leave the runner running tests and printing its summary.
_PLAIN_RUNNER_FLAG_RE: Final = re.compile(
    r"-(?:v{1,3}|q|x|b|f|k|m|s|t|p|n|race|run|count=\d+)"
    r"|--(?:verbose|buffer|failfast|no-header|tb=(?:short|line|long)|maxfail=\d+|ignore=.+"
    r"|test|run|release|workspace|lib|all|runInBand)")
_UNITTEST_SUMMARY_RE = re.compile(r"(?m)^Ran ([1-9]\d*) tests? in [\d.]+s\n\nOK(?: \(([^)\n]*)\))?[ \t]*$")
_OTHER_SUMMARY_RES: Final = (
    re.compile(r"(?m)^(?:=+ )?(?:\d+ \w+, )*[1-9]\d* passed\b[^\n]* in [\d.]+s\b"),  # pytest
    re.compile(r"(?m)^[ \t]*Tests:?[ \t]+(?:\d+ (?:skipped|todo)[ ,|]+)*[1-9]\d* passed\b"),  # jest, vitest
)
_NODE_PASS_RE = re.compile(r"(?m)^(?:#|ℹ) pass [1-9]\d*$")
_NODE_NO_FAIL_RE = re.compile(r"(?m)^(?:#|ℹ) fail 0$")
_RUNNER_FAILURE_RE = re.compile(
    r"(?m)^(?:FAIL|FAILED)\b|\b[1-9]\d* (?:failed|errors?)\b|^not ok\b|^(?:#|ℹ) (?:fail|cancelled) [1-9]"
    r"|Required test coverage|coverage threshold|^!{3,} |(?i:permission denied|no such file or directory|command not found)|No module named|(?i:exit|rc|status)(?i: code)?[ \t]*[=:][ \t]*[1-9]")


def _shell_statements(command: str) -> list[tuple[list[str], str]] | None:
    """``(tokens, operator after)`` for a flat command line; ``None`` for anything harder to follow."""
    command = re.sub(r"\d?>&\d(?=[\s;|&]|$)", "", command.replace("\\\n", ""))
    parts: list[tuple[str, str]] = []
    buf: list[str] = []
    quote = ""
    i = 0
    while i < len(command):
        char = command[i]
        if quote != "'" and (char == "`" or command.startswith("$(", i)):
            return None
        if char == "\\" and quote != "'":
            buf.append(command[i:i + 2])
            i += 2
            continue
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char == "#" and (not buf or buf[-1][-1:].isspace()):
            end = command.find("\n", i)
            i = len(command) if end < 0 else end
            continue
        elif char in "()" or command.startswith(("<<", "||"), i):
            return None
        elif char in ";\n|&":
            operator = "&&" if command.startswith("&&", i) else char
            if operator == "&":
                return None
            parts.append(("".join(buf), ";" if operator == "\n" else operator))
            buf = []
            i += len(operator)
            continue
        buf.append(char)
        i += 1
    if quote:
        return None
    parts.append(("".join(buf), ""))
    statements: list[tuple[list[str], str]] = []
    for text, operator in parts:
        try:
            tokens = shlex.split(text)
        except ValueError:
            return None
        if not tokens:
            if operator in ("|", "&&") or (statements and statements[-1][1] in ("|", "&&")):
                return None
            continue
        statements.append((tokens, operator))
    return statements


def _keeps_summary(stage: list[str]) -> bool:
    """`tail` of at least three lines and no file operand: keeps a runner's closing summary or failure."""
    if not stage or stage[0] != "tail":
        return False
    rest = " ".join(stage[1:])
    count = re.fullmatch(r"-(?:n ?)?(\d+)", rest)
    return not rest or bool(count) and int(count[1]) >= 3


def _statuses_are_zero(echoes: list[str], output: str) -> bool:
    """Every status an `echo` printed from `$?` or PIPESTATUS reads 0."""
    for echo in echoes:
        pieces = re.split(r"\$\?|\$\{PIPESTATUS\[\d\]\}", echo)
        if len(pieces) == 1:
            continue
        printed = re.search("(?m)^" + r"(\d+)".join(map(re.escape, pieces)) + "$", output)
        if not printed or any(int(code) for code in printed.groups()):
            return False
    return True


def _proven_passes(output: str) -> int:
    """Runner summaries in the output that report a pass; 0 when any failure shows."""
    if _RUNNER_FAILURE_RE.search(output):
        return 0
    count = 0
    for ran, detail in _UNITTEST_SUMMARY_RE.findall(output):
        not_passed = sum(int(n) for n in re.findall(r"(?:skipped|expected failures)=(\d+)", detail))
        count += int(ran) > not_passed
    count += sum(len(pattern.findall(output)) for pattern in _OTHER_SUMMARY_RES)
    if _NODE_NO_FAIL_RE.search(output):
        count += len(_NODE_PASS_RE.findall(output))
    return count


def _plain_flags(core: list[str]) -> bool:
    """Every runner flag is a known one that neither skips the run nor hides its summary."""
    rest = _unwrap_runner(core)[1:]
    if rest and _basename(_unwrap_runner(core)[0]).startswith("python"):
        while rest and re.fullmatch(r"-[BbEIOPqRsSuv]+|-W.+", rest[0]):
            rest = rest[1:]
        rest = rest[2:] if rest[:1] == ["-m"] else rest
    return all(_PLAIN_RUNNER_FLAG_RE.fullmatch(t) for t in rest if t.startswith("-"))


def _classify_test_sequence(command: str, output: str) -> tuple[str, tuple[str, ...]] | None:
    """A test runner among `;`, newline, `&&` or `| tail` steps, credited only when its pass is proven."""
    statements = _shell_statements(command)
    if not statements or not any(op in (";", "|") for _, op in statements):
        return None  # a plain `&&` chain is judged above
    has_and = any(op == "&&" for _, op in statements)
    matched: list[tuple[str, tuple[str, ...]]] = []
    assigned: dict[str, str] = {}
    log_file = ""  # where a redirected runner wrote, until a later step prints it
    piped = False
    echoes: list[str] = []
    for tokens, operator in statements:
        if piped:
            if not _keeps_summary(tokens):
                return None
            piped = operator == "|"
            continue
        pairs = tokens[1:] if tokens[0] == "export" else tokens
        if pairs and all(_ENV_ASSIGN_RE.match(t) for t in pairs):
            for name, value in (t.split("=", 1) for t in pairs):
                if name in assigned or "$" in value or _UNSAFE_ASSIGN_RE.match(f"{name}="):
                    return None
                assigned[name] = value
            if operator == "|":
                return None
            continue
        core = _strip_env_prefix(tokens)
        if not core or any(_UNSAFE_ASSIGN_RE.match(t) for t in tokens[:len(tokens) - len(core)]):
            return None
        if (name := re.fullmatch(r"\$\{?(\w+)\}?", core[0])) and name[1] in assigned:
            if not _basename(assigned[name[1]]).startswith("python"):
                return None
            core = [assigned[name[1]], *core[1:]]  # `PY=/x/python` then `$PY -m unittest`
        head, args = core[0], core[1:]
        info = _segment_test_or_check(core)
        if info is not None:
            if log_file or not _plain_flags(core):
                return None
            redirects = [j for j, t in enumerate(core) if ">" in t or "<" in t]
            if redirects:
                found = re.fullmatch(r"1?>(.*)", core[redirects[0]])
                target = (found[1] or "".join(core[redirects[0] + 1:redirects[0] + 2])) if found else ""
                if len(redirects) > 1 or has_and or operator == "|" or not _PLAIN_FILE_RE.fullmatch(target):
                    return None
                log_file = target
            # Only unittest and pytest close with a summary that one broken file or package cannot leave green.
            if info[0] not in {"unittest", "pytest"} | _DIRECT_CHECK_RUNNERS:
                return None
            if info[0] not in _DIRECT_CHECK_RUNNERS:
                matched.append(info)
        elif head == "echo" and _SAFE_ECHO_RE.fullmatch(" ".join(args)):
            echoes.append(" ".join(args))
        elif log_file and head in ("cat", "tail") and args[-1:] == [log_file] and (
                args == [log_file] if head == "cat" else _keeps_summary(["tail", *args[:-1]])):
            log_file = ""
        elif log_file:
            return None  # only an echo may stand between a redirected run and the step that prints it
        elif not (
            (head == "cd" and len(args) == 1)
            or (head == "set" and args and all(_SAFE_SET_RE.fullmatch(t) for t in args))
            or (head == "git" and args and args[0] in _SAFE_GIT)
            or (_basename(head).startswith("python") and args == ["--version"])
        ):
            return None
        piped = operator == "|"
    # One runner only: a second one's summary could stand in for a hidden failure.
    if log_file or len(matched) != 1 or not _proven_passes(output) or not _statuses_are_zero(echoes, output):
        return None
    heads = "+".join(dict.fromkeys(item[0] for item in matched))
    return heads, tuple(dict.fromkeys(t for item in matched for t in item[1]))[:8]


def _only_skipped(output: str) -> bool:
    """Output that reports skips or zero tests with no passing check on a non-skip line."""
    if not output.strip():
        return False
    if _ZERO_TESTS_RE.search(output) or re.search(r"No tests? (?:files )?(?:were )?found|\A\s*[sx]+(?:\s+\[[ \d/%]+\])?\s*\Z", output):
        return True
    if _NOTHING_PASSED_RE.search(output) and not re.search(r"\b[1-9]\d* passed\b", output):
        return True
    # `pytest -qq` prints only progress marks: all skipped or xfailed has no pass among them.
    marks = "".join(re.findall(r"(?m)^([.sxXEF]+)[ \t]+\[[ \d]+%\][ \t]*$", output))
    if marks and not set(marks) & {".", "X"}:
        return True
    cargo = re.findall(r"test result: \w+\. (\d+) passed", output)
    if cargo and not any(int(n) for n in cargo):
        return True
    ran = _UNITTEST_SUMMARY_RE.findall(output)
    if ran and all(
            sum(int(n) for n in re.findall(r"(?:skipped|expected failures)=(\d+)", detail)) >= int(count)
            for count, detail in ran):
        return True  # unittest ends "OK (...)" even when none of its N tests passed
    # Explicit counts outrank individual labels: a green Node suite can contain only skipped tests.
    pass_totals = _PASS_TOTAL_RE.findall(output)
    if pass_totals and not any((tap_or_spec or junit).lstrip("0") for tap_or_spec, junit in pass_totals):
        return not (_TESTS_RAN_RE.search(output) or _GO_VERBOSE_PASS_RE.search(output))
    # Go JSON emits a package-level pass even when every test was skipped.
    go_json_seen = False
    for line in output.splitlines():
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(event, dict) and event.get("Action") in ("run", "pass", "skip"):
            go_json_seen = True
            if event.get("Action") == "pass" and isinstance(event.get("Test"), str) and event["Test"]:
                return False
    if go_json_seen:
        return not _GO_VERBOSE_PASS_RE.search(output)
    if "no tests to run" in output:  # `go test -run` that matched nothing still says ok
        if _GO_VERBOSE_PASS_RE.search(output):
            return False
        if "[no tests to run]" not in output:
            return True
        return not any(
            re.match(r"^ok\s+\S+", line) and "[no tests to run]" not in line and "[no test files]" not in line
            for line in output.splitlines())
    has_skip = False
    has_pass = False
    for line in output.splitlines():
        if _SKIP_PREFIX_RE.search(line) or _TAP_SKIP_RE.search(line) or "[no test files]" in line:
            has_skip = True
            continue
        if _SKIP_COUNT_RE.search(line):
            has_skip = True
        if _PASS_MARK_RE.search(_ZERO_PASSED_RE.sub("", line)):
            has_pass = True
    return has_skip and not has_pass


def _classify_test_or_check(command: str, *, chain_passed: bool = False) -> tuple[str, tuple[str, ...]] | None:
    """`chain_passed`: the whole `&&` chain exited 0, so each step in it did, whatever stands beside the runner."""
    segments = _split_and_segments(command)
    if not segments or _NEVER_RUNS_RE.search(command):
        return None
    matched: list[tuple[str, tuple[str, ...]]] = []
    for seg in segments:
        core = _strip_env_prefix(seg)
        if not core:
            if chain_passed:
                continue
            return None
        if core[0] in _ENDS_SHELL:
            break  # what stands before it ran, what follows did not
        if _basename(core[0]) == "cd":
            continue
        info = _segment_test_or_check(seg)
        if any(t.startswith("PYTEST_ADDOPTS=") for t in seg[:len(seg) - len(core)]):
            info = None  # the variable can turn the run into a collection or setup pass
        if info is None or _RUNS_NOTHING.intersection(core):
            if chain_passed:
                continue
            return None
        matched.append(info)
    if not matched:
        return None
    # Return the primary test/check runner and combined targets.
    heads = "+".join(dict.fromkeys(item[0] for item in matched))
    targets = tuple(dict.fromkeys(t for item in matched for t in item[1]))[:8]
    return heads, targets


def _non_cd_segments(command: str) -> list[list[str]] | None:
    segments = _split_and_segments(command)
    if not segments:
        return None
    non_cd: list[list[str]] = []
    for seg in segments:
        core = _strip_env_prefix(seg)
        if not core:
            return None
        if _basename(core[0]) == "cd":
            if non_cd:
                return None  # Only leading `cd <dir> &&` is allowed.
            continue
        non_cd.append(core)
    return non_cd


def _is_exact_single_gh_pr_create(command: str) -> bool:
    """Grant-free exact-single-``gh pr create`` classifier (no chained commands, no --dry-run)."""
    non_cd = _non_cd_segments(command)
    if not non_cd or len(non_cd) != 1:
        return False
    core = non_cd[0]
    if _basename(core[0]) != "gh":
        return False
    if "--dry-run" in core or _RUNS_NOTHING.intersection(core):
        return False
    if len(core) < 3 or core[1] != "pr" or core[2] != "create":
        return False
    return True


def _classify_git_push(command: str, output: str) -> tuple[str, str, str] | None:
    """Exact single-``git push`` classifier returning ``(repo, ref, sha)`` or ``None``."""
    non_cd = _non_cd_segments(command)
    if not non_cd or len(non_cd) != 1:
        return None
    core = non_cd[0]
    if _basename(core[0]) != "git":
        return None
    idx = 1
    while idx < len(core) and core[idx].startswith("-"):
        flag = core[idx]
        idx += 1
        if flag in {"-C", "-c", "--git-dir", "--work-tree", "--namespace"} and idx < len(core):
            idx += 1
    if idx >= len(core) or core[idx] != "push":
        return None
    push_args = core[idx + 1 :]
    if _RUNS_NOTHING.intersection(push_args) or any(tok in {"--dry-run", "-n"} for tok in push_args):
        return None

    repo = ""
    ref = ""
    sha = ""
    to_match = _GIT_PUSH_TO_RE.search(output)
    if to_match:
        repo = to_match.group(1).strip()
    sha_match = _GIT_PUSH_SHA_RE.search(output)
    if sha_match:
        sha = sha_match.group(2)
        ref = sha_match.group(4)
    else:
        new_match = _GIT_PUSH_NEW_RE.search(output)
        if not new_match:
            return None  # exit zero includes "Everything up-to-date"
        ref = new_match.group(2)
    positional = [tok for tok in push_args if not tok.startswith("-")]
    if not repo and positional:
        repo = positional[0]
    if not ref and len(positional) >= 2:
        ref = positional[1]
    return (repo or "origin", ref, sha)


def _classify_verify_command(command: str) -> str | None:
    """Return a target label for a non-trivial verification/inspection command, else ``None``."""
    non_cd = _non_cd_segments(command)
    if not non_cd:
        return None
    # Ignore any inspection after a shell builtin that ends this command chain.
    cutoff = next((i for i, part in enumerate(non_cd) if part[0] in _ENDS_SHELL), len(non_cd))
    if cutoff == 0:
        return None
    # Inspect the original arguments before unwrapping can discard a runner's
    # own --help. A genuine inspection such as git branch --list still counts.
    segment = non_cd[cutoff - 1]
    if _INFO_ONLY.intersection(segment):
        return None
    last = _unwrap_runner(segment)
    if not last:
        return None
    head = _basename(last[0])
    if head in _TRIVIAL_NOOP_COMMANDS:
        return None
    if head == "git" and len(last) >= 2 and last[1] in {"status", "diff", "log", "show", "rev-parse", "branch", "ls-files"}:
        return f"git {last[1]}"
    if head == "gh" and len(last) >= 3 and last[1] in {"pr", "run", "issue", "repo"} and last[2] in {"view", "checks", "list", "status", "diff"}:
        return f"gh {last[1]} {last[2]}"
    if head in {"curl", "http", "wget", "dig", "nc", "sqlite3", "jq", "rg", "grep", "diff"}:
        return head
    if _RUNS_NOTHING.intersection(segment):
        return None
    if head in _PYTHON_BINARIES or head.startswith("python3."):
        return head
    if head == "omh":
        return " ".join(last[:3])[:80]
    return None
