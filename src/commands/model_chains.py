"""View and edit the per-category mixture model chains.

The chains live as user config in `<omh-home>/routing/model-chains.json`
(`mixture_chain_overrides/v1`): the document replaces only the categories it
names and the shipped defaults keep serving the rest. This command is the
supported editing surface over that file:

* `omh model-chains` (bare, on a terminal) — the arrow-key picker: one row
  per category, left/right steps the head model, -/+ its effort, Enter saves.
  `omh model` is the same command under a shorter name. Off a terminal the
  bare form prints `show`.
* `omh model-chains show` — the current effective chain per category, with
  its origin (shipped default vs override) and the document status.
* `omh model-chains set <category> "model[:effort], model[:effort]"` — write
  one category's replacement chain; `--clear` returns it to the default.
* `omh model-chains interview` — walk every category with numbered choices
  (keep / shipped default / Ultrafast tier / custom entry) on a terminal.
* `omh model-chains provider set <id> <kind>` / `clear <id>` — record what
  one of this machine's providers serves, which is what reorders the chains
  above. `exclude <id>` leaves a linked provider out, `subscription <cli>`
  records a plan nothing on disk shows. `omh setup` asks none of this.

Editing the JSON file directly stays equally supported; every path converges
on the same validated document.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
import time

from ..catalogs.model_chain_table import CHAIN_SURFACE_PURPOSES, MODEL_DISPLAY_LABELS
from ..coding.data_handling_policy import (
    SENSITIVE_WORK_CHAIN_CLAIM_BOUNDARY,
    data_handling_filtered_chain,
)
from ..coding.model_contracts import contract_effort_option
from ..coding.model_routing import NON_GENERATIVE_MODEL_CLASS, REASONING_EFFORT_LADDER, model_class
from ..local_store import atomic_replace_text, atomic_write_text
from ..plugin_bundle.omh.hermes_delegation import (
    ANTIGRAVITY_ACP_TERMS_NOTICE,
    APPROX_PRICE_PER_MTOK,
    GEMINI_ROUTE_ANTIGRAVITY,
    GEMINI_ROUTE_IGNORED_STATUS,
    GEMINI_ROUTE_NOTICE,
    gemini_route_unavailable_notice,
    is_antigravity_acp_provider,
    gemini_route_choice,
    gemini_routes_linked,
    HERMES_MIXTURE_CATEGORY_CHAINS,
    MIXTURE_CATEGORY_ALIASES,
    _strict_json_loads,
    canonical_mixture_category,
    PROVIDER_FAMILY_VOCABULARY,
    PROVIDER_KIND_VOCABULARY,
    alias_is_served,
    chains_with_overrides,
    entitlement_shaped_chain,
    load_mixture_chain_overrides,
    load_model_provider_routes,
    effective_provider_entitlements,
    mixture_chain_overrides_path,
    model_provider_routes_path,
    is_provider_id_token,
    parse_mixture_chain_overrides,
    provider_entitlements_path,
    provider_family_for,
    routes_to_unknown_providers,
    split_unknown_routes,
    unknown_route_labels,
)
from ..plugin_bundle.omh.provider_detection import (
    GOOGLE_AI_ULTRA_GRANT_SECONDS,
    HERMES_PLUGIN_PROVIDER_KINDS,
    google_ai_ultra_grant_expiry,
)
from ..plugin_bundle.omh.model_chain_picker import (
    apply_picker_changes,
    chain_text,
    picker_rows,
    read_override_document,
)
from ..install.config_adapter import display_skin_selection, read_config
from ..skin_pack import effective_theme, read_launch_choice
from ..system.stdin_probe import stdin_is_tty
from ..tui.style import NO_COLOR, color_depth
from ..tui.terminal import background_from_colorfgbg
from ..tui.theme import DEFAULT_LAUNCH, LAUNCH_PRESETS, Theme, build_theme, with_launch_look, without_colour
from .common import _has_generic_failure_signal, _paths
from .language import language_from_env, normalize_language, tr
from .model_chain_picker import pick_chains_interactively

# From `quickstart`, not `setup`, for the reason `theme` gives: importing the
# parser module back here would close an import cycle.
from .quickstart import _use_color
from .theme_picker import picker_available

_ENTRY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
# A model id may carry a colon (`custom:cli-proxy`, an Ollama tag such as
# `qwen3:8b`), the same grammar the override document accepts.
_MODEL_ENTRY_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._/-]|:(?=[A-Za-z0-9])){0,127}$")
_CHAIN_EFFORTS = frozenset((*REASONING_EFFORT_LADDER, "none", "auto"))

# The Ultrafast-tier interview option: a chain member is offered its
# `<model>-ultrafast` speed variant when that token is a known model (shipped
# chains or the price table), so no variant is invented. Editorial offer, not
# a capability claim; the option is offered only when it changes the chain.
_KNOWN_MODEL_TOKENS = frozenset(APPROX_PRICE_PER_MTOK) | {
    model for chain in HERMES_MIXTURE_CATEGORY_CHAINS.values() for model, _ in chain
}
_ULTRAFAST_SWAPS = {
    model: f"{model}-ultrafast"
    for model in _KNOWN_MODEL_TOKENS
    if f"{model}-ultrafast" in _KNOWN_MODEL_TOKENS
}


def _parsechain_text(text: str) -> tuple[tuple[str, str], ...]:
    """Parse `model[:effort], model[:effort]` into chain entries or raise ValueError."""
    entries: list[tuple[str, str]] = []
    for piece in text.split(","):
        piece = piece.strip()
        if not piece:
            continue
        # The tail after the last colon is an effort only when it names one,
        # so `qwen3:8b` stays a model id and `custom:proxy:low` splits once.
        model, sep, effort = piece.rpartition(":")
        if not sep or effort.strip().casefold() not in _CHAIN_EFFORTS:
            model, effort = piece, ""
        model = model.strip()
        effort = effort.strip()
        if not _MODEL_ENTRY_RE.fullmatch(model):
            raise ValueError(f"{model!r} is not a plain model identifier")
        if effort and not _ENTRY_RE.match(effort):
            raise ValueError(f"{effort!r} is not a plain reasoning-effort token")
        entries.append((model, effort))
    if not entries:
        raise ValueError("a chain needs at least one `model[:effort]` entry")
    return tuple(entries)


def _write_document(omh_home, document: dict[str, object]) -> str:
    _, status = parse_mixture_chain_overrides(document)
    if status.startswith("invalid"):
        raise ValueError(status)
    path = mixture_chain_overrides_path(omh_home)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(document, indent=2, sort_keys=True) + "\n")
    return str(path)


MODEL_CHAIN_MIGRATION_SCHEMA_VERSION = "model_chain_migration/v1"


REVIEW_SPLIT_BACKUP_SUFFIX = ".pre-review-split"
# An unreadable document can still be told apart by whether it names `review` at all; nothing else is read from it.
_REVIEW_KEY_RE = re.compile(r'"review"\s*:')
# The name the plugin's reader gained with the split. An installed plugin whose `hermes_delegation.py` does not
# define it parses the override document with the old category set and drops every override in a migrated one.
_SPLIT_READER_MARKER = "MIXTURE_CATEGORY_ALIASES"


def review_split_gate(omh_home, hermes_home) -> str:
    """Why writing the split is unsafe on this machine now; "" when it is safe.

    Safe means every installed OMH plugin bundle (the root home's and each bot
    profile's, whoever installed it) has the reader that resolves review-deep,
    and no gateway still runs plugin code older than its bundle. One gate for
    `omh update` and every `omh model-chains` command. A Hermes CLI or TUI
    session started before the update keeps its old reader in memory until it
    is restarted; nothing on disk records it, so it is not checked here.
    """
    from ..install.skill_registration import hermes_profile_dirs
    from ..maintenance.hermes_gateway import stale_running_gateways

    if hermes_home is None:
        return "no Hermes home to check"
    home = Path(hermes_home)
    try:
        homes = [("default", home), *hermes_profile_dirs(home)]
        for name, profile_home in homes:
            plugin = profile_home / "plugins" / "omh"
            if not plugin.exists():
                continue
            try:
                reader = (plugin / "hermes_delegation.py").read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                return f"the OMH plugin in {name} cannot be read"
            if _SPLIT_READER_MARKER not in reader:
                return f"the OMH plugin in {name} is older than the review split"
        stale = stale_running_gateways(home)
    except OSError as exc:
        return f"the installed plugins could not be checked ({type(exc).__name__})"
    if stale:
        return "a Hermes gateway still runs the old OMH plugin (" + ", ".join(name for name, _ in stale) + ")"
    return ""


def _review_split_document(path) -> tuple[str, bytes, object]:
    """Read the override document for the split: (status, bytes read, parsed document or None).

    The status is `absent`, `invalid`, `not_needed` or `pending` (a valid document that names `review`); a symbolic
    link is read through, and its status says `symlink` only when the target is pending.
    """
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return "absent", b"", None
    except OSError:
        return "invalid", b"", None
    try:
        raw = _strict_json_loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return "invalid", data, None
    _overrides, status = parse_mixture_chain_overrides(raw)
    if status.startswith("invalid"):
        return "invalid", data, raw
    if not any(alias in raw["categories"] for alias in MIXTURE_CATEGORY_ALIASES):
        return "not_needed", data, raw
    return ("symlink" if path.is_symlink() else "pending"), data, raw


def _names_review(data: bytes, raw: object) -> bool:
    """Whether an invalid document carries a `review` key, so the warning about the split concerns it."""
    categories = raw.get("categories") if isinstance(raw, dict) else None
    if isinstance(categories, dict):
        return any(alias in categories for alias in MIXTURE_CATEGORY_ALIASES)
    return raw is None and bool(_REVIEW_KEY_RE.search(data.decode("utf-8", "replace")))


def review_split_pending(omh_home) -> bool:
    """True when a valid override document (a regular file) still names `review`: the split has something to write."""
    return _review_split_document(mixture_chain_overrides_path(omh_home))[0] == "pending"


def _every_chain_is_local(categories: dict[str, object]) -> bool:
    from ..plugin_bundle.omh.local_runtime import is_local_model_id

    models = [entry.get("model") for entries in categories.values() if isinstance(entries, list)
              for entry in entries if isinstance(entry, dict)]
    return bool(models) and all(is_local_model_id(model) for model in models)


def _keep_backup(path, data: bytes, mode: int) -> str:
    """Keep the document as it was before the split beside it; the path of the copy that holds these bytes.

    Written to a temp file and linked into place, so a backup is never half written. An existing backup with other
    bytes is an older original and stays; these bytes then get a timestamped name of their own.
    """
    import secrets
    import time

    backup = path.with_name(path.name + REVIEW_SPLIT_BACKUP_SUFFIX)
    tmp = path.with_name(f".{backup.name}.{os.getpid()}-{secrets.token_hex(8)}.tmp")
    descriptor = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode or 0o644)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
        try:
            os.link(tmp, backup)
        except FileExistsError:
            if backup.read_bytes() == data:
                return str(backup)
            backup = backup.with_name(f"{backup.name}.{time.strftime('%Y%m%d-%H%M%S')}")
            os.link(tmp, backup)
        return str(backup)
    finally:
        tmp.unlink()


def migrate_review_split(omh_home, hermes_home=None, *, unsafe: str | None = None) -> dict[str, object]:
    """Rewrite an override document that still names `review` (before the 2026-12-10 split).

    Once and idempotent. The person's `review` chain becomes `review-deep`
    unchanged and the `review` key goes. `review-wide` gets no override, so the
    shipped chain (ordered by this machine's providers when it is read) keeps
    applying and keeps following updates -- except when every chain the person
    set runs on a local model: then review-wide is a copy of their review-deep
    chain, so a local-only machine never gains a cloud lane. A `review-deep` or
    `review-wide` key already in the document is never overwritten.

    Nothing is written while `review_split_gate` (or the caller's `unsafe`
    reason) says an installed or running plugin cannot read the result: the
    status is then `deferred`. Before a write the document is kept as
    `model-chains.json.pre-review-split`, which a downgrade restores. The
    write keeps the file's mode and replaces nothing when the file changed
    since it was read. A symbolic link is read but never written through or
    replaced, and an unreadable or invalid document is left as it was; both
    are reported only when they name `review`. Until the write the reader
    resolves `review` to `review-deep` in memory, so routing is the same.
    """
    path = mixture_chain_overrides_path(omh_home)
    result: dict[str, object] = {
        "schema_version": MODEL_CHAIN_MIGRATION_SCHEMA_VERSION,
        "migration": "review_split",
        "path": str(path),
    }
    status, data, raw = _review_split_document(path)
    if status == "invalid":
        if not _names_review(data, raw):
            return {**result, "status": "not_needed"}
        reason = "invalid: unreadable JSON" if raw is None else parse_mixture_chain_overrides(raw)[1]
        return {**result, "status": "invalid", "reason": reason}
    if status != "pending":
        return {**result, "status": status}
    blocked = unsafe if unsafe is not None else review_split_gate(omh_home, hermes_home)
    if blocked:
        return {**result, "status": "deferred", "reason": blocked}
    assert isinstance(raw, dict)
    categories = raw["categories"]
    local_only = _every_chain_is_local(categories)
    aliases = [alias for alias in MIXTURE_CATEGORY_ALIASES if alias in categories]
    moved: dict[str, object] = {}
    kept: list[str] = []
    for alias in aliases:
        canonical = MIXTURE_CATEGORY_ALIASES[alias]
        entries = categories.pop(alias)
        if canonical in categories:
            kept.append(canonical)
        else:
            categories[canonical] = entries
            moved[canonical] = chain_text(tuple((e["model"], e.get("reasoning_effort", "")) for e in entries))
    if "review-wide" in categories:
        result["review_wide"] = "kept"
    elif local_only:
        categories["review-wide"] = [dict(entry) for entry in categories["review-deep"]]
        result["review_wide"] = "review-deep"
    else:
        wide = HERMES_MIXTURE_CATEGORY_CHAINS["review-wide"]
        entitlements, _status, _providers = effective_provider_entitlements(omh_home, hermes_home)
        if entitlements is not None:
            routes, _ = load_model_provider_routes(omh_home)
            wide = entitlement_shaped_chain(wide, entitlements, routes)
        result["review_wide"] = "shipped"
        result["review_wide_chain"] = chain_text(wide)
    text = json.dumps(raw, indent=2, sort_keys=True) + "\n"

    def unchanged() -> bool:
        try:
            return not path.is_symlink() and path.read_bytes() == data
        except OSError:
            return False

    try:
        if parse_mixture_chain_overrides(raw)[1].startswith("invalid"):
            raise ValueError("the migrated document did not validate")
        backup = _keep_backup(path, data, path.stat().st_mode & 0o7777)
        if not atomic_replace_text(path, text, guard=unchanged):
            return {**result, "status": "write_failed", "reason": "the file changed while it was being migrated"}
    except (OSError, ValueError) as exc:
        return {**result, "status": "write_failed", "reason": f"{type(exc).__name__}: {exc}"}
    return {**result, "status": "migrated", "removed": aliases, "moved": moved, "kept": sorted(set(kept)),
            "backup": backup}


def review_split_line(migration: dict[str, object], language: str = "en") -> str:
    """The one line that says what the review split moved; "" when nothing moved or nothing needs saying."""
    status = migration.get("status")
    if status == "symlink":
        return tr(language, "chain_split_symlink", path=migration["path"])
    if status == "deferred":
        return tr(language, "chain_split_deferred", reason=migration.get("reason", ""))
    if status == "invalid":
        return tr(language, "chain_split_invalid", path=migration["path"], reason=migration.get("reason", ""))
    if status == "write_failed":
        return tr(language, "chain_split_write_failed", path=migration["path"], reason=migration.get("reason", ""))
    if status != "migrated":
        return ""
    moved = migration.get("moved") or {}
    assert isinstance(moved, dict)
    wide = migration.get("review_wide")
    parts = [
        tr(language, "chain_split_deep_moved", chain=moved["review-deep"])
        if "review-deep" in moved
        else tr(language, "chain_split_deep_kept"),
        tr(language, "chain_split_wide_local") if wide == "review-deep"
        else tr(language, "chain_split_wide_shipped", chain=migration.get("review_wide_chain", "")) if wide == "shipped"
        else tr(language, "chain_split_wide_kept"),
    ]
    if migration.get("backup"):
        parts.append(tr(language, "chain_split_backup", backup=migration["backup"]))
    return tr(language, "chain_split_line", parts="; ".join(parts))


def _old_plugin_warning(omh_home, hermes_home, language: str = "en") -> str:
    """The warning after a write that names review-deep or review-wide while a plugin that cannot read them is live."""
    overrides_path = mixture_chain_overrides_path(omh_home)
    try:
        categories = _strict_json_loads(overrides_path.read_text(encoding="utf-8")).get("categories")
    except (OSError, UnicodeDecodeError, ValueError, RecursionError, AttributeError):
        return ""
    if not isinstance(categories, dict) or not {"review-deep", "review-wide"} & set(categories):
        return ""
    reason = review_split_gate(omh_home, hermes_home)
    return tr(language, "chain_split_old_plugin", reason=reason) if reason else ""


def _drop_category_aliases(categories: dict[str, object], category: str) -> None:
    """Remove the older names of `category` (`review` for review-deep), so the name just set is the one that applies."""
    for alias in [key for key, target in MIXTURE_CATEGORY_ALIASES.items() if target == category]:
        categories.pop(alias, None)


def _state(omh_home, hermes_home=None) -> dict[str, object]:
    overrides, status = load_mixture_chain_overrides(omh_home)
    entitlements, entitlement_status, providers = effective_provider_entitlements(omh_home, hermes_home)
    routes, routes_status = load_model_provider_routes(omh_home)
    chains = chains_with_overrides(overrides)
    categories = []
    for name, chain in chains.items():
        shaped = chain
        if entitlements is not None:
            shaped = entitlement_shaped_chain(chain, entitlements, routes)
        categories.append(
            {
                "category": name,
                "chain": [
                    {
                        "model": model,
                        "reasoning_effort": effort,
                        "served": (
                            alias_is_served(model, entitlements, routes)
                            if entitlements is not None
                            else True
                        ),
                    }
                    for model, effort in shaped
                ],
                "chain_text": chain_text(shaped),
                "origin": "override" if name in overrides else "default",
                "entitlement_shaped": shaped != chain,
            }
        )
    return {
        "schema_version": "model_chain_state/v1",
        "path": str(mixture_chain_overrides_path(omh_home)),
        "document_status": status,
        "entitlements_path": str(provider_entitlements_path(omh_home)),
        "entitlements_status": entitlement_status,
        "providers": [dict(row) for row in providers],
        # Providers whose kind names no model family: `gateway`, `unknown`,
        # or an id nothing on this machine records. The serving rule counts
        # every alias as served for such a provider, so on its own it can
        # only ever leave a chain in the order it already had. Resolved
        # through `provider_family_for` -- the one id -> family lookup this
        # surface has -- so the printed line cannot drift from a second copy
        # of the rule.
        "unplaced_providers": [
            row["id"]
            for row in providers
            if provider_family_for(str(row["id"]), entitlements) not in PROVIDER_FAMILY_VOCABULARY
        ],
        "routes_path": str(model_provider_routes_path(omh_home)),
        "routes_status": routes_status,
        # Routes to a provider neither recorded nor linked, each with its
        # effect: `chain` rows name an alias a chain names (demoted behind
        # every served entry); `dispatch` rows reach no chain and only
        # resolve a pinned dispatch, unchecked.
        "unserved_routes": [dict(row) for row in routes_to_unknown_providers(routes, entitlements, chains)],
        "categories": categories,
        **_google_state(entitlements, hermes_home),
    }


GOOGLE_AI_ULTRA_SIGN_IN = "`hermes model` -> Google -> Sign in with Google (AI Ultra)"
GOOGLE_AI_ULTRA_RENEWAL_NOTICE = (
    "Google AI Ultra plan: the sign-in lasts 7 days and does not renew on its own; "
    f"sign in again with {GOOGLE_AI_ULTRA_SIGN_IN} when it ends."
)


def _google_state(entitlements, hermes_home) -> dict[str, object]:
    """The Google route choice and the plan sign-in's renewal, when they apply.

    `gemini_route` appears when the plan is linked: which route serves the
    Gemini models, whether the operator chose it, and the notice when both
    routes are linked and nothing was chosen. `google_ai_ultra_grant` carries
    the 7-day grant's end (epoch seconds) when the plugin's store records it.
    """
    plan_ids, key_ids = gemini_routes_linked(entitlements)
    route, chosen = gemini_route_choice(entitlements)
    if not plan_ids and not (key_ids and chosen):
        return {}
    payload: dict[str, object] = {
        "gemini_route": {
            "route": route,
            "chosen": chosen,
            "plan_providers": list(plan_ids),
            "api_key_providers": list(key_ids),
            "notice": _gemini_route_notice(entitlements, route, chosen, plan_ids, key_ids),
        },
    }
    if not any(pid.casefold() not in HERMES_PLUGIN_PROVIDER_KINDS for pid in plan_ids):
        return payload
    expires_at = google_ai_ultra_grant_expiry(hermes_home)
    payload["google_ai_ultra_grant"] = {
        "expires_at": expires_at,
        "expired": expires_at is not None and expires_at <= int(time.time()),
        "lifetime_seconds": GOOGLE_AI_ULTRA_GRANT_SECONDS,
    }
    return payload


def _gemini_route_notice(entitlements, route: str, chosen: bool, plan_ids, key_ids) -> str:
    if route == GEMINI_ROUTE_ANTIGRAVITY:
        return gemini_route_unavailable_notice(entitlements, route)
    if plan_ids and key_ids:
        return "" if chosen else GEMINI_ROUTE_NOTICE
    if chosen and (plan_ids or key_ids):
        return gemini_route_unavailable_notice(entitlements, route)
    return ""


_GEMINI_ROUTE_LABELS = {
    "plan": "the Google AI Ultra plan",
    "api_key": "the Gemini API key",
    GEMINI_ROUTE_ANTIGRAVITY: "the Antigravity ACP plugin",
}


def _print_google_state(state: dict[str, object]) -> None:
    route = state.get("gemini_route")
    if not isinstance(route, dict):
        return
    if route.get("notice"):
        print("  " + str(route["notice"]))
    elif route.get("route") == GEMINI_ROUTE_ANTIGRAVITY or (
        route.get("api_key_providers") and route.get("plan_providers")
    ):
        label = _GEMINI_ROUTE_LABELS[str(route.get("route"))]
        print(f"  Gemini route: {label} (chosen with `omh model-chains provider gemini-route`)")
    if any(is_antigravity_acp_provider(pid) for pid in route.get("plan_providers") or ()):
        print("  " + ANTIGRAVITY_ACP_TERMS_NOTICE)
    if "google_ai_ultra_grant" not in state:
        return
    grant = state.get("google_ai_ultra_grant") or {}
    expires_at = grant.get("expires_at") if isinstance(grant, dict) else None
    if isinstance(expires_at, int):
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(expires_at))
        if grant.get("expired"):
            print(
                f"  Google AI Ultra plan: the 7-day sign-in ended {when}; the plan models fail until you "
                f"sign in again with {GOOGLE_AI_ULTRA_SIGN_IN}."
            )
        else:
            print(f"  {GOOGLE_AI_ULTRA_RENEWAL_NOTICE} This sign-in ends {when}.")
    else:
        print("  " + GOOGLE_AI_ULTRA_RENEWAL_NOTICE)


def _print_prompt_cache_hint(hermes_home) -> None:
    """One read-only hint when the main route's cache TTL is off or mis-set (config read only)."""
    from ..maintenance.prompt_cache_route import prompt_cache_hint_lines

    lines = prompt_cache_hint_lines(hermes_home)
    if lines:
        print("Prompt cache (read-only; `omh doctor` shows warmer stop reasons):")
        for line in lines:
            print(f"  {line}")


def _print_state(state: dict[str, object]) -> None:
    print("Current model chains (category -> effective order):")
    for row in state["categories"]:
        marker = " (override)" if row["origin"] == "override" else ""
        if row.get("entitlement_shaped"):
            marker += " (reordered by this machine's providers)"
        print(f"  {row['category']}: {row['chain_text']}{marker}")
    print(f"Overrides file: {state['path']} [{state['document_status']}]")
    print(f"Provider entitlements: {state['entitlements_path']} [{state['entitlements_status']}]")
    if str(state["entitlements_status"]).startswith(GEMINI_ROUTE_IGNORED_STATUS):
        # Said whether or not any provider is linked: the field is in the
        # operator's own record, so a machine with only recorded providers
        # needs the repair command too.
        print(
            "  " + str(state["entitlements_status"])[len("applied; "):] + "; fix it with "
            "`omh model-chains provider gemini-route plan|api-key|antigravity-acp|clear`"
        )
    if str(state["entitlements_status"]).startswith("invalid:"):
        # An invalid record yields no document: its kinds are dropped and a
        # linked row it excluded counts again. Said here, not left to the
        # bracketed status.
        print("  providers.json is ignored: its recorded kinds are dropped and any providers it excluded count again")
    linked = [row for row in state.get("providers", []) if row["source"] != "recorded"]
    if linked:
        print("Linked Hermes providers: " + ", ".join(f"{row['id']} ({row['source']})" for row in linked))
        unplaced = set(state.get("unplaced_providers", []))
        reordered = any(row.get("entitlement_shaped") for row in state["categories"])
        # Said only when it is the whole story: every provider this machine
        # holds is one whose kind names no family, and no category came out
        # reordered. A named multi-vendor family (`openrouter`, `opencode`)
        # leaves the chains unshaped too, but correctly -- it does serve
        # every family, and no answer would change that -- so a machine
        # holding one is not told to go and fix something. A route in
        # model-providers.json can shape a chain past a gateway kind, and
        # then the reordering is not doing nothing, so the line stays off.
        #
        # The command is the only way out named, because for this reader it
        # is the only one there is. Measured on a machine whose one provider
        # is a `providers.custom` block with an unknown host: the interview
        # ticks the row at its detected kind and writes `gateway`, and typing
        # the same id at the add prompt is refused as already recorded, so
        # neither path a person would take records a family. (Unticking it
        # and then re-entering it by name does work, but naming that here
        # would be teaching a workaround.) A `--yes`, `--json`, or non-TTY
        # setup asks nothing at all, and that install path overlaps heavily
        # with the machines that land here. `tests/test_custom_provider_hint`
        # pins the measurement: if the interview ever gains a way to record a
        # family for a detected row, revisit this sentence.
        if unplaced >= {str(row["id"]) for row in state.get("providers", [])} and not reordered:
            print("  none of these names a model family, so no chain is reordered. Record what one serves")
            print("  with `omh model-chains provider set <id> <kind>`.")
        _print_google_state(state)
    else:
        print("Linked Hermes providers: none found (a `hermes auth` login, a config provider, a provider plugin, or a key name counts)")
    routes_status = str(state.get("routes_status", ""))
    if routes_status.startswith("invalid:"):
        # An absent document is the common case and says nothing; an
        # invalid one silently drops every route, so it is named.
        print(f"Provider routes: {state.get('routes_path', '')} [{routes_status}] (ignored: every alias dispatches unchanged)")
    demoted, dispatch_only = split_unknown_routes(state.get("unserved_routes", []))
    if demoted:
        print(
            "Chain entries routed to a provider neither recorded nor linked: "
            + unknown_route_labels(demoted)
            + " (each sorts behind the served entries of every chain naming it)"
        )
    if dispatch_only:
        print(
            "Dispatch-only routes to a provider neither recorded nor linked: "
            + unknown_route_labels(dispatch_only)
            + " (no chain names these; a dispatch pinning one asks Hermes for a provider it is not linked to)"
        )
    print("Edit a category with `omh model-chains set <category> \"model[:effort], ...\"`,")
    print("walk all of them with `omh model-chains interview`, or edit the JSON directly.")


def _sensitive_state(state: dict[str, object]) -> dict[str, object]:
    """Re-shape the chain state for declared-sensitive work.

    Sensitivity arrives as the caller's `--sensitive` flag and nothing else;
    the gate never reads a message, a path, or a category name to decide it.
    Every category keeps its row even when nothing survives, because a
    category that vanished would read as one with no chain configured.
    """
    categories = state["categories"]
    assert isinstance(categories, list)
    shaped: list[dict[str, object]] = []
    for row in categories:
        chain = row["chain"]
        assert isinstance(chain, list)
        report = data_handling_filtered_chain(
            [str(entry["model"]) for entry in chain],
            work_is_sensitive=True,
        )
        permitted = set(report["chain"])
        kept = [entry for entry in chain if str(entry["model"]) in permitted]
        shaped.append(
            {
                **row,
                "chain": kept,
                "chain_text": chain_text(
                    tuple((str(entry["model"]), str(entry["reasoning_effort"])) for entry in kept)
                ),
                "data_handling": report,
            }
        )
    empty = [str(row["category"]) for row in shaped if not row["chain"]]
    return {
        **state,
        "categories": shaped,
        "work_is_sensitive": True,
        "categories_with_no_permitted_model": empty,
        "claim_boundary": SENSITIVE_WORK_CHAIN_CLAIM_BOUNDARY,
    }


def _print_sensitive_state(state: dict[str, object]) -> None:
    print("Model chains for work declared sensitive (category -> permitted order):")
    categories = state["categories"]
    assert isinstance(categories, list)
    for row in categories:
        report = row["data_handling"]
        assert isinstance(report, dict)
        summary = report["summary"]
        assert isinstance(summary, dict)
        text = row["chain_text"] or "(no model in this chain has a permitting documented policy)"
        print(f"  {row['category']}: {text}")
        for excluded in report["excluded"]:
            print(f"    excluded {excluded['model']}: {excluded['verdict']} ({excluded['reason']})")
    empty = state["categories_with_no_permitted_model"]
    assert isinstance(empty, list)
    if empty:
        print("Categories with nothing left to route sensitive work to: " + ", ".join(empty))
    print(str(state["claim_boundary"]))


def _sensitive_chain_exit_code(state: object) -> int:
    """0 only when every category still has a model declared-sensitive work may use.

    1 when at least one category was emptied. A wrapper reading only the
    status must not start declared-sensitive work against a chain the gate
    emptied, and an empty chain is the concrete finding: there is no
    recoverable lane in which "nothing is permitted" is a normal result. A
    plain `show` never sets the key, so it keeps returning 0.

    Generic failure signals -- a refused or interrupted run, or a unit
    carrying a failure kind -- are never success either, so this mapper
    cannot be passed by ignoring them.
    """
    summary, failed = _has_generic_failure_signal(state)
    return 1 if failed or summary.get("categories_with_no_permitted_model") else 0


def _language(args: argparse.Namespace) -> str:
    """The output language `--language` or OMH_LANG names; English for one this build does not know."""
    raw = getattr(args, "language", None)
    try:
        return normalize_language(raw) if raw else language_from_env()
    except ValueError:
        return "en"


def _migrated_state(paths, language: str = "en") -> tuple[dict[str, object], str]:
    """Run the review split, then read the state; the payload names a migration only when it has something to say."""
    migration = migrate_review_split(paths.omh_home, paths.hermes_home)
    state = _state(paths.omh_home, paths.hermes_home)
    line = review_split_line(migration, language)
    if line:
        state["migration"] = migration
    return state, line


def cmd_model_chains_show(args: argparse.Namespace) -> int:
    paths = _paths(args)
    state, migration_line = _migrated_state(paths, _language(args))
    sensitive = bool(getattr(args, "sensitive", False))
    if sensitive:
        state = _sensitive_state(state)
    if migration_line and not getattr(args, "json", False):
        print(migration_line)
    if getattr(args, "json", False):
        print(json.dumps(state, ensure_ascii=True, separators=(",", ":"), sort_keys=True))
    elif sensitive:
        _print_sensitive_state(state)
    else:
        _print_state(state)
        _print_prompt_cache_hint(paths.hermes_home)
    return _sensitive_chain_exit_code(state)


def cmd_model_chains_set(args: argparse.Namespace) -> int:
    paths = _paths(args)
    omh_home = paths.omh_home
    # `review` (before the 2026-12-10 split) names review-deep.
    category = canonical_mixture_category(args.category)
    if not category:
        print(
            f"omh: unknown category {str(args.category)!r}; choose one of "
            + ", ".join(HERMES_MIXTURE_CATEGORY_CHAINS),
            file=sys.stderr,
        )
        return 2
    migration = migrate_review_split(omh_home, paths.hermes_home)
    # A deferred split writes nothing; `set` still writes the one category named, and warns below if that leaves the
    # file unreadable to a plugin still live.
    migration_line = "" if migration.get("status") == "deferred" else review_split_line(migration, _language(args))
    if migration_line and not getattr(args, "json", False):
        print(migration_line)
    document = read_override_document(omh_home)
    categories = document["categories"]
    assert isinstance(categories, dict)
    _drop_category_aliases(categories, category)
    if args.clear:
        categories.pop(category, None)
    else:
        if not args.chain:
            print("omh: set needs a chain (`model[:effort], ...`) or --clear", file=sys.stderr)
            return 2
        try:
            entries = _parsechain_text(" ".join(args.chain))
        except ValueError as exc:
            print(f"omh: {exc}", file=sys.stderr)
            return 2
        # Shape is not enough here. A chain entry is a model that will be
        # handed a coding unit, and a non-generative model answers typed
        # questions instead of writing code, so it can never be one. Refused
        # before the document is written, like every other refusal above.
        refused = next(
            (model for model, _effort in entries if model_class(model) == NON_GENERATIVE_MODEL_CLASS),
            "",
        )
        if refused:
            print(
                f"omh: {refused!r} is a {NON_GENERATIVE_MODEL_CLASS} model "
                "(it answers typed questions and cannot write code) and cannot join a model chain",
                file=sys.stderr,
            )
            return 2
        categories[category] = [
            {"model": model, "reasoning_effort": effort} for model, effort in entries
        ]
    try:
        path = _write_document(omh_home, document)
    except ValueError as exc:
        print(f"omh: refused to write an invalid document: {exc}", file=sys.stderr)
        return 2
    state = _state(omh_home, paths.hermes_home)
    if migration_line:
        state["migration"] = migration
    if getattr(args, "json", False):
        print(json.dumps(state, ensure_ascii=True, separators=(",", ":"), sort_keys=True))
    else:
        row = next(r for r in state["categories"] if r["category"] == category)
        print(f"{category}: {row['chain_text']} ({row['origin']})")
        print(f"Written to {path}. New delegations use this order; running children keep theirs.")
    warning = _old_plugin_warning(omh_home, paths.hermes_home, _language(args))
    if warning:
        print(warning, file=sys.stderr)
    return 0


def _picker_theme(paths) -> tuple[Theme, str]:
    """The OMH TUI's theme as it opens, and the depth stdout paints at, so the picker matches it.

    The skin is `effective_theme`'s (the theme saved under the OMH home, else an
    OMH palette `display.skin` names, else the default), measured against a
    light background `COLORFGBG` names (None: the palette's own dark one
    stands in, as `omh hud` does), in the launch look saved beside it (the
    default look for none or a name the TUI does not have). At the `NO_COLOR`
    depth the theme carries no colour. A Hermes config it cannot read names no
    skin, as in `omh hud`, so the picker still opens.
    """
    try:
        hermes_skin = display_skin_selection(read_config(paths.hermes_config_path))
    except (OSError, UnicodeDecodeError):
        hermes_skin = ""
    skin, _source = effective_theme(paths.omh_home, hermes_skin)
    background = background_from_colorfgbg(os.environ)
    saved = read_launch_choice(paths.omh_home)
    look = saved if saved in LAUNCH_PRESETS else DEFAULT_LAUNCH
    theme = with_launch_look(build_theme(skin, background), skin, background, look)
    depth = color_depth(os.environ, sys.stdout.isatty())
    return (without_colour(theme) if depth == NO_COLOR else theme), depth


def cmd_model_chains_pick(args: argparse.Namespace) -> int:
    """Bare `omh model-chains` picks interactively; anything else prints `show`.

    The split is the theme command's: `show` is the scriptable surface and
    stays byte-predictable, the bare form is what a person types to SEE the
    chains and move them. `--json` and any non-terminal end degrade the bare
    form to the same listing.
    """
    if getattr(args, "json", False) or not picker_available():
        return cmd_model_chains_show(args)
    paths = _paths(args)
    omh_home = paths.omh_home
    migration_line = review_split_line(migrate_review_split(omh_home, paths.hermes_home), _language(args))
    if migration_line:
        print(migration_line)
    payload = picker_rows(
        omh_home,
        hermes_home=paths.hermes_home,
        labels=MODEL_DISPLAY_LABELS,
        purposes=CHAIN_SURFACE_PURPOSES,
        contract_option=contract_effort_option,
    )
    theme, depth = _picker_theme(paths)
    changes = pick_chains_interactively(payload, use_color=_use_color(), theme=theme, depth=depth)
    if changes is None:
        print(f"Cancelled; {payload['path']} was not changed.")
        return 0
    if not changes:
        print("No changes.")
        return 0
    result = apply_picker_changes(
        omh_home, changes, hermes_home=paths.hermes_home, contract_option=contract_effort_option
    )
    if "error" in result:
        print(f"omh: did not save: {result['error']}", file=sys.stderr)
        return 2
    if result.get("warning"):
        print(f"omh: warning: {result['warning']}", file=sys.stderr)
    category_count = len(result.get("categories_changed", []))
    identity_count = len(result.get("identities_changed", []))
    if identity_count == 0:
        print(f"Saved {category_count} categor{'y' if category_count == 1 else 'ies'} to {result['path']}.")
    else:
        parts = []
        if category_count:
            parts.append(f"{category_count} categor{'y' if category_count == 1 else 'ies'}")
        parts.append(f"{identity_count} custom identit{'y' if identity_count == 1 else 'ies'}")
        print(f"Saved {' and '.join(parts)}.")
    _print_state(_state(omh_home, paths.hermes_home))
    warning = _old_plugin_warning(omh_home, paths.hermes_home, _language(args))
    if warning:
        print(warning, file=sys.stderr)
    return 0


def _ultrafast_variant(
    chain: tuple[tuple[str, str], ...],
) -> tuple[tuple[str, str], ...] | None:
    swapped = tuple((_ULTRAFAST_SWAPS.get(model, model), effort) for model, effort in chain)
    return swapped if swapped != chain else None


def _stdin_is_tty() -> bool:
    return stdin_is_tty()


def model_chains_interview(paths, language: str = "en") -> int:
    """Numbered per-category interview on a terminal.

    Non-interactive callers (agents, pipes) get a refusal that names the
    scriptable path instead of a hanging prompt.

    Takes resolved paths rather than the parsed args so the interactive
    `omh setup` wizard can offer the same walk inline, exactly the way
    `category_maestro_interview` serves the Maestro lane's category dial.
    """
    if not _stdin_is_tty():
        print(
            "omh: interview needs a terminal; use `omh model-chains show` and "
            "`omh model-chains set <category> \"model[:effort], ...\"` instead.",
            file=sys.stderr,
        )
        return 2
    omh_home = paths.omh_home
    migration_line = review_split_line(migrate_review_split(omh_home, paths.hermes_home), language)
    if migration_line:
        print(migration_line)
    overrides, _ = load_mixture_chain_overrides(omh_home)
    document = read_override_document(omh_home)
    categories = document["categories"]
    assert isinstance(categories, dict)
    print("Model chain interview — Enter keeps the current order.")
    changed = 0
    for name, default_chain in HERMES_MIXTURE_CATEGORY_CHAINS.items():
        current = overrides.get(name, default_chain)
        options: list[tuple[str, tuple[tuple[str, str], ...] | None]] = [
            (f"keep current: {chain_text(current)}", current),
        ]
        if current != default_chain:
            options.append((f"shipped default: {chain_text(default_chain)}", default_chain))
        ultrafast = _ultrafast_variant(current)
        if ultrafast is not None:
            options.append((f"Ultrafast tier: {chain_text(ultrafast)}", ultrafast))
        options.append(("custom entry (`model[:effort], ...`)", None))
        print(f"\n[{name}]")
        for index, (label, _chain) in enumerate(options, start=1):
            print(f"  {index}) {label}")
        raw = input(f"choose 1-{len(options)} [1]: ").strip() or "1"
        try:
            pick = int(raw)
        except ValueError:
            pick = 0
        if not 1 <= pick <= len(options):
            print("  unrecognized choice; keeping current")
            continue
        label, selected = options[pick - 1]
        if selected is None:
            custom = input("  chain: ").strip()
            try:
                selected = _parsechain_text(custom)
            except ValueError as exc:
                print(f"  {exc}; keeping current")
                continue
        if selected == current:
            continue
        if selected == default_chain:
            categories.pop(name, None)
        else:
            categories[name] = [
                {"model": model, "reasoning_effort": effort} for model, effort in selected
            ]
        changed += 1
    if not changed:
        print("\nNo changes.")
        return 0
    try:
        path = _write_document(omh_home, document)
    except ValueError as exc:
        print(f"omh: refused to write an invalid document: {exc}", file=sys.stderr)
        return 2
    print(f"\nSaved {changed} categor{'y' if changed == 1 else 'ies'} to {path}.")
    _print_state(_state(omh_home, paths.hermes_home))
    warning = _old_plugin_warning(omh_home, paths.hermes_home, language)
    if warning:
        print(warning, file=sys.stderr)
    return 0


def cmd_model_chains_interview(args: argparse.Namespace) -> int:
    return model_chains_interview(_paths(args), _language(args))


def _provider_kind_error(kind: str) -> str:
    return (
        f"omh: unknown provider kind {kind!r}; choose one of "
        + ", ".join(PROVIDER_KIND_VOCABULARY)
    )


def cmd_model_chains_provider_set(args: argparse.Namespace) -> int:
    """Record what one provider serves. A kind outside the
    vocabulary is refused by name rather than recorded: an unresolvable kind
    is the exact state the `model-chains show` hint exists to make visible,
    so writing one from a typo would manufacture it.
    """
    paths = _paths(args)
    provider_id = str(args.provider)
    kind = str(args.kind)
    if not is_provider_id_token(provider_id):
        print(f"omh: {provider_id!r} is not a plain provider identifier", file=sys.stderr)
        return 2
    if kind not in PROVIDER_KIND_VOCABULARY:
        print(_provider_kind_error(kind), file=sys.stderr)
        return 2
    return _report_provider_record(args, paths.omh_home, provider_id, kind)


def cmd_model_chains_provider_subscription(args: argparse.Namespace) -> int:
    """Record that a coding CLI's subscription is held, which nothing on disk can show."""
    from .provider_entitlements import record_subscription_cli

    payload = record_subscription_cli(_paths(args), str(args.cli), held=not args.remove)
    if args.json:
        print(json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True))
    elif payload["status"] == "refused_invalid_document":
        print(f"omh: {payload['path']} is not readable [{payload['document_status']}]; fix or delete it first", file=sys.stderr)
    else:
        print(f"{args.cli} subscription {'recorded' if payload['held'] else 'not recorded'} in {payload['path']}")
        if seed := payload.get("dispatch_model"):
            print({
                "seeded": f"Claude Code dispatches now use {seed['model']}; change it in {seed['path']}",
                "already_present": f"Claude Code dispatches keep using {seed['model']}, your choice in {seed['path']}",
            }.get(seed["status"], f"The model for Claude Code dispatches was not changed: {seed['path']} is not readable; fix or delete it, then run this again"))
    return 2 if payload["status"] == "refused_invalid_document" else 0


def cmd_model_chains_provider_clear(args: argparse.Namespace) -> int:
    """Remove one provider from the record (`clear`) or leave a linked one out (`exclude`)."""
    paths = _paths(args)
    provider_id = str(args.provider)
    if not is_provider_id_token(provider_id):
        print(f"omh: {provider_id!r} is not a plain provider identifier", file=sys.stderr)
        return 2
    return _report_provider_record(args, paths.omh_home, provider_id, args.recorded_kind)


def _report_provider_record(args: argparse.Namespace, omh_home, provider_id: str, kind: str | None) -> int:
    from .provider_entitlements import record_provider_kind

    payload = record_provider_kind(omh_home, provider_id, kind)
    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True))
    status = str(payload["status"])
    if status == "refused_invalid_document":
        # Never silently discard an operator document a script has not read.
        if not getattr(args, "json", False):
            print(
                f"omh: {payload['path']} is not readable as a provider record "
                f"[{payload['document_status']}]; fix or delete it first",
                file=sys.stderr,
            )
        return 2
    if not getattr(args, "json", False):
        if status == "unchanged":
            print(f"{provider_id} already recorded as expected in {payload['path']}; nothing written")
        elif status == "cleared":
            print(f"Cleared {provider_id} from {payload['path']}; this machine's own providers count it again")
        elif kind == "excluded":
            print(f"Left {provider_id} out in {payload['path']}; `omh model-chains provider clear {provider_id}` counts it again")
        else:
            print(f"Recorded {provider_id} as {kind} in {payload['path']}; `omh model-chains show` prints the effect")
    return 0


