"""Per-family and per-model local-LLM serving profiles (standalone, stdlib-only).

Single source of truth consumed by:
- ``local_middleware.py`` (wire-safe defaults for local endpoints: stripping
  unsupported ``reasoning_effort``, applying safe sampling defaults when unset,
  passing ``num_ctx`` / ``preserve_thinking`` hints), and
- ``src/maintenance/doctor.py`` (read-only local readiness diagnostics and
  engine-specific launch command recommendations for Ollama, llama.cpp, vLLM,
  and Apple Silicon oMLX/MLX).

All values come from documented vendor model cards or observed engine contracts;
nothing here claims live execution or overrides explicit user settings.
"""

from __future__ import annotations

import re
from typing import Any, Final

from .calibration import _calibration_family
from .hermes_delegation import _unqualified_model_alias

DEFAULT_LOCAL_MIN_CTX: Final[int] = 32_768


def _family_profile(
    family: str,
    *,
    notes: str,
    efforts: tuple[str, ...] | None = None,
    min_ctx: int = DEFAULT_LOCAL_MIN_CTX,
    thinking: dict[str, float] | None = None,
    non_thinking: dict[str, float] | None = None,
    preserve_thinking: bool = False,
    preserve_kwarg: tuple[str, bool] | None = None,
    tool_parser: str = "hermes",
    reasoning_parser: str | None = None,
) -> dict[str, Any]:
    """Build a fresh serving profile. None omits effort support, while () declares support without a ladder."""
    sampling = {}
    if thinking is not None:
        sampling["thinking"] = thinking
    if non_thinking is not None:
        sampling["non_thinking"] = non_thinking
    return {
        "family": family,
        "supports_reasoning_effort": efforts is not None,
        "allowed_efforts": efforts or (),
        "min_recommended_ctx": min_ctx,
        "recommended_sampling": sampling,
        "preserve_thinking": preserve_thinking,
        "preserve_thinking_kwarg": preserve_kwarg,
        "tool_parsers": {"vllm": tool_parser, "llama_cpp": "--jinja", "ollama": "native"},
        "reasoning_parsers": {"vllm": reasoning_parser} if reasoning_parser else {},
        "notes": notes,
    }


