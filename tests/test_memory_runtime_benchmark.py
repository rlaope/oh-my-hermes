"""Exercise both offline probes without a timing threshold or the caller's store."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


class MemoryRuntimeProbeTests(unittest.TestCase):
    def test_timed_calls_use_disposable_homes_and_recover_the_target(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        for mode in ("status", "prefetch"):
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                result = subprocess.run(
                    [sys.executable, "tools/benchmarks/memory_runtime.py", mode, "--records", "11", "--repeats", "2"],
                    cwd=repo,
                    env={**os.environ, "PYTHONPATH": str(repo), "OMH_HOME": tmp, "HERMES_HOME": tmp},
                    capture_output=True, text=True, check=True,
                )
                report = json.loads(result.stdout)
                self.assertEqual(list(Path(tmp).iterdir()), [])
                self.assertEqual(report["records"], 11)
                self.assertEqual(report["mode"], mode)
                self.assertEqual(set(report["python_peak_bytes"]), set(report["first_pass"]))
                for rows in report["warm"].values():
                    self.assertEqual(len(rows), 2)
                    for row in rows:
                        self.assertGreaterEqual(row["wall_ms"], 0)
                        self.assertGreaterEqual(row["cpu_ms"], 0)
                first = report["first_pass"]["status" if mode == "status" else "specific"]
                self.assertNotEqual(first["sha256"], hashlib.sha256(b"").hexdigest())

    def test_no_trace_keeps_all_queries_and_reports_missing_allocation_measurement(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [sys.executable, "tools/benchmarks/memory_runtime.py", "prefetch",
             "--records", "11", "--repeats", "1", "--no-trace"],
            cwd=repo, env={**os.environ, "PYTHONPATH": str(repo)},
            capture_output=True, text=True, check=True,
        )
        report = json.loads(result.stdout)
        self.assertIsNone(report["python_peak_bytes"])
        self.assertEqual(set(report["first_pass"]), {"specific", "miss", "multilingual", "broad", "tag"})
        self.assertEqual(set(report["warm"]), set(report["first_pass"]))
        self.assertTrue(all(len(group) == 1 for group in report["warm"].values()))
