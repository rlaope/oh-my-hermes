"""The living wallpaper (owner request 2026-10-29): each launch look paints the terminal's background its own colour
and keeps a scene moving in the screen's blank cells.

The background is the look's `ground` (`theme.look_ground`), which the app
sets as the terminal's default background with OSC 11 while the wallpaper
shows and puts back on every way out (`App._sync_ground`). This module says
only which cells of the scene are lit at a clock time: `scene(look, cols,
rows, seconds, light)` is every lit cell of a `cols` by `rows` screen as
`Cell(row, col, char, fg, bg, frame)`, a pure function of its arguments (no state,
and the scattering comes from a fixed hash, `_noise`, not from `random`), so
the same moment always gives the same cells. The screen layer
(`screen.LiveRegion`) keeps the cells that fall on a blank cell, paints them
with absolute moves over the screen and takes them off before anything can
scroll, so none reaches the scrollback.

The scenes are pixel art (owner's choice of 2026-10-29, after characters
such as `%t;:` and rings of `O` read as broken text): a cell is two pixels,
one over the other, drawn with a half block, `▀` in the top pixel's colour
over the bottom pixel's as background, `▄` for a bottom pixel alone, and for
two of one colour a space on that colour, which fills the whole cell where a
block glyph would leave the terminal's line spacing showing as a stripe; a
pixel left out shows the ground. Nothing else is drawn.

Each look keeps a small pixel illustration together on the lower right.
The right-aligned frame is fixed across animation ticks. The screen can
lift the whole frame to clear a panel or leave it off a crowded screen,
so the edges of text never cut the art into fragments. The default look,
spectrum, keeps the terminal's own ground and draws no illustration.

It is ambience behind work: never more than `LIT_CEILING` of the screen, no
pixel past `AMBIENT_CONTRAST` against the ground, and a pixel's colour is
stepped to `LEVELS`, so a cell keeps its bytes until a pixel in it changes
and the screen layer repaints only what moved. Everything that moves moves
within a second.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import lru_cache
import math

from .theme import (
    LAUNCH_PALETTES, LogoPalette, _logo_stops, blend, contrast_ratio,
)

# How often the app paints the scene's changed cells between frames (a turn's frames, every spinner tick, bring it
# along too): about four times a second keeps the motion visible within a second while an idle screen writes little.
TICK_SECONDS = 0.25
PEAK = 0.9  # the furthest a pixel's colour goes from the ground toward the look's, where the cap allows it
LEVELS = 8  # brightness steps: a cell keeps its bytes until its step changes
# No pixel stands out from the ground by more than this, well under the 4.5:1 the theme gives words: ambience never
# reads as loud as text. A step that would is taken down until it does not.
AMBIENT_CONTRAST = 3.0
# At most this share of a screen's cells is lit at any moment: motifs big enough to read at a glance, and five cells
# in six left to the ground, so the scene stays behind the work rather than a picture over it (the test samples every
# look on six screen sizes).
LIT_CEILING = 1 / 6
MIN_COLS, MIN_ROWS = 80, 24  # a screen smaller than this has no scene (its ground still shows): the motifs need room
TAU = 2 * math.pi
# The only glyphs drawn: a cell's top pixel, its bottom pixel, and for two of one colour a space on that background,
# which fills the cell to its edges where a block glyph leaves the terminal's line spacing showing as a stripe.
UPPER, LOWER, FULL = "▀", "▄", " "
# A full silhouette in eight text rows, even in the preview beside a short picker.
ART_WIDTH, ART_ROWS = 26, 8
RIGHT_INSET, BOTTOM_INSET = 3, 5
HEADER_ROWS = 8  # keep moving artwork away from the wordmark and version
CLEAR = "."  # a bitmap pixel left out so the ground shows
# desktop-navy: the two colours Hermes Desktop's composer edge runs to from its brand blue (raw.css's spectrum red and
# spectrum yellow), where along the line the red sits (portal-composer.css: 84.135%), the share of the width the line
# starts at, and the seconds its light takes over the line's own length.
SPECTRUM_EDGE = ("#AA1515", "#DDD61C")
SPECTRUM_RED_AT = 0.84
SPECTRUM_LIGHT_SECONDS = 4.0

Sprite = tuple[str, ...]  # a bitmap, top row first, one letter a pixel: a colour role, or `CLEAR`

MOON: Sprite = (  # a rim, b body, c shade
    "......aaa.....",
    "....abba......",
    "...abbb.......",
    "..abbb........",
    ".abbbc........",
    ".abbcc........",
    "abbbcc........",
    "abbbbc.......a",
    "abbbbbc.....aa",
    ".abbbbbccccaab",
    ".abbbbbbbbbba.",
    "..abbbbbbbba..",
    "....accbcca...",
    "......aaa.....",
)
SPARKLE: tuple[Sprite, ...] = (("w",), (".s.", "sws", ".s."), ("..s..", "..s..", "sswss", "..s..", "..s.."))
BLOSSOM: Sprite = (  # five petals round a centre: p petal, q petal's shade, c centre
    ".p.p.",
    "ppqpp",
    ".qcq.",
    "ppqpp",
    "..p..",
)
PETAL: tuple[Sprite, Sprite] = (("pq",), ("p", "q"))  # a falling petal, turning
FLAME: tuple[Sprite, Sprite, Sprite] = (  # the fire's three frames: r outer red, o orange, y yellow core
    (
        ".....r......",
        "....rr......",
        "....ror.....",
        "...rroor..r.",
        "...roooor.r.",
        "..rrooyorrr.",
        "..rooyyoor..",
        ".rrooyyyor..",
        ".rooyyyyoor.",
        ".rooyyyyyor.",
        "..rooyyyor..",
        "...rrooorr..",
    ),
    (
        "......r.....",
        "......rr....",
        ".....ror....",
        ".r..roorr...",
        ".r.roooor...",
        ".rrroyoorr..",
        "..rooyyoor..",
        "..royyyoorr.",
        ".rooyyyyoor.",
        ".roooyyyyor.",
        "..rooyyyor..",
        "..rrooorr...",
    ),
    (
        "............",
        ".....r..r...",
        "....rr.ror..",
        "....rorroor.",
        "...rooooor..",
        "...rooyyoor.",
        "..rroyyyoor.",
        "..rooyyyyor.",
        ".rooyyyyyor.",
        ".rooyyyyoor.",
        "..rooyyyor..",
        "...rroooor..",
    ),
)
SUN: Sprite = (  # a sun's disc: o rim, y body, w glint
    "...ooo...",
    ".ooyyyoo.",
    ".owwyyyo.",
    "oywyyyyyo",
    "oyyyyyyyo",
    "oyyyyyyyo",
    ".oyyyyyo.",
    ".ooyyyoo.",
    "...ooo...",
)
JELLYFISH: tuple[Sprite, Sprite] = (  # its bell open, then pulsed shut: e edge, b bell, w glint, t tentacle
    (
        "....eeeee....",
        "..eebbbbbee..",
        ".ebwwbbbbbbe.",
        "ebwwbbbbbbbbe",
        "ebbbbbbbbbbbe",
        "eeeeeeeeeeeee",
        ".t..t..t..t..",
        ".t..t..t..t..",
        "..t..t..t..t.",
        "..t..t..t..t.",
        ".t..t..t..t..",
        ".t...t..t..t.",
        "..t..t...t...",
        "..t...t..t...",
        "......t......",
    ),
    (
        ".....eee.....",
        "...eebbbee...",
        "..ebwwbbbbe..",
        "..ewwbbbbbe..",
        "..ebbbbbbbe..",
        "..ebbbbbbbe..",
        "...eeeeeee...",
        "...t.t.t.t...",
        "..t..t..t.t..",
        "..t.t..t..t..",
        "...t..t..t...",
        "...t.t..t.t..",
        "..t..t...t...",
        "..t...t..t...",
        "......t......",
    ),
)
CLOUD: Sprite = (
    "......wwww.......",
    ".....wbbbbww.....",
    "..wwwbbbbbbbw....",
    ".wbbbbbbbbbbbww..",
    "wbbbbbbbbbbbbbbw.",
    ".cccccccccccccc..",
)
BREAKER: Sprite = (  # w foam, t teal, b rolling blue water, d deep current
    "........wwwww..........",
    "......wwtwwttww........",
    ".....wwtbbbwtwww.......",
    "....wwtbdddbww.w.......",
    "....wtbdddbb.w.........",
    "...wtbdddbb............",
    "..wwtbdddb.............",
    "..wtbbdddbb............",
    ".wtbbddddbbw.....www...",
    "wwtbbdddddttwwwwwtttw..",
    "ttbbdddbbbbdttttbbbbbww",
    "bbddbbttttbbbbdddbbbbtt",
    "bbbttbbbbbbdddddttttbbb",
    ".bbddddddbbbbbbbbbbbbb.",
)
SPRITES: dict[str, Sprite | tuple[Sprite, ...]] = {
    "MOON": MOON, "SPARKLE": SPARKLE, "BLOSSOM": BLOSSOM, "PETAL": PETAL, "FLAME": FLAME, "SUN": SUN,
    "JELLYFISH": JELLYFISH, "CLOUD": CLOUD, "BREAKER": BREAKER,
}


@dataclass(frozen=True)
class Frame:
    """Fixed footprint, including empty pixels the scene may light on its next tick."""

    top: int
    left: int
    rows: int

    def offset(self, starts: Mapping[int, int]) -> int | None:
        """Move as one to the lowest clear run above the controls. Leave the header alone."""
        run = 0
        for row in range(self.top + self.rows - 1, HEADER_ROWS - 1, -1):
            start = starts.get(row)
            run = run + 1 if start is not None and start <= self.left else 0
            if run == self.rows:
                return row - self.top
        return None


@dataclass(frozen=True)
class Cell:
    """One lit cell of the scene: where on the screen (0-based), its half-block glyph, its colour, and the colour
    under the glyph's other half (None: the ground)."""

    row: int
    col: int
    char: str
    fg: str
    bg: str | None = None
    frame: Frame | None = None


