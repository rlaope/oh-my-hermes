"""Local-LLM runtime posture detection and zero-config profile helpers.

Standalone stdlib-only bundle module (no ``omh.*`` imports, no network calls).
Reads Hermes' ``config.yaml`` (block-style YAML via ``runtime_paths``) plus
explicit ``OMH_LOCAL_*`` overrides to decide whether the active session runs on
a local inference server (Ollama, llama.cpp, LM Studio, vLLM, SGLang, MLX/oMLX,
or any loopback/LAN/Tailscale ``base_url``) or an open-weight local model id.

Every reader fails closed to non-local (``False``) when configuration is absent
or unreadable so cloud sessions never change behavior silently.
"""

from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlparse

from . import runtime_paths
from .hermes_delegation import DECLARED_MODEL_ALIAS_PROJECTIONS, LOCAL_SERVICE_TIER, _unqualified_model_alias

LOCAL_PROFILE_ENV: Final = "OMH_LOCAL_PROFILE"
LOCAL_PROFILE_SETTING: Final = "local_profile"
LOCAL_TOOLSET_ENV: Final = "OMH_LOCAL_TOOLSET"
LOCAL_TOOLSET_SETTING: Final = "local_toolset"
LOCAL_CONCURRENT_SLOTS_ENV: Final = "OMH_LOCAL_CONCURRENT_SLOTS"
LOCAL_CONCURRENT_SLOTS_SETTING: Final = "local_concurrent_slots"
LOCAL_MIDDLEWARE_ENV: Final = "OMH_LOCAL_MIDDLEWARE"
LOCAL_MIDDLEWARE_SETTING: Final = "local_middleware"
LOCAL_CONTEXT_ENGINE_ENV: Final = "OMH_LOCAL_CONTEXT_ENGINE"
LOCAL_CONTEXT_ENGINE_SETTING: Final = "local_context_engine"

_ON_VALUES: Final[frozenset[str]] = frozenset({"1", "true", "on", "yes"})
_OFF_VALUES: Final[frozenset[str]] = frozenset({"0", "false", "off", "no"})
_AUTO_VALUES: Final[frozenset[str]] = frozenset({"", "auto"})

# Known local proxies that forward requests to cloud providers (e.g. CLIProxyAPI).
# Matched by exact normalized provider id (accepting a single `custom:` prefix)
# so loopback proxy endpoints are not misclassified as local inference servers.
CLOUD_PROXY_PROVIDERS: Final[frozenset[str]] = frozenset(
    {
        "cliproxyapi",
        "cli-proxy-api",
        "claude-proxy",
        "cliproxy",
        "cliproxyapi-direct",
    }
)

# Local inference provider ids. Deliberately excludes `ollama-cloud` (a cloud gateway).
LOCAL_PROVIDERS: Final[frozenset[str]] = frozenset(
    {
        "ollama",
        "lmstudio",
        "lm-studio",
        "lm_studio",
        "llamacpp",
        "llama.cpp",
        "llama-cpp",
        "vllm",
        "sglang",
        "mlx",
        "mlx-lm",
        "mlx_lm",
        "omlx",
        "localai",
        "jan",
        "koboldcpp",
    }
)

_LOCAL_HOSTS: Final[frozenset[str]] = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})
_CONTAINER_LOCAL_SUFFIXES: Final[tuple[str, ...]] = (
    ".docker.internal",
    ".containers.internal",
    ".lima.internal",
    ".local",
)
_TAILSCALE_CGNAT: Final = ipaddress.IPv4Network("100.64.0.0/10")

# Core OMH tools kept visible under `local-lean` so local models avoid the
# 24-tool (~56KB / 14k-24k token) eager schema cliff while retaining planning,
# status, memory, recommendation, and delegation routing.
LOCAL_LEAN_CORE_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "omh_todo",
        "omh_status",
        "omh_memory",
        "omh_recommend",
        "omh_delegate_route",
    }
)

