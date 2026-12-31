from __future__ import annotations

import unittest

from _assertions import assert_contains
from test_tui_muscle_memory import answer_call, send, sent
import test_tui_places_app_integration as app_integration_tests
from test_tui_places_hub import RUN, draw, inbox, press, snapshot

from omh.tui.bot_board import MessageRow
from omh.tui.keys import ENTER, Key
from omh.tui.places_hub import PlacesHub


class TranscriptEndTests(unittest.TestCase):
    def test_a_transcript_opens_on_its_newest_message_and_says_what_is_left_out(self) -> None:
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(RUN)))
        draw(hub)
        hub.handle_key(Key(ENTER), 24)
        messages = tuple(MessageRow("assistant", f"step {number:02d}", 1.0) for number in range(40))
        self.assertTrue(hub.take_inbox_transcript(RUN, messages))
        screen = draw(hub)
        self.assertIn("step 39", screen)
        self.assertNotIn("step 00", screen)
        press(hub, "g")
        self.assertIn("Only the last 40 messages are shown.", draw(hub))


class TranscriptEndAppTests(unittest.TestCase):
    inbox = app_integration_tests.PlacesAppTests.__dict__["inbox"]
    setUp = app_integration_tests.PlacesAppTests.__dict__["setUp"]
    until = app_integration_tests.PlacesAppTests.__dict__["until"]

    def test_a_long_run_transcript_keeps_the_newest_messages(self):
        send(self.app, "/inbox")
        self.inbox()
        self.app._on_input(Key(ENTER, ""))
        self.until(lambda: len(sent(self.client, "session.transcript")) == 1)
        answer_call(self.app, self.client, "session.transcript", {"rows": [
            *({"role": "assistant", "text": f"Check {n} passed."} for n in range(45)),
            {"role": "assistant", "text": "Disk is full"}]})
        self.app._render()
        assert_contains(self, "\n".join(self.app.terminal.screen.lines()), "Disk is full")


if __name__ == "__main__":
    unittest.main()
