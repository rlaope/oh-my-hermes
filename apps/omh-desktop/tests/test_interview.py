"""Clarify request validation and wire format, including restored answers."""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

import protocol
from omh.tui.gateway import ServerRequest


class InterviewTests(unittest.TestCase):
    def card(self, questions, **params):
        result = protocol.decision(ServerRequest("a", "clarify", {"questions": questions, **params}))
        return {**result, "kind": "clarify"} if result else None

    def test_closed_multi_select_requires_at_least_one_offered_label(self):
        card = self.card([{"qid": "colors", "question": "Colors?", "choices": ["violet", "pink"],
                           "multi_select": True, "omh_closed_choices": True}])
        for answer in ([], ["rose"], ["pink", "rose"], [None], {}):
            with self.subTest(answer=answer), self.assertRaises(ValueError):
                protocol.response(card, {"colors": answer})
        chosen = ["violet", "pink"]
        result = protocol.response(card, {"colors": chosen})
        self.assertEqual(json.loads(result["result"]["answers"]["colors"]), chosen)

    def test_multi_select_mixes_typed_input_and_offered_labels(self):
        card = self.card([{"qid": "formats", "question": "Which?", "choices": ["Docs", "Text"],
                           "multi_select": True}, {"qid": "name", "question": "Title?"}])
        payload = {"formats": ["Docs", "슬라이드"], "name": "보고서"}
        result = protocol.response(card, payload)["result"]["answers"]
        self.assertEqual(json.loads(result["formats"]), payload["formats"])
        self.assertEqual(result["name"], "보고서")
        for bad in ({"formats": ["Docs"]}, {"name": "   ", "formats": ["Docs"]}, {**payload, "extra": "no"}):
            with self.assertRaises(ValueError):
                protocol.response(card, bad)
        self.assertEqual(protocol.response(card, None), {"result": {}})

    def test_malformed_questions_and_duplicate_ids_decline_the_whole_request(self):
        valid = {"qid": "a", "question": "Hello"}
        for invalid in ({"qid": "b"}, {"qid": 42, "question": "Hi"}, valid,
                        {"qid": "c", "question": "Hi", "choices": "bad"},
                        {"qid": "c", "question": "Hi", "omh_closed_choices": True}):
            with self.subTest(invalid=invalid):
                self.assertIsNone(self.card([valid, invalid]))

    def test_replayed_locks_survive_and_cannot_be_overridden(self):
        card = self.card([{"qid": k, "question": "Question " + k} for k in ("a", "b", "c")],
                         answers={"a": "old", "b": None})
        result = protocol.response(card, {"a": "new", "b": "new", "c": "next"})
        self.assertEqual(result["result"]["answers"], {"a": "old", "b": None, "c": "next"})
