"""Bounded per-run DAG repair budgets, strategy change on stall, and post-exhaustion continuation (#3783)."""

from __future__ import annotations

import copy
import json
import time
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from _delegation_state import PARENT, homes, stop  # noqa: E402
from omh.plugin_bundle.omh import dag_pause, dag_run  # noqa: E402
from omh.plugin_bundle.omh.dag_open_run_nudge import (  # noqa: E402
    dag_followup,
    wake_needed,
    open_run_line,
    reset_open_run_nudge,
    waiting_run,
)
from omh.plugin_bundle.omh.delegation_ledger import observe_delegate_call  # noqa: E402
from omh.plugin_bundle.omh.tools import dag_tool  # noqa: E402
from omh.tui import dag_block  # noqa: E402
from test_dag_run_rules import calls_by_node, record_of  # noqa: E402
from test_dag_tool import STOPPING, ask_stop, call, child_started, choose, handoff, node, slots_table  # noqa: E402


def _prompt(detail: str) -> str:
    return (
        f"TASK: {detail}\n"
        "DELIVERABLE: updated implementation and test\n"
        "SCOPE: only declared files\n"
        "VERIFY: run targeted unit test\n"
        "STOP WHEN: verified"
    )


def _write_settings(home, **entries: object) -> None:
    lines = ["plugins:", "  entries:", "    omh:", "      settings:"]
    for key, value in entries.items():
        lines.append(f"        {key}: {value}")
    (home.hermes / "config.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _exhaust_verifier(
    home,
    *,
    run: str = "feat",
    max_repair_cycles: int | None = None,
    effective_cap: int | None = None,
    with_criteria: bool = True,
    with_independent_sibling: bool = False,
) -> dict:
    """Build a run where producer `api` passes and final `verify` exhausts its repair budget."""
    slots_table(home)
    nodes = [
        node("api", scope=("src/api.py",), prompt=_prompt("implement api endpoint SECRET_PROMPT_TOKEN_991")),
        node("verify", role="verify", depends_on=("api",), label="Verify feature", prompt=_prompt("check feature")),
    ]
    if with_independent_sibling:
        nodes.append(node("blocked-after", depends_on=("verify",), scope=("src/after.py",), prompt=_prompt("after verify")))
    kwargs: dict[str, object] = {"action": "define", "run": run, "goal": "ship feature", "nodes": nodes}
    if max_repair_cycles is not None:
        kwargs["max_repair_cycles"] = max_repair_cycles
    if with_criteria:
        kwargs["criteria"] = [
            {"id": "c1", "text": "api responds 200"},
            {"id": "c2", "text": "edge case passes"},
        ]
    call(**kwargs)
    handoff(home, run, "api", "PRIVATE_HANDOFF_SECRET_774\napi built")
    call(action="settle", run=run, node="api", outcome="accepted")

    cap = effective_cap if effective_cap is not None else (
        max_repair_cycles if max_repair_cycles is not None else dag_run.MAX_REPAIR_CYCLES)
    for cycle in range(1, cap + 1):
        rec = record_of(home, run)
        verify_node = next(item for item in rec["nodes"] if item["id"] == "verify")
        token = dag_run.attempt_token(verify_node)
        if with_criteria:
            handoff(
                home,
                run,
                "verify",
                f"PRIVATE_VERIFY_HANDOFF_SECRET_882\n"
                f"CRITERION c1 #{token}: met - curl 200\n"
                f"CRITERION c2 #{token}: unmet - assertion failed at cycle {cycle}",
            )
        call(action="settle", run=run, node="verify", outcome="failed", reason=f"c2 failed attempt {cycle}")
        repair_kwargs: dict[str, object] = {
            "action": "repair",
            "run": run,
            "node": "verify",
            "nodes": [
                node(
                    f"fix-{cycle}",
                    scope=(f"src/fix_{cycle}.py",),
                    depends_on=("api",),
                    prompt=_prompt(f"alternate fix approach {cycle}"),
                )
            ],
        }
        if cycle >= dag_run.REPLAN_CYCLE and (cap > dag_run.MAX_REPAIR_CYCLES or with_criteria):
            repair_kwargs["strategy"] = f"switch to strategy {cycle} isolating c2 failure"
        call(**repair_kwargs)
        handoff(home, run, f"fix-{cycle}")
        call(action="settle", run=run, node=f"fix-{cycle}", outcome="accepted")

    rec = record_of(home, run)
    verify_node = next(item for item in rec["nodes"] if item["id"] == "verify")
    token = dag_run.attempt_token(verify_node)
    if with_criteria:
        handoff(
            home,
            run,
            "verify",
            f"PRIVATE_VERIFY_HANDOFF_SECRET_882\n"
            f"CRITERION c1 #{token}: met - curl 200\n"
            f"CRITERION c2 #{token}: unmet - final failure after exhaustion",
        )
    return call(action="settle", run=run, node="verify", outcome="failed", reason="c2 still unmet after all repairs")


