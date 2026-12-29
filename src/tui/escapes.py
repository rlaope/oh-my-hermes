"""Terminal escape sequences inside text the TUI did not write: remove them whole.

Gateway text (assistant replies, tool summaries, inline diffs, notices) can carry
ANSI colour codes, OSC hyperlinks or cursor movement. Dropping only the ESC byte
would leave `[38;2;…m` debris on screen, and keeping the sequence would let text
move the cursor or clear the screen. `strip_escapes` removes complete and cut-off
sequences with their parameters; the renderer applies its own styles afterwards.
"""

from __future__ import annotations

import re

ESC = "\x1b"
BEL = "\x07"
CSI_8BIT = "\x9b"
ST_8BIT = "\x9c"
_STRING_8BIT = frozenset("\x9d\x90\x98\x9e\x9f")

# CSI consumes parameters, intermediates and at most one final byte, even
# when cut short. A non-CSI ESC needs a final byte to consume intermediates.
_SEQUENCE = re.compile(
    r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]?"
    r"|(?P<string>\x1b[\]PX^_]|[\x90\x98\x9d\x9e\x9f])"
    r"|\x1b+(?=\x1b)"  # A run of bare escapes leaves its final introducer to the next match.
    r"|\x1b(?:[ -/]*[0-~])?"
)
# Scan the body separately so even a long, unterminated control string
# needs no backtracking stack. BEL and either spelling of ST end the body.
_STRING_END = re.compile(r"[\x07\x9c]|\x1b\\")


def strip_escapes(text: str) -> str:
    """`text` without any complete or cut-off terminal escape sequence (7-bit or 8-bit introducers)."""
    if ESC not in text and CSI_8BIT not in text:
        if (type(text) is str and text.isascii()) or not any(map(text.__contains__, _STRING_8BIT)):
            return text
    kept: list[str] = []
    index = 0
    while match := _SEQUENCE.search(text, index):
        kept.append(text[index:match.start()])
        index = match.end()
        if match.lastgroup == "string":
            end = _STRING_END.search(text, index)
            if end is None:
                return "".join(kept)
            index = end.end()
    kept.append(text[index:])
    return "".join(kept)
