"""The model picker: `/model` lists the models Hermes offers this session, with a 2-pane explorer on wide terminals.

`model.options {session_id, include_unconfigured}` answers with the providers Hermes
can reach (and unconfigured providers it supports), each with its listed models,
capabilities, pricing, featured shortlist, rate limits, and subscription usage, plus
the session's current model and provider.

On wide, tall terminals (`fits_explorer`: at least `EXPLORER_MIN_COLS` columns and
`EXPLORER_MIN_ROWS` rows), `explorer_lines` draws a 2-pane Model Explorer:
- Left pane: `All models` and connected providers (`● slug  count`), separated by a
  hairline rule from unconfigured providers (`○ slug`).
- Right pane: provider summary, kind filter pills (`all`, `reasoning`, `fast`, `free`,
  `local`, and `vision` when offered), live fuzzy search (`⌕`), pinned recent/featured
  models separated from the full catalog by a hairline rule, right-aligned capability
  and price columns, and a bottom 1-line detail inspector for the highlighted model.

On narrower or shorter terminals (or while `loading` before Hermes' list arrives),
`lines` draws the compact single-pane picker over its filter row. Both views share
the same pure-data state and hold no IO: the app sends the pick as `config.set model`
with `<name> --provider <slug> --session` (`gateway_contract.model_switch_value`), so
the switch is Hermes' and lasts for this session only. A name or slug that is not one
plain word (whitespace, a leading dash of any kind, a control character) is left out,
so a pick can never add a flag such as `--global` (`gateway_contract.plain_word`).

Keys: Left/Right switch between the provider sidebar and the model list (in explorer
mode); Up/Down or Ctrl+P/Ctrl+N move one row, PageUp/PageDown one page; Tab/Shift+Tab
or Alt+Left/Alt+Right cycle the kind filter; printable text filters (model or provider,
ignoring case) and Backspace takes a filter character back; Enter focuses the models
of a highlighted provider or picks the highlighted model; Esc or Ctrl+C closes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
import math
from pathlib import Path
from urllib.parse import urlparse

from .escapes import strip_escapes
from .frame import RULE
from .fuzzy import subsequence_tail
from .gateway_contract import MODEL_PROVIDER_FLAG, MODEL_SESSION_FLAG, model_switch_value, plain_word
from .model_speed import SpeedStat, compact_tps, compact_ttft
from ..system.local_store import atomic_write_json, read_json_object_result
from .keys import (
    BACKSPACE,
    CHAR,
    DOWN,
    ENTER,
    ESCAPE,
    LEFT,
    PAGE_DOWN,
    PAGE_UP,
    RIGHT,
    TAB,
    UP,
    Key,
    Paste,
    list_nav_step,
)
from .prompts import CHOICE_MARK
from .session_picker import picker_frame, picker_row
from .style import Line, Span, Style
from .theme import Theme
from .width import cell_width, clusters, truncate, truncate_line

PICK = "pick"
CLOSE = "close"
OPEN_ROLES = "open_roles"
SAVE_KEY = "save_key"
DISCONNECT_PROVIDER = "disconnect_provider"
# Its keys, longest first: on the info line while it is open.
KEYS = ("↑↓ move · enter switches this session · esc closes", "↑↓ enter switches · esc closes", "esc closes")
EXPLORER_KEYS = (
    "←/→ pane · ↑↓ move · tab kind · enter switches · esc closes",
    "←/→ pane · ↑↓ move · enter switches · esc closes",
    "↑↓ enter switches · esc closes",
    "esc closes",
)
KEY_ENTRY_KEYS = ("enter submits · esc cancels", "esc cancels")
TITLE = " Model ({count})"
TITLE_AT = " Model ({at}/{count})"  # once the list has more rows than it shows
TITLE_LOADING = " Model"
LOADING = " waiting for Hermes…"  # the row while the list is on its way (the app's `LIST_WAIT_LINE`)
CURRENT_MARK = "●"
UNCONFIGURED_MARK = "○"
FEATURED_MARK = "★"
ALL_MODELS_MARK = "✦"
ROLES_MARK = "◈"
ROLES_GROUP = "Roles"
SIDEBAR_ROLES = "__roles__"
MASK_GLYPH = "•"
SEARCH_GLYPH = "⌕ "
# Explorer layout thresholds (falls back to compact single-pane `lines` below either).
EXPLORER_MIN_COLS = 90
EXPLORER_MIN_ROWS = 14
SIDEBAR_MIN_COLS = 20
SIDEBAR_MAX_COLS = 26
# Pane focus identifiers.
PANE_PROVIDERS = "providers"
PANE_MODELS = "models"
# Kind filter identifiers.
KIND_ALL = "all"
KIND_REASONING = "reasoning"
KIND_FAST = "fast"
KIND_FREE = "free"
KIND_LOCAL = "local"
KIND_VISION = "vision"
KIND_EMBEDDING = "embedding"
KIND_IMAGE = "image"
CORE_KINDS = (KIND_ALL, KIND_REASONING, KIND_FAST, KIND_FREE, KIND_LOCAL)
# Local provider slugs and loopback hosts used to classify `local` models.
_LOCAL_SLUGS = frozenset({"ollama", "lm-studio", "lmstudio", "local", "vllm", "mlx", "llama-cpp", "llamacpp"})
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})
# Providers that cannot be connected inline with a single API key (e.g. require a separate base URL/endpoint).
NON_INLINE_CONNECT_SLUGS = frozenset({"azure-foundry"})
# Local/virtual/cloud-ambient providers that must never arm 2-press Ctrl+D disconnect, even if `auth_type` is omitted.
NON_INLINE_DISCONNECT_SLUGS = frozenset({"moa", "local", "ollama", "lmstudio", "custom", "bedrock", "vertex"})
# The recent list: the last switches Hermes confirmed, newest first, kept under the OMH home.
RECENT_SCHEMA = "omh_tui_recent_models/v1"
RECENT_LIMIT = 5
RECENT_GROUP = "Recent"
ALL_GROUP = "All models"  # heads the whole list under the recent rows; with no recent row there is no heading
FEATURED_GROUP = "Featured"


@dataclass(frozen=True)
class ModelRow:
    model: str
    provider: str  # the slug `--provider` takes
    provider_name: str
    current: bool
    reasoning: bool = False
    fast: bool = False
    ultrafast: bool = False
    daybreak: bool = False
    vision: bool = False
    context_length: int = 0
    max_output: int = 0
    price_in: str = ""
    price_out: str = ""
    price_cache: str = ""
    free: bool = False
    discount_percent: int = 0
    usage_multiplier: float | None = None
    featured: bool = False
    unavailable: bool = False
    limited_until: str = ""
    local: bool = False
    embedding: bool = False
    image: bool = False
    ttft_s: float | None = None
    tok_per_s: float | None = None

    @property
    def arg(self) -> str:
        """What `config.set model` takes to switch this session, and only this session, to this row."""
        return model_switch_value(self.model, self.provider)


@dataclass(frozen=True)
class RoleRow:
    category: str
    purpose: str
    head_model: str
    effort: str
    effort_bar: str
    state: str
    customized: bool


@dataclass(frozen=True)
class ProviderEntry:
    slug: str
    name: str
    authenticated: bool = True
    model_count: int = 0
    is_current: bool = False
    is_user_defined: bool = False
    auth_type: str = ""
    key_env: str = ""
    warning: str = ""
    limit_resets_at: str = ""
    usage_summary: str = ""
    local: bool = False


@dataclass(frozen=True)
class ModelAction:
    kind: str  # PICK, CLOSE, OPEN_ROLES, SAVE_KEY, or DISCONNECT_PROVIDER
    row: ModelRow | None = None
    provider_slug: str = ""
    secret: str = field(default="", repr=False)


def _name(value: object, fallback: str) -> str:
    text = "".join(char for char in strip_escapes(value) if char.isprintable()) if isinstance(value, str) else ""
    return text.strip() or fallback


def _clean_text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return "".join(char for char in strip_escapes(value) if char.isprintable()).strip()


def _int_value(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(value, 0)
    if isinstance(value, float) and math.isfinite(value) and value > 0:
        return int(value)
    return 0


def _float_value(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float) and math.isfinite(float(value)):
        return float(value)
    return None


def _is_local_provider(slug: str, api_url: object) -> bool:
    if slug.lower() in _LOCAL_SLUGS:
        return True
    if isinstance(api_url, str) and api_url.strip():
        try:
            parsed = urlparse(api_url.strip())
            host = (parsed.hostname or "").lower()
        except ValueError:
            return False
        if host in _LOCAL_HOSTS or host.endswith(".local"):
            return True
    return False


def _trim_price_token(token: str) -> str:
    """Shorten whole-dollar strings (`$4.00` -> `$4`) while keeping decimals like `$0.40` and `$0.25`."""
    cleaned = _clean_text(token)
    if not cleaned:
        return ""
    prefix = "$" if cleaned.startswith("$") else ""
    body = cleaned[1:] if prefix else cleaned
    if "." in body:
        whole, frac = body.split(".", 1)
        if whole.isdigit() and frac.isdigit() and set(frac) == {"0"}:
            return f"{prefix}{whole}"
    return f"{prefix}{body}"


def compact_price(row: ModelRow) -> str:
    """Compact price label for a model row: `free`, `$4/20`, `$0.25/1.25`, or a usage multiplier like `2×`."""
    if row.free or (row.price_in.lower() == "free" and row.price_out.lower() in ("free", "")):
        return "free"
    pin = _trim_price_token(row.price_in)
    pout = _trim_price_token(row.price_out)
    if pin and pout:
        out_part = pout[1:] if pin.startswith("$") and pout.startswith("$") else pout
        return truncate(f"{pin}/{out_part}", 16)
    if pin:
        return truncate(pin, 16)
    if pout:
        return truncate(f"-/{pout}", 16)
    if row.usage_multiplier is not None and row.usage_multiplier > 0:
        return truncate(f"{row.usage_multiplier:g}×", 16)
    return ""


def compact_context(tokens: int) -> str:
    """Compact context window label (`200k`, `1m`), or empty string when unknown."""
    if tokens >= 1_000_000:
        millions = tokens / 1_000_000
        return f"{millions:.1f}m".replace(".0m", "m")
    if tokens >= 1_000:
        return f"{tokens // 1_000}k"
    return ""


def capability_glyphs(row: ModelRow) -> str:
    """1-cell capability markers for aligned spec columns: `◆` reasoning, `»`/`»»` fast/ultrafast, `◎` vision."""
    marks: list[str] = []
    if row.ultrafast:
        marks.append("»»")
    elif row.fast:
        marks.append("»")
    if row.reasoning:
        marks.append("◆")
    if row.vision:
        marks.append("◎")
    if row.embedding:
        marks.append("≡")
    if row.image:
        marks.append("◫")
    if row.unavailable:
        marks.append("⊘")
    elif row.limited_until:
        marks.append("◷")
    return "".join(marks)


def _format_usage_summary(entry: Mapping[str, object]) -> str:
    """Compact subscription usage summary (`5h 42%` or `limited`) from `usage` or `plan_usage`."""
    usage = entry.get("usage")
    if isinstance(usage, Mapping):
        windows = usage.get("windows")
        if isinstance(windows, list) and windows:
            first = windows[0]
            if isinstance(first, Mapping):
                used = _float_value(first.get("used_percent"))
                label = _clean_text(first.get("label"))
                if used is not None:
                    pct = f"{round(used)}%"
                    return f"{label} {pct}".strip() if label else pct
        accounts = usage.get("accounts")
        if isinstance(accounts, list) and accounts:
            states = [a.get("state") for a in accounts if isinstance(a, Mapping)]
            if states and all(state == "limited" for state in states):
                return "limited"
    plan = entry.get("plan_usage")
    if isinstance(plan, Mapping):
        used = _float_value(plan.get("used_percent"))
        if used is not None:
            return f"{round(used)}% used"
    return ""


def typed_switch_value(arg: str) -> str:
    """`/model`'s arguments as a `config.set model` value, when they name a model, maybe its provider, and `--session`.

    That is what Hermes' own TUI sends for them (`session.ts`
    `modelValueForConfigSet`, as typed): `--session` only when it was typed,
    so without it Hermes' stdio entry applies its own persistence rule
    (`model.persist_switch_by_default`) as its typed `/model` does. "" for any
    other flag (`--global`, `--once`, `--reasoning`), which goes to Hermes'
    `/model` as typed.
    """
    words = arg.split()
    model, provider, session, rest = (words[0] if words else ""), "", False, words[1:]
    while rest:
        flag = rest.pop(0)
        if flag == MODEL_SESSION_FLAG:
            session = True
            continue
        if flag == MODEL_PROVIDER_FLAG and rest and not provider:
            provider = rest.pop(0)
            continue
        return ""
    return model_switch_value(model, provider, session)


def recent_path(omh_home: Path) -> Path:
    """Where the recent switches are kept: under the OMH home, beside the TUI's other choices."""
    return Path(omh_home) / "tui" / "recent-models.json"


