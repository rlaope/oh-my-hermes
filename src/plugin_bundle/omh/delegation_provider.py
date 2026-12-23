"""OMH native Hermes DelegationProvider (`delegation.backend: omh`).

Hermes asks it for the route of every ``delegate_task`` task, in code, also in
a Kanban card's worker, whose config is frozen (#4121). So the model a task
runs on never depends on the dispatching model naming one (`_picked_route`):

* a dag node runs on its category's chain, found by the goal's marker;
* a review runs on another maker's model than those that wrote so far;
* anything OMH has no record of runs on the caller's own model.

A tier or role the person configured, when the task names it, comes first:
it routes ``delegate_task`` child runs deterministically by ``omh_tier``
(``fast`` / ``balanced`` / ``deep``) and ``omh_role``
(``explore`` / ``executor`` / ``architect`` / ``reviewer`` / ``verifier``)
using pure JSON configuration under ``delegation.backends.omh`` in the active
Hermes profile's ``config.yaml``.

Standalone-safe: bundle modules only, and zero network calls.
"""

from __future__ import annotations

from collections.abc import Mapping
import logging
import sqlite3
from typing import Any

from . import card_review, dag_run
from .delegation_ledger import bound_node, root_session, spawn_of, title_from_goal
from .hermes_delegation import canonical_mixture_category, effective_mixture_category_chains
from .omh_identities import resolve_identity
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
        if key == "service_tier":
            tier = str(value).strip().casefold()
            if tier not in _VALID_SERVICE_TIERS:
                raise DelegationRouteError(
                    f"OMH delegation route has invalid service_tier {value!r}; "
                    f"expected one of {sorted(_VALID_SERVICE_TIERS)}."
                )
            route[key] = tier
        elif key == "reasoning_effort":
            effort = str(value).strip().casefold()
            if effort not in _VALID_REASONING_EFFORTS:
                raise DelegationRouteError(
                    f"OMH delegation route has invalid reasoning_effort {value!r}; "
                    f"expected one of {sorted(_VALID_REASONING_EFFORTS)}."
                )
            route[key] = effort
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


def _picked_route(goal: str, reviewer: bool) -> dict[str, Any]:
    """The route OMH's records give a task, or {} when they give none and the child runs on the caller's model."""
    spawn = spawn_of(goal)
    if not spawn:
        return {}
    omh_home, hermes_home = spawn["omh_home"], spawn["hermes_home"]
    node = bound_node(omh_home, hermes_home, spawn["session"], goal)
    role = dag_run.node_role(node) if node else dag_run.leading_check_role(title_from_goal(goal))
    review = reviewer or role == "review"
    category = canonical_mixture_category(node["category"]) if node else ""
    chains = effective_mixture_category_chains(omh_home, hermes_home)
    chain = chains.get(category, ())
    if node and node.get("identity"):
        chain = (resolve_identity(node["identity"], omh_home) or {}).get("model_chain") or chain
    authors: set[str] = set()
    if review:
        if category not in dag_run.REVIEW_CATEGORIES:
            category = "review-deep"
        chain = dict.fromkeys((*chain, *chains["review-deep"], *chains["review-wide"]))
        authors = card_review.author_makers(
            hermes_home / "state.db", root_session(spawn["session"], hermes_home), omh_home)
    positions = reachable_positions(chain, hermes_home, omh_home)
    others = [item for item in positions if card_review.maker(item[3]) not in authors | {""}] if review else []
    # One provider error on a node moves it one place on; past the last place it runs on the caller's model.
    ranked = [*others, *(item for item in positions if item not in others)][dag_run.retry_count(node) if node else 0:]
    if not ranked:
        return {"label": f"omh:{category} (caller's model: none of its own is set up)"} if category else {}
    alias, effort, provider, model = ranked[0]
    spawn["route"] = {"category": category, "alias": alias, "wire_model": model, "reasoning_effort": effort,
                      "origin": OMH_DELEGATION_BACKEND_NAME}
    route = {"provider": provider, "model": model, "reasoning_effort": effort, "label": f"omh:{category}"}
    if review:  # never back to the author's maker without a word
        route["fallback_providers"] = [{"provider": item[2], "model": item[3]} for item in ranked[1:] if item in others]
        if ranked[0] not in others:
            route["label"] += " (no other maker set up)"
    return route


