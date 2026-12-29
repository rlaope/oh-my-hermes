#!/usr/bin/env python3
# ─── How to run ───
# python tools/test_sharding/plan.py --shards 3 --shard0-offset 25 \
#   --durations tools/test_sharding/timings.json \
#   --quarantine tools/test_sharding/quarantine.json --out plan.json
"""Build a deterministic, static unittest shard plan without importing tests."""

from __future__ import annotations

import argparse
import collections
from dataclasses import dataclass, replace
import json
import math
from pathlib import Path
import statistics
import sys
from typing import Final

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.test_sharding import JsonValue, ShardingError
from tools.test_sharding.scope import FULL_SCOPE, change_scope, narrow_inventory, read_changed_paths, scoped_modules
from tools.test_sharding.static_inventory import discover_inventory

MAX_DURATION_SECONDS: Final = 3600.0
DEFAULT_DURATION_SECONDS: Final = 1.0
DATE_LENGTH: Final = 10


@dataclass(frozen=True, slots=True)
class QuarantineEntry:
    """One owned, justified serial-quarantine selector."""

    match: str
    owner: str
    reason: str
    added: str


@dataclass(frozen=True, slots=True)
class PlanningInputs:
    """All trusted, already-parsed inputs to deterministic planning."""

    inventory: tuple[str, ...]
    durations: dict[str, float]
    quarantine: tuple[QuarantineEntry, ...]


@dataclass(frozen=True, slots=True)
class Plan:
    """The exact-once assignment of every statically discovered test ID."""

    shards: tuple[tuple[str, ...], ...]
    quarantine: tuple[str, ...]

    def payload(self) -> dict[str, JsonValue]:
        sharded = sum(len(shard) for shard in self.shards)
        return {
            "version": 1,
            "shard_count": len(self.shards),
            "shards": {str(index): list(shard) for index, shard in enumerate(self.shards)},
            "quarantine": list(self.quarantine),
            "counts": {
                "discovered": sharded + len(self.quarantine),
                "sharded": sharded,
                "quarantined": len(self.quarantine),
            },
        }


def load_timings(path: Path) -> dict[str, float]:
    """Parse bounded duration history; only test IDs remain meaningful later."""

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ShardingError(f"timings file is not readable JSON: {path}") from exc
    if (
        not isinstance(payload, dict)
        or isinstance(payload.get("version"), bool)
        or not isinstance(payload.get("version"), int)
        or payload.get("version") != 1
    ):
        raise ShardingError("timings file must be a version-1 JSON object")
    durations = payload.get("durations")
    if not isinstance(durations, dict):
        raise ShardingError("timings file must carry a durations object")
    return parse_durations(durations, MAX_DURATION_SECONDS, "timings durations must map test IDs to finite numbers")


def parse_durations(durations: dict[str, JsonValue], limit: float, error: str) -> dict[str, float]:
    """Validate and bound each sample once, preserving the caller's diagnostic."""
    parsed: dict[str, float] = {}
    for test_id, seconds in durations.items():
        if (
            not isinstance(test_id, str)
            or isinstance(seconds, bool)
            or not isinstance(seconds, (int, float))
            or not math.isfinite(seconds)
        ):
            raise ShardingError(error)
        value = float(seconds)
        parsed[test_id] = 0.0 if value < 0.0 else limit if value > limit else value
    return parsed


def load_quarantine(path: Path) -> tuple[QuarantineEntry, ...]:
    """Parse quarantine metadata and refuse entries without ownership."""

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ShardingError(f"quarantine file is not readable JSON: {path}") from exc
    if (
        not isinstance(payload, dict)
        or isinstance(payload.get("version"), bool)
        or not isinstance(payload.get("version"), int)
        or payload.get("version") != 1
    ):
        raise ShardingError("quarantine file must be a version-1 JSON object")
    entries = payload.get("entries")
    if not isinstance(entries, list):
        raise ShardingError("quarantine file must carry an entries list")
    parsed: list[QuarantineEntry] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ShardingError("quarantine entries must be JSON objects")
        values = tuple(entry.get(key) for key in ("match", "owner", "reason", "added"))
        if not all(isinstance(value, str) for value in values):
            raise ShardingError("quarantine entries require match/owner/reason/added strings")
        match, owner, reason, added = values
        if not match.strip() or not owner.strip() or not reason.strip():
            raise ShardingError(f"quarantine entry {match or '<unknown>'} needs owner and reason")
        if len(added) != DATE_LENGTH or added[4:5] != "-" or added[7:8] != "-":
            raise ShardingError(f"quarantine entry {match} must record added as YYYY-MM-DD")
        parsed.append(QuarantineEntry(match, owner, reason, added))
    return tuple(parsed)


def expand_quarantine(entries: tuple[QuarantineEntry, ...], inventory: tuple[str, ...]) -> tuple[str, ...]:
    """Resolve selectors statically and reject stale quarantine metadata."""

    selected: set[str] = set()
    for entry in entries:
        prefix = entry.match + "."
        matches = {test_id for test_id in inventory if test_id == entry.match or test_id.startswith(prefix)}
        if not matches:
            raise ShardingError(f"stale quarantine entry matches no discovered test: {entry.match}")
        selected.update(matches)
    return tuple(sorted(selected))


