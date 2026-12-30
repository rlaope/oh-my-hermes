"""Local dag-ulw checks use the trusted evidence runner even without Kanban (#3755)."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from _assertions import assert_contains, assert_contains_at, assert_fields
from _delegation_state import PARENT, homes, stop
from test_dag_criteria import ALL_MET, CRITERIA, NODES, handoff, record_bytes, record_of
from test_dag_tool import call, child_started, node, slots_table

from omh.plugin_bundle.omh import dag_run, desktop_runs, kanban_dag_evidence as receipts
from omh.plugin_bundle.omh.delegation_ledger import ledger_key, observe_subagent_stop
from omh.plugin_bundle.omh.hooks.tool_hooks import pre_tool_call
from omh.plugin_bundle.omh.tools import dag_tool, evidence_tool
from omh.plugin_bundle.omh.delegation_graph import build_delegation_graph
from omh.plugin_bundle.omh.delegation_snapshot import end_block, lanes_of
from omh.plugin_bundle.omh.tools.run_summary_tool import _dag_goal
from omh.tui.dag_block import moment
from omh.tui.dag_evidence import evidence, read_step_evidence
from omh.tui.panels import dag_run_summary

CHECK = "python -m unittest test_gate"
PASS = "import unittest\nclass Gate(unittest.TestCase):\n    def test_gate(self): self.assertTrue(True)\n"


class LocalChecks(unittest.TestCase):
    def setUp(self):
        self.home = self.enterContext(homes())
        slots_table(self.home)
        os.environ.pop("OMH_KANBAN_DAG_GUARD", None)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        os.environ["TERMINAL_CWD"] = str(self.root)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.root)
        self.fixture = self.root / "test_gate.py"
        self.fixture.write_text(PASS, encoding="utf-8")

    def define(self, check=CHECK, **options):
        result = call(action="define", run="feat", nodes=NODES,
                      criteria=[dict(CRITERIA[0], check=check), CRITERIA[1]], **options)
        self.assertEqual(result["status"], "ok", result)
        return result

    def open_check(self, **options):
        self.define(**options)
        handoff(self.home, "feat", "build")
        ready = call(action="settle", run="feat", node="build", outcome="accepted")
        handoff(self.home, "feat", "check", ALL_MET)
        return ready

    def probe(self, session=PARENT, command=CHECK, workdir=".", **options):
        raw = evidence_tool.omh_evidence_handler(
            {"commands": [command], "workdir": str(self.root / workdir), **options}, session_id=session)
        return json.loads(raw)["results"][0]

    def accept(self):
        return call(action="settle", run="feat", node="check", outcome="accepted")

    def refused(self, reason):
        result = self.accept()
        self.assertEqual((result["status"], result.get("reason")), ("refused", "criteria_evidence_" + reason))

    def test_unreadable_receipt_blocks_settlement_until_restored(self):
        self.open_check()
        self.assertTrue(self.probe()["passed"])
        store = self.home.omh / "runtime" / receipts.EVIDENCE_STORE_DIR
        path, = store.glob("*/feat/api.json")
        original = path.read_bytes()
        valid = json.loads(original)
        for malformed in (json.dumps(dict(valid, status=[])), json.dumps(dict(valid, source={})),
                          "[" * 10000 + "]" * 10000):
            with self.subTest(size=len(malformed)):
                path.write_text(malformed, encoding="utf-8")
                self.refused("missing")
                self.assertEqual(path.read_text(encoding="utf-8"), malformed)
        path.write_bytes(original)
        self.assertEqual(self.accept()["verdict"], "verified")

    def test_met_line_without_receipt_is_refused(self):
        self.fixture.write_text(PASS.replace("True(True)", "True(False)"), encoding="utf-8")
        self.assertFalse(self.probe()["passed"])  # Before define, outside any open attempt.
        ready = self.open_check()
        child_started(self.home, "feat", "check")
        handoff(self.home, "feat", "check", ALL_MET)
        stop(self.home, "child-check", now=time.time())
        self.refused("missing")
        brief = json.dumps(ready["calls"])
        self.assertIn(CHECK, brief)
        self.assertIn("omh_gather_evidence", brief)

    def test_failure_empty_suite_and_dirty_tree(self):
        self.open_check()
        self.fixture.write_text(PASS.replace("True(True)", "True(False)"), encoding="utf-8")
        self.assertFalse(self.probe()["passed"])
        self.refused("failed")
        self.fixture.write_text("", encoding="utf-8")
        self.assertFalse(self.probe()["passed"])
        self.refused("skipped")
        self.fixture.write_text(PASS, encoding="utf-8")
        self.assertTrue(self.probe()["passed"])
        (self.root / "new").touch()
        self.refused("stale")

    def stop_verifier(self):
        observe_subagent_stop({
            "parent_session_id": PARENT, "parent_turn_id": "turn-3", "child_session_id": "child-check",
            "child_role": "leaf", "child_status": "completed", "duration_ms": 4000,
            "tool_call_history": [{"tool": "omh_gather_evidence"}, {"tool": "write_file"}],
            **self.home.hooks(),
        }, now=time.time())

    def test_evidence_tool_history_cannot_satisfy_unsupported_check(self):
        # An older definition or a changed allowlist must not bypass settlement.
        with patch.object(evidence_tool, "_allowlist", return_value=("npm test",)):
            self.open_check(check="npm test")
        self.assertTrue(self.define("npm test")["reused"])
        child_started(self.home, "feat", "check")
        self.assertTrue(self.probe("child-check")["passed"])
        self.stop_verifier()
        self.refused("missing")

    def test_quoted_path_is_one_exact_argument(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        self.open_check(check='git diff --check -- "a  b"')
        self.assertTrue(self.probe(command='git diff --check -- "a b"')["passed"])
        self.refused("missing")
        self.assertTrue(self.probe(command="git  diff --check -- 'a  b'")["passed"])
        self.assertEqual(self.accept()["verdict"], "verified")

    def test_all_skipped_unittest(self):
        skipped = PASS.replace("self.assertTrue(True)", "self.skipTest('later')")
        self.fixture.write_text(skipped, encoding="utf-8")
        self.open_check()
        result = self.probe()
        self.refused("skipped")
        self.assertFalse(result["passed"])

    def test_stdout_dot_does_not_count_as_unittest_progress(self):
        skipped = PASS.replace("self.assertTrue(True)", "print('.', end=''); self.skipTest('later')")
        self.fixture.write_text(skipped, encoding="utf-8")
        self.open_check()
        self.assertFalse(self.probe()["passed"])
        self.refused("skipped")

    def test_partial_unittest(self):
        self.fixture.write_text(PASS + "    def test_skip(self): self.skipTest('later')\n", encoding="utf-8")
        self.open_check()
        self.assertTrue(self.probe()["passed"])
        self.assertEqual(self.accept()["verdict"], "verified")

    def test_verbose_unittest_description_with_class_skip(self):
        self.fixture.write_text("""import unittest
