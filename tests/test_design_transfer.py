"""Challenge defaults while preserving inspection and proof boundaries."""

from __future__ import annotations

import json
import re
import shlex
import unittest

from _cli_harness import run_cli
from omh.catalogs.design_craft import INTENTS, STUDIES
from omh.skills.design_craft import FOCUS, design_study_reference
from omh.skills.skill_record import project, skill_record


class DesignTransferTests(unittest.TestCase):
    def test_every_role_has_its_own_counterexample_on_demand(self):
        self.assertTrue({"terminal-theme", "lifecycle-growth"} <= FOCUS.keys())
        for name in FOCUS:
            with self.subTest(name=name):
                record = skill_record(name)
                files = project(record, "hermes")
                body = files[f"{record.display_name}/SKILL.md"]
                self.assertIn("references/design-study.md", body)
                self.assertNotIn("omh design repetition", body)
                self.assertNotIn("omh design cadence", body)

    def test_inspectors_never_receive_a_restyling_instruction(self):
        for name in ("visual-qa", "media-input-operator", "ultraqa", "browser-operator"):
            with self.subTest(name=name):
                record = skill_record(name)
                reference = project(record, "hermes")[f"{record.display_name}/references/design-study.md"]
                self.assertIn(INTENTS["verify"], reference)
                for intent in ("explore", "match", "repair"):
                    self.assertNotIn(INTENTS[intent], reference)

    def test_feed_still_does_not_grant_video_destination_or_reader_evidence(self):
        status, out, _ = run_cli(["design", "study", "--surface", "feed", "--intent", "verify",
                                 "--can", "pixels", "--json"])
        self.assertEqual(status, 0)
        plan = json.loads(out)
        self.assertEqual(plan["techniques"], [])
        self.assertEqual({row["capability"]: row["next_step"] for row in plan["checks"]}, {
            "pixels": "inspect", "interaction": "obtain_evidence",
            "playback": "obtain_evidence", "assistive-tech": "obtain_evidence",
        })
        for name in ("img-summary", "show-reel", "content-operator", "visual-qa", "media-input-operator"):
            self.assertIn(STUDIES["feed"].question, design_study_reference(name))
        self.assertNotIn(STUDIES["feed"].question, design_study_reference("terminal-theme"))

    def test_current_reference_examples_execute_offline(self):
        commands = {
            command for name in FOCUS
            for command in re.findall(r"`(omh design [^`]+)`", design_study_reference(name))
        }
        seen = set()
        for command in sorted(commands):
            with self.subTest(command=command):
                _, *args = shlex.split(command)
                if "--json" not in args:
                    args.append("--json")
                status, out, err = run_cli(args)
                self.assertEqual(status, 0, err)
                result = json.loads(out)
                seen.add(args[1])
                if args[1] == "repetition":
                    self.assertEqual(result["eligible_family_count"], 2)
                    self.assertEqual(result["locked_pairs_excluded"], 1)
                    self.assertEqual(len(result["missing_families"]), 1)
                if args[1] == "cadence":
                    self.assertEqual(result["estimated_missed_opportunities"], 2)
        self.assertTrue({"cadence", "repetition", "contrast", "study"} <= seen)
