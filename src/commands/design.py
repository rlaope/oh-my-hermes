from __future__ import annotations

import argparse

from ..catalogs.design_cadence import CADENCE_SOURCES, prepare_design_cadence
from ..catalogs.design_contrast import CONTRAST_THRESHOLDS, prepare_design_contrast
from ..catalogs.design_craft import CAPABILITIES, INTENTS, INTERACTION_TRIALS, STUDIES, prepare_design_study
from ..catalogs.design_data import (
    DESIGN_DATA_CONTEXTS,
    DESIGN_DATA_KINDS,
    query_design_data,
)
from ..catalogs.design_repetition import prepare_design_repetition
from .common import _print_requested_json, add_command, add_flag, command_errors


DESIGN_EPILOG = """Data kinds:
  palette  Product-context color palettes as named role tokens.
  font     Display/body font pairings with fallbacks and CJK notes.
  ux       UX guidelines with the contexts they apply to and why they hold.

Examples:
  omh design data --kind palette --context fintech
  omh design data --kind font --context mobile
  omh design data --kind ux --context data-viz --json
  omh design cadence --source callback --fps 120 --intervals-ms 8.3 8.4 25 8.3 --json
  omh design contrast --ink '#143250CC' --against '#FAF5EB' --against '#96A5B4'
  omh design repetition --axis layout --sample checkout centered --sample ops centered --locked brand centered
  omh design study --surface feed --intent verify --can pixels
  omh design study --surface motion --intent verify --can pixels --can playback --json
  omh design study --surface identity --intent explore --minimal
  omh design study --surface interaction --intent verify --pattern scrub --can interaction

Boundary:
  Design reference rows are prepared local data. They inform a DESIGN.md contract;
  the contract still gates implementation. No network call, no model call, no
  rendered UI, and no visual-QA evidence is produced here.
"""


def cmd_design_data(args: argparse.Namespace) -> int:
    with command_errors(ValueError):
        payload = query_design_data(args.kind, args.context)
    if not _print_requested_json(args, payload):
        _print_design_data_summary(payload)
    return 0


def _print_design_data_summary(payload: dict[str, object]) -> None:
    kind = str(payload["kind"])
    context = str(payload["context"])
    scope = context or "all contexts"
    print(f"Design reference data: {kind} ({scope})")
    print(f"Rows: {payload['count']}")
    rows = payload["rows"]
    if not isinstance(rows, list) or not rows:
        print("")
        print("No rows for this kind and context. Try a different --context.")
        print(f"Available contexts: {', '.join(DESIGN_DATA_CONTEXTS)}")
        return
    for row in rows:
        print("")
        if kind == "palette":
            _print_palette_row(row)
        elif kind == "font":
            _print_font_row(row)
        else:
            _print_ux_row(row)
    print("")
    print(str(payload["evidence_boundary"]))
    print("For machine-readable output, rerun with `--json`.")


def _row_header(row: dict[str, object]) -> str:
    contexts = row.get("contexts", [])
    labels = ", ".join(str(item) for item in contexts) if isinstance(contexts, list) else ""
    return f"{row.get('name', '')} [{labels}]"


def _print_palette_row(row: dict[str, object]) -> None:
    print(f"{_row_header(row)} ({row.get('mode', '')})")
    roles = row.get("roles", {})
    if isinstance(roles, dict):
        for role, value in roles.items():
            print(f"- {role}: {value}")
    print(f"Note: {row.get('note', '')}")


def _print_font_row(row: dict[str, object]) -> None:
    print(_row_header(row))
    print(f"- display: {row.get('display_stack', '')}")
    print(f"- body: {row.get('body_stack', '')}")
    print(f"- cjk: {row.get('cjk_note', '')}")
    print(f"Note: {row.get('note', '')}")


def _print_ux_row(row: dict[str, object]) -> None:
    print(_row_header(row))
    print(f"- guideline: {row.get('guideline', '')}")
    print(f"- why: {row.get('rationale', '')}")


