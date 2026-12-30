"""Subsequence matching (`omh.tui.fuzzy`) in the slash menu and the three pickers' filters."""

from __future__ import annotations

import itertools
import sys
import unicodedata
import unittest
from unittest.mock import patch

from omh.tui import fuzzy, slash
from omh.tui.fuzzy import search_key, subsequence_score, subsequence_tail
from omh.tui.keys import BACKSPACE, CHAR, Key, Paste
from omh.tui.model_picker import ModelPicker, ModelRow
from omh.tui.rewind_picker import RewindPicker, RewindRow
from omh.tui.session_picker import SessionPicker, SessionRow
from omh.tui.theme import DEFAULT_THEME
from omh.tui.width import cell_width, line_width
from _tui_lines import line_text


# A stored text and a query it holds, in another case where the script has one.
UNICODE_CASES = (("한글 검색 고치기", "검색"), ("ガイドを書く", "ガイド"), ("The Café list", "CAFÉ"),
                 ("cheer 👨‍👩‍👧 on", "👨‍👩‍👧"), ("tiếng Việt", "VIỆT"))
FORMS = tuple(itertools.product(("NFC", "NFD"), repeat=2))


class SearchKeyTests(unittest.TestCase):
    def test_every_character_has_one_key_in_every_canonical_form_and_the_key_is_its_own(self) -> None:
        for point in range(sys.maxunicode + 1):
            char = chr(point)
            key = search_key(char)
            if not (key == search_key(unicodedata.normalize("NFD", char)) == search_key(key)):
                self.fail(f"U+{point:04X} has more than one search key")

    def test_ranking_is_the_same_whichever_form_the_text_and_the_needle_are_in(self) -> None:
        rows = ["고친 검은 색", "새 검색", "검색 고치기", "검사", "색 검사"]
        for stored, asked in FORMS:
            with self.subTest(stored=stored, asked=asked):
                written = [unicodedata.normalize(stored, row) for row in rows]
                needle = unicodedata.normalize(asked, "검색")
                self.assertEqual([subsequence_score(needle, row) for row in written],
                                 [subsequence_score("검색", row) for row in rows])
                found = subsequence_tail(written, needle, lambda row: (row,))
                self.assertEqual(found, [written[1], written[2], written[0]])

    def test_a_needle_that_cannot_match_is_never_scored(self) -> None:
        with patch.object(fuzzy, "SEGMENT_BREAKS", None):  # what the scoring asks of every hit
            self.assertIsNone(subsequence_score("a pasted line " * 40 + "zq", "a pasted line " * 80))


class SubsequenceScoreTests(unittest.TestCase):
    def test_characters_in_order_match_and_others_do_not(self) -> None:
        self.assertIsNotNone(subsequence_score("rld", "reload-skills"))
        self.assertIsNotNone(subsequence_score("RLD", "Reload-Skills"))
        self.assertIsNone(subsequence_score("xyz", "reload-skills"))
        self.assertIsNone(subsequence_score("dlr", "reload-skills"))
        self.assertIsNone(subsequence_score("rll", "rel"))

    def test_an_empty_needle_matches_everything_alike(self) -> None:
        self.assertEqual(subsequence_score("", "a"), subsequence_score("", "bcd"))

    def test_prefix_beats_substring_beats_segment_starts_beats_scattered(self) -> None:
        prefix = subsequence_score("rel", "reload-skills")
        inner = subsequence_score("rel", "a-reload")
        initials = subsequence_score("rs", "reload-skills")
        scattered = subsequence_score("rs", "carousel")
        for higher, lower in ((prefix, inner), (inner, initials), (initials, scattered)):
            self.assertIsNotNone(higher)
            self.assertIsNotNone(lower)
            self.assertGreater(higher, lower)

    def test_a_tighter_run_scores_above_a_looser_one(self) -> None:
        self.assertGreater(subsequence_score("ac", "xabcx") or 0, 0)
        self.assertGreater(subsequence_score("sn", "claude-sonnet") or 0, subsequence_score("sn", "xsxxxxn") or 0)

    def test_is_deterministic(self) -> None:
        self.assertEqual(subsequence_score("rld", "reload-skills"), subsequence_score("rld", "reload-skills"))


