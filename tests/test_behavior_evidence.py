"""Paired defect evidence comes only from the existing allowlisted runner."""
from __future__ import annotations

from contextlib import chdir
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from _delegation_state import PARENT, homes
from test_dag_tool import call, handoff, node, slots_table
from omh.plugin_bundle.omh import behavior_evidence, dag_run
from omh.plugin_bundle.omh.tools import evidence_tool
from omh.tui.dag_evidence import evidence, read_step_evidence
from omh.tui.gateway import Event
from omh.tui.transcript import Transcript

PYTHON = "python" if shutil.which("python") else "python3"
CHECK, CONTROL, OTHER = [
    f"{PYTHON} -m unittest -v test_lookup.Search.test_{name}" for name in ("case", "exclude", "trim")
]
TESTS = """import unittest
from lookup import matches

class Search(unittest.TestCase):
    def test_case(self):
        self.assertTrue(matches("CI", "ci"))

    def test_exclude(self):
        self.assertFalse(matches("CI", "CD"))

    def test_trim(self):
        self.assertTrue(matches("CI ", "CI"))
"""
BUG = "def matches(left, right): return left == right\n"
FIX = "def matches(left, right): return left.casefold() == right.casefold()\n"


class BehaviorProbeTests(unittest.TestCase):
    def setUp(self):
        self.home = self.enterContext(homes())
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(chdir(self.repo))
        self.module = self.repo / "test_lookup.py"
        self.app = self.repo / "lookup.py"
        self.module.write_text(TESTS, encoding="utf-8")
        self.app.write_text(BUG, encoding="utf-8")

    def probe(self, phase, ids=("case",), commands=(CHECK, CONTROL), *, session=PARENT, truncate=1):
        spec = {"phase": phase, "ids": list(ids)}
        result = json.loads(evidence_tool.omh_evidence_handler(
            {"commands": list(commands), "behavior": spec, "truncate": truncate}, session_id=session))
        self.assertNotIn("error", result, result)
        return result

    def test_multiple_requirements_are_independent_and_open_conditions_come_first(self):
        args = (("case", "trim"), (CHECK, CONTROL, OTHER, CONTROL))
        first = self.probe("before", *args)
        self.assertEqual([item["status"] for item in first["behavior"]["items"]], ["reproduced"] * 2)
        self.assertTrue(all(len(res["output_tail"]) <= 1 for res in first["results"]))
        self.app.write_text(FIX, encoding="utf-8")
        after = self.probe("after", *args)
        self.assertFalse(after["all_pass"])
        self.assertEqual([(item["id"], item["status"]) for item in after["behavior"]["items"]],
                         [("trim", "still_failing"), ("case", "reproduced_to_fixed")])
        chat = Transcript()
        chat.apply(Event("tool.complete", PARENT, {"name": "omh_gather_evidence", "tool_id": "test", "result": after}))
        self.assertEqual(chat.blocks[-1].tools[0].output,
                         ("trim · still failing", "case · reproduced → fixed · control passed"))
        ledger = next((self.home.omh / "runtime" / "kanban_dag_evidence" / "behavior").glob("*.json"))
        persisted = ledger.read_text(encoding="utf-8")
        for raw in (CHECK, "test_lookup", str(self.repo), PARENT, "Traceback", "AssertionError"):
            self.assertNotIn(raw, persisted)

    def test_compaction_reopens_without_executing_tests_and_changes_expire_results(self):
        self.home.session(PARENT, "local")
        self.probe("before")
        self.app.write_text(FIX, encoding="utf-8")
        self.assertTrue(self.probe("after")["all_pass"])
        successor = "20261020_142100_next"
        self.home.rotate(PARENT, successor, at=100)
        with patch.object(evidence_tool, "_run_command", side_effect=AssertionError("status executed tests")):
            self.assertTrue(self.probe("status", session=successor)["all_pass"])
            self.assertFalse(self.probe("status", session="other")["all_pass"])
            with patch.dict(os.environ, LC_ALL="C" if os.environ.get("LC_ALL", os.environ.get("LANG")) != "C" else "POSIX"):
                self.assertEqual(self.probe("status")["behavior"]["items"][0]["status"], "environment_changed")
            self.app.write_text(BUG, encoding="utf-8")
            self.assertEqual(self.probe("status")["behavior"]["items"][0]["status"], "stale")
            self.module.write_text(TESTS.replace('matches("CI", "ci")', "True"), encoding="utf-8")
            self.assertEqual(self.probe("status")["behavior"]["items"][0]["status"], "tests_changed")

    def test_unchanged_tree_irrelevant_green_and_new_check_never_count_as_a_fix(self):
        self.probe("before")
        self.assertEqual(self.probe("after")["behavior"]["items"][0]["status"], "unchanged")
        self.app.write_text(FIX, encoding="utf-8")
        other = self.probe("after", commands=(CONTROL, CHECK))
        self.assertEqual(other["behavior"]["items"][0]["status"], "checks_changed")
        self.assertFalse(other["all_pass"])
        self.assertEqual(self.probe("before")["behavior"]["items"][0]["status"], "not_reproduced")

    def test_dag_requires_both_checks_and_exposes_only_a_historical_accepted_pair(self):
        slots_table(self.home)
        item = {"id": "case", "text": "Find mixed case", "check": CHECK, "control": CONTROL}
        nodes = [node("build", scope=("lookup.py",)),
                 dict(node("verify", role="verify", depends_on=("build",)), local=False)]
        defined = call(action="define", run="repair", criteria=[item], nodes=nodes)
        self.assertEqual(defined["status"], "ok", defined)
        self.assertIn("before", defined["behavior_checks"])
        self.probe("before")
        self.app.write_text(FIX, encoding="utf-8")
        handoff(self.home, "repair", "build")
        self.assertEqual(call(action="settle", run="repair", node="build", outcome="accepted")["status"], "ok")
        path = dag_run.record_path(self.home.omh, PARENT, "repair")
        record = dag_run.read_run(path)
        token = dag_run.attempt_token(next(n for n in record["nodes"] if n["id"] == "verify"))
        handoff(self.home, "repair", "verify", f"CRITERION case #{token}: met - fixed")
        ordinary = json.loads(evidence_tool.omh_evidence_handler({"commands": [CHECK]}, session_id=PARENT))
        self.assertTrue(ordinary["all_pass"])
        rejected = call(action="settle", run="repair", node="verify", outcome="accepted")
        self.assertEqual(rejected.get("reason"), "criteria_evidence_skipped", rejected)
        self.assertTrue(self.probe("after")["all_pass"])
        self.app.write_text(FIX + "# changed\n", encoding="utf-8")
        stale = call(action="settle", run="repair", node="verify", outcome="accepted")
        self.assertEqual(stale.get("reason"), "criteria_evidence_stale", stale)
        self.assertTrue(self.probe("after")["all_pass"])
        accepted = call(action="settle", run="repair", node="verify", outcome="accepted")
        self.assertEqual(accepted["status"], "ok", accepted)
        self.assertEqual(accepted["criteria"]["items"][0]["behavior_at_settle"], "reproduced_to_fixed")
        step = read_step_evidence(self.home.omh, PARENT, "d:repair:verify", hermes_home=self.home.hermes)
        self.assertEqual(step.observed_ids, ("case",))
        self.assertIn("reproduced → fixed at settle", evidence({}, "", step)[1])

    def test_model_results_and_malformed_pairs_cannot_enter_the_ledger(self):
        for spec, session, control in (({"ids": ["case"], "phase": "before", "passed": True}, PARENT, CONTROL),
                                       ({"ids": ["case"], "phase": "after"}, "", CONTROL),
                                       ({"ids": ["case"], "phase": "after"}, PARENT, CHECK),
                                       ({"ids": ["case"], "phase": "before"}, PARENT, "git diff --check"),
                                       ({"ids": ["case"], "phase": "before"}, PARENT, "echo green")):
            with patch.object(evidence_tool, "_run_command", side_effect=AssertionError("invalid pair executed")):
                result = json.loads(evidence_tool.omh_evidence_handler(
                    {"commands": [CHECK, control], "behavior": spec}, session_id=session))
                self.assertFalse(result["all_pass"])
        for control in (CHECK, "python -m unittest", "git diff", None):
            with self.assertRaises(dag_run.DagRefusal):
                dag_run._validated_criteria([{"id": "case", "text": "Check", "check": CHECK, "control": control}])

    def test_empty_constant_or_duplicate_controls_are_refused_before_running_either_probe(self):
        for replacement in ("pass", "self.assertTrue(True)", 'self.assertFalse(matches("CI", "ci"))',
                            'self.assertTrue(matches("CI", "CI"))',
                            'self.assertEqual(matches("CI", "CD"), matches("CI", "CD"))'):
            self.module.write_text(TESTS.replace('self.assertFalse(matches("CI", "CD"))', replacement), encoding="utf-8")
            with patch.object(evidence_tool, "_run_command", side_effect=AssertionError("weak control executed")):
                result = json.loads(evidence_tool.omh_evidence_handler(
                    {"commands": [CHECK, CONTROL], "behavior": {"ids": ["case"], "phase": "before"}},
                    session_id=PARENT))
                self.assertFalse(result["all_pass"])
                self.assertIn("distinct inputs", result["error"])

    def test_shared_outer_conversion_cannot_match_unrelated_inputs(self):
        wrapped = TESTS.replace('self.assertTrue(matches("CI", "ci"))',
                                'self.assertEqual(str(matches("CI", "ci")), "True")')
        for expression in ("str(7)", "str(len('1234567'))", "str(other('value'))",
                           'str(matches("CI", "CD") or True)'):
            self.module.write_text(wrapped.replace('self.assertFalse(matches("CI", "CD"))',
                                                    f'self.assertEqual({expression}, "7")'), encoding="utf-8")
            with patch.object(evidence_tool, "_run_command", side_effect=AssertionError("unrelated control ran")):
                result = json.loads(evidence_tool.omh_evidence_handler(
                    {"commands": [CHECK, CONTROL], "behavior": {"ids": ["case"], "phase": "before"}},
                    session_id=PARENT))
                self.assertFalse(result["all_pass"])
                self.assertIn("distinct inputs", result["error"])
        self.module.write_text(wrapped.replace('self.assertFalse(matches("CI", "CD"))',
                                               'self.assertEqual(str(matches("CI", "CD")), "False")'), encoding="utf-8")
        self.assertEqual(self.probe("before")["behavior"]["items"][0]["status"], "reproduced")
        self.app.write_text("def matches(left, right): return True\n", encoding="utf-8")
        result = self.probe("after")
        self.assertFalse(result["all_pass"])
        self.assertEqual(result["behavior"]["items"][0]["status"], "control_failed")

    def test_same_function_spelling_in_another_namespace_is_not_a_control(self):
        (self.repo / "other.py").write_text("def matches(left, right): return False\n", encoding="utf-8")
        (self.repo / "test_other.py").write_text(TESTS.replace("from lookup", "from other"), encoding="utf-8")
        foreign = CONTROL.replace("test_lookup", "test_other")
        with patch.object(evidence_tool, "_run_command", side_effect=AssertionError("foreign control ran")):
            result = json.loads(evidence_tool.omh_evidence_handler(
                {"commands": [CHECK, foreign], "behavior": {"ids": ["case"], "phase": "before"}},
                session_id=PARENT))
            self.assertFalse(result["all_pass"])
            self.assertIn("same class", result["error"])
        self.assertFalse(behavior_evidence.valid_pair(CHECK, CONTROL.replace(".Search.", ".Other.")))

    def test_repeated_trials_require_equal_counts_and_no_skips(self):
        pair = ("assertion_failed", "passed")
        passed = ["passed", "passed"]
        tree, old = "tree:" + "a" * 64, "tree:" + "b" * 64
        row = {"before": [list(pair), passed], "before_tree": old, "after_tree": tree, "after": [passed]}
        self.assertEqual(behavior_evidence._verdict(row, {}, 2, tree), "trial_mismatch")
        row["after"].append(["unobserved", "passed"])
        self.assertEqual(behavior_evidence._verdict(row, {}, 2, tree), "unobserved")
        row["after"][1] = passed
        self.assertEqual(behavior_evidence._verdict(row, {}, 2, tree), "reproduced_to_fixed")
        row["after"][1] = ["passed", "assertion_failed"]
        self.assertEqual(behavior_evidence._verdict(row, {}, 2, tree), "control_failed")

    def test_nonzero_exit_setup_and_import_errors_are_not_reproductions(self):
        for output in ("ImportError: failed", "FAIL: test_case (test_lookup.Search.test_case)\n"
                       '  File "test_lookup.py", line 2, in setUp\nAssertionError: false\n'
                       "Ran 1 test in 0.001s\n\nFAILED (failures=1)"):
            result = {"evidence_type": "observed_local_command", "output_tail": output, "exit_code": 1,
                      "passed": False}
            self.assertEqual(behavior_evidence.observation(CHECK, result), "unobserved")

    def test_a_plain_pass_or_forged_summary_cannot_reopen_as_a_paired_fix(self):
        item = {"id": "case", "check": CHECK, "control": CONTROL}
        row = {"status": "passed", "check": CHECK, "tree_digest": "tree:" + "a" * 64}
        attempt = {"observed_criteria": {"case": row}, "outcome": "accepted"}
        self.assertEqual(dag_run.checked_status(item, attempt, "met"), "unobserved")
        row.update(control=CONTROL, behavior="reproduced_to_fixed", before_tree="old", environment="local")
        self.assertEqual(dag_run.checked_status(item, attempt, "met"), "unobserved")
