"""Call ordering uses observed returns. A turn never gains a worker or an authority."""
from __future__ import annotations

import copy
from pathlib import Path
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from _delegation_state import PARENT, homes  # noqa: E402
from omh.plugin_bundle.omh import dag_core, dag_run  # noqa: E402
from omh.plugin_bundle.omh.tools import dag_tool  # noqa: E402
from test_dag_tool import call, node, slots_table  # noqa: E402


def graph() -> list[dict]:
    return [node("a", scope=("a.py",)), node("b", scope=("b.py",)), node("c", scope=("c.py",)),
            node("d", scope=("d.py",), depends_on=("c",)),
            node("e", scope=("e.py",), depends_on=("d",)),
            node("v", depends_on=("a", "b", "e"), role="verify")]


def history(home: Path, *, workspace: str = "/repo") -> list[dict]:
    dag_run.session_dir(home, PARENT).mkdir(parents=True, exist_ok=True)
    children = []
    for i in range(3):
        run = f"history-{i}"
        saved = dag_run.new_record(PARENT, run, "", "", graph(), 1)
        saved["workspace_root"] = workspace
        for start, n in enumerate(saved["nodes"], start=2):
            n["attempts"].append({"n": 1, "handed_out_at": start, "settled_at": start + 20,
                                  "outcome": "accepted"})
            children.append({"dag": {"run": run, "node": n["id"]}, "subagent_id": f"{run}-{n['id']}",
                             "observed_route": {"backend": "default", "provider": "p", "model": "m",
                                                "reasoning_effort": "high"},
                             "started_at": start + 1, "stop": {"observed_at": start + 5, "status": "completed"}})
        dag_run.write_run(dag_run.record_path(home, PARENT, run), saved)
    return children


def dispatch(home: Path, children: list[dict], mode: str, *, now: int = 100, free: int = 2, per_call: int = 1,
             **options) -> tuple[list[list[str]], list[str], dict]:
    record = dag_run.new_record(PARENT, "goal", "", "", graph(), 90)
    record["workspace_root"] = "/repo"
    report = {}
    options.setdefault("duration_routes", {"quick": ("p", "m", "high")})
    calls, held = dag_run.calls_for(
        record, dag_run.derive(record, children, now), free_slots=free, per_call=per_call, omh_home=home,
        now=now, limits=dag_run.Limits(schedule=mode), children=children, scheduling=report, **options)
    return [group["nodes"] for group in calls], held, report


