"""A worker's own DAG verifier must settle before guarded Kanban completion."""

from __future__ import annotations

import os
import re
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from _delegation_state import PARENT, homes
from _module_patch import patch_modules
from test_dag_tool import call, handoff, node, slots_table

from omh.plugin_bundle.omh import dag_run, kanban_dag_guard
from omh.plugin_bundle.omh.hooks.tool_hooks import pre_tool_call


class KanbanDagGuardTests(unittest.TestCase):
    def setUp(self):
        self.home = self.enterContext(homes())
        slots_table(self.home)
        self.enterContext(patch.dict(os.environ, {
            "OMH_KANBAN_DAG_GUARD": "on",
            "HERMES_KANBAN_TASK": "t_12345678",
            "HERMES_KANBAN_BOARD": "dev",
            "HERMES_KANBAN_DB": str(self.home.hermes / "dev.db"),
            "HERMES_KANBAN_RUN_ID": "42",
        }))
        self.context = SimpleNamespace(owned_kanban_task=lambda: os.environ.get("HERMES_KANBAN_TASK", ""))
        self.enterContext(patch_modules({"agent.delegation_context": self.context}))

    def define(self, *, local=True, verify=True, run="feature"):
        nodes = [node("api", scope=("api.py",)), node("ui", scope=("ui.py",))]
        if verify:
            nodes.append(dict(node("check", depends_on=("api", "ui"), role="verify"), local=local))
        defined = call(action="define", run=run, nodes=nodes)
        self.assertEqual(defined["status"], "ok", defined)
        return defined

    def accept(self, name):
        handoff(self.home, "feature", name)
        result = call(action="settle", run="feature", node=name, outcome="accepted")
        self.assertEqual(result["status"], "ok", result)
        return result

    def complete(self, tool="kanban_complete", session=PARENT, **args):
        return pre_tool_call(tool_name=tool, args=args, session_id=session, task_id="terminal",
                             turn_id="turn-1", **self.home.hooks())

    def test_held_local_verifier_cannot_be_replaced_by_parent_tests(self):
        self.define()
        self.accept("api")
        self.assertEqual(self.accept("ui")["held_for_local_model"], ["check"])
        refused = call(action="settle", run="feature", node="check", outcome="accepted")
        self.assertEqual(refused["reason"], "node_not_out")
        path = dag_run.record_path(self.home.omh, PARENT, "feature")
        before = path.read_bytes()
        self.assertEqual(dag_run.read_run(path)["nodes"][-1]["attempts"], [])
        directive = self.complete(summary="Parent tests passed", metadata={"run": "other"})
        self.assertEqual(directive["action"], "block")
        self.assertIn("feature", directive["message"])
        self.assertIn("check", directive["message"])
        # A hold only a person can lift is reported typed, so the board can surface it (kind=needs_input).
        self.assertIn("kanban_block kind=needs_input", directive["message"])
        self.assertEqual(path.read_bytes(), before)
        self.assertIsNone(self.complete("kanban_block"))
        review = self.complete("kanban_request_review")
        self.assertEqual(review["action"], "block")
        self.assertIn("OMH blocked kanban_request_review", review["message"])
        self.assertIn("OMH blocked kanban_complete", directive["message"])
        self.assertEqual(path.read_bytes(), before)

    def test_recovery_checks_the_original_dispatch_without_worker_environment(self):
        self.define(local=False)
        self.accept("api")
        self.accept("ui")

        def allowed(run):
            with patch.dict(os.environ, {"HERMES_KANBAN_TASK": "", "HERMES_KANBAN_RUN_ID": "", "OMH_KANBAN_DAG_GUARD": ""}):
                return kanban_dag_guard.recovery_allowed(
                    omh_home=self.home.omh, hermes_home=self.home.hermes, board="dev", db=self.home.hermes / "dev.db",
                    task_id="t_12345678", run_id=run, workspace=str(self.home.hermes))

        self.assertFalse(allowed(42))
        self.assertTrue(allowed(43))
        self.accept("check")
        self.assertTrue(allowed(42))

    def test_only_accepted_verification_lifts_the_guard(self):
        self.define(local=False)
        self.accept("api")
        self.accept("ui")
        self.assertEqual(self.complete(task_id="t_12345678")["action"], "block")
        self.accept("check")
        self.assertIsNone(self.complete())

    def test_a_repair_does_not_stand_in_for_reverification(self):
        self.define(local=False)
        self.accept("api")
        self.accept("ui")
        failed = call(action="settle", run="feature", node="check", outcome="failed")
        self.assertEqual(failed["status"], "ok", failed)
        self.assertEqual(self.complete()["action"], "block")
        repaired = call(action="repair", run="feature", node="check", nodes=[node("fix", scope=("api.py",))])
        self.assertEqual(repaired["status"], "ok", repaired)
        self.accept("fix")
        self.assertEqual(self.complete()["action"], "block")
        self.accept("check")
        self.assertIsNone(self.complete())

    def test_field_is_a_digest_and_requires_observed_ownership(self):
        with patch_modules({"agent.delegation_context": None}):
            self.define(run="legacy")
        legacy = dag_run.read_run(dag_run.record_path(self.home.omh, PARENT, "legacy"))
        self.assertNotIn("kanban_dispatch", legacy)
        self.assertIsNone(self.complete())
        self.define()
        path = dag_run.record_path(self.home.omh, PARENT, "feature")
        record = dag_run.read_run(path)
        self.assertRegex(record["kanban_dispatch"], r"^[a-f0-9]{64}$")
        record["kanban_dispatch"] = "t_12345678"
        dag_run.write_run(path, record)
        self.assertIsNone(dag_run.read_run(path))

    def test_another_card_board_dispatch_or_session_does_not_inherit_the_guard(self):
        self.define()
        self.assertIsNone(self.complete(task_id="t_87654321"))
        self.assertIsNone(self.complete(session="unrelated"))
        for key, value in (("HERMES_KANBAN_TASK", "t_87654321"), ("HERMES_KANBAN_BOARD", "other"),
                           ("HERMES_KANBAN_DB", "other.db"), ("HERMES_KANBAN_RUN_ID", "43"),
                           ("OMH_KANBAN_DAG_GUARD", "off")):
            with self.subTest(key=key), patch.dict(os.environ, {key: value}):
                self.assertIsNone(self.complete(summary=key))
        with patch.object(self.context, "owned_kanban_task", return_value=""):
            self.assertIsNone(self.complete(summary="inherited worker environment"))
        # Hermes pins a dispatched worker to its DB even for explicit board arguments.
        self.assertEqual(self.complete(board="other")["action"], "block")

    def test_no_dag_no_verify_cancelled_and_preexisting_unbound_runs_pass(self):
        self.assertIsNone(self.complete())
        with patch.dict(os.environ, {"OMH_KANBAN_DAG_GUARD": ""}):
            self.define(run="unbound")
        self.define(run="builders", verify=False)
        self.assertIsNone(self.complete(summary="no verifier"))
        self.define()
        self.assertEqual(self.complete()["action"], "block")
        self.assertEqual(call(action="cancel", run="feature")["status"], "ok")
        self.assertIsNone(self.complete(summary="cancelled"))


    def test_final_review_handoff_is_held_like_completion(self):
        """#3649: pending, accepted, superseded, cancelled, unrelated run and guard-off."""
        review = "kanban_request_review"
        self.assertIsNone(self.complete(review, summary="no dag"))
        self.define(local=False)
        self.accept("api")
        self.accept("ui")
        held = self.complete(review)
        self.assertEqual(held["action"], "block")
        self.assertIn("kanban_request_review", held["message"])
        self.assertIn("check", held["message"])
        with patch.dict(os.environ, {"OMH_KANBAN_DAG_GUARD": "off"}):
            self.assertIsNone(self.complete(review, summary="guard off"))
        self.assertIsNone(self.complete(review, session="unrelated"))
        self.assertIsNone(self.complete(review, task_id="t_87654321"))
        failed = call(action="settle", run="feature", node="check", outcome="failed")
        self.assertEqual(failed["status"], "ok", failed)
        self.assertEqual(self.complete(review)["action"], "block")
        repaired = call(action="repair", run="feature", node="check", nodes=[node("fix", scope=("api.py",))])
        self.assertEqual(repaired["status"], "ok", repaired)
        self.accept("fix")
        self.assertEqual(self.complete(review)["action"], "block")
        self.accept("check")
        self.assertIsNone(self.complete(review))
        self.assertIsNone(self.complete())

    def test_advised_hold_kind_posts_for_goal_mode_workers_and_reaches_the_board(self):
        """Hermes goal-mode workers refuse kanban_block kinds outside {dependency, needs_input}
        (hermes-agent tools/kanban_tools.py _GOAL_MODE_BLOCK_ALLOWED_KINDS), so the advised kind
        must be one of those, and one the board shows to a person."""
        from omh.maintenance.kanban_board import _HUMAN_BLOCK_KINDS

        goal_mode_kinds = {"dependency", "needs_input"}
        self.define()
        for tool in ("kanban_complete", "kanban_request_review"):
            with self.subTest(tool=tool):
                message = self.complete(tool)["message"]
                advised = re.findall(r"kanban_block kind=(\w+)", message)
                self.assertEqual(len(advised), 1, message)
                self.assertIn(advised[0], goal_mode_kinds & _HUMAN_BLOCK_KINDS)

    def test_review_handoff_passes_once_the_verifier_run_is_cancelled(self):
        self.define(local=False)
        self.assertEqual(self.complete("kanban_request_review")["action"], "block")
        self.assertEqual(call(action="cancel", run="feature")["status"], "ok")
        self.assertIsNone(self.complete("kanban_request_review", summary="cancelled"))
