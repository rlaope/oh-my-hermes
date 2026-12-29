"""Line-VISUAL production TUI/OS PTY journeys; gateway is a replay backend."""
from __future__ import annotations

from _vim_operator_pty import assert_operator_pty

TEXT = "FIRST\nSECOND\nTAIL"
CASES = (("Vd", "FIRST\nTAIL", 6), ("Vdu", TEXT, 6),
         ("Vkd", "TAIL", 0), ("Vd.", "FIRST", 0),
         ("VvVV", TEXT, 6), ("GVd", "FIRST\nSECOND", 6))


def assert_line_visual_pty(testcase):
    """Execute every line operator at 20×8 and 100×30; missing PTY is a failure."""
    assert_operator_pty(testcase, text=TEXT, cases=CASES, check_line_visual=True)
