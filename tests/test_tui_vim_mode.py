"""Vim mode in the composer: Hermes' `display.vim_mode`, read from the active profile's config (#2434).

Off (the setting false, absent or not a true), every key does what it did
before. On, the main composer starts in INSERT and Esc goes to NORMAL, where
a character is a command and never text (`omh.tui.composer`, Vim mode). The
app gives Esc to the composer while it is in INSERT, so that press never
arms the clear or the rewind and never interrupts a turn; from NORMAL, Esc
does what it does without vim mode. Questions, pickers, the agent list and
the composers that stand in for the draft (a question's answer, a masked
secret, a tell row) keep their own keys. A clarify question's text field is the
one that is modal too: Esc leaves its INSERT, and in NORMAL Esc, Up and Down are
the question's again.

Every NORMAL command the docs list has a test here, with a count where it
takes one, over plain text, several lines, a paste chip, an image token and
clusters of more than one code point.
"""

from __future__ import annotations

import re
import string
import unittest
from unittest import mock

from _assertions import assert_contains, assert_excludes, assert_fields
from _tui_lines import line_text, without_badge
from test_tui_agent_view import agent_app
from test_tui_cc_look import working_rows
from test_tui_modes import SID, make_app, timed_app, type_text
from test_tui_subagents import FIRST
from test_tui_rewind import Clock
from _vim_input import (
    ESC, assert_move, assert_state_after, assert_text_after, send_keys as keys, state, type_and_escape,
)
from omh.tui import app as app_module
from omh.tui.app import DOUBLE_ESCAPE_SECONDS, App, PathItem, vim_mode
from omh.tui.composer import CANCEL, NONE, SUBMIT, VIM_INSERT, VIM_NORMAL, VIM_REPLACE, VIM_VISUAL, Composer
from omh.tui.gateway import ServerRequest
from omh.tui.screen import CURSOR_SHAPE_BEAM, CURSOR_SHAPE_BLOCK, CURSOR_SHAPE_DEFAULT, CURSOR_SHAPE_UNDERLINE
from omh.tui.keys import BACKSPACE, CHAR, DELETE, DOWN, ENTER, LEFT, TAB, UP, Key, KeyDecoder, Paste
from omh.tui.modes import chip_column, editing_label, info_line, mode_label
from omh.tui.frame import MODE_ACCEPT, MODE_NORMAL
from omh.tui.style import Span
from omh.tui.theme import DEFAULT_THEME
from omh.tui.width import line_width

FAMILY = "\U0001F468‍\U0001F469‍\U0001F467‍\U0001F466"
Q_ACUTE = "q́"
CHIP_TEXT = "one\ntwo\nthree\nfour\nfive"
CHIP = "[Pasted text #1 +5 lines]"
CLARIFY = {"questions": [{"qid": "q0", "question": "Why?"}]}  # answered with text


def normal(text: str, caret: int | None = None, *, command: str = "") -> Composer:
    """A vim composer holding `text`, in NORMAL, the caret at `caret` (else where Esc put it)."""
    composer = Composer(vim=True)
    composer.replace(0, 0, text)
    composer.handle(ESC)
    if caret is not None:
        composer.caret = caret
    if command:
        keys(composer, command)
    return composer


class OffTests(unittest.TestCase):
    def test_without_vim_mode_esc_cancels_and_a_letter_after_it_is_text(self) -> None:
        # The issue's probe: type hello, Esc, h.
        composer = Composer()
        keys(composer, "hello")
        self.assertEqual(composer.handle(ESC).kind, CANCEL)
        keys(composer, "h")
        self.assertEqual((composer.text, composer.caret, composer.vim_label), ("helloh", 6, ""))

    def test_a_legacy_alt_chord_still_types_its_key_and_alt_enter_adds_a_line(self) -> None:
        composer = Composer()
        composer.handle(Key(CHAR, "h", alt=True))
        composer.handle(Key(ENTER, alt=True))
        self.assertEqual(composer.text, "h\n")

    def test_turning_it_off_leaves_insert_and_drops_a_half_typed_command(self) -> None:
        composer = normal("abc", command="d")
        composer.set_vim(False)
        self.assertEqual((composer.vim, composer.normal, composer.pending), (False, False, False))
        assert_text_after(self, composer, "x", "abxc")


class InsertAndEscTests(unittest.TestCase):
    def test_it_starts_in_insert_where_keys_type_as_without_it(self) -> None:
        composer = Composer(vim=True)
        self.assertEqual(composer.vim_label, VIM_INSERT)
        keys(composer, "hjkl")
        composer.handle(Key(BACKSPACE))
        self.assertEqual(state(composer), ("hjk", 3, VIM_INSERT))

    def test_esc_goes_to_normal_reports_nothing_and_steps_back_onto_the_last_character(self) -> None:
        composer = Composer(vim=True)
        keys(composer, "hello")
        self.assertEqual(composer.handle(ESC).kind, NONE)
        self.assertEqual(state(composer), ("hello", 4, VIM_NORMAL))

    def test_esc_at_the_start_of_a_line_keeps_the_caret(self) -> None:
        composer = Composer(vim=True)
        keys(composer, "ab")
        composer.handle(Key(ENTER, shift=True))
        composer.handle(ESC)
        self.assertEqual(state(composer), ("ab\n", 3, VIM_NORMAL))

    def test_esc_in_normal_cancels_as_without_vim_mode(self) -> None:
        composer = normal("abc")
        self.assertEqual(composer.handle(ESC).kind, CANCEL)
        self.assertEqual(state(composer), ("abc", 2, VIM_NORMAL))

    def test_esc_in_normal_drops_a_half_typed_command_and_nothing_else(self) -> None:
        composer = normal("abc def", 0, command="2d")
        self.assertTrue(composer.pending)
        self.assertEqual(composer.handle(ESC).kind, NONE)
        self.assertFalse(composer.pending)
        assert_state_after(self, composer, "w", ("abc def", 4, VIM_NORMAL))  # a motion, not d2w

    def test_masked_input_is_never_modal(self) -> None:
        composer = Composer(masked=True, vim=True)
        self.assertEqual(composer.vim_label, "")
        keys(composer, "pw")
        self.assertEqual(composer.handle(ESC).kind, CANCEL)
        assert_text_after(self, composer, "x", "pwx")


class NormalNeverTypesTests(unittest.TestCase):
    def test_no_character_that_is_no_command_changes_the_text_or_moves_the_caret(self) -> None:
        commands = set("hl0^$wWbBeEjkgGiaIAoOxXdDcCsSryupPvV")
        others = [char for char in string.printable if char not in commands and not char.isspace()]
        others += [" ", "한", "é", FAMILY]
        for char in others:
            with self.subTest(char=char):
                composer = normal("one two", 2)
                self.assertEqual(composer.handle(Key(CHAR, char)).kind, NONE)
                label = f"{VIM_NORMAL} · SPC" if char == " " else VIM_NORMAL
                self.assertEqual(state(composer), ("one two", 2, label))

    def test_digits_are_a_count_and_never_text(self) -> None:
        composer = normal("abc", 0)
        assert_state_after(self, composer, "123456789", ("abc", 0, VIM_NORMAL))
        self.assertTrue(composer.pending)

    def test_a_key_that_arrives_while_a_command_is_half_typed_drops_it_and_does_nothing_else(self) -> None:
        for key in (Key(ENTER), Key(LEFT), Key(CHAR, "c", ctrl=True), Key(UP)):
            with self.subTest(key=key):
                composer = normal("abc", 1, command="d")
                self.assertEqual(composer.handle(key).kind, NONE)  # Enter sends nothing
                self.assertEqual((*state(composer), composer.pending), ("abc", 1, VIM_NORMAL, False))

    def test_a_paste_inserts_at_the_caret_and_stays_in_normal(self) -> None:
        composer = normal("ad", 1)
        composer.handle(Paste("bc"))
        self.assertEqual(state(composer), ("abcd", 3, VIM_NORMAL))


