"""The in-memory pager: `/history`, `/logs` and long slash output, on the alternate screen.

The pager never touches the live region or the terminal's scrollback. It
switches to the alternate screen, paints a page of already-rendered lines and
a footer, and switches back when the person leaves, which restores the main
screen (live region included) exactly as it was. Nothing it shows is written
anywhere else. After its first frame a pager paints only the rows that changed
since its last one, until the size changes or `invalidate` says something else
cleared the screen, each frame one synchronized update as the live region's.

`Pager` shows lines rendered beforehand. `HistoryPager` (`/history`) renders
the transcript's blocks only as a page reaches them, so a long session opens
at the cost of one page.

Keys: j / Down one line down, k / Up one line up, Ctrl+D / Ctrl+U half a page
down / up, Space / Ctrl+F / PageDown a page down, b / Ctrl+B / PageUp a page up,
g / gg / Home the top, G / End the bottom, / line search + n / N (when enabled;
Esc clears search before closing), q / Esc leave.

The mouse is the pager's while it is open (`handle_mouse`): the alternate
screen has no scrollback of its own to take away, so the app asks for reports
with a held button's motion there. The wheel scrolls the page `WHEEL_LINES`
lines a notch (never a highlight: the bot board's list keeps its row). A drag
selects the cells it passes over, shown reversed, and its release hands back
their text to copy: the cells of `gutter` spans (a block's rail, a reply's
margin) left out of both, each row's trailing spaces and the empty rows at
either end dropped; a wide glyph is in when either of its cells is. A
double click picks the word under it and a triple click the row, and hands
back that; a click counts toward them only after a plain click on the same
cell (released where it was pressed, with no motion) ended less than
`CLICK_SECONDS` before, so a second drag from where the last one started is a
drag. The wheel does nothing while a drag is under way (a trackpad's inertia
keeps sending it). The selection is of the page on the screen, so a key, a
scroll or the next press lets it go. `note` is a row the footer's last row
shows instead, while the app keeps it there (what a copy did). The
selection itself is `Selection`, which the main screen uses too, over the
rows its live region printed (`App._screen_mouse`).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import ClassVar, NamedTuple
import unicodedata

from .fuzzy import search_key
from .keys import list_nav_step
from .keys import (
    BACKSPACE, BUTTON_LEFT, CHAR, END, ENTER, ESCAPE, HOME, PAGE_DOWN, PAGE_UP, WHEEL_DOWN, WHEEL_UP, Key, Mouse, Paste,
)
from .screen import HIDE_CURSOR, SYNC_BEGIN, SYNC_END, paint_line, without_controls
from .style import CSI, WRAP_SPACE, WRAP_VERBATIM, Line, Span, wrap_of
from .theme import Theme
from .width import cluster_width, clusters, clusters_as_written, without_last_cluster

ALT_SCREEN_ON = f"{CSI}?1049h"
ALT_SCREEN_OFF = f"{CSI}?1049l"
WAY_OUT = "q leaves"  # first on the footer: a narrow screen cuts the row's end
FOOTER_KEYS = "j/k line · space/b page · g/G ends · drag copies"
SEARCH_FOOTER_KEYS = "j/k line · space/b page · g/G ends · / search · drag copies"
WHEEL_LINES = 3  # what one wheel notch scrolls, as a terminal that turns the wheel into arrows sends it
# A press this soon after a plain click released on the same cell is a double click (a word) or a triple (a row).
CLICK_SECONDS = 0.5
WORD_PUNCTUATION = "_-./~"  # what a double click keeps in a word besides letters and digits, as paths and names have
ROW_END = 1 << 30  # the last column of a selection that runs to the end of its row
Cell = tuple[int, int]  # a body cell of the screen: its row and its column, from 0
CELLS_KEPT = 128  # rows whose cells (`_cells`) are kept: more than a screen holds
CELLS_KEPT_CHARS = 256  # the longest row kept, in code points: as wide as a wide screen, so what is kept stays small
# The most blocks a `HistoryPager` keeps rendered; one scrolled back to after it left is rendered again.
HISTORY_BLOCKS_KEPT = 256


def _move_to(row: int) -> str:
    """Column 1 of 0-based screen row `row`."""
    return f"{CSI}{row + 1};1H"


@dataclass
class Pager:
    FOOTER_ROWS: ClassVar[int] = 1  # the rows `footer` paints under the page
    SEARCHABLE: ClassVar[bool] = True  # flat pagers opt in to `/` line search; lazy/custom pagers set False

    title: str
    lines: Sequence[Line]
    top: int = 0
    on_paint: Callable[[int, int, int], None] | None = field(default=None, repr=False, compare=False)
    last_viewport: tuple[int, int, int] | None = field(default=None, init=False, repr=False, compare=False)
    note: Line = field(default=(), init=False, repr=False, compare=False)  # the footer's last row while it is set
    # What the last frame left on each screen row (the line and its bytes), and the size it was drawn at.
    _painted: dict[int, tuple[Line, str]] = field(default_factory=dict, init=False, repr=False, compare=False)
    _size: tuple[int, int] | None = field(default=None, init=False, repr=False, compare=False)
    # The look's ground the last frame erased on (`screen.on_ground`), None for none.
    _ground: str | None = field(default=None, init=False, repr=False, compare=False)
    _shown: list[Line] = field(default_factory=list, init=False, repr=False, compare=False)  # the last frame's page
    # What the mouse selected on the page, by the page's screen rows.
    _selection: Selection = field(default_factory=lambda: Selection(), init=False, repr=False, compare=False)
    _search_active: bool = field(default=False, init=False, repr=False, compare=False)
    _search_query: str = field(default="", init=False, repr=False, compare=False)
    _search_matches: list[int] = field(default_factory=list, init=False, repr=False, compare=False)
    _search_index: int = field(default=-1, init=False, repr=False, compare=False)

    @property
    def search_active(self) -> bool:
        return self._search_active

    def invalidate(self) -> None:
        """Forget what is on the screen: the next frame paints every row."""
        self._painted = {}
        self._size = None

    def body_rows(self, rows: int) -> int:
        return max(rows - self.FOOTER_ROWS, 1)

    def _last_top(self, rows: int) -> int:
        return max(len(self.lines) - self.body_rows(rows), 0)

    def handle_key(self, event: Key | Paste, rows: int) -> bool:
        """Move by one key; False when the person left the pager."""
        if self.SEARCHABLE and self._search_active:
            return self._handle_search_key(event, rows)
        if not isinstance(event, Key):
            return True
        page = self.body_rows(rows)
        half = max(page // 2, 1)
        char = event.char if event.name == CHAR and not event.ctrl and not event.alt else ""
        ctrl_char = event.char if event.name == CHAR and event.ctrl and not event.alt else ""
        if event.name == ESCAPE:
            if self.SEARCHABLE and self._search_query:
                self._clear_search()
                return True
            return False
        if char == "q":
            return False
        if list_nav_step(event) == 1 or char == "j":
            self._scroll(1, rows)
        elif list_nav_step(event) == -1 or char == "k":
            self._scroll(-1, rows)
        elif ctrl_char == "d":
            self._scroll(half, rows)
        elif ctrl_char == "u":
            self._scroll(-half, rows)
        elif event.name == PAGE_DOWN or char == " " or ctrl_char == "f":
            self._scroll(page, rows)
        elif event.name == PAGE_UP or char == "b" or ctrl_char == "b":
            self._scroll(-page, rows)
        elif event.name == HOME or char == "g":
            self._scroll_to_end(False, rows)
        elif event.name == END or char == "G":
            self._scroll_to_end(True, rows)
        elif self.SEARCHABLE and char == "/":
            self._start_search()
        elif self.SEARCHABLE and char == "n" and self._search_query:
            self._step_match(1, rows)
        elif self.SEARCHABLE and char == "N" and self._search_query:
            self._step_match(-1, rows)
        return True

    def _start_search(self) -> None:
        self._search_active = True
        self._search_query = ""
        self._search_matches = []
        self._search_index = -1

    def _clear_search(self) -> None:
        self._search_active = False
        self._search_query = ""
        self._search_matches = []
        self._search_index = -1

    def _find_matches(self, query: str) -> list[int]:
        if not query:
            return []
        needle = search_key(query)
        return [
            idx
            for idx, line in enumerate(self.lines)
            if needle in search_key("".join(span.text for span in line))
        ]

    def _update_search_matches(self, rows: int, *, jump: bool) -> None:
        self._search_matches = self._find_matches(self._search_query)
        if not self._search_matches:
            self._search_index = -1
            return
        idx = next((i for i, line_idx in enumerate(self._search_matches) if line_idx >= self.top), 0)
        self._search_index = idx
        if jump:
            self._jump_to_match(rows)

    def _jump_to_match(self, rows: int) -> None:
        if 0 <= self._search_index < len(self._search_matches):
            self.top = min(max(self._search_matches[self._search_index], 0), self._last_top(rows))

    def _step_match(self, delta: int, rows: int) -> None:
        self._search_matches = self._find_matches(self._search_query)
        if not self._search_matches:
            self._search_index = -1
            return
        if self._search_index < 0 or self._search_index >= len(self._search_matches):
            self._search_index = 0 if delta > 0 else len(self._search_matches) - 1
        else:
            self._search_index = (self._search_index + delta) % len(self._search_matches)
        self._jump_to_match(rows)

    def _handle_search_key(self, event: Key | Paste, rows: int) -> bool:
        if isinstance(event, Paste):
            text = event.text.replace("\n", " ").replace("\r", "")
            if text:
                self._search_query += text
                self._update_search_matches(rows, jump=True)
            return True
        if not isinstance(event, Key):
            return True
        if event.name == ESCAPE:
            self._clear_search()
            return True
        if event.name == ENTER:
            self._search_active = False
            self._update_search_matches(rows, jump=True)
            return True
        if event.name == BACKSPACE:
            self._search_query = without_last_cluster(self._search_query)
            self._update_search_matches(rows, jump=bool(self._search_query))
            return True
        if event.name == CHAR and not event.ctrl and not event.alt and event.char:
            self._search_query += event.char
            self._update_search_matches(rows, jump=True)
        return True

    def _search_footer(self, theme: Theme) -> Line:
        if self._search_active:
            info = f"{len(self._search_matches)} matches" if self._search_query else "type to search"
            return (Span(f" /{self._search_query}█ · Esc clear · {info} · Enter jump ", theme.status),)
        pos = f"{self._search_index + 1}/{len(self._search_matches)}" if self._search_matches else "0/0"
        return (Span(f" /{self._search_query} ({pos}) · Esc clear · n/N next/prev ", theme.status),)

    def handle_mouse(self, event: Mouse, rows: int, now: float) -> str:
        """Act on one report; the text to copy when a drag ends or a double or triple click picks a word or a row,
        else "" (a press, a drag still moving, a plain click, the wheel, a selection of nothing but blanks)."""
        selection = self._selection
        if event.button in (WHEEL_UP, WHEEL_DOWN):
            if event.pressed and not selection.dragging:
                selection.clear()
                self._scroll(WHEEL_LINES if event.button == WHEEL_DOWN else -WHEEL_LINES, rows)
            return ""
        body = self.body_rows(rows)
        cell = (min(event.y, body) - 1, event.x - 1)  # a report counts from 1; one under the page is on its last row
        if event.button == BUTTON_LEFT and event.pressed and not event.motion:
            return selection.press(None if event.y > body else cell, now, self._line)
        if event.motion and event.pressed:  # the held button's motion
            selection.move(cell)
            return ""
        return "" if event.pressed else selection.release(now, self._line)

    def clear_selection(self) -> str:
        return self._selection.clear()

    def _line(self, row: int) -> Line:
        """The line the last frame showed on body row `row`; () past the page's end."""
        return self._shown[row] if 0 <= row < len(self._shown) else ()

    def _span_on(self, row: int) -> tuple[int, int] | None:
        """The first and last column the selection holds on screen row `row`; None off it."""
        return self._selection.span_on(row)

    def _scroll(self, step: int, rows: int) -> None:
        self.top = min(max(self.top + step, 0), self._last_top(rows))

    def _scroll_to_end(self, bottom: bool, rows: int) -> None:
        self.top = self._last_top(rows) if bottom else 0

    def _page(self, cols: int, rows: int, theme: Theme) -> tuple[list[Line], str]:
        """The body rows of the current page, and the footer's position text."""
        body = self.body_rows(rows)
        self.top = min(self.top, self._last_top(rows))
        last = min(self.top + body, len(self.lines))
        position = f"{self.top + 1 if self.lines else 0}-{last}/{len(self.lines)}"
        return list(self.lines[self.top : self.top + body]), position

    def frame(self, cols: int, rows: int, theme: Theme, ground: str | None = None) -> str:
        """The alternate screen's rows for the current page that differ from the last frame, footer on the last row.

        Each row erases on `ground`, a scene look's ground (`screen.on_ground`). "" when no row changed.
        """
        if self._size != (cols, rows) or ground != self._ground:
            self.invalidate()
            self._size = (cols, rows)
            self._ground = ground
        shown, position = self._page(cols, rows, theme)
        self._shown = shown
        parts: list[str] = []
        body = self.body_rows(rows)
        for row in range(body):
            line, span = shown[row] if row < len(shown) else (), self._span_on(row)
            self._paint(row, reversed_cells(line, *span) if span is not None else line, cols, parts)
        footer = self.footer(position, theme)
        if self.note and footer:
            footer = [*footer[:-1], self.note]
        elif self.SEARCHABLE and (self._search_active or self._search_query) and footer:
            footer = self._apply_search_footer(footer, theme)
        for at, line in enumerate(footer):
            if rows - len(footer) + at >= 0:  # a screen shorter than the footer keeps its last rows, over the page
                self._paint(rows - len(footer) + at, line, cols, parts)
        visible_body = min(len(shown), max(rows - len(footer), 0))
        self.last_viewport = (self.top, self.top + visible_body, cols) if cols > 0 and visible_body > 0 else None
        return SYNC_BEGIN + HIDE_CURSOR + "".join(parts) + SYNC_END if parts else ""

    def _apply_search_footer(self, footer: list[Line], theme: Theme) -> list[Line]:
        return [*footer[:-1], self._search_footer(theme)]

    def footer(self, position: str, theme: Theme) -> list[Line]:
        """The `FOOTER_ROWS` rows under the page: the way out, the title, where the page is, and the other keys."""
        keys = SEARCH_FOOTER_KEYS if self.SEARCHABLE else FOOTER_KEYS
        return [(Span(f" {WAY_OUT} · {self.title} · {position} · {keys} ", theme.status),)]

    def _paint(self, row: int, line: Line, cols: int, parts: list[str]) -> None:
        """Add screen row `row`'s bytes to `parts`, unless the last frame left this very line there."""
        held = self._painted.get(row)
        if held is not None and held[0] == line:
            return
        painted = paint_line(line, cols, self._ground)
        self._painted[row] = (line, painted)
        parts.append(_move_to(row) + painted)