class Gate(unittest.TestCase):
    def test_gate(self):
        'Checks the export format.'
        self.assertTrue(True)

class OptionalGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raise unittest.SkipTest("optional")

    def test_extra(self): pass
""", encoding="utf-8")
        self.open_check(check=CHECK + " -v")
        result = self.probe(command=CHECK + " -v")
        self.assertIn("Checks the export format. ... ok", result["output_tail"])
        self.assertTrue(result["passed"], result)
        self.assertEqual(self.accept()["verdict"], "verified")

    def test_verbose_unittest_unpaired_description_cannot_supply_a_pass(self):
        tail = "setUpClass (other.Optional) ... skipped 'optional'\n" + "-" * 70 + "\nRan 1 test in 0.01s\n\nOK (skipped=1)"
        self.assertTrue(evidence_tool.unittest_none_executed("unrelated log ... ok\n" + tail))

    def test_unittest_class_skip_does_not_hide_a_passing_test(self):
        self.fixture.write_text(PASS + """
class Unavailable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raise unittest.SkipTest("later")

    def test_other(self): pass
""", encoding="utf-8")
        self.open_check()
        for flag, passed in [(" -q", False), (" -v", True), ("", True)]:
            with self.subTest(flag=flag):
                result = self.probe(command=CHECK + flag)
                assert_contains_at(self, result, ("output_tail",), "Ran 1 test in", "OK (skipped=1)")
                self.assertIs(result["passed"], passed, result)
        # Keep the ambiguous summary in view but drop the progress markers.
        self.assertTrue(self.probe(truncate=48)["passed"])
        self.assertEqual(self.accept()["verdict"], "verified")

    def test_unittest_logging_pytest_summary_keeps_observed_pass(self):
        self.fixture.write_text(PASS + "print('1 skipped in 0.02s')\n", encoding="utf-8")
        self.open_check()
        result = self.probe()
        self.assertIn("1 skipped", result["output_tail"])
        self.assertTrue(result["passed"], result)
        settled = self.accept()
        self.assertEqual(settled.get("verdict"), "verified", settled)

    def test_pytest_receipt_uses_full_output_before_truncation(self):
        with patch.object(evidence_tool, "_allowlist", return_value=("pytest",)):
            self.open_check(check="pytest")
            run = {"outcome": "exited", "exit_code": 0, "output": "1 skipped in 0.02s"}
            real = evidence_tool.run_verification_command

            def runner(tokens, **kwargs):
                return run if tokens == ["pytest"] else real(tokens, **kwargs)

            with patch.object(evidence_tool, "run_verification_command", side_effect=runner):
                result = self.probe(command="pytest", truncate=1)
                self.assertEqual(result["output_tail"], "s")
                self.refused("skipped")
                self.assertFalse(result["passed"])
                run["output"] = "Ran 0 tests in 0.001s\n\nOK\n1 passed, 1 skipped in 0.02s"
                self.assertTrue(self.probe(command="pytest", truncate=18)["passed"])
                self.assertEqual(self.accept()["verdict"], "verified")

    def test_unittest_output_tail(self):
        for count, expected in [(1, "skipped"), (2, "passed")]:
            noun = "test" if count == 1 else "tests"
            tail = f"Ran {count} {noun} in 0.001s\n\nOK (skipped=1)"
            self.assertEqual(receipts.classify_probe_status(
                {"passed": True, "exit_code": 0, "output_tail": tail}), expected)

    def test_unrelated_progress_cannot_rescue_an_all_skipped_suite(self):
        tail = "Ran 1 test in 0.001s\n\nOK (skipped=1)"
        for prefix in ("test_old (other.Gate.test_old) ... ok\ns", ".s\n" + tail + "\ns"):
            with self.subTest(prefix=prefix):
                self.assertTrue(evidence_tool.unittest_none_executed(prefix + "\n" + "-" * 70 + "\n" + tail))

    def test_quiet_pytest_progress_without_summary(self):
        with patch.object(evidence_tool, "_allowlist", return_value=("pytest",)):
            self.open_check(check="pytest -qq")
            run = {"outcome": "exited", "exit_code": 0, "output": "s    [100%]\n"}
            real = evidence_tool.run_verification_command

            def runner(tokens, **kwargs):
                return run if tokens == ["pytest", "-qq"] else real(tokens, **kwargs)

            with patch.object(evidence_tool, "run_verification_command", side_effect=runner):
                result = self.probe(command="pytest -qq", truncate=1)
                self.refused("skipped")
                self.assertFalse(result["passed"])
                run["output"] = ".sss [ 50%]\nssss [100%]\n"
                self.assertTrue(self.probe(command="pytest -qq")["passed"])
                self.assertEqual(self.accept()["verdict"], "verified")

    def test_quiet_pytest_uses_last_progress_block(self):
        for output in ("1 passed\ns [100%]", ". [100%]\ns [100%]", "ss [ 50%]\nsx [100%]"):
            with self.subTest(output=output):
                self.assertTrue(evidence_tool.pytest_none_executed(output))
        self.assertFalse(evidence_tool.pytest_none_executed("s [100%]\n1 passed in 0.01s"))

    def test_pytest_color_classic_and_count_output(self):
        for output in ("s\n", "sx\n", "s [1/1]", "ss [ 2/4]\nss [4/4]", ". [1/1]\ns [1/1]",
                       "\x1b[33ms\x1b[0m\x1b[33m   [100%]\x1b[0m\n",
                       "\x1b[1m1 skipped\x1b[0m in 0.02s"):
            with self.subTest(output=output):
                self.assertTrue(evidence_tool.pytest_none_executed(output))
        for output in (".s\n", ".s [ 2/4]\nss [4/4]", "\x1b[32m1 passed\x1b[0m, 1 skipped"):
            with self.subTest(output=output):
                self.assertFalse(evidence_tool.pytest_none_executed(output))

    def test_untracked_middle_edit_invalidates_pass(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        large = self.root / "large.bin"
        large.write_bytes(bytes(3 * 1024 * 1024))
        self.open_check()
        self.assertTrue(self.probe()["passed"])
        with large.open("r+b") as stream:
            stream.seek(1500000)
            stream.write(b"x")
        self.refused("stale")

    def test_cumulative_hash_budget_cannot_attest_partial_tree(self):
        self.open_check()
        (self.root / "other").write_bytes(bytes(len(PASS)))
        with patch.object(receipts, "_MAX_TREE_BYTES", len(PASS) + 1):
            self.assertTrue(self.probe()["passed"])
            self.refused("missing")

    def test_a_person_reads_verified_only_when_omh_saw_every_criterion_pass(self):
        seen = dict(CRITERIA[0], check=CHECK)
        for run, criteria, words in (
                ("seen", [seen], "verified · 1/1 criteria met (1 observed, 0 reported)"),
                ("mixed", [seen, CRITERIA[1]], "reported · 2/2 criteria met (1 observed, 1 reported)"),
                ("told", CRITERIA, "reported · 2/2 criteria met (0 observed, 2 reported)")):
            with self.subTest(run=run):
                call(action="define", run=run, nodes=NODES, criteria=criteria)
                handoff(self.home, run, "build")
                call(action="settle", run=run, node="build", outcome="accepted")
                handoff(self.home, run, "check", ALL_MET)
                self.assertTrue(self.probe()["passed"])
                done = call(action="settle", run=run, node="check", outcome="accepted")
                self.assertEqual(done["verdict"], "verified", "the stored verdict stays")
                graph = build_delegation_graph(self.home.omh, self.home.hermes, PARENT)
                page = desktop_runs.run_detail(self.home.omh, self.home.hermes, ledger_key(PARENT), run)["run"]
                self.assertEqual(moment({"name": "omh_dag", "result": json.dumps(done)}, set())[0], f"end · done · {words}")
                self.assertEqual(dag_run_summary(graph).partition("done 2/2 · ")[2], words)
                self.assertTrue(end_block(graph, lanes_of(graph)).splitlines()[1].endswith(f"ended · {words}"))
                self.assertEqual(_dag_goal(self.home.omh, self.home.hermes, PARENT)[1], words)
                self.assertEqual(page["verdict"], words.partition(" · ")[0])
                self.assertEqual("report the goal met on a helper's word" in done["say"], run != "seen")

    def test_child_receipt_and_mixed_status(self):
        self.open_check()
        child_started(self.home, "feat", "check")
        self.assertTrue(self.probe("child-check")["passed"])
        self.stop_verifier()
        done = self.accept()
        self.assertEqual(done.get("verdict"), "verified", done)
        status = call(action="status", run="feat")
        self.assertEqual([i["evidence"] for i in status["criteria"]["items"]], ["observed", "reported"])
        self.assertIn("1 observed", status["status_line"])
        self.assertIn("1 reported", done["say"])
        record = record_of(self.home)
        self.assertNotIn("kanban_dispatch", record)
        attempt = next(n for n in record["nodes"] if n["id"] == "check")["attempts"][-1]
        self.assertEqual(attempt["child_tools"], {"omh_gather_evidence": 1, "write_file": 1})
        self.assertIs(attempt["verify_ran"], True)
        detail = desktop_runs.run_detail(self.home.omh, self.home.hermes, ledger_key(PARENT), "feat")
        self.assertEqual([i["evidence"] for i in detail["run"]["criteria"]], ["observed", "reported"])
        self.assertIn("1 observed", moment({"name": "omh_dag", "result": json.dumps(done)}, set())[0])
        step = read_step_evidence(self.home.omh, PARENT, "d:feat:check")
        body = evidence({}, "", step)[1]
        assert_contains(self, body, "api: met observed", "docs: met reported")

    def test_fast_parent_and_store_guard(self):
        ready = self.open_check(fast=True)
        self.assertIn(CHECK, ready["say"])
        batch = [{"node": "check", "outcome": "accepted"}]
        refused = call(action="settle", run="feat", settles=batch)
        self.assertEqual(refused["reason"], "criteria_evidence_missing")
        self.assertTrue(self.probe()["passed"])
        self.assertEqual(call(action="settle", run="feat", settles=batch)["verdict"], "verified")
        store = self.home.omh / "runtime" / "kanban_dag_evidence"
        target, = store.rglob("api.json")
        for tool, args in [("write_file", {"path": str(target)}),
                           ("patch", {"patch": f"*** Begin Patch\n*** Delete File: {target}\n*** End Patch"})]:
            held = pre_tool_call(tool_name=tool, args=args, session_id=PARENT, task_id="terminal",
                                 turn_id="turn-1", **self.home.hooks())
            self.assertEqual(held["action"], "block")

    def test_repair_needs_fresh_probe(self):
        self.open_check()
        self.assertTrue(self.probe()["passed"])
        call(action="settle", run="feat", node="check", outcome="failed", reason="fix")
        call(action="repair", run="feat", node="check", nodes=[node("fix", scope=("src/api.py",))])
        handoff(self.home, "feat", "fix")
        call(action="settle", run="feat", node="fix", outcome="accepted")
        handoff(self.home, "feat", "check", ALL_MET)
        self.refused("stale")
        self.assertTrue(self.probe()["passed"])
        self.assertEqual(self.accept()["verdict"], "verified")

    def test_wrong_command_or_session_does_not_count(self):
        self.open_check()
        self.assertTrue(self.probe("elsewhere")["passed"])
        self.assertTrue(self.probe(command=CHECK + " -v")["passed"])
        self.refused("missing")

    def test_child_cannot_attest_another_open_run(self):
        self.open_check()
        call(action="define", run="other", nodes=NODES, criteria=[dict(CRITERIA[0], check=CHECK)])
        handoff(self.home, "other", "build")
        call(action="settle", run="other", node="build", outcome="accepted")
        child_started(self.home, "other", "check")
        self.assertTrue(self.probe("child-check")["passed"])
        stop(self.home, "child-check", now=time.time())
        handoff(self.home, "other", "check", ALL_MET)
        other = call(action="settle", run="other", node="check", outcome="accepted")
        self.assertEqual(other.get("verdict"), "verified", other)
        self.refused("missing")

    def test_workspace_mismatch_and_mutation_during_probe_do_not_attest(self):
        self.open_check()
        nested = self.root / "sub"
        nested.mkdir()
        (nested / self.fixture.name).write_text(PASS, encoding="utf-8")
        self.assertTrue(self.probe(workdir="sub")["passed"])
        self.refused("missing")
        self.fixture.write_text(PASS + "from pathlib import Path\nPath('changed').touch()\n", encoding="utf-8")
        self.assertTrue(self.probe()["passed"])
        self.refused("missing")

    def test_remote_check_stays_unobserved_even_with_passing_host_probe(self):
        for backend in ("docker", "ssh"):
            with self.subTest(backend), patch.object(dag_tool, "terminal_backend", return_value=backend), \
                    patch.object(dag_tool, "backend_root", return_value=("/remote", "")):
                defined = call(action="define", run=backend, nodes=NODES, criteria=[dict(CRITERIA[0], check=CHECK)])
                self.assertIn("cannot observe", defined["say"])
                with patch.object(dag_tool, "read_handoff", return_value=(True, "")):
                    ready = call(action="settle", run=backend, node="build", outcome="accepted")
                self.assertEqual(ready["criteria"]["unobserved"], ["api"])
                self.assertTrue(self.probe()["passed"])
                handoff_path = handoff(self.home, backend, "check", ALL_MET)
                lines = handoff_path.read_text(encoding="utf-8").splitlines()
                with patch.object(dag_tool, "read_handoff_criteria", return_value=(True, "", lines)):
                    result = call(action="settle", run=backend, node="check", outcome="accepted")
                self.assertEqual(result["reason"], "criteria_unobserved")
                self.assertFalse((self.home.omh / "runtime" / "kanban_dag_evidence").exists())

    def test_failed_attempt_cannot_present_a_report_as_observed(self):
        self.open_check()
        result = call(action="settle", run="feat", node="check", outcome="failed", reason="no receipt")
        assert_fields(self, result, "criteria", unobserved=["api"], met=1)

    def test_schema_explains_how_to_prove_or_waive_a_criterion(self):
        criteria = dag_tool.OMH_DAG_SCHEMA["parameters"]["properties"]["criteria"]
        fields = criteria["items"]["properties"]
        self.assertEqual(fields["check"]["type"], "string")
        self.assertEqual(fields["waived"]["type"], "string")
        self.assertIn("omh_gather_evidence", fields["check"]["description"])

    def test_impossible_checks_refused_before_dispatch_and_same_run_retried(self):
        checks = [dict(CRITERIA[0], check="grep -n 'omh setup' README.md"),
                  dict(CRITERIA[1], check="grep -n 'omh doctor' docs/INSTALLATION.md")]
        with patch.object(evidence_tool, "run_verification_command") as runner, \
                patch.object(dag_tool, "send_dag_changed") as notify:
            result = call(action="define", run="feat", nodes=NODES, criteria=checks, fast=True)
            runner.assert_not_called()
            notify.assert_not_called()
        self.assertEqual((result["status"], result["reason"]), ("refused", "unsupported_criterion_check"))
        self.assertFalse(result.get("calls"))
        self.assertFalse(dag_run.record_path(self.home.omh, PARENT, "feat").exists())
        for word in ("api", "docs", "omh_gather_evidence", "allowlisted", "waived", "VERIFY"):
            self.assertIn(word, result["say"])
        self.assertNotIn("README.md", result["say"])
        # A corrected check can use the original id. Only a real passing receipt counts.
        self.open_check(fast=True)
        self.refused("missing")
        self.assertTrue(self.probe()["passed"])
        self.assertEqual(self.accept()["verdict"], "verified")

    def test_declaration_can_name_a_future_test_but_probe_still_needs_its_source(self):
        command = "python -m unittest test_future"
        result = call(action="define", run="feat", fast=True,
                      nodes=[node("build", scope=("test_future.py",)), NODES[1]],
                      criteria=[dict(CRITERIA[0], check=command), CRITERIA[1]])
        self.assertEqual(result["status"], "ok", result)
        self.assertFalse(self.probe(command=command)["passed"])
        (self.root / "test_future.py").write_text(PASS, encoding="utf-8")
        handoff(self.home, "feat", "build")
        call(action="settle", run="feat", node="build", outcome="accepted")
        handoff(self.home, "feat", "check", ALL_MET)
        self.refused("missing")
        self.assertTrue(self.probe(command=command)["passed"])
        self.assertEqual(self.accept()["verdict"], "verified")

    def test_unittest_preflight_rejects_impossible_test_selections(self):
        for selector in ("test_gate.Gate.setUp", "tests/helpers.py", "test_new.Gate.setUp", "os.test_new"):
            with self.subTest(selector=selector):
                result = call(action="define", run="feat", nodes=NODES,
                              criteria=[dict(CRITERIA[0], check=f"python -m unittest {selector}")])
                self.assertEqual(result.get("reason"), "unsupported_criterion_check", result)
        self.assertFalse(dag_run.record_path(self.home.omh, PARENT, "feat").exists())

    def test_impossible_extend_preserves_record_and_round(self):
        call(action="define", run="plain", nodes=[node("build", scope=("src/",))])
        handoff(self.home, "plain", "build")
        call(action="settle", run="plain", node="build", outcome="accepted")
        before = record_bytes(self.home, "plain")
        extended = call(action="extend", run="plain", nodes=[node("more", depends_on=("build",), role="verify")],
                        criteria=[{"id": "unsafe", "text": "Suite passes", "check": "python -m unittest -s ../"}])
        self.assertIn("unsafe", extended["say"])
        self.assertEqual(extended["reason"], "unsupported_criterion_check")
        self.assertEqual(record_bytes(self.home, "plain"), before)
        retried = call(action="extend", run="plain", nodes=[node("more", depends_on=("build",), role="verify")],
                       criteria=[{"id": "unsafe", "text": "Suite passes", "check": CHECK}])
        self.assertEqual(retried["status"], "ok", retried)
