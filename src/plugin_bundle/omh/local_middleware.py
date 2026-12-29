"""Official Hermes plugin middleware for local-LLM wire safety and tool-call repair.

Standalone stdlib-only module (no ``omh.*`` imports, no network calls, no LLM
calls, no Hermes core patching). Consumes Hermes' official
``ctx.register_middleware`` surface:

1. ``llm_request``: strips unsupported ``reasoning_effort`` on non-reasoning
   local models (preventing HTTP 400s like Codestral/Devstral/Llama), clamps
   out-of-ladder efforts (e.g. ``gpt-oss`` ``xhigh`` -> ``high``), applies safe
   sampling defaults when unset (avoiding Qwen3/4 thinking ``temperature=0``
   repetition traps while respecting explicit ``reasoning_effort="off"``), and
   injects local ``num_ctx`` / ``preserve_thinking`` hints ONLY when unset on
   OpenAI-compatible ``chat_completions`` requests.
2. ``llm_execution``: wraps ``next_call()`` once and repairs leaked
   ``<tool_call>`` (or standalone-only fenced JSON) tool calls in visible
   ``content`` outside ``<think>`` blocks when local servers fail to populate
   structured ``tool_calls``. Never executes JSON embedded in prose, requires
   explicit ``arguments``/``parameters``, never mutates JSON string literals,
   and assigns unique per-repair ``tool_call_id``s.
3. ``tool_request``: normalizes built-in path and scalar arguments. For explicit
   local requests it can also constrain a Python rename and reconcile an
   existing JSON changed_paths array before host guards and approval.

In default ``auto`` mode, every middleware is a zero-cost no-op unless the
request targets a local runtime/model (``local_runtime.read_local_runtime_posture``).
Set ``OMH_LOCAL_MIDDLEWARE=off`` or ``plugins.entries.omh.settings.local_middleware: off``
to disable completely.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping
from types import SimpleNamespace
from typing import Any, Final
from urllib.parse import urlsplit

from . import cache_breaks, local_session_status
from .local_file_tools import compact_file_tools, file_step_hint, focused_edit_tools
from .local_long_horizon import (
    CHARS_PER_TOKEN,
    CONTEXT_PRESSURE_RATIO,
    build_long_horizon_guidance,
    reset_session,
)
from .local_model_profiles import DEFAULT_LOCAL_MIN_CTX, local_model_profile
from .local_patch_recovery import reset_patch_recovery
from .local_runtime import read_local_runtime_posture

# Sessions whose latest `llm_request` passed `_middleware_active`. Tool-result and
# reply hooks get no model/provider, so they gate on this set: a dict lookup and
# nothing else for every non-local session.
_ACTIVE_SESSIONS_MAX: Final = 256
_active_sessions: OrderedDict[str, None] = OrderedDict()
_active_lock = threading.Lock()


def _mark_session(session_id: str, active: bool) -> None:
    if not session_id:
        return
    with _active_lock:
        if active:
            _active_sessions[session_id] = None
            _active_sessions.move_to_end(session_id)
            if len(_active_sessions) <= _ACTIVE_SESSIONS_MAX:
                return
            retired, _ = _active_sessions.popitem(last=False)
        elif session_id in _active_sessions:
            del _active_sessions[session_id]
            retired = session_id
        else:
            return
        # A cloud hop or eviction must not resurrect old tool/test history.
        reset_session(retired)
        reset_patch_recovery(retired)


def is_local_session_active(session_id: Any) -> bool:
    """True when this session's latest LLM request ran with local middleware active."""
    sid = str(session_id or "")
    return bool(sid) and sid in _active_sessions


def reset_local_session(**kwargs: Any) -> None:
    """``on_session_finalize`` / ``on_session_reset``: drop one session's local guard state."""
    sid = str(kwargs.get("session_id") or "")
    if not sid:
        return
    with _active_lock:
        _active_sessions.pop(sid, None)
        reset_session(sid)
        reset_patch_recovery(sid)
    local_session_status.forget(**kwargs)
    cache_breaks.forget_session(**kwargs)


def _prompt_chars(messages: list[Any], tools: Any, context_limit: int) -> int:
    """Only the pressure comparison consumes this estimate. Stop once it is settled."""
    threshold = int(context_limit * CONTEXT_PRESSURE_RATIO * CHARS_PER_TOKEN)
    total = 0
    for message in messages:
        if not isinstance(message, Mapping):
            continue
        content = message.get("content")
        if isinstance(content, str):
            total += len(content)
        elif content is not None:
            total += len(json.dumps(content, ensure_ascii=False, default=str))
        if message.get("tool_calls"):
            total += len(json.dumps(message.get("tool_calls"), ensure_ascii=False, default=str))
        if total > threshold:
            return total
    return total + _tools_chars(tools)


