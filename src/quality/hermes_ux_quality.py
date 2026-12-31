from __future__ import annotations

from typing import Callable, Mapping, Sequence

from ..ingress import CHAT_SOURCES
from ._report_values import _mapping_rows, _nested, _string_items
from .chat_card_coverage import build_chat_card_coverage_demo
from .common_request_coverage import (
    build_common_request_coverage_demo,
    common_request_coverage_errors,
    common_request_coverage_text,
)
from .context_brief_coverage import build_context_brief_coverage_demo
from .grounded_score import build_grounded_score_demo
from .localized_chat_copy import build_localized_chat_copy_demo, localized_chat_copy_errors
from .native_skill_competition import build_native_skill_competition_report, native_skill_competition_errors
from .reported_rate import reported_rate
from .route_hint_alignment import build_route_hint_alignment_demo
from .router_fast_path import build_router_fast_path_demo, router_fast_path_errors
from .routing_precision import build_routing_precision_demo, routing_precision_errors


HERMES_UX_QUALITY_SCHEMA_VERSION = "hermes_ux_quality/v1"


def build_hermes_ux_quality_demo(
    *,
    source: str = "discord",
    grounded_score: Mapping[str, object] | None = None,
    chat_card_coverage: Mapping[str, object] | None = None,
    route_hint_alignment: Mapping[str, object] | None = None,
    context_brief_coverage: Mapping[str, object] | None = None,
    routing_precision: Mapping[str, object] | None = None,
    native_competition: Mapping[str, object] | None = None,
    localized_chat_copy: Mapping[str, object] | None = None,
    router_fast_path: Mapping[str, object] | None = None,
    common_request_coverage: Mapping[str, object] | None = None,
) -> dict[str, object]:
    if source not in CHAT_SOURCES:
        raise ValueError(f"unsupported demo source: {source}")

    def report(value: Mapping[str, object] | None, build: Callable[..., Mapping[str, object]]) -> Mapping[str, object]:
        return dict(value) if value is not None else build(source=source)

    grounded = report(grounded_score, build_grounded_score_demo)
    chat_cards = report(chat_card_coverage, build_chat_card_coverage_demo)
    route_hints = (
        dict(route_hint_alignment)
        if route_hint_alignment is not None
        else build_route_hint_alignment_demo(
            source=source,
            grounded_score=grounded,
            chat_card_coverage=chat_cards,
        )
    )
    context_briefs = report(context_brief_coverage, build_context_brief_coverage_demo)
    precision = report(routing_precision, build_routing_precision_demo)
    native = (
        dict(native_competition)
        if native_competition is not None
        else build_native_skill_competition_report()
    )
    localized_copy = report(localized_chat_copy, build_localized_chat_copy_demo)
    fast_paths = report(router_fast_path, build_router_fast_path_demo)
    common_requests = report(common_request_coverage, build_common_request_coverage_demo)
    native_errors = native_skill_competition_errors(native)

    grounded_summary = _nested(grounded, "summary")
    chat_summary = _nested(chat_cards, "summary")
    route_summary = _nested(route_hints, "summary")
    context_summary = _nested(context_briefs, "summary")
    precision_summary = _nested(precision, "summary")
    localized_summary = _nested(localized_copy, "summary")
    fast_path_summary = _nested(fast_paths, "summary")
    common_request_summary = _nested(common_requests, "summary")
    coverage_text, target_text = common_request_coverage_text(
        common_request_summary.get("passing_count"),
        common_request_summary.get("case_count"),
        common_requests.get("target_percent"),
    )

    gates = [
        _grounded_gate(grounded, grounded_summary),
        _chat_card_gate(chat_cards, chat_summary),
        _route_hint_gate(route_hints, route_summary),
        _context_brief_gate(context_briefs, context_summary),
        _gate(
            "routing_precision", precision,
            title="Over-intervention guard",
            errors=routing_precision_errors(precision),
            summary=(
                f"{precision_summary.get('passing_count', 0)}/{precision_summary.get('case_count', 0)} negative-control cases; "
                f"{precision_summary.get('intervention_passing_count', 0)}/{precision_summary.get('intervention_case_count', 0)} interventions; "
                f"overroutes {precision_summary.get('overroute_count', 0)}; "
                f"catalog pickers {precision_summary.get('catalog_picker_count', 0)}; "
                f"generic ack {precision_summary.get('generic_ack_count', 0)}; "
                f"missed interventions {precision_summary.get('missed_intervention_count', 0)}"
            ),
            user_value="Ordinary questions stay as direct answers or file lookups instead of opening OMH workflow cards.",
        ),
        _gate(
            "native_competition", native,
            title="Native skill competition",
            errors=native_errors,
            summary=f"{native.get('passed_count', 0)}/{native.get('case_count', 0)} frontmatter comparisons passing.",
            user_value=(
                "Ordinary native-tool requests prefer native tools, while OMH policy overlays win only when "
                "the user asks for their confirmation, safety, freshness, or evidence boundary."
            ),
        ),
        _gate(
            "localized_chat_copy", localized_copy,
            title="Localized chat-card framing",
            errors=localized_chat_copy_errors(localized_copy),
            summary=(
                f"{localized_summary.get('passing_count', 0)}/{localized_summary.get('case_count', 0)} localized card cases; "
                f"locales {localized_summary.get('locale_count', 0)}"
            ),
            user_value="Common non-English operator prompts get local card framing without translation APIs or route drift.",
        ),
        _gate(
            "router_fast_path", fast_paths,
            title="Perceived chat latency guard",
            errors=router_fast_path_errors(fast_paths),
            summary=(
                f"{fast_path_summary.get('passing_count', 0)}/{fast_path_summary.get('case_count', 0)} fast-path cases; "
                f"missing markers {fast_path_summary.get('missing_marker_count', 0)}; "
                f"route mismatches {fast_path_summary.get('route_mismatch_count', 0)}"
            ),
            user_value="High-frequency chat turns stay on explicit fast-path routes instead of falling through to full workflow scoring.",
        ),
        _gate(
            "common_request_coverage", common_requests,
            title="Ordinary request coverage breadth",
            errors=common_request_coverage_errors(common_requests),
            summary=(
                f"{common_request_summary.get('passing_count', 0)}/{common_request_summary.get('case_count', 0)} common request cases; "
                f"coverage {coverage_text}; target {target_text}; "
                f"generic ack {common_request_summary.get('generic_ack_count', 0)}"
            ),
            user_value="OMH covers a broad curated set of ordinary Hermes-agent asks instead of only a few demo prompts.",
        ),
    ]
    passing_count = sum(1 for gate in gates if gate["status"] == "passed")
    total = len(gates)
    score_rate = reported_rate(
        numerator=passing_count,
        denominator=total,
        numerator_of=("passed_gate",),
        denominator_of="UX quality gates",
        digits=0,
    )
    status = "passed" if passing_count == total else "needs_attention"
    return {
        "schema_version": HERMES_UX_QUALITY_SCHEMA_VERSION,
        "source": source,
        "status": status,
        "score": None if score_rate.percent is None else int(score_rate.percent),
        "score_rate": score_rate.to_payload(),
        "summary": {
            "gate_count": total,
            "passing_gate_count": passing_count,
            "grounded_score_scenarios": grounded_summary.get("scenario_count", 0),
            "grounded_score_average": grounded_summary.get("average_score", 0),
            "chat_card_cases": chat_summary.get("case_count", 0),
            "chat_card_generic_ack_count": chat_summary.get("generic_ack_count", 0),
            "route_hint_cases": route_summary.get("case_count", 0),
            "route_hint_aligned_count": route_summary.get("aligned_count", 0),
            "route_hint_missing_count": route_summary.get("missing_hint_count", 0),
            "route_hint_mismatch_count": route_summary.get("mismatch_count", 0),
            "context_brief_cases": context_summary.get("case_count", 0),
            "context_brief_passing_count": context_summary.get("passing_count", 0),
            "context_brief_route_hint_count": context_summary.get("route_hint_count", 0),
            "context_brief_catalog_question_count": context_summary.get("catalog_question_count", 0),
            "routing_precision_cases": precision_summary.get("case_count", 0),
            "routing_precision_passing_count": precision_summary.get("passing_count", 0),
            "routing_precision_overroute_count": precision_summary.get("overroute_count", 0),
            "routing_precision_catalog_picker_count": precision_summary.get("catalog_picker_count", 0),
            "routing_precision_generic_ack_count": precision_summary.get("generic_ack_count", 0),
            "routing_precision_intervention_cases": precision_summary.get("intervention_case_count", 0),
            "routing_precision_intervention_passing_count": precision_summary.get("intervention_passing_count", 0),
            "routing_precision_missed_intervention_count": precision_summary.get("missed_intervention_count", 0),
            "native_competition_cases": native.get("case_count", 0),
            "native_competition_passing_count": native.get("passed_count", 0),
            "localized_chat_copy_cases": localized_summary.get("case_count", 0),
            "localized_chat_copy_passing_count": localized_summary.get("passing_count", 0),
            "localized_chat_copy_locale_count": localized_summary.get("locale_count", 0),
            "router_fast_path_cases": fast_path_summary.get("case_count", 0),
            "router_fast_path_passing_count": fast_path_summary.get("passing_count", 0),
            "router_fast_path_missing_marker_count": fast_path_summary.get("missing_marker_count", 0),
            "common_request_cases": common_request_summary.get("case_count", 0),
            "common_request_passing_count": common_request_summary.get("passing_count", 0),
            "common_request_coverage_percent": common_request_summary.get("coverage_percent", 0),
            "common_request_target_percent": common_requests.get("target_percent", 0),
            "common_request_generic_ack_count": common_request_summary.get("generic_ack_count", 0),
        },
        "user_story": [
            "Natural chat requests route to an OMH workflow instead of a vague generic answer.",
            "Hermes can render workflow-specific next actions and evidence boundaries.",
            "Plugin/context awareness agrees with the router before generic tools are used.",
            "Catalog questions open an OMH picker without asking the user to approve shell commands.",
            "Plain help and file lookup questions stay out of OMH workflow routing when OMH is not needed.",
            "Native tools win ordinary tool requests while OMH overlays win only for explicit policy gates.",
            "Common non-English operator prompts get local card framing without external translation.",
            "Frequent picker, status, direct-answer, file lookup, and workflow requests stay on deterministic fast paths.",
            "Real OMH-shaped requests still route to the expected workflow, picker, or context brief.",
            "A curated ordinary-request corpus stays above the 95% breadth target while preserving direct answers.",
        ],
        "gates": gates,
        "claim_boundary": (
            "Hermes UX quality proves deterministic local routing, card, hint, context, precision, "
            "localized-copy, fast-path, and common-request breadth contracts only. "
            "It does not prove live Hermes chat rendering or picker ranking, platform delivery, plugin load, generic tool invocation, "
            "source retrieval, image generation, executor dispatch, implementation, verification, review, CI, merge, "
            "or delivery."
        ),
    }


