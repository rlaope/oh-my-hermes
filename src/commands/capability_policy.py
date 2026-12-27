"""`omh capability-policy` -- inspect and change which families this install offers.

Named singular on purpose. `omh capabilities {list,summary,inspect,export}`
already exists and REPORTS what OMH can do; this group CHANGES what one local
install offers. Two plural/singular neighbours are easier to keep apart than
two verbs hidden inside one noun.

Plain text is the default and `--json` is the opt-in, matching every other
polled surface in this package.
"""

from __future__ import annotations

import argparse
import os

from ..capabilities.families import capability_family_cards
from ..capabilities.toggles import (
    CapabilityPolicyError,
    build_capability_policy,
    build_default_build_owner_policy,
    default_build_owner_id,
    disabled_family_ids,
    disabled_family_workflows,
    enabled_workflow_names,
    family_is_enabled,
    family_labels_by_id,
    normalize_family_id,
    org_rule_source_attestation_key_path,
    org_rule_source_enabled,
    org_rule_source_path,
    read_capability_policy,
    read_default_build_owner_policy,
    read_org_rule_source_policy,
    resolve_default_build_owner_target,
    retained_core_skills,
    toggleable_family_ids,
    write_default_build_owner_policy,
)
from ..install.config_adapter import (
    ConfigWriteRefused,
    disabled_skills,
    ensure_disabled_skills,
    read_config,
    remove_disabled_skills,
    update_config,
)
from ..install.installer import skill_directory_name, skill_footprint_reconcile_hint
from ..local_store import locked_json_update
from ..routing.policy import RETIRED_SKILL_TARGETS
from . import pr_delivery as _pr_delivery_cli  # the person-only checks `pr-delivery on/off` already use
from .common import _paths, _print_json, _wants_json

# From `quickstart`, not `setup`: `setup` registers this module's subparser, so
# importing it back here would close an import cycle. `quickstart` imports only
# `common`, which keeps the chain setup -> capability_policy -> quickstart open.
from .quickstart import _color, _use_color


def _family_use_for() -> dict[str, str]:
    return {str(card["id"]): str(card.get("use_for", "")) for card in capability_family_cards()}


def _family_hermes_skill_names(family_id: str) -> list[str]:
    workflows = disabled_family_workflows(build_capability_policy([family_id]))
    return sorted({skill_directory_name(workflow) for workflow in workflows})


def _family_retired_hermes_skill_names(family_id: str) -> list[str]:
    """Names an older release hid for skills since folded into this family; nothing else clears them."""
    workflows = disabled_family_workflows(build_capability_policy([family_id]))
    return sorted({skill_directory_name(name) for name, target in RETIRED_SKILL_TARGETS.items() if target in workflows})


def _safe_hermes_disabled_skills(paths) -> list[str]:
    try:
        return sorted(set(disabled_skills(read_config(paths.hermes_config_path))))
    except (OSError, UnicodeDecodeError):
        return []


def _policy_report(paths) -> dict[str, object]:
    policy = read_capability_policy(paths)
    disabled = disabled_family_ids(policy)
    labels = family_labels_by_id()
    use_for = _family_use_for()
    hermes_disabled = _safe_hermes_disabled_skills(paths)
    hermes_disabled_set = set(hermes_disabled)
    disabled_workflow_list = list(disabled_family_workflows(policy))
    hidden_disabled_skills = sorted(
        {
            skill_directory_name(workflow)
            for workflow in disabled_workflow_list
            if skill_directory_name(workflow) in hermes_disabled_set
        }
    )
    reconcile_hint = skill_footprint_reconcile_hint(paths)
    families = [
        {
            "id": family_id,
            "label": labels.get(family_id, family_id),
            "use_for": use_for.get(family_id, ""),
            "enabled": family_id not in disabled,
            "reverse_command": (
                f"omh capability-policy enable {family_id}"
                if family_id in disabled
                else f"omh capability-policy disable {family_id}"
            ),
        }
        for family_id in toggleable_family_ids()
    ]
    # The org safety rule source is the other setup-profile policy this group
    # owns. It is reported, never changed here: turning it on is a deliberate
    # local edit, and reporting it keeps the opt-in visible instead of hidden.
    org_policy = read_org_rule_source_policy(paths)
    default_build_owner_policy = read_default_build_owner_policy(paths)
    return {
        "schema_version": "omh_capability_policy_report/v1",
        "policy": policy,
        "families": families,
        "disabled_families": list(disabled),
        "disabled_workflows": disabled_workflow_list,
        "enabled_workflow_count": len(enabled_workflow_names(policy)),
        "retained_core_skills": list(retained_core_skills()),
        "hermes_disabled_skills": hermes_disabled,
        "hidden_disabled_family_skills": hidden_disabled_skills,
        "reconcile_hint": reconcile_hint,
        "org_rule_source_policy": org_policy,
        "org_rule_source_enabled": org_rule_source_enabled(org_policy),
        "org_rule_source_path": org_rule_source_path(org_policy),
        "org_rule_source_attestation_key_path": org_rule_source_attestation_key_path(org_policy),
        "default_build_owner_policy": default_build_owner_policy,
        "default_build_owner": default_build_owner_id(default_build_owner_policy),
        "setup_profile_path": str(paths.setup_profile_path),
    }


