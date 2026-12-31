"""KV-cache-safe Epoch Observation-Masking ``ContextEngine`` for local LLMs.

Implements the JetBrains Research (*The Complexity Trap*) + OpenHands amortized
forgetting pattern inside Hermes' official ``register_context_engine`` surface
without patching Hermes core and with ZERO extra LLM summarization calls:

1. **Epoch Observation Masking (KV-cache friendly):** Leaves messages untouched
   while utilization is below ``EPOCH_MASK_RATIO`` (0.65) to preserve the local
   cache prefix. When utilization crosses 0.65, deterministically
   masks verbose ``role == "tool"`` outputs older than ``protect_last_n`` turns
   (and strictly before ``turn_start``) in ONE batch epoch (preserving
   assistant reasoning, tool calls, stopping signals, exit codes, and
   spill-file pointers). Prefer exact duplicate removal and run-length
   folding of repeated diagnostic blocks if those alone relieve pressure.
2. **Zero-LLM Emergency Trim:** Only if masked messages still exceed
   ``FALLBACK_COMPRESS_RATIO`` (0.85) or on explicit ``force=True``, trims
   oldest non-protected middle turns into a deterministic ``[OMH context digest]``
   note while preserving assistant ``tool_calls`` ↔ ``tool`` pairing at both
   head and tail boundaries.

Standalone stdlib-only: ``build_local_context_engine(base_cls)`` binds the
Hermes ``ContextEngine`` ABC dynamically from the caller (``__init__.py``) so
this module imports cleanly even when ``agent.context_engine`` is absent.
"""

from __future__ import annotations

import copy
import json
import re
from importlib import import_module
from typing import Any, Final

CONTEXT_ENGINE_NAME: Final = "omh_local"
EPOCH_MASK_RATIO: Final = 0.65
FALLBACK_COMPRESS_RATIO: Final = 0.85
DEFAULT_MIN_MASK_CHARS: Final = 600
MASKED_PREFIX: Final = "[OMH masked tool output:"
_SPILL_PATH_RE: Final = re.compile(r"saved to (\S+out-[a-f0-9]+\.log)")


