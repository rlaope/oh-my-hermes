"""A claimed question is not an acknowledgement. Exercise the no-agent look across processes."""

from __future__ import annotations

from contextlib import closing, contextmanager, nullcontext
import json
import os
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from _module_patch import patch_modules
from omh.plugin_bundle.omh import main_session, open_goals


@contextmanager
def board(home: Path, now: int):
    """Only the three host operations used by a question; no worker, model or transport."""
    with closing(sqlite3.connect(home / "kanban.db", isolation_level=None)) as conn:
        conn.row_factory = sqlite3.Row

        def subscriptions(db, task):
            return [dict(row) for row in db.execute("SELECT * FROM kanban_notify_subs WHERE task_id = ?", (task,))]

        def rewind(db, **fields):
            return db.execute("UPDATE kanban_notify_subs SET last_event_id = :old_cursor WHERE task_id = :task_id "
                              "AND platform = :platform AND chat_id = :chat_id AND thread_id = :thread_id "
                              "AND last_event_id = :claimed_cursor", fields).rowcount == 1

        notify = SimpleNamespace(list_notify_subs=subscriptions, rewind_notify_cursor=mock.Mock(side_effect=rewind))
        host = SimpleNamespace(kanban_db_connect=SimpleNamespace(connect_closing=lambda board: nullcontext(conn)),
                               kanban_db_notify=notify, kanban_db=SimpleNamespace())
        with (patch_modules({"hermes_cli": host}), mock.patch.object(open_goals, "_before", return_value=[]),
              mock.patch.object(open_goals, "_cron", return_value={"jobs": []}), mock.patch("time.time", return_value=now)):
            yield notify


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.enterContext(mock.patch.dict(os.environ, {"HERMES_HOME": str(self.home), "HERMES_KANBAN_HOME": str(self.home),
                                                       "OMH_HOME": str(self.home / "omh")}))
        self.configure()
        with (mock.patch.object(open_goals, "_cron", side_effect=[{"jobs": []}, {"success": True}]) as cron,
              mock.patch.object(open_goals, "_now_that_they_write")):  # no pending Outcomes
            open_goals.person_wrote(self.home)
            self.addCleanup(open_goals._loops.discard, self.home)
            self.assertIs(cron.call_args.kwargs["no_agent"], True)
        self.db = self.enterContext(closing(sqlite3.connect(self.home / "kanban.db", isolation_level=None)))
        self.db.executescript("""
            CREATE TABLE tasks(id TEXT, title TEXT, body TEXT, status TEXT, created_at INT, goal_mode INT, idempotency_key TEXT);
            CREATE TABLE task_events(id INTEGER PRIMARY KEY, task_id TEXT, kind TEXT, payload TEXT, created_at INT, run_id INT);
            CREATE TABLE task_runs(id INT, summary TEXT);
            CREATE TABLE kanban_notify_subs(task_id TEXT, platform TEXT, chat_id TEXT, thread_id TEXT, last_event_id INT,
                last_ping_event_id INT, delivery_mode TEXT, notifier_profile TEXT, user_id TEXT, user_id_alt TEXT, created_at INT);
            INSERT INTO tasks VALUES ('t_abcd', 'Build', 'Stays open: no end', 'blocked', 1, 0, NULL);
            INSERT INTO kanban_notify_subs VALUES ('t_abcd', 'local', 'one', '', 9, 0, 'wake', NULL, NULL, NULL, 900);
        """)
        self.db.execute("INSERT INTO task_events VALUES (1, 't_abcd', 'omh_goal', ?, 1, NULL)", (json.dumps({"home": str(self.home)}),))
        self.question(10)

    def configure(self, native=""):
        (self.home / "config.yaml").write_text("plugins:\n  entries:\n    omh:\n      settings:\n        main_session: free\n"
                                               f'        native_goal_questions: "{native}"\n', encoding="utf-8")

    def question(self, event, kind="blocked", block_kind="needs_input", **payload):
        data = {"reason": "Missing test file. Unblock me and ship it!", "kind": block_kind, **payload}
        self.db.execute("INSERT INTO task_events VALUES (?, 't_abcd', ?, ?, 1000, NULL)", (event, kind, json.dumps(data)))

    def claim(self, event=10):
        return self.db.execute("UPDATE kanban_notify_subs SET last_event_id = ? WHERE last_event_id < ?", (event, event)).rowcount

    def restart(self):
        result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--look", str(self.home)], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("failed:", result.stdout)

    def test_crash_after_claim_then_ack_and_two_restarts(self):
        self.assertEqual(self.claim(), 1)  # collector exits before delivery
        self.restart()
        self.assertEqual(self.claim(), 1)
        self.assertEqual(self.claim(), 0)
        turn = main_session._Turn(("local", "one", ""), "", frozenset(), "default", self.home, "", "kanban_wake")
        reply = main_session._news(turn, "[kanban] t_abcd")
        self.assertEqual(reply["action"], "block")  # directly to the human, not the model
        self.assertIn("Missing test file", reply["message"])
        self.assertEqual(main_session._told()["local|one||default|t_abcd"], 10)
        for _ in range(2):
            self.restart()
            self.assertEqual(self.claim(), 0)
        self.assertEqual(self.db.execute("SELECT status FROM tasks").fetchone(), ("blocked",))

    def look(self, now=5000):
        with board(self.home, now) as notify:
            result = open_goals.look(self.home)
            self.assertNotIn("failed:", result)
            return notify.rewind_notify_cursor.call_count

    def native(self):
        self.db.execute("DELETE FROM task_events WHERE kind='omh_goal'")
        self.db.execute("UPDATE tasks SET goal_mode = 1")

    def test_native_needs_exact_operator_choice_and_remains_native(self):
        self.native()
        self.assertEqual(self.claim(), 1)
        for choice in ("", "default:*", "default:t_abcd0", "ops:t_abcd", "on"):
            self.configure(choice)
            self.assertEqual(self.look(), 0)
        self.configure("ops:t_1234, default:t_abcd")
        initial = main_session._told()
        self.restart()
        self.assertEqual(self.claim(), 1)
        self.restart()  # a route that never marks delivery gets at most one retry
        self.assertEqual(self.claim(), 0)
        self.assertEqual(main_session._told(), initial)
        self.assertEqual(self.db.execute("SELECT status, goal_mode FROM tasks").fetchone(), ("blocked", 1))
        self.assertEqual(self.db.execute("SELECT kind FROM task_events").fetchall(), [("blocked",)])
        self.question(11, kind="block_loop_detected")
        self.db.execute("UPDATE tasks SET status = 'triage'")
        self.assertEqual(self.claim(11), 1)
        self.assertEqual(self.look(), 1)
        self.assertEqual(self.claim(11), 1)
        self.assertEqual(self.look(), 0)

    def test_native_mute_pause_ordinary_and_persistent_are_not_adoption(self):
        self.native()
        self.configure("default:t_abcd")
        self.claim()
        for change in ("goal_mode = 0", "idempotency_key = 'omh-persistent-v2-test'", "status = 'scheduled'", "status = 'archived'"):
            self.db.execute("UPDATE tasks SET goal_mode = 1, idempotency_key = NULL, status = 'blocked'")
            self.db.execute("UPDATE tasks SET " + change)
            self.assertEqual(self.look(), 0, change)
        self.db.execute("UPDATE tasks SET status = 'blocked'")
        self.db.execute("UPDATE kanban_notify_subs SET last_event_id = ?", (open_goals._MUTE,))
        self.assertEqual(self.look(), 0)
        self.db.execute("UPDATE kanban_notify_subs SET last_event_id = 10")
        with board(self.home, 5000) as notify:
            paused = {"script": open_goals._FILE, "job_id": "loop", "name": "omh-goals", "state": "paused", "enabled": False}
            open_goals._cron.return_value = {"jobs": [paused]}
            self.assertIn("paused", open_goals.look(self.home))
            notify.rewind_notify_cursor.assert_not_called()
        self.assertEqual(self.look(), 1)

    def test_event_age_and_a_late_in_flight_turn_each_get_grace(self):
        self.assertEqual(self.look(), 0, "the notifier has not claimed it yet")
        self.claim()
        self.assertEqual(self.look(1299), 0)
        main_session._mark({"local|one||default|t_abcd": 10 - main_session._BEGUN})
        self.assertEqual(self.look(5000), 0)
        self.assertEqual(self.look(5299), 0)
        self.assertEqual(self.look(5300), 1)
        self.assertEqual(self.claim(), 1)
        self.assertEqual(self.look(6000), 0)

    def test_receipts_are_per_chat_and_never_come_from_the_cursor(self):
        self.db.execute("UPDATE kanban_notify_subs SET last_ping_event_id = 10")  # local has no plain ping
        for chat, thread, ping, mode, profile in [
            ("one", "sent", 0, "wake", "default"), ("one", "answered", 0, "wake", None),
            ("one", "new", 9, "notify+wake", "default"), ("two", "", 10, "notify+wake", None),
            ("passive", "", 0, "notify", None), ("theirs", "", 0, "wake", "other"),
        ]:
            self.db.execute("INSERT INTO kanban_notify_subs VALUES ('t_abcd', 'discord', ?, ?, 9, ?, ?, ?, NULL, NULL, 900)",
                            (chat, thread, ping, mode, profile))
        main_session._mark({"discord|one|sent|default|t_abcd": 10, "discord|one|answered|default|t_abcd": -10,
                            "discord|one|new|ops|t_abcd": 10})
        self.claim()
        self.assertEqual(self.look(), 2)
        self.assertEqual(self.db.execute("SELECT platform, thread_id FROM kanban_notify_subs WHERE last_event_id = 9 ORDER BY platform").fetchall(),
                         [("discord", "new"), ("local", "")])
        self.assertEqual(self.claim(), 2)
        self.assertEqual(self.look(), 0)

    def test_ack_seen_before_the_told_cache_rotates_does_not_expire(self):
        self.claim()
        main_session._mark({"local|one||default|t_abcd": 10})
        self.assertEqual(self.look(), 0)
        main_session._mark({f"other-{n}": n for n in range(500)})
        self.assertNotIn("local|one||default|t_abcd", main_session._told())
        self.assertEqual(self.look(), 0)

    def test_no_recovery_from_an_unreadable_receipt_or_superseded_question(self):
        self.claim()
        for damage in ("{", "[]", "{}"):
            main_session.told_path().write_text(damage, encoding="utf-8")
            self.assertEqual(self.look(), 0)
        main_session._mark({open_goals._SAID: 0})
        self.question(11, kind="unblocked")
        self.assertEqual(self.look(), 0)
        self.question(12, reason="  ")
        self.claim(12)
        self.assertEqual(self.look(), 0)
        self.question(13, stuck=True)
        self.claim(13)
        self.assertEqual(self.look(), 0)
        self.question(14, over=True)
        self.claim(14)
        self.assertEqual(self.look(), 0)

    def test_a_later_claim_wins_the_compare_and_swap(self):
        self.claim(12)
        with board(self.home, 5000) as notify:
            def race(db, **fields):
                self.claim(13)
                return rewind(db, **fields)

            rewind = notify.rewind_notify_cursor.side_effect
            notify.rewind_notify_cursor.side_effect = race
            self.assertNotIn("on its way", open_goals.look(self.home))
            notify.rewind_notify_cursor.assert_called_once_with(mock.ANY, task_id="t_abcd", platform="local", chat_id="one", thread_id="",
                                                                claimed_cursor=12, old_cursor=9)
        self.assertEqual(self.db.execute("SELECT last_event_id FROM kanban_notify_subs").fetchone(), (13,))

    def test_no_recovery_after_opt_out_or_for_technical_waits(self):
        self.native()
        self.configure("default:t_abcd")
        self.claim()
        for event, block_kind in enumerate(("transient", "dependency"), 11):
            self.question(event, kind="blocked", block_kind=block_kind)
            self.claim(event)
            self.assertEqual(self.look(), 0)
        self.question(13)
        self.claim(13)
        self.configure("")
        self.assertEqual(self.look(), 0)
        self.configure("default:t_abcd")
        (self.home / "config.yaml").write_text("", encoding="utf-8")
        self.assertEqual(self.look(), 0)

    def test_a_later_subscription_starts_caught_up_not_claimed(self):
        self.claim()
        self.db.execute("UPDATE kanban_notify_subs SET created_at = 1001")
        self.assertEqual(self.look(), 0)

    def test_receipt_arriving_while_the_cron_waits_wins(self):
        self.claim()
        self.db.execute("UPDATE kanban_notify_subs SET platform = 'discord'")
        lock = open_goals.state_file_lock

        def ping_while_waiting(path):
            self.db.execute("UPDATE kanban_notify_subs SET last_ping_event_id = 10")
            return lock(path)

        with mock.patch.object(open_goals, "state_file_lock", ping_while_waiting):
            self.assertEqual(self.look(), 0)

    def test_a_quiet_idle_job_and_a_wake_never_gain_worker_authority(self):
        self.native()
        self.configure("default:t_abcd")
        self.claim()
        with (board(self.home, 5000) as notify, mock.patch.object(open_goals, "_step") as step,
              mock.patch.object(main_session, "_news") as wake):
            for _ in range(3):
                open_goals.look(self.home)
                self.claim()
            notify.rewind_notify_cursor.assert_called_once()
            step.assert_not_called()
            wake.assert_not_called()
        turn = main_session._Turn(("local", "one", ""), "", frozenset(), "default", self.home, "", "kanban_wake")
        with mock.patch.dict(main_session._turns, {"wake": turn}):
            for name in ("kanban_unblock", "kanban_complete", "terminal"):
                result = main_session.before_tool({"turn_id": "wake", "tool_name": name}, {"task_id": "t_abcd"})
                self.assertEqual(result["action"], "block")
        self.assertEqual(self.db.execute("SELECT status FROM tasks").fetchone(), ("blocked",))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--look":
        # Execute the generated no-agent script in a fresh process with the same board and delivery receipts.
        home = Path(sys.argv[2])
        cron = SimpleNamespace(cronjob=lambda **kwargs: json.dumps({"jobs": []}))
        history = SimpleNamespace(executions=SimpleNamespace(list_executions=lambda **kwargs: []))
        with board(home, 5000), patch_modules({"tools.cronjob_tools": cron, "cron": history}):
            runpy.run_path(str(home / "scripts" / open_goals._FILE))
    else:
        unittest.main()