def _noise(index: int, salt: int = 0) -> float:
    """A fixed pseudo-random number in [0, 1) for `index` and `salt` (a 32-bit integer hash), the same every call."""
    value = (index * 0x9E3779B1 + salt * 0x85EBCA77 + 0x165667B1) & 0xFFFFFFFF
    value ^= value >> 16
    value = (value * 0x7FEB352D) & 0xFFFFFFFF
    value ^= value >> 15
    value = (value * 0x846CA68B) & 0xFFFFFFFF
    value ^= value >> 16
    return value / 0x100000000


def _wave(seconds: float, period: float, phase: float) -> float:
    """0 to 1 and back over `period` seconds, starting `phase` (0 to 1) of the way through."""
    return 0.5 + 0.5 * math.sin(TAU * (seconds / period + phase))


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(value, high))


def _frame(frames: tuple[Sprite, ...], seconds: float, period: float, phase: float = 0.0) -> Sprite:
    """The frame of `frames` showing at `seconds`, each held `period` seconds in turn."""
    return frames[int(seconds / period + phase * len(frames)) % len(frames)]


@lru_cache(maxsize=512)
def _ramp(ground: str, colour: str) -> tuple[str, ...]:
    """Reuse the same contrast-limited steps as an illustration moves or pulses."""
    reach = PEAK
    while reach > 0 and contrast_ratio(blend(ground, colour, reach), ground) > AMBIENT_CONTRAST:
        reach -= 1 / 64
    return tuple(blend(ground, colour, reach * i / LEVELS) for i in range(1, LEVELS + 1))


