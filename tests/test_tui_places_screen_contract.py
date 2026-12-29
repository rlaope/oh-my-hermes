"""Holds the Places screen contract: what a row shows, how status and focus look, what each key does."""

from __future__ import annotations

import unittest

import test_tui_places_app_integration as app_tests
from omh.tui.keys import CHAR, DOWN, END, ENTER, ESCAPE, HOME, LEFT, PAGE_DOWN, PAGE_UP, RIGHT, UP, Key, Mouse, WHEEL_DOWN
from omh.tui.places_hub import PlacesHub
from omh.tui.places_store import InboxEntry, SignalsProjection, SuggestionRecord, WatchSignalRecord
from omh.tui.theme import DEFAULT_THEME, without_colour
from test_tui_places_hub import draw, inbox, press, snapshot

LONG = InboxEntry("a1b2c3d4e5f6", "session-0123456789abcdef", "job", "Nightly backup of every ledger " * 4, 1,
                  "disk is full", True, False)
RUNS = (LONG, *(InboxEntry(f"r{n}", "s", f"job{n}", f"Report {n:02d}", 1, "line\n" * 60, False, False) for n in range(40)))


def opened(*rows: InboxEntry, **hooks) -> PlacesHub:
    hub = PlacesHub(**hooks)
    hub.take(snapshot(inbox=inbox(*(rows or RUNS))))
    draw(hub)
    return hub


def key(hub: PlacesHub, name: str) -> bool:
    return hub.handle_key(Key(name), 24)


class RowAndStatusTests(unittest.TestCase):
    def test_a_long_title_is_cut_and_its_state_stays(self) -> None:
        screen = draw(opened(), 80)
        self.assertRegex(screen, r"◆ Nightly backup[^●]*…\s+Unread")

    def test_no_raw_id_is_a_title(self) -> None:
        screen = draw(opened(), 160)
        for raw in ("a1b2c3d4e5f6", "session-0123456789abcdef"):
            self.assertFalse(raw in screen, raw)

    def test_glyph_and_word_carry_status_without_colour_and_quiet_rows_close_the_list(self) -> None:
        signals = SignalsProjection(
            watches=(WatchSignalRecord("q", "q", "Quiet watch", "healthy_quiet", "fine"),
                     WatchSignalRecord("n", "n", "Urgent watch", "needs_action", "act")),
            suggestions=(SuggestionRecord("s", "Old idea", "", "cron", "k", "dismissed", None),))
        hub = PlacesHub("signals")
        hub.take(snapshot("signals", signals=signals))
        screen = draw(hub, 80, theme=without_colour(DEFAULT_THEME))
        self.assertRegex(screen, r"! Urgent watch\s+needs action.*● Quiet watch\s+healthy quiet.*· Old idea\s+dismissed")


class FocusTests(unittest.TestCase):
    def test_exactly_one_pane_is_focused_and_the_other_keeps_a_dim_pointer(self) -> None:
        hub, plain = opened(), without_colour(DEFAULT_THEME)
        before = draw(hub, 120, theme=plain)
        self.assertEqual((before.count("❯"), before.count("› ")), (1, 0))
        key(hub, ENTER)
        after = draw(hub, 120, theme=plain)
        self.assertEqual((after.count("❯"), after.count("› ")), (1, 1))