_LOCAL_FAMILY_PROFILES: Final[dict[str, dict[str, Any]]] = {
    "qwen4-hybrid": _family_profile(
        "qwen",
        efforts=("off", "low", "high", "xhigh"),
        # Qwen4 cards warn against greedy temp=0 in thinking mode (repetition loops).
        thinking={"temperature": 0.6, "top_p": 0.95, "top_k": 20},
        non_thinking={"temperature": 0.7, "top_p": 0.8, "top_k": 20},
        preserve_thinking=True,
        preserve_kwarg=("preserve_thinking", True),
        tool_parser="qwen4",
        reasoning_parser="qwen4",
        notes="Qwen4 hybrid thinking MoE (e.g. Qwen4-35B-A3B); use qwen4 vLLM parsers and avoid greedy temp=0 in thinking mode.",
    ),
    "qwen-hybrid": _family_profile(
        "qwen",
        efforts=("off", "low", "high", "xhigh"),
        # Qwen3/3.5/3.6/4 cards warn against greedy temp=0 in thinking mode (repetition loops).
        thinking={"temperature": 0.6, "top_p": 0.95, "top_k": 20},
        non_thinking={"temperature": 0.7, "top_p": 0.8, "top_k": 20},
        preserve_thinking=True,
        preserve_kwarg=("preserve_thinking", True),
        tool_parser="qwen3_coder",
        reasoning_parser="qwen3",
        notes="Hybrid thinking model; never use greedy temperature=0 in thinking mode, and isolate <think> from tool parsing.",
    ),
    "qwen": _family_profile(
        "qwen",
        non_thinking={"temperature": 0.2, "top_p": 0.8, "top_k": 20},
        tool_parser="qwen3_coder",
        notes="Non-thinking Qwen coder variant; omit reasoning_effort and keep tool schemas lean.",
    ),
    "deepseek-v41": _family_profile(
        "deepseek",
        efforts=("low", "high", "xhigh", "max"),
        thinking={"temperature": 0.6, "top_p": 0.95},
        non_thinking={"temperature": 0.3, "top_p": 0.9},
        preserve_thinking=True,
        tool_parser="deepseek_v3",
        reasoning_parser="deepseek_r1",
        notes="DeepSeek V4.1 Flash supports low/high/xhigh/max effort; preserve reasoning_content across tool turns.",
    ),
    "deepseek": _family_profile(
        "deepseek",
        efforts=("low", "high", "max"),
        thinking={"temperature": 0.6, "top_p": 0.95},
        non_thinking={"temperature": 0.3, "top_p": 0.9},
        preserve_thinking=True,
        tool_parser="deepseek_v3",
        reasoning_parser="deepseek_r1",
        notes="Preserve reasoning_content within tool loops and ensure final answers appear in visible content.",
    ),
    "glm53": _family_profile(
        "glm",
        efforts=("low", "high", "max"),
        thinking={"temperature": 0.6, "top_p": 0.8},
        non_thinking={"temperature": 0.5, "top_p": 0.8},
        preserve_thinking=True,
        preserve_kwarg=("clear_thinking", False),
        tool_parser="glm45",
        reasoning_parser="glm45",
        notes="GLM 5.3 Flash uses mandatory reasoning with low/high/max rungs and preserved thinking.",
    ),
    "glm": _family_profile(
        "glm",
        efforts=("low", "medium", "high"),
        thinking={"temperature": 0.6, "top_p": 0.8},
        non_thinking={"temperature": 0.5, "top_p": 0.8},
        preserve_thinking=True,
        preserve_kwarg=("clear_thinking", False),
        tool_parser="glm45",
        reasoning_parser="glm45",
        notes="GLM preserved thinking (`clear_thinking: false`) prevents multi-turn agent drift.",
    ),
    "gemma4": _family_profile(
        "gemma",
        efforts=("low", "medium", "high"),
        thinking={"temperature": 0.7, "top_p": 0.95, "top_k": 64},
        non_thinking={"temperature": 0.7, "top_p": 0.9, "top_k": 20},
        tool_parser="gemma4",
        reasoning_parser="gemma4",
        notes="Gemma 4 supports <|think|> reasoning and native function calling; keep reasoning enabled on multi-step tasks.",
    ),
    "gemma": _family_profile(
        "gemma",
        non_thinking={"temperature": 0.7, "top_p": 0.9, "top_k": 20},
        tool_parser="gemma4",
        notes="Uses native tokenized tool syntax; avoid injecting generic XML tool examples into prompts.",
    ),
    "devstral": _family_profile(
        "devstral",
        non_thinking={"temperature": 0.15, "top_p": 0.95},
        tool_parser="mistral",
        notes="Non-reasoning coding specialist; strip reasoning_effort to avoid HTTP 400.",
    ),
    "codestral": _family_profile(
        "codestral",
        non_thinking={"temperature": 0.1, "top_p": 0.95},
        tool_parser="mistral",
        notes="Rejects reasoning_effort at any value (observed on codestral-2508); strip before sending.",
    ),
    "mistral": _family_profile(
        "mistral",
        non_thinking={"temperature": 0.2, "top_p": 0.95},
        tool_parser="mistral",
        notes="Strict JSON schema parser; strip reasoning_effort on non-reasoning Mistral endpoints.",
    ),
    "llama": _family_profile(
        "llama",
        non_thinking={"temperature": 0.2, "top_p": 0.9},
        tool_parser="llama3_json",
        notes="Template-sensitive; omit reasoning_effort and prefer lean tool lists on <=14B quants.",
    ),
    "gpt-oss": _family_profile(
        "gpt-oss",
        efforts=("low", "medium", "high"),
        thinking={"temperature": 0.7, "top_p": 0.95},
        tool_parser="openai",
        reasoning_parser="openai_gptoss",
        notes="Open-weight Harmony format with low/medium/high effort (clamp xhigh/max -> high).",
    ),
    "phi": _family_profile(
        "phi",
        min_ctx=16_384,
        non_thinking={"temperature": 0.2, "top_p": 0.9},
        notes="Compact model; keep toolset lean and strip reasoning_effort.",
    ),
    "nemotron": _family_profile(
        "nemotron",
        efforts=("off", "low", "medium", "high"),
        thinking={"temperature": 0.6, "top_p": 0.95},
        non_thinking={"temperature": 0.2, "top_p": 0.9},
        reasoning_parser="deepseek_r1",
        notes="Configure explicit reasoning + tool parsers on vLLM/llama.cpp.",
    ),
    "nemotron-super": _family_profile(
        "nemotron",
        efforts=("none", "low", "medium"),
        thinking={"temperature": 0.6, "top_p": 0.95},
        non_thinking={"temperature": 0.2, "top_p": 0.9},
        reasoning_parser="deepseek_r1",
        notes="Nemotron-3-Super-120B-A12B caps reasoning_effort at medium (none/low/medium); clamp high/xhigh -> medium.",
    ),
    "nemotron-nano": _family_profile(
        "nemotron",
        non_thinking={"temperature": 0.6, "top_p": 0.95},
        reasoning_parser="deepseek_r1",
        notes="Nemotron-3-Nano-30B-A3B does not expose a reasoning_effort ladder; omit reasoning_effort.",
    ),
    "mimo": _family_profile(
        "generic",
        non_thinking={"temperature": 0.6, "top_p": 0.95},
        reasoning_parser="deepseek_r1",
        notes="Xiaomi MiMo V2.6 Flash open-weight MoE (309B/15B active); strict tool schemas supported.",
    ),
    "minimax": _family_profile(
        "minimax",
        efforts=("low", "medium", "high", "xhigh", "max"),
        thinking={"temperature": 1.0, "top_p": 0.95},
        non_thinking={"temperature": 0.6, "top_p": 0.95},
        preserve_thinking=True,
        tool_parser="minimax_m2",
        reasoning_parser="deepseek_r1",
        notes="MiniMax M3 / M3.1-Flash open-weight MoE with interleaved thinking; M3.1-Flash supports low..max effort.",
    ),
    "generic": _family_profile(
        "generic",
        efforts=(),
        notes="Generic local model profile; ensure >=32K context, flash attention, and Q8/FP8 KV cache.",
    ),
}


