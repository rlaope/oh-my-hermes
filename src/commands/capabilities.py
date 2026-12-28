from __future__ import annotations

import argparse
import json

from ..capabilities.projection import (
    CapabilityProjectionError,
    DEFAULT_PROJECTION_LIMIT,
    approve_capability_authority,
    authority_change_report,
    expand_capability,
    project_capabilities,
    request_digest,
)
from ..capabilities.registry import capability_summary, filtered_capability_snapshot, inspect_capability, list_capabilities
from ..capabilities.schema import CAPABILITY_SECTION_CHOICES
from ..capabilities.toggles import enabled_workflow_names, read_capability_policy
from ..installer import OmhError
from ..quality.capability_impact import build_capability_impact_report, format_capability_impact_summary
from ..runtime.context_budget import (
    CAPABILITY_PROJECTION_SURFACE,
    record_context_emission,
    run_context_budget,
)
from .common import _paths, _print_json, _print_wrapped, _terminal_columns, _wants_json, add_command, add_flag, command_errors


def cmd_capabilities_export(args: argparse.Namespace) -> int:
    with command_errors(ValueError):
        _print_json(filtered_capability_snapshot(args.section))
    return 0


def cmd_capabilities_list(args: argparse.Namespace) -> int:
    with command_errors(ValueError):
        payload = list_capabilities(args.section)
    if _wants_json(args):
        _print_json(payload)
        return 0
    width = _terminal_columns()
    _print_wrapped("OMH capabilities", width=width)
    for section in payload["sections"]:
        ids = section["ids"]
        _print_wrapped(f"- {section['section']}: {len(ids)}", width=width)
        if ids:
            _print_wrapped(
                ", ".join(str(item) for item in ids[:12]),
                width=width,
                indent="  ",
                subsequent_indent="  ",
            )
            if len(ids) > 12:
                _print_wrapped(f"... {len(ids) - 12} more", width=width, indent="  ")
    _print_wrapped("For machine-readable output, rerun with `--json`.", width=width)
    return 0


def cmd_capabilities_summary(args: argparse.Namespace) -> int:
    payload = capability_summary()
    if _wants_json(args):
        _print_json(payload)
        return 0
    width = _terminal_columns()
    _print_wrapped("OMH capability summary", width=width)
    _print_wrapped(
        "Use this when Hermes needs to explain what OMH can do without shell catalog approval.",
        width=width,
    )
    families = payload.get("capability_families", [])
    if isinstance(families, list) and families:
        _print_wrapped("Capability families", width=width)
        _print_wrapped(
            "Families are the user-facing front door; legacy lanes remain compatibility context.",
            width=width,
        )
        for family in families:
            if not isinstance(family, dict):
                continue
            workflows = family.get("primary_workflows", [])
            workflow_text = ", ".join(str(item) for item in workflows[:5]) if isinstance(workflows, list) else ""
            _print_wrapped(
                f"- {family.get('label', '')} ({family.get('owner_role', '')})",
                width=width,
                subsequent_indent="  ",
            )
            _print_wrapped(
                f"Use for: {family.get('use_for', '')}",
                width=width,
                indent="  ",
                subsequent_indent="    ",
            )
            _print_wrapped(
                f"Workflows: {workflow_text}",
                width=width,
                indent="  ",
                subsequent_indent="    ",
            )
        _print_wrapped("Legacy lanes", width=width)
    for lane in payload["lanes"]:
        skills = lane["primary_skills"]
        playbooks = lane["representative_playbooks"]
        _print_wrapped(
            f"- {lane['label']} ({lane['owner_role']})",
            width=width,
            subsequent_indent="  ",
        )
        _print_wrapped(
            f"Use for: {lane['use_for']}",
            width=width,
            indent="  ",
            subsequent_indent="    ",
        )
        _print_wrapped(
            f"Skills: {', '.join(str(item) for item in skills[:8])}",
            width=width,
            indent="  ",
            subsequent_indent="    ",
        )
        if playbooks:
            _print_wrapped(
                f"Playbooks: {', '.join(str(item['id']) for item in playbooks[:4])}",
                width=width,
                indent="  ",
                subsequent_indent="    ",
            )
    _print_wrapped("Boundary: capability summary is routing context, not execution evidence.", width=width)
    _print_wrapped("For machine-readable output, rerun with `--json`.", width=width)
    return 0


