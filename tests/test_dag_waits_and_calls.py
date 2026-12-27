"""Where a dag-ulw run lost wall time with no child working, and what the engine does about each.

Read from the run records and Hermes session stores of one machine (86 runs and their 602 child sessions,
2026-10-25 to 2026-12-01; a local reading, not a committed artifact):

* a parked node went out again only when a later turn happened to call `ready` after its ``wake_at``: half of 35
  resumed parks more than 18 minutes late, a tenth more than six hours. A park is now told how the session is woken
  (a Hermes background process that notifies), and `ready run=<run> node=<id> handle=<handle>` ends the wait when
  that notice comes, before the deadline;
* children slept or polled through waits they could not shorten (a CI run, a long background job) for about a
  quarter of all child time, because nothing told them a wait can be handed back. Every task says so now, and the
  attempt that resumes is pointed at what the earlier one left;
* a node sharing a `delegate_task` call with a longer sibling was settled when the call returned, not when it
  finished: 80 attempts waited over a minute. The nodes of a category go in calls of their own where they release
  different work;
* half of the verify nodes failed their first attempt, on criteria only the verify node had been shown. Every node
  of a run with criteria reads them.

Each test drives the tool the way Hermes calls it (`test_dag_tool.call`) or the engine function a wave is built
from, and reads what the parent or the child would read.
"""

from __future__ import annotations

import os
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _module_patch import patch_modules

load_local_package()

from _delegation_state import PARENT, homes  # noqa: E402
from omh.plugin_bundle.omh import dag_run  # noqa: E402
from omh.plugin_bundle.omh.tools import dag_tool  # noqa: E402
from omh.skills.dag_ulw_skill import DEFINITION, run_loop_reference  # noqa: E402
from test_dag_run_rules import calls_by_node, record_of, states  # noqa: E402
from test_dag_tool import call, child_ended, child_started, handoff, node, slots_table  # noqa: E402

CRITERIA = [{"id": "csv", "text": "The export API returns CSV"}, {"id": "docs", "text": "The docs page names it"}]
# `a` lets `c` start; `b` lets nothing start before `verify`, which waits on all three.
UNEVEN = [
    node("a", scope=("src/a.py",)), node("b", scope=("src/b.py",)),
    node("c", depends_on=("a",), scope=("src/c.py",)),
    node("verify", role="verify", depends_on=("a", "b", "c")),
]


def _cap(home, cap: int, extra: str = "") -> None:
    home.hermes.joinpath("config.yaml").write_text(f"delegation:\n  max_concurrent_children: {cap}\n{extra}",
                                                   encoding="utf-8")


def _nodes(result: dict) -> list[list[str]]:
    return [row["nodes"] for row in result["calls"]]