class MotionTests(unittest.TestCase):
    def test_h_and_l_stay_on_the_line_and_take_a_count(self) -> None:
        composer = normal("one\ntwo", 5)
        assert_move(self, composer, "h", 4)
        assert_move(self, composer, "h", 4)  # the line's first character
        assert_move(self, composer, "9l", 6)  # its last, never after it
        assert_move(self, composer, "2h", 4)

    def test_backspace_is_h_and_delete_is_x(self) -> None:
        composer = normal("abc", 2)
        composer.handle(Key(BACKSPACE))
        self.assertEqual(state(composer), ("abc", 1, VIM_NORMAL))
        composer.handle(Key(DELETE))
        self.assertEqual(state(composer), ("ac", 1, VIM_NORMAL))

    def test_zero_caret_and_dollar(self) -> None:
        composer = normal("x\n   indented line", 10)
        assert_move(self, composer, "0", 2)
        assert_move(self, composer, "^", 5)
        assert_move(self, composer, "$", 17)  # on the last character

    def test_w_b_e_move_by_words_between_blanks_with_a_count(self) -> None:
        text = "one two-2 three\nfour"
        composer = normal(text, 0)
        assert_move(self, composer, "w", 4)
        assert_move(self, composer, "2w", 8)  # keyword -> hyphen -> digit
        assert_move(self, composer, "2w", 16)  # across the line's end
        assert_move(self, composer, "b", 10)
        assert_move(self, composer, "5b", 0)
        assert_move(self, composer, "e", 2)
        assert_move(self, composer, "e", 6)
        assert_move(self, composer, "2e", 8)
        keys(composer, "9w")
        self.assertEqual(composer.caret, len(text) - 1)  # the end of the text, on its last character
        composer = normal(text, 0)
        assert_move(self, composer, "W", 4)
        assert_move(self, composer, "2W", 16)
        assert_move(self, composer, "B", 10)
        assert_move(self, composer, "3B", 0)
        assert_move(self, composer, "E", 2)
        assert_move(self, composer, "E", 8)
        keys(composer, "9W")
        self.assertEqual(composer.caret, len(text) - 1)

    def test_j_and_k_move_between_lines_and_walk_history_at_the_edges(self) -> None:
        composer = Composer(vim=True, history=["older"])
        keys(composer, "ab")
        composer.handle(Key(ENTER, shift=True))
        keys(composer, "cd")
        composer.handle(ESC)
        self.assertEqual(composer.caret, 4)
        assert_move(self, composer, "k", 1)
        assert_move(self, composer, "j", 4)
        keys(composer, "j")  # the last line: history forward, and there is none to go forward to
        self.assertEqual(composer.text, "ab\ncd")
        keys(composer, "3k")  # up a row, then into the history: one entry, whatever the count
        self.assertEqual(state(composer), ("older", 4, VIM_NORMAL))
        assert_text_after(self, composer, "j", "ab\ncd")  # the draft comes back

    def test_gg_and_G_go_to_the_first_and_the_last_line_or_line_n(self) -> None:
        composer = normal("  one\ntwo\n three", 3)
        assert_move(self, composer, "G", 11)  # the last line's first character that is no blank
        assert_move(self, composer, "gg", 2)
        assert_move(self, composer, "2G", 6)
        assert_move(self, composer, "3gg", 11)
        assert_move(self, composer, "9G", 11)  # past the last line, the last

    def test_a_huge_count_is_capped_and_stops_at_the_edge(self) -> None:
        composer = normal("abc def", 0, command="99999999999999999999l")
        self.assertEqual((composer.caret, composer.pending), (6, False))
        assert_state_after(self, composer, "99999999999999999999X", ("f", 0, VIM_NORMAL))

    def test_a_count_thousands_of_digits_long_is_capped_as_it_is_typed(self) -> None:
        composer = normal("abc", 2)
        keys(composer, "9" * 5000 + "h")  # int() of a string this long refuses on Python 3.11+
        self.assertEqual((composer.caret, composer.pending), (0, False))

    def test_the_drawn_caret_is_on_the_character_in_normal(self) -> None:
        composer = Composer(vim=True)
        keys(composer, "abc")
        self.assertEqual(composer.render(40, 3)[1], (0, 2 + 3))  # after c in INSERT (the prompt is two cells)
        composer.handle(ESC)
        self.assertEqual(composer.render(40, 3)[1], (0, 2 + 2))  # on c in NORMAL

    def test_a_g_then_another_key_does_nothing(self) -> None:
        composer = normal("abc def", 4)
        assert_state_after(self, composer, "gx", ("abc def", 4, VIM_NORMAL))


class InsertCommandTests(unittest.TestCase):
    def test_i_a_I_A(self) -> None:
        for command, caret, expected in (
            ("i", 1, "aXbc"), ("a", 1, "abXc"), ("I", 3, "  Xabc"), ("A", 1, "abcX"),
        ):
            with self.subTest(command=command):
                text = "  abc" if command == "I" else "abc"
                composer = normal(text, caret)
                keys(composer, command)
                self.assertEqual(composer.vim_label, VIM_INSERT)
                assert_text_after(self, composer, "X", expected)

    def test_o_and_O_open_a_line_below_and_above(self) -> None:
        composer = normal("one\ntwo", 1)
        assert_state_after(self, composer, "oX", ("one\nX\ntwo", 5, VIM_INSERT))
        composer = normal("one\ntwo", 5)
        assert_state_after(self, composer, "OX", ("one\nX\ntwo", 5, VIM_INSERT))

    def test_every_change_on_an_empty_composer_goes_to_insert(self) -> None:
        for command in ("cw", "ce", "cb", "c$", "C", "s", "cc", "S"):
            with self.subTest(command=command):
                composer = normal("")
                assert_state_after(self, composer, command, ("", 0, VIM_INSERT))

    def test_a_on_an_empty_composer_inserts_at_the_start(self) -> None:
        composer = normal("")
        assert_text_after(self, composer, "aX", "X")


class EditTests(unittest.TestCase):
    def test_x_and_X_with_a_count_stay_on_the_line(self) -> None:
        composer = normal("abcdef\nz", 1)
        assert_state_after(self, composer, "x", ("acdef\nz", 1, VIM_NORMAL))
        assert_state_after(self, composer, "9x", ("a\nz", 0, VIM_NORMAL))
        composer = normal("abcdef", 4)
        assert_state_after(self, composer, "2X", ("abef", 2, VIM_NORMAL))
        assert_state_after(self, composer, "X", ("aef", 1, VIM_NORMAL))

    def test_dd_with_a_count_and_on_the_last_line(self) -> None:
        composer = normal("one\ntwo\n  three\nfour", 4)
        keys(composer, "dd")
        self.assertEqual(state(composer), ("one\n  three\nfour", 6, VIM_NORMAL))  # on its first character not blank
        keys(composer, "9dd")
        self.assertEqual(state(composer), ("one", 0, VIM_NORMAL))  # the newline before it goes with the last line
        assert_state_after(self, composer, "dd", ("", 0, VIM_NORMAL))

    def test_D_and_C(self) -> None:
        composer = normal("one two\nx", 4)
        assert_state_after(self, composer, "D", ("one \nx", 3, VIM_NORMAL))
        composer = normal("one two\nx", 4)
        assert_state_after(self, composer, "CY", ("one Y\nx", 5, VIM_INSERT))

    def test_cc_S_s(self) -> None:
        for command in ("cc", "S"):
            with self.subTest(command=command):
                composer = normal("one\ntwo\nthree", 5)
                keys(composer, command + "X")
                self.assertEqual(state(composer), ("one\nX\nthree", 5, VIM_INSERT))
        composer = normal("one\ntwo\nthree", 0)
        assert_text_after(self, composer, "2ccX", "X\nthree")
        composer = normal("abcd", 1)
        assert_state_after(self, composer, "2sX", ("aXd", 2, VIM_INSERT))

    def test_r_replaces_characters_on_the_line(self) -> None:
        composer = normal("abcd", 1)
        assert_state_after(self, composer, "rX", ("aXcd", 1, VIM_NORMAL))
        assert_state_after(self, composer, "2rY", ("aYYd", 2, VIM_NORMAL))
        assert_state_after(self, composer, "9rZ", ("aYYd", 2, VIM_NORMAL))  # more than the line holds: nothing
        composer.handle(Key(CHAR, "r"))
        self.assertEqual(composer.handle(Key(ENTER)).kind, NONE)  # r then Enter: nothing replaced, nothing sent
        self.assertEqual(state(composer), ("aYYd", 2, VIM_NORMAL))

    def test_an_operator_with_each_motion(self) -> None:
        for command, caret, expected, after in (
            ("dw", 4, "one three", 4), ("d2w", 0, "three", 0), ("2dw", 0, "three", 0),
            ("dw", 8, "one two \nnext", 7),  # stops at the end of the line
            ("db", 8, "one three\nnext", 4), ("de", 4, "one  three\nnext", 4),
            ("d$", 4, "one \nnext", 3), ("d0", 4, "two three\nnext", 0), ("d^", 6, "  two three\nnext", 2),
            ("dl", 0, "ne two three\nnext", 0), ("dh", 2, "oe two three\nnext", 1),
        ):
            with self.subTest(command=command, caret=caret):
                text = "  one two three\nnext" if command == "d^" else "one two three\nnext"
                if command in ("dw", "d2w", "2dw") and caret != 8:
                    text = "one two three"
                composer = normal(text, caret)
                assert_state_after(self, composer, command, (expected, after, VIM_NORMAL))

    def test_cw_on_a_word_changes_to_its_end_and_on_blanks_to_the_next_word(self) -> None:
        for command, caret, expected in (
            ("cw", 4, "one X three"), ("cw", 5, "one tX three"), ("c2w", 0, "X three"),
            ("cw", 3, "oneXtwo three"), ("c$", 4, "one X"), ("ce", 0, "X two three"),
        ):
            with self.subTest(command=command, caret=caret):
                composer = normal("one two three", caret)
                keys(composer, command + "X")
                self.assertEqual((composer.text, composer.vim_label), (expected, VIM_INSERT))

    def test_an_operator_with_no_motion_it_knows_does_nothing(self) -> None:
        for command in ("dz", "dc", "yz", "dgz"):
            with self.subTest(command=command):
                composer = normal("one\ntwo", 1)
                keys(composer, command)
                self.assertEqual((*state(composer), composer.pending), ("one\ntwo", 1, VIM_NORMAL, False))


class SingleReplaceTests(unittest.TestCase):
    def test_counted_replace_cue_completes_and_undo_redo_dot_still_work(self) -> None:
        composer = normal("abcdef", 1)
        assert_state_after(self, composer, "2r", ("abcdef", 1, VIM_REPLACE))
        self.assertTrue(composer.normal)
        self.assertTrue(composer.pending)
        composer.handle(Key(CHAR, "X", shift=True))
        self.assertEqual(state(composer), ("aXXdef", 2, VIM_NORMAL))
        assert_text_after(self, composer, "u", "abcdef")
        composer.handle(Key(CHAR, "r", ctrl=True))
        self.assertEqual(composer.text, "aXXdef")
        assert_state_after(self, composer, "l.", ("aXXXXf", 4, VIM_NORMAL))

    def test_noncharacter_and_modified_followers_cancel_without_editing(self) -> None:
        for event in (Key(BACKSPACE), Key(DELETE), Key(ENTER), ESC, Key(LEFT), Key(UP),
                      Key(TAB), Key(TAB, shift=True), Key(CHAR, "t", ctrl=True),
                      Key(CHAR, "x", alt=True), Key(CHAR, "x", alt=True, protocol=True)):
            with self.subTest(event=event):
                composer = normal("abcd", 1, command="2r")
                self.assertEqual(composer.handle(event).kind, NONE)
                self.assertEqual(state(composer), ("abcd", 1, VIM_NORMAL))
                self.assertFalse(composer.pending)
                assert_text_after(self, composer, "x", "acd")  # cancelled counts cannot leak to the next command

    def test_literal_space_is_replacement_not_leader_and_failure_clears_cue(self) -> None:
        composer = normal("abc", 1)
        assert_state_after(self, composer, "r ", ("a c", 1, VIM_NORMAL))
        self.assertFalse(composer.leader)
        assert_state_after(self, composer, "9rX", ("a c", 1, VIM_NORMAL))
        self.assertFalse(composer.pending)
        composer = normal("")
        assert_state_after(self, composer, "rX", ("", 0, VIM_NORMAL))

    def test_uppercase_R_remains_unsupported(self) -> None:
        composer = normal("abc", 1)
        assert_state_after(self, composer, "R", ("abc", 1, VIM_NORMAL))
        self.assertFalse(composer.pending)

    def test_underline_constant_is_steady_deCSCUSR_four(self) -> None:
        self.assertEqual(CURSOR_SHAPE_UNDERLINE, "\x1b[4 q")

    def test_app_replace_owns_global_chords_and_reports_cue(self) -> None:
        for event in (Key(CHAR, "t", ctrl=True), Key(TAB, shift=True), Key(ENTER),
                      Key(BACKSPACE), Key(DELETE)):
            with self.subTest(event=event):
                app, client, _clock = vim_app()
                type_and_escape(app, "abc", then="0r")
                self.assertIn(VIM_REPLACE, info(app))
                before_mode = app.mode
                app._on_input(event)
                self.assertEqual(state(app.composer), ("abc", 0, VIM_NORMAL))
                self.assertFalse(app.composer.pending)
                self.assertEqual(app.mode, before_mode)
                self.assertEqual(client.calls, [])


