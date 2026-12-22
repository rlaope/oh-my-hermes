#!/usr/bin/env python3
"""Pareto front and keep/reject verdict over steering trials for omh-heretic.

Reads a JSON list of trials ({"trial", "behavior", "damage", "params"}), finds
the trials no other trial beats on both behavior and damage, recommends the best
behavior inside the damage budget, and says keep or reject against the baseline
behavior score and the minimum gain. Standard library only; no network.
"""
from __future__ import annotations

import argparse
import errno
import json
import math
import os
from pathlib import Path
import sys

SCHEMA_VERSION = "heretic_pareto/v1"


def reject_constant(name: str) -> float:
    raise ValueError(f"non-finite number {name} is not allowed")


def finite(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number")
    return float(value)


def load_trials(path: str) -> list[dict[str, object]]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=reject_constant)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"{path}: not valid JSON ({exc})") from exc
    if not isinstance(data, list) or not data:
        raise ValueError(f"{path}: expected a non-empty JSON list of trials")
    trials, seen = [], set()
    for index, row in enumerate(data):
        if not isinstance(row, dict):
            raise ValueError(f"{path}: trial #{index} must be an object")
        tid = row.get("trial")
        if isinstance(tid, bool) or not isinstance(tid, (str, int)) or tid == "":
            raise ValueError(f"{path}: trial #{index}: 'trial' must be a non-empty string or an integer")
        if tid in seen:
            raise ValueError(f"{path}: duplicate trial {tid!r}")
        seen.add(tid)
        params = row.get("params", {})
        if not isinstance(params, dict):
            raise ValueError(f"{path}: trial {tid!r}: 'params' must be an object")
        trials.append({
            "trial": tid,
            "behavior": finite(row.get("behavior"), f"trial {tid!r} behavior"),
            "damage": finite(row.get("damage"), f"trial {tid!r} damage"),
            "params": params,
        })
    return trials


def better_or_equal(a: dict, b: dict, direction: str) -> tuple[bool, bool]:
    """(a is no worse than b on both axes, a is strictly better on at least one)."""
    if direction == "min":
        beh_ge, beh_gt = a["behavior"] <= b["behavior"], a["behavior"] < b["behavior"]
    else:
        beh_ge, beh_gt = a["behavior"] >= b["behavior"], a["behavior"] > b["behavior"]
    dmg_ge, dmg_gt = a["damage"] <= b["damage"], a["damage"] < b["damage"]
    return beh_ge and dmg_ge, beh_gt or dmg_gt


def pareto_front(trials: list[dict], direction: str) -> list[dict]:
    front = []
    for t in trials:
        dominated = False
        for other in trials:
            if other is t:
                continue
            no_worse, strictly = better_or_equal(other, t, direction)
            if no_worse and strictly:
                dominated = True
                break
        if not dominated:
            front.append(t)
    return sorted(front, key=lambda t: (t["damage"], t["behavior"] if direction == "min" else -t["behavior"]))


GAIN_TOLERANCE = 1e-9


def gain_of(behavior: float, baseline: float, direction: str) -> float:
    return baseline - behavior if direction == "min" else behavior - baseline


def pick(trials: list[dict], *, direction: str, damage_budget: float, baseline_behavior: float, min_gain: float) -> dict:
    front = pareto_front(trials, direction)
    within = [t for t in trials if t["damage"] <= damage_budget]
    report: dict[str, object] = {
        "schema": SCHEMA_VERSION,
        "behavior_direction": direction,
        "damage_budget": damage_budget,
        "baseline_behavior": baseline_behavior,
        "min_gain": min_gain,
        "trial_count": len(trials),
        "within_budget_count": len(within),
        "pareto_front": front,
        "recommended": None,
        "gain": None,
    }
    if not within:
        report["verdict"] = "reject"
        report["reason"] = f"no trial has damage within the budget {damage_budget:g}"
        return report
    sign = 1.0 if direction == "min" else -1.0
    best = min(within, key=lambda t: (sign * t["behavior"], t["damage"]))
    gain = gain_of(best["behavior"], baseline_behavior, direction)
    report["recommended"] = best
    report["gain"] = round(gain, 9)
    # Scores are decimal fractions, so a gain equal to min-gain can come out a
    # few ulps short (0.42 - 0.32 = 0.09999999999999998). Compare with a small
    # tolerance so the boundary counts as reaching min-gain.
    if gain < min_gain - GAIN_TOLERANCE:
        report["verdict"] = "reject"
        report["reason"] = f"gain {gain:g} over baseline {baseline_behavior:g} is below min-gain {min_gain:g}"
    else:
        report["verdict"] = "keep"
        report["reason"] = (f"trial {best['trial']!r} gains {gain:g} over baseline {baseline_behavior:g} "
                            f"(min-gain {min_gain:g}) with damage {best['damage']:g} <= budget {damage_budget:g}")
    return report