def cmd_design_study(args: argparse.Namespace) -> int:
    with command_errors(ValueError):
        study = prepare_design_study(
            args.surface, args.intent, tuple(args.can), minimal=args.minimal, pattern=args.pattern,
        )
    if _print_requested_json(args, study):
        return 0
    print(f"Design study for {args.surface} ({args.intent})")
    print(study["method"])
    print(study["question"])
    if study["techniques"]:
        print("Optional approaches. Adapt, replace or skip them to suit the brief.")
    for technique in study["techniques"]:
        print(f"- {technique}")
    if study["challenge"]:
        print(f"Optional stress test on a copy. {study['challenge']}")
    for check in study["checks"]:
        print(f"- [{check['capability']}] {check['check']}")
        if check["missing_evidence_request"]:
            print(f"  {check['missing_evidence_request']}")
    print("Prepared only. No output or check has been observed.")
    return 0


def cmd_design_contrast(args: argparse.Namespace) -> int:
    with command_errors(ValueError):
        payload = prepare_design_contrast(args.ink, tuple(args.against), args.role)
    if _print_requested_json(args, payload):
        return 0
    print(f"Contrast for {payload['ink']} ({args.role}, threshold {payload['threshold']}:1)")
    for sample in payload["samples"]:
        result = "meets threshold" if sample["meets_threshold"] else "below threshold"
        print(f"- {sample['against']}  {sample['ratio']:.6f}:1  {result}")
    worst = payload["worst"]
    print(f"Lowest contrast on {worst['against']} ({worst['ratio']:.6f}:1)")
    print(f"{payload['status']}  {payload['evidence_boundary']}")
    return 0


def cmd_design_cadence(args: argparse.Namespace) -> int:
    with command_errors(ValueError):
        payload = prepare_design_cadence(
            args.source, args.fps, tuple(args.intervals_ms), variable_refresh=args.variable_refresh,
        )
    if _print_requested_json(args, payload):
        return 0
    print(f"{args.source} cadence over {payload['interval_count']} intervals at a target of {args.fps} fps")
    print(f"Target period {payload['target_period_ms']:.6g} ms, mean {payload['mean_ms']:.6g} ms, "
          f"p95 {payload['p95_ms']:.6g} ms")
    print(f"Worst interval #{payload['worst_interval_1based']} at {payload['worst_start_ms']:.6g} ms "
          f"lasted {payload['worst_ms']:.6g} ms")
    if not args.variable_refresh:
        print(f"Long intervals {payload['long_interval_count']}, "
              f"estimated missed opportunities {payload['estimated_missed_opportunities']}")
    print(payload["method"])
    print(f"{payload['status']}  {payload['evidence_boundary']}")
    return 0


def cmd_design_repetition(args: argparse.Namespace) -> int:
    with command_errors(ValueError):
        if len(args.axis) != 1:
            raise ValueError("Compare one --axis per invocation.")
        payload = prepare_design_repetition(
            args.axis[0], tuple(map(tuple, args.sample)), locked=tuple(map(tuple, args.locked)),
            missing=tuple(args.missing),
        )
    if _print_requested_json(args, payload):
        return 0
    print(f"{payload['axis']} across {payload['eligible_family_count']} eligible families "
          f"({payload['distinct_choice_count']} distinct choices)")
    if payload["finding"] == "insufficient_families":
        print("Supply freely chosen labels from at least two independent brief families.")
    elif not payload["repeated_choices"]:
        print("No shared choice among the supplied eligible families.")
    for row in payload["repeated_choices"]:
        print(f"- {row['choice']} in {row['family_count']} families ({', '.join(row['families'])})")
    print(f"Excluded locked pairs {payload['locked_pairs_excluded']}")
    if payload["missing_families"]:
        print(f"Missing families {', '.join(payload['missing_families'])}")
    print(payload["method"])
    print(f"{payload['status']}  {payload['evidence_boundary']}")
    return 0


