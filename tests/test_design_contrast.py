"""Contrast arithmetic, evidence boundary and operator output."""

from __future__ import annotations

import json
import unittest

from _cli_harness import run_cli
from omh.catalogs.design_contrast import prepare_design_contrast


class DesignContrastTests(unittest.TestCase):
    def test_repeated_backgrounds_keep_order_and_report_the_lowest_ratio(self):
        args = ["design", "contrast", "--ink", "#143250cc",
                "--against", "#faf5eb", "--against", "#96A5B4", "--against", "#FAF5EB"]
        status, stdout, stderr = run_cli([*args, "--json"], output_json=False)
        self.assertEqual((status, stderr), (0, ""))
        result = json.loads(stdout)
        self.assertEqual(result["schema_version"], "design_contrast/v1")
        self.assertEqual(result["status"], "prepared_not_observed")
        self.assertEqual(result["ink"], "#143250CC")
        self.assertEqual(result["role"], "text")
        self.assertEqual(result["threshold"], 4.5)
        first, second, last = result["samples"]
        self.assertEqual(first, last)
        self.assertEqual(first["against"], "#FAF5EB")
        self.assertEqual(first["composite_rgb"], [66, 89, 111])
        self.assertAlmostEqual(first["ratio"], 6.686661163409259)
        self.assertTrue(first["meets_threshold"])
        self.assertEqual(second["composite_rgb"], [46, 73, 100])
        self.assertAlmostEqual(second["ratio"], 3.700468342456581)
        self.assertFalse(second["meets_threshold"])
        self.assertEqual(result["worst"], second)
        status, summary, stderr = run_cli(args, output_json=False)
        self.assertEqual((status, stderr), (0, ""))
        self.assertIn("6.686661:1  meets threshold", summary)
        self.assertIn("3.700468:1  below threshold", summary)
        self.assertIn("Lowest contrast on #96A5B4", summary)
        self.assertIn(result["status"], summary)
        self.assertIn("WCAG conformance remains unverified", summary)

    def test_no_rounding_of_composite_channels_or_ratio_before_comparison(self):
        # Quantizing the mixed channel to 118 would yield 4.5037:1.
        sample = prepare_design_contrast("#01010189", ("#FEFEFE",))["worst"]
        self.assertAlmostEqual(sample["composite_rgb"][0], 118.07450980392157)
        self.assertAlmostEqual(sample["ratio"], 4.498955735879619)
        self.assertEqual(round(sample["ratio"], 2), 4.5)
        self.assertFalse(sample["meets_threshold"])

    def test_role_changes_the_threshold_only(self):
        for role in ("text", "large-text", "non-text"):
            with self.subTest(role=role):
                status, stdout, _ = run_cli(["design", "contrast", "--ink", "#14325099",
                                             "--against", "#FAF5EB", "--role", role])
                self.assertEqual(status, 0)
                result = json.loads(stdout)
                self.assertEqual(result["threshold"], 4.5 if role == "text" else 3)
                self.assertEqual(result["worst"]["composite_rgb"], [112, 128, 142])
                self.assertAlmostEqual(result["worst"]["ratio"], 3.740000874631741)
                self.assertEqual(result["worst"]["meets_threshold"], role != "text")

    def test_extremes_and_fully_transparent_ink(self):
        for ink, bg, expected in (("#000000", "#FFFFFF", 21), ("#FFFFFFFF", "#000000", 21),
                                  ("#14325000", "#00000A", 1)):
            with self.subTest(ink=ink):
                self.assertEqual(prepare_design_contrast(ink, (bg,))["worst"]["ratio"], expected)

    def test_malformed_input_never_yields_a_partial_report(self):
        for ink, bg in (("#fff", "#FFFFFF"), ("ffffff", "#FFFFFF"), ("#123456GG", "#123456"),
                        ("#123456", "#FFFFFF00"), ("#123456", "#123456\n"), ("#123456", "white")):
            with self.subTest(ink=ink, bg=bg):
                status, stdout, stderr = run_cli(["design", "contrast", "--ink", ink,
                                                 "--against", "#000000", "--against", bg], output_json=False)
                self.assertNotEqual(status, 0)
                self.assertEqual(stdout, "")
                self.assertIn("#RRGGBB", stderr)
        with self.assertRaises(ValueError):
            prepare_design_contrast("#123456", ())
        with self.assertRaises(ValueError):
            prepare_design_contrast("#123456", ("#000000",), "badge")
