from __future__ import annotations

from ..skills.catalog import omh_skill_display_name

from dataclasses import dataclass
import importlib.resources as resources
import json
from pathlib import Path
import re
import shlex
import shutil
from typing import Callable, Mapping, Sequence

from ..version import __version__
from ..capabilities.playbooks import playbook_capabilities
from ..capabilities.skills import skill_capabilities
from ..catalogs.roles import role_definitions, role_file_markdown
from ..command_path import (
    installed_command_path_check_plan,
    inspect_installed_command_path,
    path_check_kind,
)
from ..install.plugin_compat import compat_matrix_drift
from ..local_store import atomic_write_json, read_json_object_result, utc_now
from .drift import BudgetMetric, budget_metrics, drift_report
from .changelog import ChangelogError, MAX_CHANGELOG_BYTES, bound_release_body, extract_notes
from .release_notes import notes_metadata, read_bounded, read_notes
from .documentation_claims import DocumentationClaimReport, documentation_claims_report
from .release_identity import (
    RELEASE_EVIDENCE_BUNDLE_SCHEMA_V2,
    build_input_manifest,
    probe_source_identity,
)
from ..plugin_bundle.omh.awareness import (
    awareness_primer_payload,
    awareness_workflow_context_markdown,
)
# Re-exported under their old names; each limit and its history live in the bundle.
from ..plugin_bundle.omh import runtime_paths, turn_budget
from ..plugin_bundle.omh.turn_budget import (
    AWARENESS_PRIMER_CONTEXT_CHAR_LIMIT as AWARENESS_PRIMER_CONTEXT_CHAR_LIMIT,
    AWARENESS_PRIMER_MARKDOWN_CHAR_LIMIT as AWARENESS_PRIMER_MARKDOWN_CHAR_LIMIT,
    AWARENESS_WORKFLOW_CONTEXT_CHAR_LIMIT as AWARENESS_WORKFLOW_CONTEXT_CHAR_LIMIT,
    PRE_LLM_CALL_CONTEXT_CHAR_LIMIT as PRE_LLM_CALL_CONTEXT_CHAR_LIMIT,
    PRE_LLM_CALL_CONTEXT_FALLBACK_CHAR_LIMIT as PRE_LLM_CALL_CONTEXT_FALLBACK_CHAR_LIMIT,
    ROLE_CONTEXT_CHAR_LIMIT as ROLE_CONTEXT_CHAR_LIMIT,
)
from ..plugin_bundle.omh.tools.capability_tool import (
    standalone_playbook_capability_items,
    standalone_skill_capability_ids,
    standalone_skill_capability_items,
)
from ..parity import build_parity_matrix
from ..quality.chat_card_coverage import build_chat_card_coverage_demo
from ..quality.common_request_coverage import build_common_request_coverage_demo, common_request_coverage_errors
from ..quality.context_brief_coverage import build_context_brief_coverage_demo
from ..quality.grounded_score import build_grounded_score_demo
from ..quality.hermes_ux_quality import build_hermes_ux_quality_demo, hermes_ux_quality_errors
from ..quality.localized_chat_copy import build_localized_chat_copy_demo, localized_chat_copy_errors
from ..quality.native_skill_competition import (
    build_native_skill_competition_report,
    native_skill_competition_errors,
)
from ..quality.route_hint_alignment import build_route_hint_alignment_demo
from ..quality.router_fast_path import build_router_fast_path_demo, router_fast_path_errors
from ..quality.routing_precision import build_routing_precision_demo, routing_precision_errors
from ..release_smoke_core import Runner, bounded_text, expand_home, subprocess_runner
from ..skill_pack import builtin_skill_templates
from ..skills.catalog import builtin_definitions
from ..system.paths import OmhPaths
from ..use_cases import (
    USE_CASES,
    build_all_use_case_artifacts,
    demo_all_use_cases,
    replay_use_case_fixtures,
    use_case_readiness,
    validate_use_case_artifact,
)

from .release_selection import (
    COMMIT_SHA_RE as COMMIT_SHA_RE,
    RELEASE_ARCHIVE_APPROX_SIZE as RELEASE_ARCHIVE_APPROX_SIZE,
    RELEASE_ASSET_ROOT as RELEASE_ASSET_ROOT,
    RELEASE_CHANNELS as RELEASE_CHANNELS,
    RELEASE_CHANNEL_ALIASES as RELEASE_CHANNEL_ALIASES,
    RELEASE_WHEEL_APPROX_SIZE as RELEASE_WHEEL_APPROX_SIZE,
    RELEASE_WHEEL_VERSION_RE as RELEASE_WHEEL_VERSION_RE,
    REPOSITORY_ARCHIVE_ROOT as REPOSITORY_ARCHIVE_ROOT,
    REPOSITORY_URL as REPOSITORY_URL,
    ReleaseSelection as ReleaseSelection,
    missing_release_asset_hint as missing_release_asset_hint,
    normalize_release_channel as normalize_release_channel,
    package_url_for as package_url_for,
    release_artifact_note as release_artifact_note,
    release_from_direct_url as release_from_direct_url,
    release_tag_for as release_tag_for,
    release_wheel_name as release_wheel_name,
    repository_archive_url as repository_archive_url,
)
HERMES_SMOKE_SCHEMA = "hermes_release_smoke/v1"
RELEASE_CHECKLIST_SCHEMA = "release_readiness_checklist/v1"
INSTALLED_COMMAND_SMOKE_SCHEMA = "installed_omh_command_smoke/v1"
FIRST_USE_STATUS_SMOKE_SCHEMA = "first_use_status_smoke/v1"
SKILL_CONTENT_SMOKE_SCHEMA = "skill_content_smoke/v1"
PRODUCT_READINESS_SCHEMA = "omh_product_readiness/v1"
RELEASE_EVIDENCE_BUNDLE_SCHEMA = RELEASE_EVIDENCE_BUNDLE_SCHEMA_V2
RELEASE_VERSION_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)*(?:[-_+.]?[A-Za-z0-9][A-Za-z0-9._+-]*)?$")
DEFAULT_HERMES_TAP = "rlaope/oh-my-hermes"
DEFAULT_HERMES_SKILL = "oh-my-hermes"
DEFAULT_FIRST_USE_MESSAGE = "I want to safely add a feature to this repo"
INSTALL_PATHS = ("tap", "setup")
REPRESENTATIVE_CONTEXT_RAIL_SKILLS = (
    "img-summary",
    "frontend",
    "visual-qa",
    "loop",
    "ultrawork",
    "research",
    "materials-package",
)
ROUTER_CONTENT_MARKERS = ("OMH Awareness Primer", "img-summary", "Normal users should talk to Hermes Agent")
WORKFLOW_CONTEXT_MARKERS = (
    "Workflow Lane",
    "Shared product, routing, compatibility, and evidence rules",
    "Prepared OMH routing",
)
ROLE_CONTEXT_MARKERS = ("OMH Role Context", "OMH workflow-layer responsibility context", "prepared guidance only")
CONCEPTUAL_AWARENESS_SURFACES = ("request-to-handoff", "executor selection", "coding runtime handoff")
# The index and eager tool schemas are per-request budgets with no headroom.
# Update each limit with the change in its producer and the reason beside it.
# turn_budget.py owns the awareness, role and pre_llm_call budgets.
# The earlier measurements and rationales are available verbatim with
# `git show 82752c594:src/maintenance/release.py`.
#
# The full profile includes category headers and newline separators. Hermes
# limits each description to 60 characters in skills/skill_index.py.
# 13367 -> 13110: three index lines leave with `design-orchestration` (92),
# `design-quality-gate` (84) and `award-bar-score` (81), newlines included;
# measured from the producer; no headroom.
# 13110 -> 13190: one `terminal-theme` index line plus newline (+80), measured
# from the producer; no headroom.
SKILL_INDEX_CHAR_LIMIT = 13190
# The longest single skill line in that index. Every description is already cut
# to 60 characters, so what moves this is a longer skill name.
# 100 -> 99: same word-boundary cut as above, measured from the producer.
SKILL_INDEX_LINE_CHAR_LIMIT = 99
# The plugin bundle's registered tool schemas, 19 tools when the budget landed
# (20 with `omh_jev_ask`), serialized as JSON with
# sorted keys (`src/maintenance/per_turn_context.py`); `omh_todo` and `omh_loop`
# are the largest. This is the eager ceiling: all of it rides every request only
# when Hermes's `tools.tool_search.enabled` is `off`, or on a host without the
# bridge. Under the Hermes default (`auto`, an alias of `on`) every non-core
# plugin tool is deferrable (`tools/tool_search.py::is_deferrable_tool_name`),
# so a request carries a bounded listing entry per tool plus the schemas of the
# tools the model describes or calls.
# 65077 -> 65295: omh_dag adds opt-in `max_repair_cycles` (define) and `strategy` (repair) for bounded
# per-run repair budgets and strategy changes on stall (#3783): 5210 -> 5428 (+218), measured by
# per_turn_context.plugin_tool_schema_chars_by_tool(). No headroom.
# 65295 -> 65411: omh_dag adds opt-in `strict_checks` (define) so a criterion with no check is refused instead of
# linted (depth spike): 5428 -> 5544 (+116), measured by per_turn_context.plugin_tool_schema_chars_by_tool().
# 65411 -> 41876 (F7): twelve unused plugin tools retired (omh_search, omh_interact, omh_document_plan,
# omh_source_trust, omh_hud, omh_resume, omh_team, omh_recommend, omh_capabilities, omh_context, omh_probe,
# omh_route_answer), measured by per_turn_context.plugin_tool_schema_chars_by_tool(). No headroom.
PLUGIN_TOOL_SCHEMA_CHAR_LIMIT = 41876
# PRE_LLM_CALL_CONTEXT_CHAR_LIMIT, PRE_LLM_CALL_CONTEXT_FALLBACK_CHAR_LIMIT: moved with
# their history to src/plugin_bundle/omh/turn_budget.py; imported at the top of this file.
# Measure the full and standalone catalog sections separately, including
# separators. Each section has an exact total and a separate per-item cap.
# 553146 -> 553391: heretic's capability row gains the actual Heretic 2.x run,
# config-generator and held-out verification lines (+245); measured from the
# producer, only that row moved. No headroom.
# 553391 -> 556611: one `terminal-theme` capability row plus its separator
# (+3220), measured from the producer. No headroom.
FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT = 556611
FULL_CAPABILITY_SKILL_ITEM_CHAR_LIMIT = 9000
# 151107 -> 148173: the standalone rows of `design-orchestration` (982), `design-quality-gate` (979) and
# `award-bar-score` (967) leave with their separators; no other row moved. Measured from the producer.
# 148173 -> 149139: one 964-character standalone `terminal-theme` row plus separator (+966), measured from
# the producer; the file format stays in its on-demand reference.
STANDALONE_CAPABILITY_SKILL_SECTION_CHAR_LIMIT = 149139
STANDALONE_CAPABILITY_SKILL_ITEM_CHAR_LIMIT = 2200
# Only loaded skills bring their bodies into context. The full-profile limit
# covers the installation footprint. The structure lint ceiling bounds each
# individual load. Keep these separate from the per-request budgets above.
# Measure Python string lengths via skill_context_cost_payload() even though
# the payload calls this field `bytes`. Revisit the ceiling when a single
# additional ordinary lane member would no longer fit.
#
# Headroom policy: the ceiling is the producer-measured total at the time it
# was set (`FULL_PROFILE_SKILL_BODY_MEASURED_CHARS`) plus
# `FULL_PROFILE_SKILL_BODY_HEADROOM_PERCENT`, rounded UP to the next multiple
# of `FULL_PROFILE_SKILL_BODY_CEILING_STEP_CHARS`. `tests/test_efficiency.py`
# fails when the literal below is not that derivation. Why 10%: measured on
# 2026-09-24 the full profile is 130 bodies averaging 8,032 chars, and the
# largest additions this ledger records are about 14k -- the six `jev-*`
# bodies together (+14,456) and `live-incident-response` alone (about
# +12.5k). The resulting 105,820 chars hold about thirteen average bodies, so
# an ordinary skill does not need a raise, while a runaway pack -- twenty
# generated bodies, or one long section pasted into every body -- still
# fails. When it fails: re-measure with the full-profile
# skill_context_cost_payload() producer, set the measured constant to that
# value, apply the same policy, and write the reason here as one more
# `old -> new` line. Never raise the literal without moving the measurement.
# The measurement must come from the producer on the commit that sets it,
# and `tests/test_efficiency.py` holds it as a floor: the test fails when the
# producer reads below it, so an inflated measurement is visible and a change
# that shrinks the pack re-measures and re-derives in the same commit.
# 1450927 -> 1348078 (the ceiling 1600000 -> 1500000): universal progressive disclosure across all non-bespoke
# `omh-*` workflow skills moves heavy examples, sibling routing boundaries, and verbose input/output/artifact
# lists into `references/full-contract.md` while keeping all actionable counter-default rules (`Quality bar`,
# `Handoff policy`, `Safety rules`, `First Steps`, `Expert clarification questions`, upstream deferrals) inline
# (-200,979 bytes from 1,549,057 pre-change; repeated bytes also fell 95,280 -> 94,401). 1,348,078 plus 10%,
# rounded up to the next 50,000, is 1,500,000.
# 1348078 -> 1321698 (the ceiling stays 1500000): the Runtime Evidence tail drops its second
# `skill-common-rail.md` pointer (the Workflow Lane line already names the rail), and the 34
# operator-surface bodies replace their three shared quality-bar lines with one pointer to
# `omh-routing/references/skill-rail-operator-surface.md`. 1,321,698 plus 10%, rounded up to
# the next 50,000, is 1,500,000.
FULL_PROFILE_SKILL_BODY_MEASURED_CHARS = 1321698
FULL_PROFILE_SKILL_BODY_HEADROOM_PERCENT = 10
FULL_PROFILE_SKILL_BODY_CEILING_STEP_CHARS = 50000
FULL_PROFILE_SKILL_BODY_CHAR_LIMIT = 1500000
FULL_PROFILE_SKILL_BODY_REVIEWED_EXCEPTION_CHARS = 0
# Repeated bytes: characters of full-profile SKILL.md `##` sections that are
# byte-identical to the same section in another skill -- the second and later
# copies, the `repeated` figure the full-profile skill_context_cost_payload()
# producer reports (`src/skills/context_cost.py`). Shared text belongs once in
# a reference; every copy in a body is paid on every load of that body.
# Measured on 2026-09-24: 104,214 of 1,044,180 chars (9.98%). Across the #1844
# merge (d326252b^1 -> d326252b) the six `jev-*` skills moved it by +3,190.
#
# Why this is a ceiling and not a zero-slack ratchet: nearly all of these
# bytes are rail sections the renderer stamps on every body from shared
# inputs -- `## Workflow Lane` (one body per lane), and the shared lines of
# `## Completion Checklist`, `## Recovery Notes`, `## Do Not Use When`, and
# `## Runtime Evidence`. A new skill that joins an existing lane carries its
# own copy and its author cannot avoid it: rendering a copy of every ordinary
# catalog member (no artifact contracts, no progressive disclosure) with its
# skill-specific sections made unique adds a median of about 1,370 repeated
# chars and at most about 2,580 (re-read from the producer for the C2
# loadable-names change). A zero-slack figure would have made every new skill
# raise this constant, which is the churn the footprint ceiling above
# removes. So it takes the same policy: the measurement plus
# `FULL_PROFILE_SKILL_BODY_HEADROOM_PERCENT`, rounded UP to the next multiple
# of `FULL_PROFILE_SKILL_BODY_REPEATED_CEILING_STEP_CHARS` (10,000, about a
# tenth of the measurement). On that tree the producer reads 112,977; with
# `data-share-review` and `spend-gate` added it reads 113,986, so the 6,014
# chars left under 120,000 hold about four median lane members, while a
# renderer change that stamps one more shared sentence longer than about 41
# chars into every one of the 144 bodies, or a few skills that copy other
# skills' own sections, still fails.
#
# The measurement is also a floor: `tests/test_per_turn_budgets.py` fails when
# the producer reads below `FULL_PROFILE_SKILL_BODY_REPEATED_MEASURED_CHARS`,
# so a change that moves repeated text into references lowers the measurement
# and re-derives the ceiling in the same commit, and the slack it frees is not
# left to be spent later without review. The same test fails when one more
# worst-case ordinary member would not fit, which is the signal to re-measure
# and re-derive before the next skill needs a raise. Re-derive it the same way
# as the footprint and record the reason as one more `old -> new` line.
# `src/skills/duplicate_content.py` is not the producer: it reports repeats
# ACROSS surface kinds (primer, router snippet, body, reference), and today
# carries none that are not allowlisted.
# 117436 -> 116571 (the ceiling stays 130000): agent-debug states its own Why and Do Not Use When, and
# github-event-ops and github-issue-intake their own Completion Checklists, in place of the feature-surface
# defaults those bodies repeated (-865). 116,571 plus 10%, rounded up to the next 10,000, is still 130,000.
# 116571 -> 94049 (the ceiling 130000 -> 110000): the same lane line, whose sample of names was the same text in
# every lane mate. 94,049 plus 10%, rounded up to the next 10,000, is 110,000.
# 94049 -> 84569 (the ceiling 110000 -> 100000): the same one-line reply-voice rule, shorter in every section that
# repeats it. 84,569 plus 10%, rounded up to the next 10,000, is 100,000.
FULL_PROFILE_SKILL_BODY_REPEATED_MEASURED_CHARS = 84569
FULL_PROFILE_SKILL_BODY_REPEATED_CEILING_STEP_CHARS = 10000
FULL_PROFILE_SKILL_BODY_REPEATED_CHAR_LIMIT = 100000


