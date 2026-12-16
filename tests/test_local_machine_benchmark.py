"""Exercise the local machine comparison through its maintainer CLI."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

CLI = Path(__file__).resolve().parents[1] / "benchmarks/local-machine/v1/compare.py"


class MachineComparisonTests(unittest.TestCase):
    def cli(self, *args, rows=None, error=False):
        with TemporaryDirectory() as root:
            cmd = [sys.executable, str(CLI), *args]
            if rows is not None:
                path = Path(root) / "rows.jsonl"
                path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
                cmd.append(str(path))
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if error:
            self.assertEqual(proc.returncode, 2, proc.stderr)
            return proc.stderr
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def measured(self, *args):
        data = self.cli(*args)
        self.assertEqual(data["status"], "prepared_not_observed")
        for r in data["schedule"]:
            r.setdefault("task_digest", "0" * 64)
            r.update(env_id="1" * 64, attempt=1, permissions_digest="2" * 64,
                     instructions_digest=("a" if r["arm"] in "AC" else "b") * 64,
                     tools_digest=("c" if r["arm"] in "AB" else "d") * 64,
                     discovery_verified=True, comparable=True, local_confirmed=True,
                     outcome="passed", passed=True, claimed_done=True, cache_state="warm",
                     target="green", regression="green", held_out=True, reloads=0,
                     wall_ms=1000 if r["arm"] == "A" else 800)
        return data["schedule"]

    def test_recorded_screen_matches_the_inventory_and_stays_exploratory(self):
        inventory = json.loads(CLI.with_name("environment.json").read_text(encoding="utf-8"))
        screen = CLI.with_name("screen.jsonl")
        rows = [json.loads(line) for line in screen.read_text(encoding="utf-8").splitlines()]
        for name, field in (("environment", "env_id"), ("permissions", "permissions_digest")):
            encoded = json.dumps(inventory[name], sort_keys=True, separators=(",", ":")).encode()
            self.assertEqual({row[field] for row in rows}, {hashlib.sha256(encoded).hexdigest()})
        result = self.cli(str(screen))
        self.assertEqual((result["observed"], result["decision"]), (6, "hold"))
        self.assertIn("exploratory_only", result["blockers"])
        for arm in ("A", "B"):
            summary = result["by_arm"][arm]
            self.assertEqual(summary["distinct_solved"], ["E-BUGFIX"])
            self.assertEqual(summary["unknown_claims"], 3)
            self.assertIsNone(summary["false_completion"])

    def test_screen_order_and_on_demand_detection(self):
        rows = self.measured("--deferred")
        self.assertEqual("".join(r["arm"] for r in rows), "ABCDBCDACDAB")
        report = self.cli("--deferred", rows=rows)
        self.assertEqual((report["decision"], report["candidate"]), ("confirm", "B"))
        rows[2]["discovery_verified"] = False
        self.assertEqual(self.cli("--deferred", rows=rows)["decision"], "hold")

    def test_failures_stay_in_denominator_and_retries_cannot_replace_first(self):
        rows = self.measured()
        self.assertEqual("".join(r["arm"] for r in rows), "ABBAAB")
        rows.append(dict(rows[1], attempt=2))
        rows[1].update(outcome="timeout", passed=False)
        report = self.cli(rows=rows)
        self.assertEqual(report["decision"], "keep_baseline")
        self.assertEqual(report["retries_excluded"], 1)
        self.assertEqual(report["by_arm"]["B"]["false_completion"], 1)
        self.assertEqual(report["by_arm"]["B"]["attempts"], 3)
        del rows[1]
        self.assertEqual(self.cli(rows=rows)["missing"], [2])

    def test_unmatched_or_unobserved_conditions_never_recommend(self):
        for field, value in (("env_id", "e" * 64), ("cache_state", "cold"), ("comparable", False),
                             ("permissions_digest", "f" * 64), ("local_confirmed", None),
                             ("instructions_digest", "a" * 64), ("tools_digest", "e" * 64)):
            with self.subTest(field=field):
                rows = self.measured()
                rows[1][field] = value
                self.assertEqual(self.cli(rows=rows)["decision"], "hold")
        self.assertEqual(self.cli(rows=[])["decision"], "hold")

    def test_cannot_splice_a_different_configuration_into_the_holdout(self):
        for field in ("instructions_digest", "tools_digest", "permissions_digest"):
            rows = self.measured("--candidate", "B")
            for row in rows[4:]:
                if row["arm"] == "B" or field != "instructions_digest":
                    row[field] = "e" * 64
            report = self.cli("--candidate", "B", rows=rows)
            self.assertIn("changed_arm_configuration", report["blockers"])
        rows = self.measured()
        rows[0]["claimed_done"] = None
        report = self.cli(rows=rows)
        self.assertEqual(report["by_arm"]["A"]["unknown_claims"], 1)
        self.assertEqual(report["decision"], "hold")

    def test_holdout_needs_both_judges_actual_improvement_and_no_reload(self):
        args = ("--candidate", "B")
        rows = self.measured(*args)
        report = self.cli(*args, rows=rows)
        self.assertEqual(report["holdout_pairs"], 6)
        self.assertEqual(report["decision"], "eligible_for_environment_review")
        rows[1]["reloads"] = 1
        self.assertEqual(self.cli(*args, rows=rows)["decision"], "hold")
        rows[1]["reloads"] = 0
        rows[5]["held_out"] = False
        self.assertEqual(self.cli(*args, rows=rows)["decision"], "hold")
        rows[5]["held_out"] = True
        rows[5]["target"] = "red"
        self.assertIn("independent", self.cli(*args, rows=rows, error=True))

    def test_counts_distinct_gains_and_does_not_measure_failures_as_fast(self):
        args = ("--candidate", "C")
        rows = self.measured(*args)
        for row in rows:
            row["wall_ms"] = 1000
        for i in (4, 7):
            rows[i].update(outcome="crash", passed=False, claimed_done=False)
        report = self.cli(*args, rows=rows)
        self.assertEqual(report["decision"], "hold")
        self.assertEqual(report["timed_pairs"], 4)
        self.assertEqual(report["new_tasks"], ["PR-859"])
        rows[8].update(outcome="oom", passed=False, claimed_done=False)
        self.assertEqual(self.cli(*args, rows=rows)["decision"], "eligible_for_environment_review")
        rows[13].update(outcome="timeout", passed=False)
        self.assertIn("lost_pass", self.cli(*args, rows=rows)["blockers"])

    def test_refuses_duplicate_mixed_or_invalid_attempts(self):
        rows = self.measured()
        self.assertIn("duplicate", self.cli(rows=rows + rows[:1], error=True))
        for key, value in (("seed", 1), ("passed", "yes"), ("wall_ms", -1),
                           ("wall_ms", float("nan")), ("wall_ms", 999999)):
            self.cli(rows=[dict(rows[0], **{key: value})], error=True)
