from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import Mapping, TypedDict

from ..ingress import CHAT_SOURCES
from ..routing.action_copy import next_action_label
from ..wrapper.contract import build_chat_interaction_payload

from . import _expected_routes as _routes


CHAT_CARD_COVERAGE_SCHEMA_VERSION = "chat_card_coverage/v1"


@dataclass(frozen=True)
class ChatCardCoverageCase:
    id: str
    title: str
    message: str
    expected_skill: str
    expected_kind: str
    expected_next_action: str
    expected_phase: str = ""


# Frozen wrapper-card corpus. These are user-facing routes where a generic
# acknowledgement would make Hermes feel less capable and less explainable.
CHAT_CARD_COVERAGE_CASES: tuple[ChatCardCoverageCase, ...] = tuple(
    ChatCardCoverageCase(route.workflow, title, message, route.workflow, route.kind, route.next_action, phase)
    for route, phase, title, message in (
        (_routes.CONTEXT, "", "Project terminology alignment", "use ulw-context to align the terms this project uses"),
        (_routes.AUTOMATION_BLUEPRINT, "", "Scheduled ops blueprint", "매일 아침 릴리즈 위험을 확인하고 변화가 있으면 슬랙에 알려줘"),
        (_routes.AGENT_BOARD, "", "Multi-agent board", "우리 팀 Hermes agent 여러 명이 같이 일할 때 역할과 보드를 잡아줘"),
        (_routes.MEMORY_NEW, "", "New memory candidate", "document-harness 프로젝트 메모리 저장해줘"),
        (_routes.MEMORY_SYNC, "", "Memory curation review", "Hermes가 기억하고 있는 프로젝트 맥락이 오래된 것 같아 정리해줘"),
        (_routes.DECISION_RECALL, "", "Rejected-decision recall", "Show rejected decisions for this project."),
        (_routes.GATEWAY_INTENT_CARD, "", "Gateway intent card", "route Discord Slack Telegram threads with delivery policy"),
        (_routes.DELIVERABLE_PACKAGE, "", "Deliverable package", "이 보고서를 파일로 만들어서 첨부할 수 있게 준비해줘"),
        (_routes.VOICE_OPERATOR, "", "Voice operator guidance", "does OMH support voice commands?"),
        (_routes.TOOLBELT_READINESS, "", "Toolbelt readiness", "can OMH help with MCP setup?"),
        (_routes.OPS_OBSERVABILITY_CARD, "", "Ops observability card",
         "show token cost latency run history for this automation loop"),
        (_routes.RUN_EFFICIENCY, "", "Local run efficiency", "Show the local run efficiency report."),
        (_routes.PROVIDER_PROFILE_POSTURE, "", "Provider profile posture", "Prepare provider profile posture for this connector."),
        (_routes.OPERATING_RHYTHM, "", "Operating rhythm", "회의록 히스토리 관리하고 스크럼 스프린트 회고 운영 리듬 정리해줘"),
        (_routes.REPORT_PACKAGE, "", "Report package", "create a PPT report package for a monthly leadership status deck"),
        (_routes.MATERIALS_PACKAGE, "", "Materials package", "엑셀 매출 리포트를 PDF로 만들고 렌더 QA까지 준비해줘"),
        (_routes.RELIABILITY_REVIEW, "", "Reliability review",
         "run an incident postmortem SLO error budget service reliability review"),
        (_routes.IDEA_TO_DEPLOY, "", "Idea to deploy", "take this product idea from plan to deploy and monitor safely"),
        (_routes.CTO_LOOP, "", "CTO loop", "run a CTO loop for roadmap architecture tradeoffs delivery risk and release readiness"),
        (_routes.DEPLOY_AND_MONITOR, "", "Deploy and monitor", "deploy and monitor this release with rollback and health checks"),
        (_routes.RESEARCH_DEPARTMENT, "", "Research department",
         "I need a weekly leadership brief from support tickets, competitor news, and release risks"),
        (_routes.GITHUB_EVENT_OPS, "", "GitHub event ops",
         "Make this GitHub issue into a PR, run review, update docs, and tell me what changed"),
        (_routes.GITHUB_ISSUE_INTAKE, "", "GitHub issue intake", "please file this as an issue: omh setup fails on Windows"),
        (_routes.EXECUTOR_RUNTIME_READINESS, "", "Executor runtime readiness",
         "Should I use Codex or Claude Code for this coding task?"),
        (_routes.FEEDBACK_TRIAGE, "", "Feedback triage", "결제 실패 이슈가 자주 나와"),
        (_routes.IMG_SUMMARY, "", "Image summary", "make a poster explaining cron automation"),
        (_routes.PAPER_LEARNING, "", "Paper learning", "논문 PDF를 쉬운 수준으로 섹션별로 해설해줘"),
        (_routes.LONG_DOCUMENT_READING, "", "Long document reading",
         "summarize this 300-page vendor contract pdf and list every obligation with a deadline"),
        (_routes.SOURCE_FINDER, "", "Source finder", "find papers datasets github repos and public presentations about agent memory"),
        (_routes.WEB_RESEARCH, "", "Web lookup", "web research with citations about current AI agent market trends"),
        (_routes.RESEARCH, "", "Research", "deep research on comparable open source implementations before the spec"),
        (_routes.WORKFLOW_LEARNING_AUDIT_LEARNING_READINESS, "", "Workflow learning",
         "I want Hermes to learn from this workflow and improve the skill next time"),
        (_routes.AGENT_OPS_REVIEW_SHOW_AGENT_OPS_REVIEW, "", "Agent ops review", "AI agent 서치및 코딩 품질을 제3자 관리자 입장에서 점검해줘"),
        (_routes.ACCESSIBILITY_AUDIT, "", "Accessibility Audit", "run an accessibility audit on this page design"),
        (_routes.AGENT_DEBUG, "", "Agent Debug", "agent-debug"),
        (_routes.AGENT_EVALUATION, "", "Agent Evaluation", "agent-evaluation"),
        (_routes.BROWSER_OPERATOR, "", "Browser Operator", "browser operator task: open the url and capture the page"),
        (_routes.BUILD_FAILURE_TRIAGE, "", "Build Failure Triage", "triage this build failure before touching code"),
        (_routes.CODEBASE_ONBOARDING, "", "Codebase Onboarding", "codebase onboarding for this repository"),
        (_routes.REFACTOR_PLAN, "", "Refactor Plan", "refactor-plan"),
        (_routes.INFERENCE_SERVING, "", "Inference Serving", "serve this model with vllm for the team"),
        (_routes.TECH_DEBT_AUDIT, "", "Tech Debt Audit", "audit our tech debt"),
        (_routes.CODEGRAPH_REFRESH, "", "Codegraph Refresh", "codegraph-refresh"),
        (_routes.CODEBASE_UML, "", "Codebase UML", "visualize the codebase as a uml diagram"),
        (_routes.COMMAND_OPERATOR, "", "Command Operator", "command-operator"),
        (_routes.CONNECTOR_OPERATOR, "", "Connector Operator", "connector-operator"),
        (_routes.CONTENT_OPERATOR, "", "Content Operator", "content-operator"),
        (_routes.CONTEXT_BUDGET_REVIEW, "", "Context Budget Review", "context-budget-review"),
        (_routes.DATA_ANALYSIS, "", "Data Analysis", "analyze this CSV and summarize the trends"),
        (_routes.APPLE_DESIGN, "", "Apple Design", "Review our iOS checkout against Apple HIG and prepare the frontend remediation"),
        (_routes.EXTERNAL_CONNECTOR_READINESS, "", "External Connector Readiness",
         "Check whether Home Assistant can control this device"),
        (_routes.FAILURE_SIGNAL_AUDIT, "", "Failure Signal Audit", "failure signal audit"),
        (_routes.FRONTEND, "", "Frontend", "build the frontend for this landing page"),
        (_routes.HARNESS_SESSION_INVENTORY, "", "Harness Session Inventory", "harness-session-inventory"),
        (_routes.INSTINCT_LEDGER, "", "Instinct Ledger", "instinct-ledger"),
        (_routes.LIVE_INFO_OPERATOR, "", "Live Info Operator", "live-info-operator"),
        (_routes.MEDIA_INPUT_OPERATOR, "", "Media Input Operator", "media-input-operator"),
        (_routes.PHYSICAL_DEVICE_READINESS, "", "Physical Device Readiness", "physical-device-readiness"),
        (_routes.PRODUCTION_AUDIT, "", "Production Audit", "production-audit"),
        (_routes.PROMPT_IMPORT_READINESS, "", "Prompt Import Readiness", "prompt-import-readiness"),
        (_routes.RULES_DISTILL, "", "Rules Distill", "rules-distill"),
        (_routes.SECURITY_SAFETY_REVIEW, "", "Security Safety Review", "security safety review of these changes"),
        (_routes.APPLICATION_THREAT_MODEL, "", "Application Threat Model",
         "build a threat model for our payment service architecture"),
        (_routes.LIVE_INCIDENT_RESPONSE, "", "Live Incident Response",
         "we have a production outage right now, declare severity and assign an incident commander"),
        (_routes.SKILL_HEALTH, "", "Skill Health", "skill-health"),
        (_routes.SKILL_SCOUT, "", "Skill Scout", "skill-scout"),
        (_routes.ULTRAQA, "", "Ultraqa", "ultraqa this feature until the quality gate passes"),
        (_routes.VERIFICATION_GATE, "", "Verification Gate", "verification gate before we call this done"),
        (_routes.VISUAL_QA, "", "Visual Qa", "visual QA this screenshot against the reference"),
        (_routes.SHOW_REEL, "", "Show reel", "Create a product showcase video for a Japanese audience."),
        (_routes.WORKSPACE_AUDIT, "", "Workspace Audit", "workspace audit"),
        (_routes.FINANCE_ANALYSIS, "", "Finance analysis",
         "Compare Q2 actuals against budget, explain the biggest expense variances, and flag cash risks for the CFO."),
        (_routes.PEOPLE_OPS, "", "People operations",
         "Create an interview scorecard and debrief plan for our first senior support hire."),
        (_routes.LEGAL_COMPLIANCE_REVIEW, "", "Legal and compliance review",
         "Review this vendor DPA for data-processing obligations, risky clauses, and questions for counsel."),
        (_routes.SUPPORT_OPERATIONS, "", "Support operations",
         "Draft a calm reply for this login-outage customer and tell me whether it needs an engineering escalation."),
        (_routes.CURRICULUM_DESIGN, "", "Curriculum design",
         "Design a six-week onboarding curriculum with learning objectives and practical assessments for new support agents."),
        (_routes.LOCALIZATION_REVIEW, "", "Localization review",
         "Review our Korean checkout strings for terminology consistency, cultural fit, and context gaps before launch."),
        (_routes.SALES_DEVELOPMENT, "", "Sales development",
         "Build a discovery plan and qualification questions for a mid-market prospect considering our support platform."),
        (_routes.PRODUCT_BRIEF, "", "Product brief",
         "Create a PRD and prioritization options for reducing first-time user drop-off in onboarding."),
        (_routes.ULTRAPERF, "", "Ultraperf performance loop", "checkout is slow - run a performance audit and find the bottleneck"),
        (_routes.WORKSPACE_FILE_OPERATOR, "", "Workspace File Operator", "workspace-file-operator"),
        # Both of these rendered DOCTOR's card until they declared their own
        # next_action: an operator-category skill with no policy falls through to
        # `run_local_operator_check`, so "메모리 기능 꺼줘" routed correctly and then
        # answered "I can check whether OMH is installed and connected correctly."
        # These cases exist so the harness proves the reply is about the skill.
        (_routes.CAPABILITY_TOGGLE, "", "Capability toggle", "메모리 기능 꺼줘"),
        (_routes.TERMINAL_THEME, "", "Terminal theme", "make a terminal theme for omher"),
        (_routes.MOBILE_PAIR, "", "Mobile pair", "pair my phone with this computer"),
        (_routes.RUNNING_WORK_BOARD, "", "Running work board", "지금 뭐 돌고 있어"),
        (_routes.DECISION_PROTOTYPE, "decision_prototype_prepared", "Decision prototype",
         "decision-prototype: test one uncertain cache choice before planning"),
        (_routes.LIFECYCLE_GROWTH, "lifecycle_growth_prepared", "Lifecycle growth",
         "lifecycle-growth: prepare an onboarding journey and holdout experiment"),
        (_routes.PRODUCT_DISCOVERY_VALIDATION, "product_discovery_validation_prepared", "Product discovery validation",
         "product-discovery-validation: test whether this customer problem deserves a PRD"),
        (_routes.SALES_PIPELINE_REVIEW, "sales_pipeline_review_prepared", "Sales pipeline review",
         "sales-pipeline-review: review this pipeline export for stale deals and forecast calibration"),
        (_routes.JIT_LEARN, "learning_target_confirmation", "Just-in-time learning brief",
         "what should I learn next to solve my current blocker?"),
    )
)