def read_recent(omh_home: Path) -> list[tuple[str, str]]:
    """The (model, provider) pairs last switched to, newest first; [] when the file is missing, unreadable, or not
    this module's. An entry that is not two plain words is skipped."""
    record, _error = read_json_object_result(recent_path(omh_home))
    entries = record.get("models") if record is not None and record.get("schema_version") == RECENT_SCHEMA else None
    pairs: list[tuple[str, str]] = []
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict):
            pair = (plain_word(entry.get("model")), plain_word(entry.get("provider")))
            if all(pair) and pair not in pairs:
                pairs.append(pair)
    return pairs[:RECENT_LIMIT]


def record_recent(omh_home: Path, model: str, provider: str) -> bool:
    """Put `model` on `provider` at the front of the recent list, dropping its older place and anything past
    `RECENT_LIMIT`; whether it was written (a pair that is not two plain words, or a home that cannot be written,
    writes nothing)."""
    pair = (plain_word(model), plain_word(provider))
    if not all(pair):
        return False
    pairs = [pair, *(kept for kept in read_recent(omh_home) if kept != pair)][:RECENT_LIMIT]
    record = {"schema_version": RECENT_SCHEMA, "models": [{"model": m, "provider": p} for m, p in pairs]}
    try:
        atomic_write_json(recent_path(omh_home), record)
    except OSError:
        return False
    return True


def _has_modality(caps_dict: Mapping[str, object], meta_dict: Mapping[str, object], bool_keys: tuple[str, ...], word: str) -> bool:
    for source in (caps_dict, meta_dict):
        for key in bool_keys:
            if source.get(key) is True:
                return True
        for key in ("modality", "type", "kind"):
            val = source.get(key)
            if isinstance(val, str) and word in val.lower():
                return True
        for key in ("modalities", "output_modalities"):
            vals = source.get(key)
            if isinstance(vals, list) and any(isinstance(item, str) and word in item.lower() for item in vals):
                return True
    return False


def _model_row_from_provider(
    listed: str,
    slug: str,
    name: str,
    current: bool,
    entry: Mapping[str, object],
    featured_set: frozenset[str],
    unavailable_set: frozenset[str],
    free_models: frozenset[str],
    account_limit: str,
    model_limits: Mapping[str, object],
    local: bool,
    speed_stats: Mapping[tuple[str, str], SpeedStat] | None = None,
) -> ModelRow:
    caps_map = entry.get("capabilities")
    caps = caps_map.get(listed) if isinstance(caps_map, Mapping) else None
    caps_dict = caps if isinstance(caps, Mapping) else {}
    meta_map = entry.get("model_metadata")
    meta = meta_map.get(listed) if isinstance(meta_map, Mapping) else None
    meta_dict = meta if isinstance(meta, Mapping) else {}
    pricing_map = entry.get("pricing")
    price = pricing_map.get(listed) if isinstance(pricing_map, Mapping) else None
    price_dict = price if isinstance(price, Mapping) else {}
    mult_map = entry.get("usage_multipliers")
    mult = _float_value(mult_map.get(listed)) if isinstance(mult_map, Mapping) else None
    ctx_map = entry.get("context_lengths")
    ctx = _int_value(caps_dict.get("context_length")) or (
        _int_value(ctx_map.get(listed)) if isinstance(ctx_map, Mapping) else 0
    )
    max_out = _int_value(caps_dict.get("max_output_tokens") or caps_dict.get("max_output"))
    limited = account_limit or _clean_text(model_limits.get(listed))
    price_in = _clean_text(price_dict.get("input"))
    price_out = _clean_text(price_dict.get("output"))
    price_cache = _clean_text(price_dict.get("cache"))
    is_free = (
        price_dict.get("free") is True
        or listed in free_models
        or (price_in.lower() == "free" and price_out.lower() in ("free", ""))
    )
    stat = speed_stats.get((listed, slug)) if speed_stats else None
    return ModelRow(
        listed,
        slug,
        name,
        current,
        reasoning=caps_dict.get("reasoning") is True,
        fast=caps_dict.get("fast") is True,
        ultrafast=caps_dict.get("ultrafast") is True,
        daybreak=caps_dict.get("daybreak") is True,
        vision=caps_dict.get("vision") is True,
        context_length=ctx,
        max_output=max_out,
        price_in=price_in,
        price_out=price_out,
        price_cache=price_cache,
        free=is_free,
        discount_percent=_int_value(price_dict.get("discount_percent")),
        usage_multiplier=mult,
        featured=listed in featured_set,
        unavailable=listed in unavailable_set,
        limited_until=limited,
        local=local,
        embedding=_has_modality(caps_dict, meta_dict, ("embedding", "embeddings"), "embedding"),
        image=_has_modality(caps_dict, meta_dict, ("image", "image_generation"), "image"),
        ttft_s=stat.ttft_s if stat is not None else None,
        tok_per_s=stat.tok_per_s if stat is not None else None,
    )


def _rows_for_provider_entry(
    entry: Mapping[str, object],
    current_model: object,
    current_provider_slug: object,
    speed_stats: Mapping[tuple[str, str], SpeedStat] | None = None,
) -> list[ModelRow]:
    slug, models = plain_word(entry.get("slug")), entry.get("models")
    if not slug or not isinstance(models, list):
        return []
    name = _name(entry.get("name"), slug)
    aliases = entry.get("aliases")
    current_provider = (
        slug == current_provider_slug or entry.get("is_current") is True
        or (isinstance(aliases, list) and isinstance(current_provider_slug, str) and current_provider_slug in aliases)
    )
    featured_raw = entry.get("featured_models")
    featured_set = frozenset(m for m in featured_raw if isinstance(m, str)) if isinstance(featured_raw, list) else frozenset()
    unavail_raw = entry.get("unavailable_models")
    unavailable_set = frozenset(m for m in unavail_raw if isinstance(m, str)) if isinstance(unavail_raw, list) else frozenset()
    free_raw = entry.get("usage_free_models")
    free_models = frozenset(m for m in free_raw if isinstance(m, str)) if isinstance(free_raw, list) else frozenset()
    limit_obj = entry.get("limit")
    account_limit = ""
    model_limits: Mapping[str, object] = {}
    if isinstance(limit_obj, Mapping):
        if limit_obj.get("scope") == "account":
            account_limit = _clean_text(limit_obj.get("resets_at")) or "limited"
        elif isinstance(limit_obj.get("models"), Mapping):
            model_limits = limit_obj["models"]
    local = _is_local_provider(slug, entry.get("api_url"))
    rows: list[ModelRow] = []
    for listed in map(plain_word, models):
        if listed:
            rows.append(_model_row_from_provider(
                listed, slug, name, current_provider and listed == current_model,
                entry, featured_set, unavailable_set, free_models,
                account_limit, model_limits, local, speed_stats,
            ))
    return rows


