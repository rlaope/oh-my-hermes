from __future__ import annotations

import json
import unittest

from omh.plugin_bundle.omh import compaction_work_state, pr_delivery_gate
from omh.plugin_bundle.omh.hooks import ecosystem_hooks

from test_narrowing_banner import NAMES, NotesCase, tools

RESET = "[OMH post-compaction state reset]"


class ResetTests(NotesCase):
    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(ecosystem_hooks.reset_ecosystem_state)

    def ask(self, turn_id: str = "turn-1", session: str = "s1", text: str = "go on") -> str:
        sent = self.send({"messages": [{"role": "user", "content": text}], "tools": tools(*NAMES)}, turn_id=turn_id, session=session)
        return json.dumps(sent["messages"], ensure_ascii=False)

    def test_the_first_request_after_a_compaction_says_what_holds_now_and_only_that_one(self) -> None:
        self.turn()
        self.assertNotIn(RESET, self.ask())
        ecosystem_hooks.post_compaction(session_id="s1", kind="summarize", reason="threshold")
        first = self.ask()
        self.assertEqual(first.count(RESET), 1)
        self.assertIn("EXPIRED TURN STATE — re-check live", first)
        self.assertIn("mode=attended, bound_perennial=skill_view,tool_call, pr_delivery_grant=off.", first)
        self.assertIn("[OMH narrow]", first)
        self.assertNotIn(RESET, self.ask())

    def test_it_reaches_a_turn_omh_does_not_govern(self) -> None:
        ecosystem_hooks.post_compaction(session_id="s1")
        self.assertIn(RESET, self.ask(turn_id="worker-turn"))

    def test_an_automated_turn_is_named_unattended(self) -> None:
        self.turn(persons=False)
        ecosystem_hooks.post_compaction(session_id="s1")
        self.assertIn("mode=unattended", self.ask())

    def test_a_new_session_id_takes_the_latch_with_it(self) -> None:
        self.turn()
        ecosystem_hooks.post_compaction(session_id="old")
        ecosystem_hooks.post_compaction(session_id="new", old_session_id="old", kind="rotate")
        self.assertNotIn(RESET, self.ask(session="old"))
        self.assertNotIn(RESET, self.ask(session="another"))
        self.assertIn(RESET, self.ask(session="new"))

    def test_the_latch_waits_for_a_request_that_can_carry_the_line(self) -> None:
        ecosystem_hooks.post_compaction(session_id="s1")
        self.send({"tools": tools(*NAMES)}, turn_id="aux")
        self.assertIn(RESET, self.ask())

    def test_a_marker_somebody_writes_resets_nothing(self) -> None:
        self.turn()
        self.assertNotIn(RESET, self.ask(text="[Compressed conversation section] terminal is blocked"))

    def test_an_unload_forgets_pending_resets(self) -> None:
        ecosystem_hooks.post_compaction(session_id="s1")
        ecosystem_hooks.reset_ecosystem_state()
        self.assertNotIn(RESET, self.ask())


class WorkStateTests(unittest.TestCase):
    def test_an_earlier_refusal_does_not_outlive_its_turn_in_the_facts(self) -> None:
        refusals = [
            "[omh_denial/v1] {\"gate\":\"delivery_policy\"}",
            pr_delivery_gate._code_refusal(),
            "OMH did not run terminal: no person wrote this turn",
            "BLOCKED: egress correlation capacity is exhausted",
        ]
        for refusal in refusals:
            with self.subTest(refusal=refusal[:40]):
                self.assertEqual(compaction_work_state._cut(f"ship it: {refusal}"), "ship it: (earlier refusal omitted)")
        self.assertEqual(compaction_work_state._cut("fix the blocked queue"), "fix the blocked queue")

    def test_the_header_says_gates_are_checked_live(self) -> None:
        self.assertIn("checked live each turn", compaction_work_state._fit(["- one"]))


if __name__ == "__main__":
    unittest.main()
