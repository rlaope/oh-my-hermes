from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_tui_places_hub import draw, snapshot

from omh.tui.places_hub import PlacesHub
from omh.tui.places_initiatives import InitiativeCard, InitiativePreferenceStore
from omh.tui.places_store import SignalsProjection


class DismissUndoTests(unittest.TestCase):
    def test_restore_cannot_erase_a_newer_dismissal_from_another_window(self) -> None:
        with TemporaryDirectory() as temp:
            path = Path(temp).resolve() / "places.json"
            first, second = InitiativePreferenceStore(), InitiativePreferenceStore()
            first.dismiss("incident", 1_800_000_005.0)
            self.assertTrue(first.save(path))
            second.sync(path)
            self.assertTrue(first.restore("incident"))
            second.dismiss("incident", 1_800_000_006.0)
            self.assertTrue(second.save(path))
            self.assertTrue(first.save(path))
            second.sync(path)
            self.assertEqual(second.snapshot()[0], {"incident": 1_800_000_006.0})
            self.assertTrue(second.restore("incident"))
            self.assertTrue(second.save(path))
            first.sync(path)
            self.assertEqual(first.snapshot()[0], {})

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
