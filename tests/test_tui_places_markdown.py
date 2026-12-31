from __future__ import annotations

from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path

from test_tui_bot_board import write_store
from test_tui_places_hub import RUN, draw, inbox, snapshot

from omh.tui.bot_board import MessageRow, read_messages
from omh.tui.keys import ENTER, Key
from omh.tui.places_hub import PlacesHub
from omh.tui.places_store import read_transcript_artifacts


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

    def test_artifacts_and_source_transcripts_share_the_same_session_visibility(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            visible = {"chat", "cron", "adopted", "continued"}
            excluded = {"hidden", "archived", "delegated", "old-child", "orphan"}
            path = write_store(
                home, [(sid, "cron" if sid == "cron" else "cli", sid, 1.0, 1.0, 1)
                       for sid in (visible | excluded) - {"orphan"}],
                [(sid, "assistant", f"MEDIA: /tmp/{sid}.png", None, None, 1.0, 1) for sid in visible | excluded],
            )
            with closing(sqlite3.connect(path)) as db:
                db.executescript("""
                    ALTER TABLE sessions ADD COLUMN hidden INTEGER DEFAULT 0;
                    ALTER TABLE sessions ADD COLUMN archived INTEGER DEFAULT 0;
                    ALTER TABLE sessions ADD COLUMN model_config TEXT;
                    ALTER TABLE sessions ADD COLUMN created_source TEXT;
                    UPDATE sessions SET hidden = 1 WHERE id = 'hidden';
                    UPDATE sessions SET archived = 1 WHERE id = 'archived';
                    UPDATE sessions SET model_config = '{"_delegate_from":"chat"}' WHERE id = 'delegated';
                    UPDATE sessions SET created_source = 'subagent' WHERE id IN ('old-child','adopted','continued');
                    UPDATE sessions SET model_config = '{"_chat_adopted":true}' WHERE id = 'adopted';
                    UPDATE sessions SET model_config = '{"_reset_from":"old-child"}' WHERE id = 'continued';
                """)
            artifacts, state = read_transcript_artifacts(home)
            self.assertEqual(state.status, "ok")
            self.assertEqual({item.session_id for item in artifacts}, visible)
            for sid in visible | excluded:
                with self.subTest(sid=sid):
                    rows, session, problem = read_messages(home, sid, keep_lines=True, visible_only=True)
                    self.assertEqual(problem, "")
                    self.assertEqual(session is not None, sid in visible)
                    self.assertEqual([row.text for row in rows], [f"MEDIA: /tmp/{sid}.png"] if sid in visible else [])

    def test_old_store_without_created_source_still_excludes_delegated_source_lookups(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            write_store(home, [("s", "subagent", "child", 1.0, 1.0, 1)], [
                ("s", "assistant", "MEDIA: /tmp/result.png", None, None, 1.0, 1)])
            self.assertEqual(read_messages(home, "s", visible_only=True), ((), None, ""))
            self.assertEqual(read_transcript_artifacts(home)[0], ())
            self.assertEqual(read_messages(home, "s")[0][0].text, "MEDIA: /tmp/result.png")

    def test_a_stored_transcript_keeps_its_lines_for_places_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            write_store(Path(tmp), [("s", "cli", "t", 1.0, 1.0, 1)], [
                ("s", "assistant", "Chart saved.\nMEDIA: /tmp/chart.png", None, None, 1.0, 1)])
            messages, _, problem = read_messages(Path(tmp), "s", keep_lines=True)
            self.assertEqual(("", ["Chart saved.\nMEDIA: /tmp/chart.png"]), (problem, [row.text for row in messages]))


if __name__ == "__main__":
    unittest.main()