class KeyTests(unittest.TestCase):
    def test_q_closes_and_escape_closes_only_on_the_top_level(self) -> None:
        self.assertFalse(press(opened(), "q"))
        hub = opened()
        key(hub, ENTER)
        self.assertTrue(key(hub, ESCAPE))
        self.assertFalse(key(hub, ESCAPE))

    def test_every_open_and_back_key_works_on_the_first_press(self) -> None:
        for into in (Key(ENTER), Key(RIGHT), Key(CHAR, "l")):
            for out in (Key(ESCAPE), Key(LEFT), Key(CHAR, "h")):
                hub = opened()
                hub.handle_key(into, 24)
                self.assertTrue(hub._pane.detail, into)
                hub.handle_key(out, 24)
                self.assertFalse(hub._pane.detail, out)

    def test_digits_and_brackets_change_place(self) -> None:
        hub = opened()
        for pressed, place in (("2", "signals"), ("]", "artifacts"), ("[", "signals"), ("5", "bots")):
            press(hub, pressed)
            self.assertEqual(hub.place, place, pressed)

    def test_move_keys_move_the_focused_pane(self) -> None:
        hub = opened()
        for event, index in ((Key(CHAR, "j"), 1), (Key(CHAR, "k"), 0), (Key(DOWN), 1), (Key(UP), 0),
                             (Key(END), 40), (Key(HOME), 0), (Key(CHAR, "G"), 40), (Key(CHAR, "g"), 0)):
            hub.handle_key(event, 24)
            self.assertEqual(hub._pane.index, index, event)
        key(hub, PAGE_DOWN)
        self.assertGreater(hub._pane.index, 1)
        key(hub, PAGE_UP)
        self.assertEqual(hub._pane.index, 0)
        press(hub, "j")
        key(hub, ENTER)
        press(hub, "j")
        self.assertEqual((hub._pane.index, hub._pane.detail_top), (1, 1))

    def test_r_refreshes_and_slash_searches_until_escape(self) -> None:
        asked: list[str] = []
        hub = opened(on_refresh=asked.append)
        press(hub, "r")
        self.assertEqual(asked, ["inbox"])
        for char in "/report 1":
            press(hub, char)
        key(hub, ENTER)
        press(hub, "n")
        self.assertEqual(hub.selected_id, "r11")
        press(hub, "N")
        self.assertEqual(hub.selected_id, "r10")
        self.assertTrue(key(hub, ESCAPE))
        self.assertFalse("match" in draw(hub))

    def test_the_footer_keeps_close_and_more_and_question_mark_lists_every_key(self) -> None:
        hub = opened()
        for cols, rows in ((40, 10), (80, 24), (160, 40)):
            footer = draw(hub, cols, rows).splitlines()[-1]
            self.assertIn("q close", footer)
            self.assertIn("? more", footer)
        press(hub, "?")
        screen = draw(hub)
        for named in ("q close", "Esc/h back", "change place", "move", "open", "r refresh", "y confirm", "s stage"):
            self.assertIn(named, screen)

    def test_an_action_that_cannot_act_is_hidden(self) -> None:
        hub = opened(InboxEntry("read", "s", "job", "Read run", 1, "p", False, False))
        footer = draw(hub, 160).splitlines()[-1]
        self.assertIn("n new chat", footer)
        for hidden in ("m read", "p ticket", "d/u"):
            self.assertFalse(hidden in footer, hidden)

    def test_only_y_confirms_and_a_move_key_cancels_and_moves(self) -> None:
        done: list[str] = []
        hub = opened(prepare_action=lambda pressed, target: "Sure?",
                     on_confirm=lambda pressed, target: done.append(pressed))
        press(hub, "n")
        press(hub, "j")
        self.assertIn("Cancelled", draw(hub))
        self.assertEqual((hub._pane.index, done), (1, []))
        press(hub, "n")
        press(hub, "y")
        self.assertEqual(done, ["n"])

    def test_the_wheel_scrolls_the_pane_under_the_pointer(self) -> None:
        hub = opened()
        press(hub, "j")
        draw(hub, 120)
        hub.handle_mouse(Mouse(WHEEL_DOWN, 100, 8, True, False), 24, 1.0)
        self.assertEqual(hub._pane.index, 1)
        self.assertGreater(hub._pane.detail_top, 0)
        hub.handle_mouse(Mouse(WHEEL_DOWN, 5, 8, True, False), 24, 2.0)
        self.assertGreater(hub._pane.index, 1)

    def test_bare_places_lands_by_urgency(self) -> None:
        case = app_tests.PlacesAppTests("test_bare_places_lands_by_urgency_like_ctrl_s")
        self.assertTrue(case.run().wasSuccessful())


class StateTests(unittest.TestCase):
    def test_loading_empty_and_unavailable_say_what_to_do(self) -> None:
        hub = PlacesHub()
        press(hub, "2")
        self.assertIn("Reading…", draw(hub))
        hub.take(snapshot("signals"))
        self.assertIn("Nothing needs you.", draw(hub))
        hub.take(snapshot("signals", status="source_unavailable"))
        self.assertIn("r retries", draw(hub))


if __name__ == "__main__":
    unittest.main()