def cmd_model_chains_provider_gemini_route(args: argparse.Namespace) -> int:
    """Record which Google route serves the Gemini models when both are linked."""
    from .provider_entitlements import record_gemini_route

    paths = _paths(args)
    route = None if args.route == "clear" else str(args.route).replace("-", "_")
    payload = record_gemini_route(paths.omh_home, route)
    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True))
    status = str(payload["status"])
    if status == "refused_invalid_document":
        if not getattr(args, "json", False):
            print(
                f"omh: {payload['path']} is not readable as a provider record "
                f"[{payload['document_status']}]; fix or delete it first",
                file=sys.stderr,
            )
        return 2
    if not getattr(args, "json", False):
        if status == "unchanged":
            print(f"Gemini route already {args.route} in {payload['path']}; nothing written")
        elif status == "cleared":
            print(f"Cleared the Gemini route from {payload['path']}; the Google AI Ultra plan serves the Gemini models when both are linked")
        else:
            when = "when it is linked" if route == GEMINI_ROUTE_ANTIGRAVITY else "when both are linked"
            print(f"Recorded the Gemini route in {payload['path']}: {_GEMINI_ROUTE_LABELS[str(route)]} serves the Gemini models {when}")
        if route == GEMINI_ROUTE_ANTIGRAVITY:
            print(ANTIGRAVITY_ACP_TERMS_NOTICE)
    return 0


