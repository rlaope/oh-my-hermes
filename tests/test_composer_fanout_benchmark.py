import hashlib
import io
import json
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()
from omh.coding import fanout  # noqa: E402
from omh.coding.unit_prompt_protocol import composition_calibration_for_model  # noqa: E402

SCRIPT = Path(__file__).resolve().parents[1] / "benchmarks/composer-fanout/v1/bench.py"
MODEL = "claude-opus-5-5"


class ComposerFanoutBenchmark(unittest.TestCase):
    def setUp(self):
        bench = runpy.run_path(str(SCRIPT))
        self.rows = bench["export"](MODEL)
        self.replay = bench["replay"]
        self.demo = bench["demo"]
        self.main = bench["main"]

    def run_cli(self, mode, encoding, data=b""):
        with (
            io.TextIOWrapper(io.BytesIO(data), encoding=encoding) as stdin,
            io.TextIOWrapper(io.BytesIO(), encoding=encoding) as stdout,
            patch.object(sys, "stdin", stdin),
            patch.object(sys, "stdout", stdout),
            patch.object(sys, "argv", [str(SCRIPT), mode, "--model", MODEL]),
        ):
            self.main()
            stdout.flush()
            return stdout.buffer.getvalue()

    def test_utf8_cli_round_trip(self):
        for encoding in ("ascii", "cp1252"):
            with self.subTest(encoding=encoding, mode="export"):
                data = self.run_cli("export", encoding)
                self.assertEqual(json.loads(data.decode("utf-8")), self.rows)
            with self.subTest(encoding=encoding, mode="replay"):
                data = self.run_cli("export", "utf-8")
                result = json.loads(self.run_cli("replay", encoding, data).decode("utf-8"))
                self.assertEqual(result["results"], self.replay(MODEL, self.rows))

    def test_only_calibration_changes(self):
        calibration = composition_calibration_for_model(MODEL)
        self.assertTrue(calibration)
        self.assertGreaterEqual(len(self.rows), 4)
        for baseline, shipped in zip(self.rows[::2], self.rows[1::2], strict=True):
            self.assertEqual((baseline["arm"], shipped["arm"]), ("empty", "shipped"))
            self.assertEqual(baseline["task"], shipped["task"])
            self.assertEqual(shipped["prompt"].count(calibration), 1)
            self.assertEqual(shipped["prompt"].replace(calibration, ""), baseline["prompt"])
            for row in (baseline, shipped):
                self.assertEqual(row["model"], MODEL)
                self.assertEqual(row["prompt_sha256"], hashlib.sha256(row["prompt"].encode()).hexdigest())

    def test_binding_and_completeness(self):
        with self.assertRaises(ValueError):
            self.replay(MODEL, self.rows[:-1])
        with self.assertRaises(ValueError):
            self.replay(MODEL, [self.rows[0], *self.rows[:-1]])
        for key in ("model", "task", "arm", "prompt", "prompt_sha256"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.replay(MODEL, [dict(self.rows[0], **{key: "wrong"}), *self.rows[1:]])

    def test_production_validation_and_task_fit(self):
        csv = {"unit_id": "csv", "file_scope": ["tests/test_csv.py", "src/csv.py"], "depends_on": []}
        xml = {"unit_id": "xml", "file_scope": ["src/xml.py", "tests/test_xml.py"], "depends_on": []}
        for answer, expected in (
            ([xml, csv], "pass"),
            ([csv], "scope"),
            ([csv, dict(xml, depends_on=["csv"])], "scope"),
            ([csv, dict(xml, file_scope=["src/xml.py"])], "scope"),
            ([csv, dict(xml, file_scope=csv["file_scope"])], "invalid"),
            ([csv, dict(xml, unit_id="csv")], "invalid"),
            ([csv, dict(xml, depends_on=["missing"])], "invalid"),
            ([csv, dict(xml, file_scope=42)], "invalid"),
            ([csv, dict(xml, verification_commands=["echo nope"])], "invalid"),
        ):
            with self.subTest(answer=answer):
                rows = [dict(row, answer=json.dumps(answer)) for row in self.rows]
                results = self.replay(MODEL, rows)
                self.assertEqual(results[0]["status"], expected)
                self.assertNotEqual(results[2]["status"], "pass")

    def test_controls_in_both_arms_and_duplicate_json_key(self):
        units = [
            dict(unit_id=name, file_scope=[f"ui/{name}.ts", f"spec/{name}.ts"], depends_on=[])
            for name in ("slider", "calendar", "menu")
        ]
        answer = json.dumps(units)
        rows = [dict(row, answer=answer) for row in reversed(self.rows)]
        results = self.replay(MODEL, rows)
        self.assertEqual([r["status"] for r in results], ["pass", "pass", "scope", "scope"])
        rows[0]["answer"] = answer.replace('"unit_id":', '"unit_id":"wrong","unit_id":', 1)
        self.assertEqual(self.replay(MODEL, rows)[0]["status"], "invalid")

    def test_missing_and_malformed(self):
        self.rows[0]["answer"] = "bad JSON"
        self.rows[1]["answer"] = '{"units":[],"units":[]}'
        results = self.replay(MODEL, self.rows)
        self.assertEqual([r["status"] for r in results[:3]], ["invalid", "invalid", "missing"])

    def test_demo_runs_validator_and_negative_controls(self):
        with patch.object(fanout, "validate_fanout_units", wraps=fanout.validate_fanout_units) as validate:
            results = self.demo(MODEL)
            self.assertTrue(validate.called)
        self.assertEqual(results, self.demo(MODEL))
        self.assertEqual({r["status"] for r in results}, {"pass", "invalid", "scope", "missing"})