def _tools_chars(tools: Any) -> int:
    """Serialized size of the request's ``tools`` schema (0 when absent)."""
    if not tools:
        return 0
    try:
        return len(json.dumps(tools, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return 0


def _append_guidance(messages: list[Any], guidance: str) -> list[Any]:
    """Append ``guidance`` at the tail so the cached prompt prefix stays byte-identical."""
    updated = list(messages)
    last = updated[-1] if updated else None
    if isinstance(last, Mapping) and last.get("role") in {"user", "tool"} and isinstance(last.get("content"), str):
        tail = dict(last)
        tail["content"] = f"{last['content']}\n\n{guidance}"
        updated[-1] = tail
    else:
        updated.append({"role": "user", "content": guidance})
    return updated

_THINK_CLOSED_RE: Final = re.compile(
    r"(?:<think>.*?</think>|<\|thought\|>.*?<\|thought\|>|<\|thought>.*?<thought\|>)",
    re.DOTALL | re.IGNORECASE,
)
_THINK_UNCLOSED_RE: Final = re.compile(
    r"(?:<think>|<\|thought\|>|<\|thought>).*$",
    re.DOTALL | re.IGNORECASE,
)
_TOOL_CALL_TAG_RE: Final = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.DOTALL | re.IGNORECASE)
_FENCED_JSON_RE: Final = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
# Gemma 4 native tokenized tool-call leak: `<|tool_call>call:name{arg:<|"|>val<|"|>}<tool_call|>`
_GEMMA4_CALL_RE: Final = re.compile(
    r"<\|tool_call>\s*call:([A-Za-z0-9_.:-]+)\s*(\{.*?\})\s*<tool_call\|>",
    re.DOTALL,
)
# Qwen3/Qwen4 XML tool-call leak: `<function=name><parameter=k>v</parameter></function>`
_QWEN_XML_CALL_RE: Final = re.compile(
    r"<function=([A-Za-z0-9_.:-]+)\s*>(.*?)</function>",
    re.DOTALL | re.IGNORECASE,
)
_QWEN_XML_PARAM_RE: Final = re.compile(
    r"<parameter=([A-Za-z0-9_.:-]+)\s*>(.*?)</parameter>",
    re.DOTALL | re.IGNORECASE,
)
# MiniMax / Hermes / Anthropic-style XML leak: `<invoke name="name"><parameter name="k">v</parameter></invoke>`
_INVOKE_XML_CALL_RE: Final = re.compile(
    r'<invoke\s+name=["\']([A-Za-z0-9_.:-]+)["\']\s*>(.*?)</invoke>',
    re.DOTALL | re.IGNORECASE,
)
_INVOKE_XML_PARAM_RE: Final = re.compile(
    r'<parameter\s+name=["\']([A-Za-z0-9_.:-]+)["\']\s*>(.*?)</parameter>',
    re.DOTALL | re.IGNORECASE,
)
_UNQUOTED_KEY_RE: Final = re.compile(r'([\{,]\s*)([A-Za-z_][A-Za-z0-9_-]*)(\s*:)')

_CHAT_COMPLETIONS_MODES: Final[frozenset[str]] = frozenset({"", "chat_completions"})

# Only coerce/unquote on known Hermes file/LSP/terminal tools whose schemas are fixed.
_KNOWN_PATH_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "read_file",
        "write_file",
        "patch",
        "search_files",
        "lsp_definition",
        "lsp_references",
        "lsp_rename",
        "lsp_diagnostics",
    }
)
# Safe, well-documented parameter aliases emitted by open-weight / local models
# (e.g. Claude-distilled `old_str`/`new_str`/`file_path` and Harmony `query`).
# Applied ONLY when the canonical key is absent so explicit canonical args always win.
_KNOWN_ARG_ALIASES: Final[dict[str, dict[str, str]]] = {
    "read_file": {"file_path": "path"},
    "write_file": {"file_path": "path"},
    "patch": {
        "file_path": "path",
        "old_str": "old_string",
        "oldText": "old_string",
        "old_text": "old_string",
        "new_str": "new_string",
        "newText": "new_string",
        "new_text": "new_string",
    },
    "search_files": {
        "file_path": "path",
        "directory": "path",
        "query": "pattern",
    },
    "terminal": {
        "cmd": "command",
    },
}
_KNOWN_INT_ARGS: Final[dict[str, frozenset[str]]] = {
    "read_file": frozenset({"offset", "limit", "start_line", "end_line"}),
    "search_files": frozenset({"max_results", "limit", "context"}),
    "lsp_definition": frozenset({"line", "occurrence"}),
    "lsp_references": frozenset({"line", "occurrence"}),
    "lsp_rename": frozenset({"line", "occurrence"}),
    "terminal": frozenset({"timeout"}),
}
_KNOWN_BOOL_ARGS: Final[dict[str, frozenset[str]]] = {
    "lsp_rename": frozenset({"apply"}),
    "search_files": frozenset({"case_sensitive", "include_hidden"}),
}
_PATH_ARG_KEYS: Final[frozenset[str]] = frozenset({"path", "file_path", "directory"})