# Known local Ollama library stems (`name:tag`) and file/quant suffixes.
_LOCAL_OLLAMA_STEMS: Final[frozenset[str]] = frozenset(
    {
        "qwen2.5",
        "qwen2.5-coder",
        "qwen3",
        "qwen3-coder",
        "qwen3.5",
        "qwen3.6",
        "qwen4",
        "llama3",
        "llama3.1",
        "llama3.2",
        "llama3.3",
        "llama4",
        "deepseek-r1",
        "deepseek-v3",
        "deepseek-v4",
        "deepseek-coder",
        "glm4",
        "glm5",
        "gemma2",
        "gemma3",
        "gemma4",
        "devstral",
        "codestral",
        "mistral",
        "mixtral",
        "gpt-oss",
        "phi3",
        "phi4",
        "minimax",
        "mimo",
        "kimi",
        "nemotron",
        "hermes3",
        "olmo2",
        "granite",
        "command-r",
    }
)
_OLLAMA_TAG_RE: Final = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_LOCAL_QUANT_SUFFIX_RE: Final = re.compile(
    r"(?:\.gguf|-(?:gguf|mlx|4bit|8bit|nvfp4|awq|gptq|exl2|q[2-8]_[0-9a-z_]+)(?::[a-z0-9._-]+)?)$",
    re.IGNORECASE,
)


def is_local_base_url(url: object) -> bool:
    """True when ``url`` names a loopback, container, LAN, link-local, or Tailscale host."""
    raw = str(url or "").strip()
    if not raw:
        return False
    try:
        parsed = urlparse(raw if "://" in raw else f"http://{raw}")
    except ValueError:
        return False
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    if host in _LOCAL_HOSTS or host.endswith(_CONTAINER_LOCAL_SUFFIXES):
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return "." not in host
    return (
        addr.is_loopback
        or addr.is_private
        or addr.is_link_local
        or (isinstance(addr, ipaddress.IPv4Address) and addr in _TAILSCALE_CGNAT)
    )


def is_local_provider_id(provider: object) -> bool:
    """True when ``provider`` is a known local inference provider id (never ``ollama-cloud``)."""
    key = str(provider or "").strip().casefold()
    return bool(key) and key in LOCAL_PROVIDERS


def is_known_cloud_proxy_provider_id(provider: object) -> bool:
    """True when ``provider`` names a known loopback cloud relay (e.g. CLIProxyAPI).

    Normalizes case/whitespace and accepts at most one leading ``custom:`` prefix.
    """
    key = str(provider or "").strip().casefold()
    if not key:
        return False
    if key.startswith("custom:"):
        key = key[len("custom:"):].strip()
    return key in CLOUD_PROXY_PROVIDERS


def is_local_model_id(model: object) -> bool:
    """True when ``model`` carries an explicit local spelling (Ollama tag, GGUF/MLX/quant suffix, or local projection)."""
    raw = str(model or "").strip()
    if not raw:
        return False
    key = _unqualified_model_alias(raw)
    projection = DECLARED_MODEL_ALIAS_PROJECTIONS.get(key)
    if projection is not None and projection[2] == LOCAL_SERVICE_TIER:
        return True
    if _LOCAL_QUANT_SUFFIX_RE.search(key):
        return True
    stem, colon, tag = key.partition(":")
    if colon and stem in _LOCAL_OLLAMA_STEMS and _OLLAMA_TAG_RE.fullmatch(tag):
        return True
    return False


def _read_config_text(hermes_home: str | Path | None = None) -> str:
    try:
        home = runtime_paths.plugin_home(hermes_home, hermes=True)
        return (home / "config.yaml").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError, ValueError, runtime_paths.RuntimeBindingError):
        return ""


def _safe_scalar(config_text: str, key_path: tuple[str, ...]) -> str:
    if not config_text:
        return ""
    try:
        value = runtime_paths.config_scalar_text(config_text, key_path)
    except (ValueError, runtime_paths.RuntimeBindingError):
        return ""
    return value.strip() if isinstance(value, str) else ""