class _Canvas:
    """The pixels being drawn, two to a cell's height (`height` pixel rows), the later of two on one pixel winning;
    each colour the ground mixed toward a colour by a stepped strength (`tone`)."""

    def __init__(self, cols: int, rows: int, ground: str) -> None:
        self.cols, self.height, self.ground = cols, 2 * rows, ground
        self.pixels: dict[tuple[int, int], str] = {}

    def tone(self, colour: str, strength: float) -> str | None:
        """Quantise brightness once per colour, keeping faint shades close to the look's own ground."""
        steps = round(_clamp(strength, 0.0, 1.0) * LEVELS)
        if steps <= 0:
            return None
        return _ramp(self.ground, colour)[steps - 1]

    def dot(self, y: float, x: float, colour: str | None) -> None:
        """Light pixel (`y`, `x`) (pixel rows, columns) in `colour`, already toned; nothing off screen or for None."""
        at = (int(math.floor(y)), int(math.floor(x)))
        if colour is not None and 0 <= at[0] < self.height and 0 <= at[1] < self.cols:
            self.pixels[at] = colour

    def sprite(self, top: int, left: int, art: Sprite, colours: Mapping[str, str | None]) -> None:
        """Draw one bitmap, omitting its transparent pixels."""
        for down, line in enumerate(art):
            for across, letter in enumerate(line):
                if letter != CLEAR:
                    self.dot(top + down, left + across, colours[letter])

    def cells(self, frame: Frame, scale: int) -> tuple[Cell, ...]:
        """Pair vertical pixels. At double size each pixel fills two cells, without any font-dependent seam."""
        cells = []
        for (y, x), colour in sorted(self.pixels.items()):
            if scale == 2:
                for col in (frame.left + 2 * x, frame.left + 2 * x + 1):
                    cells.append(Cell(frame.top + y, col, FULL, colour, colour, frame))
                continue
            row, col = frame.top + y // 2, frame.left + x
            if y % 2:
                if (y - 1, x) not in self.pixels:
                    cells.append(Cell(row, col, LOWER, colour, None, frame))
            else:
                bottom = self.pixels.get((y + 1, x))
                cells.append(Cell(row, col, FULL if colour == bottom else UPPER, colour, bottom, frame))
        return tuple(cells)


