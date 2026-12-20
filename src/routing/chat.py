from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import re
import unicodedata
from typing import Any, Mapping

from ..plugin_bundle.omh.text_fold import message_cache, routing_text_scope
from ..workflows.loop_command import explicit_loop_invocation_signal
from ..ingress import CHAT_SOURCES, MESSAGING_CHAT_SOURCES, extract_message_text
from ..system.tracker_content import normalize_tracker_content
from ..loopability import assess_loopability
from .catalog_questions import (
    is_catalog_without_shell_question,
    is_file_or_text_lookup_question,
    is_native_entrypoint_question,
    is_skill_catalog_question,
)
from .compound_intent import distinct_complete_domain_signals
from .action_copy import next_action_label as _route_next_action_label
from .capability_off import (
    CAPABILITY_NOTE_KEY,
    CAPABILITY_OFF_KEY,
    REASON_CODE_NO_ENABLED_CANDIDATE,
    route_without_disabled_skills,
)
from ..plugin_bundle.omh.capability_off import CAPABILITY_OFF_REASON_CODE
from .candidate_handoff import SHORTLIST_LEXICAL, WEAK_DISPATCH_EVIDENCE, build_candidate_handoff, shortlist_clarification
from .dispatch_evidence import EVIDENCE_WEAK, GUARD_TRUSTED, dispatch_evidence
from .decision_contract import build_route_decision_contract
from .route_question import (
    DECLINE_ACKNOWLEDGEMENT,
    DECLINE_NO_CANDIDATE,
    DECLINE_ONE_WORD_REPLY,
    DECLINE_SINGLE_CANDIDATE,
    build_route_question_for_candidate_handoff,
    message_digest,
    route_question_candidate_count,
)
from .domain_signals import (
    DomainRouteSignal,
    classify_clarification_relevance,
    excluded_specialist_domain_skills,
    specialist_domain_operator_override,
    specialist_domain_route_signal,
)
from .display_names import canonical_display_mentions
from .input_language import routing_input_language
from ..plugin_bundle.omh.dag_ulw_cues import (
    DAG_ULW,
    asks_about_dag_ulw,
    asks_after_the_sigil,
    big_work_for_dag_ulw,
    dag_ulw_control,
    dispatches_dag_ulw,
    lists_several_code_changes,
    names_several_features,
    reports_or_asks_after_the_name,
    refuses_dag_ulw,
    splits_without_evidence,
    work_over_many_targets,
)
from ..plugin_bundle.omh.invocation_cues import STATUS as INVOKED_STATUS
from ..plugin_bundle.omh.invocation_cues import invoked_instruction
from ..plugin_bundle.omh.hermes_session_commands import (
    LOOP_TIMER_GOAL,
    LOOP_TIMER_NATIVE,
    LOOP_TIMERS_ANSWERED_DIRECTLY,
    host_command_turn,
    host_context_removed,
    loop_timer_verdict,
    person_request_text,
    typed_loop_sets_goal,
)
from ..plugin_bundle.omh.route_question_mode import ROUTE_QUESTION_MODE_OFF, route_question_mode_fields
from ..plugin_bundle.omh.spend_signals import SPEND_GATE_PHRASES, spend_request_clause
from .intent import classify_workflow_intent, scrub_diagnostic_status_text
from .reference_regions import executable_routing_text, reference_regions
from .localization import normalized_phrase, phrase_is_spoken, prepare_routing_text, routing_tokens
from .missed_route import is_missed_route_feedback
from .omh_help import (
    is_omh_docs_question,
    is_omh_intro_question,
    is_omh_quickstart_question,
    is_omh_status_question,
)
from .policy import (
    CONFIDENCE_LEVELS,
    MEMORY_CURATION_INTENT_PHRASES,
    MEMORY_NEW_CAPTURE_PHRASES,
    MEMORY_NEW_SCOPE_PHRASES,
    MEMORY_PROVIDER_LIFECYCLE_READINESS_PHRASES,
    OMH_INVOCATION_MARKERS,
    POINT_IN_TIME_WEB_GUARD,
    SKILL_INVOCATION_MARKERS,
    SKILL_SCOUT_CANDIDATE_ALIAS_PHRASES,
    SKILL_SCOUT_CANDIDATE_BLOCKER_PHRASES,
    SKILL_SCOUT_CANDIDATE_INTENT_PHRASES,
    active_routing_guard_rules,
    explicit_skill_invocation as explicit_skill_name,
    is_ambiguous_scores,
    meets_confidence_threshold,
    point_in_time_web_guard_applies,
)
from .policy import _doctor_health_guard_applies, monitor_trigger_guard_applies
from .policy import asks_to_produce_materials, command_request_is_failure_or_agent_question, guard_label_dispatch_trust
from .policy import _explicit_skill_candidate_is_negated, employer_hiring_intent
from .policy import EXPLICIT_INVOCATION_PREFIXES, bare_name_reports_or_asks
from .policy import _greenfield_project_bootstrap_requested
from .policy import _hermes_setup_guide_requested
from .policy import _github_event_ops_guard_applies
from .policy import app_work_intake_guard_applies, meeting_to_issues_guard_applies
from .policy import _github_issue_intake_guard_applies
from .policy import _invocation_token
from .bot_template_cues import bot_template_id_applied
from .recommend import (
    has_strong_named_catalog_owner,
    recommendation_for_definition,
    recommend_skills,
    shipped_trigger_pack_matches,
    user_trigger_pack_phrase_match,
)
from .query import RoutingQuery
from .route_plan import (
    build_workflow_route_plan,
    compact_workflow_route_plan,
    public_workflow_identifier,
    with_public_skill_names,
)
from .task_cards import classify_task, task_card_recommendation
from .skill_eval_cues import skill_eval_names_the_check
from .ulw_alias import _retired_name_and_alias_index, resolve_codex_owner_choice_cue, resolve_ulw_alias
from .visual_qa_cues import (
    BROWSER_VISUAL_QA_COMMAND_PHRASES,
    BROWSER_VISUAL_QA_PHRASES,
    CUSTOMER_SYMPTOM_REPORT_PHRASES,
    contains_cue_phrase,
)
from ..learning_candidate import build_learning_candidate_card, detect_learning_signal
from ..quality.skill_governance import build_skill_governance_policy, resolve_skill_governance
from ..surfaces.evidence_copy import not_evidence_action_suffix, not_evidence_reply_suffix
from ..skills.catalog import (
    SkillDefinition,
    historical_skill_display_names,
    omh_skill_display_name,
    primary_harness_for_skill,
    routable_definitions,
)


FILE_LOOKUP_REASON = (
    "File or text lookup request; answer directly or ask for the target file instead of dispatching to a workflow keyword."
)
DIRECT_ANSWER_REASON = (
    "Plain user question; answer directly in chat instead of opening an OMH workflow or picker."
)
# A turn Hermes owns, and a loop on a timer, answered in chat without a
# workflow. Which commands Hermes writes such turns for is
# `HOST_COMMAND_TURN_FRAMES` (`hermes_session_commands`); the reason names none
# of them, so a frame added there cannot leave it short.
HOST_COMMAND_TURN_REASON = (
    "Hermes wrote this turn from one of its own session-command templates, and its text is the host's "
    "instruction for the turn; answer directly by following it instead of opening an OMH workflow or picker."
)
NATIVE_LOOP_CADENCE_REASON = (
    "A check repeated on a timer is Hermes' native /loop, which the user starts (for example "
    "/loop 5m <the check>); answer directly with that command instead of opening an OMH workflow or goal loop."
)
# A typed `/loop` whose prompt names OMH's loop or sets it a goal is still Hermes'
# command; OMH's goal loop takes the goal from its own form, `./loop <goal>`
# (the wrapper's picker entry for the loop skill).
TYPED_LOOP_GOAL_REASON = (
    "The user typed Hermes' own /loop with a cadence, which Hermes runs on that timer itself; its prompt "
    "names OMH's loop or sets it a goal, and OMH's goal loop starts from ./loop <goal>, not from /loop. "
    "Answer directly: say /loop repeats its prompt as written and offer ./loop <goal> for the goal loop, "
    "instead of opening an OMH workflow."
)
# A loop on a timer whose prompt spends the person's money (`spend_signals`) is
# not answered with /loop: it opens the spend gate.
SPENDING_LOOP_REASON = (
    "A loop on a timer whose prompt spends the person's money: a scheduled run never spends, so the "
    "pre-spend card, the person's typed confirmation, and the cap come now, before the loop is set up."
)
# The same timer on a programming or media loop: a question, not a request to repeat a check.
LOOP_CONSTRUCT_REASON = (
    "A programming or media loop on a timer is a question about that loop, not a request to repeat a "
    "check; answer directly instead of opening an OMH workflow or goal loop."
)
# A backlog of separate code changes handed over as a list (`dag_ulw_cues.lists_several_code_changes`) is made in the
# current session, one change after another. Paired runs measured a dag-ulw graph slower than Hermes alone on such a
# backlog at equal quality (each child re-reads the shared code), so the list is neither split nor handed to the lane a
# word in one item scores ("stock", "price", "crash").
CODE_BACKLOG_REASON = (
    "A listed backlog of separate code changes: make them in this session, one after another; do not split them "
    "into a dag-ulw graph or child agents, and do not open an OMH workflow for one item's word."
)
# The stable name of each fallback above, carried as the decision's
# `reason_code` beside its prose. A consumer branches on the code: the prose is
# for a reader and may be reworded, and the compact `route_decision` contract
# truncates it. Routes with no code here carry no `reason_code` at all.
REASON_CODE_FILE_LOOKUP = "file_lookup"
REASON_CODE_DIRECT_ANSWER = "direct_answer"
REASON_CODE_HOST_COMMAND_TURN = "host_command_turn"
REASON_CODE_NATIVE_LOOP_CADENCE = "native_loop_cadence"
REASON_CODE_TYPED_LOOP_GOAL = "typed_loop_goal"
REASON_CODE_LOOP_CONSTRUCT = "loop_construct"
REASON_CODE_CODE_BACKLOG = "code_backlog"
# The fallbacks answered directly in chat, without a workflow or picker, by
# code, with the prose each one carries.
_DIRECT_ANSWER_REASONS = {
    REASON_CODE_DIRECT_ANSWER: DIRECT_ANSWER_REASON,
    REASON_CODE_HOST_COMMAND_TURN: HOST_COMMAND_TURN_REASON,
    REASON_CODE_NATIVE_LOOP_CADENCE: NATIVE_LOOP_CADENCE_REASON,
    REASON_CODE_TYPED_LOOP_GOAL: TYPED_LOOP_GOAL_REASON,
    REASON_CODE_LOOP_CONSTRUCT: LOOP_CONSTRUCT_REASON,
    REASON_CODE_CODE_BACKLOG: CODE_BACKLOG_REASON,
}
DIRECT_ANSWER_REASON_CODES = frozenset(_DIRECT_ANSWER_REASONS)
# The direct answers to a loop on a timer: Hermes' own /loop, or a question
# about a programming or media loop.
LOOP_TIMER_ANSWER_REASON_CODES = frozenset(
    {REASON_CODE_NATIVE_LOOP_CADENCE, REASON_CODE_TYPED_LOOP_GOAL, REASON_CODE_LOOP_CONSTRUCT}
)
WEAK_DISPATCH_EVIDENCE_REASON = (
    "The best match scored high on shared everyday words or a guard boost, not on its own trigger "
    "phrase; offer the shortlist and let the user or Hermes choose before dispatch."
)
DAG_ULW_CANCEL_OR_RUN_REASON = (
    "A stop word ends words after dag-ulw's name that may name the work: it may stop the run in progress or name "
    "the work for a new run; ask which before doing either."
)
_DAG_ULW_CANCEL_OR_RUN_CLARIFICATION = (
    "Ask one short question that names both readings: stop the dag-ulw run in progress, or start a dag-ulw run on "
    "the work those words name. Do neither until the user answers."
)
ROUTE_EXPLANATION_SCHEMA_VERSION = "route_explanation/v1"
MULTIPLE_COMPLETE_DOMAIN_INTENTS = "multiple_complete_domain_intents"
_ROUTER_SKILL = "oh-my-hermes"

# Vagueness gate on heavy-mode routing (P2-12): `ultrawork` and `maestro` start
# a multi-step, potentially expensive lane. A request that names no concrete
# anchor should ask one targeted question instead of dispatching on guesswork.
# `loop` and the coding-delegation bridge (choose_executor/present_plan/...)
# stay out of scope -- their own review step already requires an owner choice
# before anything runs.
_HEAVY_LANE_ROUTE_SKILLS = frozenset({"ultrawork", "maestro", "dag-ulw"})
_HEAVY_LANE_TRIGGER_TOKEN_STEMS: dict[str, tuple[str, ...]] = {
    "ultrawork": ("ultrawork", "ulw"),
    "maestro": ("maestro",),
    "dag-ulw": ("ultrawork", "ulw", "dag"),
}
# Big work by intent (owner direction 2026-10-21): an `ultrawork` route nobody named, for a request whose own
# words say it has several parts, goes to `dag-ulw`, which plans it as a graph and runs it to a verified goal. The
# reading is `dag_ulw_cues.big_work_for_dag_ulw`, which the in-Hermes route hint reads too, so the two agree.
_HEAVY_LANE_VAGUENESS_MAX_WORDS = 8
# Generic filler and unresolved deictic references ("this", "it", "그거") in
# the languages the trigger-language packs already cover. None of these name
# a target, scope, or success criterion on their own. Matched by substring so
# a fused-language token ("ulw로", "それやって") still empties out correctly.
_HEAVY_LANE_VAGUENESS_FILLER_SUBSTRINGS: tuple[str, ...] = (
    # English: bare-verb filler and deictic pronouns not already stripped by
    # routing_tokens' stopword list.
    "fix", "do", "help", "please", "just", "handle", "now",
    # Korean: bare fix/do-it-please compounds, a fused particle left over from
    # stripping a trigger stem (e.g. "ulw" out of "ulw로"), and deictic
    # pronouns.
    "고쳐줘", "해줘", "해주세요", "부탁해", "부탁드려요", "로", "좀",
    "이거", "그거", "저거", "이것", "그것", "저것", "이걸", "그걸", "저걸",
    # Japanese: bare do-it-please compounds and deictic pronouns.
    "直して", "やって", "お願い", "これ", "それ", "あれ", "この", "その", "あの",
    # Chinese (Simplified): bare fix/do-it compounds, the BA-marker, and
    # deictic pronouns.
    "修复", "搞定", "把", "这个", "那个", "这些", "那些",
)
_HEAVY_LANE_VAGUENESS_REASON_PREFIX = "Heavy-lane request names no concrete target for"

# Approval vocabulary for the engine-entry gate (#1638). Phrases only, never
# bare tokens: `fine`, `good` and `좋아` are ordinary words that appear
# throughout requests, and it is the ACT of approving that has to be
# recognized, not the sentiment.
#
# Languages: English and Korean. Both are validated against sentences a person
# in this repository actually sends -- the report that opened #1638 is Korean.
# Japanese and Chinese are deliberately absent rather than guessed at: an
# approval phrasing that reads naturally is not something to invent, and a
# phrase list nobody has checked would fire on requests. An approval in ja/zh
# therefore still over-routes exactly as it does today, which is the safe
# direction for a missing entry and is recorded as follow-up rather than
# silently absent.
_ENGINE_ENTRY_APPROVAL_PHRASES: tuple[str, ...] = (
    # English: the plan/design/spec is accepted, with or without a go-ahead.
    "is fine",
    "looks fine",
    "looks good",
    "sounds good",
    "seems fine",
    "seems good",
    "lgtm",
    "looks right",
    "is approved",
    "go ahead with",
    "ship it",
    "let's go with",
    "lets go with",
    "happy with",
    "no objections",
    "no changes needed",
    "fine by me",
    "good to go",
    # Korean: acceptance and the go-ahead that follows it. `좋아` alone is
    # excluded for the reason above -- it opens ordinary requests too -- so
    # every entry carries the approving verb or its sentence-final form.
    "좋아요",
    "좋습니다",
    "괜찮아요",
    "괜찮습니다",
    "동의합니다",
    "승인",
    "확정",
    "이대로",
    "그대로 진행",
    "그대로 가",
    "진행해",
    "진행하자",
    "진행합시다",
    "문제없어",
    "문제없습니다",
    "이의 없",
    "수정할 것 없",
)
# Whole-message English replies for the route question's `one_word_reply`
# decline (#1938), kept apart from the approval phrases above on purpose.
# Those decide dispatch at the engine-entry gate; these only decide whether a
# prepared question has anything to ask, so adding a word here moves a shadow
# record and never a route. Each entry is a reply only when it is the entire
# message. `stop` is deliberately absent: its question offers `cancel` and
# `loop`, which is a one-word request the question can decide.
_ROUTE_QUESTION_ONE_WORD_REPLIES = frozenset(
    {
        # Go-ahead.
        "yes",
        "yeah",
        "yep",
        "yup",
        "sure",
        "proceed",
        "approved",
        # Refusal.
        "no",
        "nope",
        "nah",
        # Acknowledgement.
        "cool",
        "great",
        "nice",
        "perfect",
    }
)
_ENGINE_ENTRY_APPROVAL_REASON_PREFIX = "Approval-shaped message named"
# Deliberately names no skill. Offering the one the person just approved is the
# defect restated as a question, and the rule this gate enforces asks for a
# restatement of what would start plus an explicit go-ahead -- not a picker.
_ENGINE_ENTRY_APPROVAL_CLARIFICATION = (
    "This message accepts something rather than asking for work. Do not start a "
    "workflow on it: say in one line what would start next and what it would "
    "cover, and wait for the user to say go."
)
_HEAVY_LANE_VAGUENESS_CLARIFICATION_TEMPLATES: dict[str, str] = {
    "ultrawork": (
        "Before starting `ultrawork`, name the concrete target (file, module, or "
        "component), the scope of the change, and the success criterion (test or "
        "acceptance check) that proves it worked."
    ),
    "maestro": (
        "Before preparing a `maestro` handoff, name the concrete target (file, "
        "module, or component), the scope of the handoff, and the success "
        "criterion the executor should verify against."
    ),
    "dag-ulw": (
        "Before starting a `dag-ulw` run, name the goal, the parts it covers "
        "(files, modules, or components), and the check that proves it is done."
    ),
}
_SPECIFIC_CAPABILITY_CATALOG_MIN_SCORE = 6
_SPECIFIC_CAPABILITY_EXCLUDED_SKILLS = frozenset(
    {
        _ROUTER_SKILL,
        "ask",
        "cancel",
        "plan",
        "skill",
    }
)
_BROAD_CAPABILITY_CATALOG_PHRASES = (
    "planning, research, and coding",
    "planning/research/coding",
    "planning, research, coding",
    "deep-interview/ralplan/loop",
    "계획/리서치/코딩",
    "플랜/리서치/코딩",
)
_BROAD_CAPABILITY_TOPIC_TOKENS = frozenset(
    {
        "planning",
        "plan",
        "research",
        "coding",
        "interview",
        "workflow",
        "workflows",
        "skill",
        "skills",
        "계획",
        "플랜",
        "리서치",
        "코딩",
        "워크플로",
        "워크플로우",
        "스킬",
    }
)
_DIRECT_PICKER_ALIASES = frozenset(("./", "./o", "./om", "./omh", "/o", "/om", "/omh", "./skills", "/skills"))
_DIRECT_MAINTENANCE_LIST_COMMANDS = frozenset(
    (
        "omh list",
        "./omh list",
        "/omh list",
        "oh my hermes list",
        "oh-my-hermes list",
        "omh 목록",
        "./omh 목록",
        "/omh 목록",
        "omh 리스트",
        "./omh 리스트",
        "/omh 리스트",
    )
)
_GUARDED_OPERATOR_FAST_PATH_IDS = frozenset(
    {
        "coding_handoff_status_before_clarify",
        "coding_progress_status_before_clarify",
        "doctor_health_before_skill_catalog",
        "executor_runtime_readiness_before_generic_advice",
        "harness_session_inventory_before_toolbelt_or_observability",
        "img_summary_before_materials_or_delivery",
        "memory_curation_before_generic_clarification",
        "memory_provider_lifecycle_before_toggle_or_file_operation",
        "media_input_operator_before_generic_content_or_direct",
        "ops_observability_before_generic_loop",
        "provider_profile_posture_before_toolbelt_readiness",
        "toolbelt_readiness_before_generic_or_visual_fallback",
        "workspace_file_operator_before_materials_or_coding",
        "command_operator_before_generic_terminal_or_coding",
    }
)
_GUARDED_OPERATOR_FAST_PATH_PRIORITY = (
    "executor_runtime_readiness_before_generic_advice",
    "harness_session_inventory_before_toolbelt_or_observability",
    "coding_handoff_status_before_clarify",
    "coding_progress_status_before_clarify",
    "ops_observability_before_generic_loop",
    "doctor_health_before_skill_catalog",
    "memory_provider_lifecycle_before_toggle_or_file_operation",
    "provider_profile_posture_before_toolbelt_readiness",
    "toolbelt_readiness_before_generic_or_visual_fallback",
    "workspace_file_operator_before_materials_or_coding",
    "command_operator_before_generic_terminal_or_coding",
    "media_input_operator_before_generic_content_or_direct",
    "img_summary_before_materials_or_delivery",
    "memory_curation_before_generic_clarification",
)
_GUARDED_OPERATOR_META_BLOCKERS = (
    "developer note",
    "developer test",
    "not asking to",
    "only vocabulary",
    "vocabulary",
    "route:",
    "routing",
    "router",
    "setup test",
    "test:",
    "라우팅",
    "라우터",
    "용어",
    "오해",
    "테스트",
    "요구사항은 없어",
)
_FEEDBACK_TRIAGE_FAST_PATH_BLOCKERS = (
    "codex",
    "claude code",
    "handoff",
    "implementation",
    "implement",
    "fix",
    "review",
    "track",
    "repro",
    "reproduction",
    "plan",
    "pr",
    *BROWSER_VISUAL_QA_PHRASES,
    "코덱스",
    "클로드 코드",
    "핸드오프",
    "구현",
    "고쳐",
    "고치",
    "수정",
    "리뷰",
    "추적",
    "재현",
    "계획",
    "pr",
)
_BROWSER_VISUAL_QA_FAST_PATH_TERMS = BROWSER_VISUAL_QA_COMMAND_PHRASES
_CUSTOMER_SYMPTOM_REPORT_FAST_PATH_TERMS = CUSTOMER_SYMPTOM_REPORT_PHRASES
_FEEDBACK_TRIAGE_FAST_PATH_TERMS = (
    "payment failure",
    "payment failures",
    "checkout is broken",
    "checkout broken",
    "checkout timeout",
    "checkout timeouts",
    "refunds after checkout",
    "app keeps crashing",
    "crashing after login",
    "dashboard 500",
    "dashboard 500s",
    "login 500",
    "결제 실패",
    "결제실패",
    "체크아웃 실패",
    "체크아웃 오류",
    "로그인 후 크래시",
    "로그인하고 크래시",
    "대시보드 500",
)
_PRODUCT_SHAPING_FAST_PATH_BLOCKERS = _FEEDBACK_TRIAGE_FAST_PATH_BLOCKERS + (
    "bug",
    "issue",
    "broken",
    "create a pr",
    "open a pr",
    "pull request",
    "버그",
    "이슈",
    "pr 만들어",
    "pr 열어",
)
_PRODUCT_SHAPING_FAST_PATH_TERMS = (
    "improve our onboarding",
    "improve onboarding",
    "make onboarding smoother",
    "make onboarding feel smoother",
    "make the user experience smoother",
    "make the product experience better",
    "not sure where to start",
    "where to start",
    "온보딩을 더 부드럽게",
    "온보딩 개선",
    "어디서 시작",
    "어디부터 시작",
)
_LEARNING_CANDIDATE_FAST_PATH_BLOCKERS = (
    "learn this",
    "make a skill from this",
    "from now on",
    "기억해:",
    "기억해",
)
_WORKFLOW_LEARNING_FAST_PATH_TERMS = (
    "workflow trace",
    "workflow traces",
    "learning trace",
    "skill improvement",
    "skill patch",
    "routing regression",
    "regression case",
    "route regression",
    "workflow went wrong",
    "improve a workflow",
    "workflow learning",
    "omh 기능",
    "omh context",
    "omh 컨텍스트",
    "generic answer",
    "general answer",
    "일반 답변",
    "워크플로우",
    "워크플로",
    "스킬",
    "라우팅",
    "라우터",
)
_WORKFLOW_LEARNING_FAST_PATH_ACTION_TERMS = (
    "improve",
    "improvement",
    "fix next time",
    "next time",
    "learn from",
    "add regression",
    "record",
    "audit",
    "patch",
    "고칠",
    "개선",
    "다음엔",
    "다음에는",
    "학습",
    "기록",
    "회귀",
    "틀렸",
    "안 썼",
    "안쓴",
    "쓴거같진",
    "쓴 것 같진",
    "쓰지 않았",
    "우선순위",
    "문제",
    "모르",
    "못 보",
    "빠져",
    "빠짐",
    "잘못 고른",
    "잘못 골",
)
_BOUNDARY_MARKER_LABELS: tuple[tuple[str, str], ...] = (
    ("meeting happened", "meeting occurrence"),
    ("meeting, scrum, sprint, retro", "meeting/scrum/sprint/retro occurrence"),
    ("scrum, sprint, retro", "meeting/scrum/sprint/retro occurrence"),
    ("decisions were accepted", "decision acceptance"),
    ("decision, or action item", "decision acceptance"),
    ("action item happened", "action item completion"),
    ("not deploy", "deployment"),
    ("health-check", "health check"),
    ("health check", "health check"),
    ("rollback", "rollback"),
    ("incident evidence", "incident evidence"),
    ("target accepted", "target acceptance"),
    ("agent accepted", "target acceptance"),
    ("accepted, worked", "target acceptance"),
    ("accepted, executed", "target acceptance"),
    ("worked", "work progress"),
    ("executed, heartbeat", "work progress"),
    ("heartbeat-ed", "heartbeat"),
    ("heartbeat", "heartbeat"),
    ("completed work", "completion"),
    ("or completed.", "completion"),
    ("billing truth", "billing truth"),
    ("provider quota truth", "provider quota truth"),
    ("complete tracing", "complete tracing"),
    ("workflow completion", "workflow completion"),
    ("successful workflow completion", "workflow completion"),
    ("host load", "host load"),
    ("mcp tool-call", "MCP tool-call"),
    ("mcp tool call", "MCP tool-call"),
    ("connector availability", "connector availability"),
    ("worktree cleanup", "worktree cleanup"),
    ("merge-conflict resolution", "merge-conflict resolution"),
    ("merge conflict resolution", "merge-conflict resolution"),
    ("session progress", "session progress"),
    ("command execution", "command execution"),
    ("artifact write", "artifact write"),
    ("runtime, tool, mcp server", "runtime proof"),
    ("tool, mcp server, ci job", "tool invocation"),
    ("mcp server, ci job", "MCP server"),
    ("platform action", "platform action"),
    ("performance proof", "performance proof"),
    ("full pdf extraction", "full PDF extraction"),
    ("figure ocr", "figure OCR"),
    ("external citation checking", "external citation checking"),
    ("citation checking", "external citation checking"),
    ("math validation", "math validation"),
    ("code reproduction", "code reproduction"),
    ("paper claims", "paper claim verification"),
    ("generated image", "image generation"),
    ("image generation", "image generation"),
    ("visual qa", "visual QA"),
    ("ocr output", "OCR output"),
    ("screenshot text extraction", "screenshot text extraction"),
    ("receipt fields", "receipt fields"),
    ("speech-to-text output", "speech-to-text output"),
    ("timestamp accuracy", "timestamp accuracy"),
    ("copyright clearance", "copyright clearance"),
    ("media-summary correctness", "media-summary correctness"),
    ("media summary correctness", "media-summary correctness"),
    ("file export", "file export"),
    ("file generation", "file generation/export"),
    ("file extraction", "file extraction"),
    ("web search", "web search"),
    ("source retrieval", "source retrieval"),
    ("sources were fetched", "source retrieval"),
    ("repository clone", "repository clone"),
    ("download", "download"),
    ("file hash verification", "file hash verification"),
    ("license verification", "license verification"),
    ("source correctness verification", "source correctness verification"),
)
_BOUNDARY_REGEX_LABELS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern), label)
    for pattern, label in (
        (r"\bplan acceptance\b", "plan acceptance"),
        (r"\bdispatch(?:ed)?\b", "executor/runtime dispatch"),
        (r"\bexecution\b", "execution"),
        (r"\bimplementation\b", "implementation"),
        (r"\bapi\b", "API access"),
        (r"\bcredential\b", "credential validation"),
        (r"\bconnector\b", "connector invocation"),
        (r"\bdelivery\b", "delivery"),
        (r"\battachment\b", "attachment"),
        (r"\breview\b", "review"),
        (r"\bverification\b", "verification"),
        (r"\bci\b", "CI"),
        (r"\bmerge(?:-readiness)?\b", "merge"),
    )
)
_GENERIC_CATALOG_COLLECTION_MARKERS = (
    "workflow",
    "workflows",
    "skill",
    "skills",
    "command",
    "commands",
    "기능",
    "명령",
    "스킬",
    "워크플로",
    "워크플로우",
)
_GENERIC_PICKER_COLLECTION_MARKERS = tuple(
    marker for marker in _GENERIC_CATALOG_COLLECTION_MARKERS if marker != "기능"
)
_GENERIC_CATALOG_LISTING_MARKERS = (
    "available",
    "installed",
    "do you have",
    "can omh do",
    "can oh-my-hermes do",
    "explain",
    "describe",
    "list",
    "show",
    "menu",
    "picker",
    "알려",
    "보여",
    "뭐있어",
    "뭐 있어",
    "뭐가있어",
    "뭐가 있어",
    "무엇이 있어",
    "목록",
    "리스트",
    "할 수 있는",
)
_GENERIC_OMH_CAPABILITY_LISTING_MARKERS = (
    "what can omh do",
    "what can oh-my-hermes do",
    "what does omh do",
    "what does oh-my-hermes do",
    "how can omh help",
    "how can oh-my-hermes help",
    "omh 뭐 할 수",
    "omh 무엇을 할 수",
    "omh에서 쓸 수 있는",
    "omh가 뭐 해",
    "omh가 무엇을 해",
    "omh는 뭐 해",
    "omh는 무엇을 해",
    "omh 기능 뭐",
)
_SPECIFIC_CAPABILITY_ALIAS_PHRASES = (
    "workflow learning",
    "workflow trace",
    "skill patch",
    "routing regression",
    "route regression",
    "research ops",
    "gateway routing",
    "message routing",
    "platform routing",
    "coding agents",
    "coding agent",
    "executors",
    "runtimes",
    "top skills",
    "popular skills",
    "famous hermes skills",
    "useful hermes skills",
    "hermes skills/plugin",
    "skills/plugin",
    "agentskills.io top skills",
    *SKILL_SCOUT_CANDIDATE_ALIAS_PHRASES,
    "유명한 hermes skills",
    "유명한 hermes skill",
    "유용한 hermes skills",
    "스킬 플러그인 후보",
    "플러그인 찾아",
    "플러그인 비교",
    "없는 것 설치할지 비교",
)
_SPECIFIC_CAPABILITY_FAST_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "paper-learning",
        (
            "papers",
            "paper pdf",
            "paper pdfs",
            "pdf papers",
            "paper explanation",
            "paper learning",
        ),
    ),
    (
        "source-finder",
        (
            "source finding",
            "source acquisition",
            "source candidates",
            "datasets",
            "dataset search",
            "github repos",
            "github repositories",
            "github oss repos",
            "public presentations",
        ),
    ),
    (
        "workflow-learning",
        (
            "workflow learning",
            "learning trace",
            "skill patch",
            "routing regression",
        ),
    ),
    (
        "instinct-ledger",
        (
            "instinct ledger",
            "project instincts",
            "project-scoped instincts",
            "global instincts",
            "instinct promotion",
            "export instincts",
        ),
    ),
    (
        "agent-debug",
        (
            "agent debug",
            "agent debugging",
            "agent introspection",
            "agent self-debug",
            "self-debug",
            "self debugging",
            "looping agent",
            "agent loop failure",
            "agent run stuck",
            "tool retry loop",
            "repeated tool calls",
            "agent context drift",
        ),
    ),
    (
        "skill-scout",
        (
            "skill scout",
            "skill scouting",
            "skill candidate",
            "skill candidates",
            "skill candidate search",
            "skill discovery",
            "find a skill",
            "find skills",
            "top skills",
            "popular skills",
            "famous hermes skills",
            "useful hermes skills",
            "hermes skills/plugin",
            "skills/plugin",
            "agentskills.io top skills",
            *SKILL_SCOUT_CANDIDATE_ALIAS_PHRASES,
            "existing skill",
            "fork a skill",
            "extend a skill",
            "유명한 hermes skills",
            "유명한 hermes skill",
            "유용한 hermes skills",
            "스킬 플러그인 후보",
            "플러그인 찾아",
            "플러그인 비교",
            "없는 것 설치할지 비교",
        ),
    ),
    (
        "skill-health",
        (
            "skill health",
            "skill health dashboard",
            "skill health dashboards",
            "skill portfolio health",
            "skill dashboard",
            "skill dashboards",
            "pending skill amendments",
        ),
    ),
    (
        "gateway-intent-card",
        (
            "discord gateway routing",
            "gateway routing",
            "message routing",
            "platform routing",
        ),
    ),
    (
        "executor-runtime-readiness",
        (
            "coding agents",
            "coding agent",
            "executors",
            "runtimes",
        ),
    ),
    (
        "img-summary",
        (
            "image generation",
            "image generation features",
            "image generation support",
            "image tool support",
            "visual generation",
            "visual card support",
            "summary image",
            "image cards",
        ),
    ),
)
_DIRECT_ANSWER_STARTERS = (
    "what ",
    "what's ",
    "whats ",
    "how ",
    "how do ",
    "how can ",
    "why ",
    "please explain",
    "explain ",
    "describe ",
    "tell me ",
)
_DIRECT_ANSWER_SOFT_PREFIXES = (
    "just ",
    "can you ",
    "could you ",
)
_DIRECT_ANSWER_HOW_TO_STARTERS = (
    "how ",
    "how do ",
    "how do i ",
    "how can ",
    "how can i ",
    "how to ",
)
_DIRECT_ANSWER_CONCEPT_STARTERS = (
    "what is ",
    "what's ",
    "whats ",
    "what are ",
    "what does ",
    "define ",
    "meaning of ",
    "explain what ",
    "explain the concept of ",
)
_DIRECT_ANSWER_MULTILINGUAL_CONCEPT_STARTERS = (
    "¿qué es ",
    "qué es ",
    "que es ",
    "qu'est-ce que ",
    "qu’est-ce que ",
    "was ist ",
)
_DIRECT_ANSWER_CONCEPT_EXPLAIN_STARTERS = (
    "explain ",
    "describe ",
    "tell me about ",
)
_DIRECT_ANSWER_HOW_WORK_STARTER = "explain how "
_DIRECT_ANSWER_HOW_WORK_ENDINGS = (" work", " works")
_DIRECT_ANSWER_MULTILINGUAL_EXPLAIN_STARTERS = (
    "explícame ",
    "explicame ",
    "explique ",
    "erkläre ",
    "erklaere ",
)
_DIRECT_ANSWER_MULTILINGUAL_CONCEPT_MARKERS = (
    "とは何ですか",
    "とはなんですか",
    "とは何",
    "是什么",
    "是什麼",
    "क्या है",
    "क्या हैं",
    "क्या होता है",
)
_DIRECT_ANSWER_MULTILINGUAL_EXPLAIN_MARKERS = (
    "説明して",
    "説明してください",
    "解释一下",
    "解釋一下",
)
_DIRECT_ANSWER_MULTILINGUAL_CONTEXT_QUESTIONS = (
    "was ist los",
)
_AGENT_OPS_STATUS_FAST_PATH_SKILL = "agent-ops-review"
_AGENT_OPS_STATUS_FAST_PATH_EXACT_PHRASES = (
    "status update please",
    "give me a status update",
    "show me the current status",
    "what is the current status",
    "what are you doing",
    "what are you doing now",
    "what is going on",
    "what is going on rn",
    "what are you working on",
    "what was i working on",
    "what is the current pr status",
    "what is current pr status",
    "current pr status",
    "pr status update",
    "current pr review status",
    "did the current pr review pass",
    "is the current work done",
    "is this work done",
    "show session status",
    "show me the session status",
    "where are we",
    "where are we at",
    "start the omh menubar",
    "restart the omh menubar",
    "start the omh menu bar",
    "restart the omh menu bar",
    "start omh hud",
    "restart omh hud",
    "show the omh menu bar",
    "show the omh menubar",
    "omh menu bar icon is missing",
    "omh menubar icon is missing",
    "did ci pass",
    "ci passed",
    "ci status",
    "did the pr merge",
    "is the pr merged",
    "is this ready to ship",
    "is this ready to release",
    "qué está pasando",
    "que esta pasando",
    "qu'est-ce qui se passe",
    "was ist los",
    "今何してる",
    "现在在做什么",
)
_AGENT_OPS_STATUS_FAST_PATH_COMPACT_PHRASES = (
    "무슨일이야",
    "무슨일있었어",
    "무슨일이노",
    "뭔일임",
    "뭐해",
    "뭐함",
    "지금뭐함",
    "뭐하고있어",
    "뭐하는중이야",
    "요즘뭐하는중",
    "지금뭐해",
    "지금뭐하는중이야",
    "지금뭐하고있어",
    "작업상황브리핑해줘",
    "작업상황보고해줘",
    "작업상황알려줘",
    "현재작업상황브리핑해줘",
    "현재작업상황보고해줘",
    "현재작업상황알려줘",
    "진행상황알려줘",
    "진행중인거뭐야",
    "지금진행중인작업알려줘",
    "지금진행중인작업뭐야",
    "현재상태알려줘",
    "현재상태브리핑해줘",
    "현재작업뭐야",
    "이번작업끝났는지확인해줘",
    "이번작업끝났어",
    "이번작업완료됐어",
    "현재세션상태",
    "세션상태보여줘",
    "pr상태알려줘",
    "현재pr상태",
    "현재pr리뷰통과했어",
    "현재pr리뷰상태",
    "pr머지됐는지확인해줘",
    "pr머지됐어",
    "pr머지되었어",
    "ci통과했어",
    "ci통과했는지확인해줘",
    "ci상태알려줘",
    "기능배포준비됐어",
    "이기능배포준비됐어",
    "기능배포준비됐는지확인해줘",
    "이기능배포준비됐는지확인해줘",
    "배포준비됐어",
    "배포준비됐는지확인해줘",
    "릴리즈준비됐어",
    "pr진행상황",
    "pr어디까지됐어",
    "내가뭘하고있었는지알려줘",
    "뭘하고있었는지알려줘",
    "현재진행상황",
    "지금상황어때",
    "어디까지했노",
    "어디까지됐노",
    "어디까지됐어",
    "어디까지됨",
    "상단바hud다시켜고싶어",
    "상단바hud다시키고싶어",
    "상단바omh아이콘안보여",
    "상단바아이콘안보여",
    "메뉴바모니터다시켜줘",
    "메뉴바모니터다시키고싶어",
    "메뉴바모니터링다시띄워줘",
    "메뉴바다시켜줘",
    "메뉴바다시키고싶어",
)
_DIRECT_ANSWER_KOREAN_CONCEPT_MARKERS = (
    "뭐야",
    "무엇",
    "무슨 뜻",
    "뜻이 뭐",
)
_DIRECT_ANSWER_KOREAN_EXPLAIN_MARKERS = (
    "설명해",
    "설명해줘",
    "설명해 줘",
)
_DIRECT_ANSWER_CONCEPT_KEYWORDS = (
    "agent",
    "api",
    "error",
    "handoff",
    "image summary",
    "llm",
    "loop",
    "mcp",
    "memory leak",
    "oauth",
    "paper abstract",
    "pattern",
    "python",
    "release note",
    "research brief",
    "source control",
    "stack trace",
    "strategy",
    "triage",
    "venv",
    "virtualenv",
    "virtual environment",
    "workflow",
)
_DIRECT_ANSWER_ACKNOWLEDGEMENTS = (
    "thanks",
    "thank you",
    "thx",
    "ok",
    "okay",
    "got it",
    "gracias",
    "merci",
    "danke",
    "ありがとう",
    "谢谢",
    "謝謝",
    "धन्यवाद",
    "शुक्रिया",
    "고마워",
    "감사합니다",
    "감사",
    "ㅇㅋ",
    "오케이",
    "좋아",
)
_DIRECT_ANSWER_CONTEXT_QUESTIONS = (
    "what happened?",
    "what happened",
    "what should i do next?",
    "what should i do next",
    "what did i just ask?",
    "what did i just ask",
    "how should i proceed?",
    "how should i proceed",
    "무슨 일이야?",
    "무슨 일이야",
    "다음은 뭐야?",
    "다음은 뭐야",
    "내가 방금 뭐라고 했지?",
    "내가 방금 뭐라고 했지",
    "어떻게 해야 해?",
    "어떻게 해야 해",
)
_DIRECT_ANSWER_ERROR_HELP_STARTERS = (
    "command not found",
    "comando no encontrado",
    "commande introuvable",
    "befehl nicht gefunden",
    "permission denied",
    "modulenotfounderror",
    "module not found",
    "look at this log",
    "explain this log",
    "explain this stack trace",
    "please explain this stack trace",
    "why is this failing",
    "コマンドが見つかりません",
    "找不到命令",
)
_DIRECT_ANSWER_KOREAN_ERROR_HELP_SUBJECTS = (
    "이 오류",
    "이 에러",
    "이 로그",
    "이 스택트레이스",
)
_DIRECT_ANSWER_KOREAN_ERROR_HELP_ACTIONS = (
    "왜",
    "해결",
    "방법",
    "알려줘",
    "봐줘",
    "설명",
    "뭐임",
    "뭔데",
    "무슨",
    "뜻",
)
_DIRECT_ANSWER_ERROR_HELP_HARD_BLOCKERS = (
    "pr",
    "issue",
    "github",
    "ci",
    "repo",
    "repository",
    "codebase",
    "readme",
    "file",
    "files",
    "deploy",
    "release",
    "workflow",
    "workflows",
    "skill",
    "skills",
    "paper",
    "pdf",
    "image",
    "poster",
    "이슈",
    "레포",
    "저장소",
    "리드미",
    "파일",
    "배포",
    "릴리즈",
    "워크플로",
    "스킬",
    "논문",
    "이미지",
)
_DIRECT_ANSWER_CONCEPT_HARD_BLOCKERS = (
    "omh",
    "oh-my-hermes",
    "oh my hermes",
    "hermes",
    "codex",
    "claude",
    "repo",
    "repository",
    "codebase",
    "readme",
    "file",
    "files",
    "docs/",
    "src/",
    "tests/",
    "pr",
    "issue",
    "status",
    "current",
    "going on",
    "working on",
    "poster",
    "paper",
    "arxiv",
    "doi",
    "link",
    "summary card",
    "as image",
    "as an image",
    "into image",
    "into an image",
    "image card",
    "visual card",
    "pdf",
    "ppt",
    "implement",
    "build",
    "fix",
    "add",
    "create",
    "generate",
    "review",
    "deploy",
    "this paper",
    "this pdf",
    "this code",
    "attached paper",
    "attached pdf",
    "論文",
    "论文",
    "논문",
    "이 논문",
    "이 pdf",
    "이 코드",
    "첨부",
    "상태",
    "진행",
    "작업",
    "이슈",
    "레포",
    "저장소",
    "파일",
    "리드미",
    "이미지로",
    "사진으로",
    "카드로",
    "시각화해",
    "시각화해서",
    "헤르메스",
)
_DIRECT_ANSWER_BLOCKED_TERM_CONCEPTS = (
    "repo",
    "repository",
    "git repo",
    "git repository",
    "github repo",
    "github repository",
    "pr",
    "pull request",
    "github pr",
    "github pull request",
    "issue",
    "github issue",
)
_DIRECT_ANSWER_GENERIC_CONCEPT_MAX_WORDS = 8
_DIRECT_ANSWER_GENERIC_KOREAN_CONCEPT_MAX_CHARS = 48
_DIRECT_ANSWER_KEYWORDS = (
    "python",
    "list comprehension",
    "path",
    "zsh",
    "bash",
    "shell",
    "stack trace",
    "error",
    "means",
    "mean",
    "concept",
)
_DIRECT_ANSWER_SETUP_KEYWORDS = (
    "virtualenv",
    "virtual env",
    "virtual environment",
    "venv",
    "python environment",
    "pip install",
    "pipx",
    "path in zsh",
    "path in bash",
    "shell profile",
)
_DIRECT_ANSWER_HARD_BLOCKERS = (
    "omh",
    "oh-my-hermes",
    "oh my hermes",
    "hermes",
    "workflow",
    "workflows",
    "skill",
    "skills",
    "codex",
    "claude",
    "pr",
    "issue",
    "repo",
    "repository",
    "codebase",
    "research",
    "paper",
    "arxiv",
    "doi",
    "link",
    "pdf",
    "image",
    "poster",
    "summary card",
)
_DIRECT_ANSWER_TEXT_TRANSFORM_STARTERS = (
    "summarize this",
    "summarise this",
    "summarize this paragraph",
    "summarise this paragraph",
    "summarize the paragraph",
    "summarise the paragraph",
    "translate this",
    "traduce esto",
    "traduis ceci",
    "übersetze das",
    "uebersetze das",
    "translate this paragraph",
    "rewrite this paragraph",
    "rephrase this paragraph",
    "summarize this sentence",
    "summarise this sentence",
    "translate this sentence",
    "rewrite this",
    "rewrite this sentence",
    "rephrase this",
    "rephrase this sentence",
    "proofread this",
    "fix grammar in this",
    "make this more natural",
    "resume esto",
    "résume ceci",
    "fass das zusammen",
    "これを英語に翻訳して",
    "これを要約して",
    "把这句话翻译",
    "总结一下",
    "इसका सारांश",
    "इसे सारांश",
    "इसे अंग्रेज़ी में अनुवाद",
    "इसे अंग्रेजी में अनुवाद",
    "इसे हिंदी में अनुवाद",
)
_DIRECT_ANSWER_KOREAN_TEXT_TRANSFORM_SUBJECTS = (
    "이 문장",
    "이 문단",
    "이 글",
    "이 텍스트",
    "아래 문장",
    "아래 문단",
    "아래 글",
    "아래 텍스트",
)
_DIRECT_ANSWER_KOREAN_TEXT_TRANSFORM_ACTIONS = (
    "번역",
    "요약",
    "고쳐",
    "고쳐줘",
    "다듬",
    "자연스럽",
    "맞춤법",
    "문법",
    "교정",
)
_DIRECT_ANSWER_TEXT_TRANSFORM_HARD_BLOCKERS = (
    "omh",
    "oh-my-hermes",
    "oh my hermes",
    "hermes",
    "workflow",
    "workflows",
    "skill",
    "skills",
    "codex",
    "claude",
    "pr",
    "issue",
    "repo",
    "repository",
    "codebase",
    "readme",
    "file",
    "files",
    "document",
    "doc",
    "docx",
    "spreadsheet",
    "excel",
    "xlsx",
    "csv",
    "attachment",
    "docs/",
    "src/",
    "tests/",
    "research",
    "paper",
    "arxiv",
    "doi",
    "link",
    "pdf",
    "image",
    "poster",
    "summary card",
    "visual card",
    "meeting",
    "meeting notes",
    "transcript",
    "release",
    "이슈",
    "레포",
    "저장소",
    "리드미",
    "파일",
    "자료",
    "논문",
    "링크",
    "이미지",
    "사진",
    "카드",
    "회의",
    "회의록",
    "릴리즈",
    "헤르메스",
    "워크플로",
    "스킬",
)
_DIRECT_ANSWER_BLOCKERS = (
    "omh",
    "oh-my-hermes",
    "oh my hermes",
    "hermes",
    "workflow",
    "workflows",
    "skill",
    "skills",
    "codex",
    "claude",
    "pr",
    "issue",
    "repo",
    "repository",
    "codebase",
    "implement",
    "fix",
    "build",
    "create",
    "generate",
    "research",
    "paper",
    "arxiv",
    "doi",
    "link",
    "pdf",
    "image",
    "poster",
    "summary card",
    "회의",
    "요약",
    "논문",
    "링크",
    "이미지",
    "기능",
    "스킬",
    "워크플로",
    "헤르메스",
)


