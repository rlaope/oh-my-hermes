"""The dag tree's run row: `x` twice pauses the whole run, `r` resumes it, and Esc says the children keep running.

Every case drives a real `App` through `_on_input` over the recording client from `test_tui_modes`, with the
sweep run of `test_tui_dag_tree` as the HUD's graph. The durable half (`dag_pause`) is a recording stand-in here,
so each case reads exactly what the keys asked of it and of Hermes; `EndToEndTests` runs the same keys over the
real record under throwaway homes (`_delegation_state.homes`), never the person's own.

What the keys must never do: interrupt a child of another run, call a child stopped because Hermes took the
request, or interrupt anything when the pause could not be recorded.
"""

from __future__ import annotations

import time
import unittest
from unittest import mock

from _delegation_state import PARENT, homes, start, stop
from test_dag_pause import GRAPH, RUN as REAL_RUN, at, attempts, child, record_of, stopped
from test_dag_tool import handoff, slots_table
from test_tui_agent_view import agent_event, mode_row, view_text, with_graph
from test_tui_dag_tree import NODES, RUN, node_id, subagent_id, sweep, tree_app
from test_tui_modes import SID, answer, drawn, make_app, notices
from omh.plugin_bundle.omh.delegation_graph import build_delegation_graph
from omh.tui.agent_view import RUN_HINT, RUN_PAUSED_HINT
from omh.tui.dag_tree import RUN_KEY
from omh.tui.gateway import Response
from omh.tui.keys import CHAR, DOWN, ESCAPE, UP, Key
from omh.tui.transcript import NOTICE_WARN

RUNNING = ("group-1", "group-2", "group-3-fix")  # the sweep's lanes whose child is running


def setUpModule() -> None:
    patch = mock.patch("omh.tui.agent_view.TREE_ROWS", 10**6)
    patch.start()
    unittest.addModuleCleanup(patch.stop)


class Control:
    """`dag_pause` as the TUI calls it, recording each call and answering what the case sets."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.pause_answer: dict = {"status": "paused", "run": RUN, "name": RUN, "already": False, "resuming": [],
                                   "children": [{"node": key, "subagent_id": subagent_id(key)} for key in RUNNING]}
        self.resume_answer: dict = {"status": "resumed", "run": RUN, "name": RUN, "redo": ["group-1", "group-2"],
                                    "stopping": [], "was_paused": True}
        self.stop_answer: dict = {"status": "recorded", "run": RUN, "node": "group-1"}

    def pause(self, omh_home, hermes_home, session, run, also) -> dict:
        self.calls.append(("pause", session, run, {key: list(value) for key, value in also.items()}))
        return self.pause_answer

    def resume(self, omh_home, hermes_home, session, run) -> dict:
        self.calls.append(("resume", session, run))
        return self.resume_answer

    def stop(self, omh_home, hermes_home, session, run, node, subagent) -> dict:
        self.calls.append(("stop", session, run, node, subagent))
        return self.stop_answer


def controlled(app) -> Control:
    control = Control()
    app.pause_dag_run, app.resume_dag_run, app.stop_dag_node = control.pause, control.resume, control.stop
    app.stored_id = "stored-1"
    return control


def run_app(*, busy: bool = True, nodes: dict = NODES, paused: bool = False, children: bool = True):
    app, client = tree_app(nodes=nodes, children=children)
    control = controlled(app)
    app.turn_pending = busy
    if paused:
        with_graph(app, {**sweep(nodes), "dag_paused": True, "dag_open": True})
    drawn(app)
    return app, client, control


def to_run_row(app) -> None:
    """Down into the tree, then Up to its top row: the run's own."""
    app._on_input(Key(DOWN))
    for _ in range(40):
        if app.tree_selected == RUN_KEY:
            return
        app._on_input(Key(UP))
    raise AssertionError(f"Up never reached the run row; it stopped on {app.tree_selected!r}")


def interrupts(client) -> list[str]:
    return [params["subagent_id"] for params in client.named("subagent.interrupt")]


def answer_call(app, client, method: str, which: int, result: dict | None = None, error: dict | None = None) -> None:
    """Answer the `which`-th call of `method` (0-based), whenever it was sent."""
    ids = [number for number, (name, _params) in enumerate(client.calls, 1) if name == method]
    app._on_response(Response(ids[which], result, error))


