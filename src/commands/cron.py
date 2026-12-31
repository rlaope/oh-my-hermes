"""Read-only cron policy audit CLI (`omh cron audit [--json]`)."""

from __future__ import annotations

import argparse

from ..maintenance.cron_audit import cron_audit_payload, format_cron_audit_text
from .common import _paths, _print_json, _wants_json, add_command, add_json_flag


def cmd_cron_audit(args: argparse.Namespace) -> int:
    """Audit Hermes cron configuration, jobs, suggestions, and recent failures (read-only)."""
    paths = _paths(args)
    payload = cron_audit_payload(paths.omh_home, paths.hermes_home)
    if _wants_json(args):
        _print_json(payload)
    else:
        print(format_cron_audit_text(payload))
    return 0


def _add_cron_commands(sub: argparse._SubParsersAction) -> None:
    cron_parser = sub.add_parser("cron", help="Inspect Hermes cron policy posture (read-only).")
    cron_sub = cron_parser.add_subparsers(dest="cron_command", metavar="<subcommand>", required=True)
    audit = add_command(
        cron_sub,
        "audit",
        cmd_cron_audit,
        "Read-only audit of cron.proactive, pending suggestions, unbounded jobs, failures, and run frequency.",
    )
    add_json_flag(audit)