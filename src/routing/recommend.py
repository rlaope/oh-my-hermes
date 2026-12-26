from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import lru_cache
import re

from ..plugin_bundle.omh.text_fold import message_cache, routing_text_scope
from ..plugin_bundle.omh.data_share_cues import DATA_SHARE_REVIEW_KOREAN_PHRASES, data_share_request_admitted
from ..coding.pi_family_interop import PI_DISTRIBUTION_HOST, RUNTIME_SHORT_NAME, RUNTIME_USER_PHRASE, SCORING_ONLY_TRIGGERS
from ..plugin_bundle.omh.korean_request import SOFTENERS, korean_request, without_particle
from ..plugin_bundle.omh.request_lead import after_courtesy
from ..plugin_bundle.omh.spend_signals import SPEND_GATE_KOREAN_PHRASES, spend_request_clause
from ..skills.catalog import SkillDefinition, builtin_definitions, routable_definitions
from .domain_signals import (
    DomainOperatorOverride,
    DomainRouteSignal,
    excluded_specialist_domain_skills,
    specialist_domain_operator_override,
    specialist_domain_route_signal,
)
from .localization import (
    normalized_phrase,
    phrase_is_spoken,
    routing_terms,
    routing_tokens,
)
from .visual_qa_cues import contains_cue_phrase
from ..plugin_bundle.omh.show_reel_cues import show_reel_request_admitted
from ..plugin_bundle.omh.whole_request_cues import WHOLE_REQUEST_PHRASES, whole_request_skill
from .missed_route import is_missed_route_feedback
from .omh_help import is_omh_docs_question
from .trigger_language_packs import (
    ORIGIN_SHIPPED,
    ORIGIN_USER,
    TriggerLanguagePack,
    is_latin_script,
    load_user_trigger_language_packs,
    merged_holdback_tokens,
    merged_trigger_phrases,
    shipped_trigger_language_packs,
)
from .model_compression_cues import names_a_model_by_parameter_count
from .bot_template_cues import (
    BOT_TEMPLATE_SHARED_PHRASES,
    bot_template_korean_match,
    bot_template_korean_unanchored,
    bot_template_names_the_job,
)
from .heretic_cues import HERETIC_SHARED_PHRASES, heretic_korean_match, heretic_korean_unanchored
from .skill_eval_cues import (
    SKILL_EVAL_JOB_PHRASES,
    SKILL_EVAL_SHARED_PHRASES,
    skill_eval_korean_match,
    skill_eval_korean_unanchored,
)
from .path_signal import PATH_GLOB_SCORE, matching_path_glob, path_mentions
from .query import RoutingQuery
from ..plugin_bundle.omh.hermes_session_commands import LOOP_TIMER_NONE
from .policy import (
    RETIRED_SKILL_TARGETS,
    appearance_edit_request,
    everyday_sense_phrase_unanchored,
    KOREAN_NOUN_PARTICLES,
    PUBLIC_PLUGIN_CONNECTOR_ALIAS_PHRASES,
    PUBLIC_PLUGIN_CONNECTOR_READINESS_CONTEXT_PHRASES,
    PUBLIC_PLUGIN_CONNECTOR_READINESS_EXACT_PHRASES,
    REALTIME_VOICE_CONNECTOR_READINESS_PHRASES,
    RoutingGuardRule,
    SKILL_SCOUT_CANDIDATE_ALIAS_PHRASES,
    SKILL_SCOUT_CANDIDATE_BLOCKER_PHRASES,
    SKILL_SCOUT_CANDIDATE_INTENT_PHRASES,
    _UI_BUILD_SURFACES,
    _explicit_skill_candidate_is_negated,
    active_routing_guard_rules,
    context_query_is_budget_sense,
    dependency_bump_spoken,
    dependency_upgrade_guard_applies,
    employer_hiring_intent,
    explicit_skill_invocation,
    FRONTEND_DESIGN_GUARD,
    frontend_design_guard_applies,
    is_explicit_one_off_request,
    jit_learn_guard_applies,
    llm_wiki_request,
    media_input_operator_guard_applies,
    MODEL_COMPRESSION_ANCHORS,
    MODEL_COMPRESSION_SHARED_PHRASES,
    ops_observability_external_blocked,
    ops_observability_generic_metrics_blocked,
)


_STOPWORDS = {
    "the",
    "and",
    "are",
    "as",
    "for",
    "in",
    "is",
    "of",
    "or",
    "to",
    "with",
    "that",
    "this",
    "when",
    "use",
    "task",
    "request",
    "workflow",
    "skill",
    "agent",
    "hermes",
    "해줘",
    "해주세요",
    "줘",
    "부탁",
    "정리해줘",
}
_FALLBACK_SKILLS = ("oh-my-hermes", "plan", "deep-interview")
_FALLBACK_WHY = "No strong catalog metadata match; start with general routing/planning guidance."
_GUARDRAIL_CANDIDATE_INJECTION_IDS = frozenset(
    {
        "adversarial_qa_before_generic_help",
        # "슬랙 채널 지켜보다가 … 알려줘" scores on gateway-intent-card's platform
        # and notify triggers and on almost nothing of automation-blueprint's.
        "channel_watch_before_gateway_or_connector",
        # "노션 페이지 바뀌면 알려줘" scores on connector-operator's and wiki's
        # platform triggers and on nothing of automation-blueprint's.
        "monitor_trigger_before_connector_or_wiki",
        # "watch PR 42 until its checks finish" scores on ultrawork's `until` and
        # `finish` triggers and on nothing of github-event-ops'.
        "pr_watch_before_loop_or_ultrawork",
        # "센트리 에러 알림 왔어 고쳐줘" and "이 메일 답장하지 말고 작업으로 만들어줘" name no
        # English trigger of app-work-intake, so its guard needs a candidate to land on.
        "app_work_intake_before_connector_or_coding",
        # "회의록 리니어 이슈로 만들어줘" names no operating-rhythm trigger the frozen Korean table holds.
        "meeting_to_issues_before_connector",
        # "does this change introduce a bug?" names no word `code-review`
        # triggers on, so the guard's boost needs a candidate to land on.
        "code_review_request_before_generic_clarify",
        "coding_progress_status_before_clarify",
        "deep_interview_before_generic_plan",
        "direct_coding_task_before_fallback",
        "doctor_health_before_skill_catalog",
        "executor_runtime_readiness_before_generic_advice",
        "feedback_before_coding",
        "gateway_intent_before_feedback_triage",
        # A game request names no UI vocabulary `frontend` triggers on ("슈팅
        # 게임 만들어줘", "make the game feel juicier"), so the guard's boost
        # needs a candidate to land on.
        "frontend_design_before_generic_picker",
        "game_build_before_greenfield_interview",
        # A greenfield request scores 0 on `deep-interview` by construction - the
        # user types "build a todo list", never "interview me" - so without
        # injection the guard's boost has no candidate to land on.
        "greenfield_build_before_generic_picker",
        "hermes_coding_team_before_generic_clarification",
        # A well-formed "I need to learn X before <deadline>" request scores on
        # incident/review words instead of the learning target, so the guard
        # needs a candidate to boost.
        "jit_learn_before_generic_research_or_review",
        "github_event_ops_before_generic_planning",
        "github_issue_intake_before_event_ops_or_feedback",
        # "summarize this 300-page contract pdf" scores on paper-learning's
        # `pdf` and `summarize` tokens and on nothing of its own once the
        # generic words are held back below, so the guard needs a candidate.
        "long_document_reading_before_paper_or_materials",
        "live_info_operator_before_generic_current_facts",
        "research_brief_before_wiki",
        "loop_goal_before_generic_clarification",
        "materials_package_before_report_or_clarify",
        "memory_curation_before_generic_clarification",
        "media_input_operator_before_generic_content_or_direct",
        "named_coding_agent_delivery_before_advisor_or_feedback",
        "ops_observability_before_generic_loop",
        "release_claim_review_before_file_lookup",
        "safe_feature_change_before_generic_plan",
        "img_summary_before_materials_or_delivery",
        "paper_learning_before_materials_or_research_ops",
        # An as-of question names a page and a date, not a research verb, so
        # the web lookup lane scores 0 on it until the guard supplies the
        # candidate its boost lands on.
        "point_in_time_web_before_live_lookup",
        "source_finder_before_generic_web_research",
        "toolbelt_readiness_before_generic_or_visual_fallback",
        "voice_operator_before_generic_clarification",
        "browser_operator_before_generic_clarification",
        "missed_workflow_research_recovery",
        "missed_workflow_operating_record_recovery",
        "product_shaping_before_ops_review",
        "workflow_learning_before_skill_management",
        "omh_quality_improvement_loop_before_feedback_triage",
    }
)
_COMMAND_TRIGGER_PHRASES = frozenset(("/", "./", "/o", "./o", "/om", "./om", "/omh", "./omh", "/skills", "./skills"))
_COMMAND_TRIGGER_PATTERNS = {
    phrase: re.compile(rf"(?<![\w./-]){re.escape(phrase)}(?![\w./-])")
    for phrase in _COMMAND_TRIGGER_PHRASES
}
_TOOLBELT_READINESS_GUARD_ID = "toolbelt_readiness_before_generic_or_visual_fallback"

_ECOSYSTEM_IDENTITY_CONNECTOR_TRIGGER_NOISE = frozenset(
    {
        "agentchat",
        "agy",
        "antigravity",
        "clawsocial",
        "crustocean",
        "genai",
        "keychain",
        "mailbox",
        "matrix",
        "miniverse",
        "oauth",
        "oci",
        "oracle",
        "pairing",
        "websocket",
        "windy",
        "windymail",
    }
)
_GENERIC_TRIGGER_TOKENS = frozenset(
    normalized_phrase(token)
    for token in (
        "같이",
        "것",
        "지금",
        "하고",
        "작업",
        "자연스럽게",
        "좀",
        "이거",
        "그거",
        "요즘",
        "한번",
        "내",
        "문제",
        "자료",
        "확인해줘",
        "정보",
        "계속",
        "상태",
        "write",
        "status",
        "running",
        "natural",
        "naturally",
        "make",
        "check",
    )
)
_RISKY_REFACTOR_GUARD_ID = "risky_refactor_before_cleanup"
_RISKY_REFACTOR_FOLLOWUP_ONLY_SKILLS = frozenset({"ai-slop-cleaner"})
_RISKY_REFACTOR_FOLLOWUP_SCORE_CAP = 7
# The architecture-deepening phrases name `tech-debt-audit` in a clarifying
# question but never dispatch it on their own (#2501 review). Each phrase
# holds the very words the skill's metadata credit reads ("architecture",
# "codebase", "repo", "deepening"), so a sentence that only quotes one -- a
# job post, a README line, a contract -- reached the dispatch bar from the
# phrase alone. Without evidence outside these phrases (another trigger, the
# name, a direct or path match) the score stops below that bar.
_TECH_DEBT_AUDIT_CLARIFY_ONLY_SCORE_CAP = 7
_TECH_DEBT_AUDIT_CLARIFY_ONLY_TRIGGERS = frozenset(
    f"trigger:{normalized_phrase(phrase)}"
    for phrase in (
        "improve the codebase architecture",
        "improve the architecture of this repo",
        "deepening opportunities in this codebase",
        "shallow modules in this codebase",
        "코드베이스 아키텍처 개선해줘",
        "코드 아키텍처 개선해줘",
    )
)
_RISKY_REFACTOR_FOLLOWUP_MATCHED = "guard:risky_refactor_followup_after_plan"
_RISKY_REFACTOR_FOLLOWUP_WHY = (
    "Follow-up only: use cleanup after a reviewed plan locks scope, risks, and verification."
)
_RISKY_REFACTOR_FOLLOWUP_GUIDANCE_PREFIX = (
    "Treat this as a follow-up only after an accepted reviewed plan; do not present cleanup "
    "as the first action for risk-marked refactoring language. "
)
# Complete phrases that mean the adversarial round explicitly. Without the
# direct match these lose to `plan`, which scores 18 on any sentence containing
# the word: "adversarial planning for the redis migration" gave `plan` +5 name,
# +2 phase, +3 trigger token and +6 metadata against this workflow's +6 phrase.
# The boost is sized above that band and below the guard rules', so an explicit
# adversarial request wins while a bare planning request is untouched.
_ADVERSARIAL_CONSENSUS_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "adversarial-consensus",
        "adversarial consensus",
        "adversarial planning",
        "adversarial plan review",
        "red team this plan",
        "red-team this plan",
        "red team the proposal",
        "red-team the proposal",
        "multi-perspective review",
        "multiple perspectives",
        "independent perspectives",
        "attack this proposal",
        "poke holes in this",
        "hyperplan",
        "적대적 검토",
        "다관점 검토",
        "여러 관점에서 검토",
        "레드팀 검토",
        "이 계획 반박",
        "허점 찾아",
    )
)
# Complete phrases that mean building an LLM feature, not discussing one. The
# workflow's own tokens are held back by `_WHOLE_PHRASE_ONLY_TRIGGER_TOKENS`
# below, so without this direct match a full trigger phrase scores only the +6
# phrase credit and loses to whatever else the sentence mentions. The boost is
# sized above the ordinary name/phase/metadata band and below the guard rules',
# so an explicit code-edit request on an LLM component still reaches the coding
# lane rather than this design pass.
#
# Only intent-bearing phrases are listed. The catalog also triggers on the bare
# subject nouns `rag pipeline` and `golden set` (and their Korean forms), and
# they are deliberately NOT boosted here: with the boost they carried
# "refactor the rag pipeline module", "rename the rag pipeline package", and
# "delete the golden set fixture" -- ordinary code edits that name an LLM
# component and belong to the coding lane. Left at the +6 phrase credit those
# sentences route on their verb, while "build a rag pipeline" still lands here.
# `todo-checklist` is built entirely from everyday words, so every one of its
# tokens is held back by `_WHOLE_PHRASE_ONLY_TRIGGER_TOKENS` below. That leaves
# its complete phrases at the bare +6 phrase credit, which loses to the `plan`
# skill's 17 on any sentence containing the word "plan" -- `plan` is its own
# name, phase, metadata and trigger, which is the open defect in #1638. Without
# this boost "declare a plan checklist" and "show the plan todo" route to the
# planning workflow, which is the opposite of what the user asked for.
#
# Only phrases that name the checklist itself are listed. The bare subject nouns
# `todo` and `checklist` are deliberately absent: boosted, they would take "add
# a TODO comment" and "make a checklist of the files you changed" back again,
# which is what the token guard exists to prevent.
_TODO_CHECKLIST_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "todo-checklist",
        "$todo",
        "plan checklist",
        "todo checklist",
        "phase checklist",
        "declare a plan checklist",
        "declare the plan todo",
        "show the plan todo",
        "clear the plan todo",
        "plan todo",
    )
)

# Match the entire original turn. A phrase also hits "close the story book",
# and masking a quoted modifier or stripping a path can hide the real object.
_STORY_CLOSE_REQUESTS = frozenset({
    "close this story, it is done",
    "close this story",
    "close out this story",
    "close the user story",
    "close this code story",
    "wrap up the story",
    "this story is finished",
    "close the story",
})

# The English triggers that count only as the entire request
# (`whole_request_cues`). Contained in a longer message each one scores
# nothing, and its words are neither trigger tokens nor lexical index terms.
# The Korean ones are `ko.json` phrases: contained they keep a pack phrase's
# credit, which asks rather than dispatches.
_WHOLE_REQUEST_TRIGGERS: dict[str, frozenset[str]] = {
    skill: frozenset(normalized_phrase(phrase) for phrase in phrases if phrase.isascii())
    for skill, phrases in WHOLE_REQUEST_PHRASES.items()
}


# `app-debugging` holds back every token its phrases are built from (see
# `_WHOLE_PHRASE_ONLY_TRIGGER_TOKENS`), which leaves a complete phrase at the
# bare +6 credit. That lost "a test fails one run in five in CI" to
# `command-operator` and "two workers write the same row, one update is lost"
# to `ultrawork` -- both execution lanes, which is the misroute #1709 names.
# Listed are the phrases that say a fault's cause is unknown. "root cause" and
# "update is lost" are boosted too, because `EVERYDAY_SENSE_PHRASES` has
# already dropped this skill for a sentence in which none of the words beside
# them is code. "race condition" is not: "watch out for the race condition in
# this handler" is a warning, not a request, and stays a clarify.
_APP_DEBUGGING_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "app-debugging",
        "application debugging",
        "root cause",
        "root-cause",
        "flaky test",
        "flaky tests",
        "test is flaky",
        "intermittent test failure",
        "fails intermittently",
        "fails one run in",
        "passes locally but fails in ci",
        "heisenbug",
        "bug disappears",
        "disappears when i add a print",
        "lost update",
        "update is lost",
        "wrong return value",
        "returns the wrong value",
    )
)

# `relational-db` holds back every token its phrases are built from, which
# left "this query seq-scans 40M rows, what index" and "ALTER TABLE took a
# lock during deploy" at the bare phrase credit, and the second one below the
# plain-question fallback. Listed are the phrases that name database work.
# "relational database" and "query plan" are not: "what is a relational
# database" is a concept question. The phrases that are also ordinary English
# ("what index", "alter table", "took a lock", "need to shard", "partition the
# table") are safe to boost because `EVERYDAY_SENSE_PHRASES` has already
# dropped this skill when no database word stands beside them.
_RELATIONAL_DB_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "relational-db",
        "online migration",
        "migration for a large table",
        "lock-safe ddl",
        "alter table",
        "took a lock",
        "table lock",
        "lock during deploy",
        "create index concurrently",
        "which index",
        "what index",
        "missing index",
        "seq scan",
        "seq-scans",
        "sequential scan",
        "explain analyze",
        "n+1",
        "n+1 query",
        "n+1 queries",
        "need to shard",
        "shard the database",
        "database sharding",
        "table partitioning",
        "partition the table",
        "index bloat",
        "postgres lock",
        "mysql online ddl",
    )
)

# `release-cut` holds back every token its phrases are built from, which left
# "cut a release and tag it" and "set up a canary for this service" at the bare
# phrase credit against `deploy-and-monitor`'s `rollback`. Listed are the
# phrases that name deciding or undoing a release. "canary" alone and "what
# goes in the release" are not: "what is a canary" is a concept question. The
# phrases that are also ordinary English ("cut a release", "release
# candidate") are safe to boost because `EVERYDAY_SENSE_PHRASES` has already
# dropped this skill when no word of shipping software stands beside them.
_RELEASE_CUT_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "release-cut",
        "release cut",
        "cut a release",
        "cut the release",
        "cut a new release",
        "tag a release",
        "tag the release",
        "release candidate",
        "version the release",
        "semver bump",
        "roll back the last deploy",
        "roll back the deploy",
        "roll back the release",
        "roll back to the previous version",
        "rollback trigger",
        "rollback command",
        "canary release",
        "canary deploy",
        "set up a canary",
        "staged rollout",
        "progressive rollout",
        "percentage rollout",
    )
)

# `agent-instructions` holds back every token its phrases are built from.
# Listed are requests to write or keep the file: a verb and the file name. A
# bare "AGENTS.md" or "CLAUDE.md" is not boosted, because "distill these
# lessons into AGENTS.md rule candidates" is `rules-distill` and "explain what
# is in CLAUDE.md" is a question about the file, not a request to write it.
# `skill-eval` names checking a skill folder against the hosts that load it.
# Every word its triggers are built from is ordinary ("skill", "load", "good",
# "harness"), so only complete phrases score. The shared ones are also said of a
# person's ability and reach here only alone or beside a word of agent skills
# (`EVERYDAY_SENSE_PHRASES`); the Korean ones pass `skill_eval_korean_match`.
_SKILL_EVAL_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (*SKILL_EVAL_JOB_PHRASES, *SKILL_EVAL_SHARED_PHRASES)
)

# `heretic` names a training-free edit of a model's behavior. Every everyday
# token its phrases are built from is held back, so only these complete phrases
# score. The shared phrases ("uncensor", "reduce sycophancy", "heretic") are
# also said of a page, an email or a person; the everyday-sense check withdraws
# them before this runs unless they come alone or beside a word of model
# weights. The Korean phrases pass `heretic_korean_match`.
_HERETIC_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        *HERETIC_SHARED_PHRASES,
        "abliteration",
        "abliterate",
        "abliterating",
        "directional ablation",
        "refusal suppression",
        "refusal direction",
        "training-free steering",
        "model steering",
    )
)

_AGENT_INSTRUCTIONS_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "agent-instructions",
        "agent instruction file",
        "agent instructions file",
        "instructions file for agents",
        *(
            f"{verb} {article}{name}"
            for verb in ("set up", "update", "write", "create", "refresh", "maintain", "rewrite")
            for article in ("", "an ", "a ", "our ", "the ", "my ")
            for name in ("agents.md", "claude.md", "gemini.md", ".cursorrules", "cursor rules", "copilot-instructions.md")
        ),
    )
)

# `model-finetuning` holds back every everyday token its phrases are built from.
# Listed are the phrases that name fine-tuning a model. A bare "fine-tuning",
# "sft", "dpo" or "lora" is not: people fine-tune an email or a workout, a DPO
# is a data protection officer, and LoRa is a radio; those route here only
# beside a word of model training (`EVERYDAY_SENSE_PHRASES`).
_MODEL_FINETUNING_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "model-finetuning",
        "model finetuning",
        "model fine-tuning",
        "fine-tune a model",
        "fine-tune the model",
        "fine tune a model",
        "fine tune the model",
        "fine-tuning a model",
        "fine-tuning the model",
        "fine-tuned model",
        "fine-tuned checkpoint",
        "supervised fine-tuning",
        "direct preference optimization",
        "lora adapter",
        "qlora",
        "rlvr",
        "untuned baseline",
        # Two method names side by side name the method choice itself; one of
        # them alone is weak evidence and a DPO is also an officer.
        "sft vs dpo",
        "sft or dpo",
        "sft and dpo",
        "sft then dpo",
        "dpo vs sft",
        "dpo or sft",
    )
)

# `model-compression` holds back every everyday token its phrases are built
# from. Listed are the phrases that name making a model smaller by changing its
# weights: a method phrase, a method verb on a model family, a quantization
# tool. A bare "compress", "quantize", "prune" or "distill" is not: people
# compress a video, quantize a drum track, prune a hedge and distill whisky. A
# method verb on "the model" is listed too; it reaches scoring only beside a
# word of model weights or on its own (`EVERYDAY_SENSE_PHRASES`), because a 3D
# asset or a business model is compressed and distilled as well.
_MODEL_COMPRESSION_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "model-compression",
        *MODEL_COMPRESSION_SHARED_PHRASES,
        *(
            f"{verb} {family}"
            for verb in ("quantize", "quantise", "quantizing", "prune", "pruning", "distill", "distil", "distilling")
            for family in ("llama", "qwen", "deepseek", "gpt-oss")
        ),
        *(f"convert {target} to gguf" for target in ("it", "this model", "the model", "our model", "my model")),
        "quantization-aware training",
        "quantization aware training",
        "model quantization",
        "weight quantization",
        "llm quantization",
        "llm compression",
        "int4 quantization",
        "int8 quantization",
        "fp8 quantization",
        "bitsandbytes quantization",
        "model pruning",
        "2:4 sparsity",
        "model distillation",
        "smaller student model",
        "gptq",
        "awq",
        "sparsegpt",
        "llm-compressor",
        "llmcompressor",
        "llama-quantize",
        "모델 양자화",
        "모델을 양자화",
        "모델 증류",
        "모델을 증류",
        "모델 프루닝",
        "모델을 프루닝",
        "모델 가지치기",
        "양자화 인식 학습",
    )
)
# Korean phrases a game asset, a team's know-how, a photo or distilled water
# share ("3D 모델 경량화", "노하우를 지식 증류", "색상 양자화", "증류수"). They
# are not pack phrases, because the Korean pack has no everyday-sense row to
# withdraw them; each counts as this skill's request only beside a word of
# model weights or a model named by its size
# (`_MODEL_COMPRESSION_KOREAN_WEIGHT_WORDS`, `names_a_model_by_parameter_count`),
# or beside the further words its row lists, all of which must be said. Without
# that, it adds nothing. A word is matched with `phrase_is_spoken`, so a
# particle after it still counts (`gguf로`, `가중치를`). A bit width or 양자화 is
# not a weight word here: a game model is quantized to 8 bits for a retro look,
# and a 3D mesh is compressed with quantized vertices.
_MODEL_COMPRESSION_KOREAN_WEIGHT_WORDS = tuple(
    normalized_phrase(word) for word in (*sorted(MODEL_COMPRESSION_ANCHORS), "가중치", "q4_k_m", "q5_k_m", "q8_0")
)
_MODEL_COMPRESSION_KOREAN_ANCHORED: dict[str, tuple[tuple[str, ...], ...]] = {
    normalized_phrase(phrase): tuple(tuple(normalized_phrase(word) for word in words) for words in further)
    for phrase, further in (
        ("모델 압축", ()),
        ("모델을 압축", ()),
        ("모델 경량화", ()),
        ("모델을 경량화", ()),
        ("증류", ()),
        ("양자화", ()),
        # Know-how is distilled with no model in the sentence.
        ("지식 증류", (("모델",),)),
    )
}
# "distill this 70b into an 8b" names the models by their sizes; one size alone
# is any billion, so it needs a second one or `model` after it.
_MODEL_COMPRESSION_DISTILL_TOKENS = frozenset({"distill", "distil", "distilling", "distilled"})

# `internal-audit` holds back every everyday token its phrases are built from.
# Listed are the phrases that name testing or grading an internal control. A
# bare "sox", "internal control", "control testing" or "material weakness" is
# not: the Red Sox play baseball, a person lacks internal control over
# snacking, a factory tests quality control, and a bridge has a material
# weakness; those route here only beside a word of auditing
# (`EVERYDAY_SENSE_PHRASES`).
_INTERNAL_AUDIT_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "internal-audit",
        "internal audit",
        "internal control audit",
        "test of controls",
        "tests of controls",
        "sox 404",
        "sox testing",
        "sox control",
        "icfr",
        "itgc",
        "itgcs",
        "significant deficiency",
        "control deficiency",
        "deficiency severity",
        "reperform",
        "reperform the control",
        "reperformance",
        "re-performance",
        "audit sampling",
        "attribute sampling",
        "audit evidence",
        "audit workpaper",
        "segregation of duties",
    )
)


# `mobile-release` holds back every everyday token its phrases are built from.
# Listed are the phrases that name releasing through a store. A bare "play
# store", "app store" or "google play" is not: a phone's store app, a gift card
# and a password prompt all say them; those route here only beside a word of
# release work (`EVERYDAY_SENSE_PHRASES`). "app store review" is not boosted:
# a user leaves an app store review.
_MOBILE_RELEASE_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "mobile-release",
        "mobile release",
        "mobile app release",
        "ios release",
        "android release",
        "app store release",
        "app store submission",
        "submit to the app store",
        "app store connect",
        "testflight",
        "play store release",
        "play store rollout",
        "play store staged rollout",
        "google play rollout",
        "play console",
        "internal testing track",
        "closed testing track",
        "phased release",
        "provisioning profile",
        "provisioning profiles",
        "distribution certificate",
        "play app signing",
        "android keystore",
        "upload keystore",
        "privacy manifest",
        "data safety form",
        "required reason api",
        "required reason apis",
    )
)

# `terminal-theme` holds back every token its phrases are built from, which left
# "make my terminal feel like rainy Tokyo at night" tied with two skills that
# take "make" and "terminal" as single words. The "terminal ..." phrases are
# safe to boost because `EVERYDAY_SENSE_PHRASES` has already dropped this skill
# when no word that makes or shows a look stands beside them.
_TERMINAL_THEME_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "terminal-theme",
        "terminal theme",
        "omher theme",
        "terminal background",
        "terminal wallpaper",
        "terminal colour scheme",
        "terminal color scheme",
        "make my terminal feel like",
        "make my terminal look like",
        "theme for my terminal",
        "theme my terminal",
        "터미널 배경을",
        "터미널 배경으로",
    )
)
_TERMINAL_THEME_KOREAN_MOOD_WORDS = frozenset(normalized_phrase(word) for word in ("느낌으로", "분위기로"))

# `data-pipelines` holds back every everyday token its phrases are built from.
# Listed are the phrases that name pipeline work. A bare "backfill",
# "lineage" or "duplicate events" is not: a team backfills a position, a family
# has a lineage, and a calendar has duplicate events; those phrases route here
# only beside a word of data engineering (`EVERYDAY_SENSE_PHRASES`).
_DATA_PIPELINES_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "data-pipelines",
        "data pipeline",
        "data pipelines",
        "etl pipeline",
        "etl job",
        "etl backfill",
        "airflow dag",
        "airflow etl",
        "airflow backfill",
        "dbt model",
        "spark job",
        "kafka topic",
        "kafka events",
        "kafka consumer",
        "data backfill",
        "replay events",
        "replay the events",
        "event replay",
        "exactly-once",
        "data lineage",
        "data quality check",
        "schema evolution",
        "late arriving data",
    )
)

# `iac-change` holds back every everyday token its phrases are built from.
# Listed are the phrases that name a tool's own operation on infrastructure.
# A bare "terraform" is not: "what is terraform" is a concept question. "cost
# delta" and "drift detection" are not either, since they are ordinary English
# without a word of infrastructure beside them. "helm upgrade" is not: "pods
# stuck in CrashLoopBackOff after helm upgrade" is a failure to debug, and it
# stays a clarification. "helm chart" is safe to boost because
# `EVERYDAY_SENSE_PHRASES` has already dropped this skill when no word of
# infrastructure stands beside it.
_IAC_CHANGE_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "iac-change",
        "iac change",
        "infrastructure as code",
        "infrastructure-as-code",
        "terraform plan",
        "terraform apply",
        "terraform state",
        "terraform drift",
        "terraform module",
        "terraform change",
        "tofu plan",
        "pulumi preview",
        "pulumi up",
        "cloudformation change set",
        "helm diff",
        "helm chart",
        "helm chart change",
        "kubectl apply",
        "kubectl diff",
        "kubernetes manifest",
        "kubernetes manifests",
        "k8s manifest",
        "k8s manifests",
        "staged apply",
        "stage the apply",
    )
)

# `security-event-response` holds back every token its phrases are built from,
# which left "we committed a secret, what now" and "is this dependency's license
# OK for us" at the bare phrase credit. Listed are the phrases that name an
# event on shipped code. "cve", "reachability analysis" and "license ok" are
# not: "what is a CVE" is a concept question, and "license ok" is a driver's
# licence as often as a dependency's. The phrases that are also ordinary English
# ("security advisory", "leaked secret") are safe to boost because
# `EVERYDAY_SENSE_PHRASES` has already dropped this skill when no word of code
# stands beside them.
_SECURITY_EVENT_RESPONSE_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "security-event-response",
        "security event response",
        "triage this cve",
        "cve in our dependency",
        "cve in a dependency",
        "security advisory",
        "dependabot alert",
        "dependabot security",
        "vulnerable dependency",
        "vulnerability in our dependency",
        "npm audit",
        "committed a secret",
        "committed an api key",
        "leaked secret",
        "leaked a secret",
        "leaked credential",
        "leaked api key",
        "leaked an api key",
        "leaked aws key",
        "leaked an aws key",
        "secret in git history",
        "secret in the history",
        "dependency license",
        "dependency's license",
        "license compatibility",
        "gpl dependency",
        "agpl dependency",
    )
)

# `git-workflow` holds back every token its phrases are built from, which left
# "resolve this merge conflict" and "clean up this branch's history before
# review" at the bare +6 credit against `code-review`'s 12 on "review". Listed
# are the phrases that name a git operation. The ones that are also ordinary
# English ("resolve the conflict", "force push", "cherry-pick", "bisect",
# "rewrite history") are safe to boost because `EVERYDAY_SENSE_PHRASES` has
# already dropped this skill when no git word stands beside them.
_GIT_WORKFLOW_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "git-workflow",
        "git workflow",
        "merge conflict",
        "merge conflicts",
        "rebase conflict",
        "conflict markers",
        "resolve the conflict",
        "resolve this conflict",
        "git bisect",
        "bisect",
        "which commit broke",
        "find the commit that broke",
        "rewrite history",
        "rewrite the history",
        "branch history",
        "branch's history",
        "interactive rebase",
        "squash commits",
        "squash the commits",
        "force push",
        "force-push",
        "force-with-lease",
        "git reset",
        "lost commit",
        "cherry-pick",
        "stacked prs",
        "stacked branches",
        "rebase the stack",
        "detached head",
    )
)

# `commit-pr-authoring` holds back every token of its phrases, which leaves a
# complete phrase at +6: "fill in the pull request description for this
# branch, the unit tests passed" then went to `verification-gate` on "tests
# passed". Listed are the phrases that name the text being written. The PR
# phrases are safe to boost because `EVERYDAY_SENSE_PHRASES` has already
# dropped this skill when nothing beside them is code.
_COMMIT_PR_AUTHORING_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "commit-pr-authoring",
        "commit message",
        "commit messages",
        "squash message",
        "pr body",
        "pr description",
        "pull request body",
        "pull request description",
        "pr template",
    )
)

