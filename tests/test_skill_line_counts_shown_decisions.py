"""The repeat guard counts the decided skills the line really shows, not the ones the route named.

`claim_candidate_line(..., decided=N)` keys a session's last line on its labels and how many of them the route
decided (`59db3e387`). With `skill_view`, the hook passed `len(decided_workflows)`: a decided workflow that is not
installed (or not in the catalog) is dropped from the line but still counted, so the same visible line, shown again
after such a decision, reads as new and repeats. The narrow branch already counts the shown ones.
"""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock
import uuid

from _local_package import load_local_package

load_local_package()
from omh.plugin_bundle.omh import skill_shortlist  # noqa: E402
from omh.plugin_bundle.omh.hooks import llm_hooks  # noqa: E402
from omh.plugin_bundle.omh.hooks.nudge_budget import reset_nudge_budget  # noqa: E402

LINE = "Skills that may fit this request:"
WIDE = ["terminal", "read_file", "write_file", "skill_view"]
# A plain word match the lexical ranking names, with no route decision of its own.
MESSAGE = "clean up the messy AI-generated code in this module, it is full of slop"


class DecidedCountTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_nudge_budget()
        skill_shortlist.reset_candidate_line_state()
        self.addCleanup(skill_shortlist.reset_candidate_line_state)

    def _turn(self, home: str, session: str, first: bool, decided: tuple[str, ...]) -> str:
        with mock.patch.object(llm_hooks, "_decided_workflows", return_value=decided):
            result = llm_hooks.pre_llm_call(omh_home=home, user_message=MESSAGE, is_first_turn=first, platform="cli",
                                            session_id=session, tool_names=WIDE) or {}
        return str(result.get("context", ""))

    def test_an_unshown_decision_does_not_repeat_the_same_line(self) -> None:
        with TemporaryDirectory() as tmp:
            home, session = str(Path(tmp) / "o"), f"s-{uuid.uuid4().hex}"
            first = self._turn(home, session, True, ())
            self.assertIn(LINE, first)
            # The route now decides a workflow this home has no skill for: the line would show the same labels.
            second = self._turn(home, session, False, ("omh-no-such-installed-skill",))
            self.assertNotIn(LINE, second)


if __name__ == "__main__":
    unittest.main()