class ExtendedProducerRepairTests(unittest.TestCase):
    def _offer_two(self, home, evidence, *, independent=False):
        slots_table(home)
        if evidence == "fanout":
            choose(home, "codex")
        nodes = [node("api", scope=("api.py",))]
        if independent:
            nodes.append(node("other", scope=("other.py",)))
        if evidence == "parent":
            nodes.append(node("final", role="verify", depends_on=("api",), prompt=_prompt("verify")))
        call(action="define", run="job", max_repair_cycles=7, nodes=nodes, fast=evidence == "parent")
        for previous, current in (("api", "one"), ("one", "two")):
            call(action="settle", run="job", node=previous, outcome="failed", reason="broken")
            owner = "codex" if current == "two" and evidence == "fanout" else ""
            repair = node(current, scope=("api.py",), owner=owner, prompt=_prompt(current))
            if current == "two" and evidence == "parent":
                repair = node(current, role="verify", prompt=_prompt(current))
            result = call(action="repair", run="job", node=previous, strategy=f"strategy {current}", nodes=[repair])
            self.assertEqual(result["status"], "ok", result)

    def _two_repairs(self, home, *, evidence="failed"):
        self._offer_two(home, evidence)
        if evidence == "fanout":
            self.assertEqual(call(action="export", run="job", owner="codex")["status"], "ok")
        elif evidence not in ("missing", "parent"):
            target = "one" if evidence == "unrelated" else "two"
            child_started(home, "job", target, now=time.time() - (1 if evidence == "stale" else 0))
            if evidence == "result":
                self._sync_exit(home, time.time())
            elif evidence not in ("running", "late"):
                stop(home, f"child-{target}", "failed", now=time.time())
            else:
                ask_stop(home, "sa-two", STOPPING)  # it still runs: given up, not come back
        settled = call(action="settle", run="job", node="two", outcome="failed", reason="still broken")
        eligible = evidence in ("failed", "result", "parent", "fanout")
        self.assertEqual(settled["state"], "needs_repair" if eligible else "stopped")
        self.assertEqual(settled["stall"]["repair_budget"]["roots"]["api"]["left"], 5)
        if evidence == "late":
            stop(home, "child-two", "failed", now=time.time() + 1)
        return dag_run.record_path(home.omh, PARENT, "job")

    def _sync_exit(self, home, now):
        observe_delegate_call(
            {"tool_name": "delegate_task", "session_id": PARENT, "tool_call_id": "sync",
             "turn_id": "turn-3", "status": "ok", "duration_ms": 5000, **home.hooks(),
             "result": json.dumps({"results": [{"task_index": 0, "status": "completed",
                                                "exit_reason": "max_iterations", "truncated": True}]})},
            now=now,
        )

    def _third(self, *nodes, target="two"):
        return call(action="repair", run="job", node=target, strategy="third strategy", nodes=list(nodes))

    def test_settlement_survives_ledger_eviction_and_replacement(self):
        for started, returned, allowed in ((29, 31, False), (30, 33, False), (30, 31, True)):
            with self.subTest(started=started, returned=returned), homes() as home:
                with patch("time.time", return_value=30):
                    self._offer_two(home, "result")
                child_started(home, "job", "two", now=started)
                self._sync_exit(home, returned)
                with patch("time.time", return_value=32):
                    settled = call(action="settle", run="job", node="two", outcome="failed", reason="broken")
                self.assertEqual(settled["state"], "needs_repair" if allowed else "stopped")
                attempt = record_of(home, "job")["nodes"][-1]["attempts"][-1]
                self.assertTrue(attempt["child_exit"]["truncated"])
                later = {"dag": {"run": "job", "node": "two"}, "started_at": 35}
                with patch.object(dag_tool, "_children", return_value=[later] if allowed else []):
                    self.assertEqual(call(action="status", run="job")["state"], settled["state"])
                    result = self._third(node("three", prompt=_prompt("third")))
                if allowed:
                    self.assertEqual(result["status"], "ok", result)
                else:
                    self.assertEqual(result["status"], "refused", result)
                    self.assertEqual(result["reason"], "repair_evidence_missing", result)

    def test_status_wake_and_followup_offer_only_actionable_repairs(self):
        for evidence in ("failed", "missing"):
            with self.subTest(evidence=evidence), homes() as home:
                path = self._two_repairs(home, evidence=evidence)
                status = call(action="status", run="job")
                record = dag_run.read_run(path)
                now = time.time()
                wake = wake_needed(record, dag_run.derive(record, [], now), now)
                followup = dag_followup(session_id=PARENT, omh_home=str(home.omh),
                                        hermes_home=str(home.hermes), run="job")
                if evidence == "failed":
                    self.assertEqual(status["state"], "needs_repair")
                    self.assertIn("action=repair run=job node=two", status["say"])
                    self.assertEqual(wake, ("needs_repair", ["two"]))
                    self.assertIn("action=repair run=job node=two", followup[2])
                else:
                    self.assertEqual(status["state"], "stopped")
                    self.assertNotIn("action=repair", status["say"])
                    self.assertIn("repair_evidence_missing", status["say"])
                    self.assertFalse(status["continuation"]["available"])
                    self.assertEqual(status["stall"]["exhausted_roots"], [])
                    self.assertIsNone(wake)
                    self.assertIsNone(followup)
                    extended = call(action="extend", run="job", nodes=[node("extra")])
                    self.assertEqual(extended["reason"], "repair_evidence_missing")

    def test_missing_return_does_not_hide_independent_work(self):
        with homes() as home:
            self._offer_two(home, "missing", independent=True)
            result = call(action="settle", run="job", node="two", outcome="failed", reason="broken")
            self.assertEqual(result["state"], "running")
            call(action="settle", run="job", node="other", outcome="failed", reason="broken")
            status = call(action="status", run="job")
            self.assertIn("action=repair run=job node=other", status["say"])

    def test_requires_current_dispatch_and_return(self):
        for evidence in ("missing", "unrelated", "stale", "running", "late"):
            with self.subTest(evidence=evidence), homes() as home:
                path = self._two_repairs(home, evidence=evidence)
                before = path.read_bytes()
                result = self._third(node("three", scope=("api.py",), prompt=_prompt("third")))
                self.assertEqual(result["status"], "refused")
                self.assertEqual(result["reason"], "repair_evidence_missing")
                self.assertIn("two", result["say"])
                self.assertEqual(path.read_bytes(), before)

    def test_rejects_stale_root_and_scope_expansion_without_spending_cycle(self):
        with homes() as home:
            path = self._two_repairs(home)
            before = path.read_bytes()
            for target, scope in (("two", "other.py"), ("api", "api.py"), ("one", "api.py"),
                                  ("two", "*"), ("two", "**/*.py"), ("two", "../api.py"), ("two", ".")):
                with self.subTest(target=target, scope=scope):
                    result = self._third(node("three", scope=(scope,), prompt=_prompt("third")), target=target)
                    self.assertEqual(result["status"], "refused")
                    self.assertEqual(path.read_bytes(), before)
            result = self._third(node("three", scope=("api.py",)), node("extra", scope=("other.py",)))
            self.assertEqual(result["reason"], "repair_scope_expanded")
            self.assertEqual(path.read_bytes(), before)

    def test_rejected_mixed_scope_preserves_the_next_valid_retry(self):
        with homes() as home:
            path = self._two_repairs(home)
            before = path.read_bytes()
            result = self._third(node("three", scope=("api.py", "other.py"), prompt=_prompt("third")))
            self.assertEqual(result["reason"], "repair_scope_expanded")
            self.assertEqual(path.read_bytes(), before)
            result = self._third(node("three", scope=("api.py",), prompt=_prompt("third")))
            self.assertIn("three", calls_by_node(result))
            self.assertEqual(len(dag_run.read_run(path)["repairs"]["api"]), 3)

    def test_inherits_scope_before_dispatch_and_preserves_read_only(self):
        for omitted in (True, False):
            with self.subTest(omitted=omitted), homes() as home:
                path = self._two_repairs(home)
                writer = node("three", prompt=_prompt("third"))
                if omitted:
                    del writer["write_scope"]
                reader = dict(node("audit", role="review", depends_on=("three",)), read_only=True)
                result = self._third(writer, reader)
                self.assertIn("three", calls_by_node(result))
                saved = dag_run.read_run(path)
                self.assertEqual(len(saved["repairs"]["api"]), 3)
                writer, reader = saved["nodes"][-2:]
                self.assertEqual(writer["write_scope"], ["api.py"])
                self.assertTrue(reader["read_only"])
                self.assertEqual(reader["write_scope"], [])

    def test_synchronous_exit_without_stop_is_observed(self):
        with homes() as home:
            path = self._two_repairs(home, evidence="result")
            attempt = dag_run.read_run(path)["nodes"][-1]["attempts"][-1]
            self.assertTrue(attempt["child_exit"]["truncated"])
            result = self._third(node("three", scope=("api.py",), prompt=_prompt("third")))
            self.assertEqual(result["status"], "ok", result)

    def test_export_and_fast_parent_attempts_need_no_native_child(self):
        for lane in ("fanout", "parent"):
            with self.subTest(lane=lane), homes() as home:
                path = self._two_repairs(home, evidence=lane)
                self.assertEqual(dag_run.read_run(path)["nodes"][-1]["attempts"][-1]["lane"], lane)
                result = self._third(node("three", scope=("api.py",), prompt=_prompt("third")))
                self.assertEqual(result["status"], "ok", result)