def _safe_plugin_setting(config_text: str, name: str) -> str:
    if not config_text:
        return ""
    try:
        value = runtime_paths.plugin_setting_text(config_text, name)
    except (ValueError, runtime_paths.RuntimeBindingError):
        return ""
    return value.strip() if isinstance(value, str) else ""


def _parse_optional_int(raw: str) -> int | None:
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value > 0 else None


def _resolve_tri_mode(env_name: str, setting_name: str, config_text: str, *, default: str = "auto") -> str:
    raw = os.environ.get(env_name, "").strip().casefold()
    if not raw:
        raw = _safe_plugin_setting(config_text, setting_name).casefold()
    if raw in _ON_VALUES:
        return "on"
    if raw in _OFF_VALUES:
        return "off"
    if raw in _AUTO_VALUES:
        return default
    return default


def _resolve_toolset_mode(config_text: str, *, active: bool) -> str:
    raw = os.environ.get(LOCAL_TOOLSET_ENV, "").strip().casefold()
    if not raw:
        raw = _safe_plugin_setting(config_text, LOCAL_TOOLSET_SETTING).casefold()
    if raw == "lean":
        return "lean"
    if raw == "full":
        return "full"
    return "lean" if active else "full"


def read_local_runtime_posture(
    hermes_home: str | Path | None = None,
    *,
    model: object = None,
    provider: object = None,
    base_url: object = None,
) -> dict[str, Any]:
    """Read local-LLM runtime posture from explicit inputs, env, and Hermes ``config.yaml``."""
    config_text = _read_config_text(hermes_home)
    mode = _resolve_tri_mode(LOCAL_PROFILE_ENV, LOCAL_PROFILE_SETTING, config_text, default="auto")

    cfg_provider = _safe_scalar(config_text, ("model", "provider"))
    caller_provider = str(provider or "").strip()
    effective_provider = caller_provider or cfg_provider
    provider_switched = bool(
        caller_provider and cfg_provider and caller_provider.casefold() != cfg_provider.casefold()
    )

    effective_model = (
        str(model or "").strip()
        or _safe_scalar(config_text, ("model", "default"))
        or _safe_scalar(config_text, ("model", "name"))
    )
    caller_base_url = str(base_url or "").strip()
    if caller_base_url:
        effective_base_url = caller_base_url
    elif provider_switched:
        # Never inherit config.yaml's `model.base_url` when this turn/subagent explicitly switched providers.
        effective_base_url = _safe_scalar(config_text, ("providers", effective_provider, "base_url"))
    else:
        effective_base_url = _safe_scalar(config_text, ("model", "base_url"))
        if not effective_base_url and effective_provider:
            effective_base_url = _safe_scalar(config_text, ("providers", effective_provider, "base_url"))

    known_cloud_proxy = is_known_cloud_proxy_provider_id(effective_provider)
    explicit_non_local_provider = bool(
        effective_provider
        and effective_provider.casefold() not in {"auto", "custom"}
        and not is_local_provider_id(effective_provider)
    )

    reasons: list[str] = []
    if not known_cloud_proxy:
        if effective_base_url:
            if is_local_base_url(effective_base_url):
                reasons.append(f"base_url:{effective_base_url}")
        elif is_local_provider_id(effective_provider):
            reasons.append(f"provider:{effective_provider.casefold()}")

        if is_local_model_id(effective_model):
            # An explicit cloud base_url OR an explicit cloud provider (e.g. `ollama-cloud`,
            # `openrouter`, `anthropic`) with no local base_url overrides a local model spelling.
            if effective_base_url:
                if is_local_base_url(effective_base_url):
                    reasons.append(f"model:{effective_model}")
            elif not explicit_non_local_provider:
                reasons.append(f"model:{effective_model}")

    detected_local = bool(reasons)
    if mode == "on":
        active = True
    elif mode == "off":
        active = False
    else:
        active = detected_local

    context_length = (
        _parse_optional_int(_safe_scalar(config_text, ("model", "context_length")))
        or _parse_optional_int(_safe_scalar(config_text, ("model", "num_ctx")))
        or (
            _parse_optional_int(_safe_scalar(config_text, ("providers", effective_provider, "context_length")))
            if effective_provider
            else None
        )
        or _parse_optional_int(_safe_scalar(config_text, ("local_runtime", "options", "context_length")))
    )
    # Real Hermes config uses `tools.tool_search.enabled` (with scalar fallback for older configs).
    tool_search = (
        _safe_scalar(config_text, ("tools", "tool_search", "enabled")).casefold()
        or _safe_scalar(config_text, ("tools", "tool_search")).casefold()
    )
    context_engine = _safe_scalar(config_text, ("context", "engine")).casefold()
    max_turns = _parse_optional_int(_safe_scalar(config_text, ("agent", "max_turns")))
    reasoning_effort = _safe_scalar(config_text, ("model", "reasoning_effort")).casefold()
    toolset_mode = _resolve_toolset_mode(config_text, active=active)

    slots_raw = os.environ.get(LOCAL_CONCURRENT_SLOTS_ENV, "").strip() or _safe_plugin_setting(
        config_text, LOCAL_CONCURRENT_SLOTS_SETTING
    )
    concurrent_slots = _parse_optional_int(slots_raw) or (1 if active else 4)

    middleware_mode = _resolve_tri_mode(
        LOCAL_MIDDLEWARE_ENV, LOCAL_MIDDLEWARE_SETTING, config_text, default="auto"
    )
    context_engine_mode = _resolve_tri_mode(
        LOCAL_CONTEXT_ENGINE_ENV, LOCAL_CONTEXT_ENGINE_SETTING, config_text, default="auto"
    )

    return {
        "active": active,
        "mode": mode,
        "detected_local": detected_local,
        "reasons": reasons,
        "provider": effective_provider,
        "model": effective_model,
        "base_url": effective_base_url,
        "context_length": context_length,
        "tool_search": tool_search,
        "context_engine": context_engine,
        "max_turns": max_turns,
        "reasoning_effort": reasoning_effort,
        "toolset_mode": toolset_mode,
        "concurrent_slots": concurrent_slots,
        "local_middleware_mode": middleware_mode,
        "local_context_engine_mode": context_engine_mode,
    }


