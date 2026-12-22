"""How a row arrives, how a batch's progress reads, and how a finished row lights up: the live dock's motion.

Pure functions of the time they are given. A row is always laid out whole and at its final height; its arrival only
decides how many of its cells are painted yet, so nothing above or below it moves while it types itself in. Without
motion (`OMH_TUI_REDUCED_MOTION`, no clock) every row is whole from its first frame, and nothing here is read.
"""

from __future__ import annotations

from collections.abc import Sequence

from .style import Line, Span, Style
from .theme import Theme
from .width import cluster_width, clusters_as_written, line_width

ENTER_SECONDS = 0.24  # one row, from its first cell to its last
ENTER_STAGGER = 0.07  # between two rows of a batch
ENTER_SPREAD = 0.6  # the most between a batch's first row and its last, however many there are
ENTER_TICK_SECONDS = 0.04  # the loop's pace while a row arrives; the spinner's own pace before and after
EDGE_CELLS = 3  # the lit cells at the end of what is painted so far
SETTLE_SECONDS = 0.9  # how long a row that just finished stays lit before it dims

METER_CELLS = 12
METER_DONE = "━"  # the context gauge's own marks: settled heavy, open light, so it reads without colour
METER_OPEN = "─"
METER_GLINT = 2


def entered(start: float | None, now: float | None) -> float:
    """How much of a row that began to arrive at `start` is there at `now`: 0 to 1, fast first. 1 without a clock."""
    if start is None or now is None:
        return 1.0
    share = (now - start) / ENTER_SECONDS
    return 1.0 if share >= 1 else 0.0 if share <= 0 else 1.0 - (1.0 - share) ** 2


def entering(line: Line, share: float, edge: Style, keep: int = 0) -> Line:
    """`line` with its first `share` of cells painted, the last `EDGE_CELLS` of them in `edge`, and the rest blank.

    `keep` spans at the front are there from the start (a tree's branch). Whole clusters only, so a wide character
    or an emoji family is never cut, and no wider than `line`."""
    if share >= 1:
        return line
    body = line[keep:]
    shown = int(line_width(body) * share)
    spans: list[Span] = list(line[:keep])
    at = 0
    for span in body:
        for part in clusters_as_written(span.text):
            at += cluster_width(part)
            if at > shown:
                return tuple(spans)
            style = edge if at > shown - EDGE_CELLS and not part.isspace() else span.style
            if spans and len(spans) > keep and spans[-1].style == style:
                spans[-1] = Span(spans[-1].text + part, style)
            else:
                spans.append(Span(part, style))
    return tuple(spans)


class Arrival:
    """When each of a changing set of rows was first seen, so the new ones arrive one after another."""

    def __init__(self) -> None:
        self.of = ""  # what the rows belong to: another one starts over
        self.starts: dict[str, float] = {}

    def draw(self, of: str, lines: Sequence[Line], keys: Sequence[str], now: float, edge: Style,
             motion: bool = True) -> list[Line]:
        """`lines`, the ones whose key is new since the last call typed in from `now` on, a stagger apart and all of
        them begun within `ENTER_SPREAD`. A keyless row (a blank, a detail) is there at once. Without `motion`
        every row is, and counts as arrived, so none of them replays once motion is back."""
        if of != self.of:
            self.of, self.starts = of, {}
        if not motion:
            self.starts.update(dict.fromkeys(filter(None, keys), now - ENTER_SECONDS))
            return list(lines)
        fresh = [key for key in dict.fromkeys(keys) if key and key not in self.starts]
        step = min(ENTER_STAGGER, ENTER_SPREAD / max(len(fresh), 1))
        self.starts.update({key: now + at * step for at, key in enumerate(fresh)})
        return [entering(line, entered(self.starts.get(key), now), edge, keep=1) for line, key in zip(lines, keys)]

    def moving(self, now: float) -> bool:
        return any(now < start + ENTER_SECONDS for start in self.starts.values())


def share_meter(share: float, style: Style, rest: Style, cells: int = METER_CELLS) -> Line:
    """`cells` of one share from 0 to 1. Any progress shows a cell, and only a whole share fills the last one."""
    filled = min(cells, max(0, int(share * cells)))
    if 0 < share < 1:
        filled = min(max(filled, 1), cells - 1)
    return tuple(span for span in (Span(METER_DONE * filled, style), Span(METER_OPEN * (cells - filled), rest))
                 if span.text)


def batch_meter(done: int, failed: int, total: int, theme: Theme, glint: Style, phase: int | None = None,
                stopped: int = 0) -> Line:
    """A batch's settled share: green for what finished, red for what failed, grey for what was stopped or never
    said how it ended, light for what is still out.

    A batch of up to `METER_CELLS` gives each member the same number of cells. With a `phase`, a lit band runs along
    the open part, so a batch at work never looks parked."""
    if total <= 0:
        return ()
    each = METER_CELLS // total
    cells = each * total if each else METER_CELLS
    settled = done + failed + stopped
    filled = settled * cells // total  # whole only once every member settled, and then always
    bad = min(max(failed * cells // total, 1), max(filled, 1)) if failed else 0  # a failure is never rounded away
    filled = max(filled, bad)
    halted = min(max(stopped * cells // total, 1), filled - bad) if stopped else 0  # nor is a stop, room allowing
    ok = filled - bad - halted if done else 0
    if stopped:
        halted = filled - bad - ok  # with nothing done, the cell that rounding left over is one of these
    else:
        bad = filled - ok
    room = cells - filled
    spans = [Span(METER_DONE * ok, theme.ok), Span(METER_DONE * bad, theme.error),
             Span(METER_DONE * halted, theme.muted)]
    if phase is None or not room:
        spans.append(Span(METER_OPEN * room, theme.running))
    else:
        band = phase % (room + METER_GLINT) - METER_GLINT
        lit = range(max(band, 0), min(band + METER_GLINT, room))
        spans += [Span(METER_OPEN * lit.start, theme.running), Span(METER_OPEN * len(lit), glint),
                  Span(METER_OPEN * (room - lit.stop), theme.running)] if lit else [
                      Span(METER_OPEN * room, theme.running)]
    return tuple(span for span in spans if span.text)
