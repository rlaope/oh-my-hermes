"""The skill-candidate line is withheld when the session cannot call `skill_view`.

The line tells the model to load a skill with `skill_view`. A Hermes session
run with `-t file,terminal` (or a narrowed child) has no such tool, and on a
33-task coding run every task spent its first model call on
`tool_search({"queries": ["skill_view"]})`, which matched nothing. These tests
pin the three readings: tools known without `skill_view` (no line), tools known
with it (the line as before), tools unknown (the line as before).
"""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import types
import unittest

from _module_patch import patch_modules
from omh.plugin_bundle.omh import skill_shortlist
from omh.plugin_bundle.omh.hooks import llm_hooks
from omh.plugin_bundle.omh.installed_skills import (
    HERMES_TURN_AGENT_MODULE,
    HERMES_TURN_AGENT_READER,
    hermes_session_tool_names,
    session_can_load_skills,
)

# A coding request the candidate ranking admits (omh-files, omh-terminal, ...).
TASK = (
    "Rename DEFAULT_RETRY_LIMIT to MAX_RETRY_ATTEMPTS in production and tests without changing behavior. "
    "Run tests with `python -m pytest -q` and write the final machine answer as JSON to "
    "`.omh-benchmark-answer.json` in the working directory."
)
LINE = "Skills that may fit this request:"


def _hermes_with_agent(tool_names: object) -> types.ModuleType:
    module = types.ModuleType(HERMES_TURN_AGENT_MODULE)
    agent = None if tool_names is None else types.SimpleNamespace(valid_tool_names=tool_names)
    setattr(module, HERMES_TURN_AGENT_READER, lambda: agent)
    return module


class SessionToolNamesTests(unittest.TestCase):
    def test_passed_names_win(self) -> None:
        with patch_modules({HERMES_TURN_AGENT_MODULE: _hermes_with_agent({"skill_view"})}):
            self.assertEqual(hermes_session_tool_names(["terminal"]), frozenset({"terminal"}))

    def test_the_bound_agent_is_read(self) -> None:
        with patch_modules({HERMES_TURN_AGENT_MODULE: _hermes_with_agent({"terminal", "patch"})}):
            self.assertEqual(hermes_session_tool_names(), frozenset({"terminal", "patch"}))

    def test_unknown_without_hermes_without_agent_or_on_a_raising_reader(self) -> None:
        with patch_modules({HERMES_TURN_AGENT_MODULE: types.ModuleType(HERMES_TURN_AGENT_MODULE)}):
            self.assertIsNone(hermes_session_tool_names())
        with patch_modules({HERMES_TURN_AGENT_MODULE: _hermes_with_agent(None)}):
            self.assertIsNone(hermes_session_tool_names())
        broken = types.ModuleType(HERMES_TURN_AGENT_MODULE)

        def boom() -> None:
            raise RuntimeError("reader failed")

        setattr(broken, HERMES_TURN_AGENT_READER, boom)
        with patch_modules({HERMES_TURN_AGENT_MODULE: broken}):
            self.assertIsNone(hermes_session_tool_names())

    def test_only_known_tools_without_skill_view_block_the_line(self) -> None:
        self.assertTrue(session_can_load_skills(None))
        self.assertTrue(session_can_load_skills(frozenset({"skill_view", "terminal"})))
        self.assertFalse(session_can_load_skills(frozenset({"terminal", "read_file"})))
        self.assertFalse(session_can_load_skills(frozenset()))


class CandidateLineGateTests(unittest.TestCase):
    def setUp(self) -> None:
        skill_shortlist.reset_candidate_line_state()
        self._home = TemporaryDirectory()
        self.home = str(Path(self._home.name))

    def tearDown(self) -> None:
        skill_shortlist.reset_candidate_line_state()
        self._home.cleanup()

    def _context(self, session: str, **extra: object) -> str:
        result = llm_hooks.pre_llm_call(
            omh_home=self.home, session_id=session, user_message=TASK, conversation_history=[],
            is_first_turn=True, model="m", platform="cli", **extra,
        ) or {}
        return str(result.get("context", "")) if isinstance(result, dict) else str(result)

    def test_unknown_tools_keep_the_line(self) -> None:
        with patch_modules({HERMES_TURN_AGENT_MODULE: types.ModuleType(HERMES_TURN_AGENT_MODULE)}):
            self.assertIn(LINE, self._context("s-unknown"))

    def test_a_session_with_skill_view_keeps_the_line(self) -> None:
        with patch_modules({HERMES_TURN_AGENT_MODULE: _hermes_with_agent({"skill_view", "terminal"})}):
            self.assertIn(LINE, self._context("s-with"))

    def test_a_session_without_skill_view_gets_no_line(self) -> None:
        with patch_modules({HERMES_TURN_AGENT_MODULE: _hermes_with_agent({"terminal", "read_file", "patch"})}):
            context = self._context("s-without")
        self.assertNotIn(LINE, context)
        self.assertNotIn('skill_view(name="', context)

    def test_passed_tool_names_decide_over_the_bound_agent(self) -> None:
        with patch_modules({HERMES_TURN_AGENT_MODULE: _hermes_with_agent({"skill_view"})}):
            self.assertNotIn(LINE, self._context("s-passed", tool_names=["terminal"]))


if __name__ == "__main__":
    unittest.main()
