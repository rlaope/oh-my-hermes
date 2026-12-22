from __future__ import annotations

from dataclasses import replace
import inspect
import json
import re
from pathlib import Path
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()
from omh.chat_router import public_route_payload, route_chat_message
from omh.routing import recommend as recommend_module
from omh.routing import chat as chat_module
from omh.routing import policy as policy_module
from omh.routing.action_copy import next_action_label
from omh.routing.materials_cues import OFFICE_FILE_MATERIAL_CATALOG_TRIGGERS, OFFICE_FILE_MATERIAL_PHRASES
from omh.routing.visual_qa_cues import BROWSER_VISUAL_QA_PHRASES, CUSTOMER_SYMPTOM_REPORT_PHRASES
from omh.capabilities.orchestration import orchestration_patterns
from omh.wrapper.contract import VISIBLE_ACTIONS
from omh.roles import role_definitions, role_file_markdown, roles_reference_markdown
from omh.converter import convert_skill
from omh.wiki_blueprint import WIKI_BLUEPRINT_SCHEMA_VERSION, wiki_ecosystem_coverage
from omh.wiki_patterns import wiki_operation_rules, wiki_patterns
from omh.skill_pack import (
    DESCRIPTIONS,
    builtin_definitions,
    builtin_harnesses,
    builtin_skill_reference_templates,
    builtin_skill_templates,
    installable_skill_definitions,
    routable_definitions,
    skill_exposure_payload,
)
from omh.playbooks import inspect_playbook, list_playbooks
from omh.plugin_bundle.omh.awareness import ROUTER_KEYWORD_SKILLS, _ROUTE_HINT_RULES, router_keyword_summary
from omh.quality.grounded_score import GROUNDED_SCENARIOS
from omh.runtime.records import validate_harness_quality
from omh.coding.executor_capability_snapshots import EXECUTOR_CAPABILITY_SNAPSHOT_SCHEMA_VERSION
from omh.skills.catalog import (
    OMH_SKILL_DISPLAY_NAME_OVERRIDES,
    OMH_SKILL_NAME_PREFIX,
    REASONING_DEMAND_VALUES,
    SkillDefinition,
    _HERMES_SETUP_FIVE_STEP_BAR,
    catalog_intent_delegation_skill_names,
    harness_quality_contract,
    installable_skill_names,
    omh_skill_display_name,
    primary_harness_for_skill,
    retained_delegation_skill_names,
)
from omh.skills.catalog_types import ULW_ENGINE_SKILL_NAMES, _default_final_checklist
from omh.skills.expert_question_rendering import (
    expert_question_reference_lines,
    expert_questions_markdown,
)
from omh.skills.render import (
    frontmatter_description,
    loadable_skill_mentions,
    translate_sibling_mentions,
    workflow_reference_markdown,
    workflow_reference_payload,
    workflow_skill,
)
from omh.snippet import WORKSPACE_SNIPPET
from omh.use_cases import USE_CASES, list_use_cases
from test_loop_cycle import WORKFLOW_PATTERN_PROSE


FLAGSHIP_SKILLS = {
    "oh-my-hermes",
    "loop",
    "deep-interview",
    "ultrawork",
    "meeting-brief",
    "feedback-triage",
    "code-review",
    "doctor",
}

FEATURE_SURFACE_EXPOSURES = {
    "automation-blueprint": ("workflow_skill", True),
    "github-event-ops": ("workflow_skill", True),
    "app-work-intake": ("workflow_skill", True),
    "github-issue-intake": ("workflow_skill", True),
    "agent-board": ("workflow_skill", True),
    "memory-new": ("workflow_skill", True),
    "memory-sync": ("workflow_skill", True),
    "decision-recall": ("workflow_skill", True),
    "gateway-intent-card": ("workflow_skill", True),
    "executor-runtime-readiness": ("workflow_skill", True),
    "deliverable-package": ("workflow_skill", True),
    "design-quality-gate": ("workflow_skill", True),
    "frontend": ("workflow_skill", True),
    "accessibility-audit": ("workflow_skill", True),
    "visual-qa": ("workflow_skill", True),
    "browser-operator": ("workflow_skill", True),
    "workspace-file-operator": ("workflow_skill", True),
    "command-operator": ("workflow_skill", True),
    "connector-operator": ("workflow_skill", True),
    "live-info-operator": ("workflow_skill", True),
    "external-connector-readiness": ("workflow_skill", True),
    "prompt-import-readiness": ("workflow_skill", True),
    "physical-device-readiness": ("workflow_skill", True),
    "content-operator": ("workflow_skill", True),
    "media-input-operator": ("workflow_skill", True),
    "data-analysis": ("workflow_skill", True),
    "build-failure-triage": ("workflow_skill", True),
    "voice-operator": ("workflow_skill", True),
    "toolbelt-readiness": ("workflow_skill", True),
    "harness-session-inventory": ("workflow_skill", True),
    "ops-observability-card": ("workflow_skill", True),
    "run-efficiency": ("workflow_skill", True),
    "provider-profile-posture": ("workflow_skill", True),
    "achievements": ("workflow_skill", True),
    "agent-ops-review": ("workflow_skill", True),
    "agent-debug": ("workflow_skill", True),
    "failure-signal-audit": ("workflow_skill", True),
    "instinct-ledger": ("workflow_skill", True),
    "skill-scout": ("workflow_skill", True),
    "skill-health": ("workflow_skill", True),
    "workflow-learning": ("workflow_skill", True),
}


# The internal catalog keys whose public identifier is a `ulw-` label. A legacy
# key surfacing in public routing output is exactly the #1249 defect.
LEGACY_ULW_KEYS = frozenset(
    name for name in ULW_ENGINE_SKILL_NAMES if omh_skill_display_name(name) != name
)

# One message per legacy input spelling the issue names, plus the bare `ulw`
# alias. Each must stay routable; none may produce a legacy identifier.
LEGACY_INPUT_MESSAGES = (
    "use ralplan to plan this rollout",
    "ultraqa the setup wizard with hostile install paths",
    "ultrawork this refactor until the tests pass",
    "ulw this refactor until the tests pass",
)

# The shape that builds a full research -> plan -> deliver -> review plan, so
# more than one ULW engine lands in the same emitted payload.
MULTI_STAGE_MESSAGE = (
    "Research current install friction, make a reviewed plan, implement with Codex, "
    "run code review, and sync docs for a PR."
)


def _canonical_ulw_route_plan(message: str) -> dict[str, object] | None:
    decision = route_chat_message(message, source="discord", limit=8)
    plan = public_route_payload(decision).get("workflow_route_plan")
    return plan if isinstance(plan, dict) else None


def _public_selected_workflow(message: str) -> str:
    """Return the workflow identifier the public route explanation exposes."""
    decision = route_chat_message(message, source="discord", limit=8)
    return str(public_route_payload(decision)["route_explanation"]["selected_workflow"])


def _canonical_ulw_plan_identifiers(plan: dict[str, object]) -> list[str]:
    """Return every workflow identifier exposed by a public route plan."""
    steps = plan.get("steps", [])
    identifiers = [str(step["skill"]) for step in steps if isinstance(step, dict)]
    identifiers.append(str(plan.get("primary_skill", "")))
    next_action = str(plan.get("next_action", ""))
    identifiers.append(next_action.removeprefix("start_with_"))
    return [value for value in identifiers if value]


class CanonicalUlwWorkflowNameTests(unittest.TestCase):
    """Canonical ULW identifiers on the public routing surface (issue #1249)."""

    def test_route_plan_emits_only_canonical_ulw_names(self) -> None:
        plan = _canonical_ulw_route_plan(MULTI_STAGE_MESSAGE)
        self.assertIsNotNone(plan, "the multi-stage request must build a route plan")
        assert plan is not None

        identifiers = _canonical_ulw_plan_identifiers(plan)
        stage_by_skill = {
            str(step["stage"]): str(step["skill"])
            for step in plan["steps"]  # type: ignore[index]
            if isinstance(step, dict)
        }
        self.assertEqual(stage_by_skill.get("plan"), "ulw-plan")
        self.assertEqual(stage_by_skill.get("deliver"), "ulw-work")
        self.assertEqual(plan["primary_skill"], "ulw-work")
        for identifier in identifiers:
            self.assertNotIn(
                identifier,
                LEGACY_ULW_KEYS,
                f"public route plan emitted legacy ULW name {identifier!r}",
            )

    def test_legacy_ulw_names_stay_accepted_as_input(self) -> None:
        for message in LEGACY_INPUT_MESSAGES:
            with self.subTest(message=message):
                selected = _public_selected_workflow(message)
                self.assertTrue(
                    selected.startswith("ulw-"),
                    f"{message!r} resolved to {selected!r}, not a canonical ULW name",
                )
                self.assertNotIn(selected, LEGACY_ULW_KEYS)

    def test_verify_stage_emits_the_canonical_qa_name(self) -> None:
        selected = _public_selected_workflow(
            "ultraqa the setup wizard with hostile install paths and stale config"
        )
        self.assertEqual(selected, "ulw-qa")