class YankPutTests(unittest.TestCase):
    def test_yy_then_p_and_P_put_whole_lines_below_and_above(self) -> None:
        composer = normal("one\ntwo", 1)
        assert_state_after(self, composer, "yyjp", ("one\ntwo\none", 8, VIM_NORMAL))
        assert_state_after(self, composer, "ggP", ("one\none\ntwo\none", 0, VIM_NORMAL))

    def test_yw_and_a_count_on_p(self) -> None:
        composer = normal("ab cd", 0)
        assert_state_after(self, composer, "yw", ("ab cd", 0, VIM_NORMAL))  # a yank changes nothing
        assert_state_after(self, composer, "$2p", ("ab cdab ab ", 10, VIM_NORMAL))  # on the last character put

    def test_a_deletion_is_what_p_puts(self) -> None:
        composer = normal("abc", 0)
        assert_state_after(self, composer, "xp", ("bac", 1, VIM_NORMAL))
        composer = normal("one\ntwo", 0)
        assert_state_after(self, composer, "ddp", ("two\none", 4, VIM_NORMAL))
        composer = normal("abc def", 4)
        keys(composer, "dwP")  # dw leaves the caret on the blank, and P puts before it
        self.assertEqual(state(composer), ("abcdef ", 5, VIM_NORMAL))

    def test_p_with_nothing_taken_does_nothing(self) -> None:
        composer = normal("abc", 1)
        assert_state_after(self, composer, "pP", ("abc", 1, VIM_NORMAL))

    def test_the_register_outlives_a_submit(self) -> None:
        composer = normal("keep me", 0, command="yy")
        self.assertEqual(composer.handle(Key(ENTER)).kind, SUBMIT)
        composer.handle(ESC)
        assert_text_after(self, composer, "P", "keep me\n")


class RegisterChipTests(unittest.TestCase):
    def test_a_yanked_chip_put_after_the_draft_emptied_keeps_its_text_beside_a_new_chip(self) -> None:
        first, second = "A1\nA2\nA3\nA4\nA5", "B1\nB2\nB3\nB4\nB5"
        for empties in (Key(CHAR, "c", ctrl=True), Key(ENTER)):
            with self.subTest(empties=empties):
                composer = Composer(vim=True)
                composer.handle(Paste(first))
                composer.handle(ESC)
                keys(composer, "yy")
                composer.handle(empties)  # the labels count from 1 again
                composer.handle(Paste(second))  # the same shape: the same label as the yanked chip
                composer.handle(ESC)
                keys(composer, "p")
                self.assertEqual(sorted(composer.pastes.values()), [first, second])
                self.assertEqual(composer.handle(Key(ENTER)).text, f"{second}\n{first}")

    def test_a_chip_put_twice_into_its_own_draft_keeps_one_label(self) -> None:
        composer = Composer(vim=True)
        composer.handle(Paste(CHIP_TEXT))
        composer.handle(ESC)
        keys(composer, "yyp")
        self.assertEqual((composer.text, composer.pastes), (f"{CHIP}\n{CHIP}", {CHIP: CHIP_TEXT}))


class UndoTests(unittest.TestCase):
    def test_u_and_ctrl_r_undo_and_redo_with_a_count(self) -> None:
        composer = normal("one two three", 0)
        assert_text_after(self, composer, "dwdw", "three")
        assert_state_after(self, composer, "2u", ("one two three", 0, VIM_NORMAL))
        composer.handle(Key(CHAR, "r", ctrl=True))
        self.assertEqual(state(composer), ("two three", 0, VIM_NORMAL))
        composer.handle(Key(CHAR, "_", ctrl=True))  # the composer's own undo key works in NORMAL too
        self.assertEqual(composer.text, "one two three")

    def test_a_range_deletion_in_insert_splits_the_undo_step(self) -> None:
        for char in "uw":
            with self.subTest(ctrl=char):
                composer = normal("abc", command="a def")
                composer.handle(Key(CHAR, char, ctrl=True))
                composer.handle(ESC)
                for typed, expected in (("u", "abc def"), ("u", "abc")):
                    assert_text_after(self, composer, typed, expected)
                composer.handle(Key(CHAR, "r", ctrl=True))
                self.assertEqual(composer.text, "abc def")

    def test_a_deletion_after_retyping_the_starting_text_still_undoes(self) -> None:
        composer = normal("make test", command="az")
        composer.handle(Key(CHAR, "w", ctrl=True))
        assert_text_after(self, composer, "test", "make test")
        composer.handle(Key(CHAR, "u", ctrl=True))
        composer.handle(ESC)
        assert_text_after(self, composer, "u", "make test")

    def test_each_x_is_its_own_undo_step(self) -> None:
        composer = normal("abc", 0, command="xx")
        assert_text_after(self, composer, "u", "bc")

    def test_a_change_and_what_is_typed_after_it_are_one_step(self) -> None:
        composer = normal("one two", 4, command="cwsix")
        composer.handle(ESC)
        self.assertEqual(composer.text, "one six")
        assert_state_after(self, composer, "u", ("one two", 4, VIM_NORMAL))
        composer = normal("one", 0, command="otwo")
        composer.handle(ESC)
        assert_text_after(self, composer, "u", "one")

    def test_an_undo_lands_the_caret_on_a_character(self) -> None:
        composer = Composer(vim=True)
        keys(composer, "abc")
        composer.handle(ESC)
        keys(composer, "x")
        assert_state_after(self, composer, "u", ("abc", 2, VIM_NORMAL))
        assert_state_after(self, composer, "u", ("", 0, VIM_NORMAL))  # back to empty: the typed run was one step


class SubmitTests(unittest.TestCase):
    def test_enter_in_normal_submits_as_in_insert_and_the_next_prompt_starts_in_insert(self) -> None:
        composer = normal("send me")
        action = composer.handle(Key(ENTER))
        self.assertEqual((action.kind, action.text), (SUBMIT, "send me"))
        self.assertEqual(state(composer), ("", 0, VIM_INSERT))

    def test_enter_after_a_backslash_in_normal_sends(self) -> None:
        for text in ("use \\n", "end\\"):
            with self.subTest(text=text):
                composer = Composer(vim=True)
                keys(composer, text)
                composer.handle(ESC)
                action = composer.handle(Key(ENTER))
                self.assertEqual((action.kind, action.text), (SUBMIT, text))

    def test_a_backslash_then_enter_in_insert_still_adds_a_line(self) -> None:
        composer = Composer(vim=True)
        keys(composer, "end\\")
        self.assertEqual(composer.handle(Key(ENTER)).kind, NONE)
        self.assertEqual(composer.text, "end\n")

    def test_alt_enter_adds_a_line_in_either_mode(self) -> None:
        composer = Composer(vim=True)
        keys(composer, "a")
        composer.handle(Key(ENTER, alt=True))
        composer.handle(ESC)
        composer.handle(Key(ENTER, alt=True))
        self.assertEqual(composer.text, "a\n\n")


class ChipAndTokenTests(unittest.TestCase):
    def chipped(self) -> Composer:
        composer = Composer(vim=True)
        keys(composer, "a ")
        composer.handle(Paste(CHIP_TEXT))
        keys(composer, " b")
        composer.handle(ESC)
        self.assertEqual(composer.text, f"a {CHIP} b")
        return composer

    def test_a_chip_is_one_character_to_motions(self) -> None:
        composer = self.chipped()
        assert_move(self, composer, "0w", 2)
        keys(composer, "l")
        self.assertEqual(composer.caret, 2 + len(CHIP))
        assert_move(self, composer, "h", 2)
        keys(composer, "e")
        self.assertEqual(composer.caret, 2 + len(CHIP) + 1)  # past the chip's own blanks
        assert_move(self, composer, "b", 2)

    def test_x_takes_a_chip_whole_and_p_puts_it_back_with_its_text(self) -> None:
        composer = self.chipped()
        composer.caret = 2
        keys(composer, "x")
        self.assertEqual((composer.text, composer.pastes), ("a  b", {}))
        keys(composer, "P")
        self.assertEqual((composer.text, composer.pastes), (f"a {CHIP} b", {CHIP: CHIP_TEXT}))
        self.assertEqual(composer.handle(Key(ENTER)).text, f"a {CHIP_TEXT} b")

    def test_the_caret_never_lands_inside_a_chip_at_the_end_of_a_line(self) -> None:
        composer = Composer(vim=True)
        composer.handle(Paste(CHIP_TEXT))
        composer.handle(ESC)
        self.assertEqual(composer.caret, 0)  # on the chip: it is the line's one character
        assert_move(self, composer, "$", 0)

    def test_dw_over_a_chip_and_undo_put_it_back(self) -> None:
        composer = self.chipped()
        composer.caret = 2
        keys(composer, "dw")
        self.assertEqual((composer.text, composer.pastes), ("a b", {}))
        keys(composer, "u")
        self.assertEqual((composer.text, composer.pastes), (f"a {CHIP} b", {CHIP: CHIP_TEXT}))

    def test_an_image_token_is_one_character_and_p_gives_the_same_image_a_token_of_its_own(self) -> None:
        composer = Composer(vim=True)
        keys(composer, "see")
        image = object()
        composer.insert_image("[Image #1]", image)
        composer.handle(ESC)
        (token,) = composer.images
        self.assertEqual(composer.text, f"see {token} ")
        composer.caret = 4
        keys(composer, "x")
        self.assertEqual((composer.text, composer.images), ("see  ", {}))
        keys(composer, "2P")
        tokens = [ch for ch in composer.text if ch in composer.images]
        self.assertEqual(len(tokens), 2)
        self.assertEqual({composer.images[ch][1] for ch in tokens}, {image})
        action = composer.handle(Key(ENTER))
        self.assertEqual(action.text, "see [Image #1][Image #1] ")
        self.assertEqual([item for _label, item in action.images], [image, image])


