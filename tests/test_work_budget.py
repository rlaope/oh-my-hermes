"""A conversation budget is advice. Native DAG handout units are bounded at their own admission point."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from _cli_harness import run_cli
from _delegation_state import homes
from omh.plugin_bundle.omh import dag_run
from omh.plugin_bundle.omh.cost_receipt import build_cost_receipt, hermes_usage_record
from omh.plugin_bundle.omh.tools import dag_tool
from omh.plugin_bundle.omh.tools.run_summary_tool import omh_run_summary_handler
from test_cost_receipt import CONTINUED, OTHER, _build_kanban, _build_state_db
from test_dag_open_age import at, settings
from test_dag_run_rules import record_of
from test_dag_tool import call, handoff, node, slots_table


class WorkBudgetTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.hermes, self.omh = self.home / "hermes", self.home / "omh"
        _build_state_db(self.hermes)
        env = patch.dict(os.environ, {"OMH_HOME": str(self.omh), "HERMES_KANBAN_HOME": "", "HERMES_KANBAN_BOARD": ""})
        env.start()
        self.addCleanup(env.stop)

    def receipt(self, work_budget=None, session=OTHER) -> dict:
        return build_cost_receipt(hermes_home=self.hermes, omh_home=self.omh,
                                  session_id=session, work_budget=work_budget)

    def test_unrecorded_amount_is_not_free_and_actual_zero_beats_old_estimate(self) -> None:
        common = dict(model="m", tokens=32, cost_source="provider", cost_status="actual")
        self.assertNotIn("cost_usd", hermes_usage_record(actual_cost=None, estimated_cost=None, **common))
        self.assertEqual(hermes_usage_record(actual_cost=0, estimated_cost=1.2, **common)["cost_usd"], 0)

    def test_opt_in_comparison_honours_reserve_and_omitted_amount(self) -> None:
        self.assertNotIn("work_budget", self.receipt())
        amounts = {"limit_usd": 7.3, "verify_reserve_usd": 0.1, "next_run_usd": 0.2}
        projection = self.receipt(amounts)["work_budget"]
        self.assertEqual(projection["status"], "within_recorded_budget")
        self.assertEqual(projection["remaining_after_reserve_usd"], 0.2)
        self.assertTrue(projection["advisory_only"])
        amounts["next_run_usd"] = 0.201
        self.assertEqual(self.receipt(amounts)["work_budget"]["status"], "over_budget")
        del amounts["next_run_usd"]
        self.assertEqual(self.receipt(amounts)["work_budget"]["status"], "unknown")
        self.assertEqual(self.receipt({"limit_usd": 0})["work_budget"]["status"], "over_budget")
        for bad in (-1, float("inf"), float("nan"), True, "100", None):
            self.assertEqual(self.receipt({"limit_usd": bad})["work_budget"]["status"], "invalid_budget")

    def test_running_unpriced_and_shared_workers_keep_unknown_after_reopen(self) -> None:
        _build_kanban(self.hermes)
        request = {"limit_usd": 2, "next_run_usd": 0.1}
        receipt = self.receipt(request, CONTINUED)
        self.assertEqual(receipt["observed_cost_usd"], 0.67)
        self.assertEqual(receipt["work_budget"]["status"], "unknown")
        self.assertEqual(receipt["work_budget"]["running_kanban"], 1)
        self.assertEqual(receipt["work_budget"]["delegates_without_end"], 4)
        self.assertIsNone(receipt["work_budget"]["remaining_after_reserve_usd"])
        self.assertIn("unpriced_tokens", receipt["work_budget"]["reasons"])
        self.assertEqual(self.receipt(request, CONTINUED), receipt)
        self.assertIn("No charge is reserved", receipt["text"])
        result = json.loads(omh_run_summary_handler({"hermes_home": str(self.hermes), "work_budget": request},
                                                    session_id=CONTINUED))
        self.assertEqual(result["cost_receipt"]["work_budget"], receipt["work_budget"])

    def test_local_time_is_a_recorded_span_not_a_charge_or_device_measurement(self) -> None:
        connection = sqlite3.connect(self.hermes / "state.db")
        try:
            connection.execute("UPDATE session_model_usage SET billing_provider='ollama', first_seen=3, last_seen=17,"
                               "cost_status='unknown' WHERE session_id=?", (OTHER,))
            connection.commit()
        finally:
            connection.close()
        receipt = self.receipt({"limit_usd": 7, "next_run_usd": 0})
        self.assertIsNone(receipt["observed_cost_usd"])
        self.assertEqual(receipt["work_budget"]["status"], "unknown")
        self.assertEqual(receipt["work_budget"]["local_tokens"], 778_000)
        self.assertEqual(receipt["work_budget"]["local_usage_span_s"], 14)
        self.assertIsNone(receipt["work_budget"]["local_device_seconds"])

    def test_cli_exposes_the_same_advisory_boundary(self) -> None:
        args = ["--hermes-home", str(self.hermes), "--omh-home", str(self.omh), "quality-evidence",
                "cost-receipt", "--session", OTHER, "--limit-usd", "8", "--next-run-usd", "1",
                "--verify-reserve-usd", "1", "--json"]
        status, out, err = run_cli(args, output_json=False)
        self.assertEqual(status, 0, err)
        self.assertEqual(json.loads(out)["work_budget"]["status"], "over_budget")


class NativeHandoutBudgetTests(unittest.TestCase):
    def test_parallel_reservations_survive_restart_and_protect_verification(self) -> None:
        with homes() as home:
            slots_table(home)
            settings(home, dag_native_handouts=3, dag_verify_handouts=1)
            graph = [node("a"), node("b"), node("c"), node("v", role="verify", depends_on=("a", "b"))]
            result = call(action="define", run="goal", nodes=graph)
            self.assertEqual(result["held_for_budget"], ["c"])
            self.assertEqual(result["native_budget"]["reserved"], 2)
            self.assertNotIn("for_parent", result)
            settings(home, dag_native_handouts=100)
            resumed = call(action="ready", run="goal")
            self.assertEqual(resumed["native_budget"], result["native_budget"])
            self.assertFalse(resumed["calls"])
            for key in ("a", "b"):
                handoff(home, "goal", key)
                result = call(action="settle", run="goal", node=key, outcome="accepted")
            self.assertEqual(result["calls"][0]["nodes"], ["v"])
            self.assertEqual(result["native_budget"]["settled"], 2)
            self.assertEqual(result["native_budget"]["reserved"], 1)
            self.assertEqual(result["native_budget"]["remaining"], 0)
            self.assertEqual(result["held_for_budget"], ["c"])
            handoff(home, "goal", "v")
            done = call(action="settle", run="goal", node="v", outcome="accepted")
            self.assertEqual(done["native_budget"]["settled"], 3)
            self.assertEqual(done["native_budget"]["reserved"], 0)
            self.assertFalse(done["calls"])

    def test_zero_and_stale_reoffers_do_not_escape_limit(self) -> None:
        with homes() as home:
            slots_table(home)
            settings(home, dag_native_handouts=0)
            zero = call(action="define", run="zero", nodes=[node("a")])
            self.assertEqual(zero["held_for_budget"], ["a"])
            self.assertFalse(zero["calls"])
            settings(home, dag_native_handouts=2)
            at(100, action="define", run="feat", nodes=[node("a")])
            again = at(900, action="ready", run="feat")
            self.assertEqual(again["native_budget"]["reserved"], 2)
            blocked = at(1800, action="ready", run="feat")
            self.assertFalse(blocked["calls"])
            self.assertEqual(blocked["held_for_budget"], ["a"])
            record = record_of(home)
            attempt = dag_run.hand_out(record["nodes"][0], "handed_out", 1900)
            attempt["lane"] = "parent"
            self.assertEqual(dag_run.native_budget(record)["reserved"], 2)

    def test_malformed_or_unsupported_reserve_never_grants_unbounded_work(self) -> None:
        with homes() as home:
            slots_table(home)
            for config in ({"dag_native_handouts": -1}, {"dag_verify_handouts": 1},
                           {"dag_native_handouts": 1, "dag_verify_handouts": 2}):
                settings(home, **config)
                result = call(action="define", run="bad", nodes=[node("a")])
                self.assertEqual(result["reason"], "invalid_native_budget")
                self.assertFalse(result.get("calls"))

    def test_budget_declaration_that_cannot_be_read_never_grants_children(self) -> None:
        configs = (
            b"plugins:\n  entries:\n    omh:\n      settings: {dag_native_handouts: 0}\n",
            b"plugins: {entries: {omh: {settings: {dag_native_handouts: 0}}}}\n",
            b'{"plugins": {"entries": {"omh": {"settings": {"dag_native_handouts": 0}}}}}\n',
            b"plugins:\n  entries:\n    omh:\n      settings:\n        dag_native_handouts: 0\n# \xff",
        )
        for raw in configs:
            with self.subTest(config=raw), homes() as home:
                slots_table(home)
                (home.hermes / "config.yaml").write_bytes(raw)
                result = call(action="define", run="bad", nodes=[node("a")])
                self.assertTrue(dag_tool.dag_limits(home.hermes)[0].invalid_native_budget)
                if raw.endswith(b"\xff"):
                    # The host home itself can be unreadable before DAG admission.
                    self.assertIn(result.get("reason"), ("invalid_native_budget", "dag_store_unavailable"))
                else:
                    self.assertEqual(result.get("reason"), "invalid_native_budget", result)
                self.assertFalse(result.get("calls"))
                self.assertFalse((home.omh / "runtime" / "dag").exists() and
                                 list((home.omh / "runtime" / "dag").glob("*/bad.json")))

    def test_unreadable_file_refuses_new_run_but_unrelated_legacy_syntax_does_not(self) -> None:
        with homes() as home:
            slots_table(home)
            (home.hermes / "config.yaml").mkdir()
            self.assertTrue(dag_tool.dag_limits(home.hermes)[0].invalid_native_budget)
            self.assertEqual(call(action="define", run="bad", nodes=[node("a")])["status"], "refused")
        with homes() as home:
            slots_table(home)
            (home.hermes / "config.yaml").write_text(
                "plugins:\n  entries:\n    omh:\n      settings: {dag_stale_after_s: 120}\n", encoding="utf-8")
            self.assertTrue(call(action="define", run="ordinary", nodes=[node("a")])["calls"])
