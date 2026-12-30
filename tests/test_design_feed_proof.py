"""Keep the static and motion paths consistent in separately installed skills."""
from __future__ import annotations

import re
import unittest

from _assertions import assert_fields
from _cli_harness import assert_cli_clean_json, run_cli
from omh.skills.skill_record import project, skill_record


class FeedProofTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.projections = {
            target: {name: project(skill_record(name), target) for name in ("show-reel", "img-summary")}
            for target in ("hermes", "agent-skills")
        }

    def test_a_launch_proves_the_specific_claim_in_the_requested_medium(self):
        # A static brief must reach its guidance without a show-reel installation, and vice versa.
        for name, folder, page in (
            ("img-summary", "omh-image-cards", "image-loop"),
            ("show-reel", "omh-show-reel", "storyboard-and-evidence"),
        ):
            path = f"references/{page}.md"
            for target, skills in self.projections.items():
                with self.subTest(target=target, name=name):
                    files = skills[name]
                    self.assertIn(path, files[f"{folder}/SKILL.md"])
                    guide = files[f"{folder}/{path}"]
                    for link in re.findall(r"`(references/[\w-]+\.md)`", guide):
                        self.assertIn(f"{folder}/{link}", files)
            self.assertEqual(
                self.projections["hermes"][name][f"{folder}/{path}"],
                self.projections["agent-skills"][name][f"{folder}/{path}"],
            )

    def test_the_procedure_and_art_direction_share_one_placement_check(self):
        for target, skills in self.projections.items():
            with self.subTest(target=target):
                files = skills["show-reel"]
                procedure = files["omh-show-reel/references/procedure.md"]
                art = files["omh-show-reel/references/art-direction.md"]
                self.assertIn("references/art-direction.md", procedure)
                for field in ("frame_fill", "clear_space", "decorative_text", "palette_families"):
                    self.assertIn(f"`{field}`", procedure)
                    self.assertIn(f"`{field}`", art)
                self.assertIn("references/craft-design.md", art)
                self.assertIn("omh-show-reel/references/craft-design.md", files)

    def test_full_decode_and_resampled_motion_checks_are_different_evidence(self):
        for target, skills in self.projections.items():
            with self.subTest(target=target):
                files = skills["show-reel"]
                qa = files["omh-show-reel/references/render-qa-delivery.md"]
                for guide in (qa, files["omh-show-reel/references/art-direction.md"],
                              files["omh-show-reel/references/procedure.md"]):
                    self.assertIn("motion_check.py", guide)
                    self.assertRegex(guide, r"\b60\s*fps\b")
                examples = [part for part in qa.split("`")[1::2] if part.startswith("omh design cadence ")]
                self.assertEqual(len(examples), 1)
                result = assert_cli_clean_json(self, run_cli(examples[0].split()[1:], output_json=False))
                assert_fields(self, result, status="prepared_not_observed", source="encoded", target_fps=120,
                              long_interval_count=1, worst_interval_1based=3, worst_ms=25, worst_start_ms=16.67)