def _sparkle(canvas: _Canvas, y: int, x: int, colour: str, seconds: float, phase: float) -> None:
    """A four-point star with a slow pulse, always clear of the main silhouette."""
    shine = _wave(seconds, 3.2, phase)
    star = SPARKLE[round(2 * shine)]
    radius = len(star) // 2
    canvas.sprite(y - radius, x - radius, star, {"s": canvas.tone(colour, 0.55),
                                                "w": canvas.tone(colour, 0.55 + 0.45 * shine)})


def _glow(canvas: _Canvas, y: int, x: int, colour: str, seconds: float) -> None:
    """A soft, stepped halo. Only its outermost tiles scatter."""
    breath = _wave(seconds, 4.8, 0)
    for row in range(0, canvas.height, 2):
        for col in range(0, canvas.cols, 2):
            radius = math.hypot((row + 1 - y) / 8, (col + 1 - x) / 11)
            if radius > 0.78 + 0.22 * _noise(row * canvas.cols + col):
                continue
            shade = canvas.tone(colour, (0.55 + 0.14 * breath) * (1 - radius) + 0.08)
            for dy in (0, 1):
                for dx in (0, 1):
                    canvas.dot(row + dy, col + dx, shade)


def _moonlit(canvas: _Canvas, palette: LogoPalette, seconds: float) -> None:
    """A crisp crescent, two stars and two drifting strips of cloud."""
    stops = _logo_stops(palette)
    canvas.sprite(0, 6, MOON, {"a": canvas.tone(stops[0], 1.0), "b": canvas.tone(stops[0], 0.94),
                               "c": canvas.tone(stops[1], 0.75)})
    for row, left, width in ((13, 14, 8), (15, 2, 8)):
        shift = round(3 * _wave(seconds, 9, row / 3))
        for dx in range(width):
            canvas.dot(row, left + shift + dx, canvas.tone(stops[3], 0.45))
    _sparkle(canvas, 4, 16, stops[0], seconds, 0)
    _sparkle(canvas, 7, 2, stops[1], seconds, 0.45)


def _sakura(canvas: _Canvas, palette: LogoPalette, seconds: float) -> None:
    """Five blossoms on one arching bough. Loose petals turn on the way down."""
    stops = _logo_stops(palette)
    for col in range(4, 26):
        row = 11 - round(8 * math.sin((col - 4) / 16))
        canvas.dot(row, col, canvas.tone(stops[1], 0.45))
        if col >= 18:
            canvas.dot(row + 1, col, canvas.tone(stops[1], 0.55))
    for i, (y, x) in enumerate(((8, 3), (4, 7), (1, 12), (6, 15), (0, 18))):
        colour = stops[i % 2]
        canvas.sprite(y, x, BLOSSOM, {"p": canvas.tone(colour, 0.95), "q": canvas.tone(colour, 0.63),
                                      "c": canvas.tone(stops[-1], 1.0)})
    for index, left in enumerate((10, 15, 23)):
        phase = (seconds / 4 + index / 3) % 1
        row = 8 + int(7 * phase)
        x = left - round(4 * phase + math.sin(TAU * phase))
        colour = canvas.tone(stops[0], 0.9 * math.sin(math.pi * phase))
        canvas.sprite(row, x, _frame(PETAL, seconds, 0.6, index / 3), {"p": colour, "q": colour})