def cmd_capabilities_inspect(args: argparse.Namespace) -> int:
    with command_errors(ValueError):
        payload = inspect_capability(args.identifier, section=args.section)
    if _wants_json(args):
        _print_json(payload)
        return 0
    width = _terminal_columns()
    capability = payload["capability"]
    _print_wrapped(f"OMH capability: {payload['id']}", width=width, subsequent_indent="  ")
    _print_wrapped(f"Section: {payload['section']}", width=width, subsequent_indent="  ")
    if isinstance(capability, dict):
        for key in ("schema_version", "display_name", "category", "phase", "runtime_claim", "evidence_boundary"):
            if capability.get(key):
                _print_wrapped(
                    f"{key.replace('_', ' ').title()}: {capability[key]}",
                    width=width,
                    subsequent_indent="  ",
                )
    _print_wrapped("For machine-readable output, rerun with `--json`.", width=width)
    return 0


def cmd_capabilities_impact(args: argparse.Namespace) -> int:
    payload = build_capability_impact_report()
    if _wants_json(args):
        _print_json(payload)
        return 0
    print(format_capability_impact_summary(payload))
    return 0


def cmd_capabilities_project(args: argparse.Namespace) -> int:
    """Project only the capabilities one request needs, inside the task budget.

    The grant is re-derived from this install's capability policy on every call.
    `--authority-digest` is how a caller pins the grant it approved: a policy
    change between two projections produces a different digest and this command
    refuses rather than quietly serving a different view.
    """
    paths = _paths(args)
    request = str(getattr(args, "request", "") or "")
    task_id = str(getattr(args, "task_id", "") or "") or f"task-{request_digest(request)[:12]}"
    offered = enabled_workflow_names(read_capability_policy(paths))

    try:
        authority = approve_capability_authority(task_id=task_id, granted_capabilities=offered)
    except CapabilityProjectionError as exc:
        raise OmhError(str(exc)) from exc

    approved_digest = str(getattr(args, "authority_digest", "") or "")
    if approved_digest:
        change = authority_change_report(approved_digest, authority)
        if not change["unchanged"]:
            if _wants_json(args):
                _print_json(change)
            else:
                print(f"OMH capability authority changed for {task_id}")
                print(f"  Approved digest: {change['approved_digest']}")
                print(f"  Current digest:  {change['current_digest']}")
                print("  Re-approve the capability authority before reusing this projection.")
            return 2

    budget = run_context_budget(paths, task_id, surface=CAPABILITY_PROJECTION_SURFACE)
    try:
        projection = project_capabilities(
            request,
            authority=authority,
            budget=budget,
            offered_capabilities=offered,
            limit=int(getattr(args, "limit", DEFAULT_PROJECTION_LIMIT)),
        )
        expand = str(getattr(args, "expand", "") or "")
        payload = expand_capability(projection, expand) if expand else projection.to_dict()
    except CapabilityProjectionError as exc:
        raise OmhError(str(exc)) from exc
    except ValueError as exc:
        raise OmhError(str(exc)) from exc

    record_context_emission(
        paths,
        task_id,
        surface=CAPABILITY_PROJECTION_SURFACE,
        byte_count=len(json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)),
    )

    if _wants_json(args):
        _print_json(payload)
        return 0
    if expand:
        _print_capability_expansion(payload)
    else:
        _print_capability_projection(payload)
    return 0