@dataclass(frozen=True)
class HermesSmokeStep:
    name: str
    command: tuple[str, ...]
    phase: str
    mutates_profile: bool
    required: bool = True
    proof_boundary: str = ""

    def to_payload(self) -> dict[str, object]:
        return {
            "name": self.name,
            "command": list(self.command),
            "phase": self.phase,
            "mutates_profile": self.mutates_profile,
            "required": self.required,
            "proof_boundary": self.proof_boundary,
        }


@dataclass(frozen=True)
class ReleaseChecklistItem:
    item_id: str
    title: str
    command: str
    phase: str
    required: bool
    mutates_profile: bool
    evidence_required: str
    proof_boundary: str
    requires_release_authority: bool = False

    def to_payload(self) -> dict[str, object]:
        return _checklist_payload(
            self.item_id, self.title, self.command, self.phase, self.required, self.mutates_profile,
            self.evidence_required, self.proof_boundary, self.requires_release_authority,
        )


def _checklist_payload(
    item_id: str,
    title: str,
    command: str,
    phase: str,
    required: bool,
    mutates_profile: bool,
    evidence_required: str,
    proof_boundary: str,
    requires_release_authority: bool = False,
) -> dict[str, object]:
    return {
        "id": item_id,
        "title": title,
        "command": command,
        "phase": phase,
        "required": required,
        "observed": False,
        "mutates_profile": mutates_profile,
        "requires_release_authority": requires_release_authority,
        "evidence_required": evidence_required,
        "proof_boundary": proof_boundary,
    }


@dataclass(frozen=True)
class ReleaseQualityEvidence:
    skill_content: dict[str, object]
    parity: dict[str, object]
    grounded_score: dict[str, object]
    chat_cards: Mapping[str, object]
    route_hints: Mapping[str, object]
    context_briefs: dict[str, object]
    routing_precision: Mapping[str, object]
    native_competition: dict[str, object]
    localized_chat_copy: dict[str, object]
    router_fast_path: dict[str, object]
    common_request_coverage: Mapping[str, object]
    hermes_ux: dict[str, object]
    checklist: dict[str, object]
    documentation_claims: DocumentationClaimReport


def release_readiness_checklist(
    *,
    version: str = __version__,
    omh_command: str = "omh",
) -> dict[str, object]:
    release_version = _normalize_release_version(version)
    tag = f"v{release_version}"
    wheel = f"dist/oh_my_hermes-{release_version}-py3-none-any.whl"
    omh_display = _shell_word(omh_command or "omh")
    # The required checks below leave the operator's profile untouched.
    # The live smoke, publication and machine sync declare their own authority.
    checks = (
        (
            "local-quality", "unit_tests", "Run the full unittest suite",
            "PYTHONPATH=tests uv run python -m unittest discover -s tests -v",
            "All tests pass locally or in CI.",
            "Unit tests prove local contracts only; they do not prove Hermes loaded the installed skills.",
        ),
        (
            "contract-quality", "plugin_compat_matrix", "Verify bundled plugin Hermes compatibility",
            "PYTHONPATH=tests uv run python -m unittest tests.test_plugin_distribution.PluginHermesAdmissionTests -v",
            "The declared range and tested matrix agree; admission rejects unsupported hosts and admits supported hosts.",
            "Real-host tests require Hermes; a skipped host fixture is not runtime loading evidence.",
        ),
        (
            "local-quality", "compileall", "Compile Python sources",
            "uv run python -m compileall -q src tests",
            "compileall exits successfully.",
            "Syntax/import compilation is local source evidence only.",
        ),
        (
            "contract-quality", "docs_workflows_check", "Check generated workflow docs",
            "uv run python -m omh.cli docs workflows --check",
            "Generated workflow docs match catalog data.",
            "This proves generated references are in sync, not that Hermes selected a workflow in chat.",
        ),
        (
            "contract-quality", "harness_validate", "Validate harness catalog contracts",
            "uv run python -m omh.cli harness validate",
            "Harness catalog validation exits successfully.",
            "Harness validation proves local schemas and metadata, not runtime execution.",
        ),
        (
            "contract-quality", "documentation_claims", "Audit enrolled documentation claims",
            "uv run python -m omh.cli docs claims --check --json",
            "Selected deterministic claims are supported in an observed documentation_claim_audit/v1 report.",
            "This checklist prepares the command, not its result. Generated drift is separate evidence; optional model judgments never block release.",
        ),
        (
            "contract-quality", "documentation_navigation", "Check public documentation structure",
            "uv run python -m omh.cli docs navigation --check",
            "Every in-scope page is reachable from a declared root or classified with a reason, every local target resolves, and navigation roots are unique, in an observed documentation_navigation_audit/v1 report.",
            "Structure only. A reachable page is not evidence that its content is current or usable, and this is a separate evidence class from generated-artifact equality and from the semantic claim audit.",
        ),
        (
            "local-quality", "source_checkout_command_smoke", "Check source-checkout console command importability",
            'uv run --no-editable omh recommend "risky refactor" --limit 1 --json',
            "The source checkout can build/install the package non-editably and run the `omh` console script.",
            "This proves console-script importability for the local checkout only; it does not prove Hermes chat visibility, plugin load, executor work, review, CI, merge, or delivery.",
        ),
        (
            "contract-quality", "use_case_demo_cards", "Check G1-G10 use-case demo cards",
            "uv run python -m omh.cli cases demo --all --json",
            "Use-case demo card collection renders all ten G1-G10 cards with route, action, wrapper card, and evidence boundary metadata.",
            "Use-case demo cards prove wrapper-renderable projections only; they do not prove cron, connector, file, memory, executor, review, CI, merge, or delivery work happened.",
        ),
        (
            "contract-quality", "use_case_artifact_bundle", "Check G1-G10 use-case artifact bundle",
            "uv run python -m omh.cli cases artifact --all --json",
            "Use-case artifact bundle renders all ten G1-G10 prepared artifacts with route, operator-step, proof-surface, wrapper-card, and evidence-boundary metadata.",
            "Use-case artifacts prove prepared runbook projection only; they do not prove runtime execution, connector invocation, delivery, file generation, memory mutation, executor dispatch, review, CI, merge, or billing evidence.",
        ),
        (
            "contract-quality", "use_case_replay", "Replay G1-G10 natural-language use-case fixtures",
            "uv run python -m omh.cli cases replay --json",
            "Use-case replay passes deterministic English and Korean operator fixtures for every G1-G10 application case.",
            "Use-case replay proves deterministic recommendation routing for synthetic fixtures only; it does not prove live Hermes chat behavior or any runtime execution.",
        ),
        (
            "contract-quality", "use_case_readiness", "Check G1-G10 use-case readiness rollup",
            "uv run python -m omh.cli cases readiness --json",
            "Use-case readiness reports catalog, demo-card, artifact-bundle, and replay gates as passing while separating optional local artifact-store state.",
            "Use-case readiness proves deterministic local use-case contracts only; it does not prove live Hermes chat behavior, connector work, executor work, review, CI, merge, delivery, or billing evidence.",
        ),
        (
            "contract-quality", "grounded_score", "Check grounded routing score",
            "uv run python -m omh.cli demo grounded-score --json",
            "Grounded score reports every representative operator scenario at 10/10.",
            "Grounded score proves deterministic local route, response-kind, next-action, playbook, and boundary checks only; it does not prove live Hermes chat rendering, executor work, review, CI, merge, delivery, or plugin-load evidence.",
        ),
        (
            "contract-quality", "chat_card_coverage", "Check wrapper chat card coverage",
            "uv run python -m omh.cli demo chat-card-coverage --json",
            "Chat card coverage reports all dedicated workflow cards passing with generic ack count 0.",
            "Chat card coverage proves deterministic local wrapper-card contracts only; it does not prove live Hermes chat rendering, platform delivery, executor work, review, CI, merge, or plugin-load evidence.",
        ),
        (
            "contract-quality", "route_hint_alignment", "Check route and awareness hint alignment",
            "uv run python -m omh.cli demo route-hint-alignment --json",
            "Route hint alignment reports every representative grounded-score and chat-card scenario with a primary plugin awareness hint that matches the selected workflow.",
            "Route hint alignment proves deterministic local router/hint agreement only; it does not prove live Hermes chat rendering, platform delivery, executor work, review, CI, merge, or plugin-load evidence.",
        ),
        (
            "contract-quality", "context_brief_coverage", "Check Hermes context brief coverage",
            "uv run python -m omh.cli demo context-brief-coverage --json",
            "Context brief coverage reports every representative first-turn context case with metadata-only OMH mental model, route hint or picker hint, generic-tool checkpoint, and evidence boundary.",
            "Context brief coverage proves deterministic local Hermes-facing context only; it does not prove live Hermes chat rendering, plugin load, platform delivery, generic tool invocation, executor work, review, CI, merge, or delivery.",
        ),
        (
            "contract-quality", "routing_precision", "Check routing precision boundaries",
            "uv run python -m omh.cli demo routing-precision --json",
            "Routing precision reports ordinary direct-answer and file-lookup prompts with overroute count 0, plus expected OMH prompts with missed intervention count 0.",
            "Routing precision proves deterministic local over-intervention and missed-intervention guards only; it does not prove live Hermes chat rendering, platform delivery, source retrieval, file inspection, executor work, review, CI, merge, or plugin-load evidence.",
        ),
        (
            "contract-quality", "native_competition", "Check native-skill competition boundaries",
            "uv run python -m omh.cli demo native-competition --json",
            "Native competition reports all generated-frontmatter pairwise cases passing with no ties.",
            "Native competition is a deterministic local lexical heuristic; it does not prove live Hermes picker ranking or installed native inventory.",
        ),
        (
            "contract-quality", "localized_chat_copy", "Check localized chat-card framing",
            "uv run python -m omh.cli demo localized-chat-copy --json",
            "Localized chat copy reports common non-English operator prompts with expected locale, card kind, next action, and no English catalog fallback.",
            "Localized chat copy proves deterministic local copy framing only; it does not prove live Hermes chat rendering, translation service quality, platform delivery, source retrieval, executor work, review, CI, merge, or plugin-load evidence.",
        ),
        (
            "contract-quality", "router_fast_path", "Check router fast-path quality",
            "uv run python -m omh.cli demo router-fast-path --json",
            "Router fast-path quality reports high-frequency chat turns with explicit fast-path markers and no route or next-action drift.",
            "Router fast-path quality proves deterministic local fast-path route markers only; it does not prove wall-clock latency, live Hermes chat rendering, platform delivery, executor work, review, CI, merge, or plugin-load evidence.",
        ),
        (
            "contract-quality", "common_request_coverage", "Check common Hermes-agent request coverage",
            "uv run python -m omh.cli demo common-request-coverage --json",
            "Common request coverage reports the curated ordinary Hermes-agent request corpus at or above the 95% target.",
            "Common request coverage proves deterministic local routing breadth only; it does not prove live Hermes chat rendering, external plugin telemetry, connector work, executor work, review, CI, merge, delivery, or market-share evidence.",
        ),
        (
            "contract-quality", "hermes_ux_quality", "Check Hermes-facing UX quality rollup",
            "uv run python -m omh.cli demo hermes-ux-quality --json",
            "Hermes UX quality reports routing score, dedicated chat-card coverage, route-hint alignment, context-brief coverage, routing precision, native-skill competition, localized chat copy, router fast-path quality, and common request coverage as passing in one user-facing rollup.",
            "Hermes UX quality proves deterministic local routing, card, hint, context, precision, native-competition, localized-copy, fast-path, and common-request contracts only; it does not prove live Hermes chat rendering, picker ranking, platform delivery, plugin load, generic tool invocation, executor work, review, CI, merge, or delivery.",
        ),
        (
            "contract-quality", "product_readiness", "Check product readiness rollup",
            f"{omh_display} release product-readiness --version {release_version} --json",
            "Product readiness reports skill-content, G1-G10 use-case, grounded score, wrapper chat card coverage, route hint alignment, context brief coverage, routing precision, native-skill competition, localized chat copy, router fast-path quality, common request coverage, Hermes UX quality, parity, and release checklist gates as passing.",
            "Product readiness proves deterministic local package and product contracts only; it does not prove live Hermes chat behavior, connector work, executor work, review, CI, merge, delivery, or billing evidence.",
        ),
        (
            "evidence-packaging", "release_evidence_bundle", "Write the local release evidence bundle",
            f"{omh_display} release evidence-bundle --version {release_version} --write --json",
            "A local `omh_release_evidence_bundle/v2` artifact is written with checklist, product readiness, skill content, use-case readiness, grounded score, chat card coverage, route hint alignment, context brief coverage, routing precision, native-skill competition, localized chat copy, router fast-path quality, common request coverage, Hermes UX quality, and parity snapshots.",
            "The evidence bundle packages local deterministic evidence only; it is not live Hermes runtime use, connector execution, executor dispatch, review, CI, merge, delivery, or release publication evidence.",
        ),
        (
            "install-plan", "stable_install_dry_run", "Dry-run stable install metadata",
            (
                "uv run python -m omh.cli --omh-home /tmp/omh-smoke --hermes-home /tmp/hermes-smoke "
                f"install --dry-run --channel stable --version {release_version}"
            ),
            "Dry-run payload names the stable channel, version, source ref, and package URL.",
            "Dry-run install is not evidence that files were written or Hermes reloaded.",
        ),
        (
            "install-plan", "stable_setup_dry_run", "Dry-run stable setup metadata",
            (
                "uv run python -m omh.cli --omh-home /tmp/omh-smoke --hermes-home /tmp/hermes-smoke "
                f"setup --dry-run --channel stable --version {release_version}"
            ),
            "Dry-run setup shows the managed skill and Hermes registration plan.",
            "Dry-run setup does not mutate Hermes and is not native runtime-load evidence.",
        ),
        (
            "local-quality", "probe_smoke", "Run local capability probe",
            "uv run python -m omh.cli --omh-home /tmp/omh-smoke --hermes-home /tmp/hermes-smoke probe",
            "Capability probe exits successfully.",
            "Probe output is local capability evidence, not observed Hermes chat behavior.",
        ),
        (
            "release-smoke", "release_smoke_plan", "Render Hermes release smoke plan",
            "uv run python -m omh.cli release hermes-smoke",
            "Release smoke plan renders with plan-only evidence boundaries.",
            "Plan mode does not touch the current Hermes profile.",
        ),
        (
            "installed-command", "installed_command_path", "Check installed omh command is on PATH",
            f"command -v {omh_display}",
            "The shell resolves the installed OMH command before any nested smoke uses it.",
            "PATH resolution proves command discoverability only; it does not prove console-script importability.",
        ),
        (
            "installed-command", "installed_command_help", "Check installed omh command help",
            f"{omh_display} --help",
            "Installed command prints help successfully.",
            "This proves console-script importability only.",
        ),
        (
            "installed-command", "skill_content_smoke", "Check installed command package skill content",
            f"{omh_display} release skill-content-smoke --json",
            "Skill content smoke reports ok=true for router awareness, generated workflow context rails, bundled role context, all-skill awareness lane coverage, full capability manifest context, playbook capability context, standalone plugin capability fallback coverage, G1-G10 use-case demo cards, G1-G10 use-case artifact bundles, G1-G10 natural-language use-case replay, bounded prompt context budgets, and bounded capability payload budgets.",
            "This proves the installed OMH command package can render expected skill guidance; it does not prove Hermes loaded or selected it in chat.",
        ),
        (
            "installed-command", "installed_command_smoke", "Observe installed command smoke without Hermes mutation",
            (
                f"{omh_display} --omh-home /tmp/omh-smoke --hermes-home /tmp/hermes-smoke "
                f"release hermes-smoke --install-path setup --omh-command {omh_display} --include-command-smoke"
            ),
            "Nested installed_command_smoke is mode=live, observed=true, ok=true, and includes installed skill content smoke.",
            "This observes the installed OMH command path and generated skill guidance while keeping the outer Hermes profile smoke plan-only.",
        ),
        (
            "package-build", "build_artifacts", "Build sdist and wheel",
            "uv build",
            "sdist and wheel are built without packaging warnings or errors.",
            "Build output proves package construction, not install success.",
        ),
        (
            "package-build", "wheel_install", "Install the built wheel into an isolated venv",
            (
                "python3 -m venv /tmp/omh-wheel-smoke && "
                f"/tmp/omh-wheel-smoke/bin/python -m pip install --upgrade {wheel}"
            ),
            "The isolated venv installs the built wheel successfully.",
            "Wheel install is isolated package evidence, not target Hermes profile evidence.",
        ),
        (
            "package-build", "wheel_command_smoke", "Run the wheel-installed command smoke",
            (
                "/tmp/omh-wheel-smoke/bin/omh --omh-home /tmp/omh-wheel-home --hermes-home /tmp/hermes-wheel-home "
                "release hermes-smoke --install-path setup --omh-command /tmp/omh-wheel-smoke/bin/omh --include-command-smoke"
            ),
            "Wheel-installed command smoke reports nested installed_command_smoke ok=true.",
            "This still does not mutate a real Hermes profile.",
        ),
        (
            "package-build", "wheel_setup_dry_run", "Run wheel-installed setup dry-run for the stable release",
            (
                "/tmp/omh-wheel-smoke/bin/omh --omh-home /tmp/omh-wheel-home --hermes-home /tmp/hermes-wheel-home "
                f"setup --dry-run --channel stable --version {release_version}"
            ),
            "Wheel-installed setup dry-run renders the stable bootstrap plan successfully.",
            "The setup dry-run does not install skills, reload Hermes, or mutate a target profile.",
        ),
        (
            "installer", "installer_smoke", "Run the install.sh smoke in an isolated temp home",
            f"{omh_display} release install-smoke --live --repo-root \"$PWD\" --install-script \"$PWD/install.sh\"",
            "install_script_smoke reports ok=true after install.sh creates a temp venv/bin command without running setup or doctor, then proves the installed command can render release smoke.",
            "Install script smoke mutates only its isolated temp HOME/venv/bin unless --work-dir points elsewhere; it is not live Hermes runtime-use evidence.",
        ),
    )
    items = [
        _checklist_payload(item_id, title, command, phase, True, False, evidence, boundary)
        for phase, item_id, title, command, evidence, boundary in checks
    ]
    items.extend((
        _checklist_payload(
            "live_tap_smoke",
            "Run exactly one live Hermes tap smoke before tagging",
            f"{omh_display} release hermes-smoke --live --install-path tap --target-confirmed",
            "manual-release-candidate",
            True,
            True,
            "Hermes CLI install/list/check/inspect commands succeed for the target profile.",
            "This mutates the target Hermes profile and still does not prove later chat selection without wrapper evidence.",
            True,
        ),
        _checklist_payload(
            "tag_and_publish",
            "Tag and publish only after all required evidence is attached",
            f'git tag -a {tag} -m "Release {tag}" && git push origin {tag}',
            "release-authority",
            False,
            False,
            "Maintainer explicitly approves tag/release publication after local and live evidence are recorded.",
            "This checklist does not create tags, GitHub releases, or production artifacts by itself.",
            True,
        ),
        _checklist_payload(
            "machine_sync_after_cut",
            "Sync each machine to the published release and confirm the version it reports",
            f"{omh_display} update && {omh_display} --version && {omh_display} doctor",
            "post-release-sync",
            False,
            True,
            (
                f"The installed command reports {release_version}, doctor passes, and the OMH TUI banner (bare `omh`) "
                f"shows v{release_version} once it is reopened."
            ),
            (
                "Tagging and publishing move the tag and the package registries only; no installed machine changes until it "
                "updates itself. Every version an operator sees -- `omh --version`, the plugin manifest, and the OMH TUI "
                "banner -- is the installed version, never the newest published tag. Never hand-copy files into "
                "~/.hermes/plugins to close the gap: that drifts from the install manifests and makes the next update "
                "refuse."
            ),
        ),
    ))
    return {
        "schema_version": RELEASE_CHECKLIST_SCHEMA,
        "mode": "plan",
        "ok": True,
        "observed": False,
        "version": release_version,
        "tag": tag,
        "proof_boundary": (
            "This checklist is a deterministic release plan. It does not run commands, create tags, publish GitHub releases, "
            "or prove Hermes runtime use until the listed evidence is observed separately."
        ),
        "items": items,
        "required_item_count": sum(1 for item in items if item["required"]),
        "manual_authority_item_count": sum(1 for item in items if item["requires_release_authority"]),
        "recommended_next_action": (
            "Run the required local gates, record one live Hermes smoke from the target profile, then request explicit "
            "release authority before tagging or publishing."
        ),
    }