class ClusterTests(unittest.TestCase):
    def test_a_cluster_of_several_code_points_is_one_character(self) -> None:
        for cluster in (FAMILY, Q_ACUTE, "한"):
            with self.subTest(cluster=cluster):
                text = f"a{cluster}b"
                composer = normal(text, 0)
                assert_move(self, composer, "l", 1)
                keys(composer, "l")
                self.assertEqual(composer.caret, 1 + len(cluster))
                assert_state_after(self, composer, "hx", ("ab", 1, VIM_NORMAL))
                assert_text_after(self, composer, "P", text)

    def test_esc_steps_back_over_a_whole_cluster(self) -> None:
        composer = Composer(vim=True)
        keys(composer, "a")
        composer.handle(Paste(FAMILY))
        composer.handle(ESC)
        self.assertEqual(composer.caret, 1)

    def test_r_with_a_cluster_replaces_a_cluster(self) -> None:
        composer = normal(f"a{FAMILY}b", 1)
        composer.handle(Key(CHAR, "r"))
        composer.handle(Key(CHAR, "x"))
        self.assertEqual(composer.text, "axb")


class AltChordTests(unittest.TestCase):
    def test_a_legacy_alt_chord_in_insert_is_esc_then_its_key(self) -> None:
        # What ESC h in one read decodes to on a terminal that sends no key reports.
        (event,) = KeyDecoder().feed(b"\x1bh")
        self.assertEqual(event, Key(CHAR, "h", alt=True))
        composer = Composer(vim=True)
        keys(composer, "abc")
        self.assertEqual(composer.handle(event).kind, NONE)
        self.assertEqual(state(composer), ("abc", 1, VIM_NORMAL))  # Esc onto c, then h onto b

    def test_esc_and_then_a_key_in_two_reads_are_two_keys(self) -> None:
        decoder = KeyDecoder()
        self.assertEqual(decoder.feed(b"\x1b"), [])
        self.assertEqual(decoder.feed(b"x"), [ESC, Key(CHAR, "x")])
        composer = Composer(vim=True)
        keys(composer, "abc")
        for event in (ESC, Key(CHAR, "x")):
            composer.handle(event)
        self.assertEqual(state(composer), ("ab", 1, VIM_NORMAL))

    def test_alt_b_and_alt_f_stay_word_moves_in_insert(self) -> None:
        composer = Composer(vim=True)
        keys(composer, "one two")
        composer.handle(Key(CHAR, "b", alt=True))
        self.assertEqual(state(composer), ("one two", 4, VIM_INSERT))
        composer.handle(Key(CHAR, "f", alt=True))
        self.assertEqual(state(composer), ("one two", 7, VIM_INSERT))

    def test_a_reported_alt_chord_is_a_genuine_alt_and_does_nothing(self) -> None:
        (event,) = KeyDecoder().feed(b"\x1b[104;3u")  # kitty CSI u: Alt+h
        self.assertEqual((event, event.protocol), (Key(CHAR, "h", alt=True), True))
        for start_normal in (False, True):
            with self.subTest(normal=start_normal):
                composer = Composer(vim=True)
                keys(composer, "abc")
                if start_normal:
                    composer.handle(ESC)
                before = state(composer)
                composer.handle(event)
                self.assertEqual(state(composer), before)

    def test_a_legacy_alt_chord_in_normal_is_its_key(self) -> None:
        composer = normal("abc", 2)
        composer.handle(Key(CHAR, "x", alt=True))
        self.assertEqual(state(composer), ("ab", 1, VIM_NORMAL))


class ConfigTests(unittest.TestCase):
    def test_vim_mode_reads_display_vim_mode_and_only_a_true_turns_it_on(self) -> None:
        for value, on in (
            (True, True), ("true", True), (" Yes ", True), ("on", True), ("1", True),
            (False, False), ("false", False), ("no", False), ("garbage", False), (1, True), (2, True), (0, False),
            (None, False), ({}, False), ([], False),
        ):
            with self.subTest(value=value):
                self.assertEqual(vim_mode({"config": {"display": {"vim_mode": value}}}), on)
        for result in ({}, {"config": None}, {"config": {}}, {"config": {"display": None}}, {"config": {"display": {}}}):
            with self.subTest(result=result):
                self.assertFalse(vim_mode(result))

    def test_the_settings_answer_turns_it_on_and_off_for_the_main_composer(self) -> None:
        app, _client = make_app()
        self.assertFalse(app.composer.vim)
        app._take_settings({"config": {"display": {"vim_mode": True}}})
        self.assertEqual(app.composer.vim_label, VIM_INSERT)
        app._on_input(ESC)
        app._take_settings({"config": {"display": {"vim_mode": True}}})  # again (a respawn): NORMAL stays
        self.assertEqual(app.composer.vim_label, VIM_NORMAL)
        app._take_settings({"config": {"display": {}}})
        self.assertEqual(app.composer.vim_label, "")

    def test_it_reaches_the_draft_set_aside_and_a_questions_open_field(self) -> None:
        # A question can arrive before the settings do (a reattach); a secret's composer stays plain.
        for method, params, modal in (("clarify", CLARIFY, True), ("sudo", {}, False)):
            app, _client, _now = timed_app()
            draft = app.composer
            app._on_server_request(ServerRequest("srq-1", method, params))
            self.assertIsNot(app.composer, draft)
            app._take_settings({"config": {"display": {"vim_mode": True}}})
            self.assertEqual((draft.vim, app.composer.vim), (True, modal))


def vim_app(**options: object) -> tuple[App, object, Clock]:
    clock = Clock()
    app, client = make_app(clock=clock, **options)
    app._take_settings({"config": {"display": {"vim_mode": True}}})
    return app, client, clock


def info(app: App, cols: int = 80) -> str:
    return without_badge(line_text(app._info_line(cols)))


class AppEscTests(unittest.TestCase):
    def test_with_vim_mode_off_esc_esc_still_clears_and_rewinds(self) -> None:
        clock = Clock()
        app, client = make_app(clock=clock)
        app._take_settings({"config": {"display": {"vim_mode": False}}})
        type_and_escape(app, "a draft")
        app._on_input(ESC)
        self.assertEqual((app.composer.text, app.composer.history), ("", ["a draft"]))
        app._on_input(ESC)
        app._on_input(ESC)
        self.assertEqual(client.calls, [("session.history", {"session_id": SID})])

    def test_esc_in_insert_never_arms_the_clear_and_esc_from_normal_does_what_esc_does(self) -> None:
        app, client, clock = vim_app()
        type_and_escape(app, "a draft")
        self.assertEqual((app.composer.text, app.composer.vim_label, app.escape_armed), ("a draft", VIM_NORMAL, None))
        clock.now += DOUBLE_ESCAPE_SECONDS / 4
        app._on_input(ESC)
        self.assertEqual(app.escape_armed, ("clear", clock.now))
        clock.now += DOUBLE_ESCAPE_SECONDS / 4
        app._on_input(ESC)
        self.assertEqual((app.composer.text, app.composer.history), ("", ["a draft"]))
        self.assertEqual(client.calls, [])

    def test_esc_on_an_empty_idle_composer_goes_to_normal_and_only_then_arms_the_rewind(self) -> None:
        app, client, _clock = vim_app()
        app._on_input(ESC)
        self.assertIsNone(app.escape_armed)
        app._on_input(ESC)
        self.assertNotIn("session.history", [name for name, _params in client.calls])
        app._on_input(ESC)
        self.assertEqual(client.calls, [("session.history", {"session_id": SID})])

    def test_esc_never_interrupts_a_turn_at_once_and_twice_from_normal_it_does(self) -> None:
        app, client, clock = vim_app(busy=True)
        app._on_input(ESC)
        self.assertEqual((client.calls, app.composer.vim_label, app.escape_armed), ([], VIM_NORMAL, None))
        app._on_input(ESC)  # Esc pressed twice to leave INSERT only arms the interrupt
        self.assertEqual(client.calls, [])
        self.assertIn("esc again to interrupt", info(app))
        clock.now += DOUBLE_ESCAPE_SECONDS / 2
        app._on_input(ESC)
        self.assertEqual([name for name, _params in client.calls], ["session.interrupt"])

    def test_an_armed_interrupt_lapses_after_the_window(self) -> None:
        app, client, clock = vim_app(busy=True)
        app._on_input(ESC)
        app._on_input(ESC)
        clock.now += DOUBLE_ESCAPE_SECONDS + 0.1
        app._on_input(ESC)
        self.assertEqual(client.calls, [])

    def test_with_vim_mode_off_one_esc_still_interrupts(self) -> None:
        app, client = make_app(busy=True)
        app._on_input(ESC)
        self.assertEqual([name for name, _params in client.calls], ["session.interrupt"])

    def test_insert_between_two_escs_takes_back_the_armed_clear(self) -> None:
        app, _client, _clock = vim_app()
        type_and_escape(app, "draft")  # NORMAL
        app._on_input(ESC)  # arms the clear
        type_text(app, "i")
        self.assertIsNone(app.escape_armed)
        app._on_input(ESC)  # NORMAL again
        app._on_input(ESC)  # arms again, clears nothing
        self.assertEqual(app.composer.text, "draft")

    def test_esc_drops_a_half_typed_command_before_it_arms_anything(self) -> None:
        app, _client, _clock = vim_app()
        type_and_escape(app, "draft", then="d")
        app._on_input(ESC)
        self.assertEqual((app.composer.pending, app.escape_armed), (False, None))

    def test_dropping_a_half_typed_command_takes_back_an_armed_clear(self) -> None:
        app, _client, _clock = vim_app()
        type_and_escape(app, "keep")  # NORMAL
        app._on_input(ESC)  # arms the clear
        type_and_escape(app, "d")  # drops the d, and the armed clear with it
        app._on_input(ESC)  # arms again
        self.assertEqual(app.composer.text, "keep")

    def test_normal_letters_never_type_in_the_app(self) -> None:
        app, client, _clock = vim_app()
        type_and_escape(app, "hello", then="zqZQ!@#")
        self.assertEqual(app.composer.text, "hello")
        type_text(app, "0x")
        self.assertEqual(app.composer.text, "ello")
        app._on_input(Key(ENTER))
        self.assertEqual(client.named("prompt.submit")[-1]["text"], "ello")
        self.assertEqual(app.composer.vim_label, VIM_INSERT)

    def test_bytes_a_legacy_terminal_sends_decode_and_dispatch_as_vim_keys(self) -> None:
        app, client, _clock = vim_app()
        now = [0.0]
        decoder = KeyDecoder(lambda: now[0])
        for chunk in (b"hello world", b"\x1b", b"0dw", b"\x1bA", b"!\r"):  # ESC A in one read: Esc, then A
            now[0] += 0.1  # a read a tenth of a second after the one before, as typing brings them
            for event in decoder.feed(chunk):
                app._on_input(event)
        self.assertEqual(client.named("prompt.submit")[-1]["text"], "world!")
        self.assertEqual((app.composer.text, app.composer.vim_label), ("", VIM_INSERT))

    def test_ctrl_r_redoes_in_normal_and_searches_the_history_in_insert(self) -> None:
        app, _client, _clock = vim_app()
        type_and_escape(app, "one two", then="0dwu")
        app._on_input(Key(CHAR, "r", ctrl=True))
        self.assertEqual((app.composer.text, app.search), ("two", None))
        type_text(app, "i")
        app._on_input(Key(CHAR, "r", ctrl=True))
        self.assertIsNotNone(app.search)