def format_hermes_ux_quality_summary(payload: Mapping[str, object]) -> str:
    summary = _nested(payload, "summary")
    gates = _mapping_rows(payload.get("gates"))
    coverage_text, _ = common_request_coverage_text(
        summary.get("common_request_passing_count"),
        summary.get("common_request_cases"),
        summary.get("common_request_target_percent"),
    )
    lines = [
        "OMH Hermes UX quality",
        f"Source: {payload.get('source', 'unknown')}",
        f"Status: {payload.get('status', 'unknown')} ({payload.get('score', 0)}/100)",
        (
            f"Gates: {summary.get('passing_gate_count', 0)}/{summary.get('gate_count', len(gates))}; "
            f"routing avg {summary.get('grounded_score_average', 0)}; "
            f"generic ack {summary.get('chat_card_generic_ack_count', 0)}; "
            f"route mismatches {summary.get('route_hint_mismatch_count', 0)}; "
            f"context {summary.get('context_brief_passing_count', 0)}/{summary.get('context_brief_cases', 0)}; "
            f"precision overroutes {summary.get('routing_precision_overroute_count', 0)}; "
            f"missed interventions {summary.get('routing_precision_missed_intervention_count', 0)}; "
            f"localized {summary.get('localized_chat_copy_passing_count', 0)}/{summary.get('localized_chat_copy_cases', 0)}; "
            f"fast paths {summary.get('router_fast_path_passing_count', 0)}/{summary.get('router_fast_path_cases', 0)}; "
            f"common requests {summary.get('common_request_passing_count', 0)}/{summary.get('common_request_cases', 0)} "
            f"({coverage_text})"
        ),
        "",
        "What users feel:",
    ]
    for story in _string_items(payload.get("user_story")):
        lines.append(f"- {story}")
    lines.extend(["", "Quality gates:"])
    for gate in gates:
        lines.append(f"- {gate.get('id', 'unknown')}: {gate.get('status', 'unknown')}; {gate.get('summary', '')}")
        errors = _string_items(gate.get("errors"))
        if errors:
            lines.append(f"  errors: {', '.join(errors)}")
    lines.extend(
        [
            "",
            f"Boundary: {payload.get('claim_boundary', '')}",
            "Use --json for the full machine-readable payload.",
        ]
    )
    return "\n".join(lines)