def model_rows(
    result: Mapping[str, object],
    speed_stats: Mapping[tuple[str, str], SpeedStat] | None = None,
) -> list[ModelRow]:
    """Every connected provider's models in a `model.options` answer, in Hermes' order; malformed or unsafe names are
    skipped, along with unconfigured providers (`authenticated: false`).

    A row is current when its model is the session's and its provider is the
    session's, by slug, by one of the provider's `aliases`, or as the one
    Hermes marks `is_current`. When no row is, the session's model and
    provider come first as a row of their own, if both are plain words.
    """
    model, provider = result.get("model"), result.get("provider")
    providers = result.get("providers")
    rows: list[ModelRow] = []
    unconfigured_slugs: set[str] = set()
    for entry in providers if isinstance(providers, list) else []:
        if not isinstance(entry, dict):
            continue
        if entry.get("authenticated") is False:
            unauth_slug = plain_word(entry.get("slug"))
            if unauth_slug:
                unconfigured_slugs.add(unauth_slug)
            aliases = entry.get("aliases")
            if isinstance(aliases, list):
                for alias in aliases:
                    alias_word = plain_word(alias)
                    if alias_word:
                        unconfigured_slugs.add(alias_word)
            continue
        rows.extend(_rows_for_provider_entry(entry, model, provider, speed_stats))
    running, running_provider = plain_word(model), plain_word(provider)
    if (
        running
        and running_provider
        and running_provider not in unconfigured_slugs
        and not any(row.current for row in rows)
    ):
        name = next((row.provider_name for row in rows if row.provider == running_provider), running_provider)
        local = _is_local_provider(running_provider, None)
        stat = speed_stats.get((running, running_provider)) if speed_stats else None
        rows.insert(0, ModelRow(
            running, running_provider, name, True, local=local,
            ttft_s=stat.ttft_s if stat is not None else None,
            tok_per_s=stat.tok_per_s if stat is not None else None,
        ))
    return rows


def provider_entries(result: Mapping[str, object], rows: Sequence[ModelRow] | None = None) -> list[ProviderEntry]:
    """Every provider in a `model.options` answer (connected first, then unconfigured) for the explorer sidebar."""
    providers = result.get("providers")
    if not isinstance(providers, list):
        return _providers_from_rows(rows or ())
    row_counts: dict[str, int] = {}
    for row in rows or ():
        row_counts[row.provider] = row_counts.get(row.provider, 0) + 1
    connected: list[ProviderEntry] = []
    unconfigured: list[ProviderEntry] = []
    seen: set[str] = set()
    for entry in providers:
        if not isinstance(entry, dict):
            continue
        slug = plain_word(entry.get("slug"))
        if not slug or slug in seen:
            continue
        seen.add(slug)
        authenticated = entry.get("authenticated") is not False
        raw_models = entry.get("models")
        listed_count = sum(1 for item in raw_models if plain_word(item)) if isinstance(raw_models, list) else 0
        count = row_counts.get(slug, listed_count) if authenticated else 0
        limit_obj = entry.get("limit")
        limit_resets = ""
        if isinstance(limit_obj, Mapping) and limit_obj.get("scope") == "account":
            limit_resets = _clean_text(limit_obj.get("resets_at")) or "limited"
        is_current = authenticated and (
            entry.get("is_current") is True or any(r.current and r.provider == slug for r in rows or ())
        )
        item = ProviderEntry(
            slug=slug,
            name=_name(entry.get("name"), slug),
            authenticated=authenticated,
            model_count=count,
            is_current=is_current,
            is_user_defined=entry.get("is_user_defined") is True,
            auth_type=_clean_text(entry.get("auth_type")),
            key_env=_clean_text(entry.get("key_env")),
            warning=_clean_text(entry.get("warning")),
            limit_resets_at=limit_resets,
            usage_summary=_format_usage_summary(entry),
            local=_is_local_provider(slug, entry.get("api_url")),
        )
        (connected if authenticated else unconfigured).append(item)
    # Include any synthetic provider for a running model not listed by any provider entry.
    for row in rows or ():
        if row.provider not in seen:
            seen.add(row.provider)
            connected.insert(0, ProviderEntry(
                slug=row.provider, name=row.provider_name, authenticated=True,
                model_count=row_counts.get(row.provider, 1), is_current=row.current, local=row.local,
            ))
    return [*connected, *unconfigured]


def _providers_from_rows(rows: Sequence[ModelRow]) -> list[ProviderEntry]:
    """Derive sidebar provider entries when `ModelPicker` is constructed from `rows` alone."""
    counts: dict[str, int] = {}
    names: dict[str, str] = {}
    current_slugs: set[str] = set()
    local_slugs: set[str] = set()
    order: list[str] = []
    for row in rows:
        if row.provider not in counts:
            order.append(row.provider)
            counts[row.provider] = 0
            names[row.provider] = row.provider_name
        counts[row.provider] += 1
        if row.current:
            current_slugs.add(row.provider)
        if row.local:
            local_slugs.add(row.provider)
    return [
        ProviderEntry(
            slug=slug, name=names[slug], authenticated=True, model_count=counts[slug],
            is_current=slug in current_slugs, local=slug in local_slugs,
        )
        for slug in order
    ]


def _matches_kind(row: ModelRow, kind: str) -> bool:
    if kind == KIND_ALL:
        return True
    if kind == KIND_REASONING:
        return row.reasoning
    if kind == KIND_FAST:
        return row.fast or row.ultrafast
    if kind == KIND_FREE:
        return row.free or row.price_in.lower() == "free"
    if kind == KIND_LOCAL:
        return row.local
    if kind == KIND_VISION:
        return row.vision
    if kind == KIND_EMBEDDING:
        return row.embedding
    if kind == KIND_IMAGE:
        return row.image
    return True


def _ctrl(event: Key, char: str) -> bool:
    return (
        event.name == CHAR
        and event.ctrl
        and not event.alt
        and not event.shift
        and not event.reported_shift
        and event.char == char
    )


def _pad_line(line: Line, width: int, fill_style: Style = Style()) -> Line:
    """Truncate `line` to `width` cells and pad on the right to exact `width` cells."""
    clipped = truncate_line(line, width)
    used = sum(cell_width(span.text) for span in clipped)
    gap = width - used
    if gap <= 0:
        return clipped
    return (*clipped, Span(" " * gap, fill_style))


