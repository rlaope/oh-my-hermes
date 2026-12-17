"""Maintainer control for local self-diagnosis. Imported only on demand."""

from __future__ import annotations

import argparse
from pathlib import Path
import sqlite3

from ..core.errors import OmhError
from .common import _paths, _print_json, _wants_json


def add_self_check(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("self-check", help="Exercise OMH in disposable homes and replay observed regressions.")
    parser.add_argument("--seed", type=int, help="Unsigned 32-bit sequence seed (default 0).")
    parser.add_argument("--trials", type=int, help="Generated order trials, 1 to 256 (default 16).")
    parser.add_argument("--replay", type=Path, help="Re-run a previous synthetic failure twice from its JSON report.")
    parser.add_argument("--local-signals", action="store_true", help="Read bounded observations from the selected profile.")
    parser.add_argument("--record", action="store_true", help="Keep a private, rolling metadata history for this profile.")
    parser.add_argument("--issue-index", type=Path, help="Compare a local JSON snapshot of issue and PR titles.")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="Print observations, minimized traces and local drafts.")
    output.add_argument("--alerts-only", action="store_true", help="With --record, print new or recurring symptoms only.")
    parser.set_defaults(func=cmd_self_check)


def cmd_self_check(args: argparse.Namespace) -> int:
    from ..quality.self_check import observe, read_input, replay_target
    from ..quality.self_check_history import record
    from ..quality.self_check_triage import issue_index, prepare, summary

    if args.alerts_only and not args.record:
        raise OmhError("--alerts-only requires --record")
    if args.replay and (args.seed is not None or args.trials is not None):
        raise OmhError("--replay supplies its own seed and trials")
    paths = _paths(args)
    try:
        seed, trials, targets = args.seed or 0, 16 if args.trials is None else args.trials, None
        if args.replay:
            seed, trials, targets = replay_target(read_input(args.replay))
        index = issue_index(read_input(args.issue_index)) if args.issue_index else None
        homes = (paths.hermes_home, paths.omh_home) if args.local_signals else None
        report = observe(seed=seed, trials=trials, homes=homes, replay=targets)
        prepare(report, index)
        if args.record:
            record(report, omh_home=paths.omh_home, hermes_home=paths.hermes_home)
    except (OSError, sqlite3.Error, ValueError, TypeError, RecursionError) as exc:
        raise OmhError("Self-check could not complete. Check inputs, profile access and history integrity.") from exc
    if not args.alerts_only and _wants_json(args):
        _print_json(report)
    else:
        message = summary(report, quiet=args.alerts_only)
        if message:
            print(message)
    if report["synthetic_status"] == "incomplete":
        return 2
    if report["synthetic_status"] == "reproduced" and not args.alerts_only:
        return 1
    return 0