@dataclass(frozen=True)
class _SpecificCapabilityPhrase:
    skill: str
    phrase: str
    pattern: re.Pattern[str]


@dataclass(frozen=True)
class ChatRouteDecision:
    schema_version: int
    source: str
    action: str
    selected_skill: str
    selected_harness: str
    candidate_skill: str
    candidate_harness: str
    confidence: str
    score: int
    threshold: str
    explicit: bool
    ambiguous: bool
    reason: str
    clarification: str
    routing_prompt: str
    task_card: dict[str, object] | None
    workflow_route_plan: dict[str, object] | None
    learning_candidate_card: dict[str, object] | None
    recommendations: tuple[dict[str, object], ...]
    route_next_action: str = ""
    ambiguity_kind: str = ""
    # Which script the request arrived in, and whether the trigger tables carry
    # entries for it at all. Trigger coverage was previously an implicit
    # Latin/Hangul accident; naming it here keeps a zero score on a Japanese or
    # Hindi request readable as missing coverage instead of missing intent.
    input_language: dict[str, object] | None = None
    # Set when a retired ULW engine cue resolved to its `ulw-work` capability
    # (#954 stage 5): the machine-readable alias diagnostics, including the
    # user's original invocation and the one-line capability reason the status
    # card shows.
    alias_resolution: dict[str, str] | None = None
    # The stable code for `reason` (`REASON_CODE_*`), set only where a consumer
    # branches on the kind of fallback; "" leaves the key out of the payload.
    reason_code: str = ""

    def to_dict(self) -> dict[str, object]:
        payload = {
            "schema_version": self.schema_version,
            "source": self.source,
            "action": self.action,
            "selected_skill": self.selected_skill,
            "selected_harness": self.selected_harness,
            "candidate_skill": self.candidate_skill,
            "candidate_harness": self.candidate_harness,
            "confidence": self.confidence,
            "score": self.score,
            "threshold": self.threshold,
            "explicit": self.explicit,
            "ambiguous": self.ambiguous,
            "reason": self.reason,
            "clarification": self.clarification,
            "routing_prompt": self.routing_prompt,
            "task_card": dict(self.task_card) if self.task_card else None,
            "workflow_route_plan": self.workflow_route_plan,
            "learning_candidate_card": (
                dict(self.learning_candidate_card) if self.learning_candidate_card else None
            ),
            "recommendations": [dict(recommendation) for recommendation in self.recommendations],
        }
        if self.route_next_action:
            payload["route_next_action"] = self.route_next_action
        if self.input_language:
            payload["input_language"] = dict(self.input_language)
        if self.alias_resolution:
            payload["alias_resolution"] = dict(self.alias_resolution)
        if self.ambiguity_kind:
            payload["ambiguity_kind"] = self.ambiguity_kind
        if self.reason_code:
            payload["reason_code"] = self.reason_code
        return payload


@dataclass(frozen=True)
class _CatalogFastPathResult:
    decision: ChatRouteDecision | None
    catalog_question: bool


def route_chat_message(
    message: str,
    *,
    source: str = "generic",
    limit: int = 3,
    min_confidence: str = "high",
    skill_policy: dict[str, object] | None = None,
    active_design_direction_iteration: Mapping[str, object] | None = None,
    disabled_skills: Mapping[str, str] | None = None,
) -> dict[str, object]:
    message = message.strip()
    if not message:
        raise ValueError("chat route requires a message")
    if source not in CHAT_SOURCES:
        raise ValueError(f"unsupported chat source: {source}")
    if limit < 1:
        raise ValueError("chat route --limit must be at least 1")
    if min_confidence not in CONFIDENCE_LEVELS:
        raise ValueError(f"unsupported chat route confidence threshold: {min_confidence}")

    return _enriched_route(
        message,
        source,
        limit,
        min_confidence,
        skill_policy=skill_policy,
        active_design_direction_iteration=active_design_direction_iteration,
        disabled_skills=disabled_skills,
    )


def capability_family_verdict(
    message: str, disabled_skills: Mapping[str, str], *, source: str = "generic"
) -> dict[str, object]:
    """What the chat route does about a turned-off family for `message`, or `{}`.

    `{"verdict": "off", ...record}` when the route answers that the family is
    off, `{"verdict": "note", ...record}` when it asks an open question noting
    it, `{}` when no turned-off skill was the route's pick. The per-turn hint
    asks this rather than judging on its own, so the turn and `omh_interact`
    reach one verdict, from one router pass.

    `source` is the chat source to route as. The hook passes the person's own
    words (`request_message`, gateway material already stripped), on which
    every source routes alike; a caller passing a raw gateway turn should
    name its real source, since a messaging source strips that material first.
    """
    if not disabled_skills or not message.strip():
        return {}
    route = route_chat_message(message, source=source, disabled_skills=disabled_skills)
    for verdict, key in (("off", CAPABILITY_OFF_KEY), ("note", CAPABILITY_NOTE_KEY)):
        record = route.get(key)
        if isinstance(record, dict):
            return {"verdict": verdict, **record}
    return {}


def user_trigger_pack_route_hint(message: str) -> dict[str, str]:
    """Return this router's own dispatch for a message only a user pack recognises.

    The hint rail has its own rule table, which covers some shipped cues.
    A language added through `<omh-home>/routing/trigger-packs/`
    upgraded scoring and left the hint silent, and one payload could report
    `no_hint` beside a high-confidence `route_decision` for the same text
    (#1535). The answer is not a second matcher inside the hint rail: this asks
    the router for the decision it already made and reports that, so the hint
    and `route_decision` cannot disagree about whether a message routes.

    `matched_phrase` is set only when the router's own selection is the skill
    the pack named. A pack phrase can sit in a message the router hands to a
    different owner -- the pack widened recognition without deciding anything --
    and reporting that phrase as the matched cue would state a cause the
    decision does not rest on.

    There is deliberately no `source` parameter. Nothing under `src/routing/`
    branches on the chat source, and neither `awareness_route_hint` nor
    `llm_hooks.pre_llm_call` carries one to pass, so a parameter no caller can
    fill would be a knob that silently answers for `generic` while the wrapper's
    `route_decision` was computed for the real source. If the source ever
    becomes decision-relevant, thread the real source through the rail rather
    than restoring a defaulted parameter here.

    Empty when no user pack phrase is present, or when the router does not
    dispatch. The shared bridge checks shipped packs separately.
    """
    skill, phrase = user_trigger_pack_phrase_match(message)
    if not skill:
        return {}
    decision = route_chat_message(message, limit=1)["route_decision"]
    if not isinstance(decision, dict) or str(decision.get("action") or "") != "dispatch":
        return {}
    selected = str(decision.get("selected_skill") or "")
    if not selected:
        return {}
    # The router's own selection, not the pack's skill: when a guard hands the
    # message to a different owner, the hint has to name the owner the user
    # will actually be routed to, and the pack phrase stops being the cue.
    return {"workflow": selected, "matched_phrase": phrase if selected == skill else ""}


def trigger_pack_route_hint(message: str) -> dict[str, str]:
    """Keep the user-pack bridge first, then fill silent hints from shipped packs (#3604)."""
    user_hint = user_trigger_pack_route_hint(message)
    if user_hint:
        return user_hint
    # Skip the router on ordinary turns. A phrase in the text alone cannot name
    # a workflow: the router may hold it back, ask, or select another owner.
    cues = shipped_trigger_pack_matches(message)
    if not cues:
        return {}
    route = route_chat_message(message, limit=1)
    decision = route["route_decision"]
    if decision.get("action") != "dispatch" or decision.get("confidence") != "high":
        return {}
    selected = decision.get("selected_skill")
    for recommendation in route["recommendations"]:
        if recommendation.get("skill") != selected:
            continue
        for marker in recommendation.get("matched", ()):
            if phrase := cues.get((selected, marker)):
                return {"workflow": selected, "matched_phrase": phrase, "origin": "shipped"}
    return {}


def _route_has_strong_blocked_owner(
    route: dict[str, object],
    blocked_skills: tuple[str, ...],
) -> bool:
    """Keep a blocked skill only when canonical router evidence independently owns it."""
    selected_skill = str(route.get("selected_skill") or "")
    if selected_skill not in blocked_skills:
        return False
    if route.get("explicit") is True:
        return True
    recommendations = route.get("recommendations")
    if not isinstance(recommendations, list):
        return False
    for recommendation in recommendations:
        if not isinstance(recommendation, dict) or recommendation.get("skill") != selected_skill:
            continue
        matched = recommendation.get("matched")
        if not isinstance(matched, list):
            return False
        return any(
            isinstance(marker, str)
            and (marker.startswith("domain:") or marker.startswith("operator_surface_fast_path:"))
            for marker in matched
        )
    return False


# The fixed text every routing prompt puts before the message it was built
# from (`_routing_prompt_template`).
_ROUTING_PROMPT_MESSAGE_LEAD = "\n\nUser message:\n"


def _render_routing_prompt_from_turn(route: dict[str, object], request: str, turn: str) -> None:
    """Put the whole turn where the routing prompt was rendered with the person's words.

    Only a prompt in the template's own shape is touched: one that ends with
    the template's lead and `request`. A prompt built without the message
    stays as it is.
    """
    prompt = route.get("routing_prompt")
    if request == turn or not isinstance(prompt, str) or not prompt.endswith(_ROUTING_PROMPT_MESSAGE_LEAD + request):
        return
    route["routing_prompt"] = prompt[: len(prompt) - len(request)] + turn