def product_readiness_report(
    *,
    version: str = __version__,
    omh_command: str = "omh",
    paths: OmhPaths | None = None,
) -> dict[str, object]:
    release_version = _normalize_release_version(version)
    resolved_paths = paths or OmhPaths(omh_home=Path("~/.omh").expanduser(), hermes_home=Path("~/.hermes").expanduser())
    evidence = _build_release_quality_evidence(release_version=release_version, omh_command=omh_command)
    return _product_readiness_report_from_evidence(
        release_version=release_version,
        omh_command=omh_command,
        evidence=evidence,
        paths=resolved_paths,
    )


def _build_release_quality_evidence(*, release_version: str, omh_command: str) -> ReleaseQualityEvidence:
    skill_content = skill_content_smoke()
    parity = build_parity_matrix()
    grounded_score = build_grounded_score_demo()
    chat_cards = build_chat_card_coverage_demo()
    route_hints = build_route_hint_alignment_demo(
        grounded_score=grounded_score,
        chat_card_coverage=chat_cards,
    )
    context_briefs = build_context_brief_coverage_demo()
    routing_precision = build_routing_precision_demo()
    native_competition = build_native_skill_competition_report()
    localized_chat_copy = build_localized_chat_copy_demo()
    router_fast_path = build_router_fast_path_demo()
    common_request_coverage = build_common_request_coverage_demo()
    hermes_ux = build_hermes_ux_quality_demo(
        grounded_score=grounded_score,
        chat_card_coverage=chat_cards,
        route_hint_alignment=route_hints,
        context_brief_coverage=context_briefs,
        routing_precision=routing_precision,
        native_competition=native_competition,
        localized_chat_copy=localized_chat_copy,
        router_fast_path=router_fast_path,
        common_request_coverage=common_request_coverage,
    )
    checklist = release_readiness_checklist(version=release_version, omh_command=omh_command)
    return ReleaseQualityEvidence(
        skill_content=skill_content,
        parity=parity,
        grounded_score=grounded_score,
        chat_cards=chat_cards,
        route_hints=route_hints,
        context_briefs=context_briefs,
        routing_precision=routing_precision,
        native_competition=native_competition,
        localized_chat_copy=localized_chat_copy,
        router_fast_path=router_fast_path,
        common_request_coverage=common_request_coverage,
        hermes_ux=hermes_ux,
        checklist=checklist,
        documentation_claims=documentation_claims_report(),
    )


def _product_readiness_report_from_evidence(
    *,
    release_version: str,
    omh_command: str,
    evidence: ReleaseQualityEvidence,
    paths: OmhPaths,
) -> dict[str, object]:
    omh_display = _shell_word(omh_command)
    skill_content = evidence.skill_content
    parity = evidence.parity
    grounded_score = evidence.grounded_score
    chat_cards = evidence.chat_cards
    route_hints = evidence.route_hints
    context_briefs = evidence.context_briefs
    routing_precision = evidence.routing_precision
    native_competition = evidence.native_competition
    localized_chat_copy = evidence.localized_chat_copy
    router_fast_path = evidence.router_fast_path
    common_request_coverage = evidence.common_request_coverage
    hermes_ux = evidence.hermes_ux
    checklist = evidence.checklist
    use_case_readiness_payload = use_case_readiness(paths)
    use_case_readiness_failures = _blocking_gate_messages(use_case_readiness_payload)
    use_case_readiness_warnings = _warning_gate_messages(use_case_readiness_payload)
    local_store_status = _release_local_store_status(use_case_readiness_payload)

    checklist_items = checklist.get("items", [])
    checklist_ids = {
        str(item.get("id"))
        for item in checklist_items
        if isinstance(item, dict) and item.get("id")
    }
    required_checklist_ids = {
        "unit_tests",
        "plugin_compat_matrix",
        "docs_workflows_check",
        "documentation_claims",
        "harness_validate",
        "skill_content_smoke",
        "use_case_readiness",
        "grounded_score",
        "chat_card_coverage",
        "route_hint_alignment",
        "context_brief_coverage",
        "routing_precision",
        "native_competition",
        "localized_chat_copy",
        "router_fast_path",
        "common_request_coverage",
        "hermes_ux_quality",
        "product_readiness",
        "release_evidence_bundle",
        "installed_command_smoke",
        "installer_smoke",
        "live_tap_smoke",
    }
    missing_checklist_ids = sorted(required_checklist_ids - checklist_ids)

    parity_summary = parity.get("summary", {}) if isinstance(parity.get("summary"), dict) else {}
    parity_errors = []
    for status_key in ("partial", "planned", "deferred"):
        count = int(parity_summary.get(status_key, 0) or 0)
        if count:
            parity_errors.append(f"{status_key}: {count}")

    grounded_score_errors = _grounded_score_errors(grounded_score)
    chat_card_summary = chat_cards.get("summary", {}) if isinstance(chat_cards.get("summary"), Mapping) else {}
    chat_card_errors = _chat_card_coverage_errors(chat_cards)
    route_hint_summary = route_hints.get("summary", {}) if isinstance(route_hints.get("summary"), Mapping) else {}
    route_hint_errors = _route_hint_alignment_errors(route_hints)
    context_brief_summary = (
        context_briefs.get("summary", {}) if isinstance(context_briefs.get("summary"), Mapping) else {}
    )
    context_brief_errors = _context_brief_coverage_errors(context_briefs)
    routing_precision_summary = (
        routing_precision.get("summary", {}) if isinstance(routing_precision.get("summary"), Mapping) else {}
    )
    routing_precision_gate_errors = routing_precision_errors(routing_precision)
    native_competition_gate_errors = native_skill_competition_errors(native_competition)
    localized_chat_copy_summary = (
        localized_chat_copy.get("summary", {}) if isinstance(localized_chat_copy.get("summary"), Mapping) else {}
    )
    localized_chat_copy_gate_errors = localized_chat_copy_errors(localized_chat_copy)
    router_fast_path_summary = (
        router_fast_path.get("summary", {}) if isinstance(router_fast_path.get("summary"), Mapping) else {}
    )
    router_fast_path_gate_errors = router_fast_path_errors(router_fast_path)
    common_request_summary = (
        common_request_coverage.get("summary", {})
        if isinstance(common_request_coverage.get("summary"), Mapping)
        else {}
    )
    common_request_gate_errors = common_request_coverage_errors(common_request_coverage)
    hermes_ux_summary = hermes_ux.get("summary", {}) if isinstance(hermes_ux.get("summary"), Mapping) else {}
    hermes_ux_errors = hermes_ux_quality_errors(hermes_ux)
    plugin_compat_errors = compat_matrix_drift()
    gates = [
        _product_readiness_gate(
            "plugin_compat_matrix",
            "Bundled plugin Hermes compatibility matrix",
            "passed" if not plugin_compat_errors else "failed",
            True,
            "Declared runtime range compared with named tested-host entries.",
            "PYTHONPATH=tests uv run python -m unittest tests.test_plugin_distribution.PluginHermesAdmissionTests -v",
            plugin_compat_errors,
            [],
            "Local release-contract coherence only; this check does not observe Hermes loading or invocation.",
        ),
        _product_readiness_gate(
            "skill_content",
            "Installed package skill content",
            "passed" if skill_content.get("ok") else "failed",
            True,
            (
                f"{skill_content.get('skill_count')} skill surface(s), "
                f"{skill_content.get('checked_marker_count')} marker(s), "
                f"{len(skill_content.get('failed_checks', [])) if isinstance(skill_content.get('failed_checks'), list) else 0} failed marker(s)"
            ),
            "omh release skill-content-smoke --json",
            _skill_content_product_errors(skill_content),
            [],
            str(skill_content.get("proof_boundary", "")),
        ),
        _product_readiness_gate(
            "use_cases",
            "G1-G10 application use cases",
            "passed" if use_case_readiness_payload.get("blocking_failures") == 0 else "failed",
            True,
            (
                f"score {use_case_readiness_payload.get('score')}/100; "
                f"blocking {use_case_readiness_payload.get('blocking_failures')}; "
                f"warnings {use_case_readiness_payload.get('warning_count')}; "
                f"local artifact store {local_store_status}"
            ),
            "omh cases readiness --json",
            use_case_readiness_failures,
            use_case_readiness_warnings,
            str(use_case_readiness_payload.get("boundary", "")),
        ),
        _product_readiness_gate(
            "grounded_score",
            "Grounded routing score",
            "passed" if not grounded_score_errors else "failed",
            True,
            _grounded_score_summary_text(grounded_score),
            "omh demo grounded-score --json",
            grounded_score_errors,
            [],
            str(grounded_score.get("claim_boundary", "")),
        ),
        _product_readiness_gate(
            "chat_card_coverage",
            "Wrapper chat card coverage",
            "passed" if not chat_card_errors else "failed",
            True,
            (
                f"{chat_card_summary.get('passing_count', 0)}/{chat_card_summary.get('case_count', 0)} "
                f"dedicated workflow cards; generic ack {chat_card_summary.get('generic_ack_count', 0)}"
            ),
            "omh demo chat-card-coverage --json",
            chat_card_errors,
            [],
            str(chat_cards.get("claim_boundary", "")),
        ),
        _product_readiness_gate(
            "route_hint_alignment",
            "Route and awareness hint alignment",
            "passed" if not route_hint_errors else "failed",
            True,
            (
                f"{route_hint_summary.get('aligned_count', 0)}/{route_hint_summary.get('case_count', 0)} "
                f"route hints aligned; missing {route_hint_summary.get('missing_hint_count', 0)}; "
                f"mismatches {route_hint_summary.get('mismatch_count', 0)}"
            ),
            "omh demo route-hint-alignment --json",
            route_hint_errors,
            [],
            str(route_hints.get("claim_boundary", "")),
        ),
        _product_readiness_gate(
            "context_brief_coverage",
            "Hermes context brief coverage",
            "passed" if not context_brief_errors else "failed",
            True,
            (
                f"{context_brief_summary.get('passing_count', 0)}/{context_brief_summary.get('case_count', 0)} "
                f"context brief cases passing; route hints {context_brief_summary.get('route_hint_count', 0)}; "
                f"catalog picker hints {context_brief_summary.get('catalog_question_count', 0)}"
            ),
            "omh demo context-brief-coverage --json",
            context_brief_errors,
            [],
            str(context_briefs.get("claim_boundary", "")),
        ),
        _product_readiness_gate(
            "routing_precision",
            "Routing precision boundaries",
            "passed" if not routing_precision_gate_errors else "failed",
            True,
            (
                f"{routing_precision_summary.get('passing_count', 0)}/{routing_precision_summary.get('case_count', 0)} "
                f"negative-control cases; "
                f"{routing_precision_summary.get('intervention_passing_count', 0)}/"
                f"{routing_precision_summary.get('intervention_case_count', 0)} interventions; "
                f"overroutes {routing_precision_summary.get('overroute_count', 0)}; "
                f"catalog pickers {routing_precision_summary.get('catalog_picker_count', 0)}; "
                f"generic ack {routing_precision_summary.get('generic_ack_count', 0)}; "
                f"missed interventions {routing_precision_summary.get('missed_intervention_count', 0)}"
            ),
            "omh demo routing-precision --json",
            routing_precision_gate_errors,
            [],
            str(routing_precision.get("claim_boundary", "")),
        ),
        _product_readiness_gate(
            "native_competition",
            "Native skill competition",
            "passed" if not native_competition_gate_errors else "failed",
            True,
            (
                f"{native_competition.get('passed_count', 0)}/{native_competition.get('case_count', 0)} "
                "generated-frontmatter comparisons passing"
            ),
            "omh demo native-competition --json",
            native_competition_gate_errors,
            [],
            str(native_competition.get("claim_boundary", "")),
        ),
        _product_readiness_gate(
            "localized_chat_copy",
            "Localized chat-card framing",
            "passed" if not localized_chat_copy_gate_errors else "failed",
            True,
            (
                f"{localized_chat_copy_summary.get('passing_count', 0)}/"
                f"{localized_chat_copy_summary.get('case_count', 0)} localized card cases; "
                f"locales {localized_chat_copy_summary.get('locale_count', 0)}"
            ),
            "omh demo localized-chat-copy --json",
            localized_chat_copy_gate_errors,
            [],
            str(localized_chat_copy.get("claim_boundary", "")),
        ),
        _product_readiness_gate(
            "router_fast_path",
            "Router fast-path quality",
            "passed" if not router_fast_path_gate_errors else "failed",
            True,
            (
                f"{router_fast_path_summary.get('passing_count', 0)}/"
                f"{router_fast_path_summary.get('case_count', 0)} fast-path cases; "
                f"missing markers {router_fast_path_summary.get('missing_marker_count', 0)}; "
                f"route mismatches {router_fast_path_summary.get('route_mismatch_count', 0)}"
            ),
            "omh demo router-fast-path --json",
            router_fast_path_gate_errors,
            [],
            str(router_fast_path.get("claim_boundary", "")),
        ),
        _product_readiness_gate(
            "common_request_coverage",
            "Common Hermes-agent request coverage",
            "passed" if not common_request_gate_errors else "failed",
            True,
            (
                f"{common_request_summary.get('passing_count', 0)}/"
                f"{common_request_summary.get('case_count', 0)} common request cases; "
                f"coverage {common_request_summary.get('coverage_percent', 0)}%; "
                f"target {common_request_coverage.get('target_percent', 0)}%; "
                f"generic ack {common_request_summary.get('generic_ack_count', 0)}; "
                f"popular plugin families {common_request_summary.get('popular_plugin_covered_family_count', 0)}/"
                f"{common_request_summary.get('popular_plugin_family_count', 0)} "
                f"({common_request_summary.get('popular_plugin_weighted_coverage_percent', 0)}%)"
            ),
            "omh demo common-request-coverage --json",
            common_request_gate_errors,
            [],
            str(common_request_coverage.get("claim_boundary", "")),
        ),
        _product_readiness_gate(
            "hermes_ux_quality",
            "Hermes-facing UX quality",
            "passed" if not hermes_ux_errors else "failed",
            True,
            (
                f"{hermes_ux_summary.get('passing_gate_count', 0)}/{hermes_ux_summary.get('gate_count', 0)} "
                f"UX gates passing; routing avg {hermes_ux_summary.get('grounded_score_average', 0)}; "
                f"generic ack {hermes_ux_summary.get('chat_card_generic_ack_count', 0)}; "
                f"route mismatches {hermes_ux_summary.get('route_hint_mismatch_count', 0)}; "
                f"context {hermes_ux_summary.get('context_brief_passing_count', 0)}/"
                f"{hermes_ux_summary.get('context_brief_cases', 0)}; "
                f"localized {hermes_ux_summary.get('localized_chat_copy_passing_count', 0)}/"
                f"{hermes_ux_summary.get('localized_chat_copy_cases', 0)}; "
                f"fast paths {hermes_ux_summary.get('router_fast_path_passing_count', 0)}/"
                f"{hermes_ux_summary.get('router_fast_path_cases', 0)}; "
                f"common requests {hermes_ux_summary.get('common_request_passing_count', 0)}/"
                f"{hermes_ux_summary.get('common_request_cases', 0)}"
            ),
            "omh demo hermes-ux-quality --json",
            hermes_ux_errors,
            [],
            str(hermes_ux.get("claim_boundary", "")),
        ),
        _product_readiness_gate(
            "parity_contracts",
            "Common runtime parity contract coverage",
            "passed" if not parity_errors else "failed",
            True,
            (
                f"{parity_summary.get('available', 0)}/{parity_summary.get('capability_count', 0)} "
                "capability axis/axes available"
            ),
            "omh probe --parity --json",
            parity_errors,
            [],
            str(parity.get("claim_boundary", "")),
        ),
        _product_readiness_gate(
            "release_checklist",
            "Release checklist shape",
            "passed" if not missing_checklist_ids and checklist.get("ok") else "failed",
            True,
            f"{checklist.get('required_item_count')} required release gate(s) indexed",
            f"{omh_display} release checklist --version {release_version} --json",
            [f"missing checklist id: {item_id}" for item_id in missing_checklist_ids],
            [],
            str(checklist.get("proof_boundary", "")),
        ),
    ]
    claim_audit = evidence.documentation_claims
    gates.append(_product_readiness_gate(
        "documentation_claims", "Observed documentation claim audit",
        "passed" if claim_audit["ok"] else "failed", True,
        "Selected deterministic implementation facts; generated equality is a separate evidence class.",
        "omh docs claims --check --json",
        [row["id"] for row in claim_audit["claims"]
         if not row["advisory"] and row["id"] in claim_audit["selection"] and row["state"] != "supported"],
        [], claim_audit["claim_boundary"],
    ))
    blocking_failures = [gate for gate in gates if gate["blocking"] and gate["status"] != "passed"]
    warnings = [
        str(warning)
        for gate in gates
        for warning in gate.get("warnings", [])
        if warning
    ]
    return {
        "schema_version": PRODUCT_READINESS_SCHEMA,
        "status": "ready" if not blocking_failures else "needs_attention",
        "score": 100 if not blocking_failures else round(((len(gates) - len(blocking_failures)) / max(1, len(gates))) * 100),
        "mode": "live",
        "observed": True,
        "version": release_version,
        "blocking_failures": len(blocking_failures),
        "warning_count": len(warnings),
        "warnings": warnings,
        "local_artifact_store": local_store_status,
        "gates": gates,
        "documentation_claims": claim_audit,
        "next_actions": _product_readiness_next_actions(blocking_failures, warnings),
        "boundary": (
            "Product readiness proves deterministic local OMH package and product contracts only. "
            "It does not run the release checklist, mutate Hermes, prove live Hermes chat selection, "
            "run connectors, dispatch executors, review code, pass CI, merge, deliver messages, or spend provider budget."
        ),
    }


