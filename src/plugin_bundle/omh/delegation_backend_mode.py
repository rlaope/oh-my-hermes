"""Which Hermes delegation backend picks a child's route, read-only.

Hermes 0.22.5 added pluggable delegation backends. `delegation.backend` in
config.yaml names the one that routes the next `delegate_task` spawn:

* ``default`` (or unset, or a Hermes before 0.22.5): the child is built from
  `delegation.model` / `provider` / `reasoning_effort`, which is the route
  `omh_delegate_route` writes.
* ``model_map`` (the official `advanced-delegation` plugin): each task names
  one of the user's `delegation.backends.model_map.options` in an ``option``
  field, and `delegation.model` / `provider` are ignored. Options with
  ``daybreak: true`` (OpenAI Daybreak trusted-access routes) are parsed and
  validated like `advanced-delegation` does, and never auto-selected for
  ordinary categories.
* ``omh`` (OMH's own, `delegation_provider`): OMH picks each task's model in
  code, so nothing travels with the task.
* ``profile_routes``: each task names one of
  `delegation.backends.profile_routes.profiles` in a ``profile`` field; the
  child runs as that whole Hermes profile, credentials and tools included.

`/delegation <backend>` rewrites `delegation.backend` in config.yaml for the
next session (`/new`); `--now` also rebuilds the calling session's tools at
its next turn. A backend OMH does not know is reported as such and never
guessed at.

OMH never writes these keys: under another
non-default backend it hands the matching option name to the parent, and the
backend that Hermes runs decides. This module only reads.

The reader is stdlib-only (the plugin runs without PyYAML) and understands
block-style YAML, including quoted escapes and block scalars (`|` / `>`),
which is what Hermes' own config writer and `advanced-delegation` emit
(including saved `presets` and multi-line `description`/`instructions`). Flow
collections in `options`/`profiles`, anchors, tags, or any line it cannot
place make the backend section ``unreadable``; a caller then names no option
rather than guessing one.
"""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse

from .delegation_routing import _config_path, _read_config_snapshot, read_delegation_settings
from .local_runtime import is_known_cloud_proxy_provider_id
from .net_scope import is_tailscale_address, is_tailscale_hostname
from .route_endpoint_guard import BOM

DEFAULT_BACKEND = "default"
MODEL_MAP_BACKEND = "model_map"
PROFILE_ROUTES_BACKEND = "profile_routes"
OMH_BACKEND = "omh"
KNOWN_BACKENDS = (DEFAULT_BACKEND, MODEL_MAP_BACKEND, PROFILE_ROUTES_BACKEND, OMH_BACKEND)

# `status` values of `read_backend_mode`.
STATUS_READ = "read"
STATUS_UNREADABLE = "unreadable"

_NAME_LIMIT = 128
_OPTION_FIELDS = ("provider", "model", "reasoning_effort", "base_url", "service_tier")
_BLOCK_SCALAR_RE = re.compile(r"^[|>](?:[+-]?[1-9]?|[1-9][+-]?)(?:\s+#.*)?$")
_DOUBLE_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "'": "'",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "b": "\b",
    "f": "\f",
    "0": "\0",
}

