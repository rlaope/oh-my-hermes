from __future__ import annotations

import unittest

from test_tui_places_hub import draw, press, snapshot

from omh.tui.places_hub import PlacesHub
from omh.tui.places_store import SignalsProjection, WatchSignalRecord


class SignalStatusTests(unittest.TestCase):
    def test_signal_glyphs_follow_health_and_put_what_needs_you_first(self) -> None:
        hub = PlacesHub()
        press(hub, "2")
        watches = tuple(WatchSignalRecord(name, name, name, health, "Summary") for name, health in (
            ("Napping", "paused"), ("Fine", "healthy_quiet"), ("Retrying", "retrying_transient"),
            ("Broken", "needs_action"),
        ))
        hub.take(snapshot("signals", signals=SignalsProjection(watches=watches)))
        shown = draw(hub)
        order = [shown.index(row) for row in ("! Broken", "○ Retrying", "● Fine", "· Napping")]
        self.assertEqual(order, sorted(order))


if __name__ == "__main__":
    unittest.main()
