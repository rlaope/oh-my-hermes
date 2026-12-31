from __future__ import annotations

import unittest

from test_tui_places_hub import RUN, draw, inbox, snapshot

from omh.tui.bot_board import MessageRow
from omh.tui.keys import ENTER, Key
from omh.tui.places_hub import PlacesHub


class MarkdownTests(unittest.TestCase):
    def test_detail_reads_without_markdown_marks_and_folds_tool_rows(self) -> None:
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(RUN)))
        draw(hub)
        hub.handle_key(Key(ENTER), 24)
        messages = (MessageRow("tool", "terminal " + "x" * 400, 1.0),
                    MessageRow("assistant", "## Result\n**bold** `cmd` [the PR](https://example.test/1)", 2.0))
        self.assertTrue(hub.take_inbox_transcript(RUN, messages))
        screen = draw(hub)
        self.assertIn("bold cmd the PR", screen)
        for mark in ("**", "`", "##", "https://"):
            self.assertNotIn(mark, screen)
        self.assertLess(screen.count("x"), 90)


if __name__ == "__main__":
    unittest.main()