class OmhDelegationProvider(_DelegationBase):  # type: ignore[misc]
    """Deterministic tier/role delegation router for Hermes ``delegate_task``."""

    name = OMH_DELEGATION_BACKEND_NAME

    @property
    def summary(self) -> str:
        return "OMH picks each subagent's model: a dag node's by its category, a review's from another maker."

    @property
    def route_keys(self) -> tuple[str, ...]:
        return ()

    def is_available(self) -> bool:
        return True

    def task_parameters(self, config: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        """Deterministic per-task schema additions (never shadowing RESERVED_TASK_PARAMETERS)."""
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
        own = self.settings(config)
        tiers = own.get("tiers") if isinstance(own, Mapping) else None
        roles = own.get("roles") if isinstance(own, Mapping) else None
        configured_tiers = sorted(k for k in tiers if k in OMH_TIERS) if isinstance(tiers, Mapping) else []
        configured_roles = sorted(k for k in roles if k in OMH_ROLES) if isinstance(roles, Mapping) else []
        parts = [
            "OMH picks each task's model, so name none. Put independent tasks in one call: they run at the same time. "
            "Start the goal of a review with the word Review: it then runs on another maker's model than yours, if one "
            "is set up.",
        ]
        if configured_tiers:
            parts.append(f"Configured tiers: {', '.join(configured_tiers)}.")
        if configured_roles:
            parts.append(f"Configured role overrides: {', '.join(configured_roles)}.")
        return " ".join(parts)

    def route_task(self, task: Mapping[str, Any], config: Mapping[str, Any]) -> dict[str, Any]:
        """Resolve one delegated task into a Hermes route dict."""
        if not isinstance(task, Mapping):
            raise DelegationRouteError("Delegated task payload must be a JSON object.")

        raw_role = task.get("omh_role")
        raw_tier = task.get("omh_tier")

        omh_role = ""
        if raw_role is not None:
            omh_role = str(raw_role).strip().casefold()
            if omh_role and omh_role not in OMH_ROLES:
                raise DelegationRouteError(
                    f"Unknown omh_role {raw_role!r}; choose one of {', '.join(OMH_ROLES)}."
                )

        omh_tier = ""
        if raw_tier is not None:
            omh_tier = str(raw_tier).strip().casefold()
            if omh_tier and omh_tier not in OMH_TIERS:
                raise DelegationRouteError(
                    f"Unknown omh_tier {raw_tier!r}; choose one of {', '.join(OMH_TIERS)}."
                )

        if not omh_tier and omh_role:
            omh_tier = _DEFAULT_ROLE_TIERS.get(omh_role, "balanced")

        own = self.settings(config)
        if not isinstance(own, Mapping):
            own = {}

        tiers_map = own.get("tiers") if isinstance(own.get("tiers"), Mapping) else {}
        roles_map = own.get("roles") if isinstance(own.get("roles"), Mapping) else {}
        default_route = own.get("default_route") if isinstance(own.get("default_route"), Mapping) else {}

        picked: dict[str, Any] = {}
        named_tier = tiers_map.get(omh_tier) if isinstance(tiers_map.get(omh_tier), Mapping) else None
        named_role = roles_map.get(omh_role) if isinstance(roles_map.get(omh_role), Mapping) else None
        if not (named_tier or named_role):
            try:
                picked = _picked_route(task.get("goal"), omh_role == "reviewer")
                if picked.get("model"):
                    return picked
            except (OSError, ValueError, KeyError, RuntimeError, sqlite3.Error) as error:
                _LOG.warning("no route picked, the child runs on its caller's model: %s", type(error).__name__)
        merged: dict[str, Any] = {}
        for layer in (
            default_route if isinstance(default_route, Mapping) else None,
            named_tier,
            named_role,
        ):
            if not layer:
                continue
            has_profile = isinstance(layer.get("profile"), str) and bool(layer["profile"].strip())
            has_model_keys = any(k in layer and k not in {"profile", "label"} and layer[k] is not None for k in ROUTE_KEYS)
            if has_profile:
                merged = {k: v for k, v in merged.items() if k == "label"}
            elif has_model_keys:
                merged.pop("profile", None)
            merged.update(layer)

        label_parts = ["omh"]
        if omh_role:
            label_parts.append(omh_role)
        if omh_tier:
            label_parts.append(omh_tier)
        label = ":".join(label_parts)

        if not merged:
            # Inherit parent's route while preserving a readable label when role/tier was supplied.
            return {"label": label} if (omh_role or omh_tier) else picked

        return _sanitize_route(merged, label=label)


def build_omh_delegation_provider() -> OmhDelegationProvider:
    return OmhDelegationProvider()
