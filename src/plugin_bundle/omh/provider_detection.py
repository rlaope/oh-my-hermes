"""Which providers Hermes itself is linked to, read from what Hermes records.

The entitlement document (`routing/providers.json`) is what the operator
SAID they hold, recorded once by the `omh setup` interview. Most machines
never answer it, and the ones that did answered before the next `hermes
auth` login or the next provider block in `config.yaml`. This module reads
the four places Hermes keeps a linked provider and turns them into the same
`provider id -> kind` shape the document uses, so the chain shaping and the
pickers can count a provider the moment Hermes can use it:

- `config.yaml`: every `providers.<id>` key and `model.provider`. An id the
  registry knows carries its vendor family. Anything else is the operator's
  own endpoint (`og`, `work-gateway`), and the block says where it points:
  a `base_url` naming a vendor's documented API host carries that vendor's
  family (`ENDPOINT_HOST_FAMILIES`, exact hosts only), and anything else
  counts as a `gateway` -- a relay the operator declared on purpose, which
  is the one case where "serves every family" is the honest default rather
  than a guess; a custom block whose `base_url` is a loopback address
  (LM Studio, a local Ollama) serves nothing the catalog names and is left
  out.
- `auth.json`: the ids under `providers`, the `credential_pool` entries
  Hermes itself would count (its explicit flows -- device code, PKCE, a
  manual add -- and an `env:`-seeded row whose variable is still in `.env`;
  never a credential borrowed from another CLI), plus `active_provider`.
  This is where a subscription login lands (`hermes auth` for Codex, Nous,
  Qwen, xAI). Only ids and the `source` label are read; no token, key, or
  timestamp is copied anywhere.
- `plugins/`: a model-provider plugin Hermes itself would load, found by
  the rules of Hermes' own provider discovery (`providers/__init__.py`): a
  directory under `plugins/model-providers/`, or one cloned flat into
  `plugins/` whose `plugin.yaml` (or `plugin.yml`) declares top-level
  `kind: model-provider`, with an `__init__.py`, and not named in
  `plugins.disabled` by its directory, `model-providers/<dir>`, or its
  manifest `name`. A model-provider plugin needs no `plugins.enabled`
  entry. Only a plugin whose name (after any `HERMES_PLUGIN_PROVIDER_IDS`
  manifest-to-provider-id translation) is in `HERMES_PLUGIN_PROVIDER_KINDS`
  counts; the manifest's `kind` and `name` are the only fields read.
- `.env`: the variable NAMES Hermes' registry lists for its API-key
  providers. A value is only told apart from an empty one and never copied
  or returned, and the process environment is not read: a key exported only
  in a shell is not something Hermes recorded, and reading it would make the
  same home answer differently per terminal (and every test answer
  differently per developer). The setup interview, where a person confirms
  each row, still offers shell-exported names.

Detection is read-only and invokes nothing. A found id is evidence that
Hermes is linked to the provider, not that the account works or has quota;
the serving rule stays fail-open around it (`alias_is_served`). Ids that
name a Hermes provider whose models the catalog never describes (MiniMax,
StepFun, LM Studio) are ignored rather than mapped to `unknown`, because
`unknown` is a multi-vendor kind and would count every model as served on
the strength of a key OMH cannot place. `CLAUDE_CODE_OAUTH_TOKEN` is
likewise not evidence: Hermes' own registry marks it implicit (Claude Code
sets it, the operator did not configure Anthropic in Hermes). Hermes can
spend a Claude subscription's plan allowance only through a provider
plugin that registers it (`claude-subscription-directsdk-experimental`),
and that plugin -- not the token -- is what counts.

Standalone: this module is copied into `$HERMES_HOME/plugins/omh` and
imports nothing from the `omh` package. The registry tables below mirror
Hermes' `hermes_cli/auth.py` and stay in the entitlement vocabulary;
`tests/test_provider_detection.py` pins that every kind is one the
document accepts.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any, Collection, Iterable, Mapping

from . import runtime_paths
from .route_endpoint_guard import managed_config_layer

PROVIDER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")

LINKED_SOURCE_LOGIN = "login"
LINKED_SOURCE_CONFIG = "config"
LINKED_SOURCE_PLUGIN = "plugin"
LINKED_SOURCE_ENV = "env"
# Strongest evidence first: a login is an authenticated account, a config
# key is a selection, an installed provider plugin is a provider Hermes
# registers on its own, a variable name is a hint. One row per id; the
# strongest source names it.
LINKED_SOURCE_ORDER: tuple[str, ...] = (
    LINKED_SOURCE_LOGIN,
    LINKED_SOURCE_CONFIG,
    LINKED_SOURCE_PLUGIN,
    LINKED_SOURCE_ENV,
)

# Hermes provider id -> entitlement kind. Vendor providers carry their
# family; relays that serve models of every family are `gateway`. Hermes
# ids absent here contribute nothing (see the module docstring).
HERMES_PROVIDER_KINDS: dict[str, str] = {
    "anthropic": "anthropic",
    "openai": "openai",
    "openai-api": "openai",
    "openai-codex": "openai-codex",
    "openrouter": "openrouter",
    "opencode-zen": "opencode",
    "opencode-go": "opencode",
    "opencode-free": "opencode",
    "zai": "zai",
    "kimi-coding": "kimi-coding",
    "kimi-coding-cn": "kimi-coding",
    "deepseek": "deepseek",
    "gemini": "gemini",
    # The Google AI Ultra plan sign-in from Hermes' official Google plugin
    # ("Sign in with Google (AI Ultra)" under `hermes model` -> Google):
    # its PKCE login lands in `credential_pool["google-ai-ultra"]` with a
    # `manual:` source, which `_pool_entry_is_explicit` counts. Its own kind,
    # not `gemini`, because the plan serves only the plan models (no Gemini 4
    # Argon). The sign-in lasts 7 days with no silent renewal, and an expired
    # grant still counts: the plugin deletes only its own account store, and
    # only on `invalid_grant`, while the auth.json pool row stays. So
    # `omh model-chains show` names the renewal and, when the plugin's store
    # records it, the grant's end (`google_ai_ultra_grant_expiry`).
    "google-ai-ultra": "google-ai-ultra",
    # The plugin's legacy aliases of the same provider (google/account.py),
    # read so a `model.provider: solstice` config is the plan, not a gateway.
    # Config only: an auth.json row under one of these ids is the plugin's
    # unusable legacy pilot row and is not counted
    # (GOOGLE_AI_ULTRA_LEGACY_IDS in `detect_linked_providers`).
    "google-account": "google-ai-ultra",
    "solstice": "google-ai-ultra",
    "solstice-oauth": "google-ai-ultra",
    "xai": "xai",
    "xai-oauth": "xai",
    "qwen-oauth": "qwen-oauth",
    "alibaba": "qwen-oauth",
    "alibaba-coding-plan": "qwen-oauth",
    "opengateway": "gateway",
    "nous": "gateway",
    "copilot": "gateway",
    "copilot-acp": "gateway",
    "nvidia": "gateway",
    "ollama-cloud": "gateway",
    "bedrock": "gateway",
    "vertex": "gateway",
    "azure-foundry": "gateway",
    "custom": "gateway",
}

# The Google plugin's legacy ids for the plan. They name the plan when a
# config selects one, but a login stored under one is a legacy pilot row the
# plugin itself no longer uses, so the auth-store read skips them.
GOOGLE_AI_ULTRA_LEGACY_IDS: frozenset[str] = frozenset({"google-account", "solstice", "solstice-oauth"})

# Model-provider plugin manifest `name` -> registered Hermes provider id,
# for plugins whose manifest name differs from the provider id they
# register with Hermes (e.g. `antigravity-acp-provider` registers
# `antigravity-acp`). Plugins whose manifest name IS their provider id
# need no entry here.
HERMES_PLUGIN_PROVIDER_IDS: dict[str, str] = {
    "antigravity-acp-provider": "antigravity-acp",
}

# Registered Hermes provider id for a model-provider plugin -> entitlement
# kind. Same rule as the table above: a plugin absent here contributes
# nothing, and none maps to `unknown` or `gateway` on a guess.
HERMES_PLUGIN_PROVIDER_KINDS: dict[str, str] = {
    "claude-subscription-directsdk-experimental": "anthropic",
    "antigravity-acp": "google-ai-ultra",
}

# The manifest `kind` Hermes' provider discovery imports from a flat
# `plugins/<dir>/` install; every other kind there belongs to its general
# plugin manager.
MODEL_PROVIDER_PLUGIN_KIND = "model-provider"
MODEL_PROVIDERS_PLUGIN_DIR = "model-providers"

# Variable NAME -> Hermes provider id, from the registry's `api_key_env_vars`
# for the providers above, plus three names the retired setup hint table
# offered and Hermes' registry does not list -- MOONSHOT_API_KEY (Moonshot's
# own platform spelling), OPENGATEWAY_API_KEY (OMH's gateway; see
# `hermes_child_dispatch._PROVIDER_ENV`), QWEN_API_KEY -- kept so a machine
# that answered the interview by one of them keeps being offered it.
# Generic tokens Hermes also accepts (GH_TOKEN, GITHUB_TOKEN, HF_TOKEN) are
# deliberately absent: they are set for reasons that have nothing to do with
# inference, and a relay they would imply counts every model as served.
# CLAUDE_CODE_OAUTH_TOKEN is absent because Hermes' registry lists it under
# `_IMPLICIT_ENV_VARS` (see the docstring).
HERMES_ENV_KEY_PROVIDERS: dict[str, str] = {
    "ANTHROPIC_API_KEY": "anthropic",
    "ANTHROPIC_TOKEN": "anthropic",
    "OPENAI_API_KEY": "openai-api",
    "OPENROUTER_API_KEY": "openrouter",
    "OPENGATEWAY_API_KEY": "opengateway",
    "GLM_API_KEY": "zai",
    "ZAI_API_KEY": "zai",
    "Z_AI_API_KEY": "zai",
    "KIMI_API_KEY": "kimi-coding",
    "KIMI_CODING_API_KEY": "kimi-coding",
    "KIMI_CN_API_KEY": "kimi-coding-cn",
    "MOONSHOT_API_KEY": "kimi-coding",
    "DEEPSEEK_API_KEY": "deepseek",
    "GOOGLE_API_KEY": "gemini",
    "GEMINI_API_KEY": "gemini",
    "XAI_API_KEY": "xai",
    "QWEN_API_KEY": "qwen-oauth",
    "DASHSCOPE_API_KEY": "alibaba",
    "ALIBABA_CODING_PLAN_API_KEY": "alibaba-coding-plan",
    "OPENCODE_ZEN_API_KEY": "opencode-zen",
    "OPENCODE_GO_API_KEY": "opencode-go",
    "COPILOT_GITHUB_TOKEN": "copilot",
    "NVIDIA_API_KEY": "nvidia",
    "OLLAMA_API_KEY": "ollama-cloud",
}

# Variable NAME -> Hermes provider id, read only by the consent check in
# `omh_delegate_route`, never by `detect_linked_providers`. A relay in the
# tables above counts as an account of kind `gateway`, which serves every
# alias, so chain shaping turns off for everyone holding its key or login. A
# provider here has no row in `HERMES_PROVIDER_KINDS` either: its key or auth
# store entry only lets a route that names it pass, there and in the serving
# rule (`route_only_providers` in `effective_provider_entitlements`). A
# `providers.<id>` block or `model.provider: <id>` in `config.yaml` still
# counts as a `gateway` the person declared.
ROUTE_ONLY_ENV_KEY_PROVIDERS: dict[str, str] = {
    "AI_GATEWAY_API_KEY": "ai-gateway",
    "COMMANDCODE_API_KEY": "commandcode",
    "KILOCODE_API_KEY": "kilocode",
}

# `model.provider: auto` is Hermes' resolution mode, not an account.
NON_PROVIDER_IDS: frozenset[str] = frozenset({"auto"})

GATEWAY_KIND = "gateway"

# Mirror of Hermes' `_EXPLICIT_POOL_SOURCES` (hermes_cli/auth.py): the
# credential-pool rows a person created through a Hermes flow. A row from
# another CLI's store (`claude_code`, `gh_cli`, `qwen-cli`) is borrowed, not
# linked, and Hermes itself does not count it as configuring the provider.
EXPLICIT_POOL_SOURCES: frozenset[str] = frozenset({"device_code", "loopback_pkce", "hermes_pkce", "manual"})

# Hosts a custom `providers.<id>.base_url` can name that serve a local model
# under a local name, never a catalog alias.
LOCAL_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "0.0.0.0", "::1", "[::1]", "host.docker.internal"})

# Endpoint host -> vendor family, for a `providers.<id>` block whose id says
# nothing (`custom`, `work-relay`). The block already carries the one fact
# that answers "what does this serve": its `base_url`. Reading the host is
# not a guess -- it is the vendor's own documented API endpoint, and it is
# the same evidence class as a config key, never a claim about an account,
# a tier, or a quota.
#
# EXACT hosts only, and only hosts that name a family in the entitlement
# vocabulary. A substring rule would resolve `openrouter.my-company.net` to
# `openrouter` and promote models in front of a chain that cannot serve
# them; a private gateway is unknowable from its URL and stays unresolved,
# which is what `omh model-chains provider set` exists for. Relay endpoints
# (NVIDIA NIM, Nous Portal) are deliberately absent: the honest kind for a
# multi-vendor relay is `gateway`, which is exactly what the fallback below
# already records, so an entry for one would change nothing.
ENDPOINT_HOST_FAMILIES: dict[str, str] = {
    "openrouter.ai": "openrouter",
    "api.anthropic.com": "anthropic",
    "api.openai.com": "openai",
    "api.deepseek.com": "deepseek",
    "api.x.ai": "xai",
    "generativelanguage.googleapis.com": "gemini",
    "api.z.ai": "zai",
    "open.bigmodel.cn": "zai",
    "api.moonshot.ai": "kimi-coding",
    "api.moonshot.cn": "kimi-coding",
    "dashscope.aliyuncs.com": "qwen-oauth",
    "dashscope-intl.aliyuncs.com": "qwen-oauth",
}


def _read_text(path: Path) -> str:
    # `utf-8-sig`, like Hermes' own auth-store reader: a BOM is skipped, not
    # parsed as the first character of a JSON document.
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return ""


def _base_url_host(value: str) -> str:
    text = value.strip().strip("\"'")
    if "://" in text:
        text = text.split("://", 1)[1]
    host = text.split("/", 1)[0].split("@")[-1]
    if host.startswith("[") and "]" in host:
        return host[: host.index("]") + 1].lower()
    return host.rsplit(":", 1)[0].lower() if host.count(":") == 1 else host.lower()


def config_provider_base_url_hosts(config_text: str) -> dict[str, str]:
    """`providers.<id>` -> the host of its `base_url`, in config order.

    Line-shaped like `configured_provider_ids`: a four-space `base_url:` line
    under a two-space provider key. The first `base_url` in a block wins, a
    block without one is absent, and the host is lowercased by
    `_base_url_host`. Both questions the host answers -- "is this a local
    model server" and "which vendor's endpoint is this" -- read this one
    mapping, so there is one parser and the two can never disagree about
    what a block points at.
    """
    hosts: dict[str, str] = {}
    in_providers = False
    current = ""
    for line in config_text.splitlines():
        stripped = line.strip()
        if not line.startswith(" ") and stripped:
            in_providers = stripped == "providers:"
            current = ""
            continue
        if not in_providers or not stripped or stripped.startswith("#"):
            continue
        if line.startswith("  ") and not line.startswith("    "):
            key, separator, _rest = stripped.partition(":")
            current = key.strip().strip("\"'") if separator else ""
            continue
        if current and line.startswith("    ") and not line.startswith("      "):
            key, separator, rest = stripped.partition(":")
            if separator and key.strip() == "base_url" and current not in hosts:
                hosts[current] = _base_url_host(rest.split("#", 1)[0])
    return hosts


def config_provider_declared_models(config_text: str) -> dict[str, frozenset[str]]:
    """`providers.<id>` -> the model ids its `models:` section lists, casefolded.

    Read line-shaped like `config_provider_base_url_hosts`: under a
    four-space `models:` key, each six-space mapping key
    (`claude-opus-5-5:`), `- id` list item, or `- id: x` / `- name: x` item.
    These are the entries Hermes itself matches when it maps a model back to
    the `custom:<name>` block that serves it
    (`find_custom_provider_identity_by_model`). `default_model` is not read:
    a default says which model a block starts on, not which ones it has. A
    block with no `models:` section is absent, never an empty set, so
    "lists nothing" and "lists these" can never be confused.
    """
    declared: dict[str, set[str]] = {}
    in_providers = False
    current = ""
    in_models = False
    for line in config_text.splitlines():
        stripped = line.strip()
        if not line.startswith(" ") and stripped:
            in_providers = stripped == "providers:"
            current, in_models = "", False
            continue
        if not in_providers or not stripped or stripped.startswith("#"):
            continue
        if line.startswith("  ") and not line.startswith("    "):
            key, separator, _rest = stripped.partition(":")
            current = key.strip().strip("\"'") if separator else ""
            in_models = False
            continue
        if not current:
            continue
        if line.startswith("    ") and not line.startswith("      "):
            key, separator, _rest = stripped.partition(":")
            in_models = bool(separator) and key.strip() == "models"
            continue
        if not in_models or line.startswith("        "):
            continue
        entry = stripped.split("#", 1)[0].strip()
        # A colon inside a tag (qwen3:8b) belongs to the id, including
        # when that id is itself a mapping key. A block mapping delimiter
        # must follow the closing quote and precede whitespace or EOL.
        listing = entry.startswith("- ")
        item = entry[2:].strip() if listing else entry
        pair = re.fullmatch(r"""("[^"]*"|'[^']*'|[^'"].*?):(?:\s+(.*))?""", item)
        if listing:
            if pair and pair[1].strip() not in ("id", "name"):
                continue
            model_id = ((pair[2] or "") if pair else item).strip().strip("\"'")
        else:
            model_id = pair[1].strip().strip("\"'") if pair else ""
        if model_id:
            declared.setdefault(current, set()).add(model_id.casefold())
    return {provider_id: frozenset(models) for provider_id, models in declared.items()}


def local_config_provider_ids(config_text: str) -> list[str]:
    """`providers.<id>` keys whose `base_url` names a loopback host.

    Such a block is a local model server (LM Studio, Ollama) serving a local
    model under a local name; counting it as a gateway would mark every
    catalog model served on this machine.
    """
    return [
        provider_id
        for provider_id, host in config_provider_base_url_hosts(config_text).items()
        if host in LOCAL_HOSTS
    ]


def endpoint_family_for_host(host: str) -> str:
    """The vendor family an endpoint host names, or "" when none does.

    Exact match only (see `ENDPOINT_HOST_FAMILIES`): a host the table does
    not name is unresolved, never approximated.
    """
    return ENDPOINT_HOST_FAMILIES.get(str(host or "").strip().lower(), "")


def configured_provider_ids(config_text: str) -> list[str]:
    """`providers.<id>` keys plus `model.provider`, in config order.

    Line-shaped like every other config reader in the bundle (no YAML
    dependency); `model.provider` leads when it is not already a key, the
    first non-empty value wins, quotes and a trailing comment are stripped,
    and the top-level dotted spelling `model.provider: x` is read too.
    `omh.config_adapter.configured_provider_ids` IS this function (imported
    there), so the core side and the bundle cannot read a config apart.
    """
    ids: list[str] = []
    default_provider = ""
    section = ""
    for line in config_text.splitlines():
        stripped = line.strip()
        if not line.startswith(" ") and stripped:
            section = stripped.rstrip(":") if stripped.endswith(":") else ""
            if stripped.startswith("model.provider:") and not default_provider:
                default_provider = stripped[len("model.provider:"):].split("#", 1)[0].strip().strip("\"'")
            continue
        if not stripped or stripped.startswith("#"):
            continue
        if not (line.startswith("  ") and not line.startswith("    ")):
            continue
        key, separator, rest = stripped.partition(":")
        key = key.strip().strip("\"'")
        if not separator or not key:
            continue
        if section == "providers" and key not in ids:
            ids.append(key)
        elif section == "model" and key == "provider" and not default_provider:
            value = rest.split("#", 1)[0].strip().strip("\"'")
            default_provider = value
    if default_provider and default_provider not in ids:
        ids.insert(0, default_provider)
    return ids


def _env_value_is_empty(raw_value: str) -> bool:
    """Whether a `.env` value says nothing, by Hermes' own tokenizer.

    Blank, or a quoted blank with at most a comment after it. An unquoted
    `# note` stays a value, as it does for Hermes.
    """
    value = raw_value.strip()
    if value[:1] not in ("'", '"'):
        return not value
    inner, closed, rest = value[1:].partition(value[0])
    return bool(closed) and not inner.strip() and (not rest.strip() or rest.lstrip().startswith("#"))


def env_key_names(
    hermes_home: Path,
    environ: Mapping[str, str] | None = None,
    *,
    allowed: Collection[str] | None = None,
) -> list[str]:
    """Variable NAMES present in `<hermes_home>/.env`, plus ``environ`` when given.

    Sorted, and no value is copied or returned. A line with an empty value
    (`X=`, `X=""`) is not a key, because Hermes then has no credential to use;
    as in Hermes, the last line for a name decides. ``environ`` names are taken
    as given. Only names in ``allowed`` are returned, and ``allowed`` defaults
    to the registry table, so the name can still be printed beside a provider
    row. Detection passes no
    ``environ`` (see the module docstring); the setup interview passes the
    process environment because a person confirms every row it offers.

    The parameter exists so a caller asking about credential names OUTSIDE
    the provider registry -- the Jev sidekick posture reader is the first --
    gets the same names-only scan without its names joining
    ``HERMES_ENV_KEY_PROVIDERS``. That table feeds
    ``effective_provider_entitlements``, so a name added to it reorders every
    mixture chain naming an affected alias. A parameter is the seam; enrolment
    is not.
    """
    permitted = HERMES_ENV_KEY_PROVIDERS if allowed is None else allowed
    names = {name for name in (environ or {}) if name in permitted}
    filled: dict[str, bool] = {}
    for line in _read_text(hermes_home / ".env").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("export "):
            stripped = stripped[len("export "):].lstrip()
        name, separator, value = stripped.partition("=")
        if separator and name.strip() in permitted:
            filled[name.strip()] = not _env_value_is_empty(value)
    return sorted(names | {name for name, is_filled in filled.items() if is_filled})


def _unquote_scalar(value: str) -> str:
    """A YAML scalar's text: a quoted one is read before any `#`, so `"a#b"` is `a#b`.

    An unquoted one ends at a comment (`#` after whitespace, or at its start).
    """
    cleaned = value.strip()
    if cleaned[:1] in ("'", '"'):
        closing = cleaned.find(cleaned[0], 1)
        if closing > 0:
            return cleaned[1:closing].strip()
    return re.split(r"(?:^|\s)#", cleaned, maxsplit=1)[0].strip()


def _flow_list_items(body: str) -> list[str]:
    return [item for item in (_unquote_scalar(part) for part in body.split(",")) if item]


def config_disabled_plugins(config_text: str) -> frozenset[str]:
    """The names under `plugins.disabled` in a Hermes `config.yaml`.

    Line-shaped like the other config readers here (no YAML dependency):
    a block list (`- name` lines, at or below the key's indent) or a flow
    `[a, b]` list, on one line or continued over several, under the
    top-level `plugins:` mapping. A scalar is not a list and names nothing,
    as in Hermes (`_get_disabled_plugins`).
    """
    names: list[str] = []
    in_plugins = False
    child_indent: int | None = None
    list_indent: int | None = None
    flow: list[str] | None = None
    for line in config_text.splitlines():
        if flow is not None:
            body = re.split(r"(?:^|\s)#", line, maxsplit=1)[0]
            if "]" in body:
                flow.append(body.split("]", 1)[0])
                names.extend(_flow_list_items(",".join(flow)))
                flow = None
            else:
                flow.append(body)
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not line.startswith((" ", "\t")):
            in_plugins = stripped.split("#", 1)[0].strip() == "plugins:"
            child_indent = list_indent = None
            continue
        if not in_plugins:
            continue
        indent = len(line) - len(line.lstrip(" \t"))
        if list_indent is not None:
            if stripped.startswith("-") and indent >= list_indent:
                item = _unquote_scalar(stripped[1:])
                if item:
                    names.append(item)
                continue
            list_indent = None
        if child_indent is None:
            child_indent = indent
        if indent != child_indent:
            continue
        key, separator, rest = stripped.partition(":")
        if not separator or key.strip().strip("\"'") != "disabled":
            continue
        value = re.split(r"(?:^|\s)#", rest, maxsplit=1)[0].strip()
        if not value:
            list_indent = indent
        elif value.startswith("[") and value.endswith("]"):
            names.extend(_flow_list_items(value[1:-1]))
        elif value.startswith("["):
            flow = [value[1:]]
    return frozenset(names)


def plugin_manifest_field(plugin_dir: Path, key: str) -> str | None:
    """A top-level ``key`` of the plugin's `plugin.yaml` (else `plugin.yml`), or None.

    Mirrors Hermes' `_manifest_field`: the first manifest file that exists
    decides, and a key it lacks is None even when the other spelling has it.
    Only unindented lines are read, so a nested `kind:` never answers.
    """
    for filename in ("plugin.yaml", "plugin.yml"):
        manifest = plugin_dir / filename
        if not manifest.is_file():
            continue
        for line in _read_text(manifest).splitlines():
            if not line or line[0] in " \t#":
                continue
            name, separator, value = line.partition(":")
            if separator and name.strip() == key:
                return _unquote_scalar(value) or None
        return None
    return None


def _plugin_child_dirs(directory: Path) -> list[Path]:
    try:
        return sorted(child for child in directory.iterdir() if child.is_dir() and not child.name.startswith(("_", ".")))
    except OSError:
        return []


def installed_provider_plugins(hermes_home: Path, config_text: str) -> list[tuple[str, str]]:
    """`(provider name, evidence)` for each model-provider plugin Hermes would load.

    Mirrors Hermes' `_scan_home_layer` and `_plugin_disabled`:
    `plugins/model-providers/<dir>/` first, then `plugins/<dir>/` whose
    manifest declares `kind: model-provider` (the `model-providers`
    directory itself and names starting `_` or `.` skipped in both), each
    with an `__init__.py`, minus a plugin `plugins.disabled` names by its
    directory, `model-providers/<dir>`, or manifest `name`. The disabled
    names are read from the home's `config.yaml` and from Hermes' managed
    config (`managed_config_layer`), and a name either one disables is not
    counted. The name is the manifest `name`, else the directory name; the
    evidence is the plugin's path under the home. Nothing is imported or
    executed.
    """
    plugins_dir = hermes_home / "plugins"
    _managed_path, managed_text, _managed_error = managed_config_layer()
    disabled = config_disabled_plugins(config_text) | config_disabled_plugins(managed_text or "")
    candidates = [
        (child, f"plugins/{MODEL_PROVIDERS_PLUGIN_DIR}/{child.name}")
        for child in _plugin_child_dirs(plugins_dir / MODEL_PROVIDERS_PLUGIN_DIR)
    ]
    candidates += [
        (child, f"plugins/{child.name}")
        for child in _plugin_child_dirs(plugins_dir)
        if child.name != MODEL_PROVIDERS_PLUGIN_DIR
        and plugin_manifest_field(child, "kind") == MODEL_PROVIDER_PLUGIN_KIND
    ]
    found: list[tuple[str, str]] = []
    for plugin_dir, evidence in candidates:
        if not (plugin_dir / "__init__.py").is_file():
            continue
        manifest_name = plugin_manifest_field(plugin_dir, "name")
        if {plugin_dir.name, f"{MODEL_PROVIDERS_PLUGIN_DIR}/{plugin_dir.name}", manifest_name} & disabled:
            continue
        found.append((manifest_name or plugin_dir.name, evidence))
    return found


def _pool_entry_is_explicit(entry: object, env_names: frozenset[str]) -> bool:
    """Mirror of Hermes' `_pool_entry_is_explicit`, with `.env` names for the env check."""
    if not isinstance(entry, dict):
        return False
    source = str(entry.get("source") or "").strip()
    lowered = source.lower()
    if lowered.startswith("env:"):
        # A stale env-seeded row outlives the variable it was seeded from;
        # Hermes counts it only while the variable still resolves. Without
        # keeping values, "still filled in .env" is the closest honest check.
        return source.split(":", 1)[1].strip() in env_names
    return bool(lowered) and (lowered in EXPLICIT_POOL_SOURCES or lowered.startswith("manual:"))


def auth_store_provider_ids(text: str, env_names: Iterable[str] = ()) -> list[str]:
    """Provider ids the Hermes auth store holds a credential for; keys only.

    `providers.<id>` with a non-empty state, `credential_pool.<id>` with at
    least one entry Hermes itself would count (`_pool_entry_is_explicit`),
    and `active_provider`. Beyond the `source` label of a pool row nothing
    under those keys is read, and an unreadable store is no ids, never an
    error.
    """
    try:
        raw = json.loads(text)
    except (ValueError, RecursionError):
        return []
    if not isinstance(raw, dict):
        return []
    known_names = frozenset(str(name) for name in env_names)
    found: set[str] = set()
    providers = raw.get("providers")
    if isinstance(providers, dict):
        for provider_id, state in providers.items():
            if isinstance(provider_id, str) and isinstance(state, dict) and state:
                found.add(provider_id)
    pool = raw.get("credential_pool")
    if isinstance(pool, dict):
        for provider_id, entries in pool.items():
            if not isinstance(provider_id, str) or not isinstance(entries, list):
                continue
            if any(_pool_entry_is_explicit(entry, known_names) for entry in entries):
                found.add(provider_id)
    active = raw.get("active_provider")
    if isinstance(active, str) and active:
        found.add(active)
    return sorted(name for name in found if PROVIDER_ID_RE.fullmatch(name))


def local_route_provider_ids(hermes_home: str | Path | None = None) -> set[str]:
    """Local blocks can serve an explicit route without linking a gateway."""
    home = _hermes_home(hermes_home)
    if home is None:
        return set()
    return set(local_config_provider_ids(_read_text(home / "config.yaml")))


def route_only_provider_ids(hermes_home: str | Path | None = None) -> set[str]:
    """Route-only providers this home holds a filled key or an auth store entry for.

    An unbound profile home holds none, as in `detect_linked_providers`.
    """
    home = _hermes_home(hermes_home)
    if home is None:
        return set()
    names = env_key_names(home, allowed=ROUTE_ONLY_ENV_KEY_PROVIDERS)
    stored = auth_store_provider_ids(_read_text(home / "auth.json"), names)
    return {ROUTE_ONLY_ENV_KEY_PROVIDERS[name] for name in names} | (set(ROUTE_ONLY_ENV_KEY_PROVIDERS.values()) & set(stored))


# The Google AI Ultra plugin's account store, relative to the Hermes home
# (google/account_store.py `default_store_path`). Each account record carries
# `refresh_token_expires_at`, the end of its 7-day grant in epoch seconds,
# beside secrets this reader never returns.
GOOGLE_AI_ULTRA_ACCOUNT_STORE = Path("credentials") / "google_accounts.json"
GOOGLE_AI_ULTRA_GRANT_SECONDS = 7 * 24 * 60 * 60


def _grant_store_candidates(home: Path) -> list[Path]:
    """Where the plugin keeps a home's account store, in its own order.

    A read-only mirror of google/account_store.py: `store_path_for_home`
    puts it under `<home>/credentials/`, or, when the home sits inside a git
    repository or project workspace, under
    `~/.config/hermes/credentials/<sha256(home)[:16]>/`; a named profile
    (`<root>/profiles/<name>`) with no local accounts inherits the root's
    store (`resolve_effective_store`). The plugin's workspace test also
    depends on the process cwd, which this reader cannot know, so both of a
    home's locations are tried, the in-home one first.
    """
    resolved = home.expanduser().resolve(strict=False)
    homes = [resolved]
    if resolved.parent.name == "profiles" and resolved.name and not resolved.name.startswith("."):
        homes.append(resolved.parent.parent)
    try:
        user_home: Path | None = Path.home()
    except RuntimeError:
        # No HOME / USERPROFILE (a cleared environment, a service account):
        # only the in-home stores can be read.
        user_home = None
    candidates: list[Path] = []
    for item in homes:
        candidates.append(item / GOOGLE_AI_ULTRA_ACCOUNT_STORE)
        if user_home is not None:
            digest = hashlib.sha256(str(item).encode("utf-8")).hexdigest()[:16]
            candidates.append(user_home / ".config" / "hermes" / "credentials" / digest / GOOGLE_AI_ULTRA_ACCOUNT_STORE.name)
    return candidates


def _grant_store_accounts(path: Path) -> dict[str, Any] | None:
    if path.is_symlink():
        return None
    try:
        data = json.loads(_read_text(path) or "null")
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("accounts"), dict) or not data["accounts"]:
        return None
    return data