def cmd_capability_policy_status(args: argparse.Namespace) -> int:
    payload = _policy_report(_paths(args))
    if _wants_json(args):
        _print_json(payload)
    else:
        _print_capability_policy_summary(payload)
    return 0


def cmd_capability_policy_disable(args: argparse.Namespace) -> int:
    return _apply(args, turn_on=False)


def cmd_capability_policy_enable(args: argparse.Namespace) -> int:
    return _apply(args, turn_on=True)


def _apply(args: argparse.Namespace, *, turn_on: bool) -> int:
    paths = _paths(args)
    try:
        family_id = normalize_family_id(str(getattr(args, "family", "") or ""))
    except CapabilityPolicyError as error:
        print(str(error))
        return 2

    dry_run = bool(getattr(args, "dry_run", False))
    sync_hermes = bool(getattr(args, "unhide_in_hermes" if turn_on else "hide_in_hermes", False))
    hermes_skill_names = _family_hermes_skill_names(family_id)
    hermes_sync_payload: dict[str, object] | None = None
    current = already = preview = update = None

    def _sync_hermes_disabled(config_text: str) -> object:
        if turn_on:
            return remove_disabled_skills(
                config_text, [*hermes_skill_names, *_family_retired_hermes_skill_names(family_id)]
            )
        return ensure_disabled_skills(config_text, hermes_skill_names)

    def _switch(profile: dict[str, object]) -> dict[str, object] | None:
        nonlocal current, already, preview, update
        current = read_capability_policy(paths)
        already = family_is_enabled(current, family_id) == turn_on
        disabled = {*disabled_family_ids(current)} - {family_id}
        preview = build_capability_policy(disabled if turn_on else {*disabled, family_id})
        if sync_hermes:
            update = update_config(paths.hermes_config_path, _sync_hermes_disabled, omh_home=paths.omh_home, dry_run=dry_run)
        return None if already else {**profile, "capability_policy": preview}

    try:
        if dry_run:
            _switch({})
        else:  # locked before anything is decided: another switch of this family is over, and a busy profile leaves the Hermes config alone
            locked_json_update(paths.setup_profile_path, _switch, private=True)
    except (ConfigWriteRefused, ValueError, OSError) as error:
        print(str(error))
        return 2

    if update is not None:
        hermes_sync_payload = {
            "requested": True,
            "action": "unhide" if turn_on else "hide",
            "config_path": str(paths.hermes_config_path),
            "skill_names": hermes_skill_names,
            "changed": update.changed,
            "written": update.written,
            "dry_run": dry_run,
            "message": update.message,
            "files_removed": False,
            "update_safe": True,
        }

    effective_already = already and (not sync_hermes or not bool((hermes_sync_payload or {}).get("changed")))
    if sync_hermes:
        reverse_command = (
            f"omh capability-policy disable {family_id} --hide-in-hermes"
            if turn_on
            else f"omh capability-policy enable {family_id} --unhide-in-hermes"
        )
    else:
        reverse_command = f"omh capability-policy {'disable' if turn_on else 'enable'} {family_id}"

    payload: dict[str, object] = {
        "schema_version": "omh_capability_policy_change/v1",
        "family": family_id,
        "requested_state": "enabled" if turn_on else "disabled",
        "already_in_state": effective_already,
        "dry_run": dry_run,
        "policy_before": current,
        "policy_after": preview,
        "affected_workflows": list(
            disabled_family_workflows(build_capability_policy([family_id]))
        ),
        "retained_core_skills": list(retained_core_skills()),
        "reverse_command": reverse_command,
    }
    if hermes_sync_payload is not None:
        payload["hermes_skills_sync"] = hermes_sync_payload
    elif turn_on:
        still_hidden = sorted(set(hermes_skill_names) & set(_safe_hermes_disabled_skills(paths)))
        if still_hidden:
            payload["still_hidden_in_hermes"] = still_hidden

    if _wants_json(args):
        _print_json(payload)
    else:
        _print_capability_policy_change(payload)
    return 0


