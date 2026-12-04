"""How a dag node's handoff is shown: the byte cap and the inert links every viewer of one applies.

A handoff is text a delegated child wrote, so a viewer shows its link labels and never its targets. The OMH TUI's
`/dag` evidence (`tui/dag_evidence.py`) and the Hermes Desktop run page (`desktop_runs.py`) both show one; the TUI
cannot be imported by the bundle, so the shared part lives here, standard library only, and the TUI imports it.
"""

from __future__ import annotations

# The bytes of a handoff a viewer reads; past this it says the text was cut.
HANDOFF_BYTES = 8192


def inert_links(text: str) -> str:
    """Keep link labels and discard targets without recursive parsing."""
    out: list[str] = []
    opens: list[int] = []
    pos = 0
    while pos < len(text):
        char = text[pos]
        if char == "\\" and pos + 1 < len(text) and not text.startswith("](", pos + 1):
            out.append(text[pos:pos + 2])
            pos += 2
            continue
        if char == "\n":
            opens.clear()
        if char == "[":
            image = bool(out and out[-1] == "!")
            if image:
                out.pop()
            opens.append(len(out))
            out.append("![" if image else "[")
        elif char == "]":
            start = opens.pop() if opens else None
            # Redact malformed closers too; the display parser accepts escaped closers.
            if pos + 1 < len(text) and text[pos + 1] == "(":
                target = pos + 2
                depth = 1
                while target < len(text) and text[target] != "\n" and depth:
                    if text[target] == "\\" and target + 1 < len(text):
                        target += 2
                        continue
                    if text[target] == "(":
                        depth += 1
                    elif text[target] == ")":
                        depth -= 1
                    target += 1
                if depth:
                    # A malformed target may still render as a URL; discard its line tail.
                    target = text.find("\n", pos)
                    if target < 0:
                        target = len(text)
                if start is not None:
                    out[start] = ""
                else:
                    out.append(char)
                pos = target
                continue
            out.append(char)
        else:
            out.append(char)
        pos += 1
    return "".join(out)
