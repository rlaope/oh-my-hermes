"""Run state parity: one dag run record, the same state word in OMH and in omher.

Two halves. The first drives the real `omh_dag` handler, the real pause and resume and the real ledger, and asks OMH's
saved-run list (`list_dag_history`, what the TUI's Runs shows) and the omher bridge's `dag_to_run` (what omher's Plans
tab shows) about the record on disk after every step. The second builds one record per state through OMH's engine and
writes them, with OMH's word and the bridge's run, as `apps/omher/src/lib/__fixtures__/dag-states.json`; omher's
`runState.test.tsx` feeds each record to the page's own `fromDag`. The fixture is pinned here byte for byte, so a change
on any of the three sides fails a test.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import unittest

import _load_local_omh  # noqa: F401

from _delegation_state import PARENT, homes  # noqa: E402
from omh.plugin_bundle.omh import dag_run  # noqa: E402
from omh.plugin_bundle.omh.delegation_graph import list_dag_history  # noqa: E402
from test_dag_pause import (  # noqa: E402
    RUN,
    PauseTestCase,
    at,
    child,
    open_run,
    pause,
    record_of,
    resume,
    stopped,
)
from test_dag_repair_budget_and_continuation import _prompt  # noqa: E402
from test_dag_tool import handoff, node  # noqa: E402
from test_omher_criteria_parity import ROOT, _bridge  # noqa: E402

FIXTURE = ROOT / "apps" / "omher" / "src" / "lib" / "__fixtures__" / "dag-states.json"
BUILD = node("build", scope=("src/api.py",))
OTHER = node("other", scope=("src/other.py",))
CHECK = node("check", depends_on=("build",), role="verify")


class SavedRunStateParity(PauseTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bridge = _bridge()

    def said(self, home, moment: float) -> str:
        """The one word both sides say for the run as it is on disk, asserted equal."""
        listed = list_dag_history(home.omh, home.hermes, PARENT, now=moment)
        self.assertEqual((listed["status"], len(listed["runs"])), ("ok", 1), listed)
        run = self.bridge.dag_to_run(record_of(home), "kami")
        self.assertEqual(run["state"], listed["runs"][0]["state"])
        self.assertEqual("ended" in run, run["state"] in dag_run.FINISHED_STATES, run)
        return run["state"]

    def test_a_pause_reads_paused_before_and_after_its_children_stop_and_running_once_resumed(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            self.assertEqual(self.said(home, self.t0 + 7), "running")
            pause(home, self.t0 + 10)
            self.assertEqual(self.said(home, self.t0 + 11), "paused")
            for node_id in ("b", "c"):
                stopped(home, node_id, "interrupted", self.t0 + 12)
            self.assertEqual(self.said(home, self.t0 + 13), "paused")
            resume(home, self.t0 + 20)
            self.assertEqual(self.said(home, self.t0 + 21), "running")
            # the two stopped nodes wait to go out again: neither is at work
            run = self.bridge.dag_to_run(record_of(home), "kami")
            self.assertEqual({n["id"]: n["state"] for n in run["nodes"]},
                             {"a": "done", "b": "waiting", "c": "waiting", "verify": "waiting"})
            at(self.t0 + 22, action="ready", run=RUN)
            for node_id in ("b", "c"):
                child(home, node_id, self.t0 + 23, attempt=2)
                stopped(home, node_id, "completed", self.t0 + 30, attempt=2)
                handoff(home, RUN, node_id)
                at(self.t0 + 31, action="settle", run=RUN, node=node_id, outcome="accepted")
            child(home, "verify", self.t0 + 32)
            stopped(home, "verify", "completed", self.t0 + 40)
            handoff(home, RUN, "verify")
            at(self.t0 + 41, action="settle", run=RUN, node="verify", outcome="accepted")
            self.assertEqual(self.said(home, self.t0 + 42), "done")

    def test_a_cancel_wins_over_a_pause(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            pause(home, self.t0 + 10)
            at(self.t0 + 11, action="cancel", run=RUN)
            self.assertIsNotNone(record_of(home).get("paused_at"))
            self.assertEqual(self.said(home, self.t0 + 12), "cancelled")

    def test_a_failure_reads_needs_repair_running_while_repaired_and_stopped_with_no_cycle_left(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            stopped(home, "c", "completed", self.t0 + 7)
            handoff(home, RUN, "c")
            at(self.t0 + 8, action="settle", run=RUN, node="c", outcome="accepted")
            stopped(home, "b", "failed", self.t0 + 9)
            at(self.t0 + 10, action="settle", run=RUN, node="b", outcome="failed", reason="its tests failed")
            self.assertEqual(self.said(home, self.t0 + 11), "needs_repair")
            for cycle in range(1, dag_run.MAX_REPAIR_CYCLES + 1):
                moment = self.t0 + 20 * cycle
                fix = f"fix{cycle}"
                failed = "b" if cycle == 1 else f"fix{cycle - 1}"
                added = at(moment, action="repair", run=RUN, node=failed, strategy=f"approach {cycle}",
                           nodes=[node(fix, scope=("src/b.py",), prompt=_prompt(fix))])
                self.assertEqual(added["status"], "ok", added)
                self.assertEqual(self.said(home, moment + 1), "running")
                child(home, fix, moment + 2)
                stopped(home, fix, "failed", moment + 3)
                at(moment + 4, action="settle", run=RUN, node=fix, outcome="failed", reason="still broken")
                last = cycle == dag_run.MAX_REPAIR_CYCLES
                self.assertEqual(self.said(home, moment + 5), "stopped" if last else "needs_repair")


def _new(run: str, *nodes: dict, **more: object) -> dict:
    return dag_run.new_record(PARENT, run, "", "Ship the export API", list(nodes), 1.0, **more)


def _out(record: dict, moment: float) -> dict:
    dag_run.calls_for(record, dag_run.derive(record, [], moment), free_slots=8, per_call=8, omh_home=Path("/h"), now=moment)
    return record


def _settle(record: dict, node_id: str, outcome: str, moment: float) -> dict:
    _out(record, moment)
    dag_run.settle(record, dag_run.derive(record, [], moment + 1), node_id, outcome, "why", False,
                   read_handoff=lambda: (True, ""), now=moment + 1)
    record["updated_at"] = moment + 1
    return record


def _repair(record: dict, node_id: str, fix: str, moment: float) -> dict:
    dag_run.repair(record, dag_run.derive(record, [], moment), node_id,
                   [node(fix, scope=("src/api.py",), prompt=_prompt(fix))], moment, strategy=f"approach {fix}")
    return record


def _paused(record: dict, moment: float) -> dict:
    dag_run.pause(record, [], moment)
    return record


def _resumed(record: dict, moment: float) -> dict:
    dag_run.resume(record, [], moment)
    return record


def _cancelled(record: dict, moment: float) -> dict:
    record["cancelled_at"] = moment  # what `omh_dag action=cancel` writes
    return record


def _failed(run: str, **more: object) -> dict:
    return _settle(_new(run, BUILD, CHECK, **more), "build", "failed", 10.0)


def _exhausted(run: str) -> dict:
    record = _settle(_repair(_failed(run), "build", "fix1", 20.0), "fix1", "failed", 30.0)
    return _settle(_repair(record, "fix1", "fix2", 40.0), "fix2", "failed", 50.0)


def _extended(run: str, *, observed: bool) -> dict:
    """A run that asked for more cycles, its first two spent: the next needs the failed child's observed return."""
    record = _settle(_repair(_failed(run, max_repair_cycles=5), "build", "fix1", 20.0), "fix1", "failed", 30.0)
    record = _settle(_repair(record, "fix1", "fix2", 40.0), "fix2", "failed", 50.0)
    if observed:  # `omh_dag` stamps it at the settle, from the ledger
        record["nodes"][-1]["attempts"][-1]["return_observed"] = True
    return record


