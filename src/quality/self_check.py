"""Exercise installed OMH contracts and keep real-world symptoms separate from reproductions."""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import sys
from typing import Any

from ..maintenance.build_identity import probe_build_identity
from ..system.local_store import utc_now
from ..version import __version__
from .self_check_scenarios import SCENARIO_RULES, check_bounds, run_scenarios
from .self_check_signals import SIGNAL_RULES, collect_signals

SCHEMA = "omh_self_check/v1"
Row = dict[str, Any]
_CODE = re.compile(r"[a-zA-Z0-9_-]{1,64}")
_EXCLUSIONS = {"user_cancel", "policy_block", "provider_failure"}


def read_input(path: Path, *, limit: int = 2_000_000) -> Any:
    if not path.is_file() or path.is_symlink():
        raise ValueError("Expected a regular local file")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Self-check input exceeds the size bound")
    return json.loads(data.decode("utf-8"))


def _code(value: Any) -> str:
    if not isinstance(value, str) or not _CODE.fullmatch(value):
        raise ValueError("Unexpected self-check code")
    return value


def _key(row: Row) -> str:
    # Exclude time, platform, version, account and sample size from symptom identity.
    fields = (SCHEMA, row["rule"], row["expected"], row["actual"])
    return sha256(json.dumps(fields).encode()).hexdigest()[:20]


def _rows(raw: list[Row], *, field: bool = False) -> dict[str, Row]:
    required = set(SIGNAL_RULES if field else SCENARIO_RULES)
    statuses = {"passed", "unobserved", "suspect" if field else "failed"}
    rows: dict[str, Row] = {}
    for item in raw:
        rule = _code(item["rule"])
        status = _code(item["status"])
        if rule in rows or not (
            (rule in required and status in statuses)
            or (field and rule in _EXCLUSIONS and status == "excluded")
        ):
            raise ValueError("Invalid self-check observation")
        row = dict(rule=rule, status=status, expected=_code(item["expected"]), actual=_code(item["actual"]))
        if field:
            count = item["count"]
            if type(count) is not int or count < 0:
                raise ValueError("Invalid observation count")
            row["count"] = count
        else:
            steps = item["steps"]
            if not isinstance(steps, list) or len(steps) > 32:
                raise ValueError("Invalid scenario trace")
            row["steps"] = [_code(step) for step in steps]
        rows[rule] = row
    for rule in sorted(required - rows.keys()):
        rows[rule] = dict(rule=rule, status="unobserved", expected="observation", actual="missing")
    return rows


def _run(seed: int, trials: int) -> dict[str, Row]:
    try:
        return _rows(run_scenarios(seed=seed, trials=trials))
    except (OSError, sqlite3.Error, ValueError, RuntimeError, KeyError, TypeError, AssertionError):
        # A broken runner cannot prove a product defect. Never publish its exception text.
        return _rows([])


def replay_target(report: Any) -> tuple[int, int, dict[str, str]]:
    """Read only bounded reproduction parameters. No commands, paths or code from a report."""
    if not isinstance(report, dict) or report.get("schema_version") != SCHEMA:
        raise ValueError("Expected an OMH self-check report")
    seed, trials = report.get("seed"), report.get("trials")
    check_bounds(seed, trials)
    targets = {}
    rows = report.get("scenarios")
    if not isinstance(rows, list):
        raise ValueError("Expected synthetic observations")
    for row in rows:
        if not isinstance(row, dict) or row.get("rule") not in SCENARIO_RULES:
            raise ValueError("Unknown synthetic rule")
        rule = row["rule"]
        if rule in targets or not isinstance(row.get("expected"), str):
            raise ValueError("Malformed reproduction target")
        if row.get("status") == "reproduced":
            targets[rule] = _code(row["expected"])
    if not targets:
        raise ValueError("Replay requires a previously reproduced synthetic failure")
    return seed, trials, targets


def observe(*, seed: int, trials: int, homes: tuple[Path, Path] | None = None,
            replay: dict[str, str] | None = None) -> Row:
    check_bounds(seed, trials)
    first = _run(seed, trials)
    repeat = _run(seed, trials) if replay or any(r["status"] == "failed" for r in first.values()) else None
    for rule, row in first.items():
        if repeat is not None and row != repeat[rule]:
            row["status"] = "unstable"
            row["second_actual"] = repeat[rule]["actual"]
        elif row["status"] == "failed":
            row["status"] = "reproduced"
        if replay and rule in replay:
            row["replay"] = (
                "contract_changed" if replay[rule] != row["expected"] else
                "passed_twice" if row["status"] == "passed" else row["status"]
            )
    signals = {}
    if homes:
        signals = _rows(collect_signals(hermes_home=homes[0], omh_home=homes[1]), field=True)
    for row in [*first.values(), *signals.values()]:
        if row["status"] in {"reproduced", "unstable", "suspect", "unobserved"}:
            row["fingerprint"] = _key(row)
    incomplete = any(
        r["status"] in {"unobserved", "unstable"} or r.get("replay") == "contract_changed"
        for r in first.values()
    )
    reproduced = any(r["status"] == "reproduced" for r in first.values())
    identity = probe_build_identity()
    return {
        "commit_sha": identity["commit_sha"], "dirty_status": identity["dirty_status"],
        "schema_version": SCHEMA, "observed_at": utc_now(), "omh_version": __version__,
        "platform": sys.platform, "seed": seed, "trials": trials,
        "synthetic_status": "incomplete" if incomplete else "reproduced" if reproduced else "passed",
        "scenarios": list(first.values()), "signals": list(signals.values()),
        "field_status": (
            "not_requested" if not homes else
            "partial" if any(r["status"] == "unobserved" for r in signals.values()) else "observed"
        ),
    }