def _add_design_commands(sub) -> None:
    design = sub.add_parser(
        "design",
        help="Query curated local design reference data, calculate cadence or contrast, or prepare a design study.",
        epilog=DESIGN_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    design_sub = design.add_subparsers(dest="design_command", required=True)

    data_cmd = add_command(
        design_sub, "data", cmd_design_data,
        "Print design reference rows for one kind, optionally filtered by product context.",
    )
    data_cmd.add_argument(
        "--kind",
        required=True,
        choices=list(DESIGN_DATA_KINDS),
        help="Which design reference data to read.",
    )
    data_cmd.add_argument(
        "--context",
        default="",
        metavar="CONTEXT",
        help=f"Filter rows by product context. Values: {', '.join(DESIGN_DATA_CONTEXTS)}.",
    )
    add_flag(data_cmd, "--json", "Print the full machine-readable design data payload.")

    cadence = add_command(design_sub, "cadence", cmd_design_cadence, "Profile supplied frame intervals locally.")
    cadence.add_argument("--source", choices=tuple(CADENCE_SOURCES), required=True,
                         help="Which clock supplied the intervals. Keep sources separate.")
    cadence.add_argument("--fps", required=True, help="Target cadence as a decimal or ratio, e.g. 120 or 60000/1001.")
    cadence.add_argument("--intervals-ms", nargs="+", action="extend", required=True, metavar="MS",
                         help="1 to 10000 consecutive decimal durations from one active window, in milliseconds. "
                              "Separate startup and background windows. Do not pass absolute timestamps.")
    add_flag(cadence, "--variable-refresh", "Omit fixed-slot estimates for variable or unknown cadence.")
    add_flag(cadence, "--json", "Print calculated interval statistics as JSON.")

    contrast = add_command(design_sub, "contrast", cmd_design_contrast, "Calculate sRGB contrast against supplied backgrounds.")
    contrast.add_argument("--ink", required=True, help="Foreground #RRGGBB or #RRGGBBAA. Quote the hex value.")
    contrast.add_argument("--against", action="append", required=True,
                          help="Opaque #RRGGBB background. Repeat for each sample.")
    contrast.add_argument("--role", choices=tuple(CONTRAST_THRESHOLDS), default="text",
                          help="WCAG 2.2 AA numeric threshold to compare. Defaults to text.")
    add_flag(contrast, "--json", "Print calculated samples as JSON.")

    repetition = add_command(design_sub, "repetition", cmd_design_repetition,
                             "Check for shared choices across brief families using opaque IDs.")
    repetition.add_argument("--axis", required=True, action="append",
                            help="One decision, e.g. layout. Use short lowercase IDs only. Never supply briefs.")
    repetition.add_argument("--sample", nargs=2, action="append", default=[], metavar=("FAMILY", "CHOICE"),
                            help="Repeat for freely chosen labels. Group variants, crops and translations together.")
    repetition.add_argument("--locked", nargs=2, action="append", default=[], metavar=("FAMILY", "CHOICE"),
                            help="Exclude this mandated choice from comparison. Repeat per pair.")
    repetition.add_argument("--missing", action="append", default=[], metavar="FAMILY",
                            help="Record a family with no labeled observations. Repeat per family.")
    add_flag(repetition, "--json", "Print the family comparison as JSON.")

    study = add_command(design_sub, "study", cmd_design_study, "Prepare techniques and checks for the tools available to an agent.")
    study.add_argument("--surface", choices=tuple(STUDIES), required=True)
    study.add_argument("--intent", choices=tuple(INTENTS), required=True)
    study.add_argument("--pattern", choices=tuple(INTERACTION_TRIALS),
                       help="For the interaction surface, add a targeted interruption and recovery check.")
    add_flag(study, "--minimal", "Omit examples and the optional stress test while retaining the brief and evidence checks.")
    study.add_argument("--can", action="append", default=[], choices=tuple(CAPABILITIES),
                       help="Declared inspection capability. Repeat per capability. Defaults to text only.")
    add_flag(study, "--json", "Print the prepared design study as JSON.")


__all__ = [
    "DESIGN_EPILOG",
    "_add_design_commands",
    "cmd_design_cadence",
    "cmd_design_contrast",
    "cmd_design_data",
    "cmd_design_repetition",
    "cmd_design_study",
]
