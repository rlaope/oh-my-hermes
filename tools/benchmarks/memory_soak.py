"""Measure a resident OMH memory provider using only synthetic, disposable stores.

    uv run python tools/benchmarks/memory_soak.py --duration-seconds 3 --interval-seconds 0.5
    uv run python tools/benchmarks/memory_soak.py --duration-seconds 86400 --interval-seconds 60 > soak.jsonl

The interval is requested idle time between batches. The deadline starts after
seeding. Finish any batch already in progress. Each flushed JSON line reports
actual elapsed times. Tracing is on throughout, including the timed workload.
"""
from __future__ import annotations

import argparse
import gc
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time
import tracemalloc
from unittest.mock import patch


def _peak_rss_bytes() -> int | None:
    if sys.platform not in ("darwin", "linux"):
        return None
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024


def _errors(text: str, receipt: dict | None, *, expect_target: bool) -> list[str]:
    problems = []
    target = 'id="soak_visible"' in text and "Quartzservice" in text
    if expect_target and not target:
        problems.append("target_missing")
    if not expect_target and ("soak_visible" in text or "Quartzservice" in text):
        problems.append("held_target_repeated")
    receipt = receipt or {}
    if receipt.get("state") != "returned_to_host":
        problems.append("missing_receipt")
    if receipt.get("write_failures_count") or receipt.get("store", {}).get("store_read_error"):
        problems.append("store_failure")
    evidence = text + json.dumps(receipt)
    if "soak_private" in evidence or "Rhodiumscope" in evidence:
        problems.append("foreign_scope_exposed")
    return problems


def _run(root: Path, records: int, duration: float, interval: float) -> int:
    from omh.plugin_bundle.omh.memory_provider import OmhMemoryProvider
    from omh.workflows.memory_multisession_bench import BENCHMARK_CLOCK, _bench_record, _seed_store

    home, hermes = root / ".omh", root / ".hermes"
    hermes.mkdir()
    date = "2031-06-09T09:00:00Z"
    _seed_store(home, [
        _bench_record("soak_visible", "Quartzservice queues use an amber marker.",
                      approved_at=date, scope_kind="user-global", scope_ref="default"),
        _bench_record("soak_private", "Rhodiumscope belongs to a private thread.",
                      approved_at=date, scope_kind="thread", scope_ref="other-thread"),
        *(_bench_record(f"noise_{i:06d}", f"Specimen {i} was collected near the river.",
                        approved_at=date, scope_kind="user-global", scope_ref="default") for i in range(records - 2)),
    ])

    def start_session(name: str) -> OmhMemoryProvider:
        provider = OmhMemoryProvider(home, hermes_home=hermes)
        provider.initialize(name, hermes_home=str(hermes), agent_context="primary", cwd=str(root), platform="cli")
        return provider

    resident = start_session("soak-resident")
    turns = batches = error_count = 0
    idle_seconds = idle_cpu = active_seconds = active_cpu = 0.0
    last_wall = started_wall = time.time()
    started = time.monotonic()
    tracemalloc.start()

    def emit(event: str, **fields: object) -> None:
        now = time.time()
        elapsed = time.monotonic() - started
        current, peak = tracemalloc.get_traced_memory()
        print(json.dumps({
            "event": event, "timestamp": now, "elapsed_seconds": elapsed,
            "wall_elapsed_seconds": now - started_wall, "batches": batches, "turns": turns,
            "idle_seconds": idle_seconds, "idle_cpu_seconds": idle_cpu,
            "active_seconds": active_seconds, "active_cpu_seconds": active_cpu,
            "active_turns_per_second": turns / active_seconds if active_seconds else None,
            "python_current_bytes": current, "python_peak_bytes": peak, "peak_rss_bytes": _peak_rss_bytes(),
            "error_count": error_count, **fields,
        }, sort_keys=True), flush=True)

    problems = []

    def turn(provider: OmhMemoryProvider, query: str, check: str, *, expect: bool = False) -> None:
        nonlocal turns
        provider.queue_prefetch(query, now=BENCHMARK_CLOCK)
        text = provider.prefetch(query)
        turns += 1
        for error in _errors(text, provider.latest_prefetch_receipt(), expect_target=expect):
            problems.append(f"{check}.{error}")

    try:
        emit("start", records=records, duration_seconds=duration, interval_seconds=interval)
        while batches == 0 or time.monotonic() - started < duration:
            wall = time.time()
            begin, cpu = time.monotonic(), time.process_time()
            problems.clear()
            if batches == 0:
                turn(resident, "Quartzservice", "initial", expect=True)
            turn(resident, "Quartzservice", "short")
            turn(resident, f"Quartzservice {batches}\n" + "omitted debug line. " * 410, "long")
            turn(resident, "Rhodiumscope", "foreign")
            fresh = start_session(f"soak-fresh-{batches}")
            try:
                turn(fresh, "Quartzservice", "fresh", expect=True)
            finally:
                fresh.shutdown()
            del fresh
            active_cpu += time.process_time() - cpu
            active_seconds += time.monotonic() - begin
            gc.collect()
            batches += 1
            error_count += len(problems)
            emit("sample", start_gap_seconds=wall - last_wall, errors=problems)
            last_wall = wall
            pause = min(interval, duration - (time.monotonic() - started))
            if pause > 0:
                begin, cpu = time.monotonic(), time.process_time()
                time.sleep(pause)
                idle_cpu += time.process_time() - cpu
                idle_seconds += time.monotonic() - begin
    finally:
        resident.shutdown()
    emit("end", passed=error_count == 0)
    tracemalloc.stop()
    return int(error_count != 0)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", type=int, default=100)
    parser.add_argument("--duration-seconds", type=float, default=3.0)
    parser.add_argument("--interval-seconds", type=float, default=0.5)
    args = parser.parse_args()
    if args.records < 2:
        parser.error("use at least two records")
    if not all(math.isfinite(v) and v > 0 for v in (args.duration_seconds, args.interval_seconds)):
        parser.error("duration and interval must be positive and finite")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TMP", "TEMP", "TMPDIR") if k in os.environ}
        env.update(HOME=str(root), USERPROFILE=str(root), OMH_HOME=str(root / ".omh"),
                   HERMES_HOME=str(root / ".hermes"), TERMINAL_CWD=str(root), OMH_TUI_UPDATE_CHECK="0")
        with patch.dict(os.environ, env, clear=True):
            return _run(root, args.records, args.duration_seconds, args.interval_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
