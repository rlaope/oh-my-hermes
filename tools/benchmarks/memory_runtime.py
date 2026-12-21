"""Offline OMH memory probe. Run the same script against each checkout.

    uv run python tools/benchmarks/memory_runtime.py status --records 250
    uv run python tools/benchmarks/memory_runtime.py prefetch --records 5000

Each run uses an empty temporary profile. Report the first pass separately,
then measure warm calls without allocation tracing. Inspect output hashes
before comparing timings. The final traced pass measures Python allocations
during a call, not process RSS or memory owned by SQLite. For large
corpora use --no-trace to omit that pass and measure process RSS externally.
"""
from __future__ import annotations

import argparse
from collections.abc import Callable
from functools import partial
import gc
import hashlib
import json
import os
from pathlib import Path
import platform
import sqlite3
import statistics
import tempfile
import time
import tracemalloc
from unittest.mock import patch


def _sample(call: Callable[[], str]) -> dict[str, object]:
    gc.collect()
    wall = time.perf_counter_ns()
    cpu = time.process_time_ns()
    result = call()
    cpu = time.process_time_ns() - cpu
    wall = time.perf_counter_ns() - wall
    return {
        "wall_ms": wall / 1e6,
        "cpu_ms": cpu / 1e6,
        "sha256": hashlib.sha256(result.encode()).hexdigest(),
    }


def _measure(
    calls: dict[str, Callable[[], str]], repeats: int, *, trace: bool = True,
) -> dict[str, object]:
    first = {name: _sample(call) for name, call in calls.items()}
    samples = {name: [] for name in calls}
    for _ in range(repeats):
        for name, call in calls.items():
            samples[name].append(_sample(call))
    peaks = {}
    for name, call in calls.items() if trace else ():
        gc.collect()
        tracemalloc.start()
        try:
            call()
            peaks[name] = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    return {
        "first_pass": first,
        "warm": samples,
        "warm_median_ms": {
            key: statistics.median(row[key] for group in samples.values() for row in group)
            for key in ("wall_ms", "cpu_ms")
        },
        "python_peak_bytes": peaks if trace else None,
    }


def _probe(root: Path, mode: str, count: int, repeats: int, *, trace: bool = True) -> dict[str, object]:
    from omh.paths import OmhPaths
    from omh.plugin_bundle.omh.memory_provider import OmhMemoryProvider
    from omh.workflows.memory import build_project_memory_status
    from omh.workflows.memory_multisession_bench import BENCHMARK_CLOCK, _bench_record, _seed_store

    home, hermes = root / ".omh", root / ".hermes"
    hermes.mkdir()
    _seed_store(home, [
        _bench_record(
            f"record_{i:06d}",
            f"Service changelog component{i} ships with a blue canary in cluster {i}. 리전 서비스 배포 정책.",
            approved_at="2031-06-09T09:00:00Z", tags=("platform", f"area{i % 8}"),
            scope_kind="user-global" if i % 5 else "project",
            scope_ref="default" if i % 5 else "repo:other",
        )
        for i in range(count)
    ])
    if mode == "status":
        paths = OmhPaths(home, hermes)

        def status() -> str:
            counts = build_project_memory_status(paths)["counts"]
            if counts["approved_records"] != count or counts["review_records"] != count:
                raise ValueError("status omitted seeded records")
            return json.dumps(counts, sort_keys=True)

        return _measure({"status": status}, repeats, trace=trace)

    provider = OmhMemoryProvider(home, hermes_home=hermes)
    provider.initialize("probe", hermes_home=str(hermes), agent_context="primary", cwd=str(root), platform="cli")
    # Every fifth row belongs to another project. Always query an admitted id.
    target = count - 1 if (count - 1) % 5 else count - 2
    queries = {
        "specific": f"component{target}", "miss": "deployment misses",
        "multilingual": "리전 정책", "broad": "blue canary", "tag": "area5",
    }

    def prefetch(query: str) -> str:
        provider.queue_prefetch(query, now=BENCHMARK_CLOCK)
        return provider.prefetch(query)

    result = _measure({name: partial(prefetch, query) for name, query in queries.items()}, repeats, trace=trace)
    # A disabled or misconfigured provider would be fast for the wrong reason.
    fresh = OmhMemoryProvider(home, hermes_home=hermes)
    fresh.initialize("verify", hermes_home=str(hermes), agent_context="primary", cwd=str(root), platform="cli")
    fresh.queue_prefetch(queries["specific"], now=BENCHMARK_CLOCK)
    if f'record_{target:06d}' not in fresh.prefetch(queries["specific"]):
        raise ValueError("a fresh session did not recover the target record")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("status", "prefetch"))
    parser.add_argument("--records", type=int, default=100)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--no-trace", action="store_true", help="Skip the separate Python allocation pass.")
    args = parser.parse_args()
    if args.records < 2 or args.repeats < 1:
        parser.error("use at least two records and one repetition")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        with patch.dict(os.environ, HOME=str(root), OMH_HOME=str(root / ".omh"), HERMES_HOME=str(root / ".hermes")):
            measured = _probe(root, args.mode, args.records, args.repeats, trace=not args.no_trace)
    print(json.dumps({
        "mode": args.mode, "records": args.records, "repeats": args.repeats,
        "python": platform.python_version(), "platform": platform.platform(),
        "sqlite": sqlite3.sqlite_version, **measured,
    }, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