class ChatCardCoverageSummary(TypedDict):
    case_count: int
    passing_count: int
    dedicated_card_count: int
    generic_ack_count: int
    all_passing: bool


class ChatCardCoveragePayload(TypedDict):
    schema_version: str
    source: str
    summary: ChatCardCoverageSummary
    check_basis: list[str]
    cases: list[dict[str, object]]
    claim_boundary: str


def build_chat_card_coverage_demo(*, source: str = "discord") -> ChatCardCoveragePayload:
    if source not in CHAT_SOURCES:
        raise ValueError(f"unsupported demo source: {source}")
    rows = [_evaluate_chat_card_case(case, source=source) for case in CHAT_CARD_COVERAGE_CASES]
    dedicated_count = sum(1 for row in rows if bool(row["dedicated_card"]))
    passing_count = sum(1 for row in rows if bool(row["passed"]))
    generic_ack_count = sum(1 for row in rows if row["observed"]["kind"] == "ack")
    return {
        "schema_version": CHAT_CARD_COVERAGE_SCHEMA_VERSION,
        "source": source,
        "summary": {
            "case_count": len(rows),
            "passing_count": passing_count,
            "dedicated_card_count": dedicated_count,
            "generic_ack_count": generic_ack_count,
            "all_passing": bool(rows) and passing_count == len(rows),
        },
        "check_basis": [
            "The selected workflow matches the expected user-facing route.",
            "The chat response uses a dedicated card kind instead of generic ack.",
            "The wrapper next action matches the expected workflow action.",
            "The response includes renderable actions, claim boundary copy, and not-observed evidence.",
            "This gate checks wrapper-card coverage only; it does not prove live Hermes rendering or execution.",
        ],
        "cases": rows,
        "claim_boundary": (
            "This is deterministic local wrapper-card coverage, not live Hermes chat, "
            "executor execution, review, CI, merge, platform delivery, or plugin-load evidence."
        ),
    }


