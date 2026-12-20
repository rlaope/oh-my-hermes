"""Exercise the shared controller with disposable OMH and Hermes homes and real DAG settlements."""
from __future__ import annotations

import json
import time
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from _delegation_state import PARENT, homes, stop  # noqa: E402
from omh.plugin_bundle.omh import dag_pause, persistent, persistent_evidence  # noqa: E402
from test_dag_repair_budget_and_continuation import _write_settings  # noqa: E402
from test_dag_tool import call, child_started, handoff, node, slots_table  # noqa: E402


class Consent(unittest.TestCase):
    def test_clear_requests_including_workflow_modifiers(self):
        for text in ("이거 완성될 때까지 계속해.", "자러 갈 테니까 알아서 끝까지 해놔.",
                     "모든 테스트 통과할 때까지 멈추지 마.", "버그 전부 찾아서 고치고 검증까지 해.",
                     "Keep working until everything is done.", "Don't stop until all tests pass.",
                     "Fix the build and do not stop until all tests pass.", "dag-ulw 전부 끝날 때까지 계속해",
                     "最後まで続けてください", "请一直执行直到完成"):
            with self.subTest(text=text):
                self.assertEqual(persistent.parse(text), ("start", text))
        self.assertEqual(persistent.parse("persistent dag-ulw fix CI"), ("start", "dag-ulw fix CI"))
        self.assertEqual(persistent.parse("/persistent start ulw fix CI"), ("start", "ulw fix CI"))
        self.assertEqual(persistent.parse("persistent 로그인 시스템 구현하고 테스트까지 완료해"),
                         ("start", "로그인 시스템 구현하고 테스트까지 완료해"))
        self.assertEqual(persistent.parse("persistent start"), ("start", ""))
        self.assertEqual(persistent.parse("/persistent start"), ("start", ""))
        for verb in ("status", "pause", "resume", "stop"):
            self.assertEqual(persistent.parse("/persistent " + verb), (verb, ""))
        self.assertEqual(persistent.parse("/persistent stop now")[0], "invalid")

    def test_mentions_and_quotes_are_not_authorization(self):
        for text in ("Explain persistent mode", "persistent storage for our app", "persistent connections are slow",
                     "persistent failures started after the last update.",
                     "persistent test failures after upgrading Python.", "persistent build errors after the update.",
                     "persistent work queues leak memory.", "persistent check failures on Windows",
                     "persistent mode?", "persistent error recovery", "persistent state", "persistent mode examples",
                     "What if I say keep working until done?", "do not keep working until done",
                     "never keep working until done", "They said keep working until done",
                     "write a guide about how to keep working until done", "translate: keep working until done",
                     "'Keep working until done'", "> Keep working until done", "이 문구 번역: 끝까지 해줘",
                     "모든 테스트 통과할 때까지 멈추지 마 라고 적어줘", "이거 계속해줘", "dag-ulw fix CI",
                     "/goal keep working until done", "Log:\nKeep working until done", "read this: `/persistent start`",
                     "I'd like an example of persistent mode", "코드를 수정해줘", "endless loop", "persistent"):
            with self.subTest(text=text):
                self.assertNotEqual((persistent.parse(text) or ("",))[0], "start")


