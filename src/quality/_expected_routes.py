"""Frozen expected outcomes for the routing and wrapper evaluation cases.

Keep these independent of the live catalog and policy. When a workflow has
multiple outcomes, each has its own name so a case pins one specific action.
"""

from typing import NamedTuple


class ExpectedRoute(NamedTuple):
    route_action: str
    workflow: str
    next_action: str
    kind: str


ACCESSIBILITY_AUDIT = ExpectedRoute("dispatch", "accessibility-audit", "prepare_accessibility_audit", "accessibility_audit")
ACHIEVEMENTS = ExpectedRoute("dispatch", "achievements", "show_achievements_summary", "achievements_summary")
ADVERSARIAL_CONSENSUS = ExpectedRoute("dispatch", "adversarial-consensus", "forward_plan_to_selected_workflow", "plan")
AGENT_BOARD = ExpectedRoute("dispatch", "agent-board", "prepare_agent_board_card", "agent_board")
AGENT_DEBUG = ExpectedRoute("dispatch", "agent-debug", "prepare_agent_debug", "agent_debug")
AGENT_EVALUATION = ExpectedRoute("dispatch", "agent-evaluation", "prepare_agent_evaluation", "agent_evaluation")
AGENT_INSTRUCTIONS = ExpectedRoute("dispatch", "agent-instructions", "prepare_instruction_file_update", "instruction_file_update")
AGENT_OPS_REVIEW_PREPARE_CODING_LANE = ExpectedRoute("dispatch", "agent-ops-review", "prepare_coding_lane", "agent_ops_review")
AGENT_OPS_REVIEW_PREPARE_REVIEW_LANE = ExpectedRoute("dispatch", "agent-ops-review", "prepare_review_lane", "agent_ops_review")
AGENT_OPS_REVIEW_REFRESH_AGENT_OPS_STATUS = ExpectedRoute(
    "dispatch", "agent-ops-review", "refresh_agent_ops_status", "agent_ops_review",
)
AGENT_OPS_REVIEW_SHOW_AGENT_OPS_REVIEW = ExpectedRoute("dispatch", "agent-ops-review", "show_agent_ops_review", "agent_ops_review")
AI_JOB_SEARCH = ExpectedRoute("dispatch", "ai-job-search", "prepare_ai_job_search", "ai_job_search")
AI_SLOP_CLEANER_FORWARD_PLAN_TO_SELECTED_WORKFLOW = ExpectedRoute(
    "dispatch", "ai-slop-cleaner", "forward_plan_to_selected_workflow", "plan",
)
AI_SLOP_CLEANER_PRESENT_PLAN = ExpectedRoute("dispatch", "ai-slop-cleaner", "present_plan", "plan")
APPLE_DESIGN = ExpectedRoute("dispatch", "apple-design", "prepare_apple_design_brief", "apple_design")
APPLICATION_THREAT_MODEL = ExpectedRoute(
    "dispatch", "application-threat-model", "prepare_application_threat_model", "application_threat_model",
)
APP_DEBUGGING = ExpectedRoute("dispatch", "app-debugging", "prepare_root_cause_investigation", "root_cause_investigation")
APP_WORK_INTAKE = ExpectedRoute("dispatch", "app-work-intake", "prepare_app_work_intake_card", "app_work_intake")
ASK = ExpectedRoute("dispatch", "ask", "forward_plan_to_selected_workflow", "plan")
AUTOMATION_BLUEPRINT = ExpectedRoute("dispatch", "automation-blueprint", "prepare_scheduled_ops_blueprint", "automation_blueprint")
BACKEND = ExpectedRoute("dispatch", "backend", "prepare_backend_handoff", "backend_contract")
BIOMEDICAL_EVIDENCE = ExpectedRoute("dispatch", "biomedical-evidence", "prepare_biomedical_evidence", "biomedical_evidence")
BOT_TEMPLATE = ExpectedRoute("dispatch", "bot-template", "prepare_bot_template", "bot_template")
BROWSER_OPERATOR = ExpectedRoute("dispatch", "browser-operator", "prepare_browser_operator_card", "browser_operator")
BUILD_FAILURE_TRIAGE = ExpectedRoute("dispatch", "build-failure-triage", "prepare_build_failure_triage", "build_failure_triage")
BUZZ = ExpectedRoute("dispatch", "buzz", "forward_plan_to_selected_workflow", "plan")
CANCEL = ExpectedRoute("dispatch", "cancel", "cancel", "cancellation")
CAPABILITY_TOGGLE = ExpectedRoute("dispatch", "capability-toggle", "apply_capability_toggle", "capability_toggle")
CLARIFY = ExpectedRoute("clarify", "oh-my-hermes", "answer_clarification", "clarification")
CODEBASE_ONBOARDING = ExpectedRoute("dispatch", "codebase-onboarding", "prepare_codebase_onboarding", "codebase_onboarding")
CODEBASE_UML = ExpectedRoute("dispatch", "codebase-uml", "prepare_codebase_uml", "codebase_uml")
CODEGRAPH_REFRESH = ExpectedRoute("dispatch", "codegraph-refresh", "prepare_codegraph_refresh", "codegraph_refresh")
CODE_REVIEW_CHOOSE_EXECUTOR = ExpectedRoute("dispatch", "code-review", "choose_executor", "handoff")
CODE_REVIEW_PREPARE_REVIEW_OR_FOLLOWUP_HANDOFF = ExpectedRoute(
    "dispatch", "code-review", "prepare_review_or_followup_handoff", "review_check",
)
COMMAND_OPERATOR = ExpectedRoute("dispatch", "command-operator", "prepare_command_operator_card", "command_operator")
COMMIT_PR_AUTHORING = ExpectedRoute("dispatch", "commit-pr-authoring", "prepare_commit_pr_text", "commit_pr_draft")
CONNECTOR_OPERATOR = ExpectedRoute("dispatch", "connector-operator", "prepare_connector_operator_card", "connector_operator")
CONTENT_OPERATOR = ExpectedRoute("dispatch", "content-operator", "prepare_content_operator_card", "content_operator")
CONTEXT = ExpectedRoute("dispatch", "context", "prepare_project_terms_context", "project_terms_context")
CONTEXT_BUDGET_REVIEW = ExpectedRoute("dispatch", "context-budget-review", "prepare_context_budget_review", "context_budget_review")
CTO_LOOP = ExpectedRoute("dispatch", "cto-loop", "run_cto_loop", "cto_loop")
CURRICULUM_DESIGN = ExpectedRoute("dispatch", "curriculum-design", "prepare_curriculum_design", "curriculum_design")
DAG_ULW = ExpectedRoute("dispatch", "dag-ulw", "start_dag_run", "dag_run")
DATA_ANALYSIS = ExpectedRoute("dispatch", "data-analysis", "prepare_data_analysis_card", "data_analysis")
DATA_PIPELINES = ExpectedRoute("dispatch", "data-pipelines", "prepare_pipeline_plan", "pipeline_plan")
DATA_SHARE_REVIEW = ExpectedRoute("dispatch", "data-share-review", "prepare_data_share_review", "data_share_review")
DECISION_PROTOTYPE = ExpectedRoute("dispatch", "decision-prototype", "prepare_decision_prototype", "decision_prototype")
DECISION_RECALL = ExpectedRoute("dispatch", "decision-recall", "show_rejected_decision_recall", "decision_recall")
DEEP_INTERVIEW = ExpectedRoute("dispatch", "deep-interview", "answer_clarification", "clarification")
DELIVERABLE_PACKAGE = ExpectedRoute("dispatch", "deliverable-package", "prepare_deliverable_package", "deliverable_package")
DEPLOY_AND_MONITOR = ExpectedRoute("dispatch", "deploy-and-monitor", "prepare_deploy_monitor_plan", "deploy_monitor_plan")
DOCTOR = ExpectedRoute("dispatch", "doctor", "run_local_operator_check", "doctor_health")
EXECUTOR_RUNTIME_READINESS = ExpectedRoute(
    "dispatch", "executor-runtime-readiness", "prepare_executor_runtime_readiness", "executor_runtime_readiness",
)
EXTERNAL_CONNECTOR_READINESS = ExpectedRoute(
    "dispatch", "external-connector-readiness", "prepare_external_connector_readiness", "external_connector_readiness",
)
FAILURE_SIGNAL_AUDIT = ExpectedRoute("dispatch", "failure-signal-audit", "prepare_failure_signal_audit", "failure_signal_audit")
FALLBACK = ExpectedRoute("fallback", "oh-my-hermes", "answer_clarification", "clarification")
FALLBACK_DIRECT = ExpectedRoute("fallback", "oh-my-hermes", "answer_directly", "clarification")
FALLBACK_FILE = ExpectedRoute("fallback", "oh-my-hermes", "answer_file_lookup", "clarification")
FEEDBACK_TRIAGE = ExpectedRoute("dispatch", "feedback-triage", "triage_feedback", "feedback_triage")
FINANCE_ANALYSIS = ExpectedRoute("dispatch", "finance-analysis", "prepare_finance_analysis", "finance_analysis")
FRONTEND = ExpectedRoute("dispatch", "frontend", "prepare_frontend_handoff", "frontend_handoff")
FRONTEND_REFACTOR = ExpectedRoute("dispatch", "frontend-refactor", "forward_plan_to_selected_workflow", "plan")
GATEWAY_INTENT_CARD = ExpectedRoute("dispatch", "gateway-intent-card", "prepare_gateway_intent_card", "gateway_intent")
GEOSPATIAL_ANALYSIS = ExpectedRoute("dispatch", "geospatial-analysis", "prepare_geospatial_analysis", "geospatial_analysis")
GITHUB_EVENT_OPS = ExpectedRoute("dispatch", "github-event-ops", "prepare_github_event_ops_card", "github_event_ops")
GITHUB_ISSUE_INTAKE = ExpectedRoute("dispatch", "github-issue-intake", "prepare_github_issue_intake", "github_issue_intake")
GIT_WORKFLOW = ExpectedRoute("dispatch", "git-workflow", "prepare_git_repair_plan", "git_repair_plan")
HARNESS_SESSION_INVENTORY = ExpectedRoute(
    "dispatch", "harness-session-inventory", "prepare_harness_session_inventory", "harness_session_inventory",
)
HERETIC = ExpectedRoute("dispatch", "heretic", "prepare_steering_plan", "steering_plan")
IAC_CHANGE = ExpectedRoute("dispatch", "iac-change", "prepare_iac_change_plan", "iac_change_plan")
IDEA_TO_DEPLOY = ExpectedRoute("dispatch", "idea-to-deploy", "present_app_delivery_loop", "app_delivery_loop")
IMG_SUMMARY = ExpectedRoute("dispatch", "img-summary", "prepare_visual_prompt_card", "img_summary")
INFERENCE_SERVING = ExpectedRoute("dispatch", "inference-serving", "prepare_inference_serving", "inference_serving")
INSTINCT_LEDGER = ExpectedRoute("dispatch", "instinct-ledger", "prepare_instinct_ledger", "instinct_ledger")
INTERNAL_AUDIT = ExpectedRoute("dispatch", "internal-audit", "prepare_control_test_plan", "control_test_plan")
JEV_ACTION_CHECK = ExpectedRoute("dispatch", "jev-action-check", "prepare_action_hold_check", "action_hold_check")
JEV_ASK = ExpectedRoute("dispatch", "jev-ask", "prepare_typed_ask", "typed_ask")
JEV_DONE_CHECK = ExpectedRoute("dispatch", "jev-done-check", "prepare_completion_objection_check", "completion_objection_check")
JEV_FAILURE_TRIAGE = ExpectedRoute("dispatch", "jev-failure-triage", "prepare_failure_next_move", "failure_next_move")
JEV_REVIEW_GATE = ExpectedRoute("dispatch", "jev-review-gate", "prepare_review_flags", "review_flags")
JEV_ROUTE = ExpectedRoute("dispatch", "jev-route", "prepare_route_question_answer", "route_question_answer")
JIT_LEARN = ExpectedRoute("dispatch", "jit-learn", "prepare_learning_brief", "jit_learn")
LEGAL_COMPLIANCE_REVIEW = ExpectedRoute(
    "dispatch", "legal-compliance-review", "prepare_legal_compliance_review", "legal_compliance_review",
)
LIFECYCLE_GROWTH = ExpectedRoute("dispatch", "lifecycle-growth", "prepare_lifecycle_growth", "lifecycle_growth")
LIVE_INCIDENT_RESPONSE = ExpectedRoute("dispatch", "live-incident-response", "prepare_live_incident_record", "live_incident_record")
LIVE_INFO_OPERATOR = ExpectedRoute("dispatch", "live-info-operator", "prepare_live_info_operator_card", "live_info_operator")
LLM_APP_DEV = ExpectedRoute("dispatch", "llm-app-dev", "prepare_llm_app_build", "llm_app_build")
LOCALIZATION_REVIEW = ExpectedRoute("dispatch", "localization-review", "prepare_localization_review", "localization_review")
LONG_DOCUMENT_READING = ExpectedRoute("dispatch", "long-document-reading", "prepare_long_document_reading", "long_document_reading")
LOOP_ASK_GOAL_BOUNDARY = ExpectedRoute("dispatch", "loop", "ask_goal_boundary", "loop")
LOOP_CHOOSE_PERMISSION_PROFILE = ExpectedRoute("dispatch", "loop", "choose_permission_profile", "loop")
LOOP_PREPARE_SCHEDULED_OPS_BLUEPRINT = ExpectedRoute("dispatch", "loop", "prepare_scheduled_ops_blueprint", "loop")
LOOP_START_LOOP_CYCLE = ExpectedRoute("dispatch", "loop", "start_loop_cycle", "loop")
MAESTRO_FORWARD_PLAN_TO_SELECTED_WORKFLOW = ExpectedRoute("dispatch", "maestro", "forward_plan_to_selected_workflow", "plan")
MAESTRO_PRESENT_PLAN = ExpectedRoute("dispatch", "maestro", "present_plan", "plan")
MARKET_RESEARCH = ExpectedRoute("dispatch", "market-research", "prepare_market_research", "market_research")
MATERIALS_PACKAGE = ExpectedRoute("dispatch", "materials-package", "prepare_material_package", "materials_package")
MEDIA_INPUT_OPERATOR = ExpectedRoute("dispatch", "media-input-operator", "prepare_media_input_card", "media_input")
MEETING_BRIEF = ExpectedRoute("dispatch", "meeting-brief", "prepare_meeting_brief", "meeting_brief")
MEMORY_NEW = ExpectedRoute("dispatch", "memory-new", "prepare_memory_new", "memory_candidate")
MEMORY_SYNC = ExpectedRoute("dispatch", "memory-sync", "prepare_memory_sync", "memory_curation")
META_ROUTER = ExpectedRoute("dispatch", "meta-router", "present_meta_route", "meta_route")
MOBILE_PAIR = ExpectedRoute("dispatch", "mobile-pair", "run_mobile_pair", "mobile_pair")
MOBILE_RELEASE = ExpectedRoute("dispatch", "mobile-release", "prepare_mobile_release_plan", "mobile_release_plan")
MODEL_COMPRESSION = ExpectedRoute("dispatch", "model-compression", "prepare_compression_plan", "compression_plan")
MODEL_FINETUNING = ExpectedRoute("dispatch", "model-finetuning", "prepare_finetune_decision", "finetune_plan")
MODEL_OPTIMIZATION = ExpectedRoute("dispatch", "model-optimization", "run_hermes_research", "web_research")
MODEL_SETUP = ExpectedRoute("dispatch", "model-setup", "run_setup_guide", "setup_guide")
MOLECULAR_DOCKING = ExpectedRoute("dispatch", "molecular-docking", "prepare_molecular_docking", "molecular_docking")
MORNING_BRIEF = ExpectedRoute("dispatch", "morning-brief", "run_setup_guide", "setup_guide")
NATIVE_DEBUGGING = ExpectedRoute("dispatch", "native-debugging", "prepare_native_debug_plan", "native_debug_plan")
OH_MY_HERMES_CHOOSE_SKILL = ExpectedRoute("dispatch", "oh-my-hermes", "choose_skill", "skill_picker")
OH_MY_HERMES_SHOW_COMMAND_PREVIEW = ExpectedRoute("dispatch", "oh-my-hermes", "show_command_preview", "command_preview")
OH_MY_HERMES_SHOW_CONTEXT_BRIEF = ExpectedRoute("dispatch", "oh-my-hermes", "show_context_brief", "context_brief")
OH_MY_HERMES_SHOW_QUICKSTART = ExpectedRoute("dispatch", "oh-my-hermes", "show_quickstart", "quickstart")
OH_MY_HERMES_SHOW_STATUS = ExpectedRoute("dispatch", "oh-my-hermes", "show_status", "status")
OPERATING_RHYTHM = ExpectedRoute("dispatch", "operating-rhythm", "prepare_operating_record", "operating_rhythm")
OPS_OBSERVABILITY_CARD = ExpectedRoute("dispatch", "ops-observability-card", "prepare_ops_observability_card", "ops_observability")
OPS_REVIEW = ExpectedRoute("dispatch", "ops-review", "prepare_ops_review", "ops_review")
PAPER_LEARNING = ExpectedRoute("dispatch", "paper-learning", "prepare_paper_learning", "paper_learning")
PARALLEL_TOOLS = ExpectedRoute("dispatch", "parallel-tools", "run_setup_guide", "setup_guide")
PEOPLE_OPS = ExpectedRoute("dispatch", "people-ops", "prepare_people_ops_brief", "people_ops")
PHYSICAL_DEVICE_READINESS = ExpectedRoute(
    "dispatch", "physical-device-readiness", "prepare_physical_device_readiness", "physical_device_readiness",
)
PLAN_FORWARD_PLAN_TO_SELECTED_WORKFLOW = ExpectedRoute("dispatch", "plan", "forward_plan_to_selected_workflow", "plan")
PLAN_PRESENT_PLAN = ExpectedRoute("dispatch", "plan", "present_plan", "plan")
PRODUCTION_AUDIT = ExpectedRoute("dispatch", "production-audit", "prepare_production_audit", "production_audit")
PRODUCT_BRIEF = ExpectedRoute("dispatch", "product-brief", "prepare_product_brief", "product_brief")
PRODUCT_DISCOVERY_VALIDATION = ExpectedRoute(
    "dispatch", "product-discovery-validation", "prepare_product_discovery_validation", "product_discovery_validation",
)
PRODUCT_DOCS = ExpectedRoute("dispatch", "product-docs", "run_hermes_research", "web_research")
PROMPT_IMPORT_READINESS = ExpectedRoute(
    "dispatch", "prompt-import-readiness", "prepare_prompt_import_readiness", "prompt_import_readiness",
)
PROVIDER_PROFILE_POSTURE = ExpectedRoute(
    "dispatch", "provider-profile-posture", "prepare_provider_profile_posture", "provider_profile_posture",
)
RALPLAN_FORWARD_PLAN_TO_SELECTED_WORKFLOW = ExpectedRoute("dispatch", "ralplan", "forward_plan_to_selected_workflow", "plan")
RALPLAN_PRESENT_PLAN = ExpectedRoute("dispatch", "ralplan", "present_plan", "plan")
REFACTOR_PLAN = ExpectedRoute("dispatch", "refactor-plan", "prepare_refactor_plan", "refactor_plan")
RELATIONAL_DB = ExpectedRoute("dispatch", "relational-db", "prepare_db_change_plan", "db_change_plan")
RELEASE_CUT = ExpectedRoute("dispatch", "release-cut", "prepare_release_plan", "release_plan")
RELIABILITY_REVIEW = ExpectedRoute("dispatch", "reliability-review", "prepare_reliability_review", "reliability_review")
REPORT_PACKAGE = ExpectedRoute("dispatch", "report-package", "prepare_report_package", "report_package")
REPRO_AUDIT = ExpectedRoute("dispatch", "repro-audit", "prepare_repro_audit", "repro_audit")
RESEARCH = ExpectedRoute("dispatch", "research", "run_hermes_research", "web_research")
RESEARCH_BRIEF = ExpectedRoute("dispatch", "research-brief", "run_hermes_research", "web_research")
RESEARCH_DEPARTMENT = ExpectedRoute("dispatch", "research-department", "prepare_research_department_plan", "research_department")
RULES_DISTILL = ExpectedRoute("dispatch", "rules-distill", "prepare_rules_distillation", "rules_distill")
RUNNING_WORK_BOARD = ExpectedRoute("dispatch", "running-work-board", "show_running_work_board", "running_work_board")
RUN_EFFICIENCY = ExpectedRoute("dispatch", "run-efficiency", "show_run_efficiency_report", "run_efficiency")
RUST = ExpectedRoute("dispatch", "rust", "prepare_rust_handoff", "rust_contract")
SALES_DEVELOPMENT = ExpectedRoute("dispatch", "sales-development", "prepare_sales_development", "sales_development")
SALES_PIPELINE_REVIEW = ExpectedRoute("dispatch", "sales-pipeline-review", "prepare_sales_pipeline_review", "sales_pipeline_review")
SECURITY_EVENT_RESPONSE = ExpectedRoute(
    "dispatch", "security-event-response", "prepare_security_event_response", "security_event_response",
)
SECURITY_SAFETY_REVIEW = ExpectedRoute(
    "dispatch", "security-safety-review", "prepare_security_safety_review", "security_safety_review",
)
SHOW_REEL = ExpectedRoute("dispatch", "show-reel", "prepare_show_reel", "show_reel")
SKILL = ExpectedRoute("dispatch", "skill", "run_local_operator_check", "doctor_health")
SKILL_EVAL = ExpectedRoute("dispatch", "skill-eval", "prepare_skill_eval", "skill_eval")
SKILL_HEALTH = ExpectedRoute("dispatch", "skill-health", "prepare_skill_health", "skill_health")
SKILL_SCOUT = ExpectedRoute("dispatch", "skill-scout", "prepare_skill_scout", "skill_scout")
SOURCE_FINDER = ExpectedRoute("dispatch", "source-finder", "prepare_source_finder_plan", "source_finder")
SPEND_GATE = ExpectedRoute("dispatch", "spend-gate", "prepare_pre_spend_card", "pre_spend_card")
SPRITE_FORGE = ExpectedRoute("dispatch", "sprite-forge", "prepare_sprite_forge", "sprite_forge")
STRATEGY_BRIEF = ExpectedRoute("dispatch", "strategy-brief", "prepare_strategy_brief", "strategy_brief")
SUPPORT_OPERATIONS = ExpectedRoute("dispatch", "support-operations", "prepare_support_operations", "support_operations")
SYSTEMATIC_REVIEW = ExpectedRoute("dispatch", "systematic-review", "prepare_systematic_review", "systematic_review")
TECH_DEBT_AUDIT = ExpectedRoute("dispatch", "tech-debt-audit", "prepare_tech_debt_audit", "tech_debt_audit")
TERMINAL_THEME = ExpectedRoute("dispatch", "terminal-theme", "make_terminal_theme", "terminal_theme")
TODO_CHECKLIST = ExpectedRoute("dispatch", "todo-checklist", "declare_plan_checklist", "todo_checklist")
TOOLBELT_READINESS = ExpectedRoute("dispatch", "toolbelt-readiness", "prepare_toolbelt_readiness", "toolbelt_readiness")
ULTRAPERF = ExpectedRoute("dispatch", "ultraperf", "prepare_ultraperf_loop", "ultraperf_loop")
ULTRAQA = ExpectedRoute("dispatch", "ultraqa", "dispatch_to_workflow", "qa_review")
ULTRAWORK_ASK_CLARIFICATION = ExpectedRoute("dispatch", "ultrawork", "ask_clarification", "clarification")
ULTRAWORK_CHOOSE_EXECUTOR = ExpectedRoute("dispatch", "ultrawork", "choose_executor", "handoff")
ULTRAWORK_FORWARD_PLAN_TO_SELECTED_WORKFLOW = ExpectedRoute("dispatch", "ultrawork", "forward_plan_to_selected_workflow", "plan")
ULTRAWORK_PRESENT_PLAN = ExpectedRoute("dispatch", "ultrawork", "present_plan", "plan")
ULTRAWORK_SEND_TO_EXECUTOR = ExpectedRoute("dispatch", "ultrawork", "send_to_executor", "handoff")
ULTRAWORK_SHOW_CODING_HANDOFF_STATUS = ExpectedRoute("dispatch", "ultrawork", "show_coding_handoff_status", "handoff")
ULTRAWORK_SHOW_RUNTIME_HANDOFF = ExpectedRoute("dispatch", "ultrawork", "show_runtime_handoff", "handoff")
VERIFICATION_GATE = ExpectedRoute("dispatch", "verification-gate", "prepare_verification_gate", "verification_gate")
VISUAL_QA = ExpectedRoute("dispatch", "visual-qa", "prepare_visual_qa", "visual_qa")
VOICE_OPERATOR = ExpectedRoute("dispatch", "voice-operator", "prepare_voice_operator_card", "voice_operator")
WEBSEARCH_SETUP = ExpectedRoute("dispatch", "websearch-setup", "run_setup_guide", "setup_guide")
WEB_RESEARCH = ExpectedRoute("dispatch", "web-research", "run_hermes_research", "web_research")
WIKI = ExpectedRoute("dispatch", "wiki", "prepare_wiki_blueprint", "wiki_blueprint")
WORKFLOW_LEARNING_AUDIT_LEARNING_READINESS = ExpectedRoute(
    "dispatch", "workflow-learning", "audit_learning_readiness", "workflow_learning",
)
WORKFLOW_LEARNING_COPY_LEARN_PROMPT = ExpectedRoute("dispatch", "workflow-learning", "copy_learn_prompt", "learning_candidate")
WORKFLOW_LEARNING_RECORD_MISSED_ROUTE = ExpectedRoute("dispatch", "workflow-learning", "record_missed_route", "workflow_learning")
WORKSPACE_AUDIT = ExpectedRoute("dispatch", "workspace-audit", "prepare_workspace_audit", "workspace_audit")
WORKSPACE_FILE_OPERATOR = ExpectedRoute(
    "dispatch", "workspace-file-operator", "prepare_workspace_file_operator_card", "workspace_file_operator",
)
