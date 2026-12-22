"""The /theme picker: the launch looks in the slot, previewed on the logo and the card as the highlight moves.

It holds no IO: the app opens it on the look in use, feeds it keys and clicks,
previews the look under the highlight after every move, and on Enter keeps it
(saved under the OMH home) or on Esc puts the one from before back.

Keys: Up/Down (or k/j, as in the pagers) move one row; Enter keeps the
highlighted look; Esc or Ctrl+C closes. A click on a row moves the highlight
there. Where the slot holds fewer rows than there are looks, the list scrolls so
the highlighted one shows. Where the launch card is no longer on screen to show the look, the app
puts a compact preview (`preview`) above the list.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .keys import CHAR, DOWN, ENTER, ESCAPE, UP, Key, Paste, list_nav_step
from .session_picker import CURRENT_MARK, pointer
from .style import NO_COLOR, Line, Span, Style
from .theme import LAUNCH_PRESETS, Theme
from .width import line_width, truncate_line, wrap_line

MOVE = "move"
PICK = "pick"
CLOSE = "close"
DETAIL = "detail"
# Its keys, longest first: on the info line while it is open.
KEYS = ("↑↓ preview · d details · enter apply · esc cancel",
        "d details · enter apply · esc cancel", "d details · esc cancel")
TITLE = " Launch look"
# The short palette names keep the right margin open for the live scene. Detail and slash completion
# describe both the colours and the layout, even on terminals that cannot draw the swatch.
PALETTES = {
    "spectrum": "Five tool hues",
    "violet": "Iris and orchid",
    "gold": "Honey and gold",
    "graphite": "Slate and cyan",
    "sakura": "Rose and sky",
    "moonlit": "Silver and navy",
    "aurora": "Mint and lilac",
    "ember": "Amber and red",
    "kanagawa-wave": "Teal and indigo",
    "desktop-navy": "White and blue",
}
SUMMARIES = {
    "spectrum": "the five tool-kind hues swept across the logo · a box per section",
    "violet": "violet to magenta, the skill hue's family · one box",
    "gold": "caduceus gold · one box in two columns",
    "graphite": "grey and white, turquoise hyphens · rules, no side edges",
    "sakura": "pastel pink, sky blue and cream · one box",
    "moonlit": "moonlight yellow and silver over navy · rules, no side edges",
    "aurora": "emerald and teal into violet · a box per section",
    "ember": "amber through orange to crimson · one box in two columns",
    "kanagawa-wave": "indigo, spring teal and violet over sumi-ink · rules, no side edges",
    "desktop-navy": "Hermes Desktop's white and electric blue over navy · rules, no side edges",
}
# Short bars have neutral East Asian width and leave space between adjacent rows.
CHIPS = 6


def _strip(styles: Sequence[Style]) -> list[Span]:
    if not styles or styles[0].depth == NO_COLOR:
        return []
    step = (len(styles) - 1) / (CHIPS - 1)
    return [Span("▬▬", styles[round(i * step)]) for i in range(CHIPS)]


@dataclass
class LaunchPicker:
    current: str  # the look in use as it opened: what Esc puts back
    index: int = 0
    first_row: int = 1  # the last render's row of the first look it showed, under the preview and the header
    top: int = 0  # the last render's first look shown: the list scrolls when the slot is shorter than it
    detail: bool = False  # whether the highlighted look's full description is expanded below the list

    def __post_init__(self) -> None:
        self.index = LAUNCH_PRESETS.index(self.current) if self.current in LAUNCH_PRESETS else 0

    @property
    def highlighted(self) -> str:
        return LAUNCH_PRESETS[self.index]

    def handle_key(self, event: Key | Paste) -> str | None:
        """Apply one key: MOVE when the highlight moved, PICK on Enter, DETAIL on d/?, CLOSE on Esc or Ctrl+C."""
        if isinstance(event, Paste):
            return None
        if event.name == ESCAPE or (event.name == CHAR and event.ctrl and event.char == "c"):
            return CLOSE
        if event.name == ENTER:
            return PICK
        plain = event.name == CHAR and not (event.ctrl or event.alt)
        if plain and event.char in ("d", "?"):
            self.detail = not self.detail
            return DETAIL
        step = list_nav_step(event)
        if step != 0 or event.name in (UP, DOWN) or (plain and event.char in ("j", "k")):
            delta = step if step != 0 else (1 if event.name == DOWN or (plain and event.char == "j") else -1)
            return self.move_to(self.index + delta)
        return None

    def move_to(self, index: int) -> str | None:
        """Highlight row `index` (clamped); MOVE when that moved it."""
        index = min(max(index, 0), len(LAUNCH_PRESETS) - 1)
        if index == self.index:
            return None
        self.index = index
        return MOVE

    def _detail_lines(self, width: int, theme: Theme) -> list[Line]:
        """Wrapped full description of the highlighted look, shown when detail mode is toggled on."""
        name = self.highlighted
        summary = SUMMARIES[name]
        head = (Span(f"  {name}: ", theme.heading), Span(summary, theme.text))
        return wrap_line(head, max(width, 1))

    def lines(self, width: int, theme: Theme, max_rows: int, swatches: Mapping[str, Sequence[Style]],
              preview: Sequence[Line] = ()) -> list[Line]:
        """`preview` (when the rest still fits under it), a header row, then a row per look (its name, its colours,
        what it is), as many as `max_rows` holds, scrolled so the highlighted one shows."""
        detail_rows = self._detail_lines(width, theme) if self.detail else []
        shown = list(preview) if len(preview) + 1 + len(LAUNCH_PRESETS) + len(detail_rows) <= max_rows else []
        rows: list[Line] = [*shown, truncate_line((Span(TITLE, theme.heading),), width)]
        self.first_row = len(rows)
        name_width = max(map(len, LAUNCH_PRESETS)) + 2  # the longest name, then the gap the others had
        label_width = max(map(len, PALETTES.values()))
        room = max(max_rows - len(rows) - len(detail_rows), 0)
        if room == 0 and detail_rows:
            room = max(max_rows - len(rows), 0)
            detail_rows = detail_rows[: max(max_rows - len(rows) - room, 0)]
        # The list moves only when the highlight would leave it, and never past its last look.
        top = max(min(self.top, self.index), self.index - room + 1)
        self.top = min(max(top, 0), max(len(LAUNCH_PRESETS) - room, 0))
        for index in range(self.top, min(self.top + room, len(LAUNCH_PRESETS))):
            name = LAUNCH_PRESETS[index]
            highlighted = index == self.index
            mark = CURRENT_MARK if name == self.current else " "
            row: list[Span] = [pointer(highlighted, theme),
                               Span(f"{mark} {name:<{name_width}}", theme.menu_current if highlighted else theme.menu)]
            # A partial strip suggests a different palette. Collapse the label, then the entire strip, as a unit.
            strip = _strip(swatches.get(name, ()))
            if line_width(tuple(row)) + 2 * CHIPS <= width:
                row.extend(strip)
            label = PALETTES[name]
            if line_width(tuple(row)) + 2 + label_width <= width:
                row.append(Span(f"  {label}", theme.text if highlighted else theme.muted))
            rows.append(truncate_line(tuple(row), width))
        rows.extend(detail_rows)
        return rows[: max(max_rows, 0)]