def _print_capability_policy_summary(payload: dict[str, object]) -> None:
    use_color = _use_color()
    families = payload.get("families", [])
    disabled = payload.get("disabled_families", [])
    print(_color("OMH capability policy", "1;36", use_color))
    print(_color("Families", "1;32", use_color))
    if isinstance(families, list):
        for family in families:
            if not isinstance(family, dict):
                continue
            mark = "on " if family.get("enabled") else "OFF"
            print(f"  [{mark}] {family.get('id', '')} - {family.get('label', '')}")
    print(_color("Summary", "1;32", use_color))
    print(f"  Offered workflows: {payload.get('enabled_workflow_count', 0)}")
    if isinstance(disabled, list) and disabled:
        workflows = payload.get("disabled_workflows", [])
        count = len(workflows) if isinstance(workflows, list) else 0
        print(f"  Disabled families: {', '.join(str(item) for item in disabled)}")
        print(f"  Withheld workflows: {count}")
        hidden = payload.get("hidden_disabled_family_skills", [])
        if isinstance(hidden, list) and hidden:
            print(f"  Hidden in Hermes skills.disabled: {len(hidden)}")
    else:
        print("  Disabled families: none")
    core = payload.get("retained_core_skills", [])
    if isinstance(core, list):
        print(f"  Always retained: {', '.join(str(item) for item in core)}")
    if payload.get("org_rule_source_enabled"):
        print(f"  Org safety rule source: on ({payload.get('org_rule_source_path', '')})")
        key_path = str(payload.get("org_rule_source_attestation_key_path", ""))
        # "Local attestation", never "signature": the key is symmetric, so this
        # line must not read as a provenance claim in a terminal either.
        if key_path:
            print(f"  Local rule attestation: required (key {key_path})")
        else:
            print("  Local rule attestation: not required")
    else:
        print("  Org safety rule source: off")
    default_owner = str(payload.get("default_build_owner", "") or "")
    if default_owner:
        print(f"  Default dag-ulw build owner: {default_owner}")
    else:
        print("  Default dag-ulw build owner: off (per-request naming required)")
    print(_color("Next", "1;32", use_color))
    reconcile_hint = payload.get("reconcile_hint")
    if isinstance(reconcile_hint, dict) and reconcile_hint.get("hint"):
        print(f"  Hint: {reconcile_hint['hint']}")
    print("  Disable one with `omh capability-policy disable <family-id>` (add `--hide-in-hermes` to also hide it in Hermes skills.disabled).")
    print(f"  Policy file: {payload.get('setup_profile_path', '')}")


def _print_capability_policy_change(payload: dict[str, object]) -> None:
    use_color = _use_color()
    family = str(payload.get("family", ""))
    state = str(payload.get("requested_state", ""))
    print(_color(f"OMH capability policy: {family} -> {state}", "1;36", use_color))
    if payload.get("already_in_state"):
        print(f"  No change: {family} is already {state}.")
    elif payload.get("dry_run"):
        print(f"  Dry run: {family} would be {state}; nothing was written.")
    else:
        print(f"  {family} is now {state}.")
    workflows = payload.get("affected_workflows", [])
    if isinstance(workflows, list) and workflows:
        print(_color("Workflows in this family", "1;32", use_color))
        for name in workflows:
            print(f"  - {name}")
    core = payload.get("retained_core_skills", [])
    if isinstance(core, list) and core:
        print(f"  Core skills always retained: {', '.join(str(item) for item in core)}")
    hermes_sync = payload.get("hermes_skills_sync")
    if isinstance(hermes_sync, dict) and hermes_sync.get("requested"):
        action = str(hermes_sync.get("action", ""))
        config_path = str(hermes_sync.get("config_path", ""))
        skill_names = hermes_sync.get("skill_names", [])
        count = len(skill_names) if isinstance(skill_names, list) else 0
        if not hermes_sync.get("changed"):
            print(f"  Hermes skills.disabled ({config_path}): no change ({hermes_sync.get('message', '')}).")
        elif hermes_sync.get("dry_run"):
            verb = "unhide" if action == "unhide" else "hide"
            print(f"  Hermes skills.disabled ({config_path}): dry run would {verb} {count} skill(s); nothing was written.")
        else:
            verb = "unhidden in" if action == "unhide" else "hidden in"
            print(f"  Hermes skills.disabled ({config_path}): {count} skill(s) {verb} config.yaml (non-destructive, update-safe).")
    still_hidden = payload.get("still_hidden_in_hermes")
    if isinstance(still_hidden, list) and still_hidden:
        print(
            f"  Note: {len(still_hidden)} skill(s) of {family} remain in Hermes skills.disabled; "
            f"run `omh capability-policy enable {family} --unhide-in-hermes` to show them again."
        )
    print(_color("Reverse", "1;32", use_color))
    print(f"  {payload.get('reverse_command', '')}")