class BoundedRepairBudgetTests(unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        reset_open_run_nudge()
        self.addCleanup(reset_open_run_nudge)

    def test_legacy_default_stops_at_two_repairs_and_keeps_digest_unchanged(self) -> None:
        with homes() as home:
            slots_table(home)
            nodes = [node("api", scope=("src/api.py",))]
            defined_default = call(action="define", run="legacy", nodes=nodes)
            defined_explicit_two = call(action="define", run="explicit2", max_repair_cycles=2, nodes=nodes)
            rec_default = record_of(home, "legacy")
            rec_two = record_of(home, "explicit2")
            self.assertNotIn("max_repair_cycles", rec_default)
            self.assertNotIn("max_repair_cycles", rec_two)
            self.assertNotIn("max_repair_cycles", defined_default)
            self.assertNotIn("max_repair_cycles", defined_explicit_two)
            self.assertEqual(rec_default["digest"], rec_two["digest"])
            self.assertEqual(rec_default["digest"], dag_run.definition_digest(rec_default["nodes"]))

            call(action="settle", run="legacy", node="api", outcome="failed", reason="e1")
            call(action="repair", run="legacy", node="api", nodes=[node("fix1", prompt=_prompt("try 1"))])
            call(action="settle", run="legacy", node="fix1", outcome="failed", reason="e2")
            call(action="repair", run="legacy", node="fix1", nodes=[node("fix2", prompt=_prompt("try 2"))])
            stopped = call(action="settle", run="legacy", node="fix2", outcome="failed", reason="e3")
            third = call(action="repair", run="legacy", node="fix2", nodes=[node("fix3", prompt=_prompt("try 3"))])
        self.assertEqual(stopped["state"], "stopped")
        self.assertEqual((third["status"], third["reason"]), ("refused", "repair_limit_reached"))

    def test_invalid_max_repair_cycles_rejected_and_digest_differs_on_opt_in(self) -> None:
        with homes() as home:
            slots_table(home)
            nodes = [node("api", scope=("src/api.py",))]
            for bad in (0, 1, 11, True, False, 2.5, "7"):
                refused = call(action="define", run="bad", max_repair_cycles=bad, nodes=nodes)
                self.assertEqual((refused["status"], refused["reason"]), ("refused", "invalid_max_repair_cycles"), bad)
            call(action="define", run="same", max_repair_cycles=7, nodes=nodes)
            mismatch = call(action="define", run="same", nodes=nodes)
        self.assertEqual((mismatch["status"], mismatch["reason"]), ("refused", "run_exists"))

    def test_explicit_seven_survives_reload_keeps_early_replan_and_refuses_eighth(self) -> None:
        with homes() as home:
            slots_table(home)
            defined = call(
                action="define",
                run="longjob",
                max_repair_cycles=7,
                nodes=[node("api", scope=("src/api.py",), prompt=_prompt("initial build"))],
            )
            self.assertEqual(defined.get("max_repair_cycles"), 7)
            path = dag_run.record_path(home.omh, PARENT, "longjob")
            reloaded = dag_run.read_run(path)
            self.assertIsNotNone(reloaded)
            self.assertEqual(reloaded["max_repair_cycles"], 7)

            current = "api"
            call(action="settle", run="longjob", node=current, outcome="failed", reason="root-failure-0")
            for cycle in range(1, 8):
                repair_args: dict[str, object] = {
                    "action": "repair",
                    "run": "longjob",
                    "node": current,
                    "nodes": [node(f"r{cycle}", prompt=_prompt(f"distinct approach number {cycle}"))],
                }
                if cycle >= dag_run.REPLAN_CYCLE:
                    repair_args["strategy"] = f"strategy-{cycle}: change algorithm family"
                res = call(**repair_args)
                self.assertEqual(res["status"], "ok", (cycle, res))
                context = calls_by_node(res)[f"r{cycle}"]["context"]
                if cycle == 1:
                    self.assertNotIn("Re-plan:", context)
                else:
                    self.assertIn("Re-plan:", context)
                    block = "Re-plan:" + context.split("Re-plan:", 1)[1].split("Handoff:", 1)[0]
                    self.assertLessEqual(len(block), 1200)
                    self.assertIn(f"Changed strategy: strategy-{cycle}", block)
                    if cycle < 7:
                        self.assertIn(f"repair cycle {cycle} of 7 for api", block)
                        self.assertIn(f"repair cycle {cycle} of 7", res["say"])
                    else:
                        self.assertIn("last repair cycle for api", block)
                        self.assertIn("last repair cycle", res["say"])
                    # Verify failures from cycle >= 2 are preserved (not sliced off at REPLAN_CYCLE - 1).
                    if cycle >= 3:
                        self.assertIn(f"r{cycle - 1}", block)
                        self.assertIn(f"cycle-failure-{cycle - 1}", block)
                current = f"r{cycle}"
                child_started(home, "longjob", current)
                stop(home, f"child-{current}", "failed", now=time.time())
                settled = call(action="settle", run="longjob", node=current, outcome="failed", reason=f"cycle-failure-{cycle}")
                expected_state = "stopped" if cycle == 7 else "needs_repair"
                self.assertEqual(settled["state"], expected_state)

            # Simulate reload from disk and verify 8th repair is refused.
            reset_open_run_nudge()
            reloaded_after = dag_run.read_run(path)
            self.assertIsNotNone(reloaded_after)
            self.assertEqual(reloaded_after["max_repair_cycles"], 7)
            status = call(action="status", run="longjob")
            self.assertEqual(status["state"], "stopped")
            self.assertEqual(status["max_repair_cycles"], 7)
            eighth = call(
                action="repair",
                run="longjob",
                node=current,
                strategy="strategy-8: should be refused",
                nodes=[node("r8", prompt=_prompt("eighth attempt"))],
            )
            self.assertEqual((eighth["status"], eighth["reason"]), ("refused", "repair_limit_reached"))
            self.assertIn("7 repair cycles", eighth["say"])

    def test_inline_repair_cap_never_silently_becomes_two(self) -> None:
        for value in (7, 99):
            with self.subTest(value=value), homes() as home:
                slots_table(home)
                (home.hermes / "config.yaml").write_text(
                    "plugins:\n  entries:\n    omh:\n"
                    f"      settings: {{dag_default_max_repair_cycles: {value}}}\n", encoding="utf-8")
                refused = call(action="define", run="bad", nodes=[node("api")])
                self.assertEqual(refused["status"], "refused")
                self.assertEqual(refused["reason"], "invalid_max_repair_cycles")
                self.assertIn("block", refused["say"])
                self.assertFalse(dag_run.record_path(home.omh, PARENT, "bad").exists())
                explicit = call(action="define", run="good", nodes=[node("api")], max_repair_cycles=6)
                self.assertEqual(explicit["max_repair_cycles"], 6)

    def test_profile_default_repair_cap_applies_when_define_omits_parameter(self) -> None:
        with homes() as home:
            slots_table(home)
            nodes = [node("api", scope=("src/api.py",))]
            call(action="define", run="unset", nodes=nodes)
            _write_settings(home, dag_default_max_repair_cycles=2)
            call(action="define", run="two", nodes=nodes)
            _write_settings(home, dag_default_max_repair_cycles=7)
            defined = call(action="define", run="seven", nodes=nodes)
            explicit = call(action="define", run="explicit5", max_repair_cycles=5, nodes=nodes)
            rec_unset = record_of(home, "unset")
            rec_two = record_of(home, "two")
            rec_seven = record_of(home, "seven")
            rec_five = record_of(home, "explicit5")
            self.assertNotIn("max_repair_cycles", rec_unset)
            self.assertNotIn("max_repair_cycles", rec_two)
            self.assertEqual(rec_unset["digest"], rec_two["digest"])
            self.assertEqual(rec_unset["digest"], dag_run.definition_digest(rec_unset["nodes"]))
            self.assertEqual(rec_seven["max_repair_cycles"], 7)
            self.assertEqual(defined.get("max_repair_cycles"), 7)
            self.assertEqual(rec_five["max_repair_cycles"], 5)
            self.assertEqual(explicit.get("max_repair_cycles"), 5)
            path = dag_run.record_path(home.omh, PARENT, "seven")
            self.assertEqual(dag_run.read_run(path)["max_repair_cycles"], 7)
            for bad in (1, 11, "broken"):
                _write_settings(home, dag_default_max_repair_cycles=bad)
                refused = call(action="define", run=f"bad-{bad}", nodes=nodes)
                self.assertEqual((refused["status"], refused["reason"]),
                                 ("refused", "invalid_max_repair_cycles"), bad)
        with homes() as home:
            _write_settings(home, dag_default_max_repair_cycles=7)
            final = _exhaust_verifier(home, run="default7", effective_cap=7)
            rec = record_of(home, "default7")
            self.assertEqual(rec["max_repair_cycles"], 7)
            self.assertEqual(final["state"], "stopped")
            self.assertEqual(len(rec["repairs"]["verify"]), 7)
            status = call(action="status", run="default7")
            self.assertEqual(status["max_repair_cycles"], 7)
            eighth = call(action="repair", run="default7", node="verify", strategy="switch again",
                          nodes=[node("fix-8", scope=("src/fix_8.py",), depends_on=("api",),
                                      prompt=_prompt("8th approach"))])
            self.assertEqual((eighth["status"], eighth["reason"]), ("refused", "repair_limit_reached"))


class StrategyChangeAndStallDiagnosticsTests(unittest.TestCase):
    def test_stall_diagnostics_surface_unresolved_criteria_and_producers_without_leaking_secrets(self) -> None:
        with homes() as home:
            stopped = _exhaust_verifier(home, run="diag", with_criteria=True)
            status = call(action="status", run="diag")
            raw_json = json.dumps(status)
        self.assertEqual(stopped["state"], "stopped")
        stall = status["stall"]
        self.assertEqual(stall["exhausted_roots"], ["verify"])
        self.assertEqual(stall["open_roots"], [])
        self.assertEqual(stall["unresolved_criteria"], [{"id": "c2", "status": "unmet"}])
        self.assertIn("api", stall["producer_dependencies"])
        self.assertEqual(stall["repair_budget"], {"cap": 2, "roots": {"verify": {"used": 2, "left": 0}}})
        # Privacy check: never expose raw prompts or private handoff contents in status.
        self.assertNotIn("SECRET_PROMPT_TOKEN_991", raw_json)
        self.assertNotIn("PRIVATE_HANDOFF_SECRET_774", raw_json)
        self.assertNotIn("PRIVATE_VERIFY_HANDOFF_SECRET_882", raw_json)

    def test_unchanged_strategy_without_progress_refused_and_changed_strategy_preserves_evidence(self) -> None:
        with homes() as home:
            slots_table(home)
            call(
                action="define",
                run="strat",
                max_repair_cycles=5,
                nodes=[node("api", scope=("src/api.py",), prompt=_prompt("initial api"))],
            )
            call(action="settle", run="strat", node="api", outcome="failed", reason="same error: timeout")
            same_prompt = _prompt("patch timeout with constant backoff")
            call(action="repair", run="strat", node="api", strategy="constant backoff", nodes=[node("fix1", prompt=same_prompt)])
            call(action="settle", run="strat", node="fix1", outcome="failed", reason="same error: timeout")

            # Repeating exact same nodes without progress is refused.
            dup_nodes = call(
                action="repair",
                run="strat",
                node="fix1",
                strategy="new label but identical nodes",
                nodes=[node("fix2", prompt=same_prompt)],
            )
            self.assertEqual((dup_nodes["status"], dup_nodes["reason"]), ("refused", "unchanged_repair_strategy"))

            # Repeating exact same strategy string is refused even with altered prompt.
            dup_strategy = call(
                action="repair",
                run="strat",
                node="fix1",
                strategy="Constant Backoff",
                nodes=[node("fix2", prompt=_prompt("slightly different wording"))],
            )
            self.assertEqual((dup_strategy["status"], dup_strategy["reason"]), ("refused", "unchanged_repair_strategy"))

            # Omitting strategy when stalled on extended budget is refused.
            missing_strategy = call(
                action="repair",
                run="strat",
                node="fix1",
                nodes=[node("fix2", prompt=_prompt("different approach without strategy"))],
            )
            self.assertEqual((missing_strategy["status"], missing_strategy["reason"]), ("refused", "unchanged_repair_strategy"))

            # A genuinely changed strategy and approach succeeds, retains prior evidence, and consumes budget.
            changed = call(
                action="repair",
                run="strat",
                node="fix1",
                strategy="switch to async streaming handler",
                nodes=[node("fix2", category="unspecified-high", prompt=_prompt("replace sync handler with async stream"))],
            )
            self.assertEqual(changed["status"], "ok")
            rec = record_of(home, "strat")
            self.assertEqual(len(rec["repairs"]["api"]), 2)
            self.assertEqual(dag_run.cycles_left(rec, "api"), 3)
            # Prior failed attempts remain untouched.
            api_node = next(n for n in rec["nodes"] if n["id"] == "api")
            fix1_node = next(n for n in rec["nodes"] if n["id"] == "fix1")
            self.assertEqual(api_node["attempts"][-1]["outcome"], "failed")
            self.assertEqual(fix1_node["attempts"][-1]["outcome"], "failed")

    def test_invalid_repair_edges_are_refused_before_strategy_comparison(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="edges", max_repair_cycles=5, nodes=[node("api")])
            call(action="settle", run="edges", node="api", outcome="failed")
            before = record_of(home, "edges")
            bad = call(action="repair", run="edges", node="api", nodes=[node("fix", depends_on=("fix",))])
            self.assertEqual(bad.get("reason"), "self_dependency", bad)
            self.assertEqual(record_of(home, "edges"), before)

    def test_renamed_reordered_repair_graph_does_not_buy_another_cycle(self) -> None:
        def pair(first: str, second: str, parent: str) -> list[dict]:
            return [node(first, depends_on=(parent,), prompt=_prompt("prepare input")),
                    node(second, depends_on=(first,), prompt=_prompt("transform input"))]

        with homes() as home:
            slots_table(home)
            call(action="define", run="chain", max_repair_cycles=5,
                 nodes=[node("left"), node("right"), node("api", depends_on=("left", "right"))])
            for parent in ("left", "right"):
                handoff(home, "chain", parent)
                call(action="settle", run="chain", node=parent, outcome="accepted")
            call(action="settle", run="chain", node="api", outcome="failed", reason="timeout")
            first = call(action="repair", run="chain", node="api", nodes=pair("a", "b", "left"))
            self.assertIn("a", calls_by_node(first))
            handoff(home, "chain", "a")
            call(action="settle", run="chain", node="a", outcome="accepted")
            call(action="settle", run="chain", node="b", outcome="failed", reason="timeout")
            repeated = call(action="repair", run="chain", node="b", strategy="new labels",
                            nodes=pair("a2", "b2", "left")[::-1])
            self.assertEqual(repeated.get("reason"), "unchanged_repair_strategy", repeated)
            self.assertEqual(record_of(home, "chain")["repairs"]["api"], [["a", "b"]])
            changed = call(action="repair", run="chain", node="b", strategy="use the other input",
                           nodes=pair("a2", "b2", "right"))
            self.assertIn("a2", calls_by_node(changed))

    def test_reworded_failure_cannot_substitute_for_progress(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="words", max_repair_cycles=5, nodes=[node("api")])
            call(action="settle", run="words", node="api", outcome="failed", reason="timeout")
            call(action="repair", run="words", node="api", nodes=[node("fix1")])
            call(action="settle", run="words", node="fix1", outcome="failed", reason="request timed out")
            second = call(action="repair", run="words", node="fix1",
                          nodes=[node("fix2", prompt=_prompt("different wording"))])
            self.assertEqual(second.get("reason"), "unchanged_repair_strategy", second)
            self.assertEqual(record_of(home, "words")["repairs"]["api"], [["fix1"]])

    def test_newly_met_criterion_counts_as_progress_at_the_first_replan(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="progress", max_repair_cycles=5,
                 nodes=[node("verify", role="verify")],
                 criteria=[{"id": "one", "text": "alpha"}, {"id": "two", "text": "beta"}])
            for cycle, status in [(1, "unmet"), (2, "met")]:
                token = dag_run.attempt_token(record_of(home, "progress")["nodes"][0])
                handoff(home, "progress", "verify", f"CRITERION one #{token}: {status} - alpha checked\n"
                        f"CRITERION two #{token}: unmet - beta missing")
                call(action="settle", run="progress", node="verify", outcome="failed", reason="still missing")
                repair = call(action="repair", run="progress", node="verify",
                              nodes=[node(f"fix{cycle}", prompt=_prompt(f"address gap {cycle}"))])
                self.assertIn(f"fix{cycle}", calls_by_node(repair), repair)
                if cycle == 1:
                    handoff(home, "progress", "fix1")
                    call(action="settle", run="progress", node="fix1", outcome="accepted")

    def test_observed_interruption_permits_retrying_same_approach(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="cut", max_repair_cycles=5, nodes=[node("api")])
            call(action="settle", run="cut", node="api", outcome="failed")
            call(action="repair", run="cut", node="api", nodes=[node("fix1")])
            child_started(home, "cut", "fix1")
            stop(home, "child-fix1", "interrupted", now=time.time())
            call(action="settle", run="cut", node="fix1", outcome="blocked")
            second = call(action="repair", run="cut", node="fix1", nodes=[node("fix2")])
            self.assertIn("fix2", calls_by_node(second), second)

    def test_provider_cut_does_not_mask_a_failed_peer_in_the_same_group(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="mixed", max_repair_cycles=5, nodes=[node("api")])
            call(action="settle", run="mixed", node="api", outcome="failed")
            call(action="repair", run="mixed", node="api", nodes=[node("a"), node("b")])
            call(action="settle", run="mixed", node="a", outcome="failed", reason="test failure")
            for _ in range(2):
                call(action="settle", run="mixed", node="b", outcome="failed", provider_error=True)
            result = call(action="repair", run="mixed", node="b", nodes=[node("c"), node("d")])
            self.assertEqual(result.get("reason"), "unchanged_repair_strategy", result)

    def test_provider_error_infrastructure_cut_still_permits_retrying_same_approach(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="infra", max_repair_cycles=5, nodes=[node("api", prompt=_prompt("build api"))])
            call(action="settle", run="infra", node="api", outcome="failed", provider_error=True, reason="HTTP 400")
            call(action="settle", run="infra", node="api", outcome="failed", provider_error=True, reason="HTTP 400 again")
            same_prompt = _prompt("same repair prompt")
            call(action="repair", run="infra", node="api", nodes=[node("fix1", prompt=same_prompt)])
            call(action="settle", run="infra", node="fix1", outcome="failed", provider_error=True, reason="HTTP 503")
            call(action="settle", run="infra", node="fix1", outcome="failed", provider_error=True, reason="HTTP 503 again")
            retry_same = call(action="repair", run="infra", node="fix1", nodes=[node("fix2", prompt=same_prompt)])
        self.assertEqual(retry_same["status"], "ok")


class PostExhaustionContinuationTests(unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        reset_open_run_nudge()
        self.addCleanup(reset_open_run_nudge)

    def test_rejected_continuation_never_mutates_the_run(self) -> None:
        with homes() as home:
            _exhaust_verifier(home)
            record = record_of(home)
            derived = dag_run.derive(record, [], time.time())
            for expected, proposal in [
                ("unknown_dependency", node("missing", depends_on=("unknown",))),
                ("self_dependency", node("self", depends_on=("self",))),
                ("extend_depends_on_open_node", node("blocked", depends_on=("verify",))),
                ("write_scope_overlap", node("edit", scope=("src/",), depends_on=("api",))),
                ("write_scope_overlap", node("rewrite", scope=("./src/api.py",), depends_on=("api",))),
                ("write_scope_overlap", node("repeat", scope=("src/fix_1.py",), depends_on=("fix-1",))),
            ]:
                with self.subTest(proposal=proposal["id"]):
                    candidate = copy.deepcopy(record)
                    with self.assertRaises(dag_run.DagRefusal) as exc:
                        dag_run.extend(candidate, derived, [proposal], None, time.time())
                    self.assertEqual(exc.exception.reason, expected)
                    self.assertEqual(candidate, record)

    def test_continuation_repair_cannot_reopen_previous_scopes(self) -> None:
        with homes() as home:
            _exhaust_verifier(home)
            continued = call(action="extend", run="feat", nodes=[node("guide", scope=("docs/",))])
            self.assertIn("guide", calls_by_node(continued))
            call(action="settle", run="feat", node="guide", outcome="failed")
            refused = call(action="repair", run="feat", node="guide",
                           nodes=[node("edit", depends_on=("api",), scope=("src/api.py",))])
            self.assertEqual(refused.get("reason"), "write_scope_overlap", refused)
            repaired = call(action="repair", run="feat", node="guide",
                            nodes=[node("edit", depends_on=("api",), scope=("docs/guide.md",))])
            self.assertIn("edit", calls_by_node(repaired), repaired)

    def test_independent_unattempted_work_proceeds_once_and_failed_verdict_persists(self) -> None:
        with homes() as home:
            stopped = _exhaust_verifier(home, run="cont", with_criteria=True, with_independent_sibling=True)
            self.assertEqual(stopped["state"], "stopped")
            self.assertEqual(stopped["verdict"], "verify_failed")
            self.assertTrue(stopped["continuation"]["available"])
            self.assertEqual(stopped["continuation"]["remaining"], 1)

            # Exhausted root remains terminal (#3241): repair refused and ready never re-offers verify.
            reopen = call(action="repair", run="cont", node="verify", nodes=[node("vfix", prompt=_prompt("try again"))])
            self.assertEqual((reopen["status"], reopen["reason"]), ("refused", "repair_limit_reached"))
            ready_check = call(action="ready", run="cont")
            self.assertEqual(ready_check["calls"], [])

            # Dependent work on blocked/failed verify is refused.
            dep_refused = call(
                action="extend",
                run="cont",
                nodes=[node("dep-on-verify", depends_on=("verify",), scope=("src/new.py",), prompt=_prompt("needs verify"))],
            )
            self.assertEqual((dep_refused["status"], dep_refused["reason"]), ("refused", "extend_depends_on_open_node"))

            # Scope overlap with blocked sibling or exhausted repair is refused.
            scope_refused = call(
                action="extend",
                run="cont",
                nodes=[node("clash", scope=("src/after.py",), prompt=_prompt("touches blocked sibling scope"))],
            )
            self.assertEqual((scope_refused["status"], scope_refused["reason"]), ("refused", "write_scope_overlap"))

            # A distinct scope is genuinely new work, even with a similar prompt.
            distinct = call(action="extend", run="cont", nodes=[
                node("repeat-fix", scope=("src/other_only.py",), depends_on=("api",),
                     prompt=_prompt("alternate fix approach 1")),
            ])
            self.assertIn("repeat-fix", calls_by_node(distinct), distinct)

        # Clean run: verify exact-repeat refusal, single independent continuation, TUI block, and verdict preservation.
        with homes() as home:
            _exhaust_verifier(home, run="cont2", with_criteria=True, with_independent_sibling=True)
            repeat_exact = call(
                action="extend",
                run="cont2",
                nodes=[node("repeat-verify", role="verify", depends_on=("api",), prompt=_prompt("check feature"))],
            )
            self.assertEqual((repeat_exact["status"], repeat_exact["reason"]), ("refused", "continuation_repeats_attempted_work"))

            cont_res = call(
                action="extend",
                run="cont2",
                nodes=[node("indep-docs", scope=("docs/notes.md",), depends_on=("api",), prompt=_prompt("write independent release notes"))],
            )
            self.assertEqual(cont_res["status"], "ok")
            self.assertEqual(cont_res["state"], "running")
            self.assertIn("indep-docs", calls_by_node(cont_res))
            self.assertEqual(cont_res["settled"]["continuation_round"], 1)
            self.assertEqual(cont_res["settled"]["extend_nodes"], ["indep-docs"])
            # TUI dag_block renders the continuation extend moment seamlessly.
            moment = dag_block.moment({"name": "omh_dag", "result": json.dumps(cont_res)}, set())
            self.assertEqual(moment, ("extend · +1 node", "cont2", ["indep-docs"]))

            # Complete the independent continuation work.
            handoff(home, "cont2", "indep-docs")
            after = call(action="settle", run="cont2", node="indep-docs", outcome="accepted")
            self.assertEqual(after["state"], "stopped")
            # Failed criteria and failed verifier still prevent a verified verdict; blocked sibling stays waiting.
            self.assertEqual(after["verdict"], "verify_failed")
            node_states = {row["id"]: row["state"] for row in after["nodes"]}
            self.assertEqual(node_states["verify"], "failed")
            self.assertEqual(node_states["blocked-after"], "held")
            self.assertEqual(node_states["indep-docs"], "accepted")
            self.assertFalse(after["continuation"]["available"])
            self.assertEqual(after["continuation"]["reason"], "continuation_limit_reached")

            # A second continuation round is refused with an actionable reason.
            second = call(
                action="extend",
                run="cont2",
                nodes=[node("indep-2", scope=("docs/more.md",), prompt=_prompt("second independent task"))],
            )
            self.assertEqual((second["status"], second["reason"]), ("refused", "continuation_limit_reached"))
            self.assertIn("continuation round", second["say"])

    def test_available_continuation_is_distinct_from_actual_dispatch(self) -> None:
        with homes() as home:
            _exhaust_verifier(home, run="avail", with_criteria=True)
            before_count = len(record_of(home, "avail")["nodes"])
            now = time.time()

            status = call(action="status", run="avail")
            self.assertEqual(status["state"], "stopped")
            self.assertTrue(status["continuation"]["available"])
            self.assertNotIn("calls", status)

            # Automatic continuation hooks must NOT auto-dispatch a stopped run even when continuation is available.
            self.assertIsNone(waiting_run(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes), now=now))
            self.assertEqual(open_run_line(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes), now=now), "")
            ready = call(action="ready", run="avail")
            self.assertEqual(ready["calls"], [])
            self.assertEqual(len(record_of(home, "avail")["nodes"]), before_count)

            # Only an explicit parent `extend` call dispatches the continuation node.
            dispatched = call(
                action="extend",
                run="avail",
                nodes=[node("indep", scope=("docs/out.md",), prompt=_prompt("independent doc update"))],
            )
            self.assertEqual(dispatched["status"], "ok")
            self.assertIn("indep", calls_by_node(dispatched))
            self.assertEqual(len(record_of(home, "avail")["nodes"]), before_count + 1)

    def test_pause_cancel_and_spend_limits_block_continuation_including_after_restart(self) -> None:
        # 1. Pause blocks continuation across restart.
        with homes() as home:
            _exhaust_verifier(home, run="paused-run", with_criteria=True)
            path = dag_run.record_path(home.omh, PARENT, "paused-run")
            rec = dag_run.read_run(path)
            assert rec is not None
            rec["paused_at"] = time.time()
            dag_run.write_run(path, rec)

            reset_open_run_nudge()
            status = call(action="status", run="paused-run")
            self.assertEqual(status["state"], "paused")
            self.assertFalse(status["continuation"]["available"])
            self.assertEqual(status["continuation"]["reason"], "run_paused")
            refused = call(action="extend", run="paused-run", nodes=[node("indep", scope=("docs/a.md",), prompt=_prompt("x"))])
            self.assertEqual((refused["status"], refused["reason"]), ("refused", "run_paused"))
            self.assertIsNone(waiting_run(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes)))

        # 2. Pause via real dag_pause.pause_run while active blocks later extend across restart.
        with homes() as home:
            slots_table(home)
            call(action="define", run="p2", nodes=[node("a", scope=("src/a.py",))])
            paused = dag_pause.pause_run(home.omh, home.hermes, PARENT, "p2", now=time.time())
            self.assertEqual(paused["status"], "paused")
            reset_open_run_nudge()
            refused = call(action="extend", run="p2", nodes=[node("b", scope=("src/b.py",), prompt=_prompt("b"))])
            self.assertEqual((refused["status"], refused["reason"]), ("refused", "run_paused"))

        # 3. Cancellation blocks continuation across restart.
        with homes() as home:
            _exhaust_verifier(home, run="cancelled-run", with_criteria=True)
            call(action="cancel", run="cancelled-run")
            reset_open_run_nudge()
            status = call(action="status", run="cancelled-run")
            self.assertEqual(status["state"], "cancelled")
            self.assertFalse(status["continuation"]["available"])
            self.assertEqual(status["continuation"]["reason"], "run_cancelled")
            refused = call(action="extend", run="cancelled-run", nodes=[node("indep", scope=("docs/a.md",), prompt=_prompt("x"))])
            self.assertEqual((refused["status"], refused["reason"]), ("refused", "run_cancelled"))
            self.assertIsNone(waiting_run(session_id=PARENT, omh_home=str(home.omh), hermes_home=str(home.hermes)))

        # 4. Oneshot child spend budget blocks continuation across restart.
        with homes() as home:
            _exhaust_verifier(home, run="oneshot-run", with_criteria=True)
            reset_open_run_nudge()
            exhausted_budget = {"limit": 4, "spent": 4, "remaining": 0}
            with patch.object(dag_tool, "oneshot_budget", return_value=exhausted_budget):
                status = call(action="status", run="oneshot-run")
                self.assertFalse(status["continuation"]["available"])
                self.assertEqual(status["continuation"]["reason"], "oneshot_budget_exhausted")
                refused = call(action="extend", run="oneshot-run", nodes=[node("indep", scope=("docs/a.md",), prompt=_prompt("x"))])
                self.assertEqual((refused["status"], refused["reason"]), ("refused", "oneshot_budget_exhausted"))

        # 5. Configured USD spend limit blocks continuation across restart.
        with homes() as home:
            _exhaust_verifier(home, run="usd-run", with_criteria=True)
            _write_settings(home, dag_max_spend_usd=0.50)
            reset_open_run_nudge()
            fake_usage = {"children": 3, "children_unrecorded": 0, "priced": 3, "input": 1000, "output": 500,
                          "cache_read": 0, "cache_write": 0, "cost_usd": 0.75}
            with patch.object(dag_tool, "closing_usage", return_value=fake_usage):
                status = call(action="status", run="usd-run")
                self.assertFalse(status["continuation"]["available"])
                self.assertEqual(status["continuation"]["reason"], "spend_limit_reached")
                self.assertIn("spend_limit_reached", status["say"])
                refused = call(action="extend", run="usd-run", nodes=[node("indep", scope=("docs/a.md",), prompt=_prompt("x"))])
                self.assertEqual((refused["status"], refused["reason"]), ("refused", "spend_limit_reached"))

        # 6. Unadmitted external owner is refused on continuation (no authority expansion).
        with homes() as home:
            _exhaust_verifier(home, run="auth-run", with_criteria=True)
            refused = call(
                action="extend",
                run="auth-run",
                nodes=[node("indep", scope=("docs/a.md",), owner="nonexistent-owner", prompt=_prompt("x"))],
            )
            self.assertEqual((refused["status"], refused["reason"]), ("refused", "invalid_owner"))


if __name__ == "__main__":
    unittest.main()
