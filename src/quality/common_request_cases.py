from __future__ import annotations

from dataclasses import dataclass

from . import _expected_routes as _routes


# allow: SIZE_OK -- Curated common-request corpus is a pure deterministic data table.
@dataclass(frozen=True)
class CommonRequestCoverageCase:
    id: str
    family: str
    title: str
    message: str
    expected_route_action: str
    expected_workflow: str
    expected_kind: str
    expected_next_action: str


COMMON_REQUEST_COVERAGE_CASES: tuple[CommonRequestCoverageCase, ...] = tuple(
    CommonRequestCoverageCase(case_id, family, title, message, route.route_action, route.workflow, route.kind, route.next_action)
    for family, examples in (
        ("plan_and_clarify", (
            (_routes.FEEDBACK_TRIAGE, "feedback-triage", "Product feedback triage", "결제 실패 이슈가 자주 나와"),
            (_routes.DEEP_INTERVIEW, "deep-interview-product", "Ambiguous product shaping",
             "I need to improve our onboarding but I do not know where to start"),
            (_routes.RALPLAN_PRESENT_PLAN, "safe-feature-plan", "Safe feature planning",
             "how can I safely add a feature to this repo?"),
        )),
        ("coding_and_delivery", (
            (_routes.CODE_REVIEW_PREPARE_REVIEW_OR_FOLLOWUP_HANDOFF, "release-readiness-review", "Release readiness review",
             "릴리즈 전에 README claim이 실제 코드와 맞는가, doctor/harness가 통과하는가 봐줘"),
            (_routes.CODE_REVIEW_PREPARE_REVIEW_OR_FOLLOWUP_HANDOFF, "ai-coding-safety-review", "AI coding claim review",
             "AI가 했다고 했는데 실제로 뭐 했는지 모르겠다"),
            (_routes.GITHUB_EVENT_OPS, "github-issue-to-pr", "GitHub issue to PR ops",
             "Make this GitHub issue into a PR, run review, update docs, and tell me what changed"),
            (_routes.EXECUTOR_RUNTIME_READINESS, "executor-runtime-choice", "Coding runtime choice",
             "Should I use Codex or Claude Code for this coding task?"),
            (_routes.ULTRAWORK_SHOW_CODING_HANDOFF_STATUS, "coding-progress-status", "Coding-agent progress status",
             "Codex 작업이 진행중인지 확인하고 지금 어떤 상태인지 알려줘"),
            (_routes.ULTRAWORK_PRESENT_PLAN, "hermes-coding-team", "Hermes coding team setup",
             "Hermes 기반 coding team으로 builder reviewer verifier가 나눠서 구현하게 해줘"),
        )),
        ("research_and_sources", (
            (_routes.WEB_RESEARCH, "web-research", "Cited web lookup",
             "web research with citations about current AI agent market trends"),
            (_routes.RESEARCH, "research", "Reference-implementation grounding",
             "deep research on comparable open source implementations before the spec"),
            (_routes.SOURCE_FINDER, "source-finder", "Source acquisition",
             "find papers datasets github repos and public presentations about agent memory"),
            (_routes.PAPER_LEARNING, "paper-learning", "Paper explanation", "논문 PDF를 쉬운 수준으로 섹션별로 해설해줘"),
            (_routes.RESEARCH_DEPARTMENT, "research-department", "Research department brief",
             "I need a weekly leadership brief from support tickets, competitor news, and release risks"),
            (_routes.STRATEGY_BRIEF, "strategy-brief", "Research to strategy", "조사해서 전략 보고서로 만들어줘"),
            (_routes.MEETING_BRIEF, "meeting-brief", "Meeting preparation",
             "prepare meeting agenda decision slots and follow-up template"),
        )),
        ("materials_and_frontend", (
            (_routes.REPORT_PACKAGE, "report-package", "Leadership deck package",
             "create a PPT report package for a monthly leadership status deck"),
            (_routes.MATERIALS_PACKAGE, "materials-package", "Spreadsheet to PDF package", "엑셀 매출 리포트를 PDF로 만들고 렌더 QA까지 준비해줘"),
            (_routes.MATERIALS_PACKAGE, "spreadsheet-dashboard-package", "Spreadsheet dashboard package",
             "엑셀 파일로 KPI 대시보드 만들고 차트랑 요약 탭까지 준비해줘"),
            (_routes.MATERIALS_PACKAGE, "pptx-speaker-notes-package", "Presentation deck with speaker notes",
             "이 원고를 발표용 PPTX로 만들고 발표자 노트도 넣어줘"),
            (_routes.MATERIALS_PACKAGE, "word-document-action-items", "Word document summary and action items",
             "summarize this Word document and extract action items"),
            (_routes.MATERIALS_PACKAGE, "pdf-comparison-summary", "PDF comparison summary", "첨부한 PDF 두 개 비교해서 차이점 정리해줘"),
            (_routes.MATERIALS_PACKAGE, "pdf-table-to-csv", "PDF table extraction to CSV", "extract tables from this PDF into CSV"),
            (_routes.MATERIALS_PACKAGE, "spreadsheet-analysis-brief", "Spreadsheet analysis brief", "첨부한 엑셀 파일 정리해서 분석 브리프로 만들어줘"),
            (_routes.DELIVERABLE_PACKAGE, "deliverable-package", "Attachment-ready deliverable", "이 보고서를 파일로 만들어서 첨부할 수 있게 준비해줘"),
            (_routes.IMG_SUMMARY, "img-summary-poster", "Poster image prompt", "make a poster explaining cron automation"),
            (_routes.VISUAL_QA, "design-layout-qa", "Design and layout quality check", "웹페이지 디자인 레이아웃 QA 해줘"),
            (_routes.FRONTEND, "frontend-handoff", "Frontend implementation handoff", "프론트엔드 구현 handoff 준비해줘"),
            (_routes.VISUAL_QA, "visual-qa", "Rendered visual QA", "visual QA로 화면 깨지는지 봐줘"),
            (_routes.ACCESSIBILITY_AUDIT, "accessibility-audit", "Accessibility audit", "접근성 WCAG 체크해줘"),
            (_routes.CONTENT_OPERATOR, "content-operator", "Publish-ready copy",
             "release notes draft with source scope audience tone and review gates"),
        )),
        ("media_and_inputs", (
            (_routes.MEDIA_INPUT_OPERATOR, "audio-transcription-summary", "Audio transcription summary",
             "transcribe this audio meeting and summarize action items"),
            (_routes.MEDIA_INPUT_OPERATOR, "youtube-video-summary", "YouTube video summary",
             "summarize this YouTube video with timestamps"),
            (_routes.MEDIA_INPUT_OPERATOR, "receipt-image-ocr-table", "Receipt image OCR table",
             "OCR this receipt image into a table with totals and confidence notes"),
            (_routes.MEDIA_INPUT_OPERATOR, "korean-screenshot-text-extraction", "Korean screenshot text extraction",
             "스크린샷에서 텍스트 추출하고 핵심만 요약해줘"),
        )),
        ("ops_and_quality", (
            (_routes.AUTOMATION_BLUEPRINT, "automation-blueprint", "Scheduled ops automation", "매일 아침 릴리즈 위험을 확인하고 변화가 있으면 슬랙에 알려줘"),
            (_routes.OPS_OBSERVABILITY_CARD, "ops-observability", "Run history observability",
             "show token cost latency run history for this automation loop"),
            (_routes.OPS_OBSERVABILITY_CARD, "external-metric-provider", "External metric-provider board",
             "show metric provider cost latency run history"),
            (_routes.RELIABILITY_REVIEW, "reliability-review", "Reliability incident review",
             "run an incident postmortem SLO error budget service reliability review"),
            (_routes.DEPLOY_AND_MONITOR, "deploy-and-monitor", "Deploy and monitor",
             "deploy and monitor this release with rollback and health checks"),
            (_routes.PRODUCTION_AUDIT, "production-audit", "Production readiness audit",
             "production readiness audit with rollback health checks"),
            (_routes.ULTRAPERF, "ultraperf", "Performance bottleneck discovery", "성능 병목이 어디인지 찾아줘"),
            (_routes.OPS_REVIEW, "ops-review", "Operating review", "prepare an ops review with blockers owners and customer signals"),
            (_routes.OPERATING_RHYTHM, "operating-rhythm", "Operating rhythm", "회의록 히스토리 관리하고 스크럼 스프린트 회고 운영 리듬 정리해줘"),
            # Retargeted with `performance-goal`'s retirement into `ultraperf`
            # (#1691). The declared-metric phrasing is kept as its own case beside the
            # discovery-shaped `ultraperf` case above: the two halves used to belong to
            # two skills, and this is the one that proves the folded half still lands.
            (_routes.ULTRAPERF, "performance-optimization", "Performance optimization",
             "performance optimization latency benchmark plan"),
            (_routes.WORKSPACE_AUDIT, "workspace-audit", "Workspace surface audit",
             "audit this workspace prompts skills plugins and hooks for stale config"),
            (_routes.VERIFICATION_GATE, "verification-gate", "Verification gate", "검증 게이트 열고 테스트 CI 증거 확인해줘"),
            (_routes.BUILD_FAILURE_TRIAGE, "build-failure-triage", "Build failure triage",
             "CI build failure logs triage root cause and minimal fix handoff"),
            (_routes.AGENT_EVALUATION, "agent-evaluation", "Agent evaluation", "compare agent outputs with rubric and metrics"),
        )),
        ("knowledge_and_learning", (
            (_routes.RULES_DISTILL, "rules-distill", "Rule candidate distillation", "이 반복 실수를 AGENTS.md 규칙 후보로 정리해줘"),
            (_routes.CODEBASE_ONBOARDING, "codebase-onboarding", "Codebase onboarding", "처음 보는 repo 온보딩 reading path 만들어줘"),
            (_routes.CODEGRAPH_REFRESH, "codegraph-refresh", "Codegraph refresh", "codegraph refresh 상태 점검해줘"),
            (_routes.MEMORY_SYNC, "memory-curation", "Memory curation review", "Hermes가 기억하고 있는 프로젝트 맥락이 오래된 것 같아 정리해줘"),
            (_routes.WORKFLOW_LEARNING_AUDIT_LEARNING_READINESS, "workflow-learning", "Workflow learning",
             "I want Hermes to learn from this workflow and improve the skill next time"),
            (_routes.SKILL_SCOUT, "skill-scout", "Skill candidate scout", "skill scout existing skill 후보를 찾아서 만들지 설치할지 비교해줘"),
            (_routes.SKILL_HEALTH, "skill-health", "Skill health dashboard", "skill health dashboard 보여줘"),
            (_routes.AGENT_DEBUG, "agent-debug", "Stuck agent debug", "agent가 왜 멈췄는지 디버그해줘"),
            (_routes.AGENT_BOARD, "agent-board", "Multi-agent board", "우리 팀 Hermes agent 여러 명이 같이 일할 때 역할과 보드를 잡아줘"),
            (_routes.CONTEXT_BUDGET_REVIEW, "context-budget", "Context budget review", "context budget 압박이 있는지 검토해줘"),
            (_routes.SECURITY_SAFETY_REVIEW, "security-safety", "Security safety review",
             "security safety review prompt injection secrets destructive action check"),
            (_routes.HARNESS_SESSION_INVENTORY, "harness-session-inventory", "Harness session inventory",
             "harness session inventory and mcp drift check"),
            (_routes.INSTINCT_LEDGER, "instinct-ledger", "Instinct ledger", "project instinct ledger 후보를 검토해줘"),
        )),
        ("runtime_tools", (
            (_routes.GATEWAY_INTENT_CARD, "gateway-intent", "Gateway intent card",
             "route Discord Slack Telegram threads with delivery policy"),
            (_routes.VOICE_OPERATOR, "voice-operator", "Voice operator", "does OMH support voice commands?"),
            (_routes.BROWSER_OPERATOR, "browser-operator", "Browser operator", "브라우저 열어서 사이트 상태 확인하는 작업 카드 만들어줘"),
            (_routes.WORKSPACE_FILE_OPERATOR, "workspace-file-operator", "Workspace file operator", "파일 이동/삭제 작업 안전하게 준비해줘"),
            (_routes.COMMAND_OPERATOR, "command-operator", "Command operator", "터미널 명령 실행 전에 안전 게이트랑 증거 슬롯 만들어줘"),
            (_routes.CONNECTOR_OPERATOR, "connector-operator", "Connector operator",
             "send an email to the customer with confirmation gate before delivery"),
            (_routes.CONNECTOR_OPERATOR, "connector-slack-dm", "Slack DM connector action",
             "send a Slack DM to the incident channel after I approve the draft"),
            (_routes.CONNECTOR_OPERATOR, "connector-discord-post", "Discord post connector action",
             "post this summary to Discord after approval"),
            (_routes.CONNECTOR_OPERATOR, "connector-notion-page", "Notion page connector action",
             "create a Notion page from these meeting notes with confirmation before publishing"),
            (_routes.CONNECTOR_OPERATOR, "connector-jira-ticket", "Jira ticket connector action",
             "open a Jira ticket for this bug and link the logs"),
            (_routes.CONNECTOR_OPERATOR, "connector-linear-issue", "Linear issue connector action",
             "create a Linear issue for the checkout regression with acceptance criteria"),
            (_routes.CONNECTOR_OPERATOR, "connector-crm-update", "CRM update connector action",
             "update this HubSpot CRM deal after I confirm the customer note"),
            (_routes.CONNECTOR_OPERATOR, "connector-calendar-invite", "Calendar invite connector action",
             "schedule a calendar invite for the launch review with agenda and attendees"),
            (_routes.LIVE_INFO_OPERATOR, "live-info-operator", "Live information operator",
             "today's Seoul weather with freshness units and provider boundary"),
            (_routes.LIVE_INFO_OPERATOR, "time-zone-lookup", "Time-zone lookup", "what time is it in Tokyo right now?"),
            (_routes.LIVE_INFO_OPERATOR, "exchange-rate-lookup", "Exchange-rate lookup",
             "convert 100 USD to KRW with current exchange rate"),
            (_routes.LIVE_INFO_OPERATOR, "crypto-price-lookup", "Crypto price lookup", "what is the current BTC price?"),
            (_routes.LIVE_INFO_OPERATOR, "sports-score-lookup", "Sports score lookup", "what was the Lakers score last night?"),
            (_routes.LIVE_INFO_OPERATOR, "nearby-place-lookup", "Nearby place lookup", "find nearby restaurants around Gangnam"),
            (_routes.DATA_ANALYSIS, "data-analysis", "Data analysis", "CSV 데이터 분석해서 차트와 결론 만들어줘"),
            (_routes.DATA_ANALYSIS, "table-chart-executive-summary", "Table chart executive summary",
             "turn this table into a chart with an executive summary"),
            (_routes.DATA_ANALYSIS, "spreadsheet-delta-analysis", "Spreadsheet delta analysis",
             "compare these two spreadsheets and explain revenue deltas"),
            (_routes.DATA_ANALYSIS, "cohort-retention-analysis", "Cohort retention analysis",
             "analyze this sales dataset and explain cohorts and retention"),
            (_routes.DATA_ANALYSIS, "korean-conversion-delta-chart-analysis", "Korean conversion delta chart analysis",
             "첨부한 매출 표에서 전환율 델타와 이상치를 분석해서 차트 요약으로 정리해줘"),
            (_routes.TOOLBELT_READINESS, "toolbelt-readiness", "Toolbelt readiness", "can OMH help with MCP setup?"),
        )),
        ("direct_and_catalog", (
            (_routes.FALLBACK_DIRECT, "direct-answer", "Plain concept answer", "what is Kubernetes?"),
            (_routes.FALLBACK_FILE, "file-lookup", "File lookup stays direct", "README 내용 보여줘"),
            (_routes.OH_MY_HERMES_CHOOSE_SKILL, "catalog-picker", "Direct workflow picker", "./omh"),
            (_routes.AGENT_OPS_REVIEW_REFRESH_AGENT_OPS_STATUS, "agent-ops-status", "Agent operations status", "무슨일이노"),
            (_routes.DOCTOR, "doctor-health", "Install/update health", "omh update 잘 된거야?"),
        )),
    )
    for route, case_id, title, message in examples
)
