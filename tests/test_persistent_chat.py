"""Gateway admission meets the shared objective store and the native Kanban command boundary."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from _local_package import load_local_package
from _module_patch import patch_modules

load_local_package()

from omh.plugin_bundle.omh import persistent_chat as chat, persistent_objectives as ledger  # noqa: E402


class ChatWorker(unittest.TestCase):
    """Run the actual file locks, checkpoint store and profile policy with a local test board."""

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.home = self.root / "profiles" / "writer"
        self.home.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, {"HERMES_HOME": str(self.home), "OMH_HOME": str(self.root / "omh")}, clear=True))
        self.source = NS(platform=NS(value="telegram"), user_id="private-user", chat_id="private-chat", chat_type="dm")
        self.scope = ledger.digest("one user in one chat")
        self.notify = Mock()
        self.enterContext(patch_modules({"hermes_cli": NS(kanban_db_notify=self.notify)}))
        self.cards = {}
        self.host = NS(kanban_home=lambda: self.root, kanban_db_path=self.board_path, create_task=self.create,
                       get_task=self.get, archive_task=lambda c, t: self.transition(c, t, "archived"),
                       block_task=lambda c, t, **kw: self.transition(c, t, "blocked"),
                       unblock_task=lambda c, t: self.transition(c, t, "ready"))
        self.enterContext(patch.object(chat, "_host", return_value=(self.host, NS(connect_closing=self.connect))))

    def board_path(self, *, board):
        base = self.root if board == "default" else self.root / "kanban" / "boards" / board
        return base / "kanban.db"

    @contextmanager
    def connect(self, *, board):
        conn = sqlite3.connect(self.board_path(board=board))
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, idempotency_key TEXT)")
            yield conn
        finally:
            conn.close()

    def create(self, conn, **kwargs):
        identifier = f"t_{len(self.cards) + 1:08x}"
        conn.execute("INSERT INTO tasks VALUES (?, ?)", (identifier, kwargs["idempotency_key"]))
        conn.commit()
        self.cards[identifier] = NS(id=identifier, status="ready", **kwargs)
        return identifier

    def get(self, conn, task_id):
        if conn.execute("SELECT id FROM tasks WHERE id=?", (task_id,)).fetchone() is not None:
            return self.cards[task_id]
        return None

    def transition(self, conn, task_id, state):
        self.get(conn, task_id).status = state
        return True

    def send(self, action, objective="", *, scope=None):
        return chat.execute(self.home, self.source, scope or self.scope, action, objective)

    def test_one_chat_owns_one_worker_with_verifiable_bounded_progress(self):
        start = self.send("start", "Private objective")
        self.assertIn("🟢 Persistent · queued", start)
        self.assertNotIn("t_00000001", start)
        self.assertNotIn("Private objective", start)
        task = self.cards["t_00000001"]
        self.assertEqual((task.assignee, task.goal_mode, task.goal_max_turns, task.max_retries), ("writer", True, 50, 2))
        self.assertEqual((task.workspace_kind, task.max_runtime_seconds), ("scratch", 7200))
        self.assertTrue(task.body.endswith("Private objective"))
        self.assertIn("queued", self.send("background", "Private objective"))
        self.assertIn("unfinished", self.send("start", "another objective"))
        self.assertEqual(len(self.cards), 1)
        sub = self.notify.add_notify_sub
        sub.assert_called_once()
        self.assertEqual(sub.call_args.kwargs["delivery_mode"], "notify")
        self.assertEqual(sub.call_args.kwargs["chat_id"], self.source.chat_id)
        self.assertEqual(sub.call_args.kwargs["notifier_profile"], "writer")
        task.status, task.current_run_id, task.claim_lock = "running", 11, "active"
        dispatch = chat.dispatch_binding(board=task.board, db=self.board_path(board=task.board),
                                         task_id=task.id, kanban_run_id=task.current_run_id)
        with ledger.checkpoint(self.home, task.board, task.idempotency_key) as row:
            row.update(state="running", turns=4, sessions=["one", "two"], strategy="isolate-regression",
                       dispatch=dispatch,
                       runs=[dict(session="one", run="old"), dict(session="two", run="new")])
        status = self.send("status")
        for value in ("running in the background", "isolating the failure", "4/50 turns used", "/persistent pause"):
            self.assertIn(value, status)
        # A historical link, even two links, is no evidence of a live plan.
        for private in ("DAG", "sessions", task.id, task.idempotency_key, self.scope, "Private objective"):
            self.assertNotIn(private, status)
        task.claim_expires = 1
        self.assertIn("waiting for worker confirmation", self.send("status"))
        self.assertNotIn("isolating the failure", self.send("status"))
        for path in (self.home / "omh-persistent").rglob("*.json"):
            text = path.read_text(encoding="utf-8")
            for private in ("Private objective", self.source.user_id, self.source.chat_id):
                self.assertNotIn(private, text)

    def test_the_chat_that_asked_is_noted_as_who_filed_the_card(self):
        with patch.object(chat.kanban_lifecycle, "note_filing") as note:
            chat.execute(self.home, self.source, self.scope, "start", "Check the build", session="chat-1")
        self.assertEqual({key: note.call_args.kwargs[key] for key in ("omh_home", "hermes_home", "task_id", "session_id")},
                         {"omh_home": self.root / "omh", "hermes_home": self.home, "task_id": "t_00000001", "session_id": "chat-1"})

    def test_a_task_starts_without_a_note_where_omh_has_no_home(self):
        with patch.object(chat.runtime_paths, "resolve_homes", side_effect=chat.runtime_paths.RuntimeBindingError("no home")):
            self.assertIn("🟢 Persistent · queued", self.send("start", "Check the build"))
            self.assertIn("queued", self.send("status"))
        self.notify.add_notify_sub.assert_called_once()

    def test_a_card_somebody_else_filed_under_the_key_is_not_noted(self):
        def handed_back(conn, **kwargs):
            with self.connect(board=kwargs["board"]) as other:
                return self.create(other, **kwargs)

        self.host.create_task = handed_back
        with patch.object(chat.kanban_lifecycle, "note_filing") as note:
            self.assertIn("queued", chat.execute(self.home, self.source, self.scope, "start", "Check the build", session="chat-1"))
        note.assert_not_called()

    def test_sender_mismatch_and_foreign_board_changes_never_authorize_a_control(self):
        self.send("start", "Check the build")
        self.assertIn("No persistent task", self.send("stop", scope=ledger.digest("other sender")))
        task = self.cards["t_00000001"]
        for field, value in (("assignee", "other"), ("workspace_kind", "dir"), ("body", "changed"),
                             ("idempotency_key", "foreign"), ("goal_mode", False)):
            with patch.object(task, field, value), self.assertRaises(ValueError):
                self.send("stop")
        self.assertEqual(task.status, "ready")
        folder = self.home / "omh-persistent" / "chats"
        ref = json.loads((folder / (self.scope + ".json")).read_text())
        forged = ledger.digest("forged chat")
        (folder / (forged + ".json")).write_text(json.dumps(dict(ref, scope=forged)))
        with self.assertRaises(ValueError):
            self.send("stop", scope=forged)
        self.assertEqual(task.status, "ready")

    def test_restores_exact_native_task_after_crash_between_create_and_bind(self):
        with patch.object(ledger, "bind", side_effect=OSError), self.assertRaises(OSError):
            self.send("start", "Check the build")
        task = self.cards["t_00000001"]
        self.assertFalse(ledger.snapshot(self.home, task.board, task.idempotency_key)["task_id"])
        self.assertIn("queued", self.send("status"))
        self.assertEqual(ledger.snapshot(self.home, task.board, task.idempotency_key)["task_id"], task.id)
        self.assertIn("paused by you", self.send("pause"))
        self.assertIn("/persistent resume", self.send("status"))
        self.assertEqual(task.status, "blocked")
        self.assertIn("queued", self.send("resume"))
        self.assertEqual(task.status, "ready")
        self.assertEqual(len(self.cards), 1)

    def test_stale_archived_or_disabled_board_refuses_start_and_controls_stay_pinned(self):
        base = self.root / "kanban" / "boards" / "work"
        base.mkdir(parents=True)
        selector = self.root / "kanban" / "current"
        selector.write_text("other")
        with self.assertRaises(ValueError):
            self.send("start", "Check the build")
        selector.write_text("work")
        marker = base / "board.json"
        for value in ('{"archived":true}', '{"dispatch_enabled":false}', "[", "false"):
            marker.write_text(value)
            with self.assertRaises(ValueError):
                self.send("start", "Check the build")
        marker.write_text("{}")
        self.send("start", "Check the build")
        selector.write_text("default")
        marker.write_text('{"dispatch_enabled":false}')
        self.assertIn("paused", self.send("pause"))
        self.assertNotIn("/persistent resume", self.send("status"))
        with self.assertRaises(ValueError):
            self.send("resume")
        self.assertIn("stopped", self.send("stop"))
        self.assertEqual(self.cards["t_00000001"].status, "archived")
        self.assertFalse((self.root / "kanban.db").exists())

    def test_recovery_never_resets_the_budget_or_bypasses_policy(self):
        self.send("start", "Review deployment")
        task = self.cards["t_00000001"]
        self.send("pause")
        config = self.home / "config.yaml"
        for leaf in ("persistent_mode: off", "persistent_max_rounds: 4", "persistent_max_spend_usd: 4"):
            config.write_text("plugins:\n  entries:\n    omh:\n      settings:\n        " + leaf + "\n")
            self.assertNotIn("/persistent resume", self.send("status"))
            self.assertNotIn("queued", self.send("resume"))
            self.assertEqual(task.status, "blocked")
        config.unlink()
        with patch.object(self.host, "unblock_task", return_value=False):
            self.assertIn("Cannot resume", self.send("resume"))
        self.assertEqual(ledger.snapshot(self.home, task.board, task.idempotency_key)["state"], "paused")
        with ledger.checkpoint(self.home, task.board, task.idempotency_key) as row:
            row["turns"] = row["max_turns"]
        self.assertIn("Cannot resume", self.send("resume"))
        self.assertIn("limit was reached", self.send("status"))
        self.assertNotIn("/persistent resume", self.send("status"))
        self.assertEqual(task.status, "blocked")
        config.write_text("plugins:\n  entries:\n    omh:\n      settings:\n        persistent_mode: off\n")
        self.assertIn("stopped", self.send("stop"))
        self.assertEqual(task.status, "archived")

    def test_chat_status_uses_only_known_reasons_and_actionable_controls(self):
        self.send("start", "Do not publish this objective")
        task = self.cards["t_00000001"]
        task.status = "blocked"
        task.block_kind = "needs_input"
        with ledger.checkpoint(self.home, task.board, task.idempotency_key) as row:
            row.update(state="paused", reason="Private credentials must not appear", strategy="secret")
        reply = self.send("status")
        self.assertIn("your input is needed", reply)
        self.assertIn("/persistent resume", reply)
        for value in ("Private", "secret", task.id, "Do not publish"):
            self.assertNotIn(value, reply)
        with ledger.checkpoint(self.home, task.board, task.idempotency_key) as row:
            row["pending"] = ["op"]
        self.assertIn("confirmation", self.send("status"))
        self.assertNotIn("/persistent resume", self.send("status"))
        self.assertIn("Cannot resume", self.send("resume"))
        with ledger.checkpoint(self.home, task.board, task.idempotency_key) as row:
            row.update(pending=[], reason="Strategy limit reached. Review the remaining criteria.")
        self.assertIn("strategy limit", self.send("status"))
        self.assertNotIn("/persistent resume", self.send("status"))
        self.assertIn("Cannot resume", self.send("resume"))
        self.assertIn("stopped", self.send("stop"))
        self.assertNotIn("resume", self.send("status"))

    def test_verification_requires_confirmed_completion_and_review(self):
        self.send("start", "Check the result")
        task = self.cards["t_00000001"]
        task.status = "done"
        with ledger.checkpoint(self.home, task.board, task.idempotency_key) as row:
            row.update(state="completed", review="unverified")
        self.assertIn("result unverified", self.send("status"))
        with ledger.checkpoint(self.home, task.board, task.idempotency_key) as row:
            row.update(review="passed")
        self.assertIn("verification and independent review passed", self.send("status"))
        task.status = "review"
        self.assertIn("waiting for review", self.send("status"))
        self.assertNotIn("passed", self.send("status"))

    def test_slack_status_is_scoped_to_the_request_and_subscribes_no_unscoped_notifications(self):
        self.source.platform.value = "slack"
        self.source.scope_id = "T123"
        result = self.send("start", "Check the build")
        self.assertIn("queued", result)
        self.assertIn("Check /persistent status", result)
        self.assertNotIn("notifications enabled", result)
        self.notify.add_notify_sub.assert_not_called()
        self.assertIn("No persistent task", self.send("status", scope=ledger.digest("T456")))

    def test_only_direct_messages_receive_notifications_and_never_advertise_unverified_success(self):
        self.source.chat_type = "group"
        self.send("start", "Check a report")
        self.notify.add_notify_sub.assert_not_called()
        task = self.cards["t_00000001"]
        task.status = "done"
        self.assertIn("unverified", self.send("status"))
        self.assertNotIn("completed", self.send("status"))
        self.source.chat_type = "dm"
        (self.home / "config.yaml").write_text("kanban:\n  auto_subscribe_on_create: false\n")
        self.send("start", "Another report")
        self.notify.add_notify_sub.assert_not_called()