_LLM_APP_DEV_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "llm-app-dev",
        "llm app development",
        "llm application development",
        "build an llm app",
        "build an llm feature",
        "llm feature development",
        "build a rag pipeline",
        "retrieval augmented generation",
        "structured output schema",
        "json schema output",
        "prompt versioning",
        "llm eval suite",
        "llm 앱 개발",
        "llm 애플리케이션 개발",
        "llm 기능 개발",
        "rag 파이프라인 구축",
        "구조화된 출력 스키마",
        "프롬프트 버전 관리",
        "llm 평가셋",
    )
)
# A public board is a publication destination. The OMH agent board and the
# coding status board are coordination surfaces that happen to share the word,
# and "what is a public message board?" is a concept question. So the match
# needs both halves: a public-board destination phrase and the model-powered
# product that would publish to it. Neither half is creditable on its own,
# which is also why this stays a matcher rather than a trigger phrase: a
# `public board` trigger would put `public`, `board`, and `posting` into this
# workflow's trigger tokens, which is the same class of generic vocabulary the
# `llm-app-dev` token hold-back below already exists to keep out of it.
#
# English only: the destination vocabulary belongs in the trigger language
# packs the way every other non-English phrase does, and no pack carries this
# intent yet. A non-English public-board request still reaches the workflow
# through its existing LLM-app-development pack phrases.
_PUBLIC_BOARD_DESTINATION_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "public board",
        "public message board",
        "public bulletin board",
        "public posting board",
        "public discussion board",
        "public forum board",
        "posting board",
    )
)
_PUBLIC_BOARD_PRODUCT_TERMS = frozenset(
    {
        "agent",
        "agents",
        "assistant",
        "bot",
        "chatbot",
        "llm",
    }
)
_FAILURE_SIGNAL_AUDIT_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "failure-signal-audit",
        "failure signal audit",
        "silent failure hunter",
        "silent failure audit",
        "hidden failure audit",
        "false green audit",
        "실패 신호 감사",
        "실패 신호",
    )
)
_ACCESSIBILITY_AUDIT_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "accessibility-audit",
        "accessibility audit",
        "a11y audit",
        "a11y architect",
        "wcag audit",
        "wcag 2.2",
        "wcag 2.2 aa",
        "screen reader",
        "keyboard navigation",
        "focus order",
        "focus trap",
        "target size",
        "touch target",
        "접근성 감사",
        "접근성 검토",
        "접근성 검사",
        "스크린리더",
        "키보드 내비게이션",
        "포커스 순서",
        "터치 타깃",
    )
)
_BUILD_FAILURE_TRIAGE_EXPLICIT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "build-failure-triage",
        "build failure triage",
        "build failure",
        "build fix",
        "build failed",
        "build failing",
        "compile error",
        "compilation error",
        "typecheck failed",
        "typecheck failure",
        "type check failed",
        "tsc failed",
        "lint failed",
        "lint failure",
        "test failed",
        "test failure",
        "tests failed",
        "ci failed",
        "ci failure",
        "github actions failed",
        "pr checks failed",
        "pr check failure",
        "dco failed",
        "dco failure",
        "pytest failed",
        "pytest failure",
        "npm build failed",
        "cargo build failed",
        "빌드 실패",
        "빌드 고쳐",
        "컴파일 에러",
        "타입체크 실패",
        "테스트 실패",
        "CI 실패",
        "체크 실패",
        "DCO 실패",
    )
)
_BUILD_FAILURE_TRIAGE_OVERRIDE_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "build-failure-triage",
        "build failure triage",
        "triage",
        "minimal fix",
        "minimal-fix",
        "minimal safe fix",
        "root cause",
        "root-cause",
        "diagnose",
        "classify",
        "failure log",
        "log into",
        "원인",
        "분류",
        "최소 수정",
    )
)
_FIXED_OR_PASS_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "fixed",
        "resolved",
        "passed",
        "passing",
        "green",
        "now passes",
        "now passing",
        "고쳤",
        "수정 완료",
        "해결",
        "통과했",
        "통과됨",
        "통과 완료",
    )
)
_VERIFY_OR_MERGE_READY_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "verify",
        "verification",
        "verification gate",
        "verify before merge",
        "merge readiness",
        "merge-ready",
        "ready to merge",
        "before merge",
        "evidence matrix",
        "fresh rerun",
        "rerun evidence",
        "검증",
        "머지 가능",
        "머지 전",
    )
)
_BUILD_OR_CHECK_CONTEXT_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "build",
        "compile",
        "typecheck",
        "type check",
        "tsc",
        "lint",
        "test",
        "tests",
        "pytest",
        "ci",
        "github actions",
        "pr check",
        "pr checks",
        "check",
        "checks",
        "dco",
        "failure",
        "failed",
        "failing",
        "빌드",
        "컴파일",
        "타입체크",
        "테스트",
        "체크",
        "실패",
    )
)
_HARNESS_SESSION_INVENTORY_INTENT_PHRASES = (
    "harness-session-inventory",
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
    # pi-family-runtime hosts; bare "pi" belongs to Raspberry-Pi routing, so pi only
    # appears inside longer phrases here.
    f"{PI_DISTRIBUTION_HOST} session inventory",
    "opencode session inventory",
    f"{RUNTIME_USER_PHRASE} session inventory",
    "pi session inventory",
    "find previous coding session",
    "recover coding session",
    "previous codex coding session",
    f"previous {PI_DISTRIBUTION_HOST} coding session",
    "previous pi coding session",
    "coding session recall",
    "세션 인벤토리",
    "지난 코딩 세션",
    "코딩 세션 복구",
    "세션 기억 복구",
    "하네스 드리프트",
    "mcp 인벤토리",
    "mcp 설정 드리프트",
    "워크트리 인벤토리",
    "커넥터 드리프트",
)
_HARNESS_SESSION_INVENTORY_INTENT_TOKENS = frozenset(
    {"inventory", "drift", "adapter", "adapters", "lifecycle", "인벤토리", "드리프트"}
)
_HARNESS_SESSION_INVENTORY_CONTEXT_TOKENS = frozenset(
    {
        "mcp",
        "harness",
        "harnesses",
        "session",
        "sessions",
        "connector",
        "connectors",
        "worktree",
        "worktrees",
        "config",
        "configs",
        "codex",
        "claude",
        "hermes",
        # pi-family-runtime hosts. Bare "pi" cannot appear here: routing tokens are
        # three characters or longer, so it is unreachable as a token.
        PI_DISTRIBUTION_HOST,
        "opencode",
        RUNTIME_SHORT_NAME,
        "wrapper",
        "하네스",
        "세션",
        "커넥터",
        "워크트리",
    }
)


@dataclass(frozen=True)
class RecommendationPolicy:
    next_action: str
    evidence_boundary: str
    wrapper_guidance: str


@dataclass(frozen=True)
class _PreparedDefinition:
    definition: SkillDefinition
    policy: RecommendationPolicy
    trigger_phrases: tuple[str, ...]
    command_trigger_phrases: tuple[str, ...]
    plain_trigger_phrases: tuple[str, ...]
    trigger_tokens: frozenset[str]
    name_phrase: str
    description_phrase: str
    use_when_phrase: str
    category_phrase: str
    phase_phrase: str
    metadata_tokens: frozenset[str]
    # The skill's own name when it is a single word, else "". See
    # `_one_word_self_name`.
    one_word_self_name: str
    # Trigger-pack phrases every word of which is held back. See
    # `_held_back_pack_phrases`.
    held_back_pack_phrases: frozenset[str] = frozenset()


