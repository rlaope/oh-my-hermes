"""The run rules of `omh_dag` that a goal loop leans on: repairs, re-verification, blocked nodes, the stored record.

Each test drives the tool the way Hermes calls it (`test_dag_tool.call`) and
reads what the parent would read: the task context of the next call, the run
state, the rows, and the stored record.
"""

from __future__ import annotations

import itertools
import json
import os
import shlex
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from _local_package import load_local_package
from _module_patch import patch_modules

load_local_package()

from _delegation_state import PARENT, continued_before_the_update, dispatched, homes, start, stop  # noqa: E402
from omh.plugin_bundle.omh import dag_run, desktop_runs  # noqa: E402
from omh.plugin_bundle.omh.delegation_graph import closing_usage  # noqa: E402
from omh.plugin_bundle.omh.delegation_ledger import (  # noqa: E402
    ledger_key, ledger_path, observe_delegate_call, observe_subagent_stop, read_ledger)
from omh.plugin_bundle.omh.named_owner_choice import note_turn_owners  # noqa: E402
from omh.plugin_bundle.omh.tools import dag_tool  # noqa: E402
from omh.tui.dag_evidence import read_step_evidence  # noqa: E402
from test_dag_tool import (  # noqa: E402
    NOT_LIVE, PROMPT, STOPPING, ask_stop, call, child_ended, child_started, handoff, hermes_process, node, slots_table,
)


def calls_by_node(result: dict) -> dict[str, dict]:
    return {node_id: task for call_row in result.get("calls", [])
            for node_id, task in zip(call_row["nodes"], call_row["tasks"])}


def states(result: dict) -> dict[str, str]:
    return {row["id"]: row["state"] for row in result["nodes"]}


def record_of(home, run: str = "feat") -> dict:
    return json.loads(dag_run.record_path(home.omh, PARENT, run).read_text(encoding="utf-8"))


class SavedGoalLifecycleTests(unittest.TestCase):
    """Delivery checks only: no live worker compliance is inferred."""

    def test_retry_repair_reverification_and_extend_keep_the_saved_goal(self) -> None:
        goal = "Retain executable engine and output quality; compare the same task before accepting."
        with homes() as home:
            slots_table(home)
            definitions = [node("api", scope=("a.py",)), node("verify", role="verify", depends_on=("api",))]
            call(action="define", run="feat", goal=goal, nodes=definitions)
            # A repeated definition does not replace the immutable saved goal.
            call(action="define", run="feat", goal="Only package tests now", nodes=definitions)
            retried = call(action="settle", run="feat", node="api", outcome="failed", provider_error=True)
            self.assertEqual(retried["calls"][0]["route"]["action"], "fallback")
            call(action="settle", run="feat", node="api", outcome="failed")
            repaired = call(action="repair", run="feat", node="api", nodes=[node("api-fix", scope=("a.py",))])
            handoff(home, "feat", "api-fix")
            verified = call(action="settle", run="feat", node="api-fix", outcome="accepted")
            self.assertIn("api-fix.md", calls_by_node(verified)["verify"]["context"])
            call(action="settle", run="feat", node="verify", outcome="failed")
            verify_repair = call(action="repair", run="feat", node="verify", nodes=[node("fix", scope=("a.py",))])
            handoff(home, "feat", "fix")
            reverified = call(action="settle", run="feat", node="fix", outcome="accepted")
            handoff(home, "feat", "verify")
            done = call(action="settle", run="feat", node="verify", outcome="accepted")
            self.assertEqual(done["state"], "done")
            extended = call(action="extend", run="feat", nodes=[node("craft", depends_on=("verify",), scope=("craft.py",)),
                            node("verify-output", role="verify", depends_on=("craft",))])
            handoff(home, "feat", "craft")
            extend_verified = call(action="settle", run="feat", node="craft", outcome="accepted")
            for result, node_id in ((retried, "api"), (repaired, "api-fix"), (verified, "verify"),
                                    (verify_repair, "fix"), (reverified, "verify"), (extended, "craft"),
                                    (extend_verified, "verify-output")):
                with self.subTest(node=node_id, result=result):
                    self.assertEqual(result["status"], "ok", result)
                    context = calls_by_node(result)[node_id]["context"]
                    self.assertIn(f"Run goal (saved):\n{goal}\n", context)
                    self.assertIn("not permission to widen your SCOPE", context)
                    if "verify" in node_id:
                        self.assertIn("Check the complete run goal", context)
            self.assertEqual(record_of(home)["goal"], goal)

    def test_ready_reoffers_reloaded_legacy_records_without_inventing_a_goal(self) -> None:
        for legacy in (None, "", "   "):
            with self.subTest(goal=legacy), homes() as home:
                slots_table(home)
                call(action="define", run="feat", nodes=[node("api")])
                path = dag_run.record_path(home.omh, PARENT, "feat")
                record = record_of(home)
                if legacy is None:
                    record.pop("goal")
                else:
                    record["goal"] = legacy
                path.write_text(json.dumps(record), encoding="utf-8")
                with patch.object(dag_tool.time, "time", return_value=time.time() + dag_run.HANDOUT_STALE_SECONDS + 1):
                    ready = call(action="ready", run="feat")
                task = calls_by_node(ready)["api"]
                self.assertNotIn("Run goal (saved):", task["context"])
                self.assertNotIn("None", task["context"])
                self.assertEqual(task["goal"], "Node api [dag:feat/api]")

    def test_ready_reoffers_saved_goal_at_its_existing_limit(self) -> None:
        goal = "Q" * dag_run.MAX_GOAL_CHARS
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", goal=goal, nodes=[node("api")])
            with patch.object(dag_tool.time, "time", return_value=time.time() + dag_run.HANDOUT_STALE_SECONDS + 1):
                ready = call(action="ready", run="feat")
            self.assertIn(f"Run goal (saved):\n{goal}\n", calls_by_node(ready)["api"]["context"])


class BaselineNodeTests(unittest.TestCase):
    def test_baseline_is_not_verification_or_coding(self) -> None:
        for node_id, label in (("baseline", "Verify existing tests"),
                               ("verify-baseline", "Capture failures"),
                               ("capture", "Audit BASELINE failures")):
            with self.subTest(node_id=node_id, label=label):
                baseline = node(node_id, label=label, scope=("baseline.txt",))
                self.assertTrue(dag_run.is_baseline(baseline))
                self.assertFalse(dag_run.is_verification(baseline))
                self.assertFalse(dag_run.is_coding(baseline))
        for label in ("Prebaseline check", "Baselineish change"):
            with self.subTest(label=label):
                self.assertFalse(dag_run.is_baseline(node("api", label=label)))
        record = dag_run.new_record(PARENT, "feat", "Feature", "", [
            node("baseline", role="baseline", scope=("baseline.txt",)), node("api", scope=("api.py",)),
        ], time.time())
        derived = dag_run.derive(record, [], time.time())
        self.assertEqual([unit["unit_id"] for unit in dag_tool.export_units(record, derived, "codex")], ["api"])
        with homes() as home:
            slots_table(home)
            note_turn_owners(PARENT, "/dag-ulw build it with codex")
            result = call(action="define", run="feat", nodes=[
                node("baseline", role="baseline", scope=("baseline.txt",)),
                {**node("api", scope=("api.py",)), "owner": "codex"},
            ])
            self.assertIn("baseline", calls_by_node(result))
            self.assertEqual(result["export"]["nodes"], ["api"])

    def test_lint_verify_without_baseline(self) -> None:
        for prompt in ("Run the FULL SUITE", "python -m unittest discover -s tests", "pytest", "Run `pytest -q`",
                       "VERIFY: pytest, exit 0", "python -m pytest --maxfail=1 -k 'not slow'",
                       "pytest --tb short", "pytest tests/test_api.py && pytest -q"):
            with self.subTest(prompt=prompt):
                definitions = [node("api"), node("verify", role="verify", depends_on=("api",), prompt=prompt)]
                self.assertIn("verify_without_baseline:verify", dag_run.lint(definitions))
                definitions.insert(0, node("baseline", role="baseline"))
                self.assertIn("verify_without_baseline:verify", dag_run.lint(definitions))
                definitions[1]["depends_on"] = ["baseline"]
                self.assertNotIn("verify_without_baseline:verify", dag_run.lint(definitions))
        for prompt in ("pytest tests/test_api.py", "pytest -q tests/", "pytest -k 'not slow' tests",
                       "python -m unittest tests.test_api", "Run the focused suite", "pytest.ini"):
            with self.subTest(prompt=prompt):
                self.assertNotIn("verify_without_baseline:verify", dag_run.lint([node("verify", prompt=prompt)]))
        self.assertNotIn("verify_without_baseline:baseline", dag_run.lint([
            node("baseline", role="baseline", label="Verify baseline", prompt="Run full suite"),
        ]))

    def test_verify_held_when_baseline_failed(self) -> None:
        for outcome in ("failed", "blocked"):
            for indirect in (False, True):
                with self.subTest(outcome=outcome, indirect=indirect), homes() as home:
                    slots_table(home)
                    definitions = [node("baseline", role="baseline"), node("side")]
                    if indirect:
                        definitions.append(node("api", depends_on=("baseline",)))
                    definitions.append(node("verify", role="verify", depends_on=("api" if indirect else "baseline",)))
                    started = call(action="define", run="feat", nodes=definitions)
                    self.assertIn("side", calls_by_node(started))
                    failed = call(action="settle", run="feat", node="baseline", outcome=outcome)
                    ready = call(action="ready", run="feat")
                    for result in (failed, ready):
                        row = next(item for item in result["nodes"] if item["id"] == "verify")
                        self.assertEqual((row["state"], row["held_by"], row["attempts"]), ("held", ["baseline"], 0))
                        self.assertNotIn("verify", calls_by_node(result))
                    record = record_of(home)
                    self.assertNotIn("verify", dag_run.offerable(record, dag_run.derive(record, [], time.time()),
                                                                time.time()))

    def _baseline_context(self, home) -> tuple[dict, str]:
        record = dag_run.new_record(PARENT, "feat", "Feature", "", [
            node("baseline", role="baseline"),
            node("old-tests", role="baseline", label="Capture BASELINE failures"),
            node("unrelated-baseline", role="baseline"),
            node("api", depends_on=("baseline", "old-tests")),
            node("verify", role="verify", depends_on=("api",)),
        ], time.time())
        record["handoff_root"] = "/sandbox-home/dev/.omh/dag"
        derived = dag_run.derive(record, [], time.time())
        context = dag_run.task_for(record, record["nodes"][-1], home.omh, derived)["context"]
        return record, context

    def _baseline_line(self, home) -> str:
        return next(line for line in self._baseline_context(home)[1].splitlines() if line.startswith("Baseline:"))

    def test_verify_task_names_baseline_handoff(self) -> None:
        with homes() as home:
            record, context = self._baseline_context(home)
            baseline_lines = [line for line in context.splitlines() if line.startswith("Baseline:")]
            self.assertEqual(len(baseline_lines), 2)
            for baseline_id, line in zip(("baseline", "old-tests"), baseline_lines):
                self.assertIn(dag_run.node_handoff(record, home.omh, baseline_id), line)
                self.assertIn("Read", line)
                self.assertIn("same test id and assertion/error signature", line)
            self.assertNotIn("unrelated-baseline.md", "\n".join(baseline_lines))
            producer = dag_run.task_for(record, record["nodes"][-2], home.omh,
                                        dag_run.derive(record, [], time.time()))["context"]
            self.assertNotIn("Baseline:", producer)

    def test_matching_baseline_failure_may_be_exempted_but_is_disclosed(self) -> None:
        # Worker guidance only: this pins the generated instruction, not live compliance.
        with homes() as home:
            line = self._baseline_line(home)
        self.assertIn("Exempt only a failure it lists that you re-ran here with the same test id and "
                      "assertion/error signature", line)
        self.assertIn("under a comparable command and environment at the pinned base and candidate revisions", line)
        self.assertIn("report it as pre-existing", line)
        self.assertIn("does not make an unmet full-suite-green goal done", line)
        self.assertNotIn("fail only on test failures absent from the baseline list", line)

    def test_baseline_exemption_never_waives_changed_or_unevidenced_failures(self) -> None:
        # Worker guidance only: this pins the generated instruction, not live compliance.
        with homes() as home:
            line = self._baseline_line(home)
        for guard in ("same-id failure that changed", "missing evidence", "skipped or reduced coverage",
                      "collection/execution/exit errors", "security or mandatory gates"):
            with self.subTest(guard=guard):
                self.assertIn(guard, line)
        self.assertIn("never exempt: fail them", line)

    def test_baseline_failures_do_not_close_an_unmet_full_suite_goal(self) -> None:
        with homes() as home:
            context = self._baseline_context(home)[1]
        self.assertIn("does not make an unmet full-suite-green goal done", context)
        self.assertIn("Check the complete run goal, not only this node's local VERIFY", context)
        self.assertIn("Name each unmet or unobserved goal criterion", context)

    def test_baseline_quality_bar_carries_the_same_comparison_guards(self) -> None:
        from omh.skills.dag_ulw_skill import DEFINITION

        bullets = [bullet for bullet in DEFINITION.quality_bar if "`baseline` node" in bullet]
        self.assertEqual(len(bullets), 1)
        bullet = bullets[0]
        for term in ("test id, assertion/error signature", "comparable command", "pinned base and candidate revisions",
                     "changed same-id failure", "missing evidence", "skipped or reduced coverage",
                     "collection/exit errors", "security/mandatory gates", "pre-existing",
                     "full-suite-green goal met"):
            with self.subTest(term=term):
                self.assertIn(term, bullet)


class ParkedNodeTests(unittest.TestCase):
    def test_parked_wait_contract_is_documented(self) -> None:
        from omh.skills.dag_ulw_skill import run_loop_reference

        reference = run_loop_reference()
        for phrase in ("outcome=parked", "handle", "wake_at", "24 hours", "three parks", "park_limit_reached"):
            self.assertIn(phrase, reference)

    def test_short_park_does_not_rebind_the_previous_child(self) -> None:
        with homes() as home:
            slots_table(home)
            moment = time.time()
            with patch.object(dag_tool.time, "time", return_value=moment):
                call(action="define", run="feat", nodes=[node("a")])
                child_started(home, "feat", "a", now=moment)
                child_ended(home, "a", now=moment)
                call(action="settle", run="feat", node="a", outcome="parked",
                     handle="proc:short", wake_at=moment + 1)
            with patch.object(dag_tool.time, "time", return_value=moment + 1):
                ready = call(action="ready", run="feat")
            self.assertEqual(states(ready)["a"], "handed_out", ready)

    def test_cancel_turns_parked_cancelled(self) -> None:
        for elapsed in (0, 61):
            with self.subTest(elapsed=elapsed), homes() as home:
                slots_table(home)
                moment = time.time()
                with patch.object(dag_tool.time, "time", return_value=moment):
                    call(action="define", run="feat", nodes=[node("a")])
                    call(action="settle", run="feat", node="a", outcome="parked",
                         handle="proc:123", wake_at=moment + 60)
                with patch.object(dag_tool.time, "time", return_value=moment + elapsed):
                    cancelled = call(action="cancel", run="feat")
                    ready = call(action="ready", run="feat")
                self.assertEqual(cancelled["state"], "cancelled")
                self.assertEqual(states(cancelled)["a"], "cancelled")
                self.assertFalse(ready["calls"])
                self.assertEqual(record_of(home)["nodes"][0]["attempts"][-1]["outcome"], "parked")

    def test_legacy_record_without_parked_derives(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "Feature", "", [node("a"), node("b", depends_on=("a",))], 100)
        for outcome, expected in (("", "handed_out"), ("accepted", "accepted"), ("failed", "failed"),
                                  ("blocked", "blocked"), ("retry", "ready")):
            with self.subTest(outcome=outcome):
                # Pre-park attempts have neither wait metadata nor resume metadata.
                record["nodes"][0]["attempts"] = [{"n": 1, "handed_out_at": 100, "outcome": outcome,
                                                  "settled_at": 101 if outcome else None}]
                derived = dag_run.derive(record, [], 200)
                self.assertEqual(derived["a"], {"child": None, "attempts": 1, "waits_on": [],
                                                "held_by": [], "state": expected,
                                                "stage": dag_run.lifecycle_stage(expected)})
                dependent = {"accepted": "ready", "failed": "held", "blocked": "held"}.get(outcome, "waiting")
                self.assertEqual(derived["b"]["state"], dependent)
                self.assertEqual(dag_run.cycles_left(record, "a"), dag_run.MAX_REPAIR_CYCLES)

    def test_parked_needs_handle_and_deadline(self) -> None:
        moment = 1_800_000_000.0
        invalid = [
            ({"wake_at": moment + 60}, "invalid_handle"),
            ({"handle": "", "wake_at": moment + 60}, "invalid_handle"),
            ({"handle": "x" * 121, "wake_at": moment + 60}, "invalid_handle"),
            ({"handle": "proc:\n123", "wake_at": moment + 60}, "invalid_handle"),
            ({"handle": 123, "wake_at": moment + 60}, "invalid_handle"),
            ({"handle": "proc:123"}, "invalid_wake_at"),
        ]
        invalid.extend(({"handle": "proc:123", "wake_at": deadline}, "invalid_wake_at")
                       for deadline in (None, True, float("nan"), float("inf"), moment, moment - 1,
                                        moment + 86401, "nonsense", "2027-01-15T08:01:00",
                                        "2027-01-15T09:01:00+01:00"))
        with homes() as home, patch.object(dag_tool.time, "time", return_value=moment):
            slots_table(home)
            call(action="define", run="feat", nodes=[node("a")])
            original = record_of(home)
            for args, reason in invalid:
                with self.subTest(args=args):
                    refused = call(action="settle", run="feat", node="a", outcome="parked", **args)
                    self.assertEqual(refused.get("reason"), reason, refused)
                    self.assertEqual(record_of(home), original)
            for index, deadline in enumerate((moment + 86400, "2027-01-15T08:01:00Z",
                                              "2027-01-15T08:01:00+00:00")):
                run = f"valid-{index}"
                call(action="define", run=run, nodes=[node("a")])
                result = call(action="settle", run=run, node="a", outcome="parked",
                              handle="x" * 120, wake_at=deadline)
                self.assertEqual(result["status"], "ok", result)
                self.assertIsInstance(result["nodes"][0]["wake_at"], (int, float))
        properties = dag_tool.OMH_DAG_SCHEMA["parameters"]["properties"]
        self.assertIn("parked", properties["outcome"]["enum"])
        self.assertEqual(properties["handle"]["maxLength"], 120)
        self.assertEqual(set(properties["wake_at"]["type"]), {"string", "number"})

    def test_park_limit_requires_settle(self) -> None:
        for outcome in ("accepted", "failed", "blocked"):
            with self.subTest(outcome=outcome), homes() as home:
                slots_table(home)
                moment = time.time()
                with patch.object(dag_tool.time, "time", return_value=moment):
                    call(action="define", run="feat", nodes=[node("a")])
                for count in range(3):
                    now = moment + count * 60
                    with patch.object(dag_tool.time, "time", return_value=now):
                        result = call(action="settle", run="feat", node="a", outcome="parked",
                                      handle=f"proc:{count}", wake_at=now + 60)
                    self.assertEqual(result["status"], "ok", result)
                    with patch.object(dag_tool.time, "time", return_value=now + 60):
                        self.assertIn("a", calls_by_node(call(action="ready", run="feat")))
                stored = record_of(home)
                with patch.object(dag_tool.time, "time", return_value=moment + 180):
                    refused = call(action="settle", run="feat", node="a", outcome="parked",
                                   handle="proc:fourth", wake_at=moment + 240)
                    self.assertEqual(refused.get("reason"), "park_limit_reached", refused)
                    self.assertEqual(record_of(home), stored)
                    handoff(home, "feat", "a")
                    settled = call(action="settle", run="feat", node="a", outcome=outcome)
                self.assertEqual(settled["status"], "ok", settled)
                self.assertEqual(states(settled)["a"], outcome)
                self.assertEqual(dag_run.cycles_left(record_of(home), "a"), dag_run.MAX_REPAIR_CYCLES)

    def test_parked_reoffered_after_wake_at(self) -> None:
        with homes() as home:
            slots_table(home)
            moment = time.time()
            with patch.object(dag_tool.time, "time", return_value=moment):
                call(action="define", run="feat", nodes=[node("a"), node("b", depends_on=("a",))])
                child_started(home, "feat", "a", now=moment)
                child_ended(home, "a", now=moment)
                parked = call(action="settle", run="feat", node="a", outcome="parked",
                              handle="ci:run-987", wake_at=moment + 60)
            self.assertEqual(parked["status"], "ok", parked)
            for offset in (0, 59):
                with patch.object(dag_tool.time, "time", return_value=moment + offset):
                    self.assertFalse(call(action="ready", run="feat")["calls"])
            with patch.object(dag_tool.time, "time", return_value=moment + 60):
                ready = call(action="ready", run="feat")
                repeat = call(action="ready", run="feat")
            self.assertIn("a", calls_by_node(ready), ready)
            self.assertIn("ci:run-987", calls_by_node(ready)["a"]["context"])
            self.assertEqual(states(ready), {"a": "handed_out", "b": "waiting"})
            self.assertFalse(repeat["calls"])
            attempts = record_of(home)["nodes"][0]["attempts"]
            self.assertEqual(len(attempts), 2)
            self.assertEqual(attempts[0]["outcome"], "parked")
            self.assertEqual(attempts[1]["n"], 2)
            self.assertEqual(attempts[1]["outcome"], "")

    def test_parked_does_not_spend_repair_cycle(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("a"), node("b", depends_on=("a",))])
            deadline = time.time() + 60
            parked = call(action="settle", run="feat", node="a", outcome="parked",
                          handle="proc:123", wake_at=deadline)
            self.assertEqual(parked["status"], "ok", parked)
            stored = record_of(home)
            self.assertEqual(dag_run.cycles_left(stored, "a"), dag_run.MAX_REPAIR_CYCLES)
            self.assertEqual(parked["state"], "running")
            self.assertEqual(states(parked), {"a": "parked", "b": "waiting"})
            self.assertEqual(parked["counts"]["failed"], 0)
            self.assertEqual(parked["counts"]["parked"], 1)
            self.assertIn("1 parked", parked["status_line"])
            row = next(row for row in parked["nodes"] if row["id"] == "a")
            self.assertEqual((row["handle"], row["wake_at"]), ("proc:123", deadline))
            self.assertEqual(stored["nodes"][0]["attempts"][-1]["handle"], "proc:123")
            self.assertFalse(parked["calls"])
            refused = call(action="repair", run="feat", node="a", nodes=[node("fix")])
            self.assertEqual(refused["reason"], "not_failed")
            self.assertEqual(record_of(home), stored)

    def test_provider_retry_after_wake_keeps_the_resume_handle(self) -> None:
        with homes() as home:
            slots_table(home)
            moment = time.time()
            with patch.object(dag_tool.time, "time", return_value=moment):
                call(action="define", run="feat", nodes=[node("a")])
                call(action="settle", run="feat", node="a", outcome="parked",
                     handle="ci:123", wake_at=moment + 60)
            with patch.object(dag_tool.time, "time", return_value=moment + 60):
                wake = call(action="ready", run="feat")
                retry = call(action="settle", run="feat", node="a", outcome="failed", provider_error=True)
            wake_context = calls_by_node(wake)["a"]["context"]
            retry_context = calls_by_node(retry)["a"]["context"]
            self.assertIn("ci:123", wake_context)
            self.assertEqual(retry["settled"], {"node": "a", "outcome": "retry"})
            self.assertEqual([row["route"]["action"] for row in retry["calls"]], ["fallback"])
            self.assertIn("ci:123", retry_context)
            # One resume instruction carrying the one handle; the goal is not restated as a second work order.
            self.assertEqual(retry_context.count("Resume the still-running wait"), 1)
            self.assertEqual(retry_context.count("ci:123"), 1)
            self.assertEqual(retry_context.count(PROMPT), 1)
            attempts = record_of(home)["nodes"][0]["attempts"]
            self.assertEqual([attempt.get("resume_handle") for attempt in attempts], [None, "ci:123", "ci:123"])
            self.assertEqual(attempts[-1]["fallback"], True)

    def test_a_resume_handle_dies_with_the_attempt_that_held_it(self) -> None:
        # Two parks in a row keep the latest identity, not the first one.
        chained = {"attempts": [
            {"n": 1, "outcome": "parked", "handle": "ci:one"},
            {"n": 2, "outcome": "retry", "resume_handle": "ci:one"},
            {"n": 3, "outcome": "parked", "handle": "ci:two"},
            {"n": 4, "outcome": "retry", "resume_handle": "ci:two"},
        ]}
        self.assertEqual(dag_run.hand_out(chained, "ready", 100).get("resume_handle"), "ci:two")
        # Once the resumed attempt settles, later work on the node starts fresh.
        settled = {"attempts": [
            {"n": 1, "outcome": "parked", "handle": "ci:one"},
            {"n": 2, "outcome": "retry", "resume_handle": "ci:one"},
            {"n": 3, "outcome": "failed", "provider_error": False},
        ]}
        self.assertNotIn("resume_handle", dag_run.hand_out(settled, "ready", 200))
        # A provider retry that never resumed a wait carries no identity either.
        plain = {"attempts": [{"n": 1, "outcome": "retry", "provider_error": True}]}
        self.assertNotIn("resume_handle", dag_run.hand_out(plain, "ready", 300))


