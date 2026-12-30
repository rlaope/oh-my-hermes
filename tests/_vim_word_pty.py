"""WM-7: real TUI/PTY word-motion acceptance (no composer replacements).

Call ``assert_word_motions_pty(self)`` from ``TestWM.test_pty``.  The only
fake is the existing recorded JSON-RPC gateway; terminal, app, decoder,
composer, layout and rendering are the production implementations.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import time

from _test_temp_root import make_test_tempdir
from _vim_pty import vim_terminal

TEXT = "alpha,beta gamma.delta epsilon"
# (command, starting code-point offset, expected offset); literal Vim oracles.
CASES = (("w", 0, 5), ("W", 0, 11), ("b", 20, 17),
         ("B", 20, 11), ("e", 11, 15), ("E", 11, 21),
         ("ge", 17, 16), ("gE", 17, 9))


def assert_word_motions_pty(testcase):
    """Assert all eight motions at 20 and 100 columns in disposable profiles."""
    if importlib.util.find_spec("termios") is None:
        testcase.skipTest("the OMH TUI needs termios")
    for width in (20, 100):
        with testcase.subTest(columns=width), make_test_tempdir("omh-word-pty-") as temporary:
            root = Path(temporary)
            with vim_terminal(root, width, 40, submit=False) as (terminal, child):
                master, raw, screen = terminal.master, terminal.raw, terminal.screen

                def pump(seconds=0.25, *, until=None):
                    try:
                        terminal.pump(seconds, until=until)
                    except AssertionError as error:
                        log = root / "tui_gateway" / "client_frames.jsonl"
                        rpc = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
                        raise AssertionError(f"{error}\nRPC: {rpc}\nRAW: {raw.decode('utf-8', 'replace')[-5000:]}") from error

                def settle(quiet=0.5, limit=5.0):
                    # A lone Escape may wait 0.3s in the production decoder while a
                    # terminal report can still arrive. The old 0.25s read asserted
                    # INSERT before that deadline. Wait beyond it and for a quiet draw.
                    deadline = time.monotonic() + limit
                    while time.monotonic() < deadline:
                        before = len(raw)
                        pump(quiet)
                        if len(raw) == before:
                            return

                def send(data, target=None):
                    os.write(master, data)
                    if target is None or screen.cursor == target:
                        settle()
                    else:
                        pump(0.5, until=lambda: screen.cursor_visible and screen.cursor == target)

                deadline = time.monotonic() + 30
                while "INSERT" not in "\n".join(screen.lines()) and time.monotonic() < deadline:
                    pump()
                    if child.poll() is not None:
                        break
                testcase.assertIn("INSERT", "\n".join(screen.lines()), raw.decode("utf-8", "replace")[-6000:])
                send(b"\x1b[200~" + TEXT.encode() + b"\x1b[201~")
                send(b"\x1b")  # separate read: not an Alt chord
                frames = root / "tui_gateway" / "client_frames.jsonl"
                testcase.assertIn("NORMAL", "\n".join(screen.lines()),
                                  frames.read_text(encoding="utf-8", errors="replace") if frames.exists() else "no frames")
                # A delayed skills lookup repaints the launch card independently
                # of the composer. Compare complete screens only after it settles.
                deadline = time.monotonic() + 12
                while "skills loading…" in "\n".join(screen.lines()) and time.monotonic() < deadline:
                    pump(0.05)
                    if child.poll() is not None:
                        break
                testcase.assertNotIn("skills loading…", "\n".join(screen.lines()))
                positions = []
                for motion, start, expected in CASES:
                    with testcase.subTest(columns=width, motion=motion):
                        send(b"gg0" + b"l" * start, positions[start] if start < len(positions) else None)
                        # Map each literal text character to its rendered coordinate by
                        # walking the composer rows from the unique first word. No
                        # production word-motion/layout helper computes this oracle.
                        lines = screen.lines()
                        first = next((r for r, line in enumerate(lines) if "alpha" in line), None)
                        testcase.assertIsNotNone(first, lines)
                        positions = []
                        offset = 0
                        for row in range(first, len(lines)):
                            line = lines[row]
                            col = line.find("alpha") if row == first else 2
                            while col < len(line) and offset < len(TEXT):
                                testcase.assertEqual(line[col], TEXT[offset], (width, row, col, lines))
                                positions.append((row, col))
                                offset += 1
                                col += 1
                            if offset == len(TEXT):
                                break
                            if offset < len(TEXT) and TEXT[offset] == " ":
                                positions.append((row, col))
                                offset += 1
                        testcase.assertEqual(offset, len(TEXT), lines)
                        testcase.assertEqual(screen.cursor, positions[start], (motion, "origin", lines))
                        send(motion.encode(), positions[expected])
                        testcase.assertEqual(screen.cursor, positions[expected], (width, motion, lines, screen.lines()))
                        testcase.assertEqual(screen.lines(), lines, "motion changed rendered draft")
                        testcase.assertTrue(screen.cursor_visible)
                # Pending g commands own invalid followers/Escape in the real
                # decoder/App path too: neither may edit or clear this draft.
                for prefix, cancel in ((b"g", b"x"), (b"2dg", b"x"), (b"3g", b"\x1b"), (b"2dg", b"\x1b")):
                    with testcase.subTest(columns=width, prefix=prefix, cancel=cancel):
                        send(b"gg0", positions[0] if positions else None)
                        lines = screen.lines()
                        origin = screen.cursor
                        send(prefix)
                        send(cancel)
                        testcase.assertEqual(screen.lines(), lines, "g cancellation changed rendered draft")
                        testcase.assertEqual(screen.cursor, origin)
                        testcase.assertIn("NORMAL", "\n".join(screen.lines()))
                        send(b"w", (origin[0], origin[1] + 5))
                        testcase.assertEqual(screen.cursor, (origin[0], origin[1] + 5), "cancel left a pending command")
                testcase.assertIsNone(child.poll(), raw.decode("utf-8", "replace")[-4000:])


def test_pty(self):
    """Drop-in TestWM.test_pty implementation."""
    assert_word_motions_pty(self)


if __name__ == "__main__":
    import unittest

    class TestWM(unittest.TestCase):
        test_pty = test_pty

    unittest.main()