# Cloud/vendor provider aliases Hermes normalizes (`hermes_cli/models_catalog_static.py`
# and `hermes_cli/auth.py`). Local runtime ids (`ollama`, `llamacpp`, `lmstudio`, ...)
# stay unmapped so `is_local_option` still tells them apart from generic `custom`.
_PROVIDER_ALIASES: dict[str, str] = {
    "openai-api": "openai",
    "chatgpt": "openai-codex",
    "chatgpt-codex": "openai-codex",
    "codex": "openai-codex",
    "claude": "anthropic",
    "claude-code": "anthropic",
    "google": "gemini",
    "google-gemini": "gemini",
    "google-ai-studio": "gemini",
    "google-account": "google-ai-ultra",
    "solstice": "google-ai-ultra",
    "solstice-oauth": "google-ai-ultra",
    "glm": "zai",
    "z-ai": "zai",
    "z.ai": "zai",
    "zhipu": "zai",
    "kimi": "kimi-coding",
    "kimi-for-coding": "kimi-coding",
    "moonshot": "kimi-coding",
    "kimi-cn": "kimi-coding-cn",
    "moonshot-cn": "kimi-coding-cn",
    "deep-seek": "deepseek",
    "x-ai": "xai",
    "x.ai": "xai",
    "grok": "xai",
    "grok-oauth": "xai-oauth",
    "x-ai-oauth": "xai-oauth",
    "xai-grok-oauth": "xai-oauth",
    "opencode": "opencode-zen",
    "zen": "opencode-zen",
    "go": "opencode-go",
    "opencode-go-sub": "opencode-go",
    "aws": "bedrock",
    "aws-bedrock": "bedrock",
    "amazon-bedrock": "bedrock",
    "amazon": "bedrock",
    "google-vertex": "vertex",
    "vertex-ai": "vertex",
    "gcp-vertex": "vertex",
    "vertexai": "vertex",
    "step": "stepfun",
    "stepfun-coding-plan": "stepfun",
    "minimax-china": "minimax-cn",
    "minimax_cn": "minimax-cn",
    "minimax-portal": "minimax-oauth",
    "minimax-global": "minimax-oauth",
    "minimax_oauth": "minimax-oauth",
    "qwen-portal": "qwen-oauth",
    "qwen-cli": "qwen-oauth",
    "hf": "huggingface",
    "hugging-face": "huggingface",
    "huggingface-hub": "huggingface",
    "aigateway": "ai-gateway",
    "vercel": "ai-gateway",
    "vercel-ai-gateway": "ai-gateway",
    "kilo": "kilocode",
    "kilo-code": "kilocode",
    "kilo-gateway": "kilocode",
    "ollama_cloud": "ollama-cloud",
}

# Categories whose work is many small or parallel children: an option with a
# fast speed tier (`service_tier` fast/priority/ultrafast, Hermes' `/fast`
# words) is tried first there, and a normal one first everywhere else. Hermes
# refuses a tier the option's model does not offer, and that task then takes
# the next option like any other provider error.
FAST_TIER_CATEGORIES = frozenset({"swarm", "quick", "simple-work"})
_FAST_TIERS = frozenset({"fast", "priority", "ultrafast"})

# Providers Hermes runs on this machine with no base_url of their own
# (`hermes_cli/providers.py`: Ollama's localhost default, LM Studio's 127.0.0.1
# default, the managed llama.cpp server, and Apple Silicon MLX/oMLX runtimes).
# Deliberately excludes `ollama-cloud`. Any other option is local only through
# its base_url, and an explicit cloud base_url still outranks the provider name.
_LOCAL_PROVIDERS = frozenset(
    {
        "ollama",
        "lmstudio",
        "lm-studio",
        "lm_studio",
        "llamacpp",
        "llama.cpp",
        "llama-cpp",
        "mlx",
        "mlx-lm",
        "mlx_lm",
        "omlx",
    }
)
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})
_CONTAINER_LOCAL_SUFFIXES = (".docker.internal", ".containers.internal", ".lima.internal", ".local")


class _Unsupported(ValueError):
    """A YAML shape the block reader will not interpret."""


class Quoted(str):
    """A quoted scalar, equal to its text: YAML never reads it as a bool, a number or null."""


class _Flow:
    """A one-line flow collection other than ``[]``/``{}``, kept uninterpreted.

    A key elsewhere in the section (`fallback_providers: [a, b]`) must not
    make the backend's own settings unreadable; one that the backend's
    options or profiles live in does, at the point they are read.
    """

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Flow)

    def __repr__(self) -> str:
        return "_Flow()"


def _flow_value(value: str) -> Any:
    closing = {"[": "]", "{": "}"}[value[0]]
    body = value
    for position, char in enumerate(value):
        if char == "#" and position and value[position - 1].isspace():
            body = value[:position].rstrip()
            break
    if not body.endswith(closing):
        raise _Unsupported("multi-line flow collection")
    inner = body[1:-1].strip()
    if not inner:
        return [] if closing == "]" else {}
    return _Flow()