class ComposedDagLifecycleTests(unittest.TestCase):
    """Composition boundary: prepared worker guidance, not evidence comparison or live compliance."""

    def test_oneshot_refusal_preserves_the_parked_baseline_graph(self) -> None:
        with homes() as home, patch.object(dag_tool, "_single_query_session", return_value=False):
            slots_table(home)
            moment = time.time()
            definitions = [node("baseline", role="baseline"), node("api", depends_on=("baseline",)),
                           node("verify", role="verify", depends_on=("api",))]
            with patch.object(dag_tool.time, "time", return_value=moment):
                defined = call(action="define", run="feat", nodes=definitions)
                self.assertEqual(defined["status"], "ok", defined)
                parked = call(action="settle", run="feat", node="baseline", outcome="parked",
                              handle="ci:baseline-oneshot", wake_at=moment + 60)
                self.assertEqual(states(parked)["baseline"], "parked")
                path = dag_run.record_path(home.omh, PARENT, "feat")
                before = path.read_bytes()
                (home.hermes / "config.yaml").write_text("delegation:\n  oneshot_max_children: 1\n", encoding="utf-8")
                with patch.object(dag_tool, "_single_query_session", return_value=True):
                    refused = call(action="define", run="feat", nodes=definitions)
                self.assertEqual((refused["status"], refused["reason"]), ("refused", "oneshot_budget_exceeded"))
                self.assertEqual(path.read_bytes(), before)
                cancelled = call(action="cancel", run="feat")
                self.assertEqual(states(cancelled), {"baseline": "cancelled", "api": "cancelled", "verify": "cancelled"})
                self.assertFalse(call(action="ready", run="feat")["calls"])

    def test_marked_baseline_park_wake_producer_verifier_and_cancel(self) -> None:
        with homes() as home:
            slots_table(home)
            moment = time.time()
            definitions = [node("baseline", role="baseline", label="Capture baseline", scope=("baseline.txt",)),
                           node("api", depends_on=("baseline",), scope=("api.py",)),
                           node("verify", role="verify", label="Verify full suite", depends_on=("api",),
                                prompt=PROMPT + "\nRun the full suite.")]
            with patch.object(dag_tool.time, "time", return_value=moment):
                defined = call(action="define", run="feat", nodes=definitions,
                               goal="Deliver the change with comparable baseline evidence and full-suite green.")
                self.assertEqual(defined["status"], "ok", defined)
                self.assertEqual(set(calls_by_node(defined)), {"baseline"})
                self.assertNotIn("verify_without_baseline:verify", defined["lint"])
                child_started(home, "feat", "baseline", now=moment)
                child_ended(home, "baseline", now=moment)
                parked = call(action="settle", run="feat", node="baseline", outcome="parked",
                              handle="ci:baseline-123", wake_at=moment + 60)
                self.assertEqual(states(parked), {"baseline": "parked", "api": "waiting", "verify": "waiting"})
                self.assertFalse(parked["calls"])
            with patch.object(dag_tool.time, "time", return_value=moment + 59):
                self.assertFalse(call(action="ready", run="feat")["calls"])
            with patch.object(dag_tool.time, "time", return_value=moment + 60):
                wake = call(action="ready", run="feat")
                self.assertEqual(set(calls_by_node(wake)), {"baseline"})
                context = calls_by_node(wake)["baseline"]["context"]
                self.assertEqual(context.count("Resume the still-running wait: ci:baseline-123"), 1)
                self.assertEqual(context.count(PROMPT), 1)
                self.assertFalse(call(action="ready", run="feat")["calls"])
                record = record_of(home)
                self.assertEqual(dag_run.cycles_left(record, "baseline"), dag_run.MAX_REPAIR_CYCLES)
                baseline_path = handoff(home, "feat", "baseline", "Pinned base; comparable command/env; test id/signature.").resolve()
                accepted = call(action="settle", run="feat", node="baseline", outcome="accepted")
                self.assertEqual(set(calls_by_node(accepted)), {"api"})
                self.assertIn(str(baseline_path), calls_by_node(accepted)["api"]["context"])
                self.assertNotIn("Baseline:", calls_by_node(accepted)["api"]["context"])
                handoff(home, "feat", "api")
                produced = call(action="settle", run="feat", node="api", outcome="accepted")
                self.assertEqual(set(calls_by_node(produced)), {"verify"})
                verify_context = calls_by_node(produced)["verify"]["context"]
                lines = [line for line in verify_context.splitlines() if line.startswith("Baseline:")]
                self.assertEqual(len(lines), 1)
                line = lines[0]
                self.assertIn(str(baseline_path), line)
                for guard in ("same test id and assertion/error signature", "comparable command and environment",
                              "pinned base and candidate revisions", "same-id failure that changed", "missing evidence",
                              "skipped or reduced coverage", "collection/execution/exit errors",
                              "security or mandatory gates", "never exempt: fail them",
                              "does not make an unmet full-suite-green goal done"):
                    self.assertIn(guard, line)
                cancelled = call(action="cancel", run="feat")
                self.assertEqual(states(cancelled)["verify"], "cancelled")
                self.assertFalse(call(action="ready", run="feat")["calls"])
                refused = call(action="settle", run="feat", node="verify", outcome="accepted")
                self.assertEqual(refused["reason"], "run_cancelled")
                self.assertEqual(states(cancelled)["baseline"], "accepted")


class RepairDataFlowTests(unittest.TestCase):
    def test_a_dependent_reads_the_repair_groups_handoff_not_the_failed_nodes(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("a", scope=("a.py",)), node("b", depends_on=("a",)),
                                                     node("verify", role="verify", depends_on=("b",), label="Verify")])
            call(action="settle", run="feat", node="a", outcome="blocked", reason="no key")
            call(action="repair", run="feat", node="a", nodes=[node("a-fix", scope=("a.py",))])
            handoff(home, "feat", "a-fix")
            result = call(action="settle", run="feat", node="a-fix", outcome="accepted")
            context = calls_by_node(result)["b"]["context"]
        read_first = next(line for line in context.splitlines() if line.startswith("Read first:"))
        paths = read_first.removeprefix("Read first: ").split(". A missing file")[0].split(", ")
        self.assertEqual([Path(path).name for path in paths], ["a-fix.md"])

    def test_a_repair_may_write_what_the_failed_nodes_dependents_write(self) -> None:
        # b waits for a, and a waits for its repair group: the order is already there, so the scope is not refused.
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("a", scope=("x.py",)),
                                                     node("b", depends_on=("a",), scope=("x.py",))])
            call(action="settle", run="feat", node="a", outcome="failed")
            repaired = call(action="repair", run="feat", node="a", nodes=[node("a-fix", scope=("x.py",))])
        self.assertEqual(repaired["status"], "ok", repaired)
        self.assertEqual([c["nodes"] for c in repaired["calls"]], [["a-fix"]])


class ReVerificationTests(unittest.TestCase):
    """A failed verification is verified again: its repair never stands in for it."""

    def test_verifier_receives_whole_goal_acceptance_instructions_after_reload(self) -> None:
        goal = "Keep the source engine and craft quality, not only a working package."
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", goal=goal, nodes=[node("api", scope=("a.py",)),
                 node("verify", role="verify", depends_on=("api",), label="Verify the feature")])
            handoff(home, "feat", "api", "Package tests pass; output comparison not run.")
            result = call(action="settle", run="feat", node="api", outcome="accepted")
            context = calls_by_node(result)["verify"]["context"]
        self.assertIn(f"Run goal (saved):\n{goal}\n", context)
        self.assertIn("Check the complete run goal, not only this node's local VERIFY.", context)
        self.assertIn("Name each unmet or unobserved goal criterion; producer claims are not verification evidence.",
                      context)

    def _failed_verify(self, home) -> None:
        slots_table(home)
        call(action="define", run="feat", nodes=[node("api", scope=("a.py",)),
                                                 node("verify", role="verify", depends_on=("api",), label="Verify the feature")])
        handoff(home, "feat", "api")
        call(action="settle", run="feat", node="api", outcome="accepted")
        call(action="settle", run="feat", node="verify", outcome="failed", reason="2 tests red")

    def test_a_repaired_verification_runs_again_before_the_run_is_done(self) -> None:
        with homes() as home:
            self._failed_verify(home)
            repaired = call(action="repair", run="feat", node="verify", nodes=[node("fix", scope=("a.py",))])
            handoff(home, "feat", "fix")
            fixed = call(action="settle", run="feat", node="fix", outcome="accepted")
            rerun = calls_by_node(fixed).get("verify")
            handoff(home, "feat", "verify")
            done = call(action="settle", run="feat", node="verify", outcome="accepted")
            stored = record_of(home)
        self.assertNotIn("verification_misses:fix", repaired["lint"])
        self.assertEqual(fixed["state"], "running")
        self.assertIsNotNone(rerun, fixed)
        self.assertTrue(rerun["goal"].endswith(" [dag:feat/verify]"))
        self.assertEqual(states(fixed)["verify"], "handed_out")
        self.assertEqual(done["state"], "done")
        self.assertEqual(states(done)["verify"], "accepted")
        verify = next(item for item in stored["nodes"] if item["id"] == "verify")
        self.assertEqual([attempt["outcome"] for attempt in verify["attempts"]], ["failed", "accepted"])

    def test_a_failed_reverification_takes_the_second_cycle_then_the_run_stops(self) -> None:
        with homes() as home:
            self._failed_verify(home)
            call(action="repair", run="feat", node="verify", nodes=[node("fix", scope=("a.py",))])
            handoff(home, "feat", "fix")
            call(action="settle", run="feat", node="fix", outcome="accepted")
            again = call(action="settle", run="feat", node="verify", outcome="failed", reason="1 test red")
            call(action="repair", run="feat", node="verify", nodes=[node("fix2", scope=("a.py",))])
            handoff(home, "feat", "fix2")
            call(action="settle", run="feat", node="fix2", outcome="accepted")
            last = call(action="settle", run="feat", node="verify", outcome="failed", reason="still red")
            refused = call(action="repair", run="feat", node="verify", nodes=[node("fix3")])
        self.assertEqual(again["state"], "needs_repair")
        self.assertEqual(last["state"], "stopped")
        self.assertEqual(last["open"], ["verify"])
        self.assertEqual(refused["reason"], "repair_limit_reached")

    def test_a_repaired_producer_still_stands_in_for_its_node(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api", scope=("a.py",)),
                                                     node("verify", role="verify", depends_on=("api",), label="Verify")])
            call(action="settle", run="feat", node="api", outcome="failed")
            call(action="repair", run="feat", node="api", nodes=[node("api-fix", scope=("a.py",))])
            handoff(home, "feat", "api-fix")
            result = call(action="settle", run="feat", node="api-fix", outcome="accepted")
        self.assertEqual(states(result)["api"], "repaired")
        self.assertEqual(list(calls_by_node(result)), ["verify"])

    def test_repair_and_extend_return_the_lint(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api", scope=("a.py",)),
                                                     node("verify", role="verify", depends_on=("api",), label="Verify")])
            call(action="settle", run="feat", node="api", outcome="failed")
            markerless = call(action="repair", run="feat", node="api", nodes=[node("api-fix", prompt="just fix it")])
            repaired = call(action="repair", run="feat", node="api", nodes=[node("api-fix", scope=("a.py",),
                                                                               prompt="TASK: just fix it")])
        self.assertEqual((markerless["status"], markerless["reason"]), ("refused", "prompt_markers_missing"))
        self.assertIn("missing_markers:api-fix:DELIVERABLE,SCOPE,VERIFY,STOP_WHEN", repaired["lint"])
        self.assertIn("topology", repaired)

    def test_repair_and_extend_past_four_nodes_do_not_raise_no_judgement_node(self) -> None:
        """Mutation: compute `no_judgement_node` on every lint, so a round over settled nodes raises it."""
        three = [node("api", scope=("a.py",)), node("ui", category="unspecified-low", scope=("u.py",)),
                 node("verify", role="verify", depends_on=("api", "ui"), label="Verify")]
        with homes() as home:
            slots_table(home)
            defined = call(action="define", run="feat", nodes=three)
            call(action="settle", run="feat", node="api", outcome="failed")
            repaired = call(action="repair", run="feat", node="api", nodes=[node("api-fix", scope=("a.py",))])
            repaired_record = record_of(home)
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=three)
            for node_id in ("api", "ui", "verify"):
                handoff(home, "feat", node_id)
                call(action="settle", run="feat", node=node_id, outcome="accepted")
            extended = call(action="extend", run="feat", nodes=[
                node("craft", depends_on=("verify",), scope=("craft.py",)),
                node("verify-output", role="verify", depends_on=("craft",), label="Verify output")])
            extended_record = record_of(home)
        self.assertNotIn("no_judgement_node", defined["lint"])
        for name, result, record, size in (("repair", repaired, repaired_record, 4),
                                           ("extend", extended, extended_record, 5)):
            with self.subTest(round=name):
                self.assertEqual(result["status"], "ok", result)
                self.assertEqual(len(record["nodes"]), size)
                self.assertNotIn("no_judgement_node", result["lint"])
                self.assertNotIn("no_judgement_node", record["lint"])


class BlockedNodeTests(unittest.TestCase):
    def test_a_blocked_node_is_never_counted_done_and_holds_everything_below_it(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("a", scope=("a.py",)), node("b", depends_on=("a",)),
                                                     node("c", depends_on=("b",)), node("side")])
            handoff(home, "feat", "side")
            call(action="settle", run="feat", node="side", outcome="accepted")
            blocked = call(action="settle", run="feat", node="a", outcome="blocked", reason="no key")
        rows = {row["id"]: row for row in blocked["nodes"]}
        self.assertEqual(blocked["counts"]["done"], 1)
        self.assertEqual(blocked["counts"]["failed"], 1)
        self.assertEqual(blocked["state"], "needs_repair")
        self.assertEqual((rows["b"]["state"], rows["b"]["held_by"]), ("held", ["a"]))
        # Held through b: the failed node is an ancestor, not a parent.
        self.assertEqual((rows["c"]["state"], rows["c"]["held_by"]), ("held", ["a"]))
        self.assertFalse(blocked["calls"])


