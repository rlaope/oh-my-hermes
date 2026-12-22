"""The one writer of `<omh-home>/routing/providers.json`.

Two surfaces record what this machine's providers serve: the `omh setup`
interview, for a person at a terminal, and `omh model-chains provider set`,
for an install script or an agent -- a `--yes`, `--json`, or non-TTY setup
asks no provider question at all, so without the command the only way in is
hand-editing the file.

Both go through `write_provider_entitlements` here, which validates with
`parse_provider_entitlements` -- the reader's own rules, not a second copy --
before anything reaches disk. A document this module refuses to write is
exactly a document the reader would refuse to apply, so the two cannot drift
into a state where a write succeeds and the record is silently ignored.
"""

from __future__ import annotations

import json
from typing import Any

from ..local_store import atomic_write_text
from ..plugin_bundle.omh.hermes_delegation import (
    GEMINI_ROUTE_CHOICES,
    GEMINI_ROUTE_IGNORED_STATUS,
    PROVIDER_ENTITLEMENTS_SCHEMA_VERSION,
    load_provider_entitlements,
    parse_provider_entitlements,
    provider_entitlements_path,
)

PROVIDER_RECORD_SCHEMA_VERSION = "provider_entitlement_record/v1"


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
    """Set (``kind``) or clear (``None``) one provider, leaving the rest alone.

    The record is read, one key changed, and the whole document written back,
    so `subscription_clis` and every other provider survive. Setting a kind
    also drops the id from `excluded_providers`: the operator naming what a
    provider serves and the record saying they cleared that same row are
    contradictory, and the recorded entry wins anyway. Clearing does not
    restore an exclusion, because the row simply goes back to being whatever
    detection finds.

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
        # read. The interview can replace it wholesale because a person is
        # watching the warning; a script is not.
        payload["status"] = "refused_invalid_document"
        return payload

    providers = dict(existing["providers"]) if existing else {}
    clis = list(existing["subscription_clis"]) if existing else []
    excluded = list(existing.get("excluded_providers", [])) if existing else []

    if kind is None:
        if provider_id not in providers:
            payload["status"] = "unchanged"
            return payload
        del providers[provider_id]
    else:
        if providers.get(provider_id) == kind and provider_id not in excluded:
            payload["status"] = "unchanged"
            return payload
        providers[provider_id] = kind
        excluded = [entry for entry in excluded if entry != provider_id]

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