def read_backend_mode(hermes_home: str | Path | None = None) -> dict[str, Any]:
    """The delegation backend config.yaml names, with its options or profiles.

    Returns ``{"backend", "status", "default", "options", "profiles"}``:

    * ``backend`` is lowercased and stripped; unset or blank is ``default``.
    * ``status`` is ``read`` or ``unreadable``: the file, or a shape inside
      the `delegation` section, could not be interpreted. ``backend`` then
      still comes from the one-line `delegation.backend` scalar when that
      line is readable, so a caller knows not to write routes; only the
      options and profiles are unknown.
    * ``options`` are model_map options as
      ``{"name", "provider", "model", "reasoning_effort", "base_url"}``
      (absent fields are empty strings; credentials are never copied).
    * ``profiles`` are profile_routes profile names.
    * ``default`` is the backend's own default option or profile name.
    """
    empty: dict[str, Any] = {
        "backend": DEFAULT_BACKEND,
        "status": STATUS_READ,
        "default": "",
        "options": [],
        "profiles": [],
    }
    text, _, error = _read_config_snapshot(_config_path(hermes_home))
    if error:
        return {**empty, "status": STATUS_UNREADABLE}
    try:
        section = delegation_section(text)
    except _Unsupported:
        backend = read_delegation_settings(hermes_home, ("backend",)).get("backend", "")
        return {
            **empty,
            "backend": backend.strip().lower() or DEFAULT_BACKEND,
            "status": STATUS_UNREADABLE,
        }
    return backend_mode_from_section(section)


def backend_mode_from_section(section: Mapping[str, Any] | None) -> dict[str, Any]:
    """`read_backend_mode`'s answer for an already-parsed `delegation` mapping."""
    section = section if isinstance(section, Mapping) else {}
    raw = section.get("backend")
    backend = raw.strip().lower() if isinstance(raw, str) else ""
    backend = backend or DEFAULT_BACKEND
    result: dict[str, Any] = {
        "backend": backend,
        "status": STATUS_READ,
        "default": "",
        "options": [],
        "profiles": [],
    }
    backends = section.get("backends")
    settings = backends.get(backend) if isinstance(backends, Mapping) else None
    if isinstance(backends, _Flow) or isinstance(settings, _Flow):
        return {**result, "status": STATUS_UNREADABLE}
    if not isinstance(settings, Mapping):
        return result
    default = settings.get("default")
    if isinstance(default, str):
        result["default"] = _name(default)
    entries = settings.get("options" if backend == MODEL_MAP_BACKEND else "profiles")
    if isinstance(entries, _Flow) or (
        isinstance(entries, list) and any(isinstance(entry, _Flow) for entry in entries)
    ):
        return {**result, "status": STATUS_UNREADABLE}
    if backend == MODEL_MAP_BACKEND:
        result["options"] = _options(settings.get("options"))
    elif backend == PROFILE_ROUTES_BACKEND:
        result["profiles"] = _profiles(settings.get("profiles"))
    return result


def _name(value: object) -> str:
    if not isinstance(value, str):
        return ""
    name = " ".join(value.split())
    return name if 0 < len(name) <= _NAME_LIMIT else ""


def _normalize_provider(provider: str) -> str:
    key = provider.strip().casefold()
    return _PROVIDER_ALIASES.get(key, key)


def _parse_daybreak(value: object) -> bool | None:
    """Hermes `model_map`'s ``daybreak`` field: bool or absent; anything else skips the option."""
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, Quoted) or not isinstance(value, str):
        return None
    raw = value.strip()
    if raw in {"true", "True", "TRUE"}:
        return True
    if raw in {"false", "False", "FALSE"}:
        return False
    return None


def _options(raw: object) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    options: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in raw:
        if not isinstance(entry, Mapping):
            continue
        name = _name(entry.get("name"))
        if not name or name in seen:
            continue
        daybreak = _parse_daybreak(entry.get("daybreak"))
        if daybreak is None:
            continue
        option: dict[str, Any] = {"name": name}
        for field in _OPTION_FIELDS:
            value = entry.get(field)
            option[field] = value.strip() if isinstance(value, str) else ""
        if daybreak and _normalize_provider(option["provider"]) != "openai-codex":
            continue
        option["daybreak"] = daybreak
        seen.add(name)
        options.append(option)
    return options