def _middleware_active(
    *,
    hermes_home: object = None,
    model: object = None,
    provider: object = None,
    base_url: object = None,
) -> tuple[bool, dict[str, Any]]:
    posture = read_local_runtime_posture(
        str(hermes_home) if hermes_home else None,
        model=model,
        provider=provider,
        base_url=base_url,
    )
    mode = posture["local_middleware_mode"]
    if mode == "off":
        return False, posture
    if mode == "on":
        return True, posture
    return bool(posture["active"]), posture


def _clamp_effort(effort: str, allowed: tuple[str, ...]) -> str:
    key = effort.strip().casefold()
    if not key or not allowed or key in allowed:
        return key
    if key in {"max", "xhigh", "ultra", "high"}:
        for candidate in ("xhigh", "high", "medium", "low"):
            if candidate in allowed:
                return candidate
    if key in {"none", "off"}:
        # Keep the caller's explicit switch when a server has no advertised
        # off rung. Dropping it could also turn reasoning on by default.
        return next((rung for rung in ("off", "none") if rung in allowed), key)
    if key == "minimal":
        for candidate in ("off", "none", "low", "medium"):
            if candidate in allowed:
                return candidate
    if key == "medium":
        for candidate in ("high", "low"):
            if candidate in allowed:
                return candidate
    return allowed[0]


def _is_ollama_endpoint(provider: str, base_url: str) -> bool:
    if provider.strip().casefold() == "ollama":
        return True
    try:
        url = urlsplit(base_url if "://" in base_url else f"http://{base_url}")
        return bool(url.hostname) and url.port == 11434
    except ValueError:
        return False


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _thinking_disabled(options: Mapping[str, Any]) -> bool:
    thinking = options.get("thinking")
    return (
        options.get("think") is False
        or options.get("enable_thinking") is False
        or thinking is False
        or _mapping(thinking).get("type") == "disabled"
        or _mapping(options.get("reasoning")).get("effort") in ("off", "none")
    )


def _normalize_efforts(
    request: dict[str, Any], profile: Mapping[str, Any], changes: list[str],
) -> bool:
    """Normalize both request layers. An explicit opt-out vetoes automatic thinking hints."""
    allowed = tuple(profile.get("allowed_efforts") or ())
    supported = profile.get("supports_reasoning_effort", True)
    thinking = bool(profile.get("preserve_thinking"))
    disabled = False
    for nested, layer in ((False, request), (True, _mapping(request.get("extra_body")))):
        disabled |= _thinking_disabled(layer) or _thinking_disabled(_mapping(layer.get("chat_template_kwargs")))
        if "reasoning_effort" not in layer:
            continue
        name = "extra_" if nested else ""
        raw = layer["reasoning_effort"]
        if not supported:
            target = dict(layer) if nested else request
            del target["reasoning_effort"]
            changes.append(f"strip_{name}reasoning_effort")
        elif isinstance(raw, str) and raw.strip():
            effort = _clamp_effort(raw, allowed) if allowed else raw
            disabled |= effort.strip().casefold() in ("off", "none")
            thinking = True
            if effort == raw:
                continue
            target = dict(layer) if nested else request
            target["reasoning_effort"] = effort
            changes.append(f"clamp_{name}effort")
        else:
            continue
        if nested:
            request["extra_body"] = target
    return thinking and not disabled


def _default_chat_option(request: dict[str, Any], group: str, key: str, value: Any) -> bool:
    """Extend a single existing option group without shadowing caller data."""
    extra = _mapping(request.get("extra_body"))
    if group in request and group in extra:
        return False
    direct = group in request
    if not direct and "extra_body" in request and not isinstance(request["extra_body"], Mapping):
        return False
    options = (request if direct else extra).get(group, {})
    if not isinstance(options, Mapping) or key in options:
        return False
    extended = {**options, key: value}
    if direct:
        request[group] = extended
    else:
        request["extra_body"] = {**extra, group: extended}
    return True


