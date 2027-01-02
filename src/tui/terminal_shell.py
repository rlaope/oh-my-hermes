"""The live part of the OMH terminal, shared by both foreground agents.

The shell draws the transcript, queue and composer surroundings. It has no
transport, authority to drain a queue or way of answering an agent request.
"""
from __future__ import annotations

from typing import Sequence

from .inline_image import Preview
from .style import Line, Span
from .theme import Theme
from .transcript import OUTPUT_INDENT, OUTPUT_MARK, Transcript, queued_prompt_rows
from .width import truncate_line

QUEUE_ROWS = 3
QUEUE_EDIT_HINT = 'Queued · ↑ to edit'
QUEUE_HELD_HINT = 'Held · ↑ to edit'


def first_lines(text: str, keep: int = 3) -> str:
    """The opening of the draft, never a reconstruction from the expanded paste."""
    lines = text.strip().split('\n')
    return '\n'.join(lines[:keep]) + ('\n…' if len(lines) > keep else '')


def queue_lines(
    prompts: Sequence[tuple[str, tuple[str, ...], tuple[Preview | None, ...]]], width: int, theme: Theme,
    hint: str = QUEUE_EDIT_HINT,
) -> list[Line]:
    """Oldest first on the same prompt bands used for submitted messages."""
    rows: list[Line] = []
    for index, (text, images, previews) in enumerate(prompts[:QUEUE_ROWS]):
        rows.append(())
        rows.extend(queued_prompt_rows(first_lines(text), width, theme, images, previews))
        if index == 0 and hint:
            rows.append(truncate_line((Span(OUTPUT_INDENT), Span(OUTPUT_MARK, theme.dim), Span(hint, theme.hint)), width))
    if len(prompts) > QUEUE_ROWS:
        rows.append(truncate_line((Span(OUTPUT_INDENT), Span(f'+{len(prompts) - QUEUE_ROWS} more', theme.muted)), width))
    return rows


def live_tail(transcript: Transcript, cols: int, rows: int, theme: Theme, queued: list[Line], *,
              now: float | None, glint: bool = False, room: int | None = None) -> list[Line]:
    """Keep stable rows in terminal scrollback and the live part within one screen."""
    lines = transcript.live_lines(cols, theme, max_rows=rows, now=now, glint=glint, room=room)
    if not lines and transcript.taken_any:
        lines = [()]
    if queued:
        lines = [*(lines[:-1] if lines and not lines[-1] else lines), *queued]
    return lines
