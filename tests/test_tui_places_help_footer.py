from __future__ import annotations

import unittest

from test_tui_places_hub import RUN, draw, inbox, press, snapshot

from omh.tui.keys import ESCAPE, Key
from omh.tui.places_hub import PlacesHub


class HelpFooterTests(unittest.TestCase):
    def test_help_cannot_act_on_a_hidden_row(self) -> None:
        calls = []
        hub = PlacesHub(prepare_action=lambda key, row: calls.append((key, row)) or "Mark read?",
                        on_confirm=lambda key, row: calls.append((key, row)))
        hub.take(snapshot(inbox=inbox(RUN)))
        draw(hub)
        for char in "?my":
            press(hub, char)
        self.assertEqual(calls, [])
        self.assertIn("Esc back", draw(hub))
        self.assertTrue(hub.handle_key(Key(ESCAPE), 24))
        self.assertIn("Morning report", draw(hub))

    def test_the_footer_keeps_more_and_question_mark_lists_every_key(self) -> None:
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(RUN)))
        footer = draw(hub, 40, 10).splitlines()[-1]
        self.assertIn("q close", draw(hub, 40, 10))
        self.assertIn("? more", footer)
        press(hub, "?", 10)
        screen = draw(hub, 40, 10)
        for key in ("m read", "n new chat", "s stage", "r refresh"):
            self.assertIn(key, screen)
        press(hub, "?", 10)
        self.assertIn("Morning report", draw(hub, 40, 10))


if __name__ == "__main__":
    unittest.main()
