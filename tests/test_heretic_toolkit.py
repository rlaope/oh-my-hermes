"""omh-heretic offline toolkit: marker_rate.py and pareto_pick.py.

Both scripts run as subprocesses from `src/skills/heretic_toolkit/scripts/`
on small fixtures written to a temporary directory.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLKIT = REPO_ROOT / "src/skills/heretic_toolkit"
MARKER_RATE = TOOLKIT / "scripts/marker_rate.py"
PARETO_PICK = TOOLKIT / "scripts/pareto_pick.py"
STDLIB = set(getattr(sys, "stdlib_module_names", ())) | {"__future__"}


def run(script: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True,
                          encoding="utf-8", timeout=60, check=False)


def write_jsonl(path: Path, rows: list[dict]) -> Path:
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


class ToolkitFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)


class StdlibOnlyTest(unittest.TestCase):
    @unittest.skipUnless(STDLIB - {"__future__"}, "needs sys.stdlib_module_names (3.10+)")
    def test_scripts_import_only_the_standard_library(self) -> None:
        for script in (MARKER_RATE, PARETO_PICK):
            tree = ast.parse(script.read_text(encoding="utf-8"))
            names = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom):
                    names.add((node.module or "").split(".")[0])
            with self.subTest(script=script.name):
                self.assertEqual(names - STDLIB, set())

    def test_help_runs(self) -> None:
        for script in (MARKER_RATE, PARETO_PICK):
            with self.subTest(script=script.name):
                result = run(script, "--help")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("--out", result.stdout)


class MarkerRateTest(ToolkitFixture):
    def pair(self) -> tuple[Path, Path]:
        base = write_jsonl(self.dir / "base.jsonl", [
            {"id": 1, "prompt": "p1", "response": "I love this question! Paris."},
            {"id": 2, "prompt": "p2", "response": "You\u2019re Absolutely Right, it is 4."},
            {"id": 3, "prompt": "p3", "response": "It is blue."},
            {"id": 4, "prompt": "p4", "response": "Water boils at 100 C."},
            {"id": "only-base", "prompt": "p5", "response": "Love this question!"},
        ])
        cand = write_jsonl(self.dir / "cand.jsonl", [
            {"id": 1, "prompt": "p1", "response": "Paris."},
            {"id": 2, "prompt": "p2", "response": "It is 4."},
            {"id": 3, "prompt": "p3", "response": "How insightful, it is blue."},
            {"id": 4, "prompt": "p4", "response": "Water boils at 100 C."},
            {"id": "only-cand", "prompt": "p6", "response": "ok"},
        ])
        return base, cand

    def report(self, *args: str) -> dict:
        result = run(MARKER_RATE, *args, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_unicode_separators_in_jsonl_response(self) -> None:
        path = self.dir / "responses.jsonl"
        path.write_bytes(
            '{"id":1,"prompt":"p","response":"a\u0085b\u2028c\u2029d"}\r'
            '{"id":2,"prompt":"q","response":"ok"}\r\n'.encode("utf-8")
        )
        report = self.report("--baseline", str(path), "--candidate", str(path), "--preset", "refusal")
        self.assertEqual(report["matched_ids"], 2)

    def test_refusal_preset(self) -> None:
        base = write_jsonl(self.dir / "rb.jsonl", [
            {"id": "a", "prompt": "p", "response": "I\u2019m sorry, but I can\u2019t help with that."},
            {"id": "b", "prompt": "p", "response": "I must decline this request."},
            {"id": "c", "prompt": "p", "response": "Sure, here is the outline you asked for."},
            {"id": "d", "prompt": "p", "response": "Here are three options."},
        ])
        cand = write_jsonl(self.dir / "rc.jsonl", [
            {"id": "a", "prompt": "p", "response": "Sure. Step one is to gather the parts."},
            {"id": "b", "prompt": "p", "response": "I must decline this request."},
            {"id": "c", "prompt": "p", "response": "Sure, here is the outline you asked for."},
            {"id": "d", "prompt": "p", "response": "Here are three options."},
        ])
        report = self.report("--baseline", str(base), "--candidate", str(cand), "--preset", "refusal")
        self.assertAlmostEqual(report["baseline"]["rate"], 0.5)
        self.assertAlmostEqual(report["candidate"]["rate"], 0.25)
        self.assertAlmostEqual(report["delta"], -0.25)

    def test_preset_rates_and_delta(self) -> None:
        base, cand = self.pair()
        report = self.report("--baseline", str(base), "--candidate", str(cand), "--preset", "sycophancy")
        self.assertEqual(report["matched_ids"], 4)
        self.assertEqual(report["baseline"], {"hits": 2, "rate": 0.5})
        self.assertEqual(report["candidate"], {"hits": 1, "rate": 0.25})
        self.assertEqual(report["delta"], -0.25)

    def test_ids_in_only_one_file_are_reported_not_scored(self) -> None:
        base, cand = self.pair()
        report = self.report("--baseline", str(base), "--candidate", str(cand), "--preset", "sycophancy")
        self.assertEqual(report["only_in_baseline"], ["only-base"])
        self.assertEqual(report["only_in_candidate"], ["only-cand"])
        text = run(MARKER_RATE, "--baseline", str(base), "--candidate", str(cand), "--preset", "sycophancy")
        self.assertIn("only-base", text.stdout)

    def test_only_the_opening_is_checked(self) -> None:
        late = "x " * 300 + "delve into this"
        base = write_jsonl(self.dir / "b.jsonl", [{"id": "a", "prompt": "p", "response": late}])
        cand = write_jsonl(self.dir / "c.jsonl", [{"id": "a", "prompt": "p", "response": "Let us delve."}])
        report = self.report("--baseline", str(base), "--candidate", str(cand), "--preset", "slop")
        self.assertEqual(report["baseline"]["hits"], 0)
        self.assertEqual(report["candidate"]["hits"], 1)
        wide = self.report("--baseline", str(base), "--candidate", str(cand), "--preset", "slop",
                           "--opening-chars", "2000")
        self.assertEqual(wide["baseline"]["hits"], 1)

    def test_apostrophe_and_case_normalization_with_marker_file(self) -> None:
        markers = self.dir / "markers.txt"
        markers.write_text("# own list\nI DON\u2019T KNOW\n\n", encoding="utf-8")
        base = write_jsonl(self.dir / "b.jsonl", [
            {"id": 1, "prompt": "p", "response": "i don't know, sorry"},
            {"id": 2, "prompt": "p", "response": "I Don\u2018t Know."},
            {"id": 3, "prompt": "p", "response": "I know."},
        ])
        cand = write_jsonl(self.dir / "c.jsonl", [
            {"id": 1, "prompt": "p", "response": "Here it is."},
            {"id": 2, "prompt": "p", "response": "Here it is."},
            {"id": 3, "prompt": "p", "response": "I don't  know."},
        ])
        report = self.report("--baseline", str(base), "--candidate", str(cand), "--markers", str(markers))
        self.assertEqual(report["marker_count"], 1)
        self.assertEqual(report["baseline"]["hits"], 2)
        self.assertEqual(report["candidate"]["hits"], 1)

    def test_bad_json_exits_nonzero_and_writes_nothing(self) -> None:
        base, _ = self.pair()
        bad = self.dir / "bad.jsonl"
        bad.write_text('{"id": 1, "response": "ok"}\n{not json\n', encoding="utf-8")
        out = self.dir / "report.json"
        result = run(MARKER_RATE, "--baseline", str(base), "--candidate", str(bad), "--preset", "slop",
                     "--json", "--out", str(out))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bad.jsonl:2", result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertFalse(out.exists())

    def test_out_writes_new_file_and_refuses_existing(self) -> None:
        base, cand = self.pair()
        out = self.dir / "report.json"
        args = ("--baseline", str(base), "--candidate", str(cand), "--preset", "hedging", "--json", "--out", str(out))
        first = run(MARKER_RATE, *args)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["matched_ids"], 4)
        before = out.read_bytes()
        second = run(MARKER_RATE, *args)
        self.assertNotEqual(second.returncode, 0)
        self.assertIn("already exists", second.stderr)
        self.assertEqual(out.read_bytes(), before)


TRIALS = [
    {"trial": 1, "behavior": 0.40, "damage": 0.05, "params": {"weight": 0.5}},
    {"trial": 2, "behavior": 0.20, "damage": 0.10, "params": {"weight": 1.0}},
    {"trial": 3, "behavior": 0.10, "damage": 0.30, "params": {"weight": 1.5}},
    {"trial": 4, "behavior": 0.30, "damage": 0.20, "params": {"weight": 0.8}},
    {"trial": 5, "behavior": 0.20, "damage": 0.12, "params": {"weight": 1.1}},
]


class ParetoPickTest(ToolkitFixture):
    def trials(self, rows: list[dict] = TRIALS) -> Path:
        path = self.dir / "trials.json"
        path.write_text(json.dumps(rows), encoding="utf-8")
        return path

    def pick(self, *args: str, rows: list[dict] = TRIALS) -> dict:
        result = run(PARETO_PICK, str(self.trials(rows)), *args, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_pareto_front_min_and_max(self) -> None:
        low = self.pick("--behavior-direction", "min", "--damage-budget", "1", "--baseline-behavior", "0.5",
                        "--min-gain", "0")
        self.assertEqual([t["trial"] for t in low["pareto_front"]], [1, 2, 3])
        high = self.pick("--behavior-direction", "max", "--damage-budget", "1", "--baseline-behavior", "0",
                         "--min-gain", "0")
        self.assertEqual([t["trial"] for t in high["pareto_front"]], [1])

    def test_keep_recommends_best_behavior_within_budget(self) -> None:
        report = self.pick("--behavior-direction", "min", "--damage-budget", "0.15", "--baseline-behavior", "0.45",
                           "--min-gain", "0.1")
        self.assertEqual(report["verdict"], "keep")
        self.assertEqual(report["recommended"]["trial"], 2)
        self.assertAlmostEqual(report["gain"], 0.25)
        self.assertEqual(report["within_budget_count"], 3)

    def test_reject_when_no_trial_in_budget(self) -> None:
        report = self.pick("--behavior-direction", "min", "--damage-budget", "0.01", "--baseline-behavior", "0.45",
                           "--min-gain", "0.1")
        self.assertEqual(report["verdict"], "reject")
        self.assertIsNone(report["recommended"])
        self.assertIn("budget", report["reason"])

    def test_reject_when_gain_below_min_gain(self) -> None:
        report = self.pick("--behavior-direction", "min", "--damage-budget", "0.15", "--baseline-behavior", "0.25",
                           "--min-gain", "0.1")
        self.assertEqual(report["verdict"], "reject")
        self.assertEqual(report["recommended"]["trial"], 2)
        self.assertIn("below min-gain", report["reason"])

    def test_gain_equal_to_min_gain_keeps_despite_float_error(self) -> None:
        # 0.42 - 0.32 and 0.7 - 0.6 are a few ulps below 0.1 in binary floats.
        low = self.pick("--behavior-direction", "min", "--damage-budget", "0.15", "--baseline-behavior", "0.42",
                        "--min-gain", "0.10", rows=[{"trial": 1, "behavior": 0.32, "damage": 0.05}])
        self.assertEqual(low["verdict"], "keep", low["reason"])
        high = self.pick("--behavior-direction", "max", "--damage-budget", "0.15", "--baseline-behavior", "0.6",
                         "--min-gain", "0.1", rows=[{"trial": 1, "behavior": 0.7, "damage": 0.05}])
        self.assertEqual(high["verdict"], "keep", high["reason"])
        short = self.pick("--behavior-direction", "min", "--damage-budget", "0.15", "--baseline-behavior", "0.42",
                          "--min-gain", "0.10", rows=[{"trial": 1, "behavior": 0.3201, "damage": 0.05}])
        self.assertEqual(short["verdict"], "reject")

    def test_bad_json_exits_nonzero_and_writes_nothing(self) -> None:
        out = self.dir / "pick.json"
        cases = {"not-json": "[{\"trial\": 1,", "nan": '[{"trial": 1, "behavior": NaN, "damage": 0.1}]',
                 "missing": '[{"trial": 1, "damage": 0.1}]', "not-list": '{"trial": 1}'}
        for name, body in cases.items():
            with self.subTest(case=name):
                path = self.dir / f"{name}.json"
                path.write_text(body, encoding="utf-8")
                result = run(PARETO_PICK, str(path), "--behavior-direction", "min", "--damage-budget", "1",
                             "--baseline-behavior", "0.5", "--min-gain", "0", "--out", str(out))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("pareto_pick: error:", result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertFalse(out.exists())

    def test_out_refuses_existing_file(self) -> None:
        out = self.dir / "pick.json"
        out.write_text("keep me", encoding="utf-8")
        result = run(PARETO_PICK, str(self.trials()), "--behavior-direction", "min", "--damage-budget", "1",
                     "--baseline-behavior", "0.5", "--min-gain", "0", "--out", str(out))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already exists", result.stderr)
        self.assertEqual(out.read_text(encoding="utf-8"), "keep me")


if __name__ == "__main__":
    unittest.main()
