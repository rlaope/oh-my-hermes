"""Check the references and runnable examples in both skill projections offline."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shlex
import unittest

from _cli_harness import run_cli
from omh.skills.design_craft import INTERACTION_REFERENCE, interaction_reference
from omh.skills.frontend_editorial_layout_reference import editorial_layout_reference
from omh.skills.frontend_toolkit.scripts import phone_check
from omh.skills.skill_record import project, skill_record


class AdaptiveDesignTests(unittest.TestCase):
    def test_narrow_comparison_is_distinct_from_reading_and_literal_image_edits(self):
        record = skill_record("frontend")
        for target in ("hermes", "agent-skills"):
            with self.subTest(target=target):
                files = project(record, target)
                layout = files[f"{record.display_name}/references/editorial-layout.md"]
                self.assertEqual(layout, editorial_layout_reference())
                links = re.findall(r"`(references/[^`]+\.md)`", layout)
                self.assertIn("references/mobile-density-gate.md", links)
                for link in links:
                    self.assertIn(f"{record.display_name}/{link}", files)

    def test_density_uses_task_content_and_surfaces_obstruction_inside_the_limit(self):
        record = skill_record("frontend")
        path = "references/mobile-density-gate.md"
        producer = next(ref.content for ref in record.references() if ref.relative_path == path)
        for target in ("hermes", "agent-skills"):
            with self.subTest(target=target):
                files = project(record, target)
                gate = files[f"{record.display_name}/{path}"]
                self.assertEqual(gate, producer)
                script = files[f"{record.display_name}/toolkit/scripts/phone_check.py"]
                self.assertEqual(script, Path(phone_check.__file__).read_text(encoding="utf-8"))
                options = re.findall(r"`(--[^`]+)`", gate)
                self.assertTrue(options)
                for example in options:
                    args = phone_check.parser().parse_args(["https://example.invalid", *shlex.split(example)])
                    phone_check.validate(args)
                    self.assertTrue(args.data)
                    self.assertNotEqual(args.data, phone_check.DEFAULT_DATA_SELECTOR)
                    profile = phone_check.emulation(args)
                    self.assertIn(f"{profile['width']}x{profile['height']}", gate)

    def test_optional_effects_keep_one_action_and_distinguish_timing_from_presentation(self):
        commands = set()
        for skill in ("frontend", "apple-design", "decision-prototype"):
            record = skill_record(skill)
            for target in ("hermes", "agent-skills"):
                with self.subTest(skill=skill, target=target):
                    methods = project(record, target)[f"{record.display_name}/{INTERACTION_REFERENCE}"]
                    self.assertEqual(methods, interaction_reference(skill))
                    examples = re.findall(r"`omh (design study [^`]+)`", methods)
                    self.assertTrue(examples)
                    commands.update(examples)
        for example in commands:
            with self.subTest(example=example):
                status, stdout, stderr = run_cli(shlex.split(example))
                self.assertEqual(status, 0, stderr)
                plan = json.loads(stdout)
                self.assertEqual(plan["status"], "prepared_not_observed")
                checks = {check["capability"]: check["next_step"] for check in plan["checks"]}
                self.assertEqual(checks["interaction"], "obtain_evidence")