def google_ai_ultra_grant_expiry(hermes_home: str | Path | None = None) -> int | None:
    """When the active Google AI Ultra sign-in's 7-day grant ends, else None.

    Reads only `active_sub` and that account's `refresh_token_expires_at`
    (epoch seconds) from the first plugin store holding accounts
    (`_grant_store_candidates`); with no active account, the earliest grant
    end of the stored accounts. Nothing else in the file is returned. A
    missing, unreadable, or symlinked store yields None.
    """
    home = _hermes_home(hermes_home)
    if home is None:
        return None
    data = next(
        (found for found in (_grant_store_accounts(path) for path in _grant_store_candidates(home)) if found),
        None,
    )
    if data is None:
        return None
    accounts = data["accounts"]

    def grant_end(entry: object) -> int | None:
        value = entry.get("refresh_token_expires_at") if isinstance(entry, dict) else None
        return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else None

    active = data.get("active_sub")
    if isinstance(active, str) and active in accounts:
        return grant_end(accounts[active])
    ends = [end for end in (grant_end(entry) for entry in accounts.values()) if end is not None]
    return min(ends) if ends else None


def _hermes_home(value: str | Path | None) -> Path | None:
    if value is not None:
        return Path(value).expanduser()
    try:
        return runtime_paths.default_hermes_home()
    except runtime_paths.RuntimeBindingError:
        return None


