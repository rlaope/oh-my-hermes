from __future__ import annotations

import unittest

from test_tui_places_hub import draw, snapshot

from omh.tui.places_hub import PlacesHub
from omh.tui.places_store import SignalsProjection, WatchSignalRecord


class StatusColumnTests(unittest.TestCase):
    def test_a_long_title_is_cut_before_the_state_and_wraps_in_the_detail(self) -> None:
        title = "Watch needs action: " + "a very long job name " * 4 + "END"
        watch = WatchSignalRecord("w", "job", title, "healthy_quiet", "summary")
        hub = PlacesHub("signals")
        hub.take(snapshot("signals", signals=SignalsProjection((watch,))))
        screen = draw(hub, 100, 24)
        row = next(line for line in screen.splitlines() if "Watch needs" in line)
        self.assertIn("healthy", row.split("│")[0])
        self.assertIn("END", screen)


if __name__ == "__main__":
    unittest.main()