@dataclass
class Selection:
    """What a drag, a double click or a triple click selects over rows of text, and the text a copy takes from it.

    Rows are numbered by the caller and only compared and counted: the pager
    numbers its page's screen rows, the main screen the rows its live region
    printed (`screen.LiveRegion.doc_row`), so a selection of flushed rows
    there stays on its text while the screen scrolls. `line_of(row)` gives each row's line, ()
    for a row with nothing on it. A press starts a drag; its motion moves the
    selection's other end, and its release hands back the text. A press on
    the cell a plain click (released where it was pressed, with no motion)
    ended on less than `CLICK_SECONDS` before is a double click, the word on
    it, or a triple, the row, handed back at once. The text leaves out the
    cells of `gutter` spans (a block's rail, a reply's margin), each row's
    trailing spaces and the empty rows at either end; a wide glyph is in when
    either of its cells is.
    """

    # The selection's first and last cell as the mouse made them (either can be the earlier one), whether a drag is
    # still making it, the press the button is still down for (its cell and its click count) and whether the
    # pointer left that cell since, and the last plain click (its cell, when it was released, its click count).
    _span: tuple[Cell, Cell] | None = None
    _dragging: bool = False
    _down: tuple[Cell, int] | None = None
    _moved: bool = False
    _click: tuple[Cell, float, int] | None = None

    @property
    def dragging(self) -> bool:
        """Whether a drag is still making the selection."""
        return self._dragging

    @property
    def rows(self) -> tuple[int, int] | None:
        """The selection's first and last row; None while nothing is selected."""
        return None if self._span is None else (min(self._span)[0], max(self._span)[0])

    def press(self, cell: Cell | None, now: float, line_of: Callable[[int], Line]) -> str:
        """A left press on `cell` (None: off the rows, which selects nothing and holds no press): the start of a drag,
        or with the one or two before it on the same cell, a word or a row, whose text it hands back."""
        last, self._click = self._click, None
        count = last[2] % 3 + 1 if last is not None and last[0] == cell and now - last[1] <= CLICK_SECONDS else 1
        self.clear()
        if cell is None:
            self._down = None
            return ""
        self._down, self._moved = (cell, count), False
        if count == 1:
            self._span, self._dragging = (cell, cell), True
            return ""
        row, column = cell
        bounds = _word_at(line_of(row), column) if count == 2 else (0, ROW_END)
        if bounds is None:
            return ""
        self._span = ((row, bounds[0]), (row, bounds[1]))
        return self.text(line_of)

    def move(self, cell: Cell) -> None:
        """The held button's motion to `cell`: a drag's other end."""
        down = self._down
        if down is None:
            return
        self._moved = self._moved or cell != down[0]
        if self._dragging and self._span is not None:
            self._span = (self._span[0], cell)

    def release(self, now: float, line_of: Callable[[int], Line]) -> str:
        """The button let go: a drag's text (none for a drag that never left its cell), "" otherwise."""
        down, self._down = self._down, None
        if down is None:
            return ""
        self._click = (down[0], now, down[1]) if not self._moved else None  # a plain click, timed from its release
        if not self._dragging or self._span is None:
            return ""
        self._dragging = False
        return self.text(line_of) if self._span[0] != self._span[1] else self.clear()

    def clear(self) -> str:
        """Let the selection go (a press held stays held, selecting nothing more)."""
        self._span, self._dragging = None, False
        return ""

    def forget(self) -> None:
        """Let everything go, the press held and the last click too: the rows they were on are gone."""
        self.clear()
        self._down, self._click = None, None

    def span_on(self, row: int) -> tuple[int, int] | None:
        """The first and last column the selection holds on row `row`; None off it."""
        if self._span is None:
            return None
        first, last = sorted(self._span)
        if not first[0] <= row <= last[0]:
            return None
        return first[1] if row == first[0] else 0, last[1] if row == last[0] else ROW_END

    def text(self, line_of: Callable[[int], Line]) -> str:
        """The selection's text, row by row, without gutter cells or trailing spaces; "" (and none kept) for blanks.

        A row the TUI wrapped to fit the width (`style.wrap_of`) is joined to the row above instead of starting a new
        line: with one space where the wrap dropped spaces, with nothing inside a word, and as it is in code, so a
        long command or path is copied as the one line it was written as."""
        if self._span is None:
            return ""
        first, last = sorted(self._span)
        texts: list[str] = []
        raw = ""  # the last row's text before its trailing spaces went: a code row's last space is part of the code
        for row in range(first[0], last[0] + 1):
            low, high = self.span_on(row) or (0, -1)
            line = line_of(row)
            kept = "".join(
                cell.text for cell in _cells(line) if cell.start <= high and cell.end >= low and not cell.gutter)
            kind = wrap_of(line) if row > first[0] and texts else None
            if kind is None:
                texts.append(kept.rstrip())
                raw = kept
            elif kind == WRAP_VERBATIM:
                raw = raw + kept
                texts[-1] = raw.rstrip()
            else:
                joined, rest = texts[-1], kept.lstrip()
                raw = joined + (" " if kind == WRAP_SPACE and joined and rest.strip() else "") + rest
                texts[-1] = raw.rstrip()
        while texts and not texts[-1]:
            texts.pop()  # a drag past the content: no empty rows after it
        while texts and not texts[0]:
            texts.pop(0)
        text = "\n".join(texts)
        return text if text.strip() else self.clear()


