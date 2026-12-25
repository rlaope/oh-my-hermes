"""The one writer of `<omh-home>/routing/providers.json`.

`omh model-chains provider set|exclude|clear|subscription|gemini-route` is the
only way in besides hand-editing the file; `omh setup` asks nothing about it.

Every one goes through `write_provider_entitlements` here, which validates with
`parse_provider_entitlements` -- the reader's own rules, not a second copy --
before anything reaches disk. A document this module refuses to write is
exactly a document the reader would refuse to apply, so the two cannot drift
into a state where a write succeeds and the record is silently ignored.
"""

from __future__ import annotations

import json
from typing import Any

from ..coding.fanout_dispatch import DISPATCH_MODEL_PREFERENCE_SCHEMA_VERSION, dispatch_model_preferences_path
from ..local_store import atomic_write_text
from ..plugin_bundle.omh.hermes_delegation import (
    GEMINI_ROUTE_CHOICES,
    GEMINI_ROUTE_IGNORED_STATUS,
    PROVIDER_ENTITLEMENTS_SCHEMA_VERSION,
    SUBSCRIPTION_CLI_PROFILES,
    load_provider_entitlements,
    parse_provider_entitlements,
    provider_entitlements_path,
)

PROVIDER_RECORD_SCHEMA_VERSION = "provider_entitlement_record/v1"
# The `kind` that leaves a provider Hermes is linked to out of routing.
EXCLUDED = "excluded"


def write_provider_entitlements(omh_home, document: dict[str, Any]) -> str:
    """Validate ``document`` through the reader's rules, then write it atomically.

    Raises ValueError with the reader's own status string when the document
    would not load, so a caller never writes a file the reader drops.
    """
    _parsed, status = parse_provider_entitlements(document)
    if status.startswith("invalid"):
        raise ValueError(status)
    path = provider_entitlements_path(omh_home)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(document, indent=2, sort_keys=True) + "\n")
    return str(path)


def record_provider_kind(omh_home, provider_id: str, kind: str | None) -> dict[str, Any]:
    """Set (``kind``), leave out (`EXCLUDED`) or clear (``None``) one provider, leaving the rest alone.

    The record is read, one key changed, and the whole document written back,
    so `subscription_clis` and every other provider survive. Setting a kind
    also drops the id from `excluded_providers`: the operator naming what a
    provider serves and the record saying they cleared that same row are
    contradictory, and the recorded entry wins anyway. Clearing drops both the
    record and an exclusion: the row goes back to being whatever detection
    finds.

    Idempotent: a `set` that changes nothing and a `clear` of an id that is
    not recorded both report `unchanged` and write no bytes, so an install
    script can run it on every run.
    """
    existing, status = load_provider_entitlements(omh_home)
    payload: dict[str, Any] = {
        "schema_version": PROVIDER_RECORD_SCHEMA_VERSION,
        "path": str(provider_entitlements_path(omh_home)),
        "provider": provider_id,
        "kind": kind,
        "document_status": status,
    }
    if status.startswith("invalid:"):
        # Rewriting here would throw away an operator document nobody has
        # read.
        payload["status"] = "refused_invalid_document"
        return payload

    providers = dict(existing["providers"]) if existing else {}
    clis = list(existing["subscription_clis"]) if existing else []
    excluded = list(existing.get("excluded_providers", [])) if existing else []

    wanted = None if kind == EXCLUDED else kind
    if providers.get(provider_id) == wanted and (provider_id in excluded) == (kind == EXCLUDED):
        payload["status"] = "unchanged"
        return payload
    providers.pop(provider_id, None)
    excluded = [entry for entry in excluded if entry != provider_id]
    if kind == EXCLUDED:
        excluded.append(provider_id)
    elif kind is not None:
        providers[provider_id] = kind

    document: dict[str, Any] = {
        "schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION,
        "providers": providers,
        "subscription_clis": clis,
    }
    if excluded:
        document["excluded_providers"] = sorted(excluded)
    if existing and "gemini_route" in existing:
        document["gemini_route"] = existing["gemini_route"]
    payload["path"] = write_provider_entitlements(omh_home, document)
    payload["status"] = "cleared" if kind is None else "recorded"
    payload["providers"] = dict(providers)
    return payload


