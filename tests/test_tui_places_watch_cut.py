from __future__ import annotations

import unittest
from unittest.mock import patch

import test_tui_places_store as store_tests

from omh.tui import places_store as store


class WatchCutStoreTests(unittest.TestCase):
    setUp = store_tests.PlacesStoreTest.__dict__["setUp"]

    def test_cut_watch_summary_is_marked(self):
        jobs = [{'id': name, 'name': name, 'subtext': 'x' * size} for name, size in (('fits', 240), ('cut', 241))]
        view = {'profiles': [{'profile': 'default', 'state': 'ok', 'jobs': jobs}]}
        with patch.object(store, 'cron_proof_payload', return_value={}), \
                patch.object(store, 'build_watches_view', return_value=view):
            watches, _ = store.read_watches_signals(self.home)
        self.assertEqual([w.summary for w in watches], ['x' * 240, 'x' * 239 + '\u2026'])


if __name__ == "__main__":
    unittest.main()
