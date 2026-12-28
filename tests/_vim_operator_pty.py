"""OL-9: production TUI, decoder and composer driven through a real OS PTY.

Only the external JSON-RPC gateway is replayed.  Submitted draft text proves
logical spans; inserting a marker at the live caret proves its logical target,
independently of the renderer's wrapped coordinates. Decoded screens/cursors
are captured before/after and included in any assertion diagnostic.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import time

from _test_temp_root import make_test_tempdir
from _tui_gateway_replay import client_frames
from _vim_pty import vim_terminal

FIRST = "FIRST_" + "a" * 32
SECOND = "SECOND_" + "b" * 32
TEXT = FIRST + "\n" + SECOND + "\nTAIL"
# Literal, independent hard-line expectations. Every operation begins on line
# two, column zero. Yank is observed through P (linewise register separator).
CASES = (
    ("dj", FIRST, 0), ("dk", "TAIL", 0),
    ("dgg", "TAIL", 0), ("dG", FIRST, 0),
    ("cj", FIRST + "\nX", len(FIRST) + 1),
    ("ck", "X\nTAIL", 0), ("cgg", "X\nTAIL", 0),
    ("cG", FIRST + "\nX", len(FIRST) + 1),
    ("yj", FIRST + "\n" + SECOND + "\nTAIL\n" + SECOND + "\nTAIL", len(FIRST) + 1),
    ("yk", FIRST + "\n" + FIRST + "\n" + SECOND + "\n" + SECOND + "\nTAIL", len(FIRST) + 1),
    ("ygg", FIRST + "\n" + FIRST + "\n" + SECOND + "\n" + SECOND + "\nTAIL", len(FIRST) + 1),
    ("yG", FIRST + "\n" + SECOND + "\nTAIL\n" + SECOND + "\nTAIL", len(FIRST) + 1),
)


def assert_operator_pty(testcase, *, text=TEXT, cases=CASES, check_line_visual=False):
    """Execute every line operator at 20×8 and 100×30; missing PTY is a failure."""
    if importlib.util.find_spec("termios") is None:
        testcase.skipTest("the OMH TUI needs termios")
    for width, height in ((20, 8), (100, 30)):
        for command, expected, caret in cases:
            with testcase.subTest(columns=width, rows=height, command=command):
                with make_test_tempdir("omh-operator-pty-") as temporary:
                    root = Path(temporary)
                    with vim_terminal(root, width, height) as (terminal, child):
                        master, raw, screen = terminal.master, terminal.raw, terminal.screen
                        before = after = None

                        def diagnostic():
                            return (f"{width}x{height} {command}\nBEFORE: {before!r}\nAFTER: {after!r}"
                                    f"\nRPC: {client_frames(root)!r}\nRAW: {raw.decode('utf-8', 'replace')[-6000:]}")

                        def pump(seconds=0.12, *, mode=None):
                            try:
                                terminal.pump(seconds, until=(lambda: terminal.mode(mode)) if mode else None)
                            except AssertionError as error:
                                raise AssertionError(f"{error}\n{diagnostic()}") from error

                        def send(data, *, mode=None):
                            os.write(master, data)
                            pump(mode=mode)

                        def escape_to_normal():
                            # A bare Escape can wait for the production decoder's
                            # in-flight terminal-report timeout. Do not send the
                            # next command until its rendered mode has changed.
                            os.write(master, b"\x1b")
                            deadline = time.monotonic() + 5
                            while time.monotonic() < deadline:
                                pump(0.05)
                                if "NORMAL" in screen.lines()[-1] and screen.cursor_visible:
                                    return
                                if child is not None and child.poll() is not None:
                                    break
                            testcase.fail("Escape did not settle to NORMAL\n" + diagnostic())

                        deadline = time.monotonic() + 12
                        while "INSERT" not in "\n".join(screen.lines()) and time.monotonic() < deadline:
                            pump()
                            if child.poll() is not None:
                                break
                        testcase.assertIn("INSERT", "\n".join(screen.lines()), diagnostic())
                        # Three hard lines remain real lines, not paste chips.
                        send(b"\x1b[200~" + text.encode() + b"\x1b[201~")
                        escape_to_normal()
                        send(b"2gg0")
                        before = (screen.lines(), screen.cursor)
                        testcase.assertIn("NORMAL", "\n".join(before[0]), diagnostic())
                        if check_line_visual:
                            send(b"V", mode="VISUAL LINE")
                            visual = screen.lines()
                            testcase.assertIn("VISUAL LINE", "\n".join(visual), diagnostic())
                            testcase.assertTrue(screen.cursor_visible, diagnostic())
                            testcase.assertIn(b"\x1b[2 q", raw, diagnostic())
                            # Exit without editing before the independent operator journey.
                            send(b"V", mode="NORMAL")
                        send(command.encode(), mode="INSERT" if command.startswith("c") else None)
                        if command.startswith("c"):
                            testcase.assertIn("INSERT", "\n".join(screen.lines()), diagnostic())
                            send(b"X")
                            escape_to_normal()
                        after = (screen.lines(), screen.cursor)
                        testcase.assertTrue(screen.cursor_visible, diagnostic())
                        testcase.assertIn("NORMAL", "\n".join(after[0]), diagnostic())
                        if command.startswith("y"):
                            testcase.assertEqual(after, before, diagnostic())
                            send(b"P")
                        # A plain-text marker exported through the normal submit
                        # RPC observes the caret without a production hook. "!"
                        # at offset zero would enter shell mode instead.
                        send(b"iZ", mode="INSERT")
                        escape_to_normal()
                        send(b"\r")
                        deadline = time.monotonic() + 5
                        submissions = []
                        while not submissions and time.monotonic() < deadline:
                            pump()
                            submissions = [frame for frame in client_frames(root)
                                           if frame.get("method") == "prompt.submit"]
                        testcase.assertEqual(len(submissions), 1, diagnostic())
                        testcase.assertEqual(submissions[0]["params"]["text"],
                                             expected[:caret] + "Z" + expected[caret:], diagnostic())
                        testcase.assertIsNone(child.poll(), diagnostic())