class AttemptBindingTests(unittest.TestCase):
    def test_a_retry_does_not_take_the_child_of_the_attempt_before_it(self) -> None:
        with homes() as home:
            slots_table(home)
            moment = time.time()
            with patch.object(dag_tool.time, "time", return_value=moment):
                call(action="define", run="feat", nodes=[node("a", scope=("a.py",))])
            child_started(home, "feat", "a", now=moment + 1)
            child_ended(home, "a", now=moment + 50)
            with patch.object(dag_tool.time, "time", return_value=moment + 60):
                retried = call(action="settle", run="feat", node="a", outcome="failed", provider_error=True)
        # The first attempt's child started before the retry was handed out: the retry has no child yet.
        self.assertEqual(states(retried)["a"], "handed_out")
        self.assertEqual(retried["calls"][0]["route"]["action"], "fallback")


class AttemptReportTests(unittest.TestCase):
    """Each attempt reports in a file of its own, and only that file settles it."""

    def test_a_rerun_check_is_not_accepted_on_the_report_of_the_attempt_before(self) -> None:
        """Mutation: name every attempt's report `<node>.md`."""
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api", scope=("a.py",)),
                                                     node("check", role="verify", depends_on=("api",))])
            first = dag_run.handoff_path(home.omh, PARENT, "feat", "api")
            first.parent.mkdir(parents=True, exist_ok=True)
            first.write_text("built", encoding="utf-8")
            call(action="settle", run="feat", node="api", outcome="accepted")
            old = first.with_name("check.md")
            old.write_text("2 tests red", encoding="utf-8")
            call(action="settle", run="feat", node="check", outcome="failed", reason="2 tests red")
            call(action="repair", run="feat", node="check", nodes=[node("fix", scope=("a.py",))])
            first.with_name("fix.md").write_text("fixed", encoding="utf-8")
            again = call(action="settle", run="feat", node="fix", outcome="accepted")
            refused = call(action="settle", run="feat", node="check", outcome="accepted")
            self.assertEqual((refused["status"], refused.get("reason")), ("refused", "handoff_missing"), refused)
            self.assertIn("check.2.md", refused["say"])
            self.assertIn("check.2.md: what you did", calls_by_node(again)["check"]["context"])
            # An OMH up to 7.0.0 reads this run too, and only `check.md`: it finds no report of the newest attempt.
            self.assertEqual((old.exists(), old.with_name("check.1.md").read_text(encoding="utf-8")), (False, "2 tests red"))
            self.assertNotIn("contract", record_of(home)["nodes"][1])
            old.with_name("check.2.md").write_text("all green", encoding="utf-8")
            done = call(action="settle", run="feat", node="check", outcome="accepted")
        self.assertEqual(done["state"], "done", done)

    def test_the_run_page_and_the_tui_show_the_newest_attempts_report(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api")])
            handoff(home, "feat", "api", "first words")
            call(action="settle", run="feat", node="api", outcome="failed", provider_error=True)
            handoff(home, "feat", "api", "second words")
            page = desktop_runs.run_detail(home.omh, home.hermes, ledger_key(PARENT), "feat")
            pane = read_step_evidence(home.omh, PARENT, "d:feat:api")
        self.assertEqual(page["nodes"][0]["handoff"]["text"], "second words")
        self.assertEqual(pane.handoff, "second words")

    def test_a_damaged_report_number_reads_as_the_first_ones_file(self) -> None:
        for number in (None, False, True, 0, -2, 2.0, "2", [2]):
            with self.subTest(number=number):
                self.assertEqual(dag_run.report_name({"id": "api", "attempts": [{"report": number}]}), "api.md")
        for attempts in (None, [], ["x"], {"report": 2}):
            with self.subTest(attempts=attempts):
                self.assertEqual(dag_run.report_name({"id": "api", "attempts": attempts}), "api.md")

    def test_a_stored_attempt_without_a_report_number_keeps_the_first_ones_file(self) -> None:
        """A run of the release before: its second attempt is out, and its child was told `<node>.md`."""
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api")])
            call(action="settle", run="feat", node="api", outcome="failed", provider_error=True)
            path = dag_run.record_path(home.omh, PARENT, "feat")
            record = record_of(home)
            for attempt in record["nodes"][0]["attempts"]:
                attempt.pop("report", None)
            path.write_text(json.dumps(record), encoding="utf-8")
            report = dag_run.handoff_path(home.omh, PARENT, "feat", "api")
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text("done", encoding="utf-8")
            accepted = call(action="settle", run="feat", node="api", outcome="accepted")
        self.assertEqual(len(record["nodes"][0]["attempts"]), 2)
        self.assertEqual(accepted["state"], "done", accepted)


class LiveChildTests(unittest.TestCase):
    """A node whose helper still runs is not settled; one asked to stop can be given up, never accepted."""

    def _out(self, home, *children: str) -> None:
        slots_table(home)
        call(action="define", run="feat", nodes=[node("api", scope=("a.py",)),
                                                 node("ui", scope=("a.py",), depends_on=("api",))])
        for name in children:
            start(home, f"child-{name}", f"sa-{name}", "Node api [dag:feat/api]", now=time.time())

    def _settle(self, outcome: str, **arguments: object) -> dict:
        return call(action="settle", run="feat", node="api", outcome=outcome, **arguments)

    def test_no_outcome_settles_a_node_while_its_child_runs(self) -> None:
        for outcome, more in (("accepted", {}), ("failed", {}), ("failed", {"provider_error": True}), ("blocked", {}),
                              ("escalated", {"reason": "which store?"}),
                              ("parked", {"handle": "ci:1", "wake_at": time.time() + 900})):
            with self.subTest(outcome=outcome, **more), homes() as home:
                self._out(home, "a")
                handoff(home, "feat", "api", "half of it")
                before = record_of(home)
                refused = self._settle(outcome, **more)
                self.assertEqual((refused["status"], refused.get("reason")), ("refused", "child_running"), refused)
                self.assertIn("delegate_task(action='stop', subagent_id='sa-a')", refused["say"])
                self.assertEqual(record_of(home), before)

    def test_an_earlier_child_that_still_runs_keeps_the_node_running(self) -> None:
        """Mutation: let the newest child speak for the attempt."""
        with homes() as home:
            self._out(home, "a", "b")
            stop(home, "child-b", now=time.time())
            handoff(home, "feat", "api")
            status = call(action="status", run="feat")
            refused = self._settle("accepted")
            stop(home, "child-a", now=time.time())
            accepted = self._settle("accepted")
        self.assertEqual(states(status)["api"], "running")
        self.assertEqual((refused["status"], refused.get("reason")), ("refused", "child_running"), refused)
        self.assertIn("sa-a", refused["say"])
        self.assertEqual(accepted["status"], "ok", accepted)

    def test_every_helper_that_runs_is_asked_to_stop_before_the_node_is_given_up(self) -> None:
        """Mutation: take the ask of the newest helper for all of them: the repair goes out beside the first."""
        with homes() as home:
            self._out(home, "a", "b")
            said = []
            for subagent in ("sa-b", "sa-a"):
                refused = self._settle("failed")
                self.assertEqual((refused["status"], refused.get("reason")), ("refused", "child_running"), refused)
                said.append(f"subagent_id='{subagent}'" in refused["say"])
                ask_stop(home, subagent, STOPPING)
            given_up = self._settle("failed")
        self.assertEqual(said, [True, True])
        self.assertEqual(given_up["status"], "ok", given_up)

    def test_a_provider_error_after_an_escalation_gets_its_retry(self) -> None:
        with homes() as home:
            self._out(home, "a")
            settled = []
            for number, (outcome, more) in enumerate((("failed", {"provider_error": True}),
                                                      ("escalated", {"reason": "which store?"}),
                                                      ("failed", {"provider_error": True}))):
                if number:
                    start(home, f"child-{number}", f"sa-{number}", "Node api [dag:feat/api]", now=time.time())
                stop(home, f"child-{number or 'a'}", "error", now=time.time())
                settled.append(self._settle(outcome, **more)["settled"]["outcome"])
        self.assertEqual(settled, ["retry", "escalated", "retry"])

    def test_a_helper_asked_to_stop_can_be_given_up_and_the_run_goes_on(self) -> None:
        for more in ({"provider_error": True}, {}):
            with self.subTest(**more), homes() as home:
                self._out(home, "a")
                handoff(home, "feat", "api", "half of it")
                ask_stop(home, "sa-a", STOPPING)
                refused = self._settle("accepted")
                self.assertEqual((refused["status"], refused.get("reason")), ("refused", "child_running"), refused)
                on = self._settle("failed", **more)
                self.assertEqual(on["status"], "ok", on)
                if not more:
                    on = call(action="repair", run="feat", node="api", nodes=[node("fix", scope=("a.py",))])
                self.assertEqual([row["nodes"] for row in on["calls"]], [["api"] if more else ["fix"]])

    def test_a_helper_hermes_no_longer_runs_is_over_and_its_node_settles(self) -> None:
        with homes() as home:
            self._out(home, "a")
            handoff(home, "feat", "api")
            ask_stop(home, "sa-a", NOT_LIVE)
            accepted = self._settle("accepted")
        self.assertEqual(accepted["status"], "ok", accepted)

    def test_an_end_hermes_reported_outranks_the_answer_that_the_helper_is_not_running(self) -> None:
        """Mutation: keep `not_running` over the helper's own error. The node is accepted on half a report."""
        later = "20261020_160000_later"
        for rotated in ("", "the parent", "the helper"):
            for asked_first in (True, False):
                with self.subTest(rotated=rotated, asked_first=asked_first), homes() as home:
                    self._out(home, "a")
                    handoff(home, "feat", "api", "half of it")
                    moment, child, parent = time.time(), "child-a", PARENT
                    home.session(PARENT, "claude-opus-5-5")
                    home.session("child-a", "glm-5.3-flash", parent=PARENT)
                    if rotated == "the parent":
                        parent = later
                        home.rotate(PARENT, later, at=moment)
                    elif rotated:
                        child = "child-a-2"
                        home.rotate("child-a", child, at=moment)
                    reports = [lambda: ask_stop(home, "sa-a", NOT_LIVE, session=parent),
                               lambda: stop(home, child, "error", parent=parent, now=time.time())]
                    for report in reports if asked_first else reversed(reports):
                        report()
                    refused = json.loads(dag_tool.omh_dag_handler(
                        {"action": "settle", "run": "feat", "node": "api", "outcome": "accepted"}, session_id=parent))
                    self.assertEqual((refused["status"], refused.get("reason")),
                                     ("refused", "child_reported_failure"), refused)

    def test_what_a_given_up_helper_writes_later_is_not_the_new_attempts_report(self) -> None:
        with homes() as home:
            self._out(home, "a")
            old = handoff(home, "feat", "api", "half of it")
            ask_stop(home, "sa-a", STOPPING)
            self._settle("failed", provider_error=True)
            start(home, "child-b", "sa-b", "Node api [dag:feat/api]", now=time.time())
            stop(home, "child-b", now=time.time())
            old.write_text("late words", encoding="utf-8")
            refused = self._settle("accepted")
            new = handoff(home, "feat", "api", "done")
            accepted = self._settle("accepted")
        self.assertEqual((old.name, new.name), ("api.md", "api.2.md"))
        self.assertEqual((refused["status"], refused.get("reason")), ("refused", "handoff_missing"), refused)
        self.assertEqual(accepted["status"], "ok", accepted)

    def test_a_helper_started_again_runs_whatever_its_earlier_run_said(self) -> None:
        """Mutation: clear the stop and keep the exit of a synchronous call: the node reads returned."""
        with homes() as home:
            self._out(home, "a")
            observe_delegate_call(
                {"tool_name": "delegate_task", "session_id": PARENT, "tool_call_id": "sync-1", "turn_id": "turn-3",
                 "result": json.dumps({"results": [{"task_index": 0, "status": "error", "exit_reason": "error"}]}),
                 **home.hooks()}, now=time.time())
            stop(home, "child-a", "error", now=time.time())
            self.assertEqual(states(call(action="status", run="feat"))["api"], "returned")
            self.assertIn("exit", read_ledger(home.omh, PARENT)["children"][0])
            start(home, "child-a", "sa-a", "Node api [dag:feat/api]", now=time.time())
            self.assertEqual(states(call(action="status", run="feat"))["api"], "running")
            handoff(home, "feat", "api", "half of it")
            self.assertEqual(self._settle("accepted")["reason"], "child_running")


class ContinuedHelperTests(unittest.TestCase):
    """A helper the parent continues belongs to the call that continues it: that result says how it ended."""

    def _run(self, home, mode: str, number: int, reason: str) -> None:
        """One call that runs the helper, as Hermes fires its hooks: the start, the dispatch, the stop, the result."""
        turn, moment = f"turn-{number}", time.time()
        result = json.dumps({"results": [{"task_index": 0, "status": "completed", "exit_reason": reason,
                                          "truncated": reason == "max_iterations", "subagent_id": "sa-a"}]})
        start(home, "child-a", "sa-a", "Node api [dag:feat/api]", turn=turn, now=moment)
        if mode == "background":
            home.execute("INSERT INTO async_delegations (delegation_id, parent_session_id, state, result_json) "
                         "VALUES (?, ?, 'completed', ?)", (f"deleg-{number}", PARENT, result))
            dispatched(home, ["sa-a"], delegation_id=f"deleg-{number}", turn=turn, now=moment)
        stop(home, "child-a", now=moment)
        if mode == "sync":
            observe_delegate_call({"tool_name": "delegate_task", "session_id": PARENT, "tool_call_id": f"call-{number}",
                                   "turn_id": turn, "result": result, **home.hooks()}, now=moment)

    def test_a_continued_helper_is_judged_by_how_its_last_run_ended(self) -> None:
        """Mutation: keep the first call on the helper: the second result is not bound to it."""
        spent, done = "max_iterations", "completed"
        for mode in ("sync", "background"):
            for first, second in ((spent, spent), (done, spent), (spent, done)):
                with self.subTest(mode=mode, first=first, second=second), homes() as home:
                    slots_table(home)
                    home.execute("ALTER TABLE async_delegations ADD COLUMN result_json TEXT")
                    call(action="define", run="feat", nodes=[node("api", scope=("a.py",)), node("ui", depends_on=("api",))])
                    handoff(home, "feat", "api", "half of it")
                    self._run(home, mode, 1, first)
                    self._run(home, mode, 2, second)
                    settled = call(action="settle", run="feat", node="api", outcome="accepted")
                    self.assertEqual((settled["status"], settled.get("reason")),
                                     ("refused", "child_budget_exhausted") if second == spent else ("ok", None), settled)

    LATER = "20261020_160000_later"

    def _continued(self, home, mode: str, moment: float, rotated: str = "", role: str = "", between=lambda: None) -> str:
        """`api` ran and was continued 100 seconds later, by a call that still runs. Returns the parent's session.
        ``between``: what comes after the helper started again and before its call is known."""
        slots_table(home)
        for column in ("result_json TEXT", "completed_at REAL"):
            home.execute(f"ALTER TABLE async_delegations ADD COLUMN {column}")
        home.session(PARENT, "claude-opus-5-5")
        call(action="define", run="feat", nodes=[node("api", scope=() if role else ("a.py",), role=role), node("ui", depends_on=("api",))])
        handoff(home, "feat", "api", "half of it")
        start(home, "child-a", "sa-a", "Node api [dag:feat/api]", now=moment)
        dispatched(home, ["sa-a", "sa-sibling"], now=moment)
        parent = PARENT
        if rotated == "before":
            parent = self.LATER
            home.rotate(PARENT, parent, at=moment + 50)
        start(home, "child-a", "sa-a", "Node api [dag:feat/api]", parent=parent, turn="turn-9", now=moment + 100)
        between()
        if mode == "background":
            home.execute("INSERT INTO async_delegations (delegation_id, parent_session_id, state) VALUES (?, ?, 'running')",
                         ("deleg-9", parent))
            dispatched(home, ["sa-a"], delegation_id="deleg-9", session=parent, turn="turn-9", now=moment + 100)
        if rotated == "after":
            parent = self.LATER
            home.rotate(PARENT, parent, at=moment + 110)
        return parent

    def _ends(self, home, mode: str, parent: str, *, now: float, seconds: float, **ended: object) -> None:
        """The continued run ends as Hermes ends it: its row (a background run), its stop, its call's result."""
        entry = {"task_index": 0, "status": "completed", "exit_reason": "completed", "truncated": False,
                 "duration_seconds": seconds, "subagent_id": "sa-a", **ended}
        if mode == "background":
            home.execute("UPDATE async_delegations SET result_json = ? WHERE delegation_id = 'deleg-9'",
                         (json.dumps({"partial": True, "results": [entry]}),))
        stop(home, "child-a", str(entry["status"]), parent=parent, duration_ms=int(seconds * 1000), now=now)
        if mode == "sync":
            observe_delegate_call({"tool_name": "delegate_task", "session_id": parent, "tool_call_id": "call-9",
                                   "turn_id": "turn-9", "result": json.dumps({"results": [entry]}), **home.hooks()}, now=now)

    def _settle(self, parent: str, now: float, outcome: str = "accepted") -> dict:
        with patch.object(dag_tool.time, "time", return_value=now):
            return json.loads(dag_tool.omh_dag_handler(
                {"action": "settle", "run": "feat", "node": "api", "outcome": outcome}, session_id=parent))

    def test_a_late_stop_of_the_first_run_never_ends_the_continued_helper(self) -> None:
        """A batch reports its helpers' ends together, so one can come after the continue, and it names no run.
        Mutation: let that stop close the helper, in its own ledger or unjoined: `ui` goes out on half a report."""
        moment = time.time()
        for mode, rotated in (("sync", ""), ("sync", "before"), ("background", ""), ("background", "before"),
                              ("background", "after")):
            for first_run in (0, 5_000, 21_000, 90_000):
                with self.subTest(mode=mode, rotated=rotated, first_run=first_run), homes() as home:
                    parent = self._continued(home, mode, moment, rotated)
                    stop(home, "child-a", parent=parent, duration_ms=first_run, now=moment + 120)
                    refused = self._settle(parent, moment + 121)
                    self.assertEqual((refused["status"], refused.get("reason")), ("refused", "child_running"), refused)
                    self._ends(home, mode, parent, now=moment + 200, seconds=99.5)
                    accepted = self._settle(parent, moment + 201)
                    self.assertEqual(accepted["status"], "ok", accepted)

    def test_the_end_of_a_continued_helper_counts_when_the_clock_was_set_back(self) -> None:
        """Mutation: work out from the duration when the run began: 15 seconds before 111 is before the continue."""
        moment = time.time()
        for mode in ("sync", "background"):
            with self.subTest(mode=mode), homes() as home:
                parent = self._continued(home, mode, moment)
                self._ends(home, mode, parent, now=moment + 111, seconds=15.0, tool_trace=[{"tool": "terminal"}])
                child, = dag_tool._children(home.omh, [parent], home.hermes)
                accepted = self._settle(parent, moment + 112)
                self.assertEqual(accepted["status"], "ok", accepted)
                self.assertEqual(child["stop"]["tools"], {"terminal": 1})  # what `verify_never_ran` reads

    def test_a_continued_helper_ends_as_its_own_call_says(self) -> None:
        """A late stop says `completed` of the first run. Mutations: take the status from the stop; name the failures, so that another word passes."""
        moment = time.time()
        for mode in ("sync", "background"):
            for ended, reason in (*(({"status": word, "exit_reason": word}, "child_reported_failure") for word in ("error", "cancelled", "blocked", "unheard_of")),
                                  ({"exit_reason": "max_iterations", "truncated": True}, "child_budget_exhausted")):
                with self.subTest(mode=mode, ended=ended), homes() as home:
                    parent = self._continued(home, mode, moment)
                    self._ends(home, mode, parent, now=moment + 130, seconds=30.0, **ended)
                    stop(home, "child-a", parent=parent, duration_ms=90_000, now=moment + 131)
                    refused = self._settle(parent, moment + 132)
                    self.assertEqual((refused["status"], refused.get("reason")), ("refused", reason), refused)

    def test_a_receipt_hermes_repeats_says_nothing_of_the_run_continued_since(self) -> None:
        """The same call sent again gets its first receipt back. Mutations: bind the present run to it, by id or by turn; or bind no
        helper to it: after a crash it is the only receipt OMH sees."""
        moment = time.time()
        first = {"task_index": 0, "status": "completed", "exit_reason": "completed", "duration_seconds": 5.0}
        for receipt in ({"results": [{**first, "subagent_id": "sa-a"}]}, {"results": [first]},
                        {"status": "dispatched", "delegation_id": "deleg-1", "subagent_ids": ["sa-a"]}):
            for mode in ("sync", "background"):
                for word, reason in (("error", "child_reported_failure"), ("completed", None)):
                    with self.subTest(receipt=receipt, mode=mode, word=word), homes() as home:
                        parent = self._continued(home, mode, moment, between=lambda home=home: observe_delegate_call({
                            "tool_name": "delegate_task", "session_id": PARENT, "tool_call_id": "call-1", "turn_id": "turn-9",
                            "result": json.dumps({**receipt, "replayed": True}), **home.hooks()}, now=moment + 101))
                        home.execute("INSERT INTO async_delegations (delegation_id, parent_session_id, state, result_json) VALUES ('deleg-1', ?, 'completed', ?)",
                                     (PARENT, json.dumps({"results": [{**first, "subagent_id": "sa-a"}]})))
                        self._ends(home, mode, parent, now=moment + 130, seconds=29.0, status=word, exit_reason=word)
                        handoff(home, "feat", "api")
                        self.assertEqual(self._settle(parent, moment + 140).get("reason"), reason)
        with homes() as home:
            start(home, "child-a", "sa-a", "Node api [dag:feat/api]", now=moment)
            observe_delegate_call({"tool_name": "delegate_task", "session_id": PARENT, "tool_call_id": "call-1", "turn_id": "turn-3", "result": json.dumps(
                {"status": "dispatched", "delegation_id": "deleg-1", "subagent_ids": ["sa-a"], "replayed": True}), **home.hooks()}, now=moment + 9)
            self.assertEqual(read_ledger(home.omh, PARENT)["children"][0].get("delegation_id"), "deleg-1")

    def test_a_named_result_is_no_other_helpers(self) -> None:
        """A helper whose own receipt is missing, then a call with one that worked and one that was refused. Mutation: go by the order
        of the starts where the named ones do not fill the call."""
        moment = time.time()
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api", scope=("a.py",))])
            handoff(home, "feat", "api")
            start(home, "child-a", "sa-a", "Node api [dag:feat/api]", now=moment)
            start(home, "child-b", "sa-b", "Something else", now=moment + 1)
            observe_delegate_call({"tool_name": "delegate_task", "session_id": PARENT, "tool_call_id": "call-1", "turn_id": "turn-3", "duration_ms": 9000, "result": json.dumps(
                {"results": [{"task_index": 0, "status": "completed", "exit_reason": "completed", "subagent_id": "sa-b"},
                             {"task_index": 1, "status": "error", "error": "refused"}]}), **home.hooks()}, now=moment + 9)
            children = {child["subagent_id"]: child for child in read_ledger(home.omh, PARENT)["children"]}
            self.assertEqual((children["sa-a"].get("call_id"), children["sa-b"]["call_id"]), (None, "call-1"))
            stop(home, "child-a", "error", now=moment + 10)
            self.assertEqual(self._settle(PARENT, moment + 11).get("reason"), "child_reported_failure")

    def test_newer_helpers_of_no_step_never_push_out_one_a_step_rests_on(self) -> None:
        """The conversation was compacted between the two runs, so each start is in a ledger of its own. Mutation: drop the oldest first,
        whatever rests on it: the first run's good end speaks for the step again."""
        moment = time.time()
        for newer in (0, 128):
            with self.subTest(newer=newer), homes() as home:
                slots_table(home)
                home.session(PARENT, "claude-opus-5-5")
                call(action="define", run="feat", nodes=[node("api", scope=("a.py",))])
                handoff(home, "feat", "api")
                start(home, "child-a", "sa-a", "Node api [dag:feat/api]", now=moment)
                stop(home, "child-a", now=moment + 5)
                home.rotate(PARENT, self.LATER, at=moment + 10)
                start(home, "child-a", "sa-a", "Node api [dag:feat/api]", parent=self.LATER, turn="turn-9", now=moment + 20)
                for number in range(newer):
                    start(home, f"other-{number}", f"sa-other-{number}", "Something else", parent=self.LATER, turn="turn-9", now=moment + 21)
                dispatched(home, ["sa-a"], delegation_id="deleg-9", session=self.LATER, turn="turn-9", now=moment + 22)
                stop(home, "child-a", "error", parent=self.LATER, now=moment + 30)
                settled = self._settle(self.LATER, moment + 31)
                self.assertEqual(settled["status"], "refused", settled)

    def test_a_call_without_its_result_does_not_hide_that_the_check_never_ran(self) -> None:
        """Mutation: let the call's `completed` stand over the helper's own notice, which names what it ran."""
        moment = time.time()
        for used, reason, last in (("read_file", "verify_never_ran", "child-a"), ("terminal", None, "child-a"), ("read_file", "verify_never_ran", "child-b")):
            with self.subTest(used=used, last=last), homes() as home:
                parent = self._continued(home, "background", moment, role="verify")
                if last == "child-b":  # Hermes compacted the helper, so its notice names the new session
                    home.session("child-a", "m1", parent=parent)
                    home.rotate("child-a", last, at=moment + 110)
                home.execute("UPDATE async_delegations SET state = 'completed', completed_at = ?, result_json = NULL WHERE delegation_id = 'deleg-9'", (moment + 130,))
                observe_subagent_stop({"parent_session_id": parent, "parent_turn_id": "turn-9", "child_session_id": last, "child_status": "completed",
                                       "duration_ms": 30_000, "tool_call_history": [{"tool": used}, {"tool": "write_file"}], **home.hooks()}, now=moment + 130)
                self.assertEqual(self._settle(parent, moment + 131).get("reason"), reason)

    def test_the_last_of_a_helpers_runs_counts_also_when_the_clock_went_back(self) -> None:
        """Mutations: take the record with the newest start, at a continuation or when the records are read."""
        moment = time.time() - 300
        for second, third, compacted, back in itertools.product(("completed", "error"), ("completed", "error"), (True, False), (True, False)):
            with self.subTest(second=second, third=third, compacted=compacted, back=back), homes() as home:
                parent = self._continued(home, "background", moment)
                self._ends(home, "background", parent, now=moment + 130, seconds=30, status=second)
                if compacted:
                    parent = self.LATER
                    home.rotate(PARENT, parent, at=moment + 140)
                again = moment + (50 if back else 150)
                for number in range(2):  # the fourth run finds both records, too
                    start(home, "child-a", "sa-a", "Node api [dag:feat/api]", parent=parent, turn=f"turn-{number}", now=again + number)
                home.execute("INSERT INTO async_delegations (delegation_id, parent_session_id, state) VALUES ('deleg-10', ?, 'running')", (parent,))
                dispatched(home, ["sa-a"], delegation_id="deleg-10", session=parent, turn="turn-1", now=again + 1)
                stop(home, "child-a", third, parent=parent, duration_ms=9000, now=again + 10)
                home.execute("UPDATE async_delegations SET state = 'completed', result_json = ? WHERE delegation_id = 'deleg-10'",
                             (json.dumps({"results": [{"task_index": 0, "status": third, "subagent_id": "sa-a", "duration_seconds": 9}]}),))
                child = max((child for segment in {PARENT, parent} for child in (read_ledger(home.omh, segment) or {"children": []})["children"]),
                            key=lambda child: child.get("resumes", 0))
                self.assertEqual(child["resumes"], 3)
                self.assertEqual(self._settle(parent, moment + 200).get("reason"), "child_reported_failure" if third == "error" else None)

    def test_what_was_told_against_a_continued_helper_counts_whatever_is_told_after(self) -> None:
        """No stored result says how the continued run ended, so nobody knows which run a notice is of.
        Mutations: keep the notices in the shared list alone, which 32 others empty and a clock set back hides; let the newest `completed` win;
        keep the last notice alone; read the one a helper keeps only while the shared list holds something."""
        moment = time.time()
        for role, notices, others, at, reason in (
                ("", (("error", ()),), 40, 130, "child_reported_failure"), ("", (("error", ()),), 0, 60, "child_reported_failure"),
                ("", (("error", ()),), -1, 60, "child_reported_failure"),
                ("", (("error", ()), ("completed", ())), 40, 130, "child_reported_failure"), ("", (("completed", ()),), 40, 130, None),
                ("verify", (("completed", ("read_file",)), ("completed", ())), 0, 130, "verify_never_ran"),
                ("verify", (("completed", ()), ("completed", ("terminal",))), 0, 130, None)):
            with self.subTest(role=role, notices=notices, others=others, at=at), homes() as home:
                parent = self._continued(home, "background", moment, role=role)
                home.execute("DELETE FROM async_delegations")
                for number, (status, tools) in enumerate(notices):
                    stop(home, "child-a", status, tools=tools, now=moment + at + number)
                for number in range(others):
                    stop(home, f"another-{number}", now=moment + at + 5)
                ask_stop(home, "sa-a", {"error": "No live subagent"}, session=parent, now=moment + 140)
                if others < 0:  # they are older than a day by now, the helper is not
                    path = ledger_path(home.omh, PARENT)
                    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "unjoined_stops": []}), encoding="utf-8")
                self.assertEqual(self._settle(parent, moment + 141).get("reason"), reason)

    def test_a_helper_the_release_before_continued_does_not_pass_on_its_first_calls_result(self) -> None:
        """Up to 7.0.0 OMH kept the first call on a continued helper. Mutation: read what it says as the end of its last run."""
        moment = time.time()
        for first, listed in itertools.product(({"delegation_id": "deleg-1"}, {"exit": {"exit_reason": "completed"}}), (True, False)):
            with self.subTest(first=first, listed=listed), homes() as home:
                with patch_modules(hermes_process(1000)):
                    parent = self._continued(home, "background", moment)
                    home.session("child-a", "m1", parent=parent)
                    home.rotate("child-a", "child-b", at=moment + 110)
                    stop(home, "child-b", "error", parent=parent, duration_ms=30_000, now=moment + 130)
                continued_before_the_update(home, listed=listed, **first)
                home.execute("INSERT INTO async_delegations (delegation_id, parent_session_id, state, completed_at, result_json) VALUES ('deleg-1', ?, 'completed', ?, ?)",
                             (PARENT, moment + 90, json.dumps({"results": [{"task_index": 0, "status": "completed", "exit_reason": "completed", "subagent_id": "sa-a"}]})))
                with patch_modules(hermes_process(1000)):
                    before = self._settle(parent, moment + 131)
                with patch_modules(hermes_process(5000)):
                    after = self._settle(parent, moment + 133)
                self.assertEqual((before.get("reason"), after.get("reason")), ("child_running", "child_reported_failure"))

    def test_a_call_the_release_before_bound_since_the_continuation_still_tells_how_it_ended(self) -> None:
        """Up to 7.0.0 a helper whose first call could not be paired got its first call when it was continued. Mutations: drop that one too; or a binding whose call is no longer listed."""
        moment = time.time()
        for ended, listed, reason, back in (("max_iterations", True, "child_budget_exhausted", 0), ("completed", True, None, 0),
                                            ("max_iterations", True, "child_budget_exhausted", 60), ("completed", True, None, 60),
                                            ("max_iterations", False, "child_budget_exhausted", 0), ("completed", False, None, 0)):
            with self.subTest(ended=ended, listed=listed, back=back), homes() as home, patch_modules(hermes_process(1000)):
                parent = self._continued(home, "background", moment)
                path = ledger_path(home.omh, PARENT)
                record = json.loads(path.read_text(encoding="utf-8"))
                record["calls"] = record["calls"][1:] if listed else []  # newer calls take its place
                for bound in record["calls"]:  # the clock went back between the continuation and its call
                    bound["observed_at"] -= back
                record["children"][0].pop("place")
                record["children"][0]["stop"] = {"status": "completed", "observed_at": moment + 130, "duration_ms": 30_000}
                path.write_text(json.dumps(record), encoding="utf-8")
                home.execute("UPDATE async_delegations SET state = 'completed', completed_at = ?, result_json = ? WHERE delegation_id = 'deleg-9'", (
                    moment + 130, json.dumps({"results": [{"task_index": 0, "status": "completed", "exit_reason": ended, "subagent_id": "sa-a"}]})))
                self.assertEqual(self._settle(parent, moment + 131).get("reason"), reason)

    def test_a_continued_helper_whose_result_never_comes_can_be_settled_from_the_chat(self) -> None:
        """Hermes pruned the row, could not write it, or the result was no JSON: a stop is the way out."""
        moment = time.time()
        for mode in ("sync", "background"):
            for answer, outcome in ((NOT_LIVE, "accepted"), (STOPPING, "failed"), (STOPPING, "blocked")):
                with self.subTest(mode=mode, outcome=outcome), homes() as home:
                    parent = self._continued(home, mode, moment)
                    home.execute("DELETE FROM async_delegations")
                    stop(home, "child-a", parent=parent, duration_ms=30_000, now=moment + 130)
                    refused = self._settle(parent, moment + 131, outcome)
                    self.assertEqual((refused["status"], refused.get("reason")), ("refused", "child_running"), refused)
                    self.assertIn("delegate_task(action='stop', subagent_id='sa-a')", refused["say"])
                    ask_stop(home, "sa-a", answer, now=moment + 132)
                    settled = self._settle(parent, moment + 133, outcome)
                    self.assertEqual(settled["status"], "ok", settled)

    def test_a_continued_helper_that_was_cut_off_is_never_accepted_after_its_row_is_gone(self) -> None:
        """Hermes prunes a delivered row. Mutation: forget the stop that came meanwhile: `ui` goes out on half a report."""
        moment = time.time()
        for mode, rotated, restarted, late, last in (
            ("background", "", False, 120, "child-a"), ("background", "after", False, 120, "child-a"), ("sync", "", False, 120, "child-a"),
            ("background", "", True, 120, "child-a"), ("background", "", False, 130.5, "child-a"), ("background", "", True, 130.5, "child-a"),
            ("background", "", False, 120, "child-b"), ("background", "", True, 120, "child-b"), ("sync", "", False, 130.5, "child-b"),
        ):
            with self.subTest(mode=mode, rotated=rotated, restarted=restarted, late=late, last=last), homes() as home:
                with patch_modules(hermes_process(1000)):
                    parent = self._continued(home, mode, moment, rotated)
                    if last == "child-b":  # Hermes compacted the helper itself, so its stop names the new session
                        home.session("child-a", "m1", parent=parent)
                        home.rotate("child-a", last, at=moment + 110)
                    for at in sorted((late, 130)):  # the first run's stop is reported late
                        if at == late:
                            stop(home, "child-a", parent=parent, duration_ms=90_000, now=moment + at)
                        else:
                            stop(home, last, "interrupted", parent=parent, duration_ms=30_000, now=moment + at)
                    self.assertEqual(self._settle(parent, moment + 131)["reason"], "child_running")
                    home.execute("DELETE FROM async_delegations")
                    if not restarted:
                        ask_stop(home, "sa-a", NOT_LIVE, session=parent, now=moment + 132)
                        refused = self._settle(parent, moment + 133)
                if restarted:
                    with patch_modules(hermes_process(5000)):
                        refused = self._settle(parent, moment + 133)
                self.assertEqual((refused["status"], refused.get("reason")), ("refused", "child_reported_failure"), refused)

    def test_a_restart_that_ended_a_continued_helper_leaves_its_report_for_review(self) -> None:
        """No stop comes, and Hermes marks the unit `unknown`. Mutation: read that as an end, or as still running."""
        moment = time.time()
        with homes() as home:
            with patch_modules(hermes_process(1000)):
                self._continued(home, "background", moment)
            home.execute("UPDATE async_delegations SET state = 'unknown'")
            with patch_modules(hermes_process(5000)), patch.object(dag_tool.time, "time", return_value=moment + 200):
                ready = call(action="ready", run="feat")
                settled = self._settle(PARENT, moment + 201)
        self.assertIn("A Hermes restart left work to review.", ready["say"])
        self.assertEqual((ready["calls"], settled["status"]), ([], "ok"), settled)

    def test_a_unit_that_failed_without_an_entry_ends_its_helper_by_its_state(self) -> None:
        """A crashed runner stores no entry; a unit whose process went away is `unknown`, which ends nothing."""
        moment = time.time()
        for state, reason in (("error", "child_reported_failure"), ("stalled", "child_reported_failure"), ("unknown", "child_running")):
            with self.subTest(state=state), homes() as home:
                parent = self._continued(home, "background", moment)
                home.execute("UPDATE async_delegations SET state = ?, result_json = ?",
                             (state, json.dumps({"results": [], "error": "crashed"})))
                self.assertEqual(self._settle(parent, moment + 132)["reason"], reason)

    def test_the_closing_usage_counts_a_helper_once_after_both_were_compacted(self) -> None:
        """Mutation: count the entry of each ledger: 267 tokens and 3 children."""
        moment = time.time() - 300
        with homes() as home:
            parent = self._continued(home, "background", moment, "before")
            for name, output in (("child-a", 100), ("child-b", 7)):
                home.session(name, "glm-5.3-flash", parent=PARENT)
                home.tokens(name, output)
            start(home, "child-b", "sa-b", "Node ui [dag:feat/ui]", parent=parent, now=moment + 101)
            home.rotate("child-a", "child-a2", at=moment + 110)
            home.tokens("child-a2", 30)
            self._ends(home, "background", parent, now=moment + 130, seconds=30.0)
            start(home, "child-a2", "sa-a", "Node api [dag:feat/api]", parent=parent, turn="turn-10", now=moment + 140)
            record = record_of(home)
            segments = [parent, PARENT]
            usage = closing_usage(home.hermes, record, dag_tool._children(home.omh, segments, home.hermes))
        self.assertEqual((usage["output"], usage["children"]), (137, 2))

    def test_a_helper_resumed_after_its_attempt_closed_never_answers_for_the_next_one(self) -> None:
        """Mutation: bind a resumed helper to the attempt that is out now."""
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api", scope=("a.py",))])
            self._run(home, "sync", 1, "completed")
            call(action="settle", run="feat", node="api", outcome="failed", provider_error=True)
            self._run(home, "sync", 2, "max_iterations")
            child, = read_ledger(home.omh, PARENT)["children"]
            handoff(home, "feat", "api", "done by the parent")
            accepted = call(action="settle", run="feat", node="api", outcome="accepted")
        self.assertEqual(child["dag"]["attempt"], 1)
        self.assertEqual(accepted["status"], "ok", accepted)


