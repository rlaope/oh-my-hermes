"""Offline comparison for one local machine. Never starts a model or edits a run."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import re
from statistics import median
from typing import Any

SCREEN = ("E-BUGFIX", "L-RENAME-ALIAS", "C-SCOPE-TRAP")
HOLDOUT = ("PR-859", "PR-917", "PR-1278")
CORPUS = Path(__file__).resolve().parents[2] / "product-ab/v1/corpus/evaluation.json"
Row = dict[str, Any]


def schedule(deferred: bool, candidate: str | None = None) -> list[Row]:
    """Predeclare order and limits. A follow-up is conditional on a screen winner."""
    rows = []

    def add(phase: str, task: str, repeat: int, order: str, **kwargs: Any) -> None:
        for arm in order:
            rows.append(dict(phase=phase, task=task, repeat=repeat, arm=arm, order=len(rows) + 1,
                             cap_s=180 if phase == "screen" else 420, **kwargs))

    if not candidate:
        arms = "ABCD" if deferred else "AB"
        for i, task in enumerate(SCREEN):
            start = i % len(arms)
            add("screen", task, 1, arms[start:] + arms[:start], seed=104729)
        return rows

    if candidate not in ("B", "C", "D"):
        raise ValueError("expected one challenger")
    pair = "A" + candidate
    add("return", "same-session", 1, pair)
    add("return", "child-session", 1, pair[::-1])
    tasks = {t["task_id"]: t for t in json.loads(CORPUS.read_text(encoding="utf-8"))["tasks"]}
    for name in HOLDOUT:
        t = tasks[name]
        probe = t["baseline_probe"]
        if (t["task_source"] != "linked_issue" or t["leak_class"] != "clean"
                or probe["target"]["status"] != "red" or probe["with_reference_fix"]["status"] != "green"):
            raise ValueError("holdout no longer matches the frozen selection")
        for repeat, order in enumerate((pair, pair[::-1]), 1):
            add("holdout", name, repeat, order, task_digest=t["task_text_sha256"])
    return rows


def _number(value: Any, field: str) -> None:
    if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{field} must be a finite non-negative number")


def _validate(plan: list[Row], rows: list[Row]) -> list[Row]:
    """Pair first attempts only. A missing first trial cannot be replaced by a retry."""
    first = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("each observation must be an object")
        order, attempt = row.get("order"), row.get("attempt")
        if type(order) is not int or not 1 <= order <= len(plan) or type(attempt) is not int or attempt < 1:
            raise ValueError("invalid trial order or attempt")
        if (order, attempt) in seen:
            raise ValueError("duplicate trial attempt")
        seen.add((order, attempt))
        if any(row.get(k) != v or type(row[k]) is not type(v) for k, v in plan[order - 1].items()):
            raise ValueError(f"trial {order} does not match the scheduled task, arm or budget")
        if attempt > 1:
            continue
        for key in ("env_id", "task_digest", "instructions_digest", "tools_digest", "permissions_digest"):
            if not isinstance(row.get(key), str) or not re.fullmatch("[0-9a-f]{64}", row[key]):
                raise ValueError(f"missing or invalid {key}")
        if row.get("cache_state") not in ("cold", "warm", "return"):
            raise ValueError("unidentified cache state")
        if type(row.get("passed")) is not bool or (row.get("claimed_done") is not None
                                                   and type(row["claimed_done"]) is not bool):
            raise ValueError("expected a controller verdict and a boolean or null completion claim")
        _number(row.get("wall_ms"), "wall_ms")
        if row["passed"] and (not row["wall_ms"] or row["wall_ms"] > row["cap_s"] * 1000
                              or row.get("outcome") != "passed"):
            raise ValueError("a pass requires a successful trial within its budget")
        if row.get("outcome") not in ("passed", "failed", "timeout", "crash", "oom", "fallback"):
            raise ValueError("unknown outcome")
        if (row["outcome"] == "passed") != row["passed"]:
            raise ValueError("inconsistent outcome and verdict")
        if row["phase"] == "holdout" and row["passed"] and (
            row.get("target") != "green" or row.get("regression") != "green"
        ):
            raise ValueError("holdout pass requires both independent test suites")
        if row["phase"] == "return" and row.get("reloads") is not None:
            _number(row["reloads"], "reloads")
        if row.get("input_tokens") is not None:
            _number(row["input_tokens"], "input_tokens")
        first.append(row)
    return sorted(first, key=lambda row: row["order"])


def _comparable(base: Row, other: Row) -> bool:
    # Digests describe the fixed instructions and tool presentation, never the task text.
    for key in ("env_id", "permissions_digest", "cache_state", "task_digest"):
        if base[key] != other[key]:
            return False
    prompt_changed = base["instructions_digest"] != other["instructions_digest"]
    tools_changed = base["tools_digest"] != other["tools_digest"]
    return (prompt_changed == (other["arm"] in "BD")
            and tools_changed == (other["arm"] in "CD")
            and (not tools_changed or other.get("discovery_verified") is True))


def _false_done(row: Row) -> bool:
    return row.get("claimed_done") is True and not row["passed"]


def _summary(rows: list[Row]) -> Row:
    known = [r for r in rows if r.get("claimed_done") is not None]
    return {
        "attempts": len(rows),
        "passed": sum(r["passed"] for r in rows),
        "distinct_solved": sorted({r["task"] for r in rows if r["passed"]}),
        "false_completion": sum(map(_false_done, known)) if known else None,
        "unknown_claims": len(rows) - len(known),
        "outcomes": dict(Counter(r["outcome"] for r in rows)),
    }


def _choose(by_arm: dict[str, list[Row]]) -> str | None:
    base = by_arm["A"]
    # Compare time only on a shared set of wins. Do not reward a fast failure.
    winners = [i for i, row in enumerate(base) if row["passed"]]
    use_tokens = all(r.get("input_tokens") is not None for rows in by_arm.values() for r in rows)

    def rank(rows: list[Row]) -> tuple[int, float, float]:
        return (-sum(r["passed"] for r in rows),
                median(rows[i]["wall_ms"] for i in winners) if winners else 0,
                median(r["input_tokens"] for r in rows) if use_tokens else 0)

    eligible = [arm for arm, rows in by_arm.items() if all(rows[i]["passed"] for i in winners)
                and sum(map(_false_done, rows)) <= sum(map(_false_done, base))
                and all(r["outcome"] != "oom" for r in rows)]
    best = min(eligible, key=lambda arm: rank(by_arm[arm]), default="A")
    if rank(by_arm[best]) >= rank(base) or not any(r["passed"] for r in by_arm[best]):
        return None
    return best


def _confirm(base: list[Row], other: list[Row]) -> Row:
    pairs = list(zip(base[2:], other[2:], strict=True))
    gains = {b["task"] for a, b in pairs if b["passed"] and not a["passed"]}
    times = [b["wall_ms"] / a["wall_ms"] for a, b in pairs if a["passed"] and b["passed"]]
    blocked = []
    if any(a["passed"] and not b["passed"] for a, b in pairs):
        blocked.append("lost_pass")
    if any((_false_done(b) and not _false_done(a)) or b["outcome"] == "oom"
           for a, b in zip(base, other, strict=True)):
        blocked.append("new_false_completion_or_oom")
    if any(not a["passed"] or not b["passed"] or a.get("reloads") is None
           or b.get("reloads") is None or b["reloads"] > a["reloads"]
           for a, b in zip(base[:2], other[:2], strict=True)):
        blocked.append("return_failed_unmeasured_or_reloaded")
    if len(gains) < 2 and not (len(times) >= 4 and median(times) <= 0.85):
        blocked.append("insufficient_gain")
    return dict(holdout_pairs=len(pairs), new_tasks=sorted(gains), timed_pairs=len(times),
                excluded_failed_pairs=len(pairs) - len(times),
                median_time_ratio=median(times) if times else None, blockers=blocked,
                decision="hold" if blocked else "eligible_for_environment_review")


def compare(rows: list[Row], deferred: bool = False, candidate: str | None = None) -> Row:
    plan = schedule(deferred, candidate)
    first = _validate(plan, rows)
    arms = {item["arm"] for item in plan}
    by_arm = {arm: [r for r in first if r["arm"] == arm] for arm in sorted(arms)}
    result = dict(schema_version="local_machine_comparison/v1", decision="hold",
                  planned=len(plan), observed=len(first), retries_excluded=len(rows) - len(first),
                  missing=sorted(set(range(1, len(plan) + 1)) - {r["order"] for r in first}),
                  by_arm={arm: _summary(group) for arm, group in by_arm.items()})
    blockers = []
    if result["missing"]:
        blockers.append("missing_first_attempts")
    if len({r["env_id"] for r in first}) > 1:
        blockers.append("mixed_environments")
    if any(len({(r["instructions_digest"], r["tools_digest"], r["permissions_digest"])
                for r in group}) > 1 for group in by_arm.values()):
        blockers.append("changed_arm_configuration")
    if any(r.get("claimed_done") is None for r in first):
        blockers.append("unknown_completion_claim")
    if any(r["outcome"] == "fallback" or r.get("local_confirmed") is not True for r in first):
        blockers.append("nonlocal_or_unconfirmed")
    if any(r.get("comparable") is not True for r in first):
        blockers.append("exploratory_only")
    if candidate and any(r.get("held_out") is not True for r in first if r["phase"] == "holdout"):
        blockers.append("holdout_not_confirmed")
    if blockers:
        return dict(result, blockers=blockers)
    base = by_arm["A"]
    for arm, group in by_arm.items():
        if any(not _comparable(a, b) for a, b in zip(base, group, strict=True)):
            return dict(result, blockers=["unverified_conditions"])
    if deferred and not candidate:
        for a, b, c, d in zip(*(by_arm[key] for key in "ABCD"), strict=True):
            if b["instructions_digest"] != d["instructions_digest"] or c["tools_digest"] != d["tools_digest"]:
                return dict(result, blockers=["confounded_conditions"])
    if candidate:
        return dict(result, candidate=candidate, **_confirm(base, by_arm[candidate]))
    winner = _choose(by_arm)
    return dict(result, candidate=winner, decision="confirm" if winner else "keep_baseline", blockers=[])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("records", type=Path, nargs="?", help="First attempts and any retries in JSONL. Omit to plan.")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--deferred", action="store_true", help="Include verified deferred discovery arms C and D.")
    modes.add_argument("--candidate", choices=("B", "C", "D"), help="Plan or check return and held-out trials.")
    args = parser.parse_args()
    try:
        if args.records is None:
            result = {"status": "prepared_not_observed", "schedule": schedule(args.deferred, args.candidate)}
        else:
            with args.records.open(encoding="utf-8") as source:
                rows = [json.loads(line) for line in source if line.strip()]
            result = compare(rows, args.deferred, args.candidate)
    except (ValueError, OSError, OverflowError) as error:
        parser.error(str(error))
    print(json.dumps(result, sort_keys=True, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