def hermes_release_smoke_steps(
    *,
    install_path: str,
    skill: str = DEFAULT_HERMES_SKILL,
    tap: str = DEFAULT_HERMES_TAP,
    omh_command: str = "omh",
    omh_home: str | Path | None = None,
    hermes_home: str | Path | None = None,
) -> list[HermesSmokeStep]:
    if install_path not in INSTALL_PATHS:
        raise ValueError(f"unsupported Hermes install path: {install_path}")
    if not skill:
        raise ValueError("Hermes smoke skill must not be empty")
    if install_path == "tap" and not tap:
        raise ValueError("Hermes smoke tap must not be empty for tap installs")
    skill_name = _skill_name_for_hermes(skill)
    tap_identifier = _tap_skill_identifier(tap=tap, skill=skill)
    setup_command = _omh_scoped_command(
        omh_command,
        "setup",
        omh_home=omh_home,
        hermes_home=hermes_home,
    )
    doctor_command = _omh_scoped_command(
        omh_command,
        "doctor",
        omh_home=omh_home,
        hermes_home=hermes_home,
    )
    install_steps = (
        [
            HermesSmokeStep(
                "tap_add",
                ("hermes", "skills", "tap", "add", tap),
                "install",
                True,
                proof_boundary="Registers the OMH GitHub tap in the current Hermes profile; this is setup evidence only.",
            ),
            HermesSmokeStep(
                "skill_install",
                ("hermes", "skills", "install", tap_identifier, "--yes"),
                "install",
                True,
                proof_boundary=(
                    "Installs the router skill by full GitHub identifier in the current Hermes profile; "
                    "this does not prove chat usage."
                ),
            ),
        ]
        if install_path == "tap"
        else [
            HermesSmokeStep(
                "omh_setup",
                setup_command,
                "install",
                True,
                proof_boundary="Bootstraps generated skills and skills.external_dirs for the current Hermes home.",
            )
        ]
    )
    check_steps = [
        HermesSmokeStep(
            "tap_list",
            ("hermes", "skills", "tap", "list"),
            "verify",
            False,
            proof_boundary="Shows configured taps; absence means tap install has not been observed.",
        ),
        HermesSmokeStep(
            "skills_list",
            ("hermes", "skills", "list", "--enabled-only"),
            "verify",
            False,
            proof_boundary="Shows enabled Hermes skills; the OMH router should be visible after install/reload.",
        ),
        HermesSmokeStep(
            "skill_check",
            ("hermes", "skills", "check", skill_name),
            "verify",
            False,
            proof_boundary="Runs Hermes skill validation for the OMH router skill.",
        ),
    ]
    if install_path == "tap":
        check_steps.append(
            HermesSmokeStep(
                "skill_inspect",
                ("hermes", "skills", "inspect", tap_identifier),
                "verify",
                False,
                proof_boundary="Prints Hermes-visible skill metadata/content for operator confirmation.",
            )
        )
    else:
        check_steps.append(
            HermesSmokeStep(
                "setup_doctor",
                doctor_command,
                "verify",
                False,
                proof_boundary=(
                    "Checks OMH-managed local skill registration. Hermes v0.15.1 does not reliably inspect "
                    "skills.external_dirs local skills by short name, so setup-path smoke uses list/check plus OMH doctor."
                ),
            )
        )
    return install_steps + check_steps


def _skill_name_for_hermes(skill: str) -> str:
    if "/" in skill:
        return skill.rstrip("/").split("/")[-1]
    # Hermes checks a skill by its frontmatter name, which is the display
    # label the install step also uses; the canonical name names no skill.
    return omh_skill_display_name(skill)


def _normalize_release_version(version: str) -> str:
    value = str(version or "").strip()
    if value.startswith("v"):
        value = value[1:]
    if not value:
        raise ValueError("release checklist version must not be empty")
    if not RELEASE_VERSION_RE.fullmatch(value):
        raise ValueError("release checklist version must be a tag-safe version like 1.0.0")
    return value


def _shell_word(value: str) -> str:
    stripped = str(value or "").strip()
    if not stripped:
        raise ValueError("release checklist omh command must not be empty")
    return shlex.quote(stripped)


def _tap_skill_identifier(*, tap: str, skill: str) -> str:
    if "/" in skill:
        return skill
    # The tap path is a real directory in the published repo, and those carry
    # display labels, so a canonical name here would point at nothing.
    return f"{tap.rstrip('/')}/skills/{omh_skill_display_name(skill)}"


def hermes_release_smoke_plan(
    *,
    install_path: str = "tap",
    skill: str = DEFAULT_HERMES_SKILL,
    tap: str = DEFAULT_HERMES_TAP,
    omh_command: str = "omh",
    omh_home: str | Path | None = None,
    hermes_home: str | Path | None = None,
    installed_command_smoke: Mapping[str, object] | None = None,
) -> dict[str, object]:
    target = _target_binding(omh_home=omh_home, hermes_home=hermes_home)
    steps = hermes_release_smoke_steps(
        install_path=install_path,
        skill=skill,
        tap=tap,
        omh_command=omh_command,
        omh_home=target["omh_home"],
        hermes_home=target["hermes_home"],
    )
    command_smoke = (
        dict(installed_command_smoke)
        if installed_command_smoke is not None
        else installed_command_smoke_plan(
            omh_command=omh_command,
            omh_home=target["omh_home"],
            hermes_home=target["hermes_home"],
        )
    )
    ok = bool(command_smoke.get("ok", True))
    return {
        "schema_version": HERMES_SMOKE_SCHEMA,
        "mode": "plan",
        "ok": ok,
        "observed": False,
        "install_path": install_path,
        "skill": skill,
        "tap": tap,
        "target_binding": target,
        "proof_boundary": (
            "Plan mode does not touch the current Hermes profile and is not evidence that Hermes "
            "installed, loaded, or used OMH. Run with --live against the target profile for observed smoke evidence."
        ),
        "steps": [step.to_payload() for step in steps],
        "installed_command_smoke": command_smoke,
        "first_use_status_smoke": first_use_status_smoke_plan(
            omh_command=omh_command,
            omh_home=target["omh_home"],
            hermes_home=target["hermes_home"],
        ),
        "live_command": _live_smoke_command(install_path, target),
    }


def installed_command_smoke_plan(
    *,
    omh_command: str = "omh",
    omh_home: str | Path | None = None,
    hermes_home: str | Path | None = None,
) -> dict[str, object]:
    target = _target_binding(omh_home=omh_home, hermes_home=hermes_home)
    steps = [
        HermesSmokeStep(
            "installed_omh_help",
            (omh_command, "--help"),
            "verify",
            False,
            proof_boundary="Verifies the installed OMH console script is importable and runnable from the current PATH.",
        ),
        HermesSmokeStep(
            "installed_omh_skill_content",
            (omh_command, "release", "skill-content-smoke", "--json"),
            "verify",
            False,
            proof_boundary=(
                "Verifies the installed OMH command package can render router awareness and workflow context rails. "
                "This is package-content evidence only, not Hermes runtime-load evidence."
            ),
        ),
        HermesSmokeStep(
            "installed_omh_setup_plan",
            _omh_release_plan_command(
                omh_command,
                install_path="setup",
                omh_home=target["omh_home"],
                hermes_home=target["hermes_home"],
            ),
            "verify",
            False,
            proof_boundary=(
                "Verifies the installed OMH console script can render the setup-path Hermes smoke plan. "
                "This is still plan evidence, not live Hermes profile mutation."
            ),
        ),
    ]
    return {
        "schema_version": INSTALLED_COMMAND_SMOKE_SCHEMA,
        "mode": "plan",
        "ok": True,
        "observed": False,
        "command_under_test": omh_command,
        "target_binding": target,
        "path_check": installed_command_path_check_plan(omh_command),
        "proof_boundary": (
            "Plan mode lists installed-command checks only. Run release hermes-smoke with "
            "--include-command-smoke to observe PATH resolution and the installed OMH executable."
        ),
        "steps": [step.to_payload() for step in steps],
    }


# The budgets `skill_content_smoke` reports, as (name in `budget_metrics()`,
# failure label in the smoke payload), in payload order.
SKILL_CONTENT_SMOKE_AWARENESS_BUDGETS = (
    ("awareness_primer_context_chars", "awareness_primer_context"),
    ("awareness_primer_markdown_chars", "awareness_primer_markdown"),
    ("awareness_workflow_context_chars_max", "workflow_context_rail"),
)
SKILL_CONTENT_SMOKE_ROLE_BUDGETS = (("role_context_chars_max", "role_context"),)
SKILL_CONTENT_SMOKE_CAPABILITY_BUDGETS = (
    ("full_capability_skill_section_chars", "full_capability_skill_section"),
    ("full_capability_skill_item_chars_max", "full_capability_skill_item"),
    ("standalone_capability_skill_section_chars", "standalone_capability_skill_section"),
    ("standalone_capability_skill_item_chars_max", "standalone_capability_skill_item"),
)
SKILL_CONTENT_SMOKE_BUDGET_NAMES = frozenset(
    name
    for name, _label in (
        SKILL_CONTENT_SMOKE_AWARENESS_BUDGETS
        + SKILL_CONTENT_SMOKE_ROLE_BUDGETS
        + SKILL_CONTENT_SMOKE_CAPABILITY_BUDGETS
    )
)