class ProviderErrorTests(unittest.TestCase):
    def test_provider_error_is_a_bool_or_its_two_words(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("a"), node("b"), node("c")])
            word_false = call(action="settle", run="feat", node="a", outcome="failed", provider_error="false")
            word_true = call(action="settle", run="feat", node="b", outcome="failed", provider_error="true")
            other = call(action="settle", run="feat", node="c", outcome="failed", provider_error="yes")
        self.assertEqual(word_false["settled"]["outcome"], "failed")
        self.assertEqual(word_true["settled"]["outcome"], "retry")
        self.assertEqual(other["reason"], "invalid_provider_error")


class TaskBudgetTests(unittest.TestCase):
    def test_calls_carry_no_more_tasks_than_the_budget_and_hold_the_rest(self) -> None:
        with homes() as home:
            raw = [node("a"), node("b"), node("c", category="writing"), node("d", category="writing")]
            record = dag_run.new_record(PARENT, "feat", None, None, raw, 100.0)
            derived = dag_run.derive(record, [], 100.0)
            calls, held = dag_run.calls_for(record, derived, free_slots=10, per_call=10, omh_home=home.omh,
                                            now=100.0, task_budget=3)
        self.assertEqual(sum(len(item["tasks"]) for item in calls), 3)
        self.assertEqual([item["nodes"] for item in calls], [["a", "b"], ["c"]])
        self.assertEqual(held, ["d"])
        attempts = {str(item["id"]): len(item.get("attempts") or []) for item in record["nodes"]}
        self.assertEqual(attempts, {"a": 1, "b": 1, "c": 1, "d": 0})

    def test_no_budget_is_the_slot_rule_alone(self) -> None:
        with homes() as home:
            record = dag_run.new_record(PARENT, "feat", None, None, [node("a"), node("b"), node("c")], 100.0)
            derived = dag_run.derive(record, [], 100.0)
            calls, held = dag_run.calls_for(record, derived, free_slots=1, per_call=2, omh_home=home.omh, now=100.0)
            empty, all_held = dag_run.calls_for(record, dag_run.derive(record, [], 100.0), free_slots=10,
                                                per_call=10, omh_home=home.omh, now=100.0, task_budget=0)
        self.assertEqual(([item["nodes"] for item in calls], held), ([["a", "b"]], ["c"]))
        self.assertEqual((empty, all_held), ([], ["c"]))


