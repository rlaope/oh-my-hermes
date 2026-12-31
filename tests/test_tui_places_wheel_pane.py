from __future__ import annotations

from dataclasses import replace
import unittest

from test_tui_places_hub import RUN, draw, inbox, snapshot

from omh.tui.keys import ENTER, Key
from omh.tui.places_hub import PlacesHub
from omh.tui.places_store import InboxEntry


class WheelPaneTests(unittest.TestCase):
    def test_wheel_scrolls_the_split_pane_under_the_pointer(self) -> None:
        from omh.tui.keys import WHEEL_DOWN, Mouse

        long = replace(RUN, preview="\n".join(f"line {number:02d}" for number in range(60)))
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(long, InboxEntry("second", "other", "job", "Evening report", 1, "Run preview", True, False))))
        self.assertIn("line 01", draw(hub, 120, 24))
        hub.handle_mouse(Mouse(WHEEL_DOWN, 100, 8, True, False), 24, 1.0)
        screen = draw(hub, 120, 24)
        self.assertNotIn("line 01", screen)
        self.assertEqual(hub._pane.index, 0)
        hub.handle_key(Key(ENTER), 24)
        hub.handle_mouse(Mouse(WHEEL_DOWN, 5, 8, True, False), 24, 2.0)
        self.assertEqual((hub._pane.index, hub._pane.detail), (1, False))


if __name__ == "__main__":
    unittest.main()