_DEFAULT_POLICY = RecommendationPolicy(
    next_action="show_workflow_guidance",
    evidence_boundary="Routing guidance is not execution evidence.",
    wrapper_guidance="Route conservatively and show the missing decision before claiming work started.",
)
# #1782: where a lane's verdict, finding set or QA result goes once it exists.
# One sentence shared by `verification-gate`, `code-review` and `ultraqa`, so
# the destination and the claim boundary cannot drift apart between them. The
# store is `native_completion/v1` (src/plugin_bundle/omh/completion_store.py);
# a row there is what a model declared, never what the host observed.
RECORD_SENTENCE = (
    "Persist {subject} with `omh_todo action=record` (kind={kind}) under the scope checkpoint so a "
    "later session can read it; the stored row stays a model declaration, never observed evidence."
)
_SKILL_POLICIES = {
    "meta-router": RecommendationPolicy(
        next_action="present_meta_route",
        evidence_boundary="A meta-routing decision names the workflow(s) to run; it is not execution, review, CI, or merge evidence.",
        wrapper_guidance="Reason over the /omh remainder, consult the live catalog with omh recommend --json, exclude meta-router itself, and present the chosen workflow or chain with its evidence boundary.",
    ),
    # `llm-app-dev` sits in the `delivery` category for its reasoning demand and
    # role, but the category policy is idea-to-deploy's app delivery loop --
    # idea, decision, plan, deploy, monitor. That is the wrong card: this
    # workflow never reaches deploy, and its output is a build handoff with rail
    # decisions, not a release stage rail.
    "llm-app-dev": RecommendationPolicy(
        next_action="prepare_llm_app_build",
        evidence_boundary=(
            "An LLM app build handoff is not a provider call, an observed eval run, a token or cost measurement, "
            "implementation, review, CI, or merge evidence; telemetry no run reported stays null and is never estimated."
        ),
        wrapper_guidance=(
            "Show the rail decisions, the output schema and its repair path, the prompt artifact layout, and the eval "
            "deliverables; keep model responses, eval results, token counts, and cost unobserved until a run reports them."
        ),
    ),
    "cancel": RecommendationPolicy(
        next_action="cancel",
        evidence_boundary="Cancellation is observed only after the wrapper records the state change.",
        wrapper_guidance="Stop the active workflow state in the wrapper; do not create a plan, handoff, or execution claim.",
    ),
    "operating-rhythm": RecommendationPolicy(
        next_action="prepare_operating_record",
        evidence_boundary="An operating rhythm record is not evidence that a meeting, scrum, sprint, retro, decision, or action item happened.",
        wrapper_guidance="Prepare or update the local operations artifact; mark decisions and actions as prepared until supplied notes or acceptance are observed.",
    ),
    "report-package": RecommendationPolicy(
        next_action="prepare_report_package",
        evidence_boundary="A report package or PPT-ready outline is not source-review completion, stakeholder approval, presentation delivery, or binary PPTX export evidence.",
        wrapper_guidance="Prepare a Markdown/JSON report outline from supplied inputs; keep missing numbers and approvals explicit.",
    ),
    "materials-package": RecommendationPolicy(
        next_action="prepare_material_package",
        evidence_boundary=(
            "A material package is not binary export, render QA, formula recalculation, stakeholder approval, "
            "delivery, or external upload evidence."
        ),
        wrapper_guidance=(
            "Prepare a material_artifact/v1 plan with target formats, source inputs, assumptions, missing inputs, "
            "QA ladder, and an executor-neutral generation handoff when a binary file is needed."
        ),
    ),
    "img-summary": RecommendationPolicy(
        next_action="prepare_visual_prompt_card",
        evidence_boundary=(
            "A prepared image-card brief is not generated image, visual QA, sharing, posting, attachment, or delivery evidence."
        ),
        wrapper_guidance=(
            "Prepare visual_prompt_card/v1 with short image-safe copy, generation prompt, negative prompt, "
            "language/aspect metadata, and visual_observation/v1 evidence requirements. Show generate action only "
            "when image_generation_capability/v1 is connected; otherwise route to image_generation_setup/v1 to choose "
            "a GPT image tool, existing Hermes connector, generic image tool, or prompt-only path."
        ),
    ),
    "apple-design": RecommendationPolicy(
        next_action="prepare_apple_design_brief",
        evidence_boundary=(
            "An Apple design brief is prepared guidance, not Apple certification, implementation, accessibility PASS, visual QA, "
            "browser evidence, review, CI, deployment, or merge evidence."
        ),
        wrapper_guidance=(
            "Prepare apple_design_brief/v1 with mode, explicit visual target, platform convention, target/version/framework/input/surface/state, current tokens, "
            "applicable source records, observation-versus-hypothesis findings, remediation owners, and visual_status not_observed unless supplied evidence proves otherwise. For product visuals, prepare apple_visual_direction/v1 and name the available image-generator, renderer, or frontend execution boundary without claiming generation or rendering; when image generation is unavailable, use an authorized available renderer or selected coding owner before prompt-only preparation."
        ),
    ),
    "frontend": RecommendationPolicy(
        next_action="prepare_frontend_handoff",
        evidence_boundary=(
            "A frontend brief is not implementation, browser verification, Lighthouse/Core Web Vitals, accessibility, "
            "deployment, or visual QA evidence until observed executor or wrapper evidence exists."
        ),
        wrapper_guidance=(
            "Prepare frontend_design_brief/v1 with design_system_contract/v1, route/state/viewport matrix, "
            "accessibility/performance expectations, implementation handoff, and visual_qa_required/v1."
        ),
    ),
    "backend": RecommendationPolicy(
        next_action="prepare_backend_handoff",
        evidence_boundary=(
            "A backend service contract is not implementation, a running service, an applied migration, an integration "
            "run, load evidence, or deployment until observed executor or wrapper evidence exists."
        ),
        wrapper_guidance=(
            "Prepare backend_service_contract/v1 with auth_boundary_map/v1, error_path_table/v1, "
            "response_shape_contract/v1, schema_migration_plan/v1 when storage is touched, and a "
            "backend_implementation_handoff/v1 naming the stack and its first reference."
        ),
    ),
    "rust": RecommendationPolicy(
        next_action="prepare_rust_handoff",
        evidence_boundary=(
            "A Rust change contract is not compilation, clippy cleanliness, a passing test, a Miri run, a sanitizer "
            "run, or a loom-style concurrency run until observed executor or wrapper evidence exists."
        ),
        wrapper_guidance=(
            "Prepare rust_change_contract/v1 opening with ub_escalation_verdict/v1, then ownership_shape/v1, "
            "error_and_api_contract/v1, rust_gate_list/v1, and ub_discipline_checklist/v1 as blocking items whenever "
            "the change touches unsafe, raw pointers, FFI, MaybeUninit, or a lock-free primitive."
        ),
    ),
    "native-debugging": RecommendationPolicy(
        next_action="prepare_native_debug_plan",
        evidence_boundary=(
            "A native debugging plan is not a reproduction, a breakpoint hit, a read value, a backtrace, a root cause, "
            "or a fix until observed executor or wrapper evidence exists."
        ),
        wrapper_guidance=(
            "Prepare native_fault_statement/v1, hypothesis_set/v1 with at least three hypotheses on distinct axes, "
            "distinguishing_observation_plan/v1, and debugger_session_plan/v1 naming the instrument, breakpoints, "
            "watchpoints, threads, frames, and values the executor reads at each stop."
        ),
    ),
    "release-cut": RecommendationPolicy(
        next_action="prepare_release_plan",
        evidence_boundary=(
            "A release plan is not a pushed tag, a passed approval, a published release, a promoted canary, or a performed "
            "rollback until observed; OMH prepares and the host or CI executes, and a plan is not ready without a named "
            "rollback trigger and the exact command that performs it."
        ),
        wrapper_guidance=(
            "Prepare release_scope/v1 with contents, held items, and the version derived from change classes; release_plan/v1 "
            "ordering freeze, bump, tag, workflow, approval, publish, and notes; rollout_stages/v1 with promotion criteria; "
            "rollback_trigger/v1 naming the signal, threshold, exact command, and who runs it; and release_readiness_verdict/v1."
        ),
    ),
    "agent-instructions": RecommendationPolicy(
        next_action="prepare_instruction_file_update",
        evidence_boundary=(
            "An instruction file update is not a run command, a written file, or a replaced region until observed; only the "
            "marked region changes, a command is verified only by an observed run, and counts and line numbers are refused."
        ),
        wrapper_guidance=(
            "Prepare instruction_file_inventory/v1 with every file and its reader; command_verification_record/v1 marking "
            "each command verified with its observed run or unverified; instruction_region_update/v1 replacing only the text "
            "between the omh:agent-instructions markers; and drift_refusal_note/v1 for any requested count or line number."
        ),
    ),
    "model-finetuning": RecommendationPolicy(
        next_action="prepare_finetune_decision",
        evidence_boundary=(
            "A fine-tuning plan is not a training run, an eval score, or a promoted checkpoint until observed; OMH trains "
            "nothing and runs no eval, and no checkpoint is promoted without a comparison against the untuned baseline."
        ),
        wrapper_guidance=(
            "Prepare finetune_decision/v1 first, returning do_not_finetune when prompting or retrieval closes the gap; "
            "training_method_choice/v1 from the data's shape; training_data_plan/v1 with a held-out split; "
            "baseline_comparison/v1 on the same eval; and checkpoint_promotion_gate/v1 with its margin and tolerance."
        ),
    ),
    "model-compression": RecommendationPolicy(
        next_action="prepare_compression_plan",
        evidence_boundary=(
            "A compression plan is not a quantized, pruned or distilled model, a measured size, or an eval score until "
            "observed; OMH compresses nothing and runs no eval, and no smaller model is kept without the uncompressed "
            "baseline measured on the same task eval."
        ),
        wrapper_guidance=(
            "Prepare compression_target/v1 from the hardware, memory budget and runtime; compression_method_choice/v1 "
            "with the cheapest method first; calibration_data_plan/v1 kept apart from the held-out eval; and "
            "compression_quality_gate/v1 comparing baseline and compressed on the person's own task."
        ),
    ),
    "internal-audit": RecommendationPolicy(
        next_action="prepare_control_test_plan",
        evidence_boundary=(
            "A control test plan is not a pulled population, obtained evidence, or a re-performed control until observed; "
            "OMH reads no ledger and signs off nothing, and no severity grade is given without its stated criteria."
        ),
        wrapper_guidance=(
            "Prepare control_under_test/v1 with the population and its completeness check; sample_design/v1 sized from the "
            "control's frequency; evidence_request/v1 per item; reperformance_record/v1; and deficiency_severity_grade/v1 "
            "derived from stated likelihood, magnitude against materiality, and compensating controls, or withheld."
        ),
    ),
    "data-share-review": RecommendationPolicy(
        next_action="prepare_data_share_review",
        evidence_boundary=(
            "A data share review is not a redacted file until an observed residual scan of the exact file that leaves "
            "counts every class; OMH uploads nothing, keeps no raw value or pseudonym mapping, and decides no lawful basis."
        ),
        wrapper_guidance=(
            "Prepare field_inventory/v1 with each field's class; minimization_plan/v1 with one action per field and the "
            "local path of any pseudonym mapping; residual_scan/v1 with observed counts per class on the shipped file, "
            "or not_observed; and the metadata-only share_record/v1."
        ),
    ),
    "spend-gate": RecommendationPolicy(
        next_action="prepare_pre_spend_card",
        evidence_boundary=(
            "A pre-spend card is not a confirmation, a payment, or a charge; a spend is done only on an observed order id, "
            "transaction id, or receipt header, and OMH moves no money and holds no credential."
        ),
        wrapper_guidance=(
            "Prepare pre_spend_card/v1 from the quote's own source with payee, total with fees and currency, rail, cap, "
            "refund terms, reversibility, and approver; spend_confirmation/v1 from the person's typed yes in this session; "
            "spend_receipt/v1 from an observed receipt; and a metadata-only spend_cap_ledger/v1. Never spend in a run nobody "
            "can answer, and reconcile an unknown outcome before any retry."
        ),
    ),
    "mobile-release": RecommendationPolicy(
        next_action="prepare_mobile_release_plan",
        evidence_boundary=(
            "A store release plan is not an uploaded build, an approved review, or an advanced rollout until the store console "
            "shows it; OMH never builds, signs, uploads, or submits, and no rollout starts without a halt and a hotfix build planned."
        ),
        wrapper_guidance=(
            "Prepare signing_plan/v1 with each asset's expiry and holder and no secret; privacy_declaration_check/v1 against "
            "the shipped SDKs; beta_channel_plan/v1 with its exit checks; staged_rollout_plan/v1 with crash-free and ANR halt "
            "thresholds; and hotfix_plan/v1 with the reserved higher build number."
        ),
    ),
    "data-pipelines": RecommendationPolicy(
        next_action="prepare_pipeline_plan",
        evidence_boundary=(
            "A pipeline plan is not a job run, a backfill, a replay, or a passed quality check until observed; OMH never runs "
            "a pipeline or queries a warehouse, and no replay is planned without an idempotency contract."
        ),
        wrapper_guidance=(
            "Prepare lineage_map/v1 from the orchestrator's graph; schema_change_impact/v1 per downstream reader; "
            "idempotency_contract/v1 naming the sink key; replay_backfill_plan/v1 bounded by window and target; and "
            "data_quality_gate/v1 with the value that stops each load."
        ),
    ),
    "iac-change": RecommendationPolicy(
        next_action="prepare_iac_change_plan",
        evidence_boundary=(
            "An infrastructure change plan is not a plan run, an apply, a passed health gate, or a rollback until observed; "
            "OMH never runs terraform, tofu, pulumi, kubectl or helm, and a stage is not promoted while its gate is prepared."
        ),
        wrapper_guidance=(
            "Prepare drift_assessment/v1 separating existing drift from the change; blast_radius/v1 with every replacement "
            "and destroy from the saved plan; cost_delta/v1 observed or marked unestimated; staged_apply_plan/v1 applying "
            "the reviewed saved plan per environment; and health_gate/v1 and rollback_plan/v1 for every stage."
        ),
    ),
    "security-event-response": RecommendationPolicy(
        next_action="prepare_security_event_response",
        evidence_boundary=(
            "A security event response is not a scan, an advisory read, a rotation, a revocation, or a shipped fix until "
            "observed; OMH never scans, contacts a registry, or rotates a credential, and a leaked secret stays open until "
            "its rotation is observed."
        ),
        wrapper_guidance=(
            "Prepare security_event_record/v1 with the event kind and exposure window; reachability_analysis/v1 citing the "
            "call sites that reach the vulnerable path or their observed absence; containment_plan/v1 with rotation and the "
            "old credential's observed rejection before any history rewrite; and event_closure_verdict/v1 naming every "
            "closing step still prepared."
        ),
    ),
    "relational-db": RecommendationPolicy(
        next_action="prepare_db_change_plan",
        evidence_boundary=(
            "A database change plan is not a query plan, a built index, an applied migration, or a measured lock wait until "
            "observed; OMH never connects to a database, and a migration plan is not ready while any step lacks lock "
            "behaviour or a rollback."
        ),
        wrapper_guidance=(
            "Prepare db_problem_statement/v1 with engine, version, and table sizes; index_proposal/v1 citing the observed "
            "plan; online_migration_plan/v1 giving every step its lock mode, `lock_timeout`, batch size, and rollback; and "
            "migration_readiness_verdict/v1 naming any step that lacks lock behaviour or rollback."
        ),
    ),
    "git-workflow": RecommendationPolicy(
        next_action="prepare_git_repair_plan",
        evidence_boundary=(
            "A git repair plan is not a resolved conflict, a bisect verdict, a rewritten history, or a push until the "
            "user's or executor's git output is observed; OMH runs no git command."
        ),
        wrapper_guidance=(
            "Prepare pushed_state_inventory/v1 first, then git_repair_plan/v1 with every rewriting step marked and a "
            "recovery point before it, `--force-with-lease` for every force-push, and counted or generated files re-derived "
            "from their producer instead of picked in a conflict."
        ),
    ),
    "commit-pr-authoring": RecommendationPolicy(
        next_action="prepare_commit_pr_text",
        evidence_boundary=(
            "Drafted commit and PR text is not a commit, a push, an opened pull request, a test pass, or CI evidence; "
            "`Tested:` carries only commands the evidence ledger records as observed."
        ),
        wrapper_guidance=(
            "Prepare repo_convention_read/v1 from the PR template and the recent log, evidence_ledger/v1 with every command "
            "observed or not_observed, then commit_message_draft/v1 and pr_body_draft/v1 whose `Tested:` and validation "
            "sections project only observed rows; prepared or skipped commands go under `Not-tested:`."
        ),
    ),
    "app-debugging": RecommendationPolicy(
        next_action="prepare_root_cause_investigation",
        evidence_boundary=(
            "A root-cause investigation is not a reproduction, a probe result, a root cause, or a fix until observed "
            "executor or wrapper evidence exists, and no fix is prepared while the reproduction reads not_observed."
        ),
        wrapper_guidance=(
            "Prepare reproduction_record/v1 with the command, observed and expected output, and hit rate; "
            "competing_hypotheses/v1 with at least three hypotheses on distinct axes; "
            "discriminating_observation_plan/v1 ordered cheapest first with the hypotheses each result eliminates; "
            "and fix_handoff/v1 only after the reproduction reads observed."
        ),
    ),
    "accessibility-audit": RecommendationPolicy(
        next_action="prepare_accessibility_audit",
        evidence_boundary=(
            "An accessibility audit is not remediation, implementation, WCAG PASS, screen-reader compatibility, "
            "keyboard proof, browser proof, visual QA, CI, release-readiness, merge-readiness, or merge evidence."
        ),
        wrapper_guidance=(
            "Prepare accessibility_audit_plan/v1 with WCAG 2.2 criteria, semantic_structure_review/v1, "
            "focus_and_keyboard_trace/v1, screen_reader_announcement_map/v1, target_size_and_pointer_review/v1, "
            "contrast_and_reflow_review/v1, and a remediation or visual-qa route when evidence is missing."
        ),
    ),
    "show-reel": RecommendationPolicy(
        next_action="prepare_show_reel",
        evidence_boundary="A brief, storyboard or renderer handoff is not a rendered video, locale/font/voice review, export QA, attachment, receipt or publication. Missing required production evidence keeps HOLD.",
        wrapper_guidance="Prepare audience and language tracks, source/brand rights, three concepts and segment direction, measured timing, selected renderer capability, revision budget, export/QA and source delivery with honest gaps.",
    ),
    "sprite-forge": RecommendationPolicy(
        next_action="prepare_sprite_forge",
        evidence_boundary="A prepared grid contract or command is not generated art or processed frames; require actual frames, aligned sheet and a read-back qc.json with body_scale_cv and anchor_y_std.",
        wrapper_guidance="Confirm the host image tool's grid sheet on #FF00FF, cell size and baseline, isolated Pillow environment and host timeout; regenerate the source on REGENERATE instead of patching frames.",
    ),
    "geospatial-analysis": RecommendationPolicy(
        next_action="prepare_geospatial_analysis",
        evidence_boundary="Prepared CRS checks and commands are not observed spatial computation; require actual geometry, metric summary and hash-checked replay outputs.",
        wrapper_guidance="Confirm supplied polygon layers, explicit source and projected metre CRS, isolated Shapely/PyProj environment and host timeout; inspect actual intersection outputs without silent repairs.",
    ),
    "biomedical-evidence": RecommendationPolicy(
        next_action="prepare_biomedical_evidence",
        evidence_boundary="Source availability is not complete reconciliation, eligibility, diagnosis or treatment advice; missing identity or date evidence remains partial.",
        wrapper_guidance="Confirm public query and exact IDs, capture BioMCP sources through the explicit bounded host terminal, then reconcile local hash-checked captures offline and retain source failures and disagreements.",
    ),
    "ai-job-search": RecommendationPolicy(
        next_action="prepare_ai_job_search",
        evidence_boundary="Prepared career guidance is not verified vacancies, authored documents, independent review or submission; require actual artifacts and typed event read-back.",
        wrapper_guidance="Confirm the career action and private workspace; load the installed method, capture bounded sources, invoke offline validate/merge/summary, write and review requested drafts, and transition only on explicit evidence.",
    ),
    "molecular-docking": RecommendationPolicy(
        next_action="prepare_molecular_docking",
        evidence_boundary="Preflight, installation and tutorial scores are not docking; require genuine pose and finite energy readback, logs and replay hashes. Scores do not establish efficacy or safety.",
        wrapper_guidance="Confirm prepared PDBQT inputs, preparation provenance, binding box, seed and resource limits; explicitly invoke standalone Vina under a host deadline, never an invented ToolUniverse backend.",
    ),
    "visual-qa": RecommendationPolicy(
        next_action="prepare_visual_qa",
        evidence_boundary=(
            "A visual QA plan is not PASS evidence; PASS requires fresh rendered captures after the last relevant edit "
            "plus recorded diff/review, browser interaction, console/network, click-path, and keyboard/accessibility findings "
            "for the covered surfaces when those checks are in scope."
        ),
        wrapper_guidance=(
            "Prepare visual_qa_plan/v1 with capture freshness rules, render_capture_manifest/v1 requirements, "
            "browser_interaction_trace/v1, console_network_health/v1, click_path_state_trace/v1, "
            "accessibility_keyboard_trace/v1, visual_diff_evidence/v1, dual_oracle_visual_review/v1, CJK/text checks, "
            "and a PASS/REVISE/BLOCK verdict."
        ),
    ),
    "workspace-audit": RecommendationPolicy(
        next_action="prepare_workspace_audit",
        evidence_boundary=(
            "A workspace audit is not setup repair, config mutation, secret validation, runtime load, skill mutation, "
            "executor dispatch, implementation, or verification evidence."
        ),
        wrapper_guidance=(
            "Prepare workspace_audit_plan/v1, observed surface_inventory/v1, capability_gap_matrix/v1, "
            "redacted config_security_findings/v1, and a downstream workflow recommendation."
        ),
    ),
    "production-audit": RecommendationPolicy(
        next_action="prepare_production_audit",
        evidence_boundary=(
            "A production audit is not deploy, live traffic, security scan, monitoring health, support readiness, "
            "incident closure, rollback execution, implementation, CI, or merge evidence."
        ),
        wrapper_guidance=(
            "Prepare readiness_matrix/v1, release_gate_verdict/v1, rollback_and_monitoring_plan/v1, "
            "risk_register/v1, and missing production evidence before GO/HOLD/BLOCK."
        ),
    ),
    "verification-gate": RecommendationPolicy(
        next_action="prepare_verification_gate",
        evidence_boundary=(
            "A verification gate plan is not command execution, test pass, review, CI, DCO, merge-readiness, "
            "or merge evidence; stale or missing checks block PASS."
        ),
        wrapper_guidance=(
            "Prepare verification_matrix/v1, record observed_check_results/v1 only from fresh outputs, "
            "and issue claim_verdict/v1 as PASS, HOLD, or BLOCK. "
            + RECORD_SENTENCE.format(subject="that verdict", kind="verification")
        ),
    ),
    "build-failure-triage": RecommendationPolicy(
        next_action="prepare_build_failure_triage",
        evidence_boundary=(
            "A build failure triage plan is not a code fix, dependency install, command rerun, test pass, "
            "CI pass, DCO pass, review, merge-readiness, or merge evidence."
        ),
        wrapper_guidance=(
            "Prepare build_failure_triage_plan/v1, failure_log_digest/v1, failure_cluster_matrix/v1, "
            "root_cause_hypothesis_set/v1, minimal_fix_handoff/v1 when allowed, rerun_plan/v1, "
            "and build_failure_triage_verdict/v1."
        ),
    ),
    "agent-evaluation": RecommendationPolicy(
        next_action="prepare_agent_evaluation",
        evidence_boundary=(
            "An agent evaluation design is not proof that an executor ran, edited code, used tools, incurred cost, "
            "passed tests, or completed review."
        ),
        wrapper_guidance=(
            "Prepare paired_run_decision/v2; retain not_observed until authenticated persisted receipt evidence exists."
        ),
    ),
    "rules-distill": RecommendationPolicy(
        next_action="prepare_rules_distillation",
        evidence_boundary=(
            "A rules distillation candidate is not approved guidance, skill mutation, prompt mutation, docs change, "
            "memory mutation, implementation, verification, review, CI, or merge evidence."
        ),
        wrapper_guidance=(
            "Prepare rules_distillation_plan/v1, principle_candidate_set/v1, duplication_conflict_report/v1, "
            "review_queue/v1, and approved_patch_handoff/v1 only after review approval."
        ),
    ),
    "codebase-onboarding": RecommendationPolicy(
        next_action="prepare_codebase_onboarding",
        evidence_boundary=(
            "A codebase onboarding pack is not setup, dependency install, architecture proof for unobserved surfaces, "
            "executor dispatch, implementation, review, verification, CI, or merge evidence."
        ),
        wrapper_guidance=(
            "Prepare codebase_onboarding_plan/v1, repo_map/v1, reading_path/v1, domain_glossary/v1, "
            "risk_and_unknowns_map/v1, and first_task_runway/v1 from observed repo evidence."
        ),
    ),
    "codebase-uml": RecommendationPolicy(
        next_action="prepare_codebase_uml",
        evidence_boundary=(
            "A generated PlantUML source or render plan is prepared_not_observed; it is not a rendered image, an "
            "attachment, complete architecture, review, CI, or merge evidence."
        ),
        wrapper_guidance=(
            "Scope the view (package, --focus, or module), generate the source with `omh codegraph uml --output`, "
            "render with the plan's exact command, attach the PNG, and read the omissions legend back."
        ),
    ),
    "frontend-refactor": RecommendationPolicy(
        next_action="present_plan",
        evidence_boundary=(
            "A preview change plan or pass selection is prepared_not_observed; it is not an applied refactor, "
            "preserved behavior, test evidence, review, CI, or merge evidence."
        ),
        wrapper_guidance=(
            "Preview first: emit the impact-ordered change plan with per-change safety reasons and the "
            "characterization-test gate; apply is a separate explicit step for the selected executor lane."
        ),
    ),
    "refactor-plan": RecommendationPolicy(
        next_action="prepare_refactor_plan",
        evidence_boundary=(
            "A phase plan, files table, or reconnaissance map is prepared_not_observed; it is not implementation, "
            "migration, verification, review, CI, or merge evidence, and approval of the plan proves no phase ran."
        ),
        wrapper_guidance=(
            "Map affected files, boundaries, coupling, and blast radius from observed evidence, order the five "
            "contracts-first phases with per-phase verification and rollback, ship the files table, and stop at "
            "the approval gate."
        ),
    ),
    "codegraph-refresh": RecommendationPolicy(
        next_action="prepare_codegraph_refresh",
        evidence_boundary=(
            "A codegraph refresh plan is not command execution, artifact write, architecture proof, executor dispatch, "
            "implementation, review, CI, or merge evidence."
        ),
        wrapper_guidance=(
            "Prepare codegraph_refresh_plan/v1 with repo root, refresh depth, build/summary/handoff command choices, "
            "staleness_and_scope_report/v1, `.omh/codegraph/codegraph.json` write requirements, and observed-only "
            "omh_codegraph_summary/v1 or omh_codegraph_context/v1 evidence."
        ),
    ),
    "skill-scout": RecommendationPolicy(
        next_action="prepare_skill_scout",
        evidence_boundary=(
            "A skill scout report is not skill installation, external source trust, marketplace mutation, file copy, "
            "network retrieval, credential use, implementation, review, CI, or proof that a candidate is safe to adopt."
        ),
        wrapper_guidance=(
            "Prepare skill_scout_query/v1, local_skill_candidate_inventory/v1 when observed, "
            "external_skill_candidate_risk_review/v1 when observed, skill_adoption_decision_matrix/v1, "
            "and skill_scout_recommendation/v1 without installing, copying, or trusting candidates."
        ),
    ),
    "skill-health": RecommendationPolicy(
        next_action="prepare_skill_health",
        evidence_boundary=(
            "A skill health dashboard is not install/setup health, live skill execution success, automatic skill mutation, "
            "model training, verification, review, CI, or proof that future routing is fixed."
        ),
        wrapper_guidance=(
            "Prepare the skill health card with catalog/generated/reference surface status, "
            "observed-only failure clusters, pending amendment review, and top safe actions while routing setup "
            "health to doctor and mutation work to reviewed implementation."
        ),
    ),
    "skill-eval": RecommendationPolicy(
        next_action="prepare_skill_eval",
        evidence_boundary=(
            "A skill eval is not a host verdict until `omh skill-eval` output is observed, and a host verdict is not "
            "proof the skill improves results; lift needs a with/without run on the same tasks."
        ),
        wrapper_guidance=(
            "Run `omh skill-eval <dir>` offline with the install root, quote each host row and the count line, list "
            "fixes at their source (not_loaded first), and offer the with/without reference only for a lift question."
        ),
    ),
    "heretic": RecommendationPolicy(
        next_action="prepare_steering_plan",
        evidence_boundary=(
            "A steering plan is not an edited model, a refusal or behavior rate, a KL value or a task score until "
            "observed; OMH edits no weights and runs no model, and no edited model is kept without the unmodified "
            "baseline scored on the same held-out prompts and task."
        ),
        wrapper_guidance=(
            "Prepare steering_target/v1 with the lane (a style behavior or `refusal`), scorer and margin; "
            "contrast_prompt_plan/v1 from the person's prompt sets with a held-out split; steering_damage_gate/v1 "
            "with KL and the held-out task score for every lane; and steering_trial_pick/v1 from the toolkit scripts."
        ),
    ),
    "bot-template": RecommendationPolicy(
        next_action="prepare_bot_template",
        evidence_boundary=(
            "An applied bot template is not a written persona, an installed skill or a created job until Hermes shows "
            "them; every job it creates is paused until the person turns it on."
        ),
        wrapper_guidance=(
            "Load the template from the skill's references, stop at the first missing skill with its one line, append "
            "the persona only after Hermes' approval, create each schedule paused, and list webhooks and apps."
        ),
    ),
    "context-budget-review": RecommendationPolicy(
        next_action="prepare_context_budget_review",
        evidence_boundary=(
            "A context budget review is not exact token usage, provider billing, runtime compaction, executor progress, "
            "or completion evidence."
        ),
        wrapper_guidance=(
            "Prepare context_budget_plan/v1, must_keep_context_pack/v1, summarization_checkpoint_plan/v1, "
            "budget_risk_register/v1, and overflow_recovery_route/v1 while preserving the full objective."
        ),
    ),
    "live-incident-response": RecommendationPolicy(
        next_action="prepare_live_incident_record",
        evidence_boundary=(
            "A live incident record is not a page, a status-page update, a customer send, a rollback, or proof that anything "
            "recovered. Paging and customer communication stay prepared until `connector-operator` returns a result, and "
            "recovery counts only when the named signal is observed at its healthy value."
        ),
        wrapper_guidance=(
            "Prepare live_incident_record/v1: declared severity with the observation that set it, one named commander plus the "
            "remaining roles, an append-only timeline of observations, actions, and decisions, every mitigation marked "
            "temporary or permanent with what removes it, recovery verified against a named signal, and the customer notice "
            "kept prepared until a connector result is observed."
        ),
    ),
    "application-threat-model": RecommendationPolicy(
        next_action="prepare_application_threat_model",
        evidence_boundary=(
            "An application threat model is not a scan, a penetration test, a compliance attestation, or proof that a control "
            "is deployed. A control stays unverified until observed configuration or a passing security test says otherwise, "
            "and the model never covers the agent's own prompt, tool, or credential surface."
        ),
        wrapper_guidance=(
            "Prepare application_threat_model/v1: asset register with data class and loss, trust boundaries with what crosses "
            "and what authenticates the crossing, attack scenarios derived per boundary, one control decision per scenario "
            "with an owner, and a security test per mitigating control naming the observable that fails without it."
        ),
    ),
    "security-safety-review": RecommendationPolicy(
        next_action="prepare_security_safety_review",
        evidence_boundary=(
            "A security safety review is not vulnerability absence, scanner execution, dependency update, credential validity, "
            "sandbox proof, permission change, or remediation evidence. An explicit plugin_risk_audit/v1 result is not plugin "
            "safety approval, import, registration, activation, execution, dependency installation, network access, or CI evidence."
        ),
        wrapper_guidance=(
            "Prepare security_safety_review_plan/v1, threat_surface_map/v1, permission_and_secret_risk_matrix/v1, "
            "prompt_injection_risk_review/v1, safe_action_policy/v1, and remediation_handoff/v1 when needed. Prepare "
            "plugin_risk_audit/v1 only for one explicitly supplied local plugin directory."
        ),
    ),
    "instinct-ledger": RecommendationPolicy(
        next_action="prepare_instinct_ledger",
        evidence_boundary=(
            "An instinct ledger is not hook installation, automatic observation, model training, hidden memory mutation, "
            "skill mutation, prompt mutation, global promotion, import/export, or proof that future behavior changed."
        ),
        wrapper_guidance=(
            "Prepare instinct_ledger_plan/v1, atomic instinct_candidate/v1 items, project_instinct_scope_map/v1, "
            "instinct_promotion_review/v1, and instinct_export_review/v1 when requested while keeping raw observations, "
            "writes, imports, exports, and global promotion observed-only."
        ),
    ),
    "workflow-learning": RecommendationPolicy(
        next_action="audit_learning_readiness",
        evidence_boundary=(
            "A workflow learning trace, eval, audit, candidate, regression case, or export is process-review evidence only; "
            "it is not model training, skill mutation, workflow execution, verification, CI, merge, or proof that future behavior is fixed."
        ),
        wrapper_guidance=(
            "Show the workflow learning card: record trace, run eval, add regression case, audit readiness, export a redacted review bundle, "
            "and keep human-reviewed improvement separate from automatic self-modification."
        ),
    ),
    "automation-blueprint": RecommendationPolicy(
        next_action="prepare_scheduled_ops_blueprint",
        evidence_boundary=(
            "A scheduled ops blueprint is not host cron creation, Hermes automation enablement, gateway delivery, "
            "source retrieval, no-agent execution, plugin load, connector invocation, review, CI, or merge evidence."
        ),
        wrapper_guidance=(
            "Draft prepared_native_blueprint/v1 with schedule, delivery, silence, skill/context chain, and status-card "
            "copy; ask for missing runtime/delivery decisions and record observed evidence only when Hermes or the host runtime provides it."
        ),
    ),
    "market-research": RecommendationPolicy(
        next_action="prepare_market_research",
        evidence_boundary="A market analysis plan is not source retrieval, a calculation result, customer validation, outreach, payment, scheduling, or investment approval evidence.",
        wrapper_guidance="Frame scope, source cutoff and budget; load market sizing, customer evidence or comparable pricing methods as needed, then preserve source IDs, assumptions, contrary evidence and verification gaps.",
    ),
    "research-department": RecommendationPolicy(
        next_action="prepare_research_department_plan",
        evidence_boundary=(
            "A research department plan is not observed source retrieval, synthesis-tool execution, knowledge-store writes, "
            "host cron creation, gateway delivery, conflict resolution, or verified briefing evidence."
        ),
        wrapper_guidance=(
            "Prepare research_department_plan/v1 with Scout, Analyst, and Briefer lanes, source_inbox/v1 buckets, "
            "briefing_status/v1 counts, knowledge-store and synthesis-tool preferences, and observed-only evidence requirements."
        ),
    ),
    "long-document-reading": RecommendationPolicy(
        next_action="prepare_long_document_reading",
        evidence_boundary=(
            "A long document card is not page-count, text extraction, scanned-page OCR, range delegation, hosted OCR, "
            "or whole-document coverage evidence; only ranges the chunk ledger marks covered from observed reads are read."
        ),
        wrapper_guidance=(
            "Prepare long_document_card/v1: probe the page count and scanned flags, plan page ranges sized to the read "
            "budget, extract each range with page anchors, delegate above the range threshold, and close every range "
            "with covered / next / missing before claiming coverage."
        ),
    ),
    "repro-audit": RecommendationPolicy(
        next_action="prepare_repro_audit",
        evidence_boundary="A prepared audit is not imported evidence review, completed evaluation or scientific reproduction. Missing conditions and human confirmation remain unknown.",
        wrapper_guidance="Select acc or acc_norm explicitly, import supplied local Harness results, preserve original and derived hashes, and audit normalized conditions without running a model.",
    ),
    "systematic-review": RecommendationPolicy(
        next_action="prepare_systematic_review",
        evidence_boundary="A prepared screening plan is not reviewer answers, a merge, adjudication or a review team's decision. Agreement is not accuracy; same-model reviewers are not independent.",
        wrapper_guidance="Agree and freeze the criteria and exclusion codes, prepare blind batches, give reviewers A and B only their own task files, merge, and report conflicts, pending records, agreement and the independence label.",
    ),
    "paper-learning": RecommendationPolicy(
        next_action="prepare_paper_learning",
        evidence_boundary=(
            "A paper learning card is not full PDF extraction, figure OCR, external citation checking, math validation, "
            "code reproduction, peer review, or proof that paper claims are true."
        ),
        wrapper_guidance=(
            "Prepare paper_learning_card/v1 with level choice, source_state, coverage ledger, section-by-section outline, "
            "and not-observed extraction/validation boundaries before presenting the explanation as complete."
        ),
    ),
    "ultraperf": RecommendationPolicy(
        next_action="prepare_ultraperf_loop",
        evidence_boundary=(
            "An ultraperf loop is not profiling, benchmark execution, measurement proof, code change, "
            "regression-test completion, review, CI, or merge evidence."
        ),
        wrapper_guidance=(
            "Name the baseline, evaluator command, hot-path hypothesis, reversible fix owner, re-measure step, "
            "and budget tolerance before claiming any performance improvement."
        ),
    ),
    "inference-serving": RecommendationPolicy(
        next_action="prepare_inference_serving",
        evidence_boundary=(
            "An engine verdict, runbook, or benchmark plan is prepared_not_observed; it is not a running server, "
            "rollout evidence, a measured capacity claim, review, CI, or merge evidence."
        ),
        wrapper_guidance=(
            "Decide engine and quantization from the tables, prepare the gated deployment runbook with its "
            "verification commands, and design the benchmark with metrics, load shape, SLO, and metadata; report "
            "every step prepared or observed."
        ),
    ),
    "tech-debt-audit": RecommendationPolicy(
        next_action="prepare_tech_debt_audit",
        evidence_boundary=(
            "A debt ledger is prepared analysis; it is not a completed cleanup, a measured quality improvement, "
            "observed command evidence, review, CI, or merge evidence."
        ),
        wrapper_guidance=(
            "Orient from repo evidence, audit the named dimensions with file:line citations, rank findings by "
            "severity and effort with quick wins and the looks-bad-but-fine list, and reconcile "
            "RESOLVED/NEW/CARRIED against the previous ledger on rerun."
        ),
    ),
    "model-optimization": RecommendationPolicy(
        next_action="run_hermes_research",
        evidence_boundary=(
            "A recognition probe, research synthesis, or drafted calibration is prepared_not_observed; it is not a "
            "routing change, benchmark execution, measured superiority, provider readiness, or merge evidence."
        ),
        wrapper_guidance=(
            "Probe recognition for each new model id first, research official docs before community harness reports "
            "with every finding labeled, then draft trait-to-counter calibration and name routing/pricing placement "
            "surfaces and the measurement close."
        ),
    ),
    "source-finder": RecommendationPolicy(
        next_action="prepare_source_finder_plan",
        evidence_boundary=(
            "A source finder plan is not web search, download, repository clone, file extraction, file hash verification, "
            "license verification, source correctness verification, or downstream processing evidence."
        ),
        wrapper_guidance=(
            "Prepare source_finder_plan/v1 with source_candidate_set/v1, source_acquisition_status/v1, "
            "observation provenance, not-evidence boundaries, and a downstream workflow recommendation."
        ),
    ),
    "jit-learn": RecommendationPolicy(
        next_action="prepare_learning_brief",
        evidence_boundary=(
            "A prepared learning brief is not observed source retrieval, link or currency verification, source "
            "consumption, learning, progress, application, or resolution of the user's original blocker."
        ),
        wrapper_guidance=(
            "Ask one confirmation question before research, even when the request looks complete, and resolve "
            "urgency, current level, and application window one question per turn. Confirm the target as "
            "`Learn X now so I can do/decide Y in context Z by T.`, then prepare a source-gated Markdown brief with "
            "Books, Podcasts, Creators, and Courses ranked by fit, authority, currency, time-to-first-value, and "
            "direct transfer rather than popularity."
        ),
    ),
    "reliability-review": RecommendationPolicy(
        next_action="prepare_reliability_review",
        evidence_boundary="A reliability review is not SLO pass, healthy error-budget, incident closure, remediation completion, verification, review, CI, or merge evidence.",
        wrapper_guidance="Collect service, SLO, incident, metric, and reference boundaries; create remediation handoffs only after an accepted fix direction exists.",
    ),
    "web-research": RecommendationPolicy(
        next_action="run_hermes_research",
        evidence_boundary=(
            "A web lookup route is not observed retrieval, page reading, claim verification, or coding handoff "
            "evidence; web_research_brief/v1 is prepared context."
        ),
        wrapper_guidance=(
            "Keep this in Hermes as one cited retrieval round: ask for the freshness window and version or "
            "jurisdiction scope, cite the source behind each claim with its retrieval date, and name the retrieval "
            "gap rather than answering a current-facts question from recall."
        ),
    ),
    "research": RecommendationPolicy(
        next_action="run_hermes_research",
        evidence_boundary=(
            "A research route is not observed source retrieval, repository reading, claim or license verification, "
            "implementation, or coding handoff evidence; deep_research_dossier/v1 is prepared decision context."
        ),
        wrapper_guidance=(
            "Keep this in Hermes as a source-backed research lane: ask for source boundaries, freshness, version "
            "scope, and declared depth; gather cited evidence, study reference implementations with pinned refs "
            "when the decision needs them, gate contested claims, and report retrieval gaps before any handoff."
        ),
    ),
    "ultraqa": RecommendationPolicy(
        next_action="dispatch_to_workflow",
        evidence_boundary="A QA workflow route is not observed scenario execution, verification, fix evidence, CI, or release readiness evidence.",
        wrapper_guidance=(
            "Run the QA workflow as a Hermes-owned review lane; report scenarios, observed checks, gaps, and any "
            "follow-up handoff separately. "
            + RECORD_SENTENCE.format(subject="the pass/fail result", kind="qa")
        ),
    ),
}
_SKILL_POLICIES.update(
    {
        # Both of these are `category="operator"`, and without an entry here an
        # operator skill falls through to `run_local_operator_check` -- the
        # doctor lane. Routing was correct while the REPLY was doctor's: asking
        # to turn memory off answered "I can check whether OMH is installed and
        # connected correctly." The coverage gates passed because they check
        # that a skill is registered, not that its reply is about that skill.
        "capability-toggle": RecommendationPolicy(
            next_action="apply_capability_toggle",
            evidence_boundary=(
                "A capability policy change records which OMH family surfaces this install offers; it is not "
                "Hermes reconfiguration, uninstall, execution, review, CI, or merge evidence."
            ),
            wrapper_guidance=(
                "Name the capability family and the requested state, list the workflows it withholds and the core "
                "skills it always retains, and state the command that reverses it. Never guess the family."
            ),
        ),
        "terminal-theme": RecommendationPolicy(
            next_action="make_terminal_theme",
            evidence_boundary=(
                "A written theme is not a readable one until `omher theme check` exits 0, and not a shown one until "
                "`omher theme apply` says it is visible."
            ),
            wrapper_guidance=(
                "On the computer where omher runs, write one theme folder, run `omher theme check`, `preview` and "
                "`apply`, and end with how to undo it. Touch no other file of omher's."
            ),
        ),
        "mobile-pair": RecommendationPolicy(
            next_action="run_mobile_pair",
            evidence_boundary=(
                "`omh mobile pair` writes one tagged SSH key line and reads host facts; it is not "
                "evidence that the SSH server is on, that the phone connected, or that its host key was pinned."
            ),
            wrapper_guidance=(
                "Explain interactive terminal access as this account and obtain explicit consent before running "
                "`omh mobile pair --allow-interactive --json '<key>'`. Report status, host, port, "
                "user and the ed25519 fingerprint, and hand every administrator or settings-window step back to the "
                "person. Never ask for the phone's secret key."
            ),
        ),
        "running-work-board": RecommendationPolicy(
            next_action="show_running_work_board",
            evidence_boundary=(
                "A running-work board is observed activity metadata; presence is not liveness, and it is not "
                "result, verification, review, CI, merge-readiness, or merge evidence."
            ),
            wrapper_guidance=(
                "Show one row per unit with its runtime and model, and print the literal unknown wherever nothing "
                "was observed. Never estimate a token count or claim an unfinished unit is still alive."
            ),
        ),
        "todo-checklist": RecommendationPolicy(
            next_action="declare_plan_checklist",
            evidence_boundary=(
                "A checklist item is a plan declaration; an item marked done records what the writer says "
                "happened, and is not execution, verification, review, CI, merge-readiness, or merge evidence."
            ),
            wrapper_guidance=(
                "Declare numbered phases in delivery order with one task per observable outcome, keep exactly one "
                "item active, change a state with `action=advance`, and send the whole list on any `action=set` "
                "write because it replaces rather than merges. Never present an item state as an observed result."
            ),
        ),
        # Without these two entries `achievements` fell to the observability
        # category's `refresh_status` and `wiki` to the knowledge category's
        # `prepare_memory_review`, so a dispatch to either answered with the
        # generic acknowledgement instead of its own card.
        "achievements": RecommendationPolicy(
            next_action="show_achievements_summary",
            evidence_boundary=(
                "An achievements card reflects only locally observed hermes-achievements plugin artifacts; it is not "
                "a session-history rescan, badge recomputation, unlock proof beyond those artifacts, or productivity "
                "evidence."
            ),
            wrapper_guidance=(
                "Summarize unlocked badges, tiers, recent unlocks, and next-tier progress from the locally recorded "
                "achievement artifacts only, and report a number they do not record as unavailable, never zero."
            ),
        ),
        "wiki": RecommendationPolicy(
            next_action="prepare_wiki_blueprint",
            evidence_boundary=(
                "A wiki blueprint is a prepared structure; it is not store creation, external write, connector run, "
                "or memory mutation evidence."
            ),
            wrapper_guidance=(
                "Size the structure to the audience and maintainer, propose one model with its rationale, breaking "
                "conditions, and one alternative, and cap seed pages at ten. Never present the blueprint as a "
                "created store or an observed write."
            ),
        ),
        "github-event-ops": RecommendationPolicy(
            next_action="prepare_github_event_ops_card",
            evidence_boundary="A GitHub event ops card is not webhook delivery, API mutation, label application, review completion, CI rerun, or fix execution evidence.",
            wrapper_guidance="Classify PR, issue, review, and CI events into triage/review/label/fix-handoff actions; record GitHub mutations only when observed.",
        ),
        "app-work-intake": RecommendationPolicy(
            next_action="prepare_app_work_intake_card",
            evidence_boundary="An app work intake card is not an app read, a plan, a dispatch, a PR, a write-back to the source, a thread, or a fix.",
            wrapper_guidance="Read the spec, issue, mail, or alert through the bot's own Hermes tool, choose spec to PR, inbox to work, or alert to fix, and record each write to the app only with its read-back.",
        ),
        "github-issue-intake": RecommendationPolicy(
            next_action="prepare_github_issue_intake",
            evidence_boundary=(
                "A prepared github_issue_intake/v1 package is not issue creation, label application, or any GitHub "
                "mutation evidence; only authorized-connector read-back of repository, author, title, body, labels, "
                "and URL is observed evidence."
            ),
            wrapper_guidance=(
                "Classify the report, ask at most three decision-changing questions, search duplicates, present the "
                "direction check, and require explicit confirmation before handing the scoped create_issue package "
                "to an authorized connector; with no connector, return the complete package plus an explicit blocker."
            ),
        ),
        "agent-board": RecommendationPolicy(
            next_action="prepare_agent_board_card",
            evidence_boundary="An agent board card is not proof that another Hermes target accepted, worked, heartbeat-ed, or completed.",
            wrapper_guidance="Show task, handoff, heartbeat, blocker, and completion states per target/thread; require target-specific evidence before advancing.",
        ),
        "memory-new": RecommendationPolicy(
            next_action="prepare_memory_new",
            evidence_boundary=(
                "A memory candidate is not an approved record or Hermes-native mutation. Hermes-native and external "
                "provider/vector context is not_omh_reviewed, can nominate a candidate only, and a configured Hermes "
                "runtime may transmit rendered OMH prefetch content in its model request."
            ),
            wrapper_guidance=(
                "When the user states a durable fact, preference, or decision, remember one bounded durable candidate "
                "through omh_memory(action=\"capture\"), asking one question only when scope or durability is ambiguous; "
                "refuse secrets, raw logs, transcripts, prompt injection, and temporary progress; or defer uncertain "
                "source/scope/target/retention and external provider/vector content to review."
            ),
        ),
        "memory-sync": RecommendationPolicy(
            next_action="prepare_memory_sync",
            evidence_boundary=(
                "Memory-sync prompt guidance is not Hermes internal memory, MEMORY.md, USER.md, or skill-file mutation "
                "evidence; no OMH surface invokes, applies, or observes a native MEMORY.md/USER.md write, and a "
                "user-approved diff applied through Hermes's native memory tool is Hermes's own act, never OMH evidence."
            ),
            wrapper_guidance=(
                "Use English-canonical claim review with concise Korean help labels and preserved Korean routes. Prepare a "
                "native write diff only; keep not_omh_reviewed Hermes-native/provider/vector context from inheriting OMH approval."
            ),
        ),
        "decision-recall": RecommendationPolicy(
            next_action="show_rejected_decision_recall",
            evidence_boundary="Rejected-decision context is reviewed OMH-local context, not approved memory, Hermes memory, source freshness, or execution evidence.",
            wrapper_guidance="Scope a query to reviewed rejected candidates, preserve tags and stale policy, and keep recall separate from approved-memory writes or execution claims.",
        ),
        "gateway-intent-card": RecommendationPolicy(
            next_action="prepare_gateway_intent_card",
            evidence_boundary="A gateway intent card is not platform login, message send, thread mutation, attachment upload, or delivery evidence.",
            wrapper_guidance="Normalize origin, thread, delivery, silent-update, attachment, and status-update policy before any gateway action is claimed.",
        ),
        "executor-runtime-readiness": RecommendationPolicy(
            next_action="prepare_executor_runtime_readiness",
            evidence_boundary="Runtime readiness is not executor dispatch, plugin load, tool invocation, execution, review, CI, or merge evidence.",
            wrapper_guidance="Compare Codex, Claude Code, Hermes coding, and oh-my runtimes by tools, missing capabilities, credentials, and handoff mode.",
        ),
        "deliverable-package": RecommendationPolicy(
            next_action="prepare_deliverable_package",
            evidence_boundary="A deliverable package card is not binary generation, render QA, formula recalculation, approval, upload, attachment, or delivery evidence.",
            wrapper_guidance="Track prepared, generated, QA, approved, attached, and delivered states separately for PPT/PDF/XLSX/DOCX/HWP/Markdown outputs.",
        ),
        "voice-operator": RecommendationPolicy(
            next_action="prepare_voice_operator_card",
            evidence_boundary="A voice operator card is not speech recognition proof, mobile notification delivery, platform action, or accepted execution evidence.",
            wrapper_guidance="Turn terse voice/mobile requests into concise clarify, plan, status, handoff, or confirmation cards; require confirmation for risky actions.",
        ),
        "browser-operator": RecommendationPolicy(
            next_action="prepare_browser_operator_card",
            evidence_boundary=(
                "A browser operator card is not browser launch, login, credential validation, page mutation, "
                "form submission, scraping, screenshot capture, or successful interaction evidence."
            ),
            wrapper_guidance=(
                "Prepare browser_task_card/v1 with target URL, allowed actions, auth/credential boundary, "
                "destructive confirmation gate, observation manifest slots, and a stop condition before any "
                "browser interaction is claimed."
            ),
        ),
        "workspace-file-operator": RecommendationPolicy(
            next_action="prepare_workspace_file_operator_card",
            evidence_boundary=(
                "A workspace file operator card is not file read, write, copy, move, rename, delete, archive, "
                "permission change, upload, download, or destructive filesystem evidence."
            ),
            wrapper_guidance=(
                "Prepare workspace_file_task_card/v1 with path root, allowed operations, excluded paths, "
                "destructive confirmation gate, observation manifest slots, and a stop condition before any "
                "filesystem action is claimed."
            ),
        ),
        "command-operator": RecommendationPolicy(
            next_action="prepare_command_operator_card",
            evidence_boundary=(
                "A command operator card is not terminal launch, shell execution, package-manager action, test run, "
                "stdout/stderr capture, exit-code success, filesystem mutation, network access, or destructive command evidence."
            ),
            wrapper_guidance=(
                "Prepare command_task_card/v1 with command text, working directory, environment assumptions, "
                "timeout, safety gate, result manifest slots, and a stop condition before command execution is claimed."
            ),
        ),
        "connector-operator": RecommendationPolicy(
            next_action="prepare_connector_operator_card",
            evidence_boundary=(
                "A connector operator card is not connector availability, credential validation, API call, message send, "
                "ticket mutation, external write, webhook delivery, or provider success evidence."
            ),
            wrapper_guidance=(
                "Prepare connector_task_card/v1 with provider, target object or recipient, allowed action, "
                "exact outbound payload, auth boundary, confirmation gate, result manifest slots, and a stop condition "
                "before external app execution is claimed."
            ),
        ),
        "live-info-operator": RecommendationPolicy(
            next_action="prepare_live_info_operator_card",
            evidence_boundary=(
                "A live information card is not provider availability, API access, live data retrieval, weather, "
                "market price, sports score, exchange-rate, time-zone, map, or place-result evidence."
            ),
            wrapper_guidance=(
                "Prepare live_info_task_card/v1 with domain, location or symbol, time window, provider preference, "
                "freshness boundary, units, source-quality rule, result manifest slots, and a stop condition before "
                "live data is claimed."
            ),
        ),
        "external-connector-readiness": RecommendationPolicy(
            next_action="prepare_external_connector_readiness",
            evidence_boundary=(
                "An external connector readiness card is not connector installation, credential validation, provider access, "
                "API invocation, multimodal capture, live-data retrieval, external mutation, cost authorization, "
                "or successful trial evidence."
            ),
            wrapper_guidance=(
                "Prepare external_connector_readiness_card/v1 with connector_capability_matrix/v1, "
                "auth_cost_boundary/v1, freshness and multimodal routing policies, fallback routes, "
                "connector_trial_manifest/v1 slots, realtime_voice_trial_receipt/v1 slots when the candidate is a "
                "realtime voice connector, and a stop condition before adoption or provider results are claimed."
            ),
        ),
        "prompt-import-readiness": RecommendationPolicy(
            next_action="prepare_prompt_import_readiness",
            evidence_boundary=(
                "A prompt import readiness card is not prompt file access, prompt parsing success, slash command "
                "registration, prompt mutation, command activation, imported prompt trust, or successful dry-run evidence."
            ),
            wrapper_guidance=(
                "Prepare prompt_import_readiness_card/v1 with prompt_source_inventory/v1, prompt_format_matrix/v1, "
                "argument_interpolation_policy/v1, slash_command_collision_report/v1, prompt_trust_review/v1, "
                "prompt_import_manifest/v1 slots, and a stop condition before importing or exposing prompt commands."
            ),
        ),
        "physical-device-readiness": RecommendationPolicy(
            next_action="prepare_physical_device_readiness",
            evidence_boundary=(
                "A physical device readiness card is not device discovery, network pairing, credential validation, "
                "slicer output, G-code safety, camera inspection, sensor reading, relay actuation, robot movement, "
                "heat command, print start, emergency stop test, or successful hardware trial evidence."
            ),
            wrapper_guidance=(
                "Prepare physical_device_readiness_card/v1 with device_safety_envelope/v1, "
                "hazard_and_actuator_inventory/v1, sensor_camera_gate_policy/v1, operator_approval_policy/v1, "
                "dry-run and emergency-stop policies, device_trial_manifest/v1 slots, and a stop condition before "
                "hardware readiness or device action claims are made."
            ),
        ),
        "content-operator": RecommendationPolicy(
            next_action="prepare_content_operator_card",
            evidence_boundary=(
                "A content operator card is not source retrieval, fact verification, hallucination-free copy, "
                "stakeholder approval, publishing, email/message sending, file export, delivery, or accepted-final-copy evidence."
            ),
            wrapper_guidance=(
                "Prepare content_task_card/v1 with source scope, audience, channel, language, tone, style guide, "
                "fact-risk, review gate, output manifest slots, and a stop condition before content quality or "
                "delivery claims are made."
            ),
        ),
        "media-input-operator": RecommendationPolicy(
            next_action="prepare_media_input_card",
            evidence_boundary=(
                "A media input card is not media access, file upload, download, transcript extraction, "
                "OCR output, screenshot text extraction, receipt fields, speech-to-text output, timestamp accuracy, "
                "copyright clearance, source retrieval, or media-summary correctness evidence."
            ),
            wrapper_guidance=(
                "Prepare media_input_task_card/v1 with media source, permission boundary, transcript or extraction "
                "availability, language, speaker, OCR/receipt fields, and timestamp requirements, summary method, "
                "result manifest slots, and a stop condition before media access, transcription, OCR, timestamp, "
                "or summary claims are made."
            ),
        ),
        "data-analysis": RecommendationPolicy(
            next_action="prepare_data_analysis_card",
            evidence_boundary=(
                "A data analysis card is not file extraction, query execution, chart generation, statistical proof, "
                "data correctness, numeric evidence, association, or causality."
            ),
            wrapper_guidance=(
                "Prepare data_analysis_task_card/v1 with dataset or corpus scope, schema or extraction method, "
                "relationship-claim boundary, method plan, result-evidence slots, and a stop condition before "
                "numeric, association, or causal findings are claimed."
            ),
        ),
        "toolbelt-readiness": RecommendationPolicy(
            next_action="prepare_toolbelt_readiness",
            evidence_boundary="A toolbelt readiness card is not MCP server installation, credential validation, API access, connector invocation, or successful workflow execution evidence.",
            wrapper_guidance="List required MCP/CLI/API/credential/connectors, observed availability, missing pieces, and setup or handoff next action.",
        ),
        "harness-session-inventory": RecommendationPolicy(
            next_action="prepare_harness_session_inventory",
            evidence_boundary=(
                "A harness session inventory is not host load, MCP tool-call, connector availability, executor dispatch, "
                "worktree cleanup, merge-conflict resolution, or session progress evidence."
            ),
            wrapper_guidance=(
                "Build a redacted inventory across Codex, Claude Code, Hermes, OpenCode, Cursor, wrapper sessions, "
                "MCP host configs, connector entries, and worktrees; report prepared, observed, stale, missing, "
                "and drifted slots separately before any runtime or cleanup claim."
            ),
        ),
        "ops-observability-card": RecommendationPolicy(
            next_action="prepare_ops_observability_card",
            evidence_boundary=(
                "An ops observability card is not billing truth, provider quota truth, live metric-provider access, "
                "complete tracing, performance proof, SLO pass, incident closure, remediation completion, or workflow completion evidence."
            ),
            wrapper_guidance=(
                "Report token/cost/latency/run-history telemetry and supplied external_metric_provider/v1 payloads "
                "as a command-board with clear local-estimate, provider-truth, connector, SLO, incident, and remediation boundaries."
            ),
        ),
        "run-efficiency": RecommendationPolicy(
            next_action="show_run_efficiency_report",
            evidence_boundary="A run efficiency report is supplied OMH-local metadata, not provider billing, cron, host, or performance proof beyond supplied local metadata.",
            wrapper_guidance="Render run_efficiency_report/v1 from supplied context-budget, surface-count, and timing metadata; keep provider, billing, cron, and host gaps explicit as not observed.",
        ),
        "provider-profile-posture": RecommendationPolicy(
            next_action="prepare_provider_profile_posture",
            evidence_boundary="Provider/profile posture is OMH-local preparation metadata; it is not credential validation, provider connectivity, model routing, payment/wallet, or host execution evidence.",
            wrapper_guidance="Prepare provider_profile_posture/v1 using capability and secret-presence metadata only; do not read secrets, call providers, validate credentials, route models, or create wallet/payment actions.",
        ),
        "agent-ops-review": RecommendationPolicy(
            next_action="prepare_agent_ops_review",
            evidence_boundary=(
                "An agent ops review card is not source retrieval, executor dispatch, coding progress, "
                "implementation, review, verification, CI, merge-readiness, merge, platform delivery, "
                "provider billing, or live runtime telemetry evidence."
            ),
            wrapper_guidance=(
                "Render a manager-facing quality and throughput card: workflow quality lanes, blockers, "
                "next actions, and throughput levers. Keep shell commands hidden from normal chat users and "
                "record only observed runtime/source/review evidence."
            ),
        ),
        "agent-debug": RecommendationPolicy(
            next_action="prepare_agent_debug",
            evidence_boundary=(
                "An agent debug report is not executor reset, hidden state mutation, tool repair, "
                "implementation, review, verification, CI, merge-readiness, merge, or proof that future loops are fixed."
            ),
            wrapper_guidance=(
                "Prepare agent_debug_report/v1: capture the failure pattern, recent tool or command loop, "
                "goal drift, context pressure, environment assumptions, root-cause hypothesis, smallest safe "
                "recovery action, and whether evidence improved or the run remains blocked."
            ),
        ),
        "failure-signal-audit": RecommendationPolicy(
            next_action="prepare_failure_signal_audit",
            evidence_boundary=(
                "A failure signal audit is not remediation, code modification, runtime repair, console/network pass, "
                "incident closure, verification, review, CI, merge-readiness, merge, or proof that hidden failures no longer exist."
            ),
            wrapper_guidance=(
                "Prepare failure_signal_audit_plan/v1 with scope, observed-only silent_failure_finding/v1 evidence, "
                "fallback_risk_matrix/v1, propagation_gap_map/v1, false_green_status_review/v1, and a remediation "
                "or visual-qa route when hidden failure signals require follow-up."
            ),
        ),
    }
)
_SKILL_POLICIES.update(
    {
        "finance-analysis": RecommendationPolicy(
            next_action="prepare_finance_analysis",
            evidence_boundary="A finance analysis is not authoritative accounting, ERP, bank, ledger, tax, payment, filing, approval, or financial decision evidence.",
            wrapper_guidance="Prepare period and source boundaries, variance assumptions, cash or close risks, decision questions, and a route to strategy-brief, data-analysis, or human finance review.",
        ),
        "people-ops": RecommendationPolicy(
            next_action="prepare_people_ops_brief",
            evidence_boundary="A people-operations brief is not candidate contact, evaluation, hiring, rejection, ATS, HRIS, policy ruling, or employment-status evidence.",
            wrapper_guidance="Prepare fair role criteria, a structured scorecard, evidence-based debrief template, process owners, and inclusion, privacy, policy, and evidence gaps.",
        ),
        "legal-compliance-review": RecommendationPolicy(
            next_action="prepare_legal_compliance_review",
            evidence_boundary="A legal and compliance review is not legal advice, counsel sign-off, compliance certification, contract execution, filing, regulator communication, approval, or policy mutation evidence.",
            wrapper_guidance="Prepare jurisdiction, authority, document-version and evidence boundaries, an issue matrix, ranked escalation questions, and a counsel or human-review route.",
        ),
        "support-operations": RecommendationPolicy(
            next_action="prepare_support_operations",
            evidence_boundary="A support-operations brief is not a sent reply, ticket mutation, refund, account action, escalation completion, or customer-outcome evidence.",
            wrapper_guidance="Prepare a customer-safe reply draft, severity and impact matrix, owned escalation path, and missing repro, account, entitlement, or approval evidence.",
        ),
        "curriculum-design": RecommendationPolicy(
            next_action="prepare_curriculum_design",
            evidence_boundary="A curriculum design is not LMS creation, learner enrollment, grading, certification, material publication, or learning-outcome evidence.",
            wrapper_guidance="Prepare learner and prerequisite assumptions, scope and sequence, assessment evidence, accessibility and adaptation questions, and a materials or human-review route.",
        ),
        "localization-review": RecommendationPolicy(
            next_action="prepare_localization_review",
            evidence_boundary="A localization review is not locale-file mutation, translation upload, publication, rendered-build validation, market approval, or regulatory conclusion evidence.",
            wrapper_guidance="Prepare locale and source-version context, glossary choices, a string issue matrix, review owners, acceptance criteria, and rendered-QA or legal-review gaps.",
        ),
        "sales-development": RecommendationPolicy(
            next_action="prepare_sales_development",
            evidence_boundary="A sales development brief is not observed company research, prospect contact, CRM mutation, opportunity creation, meeting booking, revenue, or progress evidence.",
            wrapper_guidance="Prepare account and buyer hypotheses, evidence gaps, qualification questions, value and objection framing, outreach-draft outline, and an owned non-executing next-step plan.",
        ),
        # The Jev skills. No action id carries `jev_`: these names reach the
        # injected route hint, and `tests/test_route_question_surfaces.py`
        # forbids that prefix in every injected byte (it names third-party
        # Jev tools).
        "jev-ask": RecommendationPolicy(
            next_action="prepare_typed_ask",
            evidence_boundary="Jev's probabilities are typed answers to the questions sent, not review, verification, approval, or execution evidence; a non-answer status is never an answer.",
            wrapper_guidance="Confirm the user asked for Jev this turn, say what state will carry, send independent typed questions, and report the numbers with the served model and cost.",
        ),
        "jev-route": RecommendationPolicy(
            next_action="prepare_route_question_answer",
            evidence_boundary="A recorded route answer changes no route and dispatches nothing; the deterministic route stays in force.",
            wrapper_guidance="Send the route_question block unchanged with the message as state, offer the pick as a clarification, and record it with the returned ask_id.",
        ),
        "jev-failure-triage": RecommendationPolicy(
            next_action="prepare_failure_next_move",
            evidence_boundary="A failure_triage/v1 outcome is an advisory next move from typed answers, not a root cause, a fix, or an approval to rerun.",
            wrapper_guidance="Send the command and an error excerpt with the retry count, report the outcome and rule, and hand the fix to the ordinary triage workflow.",
        ),
        "jev-review-gate": RecommendationPolicy(
            next_action="prepare_review_flags",
            evidence_boundary="Review flags are advisory evidence; no_flags never approves a merge or satisfies a review item.",
            wrapper_guidance="Name the files and cost first, send one file's diff per ask, and add the flags to the ordinary review as advisory lines.",
        ),
        "jev-action-check": RecommendationPolicy(
            next_action="prepare_action_hold_check",
            evidence_boundary="An action_check/v1 outcome can only add a hold; no_extra_hold is not an approval and the host's normal approval still applies.",
            wrapper_guidance="Send the command, working directory, and stated task before anything runs, and report hold, refuse_recommended, or no_extra_hold with the rule.",
        ),
        "jev-done-check": RecommendationPolicy(
            next_action="prepare_completion_objection_check",
            evidence_boundary="A done_check/v1 outcome can only object; no_objection never satisfies a verification item or stops a loop.",
            wrapper_guidance="Send one claim with an observed evidence excerpt and the goal per ask, and fix or withdraw every objected claim before reporting completion.",
        ),
        "decision-prototype": RecommendationPolicy(
            next_action="prepare_decision_prototype",
            evidence_boundary="A decision prototype is a prepared bounded experiment, not implementation, observed execution, product validation, review, CI, or merge evidence.",
            wrapper_guidance="Frame one falsifiable decision, isolate the scratch boundary, and prepare exact commands and stop conditions; keep results unobserved until recorded evidence exists.",
        ),
        "lifecycle-growth": RecommendationPolicy(
            next_action="prepare_lifecycle_growth",
            evidence_boundary="A lifecycle-growth plan is not a send, flag mutation, experiment launch, delivery, display, outcome, or causal-result evidence.",
            wrapper_guidance="Prepare the target behavior, eligible audience, consent and frequency policy, experiment, and readout; require approval and observed evidence before any launch claim.",
        ),
        "product-discovery-validation": RecommendationPolicy(
            next_action="prepare_product_discovery_validation",
            evidence_boundary="A product-discovery plan is not customer evidence, a prototype, a PRD, implementation, delivery, or product-market-fit evidence.",
            wrapper_guidance="Frame the customer problem and segment, classify evidence, precommit the smallest disconfirming tests, and preserve the kill, pivot, persevere, or inconclusive decision.",
        ),
        "sales-pipeline-review": RecommendationPolicy(
            next_action="prepare_sales_pipeline_review",
            evidence_boundary="A sales-pipeline review is not CRM mutation, outreach, revenue, seller commitment, buyer commitment, or authoritative financial-forecast evidence.",
            wrapper_guidance="Validate the supplied snapshot and definitions, separate seller forecast from scenarios and buyer commitment, and prepare owned follow-ups without mutating CRM records.",
        ),
        "product-brief": RecommendationPolicy(
            next_action="prepare_product_brief",
            evidence_boundary="A product brief is not stakeholder acceptance, Jira, Linear, or roadmap-system mutation, implementation, test evidence, delivery, or market-commitment evidence.",
            wrapper_guidance="Prepare the problem, user, evidence, metric, goal, non-goal, PRD, prioritization options, dependencies, acceptance shape, decision owner, and gated downstream route.",
        ),
    }
)


