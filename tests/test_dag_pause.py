"""A dag-ulw run the person pauses from the OMH TUI, and resumes: the durable record, end to end.

Every test runs the real `omh_dag` handler, the real delegation ledger observers and the real
record files under a throwaway OMH home and Hermes home (`_delegation_state.homes`); nothing
here touches the person's own homes. A child "stops" the way Hermes reports it: `subagent_stop`
with the status Hermes gives (`interrupted` for a hard interrupt, `timeout`, `failed`, ...).

What is held:

* a pause stops nothing by itself being recorded -- it records who asked to stop which child
  before the TUI sends `subagent.interrupt`, and gates every hand-out;
* `interrupted` alone is never read as the person's stop: a child Hermes reports interrupted
  with no recorded ask, one that stopped before the ask, and a timeout after it all stay on
  the failure path they were on;
* a resume re-runs only the stopped nodes, as fresh attempts that no old child binds to, and
  spends no repair cycle and no provider retry, however often it happens.
"""

from __future__ import annotations

import json
import time
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from _delegation_state import PARENT, homes, start, stop  # noqa: E402
from omh.plugin_bundle.omh import dag_pause, dag_run  # noqa: E402
from omh.plugin_bundle.omh.dag_open_run_nudge import (  # noqa: E402
    open_run_line,
    reset_open_run_nudge,
    waiting_run,
)
from omh.plugin_bundle.omh.delegation_graph import build_delegation_graph  # noqa: E402
from omh.plugin_bundle.omh.hooks.nudge_budget import reset_nudge_budget  # noqa: E402
from omh.plugin_bundle.omh.tools import dag_tool  # noqa: E402
from test_dag_tool import handoff, node, slots_table  # noqa: E402

RUN = "feat"
# One accepted producer, two that are stopped mid-work, and the verify node behind all three.
GRAPH = [
    node("a", scope=("src/a.py",)),
    node("b", scope=("src/b.py",)),
    node("c", scope=("src/c.py",)),
    node("verify", category="unspecified-high", depends_on=("a", "b", "c"), label="Verify the feature", role="verify"),
]
CRITERIA = [{"id": "c1", "text": "the feature works end to end"}]


def at(moment: float, **arguments: object) -> dict:
    """One `omh_dag` call as the parent makes it, at ``moment``."""
    with patch.object(dag_tool.time, "time", return_value=moment):
        return json.loads(dag_tool.omh_dag_handler(arguments, session_id=PARENT))


def child(home, node_id: str, moment: float, *, attempt: int = 1) -> str:
    """A child of ``node_id`` starts at ``moment``; returns its subagent id."""
    suffix = "" if attempt == 1 else f"-{attempt}"
    start(home, f"child-{node_id}{suffix}", f"sa-{node_id}{suffix}", f"Node {node_id} [dag:{RUN}/{node_id}]", now=moment)
    return f"sa-{node_id}{suffix}"


def stopped(home, node_id: str, status: str, moment: float, *, attempt: int = 1) -> None:
    suffix = "" if attempt == 1 else f"-{attempt}"
    stop(home, f"child-{node_id}{suffix}", status, now=moment)


def pause(home, moment: float, **extra: object) -> dict:
    return dag_pause.pause_run(home.omh, home.hermes, PARENT, RUN, now=moment, **extra)


def resume(home, moment: float) -> dict:
    return dag_pause.resume_run(home.omh, home.hermes, PARENT, RUN, now=moment)


def record_of(home) -> dict:
    found = dag_run.read_run(dag_run.record_path(home.omh, PARENT, RUN))
    assert found is not None
    return found


def states(reply: dict) -> dict[str, str]:
    return {row["id"]: row["state"] for row in reply["nodes"]}


def attempts(home, node_id: str) -> list[dict]:
    return next(item for item in record_of(home)["nodes"] if item["id"] == node_id)["attempts"]


def open_run(home, moment: float, *, criteria: bool = False) -> dict:
    """The run defined, its three producers out, `a` accepted, `b` and `c` still running."""
    slots_table(home)
    extra = {"criteria": CRITERIA} if criteria else {}
    defined = at(moment, action="define", run=RUN, name="Feature", goal="ship the feature", nodes=GRAPH, **extra)
    assert defined["status"] == "ok", defined
    for node_id in ("a", "b", "c"):
        child(home, node_id, moment + 1)
    stopped(home, "a", "completed", moment + 5)
    handoff(home, RUN, "a")
    settled = at(moment + 6, action="settle", run=RUN, node="a", outcome="accepted")
    assert settled["status"] == "ok", settled
    return settled


