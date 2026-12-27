"""OMH native Hermes DelegationProvider (`delegation.backend: omh`).

Hermes asks it for the route of every ``delegate_task`` task, in code, also in
a Kanban card's worker, whose config is frozen (#4121). `_picked_route` answers
from OMH's records, unless the person configured a route:

``default_route``, or one picked deterministically by ``omh_tier``
(``fast`` / ``balanced`` / ``deep``) and ``omh_role``
(``explore`` / ``executor`` / ``architect`` / ``reviewer`` / ``verifier``)
using pure JSON configuration under ``delegation.backends.omh`` in the active
Hermes profile's ``config.yaml``.

Standalone-safe: bundle modules only, and zero network calls.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import closing
import logging
import sqlite3
from typing import Any

from . import card_review, runtime_paths
from .delegation_ledger import asks_for_review, bound_node, current_call, dag_binding, root_session
from .hermes_delegation import (
    canonical_mixture_category, effective_mixture_category_chains, excluded_among, load_mixture_chain_overrides, load_provider_entitlements)
from .sqlite_readonly import connect_readonly
from .tools.delegate_route_tool import reachable_positions

_LOG = logging.getLogger("omh.delegation_provider")
OMH_DELEGATION_BACKEND_NAME = "omh"

OMH_TIERS: tuple[str, ...] = ("fast", "balanced", "deep")
OMH_ROLES: tuple[str, ...] = ("explore", "executor", "architect", "reviewer", "verifier")

_VALID_SERVICE_TIERS = frozenset({"normal", "fast", "ultrafast"})
_VALID_REASONING_EFFORTS = frozenset({"ultra", "max", "xhigh", "high", "medium", "low", "minimal", "none"})
_DEFAULT_ROUTE_KEYS = frozenset({
    "model",
    "provider",
    "base_url",
    "api_key",
    "api_mode",
    "request_overrides",
    "reasoning_effort",
    "service_tier",
    "fallback_providers",
    "profile",
    "label",
    "instructions",
    "toolsets",
})

_DEFAULT_ROLE_TIERS: dict[str, str] = {
    "explore": "fast",
    "executor": "balanced",
    "architect": "deep",
    "reviewer": "balanced",
    "verifier": "fast",
}


def _load_hermes_delegation_types() -> tuple[type, type[ValueError], frozenset[str]]:
    try:
        # Older hosts ship the agent package without this optional submodule.
        import agent.delegation_provider as mod  # type: ignore[import-not-found]
    except ModuleNotFoundError as exc:
        if exc.name not in {"agent", "agent.delegation_provider"}:
            raise
        mod = None
    if mod is not None:
        base = getattr(mod, "DelegationProvider", None)
        err = getattr(mod, "DelegationRouteError", None)
        route_keys = getattr(mod, "ROUTE_KEYS", None)
        if isinstance(base, type) and isinstance(err, type) and issubclass(err, ValueError):
            keys = frozenset(route_keys) if isinstance(route_keys, (set, frozenset, tuple, list)) else _DEFAULT_ROUTE_KEYS
            return base, err, keys

    class _FallbackDelegationRouteError(ValueError):
        pass

    class _FallbackDelegationProvider:
        name: str = ""

        def settings(self, config: Mapping[str, Any]) -> Mapping[str, Any]:
            backends = config.get("backends") if isinstance(config, Mapping) else None
            own = backends.get(self.name) if isinstance(backends, Mapping) else None
            return own if isinstance(own, Mapping) else {}

        @property
        def summary(self) -> str:
            return ""

        @property
        def route_keys(self) -> tuple[str, ...]:
            return ()

        def is_available(self) -> bool:
            return True

    return _FallbackDelegationProvider, _FallbackDelegationRouteError, _DEFAULT_ROUTE_KEYS


_DelegationBase, DelegationRouteError, ROUTE_KEYS = _load_hermes_delegation_types()


def _sanitize_route(raw: Mapping[str, Any], *, label: str) -> dict[str, Any]:
    """Filter a configured route mapping strictly to Hermes ROUTE_KEYS and validate enums."""
    if "profile" in raw and isinstance(raw.get("profile"), str) and raw["profile"].strip():
        profile_name = raw["profile"].strip()
        out: dict[str, Any] = {"profile": profile_name}
        explicit_label = raw.get("label")
        out["label"] = str(explicit_label).strip() if isinstance(explicit_label, str) and explicit_label.strip() else label
        return out

    route: dict[str, Any] = {}
    for key in ROUTE_KEYS:
        if key not in raw or key == "profile":
            continue
        value = raw[key]
        if value is None:
            continue
        if known := {"service_tier": _VALID_SERVICE_TIERS, "reasoning_effort": _VALID_REASONING_EFFORTS}.get(key):
            route[key] = str(value).strip().casefold()
            if route[key] not in known:
                raise DelegationRouteError(f"OMH delegation route has invalid {key} {value!r}; expected one of {sorted(known)}.")
        elif key in {"model", "provider", "base_url", "api_key", "api_mode", "label"}:
            text = str(value).strip()
            if text:
                route[key] = text
        elif key == "request_overrides" and isinstance(value, Mapping):
            route[key] = dict(value)
        elif key == "fallback_providers" and isinstance(value, (list, tuple)):
            route[key] = [dict(item) for item in value if isinstance(item, Mapping)]

    if label and "label" not in route:
        route["label"] = label
    return route


def _picked_route(task: Mapping[str, Any]) -> dict[str, Any]:
    """The route OMH's records give a task, or {} when they give none and the child runs on the caller's model."""
    call, goal = current_call(), task.get("goal")
    if not call:
        return {}
    omh_home, hermes_home = runtime_paths.plugin_home(), runtime_paths.plugin_home(hermes=True)
    node = bound_node(omh_home, hermes_home, call["session"], goal)
    review = asks_for_review(node, goal)
    if not node and not review:
        return {}
    category = canonical_mixture_category(node["category"]) if node else "review-deep"
    chains = effective_mixture_category_chains(omh_home, hermes_home)
    chain, authors = chains.get(category, ()), {""}
    # A review chain the person wrote is the one to read by; OMH's own come only where there is none.
    own = [name for name in ("review-deep", "review-wide") if name in map(canonical_mixture_category, load_mixture_chain_overrides(omh_home)[0])]
    if review:
        chain = tuple(pair for name in sorted(own or ("review-deep", "review-wide"), key=lambda name: name != category) for pair in chains.get(name, ()))
        authors |= card_review.author_makers(hermes_home, root_session(call["session"], hermes_home), omh_home)
    tried = {attempt.get("model") for attempt in node["attempts"]} if node else set()

    def reachable(chain: Iterable[tuple[str, str]], but: Iterable[str]) -> list[tuple[str, str, str, str]]:
        return [item for item in reachable_positions(chain, hermes_home, omh_home) if item[3] not in tried and card_review.maker(item[3]) not in but]

    left, others = reachable(chain, ()), reachable(chain, authors if review else ())
    # OMH's own review chains name few makers; with none of another there, any chain's model of one is the better reader.
    if not others and review and not own:
        others = reachable((pair for pairs in chains.values() for pair in pairs), authors)
    route: dict[str, Any] = {"label": f"omh:{category}"}
    if not (left or others):
        return {"label": f"{route['label']} (caller's model: none of its own is left)"}
    if review:  # an empty list too: without one the child takes the person's, which may be the writer's maker
        route["fallback_providers"] = [{"provider": item[2], "model": item[3]} for item in others[1:]]
    if not others:
        route["label"] += " (no other maker left)"
    alias, effort, provider, model = (others or left)[0]
    call["routes"][f"sa-{task.get('index')}"] = {
        "category": category, "alias": alias, "wire_model": model, "reasoning_effort": effort,
        "origin": OMH_DELEGATION_BACKEND_NAME}
    return {**route, "provider": provider, "model": model, "reasoning_effort": effort}


def _named(task: Mapping[str, Any], key: str, known: tuple[str, ...]) -> str:
    """The role or tier a task names, "" for none."""
    raw = task.get(key)
    named = "" if raw is None else str(raw).strip().casefold()
    if named and named not in known:
        raise DelegationRouteError(f"Unknown {key} {raw!r}; choose one of {', '.join(known)}.")
    return named


def _endpoints_at(url: str) -> set[str]:
    """Every custom provider Hermes has at exactly this endpoint; none where OMH cannot ask it."""
    try:
        from hermes_cli.config import get_compatible_custom_providers  # Hermes host modules, not bundle siblings
        from hermes_cli.providers import custom_provider_slug
        from hermes_cli.route_identity import normalize_route_base_url
    except ImportError:
        return set()
    at = normalize_route_base_url(str(url or "").strip())
    return {custom_provider_slug(str(entry.get("name") or ""), str(entry.get("provider_key") or ""))
            for entry in get_compatible_custom_providers() if at and normalize_route_base_url(entry.get("base_url")) == at}


def _refuse_excluded_caller() -> None:
    """Refuse a child OMH found no model for when the person excluded its caller's own provider, or OMH cannot read which it is."""
    try:
        omh_home, hermes_home = runtime_paths.plugin_home(), runtime_paths.plugin_home(hermes=True)
    except RuntimeError:  # no OMH home, so nobody excluded anything
        return
    if not (load_provider_entitlements(omh_home)[0] or {}).get("excluded_providers"):
        return
    try:
        with closing(connect_readonly(hermes_home / "state.db", timeout=2.0)) as db:
            used, url = db.execute("SELECT billing_provider, billing_base_url FROM session_model_usage WHERE session_id = ? AND COALESCE(task, '') = '' "
                                   "ORDER BY last_seen DESC LIMIT 1", (current_call().get("session"),)).fetchone() or ("", "")
    except (OSError, sqlite3.Error):
        used = url = ""
    names = {used} - {"", "custom"} or _endpoints_at(url)  # `custom`: Hermes keeps the address, not the name
    if not names:
        raise DelegationRouteError("OMH cannot read which provider this chat runs on, and you excluded some. Nothing was started.")
    if own := ", ".join(sorted(excluded_among(names, omh_home))):
        raise DelegationRouteError(f"no model is left for this task: you excluded {own}, the caller's own provider, or OMH cannot tell its account.")


