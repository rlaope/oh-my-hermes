"""A dag node's contract (#3309): `forbidden` and `stop`, and settle reading how Hermes said the child ended.

A node may declare what its child must not do (`forbidden`) and when it stops and reports (`stop`). Both reach the
child right after its prompt, both are stored only when given (so an old node keeps its digest and reads as contract
1), and a node that has either stores `contract: 2`. Settle reads Hermes' own `exit_reason` / `truncated` /
`schema_valid` for the node's child: a child that ran out of iterations, or whose answer failed its output schema, is
never accepted, though Hermes reports its status as `completed`.
"""

from __future__ import annotations

import copy
import json
import time
import unittest

from _local_package import load_local_package

load_local_package()

from _delegation_state import PARENT, dispatched, homes, stop  # noqa: E402
from omh.plugin_bundle.omh import dag_run  # noqa: E402
from omh.plugin_bundle.omh.delegation_ledger import observe_delegate_call  # noqa: E402
from test_dag_tool import FEATURE, call, child_started, handoff, node, slots_table  # noqa: E402

FORBIDDEN = dag_run.FORBIDDEN_PREFIX
STOP = dag_run.STOP_PREFIX


def contracted(raw: dict, **fields: object) -> dict:
    return {**raw, **fields}


def context_of(record: dict, node_id: str, home) -> str:
    target = next(item for item in record["nodes"] if item["id"] == node_id)
    return dag_run.task_for(record, target, home.omh, dag_run.derive(record, [], time.time()))["context"]


class ContractFieldTests(unittest.TestCase):
    def test_define_stores_both_lists_and_contract_2(self) -> None:
        with homes() as home:
            slots_table(home)
            result = call(action="define", run="feat", nodes=[contracted(
                node("api", scope=("src/api.py",)),
                forbidden=["  run the full test suite  ", "touch\n files outside src/api.py"],
                stop=["the parser API must change"])])
            self.assertEqual(result["status"], "ok", result)
            stored = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
        api = stored["nodes"][0]
        self.assertEqual(api["forbidden"], ["run the full test suite", "touch files outside src/api.py"])
        self.assertEqual(api["stop"], ["the parser API must change"])
        self.assertEqual(api["contract"], dag_run.NODE_CONTRACT_VERSION)

    def test_a_node_without_a_contract_keeps_its_digest_and_reads_as_contract_1(self) -> None:
        plain = dag_run.new_record(PARENT, "feat", "", "", [node("api", scope=("a.py",))], 0)
        for fields in ({}, {"forbidden": []}, {"stop": None}, {"forbidden": [], "stop": []}):
            with self.subTest(fields=fields):
                record = dag_run.new_record(PARENT, "feat", "", "", [contracted(node("api", scope=("a.py",)), **fields)], 0)
                self.assertNotIn("contract", record["nodes"][0])
                self.assertNotIn("forbidden", record["nodes"][0])
                self.assertNotIn("stop", record["nodes"][0])
                self.assertEqual(record["digest"], plain["digest"])
        given = dag_run.new_record(PARENT, "feat", "", "", [contracted(node("api", scope=("a.py",)),
                                                                        forbidden=["no network"])], 0)
        self.assertNotEqual(given["digest"], plain["digest"])

    def test_a_bad_list_is_refused_with_its_own_reason(self) -> None:
        cases = [
            ("forbidden", "one string"),
            ("forbidden", ["ok", 3]),
            ("forbidden", ["x"] * 9),
            ("stop", ["y" * 201]),
            ("stop", ["   "]),
            ("stop", ["bell\x07"]),
        ]
        for key, value in cases:
            with self.subTest(key=key, value=str(value)[:30]):
                with self.assertRaises(dag_run.DagRefusal) as caught:
                    dag_run.new_record(PARENT, "feat", "", "", [contracted(node("api"), **{key: value})], 0)
                self.assertEqual(caught.exception.reason, f"invalid_{key}")

    def test_a_record_naming_a_newer_contract_is_not_read_as_an_older_one(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [contracted(node("api"), stop=["blocked"])], 0)
        self.assertTrue(dag_run._record_shape_ok(record))
        newer = copy.deepcopy(record)
        newer["nodes"][0]["contract"] = dag_run.NODE_CONTRACT_VERSION + 1
        self.assertFalse(dag_run._record_shape_ok(newer))

    def test_the_child_gets_the_contract_right_after_its_prompt(self) -> None:
        with homes() as home:
            record = dag_run.new_record(PARENT, "feat", "", "", [
                contracted(node("api", scope=("a.py",)), forbidden=["run the full suite", "push"],
                           stop=["a public name must change"]),
                node("ui", scope=("b.py",)),
            ], 0)
            api, ui = context_of(record, "api", home), context_of(record, "ui", home)
        self.assertIn(FORBIDDEN + "run the full suite; push", api)
        self.assertIn(STOP + "a public name must change", api)
        self.assertLess(api.index(FORBIDDEN), api.index(STOP))
        self.assertNotIn(FORBIDDEN, ui)
        self.assertNotIn(STOP, ui)