def _smoke_threshold(metric: BudgetMetric) -> int:
    """The same bar the ledger applies: the limit plus any reviewed exception.

    The `oversized_*` lists name the items behind a ledger finding; comparing
    them against the bare limit would list items the ledger itself accepted
    the day one of these budgets carries an exception.
    """
    return metric.limit + metric.reviewed_exception


def skill_content_smoke() -> dict[str, object]:
    templates = {template.name: template.content for template in builtin_skill_templates()}
    workflow_skill_names = set(templates) - {DEFAULT_HERMES_SKILL}
    role_contexts = {role.id: role_file_markdown(role) for role in role_definitions()}
    bundled_role_contexts = _bundled_role_contexts()
    awareness = awareness_primer_payload()
    lane_skill_names = _awareness_lane_skill_names(awareness)
    catalog_skill_names = {definition.name for definition in builtin_definitions()}
    missing_awareness_skills = sorted(workflow_skill_names - lane_skill_names)
    unexpected_awareness_surfaces = sorted(lane_skill_names - catalog_skill_names - set(CONCEPTUAL_AWARENESS_SURFACES))
    standalone_capability_skill_names = standalone_skill_capability_ids()
    standalone_capability_items = standalone_skill_capability_items()
    full_capability_items = skill_capabilities()
    full_playbook_items = playbook_capabilities()
    standalone_playbook_items = standalone_playbook_capability_items()
    full_capability_skill_names = {
        str(item.get("id") or "")
        for item in full_capability_items
        if str(item.get("id") or "")
    }
    missing_full_capability_skills = sorted(workflow_skill_names - full_capability_skill_names)
    missing_standalone_capability_skills = sorted(workflow_skill_names - standalone_capability_skill_names)
    unexpected_standalone_capability_skills = sorted(
        standalone_capability_skill_names - catalog_skill_names - set(CONCEPTUAL_AWARENESS_SURFACES)
    )
    required_standalone_context_fields = {
        "workflow_routing_hint",
        "workflow_context_rule",
        "chat_rule",
        "fallback_rule",
        "evidence_boundary",
        "cross_lane_examples",
    }
    required_playbook_context_fields = {
        "workflow_context_rule",
        "chat_rule",
        "fallback_rule",
        "evidence_boundary",
        "prepared_is_not",
        "pipeline",
        "primary_owner_role",
        "stage_owners",
        "available_wrapper_actions",
        "first_stage",
    }
    missing_standalone_capability_context_skills = sorted(
        str(item.get("id") or "")
        for item in standalone_capability_items
        if str(item.get("id") or "") in workflow_skill_names
        and any(not item.get(field) for field in required_standalone_context_fields)
    )
    missing_full_capability_context_skills = sorted(
        str(item.get("id") or "")
        for item in full_capability_items
        if str(item.get("id") or "") in workflow_skill_names
        and any(not item.get(field) for field in required_standalone_context_fields)
    )
    missing_playbook_context_playbooks = sorted(
        str(item.get("id") or "")
        for item in full_playbook_items
        if any(not item.get(field) for field in required_playbook_context_fields)
    )
    missing_standalone_playbook_context_playbooks = sorted(
        str(item.get("id") or "")
        for item in standalone_playbook_items
        if any(not item.get(field) for field in required_playbook_context_fields)
    )
    required_playbook_ids = {
        "request-to-handoff",
        "safe-feature-change",
        "feedback-triage",
        "research-department",
        "materials-processing",
        "idea-to-deploy",
    }
    full_playbook_ids = {str(item.get("id") or "") for item in full_playbook_items}
    standalone_playbook_ids = {str(item.get("id") or "") for item in standalone_playbook_items}
    missing_required_playbook_capabilities = sorted(required_playbook_ids - full_playbook_ids)
    missing_required_standalone_playbook_capabilities = sorted(required_playbook_ids - standalone_playbook_ids)
    full_capability_skill_section_chars = len(json.dumps(full_capability_items, sort_keys=True, ensure_ascii=False))
    standalone_capability_skill_section_chars = len(
        json.dumps(standalone_capability_items, sort_keys=True, ensure_ascii=False)
    )
    use_case_demo_cards = demo_all_use_cases()
    use_case_demo_failures = _use_case_demo_card_failures(use_case_demo_cards)
    use_case_artifact_bundle = build_all_use_case_artifacts()
    use_case_artifact_failures = _use_case_artifact_failures(use_case_artifact_bundle)
    use_case_replay = replay_use_case_fixtures()
    use_case_replay_failures = _use_case_replay_failures(use_case_replay)
    use_case_readiness_payload = use_case_readiness(None)
    use_case_readiness_failures = _blocking_gate_messages(use_case_readiness_payload)
    use_case_readiness_warnings = _warning_gate_messages(use_case_readiness_payload)
    max_full_capability_skill_chars = max(
        (len(json.dumps(item, sort_keys=True, ensure_ascii=False)) for item in full_capability_items),
        default=0,
    )
    max_standalone_capability_skill_chars = max(
        (len(json.dumps(item, sort_keys=True, ensure_ascii=False)) for item in standalone_capability_items),
        default=0,
    )
    primer_context_chars = len(turn_budget.render("primer"))
    primer_markdown_chars = len(turn_budget.render("primer_markdown"))
    workflow_context_chars = {
        name: len(awareness_workflow_context_markdown(name))
        for name in sorted(workflow_skill_names)
    }
    role_context_chars = {name: len(context) for name, context in role_contexts.items()}
    missing_role_context_roles = sorted(
        name
        for name, context in role_contexts.items()
        if any(marker not in context for marker in ROLE_CONTEXT_MARKERS)
    )
    missing_bundled_role_context_roles = sorted(
        name
        for name, context in bundled_role_contexts.items()
        if any(marker not in context for marker in ROLE_CONTEXT_MARKERS)
    )
    missing_bundled_role_files = sorted(set(role_contexts) - set(bundled_role_contexts))
    unexpected_bundled_role_files = sorted(set(bundled_role_contexts) - set(role_contexts))
    stale_bundled_role_context_roles = sorted(
        name
        for name, context in role_contexts.items()
        if bundled_role_contexts.get(name) is not None and bundled_role_contexts[name] != context
    )
    # The verdict is the budget ledger's (`drift_report()`); this smoke only
    # names the failures the way its payload always has.
    smoke_budgets = {
        metric.name: metric
        for metric in budget_metrics()
        if metric.name in SKILL_CONTENT_SMOKE_BUDGET_NAMES
    }
    over_budget = {
        item["name"]
        for item in drift_report(
            counts=(), budgets=tuple(smoke_budgets.values()), artifacts=(), include_tap_skills=False
        )["drift"]
    }
    awareness_budget_failures = [
        label for name, label in SKILL_CONTENT_SMOKE_AWARENESS_BUDGETS if name in over_budget
    ]
    role_context_budget_failures = [
        label for name, label in SKILL_CONTENT_SMOKE_ROLE_BUDGETS if name in over_budget
    ]
    capability_budget_failures = [
        label for name, label in SKILL_CONTENT_SMOKE_CAPABILITY_BUDGETS if name in over_budget
    ]
    oversized_awareness_contexts = (
        [
            name
            for name, char_count in workflow_context_chars.items()
            if char_count > _smoke_threshold(smoke_budgets["awareness_workflow_context_chars_max"])
        ]
        if "awareness_workflow_context_chars_max" in over_budget
        else []
    )
    oversized_role_contexts = (
        [
            name
            for name, char_count in role_context_chars.items()
            if char_count > _smoke_threshold(smoke_budgets["role_context_chars_max"])
        ]
        if "role_context_chars_max" in over_budget
        else []
    )
    checks: list[dict[str, object]] = []

    def add_check(name: str, marker: str, ok: bool, *, scope: str) -> None:
        checks.append(
            {
                "scope": scope,
                "skill": name,
                "marker": marker,
                "ok": ok,
            }
        )

    router = templates.get(DEFAULT_HERMES_SKILL, "")
    for marker in ROUTER_CONTENT_MARKERS:
        add_check(DEFAULT_HERMES_SKILL, marker, marker in router, scope="router_awareness")

    missing_representative = [name for name in REPRESENTATIVE_CONTEXT_RAIL_SKILLS if name not in templates]
    for name, content in sorted(templates.items()):
        if name == DEFAULT_HERMES_SKILL:
            continue
        for marker in WORKFLOW_CONTEXT_MARKERS:
            add_check(name, marker, marker in content, scope="workflow_context_rail")

    failed_checks = [check for check in checks if not check["ok"]]
    ok = (
        not failed_checks
        and not missing_representative
        and not missing_awareness_skills
        and not unexpected_awareness_surfaces
        and not missing_full_capability_skills
        and not missing_full_capability_context_skills
        and not missing_playbook_context_playbooks
        and not missing_required_playbook_capabilities
        and not missing_standalone_capability_skills
        and not unexpected_standalone_capability_skills
        and not missing_standalone_capability_context_skills
        and not missing_standalone_playbook_context_playbooks
        and not missing_required_standalone_playbook_capabilities
        and not missing_role_context_roles
        and not missing_bundled_role_context_roles
        and not missing_bundled_role_files
        and not unexpected_bundled_role_files
        and not stale_bundled_role_context_roles
        and not awareness_budget_failures
        and not role_context_budget_failures
        and not capability_budget_failures
        and not use_case_demo_failures
        and not use_case_artifact_failures
        and not use_case_replay_failures
        and not use_case_readiness_failures
    )
    return {
        "schema_version": SKILL_CONTENT_SMOKE_SCHEMA,
        "mode": "live",
        "ok": ok,
        "observed": True,
        "skill_count": len(templates),
        "catalog_skill_count": len(catalog_skill_names),
        "router_skill": DEFAULT_HERMES_SKILL,
        "workflow_skill_count": max(len(templates) - 1, 0),
        "non_installed_catalog_surface_count": len(catalog_skill_names - set(templates)),
        "representative_skills": list(REPRESENTATIVE_CONTEXT_RAIL_SKILLS),
        "missing_representative_skills": missing_representative,
        "awareness_lane_skill_count": len(lane_skill_names),
        "missing_awareness_lane_skills": missing_awareness_skills,
        "unexpected_awareness_surfaces": unexpected_awareness_surfaces,
        "allowed_conceptual_awareness_surfaces": list(CONCEPTUAL_AWARENESS_SURFACES),
        "full_capability_skill_count": len(full_capability_skill_names),
        "missing_full_capability_skills": missing_full_capability_skills,
        "missing_full_capability_context_skills": missing_full_capability_context_skills,
        "playbook_capability_count": len(full_playbook_items),
        "standalone_playbook_capability_count": len(standalone_playbook_items),
        "required_playbook_capability_ids": sorted(required_playbook_ids),
        "missing_required_playbook_capabilities": missing_required_playbook_capabilities,
        "missing_required_standalone_playbook_capabilities": missing_required_standalone_playbook_capabilities,
        "missing_playbook_context_playbooks": missing_playbook_context_playbooks,
        "missing_standalone_playbook_context_playbooks": missing_standalone_playbook_context_playbooks,
        "standalone_capability_skill_count": len(standalone_capability_skill_names),
        "missing_standalone_capability_skills": missing_standalone_capability_skills,
        "unexpected_standalone_capability_skills": unexpected_standalone_capability_skills,
        "missing_standalone_capability_context_skills": missing_standalone_capability_context_skills,
        "role_context_count": len(role_contexts),
        "missing_role_context_roles": missing_role_context_roles,
        "bundled_role_context_count": len(bundled_role_contexts),
        "missing_bundled_role_context_roles": missing_bundled_role_context_roles,
        "missing_bundled_role_files": missing_bundled_role_files,
        "unexpected_bundled_role_files": unexpected_bundled_role_files,
        "stale_bundled_role_context_roles": stale_bundled_role_context_roles,
        "required_role_context_markers": list(ROLE_CONTEXT_MARKERS),
        "required_capability_context_fields": sorted(required_standalone_context_fields),
        "required_standalone_capability_context_fields": sorted(required_standalone_context_fields),
        "required_playbook_context_fields": sorted(required_playbook_context_fields),
        "capability_context_char_limits": {
            "full_skill_section": FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT,
            "full_skill_item": FULL_CAPABILITY_SKILL_ITEM_CHAR_LIMIT,
            "standalone_skill_section": STANDALONE_CAPABILITY_SKILL_SECTION_CHAR_LIMIT,
            "standalone_skill_item": STANDALONE_CAPABILITY_SKILL_ITEM_CHAR_LIMIT,
        },
        "full_capability_skill_section_chars": full_capability_skill_section_chars,
        "max_full_capability_skill_chars": max_full_capability_skill_chars,
        "standalone_capability_skill_section_chars": standalone_capability_skill_section_chars,
        "max_standalone_capability_skill_chars": max_standalone_capability_skill_chars,
        "capability_budget_failures": capability_budget_failures,
        "use_case_demo_collection_schema": use_case_demo_cards.get("schema_version"),
        "use_case_demo_card_count": len(use_case_demo_cards.get("cards", []))
        if isinstance(use_case_demo_cards.get("cards"), list)
        else 0,
        "expected_use_case_demo_card_count": len(USE_CASES),
        "use_case_demo_failures": use_case_demo_failures,
        "use_case_artifact_collection_schema": use_case_artifact_bundle.get("schema_version"),
        "use_case_artifact_count": len(use_case_artifact_bundle.get("artifacts", []))
        if isinstance(use_case_artifact_bundle.get("artifacts"), list)
        else 0,
        "expected_use_case_artifact_count": len(USE_CASES),
        "use_case_artifact_failures": use_case_artifact_failures,
        "use_case_replay_schema": use_case_replay.get("schema_version"),
        "use_case_replay_status": use_case_replay.get("status"),
        "use_case_replay_total": use_case_replay.get("total"),
        "use_case_replay_passed": use_case_replay.get("passed"),
        "expected_use_case_replay_total": use_case_replay.get("expected_total"),
        "use_case_replay_failures": use_case_replay_failures,
        "use_case_readiness_schema": use_case_readiness_payload.get("schema_version"),
        "use_case_readiness_status": use_case_readiness_payload.get("status"),
        "use_case_readiness_score": use_case_readiness_payload.get("score"),
        "use_case_readiness_blocking_failures": use_case_readiness_payload.get("blocking_failures"),
        "use_case_readiness_warning_count": use_case_readiness_payload.get("warning_count"),
        "use_case_readiness_failures": use_case_readiness_failures,
        "use_case_readiness_warnings": use_case_readiness_warnings,
        "use_case_readiness_boundary": use_case_readiness_payload.get("boundary"),
        "awareness_context_char_limits": {
            "primer_context": AWARENESS_PRIMER_CONTEXT_CHAR_LIMIT,
            "primer_markdown": AWARENESS_PRIMER_MARKDOWN_CHAR_LIMIT,
            "workflow_context": AWARENESS_WORKFLOW_CONTEXT_CHAR_LIMIT,
            "role_context": ROLE_CONTEXT_CHAR_LIMIT,
        },
        "awareness_primer_context_chars": primer_context_chars,
        "awareness_primer_markdown_chars": primer_markdown_chars,
        "max_workflow_context_chars": max(workflow_context_chars.values(), default=0),
        "max_role_context_chars": max(role_context_chars.values(), default=0),
        "oversized_awareness_contexts": oversized_awareness_contexts,
        "awareness_budget_failures": awareness_budget_failures,
        "oversized_role_contexts": oversized_role_contexts,
        "role_context_budget_failures": role_context_budget_failures,
        "checked_marker_count": len(checks),
        "failed_checks": failed_checks,
        "proof_boundary": (
            "This validates generated skill guidance inside the current OMH command package. "
            "It does not prove the target Hermes profile installed, loaded, selected, or used those skills in chat."
        ),
    }


def _product_readiness_gate(
    gate_id: str,
    title: str,
    status: str,
    blocking: bool,
    summary: str,
    command: str,
    errors: Sequence[object] | None,
    warnings: Sequence[object] | None,
    proof_boundary: str,
) -> dict[str, object]:
    return {
        "id": gate_id,
        "title": title,
        "status": status,
        "blocking": blocking,
        "summary": summary,
        "command": command,
        "errors": [str(error) for error in errors or []],
        "warnings": [str(warning) for warning in warnings or []],
        "proof_boundary": proof_boundary,
    }


