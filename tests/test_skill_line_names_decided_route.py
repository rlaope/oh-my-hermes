"""The skill line names the workflow the hook decided, first, whenever it decided one.

F7 stopped injecting the `[OMH Route Hint]` block. The hook still decides a
route (`omh_context_brief.route_hint.primary_workflow`), and the existing
"Skills that may fit" line is now the only routing text the model sees, so
that line has to carry the decision. These are the independent review's
failing inputs: direct calls, short requests, cue phrases with no lexical
match, workflows the lexical list never names, Korean / Japanese / Chinese
requests, and a purchase that must reach the spend gate. Base named every one
of them through the hint block; without this rule the line named none, or a
list without the decided skill.
"""

from __future__ import annotations

from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
import uuid

from omh.plugin_bundle.omh import skill_shortlist
from omh.plugin_bundle.omh.hooks import llm_hooks
from omh.plugin_bundle.omh.hooks.nudge_budget import reset_nudge_budget

_LINE = re.compile(r"Skills that may fit this request: (.*?)\. If one matches")

# (request, the skill the decision names) -- first turn.
DECIDED = (
    ("use ulw-plan to design the auth rewrite", "ulw-plan"),
    ("run ulw-qa on the checkout service", "ulw-qa"),
    ("run dag-ulw to split and build all 5 modules", "dag-ulw"),
    ("use omh-code-review on this diff", "omh-code-review"),
    ("omh-plan 으로 마이그레이션 계획 세워줘", "omh-plan"),
    ("/ulw-work execute the accepted plan", "ulw-work"),
    ("review this PR", "omh-code-review"),
    ("plan a refactor", "omh-plan"),
    ("review this NDA", "ulw-work"),
    ("triage these bugs", "omh-feedback-triage"),
    ("Make this a 100k-star OSS", "ulw-loop"),
    ("start ulw-loop on our benchmark score", "ulw-loop"),
    ("plan a risky database migration and auth refactor before touching any code", "omh-plan"),
    ("review this PR for correctness and security", "ulw-work"),
    ("use codex to implement the caching layer", "ulw-work"),
    ("클로드 코드로 이 기능 구현해줘", "ulw-work"),
    ("delegate this refactor to codex cli", "ulw-work"),
    ("have jev review this PR before merge", "ulw-work"),
    ("피드백인데 OMH 라우팅 설계가 잘못됐어", "omh-workflow-learning"),
    ("이 PR 코드 리뷰해줘", "omh-code-review"),
    ("このPRのコードレビューをお願いします", "ulw-work"),
    ("请帮我审查这个PR的代码和安全性", "ulw-work"),
    ("buy a $20 domain name on Namecheap with my card", "omh-spend-gate"),
)
ORDINARY = ("tell me a short joke", "thanks!", "what is a cron job?")


def _turn(message: str, *, first: bool) -> dict[str, object]:
    reset_nudge_budget()
    skill_shortlist.reset_candidate_line_state()
    with TemporaryDirectory() as tmp:
        return llm_hooks.pre_llm_call(
            omh_home=str(Path(tmp) / "omh"), user_message=message, is_first_turn=first,
            session_id=f"decided-{uuid.uuid4().hex}",
        ) or {}


def _named(result: dict[str, object]) -> list[str]:
    match = _LINE.search(str(result.get("context", "")))
    return [option.split(" (", 1)[0] for option in match.group(1).split("; ")] if match else []


def _decided(result: dict[str, object]) -> str:
    brief = result.get("omh_context_brief")
    route = brief.get("route_hint") if isinstance(brief, dict) else None
    return str(route.get("primary_workflow") or "") if isinstance(route, dict) else ""


class DecidedWorkflowIsNamedFirstTests(unittest.TestCase):
    def test_every_review_input_names_the_decided_skill_first(self) -> None:
        for message, skill in DECIDED:
            with self.subTest(message=message):
                result = _turn(message, first=True)
                self.assertTrue(_decided(result), result.get("omh_context_brief"))
                named = _named(result)
                self.assertTrue(named, result.get("context"))
                self.assertEqual(named[0], skill)
                self.assertEqual(named.count(skill), 1)
                self.assertNotIn("[OMH Route Hint]", str(result.get("context")))

    def test_a_later_turn_that_decides_names_it_too(self) -> None:
        for message, skill in DECIDED:
            with self.subTest(message=message):
                result = _turn(message, first=False)
                if _decided(result):
                    self.assertEqual(_named(result)[:1], [skill])

    def test_a_turn_with_no_decision_adds_nothing(self) -> None:
        for message in ORDINARY:
            with self.subTest(message=message):
                self.assertEqual(_turn(message, first=False), {})
                first = _turn(message, first=True)
                self.assertEqual(_decided(first), "")
                self.assertEqual(_named(first), [])


if __name__ == "__main__":
    unittest.main()
