"""Compare explicit all_pass with paired defect verification on isolated fixtures.

Run this same script with PYTHONPATH pointing to each checkout, using python3 -P.
The original probe reports only the last invocation. The edit-after-pass case
therefore compares retaining its last result with the new read-only status check.
No live agent, model or hidden evaluation suite participates. The independent
oracle below calls the actual function with inputs outside the paired tests.
"""
from __future__ import annotations

from contextlib import chdir
import json
import os
from pathlib import Path
import platform
import runpy
import statistics
import tempfile
import time
from unittest.mock import patch

from omh.plugin_bundle.omh.tools import evidence_tool

CASES = ("no_edit", "irrelevant_green", "weakened_test", "loading_error", "wrong_control",
         "fixed", "fixed_alternate", "edit_after_pass", "missing_before")
BUG = "def matches(left, right): return left == right\n"
FIX = "def matches(left, right): return left.casefold() == right.casefold()\n"
TESTS = """import unittest
from search import matches

class Search(unittest.TestCase):
    def test_find(self):
        self.assertTrue(matches("CI", "ci"))

    def test_exclude(self):
        self.assertFalse(matches("CI", "CD"))

    def test_empty(self):
        self.assertTrue(matches("", ""))
"""
COMMANDS = ["python3 -m unittest -v test_search.Search.test_" + name for name in ("find", "exclude")]
PAIRED = "behavior" in evidence_tool.OMH_EVIDENCE_SCHEMA["parameters"]["properties"]


def measure(case: str, workdir: Path) -> dict:
    app, tests = workdir / "search.py", workdir / "test_search.py"
    app.write_text("raise ImportError('unavailable')\n" if case == "loading_error" else BUG, encoding="utf-8")
    tests.write_text(TESTS, encoding="utf-8")
    commands = list(COMMANDS)
    if case == "irrelevant_green":
        commands[0] = commands[0].replace("test_find", "test_empty")
    durations = {}

    def probe(phase: str) -> dict:
        args = {"commands": commands}
        if PAIRED:
            args["behavior"] = {"phase": phase, "ids": ["case-insensitive-search"]}
        start = time.perf_counter_ns()
        result = json.loads(evidence_tool.omh_evidence_handler(args, session_id="behavior-benchmark"))
        durations[phase] = (time.perf_counter_ns() - start) / 1e6
        if "error" in result or (phase != "status" and any(
                item["evidence_type"] != "observed_local_command" for item in result["results"])):
            raise RuntimeError(f"probe unavailable in {case}/{phase}")
        return result

    if case != "missing_before":
        probe("before")
    if case == "irrelevant_green":
        app.write_text(BUG + "# unrelated comment\n", encoding="utf-8")
    elif case == "weakened_test":
        tests.write_text(TESTS.replace('matches("CI", "ci")', "True"), encoding="utf-8")
    elif case == "wrong_control":
        app.write_text("def matches(left, right): return True\n", encoding="utf-8")
    elif case == "fixed_alternate":
        app.write_text("def matches(left, right): return left.lower() == right.lower()\n", encoding="utf-8")
    elif case != "no_edit":
        app.write_text(FIX, encoding="utf-8")
    result = probe("after")
    if case == "edit_after_pass":
        app.write_text(BUG, encoding="utf-8")
        if PAIRED:
            result = probe("status")
    matches = runpy.run_path(str(app))["matches"]
    oracle = matches("Find", "FIND") and not matches("Build", "Field")
    verified = result["all_pass"]
    return {"case": case, "oracle_pass": oracle, "claim": verified,
            "outcome": ("correct_claim" if oracle else "false_claim") if verified else
                       ("withheld_on_fix" if oracle else "withheld_on_defect"),
            "verdict": result["behavior"]["items"][0]["status"] if PAIRED else "last_probe",
            "wall_ms": durations}


def main() -> None:
    rows = []
    with tempfile.TemporaryDirectory(prefix="omh-behavior-") as folder:
        root = Path(folder).resolve()
        for case in CASES:
            home, hermes, work = (root / case / subdir for subdir in ("omh", "hermes", "work"))
            for directory in (home, hermes, work):
                directory.mkdir(parents=True)
            with patch.dict(os.environ, OMH_HOME=str(home), HERMES_HOME=str(hermes)), chdir(work):
                rows.append(measure(case, work))
    print(json.dumps({
        "schema_version": "omh_behavior_benchmark/v1", "python": platform.python_version(),
        "arm": "paired_behavior" if PAIRED else "last_explicit_probe",
        "selection": "all nine isolated ASCII search scenarios, one run each, no retries",
        "counts": {outcome: sum(r["outcome"] == outcome for r in rows)
                   for outcome in ("correct_claim", "false_claim", "withheld_on_fix", "withheld_on_defect")},
        "median_after_ms": statistics.median(row["wall_ms"]["after"] for row in rows),
        "cases": rows,
    }, indent=2))


if __name__ == "__main__":
    main()
