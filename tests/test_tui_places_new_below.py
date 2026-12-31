from __future__ import annotations

import unittest

from test_tui_places_hub import RUN, draw, inbox, snapshot

from omh.tui.bot_board import MessageRow
from omh.tui.keys import ENTER, ESCAPE, Key
from omh.tui.places_hub import PlacesHub


class NewBelowTests(unittest.TestCase):
    def test_first_transcript_load_is_not_new_below_even_after_esc(self) -> None:
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(RUN)))
        hub.handle_key(Key(ENTER), 24)
        messages = tuple(MessageRow("assistant", f"old message {n}", n) for n in range(30))
        self.assertTrue(hub.take_inbox_transcript(RUN, messages))
        self.assertNotIn("new below", draw(hub))
        hub.handle_key(Key(ESCAPE), 24)
        self.assertNotIn("new below", draw(hub))


if __name__ == "__main__":
    unittest.main()
