from __future__ import annotations

import unittest

from test_tui_places_hub import draw, press, snapshot

from omh.tui.places_hub import PlacesHub


class StateCopyTests(unittest.TestCase):
    def test_loading_and_empty_screens_say_what_works(self) -> None:
        hub = PlacesHub()
        press(hub, "2")
        screen = draw(hub)
        self.assertIn("Reading…", screen)
        self.assertNotIn("Enter open", screen)
        self.assertNotIn("j/k", screen)
        hub.take(snapshot("signals"))
        self.assertIn("Nothing needs you.", draw(hub))


if __name__ == "__main__":
    unittest.main()
