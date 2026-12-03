"""One local, read-only chart over the ordered points of an `omh_ui` call."""
from __future__ import annotations

from dataclasses import dataclass

from .keys import LEFT, RIGHT, Key, Paste
from .pager import Pager
from .style import Line, Span
from .subagents import Hit
from .theme import Theme
from .width import cell_width, truncate, truncate_line


@dataclass(frozen=True)
class Chart:
    title: str
    points: tuple[tuple[str, int | float], ...]

    def lines(self, width: int, theme: Theme, count: int | None = None, *, preview: int | None = None) -> list[Line]:
        start = max(len(self.points) - count, 0) if count else 0
        count = len(self.points) - start
        visible = count if preview is None else min(count, preview)
        start = len(self.points) - visible
        points = self.points[start:]
        scale = max(value for _, value in self.points)
        values = [str(value) if isinstance(value, int) else format(value, ".6g") for _, value in self.points]
        labels = min(max(cell_width(label) for label, _ in self.points), max(width // 3, 1))
        value_cols = max(map(len, values))
        bar_cols = max(min(width - labels - value_cols - 4, 48), 0)
        summary = f"{count} of {len(self.points)} points · scale 0–{scale:.6g}"
        if visible < count:
            summary += f" · showing {visible}"
        rows: list[Line] = [(Span(self.title, theme.heading),), (Span(summary, theme.muted),)]
        for (label, value), number in zip(points, values[start:], strict=True):
            label = truncate(label, labels)
            pad = " " * (labels - cell_width(label))
            fill = round(value / scale * bar_cols * 8) if scale else 0
            full, part = divmod(fill, 8)
            bar = "█" * full + (" ▏▎▍▌▋▊▉"[part] if part else "")
            rows.append((Span(f"{label}{pad}  ", theme.text), Span(number.rjust(value_cols), theme.text),
                         Span(f"  {bar}", theme.accent)))
        return [truncate_line(row, width) for row in rows]


@dataclass(frozen=True)
class ChartSnapshot:
    chart: Chart
    count: int
    done: bool = True


@dataclass
class ChartView:
    chart: Chart
    index: int = 0  # steps back from All

    @property
    def selected(self) -> int:
        return len(self.ranges) - 1 - self.index

    @property
    def ranges(self) -> tuple[int, ...]:
        total = len(self.chart.points)
        # ponytail: count windows, not date parsing. Points arrive in producer order.
        return tuple(sorted({min(7, total), min(14, total), total}))

    @property
    def count(self) -> int:
        return self.ranges[self.selected]

    def step(self, key: str) -> None:
        self.index = min(max(self.index + (1 if key == LEFT else -1), 0), len(self.ranges) - 1)

    def controls(self, width: int, theme: Theme) -> tuple[Line, tuple[Hit, ...]]:
        if len(self.ranges) == 1:
            return (), ()
        spans: list[Span] = []
        hits: list[Hit] = []
        x = 0
        for index, count in enumerate(self.ranges):
            label = "All" if index == len(self.ranges) - 1 else str(count)
            selected = index == self.selected
            text = f"[{label}]" if selected else f" {label} "
            spans.append(Span(text, theme.accent if selected else theme.text))
            hits.append(Hit(x, min(x + len(text), width), str(len(self.ranges) - 1 - index)))
            spans.append(Span(" "))
            x += len(text) + 1
        return truncate_line(tuple(spans[:-1]), width), tuple(hits)

    def dock_has_controls(self, cap: int) -> bool:
        return cap >= 4 and len(self.ranges) > 1  # keep the title, summary and at least one bar

    def dock(self, width: int, theme: Theme, cap: int) -> list[Line]:
        controls, _ = self.controls(width, theme) if self.dock_has_controls(cap) else ((), ())
        preview = max(cap - 2 - bool(controls), 0)
        chart = self.chart.lines(width, theme, self.count, preview=preview)
        return ([controls, *chart] if controls else chart)[:cap]


class ChartPager(Pager):
    def __init__(self, view: ChartView) -> None:
        super().__init__("Chart", ())
        self.view = view

    def handle_key(self, event: Key | Paste, rows: int) -> bool:
        if isinstance(event, Key) and event.name in (LEFT, RIGHT) and not (event.ctrl or event.alt or event.shift):
            previous = self.view.index
            self.view.step(event.name)
            if previous != self.view.index:
                self.clear_selection()
                self.top = 0
            return True
        if isinstance(event, Key) and event.ctrl and not event.alt and event.char == "o":
            return False
        return super().handle_key(event, rows)

    def _page(self, cols: int, rows: int, theme: Theme) -> tuple[list[Line], str]:
        self.lines = self.view.chart.lines(cols, theme, self.view.count)
        return super()._page(cols, rows, theme)

    def footer(self, position: str, theme: Theme) -> list[Line]:
        keys = "←→ range · " if len(self.view.ranges) > 1 else ""
        return [(Span(f" {keys}Esc closes · ↑↓ scroll · {position} ", theme.status),)]