def is_local_profile_active(
    hermes_home: str | Path | None = None,
    *,
    model: object = None,
    provider: object = None,
    base_url: object = None,
) -> bool:
    """True when OMH's local-LLM optimization profile is active for this session/home."""
    return bool(
        read_local_runtime_posture(
            hermes_home,
            model=model,
            provider=provider,
            base_url=base_url,
        )["active"]
    )


def local_tool_enabled(tool_name: str, *, hermes_home: str | Path | None = None) -> bool:
    """``check_fn`` predicate for non-core OMH tools under ``local-lean`` mode.

    Cloud / non-local sessions always see ``True``. When ``local_profile`` is
    active and ``local_toolset`` resolves to ``lean`` (the automatic default on
    local runtimes), only ``LOCAL_LEAN_CORE_TOOLS`` remain eagerly exposed so
    local models avoid the ~14k-24k token eager schema cliff.
    """
    if tool_name in LOCAL_LEAN_CORE_TOOLS:
        return True
    posture = read_local_runtime_posture(hermes_home)
    if posture["toolset_mode"] == "full":
        return True
    return False


def make_local_tool_check(tool_name: str) -> Callable[[], bool]:
    """Return a zero-argument ``check_fn`` callback for ``PluginContext.register_tool``."""

    def _check() -> bool:
        return local_tool_enabled(tool_name)

    _check.__name__ = f"local_tool_enabled_{tool_name}"
    return _check


def local_flush_deferred(
    hermes_home: str | Path | None = None,
    *,
    model: object = None,
    provider: object = None,
    base_url: object = None,
) -> bool:
    """True when mid-session ``memory_flush`` forks should stand down to protect local KV cache."""
    posture = read_local_runtime_posture(hermes_home, model=model, provider=provider, base_url=base_url)
    return bool(posture["active"] and int(posture["concurrent_slots"]) <= 1)