_CATEGORY_POLICIES = {
    "planning": RecommendationPolicy(
        next_action="present_plan",
        evidence_boundary="A recommendation or draft plan is not execution evidence.",
        wrapper_guidance="Show an Accept plan / Revise plan choice; keep Prepare handoff disabled until the plan is accepted.",
    ),
    "clarification": RecommendationPolicy(
        next_action="ask_clarification",
        evidence_boundary="A clarification question is not routing, planning, or execution evidence.",
        wrapper_guidance="Ask one blocking question in the same thread before selecting a workflow.",
    ),
    "research": RecommendationPolicy(
        next_action="run_hermes_research",
        evidence_boundary="Research guidance is not observed source retrieval, implementation, or verification evidence.",
        wrapper_guidance=(
            "Keep this in Hermes as source-backed research, name source boundaries and freshness, summarize "
            "observed evidence with citations, and report retrieval gaps before any later handoff."
        ),
    ),
    "strategy": RecommendationPolicy(
        next_action="prepare_strategy_brief",
        evidence_boundary="A strategy brief is not an accepted decision or implementation evidence.",
        wrapper_guidance=(
            "Prepare options, tradeoffs, and decision notes in Hermes; keep implementation handoff disabled "
            "until a decision creates explicit code work."
        ),
    ),
    "meeting": RecommendationPolicy(
        next_action="prepare_meeting_brief",
        evidence_boundary="A meeting brief is not evidence that a meeting happened or decisions were accepted.",
        wrapper_guidance=(
            "Prepare agenda, prompts, and a record template in Hermes; do not treat preparation as observed "
            "meeting outcomes."
        ),
    ),
    "triage": RecommendationPolicy(
        next_action="triage_feedback",
        evidence_boundary="Feedback triage is not a roadmap, implementation plan, or coding handoff by default.",
        wrapper_guidance=(
            "Cluster feedback and recommend the next workflow; do not create a coding handoff unless code work "
            "is explicit."
        ),
    ),
    "operations": RecommendationPolicy(
        next_action="prepare_ops_review",
        evidence_boundary="An ops review is not implementation, release, CI, review, or merge evidence.",
        wrapper_guidance="Summarize observed status, risks, blockers, and follow-ups; keep unknowns explicit.",
    ),
    "materials": RecommendationPolicy(
        next_action="prepare_material_package",
        evidence_boundary=(
            "Material packaging guidance is not binary file generation, render QA, formula recalculation, "
            "approval, delivery, or upload evidence."
        ),
        wrapper_guidance=(
            "Route the request into a material plan first; keep Hermes chat as the normal surface and use CLI "
            "artifacts only as backend/verifier state."
        ),
    ),
    "hermes-setup": RecommendationPolicy(
        next_action="run_setup_guide",
        evidence_boundary=(
            "A setup guide is not evidence that prerequisites exist, configuration was applied, or "
            "verification passed; only the re-read checklist after approved edits is observed setup state."
        ),
        wrapper_guidance=(
            "Walk the five-step setup contract in Hermes chat: confirm prerequisites (mark unmet items "
            "not applicable), diagnose current configuration read-only, guide the manual steps, apply "
            "config edits only after an approved diff, then re-verify and report the checklist."
        ),
    ),
    "delivery": RecommendationPolicy(
        next_action="present_app_delivery_loop",
        evidence_boundary="An app delivery loop is not implementation, deploy, monitoring, rollback, or completion evidence.",
        wrapper_guidance=(
            "Show the idea, decision, plan, handoff, verification, deploy, and monitoring stages; keep executor "
            "and deploy actions disabled until the matching acceptance or observation exists."
        ),
    ),
    "leadership": RecommendationPolicy(
        next_action="run_cto_loop",
        evidence_boundary="A CTO loop brief is not an accepted decision, implementation, deploy, or monitoring evidence.",
        wrapper_guidance=(
            "Keep roadmap, architecture, risk, delivery, and release-readiness decisions in Hermes; convert accepted "
            "implementation follow-ups into explicit executor-neutral handoffs and record status only from observed evidence."
        ),
    ),
    "monitoring": RecommendationPolicy(
        next_action="prepare_deploy_monitor_plan",
        evidence_boundary="A deploy and monitor plan is not deploy, health-check, rollback, or incident evidence.",
        wrapper_guidance=(
            "Show deploy checklist, health signals, rollback gates, and post-deploy status; record only observed "
            "deploy or monitoring evidence."
        ),
    ),
    "goal-loop": RecommendationPolicy(
        next_action="assess_loopability",
        evidence_boundary=(
            "A goal loop is orchestration state only; it is not implementation, review, CI, merge, external "
            "publication, market response, or goal completion evidence."
        ),
        wrapper_guidance=(
            "Assess whether the request is a task, project, north-star ambition, external wait, or unclear goal before "
            "starting a loop. Only cycle research -> plan -> handoff -> feedback inside the selected authority envelope."
        ),
    ),
    "process": RecommendationPolicy(
        next_action="start_delivery_cycle",
        evidence_boundary=(
            "An Ultraprocess route is process orchestration only; it is not implementation, review, docs sync, "
            "CI, PR creation, merge-readiness, or merge evidence."
        ),
        wrapper_guidance=(
            "Show the plan -> implementation handoff -> code review -> docs sync -> PR stages, ask for or apply "
            "an executor owner before code work, and keep every stage prepared_not_observed until matching evidence exists."
        ),
    ),
    "review": RecommendationPolicy(
        next_action="prepare_review_or_followup_handoff",
        evidence_boundary="A review recommendation is not a completed review or fix evidence.",
        wrapper_guidance="Surface findings separately from any code changes; fixes need their own executor evidence.",
    ),
    "operator": RecommendationPolicy(
        next_action="run_local_operator_check",
        evidence_boundary="Local operator guidance is not a completed health check until command output is observed.",
        wrapper_guidance="Run or display the local check result directly; record only observed command evidence.",
    ),
    "router": RecommendationPolicy(
        next_action="clarify_or_route",
        evidence_boundary="Routing guidance is not execution evidence.",
        wrapper_guidance="Route conservatively and show the missing decision before claiming work started.",
    ),
}
# #1782: `code-review` is the review category plus the destination for its
# ranked finding set. Its action and boundary are read from the category entry
# above, never pasted, so the skill card cannot drift from the category it
# belongs to; `tests/test_router_content.py` pins the equality.
_SKILL_POLICIES["code-review"] = RecommendationPolicy(
    next_action=_CATEGORY_POLICIES["review"].next_action,
    evidence_boundary=_CATEGORY_POLICIES["review"].evidence_boundary,
    wrapper_guidance=(
        _CATEGORY_POLICIES["review"].wrapper_guidance
        + " "
        + RECORD_SENTENCE.format(
            subject="the ranked finding set (an empty list declares none found)", kind="review"
        )
    ),
)
_HERMES_ROLE_POLICIES = {
    "guide": RecommendationPolicy(
        next_action="clarify_or_route",
        evidence_boundary="Routing guidance is not plan acceptance, dispatch, execution, review, CI, or merge evidence.",
        wrapper_guidance="Route conservatively, show why the workflow was selected, and ask one focused question when confidence is low.",
    ),
    "researcher": RecommendationPolicy(
        next_action="run_hermes_research",
        evidence_boundary="Research guidance is not observed source retrieval, implementation, or verification evidence.",
        wrapper_guidance="Keep evidence, inference, freshness, and unknowns separate before moving to planning or handoff.",
    ),
    "planner": RecommendationPolicy(
        next_action="present_plan",
        evidence_boundary="A recommendation or draft plan is not execution evidence.",
        wrapper_guidance="Show an Accept plan / Revise plan choice; keep handoff disabled until the plan is accepted.",
    ),
    "operator": RecommendationPolicy(
        next_action="prepare_operating_workflow",
        evidence_boundary="Operational workflow guidance is not meeting, delivery, file export, deploy, monitoring, or platform evidence.",
        wrapper_guidance="Prepare the business or product workflow card and keep missing observations visible.",
    ),
    "memory-keeper": RecommendationPolicy(
        next_action="prepare_memory_review",
        evidence_boundary="Memory guidance is not proof that Hermes internal memory, wiki, USER.md, MEMORY.md, or skill files changed.",
        wrapper_guidance="Present context candidates and require observed approval before applying memory or knowledge changes.",
    ),
    "handoff-guide": RecommendationPolicy(
        next_action="prepare_coding_runtime_handoff",
        evidence_boundary=(
            "A prepared coding runtime handoff is not runtime start, worker dispatch, worktree creation, execution, "
            "review, CI, merge-readiness, or merge evidence."
        ),
        wrapper_guidance=(
            "Ask for or apply the selected runtime profile, expose runtime/team/worktree/status actions, "
            "and mark prepared work as prepared_not_observed until observed runtime evidence exists."
        ),
    ),
    "tracker": RecommendationPolicy(
        next_action="refresh_status",
        evidence_boundary="Status guidance is not proof that a runtime, tool, MCP server, CI job, or platform action ran.",
        wrapper_guidance="Report only observed status, show missing evidence, and keep estimates separate from provider or runtime truth.",
    ),
    "reviewer": RecommendationPolicy(
        next_action="prepare_review_or_followup_handoff",
        evidence_boundary="A review recommendation is not a completed review or fix evidence.",
        wrapper_guidance="Surface findings separately from any code changes; fixes need their own executor evidence.",
    ),
    "codex-handoff-guidance": RecommendationPolicy(
        next_action="prepare_coding_handoff",
        evidence_boundary=(
            "A prepared coding handoff is not execution, review, CI, merge-readiness, or merge evidence."
        ),
        wrapper_guidance=(
            "Ask for or apply the selected executor/runtime profile, expose executor-neutral handoff/status actions, "
            "and mark prepared work as prepared_not_observed."
        ),
    ),
    "runtime-handoff-guidance": RecommendationPolicy(
        next_action="prepare_coding_runtime_handoff",
        evidence_boundary=(
            "A prepared coding runtime handoff is not runtime start, worker dispatch, worktree creation, execution, "
            "review, CI, merge-readiness, or merge evidence."
        ),
        wrapper_guidance=(
            "Ask for or apply the selected runtime profile, expose runtime/team/worktree/status actions, "
            "and mark prepared work as prepared_not_observed until observed runtime evidence exists."
        ),
    ),
}


@dataclass(frozen=True)
class Recommendation:
    skill: str
    description: str
    category: str
    phase: str
    hermes_role: str
    handoff_policy: str
    reasoning_demand: str
    score: int
    confidence: str
    matched: tuple[str, ...]
    why: str
    next_action: str
    evidence_boundary: str
    wrapper_guidance: str
    suggested_prompt: str

    def to_dict(self) -> dict[str, object]:
        return {
            "skill": self.skill,
            "description": self.description,
            "category": self.category,
            "phase": self.phase,
            "hermes_role": self.hermes_role,
            "handoff_policy": self.handoff_policy,
            "reasoning_demand": self.reasoning_demand,
            "score": self.score,
            "confidence": self.confidence,
            "matched": list(self.matched),
            "why": _humanize_recommendation_reason(self.why),
            "next_action": self.next_action,
            "evidence_boundary": self.evidence_boundary,
            "wrapper_guidance": self.wrapper_guidance,
            "suggested_prompt": self.suggested_prompt,
        }


@routing_text_scope()
def recommend_skills(
    query: str | RoutingQuery, *, limit: int = 5, apply_guardrails: bool = True
) -> list[dict[str, object]]:
    if limit < 1:
        raise ValueError("recommend --limit must be at least 1")
    key = _RawMessageKey(query) if isinstance(query, str) else _RawMessageKey(query.raw, query)
    return [recommendation.to_dict() for recommendation in _recommend_skills_cached(key, apply_guardrails)[:limit]]


class _RawMessageKey:
    """Routing cache key: equal and hashed on the raw text alone.

    Keys `_recommend_skills_cached` and `policy._bare_invocation_is_outscored_cached`.
    A `RoutingQuery` and its text share one cache entry, a hit builds no stage,
    and a miss reuses the caller's prepared query when it handed one in.
    """

    __slots__ = ("raw", "query", "shielded", "original")

    def __init__(self, raw: str, query: RoutingQuery | None = None) -> None:
        self.raw = raw
        self.query = query
        # A caller that masked the text before passing it says so on its
        # query; the same masked text unmasked by nobody is another entry.
        self.shielded = bool(query is not None and query.shielded)
        # So is the same text cut from a different turn (`RoutingQuery.original`).
        self.original = query.original if query is not None and query.original else raw

    def __hash__(self) -> int:
        return hash(self.raw)

    def __eq__(self, other: object) -> bool:
        return (
            isinstance(other, _RawMessageKey)
            and other.raw == self.raw
            and other.shielded == self.shielded
            and other.original == self.original
        )


def held_back_trigger_tokens(skill: str) -> frozenset[str]:
    """Words the router credits to `skill` only inside a whole trigger phrase."""
    return _trigger_token_holdback_for(skill)


def has_strong_named_catalog_owner(query: str | RoutingQuery) -> bool:
    """Return whether one catalog name and a second semantic signal match."""

    q = RoutingQuery.coerce(query)
    normalized_query = q.normalized
    query_tokens = set(q.tokens)
    if (
        any(guard.id == _TOOLBELT_READINESS_GUARD_ID for guard in active_routing_guard_rules(normalized_query, query_tokens))
        and query_tokens
        & {
            "api",
            "credential",
            "credentials",
            "key",
            "missing",
            "mcp",
            "unavailable",
            "자격증명",
            "키",
            "없어",
            "없어서",
        }
    ):
        return False
    for prepared in _prepared_routable_definitions():
        if not _phrase_match(normalized_query, prepared.name_phrase):
            continue
        if _explicit_skill_candidate_is_negated(q.executable, prepared.definition.name):
            continue
        name_tokens = _tokens(prepared.name_phrase)
        if query_tokens & (prepared.trigger_tokens - name_tokens - _GENERIC_TRIGGER_TOKENS):
            return True
    return False


def recommendation_for_definition(
    definition: SkillDefinition,
    query: str,
    *,
    matched: tuple[str, ...],
    score: int,
    why: str | None = None,
) -> dict[str, object]:
    policy = _policy_for(definition)
    matched_tuple = tuple(sorted(matched))
    return Recommendation(
        skill=definition.name,
        description=definition.description,
        category=definition.category,
        phase=definition.phase,
        hermes_role=definition.hermes_role,
        handoff_policy=definition.handoff_policy,
        reasoning_demand=definition.reasoning_demand,
        score=score,
        confidence=_confidence(score),
        matched=matched_tuple,
        why=why or _why(matched_tuple),
        next_action=policy.next_action,
        evidence_boundary=policy.evidence_boundary,
        wrapper_guidance=policy.wrapper_guidance,
        suggested_prompt=_suggested_prompt(definition.name, query),
    ).to_dict()


@message_cache(maxsize=8192, text_size=lambda key, apply_guardrails: max(len(key.raw), len(key.original)))
def _recommend_skills_cached(key: _RawMessageKey, apply_guardrails: bool) -> tuple[Recommendation, ...]:
    q = key.query or RoutingQuery.from_message(key.raw)
    prepared_definitions = _prepared_routable_definitions()
    definitions = [prepared.definition for prepared in prepared_definitions]
    explicit_skill = explicit_skill_invocation(q.scrubbed, {definition.name for definition in definitions})
    if explicit_skill and is_missed_route_feedback(q.normalized):
        explicit_skill = None
    if explicit_skill == "skill" and _skill_scout_candidate_alias_intent_match(q.normalized):
        explicit_skill = None
    return _scored_field(
        q.raw,
        raw_query=q.original,
        routing_query=q.scrubbed,
        routing_text=q.routing_text,
        normalized_query=q.normalized,
        query_tokens=set(q.tokens),
        prepared_definitions=prepared_definitions,
        definitions=definitions,
        explicit_skill=explicit_skill,
        apply_guardrails=apply_guardrails,
        loop_timer=q.loop_timer,
        shielded=q.shielded,
    )


def scored_field_winner_without_explicit_invocation(query: str | RoutingQuery, candidate: str = "") -> str:
    """Return the top skill when the typed skill name earns no invocation bonus.

    `explicit_skill_invocation()` uses this to decide whether a bare, sigil-free
    first word that happens to be a catalog name (`research ...`) was an
    invocation or just the sentence's verb. Scoring with `explicit_skill=None`
    is what makes the answer meaningful: the invocation bonus is +12 AND it
    suppresses the routing guards that would otherwise hand the message to its
    real owner, so the unbiased field is the only view that shows the competing
    lane. This never calls back into `explicit_skill_invocation()`, so there is
    no recursion.

    `candidate` is the skill whose bare first word is under test, and it keeps
    its full name evidence here even though #1688 credits a one-word name
    once everywhere else. The question this function asks is whether that
    token is the NAME or the verb, so scoring the candidate as though the
    token were an ordinary word assumes the answer. Without the exemption the
    dedupe left `research` at 7 against `research-brief` at 10 on "Research
    the market and competitors for this category.", so the bare-first-word
    invocation this comparison exists to protect could never stand again.
    """
    q = RoutingQuery.coerce(query)
    prepared_definitions = _prepared_routable_definitions()
    field = _scored_field(
        q.raw,
        raw_query=q.original,
        routing_query=q.scrubbed,
        routing_text=q.routing_text,
        normalized_query=q.normalized,
        query_tokens=set(q.tokens),
        prepared_definitions=prepared_definitions,
        definitions=[prepared.definition for prepared in prepared_definitions],
        explicit_skill=None,
        apply_guardrails=True,
        name_credited_skill=candidate or None,
        loop_timer=q.loop_timer,
        shielded=q.shielded,
    )
    return field[0].skill if field else ""


def confident_scored_field_winner(query: str | RoutingQuery) -> str:
    """The unbiased field's top skill when it scores `high`, else "".

    The Jev partner swap (`routing/jev_addressing.py`) hands a message to a
    Jev sibling only when the ordinary route had a confident owner; a
    low-confidence top ("jev, is this README clear?" scoring `code-review`
    at `low`) is no partner at all.
    """
    q = RoutingQuery.coerce(query)
    prepared_definitions = _prepared_routable_definitions()
    field = _scored_field(
        q.raw,
        raw_query=q.original,
        routing_query=q.scrubbed,
        routing_text=q.routing_text,
        normalized_query=q.normalized,
        query_tokens=set(q.tokens),
        prepared_definitions=prepared_definitions,
        definitions=[prepared.definition for prepared in prepared_definitions],
        explicit_skill=None,
        apply_guardrails=True,
        loop_timer=q.loop_timer,
        shielded=q.shielded,
    )
    return field[0].skill if field and field[0].confidence == "high" else ""


def _scored_field(
    query: str,
    *,
    routing_query: str,
    routing_text: object,
    normalized_query: str,
    query_tokens: set[str],
    prepared_definitions: tuple[_PreparedDefinition, ...],
    definitions: list[SkillDefinition],
    explicit_skill: str | None,
    apply_guardrails: bool,
    name_credited_skill: str | None = None,
    loop_timer: str = LOOP_TIMER_NONE,
    shielded: bool = False,
    raw_query: str = "",
) -> tuple[Recommendation, ...]:
    ecosystem_identity_connector_match = _ecosystem_identity_connector_explicit_match(normalized_query)
    domain_signal = specialist_domain_route_signal(routing_text.scoring_text)
    domain_operator_override = specialist_domain_operator_override(
        routing_text.scoring_text,
        domain_signal,
    )
    excluded_domain_skills = excluded_specialist_domain_skills(normalized_query)
    scored = []
    for prepared in prepared_definitions:
        recommendation = _score_definition(
            prepared,
            normalized_query,
            query_tokens,
            routing_query,
            routing_text.locale_matches,
            explicit_skill=explicit_skill,
            domain_signal=None if domain_operator_override is not None else domain_signal,
            domain_operator_override=domain_operator_override,
            name_credited_skill=name_credited_skill,
            shielded=shielded,
            raw_query=raw_query,
        )
        if recommendation is not None:
            scored.append(replace(recommendation, suggested_prompt=_suggested_prompt(recommendation.skill, query)))
    scored = [recommendation for recommendation in scored if recommendation.skill not in excluded_domain_skills]
    # A `jev-*` skill is reached only through `routing/jev_addressing.py`, as
    # the explicit skill. Its whole-phrase triggers and its name would still
    # score a sentence that merely mentions it ("review the
    # omh-jev-action-check SKILL.md diff", "the jev question format docs"),
    # and a Jev skill sends data off the machine, so it never wins on score.
    scored = [
        recommendation
        for recommendation in scored
        if not recommendation.skill.startswith("jev-") or recommendation.skill == explicit_skill
    ]
    if explicit_skill != "automation-blueprint" and is_explicit_one_off_request(normalized_query, query_tokens):
        scored = [recommendation for recommendation in scored if recommendation.skill != "automation-blueprint"]
    matches = scored
    if apply_guardrails:
        guards = active_routing_guard_rules(
            normalized_query, query_tokens, explicit_skill=explicit_skill, loop_timer=loop_timer
        )
        # The frontend design guard admits a whole request, and
        # `normalized_query` has lost whatever masking, path stripping or a
        # reply pointer removed ("대시보드 `schema.sql` 다시 디자인해줘" reads as
        # the bare redesign). The shape must hold on the message as sent too.
        if (shielded or raw_query) and not frontend_design_guard_applies(normalized_phrase(raw_query)):
            guards = tuple(guard for guard in guards if guard.id != FRONTEND_DESIGN_GUARD.id)
        public_plugin_connector_match = _public_plugin_connector_readiness_match(normalized_query)
        if (
            ecosystem_identity_connector_match
            or public_plugin_connector_match
            or _realtime_voice_connector_readiness_match(normalized_query)
            or _has_strong_named_catalog_owner(matches)
        ):
            guards = tuple(guard for guard in guards if guard.id != _TOOLBELT_READINESS_GUARD_ID)
        if public_plugin_connector_match or _skill_scout_candidate_alias_intent_match(normalized_query):
            guards = tuple(guard for guard in guards if guard.id != "ops_observability_before_generic_loop")
        matches = _ensure_guardrail_candidates(matches, definitions, guards, query)
        matches = _apply_guardrail_reranking(
            matches,
            guards=guards,
        )
        matches = _apply_guardrail_followup_boundaries(matches, guards)
        visual_guard_active = any(guard.id == "img_summary_before_materials_or_delivery" for guard in guards)
        if explicit_skill != "img-summary" and not visual_guard_active:
            matches = [recommendation for recommendation in matches if recommendation.skill != "img-summary"]
            if not matches:
                matches = _fallback_recommendations(definitions, query)
                return tuple(matches)
    if not matches:
        matches = _fallback_recommendations(definitions, query)
        return tuple(matches)
    matches.sort(key=lambda recommendation: (-recommendation.score, recommendation.skill))
    matches = _prioritize_guarded_workflow_learning(matches)
    matches = _prioritize_explicit_skill(matches, explicit_skill)
    return tuple(matches)


@lru_cache(maxsize=1)
def _prepared_routable_definitions() -> tuple[_PreparedDefinition, ...]:
    return tuple(_prepare_definition(definition) for definition in routable_definitions())


# A description that ends "...for X use <sibling>" hands the sibling's own
# vocabulary to the skill doing the pointing, because metadata tokens are derived
# from the description text. For most skills the clause words are harmless; for
# `research` they reverse the boundary the clause exists to state. "upstream
# guidance for pinning Python dependencies" gave `research` +1 for `upstream` and
# +1 for `guidance`, and with the web-research-before-process guard's +14 that
# beat `best-practice-research`, the skill the sentence named at the time
# -- retired into `web-research` by #1691, which holds the phrase and this
# exclusion's effect now. Same shape for
# `brief`/`decision` against `research-brief`. Excluded per skill, in the same
# spirit as the per-skill trigger-token exclusions in `_score_definition`; the
# general derivation is untouched.
_SIBLING_POINTER_METADATA_TOKENS = {
    "research": frozenset({"upstream", "guidance", "brief", "decision"}),
}

