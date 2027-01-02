"""The Native TUI pixel wordmark and the shipped Rich logo used by Hermes.

The TUI paints five rows of unambiguous ASCII in the selected look, leaves the
skin's own banner alone, and accepts custom artwork as text. A start shows the
whole mark at the size that fits, above the banner, and a partial redraw or a
switch never repeats it.
"""

from __future__ import annotations

import unittest
from unittest import mock

from _tui_lines import line_text
from test_tui_app import FakePoller, ScriptedTerminal
from test_tui_modes import SID, RecordingClient
from test_tui_theme import DARK_BACKGROUNDS, LIGHT_BACKGROUNDS, contrast
from omh.skin_pack import SKIN_THEMES, default_theme, logo_from_text, skin_colors, skin_logo
from omh.tui.app import BANNER_BRAND, LOGO_MIN_ROWS, App, banner_logo
from omh.tui.gateway import Response
from omh.tui.screen import paint_line
from omh.tui.style import COLOR_16, COLOR_256, NO_COLOR, TRUECOLOR
from omh.tui.theme import (
    DEFAULT_LAUNCH,
    KIND_HUES,
    LAUNCH_PALETTES,
    LAUNCH_PRESETS,
    LOGO_BLOCK,
    is_light,
    launch_palette,
    logo_lines,
)
from omh.tui.width import line_width

SKY_GRADIENT = ["#B8F4FF", "#7FDBFF", "#40D6DE", "#00CED1", "#0FA3AF", "#0B7E8A"]
LOGO_WIDTH = 100
COMPACT_WIDTH = 77


class StartClient(RecordingClient):
    def call(self, method: str, params: dict, timeout: float = 30.0) -> dict:
        return {"session_id": SID, "stored_session_id": "stored-1", "info": {"model": "m", "cwd": "/p"}}


def started(rows: int, cols: int) -> tuple[App, list[str]]:
    """A launched app after its first frame, and everything on its terminal, scrollback first."""
    app = App(ScriptedTerminal(rows, cols), StartClient(), {}, poller=FakePoller())  # type: ignore[arg-type]
    app.startup()
    return app, shown(app)


def shown(app: App) -> list[str]:
    app._render()
    screen = app.terminal.screen  # type: ignore[attr-defined]
    return screen.history() + screen.lines()


def painted(look: str = DEFAULT_LAUNCH, background: str | None = None, skin=None):
    skin = skin or default_theme()
    surface = background or skin_colors(skin.skin_name)["status_bar_bg"]
    return logo_lines(skin, background, launch_palette(look, surface))


def logo_text() -> list[str]:
    return [line_text(row) for row in painted()]


def cells(row) -> list[tuple[str, str]]:
    """(character, colour) per cell of one logo row."""
    return [(char, span.style.fg) for span in row for char in span.text]


class ReaderTests(unittest.TestCase):
    def test_every_shipped_skin_has_six_rows_a_hundred_cells_wide_with_the_markup_off(self) -> None:
        for skin in SKIN_THEMES:
            with self.subTest(skin=skin.short_name):
                rows = skin_logo(skin.skin_name)
                self.assertEqual(len(rows), 6)
                self.assertEqual({len(text) for text, _, _ in rows}, {LOGO_WIDTH})
                native = painted(skin=skin)
                self.assertEqual(len(native), 5)
                self.assertEqual(max(map(line_width, native)), LOGO_WIDTH)
                self.assertEqual([line_text(line) for line in native], logo_text())
                for text, colour, _bold in rows:
                    self.assertNotIn("[", text)
                    self.assertNotIn("]", text)
                    self.assertTrue(colour.startswith("#"))
        self.assertEqual([colour for _text, colour, _bold in skin_logo("omh")], SKY_GRADIENT)
        self.assertEqual([bold for _text, _colour, bold in skin_logo("omh")], [True, True, False, False, False, False])

    def test_a_row_without_a_tag_or_a_colour_keeps_its_text_and_the_block_ends_at_the_next_key(self) -> None:
        document = "name: x\nbanner_logo: |-\n  plain row\n  [bold]bold row[/]\n  [#12AB34] lead[/]\ncolors:\n  a: \"#000000\"\n"
        self.assertEqual(
            logo_from_text(document), [("plain row", "", False), ("bold row", "", True), (" lead", "#12AB34", False)]
        )


