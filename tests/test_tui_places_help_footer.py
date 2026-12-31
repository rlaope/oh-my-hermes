from __future__ import annotations

import unittest

from test_tui_places_hub import RUN, draw, inbox, press, snapshot

from omh.tui.places_hub import PlacesHub


class HelpFooterTests(unittest.TestCase):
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
