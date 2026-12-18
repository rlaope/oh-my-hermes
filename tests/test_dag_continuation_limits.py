"""A delayed continuation has to earn each new handout under current limits."""

import unittest
from unittest.mock import patch

from test_dag_repair_budget_and_continuation import _exhaust_verifier, _prompt, _write_settings
from test_dag_run_rules import calls_by_node, record_of
from test_dag_tool import call, dag_tool, handoff, homes, node


def independent_nodes():
    return [
        node("notes", scope=("docs/notes.md",), prompt=_prompt("write notes")),
        node("index", depends_on=("notes",), scope=("docs/index.md",), prompt=_prompt("link the notes")),
    ]


class ContinuationLimitsTests(unittest.TestCase):
    def test_missing_partial_and_invalid_prices_cannot_authorize_more_work(self):
        with homes() as home:
            _exhaust_verifier(home)
            original = record_of(home)
            full = {"children": 2, "priced": 2, "children_unrecorded": 0, "cost_usd": 0.2,
                    "input": 10, "output": 5, "cache_read": 0, "cache_write": 0}
            for limit, usage, reason in (
                (1, None, "spend_unobserved"),
                (1, {**full, "cost_partial": True}, "spend_unobserved"),
                (1, {**full, "children_unrecorded": 1}, "spend_unobserved"),
                (1, {**full, "children_unread": 1}, "spend_unobserved"),
                (1, {**full, "priced": 1}, "spend_unobserved"),
                (1, {k: v for k, v in full.items() if k != "cost_usd"}, "spend_unobserved"),
                (0, full, "spend_limit_reached"),
                ("broken", full, "invalid_spend_limit"),
            ):
                with self.subTest(limit=limit, usage=usage), patch.object(dag_tool, "closing_usage", return_value=usage):
                    _write_settings(home, dag_max_spend_usd=limit)
                    status = call(action="status", run="feat")
                    self.assertEqual(status["continuation"]["reason"], reason)
                    result = call(action="extend", run="feat", nodes=independent_nodes())
                    self.assertEqual((result["status"], result["reason"]), ("refused", reason))
                    self.assertEqual(record_of(home), original)

    def test_reusing_a_stopped_definition_preserves_the_hold(self):
        with homes() as home:
            _exhaust_verifier(home)
            _write_settings(home, dag_max_spend_usd=0)
            record = record_of(home)
            fields = ("id", "label", "category", "prompt", "role", "write_scope", "depends_on")
            nodes = [{k: item[k] for k in fields if k in item} for item in record["nodes"][:2]]
            reused = call(action="define", run="feat", nodes=nodes, criteria=record["criteria"], goal=record["goal"])
            self.assertTrue(reused["reused"])
            self.assertFalse(reused["continuation"]["available"])
            self.assertEqual(reused["continuation"]["reason"], "spend_limit_reached")
            self.assertEqual(record_of(home), record)

    def test_settle_persists_but_later_waves_wait_for_budget(self):
        with homes() as home:
            _exhaust_verifier(home)
            _write_settings(home, dag_max_spend_usd=1)
            usage = {"children": 2, "priced": 2, "children_unrecorded": 0, "cost_usd": 0.25}
            with patch.object(dag_tool, "closing_usage", return_value=usage):
                first = call(action="extend", run="feat", nodes=independent_nodes())
                self.assertEqual(list(calls_by_node(first)), ["notes"])
                handoff(home, "feat", "notes")
                usage["cost_usd"] = 1.0
                settled = call(action="settle", run="feat", node="notes", outcome="accepted")
                self.assertEqual(settled["settled"]["outcome"], "accepted")
                self.assertEqual(settled["next_refused"]["reason"], "spend_limit_reached")
                self.assertEqual(settled["calls"], [])
                self.assertEqual(call(action="status", run="feat")["next_refused"]["reason"], "spend_limit_reached")
                for action in ("ready", "export"):
                    blocked = call(action=action, run="feat")
                    self.assertEqual(blocked["reason"], "spend_limit_reached")
                    self.assertFalse(blocked.get("calls") or blocked.get("exports") or blocked.get("for_parent"))
                self.assertEqual(record_of(home)["nodes"][-1]["attempts"], [])
                _write_settings(home, dag_max_spend_usd=2)
                with patch.object(dag_tool, "oneshot_budget", return_value={"limit": 5, "spent": 5, "remaining": 0}):
                    self.assertEqual(call(action="ready", run="feat")["reason"], "oneshot_budget_exhausted")
                self.assertEqual(list(calls_by_node(call(action="ready", run="feat"))), ["index"])