class PaintTests(unittest.TestCase):
    def test_every_glyph_of_every_look_reaches_three_to_one_on_every_background(self) -> None:
        for look in LAUNCH_PRESETS:
            for background in (None, *LIGHT_BACKGROUNDS, *DARK_BACKGROUNDS):
                surface = background or skin_colors(default_theme().skin_name)["status_bar_bg"]
                for number, row in enumerate(painted(look, background)):
                    with self.subTest(look=look, background=background, row=number):
                        worst = min(contrast(colour, surface) for char, colour in cells(row) if char != " ")
                        self.assertGreaterEqual(worst, 3.0)

    def test_ascii_pixels_fill_one_cell_and_keep_each_letter_separate(self) -> None:
        for width in (COMPACT_WIDTH, LOGO_WIDTH):
            for look in LAUNCH_PRESETS:
                with self.subTest(width=width, look=look):
                    logo = banner_logo(default_theme(), "#0E151E", width, 24, palette=launch_palette(look, "#0E151E"))
                    rows = [line_text(line) for line in logo[:-1]]
                    self.assertEqual(len(rows), 5)
                    self.assertEqual(max(map(len, rows)), width)
                    self.assertEqual(set("".join(rows)), {"#", " "})
                    # The eleven vertical channels of negative space separate all ten letters and both dashes.
                    columns = ["".join(col) for col in zip(*(row.ljust(width) for row in rows), strict=True)]
                    units = "".join(" " if col.isspace() else "#" for col in columns).split()
                    self.assertEqual(len(units), len("OH-MY-HERMES"))
                    self.assertGreaterEqual(min(map(len, units)), 3)
                    for line in logo[:-1]:
                        for span in line:
                            if span.text.isspace():
                                self.assertIsNone(span.style.bg)
                            else:
                                self.assertTrue(span.style.fg)
                                self.assertEqual(span.style.bg, span.style.fg)

    def test_the_same_lettering_survives_every_colour_depth(self) -> None:
        for width in (80, 120):
            for depth in (TRUECOLOR, COLOR_256, COLOR_16, NO_COLOR):
                with self.subTest(width=width, depth=depth):
                    logo = banner_logo(default_theme(), None, width, 24, depth)
                    for row in logo[:-1]:
                        painted_row = paint_line(row, width)
                        if depth == NO_COLOR:
                            self.assertNotIn("m", painted_row)
                            self.assertTrue(painted_row.startswith(line_text(row)))
                        elif depth == COLOR_256:
                            self.assertIn("48;5;", painted_row)
                        elif depth == COLOR_16:
                            self.assertNotIn("48;", painted_row)
                            self.assertNotIn("38;", painted_row)
                        else:
                            self.assertIn("48;2;", painted_row)

    def test_a_painted_pixel_hides_its_character_and_an_unpainted_one_shows_it(self) -> None:
        # A terminal with a minimum contrast lifted the `#` off its own colour, and the logo read as rows of `#`.
        for depth in (TRUECOLOR, COLOR_256, COLOR_16, NO_COLOR):
            with self.subTest(depth=depth):
                styles = [span.style for row in banner_logo(default_theme(), None, 120, 24, depth)[:-1]
                          for span in row if LOGO_BLOCK in span.text]
                self.assertTrue(styles)
                for style in styles:
                    self.assertEqual(style.conceal, depth in (TRUECOLOR, COLOR_256))
                    self.assertEqual(style.sgr().startswith("\x1b[8;"), style.conceal)

    def test_spectrum_sweeps_the_kind_hues_across_the_columns(self) -> None:
        row = painted("spectrum", "#0E151E")[2]
        faces = [colour for char, colour in cells(row) if char == LOGO_BLOCK]
        self.assertGreater(len(set(faces)), 40)  # a colour per column, not per row
        self.assertEqual(faces[0], KIND_HUES["skill"][0])  # the sweep starts on the skill hue, left
        self.assertNotEqual(faces[0], faces[-1])

    def test_a_ramp_keeps_each_rows_colour_where_it_already_reaches_three_to_one(self) -> None:
        for look in ("violet", "gold"):
            for background in ("#0E151E", "#FFFFFF"):
                palette = launch_palette(look, background)
                for number, row in enumerate(painted(look, background)):
                    faces = {colour for char, colour in cells(row) if char == LOGO_BLOCK}
                    with self.subTest(look=look, background=background, row=number):
                        self.assertEqual(faces, {palette.faces[number]})

    def test_graphite_draws_grey_oh_my_white_hermes_and_only_the_hyphens_in_colour(self) -> None:
        dark = LAUNCH_PALETTES["graphite"][0]
        row = cells(painted("graphite", "#0E151E")[2])
        sparks = [index for index, (char, colour) in enumerate(row) if colour == dark.spark]
        self.assertEqual(sparks, [18, 19, 20, 21, 43, 44, 45, 46])  # only the two cross-word dashes
        self.assertEqual(row[0][1], dark.greys[2])  # O
        self.assertEqual(row[-1][1], dark.whites[2])  # S, the last block cell

    def test_a_light_background_takes_each_looks_light_set(self) -> None:
        for look in LAUNCH_PRESETS:
            with self.subTest(look=look):
                self.assertIs(launch_palette(look, "#FFFFFF"), LAUNCH_PALETTES[look][1])
                self.assertIs(launch_palette(look, "#0E151E"), LAUNCH_PALETTES[look][0])
                self.assertTrue(is_light("#FFFFFF"))
        # The kind hues' light lime is an olive; spectrum's light sweep ends on its own lime instead.
        self.assertNotEqual(LAUNCH_PALETTES["spectrum"][1].sweep[-1], KIND_HUES["web"][1])

    def test_no_escape_sequence_or_control_character_from_the_skin_reaches_the_terminal(self) -> None:
        planted = [("a\x1b[31mb\x07c\x1b]0;title\x07d\u009b2Je", "#123456", False)]
        with mock.patch("omh.tui.theme.skin_logo", return_value=planted):
            (row,) = painted()
        self.assertEqual(line_text(row), "abcde")

    def test_custom_skin_art_keeps_its_glyphs_bold_and_width_budget(self) -> None:
        custom = [("#42", "#123456", True), ("abc", "#234567", False)]
        with mock.patch("omh.tui.theme.skin_logo", return_value=custom):
            first, second, blank = banner_logo(default_theme(), None, 3, 24)
            self.assertEqual((line_text(first), line_text(second), blank), ("#42", "abc", ()))
            self.assertTrue(all(span.style.bold and span.style.bg is None for span in first))
            self.assertTrue(all(not span.style.bold for span in second))
            self.assertEqual(banner_logo(default_theme(), None, 2, 24), [])