def _source_clusters(text: str) -> list[tuple[str, str]]:
    """Each cluster `text` is painted as (`width.clusters`, which is NFC), with the code points of `text` it was made
    from (`width.clusters_as_written`): a copy hands back the text as it was written, so a decomposed (NFD) macOS path
    still matches its file. Where the two do not pair one for one, the painted form stands for both."""
    painted = clusters(text)
    if text.isascii() or unicodedata.is_normalized("NFC", text):
        return [(cluster, cluster) for cluster in painted]
    written = clusters_as_written(text)
    if len(written) == len(painted) and all(
        unicodedata.normalize("NFC", unit) == cluster for unit, cluster in zip(written, painted)
    ):
        return list(zip(painted, written))
    return [(cluster, cluster) for cluster in painted]


class _Cell(NamedTuple):
    """One cluster of a row as painted: its first and last column (a wide one two, a zero-width one its base's), its
    text in the row's own code points, whether it is a gutter's, its width, and which span of the row it is in."""

    start: int
    end: int
    text: str
    gutter: bool
    width: int
    span: int


def _cells(line: Line) -> tuple[_Cell, ...]:
    """Each grapheme cluster of `line` as `screen.paint_line` measures it: on the text with no escape sequence or
    control (`screen.without_controls`), cluster by cluster within each span (`width.clusters`), so a column here is
    the column on the screen. A row of at most `CELLS_KEPT_CHARS` is kept until `forget_cells`, as a drag asks again
    for the same rows every frame; a longer one is measured each time, so what is kept stays small."""
    if sum(len(span.text) for span in line) <= CELLS_KEPT_CHARS:
        return _kept_cells(line)
    return _measured(line)