class SlashTests(unittest.TestCase):
    CATALOG = [("restart-thing", "r"), ("omh-research", "s"), ("my-res", "m"), ("rest-api", "x")]

    def test_a_scattered_name_is_offered_after_the_matches_it_used_to_have(self) -> None:
        self.assertIn("reload-skills", [c.name for c in slash.completions("rld")])
        names = [c.name for c in slash.completions("rld")]
        self.assertEqual(names[0], "reload-skills")

    def test_the_prefix_and_substring_groups_keep_their_order(self) -> None:
        names = [c.name for c in slash.completions("res", self.CATALOG)]
        # Prefix (the TUI's own, then the catalog), then substring; nothing the old menu offered moves.
        self.assertEqual(names[:5], ["resume", "restart-thing", "rest-api", "omh-research", "my-res"])

    def test_scattered_matches_come_last_by_score_then_name(self) -> None:
        names = [c.name for c in slash.completions("rs", self.CATALOG)]
        direct = [n for n in names if "rs" in n]
        self.assertEqual(names[: len(direct)], direct)
        self.assertEqual(len(names), len(set(names)))

    def test_no_match_is_still_none(self) -> None:
        self.assertEqual(slash.completions("qqqq", self.CATALOG), [])

    def test_an_empty_prefix_still_offers_everything_once(self) -> None:
        names = [c.name for c in slash.completions("", self.CATALOG)]
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("restart-thing", names)


class ModelPickerTests(unittest.TestCase):
    ROWS = [
        ModelRow("gpt-5", "openai", "OpenAI", False),
        ModelRow("claude-sonnet-4-5", "anthropic", "Anthropic", True),
    ]

    def picker(self, query: str) -> ModelPicker:
        return ModelPicker(list(self.ROWS), current="gpt-5", query=query)

    def test_scattered_letters_find_a_row(self) -> None:
        self.assertEqual([row.model for row in self.picker("snt").visible()], ["claude-sonnet-4-5"])

    def test_substring_rows_come_before_subsequence_only_rows(self) -> None:
        rows = [ModelRow("a-s-n-t", "p", "P", False), ModelRow("xsntx", "p", "P", False)]
        shown = ModelPicker(rows, current="", query="snt").visible()
        self.assertEqual([row.model for row in shown], ["xsntx", "a-s-n-t"])
        self.assertEqual([row.model for row in ModelPicker(rows, current="", query="sn").visible()], ["xsntx", "a-s-n-t"])

    def test_nothing_matching_shows_the_empty_text(self) -> None:
        chooser = self.picker("zzq")
        self.assertEqual(chooser.visible(), [])
        from _tui_lines import line_text
        from omh.tui.theme import DEFAULT_THEME

        self.assertIn("no model matches", " ".join(line_text(line) for line in chooser.lines(70, DEFAULT_THEME, 6)))

    def test_a_long_paste_keeps_its_end_in_view_and_backspace_takes_a_whole_glyph(self) -> None:
        picker = ModelPicker(list(self.ROWS), current="")
        picker.handle_key(Paste("한" * 60 + unicodedata.normalize("NFD", "끝")))
        row, caret = picker._render_search_row(30, DEFAULT_THEME, "")
        text = line_text(row)
        self.assertTrue(text.startswith(" ⌕ …한") and text.endswith("한끝"), text)
        self.assertEqual(caret, cell_width(text))
        self.assertLess(caret, 30)
        picker.handle_key(Key(BACKSPACE))
        self.assertEqual(picker.query, "한" * 60)

    def test_an_empty_query_lists_every_row_in_order(self) -> None:
        self.assertEqual(self.picker("").visible(), self.ROWS)