class RecordStorageTests(unittest.TestCase):
    def test_the_record_is_private_from_its_first_byte(self) -> None:
        with homes() as home:
            slots_table(home)
            # chmod never runs: the file must still be created 0600, not widened by the umask and narrowed later.
            with patch.object(dag_run.os, "chmod"):
                call(action="define", run="feat", nodes=[node("a")])
            mode = dag_run.record_path(home.omh, PARENT, "feat").stat().st_mode & 0o777
        if os.name != "nt":  # Windows has no POSIX mode bits to check
            self.assertEqual(mode, 0o600)

    def test_a_record_too_large_or_holding_a_cycle_is_not_read(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("a"), node("b", depends_on=("a",))])
            path = dag_run.record_path(home.omh, PARENT, "feat")
            good = json.loads(path.read_text(encoding="utf-8"))
            self.assertIsNotNone(dag_run.read_run(path))
            cyclic = json.loads(json.dumps(good))
            cyclic["nodes"][0]["depends_on"] = ["b"]
            path.write_text(json.dumps(cyclic), encoding="utf-8")
            self.assertIsNone(dag_run.read_run(path))
            padded = json.loads(json.dumps(good))
            padded["pad"] = "x" * dag_run.MAX_RECORD_BYTES
            path.write_text(json.dumps(padded), encoding="utf-8")
            self.assertIsNone(dag_run.read_run(path))

    def test_a_full_session_drops_its_oldest_finished_run_for_a_new_one(self) -> None:
        with homes() as home:
            slots_table(home)
            for index in range(dag_run.MAX_RUNS_PER_SESSION):
                call(action="define", run=f"r{index}", nodes=[node("a")])
                if index == 0:
                    call(action="cancel", run="r0")
            newest = call(action="define", run="newest", nodes=[node("a")])
            runs = sorted(record["run"] for record, _path in dag_run.session_runs(home.omh, PARENT))
        self.assertEqual(newest["status"], "ok", newest)
        self.assertEqual(len(runs), dag_run.MAX_RUNS_PER_SESSION)
        self.assertNotIn("r0", runs)
        self.assertIn("newest", runs)

    def test_a_full_session_with_no_finished_run_refuses(self) -> None:
        with homes() as home:
            slots_table(home)
            for index in range(dag_run.MAX_RUNS_PER_SESSION):
                call(action="define", run=f"r{index}", nodes=[node("a")])
            refused = call(action="define", run="newest", nodes=[node("a")])
        self.assertEqual(refused["reason"], "too_many_runs")


class LimitTests(unittest.TestCase):
    def test_forty_eight_nodes_fit_and_forty_nine_do_not(self) -> None:
        with homes() as home:
            slots_table(home)
            fits = call(action="define", run="big", nodes=[node(f"n{index}") for index in range(dag_run.MAX_NODES)])
            over = call(action="define", run="bigger",
                        nodes=[node(f"n{index}") for index in range(dag_run.MAX_NODES + 1)])
        self.assertEqual(fits["status"], "ok", fits)
        self.assertEqual(over["reason"], "too_many_nodes")

    def test_one_node_needs_no_verification_node(self) -> None:
        self.assertNotIn("no_verification_node", dag_run.lint([dag_run._validated_node(node("a"))]))

    def test_the_configured_cap_wins_over_the_environment(self) -> None:
        with homes() as home:
            home.hermes.joinpath("config.yaml").write_text("delegation:\n  max_concurrent_children: 3\n")
            with patch.dict(os.environ, {dag_tool.MAX_CONCURRENT_ENV: "7"}):
                self.assertEqual(dag_tool.free_slots(home.hermes)["cap"], 3)
            home.hermes.joinpath("config.yaml").write_text("delegation:\n  other: 1\n")
            with patch.dict(os.environ, {dag_tool.MAX_CONCURRENT_ENV: "7"}):
                self.assertEqual(dag_tool.free_slots(home.hermes)["cap"], 7)


# Node labels from live dag-ulw records (2026-11-02) that the label guess read wrong: (id, label, the role the parent
# meant, the role the label guess gives, which is how a record stored before nodes carried a role still reads).
MEASURED_LABELS = (
    ("indep-verify", "independent verification vs baseline", "verify", "baseline"),
    ("full-check", "Full suite + review vs baseline", "verify", "baseline"),
    ("typecheck", "typecheck + pnpm test on the fix branch", "verify", "build"),
    ("frontend", "frontend observe-each-change + visual-qa", "build", "verify"),
    ("motion", "visual-qa motion continuity reference", "build", "verify"),
)


def stored(definition: dict) -> dict:
    """A node as a record written before nodes carried a role holds it: the validated shape without ``role``."""
    validated = dag_run.new_record(PARENT, "old", "", "", [{**definition, "role": "build"}], time.time())["nodes"][0]
    validated.pop("role")
    validated.pop("role_guess", None)
    return validated


def settled(record: dict, node_id: str, outcome: str, *, unread: str = "") -> None:
    """Hand ``node_id`` out and settle it, as `ready` and `settle` do; ``unread``: its handoff could not be read."""
    now = time.time()
    target = next(item for item in record["nodes"] if item["id"] == node_id)
    dag_run.hand_out(target, dag_run.derive(record, [], now)[node_id]["state"], now)
    dag_run.settle(record, dag_run.derive(record, [], now), node_id, outcome, "", False,
                   read_handoff=lambda: (not unread, unread), now=now)


def finished(record: dict) -> tuple[str, str, list[str]]:
    derived = dag_run.derive(record, [], time.time())
    return (dag_run.run_state(record, derived), *dag_run.goal_verdict(record, derived))


class NodeRoleTests(unittest.TestCase):
    def test_a_declared_role_classifies_each_measured_label(self) -> None:
        for node_id, label, meant, _guess in MEASURED_LABELS:
            with self.subTest(label=label):
                declared = dag_run.new_record(PARENT, "feat", "", "", [
                    node(node_id, label=label, scope=() if meant == "verify" else ("a.py",), role=meant),
                ], time.time())["nodes"][0]
                self.assertEqual(dag_run.node_role(declared), meant)
                self.assertEqual(dag_run.is_verification(declared), meant == "verify")
                self.assertEqual(dag_run.is_coding(declared), meant == "build")
                self.assertNotIn("role_guess", declared)

    def test_a_stored_node_without_a_role_reads_as_its_label_did(self) -> None:
        for node_id, label, _meant, guess in MEASURED_LABELS:
            with self.subTest(label=label):
                old = stored(node(node_id, label=label, scope=("a.py",)))
                self.assertEqual(dag_run.node_role(old), guess)
                self.assertEqual(dag_run.is_verification(old), guess == "verify")
                self.assertEqual(dag_run.is_baseline(old), guess == "baseline")
                self.assertEqual(dag_run.is_coding(old), guess == "build")
        self.assertEqual(dag_run.node_role(stored(node("rev", label="Review the diff"))), "review")

    def test_a_new_node_without_a_role_is_build_and_its_guess_is_only_advice(self) -> None:
        # A node that reads like a check and writes files is refused (`role_required`); these write nothing.
        definitions = [node(node_id, label=label, scope=() if guess == "verify" else (f"{node_id}.py",))
                       for node_id, label, _m, guess in MEASURED_LABELS]
        record = dag_run.new_record(PARENT, "feat", "", "", definitions, time.time())
        self.assertEqual({dag_run.node_role(item) for item in record["nodes"]}, {"build"})
        self.assertEqual([item for item in record["lint"] if item.startswith("role_guess:")],
                         [f"role_guess:{node_id}={guess}" for node_id, _l, _m, guess in MEASURED_LABELS
                          if guess != "build"])
        self.assertIn("no_verification_node", record["lint"])
        # The parent named the role: no hint, whatever the label reads like.
        named = dag_run.new_record(PARENT, "feat", "", "", [
            node("frontend", label="frontend observe-each-change + visual-qa", scope=("ui.py",), role="build"),
            node("check", label="typecheck + pnpm test on the fix branch", depends_on=("frontend",), role="verify"),
        ], time.time())
        self.assertEqual(named["lint"], ["no_review_node", "no_review_focus:frontend"])

    def test_a_file_writing_node_that_reads_like_a_check_must_name_its_role(self) -> None:
        for label, guess in (("Verify: typecheck + tests", "verify"), ("QA the build", "verify"),
                             ("Review the diff", "review")):
            with self.subTest(label=label):
                with self.assertRaises(dag_run.DagRefusal) as refused:
                    dag_run.new_record(PARENT, "feat", "", "", [node("ui", label=label, scope=("ui.tsx",))], time.time())
                self.assertEqual(refused.exception.reason, "role_required")
                self.assertIn(f"Node ui writes files and its label opens like a {guess} node", refused.exception.say)
                built = dag_run.new_record(PARENT, "feat", "", "", [
                    node("ui", label=label, scope=("ui.tsx",), role="build")], time.time())
                checked = dag_run.new_record(PARENT, "feat", "", "", [
                    node("ui", label=label, scope=("ui.tsx",), role=guess)], time.time())
                self.assertEqual([unit["unit_id"] for unit in dag_tool.export_units(
                    built, dag_run.derive(built, [], time.time()), "codex")], ["ui"])
                with self.assertRaises(dag_run.DagRefusal) as native:
                    dag_tool.export_units(checked, dag_run.derive(checked, [], time.time()), "codex")
                self.assertEqual(native.exception.reason, "nothing_to_export")
        # Without a write scope it runs as a build node, and the lint names what the label reads like.
        quiet = dag_run.new_record(PARENT, "feat", "", "", [node("ui", label="Review the diff")], time.time())
        self.assertIn("role_guess:ui=review", quiet["lint"])
        with homes() as home:
            slots_table(home)
            first = call(action="define", run="feat", nodes=[node("check", label="Verify the build", scope=("r.md",))])
            self.assertEqual((first["status"], first["reason"]), ("refused", "role_required"))
            self.assertFalse(dag_run.record_path(home.omh, PARENT, "feat").exists())
            call(action="define", run="feat", nodes=[node("api", scope=("a.py",))])
            call(action="settle", run="feat", node="api", outcome="failed")
            call(action="define", run="done", nodes=[node("api", scope=("a.py",))])
            handoff(home, "done", "api")
            self.assertEqual(call(action="settle", run="done", node="api", outcome="accepted")["state"], "done")
            for run, action, extra in (("feat", "repair", {"node": "api"}), ("done", "extend", {})):
                before = dag_run.record_path(home.omh, PARENT, run).read_bytes()
                result = call(action=action, run=run, **extra,
                              nodes=[node("audit", label="Audit the fix", scope=("a.py",))])
                self.assertEqual((result["status"], result["reason"]), ("refused", "role_required"), action)
                self.assertEqual(dag_run.record_path(home.omh, PARENT, run).read_bytes(), before)

    def test_build_work_that_mentions_a_check_word_later_in_its_label_is_not_refused(self) -> None:
        for label, guess in (("Add input validation to the API", "verify"), ("Fix review comments", "review"),
                             ("Implement audit log table", "verify"), ("Add QA fixtures", "verify"),
                             ("frontend observe-each-change + visual-qa", "verify")):
            with self.subTest(label=label):
                record = dag_run.new_record(PARENT, "feat", "", "", [node("ui", label=label, scope=("ui.py",))],
                                            time.time())
                self.assertEqual(dag_run.node_role(record["nodes"][0]), "build")
                self.assertIn(f"role_guess:ui={guess}", record["lint"])

    def test_an_unknown_role_is_refused_and_the_record_is_untouched(self) -> None:
        with self.assertRaises(dag_run.DagRefusal) as refused:
            dag_run.new_record(PARENT, "feat", "", "", [node("api", role="tester")], time.time())
        self.assertEqual(refused.exception.reason, "invalid_role")
        with homes() as home:
            slots_table(home)
            first = call(action="define", run="feat", nodes=[node("api", role="verifier")])
            self.assertEqual((first["status"], first["reason"]), ("refused", "invalid_role"))
            self.assertFalse(dag_run.record_path(home.omh, PARENT, "feat").exists())
            call(action="define", run="feat", nodes=[node("api", scope=("a.py",)), node("check", depends_on=("api",))])
            call(action="settle", run="feat", node="api", outcome="failed")
            before = dag_run.record_path(home.omh, PARENT, "feat").read_bytes()
            for role in ("QA", "", 1, None):
                with self.subTest(role=role):
                    raw = node("api-fix", scope=("a.py",))
                    raw["role"] = role
                    refused_repair = call(action="repair", run="feat", node="api", nodes=[raw])
                    self.assertEqual((refused_repair["status"], refused_repair["reason"]), ("refused", "invalid_role"))
                    self.assertEqual(dag_run.record_path(home.omh, PARENT, "feat").read_bytes(), before)

    def test_a_stored_record_with_an_unknown_role_is_not_read(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api")])
            path = dag_run.record_path(home.omh, PARENT, "feat")
            record = json.loads(path.read_text(encoding="utf-8"))
            record["nodes"][0]["role"] = "judge"
            path.write_text(json.dumps(record), encoding="utf-8")
            self.assertIsNone(dag_run.read_run(path))

    def test_a_run_stored_without_roles_defined_again_unchanged_is_the_same_run(self) -> None:
        definitions = [node("api", scope=("a.py",)), node("docs", depends_on=("api",), scope=("d.md",))]
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=definitions)
            path = dag_run.record_path(home.omh, PARENT, "feat")
            record = json.loads(path.read_text(encoding="utf-8"))
            for item in record["nodes"]:
                item.pop("role")
            path.write_text(json.dumps(record), encoding="utf-8")
            again = call(action="define", run="feat", nodes=definitions)
        self.assertEqual((again["status"], again.get("reused")), ("ok", True))

    def test_a_stored_run_with_a_check_labelled_writer_defined_again_unchanged_is_reused(self) -> None:
        definitions = [node("api", scope=("a.py",)),
                       node("verify", label="Verify the feature", depends_on=("api",), scope=("report.md",))]
        with homes() as home:
            slots_table(home)
            # Stored before nodes carried a role: written here as build (left out of the digest), then stripped.
            stored_as = [{**item, "role": "build"} for item in definitions]
            self.assertEqual(call(action="define", run="feat", nodes=stored_as)["status"], "ok")
            path = dag_run.record_path(home.omh, PARENT, "feat")
            record = json.loads(path.read_text(encoding="utf-8"))
            for item in record["nodes"]:
                item.pop("role")
            path.write_text(json.dumps(record), encoding="utf-8")
            again = call(action="define", run="feat", nodes=definitions)
            fresh = call(action="define", run="fresh", nodes=definitions)
        self.assertEqual((again["status"], again.get("reused")), ("ok", True))
        self.assertEqual((fresh["status"], fresh["reason"]), ("refused", "role_required"))

    def test_the_external_owner_takes_build_nodes_by_role_never_a_verify_node(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("motion", label="visual-qa motion continuity reference", scope=("motion.ts",), role="build"),
            node("frontend", label="frontend observe-each-change + visual-qa", scope=("ui.tsx",), role="build"),
            node("check", label="Typecheck the branch", scope=("report.md",), role="verify"),
            node("diff", label="Look over the diff", scope=("notes.md",), role="review"),
        ], time.time())
        derived = dag_run.derive(record, [], time.time())
        self.assertEqual([unit["unit_id"] for unit in dag_tool.export_units(record, derived, "codex")],
                         ["motion", "frontend"])


# Role-less writers whose label reads like a check past its first word (2026-11-02 review round): not refused, kept
# native. (label, the guess the node carries.)
CHECK_LABELLED_WRITERS = (
    ("Re-verify the fix", "verify"),
    ("Final verification pass", "verify"),
    ("Re-review the diff", "review"),
    ("independent verification vs baseline", "baseline"),
    ("Double-check the migration", "verify"),
    # Build work that reads the same way: native too, until the parent names role=build.
    ("Add input validation to the API", "verify"),
)


def exported(record: dict) -> list[str]:
    return [unit["unit_id"] for unit in dag_tool.export_units(record, dag_run.derive(record, [], time.time()), "codex")]