class SchedulingTests(unittest.TestCase):
    def test_weighted_remaining_paths_include_the_heavier_branch_once(self) -> None:
        self.assertEqual(dag_core.remaining_seconds(
            dict(a=1, b=3, c=8, d=1, e=1), dict(a=[], b=["a"], c=["a"], d=["b"], e=["d", "c"])),
            dict(a=10, b=5, c=9, d=2, e=1))
        self.assertEqual(dag_core.remaining_seconds(dict(a=1), dict(a=["a"])), {})

    def test_default_skips_history_and_shadow_does_not_change_baseline(self) -> None:
        with homes() as home:
            children = history(home.omh)
            with patch.object(dag_run, "session_runs", side_effect=AssertionError):
                self.assertEqual(dispatch(home.omh, children, "off"), ([["a"], ["b"]], ["c"], {}))
            calls, held, report = dispatch(home.omh, children, "shadow")
            self.assertEqual((calls, held), ([["a"], ["b"]], ["c"]))
            self.assertEqual(report["remaining_s"], {"a": 8, "b": 8, "c": 16})
            self.assertFalse(report["applied"])
            self.assertEqual(report["proposed"], [["c"], ["a"], ["b"]])
            calls, held, report = dispatch(home.omh, children, "duration")
            self.assertEqual((calls, held), ([["c"], ["a"]], ["b"]))
            self.assertTrue(report["applied"])

    def test_unobserved_unstable_wrong_workspace_or_model_keep_order(self) -> None:
        with homes() as home:
            children = history(home.omh)
            unstable = copy.deepcopy(children)
            unstable[-1]["stop"]["observed_at"] += 8
            for partial in ([], children[:-1], unstable, [children[0]] * 20):
                self.assertEqual(dispatch(home.omh, partial, "duration")[2]["reason"],
                                 "insufficient_or_variable_history")
            self.assertFalse(dispatch(home.omh, children, "duration", backend={"backend": "omh"})[2]["applied"])
            history(home.omh, workspace="/other")
            self.assertFalse(dispatch(home.omh, children, "duration")[2]["applied"])

    def test_age_and_eligibility_and_grouping(self) -> None:
        with homes() as home:
            children = history(home.omh)
            self.assertEqual(dispatch(home.omh, children, "duration", now=300)[0], [["a"], ["b"]])
            self.assertEqual(dispatch(home.omh, children, "duration", free=1, per_call=2)[:2],
                             ([["c"]], ["a", "b"]))
            self.assertEqual(dispatch(home.omh, children, "duration", skip=["c"], free=1)[:2], ([["a"]], ["b"]))
            self.assertEqual(dispatch(home.omh, children, "duration", task_budget=1)[:2], ([["a"]], ["b", "c"]))
            self.assertEqual(dispatch(home.omh, children, "duration", together=True)[0], [["a"], ["b"]])
            self.assertEqual(dispatch(home.omh, children, "duration", free=0)[:2], ([], ["a", "b", "c"]))

    def test_profile_config_and_tool_surface(self) -> None:
        with homes() as home:
            slots_table(home)
            config = ("delegation:\n  max_concurrent_children: 1\nplugins:\n  entries:\n    omh:\n"
                      "      settings:\n        dag_schedule: ")
            home.hermes.joinpath("config.yaml").write_text(config + "surprise\n", encoding="utf-8")
            self.assertEqual(dag_tool.dag_limits(home.hermes), (dag_run.DEFAULT_LIMITS, ("dag_schedule",)))
            home.hermes.joinpath("config.yaml").write_text(config + "shadow\n", encoding="utf-8")
            result = call(action="define", run="goal", nodes=graph())
            self.assertEqual(result["scheduling"]["reason"], "insufficient_or_variable_history")
            self.assertEqual(result["held_for_slots"], ["b", "c"])


    def test_define_can_use_prior_bound_children_without_adopting_them(self) -> None:
        with homes() as home:
            slots_table(home)
            # Define persists the canonical workspace, including the drive on Windows.
            workspace = home.omh.parent
            ledger = history(home.omh, workspace=str(workspace.resolve()))
            home.hermes.joinpath("config.yaml").write_text(
                "delegation:\n  max_concurrent_children: 1\nplugins:\n  entries:\n    omh:\n"
                "      settings:\n        dag_schedule: duration\n", encoding="utf-8")
            with patch.object(dag_tool, "_children", return_value=ledger), \
                    patch.object(dag_tool, "_workspace_root", return_value=str(workspace)), \
                    patch.object(dag_tool, "_duration_routes", return_value={"quick": ("p", "m", "high")}):
                result = call(action="define", run="goal", nodes=graph())
            self.assertTrue(result["scheduling"]["applied"])
            self.assertEqual(result["calls"][0]["nodes"], ["c"])
            self.assertEqual(result["held_for_slots"], ["a", "b"])

    def test_same_backend_model_provider_effort_and_fallback_must_match(self) -> None:
        with homes() as home:
            children = history(home.omh)
            for route in (("q", "m", "high"), ("p", "new", "high"), ("p", "m", "low"), None):
                routes = {"quick": route} if route else {}
                calls, _, report = dispatch(home.omh, children, "duration", duration_routes=routes)
                self.assertFalse(report["applied"])
                self.assertEqual(calls, [["a"], ["b"]])
            for child in children:
                child["observed_route"]["fallback_activated"] = True
            self.assertFalse(dispatch(home.omh, children, "duration")[2]["applied"])

    def test_default_child_needs_a_matching_recorded_route_and_provider_snapshot(self) -> None:
        child = {"route": {"wire_model": "old", "reasoning_effort": "high"}}
        self.assertIsNone(dag_run._child_duration_route(child, {}))
        attempt = {"duration_route": ["p", "old", "high"]}
        self.assertEqual(dag_run._child_duration_route(child, attempt), ("p", "old", "high"))
        child["route"]["wire_model"] = "new"
        self.assertIsNone(dag_run._child_duration_route(child, attempt))