def _carried(run: str) -> dict:
    record = _settle(_new(run, BUILD, CHECK), "build", "accepted", 10.0)
    record["nodes"][0]["attempts"][-1]["outcome"] = dag_run.CARRIED  # as `carry_forward` records it
    return record


# Each record, and the state OMH gives it, spelled out so a change in OMH shows here too.
CASES = (
    ("ready", "running", lambda run: _new(run, BUILD, CHECK)),
    ("out", "running", lambda run: _out(_new(run, BUILD, CHECK), 10.0)),
    ("paused-ready", "paused", lambda run: _paused(_new(run, BUILD, CHECK), 10.0)),
    ("paused-out", "paused", lambda run: _paused(_out(_new(run, BUILD, CHECK), 10.0), 20.0)),
    ("paused-failed", "paused", lambda run: _paused(_failed(run), 20.0)),
    ("resumed", "running", lambda run: _resumed(_paused(_out(_new(run, BUILD, CHECK), 10.0), 20.0), 30.0)),
    ("resumed-failed", "needs_repair", lambda run: _resumed(_paused(_failed(run), 20.0), 30.0)),
    ("escalated", "running", lambda run: _settle(_new(run, BUILD, CHECK), "build", "escalated", 10.0)),
    ("carried", "running", _carried),
    ("carried-done", "done", lambda run: _settle(_carried(run), "check", "accepted", 20.0)),
    ("cancelled", "cancelled", lambda run: _cancelled(_out(_new(run, BUILD, CHECK), 10.0), 20.0)),
    ("cancelled-paused", "cancelled",
     lambda run: _cancelled(_paused(_out(_new(run, BUILD, CHECK), 10.0), 20.0), 30.0)),
    ("cancelled-resumed", "cancelled",
     lambda run: _cancelled(_resumed(_paused(_out(_new(run, BUILD, CHECK), 10.0), 20.0), 30.0), 40.0)),
    ("failed", "needs_repair", _failed),
    ("failed-beside-work", "running",
     lambda run: _settle(_new(run, BUILD, OTHER, CHECK), "build", "failed", 10.0)),
    ("repairing", "running", lambda run: _repair(_failed(run), "build", "fix1", 20.0)),
    ("repaired", "done",
     lambda run: _settle(_settle(_repair(_failed(run), "build", "fix1", 20.0), "fix1", "accepted", 30.0),
                         "check", "accepted", 40.0)),
    ("exhausted", "stopped", _exhausted),
    ("extended", "needs_repair", lambda run: _extended(run, observed=True)),
    ("extended-unobserved", "stopped", lambda run: _extended(run, observed=False)),
)


class RunStateFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        bridge = _bridge()
        cls.records = {name: build(name) for name, _state, build in CASES}
        cls.runs = {name: bridge.dag_to_run(record, "kami") for name, record in cls.records.items()}

    def test_omh_and_the_bridge_say_the_state_this_file_states(self) -> None:
        for name, state, _build in CASES:
            with self.subTest(run=name):
                record = self.records[name]
                self.assertEqual(dag_run.run_state(record, dag_run.derive(record, [], 100.0)), state)
                self.assertEqual(self.runs[name]["state"], state)
                self.assertEqual("ended" in self.runs[name], state in dag_run.FINISHED_STATES)
        self.assertEqual({state for _name, state, _build in CASES},
                         {"done", "cancelled", "paused", "running", "needs_repair", "stopped"})

    def test_the_omher_fixture_is_these_records_through_the_bridge(self) -> None:
        cases = [{"name": name, "state": state, "record": self.records[name], "run": self.runs[name]}
                 for name, state, _build in CASES]
        fixture = json.dumps(cases, indent=1, sort_keys=True) + "\n"
        if os.environ.get("OMH_WRITE_RUN_STATE_FIXTURE") == "1":
            FIXTURE.write_text(fixture, encoding="utf-8", newline="\n")
        self.assertEqual(FIXTURE.read_text(encoding="utf-8"), fixture,
                         "re-derive with OMH_WRITE_RUN_STATE_FIXTURE=1 and run runState.test.tsx")


if __name__ == "__main__":
    unittest.main()
