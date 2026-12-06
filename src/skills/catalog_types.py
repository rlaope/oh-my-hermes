"""Types, defaults, and naming rules every catalog table is built from.

Split out of `catalog.py` so a reader meets the contract before the data. Nothing
here knows which skills exist; it defines what a skill *is* - the dataclasses, the
role and checklist defaults `SkillDefinition.__post_init__` fills in, the
`omh-`/`ulw-` display rule (kept in `omh.catalogs.skill_display_names` and
re-exported here), and the coding-intent vocabulary.

The data tables live in `catalog_definitions`, `catalog_feature_surfaces`, and
`catalog_harnesses`; `catalog.py` assembles them and owns the public accessors.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from ..catalogs.skill_display_names import (
    OMH_SKILL_DISPLAY_NAME_OVERRIDES as OMH_SKILL_DISPLAY_NAME_OVERRIDES,
    OMH_SKILL_NAME_PREFIX as OMH_SKILL_NAME_PREFIX,
    ULW_ENGINE_SKILL_NAMES as ULW_ENGINE_SKILL_NAMES,
    ULW_SKILL_NAME_PREFIX as ULW_SKILL_NAME_PREFIX,
    omh_skill_display_name as omh_skill_display_name,
)
from ..workflows.operations_contracts import ArtifactContractRef, artifact_contracts_for_workflow


OMH_DESCRIPTION_PREFIX = "[omh] "


# Shared retained-specialist evidence boundary. Catalog definition modules and
# canonical specialist data import this here so catalog registration cannot
# introduce a dependency cycle.
SPECIALIST_DOMAIN_HANDOFF_BOUNDARY = (
    "Keep domain framing, clarification, source/evidence synthesis, draft outputs, and next-work routing in Hermes. "
    "A prepared brief, review, reply, or plan is not an external action, approval, filing, send, publish, data mutation, "
    "implementation, review, CI, or merge claim. Prepare a connector, file, coding, or human-review handoff only when "
    "the user explicitly accepts that next step; report it only from observed evidence."
)

def omh_description(description: str) -> str:
    text = description.strip()
    if text.lower().startswith(OMH_DESCRIPTION_PREFIX):
        return text
    return f"{OMH_DESCRIPTION_PREFIX}{text}"


def skill_view_call(installed_path: str) -> str:
    """The `skill_view` call that loads `<label>/<path>` from an installed skill.

    `skill_view` takes a skill name and a path inside that skill, so a body
    that points at another skill's reference writes the call the model can
    issue as written rather than a bare `<label>/references/...` path.
    """
    skill, _, path = installed_path.partition("/")
    return f"skill_view(name='{skill}', file_path='{path}')"


def historical_skill_display_names(name: str) -> tuple[str, ...]:
    """Return display labels earlier releases rendered for this canonical name.

    Two label eras shipped before the current one: `omh-<name>` for every
    skill, then `ulw-<name>` for the workflow engines before their labels were
    shortened (`ulw-ultrawork` → `ulw-work`). Stale agents, memories, and docs
    still echo those forms, so routing accepts them as aliases of the current
    label instead of letting them silently miss. Current labels always win a
    collision; a rename here is deliberately additive.
    """
    text = name.strip()
    current = omh_skill_display_name(text)
    candidates = [f"{OMH_SKILL_NAME_PREFIX}{text}"]
    if text in ULW_ENGINE_SKILL_NAMES:
        candidates.append(f"{ULW_SKILL_NAME_PREFIX}{text}")
    return tuple(candidate for candidate in candidates if candidate != current)


_ROLE_BY_CATEGORY = {
    "accessibility": "guide",
    "agent-coordination": "tracker",
    "clarification": "planner",
    "deliverables": "operator",
    "delivery": "operator",
    "execution": "handoff-guide",
    "executor-readiness": "handoff-guide",
    "gateway": "guide",
    "github-ops": "operator",
    "goal-loop": "planner",
    "knowledge": "memory-keeper",
    "leadership": "operator",
    "maintenance": "handoff-guide",
    "materials": "operator",
    "meeting": "operator",
    "memory": "memory-keeper",
    "monitoring": "operator",
    "observability": "tracker",
    "operations": "operator",
    "operator": "tracker",
    "optimization": "tracker",
    "planning": "planner",
    "process": "handoff-guide",
    "reliability": "operator",
    "reporting": "operator",
    "research": "researcher",
    "review": "reviewer",
    "router": "guide",
    "strategy": "operator",
    "tools": "tracker",
    "triage": "operator",
    "verification": "reviewer",
}

REASONING_DEMAND_VALUES = ("light", "standard", "heavy")

# Per-skill demand stays executor-neutral. Empty catalog entries inherit their
# category's conservative default so only genuine cross-category outliers need
# to declare a value.
_REASONING_DEMAND_BY_CATEGORY = {
    "accessibility": "light",
    "clarification": "light",
    "executor-readiness": "light",
    "gateway": "light",
    "hermes-setup": "light",
    "knowledge": "light",
    "meeting": "light",
    "memory": "light",
    "monitoring": "light",
    "operations": "light",
    "operator": "light",
    "router": "light",
    "deliverables": "standard",
    "materials": "standard",
    "observability": "standard",
    "planning": "standard",
    "reporting": "standard",
    "reliability": "standard",
    "research": "standard",
    "review": "standard",
    "strategy": "standard",
    "triage": "standard",
    "verification": "standard",
    "delivery": "heavy",
    "execution": "heavy",
    "goal-loop": "heavy",
    "leadership": "heavy",
    "maintenance": "heavy",
    "optimization": "heavy",
    "process": "heavy",
}


_ROLE_ALIASES = {
    "coding-handoff": "handoff-guide",
    "codex-handoff-guidance": "handoff-guide",
    "hybrid-guidance": "guide",
    "hybrid-measurement": "tracker",
    "hybrid-review": "reviewer",
    "hybrid-verification": "reviewer",
    "planning-lead": "planner",
    "research-lead": "researcher",
    "retained-cognition": "",
    "retained-knowledge": "memory-keeper",
    "retained-operator": "",
    "review-gate": "reviewer",
    "retained-router": "guide",
    "runtime-handoff-guidance": "handoff-guide",
}


def canonical_hermes_role(name: str, category: str, requested: str) -> str:
    """Return the user-facing OMH responsibility role for a skill."""
    if requested in _ROLE_ALIASES and _ROLE_ALIASES[requested]:
        return _ROLE_ALIASES[requested]
    if category in _ROLE_BY_CATEGORY:
        return _ROLE_BY_CATEGORY[category]
    if requested in _ROLE_ALIASES:
        return "guide"
    return requested or "guide"


_GENERAL_FINAL_CHECKLIST = (
    "Confirm the workflow target, evidence boundary, and stop condition are named.",
    "Report which outputs are prepared, observed, blocked, or missing.",
    "Name the smallest next verification or handoff instead of claiming completion from narration.",
)

_GENERAL_RECOVERY_NOTES = (
    "If required context is missing, ask one blocking question or route back to the narrower workflow.",
    "If runtime or wrapper evidence is unavailable, keep the status as not_observed and expose the next observable action.",
)

_HANDOFF_FINAL_CHECKLIST = (
    "The selected coding or runtime owner is named before any implementation claim.",
    "Prepared handoff, dispatch, execution, verification, review, CI, and merge states are separated.",
    "The final status cites observed runtime evidence or keeps the work prepared_not_observed.",
)

_HERMES_CODING_HARNESS_FINAL_CHECKLIST = (
    "When Hermes is the selected coding owner, use `hermes_coding_harness/v1` to keep builder, verifier, reviewer, docs, and PR lanes separate.",
    "Report the current harness stage, owner, next action, and missing evidence without claiming PR creation, review, CI, merge-readiness, or merge until matching runtime observations exist.",
)

# maestro cannot reuse the generic Hermes-owner harness line above: its own
# safety rule ("Never route a Hermes-owned lane through this engine") and its
# facade's HermesNativeSelectionError mean the engine structurally cannot have
# Hermes as the selected owner, so `hermes_coding_harness/v1` guidance never
# applies here. This is the one honest replacement line for maestro's own
# `final_checklist` override -- see its `SkillDefinition` in
# catalog_definitions.py.
_MAESTRO_HERMES_OWNER_FINAL_CHECKLIST_NOTE = (
    "When Hermes is the selected coding owner this engine does not apply -- Hermes-native selection uses the "
    "Hermes runtime path, never this engine."
)

# The lifecycle bridge maestro's own dispatch semantics leave open: dispatch
# ends at spawn/exit and never merges (docs/FANOUT.md, `DISPATCH_CLAIM_BOUNDARY`
# in `fanout_dispatch.py`), but a unit finishing is not the end of the story.
# `references/executor-prompt-composition.md` (Result Integration) carries the
# full collect/verify/merge/report procedure; this is the always-loaded
# pointer so an agent reading only SKILL.md still knows the bridge exists.
_MAESTRO_RESULT_INTEGRATION_FINAL_CHECKLIST_NOTE = (
    "Dispatch never merges: collect each unit's fanout_unit_result/v1 evidence, verify the integrated combination "
    "of units (not just each one alone -- disjoint file scopes can still conflict at integration), and report "
    "merged/unmerged per unit in the closing brief. Merging the unit branches remains an explicit operator or "
    "reviewing-agent action; a dispatch receipt is never merge evidence."
)

# maestro's quality bar already tells a run to close with the localized
# `omh_run_summary` text, but `quality_bar` renders under `## Catalog Metadata`
# and its `Completion Checklist` said nothing about the close, so a run that
# omitted the summary had nothing in the document to fail against. `ultrawork`
# carries the equivalent checklist line; the absence here was an omission, not
# a deliberate difference between the two engines.
_MAESTRO_RUN_SUMMARY_FINAL_CHECKLIST_NOTE = (
    "The closing brief includes the observed `omh_run_summary` summary_text verbatim, or an explicit "
    "run-summary not_available line, before any specific next-action question -- never a model-estimated number."
)

_HANDOFF_RECOVERY_NOTES = (
    "If the selected executor is unavailable, ask for Codex, Claude Code, Hermes, or another runtime before retrying.",
    "If dispatch or result evidence is missing, keep the handoff prepared_not_observed and expose the next observable action.",
)

# Delegation transparency: what the user must be able to see about every
# delegated lane. One maintained copy: the coding-handling harness contract
# composes these rules into its quality bar, and `render.py` renders them into
# every handoff-guide skill body plus the shared common rail, so the discipline
# reaches agents that only ever read `SKILL.md`.
DELEGATE_PROMPT_DISPLAY_RULE = (
    "When delegating, show the composed delegate prompt in a fenced code block in the status message; "
    "truncate a long prompt to a bounded preview ending with `... [truncated, N chars total]`."
)
DELEGATE_MODEL_LABEL_RULE = (
    "Name every delegated or parallel lane's model and, when the host exposes it, its reasoning effort "
    "inline as `(model effort)` in status and briefing lines — including runtime-native subagents; when "
    "no effort is exposed, show the model alone as `(model)` rather than writing a placeholder like "
    "`unknown` beside a known model, and never emit empty parentheses. Carry token and elapsed figures "
    "the same way in these narration lines: report observed figures and omit unobserved ones — when the "
    "user asks for a figure directly, say it was not observed instead of omitting it; a rendered "
    "status-board column keeps its own `unknown` cell."
)
DELEGATE_RESUMABLE_SESSION_RULE = (
    "Capture a resumable session or thread id at dispatch and report it in the status message: for "
    "non-interactive Claude Code pass `--output-format json` and read `session_id` from the result "
    "(resume with `claude -p --resume <session-id>`); for Codex pass `--json` and read `thread_id` "
    "(resume with `codex exec resume <thread-id>`, repeating `--skip-git-repo-check` outside a git "
    "repo). Never leave a delegate run with no recorded way to resume or steer it."
)
# Words the Hermes install scanner (`tools/skills_guard.py`, rule `crypto_mining`,
# severity critical) scores on sight, in any file of a skill. A trigger that
# contains one stays in the catalog and keeps routing; no shipped text surface
# spells it. The shortlist sidecar (#2000) and the SKILL.md routing-signal line
# (#2014) both read this set.
HERMES_SCANNER_EXCLUDED_TERMS: frozenset[str] = frozenset({"monero"})


DELEGATE_PERMISSION_PREFLIGHT_RULE = (
    "Before dispatch, grant the executor session every permission the task will need — file write/edit, "
    "command/test execution, and the working directory — on the dispatch command itself, not through "
    "settings-file guesses: for non-interactive Claude Code pass `--permission-mode acceptEdits` or an "
    "explicit `--allowedTools` list (`--dangerously-skip-permissions` only inside an isolated worktree or "
    "sandbox), and the equivalent sandbox/approval flags for other CLIs. `acceptEdits: true` is not a "
    "settings key and `~/.claude/settings.local.json` is not a file Claude Code reads — user scope is "
    "`~/.claude/settings.json` and project scope is the dispatch cwd's `.claude/settings.local.json` with "
    "rules under `permissions.allow`. Prove the grant with a bounded scratch-edit probe run before the "
    "real dispatch: a permission denial in a non-interactive run recurs identically on retry, so never "
    "redispatch until a changed grant is proven, and surface an ungrantable permission as a blocker "
    "before dispatch, not after minutes of silence."
)
DELEGATION_TRANSPARENCY_RULES = (
    DELEGATE_PROMPT_DISPLAY_RULE,
    DELEGATE_MODEL_LABEL_RULE,
    DELEGATE_RESUMABLE_SESSION_RULE,
    DELEGATE_PERMISSION_PREFLIGHT_RULE,
)

# Waiting discipline: one maintained copy of how a long-running operation binds
# to the host's own completion primitive. Composed into the shared coding rail,
# the executing ULW engines, and the command-operator overlay, and rendered into
# the shared `references/skill-common-rail.md`, so the rail, `ulw-work`, and
# `ulw-loop` cannot drift into three different disciplines. The contract behind
# the wording is `omh_execution_wait_strategy/v1`
# (`src/coding/wait_strategy.py`), which owns the closed mechanism, observation
# mode, and terminal-state vocabularies.
#
# The rule states the choice, not a tool: naming a specific call would make the
# discipline unfollowable on a harness that does not have it, which is the
# failure the capability-first wording exists to avoid.
EXECUTION_WAIT_DISCIPLINE_RULE = (
    "Choose the wait strategy before starting long-running work and bind it to a completion signal the host "
    "exposes, never to a status loop: a command that fits one tool call runs once in the foreground with a "
    "duration-sized timeout; a longer terminal command runs in the background with completion notification "
    "armed and no process-status polling; a delegated lane relies on its delivered result while the parent "
    "continues independent work or ends the turn; a CI, PR, deploy, file, port, log-line, or "
    "external-session condition uses the host's monitor when observed, else exactly ONE bounded watcher or "
    "adaptive backoff outside model turns. Record the handle and observation mode at dispatch; every armed "
    "wait needs a hard deadline, a cancellation path, and a fallback naming the missing capability. Each "
    "wait closes in one terminal state with bounded evidence; an unbounded idle or busy-wait is a defect and "
    "a lost notification times out. One decision-changing midpoint peek and any user-requested status check "
    "stay allowed; neither is the wait mechanism. Ladder and terminal states: shared rail."
)

# Where a "what has this used or cost" question is answered on Hermes, read at
# the v2026.9.7 floor and on upstream main: `/usage` shows tokens and context
# and no cost on the classic CLI, the gateway, and the modern TUI (`/status`
# is not used here: the TUI's shows no context), `/insights` sums an estimated
# cost over recent days, and only the cost receipt is per conversation. One
# copy for the three skills that hand that question away, so none of them
# credits a command with a figure it does not show.
HERMES_USAGE_SURFACES_CLAUSE = (
    "Hermes' /usage shows this session's tokens and context, /insights estimates cost across recent sessions, and "
    "the omh_run_summary tool relays this conversation's recorded tokens and cost"
)

# Which skills are OMH's: the ones its installer rendered, under a label the
# catalog writes into `name:` (`canonical_skill_for_label`), never a name
# prefix, because a companion a person or an agent creates may start with
# `omh-` or `ulw-` too. One copy for the three skills that treat OMH's skills
# apart (`skill`, `rules-distill`, `skill-health`).
OMH_MANAGED_SKILL_CLAUSE = (
    "An OMH-managed skill is one OMH installed, under a label OMH's catalog renders such as `omh-plan` or "
    "`ulw-work`; a companion skill the person or an agent created is theirs, whatever its name."
)

# What becomes of a command Hermes answers with `pending_approval`, read in
# `tools/approval.py` and `gateway/slash_commands.py` at v2026.9.7 and on
# upstream main (63d0b94120): `_pending_result` stores it with
# `submit_pending`, which nothing reads back to run, and the gateway-only
# `/approve` resumes only a thread `has_blocking_approval` finds waiting.
# One copy for the two skills that meet that status (`command-operator`,
# `spend-gate`).
HERMES_PENDING_APPROVAL_CLAUSE = (
    "Hermes stores it without running it, and `/approve` resumes only a run that is still waiting on an approval"
)

# Follow-on engine gate: finishing one workflow (an accepted plan, a clarified
# brief, a routing recommendation) is planning evidence, never permission to
# start the next engine. Planning-lane skills compose the fit-recommendation
# rule; workflow engines compose the entry-confirmation rule into their quality
# bars so a chained start still stops for the user's go-ahead. The
# fit-recommendation rule is defined after `PortableLine` below, because it
# names `dag-ulw`, which only the Hermes projection ships.
ENGINE_ENTRY_CONFIRMATION_RULE = (
    "Do not start this engine as an automatic continuation of another skill's output: an accepted plan, "
    "a clarified brief, or a routing recommendation is planning evidence, not permission. Unless the user "
    "explicitly invoked this engine themselves, restate in one line what will start (engine, scope, "
    "selected executor) and wait for the user's explicit go-ahead first."
)

# Mid-run continuation gate (#1033): a user message arriving during an engine
# run must not end the run. The host already makes resumption possible —
# delegate_task children are async and each result re-enters as a fresh turn —
# so the only thing that can drop the orchestration thread is the model ending
# its reply after answering. Composed into every executing ULW engine's quality
# bar; planning lanes (ralplan, plan, deep-interview) are conversational by
# design and deliberately do not carry it.
ENGINE_INTERJECTION_RESUME_RULE = (
    "A mid-run user message is an interjection, not a stop: answer it briefly and, in the same reply, "
    "continue the run — re-read the phase todo when one is active and dispatch or advance the next "
    "pending step, or name the armed wait it is waiting on -- handle, bound completion signal, deadline -- "
    "instead of re-reading status. Only the user's explicit stop or cancel, or the engine's own "
    "completion gate, ends the run; when the interjection changes scope, say so and update the declared "
    "plan or todo instead of silently abandoning it. A mid-run message is the latest steering for the "
    "active task, not automatically a replacement objective: it replaces the objective when the user "
    "says so and steers the current one otherwise."
)

# Two more rules composed into the same executing-engine bars (2026-09-11,
# from the Codex Desktop prompt review in MODEL_OPTI.md — a community source,
# adopted for the harness discipline it states, not as a model contract).
# Follow-ups: the three conditions under which an engine stops to ask are
# named, so "persist" never quietly becomes "expand". A refused escalation
# is answered inside the boundary, never around it.
# The approval step ends the turn as a question. Told only to "describe first
# and wait", the model closed with what it would not do ("I will not merge or
# force-push here") and the person saw no next move; the same stop, phrased
# as the action offered with its choices, is what lets them answer.
ENGINE_FOLLOW_UP_AUTHORITY_RULE = (
    "A follow-up that needs new authority, materially expands the scope, or changes external state not "
    "already authorized is described first and started only on the user's approval: the turn ends by "
    "naming that next action and asking whether to take it, as one question carrying the choices the "
    "user has, never by declaring what will not be done; persistence never broadens the authorized "
    "scope. A refused escalation is answered the same way, with a safer alternative inside the boundary "
    "or the authorization the boundary asks for — never a workaround or an indirect execution."
)
# Closing brief: detail scales with the change, the result leads, the reader
# is not walked through abandoned paths or task bookkeeping. Material gaps and
# observed accounting precede a specific question only when one is useful.
ENGINE_CLOSING_BRIEF_RULE = (
    "The closing brief scales to the change: one or two sentences for a simple change. "
    "Lead with the result and validation; omit abandoned approaches unless they explain a tradeoff, and "
    "internal bookkeeping. Disclose requested-but-not-done work and material prepared/unmerged work; "
    "omit unrelated non-action footers. Required accounting stays outside this scaling. Order: result -> "
    "relevant evidence/limits -> observed accounting (when required) -> specific question (if useful). "
    "For a real unresolved user decision or a useful briefing discussion, offer one specific, content-linked "
    "question. Completed work needs no question; discussion grants no authority. Never estimate usage."
)

# Hermes bundles the document producers (`skills/productivity/{powerpoint,pdf,
# xlsx,docx}` at tag v2026.9.7 and at upstream main 63d0b94120, folded into
# `skills/productivity/microsoft-office` from v0.22.6 with the same script names). Their
# render and recalculation scripts exit 0 when the renderer is absent and say
# so only in a result field, so the exit code is not the rung. The rung names
# are `FORMAT_QA_LADDER`'s in `src/workflows/materials.py`. Composed into the
# quality bars of `materials-package` and `deliverable-package`.
DOCUMENT_PRODUCER_QA_RULE = (
    "On Hermes, a rung taken from a bundled document skill is observed only from that skill's result for that "
    "exact file, judged by its field, not its exit code: `\"rendered\": false` or `\"recalculated\": false` exits 0 "
    "yet leaves that rung not observed, blocked on the missing tools it names; other observed evidence for a rung "
    "still counts."
)
# `pptx_render.py` lists every image already in its output directory, and
# `xlsx_recalc.py` overwrites its input unless `--out` is given; both shape
# how the rung is read. The `powerpoint` rungs and the inspection rule are
# their own strings because `report-package`, whose one binary is a deck,
# states them without the other producers'.
DOCUMENT_PRODUCER_POWERPOINT_RUNGS = (
    "PowerPoint gives `slide_count` (`pptx_read.py --outline`) and `render_screenshot` (`pptx_render.py` into a "
    "fresh directory, its image count matching `slide_count`, since it lists every image already in that directory)"
)
DOCUMENT_PRODUCER_IMAGES_INSPECTED = "Images that exist are not a render pass until each one has been inspected"
DOCUMENT_PRODUCER_RUNGS_RULE = (
    "On Hermes, the bundled document skills give these rungs when available (`powerpoint`, `xlsx`, `docx`; `microsoft-office` from v0.22.6; same scripts): "
    f"{DOCUMENT_PRODUCER_POWERPOINT_RUNGS}; "
    "`pdf` gives `page_count` (`pdf_read.py --meta`) and `render_preview` (`pdf_page_image.py`); Excel gives "
    "`sheet_schema` (`xlsx_read.py --sheets`) and `formula_recalculation` (`xlsx_recalc.py --out <copy>`, since "
    "without `--out` it replaces the input and rungs or approvals already recorded were for other bytes, then the "
    "cached results read back with `xlsx_read.py --formulas`, where an error value or a formula with no cached value "
    "is a finding); Word gives `section_structure` and `required_clause_check` (`docx_read.py --structure` and "
    "`--text`) but no `page_count` or appearance until a converted PDF is rendered, and `docx_validate.py` checks "
    f"package health, never rendering. {DOCUMENT_PRODUCER_IMAGES_INSPECTED}, and a producer's `\"ok\": true` is "
    "never the QA verdict."
)

# Shared five-step contract for the Hermes setup-guide skills (model-setup,
# parallel-tools, websearch-setup, morning-brief). Ordering is guaranteed by
# tuple index: prerequisite check -> read-only diagnose -> guide -> diff-
# approved apply -> verify. Composed into each skill's quality_bar so the
# rendered SKILL.md carries the items verbatim in index order.
_HERMES_SETUP_FIVE_STEP_BAR = (
    "Prerequisite check: confirm required access; mark unmet prerequisites \"not applicable\" and skip them.",
    "Read-only diagnose: inspect non-secret config metadata, `.env` key names and presence only, and version; no secret reads or writes.",
    "Guide: use Hermes-native secure entry or user-side OAuth/token setup, never chat secrets.",
    "Diff-approved apply: show the config or `.env` diff with redacted placeholders; apply only after the user explicitly approves.",
    "Verify: confirm applicable items using non-secret metadata, never secret values.",
)

_HERMES_SETUP_SKIP_SEMANTICS = (
    "If a prerequisite is unmet, mark that item \"not applicable\" and continue with the rest of the guide instead of blocking or guessing.",
    "Success is applicable-only: verification passes when every applicable item is confirmed complete, not when every possible item exists.",
)

_HERMES_SETUP_WRITE_BOUNDARY = (
    "Diagnosis reads non-secret metadata only; no writes.",
    "Show redacted placeholders in the config or `.env` diff; apply only after the user explicitly approves.",
    "Never ask the user to paste secrets into chat. Use Hermes-native secure entry or user-side OAuth/token setup; if unavailable, stop credential application and guide user-side setup.",
    "Use only a user-authorized credential store or local configuration; disclose destination and scope first. Keep secrets out of chat, previews, logs and evidence. Do not promise chat or platform non-retention.",
)

_CATEGORY_FINAL_CHECKLISTS = {
    "accessibility": (
        "The short-input or voice-like request is clarified enough to avoid accidental action.",
        "The next action is readable, reversible when possible, and confirmation-gated when risky.",
        "Delivery, notification, or platform behavior is not claimed without wrapper evidence.",
    ),
    "clarification": (
        "The clarified brief names goals, non-goals, constraints, and one next planning or handoff path.",
        "Remaining ambiguity is listed only when it changes the plan, risk, or stop condition.",
        "No implementation handoff is prepared until the blocking decision is resolved.",
    ),
    "deliverables": (
        "The deliverable type, audience, source inputs, QA ladder, and delivery boundary are named.",
        "Prepared generation, generated file, render QA, approval, attachment, and delivery are separate states.",
        "The next action says whether to generate, revise, QA, approve, attach, or deliver.",
    ),
    "gateway": (
        "The origin platform, thread/session boundary, delivery target, and update policy are named.",
        "Prepared card or command output is separate from platform registration, send, attachment, or delivery evidence.",
        "The next wrapper action is explicit and platform-safe.",
    ),
    "knowledge": (
        "The durable fact, source evidence, retrieval hint, and staleness risk are recorded.",
        "Uncertain or conflicting knowledge is marked as review-needed rather than permanent truth.",
        "Separate coding or docs tasks are extracted instead of buried in notes.",
    ),
    "materials": (
        "The material source, target format, audience, structure, and QA expectation are named.",
        "Binary export, rendering, formula recalculation, attachment, and delivery stay observed-only.",
        "The next action identifies whether the package is planned, generated, QA-ready, or blocked.",
    ),
    "meeting": (
        "The agenda, participants or audience, decisions needed, and record template are named.",
        "Meeting prep, observed minutes, accepted decisions, and action ownership are separate states.",
        "Missing context that would change the meeting structure is surfaced.",
    ),
    "observability": (
        "The run or workflow scope, metric window, failure modes, and cost/latency boundary are named.",
        "Local telemetry, provider truth, billing truth, and completion evidence are separate states.",
        "Warnings name the next measurement or operator review action.",
    ),
    "operator": (
        "The local command, managed path, config surface, and state artifact inspected are named.",
        "Blocking issues, warnings, and optional surfaces are separated.",
        "The next repair action is explicit and does not claim a reload or runtime observation.",
    ),
    "planning": (
        "The plan names goals, non-goals, assumptions, acceptance criteria, and verification shape.",
        "Draft recommendations, accepted decisions, and executor handoffs are separate states.",
        "Rejected options or unresolved tradeoffs are recorded before handoff.",
    ),
    "reporting": (
        "The reporting window, inputs, audience, narrative, and evidence gaps are named.",
        "Draft report, generated package, approval, and delivery are separate states.",
        "The next action says whether to gather evidence, generate, revise, approve, or deliver.",
    ),
    "research": (
        "The research question, source boundaries, recency assumptions, and confidence level are named.",
        "Observed sources, inference, synthesis, and unresolved retrieval gaps are separated.",
        "Follow-up planning or handoff uses the research summary without calling it execution evidence.",
    ),
    "review": (
        "Findings or no-issue results are grounded in concrete file, artifact, command, or source evidence.",
        "Open questions, residual risk, and missing verification are named.",
        "Fixes or follow-up work are separate handoffs unless the user explicitly asked to implement them.",
    ),
    "router": (
        "The selected workflow, confidence reason, evidence boundary, and user-facing next action are named.",
        "Low-confidence or conflicting signals return a picker or clarification instead of forced routing.",
        "Catalog answers are rendered without shell approval when wrapper metadata is sufficient.",
    ),
    "strategy": (
        "The decision, options, tradeoffs, assumptions, and rejected alternatives are named.",
        "Observed signals are separated from strategic inference.",
        "Accepted decisions and implementation follow-ups are not conflated.",
    ),
    "triage": (
        "The source boundary, signal clusters, severity, and follow-up lane are named.",
        "Bug, feature, research, strategy, and coding handoff outcomes stay separate.",
        "The next workflow is recommended before any implementation claim.",
    ),
    "verification": (
        "The scenario, expected behavior, observed result, and pass/fail basis are named.",
        "Proposed fixes are separated from observed QA evidence.",
        "Missing or failed verification routes back to `plan`, fix, or a narrower test.",
    ),
}

# Deep-interview round bounds. Single source of truth for every surface that states
# the budget: the rendered skill protocol block, the catalog safety rule and recovery
# note, the deep_interview_contract/v1 payload, the wrapper clarification ack, and the
# harness stop condition. Never restate these numbers as literals or spelled-out
# ordinals; interpolate them so one edit moves every surface together.
DEEP_INTERVIEW_MAX_ROUNDS = 6
DEEP_INTERVIEW_SOFT_CHECK_ROUND = 4
DEEP_INTERVIEW_CLARITY_DIMENSIONS = (
    "outcome",
    "constraints and non-goals",
    "success criteria",
)

# Adversarial-consensus vocabulary. Single source of truth for every surface
# that states the perspective bounds, the round order, or the distillation
# buckets: the catalog quality bar and final checklist, and the rendered
# `references/consensus-protocol.md`. Never restate these as literals or
# spelled-out ordinals; interpolate them so one edit moves every surface
# together.
ADVERSARIAL_CONSENSUS_MIN_PERSPECTIVES = 3
ADVERSARIAL_CONSENSUS_MAX_PERSPECTIVES = 5
# The suggested roster, not a closed set: a perspective earns its seat by
# attacking the problem from an angle no other seat covers, so a domain-specific
# substitution is expected and a duplicate angle is the real defect.
ADVERSARIAL_CONSENSUS_PERSPECTIVES = (
    "skeptic",
    "validator",
    "researcher",
    "architect",
    "creative",
)
# Ordered, and the order is the contract: independence is only real before any
# perspective has read another's findings, and an attack round that runs after
# a defense round is just agreement with extra steps.
ADVERSARIAL_CONSENSUS_ROUNDS = (
    "independent findings",
    "cross-attack",
    "defend, refine, or concede",
)
# Closed set. The distillation writes into these four buckets and nothing else;
# a fifth bucket is how a distillation quietly becomes the plan it must not be.
ADVERSARIAL_CONSENSUS_BUCKETS = (
    "Hard Constraints",
    "Decisions",
    "Risks",
    "Open Questions",
)

# llm-app-dev vocabulary. Single source of truth for every surface that names
# the build rails or the eval deliverables: the catalog quality bar and final
# checklist, and the rendered `references/build-rails.md` and
# `references/eval-harness.md`. Interpolate rather than retype, so the
# always-loaded body and the on-demand references cannot drift into two
# different disciplines.
#
# Ordered by when getting it wrong becomes expensive to undo: a provider
# boundary chosen late means rewriting every call site, while an eval suite
# added late only means not knowing whether the last swap helped.
LLM_APP_DEV_RAILS = (
    "provider boundary",
    "structured output",
    "prompt artifacts",
    "retrieval grounding",
    "evaluation",
)
# The eval deliverables that make a prompt or model swap reviewable. Named as
# artifacts, not activities: "we evaluated it" is not a deliverable, a golden
# set committed next to the code is.
LLM_APP_DEV_EVAL_DELIVERABLES = (
    "golden set",
    "task-level validators",
    "baseline-vs-candidate comparison",
)
# The public-board action classes, ordered by how much they disclose outward.
# Single source of truth for the always-loaded rule in the catalog quality bar
# and final checklist and for the authority table in the rendered
# `references/public-board.md`. An action class named on one surface and
# missing from the other is an authority nobody assigned, which is how a read
# request ends up carrying a reply.
LLM_APP_DEV_PUBLIC_BOARD_ACTIONS = (
    "read",
    "search",
    "register",
    "profile",
    "reply",
    "publish",
)

DECISION_FRONTIER_POLICY_SCHEMA_VERSION = "decision_frontier_policy/v1"
DECISION_FRONTIER_HARNESS = "decision-frontier"
DECISION_FRONTIER_BUDGET_SCOPE = "clarification_episode"
DECISION_FRONTIER_ROUND_UNIT = "dependency_ready_batch"
DECISION_FRONTIER_DECISION_ID_PREFIX = "D"
DECISION_FRONTIER_DECISION_STATES = (
    "open",
    "resolved",
    "deferred",
    "blocked",
)
DECISION_FRONTIER_STOP_RULE_ORDER = (
    "frontier_terminal",
    "user_stop",
    "round_ceiling",
)
DECISION_FRONTIER_PARTIAL_ANSWER_POLICY = "addressed_only"
DECISION_FRONTIER_OMITTED_ANSWER_TRANSITION = "none"
DECISION_FRONTIER_RECOMMENDATION_POLICY = "explicit_acceptance_only"
DECISION_FRONTIER_USER_STOP_SCOPE = "questioning_only"
DECISION_FRONTIER_COMPACTION_FAILURE_ACTION = "close_with_recovery_blocker"
DECISION_FRONTIER_CONSENT_GATES = (
    "frontier_entry",
    "summary_confirmation",
    "next_path",
)

_CATEGORY_RECOVERY_NOTES = {
    "accessibility": (
        "If transcript confidence or intent is weak, ask one short clarification before action.",
        "If platform delivery is unavailable, keep the response in chat and mark delivery not_observed.",
    ),
    "clarification": (
        "If the user answers with new ambiguity, ask the next decision-changing question instead of planning too early.",
        "If repo evidence can answer the question, inspect it before asking the user.",
    ),
    "deliverables": (
        "If generation tooling is missing, prepare a prompt or package handoff and mark file output not_observed.",
        "If QA or attachment evidence is missing, keep generated/delivered states separate and show the next check.",
    ),
    "gateway": (
        "If platform metadata is missing, keep the card platform-neutral and ask for the target surface.",
        "If send or registration evidence is unavailable, show the adapter-owned action instead of claiming delivery.",
    ),
    "knowledge": (
        "If source evidence conflicts, route to memory or knowledge review before writing durable guidance.",
        "If the fact may be stale, record the staleness warning and next refresh action.",
    ),
    "materials": (
        "If a renderer or file tool is missing, keep the package prepared and expose the generation handoff.",
        "If render QA is unavailable, mark the artifact unverified and request the smallest visual/file check.",
    ),
    "meeting": (
        "If participants, purpose, or decision owner are missing, ask for the one field that changes the agenda.",
        "If minutes or decisions were not observed, keep the output as prep rather than record.",
    ),
    "observability": (
        "If provider metrics are unavailable, report only local metadata and mark provider truth not_observed.",
        "If cost or latency looks risky, surface a warning plus the next measurement rather than a completion claim.",
    ),
    "operator": (
        "If a managed path or config key is missing, route to setup/update repair instead of editing hidden state.",
        "If a reload or plugin load was not observed, keep the diagnostic result as local health evidence only.",
    ),
    "planning": (
        "If acceptance criteria or verification are missing, route back to clarification before handoff.",
        "If assumptions materially affect the plan, keep them visible and avoid treating the plan as accepted.",
    ),
    "reporting": (
        "If input evidence is incomplete, mark the section as pending rather than fabricating a report claim.",
        "If delivery or attachment is unavailable, keep the report package prepared_not_observed.",
    ),
    "research": (
        "If sources cannot be accessed, state the retrieval gap and use only observed local context.",
        "If evidence is thin or one-sided, lower confidence and ask for a narrower source boundary.",
    ),
    "review": (
        "If the reviewed target is missing, inspect the requested artifact or ask one target question.",
        "If independent verification is unavailable, report the gap and avoid an approval-style claim.",
    ),
    "router": (
        "If routing signals conflict, show the compact picker or ask one clarifying question.",
        "If wrapper metadata is unavailable, keep the recommendation advisory and avoid runtime claims.",
    ),
    "strategy": (
        "If evidence is mostly assumption, label it and recommend a research or feedback-triage pass.",
        "If the decision owner is missing, keep the output as options rather than accepted strategy.",
    ),
    "triage": (
        "If feedback lacks source or severity, ask for the missing signal before coding handoff.",
        "If the item is actually a plan or research request, route to that workflow instead of triage.",
    ),
    "verification": (
        "If the expected behavior is unclear, route back to plan before running adversarial checks.",
        "If verification fails, return to fix or research with the failed signal instead of advancing.",
    ),
}


def _default_final_checklist(name: str, category: str, hermes_role: str, quality_tier: str) -> tuple[str, ...]:
    if hermes_role == "handoff-guide" or quality_tier == "handoff-gated":
        return _HANDOFF_FINAL_CHECKLIST + _HERMES_CODING_HARNESS_FINAL_CHECKLIST
    return _CATEGORY_FINAL_CHECKLISTS.get(category, _GENERAL_FINAL_CHECKLIST)


def _default_recovery_notes(name: str, category: str, hermes_role: str, quality_tier: str) -> tuple[str, ...]:
    if hermes_role == "handoff-guide" or quality_tier == "handoff-gated":
        return _HANDOFF_RECOVERY_NOTES
    return _CATEGORY_RECOVERY_NOTES.get(category, _GENERAL_RECOVERY_NOTES)


class HermesReferenceLine(str):
    """A quality-bar line that points at a reference only the Hermes projection ships.

    It is the plain line everywhere it is read or rendered, so Hermes bytes do
    not depend on it. The Agent Skills projection drops it (`_target_definition`
    in `render.py`), because `reference` is not copied to that target and the
    line would point at a file the host does not have. This replaces a
    whole-section `portable_overrides` copy kept only to leave one such line out.
    """

    reference: str

    def __new__(cls, text: str, reference: str) -> HermesReferenceLine:
        if reference not in text:
            raise ValueError(f"HermesReferenceLine must name its reference {reference!r} in the line")
        line = super().__new__(cls, text)
        line.reference = reference
        return line

    def __getnewargs__(self) -> tuple[str, str]:
        return (str(self), self.reference)


# Skills Hermes bundles under `skills/` that an OMH skill hands part of its job
# to, by the name Hermes loads them under. Verified against
# `NousResearch/hermes-agent` HEAD on 2026-11-25 (44 bundled skills under
# `skills/`). Floor-tag aliases (`docx`, `powerpoint`, `xlsx`) consolidated into
# `microsoft-office` from Hermes v0.22.6 remain in `HERMES_FLOOR_BUNDLED_ALIASES`
# so floor-compatible lines validate cleanly. Skills that moved from `skills/`
# into `optional-skills/` (`hermes-agent-skill-authoring`, `llm-wiki`,
# `opencode`) live in `HERMES_OPTIONAL_SKILL_NAMES` and must use
# `HermesOptionalSkillLine` with conditional wording.
HERMES_FLOOR_BUNDLED_ALIASES = frozenset({"docx", "powerpoint", "xlsx"})

HERMES_BUNDLED_SKILL_NAMES = frozenset(
    {
        "apple-notes",
        "apple-reminders",
        "architecture-diagram",
        "arxiv",
        "ascii-video",
        "baoyu-infographic",
        "blocked-page-recovery",
        "claude-code",
        "claude-design",
        "codebase-inspection",
        "codex",
        "competitor-news-monitor",
        "computer-use",
        "document-to-action-items",
        "dogfood",
        "email-inbox-triage",
        "findmy",
        "github",
        "google-workspace",
        "grounded-citations",
        "hermes-agent",
        "himalaya",
        "humanizer",
        "imessage",
        "manim-video",
        "maps",
        "meeting-action-items",
        "microsoft-office",
        "obsidian",
        "p5js",
        "pdf",
        "popular-web-designs",
        "product-price-monitor",
        "requesting-code-review",
        "sdlc-review",
        "simplify-code",
        "songwriting-and-ai-music",
        "spike",
        "systematic-debugging",
        "teams-meeting-pipeline",
        "test-driven-development",
        "weekly-review-planning",
        "xurl",
        "youtube-content",
        *HERMES_FLOOR_BUNDLED_ALIASES,
    }
)

# Skills in upstream Hermes `optional-skills/` (not installed by default) that
# OMH skills conditionally hand work to when installed. Includes skills that
# moved from `skills/` to `optional-skills/` after the supported floor tag.
HERMES_OPTIONAL_SKILL_NAMES = frozenset(
    {
        "3-statement-model",
        "adversarial-ux-test",
        "agent-merge-conflict-arbiter",
        "antigravity-cli",
        "archify",
        "ast-grep",
        "axolotl",
        "bioinformatics",
        "code-wiki",
        "comps-analysis",
        "concept-diagrams",
        "dcf-model",
        "decision-questionnaire",
        "design-md",
        "domain-intel",
        "drug-discovery",
        "evaluating-llms-harness",
        "excel-author",
        "excalidraw",
        "gitnexus-explorer",
        "grill-me",
        "hermes-agent-skill-authoring",
        "hyperframes",
        "impeccable",
        "jupyter-notebook",
        "llama-cpp",
        "llm-wiki",
        "node-inspect-debugger",
        "opencode",
        "osint-investigation",
        "oss-forensics",
        "pixel-art",
        "pptx-author",
        "pr-lens",
        "python-debugpy",
        "research-paper-writing",
        "rest-graphql-debug",
        "serving-llms-vllm",
        "social-media-content-calendar",
        "system-atlas",
        "tensorrt-llm",
        "unsloth",
        "watchers",
        "web-pentest",
    }
)

_OPTIONAL_CONDITIONAL_CUES = (
    "when installed",
    "when it is installed",
    "if installed",
    "if it is installed",
    "when available",
    "if available",
    "if skill_view",
)


class HermesSkillLine(str):
    """A `do_not_use_when` line that hands the request to a skill Hermes bundles.

    Hermes' skill index tells the model to load every skill that is even partly
    relevant, so an OMH skill and the bundled skill sharing its job both get
    loaded unless one of them says which request belongs to the other. This is
    that sentence. It is the plain line everywhere it is read, so the Hermes
    body renders it as written; the Agent Skills projection drops it
    (`_target_definition` in `render.py`), because no other host bundles the
    skill it names. `skills` must each appear backticked in the line and belong
    to `HERMES_BUNDLED_SKILL_NAMES`; `metadata.hermes.related_skills` lists them.
    """

    skills: tuple[str, ...]
    optional: bool = False

    def __new__(cls, text: str, skills: tuple[str, ...]) -> HermesSkillLine:
        if cls is HermesSkillLine:
            unknown = sorted(set(skills) - HERMES_BUNDLED_SKILL_NAMES)
            if not skills or unknown:
                raise ValueError(f"HermesSkillLine must name bundled Hermes skills, got {unknown or 'none'}")
            missing = [skill for skill in skills if f"`{skill}`" not in text]
            if missing:
                raise ValueError(f"HermesSkillLine must name {missing} in backticks in the line")
        line = super().__new__(cls, text)
        line.skills = tuple(skills)
        return line

    def __getnewargs__(self) -> tuple[str, tuple[str, ...]]:
        return (str(self), self.skills)


class HermesOptionalSkillLine(HermesSkillLine):
    """A conditional `do_not_use_when` line for an upstream Hermes `optional-skills/` skill.

    Subclasses `HermesSkillLine` so Hermes compact-body rendering, related-skill
    projection, and portable stripping treat it uniformly while rejecting
    unconditional claims that an optional skill is bundled by default.
    """

    optional: bool = True

    def __new__(cls, text: str, skills: tuple[str, ...]) -> HermesOptionalSkillLine:
        unknown = sorted(set(skills) - HERMES_OPTIONAL_SKILL_NAMES)
        if not skills or unknown:
            raise ValueError(f"HermesOptionalSkillLine must name optional Hermes skills, got {unknown or 'none'}")
        missing = [skill for skill in skills if f"`{skill}`" not in text]
        if missing:
            raise ValueError(f"HermesOptionalSkillLine must name {missing} in backticks in the line")
        lowered = text.lower()
        if not any(cue in lowered for cue in _OPTIONAL_CONDITIONAL_CUES):
            raise ValueError(
                "HermesOptionalSkillLine must state installation conditionality "
                "(e.g. 'when installed', 'if installed', 'when available', or 'if skill_view')"
            )
        line = super().__new__(cls, text, skills)
        return line


class PortableLine(str):
    """A list-field line that the Agent Skills projection renders as `portable`.

    It is the plain line everywhere it is read or rendered, so Hermes bytes do
    not depend on it. `_target_definition` in `render.py` puts `portable` in
    its place on the portable target. It exists for a line that names a skill
    only the Hermes projection ships and also says more than that pointer:
    `portable` keeps the rest of the sentence. Like `HermesReferenceLine`, it
    stands in for a whole-section `portable_overrides` copy kept only to change
    one line, and both texts sit side by side, so neither is edited out of
    sight of the other. A scalar field uses `portable_overrides` instead.
    """

    portable: str

    def __new__(cls, text: str, portable: str) -> PortableLine:
        if not portable.strip() or portable == text:
            raise ValueError("PortableLine needs a portable text that differs from the Hermes line")
        line = super().__new__(cls, text)
        line.portable = portable
        return line

    def __getnewargs__(self) -> tuple[str, str]:
        return (str(self), self.portable)


# The planning lanes' follow-on rule (see ENGINE_ENTRY_CONFIRMATION_RULE above).
# `dag-ulw` is offered only where it ships; the portable wording keeps the rest.
_ENGINE_FIT_LEAD = (
    "Plan acceptance approves the plan content, not execution: after acceptance, recommend the follow-on "
    "path that fits the work's shape — "
)
_ENGINE_FIT_TAIL = (
    "`ulw-work` durable checkpoints for progress that must survive "
    "sessions as a checkpointed ledger, `ulw-work` coordinated lanes for an accepted plan split into "
    "disjoint parallel lanes, `ulw-work` single-owner persistence for one already-scoped task with a "
    "single owner, `ulw-work` for one bounded delivery cycle, or "
    "a direct selected executor/runtime handoff for a single prepared coding change — state the fit "
    "reason in one line, and start it only after the user's explicit go-ahead."
)
ENGINE_FIT_RECOMMENDATION_RULE = PortableLine(
    _ENGINE_FIT_LEAD
    + "`dag-ulw` for an accepted plan whose tasks form a graph (several tasks with disjoint write scopes "
    "or an order between them, handing work on through files, plus a separate verification task), "
    + _ENGINE_FIT_TAIL,
    _ENGINE_FIT_LEAD + _ENGINE_FIT_TAIL,
)

# One on-demand procedure shared by planning, implementation, DAG and verification.
ADAPTATION_QUALITY_READ_RULE = PortableLine(
    "When adapting an existing capability, load "
    "`skill_view(name='omh-verification-gate', file_path='references/adaptation-quality.md')` before accepting "
    "a plan, dispatching work, or claiming completion; carry its criteria and comparisons into tasks and evidence.",
    "When adapting an existing capability, read `../omh-verification-gate/references/adaptation-quality.md` "
    "before accepting a plan, dispatching work, or claiming completion; carry its criteria and comparisons "
    "into tasks and evidence.",
)

# The shared test-authoring contract that code skills load outside tests-first mode.
TEST_AUTHORING_REFERENCE_PATH = "omh-verification-gate/references/test-authoring.md"


def shared_test_authoring_line(before: str, after: str) -> PortableLine:
    """A body line that loads the shared test-authoring reference between `before` and `after`."""
    return PortableLine(
        f"{before}load `{skill_view_call(TEST_AUTHORING_REFERENCE_PATH)}`{after}",
        f"{before}read `../{TEST_AUTHORING_REFERENCE_PATH}`{after}",
    )


@dataclass(frozen=True)
class SkillExample:
    prompt: str
    expected: str
    why: str


@dataclass(frozen=True)
class ExpertQuestion:
    required_input: str
    en: str
    ko: str

    def question_for_locale(self, locale: str) -> str:
        """Return the Korean question only for Korean; otherwise use English."""
        return self.ko if isinstance(locale, str) and locale.casefold() == "ko" else self.en


@dataclass(frozen=True)
class ProcedureCheck:
    check_id: str
    required_result_fields: tuple[str, ...]
    instruction: str


PROCEDURE_BAIL_LEVELS = ("tentative", "unresolved", "not_observed")


@dataclass(frozen=True)
class ProcedureBail:
    still_stands: tuple[str, ...]
    downgrade_to: str
    handback: str
    fallback_skill: str = ""


@dataclass(frozen=True)
class ProcedureStep:
    step_id: str
    kind: str
    input_refs: tuple[str, ...]
    output_refs: tuple[str, ...]
    check_ids: tuple[str, ...]
    instruction: str
    on_fail: ProcedureBail | None = None


@dataclass(frozen=True)
class SkillDefinition:
    name: str
    description: str
    triggers: tuple[str, ...]
    use_when: str
    category: str = "workflow"
    phase: str = "general"
    hermes_role: str = "hybrid-guidance"
    delegation_boundary: str = "default"
    handoff_policy: str = "Use Hermes-native guidance directly; prepare a selected executor/runtime handoff only when the accepted request requires code edits."
    required_inputs: tuple[str, ...] = ("task statement", "available Hermes context")
    expected_outputs: tuple[str, ...] = ("workflow-shaped response", "verification or explicit gap")
    artifact_expectations: tuple[str, ...] = ("metadata-only runtime record when a wrapper or shell is available",)
    safety_rules: tuple[str, ...] = (
        "Do not imply hidden Hermes runtime behavior.",
        "Use the smallest verification that can prove the claim.",
    )
    quality_tier: str = "evidence-gated"
    quality_bar: tuple[str, ...] = (
        "Name the workflow target, constraints, validation evidence, and stop condition.",
        "Separate Hermes guidance from executor or wrapper behavior unless evidence proves the step happened.",
    )
    why_this_exists: str = ""
    # The run's opening actions, rendered as `## First Steps` directly under
    # `## Why This Exists`. A directive the model must follow BEFORE the engine
    # starts is unfollowable from `quality_bar`: that tuple renders under
    # `## Catalog Metadata`, which reads as machine-readable bookkeeping rather
    # than as steps to perform, and a run that reaches the bottom of the body
    # has already begun. Reserve this for the few steps that are wrong to
    # discover late; everything else stays in the quality bar.
    opening_steps: tuple[str, ...] = ()
    do_not_use_when: tuple[str, ...] = ()
    good_example: SkillExample | None = None
    bad_example: SkillExample | None = None
    final_checklist: tuple[str, ...] = ()
    recovery_notes: tuple[str, ...] = ()
    # Render-invisible routing metadata: only consumed by the capability-family
    # projection. Set it only when the skill's family differs from its
    # awareness-lane default; leave empty to inherit the lane default.
    capability_family: str = ""
    # Empty means inherit the category default. The resolved value is exposed
    # as catalog metadata for hosts to apply to their own model inventory.
    reasoning_demand: Literal["light", "standard", "heavy", ""] = ""
    # Short routing-equivalent names surfaced through the frontmatter
    # description because the host picker reads only `name` + `description`.
    aliases: tuple[str, ...] = ()
    # Catalog-owned clarification wording. The ordered first row is the stable
    # high-value question; consumers do not infer that its input is missing.
    expert_questions: tuple[ExpertQuestion, ...] = ()
    # Machine enforcement is independent of the evidence state on produced
    # artifacts. Operations workflows receive their single registry-owned ref.
    artifact_contracts: tuple[ArtifactContractRef, ...] = ()
    # Procedures are opt-in machine contracts. Input and output refs resolve
    # against this definition; check IDs resolve against procedure_checks.
    procedure_checks: tuple[ProcedureCheck, ...] = ()
    procedure_steps: tuple[ProcedureStep, ...] = ()
    # Keep the full rendered workflow contract available on demand when its
    # detail would otherwise make every installed prompt carry it. The compact
    # body retains routing, inputs, outputs, authority, and completion cues.
    progressive_disclosure: bool = False
    # Host tools the skill cannot work without. Rendered as Hermes
    # `metadata.hermes.requires_tools`, which hides the skill's index line
    # when a listed tool is not registered for the profile; the portable
    # projection never emits it.
    host_requires_tools: tuple[str, ...] = ()
    # Short plain-English phrases for the user situations this skill serves,
    # in the words a user who does not know the skill name would use: domain
    # nouns, symptoms, artifact names. One reader: `routing/lexical_shortlist.py`
    # ranks it (with the name, triggers, and description) to fill an undecided
    # route's candidate shortlist, takes anchor words from it, and picks a Jev
    # sibling for a Jev-addressed message on a score floor and a clear lead.
    # No scorer, trigger table, or renderer reads it.
    # `tests/test_skill_situations.py` holds its shape.
    situations: tuple[str, ...] = ()
    # Render-invisible routing metadata: file globs that confirm this skill
    # when the request names a matching path (#1716). Read only by
    # `routing/path_signal.py` through `_score_definition`, and only beside one
    # of the skill's own trigger words, so a path mentioned in passing adds
    # nothing. Empty means the skill routes exactly as it would without it.
    path_globs: tuple[str, ...] = ()
    # Agent Skills projection only: section name -> complete replacement lines
    # for the fields whose host boundary changes outside Hermes. Hermes
    # rendering never reads it; scalar prose fields use one line, joined with
    # newlines. A key must name a field above, which
    # `tests/test_agent_skills_projection.py` holds. Excluded from the hash
    # because a dict is not hashable; equality still compares it.
    portable_overrides: Mapping[str, tuple[str, ...]] = field(default_factory=dict, hash=False)
    # One entry per `portable_overrides` key: sha256 of the JSON form of the
    # catalog section that override replaces, as it read when the override was
    # last reviewed. The override REPLACES the section, so a line added to it
    # never reaches the portable body; the same test fails naming
    # `<skill>::<section>` when the section moves, so the override is re-read
    # (#1786). Never rendered.
    portable_override_shadows: Mapping[str, str] = field(default_factory=dict, hash=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "description", omh_description(self.description))
        object.__setattr__(self, "hermes_role", canonical_hermes_role(self.name, self.category, self.hermes_role))
        registered_contracts = artifact_contracts_for_workflow(self.name)
        if self.artifact_contracts and registered_contracts != self.artifact_contracts:
            raise ValueError(f"artifact contracts for {self.name} must come from the operations registry")
        if registered_contracts:
            object.__setattr__(self, "artifact_contracts", registered_contracts)
        if self.reasoning_demand == "":
            object.__setattr__(
                self,
                "reasoning_demand",
                _REASONING_DEMAND_BY_CATEGORY.get(self.category, "standard"),
            )
        routing_hint = self.triggers[0] if self.triggers else self.name
        if not self.why_this_exists:
            object.__setattr__(
                self,
                "why_this_exists",
                (
                    f"`{self.name}` exists to keep `{self.category}` work explicit, evidence-backed, "
                    "and inside the Hermes/executor boundary instead of relying on ad hoc chat narration."
                ),
            )
        # A definition whose only lines hand requests to bundled Hermes skills
        # still declines casual chat and unobserved evidence like one with none.
        if all(isinstance(line, HermesSkillLine) for line in self.do_not_use_when):
            object.__setattr__(
                self,
                "do_not_use_when",
                (
                    "The request is casual chat, a status-only acknowledgement, or another workflow has stronger routing evidence.",
                    "The user needs implementation, review, CI, merge, or external publishing evidence that has not been delegated or observed.",
                    *self.do_not_use_when,
                ),
            )
        if self.good_example is None:
            default_good_example = _DEFAULT_GOOD_EXAMPLES.get(self.name)
            object.__setattr__(
                self,
                "good_example",
                default_good_example
                or SkillExample(
                    prompt=(
                        f"{routing_hint}: handle a {self.category} request that needs "
                        "explicit evidence boundaries and a clear stop condition."
                    ),
                    expected=f"Run `{self.name}` only after naming the target, evidence boundary, and stop condition.",
                    why="The request matches the catalog use case and keeps observed evidence separate from prepared guidance.",
                ),
            )
        if self.bad_example is None:
            object.__setattr__(
                self,
                "bad_example",
                SkillExample(
                    prompt=(
                        f"{routing_hint}: treat casual chat or unaccepted work as if "
                        "this workflow already produced verified results."
                    ),
                    expected=f"Ask a clarification question or route to a narrower workflow instead of forcing `{self.name}`.",
                    why="The request lacks the required inputs or would overclaim work that Hermes did not observe.",
                ),
            )
        if not self.final_checklist:
            object.__setattr__(
                self,
                "final_checklist",
                _default_final_checklist(self.name, self.category, self.hermes_role, self.quality_tier),
            )
        if not self.recovery_notes:
            object.__setattr__(
                self,
                "recovery_notes",
                _default_recovery_notes(self.name, self.category, self.hermes_role, self.quality_tier),
            )


_DEFAULT_GOOD_EXAMPLES = {
    "ralph": SkillExample(
        prompt="ralph: finish the invoice export recovery until the smoke test passes or a blocker is recorded.",
        expected="Keep one completion owner, track evidence after every recovery step, and stop only on pass, block, or explicit cancel.",
        why="The request needs persistent completion pressure with an observable stop condition.",
    ),
    "team": SkillExample(
        prompt="team: coordinate parallel agents for frontend polish, copy polish, and QA with worker ACKs.",
        expected="Assign lanes, require worker ACK/result evidence, and keep integration verification separate.",
        why="The work benefits from multiple coordinated workers with disjoint ownership.",
    ),
    "research-brief": SkillExample(
        prompt="research-brief: compare three onboarding analytics vendors using customer notes and confidence gaps.",
        expected="Prepare a source-backed brief with evidence, inference, confidence, and retrieval gaps separated.",
        why="The user needs business research synthesis, not recurring operations or coding.",
    ),
    "strategy-brief": SkillExample(
        prompt="strategy-brief: decide whether our onboarding should prioritize solo founders or enterprise buyers.",
        expected="Frame options, tradeoffs, assumptions, rejected paths, and the decision evidence needed.",
        why="The request is strategy-shaped and should not jump directly into implementation.",
    ),
    "ops-review": SkillExample(
        prompt="ops-review: summarize this week’s support queue, release blockers, owner status, and next operating risks.",
        expected="Create an operations status review with owners, blockers, evidence gaps, and next actions.",
        why="The request is an operating review rather than a one-off plan or coding handoff.",
    ),
    "idea-to-deploy": SkillExample(
        prompt="idea-to-deploy: turn this onboarding idea into a scoped plan, implementation handoff, QA gate, and release path.",
        expected="Prepare the idea-to-release lane while keeping implementation, QA, and deploy evidence observed-only.",
        why="The request spans product shaping through deploy readiness instead of a single task.",
    ),
    "cto-loop": SkillExample(
        prompt="cto-loop: run the PM, dev, QA, security, and ops loop for this risky billing launch.",
        expected="Prepare the CTO operating model with role responsibilities, gates, blockers, and status boundaries.",
        why="The request needs a leadership operating loop, not just a generic plan.",
    ),
    "deploy-and-monitor": SkillExample(
        prompt="deploy-and-monitor: prepare the release monitor, rollback signals, health checks, and post-deploy status card.",
        expected="Create release monitoring guidance with deployment, metric, rollback, and observation boundaries.",
        why="The request is about deploy readiness and monitoring rather than code review alone.",
    ),
    "ultraqa": SkillExample(
        prompt="$ultraqa test the setup wizard with hostile install paths, stale config, and missing PATH cases.",
        expected="Generate adversarial QA scenarios, expected signals, observed results, and fix-or-retry routing.",
        why="The request asks for verification pressure and hostile scenarios.",
    ),
    "ai-slop-cleaner": SkillExample(
        prompt="$ai-slop-cleaner remove duplicated router branches and lock behavior with regression tests before refactoring.",
        expected="Plan cleanup, preserve behavior, delete or simplify code, and prove it with targeted tests.",
        why="The request is maintenance cleanup with regression risk.",
    ),
    "best-practice-research": SkillExample(
        prompt="best-practice-research: check official docs and upstream examples before we choose the plugin packaging pattern.",
        expected="Gather primary-source guidance, compare options, and separate evidence from recommendation.",
        why="The request needs citation-backed best-practice research before implementation.",
    ),
    "autoresearch-goal": SkillExample(
        prompt="autoresearch-goal: keep researching AI agent memory practices until the evidence gaps are closed or logged.",
        expected="Run a durable research loop with critic checks, source gaps, and a stop or checkpoint condition.",
        why="The request is research that needs persistence and review, not a one-shot brief.",
    ),
    "performance-goal": SkillExample(
        prompt="performance-goal: benchmark recommendation latency, optimize hot paths safely, and prove no regressions.",
        expected="Create a measurement-led optimization loop with baseline, change, verification, and regression evidence.",
        why="The request is performance optimization and needs measured before/after proof.",
    ),
    "wiki": SkillExample(
        prompt="wiki: six of us keep re-answering the same questions in chat; help me stand up a wiki in Notion.",
        expected=(
            "Ask who reads and maintains it and what knowledge repeats, then propose one model with its breaking "
            "conditions, a skeleton, and seed pages, without claiming the store was created."
        ),
        why="The request is wiki construction for a shared audience, not a single note capture or connector execution.",
    ),
    "ask": SkillExample(
        prompt="ask: ask Claude as an external advisor to critique this plugin bridge plan before implementation.",
        expected="Prepare an advisor prompt, capture the response boundary, and summarize reusable critique.",
        why="The user wants outside review before committing to a direction.",
    ),
}


# The per-engine lifecycle ladder for the ULW consolidation (#954). The stage
# is an independent field, not a derivation of `compatibility_alias`: a retired
# engine keeps `compatibility_alias=True` so a stale workflow hint still
# resolves as a compatibility concern rather than a generic non-routable name.
SURFACE_LIFECYCLE_STAGES = ("canonical", "alias", "warning", "retired")


@dataclass(frozen=True)
class SurfaceExposure:
    name: str
    exposure: str
    projections: tuple[str, ...]
    install_visibility: bool
    docs_visibility: str
    preferred_usage: str
    compatibility_alias: bool = False
    lifecycle_stage: str = "canonical"
    target_home: str | None = None
    migration_release: str | None = None


@dataclass(frozen=True)
class HarnessDefinition:
    name: str
    purpose: str
    use_when: str
    required_inputs: tuple[str, ...]
    expected_outputs: tuple[str, ...]
    stop_conditions: tuple[str, ...]
    verification: tuple[str, ...]
    fallback: str
    artifact_events: tuple[str, ...]
    delegation_expectation: str
    privacy_default: str
    quality_tier: str = "evidence-gated"
    quality_bar: tuple[str, ...] = (
        "State the lane objective, required inputs, expected outputs, and stop condition before claiming completion.",
        "Record only metadata-safe evidence and leave unavailable delegation explicit.",
    )
    evidence_ladder: tuple[str, ...] = (
        "request_received",
        "lane_started",
        "evidence_recorded",
        "result_reported",
    )
    wrapper_actions: tuple[str, ...] = ("show_status",)
    overclaim_guards: tuple[str, ...] = (
        "Do not upgrade requested or prepared work into observed completion without runtime or wrapper evidence.",
    )


CODING_INTENTS = ("coding", "cleanup", "review", "planning", "diagnostics", "docs", "unknown")
CODING_INTENT_PRIORITY = ("cleanup", "review", "planning", "diagnostics", "docs", "coding")
CODING_INTENT_TERMS = {
    "cleanup": ("cleanup", "clean", "refactor", "deslop", "legacy", "리팩터링", "리팩토링", "레거시", "회귀 테스트"),
    "review": (
        "review",
        "audit",
        "critic",
        "critique",
        "release gate",
        "claim",
        "evidence boundary",
        "리뷰",
        "릴리즈 전",
        "릴리즈",
        "과장",
        "실제 코드",
        "실제로 뭐 했는지",
    ),
    "planning": (
        "plan",
        "planning",
        "strategy",
        "architecture",
        "design",
        "proposal",
        "triage",
        "issue to pr",
        "acceptance criteria",
        "verification command",
        "workflow",
        "pipeline",
        "handoff",
        "idea to deploy",
        "from idea to deploy",
        "plan to deploy",
        "cto loop",
        "roadmap",
        "launch",
        "deploy and monitor",
        "rollback",
        "계획",
        "기획",
        "조사",
        "재현 계획",
        "이슈",
        "pr로",
        "요구사항",
        "온보딩",
        "고객 피드백",
        "기능 요청",
        "고객사",
        "프로젝트별",
        "작업 허브",
        "상태와 다음 행동",
        "아이디어부터 배포",
        "기획부터 배포",
        "완제품 루프",
        "출시",
        "배포 모니터링",
        "롤백",
    ),
    "diagnostics": (
        "diagnose",
        "doctor",
        "debug",
        "health",
        "broken",
        "failing",
        "failure",
        "incident",
        "reproduce",
        "결제 실패",
        "실패",
        "버그",
        "장애",
        "진단",
        "재현",
    ),
    "docs": ("docs", "documentation", "readme", "guide", "wiki", "문서", "가이드", "운영자 가이드"),
    "coding": ("code", "implement", "build", "fix", "change", "modify", "add", "write", "구현", "수정", "추가", "변경", "고쳐", "만들"),
}
CODING_REVIEW_TERMS = (
    *CODING_INTENT_TERMS["review"],
    "risky",
    "risk",
    "migration",
    "security",
    "public api",
    "위험",
    "릴리즈",
)
_CODING_INTENT_BY_SKILL = {
    "ai-slop-cleaner": "cleanup",
    "code-review": "review",
    "context": "planning",
    "plan": "planning",
    "ralplan": "planning",
    "research-brief": "planning",
    "strategy-brief": "planning",
    "meeting-brief": "planning",
    "feedback-triage": "planning",
    "ops-review": "planning",
    "operating-rhythm": "planning",
    "report-package": "planning",
    "materials-package": "planning",
    "img-summary": "planning",
    "design-quality-gate": "planning",
    "frontend": "planning",
    "accessibility-audit": "planning",
    "visual-qa": "planning",
    "failure-signal-audit": "planning",
    "paper-learning": "planning",
    "long-document-reading": "planning",
    "source-finder": "planning",
    "workspace-audit": "planning",
    "production-audit": "planning",
    "verification-gate": "planning",
    "build-failure-triage": "planning",
    "agent-evaluation": "planning",
    "rules-distill": "planning",
    "codebase-onboarding": "planning",
    "codegraph-refresh": "planning",
    "context-budget-review": "planning",
    "security-safety-review": "planning",
    "application-threat-model": "planning",
    "automation-blueprint": "planning",
    "live-incident-response": "planning",
    "reliability-review": "planning",
    "idea-to-deploy": "planning",
    "cto-loop": "planning",
    "deploy-and-monitor": "planning",
    "loop": "planning",
    "ultraprocess": "planning",
    "best-practice-research": "planning",
    "research": "planning",
    "ultraqa": "diagnostics",
    "doctor": "diagnostics",
    "wiki": "docs",
}
_CODING_INTENT_BY_SKILL.update(
    {
        "github-issue-intake": "planning",
        "github-event-ops": "planning",
        "agent-board": "planning",
        "memory-new": "planning",
        "memory-sync": "planning",
        "gateway-intent-card": "planning",
        "executor-runtime-readiness": "planning",
        "deliverable-package": "planning",
        "voice-operator": "planning",
        "browser-operator": "planning",
        "workspace-file-operator": "planning",
        "command-operator": "planning",
        "connector-operator": "planning",
        "live-info-operator": "planning",
        "external-connector-readiness": "planning",
        "prompt-import-readiness": "planning",
        "physical-device-readiness": "planning",
        "content-operator": "planning",
        "media-input-operator": "planning",
        "data-analysis": "planning",
        "toolbelt-readiness": "planning",
        "harness-session-inventory": "planning",
        "ops-observability-card": "planning",
        "achievements": "planning",
        "agent-ops-review": "planning",
        "agent-debug": "planning",
        "failure-signal-audit": "planning",
        "instinct-ledger": "planning",
        "skill-scout": "planning",
        "skill-health": "planning",
        "workflow-learning": "planning",
    }
)


# The operator-surface family: every skill built by `_feature_surface_skill`
# carries these quality-bar lines and this safety rule. The Hermes body renders
# them once in `omh-routing/references/skill-rail-operator-surface.md` and keeps
# a one-line pointer; the definition (capability rows, portable projection,
# full contract) still holds them verbatim.
OPERATOR_SURFACE_QUALITY_BAR = (
    "Name the user-facing workflow objective, required context, next action, and stop condition.",
    "Separate prepared guidance from observed platform, runtime, connector, file, memory, or delivery evidence.",
    "Expose missing tools, credentials, targets, or observations as user-visible gaps.",
)
OPERATOR_SURFACE_SAFETY_RULE = (
    "Do not claim connector, gateway, runtime, file generation, memory mutation, or host automation evidence "
    "from prepared guidance."
)


def _feature_surface_skill(
    name: str,
    description: str,
    triggers: tuple[str, ...],
    use_when: str,
    *,
    category: str,
    phase: str,
    next_action: str,
    boundary: str,
    good_prompt: str,
    bad_prompt: str,
    expected_outputs: tuple[str, ...] | None = None,
    artifact_expectations: tuple[str, ...] | None = None,
    final_checklist: tuple[str, ...] | None = None,
    recovery_notes: tuple[str, ...] | None = None,
    extra_safety_rules: tuple[str, ...] = (),
    extra_quality_bar: tuple[str, ...] = (),
    extra_do_not_use_when: tuple[str, ...] = (),
    required_inputs: tuple[str, ...] | None = None,
    why_this_exists: str = "",
    do_not_use_when: tuple[str, ...] = (),
    good_expected: str = "",
    good_why: str = "",
    bad_expected: str = "",
    bad_why: str = "",
    situations: tuple[str, ...] = (),
    portable_overrides: Mapping[str, tuple[str, ...]] | None = None,
    portable_override_shadows: Mapping[str, str] | None = None,
) -> SkillDefinition:
    # `why_this_exists` and `do_not_use_when` replace the shape's generic Why
    # and its three generic Do-Not-Use lines for a skill that states its own;
    # `extra_do_not_use_when` still follows either set.
    return SkillDefinition(
        name,
        description,
        triggers,
        use_when,
        category=category,
        phase=phase,
        hermes_role="retained-operator",
        delegation_boundary="retained-catalog-intent",
        handoff_policy=(
            "Keep this as Hermes-facing orchestration guidance first. Prepare executor, connector, gateway, "
            "or host-runtime handoff only when the user accepts that next step and observed evidence can be recorded."
        ),
        required_inputs=required_inputs
        or ("user request", "target context", "delivery or status expectation", "known missing evidence"),
        expected_outputs=expected_outputs
        or (f"{name}/v1 card or guidance", "next action", "prepared-vs-observed boundary"),
        artifact_expectations=artifact_expectations
        or (f"{name}/v1 metadata-only runtime or wrapper card when recorded",),
        safety_rules=(
            boundary,
            OPERATOR_SURFACE_SAFETY_RULE,
            *extra_safety_rules,
        ),
        quality_tier="workflow-surface-gated",
        quality_bar=(
            *OPERATOR_SURFACE_QUALITY_BAR,
            *extra_quality_bar,
        ),
        why_this_exists=why_this_exists
        or (
            f"`{name}` exists so Hermes users can ask for this workflow in chat and get a structured, "
            "checkable answer instead of an improvised one."
        ),
        do_not_use_when=(
            *(
                do_not_use_when
                or (
                    "The request is already handled by a narrower explicit skill with stronger evidence.",
                    "The user asks OMH to secretly run external platforms, connectors, schedulers, file exports, or runtime agents.",
                    "The only safe answer is to ask for missing authority, credentials, target, or observed evidence first.",
                )
            ),
            *extra_do_not_use_when,
        ),
        good_example=SkillExample(
            prompt=good_prompt,
            expected=good_expected
            or f"Produce `{next_action}` with required context, wrapper actions, and not-evidence boundaries.",
            why=good_why or "The prompt names a real workflow surface that Hermes can orchestrate without hiding execution.",
        ),
        bad_example=SkillExample(
            prompt=bad_prompt,
            expected=bad_expected
            or "Report the missing observed evidence or authority instead of claiming the external step happened.",
            why=bad_why or "Prepared OMH guidance is not platform, runtime, connector, file, memory, or delivery evidence.",
        ),
        final_checklist=final_checklist or (),
        recovery_notes=recovery_notes or (),
        situations=situations,
        portable_overrides=portable_overrides or {},
        portable_override_shadows=portable_override_shadows or {},
    )