class StartTests(unittest.TestCase):
    def test_a_start_wide_and_tall_enough_shows_the_logo_above_the_banner(self) -> None:
        self.assertEqual(LOGO_MIN_ROWS, 24)
        _app, screen = started(LOGO_MIN_ROWS, LOGO_WIDTH)
        logo = logo_text()
        self.assertEqual(screen[: len(logo)], logo)
        self.assertEqual(screen[len(logo)], "")
        self.assertTrue(screen[len(logo) + 1].startswith(BANNER_BRAND))

    def test_a_medium_start_shows_the_complete_compact_logo_and_keeps_the_banner(self) -> None:
        compact = [line_text(row) for row in banner_logo(default_theme(), None, COMPACT_WIDTH, LOGO_MIN_ROWS)]
        self.assertEqual(len(compact), 6)
        for width in (COMPACT_WIDTH, 80, LOGO_WIDTH - 1):
            with self.subTest(width=width):
                _app, screen = started(LOGO_MIN_ROWS, width)
                self.assertEqual(screen[:len(compact)], compact)
                self.assertTrue(screen[len(compact)].startswith(BANNER_BRAND))

    def test_a_terminal_narrower_than_the_logo_or_shorter_than_the_minimum_gets_the_banner_alone(self) -> None:
        for rows, cols in ((LOGO_MIN_ROWS, COMPACT_WIDTH - 1), (LOGO_MIN_ROWS - 1, 160)):
            with self.subTest(rows=rows, cols=cols):
                _app, screen = started(rows, cols)
                self.assertTrue(screen[0].startswith(BANNER_BRAND), screen[:3])
                self.assertEqual(banner_logo(default_theme(), None, cols, rows), [])

    def test_a_full_redraw_shows_it_again_on_top_of_the_whole_session_only(self) -> None:
        app, _screen = started(30, 120)
        app.transcript.add_notice("one")
        app._full_redraw()
        self.assertEqual(shown(app)[:len(logo_text())], logo_text())
        app.transcript.add_notice("two")
        with mock.patch("omh.tui.app.REDRAW_TAIL_ROWS", 2):  # the redraw leaves "one" out
            app._full_redraw()
            screen = shown(app)
        self.assertTrue(screen[0].startswith(BANNER_BRAND), screen[:3])

    def test_a_new_session_does_not_repeat_it(self) -> None:
        app, _screen = started(30, 120)
        app._new_session("")
        calls = app.client.calls  # type: ignore[attr-defined]
        self.assertEqual(calls[-1][0], "session.create")
        app._on_response(Response(len(calls), {"session_id": "live-2", "stored_session_id": "s2"}, None))
        app._full_redraw()
        screen = shown(app)
        self.assertTrue(screen[0].startswith(BANNER_BRAND), screen[:3])
        self.assertNotIn(logo_text()[0], screen)


if __name__ == "__main__":
    unittest.main()
