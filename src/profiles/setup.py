from __future__ import annotations

from collections.abc import Callable
import re
from typing import Any

from ..capabilities.toggles import build_capability_policy, read_capability_policy, toggleable_family_ids
from ..executors import CODING_EXECUTOR_TARGETS, canonical_executor_profile
from ..local_store import locked_json_update, read_json_object, utc_now
from ..paths import OmhPaths
from .team import inspect_operating_model, operating_model_ids


SETUP_PROFILE_SCHEMA_VERSION = "setup_profile/v1"
PROJECT_MEMORY_POLICY_SCHEMA_VERSION = "project_memory_policy/v1"
PARALLELISM_POLICY_SCHEMA_VERSION = "parallelism_policy/v1"
# A per-lane default of 5 under a global ceiling of 8, installed by setup and
# editable in the profile. `per_owner` maps an executor owner (codex, claude-code, ...) to its
# own lane width; an absent owner is governed by the global pool alone.
PARALLELISM_DEFAULTS: dict[str, int] = {
    "default_concurrency": 5,
    "global_concurrency": 8,
    "lane_budget_default": 5,
}
PROJECT_MEMORY_MODES = ("off", "review-first", "auto-safe")

SETUP_PROFILE_CATEGORIES = (
    {
        "id": "hermes-retained",
        "choice": "1",
        "label": "Hermes answers and plans",
        "default_executor": "hermes",
        "description": "Keep research, planning, interviews, triage, and status narration in Hermes.",
    },
    {
        "id": "prompt-only-coding",
        "choice": "2",
        "label": "Other coding agent",
        "default_executor": "generic",
        "description": "Prepare copy-ready prompts for Claude Code, generic agents, or other tools.",
    },
    {
        "id": "codex-lifecycle",
        "choice": "3",
        "label": "Codex",
        "default_executor": "codex",
        "description": "Use Codex as the default coding agent and track dispatch, result, review, CI, and merge evidence when selected.",
    },
    {
        "id": "plugin-runtime",
        "choice": "4",
        "label": "Oh-my runtime",
        "default_executor": "omx-runtime",
        "description": "Use an oh-my runtime profile when the user has one.",
    },
    {
        "id": "safety-first",
        "choice": "5",
        "label": "Ask every time",
        "default_executor": "choose",
        "description": "Ask the user before choosing a coding agent and preserve prepared-vs-observed boundaries.",
    },
)

_CATEGORY_BY_ID = {str(item["id"]): item for item in SETUP_PROFILE_CATEGORIES}
_CATEGORY_BY_CHOICE = {str(item["choice"]): item for item in SETUP_PROFILE_CATEGORIES}
_CATEGORY_ID_BY_EXECUTOR = {
    "choose": "safety-first",
    "hermes": "hermes-retained",
    "codex": "codex-lifecycle",
    "claude-code": "prompt-only-coding",
    "generic": "prompt-only-coding",
    "omx-runtime": "plugin-runtime",
    "pi-family-runtime": "plugin-runtime",
    "omc-runtime": "plugin-runtime",
}


# What `--profile`, `--default-executor` and `--operating-model` decide.
# Each with what makes a stored value one of setup's own; anything else is repaired.
_CHOSEN: dict[str, Callable[[Any], bool]] = {
    "selected_categories": lambda value: isinstance(value, list) and bool(value) and all(str(item) in _CATEGORY_BY_ID for item in value),
    "operating_model_id": lambda value: value in operating_model_ids(),
    "default_executor": lambda value: isinstance(value, str) and canonical_executor_profile(value) in CODING_EXECUTOR_TARGETS,
    "dispatch_policy": lambda value: value in ("ask_before_dispatch", "prepare_only"),
}


def setup_profile_choices() -> list[dict[str, str]]:
    return [{key: str(value) for key, value in item.items()} for item in SETUP_PROFILE_CATEGORIES]


def build_parallelism_settings() -> dict[str, Any]:
    """The editable parallelism block a fresh setup writes into the profile.

    A strict subset of the resolved policy payload
    (`omh.coding.parallelism_policy.build_parallelism_policy`), which adds
    read-time fields (`ignored_keys`, `claim_boundary`) under the same
    schema id — the stored block carries only what a user would edit.
    """
    return {
        "schema_version": PARALLELISM_POLICY_SCHEMA_VERSION,
        **dict(PARALLELISM_DEFAULTS),
        "per_owner": {},
    }