class EscTests(unittest.TestCase):
    """Esc stops the parent's turn and nothing else, as before; now it also says the children go on."""

    def test_esc_stops_only_the_turn_and_says_how_many_children_keep_running(self) -> None:
        app, client, control = run_app()
        app._on_input(Key(ESCAPE))
        self.assertEqual([name for name, _params in client.calls], ["session.interrupt"])
        self.assertEqual(control.calls, [])
        said = notices(app)[-1]
        self.assertIn("3 children of dag run sweep keep running", said)
        self.assertIn("x twice", said)
        self.assertIn("run row", said)

    def test_esc_counts_a_child_hermes_still_has_queued(self) -> None:
        """A node the graph does not read as running yet, whose child the roster holds unfinished, goes on too."""
        idle = {key: (*values[:5], "waiting", "ready", None, None, "") if values[5] == "running" else values
                for key, values in NODES.items()}
        app, _client, _control = run_app(nodes=idle, children=False)
        agent_event(app, "start", "sa-queued", goal=f"PR group 1 [dag:{RUN}/group-1]", model="m",
                    child_session_id="child-queued", tool_count=0)
        drawn(app)
        app._on_input(Key(ESCAPE))
        self.assertIn("1 child of dag run sweep keeps running", notices(app)[-1])

    def test_esc_says_nothing_of_children_when_none_runs_or_the_run_is_paused(self) -> None:
        idle = {key: (*values[:5], "waiting", "ready", None, None, "") if values[5] == "running" else values
                for key, values in NODES.items()}
        # No node of the graph runs and the roster holds no child of the run; and a run the person already holds.
        for app, client, _control in (run_app(nodes=idle, children=False), run_app(paused=True)):
            before = len(notices(app))
            app._on_input(Key(ESCAPE))
            self.assertEqual(client.named("session.interrupt"), [{"session_id": SID}])
            self.assertEqual([text for text in notices(app)[before:] if "keep running" in text], [])

    def test_esc_with_no_dag_run_says_nothing_new(self) -> None:
        app, client = make_app(busy=True)
        app._on_input(Key(ESCAPE))
        self.assertEqual(client.named("session.interrupt"), [{"session_id": SID}])
        self.assertEqual(notices(app), [])


