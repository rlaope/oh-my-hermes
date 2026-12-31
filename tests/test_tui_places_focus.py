from __future__ import annotations

import unittest

from test_tui_places_hub import RUN, draw, inbox, snapshot

from omh.tui.keys import ENTER, Key
from omh.tui.places_hub import PlacesHub
from omh.tui.theme import DEFAULT_THEME, without_colour


class FocusTests(unittest.TestCase):
    def test_split_view_marks_the_focused_pane_without_colour(self) -> None:
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(RUN)))
        theme = without_colour(DEFAULT_THEME)
        self.assertIn("❯ ◆ Morning report", draw(hub, 120, 24, theme))
        hub.handle_key(Key(ENTER), 24)
        screen = draw(hub, 120, 24, theme)
        self.assertIn("› ◆ Morning report", screen)
        self.assertIn("│❯Morning report", screen)


if __name__ == "__main__":
    unittest.main()
