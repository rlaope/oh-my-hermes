"""Desktop task contract, with disposable real OMH runs, checkpoints and Todos."""

from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

from omh.plugin_bundle.omh import dag_run, persistent_input, todo_store
from task_views import dag_view
from tasks import Tasks


class TaskTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name) / "hermes"
        self.home.mkdir()
        self.omh = Path(directory.name) / "omh"
        self.omh.mkdir()
        self.env = {"HERMES_HOME": str(self.home), "OMH_HOME": str(self.omh)}
        self.calls, self.events = [], []
        self.replies = {
            "session.active_list": {"sessions": [{"id": "live", "session_key": "stored", "status": "idle"}]},
            "session.control.read": {"control": {"goal": None, "loop": None}},
            "approval.pending": {"approvals": []}, "subagent.list": {"subagents": []},
            "prompt.submit": {"status": "queued", "admission_id": "ticket"},
            "session.interrupt": {"status": "ok"},
            "commands.catalog": {"categories": [], "skills": {"/dag-ulw": {}, "/ulw-work": {}}},
            "command.dispatch": {"type": "skill", "message": "Resolved skill text"},
        }
        self.tasks = Tasks(self.call, lambda *args: self.events.append(args), self.env)
        self.tasks.open("live", "stored", [])
        self.addCleanup(self.tasks.close)

    def call(self, method, params):
        self.calls.append((method, params))
        return self.replies[method]

    def run_command(self, command, **extra):
        return self.tasks.handle("tasks.command", {"session_id": "live", "text": command, **extra})

    def event(self, kind, **data):
        self.tasks.event(kind, {"session_id": "live", "admission_id": "ticket", **data})

    def view(self):
        return self.tasks.handle("tasks.get", {"session_id": "live"})

    def prompts(self):
        return [r for method, r in self.calls if method == "prompt.submit"]

    def test_stored_id_change_keeps_the_live_task_pump_attached(self):
        previous = self.tasks.sessions["live"].controller
        self.tasks.open("live", "compacted", [])
        replacement = self.tasks.sessions["live"].controller
        self.assertIsNot(replacement, previous)
        self.assertEqual(replacement.stored, "compacted")
        with patch.object(replacement, "tick") as tick:
            self.tasks.tick()
            tick.assert_called_once_with()

    def test_authoritative_todos_ignore_partial_updates_stale_revisions_and_foreign_events(self):
        items = [{"id": "1", "content": "Read", "status": "completed"},
                 {"id": "2", "content": "Build", "status": "in_progress", "parent": "1"}]
        self.tasks.open("live", "stored", [], {"revision": 2, "todos": items})
        self.event("tool.start", name="todo_list", args={"todos": [items[0]]})
        self.event("tool.complete", name="todo_list", result={"todos": [items[1]]}, is_error=True)
        self.event("todo.updated", revision=1, todos=[])
        self.event("todo.updated", revision=3, todos=[{"id": "1", "status": "completed"}])
        self.tasks.event("todo.updated", {"session_id": "foreign", "revision": 4, "todos": []})
        self.assertEqual(self.run_command("/todos")["todos"], items)
        self.event("todo.updated", revision=3, todos=[])
        self.event("tool.complete", name="todo", result={"todos": items})
        self.assertEqual(self.view()["todos"], [])
        self.assertEqual(self.calls, [])

    def test_history_and_omh_projection_are_alternatives(self):
        record = todo_store.build_todo_record(
            "Scope", [{"state": "active", "text": "Current"}, {"state": "pending", "text": "Later",
            "blocked_reason": "Awaiting review", "depth": 1}], source="user", session_ref="stored")
        todo_store.write_todo(self.omh, record)
        rows = self.view()["todos"]
        self.assertEqual([row["status"] for row in rows], ["in_progress", "blocked"])
        self.assertEqual(rows[1]["parent"], rows[0]["id"])
        self.assertEqual(self.tasks.open("foreign", "elsewhere", [])["todos"], [])
        self.tasks.open("live", "stored", [{"role": "tool", "name": "todo", "content":
            '{"todos":[{"id":"n","content":"Read","status":"cancelled"}]}'}])
        self.assertEqual(self.view()["todos"], [{"id": "n", "content": "Read", "status": "cancelled"}])

    def test_todo_timing_tracks_live_transitions_only_once_per_attempt(self):
        pending = {"id": "one", "content": "Build", "status": "pending"}
        active = {**pending, "status": "in_progress"}
        done = {**pending, "status": "completed"}
        self.event("todo.updated", revision=1, todos=[pending])
        self.assertEqual(self.view()["todos"], [pending])
        with patch("tasks.time.time", return_value=100.5):
            self.event("tool.complete", name="todo_list", args={"todos": [active]},
                       result={"revision": 2, "todos": [active]})
        published = len(self.events)
        self.event("todo.updated", revision=2, todos=[active], timestamp=103)
        self.event("todo.updated", revision=3, todos=[active], timestamp=110)
        self.assertEqual(self.view()["todos"], [{**active, "started_at": 100.5}])
        self.assertEqual(len(self.events), published)
        self.event("todo.updated", revision=4, todos=[done], timestamp=127)
        self.event("todo.updated", revision=5, todos=[done], timestamp=150)
        self.assertEqual(self.run_command("/todos")["todos"],
                         [{**done, "started_at": 100.5, "completed_at": 127}])
        self.event("todo.updated", revision=6, todos=[active], timestamp=190)
        self.assertEqual(self.view()["todos"], [{**active, "started_at": 190}])
        self.event("todo.updated", revision=7, todos=[pending])
        self.assertEqual(self.view()["todos"], [pending])
        self.event("todo.updated", revision=8, todos=[active], timestamp=200)
        replacement = {**active, "content": "Check"}
        self.event("todo.updated", revision=9, todos=[replacement], timestamp=210)
        self.assertEqual(self.view()["todos"], [replacement])

    def test_todo_snapshots_gaps_reads_and_unchanged_restored_items_never_start_clocks(self):
        active = {"id": "one", "content": "Build", "status": "in_progress"}
        self.tasks.open("live", "stored", [], {"revision": 2, "todos": [active]})
        self.event("todo.updated", revision=3, todos=[active])
        self.assertEqual(self.view()["todos"], [active])
        self.event("todo.updated", revision=4, todos=[])
        self.event("todo.updated", revision=6, todos=[active])
        self.assertEqual(self.view()["todos"], [active])
        self.event("todo.updated", revision=7, todos=[])
        self.event("tool.complete", name="todo_list", args={}, revision=8, todos=[active])
        self.event("todo.updated", revision=8, todos=[active])
        self.assertEqual(self.view()["todos"], [active])
        self.event("todo.updated", revision=9, todos=[{**active, "status": "completed"}], timestamp=300)
        self.assertEqual(self.view()["todos"], [{**active, "status": "completed", "completed_at": 300}])

    def test_restore_uses_timestamped_results_matching_the_authoritative_snapshot(self):
        active = {"id": "one", "content": "Build", "status": "in_progress"}
        done = {**active, "status": "completed"}
        snapshot = {"revision": 2, "todos": [done]}
        history = [
            {"role": "tool", "tool_name": "todo_list", "timestamp": 100, "content":
                '{"revision":1,"todos":[{"id":"one","content":"Build","status":"in_progress"}]}'},
            {"role": "tool", "name": "todo", "timestamp": 150, "result": snapshot},
            {"role": "tool", "name": "todo", "timestamp": 190, "result": snapshot},
        ]
        rows = self.tasks.open("live", "stored", history, snapshot)["todos"]
        self.assertEqual(rows, [{**done, "started_at": 100, "completed_at": 150}])
        self.assertEqual(self.tasks.open("live", "stored", [], snapshot)["todos"], rows)
        newer = {"revision": 5, "todos": [done]}
        self.assertEqual(self.tasks.open("other", "other", history, newer)["todos"], [done])
        self.assertEqual(self.tasks.open("missing", "missing", history[1:], snapshot)["todos"], [done])

    def test_native_todo_timestamps_reject_invalid_pairs_pending_and_future_times(self):
        active = {"id": "one", "content": "Build", "status": "in_progress"}
        self.tasks.open("live", "stored", [], {"revision": 1, "todos": [
            {**active, "started_at": 101.2},
            {**active, "id": "two", "started_at": True},
            {**active, "id": "three", "started_at": float("nan")},
            {**active, "id": "four", "status": "pending", "started_at": 50},
            {**active, "id": "five", "started_at": time.time() * 1000},
            {**active, "id": "six", "status": "completed", "started_at": 102, "completed_at": 100},
        ]})
        first, *other = self.view()["todos"]
        self.assertEqual(first["started_at"], 101.2)
        self.assertTrue(all("started_at" not in row for row in other))
        self.assertEqual(other[-1]["completed_at"], 100)

    def test_omh_evidence_windows_only_count_if_observed_active(self):
        opened, closed = "2025-01-01T00:00:00Z", "2025-01-01T00:01:00Z"
        items = [{"state": "active", "text": "Build", "window_start": opened},
                 {"state": "pending", "text": "Check", "window_start": opened}]

        def write():
            record = todo_store.build_todo_record("Scope", items, source="user", session_ref="stored")
            todo_store.write_todo(self.omh, record)

        write()
        current, waiting = self.view()["todos"]
        self.assertEqual(current["started_at"], 1735689600)
        self.assertNotIn("started_at", waiting)
        for item in items:
            item.update(state="done", done_at=closed)
        write()
        first, second = self.view()["todos"]
        self.assertEqual(first["completed_at"] - first["started_at"], 60)
        self.assertNotIn("started_at", second)
        self.assertEqual(second["completed_at"], 1735689660)
        self.assertEqual(self.view()["todos"], [first, second])

    def test_disposable_real_dag_and_session_specificity(self):
        now = time.time()
        path = dag_run.record_path(self.omh, "stored", "build")
        path.parent.mkdir(parents=True)
        items = [{"id": "one", "label": "Read", "prompt": "Read the input", "category": "quick",
                  "depends_on": [], "write_scope": [], "attempts": []},
                 {"id": "two", "label": "Check", "prompt": "Check the input", "category": "quick",
                  "depends_on": ["one"], "write_scope": [], "attempts": []}]
        items[0]["attempts"] = [{"n": 1, "handed_out_at": now - 3, "settled_at": now - 1,
                                 "outcome": "accepted", "token": "private-evidence-key"}]
        dag_run.write_run(path, {"schema_version": dag_run.DAG_SCHEMA_VERSION, "run": "build",
            "session_id": "stored", "name": "Build", "created_at": now - 10, "updated_at": now,
            "repairs": {}, "nodes": items})
        self.event("tool.complete", name="omh_dag")
        state = self.view()
        self.assertEqual(state["dag"]["run_id"], "build")
        self.assertEqual(state["dag"]["nodes"][1]["depends_on"], ["one"])
        self.assertNotIn("model", state["dag"]["nodes"][0])
        self.assertEqual(state["dag"]["nodes"][0]["attempt"], 1)
        self.assertNotIn("private-evidence-key", repr(state))
        self.assertEqual(state["todos"], [])
        self.assertIsNone(self.tasks.open("foreign", "elsewhere", [])["dag"])
        self.assertEqual(self.tasks.open("live", "stored", [])["dag"], state["dag"])
        self.assertFalse(self.calls)

    def test_returned_is_not_completed_and_no_model_inheritance(self):
        graph = {"dag_run": "run", "owner_session_id": "stored", "nodes": [
            {"id": "0", "title": "Read", "dag_node": "one", "state": "dispatched", "status": "returned",
             "session_tail": "abc", "model": "observed"},
            {"id": "1", "title": "Read", "dag_node": "two", "state": "waiting", "model": "desired"}]}
        entry = {"run": "run", "owner_session_id": "stored", "state": "running"}
        a, b = dag_view(graph, entry)["nodes"]
        self.assertEqual(a["model"], "observed")
        self.assertNotEqual(a["status"], "completed")
        self.assertNotIn("model", b)
        self.assertIsNone(dag_view(graph, {**entry, "owner_session_id": "foreign"}))

    def test_workflows_resolve_skill_and_reject_command_collisions(self):
        self.assertIsNone(self.run_command("/dag")["dag"])
        self.assertTrue(self.run_command("/dag fix the release tests")["submitted"])
        self.assertEqual(self.calls[-2][1]["name"], "dag-ulw")
        self.assertEqual(self.prompts()[0]["text"], "Resolved skill text")
        self.assertTrue(self.run_command("/agents fix the release tests")["submitted"])
        self.assertEqual(self.calls[-2][1]["name"], "ulw-work")
        self.replies["commands.catalog"]["categories"] = [{"pairs": [["/dag-ulw", "quick command"]]}]
        with self.assertRaisesRegex(ValueError, "Another Hermes command"):
            self.run_command("/dag fix the release tests")
        self.assertEqual(len(self.prompts()), 2)

    def test_foreground_uses_real_checkpoint_and_admitted_turn(self):
        result = self.run_command("/persistent start Complete the reading")
        self.assertEqual(result["admission_id"], "ticket")
        self.assertEqual(result["persistent"]["turns"], 1)
        self.event("message.start")
        self.event("message.complete", status="complete", text="Read.\nPersistent: continue")
        self.assertEqual(self.view()["persistent"]["state"], "waiting")
        mode = self.tasks.sessions["live"].controller.mode
        with patch.object(mode, "due_in", return_value=0):
            self.tasks.tick()
            self.tasks.tick()
        self.assertEqual(len(self.prompts()), 2)
        self.event("message.start")
        self.event("message.complete", status="complete", text="Done.\nPersistent: complete")
        status = self.run_command("/persistent status")["persistent"]
        self.assertEqual(status["status"], "completed")
        self.assertEqual(status["review"], "unverified")
        checkpoint = persistent_input.state_path(self.omh, self.home, "stored")
        self.assertNotIn("Complete the reading", checkpoint.read_text())

    def test_timeline_is_private_and_freezes_duration_and_session_spend_on_reopen(self):
        with patch("timeline.session_cost", side_effect=[{}, {"usd": 0.25, "partial": True, "estimated": True}]) as cost:
            self.run_command("/persistent start do not retain these words")
            self.event("message.start")
            mode = self.tasks.sessions["live"].controller.mode
            with patch.object(mode, "_clock", return_value=mode._record["started"] + 17):
                self.event("message.complete", status="complete", text="All done.\nPersistent: complete")
            for _ in range(5):
                snapshot = self.view()["persistent"]
            self.assertEqual(cost.call_count, 2)
            self.assertEqual([item["state"] for item in snapshot["timeline"]], ["active", "done"])
            self.assertEqual(snapshot["duration_seconds"], 17)
            history = persistent_input.state_path(self.omh, self.home, "stored").with_suffix(".desktop-history")
            self.assertNotIn("these words", history.read_text())
            self.assertNotIn("All done", history.read_text())
            self.tasks.close()
            restored = self.tasks.open("live", "stored", [])["persistent"]
            self.assertEqual(restored["elapsed_seconds"], 17)
            self.assertEqual(restored["session_cost"], {"usd": 0.25, "partial": True, "estimated": True})
            self.assertEqual(restored["timeline"], snapshot["timeline"])
        self.run_command("/persistent start Another goal")
        self.assertEqual(len(self.view()["persistent"]["timeline"]), 1)

    def test_unavailable_timeline_does_not_interfere_with_control_or_claim_old_duration(self):
        self.run_command("/persistent start Review files")
        self.event("message.start")
        self.event("message.complete", status="complete", text="Done.\nPersistent: complete")
        self.tasks.close()
        history = persistent_input.state_path(self.omh, self.home, "stored").with_suffix(".desktop-history")
        history.write_text("malformed")
        restored = self.tasks.open("live", "stored", [])["persistent"]
        self.assertEqual(restored["status"], "completed")
        self.assertIsNone(restored["elapsed_seconds"])
        self.assertFalse(restored["timeline_saved"])
        self.assertEqual(restored["session_cost"], {})
        self.assertEqual(history.read_text(), "malformed")

    def test_missing_or_wrong_admission_never_replays(self):
        self.replies["prompt.submit"] = {"status": "queued"}
        self.assertFalse(self.run_command("/persistent start investigate logs")["submitted"])
        self.assertEqual(self.view()["persistent"]["status"], "paused")
        self.run_command("/persistent stop")
        self.replies["prompt.submit"] = {"status": "queued", "admission_id": "ticket"}
        self.run_command("/persistent start investigate logs")
        self.event("message.start")
        self.event("tool.complete", name="terminal", admission_id="other", result={"exit_code": 0})
        self.event("message.complete", status="complete", text="Persistent: continue")
        self.tasks.tick()
        self.assertEqual(self.view()["persistent"]["status"], "paused")
        self.assertEqual(len(self.prompts()), 2)

    def test_decision_and_switch_suspend_and_only_owned_turn_interrupts(self):
        self.run_command("/persistent start review notes")
        self.event("message.start")
        self.event("decision")
        self.assertEqual(self.view()["persistent"]["status"], "paused")
        self.event("message.complete", status="complete", text="Persistent: continue")
        self.run_command("/persistent resume")
        self.assertEqual(len(self.prompts()), 2)
        self.tasks.handle("tasks.leave", {"session_id": "live"})
        self.assertEqual(self.view()["persistent"]["status"], "paused")
        self.run_command("/persistent stop")
        self.event("message.start", admission_id="foreign")
        self.assertNotIn("session.interrupt", [m for m, _ in self.calls])
        self.event("message.complete", admission_id="foreign")
        self.run_command("/persistent start check notes")
        self.event("message.start")
        self.run_command("/persistent stop")
        self.assertEqual(self.calls[-1], ("session.interrupt", {"session_id": "live"}))

    def test_restore_requires_explicit_resume_and_disconnect_does_not_resubmit(self):
        self.run_command("/persistent start review notes")
        self.event("message.start")
        self.event("message.complete", status="complete", text="Persistent: continue")
        self.tasks.close()
        self.tasks.open("live", "stored", [])
        self.tasks.tick()
        self.assertEqual(self.view()["persistent"]["status"], "paused")
        self.assertEqual(len(self.prompts()), 1)

    def test_conflicting_native_goal_and_profile_policy_are_enforced(self):
        self.replies["session.control.read"] = {"control": {"goal": {"status": "active"}}}
        with self.assertRaisesRegex(ValueError, "Hermes goal"):
            self.run_command("/persistent start check status")
        (self.home / "config.yaml").write_text("plugins:\n  entries:\n    omh:\n      settings:\n        persistent_mode: off\n")
        with self.assertRaisesRegex(ValueError, "disabled"):
            self.run_command("/persistent start check status")
        self.assertFalse(self.prompts())

    def test_direct_draft_and_cached_session_switch(self):
        self.run_command("/persistent start")
        self.tasks.handle("tasks.draft", {"session_id": "live", "active": True})
        with self.assertRaisesRegex(ValueError, "pending input"):
            self.run_command("/persistent start explain the note")
        result = self.run_command("/persistent start explain the note", from_draft=True)
        self.assertTrue(result["submitted"])
        self.event("message.start")
        self.tasks.event("error", {})
        self.assertEqual(self.view()["persistent"]["status"], "paused")
        self.tasks.handle("tasks.leave", {"session_id": "live"})
        self.assertEqual(self.tasks.current, "")
        self.view()
        self.assertEqual(self.tasks.current, "live")

    @patch("task_persistent.KanbanClient")
    def test_background_requires_matching_confirmation_and_receipt(self, kanban):
        client = kanban.return_value
        client.board.return_value = "default"
        cmd = "/persistent background check tests"
        self.assertIn("confirmation", self.run_command(cmd))
        client.create_persistent_task.assert_not_called()
        with self.assertRaises(ValueError):
            self.run_command(cmd + " another", confirmed=True)
        self.run_command(cmd)
        client.create_persistent_task.return_value = "No confirmed task receipt. Check Hermes Kanban before retrying."
        result = self.run_command(cmd, confirmed=True)
        self.assertEqual(result["background"], [])
        self.run_command(cmd)
        client.create_persistent_task.return_value = (
            "Hermes Kanban task t_abcd · ready. Check /persistent status t_abcd default. ")
        result = self.run_command(cmd, confirmed=True)
        self.assertEqual(result["background"][0]["task_id"], "t_abcd")
        client.create_persistent_task.assert_called_with("default", "stored", "check tests")
        client.persistent_task_status.return_value = "Persistent task t_abcd · completed · Kanban done · strategy initial"
        result = self.run_command("/persistent status t_abcd default")
        self.assertEqual(result["background"][0]["status"], "completed")
        self.assertFalse(self.prompts())

    def test_error_and_interrupt_clear_busy_and_ticket_for_resume(self):
        for event_name, payload in (
            ("error", {"session_id": "live"}),
            ("session.interrupted", {"session_id": "live"}),
            ("error", {}),
        ):
            with self.subTest(event=event_name, scoped=bool(payload)):
                self.run_command("/persistent start recover after failure")
                self.event("message.start")
                self.tasks.event(event_name, payload)
                self.assertEqual(self.view()["persistent"]["status"], "paused")
                resumed = self.run_command("/persistent resume")
                self.assertTrue(resumed["submitted"])
                self.event("message.start")
                self.event("message.complete", status="complete", text="Persistent: done")


if __name__ == "__main__":
    unittest.main()
