from __future__ import annotations

import argparse

from ..coding.executors import canonical_executor_profile
from ..coding_delegation import CODING_EXECUTOR_TARGETS
from ..demo import DEFAULT_ORCHESTRATION_MESSAGE, build_orchestration_demo
from ..grounded_score import build_grounded_score_demo, format_grounded_score_summary
from ..quality.chat_card_coverage import build_chat_card_coverage_demo, format_chat_card_coverage_summary
from ..quality.common_request_coverage import (
    build_common_request_coverage_demo,
    format_common_request_coverage_summary,
)
from ..quality.context_brief_coverage import (
    build_context_brief_coverage_demo,
    format_context_brief_coverage_summary,
)
from ..quality.hermes_ux_quality import build_hermes_ux_quality_demo, format_hermes_ux_quality_summary
from ..quality.localized_chat_copy import (
    build_localized_chat_copy_demo,
    format_localized_chat_copy_summary,
)
from ..quality.native_skill_competition import (
    build_native_skill_competition_report,
    format_native_skill_competition_summary,
)
from ..quality.route_hint_alignment import build_route_hint_alignment_demo, format_route_hint_alignment_summary
from ..quality.router_fast_path import build_router_fast_path_demo, format_router_fast_path_summary
from ..quality.routing_accuracy import build_routing_accuracy_demo, format_routing_accuracy_summary
from ..quality.routing_precision import build_routing_precision_demo, format_routing_precision_summary
from ..quality.skill_reach import build_skill_reach_projection, format_skill_reach_summary
from ..ingress import CHAT_SOURCES
from .common import _print_json, add_flag, command_errors


DEMO_EPILOG = """Demo lanes:
  orchestration           Shows recommend -> chat -> plan -> handoff -> status for one request.
  grounded-score          Scores representative real-world prompts against dedicated OMH routes.
  chat-card-coverage      Verifies wrapper cards are specific, not generic acknowledgements.
  route-hint-alignment    Checks plugin/router route hints agree before Hermes speaks.
  context-brief-coverage  Checks compact OMH context briefs keep the right workflow visible.
  routing-precision       Guards against over-routing simple requests and missing OMH interventions.
  skill-reach             Shows, per skill, which routing cases reach it and which skills none do.
  native-competition      Checks OMH frontmatter against representative native-skill descriptions.
  routing-accuracy        Measures whether routing is right per language, not merely unchanged.
  router-fast-path        Checks common chat turns stay on deterministic fast-path routes.
  common-request-coverage Checks ordinary Hermes-agent request breadth against a 95% target.
  localized-chat-copy     Verifies common non-English prompts keep local Hermes card framing.
  hermes-ux-quality       Runs the combined user-feel gate across routing, cards, hints, and context.

Recommended operator checks:
  omh demo common-request-coverage --summary
  omh demo hermes-ux-quality --summary
  omh demo localized-chat-copy --summary
  omh demo router-fast-path --summary
  omh demo routing-precision --summary
  omh demo skill-reach --summary
  omh demo orchestration "I want to safely add a feature to this repo"

Boundary:
  Demo commands are deterministic local contract artifacts. They do not call Hermes,
  dispatch a coding agent, deliver a chat message, or observe platform runtime evidence.
"""


def cmd_demo_orchestration(args: argparse.Namespace) -> int:
    message = " ".join(args.message).strip() or DEFAULT_ORCHESTRATION_MESSAGE
    with command_errors(ValueError):
        _print_json(
            build_orchestration_demo(
                message,
                source=args.source,
                limit=args.limit,
                executor_target=args.executor,
            )
        )
    return 0


def _source_report(args: argparse.Namespace, build, format_summary) -> int:
    with command_errors(ValueError):
        payload = build(source=args.source)
    if args.summary:
        print(format_summary(payload))
    else:
        _print_json(payload)
    return 0


def cmd_demo_grounded_score(args: argparse.Namespace) -> int:
    return _source_report(args, build_grounded_score_demo, format_grounded_score_summary)


def cmd_demo_chat_card_coverage(args: argparse.Namespace) -> int:
    return _source_report(args, build_chat_card_coverage_demo, format_chat_card_coverage_summary)


def cmd_demo_route_hint_alignment(args: argparse.Namespace) -> int:
    return _source_report(args, build_route_hint_alignment_demo, format_route_hint_alignment_summary)


def cmd_demo_context_brief_coverage(args: argparse.Namespace) -> int:
    return _source_report(args, build_context_brief_coverage_demo, format_context_brief_coverage_summary)


def cmd_demo_routing_precision(args: argparse.Namespace) -> int:
    return _source_report(args, build_routing_precision_demo, format_routing_precision_summary)


def cmd_demo_skill_reach(args: argparse.Namespace) -> int:
    return _source_report(args, build_skill_reach_projection, format_skill_reach_summary)


def cmd_demo_native_competition(args: argparse.Namespace) -> int:
    payload = build_native_skill_competition_report()
    if args.summary:
        print(format_native_skill_competition_summary(payload))
    else:
        _print_json(payload)
    return 0


def cmd_demo_routing_accuracy(args: argparse.Namespace) -> int:
    return _source_report(args, build_routing_accuracy_demo, format_routing_accuracy_summary)


def cmd_demo_localized_chat_copy(args: argparse.Namespace) -> int:
    return _source_report(args, build_localized_chat_copy_demo, format_localized_chat_copy_summary)


def cmd_demo_router_fast_path(args: argparse.Namespace) -> int:
    return _source_report(args, build_router_fast_path_demo, format_router_fast_path_summary)