def _profiles(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    names: list[str] = []
    for entry in raw:
        name = _name(entry.get("name")) if isinstance(entry, Mapping) else _name(entry)
        if name and name not in names:
            names.append(name)
    return names


# ── option matching ──────────────────────────────────────────────────────


def _same_model(left: str, right: str) -> bool:
    a, b = left.strip().casefold(), right.strip().casefold()
    if not a or not b:
        return False
    return a == b or a.rsplit("/", 1)[-1] == b.rsplit("/", 1)[-1]


def is_fast_tier(option: Mapping[str, Any]) -> bool:
    """Whether a model_map option asks Hermes for a fast speed tier."""
    return str(option.get("service_tier", "") or "").strip().casefold() in _FAST_TIERS


def is_daybreak_option(option: Mapping[str, Any]) -> bool:
    """Whether a model_map option opts into OpenAI's Daybreak trusted-access program."""
    return option.get("daybreak") is True


def options_for(
    options: Sequence[Mapping[str, Any]],
    alias: str,
    effort: str,
    *,
    wire_model: str = "",
    provider: str = "",
    prefer_fast: bool = False,
) -> list[str]:
    """Every model_map option that runs this chain entry, the preferred speed tier first.

    An option matches when it is not a Daybreak-only route, its model is the
    entry's alias or wire model (provider path ignored), its provider -- when
    both name one, after Hermes alias normalization -- agrees, and its effort
    is the entry's or unset. An option with a different effort is not the same
    lane and does not match. Options whose speed tier is the preferred one
    (fast under ``prefer_fast``, normal otherwise) come first; within a tier
    the user's own order holds.
    """
    wanted_provider = _normalize_provider(provider) if provider else ""
    matched: list[Mapping[str, Any]] = []
    for option in options:
        if is_daybreak_option(option):
            continue
        model = str(option.get("model", "") or "")
        if not (_same_model(model, alias) or (wire_model and _same_model(model, wire_model))):
            continue
        option_provider = _normalize_provider(str(option.get("provider", "") or ""))
        if wanted_provider and option_provider and option_provider != wanted_provider:
            continue
        option_effort = str(option.get("reasoning_effort", "") or "").strip().casefold()
        if option_effort and option_effort != effort.strip().casefold():
            continue
        matched.append(option)
    preferred = [option for option in matched if is_fast_tier(option) == prefer_fast]
    rest = [option for option in matched if is_fast_tier(option) != prefer_fast]
    return [str(option.get("name", "")) for option in preferred + rest]


def option_for(
    options: Sequence[Mapping[str, Any]],
    alias: str,
    effort: str,
    *,
    wire_model: str = "",
    provider: str = "",
    prefer_fast: bool = False,
) -> str:
    """The user's model_map option that runs this chain entry, or ``""``: the first of `options_for`."""
    names = options_for(options, alias, effort, wire_model=wire_model, provider=provider, prefer_fast=prefer_fast)
    return names[0] if names else ""


def option_chain(
    chain: Sequence[tuple[str, str]],
    options: Sequence[Mapping[str, Any]],
    routes: Mapping[str, tuple[str, str]] | None = None,
    *,
    prefer_fast: bool = False,
) -> list[dict[str, str]]:
    """A category chain carried onto the user's options, in chain order.

    Each entry is ``{"option", "alias", "reasoning_effort"}``; chain entries
    no option serves are dropped, and an option already named earlier in the
    chain is not repeated. An entry served by several options (one model at
    two speed tiers) carries each, the preferred tier first, so a refused
    tier falls over to the same model at the other. ``routes`` maps an alias
    to ``(provider, wire model)`` the way `resolve_provider_model` reads it.
    """
    carried: list[dict[str, str]] = []
    named: set[str] = set()
    for alias, effort in chain:
        provider, wire_model = (routes or {}).get(alias, ("", ""))
        for name in options_for(options, alias, effort, wire_model=wire_model, provider=provider,
                                prefer_fast=prefer_fast):
            if name and name not in named:
                named.add(name)
                carried.append({"option": name, "alias": alias, "reasoning_effort": effort})
    return carried


def _local_host(base_url: str) -> bool:
    """Hermes' `is_local_endpoint`: loopback, container DNS, unqualified or `.local` hosts, private and Tailscale IPs (and MagicDNS names)."""
    raw = base_url.strip()
    try:
        host = (urlparse(raw if "://" in raw else f"//{raw}").hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    if not host:
        return False
    if (host in _LOCAL_HOSTS or host.endswith(_CONTAINER_LOCAL_SUFFIXES) or is_tailscale_hostname(host)
            or ("." not in host and ":" not in host)):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return bool(address.is_private or address.is_loopback or address.is_link_local
                or is_tailscale_address(address))


def is_local_option(option: Mapping[str, str]) -> bool:
    """Whether a model_map option runs on this machine or its private network.

    Known cloud-proxy providers (e.g. CLIProxyAPI on loopback) never count as
    local. Otherwise its ``base_url`` decides when it names one; with none,
    only a provider Hermes itself serves locally counts. A cloud provider never
    does.
    """
    provider = str(option.get("provider", "") or "").strip()
    if is_known_cloud_proxy_provider_id(provider):
        return False
    base_url = str(option.get("base_url", "") or "").strip()
    if base_url:
        return _local_host(base_url)
    return provider.casefold() in _LOCAL_PROVIDERS


def category_options(
    mode: Mapping[str, Any],
    chains: Mapping[str, Sequence[tuple[str, str]]],
    routes: Mapping[str, tuple[str, str]] | None = None,
) -> dict[str, list[str]]:
    """Each category's model_map option names in chain order, for `omh_dag`.

    Empty unless the backend is `model_map` and its options were read: no
    other backend takes an option OMH may choose.
    """
    if mode.get("backend") != MODEL_MAP_BACKEND or mode.get("status") != STATUS_READ:
        return {}
    options = list(mode.get("options") or [])
    return {
        str(category): [
            entry["option"]
            for entry in option_chain(chain, options, routes, prefer_fast=category in FAST_TIER_CATEGORIES)
        ]
        for category, chain in chains.items()
    }


def category_local_options(
    mode: Mapping[str, Any],
    chains: Mapping[str, Sequence[tuple[str, str]]],
    routes: Mapping[str, tuple[str, str]] | None = None,
) -> dict[str, list[str]]:
    """Each category's local model_map options, for a dag node marked ``local``.

    Only options `is_local_option` accepts: those the category's chain names
    first, in chain order, then every other local option in the user's
    order (a local model is rarely one a shipped chain names). Empty unless
    the backend is `model_map` and its options were read.
    """
    if mode.get("backend") != MODEL_MAP_BACKEND or mode.get("status") != STATUS_READ:
        return {}
    local = [option for option in mode.get("options") or [] if is_local_option(option)]
    result: dict[str, list[str]] = {}
    for category, chain in chains.items():
        named = [entry["option"] for entry in option_chain(chain, local, routes,
                                                            prefer_fast=category in FAST_TIER_CATEGORIES)]
        result[str(category)] = named + [str(option["name"]) for option in local if option["name"] not in named]
    return result


# ── a block-YAML reader for the `delegation` section ─────────────────────
# Each row is ``(indent, stripped, raw_line)``: blank lines have ``indent == -1``
# and comment lines keep their original text so block scalars (`|` / `>`) can
# include `#` lines and blank lines while structural steps skip them.


def _skip_trivia(rows: list[tuple[int, str, str]], index: int) -> int:
    while index < len(rows) and (rows[index][0] < 0 or rows[index][1].startswith("#")):
        index += 1
    return index


def _is_block_scalar_header(rest: str) -> bool:
    return bool(_BLOCK_SCALAR_RE.match(rest.strip()))


def _consume_block_scalar(
    rows: list[tuple[int, str, str]], index: int, parent_indent: int, header: str
) -> tuple[Quoted, int]:
    style = header.strip()[0]
    raw_lines: list[tuple[int, str]] = []
    block_indent: int | None = None
    scan = index
    while scan < len(rows):
        row_indent, _stripped, raw = rows[scan]
        if row_indent < 0:
            raw_lines.append((-1, ""))
            scan += 1
            continue
        if row_indent <= parent_indent:
            break
        if block_indent is None:
            block_indent = row_indent
        elif row_indent < block_indent:
            raise _Unsupported("inconsistent block scalar indentation")
        raw_lines.append((row_indent, raw))
        scan += 1
    # Trim trailing blank lines (the section's inter-key spacing, not scalar body).
    while raw_lines and raw_lines[-1][0] < 0:
        raw_lines.pop()
    if block_indent is None:
        return Quoted(""), scan
    text_lines = ["" if row_indent < 0 else raw[block_indent:] for row_indent, raw in raw_lines]
    if style == ">":
        return Quoted(" ".join(line.strip() for line in text_lines if line.strip())), scan
    return Quoted("\n".join(text_lines)), scan


def delegation_section(text: str) -> dict[str, Any] | None:
    """The top-level `delegation:` mapping of a config, or ``None`` when absent.

    Only that section is interpreted; the rest of the file is skipped by
    indentation, so an unusual shape elsewhere does not make this unreadable.
    """
    lines = text.removeprefix(BOM).splitlines()
    start = None
    for index, line in enumerate(lines):
        if line.startswith(("---", "...")) and index:
            raise _Unsupported("multi-document config")
        if line[:1].isspace() or not line.strip() or line.lstrip().startswith("#"):
            continue
        key, rest = _split_key(line.strip())
        if key == "delegation":
            if _scalar_text(rest):
                raise _Unsupported("delegation is not a mapping")
            start = index + 1  # last occurrence wins, as YAML loaders do
    if start is None:
        return None
    body: list[tuple[int, str, str]] = []
    for line in lines[start:]:
        stripped = line.strip()
        if not stripped:
            body.append((-1, "", ""))
            continue
        if not line[:1].isspace():
            if stripped.startswith("#"):
                body.append((0, stripped, line))
                continue
            break
        lead = line[: len(line) - len(line.lstrip())]
        if "\t" in lead:
            raise _Unsupported("tab indentation")
        body.append((len(lead), stripped, line))
    first = _skip_trivia(body, 0)
    if first >= len(body):
        return {}
    value, consumed = _block(body, first, body[first][0])
    consumed = _skip_trivia(body, consumed)
    if consumed != len(body) or not isinstance(value, dict):
        raise _Unsupported("unplaced line")
    return value


def _block(rows: list[tuple[int, str, str]], index: int, indent: int) -> tuple[Any, int]:
    index = _skip_trivia(rows, index)
    if rows[index][1].startswith("- ") or rows[index][1] == "-":
        return _sequence(rows, index, indent)
    return _mapping(rows, index, indent)


def _mapping(rows: list[tuple[int, str, str]], index: int, indent: int) -> tuple[dict[str, Any], int]:
    mapping: dict[str, Any] = {}
    while True:
        index = _skip_trivia(rows, index)
        if index >= len(rows):
            break
        row_indent, content, _raw = rows[index]
        if row_indent < indent:
            break
        if row_indent > indent or content.startswith("- ") or content == "-":
            raise _Unsupported("unexpected indentation")
        key, rest = _split_key(content)
        if key is None:
            raise _Unsupported("not a mapping entry")
        index += 1
        scalar_text = _scalar_text(rest)
        if scalar_text:
            if _is_block_scalar_header(scalar_text):
                mapping[key], index = _consume_block_scalar(rows, index, indent, scalar_text)
            else:
                mapping[key] = _scalar(rest)
            continue
        next_index = _skip_trivia(rows, index)
        if next_index < len(rows) and (
            rows[next_index][0] > indent
            or (rows[next_index][0] == indent and rows[next_index][1].startswith("-"))
        ):
            child_indent = rows[next_index][0]
            mapping[key], index = _block(rows, next_index, child_indent)
        else:
            mapping[key] = None
    return mapping, index


def _sequence(rows: list[tuple[int, str, str]], index: int, indent: int) -> tuple[list[Any], int]:
    items: list[Any] = []
    while True:
        index = _skip_trivia(rows, index)
        if index >= len(rows):
            break
        row_indent, content, _raw = rows[index]
        if row_indent < indent or not (content.startswith("- ") or content == "-"):
            if row_indent > indent:
                raise _Unsupported("unexpected indentation")
            break
        if row_indent > indent:
            raise _Unsupported("unexpected indentation")
        rest = content[1:].lstrip(" ")
        item_indent = indent + (len(content) - len(rest))
        index += 1
        if not rest:
            next_index = _skip_trivia(rows, index)
            if next_index < len(rows) and rows[next_index][0] > indent:
                value, index = _block(rows, next_index, rows[next_index][0])
                items.append(value)
            else:
                items.append(None)
            continue
        if _is_block_scalar_header(rest):
            value, index = _consume_block_scalar(rows, index, indent, rest)
            items.append(value)
            continue
        key, _ = _split_key(rest)
        if key is None:
            items.append(_scalar(rest))
            continue
        # `- key: value` opens a mapping whose further keys sit at item_indent.
        head: list[tuple[int, str, str]] = [(item_indent, rest, " " * item_indent + rest)]
        while index < len(rows):
            next_indent, next_stripped, next_raw = rows[index]
            if next_indent < 0:
                head.append(rows[index])
                index += 1
                continue
            if next_indent >= item_indent:
                head.append((next_indent, next_stripped, next_raw))
                index += 1
                continue
            break
        value, consumed = _mapping(head, 0, item_indent)
        consumed = _skip_trivia(head, consumed)
        if consumed != len(head):
            raise _Unsupported("unplaced line")
        items.append(value)
    return items, index


def _split_key(content: str) -> tuple[str | None, str]:
    if content[:1] in {"'", '"'}:
        quote = content[0]
        end = content.find(quote, 1)
        if end < 0:
            return None, ""
        tail = content[end + 1 :]
        if not tail.startswith(":") or (len(tail) > 1 and not tail[1].isspace()):
            return None, ""
        return content[1:end], tail[1:]
    if content[:1] in {"[", "{", "&", "*", "!", "|", ">", "?"}:
        raise _Unsupported("unsupported node")
    for position, char in enumerate(content):
        if char == ":" and (position + 1 == len(content) or content[position + 1].isspace()):
            key = content[:position].strip()
            return (key or None), content[position + 1 :]
        if char == "#" and position and content[position - 1].isspace():
            break
    return None, ""


def _scalar_text(rest: str) -> str:
    value = rest.strip()
    if value.startswith("#"):
        return ""
    return value


def _decode_single_quoted(value: str) -> Quoted:
    out: list[str] = []
    pos = 1
    length = len(value)
    while pos < length:
        char = value[pos]
        if char == "'":
            if pos + 1 < length and value[pos + 1] == "'":
                out.append("'")
                pos += 2
                continue
            trailing = value[pos + 1 :].strip()
            if trailing and not trailing.startswith("#"):
                raise _Unsupported("text after quoted scalar")
            return Quoted("".join(out))
        out.append(char)
        pos += 1
    raise _Unsupported("unterminated quote")


def _decode_double_quoted(value: str) -> Quoted:
    out: list[str] = []
    pos = 1
    length = len(value)
    while pos < length:
        char = value[pos]
        if char == '"':
            trailing = value[pos + 1 :].strip()
            if trailing and not trailing.startswith("#"):
                raise _Unsupported("text after quoted scalar")
            return Quoted("".join(out))
        if char == "\\":
            if pos + 1 >= length:
                raise _Unsupported("unterminated escape")
            nxt = value[pos + 1]
            if nxt in _DOUBLE_ESCAPES:
                out.append(_DOUBLE_ESCAPES[nxt])
                pos += 2
                continue
            if nxt == "x" and pos + 4 <= length:
                try:
                    out.append(chr(int(value[pos + 2 : pos + 4], 16)))
                except ValueError as exc:
                    raise _Unsupported("invalid hex escape") from exc
                pos += 4
                continue
            if nxt == "u" and pos + 6 <= length:
                try:
                    out.append(chr(int(value[pos + 2 : pos + 6], 16)))
                except ValueError as exc:
                    raise _Unsupported("invalid unicode escape") from exc
                pos += 6
                continue
            raise _Unsupported("unsupported escape")
        out.append(char)
        pos += 1
    raise _Unsupported("unterminated quote")


def _scalar(rest: str) -> Any:
    value = rest.strip()
    if value[:1] in {"[", "{"}:
        return _flow_value(value)
    if value[:1] in {"&", "*", "!", "|", ">"}:
        raise _Unsupported("unsupported scalar")
    if value[:1] == "'":
        return _decode_single_quoted(value)
    if value[:1] == '"':
        return _decode_double_quoted(value)
    for position, char in enumerate(value):
        if char == "#" and position and value[position - 1].isspace():
            value = value[:position].rstrip()
            break
    if value in {"", "~", "null", "Null", "NULL"}:
        return None
    return value