# These ordinary English words are meaningful only as complete status-board
# phrases. Crediting them separately made unrelated sentences containing
# `models` and `work` look like observed-work inventory requests.
_WHOLE_PHRASE_ONLY_TRIGGER_TOKENS = {
    # `write a handover guide`: the skill's closing handover. Each word is everyday alone.
    # The vault-as-knowledge phrases add `memory`, `recall`, `journal` and `daily`: each is
    # everyday alone, and the vault guard reaches the recipe when a vault is named beside one.
    "wiki": frozenset({"write", "handover", "guide", "memory", "recall", "journal", "daily"}),
    # Every app-work-intake trigger is a phrase of everyday words and app names; its guard
    # needs the app item and the work it becomes together, so the words alone score nothing
    # ("set an alert for 5pm", "summarize the Sentry issues").
    "app-work-intake": frozenset({
        "app", "work", "intake", "spec", "pr", "notion", "confluence", "linear", "issue", "into", "jira",
        "ticket", "link", "back", "inbox", "email", "task", "mail", "alert", "fix", "sentry", "error", "datadog",
    }),
    # The meeting-to-issues phrases add `issues`, `tickets`, `transcript`, `notes`, `items` and
    # `into` to operating-rhythm; alone they are a tracker's, a media input's, or no one's.
    "operating-rhythm": frozenset({"issues", "tickets", "transcript", "notes", "items", "into"}),
    # The audit phrases name the instrumentation review. Alone these words mean a school's
    # instruments, a race car's sensors and contact tracing, and `audit` is code review's.
    "agent-ops-review": frozenset({"instrumentation", "audit", "telemetry", "tracing"}),
    # Only complete domain phrases may score; their ordinary component words
    # must not turn unrelated market, customer or profile mentions into work.
    "market-research": frozenset({"market", "research", "sizing", "tam", "sam", "som", "bottom", "up", "size", "sensitivity", "customer", "evidence", "analysis", "jtbd", "matrix", "competitor", "pricing", "profiles", "competitive"}),
    # Product/video/reel words alone must not acquire a motion-production owner,
    # and neither may the idea-video genre words (a logo, an intro, music).
    "show-reel": frozenset({
        "show", "reel", "product", "showcase", "video", "animated", "film", "motion", "portfolio", "launch", "teaser",
        "promo", "promotional", "sizzle", "hyperframes",
        "graphics", "kinetic", "typography", "logo", "intro", "animation", "music", "visualizer",
    }),
    # Sheet/pixel/game/character words alone must not reach sprite processing.
    "sprite-forge": frozenset({"sprite", "sheet", "pixel", "art", "character", "game", "frames", "2d", "animation"}),
    # Review, screening and criteria words alone must not reach literature
    # screening: a systematic code review or applicant screening stays elsewhere.
    "systematic-review": frozenset({"rapid", "review", "reviewer", "dual", "screening", "title", "abstract", "inclusion", "exclusion", "criteria"}),
    "geospatial-analysis": frozenset({"analysis", "overlay", "spatial", "intersection", "intersect", "layers", "compute", "overlap", "area"}),
    "biomedical-evidence": frozenset({"evidence", "reconciliation", "cross", "check", "variant", "matrix", "capture"}),
    "molecular-docking": frozenset({"molecular", "docking", "rigid", "receptor", "ligand", "poses"}),
    "ai-job-search": frozenset({"ai", "job", "search", "evaluate", "this", "posting", "tailor", "my", "resume", "cv", "prepare", "for", "interview", "track", "applications", "draft", "cover", "letter", "application", "answers"}),
    # The Jev skills are reached through `routing/jev_addressing.py` only:
    # every word their triggers are built from is held back, `jev` included,
    # so a sentence that merely mentions Jev or a review, a failure, or a
    # command never scores one of them.
    "jev-ask": frozenset({"jev", "ask", "question", "score"}),
    "jev-route": frozenset({"jev", "route", "ask", "which", "workflow", "pick"}),
    "jev-failure-triage": frozenset({"jev", "failure", "triage", "ask", "transient"}),
    "jev-review-gate": frozenset({"jev", "review", "gate", "ask", "diff"}),
    "jev-action-check": frozenset({"jev", "action", "check", "ask", "command", "safe", "risk"}),
    "jev-done-check": frozenset({"jev", "done", "check", "ask", "evidence"}),
    "running-work-board": frozenset({"board", "models", "running", "units", "what", "which", "work"}),
    # `plan` gained "make a plan" and "write a plan"/"write the plan", the
    # phrasings that carried its own intervention cases once the bare `plan`
    # token stopped being credited four times over (#1688). `plan` itself is
    # held back by the one-word self-name rule, `a` and `the` are stopwords,
    # and `make` and `write` are held here: crediting `write` alone moved
    # "write a zero downtime migration to add a not-null column" from a
    # data-analysis clarify to a `plan` one, which is the widening this table
    # exists to prevent.
    "plan": frozenset({"make", "write"}),
    # "pi-family" names the runtime only as a whole phrase: `family` alone is an
    # everyday word ("is my family ready for the move?") and bare `pi` belongs
    # to Raspberry-Pi routing.
    "executor-runtime-readiness": frozenset({"family", "pi"}),
    # `dag-ulw` is reached through its complete phrases ("dag ulw", "ulw dag", ...) and by intent through the
    # heavy-lane redirect in `routing/chat.py`. Its words are held back: `dag` alone is data-pipelines'
    # ("airflow dag"), and `ulw` / `ultrawork` alone are `ultrawork`'s own names.
    "dag-ulw": frozenset({"dag", "ulw", "ultrawork"}),
    # `research` reaches these two only through "research before spec",
    # "research before planning", and "compare open source implementations".
    # As bare tokens they are two of the most ordinary words in a coding
    # session, and together they scored 8 -- a high-confidence dispatch -- on
    # "clean up this branch into reviewable commits before I open the PR",
    # which asks for no research at all. The complete phrases still score +6.
    "research": frozenset({"before", "open"}),
    # Every word this skill is built from is an everyday word in a coding
    # session, and the scorer credits a multi-word trigger as its separate
    # tokens too. Left as bare tokens they took "add a TODO comment",
    # "todo: fix this later", "the plan is fine", "show me the diff" and
    # "clear the cache" -- ordinary sentences that have nothing to do with the
    # HUD checklist. `plan` is the worst of them: it is already the token that
    # over-routes the `plan` skill (#1638), and a second skill crediting it
    # would widen an open defect rather than only risking its own. The intent
    # lives in the complete phrases, which already score +6 each, and the
    # two-word name means no bare token can reach the +5 `name:` credit either.
    "todo-checklist": frozenset({"checklist", "clear", "declare", "phase", "plan", "show", "todo"}),
    # The overflow phrasings `context-budget-review` needs -- "context window",
    # "running out of context", "hand off to a new session" -- are built from
    # words that mean nothing on their own. Credited as bare tokens they took
    # "resize the browser window", "the maintenance window is tonight", "the
    # build is running out of disk space", and "hand off the frontend work to a
    # new engineer". The intent is in the complete phrases, which already score
    # +6 each.
    # `cache` alone is the npm or browser cache far more often than the prompt
    # cache ("clear the npm cache", "fix the cache headers"); "prompt cache"
    # and "cache hygiene" still match whole.
    "context-budget-review": frozenset({"cache", "hand", "new", "off", "out", "running", "session", "window"}),
    # `improve` alone is every product request ("how should we improve our
    # mobile app?"); the lexical shortlist reads this table too, so the word no
    # longer admits lifecycle-growth by itself.
    "lifecycle-growth": frozenset({"improve"}),
    # Shortlist-first: under the dispatch gate these single words no longer
    # dispatch anything, but they still decide which skill LEADS a clarify's
    # shortlist. Each is a word the skill uses inside a phrase and that, alone,
    # names another lane's request:
    # - `deploy`, `production`, `app`, `ship` are idea-to-deploy's only in "idea to
    #   deploy", "ship this idea to production", "app delivery loop"; deploying
    #   an existing app is deploy-and-monitor's.
    # - `production` is production-audit's inside "production audit/readiness"
    #   (and credited again beside a readiness word); alone it is where a
    #   deploy lands.
    # - `style` is content-operator's inside "style guide rewrite"; alone it is
    #   how a page looks.
    # - `page` is connector-operator's inside "notion page"; alone it is a web page.
    "idea-to-deploy": frozenset({"deploy", "production", "app", "ship"}),
    "production-audit": frozenset({"production"}),
    "content-operator": frozenset({"style"}),
    "connector-operator": frozenset({"page"}),
    # The continuous-watch phrasings split the same way, one word short of the
    # line: "watching", "monitoring", and "continuously" all say the thing is
    # ongoing, while the bare verbs "keep", "watch", and "monitor" are one-off
    # words that took "keep the old API around", "buy a second monitor", and
    # "watch out for the race condition in this handler". Those three score only
    # inside a complete phrase.
    "automation-blueprint": frozenset({"keep", "monitor", "watch"}),
    # `strategy-brief` gained the capacity-decision phrasings ("capacity
    # planning", "hire or outsource", "demand versus capacity"). `capacity` is
    # a disk, a queue, and this catalog's own route-capacity vocabulary,
    # `planning` belongs to every planning lane, and `demand`, `versus`, and
    # `scope` are ordinary. `hire`, `outsource`, and `headcount` stay
    # creditable: they name the decision this example exists for, and
    # `people-ops` owns the hiring PROCESS through `hiring` rather than `hire`.
    "strategy-brief": frozenset({"capacity", "cut", "demand", "planning", "scope", "versus"}),
    # `legal-compliance-review` gained the negotiation-preparation phrasings.
    # `language` is every localization request, and `position`, `preparation`,
    # and `strategy` are ordinary words this catalog uses constantly. The bare
    # markup words are not triggers at all: `redline` is an engine at its rev
    # limit and a budget at its ceiling, so the intent needs a markup cue and a
    # contract document together, which
    # `contract_redline_before_generic_review` in `policy.py` requires.
    # `negotiation`, `counterparty`, and `clause` stay creditable: nothing else
    # in this catalog owns them.
    "legal-compliance-review": frozenset(
        {"language", "negotiation", "position", "preparation", "redline", "strategy", "the"}
    ),
    # `security-safety-review` gained the rotation phrasings ("key rotation",
    # "rotate the api key", "revoke the old key"). Their loose tokens belong to
    # everything else: `rotate` turns an image and rotates a log file, `key` is
    # a map legend and a dictionary key, `api` is half the catalog, and `old` is
    # ordinary English. Credited alone, `rotate` put this workflow into "rotate
    # the image ninety degrees". The intent needs a rotation verb and a
    # credential noun together, which `credential_rotation_before_toolbelt_readiness`
    # in `policy.py` requires. `credential`, `certificate`, `revoke`, and
    # `rotation` stay creditable: nothing else in this catalog owns them.
    "security-safety-review": frozenset({"api", "key", "old", "rotate", "the", "this"}),
    # `backend` gained the contract-evolution phrasings ("openapi spec",
    # "deprecation window", "sunset date", "api versioning", "breaking api
    # change"). `openapi`, `deprecate`, `deprecation`, and `sunset` are
    # specific enough to score alone -- nothing else in the catalog owns them
    # -- but the words around them are not: crediting `change`, `date`, `spec`,
    # and `window` separately routed "the consumer impact of the price change
    # on our customers" to this workflow at high confidence. Those count only
    # inside a complete phrase.
    "backend": frozenset({"breaking", "change", "date", "spec", "versioning", "window"}),
    # `verification-gate` gained the generated-path phrasings ("generated
    # file", "generated artifact", "source of truth", "regenerate instead of
    # editing"). Every loose token in them is an ordinary word this catalog
    # uses constantly: credited on their own they put this workflow top of
    # "what is the output of this function" and level with `content-operator`
    # on "upload the artifact to the release page". The intent needs both the
    # generated-artifact noun and a provenance cue together, which is what
    # `generated_artifact_provenance_before_deliverable_package` in
    # `policy.py` requires, so none of these words counts alone. The skill's
    # own vocabulary (`verification`, `gate`, `merge`, `lint`, `typecheck`)
    # is untouched.
    "verification-gate": frozenset(
        {
            # `run the release gate` and `release gate check` count whole: these words
            # alone dispatched "run the release gate at the dam". Holding `gate` also
            # makes bare `quality gate` ask instead of dispatching; its longer forms
            # still dispatch.
            "release", "run", "check", "gate",
            "artifact",
            "editing",
            "file",
            "generated",
            "instead",
            "of",
            "output",
            "regenerate",
            "source",
            "truth",
        }
    ),
    # `application-threat-model` is built from words that mean something else
    # almost everywhere else in the catalog: "model" is model-setup and
    # model-optimization, "review" is code-review, "security" is
    # security-safety-review, "design" and "architecture" are the frontend and
    # planning lanes, and "threat", "attack", "case", "trust", "analysis" and
    # "stride" are ordinary English. Credited as bare tokens they moved "which
    # model is cheapest right now" and "what is a tui and how is it different
    # from a gui?" out of clarify and into this workflow. The intent lives in
    # the complete phrases ("threat model", "trust boundary", "attack
    # scenarios", ...). Two tokens stay creditable because no other lane owns
    # them: `application-threat`, which appears only when someone writes the
    # skill name, and `attacker`, which names the actor this workflow exists
    # to reason about.
    # `live-incident-response` is assembled from words this catalog and ordinary
    # English both use constantly: "incident", "response", "severity",
    # "commander", "command", "outage", "production", "down", "declare",
    # "timeline", "recovery", "mitigation", "page", "channel", "roles", "war",
    # "room", "bleeding", "active", "open", "ongoing". Credited as bare tokens
    # they moved "sort the log lines by severity", "he was promoted to
    # commander last year" and "add a timeline to the project plan" toward this
    # workflow, and "production" alone would claim every release sentence in
    # the catalog. The intent lives in the complete phrases ("incident
    # commander", "declare severity", "production outage", "stop the
    # bleeding", ...). Four tokens stay creditable because nothing else owns
    # them: `live-incident`, which appears only when someone writes the skill
    # name, and `sev1`/`sev2`/`sev3`, which are severity levels and never
    # ordinary words.
    # `app-debugging` is built from words every other sentence uses: "root",
    # "cause", "test", "fails", "print", "race", "condition", "lost",
    # "update", "wrong", "value", "flaky", "reproduce", "competing". Credited
    # as bare tokens they dispatched "the root cause of my back pain is bad
    # posture", "my phone update is lost after the reset" and "competing
    # hypotheses about the origin of the universe" here, and led the clarify
    # for "the snow is flaky today". The intent lives in the complete phrases
    # ("flaky test", "race condition", "lost update", "root cause", ...), and
    # "root cause" additionally needs a code word beside it
    # (`EVERYDAY_SENSE_PHRASES`). Two tokens stay creditable because nothing
    # else means them: `app-debugging`, which appears only when someone writes
    # the skill name, and `heisenbug`.
    # `commit-pr-authoring` is built from "commit", "message", "body",
    # "description", "draft", "write", "template", "pull", "tested" and
    # "lore" -- a wedding speech, a cover letter, a nurse's job description and
    # a sourdough recipe all reached it as bare tokens. Only the complete
    # phrases score, and the PR phrases additionally need a code word beside
    # them (`EVERYDAY_SENSE_PHRASES`: "PR" is also public relations). Two
    # tokens stay creditable: `commit-pr`, which appears only in the skill
    # name, and `not-tested`, the trailer itself.
    # `relational-db` is built from "index", "table", "lock", "migration",
    # "query", "shard", "partition", "alter", "plan", "scan" and "size" -- an
    # index fund, a kitchen table, a shard of glass, a customer's query and a
    # dinner-party table setting all reached it as bare tokens. Only the
    # complete phrases score, and the ones that are also ordinary English need a
    # database word beside them (`EVERYDAY_SENSE_PHRASES`). Five tokens stay
    # creditable because nothing else means them: `relational-db` (the skill
    # name), `seq-scans`, `ddl`, `postgres`, and `mysql`.
    # `release-cut` is built from "release", "cut", "tag", "canary", "roll",
    # "back", "deploy", "rollback", "version" and "rollout" -- a band's new
    # release, a haircut, a price tag, a pet canary and a carpet rolled back
    # all reached it as bare tokens. Only the complete phrases score, and the
    # ones that are also ordinary English need a word of shipping software
    # beside them (`EVERYDAY_SENSE_PHRASES`). Two tokens stay creditable
    # because nothing else means them: `release-cut` (the skill name) and
    # `semver`.
    "release-cut": frozenset(
        {
            "back",
            "bump",
            "canary",
            "candidate",
            "command",
            "cut",
            "deploy",
            "goes",
            "last",
            "new",
            "percentage",
            "previous",
            "progressive",
            "release",
            "roll",
            "rollback",
            "rollout",
            "set",
            "staged",
            "tag",
            "trigger",
            "version",
            "what",
        }
    ),
    # `agent-instructions` is built from "agent", "instructions", "file",
    # "cursor", "rules", "set", "update" and "write" -- a travel agent's
    # instructions, a mouse cursor, and any request to update or write
    # anything reached it as bare tokens. Only the complete phrases score,
    # and "cursor rules" also needs a word of the repository beside it
    # (`EVERYDAY_SENSE_PHRASES`). `claude` is held too: as a bare token it
    # lifted "CLAUDE.md 파일 내용 설명해줘", a question about the file, and
    # "README랑 CLAUDE.md 만들어줘" in a new project, which is the interview
    # lane's, over their owners; `gemini` and `copilot` are held for the same
    # reason, since a bare "gemini" is a model name. Two tokens stay creditable because nothing
    # else means them: `agent-instructions` (the skill name) and `cursorrules`.
    "agent-instructions": frozenset(
        {
            "agent",
            "agents",
            "claude",
            "copilot",
            "cursor",
            "file",
            "gemini",
            "instruction",
            "instructions",
            "rule",
            "rules",
            "set",
            "update",
            "write",
        }
    ),
    # `model-compression` is built from "compress", "quantize", "prune",
    # "distill" and their nouns, from "model", "weight", "student", "smaller"
    # and "structured", and from number formats a database or a GPU spec also
    # names (int8, fp8, 4-bit) -- a compressed video, a quantized drum track, a
    # pruned hedge, distilled whisky, a teacher-student ratio, an earthquake's
    # magnitude and an int8 column all say them. Only the complete phrases score; the four tool
    # names that mean nothing else stay creditable: `gptq`, `awq`, `sparsegpt`,
    # `bitsandbytes`.
    "model-compression": frozenset(
        {
            "4-bit",
            "8-bit",
            "aware",
            "bit",
            "compress",
            "compression",
            "distill",
            "distillation",
            "fp8",
            "int8",
            "into",
            "knowledge",
            "magnitude",
            "make",
            "model",
            "our",
            "post",
            "post-training",
            "prune",
            "pruning",
            "quantization",
            "quantization-aware",
            "quantize",
            "quantized",
            "smaller",
            "structured",
            "student",
            "the",
            "this",
            "training",
            "unstructured",
            "weight",
        }
    ),
    # `model-finetuning` is built from "fine", "tune", "tuning", "model",
    # "data", "checkpoint", "baseline", "eval", "adapter", "preference",
    # "promote" and "supervised" -- a fine-tuned email, a workout that needs
    # fine-tuning, a promoted colleague and a song's baseline all reached it as
    # bare tokens. Only the complete phrases score, and "fine-tuning", "fine
    # tuning", "sft", "dpo" and "lora" also need a word of model training beside
    # them (`EVERYDAY_SENSE_PHRASES`). "sft", "dpo" and "lora" are not listed:
    # each is a one-word trigger, which scores as a phrase, so only the
    # everyday-sense row can withdraw it. Tokens that mean nothing else stay
    # creditable: `finetuning`, `untuned`.
    "model-finetuning": frozenset(
        {
            "adapter",
            "baseline",
            "checkpoint",
            "data",
            "direct",
            "eval",
            "fine",
            "fine-tune",
            "fine-tuned",
            "fine-tuning",
            "held",
            "held-out",
            "model",
            "optimization",
            "out",
            "preference",
            "promote",
            "rewards",
            "supervised",
            "tune",
            "tuned",
            "tuning",
            "verifiable",
        }
    ),
    # `skill-eval` is built from "skill", "eval", "evaluate", "load", "good",
    # "harness", "check" and "compatibility" -- "explain these three functions:
    # parse_args, load_config, and run_main" reached it on `load` alone (main's
    # inline-functions negative). Only its complete phrases score.
    "skill-eval": frozenset(
        {
            "any",
            "check",
            "compatibility",
            "eval",
            "evaluate",
            "good",
            "harness",
            "load",
            "skill",
            "will",
        }
    ),
    # `heretic` is built from "model", "steering", "vector", "remove",
    # "reduce", "fewer", "less", "refusals", "censorship", "direction" and
    # "training" -- a steering wheel, an antenna's steering vector, fewer
    # customer refusals and a less formal email all say them. Only its complete
    # phrases score. "abliterated" names a model already edited, which is then
    # quantized or served by its own owner, so it is not credited either.
    "heretic": frozenset(
        {
            "abliterated",
            "activation",
            "ablation",
            "censorship",
            "direction",
            "directional",
            "fewer",
            "free",
            "less",
            "model",
            "reduce",
            "refusal",
            "refusals",
            "remove",
            "steering",
            "suppression",
            "sycophancy",
            "sycophantic",
            "the",
            "training",
            "training-free",
            "vector",
            "vectors",
        }
    ),
    # `internal-audit` is built from "internal", "control", "audit", "test",
    # "sampling", "evidence", "material", "weakness", "significant",
    # "deficiency", "segregation", "duties" and "sox" -- a codebase audit, a
    # bridge's material weakness, a significant other and the Red Sox all
    # reached it as bare tokens. Only the complete phrases score, and "sox",
    # "internal control", "control testing" and "material weakness" also need
    # a word of auditing beside them (`EVERYDAY_SENSE_PHRASES`). Holding "sox"
    # back stops it being credited from "sox 404"; the one-word "sox" trigger
    # still scores as a phrase, which only the everyday-sense row withdraws.
    # Tokens that mean nothing else stay creditable: `icfr`, `itgc`,
    # `reperform`, `reperformance`, `workpaper`.
    "internal-audit": frozenset(
        {
            "404",
            "attribute",
            "audit",
            "control",
            "controls",
            "deficiency",
            "duties",
            "evidence",
            "internal",
            "material",
            "performance",
            "population",
            "sampling",
            "segregation",
            "severity",
            "significant",
            "sox",
            "test",
            "testing",
            "tests",
            "weakness",
        }
    ),
    # `data-share-review` is built from "data", "share", "review", "pii",
    # "redact", "redaction", "strip", "remove", "scrub", "mask", "personal",
    # "anonymize", "dataset", "logs", "scan", "residual", "direct" and
    # "identifiers" -- "what does pii stand for", "mask the background in this
    # photo", "share this doc with my team", "how do I anonymize my browsing"
    # and "my personal data was in a breach" all scored it as bare tokens.
    # Only the complete phrases score. Tokens that mean nothing else stay
    # creditable: `pseudonymize` and its spellings and -ing form, `deidentify`,
    # `de-identify`, `de-identifying`, `quasi-identifier(s)`. Every word of its
    # Korean phrases is held back too: "고객" (customer), "정보" (information)
    # and "외부" (outside) say nothing alone, and the phrases score whole.
    "data-share-review": frozenset(
        {
            *DATA_SHARE_REVIEW_KOREAN_PHRASES,
            "anonymize",
            "data",
            "data-share",
            "dataset",
            "direct",
            "identifier",
            "identifiers",
            "identify",
            "identifying",
            "logs",
            "mask",
            "personal",
            "pii",
            "quasi",
            "redact",
            "redaction",
            "remove",
            "residual",
            "review",
            "scan",
            "scrub",
            "share",
            "strip",
            "these",
        }
    ),
    # `spend-gate` is built from "spend", "pay", "paid", "payment", "buy",
    # "purchase", "order", "checkout", "card", "wallet", "transfer", "money",
    # "cap", "limit", "retry", "use", "send" and "again" -- time is
    # spent, attention is paid, a branch is checked out, imports are put in
    # order, a wallet is lost and a repo is transferred, and none of those
    # moves money. Only the complete phrases
    # score. The two hyphenated names stay creditable: `spend-gate` and
    # `pre-spend` mean nothing else. Every word of its Korean phrases is held
    # back too, so a Korean request scores its phrases whole, as an English
    # one does.
    "spend-gate": frozenset(
        {
            *SPEND_GATE_KOREAN_PHRASES,
            "402",
            "approval",
            "again",
            "approve",
            "behalf",
            "booking",
            "buy",
            "cap",
            "card",
            "challenge",
            "charge",
            "checkout",
            "click",
            "complete",
            "credit",
            "data",
            "did",
            "endpoint",
            "from",
            "gate",
            "http",
            "limit",
            "money",
            "order",
            "paid",
            "pay",
            "pay-per",
            "payment",
            "per",
            "place",
            "pre",
            "purchase",
            "required",
            "retry",
            "saved",
            "send",
            "spend",
            "spending",
            "through",
            "transfer",
            "use",
            "wallet",
        }
    ),
    # `terminal-theme` is built from everyday words: "change the theme of our
    # website" and "the terminal is slow" offered it as bare tokens. Only the
    # complete phrases score.
    "terminal-theme": frozenset(
        {
            "background", "color", "colour", "feel", "for", "like", "look", "make", "my", "scheme", "terminal", "theme",
            "wallpaper", "만들어", "바꿔",
        }
    ),
    # `mobile-pair` is built from "pair", "phone", "connect", "link", "app"
    # and "mobile": "my phone will not pair with my headphones" offered it as
    # a bare-token clarify candidate. Only the complete phrases score, and
    # "pair my phone" / "pair the phone" also need a word of the computer, SSH
    # or OMH beside them unless said alone (`EVERYDAY_SENSE_PHRASES`).
    "mobile-pair": frozenset({"app", "connect", "link", "mobile", "pair", "pairing", "phone"}),
    # `mobile-release` is built from "app", "store", "play", "google",
    # "release", "code", "signing", "privacy", "data", "safety", "form",
    # "review", "track" and "android" -- a phone's store app, a gift card, a
    # safety form at school and a running track all reached it as bare tokens.
    # Only the complete phrases score, and "play store", "app store" and
    # "google play" also need a word of release work beside them
    # (`EVERYDAY_SENSE_PHRASES`). Tokens that mean nothing else stay
    # creditable: `privacyinfo`, `xcprivacy`; `testflight` and `fastlane` are
    # one-word triggers.
    "mobile-release": frozenset(
        {
            "android",
            "api",
            "apis",
            "app",
            "certificate",
            "closed",
            "code",
            "connect",
            "console",
            "data",
            "distribution",
            "expedited",
            "form",
            "google",
            "internal",
            "ios",
            "key",
            "keystore",
            "manifest",
            "mobile",
            "phased",
            "play",
            "privacy",
            "profile",
            "provisioning",
            "reason",
            "release",
            "required",
            "review",
            "safety",
            "signing",
            "store",
            "submission",
            "submit",
            "testing",
            "track",
            "upload",
        }
    ),
    # `data-pipelines` is built from "data", "pipeline", "backfill",
    # "lineage", "replay", "events", "duplicate", "quality", "batch", "job",
    # "schema", "spark", "kafka", "airflow" and "dbt" -- a sales pipeline, a
    # hiring backfill, a family lineage, a spark of joy, Franz Kafka, a room's
    # airflow and a therapy acronym all reached it as bare tokens. Only the
    # complete phrases score, and "backfill", "lineage", "duplicate events",
    # "batch job" and "data quality" also need a word of data engineering
    # beside them (`EVERYDAY_SENSE_PHRASES`). "backfill" and "lineage" are not
    # listed: each is a one-word trigger, which scores as a phrase, so only the
    # everyday-sense row can withdraw it. Tokens that mean nothing else stay
    # creditable: `etl`, `elt`, `dagster`, `idempotent`, `idempotency`.
    "data-pipelines": frozenset(
        {
            "airflow",
            "arriving",
            "batch",
            "check",
            "consumer",
            "data",
            "dbt",
            "dead",
            "duplicate",
            "evolution",
            "events",
            "exactly",
            "job",
            "kafka",
            "key",
            "late",
            "letter",
            "model",
            "once",
            "pipeline",
            "pipelines",
            "quality",
            "queue",
            "replay",
            "run",
            "schema",
            "spark",
            "the",
            "topic",
        }
    ),
    # `iac-change` is built from "infrastructure", "code", "plan", "apply",
    # "state", "drift", "cost", "delta", "helm", "chart", "stage" and
    # "kubernetes" -- a sci-fi plan, a boat's helm, continental drift and a
    # crashing pod all reached it as bare tokens. Only the complete phrases
    # score, and "cost delta", "drift detection" and "helm chart" also need a
    # word of infrastructure beside them (`EVERYDAY_SENSE_PHRASES`).
    # `terraform` is held too: "we need to terraform mars" is a verb. Tokens
    # that name only an infrastructure tool stay creditable: `iac`, `opentofu`,
    # `pulumi`, `cloudformation`, `kubectl`, `kustomize` and `infracost`.
    "iac-change": frozenset(
        {
            "apply",
            "change",
            "chart",
            "code",
            "cost",
            "delta",
            "detection",
            "diff",
            "drift",
            "helm",
            "infrastructure",
            "k8s",
            "kubernetes",
            "manifest",
            "manifests",
            "module",
            "plan",
            "preview",
            "set",
            "stage",
            "staged",
            "state",
            "the",
            "terraform",
            "tofu",
            "upgrade",
        }
    ),
    # `security-event-response` is built from "security", "event", "secret",
    # "license", "advisory", "leaked", "committed", "key", "history" and
    # "dependency" -- a travel security advisory, a driver's licence, a secret
    # recipe and a leaked movie ending all reached it as bare tokens. Only the
    # complete phrases score, and the ones that are also ordinary English need
    # a word of code beside them (`EVERYDAY_SENSE_PHRASES`). Four tokens stay
    # creditable because nothing else means them: `security-event-response`
    # (the skill name), `cve`, `gpl` and `agpl`.
    "security-event-response": frozenset(
        {
            # The words of the incident phrases: each is everyday alone, so only the
            # whole phrase says something is happening.
            "account", "takeover", "suspected", "unauthorized", "access", "exfiltrating", "customer", "data",
            "advisory",
            "alert",
            "analysis",
            "api",
            "audit",
            "aws",
            "committed",
            "compatibility",
            "compatible",
            "credential",
            "dependabot",
            "dependency",
            "event",
            "git",
            "history",
            "key",
            "leaked",
            "license",
            "our",
            "reachability",
            "response",
            "secret",
            "security",
            "triage",
            "vulnerability",
            "vulnerable",
        }
    ),
    "relational-db": frozenset(
        {
            "alter",
            "analyze",
            "bloat",
            "concurrently",
            "create",
            "database",
            "deploy",
            "during",
            "explain",
            "index",
            "large",
            "lock",
            "lock-safe",
            "migration",
            "missing",
            "need",
            "online",
            "partition",
            "partitioning",
            "plan",
            "queries",
            "query",
            "relational",
            "safe",
            "scan",
            "scans",
            "seq",
            "sequential",
            "shard",
            "sharding",
            "size",
            "table",
            "took",
            "what",
            "which",
        }
    ),
    # `git-workflow` is built from "conflict", "resolve", "history", "clean",
    # "force", "push", "cherry", "pick", "bisect", "undo", "lost", "recover",
    # "stack" and "branch" -- two teams in conflict, a car forced out of the
    # snow, apples picked at an orchard and an angle bisected with a compass
    # all reached it as bare tokens. Only the complete phrases score, and the
    # phrases that are also ordinary English need a git word beside them
    # (`EVERYDAY_SENSE_PHRASES`). Three tokens stay creditable because nothing
    # else means them: `git-workflow` (the skill name), `force-with` (from
    # `--force-with-lease`), and `reflog`. `reflog` is not in the explicit
    # boost below: "the reflog of my feelings" dispatched on it alone.
    "git-workflow": frozenset(
        {
            "bisect",
            "branch",
            "broke",
            "cherry",
            "cherry-pick",
            "clean",
            "commit",
            "commits",
            "conflict",
            "conflicts",
            "detached",
            "find",
            "force",
            "force-push",
            "git",
            "head",
            "history",
            "interactive",
            "last",
            "lease",
            "lost",
            "markers",
            "merge",
            "pick",
            "prs",
            "push",
            "rebase",
            "recover",
            "resolve",
            "rewrite",
            "squash",
            "stack",
            "stacked",
            "undo",
            "which",
        }
    ),
    "commit-pr-authoring": frozenset(
        {
            "authoring",
            "body",
            "commit",
            "description",
            "draft",
            "lore",
            "message",
            "messages",
            "not",
            "pull",
            "squash",
            "template",
            "tested",
            "trailer",
            "trailers",
            "write",
        }
    ),
    "app-debugging": frozenset(
        {
            "add",
            "analysis",
            "app",
            "application",
            "bug",
            "but",
            "cause",
            "competing",
            "condition",
            "debugging",
            "disappears",
            "fails",
            "failure",
            "find",
            "flaky",
            "hypotheses",
            "intermittent",
            "intermittently",
            "locally",
            "lost",
            "minimal",
            "one",
            "passes",
            "print",
            "race",
            "reproduce",
            "reproduction",
            "return",
            "returns",
            "root",
            "root-cause",
            "run",
            "test",
            "tests",
            "update",
            "value",
            "wrong",
        }
    ),
    "live-incident-response": frozenset(
        {
            "active",
            "an",
            "assign",
            "bleeding",
            "bridge",
            "call",
            "channel",
            "command",
            "commander",
            "declare",
            "down",
            "have",
            "incident",
            "is",
            "live",
            "mitigation",
            "on-call",
            "ongoing",
            "open",
            "outage",
            "page",
            "production",
            "recovery",
            "response",
            "right",
            "roles",
            "room",
            "service",
            "severity",
            "site",
            "stop",
            "temporary",
            "the",
            "timeline",
            "verify",
            "war",
            "we",
            "who",
        }
    ),
    "application-threat-model": frozenset(
        {
            "a",
            "abuse",
            "an",
            "analysis",
            "application",
            "architecture",
            "attack",
            "boundaries",
            "boundary",
            "build",
            "case",
            "cases",
            "could",
            "design",
            "do",
            "how",
            "model",
            "modeling",
            "modelling",
            "review",
            "scenario",
            "scenarios",
            "security",
            "session",
            "stride",
            "the",
            "threat",
            "threats",
            "tree",
            "trees",
            "trust",
            "what",
            "workshop",
            "would",
        }
    ),
    # `long-document-reading` names its work with the most ordinary words in
    # the catalog -- "read", "document", "pdf", "report", "contract", "page",
    # "large", "long", "process". Credited as bare tokens they claimed "read
    # the README", "document the API", "process this refund", and every
    # bug-report sentence. The intent lives in the complete phrases and in the
    # routing guard (`long_document_reading_before_paper_or_materials`), which
    # requires a document noun, a size or page-count cue, and a reading verb
    # together.
    "long-document-reading": frozenset(
        {
            "300",
            "annual",
            "big",
            "chunk",
            "chunks",
            "contract",
            "document",
            "entire",
            "hundreds",
            "huge",
            "large",
            "long",
            "manual",
            "page",
            "pages",
            "pdf",
            "process",
            "read",
            "reading",
            "report",
            "review",
            "summarize",
            "the",
            "this",
            "through",
            "too",
            "very",
            "whole",
        }
    ),
    # `model-optimization` names the onboarding process with ordinary ML and
    # tuning words. Credited as bare tokens they made "which model is cheapest
    # right now", "optimize database indexes", and "calibrate the load
    # balancer weights" name this workflow as a candidate. The intent lives
    # only in the complete phrases ("onboard new model", "model calibration",
    # ...), which the +6 phrase match already covers.
    "model-optimization": frozenset(
        {"calibrate", "calibration", "model", "new", "onboard", "optimization", "optimize"}
    ),
    # `inference-serving` names its work with ordinary infra words --
    # "serve", "serving", "deploy", "endpoint", "benchmark", "quantization".
    # Credited as bare tokens they claimed API-serving and web-deploy chat.
    # Complete phrases and the engine names (`vllm`, `llama.cpp`) carry the
    # intent.
    "inference-serving": frozenset(
        {
            "benchmark",
            "deploy",
            "endpoint",
            "inference",
            "model",
            "quantization",
            "serve",
            "serving",
            "the",
            "this",
            "which",
        }
    ),
    # `tech-debt-audit` names its work with words other domains own outright
    # -- "debt" is personal finance and loan-domain vocabulary, "audit" is
    # code-review's trigger, "ledger" is bookkeeping. Credited as bare tokens
    # they claimed finance chat and every review request. Complete phrases
    # ("tech debt", "debt ledger", ...) carry the intent; no single token is
    # unambiguous alone.
    # The architecture-deepening phrases are held the same way, and each one
    # names the code it is about ("... this codebase", "... this repo"); they
    # are clarify-only too (`_TECH_DEBT_AUDIT_CLARIFY_ONLY_TRIGGERS`):
    # "architecture" is ML models, cloud and network infra, buildings, org
    # charts and system design; "improve" is everyday;
    # "shallow modules" and "deepening opportunities" are courses and client
    # accounts. Without the code noun inside the phrase nothing scores, and
    # the message routes exactly as it did before these phrases existed.
    "tech-debt-audit": frozenset(
        {
            "architecture",
            "audit",
            "code",
            "codebase",
            "debt",
            "deepening",
            "improve",
            "in",
            "is",
            "ledger",
            "modules",
            "of",
            "opportunities",
            "our",
            "repo",
            "report",
            "shallow",
            "tech",
            "technical",
            "the",
            "this",
            "where",
        }
    ),
    # `visual-qa` carries the cues of two retired skills. `award-bar-score`
    # named its work with words every other lane owns -- "review" is
    # code-review, "site" and "website" are frontend, and "award", "score"
    # and "day" are ordinary business vocabulary -- and `design-quality-gate`
    # with "premium", "quality", "publishing", "pdf" and "ppt". Complete
    # phrases ("award winning website", "pdf design quality", ...) carry the
    # intent; the only bare tokens left are the award bodies' own names.
    "visual-qa": frozenset(
        {
            "award",
            "awards",
            "bar",
            "css",
            "day",
            "design",
            "gate",
            "high",
            "it",
            "make",
            "max",
            "my",
            "of",
            "pdf",
            "ppt",
            "premium",
            "pro",
            "publishing",
            "quality",
            "ready",
            "review",
            "score",
            "site",
            "the",
            "validation",
            "website",
            "winning",
        }
    ),
    # `refactor-plan` names its work with the two most ordinary words in the
    # catalog -- "refactor" and "plan" -- plus "phases", "restructure", and
    # "blast". Credited as bare tokens they claimed every planning and
    # cleanup message. Complete phrases carry the intent.
    # The upgrade phrasings added later split the same way, into words with a
    # meaning everywhere else: `upgrade` is a laptop and a subscription tier,
    # `version`/`major`/`next` are ordinary, `framework` and `dependency`
    # belong to half the catalog, and `lockfile` is the only unambiguous one.
    # The intent is carried by the complete phrases and by
    # `dependency_upgrade_before_generic_plan` in `policy.py`.
    "refactor-plan": frozenset(
        {
            "blast", "breaking", "change", "dependency", "framework", "major", "module", "next", "phased",
            "phases", "plan", "planning", "radius", "refactor", "restructure", "rollback", "the", "this",
            "to", "upgrade", "version",
        }
    ),
    # `codebase-uml` names its picture with the vocabulary of every code
    # question -- "draw", "diagram", "architecture", "package", "module",
    # "picture". Credited as bare tokens they made "which package owns the
    # router" and "draw up a release plan" name the diagram as a candidate.
    # Only `uml` and `plantuml` are unambiguous alone; the rest dispatch as
    # complete phrases.
    "codebase-uml": frozenset(
        {
            "architecture",
            "class",
            "code",
            "codebase",
            "dependency",
            "diagram",
            "draw",
            "module",
            "package",
            "picture",
            "the",
            "this",
            "visualization",
            "visualize",
        }
    ),
    # `frontend-refactor` shares its vocabulary with every coding request --
    # "refactor", "component", "state", "hook", "split". Credited as bare
    # tokens they made "refactor this function" and "what is state management"
    # name the workflow as a candidate. The intent lives in the complete
    # phrases, which the +6 phrase match already covers.
    "frontend-refactor": frozenset(
        {
            "cleanup",
            "component",
            "hook",
            "management",
            "refactor",
            "split",
            "state",
            "the",
            "this",
        }
    ),
    # `memory-sync` gained natural interview phrases ("your memories",
    # "memories still true", "memory interview"); their loose tokens are
    # everyday words that made "how do computers store memories" name this
    # workflow ("memories") and would credit any "is it still true ..."
    # sentence ("still", "true") or pull deep-interview requests
    # ("interview"). The intent lives only in the complete phrases; "your"
    # stays creditable because it was already trigger vocabulary before
    # these phrases landed.
    "memory-sync": frozenset({"interview", "memories", "still", "true"}),
    # `external-connector-readiness` gained the memory-provider lifecycle
    # phrases ("switch memory provider", "delete provider memory", "export
    # memory provider data"). Their loose tokens are the vocabulary of every
    # memory-review and every file request: crediting `memory` alone made
    # ordinary MEMORY.md curation name this connector workflow, and `delete`,
    # `export`, or `switch` alone claimed unrelated local work. The intent
    # lives only in the complete phrases, which the phrase match already
    # covers. `provider`, `readiness`, `adoption`, and `connector` stay
    # creditable because they were this skill's trigger vocabulary before
    # these phrases landed.
    #
    # The trial phrasings added later ("memory provider trial", "... migration",
    # "... rollback", "... benchmark") split the same way, into words the rest
    # of the catalog owns: `deploy-and-monitor` answers "what is a rollback",
    # `backend` owns "migrate the old database", `ultraperf` owns
    # "benchmark this function" (it holds the `benchmark` trigger since #1691
    # folded `performance-goal` into it). Credited as bare tokens they pulled all three
    # toward this lane -- "we need to migrate the old database this weekend"
    # put it level with `backend`. The intent is in the compound noun `memory
    # provider`, which scores +6 on its own. `trial` is deliberately absent
    # from this list: it was already creditable here ("external tool trial",
    # "voice connector trial"), and holding it back now would move cases the
    # trial phrasings never touched.
    "external-connector-readiness": frozenset(
        {
            # Its video phrases count whole: the words alone ask for the video, not a connector.
            "video", "generation", "provider", "text",
            "benchmark",
            "delete",
            "disable",
            "export",
            "failure",
            "lifecycle",
            "memory",
            "migrate",
            "migration",
            "portability",
            "posture",
            "retention",
            "rollback",
            "switch",
            "switching",
            "sync",
        }
    ),
    # `adversarial-consensus` names its mechanic with ordinary planning words --
    # "red team this plan", "attack this proposal", "poke holes in this". Split
    # into tokens they are the vocabulary of every planning request: crediting
    # `plan` alone made the catalog question "what can OMH do for plan?" score
    # this workflow at high confidence and show its card instead of the picker.
    # The distinctive tokens (`adversarial`, `consensus`, `perspective`,
    # `red-team`, `hyperplan`) still score; these carry the intent only inside a
    # complete trigger phrase, which the +6 phrase match already covers. The
    # non-English words with the same problem live beside their own language's
    # phrases, in that language's trigger pack `whole_phrase_only_tokens` --
    # a hold-back belongs wherever the phrase it guards was authored.
    "adversarial-consensus": frozenset(
        {
            "attack",
            "holes",
            "independent",
            "multi",
            "multiple",
            "plan",
            "planning",
            "poke",
            "proposal",
            "red",
            "review",
            "team",
        }
    ),
    # `llm-app-dev` is named out of the most generic vocabulary in the catalog:
    # `llm`, `app`, `build`, `output`, `schema`, `prompt`, `eval`, `set`. Split
    # into tokens, "what does an llm agent eval look like?" and "the app build
    # failed" both credit this workflow, and `llm` alone appears in every
    # sentence about agents -- which is `agent-evaluation`'s and `agent-debug`'s
    # subject, not this one. `rag` is held back for the same reason even though
    # it looks distinctive: crediting it dispatched "rename the rag pipeline
    # package" and "refactor the rag pipeline module" -- ordinary renames on an
    # LLM component -- at a score of 9 against a field of 4s. Only `dev` and
    # `llm-app` stay creditable on their own; the rest carry the intent only
    # inside a complete trigger phrase, which the phrase match and the
    # `direct:llm_app_dev` boost cover.
    #
    # English only -- not because a non-English entry could not be held back
    # (pack entries are normalized through `routing_tokens` before use, same as
    # these), but because the Korean triggers do not need the hold-back at all:
    # measured on "앱 개발
    # 시작하자", "기능 개발 계획 세워줘", "버전 관리 어떻게 해?", "출력 형식
    # 바꿔줘", and "프롬프트 좀 고쳐줘", their token credit tops out at 6, which
    # stays in clarify and never dispatches.
    "llm-app-dev": frozenset(
        {
            "app",
            "application",
            "augmented",
            "build",
            "development",
            "eval",
            "feature",
            "generation",
            "golden",
            "json",
            "llm",
            "output",
            "pipeline",
            "prompt",
            "rag",
            "retrieval",
            "schema",
            "set",
            "structured",
            "suite",
            "versioning",
        }
    ),
    # `finance-analysis` carries the accounting phrase "month-end close", and
    # the scorer credits a multi-word trigger as its separate tokens too. That
    # handed this workflow the bare word `close`, which is a connection, a
    # modal, a file handle, a tab, and an estimate near a number -- and, on
    # "close this story, it is done", the top candidate at a score of 4 over
    # every workflow that has anything to do with finishing work.
    #
    # What the hold-back costs, measured rather than assumed. An accounting
    # request that spells the cue is untouched, because "month-end close" is a
    # domain trigger in `SPECIALIST_DOMAIN_TRIGGERS` and scores +54 through
    # `domain:`, never through this token: "month-end close variance for
    # October", "prepare the month-end close checklist" and "budget variance
    # for the month-end close" all hold at 54. An accounting request that does
    # NOT spell it loses the 3 points this token was giving it.
    # "variance analysis for the monthly close" keeps its dispatch (12 -> 9),
    # but "we need to close the books for September" and "reconcile the ledger
    # before the close" lose the top slot in a clarify, and "the quarterly
    # close is delayed because of accruals" and "revenue recognition and the
    # period close" drop from medium to low. No accounting sentence lost a
    # dispatch, which is why this is priced as acceptable and not as untouched;
    # the fix if it ever matters is a domain cue for those phrasings, which is
    # a finance-routing change and not this one's.
    #
    # Only `close` is held. `month` and `end` were measured on "at the end of
    # the month we ship the release" and leave this workflow third at 6 inside
    # a clarify, which is not the reported defect and not this change's to move.
    "finance-analysis": frozenset({"close"}),
    # `frontend` names its scroll-motion lane out of everyday words: "smooth
    # scroll", "smooth scrolling", "scroll animation", "parallax scroll".
    # Split into tokens, `scroll` alone credited this workflow for any
    # sentence that merely mentions scrolling -- "the mouse wheel scroll is
    # broken in my terminal emulator" moved from clarify to a frontend
    # dispatch on `scroll` plus the pre-existing `broken`/`terminal`. The
    # intent lives in the complete phrases, which the phrase match already
    # scores; `parallax` stays creditable because it is distinctive UI
    # vocabulary rather than everyday words, and `animation` was frontend
    # trigger vocabulary before this lane landed.
    # The design-reference lane (2026-10-07) builds its phrases from everyday
    # words too: "chart styling", "dashboard charts", "better footer", "logo
    # marquee", "split text animation", "component registry". Credited as
    # tokens, "chart a course", "the footer of the email", and "split text
    # into sentences" would score this workflow, and "dashboard charts"
    # would credit every ops dashboard; the intent lives in the
    # complete phrases. `marquee` is held back because "a marquee signing"
    # is sports vocabulary; `neobrutalism`, `shadcn`, and `tooltip` stay
    # creditable as distinctive UI vocabulary.
    # The rendered-scene lane builds its phrases from "scene", "voxel",
    # "art", and the "three" of three.js: credited alone they name this
    # workflow for a crime scene, voxel-based morphometry, and a city's art
    # scene. `webgl` and `threejs` stay creditable.
    "frontend": frozenset(
        {
            "scene",
            "voxel",
            "art",
            "three",
            "effect",
            "hero",
            "scroll",
            "scrolling",
            "smooth",
            "chart",
            "charts",
            "dashboard",
            "theme",
            "theming",
            "colors",
            "footer",
            "better",
            "site",
            "website",
            "neo",
            "logo",
            "marquee",
            "split",
            "text",
            "registry",
            # The appearance phrases "looks like ai slop", "look like ai
            # slop", "feels like ai slop", and "screams ai slop" put a
            # restyle of a page or a section with frontend. Their words are
            # everyday ("this looks good", "I feel like the build is slow"),
            # so they score only as the whole phrase.
            "look",
            "looks",
            "feels",
            "like",
            "screams",
            # The design-to-code phrases ("figma frame", "implement this figma") add these;
            # a Figma file to export, a picture frame, or code sent by Friday is not a UI.
            "figma",
            "frame",
            "code",
            "implement",
            "build",
            "this",
            # The design-ownership phrases folded in from the retired
            # `design-orchestration` ("take on the design", "handle this
            # product design") and the site-making ones from
            # `design-quality-gate`.
            "take",
            "handle",
            "product",
            "ownership",
            "orchestration",
            "award",
            "beautiful",
            "winning",
            "publishing",
            "premium",
            "high",
            "quality",
            "pro",
            "max",
        }
    ),
    # `anti-slop pass`, `anti-slop review`, `anti-slop sweep`, `ai slop`, and
    # `deslop review` are the cleaner's own phrases; held back here, their
    # words earn no trigger-token credit on their own. `anti-slop` itself is
    # held back too: as a bare word it is an adjective for a stance or a
    # quality ("an anti-slop policy", "the README is anti-slop now") at least
    # as often as a request, so only the request-shaped phrases score, and
    # `pass` and `sweep` are everyday words. `anti-slop cleanup` was measured
    # and left out: `cleanup` is a trigger of its own, so the phrase reached
    # dispatch strength on reports ("the anti-slop cleanup broke the build").
    # This governs trigger-token scoring only: `slop` is still a
    # description word (`metadata:slop`, +1), and the lexical shortlist ranks
    # on trigger text with two-letter words such as `ai`, which never become
    # routing tokens and so cannot be held back here at all.
    # Measured: without `anti-slop` (and with it `anti` and `slop`), "anti-slop
    # pass on src/auth", stance talk such as "our anti-slop policy for pull
    # requests", and UI sentences such as "this settings page feels like AI
    # slop" dispatched the cleaner, and "the anti-virus flagged slop in the
    # logs" named it as the candidate; without `pass` and `sweep` the pass
    # and a report of a finished sweep dispatched. `review` is defensive
    # rather than measured: it is `code-review`'s word, and no sentence in the
    # corpus moved when it was held back.
    # Beside its own slop words the cleaner earns its code and prose nouns and
    # cleanup verbs back; see `_SLOP_CLEANER_CONTEXT_TOKENS`.
    # `anti-slop` normalizes to `anti-slop`, `anti`, and `slop`, so this one
    # entry holds back all three.
    "ai-slop-cleaner": frozenset({"anti-slop", "pass", "review", "sweep"}),
    # `web search backend` names the Hermes setting that picks which provider
    # serves search; `backend` alone is the server side of the user's own app
    # ("deploy the backend", "set up a new backend for the web app"), where the
    # bare token credited this setup guide. `web search costs too much` and
    # `free web search tier` are built from pricing words: as bare tokens they
    # led clarifies about cloud bills, a vendor's free tier, and "too much
    # logging", and turned "how much does it cost" from a direct answer into
    # a clarify. Only the complete phrases score.
    "websearch-setup": frozenset({"backend", "costs", "free", "much", "tier", "too"}),
    "rules-distill": frozenset({"distill"}),
}