class ChildExitSettleTests(unittest.TestCase):
    def _run(self, home) -> float:
        slots_table(home)
        home.hermes.joinpath("config.yaml").write_text("delegation:\n  max_concurrent_children: 10\n")
        call(action="define", run="feat", nodes=FEATURE)
        now = time.time()
        child_started(home, "feat", "api", now=now)
        handoff(home, "feat", "api")
        return now

    def _sync_result(self, home, now: float, entry: dict) -> None:
        observe_delegate_call(
            {"tool_name": "delegate_task", "result": json.dumps({"results": [{"task_index": 0, **entry}]}),
             "session_id": PARENT, "tool_call_id": "call-sync", "turn_id": "turn-3", "status": "ok",
             "duration_ms": 5_000, **home.hooks()},
            now=now + 1,
        )

    def test_a_child_that_ran_out_of_iterations_is_not_accepted(self) -> None:
        with homes() as home:
            now = self._run(home)
            self._sync_result(home, now, {"status": "completed", "exit_reason": "max_iterations", "truncated": True})
            stop(home, "child-api", "completed", now=now + 1)
            refused = call(action="settle", run="feat", node="api", outcome="accepted")
            failed = call(action="settle", run="feat", node="api", outcome="failed", reason="budget ran out")
            stored = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
        self.assertEqual(refused["reason"], "child_budget_exhausted")
        self.assertEqual(failed["status"], "ok", failed)
        attempt = next(item for item in stored["nodes"] if item["id"] == "api")["attempts"][-1]
        self.assertEqual(attempt["child_exit"], {"exit_reason": "max_iterations", "truncated": True})

    def test_a_child_whose_answer_failed_its_schema_is_not_accepted(self) -> None:
        with homes() as home:
            now = self._run(home)
            self._sync_result(home, now, {"status": "completed", "exit_reason": "completed", "truncated": False,
                                          "schema_valid": False})
            stop(home, "child-api", "completed", now=now + 1)
            refused = call(action="settle", run="feat", node="api", outcome="accepted")
        self.assertEqual(refused["reason"], "child_output_invalid")

    def test_a_child_that_finished_is_accepted_and_its_exit_recorded(self) -> None:
        with homes() as home:
            now = self._run(home)
            self._sync_result(home, now, {"status": "completed", "exit_reason": "completed", "truncated": False,
                                          "summary": "SECRET SUMMARY TEXT"})
            stop(home, "child-api", "completed", now=now + 1)
            accepted = call(action="settle", run="feat", node="api", outcome="accepted")
            stored = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
            ledger_text = "".join(path.read_text(encoding="utf-8") for path in home.omh.rglob("*.json"))
        self.assertEqual(accepted["status"], "ok", accepted)
        attempt = next(item for item in stored["nodes"] if item["id"] == "api")["attempts"][-1]
        self.assertEqual(attempt["child_exit"], {"exit_reason": "completed", "truncated": False})
        self.assertNotIn("SECRET SUMMARY TEXT", ledger_text)  # metadata only: no summary is kept

    def test_a_background_child_is_read_from_hermes_stored_result(self) -> None:
        with homes() as home:
            now = self._run(home)
            dispatched(home, ["sa-api"], delegation_id="deleg-bg", now=now + 0.5)
            stop(home, "child-api", "completed", now=now + 1)
            home.execute("ALTER TABLE async_delegations ADD COLUMN result_json TEXT")
            home.execute(
                "INSERT INTO async_delegations (delegation_id, parent_session_id, state, dispatched_at, task_json, "
                "owner_pid, result_json) VALUES (?, ?, 'completed', 0, '{}', 0, ?)",
                ("deleg-bg", PARENT, json.dumps({"results": [
                    {"task_index": 0, "status": "completed", "exit_reason": "max_iterations", "truncated": True}]})))
            refused = call(action="settle", run="feat", node="api", outcome="accepted")
        self.assertEqual(refused["reason"], "child_budget_exhausted")

    def test_without_any_exit_settle_reads_the_stop_status_alone_as_before(self) -> None:
        with homes() as home:
            now = self._run(home)
            stop(home, "child-api", "completed", now=now + 1)
            accepted = call(action="settle", run="feat", node="api", outcome="accepted")
            stored = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
        self.assertEqual(accepted["status"], "ok", accepted)
        attempt = next(item for item in stored["nodes"] if item["id"] == "api")["attempts"][-1]
        self.assertNotIn("child_exit", attempt)


if __name__ == "__main__":
    unittest.main()