def _aurora(canvas: _Canvas, palette: LogoPalette, seconds: float) -> None:
    """Sheer folds of light above a bright, sinuous hem. The tile fringe dissolves into the sky."""
    stops = _logo_stops(palette)
    for x in range(canvas.cols):
        t = x / canvas.cols
        phase = TAU * (t * 1.25 + seconds / 11)
        hem = round((canvas.height - 2) * (0.72 + 0.23 * math.sin(phase) + 0.05 * math.cos(phase * 2)))
        at = t * (len(stops) - 1)
        colour = blend(stops[int(at)], stops[int(at) + 1], at % 1)
        fold = (0.64 + 0.36 * _wave(seconds, 6, 4 * t)) * math.sin(math.pi * t) ** 0.35
        for y in range(hem + 1):
            fade = y / hem
            if fade < 0.3 and _noise((y // 2) * canvas.cols + x // 2) > 0.3 + fade * 2:
                continue
            glow = 0.98 if y == hem else fold * (0.22 + 0.65 * fade)
            canvas.dot(y, x, canvas.tone(colour, glow))
    _sparkle(canvas, canvas.height - 3, canvas.cols // 3, stops[1], seconds, 0.45)


def _ember(canvas: _Canvas, palette: LogoPalette, seconds: float) -> None:
    """The flame flickers in a warm pool of light with two rising sparks."""
    stops = _logo_stops(palette)
    _glow(canvas, 9, 13, stops[3], seconds)
    canvas.sprite(3, 7, _frame(FLAME, seconds, 0.4), {
        "r": canvas.tone(stops[-1], 0.75), "o": canvas.tone(stops[2], 0.9), "y": canvas.tone(stops[0], 1.0)})
    for index, col in enumerate((9, 16)):
        phase = (seconds / 2.5 + index / 2) % 1
        canvas.dot(4 - 4 * phase, col + math.sin(TAU * phase), canvas.tone(stops[1], 1 - phase))


def _gold(canvas: _Canvas, palette: LogoPalette, seconds: float) -> None:
    """A golden disc with eight rays that grow with its pulse."""
    stops = _logo_stops(palette)
    pulse = _wave(seconds, 3.6, 0)
    canvas.sprite(3, 8, SUN, {"o": canvas.tone(stops[3], 0.77), "y": canvas.tone(stops[2], 0.92),
                              "w": canvas.tone(stops[0], 1.0)})
    for ray in range(8):
        angle = TAU * ray / 8
        for radius in (6, 7):
            brightness = 0.95 if radius == 6 else 0.25 + 0.75 * pulse
            canvas.dot(7 + round(radius * math.sin(angle)), 12 + round(radius * math.cos(angle)),
                       canvas.tone(stops[1], brightness))
    _sparkle(canvas, 3, 22, stops[0], seconds, 0.45)
    _sparkle(canvas, 12, 2, stops[1], seconds, 0.0)


def _violet(canvas: _Canvas, palette: LogoPalette, seconds: float) -> None:
    """One gliding jellyfish with a pulsing bell and two rising bubbles."""
    stops = _logo_stops(palette)
    x = 6 + round(math.sin(TAU * seconds / 8))
    _glow(canvas, 4, x + 6, stops[3], seconds)
    canvas.sprite(0, x, _frame(JELLYFISH, seconds, 1.2), {
        "e": canvas.tone(stops[3], 1), "b": canvas.tone(stops[4], 0.68),
        "w": canvas.tone(stops[0], 1), "t": canvas.tone(stops[2], 0.8)})
    for index, col in enumerate((3, 22)):
        phase = (seconds / 5 + index / 2) % 1
        y = round(12 * (1 - phase))
        canvas.sprite(y, col, (".o.", "o.o", ".o."), {"o": canvas.tone(stops[2], 0.75 * math.sin(math.pi * phase))})


def _graphite(canvas: _Canvas, palette: LogoPalette, seconds: float) -> None:
    """One outlined raincloud, a few silver streaks and turquoise ripples."""
    grey = palette.greys[0] if palette.greys else palette.label
    canvas.sprite(0, 5, CLOUD, {"w": canvas.tone(palette.brand, 0.87), "b": canvas.tone(grey, 0.66),
                                "c": canvas.tone(grey, 0.4)})
    for i, x in enumerate((7, 10, 13, 16, 19)):
        phase = (seconds / 1.65 + i * 0.39) % 1
        colour = palette.spark if i == 2 and palette.spark else grey
        if phase < 0.65:
            y = 6 + round(phase * 9)
            canvas.dot(y, x, canvas.tone(colour, 0.55))
            canvas.dot(y + 1, x, canvas.tone(colour, 0.9))
        else:
            radius = 1 + round(8 * (phase - 0.65))
            tone = canvas.tone(colour, 1 - phase * 0.65)
            for delta in range(-radius, radius + 1):
                canvas.dot(14 if abs(delta) == radius else 15, x + delta, tone)


def _kanagawa_wave(canvas: _Canvas, palette: LogoPalette, seconds: float) -> None:
    """The breaking crest curls over an open hollow. The undercurrent rolls into the foreground."""
    stops = _logo_stops(palette)
    x = 1 + round(math.sin(TAU * seconds / 8))
    canvas.sprite(1, x, BREAKER, {"w": canvas.tone(stops[0], 1.0), "t": canvas.tone(stops[0], 0.76),
                                  "b": canvas.tone(stops[1], 0.72), "d": canvas.tone(stops[2], 0.4)})
    for col in range(2, 24):
        row = 13 + round(1.5 * math.sin(TAU * (col / 17 + seconds / 6)))
        canvas.dot(row, col, canvas.tone(stops[1], 0.96))
    _sparkle(canvas, 3, 21, stops[0], seconds, 0.08)
    _sparkle(canvas, 6, 17, stops[0], seconds, 0.58)


def _desktop_navy(canvas: _Canvas, palette: LogoPalette, seconds: float) -> None:
    """Hermes Desktop's composer edge, low on the right: one line half a cell thick that runs from the look's blue
    through red to yellow (`SPECTRUM_EDGE`), fading in from its left end, with a light going along it. Nothing else
    is drawn: that shell's own ambience is this one line."""
    blue = palette.label  # the look's blue: the brand blue's ink on navy, the brand blue itself on a light ground
    red, yellow = SPECTRUM_EDGE
    wide = canvas.cols
    line = canvas.height - 1  # a cell's bottom pixel, so the line is `▄` and never a full cell
    reach = 0.14  # how far along the line the light shows either side of its middle
    head = (seconds / SPECTRUM_LIGHT_SECONDS) % (1 + 2 * reach) - reach  # from just off one end to just off the other
    for x in range(wide):
        share = x / wide
        if share < SPECTRUM_RED_AT:
            colour = blend(blue, red, share / SPECTRUM_RED_AT)
        else:
            colour = blend(red, yellow, (share - SPECTRUM_RED_AT) / (1 - SPECTRUM_RED_AT))
        near = max(0.0, 1 - abs(share - head) / reach)
        canvas.dot(line, x, canvas.tone(colour, min(1.0, share / 0.12) * (0.7 + 0.3 * near)))


SCENES: dict[str, Callable[[_Canvas, LogoPalette, float], None]] = {
    "violet": _violet, "gold": _gold, "graphite": _graphite,
    "sakura": _sakura, "moonlit": _moonlit, "aurora": _aurora, "ember": _ember,
    "kanagawa-wave": _kanagawa_wave, "desktop-navy": _desktop_navy,
}


def scene(look: str, cols: int, rows: int, seconds: float, light: bool) -> tuple[Cell, ...]:
    """Every lit cell of launch look `look`'s scene on a `cols` by `rows` screen at clock time `seconds`, in its
    light set on a light terminal; none for the default look (it has no scene) or an unknown name, which takes the
    default look, nor on a screen under `MIN_COLS` by `MIN_ROWS`. The same arguments give the same cells."""
    if cols < MIN_COLS or rows < MIN_ROWS or look not in SCENES:
        return ()
    palette = LAUNCH_PALETTES[look][1 if light else 0]
    scale = 2 if cols >= 140 and rows >= 52 else 1
    width, height = ART_WIDTH, ART_ROWS
    if look == "aurora":
        width, height, scale = ART_WIDTH + round((cols - MIN_COLS) * 0.4), max(ART_ROWS, rows // 4), 1
    elif look == "desktop-navy":
        width, height, scale = ART_WIDTH + (cols - MIN_COLS) // 2, 1, 1
    frame = Frame(rows - BOTTOM_INSET - height * scale, cols - RIGHT_INSET - width * scale, height * scale)
    canvas = _Canvas(width, height, palette.ground)
    SCENES[look](canvas, palette, seconds)
    return canvas.cells(frame, scale)