def _normalized_trigger_token_holdback(entries: frozenset[str]) -> frozenset[str]:
    # `trigger_tokens` below is built from `_tokens(...)`, which folds every
    # token through `routing_tokens` -- NFKD normalization that decomposes
    # precomposed Hangul syllables into their component jamo. Subtracting the
    # *raw* `_WHOLE_PHRASE_ONLY_TRIGGER_TOKENS` entries would compare an
    # as-written composed Korean word against decomposed tokens it can never
    # equal, so the hold-back would silently remove nothing for Korean
    # entries (see `tests/test_trigger_holdback_reachability.py`). Running
    # each entry through the same `_tokens` pipeline before subtracting keeps
    # this a set difference over a shared representation, so authors can
    # write entries -- Korean or English -- in ordinary composed form.
    # `_tokens` itself is defined later in this module (it is only a thin
    # `routing_tokens(value, stopwords=_STOPWORDS)` wrapper), and this table
    # is built at import time, so call `routing_tokens` directly here rather
    # than forward-reference `_tokens`.
    normalized: set[str] = set()
    for entry in entries:
        normalized.update(routing_tokens(entry, stopwords=_STOPWORDS))
    return frozenset(normalized)


_NORMALIZED_WHOLE_PHRASE_ONLY_TRIGGER_TOKENS = {
    name: _normalized_trigger_token_holdback(entries) for name, entries in _WHOLE_PHRASE_ONLY_TRIGGER_TOKENS.items()
}

_SPECIALIST_LANGUAGE_PACK_SKILLS = frozenset(
    {
        "lifecycle-growth",
        "product-discovery-validation",
        "sales-pipeline-review",
    }
)


@lru_cache(maxsize=1)
def _trigger_pack_packs() -> tuple[TriggerLanguagePack, ...]:
    """Shipped packs plus the person's own, for the scoring layer only.

    Shipped packs already merged into the catalog, so their *phrases* arrive
    through `definition.triggers`; they are re-read here for their hold-back
    entries, which are a scoring concern rather than a catalog one. User packs
    contribute both, and only here: a local pack must widen what this router
    recognises without rewriting the product's generated artifacts.
    """
    known_skills = frozenset(definition.name for definition in builtin_definitions())
    shipped = shipped_trigger_language_packs(known_skills)
    user_packs, _ = load_user_trigger_language_packs(None, known_skills)
    return shipped + user_packs


@lru_cache(maxsize=1)
def _user_trigger_pack_phrases() -> dict[str, tuple[str, ...]]:
    return merged_trigger_phrases(
        tuple(pack for pack in _trigger_pack_packs() if pack.origin == ORIGIN_USER)
    )


@lru_cache(maxsize=1)
def _normalized_user_trigger_pack_phrases() -> tuple[tuple[str, str, str], ...]:
    """(skill, authored phrase, normalized phrase), longest normalized first.

    Longest first so a phrase is reported over a shorter one it contains; the
    tie-breakers keep the order total, because this is a cached tuple another
    surface reads and an unstable order would make the reported cue drift
    between processes for the same message.
    """
    rows = [
        (skill, phrase, normalized_phrase(phrase))
        for skill, phrases in _user_trigger_pack_phrases().items()
        for phrase in phrases
    ]
    return tuple(
        sorted(
            (row for row in rows if row[2]),
            key=lambda row: (-len(row[2]), row[0], row[2]),
        )
    )


def user_trigger_pack_phrase_match(query: str | RoutingQuery) -> tuple[str, str]:
    """Return (skill, authored phrase) for the user-pack phrase this query contains.

    `("", "")` when no user pack recognises the text. Shipped packs are excluded
    deliberately: their phrases merge into the catalog and reach every surface
    built from it, so this answers the one question no other surface can --
    whether the person's own pack is the only reason this message routes.

    Normalization and command-phrase handling both mirror the scoring path, so a
    match here is never looser than the match the router itself makes on the same
    phrase. The command split is the part that is easy to leave out and wrong to:
    `_prepare_definition` sorts a trigger like `/omh` into `command_trigger_phrases`
    and matches it with a word-boundary pattern rather than plain containment, so
    a gate using containment alone would fire on `abre /omh. ahora` for a skill
    the router scores no pack trigger for.
    """
    phrases = _normalized_user_trigger_pack_phrases()
    # Ahead of normalization on purpose: with no user packs installed -- the
    # shipped case and every repo test -- this is a cached tuple lookup and the
    # caller pays nothing for a question that has no answer here.
    if not phrases:
        return ("", "")
    normalized_query = RoutingQuery.coerce(query).normalized
    if not normalized_query:
        return ("", "")
    for skill, phrase, normalized_trigger in phrases:
        matcher = (
            _command_trigger_match
            if normalized_trigger in _COMMAND_TRIGGER_PHRASES
            else _trigger_phrase_match
        )
        if matcher(normalized_query, normalized_trigger):
            return (skill, phrase)
    return ("", "")


@lru_cache(maxsize=1)
def _shipped_trigger_pack_cues() -> tuple[tuple[str, str, str], ...]:
    """Index authored cue labels by the same skill and trigger fold the scorer reports."""
    return tuple(
        (skill, phrase, normalized_phrase(phrase))
        for pack in _trigger_pack_packs()
        if pack.origin == ORIGIN_SHIPPED
        for skill, phrases in pack.skills
        for phrase in phrases
    )


def shipped_trigger_pack_matches(query: str | RoutingQuery) -> dict[tuple[str, str], str]:
    """Candidates for the hint bridge. Only the router can confirm which actually scored."""
    normalized = RoutingQuery.coerce(query).normalized
    return {
        (skill, f"trigger:{folded}"): phrase
        for skill, phrase, folded in _shipped_trigger_pack_cues()
        if folded in normalized and _trigger_phrase_match(normalized, folded)
    }


@lru_cache(maxsize=1)
def _pack_trigger_token_holdback() -> dict[str, frozenset[str]]:
    return {
        skill: _normalized_trigger_token_holdback(frozenset(tokens))
        for skill, tokens in merged_holdback_tokens(_trigger_pack_packs()).items()
    }


def _trigger_token_holdback_for(name: str) -> frozenset[str]:
    return _NORMALIZED_WHOLE_PHRASE_ONLY_TRIGGER_TOKENS.get(
        name, frozenset()
    ) | _pack_trigger_token_holdback().get(name, frozenset())


@lru_cache(maxsize=1)
def _shipped_latin_pack_phrases() -> dict[str, frozenset[str]]:
    """Shipped pack phrases written wholly in Latin script, by skill.

    A pack in a Latin-script language shares the English token space. Its
    phrases borrow English words (`bug`, `crash`, `error`, `file`), and its own
    words fold to English ones once diacritics are dropped (`cần` to `can`,
    `bạn` to `ban`, `thêm` to `them`). If their tokens entered `trigger_tokens`
    each would score for the skill on an unrelated English message, so such a
    phrase scores only as a whole phrase. A phrase with any Hangul, Kana or Han
    letter is not Latin script and keeps scoring as before.
    """
    known_skills = frozenset(definition.name for definition in builtin_definitions())
    return {
        skill: frozenset(phrase for phrase in phrases if is_latin_script(phrase))
        for skill, phrases in merged_trigger_phrases(shipped_trigger_language_packs(known_skills)).items()
    }


# Trigger-pack languages whose held-back phrases credit once per skill per
# message (see `_held_back_pack_phrases`). An explicit opt-in: a pack built on
# the rule that every everyday word is held back belongs here, and one whose
# held-back phrases are meant to sum does not.
_ONE_HELD_BACK_PHRASE_PACK_LANGUAGES = frozenset({"ru"})


def _held_back_pack_phrases(name: str, holdback: frozenset[str]) -> frozenset[str]:
    """`name`'s trigger-pack phrases whose every word is held back, normalized.

    Such a phrase is evidence only as a whole, worth one phrase credit and
    nothing else, so it asks rather than dispatches. Two of them in one
    message are still one piece of evidence: the words of "monthly report for
    the bosses" and "report to management" overlap, and an everyday sentence
    can say both, so crediting each one summed two everyday phrases into a
    dispatch (#2301). Scoring credits at most one of these per skill per
    message, for the packs named in `_ONE_HELD_BACK_PHRASE_PACK_LANGUAGES`
    only. The Korean pack was written the other way: its nested and paired
    phrases (`차트 스타일링` holding `스타일링`'s words, `모델 서빙` beside
    `서빙 벤치마크`) are meant to add up, so it keeps scoring every phrase,
    and so does the English catalog.
    """
    phrases = {
        normalized_phrase(phrase)
        for pack in _trigger_pack_packs()
        if pack.language in _ONE_HELD_BACK_PHRASE_PACK_LANGUAGES
        for skill, pack_phrases in pack.skills
        if skill == name
        for phrase in pack_phrases
    }
    return frozenset(
        phrase
        for phrase in phrases
        if (words := routing_tokens(phrase, stopwords=_STOPWORDS)) and words <= holdback
    )


def shipped_latin_pack_phrases(skill: str) -> frozenset[str]:
    """`skill`'s shipped pack phrases that score only as whole phrases."""
    return _shipped_latin_pack_phrases().get(skill, frozenset())


def phrase_only_triggers(definition: SkillDefinition) -> frozenset[str]:
    """Triggers whose words are neither trigger tokens nor lexical index terms."""
    whole_request = _WHOLE_REQUEST_TRIGGERS.get(definition.name, frozenset())
    return shipped_latin_pack_phrases(definition.name) | {
        trigger for trigger in definition.triggers if normalized_phrase(trigger) in whole_request
    }


# A one-word name preceded by one of these is a noun phrase headed by the
# name, not a word used in passing.
_NAME_DETERMINERS = ("a", "an", "the", "this", "that", "our", "my", "your", "its")

# ... provided the name is also the END of that noun phrase. English puts a
# modifier before the noun it modifies, so "a backend engineer" is a request
# about an ENGINEER and "the backend for observer lookup" is a request about
# the BACKEND. What tells them apart is the word after the name: a noun
# continues the phrase, and one of these closes it. A closed set of function
# words and nothing else -- the moment this needs a content word added, the
# rule has stopped being grammatical and should be replaced rather than
# extended.
_NOUN_PHRASE_CLOSERS = frozenset(
    {
        "and", "are", "as", "at", "be", "but", "by", "can", "for", "from", "has", "have",
        "in", "into", "is", "it", "needs", "of", "on", "or", "should", "so", "still",
        "that", "to", "was", "were", "when", "which", "will", "with", "would",
    }
)


def _name_heads_a_noun_phrase(normalized_query: str, name: str) -> bool:
    """True when a determiner introduces the name and nothing extends it.

    This is the difference between the two senses #1688 could not separate by
    score, because their evidence is identical: "implement the backend for
    observer lookup" is a request about the backend, and "should I hire a
    backend engineer" is a request about an engineer. Both name the skill and
    nothing else does, so the sentence has to say which, and the only place it
    does is the word on either side.
    """
    words = normalized_query.replace(",", " ").replace(";", " ").replace(".", " ").split()
    for index, word in enumerate(words):
        if word != name or index == 0 or words[index - 1] not in _NAME_DETERMINERS:
            continue
        if index + 1 == len(words) or words[index + 1] in _NOUN_PHRASE_CLOSERS:
            return True
    return False


def _self_name_is_marked(normalized_query: str, name: str) -> bool:
    """True when the message marks the name rather than merely using the word.

    A bare occurrence of a one-word name is indistinguishable from the
    English word, which is the whole problem #1688 describes. A MARKED
    occurrence is not: the person put something around the token that only
    makes sense if it is a name. A sigil is the obvious form and already
    reaches `explicit_skill_invocation`. Two more do not.

    A noun phrase the name heads -- "the backend for observer lookup", but
    not "a backend engineer". See `_name_heads_a_noun_phrase`.

    A handoff. "use frontend" names the skill to use, the same way "use the
    frontend skill" does; `explicit_skill_invocation` already recognises the
    longer form and the run cue `use`, but only at the head of the message or
    beside a marker noun. It is also how this repo's own `do_not_use_when`
    text hands a request to a sibling. Without this, `frontend` and
    `research` lost their own handoff sentences to their two-word siblings,
    which kept every credit the one-word names gave up.

    A Hangul particle, which attaches to the noun with no space, so
    "loop로 해야해?" asks whether to do it WITH loop and no English sense of
    `loop` takes a Korean particle.

    The particle list is `policy`'s, not a copy: two lists of Korean
    particles in one router would drift the first time one gained an entry.
    What differs is the requirement around them -- marker-scoped invocation
    also needs a run cue, and a naming does not.

    The constructed phrase is folded before comparison. `normalized_phrase`
    applies NFKD, which decomposes a Hangul syllable into its jamo, so a
    composed particle literal never appears in a normalized query and a
    comparison against one silently never matches.
    """
    if phrase_is_spoken(normalized_query, f"use {name}"):
        return True
    if _name_heads_a_noun_phrase(normalized_query, name):
        return True
    if normalized_query.isascii():
        return False
    return any(
        phrase_is_spoken(normalized_query, normalized_phrase(f"{name}{particle}"))
        for particle in KOREAN_NOUN_PARTICLES
    )


def _one_word_self_name(definition: SkillDefinition) -> str:
    """The skill's own name when it is a single word, else "".

    One occurrence of such a name was credited four separate times: the
    `name:` phrase at +5, the identically-spelled trigger phrase at +6, that
    trigger's token at +3, and the same token again from the metadata fold at
    +1. Fifteen points for one word, which clears the high-confidence
    threshold on its own -- so "should I hire a backend engineer" dispatched
    to `backend` at 17 and "interview questions for a senior backend role" at
    15 (#1688).

    Four labels in the evidence list also read as four independent findings
    when they are one, which is what makes the wrong dispatch confident
    rather than merely wrong.

    Held back here rather than in `_WHOLE_PHRASE_ONLY_TRIGGER_TOKENS` because
    that table suppresses a token and this suppresses a duplicate: the word
    still scores, once, as the `name:` match it is, and the invocation forms
    are untouched. `$backend`, a leading `backend`, `use omh backend`, and
    "use the backend skill" all still reach `explicit_skill_invocation` and
    its +12, so a person naming the skill gets a dispatch and a person using
    the English word gets a clarify.

    A multi-word name is left alone. `live-incident-response` matching in
    full is not an everyday phrase that arrived by accident, and its parts
    are held back per skill where they need to be.
    """
    name = normalized_phrase(definition.name)
    return "" if (" " in name or "-" in name) else name


# Triggers that score but are never written into generated skill text
# (`SCORING_ONLY_TRIGGERS` in the interop names): the runtime's short name is
# an external product name the repo does not ship, yet a user who types it
# still means this skill.
_SCORING_ONLY_TRIGGERS = SCORING_ONLY_TRIGGERS
_OPS_REVIEW_KOREAN_PAIR = tuple(normalized_phrase(word) for word in ("리스크", "블로커"))


def _prepare_definition(definition: SkillDefinition) -> _PreparedDefinition:
    triggers = definition.triggers + tuple(
        phrase
        for phrase in (
            *_user_trigger_pack_phrases().get(definition.name, ()),
            *_SCORING_ONLY_TRIGGERS.get(definition.name, ()),
        )
        if phrase not in definition.triggers
    )
    trigger_phrases = tuple(normalized_phrase(trigger) for trigger in triggers)
    phrase_only = phrase_only_triggers(definition)
    metadata_tokens = frozenset(
        _tokens(" ".join((definition.name, definition.description, definition.use_when)))
    ) - _SIBLING_POINTER_METADATA_TOKENS.get(definition.name, frozenset())
    holdback = _trigger_token_holdback_for(definition.name)
    return _PreparedDefinition(
        definition=definition,
        policy=_policy_for(definition),
        trigger_phrases=trigger_phrases,
        command_trigger_phrases=tuple(trigger for trigger in trigger_phrases if trigger in _COMMAND_TRIGGER_PHRASES),
        plain_trigger_phrases=tuple(trigger for trigger in trigger_phrases if trigger and trigger not in _COMMAND_TRIGGER_PHRASES),
        trigger_tokens=frozenset(_tokens(" ".join(trigger for trigger in triggers if trigger not in phrase_only)))
        - holdback,
        name_phrase=normalized_phrase(definition.name),
        description_phrase=normalized_phrase(definition.description),
        use_when_phrase=normalized_phrase(definition.use_when),
        category_phrase=normalized_phrase(definition.category),
        phase_phrase=normalized_phrase(definition.phase),
        metadata_tokens=metadata_tokens,
        one_word_self_name=_one_word_self_name(definition),
        held_back_pack_phrases=_held_back_pack_phrases(definition.name, holdback),
    )


def _score_definition(
    prepared: _PreparedDefinition,
    normalized_query: str,
    query_tokens: set[str],
    original_query: str,
    locale_matches: tuple[str, ...],
    *,
    explicit_skill: str | None,
    domain_signal: DomainRouteSignal | None,
    domain_operator_override: DomainOperatorOverride | None,
    name_credited_skill: str | None = None,
    shielded: bool = False,
    raw_query: str = "",
) -> Recommendation | None:
    definition = prepared.definition
    policy = prepared.policy
    if definition.name == "ai-job-search" and employer_hiring_intent(normalized_query, query_tokens):
        return None
    if explicit_skill != definition.name and _explicit_skill_candidate_is_negated(
        original_query,
        definition.name,
        # "award-bar-score 말고 visual-qa" declines the old name and asks for the new one.
        *(
            name
            for name, target in RETIRED_SKILL_TARGETS.items()
            if target == definition.name and not contains_cue_phrase(original_query, (definition.name,))
        ),
    ):
        return None
    score = 0
    matched: set[str] = set()
    ecosystem_identity_connector_match = definition.name == "external-connector-readiness" and (
        _ecosystem_identity_connector_explicit_match(normalized_query)
    )

    # Some skills belong in the shortlist only when their own precondition
    # holds. That was seven copies of this same conditional, so adding an
    # eighth meant editing the function every skill is scored by. The rules
    # live in `_SKILL_OFFERS_ITSELF` at the foot of this module now: same
    # predicates, same evaluation order, one row per skill.
    offers_itself = _offers_itself_predicate(definition.name, shielded=shielded, raw=raw_query)
    if (
        offers_itself is not None
        and (
            explicit_skill != definition.name
            or (
                definition.name == "context"
                and ("budget" in query_tokens or context_query_is_budget_sense(normalized_query))
            )
        )
        and not offers_itself(normalized_query, query_tokens)
    ):
        return None
    if explicit_skill != definition.name and everyday_sense_phrase_unanchored(definition.name, normalized_query):
        return None
    if explicit_skill != definition.name and definition.name == "skill-eval" and skill_eval_korean_unanchored(
        normalized_query
    ):
        return None
    if explicit_skill != definition.name and definition.name == "bot-template" and bot_template_korean_unanchored(
        normalized_query
    ):
        return None
    if explicit_skill != definition.name and definition.name == "heretic" and heretic_korean_unanchored(
        normalized_query
    ):
        return None

    if definition.name == explicit_skill:
        score += 12
        matched.update(("explicit_invocation", f"name:{definition.name}"))

    # #1688. One occurrence of a one-word name is one piece of evidence, not
    # four. `_one_word_self_name` carries the reason; the three duplicate
    # credits are skipped below and the `name:` match keeps the word's single
    # score. A MARKED occurrence is exempt -- see `_self_name_is_marked`.
    self_name = prepared.one_word_self_name
    if self_name and (
        definition.name == name_credited_skill or _self_name_is_marked(normalized_query, self_name)
    ):
        self_name = ""

    # `spend-gate`'s trigger phrases count only on the request clause it
    # admitted (its `_SKILL_OFFERS_ITSELF` row), and so do its trigger and
    # metadata tokens: `query_tokens` is the clause's from here on, for every
    # later read in this function. "check out this thread about agents that
    # buy it for me automatically" says one of its phrases as a topic, and
    # words after the clause are not the request either. Its name,
    # description, use-when, category and phase phrases still read the whole
    # message, as every skill's do. The clause is tokenized the way every
    # other skill's message is (`_tokens`).
    trigger_text = normalized_query
    if definition.name == "spend-gate":
        trigger_text = _spend_gate_clause(normalized_query)
        query_tokens = _tokens(trigger_text)
    held_back_pack_phrase_scored = False
    for trigger_phrase in prepared.plain_trigger_phrases:
        if trigger_phrase == self_name or trigger_phrase in _WHOLE_REQUEST_TRIGGERS.get(definition.name, ()):
            continue
        if _trigger_phrase_match(trigger_text, trigger_phrase):
            # One held-back pack phrase per skill: see `_held_back_pack_phrases`.
            if trigger_phrase in prepared.held_back_pack_phrases:
                if held_back_pack_phrase_scored:
                    continue
                held_back_pack_phrase_scored = True
            score += 6
            matched.add(f"trigger:{trigger_phrase}")

    for trigger_phrase in prepared.command_trigger_phrases:
        if _command_trigger_match(trigger_text, trigger_phrase):
            score += 6
            matched.add(f"trigger:{trigger_phrase}")

    if _name_phrase_match(normalized_query, prepared.name_phrase):
        score += 5
        matched.add(f"name:{prepared.name_phrase}")

    if _phrase_match(normalized_query, prepared.description_phrase):
        score += 3
        matched.add("description:phrase")

    if _phrase_match(normalized_query, prepared.use_when_phrase):
        score += 3
        matched.add("use_when:phrase")

    for field_name, normalized_value in (("category", prepared.category_phrase), ("phase", prepared.phase_phrase)):
        if _phrase_match(normalized_query, normalized_value):
            score += 2
            matched.add(f"{field_name}:{normalized_value}")

    trigger_token_matches = query_tokens & prepared.trigger_tokens
    if definition.name == "ops-observability-card" and "dashboard" in trigger_token_matches and "slo" not in query_tokens:
        trigger_token_matches.remove("dashboard")
    if definition.name == "codegraph-refresh" and not _codegraph_refresh_token_context(normalized_query, query_tokens):
        trigger_token_matches -= {"index", "refresh", "stale", "갱신"}
    if definition.name == "external-connector-readiness" and not ecosystem_identity_connector_match:
        trigger_token_matches -= _ECOSYSTEM_IDENTITY_CONNECTOR_TRIGGER_NOISE
    # Two mirrored rules decide whose phrase a slop sentence is.
    #
    # Frontend's appearance phrases (`_SLOP_CLEANER_APPEARANCE_PHRASES`) are a
    # restyle only beside a UI surface (`_SLOP_CLEANER_UI_SURFACE_TOKENS`):
    # "this settings page feels like AI slop" is frontend's, "the song lyrics
    # look like ai slop" is not. Without one the phrase earns no phrase
    # credit; the word `slop` is still frontend's own token, so frontend can
    # lead a question but the phrase cannot dispatch it.
    if definition.name == "frontend" and not query_tokens & _SLOP_CLEANER_UI_SURFACE_TOKENS:
        for phrase in _SLOP_CLEANER_APPEARANCE_PHRASES:
            if f"trigger:{phrase}" in matched:
                matched.discard(f"trigger:{phrase}")
                score -= 6
    # The cleaner's `ai slop` is its phrase only beside something it can
    # clean: a path or file name, or a code, docs, or prose target
    # (`_SLOP_CLEANER_TARGET_TOKENS`). Without one -- "clean up the ai slop in
    # my inbox", "... in my photo library" -- it is credited as the single
    # word `slop`, so it names the cleaner in a question but is no longer
    # phrase evidence that can dispatch it.
    if (
        definition.name == "ai-slop-cleaner"
        and "trigger:ai slop" in matched
        and not query_tokens & _SLOP_CLEANER_TARGET_TOKENS
        and not path_mentions(normalized_phrase(original_query))
    ):
        matched.discard("trigger:ai slop")
        matched.add("trigger:slop")
        score -= 3
    # Where both rules let a phrase stand -- a UI surface and a code unit in
    # one sentence ("the layout module looks like ai slop") -- the cleaner
    # earns up to two context words (`_SLOP_CLEANER_CONTEXT_TOKENS`, plus the
    # UI word, which then says which code), so the code unit leads the
    # question instead of frontend's phrase dispatching. The appearance
    # phrase must be said whole: a bare "looks" ("the ai slop looks better
    # now") opens nothing.
    if (
        definition.name == "ai-slop-cleaner"
        and contains_cue_phrase(normalized_query, _SLOP_CLEANER_APPEARANCE_PHRASES)
        and query_tokens & _SLOP_CLEANER_CODE_UNIT_TOKENS
        and query_tokens & _SLOP_CLEANER_UI_SURFACE_TOKENS
    ):
        context = query_tokens & (_SLOP_CLEANER_CONTEXT_TOKENS | _SLOP_CLEANER_UI_SURFACE_TOKENS)
        # Alphabetical, so the two counted words are reproducible; each
        # counted word is also a `trigger:` label, which is what dispatch
        # evidence reads, so the labels themselves are what gets capped.
        trigger_token_matches |= set(sorted(context)[:_SLOP_CLEANER_CONTEXT_CAP])
    # `production` is held back for production-audit (see
    # `_WHOLE_PHRASE_ONLY_TRIGGER_TOKENS`) and credited again only beside a
    # readiness or audit word ("production readiness audit").
    if (
        definition.name == "production-audit"
        and "production" in query_tokens
        and _PRODUCTION_AUDIT_CONTEXT_TOKENS & query_tokens
    ):
        trigger_token_matches.add("production")
    if not matched and not (trigger_token_matches - _GENERIC_TRIGGER_TOKENS):
        trigger_token_matches -= _GENERIC_TRIGGER_TOKENS
    trigger_token_matches.discard(self_name)
    for token in trigger_token_matches:
        score += 3
        matched.add(f"trigger:{token}")

    for token in (query_tokens & prepared.metadata_tokens) - {self_name}:
        score += 1
        matched.add(f"metadata:{token}")

    if domain_signal is not None and definition.name == domain_signal.skill:
        score += 54
        matched.update(f"domain:{cue}" for cue in domain_signal.matched_cues)
    if domain_operator_override is not None and definition.name == domain_operator_override.skill:
        score += 72
        matched.update(f"domain_action:{cue}" for cue in domain_operator_override.matched_cues)

    if definition.name in _SPECIALIST_LANGUAGE_PACK_SKILLS and any(
        not trigger.isascii() and contains_cue_phrase(normalized_query, (trigger,))
        for trigger in prepared.plain_trigger_phrases
    ):
        score += 30
        matched.add("direct:specialist_language_pack_trigger")

    # Only a request `show_reel_request_admitted` reads as leading with
    # producing a show reel: the same lead-anchored predicate as its
    # `_SKILL_OFFERS_ITSELF` row, so a film named inside another request earns
    # nothing here, and every guard above has already run.
    if definition.name == "show-reel" and show_reel_request_admitted(normalized_query):
        score += 30
        matched.add("direct:show_reel_phrase")

    if definition.name == "apple-design" and _apple_design_offers_itself(normalized_query, query_tokens):
        score += 30
        matched.add("direct:apple_design_specialist")
    if definition.name == "adversarial-consensus" and _adversarial_consensus_explicit_match(normalized_query):
        score += 30
        matched.add("direct:adversarial_consensus")
    if definition.name == "llm-app-dev" and _llm_app_dev_explicit_match(normalized_query):
        score += 30
        matched.add("direct:llm_app_dev")
    # `리스크` and `블로커` are held back one by one, so either word alone names
    # nothing; said together, in any order or joiner, they are this review's pair.
    # Each must sit inside one token (`리스크블로커`, `주요리스크와` included): a cue
    # match on the spaceless copy would find `리스크` across `갤러리 스크린샷`.
    if definition.name == "ops-review" and all(
        any(word in token for token in query_tokens) for word in _OPS_REVIEW_KOREAN_PAIR
    ):
        score += 12
        matched.add("direct:ops_review_risks_and_blockers")
    if whole_request_skill(raw_query) == definition.name:
        score += 30
        matched.add("direct:whole_request_trigger")
    if definition.name == "todo-checklist" and (
        _todo_checklist_explicit_match(normalized_query)
        or " ".join(normalized_phrase(raw_query).split()).removesuffix(".") in _STORY_CLOSE_REQUESTS
    ):
        score += 30
        matched.add("direct:todo_checklist")
    if definition.name == "release-cut" and _release_cut_explicit_match(normalized_query):
        score += 30
        matched.add("direct:release_cut")
    if definition.name == "internal-audit" and _internal_audit_explicit_match(normalized_query):
        score += 30
        matched.add("direct:internal_audit")
    if definition.name == "mobile-release" and _mobile_release_explicit_match(normalized_query):
        score += 30
        matched.add("direct:mobile_release")
    if definition.name == "model-finetuning" and _model_finetuning_explicit_match(normalized_query):
        score += 30
        matched.add("direct:model_finetuning")
    if definition.name == "model-compression" and _model_compression_explicit_match(normalized_query, query_tokens):
        score += 30
        matched.add("direct:model_compression")
    if definition.name == "skill-eval" and _skill_eval_explicit_match(normalized_query):
        score += 30
        matched.add("direct:skill_eval")
    if definition.name == "bot-template" and _bot_template_explicit_match(normalized_query):
        score += 30
        matched.add("direct:bot_template")
    if definition.name == "terminal-theme" and _terminal_theme_explicit_match(normalized_query):
        score += 30
        matched.add("direct:terminal_theme")
    if definition.name == "heretic" and _heretic_explicit_match(normalized_query):
        score += 30
        matched.add("direct:heretic")
    if definition.name == "data-pipelines" and _data_pipelines_explicit_match(normalized_query):
        score += 30
        matched.add("direct:data_pipelines")
    if definition.name == "iac-change" and _iac_change_explicit_match(normalized_query):
        score += 30
        matched.add("direct:iac_change")
    if definition.name == "agent-instructions" and _agent_instructions_explicit_match(normalized_query):
        score += 30
        matched.add("direct:agent_instructions")
    if definition.name == "security-event-response" and _security_event_response_explicit_match(normalized_query):
        score += 30
        matched.add("direct:security_event_response")
    if definition.name == "relational-db" and _relational_db_explicit_match(normalized_query):
        score += 30
        matched.add("direct:relational_db")
    if definition.name == "git-workflow" and _git_workflow_explicit_match(normalized_query):
        score += 30
        matched.add("direct:git_workflow")
    if definition.name == "commit-pr-authoring" and _commit_pr_authoring_explicit_match(normalized_query):
        score += 30
        matched.add("direct:commit_pr_authoring")
    if definition.name == "app-debugging" and _app_debugging_explicit_match(normalized_query):
        score += 30
        matched.add("direct:app_debugging")
    if definition.name == "inference-serving" and _inference_serving_explicit_match(
        normalized_query, query_tokens
    ):
        score += 30
        matched.add("direct:inference_serving")
    if definition.name == "refactor-plan" and _refactor_plan_split_match(normalized_query, query_tokens):
        score += 30
        matched.add("direct:refactor_plan_split")
    # "upgrade react from 18 to 19" and "dependabot bumped express 4.18 to 5.0"
    # name no upgrade phrase, and every word they share with this skill is held
    # back, so without this the upgrade guard had nothing to boost.
    if definition.name == "refactor-plan" and dependency_bump_spoken(normalized_query):
        score += 30
        matched.add("direct:dependency_bump")
    if definition.name == "llm-app-dev" and _llm_app_dev_public_board_match(normalized_query):
        score += 30
        matched.add("direct:llm_app_dev_public_board")
    if definition.name == "product-docs" and _omh_docs_offers_itself(normalized_query, query_tokens):
        score += 30
        matched.add("direct:omh_docs_self_knowledge")
    if definition.name == "memory-sync" and _memory_interview_explicit_match(normalized_query):
        score += 30
        matched.add("direct:memory_interview")
    if definition.name == "failure-signal-audit" and _failure_signal_audit_explicit_match(normalized_query):
        score += 34
        matched.add("direct:failure_signal_audit")
    # A review phrase OF a topic is the literature sense; one phrase's worth,
    # so the bare `review` other skills credit no longer leads it.
    if definition.name == "systematic-review" and _systematic_review_names_a_topic(normalized_query):
        score += 6
        matched.add("direct:literature_review_topic")
    if ecosystem_identity_connector_match:
        score += 36
        matched.add("direct:ecosystem_identity_connector")
    if definition.name == "external-connector-readiness" and _public_plugin_connector_readiness_match(normalized_query):
        score += 36
        matched.add("direct:public_plugin_connector_readiness")
    if definition.name == "external-connector-readiness" and _realtime_voice_connector_readiness_match(normalized_query):
        score += 36
        matched.add("direct:realtime_voice_connector_readiness")
    if definition.name == "skill-scout" and _skill_scout_candidate_alias_intent_match(normalized_query):
        score += 36
        matched.add("direct:skill_scout_candidate_alias")
    if definition.name == "source-finder" and _explicit_phrase_match(normalized_query, "source-finder"):
        score += 36
        matched.add("direct:source_finder_alias")
    if definition.name == "accessibility-audit" and _accessibility_audit_explicit_match(normalized_query):
        score += 30
        matched.add("direct:accessibility_audit")
    if definition.name == "build-failure-triage" and _build_failure_triage_explicit_match(normalized_query):
        score += 32
        matched.add("direct:build_failure_triage")
    if definition.name == "verification-gate" and _build_failure_triage_fixed_or_pass_verification_context(
        normalized_query
    ):
        score += 28
        matched.add("direct:fixed_or_pass_verification")
    # A named file counts only beside the skill's own words, held-back ones
    # included: "review the change to infra/main.tf before we apply it" names
    # the file and the work, while "I saved my grocery list as main.tf" names
    # only the file. Paths are stripped from `normalized_query` before scoring,
    # so they are read from the original request (#1716).
    if definition.path_globs and explicit_skill != definition.name:
        glob = matching_path_glob(normalized_phrase(original_query), definition.path_globs)
        if glob and query_tokens & _tokens(" ".join(definition.triggers)):
            score += PATH_GLOB_SCORE
            matched.add(f"path:{glob}")

    if (
        definition.name == "tech-debt-audit"
        and matched & _TECH_DEBT_AUDIT_CLARIFY_ONLY_TRIGGERS
        and not {label for label in matched if not label.startswith("metadata:")}
        - _TECH_DEBT_AUDIT_CLARIFY_ONLY_TRIGGERS
    ):
        score = min(score, _TECH_DEBT_AUDIT_CLARIFY_ONLY_SCORE_CAP)

    if score <= 0:
        return None

    if score > 0:
        matched.update(f"locale:{match}" for match in locale_matches)

    matched_tuple = tuple(sorted(matched))
    return Recommendation(
        skill=definition.name,
        description=definition.description,
        category=definition.category,
        phase=definition.phase,
        hermes_role=definition.hermes_role,
        handoff_policy=definition.handoff_policy,
        reasoning_demand=definition.reasoning_demand,
        score=score,
        confidence=_confidence(score),
        matched=matched_tuple,
        why=_why(matched_tuple),
        next_action=policy.next_action,
        evidence_boundary=policy.evidence_boundary,
        wrapper_guidance=policy.wrapper_guidance,
        suggested_prompt=_suggested_prompt(definition.name, original_query),
    )