class CheckLabelledWriterTests(unittest.TestCase):
    """A role-less writer that reads like a check runs as a native build node; a node named build is exported.

    Mutation: export a node carrying ``role_guess``, drop the double-check guess, put the guess in the digest, or read
    a stored node without the guess differently.
    """

    def test_a_role_less_writer_that_reads_like_a_check_stays_native_and_is_still_a_producer(self) -> None:
        for label, guess in CHECK_LABELLED_WRITERS:
            with self.subTest(label=label):
                record = dag_run.new_record(PARENT, "feat", "", "", [
                    node("api", scope=("a.py",)), node("check", label=label, depends_on=("api",), scope=("c.py",)),
                ], time.time())
                check = record["nodes"][1]
                self.assertEqual((dag_run.node_role(check), check.get("role_guess")), ("build", guess))
                self.assertFalse(dag_run.is_coding(check))
                self.assertTrue(dag_run.is_producer(check))
                self.assertIn(f"role_guess:check={guess}", record["lint"])
                self.assertEqual(exported(record), ["api"])
                named = dag_run.new_record(PARENT, "feat", "", "", [
                    node("api", scope=("a.py",)),
                    node("check", label=label, depends_on=("api",), scope=("c.py",), role="build"),
                ], time.time())
                self.assertNotIn("role_guess", named["nodes"][1])
                self.assertEqual(exported(named), ["api", "check"])

    def test_a_failed_writer_guessed_as_verify_runs_again_after_its_repair(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("api", scope=("a.py",)), node("check", label="Re-verify the fix", depends_on=("api",), scope=("c.py",)),
            node("gate", depends_on=("check",), role="verify"),
        ], time.time())
        settled(record, "api", "accepted")
        settled(record, "check", "failed")
        dag_run.repair(record, dag_run.derive(record, [], time.time()), "check",
                       [node("fix", depends_on=("api",), scope=("a.py",))], time.time())
        settled(record, "fix", "accepted")
        self.assertEqual(dag_run.derive(record, [], time.time())["check"]["state"], "ready")
        settled(record, "check", "accepted")
        self.assertEqual(finished(record)[:2], ("running", "unverified"))
        settled(record, "gate", "accepted")
        self.assertEqual(finished(record), ("done", "verified", []))
        # A failed build or a role-less writer guessed as review is repaired, not run again.
        for label in ("Node check", "Re-review the diff"):
            with self.subTest(label=label):
                other = dag_run.new_record(PARENT, "feat", "", "", [
                    node("api", scope=("a.py",)), node("check", label=label, depends_on=("api",), scope=("c.py",)),
                ], time.time())
                settled(other, "api", "accepted")
                settled(other, "check", "failed")
                dag_run.repair(other, dag_run.derive(other, [], time.time()), "check",
                               [node("fix", depends_on=("api",), scope=("a.py",))], time.time())
                settled(other, "fix", "accepted")
                self.assertEqual(dag_run.derive(other, [], time.time())["check"]["state"], "repaired")

    def test_a_repair_stored_before_the_rerun_rule_keeps_the_guessed_root_repaired(self) -> None:
        # Stored between #2476 and this rule: the node carried role_guess verify and its accepted repair group made it
        # repaired, so the run was done. Its groups carry no ``reruns_root`` stamp.
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("api", scope=("a.py",)), node("check", label="Re-verify the fix", depends_on=("api",), scope=("c.py",)),
            node("gate", depends_on=("check",), role="verify"),
        ], time.time())
        settled(record, "api", "accepted")
        settled(record, "check", "failed")
        dag_run.repair(record, dag_run.derive(record, [], time.time()), "check",
                       [node("fix", depends_on=("api",), scope=("a.py",))], time.time())
        fix = next(item for item in record["nodes"] if item["id"] == "fix")
        stamped = dag_run.definition_digest([fix])
        self.assertIs(fix.pop("reruns_root"), True)
        self.assertEqual(dag_run.definition_digest([fix]), stamped)
        settled(record, "fix", "accepted")
        self.assertEqual(dag_run.derive(record, [], time.time())["check"]["state"], "repaired")
        settled(record, "gate", "accepted")
        self.assertEqual(finished(record), ("done", "verified", []))
        self.assertEqual(record["digest"], dag_run.definition_digest(record["nodes"][:3]))

    def test_the_rerun_stamp_survives_the_record_and_stays_out_of_the_digest(self) -> None:
        definitions = [node("api", scope=("a.py",)),
                       node("check", label="Re-verify the fix", depends_on=("api",), scope=("c.py",))]
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=definitions)
            path = dag_run.record_path(home.omh, PARENT, "feat")
            digest = dag_run.read_run(path)["digest"]
            handoff(home, "feat", "api")
            call(action="settle", run="feat", node="api", outcome="accepted")
            call(action="settle", run="feat", node="check", outcome="failed")
            repaired = call(action="repair", run="feat", node="check",
                            nodes=[node("fix", depends_on=("api",), scope=("a.py",))])
            self.assertEqual(repaired["status"], "ok", repaired)
            stored_run = dag_run.read_run(path)
            self.assertIs(next(item for item in stored_run["nodes"] if item["id"] == "fix")["reruns_root"], True)
            self.assertEqual(stored_run["digest"], digest)
            again = call(action="define", run="feat", nodes=definitions)
            handoff(home, "feat", "fix")
            rerun = call(action="settle", run="feat", node="fix", outcome="accepted")
            self.assertEqual([call_row["nodes"] for call_row in rerun["calls"]], [["check"]])
            handoff(home, "feat", "check")
            self.assertEqual(call(action="settle", run="feat", node="check", outcome="accepted")["state"], "done")
            extended = call(action="extend", run="feat",
                            nodes=[node("gate", depends_on=("check",), role="verify")])
            self.assertEqual(extended["status"], "ok", extended)
        self.assertEqual((again["status"], again.get("reused")), ("ok", True))

    def test_a_writer_guessed_as_verify_alone_leaves_the_goal_unverified(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("api", scope=("a.py",)), node("check", label="Re-verify the fix", depends_on=("api",), scope=("c.py",)),
        ], time.time())
        settled(record, "api", "accepted")
        settled(record, "check", "accepted")
        self.assertEqual(finished(record), ("done", "unverified", ["no_verification_node"]))

    def test_double_check_is_guessed_only_for_a_new_node(self) -> None:
        old = stored(node("mig", label="Double-check the migration", scope=("m.py",)))
        self.assertEqual(dag_run.node_role(old), "build")
        self.assertTrue(dag_run.is_coding(old))

    def test_a_stored_build_node_without_the_guess_reads_exactly_as_before(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("api", scope=("a.py",)), node("check", label="Re-verify the fix", depends_on=("api",), scope=("c.py",)),
        ], time.time())
        record["nodes"][1].pop("role_guess")
        self.assertTrue(dag_run.is_coding(record["nodes"][1]))
        self.assertEqual(exported(record), ["api", "check"])

    def test_the_guess_leaves_the_digest_alone_and_a_redefine_is_reused(self) -> None:
        definitions = [node("api", scope=("a.py",)),
                       node("check", label="Re-verify the fix", depends_on=("api",), scope=("c.py",))]
        record = dag_run.new_record(PARENT, "feat", "", "", definitions, time.time())
        bare = [{key: value for key, value in item.items() if key != "role_guess"} for item in record["nodes"]]
        self.assertEqual(record["digest"], dag_run.definition_digest(bare))
        named = dag_run.new_record(PARENT, "feat", "", "", [{**item, "role": "build"} for item in definitions],
                                   time.time())
        self.assertEqual(record["digest"], named["digest"])
        with homes() as home:
            slots_table(home)
            self.assertEqual(call(action="define", run="feat", nodes=definitions)["status"], "ok")
            # A record stored before the guess kept the node native: the same node, without the field.
            path = dag_run.record_path(home.omh, PARENT, "feat")
            stored_record = json.loads(path.read_text(encoding="utf-8"))
            stored_record["nodes"][1].pop("role_guess")
            path.write_text(json.dumps(stored_record), encoding="utf-8")
            again = call(action="define", run="feat", nodes=definitions)
        self.assertEqual((again["status"], again.get("reused")), ("ok", True))


class ReviewLintTests(unittest.TestCase):
    """`no_review_node`: a build node writes code and no node reviews it. Advice only.

    Mutation: name it for a one-node run, a docs-only scope or a run with a review node, or let it move the run's
    state or goal verdict.
    """

    def test_a_code_writing_run_with_no_review_node_is_linted_and_still_verified(self) -> None:
        for scope in (("src/api.py",), ("src/",), ("docs/api.md", "src/api.py"), ("src/docs_parser.py",),
                      ("src/docs",), ("/repo/docsite/app.py",), ("changelog.py",)):
            with self.subTest(scope=scope):
                record = dag_run.new_record(PARENT, "feat", "", "", [
                    node("api", scope=scope), node("check", depends_on=("api",), role="verify"),
                ], time.time())
                self.assertIn("no_review_node", record["lint"])
                settled(record, "api", "accepted")
                settled(record, "check", "accepted")
                self.assertEqual(finished(record), ("done", "verified", []))

    def test_no_finding_with_a_review_node_a_docs_only_scope_or_one_node(self) -> None:
        cases = {
            "review node": [node("api", scope=("src/api.py",)),
                            node("diff", label="Look over the diff", depends_on=("api",), role="review"),
                            node("check", depends_on=("api", "diff"), role="verify")],
            "docs only": [node("docs", scope=("docs/api.md", "README.rst", "NOTES.TXT")),
                          node("check", depends_on=("docs",), role="verify")],
            "docs directory": [node("docs", scope=("docs/", "docs", "./docs", "./docs/guide/setup.png")),
                               node("check", depends_on=("docs",), role="verify")],
            "absolute and worktree docs": [node("docs", scope=("/repo/docs/", "../wt/docs/x.md", "../wt/docs/img.png")),
                                           node("check", depends_on=("docs",), role="verify")],
            "extensionless docs": [node("docs", scope=("CHANGELOG", "README", "pkg/LICENSE")),
                                   node("check", depends_on=("docs",), role="verify")],
            "review guessed from a label": [node("api", scope=("src/api.py",)),
                                            node("diff", label="Review the diff", depends_on=("api",))],
            "one node": [node("api", scope=("src/api.py",))],
            "only checks write code": [node("base", scope=("base.py",), role="baseline"),
                                       node("check", depends_on=("base",), scope=("report.py",), role="verify")],
        }
        for name, definitions in cases.items():
            with self.subTest(case=name):
                record = dag_run.new_record(PARENT, "feat", "", "", definitions, time.time())
                self.assertNotIn("no_review_node", record["lint"])


class ReviewCategoryLintTests(unittest.TestCase):
    """`review_not_review_category:<id>`: a `role=review` node routed off the `review` category. Advice only.

    Mutation: name it for a build or verify node on `unspecified-high`, for a review node on `review`, or let it
    refuse the define or move the run's goal verdict.
    """

    def test_a_review_node_off_the_review_category_is_linted_and_the_run_still_verifies(self) -> None:
        with homes():
            result = call(action="define", run="feat", nodes=[
                node("api", category="unspecified-high", scope=("src/api.py",)),
                node("diff", category="unspecified-high", label="Code review", depends_on=("api",), role="review"),
                node("check", depends_on=("api", "diff"), role="verify"),
            ])
        self.assertEqual(result["status"], "ok", result)
        # Defined without goal criteria: the define reply adds that advice, and the stored record does not; the graph
        # (one build node, one review, one verify) could have run fast, which only the reply says.
        self.assertEqual(result["lint"],
                         ["review_not_review_category:diff", "no_review_focus:api", "no_goal_criteria", "fast_eligible"])
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("api", scope=("src/api.py",)),
            node("diff", category="unspecified-high", depends_on=("api",), role="review"),
            node("check", depends_on=("api", "diff"), role="verify"),
        ], time.time())
        for node_id in ("api", "diff", "check"):
            settled(record, node_id, "accepted")
        self.assertEqual(finished(record), ("done", "verified", []))

    def test_no_finding_for_build_or_verify_nodes_on_a_high_category_or_a_review_node_on_review(self) -> None:
        cases = {
            "build on unspecified-high": [node("api", category="unspecified-high", scope=("src/api.py",)),
                                          node("diff", category="review", depends_on=("api",), role="review"),
                                          node("check", depends_on=("api", "diff"), role="verify")],
            "judging verify on unspecified-high": [
                node("api", scope=("src/api.py",)),
                node("diff", category="review", depends_on=("api",), role="review"),
                node("check", category="unspecified-high", label="Independent verification",
                     depends_on=("api", "diff"), role="verify")],
            "review on review": [node("api", scope=("src/api.py",)),
                                 node("diff", category="review", label="Code review", depends_on=("api",),
                                      role="review"),
                                 node("check", depends_on=("api", "diff"), role="verify")],
        }
        for name, definitions in cases.items():
            with self.subTest(case=name):
                record = dag_run.new_record(PARENT, "feat", "", "", definitions, time.time())
                # The code-writing build node names no review focus: that advice only, no category finding.
                self.assertEqual(record["lint"], ["no_review_focus:api"])

    def test_a_review_only_guessed_from_a_label_or_a_stored_node_is_not_linted(self) -> None:
        """Only a declared `role=review` is asked to move: a role-less node whose label reads like a review runs as a
        build node, and a node stored before nodes carried a role (read through `guessed_role` on repair and extend)
        was never declared one."""
        with homes():
            result = call(action="define", run="feat", nodes=[
                node("fix", category="unspecified-high", label="Address review findings", scope=("src/api.py",)),
                node("check", depends_on=("fix",), role="verify"),
            ])
        self.assertEqual(result["status"], "ok", result)
        self.assertNotIn("review_not_review_category:fix", result["lint"])
        legacy = stored(node("diff", category="unspecified-high", label="Code review"))
        self.assertEqual(dag_run.node_role(legacy), "review")
        self.assertFalse(any(finding.startswith("review_not_review_category:") for finding in dag_run.lint([legacy])))

    def test_a_model_map_backend_with_no_review_option_drops_the_finding_from_the_reply(self) -> None:
        """Mutation: keep the finding when `review` has no option, or drop it when `review` has one."""
        def options(*rows: tuple[str, str, str]) -> str:
            lines = ["delegation:", "  backend: model_map", "  backends:", "    model_map:",
                     f"      default: {rows[-1][0]}", "      options:"]
            for name, model, effort in rows:
                lines += [f"        - name: {name}", f"          model: {model}", f"          reasoning_effort: {effort}"]
            return "\n".join(lines) + "\n"

        unserved = options(("sol", "openai/gpt-6.1-sol", "medium"), ("opus", "claude-opus-5-6", "medium"),
                           ("flash", "glm-5.3-flash", "low"))
        served = options(("sol", "openai/gpt-6.1-sol", "medium"), ("sol-x", "openai/gpt-6.1-sol", "xhigh"),
                         ("flash", "glm-5.3-flash", "low"))
        definitions = [node("api", scope=("src/api.py",)),
                       node("diff", category="unspecified-high", depends_on=("api",), role="review"),
                       node("check", depends_on=("api", "diff"), role="verify")]
        for name, config, shown in (("review unserved", unserved, False), ("review served", served, True)):
            with self.subTest(case=name), homes() as home:
                slots_table(home)
                (home.hermes / "config.yaml").write_text(config, encoding="utf-8")
                result = call(action="define", run="feat", nodes=definitions)
                self.assertEqual(result["status"], "ok", result)
                self.assertEqual("review_not_review_category:diff" in result["lint"], shown, result["lint"])
                self.assertIn("review_not_review_category:diff", record_of(home)["lint"])

    def test_a_model_map_backend_with_no_judgement_option_drops_no_judgement_node_from_the_reply(self) -> None:
        """Mutation: keep the finding when no option serves `ultrabrain`, or drop it when one does.

        An `architect` or `forensics` option alone does not keep it: the advice names `ultrabrain`, and an
        `ultrabrain` node with no matching option runs on the backend's default.
        """
        def options(*rows: tuple[str, str, str]) -> str:
            lines = ["delegation:", "  backend: model_map", "  backends:", "    model_map:",
                     f"      default: {rows[-1][0]}", "      options:"]
            for name, model, effort in rows:
                lines += [f"        - name: {name}", f"          model: {model}", f"          reasoning_effort: {effort}"]
            return "\n".join(lines) + "\n"

        # Astra at xhigh is on the `ultrabrain` chain; Kimi K3.1 Pro at xhigh is on `architect` and `forensics`
        # only, and Opus at medium serves only the ladder.
        unserved = options(("sol", "openai/gpt-6.1-sol", "medium"), ("opus", "claude-opus-5-6", "medium"),
                           ("flash", "glm-5.3-flash", "low"))
        architect_only = options(("sol", "openai/gpt-6.1-sol", "medium"), ("kimi-x", "kimi-k3.1-pro", "xhigh"),
                                 ("flash", "glm-5.3-flash", "low"))
        served = options(("sol", "openai/gpt-6.1-sol", "medium"), ("astra", "openai/gpt-6.3-astra", "xhigh"),
                         ("flash", "glm-5.3-flash", "low"))
        definitions = [node("api", scope=("src/api.py",)), node("ui", category="unspecified-low", scope=("src/ui.py",)),
                       node("diff", category="review", depends_on=("api", "ui"), role="review"),
                       node("check", category="unspecified-high", depends_on=("api", "ui", "diff"), role="verify")]
        for name, config, shown in (("judgement unserved", unserved, False),
                                    ("architect and forensics only", architect_only, False),
                                    ("ultrabrain served", served, True), ("default backend", "", True)):
            with self.subTest(case=name), homes() as home:
                slots_table(home)
                if config:
                    (home.hermes / "config.yaml").write_text(config, encoding="utf-8")
                result = call(action="define", run="feat", nodes=definitions)
                self.assertEqual(result["status"], "ok", result)
                self.assertEqual("no_judgement_node" in result["lint"], shown, result["lint"])
                self.assertIn("no_judgement_node", record_of(home)["lint"])

    def test_a_run_with_no_review_node_keeps_only_no_review_node(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("api", category="unspecified-high", scope=("src/api.py",)),
            node("check", category="unspecified-high", depends_on=("api",), role="verify"),
        ], time.time())
        self.assertEqual(record["lint"], ["no_review_node", "no_review_focus:api"])


