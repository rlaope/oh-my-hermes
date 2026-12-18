from __future__ import annotations

import argparse
import os
import sys

from ..maintenance.cron_proof import cron_proof_payload
from ..maintenance.watch_view import (
    HEALTH_FILTER_CHOICES,
    build_watches_view,
    format_watches_text,
)
from ..tui.kanban_actions import KanbanError
from ..workflows.watch_remediation import (
    WatchRemediationError,
    format_watch_remediation_text,
    remediate_watch,
)
from .common import _paths, _print_json, _wants_json


def cmd_watches(args: argparse.Namespace) -> int:
    """Show multi-profile watches and cron health (read-only)."""
    paths = _paths(args)
    proof = cron_proof_payload(paths.hermes_home)
    detail = bool(getattr(args, "detail", False))
    intent_links = None
    if detail:
        from ..workflows.recurring_intent_reconcile import watch_intent_links

        intent_links = watch_intent_links(paths, proof)
    view = build_watches_view(
        proof,
        profile=getattr(args, "profile", None),
        health=getattr(args, "health", None),
        intent_links=intent_links,
    )
    if _wants_json(args):
        _print_json(view)
    else:
        print(format_watches_text(view, detail=detail))
    return 0


def cmd_watches_remediate(args: argparse.Namespace) -> int:
    """Prepare watch remediation locally and optionally create a Kanban worktree triage ticket."""
    paths = _paths(args)
    try:
        packet = remediate_watch(
            paths.hermes_home,
            args.target,
            board=getattr(args, "board", "default"),
            assignee=getattr(args, "assignee", None),
            project=getattr(args, "project", None),
            create_ticket=bool(getattr(args, "create_ticket", False)),
            omh_home=paths.omh_home,
            environ=os.environ,
        )
    except (WatchRemediationError, KanbanError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    if _wants_json(args):
        _print_json(packet)
    else:
        print(format_watch_remediation_text(packet))
    return 0


def cmd_watch_action(args: argparse.Namespace) -> int:
    from ..core.errors import OmhError
    from ..tui.watch_actions import WatchActionError, WatchActions

    action = args.watch_action
    profile, sep, target = args.target.partition(":")
    if not sep:
        if action == "doctor":
            if args.profile not in (None, profile):
                raise OmhError("Use one profile for cron doctor; --profile conflicts with the target.")
            target = ""
        else:
            profile, target = args.profile or "default", profile
    elif not profile or not target or args.profile not in (None, profile):
        raise OmhError("Use an exact PROFILE:ID with no conflicting --profile.")
    if action == "run" and not args.foreground:
        raise OmhError("Run requires --foreground; Hermes runs this command synchronously.")
    if action == "run" and _wants_json(args):
        raise OmhError("Foreground run uses the terminal directly; omit --json.")
    try:
        result = WatchActions(_paths(args).hermes_home).execute(
            action, profile, None if action == "ack-incident" else target or None,
            incident_id=target if action == "ack-incident" else None,
            foreground=getattr(args, "foreground", False),
        )
    except WatchActionError as exc:
        raise OmhError(str(exc)) from exc
    if _wants_json(args):
        _print_json(result.to_dict())
    else:
        print(result.summary)
        if result.output and result.output != result.summary:
            print(result.output)
    return int(result.status in ("failed", "timed_out", "findings", "unverified"))


def _add_watches_commands(sub) -> None:
    watches = sub.add_parser(
        "watches",
        help="Show 4-state watch and cron health across Hermes profiles (read-only).",
    )
    watches.add_argument(
        "--profile",
        default=None,
        help="Filter to a single Hermes profile.",
    )
    watches.add_argument(
        "--health",
        choices=HEALTH_FILTER_CHOICES,
        default=None,
        help="Filter watches to one consumer health state (or never_ran / unreadable).",
    )
    watches.add_argument(
        "--detail",
        action="store_true",
        default=False,
        help="Show execution, delivery, and incident details for each job.",
    )
    watches.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Print machine-readable JSON output.",
    )
    watches.set_defaults(func=cmd_watches)
    actions = watches.add_subparsers(dest="watch_action", metavar="ACTION")
    for verb, target_help in (
        ("pause", "[PROFILE:]JOB_ID"), ("resume", "[PROFILE:]JOB_ID"),
        ("cancel", "[PROFILE:]JOB_ID"), ("ack-incident", "[PROFILE:]INCIDENT_ID"),
        ("doctor", "PROFILE or PROFILE:JOB_ID"), ("run", "[PROFILE:]JOB_ID"),
    ):
        command = actions.add_parser(verb, help=f"{verb.capitalize()} via the native Hermes CLI.")
        command.add_argument("target", metavar=target_help)
        command.add_argument("--profile", default=argparse.SUPPRESS, help="Profile for an unqualified ID.")
        command.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
        if verb == "run":
            command.add_argument("--foreground", action="store_true", help="Wait for Hermes in this terminal.")
        command.set_defaults(func=cmd_watch_action)

    remediate = actions.add_parser(
        "remediate",
        help="Prepare watch remediation locally and optionally create a Kanban worktree triage ticket.",
    )
    remediate.add_argument(
        "target",
        help="Watch target as <profile>:<job_id> (or <job_id> for default profile).",
    )
    remediate.add_argument(
        "--board",
        default="default",
        help="Kanban board slug (default: default).",
    )
    remediate.add_argument(
        "--assignee",
        default=None,
        help="Optional Hermes profile to assign on the triage ticket.",
    )
    remediate.add_argument(
        "--project",
        default=None,
        help="Optional Hermes project ID or slug (validated against projects.db).",
    )
    mode_group = remediate.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--create-ticket",
        action="store_true",
        default=False,
        help="Explicitly invoke Hermes Kanban CLI to create/deduplicate the worktree triage ticket.",
    )
    mode_group.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Prepare the remediation packet locally without spawning Hermes (default).",
    )
    remediate.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Print machine-readable JSON output.",
    )
    remediate.set_defaults(func=cmd_watches_remediate)
