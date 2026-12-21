"""Avoid redundant work during the first scan of a large memory store."""
from __future__ import annotations

import unicodedata
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()
from omh.plugin_bundle.omh import _governance_safety as safety


class GovernanceScanCostTests(unittest.TestCase):
    def test_ascii_folding_preserves_the_unicode_result(self) -> None:
        for text in ("".join(map(chr, range(128))), "L’Équipe", "Cafe\u0301", "자료실", "ＦＡＱ"):
            decomposed = unicodedata.normalize("NFKD", text.replace("\u2019", "'"))
            expected = "".join(c for c in decomposed if not unicodedata.combining(c)).lower()
            with self.subTest(text=text), patch.object(unicodedata, "normalize", wraps=unicodedata.normalize) as fold:
                self.assertEqual(safety._folded_text(text), expected)
                self.assertEqual(fold.call_count, 0 if text.isascii() else 1)

    def test_short_fields_and_short_matches_need_no_name_coverage(self) -> None:
        with patch.object(safety, "_generated_name_coverage", wraps=safety._generated_name_coverage) as coverage:
            for text in ("reviewed_fields", "The garden labels belong in the blue cabinet near the window."):
                self.assertFalse(safety._has_separator_split_opaque_value(text))
            coverage.assert_not_called()

    def test_minimum_window_and_later_matches_still_reach_review(self) -> None:
        full = "abcdefghijklmnop-qrstuvwxyzabcdef"
        self.assertEqual(len(full), 33)
        self.assertFalse(safety._has_separator_split_opaque_value(full[:-1]))
        for text in (full, f"Garden labels, {full}"):
            with self.subTest(text=text):
                self.assertTrue(safety._has_separator_split_opaque_value(text))
                self.assertEqual(safety.classify_memory_admission(text)["status"], "needs_review")

    def test_two_windows_share_the_empty_coverage_result(self) -> None:
        text = "pinetreesgardens-cherryblossomtea, blueprintgarden-appleblossomrains"
        with patch.object(safety, "_generated_name_coverage", wraps=safety._generated_name_coverage) as coverage:
            self.assertFalse(safety._has_separator_split_opaque_value(text))
            coverage.assert_called_once_with(text)