def detect_linked_providers(
    hermes_home: str | Path | None = None,
    *,
    env_names: Iterable[str] | None = None,
) -> list[dict[str, str]]:
    """Every provider Hermes is linked to on this machine, strongest source first.

    Rows are `{"id", "kind", "source", "evidence"}` where `source` is one of
    `login`, `config`, `plugin`, `env` and `evidence` is the place it was
    found (a section of `auth.json`, a config key, a plugin directory under
    the home, a variable NAME). One row per id,
    ordered by source strength then id; a provider found in several places
    keeps the strongest. `env_names` lets a caller supply the variable names
    it already read (the setup interview does, and includes the shell's);
    otherwise only `.env` is read. An unbound profile home yields no rows
    rather than another home's rows. A `providers.<id>` block whose id names
    no vendor family is read from its `base_url` host (`config_kind`), so a
    custom-named block pointed at a vendor's documented endpoint carries
    that vendor's family instead of the `gateway` fallback.
    """
    home = _hermes_home(hermes_home)
    if home is None:
        return []
    config_text = _read_text(home / "config.yaml")
    base_url_hosts = config_provider_base_url_hosts(config_text)
    local_ids = {provider_id for provider_id, host in base_url_hosts.items() if host in LOCAL_HOSTS}
    config_ids = [provider_id for provider_id in configured_provider_ids(config_text) if provider_id not in local_ids]
    custom_ids = {provider_id for provider_id in config_ids if provider_id not in HERMES_PROVIDER_KINDS}
    names = env_key_names(home) if env_names is None else sorted(str(name) for name in env_names)
    plugin_rows = [
        (provider_id, HERMES_PLUGIN_PROVIDER_KINDS[provider_id], evidence)
        for plugin_name, evidence in installed_provider_plugins(home, config_text)
        for provider_id in (HERMES_PLUGIN_PROVIDER_IDS.get(plugin_name, plugin_name),)
        if provider_id in HERMES_PLUGIN_PROVIDER_KINDS
    ]
    plugin_kinds = {provider_id: kind for provider_id, kind, _evidence in plugin_rows}
    rows: dict[str, dict[str, str]] = {}

    def config_kind(provider_id: str) -> str:
        """What a `providers.<id>` block serves: its id, else its endpoint, else `gateway`.

        An id the registry maps to a vendor family answers on its own and
        the endpoint is not consulted -- the id is the operator naming the
        provider, which outranks the URL under it. `gateway` is not such an
        answer: it is what an id that says nothing falls back to, so for
        those the endpoint host gets to answer before the fallback stands.
        An installed provider plugin the config names (`model.provider` on
        it) answers like a registry id.
        """
        kind = HERMES_PROVIDER_KINDS.get(provider_id) or plugin_kinds.get(provider_id, GATEWAY_KIND)
        if kind != GATEWAY_KIND:
            return kind
        return endpoint_family_for_host(base_url_hosts.get(provider_id, "")) or kind

    def add(provider_id: str, kind: str, source: str, evidence: str) -> None:
        if provider_id in NON_PROVIDER_IDS or not PROVIDER_ID_RE.fullmatch(provider_id):
            return
        if provider_id not in rows:
            rows[provider_id] = {"id": provider_id, "kind": kind, "source": source, "evidence": evidence}

    for provider_id in auth_store_provider_ids(_read_text(home / "auth.json"), names):
        if provider_id in GOOGLE_AI_ULTRA_LEGACY_IDS:
            continue
        if provider_id in HERMES_PROVIDER_KINDS:
            add(provider_id, HERMES_PROVIDER_KINDS[provider_id], LINKED_SOURCE_LOGIN, "auth.json")
        elif provider_id in custom_ids:
            add(provider_id, config_kind(provider_id), LINKED_SOURCE_LOGIN, "auth.json")
    for provider_id in config_ids:
        add(provider_id, config_kind(provider_id), LINKED_SOURCE_CONFIG, "config.yaml")
    for provider_id, kind, evidence in plugin_rows:
        add(provider_id, kind, LINKED_SOURCE_PLUGIN, evidence)
    for name in names:
        provider_id = HERMES_ENV_KEY_PROVIDERS.get(name)
        if provider_id is None:
            continue
        add(provider_id, HERMES_PROVIDER_KINDS[provider_id], LINKED_SOURCE_ENV, name)
    return sorted(rows.values(), key=lambda row: (LINKED_SOURCE_ORDER.index(row["source"]), row["id"]))


def env_row_is_covered(row: Mapping[str, Any], recorded: Mapping[str, str]) -> bool:
    """Whether an `env` row names an account the recorded document already holds.

    The setup interview once recorded `OPENAI_API_KEY` as the id `openai`
    (the family name); detection names the Hermes provider, `openai-api`.
    Both describe one key, so an env row whose kind a recorded provider
    already carries -- or whose kind IS a recorded id -- adds nothing and is
    left out rather than shown as a second account. Login and config rows
    are distinct Hermes providers in their own right and always stand.
    """
    if row.get("source") != LINKED_SOURCE_ENV:
        return False
    kind = str(row.get("kind") or "")
    return kind in recorded or kind in set(recorded.values())


def linked_provider_kinds(rows: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """The `provider id -> kind` projection of `detect_linked_providers` rows."""
    return {str(row["id"]): str(row["kind"]) for row in rows}
