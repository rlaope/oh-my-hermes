"""The skill line keeps what the route decided beyond its first skill, and an earlier turn cannot silence it.

F7's line put the decided workflow first and then cut the lexical list to two,
so the route's further hints (a second workflow main named in its block) were
dropped and the third lexical candidate was pushed out. Separately, a session
that had been shown a lexical line with the same skills was shown nothing when
a later turn newly decided that skill: the line's repeat guard did not know the
turn carried a decision. These inputs are the final review's (`review-kits/F7.md`,
"Final review (23f3f0596)"): the five requests that got worse, and the two-turn
repro.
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

# (request, skills main named in its route block, the lexical skill main listed third that must stay)
FURTHER = (
    ("Walk me through the FlashAttention-3 paper and explain how warp specialization works",
     ("omh-paper-learning", "ulw-research"), ""),
    ("First research rate-limiting algorithms, then plan the Redis rollout, then review the schema",
     ("ulw-research", "ulw-work"), "omh-backend"),
    ("이번에 올린 인증 미들웨어 PR 머지 전에 버그랑 보안 취약점 리뷰해줘",
     ("omh-feedback-triage", "ulw-work"), ""),
    ("우리 검색 엔진 정확도를 업계 최고 수준으로 끌어올릴 때까지 계속 개선해보자",
     ("ulw-loop", "omh-web-research"), ""),
    ("첨부한 140쪽 보안 감사 보고서 PDF 끝까지 빠짐없이 읽고 조치 항목 뽑아줘",
     ("omh-paper-learning",), "omh-long-document-reading"),
)


def _named(context: str) -> list[str]:
    match = _LINE.search(context)
    return [option.split(" (", 1)[0] for option in match.group(1).split("; ")] if match else []


class _Turns:
    def __init__(self) -> None:
        reset_nudge_budget()
        skill_shortlist.reset_candidate_line_state()
        self._tmp = TemporaryDirectory()
        self.home = str(Path(self._tmp.name) / "omh")
        self.session = f"further-{uuid.uuid4().hex}"
        self.history: list[dict[str, str]] = []

    def say(self, message: str) -> str:
        result = llm_hooks.pre_llm_call(
            omh_home=self.home, user_message=message, is_first_turn=not self.history,
            session_id=self.session, conversation_history=list(self.history),
        ) or {}
        context = str(result.get("context", ""))
        self.history += [{"role": "user", "content": message}, {"role": "assistant", "content": "ok"}]
        return context

    def close(self) -> None:
        self._tmp.cleanup()

    def __enter__(self) -> "_Turns":
        return self

    def __exit__(self, *exc: object) -> None:
        self._tmp.cleanup()


class FurtherHintsTests(unittest.TestCase):
    def test_the_routes_further_hints_follow_the_first_skill(self) -> None:
        for message, decided, _ in FURTHER:
            with self.subTest(message=message):
                turns = _Turns()
                try:
                    named = _named(turns.say(message))
                finally:
                    turns.close()
                self.assertEqual(tuple(named[: len(decided)]), decided)

    def test_the_lexical_list_main_showed_is_not_pushed_out(self) -> None:
        for message, _, kept in FURTHER:
            if not kept:
                continue
            with self.subTest(message=message):
                turns = _Turns()
                try:
                    named = _named(turns.say(message))
                finally:
                    turns.close()
                self.assertIn(kept, named)


class EarlierLineDoesNotSilenceTests(unittest.TestCase):
    def test_a_skill_newly_decided_is_named_after_a_lexical_line_with_the_same_skill(self) -> None:
        turns = _Turns()
        try:
            first = turns.say("Make this repo a 50k-star open source project")
            second = turns.say("Make this a 100k-star OSS")
        finally:
            turns.close()
        self.assertEqual(_named(first), ["ulw-loop"])
        self.assertEqual(_named(second)[:1], ["ulw-loop"])

    def test_the_same_decision_twice_is_still_named_once(self) -> None:
        turns = _Turns()
        try:
            first = turns.say("Make this a 100k-star OSS")
            second = turns.say("Make this a 100k-star OSS")
        finally:
            turns.close()
        self.assertEqual(_named(first)[:1], ["ulw-loop"])
        self.assertEqual(_named(second), [])


if __name__ == "__main__":
    unittest.main()
