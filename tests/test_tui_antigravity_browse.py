"""Antigravity's browser uses only the local transcript, clipboard and worktree."""
from __future__ import annotations

import base64
from copy import deepcopy
import os
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch

from omh.tui import clipboard, diff_pager
from omh.tui.antigravity_browse import Browser
from omh.tui.keys import BACKSPACE, CHAR, DOWN, END, ENTER, ESCAPE, HOME, PAGE_DOWN, RIGHT, UP, Key, Paste
from omh.tui.theme import DEFAULT_THEME
from omh.tui.transcript import AssistantBlock, ThinkingBlock, Transcript
from omh.tui.width import is_unpainted, line_width


class BrowserTests(unittest.TestCase):
    def setUp(self):
        self.chat = Transcript()
        self.chat.agent_name = "Antigravity"
        self.writes = []
        self.browser = Browser(self.chat, Path.cwd(), self.writes.append)
        self.addCleanup(self.browser.close)

    def screen(self, cols=80, rows=18):
        lines = self.browser.lines(cols, rows, DEFAULT_THEME)
        self.assertLessEqual(len(lines), max(0, rows - 1))
        for line in lines:
            self.assertLessEqual(line_width(line), cols)
            self.assertFalse(any(is_unpainted(ch) for span in line for ch in span.text))
        return "\n".join("".join(span.text for span in line) for line in lines)

    def dialogue(self):
        self.chat.add_user("first question", recorded=True)
        self.chat.add_assistant("old answer")
        self.chat.add_user("Café 東京\nsecond line", images=("private image",))
        self.chat.add_assistant("latest reply\n```omh-next\nprivate suggestion\n```")
        self.chat.add_notice("private notice")
        self.chat.add_recorded_tools([{"name": "private tool", "content": "private output"}])
        self.chat.blocks.append(ThinkingBlock("private thought", done=True))
        self.chat.blocks.append(AssistantBlock("Operation interrupted: waiting"))

    def test_history_filters_visible_messages_and_inspects_without_editing(self):
        self.dialogue()
        original = deepcopy(self.chat.blocks)
        self.assertFalse(self.browser.active)
        self.assertTrue(self.browser.open("/history", ""))
        view = self.screen()
        self.assertIn("History", view)
        self.assertIn("first question", view)
        self.assertIn("latest reply", view)
        self.assertNotIn("private", view)
        self.assertNotIn("Operation interrupted", view)
        self.browser.key(Paste("CAFE\u0301"))
        self.assertNotIn("first question", self.screen())
        self.assertIn("Café", self.screen())
        self.assertIsNone(self.browser.key(Key(ENTER)))
        self.assertIn("second line", self.screen())
        self.assertNotIn("private", self.screen())
        self.assertIsNone(self.browser.key(Key(ESCAPE)))
        self.assertIn("History", self.screen())
        self.assertNotIn("old answer", self.screen())
        self.browser.key(Key(ESCAPE))
        self.assertFalse(self.browser.active)
        self.assertEqual(self.browser.lines(80, 20, DEFAULT_THEME), [])
        self.assertEqual(self.chat.blocks, original)
        self.assertEqual(self.writes, [])

    def test_inspect_scrolls_the_selected_message_and_does_not_follow_later_arrivals(self):
        self.chat.add_assistant("start\n\n" + "line\n" * 40 + "last word")
        self.chat.add_user("other message")
        self.browser.open("/history", "")
        self.browser.key(Key(DOWN))
        self.chat.add_assistant("newer reply")
        self.assertIsNone(self.browser.key(Key(ENTER)))
        self.assertIn("start", self.screen(42, 8))
        self.assertNotIn("last word", self.screen(42, 8))
        self.browser.key(Key(END))
        self.assertIn("last word", self.screen(42, 8))
        self.browser.key(Key(HOME))
        self.assertIn("start", self.screen(28, 6))
        self.browser.key(Key(CHAR, "q"))
        self.assertNotIn("newer reply", self.screen())
        self.browser.key(Key(CHAR, "c", ctrl=True))
        self.assertFalse(self.browser.active)

    def test_rewind_picks_only_prompt_text_and_never_cuts_or_resends(self):
        self.dialogue()
        original = deepcopy(self.chat.blocks)
        self.browser.open("/rewind", "")
        view = self.screen()
        self.assertIn("Rewind", view)
        self.assertIn("edit", view)
        self.assertNotIn("answer", view)
        self.assertNotIn("reply", view)
        self.assertNotIn("private", view)
        self.assertIsNone(self.browser.key(Key(RIGHT)))
        self.assertIn("second line", self.screen())
        self.assertIsNone(self.browser.key(Key(ESCAPE)))
        self.assertIsNone(self.browser.key(Key(CHAR, "n", ctrl=True)))
        self.assertEqual(self.browser.key(Key(ENTER)), "first question")
        self.assertFalse(self.browser.active)
        self.assertIsNone(self.browser.key(Key(ENTER)))
        self.browser.open("/rewind", "second")
        self.assertNotIn("first question", self.screen())
        self.assertEqual(self.browser.key(Key(ENTER)), "Café 東京\nsecond line")
        self.assertEqual(self.chat.blocks, original)
        self.assertEqual(self.writes, [])

    def test_rewind_handles_empty_filters_cancel_and_tiny_frames(self):
        self.browser.open("/rewind", "")
        self.assertIsNone(self.browser.key(Key(ENTER)))
        self.browser.key(Key(ESCAPE))
        self.chat.add_user("one 東京\n\x1b]52;c;private\ntext\a\x1b[31mtwo\x1b[0m\u202e")
        self.browser.open("/rewind", "one")
        self.assertIsNone(self.browser.key(Paste("\n/exit")))
        self.assertIsNone(self.browser.key(Key(CHAR, "x")))
        self.assertIn("No matches", self.screen())
        self.assertIsNone(self.browser.key(Key(ENTER)))
        self.browser.key(Key(BACKSPACE))
        for size in ((0, 0), (1, 1), (8, 4), (50, 3)):
            self.screen(*size)
            self.assertIsNone(self.browser.key(Key(ENTER)))
        self.assertIn("one 東京", self.screen(22, 6))
        self.assertIsNone(self.browser.key(Key(ENTER, alt=True)))
        self.assertIsNone(self.browser.key(Key(ENTER, shift=True)))
        self.assertEqual(self.browser.key(Key(ENTER)), "one 東京\ntwo")
        self.browser.open("/rewind", "")
        self.assertIsNone(self.browser.key(Key(CHAR, "d", ctrl=True)))
        self.assertFalse(self.browser.active)
        self.assertEqual(self.writes, [])

    def test_rewind_moves_by_page_and_keeps_the_selection_in_view(self):
        for number in range(30):
            self.chat.add_user(f"request {number:02d}")
        self.browser.open("/rewind", "")
        self.assertIn("request 29", self.screen(40, 10))
        self.browser.key(Key(PAGE_DOWN))
        self.assertNotIn("request 29", self.screen(40, 10))
        self.browser.key(Key(END))
        self.assertIn("request 00", self.screen(24, 5))
        self.browser.key(Key(UP))
        self.assertEqual(self.browser.key(Key(ENTER)), "request 01")

    def test_copy_only_on_explicit_command_only_sanitized_reply_text(self):
        self.dialogue()
        with patch.object(os, "environ", {"TERM_PROGRAM": "herdr"}):
            self.assertTrue(self.browser.open("/copy", ""))
            self.assertFalse(self.browser.active)
            self.assertIn("Copied", self.chat.shown_blocks()[-1].text)
            self.chat.add_assistant("東京\n\x1b]52;c;private\ntext\a\x1b[32msafe\x1b[0m\u202e\x00\ud800")
            self.browser.open("/copy", "")
        expected = [b"latest reply", "東京\nsafe?".encode()]
        self.assertEqual(self.writes, [f"\x1b]52;c;{base64.b64encode(data).decode('ascii')}\a" for data in expected])

    def test_copy_routes_locally_and_does_not_overclaim_osc_delivery(self):
        self.chat.add_assistant("last reply")
        with patch.object(os, "environ", {}), patch("sys.platform", "darwin"), patch.object(clipboard, "pbcopy") as copy:
            copy.return_value = True
            self.browser.open("/copy", "")
            copy.assert_called_once_with("last reply", {})
            self.assertIn("Copied", self.chat.blocks[-1].text)
            self.assertEqual(self.writes, [])
            copy.return_value = False
            self.browser.open("/copy", "")
            self.assertEqual(len(self.writes), 1)
            self.assertIn("OSC 52", self.chat.blocks[-1].text)
            self.assertNotIn("Copied", self.chat.blocks[-1].text)

    def test_refused_copies_have_no_clipboard_effect(self):
        with patch.object(os, "environ", {"TERM_PROGRAM": "herdr"}), patch.object(clipboard, "pbcopy") as copy:
            self.chat.add_user("not a reply")
            self.chat.add_assistant("\x1b]52;c;private\a")
            self.browser.open("/copy", "")
            self.assertIn("No reply", self.chat.blocks[-1].text)
            self.chat.add_assistant("reply")
            self.browser.open("/copy", "other")
            self.assertIn("Usage", self.chat.blocks[-1].text)
            Browser(self.chat, Path.cwd(), None).open("/copy", "")
            self.assertIn("unavailable", self.chat.blocks[-1].text)
            self.chat.add_assistant("京" * (clipboard.HERDR_CLIPBOARD_BYTES // 3 + 1))
            self.browser.open("/copy", "")
            self.assertIn("Not copied", self.chat.blocks[-1].text)
            copy.assert_not_called()
        self.assertEqual(self.writes, [])

    def test_diff_rejects_bad_args_and_unknown_workspace_without_starting_a_reader(self):
        with patch.object(diff_pager.DiffReader, "start") as start:
            self.assertFalse(self.browser.open("/other", ""))
            self.assertTrue(self.browser.open("/diff", "staged -- path"))
            self.assertFalse(self.browser.active)
            self.assertIn(diff_pager.DIFF_USAGE, self.chat.blocks[-1].text)
            Browser(self.chat, "", None).open("/diff", "")
            self.assertIn("workspace unknown", self.chat.blocks[-1].text)
            start.assert_not_called()

    def test_diff_uses_workspace_reader_and_pager_with_mode_search_refresh_and_close(self):
        # Exercise the shared worker, parser and pager. Supply bytes at the Git
        # process boundary so the test never reads the developer's worktree.
        cwd = str(Path(__file__).resolve().parent)
        self.chat.cwd = cwd
        self.browser = Browser(self.chat, cwd, self.writes.append)
        self.addCleanup(self.browser.close)
        calls, workers = [], []

        def git(argv, *, cwd, **kwargs):
            if "--show-toplevel" in argv:
                return diff_pager._RunResult(0, os.fsencode(cwd) + b"\ntrue\n")
            if "config" in argv:
                return diff_pager._RunResult(1, b"")
            if "diff" not in argv:
                return diff_pager._RunResult(0, b"main\n")
            workers.append(threading.current_thread())
            calls.append((cwd, "--cached" in argv))
            data = (b"diff --git a/notes b/notes\n--- a/notes\n+++ b/notes\n@@ -1 +1,32 @@\n-old\n"
                    + b"+more\n" * 31 + b"+\x1b]52;c;private\aend of patch\n")
            return diff_pager._RunResult(0, data if len(calls) == 1 else b"")

        def snapshot():
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if self.browser.poll():
                    return self.screen(80, 11)
                time.sleep(0.01)
            self.fail("Diff reader did not hand off a snapshot")

        with patch.object(diff_pager, "_run_git_bounded", side_effect=git):
            self.assertTrue(self.browser.open("/diff", ""))
            self.assertTrue(self.browser.active)
            first = snapshot()
            self.assertIn("Unstaged", first)
            self.assertIn("notes", first)
            self.assertNotIn("end of patch", first)
            self.browser.key(Key(END))
            self.assertIn("end of patch", self.screen(36, 8))
            self.assertNotIn("private", self.screen())
            self.browser.key(Key(HOME))
            self.browser.key(Key(CHAR, "/"))
            self.browser.key(Paste("\x1b]52;c;private\a"))
            self.assertNotIn("private", self.screen())
            self.browser.key(Paste("end of patch"))
            self.assertIn("1 matches", self.screen())
            self.browser.key(Key(ESCAPE))
            self.assertTrue(self.browser.active)
            self.browser.key(Key(CHAR, "s"))
            self.assertIn("no staged changes", snapshot())
            self.browser.key(Key(CHAR, "r"))
            self.assertIn("no staged changes", snapshot())
            self.browser.key(Key(CHAR, "q"))
        self.assertFalse(self.browser.active)
        self.assertFalse(self.browser.poll())
        self.assertEqual(calls, [(cwd, False), (cwd, True), (cwd, True)])
        self.assertEqual(len(set(workers)), 1)
        self.assertFalse(workers[0].is_alive())
        self.assertEqual(self.writes, [])

    def test_diff_drops_a_result_for_a_workspace_the_view_has_left(self):
        self.chat.cwd = str(Path.cwd())
        with patch.object(diff_pager, "read_git_diff", side_effect=OSError("unavailable")) as read:
            self.assertTrue(self.browser.open("/diff", "staged"))
            self.chat.cwd = str(Path.cwd().parent)
            self.assertIn("workspace changed", self.screen())
            self.browser.key(Key(CHAR, "s"))
            self.browser.key(Key(CHAR, "r"))
            self.assertIn("workspace changed", self.screen())
            self.assertLessEqual(read.call_count, 1)
            self.browser.key(Key(ESCAPE))
            self.assertFalse(self.browser.active)
