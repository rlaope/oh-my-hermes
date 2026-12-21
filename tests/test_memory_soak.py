"""A short real-provider run for the offline soak driver."""
from __future__ import annotations

import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


_REPO = Path(__file__).resolve().parents[1]
_SCRIPT = _REPO / "tools" / "benchmarks" / "memory_soak.py"


class MemorySoakTests(unittest.TestCase):
    def test_short_run_keeps_profiles_isolated_and_reports_observed_work(self) -> None:
        with TemporaryDirectory() as tmp:
            result = subprocess.run(
                [sys.executable, str(_SCRIPT), "--records", "12", "--duration-seconds", "2", "--interval-seconds", "0.2"],
                cwd=_REPO,
                env={**os.environ, "PYTHONPATH": str(_REPO), "OMH_HOME": tmp, "HERMES_HOME": tmp},
                capture_output=True, text=True, check=True,
            )
            self.assertEqual(list(Path(tmp).iterdir()), [])
        start, *samples, end = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual((start["event"], start["records"], start["turns"]), ("start", 12, 0))
        self.assertTrue(samples)
        for i, row in enumerate(samples, 1):
            self.assertEqual((row["event"], row["batches"], row["turns"]), ("sample", i, 1 + 4 * i))
            self.assertEqual(row["errors"], [])
            self.assertGreaterEqual(row["python_peak_bytes"], row["python_current_bytes"])
            self.assertGreater(row["active_turns_per_second"], 0)
            self.assertGreaterEqual(row["idle_cpu_seconds"], 0)
            self.assertIn("start_gap_seconds", row)
            self.assertIn("peak_rss_bytes", row)
        self.assertEqual((end["event"], end["passed"], end["error_count"]), ("end", True, 0))
        self.assertEqual(end["batches"], len(samples))
        self.assertGreaterEqual(end["elapsed_seconds"], 2)
        self.assertGreaterEqual(end["elapsed_seconds"], end["active_seconds"] + end["idle_seconds"])
        self.assertNotIn("Quartzservice", result.stdout)
        self.assertNotIn("Rhodiumscope", result.stdout)

    def test_failed_recall_repeated_and_hidden_records_are_not_success(self) -> None:
        errors = runpy.run_path(str(_SCRIPT))["_errors"]
        receipt = {"state": "returned_to_host"}
        self.assertIn("target_missing", errors("", receipt, expect_target=True))
        self.assertIn("held_target_repeated", errors("Quartzservice", receipt, expect_target=False))
        self.assertIn("foreign_scope_exposed", errors("", {**receipt, "record": "soak_private"}, expect_target=False))
        self.assertIn("foreign_scope_exposed", errors("Rhodiumscope", receipt, expect_target=False))
        self.assertIn("missing_receipt", errors("", None, expect_target=False))
        self.assertIn("store_failure", errors("", {**receipt, "write_failures_count": 1}, expect_target=False))

    def test_invalid_measurement_windows_are_refused_before_starting(self) -> None:
        for option, value in (("--duration-seconds", "nan"), ("--interval-seconds", "inf"),
                              ("--duration-seconds", "-1"), ("--interval-seconds", "0"), ("--records", "1")):
            with self.subTest(option=option, value=value):
                result = subprocess.run(
                    [sys.executable, str(_SCRIPT), option, value], cwd=_REPO, capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
