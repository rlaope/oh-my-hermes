from __future__ import annotations

import argparse

from ..catalogs.design_contrast import CONTRAST_THRESHOLDS, prepare_design_contrast
from ..catalogs.design_craft import CAPABILITIES, INTENTS, INTERACTION_TRIALS, STUDIES, prepare_design_study
from ..catalogs.design_data import (
    DESIGN_DATA_CONTEXTS,
    DESIGN_DATA_KINDS,
    query_design_data,
)
from .common import _print_json, _wants_json, add_command, add_flag, command_errors


DESIGN_EPILOG = """Data kinds:
  palette  Product-context color palettes as named role tokens.
  font     Display/body font pairings with fallbacks and CJK notes.
  ux       UX guidelines with the contexts they apply to and why they hold.

Examples:
  omh design data --kind palette --context fintech
  omh design data --kind font --context mobile
  omh design data --kind ux --context data-viz --json
  omh design contrast --ink '#143250CC' --against '#FAF5EB' --against '#96A5B4'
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
    if _wants_json(args):
        _print_json(payload)
    else:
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
    if _wants_json(args):
        _print_json(study)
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
    if _wants_json(args):
        _print_json(payload)
        return 0
    print(f"Contrast for {payload['ink']} ({args.role}, threshold {payload['threshold']}:1)")
    for sample in payload["samples"]:
        result = "meets threshold" if sample["meets_threshold"] else "below threshold"
        print(f"- {sample['against']}  {sample['ratio']:.6f}:1  {result}")
    worst = payload["worst"]
    print(f"Lowest contrast on {worst['against']} ({worst['ratio']:.6f}:1)")
    print(f"{payload['status']}  {payload['evidence_boundary']}")
    return 0


def _add_design_commands(sub) -> None:
    design = sub.add_parser(
        "design",
        help="Query curated local design reference data, calculate color contrast or prepare a design study.",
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

    contrast = add_command(design_sub, "contrast", cmd_design_contrast, "Calculate sRGB contrast against supplied backgrounds.")
    contrast.add_argument("--ink", required=True, help="Foreground #RRGGBB or #RRGGBBAA. Quote the hex value.")
    contrast.add_argument("--against", action="append", required=True,
                          help="Opaque #RRGGBB background. Repeat for each sample.")
    contrast.add_argument("--role", choices=tuple(CONTRAST_THRESHOLDS), default="text",
                          help="WCAG 2.2 AA numeric threshold to compare. Defaults to text.")
    add_flag(contrast, "--json", "Print calculated samples as JSON.")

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
    "cmd_design_contrast",
    "cmd_design_data",
    "cmd_design_study",
]