class CallsApartTests(unittest.TestCase):
    def test_nodes_that_release_different_work_go_in_calls_of_their_own(self) -> None:
        """Mutation: drop `separate`, or key `_releases` on nothing: `a` and `b` share a call again."""
        with homes() as home:
            _cap(home, 4)
            slots_table(home)
            result = call(action="define", run="feat", nodes=UNEVEN)
        self.assertEqual(_nodes(result), [["a"], ["b"]])
        self.assertTrue(all("note" not in row for row in result["calls"]))

    def test_nodes_that_release_the_same_work_share_a_call(self) -> None:
        nodes = [node(f"n{index}", scope=(f"f{index}",)) for index in range(3)] + [
            node("verify", role="verify", depends_on=("n0", "n1", "n2"))]
        with homes() as home:
            _cap(home, 4)
            slots_table(home)
            result = call(action="define", run="feat", nodes=nodes)
        self.assertEqual(_nodes(result), [["n0", "n1", "n2"]])
        self.assertEqual(result["calls"][0]["note"], dag_run.SAME_LAYER_NOTE)

    def test_a_split_never_holds_a_node_the_unsplit_call_would_send(self) -> None:
        """Mutation: split whatever the slots are: `b` is held for a slot it had before."""
        with homes() as home:
            _cap(home, 2)
            slots_table(home, running=[("deleg_other", os.getpid())])
            result = call(action="define", run="feat", nodes=UNEVEN)
        self.assertEqual(result["slots"]["free"], 1)
        self.assertEqual(_nodes(result), [["a", "b"]])
        self.assertNotIn("held_for_slots", result)

    def test_a_call_gives_up_as_many_parts_as_slots_allow_and_keeps_the_rest_together(self) -> None:
        nodes = [
            node("a", scope=("a",)), node("b", scope=("b",)), node("c", scope=("c",)),
            node("d", category="writing", scope=("d",)), node("e", category="writing", scope=("e",)),
            node("after-a", depends_on=("a",)), node("after-b", depends_on=("b",)), node("after-d", depends_on=("d",)),
            node("verify", role="verify", depends_on=("a", "b", "c", "d", "e")),
        ]
        with homes() as home:
            record = dag_run.new_record(PARENT, "feat", "Feature", "", nodes, time.time())
            now = time.time()
            calls, held = dag_run.calls_for(record, dag_run.derive(record, [], now), free_slots=3, per_call=8,
                                            omh_home=home.omh, now=now, separate=True)
            tight = dag_run.new_record(PARENT, "tight", "Feature", "", nodes, now)
            fewer, held_fewer = dag_run.calls_for(tight, dag_run.derive(tight, [], now), free_slots=2, per_call=8,
                                                  omh_home=home.omh, now=now, separate=True)
        # Two categories take two slots and one is left: `a` gets it, and the nodes it cannot be given stay together.
        self.assertEqual([row["nodes"] for row in calls], [["a"], ["b", "c"], ["d", "e"]])
        self.assertEqual(held, [])
        # With no slot to spare nothing is split, and nothing is held either.
        self.assertEqual(([row["nodes"] for row in fewer], held_fewer), ([["a", "b", "c"], ["d", "e"]], []))

    def test_a_completion_per_node_keeps_one_call_per_category(self) -> None:
        with homes() as home:
            _cap(home, 4, "  independent_completions: true\n")
            slots_table(home)
            result = call(action="define", run="feat", nodes=UNEVEN)
        self.assertTrue(result["slots"]["independent_completions"])
        self.assertEqual(_nodes(result), [["a", "b"]])

    def test_a_one_shot_session_keeps_one_call_per_category(self) -> None:
        """Its calls are joined in the turn that makes them, so two calls would run one after the other."""
        with homes() as home:
            record = dag_run.new_record(PARENT, "feat", "Feature", "", UNEVEN, time.time())
            now = time.time()
            calls, _ = dag_run.calls_for(record, dag_run.derive(record, [], now), free_slots=4, per_call=4,
                                         omh_home=home.omh, now=now, task_budget=4, separate=True)
        self.assertEqual([row["nodes"] for row in calls], [["a", "b"]])

    def test_a_one_shot_session_does_not_tell_a_child_to_hand_a_wait_back(self) -> None:
        """Mutation: build its tasks as any session's: the child parks a wait no later turn resumes, where before
        it waited inside the session and finished."""
        with homes() as home:
            record = dag_run.new_record(PARENT, "feat", "Feature", "", UNEVEN, time.time())
            now = time.time()
            derived = dag_run.derive(record, [], now)
            shared = {"free_slots": 4, "per_call": 4, "omh_home": home.omh, "now": now}
            oneshot, _ = dag_run.calls_for(record, derived, task_budget=4, **shared)
            lasting, _ = dag_run.calls_for(record, derived, **shared)
        for task in oneshot[0]["tasks"]:
            self.assertNotIn(dag_run.LONG_WAIT_LINE, task["context"])
            self.assertNotIn(dag_run.PARKED_PREFIX, task["context"])
        for task in lasting[0]["tasks"]:
            self.assertIn(dag_run.LONG_WAIT_LINE, task["context"])

    def test_the_members_of_one_repair_group_share_a_call(self) -> None:
        """A root moves again only once its whole group is accepted, so no member finishing first lets work start."""
        with homes() as home:
            _cap(home, 4)
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api", scope=("src/api.py",)),
                                                    node("verify", role="verify", depends_on=("api",))])
            call(action="settle", run="feat", node="api", outcome="failed", reason="two defects")
            repaired = call(action="repair", run="feat", node="api", nodes=[
                node("fix-one", scope=("src/one.py",)), node("fix-two", scope=("src/two.py",))])
        self.assertEqual(_nodes(repaired), [["fix-one", "fix-two"]])

    def test_a_repair_group_goes_apart_from_a_node_that_releases_nothing_with_it(self) -> None:
        """Mutation: key `_releases` on the waiting dependents alone: the group and the leaf, none of them with a
        dependent, share a call, and the root waits for the leaf to be checked again."""
        with homes() as home:
            _cap(home, 4)
            slots_table(home)
            call(action="define", run="feat", nodes=[
                node("api", scope=("src/api.py",)), node("verify", role="verify", depends_on=("api",)),
                node("notes", depends_on=("verify",), scope=("docs/notes.md",))])
            call(action="settle", run="feat", node="api", outcome="failed", reason="two defects")
            now = time.time()
            record = record_of(home)
            added = dag_run.repair(record, dag_run.derive(record, [], now), "api", [
                node("fix-one", scope=("src/one.py",)), node("fix-two", scope=("src/two.py",))], now)
            # A leaf of the same category, ready in the same wave as the group.
            record["nodes"].append({**dag_run.new_record(PARENT, "x", "X", "", [node("leaf", scope=("src/leaf.py",))],
                                                         now)["nodes"][0]})
            calls, held = dag_run.calls_for(record, dag_run.derive(record, [], now), free_slots=4, per_call=8,
                                            omh_home=home.omh, now=now, separate=True)
        self.assertEqual(sorted(added), ["fix-one", "fix-two"])
        self.assertEqual(([row["nodes"] for row in calls], held), ([["fix-one", "fix-two"], ["leaf"]], []))


