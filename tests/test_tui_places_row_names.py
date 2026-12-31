from __future__ import annotations

import unittest

from test_tui_places_hub import draw, inbox, snapshot

from omh.tui.bot_board import SessionRow
from omh.tui.places_hub import PlacesHub
from omh.tui.places_store import InboxEntry


class RowNamesTests(unittest.TestCase):
    def test_an_untitled_session_and_an_inbox_session_show_no_raw_id(self) -> None:
        raw = "local-dbc09a3ee2498a77c72575835b016f5c634231185940afdcef13b936f0d33b50"
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(InboxEntry("a", raw, "job", "Digest", 1, "p", True, False))))
        screen = draw(hub, 120, 24)
        self.assertNotIn(raw[:20], screen)
        self.assertIn("session …f0d33b50", screen)
        from omh.tui.places_hub import _session_title
        self.assertRegex(_session_title(SessionRow(raw, "", "cli", 1_800_000_000.0, 2)), r"^Untitled session · \d\d-\d\d")

    def test_an_inbox_run_of_an_unnamed_job_is_not_titled_by_its_id(self) -> None:
        from omh.tui.places_store import parse_inbox_rpc_result
        rows = parse_inbox_rpc_result({"items": [{"session_id": "20261229_090000_9f3a1c", "job_id": "3f9a1c2b7d4e"}]})
        self.assertEqual(rows.items[0].job_name, "Unnamed cron job")


if __name__ == "__main__":
    unittest.main()