def _skill_content_product_errors(payload: Mapping[str, object]) -> list[str]:
    keys = (
        "failed_checks",
        "missing_representative_skills",
        "missing_awareness_lane_skills",
        "unexpected_awareness_surfaces",
        "missing_full_capability_skills",
        "missing_full_capability_context_skills",
        "missing_playbook_context_playbooks",
        "missing_required_playbook_capabilities",
        "missing_standalone_capability_skills",
        "unexpected_standalone_capability_skills",
        "missing_standalone_capability_context_skills",
        "missing_standalone_playbook_context_playbooks",
        "missing_required_standalone_playbook_capabilities",
        "missing_role_context_roles",
        "missing_bundled_role_context_roles",
        "missing_bundled_role_files",
        "unexpected_bundled_role_files",
        "stale_bundled_role_context_roles",
        "awareness_budget_failures",
        "role_context_budget_failures",
        "capability_budget_failures",
        "use_case_demo_failures",
        "use_case_artifact_failures",
        "use_case_replay_failures",
        "use_case_readiness_failures",
    )
    errors: list[str] = []
    for key in keys:
        values = payload.get(key, [])
        if isinstance(values, Sequence) and not isinstance(values, (str, bytes)) and values:
            errors.append(f"{key}: {len(values)}")
    if not payload.get("ok"):
        errors.append("skill_content_smoke_ok_false")
    return errors


def _chat_card_coverage_ready(payload: Mapping[str, object]) -> bool:
    return not _chat_card_coverage_errors(payload)


def _grounded_score_ready(payload: Mapping[str, object]) -> bool:
    return not _grounded_score_errors(payload)


def _route_hint_alignment_ready(payload: Mapping[str, object]) -> bool:
    return not _route_hint_alignment_errors(payload)


def _context_brief_coverage_ready(payload: Mapping[str, object]) -> bool:
    return not _context_brief_coverage_errors(payload)


def _grounded_score_summary_text(payload: Mapping[str, object]) -> str:
    summary = payload.get("summary")
    if not isinstance(summary, Mapping):
        return "grounded score summary missing"
    total = int(summary.get("scenario_count", 0) or 0)
    minimum = summary.get("minimum_score", 0)
    average = summary.get("average_score", 0)
    maximum = summary.get("maximum_score", 0)
    perfect_count = sum(
        1
        for scenario in _mapping_rows(payload.get("scenarios"))
        if int(scenario.get("score", 0) or 0) == 10
    )
    return f"{perfect_count}/{total} scenarios at 10/10; min {minimum}, avg {average}, max {maximum}"


def _grounded_score_errors(payload: Mapping[str, object]) -> list[str]:
    errors: list[str] = []
    summary = payload.get("summary")
    if not isinstance(summary, Mapping):
        return ["summary_missing"]
    if not bool(summary.get("all_10")):
        errors.append("not_all_grounded_scenarios_scored_10")
    if str(summary.get("score_scale") or "") != "0_to_10":
        errors.append(f"unexpected_score_scale: {summary.get('score_scale')}")
    scenarios = payload.get("scenarios")
    if not isinstance(scenarios, Sequence) or isinstance(scenarios, (str, bytes)):
        errors.append("scenarios_not_sequence")
        return errors
    for scenario in scenarios:
        if not isinstance(scenario, Mapping):
            errors.append("scenario_not_mapping")
            continue
        score = int(scenario.get("score", 0) or 0)
        if score == 10:
            continue
        scenario_id = str(scenario.get("id") or "unknown")
        failed_checks = [
            str(check.get("name", "unknown"))
            for check in _mapping_rows(scenario.get("checks"))
            if not bool(check.get("passed"))
        ]
        errors.append(f"{scenario_id}: score {score}/10 ({', '.join(failed_checks) or 'unknown check failure'})")
    return errors


def _chat_card_coverage_errors(payload: Mapping[str, object]) -> list[str]:
    errors: list[str] = []
    summary = payload.get("summary")
    if not isinstance(summary, Mapping):
        return ["summary_missing"]
    if not bool(summary.get("all_passing")):
        errors.append("not_all_card_coverage_cases_passed")
    if int(summary.get("generic_ack_count", 0) or 0) != 0:
        errors.append(f"generic_ack_count: {summary.get('generic_ack_count')}")
    cases = payload.get("cases")
    if not isinstance(cases, Sequence) or isinstance(cases, (str, bytes)):
        errors.append("cases_not_sequence")
        return errors
    for case in cases:
        if not isinstance(case, Mapping) or bool(case.get("passed")):
            continue
        case_id = str(case.get("id") or "unknown")
        issues = case.get("issues")
        if isinstance(issues, Sequence) and not isinstance(issues, (str, bytes)):
            issue_text = ", ".join(str(issue) for issue in issues) or "unknown issue"
        else:
            issue_text = "unknown issue"
        errors.append(f"{case_id}: {issue_text}")
    return errors


def _route_hint_alignment_errors(payload: Mapping[str, object]) -> list[str]:
    errors: list[str] = []
    summary = payload.get("summary")
    if not isinstance(summary, Mapping):
        return ["summary_missing"]
    if not bool(summary.get("all_aligned")):
        errors.append("not_all_route_hints_aligned")
    if int(summary.get("missing_hint_count", 0) or 0):
        errors.append(f"missing_hint_count: {summary.get('missing_hint_count')}")
    if int(summary.get("mismatch_count", 0) or 0):
        errors.append(f"mismatch_count: {summary.get('mismatch_count')}")
    cases = payload.get("cases")
    if not isinstance(cases, Sequence) or isinstance(cases, (str, bytes)):
        errors.append("cases_not_sequence")
        return errors
    for case in cases:
        if not isinstance(case, Mapping) or bool(case.get("aligned")):
            continue
        errors.append(
            f"{case.get('corpus', 'unknown')}:{case.get('id', 'unknown')}: "
            f"{', '.join(_string_list(case.get('issues'))) or 'unknown alignment failure'}"
        )
    return errors


def _context_brief_coverage_errors(payload: Mapping[str, object]) -> list[str]:
    errors: list[str] = []
    summary = payload.get("summary")
    if not isinstance(summary, Mapping):
        return ["summary_missing"]
    if not bool(summary.get("all_passing")):
        errors.append("not_all_context_brief_cases_passed")
    if int(summary.get("route_hint_count", 0) or 0) < 1:
        errors.append("route_hint_count_zero")
    if int(summary.get("catalog_question_count", 0) or 0) < 1:
        errors.append("catalog_question_count_zero")
    cases = payload.get("cases")
    if not isinstance(cases, Sequence) or isinstance(cases, (str, bytes)):
        errors.append("cases_not_sequence")
        return errors
    for case in cases:
        if not isinstance(case, Mapping) or bool(case.get("passed")):
            continue
        case_id = str(case.get("id") or "unknown")
        errors.append(f"{case_id}: {', '.join(_string_list(case.get('issues'))) or 'unknown context failure'}")
    return errors