class WakeTests(unittest.TestCase):
    def _parked(self, home, moment: float, *, wait: float = 3600.0) -> dict:
        slots_table(home)
        with patch.object(dag_tool.time, "time", return_value=moment):
            call(action="define", run="feat", nodes=[node("a"), node("b", depends_on=("a",))])
            child_started(home, "feat", "a", now=moment)
            child_ended(home, "a", now=moment)
            return call(action="settle", run="feat", node="a", outcome="parked", handle="ci:run-987",
                        wake_at=moment + wait)

    def test_ready_with_the_parked_node_hands_it_out_before_its_wake_at(self) -> None:
        """Mutation: ignore `node` on ready, or leave `wake_at` as it was: nothing goes out until the deadline."""
        with homes() as home:
            moment = time.time()
            self._parked(home, moment)
            with patch.object(dag_tool.time, "time", return_value=moment + 300):
                waiting = call(action="ready", run="feat")
                woken = call(action="ready", run="feat", node="a", handle="ci:run-987")
                attempts = record_of(home)["nodes"][0]["attempts"]
                # The resumed attempt settles like any other, and what waited on the node starts.
                handoff(home, "feat", "a")
                done = call(action="settle", run="feat", node="a", outcome="accepted")
        self.assertEqual(_nodes(done), [["b"]])
        self.assertFalse(waiting["calls"])
        self.assertEqual(_nodes(woken), [["a"]])
        self.assertEqual(states(woken), {"a": "handed_out", "b": "waiting"})
        self.assertIn("Resume the still-running wait: ci:run-987", calls_by_node(woken)["a"]["context"])
        # The park keeps the deadline it asked for beside when it was ended.
        self.assertEqual((attempts[0]["outcome"], attempts[0]["wake_asked"], attempts[0]["wake_at"]),
                         ("parked", moment + 3600, moment + 300))
        self.assertEqual((attempts[1]["n"], attempts[1]["resume_handle"]), (2, "ci:run-987"))

    def test_a_node_woken_with_no_slot_free_stays_due_for_the_next_ready(self) -> None:
        with homes() as home:
            _cap(home, 1)
            moment = time.time()
            self._parked(home, moment)
            slots_table(home, running=[("deleg_other", os.getpid())])
            with patch.object(dag_tool.time, "time", return_value=moment + 300):
                held = call(action="ready", run="feat", node="a")
            slots_table(home)
            with patch.object(dag_tool.time, "time", return_value=moment + 301):
                later = call(action="ready", run="feat")
        self.assertEqual((held["calls"], held["held_for_slots"]), ([], ["a"]))
        self.assertEqual(states(held)["a"], "parked")
        self.assertEqual(_nodes(later), [["a"]])

    def test_a_park_past_its_wake_at_is_handed_out_and_keeps_its_deadline(self) -> None:
        with homes() as home:
            moment = time.time()
            self._parked(home, moment, wait=60)
            with patch.object(dag_tool.time, "time", return_value=moment + 90):
                woken = call(action="ready", run="feat", node="a")
            parked = record_of(home)["nodes"][0]["attempts"][0]
        self.assertEqual(_nodes(woken), [["a"]])
        self.assertEqual(parked["wake_at"], moment + 60)
        self.assertNotIn("wake_asked", parked)

    def test_ready_takes_a_node_only_to_end_a_park(self) -> None:
        """Mutation: let `ready node=` name any node: a waiting node could be pushed out past its parents."""
        with homes() as home:
            moment = time.time()
            self._parked(home, moment)
            before = record_of(home)
            with patch.object(dag_tool.time, "time", return_value=moment + 300):
                waiting = call(action="ready", run="feat", node="b")
                refused = {name: call(action="ready", run="feat", node=name) for name in ("nope", "Not An Id")}
            after = record_of(home)
        # A node that is not parked is no refusal: the call is a plain ready, and says why nothing was woken.
        self.assertEqual((waiting["status"], waiting["calls"], states(waiting)),
                         ("ok", [], {"a": "parked", "b": "waiting"}))
        self.assertIn("Node b is waiting, not parked, so it had no wait left to end", waiting["say"])
        self.assertEqual({name: (row["status"], row["reason"]) for name, row in refused.items()}, {
            "nope": ("refused", "unknown_node"), "Not An Id": ("refused", "invalid_node_id")})
        self.assertEqual(before, after)

    def test_the_wake_names_its_run_so_a_newer_run_with_the_same_node_is_left_alone(self) -> None:
        """Mutation: a say with no `run=`: the call goes to the conversation's newest run and this park waits on."""
        with homes() as home:
            moment = time.time()
            parked = self._parked(home, moment)
            with patch.object(dag_tool.time, "time", return_value=moment + 60):
                call(action="define", run="docs", nodes=[node("a"), node("b", depends_on=("a",))])
            with patch.object(dag_tool.time, "time", return_value=moment + 300):
                bare = call(action="ready", node="a")
                named = call(action="ready", run="feat", node="a", handle="ci:run-987")
        self.assertIn('call omh_dag action=ready run=feat node=a handle="ci:run-987":', parked["say"])
        self.assertEqual((bare["run"], bare["calls"]), ("docs", []))
        self.assertEqual((named["run"], _nodes(named)), ("feat", [["a"]]))

    def test_a_notice_that_comes_after_the_node_went_out_is_a_plain_ready(self) -> None:
        """Mutation: refuse a node that is not parked: the turn the late notice opens hands out nothing at all."""
        with homes() as home:
            moment = time.time()
            self._parked(home, moment, wait=60)
            with patch.object(dag_tool.time, "time", return_value=moment + 90):
                out = call(action="ready", run="feat")
                late = call(action="ready", run="feat", node="a", handle="ci:run-987")
        self.assertEqual(_nodes(out), [["a"]])
        self.assertEqual((late["status"], late["calls"]), ("ok", []))
        self.assertIn("Node a is handed_out, not parked", late["say"])

    def test_the_watcher_of_an_earlier_wait_does_not_end_a_later_one(self) -> None:
        """Mutation: wake on the node alone: the second park goes out while what it waits on is still running, and
        the child parks again, one of its three spent."""
        with homes() as home:
            moment = time.time()
            self._parked(home, moment, wait=60)
            with patch.object(dag_tool.time, "time", return_value=moment + 90):
                call(action="ready", run="feat")
                child_started(home, "feat", "a", now=moment + 90)
                child_ended(home, "a", now=moment + 90)
                call(action="settle", run="feat", node="a", outcome="parked", handle="ci:run-988",
                     wake_at=moment + 3690)
            with patch.object(dag_tool.time, "time", return_value=moment + 200):
                stale = call(action="ready", run="feat", node="a", handle="ci:run-987")
                kept = record_of(home)["nodes"][0]["attempts"][-1]["wake_at"]
                current = call(action="ready", run="feat", node="a", handle="ci:run-988")
        self.assertEqual((stale["calls"], states(stale)["a"], kept), ([], "parked", moment + 3690))
        self.assertIn("Node a is parked on ci:run-988, not on the wait this call names", stale["say"])
        self.assertEqual(_nodes(current), [["a"]])

    def test_a_handle_copied_with_the_quotes_the_say_printed_is_the_same_handle(self) -> None:
        for given in ('"ci:run-987"', "'ci:run-987'", " ci:run-987 ", None):
            with self.subTest(handle=given), homes() as home:
                moment = time.time()
                self._parked(home, moment)
                named = {} if given is None else {"handle": given}
                with patch.object(dag_tool.time, "time", return_value=moment + 300):
                    woken = call(action="ready", run="feat", node="a", **named)
                # No handle at all still wakes the node: the handle only keeps another wait's notice out.
                self.assertEqual(_nodes(woken), [["a"]], woken)

    def _parked_record(self, now: float) -> dict:
        record = dag_run.new_record(PARENT, "feat", "Feature", "", [node("a")], now)
        record["nodes"][0]["attempts"] = [{
            "n": 1, "handed_out_at": now, "settled_at": now, "outcome": "parked", "handle": "ci:1",
            "wake_at": now + 600, "reason": "", "provider_error": False, "fallback": False}]
        return record

    def test_a_cancelled_run_wakes_nothing(self) -> None:
        with homes():
            now = time.time()
            record = self._parked_record(now)
            # Derived before the mark: a cancelled run's parked node reads `cancelled`, and the mark is what refuses.
            derived = dag_run.derive(record, [], now)
            record["cancelled_at"] = now
            with self.assertRaises(dag_run.DagRefusal) as raised:
                dag_run.wake(record, derived, "a", now, "ci:1")
            self.assertEqual(raised.exception.reason, "run_cancelled")
            self.assertEqual(record["nodes"][0]["attempts"][0]["wake_at"], now + 600)

    def test_a_wait_that_ends_while_the_person_holds_the_run_is_kept_for_the_resume(self) -> None:
        """Mutation: refuse the wake on a paused run: the notice comes once, so after the resume the node waits out
        its whole deadline with nothing left to say the wait is over."""
        with homes():
            now = time.time()
            record = self._parked_record(now)
            record["paused_at"] = now
            derived = dag_run.derive(record, [], now)
            self.assertEqual(dag_run.wake(record, derived, "a", now + 60, "ci:1"), (True, ""))
            attempt = record["nodes"][0]["attempts"][0]
            self.assertEqual((attempt["wake_at"], attempt["wake_asked"]), (now + 60, now + 600))
            # Held: nothing goes out while the person holds the run.
            self.assertFalse(dag_run.offerable(record, dag_run.derive(record, [], now + 60), now + 60))
            # Resumed: the node is due, not waiting for the deadline it first named.
            record["paused_at"] = None
            self.assertEqual(dag_run.offerable(record, dag_run.derive(record, [], now + 61), now + 61), ["a"])


