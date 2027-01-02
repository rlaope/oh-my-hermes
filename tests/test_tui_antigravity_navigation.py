"""Exercise the Antigravity browser through its foreground input and render boundary."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch

from omh.tui import antigravity_browse as browse
from omh.tui.keys import (
    BACKSPACE, CHAR, DOWN, END, ENTER, ESCAPE, HOME, PAGE_DOWN, PAGE_UP, RIGHT, UP, Key, Paste,
)
from omh.tui.theme import DEFAULT_THEME
from omh.tui.transcript import AssistantBlock, ThinkingBlock, Transcript
from omh.tui.width import is_unpainted, line_width


class BrowserCase(unittest.TestCase):
    def setUp(self):
        self.chat = Transcript()
        self.chat.cwd = str(Path.cwd())
        self.writes = []
        self.browser = browse.Browser(self.chat, self.chat.cwd, self.writes.append)
        self.addCleanup(self.browser.close)

    def screen(self, cols=90, rows=9):
        lines = self.browser.lines(cols, rows, DEFAULT_THEME)
        self.assertLessEqual(len(lines), max(0, rows - 1))
        for line in lines:
            self.assertLessEqual(line_width(line), cols)
        text = "\n".join("".join(span.text for span in line) for line in lines)
        self.assertFalse(any(is_unpainted(c) for c in text if c != "\n"))
        return text

    def press(self, *events):
        for event in events:
            self.assertIsNone(self.browser.key(Key(CHAR, event) if isinstance(event, str) else event))


class NavigationTests(BrowserCase):
    def test_history_pages_chronologically_without_rendering_every_message(self):
        for i in range(100):
            self.chat.add_user(f"request {i:02d}")
        with patch.object(browse, "block_rows", wraps=browse.block_rows) as render:
            self.browser.open("/history")
            self.chat.add_user("later arrival")
            first = self.screen()
            self.assertIn("You: request 00", first)
            self.assertIn("Enter read", first)
            self.assertIn("/ search", first)
            self.assertNotIn("request 99", first)
            self.assertLess(render.call_count, 20)
        self.press(Key(PAGE_DOWN))
        second = self.screen()
        self.assertNotIn("request 00", second)
        self.press(Key(PAGE_UP))
        self.assertEqual(self.screen(), first)
        for forward, back in ((" ", "b"), (Key(CHAR, "f", ctrl=True), Key(CHAR, "b", ctrl=True))):
            self.press(forward)
            self.assertEqual(self.screen(), second)
            self.press(back)
            self.assertEqual(self.screen(), first)
        self.press(Key(CHAR, "d", ctrl=True))
        self.assertNotIn(self.screen(), (first, second))
        self.press(Key(CHAR, "u", ctrl=True))
        self.assertEqual(self.screen(), first)
        self.press("j")
        self.assertNotIn("request 00", self.screen())
        self.press("k")
        self.assertEqual(self.screen(), first)
        for end, home in (("G", "g"), (Key(END), Key(HOME))):
            self.press(end)
            self.assertIn("request 99", self.screen())
            self.assertNotIn("later arrival", self.screen())
            self.press(home)
            self.assertEqual(self.screen(), first)
        self.press("q")
        self.assertFalse(self.browser.active)
        self.assertEqual(self.writes, [])

    def test_search_steps_visible_lines_within_and_across_messages_and_clears_first(self):
        self.chat.add_user("Café one", images=("hidden",))
        gap = "\n\nregular line" * 12
        self.chat.add_assistant(gap + "\n\nCafé two" + gap + "\n\nCafé three\n```omh-next\nCafé hidden\n```")
        self.chat.add_notice("Café hidden")
        self.chat.blocks.extend([ThinkingBlock("Café hidden", done=True), AssistantBlock("Café hidden")])
        self.browser.open("/history")
        self.screen()
        self.press("/", Paste("\x1b]52;c;hidden\a"), Paste("x" * 257), Paste("CAFE\u0301"))
        self.assertIn("3 matches", self.screen())
        self.press(Key(ENTER))
        for move, label, count in (("n", "two", "2/3"), ("n", "three", "3/3"), ("n", "one", "1/3"),
                                   ("N", "three", "3/3"), ("N", "two", "2/3")):
            self.press(move)
            shown = self.screen()
            self.assertIn(f"Café {label}", shown)
            self.assertIn(count, shown)
            self.assertNotIn("hidden", shown)
        self.press(Key(ESCAPE))
        self.assertTrue(self.browser.active)
        self.assertNotIn("n/N", self.screen())
        self.press(Key(ESCAPE))
        self.assertFalse(self.browser.active)

    def test_ctrl_r_recalls_only_visible_prompts_for_editing_in_the_frozen_chat(self):
        self.chat.add_user("first\nCafé notes", images=("hidden",), recorded=True)
        self.chat.add_assistant("Café answer")
        self.chat.add_user("latest Café")
        original = deepcopy(self.chat.blocks)
        self.browser.open("/history")
        older = Key(CHAR, "r", ctrl=True)
        self.press(older, Paste("CAFE\u0301"))
        self.assertIn("latest Café", self.screen())
        self.assertNotIn("answer", self.screen())
        self.press(older)
        self.assertIn("2/2", self.screen())
        self.press(Key(UP), Key(DOWN), Key(ENTER, shift=True), Key(ENTER, alt=True), Key(ENTER, ctrl=True))
        self.assertEqual(self.browser.key(Key(ENTER)), "first\nCafé notes")
        self.assertFalse(self.browser.active)
        self.assertEqual(self.chat.blocks, original)
        self.assertEqual(self.writes, [])

    def test_rewind_inspection_supports_search_without_losing_the_prompt_filter(self):
        self.chat.add_user("first pick\nsecond line")
        self.chat.add_user("latest pick")
        self.browser.open("/rewind", "pick")
        self.press(Key(CHAR, "r", ctrl=True), Key(RIGHT))
        self.assertIn("second line", self.screen())
        self.press("/", Paste("second"), Key(ENTER))
        self.assertIn("1/1", self.screen())
        self.press(Key(ESCAPE), Key(ESCAPE))
        self.assertIn("2/2", self.screen())
        self.assertEqual(self.browser.key(Key(ENTER)), "first pick\nsecond line")

    def test_static_report_uses_shared_search_and_strips_control_strings_before_splitting(self):
        self.browser.report("Work", ["headline", "needle 1", "\x1b]52;c;hidden\nvalue\aok", *["filler"] * 14, "needle 2"])
        self.assertNotIn("hidden", self.screen())
        self.press("/", Paste("needleX"), Key(BACKSPACE), Key(ENTER), "n")
        self.assertIn("needle 2", self.screen())
        self.assertIn("2/2", self.screen())
        self.press("N")
        self.assertIn("needle 1", self.screen())
        self.press(Key(ESCAPE), "q")
        self.assertFalse(self.browser.active)
        self.assertEqual(self.writes, [])


class LiveReportTests(BrowserCase):
    def live(self, reader):
        self.assertTrue(callable(getattr(self.browser, "live", None)), "Browser.live is required")
        self.assertIsNone(self.browser.live("Local status", reader))
        self.assertTrue(self.browser.active)

    def snapshot(self):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if self.browser.poll():
                return self.screen()
            time.sleep(0.005)
        self.fail("No new status snapshot was handed to the foreground")

    def test_auto_refresh_runs_off_thread_keeps_a_search_and_never_writes(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        workers = []

        def read():
            workers.append(threading.current_thread())
            if len(workers) == 1:
                entered.set()
                release.wait(3)
                return ["\x1b]52;c;hidden\ntext\aReady", "first"]
            return ["Ready", "second"]

        self.live(read)
        self.assertTrue(entered.wait(1))
        self.assertIsNot(workers[0], threading.current_thread())
        self.assertFalse(self.browser.poll())
        self.assertIn("Local status", self.screen())
        self.assertIn("r refresh", self.screen())
        self.press("/", "r")  # r is literal during search, not another read
        release.set()
        first = self.snapshot()
        self.assertIn("first", first)
        self.assertNotIn("hidden", first)
        self.assertIn("/r", first)
        self.press(Key(ENTER))
        second = self.snapshot()  # no manual refresh
        self.assertIn("second", second)
        self.assertIn("/r (1/1)", second)
        self.press("q")
        self.assertFalse(self.browser.active)
        self.assertFalse(self.browser.poll())
        self.assertEqual(workers, [workers[0], workers[0]])
        self.assertEqual(self.writes, [])
        self.assertEqual(self.chat.blocks, [])

    def test_manual_refresh_keeps_selected_hit_and_independent_scroll_after_insert(self):
        gap = [f"row {i}" for i in range(16)]
        report = ["hit A", *gap, "hit B", "nearby 1", "nearby 2", *gap, "hit C"]
        self.live(lambda: report.copy())
        self.assertIn("hit A", self.snapshot())
        self.press("/", Paste("hit"), Key(ENTER), "n")
        self.assertIn("hit B", self.screen())
        self.press(Key(DOWN), Key(DOWN))
        before = self.screen().splitlines()
        self.assertNotIn("hit B", before)
        self.assertIn("nearby 1", before)
        self.assertIn("/hit (2/3)", before[-1])
        report.insert(0, "hit added")
        self.press("r")
        after = self.snapshot().splitlines()
        self.assertEqual(after[:-1], before[:-1])
        self.assertIn("/hit (3/4)", after[-1])
        self.press("n")
        self.assertIn("hit C", self.screen())
        self.press("N")
        self.assertIn("hit B", self.screen())
        report[:] = ["shorter"]
        self.press("r")
        shortened = self.snapshot()
        self.assertIn("shorter", shortened)
        self.assertIn("/hit (0/0)", shortened)
        self.press(Key(ESCAPE), Key(ESCAPE))
        self.assertFalse(self.browser.active)

    def test_refresh_coalesces_busy_requests_and_discards_superseded_answer(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        workers = []

        def read():
            workers.append(threading.current_thread())
            if len(workers) == 1:
                entered.set()
                release.wait(3)
                return ["obsolete"]
            return ["current"]

        self.live(read)
        self.assertTrue(entered.wait(1))
        self.press("r", "r", "r")
        self.assertFalse(self.browser.poll())
        self.assertEqual(len(workers), 1)
        release.set()
        self.assertIn("current", self.snapshot())
        self.assertEqual(workers, [workers[0], workers[0]])

    def test_close_does_not_wait_or_allow_a_late_reply_to_reach_the_next_report(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        workers = []

        def read():
            workers.append(threading.current_thread())
            entered.set()
            release.wait(3)
            return ["from previous report"]

        self.live(read)
        self.assertTrue(entered.wait(1))
        self.press("r", Key(ESCAPE))
        self.assertFalse(self.browser.active)
        self.assertTrue(workers[0].is_alive())
        self.live(lambda: ["new owner"])
        self.assertIn("new owner", self.snapshot())
        release.set()
        workers[0].join(1)
        self.assertFalse(workers[0].is_alive())
        self.assertEqual(len(workers), 1)
        self.assertFalse(self.browser.poll())
        self.assertNotIn("previous report", self.screen())
        self.assertIn("new owner", self.screen())

    def test_reader_failure_is_local_retryable_and_workspace_change_retires_it(self):
        calls = []

        def read():
            calls.append(1)
            if len(calls) == 1:
                raise OSError("private source path")
            return ["scoped contents"]

        self.live(read)
        failed = self.snapshot()
        self.assertIn("unavailable", failed)
        self.assertNotIn("private", failed)
        self.press("r")
        self.assertIn("scoped contents", self.snapshot())
        self.chat.cwd = str(Path.cwd().parent)
        self.assertIn("workspace changed", self.screen())
        self.press("r")
        self.assertNotIn("scoped contents", self.screen())
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.writes, [])