class RunRowTests(unittest.TestCase):
    def test_up_reaches_the_run_row_and_the_info_line_names_its_keys(self) -> None:
        app, client, control = run_app()
        to_run_row(app)
        self.assertIn(RUN_HINT, mode_row(app))
        self.assertTrue(view_text(app)[0].lstrip("❯› ").startswith("DAG · sweep"), view_text(app)[0])
        app._on_input(Key(UP))  # the top: Up stops there
        self.assertEqual(app.tree_selected, RUN_KEY)
        for key in (Key(CHAR, "s"), Key(CHAR, " ")):  # no child and no fold: these do nothing on it
            app._on_input(key)
        self.assertEqual((client.calls, control.calls, app.agent_steer, app.tree_selected), ([], [], None, RUN_KEY))

    def test_x_asks_once_and_a_second_x_pauses_this_runs_children_and_stops_the_turn(self) -> None:
        app, client, control = run_app()
        to_run_row(app)
        app._on_input(Key(CHAR, "x"))
        self.assertEqual((client.calls, control.calls), ([], []))
        self.assertIn("x again pauses run sweep", mode_row(app))
        app._on_input(Key(CHAR, "x"))
        self.assertEqual(control.calls, [("pause", "stored-1", RUN, {
            "group-1": [subagent_id("group-1")], "group-2": [subagent_id("group-2")],
            "group-3-fix": [subagent_id("group-3-fix")]})])
        self.assertEqual(sorted(interrupts(client)), sorted(subagent_id(key) for key in RUNNING))
        self.assertEqual(client.named("session.interrupt"), [{"session_id": SID}])
        self.assertTrue(app.interrupting)
        # Hermes taking a request is not a child having stopped: the notice waits for the answers and says only that.
        self.assertEqual([text for text in notices(app) if "Paused dag run" in text], [])
        for which in range(3):
            answer_call(app, client, "subagent.interrupt", which, {"found": True})
        said = notices(app)[-1]
        self.assertIn("Paused dag run sweep", said)
        self.assertIn("Hermes took the interrupt for 3 children", said)
        self.assertIn("r on the run row resumes", said)
        self.assertNotIn("stopped 3", said)
        self.assertEqual([text for text in notices(app) if "keep running" in text], [], "the Esc line is not said")

    def test_another_runs_child_and_a_finished_child_are_never_named(self) -> None:
        app, client, control = run_app()
        agent_event(app, "start", "sa-other", goal="Other work [dag:other/x]", model="m", child_session_id="c-other",
                    tool_count=0)
        agent_event(app, "start", "sa-helper", goal="A helper beside the run", model="m", child_session_id="c-help",
                    tool_count=0)
        drawn(app)
        to_run_row(app)
        app._on_input(Key(CHAR, "x"))
        app._on_input(Key(CHAR, "x"))
        named = control.calls[0][3]
        self.assertEqual(sorted(named), ["group-1", "group-2", "group-3-fix"])  # not inventory or group-3: finished
        self.assertNotIn("sa-other", interrupts(client))
        self.assertNotIn("sa-helper", interrupts(client))
        self.assertNotIn(subagent_id("inventory"), interrupts(client))

    def test_a_queued_child_of_this_run_is_named_so_its_stop_can_be_told(self) -> None:
        app, client, control = run_app()
        agent_event(app, "spawn_requested", "sa-queued", goal=f"PR group 4 [dag:{RUN}/group-4]", model="m",
                    child_session_id="c-queued")
        drawn(app)
        control.pause_answer["children"].append({"node": "group-4", "subagent_id": "sa-queued"})
        to_run_row(app)
        app._on_input(Key(CHAR, "x"))
        app._on_input(Key(CHAR, "x"))
        self.assertEqual(control.calls[0][3]["group-4"], ["sa-queued"])
        self.assertIn("sa-queued", interrupts(client))

    def test_only_what_the_record_names_is_interrupted(self) -> None:
        # The record is the scope: a child it does not name (the roster is stale, or holds another run's) is left.
        app, client, control = run_app()
        control.pause_answer["children"] = [{"node": "group-1", "subagent_id": subagent_id("group-1")},
                                            {"node": "group-9", "subagent_id": "sa-from-the-ledger"}]
        to_run_row(app)
        app._on_input(Key(CHAR, "x"))
        app._on_input(Key(CHAR, "x"))
        self.assertEqual(interrupts(client), [subagent_id("group-1"), "sa-from-the-ledger"])

    def test_a_pause_with_no_child_running_says_so_at_once(self) -> None:
        app, client, control = run_app()
        control.pause_answer["children"] = []
        to_run_row(app)
        app._on_input(Key(CHAR, "x"))
        app._on_input(Key(CHAR, "x"))
        self.assertEqual(interrupts(client), [])
        self.assertIn("Paused dag run sweep: no child of it was running", notices(app)[-1])

    def test_finished_refused_and_unanswered_children_are_each_said_as_what_they_are(self) -> None:
        app, client, control = run_app()
        to_run_row(app)
        app._on_input(Key(CHAR, "x"))
        app._on_input(Key(CHAR, "x"))
        answer_call(app, client, "subagent.interrupt", 0, {"found": True})
        answer_call(app, client, "subagent.interrupt", 1, {"found": False})
        self.assertEqual([text for text in notices(app) if "Paused dag run" in text], [], "one answer is still out")
        answer_call(app, client, "subagent.interrupt", 2, error={"code": 4003, "message": "not this session's child."})
        said = notices(app, NOTICE_WARN)[-1]
        self.assertIn("Hermes took the interrupt for 1 child", said)
        self.assertIn("1 had already finished", said)
        self.assertIn("1 was not interrupted (not this session's child)", said)
        self.assertIn("keeps running", said)
        self.assertIn("x on the run row asks again", said)

    def test_a_gateway_that_goes_away_mid_pause_still_gets_the_pause_said(self) -> None:
        """Interrupts the exited gateway never answered are said as not interrupted; the pause is never left unsaid."""
        app, client, control = run_app()
        to_run_row(app)
        app._on_input(Key(CHAR, "x"))
        app._on_input(Key(CHAR, "x"))
        answer_call(app, client, "subagent.interrupt", 0, {"found": True})
        self.assertEqual([text for text in notices(app) if "Paused dag run" in text], [])
        app._settle_lost_calls()
        said = notices(app, NOTICE_WARN)[-1]
        self.assertIn("Paused dag run sweep", said)
        self.assertIn("Hermes took the interrupt for 1 child", said)
        self.assertIn("2 were not interrupted (Hermes went away before it answered)", said)
        self.assertEqual(app.pause_tallies, [])
        app._settle_lost_calls()
        self.assertEqual(len([text for text in notices(app) if "Paused dag run" in text]), 1, "said once")

    def test_with_no_live_session_nothing_is_recorded_and_the_pause_is_refused(self) -> None:
        """A recorded ask no interrupt follows would later read that child's stop as the person's."""
        app, client, control = run_app(busy=False)
        to_run_row(app)
        app.sid = ""
        app._on_input(Key(CHAR, "x"))
        app._on_input(Key(CHAR, "x"))
        self.assertEqual(control.calls, [])
        self.assertEqual(client.calls, [])
        said = notices(app, NOTICE_WARN)[-1]
        self.assertIn("Run sweep was not paused", said)
        self.assertIn("no live Hermes session", said)

    def test_x_again_on_a_paused_run_reaches_its_children_and_leaves_the_turn_alone(self) -> None:
        """The turn running then is one the person started after the pause; the confirmation names children only."""
        app, client, control = run_app(busy=True, paused=True)
        control.pause_answer = {**control.pause_answer, "already": True,
                                "children": [{"node": "group-1", "subagent_id": subagent_id("group-1")}]}
        app._on_input(Key(DOWN))
        self.assertEqual(app.tree_selected, RUN_KEY)
        app._on_input(Key(CHAR, "x"))
        self.assertIn("x again interrupts", mode_row(app))
        app._on_input(Key(CHAR, "x"))
        self.assertEqual(interrupts(client), [subagent_id("group-1")])
        self.assertEqual(client.named("session.interrupt"), [])
        self.assertFalse(app.interrupting)

    def test_a_pause_that_cannot_be_recorded_interrupts_nothing(self) -> None:
        app, client, control = run_app()
        control.pause_answer = {"status": "refused", "reason": "dag_store_unavailable",
                                "say": "The dag run record could not be reached, so nothing was recorded."}
        to_run_row(app)
        app._on_input(Key(CHAR, "x"))
        app._on_input(Key(CHAR, "x"))
        self.assertEqual(client.calls, [])
        self.assertFalse(app.interrupting)
        said = notices(app, NOTICE_WARN)[-1]
        self.assertIn("Run sweep was not paused", said)
        self.assertIn("could not be reached", said)
        self.assertIn("Nothing was interrupted", said)

    def test_with_the_parent_idle_the_run_is_paused_all_the_same(self) -> None:
        app, client, control = run_app(busy=False)
        to_run_row(app)
        app._on_input(Key(CHAR, "x"))
        app._on_input(Key(CHAR, "x"))
        self.assertEqual(len(control.calls), 1)
        self.assertEqual(len(interrupts(client)), 3)
        # No turn runs, but Hermes is still told: its latch keeps a completion from opening one on its own.
        self.assertEqual(client.named("session.interrupt"), [{"session_id": SID}])
        self.assertFalse(app.interrupting, "no turn is stopping, so no `interrupting…` row")

    def test_any_other_key_ends_the_question(self) -> None:
        app, client, control = run_app()
        to_run_row(app)
        app._on_input(Key(CHAR, "x"))
        app._on_input(Key(DOWN))
        app._on_input(Key(UP))
        self.assertEqual(app.tree_selected, RUN_KEY)
        self.assertIn(RUN_HINT, mode_row(app))
        app._on_input(Key(CHAR, "x"))
        self.assertEqual((client.calls, control.calls), ([], []), "a first x again, not the second")

    def test_leaving_the_tree_ends_the_question_too(self) -> None:
        app, client, control = run_app()
        to_run_row(app)
        app._on_input(Key(CHAR, "x"))
        app._on_input(Key(ESCAPE))  # leaves the tree; the turn is not stopped by this Esc
        self.assertIsNone(app.tree_selected)
        to_run_row(app)
        app._on_input(Key(CHAR, "x"))
        self.assertEqual((client.calls, control.calls), ([], []))

    def test_a_question_asked_of_one_run_does_not_confirm_another(self) -> None:
        app, client, control = run_app()
        to_run_row(app)
        app._on_input(Key(CHAR, "x"))
        # The HUD moves to another run between the two presses.
        other = sweep()
        for item in other["nodes"]:
            item["id"] = str(item["id"]).replace(f"d:{RUN}:", "d:later:")
        other["edges"] = [{**edge, "from": str(edge["from"]).replace(f"d:{RUN}:", "d:later:"),
                           "to": str(edge["to"]).replace(f"d:{RUN}:", "d:later:")} for edge in other["edges"]]
        with_graph(app, other)
        app._on_input(Key(CHAR, "x"))
        self.assertEqual((client.calls, control.calls), ([], []), "the second x asks about the new run")
        app._on_input(Key(CHAR, "x"))
        self.assertEqual(control.calls[0][:3], ("pause", "stored-1", "later"))