# Code, prose, and cleanup words: the nouns are what the cleaner can clean
# (prose too -- its prose lexicon), and the context credit counts any of them.
_SLOP_CLEANER_CONTEXT_TOKENS = frozenset(
    {
        "module", "modules", "function", "functions", "class", "classes", "method", "methods",
        "file", "files", "code", "codebase", "readme", "docs", "docstring", "docstrings",
        "article", "articles", "blog", "copy", "description", "email", "emails", "essay",
        "essays", "letter", "letters", "message", "messages", "poem", "poems", "post", "posts",
        "clean", "dedupe", "deduplicate", "prune", "simplify", "tidy",
    }
)
# What `ai slop` must sit beside to be the cleaner's request: the code, docs,
# and prose nouns above, plus the repository words a cleanup runs on. Left
# out: the verbs, and the prose nouns that name a feed someone reads as often
# as text they wrote -- "delete the ai slop comments on my blog", "clean up
# the ai slop emails in my inbox", "the ai slop posts on my timeline" each
# dispatched the cleaner with them in.
_SLOP_CLEANER_TARGET_TOKENS = (
    _SLOP_CLEANER_CONTEXT_TOKENS
    - {"clean", "dedupe", "deduplicate", "prune", "simplify", "tidy"}
    - {"article", "articles", "blog", "email", "emails", "message", "messages", "post", "posts"}
) | {"repo", "repository", "diff", "branch"}
# What frontend's appearance phrases must sit beside to be a restyle. Where a
# code unit (`_SLOP_CLEANER_CODE_UNIT_TOKENS`) is named too, the UI word only
# says which code ("the layout module", "the layout code") and counts as one
# of the cleaner's context words. `file` is not a code unit, because a UI
# component lives in a file ("the pricing card component file looks like ai
# slop" stays frontend's). The page and screen nouns are the coding-edit
# guard's own `_UI_BUILD_SURFACES`; the rest are the component-level nouns
# frontend requests name, plus `nav` and `onboarding` (a nav menu and an
# onboarding flow dispatched nothing without them). `logo`, `menu`, and
# `flow` are left out: a restaurant menu and a data flow are not UI. `component`,
# `button`, and `navbar` are code objects in policy.py's
# `_CODE_OBJECT_TOKENS`, a code-edit guard; here they are deliberately UI,
# since this set only decides which skill's restyle a slop sentence is.
# Two-letter `ui` is absent: routing tokens are three letters or longer.
_SLOP_CLEANER_UI_SURFACE_TOKENS = _UI_BUILD_SURFACES | frozenset(
    {
        "component", "components", "card", "cards", "section", "sections", "hero", "button", "buttons",
        "navbar", "nav", "layout", "onboarding",
    }
)
# At most this many context words count, so layout code beside a stack of
# code nouns ("the layout code looks like ai slop: the module, the files, the
# classes") cannot buy a dispatch past frontend's phrase: two are enough to
# lead it.
_SLOP_CLEANER_CONTEXT_CAP = 2
_SLOP_CLEANER_CODE_UNIT_TOKENS = frozenset(
    {"module", "modules", "function", "functions", "class", "classes", "method", "methods", "code", "codebase"}
)
# Frontend's appearance phrases (its own triggers), matched whole. Their words
# alone are everyday ("looks better", "looks interesting").
_SLOP_CLEANER_APPEARANCE_PHRASES = ("looks like ai slop", "look like ai slop", "feels like ai slop", "screams ai slop")
_PRODUCTION_AUDIT_CONTEXT_TOKENS = frozenset(
    {"audit", "readiness", "ready", "launch", "preflight", "checklist", "go-live", "rollback"}
)


def _codegraph_refresh_token_context(normalized_query: str, query_tokens: set[str]) -> bool:
    return bool({"codegraph", "codemap", "codemaps", "code", "코드그래프", "코드맵", "코드"} & query_tokens) or _phrase_match(
        normalized_query,
        "code map",
    )


def _external_connector_readiness_recommendation_applies(normalized_query: str, query_tokens: set[str]) -> bool:
    if _public_plugin_connector_readiness_match(normalized_query):
        return True
    if _realtime_voice_connector_readiness_match(normalized_query):
        return True
    if _memory_provider_posture_match(normalized_query):
        return True

    strong_anchor_tokens = {
        "adopt",
        "adoption",
        "api",
        "apis",
        "audio",
        "auth",
        "authentication",
        "authorization",
        "caldav",
        "carddav",
        "chainlink",
        "cli",
        "composio",
        "connector",
        "connectors",
        "credential",
        "credentials",
        "database",
        "fallback",
        "file",
        "files",
        "freshness",
        "graph",
        "live-data",
        "microsoft",
        "multimodal",
        "nextcloud",
        "onequery",
        "plugin",
        "plugins",
        "quota",
        "readiness",
        "ready",
        "screenshot",
        "screenshots",
        "solana",
        "sql",
        "trial",
        "trials",
        "universal",
        "video",
        "webdav",
        "workspace",
        "wxtrain",
        "도입",
        "멀티모달",
        "비디오",
        "스크린샷",
        "오디오",
        "인증",
        "리스크",
        "비용",
        "준비",
        "준비도",
        "캡처",
        "캡쳐",
        "커넥터",
        "쿼터",
        "파일",
        "플러그인",
    }
    if query_tokens & strong_anchor_tokens:
        return True
    return any(
        _phrase_match(normalized_query, phrase)
        for phrase in (
            "auto routing",
            "automatic routing",
            "자동 라우팅",
            "composio universal cli",
            "universal cli connector",
            "universal cli skill adoption",
            "skill connector adoption",
            "connector auth risk",
            "connector cost auth risk",
            "cost aware connector",
            "private crypto transaction",
            "private cryptocurrency connector",
            "crypto transaction plugin",
            "monero gateway",
            "xmr gateway",
            "blockchain gateway",
            "read only sql",
            "live data",
            "peer-to-peer agent messaging",
            "peer to peer agent messaging",
            "websocket identity",
            "agentchat connector",
            "agy cli bridge",
            "agy bridge connector",
            "windy pairing",
            "macos keychain oauth",
            "oracle oci",
            "oracle genai",
            "miniverse bridge",
            "crustocean platform",
            "smart home connector",
        )
    )


def _memory_provider_posture_match(normalized_query: str) -> bool:
    """A memory-provider question, judged as the complete noun phrase.

    `external-connector-readiness` declares `memory_provider_posture/v1` and
    `memory-sync` hands every provider-lifecycle question to it, so this phrase
    is the ownership line the catalog already states. Containment only: a bare
    "memory" is a curation question and a bare "provider" is a model-chain one,
    and neither reaches here.
    """
    return any(
        _explicit_phrase_match(normalized_query, normalized_phrase(phrase))
        for phrase in ("memory provider", "memory providers")
    )


def _realtime_voice_connector_readiness_match(normalized_query: str) -> bool:
    """A realtime voice adoption question, judged as a whole phrase.

    Each phrase names both the voice surface and what is in doubt about it, so
    a bare "voice" or "connector" token never reaches here and a missing-tool
    request still belongs to toolbelt-readiness.
    """
    return any(
        _phrase_match(normalized_query, normalized_phrase(phrase))
        for phrase in REALTIME_VOICE_CONNECTOR_READINESS_PHRASES
    )


def _public_plugin_connector_readiness_match(normalized_query: str) -> bool:
    if _skill_scout_candidate_alias_intent_match(normalized_query):
        return False
    exact_readiness = any(
        _phrase_match(normalized_query, normalized_phrase(phrase))
        for phrase in PUBLIC_PLUGIN_CONNECTOR_READINESS_EXACT_PHRASES
    )
    candidate = any(
        _phrase_match(normalized_query, normalized_phrase(phrase))
        for phrase in PUBLIC_PLUGIN_CONNECTOR_ALIAS_PHRASES
    )
    readiness_context = any(
        _phrase_match(normalized_query, normalized_phrase(phrase))
        for phrase in PUBLIC_PLUGIN_CONNECTOR_READINESS_CONTEXT_PHRASES
    )
    return exact_readiness or (candidate and readiness_context)