@routing_text_scope()
def _enriched_route(
    message: str,
    source: str,
    limit: int,
    min_confidence: str,
    *,
    skill_policy: dict[str, object] | None,
    active_design_direction_iteration: Mapping[str, object] | None = None,
    disabled_skills: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """The cached decision plus everything every consumer must see.

    Both public entries share the static route details, including the
    input language and candidate handoff. Resolve the active design context
    before any cache lookup, and apply current policy to a private copy
    afterwards so one profile's restrictions never become another's.

    Both decide on the person's own words (`person_request_text`): the
    trigger note, reply pointer, backfill and, from a messaging source, the
    sender prefix a gateway puts around them are Hermes' material, not the
    request. The raw turn is what they render: the routing prompt a bridge
    forwards to Hermes carries it whole, so the quote, an attachment's path
    and the backfill reach Hermes as context, and the route question's digest
    below is built from it.
    """
    request = person_request_text(message, messaging=source in MESSAGING_CHAT_SOURCES)
    route = _contextual_design_direction_iteration_route(
        request,
        source=source,
        min_confidence=min_confidence,
        context=active_design_direction_iteration,
    )
    if route:
        _add_route_details(route, request, message)
    else:
        route = _clone_jsonish(
            _route_chat_message_cached(request, source, limit, min_confidence, "" if message == request else message)
        )
    if disabled_skills:
        # Last, so a turned-off skill is taken out of every list built above
        # (`capability_off`); a home with nothing off never reaches it.
        route = route_without_disabled_skills(route, disabled_skills, message=message)
    return _apply_skill_governance(route, skill_policy)


def _add_route_details(route: dict[str, object], request: str, message: str) -> None:
    _render_routing_prompt_from_turn(route, request, message)
    # Attach the input script here rather than at each ChatRouteDecision site so
    # every route -- fast path, catalog path, and full scoring -- reports it.
    route["input_language"] = routing_input_language(request)
    matching_message = executable_routing_text(request)
    relevance = classify_clarification_relevance(matching_message)
    if (
        route.get("action") == "dispatch"
        and route.get("selected_skill") in relevance.blocked_skills
        and not _route_has_strong_blocked_owner(route, relevance.blocked_skills)
    ):
        route.update(
            {
                "action": "clarify",
                "selected_skill": _ROUTER_SKILL,
                "selected_harness": primary_harness_for_skill(_ROUTER_SKILL),
                "reason": "Unowned specialist vocabulary requires open clarification.",
            }
        )
    # An undecidable route carries only domain-relevant candidates forward for
    # model selection instead of naming a scorer collision.
    candidate_handoff = build_candidate_handoff(
        route, matching_message, relevance=relevance, shielded=matching_message != request
    )
    if candidate_handoff:
        route["candidate_handoff"] = candidate_handoff
        # Shortlist first: on a lexical shortlist the route's candidate is the
        # shortlist's first entry, so the one skill a clarify names is the one
        # the question offers first.
        lexical_rows = candidate_handoff.get("candidates")
        # A dag-ulw stop-or-run question keeps its own wording and candidate: an English one ("dag ulw cancel
        # order") gets a lexical shortlist like any English clarify, and the shortlist asks a different question.
        if (
            candidate_handoff.get("shortlist_source") == SHORTLIST_LEXICAL
            and not _is_heavy_lane_vagueness_reason(str(route.get("reason") or ""))
            and str(route.get("reason") or "") != DAG_ULW_CANCEL_OR_RUN_REASON
            and isinstance(lexical_rows, list)
            and lexical_rows
            and isinstance(lexical_rows[0], dict)
        ):
            first_skill = str(lexical_rows[0].get("skill") or "")
            # Big work by size keeps dag-ulw, which the shortlist ranks below ultrawork on the same words.
            if first_skill and not _keeps_dag_ulw_by_size(route, request):
                route["candidate_skill"] = first_skill
                route["candidate_harness"] = primary_harness_for_skill(first_skill)
            route["clarification"] = shortlist_clarification(
                [row for row in lexical_rows if isinstance(row, dict)]
            )
        # The same shortlist, typed as a question an answerer can answer
        # without reading this repo: one relative Choice over the candidates
        # plus one absolute yes/no per candidate. It is built from the handoff
        # rather than from the recommendations because the handoff is the
        # shortlist, and a second assembler here would give two lists that can
        # disagree. Decidable routes carry no question at all, which is what
        # keeps this key readable as "OMH could not decide this one".
        #
        # Through the shared helper, not by assembling the arguments here. The
        # offline corpus projects the same message, and an answer recorded on
        # one side is scored against the other, so the two have to produce
        # byte-identical inputs. Two call sites building them by hand is how
        # they drift, and the drift is silent: the digests stop matching and
        # every recorded answer lands as unmatched, which is the defect this
        # replaced. The helper hashes the RAW message through `message_digest`
        # rather than `matching_message`, because the value has to agree with
        # what every wrapper surface reports and `routing_record_payload`
        # reports the raw message's hash.
        #
        # Attached even when `route_question_decline_reason` would decline it.
        # Declining here would move the payload of most negative-control
        # cases, and the question's default mode, `shadow`, is defined as
        # today's payload byte for byte. The verdict is recorded beside the
        # route instead (`routing_record_payload`) so its rate is readable
        # before anything acts on it.
        route["route_question"] = build_route_question_for_candidate_handoff(
            candidate_handoff, message=message
        )
    if (
        candidate_handoff
        and relevance.applies
        and route.get("action") in {"clarify", "fallback"}
    ):
        candidate_rows = candidate_handoff.get("candidates")
        candidates = (
            [candidate for candidate in candidate_rows if isinstance(candidate, dict)]
            if isinstance(candidate_rows, list)
            else []
        )
        route["recommendations"] = [dict(candidate) for candidate in candidates]
        if candidates:
            # A request read as big work by size keeps dag-ulw as the skill it asks about: the shortlist ranks
            # ultrawork first on the same words (`dag_ulw_cues.big_work_for_dag_ulw`).
            candidate_skill = (
                DAG_ULW if _keeps_dag_ulw_by_size(route, request) else str(candidates[0].get("skill") or "")
            )
            route["candidate_skill"] = candidate_skill
            route["candidate_harness"] = primary_harness_for_skill(candidate_skill)
            route["clarification"] = f"Ask whether to use `{candidate_skill}` for the requested outcome."
            route["routing_prompt"] = (
                "Use the `oh-my-hermes` router before dispatching to the relevant candidate.\n\n"
                f"Routing reason: {route.get('reason', '')}"
            )
        else:
            route["candidate_skill"] = ""
            route["candidate_harness"] = ""
            route["clarification"] = (
                "Ask what outcome the user wants, or present the workflow picker without naming a skill."
            )
            route["routing_prompt"] = (
                "Use the `oh-my-hermes` router and ask one open clarification question without naming a skill.\n\n"
                f"Routing reason: {route.get('reason', '')}"
            )
    route["route_decision"] = build_route_decision_contract(route)


def route_question_decline_reason(route: Mapping[str, object], message: str) -> str:
    """Why a route's question has nothing to decide, or "" when it does.

    Answered from what OMH already holds and nothing else: the question block
    the route carries and the message's own shape. "" also covers a route that
    carries no question at all -- there is nothing to decline.

    The checks, in order:

    - `acknowledgement`: the direct-answer lane's own conversational-turn
      classifier says the message is a thank-you or an okay. Its answer is
      always "no workflow", and asking costs an answerer a turn to say so.
    - `one_word_reply`: the whole message is one word, and that word is an
      approval from the engine-entry approval vocabulary (`lgtm`, `승인`,
      ...) or an English reply (`yes`, `nope`, `cool`, ...). A one-word *request* -- `refactor`, `deploy`, `debug` -- routes to
      several candidates and is exactly the question the surface exists to
      ask, so length alone never declines. Because the word has to be a
      listed reply, no script needs excluding: a whole Japanese sentence
      is one whitespace "word", but it is not an entry in that list.
    - `no_candidate`: the Choice offers only `none`.
    - `single_candidate`: the Choice offers one workflow and `none`.
    """
    question = route.get("route_question")
    if not isinstance(question, Mapping):
        return ""
    executable = executable_routing_text(
        person_request_text(message, messaging=str(route.get("source") or "") in MESSAGING_CHAT_SOURCES)
    )
    lowered = executable.strip().lower()
    if lowered and _is_plain_conversational_turn(_strip_direct_answer_soft_prefix(lowered)):
        return DECLINE_ACKNOWLEDGEMENT
    if len(normalized_phrase(executable).split()) == 1 and (
        _message_approves(executable) or _is_one_word_english_reply(executable)
    ):
        return DECLINE_ONE_WORD_REPLY
    candidate_count = route_question_candidate_count(question)
    if candidate_count == 0:
        return DECLINE_NO_CANDIDATE
    if candidate_count == 1:
        return DECLINE_SINGLE_CANDIDATE
    return ""


def _contextual_design_direction_iteration_route(
    message: str,
    *,
    source: str,
    min_confidence: str,
    context: Mapping[str, object] | None,
) -> dict[str, object] | None:
    if not isinstance(context, Mapping):
        return None
    iteration_id = str(context.get("iteration_id") or "")
    revision_digest = str(context.get("revision_digest") or "")
    normalized = normalized_phrase(executable_routing_text(message))
    tokens = routing_tokens(normalized)
    if (
        not re.fullmatch(r"design-direction-iteration-[a-z0-9-]{1,128}", iteration_id)
        or not re.fullmatch(r"[0-9a-f]{64}", revision_digest)
        or not ("revise" in tokens or contains_cue_phrase(normalized, ("another feedback round",)))
        or not contains_cue_phrase(normalized, ("direction", "directions", "design direction"))
        or not contains_cue_phrase(normalized, ("feedback", "notes", "comment"))
    ):
        return None
    definition = _skill_definition_by_name("design-quality-gate")
    reason = "Trusted active design iteration context binds this feedback to the rendered current revision."
    recommendation = recommendation_for_definition(
        definition,
        message,
        matched=("context:design_direction_iteration", "cue:revision_feedback"),
        score=12,
        why=reason,
    )
    return {
        **ChatRouteDecision(
            schema_version=1,
            source=source,
            action="dispatch",
            selected_skill=definition.name,
            selected_harness=primary_harness_for_skill(definition.name),
            candidate_skill=definition.name,
            candidate_harness=primary_harness_for_skill(definition.name),
            confidence="high",
            score=12,
            threshold=min_confidence,
            explicit=False,
            ambiguous=False,
            reason=reason,
            clarification="",
            routing_prompt=_routing_prompt("dispatch", definition.name, definition.name, reason, message),
            task_card=None,
            workflow_route_plan=None,
            learning_candidate_card=None,
            recommendations=(recommendation,),
            route_next_action="revise_design_direction_iteration",
        ).to_dict(),
        "design_direction_iteration": {
            "iteration_id": iteration_id,
            "revision_digest": revision_digest,
        },
    }


def public_chat_route_payload(
    message: str,
    *,
    source: str = "generic",
    limit: int = 3,
    min_confidence: str = "high",
    include_message: bool = False,
    skill_policy: dict[str, object] | None = None,
    active_design_direction_iteration: Mapping[str, object] | None = None,
    disabled_skills: Mapping[str, str] | None = None,
) -> dict[str, object]:
    message = message.strip()
    if not message:
        raise ValueError("chat route requires a message")
    if source not in CHAT_SOURCES:
        raise ValueError(f"unsupported chat source: {source}")
    if limit < 1:
        raise ValueError("chat route --limit must be at least 1")
    if min_confidence not in CONFIDENCE_LEVELS:
        raise ValueError(f"unsupported chat route confidence threshold: {min_confidence}")
    if skill_policy is not None or active_design_direction_iteration is not None or disabled_skills:
        return public_route_payload(
            route_chat_message(
                message,
                source=source,
                limit=limit,
                min_confidence=min_confidence,
                skill_policy=skill_policy,
                active_design_direction_iteration=active_design_direction_iteration,
                disabled_skills=disabled_skills,
            ),
            include_message=include_message,
        )
    return _copy_public_route_payload(
        _public_chat_route_payload_cached(
            message,
            source,
            limit,
            min_confidence,
            include_message,
        )
    )


def recommend_route_summary(message: str, *, disabled_skills: Mapping[str, str] | None = None) -> dict[str, object]:
    """The chat route's verdict for `message`, as the recommend surfaces show it.

    `omh recommend`, the `omh_recommend` plugin tool, and the MCP bridge rank
    with `recommend_skills`; this is the decision chat dispatch makes on top of
    that ranking, so a reader of either surface sees the same answer. A home's
    turned-off families (`disabled_skills`) are taken out the way chat takes
    them out, and a request for one carries the `capability_family_off` record.
    """
    route = public_chat_route_payload(message, disabled_skills=disabled_skills)
    summary = {key: route[key] for key in ("action", "selected_skill", "candidate_skill", "confidence")}
    if CAPABILITY_OFF_KEY in route:
        summary[CAPABILITY_OFF_KEY] = route[CAPABILITY_OFF_KEY]
    return summary


def _names_skill_display_label(message: str, skill: str) -> bool:
    """The message names `skill` by its rendered label (`ulw-context`, `omh-code-review`)."""
    if not skill:
        return False
    lowered = message.casefold()
    return any(
        canonical == skill and contains_cue_phrase(lowered, (display,))
        for display, canonical in _canonical_skill_by_display_name().items()
    )


@lru_cache(maxsize=1)
def _canonical_skill_by_display_name() -> dict[str, str]:
    """Map every rendered `omh-`/`ulw-` label back to the catalog name that owns routing.

    Historical labels earlier releases rendered (`omh-ultragoal`,
    `ulw-ultrawork`) resolve too: stale agents, memories, and docs still echo
    them, and a silent miss on a rename is how one workflow ends up addressed
    by three names. Current labels always win a collision.
    """
    mapping = {omh_skill_display_name(definition.name): definition.name for definition in routable_definitions()}
    for definition in routable_definitions():
        for alias in historical_skill_display_names(definition.name):
            mapping.setdefault(alias, definition.name)
    return mapping


@lru_cache(maxsize=1)
def _ulw_label_suffixes() -> frozenset[str]:
    """The second word of every `ulw-` label the catalog renders.

    Derived, not listed, so a new `ulw-` skill joins without a second edit.
    """
    return frozenset(
        label.split("-", 1)[1]
        for label in _canonical_skill_by_display_name()
        if label.startswith("ulw-") and "-" in label
    )


def _joined_ulw_invocation(routing_message: str) -> str:
    """`ulw plan` means `ulw-plan`, the same invocation written with a space.

    `docs/INSTALLATION.md` tells users to type `ulw work …`, and only the
    hyphenated spelling routed: `ulw` on its own is an `ultrawork` trigger, so
    it took the whole request at score 12 and the second word was never read.
    `ulw plan` reached `ultrawork` and `ulw qa` did too, which is the opposite
    of what the reader asked for and silent about it.

    Only suffixes the catalog actually renders are joined, so `ulw something`
    keeps whatever it matched before and `ulw` alone still means `ultrawork`.
    """
    suffixes = _ulw_label_suffixes()
    if not suffixes:
        return routing_message
    pattern = rf"\bulw[ \t]+({'|'.join(sorted(map(re.escape, suffixes), key=len, reverse=True))})\b"
    return re.sub(pattern, r"ulw-\1", routing_message, flags=re.IGNORECASE)


_GOAL_LOOP_DISPLAY_FOLD = {"ulw-loop": "loop engineering", "omh-loop": "loop engineering"}


def _with_canonical_display_names(routing_message: str) -> str:
    """Accept the `omh-` labels wrapper bodies render as input to routing matching.

    Chat bodies show `omh-visual-qa` so they match the host's own status line, and
    users type that straight back. Rewriting it here keeps scoring on one vocabulary
    instead of letting the extra `omh` token pull the request toward the router
    skill. Names the catalog does not own are left alone.
    """
    # A sigil's name in any case, as Hermes matches it ("/ULW-LOOP stop the loop").
    sigil = re.match(r"\s*(?:\$|\./|/|@)\S+", routing_message)
    if sigil:
        routing_message = sigil.group(0).lower() + routing_message[sigil.end() :]
    if _explicit_skill_candidate_is_negated(routing_message, "omh-docs", "product-docs") or (
        contains_cue_phrase(routing_message, ("omh-docs",)) and not is_omh_docs_question(routing_message)
    ):
        routing_message = canonical_display_mentions(routing_message, {"omh-docs": ""})
    # Join the spaced form first: the mapping below is keyed on the rendered
    # labels, which are hyphenated.
    routing_message = _joined_ulw_invocation(routing_message)
    canonical = canonical_display_mentions(routing_message, _canonical_skill_by_display_name())
    # The fold must not turn OMH's goal loop into Hermes' timer: "every 2 hours
    # ulw-loop the flaky list" folded to "every 2 hours loop the flaky list"
    # would read as native `/loop` to every later reader of this text. There
    # the name folds to `loop engineering`, a phrase that names the goal loop. A sentence that already
    # invokes the skill ("ulw-loop: every 5 minutes check CI") keeps the
    # catalog key, which that invocation needs to resolve.
    if (
        loop_timer_verdict(routing_message) == LOOP_TIMER_GOAL
        and loop_timer_verdict(canonical) in LOOP_TIMERS_ANSWERED_DIRECTLY
        and explicit_skill_invocation(canonical) != "loop"
    ):
        canonical = canonical_display_mentions(
            routing_message, {**_canonical_skill_by_display_name(), **_GOAL_LOOP_DISPLAY_FOLD}
        )
    return canonical


def _repeat_mask(message: str, executable: str) -> Callable[[str], str]:
    """Reuse offsets when masking leaves a single verbatim request with whitespace around it.

    The digest protects the projection. Keep only positions and the mask's
    boundary whitespace, never the prompt. Re-lex more complex projections.
    """
    body = executable.strip()
    start = message.find(body)
    pad = len(executable) - len(body)
    if start < 0 or pad > 256:
        return executable_routing_text
    end = start + len(body)
    left = len(executable) - len(executable.lstrip())
    before, after = executable[:left], executable[left + len(body):]
    size = len(message)

    def project(text: str) -> str:
        return before + text[start:end] + after if len(text) == size else executable_routing_text(text)

    return project


def _repeat_route(message: str, route: dict[str, object]) -> Callable[[str], dict[str, object]] | None:
    """Keep only a bounded route template, without the raw or executable message.

    The router embeds the request in its prompt and can use the masked
    request in each recommendation. Reattach those exact strings from the
    next call. No magic placeholder can collide with user-provided content.
    """
    metadata = _clone_jsonish(route)
    executable = executable_routing_text(message)
    prompts = [(None, metadata, "routing_prompt")]
    prompts.extend(
        (index, row, "suggested_prompt")
        for index, row in enumerate(metadata.get("recommendations", ())) if isinstance(row, dict)
    )
    fields: list[tuple[int | None, str, bool]] = []
    for index, row, key in prompts:
        prompt = row.get(key)
        if not isinstance(prompt, str) or not prompt:
            continue
        if prompt.endswith(message):
            body = message
        elif executable and prompt.endswith(executable):
            body = executable
        elif len(prompt) > 2048:
            return None
        else:
            continue
        fields.append((index, key, body != message))
        row[key] = prompt[:-len(body)]
    encoded = json.dumps(metadata, ensure_ascii=False)
    if len(encoded) > 32768 or any(
        body and json.dumps(body, ensure_ascii=False)[1:-1] in encoded for body in (message, executable)
    ):
        return None

    project = _repeat_mask(message, executable) if any(item[2] for item in fields) else None

    def render(text: str) -> dict[str, object]:
        masked = project(text) if project is not None else ""
        result = _clone_jsonish(metadata)
        for index, key, use_masked in fields:
            target = result if index is None else result["recommendations"][index]
            target[key] += masked if use_masked else text
        return result

    return render


@message_cache(
    maxsize=8192, repeat=_repeat_route,
    text_size=lambda request, source, limit, min_confidence, turn="": max(len(request), len(turn)),
)
def _route_chat_message_cached(
    request: str, source: str, limit: int, min_confidence: str, turn: str = "",
) -> dict[str, object]:
    message = turn or request
    original = message.strip() if host_context_removed(message) else request
    route = _classify_route(request, source, limit, min_confidence, original)
    _add_route_details(route, request, message)
    return route


def _classify_route(
    message: str,
    source: str,
    limit: int,
    min_confidence: str,
    original: str = "",
) -> dict[str, object]:
    if host_command_turn(message):
        return _direct_answer_decision(
            message, source=source, min_confidence=min_confidence, reason_code=REASON_CODE_HOST_COMMAND_TURN
        ).to_dict()
    executable_message = executable_routing_text(message)
    routing_message = _with_canonical_display_names(scrub_diagnostic_status_text(executable_message))
    invocation = _invocation_as_written(scrub_diagnostic_status_text(executable_message), routing_message)
    if not routing_message.strip():
        return _direct_answer_decision(message, source=source, min_confidence=min_confidence).to_dict()
    # A complaint or a question that opens with a skill's bare name ("ultrawork broke my build", "code-review 결과가
    # 이상해", "ralph broke my build", "ultrawork 이거 어떻게 써") is about that skill, not a request to run it. It is
    # answered, as a question about dag-ulw is, before a fast path or the scorer reads the name as the skill's own
    # phrase. The route hint reads the same functions (`awareness._opens_with_a_report_on_a_name`).
    answered_skill = bare_name_reports_or_asks(invocation.strip(), _names_a_message_may_open_with())
    if answered_skill and _invoked_status_word(invocation, answered_skill):
        # A status word after a sigil ("/ulw-loop 상태 보여줘"): how the work stands, the status card's to show.
        return _omh_status_decision(message, source=source, min_confidence=min_confidence).to_dict()
    if answered_skill or reports_or_asks_after_the_name(routing_message):
        return _direct_answer_decision(message, source=source, min_confidence=min_confidence).to_dict()
    # The same text and the same function the route hint reads, so the two
    # surfaces reach one verdict on a loop beside a timer. A skill the person
    # invoked by name still gets the turn: "loop every 5 minutes and check CI,
    # use ulw-plan" is a request for that skill. A loop whose prompt spends the
    # person's money ("loop every hour and buy the tickets for me with my card
    # if they drop under $50") is the spend gate's: `spend_signals` admits the
    # loop's prompt as a request, read on the same text as the verdict.
    loop_timer = loop_timer_verdict(executable_message)
    if loop_timer in LOOP_TIMERS_ANSWERED_DIRECTLY and explicit_skill_invocation(routing_message) in (None, "loop"):
        if spend_request_clause(executable_message, SPEND_GATE_PHRASES):
            return _spending_loop_decision(message, source=source, min_confidence=min_confidence).to_dict()
        if loop_timer != LOOP_TIMER_NATIVE:
            reason_code = REASON_CODE_LOOP_CONSTRUCT
        elif typed_loop_sets_goal(executable_message):
            reason_code = REASON_CODE_TYPED_LOOP_GOAL
        else:
            reason_code = REASON_CODE_NATIVE_LOOP_CADENCE
        return _direct_answer_decision(
            message, source=source, min_confidence=min_confidence, reason_code=reason_code
        ).to_dict()
    # Built once: the fast paths and the scorer below read its stages instead
    # of each re-deriving the prep chain from `routing_message`.
    query = RoutingQuery.from_message(
        routing_message, shielded=executable_message != message, original=original or message
    )
    # Positive evidence of work over many targets dispatches dag-ulw before any lane's fast path reads one of its
    # words ("upstream", "pytest", "stale"), so the route hint, which starts dag-ulw on the same reading, never
    # starts a run the router did not dispatch. A request that invokes a skill or the loop is that skill's ("use
    # git-workflow: 열린 PR들 전부 리베이스해줘", "omh loop …").
    # A backlog of separate code changes handed over as a list (`lists_several_code_changes`: four or more items, a
    # request to make them all) is made in this session (`CODE_BACKLOG_REASON`), read before a lane's word in one item
    # ("stock", "pipeline", "crash") can claim the whole list. A skill or the loop invoked by name keeps it.
    explicit_skill = explicit_skill_invocation(routing_message, query=query)
    if (
        explicit_skill is None
        and not explicit_loop_invocation_signal(routing_message)
        and lists_several_code_changes(routing_message, reference_regions(message).links)
    ):
        return _direct_answer_decision(
            message, source=source, min_confidence=min_confidence, reason_code=REASON_CODE_CODE_BACKLOG
        ).to_dict()
    if (
        dispatches_dag_ulw(routing_message, reference_regions(message).links)
        and explicit_skill in (None, DAG_ULW)
        and not explicit_loop_invocation_signal(routing_message)
    ):
        return _dag_ulw_by_evidence_decision(
            message, routing_message=routing_message, source=source, min_confidence=min_confidence
        ).to_dict()
    trivial_decision = _trivial_message_fast_path_decision(
        routing_message,
        query=query,
        source=source,
        min_confidence=min_confidence,
    )
    if trivial_decision is not None:
        decision = trivial_decision.to_dict()
        decision["routing_prompt"] = _routing_prompt(
            trivial_decision.action, trivial_decision.selected_skill,
            trivial_decision.candidate_skill, trivial_decision.reason, message,
            reason_code=trivial_decision.reason_code,
        )
        return decision
    fast_omh_help_decision = _omh_help_fast_path_decision(
        message,
        routing_message=routing_message,
        query=query,
        source=source,
        min_confidence=min_confidence,
    )
    if fast_omh_help_decision is not None:
        return fast_omh_help_decision.to_dict()
    # Sits above the bounded-direct-task path on purpose: its terms already
    # include "change a setting"/"설정 하나만", which would deflect a capability
    # toggle into a direct answer instead of the policy that applies it.
    fast_capability_toggle_decision = _capability_toggle_fast_path_decision(
        message,
        routing_message=routing_message,
        query=query,
        source=source,
        min_confidence=min_confidence,
    )
    if fast_capability_toggle_decision is not None:
        return fast_capability_toggle_decision.to_dict()
    fast_maintenance_task_decision = _maintenance_task_fast_path_decision(
        message,
        routing_message=routing_message,
        source=source,
        min_confidence=min_confidence,
    )
    if fast_maintenance_task_decision is not None:
        return fast_maintenance_task_decision.to_dict()
    if not _is_specific_capability_question_shape(routing_message):
        for early_operator_skill in ("skill-scout", "skill-health"):
            fast_operator_decision = _operator_surface_fast_path_decision(
                message,
                routing_message=routing_message,
                query=query,
                source=source,
                min_confidence=min_confidence,
                allow_explicit_skill=True,
                only_skill=early_operator_skill,
            )
            if fast_operator_decision is not None:
                return fast_operator_decision.to_dict()
    bounded_direct_decision = _bounded_direct_task_fast_path_decision(
        message,
        routing_message=routing_message,
        query=query,
        source=source,
        min_confidence=min_confidence,
    )
    if bounded_direct_decision is not None:
        return bounded_direct_decision.to_dict()
    # Retired ULW engine cues (#954 stage 5): exact legacy invocations resolve
    # to `ulw-work`'s matching capability, and the Codex-named cluster diverts
    # to owner selection (Q9). Below the bounded-direct guard on purpose: a
    # bounded task named with a retired engine still de-escalates instead of
    # following the alias.
    fast_ulw_owner_choice_decision = _ulw_owner_choice_fast_path_decision(
        message,
        routing_message=routing_message,
        source=source,
        min_confidence=min_confidence,
    )
    if fast_ulw_owner_choice_decision is not None:
        return fast_ulw_owner_choice_decision.to_dict()
    if classify_workflow_intent(message).intent_class not in {
        "meta_discussion",
        "feedback_signal",
    }:
        fast_ulw_alias_decision = _ulw_alias_fast_path_decision(
            message,
            routing_message=routing_message,
            source=source,
            min_confidence=min_confidence,
        )
        if fast_ulw_alias_decision is not None:
            return fast_ulw_alias_decision.to_dict()
    fast_explicit_skill_decision = _explicit_skill_fast_path_decision(
        message,
        routing_message=routing_message,
        query=query,
        source=source,
        min_confidence=min_confidence,
    )
    if fast_explicit_skill_decision is not None:
        return fast_explicit_skill_decision.to_dict()
    specialist_domain_signal = specialist_domain_route_signal(routing_message)
    compound_domain_signals = tuple(
        signal
        for signal in distinct_complete_domain_signals(routing_message)
        if signal.skill not in excluded_specialist_domain_skills(routing_message)
    )
    if len(compound_domain_signals) == 1:
        specialist_domain_signal = compound_domain_signals[0]
    specialist_operator_override = specialist_domain_operator_override(
        routing_message,
        specialist_domain_signal,
    )
    fast_workflow_learning_decision = _workflow_learning_feedback_fast_path_decision(
        message,
        routing_message=routing_message,
        source=source,
        min_confidence=min_confidence,
    )
    if fast_workflow_learning_decision is not None:
        return fast_workflow_learning_decision.to_dict()
    fast_meta_router_decision = _meta_router_fast_path_decision(
        message,
        routing_message=routing_message,
        source=source,
        min_confidence=min_confidence,
    )
    if fast_meta_router_decision is not None:
        return fast_meta_router_decision.to_dict()
    fast_catalog_decision = _catalog_fast_path_decision(
        message,
        routing_message=routing_message,
        source=source,
        min_confidence=min_confidence,
    )
    if fast_catalog_decision.decision is not None:
        return fast_catalog_decision.decision.to_dict()
    fast_file_lookup_decision = _file_lookup_fast_path_decision(
        message,
        routing_message=routing_message,
        source=source,
        min_confidence=min_confidence,
    )
    if fast_file_lookup_decision is not None:
        return fast_file_lookup_decision.to_dict()
    fast_agent_ops_status_decision = _agent_ops_status_fast_path_decision(
        message,
        routing_message=routing_message,
        source=source,
        min_confidence=min_confidence,
    )
    if fast_agent_ops_status_decision is not None:
        return fast_agent_ops_status_decision.to_dict()
    # Deliberately BELOW agent-ops: "뭐해"/"지금뭐함" already dispatch there at
    # score 14, and this path must never take a route that is already decided.
    fast_status_board_decision = _coding_status_board_fast_path_decision(
        message,
        routing_message=routing_message,
        source=source,
        min_confidence=min_confidence,
    )
    if fast_status_board_decision is not None:
        return fast_status_board_decision.to_dict()
    fast_operator_surface_decision = _operator_surface_fast_path_decision(
        message,
        routing_message=routing_message,
        query=query,
        source=source,
        min_confidence=min_confidence,
    )
    if (
        fast_operator_surface_decision is not None
        and not (
            specialist_domain_signal is not None
            and (
                (
                    specialist_operator_override is None
                    and fast_operator_surface_decision.selected_skill == "content-operator"
                )
                or (
                    specialist_operator_override is not None
                    and fast_operator_surface_decision.selected_skill != specialist_operator_override.skill
                )
            )
        )
    ):
        return fast_operator_surface_decision.to_dict()
    fast_feedback_triage_decision = _feedback_triage_fast_path_decision(
        message,
        routing_message=routing_message,
        source=source,
        min_confidence=min_confidence,
    )
    if (
        fast_feedback_triage_decision is not None
        and not (
            specialist_domain_signal is not None
            and (
                specialist_operator_override is None
                or specialist_operator_override.skill != fast_feedback_triage_decision.selected_skill
            )
        )
    ):
        return fast_feedback_triage_decision.to_dict()
    fast_product_shaping_decision = _product_shaping_fast_path_decision(
        message,
        routing_message=routing_message,
        source=source,
        min_confidence=min_confidence,
    )
    if (
        fast_product_shaping_decision is not None
        and not (
            specialist_domain_signal is not None
            and (
                specialist_operator_override is None
                or specialist_operator_override.skill != fast_product_shaping_decision.selected_skill
            )
        )
    ):
        return fast_product_shaping_decision.to_dict()
    if len(compound_domain_signals) > 1 and specialist_operator_override is None:
        return _multiple_complete_domain_intents_decision(
            message,
            signals=compound_domain_signals,
            source=source,
            min_confidence=min_confidence,
        ).to_dict()
    if specialist_domain_signal is not None and specialist_operator_override is None:
        return _specialist_domain_fast_path_decision(
            message,
            signal=specialist_domain_signal,
            source=source,
            min_confidence=min_confidence,
        ).to_dict()
    fast_guarded_operator_decision = _guarded_operator_fast_path_decision(
        message,
        routing_message=routing_message,
        query=query,
        source=source,
        min_confidence=min_confidence,
    )
    if (
        fast_guarded_operator_decision is not None
        and not (
            specialist_operator_override is not None
            and fast_guarded_operator_decision.selected_skill != specialist_operator_override.skill
        )
    ):
        return fast_guarded_operator_decision.to_dict()
    fast_direct_answer_decision = _direct_answer_fast_path_decision(
        message,
        routing_message=routing_message,
        source=source,
        min_confidence=min_confidence,
    )
    if fast_direct_answer_decision is not None:
        return fast_direct_answer_decision.to_dict()

    # Containment pass for retired ULW engine cues: a longer message embedding
    # a legacy multi-word cue keeps the reachability the retired trigger
    # tables used to provide through catalog scoring (#954 stage 5).
    # Missed-route feedback stays with workflow-learning even when it names a
    # retired engine ("다음엔 ultraprocess로 보내줘" is feedback, not a route),
    # and meta discussion ABOUT the vocabulary never selects delivery.
    # GitHub event operations keep their own lane: an issue/PR event request
    # embedding a legacy delivery phrase ("... prepare a PR handoff") is a
    # GitHub-ops flow, not a retired-engine invocation.
    github_event_context = _github_event_ops_guard_applies(
        normalized_phrase(routing_message),
        routing_tokens(routing_message),
    )
    # A spec or issue in another app turned into a PR is app-work-intake: it reads the source and writes the
    # PR link back, which the plan-to-PR delivery cycle does not.
    app_work_context = app_work_intake_guard_applies(normalized_phrase(prepare_routing_text(routing_message).scoring_text))
    if (
        not is_missed_route_feedback(routing_message)
        and not github_event_context
        and not app_work_context
        and classify_workflow_intent(message).intent_class
        not in {"meta_discussion", "feedback_signal"}
    ):
        late_ulw_alias_decision = _ulw_alias_fast_path_decision(
            message,
            routing_message=routing_message,
            source=source,
            min_confidence=min_confidence,
            allow_containment=True,
        )
        if late_ulw_alias_decision is not None:
            return late_ulw_alias_decision.to_dict()

    definitions = routable_definitions()
    full_recommendations = recommend_skills(query, limit=len(definitions))
    explicit_prefix = _has_explicit_invocation_prefix(routing_message)
    explicit_skill = explicit_skill_invocation(routing_message, definitions, query)
    if explicit_skill and not explicit_prefix and is_missed_route_feedback(routing_message):
        explicit_skill = None
    task_card = classify_task(message)
    task_card_overrides_explicit = _task_card_overrides_explicit_invocation(
        task_card,
        explicit_prefix=explicit_prefix,
        explicit_skill=explicit_skill or "",
    )
    if task_card and (not explicit_skill or task_card_overrides_explicit):
        full_recommendations = _prioritize_recommendation(full_recommendations, task_card_recommendation(task_card))
    catalog_question = fast_catalog_decision.catalog_question
    specific_catalog_match = (
        _specific_capability_catalog_match(full_recommendations, routing_message)
        if catalog_question and not _is_broad_capability_catalog_question(routing_message)
        else None
    )
    if specific_catalog_match is not None:
        full_recommendations = _prioritize_recommendation(full_recommendations, specific_catalog_match)
    browser_visual_qa_request = _browser_visual_qa_fast_path_signal(routing_message)
    customer_symptom_report = _customer_symptom_report_fast_path_signal(routing_message)
    if browser_visual_qa_request and not customer_symptom_report:
        visual_qa_match = _recommendation_for_skill(full_recommendations, "visual-qa")
        if visual_qa_match is not None:
            full_recommendations = _prioritize_recommendation(full_recommendations, visual_qa_match)
    recommendations = tuple(full_recommendations[:limit])
    top = full_recommendations[0]
    if catalog_question and _learning_feedback_recommendation(top):
        catalog_question = False
    candidate_skill = str(top["skill"])
    candidate_harness = primary_harness_for_skill(candidate_skill)
    candidate_score = _int_value(top["score"])
    candidate_confidence = str(top["confidence"])
    ambiguous = _is_ambiguous(full_recommendations)
    explicit_loop_signal = _explicit_loop_signal(routing_message, full_recommendations)
    file_or_text_lookup = is_file_or_text_lookup_question(routing_message) and not (
        (candidate_skill == "source-finder" and "source-finder" in normalized_phrase(routing_message))
        or (candidate_skill == "skill-eval" and skill_eval_names_the_check(normalized_phrase(routing_message)))
        or (
            candidate_skill == "idea-to-deploy"
            and _greenfield_project_bootstrap_requested(
                normalized_phrase(routing_message), routing_tokens(normalized_phrase(routing_message))
            )
        )
    )
    direct_answer = _is_plain_direct_answer_question(
        routing_message,
        candidate_score=candidate_score,
    ) or _is_narration_not_request(routing_message)

    ambiguity_kind = ""
    reason_code = ""
    if explicit_skill and not task_card_overrides_explicit:
        selected_skill = explicit_skill
        action = "dispatch"
        reason = "Explicit workflow invocation wins over heuristic routing."
        ambiguous = False
        task_card = None
    elif task_card:
        selected_skill = str(task_card.get("selected_workflow_rail", candidate_skill))
        candidate_skill = selected_skill
        candidate_harness = primary_harness_for_skill(candidate_skill)
        candidate_score = max(candidate_score, _int_value(task_card.get("score", 0)))
        candidate_confidence = str(task_card.get("confidence", "high"))
        action = "dispatch"
        reason = str(task_card.get("routing_reason", "Matched high-level task abstraction before workflow routing."))
        ambiguous = False
    elif catalog_question and specific_catalog_match is not None:
        selected_skill = candidate_skill
        action = "dispatch"
        reason = (
            f"Specific OMH capability question matched `{candidate_skill}`; "
            "show that workflow card instead of the generic workflow picker."
        )
        ambiguous = False
    elif catalog_question:
        selected_skill = _ROUTER_SKILL
        candidate_skill = selected_skill
        candidate_harness = primary_harness_for_skill(candidate_skill)
        candidate_score = max(candidate_score, 11)
        candidate_confidence = "high"
        action = "dispatch"
        reason = "Catalog question; show the OMH workflow picker instead of asking for shell command approval."
        ambiguous = False
    elif file_or_text_lookup:
        selected_skill = _ROUTER_SKILL
        candidate_skill = selected_skill
        candidate_harness = primary_harness_for_skill(candidate_skill)
        candidate_score = 0
        candidate_confidence = "low"
        action = "fallback"
        reason = FILE_LOOKUP_REASON
        reason_code = REASON_CODE_FILE_LOOKUP
        ambiguous = False
    elif direct_answer:
        selected_skill = _ROUTER_SKILL
        candidate_skill = selected_skill
        candidate_harness = primary_harness_for_skill(candidate_skill)
        candidate_score = 0
        candidate_confidence = "low"
        action = "fallback"
        reason = DIRECT_ANSWER_REASON
        reason_code = REASON_CODE_DIRECT_ANSWER
        ambiguous = False
    elif explicit_loop_signal and candidate_skill != "img-summary":
        selected_skill = "loop"
        candidate_skill = selected_skill
        candidate_harness = primary_harness_for_skill(candidate_skill)
        candidate_score = max(candidate_score, 10)
        candidate_confidence = "high"
        action = "dispatch"
        reason = "Explicit loop invocation; start or continue the goal loop instead of opening a picker."
        ambiguous = False
    elif candidate_score == 0:
        selected_skill = _ROUTER_SKILL
        candidate_skill = selected_skill
        candidate_harness = primary_harness_for_skill(candidate_skill)
        action = "fallback"
        reason = "No strong catalog metadata match; use the router to clarify the workflow."
    elif ambiguous:
        selected_skill = _ROUTER_SKILL
        action = "clarify"
        reason = "Top catalog matches are tied; ask one concise clarification before dispatch."
    elif _meets_threshold(candidate_confidence, min_confidence) and (
        dispatch_evidence(
            top,
            full_recommendations[1:],
            message=routing_message,
            guard_trust=guard_label_dispatch_trust(),
            named_surface=_names_skill_display_label(message, str(top.get("skill") or "")),
        )
        == EVIDENCE_WEAK
    ):
        # Confident on score, thin on evidence: everyday words or a guard boost
        # carried a skill whose own labels do not name the job. Ask instead of
        # dispatching; the candidate handoff offers the shortlist.
        selected_skill = _ROUTER_SKILL
        action = "clarify"
        reason = WEAK_DISPATCH_EVIDENCE_REASON
        ambiguity_kind = WEAK_DISPATCH_EVIDENCE
    elif _meets_threshold(candidate_confidence, min_confidence):
        selected_skill = candidate_skill
        action = "dispatch"
        reason = str(top["why"])
    else:
        selected_skill = _ROUTER_SKILL
        action = "clarify"
        reason = f"Best match confidence {candidate_confidence} is below {min_confidence}; clarify before dispatch."

    if (
        action in {"dispatch", "clarify"}
        and not explicit_skill
        and candidate_skill == "ultrawork"
        and big_work_for_dag_ulw(routing_message)
    ):
        candidate_skill = "dag-ulw"
        candidate_harness = primary_harness_for_skill(candidate_skill)
        # A confident `ultrawork` score held back only because everyday words carried it is dispatched too: the
        # several-parts phrase is the request's own word for the job, which is the evidence the hold asked for. A
        # split that names no work to split is asked about instead, as the route hint offers it (rule A).
        if splits_without_evidence(routing_message, reference_regions(message).links):
            selected_skill = _ROUTER_SKILL
            action = "clarify"
            reason = "A split into parallel parts with no work named to split: ask before running it as a dag-ulw graph."
        elif refuses_dag_ulw(routing_message, reference_regions(message).links):
            # The size cue never outruns the cue reader: what it holds, defers or asks about first is asked about here.
            selected_skill = _ROUTER_SKILL
            action = "clarify"
            reason = "Several parts asked for, but the request holds, defers or asks before the work: ask before a dag-ulw run."
        elif action == "dispatch" or reason == WEAK_DISPATCH_EVIDENCE_REASON:
            selected_skill = candidate_skill
            action = "dispatch"
            ambiguity_kind = ""
            reason = "Several parts to run in parallel or across the codebase: plan and run them as a dag-ulw graph."
    elif (
        action in {"clarify", "fallback"}
        and selected_skill == _ROUTER_SKILL
        and not explicit_skill
        and (
            work_over_many_targets(routing_message, reference_regions(message).links)
            or names_several_features(routing_message, reference_regions(message).links)
        )
    ):
        # Work over many targets without that evidence ("review all open PRs") asks once, with dag-ulw as the skill it
        # asks about; it never dispatches it.
        candidate_skill = "dag-ulw"
        candidate_harness = primary_harness_for_skill(candidate_skill)

    # A question about dag-ulw is answered, the way a question about any other skill is: its two triggers score
    # its name high in the catalog, and `ulw` inside the name scores ultrawork, but asking what it is, what it
    # costs or how it went is no request to run either. Nor is a stop or status word for the run in progress
    # ("dag ulw stop", "dag ulw 상태 보여줘"): Hermes' route hint points that turn at the run's own cancel or status.
    # A Korean stop noun after words that may name the work ("dag ulw 주문 취소") may stop the run or name the work,
    # so it asks which.
    dag_ulw_control_word = dag_ulw_control(routing_message)
    if action in {"dispatch", "clarify"} and not explicit_skill and dag_ulw_control_word == "cancel_or_run":
        selected_skill = _ROUTER_SKILL
        candidate_skill = "dag-ulw"
        candidate_harness = primary_harness_for_skill(candidate_skill)
        action = "clarify"
        reason = DAG_ULW_CANCEL_OR_RUN_REASON
        reason_code = ""
        ambiguous = False
        ambiguity_kind = ""
    elif (
        action in {"dispatch", "clarify"}
        and not explicit_skill
        and (asks_about_dag_ulw(routing_message) or dag_ulw_control_word)
    ):
        selected_skill = _ROUTER_SKILL
        candidate_skill = selected_skill
        candidate_harness = primary_harness_for_skill(candidate_skill)
        candidate_score = 0
        candidate_confidence = "low"
        action = "fallback"
        reason = DIRECT_ANSWER_REASON
        reason_code = REASON_CODE_DIRECT_ANSWER
        ambiguous = False
        ambiguity_kind = ""

    # Vagueness gate on heavy-mode routing (P2-12): an `ultrawork`/`maestro`
    # match that names no concrete target asks one specific question instead
    # of dispatching (or clarifying generically) on guesswork. Explicit `$`
    # invocation always wins -- it is a deliberate user choice, not a heuristic
    # match -- so it stays outside the gate.
    # A link is masked out of `routing_message` but still names the target, so
    # it exempts the message the way a path would.
    if (
        candidate_skill in _HEAVY_LANE_ROUTE_SKILLS
        and action in {"dispatch", "clarify"}
        and not explicit_skill
        and not reference_regions(message).links
    ):
        heavy_vagueness_reason = _heavy_lane_vagueness_reason(routing_message, candidate_skill)
        if heavy_vagueness_reason:
            selected_skill = _ROUTER_SKILL
            action = "clarify"
            reason = heavy_vagueness_reason
            ambiguous = False
            ambiguity_kind = ""

    # Engine-entry gate (#1638): a message whose content is "yes, go" must not
    # start the thing it just approved. `ENGINE_ENTRY_CONFIRMATION_RULE` says
    # so in prose and the router contradicted it -- `the plan is fine, just
    # ship it` dispatched `plan` and emitted a full planning artifact.
    #
    # It clarifies rather than routing the remainder of a compound approval
    # ("the plan is fine, now write the migration"), and that is the decision
    # rather than a limitation. Re-scoring those remainders was measured: they
    # come back low or medium and would clarify anyway, except one --
    # `ultrawork` at 9/high on "now implement the retry handler in upload.py"
    # -- and starting an execution engine off an accepted plan is precisely the
    # automatic continuation the rule forbids. So the one case where routing
    # the remainder would have done something is the one case it must not.
    #
    # A SIGILLED invocation stays outside the gate: `$plan`, `/plan`, `@plan`
    # and `use omh plan` are deliberate choices, not heuristics, and the router
    # already treats them as the one thing guards do not touch.
    #
    # A BARE leading name is inside it, and that is the difference between
    # fixing the reported sentence and fixing the class. `the plan is fine,
    # ship it` and `plan is fine, ship it` are one article apart, and only the
    # first lacks a leading-position match; excluding every `explicit_skill`
    # would have left the second dispatching, along with its Korean twin
    # `plan 승인, 배포하자`. The router already distrusts this form on its own
    # account -- `_bare_first_word_reads_as_a_verb` exists because a bare first
    # word is the weakest evidence of intent in the explicit family.
    if action == "dispatch" and not _has_explicit_invocation_prefix(routing_message):
        approval_reason = _engine_entry_approval_reason(routing_message, candidate_skill)
        if approval_reason:
            selected_skill = _ROUTER_SKILL
            action = "clarify"
            reason = approval_reason
            ambiguous = False

    selected_harness = primary_harness_for_skill(selected_skill)
    learning_candidate_card = None
    if detect_learning_signal(routing_message) is not None:
        learning_candidate_card = build_learning_candidate_card(
            message,
            source=source,
            selected_workflow=selected_skill,
            selected_harness=selected_harness,
        )
    if (
        learning_candidate_card
        and selected_skill == "workflow-learning"
        and learning_candidate_card.get("recommended_workflow") != "workflow-learning"
    ):
        learning_candidate_card = None
    if learning_candidate_card:
        selected_skill = str(learning_candidate_card.get("recommended_workflow", selected_skill))
        selected_harness = primary_harness_for_skill(selected_skill)
        candidate_skill = selected_skill
        candidate_harness = selected_harness
        candidate_score = max(candidate_score, 12)
        candidate_confidence = "high"
        action = "dispatch"
        ambiguous = False
        ambiguity_kind = ""
        reason = "Explicit learning signal; prepare a reviewable learning candidate card without running Hermes /learn."
        reason_code = ""
        learning_candidate_card = build_learning_candidate_card(
            message,
            source=source,
            selected_workflow=selected_skill,
            selected_harness=selected_harness,
        )
    workflow_route_plan = build_workflow_route_plan(
        message,
        full_recommendations,
        selected_skill=selected_skill,
        action=action,
    )
    clarification = _clarification(
        action, candidate_skill, candidate_confidence, min_confidence, reason, reason_code=reason_code
    )
    route_next_action = _route_specific_next_action(
        routing_message,
        selected_skill=selected_skill,
        explicit_loop=explicit_loop_signal or explicit_loop_invocation_signal(routing_message),
    )
    decision = ChatRouteDecision(
        schema_version=1,
        source=source,
        action=action,
        selected_skill=selected_skill,
        selected_harness=selected_harness,
        candidate_skill=candidate_skill,
        candidate_harness=candidate_harness,
        confidence="high" if (explicit_skill and not task_card_overrides_explicit) or explicit_loop_signal else candidate_confidence,
        score=max(candidate_score, 1) if (explicit_skill and not task_card_overrides_explicit) or explicit_loop_signal else candidate_score,
        threshold=min_confidence,
        explicit=bool((explicit_skill and not task_card_overrides_explicit) or explicit_loop_signal),
        ambiguous=ambiguous,
        reason=reason,
        clarification=clarification,
        routing_prompt=_routing_prompt(action, selected_skill, candidate_skill, reason, message, reason_code=reason_code),
        task_card=task_card,
        workflow_route_plan=workflow_route_plan,
        learning_candidate_card=learning_candidate_card,
        recommendations=recommendations,
        route_next_action=route_next_action,
        ambiguity_kind=ambiguity_kind,
        reason_code=reason_code,
    )
    return decision.to_dict()


@message_cache(maxsize=8192)
def _public_chat_route_payload_cached(
    message: str,
    source: str,
    limit: int,
    min_confidence: str,
    include_message: bool,
) -> dict[str, object]:
    return public_route_payload(
        _enriched_route(message, source, limit, min_confidence, skill_policy=None),
        include_message=include_message,
    )


def _clone_jsonish(value: Any) -> Any:
    value_type = type(value)
    if value_type is dict:
        return {key: _clone_jsonish(item) for key, item in value.items()}
    if value_type is list:
        return [_clone_jsonish(item) for item in value]
    if value_type is tuple:
        return tuple(_clone_jsonish(item) for item in value)
    return value


def _copy_public_route_payload(payload: dict[str, object]) -> dict[str, object]:
    route = dict(payload)
    route["recommendations"] = _copy_public_recommendations(route.get("recommendations", []))
    route_explanation = route.get("route_explanation")
    if isinstance(route_explanation, dict):
        route["route_explanation"] = _copy_route_explanation(route_explanation)
    workflow_route_plan = route.get("workflow_route_plan")
    if isinstance(workflow_route_plan, dict):
        route["workflow_route_plan"] = _copy_workflow_route_plan(workflow_route_plan)
    task_card = route.get("task_card")
    if isinstance(task_card, dict):
        route["task_card"] = _clone_jsonish(task_card)
    learning_candidate_card = route.get("learning_candidate_card")
    if isinstance(learning_candidate_card, dict):
        route["learning_candidate_card"] = _clone_jsonish(learning_candidate_card)
    candidate_handoff = route.get("candidate_handoff")
    if isinstance(candidate_handoff, dict):
        route["candidate_handoff"] = _clone_jsonish(candidate_handoff)
    route_question = route.get("route_question")
    if isinstance(route_question, dict):
        route["route_question"] = _clone_jsonish(route_question)
    return route


def _copy_public_recommendations(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        return []
    copied: list[dict[str, object]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        recommendation = dict(item)
        matched = recommendation.get("matched")
        recommendation["matched"] = list(matched) if isinstance(matched, list) else []
        copied.append(recommendation)
    return copied


def _copy_route_explanation(value: dict[str, object]) -> dict[str, object]:
    copied = dict(value)
    not_evidence_yet = value.get("not_evidence_yet")
    copied["not_evidence_yet"] = list(not_evidence_yet) if isinstance(not_evidence_yet, list) else []
    return copied


def _copy_workflow_route_plan(value: dict[str, object]) -> dict[str, object]:
    copied = dict(value)
    steps = value.get("steps")
    copied["steps"] = [dict(item) for item in steps if isinstance(item, dict)] if isinstance(steps, list) else []
    stages = value.get("stages")
    copied["stages"] = list(stages) if isinstance(stages, list) else []
    return copied


def _omh_help_fast_path_decision(
    message: str,
    *,
    routing_message: str,
    query: RoutingQuery,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision | None:
    if _has_explicit_invocation_prefix(routing_message):
        return None
    if explicit_skill_invocation(routing_message, query=query):
        return None
    if is_omh_quickstart_question(routing_message):
        return _router_help_decision(
            message,
            source=source,
            min_confidence=min_confidence,
            matched=("omh_quickstart_question",),
            next_action="show_quickstart",
            reason="OMH first-use or post-setup question; show the quickstart card instead of drafting a plan.",
            evidence_boundary=(
                "Quickstart output is local setup and wrapper guidance only; it is not host plugin load, "
                "executor work, review, CI, or merge evidence."
            ),
            wrapper_guidance="Render the OMH quickstart card with the smallest useful next action.",
            score=12,
        )
    if (
        is_omh_status_question(routing_message)
        and not _is_specific_capability_question_shape(routing_message)
        and not _doctor_health_guard_applies(
            normalized_phrase(routing_message), routing_tokens(normalized_phrase(routing_message))
        )
    ):
        return _omh_status_decision(message, source=source, min_confidence=min_confidence)
    if is_omh_intro_question(routing_message):
        return _router_help_decision(
            message,
            source=source,
            min_confidence=min_confidence,
            matched=("omh_intro_question",),
            next_action="show_context_brief",
            reason="OMH intro or usage question; show the compact Hermes-facing mental model before the full picker.",
            evidence_boundary=(
                "Context brief output is routing/help context only; it is not workflow execution, delivery, "
                "verification, review, CI, or merge evidence."
            ),
            wrapper_guidance="Render the OMH context brief first, then offer the workflow picker or quickstart card.",
            score=12,
        )
    return None


def _omh_status_decision(message: str, *, source: str, min_confidence: str) -> ChatRouteDecision:
    return _router_help_decision(
        message,
        source=source,
        min_confidence=min_confidence,
        matched=("omh_status_question",),
        next_action="show_status",
        reason="OMH status or next-action question; show probe-backed status instead of drafting a plan.",
        evidence_boundary=(
            "Status and roadmap output is local probe evidence only; it is not host plugin load, executor work, "
            "review, CI, or merge evidence."
        ),
        wrapper_guidance="Render the OMH status card and only claim observed local probe results.",
        score=12,
    )


def _router_help_decision(
    message: str,
    *,
    source: str,
    min_confidence: str,
    matched: tuple[str, ...],
    next_action: str,
    reason: str,
    evidence_boundary: str,
    wrapper_guidance: str,
    score: int,
) -> ChatRouteDecision:
    selected_harness = primary_harness_for_skill(_ROUTER_SKILL)
    recommendation = _router_help_recommendation(
        message,
        matched=matched,
        next_action=next_action,
        reason=reason,
        evidence_boundary=evidence_boundary,
        wrapper_guidance=wrapper_guidance,
        score=score,
    )
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="dispatch",
        selected_skill=_ROUTER_SKILL,
        selected_harness=selected_harness,
        candidate_skill=_ROUTER_SKILL,
        candidate_harness=selected_harness,
        confidence="high",
        score=score,
        threshold=min_confidence,
        explicit=False,
        ambiguous=False,
        reason=reason,
        clarification="",
        routing_prompt=_routing_prompt("dispatch", _ROUTER_SKILL, _ROUTER_SKILL, reason, message),
        task_card=None,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=(recommendation,),
    )


def _router_help_recommendation(
    query: str,
    *,
    matched: tuple[str, ...],
    next_action: str,
    reason: str,
    evidence_boundary: str,
    wrapper_guidance: str,
    score: int,
) -> dict[str, object]:
    definition = _router_skill_definition()
    return {
        "skill": definition.name,
        "description": definition.description,
        "category": definition.category,
        "phase": definition.phase,
        "hermes_role": definition.hermes_role,
        "handoff_policy": definition.handoff_policy,
        "reasoning_demand": definition.reasoning_demand,
        "score": score,
        "confidence": "high",
        "matched": list(matched),
        "why": reason,
        "next_action": next_action,
        "evidence_boundary": evidence_boundary,
        "wrapper_guidance": wrapper_guidance,
        "suggested_prompt": query,
    }


def _maintenance_task_fast_path_decision(
    message: str,
    *,
    routing_message: str,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision | None:
    task_card = classify_task(routing_message)
    if not task_card or task_card.get("task_type") != "omh_cli_maintenance":
        return None
    if _maintenance_task_should_yield_to_catalog(routing_message, task_card):
        return None
    selected_skill = str(task_card.get("selected_workflow_rail", _ROUTER_SKILL))
    # This card is matched by alias substring, so it also claims the four skills
    # whose own names contain one -- `codegraph-refresh`, `model-setup`,
    # `websearch-setup`, `skill-health`. Naming a workflow outranks an alias
    # found inside that workflow's name, and the same rule is applied to the
    # slower path in `_task_card_overrides_explicit_invocation`.
    #
    # A prefixed message is left alone: `./omh update` and `/omh update` resolve
    # through the `/omh` alias to `meta-router`, which is the command lane, not
    # a user naming a different workflow to run instead.
    if not _has_explicit_invocation_prefix(routing_message):
        explicit_skill = explicit_skill_invocation(routing_message)
        if explicit_skill and explicit_skill != selected_skill:
            return None
    selected_harness = primary_harness_for_skill(selected_skill)
    recommendation = _task_card_fast_path_recommendation(task_card, message)
    reason = str(
        task_card.get(
            "routing_reason",
            "Matched a short OMH CLI maintenance command; route as operator maintenance before scoring workflows.",
        )
    )
    score = _int_value(task_card.get("score", 12))
    confidence = str(task_card.get("confidence", "high"))
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="dispatch",
        selected_skill=selected_skill,
        selected_harness=selected_harness,
        candidate_skill=selected_skill,
        candidate_harness=selected_harness,
        confidence=confidence,
        score=score,
        threshold=min_confidence,
        explicit=False,
        ambiguous=False,
        reason=reason,
        clarification="",
        routing_prompt=_routing_prompt("dispatch", selected_skill, selected_skill, reason, message),
        task_card=task_card,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=(recommendation,),
    )


def _maintenance_task_should_yield_to_catalog(message: str, task_card: dict[str, object]) -> bool:
    if str(task_card.get("command", "")) != "list":
        return False
    compact = message.strip().lower().strip(" \t\r\n!?,;:。！？")
    if compact in _DIRECT_MAINTENANCE_LIST_COMMANDS:
        return False
    return is_catalog_without_shell_question(message) or is_skill_catalog_question(message)


def _task_card_fast_path_recommendation(task_card: dict[str, object], query: str) -> dict[str, object]:
    selected_skill = str(task_card.get("selected_workflow_rail", _ROUTER_SKILL))
    definition = _skill_definition_by_name(selected_skill)
    recommendation = task_card_recommendation(task_card)
    return {
        "skill": definition.name,
        "description": definition.description,
        "category": definition.category,
        "phase": definition.phase,
        "hermes_role": definition.hermes_role,
        "handoff_policy": definition.handoff_policy,
        "reasoning_demand": definition.reasoning_demand,
        **recommendation,
        "suggested_prompt": query,
    }


def _meta_router_fast_path_decision(
    message: str,
    *,
    routing_message: str,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision | None:
    remainder = _leading_omh_command_remainder(routing_message)
    if remainder is None:
        return None
    if _meta_router_remainder_is_catalog_question(routing_message):
        return None
    selected_skill = "meta-router"
    definition = _skill_definition_by_name(selected_skill)
    selected_harness = primary_harness_for_skill(selected_skill)
    reason = (
        "Leading /omh command with an imperative remainder; consult the live "
        "catalog and select the workflow(s)."
    )
    recommendation = recommendation_for_definition(
        definition,
        message,
        matched=("meta_router_command", "token:/omh"),
        score=12,
        why=reason,
    )
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="dispatch",
        selected_skill=selected_skill,
        selected_harness=selected_harness,
        candidate_skill=selected_skill,
        candidate_harness=selected_harness,
        confidence="high",
        score=12,
        threshold=min_confidence,
        explicit=False,
        ambiguous=False,
        reason=reason,
        clarification="",
        routing_prompt=_routing_prompt("dispatch", selected_skill, selected_skill, reason, message),
        task_card=None,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=(recommendation,),
    )


def _dag_ulw_by_evidence_decision(
    message: str,
    *,
    routing_message: str,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision:
    """A dag-ulw dispatch for work over many targets with positive evidence (`dag_ulw_cues.dispatches_dag_ulw`: a
    change verb from a closed allow list, in request form, on a breadth object)."""
    selected_skill = DAG_ULW
    selected_harness = primary_harness_for_skill(selected_skill)
    reason = "Work over many targets: plan and run it as a dag-ulw graph."
    recommendation = recommendation_for_definition(
        _skill_definition_by_name(selected_skill),
        message,
        matched=("dag_ulw_by_evidence",),
        score=12,
        why=reason,
    )
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="dispatch",
        selected_skill=selected_skill,
        selected_harness=selected_harness,
        candidate_skill=selected_skill,
        candidate_harness=selected_harness,
        confidence="high",
        score=12,
        threshold=min_confidence,
        explicit=False,
        ambiguous=False,
        reason=reason,
        clarification="",
        routing_prompt=_routing_prompt("dispatch", selected_skill, selected_skill, reason, message),
        task_card=None,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=(recommendation,),
        route_next_action=_route_specific_next_action(
            routing_message, selected_skill=selected_skill, explicit_loop=False
        ),
    )


def _explicit_skill_fast_path_decision(
    message: str,
    *,
    routing_message: str,
    query: RoutingQuery,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision | None:
    definitions = routable_definitions()
    selected_skill = explicit_skill_invocation(routing_message, definitions, query)
    if not selected_skill or selected_skill == _ROUTER_SKILL:
        return None
    if selected_skill == "meta-router" and _meta_router_remainder_is_catalog_question(routing_message):
        return None
    if not _has_explicit_invocation_prefix(routing_message) and is_missed_route_feedback(routing_message):
        return None
    # Same shape, same reason, for an approval that happens to open with the
    # skill's own name (#1638). `plan is fine, ship it` reaches leading-position
    # invocation and would otherwise short-circuit past the engine-entry gate
    # below, leaving the class half-fixed one article away from the reported
    # sentence. Declining the fast path hands the message to ordinary scoring,
    # where that gate decides; a sigilled `$plan` never gets here.
    if not _has_explicit_invocation_prefix(routing_message) and _engine_entry_approval_reason(
        routing_message, selected_skill
    ):
        return None
    task_card = classify_task(routing_message)
    if _task_card_overrides_explicit_invocation(
        task_card,
        explicit_prefix=_has_explicit_invocation_prefix(routing_message),
    ):
        return None

    definition = _skill_definition_by_name(selected_skill)
    selected_harness = primary_harness_for_skill(selected_skill)
    reason = "Explicit workflow invocation wins over heuristic routing."
    recommendation = recommendation_for_definition(
        definition,
        message,
        matched=("explicit_invocation", f"name:{selected_skill}"),
        score=12,
        why=reason,
    )
    explicit_loop = selected_skill == "loop" and explicit_loop_invocation_signal(routing_message)
    route_next_action = _route_specific_next_action(
        routing_message,
        selected_skill=selected_skill,
        explicit_loop=explicit_loop,
    )
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="dispatch",
        selected_skill=selected_skill,
        selected_harness=selected_harness,
        candidate_skill=selected_skill,
        candidate_harness=selected_harness,
        confidence="high",
        score=12,
        threshold=min_confidence,
        explicit=True,
        ambiguous=False,
        reason=reason,
        clarification="",
        routing_prompt=_routing_prompt("dispatch", selected_skill, selected_skill, reason, message),
        task_card=None,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=(recommendation,),
        route_next_action=route_next_action,
    )


def _spending_loop_decision(message: str, *, source: str, min_confidence: str) -> ChatRouteDecision:
    selected_skill = "spend-gate"
    definition = _skill_definition_by_name(selected_skill)
    selected_harness = primary_harness_for_skill(selected_skill)
    # The explicit-invocation path's score: the loop's prompt names the spend.
    score = 12
    recommendation = recommendation_for_definition(
        definition,
        message,
        matched=("spending_loop", "native_loop_prompt"),
        score=score,
        why=SPENDING_LOOP_REASON,
    )
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="dispatch",
        selected_skill=selected_skill,
        selected_harness=selected_harness,
        candidate_skill=selected_skill,
        candidate_harness=selected_harness,
        confidence="high",
        score=score,
        threshold=min_confidence,
        explicit=False,
        ambiguous=False,
        reason=SPENDING_LOOP_REASON,
        clarification="",
        routing_prompt=_routing_prompt("dispatch", selected_skill, selected_skill, SPENDING_LOOP_REASON, message),
        task_card=None,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=(recommendation,),
        route_next_action="",
    )


def _has_explicit_invocation_prefix(message: str) -> bool:
    words = executable_routing_text(message).strip().split(maxsplit=1)
    first = words[0].strip(":,").lower() if words else ""
    return first.startswith(("$", "/", "./", "@"))


def _apply_skill_governance(
    route: dict[str, object],
    skill_policy: dict[str, object] | None,
) -> dict[str, object]:
    """Apply OMH policy at the dispatch boundary; native skills stay advisory."""
    if route["action"] != "dispatch":
        return route
    selected_skill = str(route["selected_skill"])
    policy = skill_policy or build_skill_governance_policy(
        builtin_omh={"skills": [selected_skill]},
    )
    governance = resolve_skill_governance(policy)
    route["skill_governance"] = governance
    route["native_skill_recommendations"] = list(governance["native_recommendations"])
    governed_skills = governance["selected_skills"]
    if governance["status"] != "resolved" or not governed_skills:
        return _fail_closed_skill_governance(route)
    governed_skill = str(governed_skills[0])
    try:
        definition = _skill_definition_by_name(governed_skill)
    except RuntimeError:
        return _fail_closed_skill_governance(route)
    route["selected_skill"] = definition.name
    route["selected_harness"] = primary_harness_for_skill(definition.name)
    if definition.name != selected_skill:
        route["reason"] = f"{route['reason']} OMH skill policy selected `{definition.name}`."
    return route


def _fail_closed_skill_governance(route: dict[str, object]) -> dict[str, object]:
    """Keep an invalid policy from selecting an arbitrary or native skill."""
    definition = _router_skill_definition()
    route["action"] = "clarify"
    route["selected_skill"] = definition.name
    route["selected_harness"] = primary_harness_for_skill(definition.name)
    route["reason"] = f"{route['reason']} OMH skill policy could not select an installed workflow."
    return route


def _catalog_fast_path_decision(
    message: str,
    *,
    routing_message: str,
    source: str,
    min_confidence: str,
) -> _CatalogFastPathResult:
    direct_picker = _direct_picker_alias(routing_message)
    catalog_question = False if direct_picker else is_skill_catalog_question(routing_message)
    specific_named_question = (
        not direct_picker
        and _is_specific_capability_question_shape(routing_message)
        and bool(_specific_capability_named_hits(routing_message))
    )
    catalog_question = catalog_question or specific_named_question
    exact_skill = (
        _specific_capability_exact_id_hit(routing_message)
        if catalog_question and not _is_broad_capability_catalog_question(routing_message)
        else None
    )
    # A question after the `/dag-ulw` sigil ("/dag-ulw 슬랙에서 /omh 치면 뭐가 떠야해?") names dag-ulw as what the person
    # invoked, not as what the question is about: the question routes as it does without the sigil.
    sigil_question = asks_after_the_sigil(routing_message)
    if sigil_question and exact_skill == DAG_ULW:
        exact_skill = None
    if exact_skill is not None:
        return _specific_capability_fast_path_result(
            skill=exact_skill,
            message=message,
            source=source,
            min_confidence=min_confidence,
            matched=("catalog_question", f"name:{exact_skill}"),
            score=12,
            why=f"Matched exact OMH capability `{exact_skill}` from catalog metadata.",
            catalog_question=catalog_question,
        )
    alias_skill, alias_label = _specific_capability_alias_hit(routing_message)
    if sigil_question and alias_skill == DAG_ULW:
        alias_skill = None
    if catalog_question and alias_skill and not _is_broad_capability_catalog_question(routing_message):
        return _specific_capability_fast_path_result(
            skill=alias_skill,
            message=message,
            source=source,
            min_confidence=min_confidence,
            matched=("catalog_question", f"alias:{alias_label}"),
            score=11,
            why=f"Matched OMH capability alias `{alias_label}` from catalog metadata.",
            catalog_question=catalog_question,
        )
    catalog_picker = (
        not direct_picker
        and catalog_question
        and (
            is_catalog_without_shell_question(routing_message)
            or _generic_omh_catalog_question(routing_message)
        )
    )
    if not direct_picker and not catalog_picker:
        return _CatalogFastPathResult(decision=None, catalog_question=catalog_question)

    native_entrypoint_question = is_native_entrypoint_question(routing_message)
    native_next_action = (
        _native_entrypoint_next_action(routing_message)
        if native_entrypoint_question and not direct_picker
        else ""
    )
    matched = (
        ("direct_picker_alias",)
        if direct_picker
        else ("native_entrypoint_question",)
        if native_entrypoint_question
        else ("catalog_question",)
    )
    score = 12 if direct_picker else 11
    reason = (
        "Direct OMH picker alias; show the workflow picker without scoring every workflow."
        if direct_picker
        else "Native OMH entrypoint question; show the command preview or workflow picker without scoring every workflow."
        if native_entrypoint_question
        else "Catalog question; show the OMH workflow picker instead of asking for shell command approval."
    )
    selected_harness = primary_harness_for_skill(_ROUTER_SKILL)
    recommendation = _router_picker_recommendation(
        message,
        matched=matched,
        score=score,
        next_action=native_next_action or "choose_skill",
    )
    return _CatalogFastPathResult(
        decision=ChatRouteDecision(
            schema_version=1,
            source=source,
            action="dispatch",
            selected_skill=_ROUTER_SKILL,
            selected_harness=selected_harness,
            candidate_skill=_ROUTER_SKILL,
            candidate_harness=selected_harness,
            confidence="high",
            score=score,
            threshold=min_confidence,
            explicit=direct_picker,
            ambiguous=False,
            reason=reason,
            clarification="",
            routing_prompt=_routing_prompt("dispatch", _ROUTER_SKILL, _ROUTER_SKILL, reason, message),
            task_card=None,
            workflow_route_plan=None,
            learning_candidate_card=None,
            recommendations=(recommendation,),
        ),
        catalog_question=catalog_question,
    )


def _direct_picker_alias(message: str) -> bool:
    compact = message.strip().lower().strip(" \t\r\n!?,;:")
    return compact in _DIRECT_PICKER_ALIASES


def _leading_omh_command_remainder(message: str) -> str | None:
    parts = message.strip().split(None, 1)
    if len(parts) != 2:
        return None
    head, remainder = parts
    if head.lower() not in ("/omh", "./omh"):
        return None
    remainder = remainder.strip()
    if not remainder:
        return None
    return remainder


def _meta_router_remainder_is_catalog_question(message: str) -> bool:
    # The catalog-question detectors key on /omh and ./ markers, so they fire
    # on every leading omh command; scope them to the remainder to separate
    # an imperative task from a catalog question asked through the command.
    parts = message.strip().split(None, 1)
    if len(parts) != 2:
        return False
    remainder = parts[1].strip()
    if not remainder:
        return False
    return (
        is_native_entrypoint_question(remainder)
        or is_skill_catalog_question(remainder)
        or is_catalog_without_shell_question(remainder)
    )


def _specific_capability_fast_path_result(
    *,
    skill: str,
    message: str,
    source: str,
    min_confidence: str,
    matched: tuple[str, ...],
    score: int,
    why: str,
    catalog_question: bool,
) -> _CatalogFastPathResult:
    definition = _skill_definition_by_name(skill)
    matched = _specific_capability_fast_path_markers(skill, matched)
    recommendation = recommendation_for_definition(
        definition,
        message,
        matched=matched,
        score=score,
        why=why,
    )
    reason = (
        f"Specific OMH capability question matched `{skill}`; "
        "show that workflow card instead of the generic workflow picker."
    )
    selected_harness = primary_harness_for_skill(skill)
    return _CatalogFastPathResult(
        decision=ChatRouteDecision(
            schema_version=1,
            source=source,
            action="dispatch",
            selected_skill=skill,
            selected_harness=selected_harness,
            candidate_skill=skill,
            candidate_harness=selected_harness,
            confidence="high",
            score=score,
            threshold=min_confidence,
            explicit=False,
            ambiguous=False,
            reason=reason,
            clarification="",
            routing_prompt=_routing_prompt("dispatch", skill, skill, reason, message),
            task_card=None,
            workflow_route_plan=None,
            learning_candidate_card=None,
            recommendations=(recommendation,),
        ),
        catalog_question=catalog_question,
    )


def _specific_capability_fast_path_markers(skill: str, matched: tuple[str, ...]) -> tuple[str, ...]:
    if not any(marker.startswith("alias:") for marker in matched):
        return matched
    guard_by_skill = {
        "img-summary": "guard:img_summary",
        "paper-learning": "guard:paper_learning",
        "agent-debug": "guard:agent_debug",
        "instinct-ledger": "guard:instinct_ledger",
        "skill-scout": "guard:skill_scout",
        "skill-health": "guard:skill_health",
    }
    guard = guard_by_skill.get(skill)
    if not guard or guard in matched:
        return matched
    return (guard, *matched)


def _file_lookup_fast_path_decision(
    message: str,
    *,
    routing_message: str,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision | None:
    if _has_explicit_invocation_prefix(routing_message):
        return None
    if explicit_skill_invocation(routing_message):
        return None
    if _operator_surface_fast_path_match(routing_message) is not None:
        return None
    if not is_file_or_text_lookup_question(routing_message):
        return None
    # "check SKILL.md compatibility" names a file, but asks for the host-fit
    # check of the skill it belongs to, not a lookup in it.
    if skill_eval_names_the_check(normalized_phrase(routing_message)):
        return None
    # A fully-specified bootstrap-file request ("set up the standard project
    # files for this empty repo") shares vocabulary with a file-lookup
    # question ("files" + "project"/"repo") but is an action, not a question;
    # let it fall through to the app-delivery-loop guard instead of a
    # zero-score file-lookup fallback.
    normalized_routing_message = normalized_phrase(routing_message)
    if _greenfield_project_bootstrap_requested(
        normalized_routing_message, routing_tokens(normalized_routing_message)
    ):
        return None
    selected_harness = primary_harness_for_skill(_ROUTER_SKILL)
    reason = FILE_LOOKUP_REASON
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="fallback",
        selected_skill=_ROUTER_SKILL,
        selected_harness=selected_harness,
        candidate_skill=_ROUTER_SKILL,
        candidate_harness=selected_harness,
        confidence="low",
        score=0,
        threshold=min_confidence,
        explicit=False,
        ambiguous=False,
        reason=reason,
        clarification=_clarification(
            "fallback", _ROUTER_SKILL, "low", min_confidence, reason, reason_code=REASON_CODE_FILE_LOOKUP
        ),
        routing_prompt=_routing_prompt(
            "fallback", _ROUTER_SKILL, _ROUTER_SKILL, reason, message, reason_code=REASON_CODE_FILE_LOOKUP
        ),
        task_card=None,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=(_router_file_lookup_recommendation(message),),
        reason_code=REASON_CODE_FILE_LOOKUP,
    )


def _router_file_lookup_recommendation(query: str) -> dict[str, object]:
    definition = _router_skill_definition()
    return {
        "skill": definition.name,
        "description": definition.description,
        "category": definition.category,
        "phase": definition.phase,
        "hermes_role": definition.hermes_role,
        "handoff_policy": definition.handoff_policy,
        "reasoning_demand": definition.reasoning_demand,
        "score": 0,
        "confidence": "low",
        "matched": ["file_lookup_fast_path"],
        "why": FILE_LOOKUP_REASON,
        "next_action": "answer_file_lookup",
        "evidence_boundary": "No OMH workflow, execution, or file inspection has started.",
        "wrapper_guidance": "Answer as a file or text lookup; ask for the missing target if needed.",
        "suggested_prompt": query,
    }


def _agent_ops_status_fast_path_decision(
    message: str,
    *,
    routing_message: str,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision | None:
    if _has_explicit_invocation_prefix(routing_message):
        return None
    if explicit_skill_invocation(routing_message):
        return None
    matched_phrase = _agent_ops_status_fast_path_match(routing_message)
    if not matched_phrase:
        return None
    selected_harness = primary_harness_for_skill(_AGENT_OPS_STATUS_FAST_PATH_SKILL)
    reason = (
        "Short status/progress question; show the Hermes agent ops review instead of a direct answer "
        "or gateway policy card."
    )
    definition = _skill_definition_by_name(_AGENT_OPS_STATUS_FAST_PATH_SKILL)
    recommendation = recommendation_for_definition(
        definition,
        message,
        matched=("agent_ops_status_fast_path", f"phrase:{matched_phrase}"),
        score=14,
        why=reason,
    )
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="dispatch",
        selected_skill=_AGENT_OPS_STATUS_FAST_PATH_SKILL,
        selected_harness=selected_harness,
        candidate_skill=_AGENT_OPS_STATUS_FAST_PATH_SKILL,
        candidate_harness=selected_harness,
        confidence="high",
        score=14,
        threshold=min_confidence,
        explicit=False,
        ambiguous=False,
        reason=reason,
        clarification="",
        routing_prompt=_routing_prompt(
            "dispatch",
            _AGENT_OPS_STATUS_FAST_PATH_SKILL,
            _AGENT_OPS_STATUS_FAST_PATH_SKILL,
            reason,
            message,
        ),
        task_card=None,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=(recommendation,),
    )


def _agent_ops_status_fast_path_match(message: str) -> str | None:
    value = unicodedata.normalize("NFC", message)
    text = re.sub(r"\s+", " ", value.strip().lower().strip(" \t\r\n.!?,;:~…？"))
    if text in _AGENT_OPS_STATUS_FAST_PATH_EXACT_PHRASES:
        return text
    compact = re.sub(r"[\s\?\!\.,;:~…？]+", "", value.strip().lower())
    if compact in _AGENT_OPS_STATUS_FAST_PATH_COMPACT_PHRASES:
        return compact
    if _agent_ops_status_freeform_match(value):
        return "agent_ops_status_freeform"
    return None


_AGENT_OPS_STATUS_FREEFORM_BLOCKERS = (
    "만들",
    "구현",
    "짜줘",
    "고쳐",
    "리팩",
    "연결",
    "연동",
    "readiness",
    "build a",
    "create a",
    "write a",
    "generate a",
)
_AGENT_OPS_STATUS_KO_ASKS = (
    "상태",
    "뭐해",
    "뭐하",
    "놀고있",
    "노는",
    "일하고있",
    "진행",
)


def _agent_ops_status_freeform_match(value: str) -> bool:
    lowered = re.sub(r"\s+", " ", value.strip().lower())
    compact = re.sub(r"\s+", "", lowered)
    if any(block in lowered for block in _AGENT_OPS_STATUS_FREEFORM_BLOCKERS):
        return False
    if "에이전트" in compact and any(ask in compact for ask in _AGENT_OPS_STATUS_KO_ASKS):
        return True
    has_status = any(marker in lowered for marker in ("still running", "quick status", "status update"))
    has_context = any(marker in lowered for marker in ("your side", "on your", "anything", "you doing", "agent"))
    return has_status and has_context


# The technical-domain lanes whose trigger vocabulary doubles as the vocabulary
# of a question about the term itself.
_DOMAIN_LANE_FAST_PATH_SKILLS = frozenset({"backend", "rust", "native-debugging"})
_MEMORY_RECALL_INCIDENT_CUES = (
    "why was my saved response preference not used",
    "why was my saved preference not used",
    "did not use my preference",
    "forgot my preference",
    "memory was not used",
)
# Lessons taken from git history. A re-fix phrase alone also shows up when the
# work is editing, reverting or reviewing such commits, so the fast path needs
# BOTH a whole multi-word re-fix phrase and a lesson cue (`lesson`, `lessons`,
# `교훈`). "fix", "commit", "merge" and "review" alone are never cues. English
# phrases match as whole words: "fix of fix" must not read inside "fix of fixing
# the build". Negation ("do not write lessons about the fixes of fixes") cannot
# be told apart by phrases and is a known limit.
_INSTINCT_LEDGER_HISTORY_PHRASES: tuple[str, ...] = (
    "fix of fix",
    "fixes of fixes",
    "re-fixed commits",
    "refixed commits",
    "다시 고친 커밋",
    "다시 고친 것들",
)
_INSTINCT_LEDGER_LESSON_CUE = re.compile(r"(?<![\w-])lessons?(?![\w-])|교훈")


def _instinct_ledger_history_phrase_spoken(text: str, phrase: str) -> bool:
    """A history phrase counts only as a whole word and next to a lesson cue."""
    if phrase not in _INSTINCT_LEDGER_HISTORY_PHRASES:
        return True
    if phrase.isascii() and re.search(rf"(?<![\w-]){re.escape(phrase)}(?![\w-])", text) is None:
        return False
    return _INSTINCT_LEDGER_LESSON_CUE.search(text) is not None


_OPERATOR_SURFACE_FAST_PATH_RULES: tuple[tuple[str, tuple[str, ...], str, str], ...] = (
    (
        "ralplan",
        (
            "safely add a feature",
            "safe feature work",
            "add a feature safely",
            "risky refactor",
            "risky refactoring",
            "안전하게 기능 추가",
            "안전하게 기능을 추가",
            "सुरक्षित तरीके से नई सुविधा जोड़",
            "नई सुविधा सुरक्षित तरीके से जोड़",
            "위험한 리팩터링",
            "위험한 리팩토링",
        ),
        "operator_surface_fast_path:planning",
        "Clear safe-change or risky-refactor request; prepare a reviewed plan before implementation or cleanup.",
    ),
    (
        "img-summary",
        (
            "meeting image card",
            "meeting summary image",
            "pr summary image",
            "issue summary card",
            "release announcement card",
            "image card",
            "make a thumbnail",
            "create a thumbnail",
            "generate a thumbnail",
            "thumbnail card",
            "release thumbnail",
            "이미지 생성해줘",
            "이미지 요약 카드",
            "이미지 카드 만들어",
            "이미지 카드로 만들어",
            "이미지 카드로 요약",
            "이미지로 만들어줘",
            "회의록을 이미지 카드",
            "회의록을 세로 카드",
            "회의록 요약 이미지",
            "pr 요약 이미지",
            "릴리즈 노트 이미지",
            "크론 설명 이미지",
            "이슈 요약 카드",
            "썸네일 만들어줘",
            "썸네일 생성해줘",
            "썸네일로 만들어줘",
            "릴리즈 노트 썸네일",
        ),
        "operator_surface_fast_path:visual",
        "Clear thumbnail or release-thumbnail request; prepare the image prompt-card workflow without scoring every workflow.",
    ),
    (
        "long-document-reading",
        (
            "long-document-reading",
            "long document reading",
            "chunk this pdf",
            "pdf in chunks",
            "pdf too big",
            "pdf too large",
            "summarize this pdf",
            "read this pdf",
            "process this pdf",
            "go through this pdf",
            "summarize this document",
            "read this document",
            "process this document",
            "summarize this manual",
            "read this manual",
            "summarize this contract",
            "read this contract",
            "summarize this annual report",
            "read this annual report",
            "이 pdf 요약",
            "이 문서 요약",
            "계약서 요약",
            "매뉴얼 요약",
            "このpdfを要約",
            "この文書を要約",
            "总结这个pdf",
            "总结这份文档",
        ),
        "operator_surface_fast_path:long_document",
        "Clear large-document reading request; prepare the page-anchored chunk ledger without scoring every workflow.",
    ),
    (
        "paper-learning",
        (
            "paper summary",
            "explain this paper",
            "explain this pdf",
            "paper pdf explanation",
            "paper pdf expert explanation",
            "paper at beginner level",
            "pdf paper at beginner level",
            "this pdf paper",
            "explain this pdf paper",
            "attached paper",
            "attached paper at beginner level",
            "attached paper easy",
            "논문 요약",
            "논문 pdf 이해",
            "논문 pdf 설명",
            "pdf 논문 설명",
            "pdf 논문",
            "이 pdf 논문",
            "논문 초보자",
            "논문 해설",
            "논문 풀어",
            "논문 쉽게 설명",
            "paper를 쉬운",
            "paper 쉬운",
            "첨부한 paper",
            "첨부한 논문",
            "pdf 쉽게 설명",
            "pdf 쉽게 요약",
            "이 pdf 쉽게 설명",
            "이 pdf 쉽게 요약",
        ),
        "operator_surface_fast_path:paper",
        "Clear paper or paper-PDF explanation request; prepare paper-learning without scoring every workflow.",
    ),
    (
        "operating-rhythm",
        (
            "meeting notes cleanup",
            "meeting minutes cleanup",
            "organize meeting notes",
            "회의록 정리",
            "회의록 관리",
            "회의록 히스토리",
            "스크럼 회고 정리",
            "스프린트 회고 정리",
        ),
        "operator_surface_fast_path:operating",
        "Clear meeting-record or operating-rhythm request; prepare the operating record without scoring every workflow.",
    ),
    (
        "design-quality-gate",
        (
            "design quality gate",
            "design qa",
            "layout qa",
            "visual design review",
            "make this look polished",
            "make this look less generic",
            "make this ui look premium",
            "premium publishing quality",
            "디자인 품질",
            "디자인 qa",
            "디자인 검증",
            "레이아웃 qa",
            "레이아웃 검증",
            "디자인 레이아웃 qa",
            "이쁘고 잘나오게",
            "예쁘고 잘 나오게",
            "ai 티 안 나게",
        ),
        "operator_surface_fast_path:design_quality",
        "Clear design-quality or layout-polish request; prepare the quality gate before implementation or visual PASS claims.",
    ),
    (
        "frontend",
        (
            "frontend handoff",
            "frontend implementation handoff",
            "frontend implementation",
            "frontend layout",
            "responsive frontend",
            "web ui layout",
            "webpage layout",
            "프론트엔드 handoff",
            "프론트엔드 핸드오프",
            "프론트엔드 구현",
            "웹페이지 레이아웃",
            "웹 ui 레이아웃",
            "반응형 프론트엔드",
        ),
        "operator_surface_fast_path:frontend",
        "Clear frontend design or implementation-handoff request; prepare frontend scope, states, breakpoints, and visual-QA follow-up boundaries.",
    ),
    (
        "backend",
        (
            # Contract vocabulary only. "implement the backend" is a delivery
            # request and keeps the coding lane -- this workflow prepares the
            # contract that precedes implementation, it does not replace the
            # engine that delivers it.
            "backend handoff",
            "backend contract",
            "design a rest api",
            "design the rest api",
            "rest api design",
            "api contract design",
            "api endpoint design",
            "server-side design",
            "database schema design",
            "postgres schema and migrations",
            "백엔드 계약",
            "백엔드 핸드오프",
            "서버 api 설계",
            "디비 스키마 설계",
            "db 스키마 설계",
        ),
        "operator_surface_fast_path:backend",
        "Clear server, API, or data-layer design request; prepare the auth boundary, error paths, response shape, and migration order before implementation.",
    ),
    (
        "rust",
        (
            "borrow checker",
            "lifetime error",
            "ownership error",
            "unsafe rust",
            "unsafe block",
            "rust ffi",
            "rust change contract",
            "rust handoff",
            "빌림 검사기",
            "소유권 에러",
            "라이프타임 에러",
            "러스트 핸드오프",
            "언세이프 러스트",
        ),
        "operator_surface_fast_path:rust",
        "Clear Rust change request; run the unsafe/FFI/lock-free escalation check first, then prepare the ownership, error, and gate contract.",
    ),
    (
        "native-debugging",
        (
            "native debugging",
            "native binary",
            "segmentation fault",
            "segfault",
            "core dump",
            "memory corruption",
            "heap corruption",
            "stripped binary",
            "네이티브 디버깅",
            "세그폴트",
            "코어 덤프",
            "메모리 손상",
        ),
        "operator_surface_fast_path:native_debugging",
        "Clear native-binary fault or crash-debugging request; prepare competing hypotheses, distinguishing observations, and a debugger session plan.",
    ),
    (
        "accessibility-audit",
        (
            "accessibility audit",
            "wcag audit",
            "wcag check",
            "screen reader check",
            "keyboard focus check",
            "touch target check",
            "접근성 감사",
            "접근성 점검",
            "접근성 체크",
            "wcag 체크",
            "스크린리더",
            "키보드 포커스",
            "터치 타깃",
        ),
        "operator_surface_fast_path:accessibility",
        "Clear accessibility or WCAG request; prepare observed-only accessibility audit boundaries before PASS claims.",
    ),
    (
        "visual-qa",
        (
            "visual qa",
            "web qa",
            "web visual qa",
            "screenshot qa",
            "pixel qa",
            "pixel diff",
            "layout broken",
            "rendered page check",
            "visual regression",
            "화면 깨지는지",
            "스크린샷 기준",
            "픽셀 diff",
            "픽셀 차이",
            "시각 qa",
        ),
        "operator_surface_fast_path:visual_qa",
        "Clear rendered visual QA request; prepare screenshot, diff, viewport, CJK, and verdict evidence slots.",
    ),
    (
        "design-orchestration",
        (
            "design ownership",
            "handle this product design",
            "take on the design",
            "디자인 맡겨",
            "디자인 맡겨줘",
            "디자인 전체 맡겨",
            "프로덕트 디자인 맡겨",
        ),
        "operator_surface_fast_path:design_orchestration",
        "Broad design-ownership request; prepare intent, direction, lane composition, executor-neutral handoff, and observed-only visual evidence requirements.",
    ),
    (
        "web-research",
        (
            "web search",
            "web research",
            "latest sources",
            "latest evidence",
            "current sources",
            "source backed research",
            "웹서치",
            "웹 리서치",
            "최신 자료",
            "최신 근거",
            "최신 정보",
            "근거 찾아",
            "자료 조사",
            "자료 찾아",
            "자료 찾아줘",
        ),
        "operator_surface_fast_path:web_research",
        "Clear web/current-source research request; start Hermes-owned source-backed research without scoring every workflow.",
    ),
    (
        "source-finder",
        (
            "find papers datasets",
            "find papers datasets github",
            "find public presentations",
            "find arxiv link",
            "find arxiv paper",
            "paper pdf 찾아",
            "paper pdf를 찾아",
            "paper pdf 찾아서",
            "pdf 자료 찾아",
            "public pdf sources",
            "find public pdf",
            "arxiv link",
            "github oss repo",
            "github repos and public presentations",
            "자료 출처 찾아",
            "데이터셋이랑 깃허브",
            "데이터셋 찾아",
            "깃허브 오픈소스 찾아",
            "깃허브 오픈소스 저장소 찾아",
            "공개 데이터셋 찾아",
            "논문 링크 찾아",
            "논문 링크 찾아줘",
            "논문 pdf 링크 찾아",
            "arxiv 링크 찾아",
            "arxiv 링크 찾아서",
            "깃허브 repo 소스 찾아",
            "깃허브 리포 소스 찾아",
            "깃허브 저장소 찾아",
            "오픈소스 저장소 찾아",
            "깃허브 저장소 찾아서",
            "github repo 소스 찾아",
            "github repository 소스 찾아",
        ),
        "operator_surface_fast_path:source",
        "Clear source-acquisition request; scope source candidates before explanation or downstream work.",
    ),
    (
        "codebase-onboarding",
        (
            "codebase onboarding",
            "repo onboarding",
            "repository onboarding",
            "codebase tour",
            "new repo orientation",
            "understand this repo",
            "how this repo works",
            "first-read onboarding",
            "first-read onboarding path",
            "first-read repo",
            "first-read codebase",
            "repo reading path",
            "reading path for this repo",
            "레포 온보딩",
            "코드베이스 온보딩",
            "처음 보는 레포",
            "처음 보는 repo",
            "처음 보는 repository",
            "레포 구조 설명",
        ),
        "operator_surface_fast_path:codebase_onboarding",
        "Clear repo onboarding or first-read request; prepare the reading path before refresh-only codegraph work.",
    ),
    (
        "executor-runtime-readiness",
        (
            "codex issue pr",
            "codex로 이 이슈 pr",
            "codex로 이슈 pr",
            "코덱스로 이 이슈 pr",
            "코덱스로 이슈 pr",
            "코덱스로 이 이슈 pr 만들어",
        ),
        "operator_surface_fast_path:owner_choice",
        "Named-CLI issue-to-PR request; the CLI name is an owner-choice signal, so show executor readiness before delivery claims.",
    ),
    (
        "ultrawork",
        (
            "merge as friren",
            "merge with friren author",
            "friren author",
            "friren author로",
            "프리렌 author",
            "프리렌 author로",
            "프리렌 author로 머지",
            "프리렌 author로 커밋",
            "프리렌으로 머지",
            "프리렌으로 커밋",
            "improve readme",
            "update readme",
            "readme improvement",
            "리드미 개선",
            "readme 개선",
        ),
        "operator_surface_fast_path:delivery",
        "Clear delivery-cycle request; prepare ultrawork's bounded delivery capability.",
    ),
    (
        "ultraperf",
        (
            # The declared-optimization half. It was a separate rule ordered
            # before this one while `performance-goal` was the incumbent for a
            # stated metric; with that skill retired into this one (#1691)
            # there is no second incumbent left to order against, so both
            # halves open the same loop and keeping them apart would only be
            # two rules returning the same skill.
            "performance optimization",
            "optimize performance",
            "improve latency",
            "benchmark latency",
            "성능 최적화",
            "성능 개선",
            "레이턴시 개선",
            "레이턴시 최적화",
            # The discovery half.
            "performance bottleneck",
            "find the bottleneck",
            "token cost hotspot",
            "model inference hotspot",
            "inference hotspot",
            "slow ci pipeline",
            "\uc131\ub2a5 \ubcd1\ubaa9",
        ),
        "operator_surface_fast_path:ultraperf",
        "Performance-improvement request or unlocalized performance problem; open the measured inspect-and-fix loop without scoring every workflow.",
    ),
    (
        "doctor",
        (
            "did update work",
            "update worked",
            "update version unchanged",
            "version unchanged after update",
            "omh update worked",
            "omh update 했는데 잘",
            "update 했는데 잘",
            "update 했는데 버전",
            "업데이트 했는데 잘",
            "업데이트했는데 잘",
            "업데이트 했는데 버전",
            "업데이트했는데 버전",
        ),
        "operator_surface_fast_path:doctor",
        "Clear OMH setup/update health question; run diagnostics without scoring every workflow.",
    ),
    (
        "github-event-ops",
        (
            "pr opened ci failed",
            "pr opened and ci failed",
            "ci failed on pr",
            "ci failed on my pr",
            "pr opened review failed",
            "github pr ci failed",
            "pr 열렸는데 ci 실패",
            "pr이 열렸는데 ci 실패",
            "ci 실패했어 정리",
            "ci 실패 원인",
            "pr ci 실패",
        ),
        "operator_surface_fast_path:github_event",
        "Clear PR/CI event request; prepare GitHub event ops without scoring every workflow.",
    ),
    (
        "github-issue-intake",
        (
            "file this as an issue",
            "file this as a github issue",
            "file a github issue",
            "open a github issue",
            "create a github issue",
            "submit a github issue",
            "report a bug as an issue",
            "이슈로 올려줘",
            "깃허브 이슈로 올려줘",
            "깃허브 이슈 등록해줘",
            "깃허브 이슈 만들어줘",
        ),
        "operator_surface_fast_path:github_issue_intake",
        "Clear pre-creation issue filing request; prepare intake without scoring every workflow.",
    ),
    (
        "memory-new",
        (
            "memory-new",
            "new memory",
            "project memory",
            "product memory",
            "remember this project",
            "remember this product",
            "memory capture",
            "capture memory",
            "save project memory",
            "save product memory",
            "프로젝트 메모리 저장",
            "제품 메모리 저장",
            "프로젝트 기억",
            "제품 기억",
            "새 기억",
            "기억 추가",
            "메모리 캡처",
        ),
        "operator_surface_fast_path:memory_new",
        "Clear new-memory capture request; prepare a reviewed candidate without routing to existing-memory curation.",
    ),
    (
        "memory-sync",
        _MEMORY_RECALL_INCIDENT_CUES,
        "operator_surface_fast_path:memory_recall_incident",
        "Expected memory recall complaint; inspect evidence through memory-sync without authorizing a write.",
    ),
    (
        "memory-sync",
        (
            "hermes remembers incorrectly",
            "hermes remembered incorrectly",
            "hermes is remembering wrong",
            "hermes remembers this wrong",
            "hermes memory is wrong",
            "hermes가 내 기억을 잘못",
            "헤르메스가 내 기억을 잘못",
            "hermes가 기억을 잘못",
            "헤르메스가 기억을 잘못",
            "memory가 잘못 저장",
            "memory 잘못 저장",
            "메모리가 잘못 저장",
            "메모리 잘못 저장",
            "기억이 잘못 저장",
            "기억 잘못 저장",
            "내 메모리 뭐가 저장",
            "내 기억 뭐가 저장",
        ),
        "operator_surface_fast_path:memory",
        "Clear Hermes memory-context review request; prepare memory curation without scoring every workflow.",
    ),
    (
        "decision-recall",
        (
            "show rejected decisions",
            "rejected decision recall",
            "previously rejected alternatives",
            "why was this rejected",
            "거절된 결정 보여줘",
            "기각된 대안 보여줘",
        ),
        "operator_surface_fast_path:decision_recall",
        "Clear rejected-decision recall request; prepare scoped local context without promoting it to approved memory.",
    ),
    (
        "run-efficiency",
        (
            "show the local run efficiency report",
            "run efficiency report",
            "local run efficiency",
            "context utilization report",
            "실행 효율 리포트",
            "로컬 실행 효율",
        ),
        "operator_surface_fast_path:run_efficiency",
        "Clear local run-efficiency request; prepare a report from the supplied timings and context budget plus Hermes' recorded usage for a named session, with provider, billing, and cron not observed.",
    ),
    (
        "external-connector-readiness",
        (
            "memory provider readiness",
            "memory provider posture",
            "memory provider lifecycle",
            "memory provider adoption",
            "memory provider retention",
            "memory provider portability",
            "memory provider sync failure",
            "switch memory provider",
            "switching memory providers",
            "disable memory provider",
            "delete provider memory",
            "export memory provider data",
        ),
        "operator_surface_fast_path:memory_provider_lifecycle",
        "Clear memory-provider lifecycle request; assess isolation, hooks, retention, deletion, export, and switching before the provider is enabled or removed.",
    ),
    (
        "provider-profile-posture",
        (
            "prepare provider profile posture",
            "provider profile posture",
            "provider profile readiness",
            "connector profile posture",
            "공급자 프로필 상태 준비",
            "커넥터 프로필 상태",
        ),
        "operator_surface_fast_path:provider_profile_posture",
        "Clear provider-profile posture request; prepare metadata-only readiness without secret access or provider calls.",
    ),
    (
        "executor-runtime-readiness",
        (
            "open in codex",
            "open codex",
            "start codex session",
            "create codex session",
            "open in claude code",
            "start claude code session",
            "create claude code session",
            "claude code connected",
            "codex로 열어줘",
            "codex로 새 세션",
            "codex로 지금 작업 열어",
            "codex로 현재 작업 열어",
            "codex 세션 열어",
            "codex 세션 열고",
            "codex 새 세션",
            "codex 세션 켜",
            "codex 세션 시작",
            "codex 세션 만들어",
            "코덱스 세션 열어",
            "코덱스 세션 열고",
            "코덱스 새 세션",
            "코덱스 세션 켜",
            "코덱스 세션 시작",
            "코덱스 세션 만들어",
            "코덱스로 열어줘",
            "코덱스로 새 세션",
            "코덱스로 지금 작업 열어",
            "코덱스로 현재 작업 열어",
            "코덱스로 현재 작업 이어서",
            "코덱스로 지금 작업 이어서",
            "claude code로 이어서",
            "claude code로 새 세션",
            "claude code로 지금 작업 열어",
            "claude code로 현재 작업 열어",
            "claude code 세션 시작",
            "claude code 연결",
            "claude code 세션 연결",
            "claude code 세션 연결해서",
            "클로드 코드 연결",
            "클로드 코드 세션 연결",
            "클로드 코드 세션 연결해서",
            "클로드 코드로 이어서",
            "클로드 코드로 새 세션",
            "클로드 코드로 지금 작업 열어",
            "클로드 코드로 현재 작업 열어",
            "클로드 코드 세션 시작",
            "코딩 에이전트 뭘로 설정",
            "코딩 에이전트 뭐로 설정",
            "coding agent configured",
            "coding agent setting",
        ),
        "operator_surface_fast_path:executor",
        "Clear coding-agent readiness request; show the selected executor/runtime path without scoring every workflow.",
    ),
    (
        "materials-package",
        (
            "materials-package",
            "material package",
            "make a ppt",
            "make slides",
            "turn into slides",
            "make a deck",
            "slide deck",
            "speaker notes",
            "spreadsheet dashboard",
            "summary tab",
            "export to pdf and ppt",
            "ppt 만들어줘",
            "발표자료로 만들어줘",
            "발표 자료로 만들어줘",
            "발표용 pptx",
            "발표자 노트",
            "엑셀을 월간 보고서",
            "엑셀 파일로 kpi 대시보드",
            "차트랑 요약 탭",
            "pdf랑 ppt",
        ),
        "operator_surface_fast_path:materials",
        "Clear materials or document-package request; prepare the file/package workflow without scoring every workflow.",
    ),
    (
        "command-operator",
        (
            "command operator",
            "terminal command",
            "terminal task",
            "shell command",
            "shell task",
            "cli command",
            "command execution",
            "run command",
            "run this command",
            "execute command",
            "execute this command",
            "run npm test",
            "run tests",
            "npm test",
            "pnpm test",
            "bun test",
            "uv run",
            "python -m unittest",
            "pytest",
            "make test",
            "cargo test",
            "go test",
            "summarize command output",
            "터미널 명령",
            "터미널에서",
            "셸 명령",
            "쉘 명령",
            "명령 실행",
            "명령어 실행",
            "실행 준비",
            "npm test 실행",
            "테스트 실행",
            "결과 요약",
        ),
        "operator_surface_fast_path:command_operator",
        "Clear terminal/CLI command request; prepare command scope, safety gates, cwd, timeout, and observed-result boundaries without scoring every workflow.",
    ),
    (
        "connector-operator",
        (
            "connector operator",
            "external app action",
            "external connector action",
            "send an email",
            "send the email",
            "send email",
            "email customer",
            "gmail draft",
            "gmail send",
            "create linear ticket",
            "create linear issue",
            "linear ticket",
            "linear issue",
            "update linear",
            "jira ticket",
            "jira issue",
            "create jira issue",
            "open jira ticket",
            "notion page",
            "update notion",
            "crm update",
            "calendar invite",
            "google calendar",
            "send slack dm",
            "slack dm",
            "discord dm",
            "post to discord",
            "post to slack",
            "discord post",
            "slack post",
            "connector action",
            "이메일 보내",
            "이메일 발송",
            "메일 보내",
            "gmail 초안",
            "linear ticket",
            "linear 티켓",
            "linear 이슈",
            "jira 티켓",
            "jira 이슈",
            "notion 페이지",
            "노션 페이지",
            "캘린더 초대",
            "외부 앱",
            "외부 커넥터",
        ),
        "operator_surface_fast_path:connector_operator",
        "Clear external app or SaaS connector action request; prepare provider, auth, target, payload, confirmation, and observed-result boundaries without scoring every workflow.",
    ),
    (
        "live-info-operator",
        (
            "live info operator",
            "live information",
            "weather today",
            "current weather",
            "weather forecast",
            "stock price",
            "crypto price",
            "btc price",
            "exchange rate",
            "sports score",
            "game score",
            "time zone",
            "timezone",
            "time in",
            "map directions",
            "directions to",
            "near me",
            "traffic now",
            "오늘 날씨",
            "현재 날씨",
            "날씨 예보",
            "주가",
            "코인 가격",
            "환율",
            "스포츠 점수",
            "경기 결과",
            "시간대",
            "현재 시간",
            "지도",
            "길찾기",
        ),
        "operator_surface_fast_path:live_info",
        "Clear live information lookup request; prepare provider, freshness, units, source-quality, and observed-result boundaries without scoring every workflow.",
    ),
    (
        "content-operator",
        (
            "content operator",
            "content workflow",
            "writing workflow",
            "publish-ready writing",
            "publish ready writing",
            "release notes",
            "release note draft",
            "newsletter draft",
            "customer announcement",
            "customer copy",
            "product copy",
            "landing page copy",
            "social post draft",
            "linkedin launch post",
            "linkedin post",
            "email draft",
            "draft an email",
            "rewrite for executives",
            "summarize for customers",
            "style guide rewrite",
            "audience and tone",
            "tone of voice",
            "콘텐츠 오퍼레이터",
            "글쓰기 워크플로",
            "릴리즈 노트",
            "릴리즈노트",
            "뉴스레터 초안",
            "고객 공지문",
            "고객 공지",
            "고객용 요약",
            "메일 초안",
            "이메일 초안",
            "채널별 톤",
            "문체 가이드",
        ),
        "operator_surface_fast_path:content_operator",
        "Clear quality-controlled content request; prepare source scope, audience, tone, review, hallucination, and output-evidence boundaries without scoring every workflow.",
    ),
    (
        "media-input-operator",
        (
            "media input operator",
            "media input",
            "audio transcription",
            "audio transcript",
            "transcribe audio",
            "transcribe this audio",
            "meeting recording",
            "recording transcript",
            "video transcript",
            "youtube summary",
            "youtube video",
            "summarize youtube",
            "summarize this youtube",
            "video summary",
            "summarize this video",
            "ocr image",
            "image ocr",
            "photo ocr",
            "picture ocr",
            "graphic ocr",
            "screenshot ocr",
            "ocr this image",
            "ocr receipt image",
            "ocr this receipt image",
            "receipt ocr",
            "receipt image ocr",
            "receipt text from image",
            "receipt fields from image",
            "receipt image extraction",
            "receipt image text",
            "receipt image fields",
            "parse receipt image",
            "receipt image parse",
            "receipt image into fields",
            "image text extraction",
            "extract text from image",
            "extract text from this image",
            "screenshot text extraction",
            "extract text from screenshot",
            "extract text from this screenshot",
            "screenshot to text",
            "with timestamps",
            "clip summary",
            "podcast summary",
            "webinar summary",
            "오디오 전사",
            "음성 전사",
            "회의 녹음",
            "녹음 요약",
            "영상 요약",
            "유튜브 요약",
            "youtube 요약",
            "이미지 ocr",
            "이미지 OCR",
            "이미지 텍스트 추출",
            "이미지에서 텍스트 추출",
            "영수증 ocr",
            "영수증 OCR",
            "영수증 이미지 ocr",
            "영수증 이미지 OCR",
            "스크린샷 텍스트 추출",
            "스크린샷에서 텍스트 추출",
            "타임스탬프",
            "타임라인 요약",
        ),
        "operator_surface_fast_path:media_input",
        "Clear media input request; prepare source, permission, extraction, transcript, timestamp, and observed-result boundaries without scoring every workflow.",
    ),
    (
        "data-analysis",
        (
            "analyze this csv",
            "analyze csv",
            "csv analysis",
            "csv data analysis",
            "analyze json",
            "json analysis",
            "json log analysis",
            "log analysis",
            "analyze logs",
            "summarize anomalies",
            "anomalies by segment",
            "trend analysis",
            "segment analysis",
            "schema check",
            "column analysis",
            "table into a chart",
            "table to chart",
            "chart with an executive summary",
            "spreadsheet delta analysis",
            "revenue deltas",
            "cohort analysis",
            "cohorts and retention",
            "retention analysis",
            "csv 매출 데이터를 분석",
            "데이터 분석",
            "데이터를 분석",
            "csv 분석",
            "json 로그를 분석",
            "json 분석",
            "로그 분석",
            "오류 패턴",
            "이상치",
            "추세를 요약",
            "추세 분석",
            "컬럼 분석",
            "매출 표",
            "전환율 델타",
            "차트 요약",
        ),
        "operator_surface_fast_path:data_analysis",
        "Clear supplied data/table/log analysis request; prepare dataset scope, method, and evidence boundaries without scoring every workflow.",
    ),
    (
        "workspace-file-operator",
        (
            "list files",
            "list folder",
            "list directory",
            "find local files",
            "search files in folder",
            "organize files",
            "organize folder",
            "move old pdfs",
            "move files",
            "copy files",
            "rename files",
            "delete files",
            "remove files",
            "archive files",
            "downloads folder file cleanup",
            "reports folder",
            "folder cleanup",
            "file cleanup",
            "다운로드 폴더 파일 정리",
            "다운로드 폴더 정리",
            "폴더 파일 정리",
            "파일 정리해줘",
            "파일 삭제 전 확인",
            "오래된 zip 삭제",
            "파일 이동",
            "파일 복사",
            "파일 이름 변경",
            "디렉터리 목록",
        ),
        "operator_surface_fast_path:workspace_file",
        "Clear local file or folder operation request; prepare path scope and destructive-operation boundaries without scoring every workflow.",
    ),
    (
        "workspace-audit",
        (
            "workspace audit",
            "audit this workspace",
            "workspace inventory",
            "agent workspace audit",
            "prompts skills plugins hooks",
            "skills prompts plugins hooks",
            "prompt skill plugin hook inventory",
            "워크스페이스 감사",
            "워크스페이스 점검",
            "스킬 프롬프트 플러그인 훅",
            "프롬프트 스킬 플러그인 훅",
        ),
        "operator_surface_fast_path:workspace_audit",
        "Clear workspace inventory or audit request; prepare read-only surface mapping before repair or mutation.",
    ),
    (
        "agent-evaluation",
        (
            "agent evaluation",
            "agent eval",
            "compare agent outputs",
            "compare codex and claude",
            "compare codex vs claude",
            "same task rubric",
            "rubric and metrics",
            "executor benchmark",
            "에이전트 평가",
            "에이전트 비교",
            "codex와 claude code를 같은",
            "코덱스와 클로드 코드를 같은",
            "루브릭과 메트릭",
        ),
        "operator_surface_fast_path:agent_evaluation",
        "Clear executor or agent evaluation request; prepare reproducible tasks, rubric, metrics, and evidence boundaries.",
    ),
    (
        "rules-distill",
        (
            "rules distill",
            "rule candidates",
            "agents.md rule candidates",
            "add to agents.md",
            "repeated failure into rules",
            "distill repeated lessons",
            "반복 실수",
            "규칙 후보",
            "agents.md 규칙",
            "agent.md 규칙",
            "스킬 규칙 후보",
            "반복 원칙 후보",
        ),
        "operator_surface_fast_path:rules_distill",
        "Clear request to turn repeated lessons into reviewed rules; prepare candidates without mutating guidance automatically.",
    ),
    (
        "harness-session-inventory",
        (
            "harness session inventory",
            "session inventory",
            "session adapter",
            "session adapters",
            "mcp inventory",
            "mcp config inventory",
            "mcp drift",
            "harness drift",
            "connector drift",
            "worktree inventory",
            "worktree lifecycle",
            "operator inventory",
            "control pane inventory",
            "codex session inventory",
            "claude code session inventory",
            "세션 인벤토리",
            "하네스 세션",
            "하네스 드리프트",
            "mcp 인벤토리",
            "mcp 설정 드리프트",
            "워크트리 인벤토리",
            "커넥터 드리프트",
        ),
        "operator_surface_fast_path:harness_inventory",
        "Clear harness/session/MCP inventory request; prepare the drift-aware inventory without scoring every workflow.",
    ),
    (
        "context-budget-review",
        (
            "context-budget-review",
            "context budget review",
            "context budget",
            "token budget review",
            "token budget",
            "prompt budget",
            "context compaction",
            "compact context",
            "summarization checkpoint",
            "budget this task",
            "컨텍스트 예산",
            "토큰 예산",
            "컨텍스트 압축",
            "요약 체크포인트",
        ),
        "operator_surface_fast_path:context_budget",
        "Clear context or token budget request; prepare the context budget review without treating token burn as agent failure.",
    ),
    (
        "instinct-ledger",
        (
            "instinct-ledger",
            "instinct ledger",
            "project instincts",
            "project-scoped instincts",
            "project scoped instincts",
            "global instincts",
            "instinct review",
            "instinct candidate",
            "instinct candidates",
            "instinct promotion",
            "promote instinct",
            "promote learning",
            "confidence scored learning",
            "confidence-scored learning",
            "project learning patterns",
            "cross-project learning",
            "export instincts",
            "import instincts",
            "학습 본능",
            "프로젝트별 학습",
            "프로젝트 스코프 학습",
            "전역 학습 승격",
            "학습 승격",
            "학습 패턴 승격",
            *_INSTINCT_LEDGER_HISTORY_PHRASES,
        ),
        "operator_surface_fast_path:instinct_ledger",
        "Clear project/global instinct learning request; prepare scoped instinct candidates without automatic hooks, writes, or promotion.",
    ),
    (
        "agent-debug",
        (
            "agent-debug",
            "agent debug",
            "agent debugging",
            "agent introspection",
            "agent self-debug",
            "agent failure capture",
            "agent run stuck",
            "agent loop failure",
            "agent looping",
            "looping agent",
            # The #1799 incident observables. "Agent" alone also names a
            # person (a travel, insurance, or real estate agent), so each
            # phrase carries what makes it an agent run: a tool call, turns,
            # a compaction, a goal handed to "it", or the words "agent run".
            "agent keep looping on the same tool",
            "agent keeps looping on the same tool",
            "agent keeps redoing work across turns",
            "agent keep redoing work across turns",
            "agent drifted from the goal i gave it",
            "agent drifted away from the goal i gave it",
            "agent run drifted from its goal",
            "agent goal drift",
            "agent lost context after compaction",
            "agent forgot the plan after compaction",
            "agent run cost so",
            "agent run used so many",
            "agent run burned so many",
            "tool retry loop",
            "repeated tool calls",
            "repeating the same command",
            "agent context drift",
            "prompt drift",
            "agent token burn",
            "agent burning tokens",
            "agent stopped",
            "agent stuck",
            "agent가 왜",
            "agent 멈",
            "에이전트 디버그",
            "에이전트 실패",
            "에이전트가 왜",
            "에이전트 멈",
            "에이전트 반복 실패",
            "반복 실패",
            "도구 반복",
            "컨텍스트 드리프트",
            "토큰 낭비",
        ),
        "operator_surface_fast_path:agent_debug",
        "Clear stuck, looping, or drifting agent-run request; prepare failure capture and contained recovery guidance without hidden reset.",
    ),
    (
        "skill-scout",
        (
            "skill-scout",
            "skill scout",
            "skill candidate",
            "skill candidate search",
            "skill discovery",
            "find a skill",
            "find skills",
            "top skills",
            "popular skills",
            "famous hermes skills",
            "useful hermes skills",
            "hermes skills/plugin",
            "skills/plugin",
            "agentskills.io top skills",
            *SKILL_SCOUT_CANDIDATE_ALIAS_PHRASES,
            "markdown skill",
            "is there a skill",
            "existing skill",
            "fork a skill",
            "extend a skill",
            "create skill after search",
            "new skill search",
            "skill adoption",
            "스킬 스카우트",
            "스킬 후보",
            "스킬 찾기",
            "스킬 검색",
            "스킬 만들기 전",
            "유명한 hermes skills",
            "유명한 hermes skill",
            "유용한 hermes skills",
            "스킬 플러그인 후보",
            "플러그인 찾아",
            "플러그인 비교",
            "없는 것 설치할지 비교",
            "기존 스킬",
        ),
        "operator_surface_fast_path:skill_scout",
        "Clear skill candidate search-before-creation request; prepare a scout report without installing, copying, or trusting candidates.",
    ),
    (
        "skill-health",
        (
            "skill-health",
            "skill health",
            "skill portfolio health",
            "skill health dashboard",
            "skill dashboard",
            "skill portfolio dashboard",
            "skill failure pattern dashboard",
            "pending skill amendments",
            "스킬 헬스",
            "스킬 상태",
            "스킬 대시보드",
            "스킬 실패 패턴",
            "스킬 보류 수정",
        ),
        "operator_surface_fast_path:skill_health",
        "Clear skill portfolio health request; prepare the dashboard without treating it as install repair or automatic skill mutation.",
    ),
    (
        "automation-blueprint",
        (
            "automate this",
            "automate workflow",
            "daily digest automation",
            "prepare a daily digest",
            "send a daily digest",
            "매일 아침 리서치 요약",
            "매일 아침 경쟁사 뉴스",
            "매일 아침 뉴스 요약",
            "매일아침 리서치 요약",
            "매일아침 경쟁사 뉴스",
            "아침마다 리서치 요약을 보내",
            "아침마다 뉴스 요약을 보내",
            "내일 아침마다 요약",
            "요약을 보내게",
            "자동화해줘",
            "자동화 해줘",
            "자동화하는 흐름",
        ),
        "operator_surface_fast_path:automation",
        "Clear automation request; prepare the scheduled-ops blueprint without scoring every workflow.",
    ),
    (
        "agent-board",
        (
            "multiple hermes agents",
            "multiple hermes profiles",
            "multi agent topology",
            "target topology",
            "agent topology",
            "hermes agent 여러",
            "헤르메스 agent 여러",
            "헤르메스 에이전트 여러",
            "에이전트가 한개가 아니라 여러개",
            "에이전트가 한 개가 아니라 여러 개",
            "agent가 한개가 아니라 여러개",
            "agent가 한 개가 아니라 여러 개",
        ),
        "operator_surface_fast_path:agent_board",
        "Clear multi-Hermes-agent topology request; prepare the board/status contract without scoring every workflow.",
    ),
)

_AI_USABILITY_RESEARCH_CUE_GROUPS = (
    ("ai agent", "ai agents", "agentic", "ai 에이전트", "에이전트"),
    ("usability", "user experience", "ux", "onboarding", "사용성", "사용자 경험", "온보딩"),
    ("current sources", "latest evidence", "source-backed", "web research", "최신 근거", "최신 자료", "출처", "웹 리서치"),
)


def _operator_surface_fast_path_decision(
    message: str,
    *,
    routing_message: str,
    query: RoutingQuery,
    source: str,
    min_confidence: str,
    allow_explicit_skill: bool = False,
    only_skill: str | None = None,
) -> ChatRouteDecision | None:
    if _has_explicit_invocation_prefix(routing_message):
        return None
    if not allow_explicit_skill and explicit_skill_invocation(routing_message):
        return None
    if _is_narration_not_request(routing_message):
        return None
    match = _ai_usability_research_fast_path_match(routing_message) if only_skill is None else None
    if match is None:
        match = _operator_surface_fast_path_match(routing_message, only_skill=only_skill)
    if match is None:
        return None
    selected_skill, phrase, marker, reason = match
    if only_skill is not None and selected_skill != only_skill:
        return None
    # The fast path matched a phrase the scorer would have withdrawn the skill
    # for ("what is media input on an old VCR"); see `EVERYDAY_SENSE_PHRASES`
    # in `policy.py`.
    if query.everyday_sense_withheld(selected_skill):
        return None
    if selected_skill == "ralplan" and _is_fast_plain_direct_answer_question(routing_message):
        return None
    # The three technical-domain lanes fire on domain vocabulary ("borrow
    # checker", "segfault", "rest api design"), and that vocabulary is also how
    # people ask what the term means. A definition question is an answer, not a
    # workflow, so the same guard `ralplan` uses applies here.
    if selected_skill in _DOMAIN_LANE_FAST_PATH_SKILLS and _is_domain_lane_concept_question(routing_message):
        return None
    if selected_skill in ("research", "web-research", "toolbelt-readiness") and _hermes_setup_guide_requested(
        normalized_phrase(prepare_routing_text(routing_message).scoring_text)
    ):
        return None
    if selected_skill == "paper-learning" and (
        _is_paper_learning_citation_research_request(routing_message)
        or _is_paper_learning_materials_request(routing_message)
    ):
        return None
    # A sibling's cue inside a long-document phrase hands the message to
    # scoring, where the guard order (paper, materials, media) decides.
    if selected_skill == "long-document-reading" and _is_long_document_sibling_request(routing_message):
        return None
    if selected_skill == "command-operator" and _is_command_operator_failure_or_coding_request(routing_message):
        return None
    if selected_skill == "materials-package" and not asks_to_produce_materials(
        normalized_phrase(routing_message), routing_message.isascii()
    ):
        return None
    if selected_skill == "connector-operator" and _is_connector_operator_setup_or_gateway_request(routing_message):
        return None
    # "turn Linear issue ENG-42 into a PR" and "turn the meeting transcript into Linear issues" name a
    # tracker phrase this fast path holds; the work they ask for is app-work-intake's and operating-rhythm's,
    # which scoring reaches through their guards; applying a template to a bot "for our linear issues" is
    # bot-template's. "ping me when a Linear issue is assigned to me" holds it too,
    # but it asks for a monitor recipe, not a connector action.
    if selected_skill == "connector-operator" and (
        _app_work_or_meeting_issues_applies(routing_message)
        or monitor_trigger_guard_applies(normalized_phrase(prepare_routing_text(routing_message).scoring_text))
    ):
        return None
    if selected_skill == "live-info-operator" and _is_live_info_operator_setup_or_research_request(routing_message):
        return None
    if selected_skill == "content-operator" and _is_content_operator_research_connector_or_materials_request(routing_message):
        return None
    if selected_skill == "skill-scout" and _is_installed_skill_repair_request(routing_message):
        selected_skill = "doctor"
        phrase = "installed skill repair"
        marker = "operator_surface_fast_path:doctor"
        reason = "Installed skill setup or repair request; run diagnostics instead of scouting new candidates."
    if selected_skill == "skill-scout" and _has_skill_scout_candidate_alias(
        routing_message
    ) and not _is_skill_scout_candidate_alias_intent(routing_message):
        return None
    # A page, snapshot, or archive noun reaches the browser and workspace
    # operator fast paths on its own; an as-of question about that page is a
    # research question whose historical claims need capture receipts, so it
    # falls through to scoring where the point-in-time guard ranks the
    # research lanes.
    point_in_time_web = _point_in_time_web_intent(routing_message)
    if point_in_time_web and selected_skill not in ("research", "web-research"):
        return None
    preempting_skills = (
        _web_research_preempting_skills(routing_message)
        if selected_skill in ("research", "web-research")
        else ("source-finder", "toolbelt-readiness")
    )
    preempting_guard = _operator_surface_preempting_guard(
        selected_skill,
        routing_message,
        preempting_skills=preempting_skills,
    )
    if preempting_guard is not None:
        return _routing_guard_fast_path_decision(
            preempting_guard,
            message=message,
            source=source,
            min_confidence=min_confidence,
        )
    selected_harness = primary_harness_for_skill(selected_skill)
    definition = _skill_definition_by_name(selected_skill)
    extra_markers = _operator_surface_extra_markers(selected_skill, phrase)
    if point_in_time_web:
        extra_markers = (*extra_markers, POINT_IN_TIME_WEB_GUARD.matched_label)
    matched = (marker, *extra_markers, _operator_surface_phrase_marker(marker, phrase))
    score = _operator_surface_score(selected_skill, extra_markers)
    why = _operator_surface_reason(reason, extra_markers)
    recommendation = recommendation_for_definition(
        definition,
        message,
        matched=matched,
        score=score,
        why=why,
    )
    route_next_action = ""
    if "guard:merge_author_constraint" in extra_markers:
        route_next_action = "show_coding_handoff_status"
        recommendation = {**recommendation, "next_action": route_next_action}
    workflow_route_plan = None
    if _operator_surface_needs_route_plan(selected_skill, extra_markers, routing_message):
        route_plan_recommendations = _operator_surface_route_plan_recommendations(
            recommendation,
            selected_skill=selected_skill,
            extra_markers=extra_markers,
            message=message,
        )
        workflow_route_plan = build_workflow_route_plan(
            message,
            route_plan_recommendations,
            selected_skill=selected_skill,
            action="dispatch",
        )
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="dispatch",
        selected_skill=selected_skill,
        selected_harness=selected_harness,
        candidate_skill=selected_skill,
        candidate_harness=selected_harness,
        confidence="high",
        score=score,
        threshold=min_confidence,
        explicit=False,
        ambiguous=False,
        reason=why,
        clarification="",
        routing_prompt=_routing_prompt("dispatch", selected_skill, selected_skill, why, message),
        task_card=None,
        workflow_route_plan=workflow_route_plan,
        learning_candidate_card=None,
        recommendations=(recommendation,),
        route_next_action=route_next_action,
    )


def _ai_usability_research_fast_path_match(message: str) -> tuple[str, str, str, str] | None:
    text = _fast_path_text(message)
    compact = _fast_path_compact(text)
    tokens = routing_tokens(text)
    if not all(any(_ai_usability_research_cue_matches(cue, text, compact, tokens) for cue in cues) for cues in _AI_USABILITY_RESEARCH_CUE_GROUPS):
        return None
    return (
        "research",
        "ai usability research",
        "operator_surface_fast_path:ai_usability_research",
        "Clear AI-agent usability research request; start Hermes-owned source-backed research with usability limits visible.",
    )


def _ai_usability_research_cue_matches(cue: str, text: str, compact: str, tokens: set[str]) -> bool:
    normalized = _fast_path_text(cue)
    return normalized in tokens if normalized == "ux" else normalized in text or _fast_path_compact(normalized) in compact


def _point_in_time_web_intent(message: str) -> bool:
    normalized = normalized_phrase(prepare_routing_text(message).scoring_text)
    return point_in_time_web_guard_applies(normalized, routing_tokens(normalized))


def _web_research_preempting_skills(message: str) -> tuple[str, ...]:
    routing_text = prepare_routing_text(message)
    return tuple(
        guard.preferred_skills[0]
        for guard in active_routing_guard_rules(normalized_phrase(routing_text.scoring_text), routing_tokens(normalized_phrase(routing_text.scoring_text)))
        if guard.preferred_skills and guard.preferred_skills[0] not in ("research", "web-research")
    )


def _operator_surface_fast_path_match(
    message: str,
    *,
    only_skill: str | None = None,
) -> tuple[str, str, str, str] | None:
    text = _fast_path_text(message)
    compact = _fast_path_compact(text)
    for skill, phrase, normalized_pattern, normalized_compact, marker, reason in _operator_surface_fast_path_patterns():
        if only_skill is not None and skill != only_skill:
            continue
        if skill == "live-info-operator" and normalized_pattern == "환율" and "전환율" in text:
            continue
        # "at the same time instead" holds "time in", as a word it does not say.
        if skill == "live-info-operator" and normalized_pattern == "time in" and not phrase_is_spoken(text, "time in"):
            continue
        if skill == "memory-new" and _memory_new_scope_overroutes_curation(text):
            continue
        if skill == "instinct-ledger" and not _instinct_ledger_history_phrase_spoken(text, phrase):
            continue
        if marker == "operator_surface_fast_path:memory_recall_incident":
            if contains_cue_phrase(message, (phrase,)):
                return skill, phrase, marker, reason
            continue
        if normalized_pattern in text or (normalized_compact and normalized_compact in compact):
            return skill, phrase, marker, reason
    return None


@lru_cache(maxsize=1)
def _memory_new_scope_fast_path_phrases() -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    return (
        tuple(_fast_path_text(phrase) for phrase in MEMORY_NEW_CAPTURE_PHRASES),
        tuple(_fast_path_text(phrase) for phrase in MEMORY_NEW_SCOPE_PHRASES),
        tuple(_fast_path_text(phrase) for phrase in MEMORY_CURATION_INTENT_PHRASES),
    )


def _memory_new_scope_overroutes_curation(text: str) -> bool:
    """Fast-path twin of `policy.memory_new_scope_overroutes_curation`.

    The fast path matches in `_fast_path_text` space (NFC + casefold), which is not the
    fold space `policy._contains_phrase` uses, so the shared vocabulary is re-normalized
    here rather than calling across normalization boundaries.
    """
    capture, scope, intent = _memory_new_scope_fast_path_phrases()
    if any(phrase and phrase in text for phrase in capture):
        return False
    return any(phrase and phrase in text for phrase in scope) and any(
        phrase and phrase in text for phrase in intent
    )


def _operator_surface_preempting_guard(
    selected_skill: str,
    message: str,
    *,
    preempting_skills: tuple[str, ...],
) -> Any | None:
    routing_text = prepare_routing_text(message)
    normalized_query = normalized_phrase(routing_text.scoring_text)
    if selected_skill == "skill-scout" and _is_skill_scout_candidate_alias_intent(normalized_query):
        return None
    query_tokens = routing_tokens(normalized_query)
    # An explicit pre-creation filing request owns its lane: generic setup or
    # source readiness guards must not preempt the intake fast path.
    if selected_skill == "github-issue-intake" and _github_issue_intake_guard_applies(normalized_query, query_tokens):
        return None
    for guard in active_routing_guard_rules(normalized_query, query_tokens):
        if not guard.preferred_skills:
            continue
        preferred_skill = guard.preferred_skills[0]
        if preferred_skill == selected_skill:
            continue
        if preferred_skill in preempting_skills:
            return guard
    return None


def _has_skill_scout_candidate_alias(query: str) -> bool:
    normalized_query = normalized_phrase(query)
    return any(normalized_phrase(phrase) in normalized_query for phrase in SKILL_SCOUT_CANDIDATE_ALIAS_PHRASES)


def _is_skill_scout_candidate_alias_intent(query: str) -> bool:
    normalized_query = normalized_phrase(query)
    return (
        any(normalized_phrase(phrase) in normalized_query for phrase in SKILL_SCOUT_CANDIDATE_ALIAS_PHRASES)
        and any(normalized_phrase(phrase) in normalized_query for phrase in SKILL_SCOUT_CANDIDATE_INTENT_PHRASES)
        and not any(normalized_phrase(phrase) in normalized_query for phrase in SKILL_SCOUT_CANDIDATE_BLOCKER_PHRASES)
    )


@lru_cache(maxsize=1)
def _operator_surface_fast_path_patterns() -> tuple[tuple[str, str, str, str, str, str], ...]:
    patterns: list[tuple[str, str, str, str, str, str]] = []
    for skill, phrases, marker, reason in _OPERATOR_SURFACE_FAST_PATH_RULES:
        for phrase in phrases:
            normalized_phrase = _fast_path_text(phrase)
            if normalized_phrase:
                patterns.append((skill, phrase, normalized_phrase, _fast_path_compact(normalized_phrase), marker, reason))
    return tuple(patterns)


def _operator_surface_extra_markers(skill: str, phrase: str) -> tuple[str, ...]:
    normalized = _fast_path_text(phrase)
    if skill == "ultrawork":
        if any(marker in normalized for marker in ("friren", "프리렌", "author", "merge", "머지", "커밋")):
            return ("guard:coding_handoff_status", "guard:merge_author_constraint")
    if skill == "img-summary":
        return ("guard:img_summary",)
    if skill == "paper-learning":
        return ("guard:paper_learning",)
    if skill == "long-document-reading":
        return ("guard:long_document_reading",)
    if skill == "doctor":
        return ("guard:doctor_health", "guard_fast_path:doctor_health_before_skill_catalog")
    if skill == "github-event-ops":
        return ("guard:github_event_ops",)
    if skill == "github-issue-intake":
        return ("guard:github_issue_intake",)
    if skill == "memory-new":
        return ("guard:memory_new", "guard_fast_path:memory_new_before_existing_memory_curation")
    if skill == "memory-sync":
        return ("guard:memory_curation", "guard_fast_path:memory_curation_before_generic_clarification")
    if skill == "external-connector-readiness":
        return (
            "guard:memory_provider_lifecycle",
            "guard_fast_path:memory_provider_lifecycle_before_toggle_or_file_operation",
        )
    if skill == "executor-runtime-readiness":
        return ("guard:executor_runtime_readiness",)
    if skill == "harness-session-inventory":
        return ("guard:harness_session_inventory",)
    if skill == "workspace-file-operator":
        return ("guard:workspace_file_operator",)
    if skill == "command-operator":
        return ("guard:command_operator",)
    if skill == "connector-operator":
        return ("guard:connector_operator",)
    if skill == "live-info-operator":
        return ("guard:live_info_operator",)
    if skill == "content-operator":
        return ("guard:content_operator",)
    if skill == "media-input-operator":
        return ("guard:media_input",)
    if skill == "data-analysis":
        return ("guard:data_analysis",)
    if skill == "context-budget-review":
        return ("guard:context_budget",)
    if skill == "agent-debug":
        return ("guard:agent_debug",)
    if skill == "instinct-ledger":
        return ("guard:instinct_ledger",)
    if skill == "skill-scout":
        return ("guard:skill_scout",)
    if skill == "skill-health":
        return ("guard:skill_health",)
    if skill != "ralplan":
        return ()
    if any(marker in normalized for marker in ("safe", "safely", "안전", "सुरक्षित")):
        markers = ["guard:safe_feature_change"]
        if "안전" in normalized:
            markers.append("locale:ko:safe_feature")
        if "सुरक्षित" in normalized:
            markers.append("locale:hi:safe_feature")
        return tuple(markers)
    if any(marker in normalized for marker in ("risk", "risky", "위험")):
        return ("guard:risky_refactor_before_cleanup",)
    return ()


def _is_installed_skill_repair_request(message: str) -> bool:
    normalized = _fast_path_text(message)
    if not any(marker in normalized for marker in ("skill", "스킬")):
        return False
    if any(
        marker in normalized
        for marker in (
            "skill-scout",
            "skill scout",
            "skill candidate",
            "skill candidates",
            "skill discovery",
            "find a skill",
            "find skills",
            "fork a skill",
            "extend a skill",
            "create skill",
            "before building",
            "before we create",
            "candidate search",
            "skill adoption",
            "스킬 후보",
            "스킬 찾기",
            "스킬 검색",
            "만들기 전",
            "만들지 결정",
        )
    ):
        return False
    repair_hit = any(
        marker in normalized
        for marker in (
            "fix",
            "repair",
            "broken",
            "broke",
            "failed",
            "failure",
            "error",
            "missing",
            "not working",
            "does not work",
            "doesn't work",
            "안 돼",
            "안돼",
            "안되",
            "고장",
            "깨",
            "실패",
            "오류",
            "수리",
            "복구",
            "문제",
        )
    )
    install_hit = any(
        marker in normalized
        for marker in (
            "install",
            "installed",
            "setup",
            "registration",
            "registered",
            "load",
            "loaded",
            "설치",
            "셋업",
            "등록",
            "로드",
        )
    )
    return repair_hit and install_hit


def _is_paper_learning_citation_research_request(message: str) -> bool:
    normalized = _fast_path_text(message)
    return (
        "citation" in normalized
        and any(marker in normalized for marker in ("verify", "validate", "check", "검증", "확인"))
    )


def _is_long_document_sibling_request(message: str) -> bool:
    from .policy import _LONG_DOCUMENT_BLOCKER_PHRASES, _LONG_DOCUMENT_BLOCKER_TOKENS

    routing_text = prepare_routing_text(message)
    normalized_query = normalized_phrase(routing_text.scoring_text)
    if any(normalized_phrase(phrase) in normalized_query for phrase in _LONG_DOCUMENT_BLOCKER_PHRASES):
        return True
    return bool(_LONG_DOCUMENT_BLOCKER_TOKENS & routing_tokens(normalized_query))


def _is_paper_learning_materials_request(message: str) -> bool:
    normalized = _fast_path_text(message)
    return any(
        marker in normalized
        for marker in (
            "make a ppt",
            "make a deck",
            "as a deck",
            "export a pdf",
            "export to pdf",
            "package it as a pdf",
            "ppt",
            "deck",
            "발표자료",
            "발표 자료",
        )
    )


def _is_command_operator_failure_or_coding_request(message: str) -> bool:
    normalized = _fast_path_text(message)
    if command_request_is_failure_or_agent_question(normalized_phrase(message), routing_tokens(normalized_phrase(message))):
        return True
    return any(
        marker in normalized
        for marker in (
            "failed with",
            "failure log",
            "stack trace",
            "root cause",
            "find root cause",
            "fix the failing",
            "fix failing",
            "fix test",
            "fix tests",
            "test failed",
            "tests failed",
            "build failed",
            "ci failed",
            "lint failed",
            "typecheck failed",
            "고쳐",
            "수정",
            "실패 원인",
            "실패 로그",
            "스택 트레이스",
            "원인 찾아",
        )
    )


def _app_work_or_meeting_issues_applies(message: str) -> bool:
    normalized_query = normalized_phrase(prepare_routing_text(message).scoring_text)
    # "apply the meeting-to-issues template to this bot for our linear issues" sets a bot up from a template.
    return (
        app_work_intake_guard_applies(normalized_query)
        or meeting_to_issues_guard_applies(normalized_query)
        or bot_template_id_applied(normalized_query)
    )


def _is_connector_operator_setup_or_gateway_request(message: str) -> bool:
    normalized = _fast_path_text(message)
    if any(
        marker in normalized
        for marker in (
            "connector is missing",
            "connector missing",
            "missing connector",
            "credential missing",
            "api key missing",
            "not connected",
            "not configured",
            "커넥터가 없어",
            "커넥터 없음",
        )
    ):
        return True
    return _is_gateway_delivery_policy_request(normalized)


def _is_gateway_delivery_policy_request(normalized: str) -> bool:
    platform = any(
        marker in normalized
        for marker in (
            "discord",
            "slack",
            "telegram",
            "whatsapp",
            "signal",
            "디스코드",
            "슬랙",
            "텔레그램",
        )
    )
    if not platform:
        return False
    return any(
        marker in normalized
        for marker in (
            "gateway",
            "route ",
            "routing",
            "thread",
            "delivery policy",
            "channel delivery",
            "session delivery",
            "silent",
            "silently",
            "quiet",
            "quietly",
            "status update",
            "attachment policy",
            "file attachment",
            "update the thread",
            "thread update",
            "게이트웨이",
            "라우팅",
            "스레드",
            "전달 정책",
            "조용히",
            "상태 업데이트",
            "첨부",
        )
    )


def _is_live_info_operator_setup_or_research_request(message: str) -> bool:
    normalized = _fast_path_text(message)
    return any(
        marker in normalized
        for marker in (
            "web search",
            "web research",
            "source backed",
            "with citations",
            "citations",
            "sources",
            "best practices",
            "api best practices",
            "plugin is missing",
            "plugin missing",
            "provider setup",
            "setup needed",
            "what setup",
            "connector is missing",
            "connector missing",
            "create calendar event",
            "calendar event",
            "calendar invite",
            "웹서치",
            "웹 리서치",
            "출처",
            "근거",
            "셋업",
            "설정 필요",
            "캘린더 초대",
        )
    )


def _is_content_operator_research_connector_or_materials_request(message: str) -> bool:
    normalized = _fast_path_text(message)
    return any(
        marker in normalized
        for marker in (
            "web search",
            "web research",
            "with citations",
            "citations",
            "source finder",
            "find sources",
            "find a skill",
            "find skills",
            "is there a skill",
            "skill for",
            "skill candidate",
            "skill discovery",
            "existing skill",
            "before building one",
            "before creating one",
            "ops review",
            "weekly ops review",
            "operating review",
            "customer feedback",
            "release risks",
            "image card",
            "summary card",
            "announcement card",
            "release notes image",
            "release notes card",
            "release notes thumbnail",
            "thumbnail",
            "poster",
            "visual",
            "image",
            "send email",
            "send an email",
            "send the email",
            "send slack",
            "post to slack",
            "post to discord",
            "create linear ticket",
            "export pdf",
            "export to pdf",
            "export to ppt",
            "make a ppt",
            "make slides",
            "turn into slides",
            "웹서치",
            "웹 리서치",
            "출처 찾아",
            "스킬 찾아",
            "스킬 있어",
            "스킬이 있어",
            "스킬 후보",
            "기존 스킬",
            "ops 리뷰",
            "운영 리뷰",
            "고객 피드백",
            "릴리즈 리스크",
            "이미지",
            "사진",
            "카드",
            "썸네일",
            "포스터",
            "메일 보내",
            "이메일 보내",
            "이메일 발송",
            "pdf로",
            "ppt로",
            "피피티",
            "슬라이드",
        )
    )


def _operator_surface_phrase_marker(marker: str, phrase: str) -> str:
    if marker == "operator_surface_fast_path:planning":
        normalized = _fast_path_text(phrase)
        if any(value in normalized for value in ("risk", "risky", "위험")):
            return "phrase:planning_risk"
        return "phrase:planning_safe_change"
    if marker == "operator_surface_fast_path:visual":
        return "phrase:visual_request"
    if marker == "operator_surface_fast_path:paper":
        return "phrase:paper_learning_request"
    if marker == "operator_surface_fast_path:long_document":
        return "phrase:long_document_request"
    if marker == "operator_surface_fast_path:web_research":
        return "phrase:web_research_request"
    if marker == "operator_surface_fast_path:source":
        return "phrase:source_request"
    if marker == "operator_surface_fast_path:delivery":
        return "phrase:delivery_request"
    if marker == "operator_surface_fast_path:doctor":
        return "phrase:doctor_health"
    if marker == "operator_surface_fast_path:github_event":
        return "phrase:github_event"
    if marker == "operator_surface_fast_path:memory":
        return "phrase:memory_curation"
    if marker == "operator_surface_fast_path:executor":
        return "phrase:executor_request"
    if marker == "operator_surface_fast_path:materials":
        return "phrase:materials_request"
    if marker == "operator_surface_fast_path:command_operator":
        return "phrase:command_operator_request"
    if marker == "operator_surface_fast_path:connector_operator":
        return "phrase:connector_operator_request"
    if marker == "operator_surface_fast_path:live_info":
        return "phrase:live_info_request"
    if marker == "operator_surface_fast_path:content_operator":
        return "phrase:content_request"
    if marker == "operator_surface_fast_path:media_input":
        return "phrase:media_input_request"
    if marker == "operator_surface_fast_path:data_analysis":
        return "phrase:data_analysis_request"
    if marker == "operator_surface_fast_path:workspace_file":
        return "phrase:workspace_file_request"
    if marker == "operator_surface_fast_path:harness_inventory":
        return "phrase:harness_inventory_request"
    if marker == "operator_surface_fast_path:automation":
        return "phrase:automation_request"
    if marker == "operator_surface_fast_path:agent_board":
        return "phrase:agent_topology_request"
    return "phrase:operator_surface"


def _operator_surface_score(skill: str, extra_markers: tuple[str, ...]) -> int:
    if skill == "ralplan" and "guard:safe_feature_change" in extra_markers:
        return 32
    if skill == "ralplan" and "guard:risky_refactor_before_cleanup" in extra_markers:
        return 32
    return 13


def _operator_surface_reason(default_reason: str, extra_markers: tuple[str, ...]) -> str:
    if POINT_IN_TIME_WEB_GUARD.matched_label in extra_markers:
        return POINT_IN_TIME_WEB_GUARD.why
    if "guard:safe_feature_change" in extra_markers:
        return "Matched safe feature-change language; prepare a reviewed plan before executor handoff."
    if "guard:risky_refactor_before_cleanup" in extra_markers:
        return "Matched guard/trigger metadata; risky code-change requests should get a reviewed plan before cleanup."
    return default_reason


def _operator_surface_needs_route_plan(selected_skill: str, extra_markers: tuple[str, ...], message: str) -> bool:
    if selected_skill != "ralplan":
        return False
    if "guard:safe_feature_change" in extra_markers:
        return True
    if "guard:risky_refactor_before_cleanup" in extra_markers:
        return _operator_surface_has_multi_stage_signals(message)
    return False


def _operator_surface_has_multi_stage_signals(message: str) -> bool:
    normalized = _fast_path_text(message)
    signals = (
        "implementation",
        "implement",
        "review",
        "code review",
        "docs",
        "documentation",
        "pull request",
        "research",
        "plan",
        "조사",
        "계획",
        "구현",
        "리뷰",
        "문서",
    )
    return any(signal in normalized for signal in signals) or _operator_surface_has_pr_signal(normalized)


def _operator_surface_has_pr_signal(normalized: str) -> bool:
    return bool(re.search(r"(^|[^a-z0-9])pr([^a-z0-9]|$)", normalized)) or any(
        phrase in normalized
        for phrase in (
            "pr까지",
            "pr 까지",
            "pr로",
            "pr 로",
            "pr 만들",
        )
    )


def _operator_surface_route_plan_recommendations(
    recommendation: dict[str, object],
    *,
    selected_skill: str,
    extra_markers: tuple[str, ...],
    message: str,
) -> tuple[dict[str, object], ...]:
    if selected_skill == "ralplan" and "guard:safe_feature_change" in extra_markers:
        return (
            recommendation_for_definition(
                _skill_definition_by_name("feedback-triage"),
                message,
                matched=("route_plan:triage",),
                score=5,
                why="Classify supplied feedback or bug signals before turning them into implementation work.",
            ),
            recommendation,
            recommendation_for_definition(
                _skill_definition_by_name("ultrawork"),
                message,
                matched=("route_plan:deliver",),
                score=5,
                why="Prepare one bounded implementation or executor handoff path after planning context exists.",
            ),
        )
    return (recommendation,)


def _guarded_operator_fast_path_decision(
    message: str,
    *,
    routing_message: str,
    query: RoutingQuery,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision | None:
    if _has_explicit_invocation_prefix(routing_message):
        return None
    if explicit_skill_invocation(routing_message):
        return None
    if is_skill_catalog_question(routing_message):
        return None
    if _is_fast_plain_direct_answer_question(routing_message):
        return None
    if _guarded_operator_fast_path_blocked(routing_message):
        return None
    if _ecosystem_identity_connector_fast_path_signal(routing_message):
        return None
    if classify_task(message):
        return None
    routing_text = prepare_routing_text(routing_message)
    normalized_query = normalized_phrase(routing_text.scoring_text)
    query_tokens = routing_tokens(normalized_query)
    guards = active_routing_guard_rules(normalized_query, query_tokens)
    first_fast_guard_index = _first_guarded_operator_fast_path_index(guards)
    if first_fast_guard_index is None:
        return None
    if any(guard.id not in _GUARDED_OPERATOR_FAST_PATH_IDS for guard in guards[:first_fast_guard_index]):
        return None
    guard = _preferred_guarded_operator_fast_path_guard(guards, routing_message)
    if guard is None or not guard.preferred_skills:
        return None
    if (
        guard.id == "toolbelt_readiness_before_generic_or_visual_fallback"
        and has_strong_named_catalog_owner(query)
    ):
        return None
    if guard.preferred_skills[0] == "feedback-triage" and _feedback_triage_fast_path_blocked(routing_message):
        return None
    # The fast path answers to the same trust table as the scored gate: a
    # context-only guard does not dispatch from here on an English message.
    # It falls through to scoring, where it still ranks the field and the
    # dispatch-evidence gate decides.
    if routing_message.isascii() and guard_label_dispatch_trust().get(guard.matched_label) != GUARD_TRUSTED:
        return None
    return _routing_guard_fast_path_decision(
        guard,
        message=message,
        source=source,
        min_confidence=min_confidence,
    )


def _routing_guard_fast_path_decision(
    guard: Any,
    *,
    message: str,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision:
    selected_skill = guard.preferred_skills[0]
    definition = _skill_definition_by_name(selected_skill)
    selected_harness = primary_harness_for_skill(selected_skill)
    matched = (guard.matched_label, f"guard_fast_path:{guard.id}")
    score = max(13, guard.score_boost)
    recommendation = recommendation_for_definition(
        definition,
        message,
        matched=matched,
        score=score,
        why=guard.why,
    )
    route_next_action = ""
    if guard.id in {"coding_handoff_status_before_clarify", "coding_progress_status_before_clarify"}:
        route_next_action = "show_coding_handoff_status"
        recommendation = {**recommendation, "next_action": route_next_action}
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="dispatch",
        selected_skill=selected_skill,
        selected_harness=selected_harness,
        candidate_skill=selected_skill,
        candidate_harness=selected_harness,
        confidence="high",
        score=score,
        threshold=min_confidence,
        explicit=False,
        ambiguous=False,
        reason=guard.why,
        clarification="",
        routing_prompt=_routing_prompt("dispatch", selected_skill, selected_skill, guard.why, message),
        task_card=None,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=(recommendation,),
        route_next_action=route_next_action,
    )
    return None


def _feedback_triage_fast_path_decision(
    message: str,
    *,
    routing_message: str,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision | None:
    if _has_explicit_invocation_prefix(routing_message):
        return None
    if is_skill_catalog_question(routing_message):
        return None
    if _is_fast_plain_direct_answer_question(routing_message):
        return None
    fast_text = _fast_path_text(routing_message)
    if _feedback_triage_fast_path_blocked(fast_text):
        return None
    if not _feedback_triage_fast_path_signal(fast_text):
        return None

    selected_skill = "feedback-triage"
    selected_harness = primary_harness_for_skill(selected_skill)
    reason = (
        "Matched a concrete customer or product issue signal; triage the feedback before planning fixes."
    )
    score = 34
    recommendation = recommendation_for_definition(
        _skill_definition_by_name(selected_skill),
        message,
        matched=("guard:feedback_before_coding", "feedback_triage_fast_path"),
        score=score,
        why=reason,
    )
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="dispatch",
        selected_skill=selected_skill,
        selected_harness=selected_harness,
        candidate_skill=selected_skill,
        candidate_harness=selected_harness,
        confidence="high",
        score=score,
        threshold=min_confidence,
        explicit=False,
        ambiguous=False,
        reason=reason,
        clarification="",
        routing_prompt=_routing_prompt("dispatch", selected_skill, selected_skill, reason, message),
        task_card=None,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=(recommendation,),
    )


def _specialist_domain_fast_path_decision(
    message: str,
    *,
    signal: DomainRouteSignal,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision:
    selected_skill = signal.skill
    matched_cues = signal.matched_cues
    selected_harness = primary_harness_for_skill(selected_skill)
    reason = "Matched a complete specialist-domain trigger or a normalized domain cue pair."
    score = 54
    recommendation = recommendation_for_definition(
        _skill_definition_by_name(selected_skill),
        message,
        matched=tuple(f"domain:{cue}" for cue in matched_cues),
        score=score,
        why=reason,
    )
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="dispatch",
        selected_skill=selected_skill,
        selected_harness=selected_harness,
        candidate_skill=selected_skill,
        candidate_harness=selected_harness,
        confidence="high",
        score=score,
        threshold=min_confidence,
        explicit=False,
        ambiguous=False,
        reason=reason,
        clarification="",
        routing_prompt=_routing_prompt("dispatch", selected_skill, selected_skill, reason, message),
        task_card=None,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=(recommendation,),
    )


def _multiple_complete_domain_intents_decision(
    message: str,
    *,
    signals: tuple[DomainRouteSignal, ...],
    source: str,
    min_confidence: str,
) -> ChatRouteDecision:
    candidate_skill = signals[0].skill
    candidate_harness = primary_harness_for_skill(candidate_skill)
    selected_harness = primary_harness_for_skill(_ROUTER_SKILL)
    reason = "Multiple complete specialist-domain intents require the user to choose which outcome to handle first."
    recommendations = tuple(
        recommendation_for_definition(
            _skill_definition_by_name(signal.skill),
            message,
            matched=tuple(f"domain:{cue}" for cue in signal.matched_cues),
            score=54,
            why=reason,
        )
        for signal in signals
    )
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="clarify",
        selected_skill=_ROUTER_SKILL,
        selected_harness=selected_harness,
        candidate_skill=candidate_skill,
        candidate_harness=candidate_harness,
        confidence="high",
        score=54,
        threshold=min_confidence,
        explicit=False,
        ambiguous=True,
        reason=reason,
        clarification=_clarification("clarify", candidate_skill, "high", min_confidence, reason),
        routing_prompt=_routing_prompt("clarify", _ROUTER_SKILL, candidate_skill, reason, message),
        task_card=None,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=recommendations,
        ambiguity_kind=MULTIPLE_COMPLETE_DOMAIN_INTENTS,
    )


def _feedback_triage_fast_path_signal(text: str) -> bool:
    compact = _fast_path_compact(text)
    return any(term in text or _fast_path_compact(term) in compact for term in _FEEDBACK_TRIAGE_FAST_PATH_TERMS)


def _ecosystem_identity_connector_fast_path_signal(message: str) -> bool:
    text = _fast_path_text(message)
    compact = _fast_path_compact(text)
    return any(
        term in text or _fast_path_compact(term) in compact
        for term in (
            "agentchat connector",
            "agentchat peer-to-peer",
            "peer-to-peer agent messaging",
            "peer to peer agent messaging",
            "websocket identity",
            "websocket connector",
            "clawsocial connector",
            "social discovery connector",
            "windy pairing",
            "windymail mailbox",
            "matrix chat identity",
            "antigravity cli connector",
            "agy cli bridge",
            "agy bridge connector",
            "macos keychain oauth",
            "oracle oci connector",
            "oracle genai connector",
            "miniverse bridge",
            "crustocean platform connector",
        )
    )


# Which OMH capability family a request names. Keys are the canonical family
# ids from `capabilities/families.py`; the cues are what a person types instead.
# Korean cues live here rather than in catalog triggers because the scorer alone
# loses to `memory-sync` on "메모리 기능 꺼줘" -- an intent to TURN MEMORY OFF was
# dispatching into the workflow that WRITES memory, which is worse than a miss.
_CAPABILITY_TOGGLE_TARGET_CUES: dict[str, tuple[str, ...]] = {
    "retain_knowledge": ("memory", "memory management", "메모리", "기억"),
    "delegate_coding_and_ship": (
        "coding orchestration",
        "coding delegation",
        "coding handoff",
        "코딩 오케스트레이션",
        "코딩 위임",
    ),
    "learn_and_gather": ("research", "web research", "리서치", "조사 기능"),
    "plan_and_decide": ("planning", "plan and decide", "기획 기능", "계획 기능"),
    "create_materials_and_visuals": ("materials", "visuals", "산출물 기능", "비주얼 기능"),
    "operate_and_observe": ("ops", "operations", "status surface", "운영 기능"),
}
_CAPABILITY_TOGGLE_OFF_CUES = (
    "turn off",
    "switch off",
    "disable",
    "shut off",
    "꺼줘",
    "끄기",
    "끄고",
    "꺼주세요",
    "비활성화",
)
_CAPABILITY_TOGGLE_ON_CUES = (
    "turn on",
    "switch on",
    "enable",
    "re-enable",
    "reenable",
    "켜줘",
    "켜기",
    "켜주세요",
    "활성화",
    "다시 켜",
)
# A toggle in the USER'S OWN product is not an OMH capability change. Without
# these, "add a dark mode toggle to my app" would read as (target + off/on).
_CAPABILITY_TOGGLE_BLOCKERS = (
    # An optional memory provider is an external backend, not an OMH
    # capability family. "disable memory provider" reads as a family toggle on
    # its verb and its `memory` cue, and toggling the family off would answer a
    # question about the provider's reversibility by editing the install.
    *MEMORY_PROVIDER_LIFECYCLE_READINESS_PHRASES,
    "dark mode",
    "feature flag",
    "in my app",
    "in my product",
    "settings page",
    "settings button",
    "toggle component",
    "switch component",
    "내 앱",
    "내 서비스",
)


def _capability_toggle_states(message: str) -> tuple[bool, bool]:
    """Return (wants_off, wants_on) with containment collisions resolved.

    `비활성화` (deactivate) contains `활성화` (activate), so a plain membership
    test reports BOTH states for a disable request and the contradiction guard
    below would then refuse a perfectly clear message. An on-cue only counts
    when it is not a substring of an off-cue that already matched.
    """
    off_hits = tuple(cue for cue in _CAPABILITY_TOGGLE_OFF_CUES if contains_cue_phrase(message, (cue,)))
    on_hits = tuple(
        cue
        for cue in _CAPABILITY_TOGGLE_ON_CUES
        if contains_cue_phrase(message, (cue,)) and not any(cue in off_cue for off_cue in off_hits)
    )
    return bool(off_hits), bool(on_hits)


def _capability_toggle_family(message: str) -> str:
    """The single family a message names, or "" when none or several."""
    matched = [
        family_id
        for family_id, cues in _CAPABILITY_TOGGLE_TARGET_CUES.items()
        if contains_cue_phrase(message, cues)
    ]
    return matched[0] if len(matched) == 1 else ""


def _capability_toggle_fast_path_decision(
    message: str,
    *,
    routing_message: str,
    query: RoutingQuery,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision | None:
    """Claim "turn <an OMH capability family> on/off" before the scorer runs.

    Strict conjunction -- a named family AND an on/off verb AND no blocker --
    so it stays out of the coding lane. An explicitly invoked workflow always
    wins, matching the guard `_operator_surface_fast_path_decision` uses.
    """
    if _has_explicit_invocation_prefix(routing_message) or explicit_skill_invocation(routing_message, query=query):
        return None
    if contains_cue_phrase(routing_message, _CAPABILITY_TOGGLE_BLOCKERS):
        return None
    family_id = _capability_toggle_family(routing_message)
    if not family_id:
        return None
    wants_off, wants_on = _capability_toggle_states(routing_message)
    if wants_off == wants_on:
        # Neither verb, or a contradictory "turn memory off and on": both are
        # ambiguous, and guessing which one would edit the user's install.
        return None
    selected_skill = "capability-toggle"
    selected_harness = primary_harness_for_skill(selected_skill)
    reason = (
        f"Named the {family_id} capability family with an explicit "
        f"{'disable' if wants_off else 'enable'} verb; route to capability policy before scoring workflows."
    )
    score = 58
    recommendation = recommendation_for_definition(
        _skill_definition_by_name(selected_skill),
        message,
        matched=(f"capability_family:{family_id}", "capability_state:off" if wants_off else "capability_state:on"),
        score=score,
        why=reason,
    )
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="dispatch",
        selected_skill=selected_skill,
        selected_harness=selected_harness,
        candidate_skill=selected_skill,
        candidate_harness=selected_harness,
        confidence="high",
        score=score,
        threshold=min_confidence,
        explicit=False,
        ambiguous=False,
        reason=reason,
        clarification="",
        routing_prompt=_routing_prompt("dispatch", selected_skill, selected_skill, reason, message),
        task_card=None,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=(recommendation,),
    )


# "what is running" is the most natural way to ask for the board and the one
# the scorer cannot carry: strip the stopwords and a single common token is
# left, so every one of these resolved to fallback at score 0. Catalog triggers
# alone therefore miss the phrasing the feature exists to answer.
_CODING_STATUS_BOARD_CUES = (
    "what is running",
    "what's running",
    "whats running",
    "what is currently running",
    "what is running right now",
    "anything running",
    "what is still running",
    # Whole phrases only. As catalog triggers these leaked through single
    # shared tokens -- `status` claimed "show status", `show` claimed
    # "show pipeline status" -- so they live here where a full phrase is
    # required and a lone token cannot reach them.
    "show me the sessions",
    "show me the running sessions",
    "show me the work board",
    "status board",
    "coding status board",
)
# The same words describe a server or container in the user's own stack, which
# is not an OMH coding unit.
_CODING_STATUS_BOARD_BLOCKERS = (
    "on port",
    "my server",
    "docker",
    "container",
    "kubernetes",
    "k8s",
    "process on",
    "in production",
)


def _ulw_alias_fast_path_decision(
    message: str,
    *,
    routing_message: str,
    source: str,
    min_confidence: str,
    allow_containment: bool = False,
) -> ChatRouteDecision | None:
    """Route a retired ULW engine cue to `ulw-work`'s matching capability.

    Permanent alias routing (#954 stage 5, window=0): the retired trigger
    vocabulary of `team`/`ultraprocess`/`ralph`/`ultragoal` resolves to
    `ultrawork` with the original invocation preserved in
    `alias_resolution` diagnostics. Exact whole-cue matches run early so the
    legacy vocabulary always resolves; containment matches run just before
    catalog scoring so longer messages embedding a legacy cue keep the
    reachability the retired trigger tables used to provide.
    """
    # Exact cue matching reads the raw message (the cue verbatim); containment
    # reads the scrubbed routing message so a pasted diagnostic status block
    # naming a retired engine is never treated as an invocation.
    resolution = resolve_ulw_alias(message)
    if resolution is None and allow_containment:
        resolution = resolve_ulw_alias(routing_message, allow_containment=True)
    if resolution is None:
        return None
    selected_skill = str(resolution["target_contract_id"])
    selected_harness = primary_harness_for_skill(selected_skill)
    reason = str(resolution["capability_reason"])
    # A sigil-led legacy invocation ("$team ...", "./ultraprocess ...") is an
    # explicit invocation of the retired name, resolved through the alias.
    explicit = executable_routing_text(message).strip().startswith(("$", "./", "/"))
    score = 30
    recommendation = recommendation_for_definition(
        _skill_definition_by_name(selected_skill),
        message,
        matched=(f"ulw_alias:{resolution['retired_contract_id']}",),
        score=score,
        why=reason,
    )
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="dispatch",
        selected_skill=selected_skill,
        selected_harness=selected_harness,
        candidate_skill=selected_skill,
        candidate_harness=selected_harness,
        confidence="high",
        score=score,
        threshold=min_confidence,
        explicit=explicit,
        ambiguous=False,
        reason=reason,
        clarification="",
        routing_prompt=_routing_prompt("dispatch", selected_skill, selected_skill, reason, message),
        task_card=None,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=(recommendation,),
        alias_resolution=dict(resolution),
    )


