from __future__ import annotations

import json
import unittest

from omh.plugin_bundle.omh import main_session

from test_narrowing_banner import NotesCase

FOUND = json.dumps({"content": "1|import os"})


class QuietReadTests(NotesCase):
    def after(self, words: str, tool: str = "read_file", result: str = FOUND, turn_id: str = "turn-1", call: str = "c1") -> str | None:
        turn = main_session._turns.get(turn_id) or self.turn(turn_id)
        turn.narrowed, turn.words = True, words
        return main_session.result_note({"turn_id": turn_id, "tool_name": tool, "result": result, "args": {}, "tool_call_id": call})

    def test_a_turn_that_only_asks_to_see_something_gets_no_footer(self) -> None:
        for at, words in enumerate(("show me the config", "what does this module do?", "Is the cron on?", "please summarize the README",
                                    "what do you remember about the trip", "mostre o arquivo de rotas", "onde fica isso?",
                                    "why does the export fail?", "Can you write a summary of the authentication flow and token refresh?")):
            for tool in ("read_file", "search_files"):
                with self.subTest(words=words, tool=tool):
                    self.assertIsNone(self.after(words, tool, turn_id=f"t{at}"))

    def test_a_project_change_is_pointed_at_the_card_once(self) -> None:
        for at, words in enumerate(("people stay logged in too long", "fix the export failure", "can you fix the header",
                                    "o login está lento", "the bundle must stay under 300 KB")):
            with self.subTest(words=words):
                self.assertIn("kanban_create", json.loads(self.after(words, turn_id=f"t{at}"))["omh_next"])
                self.assertIsNone(self.after(words, "search_files", turn_id=f"t{at}"))

    def test_a_read_that_gives_nothing_does_not_use_up_the_footer(self) -> None:
        self.assertIsNone(self.after("fix it", result="no json"))
        self.assertIn("omh_next", self.after("fix it"))

    def test_the_card_acknowledgment_stays(self) -> None:
        self.after("show me the config")
        for tool in ("kanban_create", "kanban_comment"):
            with self.subTest(tool=tool):
                self.assertIn("omh_reply", self.after("show me the config", tool, json.dumps({"ok": True})))


if __name__ == "__main__":
    unittest.main()
