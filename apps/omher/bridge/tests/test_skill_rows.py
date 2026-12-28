"""A skill called by name (`/skill words`) shows as it was sent after a reload, not as the whole skill text Hermes stores
in its place. Hermes' own reader of such a row is stood in for here, with the results the real one gives. No Hermes."""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402

HEAD = '[IMPORTANT: The user has invoked the "{}" skill, indicating they want you to follow its instructions. The full skill content is loaded below.]'
MARK = "The user has provided the following instruction alongside the skill invocation: "
BODY = "\n\n# Plan the work\nDo it in stages.\n"


def stored(name: str, words: str = "") -> str:
    return HEAD.format(name) + BODY + (f"\n{MARK}{words}" if words else "")


def hermes_reader() -> dict:
    turns = types.ModuleType("session_rules.turns")

    def extract(content):
        return content.rpartition(MARK)[2].strip() if MARK in content else None

    def describe(content, *, separator=" — "):
        if not content.startswith("[IMPORTANT: The user has invoked the "):
            return None
        name = content.split('"')[1]
        words = " ".join((extract(content) or "").split())
        return f"/{name}{separator}{words}" if words else f"/{name}"

    turns.extract_user_instruction_from_skill_message = extract
    turns.describe_skill_invocation = describe
    package = types.ModuleType("session_rules")
    package.turns = turns
    return {"session_rules": package, "session_rules.turns": turns}


def row(text: str, **extra) -> dict:
    return {"role": "user", "text": text, "timestamp": 1000.0, "row_id": 7, **extra}


class SkillRows(unittest.TestCase):
    def shown(self, text: str) -> dict:
        with mock.patch.dict(sys.modules, hermes_reader()):
            [m] = ob.chat_messages([row(text)])
        return m

    def test_the_command_and_the_words_with_their_lines(self):
        self.assertEqual(self.shown(stored("dag-ulw", "add dark mode\n\n- keep  the tests"))["text"],
                         "/dag-ulw add dark mode\n\n- keep  the tests")

    def test_a_skill_with_no_words_is_the_command_alone(self):
        self.assertEqual(self.shown(stored("review"))["text"], "/review")

    def test_a_reply_target_sent_with_the_command_still_comes_off(self):
        block = ob.reply_block("slack:C1:1.2", "Ops")
        m = self.shown(stored("review", f"look at this\n\n{block}"))
        self.assertEqual(m["text"], "/review look at this")
        self.assertEqual(m["reply_to"]["label"], "Ops")

    def test_a_message_that_only_starts_alike_stays_whole(self):
        for text in ('[IMPORTANT: The "config" file is broken]', "[IMPORTANT] read this", "/review as typed"):
            with self.subTest(text):
                self.assertEqual(self.shown(text)["text"], text)

    def test_a_hermes_without_the_reader_leaves_the_row_as_it_is(self):
        text = stored("review", "look")
        with mock.patch.dict(sys.modules, {"session_rules": None, "session_rules.turns": None}):
            [m] = ob.chat_messages([row(text)])
        self.assertEqual(m["text"], text)

    def test_a_running_command_already_saved_is_not_shown_twice(self):
        admission = {"admission_id": "a1", "input_id": "i1", "status": "started", "sequence": 1, "text": "/review look\nhere"}
        with mock.patch.dict(sys.modules, hermes_reader()):
            snap = {"messages": [row(stored("review", "look\nhere"))], "pending": [admission]}
            self.assertEqual(ob.pending_turns(snap)[2], [])
            self.assertEqual([m["text"] for m in ob.pending_turns({**snap, "messages": []})[2]], ["/review look\nhere"])


if __name__ == "__main__":
    unittest.main()
