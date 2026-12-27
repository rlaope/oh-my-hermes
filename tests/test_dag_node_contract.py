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
from omh.plugin_bundle.omh.delegation_ledger import (  # noqa: E402
    observe_delegate_call,
    observe_subagent_stop,
    read_ledger,
)
from omh.plugin_bundle.omh.tools import dag_tool  # noqa: E402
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
        newer["nodes"][0]["contract"] = dag_run.NUMBERED_REPORT_CONTRACT + 1
        self.assertFalse(dag_run._record_shape_ok(newer))

    def test_a_second_attempts_record_is_refused_by_an_omh_that_reads_the_first_report(self) -> None:
        """Inside a Docker or SSH terminal the first report stays where it is. Mutation: keep the contract: up to 7.0.0 OMH takes
        that report for the newest."""
        for fields in ({}, {"stop": ["blocked"]}):
            for place in ("handoff_root", "backend"):
                with self.subTest(fields=fields, place=place):
                    record = dag_run.new_record(PARENT, "feat", "", "", [contracted(node("api"), **fields)], 0)
                    record[place] = "ssh"
                    api = record["nodes"][0]
                    dag_run.hand_out(api, "ready", 1.0, record=record)
                    self.assertEqual((dag_run.report_name(api), api.get("contract", 1)), ("api.md", 2 if fields else 1))
                    dag_run.hand_out(api, "failed", 2.0, record=record)
                    self.assertEqual((dag_run.report_name(api), api["contract"]), ("api.2.md", dag_run.NUMBERED_REPORT_CONTRACT))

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


class LifecycleStageTests(unittest.TestCase):
    def test_node_moves_through_all_five_named_stages(self) -> None:
        fresh = dag_run.new_record(PARENT, "feat", "", "", [node("api", scope=("a.py",)),
                                                            node("ui", depends_on=("api",), scope=("b.py",))], 0)
        derived = dag_run.derive(fresh, [], 0.0)
        self.assertEqual(derived["api"]["stage"], "defined")
        self.assertEqual(derived["ui"]["stage"], "defined")

        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api", scope=("a.py",)),
                                                     node("ui", depends_on=("api",), scope=("b.py",))])
            defined = call(action="status", run="feat")
            by_id = {row["id"]: row for row in defined["nodes"]}
            self.assertEqual(by_id["ui"]["stage"], "defined")
            self.assertEqual(by_id["api"]["stage"], "dispatched")
            stored = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
            self.assertEqual(stored["nodes"][0]["attempts"][-1]["stage"], "dispatched")

            now = time.time()
            child_started(home, "feat", "api", now=now)
            running_status = call(action="status", run="feat")
            api_row = next(row for row in running_status["nodes"] if row["id"] == "api")
            self.assertEqual(api_row["stage"], "running")

            stop(home, "child-api", "completed", now=now + 1)
            terminal_status = call(action="status", run="feat")
            api_row = next(row for row in terminal_status["nodes"] if row["id"] == "api")
            self.assertEqual(api_row["stage"], "terminal")

            handoff(home, "feat", "api")
            settled = call(action="settle", run="feat", node="api", outcome="accepted")
            self.assertEqual(settled["status"], "ok", settled)
            settled_status = call(action="status", run="feat")
            api_row = next(row for row in settled_status["nodes"] if row["id"] == "api")
            self.assertEqual(api_row["stage"], "settled")
            stored = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
            self.assertEqual(stored["nodes"][0]["attempts"][-1]["stage"], "settled")

    def test_legacy_attempts_without_stage_remain_valid_and_derive_stage(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [node("api", scope=("a.py",))], 0)
        legacy_open = {"n": 1, "handed_out_at": 10.0, "fallback": False, "settled_at": None, "outcome": "",
                       "reason": "", "provider_error": False}
        record["nodes"][0]["attempts"] = [legacy_open]
        self.assertTrue(dag_run._record_shape_ok(record))
        self.assertEqual(dag_run.attempt_stage(legacy_open), "dispatched")
        self.assertEqual(dag_run.attempt_stage(legacy_open, {"child_session_id": "c1"}), "running")
        self.assertEqual(dag_run.attempt_stage(legacy_open, {"child_session_id": "c1", "stop": {"status": "completed"}}),
                         "terminal")
        legacy_closed = {**legacy_open, "settled_at": 20.0, "outcome": "accepted"}
        self.assertEqual(dag_run.attempt_stage(legacy_closed), "settled")

        bad = copy.deepcopy(record)
        bad["nodes"][0]["attempts"][0]["stage"] = "unknown_stage"
        self.assertFalse(dag_run._record_shape_ok(bad))


