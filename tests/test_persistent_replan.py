"""Exercise a persistent objective's successor through the actual DAG store, tool and evidence reader."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
import time
import unittest
from unittest.mock import patch

import _load_local_omh  # noqa: F401

from _delegation_state import PARENT, homes, stop  # noqa: E402
from omh.plugin_bundle.omh import (  # noqa: E402
    dag_pause, dag_run, persistent_evidence, persistent_progress, persistent_replan,
)
from omh.plugin_bundle.omh.tools import dag_tool  # noqa: E402
from test_dag_repair_budget_and_continuation import _exhaust_verifier, _write_settings  # noqa: E402
from test_dag_run_rules import calls_by_node, record_of  # noqa: E402
from test_dag_tool import call, child_started, handoff, node  # noqa: E402


class PersistentReplan(unittest.TestCase):
    def setUp(self):
        self.home = self.enterContext(homes())
        self.assertEqual(_exhaust_verifier(self.home)["state"], "stopped")
        self.original = record_of(self.home)

    def create(self, prior="feat", *, run="next", session=PARENT, attempt=1, **kwargs):
        return persistent_replan.create(self.home.hermes, self.home.omh, session, prior,
                                        run=run, attempt=attempt, now=time.time(), **kwargs)

    def plan(self, source, **kwargs):
        now = time.time()
        return persistent_replan.plan(source, dag_run.derive(source, [], now), run="next",
                                      session=PARENT, now=now, attempt=1, **kwargs)

    def refused(self, reason, fn, *args, **kwargs):
        with self.assertRaises(dag_run.DagRefusal) as raised:
            fn(*args, **kwargs)
        self.assertEqual(raised.exception.reason, reason)

    def settle(self, name, *, outcome="accepted", review_child=True, criteria=()):
        if review_child:
            child_started(self.home, "next", name)
            stop(self.home, f"child-{name}", now=time.time())
        if criteria:
            check = next(n for n in record_of(self.home, "next")["nodes"] if n["id"] == name)
            token = dag_run.attempt_token(check)
            evidence = [f"CRITERION c{i} #{token}: {status} - observed case {i}"
                        for i, status in enumerate(criteria, start=1)]
            handoff(self.home, "next", name, "\n".join(evidence))
        else:
            handoff(self.home, "next", name)
        return call(action="settle", run="next", node=name, outcome=outcome, reason="recorded check")

    def advance_to_verify(self, *, review_child=True):
        result = call(action="ready", run="next")
        for name in ("isolate", "resolve", "review"):
            self.assertEqual(list(calls_by_node(result)), [name], result)
            result = self.settle(name, review_child=name != "review" or review_child)
        self.assertEqual(list(calls_by_node(result)), ["verify"])

    def test_unmet_outcomes_only_and_fresh_review_and_checks_before_completion(self):
        new = self.create()
        self.assertEqual(record_of(self.home), self.original)
        self.assertEqual(record_of(self.home, "next"), new)
        self.assertEqual(new["persistent_replan"]["unresolved"], ["c2"])
        self.assertEqual(new["criteria"], self.original["criteria"])
        self.assertEqual(new["goal"], self.original["goal"])
        self.assertFalse(any(n["attempts"] for n in new["nodes"]))
        self.assertEqual([n["id"] for n in new["nodes"]], ["isolate", "resolve", "review", "verify"])
        self.assertEqual(new["nodes"][1]["write_scope"], ["src/api.py", "src/fix_1.py", "src/fix_2.py"])
        self.assertIn("only c2", new["nodes"][1]["prompt"])
        self.assertTrue(all(n.get("read_only") for n in new["nodes"] if n["id"] != "resolve"))
        self.assertNotIn("SECRET", json.dumps(new))
        self.assertEqual(self.create(), new)
        self.advance_to_verify()
        # The previously working outcome still has to pass after the new correction.
        rejected = self.settle("verify", criteria=("unmet", "met"))
        self.assertEqual(rejected["reason"], "criteria_unmet")
        result = self.settle("verify", review_child=False, criteria=("met", "met"))
        self.assertEqual((result["state"], result["verdict"]), ("done", "verified"))
        decision = persistent_evidence.assess(self.home.hermes, self.home.omh, PARENT,
                                              ["next"], time.time(), new["defined_at"])
        self.assertEqual(decision[0], "verified")
        self.assertEqual(self.create(), record_of(self.home, "next"))

    def test_unstarted_dependent_waits_for_checkpoint_then_feeds_the_new_review(self):
        _exhaust_verifier(self.home, run="pipeline", with_independent_sibling=True)
        new = self.create("pipeline")
        stages = {n["id"]: n for n in new["nodes"]}
        self.assertEqual(stages["blocked-after"]["depends_on"], ["checkpoint"])
        self.assertEqual(stages["blocked-after"]["write_scope"], ["src/after.py"])
        self.assertEqual(stages["final-review"]["depends_on"], ["blocked-after"])
        self.assertEqual(stages["final-verify"]["depends_on"], ["final-review"])
        result = call(action="ready", run="next")
        for name in ("isolate", "resolve", "checkpoint", "blocked-after", "final-review", "final-verify"):
            self.assertEqual(list(calls_by_node(result)), [name], result)
            result = self.settle(name, criteria=("met", "met") if stages[name]["role"] == "verify" else ())
        self.assertEqual(result["verdict"], "verified")
        self.assertEqual(persistent_evidence.assess(self.home.hermes, self.home.omh, PARENT,
                                                    ["next"], time.time(), new["defined_at"])[0], "verified")

    def test_review_settlement_alone_cannot_verify_the_successor(self):
        new = self.create()
        self.advance_to_verify(review_child=False)
        self.settle("verify", criteria=("met", "met"))
        decision = persistent_evidence.assess(self.home.hermes, self.home.omh, PARENT,
                                              ["next"], time.time(), new["defined_at"])
        self.assertNotEqual(decision[0], "verified")
        self.assertNotEqual(decision[2], "passed")

    def test_next_exhaustion_changes_the_graph_and_still_has_a_hard_end(self):
        first = self.create()
        self.advance_to_verify()
        for cycle in range(1, 3):
            failure = self.settle("verify", outcome="failed", criteria=("met", "unmet"))
            self.assertEqual(failure.get("state"), "needs_repair", failure)
            name = f"try-{cycle}"
            kwargs = {"strategy": "Compare against an independently derived boundary case"} if cycle > 1 else {}
            result = call(action="repair", run="next", node="verify",
                          nodes=[node(name, scope=("src/api.py",), prompt=f"TASK: Diagnose boundary case {cycle}")],
                          **kwargs)
            self.assertEqual(result["status"], "ok", result)
            self.settle(name)
        self.assertEqual(self.settle("verify", outcome="failed", criteria=("met", "unmet"))["state"], "stopped")
        self.refused("replan_budget_exhausted", self.create, "next", run="again", attempt=1)
        second = self.create("next", run="again", attempt=2)
        self.assertNotEqual(first["persistent_replan"]["strategy"], second["persistent_replan"]["strategy"])
        self.assertEqual(second["persistent_replan"]["prior"], "next")
        self.assertEqual([n["id"] for n in second["nodes"]], ["redesign", "challenge", "resolve", "review", "verify"])
        self.assertEqual(second["nodes"][1]["depends_on"], ["redesign"])
        self.assertEqual(second["nodes"][2]["depends_on"], ["challenge"])
        self.refused("replan_budget_exhausted", self.create, "again", run="more", attempt=3)
        self.assertFalse(dag_run.record_path(self.home.omh, PARENT, "more").exists())

    def test_declarations_and_producer_restrictions_survive_both_planning_and_review(self):
        r = self.original
        r["criteria"][1]["check"] = "python -m unittest tests.test_api"
        r["nodes"][0].update(local=True, forbidden=["Delete data"], stop=["An approval is needed"])
        r["max_repair_cycles"] = 7
        self.refused("replan_not_safe", self.plan, r)  # still has five repairs
        del r["max_repair_cycles"]
        successor = self.plan(r)
        self.assertEqual(successor["criteria"][1]["check"], r["criteria"][1]["check"])
        self.assertTrue(all(n["local"] and n["forbidden"] == ["Delete data"]
                            and n["stop"] == ["An approval is needed"] for n in successor["nodes"]))
        self.refused("oneshot_budget_exceeded", self.plan, r, remaining=3)
        with patch.object(dag_tool, "oneshot_budget", return_value={"limit": 10, "spent": 9, "remaining": 1}):
            self.refused("oneshot_budget_exceeded", self.create)

    def test_ownership_survives_a_replan_without_widening_the_grant(self):
        r = self.original
        r["owners"] = ["codex"]
        writers = [n for n in r["nodes"] if dag_run.is_producer(n)]
        for n in writers:
            n["owner"] = "codex"
        new = self.plan(r)
        self.assertEqual(new["owners"], ["codex"])
        self.assertEqual([(n["role"], n["owner"]) for n in new["nodes"] if "owner" in n], [("build", "codex")])
        writers[-1]["owner"] = "claude-code"
        self.refused("mixed_repair_owners", self.plan, r)

    def test_failure_requires_an_observed_cause_and_never_ignores_the_person(self):
        last = self.original["nodes"][1]["attempts"][-1]
        for fields in ({"provider_error": True}, {"child_interrupted": True}, {"outcome": "blocked"},
                       {"stop_asked": {"at": time.time()}}, {"verify_ran": False}):
            with self.subTest(fields=fields), patch.dict(last, fields):
                self.refused("failure_not_actionable", self.plan, self.original)
        with patch.dict(last, criteria={}):
            self.refused("repair_evidence_missing", self.plan, self.original)
        with patch.dict(self.original, paused_at=time.time()):
            self.refused("replan_not_safe", self.plan, self.original)
        with patch.dict(self.original, cancelled_at=time.time()):
            self.refused("replan_not_safe", self.plan, self.original)
        self.create()
        self.assertEqual(dag_pause.pause_run(self.home.omh, self.home.hermes, PARENT, "next")["status"], "paused")
        self.refused("run_exists", self.create)
        self.assertIsNotNone(record_of(self.home, "next")["paused_at"])

    def test_no_spend_consent_or_session_change_can_be_bypassed(self):
        _write_settings(self.home, persistent_mode="off")
        self.refused("persistent_disabled", self.create)
        _write_settings(self.home, dag_max_spend_usd=0)
        self.refused("spend_limit_reached", self.create)
        _write_settings(self.home, dag_max_spend_usd=1)
        self.refused("spend_unobserved", self.create)
        _write_settings(self.home)
        self.refused("workspace_changed", self.create, session="later", prior_session=PARENT)
        self.refused("run_not_found", self.create, prior_session="missing")
        self.refused("invalid_run_id", self.create, run="../feat")
        self.assertFalse(dag_run.record_path(self.home.omh, PARENT, "next").exists())

    def test_same_folder_is_not_a_replacement_worker(self):
        source = self.original
        source["workspace_root"] = str(self.home.omh.resolve())
        dag_run.write_run(dag_run.record_path(self.home.omh, PARENT, "feat"), source)
        with patch.dict(os.environ, TERMINAL_CWD=str(self.home.omh)):
            self.refused("workspace_changed", self.create, prior_session=PARENT, session="later")
            self.refused("workspace_changed", self.create, prior_session=PARENT, session="later", kanban_dispatch="2" * 64)
        self.assertFalse(dag_run.record_path(self.home.omh, "later", "next").exists())

    def test_recorded_workspace_required_for_moving_writes_to_a_replacement_worker(self):
        source = self.original
        source.update(workspace_root=str(self.home.omh.resolve()), kanban_dispatch="1" * 64)
        dag_run.write_run(dag_run.record_path(self.home.omh, PARENT, "feat"), source)
        self.refused("dispatch_mismatch", self.create)
        self.refused("workspace_changed", self.create, prior_session=PARENT, session="later", kanban_dispatch="2" * 64)
        with patch.dict(os.environ, TERMINAL_CWD=str(self.home.omh)):
            successor = self.create(prior_session=PARENT, session="later", kanban_dispatch="2" * 64)
        self.assertEqual(successor["workspace_root"], source["workspace_root"])
        self.assertEqual(successor["kanban_dispatch"], "2" * 64)
        self.assertEqual(successor["session_id"], "later")
        self.assertEqual(successor["persistent_replan"]["prior_session"], PARENT)
        self.assertEqual(dag_run.read_run(dag_run.record_path(self.home.omh, "later", "next")), successor)

    def test_retry_after_conversation_compression_keeps_the_first_destination(self):
        self.home.session(PARENT, "model")
        first = self.create()
        self.home.rotate(PARENT, "later", at=time.time())
        second = self.create(prior_session=PARENT, session="later")
        self.assertEqual(first, second)
        self.assertFalse(dag_run.record_path(self.home.omh, "later", "next").exists())

    def test_replan_and_define_share_the_last_slot_without_pruning_the_predecessor(self):
        def compete(task):
            with patch.object(dag_tool, "_workspace_root", return_value=os.getcwd()), patch.object(
                    dag_run, "LOCK_SECONDS", 0):
                self.refused("dag_store_unavailable", self.create)
            return os.getcwd()

        with patch.object(dag_run, "MAX_RUNS_PER_SESSION", 2):
            with patch.object(dag_tool, "_workspace_root", compete):
                first = call(action="define", run="other", nodes=[node("api")])
            self.assertEqual(first["status"], "ok", first)
            self.refused("too_many_runs", self.create)
            self.assertEqual(record_of(self.home), self.original)
            self.assertFalse(dag_run.record_path(self.home.omh, PARENT, "next").exists())

    def test_concurrent_recoveries_join_one_successor_and_cannot_replace_a_foreign_run(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            records = list(pool.map(lambda _: self.create(), range(2)))
        self.assertEqual(records[0], records[1])
        self.assertEqual(len(dag_run.session_runs(self.home.omh, PARENT)), 2)
        previous = dag_run.new_record(PARENT, "taken", "Other", "goal", [node("work")], time.time())
        dag_run.write_run(dag_run.record_path(self.home.omh, PARENT, "taken"), previous)
        self.refused("run_exists", self.create, run="taken")
        self.assertEqual(record_of(self.home, "taken"), previous)


class ObjectiveLineage(unittest.TestCase):
    def setUp(self):
        self.home = self.enterContext(homes())
        self.home.session(PARENT, "model")
        _exhaust_verifier(self.home)
        self.links = [{"session": PARENT, "run": "feat"}]
        self.assertEqual(self.advance(self.links)[0], "continue")
        self.next = self.links[0]["successor"]
        self.assertEqual(self.links[1]["run"], self.next)

    def advance(self, links, *, objective="objective", session=PARENT):
        return persistent_progress.advance(self.home.hermes, self.home.omh, session, links,
                                           time.time(), 0, objective=objective)

    def test_retry_after_interrupted_checkpoint_recovers_the_exact_child_and_retains_the_goal(self):
        original = [{"session": PARENT, "run": "feat"}]
        self.assertEqual(self.advance(original)[0], "continue")
        self.assertEqual(original, self.links)
        self.home.rotate(PARENT, "rotated", at=time.time())
        decision, guidance, _ = self.advance(self.links, session="rotated")
        self.assertEqual(decision, "continue")
        self.assertIn("isolate-regression", guidance)
        self.assertIn(f"action=status run={self.next}", guidance)
        self.assertIn(f"action=ready run={self.next}", guidance)
        self.assertIn("no node has been offered", guidance)
        self.assertFalse(dag_run.record_path(self.home.omh, "rotated", self.next).exists())
        self.assertEqual(self.advance(self.links, objective="other")[0], "hold")

    def test_missing_reverse_duplicate_cyclic_and_altered_edges_always_hold(self):
        before, after = self.links
        malformed = [
            [], [before], [after], [after, before], [before, before, after], [before, after, after],
            [dict(before, successor="feat"), after], [before, dict(after, successor="feat")],
            [before, dict(after, strategy="change-design")], [before, dict(after, unresolved=[])],
            [dict(before, session="unrelated"), after], [before, dict(after, session="unrelated")],
            [before, dict(after, digest="unrelated")], [before, dict(after, defined_at=0)],
            [{"session": PARENT, "run": self.next}], [{"session": PARENT, "run": ""}],
        ]
        for index, links in enumerate(malformed):
            with self.subTest(index=index):
                self.assertEqual(self.advance(links)[0], "hold")
        self.assertEqual(len(dag_run.session_runs(self.home.omh, PARENT)), 2)

    def test_a_reused_source_or_altered_goal_or_removed_criterion_is_not_covered(self):
        for run, changes in (
            ("feat", {"defined_at": 0}), ("feat", {"digest": "other"}),
            ("feat", {"cancelled_at": time.time()}), ("feat", {"goal": "Different"}),
            (self.next, {"goal": "Changed"}), (self.next, {"criteria": [{"id": "c2", "text": "edge case passes"}]}),
        ):
            path = dag_run.record_path(self.home.omh, PARENT, run)
            saved = record_of(self.home, run)
            with self.subTest(run=run, field=list(changes)):
                dag_run.write_run(path, {**saved, **changes})
                self.assertEqual(self.advance(self.links)[0], "hold")
                dag_run.write_run(path, saved)
                self.assertEqual(self.advance(self.links)[0], "continue")

    def test_independent_roots_use_one_shared_budget_and_do_not_cover_each_other(self):
        _exhaust_verifier(self.home, run="other")
        self.links.insert(0, {"session": PARENT, "run": "other"})
        self.assertEqual(self.advance(self.links)[0], "continue")
        self.assertEqual(self.links[-1]["strategy"], "change-design")
        self.assertEqual(self.links[0]["successor"], self.links[-1]["run"])
        self.assertEqual(self.advance(self.links)[0], "continue")
        first, second, a, b = self.links
        for malformed in ([first, second, b, a], [first, dict(second, successor=b["run"]), a, b],
                          [dict(first, successor=a["run"]), dict(second, successor=b["run"]), a, b]):
            self.assertEqual(self.advance(malformed)[0], "hold")
        _exhaust_verifier(self.home, run="third")
        self.links.append({"session": PARENT, "run": "third"})
        self.assertEqual(self.advance(self.links)[0], "hold")
        self.assertEqual(len(dag_run.session_runs(self.home.omh, PARENT)), 5)