def _work_units(durations: dict[str, float], shard_count: int, workers: int) -> list[tuple[float, list[str]]]:
    """Keep cheap module fixtures on one runner. Large modules still balance by test ID."""
    if workers == 1 or shard_count == 1:
        return [(seconds, [test_id]) for test_id, seconds in durations.items()]

    modules: dict[str, list[str]] = collections.defaultdict(list)
    for test_id in sorted(durations):
        modules[test_id.rsplit(".", 2)[0]].append(test_id)
    # A grouped fixture may occupy at most half of one worker's expected load.
    limit = math.fsum(durations.values()) / (2 * workers * shard_count)
    units = []
    for ids in modules.values():
        total = sum(durations[test_id] for test_id in ids)
        if total <= limit:
            units.append((total, ids))
        else:
            units.extend((durations[test_id], [test_id]) for test_id in ids)
    return units


def lpt_partition(
    durations: dict[str, float], shard_count: int, seeds: tuple[float, ...] = (), *, workers: int = 1,
) -> list[list[str]]:
    """Use deterministic longest-processing-time-first balancing.

    ``seeds`` is load a shard already carries before any test is placed (work
    the job runs besides its shard list); missing entries are zero.
    """

    if shard_count < 1:
        raise ShardingError("shard count must be at least 1")
    if len(seeds) > shard_count:
        raise ShardingError("more shard seeds than shards")
    loads = [*seeds, *([0.0] * (shard_count - len(seeds)))]
    shards: list[list[str]] = [[] for _ in range(shard_count)]
    units = _work_units(durations, shard_count, workers)
    # A worker runs every case of a module in its shard in sequence. When one
    # case alone exceeds a worker's share, avoid extending that serial path.
    serial: dict[str, list[float]] = {}
    if workers > 1 and shard_count > 1:
        share = (math.fsum(durations.values()) + sum(loads)) / (workers * shard_count)
        longest = max(durations.values(), default=0.0)
        if longest > share:
            for test_id, seconds in durations.items():
                if seconds > share:
                    serial[test_id.rsplit(".", 2)[0]] = [load / workers for load in loads]

    for seconds, ids in sorted(units, key=lambda item: (-item[0], item[1][0])):
        path = serial.get(ids[0].rsplit(".", 2)[0]) if serial else None
        if path is None:
            target = min(range(shard_count), key=loads.__getitem__)
        else:
            # Prefer the lowest projected finish bound. Keep ordinary LPT
            # tie-breaking when both fits stay below the longest case.
            def finish(index: int) -> tuple[float, float]:
                average = (loads[index] + seconds) / workers
                return max(longest, path[index] + seconds, average), loads[index]

            target = min(range(shard_count), key=finish)
            path[target] += seconds
        shards[target].extend(ids)
        loads[target] += seconds
    return [sorted(shard) for shard in shards]


def count_partition(test_ids: list[str], shard_count: int) -> list[list[str]]:
    """Expose the deterministic count-only baseline used by balance tests."""

    if shard_count < 1:
        raise ShardingError("shard count must be at least 1")
    shards: list[list[str]] = [[] for _ in range(shard_count)]
    for index, test_id in enumerate(test_ids):
        shards[index % shard_count].append(test_id)
    return [sorted(shard) for shard in shards]


def _order_modules(shard: list[str], durations: dict[str, float]) -> None:
    """Dispatch long modules first, preserving the test order within each fixture."""

    loads: dict[str, float] = collections.defaultdict(float)
    for test_id in shard:
        loads[test_id.rsplit(".", 2)[0]] += durations[test_id]
    shard.sort(key=lambda test_id: (-loads[test_id.rsplit(".", 2)[0]], test_id))


def build_plan(inputs: PlanningInputs, shard_count: int, shard0_offset: float = 0.0, *, workers: int = 1) -> Plan:
    """Assign all IDs once, using measured durations or a stable median fallback.

    Two known loads are seeded before balancing. ``shard0_offset`` is the
    declared seconds of non-test gates that shard 0's job runs after its tests.
    The serial quarantine runs in the last shard's job, after that shard's
    tests, so its duration is seeded onto the last shard, which the balance
    then leaves with the lightest share of parallel tests.
    """

    if workers < 1:
        raise ShardingError("worker count must be at least 1")
    if not math.isfinite(shard0_offset) or shard0_offset < 0:
        raise ShardingError("shard 0 offset must be a finite, non-negative number of seconds")

    inventory = tuple(sorted(inputs.inventory))
    quarantined = expand_quarantine(inputs.quarantine, inventory)
    excluded = set(quarantined)
    remaining = [test_id for test_id in inventory if test_id not in excluded]
    known = [inputs.durations[test_id] for test_id in remaining if test_id in inputs.durations]
    fallback = statistics.median(known) if known else DEFAULT_DURATION_SECONDS
    durations = {test_id: inputs.durations.get(test_id, fallback) for test_id in remaining}
    # LPT balances worker-seconds. A serial gate costs every worker its wall
    # time. Without measurements, keep the original count-based plan.
    parallelism = workers if known else 1
    seeds = [0.0] * max(shard_count, 1)
    seeds[0] += shard0_offset * parallelism
    seeds[-1] += sum(inputs.durations.get(test_id, fallback) for test_id in quarantined) * parallelism
    partitions = lpt_partition(durations, shard_count, tuple(seeds), workers=parallelism)
    if parallelism > 1:
        for shard in partitions:
            _order_modules(shard, durations)
    shards = tuple(map(tuple, partitions))
    assigned = [test_id for shard in shards for test_id in shard] + list(quarantined)
    if sorted(assigned) != list(inventory) or len(set(assigned)) != len(assigned):
        raise ShardingError("shard assignment is not exact-once")
    return Plan(shards, quarantined)