def format_chat_card_coverage_summary(payload: Mapping[str, object]) -> str:
    summary = _nested(payload, "summary")
    rows = _dict_rows(payload.get("cases", []))
    total = int(summary.get("case_count", len(rows)) or 0)
    passing = int(summary.get("passing_count", 0) or 0)
    generic_ack_count = int(summary.get("generic_ack_count", 0) or 0)
    all_passing = bool(summary.get("all_passing", False))
    lines = [
        "OMH chat card coverage",
        f"Source: {payload.get('source', 'unknown')}",
        f"Result: {passing}/{total} workflow cards dedicated" + (" (all passing)" if all_passing else ""),
        f"Generic ack responses: {generic_ack_count}",
        "",
        "What this proves:",
    ]
    for basis in payload.get("check_basis", []):
        lines.append(f"- {basis}")
    lines.extend(["", "Card rollup:"])
    for row in rows:
        observed = _nested(row, "observed")
        status = "ok" if row.get("passed") else "needs attention"
        next_action = next_action_label(str(observed.get("next_action", "unknown")))
        lines.append(
            f"- {row.get('title', 'Untitled card')}: {status}; "
            f"{observed.get('workflow', 'unknown')} -> {next_action}; card={observed.get('kind', 'unknown')}"
        )
    failed = [row for row in rows if not row.get("passed")]
    if failed:
        lines.extend(["", "Failures:"])
        for row in failed:
            lines.append(f"- {row.get('id', 'unknown')}: {', '.join(row.get('issues', [])) or 'unknown issue'}")
    lines.extend(
        [
            "",
            f"Boundary: {payload.get('claim_boundary', '')}",
            "Use --json for the full machine-readable payload.",
        ]
    )
    return "\n".join(lines)