def build_setup_profile(
    values: list[str] | tuple[str, ...] | None = None,
    *,
    default_executor: str | None = None,
    operating_model: str | None = None,
    memory_mode: str | None = None,
) -> dict[str, Any]:
    model_id = _normalize_operating_model(operating_model)
    model = inspect_operating_model(model_id)["model"]
    model_default_executor = str(model.get("default_executor", "choose")) if operating_model else None
    executor_hint = default_executor or model_default_executor
    selected = _selected_categories(values, default_executor=executor_hint)
    resolved_executor = _default_executor_for_categories(selected, default_executor=executor_hint)
    memory_policy = build_project_memory_policy(memory_mode)
    return {
        "schema_version": SETUP_PROFILE_SCHEMA_VERSION,
        "updated_at": utc_now(),
        "selected_categories": [str(item["id"]) for item in selected],
        "operating_model_schema_version": "operating_model/v1",
        "operating_model_id": model_id,
        "default_executor": resolved_executor,
        "dispatch_policy": "ask_before_dispatch" if resolved_executor in {"codex", "choose"} else "prepare_only",
        "memory_mode": memory_policy["mode"],
        "memory_policy": memory_policy,
        # Additive and optional, exactly like memory_policy: an absent key means
        # all six families are offered, so an install written before this key
        # existed keeps working without a migration.
        "capability_policy": build_capability_policy(),
        # Additive and optional: readers fall back to the same defaults when
        # the key is absent, so pre-existing installs keep working while a
        # fresh setup writes the block out for the user to see and edit.
        "parallelism": build_parallelism_settings(),
        "normal_user_surface": "Hermes Agent chat and installed Hermes skills",
        "local_only": True,
        "network_calls": False,
        "hidden_execution": False,
        "choices": setup_profile_choices(),
        "claim_boundary": "Setup records routing defaults only; it does not prove Hermes used a skill or any executor ran.",
    }