def write_plan(plan: Plan, out: Path) -> None:
    """Write canonical JSON so identical inputs have byte-identical output."""

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(plan.payload(), indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shards", type=int, required=True)
    parser.add_argument("--shard0-offset", type=float, default=0.0, help="declared seconds of non-test gates shard 0's job also runs")
    parser.add_argument("--workers", type=int, default=1, help="parallel test workers per shard")
    parser.add_argument(
        "--additional-plan", nargs=3, action="append", default=[], metavar=("SHARDS", "SHARD0_OFFSET", "OUT"),
        help="reuse discovery, scope and --durations for another lane",
    )
    parser.add_argument("--durations", type=Path, required=True)
    parser.add_argument("--primary-durations", type=Path, help="optional timing history for the primary plan only")
    parser.add_argument("--quarantine", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--start-dir", type=Path, default=Path("tests"))
    parser.add_argument(
        "--changed-paths",
        type=Path,
        help="pull request only: file of changed paths; an omher-only change plans the omher-relevant slice",
    )
    return parser


def scoped_inputs(inputs: PlanningInputs, changed: tuple[str, ...], start_dir: Path) -> tuple[str, PlanningInputs]:
    """Narrow the inventory for an omher-only change; anything else plans in full.

    The quarantine is validated against the full inventory first, so a stale
    entry still fails here, then only the entries the slice holds are kept.
    """

    scope = change_scope(changed)
    if scope == FULL_SCOPE:
        return scope, inputs
    expand_quarantine(inputs.quarantine, inputs.inventory)
    inventory = narrow_inventory(inputs.inventory, scoped_modules(start_dir))
    if not inventory:
        return FULL_SCOPE, inputs
    quarantine = tuple(
        entry for entry in inputs.quarantine
        if any(test_id == entry.match or test_id.startswith(entry.match + ".") for test_id in inventory)
    )
    return scope, PlanningInputs(inventory, inputs.durations, quarantine)


def main(argv: list[str] | None = None) -> int:
    """Run the static planner boundary and report its deterministic counts."""

    args = _parser().parse_args(argv)
    try:
        lanes = [(args.shards, args.shard0_offset, args.out)]
        try:
            lanes.extend((int(count), float(offset), Path(out)) for count, offset, out in args.additional_plan)
        except ValueError as exc:
            raise ShardingError("--additional-plan needs an integer shard count and a numeric offset") from exc
        if len({out.resolve() for _, _, out in lanes}) != len(lanes):
            raise ShardingError("each plan needs a distinct output path")
        inputs = PlanningInputs(discover_inventory(args.start_dir), load_timings(args.durations), load_quarantine(args.quarantine))
        scope = FULL_SCOPE
        if args.changed_paths is not None:
            try:
                changed = read_changed_paths(args.changed_paths)
            except (OSError, UnicodeDecodeError) as exc:
                raise ShardingError(f"changed-paths file is not readable: {args.changed_paths}") from exc
            scope, inputs = scoped_inputs(inputs, changed, args.start_dir)
        # Check every assignment before publishing any lane's plan.
        primary = inputs
        if args.primary_durations is not None and args.primary_durations.exists():
            primary = replace(inputs, durations=load_timings(args.primary_durations))
        plans = {
            out: build_plan(primary if out == args.out else inputs, count, offset, workers=args.workers)
            for count, offset, out in lanes
        }
        for out, plan in plans.items():
            write_plan(plan, out)
    except ShardingError as exc:
        print(f"test sharding: {exc}", file=sys.stderr)
        return 2
    print(f"test sharding: planned {plans[args.out].payload()['counts']} scope={scope}")
    return 0


if __name__ == "__main__":
    # This one-shot planner builds millions of short-lived, acyclic AST nodes.
    # Reference counting reclaims most nodes as the scan moves to the next file.
    import gc

    enabled = gc.isenabled()
    try:
        gc.disable()
        raise SystemExit(main())
    finally:
        if enabled:
            gc.enable()