class ParkedSayTests(unittest.TestCase):
    def test_a_park_is_told_what_wakes_the_session_and_how_to_end_the_wait(self) -> None:
        """Mutation: say nothing on a park (as before): the node waits for a turn nobody arranged."""
        with homes() as home:
            slots_table(home)
            moment = 1_800_000_000.0  # 2027-01-15 08:00:00 UTC
            with patch.object(dag_tool.time, "time", return_value=moment):
                call(action="define", run="feat", nodes=[node("a"), node("b", depends_on=("a",))])
                parked = call(action="settle", run="feat", node="a", outcome="parked", handle="gh pr checks 41",
                              wake_at=moment + 1800)
        self.assertEqual(parked["say"], (
            "a: Workspace unobserved (no_workspace). Node a is parked on gh pr checks 41 and is offered again at its wake_at (2027-01-15 08:30 UTC) at the "
            "latest. Nothing wakes this session by itself, and OMH starts no timer: arm the wait now with terminal "
            "(background=true, notify=true) on a command that exits when that work ends (a CI run: `gh pr checks "
            "<number> --watch` or `gh run watch <id>`; anything else: `sleep 1800`). When its notice opens a turn, or the "
            "notice of a process the child handed to you, whatever the exit code, "
            'call omh_dag action=ready run=feat node=a handle="gh pr checks 41": the node '
            "goes out at once, before wake_at, and its child reads what the wait came to. Do not poll in the "
            "foreground."))

    def test_a_park_keeps_its_say_when_the_next_wave_is_refused(self) -> None:
        """Mutation: build the refused-wave reply from the refusal alone: nothing arms the wait, as before."""
        with homes() as home:
            slots_table(home)
            moment = 1_800_000_000.0
            with patch.object(dag_tool.time, "time", return_value=moment):
                call(action="define", run="feat", nodes=[node("a"), node("b", depends_on=("a",))])
                with patch.object(dag_tool, "_ready",
                                  side_effect=dag_run.DagRefusal("identity_unavailable", "The identity is off.")):
                    parked = call(action="settle", run="feat", node="a", outcome="parked", handle="ci:run-5",
                                  wake_at=moment + 1800)
        self.assertEqual((parked["status"], parked["next_refused"]["reason"]), ("ok", "identity_unavailable"))
        self.assertIn("Recorded a as parked, but scheduling the next wave was refused", parked["say"])
        self.assertIn('arm the wait now with terminal', parked["say"])
        self.assertIn('action=ready run=feat node=a handle="ci:run-5"', parked["say"])

    def test_a_one_shot_session_is_not_told_to_arm_a_wait_it_cannot_outlive(self) -> None:
        with homes() as home:
            slots_table(home)
            moment = 1_800_000_000.0
            budget = {"limit": 4, "spent": 0, "remaining": 4}
            with patch.object(dag_tool.time, "time", return_value=moment), \
                    patch.object(dag_tool, "oneshot_budget", return_value=budget):
                call(action="define", run="feat", nodes=[node("a"), node("b", depends_on=("a",))])
                parked = call(action="settle", run="feat", node="a", outcome="parked", handle="proc:7",
                              wake_at=moment + 1800)
        self.assertEqual(parked["say"], "a: Workspace unobserved (no_workspace). Node a is parked on proc:7 and is offered again at its wake_at "
                                        "(2027-01-15 08:30 UTC) at the latest.")


