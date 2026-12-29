"""Stewardship on an ordinary messy machine: broken rows, temporary errors, lost deliveries, killed and overlapping looks."""

from __future__ import annotations

from datetime import datetime
import json
import logging
import sqlite3
import subprocess
import sys
import unittest
from unittest import mock

from omh.plugin_bundle.omh import cron_repair, stewardship
import test_stewardship as base

try:
    from hermes_cli import kanban_db as kb, kanban_db_connect as kbc, kanban_db_notify as notify
    from cron import jobs
except ImportError:
    kb = None

BOT, PARENT = base.BOT, base.PARENT


@unittest.skipIf(kb is None, "Hermes is not installed")
class ResilienceTests(base.StewardshipCase):
    def stuck_goal(self, sid: str = "stuck", goal: str = "ship it") -> None:
        self.session(sid, "desktop", idle=3600)
        self.sql("INSERT INTO state_meta VALUES (?, ?)", f"goal:{sid}", json.dumps({"goal": goal, "status": "active"}))

    def log(self, message: str, *ago: float) -> None:
        (self.home / "logs").mkdir(exist_ok=True)
        lines = [f"{datetime.fromtimestamp(self.clock.now - at):%Y-%m-%d %H:%M:%S},000 WARNING agent.context: {message}\n" for at in ago]
        (self.home / "logs" / "errors.log").write_text("".join(lines), encoding="utf-8")

    def everything_is_wrong(self) -> None:
        self.session(PARENT, "local")
        self.session("sub-1", "subagent", age=3000, idle=1200, parent=PARENT)
        self.stuck_goal()
        self.ran(False)
        self.ran(False)
        self.log("Context engine 'omh' not found", 120, 60, 1)

    def kinds(self) -> set[str]:
        return {card["idempotency_key"].split(":")[1] for card in self.filed("omh-steward:")}

    def done(self, summary: str = "cause found") -> str:
        [card] = self.filed("omh-steward:goal:")
        with kbc.connect_closing() as conn:
            kb.claim_task(conn, card["id"])
            self.assertTrue(kb.complete_task(conn, card["id"], summary=summary))
        return card["id"]

    def comments(self, task: str) -> list[str]:
        with kbc.connect_closing() as conn:
            return [comment.body for comment in kb.list_comments(conn, task)]

    # One broken source, row or job stops nothing else.

    def test_a_broken_source_leaves_the_other_cases_reported(self) -> None:
        for broken in ("_subagents", "_goals", "_failures"):
            with self.subTest(broken):
                def fail(*_args, name=broken):
                    raise ValueError("unreadable record")
                fail.__name__ = broken
                self.everything_is_wrong()
                with mock.patch.object(stewardship, broken, fail), self.assertLogs(level=logging.WARNING) as logged:
                    said = self.look()
                self.assertIn("unreadable record", said)
                self.assertIn(broken.strip("_"), "".join(logged.output))
                self.assertEqual(self.kinds(), {"subagent", "goal", "omh", "cron"} - {broken.strip("_").rstrip("s").replace("failure", "omh")})
                self.tearDownCards()

    def tearDownCards(self) -> None:
        with kbc.connect_closing() as conn, kb.write_txn(conn):
            conn.execute("DELETE FROM tasks")
        self.sql("DELETE FROM sessions WHERE id != ?", BOT)
        self.sql("DELETE FROM state_meta")

    def test_a_broken_row_leaves_the_next_row_reported(self) -> None:
        self.session("sub-bad", "subagent", age=3000, idle=1200)
        self.session("sub-good", "subagent", age=3000, idle=1200)
        real = stewardship._struggle

        def struggle(home, row, now):
            if row["id"] == "sub-bad":
                raise TypeError("bad row")
            return real(home, row, now)

        with mock.patch.object(stewardship, "_struggle", struggle), self.assertLogs(level=logging.WARNING) as logged:
            self.look()
        self.assertEqual([card["idempotency_key"] for card in self.filed("omh-steward:subagent:")], ["omh-steward:subagent:sub-good:silent"])
        self.assertIn("sub-bad", "".join(logged.output))

    def test_a_broken_job_leaves_the_next_job_reported(self) -> None:
        first = self.job
        self.job = jobs.create_job(None, "every 1h", name="weekly", script="nightly.py", no_agent=True, deliver="local")["id"]
        self.ran(False)
        self.ran(False)
        real = cron_repair._job

        def job(conn, home, item, guarded):
            if item["id"] == first:
                raise KeyError("broken job")
            return real(conn, home, item, guarded)

        with mock.patch.object(cron_repair, "_job", job), self.assertLogs(level=logging.WARNING):
            said = self.look()
        self.assertIn("weekly: failed 2 times, filed", said)

    # A temporary error is retried and only a persistent one is reported.

    def test_a_locked_database_is_retried_quietly_on_the_next_look(self) -> None:
        self.stuck_goal()

        def locked(*_args):
            raise sqlite3.OperationalError("database is locked")

        locked.__name__ = "_goals"
        with mock.patch.object(stewardship, "_goals", locked), self.assertLogs(level=logging.WARNING):
            self.assertNotIn("locked", self.look())
        self.assertEqual(self.filed("omh-steward:goal:"), [])
        self.look(1800)
        self.assertEqual(len(self.filed("omh-steward:goal:")), 1)

    def test_a_transient_burst_waits_until_it_lasts(self) -> None:
        busy = "Context engine 'omh' failed (Context compression is already running for this session)"
        self.log(busy, 120, 60, 1)
        self.look()
        self.assertEqual(self.filed("omh-steward:omh:"), [])
        self.log(busy, 2400, 1200, 1)
        self.look()
        self.assertEqual(len(self.filed("omh-steward:omh:")), 1, "a persistent one is still reported")

    def test_a_transient_cron_failure_needs_one_more_run(self) -> None:
        from cron import executions

        def timed_out() -> None:
            self.clock.now += 60
            run = executions.create_execution(self.job, source="test")
            executions.finish_execution(run["id"], success=False, error="request timed out")

        timed_out()
        timed_out()
        self.look()
        self.assertEqual(self.filed("omh-steward:cron:"), [])
        timed_out()
        self.look()
        self.assertEqual(len(self.filed("omh-steward:cron:")), 1)

    def test_a_refusal_omh_makes_on_purpose_is_no_failure(self) -> None:
        self.log("omh_todo returned error: This chat hands project work to the board", 120, 60, 1)
        self.look()
        self.assertEqual(self.filed("omh-steward:omh:"), [])

    # Undelivered reports are retried a bounded number of times, then shown.

    def test_an_unacknowledged_report_is_resent_twice_then_shown_undelivered(self) -> None:
        self.stuck_goal()
        self.look()
        task = self.done()
        said = [self.look(3700) for _ in range(5)]
        marks = self.comments(task)
        self.assertEqual([mark.split()[0] for mark in marks], ["resent", "resent", "undelivered:"])
        self.assertIn("undelivered", said[-1])

    def test_an_old_acknowledgement_does_not_answer_a_newer_report(self) -> None:
        self.stuck_goal()
        self.look()
        [card] = self.filed("omh-steward:goal:")
        with kbc.connect_closing() as conn:
            kb.add_comment(conn, card["id"], f"owner:{BOT}", "Ack: it timed out.\nDecision: retry.")
        self.clock.now += 60
        task = self.done()
        self.look(3700)
        self.assertEqual([mark.split()[0] for mark in self.comments(task)][-1], "resent")

    def test_a_card_whose_wake_never_registers_is_diagnosed_anyway(self) -> None:
        self.stuck_goal()
        with mock.patch.object(notify, "add_notify_sub", side_effect=RuntimeError("no route")), self.assertLogs(level=logging.INFO):
            self.look()
            self.look(3700)
        [card] = self.filed("omh-steward:goal:")
        self.assertNotEqual(card["status"], "blocked")

    # A killed or overlapping look and a restart leave no stuck state and no second report.

    def test_an_overlapping_look_files_nothing_and_a_killed_one_leaves_no_lock(self) -> None:
        self.stuck_goal()
        holder = subprocess.Popen(
            [sys.executable, "-c", "import sys, time; sys.path[:0] = sys.argv[2:]\n"
             "from pathlib import Path\nfrom omh.plugin_bundle.omh.memory_state_files import state_file_lock\n"
             "with state_file_lock(Path(sys.argv[1])):\n print('held', flush=True)\n time.sleep(60)",
             str(self.home / "omh-steward-look"), *[path for path in sys.path if path]],
            stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.stdout.close)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        self.assertEqual(stewardship.tend(self.home, self.clock.now), ["- stewardship: another look is running"])
        self.assertEqual(self.filed("omh-steward:"), [])
        holder.kill()
        holder.wait()
        self.look()
        self.assertEqual(len(self.filed("omh-steward:goal:")), 1)

    def test_a_look_killed_while_resending_does_not_send_twice(self) -> None:
        self.stuck_goal()
        self.look()
        task = self.done()
        self.clock.now += 3700
        with mock.patch.object(notify, "add_notify_sub", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            stewardship.tend(self.home, self.clock.now)
        self.look(60)
        self.assertEqual([mark.split()[0] for mark in self.comments(task)], ["resent"])
        self.assertEqual(len(self.filed("omh-steward:")), 1)

    def test_a_restart_files_nothing_twice(self) -> None:
        self.everything_is_wrong()
        self.look()
        before = len(self.filed("omh-steward:"))
        stewardship._briefed.clear()
        self.look(1800)
        self.assertEqual(len(self.filed("omh-steward:")), before)

    # The goal of a hidden Bot Chat is a goal like any other.

    def test_the_goal_of_a_hidden_bot_chat_is_seen(self) -> None:
        self.stuck_goal()
        self.sql("UPDATE sessions SET hidden = 1")
        self.look()
        self.assertEqual(len(self.filed("omh-steward:goal:")), 1)


if __name__ == "__main__":
    unittest.main()