class RouterContentTests(unittest.TestCase):
    def test_ulw_context_is_a_workflow_engine(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        definition = definitions["context"]

        self.assertEqual(omh_skill_display_name("context"), "ulw-context")
        self.assertIn("context", installable_skill_names())
        self.assertEqual(definition.hermes_role, "planner")
        self.assertEqual(definition.category, "clarification")
        self.assertEqual(definition.phase, "terminology-alignment")
        self.assertEqual(definition.capability_family, "")
        self.assertIn("PROJECT_TERMS.md", " ".join(definition.required_inputs))
        self.assertIn("prepared_not_observed", " ".join(definition.final_checklist))

        templates = {template.name: template.content for template in builtin_skill_templates()}
        self.assertIn("context", templates)
        self.assertIn('name: "ulw-context"', templates["context"])
        references = {
            (template.skill_name, template.relative_path): template.content
            for template in builtin_skill_reference_templates()
        }
        self.assertEqual(
            {
                path
                for skill, path in references
                if skill == "context"
            },
            {"references/project-terms.md", "references/decision-frontier.md"},
        )
        self.assertIn("omh-project-terms/v1", references[("context", "references/project-terms.md")])
        self.assertIn("dependency-ready frontier", references[("context", "references/decision-frontier.md")])

    def test_ulw_context_has_reciprocal_sibling_boundaries(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        context = definitions["context"]
        context_boundaries = " ".join(context.do_not_use_when).casefold()

        for sibling in ("deep-interview", "ralplan", "memory-new", "memory-sync", "oh-my-hermes"):
            with self.subTest(sibling=sibling):
                self.assertIn(sibling, context_boundaries)
        self.assertIn("context", " ".join(definitions["deep-interview"].do_not_use_when).casefold())
        self.assertIn("context", " ".join(definitions["ralplan"].do_not_use_when).casefold())
        self.assertNotIn("dispatch packet", frontmatter_description(context).casefold())
        self.assertNotIn("핸드오프", frontmatter_description(context).casefold())

    def test_docs_readme_does_not_reference_removed_readme_anchors(self) -> None:
        docs_index = Path("docs/README.md").read_text(encoding="utf-8")
        root_readme = Path("README.md").read_text(encoding="utf-8")
        headings = {
            re.sub(r"[^a-z0-9 -]", "", heading.lower()).replace(" ", "-")
            for heading in re.findall(r"^#{1,6}\s+(.+)$", root_readme, flags=re.MULTILINE)
        }

        for anchor in re.findall(r"\]\(\.\./README\.md#([^)]+)\)", docs_index):
            self.assertIn(anchor, headings, f"docs/README.md links to missing README anchor #{anchor}")

    def test_catalog_index_reference_stays_fresh_and_budgeted(self) -> None:
        # catalog-index.md carries one name-and-description line per routable
        # skill, so it grows with the catalog and with description length; it
        # has its own byte ceiling, asserted below with the history of every
        # raise (26,934 bytes at the last one). The escalation is to shed
        # low-value skills or drop to name-only lines, or raise the ceiling
        # deliberately — never silent growth past a gate.
        from omh.skills.catalog import routable_definitions
        from omh.skills.render import _router_catalog_index_reference

        rendered = _router_catalog_index_reference()
        on_disk = Path("skills/omh-routing/references/catalog-index.md").read_text(encoding="utf-8")
        self.assertEqual(on_disk, rendered)

        # 20,000 -> 20,800: the `web-research` split and the `codebase-uml`
        # catalog row each added one index line; one name-and-hook line per
        # new skill is the growth this index is supposed to have, and the
        # ceiling keeps ~3% headroom.
        # 20,800 -> 21,400: the `refactor-plan` catalog row (20,831 measured)
        # joined the index; one name-and-hook line per new skill, ~2.6%
        # headroom kept.
        # 21,400 -> 22,000: the `inference-serving` and `tech-debt-audit`
        # catalog rows (21,406 measured) joined the index; one name-and-hook
        # line per new skill, ~2.7% headroom kept.
        # 22,000 -> 22,700: `apple-design` adds one platform-design index
        # line (22,038 measured); this retains ~3% headroom.
        # 23,000 -> 23,800: `long-document-reading` adds one name-and-hook
        # index line (23,079 measured); one line per new skill, ~3% headroom
        # kept.
        # 23,800 -> 25,000: the six default-installed `jev-*` skills add six
        # name-and-hook index lines (24,317 measured); one line per new
        # skill, ~2.8% headroom kept.
        # 25,000 -> 27,700: every description now opens on the user's
        # situation before what the skill produces (26,934 measured), so the
        # shortlist says when each skill applies; about 20 bytes per line,
        # ~2.9% headroom kept.
        # 27,700 -> 28,700: `app-debugging`, `commit-pr-authoring`, and
        # `git-workflow` (#1709, #1711, #1695) add three name-and-hook lines
        # (27,904 measured); one line per new skill, ~2.8% headroom kept.
        # 28,700 -> 29,500: `relational-db`, `security-event-response`, and
        # `release-cut` (#1692, #1694, #1693) add three more lines (28,729
        # measured); one line per new skill, ~2.7% headroom kept.
        # 29,500 -> 30,300: `agent-instructions`, `iac-change`, and
        # `data-pipelines` (#1713, #1566, #1565) add three more lines (29,542
        # measured); one line per new skill, ~2.5% headroom kept.
        # 30,300 -> 31,300: `model-finetuning`, `mobile-release`, and
        # `internal-audit` (#1567, #1568, #1569) add three more lines (30,459
        # measured); one line per new skill, ~2.7% headroom kept.
        # 31,300 -> 32,300: `dag-ulw` adds one line (31,416 measured with it;
        # the skills added since the last raise had used the rest); ~2.8%
        # headroom kept.
        # Three optional science index entries; no eager toolkit bytes.
        # 33,000 -> 33,194: `systematic-review` adds one 194-byte index line
        # (32,978 -> 33,172 measured); the existing 22-byte allowance is kept,
        # not widened.
        # 33,194 -> 33,236: the memory-new and memory-sync index lines name omh_memory recall for
        # a past decision (33,172 -> 33,214 measured); the same 22-byte allowance is kept.
        # 33,236 -> 33,274: descriptions backtick the sibling they hand to, so the rewrite can give it its
        # label (33,214 -> 33,252 measured); the same 22-byte allowance is kept.
        # 33,274 -> 33,622: `model-compression` adds its index entry (33,138 ->
        # 33,486 measured, +348); the existing allowance is kept, not widened.
        # 33,622 -> 33,892: `skill-eval` adds its index entry (33,486 -> 33,756
        # measured, +270); the existing allowance is kept, not widened.
        # 33,892 -> 34,218: `app-work-intake` adds its index entry (33,714 ->
        # 34,040 measured on main 04ea74a2e, +326); the 178-byte allowance is kept.
        # 34,218 -> 34,468: `bot-template` adds its index entry (34,040 -> 34,290
        # measured, +250); the existing allowance is kept, not widened.
        # 34,468 -> 34,836: `heretic` adds its index entry (34,290 -> 34,658
        # measured, +368); the existing allowance is kept, not widened.
        # 34,836 -> 35,042: `mobile-pair` adds its index entry (+206 measured).
        self.assertLess(len(rendered.encode("utf-8")), 35_042)
        for line in rendered.splitlines():
            self.assertLess(len(line.encode("utf-8")), 400, line)

        skill_lines = [line for line in rendered.splitlines() if line.startswith("- `")]
        names = [line.split("`")[1] for line in skill_lines]
        # The shortlist names skills by the label a host can actually invoke
        # (the installed directory / slash-command name), never the internal
        # canonical key — a shortlist entry the host cannot type is a dead
        # recommendation.
        expected = [
            omh_skill_display_name(definition.name)
            for definition in sorted(routable_definitions(), key=lambda definition: definition.name)
        ]
        self.assertEqual(names, expected)
        self.assertEqual(len(names), len(set(names)))

        self.assertIn("`omh recommend \"<request>\" --json --limit 3` stays authoritative", rendered)
        self.assertIn("Never paste full catalog dumps into chat context", rendered)
        self.assertIn("references/workflow-registry.md", rendered)

        router = next(skill for skill in builtin_skill_templates() if skill.name == "oh-my-hermes")
        self.assertIn(
            "`references/catalog-index.md` for the full-catalog shortlist",
            router.content,
        )
        self.assertIn("never paste full catalog dumps into chat", router.content)

        registry = next(
            template.content
            for template in builtin_skill_reference_templates()
            if template.relative_path == "references/workflow-registry.md"
        )
        self.assertIn("references/catalog-index.md", registry)

        meta_router = next(skill for skill in builtin_skill_templates() if skill.name == "meta-router")
        self.assertIn("references/catalog-index.md", meta_router.content)
        self.assertIn("Never run `omh docs workflows --json` or `omh list --json` in chat context", meta_router.content)

    def test_router_documents_best_effort_and_recovery(self) -> None:
        router = next(skill for skill in builtin_skill_templates() if skill.name == "oh-my-hermes")
        references = {
            (Path(template.skill_name) / template.relative_path).as_posix(): template.content
            for template in builtin_skill_reference_templates()
        }
        workflow_registry = references["oh-my-hermes/references/workflow-registry.md"]
        wrapper_routing = references["oh-my-hermes/references/wrapper-routing.md"]
        progress_reporting = references["oh-my-hermes/references/coding-handoff-progress-reporting.md"]
        maintenance = references["oh-my-hermes/references/operator-maintenance.md"]
        evidence = references["oh-my-hermes/references/evidence-boundaries.md"]

        # Measured 12,568 bytes after the structural-code-search pointer lines
        # joined the Progressive Disclosure and Recovery lists (2026-08); 13,000
        # keeps ~3.3% headroom while still forcing the router skill to stay a
        # compact index rather than a second catalog.
        # 13,000 -> 13,300: the router tail carries the reply rule (user's
        # words, host's voice, record terms stay in records); 13,047 measured.
        # 13,300 -> 13,600: the same tail gives the persona the reply
        # language, speech level, endings, and progress updates, with the
        # user's language as the fallback; 13,329 measured.
        # 13,600 -> 13,900: the tail's one reply line takes back the
        # turn-ending rule (delivered work ends without a question; a choice
        # the person asked to make ends on one specific question); 13,701 measured.
        self.assertLess(len(router.content.encode("utf-8")), 13_900)
        self.assertIn("best-effort Hermes prompt guidance", router.content)
        self.assertIn("does not override Hermes core routing", router.content)
        self.assertIn(router_keyword_summary(), router.content)
        self.assertIn(router_keyword_summary(), WORKSPACE_SNIPPET)
        for skill_name in ROUTER_KEYWORD_SKILLS:
            self.assertIn(f"`{skill_name}`", workflow_registry)
            self.assertIn(f"`{skill_name}`", WORKSPACE_SNIPPET)
        self.assertIn(
            "`workflow-learning`: `workflow-learning`, `workflow learning`, `route-signal`, "
            "`self-improvement store routing`, `store route review`, `memory skill wiki routing`, `learning trace`",
            workflow_registry,
        )
        self.assertIn("OMH Awareness Primer", router.content)
        self.assertIn("Retained knowledge", router.content)
        self.assertIn("`wiki`", router.content)
        self.assertIn("Materials and visual summaries", router.content)
        self.assertIn(
            "`design-quality-gate`, `frontend`, `accessibility-audit`, `visual-qa`, `materials-package`, `img-summary`, `report-package`, `deliverable-package`",
            router.content,
        )
        self.assertNotIn("`frontend`, `accessibility-audit`, `visual-qa`, `materials-package`, `img-summary`, `report-package`, `deliverable-package`, `wiki`", router.content)
        self.assertIn("Coding handoff", router.content)
        self.assertIn("omh chat route", router.content)
        self.assertIn("omh coding delegate", wrapper_routing)
        self.assertIn("deterministic wrapper-side decision layer", router.content)
        self.assertIn("Normal users should talk to Hermes Agent", router.content)
        self.assertIn("Direct Picker Aliases", router.content)
        self.assertIn("show a command preview with exactly one top-level suggestion: `omh`", router.content)
        self.assertIn("omh chat native-command --source discord", router.content)
        self.assertIn("omh_command_fallback_card/v1", router.content)
        self.assertIn("`./omh`, `/omh`, `./skills`, or `/skills`", router.content)
        self.assertIn("coding-handoff-progress-reporting.md", router.content)
        self.assertIn("Active Narration", progress_reporting)
        self.assertIn("observed executor handle", progress_reporting)
        self.assertIn("PR metadata", progress_reporting)
        self.assertIn("merge records", progress_reporting)
        self.assertIn("Keep real skill names unchanged", router.content)
        self.assertIn("chat_response.state.skill_picker.options", router.content)
        self.assertIn("Do not make the user approve `omh list`", router.content)
        self.assertIn("executor_readiness/v1", router.content)
        self.assertIn("retry only after that state changes", wrapper_routing)
        self.assertIn("Hermes-native install paths should converge", router.content)
        self.assertIn("skills.external_dirs", router.content)
        self.assertIn("workflow-registry.md", router.content)
        self.assertIn("harness-registry.md", router.content)
        self.assertIn("wrapper-routing.md", router.content)
        self.assertIn("operator-maintenance.md", router.content)
        self.assertIn("evidence-boundaries.md", router.content)
        self.assertIn("Role Registry", workflow_registry)
        self.assertIn("Installed workflow skill policies live in generated workflow skills", workflow_registry)
        self.assertIn("Hermes should retain routing, web/source research, deep interview, planning, status, and evidence narration", router.content)
        self.assertIn("selected executor/runtime profile", router.content)
        self.assertIn("prepared_not_observed", router.content)
        self.assertIn("operator_maintenance_command", maintenance)
        self.assertIn("run_requested_command", maintenance)
        self.assertIn("compact human summaries", maintenance)
        self.assertIn("Multi-Agent Target Awareness", evidence)
        self.assertIn("omh_target_topology/v1", evidence)
        self.assertIn("single_to_multi", evidence)
        self.assertIn("skills_list", router.content)
        self.assertIn("skill_view", router.content)
        self.assertIn("name collides", router.content)

    def test_context_surfaces_stay_within_compact_budgets(self) -> None:
        from omh.plugin_bundle.omh.tools.capability_tool import OMH_CAPABILITIES_SCHEMA
        from omh.plugin_bundle.omh.tools.chat_tool import OMH_INTERACT_SCHEMA
        from omh.plugin_bundle.omh.tools.context_tool import OMH_CONTEXT_SCHEMA
        from omh.plugin_bundle.omh.tools.evidence_tool import OMH_EVIDENCE_SCHEMA
        from omh.plugin_bundle.omh.tools.hud_tool import OMH_HUD_SCHEMA
        from omh.plugin_bundle.omh.tools.probe_tool import OMH_PROBE_SCHEMA
        from omh.plugin_bundle.omh.tools.recommend_tool import OMH_RECOMMEND_SCHEMA
        from omh.plugin_bundle.omh.tools.role_tool import OMH_ROLE_SCHEMA
        from omh.plugin_bundle.omh.tools.status_tool import OMH_STATUS_SCHEMA
        from omh.wrapper.contract import build_chat_interaction_payload

        router = next(skill for skill in builtin_skill_templates() if skill.name == "oh-my-hermes")
        # Measured 12,568 bytes after the structural-code-search pointer lines
        # joined the Progressive Disclosure and Recovery lists (2026-08); 13,000
        # keeps ~3.3% headroom while still forcing the router skill to stay a
        # compact index rather than a second catalog.
        # 13,000 -> 13,300: the router tail carries the reply rule (user's
        # words, host's voice, record terms stay in records); 13,047 measured.
        # 13,300 -> 13,600: the same tail gives the persona the reply
        # language, speech level, endings, and progress updates, with the
        # user's language as the fallback; 13,329 measured.
        # 13,600 -> 13,900: the tail's one reply line takes back the
        # turn-ending rule (delivered work ends without a question; a choice
        # the person asked to make ends on one specific question); 13,701 measured.
        self.assertLess(len(router.content.encode("utf-8")), 13_900)
        # 24,500 -> 25,300: workflow-registry.md carries one row per routable
        # workflow, so the `web-research` split and the `codebase-uml` row
        # together took it past the old ceiling; one row per new skill, and
        # the ceiling keeps ~2% headroom.
        # 25,300 -> 26,000: workflow-registry.md carries one row per routable
        # workflow (25,456 measured with the `inference-serving` row); one row
        # per new skill, ~2% headroom kept.
        # 26,000 -> 27,500: omh-docs and github-issue-intake each add one
        # measured registry row while preserving bounded per-row headroom.
        # 28,000 -> 28,900: workflow-registry.md carries one row per routable
        # workflow, and the `application-threat-model` row (#1564) took it to
        # 28,195. One row per new skill is the growth this registry is supposed
        # to have; the ceiling keeps ~2.4% headroom.
        # 28,900 -> 29,700: the six `jev-*` skills add six registry rows
        # (28,963 measured); one row per new skill, ~2.5% headroom kept.
        # 29,700 -> 30,500: `app-debugging`, `commit-pr-authoring`,
        # `git-workflow`, and `relational-db` (#1709, #1711, #1695, #1692) add
        # four registry rows (29,798 measured); one row per new skill, ~2.4%
        # headroom kept.
        # 30,500 -> 31,300: `security-event-response`, `release-cut`,
        # `agent-instructions`, and `iac-change` (#1694, #1693, #1713, #1566)
        # add four registry rows (30,658 measured); one row per new skill,
        # ~2.1% headroom kept.
        # 31,300 -> 32,300: `data-pipelines`, `model-finetuning`,
        # `mobile-release`, and `internal-audit` (#1565, #1567, #1568, #1569)
        # add four registry rows (31,464 measured); one row per new skill,
        # ~2.6% headroom kept.
        # 32,300 -> 33,100: `market-research` and `show-reel` add two registry
        # rows (32,367 measured); one row per new skill, ~2.3% headroom kept.
        for template in builtin_skill_reference_templates():
            # Only workflow-registry grows: 32,874 -> 33,118 measured bytes
            # on clean 85673e100 -> career candidate. Its intact English
            # retrieval row costs 227 and operator membership costs 17.
            # No optional prose can be cut here without trimming triggers.
            # 33,100 -> 33,344 adds exactly those 244 bytes, preserving the
            # existing 226-byte allowance (less than the historical ~2%).
            # The feature regression reconstructs and pins the legacy rows;
            # every other reference keeps the original 33,100 ceiling.
            # 33,344 -> 33,565: merged with main, the registry measures 33,561:
            # main's 33,340 (ru pack and repro-audit rows) plus sprite-forge's
            # 221-byte row and operator token. Each side alone fit; main's
            # 4-byte headroom is kept, not widened.
            # 33,565 -> 33,841: `systematic-review` adds its 255-byte trigger
            # row and 21-byte researcher token (33,561 -> 33,837 measured); the
            # same 4-byte headroom is kept.
            # catalog-index takes its own ceiling, the one the index test
            # above holds: `systematic-review`'s 194-byte line moves it past
            # 33,100 (33,172 measured).
            if template.skill_name == "oh-my-hermes" and template.relative_path == "references/workflow-registry.md":
                # 33,841 -> 34,079: `model-compression` adds its 217-byte trigger
                # row and 21-byte planner token (33,808 -> 34,046 measured, +238);
                # the existing headroom is kept.
                # 34,079 -> 34,283: `skill-eval` adds its 190-byte trigger row and
                # 14-byte tracker token (34,046 -> 34,250 measured, +204).
                # 34,283 -> 34,492: `app-work-intake` adds its trigger row and
                # token (34,250 -> 34,459 measured on main 04ea74a2e, +209).
                # 34,492 -> 34,641: `bot-template` adds its 133-byte trigger row and
                # 16-byte operator token (34,459 -> 34,608 measured, +149).
                # 34,641 -> 34,807: `heretic` adds its trigger row and planner
                # token (34,608 -> 34,774 measured, +166); the headroom is kept.
                # 34,807 -> 35,028: `mobile-pair` adds its trigger row and operator
                # token (+221 measured).
                limit = 35_028
            elif template.skill_name == "oh-my-hermes" and template.relative_path == "references/catalog-index.md":
                limit = 35_042
            else:
                limit = 33_100
            self.assertLess(len(template.content.encode("utf-8")), limit, template.relative_path)

        schemas = (
            OMH_CAPABILITIES_SCHEMA,
            OMH_CONTEXT_SCHEMA,
            OMH_EVIDENCE_SCHEMA,
            OMH_HUD_SCHEMA,
            OMH_INTERACT_SCHEMA,
            OMH_PROBE_SCHEMA,
            OMH_RECOMMEND_SCHEMA,
            OMH_ROLE_SCHEMA,
            OMH_STATUS_SCHEMA,
        )
        for schema in schemas:
            with self.subTest(tool=schema["name"]):
                self.assertLessEqual(len(schema["description"]), 260)

        maintenance_payload = build_chat_interaction_payload("omh update", source="discord")
        route_payload = build_chat_interaction_payload("웹서치해서 최신 자료 정리해줘", source="discord")
        context_payload = build_chat_interaction_payload("what can OMH do?", source="discord")
        self.assertLess(len(json.dumps(maintenance_payload, sort_keys=True)), 25_000)
        # Raised from 15,000 with PR #657's display names, then from 15,500 when
        # the public payload path was unified with the direct router path: the
        # wrapper had been silently missing `input_language` and skill
        # governance, and gaining the fields every direct caller already had
        # moved the measured payload 15,017 -> 15,963 (537 B of headroom under
        # the old 16,500 ceiling). Raised again to 18,500 when the research
        # card's copy grew to cover the whole merged engine (declared depth,
        # reference-implementation study, contested-claim gating) instead of
        # only the current-evidence half: this probe uses the Korean message,
        # whose body JSON-escapes Hangul at 6 bytes per character and is
        # embedded 5 times across the body and messenger renderings, so the
        # 117 -> 204 character body (+87) costs ~1.8KB of escaped text and
        # ~2.0KB of payload (15,963 -> 17,974). Raised once more to 19,000 when
        # the recommendation policy for the same skill took the merged identity:
        # `evidence_boundary` is embedded 5 times and `wrapper_guidance` 3, so
        # naming declared depth, reference-implementation study, contested-claim
        # gating, and the deep_research_dossier/v1 boundary cost another ~0.7KB
        # (17,974 -> 18,666, leaving 334 B of headroom). Raised to 20,000 when
        # messenger_rendering gained `chunked_body_texts`, the always-present
        # deterministic chunk list adapters post verbatim: when the body fits
        # the platform ceiling the list holds the body once more, and the
        # rendering block is embedded across the payload, so the duplicate
        # costs ~1.0KB on this probe (18,666 -> 19,665, leaving 335 B of
        # headroom). Raised to 20,500 when `routing_input_language` began
        # naming `trigger_backed_scripts`: the payload already said a script
        # was `model_selection_required`, and listing the scripts the shipped
        # trigger language packs do cover is what lets a reader check that
        # verdict instead of taking it. The block is embedded three times, so
        # the list plus its one-line boundary edit costs ~0.4KB on this probe
        # (19,665 -> 20,059, leaving 441 B of headroom). Deliberate raises for
        # named content changes, not room for silent growth.
        self.assertLess(len(json.dumps(route_payload, sort_keys=True)), 20_500)
        # Raised from 61,000 with the same public/direct path unification: the
        # context payload also gains input_language and skill governance
        # (measured 61,841). Raised to 64,000 alongside the route-payload
        # raise above for the same `chunked_body_texts` duplicate in every
        # embedded messenger rendering (measured 63,474). Deliberate, named,
        # not room for silent growth. Raised to 65,000 when `apple-design`
        # added its prepared-only platform guidance (measured 64,061), leaving
        # bounded headroom for a future named catalog change. Raised to 66,000
        # when `show-reel` joined the materials lane: main measured 64,997 with
        # `market-research`, and the new lane entry takes it to 65,010.
        self.assertLess(len(json.dumps(context_payload, sort_keys=True)), 66_000)

    def test_role_surface_docs_match_catalog_and_avoid_runtime_claims(self) -> None:
        roles_doc = Path("docs/ROLES.md").read_text(encoding="utf-8")

        self.assertEqual(roles_doc, roles_reference_markdown())
        self.assertIn("request-to-handoff", roles_doc)
        self.assertIn("OMH Role Context", roles_doc)
        self.assertIn("OMH workflow-layer responsibility context", roles_doc)
        self.assertIn("Normal users talk to Hermes", roles_doc)
        self.assertIn("roles are responsibility descriptors, not runtime agents", roles_doc.lower())
        for role in role_definitions():
            role_file = Path("roles") / f"{role.id}.md"
            plugin_role_file = Path("src/plugin_bundle/omh/references") / f"role-{role.id}.md"
            text = role_file.read_text(encoding="utf-8")
            self.assertEqual(text, role_file_markdown(role))
            if plugin_role_file.exists():
                self.assertEqual(plugin_role_file.read_text(encoding="utf-8"), role_file_markdown(role))
            self.assertIn("responsibility descriptor, not a runtime agent", text)
            self.assertIn("OMH Role Context", text)
            self.assertIn("prepared guidance only", text)
            self.assertIn(role.evidence_boundary, text)
            self.assertNotIn("secretly", text.lower())
            if role.id == "handoff-guide":
                self.assertIn("not executor/runtime dispatch", text)

    def test_core_skill_set_contains_major_installed_workflows(self) -> None:
        names = {skill.name for skill in builtin_skill_templates()}
        installable_names = {definition.name for definition in installable_skill_definitions()}

        for expected in {
            "ultrawork",
            "deep-interview",
            "research",
            "research-brief",
            "research-department",
            "strategy-brief",
            "meeting-brief",
            "feedback-triage",
            "ops-review",
            "operating-rhythm",
            "report-package",
            "materials-package",
            "img-summary",
            "frontend",
            "accessibility-audit",
            "visual-qa",
            "browser-operator",
            "workspace-file-operator",
            "command-operator",
            "connector-operator",
            "live-info-operator",
            "data-analysis",
            "build-failure-triage",
            "workspace-audit",
            "production-audit",
            "verification-gate",
            "agent-evaluation",
            "rules-distill",
            "codebase-onboarding",
            "codegraph-refresh",
            "skill-scout",
            "skill-health",
            "context-budget-review",
            "security-safety-review",
            "automation-blueprint",
            "reliability-review",
            "idea-to-deploy",
            "cto-loop",
            "deploy-and-monitor",
            "loop",
            "ultraqa",
            "plan",
            "ralplan",
            "code-review",
            "memory-sync",
            "deliverable-package",
        }:
            self.assertIn(expected, names)
        self.assertEqual(names, installable_names)

    def test_feature_surface_exposure_projection_is_explicit(self) -> None:
        installable_names = {definition.name for definition in installable_skill_definitions()}
        routable_names = {definition.name for definition in routable_definitions()}
        template_names = {skill.name for skill in builtin_skill_templates()}

        for name, (exposure, installable) in FEATURE_SURFACE_EXPOSURES.items():
            with self.subTest(name=name):
                payload = skill_exposure_payload(name)
                self.assertEqual(payload["exposure"], exposure)
                self.assertEqual(payload["install_visibility"], installable)
                self.assertIn(name, routable_names)
                self.assertEqual(name in installable_names, installable)
                self.assertEqual(name in template_names, installable)
                self.assertIn("preferred_usage", payload)
                if installable:
                    self.assertIn("installable", payload["projections"])
                    self.assertFalse(payload["compatibility_alias"])
                else:
                    self.assertNotIn("installable", payload["projections"])
                    self.assertTrue(payload["compatibility_alias"])

    def test_quality_evidence_reference_is_not_a_chat_routing_target(self) -> None:
        routable_names = {definition.name for definition in routable_definitions()}
        self.assertNotIn("quality-evidence-loop", routable_names)
        exposure = skill_exposure_payload("quality-evidence-loop")
        self.assertEqual(exposure["exposure"], "workflow_reference")
        self.assertEqual(exposure["projections"], ["workflow_reference"])
        self.assertFalse(exposure["install_visibility"])

        for message in ("quality-evidence-loop prepare QA scenarios", "quality evidence"):
            with self.subTest(message=message):
                decision = chat_module.route_chat_message(message, source="discord")
                self.assertNotEqual(decision["selected_skill"], "quality-evidence-loop")
                self.assertNotIn(
                    "quality-evidence-loop",
                    {recommendation["skill"] for recommendation in decision["recommendations"]},
                )

    def test_feature_surface_exposure_contract_is_explicit_for_every_generated_surface(self) -> None:
        feature_surface_names = {
            definition.name
            for definition in builtin_definitions()
            if definition.quality_tier == "workflow-surface-gated"
        }
        generated_surface_exposures = set(FEATURE_SURFACE_EXPOSURES) - {
            "automation-blueprint",
            "design-quality-gate",
            "frontend",
            "accessibility-audit",
            "visual-qa",
            "build-failure-triage",
        }

        self.assertEqual(feature_surface_names, generated_surface_exposures)
        for name in feature_surface_names:
            with self.subTest(name=name):
                self.assertNotEqual(skill_exposure_payload(name)["exposure"], "direct_skill")

    def test_g1_to_g10_use_case_catalog_is_complete_and_boundary_safe(self) -> None:
        payload = list_use_cases()

        self.assertEqual(payload["schema_version"], "omh_use_case_catalog/v1")
        self.assertEqual(payload["count"], 10)
        self.assertEqual([case.goal for case in USE_CASES], [f"G{index}" for index in range(1, 11)])
        installable_names = {skill.name for skill in builtin_skill_templates()}
        routable_names = {definition.name for definition in routable_definitions()}
        harnesses = {harness.name for harness in builtin_harnesses()}
        playbooks = {playbook["id"] for playbook in list_playbooks()["playbooks"]}
        playbook_doc = Path("docs/APPLICATION_CASES.md").read_text(encoding="utf-8")
        for case in USE_CASES:
            with self.subTest(case=case.id):
                exposure = skill_exposure_payload(case.primary_skill)
                self.assertIn(case.primary_skill, routable_names)
                self.assertEqual(case.primary_skill in installable_names, exposure["install_visibility"])
                self.assertIn(case.harness, harnesses)
                self.assertIn(case.playbook, playbooks)
                self.assertTrue(case.feature_surface.startswith(f"{case.primary_skill} "))
                self.assertTrue(case.direct_skill_invocation.startswith(f"${case.primary_skill} "))
                self.assertIn(case.primary_skill, case.hermes_chat_prompt)
                self.assertNotIn("secret", case.evidence_boundary.lower())
                self.assertNotIn("hidden", case.evidence_boundary.lower())
                self.assertIn(case.goal, playbook_doc)
                self.assertIn(case.primary_skill, playbook_doc)
        self.assertIn("G1-G10", playbook_doc)
        self.assertIn("omh cases list --json", playbook_doc)

    def test_recommendation_policies_are_data_driven_for_business_categories(self) -> None:
        expected = {
            "research": "run_hermes_research",
            "strategy": "prepare_strategy_brief",
            "meeting": "prepare_meeting_brief",
            "triage": "triage_feedback",
            "operations": "prepare_ops_review",
            "delivery": "present_app_delivery_loop",
            "leadership": "run_cto_loop",
            "monitoring": "prepare_deploy_monitor_plan",
            "goal-loop": "assess_loopability",
            "process": "start_delivery_cycle",
            "materials": "prepare_material_package",
        }

        for category, next_action in expected.items():
            with self.subTest(category=category):
                self.assertEqual(recommend_module._CATEGORY_POLICIES[category].next_action, next_action)

        self.assertEqual(recommend_module._SKILL_POLICIES["cancel"].next_action, "cancel")
        self.assertEqual(recommend_module._SKILL_POLICIES["operating-rhythm"].next_action, "prepare_operating_record")
        self.assertEqual(recommend_module._SKILL_POLICIES["report-package"].next_action, "prepare_report_package")
        self.assertEqual(recommend_module._SKILL_POLICIES["materials-package"].next_action, "prepare_material_package")
        self.assertEqual(recommend_module._SKILL_POLICIES["img-summary"].next_action, "prepare_visual_prompt_card")
        self.assertEqual(recommend_module._SKILL_POLICIES["frontend"].next_action, "prepare_frontend_handoff")
        self.assertEqual(recommend_module._SKILL_POLICIES["accessibility-audit"].next_action, "prepare_accessibility_audit")
        self.assertIn("WCAG 2.2", recommend_module._SKILL_POLICIES["accessibility-audit"].wrapper_guidance)
        self.assertIn("screen-reader", recommend_module._SKILL_POLICIES["accessibility-audit"].evidence_boundary)
        self.assertEqual(recommend_module._SKILL_POLICIES["visual-qa"].next_action, "prepare_visual_qa")
        self.assertIn("browser_interaction_trace/v1", recommend_module._SKILL_POLICIES["visual-qa"].wrapper_guidance)
        self.assertIn("click-path", recommend_module._SKILL_POLICIES["visual-qa"].evidence_boundary)
        self.assertEqual(recommend_module._SKILL_POLICIES["browser-operator"].next_action, "prepare_browser_operator_card")
        self.assertIn("browser_task_card/v1", recommend_module._SKILL_POLICIES["browser-operator"].wrapper_guidance)
        self.assertIn("credential", recommend_module._SKILL_POLICIES["browser-operator"].evidence_boundary)
        self.assertEqual(
            recommend_module._SKILL_POLICIES["workspace-file-operator"].next_action,
            "prepare_workspace_file_operator_card",
        )
        self.assertIn(
            "workspace_file_task_card/v1",
            recommend_module._SKILL_POLICIES["workspace-file-operator"].wrapper_guidance,
        )
        self.assertIn("destructive", recommend_module._SKILL_POLICIES["workspace-file-operator"].evidence_boundary)
        self.assertEqual(recommend_module._SKILL_POLICIES["workspace-audit"].next_action, "prepare_workspace_audit")
        self.assertEqual(recommend_module._SKILL_POLICIES["production-audit"].next_action, "prepare_production_audit")
        self.assertEqual(
            recommend_module._SKILL_POLICIES["build-failure-triage"].next_action,
            "prepare_build_failure_triage",
        )
        self.assertIn(
            "failure_log_digest/v1",
            recommend_module._SKILL_POLICIES["build-failure-triage"].wrapper_guidance,
        )
        self.assertIn(
            "command rerun",
            recommend_module._SKILL_POLICIES["build-failure-triage"].evidence_boundary,
        )
        self.assertEqual(recommend_module._SKILL_POLICIES["verification-gate"].next_action, "prepare_verification_gate")
        # #1782: the three lanes whose output the completion store keeps are
        # told where it goes in one shared sentence, and told it stays a
        # declaration there.
        for lane, kind in (("verification-gate", "verification"), ("code-review", "review"), ("ultraqa", "qa")):
            guidance = recommend_module._SKILL_POLICIES[lane].wrapper_guidance
            self.assertIn(f"`omh_todo action=record` (kind={kind})", guidance, lane)
            self.assertTrue(guidance.endswith("never observed evidence."), lane)
        # `code-review` is the review category plus that sentence: derived from
        # the category entry, so the two cannot drift apart.
        review = recommend_module._CATEGORY_POLICIES["review"]
        code_review = recommend_module._SKILL_POLICIES["code-review"]
        self.assertEqual(code_review.next_action, review.next_action)
        self.assertEqual(code_review.evidence_boundary, review.evidence_boundary)
        self.assertEqual(
            code_review.wrapper_guidance,
            review.wrapper_guidance + " " + recommend_module.RECORD_SENTENCE.format(
                subject="the ranked finding set (an empty list declares none found)", kind="review"
            ),
        )
        self.assertEqual(recommend_module._SKILL_POLICIES["agent-evaluation"].next_action, "prepare_agent_evaluation")
        self.assertEqual(recommend_module._SKILL_POLICIES["rules-distill"].next_action, "prepare_rules_distillation")
        self.assertEqual(recommend_module._SKILL_POLICIES["codebase-onboarding"].next_action, "prepare_codebase_onboarding")
        self.assertEqual(recommend_module._SKILL_POLICIES["codegraph-refresh"].next_action, "prepare_codegraph_refresh")
        self.assertEqual(recommend_module._SKILL_POLICIES["skill-scout"].next_action, "prepare_skill_scout")
        self.assertIn("skill_scout_recommendation/v1", recommend_module._SKILL_POLICIES["skill-scout"].wrapper_guidance)
        self.assertIn("external source trust", recommend_module._SKILL_POLICIES["skill-scout"].evidence_boundary)
        self.assertEqual(recommend_module._SKILL_POLICIES["skill-health"].next_action, "prepare_skill_health")
        self.assertIn("skill health card", recommend_module._SKILL_POLICIES["skill-health"].wrapper_guidance)
        self.assertIn("future routing is fixed", recommend_module._SKILL_POLICIES["skill-health"].evidence_boundary)
        self.assertEqual(recommend_module._SKILL_POLICIES["agent-debug"].next_action, "prepare_agent_debug")
        self.assertIn("agent_debug_report/v1", recommend_module._SKILL_POLICIES["agent-debug"].wrapper_guidance)
        self.assertIn("hidden state mutation", recommend_module._SKILL_POLICIES["agent-debug"].evidence_boundary)
        self.assertEqual(
            recommend_module._SKILL_POLICIES["failure-signal-audit"].next_action,
            "prepare_failure_signal_audit",
        )
        self.assertIn(
            "failure_signal_audit_plan/v1",
            recommend_module._SKILL_POLICIES["failure-signal-audit"].wrapper_guidance,
        )
        self.assertIn(
            "hidden failures no longer exist",
            recommend_module._SKILL_POLICIES["failure-signal-audit"].evidence_boundary,
        )
        self.assertEqual(recommend_module._SKILL_POLICIES["instinct-ledger"].next_action, "prepare_instinct_ledger")
        self.assertIn("instinct_ledger_plan/v1", recommend_module._SKILL_POLICIES["instinct-ledger"].wrapper_guidance)
        self.assertIn("global promotion", recommend_module._SKILL_POLICIES["instinct-ledger"].evidence_boundary)
        self.assertEqual(
            recommend_module._SKILL_POLICIES["context-budget-review"].next_action,
            "prepare_context_budget_review",
        )
        self.assertEqual(
            recommend_module._SKILL_POLICIES["security-safety-review"].next_action,
            "prepare_security_safety_review",
        )
        self.assertEqual(recommend_module._SKILL_POLICIES["paper-learning"].next_action, "prepare_paper_learning")
        self.assertEqual(recommend_module._SKILL_POLICIES["source-finder"].next_action, "prepare_source_finder_plan")
        self.assertEqual(recommend_module._SKILL_POLICIES["automation-blueprint"].next_action, "prepare_scheduled_ops_blueprint")
        self.assertEqual(recommend_module._SKILL_POLICIES["reliability-review"].next_action, "prepare_reliability_review")
        self.assertEqual(recommend_module._SKILL_POLICIES["github-event-ops"].next_action, "prepare_github_event_ops_card")
        self.assertEqual(recommend_module._SKILL_POLICIES["agent-board"].next_action, "prepare_agent_board_card")
        self.assertEqual(
            recommend_module._SKILL_POLICIES["memory-sync"].next_action,
            "prepare_memory_sync",
        )
        self.assertIn(
            "remember one bounded durable candidate",
            recommend_module._SKILL_POLICIES["memory-new"].wrapper_guidance,
        )
        self.assertIn("not_omh_reviewed", recommend_module._SKILL_POLICIES["memory-new"].evidence_boundary)
        self.assertIn(
            "no OMH surface invokes, applies, or observes",
            recommend_module._SKILL_POLICIES["memory-sync"].evidence_boundary,
        )
        self.assertIn("Korean routes", recommend_module._SKILL_POLICIES["memory-sync"].wrapper_guidance)
        self.assertEqual(recommend_module._SKILL_POLICIES["gateway-intent-card"].next_action, "prepare_gateway_intent_card")
        self.assertEqual(
            recommend_module._SKILL_POLICIES["executor-runtime-readiness"].next_action,
            "prepare_executor_runtime_readiness",
        )
        self.assertEqual(recommend_module._SKILL_POLICIES["deliverable-package"].next_action, "prepare_deliverable_package")
        self.assertEqual(recommend_module._SKILL_POLICIES["voice-operator"].next_action, "prepare_voice_operator_card")
        self.assertEqual(
            recommend_module._SKILL_POLICIES["external-connector-readiness"].next_action,
            "prepare_external_connector_readiness",
        )
        self.assertIn(
            "connector_trial_manifest/v1",
            recommend_module._SKILL_POLICIES["external-connector-readiness"].wrapper_guidance,
        )
        self.assertIn(
            "cost authorization",
            recommend_module._SKILL_POLICIES["external-connector-readiness"].evidence_boundary,
        )
        self.assertEqual(
            recommend_module._SKILL_POLICIES["physical-device-readiness"].next_action,
            "prepare_physical_device_readiness",
        )
        self.assertIn(
            "device_trial_manifest/v1",
            recommend_module._SKILL_POLICIES["physical-device-readiness"].wrapper_guidance,
        )
        self.assertIn(
            "heat command",
            recommend_module._SKILL_POLICIES["physical-device-readiness"].evidence_boundary,
        )
        self.assertEqual(recommend_module._SKILL_POLICIES["toolbelt-readiness"].next_action, "prepare_toolbelt_readiness")
        self.assertEqual(
            recommend_module._SKILL_POLICIES["harness-session-inventory"].next_action,
            "prepare_harness_session_inventory",
        )
        self.assertEqual(
            recommend_module._SKILL_POLICIES["ops-observability-card"].next_action,
            "prepare_ops_observability_card",
        )

        for helper in (
            recommend_module._next_action,
            recommend_module._evidence_boundary,
            recommend_module._wrapper_guidance,
        ):
            source = inspect.getsource(helper)
            self.assertIn("_policy_for", source)
            self.assertNotIn("if definition.category", source)

    def test_route_next_action_labels_cover_recommendation_policies(self) -> None:
        policies = (
            *recommend_module._SKILL_POLICIES.values(),
            *recommend_module._CATEGORY_POLICIES.values(),
            *recommend_module._HERMES_ROLE_POLICIES.values(),
            recommend_module._DEFAULT_POLICY,
        )
        actions = sorted({policy.next_action for policy in policies})

        missing = [
            action
            for action in actions
            if next_action_label(action) == action.replace("_", " ")
        ]

        self.assertEqual(missing, [])

    def test_repo_root_tap_skills_match_generated_templates(self) -> None:
        templates = {template.name: template for template in builtin_skill_templates()}
        reference_templates = {
            Path(template.skill_name) / template.relative_path: template for template in builtin_skill_reference_templates()
        }

        for name, template in templates.items():
            path = Path("skills") / omh_skill_display_name(name) / "SKILL.md"
            self.assertTrue(path.exists(), f"{path} should be present for Hermes skill taps")
            self.assertEqual(path.read_text(encoding="utf-8"), template.content)
        for rel_path, template in reference_templates.items():
            path = Path("skills") / omh_skill_display_name(rel_path.parts[0]) / Path(*rel_path.parts[1:])
            self.assertTrue(path.exists(), f"{path} should be present for Hermes skill tap references")
            self.assertEqual(path.read_text(encoding="utf-8"), template.content)

        self.assertEqual(
            {path.parent.name for path in Path("skills").glob("*/SKILL.md")},
            {omh_skill_display_name(name) for name in templates},
        )
        self.assertEqual(
            {path.relative_to(Path("skills")) for path in Path("skills").glob("*/references/*.md")},
            {
                Path(omh_skill_display_name(rel.parts[0])) / Path(*rel.parts[1:])
                for rel in reference_templates
            },
        )
        installable_surfaces = {name for name, (_, installable) in FEATURE_SURFACE_EXPOSURES.items() if installable}
        self.assertLessEqual(installable_surfaces, set(templates))
        hidden = set(FEATURE_SURFACE_EXPOSURES) - installable_surfaces
        for name in hidden:
            self.assertFalse((Path("skills") / name / "SKILL.md").exists(), f"{name} should stay routable only")

    def test_buzz_is_one_public_skill_with_internal_reference_lanes(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        self.assertIn("buzz", definitions)
        self.assertNotIn("buzz-setup", definitions)
        self.assertNotIn("buzz-media", definitions)
        self.assertNotIn("buzz-self-host", definitions)

        templates = {template.name: template for template in builtin_skill_templates()}
        body = templates["buzz"].content
        self.assertIn('name: "omh-buzz"', body)
        self.assertIn("references/setup.md", body)
        self.assertIn("references/media.md", body)
        self.assertIn("references/self-host.md", body)

        references = {
            reference.relative_path: reference.content
            for reference in builtin_skill_reference_templates()
            if reference.skill_name == "buzz"
        }
        self.assertEqual(
            set(references),
            {
                "references/setup.md",
                "references/media.md",
                "references/self-host.md",
            },
        )
        self.assertIn("Hermes Native Buzz Gateway", references["references/setup.md"])
        self.assertIn("delivery evidence", references["references/media.md"])
        self.assertIn("omh_buzz_delivery_evidence/v1", references["references/media.md"])
        self.assertIn("receipt_missing_event_id", references["references/media.md"])
        self.assertIn("guide, don't drive", references["references/self-host.md"].lower())

    def test_display_name_prefix_does_not_degrade_frontmatter_metadata(self) -> None:
        """The `omh-` display prefix must be applied AFTER the definition lookup.

        `_frontmatter()` uses its `name` argument as the key into the canonical
        definition map. Prefixing at the call sites instead makes that lookup miss
        for every skill and silently degrades the metadata block to its fallbacks
        (category -> `workflow`, phase -> `general`, role -> `guide`,
        quality_tier -> `evidence-gated`). Both sides of the byte gates regenerate
        together, so nothing else catches that. Assert the prefixed name and the
        real metadata values together.
        """
        templates = {template.name: template.content for template in builtin_skill_templates()}
        definitions = {definition.name: definition for definition in builtin_definitions()}

        ultrawork = templates["ultrawork"]
        self.assertIn('\nname: "ulw-work"\n', ultrawork)
        self.assertIn("\n    category: execution\n", ultrawork)
        self.assertIn("\n    phase: parallel-delivery\n", ultrawork)
        self.assertIn("\n    role: handoff-guide\n", ultrawork)
        self.assertIn("\n    quality_tier: handoff-gated\n", ultrawork)
        self.assertIn("\n    tags: [workflow, oh-my-hermes, execution]\n", ultrawork)

        self.assertIn('\nname: "omh-routing"\n', templates["oh-my-hermes"])

        for name, content in templates.items():
            definition = definitions[name]
            self.assertIn(f'\nname: "{omh_skill_display_name(name)}"\n', content)
            self.assertIn(f"\n    category: {definition.category}\n", content)
            self.assertIn(f"\n    phase: {definition.phase}\n", content)
            self.assertIn(f"\n    role: {definition.hermes_role}\n", content)
            self.assertIn(f"\n    quality_tier: {definition.quality_tier}\n", content)

    def test_engine_aliases_are_structured_and_picker_visible(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        templates = {template.name: template.content for template in builtin_skill_templates()}
        expected = {
            "ultrawork": ("ulw",),
            "ultraprocess": ("ulp",),
            "ultragoal": ("ulg",),
            "ralph": ("ulr",),
        }

        for name, aliases in expected.items():
            with self.subTest(name=name):
                definition = definitions[name]
                self.assertEqual(definition.aliases, aliases)
                self.assertTrue(set(aliases).issubset(definition.triggers))
                if name in templates:  # retired engines render no installed template
                    frontmatter = templates[name].split("---", 2)[1]
                    self.assertIn(f"Aliases: {', '.join(aliases)}.", frontmatter)

    def test_unsafe_picker_aliases_fail_loudly(self) -> None:
        definition = next(item for item in builtin_definitions() if item.name == "ultrawork")
        malformed = replace(definition, aliases=("ulw", "$unsafe"))

        with self.assertRaisesRegex(ValueError, r"unsafe picker aliases.*\$unsafe"):
            frontmatter_description(malformed)

    def test_native_debugging_routed_text_promises_no_debug_adapter(self) -> None:
        # Hermes has no debug-adapter client, so a route that names one sends the
        # executor after something it cannot reach. An adapter belongs in the skill's
        # body, not in text a route reads; `dap debugger` stays a trigger because a
        # person may still ask for it.
        definition = next(item for item in builtin_definitions() if item.name == "native-debugging")
        route = route_chat_message("my binary segfaults, there is a core dump", source="discord")
        top = recommend_module.recommend_skills("my binary segfaults, there is a core dump", limit=1)[0]
        self.assertEqual(route["selected_skill"], "native-debugging")
        self.assertEqual(top["skill"], "native-debugging")
        for text in (definition.description, definition.use_when, str(route.get("reason")), str(top["wrapper_guidance"])):
            with self.subTest(text=text):
                self.assertNotIn("DAP", text)

    def test_picker_sibling_families_name_their_decision_boundaries(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        expected_fragments = {
            "memory-new": ("omh-memory-sync", "decision-recall"),
            "memory-sync": ("memory-new", "decision-recall"),
            "research": ("research-brief", "web-research", "research-department"),
            "research-brief": ("source-finder", "research-department"),
            "research-department": ("research-brief", "source-finder"),
            "source-finder": ("ulw-research", "research-brief"),
            "executor-runtime-readiness": ("external-connector-readiness", "toolbelt-readiness"),
            "external-connector-readiness": ("executor-runtime-readiness", "toolbelt-readiness"),
            "prompt-import-readiness": ("external-connector-readiness", "toolbelt-readiness"),
            "physical-device-readiness": ("external-connector-readiness", "toolbelt-readiness"),
            "toolbelt-readiness": ("external-connector-readiness", "executor-runtime-readiness"),
        }

        # The boundary may be stated in the picker description or in
        # `do_not_use_when`. `research` names three siblings and the description
        # is capped by the catalog-index 400-byte line gate, so its
        # research-department boundary lives in `do_not_use_when`, which the gate
        # does not budget. Either surface counts; dropping the boundary from both
        # does not.
        for name, fragments in expected_fragments.items():
            boundary_text = " ".join((definitions[name].description, *definitions[name].do_not_use_when)).casefold()
            for fragment in fragments:
                with self.subTest(name=name, fragment=fragment):
                    self.assertIn(fragment.casefold(), boundary_text)

        native_overlays = {
            "browser-operator": "native browser",
            "workspace-file-operator": "native file",
            "command-operator": "native shell",
            "live-info-operator": "native live",
        }
        for name, native_surface in native_overlays.items():
            with self.subTest(name=name):
                description = definitions[name].description.casefold()
                self.assertIn("policy overlay", description)
                self.assertIn(native_surface, description)

    def test_display_name_helper_keeps_canonical_identifiers_unchanged(self) -> None:
        self.assertEqual(OMH_SKILL_NAME_PREFIX, "omh-")
        self.assertEqual(
            OMH_SKILL_DISPLAY_NAME_OVERRIDES,
            {
                'browser-operator': 'omh-browser',
                'command-operator': 'omh-terminal',
                'connector-operator': 'omh-apps',
                'context': 'ulw-context',
                'dag-ulw': 'dag-ulw',
                'deep-interview': 'ulw-interview',
                'img-summary': 'omh-image-cards',
                'live-info-operator': 'omh-live-info',
                'media-input-operator': 'omh-media-input',
                'oh-my-hermes': 'omh-routing',
                'product-docs': 'omh-docs',
                'ralplan': 'ulw-plan',
                'strategy-brief': 'omh-decide',
                'ultragoal': 'ulw-goal',
                'ultraperf': 'ulw-perf',
                'ultraprocess': 'ulw-process',
                'ultraqa': 'ulw-qa',
                'ultrawork': 'ulw-work',
                'voice-operator': 'omh-voice-input',
                'workspace-file-operator': 'omh-files',
            },
        )

        self.assertEqual(omh_skill_display_name("oh-my-hermes"), "omh-routing")
        # `research` keeps the `ulw-research` label the catalog shipped under
        # `web-research`, but now derives it from the workflow-engine prefix
        # rule instead of a hand-picked override.
        self.assertEqual(omh_skill_display_name("research"), "ulw-research")
        self.assertEqual(omh_skill_display_name("context"), "ulw-context")
        self.assertEqual(omh_skill_display_name("ultrawork"), "ulw-work")
        self.assertEqual(omh_skill_display_name("browser-operator"), "omh-browser")
        self.assertEqual(omh_skill_display_name("voice-operator"), "omh-voice-input")
        self.assertEqual(omh_skill_display_name("img-summary"), "omh-image-cards")
        self.assertEqual(omh_skill_display_name("omh-ultrawork"), "omh-ultrawork")

        # Branch order: the override lookup must run before the idempotency guard.
        # The guard tests the INPUT name, never the override value, so the two
        # orders diverge only for an override KEY that already starts with `omh-`
        # -- a prefix-first implementation returns such a key unchanged and never
        # reaches its override. No shipped key starts with the prefix, so the test
        # has to synthesise one; pinning "no key starts with the prefix" instead
        # would state a fact about today's map and could not fail on a swap.
        with patch.dict(OMH_SKILL_DISPLAY_NAME_OVERRIDES, {"omh-legacy": "omh-routing-legacy"}):
            self.assertEqual(omh_skill_display_name("omh-legacy"), "omh-routing-legacy")
        self.assertNotIn("omh-legacy", OMH_SKILL_DISPLAY_NAME_OVERRIDES)

        names = {definition.name for definition in builtin_definitions()}
        self.assertEqual({name for name in names if name.startswith("omh")}, set())

        # Display-only: the canonical name still owns the tap directory.
        for name in names & {path.parent.name for path in Path("skills").glob("*/SKILL.md")}:
            self.assertTrue((Path("skills") / name / "SKILL.md").exists())

    def test_every_display_override_round_trips_to_its_canonical_name(self) -> None:
        """A hand-picked label must restore the skill it belongs to, not a made-up one.

        `extract_name()` stripped the prefix mechanically, so every override
        resolved to a name that owns nothing: `omh-routing` gave `routing`,
        `ulw-work` gave `work`. `omh setup --source <dir>` re-importing a
        generated tap would then install the skill into the wrong directory.
        """
        from omh.omh.converter import extract_name

        for canonical, display in OMH_SKILL_DISPLAY_NAME_OVERRIDES.items():
            with self.subTest(display=display):
                raw = f"---\nname: {display}\ndescription: [omh] x\n---\n\nbody\n"
                self.assertEqual(extract_name(raw, "fallback"), canonical)

    def test_converter_round_trip_restores_canonical_identity(self) -> None:
        """`omh setup --source <dir>` must not degrade a generated tap.

        `convert_skill()` reads the frontmatter `name`, which now carries the
        display prefix. Without stripping it, the install directory becomes
        `omh-ultrawork/` and the curated `DESCRIPTIONS` lookup misses, replacing
        the hand-written description with the generic stub.
        """
        raw = Path("skills/ulw-work/SKILL.md").read_text(encoding="utf-8")
        template = convert_skill(raw, "ultrawork")

        self.assertEqual(template.name, "ultrawork")
        self.assertIn(f"\ndescription: {DESCRIPTIONS['ultrawork']}\n", template.content)
        self.assertIn("\nname: ulw-work\n", template.content)

        # Imported third-party skills carry the prefix too, so nothing installed by
        # omh reads as a Hermes built-in - but the directory identity stays canonical.
        imported = convert_skill("---\nname: widget\ndescription: Upstream\n---\n# Widget\n", "widget")
        self.assertEqual(imported.name, "widget")
        self.assertIn("\nname: omh-widget\n", imported.content)

    def test_all_tap_skills_include_subagent_fallback_contract(self) -> None:
        required_fragments = (
            "subagent/delegation features when available",
            "native subagents -> Hermes delegation when available, otherwise sequential lanes",
            "Record observed delegation results",
            "not_observed",
            # Reply language follows the current user or channel across replies
            # and progress updates (English tool output never switches it;
            # SOUL.md is fallback only), while the persona owns tone, speech
            # level, and endings. That core stays in every body as one line;
            # the record-term clause and the turn-ending detail live once in
            # the shared rail (pinned below).
            "Reply in the user's or channel's language across replies and progress updates",
            "English tools never switch it; SOUL.md is fallback only",
            "owns tone, speech level, and sentence endings",
            "OMH shapes structure and content only",
            # The turn-ending rule itself stays in the line: a live run loaded
            # the rail in none of its turns, so a pointer alone did not carry
            # it, and decision replies stopped ending on one question. The test
            # is the request itself, with delivery as the default: a clause
            # keyed on "a decision remains" let open points inside finished
            # work read as decisions and drew questions onto it.
            "When the requested output is delivered, put any open points inside the result and end with no question or offer",
            "only when the person asked to choose or decide and that choice is still theirs, end with one specific question about it",
            "not a list, a generic offer, or a footer",
            "the shared rail's Reply Language And Host Voice and Turn Ending sections hold the full rule",
        )
        templates = {template.name: template.content for template in builtin_skill_templates()}
        rendered_files = {
            path.parent.name: path.read_text(encoding="utf-8")
            for path in Path("skills").glob("*/SKILL.md")
        }

        for source, contents in (("template", templates), ("tap", rendered_files)):
            with self.subTest(source=source):
                missing = {
                    name: [fragment for fragment in required_fragments if fragment not in content]
                    for name, content in sorted(contents.items())
                }
                missing = {name: fragments for name, fragments in missing.items() if fragments}
                self.assertEqual(missing, {})
                # The sentence a user once read back as "this is an
                # evidence-bounded surface" came from a shared template;
                # no body may carry it, or its vocabulary, as a purpose line.
                leaking = sorted(
                    name for name, content in contents.items()
                    if "operating surface instead of ad hoc narration" in content
                )
                self.assertEqual(leaking, [])
        for name, content in sorted(templates.items()):
            if name != "oh-my-hermes":
                self.assertIn("Preserve workflow intent and stop conditions", content, name)
            # The clauses that left the body are not repeated in it.
            self.assertNotIn("OMH's record terms (surface, lane", content, name)
        from omh.skills.render import SHARED_RAIL_REFERENCE_PATH

        rail = next(
            template.content for template in builtin_skill_reference_templates()
            if f"{omh_skill_display_name(template.skill_name)}/{template.relative_path}"
            == SHARED_RAIL_REFERENCE_PATH
        )
        for fragment in (
            # What the body's paragraph said beyond its one line, held by the rail.
            "OMH's record vocabulary is for records and tool calls, not for the sentence the user reads",
            "`surface`, `lane`, `wrapper`, `handoff`",
            "`evidence boundary`",
            "`not_observed`",
            "A user who names a term gets it explained",
            "OMH shapes what Hermes checks, records, and how a reply is structured, never how it sounds",
            "real unresolved user decision or a useful briefing discussion",
            "one specific, content-linked question",
            "Completed work needs no question",
            "omit unrelated non-action footers and generic offers to continue",
        ):
            with self.subTest(rail_fragment=fragment):
                self.assertIn(fragment, rail)

    def test_brief_endings_are_relevant_in_native_and_portable_guidance(self) -> None:
        """Pin delivered guidance, not a context-free ban on negative sentences.

        A portable body has no shared rail, so it carries the turn-ending rule
        itself; a native body carries the short rule and names the rail's
        Turn Ending section, and the rail carries the detail (checked below).
        """
        from omh.skills.render import agent_skill_templates, SHARED_RAIL_REFERENCE_PATH

        for template in agent_skill_templates():
            with self.subTest(renderer="agent_skill_templates", skill=template.name):
                text = " ".join(template.content.split())
                self.assertIn("real unresolved user decision or a useful briefing discussion", text)
                self.assertIn("one specific, content-linked question", text)
                self.assertIn("Completed work needs no question", text)
                self.assertIn("omit unrelated non-action footers and generic offers to continue", text)
                self.assertNotIn("when a stop condition or a decision the user owns ends the turn", text)
        for template in builtin_skill_templates():
            with self.subTest(renderer="builtin_skill_templates", skill=template.name):
                text = " ".join(template.content.split())
                self.assertIn("When the requested output is delivered, put any open points inside the result", text)
                self.assertIn("only when the person asked to choose or decide and that choice is still theirs", text)
                self.assertIn("Reply Language And Host Voice and Turn Ending sections hold the full rule", text)
                self.assertNotIn("when a stop condition or a decision the user owns ends the turn", text)

        rail = next(
            template.content for template in builtin_skill_reference_templates()
            if f"{omh_skill_display_name(template.skill_name)}/{template.relative_path}"
            == SHARED_RAIL_REFERENCE_PATH
        )
        # Paired scenarios are policy examples, not claims that a model was run
        # or that the text-only reply lint can infer the task's intent.
        scenarios = (
            ("설치나 설정 변경은 하지 않았어. / No installation or settings changed.",
             "omit unrelated non-action footers"),
            ("이번 캐시 변경을 우리 배포에 적용할까요? / Apply this cache change to our deployment?",
             "one specific, content-linked question"),
            ("검증을 통과했습니다. / The checks passed.", "Completed work needs no question"),
            ("설치했나요? 아니요, 설치하지 않았습니다. / Did you install it? No, I did not.",
             "Answer direct questions about non-actions truthfully"),
            ("요청한 원문을 읽지 못했습니다. / The requested source could not be read.",
             "failed retrievals and unavailable requested checks stay explicit"),
            ("이 PR을 머지할까요? / Shall I merge this PR?", "A discussion question grants no permission"),
            ("더 도와줄까? / Shall I continue?", "generic offers to continue"),
        )
        for example, contract in scenarios:
            with self.subTest(example=example):
                self.assertIn(contract, rail)
        self.assertIn("requested-but-not-done work", rail)
        self.assertIn("necessary to interpret a claim", rail)
        self.assertNotIn("say what was done, what was checked, what was not checked", rail)

    def test_ultragoal_guards_settings_only_requests_from_goal_escalation(self) -> None:
        """A settings-only request (for example a gateway channel mention policy) must not
        escalate into a durable goal ledger or a coding-executor handoff. The guard lives in
        catalog data so every generated ulw-goal install carries it.
        """
        definitions = {definition.name: definition for definition in builtin_definitions()}
        ultragoal = definitions["ultragoal"]

        guard_lines = [line for line in ultragoal.do_not_use_when if "settings-only" in line]
        self.assertEqual(
            len(guard_lines),
            1,
            "ultragoal.do_not_use_when must name the settings-only direct-configuration guard exactly once",
        )
        guard = guard_lines[0]
        self.assertIn("configuration", guard)
        self.assertIn(
            "apply directly",
            guard,
            "guard must keep the direct-applicability qualifier so config work the session cannot apply still escalates",
        )
        self.assertIn(
            "instead of opening a goal ledger",
            guard,
            "guard must name the no-goal-ledger outcome, not merely mention configuration",
        )
        self.assertIn(
            "coding handoff",
            guard,
            "guard must name the no-coding-handoff outcome",
        )
        self.assertNotIn("codex", guard.lower(), "guard wording must stay executor-neutral")

    def test_workflow_engines_carry_entry_confirmation_gate(self) -> None:
        """An accepted plan or clarified brief must never auto-start a workflow engine:
        every executing engine's quality bar leads with the entry-confirmation rule so a
        chained start (for example ralplan -> ultragoal) still stops for the user's
        go-ahead. The rule lives in catalog data so every generated install carries it.
        """
        from omh.skills.catalog import ENGINE_ENTRY_CONFIRMATION_RULE

        engines = ("ralph", "ultragoal", "ultraprocess", "team", "ultrawork", "ultraqa")
        definitions = {definition.name: definition for definition in builtin_definitions()}
        for name in engines:
            with self.subTest(engine=name):
                self.assertEqual(
                    definitions[name].quality_bar[0],
                    ENGINE_ENTRY_CONFIRMATION_RULE,
                    f"{name} must lead its quality bar with the engine entry-confirmation rule",
                )
        templates = {template.name: template for template in builtin_skill_templates()}
        for name in engines:
            if name in templates:  # retired engines render no installed template
                self.assertIn("not permission", templates[name].content, name)
        # Planning skills recommend an engine; they never gate their own entry on one.
        for planning_name in ("ralplan", "plan", "deep-interview"):
            self.assertNotIn(
                ENGINE_ENTRY_CONFIRMATION_RULE,
                definitions[planning_name].quality_bar,
                f"{planning_name} is a planning lane, not an executing engine",
            )

    def test_ulw_executing_engines_carry_interjection_resume_rule(self) -> None:
        """A mid-run user message must not end an engine run (#1033): the host already
        re-enters async subagent results as fresh turns, so the only dropped thread is
        the model ending its reply after answering. Every live executing ULW engine's
        quality bar carries the interjection-resume rule; planning lanes stay
        conversational by design and must not carry it.
        """
        from omh.skills.catalog import ENGINE_INTERJECTION_RESUME_RULE

        engines = ("ultrawork", "ultraqa", "loop", "research", "context", "ultraperf")
        definitions = {definition.name: definition for definition in installable_skill_definitions()}
        for name in engines:
            with self.subTest(engine=name):
                self.assertIn(
                    ENGINE_INTERJECTION_RESUME_RULE,
                    definitions[name].quality_bar,
                    f"{name} must carry the interjection-resume rule in its quality bar",
                )
        templates = {template.name: template for template in builtin_skill_templates()}
        for name in engines:
            self.assertIn("interjection, not a stop", templates[name].content, name)
        # Planning lanes answer the user as their primary loop; an interjection
        # rule there would tell them to resume a run that does not exist.
        for planning_name in ("ralplan", "plan", "deep-interview"):
            self.assertNotIn(
                ENGINE_INTERJECTION_RESUME_RULE,
                definitions[planning_name].quality_bar,
                f"{planning_name} is a planning lane, not an executing engine",
            )

    def test_ulw_executing_engines_carry_follow_up_authority_and_closing_brief_rules(self) -> None:
        """The two rules adopted from the Codex Desktop prompt review (MODEL_OPTI.md,
        2026-09-11) ride the same executing-engine bars as the interjection rule and,
        like it, stay off the planning lanes; the interjection rule itself now says a
        mid-run message is steering, not a replacement objective.
        """
        from omh.skills.catalog import (
            ENGINE_CLOSING_BRIEF_RULE,
            ENGINE_FOLLOW_UP_AUTHORITY_RULE,
            ENGINE_INTERJECTION_RESUME_RULE,
        )

        engines = ("ultrawork", "ultraqa", "loop", "research", "context", "ultraperf", "maestro", "dag-ulw")
        definitions = {definition.name: definition for definition in installable_skill_definitions()}
        for name in engines:
            with self.subTest(engine=name):
                for rule in (ENGINE_FOLLOW_UP_AUTHORITY_RULE, ENGINE_CLOSING_BRIEF_RULE):
                    self.assertIn(rule, definitions[name].quality_bar, name)
        templates = {template.name: template for template in builtin_skill_templates()}
        for name in engines:
            self.assertIn("persistence never broadens the authorized scope", templates[name].content, name)
            self.assertIn("omit abandoned approaches unless they explain a tradeoff", templates[name].content, name)
            self.assertIn("not automatically a replacement objective", templates[name].content, name)
            self.assertIn("Required accounting stays outside this scaling", templates[name].content, name)
            # Approval is still required for real authority gates, while a
            # completed result does not manufacture another question.
            self.assertIn("asking whether to take it", templates[name].content, name)
            self.assertIn("never by declaring what will not be done", templates[name].content, name)
            self.assertIn("Completed work needs no question", templates[name].content, name)
            self.assertIn("requested-but-not-done work", templates[name].content, name)
            self.assertIn("omit unrelated non-action footers", templates[name].content, name)
            self.assertIn(
                "result -> relevant evidence/limits -> observed accounting (when required) -> "
                "specific question (if useful)", templates[name].content, name,
            )
        from omh.skills.render import agent_skill_detail_templates, agent_skill_templates

        # A body over the OpenClaw read cap moves its quality bar into references/details.md.
        portable = {template.name: template.content for template in agent_skill_templates()}
        for detail in agent_skill_detail_templates():
            portable[detail.skill_name] += detail.content
        for name in ("loop", "ultrawork", "ultraqa"):
            with self.subTest(portable=name):
                content = portable[omh_skill_display_name(name)]
                self.assertIn(ENGINE_CLOSING_BRIEF_RULE, content)
                self.assertIn("persistence never broadens the authorized scope", content)
                self.assertNotIn("any prepared-not-observed or unmerged work, are stated whatever", content)
        for planning_name in ("ralplan", "plan", "deep-interview"):
            for rule in (ENGINE_FOLLOW_UP_AUTHORITY_RULE, ENGINE_CLOSING_BRIEF_RULE):
                self.assertNotIn(rule, definitions[planning_name].quality_bar, planning_name)
        # The vocabulary the review rejected (the persistence push) never
        # enters ANY engine bar, whichever constant or bullet carries it.
        rejected = ("helpful enough", "persist until", "do not stop", "carry them to completion", "keep going")
        for name in engines:
            bar_text = " ".join(definitions[name].quality_bar).casefold()
            for phrase in rejected:
                self.assertNotIn(phrase, bar_text, f"{name}: {phrase}")
        self.assertIn("it replaces the objective when the user says so", ENGINE_INTERJECTION_RESUME_RULE)

    def test_delegated_runs_place_observed_accounting_before_optional_question(self) -> None:
        """DAG, work and maestro retain accounting without competing final lines."""
        from omh.skills.render import agent_skill_detail_templates, agent_skill_templates

        definitions = {definition.name: definition for definition in installable_skill_definitions()}
        native = {template.name: template.content for template in builtin_skill_templates()}
        portable = {template.name: template.content for template in agent_skill_templates()}
        for detail in agent_skill_detail_templates():
            portable[detail.skill_name] += detail.content
        for name in ("ultrawork", "maestro", "dag-ulw"):
            definition = definitions[name]
            sections = [
                ("quality_bar", " ".join(definition.quality_bar)),
                ("final_checklist", " ".join(definition.final_checklist)),
                ("native", native[name]),
            ]
            # Only work is in the reviewed portable pack; DAG and maestro
            # remain native-only, not silently added to portable admission.
            if name == "ultrawork":
                sections.append(("portable", portable[omh_skill_display_name(name)]))
            for section, content in sections:
                with self.subTest(skill=name, section=section):
                    self.assertIn("run-summary not_available", content)
                    self.assertIn("before any specific next-action question", content)
                    self.assertNotIn("as the final lines", content)
                    self.assertNotIn("ends with the observed", content)
            with self.subTest(accounting=name):
                bar = " ".join(definition.quality_bar)
                self.assertIn("summary_text verbatim", bar)
                self.assertIn("never", bar)
                self.assertIn("estimated", bar)
        work_bar = " ".join(definitions["ultrawork"].quality_bar)
        self.assertIn("call `omh_run_summary`", work_bar)
        self.assertIn("never numbers the model estimated", work_bar)
        self.assertIn(
            "when the tool reports a non-observed status (no session id, no accounting row), "
            "print an explicit run-summary not_available line instead of omitting it or estimating the numbers",
            work_bar,
        )

    def test_planning_skills_recommend_engine_fit_and_require_go_ahead(self) -> None:
        """Plan acceptance approves plan content, not execution: ralplan and plan must
        recommend the follow-on engine that fits the work's shape and wait for the user's
        explicit go-ahead instead of auto-invoking ultragoal (or any engine) on acceptance.
        """
        from omh.skills.catalog import ENGINE_FIT_RECOMMENDATION_RULE

        definitions = {definition.name: definition for definition in installable_skill_definitions()}
        for name in ("ralplan", "plan"):
            with self.subTest(skill=name):
                self.assertIn(ENGINE_FIT_RECOMMENDATION_RULE, definitions[name].quality_bar)
                self.assertIn("explicitly confirms the recommended path", definitions[name].handoff_policy)
        ralplan_recovery = " ".join(definitions["ralplan"].recovery_notes)
        self.assertIn("only on the user's explicit go-ahead", ralplan_recovery)
        self.assertIn("never auto-start an engine", ralplan_recovery)
        # The old criteria-free three-way menu must not come back.
        self.assertNotIn(
            "hand off through ultraprocess, ultragoal, or the selected executor path",
            ralplan_recovery,
        )
        checklist = " ".join(definitions["ralplan"].final_checklist)
        self.assertIn("never from plan acceptance alone", checklist)

    def test_handoff_skills_carry_delegation_transparency_note(self) -> None:
        """The delegate-visibility rules (fenced prompt block, `(model effort)` lane labels,
        resume-capable session ids) used to live only in the coding-handling harness contract,
        which no SKILL.md renders — so agents reading skills never saw them. Every
        handoff-guide/handoff-gated skill body must now carry the note, and the coding-handling
        harness contract must stay in byte-sync with the same shared rules.
        """
        from omh.skills.catalog import (
            DELEGATE_MODEL_LABEL_RULE,
            DELEGATE_PERMISSION_PREFLIGHT_RULE,
            DELEGATE_PROMPT_DISPLAY_RULE,
            DELEGATE_RESUMABLE_SESSION_RULE,
            DELEGATION_TRANSPARENCY_RULES,
        )

        definitions = {definition.name: definition for definition in installable_skill_definitions()}
        templates = {template.name: template for template in builtin_skill_templates()}
        full_contracts = {
            template.skill_name: template.content
            for template in builtin_skill_reference_templates()
            if template.relative_path == "references/full-contract.md"
        }
        handoff_shaped = {
            name
            for name, definition in definitions.items()
            if definition.hermes_role in {"handoff-guide", "runtime-handoff-guidance"}
            or definition.quality_tier == "handoff-gated"
        }
        self.assertLessEqual({"ultrawork", "ai-slop-cleaner"}, handoff_shaped)
        for name in sorted(handoff_shaped):
            with self.subTest(skill=name):
                content = templates[name].content + "\n" + full_contracts.get(name, "")
                self.assertIn("Delegation transparency:", content)
                for rule in DELEGATION_TRANSPARENCY_RULES:
                    self.assertIn(rule, content)
        # Non-delegating lanes must not pay the note's bytes.
        for name in ("ralplan", "research", "deep-interview"):
            self.assertNotIn("Delegation transparency:", templates[name].content + "\n" + full_contracts.get(name, ""), name)
        # The harness contract and the rendered rules stay one maintained copy.
        contract = harness_quality_contract("coding-handling")
        quality_bar = tuple(contract["quality_bar"])
        self.assertIn(EXECUTOR_CAPABILITY_SNAPSHOT_SCHEMA_VERSION, " ".join(quality_bar))
        self.assertIn(DELEGATE_PROMPT_DISPLAY_RULE, quality_bar)
        self.assertIn(DELEGATE_MODEL_LABEL_RULE, quality_bar)
        # An unexposed reasoning effort renders as `(model)` alone; the old rule's
        # "write the literal `unknown`" fallback put placeholder words next to a
        # known model ("(gpt-…, 노력 unknown)" in a live Korean lane status).
        self.assertIn("show the model alone as `(model)`", DELEGATE_MODEL_LABEL_RULE)
        self.assertNotIn("write the literal", DELEGATE_MODEL_LABEL_RULE)
        # These two clauses keep the common rail from contradicting the running-work
        # board's observed-or-literal-unknown column doctrine, and keep a directly
        # asked figure answered instead of silently omitted.
        self.assertIn("keeps its own `unknown` cell", DELEGATE_MODEL_LABEL_RULE)
        self.assertIn("say it was not observed", DELEGATE_MODEL_LABEL_RULE)
        self.assertIn(DELEGATE_RESUMABLE_SESSION_RULE, quality_bar)
        self.assertIn(DELEGATE_PERMISSION_PREFLIGHT_RULE, quality_bar)
        # The shared common rail carries the same rules plus the follow-on engine gate.
        rail = {
            (template.skill_name, template.relative_path): template.content
            for template in builtin_skill_reference_templates()
        }[("oh-my-hermes", "references/skill-common-rail.md")]
        self.assertIn("## Delegation Transparency", rail)
        self.assertIn("## Follow-On Engine Gate", rail)
        for rule in DELEGATION_TRANSPARENCY_RULES:
            self.assertIn(rule, rail)

    def test_wrapper_routing_reference_carries_settings_only_delegation_floor(self) -> None:
        """The Coding Delegation guidance needs a proportionality floor: implementation-shaped
        never includes settings-only configuration changes a wrapper or Hermes can apply directly.
        """
        from omh.skills.render import _router_wrapper_routing_reference

        reference = _router_wrapper_routing_reference()
        self.assertIn("## Coding Delegation", reference)
        self.assertIn("settings-only", reference)
        self.assertIn("direct configuration action", reference)
        self.assertIn(
            "apply directly",
            reference,
            "floor must keep the direct-applicability qualifier",
        )
        self.assertIn(
            "Do not open a durable goal ledger",
            reference,
            "floor must prohibit the goal-ledger escalation outcome",
        )
        self.assertIn(
            "configuration cannot express",
            reference,
            "floor must keep the escape hatch: config-shaped requests that need code still escalate",
        )
        floor_index = reference.index("settings-only")
        section_index = reference.index("## Coding Delegation")
        self.assertGreater(
            floor_index,
            section_index,
            "the settings-only floor must live inside the Coding Delegation guidance",
        )

    def test_shared_common_rail_reference_carries_moved_policy(self) -> None:
        """Replacement gate for the policy issue #634 moved out of every SKILL.md body.

        Nothing may leave a skill body without landing verbatim in the shared rail, and the
        rail only resolves if it ships with a skill both install profiles write to disk.
        """
        from omh.skills.catalog import CORE_PROFILE_SKILLS
        from omh.skills.render import (
            DELEGATION_RECORD_COMMAND,
            EXECUTION_RULES,
            HARNESS_DISCIPLINE_RULES,
            RUNTIME_MECHANISM_TRANSLATIONS,
            SHARED_RAIL_REFERENCE_PATH,
            SHARED_RAIL_SKILL_VIEW,
            TARGET_TOPOLOGY_SKILL_CHANGE_CONTRACT,
            TARGET_TOPOLOGY_SKILL_CONTRACT,
        )

        rail_skill, _, rail_relative = SHARED_RAIL_REFERENCE_PATH.partition("/")
        _SHARED_RAIL_FILE_NAME = rail_relative.rpartition("/")[2]
        rail = next(
            template
            for template in builtin_skill_reference_templates()
            # `SHARED_RAIL_REFERENCE_PATH` is the installed path, so its first
            # segment is a display label while `skill_name` stays canonical.
            if omh_skill_display_name(template.skill_name) == rail_skill and template.relative_path == rail_relative
        )

        # The rail lives on a skill the core profile installs, so both profiles
        # resolve it. `rail_skill` is the installed label; the profile is keyed
        # on canonical names.
        self.assertIn(rail.skill_name, CORE_PROFILE_SKILLS)
        self.assertEqual(
            Path("skills") / SHARED_RAIL_REFERENCE_PATH,
            Path("skills") / omh_skill_display_name(rail.skill_name) / rail.relative_path,
        )
        self.assertEqual(
            (Path("skills") / SHARED_RAIL_REFERENCE_PATH).read_text(encoding="utf-8"),
            rail.content,
        )

        moved = (
            *HARNESS_DISCIPLINE_RULES,
            *RUNTIME_MECHANISM_TRANSLATIONS,
            *EXECUTION_RULES,
            DELEGATION_RECORD_COMMAND,
            TARGET_TOPOLOGY_SKILL_CONTRACT,
            TARGET_TOPOLOGY_SKILL_CHANGE_CONTRACT,
        )
        for fragment in moved:
            with self.subTest(fragment=fragment[:48]):
                self.assertIn(fragment, rail.content)

        for template in builtin_skill_templates():
            # The rail owner does not point at itself with an installed path.
            if template.name == rail.skill_name:
                continue
            with self.subTest(skill=template.name):
                # Pointed at as the `skill_view` call that loads it, which
                # names the rail's skill and its path inside that skill, and
                # never as a bare path beside it.
                self.assertIn(SHARED_RAIL_SKILL_VIEW, template.content)
                self.assertEqual(
                    template.content.count(_SHARED_RAIL_FILE_NAME), template.content.count(SHARED_RAIL_SKILL_VIEW)
                )
                # The moved bodies must not silently reappear in a skill body.
                self.assertNotIn(HARNESS_DISCIPLINE_RULES[1], template.content)
                self.assertNotIn(EXECUTION_RULES[0], template.content)
                self.assertNotIn(DELEGATION_RECORD_COMMAND, template.content)

    def test_hermes_setup_skills_share_five_step_contract_and_skip_semantics(self) -> None:
        hermes_setup_skill_names = (
            "parallel-tools",
            "websearch-setup",
            "morning-brief",
        )
        additional_fragments = {
            "morning-brief": (
                "never enable Send permission",
                "Never ask the user to paste secrets into chat",
                "user-authorized credential store or local configuration",
            ),
            "websearch-setup": (
                "provider API key",
                "`web.search_backend`",
                "`web.extract_backend`",
                "`web.provider_tier.<name>: free|paid`",
                "`web.keyless_fallback`",
                "Never write or verify against `auxiliary.web_extract`",
            ),
        }
        templates = {template.name: template.content for template in builtin_skill_templates()}
        full_contracts = {
            template.skill_name: template.content
            for template in builtin_skill_reference_templates()
            if template.relative_path == "references/full-contract.md"
        }

        for name in hermes_setup_skill_names:
            with self.subTest(skill=name):
                self.assertIn(name, templates, f"{name} should be a rendered Hermes setup skill")
                content = templates[name] + "\n" + full_contracts.get(name, "")

                position = -1
                for step in _HERMES_SETUP_FIVE_STEP_BAR:
                    found = content.find(step)
                    self.assertGreater(
                        found,
                        position,
                        f"{name}: five-step bar item {step!r} missing or out of order in rendered content",
                    )
                    position = found

                self.assertIn(
                    "not applicable", content, f"{name}: missing skip-semantics literal 'not applicable'"
                )

                for fragment in additional_fragments.get(name, ()):
                    self.assertIn(fragment, content, f"{name}: missing required fragment {fragment!r}")

    def test_provider_neutral_hermes_setup_skills_avoid_stale_vendor_and_pricing_literals(self) -> None:
        hermes_setup_skill_names = (
            "parallel-tools",
            "websearch-setup",
            "morning-brief",
        )
        banned_patterns = (
            r"GPT-?\d",
            r"\bGrok\b",
            r"\bKimi\b",
            r"\bGemini\b",
            r"Claude (Opus|Sonnet|Haiku|Fable)",
            r"\bv\d+\.\d+",
            r"\$\d",
            r"\bFirecrawl\b",
            r"\bZapier\b",
            r"\bOpenRouter\b",
        )
        templates = {template.name: template.content for template in builtin_skill_templates()}

        for name in hermes_setup_skill_names:
            content = templates.get(name, "")
            for pattern in banned_patterns:
                with self.subTest(skill=name, pattern=pattern):
                    match = re.search(pattern, content, flags=re.IGNORECASE)
                    self.assertIsNone(
                        match,
                        f"{name}: stale literal {match.group(0) if match else ''!r} "
                        f"matched banned pattern {pattern!r}",
                    )

    def test_router_renders_representative_harness_registry(self) -> None:
        references = {
            (Path(template.skill_name) / template.relative_path).as_posix(): template.content
            for template in builtin_skill_reference_templates()
        }
        harness_registry = references["oh-my-hermes/references/harness-registry.md"]
        harnesses = {harness.name for harness in builtin_harnesses()}

        self.assertEqual(
            {
                "coding-handling",
                "hermes-setup",
                "goal-execution",
                "planning",
                "research",
                "research-department",
                "paper-learning",
                "long-document-reading",
                "source-finder",
                "business-research",
                "strategy-synthesis",
                "meeting-facilitation",
                "customer-insight-triage",
                "ops-review",
                "operating-rhythm",
                "report-package",
                "materials-package",
                "decision-recall",
                "run-efficiency",
                "provider-profile-posture",
                "img-summary",
                "design-orchestration",
                "design-quality-gate",
                "apple-design",
                "frontend",
                "accessibility-audit",
                "visual-qa",
                "browser-operator",
                "show-reel",
                "workspace-file-operator",
                "command-operator",
                "connector-operator",
                "live-info-operator",
                "external-connector-readiness",
                "prompt-import-readiness",
                "physical-device-readiness",
                "content-operator",
                "media-input-operator",
                "data-analysis",
                "build-failure-triage",
                "workspace-audit",
                "production-audit",
                "verification-gate",
                "agent-evaluation",
                "rules-distill",
                "codebase-onboarding",
                "codegraph-refresh",
                "context-budget-review",
                "security-safety-review",
                "scheduled-ops-blueprint",
                "reliability-review",
                "app-delivery-loop",
                "goal-loop",
                "deep-interview",
                "decision-frontier",
                "jit-learn",
                "architect",
                "critic",
                "qa-specialist",
                "docs-specialist",
                "github-event-ops",
                "github-issue-intake",
                "agent-board",
                "memory-new",
                "memory-sync",
                "gateway-intent-card",
                "executor-runtime-readiness",
                "deliverable-package",
                "voice-operator",
                "toolbelt-readiness",
                "harness-session-inventory",
                "ops-observability-card",
                "agent-ops-review",
                "agent-debug",
                "failure-signal-audit",
                "instinct-ledger",
                "skill-scout",
                "skill-health",
                "workflow-learning",
            },
            harnesses,
        )
        self.assertIn("Representative Harnesses", harness_registry)
        self.assertIn("not proof that a separate runtime role exists", harness_registry)
        for harness in harnesses:
            self.assertIn(f"`{harness}`", harness_registry)
        self.assertIn("Tier `", harness_registry)
        self.assertIn("Ladder:", harness_registry)
        self.assertIn("Actions:", harness_registry)
        self.assertIn("Privacy `metadata_only`", harness_registry)
        design_line = next(
            line for line in harness_registry.splitlines() if line.startswith("- `design-quality-gate`:")
        )
        self.assertIn("visual_qa_observed_when_available", design_line)
        self.assertIn("record_visual_qa", design_line)
        self.assertIn("prepare_frontend_handoff", design_line)
        codebase_line = next(
            line for line in harness_registry.splitlines() if line.startswith("- `codebase-onboarding`:")
        )
        self.assertIn("first_task_runway_prepared", codebase_line)
        self.assertIn("record_first_task_runway", codebase_line)
        codegraph_line = next(
            line for line in harness_registry.splitlines() if line.startswith("- `codegraph-refresh`:")
        )
        self.assertIn("codegraph_handoff_prepared_when_task_scoped", codegraph_line)
        self.assertIn("codegraph_handoff_observed_when_available", codegraph_line)
        self.assertIn("record_codegraph_handoff", codegraph_line)
        skill_scout_line = next(
            line for line in harness_registry.splitlines() if line.startswith("- `skill-scout`:")
        )
        self.assertIn("external_candidates_reviewed_when_observed", skill_scout_line)
        self.assertIn("record_skill_candidate", skill_scout_line)
        skill_health_line = next(
            line for line in harness_registry.splitlines() if line.startswith("- `skill-health`:")
        )
        self.assertIn("failure_signals_clustered_when_observed", skill_health_line)
        self.assertIn("record_skill_health_signal", skill_health_line)
        agent_debug_line = next(
            line for line in harness_registry.splitlines() if line.startswith("- `agent-debug`:")
        )
        self.assertIn("failure_state_captured", agent_debug_line)
        self.assertIn("record_agent_failure_capture", agent_debug_line)
        instinct_ledger_line = next(
            line for line in harness_registry.splitlines() if line.startswith("- `instinct-ledger`:")
        )
        self.assertIn("atomic_instinct_candidates_prepared", instinct_ledger_line)
        self.assertIn("record_instinct_candidate", instinct_ledger_line)
        context_budget_line = next(
            line for line in harness_registry.splitlines() if line.startswith("- `context-budget-review`:")
        )
        self.assertIn("overflow_recovery_route_prepared", context_budget_line)
        security_safety_line = next(
            line for line in harness_registry.splitlines() if line.startswith("- `security-safety-review`:")
        )
        self.assertIn("safe_action_policy_recorded", security_safety_line)
        self.assertIn("prepare_remediation_handoff", security_safety_line)
        self.assertNotIn("Inputs:", harness_registry)
        self.assertNotIn("Quality Bar:", harness_registry)

    def test_harness_session_inventory_uses_inventory_specific_completion_copy(self) -> None:
        templates = {template.name: template.content for template in builtin_skill_templates()}
        content = templates["harness-session-inventory"]
        workflow_reference = workflow_reference_markdown()

        self.assertIn("The inventory scope names the harnesses", content)
        self.assertIn("Prepared, observed, missing, stale, and drifted entries", content)
        self.assertIn("The inventory scope names the harnesses", workflow_reference)
        self.assertNotIn("provider metrics", content)
        self.assertNotIn("cost or latency", content)

    def test_research_harness_exposes_source_quality_ladder(self) -> None:
        contract = harness_quality_contract("research")

        self.assertEqual(contract["quality_tier"], "source-gated")
        self.assertIn("source_boundaries_recorded", contract["evidence_ladder"])
        self.assertIn("source_diversity_checked", contract["evidence_ladder"])
        self.assertIn("record_source", contract["wrapper_actions"])
        self.assertTrue(
            any("source plan is not observed source retrieval" in guard for guard in contract["overclaim_guards"])
        )

    def test_research_department_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        playbooks = {playbook["id"]: playbook for playbook in list_playbooks()["playbooks"]}
        patterns = {pattern["id"]: pattern for pattern in orchestration_patterns()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("research-department", definitions)
        self.assertIn("research-department", harnesses)
        self.assertIn("research-department", playbooks)
        self.assertEqual(primary_harness_for_skill("research-department"), "research-department")
        self.assertIn("research_department_workflow", patterns)
        self.assertIn("research-department", patterns["research_department_workflow"]["compatible_skills"])
        self.assertTrue(
            {
                "show_research_department_plan",
                "revise_research_sources",
                "confirm_cadence_delivery_tooling",
                "record_source_observation",
            }.issubset(
                set(VISIBLE_ACTIONS)
            )
        )
        self.assertIn("knowledge-store preference", definitions["research-department"].required_inputs)
        self.assertIn("synthesis-tool preference", definitions["research-department"].required_inputs)
        self.assertIn("knowledge-store preference", harnesses["research-department"].required_inputs)
        self.assertIn("synthesis-tool preference", harnesses["research-department"].required_inputs)
        self.assertIn("source_inbox/v1", harnesses["research-department"].expected_outputs)
        self.assertIn("source_inbox_prepared", harnesses["research-department"].evidence_ladder)
        self.assertIn("briefing_status", playbooks["research-department"]["pipeline"])
        self.assertTrue(
            any(
                "confirm_cadence_delivery_tooling" in stage["wrapper_actions"]
                for stage in inspect_playbook("research-department")["playbook"]["stages"]
            )
        )
        self.assertIn("briefing_status/v1", inspect_playbook("research-department")["playbook"]["stages"][-1]["contract"])
        self.assertIn("research-department", templates)
        self.assertIn("Scout", templates["research-department"].content)

    def test_wiki_contract_surfaces_external_knowledge_connection(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        templates = {template.name: template for template in builtin_skill_templates()}
        wiki = definitions["wiki"]
        content = templates["wiki"].content

        self.assertEqual(wiki.category, "knowledge")
        self.assertEqual(wiki.hermes_role, "memory-keeper")
        self.assertIn("external knowledge store", wiki.triggers)
        self.assertIn("Obsidian", wiki.triggers)
        self.assertTrue(any("destination or existing store" in item for item in wiki.required_inputs))
        self.assertIn("destination-aware", " ".join(wiki.expected_outputs))
        self.assertIn(
            "Current lane: **Retained knowledge**",
            content,
        )
        self.assertIn("observed external write", content)
        self.assertNotIn("Current lane: **Materials and visual summaries**", content)
        self.assertNotEqual(wiki.category, "materials")

    def test_wiki_contract_surfaces_construction_design(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        templates = {template.name: template for template in builtin_skill_templates()}
        wiki = definitions["wiki"]
        content = templates["wiki"].content

        self.assertEqual(wiki.phase, "design-and-capture")
        self.assertTrue(any("audience scale" in item for item in wiki.required_inputs))
        self.assertTrue(any("maintenance owner" in item for item in wiki.required_inputs))
        self.assertIn(WIKI_BLUEPRINT_SCHEMA_VERSION, " ".join(wiki.expected_outputs))
        self.assertIn("## Design Interview", content)
        self.assertIn("references/wiki-blueprint.md", content)
        self.assertIn("wiki-ecosystem.md", content)
        self.assertIn(WIKI_BLUEPRINT_SCHEMA_VERSION, content)
        # The blueprint must never read as a store that now exists.
        self.assertIn("not evidence that a store was created", content)

    def test_wiki_references_carry_patterns_operations_and_ecosystem(self) -> None:
        references = {
            template.relative_path: template
            for template in builtin_skill_reference_templates()
            if template.skill_name == "wiki"
        }

        self.assertEqual(
            sorted(references),
            [
                "references/handover-artifacts.md",
                "references/vault-knowledge.md",
                "references/wiki-blueprint.md",
                "references/wiki-ecosystem.md",
                "references/wiki-operations.md",
                "references/wiki-patterns.md",
            ],
        )
        blueprint = references["references/wiki-blueprint.md"].content
        self.assertIn("## Interview turns", blueprint)
        self.assertIn("`missing_facts`", blueprint)
        patterns = references["references/wiki-patterns.md"].content
        for pattern in wiki_patterns():
            self.assertIn(f"## {pattern.name}", patterns)
            self.assertIn("Breaks when:", patterns)
        operations = references["references/wiki-operations.md"].content
        for rule in wiki_operation_rules():
            self.assertIn(f"## {rule.topic}", operations)
            self.assertIn(rule.shared, operations)
        ecosystem = references["references/wiki-ecosystem.md"].content
        for coverage in wiki_ecosystem_coverage():
            self.assertIn(coverage.item.name, ecosystem)
        # Storage backends are not wiki-construction material.
        self.assertNotIn("HSM-backed vault", ecosystem)

    def test_visual_summary_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("img-summary", definitions)
        self.assertIn("img-summary", harnesses)
        self.assertIn("img-summary", templates)
        self.assertEqual(primary_harness_for_skill("img-summary"), "img-summary")
        self.assertEqual(definitions["img-summary"].category, "materials")
        self.assertEqual(definitions["img-summary"].phase, "visual-prompt-card")
        self.assertIn("visual_prompt_card/v1", definitions["img-summary"].expected_outputs)
        self.assertIn("poster_archetype/v1 (only if a user names one)", definitions["img-summary"].expected_outputs)
        self.assertIn("image_generation_setup/v1 when generator capability is missing", definitions["img-summary"].expected_outputs)
        self.assertIn("image_generation_setup/v1", " ".join(definitions["img-summary"].safety_rules))
        self.assertIn("visual_observation/v1", " ".join(definitions["img-summary"].safety_rules))
        self.assertIn("visual_prompt_card/v1", harnesses["img-summary"].expected_outputs)
        self.assertIn("poster_archetype/v1 (only if a user names one)", harnesses["img-summary"].expected_outputs)
        self.assertIn("poster_archetype_selected_when_requested", harnesses["img-summary"].evidence_ladder)
        self.assertIn("generated_image_observed_when_available", harnesses["img-summary"].evidence_ladder)
        self.assertIn("choose_image_generator", harnesses["img-summary"].wrapper_actions)
        self.assertIn("setup_image_generator", harnesses["img-summary"].wrapper_actions)
        self.assertIn("record_visual_delivery", harnesses["img-summary"].wrapper_actions)
        self.assertTrue(
            {
                "show_visual_prompt_card",
                "copy_visual_prompt",
                "revise_visual_card",
                "change_visual_language",
                "choose_image_generator",
                "setup_image_generator",
                "generate_visual_image",
                "record_visual_image",
                "record_visual_qa",
                "record_visual_delivery",
                "show_visual_status",
            }.issubset(set(VISIBLE_ACTIONS))
        )
        self.assertIn("faithful image prompt cards", templates["img-summary"].content)
        self.assertIn("(`--brand-mark`) only on request", " ".join(definitions["img-summary"].quality_bar))
        self.assertIn("only when the user asks for it", " ".join(harnesses["img-summary"].quality_bar))
        self.assertIn("poster_archetype/v1", templates["img-summary"].content)
        self.assertIn("Do not call image providers", templates["img-summary"].content)
        self.assertIn("image_generation_setup/v1", templates["img-summary"].content)
        self.assertIn("Preferred harness for this skill: `img-summary`", templates["img-summary"].content)
        # Route evidence rides the same surfaces as the prompt card, so the
        # receipt contract and the requested-versus-observed rule cannot be
        # present on one and missing from another.
        self.assertIn(
            "visual_generation_receipt/v1 when a producer reports an image attempt",
            definitions["img-summary"].expected_outputs,
        )
        self.assertIn(
            "requested route separate from observed route",
            definitions["img-summary"].expected_outputs,
        )
        self.assertIn(
            "visual_generation_receipt/v1 when a producer reports an image attempt",
            harnesses["img-summary"].expected_outputs,
        )
        safety = " ".join(definitions["img-summary"].safety_rules)
        self.assertIn("visual_generation_receipt/v1", safety)
        self.assertIn("Report requested route apart from observed route", safety)
        self.assertIn("Do not infer an observed provider, model, or quality", safety)
        self.assertIn("is not generated-image evidence", safety)
        self.assertIn("visual_generation_receipt/v1", templates["img-summary"].content)
        self.assertIn("requested route apart from observed route", templates["img-summary"].content)

    def test_design_quality_gate_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("design-quality-gate", definitions)
        self.assertIn("design-quality-gate", harnesses)
        self.assertIn("design-quality-gate", templates)
        self.assertEqual(primary_harness_for_skill("design-quality-gate"), "design-quality-gate")
        self.assertEqual(definitions["design-quality-gate"].category, "materials")
        self.assertEqual(definitions["design-quality-gate"].phase, "design-quality-gate")
        self.assertEqual(definitions["design-quality-gate"].quality_tier, "design-pro-gated")
        self.assertIn("design_quality_gate/v1", definitions["design-quality-gate"].expected_outputs)
        self.assertIn("visual_qa_evidence/v1 when observed", definitions["design-quality-gate"].expected_outputs)
        self.assertIn("surface_quality_matrix/v1", definitions["design-quality-gate"].expected_outputs)
        self.assertIn("comparative_quality_rubric/v1", definitions["design-quality-gate"].expected_outputs)
        self.assertIn("CJK", " ".join(definitions["design-quality-gate"].safety_rules))
        self.assertIn("web: responsive viewport", " ".join(definitions["design-quality-gate"].artifact_expectations))
        self.assertIn("deck/PPT: slide rhythm", " ".join(definitions["design-quality-gate"].artifact_expectations))
        self.assertIn("PDF/poster: print-safe", " ".join(definitions["design-quality-gate"].artifact_expectations))
        self.assertIn("better than ordinary output", " ".join(definitions["design-quality-gate"].quality_bar))
        self.assertIn("design_quality_gate/v1", harnesses["design-quality-gate"].expected_outputs)
        self.assertIn("surface_quality_matrix/v1", harnesses["design-quality-gate"].expected_outputs)
        self.assertIn("reference_packet_selected", harnesses["design-quality-gate"].evidence_ladder)
        self.assertIn("surface_quality_matrix_prepared", harnesses["design-quality-gate"].evidence_ladder)
        self.assertIn("comparative_quality_rubric_prepared", harnesses["design-quality-gate"].evidence_ladder)
        self.assertIn("visual_qa_observed_when_available", harnesses["design-quality-gate"].evidence_ladder)
        self.assertTrue(
            {
                "prepare_design_quality_gate",
                "show_design_quality_gate",
                "record_design_reference",
                "record_content_qa",
                "record_layout_qa",
                "record_surface_quality_matrix",
                "prepare_frontend_handoff",
            }.issubset(set(VISIBLE_ACTIONS))
        )
        rubric = "references/design-critique-rubric.md"
        self.assertIn(rubric, templates["design-quality-gate"].content)
        self.assertIn(rubric, {item.relative_path for item in builtin_skill_reference_templates()
                               if item.skill_name == "design-quality-gate"})
        self.assertIn("surface_quality_matrix/v1", templates["design-quality-gate"].content)
        self.assertIn("comparative_quality_rubric/v1", templates["design-quality-gate"].content)
        self.assertIn("better than ordinary output", templates["design-quality-gate"].content)
        self.assertIn("visual_qa_evidence/v1", templates["design-quality-gate"].content)
        self.assertIn("Preferred harness for this skill: `design-quality-gate`", templates["design-quality-gate"].content)

    def test_design_orchestration_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("design-orchestration", definitions)
        self.assertIn("design-orchestration", harnesses)
        self.assertIn("design-orchestration", templates)
        self.assertEqual(primary_harness_for_skill("design-orchestration"), "design-orchestration")
        self.assertEqual(definitions["design-orchestration"].category, "materials")
        self.assertIn("design_orchestration/v1", definitions["design-orchestration"].expected_outputs)
        self.assertIn("executor-neutral", definitions["design-orchestration"].handoff_policy)
        self.assertEqual(recommend_module._SKILL_POLICIES["design-orchestration"].next_action, "prepare_design_orchestration")
        self.assertIn("prepared", recommend_module._SKILL_POLICIES["design-orchestration"].evidence_boundary)
        self.assertIn("design-orchestration", installable_skill_names())
        self.assertIn("design_orchestration/v1", templates["design-orchestration"].content)
        self.assertIn("Preferred harness for this skill: `design-orchestration`", templates["design-orchestration"].content)

    def test_frontend_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("frontend", definitions)
        self.assertIn("frontend", harnesses)
        self.assertIn("frontend", templates)
        self.assertEqual(primary_harness_for_skill("frontend"), "frontend")
        self.assertEqual(definitions["frontend"].category, "materials")
        self.assertEqual(definitions["frontend"].phase, "frontend-design")
        self.assertEqual(definitions["frontend"].quality_tier, "frontend-design-gated")
        self.assertIn("frontend_design_brief/v1", definitions["frontend"].expected_outputs)
        self.assertIn("frontend_initial_generation_contract/v1 when greenfield", definitions["frontend"].expected_outputs)
        self.assertIn("design_system_contract/v1", definitions["frontend"].expected_outputs)
        self.assertIn("design_reference_selection/v1", definitions["frontend"].expected_outputs)
        self.assertIn("frontend_route_state_matrix/v1", definitions["frontend"].expected_outputs)
        self.assertIn("frontend_component_state_inventory/v1", definitions["frontend"].expected_outputs)
        self.assertIn("visual_qa_required/v1", definitions["frontend"].expected_outputs)
        self.assertIn("initial generation contract", " ".join(definitions["frontend"].safety_rules))
        self.assertIn("AI-looking", " ".join(definitions["frontend"].safety_rules))
        self.assertIn("fresh rendered evidence", " ".join(definitions["frontend"].safety_rules))
        self.assertIn("CJK", " ".join(definitions["frontend"].artifact_expectations))
        self.assertIn("frontend_initial_generation_contract/v1 when greenfield", harnesses["frontend"].expected_outputs)
        self.assertIn("design_system_contract/v1", harnesses["frontend"].expected_outputs)
        self.assertIn("frontend_route_state_matrix/v1", harnesses["frontend"].expected_outputs)
        self.assertIn("frontend_component_state_inventory/v1", harnesses["frontend"].expected_outputs)
        self.assertIn("initial_generation_contract_prepared_when_greenfield", harnesses["frontend"].evidence_ladder)
        self.assertIn("design_system_contract_prepared", harnesses["frontend"].evidence_ladder)
        self.assertIn("component_state_inventory_prepared", harnesses["frontend"].evidence_ladder)
        self.assertIn("frontend_implementation_handoff_prepared", harnesses["frontend"].evidence_ladder)
        self.assertIn("visual_qa_observed_when_available", harnesses["frontend"].evidence_ladder)
        self.assertTrue(
            {
                "prepare_frontend_handoff",
                "show_frontend_handoff",
                "record_browser_capture",
                "record_accessibility_check",
                "record_performance_check",
                "prepare_visual_qa",
            }.issubset(set(VISIBLE_ACTIONS))
        )
        self.assertIn("frontend_design_brief/v1", templates["frontend"].content)
        self.assertIn("frontend_initial_generation_contract/v1", templates["frontend"].content)
        self.assertIn("design_system_contract/v1", templates["frontend"].content)
        self.assertIn("frontend_component_state_inventory/v1", templates["frontend"].content)
        self.assertIn("visual_qa_required/v1", templates["frontend"].content)
        self.assertIn("Preferred harness for this skill: `frontend`", templates["frontend"].content)

    def test_accessibility_audit_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("accessibility-audit", definitions)
        self.assertIn("accessibility-audit", harnesses)
        self.assertIn("accessibility-audit", templates)
        self.assertEqual(primary_harness_for_skill("accessibility-audit"), "accessibility-audit")
        self.assertEqual(definitions["accessibility-audit"].category, "accessibility")
        self.assertEqual(definitions["accessibility-audit"].phase, "accessibility-audit")
        self.assertEqual(definitions["accessibility-audit"].quality_tier, "accessibility-audit-gated")
        self.assertIn("accessibility_audit_plan/v1", definitions["accessibility-audit"].expected_outputs)
        self.assertIn("wcag_success_criteria_matrix/v1", definitions["accessibility-audit"].expected_outputs)
        self.assertIn("semantic_structure_review/v1", definitions["accessibility-audit"].expected_outputs)
        self.assertIn("focus_and_keyboard_trace/v1 when observed", definitions["accessibility-audit"].expected_outputs)
        self.assertIn("screen_reader_announcement_map/v1 when observed", definitions["accessibility-audit"].expected_outputs)
        self.assertIn("target_size_and_pointer_review/v1", definitions["accessibility-audit"].expected_outputs)
        self.assertIn("contrast_and_reflow_review/v1", definitions["accessibility-audit"].expected_outputs)
        self.assertIn("WCAG PASS", " ".join(definitions["accessibility-audit"].safety_rules))
        self.assertIn("Automated accessibility scans", " ".join(definitions["accessibility-audit"].safety_rules))
        self.assertIn("screen_reader_announcement_map/v1", " ".join(definitions["accessibility-audit"].artifact_expectations))
        self.assertIn("wcag_success_criteria_matrix/v1", harnesses["accessibility-audit"].expected_outputs)
        self.assertIn("focus_keyboard_trace_recorded_when_available", harnesses["accessibility-audit"].evidence_ladder)
        self.assertIn("screen_reader_map_recorded_when_available", harnesses["accessibility-audit"].evidence_ladder)
        self.assertIn("target_size_pointer_review_prepared", harnesses["accessibility-audit"].evidence_ladder)
        self.assertTrue(
            {
                "prepare_accessibility_audit",
                "show_accessibility_audit",
                "record_accessibility_check",
                "record_focus_flow",
                "record_screen_reader_check",
                "record_wcag_mapping",
                "record_target_size_review",
                "route_to_frontend_or_visual_qa",
            }.issubset(set(VISIBLE_ACTIONS))
        )
        self.assertIn("accessibility_audit_plan/v1", templates["accessibility-audit"].content)
        self.assertIn("wcag_success_criteria_matrix/v1", templates["accessibility-audit"].content)
        self.assertIn("screen_reader_announcement_map/v1", templates["accessibility-audit"].content)
        self.assertIn("Preferred harness for this skill: `accessibility-audit`", templates["accessibility-audit"].content)

    def test_visual_qa_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("visual-qa", definitions)
        self.assertIn("visual-qa", harnesses)
        self.assertIn("visual-qa", templates)
        self.assertEqual(primary_harness_for_skill("visual-qa"), "visual-qa")
        self.assertEqual(definitions["visual-qa"].category, "materials")
        self.assertEqual(definitions["visual-qa"].phase, "visual-qa")
        self.assertEqual(definitions["visual-qa"].quality_tier, "visual-qa-gated")
        self.assertIn("visual_qa_plan/v1", definitions["visual-qa"].expected_outputs)
        self.assertIn("web_visual_qa_package/v2", definitions["visual-qa"].expected_outputs)
        self.assertIn("viewport_state_capture_matrix/v1", definitions["visual-qa"].expected_outputs)
        self.assertIn("message_attachment_projection/v1 for chat attachments", definitions["visual-qa"].expected_outputs)
        self.assertIn("web_visual_qa_message_card/v1 for chat message summaries", definitions["visual-qa"].expected_outputs)
        self.assertIn("render_capture_manifest/v1 when observed", definitions["visual-qa"].expected_outputs)
        self.assertIn("browser_interaction_trace/v1 when observed", definitions["visual-qa"].expected_outputs)
        self.assertIn("console_network_health/v1 when observed", definitions["visual-qa"].expected_outputs)
        self.assertIn("click_path_state_trace/v1 when observed", definitions["visual-qa"].expected_outputs)
        self.assertIn("accessibility_keyboard_trace/v1 when observed", definitions["visual-qa"].expected_outputs)
        self.assertIn("visual_diff_evidence/v1 when observed", definitions["visual-qa"].expected_outputs)
        self.assertIn("visual_hotspot_review/v1 when observed", definitions["visual-qa"].expected_outputs)
        self.assertIn("motion_interaction_capture/v1 when observed", definitions["visual-qa"].expected_outputs)
        self.assertIn("dual_oracle_visual_review/v1 when observed", definitions["visual-qa"].expected_outputs)
        self.assertIn("browser qa", definitions["visual-qa"].triggers)
        self.assertIn("click path", definitions["visual-qa"].triggers)
        self.assertTrue(set(BROWSER_VISUAL_QA_PHRASES).issubset(set(definitions["visual-qa"].triggers)))
        self.assertIn("sample only one good page", " ".join(definitions["visual-qa"].safety_rules))
        self.assertIn("settled frames", " ".join(definitions["visual-qa"].safety_rules))
        self.assertIn("destructive browser journeys", " ".join(definitions["visual-qa"].safety_rules))
        self.assertIn("automated scan output alone", " ".join(definitions["visual-qa"].safety_rules))
        self.assertIn("CJK", " ".join(definitions["visual-qa"].safety_rules))
        self.assertIn("console_network_health/v1", " ".join(definitions["visual-qa"].artifact_expectations))
        self.assertIn("click_path_state_trace/v1", " ".join(definitions["visual-qa"].artifact_expectations))
        self.assertIn("web_visual_qa_package/v2", " ".join(definitions["visual-qa"].artifact_expectations))
        self.assertIn("message_attachment_projection/v1", " ".join(definitions["visual-qa"].artifact_expectations))
        self.assertIn("web_visual_qa_message_card/v1", " ".join(definitions["visual-qa"].artifact_expectations))
        self.assertIn("accessibility_keyboard_trace/v1", " ".join(definitions["visual-qa"].artifact_expectations))
        self.assertIn("dimensionsMatch", " ".join(definitions["visual-qa"].artifact_expectations))
        self.assertIn("PASS unavailable", " ".join(definitions["visual-qa"].artifact_expectations))
        self.assertIn("visual_qa_plan/v1", harnesses["visual-qa"].expected_outputs)
        self.assertIn("web_visual_qa_package/v2", harnesses["visual-qa"].expected_outputs)
        self.assertIn("viewport_state_capture_matrix/v1", harnesses["visual-qa"].expected_outputs)
        self.assertIn("message_attachment_projection/v1 for chat attachments", harnesses["visual-qa"].expected_outputs)
        self.assertIn("web_visual_qa_message_card/v1 for chat message summaries", harnesses["visual-qa"].expected_outputs)
        self.assertIn("render_capture_manifest/v1 when observed", harnesses["visual-qa"].expected_outputs)
        self.assertIn("browser_interaction_trace/v1 when observed", harnesses["visual-qa"].expected_outputs)
        self.assertIn("console_network_health/v1 when observed", harnesses["visual-qa"].expected_outputs)
        self.assertIn("click_path_state_trace/v1 when observed", harnesses["visual-qa"].expected_outputs)
        self.assertIn("accessibility_keyboard_trace/v1 when observed", harnesses["visual-qa"].expected_outputs)
        self.assertIn("visual_hotspot_review/v1 when observed", harnesses["visual-qa"].expected_outputs)
        self.assertIn("motion_interaction_capture/v1 when observed", harnesses["visual-qa"].expected_outputs)
        self.assertIn("viewport_state_capture_matrix_prepared", harnesses["visual-qa"].evidence_ladder)
        self.assertIn("web_visual_qa_package_prepared", harnesses["visual-qa"].evidence_ladder)
        self.assertIn("message_attachment_projection_prepared", harnesses["visual-qa"].evidence_ladder)
        self.assertIn("web_visual_qa_message_card_prepared", harnesses["visual-qa"].evidence_ladder)
        self.assertIn("browser_interaction_trace_observed_when_available", harnesses["visual-qa"].evidence_ladder)
        self.assertIn("console_network_health_observed_when_available", harnesses["visual-qa"].evidence_ladder)
        self.assertIn("click_path_state_trace_observed_when_available", harnesses["visual-qa"].evidence_ladder)
        self.assertIn("accessibility_keyboard_trace_observed_when_available", harnesses["visual-qa"].evidence_ladder)
        self.assertIn("visual_diff_observed_when_available", harnesses["visual-qa"].evidence_ladder)
        self.assertIn("visual_hotspot_review_observed_when_available", harnesses["visual-qa"].evidence_ladder)
        self.assertIn("motion_interaction_capture_observed_when_available", harnesses["visual-qa"].evidence_ladder)
        self.assertIn("visual_qa_verdict_recorded", harnesses["visual-qa"].evidence_ladder)
        self.assertTrue(
            {
                "prepare_visual_qa",
                "show_visual_qa",
                "show_capture_package",
                "prepare_message_attachment_projection",
                "record_browser_capture",
                "record_accessibility_check",
                "record_render_capture",
                "record_visual_diff",
                "record_visual_oracle_review",
                "record_multimodal_review",
                "record_cjk_layout_findings",
                "record_visual_qa_verdict",
            }.issubset(set(VISIBLE_ACTIONS))
        )
        self.assertIn("visual_qa_plan/v1", templates["visual-qa"].content)
        self.assertIn("web_visual_qa_package/v2", templates["visual-qa"].content)
        self.assertIn("viewport_state_capture_matrix/v1", templates["visual-qa"].content)
        self.assertIn("message_attachment_projection/v1", templates["visual-qa"].content)
        self.assertIn("web_visual_qa_message_card/v1", templates["visual-qa"].content)
        self.assertIn("render_capture_manifest/v1", templates["visual-qa"].content)
        self.assertIn("browser_interaction_trace/v1", templates["visual-qa"].content)
        self.assertIn("console_network_health/v1", templates["visual-qa"].content)
        self.assertIn("click_path_state_trace/v1", templates["visual-qa"].content)
        self.assertIn("accessibility_keyboard_trace/v1", templates["visual-qa"].content)
        self.assertIn("visual_hotspot_review/v1", templates["visual-qa"].content)
        self.assertIn("motion_interaction_capture/v1", templates["visual-qa"].content)
        self.assertIn("dual_oracle_visual_review/v1", templates["visual-qa"].content)
        self.assertIn("Preferred harness for this skill: `visual-qa`", templates["visual-qa"].content)

        route_rules = {str(rule["id"]): rule for rule in _ROUTE_HINT_RULES}
        self.assertTrue(set(BROWSER_VISUAL_QA_PHRASES).issubset(set(route_rules["visual_qa_gate"]["phrases"])))
        self.assertTrue(set(CUSTOMER_SYMPTOM_REPORT_PHRASES).issubset(set(route_rules["customer_signal"]["phrases"])))

    def test_browser_operator_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("browser-operator", definitions)
        self.assertIn("browser-operator", harnesses)
        self.assertIn("browser-operator", templates)
        self.assertEqual(primary_harness_for_skill("browser-operator"), "browser-operator")
        self.assertEqual(definitions["browser-operator"].category, "browser")
        self.assertEqual(definitions["browser-operator"].phase, "browser-task")
        self.assertEqual(definitions["browser-operator"].quality_tier, "workflow-surface-gated")
        self.assertIn("browser_task_card/v1", definitions["browser-operator"].expected_outputs)
        self.assertIn("browser_interaction_scope/v1", definitions["browser-operator"].expected_outputs)
        self.assertIn("browser_auth_boundary/v1", definitions["browser-operator"].expected_outputs)
        self.assertIn("browser_observation_manifest/v1 when observed", definitions["browser-operator"].expected_outputs)
        self.assertIn("browser_confirmation_gate/v1 when destructive", definitions["browser-operator"].expected_outputs)
        self.assertIn("browser task", definitions["browser-operator"].triggers)
        self.assertIn("open url", definitions["browser-operator"].triggers)
        self.assertIn("click page", definitions["browser-operator"].triggers)
        self.assertIn("login page", definitions["browser-operator"].triggers)
        self.assertIn("웹페이지", definitions["browser-operator"].triggers)
        self.assertIn("로그인", definitions["browser-operator"].triggers)
        self.assertIn("credential", " ".join(definitions["browser-operator"].safety_rules).lower())
        self.assertIn("destructive", " ".join(definitions["browser-operator"].safety_rules).lower())
        self.assertIn("browser_task_card/v1", " ".join(definitions["browser-operator"].artifact_expectations))
        self.assertIn("browser_task_card/v1", harnesses["browser-operator"].expected_outputs)
        self.assertIn("browser_interaction_scope/v1", harnesses["browser-operator"].expected_outputs)
        self.assertIn("browser_auth_boundary/v1", harnesses["browser-operator"].expected_outputs)
        self.assertIn("browser_observation_manifest/v1 when observed", harnesses["browser-operator"].expected_outputs)
        self.assertIn("scope_recorded", harnesses["browser-operator"].evidence_ladder)
        self.assertIn("auth_boundary_recorded", harnesses["browser-operator"].evidence_ladder)
        self.assertIn("confirmation_recorded_when_destructive", harnesses["browser-operator"].evidence_ladder)
        self.assertIn("browser_task_card/v1", templates["browser-operator"].content)
        self.assertIn("browser_confirmation_gate/v1", templates["browser-operator"].content)
        self.assertIn("Preferred harness for this skill: `browser-operator`", templates["browser-operator"].content)

        route_rules = {str(rule["id"]): rule for rule in _ROUTE_HINT_RULES}
        self.assertIn("browser_operator", route_rules)
        self.assertIn("browser-operator", route_rules["browser_operator"]["workflow"])
        self.assertIn("open url", route_rules["browser_operator"]["phrases"])

    def test_workspace_file_operator_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("workspace-file-operator", definitions)
        self.assertIn("workspace-file-operator", harnesses)
        self.assertIn("workspace-file-operator", templates)
        self.assertEqual(primary_harness_for_skill("workspace-file-operator"), "workspace-file-operator")
        self.assertEqual(definitions["workspace-file-operator"].category, "filesystem")
        self.assertEqual(definitions["workspace-file-operator"].phase, "file-task")
        self.assertEqual(definitions["workspace-file-operator"].quality_tier, "workflow-surface-gated")
        self.assertIn("workspace_file_task_card/v1", definitions["workspace-file-operator"].expected_outputs)
        self.assertIn("file_operation_scope/v1", definitions["workspace-file-operator"].expected_outputs)
        self.assertIn(
            "file_observation_manifest/v1 when observed",
            definitions["workspace-file-operator"].expected_outputs,
        )
        self.assertIn(
            "file_confirmation_gate/v1 when destructive",
            definitions["workspace-file-operator"].expected_outputs,
        )
        self.assertIn("file operation", definitions["workspace-file-operator"].triggers)
        self.assertIn("list files", definitions["workspace-file-operator"].triggers)
        self.assertIn("move file", definitions["workspace-file-operator"].triggers)
        self.assertIn("delete file", definitions["workspace-file-operator"].triggers)
        self.assertIn("파일 정리", definitions["workspace-file-operator"].triggers)
        self.assertIn("파일 삭제", definitions["workspace-file-operator"].triggers)
        self.assertIn("destructive", " ".join(definitions["workspace-file-operator"].safety_rules).lower())
        self.assertIn("workspace_file_task_card/v1", " ".join(definitions["workspace-file-operator"].artifact_expectations))
        self.assertIn("workspace_file_task_card/v1", harnesses["workspace-file-operator"].expected_outputs)
        self.assertIn("file_operation_scope/v1", harnesses["workspace-file-operator"].expected_outputs)
        self.assertIn(
            "file_observation_manifest/v1 when observed",
            harnesses["workspace-file-operator"].expected_outputs,
        )
        self.assertIn("path_scope_recorded", harnesses["workspace-file-operator"].evidence_ladder)
        self.assertIn("confirmation_recorded_when_destructive", harnesses["workspace-file-operator"].evidence_ladder)
        self.assertIn("workspace_file_task_card/v1", templates["workspace-file-operator"].content)
        self.assertIn("file_confirmation_gate/v1", templates["workspace-file-operator"].content)
        self.assertIn("Preferred harness for this skill: `workspace-file-operator`", templates["workspace-file-operator"].content)

        route_rules = {str(rule["id"]): rule for rule in _ROUTE_HINT_RULES}
        self.assertIn("workspace_file_operator", route_rules)
        self.assertIn("workspace-file-operator", route_rules["workspace_file_operator"]["workflow"])
        self.assertIn("list files", route_rules["workspace_file_operator"]["phrases"])

    def test_data_analysis_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("data-analysis", definitions)
        self.assertIn("data-analysis", harnesses)
        self.assertIn("data-analysis", templates)
        self.assertEqual(primary_harness_for_skill("data-analysis"), "data-analysis")
        self.assertEqual(definitions["data-analysis"].category, "analysis")
        self.assertEqual(definitions["data-analysis"].phase, "data-task")
        self.assertEqual(definitions["data-analysis"].quality_tier, "workflow-surface-gated")
        self.assertIn("data_analysis_task_card/v1", definitions["data-analysis"].expected_outputs)
        self.assertIn("dataset_scope/v1", definitions["data-analysis"].expected_outputs)
        self.assertIn("analysis_method_plan/v1", definitions["data-analysis"].expected_outputs)
        self.assertIn("analysis_result_summary/v1 when observed", definitions["data-analysis"].expected_outputs)
        self.assertIn("csv analysis", definitions["data-analysis"].triggers)
        self.assertIn("json analysis", definitions["data-analysis"].triggers)
        self.assertIn("log analysis", definitions["data-analysis"].triggers)
        self.assertIn("데이터 분석", definitions["data-analysis"].triggers)
        self.assertIn("hallucination", " ".join(definitions["data-analysis"].safety_rules).lower())
        self.assertIn("data_analysis_task_card/v1", " ".join(definitions["data-analysis"].artifact_expectations))
        self.assertIn("data_analysis_task_card/v1", harnesses["data-analysis"].expected_outputs)
        self.assertIn("dataset_scope/v1", harnesses["data-analysis"].expected_outputs)
        self.assertIn("schema_or_columns_recorded", harnesses["data-analysis"].evidence_ladder)
        self.assertIn("analysis_method_selected", harnesses["data-analysis"].evidence_ladder)
        self.assertIn("data_analysis_task_card/v1", templates["data-analysis"].content)
        self.assertIn("analysis_result_summary/v1", templates["data-analysis"].content)
        self.assertIn("Preferred harness for this skill: `data-analysis`", templates["data-analysis"].content)

        route_rules = {str(rule["id"]): rule for rule in _ROUTE_HINT_RULES}
        self.assertIn("data_analysis", route_rules)
        self.assertIn("data-analysis", route_rules["data_analysis"]["workflow"])
        self.assertIn("csv analysis", route_rules["data_analysis"]["phrases"])

    def test_cross_skill_product_evidence_card_stays_guidance_only(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}

        for name in ("research", "feedback-triage", "data-analysis"):
            with self.subTest(skill=name):
                self.assertIn("product_evidence_loop/v1", " ".join(definitions[name].expected_outputs))
                self.assertIn("prepared", " ".join(definitions[name].safety_rules).lower())

        self.assertNotIn("product-evidence-loop", definitions)

    def test_office_file_material_cues_stay_shared_across_surfaces(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        route_rules = {str(rule["id"]): rule for rule in _ROUTE_HINT_RULES}
        office_phrases = set(OFFICE_FILE_MATERIAL_PHRASES)

        self.assertTrue(
            set(OFFICE_FILE_MATERIAL_CATALOG_TRIGGERS).issubset(
                set(definitions["materials-package"].triggers)
            )
        )
        self.assertTrue(office_phrases.issubset(set(policy_module._MATERIALS_PACKAGE_PHRASES)))
        self.assertTrue(
            office_phrases.issubset(set(policy_module._WORKSPACE_FILE_OPERATOR_MATERIALS_BLOCKERS))
        )
        self.assertTrue(office_phrases.issubset(set(route_rules["materials_package"]["phrases"])))

    def test_command_operator_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("command-operator", definitions)
        self.assertIn("command-operator", harnesses)
        self.assertIn("command-operator", templates)
        self.assertEqual(primary_harness_for_skill("command-operator"), "command-operator")
        self.assertEqual(definitions["command-operator"].category, "command")
        self.assertEqual(definitions["command-operator"].phase, "command-task")
        self.assertEqual(definitions["command-operator"].quality_tier, "workflow-surface-gated")
        self.assertIn("command_task_card/v1", definitions["command-operator"].expected_outputs)
        self.assertIn("command_scope/v1", definitions["command-operator"].expected_outputs)
        self.assertIn("command_safety_gate/v1", definitions["command-operator"].expected_outputs)
        self.assertIn("command_result_manifest/v1 when observed", definitions["command-operator"].expected_outputs)
        self.assertIn("run command", definitions["command-operator"].triggers)
        self.assertIn("terminal command", definitions["command-operator"].triggers)
        self.assertIn("터미널 명령", definitions["command-operator"].triggers)
        self.assertIn("destructive", " ".join(definitions["command-operator"].safety_rules).lower())
        self.assertIn("command_task_card/v1", " ".join(definitions["command-operator"].artifact_expectations))
        self.assertIn("command_task_card/v1", harnesses["command-operator"].expected_outputs)
        self.assertIn("command_scope/v1", harnesses["command-operator"].expected_outputs)
        self.assertIn("command_safety_gate/v1", harnesses["command-operator"].expected_outputs)
        self.assertIn("command_text_recorded", harnesses["command-operator"].evidence_ladder)
        self.assertIn("working_directory_recorded", harnesses["command-operator"].evidence_ladder)
        self.assertIn("command_task_card/v1", templates["command-operator"].content)
        self.assertIn("command_result_manifest/v1", templates["command-operator"].content)
        self.assertIn("Preferred harness for this skill: `command-operator`", templates["command-operator"].content)

        route_rules = {str(rule["id"]): rule for rule in _ROUTE_HINT_RULES}
        self.assertIn("command_operator", route_rules)
        self.assertIn("command-operator", route_rules["command_operator"]["workflow"])
        self.assertIn("run command", route_rules["command_operator"]["phrases"])

    def test_connector_operator_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("connector-operator", definitions)
        self.assertIn("connector-operator", harnesses)
        self.assertIn("connector-operator", templates)
        self.assertEqual(primary_harness_for_skill("connector-operator"), "connector-operator")
        self.assertEqual(definitions["connector-operator"].category, "connector")
        self.assertEqual(definitions["connector-operator"].phase, "connector-task")
        self.assertEqual(definitions["connector-operator"].quality_tier, "workflow-surface-gated")
        self.assertIn("connector_task_card/v1", definitions["connector-operator"].expected_outputs)
        self.assertIn("connector_scope/v1", definitions["connector-operator"].expected_outputs)
        self.assertIn("connector_auth_boundary/v1", definitions["connector-operator"].expected_outputs)
        self.assertIn("connector_result_manifest/v1 when observed", definitions["connector-operator"].expected_outputs)
        self.assertIn("send email", definitions["connector-operator"].triggers)
        self.assertIn("linear ticket", definitions["connector-operator"].triggers)
        self.assertIn("notion page", definitions["connector-operator"].triggers)
        self.assertIn("이메일 보내", definitions["connector-operator"].triggers)
        self.assertIn("credential", " ".join(definitions["connector-operator"].safety_rules).lower())
        self.assertIn("connector_task_card/v1", " ".join(definitions["connector-operator"].artifact_expectations))
        self.assertIn("connector_task_card/v1", harnesses["connector-operator"].expected_outputs)
        self.assertIn("connector_scope/v1", harnesses["connector-operator"].expected_outputs)
        self.assertIn("connector_auth_boundary/v1", harnesses["connector-operator"].expected_outputs)
        self.assertIn("connector_action_recorded", harnesses["connector-operator"].evidence_ladder)
        self.assertIn("provider_boundary_recorded", harnesses["connector-operator"].evidence_ladder)
        self.assertIn("connector_task_card/v1", templates["connector-operator"].content)
        self.assertIn("connector_result_manifest/v1", templates["connector-operator"].content)
        self.assertIn("Preferred harness for this skill: `connector-operator`", templates["connector-operator"].content)

        route_rules = {str(rule["id"]): rule for rule in _ROUTE_HINT_RULES}
        self.assertIn("connector_operator", route_rules)
        self.assertIn("connector-operator", route_rules["connector_operator"]["workflow"])
        self.assertIn("send email", route_rules["connector_operator"]["phrases"])

    def test_live_info_operator_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("live-info-operator", definitions)
        self.assertIn("live-info-operator", harnesses)
        self.assertIn("live-info-operator", templates)
        self.assertEqual(primary_harness_for_skill("live-info-operator"), "live-info-operator")
        self.assertEqual(definitions["live-info-operator"].category, "live-info")
        self.assertEqual(definitions["live-info-operator"].phase, "live-info-task")
        self.assertEqual(definitions["live-info-operator"].quality_tier, "workflow-surface-gated")
        self.assertIn("live_info_task_card/v1", definitions["live-info-operator"].expected_outputs)
        self.assertIn("live_info_scope/v1", definitions["live-info-operator"].expected_outputs)
        self.assertIn("freshness_boundary/v1", definitions["live-info-operator"].expected_outputs)
        self.assertIn("live_info_result_manifest/v1 when observed", definitions["live-info-operator"].expected_outputs)
        self.assertIn("weather today", definitions["live-info-operator"].triggers)
        self.assertIn("stock price", definitions["live-info-operator"].triggers)
        self.assertIn("sports score", definitions["live-info-operator"].triggers)
        self.assertIn("오늘 날씨", definitions["live-info-operator"].triggers)
        self.assertIn("provider", " ".join(definitions["live-info-operator"].safety_rules).lower())
        self.assertIn("live_info_task_card/v1", " ".join(definitions["live-info-operator"].artifact_expectations))
        self.assertIn("live_info_task_card/v1", harnesses["live-info-operator"].expected_outputs)
        self.assertIn("live_info_scope/v1", harnesses["live-info-operator"].expected_outputs)
        self.assertIn("freshness_boundary/v1", harnesses["live-info-operator"].expected_outputs)
        self.assertIn("provider_boundary_recorded", harnesses["live-info-operator"].evidence_ladder)
        self.assertIn("freshness_boundary_recorded", harnesses["live-info-operator"].evidence_ladder)
        self.assertIn("live_info_task_card/v1", templates["live-info-operator"].content)
        self.assertIn("live_info_result_manifest/v1", templates["live-info-operator"].content)
        self.assertIn("Preferred harness for this skill: `live-info-operator`", templates["live-info-operator"].content)

        route_rules = {str(rule["id"]): rule for rule in _ROUTE_HINT_RULES}
        self.assertIn("live_info_operator", route_rules)
        self.assertIn("live-info-operator", route_rules["live_info_operator"]["workflow"])
        self.assertIn("weather today", route_rules["live_info_operator"]["phrases"])

    def test_external_connector_readiness_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("external-connector-readiness", definitions)
        self.assertIn("external-connector-readiness", harnesses)
        self.assertIn("external-connector-readiness", templates)
        self.assertEqual(primary_harness_for_skill("external-connector-readiness"), "external-connector-readiness")
        self.assertEqual(definitions["external-connector-readiness"].category, "connector")
        self.assertEqual(definitions["external-connector-readiness"].phase, "connector-readiness")
        self.assertEqual(definitions["external-connector-readiness"].quality_tier, "workflow-surface-gated")
        self.assertIn(
            "external_connector_readiness_card/v1",
            definitions["external-connector-readiness"].expected_outputs,
        )
        self.assertIn("connector_capability_matrix/v1", definitions["external-connector-readiness"].expected_outputs)
        self.assertIn("auth_cost_boundary/v1", definitions["external-connector-readiness"].expected_outputs)
        self.assertIn(
            "multimodal_routing_policy/v1 when screenshots, audio, video, or files are involved",
            definitions["external-connector-readiness"].expected_outputs,
        )
        self.assertIn(
            "connector_trial_manifest/v1 when observed",
            definitions["external-connector-readiness"].expected_outputs,
        )
        self.assertIn("weather plugin readiness", definitions["external-connector-readiness"].triggers)
        self.assertIn("onequery read-only sql", definitions["external-connector-readiness"].triggers)
        self.assertIn("nextcloud connector", definitions["external-connector-readiness"].triggers)
        self.assertIn("멀티모달 커넥터", definitions["external-connector-readiness"].triggers)
        readiness_text = " ".join(definitions["external-connector-readiness"].safety_rules).lower()
        self.assertIn("cost", readiness_text)
        self.assertIn("credential", readiness_text)
        self.assertIn("multimodal", readiness_text)
        self.assertIn(
            "external_connector_readiness_card/v1",
            " ".join(definitions["external-connector-readiness"].artifact_expectations),
        )
        self.assertIn("connector_capability_matrix/v1", harnesses["external-connector-readiness"].expected_outputs)
        self.assertIn("auth_cost_boundary/v1", harnesses["external-connector-readiness"].expected_outputs)
        self.assertIn(
            "connector_route_selected",
            harnesses["external-connector-readiness"].evidence_ladder,
        )
        self.assertIn(
            "cost_and_credential_boundary_recorded",
            harnesses["external-connector-readiness"].evidence_ladder,
        )
        self.assertIn("external_connector_readiness_card/v1", templates["external-connector-readiness"].content)
        self.assertIn("connector_trial_manifest/v1", templates["external-connector-readiness"].content)
        self.assertIn(
            "Preferred harness for this skill: `external-connector-readiness`",
            templates["external-connector-readiness"].content,
        )

        route_rules = {str(rule["id"]): rule for rule in _ROUTE_HINT_RULES}
        self.assertIn("external_connector_readiness", route_rules)
        self.assertIn("external-connector-readiness", route_rules["external_connector_readiness"]["workflow"])
        self.assertIn("weather plugin readiness", route_rules["external_connector_readiness"]["phrases"])

    def test_prompt_import_readiness_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("prompt-import-readiness", definitions)
        self.assertIn("prompt-import-readiness", harnesses)
        self.assertIn("prompt-import-readiness", templates)
        self.assertEqual(primary_harness_for_skill("prompt-import-readiness"), "prompt-import-readiness")
        self.assertEqual(definitions["prompt-import-readiness"].category, "prompt")
        self.assertEqual(definitions["prompt-import-readiness"].phase, "prompt-import-readiness")
        self.assertEqual(definitions["prompt-import-readiness"].quality_tier, "workflow-surface-gated")
        self.assertIn("prompt_import_readiness_card/v1", definitions["prompt-import-readiness"].expected_outputs)
        self.assertIn("prompt_source_inventory/v1", definitions["prompt-import-readiness"].expected_outputs)
        self.assertIn("argument_interpolation_policy/v1", definitions["prompt-import-readiness"].expected_outputs)
        self.assertIn("slash prompt import", definitions["prompt-import-readiness"].triggers)
        self.assertIn("codex prompt import", definitions["prompt-import-readiness"].triggers)
        self.assertIn("슬래시 프롬프트 가져오기", definitions["prompt-import-readiness"].triggers)
        readiness_text = " ".join(definitions["prompt-import-readiness"].safety_rules).lower()
        self.assertIn("prompt mutation", readiness_text)
        self.assertIn("slash command", readiness_text)
        self.assertIn("trust", readiness_text)
        self.assertIn("prompt_import_readiness_card/v1", " ".join(definitions["prompt-import-readiness"].artifact_expectations))
        self.assertIn("prompt_source_inventory/v1", harnesses["prompt-import-readiness"].expected_outputs)
        self.assertIn("argument_interpolation_policy/v1", harnesses["prompt-import-readiness"].expected_outputs)
        self.assertIn("prompt_sources_recorded", harnesses["prompt-import-readiness"].evidence_ladder)
        self.assertIn("slash_command_collisions_recorded", harnesses["prompt-import-readiness"].evidence_ladder)
        self.assertIn("prompt_import_readiness_card/v1", templates["prompt-import-readiness"].content)
        self.assertIn("prompt_import_manifest/v1", templates["prompt-import-readiness"].content)
        self.assertIn(
            "Preferred harness for this skill: `prompt-import-readiness`",
            templates["prompt-import-readiness"].content,
        )

        route_rules = {str(rule["id"]): rule for rule in _ROUTE_HINT_RULES}
        self.assertIn("prompt_import_readiness", route_rules)
        self.assertIn("prompt-import-readiness", route_rules["prompt_import_readiness"]["workflow"])
        self.assertIn("slash prompt import", route_rules["prompt_import_readiness"]["phrases"])

    def test_physical_device_readiness_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("physical-device-readiness", definitions)
        self.assertIn("physical-device-readiness", harnesses)
        self.assertIn("physical-device-readiness", templates)
        self.assertEqual(primary_harness_for_skill("physical-device-readiness"), "physical-device-readiness")
        self.assertEqual(definitions["physical-device-readiness"].category, "operations")
        self.assertEqual(definitions["physical-device-readiness"].phase, "device-readiness")
        self.assertEqual(definitions["physical-device-readiness"].quality_tier, "workflow-surface-gated")
        self.assertIn(
            "physical_device_readiness_card/v1",
            definitions["physical-device-readiness"].expected_outputs,
        )
        self.assertIn("device_safety_envelope/v1", definitions["physical-device-readiness"].expected_outputs)
        self.assertIn("operator_approval_policy/v1", definitions["physical-device-readiness"].expected_outputs)
        self.assertIn("snapmaker printer safety", definitions["physical-device-readiness"].triggers)
        self.assertIn("iot relay safety", definitions["physical-device-readiness"].triggers)
        self.assertIn("물리 장비 안전", definitions["physical-device-readiness"].triggers)
        readiness_text = " ".join(definitions["physical-device-readiness"].safety_rules).lower()
        self.assertIn("camera", readiness_text)
        self.assertIn("heat", readiness_text)
        self.assertIn("physical", readiness_text)
        self.assertIn(
            "physical_device_readiness_card/v1",
            " ".join(definitions["physical-device-readiness"].artifact_expectations),
        )
        self.assertIn("device_safety_envelope/v1", harnesses["physical-device-readiness"].expected_outputs)
        self.assertIn("operator_approval_policy/v1", harnesses["physical-device-readiness"].expected_outputs)
        self.assertIn("device_scope_selected", harnesses["physical-device-readiness"].evidence_ladder)
        self.assertIn(
            "physical_safety_boundary_recorded",
            harnesses["physical-device-readiness"].evidence_ladder,
        )
        self.assertIn("physical_device_readiness_card/v1", templates["physical-device-readiness"].content)
        self.assertIn("device_trial_manifest/v1", templates["physical-device-readiness"].content)
        self.assertIn(
            "Preferred harness for this skill: `physical-device-readiness`",
            templates["physical-device-readiness"].content,
        )

        route_rules = {str(rule["id"]): rule for rule in _ROUTE_HINT_RULES}
        self.assertIn("physical_device_readiness", route_rules)
        self.assertIn("physical-device-readiness", route_rules["physical_device_readiness"]["workflow"])
        self.assertIn("snapmaker printer safety", route_rules["physical_device_readiness"]["phrases"])

    def test_content_operator_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("content-operator", definitions)
        self.assertIn("content-operator", harnesses)
        self.assertIn("content-operator", templates)
        self.assertEqual(primary_harness_for_skill("content-operator"), "content-operator")
        self.assertEqual(definitions["content-operator"].category, "content")
        self.assertEqual(definitions["content-operator"].phase, "content-task")
        self.assertEqual(definitions["content-operator"].quality_tier, "workflow-surface-gated")
        self.assertIn("content_task_card/v1", definitions["content-operator"].expected_outputs)
        self.assertIn("source_scope/v1", definitions["content-operator"].expected_outputs)
        self.assertIn("audience_tone_style/v1", definitions["content-operator"].expected_outputs)
        self.assertIn("content_output_manifest/v1 when observed", definitions["content-operator"].expected_outputs)
        self.assertIn("release notes", definitions["content-operator"].triggers)
        self.assertIn("newsletter draft", definitions["content-operator"].triggers)
        self.assertIn("고객 공지문", definitions["content-operator"].triggers)
        self.assertIn("hallucination", " ".join(definitions["content-operator"].safety_rules).lower())
        self.assertIn("content_task_card/v1", " ".join(definitions["content-operator"].artifact_expectations))
        self.assertIn("content_task_card/v1", harnesses["content-operator"].expected_outputs)
        self.assertIn("source_scope/v1", harnesses["content-operator"].expected_outputs)
        self.assertIn("audience_tone_style/v1", harnesses["content-operator"].expected_outputs)
        self.assertIn("audience_recorded", harnesses["content-operator"].evidence_ladder)
        self.assertIn("content_task_card/v1", templates["content-operator"].content)
        self.assertIn("content_output_manifest/v1", templates["content-operator"].content)
        self.assertIn("Preferred harness for this skill: `content-operator`", templates["content-operator"].content)

        route_rules = {str(rule["id"]): rule for rule in _ROUTE_HINT_RULES}
        self.assertIn("content_operator", route_rules)
        self.assertIn("content-operator", route_rules["content_operator"]["workflow"])
        self.assertIn("release notes", route_rules["content_operator"]["phrases"])

    def test_media_input_operator_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("media-input-operator", definitions)
        self.assertIn("media-input-operator", harnesses)
        self.assertIn("media-input-operator", templates)
        self.assertEqual(primary_harness_for_skill("media-input-operator"), "media-input-operator")
        self.assertEqual(definitions["media-input-operator"].category, "media")
        self.assertEqual(definitions["media-input-operator"].phase, "media-input-task")
        self.assertEqual(definitions["media-input-operator"].quality_tier, "workflow-surface-gated")
        self.assertIn("media_input_task_card/v1", definitions["media-input-operator"].expected_outputs)
        self.assertIn("media_source_scope/v1", definitions["media-input-operator"].expected_outputs)
        self.assertIn("transcript_boundary/v1", definitions["media-input-operator"].expected_outputs)
        self.assertIn("media_result_manifest/v1 when observed", definitions["media-input-operator"].expected_outputs)
        self.assertIn("youtube summary", definitions["media-input-operator"].triggers)
        self.assertIn("transcribe audio", definitions["media-input-operator"].triggers)
        self.assertIn("유튜브 요약", definitions["media-input-operator"].triggers)
        self.assertIn("transcript", " ".join(definitions["media-input-operator"].safety_rules).lower())
        self.assertIn("media_input_task_card/v1", " ".join(definitions["media-input-operator"].artifact_expectations))
        self.assertIn("media_input_task_card/v1", harnesses["media-input-operator"].expected_outputs)
        self.assertIn("media_source_scope/v1", harnesses["media-input-operator"].expected_outputs)
        self.assertIn("transcript_boundary/v1", harnesses["media-input-operator"].expected_outputs)
        self.assertIn("media_source_scope_recorded", harnesses["media-input-operator"].evidence_ladder)
        self.assertIn("transcript_boundary_recorded", harnesses["media-input-operator"].evidence_ladder)
        self.assertIn("media_input_task_card/v1", templates["media-input-operator"].content)
        self.assertIn("media_result_manifest/v1", templates["media-input-operator"].content)
        self.assertIn("Preferred harness for this skill: `media-input-operator`", templates["media-input-operator"].content)

        route_rules = {str(rule["id"]): rule for rule in _ROUTE_HINT_RULES}
        self.assertIn("media_input_operator", route_rules)
        self.assertIn("media-input-operator", route_rules["media_input_operator"]["workflow"])
        self.assertIn("youtube summary", route_rules["media_input_operator"]["phrases"])

    def test_build_failure_triage_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("build-failure-triage", definitions)
        self.assertIn("build-failure-triage", harnesses)
        self.assertIn("build-failure-triage", templates)
        self.assertEqual(primary_harness_for_skill("build-failure-triage"), "build-failure-triage")
        self.assertEqual(definitions["build-failure-triage"].category, "verification")
        self.assertEqual(definitions["build-failure-triage"].phase, "build-failure-triage")
        self.assertEqual(definitions["build-failure-triage"].quality_tier, "build-failure-triage-gated")
        self.assertIn("build_failure_triage_plan/v1", definitions["build-failure-triage"].expected_outputs)
        self.assertIn("failure_log_digest/v1", definitions["build-failure-triage"].expected_outputs)
        self.assertIn("failure_cluster_matrix/v1", definitions["build-failure-triage"].expected_outputs)
        self.assertIn("root_cause_hypothesis_set/v1", definitions["build-failure-triage"].expected_outputs)
        self.assertIn("minimal_fix_handoff/v1 when remediation is requested", definitions["build-failure-triage"].expected_outputs)
        self.assertIn("build_failure_triage_verdict/v1", definitions["build-failure-triage"].expected_outputs)
        self.assertIn("Do not claim the build", " ".join(definitions["build-failure-triage"].safety_rules))
        self.assertIn("rerun_plan/v1", " ".join(definitions["build-failure-triage"].artifact_expectations))
        self.assertIn("failure_log_digest/v1", harnesses["build-failure-triage"].expected_outputs)
        self.assertIn("failure_cluster_matrix_prepared", harnesses["build-failure-triage"].evidence_ladder)
        self.assertIn("root_cause_hypotheses_ranked", harnesses["build-failure-triage"].evidence_ladder)
        self.assertTrue(
            {
                "prepare_build_failure_triage",
                "show_build_failure_triage",
                "record_failure_log",
                "record_failure_cluster",
                "record_root_cause_hypothesis",
                "prepare_minimal_fix_handoff",
                "record_rerun_plan",
                "route_to_verification_gate",
            }.issubset(set(VISIBLE_ACTIONS))
        )
        self.assertIn("failure_log_digest/v1", templates["build-failure-triage"].content)
        self.assertIn("failure_cluster_matrix/v1", templates["build-failure-triage"].content)
        self.assertIn("minimal_fix_handoff/v1", templates["build-failure-triage"].content)
        self.assertIn("Preferred harness for this skill: `build-failure-triage`", templates["build-failure-triage"].content)

        route_rules = {str(rule["id"]): rule for rule in _ROUTE_HINT_RULES}
        self.assertEqual(route_rules["build_failure_triage"]["workflow"], "build-failure-triage")
        self.assertEqual(route_rules["build_failure_triage"]["next_action"], "prepare_build_failure_triage")
        self.assertIn("CI pass", route_rules["build_failure_triage"]["not_evidence_yet"])

    def test_ecc_inspired_operator_skill_contracts_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}
        expected = {
            "workspace-audit": {
                "category": "operations",
                "phase": "workspace-audit",
                "quality_tier": "workspace-audit-gated",
                "output": "surface_inventory/v1",
                "ladder": "capability_gap_matrix_prepared",
                "action": "prepare_workspace_audit",
                "template": "config_security_findings/v1",
            },
            "production-audit": {
                "category": "review",
                "phase": "production-readiness",
                "quality_tier": "production-readiness-gated",
                "output": "readiness_matrix/v1",
                "ladder": "release_gate_verdict_recorded",
                "action": "prepare_production_audit",
                "template": "rollback_and_monitoring_plan/v1",
            },
            "verification-gate": {
                "category": "verification",
                "phase": "verification-gate",
                "quality_tier": "verification-gated",
                "output": "verification_matrix/v1",
                "ladder": "claim_verdict_recorded",
                "action": "prepare_verification_gate",
                "template": "observed_check_results/v1",
            },
            "build-failure-triage": {
                "category": "verification",
                "phase": "build-failure-triage",
                "quality_tier": "build-failure-triage-gated",
                "output": "failure_log_digest/v1",
                "ladder": "failure_cluster_matrix_prepared",
                "action": "prepare_build_failure_triage",
                "template": "minimal_fix_handoff/v1",
            },
            "agent-evaluation": {
                "category": "operations",
                "phase": "agent-evaluation",
                "quality_tier": "agent-eval-gated",
                "output": "paired_run_decision/v2",
                "ladder": "selection_recommendation_recorded",
                "action": "prepare_agent_evaluation",
                "template": "paired_run_decision/v2",
            },
            "rules-distill": {
                "category": "knowledge",
                "phase": "rules-distillation",
                "quality_tier": "rules-distillation-gated",
                "output": "principle_candidate_set/v1",
                "ladder": "review_state_recorded",
                "action": "prepare_rules_distillation",
                "template": "duplication_conflict_report/v1",
            },
            "codebase-onboarding": {
                "category": "planning",
                "phase": "codebase-onboarding",
                "quality_tier": "onboarding-gated",
                "output": "repo_map/v1",
                "ladder": "first_task_runway_prepared",
                "action": "prepare_codebase_onboarding",
                "template": "first_task_runway/v1",
            },
            "codegraph-refresh": {
                "category": "planning",
                "phase": "codegraph-refresh",
                "quality_tier": "codegraph-gated",
                "output": "codegraph_command_plan/v1",
                "ladder": "codegraph_handoff_observed_when_available",
                "action": "prepare_codegraph_refresh",
                "template": ".omh/codegraph/codegraph.json",
            },
            "skill-scout": {
                "category": "operations",
                "phase": "skill-scout",
                "quality_tier": "workflow-surface-gated",
                "output": "skill_scout_recommendation/v1",
                "ladder": "external_candidates_reviewed_when_observed",
                "action": "prepare_skill_scout",
                "template": "skill_adoption_decision_matrix/v1",
            },
            "agent-debug": {
                "category": "operations",
                "phase": "agent-debug",
                "quality_tier": "workflow-surface-gated",
                "output": "agent_debug_report/v1",
                "ladder": "failure_state_captured",
                "action": "prepare_agent_debug",
                "template": "contained_recovery_action/v1",
            },
            "failure-signal-audit": {
                "category": "review",
                "phase": "failure-signal-audit",
                "quality_tier": "workflow-surface-gated",
                "output": "failure_signal_audit_plan/v1",
                "ladder": "fallback_risk_matrix_prepared",
                "action": "prepare_failure_signal_audit",
                "template": "false_green_status_review/v1",
            },
            "accessibility-audit": {
                "category": "accessibility",
                "phase": "accessibility-audit",
                "quality_tier": "accessibility-audit-gated",
                "output": "wcag_success_criteria_matrix/v1",
                "ladder": "focus_keyboard_trace_recorded_when_available",
                "action": "prepare_accessibility_audit",
                "template": "screen_reader_announcement_map/v1",
            },
            "instinct-ledger": {
                "category": "optimization",
                "phase": "instinct-ledger",
                "quality_tier": "workflow-surface-gated",
                "output": "instinct_ledger_plan/v1",
                "ladder": "atomic_instinct_candidates_prepared",
                "action": "prepare_instinct_ledger",
                "template": "instinct_candidate/v1",
            },
            "context-budget-review": {
                "category": "observability",
                "phase": "context-budget-review",
                "quality_tier": "context-budget-gated",
                "output": "must_keep_context_pack/v1",
                "ladder": "overflow_recovery_route_prepared",
                "action": "prepare_context_budget_review",
                "template": "budget_risk_register/v1",
            },
            "security-safety-review": {
                "category": "review",
                "phase": "security-safety-review",
                "quality_tier": "security-safety-gated",
                "output": "threat_surface_map/v1",
                "ladder": "safe_action_policy_recorded",
                "action": "prepare_security_safety_review",
                "template": "prompt_injection_risk_review/v1",
            },
        }

        for name, contract in expected.items():
            with self.subTest(name=name):
                self.assertIn(name, definitions)
                self.assertIn(name, harnesses)
                self.assertIn(name, templates)
                self.assertEqual(primary_harness_for_skill(name), name)
                self.assertEqual(definitions[name].category, contract["category"])
                self.assertEqual(definitions[name].phase, contract["phase"])
                self.assertEqual(definitions[name].quality_tier, contract["quality_tier"])
                self.assertIn(contract["output"], definitions[name].expected_outputs)
                self.assertIn(contract["output"], harnesses[name].expected_outputs)
                self.assertIn(contract["ladder"], harnesses[name].evidence_ladder)
                self.assertIn(contract["action"], harnesses[name].wrapper_actions)
                self.assertIn(contract["action"], VISIBLE_ACTIONS)
                self.assertIn(contract["template"], templates[name].content)
                self.assertIn(f"Preferred harness for this skill: `{name}`", templates[name].content)
                self.assertIn("not_observed", templates[name].content)

        agent_evaluation = harnesses["agent-evaluation"]
        self.assertNotIn("scorecard_prepared", agent_evaluation.evidence_ladder)
        self.assertEqual(agent_evaluation.expected_outputs, ("paired_run_decision/v2",))

    def test_paper_learning_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("paper-learning", definitions)
        self.assertIn("paper-learning", harnesses)
        self.assertIn("paper-learning", templates)
        self.assertEqual(primary_harness_for_skill("paper-learning"), "paper-learning")
        self.assertEqual(definitions["paper-learning"].category, "research")
        self.assertEqual(definitions["paper-learning"].phase, "paper-learning")
        self.assertIn("paper_learning_card/v1", definitions["paper-learning"].expected_outputs)
        self.assertIn("source_state boundary", definitions["paper-learning"].expected_outputs)
        self.assertIn("coverage ledger", definitions["paper-learning"].expected_outputs)
        self.assertIn("metadata_only", " ".join(definitions["paper-learning"].quality_bar))
        self.assertIn("file_text_extraction_observed", " ".join(definitions["paper-learning"].quality_bar))
        self.assertIn("full_pdf_extraction", " ".join(definitions["paper-learning"].final_checklist))
        self.assertIn("paper_learning_card/v1", harnesses["paper-learning"].expected_outputs)
        self.assertIn("coverage_ledger_prepared", harnesses["paper-learning"].evidence_ladder)
        self.assertIn("show_coverage_ledger", harnesses["paper-learning"].wrapper_actions)
        self.assertIn("record_file_text_extraction_observed", harnesses["paper-learning"].wrapper_actions)
        self.assertTrue(
            {
                "prepare_paper_learning",
                "choose_explanation_level",
                "show_paper_source_requirements",
                "record_paper_metadata",
                "record_paper_excerpt_observed",
                "record_file_text_extraction_observed",
                "show_paper_learning",
                "continue_next_section",
                "revise_explanation_level",
                "show_coverage_ledger",
                "record_user_review",
            }.issubset(set(VISIBLE_ACTIONS))
        )
        self.assertIn("paper_learning_card/v1", templates["paper-learning"].content)
        self.assertIn("coverage ledger", templates["paper-learning"].content)
        self.assertIn("Preferred harness for this skill: `paper-learning`", templates["paper-learning"].content)

    def test_source_finder_contract_surfaces_stay_in_sync(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        templates = {template.name: template for template in builtin_skill_templates()}

        self.assertIn("source-finder", definitions)
        self.assertIn("source-finder", harnesses)
        self.assertIn("source-finder", templates)
        self.assertEqual(primary_harness_for_skill("source-finder"), "source-finder")
        self.assertEqual(definitions["source-finder"].category, "research")
        self.assertEqual(definitions["source-finder"].phase, "source-acquisition")
        self.assertIn("source_finder_plan/v1", definitions["source-finder"].expected_outputs)
        self.assertIn("source_candidate_set/v1", definitions["source-finder"].expected_outputs)
        self.assertIn("source_acquisition_status/v1", harnesses["source-finder"].expected_outputs)
        self.assertIn("candidate_set_prepared", harnesses["source-finder"].evidence_ladder)
        self.assertIn("record_source_link_observed", harnesses["source-finder"].wrapper_actions)
        self.assertIn("route_to_downstream_workflow", harnesses["source-finder"].wrapper_actions)
        self.assertTrue(
            {
                "prepare_source_finder_plan",
                "show_source_candidates",
                "record_source_candidate",
                "record_source_link_observed",
                "record_download_observed",
                "record_file_hash",
                "record_text_extraction_observed",
                "record_license_check",
                "choose_source",
                "route_to_downstream_workflow",
                "show_acquisition_status",
            }.issubset(set(VISIBLE_ACTIONS))
        )
        self.assertIn("source_finder_plan/v1", templates["source-finder"].content)
        self.assertIn("source_candidate_set/v1", templates["source-finder"].content)
        self.assertIn("Preferred harness for this skill: `source-finder`", templates["source-finder"].content)

    def test_catalog_definitions_expose_required_metadata_fields(self) -> None:
        for definition in builtin_definitions():
            self.assertTrue(definition.description.startswith("[omh] "), definition.name)
            self.assertTrue(definition.category, definition.name)
            self.assertTrue(definition.phase, definition.name)
            self.assertTrue(definition.quality_tier, definition.name)
            self.assertGreaterEqual(len(definition.quality_bar), 1, definition.name)
            self.assertGreaterEqual(len(definition.required_inputs), 1, definition.name)
            self.assertGreaterEqual(len(definition.expected_outputs), 1, definition.name)
            self.assertGreaterEqual(len(definition.artifact_expectations), 1, definition.name)
            self.assertGreaterEqual(len(definition.safety_rules), 1, definition.name)
            self.assertTrue(definition.why_this_exists, definition.name)
            self.assertGreaterEqual(len(definition.do_not_use_when), 1, definition.name)
            self.assertIsNotNone(definition.good_example, definition.name)
            self.assertIsNotNone(definition.bad_example, definition.name)
            self.assertTrue(definition.good_example.prompt, definition.name)
            self.assertTrue(definition.good_example.expected, definition.name)
            self.assertTrue(definition.good_example.why, definition.name)
            self.assertTrue(definition.bad_example.prompt, definition.name)
            self.assertTrue(definition.bad_example.expected, definition.name)
            self.assertTrue(definition.bad_example.why, definition.name)
            self.assertTrue(definition.hermes_role, definition.name)
            self.assertIn(definition.delegation_boundary, {"default", "retained", "retained-catalog-intent"}, definition.name)
            self.assertTrue(definition.handoff_policy, definition.name)
        for template in builtin_skill_templates():
            self.assertIn('description: "[omh] ', template.content.split("---", 2)[1], template.name)

    def test_g003_sibling_boundaries_are_reciprocal_and_outcome_shaped(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        expected_outcomes = {
            "research": (
                "typed candidate list or acquisition status",
                "market, customer, or pricing decision brief",
                # `best-practice-research` retired into `web-research` (#1691),
                # so the official/upstream-guidance boundary and the one-round
                # lookup boundary are the same statement now.
                "One cited retrieval round settles the question",
            ),
            "source-finder": (
                "factual findings, comparison, or a summary",
                "business decision brief",
            ),
            "research-brief": (
                "fresh links, citations, or current facts",
                "source types, candidates, or acquisition state",
            ),
            "best-practice-research": ("market or literature comparison",),
            "ralph": ("survive sessions as a ledger",),
            "ultragoal": (
                "already-scoped task only needs one owner",
                "discovered or reframed repeatedly",
            ),
            "loop": ("Scope and milestones are already known",),
            "team": ("accepted implementation plan with disjoint files",),
            "ultrawork": ("exploratory research or QA coordination",),
            "ultraprocess": ("product shaping and explicitly includes release, deploy, or monitor",),
            "idea-to-deploy": ("concrete repo change whose stopping point is one PR-ready cycle",),
            "ops-review": ("durable cadence history, minutes, a decision log, or action history",),
            "operating-rhythm": ("weekly status/risk summary",),
        }

        for name, outcomes in expected_outcomes.items():
            boundary = " ".join(definitions[name].do_not_use_when)
            with self.subTest(skill=name):
                for outcome in outcomes:
                    self.assertIn(outcome, boundary)

    def test_g003_heavy_workflows_have_one_proportionality_guard_each(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        for name in ("ralph", "ultraprocess", "team", "ultrawork", "cto-loop", "idea-to-deploy"):
            with self.subTest(skill=name):
                guards = [line for line in definitions[name].do_not_use_when if "settings-only" in line]
                self.assertEqual(len(guards), 1)
                self.assertIn("one bounded edit", guards[0])
                self.assertIn("explicitly low-risk", guards[0])
                self.assertIn("direct owner", guards[0])
                self.assertIn("verification path", guards[0])
                self.assertIn("direct answer/diagnosis", guards[0])
                self.assertNotIn("codex", guards[0].lower())

    def test_reasoning_demand_inherits_by_category_and_surfaces_in_catalog_outputs(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        self.assertEqual(definitions["oh-my-hermes"].reasoning_demand, "light")
        self.assertEqual(definitions["research"].reasoning_demand, "standard")
        self.assertEqual(definitions["ralph"].reasoning_demand, "heavy")
        self.assertTrue(all(definition.reasoning_demand in REASONING_DEMAND_VALUES for definition in definitions.values()))

        inherited = SkillDefinition("inherited-reasoning", "A test skill.", (), "Use when testing inheritance.", category="research")
        explicit = SkillDefinition(
            "explicit-reasoning",
            "A test skill.",
            (),
            "Use when testing an override.",
            category="research",
            reasoning_demand="heavy",
        )
        self.assertEqual(inherited.reasoning_demand, "standard")
        self.assertEqual(explicit.reasoning_demand, "heavy")

        from omh.skills.validation import _validate_skill_definition

        for invalid_value in ("unsupported", None, False, 0):
            with self.subTest(invalid_reasoning_demand=invalid_value):
                invalid = SkillDefinition(
                    "invalid-reasoning",
                    "A test skill.",
                    (),
                    "Use when validating demand values.",
                    reasoning_demand=invalid_value,
                )
                # Category inheritance must fill only the empty-string default;
                # falsey non-string values must survive construction unchanged
                # so validation can reject them instead of silently coercing.
                self.assertEqual(invalid.reasoning_demand, invalid_value)
                errors = _validate_skill_definition(invalid, {primary_harness_for_skill(invalid.name)})
                self.assertTrue(any("reasoning_demand" in error for error in errors))

        templates = {template.name: template for template in builtin_skill_templates()}
        self.assertIn("Reasoning demand: `light`", templates["oh-my-hermes"].content)
        self.assertIn("Reasoning demand: `heavy`", workflow_skill("ralph").content)
        payload = workflow_reference_payload()
        skills = {skill["name"]: skill for skill in payload["skills"]}
        self.assertEqual(skills["ralph"]["reasoning_demand"], "heavy")
        self.assertEqual(skills["research"]["reasoning_demand"], "standard")

    def test_default_examples_are_concrete_and_trigger_safe(self) -> None:
        definition = SkillDefinition(
            "empty-trigger-safe",
            "Example skill for empty trigger safety.",
            (),
            "Use when validating catalog defaults.",
        )

        self.assertIn("empty-trigger-safe:", definition.good_example.prompt)
        self.assertIn("empty-trigger-safe:", definition.bad_example.prompt)

        combined = workflow_reference_markdown() + "\n".join(
            template.content for template in builtin_skill_templates()
        )
        self.assertNotIn("<task that matches this workflow>", combined)
        self.assertNotIn("<unrelated or unaccepted work>", combined)

    def test_flagship_skills_render_quality_rubric_examples(self) -> None:
        templates = {template.name: template.content for template in builtin_skill_templates()}
        full_contracts = {
            template.skill_name: template.content
            for template in builtin_skill_reference_templates()
            if template.relative_path == "references/full-contract.md"
        }
        definitions = {definition.name: definition for definition in builtin_definitions()}

        for name in FLAGSHIP_SKILLS:
            with self.subTest(name=name):
                self.assertIn(name, templates)
                definition = definitions[name]
                content = templates[name] + "\n" + full_contracts.get(name, "")

                self.assertIn("## Why This Exists", content)
                self.assertIn("## Do Not Use When", content)
                self.assertIn("## Examples", content)
                self.assertIn("Good example:", content)
                self.assertIn("Bad example:", content)
                self.assertIn(definition.why_this_exists, content)
                for rule in definition.do_not_use_when:
                    # Rendered with each installed sibling under its loadable label.
                    self.assertIn(loadable_skill_mentions(rule), content)
                self.assertIn(definition.good_example.prompt, content)
                self.assertIn(definition.good_example.expected, content)
                self.assertIn(definition.good_example.why, content)
                self.assertIn(definition.bad_example.prompt, content)
                self.assertIn(definition.bad_example.expected, content)
                self.assertIn(definition.bad_example.why, content)
                self.assertNotIn("<task that matches this workflow>", definition.good_example.prompt)
                self.assertNotIn("<unrelated or unaccepted work>", definition.bad_example.prompt)

    def test_opening_steps_render_above_the_catalog_metadata_block(self) -> None:
        """An opening step must be reachable before the run it governs starts.

        `quality_bar` renders under `## Catalog Metadata`, which sits below
        `When to Use` in every workflow body and reads as machine-readable
        bookkeeping. A directive placed there is discovered, if at all, after
        the engine has already begun. This asserts the ordering in the rendered
        bytes for both the Hermes skills and the Agent Skills projection, and
        that the Hermes-declared text actually reaches the section.
        """
        from omh.skills.render import agent_skill_templates

        for renderer in (builtin_skill_templates, agent_skill_templates):
            rendered = {template.name: template.content for template in renderer()}
            definitions = {
                definition.name: definition
                for definition in builtin_definitions()
                if definition.opening_steps
            }
            self.assertIn("ultrawork", definitions)
            for name, definition in definitions.items():
                display = omh_skill_display_name(name)
                content = rendered.get(name) or rendered.get(display)
                if content is None:  # hermes-only skills have no portable body
                    continue
                with self.subTest(renderer=renderer.__name__, skill=name):
                    headings = [
                        line for line in content.splitlines() if line.startswith("## ")
                    ]
                    self.assertIn("## First Steps", headings)
                    # The first section after the one that says what the skill is
                    # for. Asserting only "somewhere above Catalog Metadata" would
                    # pass with the steps rendered below Recovery Notes, which is
                    # the same failure one section higher.
                    self.assertEqual(
                        headings[headings.index("## Why This Exists") + 1],
                        "## First Steps",
                    )
                    self.assertLess(
                        headings.index("## First Steps"),
                        headings.index("## Catalog Metadata"),
                    )
                    self.assertLess(
                        headings.index("## First Steps"),
                        headings.index("## When to Use"),
                    )
                    if renderer is builtin_skill_templates:
                        for step in definition.opening_steps:
                            self.assertIn(translate_sibling_mentions(step, owner=definition.name), content)

    def test_catalog_marks_retained_and_codex_handoff_skills(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        retained = set(retained_delegation_skill_names())
        catalog_intent_retained = set(catalog_intent_delegation_skill_names())

        self.assertEqual(definitions["deep-interview"].hermes_role, "planner")
        self.assertEqual(definitions["research"].hermes_role, "researcher")
        self.assertEqual(definitions["ralplan"].hermes_role, "planner")
        self.assertEqual(definitions["ultraprocess"].hermes_role, "handoff-guide")
        self.assertEqual(
            definitions["ultraprocess"].description,
            "[omh] Ultraprocess - one full task-to-PR cycle: codebase research, reviewed plan, coding handoff to the selected executor, code review, docs sync, and PR, tracked end to end.",
        )
        self.assertEqual(definitions["ultrawork"].hermes_role, "handoff-guide")
        self.assertEqual(definitions["ai-slop-cleaner"].hermes_role, "handoff-guide")
        self.assertIn("ulw", definitions["ultrawork"].triggers)
        self.assertIn("$ulw", definitions["ultrawork"].triggers)
        # Changed on purpose: the owner made the Hermes coding harness with
        # per-lane mixture routing the default implementation owner, so the
        # policy now asserts the Hermes-native default plus the explicit
        # opt-in-only external handoff instead of a generic "selected runtime".
        self.assertIn("Hermes-native delegate_task subagents", definitions["ultrawork"].handoff_policy)
        self.assertIn("omh_delegate_route", definitions["ultrawork"].handoff_policy)
        self.assertIn("only when the user accepts that owner", definitions["ultrawork"].handoff_policy)
        self.assertIn("selected executor/runtime handoff", definitions["ultraprocess"].handoff_policy)
        self.assertTrue(any("source or web evidence" in item for item in definitions["ralplan"].required_inputs))
        self.assertIn("verification commands", definitions["ralplan"].expected_outputs)
        self.assertTrue(any("rejected options" in item for item in definitions["ralplan"].quality_bar))
        # The plan run must surface a TUI todo checklist (`omh_todo`), like the
        # ultrawork engine already does, and run research as an in-plan stage
        # when plan-shaping evidence is missing instead of only consuming a
        # dossier that happens to exist.
        # The todo-init rule carries in `opening_steps`, not `quality_bar`. The
        # quality bar renders under `## Catalog Metadata` at the bottom of the
        # body, where a run reaches it only after it has already begun; a real
        # `ultrawork` run left the HUD checklist empty start to finish with the
        # rule present the whole time. Pin the field it renders from, so moving
        # it back into the bar fails here instead of silently.
        ralplan_steps = definitions["ralplan"].opening_steps
        ralplan_bar = definitions["ralplan"].quality_bar
        self.assertTrue(any("`omh_todo`" in item and "todo init" in item for item in ralplan_steps))
        self.assertFalse(any("todo init" in item for item in ralplan_bar))
        self.assertTrue(
            any("declarations, never execution evidence" in item for item in ralplan_steps)
        )
        self.assertTrue(
            any(
                "run the `ulw-research` workflow as a bounded in-plan stage" in item
                for item in ralplan_bar
            )
        )
        # The owner runs sessions in Korean; the HUD todo checklist is an operator
        # surface and must stay English-labeled even when the conversation runs in
        # another language, so both todo-init instructions carry the English-labels
        # clause -- ultrawork's phase todo and ralplan's plan todo.
        english_labels_clause = "written in English"
        self.assertTrue(any(english_labels_clause in item for item in ralplan_steps))
        ultrawork_steps = definitions["ultrawork"].opening_steps
        ultrawork_bar = definitions["ultrawork"].quality_bar
        self.assertTrue(
            any("`omh_todo`" in item and "todo init" in item for item in ultrawork_steps)
        )
        self.assertFalse(any("todo init" in item for item in ultrawork_bar))
        self.assertTrue(any(english_labels_clause in item for item in ultrawork_steps))
        # The section a model follows to decide it is done must name the todo.
        # Before this, `Completion Checklist` covered lane disjointness, ACK,
        # review, CI and integration and said nothing about whether a plan was
        # ever declared, so a run with an empty checklist still read as complete.
        self.assertTrue(
            any(
                "phase todo was declared" in item
                for item in definitions["ultrawork"].final_checklist
            )
        )
        self.assertTrue(
            any(
                "plan todo was declared" in item
                for item in definitions["ralplan"].final_checklist
            )
        )
        # Same hole, same skill. The quality bar obliges every Hermes-native lane
        # to be routed before dispatch; the checklist covered acceptance criteria,
        # ACK, review and integration but never routing, so a run that dispatched
        # every lane inherit-labeled passed its own completion contract. The
        # reported symptom was both halves at once: no todo declared and no lane
        # routed.
        self.assertTrue(
            any(
                "`omh_delegate_route`" in item
                for item in definitions["ultrawork"].final_checklist
            )
        )
        # The todo rule stays off the shared `planning` harness and off the lighter
        # `plan` skill on purpose: `plan`, `curriculum-design`, and `product-brief`
        # share that harness and should not gain a HUD checklist obligation. Both
        # carriers are checked; a rule that changed section must not slip the guard.
        self.assertFalse(
            any(
                "omh_todo" in item
                for item in definitions["plan"].quality_bar + definitions["plan"].opening_steps
            )
        )
        planning_harness = next(item for item in builtin_harnesses() if item.name == "planning")
        self.assertFalse(any("omh_todo" in item for item in planning_harness.quality_bar))
        self.assertTrue(any("prepared_not_observed" in item for item in definitions["ralplan"].final_checklist))
        self.assertEqual(primary_harness_for_skill("research"), "research")
        self.assertEqual(primary_harness_for_skill("research-brief"), "business-research")
        self.assertEqual(primary_harness_for_skill("research-department"), "research-department")
        self.assertEqual(primary_harness_for_skill("strategy-brief"), "strategy-synthesis")
        self.assertEqual(primary_harness_for_skill("meeting-brief"), "meeting-facilitation")
        self.assertEqual(primary_harness_for_skill("feedback-triage"), "customer-insight-triage")
        self.assertEqual(primary_harness_for_skill("ops-review"), "ops-review")
        self.assertEqual(primary_harness_for_skill("operating-rhythm"), "operating-rhythm")
        self.assertEqual(primary_harness_for_skill("report-package"), "report-package")
        self.assertEqual(primary_harness_for_skill("materials-package"), "materials-package")
        self.assertEqual(primary_harness_for_skill("img-summary"), "img-summary")
        self.assertEqual(primary_harness_for_skill("source-finder"), "source-finder")
        self.assertEqual(primary_harness_for_skill("paper-learning"), "paper-learning")
        self.assertEqual(primary_harness_for_skill("reliability-review"), "reliability-review")
        self.assertEqual(primary_harness_for_skill("idea-to-deploy"), "app-delivery-loop")
        self.assertEqual(primary_harness_for_skill("cto-loop"), "app-delivery-loop")
        self.assertEqual(primary_harness_for_skill("deploy-and-monitor"), "app-delivery-loop")
        self.assertEqual(primary_harness_for_skill("loop"), "goal-loop")
        self.assertEqual(primary_harness_for_skill("best-practice-research"), "research")
        self.assertEqual(primary_harness_for_skill("autoresearch-goal"), "research")
        self.assertIn("deep-interview", retained)
        self.assertIn("research", retained)
        self.assertIn("ultraqa", retained)
        self.assertIn("skill", retained)
        self.assertIn("wiki", retained)
        self.assertTrue(
            {
                "research-brief",
                "research-department",
                "strategy-brief",
                "meeting-brief",
                "feedback-triage",
                "ops-review",
                "operating-rhythm",
                "report-package",
                "materials-package",
                "img-summary",
                "source-finder",
                "paper-learning",
                "reliability-review",
                "idea-to-deploy",
                "cto-loop",
                "deploy-and-monitor",
                "loop",
                "ultraprocess",
            }.issubset(catalog_intent_retained)
        )

    def test_skill_definition_canonicalizes_legacy_role_names(self) -> None:
        cases = {
            "research-lead": "researcher",
            "planning-lead": "planner",
            "retained-cognition": "planner",
            "retained-operator": "operator",
            "retained-knowledge": "memory-keeper",
            "coding-handoff": "handoff-guide",
            "runtime-handoff-guidance": "handoff-guide",
            "codex-handoff-guidance": "handoff-guide",
            "hybrid-measurement": "tracker",
            "review-gate": "reviewer",
            "hybrid-review": "reviewer",
            "hybrid-verification": "reviewer",
        }
        for legacy_role, canonical_role in cases.items():
            with self.subTest(legacy_role=legacy_role):
                definition = SkillDefinition(
                    name=f"fixture-{legacy_role}",
                    description="Fixture skill.",
                    triggers=("fixture",),
                    use_when="Testing legacy role canonicalization.",
                    category="planning" if legacy_role == "retained-cognition" else "operations",
                    hermes_role=legacy_role,
                )
                self.assertEqual(definition.hermes_role, canonical_role)

    def test_workflow_skills_refer_to_harness_discipline(self) -> None:
        skills = {skill.name: skill for skill in builtin_skill_templates()}
        # The retired reference contract still renders the shared discipline
        # even though it no longer installs (#954 stage 5).
        skills["ultragoal"] = workflow_skill("ultragoal")
        skills["ultraprocess"] = workflow_skill("ultraprocess")
        common_rail = next(
            template.content
            for template in builtin_skill_reference_templates()
            if template.relative_path == "references/skill-common-rail.md"
        )

        # Harness discipline moved to the shared rail reference (issue #634); each skill
        # keeps the pointer instead of its own verbatim copy. The rail's own content is
        # gated by test_shared_common_rail_reference_carries_moved_policy below.
        self.assertIn(
            "skill_view(name='omh-routing', file_path='references/skill-common-rail.md')", skills["ultragoal"].content
        )
        self.assertIn("Catalog Metadata", skills["ultragoal"].content)
        self.assertIn("Category: `execution`", skills["ultragoal"].content)
        self.assertIn("Phase: `durable-goals`", skills["ultragoal"].content)
        self.assertIn("Hermes role: `handoff-guide`", skills["ultragoal"].content)
        self.assertIn("Handoff policy:", skills["ultragoal"].content)
        self.assertIn("Runtime Evidence", skills["ultragoal"].content)
        self.assertIn("Workflow Lane", skills["ultragoal"].content)
        self.assertIn("Completion Checklist", skills["ultragoal"].content)
        self.assertIn("Recovery Notes", skills["ultragoal"].content)
        # #954 stage 5: the retired reference contract no longer belongs to a
        # primer lane roster; its rendered reference falls back to the router
        # guidance line.
        self.assertIn("Use `omh_recommend` or the `omh-routing` router", skills["ultragoal"].content)
        self.assertIn("hand back to `omh-routing`", skills["ultragoal"].content)
        self.assertIn("Prepared OMH routing", skills["ultragoal"].content)
        self.assertIn("OMH Context Rail", common_rail)
        self.assertIn("not a standalone executor", common_rail)
        self.assertIn("Hermes-native workflow pack", common_rail)
        self.assertIn("Cross-skill context", common_rail)
        self.assertIn("Every generated OMH workflow skill", common_rail)
        self.assertIn("omh_target_topology/v1", common_rail)
        self.assertIn("active_agent_count", common_rail)
        self.assertIn("Long-running or background executor milestones report observed handles", skills["ultragoal"].content)
        self.assertIn("hermes_coding_harness/v1", skills["ultragoal"].content)
        self.assertIn("builder, verifier, reviewer, docs, and PR lanes", skills["ultragoal"].content)
        self.assertIn("PR head SHA", skills["ultragoal"].content)
        # `ultragoal` is one of the skills the catalog declares no primary
        # harness for, so its body names none. It used to name
        # `coding-handling` because the renderer read the routing fallback,
        # which put a coding-handoff record command into a durable-goal skill
        # (#1690). The rest of the harness discipline this test checks is the
        # part that does not depend on a harness having been chosen.
        self.assertNotIn("Preferred harness for this skill:", skills["ultragoal"].content)
        self.assertNotIn("omh runtime record --skill ultragoal", skills["ultragoal"].content)
        self.assertIn("goal_completion_gate/v1", skills["ultragoal"].content)
        self.assertIn("inspect .omh/goals", skills["ultragoal"].content)
        self.assertIn("Current lane: **Materials and visual summaries**", skills["img-summary"].content)
        self.assertIn("Current lane: **Research and company ops**", skills["research"].content)
        self.assertIn("loop_cycle/v1", skills["loop"].content)
        self.assertIn("permission profile", skills["loop"].content)
        self.assertIn("verification_plan", skills["loop"].content)
        self.assertIn("verification_gap", skills["loop"].content)
        self.assertIn("test as stop signal", skills["loop"].content)
        self.assertIn("queued loop ticks", skills["loop"].content)
        self.assertIn("failure_mode_summary", skills["loop"].content)
        self.assertIn("direct `loop`, `./loop`, `$loop`", skills["loop"].content)
        self.assertIn("interviewer, planner, researcher, builder, reviewer, and loop controller", skills["loop"].content)
        self.assertIn("loop_goal_driver_handoff/v1", skills["loop"].content)
        self.assertIn("loop_goal_driver_observation/v1", skills["loop"].content)
        self.assertIn("loop_phase_transition/v1", skills["loop"].content)
        self.assertIn("goal-driver-observe", skills["loop"].content)
        self.assertIn("same-session contiguous turn evidence", skills["loop"].content)
        self.assertNotIn("ulw-goal-experiment", skills["loop"].content)
        self.assertIn("judge `done` verdict", skills["loop"].content)
        self.assertIn("## Constraint Discipline", skills["loop"].content)
        self.assertIn("loop_constraint_assessment/v1", skills["loop"].content)
        self.assertIn("binding constraint", skills["loop"].content)
        self.assertIn("references/goal-constraint-discipline.md", skills["loop"].content)
        self.assertIn("## Measured Loops", skills["loop"].content)
        self.assertIn("references/measured-loop-discipline.md", skills["loop"].content)
        self.assertIn("the metric chooses whether that attempt is kept", skills["loop"].content)
        self.assertIn("memory/skill/wiki/failure-retrospective/automation", skills["workflow-learning"].content)
        self.assertIn("self-improvement store routing", skills["workflow-learning"].content)
        self.assertIn("project/global promotion", skills["instinct-ledger"].content)
        self.assertIn("instinct_candidate/v1", skills["instinct-ledger"].content)
        workflow_docs = workflow_reference_markdown()
        self.assertIn("self_improvement_store_routing/v1", workflow_docs)
        self.assertIn("self_improvement_store_route_record/v1", workflow_docs)
        self.assertIn("store_destination_reviewed", workflow_docs)
        self.assertIn("review_self_improvement_store_route", workflow_docs)
        self.assertIn("change_store_route_destination", workflow_docs)
        self.assertIn("When Hermes owns coding, use `hermes_coding_harness/v1` docs lane state", workflow_docs)
        self.assertIn("single-cycle-plan-to-pr", skills["ultraprocess"].content)
        self.assertIn("Do not continue into a repeated feedback loop", skills["ultraprocess"].content)
        self.assertIn("code-review gate", skills["ultraprocess"].content)
        self.assertIn("docs-specialist", skills["ultraprocess"].content)
        self.assertIn("one delivery cycle", skills["ultraprocess"].content)
        self.assertIn("lane owner, next action, and missing evidence", skills["ultraprocess"].content)
        self.assertIn("PR readiness", skills["ultraprocess"].content)
        full_contracts = {
            template.skill_name: template.content
            for template in builtin_skill_reference_templates()
            if template.relative_path == "references/full-contract.md"
        }
        self.assertIn("Findings come first", skills["code-review"].content + "\n" + full_contracts.get("code-review", ""))
        self.assertIn("independent review evidence", skills["code-review"].content + "\n" + full_contracts.get("code-review", ""))
        self.assertIn("hermes_coding_harness/v1", skills["code-review"].content + "\n" + full_contracts.get("code-review", ""))
        self.assertIn("non-disjoint", skills["ultrawork"].content)
        self.assertIn("Worker ACK", skills["ultrawork"].content)
        self.assertIn("hermes_coding_harness/v1", skills["ultrawork"].content)
        self.assertIn("## Tests-First Delivery", skills["ultrawork"].content)
        self.assertIn("no implementation line before a failing test", skills["ultrawork"].content.lower())
        self.assertIn("references/tdd-red-green.md", skills["ultrawork"].content)
        self.assertIn("prepared_not_observed", skills["ultrawork"].content)
        tdd_reference = {
            (template.skill_name, template.relative_path): template.content
            for template in builtin_skill_reference_templates()
        }[("ultrawork", "references/tdd-red-green.md")]
        self.assertIn("Output that was not pasted did not happen.", tdd_reference)
        self.assertIn("a non-zero (red) run precedes a zero (green) run", tdd_reference)
        self.assertIn("fix the code, not the test", tdd_reference)
        self.assertIn("No upstream text is reproduced.", tdd_reference)
        self.assertIn("Blocking issues and warnings", skills["doctor"].content)
        self.assertIn("plugin register smoke", skills["doctor"].content)

        for name, skill in skills.items():
            if name == "oh-my-hermes":
                continue
            with self.subTest(skill=name):
                self.assertIn("Workflow Lane", skill.content)
                self.assertIn("Shared product, routing, compatibility, and evidence rules", skill.content)
                self.assertIn("Prepared OMH routing", skill.content)
                self.assertIn("Completion Checklist", skill.content)
                self.assertIn("Recovery Notes", skill.content)

    def test_structural_code_search_reference_and_pointers(self) -> None:
        skills = {skill.name: skill for skill in builtin_skill_templates()}
        reference = next(
            template
            for template in builtin_skill_reference_templates()
            if template.relative_path == "references/structural-code-search.md"
        )
        self.assertEqual(reference.skill_name, "oh-my-hermes")
        # Progressive-disclosure budget: the playbook must stay a compact,
        # on-demand load, well under the generic 24,500 per-reference ceiling.
        self.assertLess(len(reference.content.encode("utf-8")), 6_000)
        self.assertIn("measured against ast-grep 0.45.1", reference.content)
        self.assertIn("grep/ripgrep exactly as today", reference.content)
        self.assertIn("--files-with-matches", reference.content)
        self.assertIn("$$$BODY", reference.content)

        # Both router pointer lines are always loaded.
        router = skills["oh-my-hermes"]
        self.assertIn(
            "- `references/structural-code-search.md` for ast-grep structural code search patterns and the grep fallback.",
            router.content,
        )
        self.assertIn(
            "- If the search target is a syntactic shape rather than a string, load `references/structural-code-search.md`.",
            router.content,
        )

        # The two code-exploration skills carry the dedicated pointer section;
        # a named third skill proves the splice is targeted, not universal.
        for name in ("codebase-onboarding", "codegraph-refresh"):
            with self.subTest(skill=name):
                self.assertIn("## Structural Code Search", skills[name].content)
                self.assertIn(
                    "skill_view(name='omh-routing', file_path='references/structural-code-search.md')",
                    skills[name].content,
                )
        ultragoal = workflow_skill("ultragoal")
        self.assertNotIn("## Structural Code Search", ultragoal.content)
        self.assertNotIn("references/structural-code-search.md", ultragoal.content)

    def test_project_bootstrap_reference_and_pointer(self) -> None:
        skills = {skill.name: skill for skill in builtin_skill_templates()}
        idea_to_deploy = skills["idea-to-deploy"]

        # The always-loaded quality bar names the trigger condition and the
        # explicit throwaway-work skip, and points at the on-demand reference.
        self.assertIn("references/project-bootstrap.md", idea_to_deploy.content)
        self.assertIn("fresh, empty, or newly", idea_to_deploy.content)
        self.assertIn("explicitly skip it for throwaway or scratch work", idea_to_deploy.content)
        self.assertIn("bootstrap the project", idea_to_deploy.content)
        self.assertIn("scaffold a new project", idea_to_deploy.content)
        self.assertIn("set up a new repo", idea_to_deploy.content)
        # The bare noun "project scaffolding" was removed after review: it
        # occurs naturally inside questions about existing repos and must not
        # dispatch the delivery loop (see the two negative controls).
        self.assertNotIn("`project scaffolding`", idea_to_deploy.content)

        reference = {
            (template.skill_name, template.relative_path): template.content
            for template in builtin_skill_reference_templates()
        }[("idea-to-deploy", "references/project-bootstrap.md")]

        # The six-step order, each with a named verify line.
        for step_heading in (
            "Git and .gitignore",
            "LICENSE",
            "README.md",
            "Agent context file",
            "CI skeleton",
            "docs/ seed",
        ):
            with self.subTest(step=step_heading):
                self.assertIn(step_heading, reference)
        self.assertEqual(reference.count("Verify:"), 6)

        # Named drift classes and cross-cutting bars from the design brief.
        self.assertIn("license-declared-but-no-file is a named drift class", reference)
        self.assertIn("README/CI/context-file divergence is a named failure class", reference)
        self.assertIn("roughly 150 lines", reference)
        self.assertIn("Cache-stable: zero volatile bytes", reference)
        self.assertIn("prepared_not_observed", reference)
        self.assertIn("## When to skip", reference)

        # Origin discipline: generic public standards only, no upstream repo
        # or individual named as a source.
        self.assertIn("## Attribution", reference)
        self.assertIn("agents.md", reference)
        self.assertIn("SPDX", reference)
        self.assertIn("No text is reproduced from either source", reference)
        self.assertNotIn("github.com", reference.lower())
        self.assertNotIn("mattpocock", reference.lower())
        self.assertNotIn("karpathy", reference.lower())

    def test_installable_skills_expose_completion_and_recovery_guidance(self) -> None:
        for definition in installable_skill_definitions():
            with self.subTest(skill=definition.name):
                self.assertGreaterEqual(len(definition.final_checklist), 2)
                self.assertGreaterEqual(len(definition.recovery_notes), 2)
                self.assertTrue(all(item.strip() for item in definition.final_checklist))
                self.assertTrue(all(item.strip() for item in definition.recovery_notes))

    def test_default_completion_and_recovery_guidance_varies_by_lane(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        completion_sets = {tuple(definition.final_checklist) for definition in definitions.values()}
        recovery_sets = {tuple(definition.recovery_notes) for definition in definitions.values()}

        self.assertGreaterEqual(len(completion_sets), 10)
        self.assertGreaterEqual(len(recovery_sets), 10)
        self.assertIn("source boundaries", " ".join(definitions["research"].final_checklist))
        self.assertIn("agenda", " ".join(definitions["meeting-brief"].final_checklist).lower())
        self.assertIn("selected coding or runtime owner", " ".join(definitions["ralph"].final_checklist))
        # `skill`, `cancel` and `agent-ops-review` state their own checklists now, and no shipped
        # skill takes the operator lane's default any more, so the default is read directly: a new
        # operator skill without its own list still starts from it.
        self.assertIn("managed path", " ".join(_default_final_checklist("new-operator", "operator", "", "")))
        self.assertIn("ladder row", " ".join(definitions["agent-ops-review"].final_checklist))

    def test_coding_handoff_skills_include_executor_readiness_fallback(self) -> None:
        templates = {template.name: template.content for template in builtin_skill_templates()}
        handoff_names = {
            definition.name
            for definition in installable_skill_definitions()
            if definition.hermes_role in {"handoff-guide", "runtime-handoff-guidance"}
            or definition.quality_tier == "handoff-gated"
        }

        self.assertTrue({"ultrawork", "ai-slop-cleaner"} <= handoff_names)
        for name in handoff_names:
            with self.subTest(skill=name):
                content = templates[name]
                self.assertIn("Executor readiness:", content)
                self.assertIn("executor_readiness/v1", content)
                self.assertIn("retry only after that state changes", content)
                self.assertIn("not dispatch, implementation, verification, review, CI, merge-readiness, or merge evidence", content)

    def test_harnesses_define_runtime_evidence_contract(self) -> None:
        for harness in builtin_harnesses():
            self.assertGreaterEqual(len(harness.artifact_events), 1)
            self.assertEqual(harness.privacy_default, "metadata_only")
            self.assertIn("Record", harness.delegation_expectation)
            self.assertTrue(harness.quality_tier)
            self.assertGreaterEqual(len(harness.quality_bar), 1)
            self.assertGreaterEqual(len(harness.evidence_ladder), 3)
            self.assertGreaterEqual(len(harness.wrapper_actions), 1)
            self.assertGreaterEqual(len(harness.overclaim_guards), 1)

    def test_workflow_reference_payload_exposes_quality_contracts(self) -> None:
        payload = workflow_reference_payload()

        self.assertEqual(payload["schema_version"], "workflow_catalog/v1")
        skills = {skill["name"]: skill for skill in payload["skills"]}
        harnesses = {harness["name"]: harness for harness in payload["harnesses"]}

        self.assertEqual(skills["oh-my-hermes"]["quality_tier"], "routing-gated")
        self.assertIn("Keep users command-agnostic", " ".join(skills["oh-my-hermes"]["quality_bar"]))
        self.assertIn("direct workflow selection", " ".join(skills["oh-my-hermes"]["quality_bar"]))
        self.assertIn("why_this_exists", skills["oh-my-hermes"])
        self.assertIn("do_not_use_when", skills["oh-my-hermes"])
        self.assertIn("good_example", skills["oh-my-hermes"])
        self.assertIn("bad_example", skills["oh-my-hermes"])
        self.assertIn("final_checklist", skills["oh-my-hermes"])
        self.assertIn("recovery_notes", skills["oh-my-hermes"])
        self.assertGreaterEqual(len(skills["oh-my-hermes"]["final_checklist"]), 2)
        self.assertGreaterEqual(len(skills["oh-my-hermes"]["recovery_notes"]), 2)
        self.assertIn("routing conservative", skills["oh-my-hermes"]["why_this_exists"])
        self.assertIn("Use OMH request-to-handoff", skills["oh-my-hermes"]["good_example"]["prompt"])
        loop_final = " ".join(skills["loop"]["final_checklist"])
        ultragoal_recovery = " ".join(skills["ultragoal"]["recovery_notes"])
        self.assertIn("loop_status_card/v1", loop_final)
        self.assertIn("verification_plan", loop_final)
        self.assertIn("queued loop ticks", loop_final)
        self.assertIn("inspect .omh/goals", ultragoal_recovery)
        self.assertIn("prepared_not_observed", ultragoal_recovery)
        for name, (exposure, installable) in FEATURE_SURFACE_EXPOSURES.items():
            self.assertIn(name, skills)
            self.assertEqual(skills[name]["exposure"], exposure)
            self.assertEqual(skills[name]["surface_exposure"], exposure)
            self.assertEqual(skills[name]["install_visibility"], installable)
            self.assertIn("preferred_usage", skills[name])
        self.assertEqual(harnesses["coding-handling"]["quality_tier"], "handoff-gated")
        self.assertIn("coding_delegation_prepared", harnesses["coding-handling"]["evidence_ladder"])
        self.assertIn("send_to_codex", harnesses["coding-handling"]["wrapper_actions"])
        self.assertEqual(harnesses["app-delivery-loop"]["quality_tier"], "delivery-gated")
        self.assertIn("deploy_monitor_observed_when_available", harnesses["app-delivery-loop"]["evidence_ladder"])
        self.assertIn("record_monitor_signal", harnesses["app-delivery-loop"]["wrapper_actions"])
        self.assertEqual(harnesses["goal-loop"]["quality_tier"], "loop-gated")
        self.assertIn("feedback_gate_evaluated", harnesses["goal-loop"]["evidence_ladder"])
        self.assertIn("verification_plan_attached", harnesses["goal-loop"]["evidence_ladder"])
        self.assertIn("run_loop_once", harnesses["goal-loop"]["wrapper_actions"])
        self.assertIn("choose_permission_profile", harnesses["goal-loop"]["wrapper_actions"])
        self.assertIn("prepared", " ".join(harnesses["coding-handling"]["overclaim_guards"]).lower())
        quality = harnesses["coding-handling"]["harness_quality"]
        self.assertEqual(quality, harness_quality_contract("coding-handling"))
        self.assertEqual(quality["schema_version"], "harness_quality/v1")
        self.assertEqual(validate_harness_quality(quality), [])

        for harness in payload["harnesses"]:
            self.assertIn("harness_quality", harness)
            self.assertEqual(validate_harness_quality(harness["harness_quality"]), [])

    def test_unknown_harness_quality_contract_is_safe_to_render(self) -> None:
        contract = harness_quality_contract("not-installed-harness")

        self.assertEqual(contract["schema_version"], "harness_quality/v1")
        self.assertEqual(contract["quality_tier"], "unknown")
        self.assertIn("operator_review_required", contract["evidence_ladder"])
        self.assertEqual(contract["wrapper_actions"], ["show_status"])
        self.assertIn("do not infer runtime capability", contract["overclaim_guards"][0].lower())

    def test_generated_workflow_reference_matches_catalog(self) -> None:
        reference = Path("docs/WORKFLOWS.md").read_text(encoding="utf-8")

        self.assertEqual(reference, workflow_reference_markdown())
        self.assertIn("This file is generated from `src/skills/catalog.py`", reference)
        self.assertIn("omh_target_topology/v1", reference)
        self.assertIn("Exposure is the install contract", reference)
        self.assertIn("router-only, harness-only, and agent-context surfaces stay routable references", reference)
        self.assertIn("## CLI Reference Surfaces", reference)
        self.assertIn("### dynamic-workflow", reference)
        self.assertIn("- Exposure: `cli_reference`", reference)
        self.assertIn("- Install visibility: `false`", reference)
        self.assertIn("`dynamic_coding_workflow/v1` metadata-only contract", reference)
        for definition in builtin_definitions():
            exposure = skill_exposure_payload(definition.name)
            self.assertIn(f"### {definition.name}", reference)
            if exposure["lifecycle_stage"] == "retired":
                # Retired engines keep a section marker but render only the
                # migration stub: presenting their triggers and examples as
                # invocable is what misled repo-readers and prompt-based
                # installers (owner report, 2026-08-20).
                self.assertIn("- Lifecycle stage: `retired`", reference)
                self.assertNotIn(f"- Why this exists: {definition.why_this_exists}", reference)
                self.assertNotIn(f"  - Prompt: {definition.good_example.prompt}", reference)
                continue
            self.assertIn(f"- Category: `{definition.category}`", reference)
            self.assertIn(f"- Phase: `{definition.phase}`", reference)
            self.assertIn(f"- Hermes role: `{definition.hermes_role}`", reference)
            self.assertIn(f"- Quality tier: `{definition.quality_tier}`", reference)
            self.assertIn(f"- Exposure: `{exposure['exposure']}`", reference)
            self.assertIn(f"- Install visibility: `{str(exposure['install_visibility']).lower()}`", reference)
            self.assertIn(f"- Preferred usage: {exposure['preferred_usage']}", reference)
            self.assertIn(f"- Handoff policy: {definition.handoff_policy}", reference)
            self.assertIn(f"- Why this exists: {definition.why_this_exists}", reference)
            self.assertIn("- Do not use when:", reference)
            self.assertIn("- Good example:", reference)
            self.assertIn("- Bad example:", reference)
            self.assertIn(f"  - Prompt: {definition.good_example.prompt}", reference)
            self.assertIn(f"  - Prompt: {definition.bad_example.prompt}", reference)
        for harness in builtin_harnesses():
            self.assertIn(f"### {harness.name}", reference)
            self.assertIn(f"- Quality tier: `{harness.quality_tier}`", reference)
            for event in harness.artifact_events:
                self.assertIn(f"`{event}`", reference)
            for step in harness.evidence_ladder:
                self.assertIn(f"`{step}`", reference)
        self.assertIn("coding_delegation_recorded", reference)
        self.assertIn("Evidence ladder", reference)
        self.assertIn("Overclaim guards", reference)

    def test_skill_source_registry_pins_codebase_uml_review_to_the_teavm_commit(self) -> None:
        # The upstream tracker diffs `reviewed_ref` against plantuml/plantuml
        # HEAD, so this row is the machine record of the 2026-09-04 review
        # through the TeaVM smetana commit (issue #1251).
        row = next(
            line
            for line in Path("docs/SKILL-SOURCES.md").read_text(encoding="utf-8").splitlines()
            if line.startswith("| `codebase-uml`")
        )

        self.assertIn("b2392e6230a1782e477a45d250b7cb9a569f95da", row)
        self.assertIn("2026-09-04", row)

    def test_skill_source_registry_records_the_browser_teavm_exclusion(self) -> None:
        # Browser/TeaVM rendering is out of scope for `codebase-uml`; the two
        # upstream commit hashes and the `maxSvgSize` token are the machine
        # record that stops the browser path being re-proposed without new
        # evidence (issue #1251).
        registry = Path("docs/SKILL-SOURCES.md").read_text(encoding="utf-8")

        self.assertIn("736e6cc", registry)
        self.assertIn("b2392e6", registry)
        self.assertIn("maxSvgSize", registry)

    def test_codebase_uml_skill_declares_java_only_render_surface(self) -> None:
        # The render surface is the local Java CLI or `PLANTUML_JAR`
        # invocation only (issue #1251): the excluded runtime is named in the
        # safety rules, and the browser-only size-limit option never leaks
        # into the generated skill body.
        definitions = {definition.name: definition for definition in builtin_definitions()}

        self.assertIn("TeaVM", " ".join(definitions["codebase-uml"].safety_rules))

        skill = Path("skills/omh-codebase-uml/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("TeaVM", skill)
        self.assertNotIn("maxSvgSize", skill)

    def test_generated_public_content_avoids_legacy_product_branding(self) -> None:
        forbidden = ("oh-my-" + "co" + "dex",)
        combined = "\n".join(skill.content for skill in builtin_skill_templates()).lower()

        for term in forbidden:
            self.assertNotIn(term, combined)

    def test_public_project_files_avoid_legacy_product_branding(self) -> None:
        forbidden = ("oh-my-" + "co" + "dex",)
        paths = [
            Path("README.md"),
            Path("pyproject.toml"),
            Path(".gitignore"),
            Path("CONTRIBUTING.md"),
            Path("CHANGELOG.md"),
            Path("CODE_OF_CONDUCT.md"),
            Path("SECURITY.md"),
            Path("SUPPORT.md"),
            Path("install.sh"),
            *Path("src").rglob("*.py"),
            *Path("tests").rglob("*.py"),
            *Path("docs").rglob("*.md"),
            *Path("skills").rglob("*"),
            *Path("examples").rglob("*"),
            *Path("site").rglob("*"),
            *Path(".github").rglob("*.md"),
            *Path(".github").rglob("*.yml"),
        ]

        for path in paths:
            if path.is_dir():
                continue
            if path.suffix in {".png", ".jpg", ".jpeg", ".webp", ".ico", ".pyc", ".gif", ".mp4", ".webm", ".woff2"}:
                continue
            text = path.read_text(encoding="utf-8").lower()
            for term in forbidden:
                self.assertNotIn(term, text, f"{term!r} leaked in {path}")

    def test_first_release_trust_surfaces_are_present(self) -> None:
        required_paths = [
            Path("README.md"),
            Path("AGENTS.md"),
            Path("INSTALL_FOR_AGENTS.md"),
            Path("docs/README.md"),
            Path("docs/DIRECTION.md"),
            Path("docs/HARNESS_QUALITY.md"),
            Path("docs/HERMES_AGENT_INTEGRATION_RUNBOOK.md"),
            Path("docs/INSTALLATION.md"),
            Path("docs/ROLES.md"),
            Path("docs/APPLICATION_CASES.md"),
            Path("docs/PLAYBOOKS.md"),
            Path("roles/guide.md"),
            Path("roles/researcher.md"),
            Path("roles/planner.md"),
            Path("roles/operator.md"),
            Path("roles/memory-keeper.md"),
            Path("roles/handoff-guide.md"),
            Path("roles/builder.md"),
            Path("roles/tracker.md"),
            Path("roles/reviewer.md"),
            Path("docs/RELEASE.md"),
            Path("install.sh"),
            Path("CONTRIBUTING.md"),
            Path("CHANGELOG.md"),
            Path("CODE_OF_CONDUCT.md"),
            Path("SECURITY.md"),
            Path("SUPPORT.md"),
            Path("LICENSE"),
            Path(".github/workflows/ci.yml"),
            Path(".github/workflows/pages.yml"),
            Path(".github/dependabot.yml"),
            Path(".github/pull_request_template.md"),
            Path(".github/ISSUE_TEMPLATE/bug_report.yml"),
            Path(".github/ISSUE_TEMPLATE/feature_request.yml"),
            Path(".github/ISSUE_TEMPLATE/config.yml"),
            Path("site/index.html"),
            Path("site/docs/index.html"),
            Path("site/docs/loop/index.html"),
            Path("site/docs/image-gen/index.html"),
            Path("site/docs/hermes-agent-architecture/index.html"),
            Path("site/docs/intent-to-plan/index.html"),
            Path("site/docs/product-ops/index.html"),
            Path("site/docs/executor-handoff/index.html"),
            Path("site/styles.css"),
            Path("site/assets/omh-readme-hero.png"),
            Path("site/assets/omh-img-summary-card.png"),
        ]

        for path in required_paths:
            self.assertTrue(path.exists(), f"{path} should be present")

        readme = Path("README.md").read_text(encoding="utf-8")
        agent_contract = Path("AGENTS.md").read_text(encoding="utf-8")
        localized_readmes = {
            "ko": Path("README.ko.md").read_text(encoding="utf-8"),
            "ja": Path("README.ja.md").read_text(encoding="utf-8"),
            "zh": Path("README.zh.md").read_text(encoding="utf-8"),
        }
        docs_readme = Path("docs/README.md").read_text(encoding="utf-8")
        direction = Path("docs/DIRECTION.md").read_text(encoding="utf-8")
        install_for_agents = Path("INSTALL_FOR_AGENTS.md").read_text(encoding="utf-8")
        installation = Path("docs/INSTALLATION.md").read_text(encoding="utf-8")
        memory = Path("docs/MEMORY.md").read_text(encoding="utf-8")
        ci = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
        pages = Path(".github/workflows/pages.yml").read_text(encoding="utf-8")
        release = Path("docs/RELEASE.md").read_text(encoding="utf-8")
        pr_template = Path(".github/pull_request_template.md").read_text(encoding="utf-8")
        harness_quality = Path("docs/HARNESS_QUALITY.md").read_text(encoding="utf-8")
        runbook = Path("docs/HERMES_AGENT_INTEGRATION_RUNBOOK.md").read_text(encoding="utf-8")
        install_sh = Path("install.sh").read_text(encoding="utf-8")
        roles_doc = Path("docs/ROLES.md").read_text(encoding="utf-8")
        site = Path("site/index.html").read_text(encoding="utf-8")
        site_docs = Path("site/docs/index.html").read_text(encoding="utf-8")
        site_loop = Path("site/docs/loop/index.html").read_text(encoding="utf-8")
        site_image_gen = Path("site/docs/image-gen/index.html").read_text(encoding="utf-8")
        site_architecture_post = Path("site/docs/hermes-agent-architecture/index.html").read_text(encoding="utf-8")
        site_intent = Path("site/docs/intent-to-plan/index.html").read_text(encoding="utf-8")
        site_product_ops = Path("site/docs/product-ops/index.html").read_text(encoding="utf-8")
        site_handoff = Path("site/docs/executor-handoff/index.html").read_text(encoding="utf-8")
        site_css = Path("site/styles.css").read_text(encoding="utf-8")
        profile_map = Path("assets/omh-profile-interaction-map.svg").read_text(encoding="utf-8")

        self.assertIn("Hermes skill tap path", readme)
        self.assertIn("hermes skills tap add rlaope/oh-my-hermes", readme)
        self.assertIn("hermes skills install rlaope/oh-my-hermes/skills/omh-routing --yes", readme)
        self.assertIn("hermes skills tap add rlaope/oh-my-hermes", installation)
        self.assertIn("hermes skills install rlaope/oh-my-hermes/skills/omh-routing --yes", installation)
        self.assertIn("curl -fsSL https://omher.app/install | sh", readme)
        self.assertIn("https://omher.app/", readme)
        self.assertIn("[Documentation](docs/README.md)", readme)
        self.assertIn("[Installation](docs/INSTALLATION.md)", readme)
        self.assertIn("[Agent Install](INSTALL_FOR_AGENTS.md)", readme)
        self.assertIn("[Roles](docs/ROLES.md)", readme)
        self.assertIn("[Application cases](docs/APPLICATION_CASES.md)", readme)
        self.assertIn("[GitHub Pages site](site/index.html)", readme)
        # The lean README (owner-directed, #2269) opens with a three-line
        # intro; the trust claim it must keep is that OMH never patches or
        # replaces Hermes.
        self.assertIn("**oh-my-hermes** is an operating layer for [Hermes Agent]", readme)
        self.assertIn("never patches or replaces Hermes", readme)
        self.assertIn("| Intelligence | What OMH adds |", readme)
        # Renamed from "Model-aware routing" when the highlights table was
        # refreshed to name the shipped capability: per-dispatch mixture
        # routing with chain fallback.
        self.assertIn("**Mixture-of-models routing**", readme)
        self.assertNotIn("## Built For Real Work", readme)
        for localized_readme in localized_readmes.values():
            # A localized README stays a trimmed landing page, never a full
            # translation of every English section. The budget grew from 240
            # when the four-surface demo table (22 lines) was added above the
            # h1 in every language, from 260 when the Ultra-Skills section
            # (h2 + badge + 12-row table, ~27 lines) landed in every language,
            # and from 290 when the terminal screenshots table and the
            # English-named feature callouts (owner-directed localized
            # parity) landed in every language, and from 320 when the
            # model-chains file example (cat of the seeded file plus an
            # edited-category block, ~26 lines, owner-directed) landed in
            # every language, and from 340 when the Be with us table with the
            # Discord community invite (~29 lines, owner-directed) landed in
            # every language, and from 370 when the five-item "What you get"
            # showcase (h2 + seven h3 blocks with a card each, ~65 lines,
            # owner-directed) landed in every language, and from 450 when the
            # Quick Start took the English shape (script installers, setup,
            # doctor, then an "other installation paths" toggle, ~45 lines,
            # owner-directed) in every language, and from 494 when a separate
            # model-setup routing block was added to each localized Quick
            # Start, and from 495 when the capable / simple-work / deep-work
            # rows (3 lines) joined the model-chain table in every language,
            # and from 500 when the /omh-model capture (a centred figure under
            # the recommended-models heading, 4 lines, owner-directed) landed
            # in every language; it still sits below README.md's length.
            # 540 -> 560 after #1600 brought README.ja.md and README.ko.md
            # across the same six catch-ups README.zh.md took in #1595/#1596
            # (twelve categories, interface lead-in, category-maestro dial,
            # provider auto-detection, product A/B section, full docs list).
            # The three localized files are in step again; the ceiling is only
            # a sanity bound against README.md's length (~660), not a parity
            # proxy — structural sync is asserted separately below.
            # 560 -> 610 when the Ultra-Skills usage examples (a recommended
            # set of ulw prompts, two TUI captures, and the ulw-maestro
            # illustration, ~48 lines, owner-directed) landed in every
            # language; README.md grew by the same block (~710).
            self.assertLess(len(localized_readme.splitlines()), 610)
            # The trust surface is the evidence table, not the wire token that
            # used to stand in for it. Pinning the token meant a README could
            # satisfy this by naming a value no reader could decode; pinning
            # the two rows means it has to state the distinction that matters —
            # an executor reporting itself done is not a checked result.
            self.assertIn("`Plan · not run`", localized_readme)
            self.assertIn("`Code · reported done`", localized_readme)
            self.assertIn("omh setup", localized_readme)
            self.assertIn("```sh\nomh update\n```", localized_readme)
            self.assertIn("```sh\nomh doctor\n```", localized_readme)
            # The contributors avatar wall closes every README so external
            # contributions are visible on all four landing pages.
            self.assertIn("contrib.rocks/image?repo=rlaope/oh-my-hermes", localized_readme)
            self.assertNotIn(
                "```sh\nomh update\nomh doctor\n```",
                localized_readme,
            )
            for image in (
                "artengine-friren-profile-card.png",
                "omh-core-workflows.png",
                "omh-skill-magic-promo.png",
            ):
                self.assertNotIn(image, localized_readme)
            # hermes-omh-terminal-orchestration.png (2026-08-25) and
            # friren-agent-omh-callout.png (2026-09-05) were retired from every
            # README by owner decision; neither may come back through a
            # localization sync.
            self.assertNotIn("hermes-omh-terminal-orchestration.png", localized_readme)
            self.assertNotIn("friren-agent-omh-callout.png", localized_readme)
        self.assertIn("## Command Audience", agent_contract)
        self.assertIn("day-to-day OMH workflow", agent_contract)
        for command in ("`omh setup`", "`omh update`", "`omh doctor`"):
            self.assertIn(command, agent_contract)
        self.assertIn("## Command Audience", direction)
        self.assertIn("OMH is chat-first for people and command-addressable for agents", direction)
        self.assertIn("## Who Runs What", docs_readme)
        self.assertIn("People normally talk to Hermes and use only two OMH maintenance commands", docs_readme)
        self.assertIn("## Command Audience", installation)
        self.assertIn("The human-default commands are `omh setup`, `omh update`, and `omh doctor`", installation)
        self.assertIn("## V2 Model", memory)
        self.assertIn("## Admission: Remember, Refuse, or Defer", memory)
        self.assertIn("## Legacy Migration and Reactivation", memory)
        self.assertIn("## Batch Context Updates", memory)
        self.assertIn("Agent/operator only", memory)
        # Same reason as the localized assertion above: the English README
        # earns trust by stating the distinction, not by printing the token.
        self.assertIn("`Plan · not run`", readme)
        self.assertIn("`Code · reported done`", readme)
        self.assertIn("assets/omh-logo.png", readme)
        self.assertNotIn("assets/friren-agent-omh-callout.png", readme)
        self.assertIn("contrib.rocks/image?repo=rlaope/oh-my-hermes", readme)
        self.assertNotIn("assets/artengine-friren-profile-card.png", readme)
        self.assertNotIn("assets/omh-core-workflows.png", readme)
        self.assertNotIn("assets/omh-skill-magic-promo.png", readme)
        self.assertIn("img.shields.io/github/v/release/rlaope/oh-my-hermes", readme)
        self.assertNotIn("### Img Summary Skill", readme)
        self.assertNotIn("assets/omh-img-summary-card.png", readme)
        self.assertNotIn("## Organization Patterns", readme)
        self.assertNotIn("assets/omh-profile-interaction-map.svg", readme)
        self.assertIn("../assets/omh-profile-interaction-map.svg", roles_doc)
        self.assertIn("OMH request-to-handoff interaction map", profile_map)
        self.assertIn("Plain request", profile_map)
        self.assertIn("Hermes Agent", profile_map)
        self.assertIn("OMH workflow layer", profile_map)
        self.assertIn("Prepared handoff", profile_map)
        self.assertIn("Observed evidence", profile_map)
        self.assertIn("Public claim rule", profile_map)
        self.assertIn("optional Hermes agent/profile packs", installation)
        self.assertIn("omh profile list", installation)
        self.assertIn("omh profile inspect cto-loop", installation)
        self.assertIn("omh setup --profile-pack cto-loop", installation)
        self.assertIn("CTO, PM, Dev, QA, Security, and Ops", installation)
        self.assertIn("not installed by default", installation)
        self.assertIn("OMH_CHANNEL=stable OMH_VERSION=<version>", installation)
        self.assertIn("v<version>", installation)
        self.assertIn("installs generated managed skills", installation)
        update_section = installation.split("## Update", 1)[1].split("\n## ", 1)[0]
        self.assertIn("```sh\nomh update\nomh doctor\n```", update_section)
        self.assertIn("Most users should run only `omh update`.", update_section)
        self.assertLess(update_section.index("omh update\nomh doctor"), update_section.index("Advanced operators"))
        self.assertNotIn("omh update --channel preview", update_section)
        self.assertIn("omh setup", readme)
        self.assertNotIn("## Why OMH", readme)
        # The lean README (owner-directed, #2269) shows a two-line quick
        # install under "## Install" and keeps every other install step in the
        # "Install options" toggle; together they are the install surface.
        self.assertLess(readme.index("## Install"), readme.index("## What you get"))
        quick_start = readme.split("## Install", 1)[1].split("## What you get", 1)[0]
        self.assertIn(
            "```sh\ncurl -fsSL https://omher.app/install | sh\nomh setup\n```",
            quick_start,
        )
        install_options = readme.split("<summary><b>Install options</b></summary>", 1)[1].split("</details>", 1)[0]
        # `omh doctor` belongs in its own block, never bundled into the install
        # step: model setup guidance follows in a separate shell block.
        self.assertIn("```sh\nomh update\n```", install_options)
        self.assertIn("```sh\nomh doctor\n```", install_options)
        self.assertNotIn("omh doctor", quick_start)
        self.assertNotIn("```sh\nomh setup\nomh doctor\n```", readme)
        self.assertIn(
            "https://raw.githubusercontent.com/rlaope/oh-my-hermes/"
            "{resolved-commit-sha}/INSTALL_FOR_AGENTS.md",
            install_options,
        )
        self.assertIn("hermes skills tap add", install_options)
        self.assertNotIn("That is the normal path", quick_start)
        self.assertNotIn("name the responsible role", quick_start)
        self.assertNotIn("omh_interact", quick_start)
        self.assertNotIn("## Backend / Operator Surface", readme)
        self.assertNotIn("## Wrapper Backend Flow", readme)
        self.assertNotIn("## What Gets Recorded", readme)
        self.assertNotIn("omh docs workflows --json", readme)
        self.assertNotIn("Useful local and wrapper-debug commands", readme)
        self.assertIn("Install Path A: Hermes-Native Skill Tap", installation)
        self.assertIn("Agent Install Protocol", installation)
        self.assertIn("hermes_native_setup/v2", installation)
        self.assertNotIn("OMH_WITH_PLUGIN=1", installation)
        self.assertIn("omh setup --profile-pack cto-loop --profile-pack startup-delivery", installation)
        self.assertIn("omh setup --default-executor claude-code", installation)
        self.assertIn("OMH_RUN_SETUP=1 OMH_SETUP_ARGS=\"--dry-run\"", installation)
        self.assertIn("The installer also prints the installed `omh` command path", installation)
        self.assertIn("isolated OMH virtual environment", installation)
        self.assertIn("add the printed directory to", installation)
        self.assertIn("Use OMH request-to-handoff for: I want to safely add a feature to this repo.", installation)
        # Bot profiles are independent Hermes homes; the docs must carry the
        # auto-sync behavior, the per-profile opt-out command, and the agent
        # verification step so bot chats are never silently skill-less again.
        self.assertIn("## Bot Profiles", installation)
        self.assertIn(
            "omh --hermes-home ~/.hermes/profiles/<name> uninstall --registration-only",
            installation,
        )
        self.assertIn("hermes -p <name> skills list", install_for_agents)
        self.assertIn("Bot profiles are synced automatically", install_for_agents)
        self.assertIn("First-value packs are the stronger first-use paths once setup is done", installation)
        self.assertIn("Frontend Rescue", installation)
        self.assertIn("Failure-to-Fix", installation)
        self.assertIn("Toolbelt Readiness", installation)
        self.assertIn("They do not", installation)
        self.assertIn("execution, visual QA, CI, deployment", installation)
        self.assertIn("omh chat native-command --source discord", installation)
        self.assertIn("omh_command_fallback_card/v1", installation)
        self.assertIn("chat_response.state.command_preview.suggestions", installation)
        self.assertIn("Open omh", installation)
        self.assertIn("`./omh`, `/omh`, `./skills`, or `/skills`", installation)
        self.assertIn("chat_response.state.skill_picker.options", installation)
        self.assertIn("chat_response.state.workflow_explanation", installation)
        self.assertIn("why/next/not-evidence card", installation)
        self.assertIn("Do not ask the", installation)
        self.assertIn("approve `omh list`", installation)
        self.assertIn("omh coding executor-readiness --executor <profile>", installation)
        self.assertIn("Readiness", installation)
        self.assertIn("name the responsible", installation)
        self.assertIn("Hermes CLI Release Smoke", installation)
        self.assertIn("all-skill awareness lane coverage", installation)
        self.assertIn("bundled role context", installation)
        self.assertIn("bounded context budgets", installation)
        self.assertIn("--hermes-home /tmp/hermes-smoke release hermes-smoke --live --install-path setup", installation)
        self.assertIn("OMH Agent Install Protocol", install_for_agents)
        self.assertIn(
            "git ls-remote https://github.com/rlaope/oh-my-hermes.git refs/heads/main",
            install_for_agents,
        )
        self.assertIn('OMH_SOURCE_REF="$OMH_REF"', install_for_agents)
        self.assertIn("omh setup", install_for_agents)
        self.assertIn("omh doctor", install_for_agents)
        self.assertIn("hermes skills tap add rlaope/oh-my-hermes", install_for_agents)
        self.assertNotIn("OMH_WITH_PLUGIN=1", install_for_agents)
        self.assertIn("recommended_next_action", install_for_agents)
        self.assertIn("Use OMH request-to-handoff for: I want to safely add a feature to this repo.", install_for_agents)
        # Agent installs run the model-chain interview right after setup: the
        # protocol carries the conversation procedure (interview is TTY-only),
        # the pasteable request names the step, and the report template asks
        # for its result.
        self.assertIn("## Model-Chain Interview (Run Right After Setup)", install_for_agents)
        self.assertIn("omh model-chains show", install_for_agents)
        self.assertIn("omh model-chains set", install_for_agents)
        self.assertIn("model-chain interview, and doctor steps", install_for_agents)
        self.assertIn("- model-chain interview result:", install_for_agents)
        self.assertLess(
            install_for_agents.index("## Model-Chain Interview (Run Right After Setup)"),
            install_for_agents.index("## First Hermes Prompt"),
        )
        self.assertIn("omh release hermes-smoke", install_for_agents)
        self.assertIn("install, list, check, and inspect OMH", install_for_agents)
        self.assertNotIn("GITHUB_TOKEN", install_for_agents)
        self.assertNotIn("PRODUCTION_URL", install_for_agents)
        self.assertIn("Chat Wrapper Backend Flow", installation)
        self.assertIn("omh chat interact", installation)
        self.assertIn("harness_quality/v1", installation)
        self.assertIn("omh docs workflows --json", installation)
        self.assertIn("omh harness inspect planning", installation)
        self.assertIn("OMH_WITH_PLUGIN", install_sh)
        self.assertIn('OMH_RUN_SETUP="${OMH_RUN_SETUP:-0}"', install_sh)
        self.assertIn('if [ "$OMH_RUN_SETUP" = "1" ]; then', install_sh)
        self.assertIn("OMH_PROFILE_PACKS", install_sh)
        self.assertIn("OMH_LANG", install_sh)
        self.assertIn("OMH_LANGUAGE", install_sh)
        self.assertIn('--language "$OMH_LANG"', install_sh)
        self.assertIn("OMH_SOURCE_REF", install_sh)
        self.assertIn('--source-ref "$OMH_SOURCE_REF"', install_sh)
        self.assertIn("--command-package-updated", install_sh)
        self.assertIn('OMH_INSTALL_MODE="${OMH_INSTALL_MODE:-venv}"', install_sh)
        self.assertIn("step_create_venv", install_sh)
        self.assertIn("OMH_BIN_DIR", install_sh)
        self.assertIn("OMH_INSTALL_MODE=python", installation)
        self.assertIn("find_omh_command", install_sh)
        self.assertIn("Expose the omh command", install_sh)
        self.assertIn("not on PATH", install_sh)
        self.assertIn("OMH_DEFAULT_EXECUTOR", install_sh)
        self.assertIn("OMH_SETUP_PROFILES", install_sh)
        self.assertIn("OMH_SETUP_ARGS", install_sh)
        self.assertIn('if [ "$OMH_CHANNEL" = "local" ] && [ -d "$OMH_PACKAGE_URL" ]; then', install_sh)
        self.assertIn('set -- "$@" --source "$OMH_PACKAGE_URL"', install_sh)
        self.assertIn("Install OMH package", install_sh)
        self.assertIn("--disable-pip-version-check -q", install_sh)
        self.assertIn("--force-reinstall", install_sh)
        self.assertIn("--no-cache-dir", install_sh)
        self.assertIn("wrapper_actions", harness_quality)
        self.assertIn("overclaim_guards", harness_quality)
        self.assertIn("harness_progress/v1", harness_quality)
        self.assertIn("This is an operator reference, not an `omh` command.", runbook)
        self.assertIn("Hermes-agent wrapper", runbook)
        self.assertIn("Prepared handoff is not execution evidence", runbook)
        self.assertIn("examples/wrapper-golden/hermes-agent-integration.json", runbook)
        self.assertIn("Hermes Agent Integration Runbook", docs_readme)
        self.assertIn("Hermes Agent Architecture Guide", docs_readme)
        self.assertIn("[Roles](ROLES.md)", docs_readme)
        self.assertIn("Agent Install Protocol", docs_readme)
        self.assertIn("`deep-interview`, `ralplan`, `loop`", docs_readme)
        # Retired engines must not be presented as current planning skills.
        self.assertNotIn("`ultragoal`", docs_readme)
        # The front door names no skill count: a literal drifts with every skill.
        self.assertIn("groups the installable skills by user intent", docs_readme)
        self.assertIn("**Retain knowledge**", docs_readme)
        # The unit suite runs through the deterministic sharding tools (issue
        # #1294): plan once, run per shard plus the serial quarantine, then
        # reconcile fail-closed. Pinning all three tool invocations keeps the
        # trust surface -- CI proves every discovered test executes exactly
        # once per platform/version -- while matching the sharded workflow;
        # the monolithic discover command must not return as a silent
        # replacement that bypasses exact-once accounting.
        self.assertIn("python tools/test_sharding/plan.py --shards 3", ci)
        self.assertIn("--durations timings-history/timings.json", ci)
        self.assertIn("actions/cache/restore@55cc8345863c7cc4c66a329aec7e433d2d1c52a9", ci)
        self.assertIn("actions/cache/save@55cc8345863c7cc4c66a329aec7e433d2d1c52a9", ci)
        self.assertIn("test-sharding-timings-${{ github.run_id }}", ci)
        self.assertIn("python tools/test_sharding/run.py --plan shard-plan/plan.json", ci)
        self.assertIn("--lane linux-${{ matrix.python-version }} --shard ${{ matrix.shard }}", ci)
        self.assertIn("--lane windows-3.12 --shard ${{ matrix.shard }}", ci)
        self.assertIn("python tools/test_sharding/run.py --plan shard-plan/plan-windows.json", ci)
        self.assertIn("--lane-plan windows-3.12=shard-plan/plan-windows.json", ci)
        self.assertIn("--lane linux-${{ matrix.python-version }} --quarantine", ci)
        self.assertIn("--lane windows-3.12 --quarantine", ci)
        self.assertIn("python tools/test_sharding/aggregate.py --plan shard-plan/plan.json", ci)
        self.assertIn("--event ${{ github.event_name }}", ci)
        self.assertNotIn("python -m unittest discover -s tests", ci)
        self.assertIn("python -m compileall src", ci)
        self.assertIn("docs workflows --check", ci)
        self.assertIn("Capability probe smoke", ci)
        self.assertIn("Hermes release smoke plan", ci)
        self.assertIn("Release readiness checklist", ci)
        self.assertIn("release checklist --json", ci)
        self.assertIn("release hermes-smoke", ci)
        self.assertRegex(pages, r"actions/upload-pages-artifact@v[0-9]+")
        self.assertRegex(pages, r"actions/deploy-pages@v[0-9]+")
        self.assertIn("pages: write", pages)
        self.assertIn("enablement: true", pages)
        self.assertIn("site/**", pages)
        self.assertIn("docs workflows --check", pages)
        self.assertIn("harness validate", pages)
        self.assertIn("Pinned stable install", release)
        self.assertIn("release_readiness_checklist/v1", release)
        self.assertIn("omh release checklist --version <version> --json", release)
        self.assertIn("all-skill awareness lane coverage", release)
        self.assertIn("bundled role context", release)
        self.assertIn("bounded context budgets", release)
        self.assertIn("prompt bloat", release)
        self.assertIn("Runtime evidence smoke", release)
        self.assertIn("Harness catalog validation status", release)
        self.assertIn("GitHub Pages workflow status", release)
        self.assertIn("Capability probe status", release)
        self.assertIn("Hermes CLI Install Smoke", release)
        self.assertIn("omh release hermes-smoke --live --install-path tap --target-confirmed", release)
        self.assertIn("--hermes-home /tmp/hermes-smoke release hermes-smoke --live --install-path setup", release)
        self.assertIn("hermes skills check omh-routing", release)
        self.assertIn("uv build", release)
        self.assertIn("oh_my_hermes-<version>-py3-none-any.whl", release)
        self.assertIn("/tmp/omh-wheel-smoke/bin/omh --help", release)
        self.assertIn("OMH_VENV_DIR=/tmp/omh-installer-venv", release)
        self.assertIn("## Feature Report", pr_template)
        self.assertIn("### What Changed", pr_template)
        self.assertIn("### Why This Exists", pr_template)
        self.assertIn("### User / Operator Impact", pr_template)
        self.assertIn("### How It Works", pr_template)
        self.assertIn("### Files And Contracts Touched", pr_template)
        self.assertIn("Manual Hermes/TUI check", pr_template)
        self.assertIn("## Compatibility / Rollout", pr_template)
        self.assertIn("## Follow-Up", pr_template)
        self.assertIn("OMH", site)
        self.assertIn("Oh My Hermes", site)
        hero = site.split('<section class="hero hero--center"', 1)[1].split("</section>", 1)[0]
        # The hero is the pixel wordmark under Kami's face logo, the repo
        # description, and the primary install path: the script installer
        # then setup. Windows and the package managers live in the install
        # section, which pins them below.
        self.assertIn('src="assets/oh-my-hermes-wordmark.png" alt="Oh My Hermes"', hero)
        self.assertIn('src="assets/omh-logo-pinklight.png"', hero)
        self.assertIn('One goal. <span class="spec">A team of agents</span> working together.', hero)
        self.assertIn(
            "curl -fsSL https://omher.app/install | sh",
            hero,
        )
        self.assertIn("omh setup", hero)
        # The first window stays still while the interactive preview starts.
        # Only the two films in the faces band and the DAG demo play videos.
        for locale in ("", "ko", "ja", "zh"):
            with self.subTest(homepage=locale or "en"):
                home = (Path("site") / locale / "index.html").read_text(encoding="utf-8")
                window = home.split('data-app-shot', 1)[1].split("</figure>", 1)[0]
                self.assertIn("omher-app.webp", window)
                self.assertIn("omher-app-mobile.webp", window)
                self.assertNotIn("<video", window)
                self.assertNotRegex(home, r"omher-app[.](mp4|webm)")
                self.assertIn('hero.js"', home)
        for src in re.findall(r'<img[^>]*\ssrc="([^"]+)"', site):
            with self.subTest(img=src):
                self.assertTrue(src.startswith("assets/"), src)
                self.assertTrue((Path("site") / src).is_file(), src)
        self.assertEqual(site.count('src="assets/sponsors/opengateway.svg"'), 1)
        self.assertEqual(site.count("<video"), 3)
        self.assertEqual(site.count('src="assets/omher-faces.webm"'), 1)
        self.assertEqual(site.count('src="assets/omher-faces.mp4"'), 1)
        self.assertEqual(site.count('poster="assets/omher-faces.webp"'), 1)
        self.assertEqual(site.count('src="assets/omher-terminals.mp4"'), 1)
        self.assertEqual(site.count('poster="assets/omher-terminals.webp"'), 1)
        self.assertTrue(Path("site/assets/omher-terminals.mp4").is_file())
        self.assertTrue(Path("site/assets/omher-terminals.webp").is_file())
        # The faces band sits between the omher block and the OMH hero, its
        # copy is translated, and its one link is a real download link that
        # the page's own script points at the visitor's build.
        order = [site.index(mark) for mark in ('<section class="omher"', '<section class="faces"', '<section class="hero hero--center"')]
        self.assertEqual(order, sorted(order))
        faces = site.split('<section class="faces"', 1)[1].split("</section>", 1)[0]
        self.assertEqual(faces.count("<a "), 1)
        self.assertIn('href="https://github.com/rlaope/oh-my-hermes/releases?q=omher" data-dl-main', faces)
        translations = Path("site/i18n.js").read_text(encoding="utf-8")
        for key in re.findall(r'data-i18n="(faces\.[^"]+)"', faces):
            with self.subTest(i18n=key):
                block = translations.split(f'"{key}": {{', 1)[1].split("}", 1)[0]
                for lang in ("en", "ko", "ja", "zh"):
                    self.assertRegex(block, rf'\b{lang}: "[^"]+"')
        self.assertEqual(len(re.findall(r'data-i18n="faces\.', faces)), 3)
        for src in ("omher-faces.webm", "omher-faces.mp4", "omher-faces.webp"):
            with self.subTest(faces=src):
                self.assertTrue((Path("site") / "assets" / src).is_file(), src)
        for src in ("omh-dag-ulw-tui.webm", "omh-dag-ulw-tui.mp4"):
            with self.subTest(video=src):
                self.assertTrue((Path("site") / "assets" / src).is_file(), src)
        self.assertEqual(site.count('src="assets/omh-dag-ulw-tui.webm"'), 1)
        self.assertEqual(site.count('src="assets/omh-dag-ulw-tui.mp4"'), 1)
        self.assertEqual(site.count('poster="assets/omh-dag-ulw-tui-poster.webp"'), 1)
        # site/assets is self-contained; the Pages build must copy the whole
        # tree instead of stitching demos in from the repo-root assets dir.
        self.assertIn("cp -R site/. _site/", pages)
        self.assertNotIn("cp assets/", pages)
        # Language switcher: four locales, English default, no auto-detect.
        for lang in ("en", "ko", "ja", "zh"):
            self.assertIn(f'data-lang="{lang}"', site)
        self.assertIn('src="i18n.js"', site)
        self.assertIn('src="app.js"', site)
        self.assertIn("omh update", site)
        self.assertIn("omh doctor", site)
        # Workflow cards use the visible names. Old command IDs remain valid inputs.
        for slug in (
            "Agents", "DAG", "ulw-plan", "ulw-interview", "Persistent",
            "ulw-qa", "ulw-research", "ulw-perf",
        ):
            self.assertIn(f'ulw-row__slug">{slug}</code>', site)
        for slug in ("ulw-work", "dag-ulw", "ulw-loop", "ulw-goal", "ulw-ralph", "ulw-team", "ulw-process"):
            self.assertNotIn(f'ulw-row__slug">{slug}</code>', site)
        # Evidence vocabulary matches the 1.0.5 README stage badges.
        self.assertIn("Plan · not run", site)
        self.assertIn("Code · running", site)
        self.assertIn("Code · reported done", site)
        self.assertIn("Test · verified", site)
        self.assertIn("See where Hermes ends and OMH begins.", site)
        self.assertIn('href="docs/hermes-agent-architecture/"', site)
        self.assertIn("not affiliated with Anthropic or OpenAI", site)
        self.assertIn("Hermes Agent Integration Runbook", site_docs)
        self.assertIn("Start from the decision, not the command.", site_docs)
        self.assertIn("People ask. Agents orchestrate.", site_docs)
        self.assertIn("Agent and operator control plane", site_docs)
        self.assertIn("Agent / maintainer reference.", site_docs)
        # The count is stamped from skills/*/SKILL.md by tools/render_site_geo.py.
        self.assertRegex(site_docs, r"One front door for \d+ skills\.")
        self.assertIn('id="families"', site_docs)
        self.assertIn('id="wrappers"', site_docs)
        self.assertIn('id="memory"', site_docs)
        self.assertIn('id="evidence"', site_docs)
        self.assertIn("omh_interact", site_docs)
        self.assertIn("chat_response/v1", site_docs)
        self.assertIn("coding_runtime_handoff/v1", site_docs)
        self.assertIn("harness_progress/v1", site_docs)
        self.assertIn("runtime_observation/v1", site_docs)
        self.assertIn('href="/docs/hermes-agent-architecture/"', site_docs)
        self.assertIn('href="/docs/image-gen/"', site_docs)
        self.assertIn('href="/docs/intent-to-plan/"', site_docs)
        self.assertIn('href="/docs/product-ops/"', site_docs)
        self.assertIn('href="/docs/executor-handoff/"', site_docs)
        self.assertIn("Loop Engineering", site_loop)
        self.assertIn("<h1>Persistent</h1>", site_loop)
        self.assertIn("/persistent start", site_loop)
        self.assertIn("/persistent background", site_loop)
        self.assertIn("/persistent status", site_loop)
        self.assertIn("Operator reference for existing loop records", site_loop)
        self.assertNotIn("하네스 엔지니어링", site_loop)
        self.assertIn("../../assets/omh-loop-engineering.png", site_loop)
        self.assertIn("loop_runtime/v1", site_loop)
        self.assertIn("loop_engineering/v1", site_loop)
        self.assertIn("verification_plan", site_loop)
        self.assertIn("Inner-loop checks are cheap and frequent", site_loop)
        self.assertIn("Outer-loop checks are slower and rarer", site_loop)
        self.assertIn("failure_mode_summary", site_loop)
        self.assertIn("verification gaps, comprehension debt, and cognitive surrender", site_loop)
        self.assertIn("omh loop run-once --loop", site_loop)
        self.assertIn("created_tick", site_loop)
        self.assertIn("pending_queue_exists", site_loop)
        self.assertIn("Test as stop signal", site_loop)
        self.assertIn("Automation, worktree, skill, connector, and subagent blocks", site_loop)
        for workflow_pattern in WORKFLOW_PATTERN_PROSE.values():
            self.assertIn(workflow_pattern, site_loop)
        self.assertIn("Cost policy keeps reads bounded", site_loop)
        self.assertIn("A loop tick is not execution", site_loop)
        self.assertNotIn('<button type="button">Observe only</button>', site_loop)
        self.assertIn('<span>Observe only</span>', site_loop)
        self.assertIn("Intent to plan", site_intent)
        self.assertIn("deep-interview", site_intent)
        self.assertIn("Image gen that stays source-aware.", site_image_gen)
        self.assertIn("meeting_recap_card", site_image_gen)
        self.assertIn("report_digest_card", site_image_gen)
        self.assertIn("pr_review_infographic", site_image_gen)
        self.assertIn("issue_triage_card", site_image_gen)
        self.assertIn("research_briefing_board", site_image_gen)
        self.assertIn("release_announcement_card", site_image_gen)
        self.assertIn("visual_prompt_card/v1", site_image_gen)
        self.assertIn("visual_observation/v1", site_image_gen)
        self.assertIn("image_generation_setup/v1", site_image_gen)
        self.assertIn("connected image tool", site_image_gen)
        self.assertIn("They are not generated image evidence.", site_image_gen)
        self.assertIn("Company and product ops", site_product_ops)
        self.assertIn("feedback-triage", site_product_ops)
        self.assertIn("source-specific Image gen cards", site_product_ops)
        self.assertIn('href="/docs/image-gen/"', site_product_ops)
        self.assertIn("Executor-ready handoff", site_handoff)
        self.assertIn("Codex, Claude Code", site_handoff)
        self.assertIn("Hermes Agent Anatomy", site_architecture_post)
        self.assertIn('aria-current="page" href="/docs/hermes-agent-architecture/">Hermes Deepdive</a>', site_architecture_post)
        self.assertIn('href="/docs/hermes-agent-architecture/">Hermes Deepdive</a>', site_loop)
        self.assertIn('href="/docs/hermes-agent-architecture/">Hermes Deepdive</a>', site_image_gen)
        self.assertIn('href="/docs/hermes-agent-architecture/">Hermes Deepdive</a>', site_intent)
        self.assertIn('href="/docs/hermes-agent-architecture/">Hermes Deepdive</a>', site_product_ops)
        self.assertIn('href="/docs/hermes-agent-architecture/">Hermes Deepdive</a>', site_handoff)
        for detail_page in (
            site_loop,
            site_image_gen,
            site_architecture_post,
            site_intent,
            site_product_ops,
            site_handoff,
        ):
            self.assertIn('<a class="skip-link" href="#content">Skip to content</a>', detail_page)
            self.assertIn('id="content" tabindex="-1"', detail_page)
        self.assertIn("English", site_architecture_post)
        self.assertIn("한국어", site_architecture_post)
        self.assertIn('id="arch-lang-en"', site_architecture_post)
        self.assertIn('id="arch-lang-ko"', site_architecture_post)
        self.assertIn("#arch-lang-ko:checked ~ .architecture-post-shell .lang-panel--en", site_css)
        self.assertIn("#arch-lang-ko:checked ~ .architecture-post-shell .lang-panel--ko", site_css)
        self.assertIn('#arch-lang-en:focus-visible ~ .architecture-post-shell label[for="arch-lang-en"]', site_css)
        self.assertIn(".feature-section--split .usecase-grid", site_css)
        self.assertIn(".feature-section--split .feature-flow", site_css)
        self.assertIn("@media (max-width: 1120px)", site_css)
        self.assertNotIn(".message-board", site_css)
        self.assertNotIn(".loop-spotlight", site_css)
        self.assertIn("Hermes Agent is not just a chat box", site_architecture_post)
        self.assertIn("Hermes Agent는 단순 채팅창", site_architecture_post)
        self.assertIn("The easiest mistake is to describe Hermes as", site_architecture_post)
        self.assertIn('Hermes를 "CLI 에이전트"라고만 부르면', site_architecture_post)
        self.assertIn("Mermaid-style component map", site_architecture_post)
        self.assertIn("One user message crosses six layers before it becomes useful work.", site_architecture_post)
        self.assertIn("사용자 메시지 하나는 유용한 일이 되기 전 여섯 층을 지나갑니다.", site_architecture_post)
        self.assertIn("01 / Routing Layer", site_architecture_post)
        self.assertIn("<h2>Prompt Builder</h2>", site_architecture_post)
        self.assertIn("<h2>Agent Loop</h2>", site_architecture_post)
        self.assertIn("<h2>Memory Discipline</h2>", site_architecture_post)
        self.assertIn("06 / Extension Ports", site_architecture_post)
        self.assertIn("<h2>Tool And Plugin Ports</h2>", site_architecture_post)
        self.assertIn("<h2>Hermes Gateway</h2>", site_architecture_post)
        self.assertIn("<h2>Cron And Scheduled Work</h2>", site_architecture_post)
        self.assertIn("delivery constraints", site_architecture_post)
        self.assertIn("Hermes Agent is best understood as a layered work runtime", site_architecture_post)
        self.assertIn("<h2>Evidence Boundary</h2>", site_architecture_post)
        self.assertIn("01 / 라우팅", site_architecture_post)
        self.assertIn("<h2>프롬프트 빌더</h2>", site_architecture_post)
        self.assertIn("<h2>에이전트 루프</h2>", site_architecture_post)
        self.assertIn("<h2>메모리 규칙</h2>", site_architecture_post)
        self.assertIn("06 / 도구와 확장 포트", site_architecture_post)
        self.assertIn("<h2>도구와 플러그인 포트</h2>", site_architecture_post)
        self.assertIn("07 / 게이트웨이 표면", site_architecture_post)
        self.assertIn("<h2>크론과 예약 실행</h2>", site_architecture_post)
        self.assertIn("gateway intent card", site_architecture_post)
        self.assertIn("<h2>증거 경계</h2>", site_architecture_post)
        self.assertIn("TUI, CLI, gateway, platform adapters", site_architecture_post)
        self.assertIn("Prompt compiler", site_architecture_post)
        self.assertIn("AIAgent, model transport, tool loop, session state", site_architecture_post)
        self.assertIn("Toolsets, MCP, plugins, cron, delivery targets", site_architecture_post)
        self.assertIn("Prepared state, observed result, verification, delivery", site_architecture_post)
        self.assertIn("Telegram", site_architecture_post)
        self.assertIn("Discord", site_architecture_post)
        self.assertIn("WhatsApp", site_architecture_post)
        self.assertIn("Signal", site_architecture_post)
        expected_source_paths = (
            "README.md",
            "docs/DIRECTION.md",
            "docs/MEMORY_CONTEXT.md",
            "src/routing/recommend.py",
            "src/routing/chat.py",
            "src/wrapper/contract.py",
            "src/wrapper/sessions.py",
            "src/coding_delegation.py",
            "src/runtime/artifacts.py",
            "src/runtime/records.py",
            "src/mcp_bridge.py",
            "src/plugin_bundle/omh/tools/chat_tool.py",
            "src/plugin_bundle/omh/tools/recommend_tool.py",
            "src/hermes_ops.py",
            "src/commands/ops.py",
            "src/skills/catalog.py",
            "src/skills/render.py",
            "skills/omh-routing/SKILL.md",
        )
        for source_path in expected_source_paths:
            self.assertIn(source_path, site_architecture_post)

        stale_source_paths = (
            "run_agent.py",
            "agent/prompt_builder.py",
            "agent/memory_manager.py",
            "agent/conversation_loop.py",
            "agent/tool_executor.py",
            "agent/transports/base.py",
            "agent/curator.py",
            "model_tools.py",
            "tools/mcp_tool.py",
            "gateway/session.py",
            "gateway/delivery.py",
            "gateway/platform_registry.py",
            "cron/scheduler.py",
            "cron/scheduler_provider.py",
            "skills/autonomous-ai-agents/hermes-agent/SKILL.md",
        )
        for source_path in stale_source_paths:
            self.assertNotIn(source_path, site_architecture_post)
        self.assertIn("runtime fact", site_architecture_post)
        self.assertIn("GEPA-style", site_architecture_post)
        self.assertIn("context compilation", site_architecture_post)
        self.assertIn("structured memory", site_architecture_post)
        self.assertIn("A request does not just become an answer. It becomes a route.", site_architecture_post)
        self.assertIn("요청은 그냥 답변이 되지 않습니다. route가 됩니다.", site_architecture_post)
        self.assertIn("라우팅은 별도 마케팅 기능이 아니라 첫 번째 아키텍처 압력점입니다.", site_architecture_post)
        self.assertIn("compilation에 가깝습니다.", site_architecture_post)
        self.assertIn('"Open a coding task, but do not claim execution until the executor reports back."', site_architecture_post)
        self.assertIn('"코딩 작업을 열되, executor가 보고하기 전에는 실행됐다고 말하지 마."', site_architecture_post)
        article_body = site_architecture_post.split("<main", 1)[1].split("</main>", 1)[0]
        self.assertNotIn("OMH Layer", article_body)
        self.assertNotIn("OMH 포지션", article_body)
        self.assertNotIn("Use OMH", article_body)
        self.assertNotIn("workflow lens", article_body)
        topbar = site.split('<header class="topbar topbar--glass"', 1)[1].split("</header>", 1)[0]
        self.assertIn('href="docs/"', topbar)
        self.assertIn('class="nav__icon"', topbar)
        self.assertIn('href="https://github.com/rlaope/oh-my-hermes"', topbar)
        self.assertNotIn(">GitHub<", topbar)
        # The language switcher sits at the far left of the topbar.
        self.assertIn('data-lang-switch', topbar)
        docs_topbar = site_docs.split('<header class="topbar topbar--solid"', 1)[1].split("</header>", 1)[0]
        self.assertIn('class="nav__icon"', docs_topbar)
        self.assertIn('href="https://github.com/rlaope/oh-my-hermes"', docs_topbar)
        self.assertNotIn(">GitHub<", docs_topbar)
        install_section = site.split('id="install"', 1)[1].split("</section>", 1)[0]
        self.assertIn("curl -fsSL https://omher.app/install | sh", install_section)
        self.assertIn("irm https://omher.app/install.ps1 | iex", install_section)
        self.assertIn("omh setup", install_section)
        self.assertIn("omh update", install_section)
        self.assertIn("omh doctor", install_section)
        # The third install path is a paste-ready prompt for the visitor's own
        # coding agent, pointing at the repository.
        self.assertIn("https://github.com/rlaope/oh-my-hermes", install_section)
        self.assertIn("refs/heads/main", install_section)
        self.assertIn("{resolved-commit-sha}/INSTALL_FOR_AGENTS.md", install_section)
        self.assertTrue(Path("site/assets/omh-loop-engineering.png").is_file())
        self.assertTrue(Path("site/assets/omh-img-summary-card.png").is_file())
        self.assertNotIn("github.com/rlaope/oh-my-hermes/tree/main/docs", site)
        self.assertIn("OMH documentation", site_docs)
        self.assertIn("hermes skills tap add rlaope/oh-my-hermes", site_docs)
        self.assertIn("chat_response/v1", site_docs)
        self.assertIn("harness_progress/v1", site_docs)
        self.assertIn("runtime_observation/v1", site_docs)
        self.assertIn(".product-frame", site_css)
        self.assertIn(".proof-rail", site_css)
        self.assertIn(".capability-band", site_css)
        self.assertIn(".impact-list", site_css)
        self.assertIn(".docs-start-grid", site_css)
        self.assertIn(".docs-lane-map", site_css)
        self.assertIn(".docs-value-rail", site_css)
        self.assertIn(".showcase-shell", site_css)
        self.assertIn(".image-format-grid", site_css)
        self.assertIn(".feature-flow", site_css)
        self.assertIn("grid-template-columns: repeat(2, minmax(0, 1fr));", site_css)

    def test_localized_readmes_stay_structurally_synced_with_english_source(self) -> None:
        # README.md is the explicit onboarding source structure (issue #639).
        # Each entry maps an English top-level (`## `) heading to its natural
        # translation in each localized README. When README.md gains, drops,
        # or reorders a top-level section, this table (and the localized
        # README files) must be updated in the same commit, or the assertions
        # below fail with a message pointing at the drift. This test asserts
        # structure (heading set and order) and a few historical stale-copy
        # regressions only; it intentionally does not assert prose wording,
        # so natural, non-mechanical per-language translation is allowed.
        readme_section_translations = (
            ("## Install", {
                "ko": "## 설치", "ja": "## インストール", "zh": "## 安装",
                "ru": "## Установка", "es": "## Instalación", "fr": "## Installation",
                "de": "## Installation", "pt-BR": "## Instalação", "it": "## Installazione",
            }),
            ("## What you get", {
                "ko": "## 얻는 것", "ja": "## 得られるもの", "zh": "## 你能得到什么",
                "ru": "## Что вы получаете", "es": "## Qué obtienes", "fr": "## Ce que vous obtenez",
                "de": "## Was du bekommst", "pt-BR": "## O que você ganha", "it": "## Cosa ottieni",
            }),
            ("## Graph Engineering", {
                locale: "## Graph Engineering"
                for locale in ("ko", "ja", "zh", "ru", "es", "fr", "de", "pt-BR", "it")
            }),
            ("## Others", {
                "ko": "## 기타", "ja": "## その他", "zh": "## 其他",
                "ru": "## Прочее", "es": "## Otros", "fr": "## Autres",
                "de": "## Weiteres", "pt-BR": "## Outros", "it": "## Altro",
            }),
            ("## License", {
                "ko": "## 라이선스", "ja": "## ライセンス", "zh": "## 许可证",
                "ru": "## Лицензия", "es": "## Licencia", "fr": "## Licence",
                "de": "## Lizenz", "pt-BR": "## Licença", "it": "## Licenza",
            }),
        )

        readme = Path("README.md").read_text(encoding="utf-8")
        localized_readmes = {
            locale: Path(f"README.{locale}.md").read_text(encoding="utf-8")
            for locale in readme_section_translations[0][1]
        }

        english_headings = re.findall(r"^## .+$", readme, flags=re.MULTILINE)
        expected_english_headings = [heading for heading, _ in readme_section_translations]
        self.assertEqual(
            english_headings,
            expected_english_headings,
            "README.md top-level sections changed. Update "
            "readme_section_translations in this test (and sync every "
            "README.<locale>.md it lists) for the new section set/order.",
        )

        for locale, localized_readme in localized_readmes.items():
            localized_headings = re.findall(r"^## .+$", localized_readme, flags=re.MULTILINE)
            expected_localized_headings = [
                translations[locale] for _, translations in readme_section_translations
            ]
            self.assertEqual(
                localized_headings,
                expected_localized_headings,
                f"README.{locale}.md top-level sections are out of sync with "
                "README.md; a section was added, dropped, or reordered in "
                "English without updating this locale.",
            )

        # Every README links every README from its language switcher, so a
        # locale added to the table above is reachable from all the others.
        readme_files = ["README.md", *(f"README.{locale}.md" for locale in localized_readmes)]
        for name, text in {"README.md": readme, **{f"README.{k}.md": v for k, v in localized_readmes.items()}}.items():
            for target in readme_files:
                self.assertIn(f"]({target})", text, f"{name} language switcher is missing {target}")

        # Regression guards for the exact stale onboarding copy identified in
        # issue #639: a four-line request-pipeline block, and a "then ask
        # Hermes normally" example that no longer matches the English Quick
        # Start flow. These must never silently come back to a locale file.
        self.assertNotIn("plain request", readme)
        self.assertNotIn("Then ask Hermes normally", readme)
        self.assertNotIn("6개 기능군 중 하나를 선택", localized_readmes["ko"])
        self.assertNotIn("그런 다음 Hermes에 평소처럼 요청합니다", localized_readmes["ko"])
        self.assertNotIn("6つの機能ファミリーから選択", localized_readmes["ja"])
        self.assertNotIn("その後は Hermes にいつも通り依頼します", localized_readmes["ja"])
        self.assertNotIn("从6个能力族中选择", localized_readmes["zh"])
        self.assertNotIn("然后像往常一样向 Hermes 提出请求", localized_readmes["zh"])

    def test_direction_and_agent_contract_lock_product_boundary(self) -> None:
        direction = Path("docs/DIRECTION.md").read_text(encoding="utf-8")
        docs_index = Path("docs/README.md").read_text(encoding="utf-8")
        agents = Path("AGENTS.md").read_text(encoding="utf-8")

        self.assertIn("OMH is a Hermes-native wrapper orchestration layer.", direction)
        self.assertIn("OMH Native TUI", direction)
        self.assertIn("Never frame `omher`'s embedded `TERMINALS` sidebar", direction)
        self.assertIn("site/app-preview/", direction)
        self.assertIn("Raise the product's capability level by strengthening contracts", direction)
        self.assertIn("Hermes owns:", direction)
        self.assertIn("OMH owns:", direction)
        self.assertIn("Selected coding executors/runtimes own:", direction)
        self.assertIn("prepared_not_observed", direction)
        self.assertIn("One user goal should normally produce one PR.", direction)
        self.assertIn("Keep users command-agnostic in chat.", direction)
        self.assertIn("The goal is parity of seriousness, not parity of implementation shape.", direction)
        self.assertIn("Skill-first distribution.", direction)
        self.assertIn("This directory is the public operating map", docs_index)
        self.assertIn("prepared_not_observed", docs_index)
        self.assertIn("Wrapper UX should present actions, status, and evidence states", docs_index)
        self.assertIn("Harness Quality Contract", docs_index)
        self.assertIn("Do not turn OMH into a hidden Hermes runtime patch", agents)
        self.assertIn("One user goal should normally produce one PR.", agents)
        self.assertIn("review feedback or small follow-up fixes", agents)
        self.assertIn("PR descriptions must read like a useful feature report", agents)
        self.assertIn("Why the change exists", agents)
        self.assertIn("What the user or operator can do after the change", agents)
        self.assertIn("evidence obvious to a reviewer reading the", agents)

    def test_application_cases_document_representative_flows(self) -> None:
        text = Path("docs/APPLICATION_CASES.md").read_text(encoding="utf-8")

        for heading in (
            "## Case 1: Coding Request Handling",
            "## Case 2: Goal, Planning, and Deep Interview Flow",
            "## Case 3: Specialist Harness Flow",
            "## Case 4: Situation Playbook Pipeline",
            "## Case 5: Company Workflows Without CLI Knowledge",
            "## Grounded UltraQA Scenario Matrix",
            "## Release Review Checklist",
        ):
            self.assertIn(heading, text)

        for section in ("### Setup", "### User Prompt Shape", "### Expected Hermes-Facing Behavior", "### Verification", "### Current Limit"):
            self.assertIn(section, text)

        for harness in (
            "coding-handling",
            "goal-execution",
            "planning",
            "research",
            "deep-interview",
            "architect",
            "critic",
            "qa-specialist",
            "docs-specialist",
            "customer-insight-triage",
            "ops-review",
            "operating-rhythm",
            "report-package",
            "materials-package",
            "reliability-review",
            "strategy-synthesis",
            "meeting-facilitation",
            "business-research",
        ):
            self.assertIn(harness, text)
        self.assertIn("quality tier", text)
        self.assertIn("evidence ladder", text)
        self.assertIn("omh playbook recommend", text)
        self.assertIn("safe-feature-change", text)
        self.assertIn("결제 실패 피드백을 모아서 회의 주제와 다음 전략을 정리해줘", text)
        self.assertIn("omh demo grounded-score", text)
        self.assertIn("omh cases demo --all --json", text)
        self.assertIn("omh_use_case_demo_card/v1", text)
        self.assertIn("examples/use-cases/g1-g10-demo-cards.json", text)
        self.assertIn("10/10", text)
        self.assertNotIn("over 28 representative messages", text)
        matrix_start = text.index("| Scenario | User message tested | Chat route | Playbook | Coding handoff behavior | Score |")
        matrix_end = text.index("\n\nUser-facing effect:", matrix_start)
        matrix_rows = [
            line
            for line in text[matrix_start:matrix_end].splitlines()
            if line.startswith("| ") and not line.startswith("| ---")
        ][1:]
        self.assertEqual(len(matrix_rows), len(GROUNDED_SCENARIOS))
        for scenario in GROUNDED_SCENARIOS:
            self.assertIn(f"| {scenario.title} |", text)
            self.assertIn(f"`{scenario.message}`", text)
        self.assertIn("$ultraprocess research the repo", text)
        self.assertIn("feedback-triage", text)
        self.assertIn("prepare weekly ops review from customer feedback and release risks", text)
        self.assertIn("쿠버네티스 장애 상황에서 Cloudy가 적절히 진단하나?", text)
        self.assertIn("prepared_not_observed", text)
        self.assertIn("omh docs workflows --json", text)
        self.assertIn("omh probe", text)

    def test_playbook_docs_are_discoverable(self) -> None:
        readme = Path("README.md").read_text(encoding="utf-8")
        docs_index = Path("docs/README.md").read_text(encoding="utf-8")
        playbooks = Path("docs/PLAYBOOKS.md").read_text(encoding="utf-8")

        # The landing page stopped listing playbooks when the site was
        # rebuilt around the README (#2269); docs/README.md is where a reader
        # finds them.
        self.assertNotIn("omh playbook recommend", readme)
        self.assertIn("omh playbook recommend", playbooks)
        self.assertIn("Playbooks", docs_index)
        self.assertIn("request-to-handoff", playbooks)
        self.assertIn("safe-feature-change", playbooks)
        self.assertIn("source-backed-research", playbooks)
        self.assertIn("research-department", playbooks)
        self.assertIn("operating-rhythm-history", playbooks)
        self.assertIn("scheduled-ops-blueprint", playbooks)
        self.assertIn("report-package", playbooks)
        self.assertIn("reliability-incident-review", playbooks)
        self.assertIn("binary PPTX export", playbooks)
        self.assertIn("not execution evidence", playbooks)

    def test_discord_example_uses_wrapper_native_flow(self) -> None:
        text = Path("examples/discord-bot-runtime-flow.md").read_text(encoding="utf-8")

        self.assertIn("omh chat interact --source discord --event-json event.json", text)
        self.assertIn("omh chat session start", text)
        self.assertIn("omh chat session prepare-handoff", text)
        self.assertIn("omh coding lifecycle dispatch", text)
        self.assertIn("omh coding lifecycle report", text)
        self.assertIn("omh runtime show", text)
        self.assertIn("A prepared handoff is not execution evidence.", text)
        self.assertIn("normal Discord or Slack UX", text)

    def test_chat_wrapper_examples_include_grounded_operator_transcripts(self) -> None:
        text = Path("docs/CHAT_WRAPPER_EXAMPLES.md").read_text(encoding="utf-8")
        site_docs = Path("site/docs/index.html").read_text(encoding="utf-8")

        self.assertIn("## Grounded Operator Examples", text)
        self.assertIn("## Messenger-Native OMH Entry", text)
        self.assertIn("omh_native_command_surface/v1", text)
        self.assertIn("omh_native_command_render/v1", text)
        self.assertIn("chat_response.state.workflow_explanation.why_this_workflow", text)
        self.assertIn("chat_response.state.workflow_explanation.workflow_context_card", text)
        self.assertIn("first_response_shape", text)
        self.assertIn("chat_response.state.workflow_explanation.not_evidence_yet", text)
        self.assertIn("chat_response.state.workflow_explanation.recommended_reply", text)
        self.assertIn("chat_response.state.workflow_explanation.primary_action_hint", text)
        self.assertIn("web_visual_qa_package/v1", text)
        self.assertIn("message_attachment_projection/v1", text)
        self.assertIn("delivery_observed", text)
        self.assertIn("multimodal model call by OMH", text)
        self.assertIn("Telegram can register the `omh` bot command menu", text)
        self.assertIn("Startup Product Triage", text)
        self.assertIn("Real-World QA Check", text)
        self.assertIn("Product Feature Shaping", text)
        self.assertIn("Release Evidence Review", text)
        self.assertIn("No plan or execution has started.", text)
        self.assertIn("omh demo chat-card-coverage", text)
        self.assertIn("omh demo route-hint-alignment", text)
        self.assertIn("generic `ack`", text)
        self.assertIn('id="wrappers"', site_docs)
        self.assertIn("Render contracts instead of scraping prose.", site_docs)
        self.assertIn("omh_interact", site_docs)
        self.assertIn("chat_response/v1", site_docs)
        self.assertIn("runtime_observation/v1", site_docs)

    def test_architecture_docs_include_visual_system_view(self) -> None:
        architecture = Path("docs/ARCHITECTURE.md").read_text(encoding="utf-8")
        site_home = Path("site/index.html").read_text(encoding="utf-8")
        site_docs = Path("site/docs/index.html").read_text(encoding="utf-8")
        site_architecture = Path("site/docs/hermes-agent-architecture/index.html").read_text(encoding="utf-8")

        self.assertIn("## System View", architecture)
        self.assertIn("```mermaid", architecture)
        self.assertIn("flowchart LR", architecture)
        self.assertIn("OMH local contract layer", architecture)
        self.assertIn("prepared handoff, not execution proof", architecture)
        self.assertIn('href="docs/hermes-agent-architecture/"', site_home)
        self.assertIn("See where Hermes ends and OMH begins.", site_home)
        self.assertIn("Architecture at a glance", site_docs)
        self.assertIn('href="/docs/hermes-agent-architecture/"', site_docs)
        self.assertIn("architecture-mermaid-map", site_architecture)
        self.assertIn("Prepared state, observed result, verification, delivery", site_architecture)


    def test_specialist_domain_catalog_contracts_are_complete_and_prepared_only(self) -> None:
        from omh.catalogs.specialists import recommend_specialist

        definitions = {definition.name: definition for definition in builtin_definitions()}
        expected = {
            "finance-analysis": ("operations", "operator", "Company budget overrun, cash risk, or close issue: turn finance and accounting inputs into a decision-ready variance, cash, and close-risk brief.", "operations-data", "operations", "ops-review"),
            "people-ops": ("operations", "operator", "Company hiring or HR process to structure: turn hiring and people context into a fair, structured recruiting or people-operations brief.", "operations-data", "operations", "ops-review"),
            "legal-compliance-review": ("review", "reviewer", "Business contract, NDA, or policy with legal risk: surface contract and compliance risks, questions, and escalation points before a legal decision or action.", "delivery-quality", "review", "critic"),
            "support-operations": ("triage", "operator", "Support ticket your team must answer or escalate: turn a support case into a clear customer reply, severity path, and owned next step.", "operations-data", "operations", "ops-review"),
            "curriculum-design": ("planning", "planner", "Team training or course that needs a syllabus: turn a learning goal into a teachable curriculum, assessment plan, and learner-ready sequence.", "product-planning", "planning", "planning"),
            "localization-review": ("review", "reviewer", "Translated product or content release: make a product or content release locale-ready with terminology, cultural-fit, and quality-review guidance.", "delivery-quality", "review", "critic"),
            "sales-development": ("strategy", "operator", "Prospect or account worth pursuing: turn an account or market opportunity into a focused discovery, qualification, and next-step brief.", "operations-data", "operations", "ops-review"),
            "product-brief": ("planning", "planner", "PRD or roadmap priorities to decide: turn product evidence into a decision-ready PRD, prioritization frame, and roadmap brief.", "product-planning", "planning", "planning"),
        }
        expected_trigger_counts = {
            "finance-analysis": 7,
            "people-ops": 7,
            # Six negotiation-preparation phrases joined the domain table for
            # the redline output mode (#1579); they are the skill's triggers
            # and its +54 route cues at once, so each one is a deliberate
            # widening of both.
            "legal-compliance-review": 13,
            "support-operations": 6,
            "curriculum-design": 6,
            "localization-review": 6,
            "sales-development": 6,
            "product-brief": 6,
        }
        shared_boundary = (
            "Keep domain framing, clarification, source/evidence synthesis, draft outputs, and next-work routing in Hermes. "
            "A prepared brief, review, reply, or plan is not an external action, approval, filing, send, publish, data mutation, implementation, review, CI, or merge claim. "
            "Prepare a connector, file, coding, or human-review handoff only when the user explicitly accepts that next step; report it only from observed evidence."
        )

        for skill, (category, role, description, specialist_id, phase, harness) in expected.items():
            with self.subTest(skill=skill):
                definition = definitions[skill]
                self.assertEqual(definition.category, category)
                self.assertEqual(definition.hermes_role, role)
                self.assertEqual(definition.description, "[omh] " + description)
                self.assertEqual(definition.delegation_boundary, "retained-catalog-intent")
                self.assertEqual(primary_harness_for_skill(skill), harness)
                self.assertIn(shared_boundary, definition.handoff_policy)
                # Freeze deliberate catalog widths so source and generated projections move together.
                self.assertEqual(len(definition.triggers), expected_trigger_counts[skill])
                self.assertTrue(definition.expected_outputs)
                self.assertTrue(definition.do_not_use_when)
                self.assertIsNotNone(definition.good_example)
                self.assertIsNotNone(definition.bad_example)
                recommendation = recommend_specialist(skill, task_phase=phase)
                self.assertIsNotNone(recommendation)
                assert recommendation is not None
                self.assertEqual(recommendation["specialist"]["id"], specialist_id)
                self.assertEqual(recommendation["status"], "prepared_not_observed")
                self.assertEqual(recommendation["specialist"]["runtime_claim"], "prepared_profile_not_runtime_agent")


class ExpertQuestionCatalogTests(unittest.TestCase):
    EXPECTED_PRIMARY_INPUTS = {
        "finance-analysis": "period",
        "people-ops": "role or people-process outcome",
        "legal-compliance-review": "jurisdiction",
        "support-operations": "support case",
        "curriculum-design": "learners",
        "localization-review": "locale",
        "sales-development": "account or segment",
        "product-brief": "product evidence",
    }

    def assert_expert_question_block_rendered(self, definition: SkillDefinition, rendered: str) -> None:
        block = expert_questions_markdown(
            definition,
            limit=1 if definition.procedure_steps else None,
        )
        self.assertTrue(block, f"{definition.name} has no expert question block")
        self.assertIn(
            block,
            rendered,
            f"{definition.name} rendered output is missing its expert question block",
        )

    def test_specialist_workflows_have_catalog_owned_expert_question_metadata(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}

        for name, required_input in self.EXPECTED_PRIMARY_INPUTS.items():
            with self.subTest(name=name):
                questions = definitions[name].expert_questions
                self.assertTrue(questions, f"{name} is missing expert question metadata")
                self.assertEqual(questions[0].required_input, required_input)
                self.assertEqual(questions[0].required_input, definitions[name].required_inputs[0])
                self.assertEqual(questions[0].question_for_locale("ko"), questions[0].ko)
                self.assertEqual(questions[0].question_for_locale("ja"), questions[0].en)

    def test_validation_rejects_invalid_required_input_fixture(self) -> None:
        from omh.skills.catalog_types import ExpertQuestion
        from omh.skills.validation import _validate_skill_definition

        definition = next(item for item in builtin_definitions() if item.name == "finance-analysis")
        invalid = replace(
            definition,
            expert_questions=(
                ExpertQuestion(
                    required_input="not a declared input",
                    en="Which period?",
                    ko="어느 기간인가요?",
                ),
            ),
        )

        errors = _validate_skill_definition(invalid, {primary_harness_for_skill(invalid.name)})
        self.assertTrue(any("required_input must exactly match" in error for error in errors), errors)

    def test_validation_rejects_malformed_question_metadata(self) -> None:
        from omh.skills.catalog_types import ExpertQuestion
        from omh.skills.validation import _validate_skill_definition

        definition = next(item for item in builtin_definitions() if item.name == "finance-analysis")
        invalid_questions = (
            (
                ExpertQuestion("period", "Which period?", "어느 기간인가요?"),
                ExpertQuestion("period", "Which period?", "어느 기간인가요?"),
            ),
            (ExpertQuestion("period", "", "어느 기간인가요?"),),
            (ExpertQuestion("period", f"{'x' * 240}?", "어느 기간인가요?"),),
            (ExpertQuestion("period", "Which period? Really?", "어느 기간인가요?"),),
            (ExpertQuestion("period", "Which | period?", "어느 기간인가요?"),),
            (ExpertQuestion("period", "Which\nperiod?", "어느 기간인가요?"),),
        )

        for questions in invalid_questions:
            with self.subTest(questions=questions):
                invalid = replace(definition, expert_questions=questions)
                errors = _validate_skill_definition(invalid, {primary_harness_for_skill(invalid.name)})
                self.assertTrue(any("expert_questions" in error for error in errors), errors)

        oversized_input = "x" * 121
        invalid = replace(
            definition,
            required_inputs=(oversized_input,),
            expert_questions=(ExpertQuestion(oversized_input, "Which period?", "어느 기간인가요?"),),
        )
        errors = _validate_skill_definition(invalid, {primary_harness_for_skill(invalid.name)})
        self.assertTrue(any("required_input must be at most 120" in error for error in errors), errors)

    def test_machine_and_reference_rendering_stay_catalog_owned(self) -> None:
        payload = workflow_reference_payload()
        skills = {skill["name"]: skill for skill in payload["skills"]}
        templates = {template.name: template.content for template in builtin_skill_templates()}
        full_contracts = {
            template.skill_name: template.content
            for template in builtin_skill_reference_templates()
            if template.relative_path == "references/full-contract.md"
        }
        reference = workflow_reference_markdown()

        definitions = {definition.name: definition for definition in builtin_definitions()}
        for name in self.EXPECTED_PRIMARY_INPUTS:
            expected_payload = [
                {
                    "required_input": question.required_input,
                    "questions": {"en": question.en, "ko": question.ko},
                }
                for question in definitions[name].expert_questions
            ]
            with self.subTest(name=name):
                self.assertEqual(skills[name]["expert_questions"], expected_payload)
                self.assert_expert_question_block_rendered(
                    definitions[name],
                    templates[name] + "\n" + full_contracts.get(name, ""),
                )
                section = reference.split(f"### {name}\n", 1)[1].split("\n### ", 1)[0]
                self.assertIn(
                    "\n".join(expert_question_reference_lines(definitions[name])),
                    section,
                )

        from omh.skills import packaging
        from omh.skills.render import workflow_full_contract_reference

        definition = definitions["finance-analysis"]
        packaging._builtin_skill_templates_cached.cache_clear()
        try:
            with patch("omh.skills.render.expert_questions_markdown", return_value=""):
                mutated_templates = {
                    template.name: template.content for template in builtin_skill_templates()
                }
                mutated_contract = workflow_full_contract_reference(definition, definition.name)
            with self.assertRaisesRegex(AssertionError, "missing its expert question block"):
                self.assert_expert_question_block_rendered(
                    definition,
                    mutated_templates[definition.name] + "\n" + mutated_contract,
                )
        finally:
            packaging._builtin_skill_templates_cached.cache_clear()


if __name__ == "__main__":
    unittest.main()


class UltraperfCatalogContractTests(unittest.TestCase):
    """Wave-1 contract for the ultraperf performance loop skill."""

    def test_ultraperf_catalog_row_contract(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        self.assertIn("ultraperf", definitions)
        row = definitions["ultraperf"]
        self.assertEqual(row.category, "optimization")
        self.assertEqual(row.reasoning_demand, "heavy")
        self.assertEqual(row.quality_tier, "measurement-gated")
        joined = " ".join(row.do_not_use_when)
        # `performance-goal` retired into this skill (#1691), so a declared
        # metric starts from its baseline here rather than being handed away.
        self.assertNotIn("performance-goal", joined)
        self.assertIn("code-review", joined)
        self.assertIn("agent-evaluation", joined)
        self.assertIn(
            "settings-only change, one bounded edit that is explicitly low-risk and has a direct owner and verification path",
            joined,
        )

    def test_ultraperf_sibling_boundaries_are_reciprocal(self) -> None:
        definitions = {definition.name: definition for definition in builtin_definitions()}
        self.assertTrue(
            any("ultraperf" in entry for entry in definitions["performance-goal"].do_not_use_when),
            "performance-goal must name ultraperf in do_not_use_when",
        )
        self.assertTrue(
            any("ultraperf" in entry for entry in definitions["agent-evaluation"].do_not_use_when),
            "agent-evaluation must name ultraperf in do_not_use_when",
        )

    def test_ultraperf_is_a_workflow_engine_with_goal_execution_harness(self) -> None:
        from omh.skills.catalog_types import ULW_ENGINE_SKILL_NAMES
        self.assertIn("ultraperf", ULW_ENGINE_SKILL_NAMES)
        self.assertEqual(primary_harness_for_skill("ultraperf"), "goal-execution")


class HermesSetupHarnessContractTests(unittest.TestCase):
    """Issue #1113: the hermes-setup category owns its own harness.

    The four setup-guide skills used to inherit `primary_harness_for_skill`'s
    coding fallback, so a user enabling `morning-brief` was pointed at the
    coding pipeline. These lock the dedicated harness, the explicit mapping,
    and a category-level guard against the coding fallback returning.
    """

    HERMES_SETUP_SKILLS = ("model-setup", "parallel-tools", "websearch-setup", "morning-brief")

    def test_existing_explicit_harness_mapping_is_unchanged(self) -> None:
        """Characterization control: an unrelated explicit mapping still holds."""
        self.assertEqual(primary_harness_for_skill("visual-qa"), "visual-qa")
        self.assertEqual(primary_harness_for_skill("ai-slop-cleaner"), "coding-handling")

    def test_hermes_setup_harness_is_defined_with_the_five_step_contract(self) -> None:
        harnesses = {harness.name: harness for harness in builtin_harnesses()}
        self.assertIn("hermes-setup", harnesses)
        harness = harnesses["hermes-setup"]
        self.assertEqual(harness.quality_tier, "hermes-setup-gated")
        self.assertEqual(harness.privacy_default, "metadata_only")
        self.assertEqual(
            harness.verification,
            (
                "prerequisite_check",
                "read_only_diagnose",
                "guide",
                "diff_approved_apply",
                "verify",
            ),
        )
        self.assertEqual(
            harness.evidence_ladder,
            (
                "prerequisite_check_recorded",
                "read_only_diagnosis_recorded",
                "guidance_delivered",
                "diff_approval_recorded",
                "verification_recorded",
            ),
        )
        self.assertEqual(harness.quality_bar[: len(_HERMES_SETUP_FIVE_STEP_BAR)], _HERMES_SETUP_FIVE_STEP_BAR)
        self.assertIn("approve_config_diff", harness.wrapper_actions)
        self.assertIn("record_setup_verification", harness.wrapper_actions)

    def test_setup_skills_resolve_to_the_hermes_setup_harness(self) -> None:
        for skill in self.HERMES_SETUP_SKILLS:
            with self.subTest(skill=skill):
                self.assertEqual(primary_harness_for_skill(skill), "hermes-setup")

    def test_no_hermes_setup_skill_falls_back_to_the_coding_harness(self) -> None:
        harnesses = {harness.name for harness in builtin_harnesses()}
        setup_skills = [
            definition.name for definition in builtin_definitions() if definition.category == "hermes-setup"
        ]
        self.assertEqual(sorted(setup_skills), sorted(self.HERMES_SETUP_SKILLS))
        for name in setup_skills:
            with self.subTest(skill=name):
                harness = primary_harness_for_skill(name)
                self.assertNotEqual(
                    harness,
                    "coding-handling",
                    f"{name} is a hermes-setup skill and must not inherit the coding harness fallback",
                )
                self.assertIn(harness, harnesses)

    def test_generated_setup_skills_render_the_hermes_setup_runtime_record(self) -> None:
        templates = {template.name: template for template in builtin_skill_templates()}
        for skill in self.HERMES_SETUP_SKILLS:
            with self.subTest(skill=skill):
                content = templates[skill].content
                self.assertIn(
                    f"omh runtime record --skill {skill} --harness hermes-setup --status started",
                    content,
                )
                self.assertNotIn("--harness coding-handling", content)
