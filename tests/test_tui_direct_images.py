"""Direct kitty placement, the graphics query's answer and the visuals line a picture-drawing screen gets."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh.console_choices import (
    GRAPHICS_FILE_ENV,
    VISUALS_LINE,
    session_graphics_marker,
    visuals_line,
)
from omh.tui.app import App
from omh.tui.inline_image import MODE_DIRECT, MODE_KITTY, Preview, placed
from omh.tui.keys import KeyDecoder
from omh.tui.style import NO_COLOR, TRUECOLOR, media_of
from omh.tui.terminal import INLINE_KITTY, INLINE_UNICODE, inline_graphics
from omh.tui.theme import DEFAULT_THEME
from omh.tui.transcript import ImageBlock, Transcript, UserBlock

TRANSMIT = "\x1b_Ga=T,U=1,i=42,c=4,r=3,f=100,q=2,m=0;QUJD\x1b\\"


class DirectPlacementTests(unittest.TestCase):
    def test_the_last_row_places_the_picture_from_the_first_without_an_id(self) -> None:
        preview = placed(Preview(MODE_KITTY, 4, 3, (), TRANSMIT, 42), 5)
        self.assertEqual((preview.mode, len(preview.lines)), (MODE_DIRECT, 3))
        self.assertEqual([media_of(line) for line in preview.lines[:2]], [None, None])
        self.assertEqual(
            media_of(preview.lines[2]),
            "\x1b7\x1b[2A\r\x1b[5C\x1b_Ga=T,C=1,c=4,r=3,f=100,q=2,m=0;QUJD\x1b\\\x1b8",
        )


    def test_taller_cells_get_a_wider_box_so_the_picture_keeps_its_shape(self) -> None:
        preview = placed(Preview(MODE_KITTY, 4, 3, (), TRANSMIT, 42), 0, 2.5)
        self.assertEqual(preview.cols, 5)
        self.assertIn("c=5,r=3", media_of(preview.lines[2]) or "")


class DirectRowsTests(unittest.TestCase):
    def test_the_picture_survives_under_a_prompt_and_under_a_tool_call(self) -> None:
        preview = placed(Preview(MODE_KITTY, 4, 3, (), TRANSMIT, 42), 5)
        for block in (UserBlock("look", images=("[Image #1]",), previews=(preview,)), ImageBlock("a.png", preview)):
            transcript = Transcript()
            transcript.add_aside(block)
            lines = transcript.take_stable_lines(60, DEFAULT_THEME, final=True)
            self.assertEqual(sum(media_of(line) is not None for line in lines), 1, type(block).__name__)


class GraphicsAnswerTests(unittest.TestCase):
    def test_a_late_answer_types_nothing(self) -> None:
        keys = KeyDecoder().feed(b"\x1b_Gi=31;OK\x1b\\x")
        self.assertEqual("".join(key.char for key in keys), "x")


class MultiplexerTests(unittest.TestCase):
    def test_zellij_over_kitty_does_not_get_placeholders(self) -> None:
        environ = {"KITTY_WINDOW_ID": "1", "TERM": "xterm-kitty"}
        self.assertEqual(inline_graphics(environ), INLINE_KITTY)
        self.assertEqual(inline_graphics({**environ, "ZELLIJ": "0"}), INLINE_UNICODE)


class VisualsLineTests(unittest.TestCase):
    def test_only_a_tui_session_whose_marker_exists_gets_the_line(self) -> None:
        with tempfile.NamedTemporaryFile() as marker, patch.dict(os.environ, {GRAPHICS_FILE_ENV: marker.name}):
            self.assertEqual(visuals_line("tui", [], is_first_turn=True), VISUALS_LINE)
            self.assertEqual(visuals_line("telegram", [], is_first_turn=True), "")
            self.assertEqual(visuals_line("tui", [], is_first_turn=False), "")
        with patch.dict(os.environ, {GRAPHICS_FILE_ENV: marker.name}):
            self.assertEqual(visuals_line("tui", [], is_first_turn=True), "")

    def test_shared_gateway_session_marker_isolates_sessions_and_ignores_dead_pids(self) -> None:
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {GRAPHICS_FILE_ENV: ""}):
            live = session_graphics_marker(home, "sess-a", os.getpid())
            os.makedirs(os.path.dirname(live), exist_ok=True)
            with open(live, "w", encoding="utf-8"):
                pass
            self.assertEqual(
                visuals_line("tui", [], is_first_turn=True, omh_home=home, session_id="sess-a"),
                VISUALS_LINE,
            )
            self.assertEqual(
                visuals_line("tui", [], is_first_turn=True, omh_home=home, session_id="sess-b"),
                "",
            )
            self.assertEqual(
                visuals_line("telegram", [], is_first_turn=True, omh_home=home, session_id="sess-a"),
                "",
            )
            with patch("omh.plugin_bundle.omh.console_choices._pid_alive", return_value=False):
                self.assertEqual(
                    visuals_line("tui", [], is_first_turn=True, omh_home=home, session_id="sess-a"),
                    "",
                )

    def test_app_moves_and_clears_session_graphics_marker(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            stub = object.__new__(App)
            stub.environ = {"OMH_HOME": home}
            stub.terminal = type("Term", (), {"kitty_graphics": True})()
            stub.color_depth = TRUECOLOR
            stub.stored_id = "sess-1"
            stub._graphics_announced = False
            stub._graphics_session_marker = ""
            pid_marker = os.path.join(home, "runtime", "tui-graphics", str(os.getpid()))
            stub.announce_graphics(pid_marker)
            first = session_graphics_marker(home, "sess-1", os.getpid())
            self.assertTrue(os.path.exists(pid_marker))
            self.assertTrue(os.path.exists(first))

            stub.stored_id = "sess-2"
            stub._sync_graphics_session_marker()
            second = session_graphics_marker(home, "sess-2", os.getpid())
            self.assertFalse(os.path.exists(first))
            self.assertTrue(os.path.exists(second))

            stub.clear_graphics()
            self.assertFalse(os.path.exists(second))

            stub.color_depth = NO_COLOR
            stub._sync_graphics_session_marker()
            self.assertFalse(os.path.exists(second))

    def test_placed_clamps_width_and_preserves_media_mark_on_narrow_redraw(self) -> None:
        preview = placed(Preview(MODE_KITTY, 64, 3, (), TRANSMIT, 42), 7, 2.5, max_cols=40)
        self.assertEqual(preview.cols, 40)
        self.assertIn("c=40,r=3", media_of(preview.lines[2]) or "")
        # Narrowing the transcript below the preview width still preserves the media mark.
        transcript = Transcript()
        transcript.add_aside(UserBlock("look", images=("[Image #1]",), previews=(preview,)))
        lines = transcript.take_stable_lines(20, DEFAULT_THEME, final=True)
        self.assertEqual(sum(media_of(line) is not None for line in lines), 1)

    def test_symlinked_graphics_marker_is_refused_and_shared_gateway_isolates_env(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            # A shared gateway that inherited TUI 1's OMH_GRAPHICS_FILE must not leak visuals onto sess-b.
            inherited = os.path.join(home, "runtime", "tui-graphics", str(os.getpid()))
            os.makedirs(os.path.dirname(inherited), exist_ok=True)
            with open(inherited, "w", encoding="utf-8"):
                pass
            with patch.dict(os.environ, {GRAPHICS_FILE_ENV: inherited}):
                self.assertEqual(visuals_line("tui", [], is_first_turn=True, omh_home=home, session_id="sess-b"), "")
            victim = os.path.join(home, "keep.txt")
            with open(victim, "w", encoding="utf-8") as handle:
                handle.write("important")
            link = session_graphics_marker(home, "sess-link", os.getpid())
            try:
                os.symlink(victim, link)
            except OSError as exc:
                self.skipTest(f"symlinks unavailable: {exc}")
            # Reader refuses symlinked marker and writer refuses to truncate target.
            with patch.dict(os.environ, {GRAPHICS_FILE_ENV: link}):
                self.assertEqual(visuals_line("tui", [], is_first_turn=True, omh_home=home, session_id="sess-link"), "")
                self.assertEqual(visuals_line("tui", [], is_first_turn=True), "")
            stub = object.__new__(App)
            stub.environ = {"OMH_HOME": home}
            stub.terminal = type("Term", (), {"kitty_graphics": True})()
            stub.color_depth = TRUECOLOR
            stub.stored_id = "sess-link"
            stub._graphics_announced = False
            stub._graphics_session_marker = ""
            stub.announce_graphics(link)
            with open(victim, encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "important")

    def test_unattended_tui_gets_no_visuals_line_and_relative_drops_unescape(self) -> None:
        from omh.tui.app import unescaped_drop

        self.assertEqual(unescaped_drop("./shot\\ \\(1\\).png"), "./shot (1).png")
        self.assertEqual(unescaped_drop("../shot\\ \\&\\ 2.png"), "../shot & 2.png")
        self.assertEqual(unescaped_drop("C:\\Users\\a\\shot.png"), "C:\\Users\\a\\shot.png")
        with tempfile.NamedTemporaryFile() as marker, patch.dict(
            os.environ, {GRAPHICS_FILE_ENV: marker.name, "HERMES_SINGLE_QUERY_SESSION": "1"}
        ):
            self.assertEqual(visuals_line("tui", [], is_first_turn=True), "")


if __name__ == "__main__":
    unittest.main()