def render_text(report: dict) -> str:
    lines = [f"trials: {report['trial_count']}, within damage budget {report['damage_budget']:g}: {report['within_budget_count']}",
             f"pareto front ({len(report['pareto_front'])}, behavior {report['behavior_direction']}, damage min):"]
    for t in report["pareto_front"]:
        lines.append(f"  trial {t['trial']}: behavior {t['behavior']:g}, damage {t['damage']:g}")
    rec = report["recommended"]
    lines.append("recommended: none" if rec is None else
                 f"recommended: trial {rec['trial']} (behavior {rec['behavior']:g}, damage {rec['damage']:g}, gain {report['gain']:g})")
    lines.append(f"verdict: {report['verdict']} - {report['reason']}")
    return "\n".join(lines) + "\n"


def system_alias(part: Path) -> bool:
    # macOS ships /etc, /tmp and /var as links into /private; trust exactly those.
    if sys.platform != "darwin" or part.parent != Path("/") or part.name not in ("etc", "tmp", "var"):
        return False
    try:
        return os.readlink(part) in ("private/" + part.name, "/private/" + part.name)
    except OSError:
        return False


def is_link(part: Path) -> bool:
    try:
        os.lstat(part)
    except OSError as exc:
        if exc.errno not in (errno.ENOENT, errno.ENOTDIR):
            raise ValueError(f"path could not be checked: {exc.strerror}") from exc
    return part.is_symlink()


def check_out(value: str) -> Path:
    path = Path(os.path.abspath(value))
    if any(is_link(part) and not system_alias(part) for part in (path, *path.parents)):
        raise ValueError(f"--out refuses a symlink in the path: {value}")
    if os.path.lexists(path):
        raise ValueError(f"--out must be a new file; it already exists: {value}")
    if not path.parent.is_dir():
        raise ValueError(f"--out parent directory does not exist: {path.parent}")
    return path


def write_new(path: Path, text: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Pareto front over steering trials (behavior vs damage) and a keep/reject verdict "
        "against the baseline behavior score. Offline, standard library only.",
    )
    parser.add_argument("trials", help="JSON file: list of {\"trial\", \"behavior\", \"damage\", \"params\"}")
    parser.add_argument("--behavior-direction", required=True, choices=("min", "max"),
                        help="whether a lower (min) or higher (max) behavior score is better")
    parser.add_argument("--damage-budget", required=True, type=float, help="largest acceptable damage (e.g. KL divergence)")
    parser.add_argument("--baseline-behavior", required=True, type=float, help="behavior score of the unmodified model")
    parser.add_argument("--min-gain", required=True, type=float, help="smallest behavior improvement over baseline worth keeping")
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")
    parser.add_argument("--out", help="write the report to this NEW file (existing files and symlinks are refused)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        budget = finite(args.damage_budget, "--damage-budget")
        if budget < 0:
            raise ValueError("--damage-budget must be >= 0")
        baseline = finite(args.baseline_behavior, "--baseline-behavior")
        min_gain = finite(args.min_gain, "--min-gain")
        out = check_out(args.out) if args.out else None
        report = pick(load_trials(args.trials), direction=args.behavior_direction, damage_budget=budget,
                      baseline_behavior=baseline, min_gain=min_gain)
        text = json.dumps(report, indent=2, sort_keys=True) + "\n" if args.json else render_text(report)
        if out is None:
            sys.stdout.write(text)
        else:
            write_new(out, text)
    except (OSError, ValueError) as exc:
        print(f"pareto_pick: error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
