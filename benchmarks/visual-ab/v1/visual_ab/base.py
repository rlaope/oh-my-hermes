"""Paths, schema names and the helpers borrowed from sibling lanes.

The JSON and digest rules come from `live-model-tools/v1` and the rate shape
from `src/quality/reported_rate.py`. Both are loaded under names of this lane's
own, so importing it never shadows a module another benchmark loads by name.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Any

LANE = Path(__file__).resolve().parents[1]
REPO = LANE.parents[2]

ARMS = ("none", "current", "new")
TIERS = ("strong", "cheap")
#: Names no agent under test, judge or owner may see next to a piece of work.
#: The product's own name is absent on purpose: one task is a film about it.
ARM_MARKS = ("visual-ab", "visual_ab", "without_skill", "with_skill", "baseline arm", "candidate arm")


class BenchError(Exception):
    """A refusal or failure the command line prints as one sentence."""


def _load(name: str, path: Path) -> ModuleType:
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_common = _load("visual_ab_shared_common", REPO / "benchmarks/live-model-tools/v1/lib/common.py")
_rates = _load("visual_ab_reported_rate", REPO / "src/quality/reported_rate.py")

load_object = _common.load_object
write_json = _common.write_json
file_digest = _common.file_digest
tree_digest = _common.tree_digest
digest = _common.digest
safe_relative = _common.safe_relative
reported_rate = _rates.reported_rate


def write_once(path: Path, value: Any) -> None:
    """Write JSON through a temporary name, so a crash never leaves half a record."""
    scratch = path.with_name(path.name + ".part")
    write_json(scratch, value)
    scratch.replace(path)


def show(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


class Root:
    """One benchmark run's directory, outside the repository."""

    def __init__(self, path: Path) -> None:
        self.path = path.expanduser().resolve()
        self.plan_file = self.path / "plan.json"
        self.skills = self.path / "skills"
        self.fixtures = self.path / "fixtures"
        self.checkers = self.path / "checkers"
        self.runs = self.path / "runs"
        self.collected = self.path / "collected"
        self.judging = self.path / "judging"
        self.owner_page = self.path / "owner-page"
        self.suspects = self.path / "suspects"

    def plan(self) -> dict[str, Any]:
        if not self.plan_file.is_file():
            raise BenchError(f"no plan at {self.plan_file}; run `bench.py plan` first")
        return load_object(self.plan_file)

    def record(self, slot_id: str) -> dict[str, Any] | None:
        """The final record of one run, or None while it is pending."""
        path = self.runs / slot_id / "run.json"
        return load_object(path) if path.is_file() else None

    def result(self, slot_id: str) -> dict[str, Any] | None:
        path = self.collected / slot_id / "result.json"
        return load_object(path) if path.is_file() else None


def refuse_root(path: Path) -> None:
    """The agent sees its own working path, so the path must say nothing."""
    text = str(path).lower()
    if path == REPO or REPO in path.parents:
        raise BenchError("--root must be outside this repository: the agent under test must not reach it")
    home = Path.home().resolve()
    if path == home or home in path.parents:
        raise BenchError("--root must be outside your home directory: the runs deny every read there. Use /private/tmp/<plain name>, for example")
    for mark in ("skill", "bench", "visual-ab", "omh", "hermes", "baseline", "candidate"):
        if mark in text:
            raise BenchError(f"--root contains {mark!r}, which the agent would see in its working path; use a plain name")