class AppOwnersTests(unittest.TestCase):
    def test_an_approval_keeps_its_keys(self) -> None:
        app, client, now = timed_app()
        app._take_settings({"config": {"display": {"vim_mode": True}}})
        type_and_escape(app, "draft")
        app._on_server_request(ServerRequest("srq-1", "approval", {"command": "rm -rf ./x"}))
        now[0] += 1.0
        app._on_input(Key(CHAR, "d"))  # deny, as without vim mode, and no dd on the draft
        self.assertEqual(client.answers[0][0], "srq-1")
        self.assertEqual(app.composer.text, "draft")

    def field_app(self, params: dict = CLARIFY) -> tuple[App, object, Clock]:
        app, client, clock = vim_app()
        app._on_server_request(ServerRequest("srq-1", "clarify", params))
        clock.now += 1.0
        return app, client, clock

    def test_a_questions_field_takes_esc_once_to_leave_insert_and_twice_to_cancel(self) -> None:
        app, client, _ = self.field_app()
        type_text(app, "hjkl")
        self.assertIn(VIM_INSERT, info(app))
        app._slot_lines(80, 20)
        self.assertIn("esc normal", app.slot.keys_while(True)[0])
        app._on_input(ESC)
        self.assertEqual((app.composer.text, client.answers), ("hjkl", []))
        self.assertIsNotNone(app.slot)
        self.assertIn(VIM_NORMAL, info(app))
        with mock.patch.object(app.terminal, "set_cursor_shape") as shaped:
            app._sync_cursor_shape()
        shaped.assert_called_with(CURSOR_SHAPE_BLOCK)
        app._slot_lines(80, 20)
        self.assertIn("esc cancels", app.slot.keys_while(True)[0])
        app._on_input(ESC)
        self.assertEqual([request for request, _ in client.answers], ["srq-1"])
        self.assertTrue(app.composer.vim)  # the draft comes back, modal

    def test_enter_sends_the_fields_text_from_normal(self) -> None:
        app, client, _ = self.field_app()
        type_and_escape(app, "abc", then="0x")
        app._on_input(Key(ENTER))
        self.assertEqual(len(client.answers), 1)
        self.assertIn("'bc'", str(client.answers[0]))

    def test_a_pending_model_change_does_not_hold_the_fields_answer(self) -> None:
        app, client, _ = self.field_app()
        type_and_escape(app, "abc")
        with mock.patch.object(app, "_pending_setting_block", return_value="model change pending"):
            app._on_input(Key(ENTER))
        self.assertEqual(len(client.answers), 1)

    def test_g_and_r_followers_in_a_field_are_the_commands(self) -> None:
        app, client, _ = self.field_app()
        type_and_escape(app, "one two", then="0rX")
        self.assertEqual(app.composer.text, "Xne two")
        type_text(app, "$gg")
        self.assertEqual(app.composer.caret, 0)
        for prefix in ("g", "r", "d"):
            for event in (ESC, Key(DOWN), Key(CHAR, "t", ctrl=True), Key(CHAR, "c", ctrl=True)):
                with self.subTest(prefix=prefix, event=event):
                    type_text(app, prefix)
                    app._on_input(event)
                    if prefix != "d":  # an operator keeps waiting through a chord, as on the draft
                        self.assertFalse(app.composer.pending)
                    self.assertEqual((app.composer.text, client.answers), ("Xne two", []))
                    self.assertIsNotNone(app.slot)
                    app.composer._drop_pending()

    def test_a_visual_selection_shows_on_the_fields_row(self) -> None:
        app, client, _ = self.field_app({"questions": [{"qid": "q0", "question": "Why?", "choices": ["a", "b"]}]})
        type_and_escape(app, "abc", then="0vl")

        def reversed_text() -> str:
            return "".join(span.text for line in app._slot_lines(80, 20) for span in line if span.style.reverse)

        self.assertEqual(reversed_text(), "ab")
        app._on_input(ESC)  # leaves VISUAL, not the question
        self.assertEqual((reversed_text(), client.answers), ("", []))

    def test_an_open_ended_questions_hint_says_esc_goes_to_normal(self) -> None:
        app, _, _ = self.field_app({"questions": [{"qid": "q0", "question": "Why?"}]})

        def shown() -> str:
            return "".join(span.text for line in app._slot_lines(80, 20) for span in line)

        type_text(app, "abc")
        self.assertIn("esc normal", shown())
        app._on_input(ESC)
        self.assertIn("esc cancels", shown())

    def test_ctrl_v_ends_a_selection_in_the_field(self) -> None:
        app, _, _ = self.field_app()
        type_and_escape(app, "abc", then="0vf")
        app._on_input(Key(CHAR, "v", ctrl=True))
        self.assertFalse(app.composer.visual)
        self.assertFalse(app.composer.pending)

    def test_a_scrolled_wide_field_keeps_the_selected_character_in_view(self) -> None:
        app, _, _ = self.field_app({"questions": [{"qid": "q0", "question": "Why?", "choices": ["a", "b"]}]})
        type_text(app, "x")
        app._on_input(Paste("\u754c" * 30 + "b"))
        app._on_input(ESC)
        type_text(app, "v")
        for width in range(30, 70):
            with self.subTest(width=width):
                rows = app._slot_lines(width, 20)
                self.assertEqual("".join(s.text for line in rows for s in line if s.style.reverse), "b")

    def test_leaving_the_field_for_the_list_reopens_it_in_insert(self) -> None:
        app, client, _ = self.field_app({"questions": [{"qid": "q0", "question": "Why?", "choices": ["a", "b"]}]})
        type_and_escape(app, "abc")
        app._on_input(Key(UP))
        self.assertTrue(app.slot.picking)
        self.assertNotIn(VIM_NORMAL, info(app))
        type_text(app, "z")
        self.assertEqual(app.composer.vim_label, VIM_INSERT)
        self.assertIn("z", app.composer.text)
        self.assertEqual(client.answers, [])

    def test_the_next_question_starts_in_insert_with_nothing_to_undo(self) -> None:
        two = {"questions": [{"qid": "q0", "question": "Why?"}, {"qid": "q1", "question": "How?"}]}
        app, client, clock = self.field_app(two)
        type_and_escape(app, "first")
        app._on_input(Key(ENTER))
        clock.now += 1.0
        self.assertEqual((app.composer.text, app.composer.vim_label), ("", VIM_INSERT))
        type_and_escape(app, "", then="u")
        self.assertEqual(app.composer.text, "")

    def test_without_vim_mode_one_esc_still_cancels_the_field(self) -> None:
        app, client, now = timed_app()
        app._on_server_request(ServerRequest("srq-1", "clarify", CLARIFY))
        now[0] += 1.0
        type_text(app, "hjkl")
        app._on_input(ESC)
        self.assertEqual(len(client.answers), 1)

    def test_a_masked_secret_is_not_modal(self) -> None:
        app, client, now = timed_app()
        app._take_settings({"config": {"display": {"vim_mode": True}}})
        app._on_server_request(ServerRequest("srq-1", "sudo", {}))
        now[0] += 1.0
        type_text(app, "dd")
        app._on_input(Key(ENTER))
        self.assertEqual(client.answers, [("srq-1", {"result": {"value": "dd"}})])

    def test_the_agent_list_keeps_its_keys(self) -> None:
        app, client = agent_app()
        app._take_settings({"config": {"display": {"vim_mode": True}}})
        app._on_input(ESC)  # NORMAL, and no interrupt
        app._on_input(Key(DOWN))
        self.assertEqual(app.list_selected, FIRST)
        type_text(app, "ddp")  # keys of no use to the list do nothing there, and never reach the draft
        self.assertEqual((app.composer.text, app.list_selected), ("", FIRST))
        self.assertNotIn(VIM_NORMAL, info(app))  # the list has the keys: no editing mode is said
        app._on_input(ESC)
        self.assertIsNone(app.list_selected)
        self.assertEqual(app.composer.vim_label, VIM_NORMAL)
        self.assertNotIn("session.interrupt", [name for name, _params in client.calls])

    def test_the_tell_row_composer_is_not_modal_and_the_draft_stays_modal(self) -> None:
        app, _client, _clock = vim_app()
        type_and_escape(app, "my draft")
        draft = app.composer
        app._open_tell()
        self.assertIs(app._draft(), draft)
        self.assertFalse(app.composer.vim)
        self.assertNotIn(VIM_NORMAL, info(app))
        type_text(app, "hjkl")
        self.assertEqual(app.composer.text, "hjkl")
        app._take_settings({"config": {"display": {"vim_mode": True}}})  # an answer meanwhile reaches the draft only
        self.assertFalse(app.composer.vim)
        app._on_input(ESC)  # leaves the tell row, as without vim mode
        self.assertIs(app.composer, draft)
        self.assertEqual((app.composer.text, app.composer.vim_label), ("my draft", VIM_NORMAL))