def cmd_demo_common_request_coverage(args: argparse.Namespace) -> int:
    return _source_report(args, build_common_request_coverage_demo, format_common_request_coverage_summary)


def cmd_demo_hermes_ux_quality(args: argparse.Namespace) -> int:
    return _source_report(args, build_hermes_ux_quality_demo, format_hermes_ux_quality_summary)


def _add_demo_commands(sub) -> None:
    demo = sub.add_parser(
        "demo",
        help="Print deterministic demo artifacts for OMH orchestration examples.",
        description=(
            "Run local OMH demo artifacts that show how Hermes should route, explain, "
            "and status workflow requests before any live platform or executor evidence exists."
        ),
        epilog=DEMO_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    demo_sub = demo.add_subparsers(dest="demo_command", required=True, metavar="<demo>")

    orchestration = demo_sub.add_parser(
        "orchestration",
        help="Show the recommend -> chat -> plan -> handoff -> status flow for one request.",
        description="Build a fixture-backed end-to-end orchestration artifact for one natural-language request.",
    )
    orchestration.add_argument(
        "message",
        nargs="*",
        help="Optional natural-language request for the deterministic orchestration demo.",
    )
    orchestration.add_argument("--source", choices=CHAT_SOURCES, default="discord")
    orchestration.add_argument("--limit", type=int, default=3)
    orchestration.add_argument(
        "--executor",
        type=canonical_executor_profile,
        choices=CODING_EXECUTOR_TARGETS,
        default="choose",
        help="Executor/runtime profile to demonstrate. Defaults to an explicit choice-required handoff.",
    )
    orchestration.set_defaults(func=cmd_demo_orchestration)

    def report(name, handler, summary, *, help, description, source="discord"):
        parser = demo_sub.add_parser(name, help=help, description=description)
        if source is not None:
            parser.add_argument("--source", choices=CHAT_SOURCES, default=source)
        output = parser.add_mutually_exclusive_group()
        add_flag(output, "--json", "Print the full machine-readable JSON payload. This is the default.")
        add_flag(output, "--summary", f"Print a compact human-readable {summary} summary.")
        parser.set_defaults(func=handler)

    report(
        "grounded-score", cmd_demo_grounded_score, "score",
        help="Score representative prompts against dedicated OMH workflow routes.",
        description="Evaluate whether real-world operator prompts land on the intended OMH workflow instead of generic chat.",
    )

    report(
        "chat-card-coverage", cmd_demo_chat_card_coverage, "card coverage",
        help="Verify routed prompts produce specific wrapper cards.",
        description="Check that wrapper-facing chat cards stay workflow-specific and avoid generic acknowledgement responses.",
    )

    report(
        "route-hint-alignment", cmd_demo_route_hint_alignment, "alignment",
        help="Check router and plugin awareness route hints agree.",
        description="Compare router decisions with plugin-awareness hints so Hermes receives the same workflow guidance.",
    )

    report(
        "context-brief-coverage", cmd_demo_context_brief_coverage, "context brief coverage",
        help="Check compact OMH context briefs keep the right workflow visible.",
        description="Verify context briefs expose the workflow, next action, and boundary that wrappers or plugins should show.",
    )

    report(
        "routing-precision", cmd_demo_routing_precision, "routing precision",
        help="Guard against over-routing simple prompts and missing OMH interventions.",
        description="Evaluate negative controls and intervention prompts so OMH routes only when it adds workflow value.",
    )

    report(
        "skill-reach", cmd_demo_skill_reach, "skill reach",
        help="For operators and agents: show which routing cases reach each installable skill.",
        description=(
            "Project the routing-precision corpora per installable skill: intervention cases that dispatch "
            "to it without naming it, cases that reach it only when addressed, and negative controls that "
            "enter its territory without routing there. Skills with no coverage are listed with their "
            "recorded baseline reason."
        ),
    )

    report(
        "native-competition", cmd_demo_native_competition, "native competition",
        source=None,
        help="Compare generated OMH frontmatter with representative native-skill descriptions.",
        description=(
            "Run a deterministic lexical gate over generated frontmatter name+description pairs. "
            "This is local contract evidence, not a live Hermes picker result."
        ),
    )

    report(
        "routing-accuracy", cmd_demo_routing_accuracy, "routing accuracy",
        source="generic",
        help="Measure whether routing is right, per language, instead of only unchanged.",
        description="Score one intent set across en/ko/ja/zh/es/hi against the expected workflow, with a ceiling on high-confidence misroutes.",
    )

    report(
        "localized-chat-copy", cmd_demo_localized_chat_copy, "localized copy",
        help="Verify non-English prompts keep local Hermes card framing.",
        description=(
            "Check common non-English operator prompts for expected locale, workflow card kind, "
            "next action, and local framing without calling a translation API."
        ),
    )

    report(
        "router-fast-path", cmd_demo_router_fast_path, "fast-path",
        help="Check common chat turns stay on fast-path routes.",
        description=(
            "Verify high-frequency picker, status, direct-answer, file lookup, setup health, "
            "and workflow requests keep explicit fast-path markers instead of drifting to full scoring."
        ),
    )

    report(
        "common-request-coverage", cmd_demo_common_request_coverage, "common-request coverage",
        help="Check ordinary Hermes-agent request breadth against a 95%% target.",
        description=(
            "Evaluate a curated common-request corpus so OMH can prove broad deterministic coverage "
            "without claiming live Hermes, connector, or executor evidence."
        ),
    )

    report(
        "hermes-ux-quality", cmd_demo_hermes_ux_quality, "Hermes UX quality",
        help="Run the combined user-feel quality gate.",
        description="Aggregate the major deterministic demos into one pass/fail Hermes UX quality report.",
    )