class Controller(unittest.TestCase):
    def setUp(self):
        self.home = self.enterContext(homes())
        self.now = time.time() - 1
        self.mode = self.open()

    def open(self, session=PARENT):
        return persistent.Persistent(self.home.omh, self.home.hermes, session, clock=lambda: self.now)

    def advance(self, seconds=3):
        self.now += seconds
        return self.mode.take()

    def test_no_activation_from_output_or_control_only(self):
        self.mode.observe("omh_dag", {"action": "define"})
        self.mode.finish("Persistent: continue")
        self.assertEqual(self.mode.command("resume"), "")
        self.assertEqual(self.mode.state, "idle")
        self.assertFalse(self.mode._path.exists())
        self.assertFalse(self.mode.command("start"))
        self.assertEqual(self.mode.state, "armed")
        self.assertFalse(self.advance())
        self.mode.command("stop")
        self.assertFalse(self.mode.command("resume"))

    def test_named_owner_and_original_goals_are_never_repeated_or_written(self):
        original = "dag-ulw PRIVATE_LOGIN investigate this carefully"
        self.assertIn(original, self.mode.command("start", original))
        self.assertEqual(self.mode.status()["strategy"], "DAG-ULW")
        self.assertFalse(self.mode.command("start", "unrelated"))
        self.mode.observe("terminal", {"exit_code": 0, "output": "PRIVATE_LOG"}, {"command": "PRIVATE_CMD"})
        self.mode.finish("PRIVATE_HISTORY\nPersistent: continue")
        self.assertEqual(self.mode.due_in(), 3)
        self.assertFalse(self.advance(2))
        sent = self.advance(1)
        self.assertTrue(sent)
        self.assertNotIn("PRIVATE", sent)
        self.assertNotIn("PRIVATE", self.mode._path.read_text())
        self.assertFalse(self.advance())
        self.assertEqual(self.open("separate").state, "idle")

    def test_resume_does_not_replenish_budget_and_duplicates_lose_the_write(self):
        _write_settings(self.home, persistent_max_rounds=3)
        self.mode.command("start", "ulw fix")
        self.mode.finish("Working")
        self.assertEqual(self.mode.status()["strategy"], "ULW")
        new = self.open()
        self.assertEqual(new.state, "paused")
        self.assertFalse(new.take())
        self.assertTrue(new.command("resume"))
        self.assertFalse(self.advance())
        self.assertEqual(self.mode.state, "paused")
        self.assertEqual(new.status()["rounds"], 2)
        new.finish("Working")
        self.now += 3
        self.assertTrue(new.take())
        new.finish("Working")
        self.assertEqual(new.state, "paused")
        self.assertFalse(self.open().command("resume"))
        self.assertIn("limit", new.line())

    def test_no_progress_is_bounded_even_if_the_answer_changes(self):
        self.mode.command("start", "job")
        for index in range(3):
            self.mode.observe("omh_dag", {"schema_version": "omh_dag_result/v1", "status": "ok",
                                          "action": "status", "run": "feat"})
            self.mode.finish(f"Reported progress {index}\nPersistent: continue")
            self.assertEqual(bool(self.advance()), index < 2)
        self.assertIn("evidence", self.mode.line())

    def test_repeating_identical_results_is_not_progress(self):
        self.mode.command("start", "job")
        for index in range(4):
            self.mode.observe("terminal", {"exit_code": 0}, {"command": "git status"})
            self.mode.finish("Persistent: continue")
            self.advance()
        self.assertEqual(self.mode.state, "paused")
        self.assertEqual(self.mode.status()["progress"], "1 step")

    def test_external_wait_never_exceeds_wall_deadline_or_ignores_user_input(self):
        _write_settings(self.home, persistent_max_minutes=1)
        self.mode.command("start", "job")
        self.mode.finish("Persistent: wait 3600")
        self.assertEqual(self.mode.due_in(), 60)
        self.assertFalse(self.advance(59))
        self.assertFalse(self.advance(1))
        self.assertEqual(self.mode.state, "paused")
        self.assertFalse(self.mode.command("resume"))
        self.mode.command("stop")
        self.mode.command("start", "other")
        self.mode.finish("Persistent: wait 30")
        self.mode.hold("Someone typed")
        self.assertFalse(self.advance(30))

    def test_transient_errors_retry_with_backoff_only_without_partial_work(self):
        self.mode.command("start", "job")
        for i in range(3):
            self.mode.finish("503 temporarily unavailable", error=True)
            self.assertFalse(self.advance(5))
            self.assertEqual(bool(self.advance(10)), i < 2)
        self.assertEqual(self.mode.state, "paused")
        self.assertIn("error", self.mode.line())
        self.mode.command("resume")
        self.mode.observe("write_file", {"bytes_written": 1}, {"path": "work.py"})
        self.mode.finish("503", error=True)
        self.assertEqual(self.mode.state, "paused")
        self.assertIn("Partial", self.mode.line())

    def test_spend_cap_holds_unknown_unpriced_and_over_budget(self):
        _write_settings(self.home, persistent_max_spend_usd=4)
        self.assertFalse(self.mode.command("start", "build"))
        self.assertIn("Spend", self.mode.line())
        with patch.object(persistent_evidence.delegation_graph, "run_usage") as usage:
            usage.return_value = {"priced": 1, "children": 2, "cost_usd": 1}
            self.assertFalse(self.mode.command("resume"))
            usage.return_value = {"priced": 1, "children": 1, "cost_usd": 3}
            self.assertIn("User objective:\nbuild", self.mode.command("resume"))
            self.mode.finish("Persistent: continue")
            usage.return_value = {"priced": 1, "children": 1, "cost_usd": 4}
            self.assertFalse(self.advance())
            self.assertIn("limit", self.mode.line())

    def test_unadmitted_objective_cannot_resume_from_an_unrelated_conversation(self):
        _write_settings(self.home, persistent_max_spend_usd=0)
        self.assertFalse(self.mode.command("start", "PRIVATE_TASK"))
        self.assertNotIn("PRIVATE_TASK", self.mode._path.read_text())
        restored = self.open()
        self.assertFalse(restored.command("resume"))
        self.assertIn("never sent", restored.line())

    def test_incomplete_dag_receipt_and_empty_decision_do_not_allow_continuation(self):
        for name, result in (("omh_dag", {"output": "prefix", "truncated": True}),
                             ("omh_dag", None), ("clarify", "")):
            self.mode.command("start", "job")
            self.mode.observe(name, result)
            self.mode.finish("Persistent: complete")
            self.assertEqual(self.mode.state, "paused")
            self.assertFalse(self.advance())
            self.mode.command("stop")

    def test_invalid_profile_and_malformed_or_spoofed_state_fail_closed(self):
        for value in (0, "no", -1, 900):
            _write_settings(self.home, persistent_max_rounds=value)
            self.assertFalse(self.mode.command("start", "goal"))
        _write_settings(self.home, persistent_max_rounds=4)
        self.mode.command("start", "goal")
        for invalid in ("", "{", "[]", json.dumps({"schema_version": "omh_persistent/v1"})):
            self.mode._path.write_text(invalid)
            new = self.open()
            self.assertFalse(new.command("resume"))
            self.assertFalse(new.command("start", "job"))

    def test_shell_writes_cannot_complete_on_a_model_claim(self):
        self.mode.command("start", "implement the feature")
        self.mode.observe("terminal", {"exit_code": 0}, {"command": "echo modified > src/work.py"})
        self.mode.finish("Finished!\nPersistent: complete")
        self.assertEqual(self.mode.state, "waiting")
        self.assertIn("review", self.advance())
        self.assertNotEqual(self.mode.status()["review"], "passed")

    def test_untracked_delegate_or_truncation_needs_independent_review(self):
        for name, args, result in (
            ("delegate_task", {"goal": "apply a patch"}, {"status": "completed"}),
            ("delegate_task", {}, {"truncated": True}),
            ("write_file", {"path": "a.py", "content": ""}, {"bytes_written": 0}),
        ):
            self.mode.command("start", "finish the work")
            self.mode.observe(name, result, args)
            self.mode.finish("Persistent: complete")
            self.assertEqual(self.mode.state, "waiting")
            self.assertIn("review", self.advance())
            self.mode.command("stop")

    def test_dag_delegations_keep_their_own_review(self):
        for n in self.graph():
            self.now += 1
            self.mode.observe("delegate_task", {"status": "completed"},
                              {"tasks": [{"goal": f"[dag:feat/{n['id']}] work"}]})
            self.settle(n["id"])
        self.mode.finish("Persistent: complete")
        self.assertEqual(self.mode.state, "done")

    def test_receipt_is_not_an_approval(self):
        for text in ("Please approve?", "Please approve?\n\nPersistent: continue", "Persistent: blocked"):
            self.mode.command("start", "job")
            self.mode.finish(text)
            self.assertFalse(self.advance())
            self.assertEqual(self.mode.state, "paused")
            self.mode.command("stop")

    def graph(self, *, review=True):
        slots_table(self.home)
        self.mode.command("start", "dag-ulw build it")
        nodes = [node("build", scope=("a.py",))]
        if review:
            nodes.append(node("reader", role="review", category="review-deep", depends_on=("build",)))
        nodes.append(node("verify", role="verify", depends_on=(nodes[-1]["id"],)))
        self.mode.observe("omh_dag", call(action="define", run="feat", nodes=nodes))
        return nodes

    def settle(self, name, *, child=True):
        if child:
            child_started(self.home, "feat", name)
            stop(self.home, "child-" + name, now=time.time())
        handoff(self.home, "feat", name)
        result = call(action="settle", run="feat", node=name, outcome="accepted")
        self.assertEqual(result["status"], "ok", result)
        self.mode.observe("omh_dag", result)
        return result

    def test_independent_review_and_verified_dag_before_success(self):
        for n in self.graph():
            self.settle(n["id"])
        self.mode.finish("Tests passed\nPersistent: complete")
        self.assertEqual(self.mode.state, "done")
        self.assertEqual(self.mode.status()["review"], "passed")
        self.assertFalse(self.advance())

    def test_verified_but_unobserved_reviewer_still_needs_review(self):
        for n in self.graph():
            result = self.settle(n["id"], child=n["id"] != "reader")
        self.assertEqual(result["verdict"], "verified")
        self.mode.finish("Looks fine\nPersistent: complete")
        self.assertEqual(self.mode.state, "waiting")
        self.assertIn("review", self.advance())
        self.assertEqual(self.mode.status()["review"], "pending")

    def test_no_status_claim_or_model_text_clears_failed_check(self):
        self.graph(review=False)
        self.settle("build")
        result = call(action="settle", run="feat", node="verify", outcome="failed")
        self.mode.observe("omh_dag", result)
        self.mode.finish("All good\nPersistent: complete")
        self.assertEqual(self.mode.state, "waiting")
        dag_pause.pause_run(self.home.omh, self.home.hermes, PARENT, "feat")
        self.assertFalse(self.advance())
        self.assertEqual(self.mode.state, "paused")

    def test_active_child_recheck_consumes_no_model_turn(self):
        self.graph()
        child_started(self.home, "feat", "build")
        self.mode.finish("Persistent: continue")
        self.assertFalse(self.advance(15))
        self.assertEqual(self.mode.status()["rounds"], 1)
        self.assertGreater(self.mode.due_in(), 0)
        stop(self.home, "child-build", now=time.time())
        self.assertTrue(self.advance(15))

    def test_user_input_wins_over_a_conflicting_marker(self):
        self.mode.command("start", "job")
        self.mode.finish("Do you approve?\nPersistent: continue")
        self.assertEqual(self.mode.state, "paused")
        self.assertFalse(self.advance())

    def test_repeated_wait_signal_cannot_evade_the_no_progress_limit(self):
        self.mode.command("start", "job")
        for index in range(3):
            self.mode.finish("Persistent: wait 1")
            self.assertEqual(bool(self.advance()), index < 2)
        self.assertEqual(self.mode.state, "paused")

    def test_independent_review_cannot_survive_a_later_write(self):
        for n in self.graph():
            self.settle(n["id"])
        self.now += 60
        self.mode.observe("patch", {"success": True}, {"path": "a.py"})
        self.mode.finish("Persistent: complete")
        self.assertEqual(self.mode.status()["review"], "pending")
        self.assertIn("review", self.advance())

    def test_stopping_in_another_window_revokes_a_pending_followup(self):
        self.mode.command("start", "job")
        self.mode.finish("Persistent: continue")
        other = self.open()
        other.command("stop")
        self.assertFalse(self.advance())
        self.assertEqual(self.open().state, "stopped")

    def test_independent_profiles_do_not_share_run_ownership(self):
        self.mode.command("start", "job")
        other = persistent.Persistent(self.home.omh, self.home.hermes / "elsewhere", PARENT)
        self.assertEqual(other.state, "idle")
        self.assertTrue(other.command("start", "new job"))
        other.command("stop")
        self.mode.finish("Persistent: continue")
        self.assertTrue(self.advance())

    def test_last_budgeted_turn_can_still_finish_with_real_evidence(self):
        _write_settings(self.home, persistent_max_rounds=1)
        for n in self.graph():
            self.settle(n["id"])
        self.mode.finish("Persistent: complete")
        self.assertEqual(self.mode.state, "done")
        self.assertEqual(self.mode.status()["rounds"], 1)