@dataclass
class ModelPicker:
    rows: list[ModelRow]
    current: str  # the session's model, named in the header whether or not a row holds it
    current_provider: str = ""  # the session's active provider slug (for current-row marking & disconnect checks)
    query: str = ""
    index: int = -1  # -1 picks the current row, else the first
    page: int = 1  # rows the last render showed; PageUp/PageDown move by this many
    caret: tuple[int, int] | None = None  # the last render's caret, at the end of its filter row
    loading: bool = False  # opened before Hermes' list came: no rows yet, the filter already takes what is typed
    recent: list[tuple[str, str]] = field(default_factory=list)  # `read_recent`'s pairs, newest first
    providers: list[ProviderEntry] = field(default_factory=list)  # sidebar providers (connected, then unconfigured)
    roles: list[RoleRow] = field(default_factory=list)  # OMH model-chain roles for the Roles sidebar view
    speed_stats: Mapping[tuple[str, str], SpeedStat] = field(default_factory=dict)  # observed TTFT & tok/s
    selected_provider: str = ""  # "" = All models (or Roles when roles_active), else a provider slug
    provider_index: int = 0  # highlighted index in `sidebar_items()`
    pane: str = PANE_MODELS  # PANE_MODELS or PANE_PROVIDERS
    kind: str = KIND_ALL  # active kind filter
    roles_active: bool = False  # True when `Roles` is selected in the left sidebar
    notice: str = ""  # transient detail-bar note (e.g. locked model refusal)
    explorer_active: bool = False  # set by `explorer_lines` / `lines` so `keys()` matches what is on screen
    compact_mode: bool = False  # True once `lines()` rendered compact view: disables invisible explorer keys
    sidebar_page: int = 1  # visible rows in the left provider sidebar; PageUp/PageDown step by this when focused
    key_entry_slug: str = ""  # nonempty while inline masked API key input is open for this provider
    key_buffer: str = field(default="", repr=False)  # never echoed or logged; wiped immediately on submit/cancel
    busy_provider: str = ""  # provider slug with an in-flight connect/disconnect RPC
    busy_message: str = ""  # status text shown while `busy_provider` is in flight
    disconnect_armed: str = ""  # provider slug armed for 2-press Ctrl+D disconnect

    def __post_init__(self) -> None:
        if self.speed_stats and self.rows:
            self.rows = [
                replace(row, ttft_s=stat.ttft_s, tok_per_s=stat.tok_per_s)
                if row.ttft_s is None and (stat := self.speed_stats.get((row.model, row.provider))) is not None
                else row
                for row in self.rows
            ]
        if not self.providers and self.rows:
            self.providers = _providers_from_rows(self.rows)
        if not self.current_provider:
            self.current_provider = (
                next((row.provider for row in self.rows if row.current), "")
                or next((entry.slug for entry in self.providers if entry.is_current), "")
            )
        default_all_idx = 1 if self.roles else 0
        if self.roles_active and self.roles:
            self.provider_index = 0
            self.selected_provider = ""
        elif self.selected_provider:
            items = self.sidebar_items()
            self.provider_index = next(
                (
                    i for i, item in enumerate(items)
                    if isinstance(item, ProviderEntry) and item.slug == self.selected_provider
                ),
                default_all_idx,
            )
            if self.provider_index == default_all_idx:
                self.selected_provider = ""
        else:
            self.roles_active = False
            self.provider_index = default_all_idx
        if self.index < 0:
            self.index = next((number for number, row in enumerate(self.visible()) if row.current), 0)

    def fits_explorer(self, width: int, max_rows: int) -> bool:
        """Whether the 2-pane Model Explorer fits in `(width, max_rows)`."""
        return not self.loading and width >= EXPLORER_MIN_COLS and max_rows >= EXPLORER_MIN_ROWS

    def keys(self, *, explorer: bool | None = None) -> tuple[str, ...]:
        """Info-line key hints matching the active layout (key entry, 2-pane explorer, or compact single-pane)."""
        if self.key_entry_slug:
            return KEY_ENTRY_KEYS
        active = self.explorer_active if explorer is None else explorer
        return EXPLORER_KEYS if active else KEYS

    def available_kinds(self) -> tuple[str, ...]:
        """The kind filter pills offered in the explorer header."""
        kinds = list(CORE_KINDS)
        if any(row.vision for row in self.rows):
            kinds.append(KIND_VISION)
        if any(row.embedding for row in self.rows):
            kinds.append(KIND_EMBEDDING)
        if any(row.image for row in self.rows):
            kinds.append(KIND_IMAGE)
        return tuple(kinds)

    def sidebar_items(self) -> list[ProviderEntry | str | None]:
        """Selectable left-pane entries: optional `Roles`, `None` (`All models`), connected then unconfigured providers."""
        if self.roles:
            return [SIDEBAR_ROLES, None, *self.providers]
        return [None, *self.providers]

    def selected_provider_entry(self) -> ProviderEntry | None:
        """The selected `ProviderEntry`, or `None` when `All models` or `Roles` is active."""
        if not self.selected_provider or self.roles_active:
            return None
        return next((entry for entry in self.providers if entry.slug == self.selected_provider), None)

    @staticmethod
    def can_inline_connect(entry: ProviderEntry) -> bool:
        """Whether an unconfigured provider supports inline masked API key setup inside `/model`."""
        return (
            (not entry.authenticated)
            and (not entry.is_user_defined)
            and entry.slug.lower() not in NON_INLINE_CONNECT_SLUGS
            and entry.auth_type in ("", "api_key")
            and bool(entry.key_env)
        )

    @staticmethod
    def can_inline_disconnect(entry: ProviderEntry) -> bool:
        """Whether a connected provider can be disconnected via 2-press Ctrl+D inside `/model`."""
        return (
            entry.authenticated
            and (not entry.is_user_defined)
            and (not entry.local)
            and entry.slug.lower() not in NON_INLINE_DISCONNECT_SLUGS
            and entry.auth_type not in ("none", "local", "virtual")
        )

    def _scoped_rows(self) -> list[ModelRow]:
        """Rows matching the currently selected provider (or all rows for `All models`)."""
        if not self.selected_provider:
            return list(self.rows)
        return [row for row in self.rows if row.provider == self.selected_provider]

    def _kind_scoped_rows(self) -> list[ModelRow]:
        scoped = self._scoped_rows()
        if self.kind == KIND_ALL:
            return scoped
        return [row for row in scoped if _matches_kind(row, self.kind)]

    def recent_rows(self) -> list[ModelRow]:
        """The rows of the recent pairs Hermes still lists, newest first; none while a filter or non-all kind is active."""
        if self.query or self.kind != KIND_ALL:
            return []
        scoped = self._scoped_rows()
        listed = {}
        for row in scoped:
            listed.setdefault((row.model, row.provider), row)
        return [listed[pair] for pair in self.recent if pair in listed]

    def _pinned_rows(self, scoped: Sequence[ModelRow]) -> tuple[list[ModelRow], str]:
        """Top pinned rows above the hairline in explorer mode: recent first, or provider featured shortlist."""
        if self.query or self.kind != KIND_ALL:
            return [], ""
        recents = self.recent_rows()
        if recents:
            return recents, RECENT_GROUP
        if self.selected_provider:
            featured = [row for row in scoped if row.featured]
            if featured and len(featured) < len(scoped):
                return featured, FEATURED_GROUP
        return [], ""

    def visible(self) -> list[ModelRow]:
        """The rows Enter can pick, in order: recent (or pinned) then catalog; with a filter, fuzzy-matched rows
        (`fuzzy.subsequence_tail`: substring matches before subsequence-only matches)."""
        scoped = self._kind_scoped_rows()
        if not self.query:
            if self.selected_provider:
                pinned, _label = self._pinned_rows(scoped)
                if pinned:
                    pinned_keys = {(row.model, row.provider) for row in pinned}
                    rest = [row for row in scoped if (row.model, row.provider) not in pinned_keys]
                    return [*pinned, *rest]
            return [*self.recent_rows(), *scoped]
        return subsequence_tail(scoped, self.query, lambda row: (row.model, row.provider, row.provider_name))

    def visible_roles(self) -> list[RoleRow]:
        """Role rows matching the fuzzy filter (by category, purpose, or head model)."""
        if not self.query:
            return list(self.roles)
        return subsequence_tail(self.roles, self.query, lambda row: (row.category, row.purpose, row.head_model))

    def _cycle_kind(self, step: int) -> None:
        kinds = self.available_kinds()
        pos = kinds.index(self.kind) if self.kind in kinds else 0
        self.kind = kinds[(pos + step) % len(kinds)]
        self.index = 0

    def _select_sidebar(self, new_index: int) -> None:
        items = self.sidebar_items()
        if not items:
            return
        self.provider_index = min(max(new_index, 0), len(items) - 1)
        picked = items[self.provider_index]
        if picked == SIDEBAR_ROLES:
            self.roles_active = True
            self.selected_provider = ""
        elif picked is None:
            self.roles_active = False
            self.selected_provider = ""
        else:
            self.roles_active = False
            self.selected_provider = picked.slug
        self.index = 0

    def _start_key_entry(self, entry: ProviderEntry) -> None:
        self.key_entry_slug = entry.slug
        self.key_buffer = ""
        self.disconnect_armed = ""
        self.pane = PANE_MODELS
        if entry.key_env:
            self.notice = f"Enter {entry.key_env} to connect {entry.name} (Esc cancels)"
        else:
            self.notice = f"Enter API key to connect {entry.name} (Esc cancels)"

    def cancel_key_entry(self) -> None:
        """Cancel inline masked API key entry and wipe any buffered secret."""
        self._cancel_key_entry()

    def _cancel_key_entry(self) -> None:
        self.key_buffer = ""
        self.key_entry_slug = ""

    def _handle_key_entry(self, event: Key | Paste) -> ModelAction | None:
        self.notice = ""
        if isinstance(event, Paste):
            cleaned = "".join(
                ch for ch in strip_escapes(event.text)
                if ch.isprintable() and not ch.isspace()
            )
            if cleaned:
                self.key_buffer += cleaned
            return None
        if event.name == ESCAPE:
            self._cancel_key_entry()
            return None
        if _ctrl(event, "c"):
            self._cancel_key_entry()
            return ModelAction(CLOSE)
        if event.name == BACKSPACE:
            self.key_buffer = self.key_buffer[:-1]
            return None
        if _ctrl(event, "u"):
            self.key_buffer = ""
            return None
        if event.name == ENTER:
            secret = self.key_buffer.strip()
            if not secret:
                self.notice = "Paste or type an API key first (Esc cancels)"
                return None
            slug = self.key_entry_slug
            self._cancel_key_entry()
            return ModelAction(SAVE_KEY, provider_slug=slug, secret=secret)
        if event.name == CHAR and not event.ctrl and not event.alt:
            if event.char.isprintable() and not event.char.isspace():
                self.key_buffer += event.char
            return None
        return None

    def apply_connected_provider(self, provider_data: Mapping[str, object]) -> None:
        """Merge a freshly connected `model.save_key` provider row into the live open picker and focus its models."""
        self.busy_provider = ""
        self.busy_message = ""
        self.disconnect_armed = ""
        slug = plain_word(provider_data.get("slug"))
        if not slug:
            return
        existing = next((entry for entry in self.providers if entry.slug == slug), None)
        merged_data: dict[str, object] = dict(provider_data)
        merged_data["authenticated"] = True
        if existing is not None:
            if not merged_data.get("key_env"):
                merged_data["key_env"] = existing.key_env
            if not merged_data.get("auth_type"):
                merged_data["auth_type"] = existing.auth_type
        new_rows = _rows_for_provider_entry(merged_data, self.current, self.current_provider, self.speed_stats)
        self.rows = [row for row in self.rows if row.provider != slug] + new_rows
        limit_obj = merged_data.get("limit")
        limit_resets = ""
        if isinstance(limit_obj, Mapping) and limit_obj.get("scope") == "account":
            limit_resets = _clean_text(limit_obj.get("resets_at")) or "limited"
        updated = ProviderEntry(
            slug=slug,
            name=_name(merged_data.get("name"), existing.name if existing is not None else slug),
            authenticated=True,
            model_count=len(new_rows),
            is_current=merged_data.get("is_current") is True or any(r.current for r in new_rows),
            is_user_defined=merged_data.get("is_user_defined") is True,
            auth_type=_clean_text(merged_data.get("auth_type")),
            key_env=_clean_text(merged_data.get("key_env")),
            warning=_clean_text(merged_data.get("warning")),
            limit_resets_at=limit_resets,
            usage_summary=_format_usage_summary(merged_data),
            local=_is_local_provider(slug, merged_data.get("api_url")),
        )
        if updated.is_current:
            self.current_provider = slug
        connected = [entry for entry in self.providers if entry.authenticated and entry.slug != slug]
        unconfigured = [entry for entry in self.providers if not entry.authenticated and entry.slug != slug]
        connected.append(updated)
        self.providers = [*connected, *unconfigured]
        self.roles_active = False
        self.selected_provider = slug
        items = self.sidebar_items()
        self.provider_index = next(
            (i for i, item in enumerate(items) if isinstance(item, ProviderEntry) and item.slug == slug),
            1 if self.roles else 0,
        )
        self.pane = PANE_MODELS
        self.query = ""
        self.kind = KIND_ALL
        self.index = 0
        self.notice = (
            f"Connected {updated.name} ({len(new_rows)} models)" if new_rows else f"Connected {updated.name}"
        )

    def apply_disconnected_provider(self, slug: str, name: str = "", *, was_current: bool = False) -> None:
        """Flip a disconnected provider from connected (`●`) to unconfigured (`○`) in the live open picker."""
        self.busy_provider = ""
        self.busy_message = ""
        self.disconnect_armed = ""
        existing = next((entry for entry in self.providers if entry.slug == slug), None)
        display_name = name or (existing.name if existing is not None else slug)
        is_active = (
            was_current
            or (existing is not None and existing.is_current)
            or (bool(self.current_provider) and slug == self.current_provider)
        )
        self.rows = [row for row in self.rows if row.provider != slug]
        if existing is not None:
            flipped = replace(
                existing,
                authenticated=False,
                model_count=0,
                is_current=False,
                usage_summary="",
                limit_resets_at="",
            )
            connected = [entry for entry in self.providers if entry.authenticated and entry.slug != slug]
            unconfigured = [entry for entry in self.providers if not entry.authenticated and entry.slug != slug]
            unconfigured.insert(0, flipped)
            self.providers = [*connected, *unconfigured]
            items = self.sidebar_items()
            self.provider_index = next(
                (i for i, item in enumerate(items) if isinstance(item, ProviderEntry) and item.slug == slug),
                1 if self.roles else 0,
            )
            self.selected_provider = slug
        self.index = 0
        if is_active:
            self.notice = f"Disconnected {display_name} (active model) — pick another model or reconnect"
        else:
            self.notice = f"Disconnected {display_name}"

    def refresh_from_options(
        self,
        result: Mapping[str, object],
        *,
        keep_provider: str = "",
        keep_pane: str = "",
        notice: str = "",
    ) -> None:
        """Rebuild `rows` and `providers` from a full `model.options` answer while preserving selection, pane,
        and notice (and never stomping an active inline API key entry)."""
        new_model = _clean_text(result.get("model"))
        if new_model:
            self.current = new_model
        new_provider = plain_word(result.get("provider"))
        new_rows = model_rows(result, speed_stats=self.speed_stats)
        new_providers = provider_entries(result, new_rows)
        inferred = (
            next((row.provider for row in new_rows if row.current), "")
            or next((entry.slug for entry in new_providers if entry.is_current), "")
        )
        self.current_provider = new_provider or inferred or self.current_provider
        self.rows = new_rows
        self.providers = new_providers
        if self.kind not in self.available_kinds():
            self.kind = KIND_ALL

        default_all_idx = 1 if self.roles else 0
        if self.key_entry_slug:
            # Never disturb active inline key entry, buffer, pane, or key-entry notice.
            if self.selected_provider:
                items = self.sidebar_items()
                self.provider_index = next(
                    (
                        i for i, item in enumerate(items)
                        if isinstance(item, ProviderEntry) and item.slug == self.selected_provider
                    ),
                    default_all_idx,
                )
            return

        target_provider = keep_provider or self.selected_provider
        if self.roles_active and self.roles and not keep_provider:
            self.provider_index = 0
            self.selected_provider = ""
        elif target_provider:
            items = self.sidebar_items()
            matched_idx = next(
                (
                    i for i, item in enumerate(items)
                    if isinstance(item, ProviderEntry) and item.slug == target_provider
                ),
                None,
            )
            if matched_idx is not None:
                self.roles_active = False
                self.selected_provider = target_provider
                self.provider_index = matched_idx
            else:
                self.roles_active = False
                self.selected_provider = ""
                self.provider_index = default_all_idx
        else:
            self.roles_active = False
            self.selected_provider = ""
            self.provider_index = default_all_idx

        if keep_pane in (PANE_MODELS, PANE_PROVIDERS) and not self.compact_mode:
            self.pane = keep_pane
        shown_count = len(self.visible_roles()) if self.roles_active else len(self.visible())
        self.index = min(max(self.index, 0), max(shown_count - 1, 0))
        if notice:
            self.notice = notice

    def handle_key(self, event: Key | Paste) -> ModelAction | None:
        """Apply one key; a `ModelAction` when the person picked a model, opened roles, connected/disconnected, or closed."""
        if self.key_entry_slug:
            return self._handle_key_entry(event)

        armed_disconnect = self.disconnect_armed
        self.disconnect_armed = ""
        self.notice = ""

        if self.busy_provider:
            if isinstance(event, Key) and (event.name == ESCAPE or _ctrl(event, "c")):
                return ModelAction(CLOSE)
            self.notice = self.busy_message
            return None

        if isinstance(event, Paste):
            self.pane = PANE_MODELS
            self._filter(self.query + event.text.split("\n", 1)[0])
            return None
        if event.name == ESCAPE or (event.name == CHAR and event.ctrl and event.char == "c"):
            return ModelAction(CLOSE)
        explorer_keys_enabled = not self.loading and not self.compact_mode
        # Kind filter cycling (Tab / Shift+Tab, or Alt+Left / Alt+Right) — only on model views.
        if explorer_keys_enabled and not self.roles_active and event.name == TAB and not event.ctrl and not event.alt:
            self._cycle_kind(-1 if event.shift else 1)
            return None
        if explorer_keys_enabled and not self.roles_active and event.alt and not event.ctrl and event.name in (LEFT, RIGHT):
            self._cycle_kind(-1 if event.name == LEFT else 1)
            return None
        # Pane switching (unmodified Left/Right when explorer sidebar is present).
        has_sidebar = bool(self.providers or self.roles)
        if explorer_keys_enabled and event.name == LEFT and not event.ctrl and not event.alt and not event.shift and has_sidebar:
            self.pane = PANE_PROVIDERS
            return None
        if explorer_keys_enabled and event.name == RIGHT and not event.ctrl and not event.alt and not event.shift and has_sidebar:
            self.pane = PANE_MODELS
            return None

        steps = {UP: -1, DOWN: 1, PAGE_UP: -self.page, PAGE_DOWN: self.page}
        arc = list_nav_step(event)

        if self.pane == PANE_PROVIDERS and explorer_keys_enabled:
            sidebar_steps = {UP: -1, DOWN: 1, PAGE_UP: -self.sidebar_page, PAGE_DOWN: self.sidebar_page}
            entry = self.selected_provider_entry()
            if _ctrl(event, "d"):
                if entry is not None and self.can_inline_disconnect(entry):
                    if armed_disconnect == entry.slug:
                        return ModelAction(DISCONNECT_PROVIDER, provider_slug=entry.slug)
                    self.disconnect_armed = entry.slug
                    self.notice = f"Press Ctrl+D again to disconnect {entry.name}"
                elif entry is not None and entry.authenticated:
                    self.notice = f"{entry.name} cannot be disconnected here"
                return None
            if event.name == ENTER:
                if entry is not None and self.can_inline_connect(entry):
                    self._start_key_entry(entry)
                    return None
                self.pane = PANE_MODELS
                return None
            if event.name == CHAR and not event.ctrl and not event.alt and event.char == "c":
                if entry is not None and self.can_inline_connect(entry):
                    self._start_key_entry(entry)
                    return None
            if arc:
                self._select_sidebar(self.provider_index + arc)
                return None
            if event.name in sidebar_steps:
                self._select_sidebar(self.provider_index + sidebar_steps[event.name])
                return None
            if event.name == BACKSPACE:
                self.pane = PANE_MODELS
                self._filter(self.query[:-1])
                return None
            if event.name == CHAR and not event.ctrl and not event.alt:
                self.pane = PANE_MODELS
                self._filter(self.query + event.char)
                return None
            return None

        if self.roles_active and explorer_keys_enabled:
            shown_roles = self.visible_roles()
            if event.name == ENTER:
                return ModelAction(OPEN_ROLES)
            if arc and shown_roles:
                self.index = min(max(self.index + arc, 0), len(shown_roles) - 1)
            elif event.name in steps and shown_roles:
                self.index = min(max(self.index + steps[event.name], 0), len(shown_roles) - 1)
            elif event.name == BACKSPACE:
                self._filter(self.query[:-1])
            elif event.name == CHAR and not event.ctrl and not event.alt:
                self._filter(self.query + event.char)
            return None

        shown = self.visible()
        entry = self.selected_provider_entry()
        if explorer_keys_enabled and not shown and entry is not None and self.can_inline_connect(entry):
            if event.name == ENTER or (
                event.name == CHAR and not event.ctrl and not event.alt and event.char == "c" and not self.query
            ):
                self._start_key_entry(entry)
                return None
        if event.name == ENTER:
            if not shown:
                if entry is not None and not entry.authenticated:
                    self.notice = self._unconfigured_hint(entry)
                return None
            picked = shown[min(self.index, len(shown) - 1)]
            if picked.unavailable:
                self.notice = f"{picked.model} is locked on your current plan"
                return None
            return ModelAction(PICK, picked)
        if arc and shown:
            self.index = min(max(self.index + arc, 0), len(shown) - 1)
        elif event.name in steps and shown:
            self.index = min(max(self.index + steps[event.name], 0), len(shown) - 1)
        elif event.name == BACKSPACE:
            self._filter(self.query[:-1])
        elif event.name == CHAR and not event.ctrl and not event.alt:
            self._filter(self.query + event.char)
        return None

    def _filter(self, query: str) -> None:
        self.query = query
        self.index = 0

    @staticmethod
    def _unconfigured_hint(entry: ProviderEntry) -> str:
        if entry.key_env:
            return f"Set {entry.key_env} or run `hermes model` to connect {entry.name}"
        if entry.auth_type.startswith("oauth"):
            return f"Run `hermes model` to sign in to {entry.name}"
        return f"Run `hermes model` to configure {entry.name}"

    # ── Compact single-pane layout (narrow/short terminals & loading) ─────────────────────────────

    def lines(self, width: int, theme: Theme, max_rows: int) -> list[Line]:
        """A header row naming the current model, and the highlight's place once the rows scroll, the filtered
        rows scrolled so the highlighted one shows (the recent ones first, under their heading), the filter row."""
        self.explorer_active = False
        self.compact_mode = True
        self.pane = PANE_MODELS
        if self.key_entry_slug:
            self.cancel_key_entry()
            self.notice = "API key entry cancelled — widen terminal to connect inline"
        self.disconnect_armed = ""
        if self.roles_active or self.selected_provider or self.kind != KIND_ALL:
            self.roles_active = False
            self.selected_provider = ""
            self.provider_index = 1 if self.roles else 0
            self.kind = KIND_ALL
            self.index = 0
        shown = self.visible()
        self.index = min(self.index, max(len(shown) - 1, 0))
        recent = len(self.recent_rows())
        entries: list[ModelRow | str] = (
            [RECENT_GROUP, *shown[:recent], ALL_GROUP, *shown[recent:]] if recent else list(shown)
        )
        highlighted = self.index + (0 if not recent else 1 if self.index < recent else 2)
        status = self.busy_message or self.notice
        frame_rows = max_rows - 1 if (status and max_rows > 1) else max_rows
        scrolls = frame_rows > 2 and len(shown) > frame_rows - 2  # the header and the filter row take two
        if self.loading:
            title = TITLE_LOADING
        elif scrolls:
            title = TITLE_AT.format(at=self.index + 1, count=len(shown))
        else:
            title = TITLE.format(count=len(self.rows))
        head = (
            Span(title, theme.heading),
            Span(f"  now {self.current}" if self.current else "", theme.text),
        )
        if status and max_rows == 1:
            status_style = theme.accent if self.busy_message else theme.warn
            self.page, self.caret = 1, None
            return [(Span(truncate(f" {status}", max(width - 1, 1)), status_style),)]
        frame = picker_frame(
            head, len(entries), highlighted,
            lambda number: self._entry(entries[number], number == highlighted, width, theme),
            LOADING if self.loading else " no model matches the filter; /model <name> --provider <slug> names any",
            self.query, width, theme, frame_rows,
            lambda number: isinstance(entries[number], str),
        )
        self.page, self.caret = frame.page, frame.caret
        if status and max_rows > 1:
            status_style = theme.accent if self.busy_message else theme.warn
            status_line: Line = (Span(truncate(f" {status}", max(width - 1, 1)), status_style),)
            if self.busy_message:
                self.caret = None
            return [*frame.lines, status_line]
        return frame.lines

    def _entry(self, entry: ModelRow | str, highlighted: bool, width: int, theme: Theme) -> Line:
        """A group's heading, muted where the model names start, or a model's row."""
        if isinstance(entry, str):
            inset = cell_width(CHOICE_MARK) + cell_width(f"{CURRENT_MARK} ")
            return (Span(" " * inset, theme.muted), Span(entry, theme.muted))
        return self._row(entry, highlighted, width, theme)

    def _row(self, row: ModelRow, highlighted: bool, width: int, theme: Theme) -> Line:
        price = compact_price(row)
        meta = f"{row.provider_name}  {price}" if price and width >= 72 else row.provider_name
        return picker_row(highlighted, f"{CURRENT_MARK if row.current else ' '} ", row.model, meta, width, theme)

    # ── 2-Pane Model Explorer (`omp`-style wide layout) ───────────────────────────────────────────

    def explorer_lines(self, width: int, theme: Theme, max_rows: int) -> list[Line]:
        """2-pane Model Explorer: left provider sidebar, right kind bar + search + aligned spec list + detail bar.

        Falls back to the compact single-pane `lines` when `(width, max_rows)` is below `EXPLORER_MIN_COLS` /
        `EXPLORER_MIN_ROWS` or while the list is loading.
        """
        if not self.fits_explorer(width, max_rows):
            return self.lines(width, theme, max_rows)
        self.explorer_active = True
        self.compact_mode = False
        edge = theme.rule if theme.rule.fg else theme.muted
        # Frame geometry: `│` + left_w + `│` + right_w + `│` = width
        left_w = min(SIDEBAR_MAX_COLS, max(SIDEBAR_MIN_COLS, width // 4))
        right_w = max(width - left_w - 3, 20)
        inner_rows = max_rows - 2  # top border + bottom border

        left_lines = self._render_sidebar(left_w, inner_rows, theme, edge)
        if self.key_entry_slug:
            right_lines, caret_in_right = self._render_key_entry_pane(right_w, inner_rows, theme, edge)
        elif self.roles_active and self.roles:
            right_lines, caret_in_right = self._render_roles_pane(right_w, inner_rows, theme, edge)
        else:
            right_lines, caret_in_right = self._render_right_pane(right_w, inner_rows, theme, edge)

        # Top border: `╭─ Models ───┬───...───╮`
        left_title = " Models "
        left_bar_fill = max(left_w - 1 - cell_width(left_title), 0)
        top: Line = (
            Span("╭─", edge),
            Span(left_title, theme.heading),
            Span("─" * left_bar_fill + "┬" + "─" * right_w + "╮", edge),
        )
        bottom: Line = (Span("╰" + "─" * left_w + "┴" + "─" * right_w + "╯", edge),)

        lines: list[Line] = [truncate_line(top, width)]
        for row_idx in range(inner_rows):
            left_cell = _pad_line(left_lines[row_idx] if row_idx < len(left_lines) else (), left_w)
            right_cell = _pad_line(right_lines[row_idx] if row_idx < len(right_lines) else (), right_w)
            lines.append(truncate_line((Span("│", edge), *left_cell, Span("│", edge), *right_cell, Span("│", edge)), width))
        lines.append(truncate_line(bottom, width))

        if caret_in_right is not None and (self.pane == PANE_MODELS or bool(self.key_entry_slug)):
            caret_row, caret_col = caret_in_right
            self.caret = (caret_row + 1, min(1 + left_w + 1 + caret_col, max(width - 1, 0)))
        else:
            self.caret = None
        return lines

    def _render_sidebar(self, width: int, height: int, theme: Theme, edge: Style) -> list[Line]:
        """Left pane: optional `Roles`, `All models`, connected providers (`●`), hairline, unconfigured (`○`)."""
        self.sidebar_page = max(height, 1)
        items = self.sidebar_items()
        self.provider_index = min(max(self.provider_index, 0), max(len(items) - 1, 0))
        focused = self.pane == PANE_PROVIDERS
        # Build visual entries with hairline dividers separating meta (`Roles`/`All models`) / connected / unconfigured.
        visual: list[tuple[int | None, ProviderEntry | str | None, str]] = []
        seen_connected = False
        seen_unconfigured = False
        has_providers = bool(self.providers)
        for idx, entry in enumerate(items):
            if entry == SIDEBAR_ROLES:
                visual.append((idx, SIDEBAR_ROLES, "roles"))
                continue
            if entry is None:
                visual.append((idx, None, "all"))
                if has_providers:
                    visual.append((None, None, "rule"))
                continue
            assert isinstance(entry, ProviderEntry)
            if entry.authenticated:
                seen_connected = True
                visual.append((idx, entry, "connected"))
            else:
                if not seen_unconfigured and seen_connected:
                    visual.append((None, None, "rule"))
                seen_unconfigured = True
                visual.append((idx, entry, "unconfigured"))

        hl_visual = next((v_idx for v_idx, (s_idx, _e, _k) in enumerate(visual) if s_idx == self.provider_index), 0)
        start = min(max(hl_visual - height + 1, 0), max(len(visual) - height, 0))
        window = visual[start:start + height]
        out: list[Line] = []
        total_models = len(self.rows)
        customized_roles = sum(1 for r in self.roles if r.customized)
        for s_idx, entry, kind in window:
            if kind == "rule":
                out.append((Span(" " + RULE * max(width - 2, 0) + " ", edge),))
                continue
            is_selected = s_idx == self.provider_index
            pointer_text = CHOICE_MARK if (is_selected and focused) else ("› " if is_selected else "  ")
            pointer_style = theme.menu_current if (is_selected and focused) else (theme.accent if is_selected else theme.muted)
            if entry == SIDEBAR_ROLES:
                mark = ROLES_MARK
                mark_style = theme.accent if is_selected else theme.muted
                label = ROLES_GROUP
                count_str = f"{customized_roles}/{len(self.roles)}"
                label_style = theme.menu_current if is_selected else theme.menu
            elif entry is None:
                mark = ALL_MODELS_MARK
                mark_style = theme.accent if is_selected else theme.muted
                label = ALL_GROUP
                count_str = str(total_models)
                label_style = theme.menu_current if is_selected else theme.menu
            elif isinstance(entry, ProviderEntry) and entry.authenticated:
                mark = CURRENT_MARK
                mark_style = theme.ok
                label = entry.slug
                count_str = str(entry.model_count)
                label_style = theme.menu_current if is_selected else theme.menu
            else:
                assert isinstance(entry, ProviderEntry)
                mark = UNCONFIGURED_MARK
                mark_style = theme.muted
                label = entry.slug
                count_str = ""
                label_style = theme.menu_current if (is_selected and focused) else theme.muted

            right_part = f" {count_str} " if count_str else " "
            lead_w = cell_width(pointer_text) + cell_width(mark) + 1
            avail = max(width - lead_w - cell_width(right_part), 1)
            shown_label = truncate(label, avail)
            pad = max(avail - cell_width(shown_label), 0)
            out.append((
                Span(pointer_text, pointer_style),
                Span(mark, mark_style),
                Span(" "),
                Span(shown_label, label_style),
                Span(" " * pad + right_part, theme.text if is_selected else theme.muted),
            ))
        while len(out) < height:
            out.append(())
        return out

    def _render_search_row(self, width: int, theme: Theme, placeholder: str) -> tuple[Line, int]:
        search_prefix = f" {SEARCH_GLYPH}"
        search_room = max(width - cell_width(search_prefix) - 1, 1)
        query_clusters = clusters(self.query)
        trimmed = False
        while query_clusters and cell_width(("…" if trimmed else "") + "".join(query_clusters)) > search_room - 1:
            query_clusters.pop(0)
            trimmed = True
        typed = ("…" + "".join(query_clusters)) if trimmed else "".join(query_clusters)
        if self.query:
            row: Line = (Span(search_prefix, theme.accent if self.pane == PANE_MODELS else theme.muted), Span(typed, theme.text))
            return row, cell_width(search_prefix) + cell_width(typed)
        row = (
            Span(search_prefix, theme.accent if self.pane == PANE_MODELS else theme.muted),
            Span(truncate(placeholder, search_room), theme.muted),
        )
        return row, cell_width(search_prefix)

    def _render_key_entry_pane(
        self, width: int, height: int, theme: Theme, edge: Style,
    ) -> tuple[list[Line], tuple[int, int] | None]:
        """Inline masked API key input for an unconfigured `api_key` provider (zero plaintext ever echoed)."""
        entry = next((p for p in self.providers if p.slug == self.key_entry_slug), None)
        name = entry.name if entry is not None else self.key_entry_slug
        key_env = entry.key_env if entry is not None else ""
        left_head = f" {name} · connect"
        right_badge = f"{key_env} " if key_env else ""
        head_gap = max(width - cell_width(left_head) - cell_width(right_badge), 1)
        if right_badge and cell_width(left_head) + cell_width(right_badge) + 1 <= width:
            row0: Line = (Span(left_head, theme.heading), Span(" " * head_gap), Span(right_badge, theme.muted))
        else:
            row0 = (Span(truncate(left_head, width), theme.heading),)

        rule_line: Line = (Span(" " + RULE * max(width - 2, 0) + " ", edge),)
        body_h = max(height - 4, 1)
        label = f"  API key ({key_env}): " if key_env else "  API key: "
        mask_room = max(width - cell_width(label) - 2, 4)
        mask_count = len(self.key_buffer)
        if mask_count > mask_room:
            masked = "…" + MASK_GLYPH * max(mask_room - 1, 0)
        else:
            masked = MASK_GLYPH * mask_count
        input_line: Line = (
            Span(label, theme.accent),
            Span(masked, theme.text) if masked else Span(truncate("paste or type key…", mask_room), theme.muted),
        )
        caret_col = cell_width(label) + cell_width(masked)
        body: list[Line] = [
            (),
            (Span(f"  {UNCONFIGURED_MARK} ", theme.muted), Span(name, theme.heading), Span("  (API key setup)", theme.muted)),
            (),
            input_line,
            (),
            (Span(truncate("  Enter saves to Hermes · Esc cancels · key stays masked", width), theme.muted),),
        ]
        while len(body) < body_h:
            body.append(())
        room = max(width - 1, 1)
        detail_text = self.notice or "Enter submits · Esc cancels · key is never shown or stored by OMH"
        detail_style = theme.warn if self.notice else theme.muted
        detail_line: Line = (Span(truncate(f" {detail_text}", room), detail_style),)
        # Rows: row0 (0), rule (1), body[0..] (2..), rule, detail. Input is body[3] -> row 5.
        out = [row0, rule_line, *body[:body_h], rule_line, detail_line]
        caret_pos = (5, caret_col) if body_h > 3 else None
        return out, caret_pos

    def _render_roles_pane(
        self, width: int, height: int, theme: Theme, edge: Style,
    ) -> tuple[list[Line], tuple[int, int] | None]:
        """Right pane for `◈ Roles`: OMH model-chain categories, fuzzy search, aligned specs, Enter opens `/omh-model`."""
        shown = self.visible_roles()
        self.index = min(self.index, max(len(shown) - 1, 0))
        customized = sum(1 for r in self.roles if r.customized)
        if self.query:
            left_head = f" {ROLES_GROUP} · {len(shown)}/{len(self.roles)} categories"
        else:
            left_head = f" {ROLES_GROUP} · {len(self.roles)} categories ({customized} customized)"
        right_badge = "/omh-model "
        head_gap = max(width - cell_width(left_head) - cell_width(right_badge), 1)
        if cell_width(left_head) + cell_width(right_badge) + 1 <= width:
            row0: Line = (Span(left_head, theme.heading), Span(" " * head_gap), Span(right_badge, theme.muted))
        else:
            row0 = (Span(truncate(left_head, width), theme.heading),)

        row1: Line = (Span(truncate(" Enter opens /omh-model to edit routing chains & efforts", width), theme.muted),)
        row2, caret_col = self._render_search_row(width, theme, "type to filter roles…")
        rule_line: Line = (Span(" " + RULE * max(width - 2, 0) + " ", edge),)
        body_h = max(height - 6, 1)
        self.page = body_h

        if not shown:
            body_lines: list[Line] = [(Span(truncate(f" No roles match `{self.query}`", width), theme.muted),)]
        else:
            body_lines = self._render_role_list(shown, width, body_h, theme)
        while len(body_lines) < body_h:
            body_lines.append(())

        room = max(width - 1, 1)
        if self.notice:
            detail_line: Line = (Span(truncate(f" {self.notice}", room), theme.warn),)
        elif shown:
            hl = shown[self.index]
            parts = [hl.category]
            if hl.purpose:
                parts.append(hl.purpose)
            parts.append("Enter opens /omh-model to edit")
            detail_line = (Span(truncate(f" {' · '.join(parts)}", room), theme.muted),)
        else:
            detail_line = (Span(truncate(" Enter opens /omh-model to edit", room), theme.muted),)

        out = [row0, row1, row2, rule_line, *body_lines[:body_h], rule_line, detail_line]
        return out, (2, caret_col)

    def _render_role_list(
        self, shown: Sequence[RoleRow], width: int, height: int, theme: Theme,
    ) -> list[Line]:
        start = min(max(self.index - height + 1, 0), max(len(shown) - height, 0))
        window = shown[start:start + height]
        cat_w = min(max((cell_width(r.category) for r in window), default=8), 18)
        model_w = min(max((cell_width(r.head_model) for r in window), default=8), 24)
        eff_texts = [f"{r.effort_bar} {r.effort or '-'}".strip() for r in window]
        eff_w = min(max((cell_width(t) for t in eff_texts), default=6), 16)
        state_w = min(max((cell_width(r.state) for r in window), default=8), 11)
        # Decide whether purpose fits cleanly beside category + head_model + effort + state.
        fixed_w = 2 + cat_w + 2 + model_w + 2 + eff_w + 2 + state_w + 1
        purpose_room = width - fixed_w - 2
        show_purpose = purpose_room >= 12
        purpose_w = min(max((cell_width(r.purpose) for r in window), default=0), min(purpose_room, 28)) if show_purpose else 0
        focused = self.pane == PANE_MODELS
        out: list[Line] = []
        for offset, role in enumerate(window):
            is_hl = (start + offset) == self.index
            ptr = CHOICE_MARK if (is_hl and focused) else ("› " if is_hl else "  ")
            ptr_style = theme.menu_current if (is_hl and focused) else (theme.accent if is_hl else theme.muted)
            cat_style = theme.menu_current if (is_hl and focused) else (theme.text if is_hl else theme.menu)
            shown_cat = truncate(role.category, cat_w)
            cat_pad = " " * max(cat_w - cell_width(shown_cat), 0)
            spans: list[Span] = [Span(ptr, ptr_style), Span(shown_cat + cat_pad, cat_style)]
            if show_purpose and purpose_w:
                shown_purp = truncate(role.purpose, purpose_w)
                purp_pad = " " * max(purpose_w - cell_width(shown_purp), 0)
                spans.append(Span("  " + shown_purp + purp_pad, theme.muted))
            shown_model = truncate(role.head_model, model_w)
            model_pad = " " * max(model_w - cell_width(shown_model), 0)
            spans.append(Span("  " + shown_model + model_pad, theme.text if is_hl else theme.menu))
            # Effort bar + effort word
            eff_word = role.effort or "-"
            bar = role.effort_bar
            filled = bar.count("■")
            eff_display = truncate(f"{bar} {eff_word}".strip(), eff_w)
            eff_pad = " " * max(eff_w - cell_width(eff_display), 0)
            spans.append(Span("  "))
            if filled and cell_width(bar) + 1 + cell_width(eff_word) <= eff_w:
                spans.append(Span(bar[:filled], theme.accent))
                spans.append(Span(bar[filled:], theme.dim))
                spans.append(Span(f" {eff_word}" + eff_pad, theme.text if is_hl else theme.muted))
            else:
                spans.append(Span(eff_display + eff_pad, theme.text if is_hl else theme.muted))
            shown_state = truncate(role.state, state_w)
            state_pad = " " * max(state_w - cell_width(shown_state), 0)
            state_style = theme.accent if role.customized else theme.muted
            spans.append(Span("  " + shown_state + state_pad + " ", state_style))
            out.append(tuple(spans))
        return out

    def _render_right_pane(
        self, width: int, height: int, theme: Theme, edge: Style,
    ) -> tuple[list[Line], tuple[int, int] | None]:
        """Right pane: header, kind filter bar, search row, hairline, scrollable model rows, hairline, detail bar."""
        entry = self.selected_provider_entry()
        shown = self.visible()
        self.index = min(self.index, max(len(shown) - 1, 0))
        scoped = self._kind_scoped_rows()

        # Row 0: `<provider> · <count> models` + optional live usage/limit badge on right.
        if entry is None:
            left_head = f" {ALL_GROUP} · {len(scoped)} models" if not self.query and self.kind == KIND_ALL else (
                f" {ALL_GROUP} · {len(shown)}/{len(self.rows)} models"
            )
            right_badge = f"now {self.current} " if self.current else ""
            right_style = theme.muted
        elif not entry.authenticated:
            left_head = f" {entry.name} · not connected"
            right_badge = f"{entry.key_env} " if entry.key_env else ""
            right_style = theme.muted
        else:
            count_part = f"{len(shown)} models" if not self.query and self.kind == KIND_ALL else (
                f"{len(shown)}/{entry.model_count} models"
            )
            left_head = f" {entry.slug} · {count_part}"
            if entry.limit_resets_at:
                right_badge = "rate-limited "
                right_style = theme.warn
            elif entry.usage_summary:
                right_badge = f"{entry.usage_summary} "
                right_style = theme.muted
            else:
                right_badge = f"{entry.name} " if entry.name.lower() != entry.slug.lower() else ""
                right_style = theme.muted

        head_gap = max(width - cell_width(left_head) - cell_width(right_badge), 1)
        if cell_width(left_head) + cell_width(right_badge) + 1 <= width:
            row0: Line = (Span(left_head, theme.heading), Span(" " * head_gap), Span(right_badge, right_style))
        else:
            row0 = (Span(truncate(left_head, width), theme.heading),)

        # Row 1: `Kind: [all] › reasoning › fast › free › local` + right-aligned `tab`.
        row1 = self._render_kind_bar(width, theme)

        # Row 2: `⌕ <query>` with caret tracked cleanly (trimmed by grapheme cluster, never mid-Hangul).
        row2, caret_col = self._render_search_row(width, theme, "type to filter models…")

        rule_line: Line = (Span(" " + RULE * max(width - 2, 0) + " ", edge),)
        # Header takes 4 rows (row0, row1, row2, rule), footer takes 2 rows (rule, detail).
        body_h = max(height - 6, 1)
        self.page = body_h

        body_lines: list[Line] = []
        if self.busy_provider and entry is not None and entry.slug == self.busy_provider:
            body_lines = [(), (Span(truncate(f"  {self.busy_message}", width), theme.accent),)]
        elif entry is not None and not entry.authenticated:
            body_lines = self._render_unconfigured_body(entry, width, body_h, theme)
        elif not shown:
            empty_msg = (
                f" No {self.kind} models match `{self.query}`" if self.query and self.kind != KIND_ALL else
                f" No models match `{self.query}`" if self.query else
                f" No {self.kind} models in this view" if self.kind != KIND_ALL else
                " No models listed for this provider"
            )
            body_lines = [(Span(truncate(empty_msg, width), theme.muted),)]
        else:
            body_lines = self._render_model_list(shown, scoped, width, body_h, theme, edge)

        while len(body_lines) < body_h:
            body_lines.append(())

        highlighted_row = shown[self.index] if shown else None
        detail_line = self._render_detail_bar(highlighted_row, entry, width, theme)

        out = [row0, row1, row2, rule_line, *body_lines[:body_h], rule_line, detail_line]
        caret = None if self.busy_provider else (2, caret_col)
        return out, caret

    def _render_kind_bar(self, width: int, theme: Theme) -> Line:
        kinds = self.available_kinds()
        spans: list[Span] = [Span(" Kind: ", theme.muted)]
        used = cell_width(" Kind: ")
        hint = "tab ⇄ "
        budget = max(width - cell_width(hint) - 1, 10)
        for idx, k in enumerate(kinds):
            sep = " › " if idx > 0 else ""
            token = f"[{k}]" if k == self.kind else k
            need = cell_width(sep) + cell_width(token)
            if used + need > budget:
                break
            if sep:
                spans.append(Span(sep, theme.dim))
            spans.append(Span(token, theme.menu_current if k == self.kind else theme.muted))
            used += need
        gap = width - used - cell_width(hint)
        if gap >= 1:
            spans.append(Span(" " * gap))
            spans.append(Span(hint, theme.dim))
        return tuple(spans)

    def _render_unconfigured_body(self, entry: ProviderEntry, width: int, height: int, theme: Theme) -> list[Line]:
        lines: list[Line] = [
            (),
            (Span(f"  {UNCONFIGURED_MARK} ", theme.muted), Span(entry.name, theme.heading), Span("  (not connected)", theme.muted)),
            (),
        ]
        if self.can_inline_connect(entry):
            key_hint = f" ({entry.key_env})" if entry.key_env else ""
            lines.append((Span(truncate(f"  Press Enter or c to paste API key{key_hint} inline", width), theme.accent),))
            lines.append((Span(truncate(f"  {self._unconfigured_hint(entry)}", width), theme.muted),))
        else:
            lines.append((Span(truncate(f"  {self._unconfigured_hint(entry)}", width), theme.text),))
        if entry.warning:
            lines.append(())
            lines.append((Span(truncate(f"  {entry.warning}", width), theme.warn),))
        lines.append(())
        lines.append((Span("  Press ← to pick another provider, or Esc to close.", theme.muted),))
        return lines[:height]

    def _render_model_list(
        self,
        shown: Sequence[ModelRow],
        scoped: Sequence[ModelRow],
        width: int,
        height: int,
        theme: Theme,
        edge: Style,
    ) -> list[Line]:
        """Scrollable right-pane model table with pinned top hairline and aligned spec columns."""
        pinned, _label = self._pinned_rows(scoped)
        pinned_count = len(pinned) if pinned and len(pinned) < len(shown) else 0
        # Build visual entries: pinned rows, hairline divider, remaining rows.
        entries: list[ModelRow | None] = (
            [*shown[:pinned_count], None, *shown[pinned_count:]] if pinned_count else list(shown)
        )
        hl_visual = self.index + (1 if pinned_count and self.index >= pinned_count else 0)
        start = min(max(hl_visual - height + 1, 0), max(len(entries) - height, 0))
        window = entries[start:start + height]

        # Pre-compute column widths across the visible window so every column aligns cleanly like `omp`.
        visible_rows = [item for item in window if item is not None]
        caps_w = max((cell_width(capability_glyphs(row)) for row in visible_rows), default=0)
        ctx_w = max((cell_width(compact_context(row.context_length)) for row in visible_rows), default=0)
        price_w = max((cell_width(compact_price(row)) for row in visible_rows), default=0)
        ttft_w = max((cell_width(compact_ttft(row.ttft_s)) for row in visible_rows), default=0)
        tps_w = max((cell_width(compact_tps(row.tok_per_s)) for row in visible_rows), default=0)
        show_provider = not self.selected_provider
        focused = self.pane == PANE_MODELS

        out: list[Line] = []
        for offset, item in enumerate(window):
            if item is None:
                out.append((Span(" " + RULE * max(width - 2, 0) + " ", edge),))
                continue
            is_hl = (start + offset) == hl_visual
            out.append(self._render_explorer_row(
                item, is_hl, focused, width, caps_w, ctx_w, price_w, ttft_w, tps_w, show_provider, theme,
            ))
        return out

    def _render_explorer_row(
        self,
        row: ModelRow,
        highlighted: bool,
        focused: bool,
        width: int,
        caps_w: int,
        ctx_w: int,
        price_w: int,
        ttft_w: int,
        tps_w: int,
        show_provider: bool,
        theme: Theme,
    ) -> Line:
        ptr = CHOICE_MARK if (highlighted and focused) else ("› " if highlighted else "  ")
        ptr_style = theme.menu_current if (highlighted and focused) else (theme.accent if highlighted else theme.muted)
        if row.current:
            mark, mark_style = f"{CURRENT_MARK} ", theme.ok
        elif row.featured:
            mark, mark_style = f"{FEATURED_MARK} ", theme.warn
        else:
            mark, mark_style = "  ", theme.muted

        name_style = (
            theme.menu_current if (highlighted and focused) else
            theme.muted if row.unavailable else
            theme.text if highlighted else theme.menu
        )
        # Assemble right-aligned spec columns (left to right: caps, ctx, price, ttft, tps).
        right_spans: list[Span] = []
        right_w = 1  # trailing space
        caps_str = capability_glyphs(row)
        ctx_str = compact_context(row.context_length)
        price_str = compact_price(row)
        ttft_str = compact_ttft(row.ttft_s)
        tps_str = compact_tps(row.tok_per_s)

        if caps_w:
            pad = " " * (caps_w - cell_width(caps_str))
            caps_style = theme.warn if (row.unavailable or row.limited_until) else (theme.accent if caps_str else theme.muted)
            right_spans.append(Span("  " + pad + caps_str, caps_style))
            right_w += 2 + caps_w
        if ctx_w:
            pad = " " * (ctx_w - cell_width(ctx_str))
            right_spans.append(Span("  " + pad + ctx_str, theme.text if highlighted else theme.muted))
            right_w += 2 + ctx_w
        if price_w:
            pad = " " * (price_w - cell_width(price_str))
            price_style = theme.ok if price_str == "free" else (theme.text if highlighted else theme.muted)
            right_spans.append(Span("  " + pad + price_str, price_style))
            right_w += 2 + price_w
        if ttft_w:
            pad = " " * (ttft_w - cell_width(ttft_str))
            right_spans.append(Span("  " + pad + ttft_str, theme.text if highlighted else theme.muted))
            right_w += 2 + ttft_w
        if tps_w:
            pad = " " * (tps_w - cell_width(tps_str))
            right_spans.append(Span("  " + pad + tps_str, theme.accent if tps_str else theme.muted))
            right_w += 2 + tps_w
        right_spans.append(Span(" "))

        lead_w = cell_width(ptr) + cell_width(mark)
        # Drop optional right columns if a narrow pane would squeeze the model name below 12 cells.
        while right_spans and len(right_spans) > 1 and width - lead_w - right_w < 12:
            dropped = right_spans.pop(0)
            right_w -= cell_width(dropped.text)
        prov_tag = f"  {row.provider}" if show_provider else ""
        # Keep model name readable; drop inline provider tag only if row is very tight.
        room = max(width - lead_w - right_w, 8)
        if prov_tag and cell_width(row.model) + cell_width(prov_tag) <= room:
            shown_model = row.model
            shown_prov = prov_tag
        else:
            shown_model = truncate(row.model, room)
            shown_prov = ""
        fill = max(width - lead_w - cell_width(shown_model) - cell_width(shown_prov) - right_w, 0)
        spans: list[Span] = [
            Span(ptr, ptr_style),
            Span(mark, mark_style),
            Span(shown_model, name_style),
        ]
        if shown_prov:
            spans.append(Span(shown_prov, theme.dim))
        if fill:
            spans.append(Span(" " * fill))
        spans.extend(right_spans)
        return tuple(spans)

    def _render_detail_bar(
        self,
        row: ModelRow | None,
        entry: ProviderEntry | None,
        width: int,
        theme: Theme,
    ) -> Line:
        room = max(width - 1, 1)
        if self.busy_message:
            return (Span(truncate(f" {self.busy_message}", room), theme.accent),)
        if self.notice:
            return (Span(truncate(f" {self.notice}", room), theme.warn),)
        if row is None:
            if entry is not None and not entry.authenticated:
                if self.can_inline_connect(entry):
                    return (Span(truncate(f" Not connected · Enter/c to paste API key · {self._unconfigured_hint(entry)}", room), theme.muted),)
                return (Span(truncate(f" Not connected · {self._unconfigured_hint(entry)}", room), theme.muted),)
            return (Span(truncate(" Select a model or press ← to switch provider", room), theme.muted),)
        parts: list[str] = [row.model, row.provider_name]
        ctx = compact_context(row.context_length)
        if ctx:
            parts.append(f"{ctx} ctx")
        max_out = compact_context(row.max_output)
        if max_out:
            parts.append(f"{max_out} out")
        price = compact_price(row)
        if price:
            parts.append(f"{price} per M" if price.startswith("$") else price)
        ttft = compact_ttft(row.ttft_s)
        tps = compact_tps(row.tok_per_s)
        if ttft:
            parts.append(f"TTFT {ttft}")
        if tps:
            parts.append(tps)
        if row.price_cache:
            parts.append(f"cache {_trim_price_token(row.price_cache)}")
        if row.reasoning:
            parts.append("reasoning")
        if row.ultrafast:
            parts.append("ultrafast")
        elif row.fast:
            parts.append("fast")
        if row.vision:
            parts.append("vision")
        if row.embedding:
            parts.append("embedding")
        if row.image:
            parts.append("image")
        if row.local:
            parts.append("local")
        if row.current:
            parts.append("active")
        if row.unavailable:
            parts.append("locked")
        elif row.limited_until:
            parts.append("rate-limited")
        summary = " · ".join(parts)
        return (Span(truncate(f" {summary}", room), theme.muted),)