def _ecosystem_identity_connector_explicit_match(normalized_query: str) -> bool:
    return any(
        _phrase_match(normalized_query, phrase)
        for phrase in (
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


def _skill_scout_candidate_alias_intent_match(normalized_query: str) -> bool:
    return (
        any(
            _phrase_match(normalized_query, normalized_phrase(phrase))
            for phrase in SKILL_SCOUT_CANDIDATE_ALIAS_PHRASES
        )
        and any(
            _phrase_match(normalized_query, normalized_phrase(phrase))
            for phrase in SKILL_SCOUT_CANDIDATE_INTENT_PHRASES
        )
        and not any(
            _phrase_match(normalized_query, normalized_phrase(phrase))
            for phrase in SKILL_SCOUT_CANDIDATE_BLOCKER_PHRASES
        )
    )


def _physical_device_readiness_recommendation_applies(normalized_query: str, query_tokens: set[str]) -> bool:
    strong_anchor_tokens = {
        "actuate",
        "actuator",
        "actuators",
        "camera",
        "device",
        "devices",
        "emergency",
        "g-code",
        "gcode",
        "gate",
        "gated",
        "greenhouse",
        "hardware",
        "heat",
        "heated",
        "iot",
        "klipper",
        "moonraker",
        "mushroom",
        "nozzle",
        "physical",
        "pi",
        "printer",
        "printers",
        "raspberry",
        "relay",
        "relays",
        "robot",
        "robotics",
        "robots",
        "safety",
        "sensor",
        "sensors",
        "snapmaker",
        "telemetry",
        "vla",
        "가열",
        "로봇",
        "릴레이",
        "물리",
        "센서",
        "안전",
        "장비",
        "카메라",
        "프린터",
    }
    if not query_tokens & strong_anchor_tokens:
        return False
    return any(
        _phrase_match(normalized_query, phrase)
        for phrase in (
            "physical device",
            "device safety",
            "hardware safety",
            "3d printer",
            "printer safety",
            "snapmaker printer safety",
            "snapmaker readiness",
            "moonraker klipper",
            "camera gate",
            "camera gated",
            "camera-gated",
            "heat command",
            "iot relay",
            "sensor relay",
            "robot control",
            "robotics safety",
            "vla robot",
            "mushroom cultivation",
            "raspberry pi relay",
            "physical-device-readiness",
            "물리 장비",
            "하드웨어 안전",
            "프린터 안전",
            "로봇 제어",
            "iot 릴레이",
            "센서 릴레이",
        )
    )


def _prompt_import_readiness_recommendation_applies(normalized_query: str, query_tokens: set[str]) -> bool:
    strong_anchor_tokens = {
        "arguments",
        "claude",
        "cli",
        "codex",
        "collision",
        "collisions",
        "command",
        "commands",
        "frontmatter",
        "gemini",
        "import",
        "importing",
        "imports",
        "interpolation",
        "opencode",
        "prompt",
        "prompts",
        "slash",
        "toml",
        "yaml",
        "가져오기",
        "명령",
        "슬래시",
        "인자",
        "프롬프트",
    }
    if not query_tokens & strong_anchor_tokens:
        return False
    return any(
        _phrase_match(normalized_query, phrase)
        for phrase in (
            "slash prompt",
            "slash prompts",
            "prompt import",
            "prompt imports",
            "prompt folder",
            "prompt directory",
            "cli prompt",
            "cli agent prompt",
            "opencode prompt",
            "claude code prompt",
            "codex prompt",
            "gemini cli prompt",
            "$arguments",
            "{{args}}",
            "$1",
            "$2",
            "argument interpolation",
            "슬래시 프롬프트",
            "프롬프트 가져오기",
            "프롬프트 폴더",
            "프롬프트 디렉터리",
            "프롬프트 인자",
        )
    )


def _fallback_recommendations(definitions: list[SkillDefinition], query: str) -> list[Recommendation]:
    by_name = {definition.name: definition for definition in definitions}
    recommendations = []
    for name in _FALLBACK_SKILLS:
        definition = by_name.get(name)
        if definition is None:
            continue
        recommendations.append(
            Recommendation(
                skill=definition.name,
                description=definition.description,
                category=definition.category,
                phase=definition.phase,
                hermes_role=definition.hermes_role,
                handoff_policy=definition.handoff_policy,
                reasoning_demand=definition.reasoning_demand,
                score=0,
                confidence="low",
                matched=(),
                why=_FALLBACK_WHY,
                next_action=_next_action(definition),
                evidence_boundary=_evidence_boundary(definition),
                wrapper_guidance=_wrapper_guidance(definition),
                suggested_prompt=_suggested_prompt(definition.name, query),
            )
        )
    return recommendations


def _ensure_guardrail_candidates(
    recommendations: list[Recommendation],
    definitions: list[SkillDefinition],
    guards: tuple[RoutingGuardRule, ...],
    query: str,
) -> list[Recommendation]:
    injectable_guards = tuple(
        guard for guard in guards if guard.id in _GUARDRAIL_CANDIDATE_INJECTION_IDS
    )
    if not injectable_guards:
        return recommendations
    by_skill = {recommendation.skill: recommendation for recommendation in recommendations}
    by_definition = {definition.name: definition for definition in definitions}
    expanded = list(recommendations)
    for guard in injectable_guards:
        for skill_name in guard.preferred_skills:
            if skill_name in by_skill:
                continue
            definition = by_definition.get(skill_name)
            if definition is None:
                continue
            recommendation = Recommendation(
                skill=definition.name,
                description=definition.description,
                category=definition.category,
                phase=definition.phase,
                hermes_role=definition.hermes_role,
                handoff_policy=definition.handoff_policy,
                reasoning_demand=definition.reasoning_demand,
                score=0,
                confidence="low",
                matched=(),
                why=_FALLBACK_WHY,
                next_action=_next_action(definition),
                evidence_boundary=_evidence_boundary(definition),
                wrapper_guidance=_wrapper_guidance(definition),
                suggested_prompt=_suggested_prompt(definition.name, query),
            )
            by_skill[skill_name] = recommendation
            expanded.append(recommendation)
    return expanded


def _apply_guardrail_reranking(
    recommendations: list[Recommendation],
    *,
    guards: tuple[RoutingGuardRule, ...],
) -> list[Recommendation]:
    if not guards:
        return recommendations
    reranked = []
    for recommendation in recommendations:
        reranked.append(_apply_guard_rules_to_recommendation(recommendation, guards))
    return reranked


def _has_strong_named_catalog_owner(recommendations: list[Recommendation]) -> bool:
    """Keep generic readiness guards behind a strongly matched named workflow.

    This is catalog evidence, not a product-name keyword branch: every
    routable definition gets the same threshold and exact-name requirement.
    """

    for recommendation in recommendations:
        names = {label.removeprefix("name:") for label in recommendation.matched if label.startswith("name:")}
        triggers = {
            label.removeprefix("trigger:")
            for label in recommendation.matched
            if label.startswith("trigger:")
        }
        if recommendation.score >= 12 and names and triggers - names:
            return True
    return False


def _apply_guard_rules_to_recommendation(
    recommendation: Recommendation,
    guards: tuple[RoutingGuardRule, ...],
) -> Recommendation:
    updated = recommendation
    for guard in guards:
        if updated.skill in guard.preferred_skills:
            score = updated.score + guard.score_boost
            updated = replace(
                updated,
                score=score,
                confidence=_confidence(score),
                matched=tuple(sorted({*updated.matched, guard.matched_label})),
                why=guard.why,
            )
    return updated


def _apply_guardrail_followup_boundaries(
    recommendations: list[Recommendation],
    guards: tuple[RoutingGuardRule, ...],
) -> list[Recommendation]:
    guard_ids = {guard.id for guard in guards}
    if _RISKY_REFACTOR_GUARD_ID not in guard_ids:
        return recommendations

    return [_risky_refactor_followup_boundary(recommendation) for recommendation in recommendations]


def _risky_refactor_followup_boundary(recommendation: Recommendation) -> Recommendation:
    if recommendation.skill not in _RISKY_REFACTOR_FOLLOWUP_ONLY_SKILLS:
        return recommendation

    score = min(recommendation.score, _RISKY_REFACTOR_FOLLOWUP_SCORE_CAP)
    return replace(
        recommendation,
        score=score,
        confidence=_confidence(score),
        matched=tuple(sorted({*recommendation.matched, _RISKY_REFACTOR_FOLLOWUP_MATCHED})),
        why=_RISKY_REFACTOR_FOLLOWUP_WHY,
        wrapper_guidance=_RISKY_REFACTOR_FOLLOWUP_GUIDANCE_PREFIX + recommendation.wrapper_guidance,
    )


def _prioritize_explicit_skill(
    recommendations: list[Recommendation],
    explicit_skill: str | None,
) -> list[Recommendation]:
    if not explicit_skill:
        return recommendations
    selected = next(
        (recommendation for recommendation in recommendations if recommendation.skill == explicit_skill),
        None,
    )
    if selected is None:
        return recommendations
    return [selected, *[recommendation for recommendation in recommendations if recommendation.skill != explicit_skill]]


def _prioritize_guarded_workflow_learning(recommendations: list[Recommendation]) -> list[Recommendation]:
    selected = next(
        (
            recommendation
            for recommendation in recommendations
            if recommendation.skill == "workflow-learning" and "guard:workflow_learning" in recommendation.matched
        ),
        None,
    )
    if selected is None:
        return recommendations
    return [selected, *[recommendation for recommendation in recommendations if recommendation.skill != "workflow-learning"]]


def _tokens(value: str) -> set[str]:
    return routing_tokens(value, stopwords=_STOPWORDS)


def _strip_path_like_fragments(value: str) -> str:
    neutralized: list[str] = []
    for raw_fragment in value.split():
        fragment = raw_fragment.strip("`'\"“”‘’.,;:!?()[]{}")
        if ("/" in fragment or "\\" in fragment) and normalized_phrase(fragment) not in _COMMAND_TRIGGER_PHRASES:
            neutralized.append(" ")
        else:
            neutralized.append(raw_fragment)
    return " ".join(neutralized)


def _command_trigger_match(query: str, value: str) -> bool:
    return bool(_COMMAND_TRIGGER_PATTERNS[value].search(query))


def _phrase_match(query: str, value: str) -> bool:
    return bool(query and value and (query in value or value in query))


def _name_phrase_match(query: str, value: str) -> bool:
    """A catalog name is named, not merely spelled somewhere in the message.

    `_phrase_match` is bidirectional containment, and for a one-word name that
    made `loop` match `CrashLoopBackOff` and `ask` match `asked` at +5 apiece
    (#1688). The reverse arm is dropped here as well: it only fires when the
    whole message is a fragment of the name, which no catalog name has ever
    needed and which cannot be evidence that the person meant that skill.
    """
    return bool(query and value and phrase_is_spoken(query, value))


def _trigger_phrase_match(query: str, value: str) -> bool:
    """A trigger fires when the message contains it, never the reverse.

    `_phrase_match` is bidirectional, which is right for description and
    use_when - a short query legitimately appears inside a long prose field.
    For triggers the reverse arm inverts the contract: it makes the message
    `test` match the triggers `npm test`, `cargo test`, `pytest`, and
    `python -m unittest` at +6 apiece, so one ambiguous word scored 73 and
    routed to `command-operator` at high confidence. A trigger is a phrase the
    user is expected to say; a fragment of one is not evidence they said it.

    Containment alone was still too loose in the other direction. A trigger
    that is one short word matched INSIDE a longer word: the `loop` trigger
    fired on `CrashLoopBackOff` and the `ask` trigger on `asked`, both at +6,
    and both dispatched at high confidence (#1688). `phrase_is_spoken` is the
    containment test with that hole closed; its docstring carries the edge
    rules and why they differ left from right.
    """
    return bool(query and value and phrase_is_spoken(query, value))


def _explicit_phrase_match(query: str, value: str) -> bool:
    return bool(query and value and value in query)


def _adversarial_consensus_explicit_match(normalized_query: str) -> bool:
    return any(
        _explicit_phrase_match(normalized_query, phrase)
        for phrase in _ADVERSARIAL_CONSENSUS_EXPLICIT_PHRASES
    )


# `inference-serving` carries "serve this model" and "serve the model", and a
# Korean pack reaches it through 모델 서빙. The English sentence a person
# actually types puts the model's size between the two words -- "serve a 7B
# model at 50 requests per second" -- so no trigger matched and the skill
# never surfaced at all (#1689). Its intent is two tokens apart, which is
# what a phrase cannot express and a token pair can.
_INFERENCE_SERVING_ACTION_TOKENS = frozenset({"deploy", "host", "hosting", "serve", "serving"})
_INFERENCE_SERVING_SUBJECT_TOKENS = frozenset(
    {"checkpoint", "gguf", "inference", "llm", "model", "vllm"}
)
def _inference_serving_explicit_match(normalized_query: str, query_tokens: set[str]) -> bool:
    """Both halves, and the model has to be what is being served.

    `serve` also takes people as its object. "which model should we use to
    serve our support customers" contains both halves and asks nothing about
    hosting, and a blocker list cannot hold that shape: "serve our customers"
    misses "serve our SUPPORT customers" the same way "serve the model"
    missed "serve a 7B model". What separates the two senses is not which
    words are present but which side of the verb the model sits on, because
    in English the object of `serve` follows it. `serve a 7B model` puts the
    model after; `which model should we use to serve ...` puts it before, and
    there `model` is the subject of a different question.
    """
    if not (_INFERENCE_SERVING_ACTION_TOKENS & query_tokens):
        return False
    if not (_INFERENCE_SERVING_SUBJECT_TOKENS & query_tokens):
        return False
    first_action = min(
        (normalized_query.find(token) for token in _INFERENCE_SERVING_ACTION_TOKENS & query_tokens),
        default=-1,
    )
    last_subject = max(
        (normalized_query.rfind(token) for token in _INFERENCE_SERVING_SUBJECT_TOKENS & query_tokens),
        default=-1,
    )
    return first_action >= 0 and last_subject > first_action


# `refactor-plan` offers itself only when the message carries restructuring
# vocabulary AND planning vocabulary, so the lane was dropped before any
# trigger could score on "this 900 line function needs to be broken up" --
# a decided refactor, described the way people describe one, using neither
# word (#1689). These phrases stand in for the restructuring half, the same
# way the dependency-upgrade phrases already do.
_REFACTOR_PLAN_SPLIT_PHRASES = (
    "break it up",
    "break this up",
    "break them up",
    "broken up",
    "break it apart",
    "break this apart",
    "broken apart",
    "split it up",
    "split this up",
    "split it apart",
    "break into smaller",
    "split into smaller",
)


# Breaking something up is not always code. "the crowd was broken up by
# police" carries the phrase and nothing else, so the split vocabulary needs
# the same both-halves treatment the rest of this predicate already uses:
# the thing being broken up has to be a unit of software.
_REFACTOR_PLAN_UNIT_TOKENS = frozenset(
    {
        "class",
        "code",
        "codebase",
        "component",
        "controller",
        "file",
        "function",
        "handler",
        "method",
        "module",
        "package",
        "repo",
        "repository",
        "service",
        "클래스",
        "모듈",
        "함수",
    }
)


def _refactor_plan_split_match(normalized_query: str, query_tokens: set[str]) -> bool:
    return _contains_any_phrase(normalized_query, _REFACTOR_PLAN_SPLIT_PHRASES) and bool(
        _REFACTOR_PLAN_UNIT_TOKENS & query_tokens
    )


def _contains_any_phrase(normalized_query: str, phrases: tuple[str, ...]) -> bool:
    return any(_explicit_phrase_match(normalized_query, phrase) for phrase in phrases)


def _todo_checklist_explicit_match(normalized_query: str) -> bool:
    return any(_explicit_phrase_match(normalized_query, phrase) for phrase in _TODO_CHECKLIST_EXPLICIT_PHRASES)


def _relational_db_explicit_match(normalized_query: str) -> bool:
    return any(_explicit_phrase_match(normalized_query, phrase) for phrase in _RELATIONAL_DB_EXPLICIT_PHRASES)


def _release_cut_explicit_match(normalized_query: str) -> bool:
    return any(_explicit_phrase_match(normalized_query, phrase) for phrase in _RELEASE_CUT_EXPLICIT_PHRASES)


def _internal_audit_explicit_match(normalized_query: str) -> bool:
    return any(_explicit_phrase_match(normalized_query, phrase) for phrase in _INTERNAL_AUDIT_EXPLICIT_PHRASES)


def _mobile_release_explicit_match(normalized_query: str) -> bool:
    return any(_explicit_phrase_match(normalized_query, phrase) for phrase in _MOBILE_RELEASE_EXPLICIT_PHRASES)


def _model_finetuning_explicit_match(normalized_query: str) -> bool:
    return any(_explicit_phrase_match(normalized_query, phrase) for phrase in _MODEL_FINETUNING_EXPLICIT_PHRASES)


def _model_compression_explicit_match(normalized_query: str, query_tokens: set[str]) -> bool:
    """A phrase that names compressing a model, a distill verb on models named by size, or a Korean anchored phrase.

    The English shared phrases are in the explicit list: the everyday-sense
    check withdrew the skill before this runs when one arrived unanchored.
    """
    if any(phrase_is_spoken(normalized_query, phrase) for phrase in _MODEL_COMPRESSION_EXPLICIT_PHRASES):
        return True
    sized_model = names_a_model_by_parameter_count(normalized_query)
    if sized_model and query_tokens & _MODEL_COMPRESSION_DISTILL_TOKENS:
        return True
    weight_word = sized_model or any(
        phrase_is_spoken(normalized_query, word) for word in _MODEL_COMPRESSION_KOREAN_WEIGHT_WORDS
    )
    for phrase, further in _MODEL_COMPRESSION_KOREAN_ANCHORED.items():
        if not phrase_is_spoken(normalized_query, phrase):
            continue
        if weight_word or any(all(phrase_is_spoken(normalized_query, word) for word in words) for words in further):
            return True
    return False


def _skill_eval_explicit_match(normalized_query: str) -> bool:
    """A phrase that names checking a skill against its hosts, in English or anchored Korean."""
    if any(phrase_is_spoken(normalized_query, phrase) for phrase in _SKILL_EVAL_EXPLICIT_PHRASES):
        return True
    return skill_eval_korean_match(normalized_query)


def _heretic_explicit_match(normalized_query: str) -> bool:
    """A phrase that names a training-free behavior edit of a model, in English or anchored Korean."""
    if any(phrase_is_spoken(normalized_query, phrase) for phrase in _HERETIC_EXPLICIT_PHRASES):
        return True
    return heretic_korean_match(normalized_query)


def _terminal_theme_explicit_match(normalized_query: str) -> bool:
    if any(_explicit_phrase_match(normalized_query, phrase) for phrase in _TERMINAL_THEME_EXPLICIT_PHRASES):
        return True
    # Korean puts the mood between the terminal and the verb, so no fixed phrase holds the wish: "터미널을 ... 느낌으로".
    words = set(normalized_query.split())
    return normalized_phrase("터미널을") in words and bool(words & _TERMINAL_THEME_KOREAN_MOOD_WORDS)


def _bot_template_explicit_match(normalized_query: str) -> bool:
    """A template id named as a template, an anchored "bot template" (the unanchored and code senses returned None
    before scoring), or the Korean phrase beside an anchor."""
    if bot_template_names_the_job(normalized_query):
        return True
    if any(phrase_is_spoken(normalized_query, normalized_phrase(phrase)) for phrase in BOT_TEMPLATE_SHARED_PHRASES):
        return True
    return bot_template_korean_match(normalized_query)


def _data_pipelines_explicit_match(normalized_query: str) -> bool:
    return any(_explicit_phrase_match(normalized_query, phrase) for phrase in _DATA_PIPELINES_EXPLICIT_PHRASES)


def _iac_change_explicit_match(normalized_query: str) -> bool:
    return any(_explicit_phrase_match(normalized_query, phrase) for phrase in _IAC_CHANGE_EXPLICIT_PHRASES)


def _agent_instructions_explicit_match(normalized_query: str) -> bool:
    return any(_explicit_phrase_match(normalized_query, phrase) for phrase in _AGENT_INSTRUCTIONS_EXPLICIT_PHRASES)


def _security_event_response_explicit_match(normalized_query: str) -> bool:
    return any(
        _explicit_phrase_match(normalized_query, phrase) for phrase in _SECURITY_EVENT_RESPONSE_EXPLICIT_PHRASES
    )


def _git_workflow_explicit_match(normalized_query: str) -> bool:
    return any(_explicit_phrase_match(normalized_query, phrase) for phrase in _GIT_WORKFLOW_EXPLICIT_PHRASES)


def _commit_pr_authoring_explicit_match(normalized_query: str) -> bool:
    return any(_explicit_phrase_match(normalized_query, phrase) for phrase in _COMMIT_PR_AUTHORING_EXPLICIT_PHRASES)


def _app_debugging_explicit_match(normalized_query: str) -> bool:
    return any(_explicit_phrase_match(normalized_query, phrase) for phrase in _APP_DEBUGGING_EXPLICIT_PHRASES)


def _llm_app_dev_explicit_match(normalized_query: str) -> bool:
    return any(_explicit_phrase_match(normalized_query, phrase) for phrase in _LLM_APP_DEV_EXPLICIT_PHRASES)


def _llm_app_dev_public_board_match(normalized_query: str) -> bool:
    """A model-powered product publishing to a public board is an LLM build.

    Both halves are required. The destination phrase alone is a concept
    question or somebody else's board; the product term alone is every
    sentence about agents.

    The product term is read off `routing_terms` rather than `routing_tokens`
    because `agent` is a routing stopword, so the token set the scorer already
    holds cannot see the most common way this request is phrased.
    """
    if not any(_explicit_phrase_match(normalized_query, phrase) for phrase in _PUBLIC_BOARD_DESTINATION_PHRASES):
        return False
    return bool(routing_terms(normalized_query) & _PUBLIC_BOARD_PRODUCT_TERMS)


def _memory_interview_explicit_match(normalized_query: str) -> bool:
    # "ask" is the ask skill's home vocabulary (name + bare trigger = 15 for
    # any sentence containing the word), so the memory-interview intent —
    # "<verb> your memories ... and ask me ..." — lost to `ask` on every
    # paraphrase except a literal fixture sentence. Possessive memory
    # vocabulary co-occurring with an asking verb is the interview asking the
    # user about their memories, not an advisor question.
    return _phrase_match(normalized_query, "your memories") and _phrase_match(normalized_query, "ask")


def _failure_signal_audit_explicit_match(normalized_query: str) -> bool:
    return any(_explicit_phrase_match(normalized_query, phrase) for phrase in _FAILURE_SIGNAL_AUDIT_EXPLICIT_PHRASES)



_APPLE_DESIGN_SPECIALIST_PHRASES = tuple(
    normalized_phrase(phrase)
    for phrase in (
        "apple design",
        "apple ui design",
        "apple hig",
        "human interface guidelines",
        "ios design guidelines",
        "macos app design",
        "apple-inspired web",
        "liquid glass review",
        "liquid glass design",
        "apple 3d hero",
        "apple-style 3d",
        "apple product render",
        "apple product visual",
        "apple studio lighting",
        "apple-style landing visual",
        "apple product page",
    )
)
_APPLE_DESIGN_PLATFORM_TOKENS = frozenset({"apple", "human", "ios", "macos", "liquid"})


def _apple_design_offers_itself(normalized_query: str, query_tokens: set[str]) -> bool:
    """Require an explicit Apple design or product-visual phrase, not a product-name or glass token alone."""
    return bool(query_tokens & _APPLE_DESIGN_PLATFORM_TOKENS) and contains_cue_phrase(
        normalized_query, _APPLE_DESIGN_SPECIALIST_PHRASES
    )


def _accessibility_audit_explicit_match(normalized_query: str) -> bool:
    return any(_explicit_phrase_match(normalized_query, phrase) for phrase in _ACCESSIBILITY_AUDIT_EXPLICIT_PHRASES)


def _build_failure_triage_explicit_match(normalized_query: str) -> bool:
    return any(_explicit_phrase_match(normalized_query, phrase) for phrase in _BUILD_FAILURE_TRIAGE_EXPLICIT_PHRASES)


def _build_failure_triage_fixed_or_pass_verification_context(normalized_query: str) -> bool:
    if any(_explicit_phrase_match(normalized_query, phrase) for phrase in _BUILD_FAILURE_TRIAGE_OVERRIDE_PHRASES):
        return False
    has_fixed_or_pass = any(_explicit_phrase_match(normalized_query, phrase) for phrase in _FIXED_OR_PASS_PHRASES)
    has_verify_or_merge = any(
        _explicit_phrase_match(normalized_query, phrase) for phrase in _VERIFY_OR_MERGE_READY_PHRASES
    )
    has_build_or_check_context = any(
        _explicit_phrase_match(normalized_query, phrase) for phrase in _BUILD_OR_CHECK_CONTEXT_PHRASES
    )
    return has_fixed_or_pass and (has_verify_or_merge or has_build_or_check_context)


def _harness_session_inventory_recommendation_applies(normalized_query: str, query_tokens: set[str]) -> bool:
    if any(
        _explicit_phrase_match(normalized_query, normalized_phrase(phrase))
        for phrase in _HARNESS_SESSION_INVENTORY_INTENT_PHRASES
    ):
        return True
    has_inventory_intent = bool(query_tokens & _HARNESS_SESSION_INVENTORY_INTENT_TOKENS)
    has_harness_context = bool(query_tokens & _HARNESS_SESSION_INVENTORY_CONTEXT_TOKENS)
    return has_inventory_intent and has_harness_context


def _confidence(score: int) -> str:
    if score >= 8:
        return "high"
    if score >= 4:
        return "medium"
    return "low"


def _why(matched: tuple[str, ...]) -> str:
    if not matched:
        return _FALLBACK_WHY
    sources = sorted({item.split(":", 1)[0] for item in matched})
    labels = [_match_source_label(source) for source in sources]
    return f"Matched {_human_join(labels)} for this task."


def _humanize_recommendation_reason(reason: str) -> str:
    text = reason.strip()
    guard_prefix = "Matched guard/trigger metadata; "
    if text.startswith(guard_prefix):
        return _capitalize_sentence(text[len(guard_prefix) :])
    if text == "Matched trigger metadata for this task.":
        return "Matched workflow trigger language for this task."
    if text == "Matched metadata metadata for this task.":
        return "Matched catalog keywords for this task."
    return text


def _capitalize_sentence(value: str) -> str:
    text = value.strip()
    if not text:
        return text
    return text[:1].upper() + text[1:]


def _match_source_label(source: str) -> str:
    return {
        "category": "workflow category",
        "description": "catalog description",
        "locale": "deterministic multilingual hint",
        "metadata": "catalog keywords",
        "name": "workflow name",
        "phase": "workflow phase",
        "trigger": "workflow trigger language",
        "use_when": "catalog use-when guidance",
    }.get(source, source.replace("_", " "))


def _human_join(items: list[str]) -> str:
    unique_items = list(dict.fromkeys(item for item in items if item))
    if not unique_items:
        return "catalog signals"
    if len(unique_items) == 1:
        return unique_items[0]
    if len(unique_items) == 2:
        return f"{unique_items[0]} and {unique_items[1]}"
    return f"{', '.join(unique_items[:-1])}, and {unique_items[-1]}"


def _suggested_prompt(skill: str, query: str) -> str:
    return f"Use {skill} for: {query}"


def _policy_for(definition: SkillDefinition) -> RecommendationPolicy:
    return policy_with_source(definition)[0]


def policy_with_source(definition: SkillDefinition) -> tuple[RecommendationPolicy, str]:
    """The effective policy and which table supplied it: skill, category, role, or default."""
    if definition.name in _SKILL_POLICIES:
        return _SKILL_POLICIES[definition.name], "skill"
    if definition.category in _CATEGORY_POLICIES:
        return _CATEGORY_POLICIES[definition.category], "category"
    if definition.hermes_role in _HERMES_ROLE_POLICIES:
        return _HERMES_ROLE_POLICIES[definition.hermes_role], "role"
    return _DEFAULT_POLICY, "default"


def _next_action(definition: SkillDefinition) -> str:
    return _policy_for(definition).next_action


def _evidence_boundary(definition: SkillDefinition) -> str:
    return _policy_for(definition).evidence_boundary


def _wrapper_guidance(definition: SkillDefinition) -> str:
    return _policy_for(definition).wrapper_guidance


def _ops_observability_card_offers_itself(normalized_query: str, query_tokens: set[str]) -> bool:
    return not (
        ops_observability_external_blocked(normalized_query)
        or ops_observability_generic_metrics_blocked(normalized_query, query_tokens)
        or _public_plugin_connector_readiness_match(normalized_query)
        or _skill_scout_candidate_alias_intent_match(normalized_query)
    )


def _build_failure_triage_offers_itself(normalized_query: str, query_tokens: set[str]) -> bool:
    return not _build_failure_triage_fixed_or_pass_verification_context(normalized_query)


def _context_alignment_offers_itself(normalized_query: str, query_tokens: set[str]) -> bool:
    """Keep generic uses of "context" from offering the terminology workflow."""
    return (
        "budget" not in query_tokens
        and "project" in query_tokens
        and bool({"terminology", "terms"} & query_tokens)
        and bool({"align", "alignment", "review"} & query_tokens)
    )


_CODE_DIAGRAM_TOKENS = frozenset(
    {
        "code", "codebase", "repo", "repository", "module", "modules", "package", "packages", "class", "classes",
        # A source tree or one of its folders is code to read the structure from.
        "src", "folder", "folders", "directory", "directories",
        # Infrastructure defined in code is still code to read the structure from.
        "cdk", "terraform",
    }
)
_INFRASTRUCTURE_DIAGRAM_TOKENS = frozenset(
    {"aws", "gcp", "azure", "cloud", "vpc", "subnet", "subnets", "infrastructure", "infra", "kubernetes", "k8s", "svg"}
)
# Query tokens arrive NFKD-folded (`routing_tokens`), which decomposes a Hangul
# syllable into its jamo, so a composed Korean literal is folded the same way
# before it is compared. Written raw, "다이어그램" and "시각화" never equalled or
# prefixed a query token, and no Korean diagram request reached this skill.
# Every Korean word here is a prefix: Korean attaches the particle or ending to
# the word ("다이어그램으로", "시각화해줘", "클라우드의"), so the bare word is
# rarely a token of its own.
_KOREAN_DIAGRAM_PREFIX = normalized_phrase("다이어그램")
_KOREAN_VISUALIZE_PREFIX = normalized_phrase("시각화")
# The English code targets and infrastructure words above, in Korean.
_KOREAN_CODE_DIAGRAM_PREFIXES = tuple(
    normalized_phrase(word) for word in ("코드", "레포", "저장소", "모듈", "패키지", "클래스", "폴더", "디렉터리")
)
_KOREAN_INFRASTRUCTURE_DIAGRAM_PREFIXES = tuple(
    normalized_phrase(word) for word in ("클라우드", "인프라", "쿠버네티스", "서브넷")
)


def _codebase_uml_offers_itself(normalized_query: str, query_tokens: set[str]) -> bool:
    """Keep prose about architecture from offering the diagram workflow.

    The skill's description and metadata carry ordinary planning words
    ("architecture", "codebase", "picture"), so a bare "architecture" scored it
    level with `ralplan` on field matches alone. It offers itself only when the
    message is diagram-shaped: a diagram/UML token, a visualize verb aimed at
    code, or draw/picture aimed at the codebase. Explicit invocation overrides
    this, as `_score_definition` already exempts.
    """
    if {"uml", "plantuml"} & query_tokens:
        return True
    if {"diagram", "diagrams"} & query_tokens or any(token.startswith(_KOREAN_DIAGRAM_PREFIX) for token in query_tokens):
        # Hermes bundles `architecture-diagram`, which draws a system, cloud,
        # or infrastructure architecture the user describes. A diagram of
        # infrastructure with no code to read the structure from is its job.
        infrastructure = bool(_INFRASTRUCTURE_DIAGRAM_TOKENS & query_tokens) or any(
            token.startswith(_KOREAN_INFRASTRUCTURE_DIAGRAM_PREFIXES) for token in query_tokens
        )
        code = bool(_CODE_DIAGRAM_TOKENS & query_tokens) or any(
            token.startswith(_KOREAN_CODE_DIAGRAM_PREFIXES) for token in query_tokens
        )
        return not (infrastructure and not code)
    if any(token.startswith(_KOREAN_VISUALIZE_PREFIX) for token in query_tokens):
        return True
    code_target = bool({"architecture", "code", "codebase", "repo", "repository"} & query_tokens)
    if code_target and {"visualize", "visualise", "visualization", "visualisation"} & query_tokens:
        return True
    return bool({"architecture", "codebase"} & query_tokens) and bool({"draw", "picture"} & query_tokens)
def _frontend_refactor_offers_itself(normalized_query: str, query_tokens: set[str]) -> bool:
    """Keep generic refactor talk from offering the UI refactor workflow.

    "Refactor", "state", and "split" are every coding request's words; the
    skill offers itself only when the message is UI-shaped - a component/hook
    vocabulary token, a UI framework name, or the skill's own name. Explicit
    invocation overrides this, as `_score_definition` already exempts.
    """
    ui_tokens = {
        "component",
        "components",
        "hook",
        "hooks",
        "useeffect",
        "useeffects",
        "usestate",
        "react",
        "vue",
        "svelte",
        "frontend",
        "front-end",
        "ui",
        "props",
        "prop",
        "jsx",
        "tsx",
        "컴포넌트",
        "프론트엔드",
    }
    return bool(ui_tokens & query_tokens)


def _refactor_plan_offers_itself(normalized_query: str, query_tokens: set[str]) -> bool:
    """Keep single-word refactor or plan talk from offering the phase planner.

    The skill offers itself only when the message carries both halves of its
    intent - restructuring vocabulary AND planning vocabulary - or the
    unambiguous "phased". Explicit invocation overrides this, as
    `_score_definition` already exempts.
    """
    restructure = {"refactor", "refactoring", "restructure", "restructuring", "리팩터링", "리팩토링"}
    planning = {"plan", "planning", "phases", "phase", "phased", "rollback", "계획", "단계"}
    if "phased" in query_tokens:
        return True
    # A dependency upgrade is a boundary-changing refactor whose direction was
    # decided upstream, but the sentence asking for one says "upgrade" and never
    # "refactor", so the both-halves rule above excluded the entire lane before
    # any trigger could score. The complete upgrade phrases stand in for the
    # restructuring half; a bare `upgrade` still does not.
    if dependency_upgrade_guard_applies(normalized_query):
        return True
    if _refactor_plan_split_match(normalized_query, query_tokens):
        return True
    return bool(restructure & query_tokens) and bool(planning & query_tokens)


def _jit_learn_offers_itself(normalized_query: str, query_tokens: set[str]) -> bool:
    """Keep a bare "learn" from carrying the just-in-time learning route.

    The catalog triggers tokenize `learn next` and `learn now` down to a bare
    `learn`, which is also `workflow-learning`'s, `paper-learning`'s, and
    `curriculum-design`'s word. `jit-learn` only offers itself when the message
    actually asks what to learn for a live problem: its own guard cues, or an
    explicit invocation, which `_score_definition` already exempts.
    """
    return jit_learn_guard_applies(normalized_query, query_tokens)


def _omh_docs_offers_itself(normalized_query: str, query_tokens: set[str]) -> bool:
    del query_tokens
    if _explicit_skill_candidate_is_negated(normalized_query, "omh-docs", "product-docs"):
        return False
    return is_omh_docs_question(normalized_query)


def _sales_pipeline_review_offers_itself(normalized_query: str, query_tokens: set[str]) -> bool:
    """Require a portfolio-review cue instead of routing on bare sales-pipeline nouns."""
    del query_tokens
    return contains_cue_phrase(
        normalized_query,
        (
            "sales-pipeline-review",
            "sales pipeline review",
            "pipeline review",
            "pipeline health",
            "forecast calibration",
            "sales forecast review",
            "deal review",
            "stale deals",
            "slipped deals",
            "파이프라인 리뷰",
            "영업 예측 보정",
        ),
    )


# `market-research` is admitted only by a request that opens on one of its own
# method phrases: the first sentence, after the courtesy openers
# (`request_lead.COURTESY_OPENERS`), is a verb from this closed list, at most
# one determiner and one modifier, a trigger phrase of the skill, and then
# nothing, a comma or colon, or a word from `_MARKET_RESEARCH_FOLLOWERS`. A
# method named as the topic, input or material of another request ("send the
# market sizing slide", "explain tam sam som", "should we kill it? our market
# sizing ...", "write a post about why startups should perform ...") is not one.
# Neither is a question that opens on a listed verb ("do market sizing and tam
# mean the same thing?", "estimate tam sam som? no, I just want ..."): a message
# carrying a "?" is admitted only when its courtesy opener asks the agent ("can
# you do market sizing for dental clinics?") and the "?" ends the message;
# "hey," or "please," before a question leaves it a question, and "can you
# estimate tam sam som? never mind, ..." takes the request back. "by" and "with" are not
# followers: "run the market sizing by legal" and "compare competitive pricing
# analysis with value-based pricing" name the method as an object. The word
# after a follower may not open supplied material, the person's own private
# thing, or a question clause (`_MARKET_RESEARCH_NOT_A_MARKET`): "on this pull
# request diff", "for my lemonade stand homework", "of how many pizzas".
_MARKET_RESEARCH_LEAD_VERBS = frozenset(
    {"analyse", "analyze", "build", "calculate", "compare", "conduct", "create", "do", "estimate", "perform", "prepare", "research", "run"}
)
_MARKET_RESEARCH_DETERMINERS = frozenset({"a", "an", "the", "our", "my"})
_MARKET_RESEARCH_MODIFIERS = frozenset({"bottom-up", "detailed", "full", "new", "quick", "rough", "top-down"})
_MARKET_RESEARCH_FOLLOWERS = frozenset(
    {"across", "and", "between", "covering", "for", "from", "in", "of", "on", "using", "versus", "vs", "within"}
)
_MARKET_RESEARCH_NOT_A_MARKET = frozenset({"how", "my", "that", "these", "this", "those", "what", "which"})
_MARKET_RESEARCH_WORD = re.compile(r"[^\W_]+(?:-[^\W_]+)*|[,:]")


@lru_cache(maxsize=1)
def _market_research_method_phrases() -> tuple[tuple[str, ...], ...]:
    definition = next(item for item in builtin_definitions() if item.name == "market-research")
    phrases = {tuple(_MARKET_RESEARCH_WORD.findall(normalized_phrase(trigger))) for trigger in definition.triggers}
    return tuple(sorted(phrases, key=len, reverse=True))


# A Korean request puts its verb last, so the lead rule below cannot read one. It
# is admitted when the method phrase sits right before the requested verb, as whole
# words: "치과 시장 규모 추정해줘" and "경쟁사 분석해줘" ask for the method. "시장 규모
# 뜻 정리해줘" tidies a word, "광장시장 규모 계산해줘" is a place, and "시장 규모
# 슬라이드 보내줘" has another verb. A verb outside the closed list stays out.
_MARKET_RESEARCH_KOREAN_METHODS = (("시장", "규모"), ("시장규모",), ("경쟁사", "분석"), ("경쟁사분석",))
_MARKET_RESEARCH_KOREAN_VERBS = frozenset({"정리", "분석", "조사", "추정", "계산", "산정"})


def _market_research_korean_request(message: str) -> bool:
    request = korean_request(message)
    if request is None:
        return False
    before = tuple(
        without_particle(word) for word in request.words[: request.predicate_index] if word not in SOFTENERS
    )
    said = (*before, request.predicate)
    return any(
        said[-len(method) :] == method or (request.predicate in _MARKET_RESEARCH_KOREAN_VERBS and before[-len(method) :] == method)
        for method in _MARKET_RESEARCH_KOREAN_METHODS
    )


def _market_research_offers_itself(normalized_query: str, query_tokens: set[str]) -> bool:
    """Admit only a request that leads with a market method, not a method named in passing."""
    del query_tokens
    message = normalized_query.strip()
    if _market_research_korean_request(message):
        return True
    request = after_courtesy(message)
    opener = message[: len(message) - len(request)]
    if "?" in message and ("you" not in _MARKET_RESEARCH_WORD.findall(opener) or "?" in message.rstrip("?")):
        return False
    sentence = re.split(r"[.!?;](?:\s|$)", request, maxsplit=1)[0]
    words = _MARKET_RESEARCH_WORD.findall(sentence)
    if not words or words[0] not in _MARKET_RESEARCH_LEAD_VERBS:
        return False
    index = 1
    if index < len(words) and words[index] in _MARKET_RESEARCH_DETERMINERS:
        index += 1
    if index < len(words) and words[index] in _MARKET_RESEARCH_MODIFIERS:
        index += 1
    for phrase in _market_research_method_phrases():
        if tuple(words[index:index + len(phrase)]) == phrase:
            rest = words[index + len(phrase):]
            if not rest or rest[0] in {",", ":"}:
                return True
            return rest[0] in _MARKET_RESEARCH_FOLLOWERS and (len(rest) == 1 or rest[1] not in _MARKET_RESEARCH_NOT_A_MARKET)
    return False


# `repro-audit` compares a HellaSwag record the person holds with what a paper
# reported. Its phrases name the benchmark only, so they count on one request
# shape alone, and the whole request must be that shape: one sentence that
# leads with a comparison verb, names the person's own record, goes straight
# from the record to a comparison relation and the paper or reported target,
# and ends in a closed tail of what is compared ("my HellaSwag log against the
# paper's reported few-shot setting"). Every position is an allow list, so a
# trailing clause ("... and rescore it", "... with the paper's first author"),
# a second sentence, or anything outside the record slot refuses; the
# sentence then routes as it did before the skill. Asking for new numbers
# cannot fit the shape today, since no position admits a verb; the execution
# check below is the second, independent guard, so a later widening of any
# slot still refuses a run, re-run, retrain, fine-tune, benchmark or "again".
_REPRO_AUDIT_WORD = re.compile(r"[^\W_]+(?:['-][^\W_]+)*")
_REPRO_AUDIT_LEAD_VERBS = frozenset({"compare", "check", "audit", "verify", "reconcile", "diff"})
_REPRO_AUDIT_LEAD_FILLERS = frozenset({"whether", "if"})
_REPRO_AUDIT_OWNERS = frozenset({"my", "our", "this", "these"})
_REPRO_AUDIT_OWNER_MODIFIERS = frozenset({"own", "local", "latest", "lm-eval", "lm-evaluation-harness", "harness"})
_REPRO_AUDIT_RECORD_WORDS = frozenset(
    {"log", "logs", "result", "results", "score", "scores", "number", "numbers", "accuracy",
     "acc", "norm", "acc-norm", "output", "outputs", "json", "file"}
)
_REPRO_AUDIT_RELATIONS = frozenset(
    {"against", "with", "to", "vs", "versus", "match", "matches", "differ", "differs", "from"}
)
_REPRO_AUDIT_RELATION_FILLERS = frozenset({"the", "a", "what", "its", "their"})
_REPRO_AUDIT_TARGETS = frozenset({"paper", "paper's", "papers", "reported", "published"})
_REPRO_AUDIT_TAIL = frozenset(
    {"reported", "conditions", "condition", "settings", "setting", "setup", "numbers", "number", "score",
     "scores", "results", "result", "table", "few-shot", "count", "acc", "norm", "acc-norm", "metric"}
)
_REPRO_AUDIT_EXECUTION = re.compile(
    r"(?:re-?)?(?:run|runs|running|ran|execut(?:e|es|ed|ing)|evaluat(?:e|es|ed|ing)|train|trains|trained|training"
    r"|generat(?:e|es|ed|ing)|comput(?:e|es|ed|ing)|download(?:s|ed|ing)?|benchmark(?:s|ed|ing)?)"
    r"|fine-?tun(?:e|es|ed|ing)|produc(?:e|es|ed|ing)|re-?do(?:es|ing|ne)?|again"
)


def _repro_audit_offers_itself(normalized_query: str, query_tokens: set[str]) -> bool:
    """Admit a request that is exactly one comparison of the person's HellaSwag record with a paper."""
    del query_tokens
    request = after_courtesy(normalized_query.strip()).rstrip("?.! ")
    if re.search(r"[.!?;,:](?:\s|$)", request):
        return False
    words = _REPRO_AUDIT_WORD.findall(request)

    def skip(index: int, allowed: frozenset[str], limit: int = len(words)) -> int:
        end = index
        while end < len(words) and end - index < limit and words[end] in allowed:
            end += 1
        return end

    if not words or words[0] not in _REPRO_AUDIT_LEAD_VERBS:
        return False
    index = skip(1, _REPRO_AUDIT_LEAD_FILLERS, 1)
    if index == len(words) or words[index] not in _REPRO_AUDIT_OWNERS:
        return False
    index = skip(index + 1, _REPRO_AUDIT_OWNER_MODIFIERS)
    if index == len(words) or words[index] != "hellaswag":
        return False
    index = skip(index + 1, _REPRO_AUDIT_RECORD_WORDS)
    if index == len(words) or words[index] not in _REPRO_AUDIT_RELATIONS:
        return False
    index = skip(index + 1, _REPRO_AUDIT_RELATION_FILLERS, 2)
    if index == len(words) or words[index] not in _REPRO_AUDIT_TARGETS:
        return False
    if skip(index + 1, _REPRO_AUDIT_TAIL) != len(words):
        return False
    return not any(_REPRO_AUDIT_EXECUTION.fullmatch(word) for word in words)


# `systematic-review` reads what its review phrase is a review OF. A literature
# review names a topic: "a systematic review of statin trials", "a scoping
# review of telehealth in rural clinics". A software review names something
# the person owns or points at: "a systematic review of our error handling",
# "a rapid review of the auth module". A topic carries no owner, pointer or
# software word anywhere in its clause ("security risks in our app" is the
# person's own app). A topic earns the skill one phrase's worth more, so the
# bare `review` code-review credits no longer outranks the whole phrase; a
# pointed-at software object withdraws the skill from the shortlist. A
# literature word anywhere ("the migration literature") keeps the skill.
_SYSTEMATIC_REVIEW_PHRASE = re.compile(r"\b(?:systematic(?: literature)?|scoping|rapid) review\b")
_SYSTEMATIC_REVIEW_WORD = re.compile(r"[^\W_]+(?:-[^\W_]+)*")
_SYSTEMATIC_REVIEW_TOPIC_LINKS = frozenset({"of", "on", "about"})
_SYSTEMATIC_REVIEW_OWNED_OBJECT = frozenset({"the", "this", "that", "these", "those", "our", "my", "your", "their", "its", "all"})
_SYSTEMATIC_REVIEW_SOFTWARE_WORDS = frozenset(
    {
        "code", "codebase", "repo", "repository", "pr", "prs", "diff", "branch", "commit", "commits", "module", "modules",
        "microservice", "microservices", "api", "apis", "endpoint", "endpoints", "function", "functions", "migration",
        "migrations", "schema", "auth", "handling", "bug", "bugs", "app", "apps", "service", "services", "stack",
        "logging", "logs", "tests", "testing", "deployment", "deployments", "infrastructure", "database", "databases",
        "frontend", "backend", "dependencies", "configuration", "monitoring", "observability", "exceptions", "errors",
        "error",
    }
)
_SYSTEMATIC_REVIEW_LITERATURE_WORDS = frozenset(
    {"literature", "studies", "study", "trials", "trial", "papers", "articles", "abstracts", "records", "evidence"}
)


def _systematic_review_objects(normalized_query: str) -> list[list[str]]:
    """The words after each `of`/`on`/`about` that follows a review phrase."""
    objects: list[list[str]] = []
    for match in _SYSTEMATIC_REVIEW_PHRASE.finditer(normalized_query):
        rest = _SYSTEMATIC_REVIEW_WORD.findall(re.split(r"[.!?;](?:\s|$)", normalized_query[match.end():], maxsplit=1)[0])
        if len(rest) >= 2 and rest[0] in _SYSTEMATIC_REVIEW_TOPIC_LINKS:
            objects.append(rest[1:])
    return objects


def _systematic_review_offers_itself(normalized_query: str, query_tokens: set[str]) -> bool:
    """Withdraw from a review of a pointed-at software object."""
    del query_tokens
    if _SYSTEMATIC_REVIEW_LITERATURE_WORDS & set(_SYSTEMATIC_REVIEW_WORD.findall(normalized_query)):
        return True
    return not any(
        words[0] in _SYSTEMATIC_REVIEW_OWNED_OBJECT and _SYSTEMATIC_REVIEW_SOFTWARE_WORDS & set(words)
        for words in _systematic_review_objects(normalized_query)
    )


def _systematic_review_names_a_topic(normalized_query: str) -> bool:
    """A review phrase followed by a topic: nothing owned, pointed at or software in its clause."""
    return any(
        words[0] not in _SYSTEMATIC_REVIEW_OWNED_OBJECT
        and not (_SYSTEMATIC_REVIEW_SOFTWARE_WORDS | _SYSTEMATIC_REVIEW_OWNED_OBJECT - {"the", "all"}) & set(words)
        for words in _systematic_review_objects(normalized_query)
    )


@lru_cache(maxsize=1)
def _spend_gate_trigger_phrases() -> tuple[str, ...]:
    definition = next(item for item in builtin_definitions() if item.name == "spend-gate")
    return tuple(normalized_phrase(trigger) for trigger in definition.triggers)


def _spend_gate_clause(normalized_query: str) -> str:
    # A Korean clause comes back composed (`korean_request`); folding it again
    # puts it in the fold the trigger phrases are matched in, and leaves an
    # English clause, already folded, as it was.
    return normalized_phrase(spend_request_clause(normalized_query, _spend_gate_trigger_phrases()))


# Skills that withdraw from the shortlist unless their own precondition holds,
# checked in `_score_definition`. An explicit invocation always overrides this:
# naming a skill outright is the user overruling its self-assessment.
#
# This is a table because it was a table already - seven hand-written copies of
# one conditional inside the function that scores every skill, which is where
# `docs/ADDING-A-SKILL.md` did not think to send anyone. Two entries are phrased
# as blockers upstream and keep that phrasing in the wrappers above rather than
# being rewritten, so the predicates here are the same ones as before.
_SKILL_OFFERS_ITSELF: dict[str, Callable[[str, set[str]], bool]] = {
    # `show-reel`: a request that leads with producing one
    # (`show_reel_cues.show_reel_request_admitted`). It stands down no guard:
    # a film named inside another request stays that request's.
    "show-reel": lambda normalized_query, query_tokens: show_reel_request_admitted(normalized_query),
    # `bot-template`: only a spoken template phrase (a template id named as a
    # template, an anchored "bot template", or the anchored Korean phrase), so
    # "template" or "bot" alone in "create a prompt template" or "jinja 템플릿
    # 수정해줘" never makes it the clarify candidate.
    "bot-template": lambda normalized_query, query_tokens: _bot_template_explicit_match(normalized_query),
    # Changing how a page looks is not operating a browser on it, even when
    # the page is named by a browser phrase ("login page").
    "browser-operator": lambda normalized_query, query_tokens: not appearance_edit_request(query_tokens),
    "apple-design": _apple_design_offers_itself,
    "codebase-uml": _codebase_uml_offers_itself,
    "context": _context_alignment_offers_itself,
    "product-docs": _omh_docs_offers_itself,
    "refactor-plan": _refactor_plan_offers_itself,
    "frontend-refactor": _frontend_refactor_offers_itself,
    "jit-learn": _jit_learn_offers_itself,
    "ops-observability-card": _ops_observability_card_offers_itself,
    "harness-session-inventory": _harness_session_inventory_recommendation_applies,
    "build-failure-triage": _build_failure_triage_offers_itself,
    "media-input-operator": media_input_operator_guard_applies,
    "external-connector-readiness": _external_connector_readiness_recommendation_applies,
    "prompt-import-readiness": _prompt_import_readiness_recommendation_applies,
    "physical-device-readiness": _physical_device_readiness_recommendation_applies,
    "sales-pipeline-review": _sales_pipeline_review_offers_itself,
    # An LLM wiki is the pattern Hermes' bundled `llm-wiki` skill builds.
    "wiki": lambda normalized_query, query_tokens: not llm_wiki_request(normalized_query),
    # The two safety gates read one admission rule each from the plugin
    # bundle, which the awareness route hint and its markers read too, so the
    # router and the hint admit the same requests. Neither has a boost, and
    # nothing here stands down another skill's guard: a request another skill
    # holds stays with that skill.
    #
    # `data-share-review`: a sentence that leads with redact, pseudonymize,
    # anonymize or de-identify on a file leaving the team (`data_share_cues`).
    "data-share-review": lambda normalized_query, query_tokens: data_share_request_admitted(normalized_query),
    # `spend-gate`: deliberately conservative. The gate competes only in
    # ordinary scoring, through phrases held to whole-phrase matches, on the
    # request clause `spend_request_clause` returns (`spend_signals`): a
    # message marked as a request outside the gate's own phrase ("please",
    # "can you", an address to Hermes, an amount, naming the gate as a
    # command, ...), whose clause opens with a spend addressed to the agent,
    # where every one of the gate's phrases is followed only by what may
    # follow a request, and where a cap or wallet phrase has a word of paying
    # beside it. Every other sentence -- an unmarked imperative, a phrase used
    # as a topic, a subject, a label, a later clause -- routes as before this
    # skill existed. One path skips scoring: a loop on a timer whose prompt
    # the clause rule admits, which counts as marked by the loop, is
    # dispatched to the gate by the chat router before scoring
    # (`SPENDING_LOOP_REASON` in `chat.py`), unmarked imperative or not.
    "spend-gate": lambda normalized_query, query_tokens: bool(_spend_gate_clause(normalized_query)),
    # `market-research`: a request that leads with one of its method phrases
    # (`_market_research_offers_itself`). Like the two gates above it has no
    # boost and stands down no guard.
    "market-research": _market_research_offers_itself,
    # `repro-audit`: the whole request is one comparison of the person's own
    # HellaSwag record with a paper's report, every word from an allow list
    # (`_repro_audit_offers_itself`). No boost, no stand-down.
    "repro-audit": _repro_audit_offers_itself,
    # `systematic-review`: not a review of a pointed-at software object
    # (`_systematic_review_offers_itself`). No stand-down.
    "systematic-review": _systematic_review_offers_itself,
}
# A skill whose admission reads where the data goes reads a stricter predicate
# when the masker removed quoted, code, link or relayed text from the message
# (`RoutingQuery.shielded`): what that text named is unread ('send it to the
# "acme" data team' reaches the predicate as "send it to the data team"). The
# hint takes the same report from its own masking
# (`awareness._rule_suppressed_by_context`).
_SHIELDED_OFFERS_ITSELF: dict[str, Callable[[str, set[str]], bool]] = {
    "data-share-review": lambda normalized_query, query_tokens: data_share_request_admitted(normalized_query, shielded=True),
    # `repro-audit` admits a whole request only when every word is in its
    # shape; a masked quote, code span or link is words the predicate cannot
    # read, such as a trailing "then rerun it". It never admits a shielded
    # message, at the cost of a quoted paper title or an arXiv link (#2324).
    "repro-audit": lambda normalized_query, query_tokens: False,
    # A closed show-reel form must be the whole message; masked text after it
    # may be the fault it shows (`show_reel_cues`).
    "show-reel": lambda normalized_query, query_tokens: show_reel_request_admitted(normalized_query, shielded=True),
}


# A skill whose admission must also hold on the message as the user sent it.
# Every stage between the raw text and `normalized_query` removes something
# (masking, status-line scrubbing, path stripping, reply pointers), and only
# the first reports it as `shielded`; a closed show-reel form is checked on
# the raw text too, so no stage can hide the fault a clip would show.
_RAW_TEXT_OFFERS_ITSELF: dict[str, Callable[[str, str, bool], bool]] = {
    "show-reel": lambda normalized_query, raw, shielded: show_reel_request_admitted(
        normalized_query, shielded=shielded, raw=raw
    ),
}


def _offers_itself_predicate(skill: str, *, shielded: bool, raw: str = "") -> Callable[[str, set[str]], bool] | None:
    """The offers-itself predicate for `skill`, the stricter one when the masker removed text from the message.

    `raw`: the message as sent, for a skill in `_RAW_TEXT_OFFERS_ITSELF`.
    """
    raw_reader = _RAW_TEXT_OFFERS_ITSELF.get(skill) if raw else None
    if raw_reader is not None:
        return lambda normalized_query, query_tokens: raw_reader(normalized_query, raw, shielded)
    return (shielded and _SHIELDED_OFFERS_ITSELF.get(skill)) or _SKILL_OFFERS_ITSELF.get(skill)