class HandoffPathExpansionTests(unittest.TestCase):
    def test_handoff_placeholders_expand_in_task_and_export_without_mutating_record(self) -> None:
        with homes() as home:
            record = dag_run.new_record(PARENT, "feat", "", "", [
                node("api", scope=("a.py",), prompt="DO: build api\nSCOPE: a.py\nVERIFY: pytest\nWrite {{handoff}}"),
                node("ui", depends_on=("api",), scope=("b.py",),
                     prompt="DO: read {{handoff:api}} then write {{handoff}}\nSCOPE: b.py\nVERIFY: pytest"),
            ], 0)
            api_path = dag_run.node_handoff(record, home.omh, "api")
            ui_path = dag_run.node_handoff(record, home.omh, "ui")
            api_ctx = context_of(record, "api", home)
            ui_ctx = context_of(record, "ui", home)
            exported = dag_tool.export_goal(record, [{"unit_id": "api"}, {"unit_id": "ui"}], omh_home=home.omh)
        self.assertIn(f"Write {api_path}", api_ctx)
        self.assertIn(f"read {api_path} then write {ui_path}", ui_ctx)
        self.assertNotIn("{{handoff", api_ctx)
        self.assertNotIn("{{handoff", ui_ctx)
        self.assertIn(f"Write {api_path}", exported)
        self.assertIn(f"read {api_path} then write {ui_path}", exported)
        self.assertIn("{{handoff}}", record["nodes"][0]["prompt"])

    def test_handoff_placeholder_respects_backend_root_and_carried_handoff(self) -> None:
        with homes() as home:
            record = dag_run.new_record(PARENT, "feat", "", "", [
                node("api", scope=("a.py",)),
                node("ui", depends_on=("api",), scope=("b.py",),
                     prompt="DO: read {{handoff:api}} and write {{handoff}}\nSCOPE: b.py\nVERIFY: pytest"),
            ], 0)
            record["handoff_root"] = "/remote/user/.omh/dag"
            record["nodes"][0]["attempts"] = [{
                "n": 1, "handed_out_at": 1.0, "settled_at": 2.0, "outcome": dag_run.CARRIED,
                "carried_from": {"run": "prev", "handoff": "/remote/user/.omh/dag/prior/prev/api.md"},
            }]
            ui_ctx = context_of(record, "ui", home)
            ui_path = dag_run.node_handoff(record, home.omh, "ui")
        self.assertIn("read /remote/user/.omh/dag/prior/prev/api.md", ui_ctx)
        self.assertIn(f"and write {ui_path}", ui_ctx)
        self.assertTrue(ui_path.startswith("/remote/user/.omh/dag/"))

    def test_lint_warns_when_hand_typed_handoff_path_disagrees_or_ref_is_unknown(self) -> None:
        with homes() as home:
            good_rec = dag_run.new_record(PARENT, "feat", "", "", [node("api", scope=("a.py",))], 0)
            canonical = dag_run.node_handoff(good_rec, home.omh, "api")
            matching = dag_run.new_record(PARENT, "feat", "", "", [
                node("api", scope=("a.py",),
                     prompt=f"DO: see docs/dag/design.md and write {canonical}\nSCOPE: a.py\nVERIFY: pytest"),
            ], 0)
            self.assertFalse(any(f.startswith("handoff_path_mismatch:") for f in matching["lint"]), matching["lint"])
            self.assertFalse(any(f.startswith("handoff_ref_unknown:") for f in matching["lint"]), matching["lint"])

            mismatched = dag_run.new_record(PARENT, "feat", "", "", [
                node("api", scope=("a.py",),
                     prompt="DO: write ~/.omh/runtime/dag/feat/api.md\nSCOPE: a.py\nVERIFY: pytest"),
                node("ui", depends_on=("api",), scope=("b.py",),
                     prompt="DO: read {{handoff:ghost}}\nSCOPE: b.py\nVERIFY: pytest"),
            ], 0)
        self.assertTrue(any(f.startswith("handoff_path_mismatch:api:") for f in mismatched["lint"]), mismatched["lint"])
        self.assertIn("handoff_ref_unknown:ui:ghost", mismatched["lint"])


