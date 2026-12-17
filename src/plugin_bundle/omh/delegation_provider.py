"""OMH native Hermes DelegationProvider (`delegation.backend: omh`).

Routes ``delegate_task`` child runs deterministically by ``omh_tier``
(``fast`` / ``balanced`` / ``deep``) and ``omh_role``
(``explore`` / ``executor`` / ``architect`` / ``reviewer`` / ``verifier``)
using pure JSON configuration under ``delegation.backends.omh`` in the active
Hermes profile's ``config.yaml``.

Standalone-safe: zero ``omh.*`` imports and zero network calls.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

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


class OmhDelegationProvider(_DelegationBase):  # type: ignore[misc]
    """Deterministic tier/role delegation router for Hermes ``delegate_task``."""

    name = OMH_DELEGATION_BACKEND_NAME

    @property
    def summary(self) -> str:
        return "OMH tier & role delegation router (fast/balanced/deep, explore/executor/architect/reviewer/verifier)"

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
            "OMH delegation backend is active. Set omh_role (explore/executor/architect/reviewer/verifier) "
            "or omh_tier (fast/balanced/deep) per task to select the matching route.",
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

        merged: dict[str, Any] = {}
        for layer in (
            default_route if isinstance(default_route, Mapping) else None,
            tiers_map.get(omh_tier) if omh_tier and isinstance(tiers_map.get(omh_tier), Mapping) else None,
            roles_map.get(omh_role) if omh_role and isinstance(roles_map.get(omh_role), Mapping) else None,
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
            return {"label": label} if (omh_role or omh_tier) else {}

        return _sanitize_route(merged, label=label)


def build_omh_delegation_provider() -> OmhDelegationProvider:
    return OmhDelegationProvider()
