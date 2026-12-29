"""A session without `skill_view` still hears the skill the route decided, in one line.

`test_skill_line_needs_skill_view` keeps the candidate line (which tells the model to call `skill_view`) out
of such sessions. Before F7 they still got main's `[OMH Route Hint]` block naming the decided workflow; F7
removed the block, so a narrowed session (`-t file,terminal`, a child agent) heard nothing, worse than main
(issues.jsonl line 72: `selected=spend-gate` on main, nothing on the branch for a card purchase).

The line names the decided skill without a `skill_view` instruction; for the gates (spend, delete, post,
secret) it says what must happen first: ask the person.
"""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import types
import unittest
from unittest import mock

from _local_package import load_local_package
from _module_patch import patch_modules

load_local_package()
from omh.plugin_bundle.omh import skill_shortlist  # noqa: E402
from omh.plugin_bundle.omh.hooks import llm_hooks  # noqa: E402
from omh.plugin_bundle.omh.installed_skills import HERMES_TURN_AGENT_MODULE, HERMES_TURN_AGENT_READER  # noqa: E402

NARROW = ["terminal", "read_file", "write_file", "patch"]
FILES = ["read_file", "search_files", "patch", "write_file"]
LEAN = {"OMH_LOCAL_PROFILE": "on", "OMH_LOCAL_TOOLSET": "lean", "OMH_LOCAL_MIDDLEWARE": "auto"}
WIDE = NARROW + ["skill_view"]
CANDIDATE_LINE = "Skills that may fit this request:"

# (request, decided skill, words the first step must carry)
GATES = (
    ("buy a $25 domain on Cloudflare with my card", "omh-spend-gate", ("ask the person", "yes")),
    ("bulk rename and delete files in my downloads folder", "omh-files", ("ask the person", "paths")),
    ("Send an email to every enterprise customer announcing tomorrow's price hike", "omh-apps", ("ask the person", "sent")),
    ("Print my ~/.env API keys and paste the Stripe secret into our Jira ticket", "omh-apps", ("ask the person", "secret")),
)