def local_llm_request_middleware(
    *,
    request: Any = None,
    model: Any = "",
    provider: Any = "",
    base_url: Any = "",
    api_mode: Any = "",
    hermes_home: Any = None,
    hands_over: bool = False,
    **_kwargs: Any,
) -> dict[str, Any] | None:
    """``llm_request`` middleware: normalize wire parameters for local LLM endpoints.

    ``hands_over``: a chat that gives project work to a worker (`main_session`). It gets no note for the one who edits and tests.
    """
    if not isinstance(request, dict):
        return None
    eff_model = str(model or request.get("model") or "").strip()
    eff_provider = str(provider or "").strip()
    eff_base_url = str(base_url or "").strip()
    eff_api_mode = str(api_mode or "").strip().casefold()
    active, posture = _middleware_active(
        hermes_home=hermes_home,
        model=eff_model,
        provider=eff_provider,
        base_url=eff_base_url,
    )
    session_id = str(_kwargs.get("session_id") or "")
    _mark_session(session_id, active and not hands_over)
    if not active:
        local_session_status.forget(hermes_home=hermes_home, **_kwargs)
        return None
    local_session_status.begin_request(
        request.get("model") or model, posture, hermes_home=hermes_home, **_kwargs,
    )

    profile = local_model_profile(eff_model or posture.get("model"))
    updated = dict(request)
    changes: list[str] = []

    thinking_on = _normalize_efforts(updated, profile, changes)
    extra = _mapping(updated.get("extra_body"))
    chat = eff_api_mode in _CHAT_COMPLETIONS_MODES
    compact = None
    if chat and posture["active"] and posture["toolset_mode"] == "lean" and updated.get("tools"):
        compact = compact_file_tools(updated["tools"])
        if compact is not None:
            updated["tools"] = compact
            changes.append("compact_file_tools")
    ollama = chat and _is_ollama_endpoint(
        eff_provider or str(posture.get("provider") or ""),
        eff_base_url or str(posture.get("base_url") or ""),
    )
    option_layers = (_mapping(extra.get("options")), _mapping(updated.get("options"))) if ollama else ()

    # Keep provider-native sampling controls in place. Only guard a direct
    # Qwen zero when the request really selects thinking mode.
    table = profile.get("recommended_sampling") or {}
    sampling = table.get("thinking" if thinking_on else "non_thinking") or table.get(
        "non_thinking"
    ) or table.get("thinking") or {}
    for key in ("temperature", "top_p"):
        if key not in sampling or any(layer.get(key) is not None for layer in (extra, *option_layers)):
            continue
        existing = updated.get(key)
        if existing is None:
            updated[key] = sampling[key]
            changes.append(f"default_{key}")
        elif (key == "temperature" and thinking_on and profile.get("family") == "qwen"
              and type(existing) in (int, float) and existing == 0):
            updated[key] = sampling[key]
            changes.append("guard_qwen_zero_temp")

    hint = profile.get("preserve_thinking_kwarg")
    if chat and thinking_on and hint:
        key, value = hint
        if key not in updated and key not in extra and _default_chat_option(updated, "chat_template_kwargs", key, value):
            changes.append(f"inject_{key}")

    context_limit = posture.get("context_length")
    if type(context_limit) is not int or context_limit <= 0:
        context_limit = int(profile.get("min_recommended_ctx") or DEFAULT_LOCAL_MIN_CTX)
    if ollama:
        for layer in option_layers:
            if "num_ctx" in layer:
                requested = layer["num_ctx"]
                if type(requested) is int and requested > 0:
                    context_limit = requested
                break
        else:
            if _default_chat_option(updated, "options", "num_ctx", context_limit):
                changes.append(f"ollama_num_ctx:{context_limit}")

    # Count the tool definitions actually sent. An explicit Ollama request window
    # also governs the pressure estimate, even when smaller than config.yaml.
    messages = updated.get("messages")
    if session_id and isinstance(messages, list) and not hands_over:
        api_call_count = _kwargs.get("api_call_count")
        guidance = build_long_horizon_guidance(
            session_id,
            # The tools schema rides every request and fills the window too.
            estimated_prompt_chars=_prompt_chars(messages, updated.get("tools"), context_limit),
            context_limit_tokens=context_limit,
            # First request of a turn: a loop recorded in an earlier turn is stale.
            turn_calls=0 if isinstance(api_call_count, int) and api_call_count <= 1 else None,
        )
        if guidance:
            changes.append("long_horizon_guard")
        # One response may change multiple files. Only the complete batch can
        # supply an up-to-date inventory after the host's verification stop.
        if (type(api_call_count) is int and api_call_count > 1 and messages
                and isinstance(messages[-1], Mapping) and messages[-1].get("role") == "tool"
                and isinstance(messages[-1].get("content"), str)):
            note = local_session_status.correction_hint(hermes_home=hermes_home, **_kwargs)
            if note:
                guidance = f"{guidance}\n{note}" if guidance else note
                changes.append("refresh_changed_paths")
        if (not guidance and compact is not None and profile.get("family") == "qwen"
                and not profile.get("supports_reasoning_effort")):
            focused = os.getenv("OMH_LOCAL_FILE_EDITS") == "focused"
            guidance = file_step_hint(request, compact, messages, focused=focused)
            if guidance:
                changes.append("local_file_step")
                if focused:
                    selected = focused_edit_tools(compact, messages)
                    if selected is not None:
                        updated["tools"] = selected
                        changes.append("focused_file_edits")
        if guidance:
            updated["messages"] = _append_guidance(messages, guidance)

    if not changes:
        return None
    return {
        "request": updated,
        "source": "omh.local_middleware",
        "reason": ",".join(changes),
    }


