"""Hermes ledger fixtures for the field half of self-check."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from omh.quality import self_check_signals as field

_PRIVATE = "private-session-and-prompt-value"
_SCHEMA = """
CREATE TABLE sessions(id TEXT PRIMARY KEY, source TEXT, created_source TEXT, end_reason TEXT,
                      hidden INTEGER DEFAULT 0, archived INTEGER DEFAULT 0);
CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT,
                      tool_call_id TEXT, tool_calls TEXT, tool_name TEXT, effect_disposition TEXT,
                      timestamp REAL, finish_reason TEXT, active INTEGER DEFAULT 1,
                      compacted INTEGER DEFAULT 0, _compressed_summary INTEGER DEFAULT 0);
CREATE TABLE session_admissions(seq INTEGER PRIMARY KEY, status TEXT, payload_json TEXT);
CREATE TABLE worker_executions(execution_id TEXT PRIMARY KEY, status TEXT);
"""


class FieldSignals(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name) / "Hermes #1%41"
        self.omh = self.home.parent / "omh"
        self.home.mkdir()
        self.state = self.home / "state.db"

    def database(self):
        db = sqlite3.connect(self.state)
        self.addCleanup(db.close)
        db.executescript(_SCHEMA)
        db.execute("INSERT INTO sessions (id, source, created_source) VALUES (?, 'local', 'tui')", (_PRIVATE,))
        return db

    def rows(self):
        results = field.collect_signals(hermes_home=self.home, omh_home=self.omh)
        self.assertNotIn(_PRIVATE, json.dumps(results))
        for row in results:
            self.assertEqual(set(row), {"rule", "status", "expected", "actual", "count"})
            for key in ("rule", "status", "expected", "actual"):
                self.assertRegex(row[key], r"^[a-z0-9_-]{1,64}$")
        return {r["rule"]: r for r in results}

    @staticmethod
    def add_turn(db, identifiers, *, reply=" ", finish="stop", arguments=None):
        db.execute("INSERT INTO messages(session_id,role,content) VALUES (?,'user',?)", (_PRIVATE, _PRIVATE))
        for i, ident in enumerate(identifiers):
            request = [{"id": ident, "function": {"name": _PRIVATE, "arguments": arguments[i] if arguments else _PRIVATE}}]
            db.execute("INSERT INTO messages(session_id,role,tool_calls) VALUES (?,'assistant',?)",
                       (_PRIVATE, json.dumps(request)))
            db.execute("INSERT INTO messages(session_id,role,tool_call_id,tool_name,content) VALUES (?,'tool',?,?,?)",
                       (_PRIVATE, ident, _PRIVATE, _PRIVATE))
        db.execute("INSERT INTO messages(session_id,role,content,finish_reason) VALUES (?,'assistant',?,?)",
                   (_PRIVATE, reply, finish))
        db.commit()

    def test_missing_sources_and_partial_schemas_are_not_green(self):
        empty = self.rows()
        self.assertEqual(set(empty), set(field.SIGNAL_RULES))
        self.assertTrue(all(r["actual"] == "source_missing" for r in empty.values()))
        self.assertTrue(all(r["status"] == "unobserved" and r["count"] == 0 for r in empty.values()))
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertFalse(self.omh.exists())
        self.state.write_bytes(b"not a database")
        self.assertEqual(self.rows()["tool_loop"]["actual"], "source_unreadable")
        self.state.unlink()
        with closing(sqlite3.connect(self.state)) as db:
            db.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY)")
        self.assertEqual(self.rows()["missing_reply"]["actual"], "no_observations")
        self.assertEqual(self.rows()["missing_reply"]["status"], "unobserved")

    def test_identical_calls_and_silent_reply_have_only_aggregate_counts(self):
        db = self.database()
        self.add_turn(db, ["a", "b", "c", "d"], reply="\t\r\n")
        self.add_turn(db, ["e", "f", "g"], arguments=['{"x":1,"y":0}', '{"y":0,"x":1}', '{"x":1,"y":0}'])
        before = self.state.read_bytes()
        rows = self.rows()
        self.assertEqual(rows["tool_loop"]["actual"], "identical_calls")
        self.assertEqual(rows["missing_reply"]["actual"], "silent_turn")
        self.assertEqual(rows["tool_loop"]["count"], 2)
        self.assertEqual(rows["missing_reply"]["count"], 2)
        self.assertEqual(self.state.read_bytes(), before)

    def test_distinct_arguments_turns_compaction_replays_and_pending_turn(self):
        db = self.database()
        self.add_turn(db, ["a", "b", "c"], arguments=["1", "2", "3"], reply="done")
        self.add_turn(db, ["d", "d", "d"], reply="done")
        self.add_turn(db, ["e", "f"], finish=None)
        rows = self.rows()
        self.assertEqual(rows["tool_loop"]["status"], "passed")
        self.assertEqual(rows["missing_reply"]["status"], "passed")
        self.assertEqual(rows["missing_reply"]["count"], 2)
        for query in ("UPDATE sessions SET hidden=1", "UPDATE sessions SET hidden=0, created_source='cron'",
                      "UPDATE sessions SET created_source='desktop', end_reason='compression'"):
            db.execute(query)
            db.commit()
            self.assertEqual(self.rows()["tool_loop"]["status"], "unobserved")

    def test_turn_exclusions_and_oversized_call_do_not_count_as_anomalies(self):
        db = self.database()
        for reason in ("cancelled", "content_filter", "provider_error"):
            self.add_turn(db, ["a", "b", "c"], finish=reason)
        self.add_turn(db, ["a"], arguments=["X" * 9000], reply="done")
        rows = self.rows()
        for key in ("user_cancel", "policy_block", "provider_failure"):
            self.assertEqual(rows[key]["status"], "excluded")
            self.assertEqual(rows[key]["count"], 1)
        self.assertEqual(rows["tool_loop"]["status"], "unobserved")
        self.assertEqual(rows["missing_reply"]["count"], 1)
        self.assertEqual(rows["missing_reply"]["status"], "passed")

    def test_bounded_state_tail_and_latency_within_session(self):
        db = self.database()
        self.add_turn(db, ["a", "b", "c"])
        db.executemany("INSERT INTO messages(session_id,role) VALUES (?, 'system')", [(_PRIVATE,)] * 512)
        for i, delta in enumerate([2, 2, 2, 5, 1, 15, 16, 17]):
            db.executemany("INSERT INTO messages(session_id,role,content,timestamp,finish_reason) VALUES (?,?,?,?,?)", [
                (_PRIVATE, "user", _PRIVATE, i * 100, None),
                (_PRIVATE, "assistant", _PRIVATE, i * 100 + delta, "stop"),
            ])
        db.commit()
        self.assertEqual(self.rows()["tool_loop"]["status"], "unobserved")
        self.assertEqual(self.rows()["reply_latency"]["actual"], "slow_shift")
        db.execute("UPDATE messages SET timestamp=timestamp-12 WHERE role='assistant' AND timestamp>=500")
        db.commit()
        self.assertEqual(self.rows()["reply_latency"]["status"], "passed")

    def test_unknown_execution_is_separate_from_active_work(self):
        db = self.database()
        db.execute("INSERT INTO worker_executions VALUES (?, 'running')", (_PRIVATE,))
        db.execute("INSERT INTO session_admissions(status,payload_json) VALUES ('queued',?)", (_PRIVATE,))
        db.commit()
        self.assertEqual(self.rows()["incomplete_run"]["status"], "unobserved")
        db.execute("UPDATE worker_executions SET status='terminal'")
        db.commit()
        self.assertEqual(self.rows()["incomplete_run"]["status"], "passed")
        db.execute("UPDATE session_admissions SET status='unknown'")
        db.commit()
        self.assertEqual(self.rows()["incomplete_run"]["actual"], "unknown_outcome")

    def test_cron_failures_delivery_and_duplicate_scheduled_completions_are_distinct(self):
        cron = self.home / "cron"
        cron.mkdir()
        with closing(sqlite3.connect(cron / "executions.db")) as db:
            db.execute("CREATE TABLE executions(id INTEGER PRIMARY KEY,job_id TEXT,status TEXT,scheduled_instant TEXT,"
                       "delivery_outcome TEXT,error TEXT)")
            db.executemany("INSERT INTO executions(job_id,status,scheduled_instant,delivery_outcome,error) VALUES (?,?,?,?,?)",
                           [(_PRIVATE, status, instant, delivery, _PRIVATE) for status, instant, delivery in [
                               ("completed", "due", "suppressed"), ("completed", None, "queued"),
                               ("completed", None, None), ("cancelled", "due", "failed"),
                               ("failed", "due", "delivered"), ("missed", "missed", None),
                           ]])
            db.commit()
            rows = self.rows()
            self.assertEqual(rows["cron_execution"]["count"], 2)
            self.assertEqual(rows["cron_execution"]["status"], "suspect")
            self.assertEqual(rows["cron_duplicate"]["status"], "passed")
            self.assertEqual(rows["cron_delivery"]["status"], "passed")
            self.assertEqual(rows["user_cancel"]["count"], 1)
            db.execute("INSERT INTO executions(job_id,status,scheduled_instant,delivery_outcome) VALUES "
                       "(?,'completed','due','failed')", (_PRIVATE,))
            db.commit()
            rows = self.rows()
            self.assertEqual(rows["cron_duplicate"]["actual"], "duplicate_completion")
            self.assertEqual(rows["cron_delivery"]["actual"], "delivery_failed")

    def test_tail_starting_exactly_at_blocked_event_keeps_it(self):
        path = self.omh / "runtime" / "plugin_host_observations.jsonl"
        path.parent.mkdir(parents=True)
        event = {"event": "hook_call", "schema_version": "omh_plugin_host_observation/v1"}
        tail = b"".join(json.dumps(dict(event, status=s)).encode() + b"\n" for s in ("blocked", "observed"))
        with patch.object(field, "_JOURNAL_BYTES", len(tail)):
            path.write_bytes(b"{}\n" + tail)
            self.assertEqual(self.rows()["plugin_hooks"]["actual"], "hook_blocked")
            path.write_bytes(b"prefix" + tail)
            self.assertEqual(self.rows()["plugin_hooks"]["status"], "passed")

    def test_journal_uses_only_explicit_home_and_bounded_hook_events(self):
        path = self.omh / "runtime" / "plugin_host_observations.jsonl"
        path.parent.mkdir(parents=True)
        def event(status):
            return json.dumps(dict(event="hook_call", status=status, schema_version="omh_plugin_host_observation/v1",
                                   hook=_PRIVATE, session_id=_PRIVATE)) + "\n"
        path.write_text(event("blocked") + event("observed") * 100, encoding="utf-8")
        self.assertEqual(self.rows()["plugin_hooks"]["status"], "passed")
        path.write_text(event("observed") + event("not_observed"), encoding="utf-8")
        self.assertEqual(self.rows()["plugin_hooks"]["status"], "unobserved")
        path.write_text(event("blocked"), encoding="utf-8")
        self.assertEqual(self.rows()["plugin_hooks"]["actual"], "hook_blocked")
        with patch.dict("os.environ", {"OMH_HOME": str(self.omh)}):
            rows = field.collect_signals(hermes_home=self.home)
            self.assertEqual(next(r["status"] for r in rows if r["rule"] == "plugin_hooks"), "unobserved")
        path.write_text(event("observed") + "{", encoding="utf-8")
        self.assertEqual(self.rows()["plugin_hooks"]["status"], "unobserved")

    def test_warm_and_checkpointed_wal_do_not_create_files(self):
        db = self.database()
        db.commit()
        self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        self.add_turn(db, ["a", "b", "c"])
        self.assertEqual(self.rows()["tool_loop"]["status"], "suspect")
        db.close()
        self.assertEqual(list(self.home.iterdir()), [self.state])
        self.assertEqual(self.rows()["tool_loop"]["status"], "suspect")
        self.assertEqual(list(self.home.iterdir()), [self.state])
        Path(str(self.state) + "-wal").touch()
        self.assertEqual(self.rows()["tool_loop"]["status"], "unobserved")
        self.assertFalse(Path(str(self.state) + "-shm").exists())

    def test_linked_state_and_sidecars_are_refused(self):
        db = self.database()
        self.add_turn(db, ["a", "b", "c"])
        db.close()
        sidecar = Path(str(self.state) + "-shm")
        with patch.object(field, "connect_readonly", side_effect=AssertionError("unsafe open")):
            with patch.object(Path, "is_symlink", lambda p: p == sidecar):
                self.assertEqual(self.rows()["tool_loop"]["status"], "unobserved")
            with patch.object(Path, "is_symlink", lambda p: p == self.state):
                self.assertEqual(self.rows()["tool_loop"]["status"], "unobserved")