_PRESET_NAMES = ("local-only", "hybrid-saver")
_HEAVY_PRESET_CATEGORIES = frozenset(
    {
        "ultrabrain",
        "architect",
        "deep",
        "deep-work",
        "capable",
        "unspecified-high",
        "visual-engineering",
        "artistry",
        "forensics",
        "review-deep",
        "review-wide",
        "synthesize",
    }
)
_FAST_PRESET_CATEGORIES = frozenset(
    {
        "quick",
        "simple-work",
        "writing",
        "unspecified-low",
        "swarm",
    }
)


def _validate_preset_model(model: str, flag_name: str) -> str:
    cleaned = str(model or "").strip()
    if not cleaned or not _MODEL_ENTRY_RE.fullmatch(cleaned):
        raise ValueError(f"{flag_name} {model!r} is not a plain model identifier")
    _head, sep, tail = cleaned.rpartition(":")
    if sep and tail.casefold() in _CHAIN_EFFORTS:
        raise ValueError(
            f"{flag_name} {model!r} looks like it carries a trailing ':{tail}' effort token; pass the model id only"
        )
    if model_class(cleaned) == NON_GENERATIVE_MODEL_CLASS:
        raise ValueError(f"{cleaned!r} is a non-generative model and cannot be placed in coding chains")
    return cleaned


