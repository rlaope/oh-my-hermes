"""Draw an `omh_ui` panel: the A2UI Basic Catalog v1.0 layout subset as terminal rows.

Read-only (`plugin_bundle.omh.tools.ui_tool`): the tree is validated there and walked here. Text is Markdown,
its link targets dropped as `/dag` evidence drops them, since the model's text is untrusted. Each source line is
cleaned first, as the evidence reader does: a control character between `]` and `(` would otherwise slip past the
link filter and be dropped by the Markdown renderer, reviving the link and showing its target.
"""
from __future__ import annotations

from typing import Any

from ..plugin_bundle.omh.tools.ui_tool import children, surface_tree
from .dag_evidence import _inert_links
from .markdown import clean_text, render_markdown
from .style import Line, Span
from .theme import Theme
from .ui_chart import Chart
from .width import line_width, truncate_line

ROW_GAP = 2


def surface_chart(components: object) -> Chart | None:
    """A validated `omh_ui` Chart, with titles and labels rendered as literal text."""
    if not (isinstance(components, list) and len(components) == 1 and isinstance(components[0], dict)
            and components[0].get("component") == "Chart"):
        return None
    tree = surface_tree(components)
    return None if isinstance(tree, str) else _chart(tree["root"])


def _chart(record: dict[str, Any]) -> Chart:
    def label(text: str, fallback: str) -> str:
        return _inert_links(clean_text(text)).encode("utf-8", "replace").decode().strip() or fallback

    return Chart(label(record["title"], "Chart"), tuple(
        (label(point["label"], "—"), point["value"]) for point in record["points"]
    ))


def _pad(line: Line, width: int) -> Line:
    line = truncate_line(line, width) if line_width(line) > width else line
    return (*line, Span(" " * (width - line_width(line))))


def _rows(tree: dict[str, dict[str, Any]], key: str, width: int, theme: Theme) -> list[Line]:
    record = tree[key]
    kind, kids = record["component"], children(record)
    if kind == "Text":
        text = "\n".join(clean_text(line) for line in record["text"].split("\n"))
        return render_markdown(_inert_links(text), width, theme)
    if kind == "Chart":
        return _chart(record).lines(width, theme, 7)
    if kind == "Divider":
        return [(Span("─" * width, theme.rule),)]
    if kind == "Column":
        return [row for kid in kids for row in _rows(tree, kid, width, theme)]
    if kind == "List":
        if width <= 2:
            return [row for kid in kids for row in _rows(tree, kid, width, theme)]
        rows: list[Line] = []
        for kid in kids:
            drawn = _rows(tree, kid, width - 2, theme)
            rows += [((Span("• " if index == 0 else "  ", theme.muted), *row)) for index, row in enumerate(drawn)]
        return rows
    if kind == "Card":
        if width <= 4:
            return _rows(tree, kids[0], width, theme)
        inner = width - 4
        edge = "─" * (inner + 2)
        side = Span("│", theme.rule)
        body = [(side, Span(" "), *_pad(row, inner), Span(" "), side) for row in _rows(tree, kids[0], inner, theme)]
        return [(Span(f"╭{edge}╮", theme.rule),), *body, (Span(f"╰{edge}╯", theme.rule),)]
    # Row: children side by side in equal columns, the shorter ones padded below.
    if not kids:
        return []
    if width < len(kids) + ROW_GAP * (len(kids) - 1):
        return [row for kid in kids for row in _rows(tree, kid, width, theme)]
    column = (width - ROW_GAP * (len(kids) - 1)) // len(kids)
    cells = [_rows(tree, kid, column, theme) for kid in kids]
    gap = Span(" " * ROW_GAP)
    return [
        tuple(span for index, cell in enumerate(cells) for span in (
            *((gap,) if index else ()), *_pad(cell[line] if line < len(cell) else (), column)))
        for line in range(max(len(cell) for cell in cells))
    ]


def surface_rows(components: object, width: int, theme: Theme) -> list[Line] | None:
    """The panel's rows at `width`, or None when `components` is not a tree `omh_ui` accepts."""
    tree = surface_tree(components)
    return None if isinstance(tree, str) else _rows(tree, "root", max(width, 1), theme)
