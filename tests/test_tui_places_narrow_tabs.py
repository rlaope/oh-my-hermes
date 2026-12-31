from __future__ import annotations

import unittest

from test_tui_places_hub import draw

from omh.tui.places_hub import PlacesHub


class NarrowTabsTests(unittest.TestCase):
    def test_every_tab_keeps_a_name_on_narrow_screens(self) -> None:
        for place, expected in (("artifacts", "[1]Inb [2]Sig [3]Artifacts [4]Brd [5]Bot"),
                                ("inbox", "[1]Inbox [2]Sig [3]Art [4]Brd [5]Bot")):
            hub = PlacesHub(place)
            self.assertIn(expected, draw(hub, 40, 10))
        self.assertIn("[5] Bots", draw(PlacesHub(), 58, 20))


if __name__ == "__main__":
    unittest.main()