class VerifyToolHistoryTests(unittest.TestCase):
    def _define_and_start_verify(self, home) -> float:
        slots_table(home)
        home.hermes.joinpath("config.yaml").write_text("delegation:\n  max_concurrent_children: 10\n")
        call(action="define", run="feat", nodes=[
            node("api", scope=("a.py",)),
            node("verify", role="verify", depends_on=("api",)),
        ])
        now = time.time()
        child_started(home, "feat", "api", now=now)
        handoff(home, "feat", "api")
        stop(home, "child-api", "completed", now=now + 1)
        self.assertEqual(call(action="settle", run="feat", node="api", outcome="accepted")["status"], "ok")
        child_started(home, "feat", "verify", now=now + 2)
        handoff(home, "feat", "verify")
        return now + 2

    def _stop_with_tools(self, home, child: str, history: list, *, now: float) -> None:
        observe_subagent_stop(
            {"parent_session_id": PARENT, "parent_turn_id": "turn-3", "child_session_id": child, "child_role": "leaf",
             "child_summary": "SECRET SUMMARY TEXT", "child_status": "completed", "tool_call_history": history,
             "duration_ms": 4_000, **home.hooks()},
            now=now,
        )

    def test_verify_child_that_only_read_and_wrote_is_refused_accepted_and_marked_unrun_on_fail(self) -> None:
        with homes() as home:
            now = self._define_and_start_verify(home)
            self._stop_with_tools(home, "child-verify", [
                {"tool": "read_file", "args": {"path": "SECRET_ARG"}},
                {"tool_name": "write_file", "output": "SECRET_OUT"},
            ], now=now + 1)
            refused = call(action="settle", run="feat", node="verify", outcome="accepted")
            failed = call(action="settle", run="feat", node="verify", outcome="failed", reason="verify did not run")
            stored = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
            ledger_text = "".join(path.read_text(encoding="utf-8") for path in home.omh.rglob("*.json"))
        self.assertEqual(refused["reason"], "verify_never_ran")
        self.assertEqual(failed["status"], "ok", failed)
        attempt = next(item for item in stored["nodes"] if item["id"] == "verify")["attempts"][-1]
        self.assertEqual(attempt["child_tools"], {"read_file": 1, "write_file": 1})
        self.assertIs(attempt["verify_ran"], False)
        self.assertNotIn("SECRET_ARG", ledger_text)
        self.assertNotIn("SECRET_OUT", ledger_text)

    def test_verify_child_that_ran_terminal_is_accepted_and_failed_marks_verify_ran_true(self) -> None:
        with homes() as home:
            now = self._define_and_start_verify(home)
            self._stop_with_tools(home, "child-verify", [
                {"name": "read_file"},
                {"tool": "terminal"},
                {"tool": "terminal"},
                "write_file",
            ], now=now + 1)
            accepted = call(action="settle", run="feat", node="verify", outcome="accepted")
            stored = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
        self.assertEqual(accepted["status"], "ok", accepted)
        attempt = next(item for item in stored["nodes"] if item["id"] == "verify")["attempts"][-1]
        self.assertEqual(attempt["child_tools"], {"read_file": 1, "terminal": 2, "write_file": 1})
        self.assertIs(attempt["verify_ran"], True)

        with homes() as home:
            now = self._define_and_start_verify(home)
            self._stop_with_tools(home, "child-verify", [{"tool": "execute_code"}, {"tool": "write_file"}], now=now + 1)
            failed = call(action="settle", run="feat", node="verify", outcome="failed", reason="tests failed")
            stored = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
        self.assertEqual(failed["status"], "ok", failed)
        attempt = next(item for item in stored["nodes"] if item["id"] == "verify")["attempts"][-1]
        self.assertIs(attempt["verify_ran"], True)

    def test_verify_without_tool_history_remains_backwards_compatible(self) -> None:
        with homes() as home:
            now = self._define_and_start_verify(home)
            stop(home, "child-verify", "completed", now=now + 1)
            accepted = call(action="settle", run="feat", node="verify", outcome="accepted")
            stored = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
            ledger = read_ledger(home.omh, PARENT)
        self.assertEqual(accepted["status"], "ok", accepted)
        attempt = next(item for item in stored["nodes"] if item["id"] == "verify")["attempts"][-1]
        self.assertNotIn("child_tools", attempt)
        self.assertNotIn("verify_ran", attempt)
        verify_child = next(c for c in ledger["children"] if c["child_session_id"] == "child-verify")
        self.assertNotIn("tools", verify_child["stop"])

    def test_non_verify_node_is_not_refused_for_read_write_tools(self) -> None:
        with homes() as home:
            slots_table(home)
            home.hermes.joinpath("config.yaml").write_text("delegation:\n  max_concurrent_children: 10\n")
            call(action="define", run="feat", nodes=FEATURE)
            now = time.time()
            child_started(home, "feat", "api", now=now)
            handoff(home, "feat", "api")
            self._stop_with_tools(home, "child-api", [{"tool": "read_file"}, {"tool": "write_file"}], now=now + 1)
            accepted = call(action="settle", run="feat", node="api", outcome="accepted")
            stored = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
        self.assertEqual(accepted["status"], "ok", accepted)
        attempt = next(item for item in stored["nodes"] if item["id"] == "api")["attempts"][-1]
        self.assertEqual(attempt["child_tools"], {"read_file": 1, "write_file": 1})
        self.assertNotIn("verify_ran", attempt)

    def test_unjoined_stop_preserves_tool_history_for_verify(self) -> None:
        from omh.plugin_bundle.omh.delegation_ledger import with_unjoined_stop

        with homes() as home:
            now = time.time()
            observe_subagent_stop(
                {"parent_session_id": PARENT, "parent_turn_id": "turn-3", "child_session_id": "child-rotated",
                 "child_role": "leaf", "child_summary": "SECRET", "child_status": "completed",
                 "tool_call_history": [{"tool": "read_file"}, {"tool": "write_file"}],
                 "duration_ms": 2_000, **home.hooks()},
                now=now,
            )
            ledger = read_ledger(home.omh, PARENT)
        attached = with_unjoined_stop({"child_session_id": "child-rotated"}, ledger["unjoined_stops"])
        self.assertEqual(attached["stop"]["tools"], {"read_file": 1, "write_file": 1})
        self.assertEqual(dag_run.child_tools(attached), {"read_file": 1, "write_file": 1})
        self.assertFalse(dag_run.verify_ran(dag_run.child_tools(attached)))


if __name__ == "__main__":
    unittest.main()
