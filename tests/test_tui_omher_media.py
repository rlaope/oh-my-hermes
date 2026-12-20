"""Tests for OMH TUI inline OmherMedia emission (`OSC 1337;OmherMedia=...`)."""

from __future__ import annotations

import unittest

from omh.tui.gateway import Event
from omh.tui.inline_image import OMHER_MEDIA_MAX_PER_REPLY, encode_omher_media, is_omher_media_path, split_media_lines
from omh.tui.screen import LiveRegion
from omh.tui.terminal import supports_omher_media
from omh.tui.theme import DEFAULT_THEME
from omh.tui.transcript import AssistantBlock, Transcript, block_rows


class OmherMediaTuiTests(unittest.TestCase):
    def test_supports_omher_media_gates_on_program_version_multiplexer_and_ssh(self) -> None:
        self.assertTrue(supports_omher_media({"TERM_PROGRAM": "omher", "TERM_PROGRAM_VERSION": "1.2.5"}))
        self.assertTrue(supports_omher_media({"TERM_PROGRAM": "omher", "OMHER_INLINE_MEDIA": "1"}))
        self.assertFalse(supports_omher_media({"TERM_PROGRAM": "omher", "TERM_PROGRAM_VERSION": "1.2.4"}))
        self.assertFalse(supports_omher_media({"TERM_PROGRAM": "omher", "TERM_PROGRAM_VERSION": "1.2.5", "TMUX": "/tmp/tmux"}))
        self.assertFalse(supports_omher_media({"TERM_PROGRAM": "omher", "TERM_PROGRAM_VERSION": "1.2.5", "ZELLIJ": "1"}))
        self.assertFalse(supports_omher_media({"TERM_PROGRAM": "omher", "TERM_PROGRAM_VERSION": "1.2.5", "SSH_CONNECTION": "1.2.3.4 1 2 22"}))
        self.assertFalse(supports_omher_media({"TERM_PROGRAM": "ghostty", "TERM_PROGRAM_VERSION": "1.2.5"}))

    def test_media_examples_require_a_matching_fence_closer(self) -> None:
        for wrong in ("~~~", "```", "````python"):
            example = f"````text\n{wrong}\nMEDIA: example.png\n````"
            cleaned, paths = split_media_lines(example + "\nMEDIA: real.png")
            self.assertEqual(cleaned, example)
            self.assertEqual(paths, ("real.png",))

    def test_split_media_lines_extracts_local_media_only_and_keeps_overflow(self) -> None:
        reply = (
            "Here are the outputs:\n"
            "MEDIA:/tmp/hero.png\n"
            "MEDIA: `/tmp/demo.mp4`\n"
            "MEDIA:https://example.com/remote.png\n"
            "MEDIA://server/share/pic.png\n"
            "```\n"
            "MEDIA:/tmp/inside-code.png\n"
            "```\n"
            "MEDIA:/tmp/not-allowed.svg\n"
        )
        cleaned, paths = split_media_lines(reply, limit=OMHER_MEDIA_MAX_PER_REPLY)
        self.assertEqual(paths, ("/tmp/hero.png", "/tmp/demo.mp4"))
        self.assertIn("MEDIA:https://example.com/remote.png", cleaned)
        self.assertIn("MEDIA://server/share/pic.png", cleaned)
        self.assertIn("MEDIA:/tmp/inside-code.png", cleaned)
        self.assertIn("MEDIA:/tmp/not-allowed.svg", cleaned)
        self.assertNotIn("MEDIA:/tmp/hero.png", cleaned)
        self.assertFalse(is_omher_media_path("/tmp/bad\n.png"))

        # 7th+ media lines remain visible text instead of being silently dropped
        many = "\n".join(f"MEDIA:/tmp/p{i}.png" for i in range(8))
        rest, limited = split_media_lines(many, limit=OMHER_MEDIA_MAX_PER_REPLY)
        self.assertEqual(len(limited), OMHER_MEDIA_MAX_PER_REPLY)
        self.assertIn("MEDIA:/tmp/p6.png", rest)
        self.assertIn("MEDIA:/tmp/p7.png", rest)

    def test_live_take_stable_lines_emits_once_and_repaints_do_not_duplicate(self) -> None:
        t = Transcript(omher_media=True)
        # Stream part of reply, then complete with MEDIA line
        t.apply(Event("message.delta", "s1", {"text": "First line of answer.\n\nSecond paragraph.\n"}))
        early = t.take_stable_lines(80, DEFAULT_THEME)
        t.apply(Event("message.complete", "s1", {"text": "First line of answer.\n\nSecond paragraph.\nMEDIA:/tmp/demo.mp4"}))
        tail = t.take_stable_lines(80, DEFAULT_THEME)

        written: list[str] = []
        region = LiveRegion(written.append)
        region.flush_above(early + tail, 80, 30)
        flushed = "".join(written)
        expected_osc = encode_omher_media("/tmp/demo.mp4", cols=52, rows=14, col=2)
        self.assertEqual(flushed.count(expected_osc), 1)
        self.assertIn("/tmp/demo.mp4", flushed)

        # Theme/ground repaint or live-region redraw must NOT re-emit OmherMedia
        written.clear()
        region.set_ground("#101010")
        region.render([], None, 80, screen_rows=30)
        self.assertNotIn("OmherMedia=", "".join(written))

        # History/pager lines omit OmherMedia sequences
        hist_out: list[str] = []
        LiveRegion(hist_out.append).flush_above(t.history_lines(80, DEFAULT_THEME), 80, 30)
        self.assertNotIn("OmherMedia=", "".join(hist_out))

    def test_non_omher_and_pager_emit_zero_sequences(self) -> None:
        block = AssistantBlock(text="Rendered.\nMEDIA:/tmp/demo.mp4", done=True, model="claude", omher_media=True)
        pager_rows = block_rows(block, 80, DEFAULT_THEME, kitty_previews=False)
        plain_rows = block_rows(AssistantBlock(text="Rendered.\nMEDIA:/tmp/demo.mp4", done=True, model="claude", omher_media=False), 80, DEFAULT_THEME)

        for rows in (pager_rows, plain_rows):
            out: list[str] = []
            LiveRegion(out.append).flush_above(rows, 80, 30)
            self.assertNotIn("OmherMedia=", "".join(out))


if __name__ == "__main__":
    unittest.main()
