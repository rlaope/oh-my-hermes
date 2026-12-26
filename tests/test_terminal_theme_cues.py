"""The words that keep `terminal-theme` and its plugin hint out of messages about something else."""
from __future__ import annotations

import unittest

from omh.plugin_bundle.omh.awareness import awareness_route_hint_context
from omh.plugin_bundle.omh.terminal_theme_cues import terminal_theme_korean_wish, terminal_theme_other_sense
from omh.routing.localization import normalized_phrase


class TerminalThemeCues(unittest.TestCase):
    def test_the_hint_stays_away_with_the_route(self) -> None:
        for message in ("omher theme command crashes with exit 1, please debug", "implement omher theme list pagination in rust",
                        "make my terminal look like the old one, it broke after the update"):
            self.assertNotIn("terminal-theme", awareness_route_hint_context(message), message)
        for message in ("make my terminal look like a forest", "undo the omher theme", "비 오는 밤 느낌으로 터미널 테마 만들어줘"):
            self.assertIn("terminal-theme", awareness_route_hint_context(message), message)

    def test_words_a_wish_may_hold_do_not_hold_it_back(self) -> None:
        for message in ("make a rust-coloured terminal theme", "a terminal theme where errors stand out",
                        "fix the colours of my terminal theme", "make my terminal look like a hello kitty room",
                        "bring my iTerm colours to omher"):
            self.assertFalse(terminal_theme_other_sense(message), message)
        self.assertTrue(terminal_theme_other_sense("bring my iTerm colours to Ghostty"))
        self.assertTrue(terminal_theme_other_sense("change the terminal theme default in config.py."))

    def test_a_korean_wish_needs_a_verb_and_is_read_in_the_router_s_letters_too(self) -> None:
        for message, wish in (("터미널을 비 오는 밤 느낌으로 만들어줘", True), ("이 사진을 터미널 배경으로 써줘", True),
                              ("터미널을 자연스러운 느낌으로 번역해줘", False), ("터미널 배경으로 뭐가 좋아", False)):
            for text in (message, normalized_phrase(message)):
                self.assertEqual(terminal_theme_korean_wish(text), wish, message)


if __name__ == "__main__":
    unittest.main()
