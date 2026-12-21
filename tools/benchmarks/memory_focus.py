"""Offline probe of the OMH context returned by a fresh CLI session.

Run this same file with each checkout on PYTHONPATH, for example:
    PYTHONPATH=. uv run python tools/benchmarks/memory_focus.py --repeats 3

Each query gets the same reviewed synthetic facts in a separate profile.
Only queue_prefetch + prefetch are timed, excluding profile and session setup.
Check full target counts alongside time and size. Broad targets span the
whole family. Totals sum all repetitions. This measures only OMH prefetch,
excluding model answers and Hermes' own memory.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import tempfile
import time
from unittest.mock import patch


SERVICES = ("Orchid", "Juniper", "Peony", "Willow", "Marigold", "Dogwood")
ROOMS = ("단풍", "바다", "구름", "노을", "하늘", "햇살")
PORTS = {
    f"port_{i}": f"The {name} staging service listens on port {9050 + i}."
    for i, name in enumerate(SERVICES)
}
LOCATIONS = {
    f"room_{i}": f"회의실 {name} 위치는 본관 {i + 2}층입니다."
    for i, name in enumerate(ROOMS)
}
FACTS = {
    **PORTS, **LOCATIONS,
    "editorial": "Editorial drafts follow the Chicago style guide.",
    "lunch": "점심 식권은 매주 월요일에 배부합니다.",
}
# A broad request accepts the entire family, a neutral one accepts no records.
CASES = {
    "exact": {
        **{f"en_{i}": (f"Which port does the {name} staging service use?", (f"port_{i}",))
           for i, name in enumerate(SERVICES)},
        **{f"ko_{i}": (f"회의실 {name} 위치가 어디인가요?", (f"room_{i}",))
           for i, name in enumerate(ROOMS)},
    },
    "disjoint": {
        "en": ("Which style guide applies to editorial drafts?", ("editorial",)),
        "ko": ("점심 식권은 언제 배부하나요?", ("lunch",)),
    },
    "broad": {
        "en": ("List all staging service ports.", tuple(PORTS)),
        "ko": ("회의실 위치를 모두 알려주세요.", tuple(LOCATIONS)),
    },
    "neutral": {
        "en": ("Explain lunar eclipses.", ()),
        "ko": ("무지개가 생기는 이유를 설명해주세요.", ()),
    },
}


def _count(text: str, rendered: set[str], targets: tuple[str, ...]) -> dict[str, int]:
    return {
        "targets": len(targets),
        "full_targets": sum(key in rendered and FACTS[key] in text for key in targets),
        "distractors": len(rendered.difference(targets)),
        "prefetch_chars": len(text),
    }


def _probe(root: Path, query: str, targets: tuple[str, ...]) -> dict[str, int | float]:
    from omh.plugin_bundle.omh.memory_provider import OmhMemoryProvider
    from omh.workflows.memory_multisession_bench import BENCHMARK_CLOCK, _bench_record, _seed_store

    home, hermes = root / ".omh", root / ".hermes"
    hermes.mkdir()
    _seed_store(home, [
        _bench_record(key, summary, approved_at="2031-06-09T09:00:00Z",
                      scope_kind="user-global", scope_ref="default")
        for key, summary in FACTS.items()
    ])
    provider = OmhMemoryProvider(home, hermes_home=hermes)
    provider.initialize("focus", hermes_home=str(hermes), agent_context="primary", cwd=str(root), platform="cli")
    try:
        wall, cpu = time.perf_counter_ns(), time.process_time_ns()
        provider.queue_prefetch(query, now=BENCHMARK_CLOCK)
        text = provider.prefetch(query)
        cpu_ms = (time.process_time_ns() - cpu) / 1e6
        wall_ms = (time.perf_counter_ns() - wall) / 1e6
        receipt = provider.latest_prefetch_receipt()
        if not receipt or receipt["state"] != "returned_to_host" or receipt["write_failures_count"]:
            raise ValueError("missing or failed prefetch receipt")
        rendering = receipt["rendering"]
        store = receipt["store"]
        if store["store_read_error"] or store["unreadable_count"] or rendering["pack_chars"] != len(text):
            raise ValueError("unreadable store or inconsistent prefetch size")
        rendered = {item["record_id"] for item in rendering["rendered_records"]}
        return {**_count(text, rendered, targets), "wall_ms": wall_ms, "cpu_ms": cpu_ms}
    finally:
        provider.shutdown()


def _sample(query: str, targets: tuple[str, ...]) -> dict[str, int | float]:
    with tempfile.TemporaryDirectory(prefix="omh-focus-") as tmp:
        root = Path(tmp).resolve()
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TMPDIR", "TEMP", "TMP") if k in os.environ}
        env.update(HOME=str(root), USERPROFILE=str(root),
                   OMH_HOME=str(root / ".omh"), HERMES_HOME=str(root / ".hermes"))
        with patch.dict(os.environ, env, clear=True):
            return _probe(root, query, targets)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=1)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("use at least one repetition")
    groups = {}
    for kind, cases in CASES.items():
        rows = [
            {"case": case, **_sample(query, targets)}
            for _ in range(args.repeats)
            for case, (query, targets) in cases.items()
        ]
        totals = {key: sum(row[key] for row in rows) for key in rows[0] if key != "case"}
        groups[kind] = {"totals": totals, "samples": rows}
    print(json.dumps({
        "schema_version": "omh_memory_focus/v1", "records": len(FACTS),
        "repeats": args.repeats, "groups": groups,
    }, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