def record_subscription_cli(paths, profile: str, *, held: bool) -> dict[str, Any]:
    """Record (or drop) a coding CLI subscription the Maestro lane may spend, leaving the rest alone.

    Holding Claude Code also points its `--model` at the Claude chain head, unless the operator already chose one.
    """
    if profile not in SUBSCRIPTION_CLI_PROFILES:
        raise ValueError("subscription must be one of " + ", ".join(SUBSCRIPTION_CLI_PROFILES))
    existing, status = load_provider_entitlements(paths.omh_home)
    payload: dict[str, Any] = {
        "schema_version": PROVIDER_RECORD_SCHEMA_VERSION, "path": str(provider_entitlements_path(paths.omh_home)),
        "subscription": profile, "held": held, "document_status": status,
    }
    if status.startswith("invalid:"):
        payload["status"] = "refused_invalid_document"
        return payload
    document = {"schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION, "providers": {}, "subscription_clis": [], **(existing or {})}
    clis = [entry for entry in document["subscription_clis"] if entry != profile] + ([profile] if held else [])
    payload["status"] = "unchanged" if clis == document["subscription_clis"] else "recorded"
    write_provider_entitlements(paths.omh_home, {**document, "subscription_clis": clis})
    if held and profile == "claude-code":
        payload["dispatch_model"] = _seed_claude_code_dispatch_head(paths)
    return payload


def _seed_claude_code_dispatch_head(paths) -> dict[str, object]:
    """Point the Claude Code profile's `--model` at the Claude chain head, once.

    Only a confirmed Claude Code subscription reaches here. An existing
    `claude-code` entry, whatever its value, is never overwritten; an existing
    file without one gains the entry. A file the dispatch reader would not
    accept (wrong or missing `schema_version`, `profiles` not an object,
    unparsable) is left alone and reported as `unreadable`, so the seed is
    never a write the reader ignores. The value is the head of the Maestro
    lane's Claude chain, so it moves with the shipped chain rather than being
    a second place to maintain. The head is a pinned Opus id (5.6 since
    2026-12-22, owner decision). A dispatch preference
    has no fallback walk, so an account that does not serve the pinned id
    sees the CLI's rejection and edits the entry (to `opus`, the chain's
    always-resolving tail).
    """
    from ..coding.model_routing import CLAUDE_FRONTIER_CHAIN_MODELS

    path = dispatch_model_preferences_path(paths.omh_home)
    payload: dict[str, object] = {"path": str(path), "model": None}  # the one in force; None: not known
    document: dict[str, object] = {
        "schema_version": DISPATCH_MODEL_PREFERENCE_SCHEMA_VERSION,
        "profiles": {},
    }
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError, RecursionError):
            payload["status"] = "unreadable"
            return payload
        if (
            not isinstance(loaded, dict)
            or loaded.get("schema_version") != DISPATCH_MODEL_PREFERENCE_SCHEMA_VERSION
            or not isinstance(loaded.get("profiles"), dict)
        ):
            payload["status"] = "unreadable"
            return payload
        document = loaded
    profiles = document["profiles"]
    assert isinstance(profiles, dict)
    chosen = profiles.get("claude-code") or ""
    if not isinstance(chosen, str):  # the dispatch reader ignores it, and it may hold anything
        return {**payload, "status": "unreadable"}
    if chosen.strip():
        return {**payload, "status": "already_present", "model": chosen.strip()}
    payload["model"] = profiles["claude-code"] = CLAUDE_FRONTIER_CHAIN_MODELS[0]
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(document, indent=2, sort_keys=True) + "\n")
    payload["status"] = "seeded"
    return payload


def record_gemini_route(omh_home, route: str | None) -> dict[str, Any]:
    """Set (one of `GEMINI_ROUTE_CHOICES`) or clear (``None``) the Google route choice.

    The choice only matters on a machine that links both the Google AI Ultra
    plan and a Gemini API key (GEMINI_ROUTE_CHOICES in hermes_delegation).
    Same contract as `record_provider_kind`: the rest of the document is kept,
    an invalid document is refused rather than rewritten, and a no-op writes
    no bytes and reports `unchanged`.
    """
    existing, status = load_provider_entitlements(omh_home)
    payload: dict[str, Any] = {
        "schema_version": PROVIDER_RECORD_SCHEMA_VERSION,
        "path": str(provider_entitlements_path(omh_home)),
        "gemini_route": route,
        "document_status": status,
    }
    if status.startswith("invalid:"):
        payload["status"] = "refused_invalid_document"
        return payload
    if route is not None and route not in GEMINI_ROUTE_CHOICES:
        raise ValueError("gemini_route must be one of " + ", ".join(GEMINI_ROUTE_CHOICES))
    # A document whose only problem is an unreadable `gemini_route` loads
    # with the field unset; it is rewritten here, so the command repairs it.
    repairing = status.startswith(GEMINI_ROUTE_IGNORED_STATUS)
    if (existing or {}).get("gemini_route") == route and not repairing:
        payload["status"] = "unchanged"
        return payload
    document: dict[str, Any] = {
        "schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION,
        "providers": dict(existing["providers"]) if existing else {},
        "subscription_clis": list(existing["subscription_clis"]) if existing else [],
    }
    if existing and existing.get("excluded_providers"):
        document["excluded_providers"] = sorted(existing["excluded_providers"])
    if route is not None:
        document["gemini_route"] = route
    payload["path"] = write_provider_entitlements(omh_home, document)
    payload["status"] = "cleared" if route is None else "recorded"
    return payload