class AppMenuTests(unittest.TestCase):
    def test_esc_from_insert_closes_the_path_menu_and_tab_then_completes_nothing(self) -> None:
        app, _client, _clock = vim_app()
        type_text(app, "see @src/ma")
        app.path_word = "@src/ma"
        app.path_items = [PathItem("@src/main.py", "src/main.py", "file")]
        app._on_input(ESC)
        self.assertEqual(app._menu_rows(), [])
        app._track_path_token()  # the loop's next pass asks for no matches in NORMAL
        self.assertEqual((app.path_items, app.path_due), ([], None))
        app._on_input(Key(TAB))
        self.assertEqual(app.composer.text, "see @src/ma")

    def test_esc_from_insert_closes_the_slash_menu_and_enter_sends_what_is_typed(self) -> None:
        app, client, _clock = vim_app()
        type_text(app, "/mod")
        self.assertTrue(app._menu_rows())
        app._on_input(ESC)
        self.assertEqual(app._menu_rows(), [])
        type_text(app, "x")  # an edit in NORMAL opens no menu either
        self.assertEqual((app.composer.text, app._menu_rows()), ("/mo", []))
        type_text(app, "a")  # back in INSERT the menu is back
        self.assertTrue(app._menu_rows())
        app._on_input(ESC)
        app._on_input(Key(ENTER))
        self.assertEqual(client.named("slash.exec")[-1]["command"], "mo")

    def test_with_vim_mode_off_esc_still_closes_the_menu_and_keeps_the_mode(self) -> None:
        app, _client = make_app()
        type_and_escape(app, "/mod")
        self.assertEqual((app._menu_rows(), app.composer.normal), ([], False))


class AppMenuBurstTests(unittest.TestCase):
    def test_esc_a_key_and_tab_in_one_read_complete_nothing_in_normal(self) -> None:
        # A legacy terminal sends Esc and the next key in one read as an Alt chord, which never reaches `_escape`:
        # the `@` menu is still set, and Tab must not complete it against NORMAL's caret.
        app, _client, _clock = vim_app()
        type_text(app, "see @src/ma")
        app.path_word = "@src/ma"
        app.path_items = [PathItem("@src/main.py", "src/main.py", "file")]
        for event in KeyDecoder().feed(b"\x1bl\t"):
            app._on_input(event)
        self.assertEqual((app.composer.text, app.composer.vim_label), ("see @src/ma", VIM_NORMAL))
        self.assertEqual(app._menu_rows(), [])


class WorkingRowHintTests(unittest.TestCase):
    def test_the_interrupt_hint_names_the_keys_that_interrupt(self) -> None:
        app, _client = make_app(busy=True)
        self.assertTrue(working_rows(app)[0].endswith("esc to interrupt)"))  # vim off: one Esc, as before
        app, _client, _clock = vim_app(busy=True)
        self.assertNotIn("interrupt", working_rows(app)[0])  # INSERT: Esc goes to NORMAL first
        app._on_input(ESC)
        self.assertTrue(working_rows(app)[0].endswith("esc esc to interrupt)"), working_rows(app))


class InfoLineTests(unittest.TestCase):
    def test_the_line_names_the_editing_mode_only_while_vim_mode_is_on(self) -> None:
        app, _client = make_app()
        self.assertNotIn(VIM_INSERT, info(app))
        app._take_settings({"config": {"display": {"vim_mode": True}}})
        self.assertEqual(info(app).split()[0], VIM_INSERT)
        app._on_input(ESC)
        self.assertEqual(info(app).split()[0], VIM_NORMAL)

    def test_it_comes_before_the_mode_label_and_keeps_its_word_while_the_label_shortens(self) -> None:
        for width in (80, 40, 24, 16):
            with self.subTest(width=width):
                line = line_text(info_line(mode=MODE_ACCEPT, width=width, theme=DEFAULT_THEME, editing=VIM_NORMAL))
                self.assertTrue(line.startswith(VIM_NORMAL + " · ⏵⏵"), line)

    def test_it_is_among_the_last_things_on_a_narrow_line(self) -> None:
        line = line_text(info_line(mode=MODE_NORMAL, width=12, theme=DEFAULT_THEME, editing=VIM_INSERT,
                                   right=((Span("x" * 30),),)))
        self.assertEqual(line.strip(), VIM_INSERT)

    def test_the_agent_count_starts_after_it(self) -> None:
        self.assertEqual(chip_column(MODE_NORMAL, DEFAULT_THEME, VIM_INSERT), len(VIM_INSERT) + 3)
        label = editing_label(VIM_INSERT, MODE_ACCEPT, DEFAULT_THEME)
        self.assertEqual(chip_column(MODE_ACCEPT, DEFAULT_THEME, VIM_INSERT), line_width(label) + 3)
        self.assertEqual(editing_label("", MODE_ACCEPT, DEFAULT_THEME), mode_label(MODE_ACCEPT, DEFAULT_THEME))


class CursorShapeTests(unittest.TestCase):
    """The terminal's cursor follows the editing mode (DECSCUSR): a beam in INSERT, a block in NORMAL."""

    @staticmethod
    def shapes(app: App) -> list[str]:
        app.terminal.writes.clear()
        app._render()
        return [shape for text in app.terminal.writes for shape in re.findall(r"\x1b\[\d q", text)]

    def test_the_escape_bytes_are_steady_beam_steady_block_and_default(self) -> None:
        self.assertEqual(
            (CURSOR_SHAPE_BEAM, CURSOR_SHAPE_BLOCK, CURSOR_SHAPE_DEFAULT),
            ("\x1b[6 q", "\x1b[2 q", "\x1b[0 q"),
        )

    def test_the_shape_follows_insert_and_normal_and_is_written_only_when_it_changes(self) -> None:
        app, _client = make_app()
        app._take_settings({"config": {"display": {"vim_mode": True}}})
        self.assertEqual(self.shapes(app), [CURSOR_SHAPE_BEAM])
        self.assertEqual(self.shapes(app), [])
        app._on_input(ESC)
        self.assertEqual(self.shapes(app), [CURSOR_SHAPE_BLOCK])
        app._on_input(Key(CHAR, "i"))
        self.assertEqual(self.shapes(app), [CURSOR_SHAPE_BEAM])

    def test_leader_keeps_block_and_replace_uses_underline(self) -> None:
        app, _client, _clock = vim_app()
        type_and_escape(app, "abc")
        self.assertEqual(self.shapes(app), [CURSOR_SHAPE_BLOCK])
        app._on_input(Key(CHAR, " "))
        self.assertEqual(self.shapes(app), [])
        app._on_input(ESC)
        app._on_input(Key(CHAR, "r"))
        self.assertEqual(self.shapes(app), [CURSOR_SHAPE_UNDERLINE])
        self.assertIn("REPLACE", info(app))
        app._on_input(Key(CHAR, "z"))
        self.assertEqual(self.shapes(app), [CURSOR_SHAPE_BLOCK])

    def test_search_and_text_question_use_beam_with_vim_on(self) -> None:
        for method in ("search", "secret"):
            with self.subTest(method=method):
                app, _client, _clock = vim_app()
                app._on_input(ESC)
                self.shapes(app)
                if method == "search":
                    app._on_input(Key(CHAR, " "))
                    app._on_input(Key(CHAR, "r"))
                else:
                    app._on_server_request(ServerRequest("srq-1", "secret", {"prompt": "token"}))
                self.assertEqual(self.shapes(app), [CURSOR_SHAPE_BEAM])

    def test_without_vim_mode_the_terminal_keeps_its_own_shape(self) -> None:
        app, _client = make_app()
        self.assertEqual(self.shapes(app), [])
        self.assertIsNone(app.terminal.cursor_shape)

    def test_turning_vim_mode_off_or_leaving_gives_the_terminals_shape_back(self) -> None:
        app, _client = make_app()
        app._take_settings({"config": {"display": {"vim_mode": True}}})
        self.shapes(app)
        app._take_settings({"config": {"display": {"vim_mode": False}}})
        self.assertEqual(self.shapes(app), [CURSOR_SHAPE_DEFAULT])
        app._take_settings({"config": {"display": {"vim_mode": True}}})
        self.shapes(app)
        app.terminal.writes.clear()
        app._shutdown()
        self.assertIn(CURSOR_SHAPE_DEFAULT, app.terminal.writes)

    def test_a_question_that_takes_the_keys_gives_the_terminals_shape_back(self) -> None:
        app, _client = make_app()
        app._take_settings({"config": {"display": {"vim_mode": True}}})
        self.shapes(app)
        app._on_server_request(ServerRequest("srq-1", "approval", {"command": "rm -rf ./x"}))
        self.assertEqual(self.shapes(app), [CURSOR_SHAPE_DEFAULT])

    def test_ctrl_z_gives_the_terminals_shape_back_before_the_stop_and_the_next_frame_sets_it_again(self) -> None:
        app, _client = make_app()
        app._take_settings({"config": {"display": {"vim_mode": True}}})
        self.shapes(app)
        app.terminal.writes.clear()
        stopped_at: list[int] = []
        original = app.terminal.suspend

        def suspend() -> bool:
            stopped_at.append(len(app.terminal.writes))
            return original()

        app.terminal.suspend = suspend  # type: ignore[method-assign]
        with mock.patch.object(app_module.signal, "SIGTSTP", 20, create=True):
            app._suspend()
        self.assertIn(CURSOR_SHAPE_DEFAULT, app.terminal.writes[: stopped_at[0]])
        self.assertEqual(self.shapes(app), [CURSOR_SHAPE_BEAM])