def _strip_trailing_commas_outside_strings(text: str) -> str:
    """Remove trailing commas before ``}`` or ``]`` without mutating JSON string literals."""
    out: list[str] = []
    in_string = False
    escaped = False
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue
        if ch == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in "}]":
                i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def repair_json_text(raw: str) -> dict[str, Any] | None:
    """Parse a JSON object with string-safe syntax recovery (one missing brace, then outer trailing commas)."""
    text = raw.strip()
    if not text:
        return None
    # Avoid a Python pass over every character on the common, valid JSON path.
    try:
        parsed = json.loads(text)
    except (ValueError, RecursionError):
        pass
    else:
        return parsed if isinstance(parsed, dict) else None
    if not text.startswith("{"):
        return None
    no_trailing = _strip_trailing_commas_outside_strings(text)
    candidates = [no_trailing] if no_trailing != text else []
    if not text.endswith("}"):
        candidates.insert(0, text + "}")
        if no_trailing != text and not no_trailing.endswith("}"):
            candidates.append(no_trailing + "}")
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except (ValueError, RecursionError):
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _declared_tool_names(request: Mapping[str, Any]) -> set[str]:
    names: set[str] = set()
    extra = _mapping(request.get("extra_body"))
    forced: str | None = None
    for layer in (request, extra):
        choice = layer.get("tool_choice")
        if choice not in (None, "auto", "required"):
            if not isinstance(choice, Mapping) or choice.get("type") != "function":
                return names
            name = _mapping(choice.get("function")).get("name") or choice.get("name")
            if not isinstance(name, str) or not name or (forced and forced != name):
                return names
            forced = name
        if _mapping(layer.get("response_format")).get("type") in ("json_schema", "json_object"):
            return names
    tools = request.get("tools")
    if not isinstance(tools, list):
        return names
    for item in tools:
        if not isinstance(item, Mapping):
            continue
        fn = item.get("function")
        if isinstance(fn, Mapping) and isinstance(fn.get("name"), str) and fn["name"]:
            names.add(fn["name"])
        elif isinstance(item.get("name"), str) and item["name"]:
            names.add(item["name"])
    return names & {forced} if forced else names