def _effort_for_preset_model(model: str, preferred_effort: str) -> str:
    from ..plugin_bundle.omh.local_model_profiles import local_model_profile

    profile = local_model_profile(model)
    if not profile.get("supports_reasoning_effort", True):
        return ""
    allowed = tuple(profile.get("allowed_efforts") or ())
    if not preferred_effort:
        return ""
    if allowed and preferred_effort not in allowed:
        return _clamp_preset_effort(preferred_effort, allowed)
    return preferred_effort


def _preset_effort_rank(effort: str) -> int:
    """Position on the weakest-to-strongest ladder; `none` sits with `off`."""
    canonical = "off" if effort == "none" else effort
    return REASONING_EFFORT_LADDER.index(canonical) if canonical in REASONING_EFFORT_LADDER else -1


def _clamp_preset_effort(preferred_effort: str, allowed: tuple[str, ...]) -> str:
    """Closest allowed rung at or below the preferred one, else the weakest rung above it.

    Falling back to the first listed rung turned a `high` request on a model
    that caps at `medium` (Nemotron 3 Super lists `none, low, medium`) into
    `none`, which switched reasoning off on every heavy lane.
    """
    wanted = _preset_effort_rank(preferred_effort)
    ranked = sorted((rank, effort) for effort in allowed if (rank := _preset_effort_rank(effort)) >= 0)
    if not ranked:
        return allowed[0]
    at_or_below = [effort for rank, effort in ranked if rank <= wanted]
    return at_or_below[-1] if at_or_below else ranked[0][1]


