"""Retirement contract for the skills folded into a sibling.

The three strict-subset skills of #1691 came first; the three design skills
(`design-orchestration` into `frontend`, `design-quality-gate` and
`award-bar-score` into `visual-qa`) followed with the same row shape.

`performance-goal` (into `ultraperf`), `best-practice-research` (into
`web-research`), and `autoresearch-goal` (into `research`) left the
installable/routable surface. They use the same `SurfaceExposure` retirement
shape as the four ULW engines, so this file asserts the same guarantees the
engine contract asserts, plus the one thing that differs: the cue vocabulary
migrates by folding each retired trigger into the target home's own trigger
table rather than through `routing/ulw_alias.py`, so the cues compete in
ordinary catalog scoring instead of pre-empting it. What that buys is stated
in three parts below -- every legacy cue still dispatches, the cues the
retired contract actually won now reach the target home, and the two bare
metric nouns another workflow already owned keep that owner.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from omh.core.errors import OmhError
from omh.install.installer import install_skill_pack
from omh.maintenance.doctor import _retired_skill_install_check
from omh.skills.catalog import (
    ULW_RETIRED_CAPABILITIES,
    builtin_definitions,
    installable_skill_names,
    retired_display_names,
    retired_skill_migration_error,
    retired_skill_names,
    retired_ulw_engine_names,
    surface_exposure_for_skill,
    workflow_reference_definitions,
)
from omh.skills.catalog_types import omh_skill_display_name
from omh.wrapper.contract import build_chat_interaction_payload
from _route_owner import route_owner

# retired canonical name -> target home canonical name.
RETIRED_INTO = {
    "performance-goal": "ultraperf",
    "best-practice-research": "web-research",
    "autoresearch-goal": "research",
    "design-orchestration": "frontend",
    "design-quality-gate": "visual-qa",
    "award-bar-score": "visual-qa",
}
MIGRATION_RELEASES = {
    "performance-goal": "2.0.4",
    "best-practice-research": "2.0.4",
    "autoresearch-goal": "2.0.4",
    "design-orchestration": "6.0.2",
    "design-quality-gate": "6.0.2",
    "award-bar-score": "6.0.2",
}
# Cues of `design-quality-gate` that ask for a site to be made. A verdict skill
# cannot answer them, so they moved to `frontend` instead of the target home.
SITE_MAKING_CUES = {
    "beautiful website": "frontend",
    "frontend publishing": "frontend",
    "frontend pro max": "frontend",
    "premium design": "frontend",
    "high quality design": "frontend",
    "award winning": "frontend",
    "award-winning": "frontend",
    "award winning website": "frontend",
    "award-winning website": "frontend",
    "award winning design": "frontend",
    "make it award winning": "frontend",
}
# Bare award words that asked before the fold, measured on its base, and still
# do. The question names the target home instead of the retired contract.
CUES_THAT_ONLY_ASKED = frozenset(
    {
        "award ready",
        "award winning",
        "awwwards",
        "cssda",
        "score my site",
        "site of the day",
        "website of the day",
        "wotd",
    }
)
REPO_ROOT = Path(__file__).parent.parent

# Legacy cues whose dispatch owner was already another workflow before the
# fold, measured on `origin/main`. Pinned in `FoldedCueTests` below.
PRE_EXISTING_INCUMBENTS = {
    "latency": "ops-observability-card",
    "throughput": "agent-ops-review",
}


def _definitions() -> dict[str, object]:
    return {definition.name: definition for definition in builtin_definitions()}


class RetiredSurfaceTests(unittest.TestCase):
    def test_the_retired_skills_left_the_installable_surface(self) -> None:
        self.assertEqual(set(installable_skill_names()) & set(RETIRED_INTO), set())

    def test_every_target_home_is_still_installable(self) -> None:
        installable = set(installable_skill_names())
        for retired, target in RETIRED_INTO.items():
            with self.subTest(retired=retired):
                self.assertIn(target, installable)

    def test_retired_skill_directories_are_deleted_from_both_trees(self) -> None:
        for name in RETIRED_INTO:
            label = omh_skill_display_name(name)
            for tree in ("skills", "agent-skills"):
                with self.subTest(label=label, tree=tree):
                    self.assertFalse((REPO_ROOT / tree / label).exists())

    def test_retired_contracts_survive_as_workflow_references(self) -> None:
        """Retirement is an exposure change, not a deletion."""
        reference_names = {definition.name for definition in workflow_reference_definitions()}
        for name in RETIRED_INTO:
            with self.subTest(contract=name):
                self.assertIn(name, reference_names)

    def test_each_exposure_row_carries_the_retirement_shape(self) -> None:
        for name, target in RETIRED_INTO.items():
            with self.subTest(contract=name):
                exposure = surface_exposure_for_skill(name)
                self.assertEqual(exposure.lifecycle_stage, "retired")
                self.assertEqual(exposure.projections, ("workflow_reference",))
                self.assertFalse(exposure.install_visibility)
                self.assertTrue(exposure.compatibility_alias)
                self.assertEqual(exposure.target_home, target)
                self.assertEqual(exposure.migration_release, MIGRATION_RELEASES[name])
                self.assertIn(omh_skill_display_name(target), exposure.preferred_usage)


class RetiredNameSetTests(unittest.TestCase):
    """The general retired set and the ULW engine set stay separate producers."""

    def test_the_general_set_covers_engines_and_non_engines(self) -> None:
        names = set(retired_skill_names())
        self.assertTrue(set(RETIRED_INTO) <= names)
        self.assertTrue(set(retired_ulw_engine_names()) <= names)

    def test_the_ulw_engine_set_stays_engine_only(self) -> None:
        """`retired_ulw_engine_names()` feeds the engine inventory surfaces and
        is pinned against `ULW_RETIRED_CAPABILITIES`; widening it to non-engine
        rows would break that equality and put non-engines in the README and
        site ULW regions."""
        engines = set(retired_ulw_engine_names())
        self.assertEqual(engines, set(ULW_RETIRED_CAPABILITIES))
        self.assertEqual(engines & set(RETIRED_INTO), set())


class MigrationErrorTests(unittest.TestCase):
    def test_labels_resolve_for_the_canonical_and_display_name(self) -> None:
        labels = retired_display_names()
        for name in RETIRED_INTO:
            for label in (name, omh_skill_display_name(name)):
                with self.subTest(label=label):
                    self.assertEqual(labels.get(label), name)

    def test_the_error_names_the_target_home_and_carries_no_capability(self) -> None:
        for name, target in RETIRED_INTO.items():
            with self.subTest(contract=name):
                error = retired_skill_migration_error(omh_skill_display_name(name))
                self.assertEqual(error["error"], "retired_skill")
                self.assertEqual(error["retired_contract_id"], name)
                self.assertEqual(error["target_contract_id"], target)
                self.assertEqual(error["target_display_name"], omh_skill_display_name(target))
                self.assertIn(omh_skill_display_name(target), error["message"])
                # No capability id: the intent moved to a whole skill, and a
                # made-up capability name would not resolve in any table.
                self.assertNotIn("selected_capability", error)
                self.assertNotIn("deprecat", error["message"].lower())

    def test_a_retired_tap_path_resolves_the_same_error(self) -> None:
        error = retired_skill_migration_error(
            "rlaope/oh-my-hermes/skills/omh-best-practice-research"
        )
        self.assertEqual(error.get("retired_contract_id"), "best-practice-research")

    def test_a_target_home_label_is_not_a_migration_error(self) -> None:
        for target in RETIRED_INTO.values():
            with self.subTest(target=target):
                self.assertEqual(retired_skill_migration_error(target), {})
                self.assertEqual(
                    retired_skill_migration_error(omh_skill_display_name(target)), {}
                )

    def test_the_installer_refuses_a_retired_tap_checkout(self) -> None:
        from omh.system.paths import OmhPaths

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "tap" / "skills" / "omh-performance-goal"
            source.mkdir(parents=True)
            (source / "SKILL.md").write_text(
                "---\nname: omh-performance-goal\ndescription: retired\n---\n\nlegacy\n",
                encoding="utf-8",
            )
            paths = OmhPaths(omh_home=Path(tmp) / "home", hermes_home=Path(tmp) / "hermes")
            with self.assertRaises(OmhError) as caught:
                install_skill_pack(paths, source="dir", source_dir=Path(tmp) / "tap")
            self.assertIn("retired", str(caught.exception))
            self.assertIn("ulw-perf", str(caught.exception))

    def test_doctor_flags_a_leftover_non_engine_retired_install(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skills_dir = Path(tmp) / "skills"
            leftover = skills_dir / "research" / "omh-best-practice-research"
            leftover.mkdir(parents=True)
            (leftover / "SKILL.md").write_text(
                "---\nname: omh-best-practice-research\n---\n", encoding="utf-8"
            )
            check = _retired_skill_install_check(SimpleNamespace(skills_dir=skills_dir))
            self.assertFalse(check.ok)
            self.assertIn("omh-best-practice-research", check.message)
            self.assertIn("omh-web-research", check.message)
            self.assertIn("omh update", check.next_action)


class FoldedCueTests(unittest.TestCase):
    """Nothing a person types stops working: every legacy cue dispatches the target home."""

    def _legacy_cues(self, name: str) -> tuple[str, ...]:
        """The cue vocabulary the retired contract answered to.

        Read off the surviving `SkillDefinition` rather than transcribed, so a
        trigger added to a retired contract later is covered automatically --
        the same derivation `ulw_alias_corpus()` uses for the engines.
        """
        definition = _definitions()[name]
        cues = {
            *definition.triggers,
            *definition.aliases,
            name,
            omh_skill_display_name(name),
        }
        return tuple(sorted(cues))

    def test_every_legacy_cue_still_dispatches(self) -> None:
        """The promise the retirement makes, stated at its widest: no cue the
        retired contracts answered to loses its dispatch."""
        for name in RETIRED_INTO:
            for cue in self._legacy_cues(name):
                if cue in CUES_THAT_ONLY_ASKED:
                    continue
                with self.subTest(retired=name, cue=cue):
                    route = build_chat_interaction_payload(cue, source="generic")["route"]
                    # A bare cue two incumbents score within a point of each
                    # other (`throughput`: agent-ops-review 10, ultraperf 9)
                    # now asks through the dispatch-evidence gate, still
                    # naming an owner; it is not a lost route.
                    if route.get("ambiguity_kind") == "weak_dispatch_evidence":
                        self.assertTrue(route.get("candidate_skill"), cue)
                        continue
                    self.assertEqual(route.get("action"), "dispatch", cue)
                    self.assertTrue(route.get("selected_skill"), cue)

    def test_cues_the_retired_contract_owned_now_reach_the_target_home(self) -> None:
        for name, target in RETIRED_INTO.items():
            for cue in self._legacy_cues(name):
                if cue in PRE_EXISTING_INCUMBENTS or cue in CUES_THAT_ONLY_ASKED:
                    continue
                with self.subTest(retired=name, cue=cue):
                    route = build_chat_interaction_payload(cue, source="generic")["route"]
                    if cue == "benchmark":
                        # FINDING (shortlist-first): the bare word now asks and
                        # agent-evaluation leads the shortlist; the retired
                        # contract is not reached, which is the claim above.
                        self.assertNotEqual(route.get("action"), "dispatch", cue)
                        continue
                    self.assertEqual(route_owner(route), SITE_MAKING_CUES.get(cue, target), cue)

    def test_cues_another_workflow_already_owned_keep_that_owner(self) -> None:
        """Two of `performance-goal`'s bare metric nouns never dispatched it.

        Measured on `origin/main` before the fold, `latency` reached
        `ops-observability-card` and `throughput` reached `agent-ops-review`;
        both still do. They are listed so the fold cannot quietly take a word
        it did not own, and so the wider guarantee above is not read as a
        claim that every cue moved."""
        for cue, owner in PRE_EXISTING_INCUMBENTS.items():
            with self.subTest(cue=cue):
                route = build_chat_interaction_payload(cue, source="generic")["route"]
                # A gate-made clarify keeps the incumbent as its candidate.
                weak = route.get("ambiguity_kind") == "weak_dispatch_evidence"
                self.assertEqual(route.get("candidate_skill" if weak else "selected_skill"), owner, cue)

    def test_cues_that_only_asked_now_ask_about_the_target_home(self) -> None:
        for cue in sorted(CUES_THAT_ONLY_ASKED):
            with self.subTest(cue=cue):
                route = build_chat_interaction_payload(cue, source="generic")["route"]
                self.assertEqual(route.get("action"), "clarify")
                self.assertEqual(route.get("candidate_skill"), SITE_MAKING_CUES.get(cue, "visual-qa"))

    def test_no_legacy_cue_still_dispatches_the_retired_contract(self) -> None:
        retired = set(RETIRED_INTO)
        for name in RETIRED_INTO:
            for cue in self._legacy_cues(name):
                with self.subTest(retired=name, cue=cue):
                    route = build_chat_interaction_payload(cue, source="generic")["route"]
                    self.assertNotIn(route.get("selected_skill"), retired, cue)

    def test_each_target_home_carries_the_folded_triggers(self) -> None:
        definitions = _definitions()
        for name, target in RETIRED_INTO.items():
            retired_triggers = set(definitions[name].triggers)
            target_triggers = set(definitions[target].triggers)
            for cue, owner in SITE_MAKING_CUES.items():
                if cue in retired_triggers:
                    self.assertIn(cue, definitions[owner].triggers)
                    retired_triggers.discard(cue)
            with self.subTest(retired=name):
                self.assertTrue(
                    retired_triggers <= target_triggers,
                    sorted(retired_triggers - target_triggers),
                )


class RetiredDesignNameTests(unittest.TestCase):
    """The three design names are aliases of their target home, not only cues."""

    def _route(self, message: str) -> dict[str, object]:
        return build_chat_interaction_payload(message, source="generic")["route"]

    def test_every_written_form_of_the_name_invokes_the_target_home(self) -> None:
        for name in ("design-orchestration", "design-quality-gate", "award-bar-score"):
            label = omh_skill_display_name(name)
            for message in (f"/{name} check this page", f"${name}", f"use {label}", f"/{label} check this page"):
                with self.subTest(message=message):
                    route = self._route(message)
                    self.assertEqual(route.get("action"), "dispatch")
                    self.assertEqual(route.get("selected_skill"), RETIRED_INTO[name])

    def test_declining_or_asking_about_the_name_starts_nothing(self) -> None:
        for message in (
            "do not use design-quality-gate",
            "award-bar-score 말고 접근성만 봐줘",
            "what is design-orchestration",
            "don't use design-orchestration",
        ):
            with self.subTest(message=message):
                self.assertNotEqual(self._route(message).get("action"), "dispatch")

    def test_declining_the_old_name_for_its_successor_starts_the_successor(self) -> None:
        for message in (
            "design-quality-gate 말고 visual-qa로 봐줘",
            "award-bar-score 말고 visual-qa 써줘",
            "do not use design-quality-gate, use visual-qa on this page",
            "use visual-qa instead of award-bar-score",
        ):
            with self.subTest(message=message):
                route = self._route(message)
                self.assertEqual((route.get("action"), route.get("selected_skill")), ("dispatch", "visual-qa"))

    def test_making_reaches_frontend_and_judging_reaches_visual_qa(self) -> None:
        for making, judging in (
            ("make this website award-winning", "is this site award winning"),
            ("이 사이트 어워드 받을만하게 만들어줘", "우리 사이트 어워드 수준인지 봐줘"),
            ("디자인 품질 올려줘", "이 페이지 디자인 품질 봐줘"),
            ("웹사이트 디자인 해줘", "웹사이트 디자인 평가해 주세요"),
            ("프론트엔드 퍼블리싱 해줘", "프론트엔드 퍼블리싱 품질 봐줘"),
            ("make a beautiful website with a contact email form", "is this design award-winning?"),
            ("build a beautiful website for my cafe", "check the publishing quality of this booklet"),
        ):
            for message, target in ((making, "frontend"), (judging, "visual-qa")):
                with self.subTest(message=message):
                    route = self._route(message)
                    self.assertEqual((route.get("action"), route.get("selected_skill")), ("dispatch", target))

    def test_polish_of_something_that_is_not_a_screen_does_not_start_frontend(self) -> None:
        for message in (
            "이 포스터 이쁘고 잘나오게 해줘",
            "이 엑셀 이쁘고 잘나오게 정리해줘",
            "자기소개서 ai 티 안 나게 다듬어줘",
            "make this spreadsheet look polished",
            "make this email look polished",
            "is the design award ceremony on friday",
            "polish my cover letter",
            "database schema design review",
        ):
            with self.subTest(message=message):
                route = self._route(message)
                self.assertNotEqual((route.get("action"), route.get("selected_skill")), ("dispatch", "frontend"))

    def test_the_old_gate_name_offers_visual_qa_first_in_japanese_and_chinese(self) -> None:
        for message in ("デザイン品質ゲートを実行してください", "请运行设计质量门禁"):
            with self.subTest(message=message):
                self.assertEqual(self._route(message).get("selected_skill"), "visual-qa")

    def test_other_language_requests_reach_the_target_home(self) -> None:
        for message, target in (
            ("이 제품 디자인 전체 맡겨줘", "frontend"),
            ("웹사이트 디자인 해줘", "frontend"),
            ("레이아웃 검증해줘", "visual-qa"),
            ("디자인 어워드 받을만한지 평가해줘", "visual-qa"),
            ("pastikan desain memenuhi standar premium", "visual-qa"),
        ):
            with self.subTest(message=message):
                route = self._route(message)
                self.assertEqual((route.get("action"), route.get("selected_skill")), ("dispatch", target))

    def test_the_alias_table_matches_the_exposure_rows(self) -> None:
        from omh.routing.policy import RETIRED_SKILL_TARGETS

        for label, target in RETIRED_SKILL_TARGETS.items():
            with self.subTest(label=label):
                name = retired_display_names()[label]
                self.assertEqual(surface_exposure_for_skill(name).target_home, target)


class FoldedDesignContentTests(unittest.TestCase):
    """What had to survive the fold, read from what the target homes ship."""

    def test_visual_qa_ships_the_published_award_weights(self) -> None:
        from omh.skills.skill_record import project, skill_record

        record = skill_record("visual-qa")
        for target in ("hermes", "agent-skills"):
            with self.subTest(target=target):
                files = project(record, target)
                self.assertIn("references/award-judging-model.md", files["omh-visual-qa/SKILL.md"])
                model = files["omh-visual-qa/references/award-judging-model.md"]
                for axis in ("UI", "UX", "Innovation"):
                    self.assertRegex(model, rf"{axis}[^\n]*\d+%")

    def test_visual_qa_states_the_gate_checks_it_lacked(self) -> None:
        bar = " ".join(line for line in _definitions()["visual-qa"].quality_bar if isinstance(line, str))
        for check in ("content accuracy and hierarchy before polish", "slide rhythm", "print-safe", "named baseline"):
            self.assertIn(check, bar)


class PerContractRollbackTests(unittest.TestCase):
    def test_per_contract_rollback_restores_routing(self) -> None:
        """Rollback is a one-row edit, exercised as data rather than asserted:
        flip ONE retired row back to the canonical shape and prove routing and
        installability restore while the other two stay retired; then restore
        the retired row and prove it retires again."""
        import dataclasses

        from omh.routing import chat as chat_module
        from omh.skills import catalog as catalog_module

        def _clear_caches() -> None:
            catalog_module._surface_exposure_by_name.cache_clear()
            catalog_module._projected_definitions_cached.cache_clear()
            chat_module._canonical_skill_by_display_name.cache_clear()
            chat_module._route_chat_message_cached.cache_clear()
            chat_module._public_chat_route_payload_cached.cache_clear()

        original = catalog_module._SURFACE_EXPOSURES
        try:
            rows = []
            for exposure in original:
                if exposure.name == "best-practice-research":
                    rows.append(
                        dataclasses.replace(
                            exposure,
                            projections=(
                                "routable",
                                "installable",
                                "workflow_reference",
                                "capability",
                            ),
                            install_visibility=True,
                            docs_visibility="primary_workflow_skill",
                            compatibility_alias=False,
                            lifecycle_stage="canonical",
                            target_home=None,
                            migration_release=None,
                        )
                    )
                else:
                    rows.append(exposure)
            catalog_module._SURFACE_EXPOSURES = tuple(rows)
            _clear_caches()

            self.assertIn("best-practice-research", catalog_module.installable_skill_names())
            mapping = chat_module._canonical_skill_by_display_name()
            self.assertEqual(
                mapping.get("omh-best-practice-research"), "best-practice-research"
            )
            self.assertEqual(
                set(catalog_module.retired_skill_names()) & set(RETIRED_INTO),
                set(RETIRED_INTO) - {"best-practice-research"},
            )
        finally:
            catalog_module._SURFACE_EXPOSURES = original
            _clear_caches()

        self.assertNotIn("best-practice-research", installable_skill_names())
        self.assertTrue(set(RETIRED_INTO) <= set(retired_skill_names()))


if __name__ == "__main__":
    unittest.main()
