"""Bounded recovery for a foreground DAG turn that settled work without an edit."""
from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

from _delegation_state import PARENT, homes
from test_dag_repair_budget_and_continuation import _exhaust_verifier, _write_settings
from test_dag_tool import call, handoff, node, slots_table
from test_tui_gateway_recovery import sent, streaming, wait_out
from test_tui_modes import SID, answer, make_app, notices, type_text
from omh.plugin_bundle.omh import dag_pause
from omh.plugin_bundle.omh.tools import dag_tool
from omh.tui import dag_block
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

    def test_a_started_receipt_counts_but_a_queue_receipt_without_an_admission_id_does_not(self):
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

    def test_failed_edits_allow_a_later_settlement_to_continue(self):
        self.begin()
        slots_table(self.home)
        call(action="define", run="feat", nodes=[node("api")])
        for name in ("write_file", "patch"):
            self.app._on_event(Event("tool.generating", SID, {"name": name}))
            edit = {"name": name, "tool_id": name}
            self.app._on_event(Event("tool.start", SID, edit))
            self.app._on_event(Event("tool.complete", SID, {
                **edit, "result": {"success": False, "error": "No change applied"}}))
        self.observe(call(action="settle", run="feat", node="api", outcome="failed"))
        self.complete()
        wait_out(self.app, self.now)
        prompt, = sent(self.client)
        self.assertIn("action=repair run=feat", prompt)

    def test_a_failed_edit_cannot_cancel_an_earlier_landed_or_unresolved_edit(self):
        slots_table(self.home)
        call(action="define", run="feat", nodes=[node("api")])
        result = call(action="settle", run="feat", node="api", outcome="failed")
        for name, receipt in (("write_file", {"bytes_written": 0}), ("patch", {"success": True}),
                              ("patch", {}), ("patch", None), ("patch", "unavailable")):
            with self.subTest(name=name, receipt=receipt):
                self.begin()
                edit = {"name": name, "tool_id": "first"}
                self.app._on_event(Event("tool.start", SID, edit))
                if receipt is not None:
                    self.app._on_event(Event("tool.complete", SID, {**edit, "result": receipt}))
                self.app._on_event(Event("tool.complete", SID, {
                    "name": name, "tool_id": "second", "result": {"error": "No change applied"}}))
                self.observe(result)
                self.complete()
                wait_out(self.app, self.now)
                self.assertEqual(sent(self.client), [])

    def test_shared_gateway_serialized_failed_edits_then_settle_and_status_continue(self):
        self.begin("started")
        slots_table(self.home)
        call(action="define", run="feat", nodes=[node("api")])
        for name in ("write_file", "patch"):
            edit = {"name": name, "tool_id": name, "tool_name": name, "tool_call_id": name}
            self.app._on_event(Event("tool.start", SID, edit))
            self.app._on_event(Event("tool.complete", SID, {
                **edit, "is_error": True, "result": json.dumps({"success": False, "error": "No change applied"})}))
        result = call(action="settle", run="feat", node="api", outcome="failed")
        for item in (result, call(action="status", run="feat")):
            self.app._on_event(Event("tool.complete", SID, {
                "name": "omh_dag", "tool_id": item["action"], "is_error": False, "result": json.dumps(item)}))
        self.complete()
        wait_out(self.app, self.now)
        prompt, = sent(self.client)
        self.assertIn("action=repair run=feat", prompt)

    def test_serialized_ambiguous_or_partial_edits_hold_even_with_another_explicit_failure(self):
        slots_table(self.home)
        call(action="define", run="feat", nodes=[node("api")])
        result = call(action="settle", run="feat", node="api", outcome="failed")
        for raw in ('{"error":', '["error"]', '{"error":"partial write","partial":true}',
                    '{"error":"cut off","truncated":true}', '{"success":true}', '{"bytes_written":0}'):
            with self.subTest(raw=raw):
                self.begin("started")
                self.app._on_event(Event("tool.complete", SID, {
                    "name": "patch", "tool_id": "1", "result": raw, "is_error": True}))
                self.app._on_event(Event("tool.complete", SID, {
                    "name": "patch", "tool_id": "2", "result": {"error": "No change"}}))
                self.observe(json.dumps(result))
                self.complete()
                wait_out(self.app, self.now)
                self.assertFalse(sent(self.client))

    def test_serialized_settlements_must_be_complete_and_uncontradicted(self):
        result = {"schema_version": "omh_dag_result/v1", "action": "settle", "run": "feat", "status": "ok",
                  "state": "done", "verdict": "unverified", "settled": {"node": "api", "outcome": "accepted"}}
        payload = {"name": "omh_dag", "result": json.dumps(result)}
        self.assertEqual(dag_block.settled_run(payload, ""), "feat")
        self.assertIsNotNone(dag_block.moment(payload, set()))
        for extra in ({"result": '{"status":'}, {"result": json.dumps({**result, "partial": True})},
                      {"result": json.dumps({**result, "truncated": True})}, {"is_error": True},
                      {"partial": True}, {"truncated": True}):
            with self.subTest(extra=extra):
                self.assertEqual(dag_block.settled_run({**payload, **extra}, "feat"), "")
                self.assertIsNone(dag_block.moment({**payload, **extra}, set()))

    def _fast_parent_verify_settled(self, *, run: str = "feat"):
        self.begin()
        slots_table(self.home)
        call(
            action="define",
            run=run,
            fast=True,
            nodes=[
                node("build", scope=("src/app.py",)),
                node("verify", role="verify", depends_on=("build",), label="Verify build"),
            ],
        )
        handoff(self.home, run, "build")
        result = call(action="settle", run=run, node="build", outcome="accepted")
        self.assertEqual(result["calls"], [])
        self.assertEqual(result["for_parent"], ["verify"])
        return result

    def test_fast_verify_queued_behind_an_issued_check_does_not_hide_the_issued_one(self):
        self._fast_parent_verify_settled(run="pair")
        handoff(self.home, "pair", "verify")
        call(action="settle", run="pair", node="verify", outcome="accepted")
        call(action="extend", run="pair", nodes=[
            node("extra", scope=("src/extra.py",)),
            node("first", role="verify", depends_on=("extra",), label="Verify build"),
            node("second", role="verify", depends_on=("extra",), label="Verify behavior"),
        ])
        handoff(self.home, "pair", "extra")
        result = call(action="settle", run="pair", node="extra", outcome="accepted")
        self.assertEqual(result.get("for_parent"), ["first"], result)
        self.assertEqual(result["held_for_parent"], ["second"])
        waiting = {**result, "for_parent": []}
        self.assertEqual(dag_block.settled_run({"name": "omh_dag", "result": waiting}, ""), "")
        self.assertEqual(result["calls"], [])
        self.observe(result)
        self.complete()
        wait_out(self.app, self.now)
        prompts = sent(self.client)
        self.assertEqual(len(prompts), 1)
        self.assertIn("node first", prompts[0])
        self.assertNotIn("second", prompts[0])

    def test_fast_parent_verify_recovers_with_zero_slots_dedups_replay_and_stops_when_completed(self):
        result = self._fast_parent_verify_settled()
        # Occupy all delegate slots with unrelated work.
        slots_table(self.home, running=[(f"busy{i}", os.getpid()) for i in range(50)])
        self.assertEqual(dag_tool.free_slots(self.home.hermes)["free"], 0)
        self.observe(result)
        self.complete()
        wait_out(self.app, self.now)
        prompt, = sent(self.client)
        self.assertIn("action=status run=feat", prompt)
        self.assertIn("action=ready run=feat", prompt)
        self.assertIn("verify", prompt)
        self.assertIn("do not auto-accept", prompt)

        # Replaying the unchanged settlement result must not trigger another turn.
        streaming(self.app)
        self.observe(result)
        self.complete()
        wait_out(self.app, self.now)
        self.assertEqual(sent(self.client), [prompt])

        # Once the parent runs and settles verify accepted, the completed run triggers no further turn.
        streaming(self.app)
        handoff(self.home, "feat", "verify")
        done = call(action="settle", run="feat", node="verify", outcome="accepted")
        self.assertEqual((done["state"], done["verdict"]), ("done", "verified"))
        self.observe(done)
        self.complete()
        wait_out(self.app, self.now)
        self.assertEqual(sent(self.client), [prompt])

    def test_fast_parent_verify_respects_real_worker_late_pause_cancel_and_budget(self):
        # Real non-fast verify worker handed out -> negative control: no follow-up armed.
        self.begin()
        slots_table(self.home)
        call(
            action="define",
            run="realworker",
            fast=False,
            nodes=[
                node("build", scope=("src/w.py",)),
                node("verify", role="verify", depends_on=("build",), label="Verify worker"),
            ],
        )
        handoff(self.home, "realworker", "build")
        settled = call(action="settle", run="realworker", node="build", outcome="accepted")
        self.assertEqual(len(settled["calls"]), 1)
        self.observe(settled)
        self.complete()
        self.assertIsNone(self.app.auto_continue)

        # Late pause during delay suppresses submission.
        res_pause = self._fast_parent_verify_settled(run="fpause")
        self.observe(res_pause)
        self.complete()
        self.assertIsNotNone(self.app.auto_continue)
        self.assertEqual(dag_pause.pause_run(self.home.omh, self.home.hermes, PARENT, "fpause")["status"], "paused")
        wait_out(self.app, self.now)
        self.assertEqual(sent(self.client), [])
        # Release the parent lane held through pause before exercising the next independent run.
        call(action="cancel", run="fpause")

        # Late cancellation during delay suppresses submission.
        res_cancel = self._fast_parent_verify_settled(run="fcancel")
        self.observe(res_cancel)
        self.complete()
        self.assertIsNotNone(self.app.auto_continue)
        call(action="cancel", run="fcancel")
        wait_out(self.app, self.now)
        self.assertEqual(sent(self.client), [])

        # Exhausted oneshot budget suppresses submission.
        res_budget = self._fast_parent_verify_settled(run="fbudget")
        self.observe(res_budget)
        with patch.object(dag_tool, "oneshot_budget", return_value={"remaining": 0}):
            self.complete()
            wait_out(self.app, self.now)
        self.assertEqual(sent(self.client), [])

        # Non-fast `for_parent` settlement remains excluded by `dag_block.settled_run`.
        non_fast_for_parent = {k: v for k, v in res_budget.items() if k != "fast"}
        self.assertEqual(
            dag_block.settled_run({"name": "omh_dag", "result": non_fast_for_parent}, ""),
            "",
        )

    def test_shared_gateway_idle_prompt_queued_then_claimed_by_the_same_admission_recovers(self):
        slots_table(self.home)
        call(action="define", run="feat", nodes=[node("api")])
        result = call(action="settle", run="feat", node="api", outcome="failed")
        for ticket in ("foreign", "local"):
            with self.subTest(ticket=ticket):
                self.app._send_typed("Finish the work")
                answer(self.app, self.client, {"status": "queued", "admission_id": "local",
                                               "ref": {"session_id": SID}, "execution_generation": None})
                self.client.calls.clear()
                self.app._on_event(Event("message.start", SID, {"turn_id": "turn"}, admission_id=ticket))
                self.app._on_event(Event("tool.complete", SID, {
                    "name": "patch", "tool_id": "p", "result": '{"error":"no change"}', "is_error": True},
                    admission_id=ticket))
                self.app._on_event(Event("tool.complete", SID, {
                    "name": "omh_dag", "tool_id": "d", "result": json.dumps(result)}, admission_id=ticket))
                self.app._on_event(Event("message.complete", SID, {
                    "status": "complete", "admission_id": ticket}, admission_id=ticket))
                wait_out(self.app, self.now)
                if ticket == "local":
                    prompt, = sent(self.client)
                    self.assertIn("action=repair run=feat", prompt)
                else:
                    self.assertFalse(sent(self.client))
