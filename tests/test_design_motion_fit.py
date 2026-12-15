"""Distribution checks for the motion recipes, independent of example values.

A successful read proves that the methods ship together. Judging motion
itself still requires the frames, timebase and final playback.
"""
from __future__ import annotations

import unittest

from _local_package import load_local_package

load_local_package()
from omh.skills.skill_record import project, skill_record


class DesignMotionFitTests(unittest.TestCase):
    def test_short_briefs_keep_required_copy_and_their_own_cut_structure(self):
        for target in ("hermes", "agent-skills"):
            with self.subTest(target=target):
                reel = project(skill_record("show-reel"), target)
                critique = project(skill_record("design-quality-gate"), target)
                for text in (
                    reel["omh-show-reel/SKILL.md"],
                    reel["omh-show-reel/references/craft-design.md"],
                    critique["omh-design-quality-gate/references/design-critique-rubric.md"],
                ):
                    self.assertIn("single-stat brand promo", text)

    def test_continuity_is_checked_against_the_brief_throughout_the_method(self):
        for target in ("hermes", "agent-skills"):
            with self.subTest(target=target):
                reel = project(skill_record("show-reel"), target)
                procedure = reel["omh-show-reel/references/procedure.md"]
                self.assertIn("continuous action", procedure)
                self.assertIn("independent portfolio pieces", procedure)

    def test_velocity_change_and_reduced_motion_require_time_based_evidence(self):
        record = skill_record("visual-qa")
        path = "omh-visual-qa/references/motion-continuity.md"
        hermes = project(record, "hermes")
        portable = project(record, "agent-skills")
        for files in (hermes, portable):
            self.assertIn("references/motion-continuity.md", files["omh-visual-qa/SKILL.md"])
        self.assertEqual(hermes[path], portable[path])
        for concept in ("change in velocity", "net impulse", "not_observed", "prefers-reduced-motion: reduce"):
            self.assertIn(concept, " ".join(hermes[path].split()))
