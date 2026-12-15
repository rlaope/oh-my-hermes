"""Exercise the offline design audit with synthetic comparisons only."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/design_pairs.json"
SCRIPT = ROOT / "tools/check_design_pairs.py"
audit = runpy.run_path(str(SCRIPT))["audit"]


class DesignPairsTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.case = self.data["cases"][0]
        self.pair = self.data["pairs"][0]

    def row(self):
        return audit(self.data)["rows"][0]

    def test_blinded_choices_track_the_artifact_and_keep_ties(self):
        for ab, ba, choice in (
            ("first", "second", "before"),
            ("second", "first", "after"),
            ("tie", "tie", "tie"),
        ):
            self.pair.update(ab=ab, ba=ba)
            self.assertEqual(self.row()["preference"], choice)
            self.assertEqual(self.row()["issues"], [])
            self.assertEqual(self.row()["failures"], {"before": ["date"], "after": []})

    def test_order_bias_and_missing_review_are_distinct(self):
        for ab, ba, issue in (
            ("first", "first", "order_disagreement"),
            ("tie", "second", "order_disagreement"),
            ("second", None, "missing_review"),
        ):
            self.pair.update(ab=ab, ba=ba)
            self.assertEqual(self.row()["issues"], [issue])
            self.assertEqual(self.row()["preference"], "unresolved")

    def test_a_new_control_failure_survives_preference_and_other_missing_checks(self):
        self.case["split"] = "control"
        self.pair["after"]["checks"]["venue"] = False
        self.assertEqual(self.row()["preference"], "after")
        self.assertEqual(self.row()["issues"], ["regression:venue"])
        self.pair["before"]["checks"]["date"] = None
        self.assertEqual(self.row()["issues"], ["unchecked:before:date", "regression:venue"])

    def test_missing_attempts_and_arms_remain_in_the_schedule(self):
        self.case["attempts"] = 3
        self.pair.update(attempt=2, before=None)
        rows = audit(self.data)["rows"]
        self.assertEqual([r["attempt"] for r in rows], [1, 2, 3])
        self.assertEqual([r["issues"] for r in rows], [["missing_pair"], ["missing:before"], ["missing_pair"]])

    def test_detects_leakage_by_family_and_digest_independently(self):
        other = dict(self.case, id="clone", split="tuning")
        self.data["cases"].append(other)
        for row in audit(self.data)["rows"]:
            self.assertIn("leakage:family", row["issues"])
            self.assertIn("leakage:input_sha256", row["issues"])
            self.assertEqual(row["preference"], "unresolved")
        other["family"] = "renamed"
        self.assertEqual(self.row()["issues"], ["leakage:input_sha256"])
        other.update(family=self.case["family"], input_sha256="f" * 64)
        self.assertEqual(self.row()["issues"], ["leakage:family"])

    def test_drift_matched_wrong_inputs_and_unknown_routes_prevent_comparison(self):
        for key in ("model", "toolset", "budget", "target", "seed", "input_sha256"):
            with self.subTest(key=key):
                data = copy.deepcopy(self.data)
                data["pairs"][0]["before"][key] = "d" * 64
                row = audit(data)["rows"][0]
                self.assertIn(f"mismatch:{key}", row["issues"])
                self.assertEqual(row["preference"], "unresolved")
        for side in ("before", "after"):
            self.pair[side].update(input_sha256="f" * 64, model=None)
        self.assertIn("input_drift:before", self.row()["issues"])
        self.assertIn("unknown:after:model", self.row()["issues"])
        self.assertEqual(self.row()["preference"], "unresolved")

    def test_rejects_undeclared_and_duplicate_entries(self):
        for key in ("cases", "pairs"):
            data = copy.deepcopy(self.data)
            data[key].append(data[key][0])
            with self.assertRaises(ValueError):
                audit(data)
        for change in ({"case": "extra"}, {"attempt": 2}, {"attempt": True}, {"ab": "after"}):
            data = copy.deepcopy(self.data)
            data["pairs"][0].update(change)
            with self.assertRaises(ValueError):
                audit(data)

    def test_rejects_extra_fields_and_incomplete_checks(self):
        for change in (
            {"prompt": "raw brief"},
            {"checks": {"venue": True}},
            {"checks": {"date": True, "venue": 1}},
            {"artifact_sha256": "missing"},
            {"toolset": "not an opaque identifier"},
        ):
            data = copy.deepcopy(self.data)
            data["pairs"][0]["after"].update(change)
            with self.assertRaises(ValueError):
                audit(data)

    def test_cli_separates_findings_from_invalid_json(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            for payload, status in (
                (json.dumps(self.data), 0),
                (json.dumps(dict(self.data, pairs=[])), 1),
                ('{"cases":[],"cases":[]}', 2),
            ):
                path.write_text(payload, encoding="utf-8")
                result = subprocess.run(
                    [sys.executable, str(SCRIPT), str(path)],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(result.returncode, status, result.stderr)
                if status == 2:
                    self.assertIn("duplicate JSON field", result.stderr)
                else:
                    self.assertEqual(json.loads(result.stdout)["scope"], "caller_metadata_only")


if __name__ == "__main__":
    unittest.main()
