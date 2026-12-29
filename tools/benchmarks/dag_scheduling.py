"""Run local timed call waves against a chosen checkout.

Use the same script on each checkout. Only the four calibration runs train
the duration policy. The test fixture uses equal-service local file tasks,
two calls at once, two tasks per call, and a final join. This exercises the
real scheduler, derivation and settlement, without a Hermes process or LLM.
With --retry-pause, one controlled retry and a timed hold between waves
exercise the reoffer and pause/resume paths on the same call graph.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from math import ceil
from pathlib import Path
import statistics
import sys
from tempfile import TemporaryDirectory
import time


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, default=Path.cwd())
    parser.add_argument("--mode", choices=("off", "shadow", "duration"), default="off")
    parser.add_argument("--runs", type=int, default=30)
    parser.add_argument("--retry-pause", action="store_true")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    root = args.checkout.resolve()
    sys.path.insert(0, str(root / "tests"))
    from _local_package import load_local_package

    load_local_package()
    from omh.plugin_bundle.omh import dag_run
    from test_dag_tool import node

    if not Path(dag_run.__file__).resolve().is_relative_to(root):
        raise RuntimeError("Scheduler came from another checkout")
    graph = [
        node("a", scope=("a.py",)), node("b", scope=("b.py",)),
        node("c", scope=("c.py",), category="writing"), node("d", scope=("d.py",), category="writing"),
        node("e", scope=("e.py",), category="unspecified-low"),
        node("f", scope=("f.py",), depends_on=("e",)), node("g", scope=("g.py",), depends_on=("f",)),
        node("v", role="verify", depends_on=("a", "b", "c", "d", "g")),
    ]
    session = "timing"
    history = []

    def task(run: str, key: str, wave: int) -> dict:
        started = time.time()
        time.sleep(0.015)
        path = dag_run.handoff_path(home, session, run, key)
        path.write_text("complete", encoding="utf-8")
        return {"dag": {"run": run, "node": key}, "subagent_id": f"{run}-{key}-{wave}",
                "observed_route": {"backend": "default", "provider": "local", "model": "timed-file-task"},
                "started_at": started, "stop": {"observed_at": time.time(), "status": "completed"}}

    def trial(run: str, mode: str, *, train: bool = False) -> tuple[float, list, float]:
        children = []
        record = dag_run.new_record(session, run, "", "", graph, time.time())
        record["workspace_root"] = str(home)
        (dag_run.session_dir(home, session) / run).mkdir(parents=True)
        options = {} if mode == "off" else {
            "limits": dag_run.Limits(schedule=mode), "children": history,
            "duration_routes": {item["category"]: ("local", "timed-file-task", "") for item in graph},
        }
        order = []
        scheduler_s = 0.0
        started = time.perf_counter()
        retry = args.retry_pause and not train
        retried = False
        while len(children) < len(graph) + int(retry):
            now = time.time()
            derived = dag_run.derive(record, children, now)
            before = time.perf_counter()
            calls, _ = dag_run.calls_for(record, derived, free_slots=2, per_call=2, omh_home=home, now=now,
                                         separate=True, **options)
            scheduler_s += time.perf_counter() - before
            if not 1 <= len(calls) <= 2:
                raise AssertionError("No progress or over capacity")
            order.append([group["nodes"] for group in calls])
            futures = [pool.submit(task, run, key, len(order)) for group in calls for key in group["nodes"]]
            for future in futures:
                child = future.result()
                children.append(child)
                key = child["dag"]["node"]
                handoff = dag_run.handoff_path(home, session, run, key)
                fail = retry and key == "f" and not retried
                outcome = dag_run.settle(record, dag_run.derive(record, children, time.time()), key,
                                         "failed" if fail else "accepted", "", fail,
                                         read_handoff=lambda: (handoff.read_text() == "complete", ""), now=time.time())
                if outcome != ("retry" if fail else "accepted"):
                    raise AssertionError(outcome)
                retried |= fail
            if retry and len(order) == 1:
                dag_run.pause(record, children, time.time())
                held = dag_run.derive(record, children, time.time())
                if dag_run.offerable(record, held, time.time()):
                    raise AssertionError("Pause still offered work")
                time.sleep(0.01)
                dag_run.resume(record, children, time.time())
            dag_run.write_run(dag_run.record_path(home, session, run), record)
        elapsed = time.perf_counter() - started
        if dag_run.run_state(record, dag_run.derive(record, children, time.time())) != "done":
            raise AssertionError("Run not settled")
        if train:
            history.extend(children)
        return elapsed * 1000, order, scheduler_s * 1000

    with TemporaryDirectory() as directory, ThreadPoolExecutor(max_workers=4) as pool:
        home = Path(directory)
        for index in range(4):
            trial(f"calibration-{index}", "off", train=True)
        # Each trial has independent handoff files.
        rows = []
        for index in range(args.runs):
            rows.append(trial(f"measure-{index}", args.mode))
            # Exclude completed test records from the calibration set.
            dag_run.record_path(home, session, f"measure-{index}").rename(home / f"measure-{index}.json")
        times = [round(item[0], 3) for item in rows]
        print(json.dumps({"mode": args.mode, "trials": len(times), "settled_nodes": len(graph) * len(rows),
                          "calibration_runs": 4, "service_ms": 15, "slots": 2, "per_call": 2,
                          "retries_per_trial": int(args.retry_pause), "pause_ms": 10 if args.retry_pause else 0,
                          "wall_ms": times, "median_ms": statistics.median(times),
                          "p95_ms": sorted(times)[ceil(len(times) * .95) - 1],
                          "median_scheduler_ms": round(statistics.median(item[2] for item in rows), 3),
                          "waves": [len(item[1]) for item in rows], "first_trial_calls": rows[0][1]}))


if __name__ == "__main__":
    main()