class ParkedHandoffTests(unittest.TestCase):
    """Every park leaves a handoff behind (the task tells the child to write one), in the parked attempt's file."""

    PARKED = "Built the client.\nPARKED: ci:run-9 is running; check with `gh run view 9`\nLeft: wire the CLI.\n"

    def test_a_handoff_that_still_has_its_parked_line_is_not_accepted(self) -> None:
        """Mutation: check only that the file is there: the nodes after it read work that says it is unfinished."""
        with homes() as home:
            moment = time.time()
            slots_table(home)
            with patch.object(dag_tool.time, "time", return_value=moment):
                call(action="define", run="feat", nodes=[node("a"), node("b", depends_on=("a",))])
                handoff(home, "feat", "a", self.PARKED)
                first = call(action="settle", run="feat", node="a", outcome="accepted")
                call(action="settle", run="feat", node="a", outcome="parked", handle="ci:run-9", wake_at=moment + 600)
                call(action="ready", run="feat", node="a", handle="ci:run-9")
                missing = call(action="settle", run="feat", node="a", outcome="accepted")
                handoff(home, "feat", "a", self.PARKED)
                stale = call(action="settle", run="feat", node="a", outcome="accepted")
                batch = call(action="settle", run="feat", settles=[{"node": "a", "outcome": "accepted"}])
                handoff(home, "feat", "a", "Built the client.\nCI run 9 passed.\nWired the CLI.\n")
                done = call(action="settle", run="feat", node="a", outcome="accepted")
        # A resumed child that wrote nothing is not accepted on the parked attempt's report.
        self.assertEqual(missing["reason"], "handoff_missing", missing)
        for refused in (first, stale, batch):
            self.assertEqual((refused["status"], refused["reason"]), ("refused", dag_run.HANDOFF_PARKED), refused)
        self.assertIn("Settle it parked with that wait as the handle", first["say"])
        self.assertEqual((done["status"], _nodes(done)), ("ok", [["b"]]))

    def test_the_line_stops_only_an_accept(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("a"), node("verify", role="verify", depends_on=("a",))],
                 criteria=CRITERIA, goal="Ship the export API")
            handoff(home, "feat", "a", self.PARKED)
            failed = call(action="settle", run="feat", node="a", outcome="failed", reason="the run it waited on died")
        self.assertEqual((failed["status"], failed["settled"]), ("ok", {"node": "a", "outcome": "failed"}))

    def test_a_verify_node_is_not_accepted_on_it_and_a_failed_one_keeps_its_criteria(self) -> None:
        """The criteria read and the line are one read of the file: neither hides the other."""
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("a"), node("verify", role="verify", depends_on=("a",))],
                 criteria=CRITERIA, goal="Ship the export API")
            handoff(home, "feat", "a")
            out = call(action="settle", run="feat", node="a", outcome="accepted")
            token = dag_run.attempt_token(record_of(home)["nodes"][1])
            handoff(home, "feat", "verify", (
                f"CRITERION csv #{token}: met - GET /export returned text/csv\n"
                f"CRITERION docs #{token}: unmet - the page has no export section\n"
                "PARKED: ci:run-3 is running; check with `gh run view 3`\n"))
            accepted = call(action="settle", run="feat", node="verify", outcome="accepted")
            failed = call(action="settle", run="feat", node="verify", outcome="failed", reason="docs unmet")
            criteria = record_of(home)["nodes"][1]["attempts"][-1]["criteria"]
        self.assertEqual(_nodes(out), [["verify"]])
        self.assertEqual((accepted["status"], accepted["reason"]), ("refused", dag_run.HANDOFF_PARKED), accepted)
        self.assertEqual(failed["status"], "ok", failed)
        self.assertEqual(criteria, {"csv": "met", "docs": "unmet"})

    def test_a_line_that_only_mentions_the_word_is_no_hand_back(self) -> None:
        self.assertTrue(dag_run.hands_a_wait_back(b"did half\n  PARKED: ci:1\n"))
        for marked in (b"- PARKED: ci:1", b"**PARKED:** ci:1", b"> PARKED: ci:1", b"## PARKED: ci:1", b"`PARKED:` ci:1"):
            with self.subTest(line=marked):
                self.assertTrue(dag_run.hands_a_wait_back(b"did half\n" + marked + b"\nleft: the CLI\n"))
        self.assertFalse(dag_run.hands_a_wait_back(b"The earlier attempt was PARKED: on ci:1, which passed.\n"))
        self.assertFalse(dag_run.hands_a_wait_back(b""))

    def test_a_line_quoted_in_a_fenced_block_is_no_hand_back(self) -> None:
        """Mutation: read every line alike: a node that documents this protocol can never be accepted."""
        quoted = b"Documented the hand-back:\n```\nPARKED: ci:run-9 is running\n```\nAll done.\n"
        self.assertFalse(dag_run.hands_a_wait_back(quoted))
        self.assertFalse(dag_run.hands_a_wait_back(quoted.replace(b"```", b"~~~")))
        # The block closes: a real line after it still counts.
        self.assertTrue(dag_run.hands_a_wait_back(quoted + b"PARKED: ci:run-10 is running\n"))
        # A block with a language named, and a second block after the first.
        self.assertFalse(dag_run.hands_a_wait_back(b"```text\nPARKED: ci:1\n```\nok\n```\nPARKED: ci:2\n```\n"))

    def test_only_a_block_that_opens_and_closes_hides_a_line(self) -> None:
        """Mutation: toggle on any line that starts with a fence mark: inline code on its own line, or a fence the
        child never closed, hides the real line and unfinished work is accepted."""
        inline = b"Built the client.\n```gh run view 9```\nPARKED: ci:9 is running\n"
        self.assertTrue(dag_run.hands_a_wait_back(inline))
        unclosed = b"Built the client.\n```\ngh run view 9\nPARKED: ci:9 is running\nLeft: wire the CLI.\n"
        self.assertTrue(dag_run.hands_a_wait_back(unclosed))
        # An unclosed block with no such line in it hides nothing and adds nothing.
        self.assertFalse(dag_run.hands_a_wait_back(b"Built the client.\n```\ngh run view 9\n"))