class PauseTestCase(unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        reset_open_run_nudge()
        reset_nudge_budget()
        self.addCleanup(reset_open_run_nudge)
        self.addCleanup(reset_nudge_budget)
        self.t0 = time.time() - 600


class PauseTests(PauseTestCase):
    def test_a_pause_names_only_this_runs_live_children_and_records_the_ask_before_anything_stops(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            # Another run of the same conversation, with a child of its own: not this pause's.
            at(self.t0 + 7, action="define", run="other", name="Other", nodes=[node("z")])
            start(home, "child-z", "sa-z", "Node z [dag:other/z]", now=self.t0 + 8)
            result = pause(home, self.t0 + 10)
            self.assertEqual(result["status"], "paused", result)
            self.assertFalse(result["already"])
            self.assertEqual(sorted((item["node"], item["subagent_id"]) for item in result["children"]),
                             [("b", "sa-b"), ("c", "sa-c")])
            asked = attempts(home, "b")[-1]["stop_asked"]
            self.assertEqual(asked, {"at": self.t0 + 10, "children": ["sa-b"]})
            self.assertNotIn("stop_asked", attempts(home, "a")[-1])
            # The children have reported nothing yet: nothing is called stopped, and the other run is untouched.
            status = at(self.t0 + 11, action="status", run=RUN)
            self.assertEqual(status["state"], "paused")
            self.assertEqual(states(status), {"a": "accepted", "b": "running", "c": "running", "verify": "waiting"})
            other = at(self.t0 + 11, action="status", run="other")
            self.assertEqual(other["state"], "running")
            self.assertIsNone(dag_run.read_run(dag_run.record_path(home.omh, PARENT, "other")).get("paused_at"))

    def test_a_paused_run_hands_out_nothing_on_ready_on_a_completion_or_on_a_reopened_session(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            pause(home, self.t0 + 10)
            stopped(home, "b", "interrupted", self.t0 + 11)
            stopped(home, "c", "interrupted", self.t0 + 11)
            for moment in (self.t0 + 12, self.t0 + 5000):  # now, and long past the stale and the stuck marks
                ready = at(moment, action="ready", run=RUN)
                self.assertEqual(ready["status"], "ok", ready)
                self.assertEqual(ready["state"], "paused")
                self.assertEqual(ready["calls"], [])
                self.assertNotIn("for_parent", ready)
                self.assertNotIn("stuck", ready)
                self.assertEqual(states(ready), {"a": "accepted", "b": "interrupted", "c": "interrupted",
                                                 "verify": "waiting"})
                self.assertIn("paused", ready["say"])
                self.assertIn("r on the run row", ready["say"])
            # The turn a completion event opens, and the one a reopened session's TUI would open by itself.
            text = open_run_line(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes),
                                 now=self.t0 + 13)
            self.assertIn("paused", text)
            self.assertNotIn("action=ready", text)
            self.assertNotIn("action=settle", text)
            self.assertIsNone(waiting_run(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes),
                                          now=self.t0 + 5000))
            self.assertEqual([len(attempts(home, key)) for key in ("b", "c")], [1, 1])

    def test_a_stopped_node_is_neither_accepted_nor_failed_and_spends_no_repair(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            pause(home, self.t0 + 10)
            stopped(home, "b", "interrupted", self.t0 + 11)
            handoff(home, RUN, "b", "half of it")  # a partial report the stopped child left
            for outcome in ("accepted", "failed", "blocked"):
                refused = at(self.t0 + 12, action="settle", run=RUN, node="b", outcome=outcome)
                self.assertEqual((refused["status"], refused["reason"]), ("refused", "stopped_by_person"), refused)
            repair = at(self.t0 + 13, action="repair", run=RUN, node="b", nodes=[node("b-fix", scope=("src/b.py",))])
            self.assertEqual(repair["status"], "refused", repair)
            record = record_of(home)
            self.assertEqual(record["repairs"], {})
            self.assertEqual(dag_run.cycles_left(record, "b"), dag_run.MAX_REPAIR_CYCLES)

    def test_a_node_that_came_back_normally_still_settles_while_paused_but_releases_nothing(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            stopped(home, "b", "completed", self.t0 + 8)  # finished on its own before the pause
            handoff(home, RUN, "b")
            result = pause(home, self.t0 + 10)
            self.assertEqual([item["node"] for item in result["children"]], ["c"])
            stopped(home, "c", "interrupted", self.t0 + 11)
            settled = at(self.t0 + 12, action="settle", run=RUN, node="b", outcome="accepted")
            self.assertEqual(settled["status"], "ok", settled)
            self.assertEqual(settled["calls"], [])
            self.assertEqual(settled["state"], "paused")
            self.assertEqual(states(settled)["b"], "accepted")

    def test_export_and_the_parent_lane_are_gated_too(self) -> None:
        with homes() as home:
            slots_table(home)
            fast = [node("a", scope=("src/a.py",)),
                    node("verify", category="unspecified-high", depends_on=("a",), label="Verify it", role="verify")]
            defined = at(self.t0, action="define", run=RUN, name="Feature", goal="ship it", nodes=fast, fast=True)
            self.assertEqual(defined["status"], "ok", defined)
            child(home, "a", self.t0 + 1)
            stopped(home, "a", "completed", self.t0 + 2)
            handoff(home, RUN, "a")
            pause(home, self.t0 + 3)
            settled = at(self.t0 + 4, action="settle", run=RUN, node="a", outcome="accepted")
            # The verify node is ready and would be the parent's own turn in a fast run: not while paused.
            self.assertEqual(settled["calls"], [])
            self.assertNotIn("for_parent", settled)
            self.assertEqual(states(settled)["verify"], "ready")
            self.assertEqual(attempts(home, "verify"), [])
            exported = at(self.t0 + 5, action="export", run=RUN, owner="codex")
            self.assertEqual((exported["status"], exported["reason"]), ("refused", "run_paused"), exported)

    def test_a_verify_node_already_on_the_parents_lane_waits_for_the_resume_too(self) -> None:
        """A fast run's verify node is the parent's own work. Out before the pause, it is not named to the parent
        while the run is paused, and the parent cannot settle it then; the resume names it again."""
        with homes() as home:
            slots_table(home)
            fast = [node("a", scope=("src/a.py",)),
                    node("verify", category="unspecified-high", depends_on=("a",), label="Verify it", role="verify")]
            at(self.t0, action="define", run=RUN, name="Feature", goal="ship it", nodes=fast, fast=True)
            child(home, "a", self.t0 + 1)
            stopped(home, "a", "completed", self.t0 + 2)
            handoff(home, RUN, "a")
            settled = at(self.t0 + 3, action="settle", run=RUN, node="a", outcome="accepted")
            self.assertEqual(settled.get("for_parent"), ["verify"], settled)  # out on the parent's lane, before the pause
            pause(home, self.t0 + 4)
            ready = at(self.t0 + 5, action="ready", run=RUN)
            self.assertEqual(ready["state"], "paused")
            self.assertNotIn("for_parent", ready)
            self.assertNotIn("yourself", ready["say"])
            self.assertIn("r on the run row", ready["say"])
            refused = at(self.t0 + 6, action="settle", run=RUN, node="verify", outcome="accepted")
            self.assertEqual((refused["status"], refused["reason"]), ("refused", "run_paused"), refused)
            # The parent cannot settle the node now, so nothing holds its writes to the node's scope meanwhile.
            self.assertEqual(dag_run.parent_lane_open(record_of(home)), [])
            self.assertFalse(attempts(home, "verify")[-1].get("outcome"), "still open")
            resume(home, self.t0 + 7)
            after = at(self.t0 + 8, action="ready", run=RUN)
            self.assertEqual(after.get("for_parent"), ["verify"], after)
            self.assertEqual(dag_run.parent_lane_open(record_of(home)), ["verify"])
            self.assertEqual(len(attempts(home, "verify")), 1, "the same attempt: the person stopped no child of it")

    def test_a_paused_runs_parent_check_still_keeps_another_runs_check_waiting(self) -> None:
        """One parent check is out at a time. A paused run's check is the parent's again at the resume, so another
        run's check is not handed to the parent during the pause; both would otherwise be open together after it."""
        fast = [node("a", scope=("src/a.py",)),
                node("verify", category="unspecified-high", depends_on=("a",), label="Verify it", role="verify")]
        with homes() as home:
            slots_table(home)
            for offset, run in enumerate(("one", "two")):
                at(self.t0 + offset, action="define", run=run, name=run, goal=f"ship {run}", nodes=fast, fast=True)
                start(home, f"child-{run}", f"sa-{run}", f"Node a [dag:{run}/a]", now=self.t0 + 2 + offset)
                stop(home, f"child-{run}", "completed", now=self.t0 + 4 + offset)
                handoff(home, run, "a")
            first = at(self.t0 + 6, action="settle", run="one", node="a", outcome="accepted")
            self.assertEqual(first.get("for_parent"), ["verify"], first)
            self.assertEqual(dag_pause.pause_run(home.omh, home.hermes, PARENT, "one", now=self.t0 + 7)["status"],
                             "paused")
            second = at(self.t0 + 8, action="settle", run="two", node="a", outcome="accepted")
            self.assertNotIn("for_parent", second)
            self.assertEqual(second.get("held_for_parent"), ["verify"], second)
            dag_pause.resume_run(home.omh, home.hermes, PARENT, "one", now=self.t0 + 9)
            both = [dag_run.parent_lane_open(dag_run.read_run(dag_run.record_path(home.omh, PARENT, run)))
                    for run in ("one", "two")]
            self.assertEqual(both, [["verify"], []], "one check is the parent's at a time")

    def test_a_paused_run_takes_no_failed_settle_of_a_node_still_out_and_no_repair_or_extend(self) -> None:
        """The parent cannot work around a pause: a child asked to stop that has not reported it is not settled
        failed (which would spend a repair), and no node is added to the run."""
        with homes() as home:
            open_run(home, self.t0)
            stopped(home, "b", "failed", self.t0 + 7)
            self.assertEqual(at(self.t0 + 8, action="settle", run=RUN, node="b", outcome="failed",
                                reason="its tests failed")["status"], "ok")
            pause(home, self.t0 + 10)  # `c` is asked to stop and has not reported it
            early = at(self.t0 + 11, action="settle", run=RUN, node="c", outcome="failed", reason="gave up on it")
            self.assertEqual((early["status"], early["reason"]), ("refused", "run_paused"), early)
            repair = at(self.t0 + 12, action="repair", run=RUN, node="b", nodes=[node("b-fix", scope=("src/b.py",))])
            self.assertEqual((repair["status"], repair["reason"]), ("refused", "run_paused"), repair)
            extend = at(self.t0 + 13, action="extend", run=RUN, node="a", nodes=[node("extra", scope=("src/x.py",))])
            self.assertEqual((extend["status"], extend["reason"]), ("refused", "run_paused"), extend)
            record = record_of(home)
            self.assertEqual(record["repairs"], {})
            self.assertEqual([item["id"] for item in record["nodes"]], ["a", "b", "c", "verify"])
            self.assertFalse(attempts(home, "c")[-1].get("outcome"), "still open")

    def test_pausing_again_reaches_a_child_that_started_after_the_first_pause(self) -> None:
        with homes() as home:
            slots_table(home)
            at(self.t0, action="define", run=RUN, name="Feature", nodes=[node("a"), node("b")])
            child(home, "a", self.t0 + 1)
            first = pause(home, self.t0 + 2)  # `b` is handed out and no child took it yet
            self.assertEqual([item["node"] for item in first["children"]], ["a"])
            child(home, "b", self.t0 + 3)  # the dispatch that was in flight lands
            again = pause(home, self.t0 + 4)
            self.assertTrue(again["already"])
            self.assertEqual(sorted(item["subagent_id"] for item in again["children"]), ["sa-a", "sa-b"])
            self.assertEqual(attempts(home, "b")[-1]["stop_asked"], {"at": self.t0 + 2, "children": ["sa-b"]})

    def test_a_queued_child_the_tui_names_is_recorded_as_a_target(self) -> None:
        with homes() as home:
            slots_table(home)
            at(self.t0, action="define", run=RUN, name="Feature", nodes=[node("a"), node("b")])
            child(home, "a", self.t0 + 1)
            result = pause(home, self.t0 + 2, also={"b": ["sa-b"], "nope": ["sa-x"], "a": ["sa-a"]})
            self.assertEqual(sorted((item["node"], item["subagent_id"]) for item in result["children"]),
                             [("a", "sa-a"), ("b", "sa-b")])
            # It starts late and Hermes stops it at once: read as the person's stop, not as a failure.
            child(home, "b", self.t0 + 3)
            stopped(home, "b", "interrupted", self.t0 + 4)
            self.assertEqual(states(at(self.t0 + 5, action="status", run=RUN))["b"], "interrupted")


class RefusalTests(PauseTestCase):
    """No success is claimed for a record that is not there, cannot be read, or cannot move."""

    def test_no_run_by_that_name(self) -> None:
        with homes() as home:
            slots_table(home)
            for result in (pause(home, self.t0), resume(home, self.t0),
                           dag_pause.stop_node(home.omh, home.hermes, PARENT, RUN, "a", "sa-a", now=self.t0)):
                self.assertEqual((result["status"], result["reason"]), ("refused", "run_not_found"), result)

    def test_a_record_that_cannot_be_read_is_not_paused(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            path = dag_run.record_path(home.omh, PARENT, RUN)
            path.write_text("{not json", encoding="utf-8")
            result = pause(home, self.t0 + 10)
            self.assertEqual((result["status"], result["reason"]), ("refused", "run_not_found"), result)
            self.assertNotIn("children", result)

    def test_a_record_that_cannot_be_written_is_not_paused(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            with patch.object(dag_run, "write_run", side_effect=OSError("disk full")):
                result = pause(home, self.t0 + 10)
            self.assertEqual((result["status"], result["reason"]), ("refused", "dag_store_unavailable"), result)
            self.assertNotIn("children", result)
            self.assertIsNone(record_of(home).get("paused_at"))

    def test_a_cancelled_run_and_a_finished_run_do_not_pause(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            at(self.t0 + 7, action="cancel", run=RUN)
            result = pause(home, self.t0 + 10)
            self.assertEqual((result["status"], result["reason"]), ("refused", "run_cancelled"), result)
            self.assertEqual((resume(home, self.t0 + 11)["reason"]), "run_cancelled")
        with homes() as home:
            slots_table(home)
            at(self.t0, action="define", run=RUN, name="Feature", nodes=[node("a")])
            child(home, "a", self.t0 + 1)
            stopped(home, "a", "completed", self.t0 + 2)
            handoff(home, RUN, "a")
            at(self.t0 + 3, action="settle", run=RUN, node="a", outcome="accepted")
            result = pause(home, self.t0 + 4)
            self.assertEqual((result["status"], result["reason"]), ("refused", "run_finished"), result)

    def test_resume_with_nothing_paused_or_stopped_is_refused(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            result = resume(home, self.t0 + 10)
            self.assertEqual((result["status"], result["reason"]), ("refused", "nothing_to_resume"), result)


class ResumeTests(PauseTestCase):
    def test_a_report_an_older_omh_moved_aside_is_still_named(self) -> None:
        """Mutation: name the file the stopped attempt wrote to: the older resume moved it, so its work is done twice."""
        with homes() as home:
            open_run(home, self.t0)
            pause(home, self.t0 + 10)
            for node_id in ("b", "c"):
                stopped(home, node_id, "interrupted", self.t0 + 11)
            partial = handoff(home, RUN, "b", "half of it")
            resume(home, self.t0 + 20)
            path = dag_run.record_path(home.omh, PARENT, RUN)
            record = json.loads(path.read_text(encoding="utf-8"))
            for item in record["nodes"]:
                for attempt in item["attempts"]:
                    attempt.pop("report", None)
            path.write_text(json.dumps(record), encoding="utf-8")
            partial.rename(partial.with_name("b.stopped-1.md"))
            ready = at(self.t0 + 21, action="ready", run=RUN)
            briefs = {call["nodes"][index]: task["context"] for call in ready["calls"] for index, task in enumerate(call["tasks"])}
        self.assertIn("b.stopped-1.md: read it for what was done", briefs["b"])
        self.assertIn("c.md: read it for what was done", briefs["c"])

    def test_resume_reruns_only_the_stopped_nodes_as_fresh_attempts_and_the_run_finishes(self) -> None:
        with homes() as home:
            open_run(home, self.t0, criteria=True)
            pause(home, self.t0 + 10)
            stopped(home, "b", "interrupted", self.t0 + 11)
            stopped(home, "c", "interrupted", self.t0 + 11)
            partial = handoff(home, RUN, "b", "half of it")
            resumed = resume(home, self.t0 + 20)
            self.assertEqual(resumed["status"], "resumed", resumed)
            self.assertEqual((resumed["redo"], resumed["stopping"], resumed["was_paused"]), (["b", "c"], [], True))
            # The partial report stays where it is until the fresh attempt goes out; then it gets the stopped one's number.
            self.assertEqual((partial.name, partial.read_text(encoding="utf-8")), ("b.md", "half of it"))
            ready = at(self.t0 + 21, action="ready", run=RUN)
            self.assertEqual(ready["state"], "running")
            self.assertEqual(sorted(node_id for call in ready["calls"] for node_id in call["nodes"]), ["b", "c"])
            for call in ready["calls"]:
                self.assertEqual(call["route"]["action"], "set")  # the first route, not the provider fallback
            brief = next(task["context"] for call in ready["calls"] for task in call["tasks"]
                         if task["goal"].endswith(f"[dag:{RUN}/b]"))
            self.assertIn("The person stopped", brief)
            self.assertIn("git status --short -- src/b.py", brief)
            # The brief names the partial report by its file; the directory is spelled as the store resolved it (on
            # Windows a temp path can come back as its 8.3 short name), so only the name and the sentence are pinned.
            self.assertIn("Its partial report, if it wrote one, is at ", brief)
            self.assertIn("b.1.md: read it for what was done, not as a result.", brief)
            self.assertEqual((partial.exists(), partial.with_name("b.1.md").read_text(encoding="utf-8")), (False, "half of it"))
            self.assertRegex(brief, r"write your report to \S+b\.2\.md:")
            self.assertIn("do not repeat a side effect", brief)
            record = record_of(home)
            self.assertEqual(record["repairs"], {})
            for node_id in ("b", "c"):
                listed = attempts(home, node_id)
                self.assertEqual([(item["n"], item["outcome"]) for item in listed], [(1, "interrupted"), (2, "")])
                self.assertFalse(listed[-1]["fallback"])
                self.assertEqual(dag_run.retry_count(next(n for n in record["nodes"] if n["id"] == node_id)), 0)
                self.assertEqual(dag_run.cycles_left(record, node_id), dag_run.MAX_REPAIR_CYCLES)
            self.assertEqual(len(attempts(home, "a")), 1)  # the accepted node was not touched
            # A settle with no new child and no new handoff is not a success: the old report is not this attempt's.
            refused = at(self.t0 + 22, action="settle", run=RUN, node="b", outcome="accepted")
            self.assertEqual((refused["status"], refused["reason"]), ("refused", "handoff_missing"), refused)
            for node_id in ("b", "c"):
                child(home, node_id, self.t0 + 23, attempt=2)
                stopped(home, node_id, "completed", self.t0 + 30, attempt=2)
                handoff(home, RUN, node_id)
            done = at(self.t0 + 31, action="settle", run=RUN,
                      settles=[{"node": "b", "outcome": "accepted"}, {"node": "c", "outcome": "accepted"}])
            self.assertEqual(done["status"], "ok", done)
            self.assertEqual([call["nodes"] for call in done["calls"]], [["verify"]])
            token = attempts(home, "verify")[-1]["token"]
            child(home, "verify", self.t0 + 32)
            stopped(home, "verify", "completed", self.t0 + 40)
            handoff(home, RUN, "verify", f"CRITERION c1 #{token}: met - ran `make test`, exit 0\n")
            final = at(self.t0 + 41, action="settle", run=RUN, node="verify", outcome="accepted")
            self.assertEqual((final["status"], final["state"], final["verdict"]), ("ok", "done", "verified"), final)

    def test_a_quick_resume_does_not_bind_the_stopped_child_to_the_fresh_attempt(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            # Everything inside the two-second binding slack: started, stopped, resumed and handed out again.
            base = self.t0 + 100
            at(base, action="ready", run=RUN)
            stopped(home, "b", "completed", base)
            handoff(home, RUN, "b")
            at(base + 0.1, action="settle", run=RUN, node="b", outcome="accepted")
            start(home, "child-c-late", "sa-c-late", f"Node c [dag:{RUN}/c]", now=base + 0.2)
            pause(home, base + 0.3)
            stopped(home, "c", "interrupted", base + 0.4)
            stop(home, "child-c-late", "interrupted", now=base + 0.4)
            self.assertEqual(resume(home, base + 0.5)["redo"], ["c"])
            ready = at(base + 0.6, action="ready", run=RUN)
            self.assertEqual([call["nodes"] for call in ready["calls"]], [["c"]])
            # Neither stopped child is the fresh attempt's: the node is out with no child, not back with a failure.
            self.assertEqual(states(ready)["c"], "handed_out")
            fresh = attempts(home, "c")[-1]
            self.assertEqual(sorted(fresh["not_children"]), ["sa-c", "sa-c-late"])
            # A late stop of an old child changes nothing either.
            self.assertEqual(states(at(base + 1.5, action="status", run=RUN))["c"], "handed_out")
            child(home, "c", base + 1.6, attempt=2)
            self.assertEqual(states(at(base + 1.7, action="status", run=RUN))["c"], "running")

    def test_a_verify_node_stopped_and_resumed_takes_a_new_token_and_the_old_lines_do_not_count(self) -> None:
        with homes() as home:
            slots_table(home)
            graph = [node("a", scope=("src/a.py",)),
                     node("verify", category="unspecified-high", depends_on=("a",), label="Verify it", role="verify")]
            at(self.t0, action="define", run=RUN, name="Feature", goal="ship it", nodes=graph, criteria=CRITERIA)
            child(home, "a", self.t0 + 1)
            stopped(home, "a", "completed", self.t0 + 2)
            handoff(home, RUN, "a")
            at(self.t0 + 3, action="settle", run=RUN, node="a", outcome="accepted")
            old = attempts(home, "verify")[-1]["token"]
            child(home, "verify", self.t0 + 4)
            pause(home, self.t0 + 5)
            stopped(home, "verify", "interrupted", self.t0 + 6)
            self.assertEqual(resume(home, self.t0 + 7)["redo"], ["verify"])
            at(self.t0 + 8, action="ready", run=RUN)
            # The fresh child copied what the stopped one had written: its lines are stale.
            handoff(home, RUN, "verify", f"CRITERION c1 #{old}: met - ran `make test`, exit 0\n")
            new = attempts(home, "verify")[-1]["token"]
            self.assertNotEqual(new, old)
            child(home, "verify", self.t0 + 9, attempt=2)
            stopped(home, "verify", "completed", self.t0 + 10, attempt=2)
            refused = at(self.t0 + 11, action="settle", run=RUN, node="verify", outcome="accepted")
            self.assertEqual((refused["status"], refused["reason"]), ("refused", "criteria_unobserved"), refused)
            handoff(home, RUN, "verify", f"CRITERION c1 #{new}: met - ran `make test`, exit 0\n")
            final = at(self.t0 + 12, action="settle", run=RUN, node="verify", outcome="accepted")
            self.assertEqual((final["status"], final["state"]), ("ok", "done"), final)

    def test_pausing_and_resuming_again_and_again_spends_no_repair_cycle_and_no_provider_retry(self) -> None:
        with homes() as home:
            slots_table(home)
            at(self.t0, action="define", run=RUN, name="Feature", nodes=[node("a", scope=("src/a.py",))])
            # One provider-error retry first: the node is on its fallback route when the person starts pausing.
            child(home, "a", self.t0 + 1)
            stopped(home, "a", "failed", self.t0 + 2)
            retry = at(self.t0 + 3, action="settle", run=RUN, node="a", outcome="failed", provider_error=True)
            self.assertEqual(retry["settled"]["outcome"], "retry")
            self.assertEqual(retry["calls"][0]["route"]["action"], "fallback")
            moment = self.t0 + 10
            for round_ in range(2, 6):
                child(home, "a", moment, attempt=round_)
                self.assertEqual(pause(home, moment + 1)["status"], "paused")
                stopped(home, "a", "interrupted", moment + 2, attempt=round_)
                self.assertEqual(resume(home, moment + 3)["redo"], ["a"])
                ready = at(moment + 4, action="ready", run=RUN)
                # Still the fallback route the provider error moved it to: no further, and not back to the first.
                self.assertEqual([call["route"]["action"] for call in ready["calls"]], ["fallback"], ready)
                moment += 10
            record = record_of(home)
            target = record["nodes"][0]
            self.assertEqual([item["outcome"] for item in target["attempts"]],
                             ["retry", "interrupted", "interrupted", "interrupted", "interrupted", ""])
            self.assertEqual(dag_run.retry_count(target), 1)
            self.assertEqual(record["repairs"], {})
            self.assertEqual(dag_run.cycles_left(record, "a"), dag_run.MAX_REPAIR_CYCLES)
            # The one provider retry is still the only one: a second provider error now fails the node for real.
            child(home, "a", moment, attempt=9)
            stopped(home, "a", "failed", moment + 1, attempt=9)
            failed = at(moment + 2, action="settle", run=RUN, node="a", outcome="failed", provider_error=True)
            self.assertEqual(failed["settled"]["outcome"], "failed")
            self.assertEqual(failed["state"], "needs_repair")

    def test_a_child_that_has_not_reported_its_stop_is_left_running_and_named(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            pause(home, self.t0 + 10)
            stopped(home, "b", "interrupted", self.t0 + 11)
            resumed = resume(home, self.t0 + 12)  # `c` has not stopped yet
            self.assertEqual((resumed["redo"], resumed["stopping"]), (["b"], ["c"]))
            ready = at(self.t0 + 13, action="ready", run=RUN)
            self.assertEqual([call["nodes"] for call in ready["calls"]], [["b"]])
            self.assertEqual(states(ready)["c"], "running")
            # Its stop lands after the resume: still the person's, so it waits for them, and is not a failure.
            stopped(home, "c", "interrupted", self.t0 + 14)
            later = at(self.t0 + 15, action="ready", run=RUN)
            self.assertEqual(states(later)["c"], "interrupted")
            self.assertEqual(later["calls"], [])
            self.assertIn("r on the run row", later["say"])
            again = resume(home, self.t0 + 16)
            self.assertEqual((again["redo"], again["was_paused"]), (["c"], False))

    def test_a_partial_handoff_is_not_the_new_attempts_report(self) -> None:
        """What the stopped attempt wrote stays in its own file, so an accepted settle of a later one never takes it."""
        with homes() as home:
            open_run(home, self.t0)
            handoff(home, RUN, "b")  # what the stopped attempt had written so far
            pause(home, self.t0 + 10)
            for key in ("b", "c"):
                stopped(home, key, "interrupted", self.t0 + 11)
            self.assertEqual(resume(home, self.t0 + 12)["redo"], ["b", "c"])
            at(self.t0 + 13, action="ready", run=RUN)
            child(home, "b", self.t0 + 14, attempt=2)
            stopped(home, "b", "completed", self.t0 + 15, attempt=2)
            refused = at(self.t0 + 16, action="settle", run=RUN, node="b", outcome="accepted")
            self.assertEqual((refused["status"], refused["reason"]), ("refused", "handoff_missing"), refused)
            self.assertIn("does not count", refused["say"])
            retried = at(self.t0 + 17, action="settle", run=RUN, node="b", outcome="failed", provider_error=True,
                         reason="the provider dropped the call")
            self.assertEqual(retried["status"], "ok", retried)
            at(self.t0 + 18, action="ready", run=RUN)
            child(home, "b", self.t0 + 19, attempt=3)
            stopped(home, "b", "completed", self.t0 + 20, attempt=3)
            self.assertEqual([item.get("outcome") for item in attempts(home, "b")][:2], ["interrupted", "retry"])
            again = at(self.t0 + 21, action="settle", run=RUN, node="b", outcome="accepted")
            self.assertEqual((again["status"], again["reason"]), ("refused", "handoff_missing"), again)
            handoff(home, RUN, "b")  # the open attempt's own report
            settled = at(self.t0 + 22, action="settle", run=RUN, node="b", outcome="accepted")
            self.assertEqual(settled["status"], "ok", settled)

    def test_a_node_handed_out_that_no_child_took_goes_out_again_at_once(self) -> None:
        with homes() as home:
            slots_table(home)
            at(self.t0, action="define", run=RUN, name="Feature", nodes=[node("a"), node("b")])
            child(home, "a", self.t0 + 1)
            pause(home, self.t0 + 2)  # the parent's turn stopped before it dispatched `b`
            stopped(home, "a", "interrupted", self.t0 + 3)
            self.assertEqual(resume(home, self.t0 + 4)["redo"], ["a", "b"])
            ready = at(self.t0 + 5, action="ready", run=RUN)  # well inside the stale mark
            self.assertEqual(sorted(node_id for call in ready["calls"] for node_id in call["nodes"]), ["a", "b"])


class NotThePersonTests(PauseTestCase):
    """`interrupted` is a status Hermes gives for more than the person's `x`: only a recorded ask makes it theirs."""

    def test_an_interrupted_child_nobody_asked_to_stop_keeps_the_failure_path(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            stopped(home, "b", "interrupted", self.t0 + 10)
            status = at(self.t0 + 11, action="status", run=RUN)
            self.assertEqual(states(status)["b"], "returned")
            refused = at(self.t0 + 12, action="settle", run=RUN, node="b", outcome="accepted")
            self.assertEqual(refused["reason"], "child_reported_failure")
            failed = at(self.t0 + 13, action="settle", run=RUN, node="b", outcome="failed")
            self.assertEqual(failed["settled"]["outcome"], "failed")
            repaired = at(self.t0 + 14, action="repair", run=RUN, node="b", nodes=[node("b-fix", scope=("src/b.py",))])
            self.assertEqual(repaired["status"], "ok", repaired)
            self.assertEqual(dag_run.cycles_left(record_of(home), "b"), dag_run.MAX_REPAIR_CYCLES - 1)

    def test_a_timeout_or_a_failure_after_the_ask_is_not_the_persons_stop(self) -> None:
        for status in ("timeout", "failed", "error"):
            with self.subTest(status=status), homes() as home:
                open_run(home, self.t0)
                pause(home, self.t0 + 10)
                stopped(home, "b", status, self.t0 + 11)
                stopped(home, "c", "interrupted", self.t0 + 11)
                resumed = resume(home, self.t0 + 12)
                self.assertEqual(resumed["redo"], ["c"])
                reply = at(self.t0 + 13, action="ready", run=RUN)
                self.assertEqual(states(reply)["b"], "returned")
                failed = at(self.t0 + 14, action="settle", run=RUN, node="b", outcome="failed")
                self.assertEqual(failed["settled"]["outcome"], "failed")

    def test_a_stop_hermes_observed_before_the_ask_is_not_the_persons_stop(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            stopped(home, "b", "interrupted", self.t0 + 9)  # Hermes cut it for its own reason
            recorded = dag_pause.stop_node(home.omh, home.hermes, PARENT, RUN, "b", "sa-b", now=self.t0 + 10)
            self.assertEqual((recorded["status"], recorded["reason"]), ("refused", "node_not_out"), recorded)
            self.assertNotIn("stop_asked", attempts(home, "b")[-1])
            self.assertEqual(states(at(self.t0 + 11, action="status", run=RUN))["b"], "returned")
            # Even with an ask on the record that names it: the stop came first, so it was not that ask's doing.
            record = record_of(home)
            target = next(item for item in record["nodes"] if item["id"] == "b")
            target["attempts"][-1]["stop_asked"] = {"at": self.t0 + 10, "children": ["sa-b"]}
            dag_run.write_run(dag_run.record_path(home.omh, PARENT, RUN), record)
            self.assertEqual(states(at(self.t0 + 11, action="status", run=RUN))["b"], "returned")
            target["attempts"][-1]["stop_asked"] = {"at": self.t0 + 9, "children": ["sa-b"]}
            dag_run.write_run(dag_run.record_path(home.omh, PARENT, RUN), record)
            self.assertEqual(states(at(self.t0 + 11, action="status", run=RUN))["b"], "interrupted")

    def test_an_ask_for_another_child_does_not_cover_this_one(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            record = record_of(home)
            target = next(item for item in record["nodes"] if item["id"] == "b")
            target["attempts"][-1]["stop_asked"] = {"at": self.t0 + 9, "children": ["sa-somebody-else"]}
            dag_run.write_run(dag_run.record_path(home.omh, PARENT, RUN), record)
            stopped(home, "b", "interrupted", self.t0 + 10)
            self.assertEqual(states(at(self.t0 + 11, action="status", run=RUN))["b"], "returned")


class SingleNodeTests(PauseTestCase):
    def test_one_node_stopped_by_the_person_waits_for_them_while_the_rest_of_the_run_goes_on(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            recorded = dag_pause.stop_node(home.omh, home.hermes, PARENT, RUN, "b", "sa-b", now=self.t0 + 10)
            self.assertEqual(recorded["status"], "recorded", recorded)
            stopped(home, "b", "interrupted", self.t0 + 11)
            stopped(home, "c", "completed", self.t0 + 12)
            handoff(home, RUN, "c")
            settled = at(self.t0 + 13, action="settle", run=RUN, node="c", outcome="accepted")
            self.assertEqual(settled["state"], "running")  # not paused, not failed, not over
            self.assertEqual(states(settled), {"a": "accepted", "b": "interrupted", "c": "accepted",
                                               "verify": "waiting"})
            self.assertEqual(settled["calls"], [])
            self.assertIn("r on the run row", settled["say"])
            self.assertIsNone(waiting_run(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes),
                                          now=self.t0 + 5000))
            text = open_run_line(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes),
                                 now=self.t0 + 14)
            self.assertIn("stopped", text)
            self.assertNotIn("action=ready", text)
            resumed = resume(home, self.t0 + 20)
            self.assertEqual((resumed["redo"], resumed["was_paused"]), (["b"], False))
            ready = at(self.t0 + 21, action="ready", run=RUN)
            self.assertEqual([call["nodes"] for call in ready["calls"]], [["b"]])
            self.assertEqual(record_of(home)["repairs"], {})

    def test_the_stop_of_a_child_that_is_not_this_nodes_is_not_recorded(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            for node_id, subagent in (("b", "sa-c"), ("a", "sa-a"), ("nope", "sa-b"), ("verify", "sa-b")):
                result = dag_pause.stop_node(home.omh, home.hermes, PARENT, RUN, node_id, subagent, now=self.t0 + 10)
                self.assertEqual(result["status"], "refused", (node_id, subagent, result))
            self.assertNotIn("stop_asked", attempts(home, "b")[-1])


class GraphTests(PauseTestCase):
    def test_the_graph_keeps_a_paused_run_open_and_says_it_is_paused(self) -> None:
        with homes() as home:
            open_run(home, self.t0)
            before = build_delegation_graph(home.omh, home.hermes, PARENT, now=self.t0 + 9)
            self.assertNotIn("dag_paused", before)
            pause(home, self.t0 + 10)
            stopped(home, "b", "interrupted", self.t0 + 11)
            stopped(home, "c", "interrupted", self.t0 + 11)
            graph = build_delegation_graph(home.omh, home.hermes, PARENT, now=self.t0 + 12)
            self.assertIs(graph["dag_paused"], True)
            self.assertIs(graph["dag_open"], True)
            lanes = {item["dag_node"]: (item["state"], item["status"]) for item in graph["nodes"]
                     if item.get("dag_node")}
            self.assertEqual(lanes["b"], ("interrupted", "stopped"))
            self.assertEqual(lanes["a"], ("done", "accepted"))
            resume(home, self.t0 + 13)
            after = build_delegation_graph(home.omh, home.hermes, PARENT, now=self.t0 + 14)
            self.assertNotIn("dag_paused", after)
            self.assertIs(after["dag_open"], True)


if __name__ == "__main__":
    unittest.main()