def forget_cells() -> None:
    """Let go of every row `_cells` kept: the pager that showed them has closed."""
    _kept_cells.cache_clear()


def _measured(line: Line) -> tuple[_Cell, ...]:
    cells: list[_Cell] = []
    at = 0
    for index, span in enumerate(without_controls(line)):
        for painted, cluster in _source_clusters(span.text):
            width = cluster_width(painted)
            if width == 0 and cells:
                cells.append(_Cell(cells[-1].start, cells[-1].end, cluster, span.style.gutter, 0, index))
                continue
            cells.append(_Cell(at, at + max(width, 1) - 1, cluster, span.style.gutter, width, index))
            at += width
    return tuple(cells)


_kept_cells = lru_cache(maxsize=CELLS_KEPT)(_measured)


def _word_at(line: Line, column: int) -> tuple[int, int] | None:
    """The first and last column of the word on `column` (letters, digits and `WORD_PUNCTUATION`); None on a blank,
    a gutter or past the row's end."""
    cells = _cells(line)

    def in_word(index: int) -> bool:
        base = cells[index].text[0]  # a cluster: its base decides
        return not cells[index].gutter and (base.isalnum() or base in WORD_PUNCTUATION)

    on = [index for index, cell in enumerate(cells) if cell.start <= column <= cell.end]
    # A zero-width cluster that leads the row (a BOM, a lone mark) shares column 0 with the glyph after it: that one.
    index = next((index for index in on if cells[index].width), on[0] if on else None)
    if index is None or not in_word(index):
        return None
    low = high = index
    while low > 0 and in_word(low - 1):
        low -= 1
    while high + 1 < len(cells) and in_word(high + 1):
        high += 1
    return cells[low].start, cells[high].end


