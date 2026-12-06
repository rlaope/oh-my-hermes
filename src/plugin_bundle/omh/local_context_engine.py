"""KV-cache-safe Epoch Observation-Masking ``ContextEngine`` for local LLMs.

Implements the JetBrains Research (*The Complexity Trap*) + OpenHands amortized
forgetting pattern inside Hermes' official ``register_context_engine`` surface
without patching Hermes core and with ZERO extra LLM summarization calls:

1. **Epoch Observation Masking (KV-cache friendly):** Leaves messages untouched
   while utilization is below ``EPOCH_MASK_RATIO`` (0.65) so local prefix KV
   caching stays 100% warm. When utilization crosses 0.65, deterministically
   masks verbose ``role == "tool"`` outputs older than ``protect_last_n`` turns
   (and strictly before ``turn_start``) in ONE batch epoch (preserving
   assistant reasoning, tool calls, stopping signals, exit codes, and
   spill-file pointers).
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
    lines = content.count("\n") + 1
    chars = len(content)
    details: list[str] = [f"{lines} lines", f"{chars:,} chars"]
    try:
        parsed = json.loads(content)
    except (ValueError, TypeError):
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
    spill = _SPILL_PATH_RE.search(content)
    if spill:
        details.append(f"spill={spill.group(1)}")
    return f"{MASKED_PREFIX} {tool_name} ({', '.join(details)}); re-read if needed]"


def mask_old_tool_observations(
    messages: list[dict[str, Any]],
    *,
    protect_first_n: int = 3,
    protect_last_n: int = 6,
    min_mask_chars: int = DEFAULT_MIN_MASK_CHARS,
    turn_start: int | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Deterministically mask old verbose tool results, returning ``(new_messages, masked_count)``."""
    if not messages:
        return messages, 0
    first_n = max(0, int(protect_first_n))
    last_n = max(0, int(protect_last_n))
    non_system_indices = [idx for idx, m in enumerate(messages) if isinstance(m, dict) and m.get("role") != "system"]
    if len(non_system_indices) <= first_n + last_n:
        return messages, 0

    protected: set[int] = set(non_system_indices[:first_n])
    if last_n > 0:
        protected |= set(non_system_indices[-last_n:])
    if isinstance(turn_start, int) and turn_start >= 0:
        protected |= {idx for idx in range(turn_start, len(messages))}

    result: list[dict[str, Any]] = []
    masked = 0
    for idx, msg in enumerate(messages):
        if (
            idx not in protected
            and isinstance(msg, dict)
            and msg.get("role") == "tool"
            and isinstance(msg.get("content"), str)
            and len(msg["content"]) >= min_mask_chars
            and not msg["content"].startswith(MASKED_PREFIX)
        ):
            stub = _summarize_masked_tool_output(msg, msg["content"])
            if len(stub) < len(msg["content"]):
                cloned = dict(msg)
                cloned["content"] = stub
                result.append(cloned)
                masked += 1
                continue
        result.append(msg)
    return (result if masked else messages), masked


def trim_middle_messages_deterministically(
    messages: list[dict[str, Any]],
    *,
    protect_first_n: int = 3,
    protect_last_n: int = 6,
    focus_topic: str | None = None,
) -> list[dict[str, Any]]:
    """Fallback zero-LLM compression: drop middle turns while preserving tool_calls/tool pairing."""
    if not messages:
        return messages
    first_n = max(0, int(protect_first_n))
    last_n = max(0, int(protect_last_n))
    non_system = [idx for idx, m in enumerate(messages) if isinstance(m, dict) and m.get("role") != "system"]
    if len(non_system) <= first_n + last_n:
        return messages

    head_keep = set(non_system[:first_n])
    tail_keep = set(non_system[-last_n:]) if last_n > 0 else set()

    # Head boundary: if the last kept head message is an assistant turn with tool_calls,
    # extend head_keep forward over its immediate tool result replies so no call is orphaned.
    if head_keep:
        head_end = max(head_keep)
        if (
            isinstance(messages[head_end], dict)
            and messages[head_end].get("role") == "assistant"
            and messages[head_end].get("tool_calls")
        ):
            cursor = head_end + 1
            while cursor < len(messages) and isinstance(messages[cursor], dict) and messages[cursor].get("role") == "tool":
                head_keep.add(cursor)
                cursor += 1

    # Tail boundary: do not start the kept tail on an orphaned tool result without its assistant call.
    if tail_keep:
        tail_start = min(tail_keep)
        while tail_start > 0 and isinstance(messages[tail_start], dict) and messages[tail_start].get("role") == "tool":
            tail_start -= 1
            tail_keep.add(tail_start)

    dropped_indices = [idx for idx in non_system if idx not in head_keep and idx not in tail_keep]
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
    digest_msg = {
        "role": "user",
        "content": (
            f"[OMH context digest: {len(dropped_indices)} earlier messages compacted without extra LLM call"
            f"{tools_note}{focus_note}. Continue from the recent turns below.]"
        ),
    }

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
        non_system = sum(1 for m in messages if isinstance(m, dict) and m.get("role") != "system")
        return non_system > (self.protect_first_n + self.protect_last_n)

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
        if tokens < self._epoch_mask_threshold():
            return messages, 0
        masked_messages, count = mask_old_tool_observations(
            messages,
            protect_first_n=self.protect_first_n,
            protect_last_n=self.protect_last_n,
            turn_start=turn_start,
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
        """Two-stage zero-LLM compression: epoch observation masking first, deterministic middle trim only if still over budget."""
        masked_messages, count = mask_old_tool_observations(
            messages,
            protect_first_n=self.protect_first_n,
            protect_last_n=self.protect_last_n,
        )
        if count > 0:
            self.masked_epoch_count += 1
            self.total_observations_masked += count
            est_after_mask = estimate_messages_tokens(masked_messages)
            if not force and est_after_mask < self.threshold_tokens:
                self.compression_count += 1
                self.last_prompt_tokens = est_after_mask
                return masked_messages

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
