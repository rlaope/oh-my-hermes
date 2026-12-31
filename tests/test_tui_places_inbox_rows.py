from __future__ import annotations

import unittest

from test_tui_places_hub import draw, inbox, snapshot

from omh.tui.places_hub import PlacesHub
from omh.tui.places_store import InboxEntry


class InboxRowsTests(unittest.TestCase):
    def test_no_timestamp_does_not_show_an_age_since_1970(self) -> None:
        row = InboxEntry("a", "s1", "job", "Digest", 0, "All green", True, False)
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(row)))
        self.assertIn("Digest · All green", draw(hub))

    def test_runs_of_one_job_differ_by_age_and_first_line(self) -> None:
        first = InboxEntry("a", "s1", "job", "Digest", 1, "## Disk is full\nmore", True, False)
        second = InboxEntry("b", "s2", "digest2", "Digest", 1, "\nAll green", True, False)
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(first, second)))
        screen = draw(hub, 80, 24)
        self.assertRegex(screen, r"Digest · \d+d ago · Disk is full")
        self.assertRegex(screen, r"Digest · \d+d ago · All green")


if __name__ == "__main__":
    unittest.main()
