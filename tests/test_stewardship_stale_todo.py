"""A later all-done omh_todo retires an older todo_list; needs no Hermes checkout."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from omh.plugin_bundle.omh import stewardship_wip

SID = "desk-stale-todo"


def todo_list(status: str) -> str:
    return json.dumps({"todos": [{"id": "1", "content": "Run the test render", "status": status}]})


def omh_todo(status: str, *, action: str = "set", result: str = "written") -> str:
    return json.dumps({
        "schema_version": "omh_todo_result/v1",
        "action": action,
        "status": result,
        "todo": {"status": status},
    })


class StaleTodoFallbackTests(unittest.TestCase):
    def signal(self, *tool_results: str) -> str:
        """The signal line stewardship files for a chat with these tool results, or ''."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            db = sqlite3.connect(home / "state.db")
            with db:
                db.execute(
                    "CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, "
                    "content TEXT, tool_calls TEXT)"
                )
                rows = [("user", "Wire the gamedev tools")]
                rows += [("tool", content) for content in tool_results]
                rows += [("assistant", "All five tools are wired.")]
                db.executemany(
                    "INSERT INTO messages (session_id, role, content) VALUES (?,?,?)",
                    [(SID, role, content) for role, content in rows],
                )
            db.close()
            session = {"id": SID, "title": "Gamedev tools", "source": "desktop", "last_activity_at": 0.0}
            found = stewardship_wip._idle_sessions(
                home, 2 * stewardship_wip.DAY, stewardship_wip.LiveBoard(), [session], set(),
                lambda row: stewardship_wip._session_context(home, row),
            )
            return "".join(line for item in found for line in item[3].splitlines() if line.startswith("signal:"))

    def test_later_all_done_omh_todo_retires_the_todo_list(self) -> None:
        for action in ("set", "advance"):
            with self.subTest(action=action):
                self.assertEqual("", self.signal(todo_list("pending"), omh_todo("all_done", action=action)))

    def test_todo_list_alone_still_reports(self) -> None:
        self.assertIn("open_todo", self.signal(todo_list("pending")))

    def test_todo_list_newer_than_the_all_done_record_still_reports(self) -> None:
        self.assertIn("open_todo", self.signal(omh_todo("all_done"), todo_list("in_progress")))

    def test_only_the_newest_write_counts(self) -> None:
        self.assertIn("open_todo", self.signal(todo_list("pending"), omh_todo("all_done"), omh_todo("established")))

    def test_reading_or_failing_to_write_retires_nothing(self) -> None:
        for result, action in (("read", "show"), ("invalid_todo", "set"), ("contended", "advance")):
            with self.subTest(result=result):
                later = omh_todo("all_done", action=action, result=result)
                self.assertIn("open_todo", self.signal(todo_list("pending"), later))

    def test_text_appended_by_the_host_does_not_hide_the_record(self) -> None:
        self.assertEqual("", self.signal(todo_list("pending"), omh_todo("all_done") + "\n\n[hint: appended]"))


if __name__ == "__main__":
    unittest.main()