class GoalVerdictTests(unittest.TestCase):
    def test_a_run_with_no_verify_node_is_done_and_unverified(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("api", scope=("a.py",)), node("ui", scope=("u.py",)),
        ], time.time())
        for node_id in ("api", "ui"):
            settled(record, node_id, "accepted")
        self.assertEqual(finished(record), ("done", "unverified", ["no_verification_node"]))
        lone = dag_run.new_record(PARENT, "lone", "", "", [node("api", scope=("a.py",))], time.time())
        settled(lone, "api", "accepted")
        self.assertEqual(finished(lone), ("done", "unverified", ["no_verification_node"]))

    def test_a_producer_no_verify_node_follows_leaves_the_goal_unverified(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("api", scope=("a.py",)), node("ui", scope=("u.py",)),
            node("check", depends_on=("api",), role="verify"),
        ], time.time())
        for node_id in ("api", "ui", "check"):
            settled(record, node_id, "accepted")
        self.assertEqual(finished(record), ("done", "unverified", ["verification_misses:ui"]))

    def test_a_verify_node_whose_handoff_was_not_checked_does_not_verify(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("api", scope=("a.py",)), node("check", depends_on=("api",), role="verify"),
        ], time.time())
        settled(record, "api", "accepted")
        settled(record, "check", "accepted", unread="docker terminal not up")
        self.assertEqual(finished(record), ("done", "unverified", ["handoff_not_checked:check"]))

    def test_every_producer_under_a_passing_verify_node_is_verified(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("base", role="baseline", scope=("base.txt",)), node("api", depends_on=("base",), scope=("a.py",)),
            node("ui", scope=("u.py",)), node("diff", depends_on=("api", "ui"), role="review"),
            node("check", depends_on=("diff",), role="verify"),
        ], time.time())
        for node_id in ("base", "api", "ui", "diff"):
            settled(record, node_id, "accepted")
        self.assertEqual(finished(record), ("running", "unverified",
                                           ["verification_open:check", "verification_misses:api,base,ui"]))
        settled(record, "check", "accepted")
        self.assertEqual(finished(record), ("done", "verified", []))

    def test_a_failed_verify_repaired_and_run_again_to_acceptance_is_verified(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("api", scope=("a.py",)), node("check", depends_on=("api",), role="verify"),
        ], time.time())
        settled(record, "api", "accepted")
        settled(record, "check", "failed")
        self.assertEqual(finished(record), ("needs_repair", "verify_failed", ["verify_failed:check"]))
        dag_run.repair(record, dag_run.derive(record, [], time.time()), "check",
                       [node("fix", depends_on=("api",), scope=("a.py",))], time.time())
        settled(record, "fix", "accepted")
        self.assertEqual(finished(record)[:2], ("running", "unverified"))
        settled(record, "check", "accepted")
        self.assertEqual(finished(record), ("done", "verified", []))

    def test_a_root_settled_again_after_a_group_for_its_members_failure_is_not_handed_out_again(self) -> None:
        # The subview run (2026-11-23): verify failed; its group's re-review failed, and that repair became the root's
        # second group. The root ran again once the second group passed and the parent settled it blocked. Counting
        # one more group than failures handed the root out again with no repair left: open 40 hours, no child.
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("api", scope=("a.py",)), node("verify", depends_on=("api",), role="verify"),
        ], time.time())
        settled(record, "api", "accepted")
        settled(record, "verify", "failed")
        dag_run.repair(record, dag_run.derive(record, [], time.time()), "verify", [
            node("fix1", depends_on=("api",), scope=("a.py",)), node("review2", depends_on=("fix1",), role="review")],
            time.time())
        settled(record, "fix1", "accepted")
        settled(record, "review2", "failed")
        dag_run.repair(record, dag_run.derive(record, [], time.time()), "review2", [
            node("fix2", depends_on=("fix1",), scope=("a.py",)), node("verify3", depends_on=("fix2",), role="verify")],
            time.time())
        self.assertEqual({item.get("answers") for item in record["nodes"] if item.get("repairs")}, {1})
        settled(record, "fix2", "accepted")
        settled(record, "verify3", "accepted")
        # The second group answers the root's first failure: the root runs again once.
        derived = dag_run.derive(record, [], time.time())
        self.assertEqual(derived["verify"]["state"], "ready")
        settled(record, "verify", "blocked")
        derived = dag_run.derive(record, [], time.time())
        self.assertEqual(derived["verify"]["state"], "blocked")
        self.assertEqual(dag_run.offerable(record, derived, time.time()), [])
        self.assertEqual(finished(record), ("stopped", "verify_failed", ["verify_failed:verify"]))

    def test_a_group_stored_without_its_answer_is_dated_by_when_it_went_out(self) -> None:
        # Records written before `repair` stamped ``answers`` (the subview and omher-term-parity runs on disk).
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("api", scope=("a.py",)), node("verify", depends_on=("api",), role="verify"),
        ], time.time())
        settled(record, "api", "accepted")
        settled(record, "verify", "failed")
        dag_run.repair(record, dag_run.derive(record, [], time.time()), "verify",
                       [node("fix1", depends_on=("api",), scope=("a.py",)), node("re1", depends_on=("fix1",),
                                                                                  role="review")], time.time())
        settled(record, "fix1", "accepted")
        settled(record, "re1", "failed")
        dag_run.repair(record, dag_run.derive(record, [], time.time()), "re1",
                       [node("fix2", depends_on=("fix1",), scope=("a.py",))], time.time())
        for item in record["nodes"]:
            item.pop("answers", None)
        settled(record, "fix2", "accepted")
        # Times as a real run has them, seconds apart: a coarse clock (Windows) can stamp these calls alike.
        nodes = {item["id"]: item for item in record["nodes"]}
        nodes["verify"]["attempts"][0]["settled_at"] = 100.0
        nodes["fix2"]["attempts"][0]["handed_out_at"] = 200.0
        self.assertEqual(dag_run.derive(record, [], time.time())["verify"]["state"], "ready")
        settled(record, "verify", "blocked")
        nodes["verify"]["attempts"][-1]["settled_at"] = 300.0
        self.assertEqual(finished(record)[0], "stopped")

    def test_a_verify_node_failing_past_its_repair_cycles_is_verify_failed(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("api", scope=("a.py",)), node("check", depends_on=("api",), role="verify"),
        ], time.time())
        settled(record, "api", "accepted")
        for cycle in range(1, dag_run.MAX_REPAIR_CYCLES + 1):
            settled(record, "check", "failed")
            dag_run.repair(record, dag_run.derive(record, [], time.time()), "check",
                           [node(f"fix{cycle}", depends_on=("api",), scope=("a.py",))], time.time())
            settled(record, f"fix{cycle}", "accepted")
        settled(record, "check", "blocked")
        self.assertEqual(finished(record), ("stopped", "verify_failed", ["verify_failed:check"]))

    def test_a_stored_run_without_roles_keeps_its_verification_node(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("api", scope=("a.py",)), node("verify", depends_on=("api",), label="Verify the feature"),
        ], time.time())
        for item in record["nodes"]:
            item.pop("role")
            item.pop("role_guess", None)
        settled(record, "api", "accepted")
        settled(record, "verify", "failed")
        dag_run.repair(record, dag_run.derive(record, [], time.time()), "verify",
                       [node("fix", depends_on=("api",), scope=("a.py",))], time.time())
        settled(record, "fix", "accepted")
        # A verification root runs again after its repair, as it did before nodes carried a role.
        self.assertEqual(dag_run.derive(record, [], time.time())["verify"]["state"], "ready")
        settled(record, "verify", "accepted")
        self.assertEqual(finished(record), ("done", "verified", []))

    def test_the_tool_says_the_verdict_and_asks_for_a_verify_node_while_rounds_are_left(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api", scope=("a.py",)), node("ui", scope=("u.py",))])
            handoff(home, "feat", "api")
            call(action="settle", run="feat", node="api", outcome="accepted")
            running = call(action="status", run="feat")
            handoff(home, "feat", "ui")
            done = call(action="settle", run="feat", node="ui", outcome="accepted")
            status = call(action="status", run="feat")
            self.assertNotIn("verdict", running)
            for result in (done, status):
                self.assertEqual((result["state"], result["verdict"], result["verdict_reasons"]),
                                 ("done", "unverified", ["no_verification_node"]))
                self.assertIn("role=verify", result["say"])
                self.assertIn("omh_dag action=extend", result["say"])
                self.assertIn("every producer (api, ui)", result["say"])
                self.assertNotIn("otherwise report the goal met", result["say"])
            extended = call(action="extend", run="feat", nodes=[
                node("check", depends_on=("api", "ui"), role="verify")])
            self.assertEqual(extended["status"], "ok", extended)
            handoff(home, "feat", "check")
            verified = call(action="settle", run="feat", node="check", outcome="accepted")
        self.assertEqual((verified["state"], verified["verdict"], verified["verdict_reasons"]), ("done", "verified", []))
        self.assertIn("report the goal met", verified["say"])

    def test_with_no_round_left_the_tool_says_to_report_the_goal_unverified(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api", scope=("a.py",))])
            handoff(home, "feat", "api")
            call(action="settle", run="feat", node="api", outcome="accepted")
            for round_number in range(dag_run.MAX_EXTEND_ROUNDS):
                extra = f"more{round_number}"
                call(action="extend", run="feat", nodes=[node(extra, depends_on=("api",))])
                handoff(home, "feat", extra)
                done = call(action="settle", run="feat", node=extra, outcome="accepted")
        self.assertEqual((done["state"], done["verdict"], done["extend_rounds_left"]), ("done", "unverified", 0))
        self.assertIn("Report the goal as unverified", done["say"])
        self.assertNotIn("action=extend", done["say"])

    def test_a_stopped_run_carries_its_verdict(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api", scope=("a.py",)),
                                                     node("check", depends_on=("api",), role="verify")])
            handoff(home, "feat", "api")
            call(action="settle", run="feat", node="api", outcome="accepted")
            for cycle in range(1, dag_run.MAX_REPAIR_CYCLES + 1):
                call(action="settle", run="feat", node="check", outcome="failed")
                call(action="repair", run="feat", node="check", nodes=[node(f"fix{cycle}", scope=("a.py",))])
                handoff(home, "feat", f"fix{cycle}")
                call(action="settle", run="feat", node=f"fix{cycle}", outcome="accepted")
            stopped = call(action="settle", run="feat", node="check", outcome="failed")
        self.assertEqual((stopped["state"], stopped["verdict"]), ("stopped", "verify_failed"))

    def test_a_checked_verify_node_added_by_extend_clears_an_unread_one(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("api", scope=("a.py",)), node("check", depends_on=("api",), role="verify"),
        ], time.time())
        settled(record, "api", "accepted")
        settled(record, "check", "accepted", unread="docker terminal not up")
        self.assertEqual(finished(record), ("done", "unverified", ["handoff_not_checked:check"]))
        dag_run.extend(record, dag_run.derive(record, [], time.time()),
                       [node("check2", depends_on=("api",), role="verify")], "", time.time())
        settled(record, "check2", "accepted")
        self.assertEqual(finished(record), ("done", "verified", []))
        # An unread verify node is named only where it alone follows a producer.
        other = dag_run.new_record(PARENT, "other", "", "", [
            node("api", scope=("a.py",)), node("ui", scope=("u.py",)),
            node("check", depends_on=("api",), role="verify"), node("check-ui", depends_on=("ui",), role="verify"),
        ], time.time())
        for node_id in ("api", "ui", "check"):
            settled(other, node_id, "accepted")
        settled(other, "check-ui", "accepted", unread="docker terminal not up")
        self.assertEqual(finished(other), ("done", "unverified", ["handoff_not_checked:check-ui"]))

    def test_a_superseded_verify_node_of_an_older_repair_group_does_not_fail_the_goal(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("api", scope=("a.py",)), node("check", depends_on=("api",), role="verify"),
        ], time.time())
        settled(record, "api", "failed")
        dag_run.repair(record, dag_run.derive(record, [], time.time()), "api", [
            node("fix1", scope=("a.py",)), node("vfix1", depends_on=("fix1",), role="verify")], time.time())
        settled(record, "fix1", "accepted")
        settled(record, "vfix1", "failed")
        dag_run.repair(record, dag_run.derive(record, [], time.time()), "vfix1",
                       [node("fix2", scope=("a.py",))], time.time())
        settled(record, "fix2", "accepted")
        derived = dag_run.derive(record, [], time.time())
        self.assertEqual((derived["vfix1"]["state"], derived["api"]["state"]), ("superseded", "repaired"))
        settled(record, "check", "accepted")
        self.assertEqual(finished(record), ("done", "verified", []))

    def test_a_repaired_producer_counts_through_its_repair_and_a_superseded_one_not_at_all(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("api", scope=("a.py",)), node("check", depends_on=("api",), role="verify"),
        ], time.time())
        settled(record, "api", "failed")
        dag_run.repair(record, dag_run.derive(record, [], time.time()), "api",
                       [node("api-fix", scope=("a.py",))], time.time())
        settled(record, "api-fix", "accepted")
        settled(record, "check", "accepted")
        self.assertEqual(finished(record), ("done", "verified", []))
        # A producer no verify node follows: its superseded first repair is not listed, its live one is.
        loose = dag_run.new_record(PARENT, "loose", "", "", [
            node("api", scope=("a.py",)), node("ui", scope=("u.py",)), node("check", depends_on=("ui",), role="verify"),
        ], time.time())
        settled(loose, "ui", "accepted")
        settled(loose, "check", "accepted")
        settled(loose, "api", "failed")
        dag_run.repair(loose, dag_run.derive(loose, [], time.time()), "api", [node("fix1", scope=("a.py",))],
                       time.time())
        settled(loose, "fix1", "failed")
        dag_run.repair(loose, dag_run.derive(loose, [], time.time()), "fix1", [node("fix2", scope=("a.py",))],
                       time.time())
        settled(loose, "fix2", "accepted")
        self.assertEqual(dag_run.derive(loose, [], time.time())["fix1"]["state"], "superseded")
        self.assertEqual(finished(loose), ("done", "unverified", ["verification_misses:api,fix2"]))

    def test_baseline_and_review_writers_are_work_a_verify_node_follows(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("base", role="baseline", scope=("base.txt",)), node("notes", role="review", scope=("notes.md",)),
            node("api", scope=("a.py",)), node("check", depends_on=("api",), role="verify"),
        ], time.time())
        for node_id in ("base", "notes", "api", "check"):
            settled(record, node_id, "accepted")
        self.assertEqual(finished(record), ("done", "unverified", ["verification_misses:base,notes"]))
        self.assertIn("verification_misses:base,notes", record["lint"])
        # The external owner still takes build nodes only.
        exportable = dag_run.new_record(PARENT, "x", "", "", [
            node("base", role="baseline", scope=("b.txt",)), node("api", scope=("a.py",))], time.time())
        self.assertEqual([unit["unit_id"] for unit in dag_tool.export_units(
            exportable, dag_run.derive(exportable, [], time.time()), "codex")], ["api"])

    def test_a_run_of_checks_alone_is_judged_by_its_checks(self) -> None:
        passed = dag_run.new_record(PARENT, "feat", "", "", [node("suite", role="verify")], time.time())
        settled(passed, "suite", "accepted")
        self.assertEqual(finished(passed), ("done", "verified", []))
        unread = dag_run.new_record(PARENT, "feat", "", "", [node("suite", role="verify")], time.time())
        settled(unread, "suite", "accepted", unread="docker terminal not up")
        self.assertEqual(finished(unread), ("done", "unverified", ["handoff_not_checked:suite"]))
        failed = dag_run.new_record(PARENT, "feat", "", "", [node("suite", role="verify")], time.time())
        settled(failed, "suite", "failed")
        self.assertEqual(finished(failed), ("needs_repair", "verify_failed", ["verify_failed:suite"]))

    def test_an_unread_check_in_a_run_of_checks_is_cleared_by_a_read_one(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [node("suite", role="verify")], time.time())
        settled(record, "suite", "accepted", unread="docker terminal not up")
        unread = json.loads(dag_tool._result("status", record, dag_run.derive(record, [], time.time()), None))
        self.assertEqual((unread["verdict"], unread["verdict_reasons"]), ("unverified", ["handoff_not_checked:suite"]))
        self.assertIn("that repeats the check and has its handoff read", unread["say"])
        self.assertNotIn("()", unread["say"])
        dag_run.extend(record, dag_run.derive(record, [], time.time()), [node("suite2", role="verify")], "",
                       time.time())
        settled(record, "suite2", "accepted")
        self.assertEqual(finished(record), ("done", "verified", []))
        # A run that built something names its producers, never an empty list.
        built = dag_run.new_record(PARENT, "built", "", "", [node("api", scope=("a.py",))], time.time())
        settled(built, "api", "accepted")
        said = json.loads(dag_tool._result("status", built, dag_run.derive(built, [], time.time()), None))["say"]
        self.assertIn("every producer (api)", said)
        self.assertNotIn("()", said)

    def test_a_run_that_built_nothing_is_unverified_and_not_sent_to_extend(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "", "", [
            node("survey", label="Survey the options"), node("summary", depends_on=("survey",)),
        ], time.time())
        for node_id in ("survey", "summary"):
            settled(record, node_id, "accepted")
        self.assertEqual(finished(record), ("done", "unverified", ["no_producers"]))
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("survey", label="Survey the options")])
            handoff(home, "feat", "survey")
            done = call(action="settle", run="feat", node="survey", outcome="accepted")
        self.assertEqual((done["state"], done["verdict"], done["verdict_reasons"]), ("done", "unverified", ["no_producers"]))
        self.assertIn("no declared producers or verification node", done["say"])
        self.assertNotIn("No node wrote files", done["say"])
        self.assertNotIn("extend", done["say"])

    def test_the_graph_names_a_verdict_only_for_a_finished_run(self) -> None:
        from omh.plugin_bundle.omh.delegation_graph import build_delegation_graph

        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api", scope=("a.py",)),
                                                     node("check", depends_on=("api",), role="verify")])
            handoff(home, "feat", "api")
            call(action="settle", run="feat", node="api", outcome="accepted")
            failed = call(action="settle", run="feat", node="check", outcome="failed")
            open_graph = build_delegation_graph(home.omh, home.hermes, PARENT)
            call(action="repair", run="feat", node="check", nodes=[node("fix", scope=("a.py",))])
            handoff(home, "feat", "fix")
            call(action="settle", run="feat", node="fix", outcome="accepted")
            handoff(home, "feat", "check")
            call(action="settle", run="feat", node="check", outcome="accepted")
            done_graph = build_delegation_graph(home.omh, home.hermes, PARENT)
        self.assertEqual(failed["state"], "needs_repair")
        self.assertNotIn("verdict", failed)
        self.assertFalse(open_graph["dag_open"])
        self.assertNotIn("dag_verdict", open_graph)
        self.assertEqual(done_graph["dag_verdict"], "verified")


ATTRIBUTION = "In the handoff, name for each failing check the producer whose declared write_scope holds its failing path"
LEFTOVERS = "The failed attempt's edits may still be on disk: if this is a git checkout, inspect `git status --short --"
EARLIER = "Files in your SCOPE may already carry earlier nodes' edits: if this is a git checkout, inspect `git status"
CLOSE = "` and `git diff HEAD` on the same paths"


def line_with(context: str, start: str) -> str:
    return next(line for line in context.splitlines() if line.startswith(start))


def verify_context(home, nodes: list[dict]) -> str:
    record = dag_run.new_record(PARENT, "feat", "Feature", "", nodes, time.time())
    return dag_run.task_for(record, record["nodes"][-1], home.omh, dag_run.derive(record, [], time.time()))["context"]