class ResumeTests(unittest.TestCase):
    def test_a_paused_run_says_so_and_down_opens_on_its_row(self) -> None:
        app, client, control = run_app(busy=False, paused=True)
        self.assertIn("paused", view_text(app)[0])
        self.assertIn("run paused", mode_row(app))
        app._on_input(Key(DOWN))
        self.assertEqual(app.tree_selected, RUN_KEY)
        self.assertIn(RUN_PAUSED_HINT, mode_row(app))

    def test_r_resumes_the_run_and_sends_the_prompt_that_goes_on_with_it(self) -> None:
        app, client, control = run_app(busy=False, paused=True)
        app._on_input(Key(DOWN))
        app._on_input(Key(CHAR, "r"))
        self.assertEqual(control.calls, [("resume", "stored-1", RUN)])
        self.assertEqual([params["text"] for params in client.named("prompt.submit")], ["continue"])
        said = notices(app)[-1]
        self.assertIn("Resumed dag run sweep", said)
        self.assertIn("2 stopped nodes run again", said)
        self.assertIsNone(app.tree_selected)

    def test_children_that_have_not_reported_their_stop_are_named(self) -> None:
        app, client, control = run_app(busy=False, paused=True)
        control.resume_answer.update(redo=["group-1"], stopping=["group-2"])
        app._on_input(Key(DOWN))
        app._on_input(Key(CHAR, "r"))
        said = notices(app)[-1]
        self.assertIn("1 stopped node runs again", said)
        self.assertIn("1 child has not reported its stop yet", said)
        self.assertIn("r again", said)

    def test_a_refused_resume_sends_nothing(self) -> None:
        app, client, control = run_app(busy=False, paused=True)
        control.resume_answer = {"status": "refused", "reason": "dag_store_unavailable",
                                 "say": "The dag run record could not be reached, so nothing was recorded."}
        app._on_input(Key(DOWN))
        app._on_input(Key(CHAR, "r"))
        self.assertEqual(client.calls, [])
        self.assertIn("Run sweep was not resumed", notices(app, NOTICE_WARN)[-1])
        self.assertEqual(app.tree_selected, RUN_KEY)

    def test_r_on_a_run_with_nothing_to_resume_says_so_and_sends_nothing(self) -> None:
        app, client, control = run_app(busy=False)
        control.resume_answer = {"status": "refused", "reason": "nothing_to_resume",
                                 "say": "This run is not paused and no node of it was stopped by the person."}
        to_run_row(app)
        app._on_input(Key(CHAR, "r"))
        self.assertEqual(client.calls, [])
        self.assertIn("not paused", notices(app)[-1])

    def test_r_on_a_node_row_does_nothing(self) -> None:
        app, client, control = run_app(busy=False, paused=True)
        app._on_input(Key(DOWN))
        app._on_input(Key(DOWN))
        self.assertNotEqual(app.tree_selected, RUN_KEY)
        app._on_input(Key(CHAR, "r"))
        self.assertEqual((client.calls, control.calls), ([], []))

    def test_a_resume_while_a_turn_runs_queues_the_prompt_behind_it(self) -> None:
        app, client, control = run_app(busy=True, paused=True)
        app._on_input(Key(DOWN))
        app._on_input(Key(CHAR, "r"))
        self.assertEqual(control.calls, [("resume", "stored-1", RUN)])
        self.assertEqual(client.named("prompt.submit"), [])
        self.assertEqual([line.text for line in app.queued], ["continue"])