def reversed_cells(line: Line, low: int, high: int) -> Line:
    """`line` with the clusters on columns `low` to `high` (a wide one when either of its cells is) drawn reversed, a
    selection's highlight; gutter cells keep their look, as the copy leaves them out. The text is the one painted
    (`screen.without_controls`), and a style changes only between two clusters of one span: spans are never merged,
    so each is measured and clustered as it was. A span that held only escapes is left out: kept empty, it would read
    as a fill (`style.is_fill`) that the row without the highlight does not have."""
    shown = without_controls(line)
    spans: list[Span] = []
    cells = _cells(shown)
    at = 0
    last = -1  # the span of `shown` the last piece came from
    for index, (given, span) in enumerate(zip(line, shown)):
        if not given.text:
            spans.append(span)  # a fill: the row's background to its edge
            last = -1
        while at < len(cells) and cells[at].span == index:
            cell, at = cells[at], at + 1
            lit = cell.start <= high and cell.end >= low and not span.style.gutter
            style = replace(span.style, reverse=not span.style.reverse) if lit else span.style
            if last == index and spans[-1].style == style:
                spans[-1] = Span(spans[-1].text + cell.text, style)
            else:
                spans.append(Span(cell.text, style))
            last = index
    return tuple(spans)


def _no_rows(index: int, width: int, theme: Theme) -> list[Line]:
    return []


