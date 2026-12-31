from __future__ import annotations

import unittest

from test_tui_muscle_memory import answer_call, send, sent
import test_tui_places_app_integration as app_integration_tests


class LandingAppTests(unittest.TestCase):
    setUp = app_integration_tests.PlacesAppTests.__dict__["setUp"]
    until = app_integration_tests.PlacesAppTests.__dict__["until"]

    def test_bare_places_lands_by_urgency_like_ctrl_s(self):
        self.app._places_last = "board"
        send(self.app, "/places")
        self.until(lambda: len(sent(self.client, "inbox.list")) == 1)
        answer_call(self.app, self.client, "inbox.list", {"items": [], "unread_count": 0})
        self.until(lambda: "signals" in self.app._places_cache)  # cached once both reads are ranked
        self.assertEqual(self.app.pager.place, "board")  # nothing urgent: the last Place, not Inbox


if __name__ == "__main__":
    unittest.main()