def _ulw_owner_choice_fast_path_decision(
    message: str,
    *,
    routing_message: str,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision | None:
    """Route a Codex-named legacy cue to the owner-selection path (plan Q9).

    The Codex-named cues from the old `ultraprocess` trigger cluster are
    owner-choice signals, not engine triggers: they never resolve
    `ultrawork`, and any external owner they resolve carries recorded
    explicit-choice provenance through the in-message-naming writer.
    """
    cue = resolve_codex_owner_choice_cue(message)
    if cue is None:
        return None
    selected_skill = "executor-runtime-readiness"
    selected_harness = primary_harness_for_skill(selected_skill)
    reason = (
        "Naming a coding CLI is an owner-choice signal, not an engine trigger; "
        "show executor readiness and let the user's choice select the coding owner."
    )
    score = 30
    recommendation = recommendation_for_definition(
        _skill_definition_by_name(selected_skill),
        message,
        matched=(
            "ulw_owner_choice:named_cli",
            "guard:executor_runtime_readiness",
            "operator_surface_fast_path:owner_choice",
            "guard_fast_path:ulw_owner_choice_before_engine_route",
        ),
        score=score,
        why=reason,
    )
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="dispatch",
        selected_skill=selected_skill,
        selected_harness=selected_harness,
        candidate_skill=selected_skill,
        candidate_harness=selected_harness,
        confidence="high",
        score=score,
        threshold=min_confidence,
        explicit=False,
        ambiguous=False,
        reason=reason,
        clarification="",
        routing_prompt=_routing_prompt("dispatch", selected_skill, selected_skill, reason, message),
        task_card=None,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=(recommendation,),
    )