def build_local_preset_overrides(
    preset: str,
    *,
    local_model: str,
    fast_model: str = "",
    cloud_model: str = "",
) -> dict[str, list[dict[str, str]]]:
    """Build per-category chain overrides for ``local-only`` or ``hybrid-saver`` presets."""
    if preset not in _PRESET_NAMES:
        raise ValueError(f"unknown preset {preset!r}; choose one of {', '.join(_PRESET_NAMES)}")
    if preset == "local-only" and cloud_model.strip():
        raise ValueError("--cloud-model is only valid with the 'hybrid-saver' preset")
    primary_local = _validate_preset_model(local_model, "--local-model")
    fast_local = _validate_preset_model(fast_model, "--fast-model") if fast_model.strip() else primary_local
    from ..plugin_bundle.omh.local_model_profiles import local_model_profile

    heavy_local_effort = _effort_for_preset_model(primary_local, "high")
    fast_local_effort = _effort_for_preset_model(fast_local, "low")
    capable_effort = local_model_profile(primary_local).get("capable_effort", heavy_local_effort)

    def local_entry_for(category: str) -> dict[str, str]:
        if category in _FAST_PRESET_CATEGORIES:
            model, effort = fast_local, fast_local_effort
        else:
            model = primary_local
            effort = capable_effort if category == "capable" else heavy_local_effort
        return {"model": model, "reasoning_effort": effort} if effort else {"model": model}

    if preset == "local-only":
        return {category: [local_entry_for(category)] for category in HERMES_MIXTURE_CATEGORY_CHAINS}

    overrides: dict[str, list[dict[str, str]]] = {}
    # hybrid-saver (Architect/Editor + Lead/Worker): cloud frontier leads heavy
    # reasoning/review lanes; local model leads fast/routine lanes at $0 with
    # cloud escalation fallback.
    explicit_cloud = _validate_preset_model(cloud_model, "--cloud-model") if cloud_model.strip() else ""
    for category, shipped_chain in HERMES_MIXTURE_CATEGORY_CHAINS.items():
        head_model, head_effort = shipped_chain[0] if shipped_chain else ("claude-opus-5-6", "high")
        if explicit_cloud:
            cloud_entry_model = explicit_cloud
            desired_cloud_effort = "high" if category in _HEAVY_PRESET_CATEGORIES else "low"
            cloud_entry_effort = _effort_for_preset_model(explicit_cloud, desired_cloud_effort)
        else:
            cloud_entry_model = head_model
            cloud_entry_effort = head_effort or ("high" if category in _HEAVY_PRESET_CATEGORIES else "low")
        cloud_entry = {"model": cloud_entry_model}
        if cloud_entry_effort:
            cloud_entry["reasoning_effort"] = cloud_entry_effort

        local_entry = local_entry_for(category)
        if local_entry["model"].casefold() == cloud_entry_model.casefold():
            overrides[category] = [local_entry] if category in _FAST_PRESET_CATEGORIES else [cloud_entry]
        elif category in _FAST_PRESET_CATEGORIES:
            overrides[category] = [local_entry, cloud_entry]
        else:
            overrides[category] = [cloud_entry, local_entry]
    return overrides


