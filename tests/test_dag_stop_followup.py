"""A parent that settled work this turn gets one bounded stop check per settlement."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from _delegation_state import PARENT, homes  # noqa: E402
from omh.plugin_bundle.omh import dag_pause, dag_run  # noqa: E402
from omh.plugin_bundle.omh.dag_open_run_nudge import dag_followup  # noqa: E402
from omh.plugin_bundle.omh.hooks import nudge_budget, verify_hooks  # noqa: E402
from omh.plugin_bundle.omh.tools import dag_tool  # noqa: E402
from test_dag_repair_budget_and_continuation import _exhaust_verifier, _write_settings  # noqa: E402
from test_dag_tool import call, handoff, node, slots_table  # noqa: E402


def verify(home, **kwargs):
    options = dict(session_id=PARENT, coding=True, platform="cli", changed_paths=["notes.txt"],
                   omh_home=str(home.omh), hermes_home=str(home.hermes))
    return verify_hooks.pre_verify(**{**options, **kwargs})


def failed(home):
    slots_table(home)
    call(action="define", run="feat", nodes=[node("build")])
    result = call(action="settle", run="feat", node="build", outcome="failed", reason="private reason")
    assert result["state"] == "needs_repair"


class DagStopTests(unittest.TestCase):
    def setUp(self):
        nudge_budget.reset_nudge_budget()
        self.addCleanup(nudge_budget.reset_nudge_budget)

    def test_repair_then_new_failure_without_plan_rewrite(self):
        with homes() as home:
            failed(home)
            first = verify(home)
            self.assertIsNotNone(first)
            self.assertIn("action=repair", first["message"])
            self.assertNotIn("private reason", first["message"])
            call(action="status", run="feat")
            self.assertIsNone(verify(home, attempt=1))
            call(action="repair", run="feat", node="build", nodes=[node("retry")])
            call(action="settle", run="feat", node="retry", outcome="failed", reason="again")
            self.assertIn("action=repair", verify(home, attempt=2)["message"])
            self.assertIsNone(verify(home, attempt=3))

    def test_exhausted_check_prompts_an_assessment_once_without_dispatch_or_reopening(self):
        with homes() as home:
            _exhaust_verifier(home, max_repair_cycles=7)
            path = dag_run.record_path(home.omh, PARENT, "feat")
            before = path.read_bytes()
            answer = verify(home, coding=False, changed_paths=[])
            self.assertIsNotNone(answer)
            self.assertEqual(answer["action"], "continue")
            self.assertIn("action=extend run=feat", answer["message"])
            self.assertNotIn("PRIVATE", answer["message"])
            self.assertNotIn("action=repair", answer["message"])
            self.assertIsNone(verify(home, attempt=1))
            self.assertEqual(before, path.read_bytes())

    def test_real_edit_does_not_restore_a_premature_final_answer(self):
        with homes() as home:
            failed(home)
            answer = verify(home, changed_paths=["src/app.py"], final_response="All finished.")
            self.assertIn("action=repair", answer["message"])
            self.assertNotIn(verify_hooks.ROUND_END_SENTINEL, answer["message"])

    def test_new_turn_and_status_only_never_revive_a_previous_run(self):
        with homes() as home:
            failed(home)
            from omh.plugin_bundle.omh.hooks.llm_hooks import pre_llm_call
            pre_llm_call(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes),
                         user_message="Which job failed?")
            call(action="status", run="feat")
            self.assertIsNone(verify(home))

    def test_spend_and_child_caps_are_rechecked_after_settlement(self):
        with homes() as home:
            _exhaust_verifier(home)
            _write_settings(home, dag_max_spend_usd=0)
            self.assertIsNone(verify(home))
        with homes() as home:
            _exhaust_verifier(home)
            with patch.object(dag_tool, "oneshot_budget", return_value={"remaining": 0}):
                self.assertIsNone(verify(home))

    def test_no_cross_session_or_child_directive(self):
        with homes() as home:
            failed(home)
            self.assertIsNone(verify(home, session_id="elsewhere"))
            self.assertIsNone(verify(home, platform="subagent"))
            self.assertIsNone(verify(home, attempt=-1))

    def test_accepted_production_work_needs_a_real_check_but_read_only_work_does_not(self):
        for scope in (("src/actual.py",), ()):
            with self.subTest(scope=scope), homes() as home:
                slots_table(home)
                call(action="define", run="feat", nodes=[node("work", scope=scope)])
                handoff(home, "feat", "work")
                result = call(action="settle", run="feat", node="work", outcome="accepted")
                self.assertEqual(result["state"], "done")
                if scope:
                    self.assertIn("action=extend", verify(home)["message"])
                else:
                    self.assertIsNone(verify(home))

    def test_profile_is_checked_even_for_matching_session_and_run_names(self):
        with homes() as other:
            failed(other)
            with homes() as home:
                failed(home)
                self.assertIsNone(verify(other))

    def test_a_refused_repair_does_not_keep_pushing_the_same_step(self):
        with homes() as home:
            failed(home)
            refusal = call(action="repair", run="feat", node="build", nodes=[])
            self.assertEqual(refusal["status"], "refused")
            self.assertIsNone(verify(home))

    def test_cancelled_paused_and_held_work_stays_put(self):
        with homes() as home:
            failed(home)
            call(action="cancel", run="feat")
            self.assertIsNone(verify(home))
        with homes() as home:
            failed(home)
            path = dag_run.record_path(home.omh, PARENT, "feat")
            record = dag_run.read_run(path)
            record["paused_at"] = 123.0
            dag_run.write_run(path, record)
            self.assertIsNone(verify(home))
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("a"), node("b")])
            handoff(home, "feat", "a")
            call(action="settle", run="feat", node="a", outcome="accepted")
            self.assertIsNone(verify(home))

    def test_fast_parent_verify_handed_to_parent_follows_up_with_zero_slots_and_stops_when_done(self):
        with homes() as home:
            slots_table(home)
            call(
                action="define",
                run="feat",
                fast=True,
                nodes=[
                    node("build", scope=("src/app.py",)),
                    node("verify", role="verify", depends_on=("build",), label="Verify build"),
                ],
            )
            handoff(home, "feat", "build")
            settled = call(action="settle", run="feat", node="build", outcome="accepted")
            self.assertEqual(settled["calls"], [])
            self.assertEqual(settled["for_parent"], ["verify"])

            # Fill every delegate_task slot with unrelated work: parent-only verify needs no delegate slot.
            slots_table(home, running=[(f"busy{i}", os.getpid()) for i in range(50)])
            self.assertEqual(dag_tool.free_slots(home.hermes)["free"], 0)
            path = dag_run.record_path(home.omh, PARENT, "feat")
            before = path.read_bytes()

            step = dag_followup(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes), run="feat")
            self.assertIsNotNone(step)
            self.assertEqual(step[0], "feat")
            self.assertIn("action=status run=feat", step[2])
            self.assertIn("action=ready run=feat", step[2])
            self.assertIn("verify", step[2])
            self.assertIn("do not auto-accept", step[2])
            # Follow-up never mutates the record on disk.
            self.assertEqual(before, path.read_bytes())

            answer = verify(home, coding=False, changed_paths=[])
            self.assertIsNotNone(answer)
            self.assertEqual(answer["action"], "continue")
            self.assertIn("action=status run=feat", answer["message"])
            self.assertIn("action=ready run=feat", answer["message"])
            # Unchanged record replay does not trigger a second follow-up.
            call(action="status", run="feat")
            self.assertIsNone(verify(home, attempt=1))

            # Re-checking ready re-offers the parent's check with zero delegate calls.
            recheck = call(action="ready", run="feat")
            self.assertEqual(recheck["for_parent"], ["verify"])
            self.assertEqual(recheck["calls"], [])

            # Once the parent settles verify as accepted, the completed run triggers no further turn.
            handoff(home, "feat", "verify")
            done = call(action="settle", run="feat", node="verify", outcome="accepted")
            self.assertEqual((done["state"], done["verdict"]), ("done", "verified"))
            self.assertIsNone(
                dag_followup(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes), run="feat")
            )
            self.assertIsNone(verify(home, attempt=2))

    def test_fast_parent_verify_ready_idle_allows_zero_slots_unless_other_run_holds_parent_lane(self):
        with homes() as home:
            slots_table(home)
            # Run 1 holds the parent lane right away.
            call(action="define", run="first", fast=True, nodes=[node("check1", role="verify", label="Verify first")])
            # Run 2's build settles accepted while run 1 holds the parent lane, leaving verify2 `ready`.
            call(
                action="define",
                run="second",
                fast=True,
                nodes=[
                    node("build2", scope=("src/second.py",)),
                    node("verify2", role="verify", depends_on=("build2",), label="Verify second"),
                ],
            )
            handoff(home, "second", "build2")
            settled = call(action="settle", run="second", node="build2", outcome="accepted")
            self.assertEqual(settled.get("held_for_parent"), ["verify2"])

            # Zero free delegate slots.
            slots_table(home, running=[(f"busy{i}", os.getpid()) for i in range(50)])
            # While run 1 still holds the parent lane, run 2 must not be nudged.
            self.assertIsNone(
                dag_followup(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes), run="second")
            )
            # Once run 1 settles, run 2's ready parent-only verify becomes eligible even with zero delegate slots.
            handoff(home, "first", "check1")
            call(action="settle", run="first", node="check1", outcome="accepted")
            step = dag_followup(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes), run="second")
            self.assertIsNotNone(step)
            self.assertIn("verify2", step[2])
            self.assertIn("action=ready run=second", step[2])

    def test_fast_parent_verify_negative_controls_worker_pause_cancel_and_budget(self):
        # 1. Real outstanding non-fast verify worker: negative control returns None.
        with homes() as home:
            slots_table(home)
            call(
                action="define",
                run="nonfast",
                fast=False,
                nodes=[
                    node("build", scope=("src/a.py",)),
                    node("verify", role="verify", depends_on=("build",), label="Verify nonfast"),
                ],
            )
            handoff(home, "nonfast", "build")
            settled = call(action="settle", run="nonfast", node="build", outcome="accepted")
            self.assertEqual(len(settled["calls"]), 1)
            self.assertIsNone(
                dag_followup(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes), run="nonfast")
            )
            self.assertIsNone(verify(home, coding=False, changed_paths=[]))

        # 2. Fast run with another real child worker still handed_out alongside parent verify -> None.
        with homes() as home:
            slots_table(home)
            call(
                action="define",
                run="mixed",
                fast=True,
                nodes=[
                    node("b1", scope=("src/b1.py",)),
                    node("b2", scope=("src/b2.py",)),
                    node("verify", role="verify", depends_on=("b1",), label="Verify b1"),
                ],
            )
            handoff(home, "mixed", "b1")
            settled = call(action="settle", run="mixed", node="b1", outcome="accepted")
            self.assertEqual(settled.get("for_parent"), ["verify"])
            self.assertIsNone(
                dag_followup(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes), run="mixed")
            )

        # 3. Late pause, late cancel, exhausted oneshot budget, and spend cap all block parent verify follow-up.
        def fast_stranded(home):
            slots_table(home)
            call(
                action="define",
                run="feat",
                fast=True,
                nodes=[
                    node("build", scope=("src/a.py",)),
                    node("verify", role="verify", depends_on=("build",), label="Verify"),
                ],
            )
            handoff(home, "feat", "build")
            call(action="settle", run="feat", node="build", outcome="accepted")

        with homes() as home:
            fast_stranded(home)
            self.assertEqual(dag_pause.pause_run(home.omh, home.hermes, PARENT, "feat")["status"], "paused")
            self.assertIsNone(dag_followup(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes), run="feat"))
            self.assertIsNone(verify(home, coding=False, changed_paths=[]))

        with homes() as home:
            fast_stranded(home)
            call(action="cancel", run="feat")
            self.assertIsNone(dag_followup(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes), run="feat"))
            self.assertIsNone(verify(home, coding=False, changed_paths=[]))

        with homes() as home:
            fast_stranded(home)
            with patch.object(dag_tool, "oneshot_budget", return_value={"remaining": 0}):
                self.assertIsNone(
                    dag_followup(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes), run="feat")
                )
                self.assertIsNone(verify(home, coding=False, changed_paths=[]))

        with homes() as home:
            fast_stranded(home)
            _write_settings(home, dag_max_spend_usd=0)
            self.assertIsNone(dag_followup(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes), run="feat"))
            self.assertIsNone(verify(home, coding=False, changed_paths=[]))
