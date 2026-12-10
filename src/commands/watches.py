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

    watches_sub = watches.add_subparsers(dest="watches_command")
    remediate = watches_sub.add_parser(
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
