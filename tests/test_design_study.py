"""The installed guidance and operator query must describe the same checks."""

from __future__ import annotations

import json
import unittest

from _cli_harness import run_cli
from omh.catalogs.design_craft import CAPABILITIES, STUDIES, prepare_design_study
from omh.skills.catalog_portable import PORTABILITY_HERMES_ONLY
from omh.skills.design_color import COLOR_METHODS
from omh.skills.design_copy import COPY_METHODS
from omh.skills.design_craft import FOCUS, REFERENCE
from omh.skills.skill_record import project, skill_record


class DesignStudyTests(unittest.TestCase):
    def test_declared_tools_never_satisfy_checks(self):
        for surface in STUDIES:
            with self.subTest(surface=surface):
                text = prepare_design_study(surface, "explore")
                equipped = prepare_design_study(surface, "explore", tuple(CAPABILITIES))
                self.assertTrue(text["checks"])
                self.assertGreaterEqual(len(text["techniques"]), 2)
                self.assertEqual(text["status"], "prepared_not_observed")
                self.assertEqual(equipped["status"], text["status"])
                for missing, available in zip(text["checks"], equipped["checks"], strict=True):
                    self.assertEqual(missing["check"], available["check"])
                    self.assertEqual(missing["next_step"], "obtain_evidence")
                    self.assertTrue(missing["missing_evidence_request"])
                    self.assertEqual(available["next_step"], "inspect")
                    self.assertFalse(available["missing_evidence_request"])

    def test_no_restyling_for_fidelity_edits_or_review(self):
        for intent in ("match", "repair", "verify"):
            for surface in STUDIES:
                with self.subTest(surface=surface, intent=intent):
                    plan = prepare_design_study(surface, intent, ("pixels",))
                    self.assertEqual(plan["techniques"], [])
                    self.assertTrue(plan["checks"])

    def test_a_minimal_brief_removes_examples_without_weakening_the_checks(self):
        for surface in STUDIES:
            with self.subTest(surface=surface):
                full = prepare_design_study(surface, "explore", ("pixels",))
                reduced = prepare_design_study(surface, "explore", ("pixels",), minimal=True)
                self.assertEqual(reduced, {**full, "techniques": [], "challenge": ""})
        args = ["design", "study", "--surface", "scene", "--intent", "explore", "--minimal"]
        status, stdout, _ = run_cli([*args, "--json"])
        self.assertEqual(status, 0)
        result = json.loads(stdout)
        self.assertFalse(result["techniques"])
        self.assertEqual({check["capability"] for check in result["checks"]}, {"pixels", "interaction", "playback"})
        status, summary, _ = run_cli(args, output_json=False)
        self.assertEqual(status, 0)
        self.assertIn(result["question"], summary)
        self.assertNotIn(STUDIES["scene"].challenge, summary)
        self.assertTrue(all(item not in summary for item in STUDIES["scene"].techniques))

    def test_cli_pixel_inspection_does_not_grant_playback_or_listening(self):
        args = ["design", "study", "--surface", "motion", "--intent", "verify", "--can", "pixels"]
        status, stdout, _ = run_cli([*args, "--json"])
        self.assertEqual(status, 0)
        payload = json.loads(stdout)
        self.assertEqual(payload["schema_version"], "design_study/v1")
        self.assertEqual(
            {c["capability"]: c["next_step"] for c in payload["checks"]},
            {"pixels": "inspect", "playback": "obtain_evidence", "audio": "obtain_evidence"},
        )
        status, summary, _ = run_cli([*args, "--can", "playback"], output_json=False)
        self.assertEqual(status, 0)
        self.assertIn("listening check", summary)
        self.assertNotIn("Request a real-time playback", summary)
        self.assertIn("Prepared only", summary)

    def test_minimal_card_cli_keeps_extractive_copy_under_review(self):
        args = ["visual", "prompt-card", "--kind", "meeting", "--minimal", "Night opening pending"]
        status, stdout, _ = run_cli([*args, "--json"])
        self.assertEqual(status, 0)
        card = json.loads(stdout)
        self.assertTrue(card["requires_human_or_hermes_review"])
        self.assertEqual(card["copy_mode"], "extractive_draft")
        self.assertNotIn(card["poster_archetype_profile"]["label"], card["generation_prompt"])
        self.assertIn("Night opening pending", card["generation_prompt"])

    def test_unknown_inputs_do_not_fall_back_to_a_default(self):
        for args in (("unknown", "repair", ()), ("web", "auto", ()), ("web", "match", ("vendor",))):
            with self.subTest(args=args), self.assertRaises(ValueError):
                prepare_design_study(*args)

    def test_one_installed_skill_can_load_its_own_method(self):
        expected = {"design-orchestration", "design-quality-gate", "frontend", "img-summary", "visual-qa",
                    "accessibility-audit", "apple-design", "award-bar-score", "show-reel", "sprite-forge",
                    "materials-package", "report-package", "deliverable-package", "codebase-uml",
                    "agent-evaluation", "browser-operator", "ultraqa", "content-operator",
                    "source-finder", "research", "web-research", "curriculum-design", "idea-to-deploy"}
        self.assertLessEqual(expected, FOCUS.keys())
        self.assertEqual({surface for _, surfaces in FOCUS.values() for surface in surfaces}, set(STUDIES))
        for name, (lead, surfaces) in FOCUS.items():
            record = skill_record(name)
            for target in ("hermes", "agent-skills"):
                with self.subTest(name=name, target=target):
                    files = project(record, target)
                    if target == "agent-skills" and record.portability == PORTABILITY_HERMES_ONLY:
                        self.assertEqual(files, {})
                        continue
                    body = files[f"{record.display_name}/SKILL.md"]
                    reference = files[f"{record.display_name}/{REFERENCE}"]
                    self.assertIn(lead, body)
                    self.assertIn(REFERENCE, body)
                    self.assertIn("Retain the strongest", reference)
                    self.assertIn("actual tools", reference)
                    self.assertIn("unobserved", reference)
                    for surface in surfaces:
                        study = STUDIES[surface]
                        self.assertIn(study.challenge, reference)
                        if name in {"visual-qa", "design-quality-gate", "ultraqa", "browser-operator", "media-input-operator"}:
                            self.assertFalse(any(option in reference for option in study.techniques))
                        if name in {"frontend", "show-reel", "img-summary", "sprite-forge", "apple-design"}:
                            self.assertTrue(all(option in reference for option in study.techniques))
                        for probe in study.probes:
                            self.assertIn(probe.check, reference)
                    if name in {"design-orchestration", "skill-eval", "visual-qa"}:
                        self.assertIn("Retire any holdout", reference)
                        self.assertIn("swap order", reference)
                    if name == "frontend":
                        self.assertNotIn(STUDIES["sprite"].question, reference)

    def test_editing_methods_are_on_demand_and_review_does_not_prescribe_a_style(self):
        for name in ("frontend", "content-operator", "localization-review", "show-reel",
                     "design-quality-gate", "visual-qa", "data-analysis", "source-finder", "ai-slop-cleaner"):
            record = skill_record(name)
            for target in ("hermes", "agent-skills"):
                with self.subTest(skill=name, target=target):
                    files = project(record, target)
                    body = files[f"{record.display_name}/SKILL.md"]
                    ref = files[f"{record.display_name}/{REFERENCE}"]
                    self.assertNotIn(COPY_METHODS, body)
                    self.assertNotIn(COLOR_METHODS, body)
                    self.assertEqual(COPY_METHODS in ref, name in {
                        "frontend", "content-operator", "localization-review", "show-reel",
                    })
                    self.assertEqual(COLOR_METHODS in ref, name in {"frontend", "show-reel", "data-analysis"})
                    if name in {"visual-qa", "design-quality-gate", "ai-slop-cleaner"}:
                        self.assertIn("negation, deadlines and exceptions", ref)
                        self.assertIn("without hue", ref)
                        self.assertIn("omh design contrast", ref)