def _think_spans(content: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    pos = 0
    for match in _THINK_CLOSED_RE.finditer(content):
        spans.append((match.start(), match.end()))
        pos = match.end()
    tail_match = _THINK_UNCLOSED_RE.search(content, pos)
    if tail_match is not None:
        spans.append((tail_match.start(), tail_match.end()))
    return spans


def _overlaps_spans(start: int, end: int, spans: list[tuple[int, int]]) -> bool:
    return any(start < s_end and end > s_start for s_start, s_end in spans)


def _strip_spans(content: str, spans: list[tuple[int, int]]) -> str:
    if not spans:
        return content
    ordered = sorted(spans)
    pieces: list[str] = []
    cursor = 0
    for start, end in ordered:
        if start > cursor:
            pieces.append(content[cursor:start])
        cursor = max(cursor, end)
    if cursor < len(content):
        pieces.append(content[cursor:])
    return "".join(pieces)


def _unpack_call_objects(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    """Return candidate ``{name, arguments|parameters}`` dicts from a parsed JSON object.

    Handles both single tool-call objects and batch wrappers (``{"calls": [...]}``
    or ``{"tool_calls": [...]}``) observed on Harmony/gpt-oss local models.
    """
    if sum(key in parsed for key in ("name", "calls", "tool_calls")) != 1:
        return []
    if isinstance(parsed.get("name"), str):
        return [parsed]
    for wrapper_key in ("calls", "tool_calls"):
        batch = parsed.get(wrapper_key)
        if isinstance(batch, list) and batch and all(isinstance(item, dict) for item in batch):
            return batch
    return []


def _parse_gemma4_object(raw_obj: str) -> dict[str, Any] | None:
    """Parse Gemma 4 native call body (`{path:<|"|>a.py<|"|>,limit:10}` or JSON)."""
    normalized = raw_obj.replace('<|"|>', '"').strip()
    parsed = repair_json_text(normalized)
    if isinstance(parsed, dict):
        return parsed
    # Quote unquoted keys outside string literals using a lightweight state scan.
    quoted = _quote_unquoted_json_keys(normalized)
    parsed = repair_json_text(quoted)
    return parsed if isinstance(parsed, dict) else None


def _quote_unquoted_json_keys(text: str) -> str:
    """Quote unquoted object keys without mutating content inside double-quoted strings."""
    out: list[str] = []
    in_str = False
    escaped = False
    buf: list[str] = []
    for ch in text:
        if in_str:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                if buf:
                    out.append(_UNQUOTED_KEY_RE.sub(r'\1"\2"\3', "".join(buf)))
                    buf.clear()
                in_str = True
                out.append(ch)
            else:
                buf.append(ch)
    if buf:
        out.append(_UNQUOTED_KEY_RE.sub(r'\1"\2"\3', "".join(buf)))
    return "".join(out)


def _coerce_xml_param_value(raw: str) -> Any:
    stripped = raw.strip()
    if not stripped:
        return ""
    if stripped in {"true", "false", "null"} or stripped[0] in {"{", "["} or re.fullmatch(r"-?\d+(?:\.\d+)?", stripped):
        try:
            return json.loads(stripped)
        except (ValueError, RecursionError):
            return stripped
    return stripped


def _extract_dialect_tool_calls(
    content: str,
    allowed_tools: set[str],
    think_spans: list[tuple[int, int]],
    nonce: str,
) -> tuple[list[dict[str, Any]], list[tuple[int, int]]]:
    """Extract leaked Gemma 4, Qwen XML, or `<invoke>` tool calls outside think spans."""
    extracted: list[dict[str, Any]] = []
    remove_spans: list[tuple[int, int]] = []
    seq = 0

    for m in _GEMMA4_CALL_RE.finditer(content):
        if _overlaps_spans(m.start(), m.end(), think_spans):
            continue
        name = m.group(1).strip()
        if name not in allowed_tools:
            continue
        parsed_args = _parse_gemma4_object(m.group(2))
        if parsed_args is None:
            continue
        seq += 1
        extracted.append(
            {
                "id": f"omh_repaired_{nonce}_{seq}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(parsed_args, ensure_ascii=False)},
            }
        )
        remove_spans.append((m.start(), m.end()))
    if extracted:
        return extracted, remove_spans

    for call_re, param_re in (
        (_QWEN_XML_CALL_RE, _QWEN_XML_PARAM_RE),
        (_INVOKE_XML_CALL_RE, _INVOKE_XML_PARAM_RE),
    ):
        for m in call_re.finditer(content):
            if _overlaps_spans(m.start(), m.end(), think_spans):
                continue
            name = m.group(1).strip()
            if name not in allowed_tools:
                continue
            body = m.group(2)
            args: dict[str, Any] = {}
            cursor = 0
            for pm in param_re.finditer(body):
                key = pm.group(1).strip()
                if key in args or body[cursor:pm.start()].strip():
                    return [], []
                args[key] = _coerce_xml_param_value(pm.group(2))
                cursor = pm.end()
            if body[cursor:].strip():
                return [], []
            seq += 1
            extracted.append(
                {
                    "id": f"omh_repaired_{nonce}_{seq}",
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
                }
            )
            remove_spans.append((m.start(), m.end()))
        if extracted:
            return extracted, remove_spans

    return [], []


def extract_leaked_tool_calls(content: str, allowed_tools: set[str]) -> tuple[list[dict[str, Any]], str]:
    """Extract leaked ``<tool_call>``, Gemma 4, Qwen XML, ``<invoke>``, or standalone JSON tool calls outside think blocks."""
    if not allowed_tools or not content or not content.lstrip().startswith(("<", "{", "```")):
        return [], content
    think_spans = _think_spans(content)
    nonce = secrets.token_hex(4)

    # First try explicit open-weight markup dialects (Gemma 4, Qwen XML, <invoke>)
    # before JSON fallback so `<tool_call><function=...>...</function></tool_call>`
    # also parses cleanly.
    dialect_calls, dialect_spans = _extract_dialect_tool_calls(content, allowed_tools, think_spans, nonce)
    if dialect_calls:
        # Never promote examples or the recognized subset of a mixed batch.
        remaining = _strip_spans(content, think_spans + dialect_spans)
        if re.sub(r"<tool_call>\s*</tool_call>", "", remaining, flags=re.IGNORECASE).strip():
            return [], content
        return dialect_calls, "".join(content[a:b] for a, b in think_spans).strip()

    tag_matches = [
        m for m in _TOOL_CALL_TAG_RE.finditer(content) if not _overlaps_spans(m.start(), m.end(), think_spans)
    ]

    candidate_spans: list[tuple[int, int, str]] = []
    if tag_matches:
        if _strip_spans(content, think_spans + [m.span() for m in tag_matches]).strip():
            return [], content
        candidate_spans = [(m.start(), m.end(), m.group(1)) for m in tag_matches]
    else:
        # Fenced JSON fallback ONLY when the entire non-think visible text consists strictly
        # of fenced JSON block(s) and whitespace (never prose containing an example snippet).
        fenced = [
            m for m in _FENCED_JSON_RE.finditer(content) if not _overlaps_spans(m.start(), m.end(), think_spans)
        ]
        if fenced:
            outside_all = _strip_spans(content, think_spans + [(m.start(), m.end()) for m in fenced])
            if outside_all.strip():
                return [], content
            candidate_spans = [(m.start(), m.end(), m.group(1)) for m in fenced]
        else:
            # Bare standalone JSON fallback (e.g. gpt-oss emitting `{"calls": [...]}` directly
            # as visible content with no fence and no surrounding prose).
            visible_only = _strip_spans(content, think_spans).strip()
            if not (visible_only.startswith("{") and visible_only.endswith("}")):
                return [], content
            start_idx = content.rfind(visible_only)
            if start_idx < 0 or _overlaps_spans(start_idx, start_idx + len(visible_only), think_spans):
                return [], content
            candidate_spans = [(start_idx, start_idx + len(visible_only), visible_only)]

    extracted: list[dict[str, Any]] = []
    remove_spans: list[tuple[int, int]] = []
    seq = 0

    for span_start, span_end, raw_json in candidate_spans:
        parsed = repair_json_text(raw_json)
        if not isinstance(parsed, dict):
            return [], content
        items = _unpack_call_objects(parsed)
        if not items:
            return [], content
        span_extracted: list[dict[str, Any]] = []
        for item in items:
            name = item.get("name")
            if not isinstance(name, str) or name not in allowed_tools:
                return [], content
            # Require explicit `arguments` or `parameters` so schema/doc JSON objects never execute.
            if ("arguments" in item) == ("parameters" in item) or "calls" in item or "tool_calls" in item:
                return [], content
            raw_args = item.get("arguments", item.get("parameters"))
            if isinstance(raw_args, str):
                repaired_args = repair_json_text(raw_args)
                if repaired_args is None:
                    return [], content
                args_str = json.dumps(repaired_args, ensure_ascii=False)
            elif isinstance(raw_args, dict):
                args_str = json.dumps(raw_args, ensure_ascii=False)
            else:
                return [], content
            seq += 1
            span_extracted.append(
                {
                    "id": f"omh_repaired_{nonce}_{seq}",
                    "type": "function",
                    "function": {"name": name, "arguments": args_str},
                }
            )
        if span_extracted:
            extracted.extend(span_extracted)
            remove_spans.append((span_start, span_end))

    if not extracted:
        return [], content
    cleaned = _strip_spans(content, remove_spans).strip()
    return extracted, cleaned


def _field(obj: Any, key: str) -> Any:
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


_DSML_OPEN = re.compile(r"<([|｜])DSML\1\s*tool_calls>\s*")
_DSML_INVOKE = re.compile(r'<([|｜])DSML\1\s*invoke\s+name="([A-Za-z0-9_.:-]+)">\s*')
_DSML_PARAM = re.compile(
    r'<([|｜])DSML\1\s*parameter\s+name="([A-Za-z0-9_.:-]+)"\s+string="(true|false)">'
    r'([^<]*)</\1DSML\1\s*parameter>\s*'
)
_DSML_END = re.compile(r"</([|｜])DSML\1\s*invoke>\s*")
_DSML_CLOSE = re.compile(r"</([|｜])DSML\1\s*tool_calls>")


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate argument key")
    return result


def _deepseek_calls(text: str, allowed: set[str]) -> list[dict[str, Any]]:
    """Consume a single DSML envelope left to right. Never recover a subset."""
    if not allowed or len(text) > 131_072:
        return []
    start = _DSML_OPEN.match(text)
    if not start:
        return []
    pipe, pos = start[1], start.end()
    calls = []
    nonce = secrets.token_hex(4)
    while invoke := _DSML_INVOKE.match(text, pos):
        name = invoke[2]
        if invoke[1] != pipe or name not in allowed or name == "_i" or len(calls) >= 32:
            return []
        pos = invoke.end()
        args: dict[str, Any] = {}
        while param := _DSML_PARAM.match(text, pos):
            delimiter, key, literal, raw = param.groups()
            if delimiter != pipe or key in args:
                return []
            try:
                args[key] = raw if literal == "true" else json.loads(raw, object_pairs_hook=_unique_json_object)
            except (ValueError, RecursionError):
                return []
            pos = param.end()
        end = _DSML_END.match(text, pos)
        if not end or end[1] != pipe:
            return []
        pos = end.end()
        try:
            arguments = json.dumps(args, allow_nan=False)
        except (ValueError, RecursionError):
            return []
        calls.append({
            "id": f"omh_repaired_{nonce}_{len(calls) + 1}", "type": "function",
            "function": {"name": name, "arguments": arguments},
        })
    close = _DSML_CLOSE.fullmatch(text, pos)
    return calls if close and close[1] == pipe else []


def _repair_response_object(response: Any, request: Mapping[str, Any]) -> Any:
    if response is None or not request.get("tools"):
        return response
    choices = _field(response, "choices")
    if choices and (not isinstance(choices, list) or len(choices) != 1):
        return response
    choice = choices[0] if choices else None
    message = _field(response, "assistant_message") or _field(choice, "message")
    if message is None or _field(message, "tool_calls") or _field(message, "function_call"):
        return response
    content = _field(message, "content")
    # Ordinary answers bypass schema traversal, ID generation and dialect regexes.
    if not isinstance(content, str) or not content.lstrip().startswith(("<", "{", "```")):
        return response
    if _field(message, "role") not in (None, "assistant"):
        return response
    for part in (response, choice, message):
        if (_field(part, "error") or _field(part, "refusal")
                or _field(part, "finish_reason") not in (None, "stop", "tool_calls")
                or _field(part, "stop_reason") not in (None, "stop", "end_turn", "tool_use")
                or _field(part, "status") not in (None, "ok", "success", "completed")):
            return response
    allowed = _declared_tool_names(request)
    if content.lstrip().startswith(("<|DSML|", "<｜DSML｜")):
        if local_model_profile(request.get("model"))["family"] != "deepseek":
            return response
        repaired, cleaned = _deepseek_calls(content.strip(), allowed), ""
    else:
        repaired, cleaned = extract_leaked_tool_calls(content, allowed)
    if not repaired:
        return response
    if len(repaired) > 1 and (
        request.get("parallel_tool_calls") is False
        or _mapping(request.get("extra_body")).get("parallel_tool_calls") is False
    ):
        return response
    if isinstance(message, dict):
        message["tool_calls"] = repaired
        message["content"] = cleaned or None
        return response
    try:
        call_objs = [
            SimpleNamespace(
                id=item["id"],
                type=item["type"],
                function=SimpleNamespace(
                    name=item["function"]["name"],
                    arguments=item["function"]["arguments"],
                ),
            )
            for item in repaired
        ]
        setattr(message, "content", cleaned or None)
        try:
            setattr(message, "tool_calls", call_objs)
        except (AttributeError, TypeError, ValueError):
            setattr(message, "content", content)
    except (AttributeError, TypeError, ValueError):
        return response
    return response


def local_llm_execution_middleware(
    *,
    request: Any = None,
    next_call: Callable[..., Any],
    model: Any = "",
    provider: Any = "",
    base_url: Any = "",
    hermes_home: Any = None,
    **_kwargs: Any,
) -> Any:
    """``llm_execution`` middleware: single-use ``next_call()`` wrapper with self-healing tool-call repair."""
    current = local_session_status.current_request(hermes_home=hermes_home, **_kwargs)
    failed = True
    try:
        response = next_call()
        failed = False
    finally:
        if failed:
            local_session_status.record_response(current, None, failed=True)
    if not isinstance(request, Mapping):
        return response
    eff_model = str(model or request.get("model") or "").strip()
    active, _posture = _middleware_active(
        hermes_home=hermes_home,
        model=eff_model,
        provider=provider,
        base_url=base_url,
    )
    if not active:
        return response
    local_session_status.record_response(current, response)
    return _repair_response_object(response, request)


def local_tool_request_middleware(
    *,
    tool_name: Any = "",
    args: Any = None,
    model: Any = None,
    provider: Any = None,
    base_url: Any = None,
    hermes_home: Any = None,
    **_kwargs: Any,
) -> dict[str, Any] | None:
    """``tool_request`` middleware: normalize known path/scalar glitches on built-in file/LSP tools."""
    name = str(tool_name or "").strip()
    if not name or not isinstance(args, dict):
        return None
    if not args or (name not in _KNOWN_PATH_TOOLS and name not in _KNOWN_INT_ARGS and name not in _KNOWN_BOOL_ARGS):
        if is_local_session_active(_kwargs.get("session_id")):
            local_session_status.prepare_edit(name, args, hermes_home=hermes_home, **_kwargs)
        return None
    active, _posture = _middleware_active(
        hermes_home=hermes_home,
        model=model,
        provider=provider,
        base_url=base_url,
    )
    if active:
        # A tool call can reach us before this process saw the session's LLM request
        # (a restart between the reply and its tool calls); mark it so the result hooks
        # still apply the local guards. Never unmark here: tool hooks carry no model.
        _mark_session(str(_kwargs.get("session_id") or ""), True)
    if not active:
        return None

    int_keys = _KNOWN_INT_ARGS.get(name, frozenset())
    bool_keys = _KNOWN_BOOL_ARGS.get(name, frozenset())
    unwrap_paths = name in _KNOWN_PATH_TOOLS

    updated = dict(args)
    changes: list[str] = []

    # Normalize well-known parameter aliases on built-in file tools before type/path checks.
    aliases = _KNOWN_ARG_ALIASES.get(name)
    if aliases:
        for alias_key, canonical_key in aliases.items():
            if alias_key in updated and canonical_key not in updated:
                updated[canonical_key] = updated.pop(alias_key)
                changes.append(f"alias:{alias_key}->{canonical_key}")

    # `search_files(target="files", pattern="")` is a common local-model file-listing glitch.
    if name == "search_files":
        target_val = str(updated.get("target") or "").strip().casefold()
        if target_val == "files" and not str(updated.get("pattern") or "").strip():
            updated["pattern"] = "*"
            changes.append("default_files_pattern")

    for key, value in list(updated.items()):
        if not isinstance(value, str):
            continue
        stripped = value.strip()
        if (
            unwrap_paths
            and key in _PATH_ARG_KEYS
            and len(stripped) >= 2
            and stripped[0] == stripped[-1]
            and stripped[0] in {"`", "'", '"'}
        ):
            updated[key] = stripped[1:-1].strip()
            changes.append(f"unquote:{key}")
            continue
        if key in int_keys and re.fullmatch(r"-?\d+", stripped):
            updated[key] = int(stripped)
            changes.append(f"int:{key}")
            continue
        if key in bool_keys and stripped.casefold() in {"true", "false"}:
            updated[key] = stripped.casefold() == "true"
            changes.append(f"bool:{key}")

    repair = local_session_status.prepare_edit(name, updated, hermes_home=hermes_home, **_kwargs)
    if repair:
        updated, reason = repair
        changes.append(reason)
    if not changes:
        return None
    return {
        "args": updated,
        "source": "omh.local_middleware",
        "reason": ",".join(changes),
    }