# Limit release overrides to known weights and packaging suffixes. A custom
# fine-tune may use another template even when it shares the release prefix.
_WEIGHT_SUFFIX: Final = (
    r"(?:(?:-gguf)?[-:.](?:bf16|f(?:16|32)|fp(?:8|16|32)|[2-8]bit|q[1-8](?:_[01]|_k(?:_[sml])?)?))?"
    r"(?:[.-]gguf)?"
)
_QWEN3_INSTRUCT_2507: Final = re.compile(
    r"qwen3[-:](?:4b|30b-a3b|235b-a22b)-instruct-2507" + _WEIGHT_SUFFIX
    + r"|qwen3:(?:4b|30b|235b)-instruct"
)
_MINISTRAL3_INSTRUCT_2512: Final = re.compile(r"ministral-3-(?:3|8|14)b-instruct-2512" + _WEIGHT_SUFFIX)


def _is_qwen4_hybrid(model_key: str) -> bool:
    return model_key.startswith("qwen4") and "coder" not in model_key


def _is_qwen_hybrid(model_key: str) -> bool:
    """Distinguish hybrid-thinking Qwen3/3.5/3.6/4 models from non-thinking Qwen2.5-Coder / Qwen3-Coder."""
    if "coder" in model_key or model_key.startswith(("qwen2.5", "qwen2-")):
        return False
    return model_key.startswith(("qwen3", "qwen4"))


def _is_gemma4(model_key: str) -> bool:
    return model_key.startswith(("gemma-4", "gemma4-", "gemma4.", "gemma4:"))


