"""Bounded recovery for a foreground DAG turn that settled work without an edit."""
from __future__ import annotations

import unittest

from _delegation_state import PARENT, homes
from test_dag_repair_budget_and_continuation import _exhaust_verifier, _write_settings
from test_dag_tool import call, node, slots_table
from test_tui_gateway_recovery import sent, streaming, wait_out
from test_tui_modes import SID, answer, make_app, notices, type_text
from omh.plugin_bundle.omh import dag_pause
from omh.tui.app import AUTO_CONTINUE_LIMIT, AUTO_CONTINUE_SECONDS, QueuedLine
from omh.tui.gateway import Event, ServerRequest
from omh.tui.keys import ESCAPE, Key


class DagFollowupTests(unittest.TestCase):
    def setUp(self):
        self.home = self.enterContext(homes())
        self.now = [100.0]
        self.app, self.client = make_app(clock=lambda: self.now[0], environ={
            "OMH_HOME": str(self.home.omh), "HERMES_HOME": str(self.home.hermes)})
        self.app.stored_id = PARENT

    def begin(self, status="streaming"):
        self.app._send_typed("Finish the requested work")
        answer(self.app, self.client, {"status": status})
        self.client.calls.clear()  # record only automatic submissions below
        streaming(self.app)

    def observe(self, result):
        self.app._on_event(Event("tool.complete", SID, {"name": "omh_dag", "tool_id": "c", "result": result}))

    def complete(self, **extra):
        self.app._on_event(Event("message.complete", SID, {"status": "complete", "text": "Result", **extra}))

    def failed_node(self, *, ours=True):
        if ours:
            self.begin()
        else:
            streaming(self.app)
        slots_table(self.home)
        call(action="define", run="feat", nodes=[node("api")])
        result = call(action="settle", run="feat", node="api", outcome="failed")
        self.observe(result)
        return result

    def test_exhausted_verifier_gets_one_scoped_check_even_after_a_status_read(self):
        self.begin()
        result = _exhaust_verifier(self.home)
        self.observe(result)
        self.observe(call(action="status", run="feat"))
        self.complete()
        self.assertTrue(any("feat" in line and "Esc" in line for line in notices(self.app)))
        wait_out(self.app, self.now, AUTO_CONTINUE_SECONDS - 0.25)
        self.assertEqual(sent(self.client), [])
        wait_out(self.app, self.now, 0.25)
        prompt, = sent(self.client)
        self.assertIn("action=extend run=feat", prompt)
        self.assertIn("independent", prompt)
        self.assertNotIn("SECRET", prompt)
        self.assertEqual(call(action="status", run="feat")["verdict"], "verify_failed")
        streaming(self.app)
        self.observe(result)  # replaying the same completed tool does not buy another continuation
        self.complete()
        wait_out(self.app, self.now)
        self.assertEqual(sent(self.client), [prompt])

    def test_a_repairable_failure_names_the_run_and_the_repair(self):
        self.failed_node()
        self.complete()
        wait_out(self.app, self.now)
        prompt, = sent(self.client)
        self.assertIn("action=repair run=feat", prompt)

    def test_a_pause_during_the_delay_prevents_submission(self):
        self.failed_node()
        self.complete()
        self.assertIsNotNone(self.app.auto_continue)
        self.assertEqual(dag_pause.pause_run(self.home.omh, self.home.hermes, PARENT, "feat")["status"], "paused")
        wait_out(self.app, self.now)
        self.assertEqual(sent(self.client), [])

    def test_cancellation_during_the_default_model_check_prevents_submission(self):
        self.failed_node()
        self.complete()
        self.app.default_route = ("provider", "model")
        wait_out(self.app, self.now)
        self.assertIsNotNone(self.app.starting)
        call(action="cancel", run="feat")
        self.app._default_settled()
        self.assertEqual(sent(self.client), [])

    def test_an_updated_spend_limit_holds_the_exhausted_run(self):
        self.begin()
        self.observe(_exhaust_verifier(self.home))
        self.complete()
        self.assertIsNotNone(self.app.auto_continue)
        _write_settings(self.home, dag_max_spend_usd=0)
        wait_out(self.app, self.now)
        self.assertEqual(sent(self.client), [])

    def test_a_status_only_turn_or_a_refusal_cannot_arm_a_followup(self):
        result = self.failed_node()
        self.observe({**result, "next_refused": {"reason": "denied"}})
        self.complete()
        self.assertIsNone(self.app.auto_continue)
        self.begin()
        self.observe(call(action="status", run="feat"))
        self.complete()
        self.assertIsNone(self.app.auto_continue)

    def test_a_native_goal_takes_priority_during_the_wait(self):
        self.failed_node()
        self.complete()
        self.app._on_event(Event("session.control.update", SID, {"control": {"goal": {"status": "active"}}}))
        wait_out(self.app, self.now)
        self.assertEqual(sent(self.client), [])

    def test_another_client_cannot_start_a_followup(self):
        self.failed_node(ours=False)
        self.complete()
        self.assertIsNone(self.app.auto_continue)

    def test_a_resumed_busy_session_has_no_local_submission(self):
        self.app.turn_pending = True
        self.failed_node(ours=False)
        self.complete()
        self.assertIsNone(self.app.auto_continue)

    def test_a_question_cancels_recovery_even_when_withdrawn(self):
        self.failed_node()
        self.app._on_server_request(ServerRequest("q", "approval", {"command": "run build"}))
        self.app._on_event(Event("request.cancel", SID, {"id": "q"}))
        self.assertIsNone(self.app.slot)
        self.complete()
        self.assertIsNone(self.app.auto_continue)

    def test_a_stop_or_unfinished_turn_cannot_arm_a_followup(self):
        result = self.failed_node()
        self.app.stop_asked = True
        self.complete()
        self.assertIsNone(self.app.auto_continue)
        for failure in ({"partial": True}, {"paused": True}, {"error": "failed"}, {"status": "error"}):
            with self.subTest(failure=failure):
                self.begin()
                self.observe(result)
                self.complete(**failure)
                self.assertIsNone(self.app.auto_continue)

    def test_the_existing_limit_applies(self):
        self.failed_node()
        self.app.auto_continues = AUTO_CONTINUE_LIMIT
        self.complete()
        self.assertIsNone(self.app.auto_continue)

    def test_esc_cancels_the_followup(self):
        self.failed_node()
        self.complete()
        self.app._on_input(Key(ESCAPE))
        wait_out(self.app, self.now)
        self.assertEqual(sent(self.client), [])

    def test_a_draft_is_not_interrupted(self):
        self.failed_node()
        self.complete()
        type_text(self.app, "hold")
        wait_out(self.app, self.now)
        self.assertEqual(sent(self.client), [])
        self.assertEqual(self.app.composer.text, "hold")

    def test_a_queued_line_runs_instead(self):
        self.failed_node()
        self.app.queued.append(QueuedLine("my next prompt"))
        self.complete()
        wait_out(self.app, self.now)
        self.assertEqual(sent(self.client), ["my next prompt"])

    def test_a_running_child_holds_the_followup(self):
        self.failed_node()
        self.app._on_event(Event("subagent.start", SID, {"subagent_id": "worker", "goal": "work"}))
        self.assertTrue(self.app.roster.agents)
        self.complete()
        self.assertIsNone(self.app.auto_continue)

    def test_a_negative_continuation_reply_cannot_arm_a_followup(self):
        self.begin()
        result = _exhaust_verifier(self.home)
        self.observe({**result, "continuation": {"available": False, "reason": "oneshot_budget_exhausted"}})
        self.complete()
        self.assertIsNone(self.app.auto_continue)

    def test_the_shared_gateway_started_receipt_counts_but_a_queue_receipt_does_not(self):
        slots_table(self.home)
        call(action="define", run="feat", nodes=[node("api")])
        self.begin("queued")
        result = call(action="settle", run="feat", node="api", outcome="failed")
        self.observe(result)
        self.complete()
        self.assertIsNone(self.app.auto_continue)
        self.begin("started")
        self.observe(result)
        self.complete()
        wait_out(self.app, self.now)
        self.assertIn("action=repair run=feat", sent(self.client)[0])

    def test_edit_tools_leave_the_whole_turn_to_pre_verify(self):
        slots_table(self.home)
        call(action="define", run="feat", nodes=[node("api")])
        result = call(action="settle", run="feat", node="api", outcome="failed")
        for name in ("write_file", "patch"):
            for event in ("tool.start", "tool.complete"):
                with self.subTest(name=name, event=event):
                    self.begin()
                    self.app._on_event(Event(event, SID, {"name": name, "tool_id": "e", "result": {"ok": True}}))
                    self.observe(result)
                    self.complete()
                    wait_out(self.app, self.now)
                    self.assertEqual(sent(self.client), [])