class TaskTextTests(unittest.TestCase):
    def _context(self, record: dict, home, node_id: str) -> str:
        derived = dag_run.derive(record, [], time.time())
        item = next(row for row in record["nodes"] if row["id"] == node_id)
        return dag_run.task_for(record, item, home.omh, derived)["context"]

    def test_every_task_says_a_long_wait_is_handed_back_not_slept_through(self) -> None:
        with homes() as home:
            record = dag_run.new_record(PARENT, "feat", "Feature", "", [
                node("api", scope=("src/api.py",)), node("review", role="review", depends_on=("api",)),
                node("verify", role="verify", depends_on=("api", "review"))], time.time())
            contexts = {name: self._context(record, home, name) for name in ("api", "review", "verify")}
        for name, context in contexts.items():
            with self.subTest(node=name):
                self.assertEqual(context.count(dag_run.LONG_WAIT_LINE), 1)
                self.assertNotIn(dag_run.NO_PARK_LEFT_LINE, context)
        self.assertIn(f"`{dag_run.PARKED_PREFIX}`", dag_run.LONG_WAIT_LINE)
        self.assertIn(f"{dag_run.LONG_WAIT_MINUTES} minutes", dag_run.LONG_WAIT_LINE)
        # A build node is also told to stop the background jobs it started: the one it hands back is not among them.
        self.assertIn("stop the background jobs you started", contexts["api"])
        self.assertIn("Leave that one job running whatever else you are told to stop", dag_run.LONG_WAIT_LINE)
        # Hermes ends a subagent's own background processes with it: the line names the way one outlives the child.
        self.assertIn("`process_manage` action=handoff", dag_run.LONG_WAIT_LINE)
        # The handover moves the owner only: the parent hears of the end if the job was started to notify.
        self.assertIn("only if it was started with notify=true", dag_run.LONG_WAIT_LINE)

    def test_a_node_with_no_park_left_is_told_to_finish_or_say_it_is_blocked(self) -> None:
        """Mutation: keep the hand-back line after the last park: the child stops on a park the engine refuses."""
        with homes() as home:
            record = dag_run.new_record(PARENT, "feat", "Feature", "", [node("a")], time.time())
            parks = [{"n": index, "outcome": "parked", "handle": "ci:1", "wake_at": 1.0, "settled_at": 1.0,
                      "handed_out_at": 1.0} for index in range(1, dag_run.MAX_PARKS + 1)]
            for done in range(dag_run.MAX_PARKS + 1):
                with self.subTest(parks=done):
                    record["nodes"][0]["attempts"] = parks[:done]
                    context = self._context(record, home, "a")
                    left = dag_run.MAX_PARKS - done
                    self.assertEqual(dag_run.parks_left(record["nodes"][0]), left)
                    self.assertEqual(dag_run.LONG_WAIT_LINE in context, left > 0)
                    self.assertEqual(dag_run.NO_PARK_LEFT_LINE in context, left == 0)

    def test_the_attempt_that_resumes_a_wait_is_pointed_at_what_the_earlier_one_left(self) -> None:
        with homes() as home:
            moment = time.time()
            slots_table(home)
            with patch.object(dag_tool.time, "time", return_value=moment):
                call(action="define", run="feat", nodes=[node("a")])
                call(action="settle", run="feat", node="a", outcome="parked", handle="ci:run-9",
                     wake_at=moment + 600)
                woken = call(action="ready", run="feat", node="a", handle="ci:run-9")
        context = calls_by_node(woken)["a"]["context"]
        # The parked attempt's file, beside the one this attempt's own handoff line names (the tool resolves the path).
        own = context.split("write your report to ")[1].split(": what you did")[0]
        self.assertTrue(own.endswith("a.2.md"), own)
        path = own.replace("a.2.md", "a.md")
        self.assertIn(
            "Resume the still-running wait: ci:run-9. Check its result before starting any replacement work. What "
            f"the earlier attempt left to do is in its handoff at {path}: read it first, and when you finish, write "
            "your own handoff, keeping what that attempt reported and dropping its "
            f"`{dag_run.PARKED_PREFIX}` line (a handoff that still has one is not accepted).", context)

    def test_every_node_of_a_run_with_criteria_reads_them_in_the_shared_block(self) -> None:
        """Mutation: list the criteria for the verify node alone (as before): a builder learns them from a failed
        check."""
        raw = [node("api", scope=("src/api.py",)), node("docs", scope=("docs/api.md",)),
               node("review", role="review", depends_on=("api", "docs")),
               node("verify", role="verify", depends_on=("api", "docs", "review"))]
        with homes() as home:
            record = dag_run.new_record(PARENT, "feat", "Feature", "Ship the export API", raw, time.time(),
                                        criteria=CRITERIA)
            contexts = {str(item["id"]): self._context(record, home, str(item["id"])) for item in record["nodes"]}
        head = "\n".join([
            "Run goal (saved):\nShip the export API\n",
            "The run goal is acceptance context, not permission to widen your SCOPE.",
            "",
            dag_run.CRITERIA_HEAD_LINE,
            "- csv: The export API returns CSV",
            "- docs: The docs page names it",
            "",
            "Stay inside your SCOPE: other parts of this run work at the same time. If you cannot finish, "
            "say plainly that you are blocked and why; do not report blocked work as done.",
            "",
            "",
        ])
        for name, context in contexts.items():
            with self.subTest(node=name):
                self.assertTrue(context.startswith(head), context[:700])
        self.assertIn("They do not widen your SCOPE.", dag_run.CRITERIA_HEAD_LINE)
        # The verify node still gets its own list with the line format its handoff is read by.
        self.assertEqual(contexts["verify"].count("- csv: The export API returns CSV"), 2)
        self.assertEqual(contexts["api"].count("- csv: The export API returns CSV"), 1)
        self.assertNotIn("CRITERION <id>", contexts["api"])

    def test_a_run_without_criteria_has_no_criteria_block(self) -> None:
        with homes() as home:
            record = dag_run.new_record(PARENT, "feat", "Feature", "Ship it", [node("a")], time.time())
            context = self._context(record, home, "a")
        self.assertNotIn(dag_run.CRITERIA_HEAD_LINE, context)

    def test_an_exported_builder_reads_the_criteria_too(self) -> None:
        raw = [node("api", scope=("src/api.py",), owner="codex"), node("verify", role="verify", depends_on=("api",))]
        record = dag_run.new_record(PARENT, "feat", "Feature", "Ship the export API", raw, time.time(),
                                    criteria=CRITERIA)
        units = [{"unit_id": "api"}]
        self.assertEqual(dag_tool.export_goal(record, units).split("\n")[:7], [
            "DAG run Feature: Ship the export API",
            "Each unit's instructions follow under its unit id; do only your own unit's.",
            "",
            dag_run.CRITERIA_HEAD_LINE,
            "- csv: The export API returns CSV",
            "- docs: The docs page names it",
            "",
        ])
        bare = dag_run.new_record(PARENT, "bare", "Feature", "Ship the export API", raw, time.time())
        self.assertNotIn(dag_run.CRITERIA_HEAD_LINE, dag_tool.export_goal(bare, units))