class PendingDescriptorTests(unittest.TestCase):
    """V01: read-only pending grammar descriptor and info-line cue without dispatch or cursor delta."""

    def test_composer_vim_pending_covers_grammar_and_guards(self) -> None:
        comp = Composer()
        self.assertEqual(comp.vim_pending, "")
        comp.set_vim(True)
        comp.text = "hello world"
        comp.caret = 11
        self.assertEqual(comp.vim_pending, "")  # INSERT

        comp.handle(ESC)
        self.assertEqual((comp.vim_label, comp.vim_pending), (VIM_NORMAL, ""))

        for key, expected in (("2", "2"), ("d", "2d"), ("i", "2di")):
            comp.handle(Key(CHAR, key))
            self.assertEqual(comp.vim_pending, expected)
            self.assertEqual(comp.vim_label, VIM_NORMAL)
        comp.handle(Key(CHAR, "w"))  # completes 2diw without echoing 'w'
        self.assertEqual((comp.vim_pending, comp.vim_label), ("", VIM_NORMAL))

        comp.handle(Key(CHAR, "f"))
        self.assertEqual((comp.vim_pending, comp.vim_label), ("f", VIM_NORMAL))
        comp.handle(Key(CHAR, "o"))  # completes fo without echoing 'o'
        self.assertEqual(comp.vim_pending, "")

        comp.handle(Key(CHAR, "g"))
        self.assertEqual((comp.vim_pending, comp.vim_label), ("g", VIM_NORMAL))
        comp.handle(Key(CHAR, "z"))  # unmapped follower drops pending
        self.assertEqual(comp.vim_pending, "")

        comp.handle(Key(CHAR, "r"))
        self.assertEqual((comp.vim_pending, comp.vim_label), ("r", VIM_REPLACE))
        comp.handle(Key(CHAR, "x"))
        self.assertEqual((comp.vim_pending, comp.vim_label), ("", VIM_NORMAL))

        comp.handle(Key(CHAR, " "))  # leader is already in vim_label
        self.assertEqual((comp.vim_label, comp.vim_pending), (f"{VIM_NORMAL} · SPC", ""))
        comp.handle(ESC)
        self.assertEqual((comp.vim_label, comp.vim_pending), (VIM_NORMAL, ""))

        comp.handle(Key(CHAR, "v"))
        comp.handle(Key(CHAR, "2"))
        comp.handle(Key(CHAR, "f"))
        self.assertEqual((comp.vim_label, comp.vim_pending), (VIM_VISUAL, "2f"))
        comp.handle(ESC)
        self.assertEqual((comp.vim_label, comp.vim_pending), (VIM_VISUAL, ""))
        comp.handle(ESC)

        comp.masked = True
        comp.handle(Key(CHAR, "2"))
        self.assertEqual((comp.vim_label, comp.vim_pending), ("", ""))

    def test_info_line_shows_pending_across_widths_and_protects_focus_and_telemetry(self) -> None:
        from omh.tui.session_picker import SessionPicker, SessionRow

        for cols in (40, 60, 80, 120):
            with self.subTest(cols=cols):
                app, _client, _clock = vim_app(cols=cols)
                type_and_escape(app, "hello world")
                app._sync_cursor_shape()
                app.terminal.writes.clear()

                for ch, expected in (("2", "NORMAL · 2"), ("d", "NORMAL · 2d"), ("i", "NORMAL · 2di")):
                    app._on_input(Key(CHAR, ch))
                    app._sync_cursor_shape()
                    line = info(app, cols)
                    self.assertIn(expected, line)
                    self.assertLessEqual(len(line_text(app._info_line(cols))), cols)
                    self.assertEqual(app.terminal.writes, [])  # cursor stays block
                app._on_input(Key(CHAR, "w"))
                self.assertNotIn("2di", info(app, cols))
                self.assertNotIn("w", info(app, cols).split("NORMAL", 1)[1])

                app._on_input(Key(CHAR, "f"))
                self.assertIn("NORMAL · f", info(app, cols))
                app._on_input(Key(CHAR, "l"))
                self.assertNotIn("NORMAL · f", info(app, cols))

                app._on_input(Key(CHAR, "g"))
                self.assertIn("NORMAL · g", info(app, cols))
                app._on_input(ESC)
                self.assertNotIn("NORMAL · g", info(app, cols))

                app._on_input(Key(CHAR, "2"))
                app._on_input(Key(CHAR, "r"))
                self.assertIn("REPLACE · 2r", info(app, cols))
                app._sync_cursor_shape()
                self.assertEqual(app.terminal.cursor_shape, CURSOR_SHAPE_UNDERLINE)
                app._on_input(Key(CHAR, "z"))
                self.assertNotIn("2r", info(app, cols))
                app._sync_cursor_shape()
                self.assertEqual(app.terminal.cursor_shape, CURSOR_SHAPE_BLOCK)

        # Over-budget pending uses generic '…' instead of misleading truncation.
        app, _client, _clock = vim_app(cols=80)
        app._on_input(ESC)
        for ch in "9999d9999i":
            app._on_input(Key(CHAR, ch))
        self.assertIn("NORMAL · …", info(app, 80))
        self.assertNotIn("9999d9999", info(app, 80))

        # Waiting SessionPicker keeps composer cue; focused SessionPicker hides it; approval slot cancels & hides.
        app.picker = SessionPicker([SessionRow(SID, "title", "", 0.0, 1)], current=app.stored_id, waiting=True)
        self.assertIn("NORMAL · …", info(app, 80))
        app.picker.waiting = False
        self.assertNotIn("NORMAL", info(app, 80))
        app.picker = None
        app._on_server_request(ServerRequest("srq-1", "approval", {"command": "rm -rf ./x"}))
        self.assertFalse(app.composer.pending)
        self.assertNotIn("NORMAL", info(app, 80))

        # 80-col protected telemetry & accept-all warning survive pending grammar.
        app, _client, _clock = vim_app(cols=80)
        app.model = "deepseek/deepseek-v4.1-flash-ultrafast"
        app.effort = "high"
        app._take_usage({"context_used": 64_000, "context_max": 128_000, "context_percent": 50})
        app.approvals_off = True
        self.assertEqual(app.mode, MODE_ACCEPT)
        app._on_input(ESC)
        for ch in "2di":
            app._on_input(Key(CHAR, ch))
        line80 = line_text(app._info_line(80))
        assert_contains(self, line80, "NORMAL · 2di", "⏵⏵ accept", "50%")