def _evaluate_chat_card_case(case: ChatCardCoverageCase, *, source: str) -> dict[str, object]:
    interaction = build_chat_interaction_payload(case.message, source=source)
    route = _nested(interaction, "route")
    response = _nested(interaction, "chat_response")
    state = _nested(response, "state")
    actions = _dict_rows(response.get("actions", []))
    observed = {
        "workflow": route.get("selected_skill"),
        "kind": response.get("kind"),
        "next_action": interaction.get("next_action"),
        "phase": state.get("phase"),
        "route_action": route.get("action"),
        "confidence": route.get("confidence"),
        "claim_boundary": response.get("claim_boundary"),
        "action_count": len(actions),
        "primary_action_count": sum(1 for action in actions if action.get("style") == "primary"),
        "evidence_not_observed_count": len(_list_rows(state.get("evidence_not_observed", []))),
    }
    issues: list[str] = []
    if observed["workflow"] != case.expected_skill:
        issues.append(f"expected workflow {case.expected_skill}, observed {observed['workflow']}")
    if observed["kind"] != case.expected_kind:
        issues.append(f"expected kind {case.expected_kind}, observed {observed['kind']}")
    if observed["kind"] == "ack":
        issues.append("generic ack response")
    if observed["next_action"] != case.expected_next_action:
        issues.append(f"expected next action {case.expected_next_action}, observed {observed['next_action']}")
    if case.expected_phase and observed["phase"] != case.expected_phase:
        issues.append(f"expected phase {case.expected_phase}, observed {observed['phase']}")
    if not str(observed["claim_boundary"] or "").strip():
        issues.append("missing claim boundary")
    if not actions:
        issues.append("missing renderable actions")
    if not any(action.get("style") == "primary" for action in actions):
        issues.append("missing primary action")
    if observed["evidence_not_observed_count"] < 1:
        issues.append("missing not-observed evidence")
    return {
        "id": case.id,
        "title": case.title,
        "message_sha256": hashlib.sha256(case.message.encode("utf-8")).hexdigest(),
        "dedicated_card": observed["kind"] != "ack",
        "passed": not issues,
        "expected": {
            "workflow": case.expected_skill,
            "kind": case.expected_kind,
            "next_action": case.expected_next_action,
            "phase": case.expected_phase or None,
        },
        "observed": observed,
        "issues": issues,
    }


def _nested(payload: Mapping[str, object], key: str) -> dict[str, object]:
    value = payload.get(key)
    return value if isinstance(value, dict) else {}


def _dict_rows(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _list_rows(value: object) -> list[object]:
    if not isinstance(value, list):
        return []
    return value
