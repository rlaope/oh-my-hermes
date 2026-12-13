"""`read_session_facts` finds a session's newest answer without reading the text of every row that session saved.

`elsewhere.list` asks for the last answer of each place it shows, so this read runs once per request. A session that
saved thousands of rows used to cost all of their text: `MAX(id) ... GROUP BY session_id` cannot stop early because
`role` and `content` live in the row, not in the index. The answer is the same row; only the walk changed.
"""
from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402


def _db(d: Path, *, rows: int, sessions: tuple[str, ...] = ("s1",)) -> None:
    """A state.db whose sessions each hold `rows` tool rows and one assistant answer saved after them."""
    con = sqlite3.connect(d / "state.db")
    con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, origin_json TEXT)")
    con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT,"
                " timestamp REAL)")
    con.execute("CREATE INDEX idx_messages_session_id ON messages (session_id, id)")
    for sid in sessions:
        con.execute("INSERT INTO sessions VALUES (?, ?)", (sid, '{"platform": "slack", "chat_id": "C1"}'))
        con.executemany("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, 'tool', ?, ?)",
                        [(sid, "output " * 20, float(i)) for i in range(rows)])
        con.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, 'assistant', ?, ?)",
                    (sid, f"the newest answer of {sid}", float(rows)))
    con.commit()
    con.close()


def _reply_plan(profile: Path, ids: list[str]) -> list[str]:
    """The query plan of the last-answer query `read_session_facts` itself ran against this state.db."""
    stmts: list[str] = []
    real = sqlite3.connect

    def tracing(*args, **kwargs):
        con = real(*args, **kwargs)
        con.set_trace_callback(stmts.append)
        return con

    with mock.patch.object(sqlite3, "connect", tracing):
        ob.read_session_facts(profile, ids)
    reply_sql = [s for s in stmts if "FROM messages" in s]
    assert len(reply_sql) == 1, stmts
    con = real(profile / "state.db")
    try:
        return [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + reply_sql[0])]
    finally:
        con.close()


class BoundedLastAnswer(unittest.TestCase):
    """The newest answer of a session is found from the (session_id, id) index, not from the rows' text."""

    def test_last_answer_is_the_newest_assistant_row_with_text(self):
        with tempfile.TemporaryDirectory() as d:
            profile = Path(d)
            con = sqlite3.connect(profile / "state.db")
            con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, origin_json TEXT)")
            con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT,"
                        " content TEXT, timestamp REAL)")
            con.execute("CREATE INDEX idx_messages_session_id ON messages (session_id, id)")
            con.execute("INSERT INTO sessions VALUES ('s1', NULL)")
            con.executemany("INSERT INTO messages (session_id, role, content, timestamp) VALUES ('s1', ?, ?, ?)", [
                ("assistant", "an older answer", 1.0),
                ("user", "a question", 2.0),
                ("assistant", "the newest answer", 3.0),
                ("assistant", "   ", 4.0),  # whitespace only: not an answer
                ("assistant", None, 5.0),  # no text: not an answer
            ])
            con.execute("INSERT INTO sessions VALUES ('s2', NULL)")
            con.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES ('s2', 'user', 'only a question', 1.0)")
            con.commit()
            con.close()
            facts = ob.read_session_facts(profile, ["s1", "s2", "missing"])
        self.assertEqual(facts["s1"]["last_reply"], "the newest answer")
        self.assertEqual(facts["s1"]["last_reply_at"], 3.0)
        self.assertNotIn("s2", facts)
        self.assertNotIn("missing", facts)

    def test_older_history_does_not_increase_the_work_to_find_a_latest_answer(self):
        # Count VM instructions, including both the origin and reply reads. A DISTINCT scan of the
        # covering index reads all 12,000 historical ids even though none of their answers are needed.
        steps = 0
        real = sqlite3.connect

        def tick():
            nonlocal steps
            steps += 100
            return 0

        def counting(*args, **kwargs):
            con = real(*args, **kwargs)
            con.set_progress_handler(tick, 100)
            return con

        with tempfile.TemporaryDirectory() as d:
            profile = Path(d)
            _db(profile, rows=4000, sessions=("s1", "s2", "s3"))
            with mock.patch.object(sqlite3, "connect", counting):
                facts = ob.read_session_facts(profile, ["s1", "s2", "s3"])
        self.assertEqual({sid: f["last_reply"] for sid, f in facts.items()},
                         {sid: f"the newest answer of {sid}" for sid in ("s1", "s2", "s3")})
        self.assertLess(steps, 5000)

    def test_orphan_answer_survives_an_absent_session_and_trailing_tools(self):
        with tempfile.TemporaryDirectory() as d:
            profile = Path(d)
            sid = "session's id"
            _db(profile, rows=0, sessions=(sid, "other"))
            con = sqlite3.connect(profile / "state.db")
            con.execute("DELETE FROM sessions WHERE id = ?", (sid,))
            con.executemany("INSERT INTO messages(session_id, role, content) VALUES (?, 'tool', 'result')",
                            [(sid,)] * 10000)
            con.commit()
            con.close()
            with mock.patch.object(ob, "reply_gist", wraps=ob.reply_gist) as gist:
                facts = ob.read_session_facts(profile, [sid, sid, "missing"])
            self.assertEqual(facts, {sid: {"last_reply": f"the newest answer of {sid}", "last_reply_at": 0.0}})
            gist.assert_called_once()
            self.assertEqual(ob.read_session_facts(profile, []), {})

    def test_the_newest_answer_is_searched_newest_first(self):
        with tempfile.TemporaryDirectory() as d:
            profile = Path(d)
            _db(profile, rows=4000, sessions=("s1",))
            plan = _reply_plan(profile, ["s1"])
        joined = " | ".join(plan)
        # One correlated search per session over that session's rows, newest first: the walk stops at its answer.
        self.assertTrue(any("CORRELATED SCALAR SUBQUERY" in p for p in plan), joined)
        self.assertTrue(any("idx_messages_session_id" in p for p in plan), joined)
        self.assertFalse(any(p.startswith("SCAN messages") for p in plan), joined)

    def test_answers_come_from_the_sessions_asked_for_only(self):
        with tempfile.TemporaryDirectory() as d:
            profile = Path(d)
            _db(profile, rows=50, sessions=("s1", "s2", "s3"))
            facts = ob.read_session_facts(profile, ["s2"])
        self.assertEqual(set(facts), {"s2"})
        self.assertEqual(facts["s2"]["last_reply"], "the newest answer of s2")
        self.assertEqual(facts["s2"]["origin"], {"platform": "slack", "chat_id": "C1"})


if __name__ == "__main__":
    unittest.main()