class OmhDelegationProvider(_DelegationBase):  # type: ignore[misc]
    """Deterministic tier/role delegation router for Hermes ``delegate_task``."""

    name = OMH_DELEGATION_BACKEND_NAME

    @property
    def summary(self) -> str:
        return "OMH picks each subagent's model: a dag node's by its category, a review's from another maker."

    def _configured(self, config: Mapping[str, Any]) -> dict[str, list[str]]:
        """The tiers and the roles the person gave a route; a section without one is left out."""
        own = self.settings(config)
        return {key: names for key, known in (("tiers", OMH_TIERS), ("roles", OMH_ROLES))
                if isinstance(own.get(key), Mapping) and (names := sorted(set(own[key]) & set(known)))}

    def task_parameters(self, config: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        """Per-task schema additions (never shadowing RESERVED_TASK_PARAMETERS), only where a tier or role is configured."""
        if not self._configured(config):
            return {}
        return {
            "omh_role": {
                "type": "string",
                "enum": list(OMH_ROLES),
                "description": (
                    "OMH specialist role for this delegated task "
                    "(explore, executor, architect, reviewer, or verifier)."
                ),
            },
            "omh_tier": {
                "type": "string",
                "enum": list(OMH_TIERS),
                "description": (
                    "OMH cost/capability tier override (fast, balanced, or deep). "
                    "Defaults from omh_role when omitted."
                ),
            },
        }

    def description(self, config: Mapping[str, Any]) -> str:
        """Deterministic guidance appended to delegate_task description."""
        return " ".join(["OMH picks the model: for a goal that starts with Review, another maker's if set up.",
                         *(f"Configured {key}: {', '.join(names)}." for key, names in self._configured(config).items())])

    def route_task(self, task: Mapping[str, Any], config: Mapping[str, Any]) -> dict[str, Any]:
        """Resolve one delegated task into a Hermes route dict."""
        if not isinstance(task, Mapping):
            raise DelegationRouteError("Delegated task payload must be a JSON object.")

        omh_role, omh_tier = _named(task, "omh_role", OMH_ROLES), _named(task, "omh_tier", OMH_TIERS)
        if not omh_tier and omh_role:
            omh_tier = _DEFAULT_ROLE_TIERS.get(omh_role, "balanced")

        own = self.settings(config)
        tiers_map = own.get("tiers") if isinstance(own.get("tiers"), Mapping) else {}
        roles_map = own.get("roles") if isinstance(own.get("roles"), Mapping) else {}
        default_route = own.get("default_route") if isinstance(own.get("default_route"), Mapping) else {}

        named_tier = tiers_map.get(omh_tier) if isinstance(tiers_map.get(omh_tier), Mapping) else None
        named_role = roles_map.get(omh_role) if isinstance(roles_map.get(omh_role), Mapping) else None
        if not (named_tier or named_role or default_route):
            picked, unread, goal = {}, {}, task.get("goal")
            try:
                picked = _picked_route(task)
            except (OSError, ValueError, KeyError, RuntimeError, sqlite3.Error) as error:
                unread = dag_binding(goal)
                _LOG.warning("no route picked, the child runs on its caller's model: %s", type(error).__name__)
            # OMH chooses for a review and a dag node only; any other child runs where its chat does, whatever is excluded.
            if "provider" not in picked and (picked or unread or asks_for_review(None, goal)):
                _refuse_excluded_caller()
                # Without a usable list here Hermes takes the caller's own fallbacks, an excluded provider among them.
                theirs = config.get("fallback_providers")
                picked = {**picked, "fallback_providers": [
                    item for item in (theirs if isinstance(theirs, list) else [theirs])
                    if isinstance(item, Mapping) and all(str(item.get(key) or "").strip() for key in ("provider", "model"))]}
            if picked:
                return picked
        merged: dict[str, Any] = {}
        for layer in (default_route, named_tier, named_role):
            if not layer:
                continue
            has_profile = isinstance(layer.get("profile"), str) and bool(layer["profile"].strip())
            has_model_keys = any(k in layer and k not in {"profile", "label"} and layer[k] is not None for k in ROUTE_KEYS)
            if has_profile:
                merged = {k: v for k, v in merged.items() if k == "label"}
            elif has_model_keys:
                merged.pop("profile", None)
            merged.update(layer)

        label = ":".join(filter(None, ("omh", omh_role, omh_tier)))

        if not merged:
            # Inherit parent's route while preserving a readable label when role/tier was supplied.
            return {"label": label} if (omh_role or omh_tier) else {}

        return _sanitize_route(merged, label=label)