class SingleNodeTests(unittest.TestCase):
    """`x` on one node's child: the ask is recorded first, so the run reads its stop as the person's, not a failure."""

    def focused(self):
        app, client, control = run_app()
        app._on_input(Key(DOWN))
        self.assertEqual(app.tree_selected, node_id("group-1"))
        return app, client, control

    def test_the_ask_is_recorded_before_hermes_is_asked(self) -> None:
        app, client, control = self.focused()
        app._on_input(Key(CHAR, "x"))
        self.assertEqual((client.calls, control.calls), ([], []))
        app._on_input(Key(CHAR, "x"))
        self.assertEqual(control.calls, [("stop", "stored-1", RUN, "group-1", subagent_id("group-1"))])
        self.assertEqual(client.calls, [("subagent.interrupt", {"session_id": SID,
                                                               "subagent_id": subagent_id("group-1")})])
        answer(app, client, {"found": True})
        said = notices(app)[-1]
        self.assertIn("Interrupted PR group 1.", said)
        self.assertIn("r on the run row", said)

    def test_an_ask_that_cannot_be_recorded_is_said_and_the_child_is_still_interrupted(self) -> None:
        app, client, control = self.focused()
        control.stop_answer = {"status": "refused", "reason": "dag_store_unavailable",
                               "say": "The dag run record could not be reached, so nothing was recorded."}
        app._on_input(Key(CHAR, "x"))
        app._on_input(Key(CHAR, "x"))
        self.assertEqual(interrupts(client), [subagent_id("group-1")])
        self.assertIn("will read its stop as a failure", notices(app, NOTICE_WARN)[-1])
        answer(app, client, {"found": True})
        self.assertEqual(notices(app)[-1], "Interrupted PR group 1.")

    def test_a_child_that_had_already_finished_is_said_as_that(self) -> None:
        app, client, control = self.focused()
        app._on_input(Key(CHAR, "x"))
        app._on_input(Key(CHAR, "x"))
        answer(app, client, {"found": False})
        self.assertEqual(notices(app)[-1], "PR group 1 had already finished.")

    def test_a_helper_outside_the_run_records_nothing(self) -> None:
        app, client, control = run_app()
        agent_event(app, "start", "sa-helper", goal="A helper beside the run", model="m", child_session_id="c-help",
                    tool_count=0)
        drawn(app)
        app._on_input(Key(DOWN))
        for _ in range(40):
            if app.tree_state is not None and app.tree_state.agents.get(app.tree_selected or "") == "sa-helper":
                break
            app._on_input(Key(DOWN))
        self.assertEqual(app.tree_state.agents.get(app.tree_selected), "sa-helper")
        app._on_input(Key(CHAR, "x"))
        app._on_input(Key(CHAR, "x"))
        self.assertEqual(control.calls, [])
        self.assertEqual(interrupts(client), ["sa-helper"])