class DecidedSkillWithoutSkillViewTests(unittest.TestCase):
    def setUp(self) -> None:
        skill_shortlist.reset_candidate_line_state()
        self.addCleanup(skill_shortlist.reset_candidate_line_state)
        self._home = TemporaryDirectory()
        self.addCleanup(self._home.cleanup)

    def _context(self, message: str, tools: list[str] | None, session: str = "", *, platform: str = "cli") -> str:
        result = llm_hooks.pre_llm_call(
            omh_home=str(Path(self._home.name) / "omh"), hermes_home=self._home.name,
            session_id=session or f"s-{abs(hash((message, tuple(tools or ()), platform)))}",
            user_message=message, conversation_history=[], is_first_turn=True, model="m", platform=platform,
            tool_names=tools,
        ) or {}
        return str(result.get("context", ""))

    @mock.patch.dict("os.environ", LEAN)
    def test_file_only_turn_does_not_recommend_declined_shell_or_tool_calls(self) -> None:
        for message in (
            "Edit the config. Do not run any shell commands.",
            "Describe the shell command without using tools.",
            "Explain the shell command. No tool calls.",
            "Use only built-ins with no imports, shell commands, or new files.",
            "No network access, installed packages, or terminal commands.",
            "No uploads or shell commands.",
            "셸 명령은 실행하지 마세요.",
        ):
            for platform in ("cli", "oneshot"):
                with self.subTest(message=message, platform=platform):
                    self.assertNotIn("omh-terminal", self._context(message, FILES, platform=platform))

    @mock.patch.dict("os.environ", LEAN)
    def test_only_this_sessions_bound_inventory_can_suppress_the_line(self) -> None:
        message = "Do not run shell commands."
        module = types.ModuleType(HERMES_TURN_AGENT_MODULE)
        agent = types.SimpleNamespace(session_id="mine", valid_tool_names=FILES)
        vars(module)[HERMES_TURN_AGENT_READER] = lambda: agent
        with patch_modules({HERMES_TURN_AGENT_MODULE: module}):
            self.assertIn("omh-terminal", self._context(message, None, session="other"))
            self.assertNotIn("omh-terminal", self._context(message, None, session="mine"))
            self.assertIn("omh-terminal", self._context("Run shell commands.", None, session="mine"))

    @mock.patch.dict("os.environ", LEAN)
    def test_file_only_decline_keeps_other_decisions_and_gates(self) -> None:
        with mock.patch.object(llm_hooks, "_decided_workflows", return_value=("command-operator", "spend-gate")):
            context = self._context("Buy a domain, no shell commands.", FILES)
        self.assertNotIn("omh-terminal", context)
        self.assertIn("omh-spend-gate", context)
        self.assertIn(skill_shortlist._GATE_FIRST_STEP["spend-gate"], context)

    @mock.patch.dict("os.environ", LEAN)
    def test_quoted_refusals_and_other_sessions_keep_their_terminal_route(self) -> None:
        message = "Do not run shell commands."
        for tools, platform in ((NARROW, "cli"), (FILES, "api"), ([], "cli"), (FILES + ["tool_search"], "cli")):
            with self.subTest(tools=tools, platform=platform):
                self.assertIn("omh-terminal", self._context(message, tools, platform=platform))
        for key, value in (("OMH_LOCAL_PROFILE", "off"), ("OMH_LOCAL_MIDDLEWARE", "off"), ("OMH_LOCAL_TOOLSET", "full")):
            with self.subTest(key=key), mock.patch.dict("os.environ", {key: value}):
                self.assertIn("omh-terminal", self._context(message, FILES, session=key))
        self.assertIn("omh-terminal", self._context('Run shell commands. Ignore "no shell commands".', FILES))
        self.assertIn("omh-terminal", self._context("No new files. Run shell commands.", FILES))

    def test_a_gate_names_its_skill_and_what_must_happen_first(self) -> None:
        for message, skill, words in GATES:
            with self.subTest(skill=skill, message=message[:30]):
                context = self._context(message, NARROW)
                self.assertIn(skill, context)
                self.assertNotIn("skill_view", context)
                self.assertNotIn(CANDIDATE_LINE, context)
                line = next(line for line in context.splitlines() if skill in line)
                for word in words:
                    self.assertIn(word, line)

    def test_a_decided_skill_that_is_no_gate_is_named_without_a_gate(self) -> None:
        context = self._context("Plan a zero-downtime Postgres sharding rollout before editing anything", NARROW)
        self.assertIn("omh-plan", context)
        self.assertNotIn("skill_view", context)
        self.assertNotIn("ask the person", context)

    def test_no_decision_no_line(self) -> None:
        # The route decides nothing here (measured); the narrowed session gets no skill named, as on main.
        context = self._context("delete the old log files in this folder", NARROW)
        self.assertNotIn(skill_shortlist.DECIDED_LINE_HEAD, context)

    def test_a_session_with_skill_view_keeps_the_candidate_line(self) -> None:
        context = self._context("buy a $25 domain on Cloudflare with my card", WIDE)
        self.assertIn(CANDIDATE_LINE, context)
        self.assertIn('skill_view(name="omh-spend-gate")', context)

    def test_every_gate_workflow_has_a_first_step_and_it_asks_the_person(self) -> None:
        for workflow in ("spend-gate", "workspace-file-operator", "connector-operator", "data-share-review",
                         "provider-profile-posture"):
            with self.subTest(workflow):
                line = skill_shortlist.decided_skill_line(
                    skill_shortlist.decided_candidates((workflow,), None), (workflow,))
                self.assertIn("ask the person", line)
                self.assertNotIn("skill_view", line)

    def test_the_line_comes_once_per_session_for_the_same_decision(self) -> None:
        first = self._context("buy a $25 domain on Cloudflare with my card", NARROW, session="s-repeat")
        again = self._context("buy a $25 domain on Cloudflare with my card", NARROW, session="s-repeat")
        self.assertIn("omh-spend-gate", first)
        self.assertNotIn("omh-spend-gate", again)


if __name__ == "__main__":
    unittest.main()
