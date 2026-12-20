"""Workflow gradients share the DAG contrast and terminal colour rules."""
from __future__ import annotations

from dataclasses import replace
import unittest

from _local_package import load_local_package

load_local_package()

from omh.skin_pack import SKIN_THEMES, default_theme, hex_to_rgb  # noqa: E402
from omh.tui.style import COLOR_16, COLOR_256, NO_COLOR, Style  # noqa: E402
from omh.tui.theme import (  # noqa: E402
    AURA_GLINT_MIN_CONTRAST, AURA_STEPS, DEFAULT_THEME, TEXT_CONTRAST,
    aura_moves, build_theme, contrast_ratio, readable_on, workflow_aura, without_colour,
)


class WorkflowColourTests(unittest.TestCase):
    def test_workflows_keep_distinct_precomputed_hues_on_light_and_dark(self) -> None:
        for bg in ("#0B0E17", "#FFFFFF"):
            theme = build_theme(default_theme(), bg)
            self.assertEqual(workflow_aura(theme, "dag"), (theme.aura, theme.aura_glint))
            self.assertEqual(aura_moves(theme), aura_moves(theme, "dag"))
            for kind in ("agents", "persistent"):
                with self.subTest(bg=bg, kind=kind):
                    base, glint = workflow_aura(theme, kind)
                    self.assertIs(base, workflow_aura(theme, kind)[0])
                    self.assertIs(glint, workflow_aura(theme, kind)[1])
                    self.assertEqual(len(set(base)), AURA_STEPS)
                    self.assertEqual(len(glint), AURA_STEPS)
                    self.assertTrue(aura_moves(theme, kind))
                    for style in base:
                        red, green, blue = hex_to_rgb(style.fg)
                        if kind == "agents":
                            self.assertGreater(blue, max(red, green))
                        else:
                            self.assertGreater(green, max(red, blue))
        self.assertEqual(workflow_aura(DEFAULT_THEME, ""), ((), ()))
        self.assertFalse(aura_moves(DEFAULT_THEME, "unknown"))

    def test_every_moving_gradient_reads_and_the_highlight_remains_visible(self) -> None:
        surfaces = ("#0B0E17", "#333333", "#6E6E6E", "#707070", "#767676", "#787878", "#B8B8B8", "#F6F8FA")
        for skin in SKIN_THEMES:
            for surface in surfaces:
                theme = build_theme(skin, surface)
                for kind in ("agents", "persistent", "dag"):
                    with self.subTest(surface=surface, skin=skin.short_name, kind=kind):
                        base, glint = workflow_aura(theme, kind)
                        if not aura_moves(theme, kind):
                            self.assertEqual(base, (Style(bold=True),))
                            self.assertEqual(glint, base)
                            continue
                        for word, shine in zip(base, glint, strict=True):
                            self.assertTrue(word.bold and shine.bold)
                            self.assertGreaterEqual(contrast_ratio(word.fg, surface), TEXT_CONTRAST)
                            self.assertGreaterEqual(contrast_ratio(shine.fg, surface), TEXT_CONTRAST)
                            self.assertGreaterEqual(contrast_ratio(word.fg, shine.fg), AURA_GLINT_MIN_CONTRAST)

    def test_rechecking_the_terminal_background_can_disable_a_glint(self) -> None:
        skin = default_theme()
        for bg, own in (("#090E1F", "#747474"), ("#FFF8F9", "#808080")):
            theme = build_theme(skin, bg)
            lifted = readable_on(theme, skin, bg, own)
            for kind in ("agents", "persistent", "dag"):
                self.assertTrue(aura_moves(theme, kind))
                self.assertFalse(aura_moves(lifted, kind))
                self.assertEqual(workflow_aura(lifted, kind), ((Style(bold=True),),) * 2)

    def test_terminal_fallbacks_preserve_emphasis_without_truecolour_escapes(self) -> None:
        plain = without_colour(DEFAULT_THEME)
        for kind in ("dag", "agents", "persistent"):
            self.assertFalse(aura_moves(plain, kind))
            for steps in workflow_aura(plain, kind):
                for style in steps:
                    self.assertEqual(style.depth, NO_COLOR)
                    self.assertEqual(style.sgr(), "\x1b[1m")
                    for depth in (COLOR_16, COLOR_256):
                        sgr = replace(style, depth=depth).sgr()
                        self.assertNotIn("38;2;", sgr)
                        self.assertEqual("38;5;" in sgr, depth == COLOR_256)
