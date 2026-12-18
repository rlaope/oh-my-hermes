"""Profile-local, bounded history of observations, never a transcript or task queue."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import re
from typing import Any

from ..system.local_store import atomic_write_json, file_lock, is_directory_link
from ..plugin_bundle.omh.iso_datetime import strict_fromisoformat
from .self_check import Row, check_bounds, read_input

_HISTORY = "omh_self_check_history/v1"
_LIMIT = 90


def _prior(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    data = read_input(path)
    if not isinstance(data, dict) or set(data) != {"schema_version", "runs"} or data.get("schema_version") != _HISTORY:
        raise ValueError("Invalid self-check history")
    runs = data.get("runs")
    if not isinstance(runs, list) or len(runs) > _LIMIT:
        raise ValueError("Invalid self-check runs")
    for run in runs:
        if (not isinstance(run, dict) or set(run) != {"checks", "seed", "trials", "platform", "observed_at", "omh_version"}
                or not isinstance(run["checks"], dict) or len(run["checks"]) > 64
                or not isinstance(run["observed_at"], str) or not run["observed_at"].endswith("Z")
                or not re.fullmatch(r"[A-Za-z0-9._+-]{1,64}", run["omh_version"])
                or not re.fullmatch(r"[a-z0-9_-]{1,64}", run["platform"])):
            raise ValueError("Invalid self-check history entry")
        strict_fromisoformat(run["observed_at"])
        check_bounds(run["seed"], run["trials"])
        for key, value in run["checks"].items():
            if not re.fullmatch(r"[a-z0-9_-]{1,64}", key) or not isinstance(value, str) or not re.fullmatch(
                r"(?:passed|(?:reproduced|unstable|suspect|unobserved):[a-f0-9]{20})", value
            ):
                raise ValueError("Invalid observation in self-check history")
    return runs


def record(report: Row, *, omh_home: Path, hermes_home: Path) -> None:
    """Compare observed windows, never sum overlapping samples or infer repair from missing data."""
    root = omh_home / "self-check"
    profile = sha256(str(hermes_home.resolve()).encode()).hexdigest()[:24]
    path = root / f"{profile}.json"
    for item in (root, path, root / f".{path.name}.lock"):
        if is_directory_link(item) or (item != root and item.exists() and (
            not item.is_file() or item.stat().st_nlink != 1
        )):
            raise ValueError("Unsafe self-check history path")
    with file_lock(path, private=True) as lock:
        if not lock["enforced"]:
            raise ValueError("Self-check history requires a file lock")
        runs = _prior(path)
        checks = {}
        for row in report["scenarios"] + report["signals"]:
            if row["status"] == "excluded":
                continue
            rule = row["rule"]
            key = row["status"]
            if "fingerprint" in row:
                key += ":" + row["fingerprint"]
            checks[rule] = key
            previous = [run["checks"][rule] for run in runs if rule in run["checks"]]
            if row["status"] == "unobserved":
                row["coverage_lost"] = any(not entry.startswith("unobserved:") for entry in previous)
            else:
                previous = [entry for entry in previous if not entry.startswith("unobserved:")]
            if key != "passed":
                row["occurrence"] = (
                    "continuing" if previous and previous[-1] == key else
                    "recurring" if key in previous else "new"
                )
                row["matching_windows"] = 1 + previous[-(_LIMIT - 1):].count(key)
        summary = {name: report[name] for name in ("observed_at", "omh_version", "platform", "seed", "trials")}
        runs.append({**summary, "checks": checks})
        if any(row["status"] == "reproduced" for row in report["scenarios"]):
            # The opt-in cron path otherwise emits text only. Retain a replayable
            # synthetic receipt without any real-session observations or titles.
            failure = root / f"{profile}.last-failure.json"
            if is_directory_link(failure) or (failure.exists() and not failure.is_file()):
                raise ValueError("Unsafe failure receipt path")
            receipt = {name: report[name] for name in (
                "schema_version", "observed_at", "omh_version", "commit_sha", "dirty_status",
                "platform", "seed", "trials", "synthetic_status", "scenarios",
            )}
            atomic_write_json(failure, receipt, private=True)
        atomic_write_json(path, {"schema_version": _HISTORY, "runs": runs[-_LIMIT:]}, private=True)
    report["recorded_windows"] = min(len(runs), _LIMIT)