def _coding_status_board_fast_path_decision(
    message: str,
    *,
    routing_message: str,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision | None:
    """Claim the "what is running" phrasings that reach no owner today."""
    if _has_explicit_invocation_prefix(routing_message) or explicit_skill_invocation(routing_message):
        return None
    if contains_cue_phrase(routing_message, _CODING_STATUS_BOARD_BLOCKERS):
        return None
    if not contains_cue_phrase(routing_message, _CODING_STATUS_BOARD_CUES):
        return None
    selected_skill = "running-work-board"
    selected_harness = primary_harness_for_skill(selected_skill)
    reason = "Asked what is running with no other owner; show the observed coding status board."
    score = 34
    recommendation = recommendation_for_definition(
        _skill_definition_by_name(selected_skill),
        message,
        matched=("status_board:running_question",),
        score=score,
        why=reason,
    )
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="dispatch",
        selected_skill=selected_skill,
        selected_harness=selected_harness,
        candidate_skill=selected_skill,
        candidate_harness=selected_harness,
        confidence="high",
        score=score,
        threshold=min_confidence,
        explicit=False,
        ambiguous=False,
        reason=reason,
        clarification="",
        routing_prompt=_routing_prompt("dispatch", selected_skill, selected_skill, reason, message),
        task_card=None,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=(recommendation,),
    )


