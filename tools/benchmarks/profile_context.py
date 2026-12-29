"""Compare local discovery without loading any skill or running a model.

Set PYTHONPATH to the target tree and its tests, run this same file with
python3 -P for each tree. The fixed corpus comes from the candidate checkout.
For older trees unsupported preferences remain absent. Do not interpret
the in-sample routing diagnostic as evidence of model outcomes.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import inspect
import json
from pathlib import Path
import platform
from statistics import median
from time import perf_counter_ns

from test_work_resume import WorkResumeTest, _state_db
from omh.plugin_bundle.omh import skill_shortlist as index, work_resume
from omh.plugin_bundle.omh.awareness import awareness_route_hint
from omh.plugin_bundle.omh.hooks.llm_hooks import _decided_workflows, _rendered_route_hint
from omh.plugin_bundle.omh.persistent import Persistent
from omh.plugin_bundle.omh.todo_store import build_todo_record, todo_path, write_todo

ROOT = Path(__file__).resolve().parents[2]
PINS = "spend-gate,inference-serving,mobile-pair"


def suggestions() -> dict:
    cases = json.loads((ROOT / "benchmarks/skill-lift/v1/corpus/tasks.json").read_text(encoding="utf-8"))["tasks"]
    supported = "suggestions" in inspect.signature(index.skill_candidates_for_turn).parameters
    installed = index.catalog_skill_names()
    rows = []
    for case in cases:
        text = case["prompt"]
        hint = awareness_route_hint(text)
        decisions = _decided_workflows(_rendered_route_hint(hint, installed, delegated=False))
        target = index.catalog_skill_label(case["skill"])
        row = {"id": case["id"], "kind": case["kind"], "target": target}
        for preference in ("", PINS):
            options = {"suggestions": preference} if supported else {}
            choices = index.skill_candidates_for_turn(
                text, route_hint_payload=hint, installed=installed, decided_workflows=decisions, **options,
            )
            row["preferred" if preference else "default"] = [label for label, _ in choices]
        rows.append(row)
    return {"pins": PINS, "supported": supported, "rows": rows}


def recovery(surface: str, mode: str) -> dict:
    """A less recent match, a newer branch or clone, and excluded sessions."""
    case = WorkResumeTest()
    case.setUp()
    try:
        here = {"source": surface, "git_repo_root": "/team/worker", "git_branch": "main"}
        rows = [{"id": name, **here} for name in ("caller", "matching", "other")]
        if mode in ("branch", "paused", "waiting"):
            rows[-1]["git_branch"] = "experiment"
        else:
            rows[-1]["git_repo_root"] = "/another/worker"
        rows.extend([{"id": "room", "source": "slack", "chat_type": "channel", "user_id": "bob"},
                     {"id": "archived", **here, "archived": 1},
                     {"id": "delegate", **here, "model_config": '{"_delegate_from":"parent"}'}])
        _state_db(case.hermes, rows)
        now = datetime.now(timezone.utc)
        plan_root = todo_path(case.omh, "matching").parent
        plan_root.mkdir(parents=True)
        # A profile sharing this OMH home owns the extra records. They have
        # no session here. Snapshot setup is outside the discovery timer.
        for name in ["matching", "other", "room", "archived", "delegate", *(f"foreign-{n}" for n in range(64))]:
            record = build_todo_record(name, [{"text": name, "state": "active"}], source="omh_todo",
                                       session_ref=name, plan_stage="awaiting_acceptance"
                                       if mode == "waiting" and name == "matching" else "")
            age = 600 if name == "matching" else 60
            record["updated_at"] = (now - timedelta(seconds=age)).isoformat()
            if name.startswith("foreign-"):
                todo_path(case.omh, name).write_text(json.dumps(record), encoding="utf-8")
            else:
                write_todo(case.omh, record, hermes_home=case.hermes)
        if mode in ("active", "paused", "stopped"):
            controller = Persistent(case.omh, case.hermes, "matching", clock=lambda: now.timestamp() - 600)
            if not controller.command("start", "Monitor the fixture"):
                raise RuntimeError("Fixture was not admitted")
            if mode != "active":
                controller.command("stop" if mode == "stopped" else "pause")
            if controller.state != mode:
                raise RuntimeError("Unexpected goal state")
        def snapshot():
            return {p: p.read_bytes() for p in (case.omh / "runtime").rglob("*.json")}

        require = "require_binding" in inspect.signature(work_resume.read_work_resume).parameters
        options = {"require_binding": True} if require else {}
        before = snapshot()
        start = perf_counter_ns()
        result = work_resume.read_work_resume(case.omh, case.hermes, "caller", **options)
        elapsed = (perf_counter_ns() - start) / 1e6
        work = result["work"]
        if result["status"] != "found" or len(work) != 2:
            raise RuntimeError("Expected two in-scope session plans")
        matched = next(item for item in work if item["plan"]["title"] == "matching")
        return {"surface": surface, "mode": mode, "ms": elapsed,
                "preferred": work[0] is matched, "unchanged": snapshot() == before,
                "isolated": {item["plan"]["title"] for item in work} == {"matching", "other"},
                "state": matched.get("goal_state"), "choice": matched.get("next_choice")}
    finally:
        case.doCleanups()


def main() -> None:
    recovery("cli", "clone")
    rows = [recovery(surface, mode) for surface in ("tui", "cli", "desktop", "acp")
            for mode in ("clone", "branch", "active", "paused", "stopped", "waiting")]
    print(json.dumps({"python": platform.python_version(), "suggestions": suggestions(),
                      "read_median_ms": median(row["ms"] for row in rows), "recovery": rows}, indent=2))


if __name__ == "__main__":
    main()