def cmd_model_chains_preset(args: argparse.Namespace) -> int:
    """Apply a zero-config local or hybrid (Architect/Editor) mixture chain preset."""
    paths = _paths(args)
    preset = str(args.preset)
    try:
        categories = build_local_preset_overrides(
            preset,
            local_model=str(args.local_model or ""),
            fast_model=str(getattr(args, "fast_model", "") or ""),
            cloud_model=str(getattr(args, "cloud_model", "") or ""),
        )
    except ValueError as exc:
        print(f"omh: {exc}", file=sys.stderr)
        return 2

    document: dict[str, object] = {
        "schema_version": "mixture_chain_overrides/v1",
        "categories": categories,
    }
    _, validation_status = parse_mixture_chain_overrides(document)
    if validation_status.startswith("invalid"):
        print(f"omh: refused invalid preset document: {validation_status}", file=sys.stderr)
        return 2
    if getattr(args, "dry_run", False):
        payload = {"status": "dry_run", "preset": preset, "categories": categories}
        if getattr(args, "json", False):
            print(json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True))
        else:
            print(f"Dry run for preset '{preset}' ({len(categories)} categories); nothing written.")
        return 0
    try:
        path = _write_document(paths.omh_home, document)
    except ValueError as exc:
        print(f"omh: refused to write an invalid preset document: {exc}", file=sys.stderr)
        return 2
    from ..plugin_bundle.omh.local_model_profiles import local_model_profile

    local_profile_info = local_model_profile(str(args.local_model or ""))
    local_guidance = {
        "local_model": str(args.local_model or "").strip(),
        "family": local_profile_info.get("family"),
        "min_recommended_ctx": local_profile_info.get("min_recommended_ctx"),
        "tool_parsers": local_profile_info.get("tool_parsers") or {},
        "reasoning_parsers": local_profile_info.get("reasoning_parsers") or {},
        "recommend_omh_lsp": True,
        "notes": local_profile_info.get("notes") or "",
    }
    if getattr(args, "json", False):
        payload = {
            "status": "applied",
            "preset": preset,
            "path": path,
            "category_count": len(categories),
            "local_guidance": local_guidance,
        }
        print(json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True))
    else:
        print(f"Applied '{preset}' preset across {len(categories)} categories in {path}.")
        vllm_tool = (local_guidance["tool_parsers"] or {}).get("vllm") or "auto"
        vllm_reason = (local_guidance["reasoning_parsers"] or {}).get("vllm") or "none"
        print(
            f"Local serving hint ({local_guidance['local_model']}): "
            f"min_ctx={local_guidance['min_recommended_ctx']}, "
            f"vllm_parsers=(tool:{vllm_tool}, reasoning:{vllm_reason}), "
            f"enable omh-lsp (plugins.entries.omh.settings.lsp_tools: true) for local refactoring."
        )
        _print_state(_state(paths.omh_home, paths.hermes_home))
    warning = _old_plugin_warning(paths.omh_home, paths.hermes_home, _language(args))
    if warning:
        print(warning, file=sys.stderr)
    return 0


