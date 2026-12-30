"""Cadence arithmetic for supplied timing only. No renderer or player required."""

from __future__ import annotations

import unittest

from _assertions import assert_contains, assert_fields
from _cli_harness import assert_cli_clean, assert_cli_clean_json, cli_entry, run_cli
from omh.catalogs.design_cadence import prepare_design_cadence


class DesignCadenceTests(unittest.TestCase):
    def test_a_fast_average_and_p95_can_hide_a_stall(self):
        # Nineteen fast returns obscure a single three-period stall at 120 Hz.
        args = ["design", "cadence", "--source", "callback", "--fps", "120",
                "--intervals-ms", *(["7"] * 10), "25", *(["7"] * 9)]
        result = assert_cli_clean_json(self, run_cli([*args, "--json"], output_json=False))
        assert_fields(self, result, schema_version="design_cadence/v1", status="prepared_not_observed",
                      source="callback", interval_count=20, elapsed_ms=158, p95_ms=7, worst_ms=25,
                      worst_start_ms=70, worst_interval_1based=11, long_interval_count=1,
                      estimated_missed_opportunities=2)
        self.assertLess(result["mean_ms"], result["target_period_ms"])
        self.assertAlmostEqual(result["target_period_ms"], 1000 / 120)
        summary = assert_cli_clean(self, run_cli(args, output_json=False))
        assert_contains(self, summary, "Worst interval #11 at 70 ms", "estimated missed opportunities 2",
                        result["status"], result["evidence_boundary"], "Callback spacing")

    def test_the_target_depends_on_the_task_not_a_universal_refresh_rate(self):
        for target, missed in [("30", 0), ("60", 0), ("120", 1), ("240", 3)]:
            with self.subTest(target=target):
                result = prepare_design_cadence("presentation", target, ("16.667",))
                assert_fields(self, result, estimated_missed_opportunities=missed,
                              worst_interval_1based=1, worst_start_ms=0, p95_ms=16.667)
                self.assertIn("Presentation timing", result["evidence_boundary"])

    def test_fractional_video_target_and_exact_ties(self):
        result = prepare_design_cadence("encoded", "60000/1001", ("25.024999999999999999", "25.025", "25.025"))
        assert_fields(self, result, target_fps_ratio="60000/1001", long_interval_count=2,
                      estimated_missed_opportunities=2, worst_interval_1based=2)
        self.assertAlmostEqual(result["target_fps"], 60000 / 1001)
        self.assertIn("Encoded timestamps", result["evidence_boundary"])
        self.assertIn("ties up", result["method"])

    def test_variable_timing_has_no_fixed_slot_estimate(self):
        args = ["design", "cadence", "--source", "presentation", "--fps", "59.94",
                "--intervals-ms", "8", "100", "--intervals-ms", "16", "--variable-refresh"]
        result = assert_cli_clean_json(self, run_cli(args))
        assert_fields(self, result, target_fps=59.94, variable_refresh=True, interval_count=3,
                      worst_ms=100, long_interval_count=None, estimated_missed_opportunities=None)
        summary = assert_cli_clean(self, run_cli(args, output_json=False))
        self.assertIn("Fixed-slot estimates are unavailable", summary)
        self.assertNotIn("estimated missed opportunities", summary)

    def test_invalid_samples_or_targets_give_no_partial_statistics(self):
        for fps, sample in (("0", "8"), ("1/0", "8"), ("1000001", "8"), ("1e999999999", "8"),
                            ("60", "0"), ("60", "NaN"), ("60", "inf"), ("60", "-1"),
                            ("60", "86400001"), ("60", "1e-999999999"), ("60", "1/2")):
            with self.subTest(fps=fps, sample=sample):
                status, out, err = run_cli(["design", "cadence", "--source", "callback", "--fps", fps,
                                            "--intervals-ms", "8", sample], output_json=False)
                self.assertNotEqual(status, 0)
                self.assertEqual(out, "")
                self.assertIn("--fps" if sample == "8" else "--intervals-ms sample 2", err)

    def test_empty_or_unscoped_trace_is_unmeasured(self):
        args = ["design", "cadence", "--fps", "120"]
        for flags in (["--intervals-ms", "8"], ["--source", "callback", "--intervals-ms"]):
            self.assertNotEqual(cli_entry([*args, *flags]).returncode, 0)
        for source, intervals in (("callback", ()), ("callback", ("8",) * 10001), ("mixed", ("8",))):
            with self.assertRaises(ValueError):
                prepare_design_cadence(source, "120", intervals)
