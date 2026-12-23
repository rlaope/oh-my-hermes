"""A selected research route carries main's `[OMH Search]` line on the branch too.

Main appends SEARCH_HELPER_HINT after its route block when the route selects a research workflow
(`search_helper_hint`, awareness.py). F7 dropped the route block and the line went with it. In the live run
(F7.md, review-09) main's sessions tried the web 3 of 3 times, the branch's 0 of 3, and one branch answer
called uncited research complete. The line carries behaviour (keep provenance and failures), so it comes
back for exactly the requests where main shows it; its `omh_search` clause names a tool F7 deleted.
"""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import uuid

from _local_package import load_local_package

load_local_package()
from omh.plugin_bundle.omh import skill_shortlist  # noqa: E402
from omh.plugin_bundle.omh.hooks import llm_hooks  # noqa: E402
from omh.plugin_bundle.omh.hooks.nudge_budget import reset_nudge_budget  # noqa: E402

HEAD = "[OMH Search]"
RESEARCH = (
    "First research rate-limiting algorithms, then plan the Redis rollout, then review the schema",
    "Research the latest vector database benchmarks and compare the top three with sources",
)
NOT_RESEARCH = (
    "buy a $25 domain on Cloudflare with my card",
    "Fix the failing login test in auth/session.py",
    "what time is it in Seoul?",
)


def _context(message: str, home: str, session: str, first: bool = True) -> str:
    result = llm_hooks.pre_llm_call(omh_home=home, user_message=message, is_first_turn=first, platform="cli",
                                    session_id=session) or {}
    return str(result.get("context", ""))


class SearchHelperLineTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_nudge_budget()
        skill_shortlist.reset_candidate_line_state()
        self.addCleanup(skill_shortlist.reset_candidate_line_state)

    def test_research_route_carries_the_line(self) -> None:
        for message in RESEARCH:
            with self.subTest(message=message), TemporaryDirectory() as tmp:
                context = _context(message, str(Path(tmp) / "o"), f"s-{uuid.uuid4().hex}")
                self.assertIn(HEAD, context)
                self.assertIn("source/read provenance", context)

    def test_line_names_no_deleted_tool(self) -> None:
        with TemporaryDirectory() as tmp:
            context = _context(RESEARCH[0], str(Path(tmp) / "o"), f"s-{uuid.uuid4().hex}")
        line = next(part for part in context.split("\n") if part.startswith(HEAD))
        self.assertNotIn("omh_search", line)

    def test_other_requests_get_no_line(self) -> None:
        for message in NOT_RESEARCH:
            with self.subTest(message=message), TemporaryDirectory() as tmp:
                self.assertNotIn(HEAD, _context(message, str(Path(tmp) / "o"), f"s-{uuid.uuid4().hex}"))

    def test_a_session_without_skill_view_is_not_told_to_load_a_skill(self) -> None:
        with TemporaryDirectory() as tmp:
            result = llm_hooks.pre_llm_call(omh_home=str(Path(tmp) / "o"), user_message=RESEARCH[0], is_first_turn=True,
                                            platform="cli", session_id=f"s-{uuid.uuid4().hex}",
                                            tool_names=["terminal", "read_file", "write_file", "web_search"]) or {}
        context = str(result.get("context", ""))
        line = next(part for part in context.split("\n") if part.startswith(HEAD))
        self.assertNotIn("load its research skill", line)
        self.assertIn("source/read provenance", line)

    def test_a_repeated_route_in_one_session_gets_no_second_line(self) -> None:
        with TemporaryDirectory() as tmp:
            home, session = str(Path(tmp) / "o"), f"s-{uuid.uuid4().hex}"
            self.assertIn(HEAD, _context(RESEARCH[0], home, session))
            self.assertNotIn(HEAD, _context(RESEARCH[0], home, session, first=False))


if __name__ == "__main__":
    unittest.main()