def _browser_visual_qa_fast_path_signal(message: str) -> bool:
    return contains_cue_phrase(message, _BROWSER_VISUAL_QA_FAST_PATH_TERMS)


def _customer_symptom_report_fast_path_signal(message: str) -> bool:
    return contains_cue_phrase(message, _CUSTOMER_SYMPTOM_REPORT_FAST_PATH_TERMS)


def _product_shaping_fast_path_decision(
    message: str,
    *,
    routing_message: str,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision | None:
    if _has_explicit_invocation_prefix(routing_message):
        return None
    if is_skill_catalog_question(routing_message):
        return None
    if _is_fast_plain_direct_answer_question(routing_message):
        return None
    fast_text = _fast_path_text(routing_message)
    if _product_shaping_fast_path_blocked(fast_text):
        return None
    if not _product_shaping_fast_path_signal(fast_text):
        return None

    selected_skill = "deep-interview"
    selected_harness = primary_harness_for_skill(selected_skill)
    reason = "Matched fuzzy product-shaping language; ask one clarifying question before planning or execution."
    score = 30
    recommendation = recommendation_for_definition(
        _skill_definition_by_name(selected_skill),
        message,
        matched=("guard:product_shaping", "product_shaping_fast_path"),
        score=score,
        why=reason,
    )
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="dispatch",
        selected_skill=selected_skill,
        selected_harness=selected_harness,
        candidate_skill=selected_skill,
        candidate_harness=selected_harness,
        confidence="high",
        score=score,
        threshold=min_confidence,
        explicit=False,
        ambiguous=False,
        reason=reason,
        clarification="",
        routing_prompt=_routing_prompt("dispatch", selected_skill, selected_skill, reason, message),
        task_card=None,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=(recommendation,),
    )


def _product_shaping_fast_path_signal(text: str) -> bool:
    compact = _fast_path_compact(text)
    return any(term in text or _fast_path_compact(term) in compact for term in _PRODUCT_SHAPING_FAST_PATH_TERMS)


def _workflow_learning_feedback_fast_path_decision(
    message: str,
    *,
    routing_message: str,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision | None:
    if _has_explicit_invocation_prefix(routing_message):
        return None
    fast_text = _fast_path_text(routing_message)
    if is_skill_catalog_question(routing_message) and not _workflow_learning_fast_path_signal(fast_text):
        return None
    if _is_fast_plain_direct_answer_question(routing_message):
        return None
    if any(blocker in fast_text for blocker in _LEARNING_CANDIDATE_FAST_PATH_BLOCKERS):
        return None
    if not _workflow_learning_fast_path_signal(fast_text):
        return None

    selected_skill = "workflow-learning"
    selected_harness = primary_harness_for_skill(selected_skill)
    route_next_action = _workflow_learning_fast_path_next_action(routing_message)
    task_card = classify_task(routing_message)
    short_feedback = len(fast_text) <= 240
    if (
        isinstance(task_card, dict)
        and task_card.get("selected_workflow_rail") == selected_skill
    ):
        if not short_feedback:
            return None
        recommendation = _task_card_fast_path_recommendation(task_card, message)
        reason = str(task_card.get("routing_reason", recommendation.get("why", "")))
        score = _int_value(task_card.get("score", recommendation.get("score", 12)))
        confidence = str(task_card.get("confidence", recommendation.get("confidence", "high")))
        if is_missed_route_feedback(routing_message):
            route_next_action = "record_missed_route"
        else:
            route_next_action = str(task_card.get("recommended_next_action", route_next_action))
        if route_next_action and route_next_action != str(recommendation.get("next_action", "")):
            recommendation = {**recommendation, "next_action": route_next_action}
        matched = _string_list(recommendation.get("matched", []))
        if "guard:workflow_learning" not in matched:
            recommendation = {**recommendation, "matched": ["guard:workflow_learning", *matched]}
    else:
        if not short_feedback:
            return None
        reason = (
            "Matched workflow-learning feedback language; prepare a learning trace, review candidate, "
            "or regression case without scanning every workflow definition."
        )
        score = 34
        confidence = "high"
        recommendation = recommendation_for_definition(
            _skill_definition_by_name(selected_skill),
            message,
            matched=("guard:workflow_learning", "workflow_learning_fast_path"),
            score=score,
            why=reason,
        )
        if route_next_action and route_next_action != str(recommendation.get("next_action", "")):
            recommendation = {**recommendation, "next_action": route_next_action}
        task_card = None

    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="dispatch",
        selected_skill=selected_skill,
        selected_harness=selected_harness,
        candidate_skill=selected_skill,
        candidate_harness=selected_harness,
        confidence=confidence,
        score=score,
        threshold=min_confidence,
        explicit=False,
        ambiguous=False,
        reason=reason,
        clarification="",
        routing_prompt=_routing_prompt("dispatch", selected_skill, selected_skill, reason, message),
        task_card=task_card,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=(recommendation,),
        route_next_action=route_next_action,
    )


def _workflow_learning_fast_path_signal(text: str) -> bool:
    compact = _fast_path_compact(text)
    if not text:
        return False
    if _explicit_missed_route_learning_request(text):
        return True
    has_learning_subject = any(
        term in text or _fast_path_compact(term) in compact for term in _WORKFLOW_LEARNING_FAST_PATH_TERMS
    )
    if not has_learning_subject:
        return False
    return any(
        term in text or _fast_path_compact(term) in compact for term in _WORKFLOW_LEARNING_FAST_PATH_ACTION_TERMS
    )


def _explicit_missed_route_learning_request(text: str) -> bool:
    if not is_missed_route_feedback(text):
        return False
    compact = _fast_path_compact(text)
    explicit_markers = (
        "missed route",
        "missed workflow",
        "wrong route",
        "wrong workflow",
        "route went wrong",
        "routing went wrong",
        "workflow learning",
        "workflow-learning",
        "record this as workflow learning",
        "라우팅 잘못",
        "라우터가 잘못",
        "워크플로 잘못",
    )
    return any(marker in text or _fast_path_compact(marker) in compact for marker in explicit_markers)


def _workflow_learning_fast_path_next_action(message: str) -> str:
    return "record_missed_route" if is_missed_route_feedback(message) else "audit_learning_readiness"


def _preferred_guarded_operator_fast_path_guard(guards: tuple[Any, ...], message: str) -> Any | None:
    guard_by_id = {guard.id: guard for guard in guards if guard.id in _GUARDED_OPERATOR_FAST_PATH_IDS}
    handoff_guard = guard_by_id.get("coding_handoff_status_before_clarify")
    progress_guard = guard_by_id.get("coding_progress_status_before_clarify")
    if handoff_guard is not None and progress_guard is not None and _guarded_operator_handoff_status_request(message):
        return handoff_guard
    for guard in guards:
        if guard.id in _GUARDED_OPERATOR_FAST_PATH_IDS and guard.preferred_skills:
            return guard
    for guard_id in _GUARDED_OPERATOR_FAST_PATH_PRIORITY:
        guard = guard_by_id.get(guard_id)
        if guard is not None and guard.preferred_skills:
            return guard
    return None


def _guarded_operator_handoff_status_request(message: str) -> bool:
    text = _fast_path_text(message)
    if "handoff" not in text and "위임" not in text:
        return False
    status_markers = (
        "status",
        "progress",
        "current",
        "what did",
        "do so far",
        "evidence",
        "done",
        "상태",
        "진행",
        "어디까지",
        "근거",
        "증거",
        "완료",
    )
    return any(marker in text for marker in status_markers)