class GuidanceTests(unittest.TestCase):
    """What the parent is told in the skill: the engine hands a wait back only when the parent settles it parked."""

    def test_the_skill_names_the_handed_back_wait_and_how_it_resumes(self) -> None:
        steps = " ".join(DEFINITION.opening_steps)
        self.assertIn(f"`{dag_run.PARKED_PREFIX}`", steps)
        self.assertIn("settled `parked`", steps)
        loop = " ".join(run_loop_reference().split())
        for phrase in (f"`{dag_run.PARKED_PREFIX}`", "background=true, notify=true", "action=ready run=<run> node=<id> handle=<handle>", "whatever the exit code",
                       "before `wake_at`", "OMH starts no timer", "release different work", "`handoff_parked`"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, loop)

    def test_the_tool_schema_names_the_early_wake(self) -> None:
        """One clause on the parameter: the settle that parks a node says the call in full (`_parked_say`)."""
        self.assertIn("ready: a parked node whose wait ended",
                      dag_tool.OMH_DAG_SCHEMA["parameters"]["properties"]["node"]["description"])

    def test_the_skill_explains_joined_turn_batch_grouping(self) -> None:
        steps = " ".join(DEFINITION.opening_steps)
        self.assertIn("In a joined turn", steps)
        self.assertIn("same `tasks` array", steps)
        self.assertIn("same category and optional identity", steps)


