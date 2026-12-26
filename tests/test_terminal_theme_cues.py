"""The words that keep `terminal-theme` and its plugin hint out of messages about something else."""
from __future__ import annotations

import unittest

from omh.plugin_bundle.omh.awareness import awareness_route_hint_context
from omh.plugin_bundle.omh.terminal_theme_cues import terminal_theme_korean_wish, terminal_theme_other_sense
from omh.routing.localization import normalized_phrase
from omh.skills.terminal_theme_skill import REFERENCE


class TerminalThemeCues(unittest.TestCase):
    def test_the_hint_stays_away_with_the_route(self) -> None:
        for message in ("omher theme command crashes with exit 1, please debug", "implement omher theme list pagination in rust",
                        "make my terminal look like the old one, it broke after the update", "omher theme list needs pagination",
                        "explain omher theme apply", "add pagination to the omher theme command"):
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

    def test_a_thing_named_after_a_look_is_not_the_look(self) -> None:
        for message, other in (
            ("change the terminal background refresh rate", True), ("design a terminal theme quiz for kids", True),
            ("apply our terminal theme license to the package", True), ("터미널 배경 음악을 바꿔줘", True),
            ("터미널 테마 공모전 포스터를 만들어줘", True),
            ("make my terminal theme darker", False), ("make a terminal theme. keep it readable", False),
            ("create a terminal background gradient from navy to plum", False), ("change my terminal theme, it is too bright", False),
            ("create a terminal theme called winter harbour", False), ("apply the terminal theme you made yesterday", False),
            ("터미널 테마 비 오는 밤을 담아서 만들어줘", False), ("터미널 배경을 어두운 바다 사진으로 바꿔줘", False),
            # said once as itself, it is asked for whatever else is named after it
            ("make a terminal theme for the terminal theme contest", False),
        ):
            self.assertEqual(terminal_theme_other_sense(message), other, message)

    def test_the_skill_converts_a_picture_before_it_drops_its_profile(self) -> None:
        self.assertRegex(REFERENCE, r'`magick in -auto-orient -profile "SRGB" -strip scene\.jpg`')

    def test_a_korean_wish_needs_a_verb_and_is_read_in_the_router_s_letters_too(self) -> None:
        for message, wish in (("터미널을 비 오는 밤 느낌으로 만들어줘", True), ("이 사진을 터미널 배경으로 써줘", True),
                              ("터미널을 자연스러운 느낌으로 번역해줘", False), ("터미널 배경으로 뭐가 좋아", False)):
            for text in (message, normalized_phrase(message)):
                self.assertEqual(terminal_theme_korean_wish(text), wish, message)


if __name__ == "__main__":
    unittest.main()