@dataclass
class HistoryPager(Pager):
    """`/history`: the transcript's blocks, each rendered only when a page reaches it.

    `render(index, width, theme)` gives block `index`'s rows; a blank row goes
    above each block that has rows but the first such block. The page's top
    is a block and a row inside it (`item`, `offset`), so opening, moving and
    jumping to either end render only the blocks the page and the last page
    reach, at the frame's width. A move asked for before the first frame is
    made at it; after that each move is made at once, as `Pager` makes it.
    The footer counts entries (blocks), not rows. At most
    `HISTORY_BLOCKS_KEPT` blocks' rows are kept, for one width and theme, the
    last block's always once drawn (with a cap of one, it and one other).
    """

    SEARCHABLE: ClassVar[bool] = False

    lines: Sequence[Line] = ()
    count: int = 0
    render: Callable[[int, int, Theme], list[Line]] = _no_rows
    item: int = 0
    offset: int = 0
    _step: int = field(default=0, init=False, repr=False, compare=False)
    _to_end: bool | None = field(default=None, init=False, repr=False, compare=False)
    _kept: dict[int, list[Line]] = field(default_factory=dict, init=False, repr=False, compare=False)
    _drawn: tuple[int, Theme] | None = field(default=None, init=False, repr=False, compare=False)
    # The width and theme the kept rows, the first block with rows and the last page's top are for.
    _kept_for: tuple[int, Theme] | None = field(default=None, init=False, repr=False, compare=False)
    _first: int | None = field(default=None, init=False, repr=False, compare=False)
    # The last page's top, found for (body rows, count) at `_kept_for`; every frame bounds by it.
    _last_page: tuple[tuple[int, int], tuple[int, int]] | None = field(default=None, init=False, repr=False, compare=False)

    def _scroll(self, step: int, rows: int) -> None:
        self._step += step
        self._settle_if_drawn(rows)

    def _scroll_to_end(self, bottom: bool, rows: int) -> None:
        self._step, self._to_end = 0, bottom
        self._settle_if_drawn(rows)

    def _settle_if_drawn(self, rows: int) -> None:
        if self._drawn is not None:
            self._settle(self._drawn[0], self.body_rows(rows), self._drawn[1])

    def _rows(self, index: int, cols: int, theme: Theme) -> list[Line]:
        """Block `index`'s rows at `cols`, the blank row above it included."""
        rows = self._rendered(index, cols, theme)
        return [(), *rows] if rows and index > self._first_with_rows(cols, theme) else rows

    def _rendered(self, index: int, cols: int, theme: Theme) -> list[Line]:
        """Block `index`'s rows at `cols`, rendered once while kept; the block used longest ago leaves first.

        The last block never leaves: it is the one block that can still
        change (a reply streaming while `/history` is open), and holding it
        keeps the page, and the last page's top found from it, as first drawn.
        When it is the only block kept and that fills the cache (a cap of
        one), nothing leaves, so one block is held beside it.
        """
        rows = self._kept.pop(index, None)
        if rows is None:
            rows = self.render(index, cols, theme)
            if len(self._kept) >= HISTORY_BLOCKS_KEPT:
                oldest = next((kept for kept in self._kept if kept != self.count - 1), None)
                if oldest is not None:
                    del self._kept[oldest]
        self._kept[index] = rows
        return rows

    def shows_nothing(self, cols: int, theme: Theme) -> bool:
        """Whether no block has a row at `cols`; the rows rendered to tell are kept for the first frame."""
        self._keep_for(cols, theme)
        return self._first_with_rows(cols, theme) >= self.count

    def _keep_for(self, cols: int, theme: Theme) -> None:
        """Let go of every kept row and position found at another width or theme."""
        if self._kept_for is None or self._kept_for[0] != cols or self._kept_for[1] is not theme:
            self._kept, self._first, self._last_page = {}, None, None
            self._kept_for = (cols, theme)

    def _first_with_rows(self, cols: int, theme: Theme) -> int:
        """The first block with any rows (`count` when none has any), found once per width and theme."""
        if self._first is None:
            index = 0
            while index < self.count and not self._rendered(index, cols, theme):
                index += 1
            self._first = index
        return self._first

    def _last_page_top(self, body: int, cols: int, theme: Theme) -> tuple[int, int]:
        """Where the page starts when its last row is the last block's last row (the top, for less than a page).

        Found once per body height and block count at the width and theme
        drawn, so a frame that moves nothing walks no block for it.
        """
        key = (body, self.count)
        if self._last_page is not None and self._last_page[0] == key:
            return self._last_page[1]
        index, total = self.count, 0
        while index > 0 and total < body:
            index -= 1
            total += len(self._rows(index, cols, theme))
        top = index, max(total - body, 0)
        self._last_page = (key, top)
        return top

    def _settle(self, cols: int, body: int, theme: Theme) -> None:
        """Make the moves asked for, then keep the top a real row no lower than the last page's."""
        if self._to_end is not None:
            self.item, self.offset = self._last_page_top(body, cols, theme) if self._to_end else (0, 0)
        self.offset += self._step
        self._step, self._to_end = 0, None
        while self.offset < 0 and self.item > 0:
            self.item -= 1
            self.offset += len(self._rows(self.item, cols, theme))
        self.offset = max(self.offset, 0)
        while self.item < self.count - 1 and self.offset >= len(self._rows(self.item, cols, theme)):
            self.offset -= len(self._rows(self.item, cols, theme))
            self.item += 1
        self.item, self.offset = min((self.item, self.offset), self._last_page_top(body, cols, theme))

    def _page(self, cols: int, rows: int, theme: Theme) -> tuple[list[Line], str]:
        self._keep_for(cols, theme)
        self._drawn = (cols, theme)
        body = self.body_rows(rows)
        self._settle(cols, body, theme)
        shown: list[Line] = []
        index, skip = self.item, self.offset
        while index < self.count and len(shown) < body:
            shown.extend(self._rows(index, cols, theme)[skip:])
            index, skip = index + 1, 0
        first = self.item + 1 if self.count else 0
        return shown[:body], f"{first}-{index}/{self.count} entries"