def _add_model_chains_commands(sub) -> None:
    chains = sub.add_parser(
        "model-chains",
        aliases=["model"],
        help="View and edit the per-category mixture model chains (routing, fallback, HUD labels).",
    )
    chains.add_argument("--json", action="store_true", help="Print the machine-readable state payload.")
    chains.set_defaults(func=cmd_model_chains_pick, model_chains_command=None)
    chains_sub = chains.add_subparsers(dest="model_chains_command")

    show = chains_sub.add_parser("show", help="Show the effective chain per category and its origin.")
    show.add_argument("--json", action="store_true", help="Print the machine-readable state payload.")
    show.add_argument(
        "--sensitive",
        action="store_true",
        help=(
            "Declare the work sensitive: drop every model whose contract does not document a "
            "permitting data-handling default, naming each exclusion (a model of unknown policy "
            "is excluded, never silently kept). Exits 1 if a category is left with no model."
        ),
    )
    show.set_defaults(func=cmd_model_chains_show)

    set_cmd = chains_sub.add_parser("set", help="Replace one category's chain (or --clear it back to the default).")
    set_cmd.add_argument(
        "category", help="Mixture category name (e.g. quick, architect; `review` means review-deep)."
    )
    set_cmd.add_argument("chain", nargs="*", help='Replacement chain: "model[:effort], model[:effort], ..."')
    set_cmd.add_argument("--clear", action="store_true", help="Remove the override so the shipped default applies again.")
    set_cmd.add_argument("--json", action="store_true", help="Print the machine-readable state payload.")
    set_cmd.set_defaults(func=cmd_model_chains_set)

    interview = chains_sub.add_parser(
        "interview",
        help="Walk every category with numbered choices (keep / default / Ultrafast / custom).",
    )
    interview.set_defaults(func=cmd_model_chains_interview)

    # The provider record lives beside the chains because it is what reorders
    # them, and `show` already prints it.
    provider = chains_sub.add_parser(
        "provider",
        help="Record what this machine's providers serve, or leave one out.",
    )
    provider_sub = provider.add_subparsers(dest="model_chains_provider_command", required=True)

    provider_set = provider_sub.add_parser("set", help="Record one provider id as serving one model family.")
    provider_set.add_argument("provider", help="Provider id as Hermes names it (a `providers.<id>` key).")
    provider_set.add_argument("kind", help="One of: " + ", ".join(PROVIDER_KIND_VOCABULARY))
    provider_set.add_argument("--json", action="store_true", help="Print the machine-readable result payload.")
    provider_set.set_defaults(func=cmd_model_chains_provider_set)

    for name, kind, text in (
        ("exclude", "excluded", "Leave a provider Hermes is linked to out of model routing."),
        ("clear", None, "Drop one provider's record or exclusion, so detection decides again."),
    ):
        verb = provider_sub.add_parser(name, help=text)
        verb.add_argument("provider", help="Provider id as `omh model-chains show` prints it.")
        verb.add_argument("--json", action="store_true", help="Print the machine-readable result payload.")
        verb.set_defaults(func=cmd_model_chains_provider_clear, recorded_kind=kind)

    subscription = provider_sub.add_parser("subscription", help="Record a coding CLI subscription you hold; nothing on disk shows it.")
    subscription.add_argument("cli", choices=("claude-code",), help="The CLI whose subscription you hold.")
    subscription.add_argument("--remove", action="store_true", help="Record that you do not hold it.")
    subscription.add_argument("--json", action="store_true", help="Print the machine-readable result payload.")
    subscription.set_defaults(func=cmd_model_chains_provider_subscription)

    gemini_route = provider_sub.add_parser(
        "gemini-route",
        help="Pick which Google route serves the Gemini models when both are linked "
        "(the Google AI Ultra plan or a Gemini API key; unset uses the plan).",
    )
    gemini_route.add_argument("route", choices=("plan", "api-key", "antigravity-acp", "clear"), help="plan, api-key, antigravity-acp (the opt-in Hermes provider plugin), or clear (back to the default, the plan).")
    gemini_route.add_argument("--json", action="store_true", help="Print the machine-readable result payload.")
    gemini_route.set_defaults(func=cmd_model_chains_provider_gemini_route)

    preset_cmd = chains_sub.add_parser(
        "preset",
        help="Apply a local-only ($0) or hybrid-saver (cloud architect + local worker) chain preset.",
    )
    preset_cmd.add_argument("preset", choices=_PRESET_NAMES, help="Preset name: local-only or hybrid-saver.")
    preset_cmd.add_argument("--local-model", required=True, help="Primary local model id (e.g. qwen4:35b-a3b, gemma4:31b).")
    preset_cmd.add_argument("--fast-model", default="", help="Optional smaller/faster local model for quick/routine lanes.")
    preset_cmd.add_argument("--cloud-model", default="", help="Optional cloud frontier model for hybrid-saver heavy lanes.")
    preset_cmd.add_argument("--dry-run", action="store_true", help="Print the preset without writing model-chains.json.")
    preset_cmd.add_argument("--json", action="store_true", help="Print the machine-readable result payload.")
    preset_cmd.set_defaults(func=cmd_model_chains_preset)