def _mapping_rows(value: object) -> list[Mapping[str, object]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def _blocking_gate_messages(payload: Mapping[str, object]) -> list[str]:
    gates = payload.get("gates", [])
    if not isinstance(gates, Sequence) or isinstance(gates, (str, bytes)):
        return ["gates_not_sequence"]
    messages = []
    for gate in gates:
        if not isinstance(gate, Mapping):
            messages.append("gate_not_mapping")
            continue
        if gate.get("blocking") and gate.get("status") != "passed":
            messages.append(f"{gate.get('id', 'unknown')}: {gate.get('summary', gate.get('status', 'failed'))}")
    return messages


def _warning_gate_messages(payload: Mapping[str, object]) -> list[str]:
    gates = payload.get("gates", [])
    if not isinstance(gates, Sequence) or isinstance(gates, (str, bytes)):
        return []
    messages = []
    for gate in gates:
        if not isinstance(gate, Mapping):
            continue
        if not gate.get("blocking") and gate.get("status") != "passed":
            messages.append(f"{gate.get('id', 'unknown')}: {gate.get('status', 'warning')}")
    return messages


def _string_list(value: object) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return []
    return [str(item) for item in value]


def _product_readiness_next_actions(blocking_failures: Sequence[Mapping[str, object]], warnings: Sequence[str]) -> list[str]:
    if blocking_failures:
        return [
            "Fix blocking product readiness gates, then rerun `omh release product-readiness --json`.",
            "Use the per-gate command to inspect the failing contract before tagging.",
        ]
    actions = [
        "Write `omh release evidence-bundle --version <version> --write --json` and attach it to the release notes or PR.",
        "Attach observed evidence for each required release checklist item before tagging or publishing.",
        "Run one live Hermes tap smoke from the target profile before treating Hermes runtime visibility as observed.",
        "Use `omh release product-readiness --json` when a wrapper or release note needs the full machine-readable payload.",
    ]
    if any(warning.startswith("local_artifact_store:") for warning in warnings):
        actions.insert(0, "Optional: write local use-case artifacts with `omh cases artifact --all --write --json`.")
    elif warnings:
        actions.insert(0, "Review non-blocking warnings; they should be acknowledged but do not block local product readiness.")
    return actions


def require_notes_from_source(repo_root: Path, notes_file: Path, version: str) -> None:
    """Refuse a notes file that is not the body ``release notes`` derives.

    The comparison is against the published view of the section, bounded the
    same way ``prepare_notes`` bounds it, not the raw section: a section over
    the release-body limit is written trimmed, and comparing that file to the
    untrimmed section refused every oversized release (v3.0.0's first run).
    """
    authored = extract_notes(read_bounded(repo_root / 'CHANGELOG.md', MAX_CHANGELOG_BYTES), version)
    if read_notes(notes_file) != bound_release_body(authored, version):
        raise ChangelogError('notes_source_mismatch')


def release_evidence_bundle(
    *,
    version: str = __version__,
    omh_command: str = "omh",
    paths: OmhPaths | None = None,
    write: bool = False,
    repo_root: str | Path | None = None,
    artifact: str | Path | None = None,
    archive_digest: str = "",
    artifact_digest: str = "",
    runner: Callable[..., object] | None = None,
    notes_file: str | Path | None = None,
) -> dict[str, object]:
    release_version = _normalize_release_version(version)
    notes = notes_metadata(Path(notes_file), release_version) if notes_file is not None else None
    if notes_file is not None:
        if repo_root is None:
            raise ChangelogError('notes_source_required')
        require_notes_from_source(Path(repo_root), Path(notes_file), release_version)
    resolved_paths = paths or OmhPaths(omh_home=Path("~/.omh").expanduser(), hermes_home=Path("~/.hermes").expanduser())
    probe_kwargs: dict[str, object] = {}
    if runner is not None:
        probe_kwargs["runner"] = runner
    source_identity = probe_source_identity(
        repo_root,
        archive_digest=archive_digest,
        artifact_digest=artifact_digest,
        **probe_kwargs,
    )
    source_identity["input_manifest"] = build_input_manifest(
        source_identity=source_identity,
        paths=resolved_paths,
        artifact=artifact,
        release_notes=notes,
    )
    quality_evidence = _build_release_quality_evidence(release_version=release_version, omh_command=omh_command)
    checklist = quality_evidence.checklist
    product = _product_readiness_report_from_evidence(
        release_version=release_version,
        omh_command=omh_command,
        evidence=quality_evidence,
        paths=resolved_paths,
    )
    skill_content = quality_evidence.skill_content
    use_cases = use_case_readiness(resolved_paths)
    grounded_score = quality_evidence.grounded_score
    chat_cards = quality_evidence.chat_cards
    route_hints = quality_evidence.route_hints
    context_briefs = quality_evidence.context_briefs
    routing_precision = quality_evidence.routing_precision
    native_competition = quality_evidence.native_competition
    localized_chat_copy = quality_evidence.localized_chat_copy
    router_fast_path = quality_evidence.router_fast_path
    common_request_coverage = quality_evidence.common_request_coverage
    hermes_ux = quality_evidence.hermes_ux
    parity = quality_evidence.parity
    local_store_status = _release_local_store_status(use_cases)
    required_status = {
        "release_checklist": "passed" if checklist.get("ok") else "failed",
        "product_readiness": "passed" if product.get("status") == "ready" else "failed",
        "skill_content": "passed" if skill_content.get("ok") else "failed",
        "use_case_readiness": "passed" if use_cases.get("blocking_failures") == 0 else "failed",
        "grounded_score": "passed" if _grounded_score_ready(grounded_score) else "failed",
        "chat_card_coverage": "passed" if _chat_card_coverage_ready(chat_cards) else "failed",
        "route_hint_alignment": "passed" if _route_hint_alignment_ready(route_hints) else "failed",
        "context_brief_coverage": "passed" if _context_brief_coverage_ready(context_briefs) else "failed",
        "routing_precision": "passed" if not routing_precision_errors(routing_precision) else "failed",
        "native_competition": "passed" if not native_skill_competition_errors(native_competition) else "failed",
        "localized_chat_copy": "passed" if not localized_chat_copy_errors(localized_chat_copy) else "failed",
        "router_fast_path": "passed" if not router_fast_path_errors(router_fast_path) else "failed",
        "common_request_coverage": "passed" if not common_request_coverage_errors(common_request_coverage) else "failed",
        "hermes_ux_quality": "passed" if not hermes_ux_quality_errors(hermes_ux) else "failed",
        "parity_contracts": "passed" if _parity_contracts_ready(parity) else "failed",
    }
    blocking_failures = [
        f"{gate_id}: {status}"
        for gate_id, status in required_status.items()
        if status != "passed"
    ]
    warnings = []
    if local_store_status != "passed":
        warnings.append(f"local_artifact_store: {local_store_status}")
    identity_available = source_identity.get("identity_status") == "available"
    if not identity_available:
        warnings.append(
            "source_identity: unavailable; pass --repo-root, --archive-digest, or --artifact-digest "
            "so the bundle is bound to an immutable source revision"
        )
    if notes is None:
        warnings.append('release_notes: not_recorded; regenerate from the immutable tag with --notes-file before publication')
    publication_ready = not blocking_failures and identity_available and notes is not None and source_identity.get('dirty') is not True
    grounded_score_summary = grounded_score.get("summary", {}) if isinstance(grounded_score.get("summary"), Mapping) else {}
    chat_card_summary = chat_cards.get("summary", {}) if isinstance(chat_cards.get("summary"), Mapping) else {}
    route_hint_summary = route_hints.get("summary", {}) if isinstance(route_hints.get("summary"), Mapping) else {}
    context_brief_summary = (
        context_briefs.get("summary", {}) if isinstance(context_briefs.get("summary"), Mapping) else {}
    )
    routing_precision_summary = (
        routing_precision.get("summary", {}) if isinstance(routing_precision.get("summary"), Mapping) else {}
    )
    localized_chat_copy_summary = (
        localized_chat_copy.get("summary", {}) if isinstance(localized_chat_copy.get("summary"), Mapping) else {}
    )
    router_fast_path_summary = (
        router_fast_path.get("summary", {}) if isinstance(router_fast_path.get("summary"), Mapping) else {}
    )
    common_request_summary = (
        common_request_coverage.get("summary", {})
        if isinstance(common_request_coverage.get("summary"), Mapping)
        else {}
    )
    hermes_ux_summary = hermes_ux.get("summary", {}) if isinstance(hermes_ux.get("summary"), Mapping) else {}
    payload: dict[str, object] = {
        "schema_version": RELEASE_EVIDENCE_BUNDLE_SCHEMA,
        "mode": "live",
        "observed": True,
        "written": False,
        "version": release_version,
        "tag": f"v{release_version}",
        "created_at": utc_now(),
        "status": "ready" if not blocking_failures and (identity_available or not write) else "needs_attention",
        "publication_ready": publication_ready,
        "blocking_failures": blocking_failures,
        "warnings": warnings,
        "source_identity": source_identity,
        "summary": {
            "release_checklist_required_items": checklist.get("required_item_count"),
            "product_readiness_status": product.get("status"),
            "product_readiness_score": product.get("score"),
            "skill_content_ok": skill_content.get("ok"),
            "use_case_readiness_status": use_cases.get("status"),
            "use_case_readiness_score": use_cases.get("score"),
            "grounded_score_perfect": sum(
                1
                for scenario in _mapping_rows(grounded_score.get("scenarios"))
                if int(scenario.get("score", 0) or 0) == 10
            ),
            "grounded_score_total": grounded_score_summary.get("scenario_count"),
            "grounded_score_average": grounded_score_summary.get("average_score"),
            "chat_card_coverage_passing": chat_card_summary.get("passing_count"),
            "chat_card_coverage_total": chat_card_summary.get("case_count"),
            "chat_card_generic_ack_count": chat_card_summary.get("generic_ack_count"),
            "route_hint_alignment_aligned": route_hint_summary.get("aligned_count"),
            "route_hint_alignment_total": route_hint_summary.get("case_count"),
            "route_hint_missing_count": route_hint_summary.get("missing_hint_count"),
            "route_hint_mismatch_count": route_hint_summary.get("mismatch_count"),
            "context_brief_coverage_passing": context_brief_summary.get("passing_count"),
            "context_brief_coverage_total": context_brief_summary.get("case_count"),
            "context_brief_route_hint_count": context_brief_summary.get("route_hint_count"),
            "context_brief_catalog_question_count": context_brief_summary.get("catalog_question_count"),
            "routing_precision_passing": routing_precision_summary.get("passing_count"),
            "routing_precision_total": routing_precision_summary.get("case_count"),
            "routing_precision_overroute_count": routing_precision_summary.get("overroute_count"),
            "routing_precision_catalog_picker_count": routing_precision_summary.get("catalog_picker_count"),
            "routing_precision_generic_ack_count": routing_precision_summary.get("generic_ack_count"),
            "routing_precision_intervention_passing": routing_precision_summary.get("intervention_passing_count"),
            "routing_precision_intervention_total": routing_precision_summary.get("intervention_case_count"),
            "routing_precision_missed_intervention_count": routing_precision_summary.get("missed_intervention_count"),
            "native_competition_passing_cases": native_competition.get("passed_count"),
            "native_competition_total_cases": native_competition.get("case_count"),
            "localized_chat_copy_passing": localized_chat_copy_summary.get("passing_count"),
            "localized_chat_copy_total": localized_chat_copy_summary.get("case_count"),
            "localized_chat_copy_locale_count": localized_chat_copy_summary.get("locale_count"),
            "router_fast_path_passing": router_fast_path_summary.get("passing_count"),
            "router_fast_path_total": router_fast_path_summary.get("case_count"),
            "router_fast_path_missing_marker_count": router_fast_path_summary.get("missing_marker_count"),
            "common_request_coverage_passing": common_request_summary.get("passing_count"),
            "common_request_coverage_total": common_request_summary.get("case_count"),
            "common_request_coverage_percent": common_request_summary.get("coverage_percent"),
            "common_request_coverage_target": common_request_coverage.get("target_percent"),
            "common_request_generic_ack_count": common_request_summary.get("generic_ack_count"),
            "popular_plugin_family_covered": common_request_summary.get("popular_plugin_covered_family_count"),
            "popular_plugin_family_total": common_request_summary.get("popular_plugin_family_count"),
            "popular_plugin_weighted_coverage_percent": common_request_summary.get(
                "popular_plugin_weighted_coverage_percent"
            ),
            "hermes_ux_quality_score": hermes_ux.get("score"),
            "hermes_ux_quality_passing_gates": hermes_ux_summary.get("passing_gate_count"),
            "hermes_ux_quality_total_gates": hermes_ux_summary.get("gate_count"),
            "local_artifact_store": local_store_status,
            "parity_available": (parity.get("summary") or {}).get("available")
            if isinstance(parity.get("summary"), Mapping)
            else None,
            "parity_capability_count": (parity.get("summary") or {}).get("capability_count")
            if isinstance(parity.get("summary"), Mapping)
            else None,
        },
        "evidence": {
            "release_checklist": checklist,
            "documentation_claims": quality_evidence.documentation_claims,
            "product_readiness": product,
            "skill_content": skill_content,
            "use_case_readiness": use_cases,
            "grounded_score": grounded_score,
            "chat_card_coverage": chat_cards,
            "route_hint_alignment": route_hints,
            "context_brief_coverage": context_briefs,
            "routing_precision": routing_precision,
            "native_competition": native_competition,
            "localized_chat_copy": localized_chat_copy,
            "router_fast_path": router_fast_path,
            "common_request_coverage": common_request_coverage,
            "hermes_ux_quality": hermes_ux,
            "parity_contracts": parity,
        },
        "claims": [
            "deterministic_local_package_contracts_checked",
            "release_checklist_indexed",
            "product_readiness_rollup_ready",
            "skill_content_smoke_ready",
            "g1_to_g10_use_case_readiness_ready",
            "grounded_score_ready",
            "chat_card_coverage_ready",
            "route_hint_alignment_ready",
            "context_brief_coverage_ready",
            "routing_precision_ready",
            "native_competition_ready",
            "localized_chat_copy_ready",
            "router_fast_path_ready",
            "common_request_coverage_ready",
            "hermes_ux_quality_ready",
            "parity_contract_matrix_ready",
            "source_revision_bound",
            "input_manifest_digest_recorded",
        ],
        "not_evidence_for": [
            "live_hermes_chat_selection",
            "connector_execution",
            "executor_dispatch",
            "implementation",
            "review",
            "ci",
            "merge",
            "delivery",
            "billing_or_provider_budget",
            "github_release_publication",
        ],
        "next_actions": _release_evidence_next_actions(blocking_failures, local_store_status),
        "boundary": (
            "A release evidence bundle packages deterministic local OMH evidence and optional local artifact-store state, "
            "bound to the recorded source revision and declared input digests. It proves evidence provenance for the "
            "recorded revision; it does not prove deployment, adoption, or runtime behavior outside the executed gates, "
            "and it does not mutate Hermes, run live profile smoke, call connectors, dispatch executors, review code, "
            "pass CI, merge, deliver messages, publish GitHub releases, or prove provider billing/quota truth."
        ),
    }
    if notes is not None:
        payload['release_notes'] = notes
    if write:
        artifact_path = resolved_paths.release_evidence_dir / f"{release_version}.json"
        payload["written"] = True
        payload["artifact_path"] = str(artifact_path)
        # The persisted bundle names its artifact by basename only: the file is
        # meant to be attached to release PRs and published as a release asset,
        # so the maintainer's absolute home path must not leak into it. The
        # absolute path stays in the returned (stdout) payload only.
        persisted = dict(payload)
        persisted["artifact_path"] = artifact_path.name
        atomic_write_json(artifact_path, persisted, private=True)
        _write_release_evidence_index(resolved_paths, persisted)
    else:
        payload["artifact_path"] = str(resolved_paths.release_evidence_dir / f"{release_version}.json")
    return payload


def _release_evidence_next_actions(blocking_failures: Sequence[str], local_store_status: str) -> list[str]:
    if blocking_failures:
        return [
            "Fix blocking bundle gates, then rerun `omh release evidence-bundle --write --json`.",
            "Inspect the nested evidence payload for the failing gate before tagging.",
        ]
    actions = [
        "Attach this bundle to the release PR or release notes as local deterministic evidence.",
        "Run the required CI and live Hermes smoke separately; this bundle does not observe those remote/runtime gates.",
    ]
    if local_store_status != "passed":
        actions.insert(0, "Run `omh cases artifact --all --write --json` if you want the optional local use-case artifact store populated.")
    return actions


def _release_local_store_status(use_case_payload: Mapping[str, object]) -> str:
    gates = use_case_payload.get("gates", [])
    if not isinstance(gates, Sequence) or isinstance(gates, (str, bytes)):
        return "unknown"
    for gate in gates:
        if isinstance(gate, Mapping) and gate.get("id") == "local_artifact_store":
            return str(gate.get("status") or "unknown")
    return "missing"


def _parity_contracts_ready(payload: Mapping[str, object]) -> bool:
    summary = payload.get("summary")
    if not isinstance(summary, Mapping):
        return False
    for key in ("partial", "planned", "deferred"):
        if int(summary.get(key, 0) or 0) != 0:
            return False
    return int(summary.get("available", 0) or 0) == int(summary.get("capability_count", 0) or 0)


def _write_release_evidence_index(paths: OmhPaths, payload: Mapping[str, object]) -> None:
    version = str(payload.get("version") or "")
    artifact_path = str(payload.get("artifact_path") or "")
    existing, _ = read_json_object_result(paths.release_evidence_index_path)
    entries = []
    if existing and isinstance(existing.get("entries"), list):
        entries = [entry for entry in existing["entries"] if isinstance(entry, dict) and entry.get("version") != version]
    source_identity = payload.get("source_identity")
    if not isinstance(source_identity, Mapping):
        source_identity = {}
    entries.append(
        {
            "version": version,
            "tag": payload.get("tag"),
            "status": payload.get("status"),
            "created_at": payload.get("created_at"),
            "artifact_path": artifact_path,
            "schema_version": payload.get("schema_version"),
            "commit_sha": source_identity.get("commit_sha"),
            "tree_sha": source_identity.get("tree_sha"),
        }
    )
    entries.sort(key=lambda entry: str(entry.get("created_at") or ""))
    index = {
        "schema_version": "omh_release_evidence_index/v1",
        "latest_version": version,
        "latest_artifact_path": artifact_path,
        "count": len(entries),
        "entries": entries,
    }
    atomic_write_json(paths.release_evidence_index_path, index, private=True)


def _use_case_demo_card_failures(payload: Mapping[str, object]) -> list[str]:
    failures: list[str] = []
    if payload.get("schema_version") != "omh_use_case_demo_collection/v1":
        failures.append("collection_schema")
    cards = payload.get("cards", [])
    if not isinstance(cards, Sequence) or isinstance(cards, (str, bytes)):
        return failures + ["cards_not_sequence"]
    if len(cards) != len(USE_CASES):
        failures.append("card_count")
    expected_goals = [case.goal for case in USE_CASES]
    observed_goals: list[str] = []
    for index, card in enumerate(cards):
        if not isinstance(card, Mapping):
            failures.append(f"card_{index}_not_mapping")
            continue
        goal = str(card.get("goal") or "")
        observed_goals.append(goal)
        if card.get("schema_version") != "omh_use_case_demo_card/v1":
            failures.append(f"{goal or index}_schema")
        route = card.get("route")
        wrapper_card = card.get("wrapper_card")
        evidence = card.get("evidence")
        actions = card.get("actions")
        chat_surface = card.get("chat_surface")
        if not isinstance(route, Mapping) or not route.get("primary_skill") or not route.get("next_action"):
            failures.append(f"{goal or index}_route")
        if not isinstance(wrapper_card, Mapping) or wrapper_card.get("component") != "omh_use_case_card":
            failures.append(f"{goal or index}_wrapper_card")
        if isinstance(wrapper_card, Mapping) and wrapper_card.get("status") != "prepared_not_observed":
            failures.append(f"{goal or index}_wrapper_status")
        if not isinstance(evidence, Mapping) or evidence.get("state") != "prepared_not_observed":
            failures.append(f"{goal or index}_evidence_state")
        boundary = str(evidence.get("claim_boundary") if isinstance(evidence, Mapping) else "")
        if "not " not in boundary.casefold() or "evidence" not in boundary.casefold():
            failures.append(f"{goal or index}_boundary")
        if not isinstance(actions, Sequence) or isinstance(actions, (str, bytes)) or not actions:
            failures.append(f"{goal or index}_actions")
        elif isinstance(route, Mapping) and isinstance(actions[0], Mapping) and actions[0].get("id") != route.get("next_action"):
            failures.append(f"{goal or index}_primary_action")
        if not isinstance(chat_surface, Mapping) or not str(chat_surface.get("headline") or "").startswith("[omh] "):
            failures.append(f"{goal or index}_chat_surface")
    if observed_goals != expected_goals:
        failures.append("goal_order")
    return failures


def _use_case_artifact_failures(payload: Mapping[str, object]) -> list[str]:
    failures: list[str] = []
    if payload.get("schema_version") != "omh_use_case_artifact_collection/v1":
        failures.append("collection_schema")
    artifacts = payload.get("artifacts", [])
    if not isinstance(artifacts, Sequence) or isinstance(artifacts, (str, bytes)):
        return failures + ["artifacts_not_sequence"]
    if len(artifacts) != len(USE_CASES):
        failures.append("artifact_count")
    expected_goals = [case.goal for case in USE_CASES]
    observed_goals: list[str] = []
    for index, artifact in enumerate(artifacts):
        if not isinstance(artifact, dict):
            failures.append(f"artifact_{index}_not_mapping")
            continue
        goal = str(artifact.get("goal") or "")
        observed_goals.append(goal)
        for error in validate_use_case_artifact(artifact):
            failures.append(f"{goal or index}: {error}")
        steps = artifact.get("operator_steps", [])
        if not isinstance(steps, Sequence) or isinstance(steps, (str, bytes)):
            failures.append(f"{goal or index}_operator_steps")
        elif not any(isinstance(step, Mapping) and step.get("kind") == "hermes_prompt" for step in steps):
            failures.append(f"{goal or index}_missing_hermes_prompt_step")
        proof_surfaces = artifact.get("proof_surfaces", [])
        if not isinstance(proof_surfaces, Sequence) or isinstance(proof_surfaces, (str, bytes)):
            failures.append(f"{goal or index}_proof_surfaces")
        elif "omh cases validate --json" not in proof_surfaces:
            failures.append(f"{goal or index}_missing_validate_surface")
    if observed_goals != expected_goals:
        failures.append("goal_order")
    return failures


def _use_case_replay_failures(payload: Mapping[str, object]) -> list[str]:
    failures: list[str] = []
    if payload.get("schema_version") != "omh_use_case_replay/v1":
        failures.append("schema")
    if payload.get("status") != "passed":
        failures.append("status")
    results = payload.get("results", [])
    if not isinstance(results, Sequence) or isinstance(results, (str, bytes)):
        return failures + ["results_not_sequence"]
    expected_goals = {case.goal for case in USE_CASES}
    covered_goals = {str(result.get("goal", "")) for result in results if isinstance(result, Mapping)}
    if covered_goals != expected_goals:
        failures.append("goal_coverage")
    if len(results) < len(USE_CASES):
        failures.append("fixture_count")
    for index, result in enumerate(results):
        if not isinstance(result, Mapping):
            failures.append(f"result_{index}_not_mapping")
            continue
        if result.get("status") != "passed":
            failures.append(f"{result.get('fixture_id', index)}_failed")
        expected = result.get("expected", {})
        observed = result.get("observed", {})
        if not isinstance(expected, Mapping) or not isinstance(observed, Mapping):
            failures.append(f"{result.get('fixture_id', index)}_route_shape")
            continue
        if expected.get("goal") != observed.get("goal"):
            failures.append(f"{result.get('fixture_id', index)}_goal")
        if expected.get("primary_skill") != observed.get("primary_skill"):
            failures.append(f"{result.get('fixture_id', index)}_primary_skill")
    return failures


def _bundled_role_contexts() -> dict[str, str]:
    try:
        root = resources.files("omh.plugin_bundle.omh.references")
    except (ModuleNotFoundError, FileNotFoundError):
        return {}
    contexts: dict[str, str] = {}
    for path in root.iterdir():
        if not path.is_file() or not path.name.startswith("role-") or path.name == "role-.md":
            continue
        role_id = path.name.removeprefix("role-").removesuffix(".md")
        try:
            contexts[role_id] = path.read_text(encoding="utf-8")
        except OSError:
            continue
    return contexts


def _awareness_lane_skill_names(payload: Mapping[str, object]) -> set[str]:
    names: set[str] = set()
    lanes = payload.get("lanes", [])
    if not isinstance(lanes, Sequence) or isinstance(lanes, (str, bytes)):
        return names
    for lane in lanes:
        if not isinstance(lane, Mapping):
            continue
        skills = lane.get("skills", [])
        if not isinstance(skills, Sequence) or isinstance(skills, (str, bytes)):
            continue
        names.update(str(skill) for skill in skills)
    return names


def first_use_status_smoke_plan(
    *,
    omh_command: str = "omh",
    omh_home: str | Path | None = None,
    hermes_home: str | Path | None = None,
    message: str = DEFAULT_FIRST_USE_MESSAGE,
) -> dict[str, object]:
    target = _target_binding(omh_home=omh_home, hermes_home=hermes_home)
    session_id = "<session_id>"
    return {
        "schema_version": FIRST_USE_STATUS_SMOKE_SCHEMA,
        "mode": "plan",
        "ok": True,
        "observed": False,
        "example_message": message,
        "target_binding": target,
        "proof_boundary": (
            "This first-use smoke is fixture-backed guidance for wrapper/Hermes status UX. It does not prove "
            "a live chat selected OMH unless the wrapper records that chat response."
        ),
        "steps": [
            {
                "name": "chat_session_start",
                "command": list(
                    _omh_scoped_command(
                        omh_command,
                        "chat",
                        "session",
                        "start",
                        "--source",
                        "hermes",
                        "--source-event-id",
                        "release-smoke-message",
                        "--channel-ref",
                        "release-smoke",
                        message,
                        omh_home=target["omh_home"],
                        hermes_home=target["hermes_home"],
                    )
                ),
                "phase": "verify",
                "mutates_profile": False,
                "required": True,
                "expected": "Creates or resumes a metadata-only wrapper session and returns a status card without executor open/result actions.",
                "proof_boundary": "Starting a wrapper session is routing/status evidence only; it is not execution evidence.",
            },
            {
                "name": "chat_session_accept_plan",
                "command": list(
                    _omh_scoped_command(
                        omh_command,
                        "chat",
                        "session",
                        "accept-plan",
                        session_id,
                        omh_home=target["omh_home"],
                        hermes_home=target["hermes_home"],
                    )
                ),
                "phase": "verify",
                "mutates_profile": False,
                "required": True,
                "expected": "Records explicit plan acceptance before any coding handoff can be prepared.",
                "proof_boundary": "Plan acceptance is a wrapper decision; it is still not dispatch or execution evidence.",
            },
            {
                "name": "chat_session_select_executor",
                "command": list(
                    _omh_scoped_command(
                        omh_command,
                        "chat",
                        "session",
                        "select-executor",
                        session_id,
                        "codex",
                        omh_home=target["omh_home"],
                        hermes_home=target["hermes_home"],
                    )
                ),
                "phase": "verify",
                "mutates_profile": False,
                "required": True,
                "expected": "Records the selected coding agent before backend open/attach actions become visible.",
                "proof_boundary": "Executor selection is not executor dispatch; it only chooses the handoff target.",
            },
            {
                "name": "chat_session_prepare_handoff",
                "command": list(
                    _omh_scoped_command(
                        omh_command,
                        "chat",
                        "session",
                        "prepare-handoff",
                        session_id,
                        message,
                        omh_home=target["omh_home"],
                        hermes_home=target["hermes_home"],
                    )
                ),
                "phase": "verify",
                "mutates_profile": False,
                "required": True,
                "expected": "Prepares the coding handoff while keeping dispatch/result/verification not observed.",
                "proof_boundary": "A prepared handoff is not an observed executor open, result, review, CI, or merge.",
            },
            {
                "name": "chat_session_status_after_handoff",
                "command": list(
                    _omh_scoped_command(
                        omh_command,
                        "chat",
                        "session",
                        "status",
                        session_id,
                        omh_home=target["omh_home"],
                        hermes_home=target["hermes_home"],
                    )
                ),
                "phase": "verify",
                "mutates_profile": False,
                "required": True,
                "expected": "After plan acceptance, executor selection, and handoff preparation, status shows prepared handoff without observed dispatch/result.",
                "proof_boundary": "Prepared handoff status remains prepared_not_observed until dispatch/result evidence is recorded.",
            },
        ],
        "expected_status_boundary": {
            "before_handoff": {
                "executor_actions_visible": False,
                "forbidden_action_ids": [
                    "open_executor_session",
                    "attach_executor_session",
                    "record_executor_completed",
                    "record_executor_blocked",
                    "record_executor_cancelled",
                    "record_executor_failed",
                    "ask_hermes_verify",
                ],
            },
            "after_handoff": {
                "handoff": "prepared",
                "dispatch": "not_observed",
                "result": "not_observed",
                "verification": "not_requested",
            },
        },
    }


def run_hermes_release_smoke(
    *,
    install_path: str = "tap",
    skill: str = DEFAULT_HERMES_SKILL,
    tap: str = DEFAULT_HERMES_TAP,
    omh_command: str = "omh",
    omh_home: str | Path | None = None,
    hermes_home: str | Path | None = None,
    timeout_seconds: int = 30,
    runner: Runner | None = None,
    include_command_smoke: bool = False,
) -> dict[str, object]:
    if timeout_seconds < 1:
        raise ValueError("Hermes smoke timeout must be at least one second")
    target = _target_binding(omh_home=omh_home, hermes_home=hermes_home)
    steps = hermes_release_smoke_steps(
        install_path=install_path,
        skill=skill,
        tap=tap,
        omh_command=omh_command,
        omh_home=target["omh_home"],
        hermes_home=target["hermes_home"],
    )
    execute = runner or subprocess_runner
    command_smoke = (
        run_installed_command_smoke(
            omh_command=omh_command,
            omh_home=target["omh_home"],
            hermes_home=target["hermes_home"],
            timeout_seconds=timeout_seconds,
            runner=execute,
        )
        if include_command_smoke
        else installed_command_smoke_plan(
            omh_command=omh_command,
            omh_home=target["omh_home"],
            hermes_home=target["hermes_home"],
        )
    )
    hermes_path = shutil.which("hermes")
    if include_command_smoke and not bool(command_smoke.get("ok", False)):
        return {
            "schema_version": HERMES_SMOKE_SCHEMA,
            "mode": "live",
            "ok": False,
            "observed": bool(command_smoke.get("observed", False)),
            "install_path": install_path,
            "skill": skill,
            "tap": tap,
            "target_binding": target,
            "hermes_cli": {"found": bool(hermes_path), "path": hermes_path},
            "results": [],
            "installed_command_smoke": command_smoke,
            "first_use_status_smoke": first_use_status_smoke_plan(
                omh_command=omh_command,
                omh_home=target["omh_home"],
                hermes_home=target["hermes_home"],
            ),
            "failed_step": "installed_command_smoke",
            "recommended_next_action": _hermes_smoke_next_action(False, "installed_command_smoke"),
            "proof_boundary": (
                "Installed command smoke failed before live Hermes profile mutation. No Hermes install, list, "
                "check, or inspect command was run."
            ),
        }
    results: list[dict[str, object]] = []
    smoke_env = {"HERMES_HOME": str(target["hermes_home"])}
    if not hermes_path:
        return {
            "schema_version": HERMES_SMOKE_SCHEMA,
            "mode": "live",
            "ok": False,
            "observed": False,
            "install_path": install_path,
            "skill": skill,
            "tap": tap,
            "target_binding": target,
            "hermes_cli": {"found": False, "path": None},
            "results": [],
            "installed_command_smoke": command_smoke,
            "first_use_status_smoke": first_use_status_smoke_plan(
                omh_command=omh_command,
                omh_home=target["omh_home"],
                hermes_home=target["hermes_home"],
            ),
            "failed_step": "hermes_cli",
            "recommended_next_action": "Install Hermes Agent CLI or run this smoke from the target Hermes profile.",
            "proof_boundary": "No Hermes CLI was observed, so no Hermes install, list, check, or inspect evidence exists.",
        }
    ok = True
    failed_step = ""
    for step in steps:
        result = execute(step.command, timeout_seconds, smoke_env)
        step_ok = result.returncode == 0
        ok = ok and step_ok
        results.append(
            {
                **step.to_payload(),
                "returncode": result.returncode,
                "ok": step_ok,
                "environment": {"HERMES_HOME": smoke_env["HERMES_HOME"]},
                "stdout_excerpt": bounded_text(result.stdout),
                "stderr_excerpt": bounded_text(result.stderr),
            }
        )
        if not step_ok and not failed_step:
            failed_step = step.name
            if step.required:
                break
    if include_command_smoke and not bool(command_smoke.get("ok", False)):
        ok = False
        if not failed_step:
            failed_step = "installed_command_smoke"
    return {
        "schema_version": HERMES_SMOKE_SCHEMA,
        "mode": "live",
        "ok": ok,
        "observed": bool(results),
        "install_path": install_path,
        "skill": skill,
        "tap": tap,
        "target_binding": target,
        "hermes_cli": {"found": True, "path": hermes_path},
        "results": results,
        "installed_command_smoke": command_smoke,
        "first_use_status_smoke": first_use_status_smoke_plan(
            omh_command=omh_command,
            omh_home=target["omh_home"],
            hermes_home=target["hermes_home"],
        ),
        "failed_step": failed_step,
        "recommended_next_action": _hermes_smoke_next_action(ok, failed_step),
        "proof_boundary": (
            "Live smoke observes Hermes CLI install/list/check/inspect command results only. "
            "It still does not prove a later chat session selected OMH unless that session is observed separately."
        ),
    }


def run_installed_command_smoke(
    *,
    omh_command: str = "omh",
    omh_home: str | Path | None = None,
    hermes_home: str | Path | None = None,
    timeout_seconds: int = 30,
    runner: Runner | None = None,
) -> dict[str, object]:
    if timeout_seconds < 1:
        raise ValueError("Installed command smoke timeout must be at least one second")
    plan = installed_command_smoke_plan(omh_command=omh_command, omh_home=omh_home, hermes_home=hermes_home)
    target = plan["target_binding"]
    execute = runner or subprocess_runner
    path_check = inspect_installed_command_path(omh_command)
    if not bool(path_check["ok"]):
        return {
            "schema_version": INSTALLED_COMMAND_SMOKE_SCHEMA,
            "mode": "live",
            "ok": False,
            "observed": False,
            "command_under_test": omh_command,
            "target_binding": target,
            "path_check": path_check,
            "results": [],
            "failed_step": "installed_omh_path",
            "recommended_next_action": _installed_command_smoke_next_action(
                False,
                "installed_omh_path",
                command_under_test=omh_command,
            ),
            "proof_boundary": (
                "Installed command smoke did not execute because the OMH command was not discoverable or "
                "executable. PATH resolution is recorded separately in path_check."
            ),
        }
    results: list[dict[str, object]] = []
    ok = True
    failed_step = ""
    for raw_step in plan["steps"]:
        step = HermesSmokeStep(
            str(raw_step["name"]),
            tuple(str(part) for part in raw_step["command"]),
            str(raw_step["phase"]),
            bool(raw_step["mutates_profile"]),
            required=bool(raw_step["required"]),
            proof_boundary=str(raw_step["proof_boundary"]),
        )
        result = execute(step.command, timeout_seconds, None)
        step_ok = result.returncode == 0
        ok = ok and step_ok
        results.append(
            {
                **step.to_payload(),
                "returncode": result.returncode,
                "ok": step_ok,
                "stdout_excerpt": bounded_text(result.stdout),
                "stderr_excerpt": bounded_text(result.stderr),
            }
        )
        if not step_ok and not failed_step:
            failed_step = step.name
            if step.required:
                break
    return {
        "schema_version": INSTALLED_COMMAND_SMOKE_SCHEMA,
        "mode": "live",
        "ok": ok,
        "observed": bool(results),
        "command_under_test": omh_command,
        "target_binding": target,
        "path_check": path_check,
        "results": results,
        "failed_step": failed_step,
        "recommended_next_action": _installed_command_smoke_next_action(
            ok,
            failed_step,
            command_under_test=omh_command,
        ),
        "proof_boundary": (
            "Installed command smoke observes the OMH console script, generated skill guidance, and plan rendering only. "
            "It does not mutate Hermes or prove live chat usage."
        ),
    }


def _target_binding(*, omh_home: str | Path | None = None, hermes_home: str | Path | None = None) -> dict[str, object]:
    omh = expand_home(omh_home, "OMH_HOME", "~/.omh")
    # Hermes' own platform default, not a POSIX literal: on Windows the live
    # smoke would otherwise bind every Hermes subprocess to a second, empty
    # home instead of %LOCALAPPDATA%\\hermes.
    hermes = expand_home(hermes_home, "HERMES_HOME", str(runtime_paths.platform_default_hermes_home()))
    return {
        "omh_home": str(omh),
        "hermes_home": str(hermes),
        "explicit_omh_home": omh_home is not None,
        "explicit_hermes_home": hermes_home is not None,
        "hermes_env_key": "HERMES_HOME",
        "proof_boundary": "Live smoke binds Hermes CLI subprocesses to this HERMES_HOME; it does not prove another profile was checked.",
    }

def _omh_scoped_command(
    omh_command: str,
    *command_parts: str,
    omh_home: str | Path | None = None,
    hermes_home: str | Path | None = None,
) -> tuple[str, ...]:
    command = list(_omh_base_command(omh_command, omh_home=omh_home, hermes_home=hermes_home))
    command.extend(command_parts)
    return tuple(command)


def _omh_base_command(
    omh_command: str,
    *,
    omh_home: str | Path | None = None,
    hermes_home: str | Path | None = None,
) -> tuple[str, ...]:
    command = [omh_command]
    if omh_home is not None:
        command.extend(["--omh-home", str(omh_home)])
    if hermes_home is not None:
        command.extend(["--hermes-home", str(hermes_home)])
    return tuple(command)


def _omh_release_plan_command(
    omh_command: str,
    *,
    install_path: str,
    omh_home: str | Path | None = None,
    hermes_home: str | Path | None = None,
) -> tuple[str, ...]:
    return (
        *_omh_base_command(omh_command, omh_home=omh_home, hermes_home=hermes_home),
        "release",
        "hermes-smoke",
        "--install-path",
        install_path,
        "--omh-command",
        omh_command,
    )


def _live_smoke_command(install_path: str, target: Mapping[str, object]) -> list[str]:
    command = ["omh"]
    if target["explicit_omh_home"]:
        command.extend(["--omh-home", str(target["omh_home"])])
    if target["explicit_hermes_home"]:
        command.extend(["--hermes-home", str(target["hermes_home"])])
    command.extend(["release", "hermes-smoke", "--install-path", install_path, "--live"])
    if not target["explicit_hermes_home"]:
        command.append("--target-confirmed")
    return command


def _hermes_smoke_next_action(ok: bool, failed_step: str) -> str:
    if ok:
        return "Restart or refresh Hermes Agent if required, then try the first OMH Hermes prompt and record the observed response."
    if failed_step == "tap_add":
        return "Check Hermes tap support, network access, and whether the tap is already configured; rerun the smoke after repair."
    if failed_step == "skill_install":
        return (
            "Check tap visibility and Hermes skill scan output, then rerun "
            "`hermes skills install rlaope/oh-my-hermes/skills/omh-routing --yes`."
        )
    if failed_step == "omh_setup":
        return "Run `omh setup` manually and inspect `omh doctor` for blocking setup checks."
    if failed_step == "setup_doctor":
        return "Run `omh doctor` manually and repair the OMH-managed skill registration reported there."
    if failed_step == "installed_command_smoke":
        return (
            "Inspect installed_command_smoke.failed_step, then repair the installed `omh` command path, "
            "console script importability, generated skill content, or setup plan rendering before rerunning "
            "with --include-command-smoke."
        )
    if failed_step in {"tap_list", "skills_list", "skill_check", "skill_inspect"}:
        return "Inspect the failing Hermes skills command output and confirm the target Hermes profile is the one OMH was installed into."
    return "Inspect the failed Hermes release smoke step and rerun after repair."


def _installed_command_smoke_next_action(
    ok: bool,
    failed_step: str,
    *,
    command_under_test: str = "omh",
) -> str:
    command = str(command_under_test or "omh").strip() or "omh"
    if ok:
        return (
            f"Installed `{command}` command path is runnable; "
            "continue with Hermes profile smoke or release tagging."
        )
    if failed_step == "installed_omh_path":
        if path_check_kind(command) == "direct_path":
            return f"Make {shlex.quote(command)} executable, or pass --omh-command with an executable OMH path."
        return (
            f"Install OMH so `command -v {shlex.quote(command)}` resolves, "
            "or pass --omh-command with an executable OMH path."
        )
    if failed_step == "installed_omh_help":
        return "Check PATH, package installation, and console-script importability for `omh`."
    if failed_step == "installed_omh_skill_content":
        return "Run `omh release skill-content-smoke --json` directly and inspect missing router awareness or workflow context rail markers."
    if failed_step == "installed_omh_setup_plan":
        return "Run `omh release hermes-smoke --install-path setup` directly and inspect the console-script error."
    return "Inspect the failed installed command smoke step and rerun after repair."