def local_model_profile(model: object) -> dict[str, Any]:
    """Return the local serving/wire profile dict for ``model`` (always returns a copy)."""
    key = _unqualified_model_alias(model)
    family = _calibration_family(str(model or ""))
    if family == "qwen" and key == "qwen3.8-27b-uncensored-mlx-4bit":
        # Keep the middle effort on this exact MLX export, not arbitrary fine-tunes.
        return {
            **_LOCAL_FAMILY_PROFILES["qwen-hybrid"],
            "allowed_efforts": ("off", "low", "medium", "high", "xhigh"),
            "capable_effort": "medium",
        }
    if family == "qwen" and _QWEN3_INSTRUCT_2507.fullmatch(key):
        # The Instruct-2507 template has no reasoning mode and uses Hermes tool calls.
        return {
            **_LOCAL_FAMILY_PROFILES["qwen"],
            "recommended_sampling": {"non_thinking": {"temperature": 0.7, "top_p": 0.8, "top_k": 20}},
            "tool_parsers": {"vllm": "hermes", "llama_cpp": "--jinja", "ollama": "native"},
            "notes": "Qwen3 Instruct-2507 supports non-thinking mode only. Omit reasoning_effort.",
        }
    if _MINISTRAL3_INSTRUCT_2512.fullmatch(key):
        # Mistral recommends a temperature below 0.1 for production Instruct use.
        return {
            **_LOCAL_FAMILY_PROFILES["mistral"],
            "recommended_sampling": {"non_thinking": {"temperature": 0.05, "top_p": 0.95}},
            "notes": "Ministral 3 Instruct-2512 uses Mistral tool calls. Omit reasoning_effort.",
        }
    if family == "qwen" and _is_qwen4_hybrid(key):
        profile = _LOCAL_FAMILY_PROFILES["qwen4-hybrid"]
    elif family == "qwen" and _is_qwen_hybrid(key):
        profile = _LOCAL_FAMILY_PROFILES["qwen-hybrid"]
    elif family == "gemma" and _is_gemma4(key):
        profile = _LOCAL_FAMILY_PROFILES["gemma4"]
    elif family == "deepseek" and key.startswith("deepseek-v4.1"):
        profile = _LOCAL_FAMILY_PROFILES["deepseek-v41"]
    elif family == "glm" and key.startswith(("glm-5.3", "glm5.3")):
        profile = _LOCAL_FAMILY_PROFILES["glm53"]
    elif family == "nemotron" and "super" in key:
        profile = _LOCAL_FAMILY_PROFILES["nemotron-super"]
    elif family == "nemotron" and "nano" in key:
        profile = _LOCAL_FAMILY_PROFILES["nemotron-nano"]
    elif key.startswith("minimax-") or key.startswith("minimax:"):
        profile = _LOCAL_FAMILY_PROFILES["minimax"]
    elif key.startswith("mimo-") or key.startswith("mimo:"):
        profile = _LOCAL_FAMILY_PROFILES["mimo"]
    else:
        profile = _LOCAL_FAMILY_PROFILES.get(family, _LOCAL_FAMILY_PROFILES["generic"])
    return dict(profile)


def engine_launch_recipes(model: object, *, min_ctx: int | None = None) -> dict[str, str]:
    """Return copy-paste optimal local launch flags for Ollama, llama.cpp, vLLM, and oMLX."""
    profile = local_model_profile(model)
    ctx = min_ctx or int(profile.get("min_recommended_ctx") or DEFAULT_LOCAL_MIN_CTX)
    model_name = str(model or "<model>").strip() or "<model>"
    vllm_tool = profile.get("tool_parsers", {}).get("vllm", "hermes")
    vllm_reason = profile.get("reasoning_parsers", {}).get("vllm", "")
    reason_flag = f" --reasoning-parser {vllm_reason}" if vllm_reason else ""
    return {
        "ollama": (
            f"OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 ollama serve "
            f"# and set PARAMETER num_ctx {ctx} in Modelfile for {model_name}"
        ),
        "llama_cpp": (
            f"llama-server -m <model.gguf> -c {ctx} --flash-attn on "
            f"-ctk q8_0 -ctv q8_0 --jinja --cache-reuse 256 -ngl 99"
        ),
        "vllm": (
            f"vllm serve {model_name} --max-model-len {ctx} --enable-prefix-caching "
            f"--kv-cache-dtype fp8 --enable-auto-tool-choice --tool-call-parser {vllm_tool}{reason_flag}"
        ),
        "omlx": f"omlx serve --model {model_name} --context-length {ctx} # Apple Silicon SSD-tiered KV cache",
    }