def _guarded_operator_fast_path_blocked(message: str) -> bool:
    text = _fast_path_text(message)
    if any(blocker in text for blocker in _GUARDED_OPERATOR_META_BLOCKERS):
        return True
    return any(blocker in text for blocker in _LEARNING_CANDIDATE_FAST_PATH_BLOCKERS)


def _feedback_triage_fast_path_blocked(message: str) -> bool:
    text = _fast_path_text(message)
    compact = _fast_path_compact(text)
    return any(blocker in text or _fast_path_compact(blocker) in compact for blocker in _FEEDBACK_TRIAGE_FAST_PATH_BLOCKERS)


def _product_shaping_fast_path_blocked(message: str) -> bool:
    text = _fast_path_text(message)
    compact = _fast_path_compact(text)
    return any(blocker in text or _fast_path_compact(blocker) in compact for blocker in _PRODUCT_SHAPING_FAST_PATH_BLOCKERS)


def _first_guarded_operator_fast_path_index(guards: tuple[Any, ...]) -> int | None:
    for index, guard in enumerate(guards):
        if getattr(guard, "id", "") in _GUARDED_OPERATOR_FAST_PATH_IDS:
            return index
    return None


def _fast_path_text(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", value).strip().lower().strip(" \t\r\n.!?,;:~…？"))


def _fast_path_compact(value: str) -> str:
    return re.sub(r"[\s\?\!\.,;:~…？]+", "", value)


def _trivial_message_fast_path_decision(
    routing_message: str,
    *,
    query: RoutingQuery,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision | None:
    """A message with no routable content can never carry workflow intent.

    Observed live on Slack, mid document-harness conversation: a bare "?" got
    an OMH catalog menu, because nothing guarded messages whose entire content
    is punctuation. Worse, "뭐" alone DISPATCHED agent-ops-review at score 18
    -- multi-word Korean triggers decompose into single-syllable scorer tokens,
    and the existing direct-answer guard applies only at candidate_score <= 4,
    so the very noise it exists to stop is what disarmed it. This guard runs
    before any scoring, because no score derived from one syllable or a
    question mark is evidence of anything.

    A named skill is exempt: "wiki" or "/ask" is a routable one-word message,
    and `explicit_skill_invocation` already knows every name and alias.
    """
    text = routing_message.strip()
    if not text:
        return None
    if explicit_skill_invocation(text, query=query) is not None:
        return None
    # A leading @mention is addressing, not content: on Slack the observed bug
    # message was literally "@mikument-harness?".
    core = _MENTION_PREFIX.sub("", text).strip()
    if len(core) > 12:
        return None
    # A message that IS a curated trigger, whole, is deliberate shorthand --
    # "뭔일임?" is agent-ops slang someone chose to put in the catalog. Only
    # sub-trigger fragments are noise; the whole trigger is the signal.
    if normalized_phrase(core.rstrip("?？!！.。")) in _whole_trigger_phrases():
        return None
    content = [character for character in core if character.isalnum()]
    if len(content) <= 2:
        return _direct_answer_decision(text, source=source, min_confidence=min_confidence)
    # "그래서?" -- a single questioning token is a conversational beat, not a
    # workflow request. Imperatives ("리뷰해") do not end in a question mark and
    # keep routing.
    if " " not in core and core.endswith(("?", "？")) and len(content) <= 4:
        return _direct_answer_decision(text, source=source, min_confidence=min_confidence)
    return None


@lru_cache(maxsize=1)
def _whole_trigger_phrases() -> frozenset[str]:
    return frozenset(
        normalized_phrase(trigger)
        for definition in routable_definitions()
        for trigger in definition.triggers
    )


_MENTION_PREFIX = re.compile(r"^(?:@\S+\s*)+")

_DIRECT_TRANSLATION_WORKFLOW_BLOCKERS = (
    "attach",
    "code",
    "file",
    "implement",
    "open a pr",
    "pdf",
    "pull request",
    "send",
    "slack",
    "tms",
    "upload",
)
_BOUNDED_DIRECT_TASK_TERMS = (
    "change a setting",
    "change one setting",
    "fix a typo",
    "fix one typo",
    "one bounded edit",
    "one slow query",
    "one-line change",
    "rename a variable",
    "rename one variable",
    "settings only change",
    "settings-only change",
    "single bounded edit",
    "single-line change",
    "a single setting",
    "a small typo",
    "a typo in",
    "fix the typo",
    "one config option",
    "one config value",
    "toggle one setting",
    "설정 하나만",
    "오타 하나만",
    "변수 하나만",
)
_BOUNDED_DIRECT_TASK_BLOCKERS = (
    "across all files",
    "across the repository",
    "deploy",
    "everything",
    "launch",
    "migration",
    "monitor",
    "multiple files",
    "rebuild",
    "release",
    "repo-wide",
    "roadmap",
    "ship",
)
_BOUNDED_DIRECT_TASK_MAX_WORDS = 8


def _direct_answer_fast_path_decision(
    message: str,
    *,
    routing_message: str,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision | None:
    if _has_explicit_invocation_prefix(routing_message):
        return None
    direct_text = _fast_path_text(routing_message)
    # The reference shape still identifies a text transformation; only its
    # contents are excluded from workflow evidence.
    if (
        reference_regions(message).references
        and contains_cue_phrase(routing_message, _DIRECT_ANSWER_KOREAN_TEXT_TRANSFORM_ACTIONS)
        and not contains_cue_phrase(routing_message, _DIRECT_ANSWER_TEXT_TRANSFORM_HARD_BLOCKERS)
    ):
        return _direct_answer_decision(message, source=source, min_confidence=min_confidence)
    if (
        direct_text.startswith("translate ")
        and " into " in direct_text
        and not contains_cue_phrase(direct_text, _DIRECT_TRANSLATION_WORKFLOW_BLOCKERS)
    ):
        return _direct_answer_decision(message, source=source, min_confidence=min_confidence)
    if not _is_fast_plain_direct_answer_question(routing_message):
        return None
    return _direct_answer_decision(message, source=source, min_confidence=min_confidence)


def _bounded_direct_task_fast_path_decision(
    message: str,
    *,
    routing_message: str,
    query: RoutingQuery,
    source: str,
    min_confidence: str,
) -> ChatRouteDecision | None:
    scoped = _bounded_direct_blocker_scope(routing_message, query)
    if not contains_cue_phrase(scoped, _BOUNDED_DIRECT_TASK_TERMS):
        return None
    if contains_cue_phrase(scoped, _BOUNDED_DIRECT_TASK_BLOCKERS):
        return None
    if len(normalized_phrase(scoped).split()) > _BOUNDED_DIRECT_TASK_MAX_WORDS:
        # A bounded phrase inside a longer request is not a bounded request:
        # "change one setting, then refactor the entire auth system" must keep
        # its named heavy workflow instead of being deflected to direct handling.
        return None
    return _direct_answer_decision(message, source=source, min_confidence=min_confidence)


def _bounded_direct_blocker_scope(routing_message: str, query: RoutingQuery) -> str:
    """Blocker matching must ignore an explicitly invoked workflow name.

    Workflow names such as `idea-to-deploy` contain blocker tokens
    (`deploy`); the guard should judge the requested task, not the name."""
    invoked = explicit_skill_invocation(routing_message, routable_definitions(), query)
    if not invoked:
        return routing_message
    scoped = normalized_phrase(routing_message).replace(normalized_phrase(invoked), " ")
    return scoped


@message_cache(maxsize=1)
def _invoked_status_word(routing_message: str, skill: str) -> bool:
    """Whether a sigil invokes ``skill`` and the words after it ask how its run stands (`invoked_instruction`)."""
    text = routing_message.strip()
    if not text.startswith(EXPLICIT_INVOCATION_PREFIXES):
        return False
    parts = text.split(maxsplit=1)
    return len(parts) == 2 and invoked_instruction(skill, parts[1]) == INVOKED_STATUS


def _invocation_as_written(written: str, routing_message: str) -> str:
    """A sigil invocation with only the skill's name folded to its canonical name (`_with_canonical_display_names`),
    the words after it as the person wrote them: a label said in them still names the skill ("/omh-rust what is
    omh-rust?"), where the fold would leave a common word ("rust"). The name is read in any case. Any other message,
    or a fold that changed more than the name, is ``routing_message``."""
    folded, typed = routing_message.strip().split(maxsplit=1), written.strip().split(maxsplit=1)
    if not routing_message.strip().startswith(EXPLICIT_INVOCATION_PREFIXES) or len(folded) < 2 or len(typed) < 2:
        return routing_message
    # The sigil's name in any case, as Hermes matches it ("/ULW-LOOP stop the loop").
    head = _with_canonical_display_names(typed[0].lower())
    if _with_canonical_display_names(folded[0].lower()) != head:
        return routing_message
    return f"{head} {typed[1]}"


def _keeps_dag_ulw_by_size(route: Mapping[str, object], request: str) -> bool:
    """Whether a clarify keeps dag-ulw as its candidate: the route named it for big work by size, not for a mention
    of the skill ("stop using dag ulw")."""
    regions = reference_regions(request)
    return route.get("candidate_skill") == DAG_ULW and (
        big_work_for_dag_ulw(regions.executable_text)
        or work_over_many_targets(regions.executable_text, regions.links)
        or names_several_features(regions.executable_text, regions.links)
    )


def invoked_skill_stops_or_asks(message: str) -> bool:
    """Whether a sigil invokes a skill and the words after its name stop its run or ask about it ("/omh-plan stop",
    "/ulw-plan what does this do?"): the router answers it directly (`bare_name_reports_or_asks`), and a wrapper must
    not turn that answer into a workflow picker either."""
    executable = executable_routing_text(message)
    routing_message = _invocation_as_written(executable, _with_canonical_display_names(executable)).strip()
    return routing_message.startswith(EXPLICIT_INVOCATION_PREFIXES) and bool(
        bare_name_reports_or_asks(routing_message, _names_a_message_may_open_with())
    )


def invoked_skill_instruction(message: str) -> str:
    """The words after a sigil that invokes a skill other than OMH's router, else "" ("/omh-paper-learning what is
    it?" gives "what is it?"): the skill's `omh-` label is not the person asking about OMH, so a wrapper reads OMH's
    intro and quickstart questions on these words, and the route runs the skill."""
    routing_message = _with_canonical_display_names(executable_routing_text(message)).strip()
    if not routing_message.startswith(EXPLICIT_INVOCATION_PREFIXES):
        return ""
    if explicit_skill_invocation(routing_message) in (None, _ROUTER_SKILL, "meta-router"):
        return ""
    parts = routing_message.split(maxsplit=1)
    return parts[1] if len(parts) == 2 else ""


def invoked_skill_asks_status(message: str) -> bool:
    """Whether a sigil invokes a skill and the words after its name ask how its run stands ("/ulw-work status"): the
    router sends it to OMH's status card (`_invoked_status_word`), and the wrapper renders that card."""
    executable = executable_routing_text(message)
    routing_message = _invocation_as_written(executable, _with_canonical_display_names(executable)).strip()
    skill = bare_name_reports_or_asks(routing_message, _names_a_message_may_open_with())
    return bool(skill) and _invoked_status_word(routing_message, skill)


def _names_a_message_may_open_with() -> frozenset[str]:
    """Every routable skill's name, and the retired engine names `ulw_alias` still resolves ("team", "ralph")."""
    return frozenset({definition.name for definition in routable_definitions()} | set(_retired_name_and_alias_index()))


def _direct_answer_decision(
    message: str,
    *,
    source: str,
    min_confidence: str,
    reason_code: str = REASON_CODE_DIRECT_ANSWER,
) -> ChatRouteDecision:
    reason = _DIRECT_ANSWER_REASONS[reason_code]
    selected_harness = primary_harness_for_skill(_ROUTER_SKILL)
    return ChatRouteDecision(
        schema_version=1,
        source=source,
        action="fallback",
        selected_skill=_ROUTER_SKILL,
        selected_harness=selected_harness,
        candidate_skill=_ROUTER_SKILL,
        candidate_harness=selected_harness,
        confidence="low",
        score=0,
        threshold=min_confidence,
        explicit=False,
        ambiguous=False,
        reason=reason,
        clarification=_clarification("fallback", _ROUTER_SKILL, "low", min_confidence, reason, reason_code=reason_code),
        routing_prompt=_routing_prompt("fallback", _ROUTER_SKILL, _ROUTER_SKILL, reason, message, reason_code=reason_code),
        task_card=None,
        workflow_route_plan=None,
        learning_candidate_card=None,
        recommendations=(_router_direct_answer_recommendation(message),),
        reason_code=reason_code,
    )


def _router_direct_answer_recommendation(query: str) -> dict[str, object]:
    definition = _router_skill_definition()
    return {
        "skill": definition.name,
        "description": definition.description,
        "category": definition.category,
        "phase": definition.phase,
        "hermes_role": definition.hermes_role,
        "handoff_policy": definition.handoff_policy,
        "reasoning_demand": definition.reasoning_demand,
        "score": 0,
        "confidence": "low",
        "matched": ["direct_answer_fast_path"],
        "why": DIRECT_ANSWER_REASON,
        "next_action": "answer_directly",
        "evidence_boundary": "No OMH workflow, picker, handoff, execution, or file inspection has started.",
        "wrapper_guidance": "Answer in the current chat; do not open an OMH workflow, picker, or coding handoff.",
        "suggested_prompt": query,
    }


def _generic_omh_catalog_question(message: str) -> bool:
    text = message.strip().lower()
    if is_native_entrypoint_question(message):
        return True
    if _is_broad_capability_catalog_question(text):
        return True
    has_omh_context = any(marker in text for marker in ("omh", "oh-my-hermes", "oh my hermes"))
    if not has_omh_context:
        return _generic_catalog_listing_question(text)
    if any(marker in text for marker in ("picker", "menu", "workflow picker", "skill picker")):
        return True
    named_hits = len(_specific_capability_named_hits(text))
    if named_hits:
        return False
    if any(phrase in text for phrase in _SPECIFIC_CAPABILITY_ALIAS_PHRASES):
        return False
    if _is_specific_capability_question_shape(text):
        return False
    if any(marker in text for marker in _GENERIC_OMH_CAPABILITY_LISTING_MARKERS):
        return True
    return _generic_catalog_listing_question(text)


def _generic_catalog_listing_question(text: str) -> bool:
    has_collection = any(marker in text for marker in _GENERIC_PICKER_COLLECTION_MARKERS)
    has_listing_intent = any(marker in text for marker in _GENERIC_CATALOG_LISTING_MARKERS)
    return has_collection and has_listing_intent


def _is_specific_capability_question_shape(text: str) -> bool:
    text = text.strip().lower()
    return any(
        marker in text
        for marker in (
            "what can omh do for ",
            "what can oh-my-hermes do for ",
            "can omh help with ",
            "can oh-my-hermes help with ",
            "does omh support ",
            "does oh-my-hermes support ",
        )
    )


def _native_entrypoint_next_action(message: str) -> str:
    normalized = unicodedata.normalize("NFKC", message).casefold()
    if any(marker in normalized for marker in ("./", "preview", "autocomplete", "미리보기", "자동완성", "안 떠", "안떠", "안 보", "안보")):
        return "show_command_preview"
    return "choose_skill"


def _router_picker_recommendation(
    query: str,
    *,
    matched: tuple[str, ...],
    score: int,
    next_action: str = "choose_skill",
) -> dict[str, object]:
    definition = _router_skill_definition()
    wrapper_guidance = (
        "Render the OMH command preview or fallback Open omh card in chat; do not ask the user to approve `omh list` for catalog discovery."
        if next_action == "show_command_preview"
        else "Render the OMH workflow picker in chat; do not ask the user to approve `omh list` for catalog discovery."
    )
    return {
        "skill": definition.name,
        "description": definition.description,
        "category": definition.category,
        "phase": definition.phase,
        "hermes_role": definition.hermes_role,
        "handoff_policy": definition.handoff_policy,
        "reasoning_demand": definition.reasoning_demand,
        "score": score,
        "confidence": "high",
        "matched": list(matched),
        "why": "Matched the OMH workflow picker entry point.",
        "next_action": next_action,
        "evidence_boundary": (
            "Skill picker routing is not plan acceptance, dispatch, execution, review, CI, or verification evidence."
        ),
        "wrapper_guidance": wrapper_guidance,
        "suggested_prompt": f"Use oh-my-hermes for: {query}",
    }


@lru_cache(maxsize=1)
def _router_skill_definition() -> SkillDefinition:
    return _skill_definition_by_name(_ROUTER_SKILL)


@lru_cache(maxsize=128)
def _skill_definition_by_name(name: str) -> SkillDefinition:
    for definition in routable_definitions():
        if definition.name == name:
            return definition
    raise RuntimeError(f"{name} skill definition is missing")


def _task_card_overrides_explicit_invocation(
    task_card: dict[str, object] | None,
    *,
    explicit_prefix: bool,
    explicit_skill: str = "",
) -> bool:
    if not isinstance(task_card, dict):
        return False
    task_type = task_card.get("task_type")
    if task_type == "omh_cli_maintenance":
        # The maintenance card is matched by alias substring, so a skill whose
        # own name contains one is claimed by it: `codegraph-refresh` reads as
        # `refresh`, `model-setup` and `websearch-setup` as `setup`,
        # `skill-health` as `health`. Overriding unconditionally meant naming
        # any of those four ran the maintenance path instead.
        #
        # A named workflow outranks an alias found inside its own name. Nothing
        # is lost for the real commands: of update/setup/doctor/uninstall/
        # install/list only `doctor` is also a routable skill, and its card
        # already routes to `doctor`, so the two agree.
        return not explicit_skill or explicit_skill == task_card.get("selected_workflow_rail")
    if task_type == "router_design_feedback":
        return not explicit_prefix
    return False


def route_chat_event(
    event: dict[str, Any] | str,
    *,
    source: str = "generic",
    limit: int = 3,
    min_confidence: str = "high",
    skill_policy: dict[str, object] | None = None,
    tracker_host_context: Mapping[str, object] | None = None,
) -> dict[str, object]:
    if source not in CHAT_SOURCES:
        raise ValueError(f"unsupported chat source: {source}")
    tracker_content = (
        normalize_tracker_content(event, host_context=tracker_host_context)
        if isinstance(event, dict)
        else None
    )
    if tracker_content is not None:
        routed = route_chat_message(
            "$github-event-ops",
            source="github",
            limit=limit,
            min_confidence=min_confidence,
            skill_policy=skill_policy,
        )
        routed["tracker_content"] = tracker_content
        return routed
    return route_chat_message(
        extract_message_text(event),
        source=source,
        limit=limit,
        min_confidence=min_confidence,
        skill_policy=skill_policy,
    )


def public_route_payload(decision: dict[str, object], *, include_message: bool = False) -> dict[str, object]:
    route = dict(decision)
    route["recommendations"] = _compact_recommendations(route.get("recommendations", []))
    route["routing_instruction"] = _routing_instruction(
        str(route["action"]),
        str(route["selected_skill"]),
        str(route["candidate_skill"]),
        str(route.get("reason_code", "")),
    )
    route["routing_prompt_template"] = _routing_prompt_template(
        str(route["action"]),
        str(route["selected_skill"]),
        str(route["candidate_skill"]),
        str(route["reason"]),
        reason_code=str(route.get("reason_code", "")),
    )
    if not include_message:
        route.pop("routing_prompt", None)
    if not route.get("task_card"):
        route.pop("task_card", None)
    if not route.get("learning_candidate_card"):
        route.pop("learning_candidate_card", None)
    workflow_route_plan = compact_workflow_route_plan(route.get("workflow_route_plan"))
    if workflow_route_plan:
        route["workflow_route_plan"] = workflow_route_plan
    else:
        route.pop("workflow_route_plan", None)
    route["route_explanation"] = route_explanation_payload(route)
    return route


def route_explanation_payload(route: dict[str, object]) -> dict[str, object]:
    """Build a compact human-facing explanation without storing the raw message."""
    action = str(route.get("action", "fallback"))
    selected = str(route.get("selected_skill", ""))
    harness = str(route.get("selected_harness", "")) or primary_harness_for_skill(selected)
    recommendation = _selected_recommendation(route)
    next_action = _route_next_action(route, recommendation)
    claim_boundary = _route_claim_boundary(route, recommendation)
    why = _route_explanation_reason(route)
    not_evidence_yet = _not_evidence_from_boundary(claim_boundary)
    # `selected` keys the harness and recommendation lookups above; `public` is
    # the name a reader is shown and can type back. Everything below this line
    # is prose for a person, so it takes `public` -- the comment on
    # `selected_workflow` said as much while five sibling fields still printed
    # the catalog key.
    public = public_workflow_identifier(selected)
    headline = _route_explanation_headline(action, public, next_action)
    next_action_label = with_public_skill_names(_route_next_action_label(next_action))
    summary = _route_explanation_summary(action, public, next_action, next_action_label, why)
    return {
        "schema_version": ROUTE_EXPLANATION_SCHEMA_VERSION,
        # The public identifier, not the catalog key: `selected` still drives
        # the harness and recommendation lookups above, which resolve against
        # catalog names, but what a wrapper renders has to be a name the user
        # can actually invoke (#1249).
        "selected_workflow": public,
        "selected_harness": harness,
        "action": action,
        "confidence": str(route.get("confidence", "low")),
        "score": _int_value(route.get("score", 0)),
        "why_this_workflow": why,
        "next_action": next_action,
        "next_action_label": next_action_label,
        "recommended_reply": _route_recommended_reply(action, public, next_action, next_action_label, not_evidence_yet),
        "primary_action_label": _route_primary_action_label(action, public, next_action),
        "primary_action_hint": _route_primary_action_hint(
            action,
            public,
            next_action,
            next_action_label,
            not_evidence_yet,
        ),
        "not_evidence_yet": not_evidence_yet,
        "claim_boundary": claim_boundary,
        "headline": headline,
        "summary": summary,
        "rendering_hint": "Show this as the compact why / next / not-yet-evidence card in chat surfaces.",
    }


def explicit_skill_invocation(
    message: str,
    definitions: list[SkillDefinition] | None = None,
    query: RoutingQuery | None = None,
) -> str | None:
    message = executable_routing_text(message)
    definitions = definitions or routable_definitions()
    names = {definition.name for definition in definitions}
    selected = (
        explicit_skill_name(message, names, query)
        or _verb_invoked_skill_name(message, names)
        or _verb_invoked_public_display_name(message, names)
    )
    # Explicit naming cannot turn employer work into candidate work. This
    # consumer also feeds the fast path, which bypasses recommendation guards.
    normalized = normalized_phrase(message)
    if selected == "ai-job-search" and employer_hiring_intent(normalized, routing_tokens(normalized)):
        return None
    return selected


# An invocation verb that introduces an explicit skill mention mid-message.
# "use ulw-qa on the setup wizard" arrives here as "use ultraqa on the setup
# wizard" after the display-name rewrite; only leading-position or sigil forms
# counted as explicit before, so the guard fast paths won it instead.
_VERB_INVOCATION_CUES = frozenset({"use", "run", "invoke", "apply"})
# Politeness or sequencing openers that may precede the verb without changing
# the imperative reading.
_VERB_INVOCATION_LEADING_FILLERS = frozenset({"please", "pls", "kindly", "ok", "okay", "now", "first", "then"})


def _verb_invoked_public_display_name(message: str, names: set[str]) -> str | None:
    """Resolve an imperative public label that intentionally remains uncanonicalized."""

    public_names = {
        display_name: canonical_name
        for display_name, canonical_name in _canonical_skill_by_display_name().items()
        if canonical_name in names and display_name != canonical_name
    }
    display_name = _verb_invocation_candidate(message)
    canonical_name = public_names.get(display_name)
    if (
        canonical_name is not None
        and _verb_invocation_name_is_distinctive(display_name)
        and not _explicit_skill_candidate_is_negated(message, display_name, canonical_name)
    ):
        return canonical_name
    return None


def _verb_invocation_candidate(message: str) -> str:
    """Only the first non-filler and its next word can invoke a skill."""
    words = (_invocation_token(match.group()) for match in re.finditer(r"\S+", message))
    for word in words:
        if word not in _VERB_INVOCATION_LEADING_FILLERS:
            return next(words, "") if word in _VERB_INVOCATION_CUES else ""
    return ""


def _verb_invoked_skill_name(message: str, names: set[str]) -> str | None:
    """Resolve "use|run|invoke|apply <known-skill-name>" as an explicit invocation.

    Four bounds keep descriptive mentions from stealing routes:

    - The verb must open the message (politeness fillers aside), so a question
      like "how do I use ultraqa?" stays a catalog question, not a dispatch.
    - The skill name must sit immediately after the verb; "run a loop to fix
      the router" never promotes `loop`.
    - Marker words (`omh`, `skill`, ...) are not candidates, so "use skill
      scout ..." keeps its marker-scoped resolution in the policy layer.
    - Only distinctive names are candidates
      (`_verb_invocation_name_is_distinctive`), so "use plan b for the
      rollout" never promotes `plan`.
    """
    candidate = _verb_invocation_candidate(message)
    if (
        candidate in names
        and _verb_invocation_name_is_distinctive(candidate)
        and candidate not in SKILL_INVOCATION_MARKERS
        and candidate not in OMH_INVOCATION_MARKERS
        and not _explicit_skill_candidate_is_negated(message, candidate)
    ):
        return candidate
    return None


def _verb_invocation_name_is_distinctive(candidate: str) -> bool:
    """True when a name after use|run|invoke|apply can only mean the skill.

    Generic-word catalog names read as ordinary English in descriptive
    sentences: "use plan b for the rollout", "apply team conventions to the
    module", "use wiki style headings in the doc", "run ask before deciding",
    "use research to fix the flaky test", "apply frontend fixes to the login
    page". Promoting those to explicit invocations is doubly destructive --
    the named skill steals the route from heuristic scoring, and
    `explicit=True` makes `active_routing_guard_rules()` return `()`, silently
    disabling every overroute guard. So verb invocation only accepts names
    that cannot appear as ordinary prose: hyphenated names (`ulw-qa`,
    `deep-interview`, `ai-slop-cleaner`) and the coined `ultra*`/`ral*`
    families (`ultraqa`, `ultraperf`, `ralph`, `ralplan`). The token checked
    here is the mention as it survives in the routing message, which after the
    display-name rewrite is also the resolved canonical name (`ulw-qa` arrives
    as `ultraqa`). This is the same generic-name caution policy.py applies to
    bare-first-word invocations (`_bare_first_word_reads_as_a_verb`,
    `_VERB_SHAPED_BARE_INVOCATION_NAMES`); generic names keep their explicit
    paths through sigils, markers, and leading-position forms.
    """
    return "-" in candidate or candidate.startswith(("ultra", "ral"))


def _explicit_loop_signal(message: str, recommendations: list[dict[str, object]]) -> bool:
    has_loop_recommendation = any(str(item.get("skill", "")) == "loop" for item in recommendations[:3])
    if not has_loop_recommendation:
        return False
    return explicit_loop_invocation_signal(message)


def _route_specific_next_action(message: str, *, selected_skill: str, explicit_loop: bool) -> str:
    if selected_skill != "loop":
        return ""
    return _loop_route_next_action(message, explicit_loop=explicit_loop)


def _loop_route_next_action(message: str, *, explicit_loop: bool) -> str:
    try:
        assessment = assess_loopability(message, expose_goal=False)
    except ValueError:
        return "ask_goal_boundary" if explicit_loop else ""
    loopability = str(assessment.get("loopability", ""))
    recommended_next_action = str(assessment.get("recommended_next_action", "")).strip()
    if explicit_loop:
        if loopability == "needs_clarification":
            return recommended_next_action or "ask_goal_boundary"
        if loopability == "direct_task":
            return "route_direct_task"
        if loopability == "external_wait_only":
            return "record_external_wait"
        return "start_loop_cycle"
    return recommended_next_action


def routing_record_payload(
    decision: dict[str, object],
    message: str,
    *,
    source_event_id: str = "",
    channel_ref: str = "",
    user_ref: str = "",
    route_question_mode: Mapping[str, str] | None = None,
) -> dict[str, object]:
    payload = {
        "route_decision": build_route_decision_contract(decision),
        "source": decision["source"],
        "action": decision["action"],
        "selected_skill": decision["selected_skill"],
        "selected_harness": decision["selected_harness"],
        "candidate_skill": decision["candidate_skill"],
        "candidate_harness": decision["candidate_harness"],
        "confidence": decision["confidence"],
        "score": decision["score"],
        "threshold": decision["threshold"],
        "explicit": decision["explicit"],
        "ambiguous": decision["ambiguous"],
        "reason": decision["reason"],
        "message_sha256": hashlib.sha256(message.encode("utf-8")).hexdigest(),
        "message_length": len(message),
        "source_event_id": source_event_id,
        "channel_ref": channel_ref,
        "user_ref": user_ref,
        "recommendations": _compact_recommendations(decision.get("recommendations", [])),
    }
    workflow_route_plan = compact_workflow_route_plan(decision.get("workflow_route_plan"))
    if workflow_route_plan:
        payload["workflow_route_plan"] = workflow_route_plan
    task_card = decision.get("task_card")
    if isinstance(task_card, dict) and task_card:
        payload["task_card"] = task_card
    learning_candidate_card = decision.get("learning_candidate_card")
    if isinstance(learning_candidate_card, dict) and learning_candidate_card:
        payload["learning_candidate_card"] = learning_candidate_card
    if route_question_mode is not None:
        payload["route_question"] = route_question_record(decision, message, route_question_mode)
    return payload


def route_question_record(
    decision: Mapping[str, object],
    message: str,
    route_question_mode: Mapping[str, str],
) -> dict[str, object]:
    """What the route question did on this route, for a metadata-only record.

    `built` says the router produced a question, `asked` that the surface
    handed it out under the mode it read, and `decline_reason` what the
    decline predicate says about it whether or not anything acted on it. In
    `shadow` a declinable question is still asked; the reason is recorded so
    the rate of turns with nothing to decide is readable before a mode acts
    on it. `decision` is the route as the router built it, before any mode
    was applied.
    """
    fields = route_question_mode_fields(dict(route_question_mode))
    built = isinstance(decision.get("route_question"), Mapping)
    return {
        "built": built,
        "asked": built and fields["mode"] != ROUTE_QUESTION_MODE_OFF,
        "decline_reason": route_question_decline_reason(decision, message),
        **fields,
    }


def route_question_observation(
    route: Mapping[str, object],
    message: str,
    route_question_mode: Mapping[str, str],
) -> dict[str, object]:
    """The metadata-only line a live interaction records when it built a question.

    The routing record `omh chat route --record` writes is the only other
    place a route and its question summary are kept, and a Hermes turn through
    `omh_interact` never writes one. This carries the same fields the shadow
    report reads off a routing record -- the request hash, the deterministic
    reading (`action`, `selected_skill`, `candidate_skill`) and the question
    summary -- and nothing else: no message text, no candidate descriptions.
    """
    return {
        "message_sha256": message_digest(message),
        "source": str(route.get("source") or ""),
        "action": str(route.get("action") or ""),
        "selected_skill": str(route.get("selected_skill") or ""),
        "candidate_skill": str(route.get("candidate_skill") or ""),
        "route_question": route_question_record(route, message, route_question_mode),
    }


def _is_ambiguous(recommendations: list[dict[str, object]]) -> bool:
    if len(recommendations) < 2:
        return False
    first = _int_value(recommendations[0]["score"])
    second = _int_value(recommendations[1]["score"])
    return is_ambiguous_scores(first, second)


def _meets_threshold(confidence: str, threshold: str) -> bool:
    return meets_confidence_threshold(confidence, threshold)


def _specific_capability_catalog_match(
    recommendations: list[dict[str, object]],
    message: str,
) -> dict[str, object] | None:
    named_hits = set(_specific_capability_named_hits(message))
    for recommendation in recommendations:
        skill = str(recommendation.get("skill", ""))
        if skill not in named_hits:
            continue
        if not _is_eligible_specific_capability_recommendation(recommendation):
            continue
        return recommendation

    for recommendation in recommendations:
        skill = str(recommendation.get("skill", ""))
        if skill not in _specific_capability_catalog_skills():
            continue
        if not _is_eligible_specific_capability_recommendation(recommendation):
            continue
        matched = _string_list(recommendation.get("matched", []))
        if any(item.startswith("guard:") for item in matched) or any(item.startswith("trigger:") for item in matched):
            return recommendation
    return None


def _is_eligible_specific_capability_recommendation(recommendation: dict[str, object]) -> bool:
    if _int_value(recommendation.get("score", 0)) < _SPECIFIC_CAPABILITY_CATALOG_MIN_SCORE:
        return False
    confidence = str(recommendation.get("confidence", "low"))
    if not _meets_threshold(confidence, "high"):
        return False
    next_action = str(recommendation.get("next_action", ""))
    return bool(next_action and next_action != "clarify_or_route")


@message_cache(maxsize=8192)
def _is_broad_capability_catalog_question(message: str) -> bool:
    text = message.strip().lower()
    if any(phrase in text for phrase in _BROAD_CAPABILITY_CATALOG_PHRASES):
        return True
    if any(phrase in text for phrase in _SPECIFIC_CAPABILITY_ALIAS_PHRASES):
        return False
    if "/" in text or "," in text:
        topic_hits = sum(1 for token in _BROAD_CAPABILITY_TOPIC_TOKENS if token in text)
        if topic_hits >= 2:
            return True
    named_hits = len(_specific_capability_named_hits(text))
    return named_hits >= 2


@lru_cache(maxsize=1)
def _specific_capability_catalog_skills() -> frozenset[str]:
    return frozenset(
        definition.name
        for definition in routable_definitions()
        if definition.name not in _SPECIFIC_CAPABILITY_EXCLUDED_SKILLS
    )


@lru_cache(maxsize=1)
def _specific_capability_phrase_map() -> tuple[_SpecificCapabilityPhrase, ...]:
    entries: list[_SpecificCapabilityPhrase] = []
    for skill in sorted(_specific_capability_catalog_skills()):
        variants = {
            skill,
            skill.replace("-", " "),
            skill.replace("-", "_"),
        }
        for phrase in sorted(variants):
            entries.append(
                _SpecificCapabilityPhrase(
                    skill=skill,
                    phrase=phrase,
                    pattern=_compile_specific_capability_phrase(phrase),
                )
            )
    return tuple(entries)


@message_cache(maxsize=8192)
def _specific_capability_named_hits(message: str) -> tuple[str, ...]:
    text = message.strip().lower()
    matches: list[tuple[int, int, int, str]] = []
    for phrase in _specific_capability_phrase_map():
        for start, end in _specific_capability_phrase_matches(text, phrase):
            matches.append((start, end, len(phrase.phrase), phrase.skill))

    selected: list[str] = []
    selected_ranges: list[tuple[int, int]] = []
    for start, end, _length, skill in sorted(matches, key=lambda item: (-(item[1] - item[0]), item[0], item[3])):
        if any(start < selected_end and end > selected_start for selected_start, selected_end in selected_ranges):
            continue
        if skill not in selected:
            selected.append(skill)
        selected_ranges.append((start, end))
    return tuple(selected)


@message_cache(maxsize=8192)
def _specific_capability_alias_hit(message: str) -> tuple[str, str]:
    text = message.strip().lower()
    if not _is_specific_capability_question_shape(text):
        return ("", "")
    named_hits = _specific_capability_named_hits(text)
    if len(named_hits) == 1:
        return (named_hits[0], named_hits[0])

    hits: list[tuple[int, int, int, str, str]] = []
    for phrase in _specific_capability_alias_phrase_map():
        for start, end in _specific_capability_phrase_matches(text, phrase):
            hits.append((start, end, len(phrase.phrase), phrase.skill, phrase.phrase))
    if not hits:
        return ("", "")

    ordered = sorted(hits, key=lambda item: (-(item[2]), item[0], item[3]))
    first_skill = ordered[0][3]
    first_alias = ordered[0][4]
    if any(
        skill != first_skill and start == ordered[0][0] and end == ordered[0][1]
        for start, end, _size, skill, _alias in ordered[1:]
    ):
        return ("", "")
    return (first_skill, first_alias)


@lru_cache(maxsize=1)
def _specific_capability_alias_phrase_map() -> tuple[_SpecificCapabilityPhrase, ...]:
    entries: list[_SpecificCapabilityPhrase] = []
    for skill, aliases in _SPECIFIC_CAPABILITY_FAST_ALIASES:
        for alias in aliases:
            entries.append(
                _SpecificCapabilityPhrase(
                    skill=skill,
                    phrase=alias,
                    pattern=_compile_specific_capability_phrase(alias),
                )
            )
    return tuple(entries)


@message_cache(maxsize=8192)
def _specific_capability_exact_id_hit(message: str) -> str | None:
    text = message.strip().lower()
    hits: list[str] = []
    for phrase in _specific_capability_phrase_map():
        if "-" not in phrase.phrase and "_" not in phrase.phrase:
            continue
        if phrase.phrase not in (phrase.skill, phrase.skill.replace("-", "_")):
            continue
        if not _specific_capability_phrase_matches(text, phrase):
            continue
        if phrase.skill not in hits:
            hits.append(phrase.skill)
    return hits[0] if len(hits) == 1 else None


def _compile_specific_capability_phrase(phrase: str) -> re.Pattern[str]:
    boundary = r"(?<![a-z0-9_])"
    end_boundary = r"(?![a-z0-9_])"
    return re.compile(f"{boundary}{re.escape(phrase)}{end_boundary}")


def _specific_capability_phrase_matches(
    text: str,
    phrase: _SpecificCapabilityPhrase,
) -> tuple[tuple[int, int], ...]:
    if not phrase.phrase:
        return ()
    return tuple((match.start(), match.end()) for match in phrase.pattern.finditer(text))


def _prioritize_recommendation(
    recommendations: list[dict[str, object]],
    selected: dict[str, object],
) -> list[dict[str, object]]:
    selected_skill = str(selected.get("skill", ""))
    return [selected] + [item for item in recommendations if str(item.get("skill", "")) != selected_skill]


def _recommendation_for_skill(
    recommendations: list[dict[str, object]],
    skill: str,
) -> dict[str, object] | None:
    for item in recommendations:
        if str(item.get("skill", "")) == skill:
            return item
    return None


def _learning_feedback_recommendation(recommendation: dict[str, object]) -> bool:
    return str(recommendation.get("skill", "")) == "workflow-learning" and "guard:workflow_learning" in _string_list(
        recommendation.get("matched", [])
    )


def _heavy_lane_has_concrete_anchor(message: str) -> bool:
    """Detect explicit signals that name a real target for a heavy-lane request.

    Deliberately simple, deterministic string checks -- no regex -- matching a
    fenced code block, a quoted identifier, an issue/PR number, a file path, a
    snake_case/camelCase symbol, or numbered steps. Any hit exempts the message
    from the vagueness gate regardless of its filler/deictic content.
    """
    if "```" in message:
        return True
    for quote in ("`", '"'):
        count = message.count(quote)
        if count >= 2 and count % 2 == 0:
            return True
    for raw_word in message.split():
        if raw_word[-1:] in {".", ")"} and raw_word[:-1].isdigit():
            return True
        word = raw_word.strip("`'\"“”‘’,.;:()[]{}!?#")
        if not word:
            continue
        if raw_word.startswith("#") and word.isdigit():
            return True
        if "/" in word and any(character.isalpha() for character in word):
            return True
        if "." in word:
            stem, _, suffix = word.rpartition(".")
            if stem and suffix and stem[-1].isalpha() and suffix[0].isalpha():
                return True
        if any(character.isupper() for character in word) and any(character.islower() for character in word):
            return True
        if "_" in word and any(character.isalpha() for character in word):
            return True
    return False


def _engine_entry_approval_reason(message: str, skill: str) -> str:
    """Return a reason when `message` only APPROVES something and the winning
    skill earned its place solely by being named in that approval, else "".

    The observed defect (#1638): `the plan is fine, just ship it` dispatches
    `plan` at score 17 and emits a 10,572-character planning artifact -- goals,
    non-goals, decision drivers, options, rejection rationale, acceptance
    criteria -- for a sentence whose content is "yes, go". One word away,
    `the design is fine, just ship it` clarifies. That is not a `plan` problem:
    18 of the catalog's 19 single-word names dispatch on their own name in this
    sentence shape, from `loop` at 45 down to `maestro` at 9.

    `ENGINE_ENTRY_CONFIRMATION_RULE` already states the policy in prose -- an
    accepted plan is planning evidence, not permission -- and the router
    contradicted it in behaviour. This is that rule at the routing layer.

    Why the test is the SENTENCE and not the name. A name-based fix needs a
    list of which catalog names are ordinary words, in every language the
    router accepts, and that list cannot be completed; worse, a word missing
    from it leaves the defect live inside a fix that claims to have handled it.
    The approval vocabulary below is also an incomplete list, but it fails the
    other way: a phrasing it misses simply leaves today's behaviour. Only one
    of the two failure directions is safe, which is what decides it.

    Two conditions, both required.

    (a) The message approves. Matched through `contains_cue_phrase`, the
        router's own folded-phrase helper, never a raw substring test.

    (b) The winning skill's whole case rests on its own name being present.
        Computed, not enumerated: strip the tokens carrying the skill's name
        and re-score. Every one of the 18 loses its match entirely -- including
        `loop`, whose 45 comes from a guard, and `ultraqa`, whose `phase:qa`
        fired on the `qa` inside `ultraqa`. A skill that still matches without
        its name has real evidence and keeps its dispatch.

    (b) is what makes this safe rather than merely quiet: it is far too broad
    alone -- `plan the database migration for the billing service` also loses
    `plan` when the name is stripped -- so (a) is what separates an approval
    from a request, and (b) is what lets a genuine request survive inside one.
    """
    if not skill or not _message_approves(message):
        return ""
    if not _skill_case_rests_on_its_own_name(message, skill):
        return ""
    return f"{_ENGINE_ENTRY_APPROVAL_REASON_PREFIX} `{skill}`: approval is planning evidence, not permission to start it."


def _message_approves(message: str) -> bool:
    """Whether `message` contains an approval phrase at word boundaries.

    Not `contains_cue_phrase`, and the reason is measured rather than stylistic.
    That helper matches its folded phrase and then, as a second arm, the phrase
    with every non-alphanumeric character removed against the message treated
    the same way -- which is right for the cue text it was written for and
    wrong here, because it joins across word boundaries. `is approved` matched
    `this approved lifecycle experiment` (`th|isapproved`), `is fine` matches
    any `this fine`, and a phrase written with trailing punctuation to anchor it
    (`approved, `) compacts to a bare `approved` and matches the adjective.
    Condition (b) caught all three, but a first condition that fires on
    ordinary requests is leaning on the second to be correct.

    So: normalize once, fold punctuation to spaces, pad, and require the phrase
    to sit between spaces. `승인` then stops matching `승인된`, which is the
    same boundary rule doing the same work in a language without word breaks
    inside the phrase.
    """
    folded = normalized_phrase(message)
    spaced = "".join(character if character.isalnum() else " " for character in folded)
    padded = f" {' '.join(spaced.split())} "
    return any(f" {normalized_phrase(phrase).strip()} " in padded for phrase in _ENGINE_ENTRY_APPROVAL_PHRASES)


def _is_one_word_english_reply(message: str) -> bool:
    """Whether the whole of `message` is one listed English reply word.

    Punctuation folds to spaces the way `_message_approves` folds it, so
    `Yes!` and `sure.` are replies and `nope-refactor` is two words.
    """
    folded = normalized_phrase(message)
    words = "".join(character if character.isalnum() else " " for character in folded).split()
    return len(words) == 1 and words[0] in _ROUTE_QUESTION_ONE_WORD_REPLIES


def _skill_case_rests_on_its_own_name(message: str, skill: str) -> bool:
    """Whether `skill` still matches `message` once its own name is taken out.

    Token-level removal via `routing_tokens`, the same technique the heavy-lane
    gate uses on its trigger stems, so a fused or inflected form
    (`achievements` for `achievement`) goes with it.
    """
    stem = normalized_phrase(skill).replace("-", " ")
    remainder_tokens = [
        token
        for token in routing_tokens(normalized_phrase(message), stopwords=set())
        if stem not in token and token not in stem
    ]
    if not remainder_tokens:
        return True
    from .recommend import recommend_skills

    remainder = " ".join(remainder_tokens)
    # Evidence, not presence. With nothing left to match on, the recommender
    # still answers -- `_fallback_recommendations` hands back default
    # candidates, `plan` among them, at score 0 with an empty `matched`. Reading
    # that as "the skill survives without its name" let every Korean approval
    # through: `plan 승인, 배포하자` strips to `승인 배포하자`, which matches
    # nothing, and the fallback row then vouched for the skill it was standing
    # in for.
    return not any(
        item.get("skill") == skill and (item.get("matched") or int(item.get("score", 0) or 0) > 0)
        for item in recommend_skills(remainder, limit=12)
    )


def _is_engine_entry_approval_reason(reason: str) -> bool:
    return reason.startswith(_ENGINE_ENTRY_APPROVAL_REASON_PREFIX)


def _heavy_lane_vagueness_reason(message: str, skill: str) -> str:
    """Return a reason string when `skill` is a heavy lane and `message` is too
    vague to act on, else "".

    A heavy-lane request is vague when it has no concrete anchor (file, path,
    quoted identifier, cased/snake_case symbol, issue/PR number, numbered
    steps, or code block) and, once its own trigger word and generic
    filler/deictic references are stripped, names nothing else at all.
    """
    trigger_stems = _HEAVY_LANE_TRIGGER_TOKEN_STEMS.get(skill)
    if trigger_stems is None:
        return ""
    if len(message.split()) > _HEAVY_LANE_VAGUENESS_MAX_WORDS:
        return ""
    if _heavy_lane_has_concrete_anchor(message):
        return ""
    for token in routing_tokens(normalized_phrase(message)):
        # `normalized_phrase` NFD-decomposes text (diacritic-insensitive
        # matching); recompose to NFC so precomposed Hangul/Kana filler
        # literals can match against it with plain substring replacement.
        remainder = unicodedata.normalize("NFC", token)
        for stem in trigger_stems:
            remainder = remainder.replace(stem, "")
        for filler in _HEAVY_LANE_VAGUENESS_FILLER_SUBSTRINGS:
            remainder = remainder.replace(filler, "")
        if remainder.strip():
            return ""
    return f"{_HEAVY_LANE_VAGUENESS_REASON_PREFIX} `{skill}`: no file/path, module, component, quoted identifier, or error text names it."


def _clarification(
    action: str,
    candidate_skill: str,
    candidate_confidence: str,
    threshold: str,
    reason: str = "",
    *,
    reason_code: str = "",
) -> str:
    if action == "dispatch":
        return ""
    if action == "fallback":
        if reason_code == REASON_CODE_FILE_LOOKUP:
            return "Answer this as a file or text lookup, or ask for the target file/path if it is missing."
        if reason_code == REASON_CODE_CODE_BACKLOG:
            return "Make the listed code changes in this session, one after another; open no OMH workflow or child agents."
        if reason_code in DIRECT_ANSWER_REASON_CODES:
            return "Answer directly in the current chat; do not open an OMH workflow unless the user asks for one."
        return "Ask which workflow or outcome the user wants before choosing a specialist skill."
    if _is_heavy_lane_vagueness_reason(reason) and candidate_skill in _HEAVY_LANE_VAGUENESS_CLARIFICATION_TEMPLATES:
        return _HEAVY_LANE_VAGUENESS_CLARIFICATION_TEMPLATES[candidate_skill]
    if _is_engine_entry_approval_reason(reason):
        # Purpose-written, because the generic line is wrong twice here. It
        # offers the skill the person just approved -- "Ask whether to use
        # `plan`" answers an acceptance by proposing to plan again -- and it
        # reports "confidence was high, below threshold high", which is a
        # contradiction: this route was suppressed on its shape, not on its
        # score. What the rule asks for instead is a restatement of what would
        # start, and a wait.
        return _ENGINE_ENTRY_APPROVAL_CLARIFICATION
    if reason == DAG_ULW_CANCEL_OR_RUN_REASON:
        return _DAG_ULW_CANCEL_OR_RUN_CLARIFICATION
    return f"Ask whether to use `{candidate_skill}`; confidence was {candidate_confidence}, below threshold {threshold}."


def _routing_prompt(
    action: str, selected_skill: str, candidate_skill: str, reason: str, message: str, *, reason_code: str = ""
) -> str:
    return _routing_prompt_template(
        action, selected_skill, candidate_skill, reason, reason_code=reason_code
    ).replace("{message}", message)


def _routing_prompt_template(
    action: str, selected_skill: str, candidate_skill: str, reason: str, *, reason_code: str = ""
) -> str:
    instruction = _routing_instruction(action, selected_skill, candidate_skill, reason_code)
    return f"{instruction}\n\nRouting reason: {reason}\n\nUser message:\n{{message}}"


def _routing_instruction(action: str, selected_skill: str, candidate_skill: str, reason_code: str = "") -> str:
    if reason_code == CAPABILITY_OFF_REASON_CODE:
        return (
            "Do not dispatch: the requested workflow's capability family is turned off in this OMH home. "
            "Say so and name the command that turns it back on."
        )
    if action == "clarify" and not candidate_skill and reason_code == REASON_CODE_NO_ENABLED_CANDIDATE:
        return "Use the `oh-my-hermes` router and ask one open clarification question without naming a skill."
    if action == "dispatch":
        return f"Use the `{selected_skill}` workflow for this chat message."
    elif action == "clarify":
        return f"Use the `oh-my-hermes` router before dispatching to `{candidate_skill}`."
    if reason_code == REASON_CODE_FILE_LOOKUP:
        return "Answer this as a file or text lookup; do not dispatch to a workflow keyword unless the user explicitly asks."
    if reason_code == REASON_CODE_CODE_BACKLOG:
        return (
            "Make the listed code changes in this session, one after another; do not open an OMH workflow, picker, "
            "dag-ulw graph, child agents, or coding handoff."
        )
    if reason_code in DIRECT_ANSWER_REASON_CODES:
        return "Answer directly in chat; do not open an OMH workflow, picker, or coding handoff."
    return "Use the `oh-my-hermes` router and ask one concise clarification question."


def _is_heavy_lane_vagueness_reason(reason: str) -> bool:
    return reason.startswith(_HEAVY_LANE_VAGUENESS_REASON_PREFIX)


def _is_plain_direct_answer_question(message: str, *, candidate_score: int) -> bool:
    if candidate_score > 4:
        return False
    text = message.strip().lower()
    if not text:
        return False
    direct_text = _strip_direct_answer_soft_prefix(text)
    if _is_plain_setup_how_to_question(direct_text):
        return True
    if _is_plain_conversational_turn(direct_text):
        return True
    if _is_plain_simple_answerable_request(text, direct_text):
        return True
    if _is_direct_answer_concept_question(text, direct_text):
        return True
    if _is_plain_text_transform_question(text, direct_text):
        return True
    if _is_plain_error_or_log_help_question(text, direct_text):
        return True
    if _contains_direct_answer_blocker(text) or _contains_direct_answer_blocker(direct_text):
        return False
    if any(direct_text.startswith(starter) for starter in _DIRECT_ANSWER_STARTERS):
        return True
    return any(keyword in direct_text for keyword in _DIRECT_ANSWER_KEYWORDS) and "?" in text


# A sentence can carry a routing trigger without asking for anything. "our web
# search bill went up a lot last month" reports a cost, "the research team
# already signed off on this" reports a decision, and "the citation check on
# that PR failed" reports an outcome. None of them wants a workflow. The router
# read them as requests because a trigger match is a substring match and nothing
# weighed whether the sentence asks for work at all.
#
# The weigh-in is deliberately conservative, because a false positive here
# silently drops a real request: it fires only when the message carries a
# settled-report token AND carries no request cue anywhere. An ambiguous
# sentence keeps whatever route it had.
#
# `says` and `said` are deliberately not report tokens. Reported speech is how
# a live problem arrives in this product -- "Customer feedback says the checkout
# click path is broken" is a feedback-triage request wearing a report's grammar
# -- and including them routed that sentence to a direct answer. A report token
# has to name a settled outcome, not the act of relaying one.
#
# English only, and that is a decision rather than an omission. Korean
# past-tense narration is frequently a real request in this product -- the
# missed-OMH recovery lane exists for exactly `리서치 요청했는데 OMH를 안 썼어`,
# which is a past-tense report that must still dispatch. Adding Hangul report
# tokens here would break that lane, so Korean narration keeps its route until
# there is a cue that separates the two.
_NARRATION_REPORT_TOKENS = frozenset(
    {
        "was",
        "were",
        "went",
        "gone",
        "shipped",
        "signed",
        "moved",
        "failed",
        "took",
        "became",
        "happened",
        "already",
        "turned",
        "ended",
    }
)

# Phrases that ask the assistant to act. Multi-word and Korean cues are safe as
# cue phrases; single English words are not, because `contains_cue_phrase`
# matches inside a word and `search` lives inside `research`.
_NARRATION_REQUEST_PHRASES = (
    "please",
    "can you",
    "could you",
    "would you",
    "i need",
    "we need",
    "i want",
    "we want",
    "help me",
    "let us",
    "show me",
    "give me",
    "tell me",
    "해줘",
    "해주",
    "부탁",
    "알려",
    "만들",
    "고쳐",
    "찾아",
    "정리",
    "봐줘",
    "줄래",
    "주세요",
    "해봐",
    "뽑아",
)

# Verbs that are requests wherever they appear, because they are not also the
# nouns this catalog's triggers are made of. "the build failed, fix it" is a
# request even though it opens on a report.
_NARRATION_REQUEST_VERBS = frozenset(
    {
        "find",
        "make",
        "write",
        "build",
        "compare",
        "summarize",
        "summarise",
        "explain",
        "fix",
        "generate",
        "prepare",
        "give",
    }
)

# Verbs that are also ordinary nouns in this domain -- a web search, a citation
# check, the review, the list, a draft. They count as a request only in the
# imperative position, which in English is the first word.
_NARRATION_AMBIGUOUS_REQUEST_VERBS = frozenset(
    {
        "search",
        "look",
        "check",
        "review",
        "list",
        "run",
        "get",
        "show",
        "tell",
        "draft",
        "research",
        "study",
    }
)

# Sentences that state outright that no work is wanted. These win over a request
# cue, because the request word is usually the thing being declined -- "i will
# look up the answer myself, thanks" contains `look up` and asks for nothing.
_NARRATION_DECLINE_CUES = (
    "not asking you to invoke",
    "myself thanks",
    "no action needed",
    "no action required",
    "nothing to do here",
    "never mind",
    "nevermind",
    "i will handle it",
    "we have it covered",
)


def _is_narration_not_request(message: str) -> bool:
    """True when the message reports something rather than asking for work."""
    normalized = normalized_phrase(prepare_routing_text(message).scoring_text)
    if not normalized or "?" in message or "？" in message:
        return False
    if contains_cue_phrase(normalized, _NARRATION_DECLINE_CUES):
        return True
    if contains_cue_phrase(normalized, _NARRATION_REQUEST_PHRASES + _MEMORY_RECALL_INCIDENT_CUES):
        return False
    words = normalized.split()
    if not words:
        return False
    if words[0] in _NARRATION_AMBIGUOUS_REQUEST_VERBS:
        return False
    tokens = routing_tokens(normalized)
    if tokens & _NARRATION_REQUEST_VERBS:
        return False
    return bool(tokens & _NARRATION_REPORT_TOKENS)

def _is_domain_lane_concept_question(message: str) -> bool:
    """True when a domain-lane trigger is being asked about rather than acted on.

    Narrower on purpose than `_is_fast_plain_direct_answer_question`: that helper
    also claims error-and-log help, which is exactly the shape of a real request
    on these lanes ("fix the borrow checker errors"). Only the concept-question
    branch is safe to subtract from a domain lane.
    """
    text = message.strip().lower()
    if not text:
        return False
    return _is_direct_answer_concept_question(text, _strip_direct_answer_soft_prefix(text))


def _is_fast_plain_direct_answer_question(message: str) -> bool:
    text = message.strip().lower()
    if not text:
        return False
    direct_text = _strip_direct_answer_soft_prefix(text)
    if _is_plain_setup_how_to_question(direct_text):
        return True
    if _is_plain_conversational_turn(direct_text):
        return True
    if _is_plain_simple_answerable_request(text, direct_text):
        return True
    if _is_direct_answer_concept_question(text, direct_text):
        return True
    if _is_plain_text_transform_question(text, direct_text):
        return True
    if _is_plain_error_or_log_help_question(text, direct_text):
        return True
    if _contains_direct_answer_blocker(text) or _contains_direct_answer_blocker(direct_text):
        return False
    if not any(
        direct_text.startswith(starter)
        for starter in (
            "please explain",
            "explain ",
            "describe ",
            "tell me ",
        )
    ):
        return False
    keywords = _DIRECT_ANSWER_KEYWORDS + _DIRECT_ANSWER_SETUP_KEYWORDS
    return any(keyword in direct_text for keyword in keywords)


def _strip_direct_answer_soft_prefix(text: str) -> str:
    for prefix in _DIRECT_ANSWER_SOFT_PREFIXES:
        if text.startswith(prefix):
            return text[len(prefix) :].lstrip()
    return text


def _is_plain_setup_how_to_question(text: str) -> bool:
    if not any(text.startswith(starter) for starter in _DIRECT_ANSWER_HOW_TO_STARTERS):
        return False
    if _contains_marker(text, _DIRECT_ANSWER_HARD_BLOCKERS):
        return False
    return any(keyword in text for keyword in _DIRECT_ANSWER_SETUP_KEYWORDS)


def _is_plain_conversational_turn(text: str) -> bool:
    compact = text.strip(" \t\r\n.!?。！？")
    if compact in _DIRECT_ANSWER_ACKNOWLEDGEMENTS or text in _DIRECT_ANSWER_CONTEXT_QUESTIONS:
        return True
    return _is_short_thanks_acknowledgement(text)


_SHORT_THANKS_TOKENS = ("고마워", "감사", "thanks", "thank you", "땡큐")
_SHORT_THANKS_REQUEST_BLOCKERS = (
    "해줘",
    "해주",
    "부탁",
    "please",
    "알려",
    "만들",
    "고쳐",
    "번역",
    "확인",
    "봐줘",
    "돌려",
    "해봐",
)


def _is_short_thanks_acknowledgement(text: str) -> bool:
    normalized = text.strip()
    if "?" in normalized or "？" in normalized:
        return False
    compact = normalized.strip(" \t\r\n.!?。！？")
    if len(compact) > 15:
        return False
    if not any(token in normalized for token in _SHORT_THANKS_TOKENS):
        return False
    if any(verb in normalized for verb in _SHORT_THANKS_REQUEST_BLOCKERS):
        return False
    return True


_DIRECT_ANSWER_REGEX_STARTERS = (
    "write a regex",
    "write a regular expression",
    "write me a regex",
    "give me a regex",
    "정규식 짜",
    "정규식 작성",
    "정규표현식 짜",
    "정규표현식 작성",
)
_DIRECT_ANSWER_TIME_MARKERS = (
    "몇시",
    "몇 시",
    "what time is it",
    "현재 시간",
    "현재 시각",
    "지금 시간",
    "지금 시각",
)


def _is_plain_regex_snippet_request(direct_text: str) -> bool:
    return any(direct_text.startswith(starter) for starter in _DIRECT_ANSWER_REGEX_STARTERS)


def _is_plain_time_question(text: str) -> bool:
    compact = text.strip()
    if len(compact) > 20:
        return False
    return any(marker in compact for marker in _DIRECT_ANSWER_TIME_MARKERS)


def _is_plain_simple_answerable_request(text: str, direct_text: str) -> bool:
    return _is_plain_regex_snippet_request(direct_text) or _is_plain_time_question(text)


def _is_plain_error_or_log_help_question(text: str, direct_text: str) -> bool:
    if _contains_marker(text, _DIRECT_ANSWER_ERROR_HELP_HARD_BLOCKERS) or _contains_marker(
        direct_text,
        _DIRECT_ANSWER_ERROR_HELP_HARD_BLOCKERS,
    ):
        return False
    if any(direct_text.startswith(starter) for starter in _DIRECT_ANSWER_ERROR_HELP_STARTERS):
        return True
    if any(subject in direct_text for subject in _DIRECT_ANSWER_KOREAN_ERROR_HELP_SUBJECTS):
        return any(action in direct_text for action in _DIRECT_ANSWER_KOREAN_ERROR_HELP_ACTIONS)
    return False


def _is_plain_text_transform_question(text: str, direct_text: str) -> bool:
    if _is_single_word_translation_request(direct_text):
        return True
    if _contains_marker(text, _DIRECT_ANSWER_TEXT_TRANSFORM_HARD_BLOCKERS) or _contains_marker(
        direct_text,
        _DIRECT_ANSWER_TEXT_TRANSFORM_HARD_BLOCKERS,
    ):
        return False
    if any(direct_text.startswith(starter) for starter in _DIRECT_ANSWER_TEXT_TRANSFORM_STARTERS):
        return True
    if any(subject in direct_text for subject in _DIRECT_ANSWER_KOREAN_TEXT_TRANSFORM_SUBJECTS):
        return any(action in direct_text for action in _DIRECT_ANSWER_KOREAN_TEXT_TRANSFORM_ACTIONS)
    if _contains_quoted_segment(text) and any(
        action in direct_text for action in _DIRECT_ANSWER_KOREAN_TEXT_TRANSFORM_ACTIONS
    ):
        return True
    return False


_QUOTED_SEGMENT_RE = re.compile(r"['\"“”‘’`]([^'\"“”‘’`]{2,})['\"“”‘’`]")


def _contains_quoted_segment(text: str) -> bool:
    return bool(_QUOTED_SEGMENT_RE.search(text))


def _is_single_word_translation_request(direct_text: str) -> bool:
    if not any(marker in direct_text for marker in ("라는 단어", "라는 말")):
        return False
    return any(action in direct_text for action in ("번역", "한국어로", "영어로"))


def _is_direct_answer_concept_question(text: str, direct_text: str) -> bool:
    if _is_blocked_term_definition_question(direct_text):
        return True
    if _contains_marker(text, _DIRECT_ANSWER_CONCEPT_HARD_BLOCKERS) or _contains_marker(
        direct_text, _DIRECT_ANSWER_CONCEPT_HARD_BLOCKERS
    ):
        return False
    stripped = direct_text.strip(" \t\r\n.!?¿¡。！？")
    if any(stripped.startswith(marker) for marker in _DIRECT_ANSWER_MULTILINGUAL_CONTEXT_QUESTIONS):
        return False
    if _is_what_means_concept_question(direct_text):
        return True
    has_concept_keyword = _contains_concept_keyword(direct_text)
    if any(direct_text.startswith(starter) for starter in _DIRECT_ANSWER_CONCEPT_STARTERS):
        return has_concept_keyword or _is_short_generic_concept_question(direct_text)
    if any(direct_text.startswith(starter) for starter in _DIRECT_ANSWER_MULTILINGUAL_CONCEPT_STARTERS):
        return _is_short_generic_multilingual_concept_question(direct_text)
    if any(marker in direct_text for marker in _DIRECT_ANSWER_KOREAN_CONCEPT_MARKERS):
        return has_concept_keyword or _is_short_generic_korean_concept_question(direct_text)
    if any(marker in direct_text for marker in _DIRECT_ANSWER_MULTILINGUAL_CONCEPT_MARKERS):
        return _is_short_generic_multilingual_concept_question(direct_text)
    concept_text = direct_text.removesuffix("?")
    if (
        concept_text.startswith(_DIRECT_ANSWER_HOW_WORK_STARTER)
        and concept_text.endswith(_DIRECT_ANSWER_HOW_WORK_ENDINGS)
        and _is_short_generic_concept_question(direct_text)
    ):
        return True
    if has_concept_keyword and any(
        direct_text.startswith(starter) for starter in _DIRECT_ANSWER_CONCEPT_EXPLAIN_STARTERS
    ):
        return True
    if any(direct_text.startswith(starter) for starter in _DIRECT_ANSWER_MULTILINGUAL_EXPLAIN_STARTERS):
        return _is_short_generic_multilingual_concept_question(direct_text)
    if any(marker in direct_text for marker in _DIRECT_ANSWER_KOREAN_EXPLAIN_MARKERS):
        return has_concept_keyword or _is_short_generic_korean_concept_question(direct_text)
    if any(marker in direct_text for marker in _DIRECT_ANSWER_MULTILINGUAL_EXPLAIN_MARKERS):
        return _is_short_generic_multilingual_concept_question(direct_text)
    return False


def _is_blocked_term_definition_question(text: str) -> bool:
    tail = ""
    stripped = text.strip(" \t\r\n.!?¿¡。！？")
    for starter in _DIRECT_ANSWER_CONCEPT_STARTERS:
        if stripped.startswith(starter):
            tail = stripped[len(starter) :]
            break
    if not tail:
        return False
    tail = re.sub(r"^(?:a|an|the)\s+", "", tail.strip(" \t\r\n.!?¿¡。！？"))
    tail = re.sub(r"\s+(?:in simple terms|simply|exactly)$", "", tail).strip()
    return tail in _DIRECT_ANSWER_BLOCKED_TERM_CONCEPTS


def _is_what_means_concept_question(text: str) -> bool:
    stripped = text.strip(" \t\r\n.!?¿¡。！？")
    if not stripped.startswith("what "):
        return False
    for suffix in (" means", " mean"):
        if stripped.endswith(suffix):
            subject = stripped[len("what ") : -len(suffix)].strip(" \t\r\n.!?¿¡。！？")
            if not subject:
                return False
            words = _word_tokens(subject)
            return 1 <= len(words) <= _DIRECT_ANSWER_GENERIC_CONCEPT_MAX_WORDS
    return False


def _is_short_generic_concept_question(text: str) -> bool:
    tail = text
    for starter in _DIRECT_ANSWER_CONCEPT_STARTERS:
        if text.startswith(starter):
            tail = text[len(starter) :]
            break
    tail = tail.strip(" \t\r\n.!?")
    if not tail:
        return False
    words = _word_tokens(tail)
    return 1 <= len(words) <= _DIRECT_ANSWER_GENERIC_CONCEPT_MAX_WORDS


def _is_short_generic_korean_concept_question(text: str) -> bool:
    compact = text.strip(" \t\r\n.!?")
    if not compact:
        return False
    if not any("\uac00" <= character <= "\ud7a3" for character in compact):
        return False
    return len(compact) <= _DIRECT_ANSWER_GENERIC_KOREAN_CONCEPT_MAX_CHARS


def _is_short_generic_multilingual_concept_question(text: str) -> bool:
    compact = text.strip(" \t\r\n.!?¿¡。！？")
    if not compact:
        return False
    for starter in _DIRECT_ANSWER_MULTILINGUAL_CONCEPT_STARTERS + _DIRECT_ANSWER_MULTILINGUAL_EXPLAIN_STARTERS:
        if compact.startswith(starter):
            compact = compact[len(starter) :].strip(" \t\r\n.!?¿¡。！？")
            break
    for marker in _DIRECT_ANSWER_MULTILINGUAL_CONCEPT_MARKERS + _DIRECT_ANSWER_MULTILINGUAL_EXPLAIN_MARKERS:
        compact = compact.replace(marker, "")
    compact = compact.strip(" \t\r\n.!?¿¡。！？")
    if not compact:
        return False
    words = _word_tokens(compact)
    if words:
        return len(words) <= _DIRECT_ANSWER_GENERIC_CONCEPT_MAX_WORDS
    return len(compact) <= _DIRECT_ANSWER_GENERIC_KOREAN_CONCEPT_MAX_CHARS


def _contains_concept_keyword(text: str) -> bool:
    for marker in _DIRECT_ANSWER_CONCEPT_KEYWORDS:
        if not marker.isascii():
            if marker in text:
                return True
            continue
        parts = marker.split()
        pattern = r"(?<![A-Za-z0-9])" + r"\s+".join(re.escape(part) for part in parts) + r"(?![A-Za-z0-9])"
        if re.search(pattern, text):
            return True
    return False


def _word_tokens(text: str) -> tuple[str, ...]:
    cleaned = "".join(character if character.isalnum() else " " for character in text)
    return tuple(cleaned.split())


def _contains_direct_answer_blocker(text: str) -> bool:
    return _contains_marker(text, _DIRECT_ANSWER_BLOCKERS)


@message_cache(maxsize=0)
def _marker_words(text: str) -> str:
    return f" {' '.join(''.join(character if character.isalnum() else ' ' for character in text).split())} "


def _contains_marker(text: str, markers: tuple[str, ...]) -> bool:
    word_text = _marker_words(text)
    for marker in markers:
        if marker.isascii() and marker.replace("-", "").replace(" ", "").isalnum():
            if f" {marker} " in word_text:
                return True
        elif marker in text:
            return True
    return False


def _compact_recommendations(recommendations: object) -> list[dict[str, object]]:
    if not isinstance(recommendations, list):
        return []
    compact: list[dict[str, object]] = []
    for item in recommendations:
        if not isinstance(item, dict):
            continue
        compact.append(
            {
                "skill": str(item.get("skill", "")),
                "score": _int_value(item.get("score", 0)),
                "confidence": str(item.get("confidence", "low")),
                "matched": _string_list(item.get("matched", [])),
                "reasoning_demand": _resolved_reasoning_demand(item),
                "next_action": str(item.get("next_action", "")),
                "evidence_boundary": str(item.get("evidence_boundary", "")),
                "wrapper_guidance": str(item.get("wrapper_guidance", "")),
            }
        )
    return compact


def _selected_recommendation(route: dict[str, object]) -> dict[str, object]:
    selected = str(route.get("selected_skill", ""))
    recommendations = route.get("recommendations", [])
    if not isinstance(recommendations, list):
        return {}
    first: dict[str, object] = {}
    for item in recommendations:
        if not isinstance(item, dict):
            continue
        if not first:
            first = item
        if str(item.get("skill", "")) == selected:
            return item
    return first


def _route_next_action(route: dict[str, object], recommendation: dict[str, object]) -> str:
    route_next_action = str(route.get("route_next_action", "")).strip()
    if route_next_action:
        return route_next_action
    action = str(route.get("action", "fallback"))
    if action == "dispatch":
        if str(route.get("selected_skill", "")) == "ultrawork" and _route_is_coding_status_request(route):
            return "show_coding_handoff_status"
        return str(recommendation.get("next_action") or "dispatch_to_workflow")
    reason_code = str(route.get("reason_code", ""))
    if action == "fallback" and reason_code == REASON_CODE_FILE_LOOKUP:
        return "answer_file_lookup"
    if action == "fallback" and reason_code in DIRECT_ANSWER_REASON_CODES:
        return "answer_directly"
    if action == "clarify":
        return "answer_clarification"
    return "ask_one_clarification"


def _route_is_coding_status_request(route: dict[str, object]) -> bool:
    reason = str(route.get("reason", "")).lower()
    if "coding progress questions" in reason or "progress/status" in reason:
        return True
    recommendations = route.get("recommendations", [])
    if not isinstance(recommendations, list):
        return False
    for recommendation in recommendations:
        if not isinstance(recommendation, dict):
            continue
        matched = {str(item) for item in recommendation.get("matched", []) if str(item)}
        if {"guard:coding_progress_status", "guard:coding_handoff_status"} & matched:
            return True
    return False


def _route_claim_boundary(route: dict[str, object], recommendation: dict[str, object]) -> str:
    reason_code = str(route.get("reason_code", ""))
    if reason_code == REASON_CODE_FILE_LOOKUP:
        return "No OMH workflow, execution, or file inspection has started."
    if reason_code in DIRECT_ANSWER_REASON_CODES:
        return "No OMH workflow, picker, handoff, execution, or file inspection has started."
    boundary = str(recommendation.get("evidence_boundary", "")).strip()
    if boundary:
        return boundary
    if str(route.get("action", "")) == "dispatch":
        return "Routing guidance is not workflow execution evidence."
    return "No execution has started."


def _route_explanation_reason(route: dict[str, object]) -> str:
    reason = str(route.get("reason", "")).strip()
    if reason:
        return _human_route_reason(reason)
    clarification = str(route.get("clarification", "")).strip()
    if clarification:
        return clarification
    return "Selected from catalog metadata, trigger phrases, and deterministic guardrail policy."


def _human_route_reason(reason: str) -> str:
    for prefix in (
        "Matched guard/trigger metadata; ",
        "Matched high-level task abstraction before workflow routing. ",
    ):
        if reason.startswith(prefix):
            return _capitalize_sentence(reason[len(prefix) :])
    return reason


def _capitalize_sentence(value: str) -> str:
    text = value.strip()
    if not text:
        return ""
    return text[:1].upper() + text[1:]


def _route_explanation_headline(action: str, selected: str, next_action: str) -> str:
    if action == "dispatch":
        return f"Use `{selected}` for this request."
    if action == "clarify":
        return "Ask one question before choosing a workflow."
    if next_action == "answer_file_lookup":
        return "Answer as a file or text lookup."
    if next_action == "answer_directly":
        return "Answer directly in chat."
    return "Keep this in the router until the target is clear."


def _route_explanation_summary(
    action: str,
    selected: str,
    next_action: str,
    next_action_label: str,
    why: str,
) -> str:
    if action == "dispatch":
        return f"`{selected}` is selected because {why} Next action: {next_action_label} (`{next_action}`)."
    if action == "clarify":
        return f"The router needs one clarification before dispatch. Best candidate: `{selected}`."
    if next_action == "answer_file_lookup":
        return f"Answer directly as a file or text lookup; do not dispatch a workflow. Reason: {why}"
    if next_action == "answer_directly":
        return f"Answer directly without opening an OMH workflow. Reason: {why}"
    return f"The router should not dispatch yet. Reason: {why}"


def _route_recommended_reply(
    action: str,
    selected: str,
    next_action: str,
    next_action_label: str,
    not_evidence_yet: list[str],
) -> str:
    if action == "dispatch":
        suffix = not_evidence_reply_suffix(
            not_evidence_yet,
            fallback=" This is routing guidance, not execution evidence.",
        )
        return f"I will use `{selected}` first and start by {next_action_label}.{suffix}"
    if action == "clarify":
        return "I need one clarification before choosing a workflow; no plan or execution has started."
    if next_action == "answer_file_lookup":
        return "I will answer this as a file or text lookup; no file inspection or workflow execution has started."
    if next_action == "answer_directly":
        return "I will answer directly in chat; no OMH workflow, handoff, or execution has started."
    return "I will keep this in the router until the target is clear; no workflow or execution has started."


def _route_primary_action_label(action: str, selected: str, next_action: str) -> str:
    if action == "dispatch":
        return f"Open {selected}"
    if action == "clarify":
        return "Answer clarification"
    if next_action == "answer_file_lookup":
        return "Answer file lookup"
    if next_action == "answer_directly":
        return "Answer directly"
    return "Clarify request"


def _route_primary_action_hint(
    action: str,
    selected: str,
    next_action: str,
    next_action_label: str,
    not_evidence_yet: list[str],
) -> str:
    if action == "dispatch":
        suffix = not_evidence_action_suffix(not_evidence_yet)
        return f"Route to `{selected}` and start by {next_action_label}{suffix}."
    if action == "clarify":
        return "Ask one blocking question, then reroute with the answer."
    if next_action == "answer_directly":
        return "Answer in the current chat without opening a workflow, picker, or handoff."
    return "Answer directly or ask for the missing target before dispatching a workflow."


def _not_evidence_from_boundary(boundary: str) -> list[str]:
    text = boundary.lower()
    if "file inspection" in text:
        items = ["file inspection"]
        if "execution" in text:
            items.append("execution")
        return items
    items: list[str] = []
    for marker, label in _BOUNDARY_MARKER_LABELS:
        if marker in text and label not in items:
            items.append(label)
    peer_review_free_text = text.replace("peer review", "")
    for pattern, label in _BOUNDARY_REGEX_LABELS:
        if pattern.search(peer_review_free_text) and label not in items:
            items.append(label)
    if items:
        return items
    if "prepared" in text:
        return ["execution", "verification", "delivery"]
    if "no execution" in text:
        return ["execution"]
    return ["completion claim without observed evidence"]


def _int_value(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return default
    return default


def _resolved_reasoning_demand(item: dict[str, object]) -> str:
    value = item.get("reasoning_demand")
    if value in {"light", "standard", "heavy"}:
        return str(value)
    skill = str(item.get("skill") or "")
    return next(
        (definition.reasoning_demand for definition in routable_definitions() if definition.name == skill),
        "standard",
    )


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value]