def _print_capability_projection(payload: dict[str, object]) -> None:
    authority = payload.get("authority", {})
    authority = authority if isinstance(authority, dict) else {}
    print(f"OMH capability projection for task {payload.get('task_id', '')}")
    if payload.get("degraded"):
        drop = payload.get("budget_drop", {})
        drop = drop if isinstance(drop, dict) else {}
        print("  Degraded: this task exhausted its context budget; no capability detail was emitted.")
        print(f"  Dropped: {', '.join(str(item) for item in drop.get('dropped_capabilities', []))}")
        print(f"  Bytes: {drop.get('projected_bytes', 0)} needed, {drop.get('remaining_bytes', 0)} remaining.")
    included = payload.get("included", [])
    if isinstance(included, list) and included:
        print("Relevant capabilities")
        for entry in included:
            if not isinstance(entry, dict):
                continue
            print(f"- {entry.get('capability', '')} ({entry.get('family', '')})")
            print(f"  {entry.get('summary', '')}")
            print(f"  Why: {entry.get('match_reason', '')}")
    summary = payload.get("exclusion_summary", {})
    if isinstance(summary, dict) and summary:
        print("Excluded")
        for reason, count in sorted(summary.items()):
            print(f"  {reason}: {count}")
    print(f"Offered: {payload.get('offered_count', 0)}; included: {payload.get('included_count', 0)}.")
    print("Expansion is explicit: rerun with `--expand <capability>` for exact detail.")
    print("For machine-readable output, rerun with `--json`.")


def _print_capability_expansion(payload: dict[str, object]) -> None:
    detail = payload.get("detail", {})
    detail = detail if isinstance(detail, dict) else {}
    print(f"OMH capability detail: {payload.get('capability', '')}")
    print(f"Family: {payload.get('family', '')}")
    for key in ("description", "category", "phase", "hermes_role", "primary_harness"):
        if detail.get(key):
            print(f"{key.replace('_', ' ').title()}: {detail[key]}")
    print("Boundary: expanded detail is catalog metadata, not execution evidence.")
    print("For machine-readable output, rerun with `--json`.")


def _add_capabilities_commands(sub) -> None:
    capabilities = add_command(
        sub, "capabilities", cmd_capabilities_summary,
        "Inspect OMH capability manifests for Hermes/plugin/wrapper use.",
    )
    add_flag(capabilities, "--json", "Print the default machine-readable capability summary.")
    capabilities_sub = capabilities.add_subparsers(dest="capabilities_command")

    export = add_command(capabilities_sub, "export", cmd_capabilities_export, "Export the deterministic OMH capability manifest.")
    export.add_argument("--section", choices=CAPABILITY_SECTION_CHOICES, default=None)
    add_flag(export, "--json", "Accepted for consistency; export is always machine-readable JSON.")

    list_cmd = add_command(capabilities_sub, "list", cmd_capabilities_list, "List capability ids by section.")
    list_cmd.add_argument("--section", choices=CAPABILITY_SECTION_CHOICES, default=None)
    add_flag(list_cmd, "--json", "Print machine-readable capability id lists.")

    summary = add_command(capabilities_sub, "summary", cmd_capabilities_summary, "Summarize OMH lanes, representative skills, and playbooks.")
    add_flag(summary, "--json", "Print machine-readable capability summary.")

    impact = add_command(
        capabilities_sub, "impact", cmd_capabilities_impact,
        "Separate proven routing impact from host, provider, verification, and outcome claims.",
    )
    add_flag(impact, "--json", "Print the machine-readable impact report.")

    project = add_command(
        capabilities_sub, "project", cmd_capabilities_project,
        "Project only the capabilities one request needs, inside the declared context budget.",
    )
    project.add_argument("request", nargs="?", default="", help="The outcome the user asked for.")
    project.add_argument("--limit", type=int, default=DEFAULT_PROJECTION_LIMIT, help="Maximum capabilities to include.")
    project.add_argument("--task-id", default="", help="Ledger and authority id; defaults to a digest of the request.")
    project.add_argument("--expand", default="", help="Return exact detail for one already-projected capability.")
    project.add_argument(
        "--authority-digest",
        default="",
        help="Refuse the projection when the re-derived authority no longer matches this approved digest.",
    )
    add_flag(project, "--json", "Print the machine-readable projection payload.")

    inspect = add_command(capabilities_sub, "inspect", cmd_capabilities_inspect, "Inspect one capability by id.")
    inspect.add_argument("identifier")
    inspect.add_argument("--section", choices=CAPABILITY_SECTION_CHOICES, default=None)
    add_flag(inspect, "--json", "Print the full machine-readable capability.")