class VerifyAttributionAndRepairLeftoversTests(unittest.TestCase):
    """Worker guidance only: these pin the generated instruction, not live compliance."""

    def test_verify_task_maps_each_upstream_producer_to_its_declared_scope(self) -> None:
        with homes() as home:
            context = verify_context(home, [
                node("api", scope=("src/api.py",)), node("ui", scope=("src/ui/", "src/ui.py")),
                node("docs-probe", role="baseline"), node("elsewhere", scope=("other.py",)),
                node("verify", role="verify", depends_on=("api", "ui", "docs-probe")),
            ])
        line = line_with(context, ATTRIBUTION)
        self.assertIn("or `unattributed`: by declared scope, not proven cause.", line)
        self.assertTrue(line.endswith("Scopes: api: src/api.py; ui: src/ui.py, src/ui/"), line)
        self.assertNotIn("elsewhere", line)
        self.assertLess(context.index("Stay inside your SCOPE"), context.index(ATTRIBUTION))

    def test_a_producer_behind_another_verify_node_is_still_upstream(self) -> None:
        with homes() as home:
            context = verify_context(home, [
                node("api", scope=("src/api.py",)), node("mid", role="verify", depends_on=("api",)),
                node("verify", role="verify", depends_on=("mid",)),
            ])
        self.assertTrue(line_with(context, ATTRIBUTION).endswith("Scopes: api: src/api.py"))

    def test_the_scope_map_is_cut_on_whole_paths_and_producers(self) -> None:
        with homes() as home:
            long_scope = tuple(f"src/{'x' * 150}-{entry}.py" for entry in range(16))
            context = verify_context(home, [
                *[node(f"p{index}", scope=long_scope if index == 0 else (f"src/p{index}.py",)) for index in range(8)],
                node("verify", role="verify", depends_on=tuple(f"p{index}" for index in range(8))),
            ])
        scopes = line_with(context, ATTRIBUTION).split("Scopes: ", 1)[1]
        first, *rest = scopes.split("; ")
        paths = first.removeprefix("p0: ").split(" (+", 1)[0].split(", ")
        self.assertTrue(all(path in long_scope for path in paths), paths)
        self.assertTrue(first.endswith(f" (+{16 - len(paths)} more paths)"), first)
        self.assertLessEqual(len(first.split(" (+", 1)[0]), dag_run.SCOPE_MAP_CHARS)
        self.assertRegex(rest[-1], r"^\(\+\d+ more producers\)$")
        self.assertLessEqual(len("; ".join([first, *rest[:-1]])), dag_run.SCOPE_MAP_CHARS)

    def test_a_verify_node_with_no_producer_upstream_gets_no_map(self) -> None:
        with homes() as home:
            context = verify_context(home, [node("probe", role="baseline"),
                                            node("verify", role="verify", depends_on=("probe",))])
        self.assertNotIn(ATTRIBUTION, context)
        self.assertNotIn("Scopes:", context)

    def test_an_upstream_producers_repair_is_in_the_downstream_verify_map(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api", scope=("a.py",)),
                                                     node("verify", role="verify", depends_on=("api",))])
            call(action="settle", run="feat", node="api", outcome="failed", reason="red")
            call(action="repair", run="feat", node="api", nodes=[node("api-fix", scope=("b.py",))])
            handoff(home, "feat", "api-fix")
            ready = call(action="settle", run="feat", node="api-fix", outcome="accepted")
        line = line_with(calls_by_node(ready)["verify"]["context"], ATTRIBUTION)
        self.assertTrue(line.endswith("Scopes: api: a.py; api-fix: b.py"), line)

    def test_a_rerun_verify_maps_its_own_repair_which_is_told_its_scope_may_carry_earlier_edits(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api", scope=("a.py",)),
                                                     node("verify", role="verify", depends_on=("api",))])
            handoff(home, "feat", "api")
            call(action="settle", run="feat", node="api", outcome="accepted")
            call(action="settle", run="feat", node="verify", outcome="failed", reason="2 tests red")
            repaired = call(action="repair", run="feat", node="verify", nodes=[node("fix", scope=("b c.py",))])
            fix_context = calls_by_node(repaired)["fix"]["context"]
            handoff(home, "feat", "fix")
            rerun = calls_by_node(call(action="settle", run="feat", node="fix", outcome="accepted"))["verify"]
        # The failed verify node declared no scope: the repair is pointed at its own, worded for earlier nodes' edits.
        self.assertIn(EARLIER + " --short -- 'b c.py'" + CLOSE + " before editing; keep what is right, undo what is "
                      "wrong in your SCOPE.", fix_context)
        self.assertNotIn("The failed attempt's edits", fix_context)
        self.assertTrue(line_with(rerun["context"], ATTRIBUTION).endswith("Scopes: api: a.py; fix: b c.py"))
        self.assertNotIn("may still be on disk", rerun["context"])
        self.assertNotIn("may already carry", rerun["context"])

    def test_cycle_one_and_the_replan_cycle_both_carry_the_leftovers_line(self) -> None:
        with homes() as home:
            slots_table(home)
            original = call(action="define", run="feat", nodes=[node("api", scope=("src/api.py",))])
            call(action="settle", run="feat", node="api", outcome="failed", reason="tests red")
            first = call(action="repair", run="feat", node="api", nodes=[node("fix", scope=("src/fix.py",))])
            call(action="settle", run="feat", node="fix", outcome="failed", reason="still red")
            last = call(action="repair", run="feat", node="fix", nodes=[node("again", scope=("src/api.py",))])
        self.assertNotIn("git status", calls_by_node(original)["api"]["context"])
        first_context = calls_by_node(first)["fix"]["context"]
        self.assertIn(LEFTOVERS + " src/api.py" + CLOSE + " (or the files its handoff reported) before editing; "
                      "keep what is right, undo what is wrong in your SCOPE.", first_context)
        last_context = calls_by_node(last)["again"]["context"]
        self.assertIn(LEFTOVERS + " src/api.py src/fix.py" + CLOSE, last_context)
        # After the re-plan block, which keeps its own bound up to the handoff line.
        self.assertLess(last_context.index("Handoff:"), last_context.index(LEFTOVERS))
        self.assertLess(last_context.index("Stay inside your SCOPE"), last_context.index("Handoff:"))

    def test_a_scopeless_node_in_a_repair_group_gets_no_leftovers_line(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api", scope=("src/api.py",))])
            call(action="settle", run="feat", node="api", outcome="failed", reason="tests red")
            call(action="repair", run="feat", node="api", nodes=[
                node("fix", scope=("src/api.py",)), node("recheck", role="verify", depends_on=("fix",))])
            handoff(home, "feat", "fix")
            ready = call(action="settle", run="feat", node="fix", outcome="accepted")
        recheck = calls_by_node(ready)["recheck"]["context"]
        self.assertIn(ATTRIBUTION, recheck)
        self.assertNotIn("git status", recheck)
        self.assertNotIn("git diff", recheck)

    def test_the_leftover_paths_are_bounded_and_never_empty(self) -> None:
        with homes() as home:
            for width, shown in ((120, 2), (190, 1)):
                with self.subTest(width=width):
                    record = dag_run.new_record(PARENT, "feat", "Feature", "", [
                        node("api", scope=tuple(f"src/{'y' * width}-{entry:02}.py" for entry in range(16)))],
                        time.time())
                    record["nodes"].append({**record["nodes"][0], "id": "fix", "repairs": "api", "cycle": 1,
                                            "origin": "repair:api", "attempts": []})
                    record["repairs"] = {"api": [["fix"]]}
                    context = dag_run.task_for(record, record["nodes"][-1], home.omh,
                                               dag_run.derive(record, [], time.time()))["context"]
                    line = line_with(context, LEFTOVERS)
                    paths = line.split("`", 2)[1].removeprefix("git status --short -- ").split(" ")
                    self.assertEqual(len(paths), shown)
                    self.assertLessEqual(len(" ".join(paths)), dag_run.LEFTOVER_PATHS_CHARS)
                    self.assertIn(f"` (+{16 - shown} more paths) and `git diff HEAD` on the same paths", line)
            # A path whose quoting alone passes the bound is still named: the command never runs on the whole tree.
            record = dag_run.new_record(PARENT, "feat", "Feature", "", [node("api", scope=("'" * 100,))], time.time())
            record["nodes"].append({**record["nodes"][0], "id": "fix", "repairs": "api", "cycle": 1,
                                    "origin": "repair:api", "attempts": []})
            record["repairs"] = {"api": [["fix"]]}
            context = dag_run.task_for(record, record["nodes"][-1], home.omh,
                                       dag_run.derive(record, [], time.time()))["context"]
        command = line_with(context, LEFTOVERS).split("`", 2)[1]
        self.assertEqual(command, "git status --short -- " + shlex.quote("'" * 100))

    def test_a_node_that_neither_verifies_nor_repairs_reads_exactly_as_before(self) -> None:
        with homes() as home:
            record = dag_run.new_record(PARENT, "feat", "Feature", "", [
                node("api", scope=("src/api.py",)), node("ui", depends_on=("api",), scope=("src/ui.py",)),
                node("verify", role="verify", depends_on=("ui",)),
            ], time.time())
            derived = dag_run.derive(record, [], time.time())
            context = dag_run.task_for(record, record["nodes"][1], home.omh, derived)["context"]
            handoff_path = dag_run.node_handoff(record, home.omh, "ui")
            read_path = dag_run.node_handoff(record, home.omh, "api")
        # The run-wide head first (the same bytes for every sibling), then the node's own block.
        self.assertEqual(context, "\n".join([
            "Stay inside your SCOPE: other parts of this run work at the same time. If you cannot finish, "
            "say plainly that you are blocked and why; do not report blocked work as done.",
            "",
            PROMPT, "",
            f"Handoff: before you stop, write your report to {handoff_path}: what you did, the files you changed, "
            "what VERIFY showed, and anything still open. The parent reads that file and your final message.",
            dag_run.LONG_WAIT_LINE,
            f"Read first: {read_path}. A missing file means that part did not finish: stop and say so.",
            # A quick node can escalate (dag_run.ESCALATION_LADDER), so it carries the escalate line.
            "If the task turns on a judgement you cannot settle with confidence (a design choice, a root cause you "
            "cannot pin down), do not guess: before editing, write ESCALATE: <the question> and what you found into "
            "the handoff, and stop.",
            "Commit only your own SCOPE paths: stage them by name (`git add -- <paths>`), never `git add -A`, "
            "`git add .` or `git commit -a`, and never `git stash`; the index and stash are shared with the "
            "parallel parts.",
            "Other agents share this machine: run only the builds and tests you need at once, and before you stop, "
            "stop the background jobs you started and remove the temporary files you created.",
        ]))

    def test_a_writing_node_is_told_to_commit_only_its_own_scope_paths(self) -> None:
        with homes() as home:
            record = dag_run.new_record(PARENT, "feat", "Feature", "", [
                node("api", scope=("src/api.py",)), node("verify", role="verify", depends_on=("api",)),
            ], time.time())
            derived = dag_run.derive(record, [], time.time())
            build = dag_run.task_for(record, record["nodes"][0], home.omh, derived)["context"]
            check = dag_run.task_for(record, record["nodes"][1], home.omh, derived)["context"]
        line = ("Commit only your own SCOPE paths: stage them by name (`git add -- <paths>`), never `git add -A`, "
                "`git add .` or `git commit -a`, and never `git stash`; the index and stash are shared with the "
                "parallel parts.")
        self.assertIn(line, build)
        self.assertLess(len(line), 260)
        # Only some nodes get the line, so it ends the node block, after the run-wide head that leads with the scope rule.
        self.assertLess(build.index("Stay inside your SCOPE"), build.index(line))
        self.assertNotIn("Commit only your own SCOPE paths", check)


class RecordReplaceOnWindowsTests(unittest.TestCase):
    """Windows denies `os.replace` while another settle or ready has the run record open (WinError 5/32). The record's
    write takes the store's one jittered backoff, as the delivery ledger and `local_store` do; without it two runs of
    one conversation settling at once on Windows answered `dag_store_unavailable` (test_dag_fast_path's overlapping
    settles, seen on the Windows CI lane)."""

    def test_the_record_replace_goes_through_the_windows_backoff(self) -> None:
        import tempfile
        from omh.plugin_bundle.omh import awareness_delivery
        calls: list[object] = []

        def recording(operation):
            calls.append(operation)
            operation()

        with tempfile.TemporaryDirectory() as tmp, patch.object(dag_run, "_with_windows_retry", side_effect=recording):
            path = Path(tmp) / "run.json"
            dag_run.write_run(path, {"run": "r1"})
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"run": "r1"})
        self.assertEqual(len(calls), 1)
        self.assertIs(dag_run._with_windows_retry, awareness_delivery._with_windows_retry)

    def test_a_denied_replace_is_retried_on_windows_and_the_record_lands(self) -> None:
        import tempfile
        real = os.replace
        denied = [2]

        def flaky(src, dst):
            if denied[0]:
                denied[0] -= 1
                raise PermissionError(5, "Access is denied")
            return real(src, dst)

        from omh.plugin_bundle.omh import awareness_delivery
        # os.name is read by the backoff only (patching the module-wide os.name would break pathlib here)
        with tempfile.TemporaryDirectory() as tmp, patch.object(dag_run.os, "replace", flaky), \
                patch.object(awareness_delivery, "os", type("NtOs", (), {"name": "nt"})), \
                patch.object(awareness_delivery.time, "sleep"):
            path = Path(tmp) / "run.json"
            dag_run.write_run(path, {"run": "r2"})
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"run": "r2"})
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["run.json"])  # no temporary left behind
        self.assertEqual(denied[0], 0)


if __name__ == "__main__":
    unittest.main()


class DepthSpikeTests(unittest.TestCase):
    """Depth spike: checks required, inconclusive, fail-closed, typed reasons, ESCALATE read.

    Each test reaches its own assertion on the baseline too: what the baseline lacks is reached through the public
    tool or a stand-in that answers as the baseline behaves, so a red run fails for the stated reason."""

    NODES = [node("api", scope=("a.py",)), node("check", depends_on=("api",), role="verify")]

    def _run(self, criteria: list) -> dict:
        return dag_run.new_record(PARENT, "feat", "", "", [
            node("api", scope=("a.py",)), node("check", depends_on=("api",), role="verify"),
        ], time.time(), criteria=criteria)

    def test_a_criterion_without_check_is_a_teaching_deviation_by_default(self) -> None:
        record = self._run([{"id": "c1", "text": "the api answers"}])
        self.assertEqual(record["criteria"], [{"id": "c1", "text": "the api answers"}])
        found = [item for item in record["lint"] if item.startswith("deviation:check_missing:c1:")]
        self.assertEqual(len(found), 1)
        for part in ("has no check", "settles inconclusive", "until a check is added", "Fix:", '"check":',
                     '"waived":'):
            self.assertIn(part, found[0])
        self.assertNotIn("never verified", found[0])
        self.assertNotIn("strict_checks", record)

    def test_a_blank_waiver_is_invalid_input_without_claiming_strict_mode(self) -> None:
        with self.assertRaises(dag_run.DagRefusal) as caught:
            self._run([{"id": "c1", "text": "the api answers", "waived": " "}])
        self.assertEqual(caught.exception.reason, "invalid_criteria")
        # The diagnosis names the blank waiver; a tree that refuses any `waived` key says nothing of it.
        self.assertIn("c1: waived is one short line", caught.exception.say)
        self.assertNotIn("strict_checks", caught.exception.say)

    def test_strict_checks_refuses_a_criterion_without_check_unless_waived_with_a_reason(self) -> None:
        unchecked = [{"id": "c1", "text": "the api answers"}]
        with homes() as home:
            refused = call(action="define", run="feat", nodes=self.NODES, criteria=unchecked, strict_checks=True)
            self.assertEqual((refused["status"], refused.get("reason")), ("refused", "check_required"), refused)
            self.assertIn("Fix:", refused.get("say", "") + json.dumps(refused))
            bad = call(action="define", run="other", nodes=self.NODES, strict_checks="yes")
            self.assertEqual(bad.get("reason"), "invalid_strict_checks", bad)
            waived = [{"id": "c1", "text": "the api answers", "waived": "manual browser check only"}]
            self.assertEqual(call(action="define", run="feat", nodes=self.NODES, criteria=waived,
                                  strict_checks=True)["status"], "ok")
            self.assertIs(record_of(home).get("strict_checks"), True)

    def test_strict_mode_is_part_of_run_identity_on_reuse(self) -> None:
        waived = [{"id": "c1", "text": "the api answers", "check": "python -m unittest tests.test_api"}]
        answers = []  # both directions, compared once: one red record, not one per direction
        for first, second in ((False, True), (True, False)):
            with homes():
                defined = call(action="define", run="feat", nodes=self.NODES, criteria=waived, strict_checks=first)
                again = call(action="define", run="feat", nodes=self.NODES, criteria=waived, strict_checks=second)
                answers.append((first, second, defined["status"], again["status"], again.get("reason"),
                                bool(again.get("reused"))))
        self.assertEqual(answers, [(False, True, "ok", "refused", "run_exists", False),
                                   (True, False, "ok", "refused", "run_exists", False)])
        plain = self._run(waived)
        self.assertEqual(plain["digest"], dag_run.definition_digest(plain["nodes"], plain["criteria"]))

    def test_unobserved_criteria_make_the_verdict_inconclusive_never_verified(self) -> None:
        record = self._run([{"id": "c1", "text": "the api answers"}])
        settled(record, "api", "accepted")
        settled(record, "check", "accepted", unread="docker terminal not up")
        state, verdict, reasons = finished(record)
        self.assertEqual(verdict, "inconclusive")
        self.assertIn("criteria_unobserved:c1", reasons)

    def _settle_checked(self, observe) -> Exception:
        record = self._run([{"id": "c1", "text": "tests pass", "check": "python -m unittest"}])
        settled(record, "api", "accepted")
        now = time.time()
        target = next(item for item in record["nodes"] if item["id"] == "check")
        dag_run.hand_out(target, dag_run.derive(record, [], now)[target["id"]]["state"], now, token=True)
        token = dag_run.attempt_token(target)
        try:
            dag_run.settle(record, dag_run.derive(record, [], now), "check", "accepted", "", False,
                           read_handoff=lambda: (True, ""), now=now,
                           read_criteria=lambda: (True, "", [f"CRITERION c1 #{token}: met - ran it, 3 passed"]),
                           verify_observed_criteria=observe)
        except (dag_run.DagRefusal, RuntimeError) as caught:
            return caught
        self.fail("settle accepted a check the runner did not prove")

    def test_a_check_runner_error_fails_closed(self) -> None:
        def broken(record, node):
            raise RuntimeError("judge crashed")
        refusal = self._settle_checked(broken)
        self.assertEqual(getattr(refusal, "reason", repr(refusal)), "check_error")

    def test_a_failure_reason_outside_the_enum_is_typed(self) -> None:
        refusal = self._settle_checked(lambda record, node: ("it looked off to me", ["c1"], {}))
        self.assertEqual(refusal.reason, "criteria_evidence_invalid")
        self.assertIn(refusal.reason, getattr(dag_run, "FAILURE_REASONS", ()))

    def test_an_escalate_line_in_the_handoff_settles_the_node_escalated(self) -> None:
        escalation = getattr(dag_run, "handoff_escalation", lambda head: None)  # the baseline reads no ESCALATE
        signal = getattr(dag_run, "handoff_signal", lambda head: "")
        head = b"# Report\n- ESCALATE: Postgres or SQLite for the queue?\n```\nESCALATE: quoted\n```\n"
        self.assertEqual(escalation(head), "Postgres or SQLite for the queue?")
        self.assertIsNone(escalation(b"```\nESCALATE: quoted\n```\n"))
        record = dag_run.new_record(PARENT, "feat", "", "", [node("api", scope=("a.py",))], time.time())
        now = time.time()
        target = record["nodes"][0]
        dag_run.hand_out(target, dag_run.derive(record, [], now)["api"]["state"], now)
        happened = dag_run.settle(record, dag_run.derive(record, [], now), "api", "accepted", "", False,
                                  read_handoff=lambda: (True, signal(head)), now=now)
        self.assertEqual(happened, "escalated")
        self.assertEqual(target["attempts"][-1]["reason"], "Postgres or SQLite for the queue?")
        self.assertEqual(target["category"], "unspecified-low")

    def test_a_closed_example_fence_never_escalates_and_an_empty_marker_is_skipped(self) -> None:
        escalation = getattr(dag_run, "handoff_escalation", lambda head: None)
        signal = getattr(dag_run, "handoff_signal", lambda head: "")
        examples = (b"````markdown\n```\nESCALATE: sample?\n```\n````\n",
                    b"- ```text\n  ESCALATE: sample?\n  ```\n",
                    b"~~~~text\n~~~\nESCALATE: sample?\n~~~~\n",
                    # review3: a literal bullet inside the fence, a fence in a nested list item, a tilde in the info
                    b"```text\n- ```\nESCALATE: literal?\n```\n",
                    b"- 1. ```text\n     ESCALATE: nested?\n     ```\n",
                    b"~~~path~v2\nESCALATE: example?\n~~~\n")
        for example in examples:
            with self.subTest(example=example):
                self.assertIsNone(escalation(example))
                self.assertEqual(signal(example), "")
                record = dag_run.new_record(PARENT, "feat", "", "", [node("api", scope=("a.py",))], time.time())
                now = time.time()
                target = record["nodes"][0]
                dag_run.hand_out(target, dag_run.derive(record, [], now)["api"]["state"], now)
                happened = dag_run.settle(record, dag_run.derive(record, [], now), "api", "accepted", "", False,
                                          read_handoff=lambda: (True, signal(example)), now=now)
                self.assertEqual(happened, "accepted")
                self.assertEqual(target["category"], "quick")
        # Each block closes: a real line after it still escalates, and an empty marker is skipped. One comparison.
        self.assertEqual([escalation(example + b"ESCALATE: real?\n") for example in examples]
                         + [escalation(b"ESCALATE:\nESCALATE: real?\n")], ["real?"] * (len(examples) + 1))
