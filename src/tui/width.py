"""How many terminal cells text occupies, and how to cut it without breaking a glyph.

Every public function NFC-normalizes first and returns NFC text. macOS pastes
Hangul as decomposed jamo; counted (or painted) jamo by jamo, one syllable
would claim up to three glyph positions, so the screen and the terminal would
disagree about where a line ends.

Text is measured by cluster, not by code point: a base character plus its
combining marks, a Hangul syllable left decomposed, an emoji with a skin tone,
a VS16 emoji, a ZWJ family or a flag pair is one unit that is never split by
`truncate` or `wrap`. Widths follow what current terminals paint: combining
marks and controls 0, East Asian Wide/Fullwidth 2 (which, since Unicode 9,
includes every emoji with default emoji presentation), a symbol made emoji by
VS16 2, a pictographic ZWJ sequence one 2-cell glyph, East Asian Ambiguous 1.

`wrap` breaks on "\\n" and on spaces; a word longer than the width is hard
broken after the last `/` that fits (a path or a URL breaks between its
parts) or else at cluster boundaries, and a cluster wider than the width (a
2-cell glyph in 1 cell) gets a line of its own because there is no smaller
unit.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from functools import lru_cache
from itertools import groupby
from operator import itemgetter
import unicodedata

from .style import Line, Span, Style

TAB_CELLS = 4  # a tab is drawn as this many spaces, in the composer and in rendered text
ZWJ = "‍"
VS16 = "️"
NEWLINE = "\n"
SPACE = " "

_ZERO_WIDTH_CATEGORIES = frozenset({"Mn", "Me", "Cf"})
_SPACING_MARK = "Mc"
_WIDE = frozenset({"W", "F"})
# Every frame measures the same short non-ASCII strings again (the composer's rules, the info line, a
# spinner glyph), so their clusters and cluster widths are kept; longer text is measured afresh.
_KEPT_TEXT_CHARS = 256
_KEPT_ENTRIES = 4096
_EMOJI_MODIFIERS = (0x1F3FB, 0x1F3FF)
_REGIONAL_INDICATORS = (0x1F1E6, 0x1F1FF)


def _in_range(code_point: int, bounds: tuple[int, int]) -> bool:
    return bounds[0] <= code_point <= bounds[1]


def is_control(ch: str) -> bool:
    """C0 and C1 controls plus DEL: never painted, never part of another glyph."""
    code_point = ord(ch)
    return code_point < 0x20 or 0x7F <= code_point < 0xA0


_CONTROLS = frozenset(filter(is_control, map(chr, range(0xA0))))


# Unicode's bidirectional embeddings, overrides and isolates (U+202A to U+202E, U+2066 to U+2069). A
# bidi-aware terminal reorders the rest of the row around them, so the cells it draws would not be the
# cells measured (a click would land on another entry), and a command could read in another order than
# it runs. They are zero width already; they are dropped so that no row the TUI paints carries one.
BIDI_CONTROLS = frozenset(map(chr, (*range(0x202A, 0x202F), *range(0x2066, 0x206A))))


def is_unpainted(ch: str) -> bool:
    """A control (`is_control`) or a bidi control (`BIDI_CONTROLS`): dropped from text the TUI did not write."""
    return is_control(ch) or ch in BIDI_CONTROLS


def _is_zero_width(ch: str) -> bool:
    code_point = ord(ch)
    # Hangul medial vowels and final consonants have zero width after a leading consonant.
    return (0x1160 <= code_point <= 0x11FF or 0xD7B0 <= code_point <= 0xD7FF
            or unicodedata.category(ch) in _ZERO_WIDTH_CATEGORIES)


def _is_emoji_modifier(ch: str) -> bool:
    return _in_range(ord(ch), _EMOJI_MODIFIERS)


def _is_regional_indicator(ch: str) -> bool:
    return _in_range(ord(ch), _REGIONAL_INDICATORS)


def char_width(ch: str) -> int:
    """Cells one code point occupies on its own."""
    if is_control(ch) or _is_zero_width(ch):
        return 0
    if unicodedata.east_asian_width(ch) in _WIDE:
        return 2
    return 1


# Unicode 17 emoji-data.txt, Extended_Pictographic, alternating start and exclusive end. Python unicodedata
# omits this property. Only a ZWJ boundary needs this lookup (UAX #29 GB11), never ordinary typing.
_PICTOGRAPHIC_EDGES = (
    0xA9, 0xAA, 0xAE, 0xAF, 0x203C, 0x203D, 0x2049, 0x204A, 0x2122, 0x2123, 0x2139, 0x213A, 0x2194, 0x219A,
    0x21A9, 0x21AB, 0x231A, 0x231C, 0x2328, 0x2329, 0x23CF, 0x23D0, 0x23E9, 0x23F4, 0x23F8, 0x23FB,
    0x24C2, 0x24C3, 0x25AA, 0x25AC, 0x25B6, 0x25B7, 0x25C0, 0x25C1, 0x25FB, 0x25FF, 0x2600, 0x2605,
    0x260E, 0x260F, 0x2611, 0x2612, 0x2614, 0x2616, 0x2618, 0x2619, 0x261D, 0x261E, 0x2620, 0x2621,
    0x2622, 0x2624, 0x2626, 0x2627, 0x262A, 0x262B, 0x262E, 0x2630, 0x2638, 0x263B, 0x2640, 0x2641,
    0x2642, 0x2643, 0x2648, 0x2654, 0x265F, 0x2661, 0x2663, 0x2664, 0x2665, 0x2667, 0x2668, 0x2669,
    0x267B, 0x267C, 0x267E, 0x2680, 0x2692, 0x2698, 0x2699, 0x269A, 0x269B, 0x269D, 0x26A0, 0x26A2,
    0x26A7, 0x26A8, 0x26AA, 0x26AC, 0x26B0, 0x26B2, 0x26BD, 0x26BF, 0x26C4, 0x26C6, 0x26C8, 0x26C9,
    0x26CE, 0x26D0, 0x26D1, 0x26D2, 0x26D3, 0x26D5, 0x26E9, 0x26EB, 0x26F0, 0x26F6, 0x26F7, 0x26FB,
    0x26FD, 0x26FE, 0x2702, 0x2703, 0x2705, 0x2706, 0x2708, 0x270E, 0x270F, 0x2710, 0x2712, 0x2713,
    0x2714, 0x2715, 0x2716, 0x2717, 0x271D, 0x271E, 0x2721, 0x2722, 0x2728, 0x2729, 0x2733, 0x2735,
    0x2744, 0x2745, 0x2747, 0x2748, 0x274C, 0x274D, 0x274E, 0x274F, 0x2753, 0x2756, 0x2757, 0x2758,
    0x2763, 0x2765, 0x2795, 0x2798, 0x27A1, 0x27A2, 0x27B0, 0x27B1, 0x27BF, 0x27C0, 0x2934, 0x2936,
    0x2B05, 0x2B08, 0x2B1B, 0x2B1D, 0x2B50, 0x2B51, 0x2B55, 0x2B56, 0x3030, 0x3031, 0x303D, 0x303E,
    0x3297, 0x3298, 0x3299, 0x329A, 0x1F004, 0x1F005, 0x1F02C, 0x1F030, 0x1F094, 0x1F0A0, 0x1F0AF, 0x1F0B1,
    0x1F0C0, 0x1F0C1, 0x1F0CF, 0x1F0D1, 0x1F0F6, 0x1F100, 0x1F170, 0x1F172, 0x1F17E, 0x1F180, 0x1F18E, 0x1F18F,
    0x1F191, 0x1F19B, 0x1F1AE, 0x1F1E6, 0x1F201, 0x1F210, 0x1F21A, 0x1F21B, 0x1F22F, 0x1F230, 0x1F232, 0x1F23B,
    0x1F23C, 0x1F240, 0x1F249, 0x1F260, 0x1F266, 0x1F322, 0x1F324, 0x1F394, 0x1F396, 0x1F398, 0x1F399, 0x1F39C,
    0x1F39E, 0x1F3F1, 0x1F3F3, 0x1F3F6, 0x1F3F7, 0x1F3FB, 0x1F400, 0x1F4FE, 0x1F4FF, 0x1F53E, 0x1F549, 0x1F54F,
    0x1F550, 0x1F568, 0x1F56F, 0x1F571, 0x1F573, 0x1F57B, 0x1F587, 0x1F588, 0x1F58A, 0x1F58E, 0x1F590, 0x1F591,
    0x1F595, 0x1F597, 0x1F5A4, 0x1F5A6, 0x1F5A8, 0x1F5A9, 0x1F5B1, 0x1F5B3, 0x1F5BC, 0x1F5BD, 0x1F5C2, 0x1F5C5,
    0x1F5D1, 0x1F5D4, 0x1F5DC, 0x1F5DF, 0x1F5E1, 0x1F5E2, 0x1F5E3, 0x1F5E4, 0x1F5E8, 0x1F5E9, 0x1F5EF, 0x1F5F0,
    0x1F5F3, 0x1F5F4, 0x1F5FA, 0x1F650, 0x1F680, 0x1F6C6, 0x1F6CB, 0x1F6D3, 0x1F6D5, 0x1F6E6, 0x1F6E9, 0x1F6EA,
    0x1F6EB, 0x1F6F1, 0x1F6F3, 0x1F700, 0x1F7DA, 0x1F800, 0x1F80C, 0x1F810, 0x1F848, 0x1F850, 0x1F85A, 0x1F860,
    0x1F888, 0x1F890, 0x1F8AE, 0x1F8B0, 0x1F8BC, 0x1F8C0, 0x1F8C2, 0x1F8D0, 0x1F8D9, 0x1F900, 0x1F90C, 0x1F93B,
    0x1F93C, 0x1F946, 0x1F947, 0x1FA00, 0x1FA58, 0x1FA60, 0x1FA6E, 0x1FB00, 0x1FC00, 0x1FFFE,
)


def _pictographic(ch: str) -> bool:
    return bool(bisect_right(_PICTOGRAPHIC_EDGES, ord(ch)) % 2)


def _extends(cluster: str, ch: str) -> bool:
    """True when `ch` belongs to the glyph `cluster` started rather than starting one."""
    if not cluster or cluster[0] in _CONTROLS or ch in _CONTROLS:
        return False
    if cluster[-1] == ZWJ and _pictographic(cluster[0]) and _pictographic(ch):
        return True
    if _is_zero_width(ch) or unicodedata.category(ch) == _SPACING_MARK:
        return True
    if _is_emoji_modifier(ch) or _composes(cluster[-1], ch):
        return True
    return len(cluster) == 1 and _is_regional_indicator(cluster) and _is_regional_indicator(ch)


def _composes(before: str, ch: str) -> bool:
    """True when NFC writes `before` and the letter `ch` as one code point (Kirat Rai: U+16D63 U+16D67 is U+16D69).

    Every other character NFC joins to the one before it is a mark, which `_extends` joins already. A narrow letter
    is asked here, so text NFC has not composed yet (`clusters_as_written`) splits where NFC text does."""
    if unicodedata.category(ch) != "Lo" or unicodedata.east_asian_width(ch) in _WIDE:
        return False
    return len(unicodedata.normalize("NFC", before + ch)) == 1


def _cluster_end(text: str, start: int, end: int) -> int:
    """Extend a glyph or chip using only its endpoints and whether it is a singleton."""
    first = text[start]
    while end < len(text) and _extends(first if end == start + 1 else first + text[end - 1], text[end]):
        end += 1
    return end


def _segment(text: str) -> list[str]:
    result: list[str] = []
    end = 0
    for index, ch in enumerate(text):
        if index < end:
            continue
        if index > end and _extends(result[-1], ch):
            # Extend the previous singleton once. The next boundary is already known.
            end = _cluster_end(text, index - 1, index + 1)
            result[-1] = text[index - 1:end]
        else:
            result.append(ch)
    return result


@lru_cache(maxsize=_KEPT_ENTRIES)
def _kept_clusters(text: str) -> tuple[str, ...]:
    return tuple(_segment(unicodedata.normalize("NFC", text)))


def clusters(text: str) -> list[str]:
    """The NFC text split into the units a cursor steps over and a cut may fall between (a new list each call)."""
    if text.isascii():  # already NFC, and no ASCII character joins another
        return list(text)
    if len(text) <= _KEPT_TEXT_CHARS:
        return list(_kept_clusters(text))
    return _segment(unicodedata.normalize("NFC", text))


def clusters_as_written(text: str) -> list[str]:
    """`clusters` without its NFC step: the same units in `text`'s own code points, for a copy or a cut that must hand
    back what was written (a decomposed macOS path still matches its file). `cell_width` measures one as painted."""
    return list(text) if text.isascii() else _segment(text)


def without_last_cluster(text: str) -> str:
    """What Backspace at the end of `text` leaves: the last cluster gone whole, the rest in its own code points."""
    return "".join(clusters_as_written(text)[:-1])


def _ascii_width(text: str) -> int:
    """Cells of ASCII text: one per printable character, none for a control or DEL."""
    return len(text) if text.isprintable() else sum(1 for ch in text if ch.isprintable())


def cluster_width(cluster: str) -> int:
    """Cells one cluster from `clusters()` occupies."""
    if cluster.isascii():
        return _ascii_width(cluster)
    return _wide_cluster_width(cluster)


@lru_cache(maxsize=_KEPT_ENTRIES)
def _wide_cluster_width(cluster: str) -> int:
    if VS16 in cluster:
        return 2
    if ZWJ in cluster and sum(1 for ch in cluster if not _is_zero_width(ch)) > 1:
        return 2
    width = 0
    for index, ch in enumerate(cluster):
        if index and _is_emoji_modifier(ch):
            continue
        width += char_width(ch)
    return width


def cell_width(text: str) -> int:
    if text.isascii():
        return _ascii_width(text)
    return sum(cluster_width(cluster) for cluster in clusters(text))


# An item is one cluster with its width and the style of the span it came from;
# the plain-text functions use `None` as the style. Truncation and wrapping run
# on items so text and styled lines share one implementation.
_Item = tuple[str, int, Style | None]


def _text_items(text: str, style: Style | None = None) -> list[_Item]:
    if text.isascii():
        return [(ch, 1 if ch.isprintable() else 0, style) for ch in text]
    return [(cluster, cluster_width(cluster), style) for cluster in clusters(text)]


def _line_items(line: Line) -> list[_Item]:
    if type(line) is tuple and len(line) == 1:
        return _text_items(line[0].text, line[0].style)
    return [item for span in line for item in _text_items(span.text, span.style)]


def _items_text(items: Sequence[_Item]) -> str:
    return "".join(cluster for cluster, _, _ in items)


def _items_line(items: Sequence[_Item]) -> Line:
    spans: list[Span] = []
    text: list[str] = []
    style: Style | None = None
    for cluster, _, incoming in items:
        if style is not None and style == incoming:
            text.append(cluster)
        else:
            if style is not None:
                spans.append(Span("".join(text), style))
            style = incoming if incoming is not None else Style()
            text = [cluster]
    if style is not None:
        spans.append(Span("".join(text), style))
    return tuple(spans)


_item_width = itemgetter(1)


def _items_width(items: Sequence[_Item]) -> int:
    return sum(map(_item_width, items))


def _fit(items: list[_Item], cells: int) -> list[_Item]:
    """The longest prefix that fits in the available cells."""
    for index, (_, width, _) in enumerate(items):
        cells -= width
        if cells < 0:
            return items[:index]
    return items[:]


def _truncate_items(items: list[_Item], cells: int, ellipsis: str) -> list[_Item]:
    if cells <= 0:
        return []
    if _items_width(items) <= cells:
        return items
    ellipsis_clusters = clusters(ellipsis)
    ellipsis_width = sum(cluster_width(cluster) for cluster in ellipsis_clusters)
    if ellipsis_width > cells:
        return _fit(items, cells)
    kept = _fit(items, cells - ellipsis_width)
    style = items[len(kept)][2] if len(kept) < len(items) else None
    return kept + [(cluster, cluster_width(cluster), style) for cluster in ellipsis_clusters]


def truncate(text: str, cells: int, ellipsis: str = "…") -> str:
    """`text` cut to at most `cells`, ending in `ellipsis` when anything was cut."""
    return _items_text(_truncate_items(_text_items(text), cells, ellipsis))


def _wrap_paragraph(items: list[_Item], cells: int) -> list[tuple[list[_Item], str | None]]:
    """The paragraph's rows, each with how it goes on from the row above: None for the first, "space" after a break
    that dropped spaces, "cut" inside a word too long for a row (`style.WRAP_SPACE`, `style.WRAP_CUT`)."""
    if len(items) <= cells and _items_width(items) <= cells:
        return [(items, None)]
    lines: list[tuple[list[_Item], str | None]] = []
    line: list[_Item] = []
    kind: str | None = None  # how `line` goes on from the row before it
    width = 0
    pending: list[_Item] = []  # spaces seen since the last word; dropped at a break
    for spaces, run in groupby(items, key=lambda item: item[0] == SPACE):
        token = list(run)
        if spaces:
            pending = token
            continue
        token_width = _items_width(token)
        gap = len(pending)  # A space is always one cell.
        if width + gap + token_width <= cells:
            line.extend(pending + token)
            width += gap + token_width
            pending = []
            continue
        if line:
            lines.append((line, kind))
            line, width, kind = [], 0, "space"
        pending = []
        for item in token:  # fits on a fresh line in one go, or is hard broken
            if line and width + item[1] > cells:
                cut = _path_break(line, item)
                lines.append((line[:cut], kind))
                line, kind = line[cut:], "cut"
                width = _items_width(line)
            line.append(item)
            width += item[1]
    lines.append((line + _fit(pending, cells - width), kind))
    return lines


def _path_break(line: list[_Item], following: _Item) -> int:
    """Where a word hard broken at the end of `line`, before `following`, breaks: after the last `/` in it that has
    text before it (a path or a URL breaks between its parts), else at the end of the line. A `/` of a `//` (a URL's
    scheme) is not one, so `https://` never stands alone."""
    for index in range(len(line) - 1, 0, -1):
        after = line[index + 1] if index + 1 < len(line) else following
        if line[index][0] == "/" and line[index - 1][0] != "/" and after[0] != "/":
            return index + 1
    return len(line)


def _wrap_items(items: list[_Item], cells: int) -> list[tuple[list[_Item], str | None]]:
    cells = max(cells, 1)
    wrapped: list[tuple[list[_Item], str | None]] = []
    start = 0
    for index, (cluster, _, _) in enumerate(items):
        if cluster == NEWLINE:
            wrapped.extend(_wrap_paragraph(items[start:index], cells))
            start = index + 1
    if not start:
        return _wrap_paragraph(items, cells)
    wrapped.extend(_wrap_paragraph(items[start:], cells))
    return wrapped


def wrap(text: str, cells: int) -> list[str]:
    """`text` as lines of at most `cells` each (see the module docstring for the rules)."""
    return [_items_text(line) for line, _kind in _wrap_items(_text_items(text), cells)]


def line_width(line: Line) -> int:
    return sum(cell_width(span.text) for span in line)


def truncate_left(text: str, cells: int, ellipsis: str = "…") -> str:
    """`text` cut from the LEFT to `cells`, keeping its end: for paths, whose end says what they name."""
    text = unicodedata.normalize("NFC", text)
    if cell_width(text) <= cells:
        return text
    if cells <= cell_width(ellipsis):
        return _items_text(_fit(_text_items(ellipsis), cells)) if cells > 0 else ""
    kept = ""
    for cluster in reversed(clusters(text)):
        if cell_width(ellipsis + cluster + kept) > cells:
            break
        kept = cluster + kept
    return ellipsis + kept


def truncate_line(line: Line, cells: int, ellipsis: str = "…") -> Line:
    """`truncate` for a styled line; the ellipsis takes the style of the text it replaces."""
    return _items_line(_truncate_items(_line_items(line), cells, ellipsis))


def wrap_line(line: Line, cells: int) -> list[Line]:
    """`wrap` for a styled line; every span keeps its style across the breaks."""
    return [_items_line(row) for row, _kind in _wrap_items(_line_items(line), cells)]


def wrap_line_marked(line: Line, cells: int) -> list[tuple[Line, str | None]]:
    """`wrap_line`, each row with how it goes on from the row above (None, "space" or "cut"; see `_wrap_paragraph`),
    for a caller that marks its rows so a copy joins them again (`style.wrap_mark`)."""
    return [(_items_line(row), kind) for row, kind in _wrap_items(_line_items(line), cells)]
