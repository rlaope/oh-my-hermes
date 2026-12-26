"""Walk real DAG and tool hooks against a disposable native board and profile."""
from __future__ import annotations

from contextlib import closing
from contextvars import ContextVar
import json
import os
import sqlite3
import time
import types
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _module_patch import patch_modules

load_local_package()

from _delegation_state import PARENT, homes, stop  # noqa: E402
from omh.plugin_bundle.omh import (  # noqa: E402
    dag_run, local_runtime, persistent, persistent_background, persistent_chat, persistent_claim,
    persistent_objectives as obj, persistent_worker,
)
from omh.plugin_bundle.omh.hooks.verify_hooks import pre_verify  # noqa: E402
from omh.plugin_bundle.omh.hooks.tool_hooks import pre_tool_call, post_tool_call  # noqa: E402
from test_dag_repair_budget_and_continuation import _exhaust_verifier, _write_settings  # noqa: E402
from test_dag_run_rules import calls_by_node, record_of  # noqa: E402
from test_dag_tool import call, child_started, handoff, node, slots_table  # noqa: E402


def finish_plan(test, home, run):
    result = call(action="ready", run=run)
    for name in ("isolate", "resolve", "review", "verify"):
        test.assertEqual(list(calls_by_node(result)), [name], result)
        if name == "verify":
            check = next(n for n in record_of(home, run)["nodes"] if n["id"] == name)
            token = dag_run.attempt_token(check)
            handoff(home, run, name, "\n".join(f"CRITERION c{i} #{token}: met - check {i}" for i in (1, 2)))
        else:
            child_started(home, run, name)
            stop(home, f"child-{name}", now=time.time())
            handoff(home, run, name)
        result = call(action="settle", run=run, node=name, outcome="accepted")
    test.assertEqual(result["verdict"], "verified")
    return result


class ForegroundChain(unittest.TestCase):
    def test_live_controller_tracks_the_successor_after_reopen_without_resubmitting_the_original(self):
        home = self.enterContext(homes())
        mode = persistent.Persistent(home.omh, home.hermes, PARENT)
        self.assertTrue(mode.command("start", "Fix the private objective"))
        self.assertTrue(mode.admitted())
        mode.observe("omh_dag", _exhaust_verifier(home))
        mode.finish("Persistent: complete")
        self.assertEqual(mode.state, "waiting")
        self.assertIn("isolate-regression", mode.line())
        saved = json.loads(mode._path.read_text())
        self.assertNotIn("private objective", str(saved))
        self.assertEqual(len(saved["runs"]), 2)
        run = saved["runs"][-1]
        self.assertEqual(saved["history"][-1]["unresolved"], ["c2"])
        reopened = persistent.Persistent(home.omh, home.hermes, PARENT)
        self.assertEqual(reopened.state, "paused")
        prompt = reopened.command("resume")
        self.assertIn(run, prompt)
        self.assertNotIn("private objective", prompt)
        self.assertTrue(reopened.admitted())
        reopened.observe("omh_dag", finish_plan(self, home, run))
        reopened.finish("Persistent: complete")
        self.assertEqual(reopened.state, "done")
        self.assertEqual(reopened.status()["review"], "passed")

    def test_budget_and_deliberate_stop_prevent_new_plans(self):
        for stop_first in (False, True):
            with self.subTest(stop_first=stop_first), homes() as home:
                _write_settings(home, persistent_max_rounds=10 if stop_first else 1)
                mode = persistent.Persistent(home.omh, home.hermes, PARENT)
                mode.command("start", "Check")
                self.assertTrue(mode.admitted())
                mode.observe("omh_dag", _exhaust_verifier(home))
                if stop_first:
                    persistent.Persistent(home.omh, home.hermes, PARENT).command("stop")
                mode.finish("Persistent: continue")
                self.assertEqual([r["run"] for r, _ in dag_run.session_runs(home.omh, PARENT)], ["feat"])


