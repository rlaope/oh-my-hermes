"""Exercise real OMH DAG projections and Hermes repair requests in a disposable profile."""

import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from omh.plugin_bundle.omh import dag_run, delegation_ledger, kanban_dag_evidence
from omh.plugin_bundle.omh.tools.delegate_route_tool import omh_delegate_route_handler

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))
from task_views import dag_view
from tasks import Tasks


class DagControls(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.home = root / ".hermes"
        self.omh = root / ".omh"
        self.env = {"HOME": str(root), "HERMES_HOME": str(self.home), "OMH_HOME": str(self.omh)}
        self.enterContext(patch.dict(os.environ, self.env))
        self.home.mkdir()
        self.config = self.home / "config.yaml"
        self.initial = "model:\n  provider: anthropic\n  default: claude-sonnet-5-6\n"
        self.config.write_text(self.initial)
        self.path = dag_run.record_path(self.omh, "stored", "build")
        self.path.parent.mkdir(parents=True)
        self.now = time.time()
        self.attempt = {"n": 1, "handed_out_at": self.now - 5, "settled_at": self.now,
                        "outcome": "failed", "reason": "Tests failed", "child_exit": {"exit_reason": "error"},
                        "token": "private-receipt", "verify_ran": True, "child_tools": {"terminal": 2}}
        self.entry = {"id": "verify", "label": "Check output", "category": "quick", "role": "verify",
                      "write_scope": [], "depends_on": [], "prompt": "private-prompt", "attempts": [self.attempt]}
        self.record = {"schema_version": dag_run.DAG_SCHEMA_VERSION, "run": "build", "session_id": "stored",
                       "created_at": self.now - 10, "updated_at": self.now, "repairs": {}, "nodes": [self.entry]}
        self.calls = []
        self.live = {"id": "live", "session_key": "stored", "status": "idle"}
        self.replies = {
            "session.active_list": {"sessions": [self.live]}, "session.control.read": {"control": {"goal": None}},
            "approval.pending": {"approvals": []}, "subagent.list": {"subagents": []},
            "commands.catalog": {"categories": [], "skills": {"/dag-ulw": {}}},
            "prompt.submit": {"status": "started", "admission_id": "admission"},
        }
        self.tasks = Tasks(self.rpc, lambda *_: None, self.env)
        self.tasks.open("live", "stored", [])
        self.addCleanup(self.tasks.close)
        self.node = self.save()

    def rpc(self, method, args):
        self.calls.append((method, args))
        if method == "command.dispatch":
            return {"type": "skill", "message": "Hermes resolved the skill\n" + args["arg"]}
        return self.replies[method]

    def save(self):
        dag_run.write_run(self.path, self.record)
        return self.tasks.handle("tasks.get", {"session_id": "live"})["dag"]["nodes"][0]

    def action(self, op, **fields):
        return self.tasks.handle("tasks.dag." + op, {"session_id": "live", "handle": self.node["handle"], **fields})

    def test_pending_has_a_planned_category_but_no_worker_or_outcome(self):
        self.entry.update(attempts=[], category="writing")
        node = self.save()
        self.assertEqual(node["category"], "writing")
        self.assertEqual(node["status"], "pending")
        for field in ("attempt", "model", "outcome", "worker", "handle"):
            self.assertNotIn(field, node)

    def test_dag_summary_uses_only_the_graphs_first_task_clause(self):
        self.assertNotIn("summary", self.node)
        self.entry.update(prompt="TASK: Check the four guide headings.\nCONTEXT: private-handoff", attempts=[])
        node = self.save()
        self.assertEqual(node["summary"], "Check the four guide headings")
        self.assertNotIn("private-", repr(node))
        self.assertNotIn("prompt", node)
        self.assertNotIn("effort", node)

    def test_summary_is_optional_bounded_and_independent_of_worker_facts(self):
        lane = {"id": "lane", "dag_node": "verify", "title": "Check output",
                "prompt": "private-prompt", "model": "planned", "effort": "high"}
        graph = {"dag_run": "build", "owner_session_id": "stored", "nodes": [lane]}
        entry = {"run": "build", "owner_session_id": "stored", "state": "running"}
        for value in (None, {}, "  CHECK   Output. ", "Run checks\nprivate-handoff",
                      "Use API_KEY=private-value", "Inspect /Users/example/project", "Email user@example.com"):
            with self.subTest(value=value):
                if value is not None:
                    lane["summary"] = value
                node = dag_view(graph, entry)["nodes"][0]
                self.assertNotIn("summary", node)
                self.assertNotIn("private-", repr(node))
                self.assertNotIn("effort", node)
        lane["summary"] = "Review the report " * 4 + "and continue the audit"
        summary = dag_view(graph, entry)["nodes"][0]["summary"]
        self.assertEqual(summary, "Review the report " * 4 + "and…")
        self.assertLessEqual(len(summary), 80)

    def returned(self):
        self.entry["attempts"] = [{"n": 1, "handed_out_at": self.now - 4}]
        path = delegation_ledger.ledger_path(self.omh, "stored")
        path.parent.mkdir(parents=True)
        child = {"parent_session_id": "stored", "child_session_id": "child_same", "subagent_id": "sa-child",
                 "dag": {"run": "build", "node": "verify", "attempt": 1}, "started_at": self.now - 3,
                 "stop": {"status": "completed", "observed_at": self.now - 1}}
        path.write_text(json.dumps({"schema_version": delegation_ledger.LEDGER_SCHEMA_VERSION, "session_id": "stored",
                                    "children": [child], "updated_at": self.now}))
        self.save()
        return self.tasks.sessions["live"].dag["continue_handle"]

    def test_manual_continuation_sends_only_the_pinned_native_prompt_once_after_confirmation(self):
        with patch("omh.plugin_bundle.omh.dag_open_run_nudge.dag_followup") as probe:
            handle = self.returned()
            probe.assert_not_called()
        preview = self.action("continue", handle=handle)
        self.assertIn("action=settle run=build", preview["preview"])
        self.assertNotIn("private-", preview["preview"])
        self.assertNotIn("prompt.submit", [m for m, _ in self.calls])
        with self.assertRaises(ValueError):
            self.action("continue", handle=handle, text="other prompt")
        params = dict(handle=handle, confirmed=True, confirmation=preview["confirmation"])
        self.assertTrue(self.action("continue", **params)["submitted"])
        self.assertEqual(self.calls[-1], ("prompt.submit", {"session_id": "live", "text": preview["preview"]}))
        with self.assertRaises(ValueError):
            self.action("continue", **params)
        self.assertEqual(sum(m == "prompt.submit" for m, _ in self.calls), 1)

    def test_continuation_declines_for_queued_decisions_goal_and_changed_run(self):
        handle = self.returned()
        for method, busy in (("approval.pending", {"approvals": [{}]}),
                             ("session.control.read", {"control": {"goal": {"status": "active"}}}),
                             ("subagent.list", {"subagents": [{}]})):
            with patch.dict(self.replies, {method: busy}), self.assertRaises(ValueError):
                self.action("continue", handle=handle)
        token = self.action("continue", handle=handle)["confirmation"]
        self.record["paused_at"] = self.now
        self.save()
        self.assertNotIn("continue_handle", self.tasks.sessions["live"].dag)
        with self.assertRaises(ValueError):
            self.action("continue", handle=handle, confirmed=True, confirmation=token)
        self.assertNotIn("prompt.submit", [m for m, _ in self.calls])

    def test_parent_verification_can_continue_but_a_worker_still_starting_cannot(self):
        self.record["fast"] = True
        self.attempt["outcome"] = "accepted"
        self.record["nodes"].insert(0, {**self.entry, "role": "build", "id": "write", "attempts": [self.attempt]})
        self.entry.update(depends_on=["write"], attempts=[{"n": 1, "lane": "parent", "handed_out_at": self.now}])
        self.save()
        handle = self.tasks.sessions["live"].dag["continue_handle"]
        preview = self.action("continue", handle=handle)
        self.assertIn("parent verification", preview["preview"])
        self.assertIn("do not auto-accept", preview["preview"])
        self.record["fast"] = False
        self.entry["attempts"][0].pop("lane")
        self.save()
        self.assertNotIn("continue_handle", self.tasks.sessions["live"].dag)

    def test_scoped_request_has_a_real_route_and_keeps_failed_attempt_immutable(self):
        self.assertTrue(self.node["repairable"])
        before = self.path.read_bytes()
        options = self.action("options")
        self.assertEqual(self.calls, [])
        index = next(i for i, choice in enumerate(options["choices"]) if choice.get("model") == "claude-sonnet-5-6")
        retry = dict(confirmed=True, confirmation=options["confirmation"], choice=index)
        receipt = self.action("retry", **retry)
        self.assertTrue(receipt["submitted"])
        self.assertEqual(receipt["dag"]["nodes"][0]["outcome"], "failed")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.config.read_text(), self.initial)
        self.assertEqual(self.calls[-2][1]["name"], "dag-ulw")
        method, params = self.calls[-1]
        self.assertEqual(method, "prompt.submit")
        message = params["text"]
        self.assertIn("action=repair run=build node=verify", message)
        self.assertNotIn("private-", repr(receipt) + message)
        with self.assertRaises(ValueError):
            self.action("retry", **retry)
        # Check the exact per-lane tool parameters against the real native route handler.
        args, _ = json.JSONDecoder().raw_decode(message.split("call omh_delegate_route ")[1])
        self.assertEqual(args["model"], "claude-sonnet-5-6")
        route = json.loads(omh_delegate_route_handler(args, session_id="stored", task_id="turn"))
        self.assertEqual(route["status"], "routed", route)
        self.assertEqual(route["applied"]["model"], args["model"])
        self.assertEqual(route["applied"]["provider"], "anthropic")
        self.assertFalse((self.omh / "routing" / "model-chains.json").exists())

    def test_no_duplicate_spoofed_stale_or_unapproved_retry(self):
        for extra in ({"confirmed": False}, {"choice": -1}, {"choice": True}, {"model": "not-permitted"}):
            request = dict(confirmation=self.action("options")["confirmation"], confirmed=True, choice=0)
            with self.assertRaises(ValueError):
                self.action("retry", **{**request, **extra})
        for method, obstruction in (("approval.pending", {"approvals": [{}]}),
                                    ("session.active_list", {"sessions": [{**self.live, "session_key": "other"}]}),
                                    ("subagent.list", {"subagents": [{}]})):
            token = self.action("options")["confirmation"]
            with patch.dict(self.replies, {method: obstruction}), self.assertRaises(ValueError):
                self.action("retry", confirmed=True, confirmation=token, choice=0)
        token = self.action("options")["confirmation"]
        self.config.write_text(self.initial + "delegation:\n  backend: profile_routes\n")
        with self.assertRaises(ValueError):
            self.action("retry", confirmed=True, confirmation=token, choice=0)
        token = self.action("options")["confirmation"]
        self.attempt["outcome"] = "accepted"
        self.assertFalse(self.save().get("repairable"))
        with self.assertRaises(ValueError):
            self.action("retry", confirmed=True, confirmation=token, choice=0)
        self.assertNotIn("prompt.submit", [m for m, _ in self.calls])

    def test_actual_omh_repair_keeps_the_failure_and_adds_an_unassigned_linked_node(self):
        choice = self.action("options")["choices"][1]
        repair = {"id": "new-check", "label": "Verify output in isolation", "category": choice["category"],
                  "role": "verify", "read_only": True,
                  "prompt": "TASK: isolate the failure\nDELIVERABLE: report\nSCOPE: read only\n"
                            "VERIFY: run pytest -q\nSTOP WHEN: reported"}
        current = dag_run.derive(self.record, [], self.now)
        added = dag_run.repair(self.record, current, "verify", [repair], self.now, strategy="Isolate the check")
        self.assertEqual(added, ["new-check"])
        self.save()
        existing, new = self.tasks.sessions["live"].dag["nodes"]
        self.assertEqual(existing["outcome"], "failed")
        self.assertFalse(existing.get("repairable"))
        self.assertEqual(new["repair_from"], "verify")
        self.assertEqual(new["depends_on"], [])
        self.assertNotIn("model", new)

    def test_no_override_for_parent_owned_or_pinned_nodes(self):
        self.record["fast"] = True
        self.node = self.save()
        self.assertEqual(self.action("options")["choices"], [{"category": "quick"}])
        self.record.pop("fast")
        self.entry["local"] = True
        self.node = self.save()
        self.assertEqual(self.action("options")["choices"], [{"category": "quick"}])
        self.record["paused_at"] = self.now
        self.assertFalse(self.save().get("repairable"))

    def test_backend_specific_routes_name_the_category_and_preserve_the_assigned_task(self):
        for backend in ("omh", "model_map"):
            config = self.initial + "delegation:\n  backend: " + backend + "\n"
            if backend == "model_map":
                config += ("  backends:\n    model_map:\n      options:\n        - name: sonnet\n"
                           "          provider: anthropic\n          model: claude-sonnet-5-6\n")
            self.config.write_text(config)
            picker = self.action("options")
            self.assertEqual(picker["backend"], backend)
            choice = picker["choices"][1]
            self.action("retry", confirmed=True, confirmation=picker["confirmation"], choice=1)
            message = self.calls[-1][1]["text"]
            self.assertIn("category=" + choice["category"], message)
            self.assertIn(choice["model"], message)
            self.assertNotIn("call omh_delegate_route", message)
            self.assertIn("option sonnet" if backend == "model_map" else "native OMH routing", message)

    def test_no_inferred_pass_from_tool_use_or_mismatched_receipts(self):
        self.record["criteria"] = [{"id": "tests", "text": "All pass", "check": "pytest -q"}]
        self.attempt["criteria"] = {"tests": "met"}
        node = self.save()
        self.assertTrue(node["verify_ran"])
        self.assertEqual(node["exit"], "error")
        self.assertEqual(node["tools"], {"terminal": 2})
        self.assertEqual(node["checks"][0]["status"], "unobserved")
        self.attempt["outcome"] = "accepted"
        proof = {"check": "other", "status": "passed", "tree_digest": "private-tree"}
        self.attempt["observed_criteria"] = {"tests": proof}
        self.assertEqual(self.save()["checks"][0]["status"], "unobserved")
        proof["check"] = "pytest -q"
        node = self.save()
        self.assertEqual(node["checks"][0]["status"], "met")
        self.assertNotIn("private-", repr(node))
        self.attempt["handoff_checked"] = False
        self.assertEqual(self.save()["checks"][0]["status"], "unobserved")

    def test_worker_route_mismatch_and_fallback_remain_visible(self):
        lane = {"id": "lane", "dag_node": "verify", "title": "Check", "model": "observed",
                "category_source": "route_model_mismatch", "session_tail": "child", "effort": "high",
                "route_backend": "omh", "route_origin": "fallback"}
        view = dag_view({"dag_run": "build", "owner_session_id": "stored", "nodes": [lane]},
                        {"run": "build", "owner_session_id": "stored", "state": "running"})
        node = view["nodes"][0]
        self.assertEqual(node["model"], "observed")
        self.assertTrue(node["route_mismatch"])
        self.assertEqual(node["route_origin"], "fallback")
        self.assertEqual(node["effort"], "high")

    def test_fast_parent_check_renders_only_a_bound_receipt_without_promoting_the_verdict(self):
        self.record["fast"] = True
        self.record["criteria"] = [{"id": "check", "text": "All tests pass", "check": "pytest -q"}]
        self.attempt["token"] = "attemptA"
        self.node = self.save()
        self.assertNotIn("worker", self.node)
        self.assertTrue(self.node["runner_checks"])
        kanban_dag_evidence.record_observed_receipt(
            self.omh, dispatch_digest=kanban_dag_evidence._binding(self.record, "verify"),
            run="build", node="verify", attempt_token="attemptA", criterion="check", check="pytest -q",
            tree_digest="tree:" + "b" * 64, status="skipped", source="omh_gather_evidence", exit_code=5)
        result = self.action("commands")
        self.assertEqual(result["commands"][0]["receipt"], "skipped")
        self.assertEqual(result["commands"][0]["exit"], 5)
        self.assertNotIn("attemptA", repr(result))
        self.assertEqual(result["dag"]["nodes"][0]["checks"][0]["status"], "unobserved")
        self.attempt["token"] = "attemptB"
        self.node = self.save()
        self.assertEqual(self.action("commands")["commands"], [])

    def test_commands_require_the_full_ledger_identity_matching_parent_and_attempt(self):
        path = delegation_ledger.ledger_path(self.omh, "stored")
        path.parent.mkdir(parents=True)
        child = {"parent_session_id": "stored", "child_session_id": "child_same", "subagent_id": "sa-child",
                 "dag": {"run": "build", "node": "verify", "attempt": 1}, "started_at": self.now - 4}
        ledger = {"schema_version": delegation_ledger.LEDGER_SCHEMA_VERSION, "session_id": "stored",
                  "children": [child], "updated_at": self.now}
        path.write_text(json.dumps(ledger))
        db = sqlite3.connect(self.home / "state.db")
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE sessions (id TEXT PRIMARY KEY, parent_session_id TEXT, model_config TEXT);
            CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, tool_calls TEXT,
                                   tool_call_id TEXT, tool_name TEXT, content TEXT);
            INSERT INTO sessions VALUES ('child_same', 'stored', '{}'), ('foreign_same', 'other', '{}');
        """)
        for sid in ("child_same", "foreign_same"):
            calls = [{"id": "call", "function": {"name": "terminal", "arguments": '{"command":"pytest -q"}'}}]
            result = {"output": "Failed" if sid == "child_same" else "private-log", "exit_code": 1}
            db.execute("INSERT INTO messages VALUES (NULL, ?, 'assistant', ?, NULL, NULL, 'private')",
                       (sid, json.dumps(calls)))
            db.execute("INSERT INTO messages VALUES (NULL, ?, 'tool', NULL, 'call', 'terminal', ?)",
                       (sid, json.dumps(result)))
        checks = [{"command": "npm test", "exit_code": 0, "passed": False, "output_tail": "password=private"}]
        db.execute("INSERT INTO messages VALUES (NULL,'child_same','tool',NULL,'run','omh_gather_evidence',?)",
                   (json.dumps({"results": checks}),))
        db.commit()
        self.node = self.save()
        self.assertEqual(self.node["worker"], "same")
        self.assertNotIn("pytest", repr(self.node))
        results = self.action("commands")["commands"]
        self.assertEqual(results[0], {"tool": "terminal", "command": "pytest -q", "exit": 1,
                                     "output": "Failed", "passed": None})
        self.assertEqual(results[1]["output"], "[redacted]")
        self.assertIs(results[1]["passed"], False)
        self.assertNotIn("private", repr(results))
        db.execute("UPDATE sessions SET parent_session_id = 'foreign'")
        db.commit()
        self.assertEqual(self.action("commands")["commands"], [])