def hermes_ux_quality_errors(payload: Mapping[str, object]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != HERMES_UX_QUALITY_SCHEMA_VERSION:
        errors.append("unexpected_schema")
    if payload.get("status") != "passed":
        errors.append(f"status_{payload.get('status', 'unknown')}")
    for gate in _mapping_rows(payload.get("gates")):
        if gate.get("status") == "passed":
            continue
        gate_id = str(gate.get("id") or "unknown")
        gate_errors = ", ".join(_string_items(gate.get("errors"))) or str(gate.get("summary") or "failed")
        errors.append(f"{gate_id}: {gate_errors}")
    return errors


def _gate(
    gate_id: str,
    payload: Mapping[str, object],
    *,
    title: str,
    summary: str,
    user_value: str,
    errors: Sequence[str],
    passed: bool | None = None,
) -> dict[str, object]:
    # Coverage summaries can fail even when no failing case details are available.
    if passed is None:
        passed = not errors
    return {
        "id": gate_id,
        "title": title,
        "status": "passed" if passed else "failed",
        "summary": summary,
        "user_value": user_value,
        "command": f"omh demo {gate_id.replace('_', '-')} --json",
        "errors": list(errors),
        "claim_boundary": str(payload.get("claim_boundary", "")),
    }


def _low_scores(payload: Mapping[str, object]) -> list[str]:
    return [
        f"{row.get('id', 'unknown')}: score {row.get('score', 'unknown')}"
        for row in _mapping_rows(payload.get("scenarios"))
        if int(row.get("score", 0) or 0) < 10
    ]


def _failed_cases(payload: Mapping[str, object], field: str = "passed") -> list[str]:
    return [
        f"{row.get('id', 'unknown')}: {', '.join(_string_items(row.get('issues'))) or 'failed'}"
        for row in _mapping_rows(payload.get("cases"))
        if not row.get(field)
    ]


def _grounded_gate(payload: Mapping[str, object], summary: Mapping[str, object]) -> dict[str, object]:
    passed = bool(summary.get("all_10")) and int(summary.get("scenario_count", 0) or 0) > 0
    return _gate(
        "grounded_score", payload,
        title="Natural-language routing",
        passed=passed,
        summary=(
            f"{summary.get('scenario_count', 0)}/{summary.get('scenario_count', 0)} scenarios at 10/10; "
            f"min {summary.get('minimum_score', 0)}, avg {summary.get('average_score', 0)}, max {summary.get('maximum_score', 0)}"
        ),
        user_value="Representative operator prompts land on the expected OMH workflow with a 10/10 local score.",
        errors=[] if passed else _low_scores(payload),
    )


def _chat_card_gate(payload: Mapping[str, object], summary: Mapping[str, object]) -> dict[str, object]:
    passed = bool(summary.get("all_passing")) and int(summary.get("generic_ack_count", 0) or 0) == 0
    return _gate(
        "chat_card_coverage", payload,
        title="Dedicated Hermes cards",
        passed=passed,
        summary=(
            f"{summary.get('passing_count', 0)}/{summary.get('case_count', 0)} dedicated workflow cards; "
            f"generic ack {summary.get('generic_ack_count', 0)}"
        ),
        user_value="Hermes can show a workflow-specific card instead of a generic acknowledgement.",
        errors=[] if passed else _failed_cases(payload),
    )


def _route_hint_gate(payload: Mapping[str, object], summary: Mapping[str, object]) -> dict[str, object]:
    passed = (
        bool(summary.get("all_aligned"))
        and int(summary.get("missing_hint_count", 0) or 0) == 0
        and int(summary.get("mismatch_count", 0) or 0) == 0
    )
    return _gate(
        "route_hint_alignment", payload,
        title="Plugin awareness hint alignment",
        passed=passed,
        summary=(
            f"{summary.get('aligned_count', 0)}/{summary.get('case_count', 0)} route hints aligned; "
            f"missing {summary.get('missing_hint_count', 0)}; mismatches {summary.get('mismatch_count', 0)}"
        ),
        user_value="Wrapper/plugin route hints agree with the chat router before generic tools take over.",
        errors=[] if passed else _failed_cases(payload, "aligned"),
    )


def _context_brief_gate(payload: Mapping[str, object], summary: Mapping[str, object]) -> dict[str, object]:
    passed = (
        bool(summary.get("all_passing"))
        and int(summary.get("route_hint_count", 0) or 0) > 0
        and int(summary.get("catalog_question_count", 0) or 0) > 0
    )
    return _gate(
        "context_brief_coverage", payload,
        title="First-turn OMH mental model",
        passed=passed,
        summary=(
            f"{summary.get('passing_count', 0)}/{summary.get('case_count', 0)} context brief cases passing; "
            f"route hints {summary.get('route_hint_count', 0)}; "
            f"catalog picker hints {summary.get('catalog_question_count', 0)}"
        ),
        user_value="Hermes receives bounded OMH context, workflow hints, and catalog picker hints without raw prompt leakage.",
        errors=[] if passed else _failed_cases(payload),
    )
