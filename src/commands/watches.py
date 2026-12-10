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