def write_setup_profile(
    paths: OmhPaths,
    values: list[str] | tuple[str, ...] | None = None,
    *,
    default_executor: str | None = None,
    operating_model: str | None = None,
    memory_mode: str | None = None,
    disabled_families: list[str] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Write the profile and return the fields setup knows.

    What else a person keeps in the file stays in the file: the result is printed and logged.
    """
    profile: dict[str, Any] = {}

    def change(existing: dict[str, Any]) -> dict[str, Any] | None:
        nonlocal profile
        stored = profile = build_setup_profile(
            values, default_executor=default_executor, operating_model=operating_model, memory_mode=resolve_setup_memory_mode(paths, memory_mode))
        # No schema line: another command saved its choice before the first setup.
        if existing.get("schema_version", SETUP_PROFILE_SCHEMA_VERSION) == SETUP_PROFILE_SCHEMA_VERSION:
            # A rerun changes what its flags name; every other choice in the file is the person's.
            if not (values or default_executor or operating_model):
                profile.update({key: existing[key] for key, valid in _CHOSEN.items() if key in existing and valid(existing[key])})
            own = {key: existing[key] for key in ("capability_policy", "parallelism") if isinstance(existing.get(key), dict)}
            try:
                policy = read_capability_policy(paths)
            except (TypeError, ValueError):  # damaged: repaired with the families in it that exist
                listed = own["capability_policy"].get("disabled_families")
                known = toggleable_family_ids()
                policy = own["capability_policy"] = build_capability_policy([item for item in listed if item in known] if isinstance(listed, list) else [])
            if disabled_families is not None:
                policy = own["capability_policy"] = build_capability_policy(disabled_families)
            stored = {**existing, **profile, **own}
            profile["capability_policy"] = policy
            profile["parallelism"] = _known_parallelism(own.get("parallelism", {}))
            written_at = existing.get("updated_at")
            if isinstance(written_at, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,6})?(Z|\+00:00)", written_at) and {**stored, "updated_at": written_at} == existing:
                profile["updated_at"] = written_at
                return None
        elif disabled_families is not None:
            profile["capability_policy"] = build_capability_policy(disabled_families)
        return stored

    if dry_run:
        change(read_json_object(paths.setup_profile_path) or {})
    else:
        locked_json_update(paths.setup_profile_path, change, private=True)
    return profile


def _known_parallelism(stored: dict[str, Any]) -> dict[str, Any]:
    owners = stored.get("per_owner")
    return {
        **build_parallelism_settings(),
        **{key: stored[key] for key in PARALLELISM_DEFAULTS if isinstance(stored.get(key), int)},
        "per_owner": {
            owner: width for owner, width in (owners.items() if isinstance(owners, dict) else ())
            if canonical_executor_profile(owner) in CODING_EXECUTOR_TARGETS and isinstance(width, int)
        },
    }


def resolve_setup_memory_mode(paths: OmhPaths, requested: str | None) -> str | None:
    """Keep an explicit choice across both profile rewrites and registration refreshes.

    Leave an unchosen mode unset so setup still records the default as a default.
    """
    if str(requested or "").strip():
        return requested
    policy = (read_json_object(paths.setup_profile_path) or {}).get("memory_policy")
    if not isinstance(policy, dict) or policy.get("mode_source") != "explicit":
        return None
    mode = str(policy.get("mode", "") or "").strip()
    return mode or None


def read_setup_profile(paths: OmhPaths) -> dict[str, Any] | None:
    profile = read_json_object(paths.setup_profile_path)
    if isinstance(profile, dict) and isinstance(profile.get("default_executor"), str):
        profile["default_executor"] = canonical_executor_profile(profile["default_executor"])
    return profile


def setup_profile_categories_for_executor(executor: str) -> list[str]:
    executor_value = _normalize_executor(executor)
    return [_CATEGORY_ID_BY_EXECUTOR[executor_value]]


def build_project_memory_policy(mode: str | None = None) -> dict[str, object]:
    normalized = _normalize_memory_mode(mode)
    return {
        "schema_version": PROJECT_MEMORY_POLICY_SCHEMA_VERSION,
        "mode": normalized,
        # Only a mode the operator named is pinned; a defaulted one follows
        # the current default when the policy is read back.
        "mode_source": "explicit" if str(mode or "").strip() else "default",
        "capture_enabled": normalized != "off",
        "recall_enabled": normalized != "off",
        "review_required": normalized == "review-first",
        "auto_approve_safe": normalized == "auto-safe",
        "store_scope": "project_local",
        "redaction_policy": "metadata_only",
        "backend": "local_json",
        "optional_backend_extension": True,
        "claim_boundary": "Project memory configures OMH-local prepared context only; it does not mutate Hermes global or internal memory.",
    }


def _selected_categories(
    values: list[str] | tuple[str, ...] | None,
    *,
    default_executor: str | None = None,
) -> list[dict[str, object]]:
    if not values:
        if default_executor:
            return [_CATEGORY_BY_ID[setup_profile_categories_for_executor(default_executor)[0]]]
        return [_CATEGORY_BY_ID["safety-first"]]
    selected: list[dict[str, object]] = []
    seen: set[str] = set()
    for raw in values:
        value = str(raw).strip()
        item = _CATEGORY_BY_CHOICE.get(value) or _CATEGORY_BY_ID.get(value)
        if not item:
            valid = ", ".join(sorted(set(_CATEGORY_BY_CHOICE) | set(_CATEGORY_BY_ID)))
            raise ValueError(f"unsupported setup profile choice: {value}; expected one of {valid}")
        item_id = str(item["id"])
        if item_id not in seen:
            selected.append(item)
            seen.add(item_id)
    return selected


def _default_executor_for_categories(selected: list[dict[str, object]], *, default_executor: str | None = None) -> str:
    if default_executor:
        return _normalize_executor(default_executor)
    ids = {str(item["id"]) for item in selected}
    if "safety-first" in ids:
        return "choose"
    if "codex-lifecycle" in ids:
        return "codex"
    if "plugin-runtime" in ids:
        return "omx-runtime"
    if "prompt-only-coding" in ids:
        return "generic"
    return "hermes"


def _normalize_executor(value: str) -> str:
    executor = canonical_executor_profile(str(value).strip())
    if executor not in CODING_EXECUTOR_TARGETS:
        valid = ", ".join(CODING_EXECUTOR_TARGETS)
        raise ValueError(f"unsupported setup default executor: {executor}; expected one of {valid}")
    return executor


def _normalize_operating_model(value: str | None) -> str:
    model = str(value or "solo-operator").strip()
    valid = operating_model_ids()
    if model not in valid:
        raise ValueError(f"unsupported operating model: {model}; expected one of {', '.join(valid)}")
    return model


def _normalize_memory_mode(value: str | None) -> str:
    mode = str(value or "auto-safe").strip()
    if mode not in PROJECT_MEMORY_MODES:
        raise ValueError(f"unsupported memory mode: {mode}; expected one of {', '.join(PROJECT_MEMORY_MODES)}")
    return mode