class LeaderHintTests(unittest.TestCase):
    def test_follower_matrix_matches_dispatch_across_widths_and_states(self) -> None:
        from omh.tui.app import QueuedLine
        from omh.tui.panels import HudSnapshot
        from omh.tui.session_picker import SessionPicker, SessionRow
        from test_tui_panels import hud_payload

        # 1. Idle empty draft across 40, 60, 80, 120, 130 cols
        for cols in (40, 60, 80, 120, 130):
            with self.subTest(cols=cols):
                app, _client, _clock = vim_app(cols=cols, rows=24)
                app._on_input(ESC)
                app._on_input(Key(CHAR, " "))
                self.assertTrue(app._leader_armed())
                followers = dict(app._leader_followers())
                self.assertEqual(
                    followers,
                    {
                        "s": "sessions",
                        "r": "history",
                        "m": "model",
                        "b": "bots",
                        "w": "watches",
                        "u": "rewind",
                        "t": "effort",
                        "Tab": "accept (no approvals)",
                        "Esc": "cancel",
                    },
                )
                info_str = line_text(app._info_line(cols))
                assert_contains(self, info_str, "NORMAL · SPC", "Esc cancel")
                if cols >= 60:
                    self.assertIn("s sessions", info_str)
                self.assertLessEqual(len(info_str), cols)
                # The followers ride the info line at every width: no row under the composer for them.
                self.assertEqual(app.menu_under, [])

                # Esc clears armed leader and hints cleanly.
                app._on_input(ESC)
                self.assertFalse(app._leader_armed())
                self.assertNotIn("SPC", line_text(app._info_line(cols)))

        # 2. Typed draft -> c clear, Enter send; unmapped key clears armed state.
        app, _client, _clock = vim_app(cols=80, rows=24)
        type_and_escape(app, "hello")
        app._on_input(Key(CHAR, " "))
        followers = dict(app._leader_followers())
        assert_fields(self, followers, c="clear", Enter="send")
        app._on_input(Key(CHAR, "z"))  # unmapped
        self.assertFalse(app._leader_armed())

        # 3. Active turn + empty draft -> c interrupt, no Enter; with queued steer -> Enter steer queued.
        app, _client, _clock = vim_app(cols=80, rows=24)
        app.sid = SID
        app.turn_pending = True
        app._on_input(ESC)
        app._on_input(Key(CHAR, " "))
        followers = dict(app._leader_followers())
        self.assertEqual(followers["c"], "interrupt")
        self.assertNotIn("Enter", followers)
        app.queued.append(QueuedLine("queued prompt"))
        followers = dict(app._leader_followers())
        self.assertEqual(followers["Enter"], "steer queued")

        # 4. Active turn + typed draft -> c interrupt, Enter steer.
        app._on_input(ESC)  # cancel leader
        type_text(app, "steer this")
        app.turn_pending = True
        app._on_input(ESC)
        app._on_input(Key(CHAR, " "))
        followers = dict(app._leader_followers())
        assert_fields(self, followers, c="interrupt", Enter="steer")

        # 5. Waiting SessionPicker omits `s sessions`.
        app, _client, _clock = vim_app(cols=80, rows=24)
        app._on_input(ESC)
        app.picker = SessionPicker([SessionRow(SID, "title", "", 0.0, 1)], current=app.stored_id, waiting=True)
        app._on_input(Key(CHAR, " "))
        followers = dict(app._leader_followers())
        self.assertNotIn("s", followers)
        self.assertIn("r", followers)

        # 6. Open plan shows `p fold plan`; collapsed plan omits `p`.
        app, _client, _clock = vim_app(cols=80, rows=24)
        app.hud = HudSnapshot(app.stored_id, hud_payload([{"text": "Step 1", "state": "active"}]), 0.0)
        app.panel_shown = True
        app.plan_room_collapsed = False
        app._on_input(ESC)
        app._on_input(Key(CHAR, " "))
        self.assertEqual(dict(app._leader_followers())["p"], "fold plan")
        app.plan_room_collapsed = True
        self.assertNotIn("p", dict(app._leader_followers()))

        # 6b. Context-gated u (rewind), y (copy), and d (diff) followers match dispatch state.
        from omh.tui.transcript import AssistantBlock

        app_ctx, _client, _clock = vim_app(cols=80, rows=24)
        app_ctx._on_input(ESC)
        app_ctx._on_input(Key(CHAR, " "))
        ctx_followers = dict(app_ctx._leader_followers())
        self.assertEqual(ctx_followers["u"], "rewind")
        assert_excludes(self, ctx_followers, "y", "d")
        app_ctx.turn_pending = True
        self.assertNotIn("u", dict(app_ctx._leader_followers()))
        app_ctx.turn_pending = False
        app_ctx.transcript.blocks.append(AssistantBlock("answer", done=True))
        app_ctx.session_cwd = "/tmp/repo"
        ctx_followers = dict(app_ctx._leader_followers())
        assert_fields(self, ctx_followers, y="copy", d="diff")

        # 7. Plan mode and accept-all mode labels for `Tab` on main's normal -> accept -> plan -> normal cycle.
        app, _client, _clock = vim_app(cols=80, rows=24)
        app.plan_mode = True
        app._on_input(ESC)
        app._on_input(Key(CHAR, " "))
        self.assertEqual(dict(app._leader_followers())["m"], "model")
        self.assertEqual(dict(app._leader_followers())["Tab"], "normal mode")
        app.plan_mode = False
        app.approvals_off = True
        self.assertEqual(dict(app._leader_followers())["Tab"], "plan mode")  # Hermes-owned accept
        app.yolo_by_tui = True
        self.assertEqual(dict(app._leader_followers())["Tab"], "exit accept")  # TUI-owned accept

        # 8. Open completion menu omits `Tab` and `p`, keeps `m model`, and keeps menu cue on info line.
        from unittest.mock import patch

        app, _client, _clock = vim_app(cols=80, rows=24)
        app._on_input(ESC)
        app._on_input(Key(CHAR, " "))
        with patch.object(app, "_menu_rows", return_value=[("/help", "Show commands")]):
            followers = dict(app._leader_followers())
            self.assertEqual(followers["m"], "model")
            assert_excludes(self, followers, "Tab", "p")

        # 9. Narrow fallback yields to safety cues (ESCAPE_AGAIN) and preserves at least one draft row at 80x24.
        app, _client, clock = vim_app(cols=60, rows=24)
        type_and_escape(app, "keep me")
        app._on_input(ESC)  # arms escape_again
        app._on_input(Key(CHAR, " "))
        self.assertIn("esc again", line_text(app._info_line(60)))

        app80, _client, _clock = vim_app(cols=80, rows=24)
        app80._on_input(ESC)
        app80._on_input(Key(CHAR, " "))
        app80._render()
        assert app80.frame_budget is not None
        self.assertGreaterEqual(app80.frame_budget.composer, 1)
        self.assertEqual(app80.frame_budget.below, 0)  # the followers take no row of their own

        # 10. Approval slot cancels armed leader and hides hints.
        app80._on_server_request(ServerRequest("srq-1", "approval", {"command": "rm -rf ./x"}))
        self.assertFalse(app80._leader_armed())
        self.assertNotIn("SPC", line_text(app80._info_line(80)))

    def test_narrow_inline_hint_keeps_esc_cancel_visible_and_preserves_precedence(self) -> None:
        from omh.tui.screen import paint_line
        from omh.tui.session_picker import SessionPicker, SessionRow

        # 40x15 idle empty (9 followers -> 8 omitted)
        app40, _client, _clock = vim_app(cols=40, rows=15)
        app40._on_input(ESC)
        app40._on_input(Key(CHAR, " "))
        line40 = line_text(app40._info_line(40))
        self.assertEqual(line40.strip(), "NORMAL · SPC · Esc cancel · +8")
        self.assertLessEqual(len(line40), 40)

        # 40x15 typed draft (11 followers -> 10 omitted)
        app40_draft, _client, _clock = vim_app(cols=40, rows=15)
        type_text(app40_draft, "keep draft")
        app40_draft._on_input(ESC)
        app40_draft._on_input(Key(CHAR, " "))
        draft40 = line_text(app40_draft._info_line(40))
        self.assertEqual(draft40.strip(), "NORMAL · SPC · Esc cancel · +10")
        self.assertLessEqual(len(draft40), 40)

        # ANSI vs NO_COLOR rendering both preserve `Esc cancel · +10`
        from omh.tui.theme import without_colour

        ansi_bytes = paint_line(app40_draft._info_line(40), 40)
        self.assertIn("\x1b[38;", ansi_bytes)
        app40_nocolor, _client, _clock = vim_app(cols=40, rows=15)
        app40_nocolor.theme = without_colour(app40_nocolor.theme)
        type_text(app40_nocolor, "keep draft")
        app40_nocolor._on_input(ESC)
        app40_nocolor._on_input(Key(CHAR, " "))
        nocolor_bytes = paint_line(app40_nocolor._info_line(40), 40)
        self.assertNotIn("\x1b[38;", nocolor_bytes)
        self.assertIn("Esc cancel · +10", nocolor_bytes)

        # Esc clears ONLY the leader, keeping NORMAL mode and the typed draft
        app40_draft._on_input(ESC)
        self.assertFalse(app40_draft._leader_armed())
        self.assertTrue(app40_draft.composer.normal)
        self.assertEqual(app40_draft.composer.text, "keep draft")

        # 40x15 plan mode falls back to short `Esc cancel` without hiding it behind `+N in Vim help`
        app40_plan, _client, _clock = vim_app(cols=40, rows=15)
        app40_plan.plan_mode = True
        app40_plan._on_input(ESC)
        app40_plan._on_input(Key(CHAR, " "))
        plan40 = line_text(app40_plan._info_line(40))
        self.assertIn("Esc cancel", plan40)
        self.assertLessEqual(len(plan40), 40)

        # 40x15 waiting SessionPicker omits `s sessions` (8 followers -> 7 omitted) and keeps `Esc cancel`
        app40_pick, _client, _clock = vim_app(cols=40, rows=15)
        app40_pick._on_input(ESC)
        app40_pick.picker = SessionPicker([SessionRow(SID, "title", "", 0.0, 1)], current=app40_pick.stored_id, waiting=True)
        app40_pick._on_input(Key(CHAR, " "))
        pick40 = line_text(app40_pick._info_line(40))
        self.assertEqual(pick40.strip(), "NORMAL · SPC · Esc cancel · +7")

        # 60x20 shows `s sessions`, `Esc cancel`, and accurate `+N in Vim help`
        app60, _client, _clock = vim_app(cols=60, rows=20)
        app60._on_input(ESC)
        app60._on_input(Key(CHAR, " "))
        line60 = line_text(app60._info_line(60))
        self.assertIn("s sessions · Esc cancel · +7 in Vim help", line60)
        self.assertLessEqual(len(line60), 60)

        # Safety cues still win over Space inline hints at 40x15
        app_exit, _client, _clock = vim_app(cols=40, rows=15)
        app_exit._on_input(Key(CHAR, "c", ctrl=True))  # arms EXIT_HINT
        app_exit._on_input(ESC)
        app_exit._on_input(Key(CHAR, " "))
        self.assertIn("ctrl+c again", line_text(app_exit._info_line(40)))

        # Steer/rewind safety cue still wins over Space inline hints at 40x15
        app_rewind, _client, _clock = vim_app(cols=40, rows=15)
        type_text(app_rewind, "helo")
        app_rewind._on_input(ESC)
        app_rewind._on_input(ESC)  # arms ESCAPE_AGAIN
        app_rewind._on_input(Key(CHAR, " "))
        self.assertIn("esc again", line_text(app_rewind._info_line(40)))

        # 80x24: the model stays on the info line next to the Space followers
        app80, _client, _clock = vim_app(cols=80, rows=24)
        app80.model = "gpt-5.4"
        app80.effort = "high"
        app80._on_input(ESC)
        app80._on_input(Key(CHAR, " "))
        info80 = line_text(app80._info_line(80))
        self.assertIn("gpt-5.4", info80)  # the effort label yields to the followers while armed
        assert_contains(self, info80, "NORMAL · SPC", "Esc cancel")

        # The largest follower set at 80 columns shortens by its omission ladder; Esc stays and the width holds.
        for cols in (80, 90, 100):
            app, _client, _clock = vim_app(cols=cols, rows=24)
            app._on_input(ESC)
            app._on_input(Key(CHAR, " "))
            armed = line_text(app._info_line(cols))
            self.assertIn("Esc cancel", armed)
            self.assertLessEqual(len(armed), cols)

    def test_space_w_opens_watches_tab_without_gateway_calls(self) -> None:
        from omh.tui.bot_board import BotBoard

        app, client, _clock = vim_app(cols=80, rows=24)
        client.calls.clear()
        app._on_input(ESC)
        app._on_input(Key(CHAR, " "))
        self.assertTrue(app._leader_armed())
        app._on_input(Key(CHAR, "w"))
        self.assertFalse(app._leader_armed())
        self.assertIsInstance(app.pager, BotBoard)
        assert isinstance(app.pager, BotBoard)
        self.assertEqual(app.pager.view.tab, "watches")
        self.assertEqual(client.calls, [])
        app._on_input(Key(CHAR, "q"))
        self.assertIsNone(app.pager)
        self.assertEqual(client.calls, [])


if __name__ == "__main__":
    unittest.main()