def estimate_messages_tokens(messages: list[dict[str, Any]]) -> int:
    """Fast deterministic char/4 token estimate for OpenAI-format message lists."""
    total_chars = 0
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if isinstance(content, str):
            total_chars += len(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    total_chars += len(part["text"])
        tool_calls = msg.get("tool_calls")
        if isinstance(tool_calls, list):
            for call in tool_calls:
                if isinstance(call, dict):
                    fn = call.get("function")
                    if isinstance(fn, dict):
                        total_chars += len(str(fn.get("name") or "")) + len(str(fn.get("arguments") or ""))
    return max(0, total_chars // 4)


def _summarize_masked_tool_output(msg: dict[str, Any], content: str) -> str:
    tool_name = str(msg.get("name") or "tool")
    lines = content.count("\n") + 1 if "\n" in content else 1
    chars = len(content)
    details: list[str] = [f"{lines} lines", f"{chars:,} chars"]
    try:
        parsed = json.loads(content) if content.lstrip().startswith("{") else None
    except (ValueError, TypeError, RecursionError):
        parsed = None
    if isinstance(parsed, dict):
        if "exit_code" in parsed:
            details.append(f"exit={parsed['exit_code']}")
        if "status" in parsed and parsed["status"]:
            details.append(f"status={parsed['status']}")
        if "error" in parsed and parsed["error"]:
            err_lines = str(parsed["error"]).strip().splitlines()
            if err_lines:
                details.append(f"error={err_lines[0][:80]}")
    spill = _SPILL_PATH_RE.search(content) if "saved to " in content else None
    if spill:
        details.append(f"spill={spill.group(1)}")
    return f"{MASKED_PREFIX} {tool_name} ({', '.join(details)}); re-read if needed]"


def _middle_indices(
    messages: list[dict[str, Any]], protect_first_n: int, protect_last_n: int,
) -> list[int]:
    """Move both cuts outside parallel tool runs, even across system rows."""
    indices = [i for i, row in enumerate(messages) if isinstance(row, dict) and row.get("role") != "system"]
    first = max(0, int(protect_first_n))
    end = len(indices) - max(0, int(protect_last_n))
    while 0 < first < end and messages[indices[first]].get("role") == "tool":
        first += 1
    while first < end < len(indices) and messages[indices[end]].get("role") == "tool":
        end -= 1
    return indices[first:end] if first < end else []


def _fold_repeated_blocks(text: str) -> str | None:
    """Fold consecutive diagnostic blocks, keeping all differing text verbatim."""
    # Leave structured results and ambiguous whitespace prefixes alone.
    prefix = text[:64].lstrip()
    if not prefix or prefix.startswith(("{", "[")):
        return None
    # Look at a bounded number of line starts, even for multi-megabyte logs.
    # A short period often means indentation. A prefix hit alone is never
    # evidence: compare every full block before replacing any of them.
    parts: list[str] = []
    cursor = start = 0
    for _ in range(8):
        if len(text) - start < DEFAULT_MIN_MASK_CHARS:
            break
        match = text.find(text[start:start + 32], start + 1, start + 1024 + 32)
        width = match - start
        if width >= 32 and text[match - 1].isspace():
            block = text[start:match]
            end = match
            while text.startswith(block, end):
                end += width
            copies = (end - start) // width
            if copies >= 3 and end - match >= DEFAULT_MIN_MASK_CHARS:
                parts.extend((text[cursor:start], f"[OMH ×{copies}]\n{block}[/×]\n"))
                cursor = start = end
                continue
        newline = text.find("\n", start, start + 1024)
        if newline < 0:
            break
        start = newline + 1
    if not parts:
        return None
    parts.append(text[cursor:])
    return "".join(parts)


def mask_old_tool_observations(
    messages: list[dict[str, Any]],
    *,
    protect_first_n: int = 3,
    protect_last_n: int = 6,
    min_mask_chars: int = DEFAULT_MIN_MASK_CHARS,
    turn_start: int | None = None,
    reclaim_chars: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """Condense exact repeats before masking unique results. Never edit source rows."""
    if turn_start is not None and not (
        type(turn_start) is int and 0 <= turn_start < len(messages)
        and isinstance(messages[turn_start], dict) and messages[turn_start].get("role") == "user"
    ):
        # Hermes sends -1 if the active user row could not be reanchored.
        return messages, 0
    middle = _middle_indices(messages, protect_first_n, protect_last_n)
    if not middle or (turn_start is not None and turn_start <= middle[0]):
        return messages, 0

    end = middle[-1] + 1 if turn_start is None else min(turn_start, middle[-1] + 1)
    candidates: list[int] = []
    seen: dict[tuple[str, int, str], str] = {}
    condensed: dict[int, str] = {}
    duplicate_note = f"{MASKED_PREFIX} duplicated below]"
    # Newer observations, including protected ones, can prove an older copy
    # redundant. Only the eligible middle can ever be rewritten.
    check_duplicates = reclaim_chars > 0
    for idx in range(len(messages) - 1 if check_duplicates else end - 1, middle[0] - 1, -1):
        msg = messages[idx]
        if not isinstance(msg, dict) or msg.get("role") != "tool":
            continue
        content = msg.get("content")
        if not isinstance(content, str) or len(content) < min_mask_chars or content.startswith(MASKED_PREFIX):
            continue
        if idx < end:
            candidates.append(idx)
        if check_duplicates:
            name = msg.get("name")
            if not isinstance(name, str) or not name:
                continue
            # Avoid hashing every large output. Compare the entire text on
            # a prefix hit, using a full key for distinct colliding outputs.
            key = name, len(content), content[:64]
            newer = seen.get(key)
            if newer is not None and newer != content:
                key = name, len(content), content
                newer = seen.get(key)
            if idx < end and newer is not None and len(content) > len(duplicate_note):
                condensed[idx] = duplicate_note
                reclaim_chars -= len(content) - len(duplicate_note)
            else:
                seen[key] = content
                if idx < end and len(content) >= 2 * DEFAULT_MIN_MASK_CHARS:
                    folded = _fold_repeated_blocks(content)
                    if folded is not None:
                        condensed[idx] = folded
                        reclaim_chars -= len(content) - len(folded)

    if condensed and reclaim_chars <= 0:
        result = messages.copy()
        for old, replacement in condensed.items():
            result[old] = {**messages[old], "content": replacement}
        return result, len(condensed)

    result = messages
    masked = 0
    for idx in candidates:
        msg = messages[idx]
        stub = _summarize_masked_tool_output(msg, msg["content"])
        if len(stub) < len(msg["content"]):
            if result is messages:
                result = messages.copy()
            result[idx] = {**msg, "content": stub}
            masked += 1
    return result, masked


def trim_middle_messages_deterministically(
    messages: list[dict[str, Any]],
    *,
    protect_first_n: int = 3,
    protect_last_n: int = 6,
    focus_topic: str | None = None,
) -> list[dict[str, Any]]:
    """Fallback zero-LLM compression: drop middle turns while preserving tool_calls/tool pairing."""
    dropped_indices = _middle_indices(messages, protect_first_n, protect_last_n)
    if not dropped_indices:
        return messages
    # In a long single turn the latest user request may precede the entire
    # protected tail. Retain the request while allowing old steps to shrink.
    latest_user = next(
        (i for i in range(len(messages) - 1, -1, -1)
         if isinstance(messages[i], dict) and messages[i].get("role") == "user"),
        -1,
    )
    rescued_request = dropped_indices[0] <= latest_user <= dropped_indices[-1]
    if rescued_request:
        dropped_indices.remove(latest_user)
        if not dropped_indices:
            return messages

    tool_counts: dict[str, int] = {}
    for idx in dropped_indices:
        msg = messages[idx]
        if isinstance(msg, dict) and msg.get("role") == "tool":
            tname = str(msg.get("name") or "tool")
            tool_counts[tname] = tool_counts.get(tname, 0) + 1
    tools_note = (
        "; tools used: " + ", ".join(f"{k}x{v}" for k, v in sorted(tool_counts.items())[:10])
        if tool_counts
        else ""
    )
    focus_note = f"; focus={focus_topic.strip()[:80]}" if isinstance(focus_topic, str) and focus_topic.strip() else ""
    # Preserve the existing prompt format when the recent tail already
    # includes the request. Use a compact marker when we retain that row
    # separately, so the added instruction has room in the window.
    digest = (
        f"[OMH context digest: {len(dropped_indices)} omitted{tools_note}{focus_note}]"
        if rescued_request else
        f"[OMH context digest: {len(dropped_indices)} earlier messages compacted without extra LLM call"
        f"{tools_note}{focus_note}. Continue from the recent turns below.]"
    )
    digest_msg = {
        # Never make the digest look like a newer request than the user's.
        "role": "assistant" if 0 <= latest_user < dropped_indices[0] else "user",
        "content": digest,
    }

    dropped = [messages[i] for i in dropped_indices]
    if estimate_messages_tokens(dropped) <= estimate_messages_tokens([digest_msg]):
        return messages

    output: list[dict[str, Any]] = []
    inserted = False
    first_dropped = dropped_indices[0]
    dropped_set = set(dropped_indices)
    for idx, msg in enumerate(messages):
        if idx in dropped_set:
            if not inserted and idx == first_dropped:
                output.append(digest_msg)
                inserted = True
            continue
        output.append(msg)
    return output


class _LocalContextEngineMixin:
    """Mixin implementing Hermes ``ContextEngine`` methods with deepcopy-safe state."""

    threshold_percent: float = FALLBACK_COMPRESS_RATIO
    protect_first_n: int = 3
    protect_last_n: int = 6
    emit_automatic_compaction_status: bool = False

    def __init__(self, *, context_length: int = 32_768) -> None:
        self.last_prompt_tokens: int = 0
        self.last_completion_tokens: int = 0
        self.last_total_tokens: int = 0
        self.context_length: int = max(4_096, int(context_length))
        self.threshold_tokens: int = int(self.context_length * self.threshold_percent)
        self.compression_count: int = 0
        self.masked_epoch_count: int = 0
        self.total_observations_masked: int = 0
        self.model: str = ""
        self.provider: str = ""

    def __deepcopy__(self, memo: dict[int, Any]) -> Any:
        cls = self.__class__
        clone = cls.__new__(cls)
        memo[id(self)] = clone
        for key, value in self.__dict__.items():
            setattr(clone, key, copy.deepcopy(value, memo))
        return clone

    @property
    def name(self) -> str:
        return CONTEXT_ENGINE_NAME

    def update_model(
        self,
        model: str,
        context_length: int,
        base_url: str = "",
        api_key: str = "",
        provider: str = "",
        api_mode: str = "",
    ) -> None:
        self.model = str(model or "")
        self.provider = str(provider or "")
        if isinstance(context_length, int) and context_length > 0:
            self.context_length = context_length
            self.threshold_tokens = int(self.context_length * self.threshold_percent)

    def update_from_response(self, usage: dict[str, Any]) -> None:
        if not isinstance(usage, dict):
            return
        self.last_prompt_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
        self.last_completion_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
        self.last_total_tokens = int(
            usage.get("total_tokens") or (self.last_prompt_tokens + self.last_completion_tokens)
        )

    def _epoch_mask_threshold(self) -> int:
        return int(self.context_length * EPOCH_MASK_RATIO)

    def should_compress(self, prompt_tokens: int | None = None) -> bool:
        tokens = self.last_prompt_tokens if prompt_tokens is None else int(prompt_tokens)
        return tokens >= self.threshold_tokens and self.threshold_tokens > 0

    def should_compress_info(self, prompt_tokens: int | None = None) -> tuple[bool, str | None]:
        due = self.should_compress(prompt_tokens)
        return due, ("threshold_reached" if due else None)

    def should_compress_preflight(self, messages: list[dict[str, Any]]) -> bool:
        return estimate_messages_tokens(messages) >= self.threshold_tokens

    def has_content_to_compress(self, messages: list[dict[str, Any]]) -> bool:
        return bool(_middle_indices(messages, self.protect_first_n, self.protect_last_n))

    def prune_tool_results_only(
        self,
        messages: list[dict[str, Any]],
        current_tokens: int | None = None,
        *,
        turn_start: int | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """Epoch observation masking: triggers once utilization crosses 65% to protect local KV cache."""
        tokens = (
            current_tokens
            if isinstance(current_tokens, int) and current_tokens > 0
            else estimate_messages_tokens(messages)
        )
        epoch_threshold = self._epoch_mask_threshold()
        if tokens < epoch_threshold:
            return messages, 0
        masked_messages, count = mask_old_tool_observations(
            messages,
            protect_first_n=self.protect_first_n,
            protect_last_n=self.protect_last_n,
            turn_start=turn_start,
            reclaim_chars=(tokens - epoch_threshold + 1) * 4,
        )
        if count > 0:
            self.masked_epoch_count += 1
            self.total_observations_masked += count
            self.last_prompt_tokens = estimate_messages_tokens(masked_messages)
        return masked_messages, count

    def compress(
        self,
        messages: list[dict[str, Any]],
        current_tokens: int | None = None,
        focus_topic: str | None = None,
        force: bool = False,
        memory_context: str = "",
    ) -> list[dict[str, Any]]:
        """Automatic compression needs pressure. Forced compression may trim even below threshold."""
        reclaim_chars = 0
        tokens = current_tokens if isinstance(current_tokens, int) and current_tokens > 0 else 0
        if not force:
            tokens = tokens or estimate_messages_tokens(messages)
            epoch_threshold = self._epoch_mask_threshold()
            if tokens < epoch_threshold:
                return messages
            trigger = self.threshold_tokens if tokens >= self.threshold_tokens else epoch_threshold
            reclaim_chars = (tokens - trigger + 1) * 4
        masked_messages, count = mask_old_tool_observations(
            messages,
            protect_first_n=self.protect_first_n,
            protect_last_n=self.protect_last_n,
            reclaim_chars=reclaim_chars,
        )
        if count > 0:
            self.masked_epoch_count += 1
            self.total_observations_masked += count
            est_after_mask = estimate_messages_tokens(masked_messages)
            if not force and est_after_mask < self.threshold_tokens:
                self.compression_count += 1
                self.last_prompt_tokens = est_after_mask
                return masked_messages

        elif not force and tokens < self.threshold_tokens:
            return messages

        trimmed = trim_middle_messages_deterministically(
            masked_messages,
            protect_first_n=self.protect_first_n,
            protect_last_n=self.protect_last_n,
            focus_topic=focus_topic,
        )
        if trimmed is not messages:
            self.compression_count += 1
        self.last_prompt_tokens = estimate_messages_tokens(trimmed)
        return trimmed

    def on_session_start(self, session_id: str, **_kwargs: Any) -> None:
        return None

    def on_session_end(self, session_id: str, messages: list[dict[str, Any]]) -> None:
        return None

    def on_session_reset(self) -> None:
        self.last_prompt_tokens = 0
        self.last_completion_tokens = 0
        self.last_total_tokens = 0
        self.compression_count = 0
        self.masked_epoch_count = 0
        self.total_observations_masked = 0

    def get_status(self) -> dict[str, Any]:
        usage_pct = (
            round((self.last_prompt_tokens / self.context_length) * 100.0, 1)
            if self.context_length > 0
            else 0.0
        )
        return {
            "name": self.name,
            "last_prompt_tokens": self.last_prompt_tokens,
            "threshold_tokens": self.threshold_tokens,
            "usage_percent": usage_pct,
            "context_length": self.context_length,
            "epoch_mask_ratio": EPOCH_MASK_RATIO,
            "threshold_percent": self.threshold_percent,
            "compression_count": self.compression_count,
            "masked_epoch_count": self.masked_epoch_count,
            "total_observations_masked": self.total_observations_masked,
        }


def build_local_context_engine(base_cls: type[Any] | None = None, *, context_length: int = 32_768) -> Any:
    """Instantiate an ``OmhLocalContextEngine`` inheriting from Hermes' ``ContextEngine`` when supplied."""
    if base_cls is None:
        return _LocalContextEngineMixin(context_length=context_length)

    class OmhLocalContextEngine(_LocalContextEngineMixin, base_cls):  # type: ignore[misc, valid-type]
        pass

    return OmhLocalContextEngine(context_length=context_length)


def register_local_context_engine(ctx: object, *, read_posture: object) -> None:
    """Register OMH's KV-cache-safe epoch observation-masking ContextEngine only when explicitly selected.

    Hermes allows only ONE plugin ContextEngine globally. Never squat the slot
    unless ``context.engine: omh_local`` is configured in ``config.yaml`` or
    ``OMH_LOCAL_CONTEXT_ENGINE=on`` / ``local_context_engine: on`` is set.
    """
    if not callable(getattr(ctx, "register_context_engine", None)):
        return
    if not callable(read_posture):
        return
    posture = read_posture()
    if not isinstance(posture, dict):
        return
    mode = posture.get("local_context_engine_mode")
    selected_engine = str(posture.get("context_engine") or "").strip().casefold()
    if mode == "off" or (mode != "on" and selected_engine != "omh_local"):
        return
    try:
        ce_mod = import_module("agent.context_engine")
        base_cls = getattr(ce_mod, "ContextEngine", None)
    except ModuleNotFoundError:
        return
    if base_cls is None:
        return
    ctx_len = posture["context_length"] if isinstance(posture.get("context_length"), int) else 32_768
    try:
        ctx.register_context_engine(build_local_context_engine(base_cls, context_length=ctx_len))  # type: ignore[attr-defined]
    except (TypeError, ValueError):
        return