class JoinedBatchFragmentationTests(unittest.TestCase):
    """Issue #3608: distinguish ready nodes from parallel batches in joined Hermes Kanban turns."""

    def test_calls_for_groups_matching_nodes_splits_mismatched_and_withholds_dependent(self) -> None:
        with homes() as home:
            now = time.time()
            # 1. Split by optional identity on A only: [[a], [b]], verify withheld
            split_id = dag_run.new_record(PARENT, "split-id", "Split", "Goal", [
                {**node("a", category="unspecified-high", scope=()), "identity": "builtin:researcher"},
                node("b", category="unspecified-high", scope=()),
                node("verify", role="verify", category="unspecified-high", scope=(), depends_on=("a", "b")),
            ], now)
            calls_split, held_split = dag_run.calls_for(
                split_id, dag_run.derive(split_id, [], now),
                free_slots=10, per_call=10, omh_home=home.omh, now=now, task_budget=10,
            )
            self.assertEqual([c["nodes"] for c in calls_split], [["a"], ["b"]])
            self.assertEqual(held_split, [])
            lint_id = dag_run.joined_batch_lint(split_id)
            self.assertEqual(len(lint_id), 1)
            self.assertIn("joined_batch_split:layer 0 (a,b)", lint_id[0])
            self.assertIn("by identity", lint_id[0])

            # 2. Grouped when both omit optional identity: [[a, b]], verify withheld
            grouped = dag_run.new_record(PARENT, "grouped", "Grouped", "Goal", [
                node("a", category="unspecified-high", scope=()),
                node("b", category="unspecified-high", scope=()),
                node("verify", role="verify", category="unspecified-high", scope=(), depends_on=("a", "b")),
            ], now)
            calls_grouped, held_grouped = dag_run.calls_for(
                grouped, dag_run.derive(grouped, [], now),
                free_slots=10, per_call=10, omh_home=home.omh, now=now, task_budget=10,
            )
            self.assertEqual([c["nodes"] for c in calls_grouped], [["a", "b"]])
            self.assertEqual(held_grouped, [])
            self.assertEqual(dag_run.joined_batch_lint(grouped), [])

            # 3. Split by category (quick vs unspecified-low) even if both map to the same model: never merged
            split_cat = dag_run.new_record(PARENT, "split-cat", "SplitCat", "Goal", [
                node("a", category="quick", scope=()),
                node("b", category="unspecified-low", scope=()),
                node("verify", role="verify", category="unspecified-high", scope=(), depends_on=("a", "b")),
            ], now)
            calls_cat, _ = dag_run.calls_for(
                split_cat, dag_run.derive(split_cat, [], now),
                free_slots=10, per_call=10, omh_home=home.omh, now=now, task_budget=10,
            )
            self.assertEqual([c["nodes"] for c in calls_cat], [["a"], ["b"]])
            lint_cat = dag_run.joined_batch_lint(split_cat)
            self.assertEqual(len(lint_cat), 1)
            self.assertIn("by category", lint_cat[0])

    def test_joined_batch_lint_preserves_local_only_boundary(self) -> None:
        now = time.time()
        record = dag_run.new_record(PARENT, "local-split", "Local", "Goal", [
            {**node("a", category="unspecified-high", scope=()), "local": True},
            {**node("b", category="unspecified-high", scope=()), "local": False},
            node("verify", role="verify", category="unspecified-high", scope=(), depends_on=("a", "b")),
        ], now)
        self.assertEqual(dag_run.joined_batch_lint(record), [])

    def test_joined_turns_without_a_child_cap_still_get_planning_advice(self) -> None:
        for mode in ("kanban", "uncapped", "finite", "lasting"):
            with self.subTest(mode=mode), homes() as home, patch.dict(os.environ, {
                "HERMES_KANBAN_TASK": "t_12345678" if mode == "kanban" else "",
            }), patch.object(dag_tool, "_single_query_session", return_value=mode == "uncapped"), patch_modules({
                "gateway.session_finite": SimpleNamespace(finite_turn_required=lambda: mode == "finite"),
            }):
                slots_table(home)
                (home.hermes / "config.yaml").write_text("delegation:\n  oneshot_max_children: 0\n", encoding="utf-8")
                self.assertIsNone(dag_tool.oneshot_budget(home.hermes, [PARENT]))
                result = call(action="define", run="plan", nodes=[node("a"), node("b", category="unspecified-low")])
                self.assertEqual(any(item.startswith("joined_batch_split:") for item in result["lint"]),
                                 mode != "lasting", result)
                self.assertEqual(_nodes(result), [["a"], ["b"]])

    def test_only_an_admitted_build_owner_removes_a_native_sibling(self) -> None:
        record = dag_run.new_record(PARENT, "owned", "Owned", "Goal", [
            node("a", category="quick", scope=("a.py",), owner="codex"),
            node("b", category="unspecified-low", scope=("b.py",)),
        ], time.time())
        self.assertEqual(len(dag_run.joined_batch_lint(record)), 1)
        record["owners"] = ["codex"]
        self.assertEqual(dag_run.joined_batch_lint(record), [])

    def test_define_emits_joined_batch_lint_only_in_joined_mode(self) -> None:
        with homes() as home:
            slots_table(home)
            nodes = [
                node("a", category="quick", scope=()),
                node("b", category="unspecified-low", scope=()),
                node("verify", role="verify", category="unspecified-high", scope=(), depends_on=("a", "b")),
            ]
            lasting = call(action="define", run="lasting", nodes=nodes)
            self.assertFalse(any(item.startswith("joined_batch_split:") for item in lasting["lint"]))

            budget = {"limit": 10, "spent": 0, "remaining": 10}
            with patch.object(dag_tool, "oneshot_budget", return_value=budget):
                joined = call(action="define", run="joined", nodes=nodes)
            self.assertTrue(any(item.startswith("joined_batch_split:") for item in joined["lint"]))
            self.assertEqual(_nodes(joined), [["a"], ["b"]])


if __name__ == "__main__":
    unittest.main()
