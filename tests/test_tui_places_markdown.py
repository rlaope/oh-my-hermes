from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from test_tui_bot_board import write_store
from test_tui_places_hub import RUN, draw, inbox, snapshot

from omh.tui.bot_board import MessageRow, read_messages
from omh.tui.keys import ENTER, Key
from omh.tui.places_hub import PlacesHub


class MarkdownTests(unittest.TestCase):
    def test_detail_reads_without_markdown_marks_and_folds_tool_rows(self) -> None:
        hub = PlacesHub()
        hub.take(snapshot(inbox=inbox(RUN)))
        draw(hub)
        hub.handle_key(Key(ENTER), 24)
        messages = (MessageRow("tool", "terminal Used\n/dev " + "x" * 400, 1.0),
                    MessageRow("assistant", "## Result\n**bold** `cmd` [the PR](https://example.test/1)", 2.0))
        self.assertTrue(hub.take_inbox_transcript(RUN, messages))
        screen = draw(hub)
        self.assertIn("bold cmd the PR", screen)
        self.assertIn("Used /dev", screen)
        for mark in ("**", "`", "##", "https://"):
            self.assertNotIn(mark, screen)
        self.assertLess(screen.count("x"), 90)

    def test_a_stored_transcript_keeps_its_lines_for_places_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            write_store(Path(tmp), [("s", "cli", "t", 1.0, 1.0, 1)], [
                ("s", "assistant", "Chart saved.\nMEDIA: /tmp/chart.png", None, None, 1.0, 1)])
            messages, _, problem = read_messages(Path(tmp), "s", keep_lines=True)
            self.assertEqual(("", ["Chart saved.\nMEDIA: /tmp/chart.png"]), (problem, [row.text for row in messages]))


if __name__ == "__main__":
    unittest.main()