class SessionPickerTests(unittest.TestCase):
    ROWS = [
        SessionRow("a", "Reply with ok", "", 0.0, 1),
        SessionRow("b", "Release notes", "", 0.0, 1),
        SessionRow("c", "Refactor the router", "", 0.0, 1),
    ]

    def test_scattered_letters_of_a_title_find_it(self) -> None:
        chooser = SessionPicker(list(self.ROWS), current="", query="rfr")
        self.assertEqual([row.id for row in chooser.visible()], ["c"])

    def test_substring_matches_come_first(self) -> None:
        chooser = SessionPicker(list(self.ROWS), current="", query="rel")
        self.assertEqual([row.id for row in chooser.visible()][0], "b")
        self.assertEqual(sorted(row.id for row in chooser.visible()), ["a", "b"])

    def test_typing_filters_the_same_way(self) -> None:
        chooser = SessionPicker(list(self.ROWS), current="")
        for char in "rfr":
            chooser.handle_key(Key(CHAR, char))
        self.assertEqual([row.id for row in chooser.visible()], ["c"])

    def test_equivalent_text_matches_in_both_session_lists_and_every_field(self) -> None:
        for (text, query), (stored, asked), profiles in itertools.product(UNICODE_CASES, FORMS, (None, ("",))):
            written, typed = unicodedata.normalize(stored, text), unicodedata.normalize(asked, query)
            for field in ("title", "preview"):
                with self.subTest(text=text, stored=stored, asked=asked, profiles=profiles, field=field):
                    row = SessionRow("s", **{"title": "", "preview": "", field: written}, started_at=0.0, message_count=1)
                    chooser = SessionPicker([row, *self.ROWS], current="", profiles=profiles)
                    chooser.handle_key(Paste(typed))
                    self.assertEqual(chooser.visible(), [row])
                    self.assertEqual(getattr(chooser.selected(), field), written)

    def test_exact_prefix_and_inner_titles_rank_the_same_in_every_form(self) -> None:
        titles = ("새 검색", "검은 색", "검색 고치기", "검색")
        for (stored, asked), profiles in itertools.product(FORMS, (None, ("",))):
            with self.subTest(stored=stored, asked=asked, profiles=profiles):
                rows = [SessionRow(str(at), unicodedata.normalize(stored, title), "", 0.0, 1)
                        for at, title in enumerate(titles)]
                chooser = SessionPicker(rows, current="", profiles=profiles, query=unicodedata.normalize(asked, "검색"))
                self.assertEqual([row.id for row in chooser.visible()], ["3", "2", "0", "1"])

    def test_the_table_cache_is_shared_by_equivalent_queries_and_dropped_by_a_rename(self) -> None:
        chooser = SessionPicker([SessionRow("a", "한글", "", 0.0, 1)], current="", profiles=("",), query="한글")
        found = chooser.visible()
        chooser.query = unicodedata.normalize("NFD", "한글")
        self.assertIs(chooser.visible(), found)
        chooser.query = "하"
        self.assertEqual(chooser.visible(), [])
        chooser.query = "한글"
        chooser.renamed("a", "other")
        self.assertEqual(chooser.visible(), [])

    def test_backspace_takes_a_whole_glyph_from_the_filter_and_the_new_title(self) -> None:
        for glyph in ("한", "ガ", "é", "👨‍👩‍👧"):
            with self.subTest(glyph=glyph):
                typed = Paste(unicodedata.normalize("NFD", glyph))
                chooser = SessionPicker(list(self.ROWS), current="")
                chooser.handle_key(typed)
                chooser.handle_key(Key(BACKSPACE))
                self.assertEqual(chooser.query, "")
                title = chooser.selected().title
                for event in (Key(CHAR, "r", ctrl=True), typed, Key(BACKSPACE)):
                    chooser.handle_key(event)
                self.assertEqual(chooser.title, title)

    def test_the_card_search_box_cuts_a_long_paste_between_glyphs(self) -> None:
        chooser = SessionPicker(list(self.ROWS), current="")
        chooser.handle_key(Paste("👨‍👩‍👧" * 30))
        box, caret = chooser._search_box(40, DEFAULT_THEME, False)
        text = line_text(box[1])
        self.assertEqual(text[text.index("…") + 1:].rstrip(" │"), "👨‍👩‍👧" * 14)
        self.assertEqual({line_width(line) for line in box}, {38})
        self.assertLess(caret, 37)

    def test_no_match_stays_empty(self) -> None:
        self.assertEqual(SessionPicker(list(self.ROWS), current="", query="zzq").visible(), [])


class RewindPickerTests(unittest.TestCase):
    ROWS = [RewindRow(1, "fix the router", 2, 4, 0.0), RewindRow(2, "write docs", 1, 0, 0.0)]

    def test_scattered_letters_find_a_prompt_and_substring_stays_first(self) -> None:
        self.assertEqual([row.row_id for row in RewindPicker(list(self.ROWS), query="fxr").visible()], [1])
        self.assertEqual([row.row_id for row in RewindPicker(list(self.ROWS), query="zzq").visible()], [])


    def test_equivalent_text_matches_and_backspace_takes_a_whole_glyph(self) -> None:
        for (text, query), (stored, asked) in itertools.product(UNICODE_CASES, FORMS):
            with self.subTest(text=text, stored=stored, asked=asked):
                row = RewindRow(3, unicodedata.normalize(stored, text), 3, 6, 0.0)
                chooser = RewindPicker([row, *self.ROWS])
                chooser.handle_key(Paste(unicodedata.normalize(asked, query)))
                self.assertEqual(chooser.visible(), [row])
                chooser.handle_key(Paste(unicodedata.normalize("NFD", "한")))
                chooser.handle_key(Key(BACKSPACE))
                self.assertEqual(chooser.query, unicodedata.normalize(asked, query))


class TailTests(unittest.TestCase):
    def test_substring_rows_keep_their_order_then_scattered_by_score(self) -> None:
        rows = ["x-a-b", "ab", "zab", "a_b", "qq"]
        self.assertEqual(subsequence_tail(rows, "ab", lambda r: (r,)), ["ab", "zab", "x-a-b", "a_b"])


if __name__ == "__main__":
    unittest.main()
