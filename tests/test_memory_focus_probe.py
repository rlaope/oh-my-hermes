"""Check fresh-session OMH measurements without timing thresholds."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tools.benchmarks.memory_focus import FACTS, _count


class MemoryFocusProbeTests(unittest.TestCase):
    def test_clipped_target_and_unrelated_record_count_separately(self) -> None:
        text = FACTS["room_0"][:-5] + "\n" + FACTS["room_1"]
        result = _count(text, {"room_0", "room_1"}, ("room_0",))
        self.assertEqual(result, {
            "targets": 1, "full_targets": 0, "distractors": 1, "prefetch_chars": len(text),
        })
        self.assertEqual(_count(text, {"room_0", "room_1"}, ())["distractors"], 2)

    def test_disposable_profiles_and_complete_targets_for_each_query_type(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        with TemporaryDirectory() as tmp:
            result = subprocess.run(
                [sys.executable, "tools/benchmarks/memory_focus.py"],
                cwd=repo,
                env={**os.environ, "PYTHONPATH": str(repo), "OMH_HOME": tmp, "HERMES_HOME": tmp},
                capture_output=True, text=True, check=True,
            )
            self.assertEqual(list(Path(tmp).iterdir()), [])
        report = json.loads(result.stdout)
        self.assertEqual(report["records"], 14)
        groups = report["groups"]
        for kind, cases, targets in (("exact", 12, 1), ("disjoint", 2, 1), ("broad", 2, 6), ("neutral", 2, 0)):
            with self.subTest(kind=kind):
                rows = groups[kind]["samples"]
                self.assertEqual(len(rows), cases)
                for row in rows:
                    self.assertEqual((row["targets"], row["full_targets"]), (targets, targets))
                    self.assertEqual(row["distractors"], 0)
                    self.assertEqual(row["prefetch_chars"] > 0, targets > 0)
                    self.assertGreaterEqual(row["wall_ms"], 0)
                    self.assertGreaterEqual(row["cpu_ms"], 0)
                for metric, total in groups[kind]["totals"].items():
                    self.assertEqual(total, sum(row[metric] for row in rows))