class WithoutHomesTests(unittest.TestCase):
    """With no OMH home or stored session to record under, the real control refuses: nothing is read or written
    anywhere, least of all in the person's own home, and nothing is interrupted."""

    def test_the_run_row_refuses_and_interrupts_nothing(self) -> None:
        app, client = tree_app()
        self.assertNotIn("OMH_HOME", app.environ)
        to_run_row(app)
        app._on_input(Key(CHAR, "x"))
        app._on_input(Key(CHAR, "x"))
        self.assertEqual(client.calls, [])
        self.assertIn("Run sweep was not paused", notices(app, NOTICE_WARN)[-1])


class EndToEndTests(unittest.TestCase):
    """The same keys over the real record, ledger and graph, under throwaway homes."""

    def app_over(self, home, moment: float):
        app, client = make_app(busy=False, rows=72, cols=120, clock=lambda: 0.0,
                               environ={"OMH_HOME": str(home.omh), "HERMES_HOME": str(home.hermes)})
        app.stored_id = PARENT
        self.show(app, home, moment)
        return app, client

    def show(self, app, home, moment: float) -> dict:
        graph = build_delegation_graph(home.omh, home.hermes, PARENT, now=moment)
        self.assertEqual(graph["status"], "active", graph)
        with_graph(app, graph)
        drawn(app)
        return graph

    def test_pause_then_resume_through_the_keys(self) -> None:
        t0 = time.time() - 600
        with homes() as home:
            slots_table(home)
            # A child of an earlier run in the same conversation, and of the roster: never this pause's. (The graph
            # draws the conversation's newest run, so the other one is the older.)
            at(t0 - 20, action="define", run="other", name="Other", nodes=[GRAPH[0]])
            start(home, "child-z", "sa-z", "Node a [dag:other/a]", now=t0 - 19)
            self.assertEqual(at(t0, action="define", run=REAL_RUN, name="Feature", goal="ship the feature",
                                nodes=GRAPH)["status"], "ok")
            for key in ("a", "b", "c"):
                child(home, key, t0 + 1)
            stopped(home, "a", "completed", t0 + 5)
            handoff(home, REAL_RUN, "a")
            at(t0 + 6, action="settle", run=REAL_RUN, node="a", outcome="accepted")
            app, client = self.app_over(home, t0 + 9)
            for key in ("b", "c"):
                agent_event(app, "start", f"sa-{key}", goal=f"Node {key} [dag:{REAL_RUN}/{key}]", model="m",
                            child_session_id=f"child-{key}", tool_count=0)
            agent_event(app, "start", "sa-z", goal="Node a [dag:other/a]", model="m", child_session_id="child-z",
                        tool_count=0)
            self.show(app, home, t0 + 9)
            to_run_row(app)
            app._on_input(Key(CHAR, "x"))
            self.assertIsNone(record_of(home).get("paused_at"))
            app._on_input(Key(CHAR, "x"))
            self.assertEqual(sorted(interrupts(client)), ["sa-b", "sa-c"])
            self.assertEqual(client.named("session.interrupt"), [{"session_id": SID}])
            self.assertIsNotNone(record_of(home).get("paused_at"))
            self.assertEqual(attempts(home, "b")[-1]["stop_asked"]["children"], ["sa-b"])
            for which in range(2):
                answer_call(app, client, "subagent.interrupt", which, {"found": True})
            self.assertIn("Paused dag run Feature", notices(app)[-1])
            # Hermes reports both children interrupted; the graph the HUD reads next says the run is paused.
            moment = time.time()
            stop(home, "child-b", "interrupted", now=moment)
            stop(home, "child-c", "interrupted", now=moment)
            for key in ("b", "c"):
                agent_event(app, "complete", f"sa-{key}", goal=f"Node {key} [dag:{REAL_RUN}/{key}]", model="m",
                            child_session_id=f"child-{key}", status="interrupted", summary="")
            graph = self.show(app, home, moment + 1)
            self.assertIs(graph.get("dag_paused"), True)
            self.assertIn("paused", view_text(app)[0])
            self.assertEqual(at(moment + 2, action="ready", run=REAL_RUN)["calls"], [])
            app._on_input(Key(ESCAPE)) if app.tree_selected is not None else None
            app._on_input(Key(DOWN))
            self.assertEqual(app.tree_selected, RUN_KEY)
            app._on_input(Key(CHAR, "r"))
            self.assertIsNone(record_of(home).get("paused_at"))
            self.assertEqual([item["outcome"] for item in attempts(home, "b")], ["interrupted"])
            self.assertEqual([params["text"] for params in client.named("prompt.submit")], ["continue"])
            ready = at(time.time() + 1, action="ready", run=REAL_RUN)
            self.assertEqual(sorted(key for call in ready["calls"] for key in call["nodes"]), ["b", "c"])
            self.assertEqual(len(attempts(home, "a")), 1)
            self.assertEqual(record_of(home)["repairs"], {})
            other = at(time.time() + 1, action="status", run="other")
            self.assertEqual(other["state"], "running")


if __name__ == "__main__":
    unittest.main()
