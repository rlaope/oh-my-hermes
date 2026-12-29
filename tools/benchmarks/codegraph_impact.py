"""Measure the same local graph operations in two source checkouts.

Run this script twice, with PYTHONPATH set to each absolute source root.
    PYTHONPATH="$PWD" python3 -P tools/benchmarks/codegraph_impact.py

All synthetic packages are included. Each has a Python caller and test, two
TypeScript callers (one via a renamed re-export), two TypeScript tests, one
dynamic import, and one generated file. Warm explicit selection includes the
repository walk and graph construction. Interactive times include request
parsing and file metadata checks. Imports, fixture construction and the first
warmup are outside the timers. There is no model, network, or execution of
project code. Unsupported lookup times are null.
"""
from __future__ import annotations

import argparse
from contextlib import chdir
import json
import math
import os
from pathlib import Path
import platform
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from unittest.mock import patch

from omh.codegraph import build_codegraph, select_tests_for_changes

try:
    from omh.plugin_bundle.omh.codegraph_hint import pre_edit_hint
except ModuleNotFoundError as error:
    if error.name != "omh.plugin_bundle.omh.codegraph_hint":
        raise
    pre_edit_hint = None


def _fixture(groups: int, *, mixed: bool) -> None:
    for index in range(groups):
        pkg = f"p{index}"
        files = {
            f"{pkg}/core.py": "def run(): return 1",
            f"{pkg}/caller.py": f"from {pkg}.core import run\nrun()",
            f"tests/test_{pkg}.py": f"import {pkg}.caller",
        }
        if mixed:
            files.update({
                f"{pkg}/core.ts": "export function run() { return 1 }",
                f"{pkg}/api/index.ts": "export {run as renamed} from '../core.js';",
                f"{pkg}/client.ts": "import {renamed as invoke} from './api';\ninvoke();",
                f"{pkg}/view.tsx": "import {run as Panel} from './core';\nconst app = <Panel/>;",
                f"{pkg}/client.spec.ts": "import './client';",
                f"{pkg}/view.test.tsx": "import './view.jsx';",
                f"{pkg}/lazy.test.ts": "await import('./core');",
                f"{pkg}/generated/fixture.test.ts": "import '../core';",
            })
        for path, text in files.items():
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(text, encoding="utf-8")


def _measure(fn, count: int):
    fn()
    times = []
    for _ in range(count):
        start = perf_counter_ns()
        fn()
        times.append((perf_counter_ns() - start) / 1e6)
    return {"n": count, "p50_ms": round(median(times), 4), "p95_ms": round(sorted(times)[math.ceil(count * .95) - 1], 4)}


def _bench(root: Path, home: Path, groups: int, rounds: int, mixed: bool):
    root.mkdir()
    with chdir(root):
        _fixture(groups, mixed=mixed)
        graph = build_codegraph(root)
        if graph["warnings"]:
            raise ValueError(graph["warnings"])
        result = {
            "files_on_disk": groups * (11 if mixed else 3),
            "indexed_files": graph["stats"]["file_count"],
            "python_tests_expected": groups,
            "python_tests_found": 0,
            "force_build": _measure(lambda: build_codegraph(root, force=True), rounds),
            "warm_build_and_python_selection": _measure(
                lambda: select_tests_for_changes(build_codegraph(root), ["p0/core.py"]), rounds,
            ),
            "python_hint": None,
        }
        if mixed:
            result.update(ts_uses_expected=groups * 2, ts_uses_found=0, ts_tests_expected=groups * 2,
                          ts_tests_found=0, excluded_tests_selected=0, ts_hint=None, ts_complete_hints=0)
        for index in range(groups):
            pkg = f"p{index}"
            selection = select_tests_for_changes(graph, [f"{pkg}/core.py"])
            result["python_tests_found"] += selection["selected_test_paths"] == [f"tests/test_{pkg}.py"]
            if mixed:
                selection = select_tests_for_changes(graph, [f"{pkg}/core.ts"])
                callers = {f"{pkg}/client.ts", f"{pkg}/view.tsx"}
                tests = {f"{pkg}/client.spec.ts", f"{pkg}/view.test.tsx"}
                selected = set(selection["selected_test_paths"])
                result["ts_uses_found"] += len(callers.intersection(selection["reached_source_files"]))
                result["ts_tests_found"] += len(tests & selected)
                result["excluded_tests_selected"] += len(selected - tests)
                if pre_edit_hint:
                    hint = pre_edit_hint(f"Edit {pkg}/core.ts", omh_home=home)
                    result["ts_complete_hints"] += all(f"{path}:2" in hint for path in callers) and any(
                        path in hint for path in tests
                    )
        if pre_edit_hint:
            assert "tests/test_p0.py" in pre_edit_hint("Edit p0/core.py", omh_home=home)
            result["python_hint"] = _measure(lambda: pre_edit_hint("Edit p0/core.py", omh_home=home), rounds * 10)
            if mixed:
                result["ts_hint"] = _measure(lambda: pre_edit_hint("Edit p0/core.ts", omh_home=home), rounds * 10)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--groups", type=int, default=32)
    parser.add_argument("--rounds", type=int, default=21)
    args = parser.parse_args()
    if min(args.groups, args.rounds) < 1:
        parser.error("groups and rounds must be positive")
    with TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        home = root / "omh"
        with patch.dict(os.environ, {"OMH_HOME": str(home), "HERMES_HOME": str(root / "hermes")}):
            output = {
                "schema_version": "omh_codegraph_impact_benchmark/v1",
                "python": platform.python_version(),
                "groups": args.groups,
                "python_only": _bench(root / "python", home, args.groups, args.rounds, False),
                "mixed": _bench(root / "mixed", home, args.groups, args.rounds, True),
            }
            print(json.dumps(output, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
