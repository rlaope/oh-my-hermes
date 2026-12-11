from __future__ import annotations

import argparse

from ..maintenance.cron_proof import cron_proof_payload
from ..maintenance.watch_view import (
    HEALTH_FILTER_CHOICES,
    build_watches_view,
    format_watches_text,
)
from .common import _paths, _print_json, _wants_json


def cmd_watches(args: argparse.Namespace) -> int:
    """Show multi-profile watches and cron health (read-only)."""
    proof = cron_proof_payload(_paths(args).hermes_home)
    view = build_watches_view(
        proof,
        profile=getattr(args, "profile", None),
        health=getattr(args, "health", None),
    )
    if _wants_json(args):
        _print_json(view)
    else:
        print(format_watches_text(view, detail=bool(getattr(args, "detail", False))))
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
