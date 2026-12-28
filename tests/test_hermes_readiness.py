from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from _assertions import assert_contains, assert_fields
from _test_temp_root import temporary_root
from _cli_harness import run_cli

from omh.workflows.hermes_readiness import _path_registered


class SkillDirRegistrationTests(unittest.TestCase):
    """An entry is read as Hermes reads it: `${VAR}` then `~`, anchored at the home."""

    def test_a_variable_and_a_home_relative_entry_name_the_skills_directory(self) -> None:
        with TemporaryDirectory() as tmp, TemporaryDirectory() as unrelated:
            root = Path(tmp)
            home = root / "hermes"
            skills = root / "omh" / "skills"
            skills.mkdir(parents=True)
            home.mkdir()
            cwd = os.getcwd()
            os.chdir(unrelated)
            try:
                with mock.patch.dict(os.environ, {"OMH_TEST_OMH_ROOT": (root / "omh").as_posix()}):
                    self.assertTrue(_path_registered(skills, ["${OMH_TEST_OMH_ROOT}/skills"], home))
                # Relative to the home, never to this command's directory.
                self.assertTrue(_path_registered(skills, ["../omh/skills"], home))
                self.assertFalse(_path_registered(skills, ["omh/skills"], home))
            finally:
                os.chdir(cwd)


class HermesReadinessCliTests(unittest.TestCase):
    def test_reports_native_surfaces_and_omh_reinforcement(self) -> None:
        with temporary_root() as root:
            omh_home = root / ".omh"
            hermes_home = root / ".hermes"
            _write_ready_fixture(omh_home, hermes_home)

            status, stdout, stderr = run_cli(
                ["--omh-home", str(omh_home), "--hermes-home", str(hermes_home), "hermes", "readiness"],
                output_json=False,
            )

        self.assertEqual(stderr, "")
        self.assertEqual(status, 0)
        payload = json.loads(stdout)
        assert_fields(self, payload, schema_version="hermes_agent_readiness/v1", status="ready")
        self.assertEqual(payload["official_basis"]["source_repo"], "NousResearch/hermes-agent")
        self.assertIn("sessions/sessions.json", " ".join(payload["official_basis"]["stable_surfaces"]))
        surfaces = {surface["id"]: surface for surface in payload["native_surfaces"]}
        self.assertEqual(surfaces["hermes_config"]["status"], "available")
        self.assertEqual(surfaces["managed_omh_skills"]["status"], "available")
        self.assertEqual(surfaces["omh_skill_external_dir"]["status"], "available")
        self.assertEqual(surfaces["sessions_index"]["status"], "available")
        self.assertEqual(surfaces["state_db"]["status"], "available")
        self.assertEqual(surfaces["source_checkout"]["status"], "available")
        self.assertEqual(surfaces["kanban_db"]["status"], "available")
        self.assertEqual(surfaces["skill_bundles"]["status"], "available")
        self.assertEqual(surfaces["pending_skills"]["status"], "available")
        self.assertEqual(surfaces["memories_dir"]["status"], "available")
        self.assertEqual(payload["summary"]["missing_required_surfaces"], 0)
        self.assertEqual(payload["summary"]["observed_native_state_surfaces"], 2)
        self.assertIn("not proof that Hermes loaded OMH", payload["claim_boundary"])
        self.assertEqual(payload["official_basis"]["checked_at"], "2026-07-21")
        stable_surfaces_text = " ".join(payload["official_basis"]["stable_surfaces"])
        assert_contains(self, stable_surfaces_text,
            "kanban.db", "skill-bundles", "pending/skills", "memories", "auth.json", "SOUL.md",
        )

    def test_reinforcement_covers_memory_learning_loop_wiki_runtime_and_subagents(self) -> None:
        with temporary_root() as root:
            omh_home = root / ".omh"
            hermes_home = root / ".hermes"
            _write_ready_fixture(omh_home, hermes_home)

            status, stdout, stderr = run_cli(
                ["--omh-home", str(omh_home), "--hermes-home", str(hermes_home), "hermes", "readiness"],
                output_json=False,
            )

        self.assertEqual(stderr, "")
        self.assertEqual(status, 0)
        payload = json.loads(stdout)
        reinforcement = {item["id"]: item for item in payload["omh_reinforcement"]}
        self.assertTrue(
            {
                "memory_management",
                "self_improvement",
                "skill_quality_review",
                "loop_control",
                "wiki_external_knowledge",
                "runtime_observation",
                "subagent_and_handoff",
            }
            <= set(reinforcement)
        )
        for item in reinforcement.values():
            self.assertEqual(item["mapping_state"], "mapped")
            self.assertNotIn("status", item)

    def test_handles_empty_target_home_as_setup_gap(self) -> None:
        with temporary_root() as root:
            omh_home = root / ".omh"
            hermes_home = root / ".hermes"

            status, stdout, stderr = run_cli(
                ["--omh-home", str(omh_home), "--hermes-home", str(hermes_home), "hermes", "readiness"],
                output_json=False,
            )

        self.assertEqual(stderr, "")
        self.assertEqual(status, 0)
        payload = json.loads(stdout)
        assert_fields(self, payload, schema_version="hermes_agent_readiness/v1", status="needs_setup")
        surfaces = {surface["id"]: surface for surface in payload["native_surfaces"]}
        self.assertEqual(surfaces["hermes_config"]["status"], "missing")
        self.assertEqual(surfaces["managed_omh_skills"]["status"], "missing")
        actions = {action["id"] for action in payload["next_actions"]}
        self.assertTrue({"run_hermes_setup", "run_omh_setup", "observe_hermes_runtime"} <= actions)
        self.assertGreater(payload["summary"]["missing_required_surfaces"], 0)


def _write_ready_fixture(omh_home: Path, hermes_home: Path) -> None:
    managed_skill = omh_home / "skills" / "guide" / "omh-routing" / "SKILL.md"
    managed_skill.parent.mkdir(parents=True)
    managed_skill.write_text("# oh-my-hermes\n", encoding="utf-8")
    (hermes_home / "skills").mkdir(parents=True)
    (hermes_home / "optional-skills").mkdir()
    (hermes_home / "plugins").mkdir()
    (hermes_home / "sessions").mkdir()
    (hermes_home / "sessions" / "sessions.json").write_text("{}", encoding="utf-8")
    (hermes_home / "state.db").write_text("", encoding="utf-8")
    (hermes_home / ".mcp.json").write_text("{}", encoding="utf-8")
    checkout = hermes_home / "hermes-agent"
    checkout.mkdir()
    (checkout / "README.md").write_text("# Hermes Agent\n", encoding="utf-8")
    (hermes_home / "kanban.db").write_text("", encoding="utf-8")
    (hermes_home / "skill-bundles").mkdir()
    (hermes_home / "pending" / "skills").mkdir(parents=True)
    (hermes_home / "memories").mkdir()
    (hermes_home / "config.yaml").write_text(
        f"skills:\n  external_dirs:\n    - {omh_home / 'skills'}\n",
        encoding="utf-8",
    )