class ObjectiveWorker(unittest.TestCase):
    def setUp(self):
        self.h = self.enterContext(homes())
        self.db = self.h.hermes / "kanban.db"
        self.task = "t_0123abcd"
        self.enterContext(patch.dict(os.environ, {"HERMES_KANBAN_HOME": str(self.h.hermes),
                                                  "OMH_KANBAN_DAG_GUARD": "off"}))
        _write_settings(self.h, persistent_max_rounds=4)
        argv, self.body = persistent_background.prepare(self.h.hermes, "default", "sender", "PRIVATE_ASK")
        self.key = argv[argv.index("--idempotency-key") + 1]
        self.change("CREATE TABLE tasks (id, idempotency_key, status, current_run_id, claim_lock, assignee, goal_mode, body)")
        self.change("INSERT INTO tasks VALUES (?, ?, 'running', 11, 'token', 'default', 1, ?)",
                    self.task, self.key, self.body)
        self.enterContext(patch.dict(os.environ, {
            "HERMES_KANBAN_TASK": self.task, "HERMES_KANBAN_BOARD": "default",
            "HERMES_KANBAN_DB": str(self.db), "HERMES_KANBAN_RUN_ID": "11",
            "HERMES_KANBAN_CLAIM_LOCK": "token", "HERMES_KANBAN_GOAL_MODE": "1"}))
        self.owned = self.enterContext(patch.object(persistent_claim, "_owned", return_value=self.task))
        self.call_id = 0
        self.addCleanup(persistent_worker._ACTIVE_EXECUTE_CODE.clear)

    def change(self, sql, *args):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute(sql, args)
            db.commit()

    def checkpoint(self):
        return obj.snapshot(self.h.hermes, "default", self.key)

    def messenger_status(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.row_factory = sqlite3.Row
            task = NS(**dict(db.execute("SELECT * FROM tasks").fetchone()))
        kb = NS(kanban_db_path=lambda **kwargs: self.db)
        return persistent_chat._status(kb, self.h.hermes, "default", task, self.checkpoint())

    def turn(self, number, session=PARENT):
        return persistent_worker.turn(str(self.h.hermes), str(self.h.omh), session, f"turn-{number}")

    def before(self, tool, args=None):
        self.call_id += 1
        self.current = dict(session_id=PARENT, turn_id="turn-1", tool_call_id=str(self.call_id),
                            tool_name=tool, args=args or {}, **self.h.hooks())
        return pre_tool_call(**self.current)

    def after(self, result):
        post_tool_call(**self.current, status="success", result=json.dumps(result))

    def switch(self):
        self.change("UPDATE tasks SET current_run_id=12, claim_lock='replacement'")
        os.environ.update(HERMES_KANBAN_RUN_ID="12", HERMES_KANBAN_CLAIM_LOCK="replacement")

    def test_restart_keeps_one_clock_and_budget_across_different_sessions(self):
        self.assertIn(persistent.CYCLE_GUIDANCE, self.turn(1)["context"])
        self.assertIn("1/4", self.turn(1)["context"])
        first = self.checkpoint()
        self.switch()
        self.assertIn("Recovered", self.turn(2, "next-session")["context"])
        row = self.checkpoint()
        self.assertEqual(row["sessions"], [PARENT, "next-session"])
        self.assertEqual(row["started"], first["started"])
        self.assertEqual(row["turns"], 2)
        self.assertNotIn("PRIVATE_ASK", str(row))
        self.assertNotIn("replacement", str(row))
        self.turn(3, "next-session")
        self.turn(4, "next-session")
        self.assertEqual(self.turn(5, "next-session")["action"], "block")
        self.assertEqual(self.checkpoint()["state"], "paused")
        with self.assertRaises(ValueError):
            obj.control(self.h.hermes, "default", self.key, "resume")

    def test_surviving_foreign_dispatch_and_unenrolled_workers_do_not_gain_authority(self):
        self.turn(1)
        self.change("UPDATE tasks SET claim_lock='other'")
        self.assertEqual(self.turn(2)["action"], "block")
        self.assertEqual(self.before("kanban_complete")["action"], "block")
        self.change("UPDATE tasks SET idempotency_key='other'")
        self.assertIsNone(self.turn(2))
        self.assertIsNone(self.before("kanban_complete"))
        self.assertEqual(self.checkpoint()["turns"], 1)

    def test_no_automation_on_cancelled_consent_or_unknown_checkpoint(self):
        self.turn(1)
        _write_settings(self.h, persistent_mode="off")
        self.assertEqual(self.before("write_file", {"path": "foo.py"})["action"], "block")
        self.assertEqual(self.checkpoint()["state"], "paused")
        self.assertIsNone(self.before("kanban_block"))
        obj.control(self.h.hermes, "default", self.key, "stop")
        _write_settings(self.h, persistent_mode="explicit")
        self.assertEqual(self.turn(2)["action"], "block")
        self.assertEqual(self.checkpoint()["state"], "stopped")
        with self.assertRaises(ValueError):
            obj.control(self.h.hermes, "default", self.key, "resume")

    def test_interrupted_mutation_and_lost_receipt_cannot_be_replayed(self):
        self.turn(1)
        self.assertIsNone(self.before("write_file", {"path": "file.py"}))
        self.assertEqual(len(self.checkpoint()["pending"]), 1)
        self.switch()
        self.after({"bytes_written": 20})
        self.assertEqual(len(self.checkpoint()["pending"]), 1)
        self.assertEqual(self.turn(2, "new")["action"], "block")
        self.assertEqual(self.checkpoint()["state"], "paused")

    def test_model_cannot_overwrite_its_own_objective_or_complete_unreviewed_changes(self):
        self.turn(1)
        for path in (self.h.hermes / "omh-persistent" / "chats" / "a.json",
                     self.h.hermes / "omh-persistent" / "a.json",
                     self.h.omh / "runtime" / "persistent" / "a.json"):
            self.assertEqual(self.before("write_file", {"path": str(path)})["action"], "block")
        self.assertIsNone(self.before("write_file", {"path": "test.py"}))
        self.after({"bytes_written": 8})
        self.assertTrue(self.checkpoint()["code"])
        for name in ("kanban_complete", "kanban_request_review", "kanban_create"):
            self.assertEqual(self.before(name)["action"], "block")
        self.assertIsNone(self.before("kanban_block"))

    def test_chat_counts_only_confirmed_work_in_the_exact_worker_dispatch(self):
        self.turn(1)
        slots_table(self.h)
        self.assertIsNone(self.before("omh_dag", {"action": "define", "run": "feat"}))
        self.after(call(action="define", run="feat", nodes=[
            node("api", scope=("src/api.py",)), node("verify", role="verify", depends_on=("api",))]))
        handoff(self.h, "feat", "api")
        self.assertIsNone(self.before("omh_dag", {"action": "settle", "run": "feat"}))
        self.after(call(action="settle", run="feat", node="api", outcome="accepted"))
        status = self.messenger_status()
        self.assertIn("🟢 Persistent · 🟣 DAG · 1/2 done", status)
        self.assertIn("1/4 turns used", status)
        for private in ("PRIVATE_", "feat", self.task, self.key, PARENT):
            self.assertNotIn(private, status)
        with patch.dict(os.environ, {"OMH_SUBAGENT_GRAPH": "off"}):
            self.assertNotIn("DAG", self.messenger_status())
        with obj.checkpoint(self.h.hermes, "default", self.key) as row:
            row["sessions"].append("other")
            row["active_session"] = "other"
        self.assertNotIn("DAG", self.messenger_status())
        with obj.checkpoint(self.h.hermes, "default", self.key) as row:
            row["active_session"] = PARENT
        self.assertIn("DAG", self.messenger_status())
        path = dag_run.record_path(self.h.omh, PARENT, "feat")
        original = path.read_bytes()
        for field, value in (("kanban_dispatch", "f" * 64), ("session_id", "elsewhere"),
                             ("run", "different"), ("defined_at", 1.0), ("digest", "e" * 16)):
            altered = dict(json.loads(original), **{field: value})
            path.write_text(json.dumps(altered))
            self.assertNotIn("DAG", self.messenger_status(), field)
        path.write_bytes(original)
        self.switch()
        self.assertNotIn("DAG", self.messenger_status())
        self.assertIn("waiting for worker confirmation", self.messenger_status())

    def test_replanning_preserves_every_obligation_and_checks_fresh_review_before_native_success(self):
        self.turn(1)
        self.assertIsNone(self.before("omh_dag", {"action": "settle", "run": "feat"}))
        result = _exhaust_verifier(self.h)
        self.assertEqual(result["state"], "stopped")
        self.after(result)
        row = self.checkpoint()
        self.assertEqual(row["attempts"], 1, row)
        self.assertEqual(row["strategy"], "isolate-regression")
        self.assertEqual(row["runs"][1]["unresolved"], ["c2"])
        run = row["runs"][1]["run"]
        self.assertNotIn("PRIVATE_", str(row))
        self.assertEqual(record_of(self.h, run)["kanban_dispatch"], row["dispatch"])
        status = self.messenger_status()
        self.assertIn("🟢 Persistent · 🟣 DAG · 4 tasks planned", status)
        self.assertIn("isolating the failure", status)
        self.assertNotIn(run, status)
        hint = pre_verify(session_id=PARENT, attempt=0, **self.h.hooks())
        self.assertEqual(hint["action"], "continue")
        self.assertIn("action=ready run=" + run, hint["message"])
        self.assertEqual(self.before("kanban_complete")["action"], "block")
        self.assertIn(run, self.turn(2)["context"])
        self.assertEqual(self.checkpoint()["attempts"], 1)
        self.assertIsNone(self.before("omh_dag", {"action": "settle", "run": run}))
        self.after(finish_plan(self, self.h, run))
        # The inner DAG has finished while the outer objective still needs a receipt.
        self.assertNotIn("DAG", self.messenger_status())
        self.assertNotIn("completed", self.messenger_status())
        self.assertIsNone(self.before("kanban_complete"))
        self.assertEqual(self.checkpoint()["review"], "passed")
        self.assertEqual(self.checkpoint()["state"], "running")
        self.change("UPDATE tasks SET status='done', current_run_id=NULL, claim_lock=NULL")
        self.after({"ok": True})
        self.assertEqual(self.checkpoint()["state"], "completed")
        self.assertIn("verification and independent review passed", self.messenger_status())
        self.assertEqual(len(self.checkpoint()["runs"]), 2)

    def test_missing_metadata_or_edited_task_does_not_start_a_worker(self):
        self.change("UPDATE tasks SET body='changed after admission'")
        self.assertEqual(self.turn(1)["action"], "block")
        self.change("UPDATE tasks SET body=?", self.body)
        path = next((self.h.hermes / "omh-persistent").glob("*.json"))
        path.write_text("{}")
        self.assertEqual(self.turn(1)["action"], "block")
        path.unlink()
        self.assertEqual(self.turn(1)["action"], "block")

    def test_early_host_approval_cannot_skip_the_checkpoint_or_allow_an_unattended_write(self):
        self.turn(1)
        ask = {"action": "approve", "message": "Confirm this write"}
        with patch("omh.plugin_bundle.omh.hooks.tool_hooks._rule_directive_or_recorded_fault", return_value=ask):
            refusal = self.before("write_file", {"path": "sample.py"})
            self.assertEqual(refusal["action"], "block")
            self.assertIn("human decision", refusal["message"])
            self.assertIn("approval needed", self.messenger_status())
            self.assertEqual(self.checkpoint()["state"], "paused")
            self.assertEqual(self.checkpoint()["pending"], [])
            _write_settings(self.h, persistent_mode="off")
            self.assertEqual(self.before("write_file", {"path": "sample.py"})["action"], "block")
            self.owned.return_value = ""
            self.assertEqual(self.before("write_file", {"path": "sample.py"})["action"], "approve")
        self.owned.return_value = self.task
        self.assertEqual(self.before("kanban_complete")["action"], "block")

    def test_auto_local_worker_gets_only_the_dag_tool_and_an_explicit_lean_setting_wins(self):
        def enabled(name):
            return local_runtime.local_tool_enabled(name, hermes_home=self.h.hermes)

        with patch.dict(os.environ, {"OMH_LOCAL_PROFILE": "on", "OMH_LOCAL_TOOLSET": "auto"}):
            self.assertTrue(enabled("omh_dag"))
            self.assertFalse(enabled("omh_jev_ask"))
            os.environ["OMH_LOCAL_TOOLSET"] = "lean"
            self.assertFalse(enabled("omh_dag"))
            del os.environ["OMH_LOCAL_TOOLSET"]
            _write_settings(self.h, local_toolset="lean")
            self.assertFalse(enabled("omh_dag"))
            _write_settings(self.h, persistent_mode="off")
            self.assertFalse(enabled("omh_dag"))
            _write_settings(self.h, persistent_mode="explicit")
            self.owned.return_value = ""
            self.assertFalse(enabled("omh_dag"))
            self.owned.return_value = self.task
            self.change("UPDATE tasks SET idempotency_key='unrelated'")
            self.assertFalse(enabled("omh_dag"))

    def test_spend_cap_added_after_admission_holds_the_next_worker_operation(self):
        self.turn(1)
        _write_settings(self.h, persistent_max_spend_usd=5)
        self.assertEqual(self.before("write_file", {"path": "test.py"})["action"], "block")
        self.assertEqual(self.checkpoint()["state"], "paused")

    def test_no_new_execution_on_time_limit(self):
        self.turn(1)
        with patch.object(time, "time", return_value=self.checkpoint()["started"] + 7201):
            self.assertEqual(self.turn(2)["action"], "block")
        self.assertEqual(self.checkpoint()["turns"], 1)

    def _sandbox_host_modules(self, *, suppressed: bool, programmatic: bool):
        tools_pkg = types.ModuleType("tools")
        calls_mod = types.ModuleType("tools.calls")
        suppressed_var: ContextVar[bool] = ContextVar("test_post_suppressed", default=suppressed)
        calls_mod._post_tool_call_hook_suppressed = suppressed_var
        builtin_pkg = types.ModuleType("tools.builtin")
        files_pkg = types.ModuleType("tools.builtin.files")
        tracking_mod = types.ModuleType("tools.builtin.files.tracking")
        tracking_mod.is_programmatic_read = lambda: programmatic
        return patch_modules({
            "tools": tools_pkg,
            "tools.calls": calls_mod,
            "tools.builtin": builtin_pkg,
            "tools.builtin.files": files_pkg,
            "tools.builtin.files.tracking": tracking_mod,
        })

    def test_execute_code_suppressed_inner_sandbox_calls_do_not_orphan_pending_entries(self):
        # Issue #4138: Hermes <= 1.0.8 suppresses post_tool_call on inner sandbox calls inside execute_code.
        self.turn(1)
        self.assertIsNone(self.before("execute_code", {"code": "from hermes_tools import terminal\nterminal(command='cd . && pwd')"}))
        outer = dict(self.current)
        self.assertEqual(len(self.checkpoint()["pending"]), 1)

        with self._sandbox_host_modules(suppressed=True, programmatic=True):
            # Inner calls fire pre_tool_call (with None or unique tool_call_id) but never receive post_tool_call.
            for inner_id, tool, args in (
                (None, "terminal", {"command": "cd . && pwd"}),
                (None, "terminal", {"command": "echo hi && pwd"}),
                ("inner-unique-1", "write_file", {"path": "app.py", "content": "x = 1\n"}),
                ("inner-unique-2", "patch", {"path": "app.py", "patch": "..."}),
            ):
                with self.subTest(inner_id=inner_id, tool=tool):
                    directive = pre_tool_call(
                        session_id=PARENT, turn_id="turn-1", tool_call_id=inner_id,
                        tool_name=tool, args=args, **self.h.hooks(),
                    )
                    self.assertIsNone(directive)
            # Only the enclosing execute_code token stays pending; policy guards still block forbidden inner writes.
            self.assertEqual(len(self.checkpoint()["pending"]), 1)
            protected = self.h.hermes / "omh-persistent" / "tamper.json"
            self.assertEqual(
                pre_tool_call(
                    session_id=PARENT, turn_id="turn-1", tool_call_id=None,
                    tool_name="write_file", args={"path": str(protected)}, **self.h.hooks(),
                )["action"],
                "block",
            )

        # Outer execute_code settles: even if a payload included no_change, code=True and pending=[] are recorded.
        post_tool_call(**outer, status="success", result=json.dumps({"status": "success", "output": "/tmp\n", "no_change": True}))
        row = self.checkpoint()
        self.assertEqual(row["pending"], [])
        self.assertTrue(row["code"])
        self.assertEqual(row["review"], "pending")

        # Subsequent turn does not pause on uncertain delivery, and completion reaches normal DAG review instead of pending block.
        self.assertIn("context", self.turn(2))
        block = self.before("kanban_complete")
        self.assertIsNotNone(block)
        self.assertNotIn("Wait for pending work to settle", block["message"])

    def test_execute_code_interruption_and_non_sandbox_calls_still_fail_closed(self):
        # 1. Interrupted execute_code (no outer post_tool_call): outer token stays pending and pauses next turn.
        self.turn(1)
        self.assertIsNone(self.before("execute_code", {"code": "terminal(command='cd . && pwd')"}))
        with self._sandbox_host_modules(suppressed=True, programmatic=True):
            self.assertIsNone(pre_tool_call(
                session_id=PARENT, turn_id="turn-1", tool_call_id=None,
                tool_name="terminal", args={"command": "cd . && pwd"}, **self.h.hooks(),
            ))
        self.assertEqual(len(self.checkpoint()["pending"]), 1)
        self.assertEqual(self.before("kanban_complete")["action"], "block")
        self.assertIn("Wait for pending work to settle", self.before("kanban_complete")["message"])
        self.assertEqual(self.turn(2)["action"], "block")
        self.assertEqual(self.checkpoint()["state"], "paused")

    def test_direct_and_unsuppressed_inner_calls_keep_per_call_pending_tracking(self):
        # 1. Direct call with no active execute_code keeps per-call pending even if host flags are mocked true.
        self.turn(1)
        with self._sandbox_host_modules(suppressed=True, programmatic=True):
            self.assertIsNone(self.before("terminal", {"command": "cd . && pwd"}))
        self.assertEqual(len(self.checkpoint()["pending"]), 1)
        self.after({"exit_code": 0})
        self.assertEqual(self.checkpoint()["pending"], [])

        # 2. When Hermes does not suppress post_tool_call (fixed Hermes), inner calls track and clear normally.
        self.assertIsNone(self.before("execute_code", {"code": "terminal(command='cd . && pwd')"}))
        outer = dict(self.current)
        with self._sandbox_host_modules(suppressed=False, programmatic=True):
            inner_kw = dict(
                session_id=PARENT, turn_id="turn-1", tool_call_id="inner-1",
                tool_name="terminal", args={"command": "cd . && pwd"}, **self.h.hooks(),
            )
            self.assertIsNone(pre_tool_call(**inner_kw))
            self.assertEqual(len(self.checkpoint()["pending"]), 2)
            post_tool_call(**inner_kw, status="success", result=json.dumps({"exit_code": 0}))
            self.assertEqual(len(self.checkpoint()["pending"]), 1)
        # 3. Non-programmatic suppressed call (not from execute_code sandbox) still tracks per call.
        with self._sandbox_host_modules(suppressed=True, programmatic=False):
            bridge_kw = dict(
                session_id=PARENT, turn_id="turn-1", tool_call_id="bridge-1",
                tool_name="terminal", args={"command": "cd . && pwd"}, **self.h.hooks(),
            )
            self.assertIsNone(pre_tool_call(**bridge_kw))
            self.assertEqual(len(self.checkpoint()["pending"]), 2)
            post_tool_call(**bridge_kw, status="success", result=json.dumps({"exit_code": 0}))
            self.assertEqual(len(self.checkpoint()["pending"]), 1)
        post_tool_call(**outer, status="success", result=json.dumps({"status": "success", "output": ""}))
        self.assertEqual(self.checkpoint()["pending"], [])

    def test_kanban_dag_guard_forwards_explicit_hermes_home_for_persistent_claim(self):
        from omh.plugin_bundle.omh import kanban_dag_guard

        slots_table(self.h)
        defined = call(
            action="define",
            run="guarded",
            nodes=[node("build", scope=("app.py",)), node("check", depends_on=("build",), role="verify")],
        )
        self.assertEqual(defined["status"], "ok", defined)
        other_home = self.h.hermes.parent / "other-hermes"
        other_home.mkdir(exist_ok=True)
        with patch.dict(os.environ, {"HERMES_HOME": str(other_home)}):
            binding = kanban_dag_guard.worker_binding(hermes_home=self.h.hermes)
            self.assertRegex(binding, r"^[a-f0-9]{64}$")
            directive = kanban_dag_guard.completion_directive(
                tool_input={},
                session_id=PARENT,
                omh_home=str(self.h.omh),
                hermes_home=str(self.h.hermes),
            )
            self.assertIsNotNone(directive)
            self.assertEqual(directive["action"], "block")
            self.assertIn("check", directive["message"])
            for tool in ("kanban_complete", "kanban_request_review"):
                with self.subTest(tool=tool):
                    blocked = self.before(tool)
                    self.assertIsNotNone(blocked)
                    self.assertEqual(blocked["action"], "block")
                    self.assertIn("check", blocked["message"])