def _default_build_owner_refusal(target: str, owner_before: str, already: bool) -> tuple[str, str] | None:
    """(reason, message) when this process may not change the standing owner, else None."""
    marker = _pr_delivery_cli.hermes_marker(os.environ)
    if marker:
        return ("inside_hermes_session",
                f"Refused: this runs inside a Hermes session ({marker} is set). Only the person sets or clears the "
                "standing default dag-ulw build owner, at their own terminal, outside Hermes.")
    if target and not already and not _pr_delivery_cli.confirm_on_terminal(
        f"Make {target} the standing coding owner of every dag-ulw build node whose request names no owner "
        f"(was: {owner_before or 'off'})? Type yes: "
    ):
        return ("not_confirmed", "Refused: setting a default build owner needs a yes typed at your own terminal.")
    return None


def cmd_capability_policy_default_build_owner(args: argparse.Namespace) -> int:
    paths = _paths(args)
    current = read_default_build_owner_policy(paths)
    owner_before = default_build_owner_id(current)
    raw_owner = getattr(args, "owner", None)
    if raw_owner is None:
        payload: dict[str, object] = {
            "schema_version": "omh_default_build_owner_status/v1",
            "owner": owner_before,
            "policy": current,
            "setup_profile_path": str(paths.setup_profile_path),
        }
        if _wants_json(args):
            _print_json(payload)
        else:
            use_color = _use_color()
            print(_color("OMH default dag-ulw build owner", "1;36", use_color))
            if owner_before:
                print(f"  Standing default build owner: {owner_before}")
                print("  Turn off with `omh capability-policy default-build-owner off`.")
            else:
                print("  Standing default build owner: off (per-request naming required)")
                print("  Set one with `omh capability-policy default-build-owner <owner>`.")
            print(f"  Policy file: {paths.setup_profile_path}")
        return 0

    try:
        target = resolve_default_build_owner_target(paths, str(raw_owner))
    except CapabilityPolicyError as error:
        print(str(error))
        return 2

    already = target == owner_before
    dry_run = bool(getattr(args, "dry_run", False))
    if not dry_run:
        # Person-only, like `pr-delivery on/off`: a change refuses inside a Hermes session, and naming an owner (which
        # spends the person's quota on every later dag-ulw run) needs a yes typed at a terminal a person can see.
        # A dry run writes nothing, so it stays available to the bot.
        refusal = _default_build_owner_refusal(target, owner_before, already)
        if refusal:
            if _wants_json(args):
                _print_json({"schema_version": "omh_default_build_owner_change/v1", "refused": True,
                             "reason": refusal[0], "message": refusal[1]})
            else:
                print(refusal[1])
            return _pr_delivery_cli.EXIT_REFUSED
    preview = build_default_build_owner_policy(target)
    change_payload: dict[str, object] = {
        "schema_version": "omh_default_build_owner_change/v1",
        "owner_before": owner_before,
        "owner_after": target,
        "already_in_state": already,
        "dry_run": dry_run,
        "policy_before": current,
        "policy_after": preview,
        "reverse_command": (
            f"omh capability-policy default-build-owner {owner_before}"
            if owner_before
            else "omh capability-policy default-build-owner off"
        ),
        "setup_profile_path": str(paths.setup_profile_path),
    }
    if not dry_run and not already:
        change_payload["policy_after"] = write_default_build_owner_policy(paths, target)

    if _wants_json(args):
        _print_json(change_payload)
    else:
        use_color = _use_color()
        label = target or "off"
        print(_color(f"OMH default dag-ulw build owner -> {label}", "1;36", use_color))
        if already:
            print(f"  No change: default dag-ulw build owner is already {label}.")
        elif dry_run:
            print(f"  Dry run: default dag-ulw build owner would be {label}; nothing was written.")
        else:
            print(f"  Default dag-ulw build owner is now {label}.")
        print(f"  Reverse: {change_payload['reverse_command']}")
    return 0
