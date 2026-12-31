from __future__ import annotations

import unittest

from test_tui_places_hub import draw, snapshot

from omh.tui.places_hub import PlacesHub
from omh.tui.places_initiatives import InitiativeCard, InitiativePreferenceStore
from omh.tui.places_store import SignalsProjection


class DismissUndoTests(unittest.TestCase):
    def test_a_dismissed_signal_can_be_brought_back(self) -> None:
        store = InitiativePreferenceStore()
        store.dismiss("key", 5.0)
        self.assertTrue(store.restore("key"))
        self.assertEqual(store.snapshot()[0], {})
        card = InitiativeCard("c", "job:n", "cron_execution", "signals", 1, "Backup failed", "boom", "cron",
                              status="dismissed", dismissed=True)
        hub = PlacesHub("signals")
        hub.take(snapshot("signals", signals=SignalsProjection(), initiatives=(card,)))
        screen = draw(hub)
        self.assertIn("Dismissed: Backup failed", screen)
        self.assertIn("u restore", screen)


if __name__ == "__main__":
    unittest.main()
