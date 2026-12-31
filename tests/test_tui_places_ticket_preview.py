from __future__ import annotations

import sqlite3
import unittest

from _assertions import assert_contains
from test_tui_modes import make_app
from test_tui_muscle_memory import send
import test_tui_places_app_integration as app_integration_tests

from omh.tui.kanban_actions import KanbanClient
from omh.tui.keys import ENTER, Key


class TicketPreviewAppTests(unittest.TestCase):
    setUp = app_integration_tests.PlacesAppTests.__dict__["setUp"]
    until = app_integration_tests.PlacesAppTests.__dict__["until"]

    def test_older_board_still_lists_without_preview_tables(self):
        db = sqlite3.connect(self.home / "kanban.db")
        try:
            db.executescript("""
                CREATE TABLE tasks (id TEXT, title TEXT, status TEXT, assignee TEXT, block_kind TEXT,
                    claim_lock TEXT, worker_pid INTEGER, current_run_id INTEGER, model_override TEXT,
                    provider_override TEXT, priority INTEGER, created_at INTEGER);
                INSERT INTO tasks (id, title, status) VALUES ('t_1234abcd', 'Old ticket', 'todo');
            """)
        finally:
            db.close()
        client = KanbanClient({"HERMES_HOME": str(self.home)})
        self.assertEqual([row.title for row in client.list("default", details=True)], ["Old ticket"])
        db = sqlite3.connect(self.home / "kanban.db")
        try:
            db.executescript("""
                ALTER TABLE tasks ADD COLUMN body TEXT;
                ALTER TABLE tasks ADD COLUMN result TEXT;
                ALTER TABLE tasks ADD COLUMN last_failure_error TEXT;
                CREATE TABLE task_runs (id INTEGER, task_id TEXT, started_at INTEGER, metadata TEXT);
                CREATE TABLE task_comments (id INTEGER, task_id TEXT, author TEXT, body TEXT, created_at INTEGER);
                CREATE TABLE task_events (id INTEGER, task_id TEXT, kind TEXT, payload TEXT);
            """)
        finally:
            db.close()
        self.assertEqual([row.title for row in client.list("default", details=True)], ["Old ticket"])

    def test_board_preview_shows_the_ticket_body_and_comments(self):
        with sqlite3.connect(self.home / "kanban.db") as db:
            db.executescript("""
                CREATE TABLE tasks (id TEXT, title TEXT, status TEXT, assignee TEXT, block_kind TEXT,
                    claim_lock TEXT, worker_pid INTEGER, current_run_id INTEGER, model_override TEXT,
                    provider_override TEXT, priority INTEGER, created_at INTEGER, body TEXT, result TEXT,
                    last_failure_error TEXT);
                CREATE TABLE task_runs (id INTEGER, task_id TEXT, summary TEXT, started_at INTEGER,
                    ended_at INTEGER, metadata TEXT);
                CREATE TABLE task_comments (id INTEGER, task_id TEXT, author TEXT, body TEXT, created_at INTEGER);
                CREATE TABLE task_events (id INTEGER, task_id TEXT, kind TEXT, payload TEXT, run_id INTEGER);
                INSERT INTO tasks (id, title, status, body) VALUES
                    ('t_1234abcd', 'Plan the release', 'todo', 'Ship the changelog first');
                INSERT INTO task_comments VALUES (1, 't_1234abcd', 'writer', 'Draft is ready', 1);
            """)
        db.close()
        for cols, keys in ((120, ()), (80, (ENTER,))):  # split previews at once; narrow after Enter
            with self.subTest(cols=cols):
                self.app, self.client = make_app(cols=cols, environ={"HERMES_HOME": str(self.home),
                                                                    "OMH_HOME": str(self.home)})
                self.addCleanup(self.app._stop_places)
                send(self.app, "/places board")

                def screen():
                    self.app._render()
                    return "\n".join(self.app.terminal.screen.lines())

                self.until(lambda: "Plan the release" in screen())
                for key in keys:
                    self.app._on_input(Key(key, ""))
                assert_contains(self, screen(), "Ship the changelog first", "writer: Draft is ready")


if __name__ == "__main__":
    unittest.main()
