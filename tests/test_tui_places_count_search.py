from __future__ import annotations

import unittest

from test_tui_places_hub import draw, inbox, press, snapshot

from omh.tui.keys import ENTER, ESCAPE, Key
from omh.tui.places_hub import PlacesHub
from omh.tui.places_store import InboxEntry


class CountSearchTests(unittest.TestCase):
    def test_long_lists_show_a_position_and_slash_searches_them(self) -> None:
        rows = tuple(InboxEntry(f"r{n}", "s", f"job{n}", f"Report {n:02d}", 1, "p", True, False) for n in range(40))
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(*rows)))
        self.assertIn("1/40", draw(hub))
        for key in "/report 3":
            press(hub, key)
        self.assertEqual(hub.selected_id, "r30")
        hub.handle_key(Key(ENTER), 24)
        press(hub, "n")
        self.assertEqual(hub.selected_id, "r31")
        press(hub, "N")
        self.assertEqual(hub.selected_id, "r30")
        self.assertIn("match 1/10", draw(hub))
        self.assertTrue(hub.handle_key(Key(ESCAPE), 24))
        self.assertNotIn("match", draw(hub))


if __name__ == "__main__":
    unittest.main()
