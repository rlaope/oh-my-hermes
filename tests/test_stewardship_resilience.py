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

    def log(self, message: str, *ago: float, source: str = "agent.context") -> None:
        (self.home / "logs").mkdir(exist_ok=True)
        lines = [f"{datetime.fromtimestamp(self.clock.now - at):%Y-%m-%d %H:%M:%S},000 WARNING [local-1] {source}: {message}\n" for at in ago]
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
        refused = 'Tool omh_todo returned error (0.01s): {"error": "This chat hands project work over, so omh_todo does not run here."}'
        self.log(refused, 120, 60, 1, source="agent.tool_executor")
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


    # Found in review.

    def test_another_profiles_look_does_not_take_over_a_report(self) -> None:
        self.stuck_goal()
        self.look()
        self.done()
        side = self.home / "profiles" / "side"
        side.mkdir(parents=True)
        with kbc.connect_closing() as conn, mock.patch.object(stewardship, "bot", lambda *_: ("side", "side-bot")):
            self.assertEqual(stewardship.unheard(conn, side, self.clock.now + 3700), [])
            self.assertEqual(len(stewardship.unheard(conn, self.home, self.clock.now + 3700)), 1)

    def test_a_compressed_parent_still_hears_about_its_subagent(self) -> None:
        self.sql("ALTER TABLE sessions ADD COLUMN end_reason TEXT")
        self.session("parent-old", "local")
        self.session("parent-new", "local", parent="parent-old")
        self.sql("UPDATE sessions SET ended_at = ?, end_reason = 'compression' WHERE id = 'parent-old'", self.clock.now)
        self.assertEqual(stewardship._live(self.home, "parent-old"), "parent-new")

    def test_a_job_paused_after_diagnosis_briefs_nobody(self) -> None:
        self.ran(False)
        self.ran(False)
        self.look()
        [card] = self.filed("omh-steward:cron:")
        with kbc.connect_closing() as conn:
            kb.claim_task(conn, card["id"])
            kb.complete_task(conn, card["id"], summary="cause found")
        jobs.pause_job(self.job)
        self.assertIsNone(stewardship.brief(self.home, "turn-p", f"[kanban] {card['id']} completed"))

    def test_runs_that_never_ran_are_no_failures(self) -> None:
        from cron import executions

        for error in ("Fire claim was not acquired", "Interrupted by gateway shutdown before terminal completion."):
            for _ in range(2):
                self.clock.now += 60
                run = executions.create_execution(self.job, source="test")
                executions.finish_execution(run["id"], success=False, error=error)
            self.look()
            self.assertEqual(self.filed("omh-steward:cron:"), [], error)

    def test_cron_repair_alone_still_chases_its_reports(self) -> None:
        config = self.home / "config.yaml"
        config.write_text(config.read_text(encoding="utf-8").replace("stewardship: on", "stewardship: off"), encoding="utf-8")
        self.ran(False)
        self.ran(False)
        cron_repair.tend(self.home, self.clock.now)
        [card] = self.filed("omh-steward:cron:")
        with kbc.connect_closing() as conn:
            kb.claim_task(conn, card["id"])
            kb.complete_task(conn, card["id"], summary="cause found")
        self.assertIn("sent to the main bot", " ".join(cron_repair.tend(self.home, self.clock.now + 3700)))

    def test_an_answer_the_locked_board_refused_is_written_later_and_not_chased(self) -> None:
        self.stuck_goal()
        self.look()
        task = self.done()
        self.assertIsNotNone(stewardship.brief(self.home, "turn-l", f"[kanban] {task} completed"))
        with mock.patch.object(kb, "add_comment", side_effect=sqlite3.OperationalError("database is locked")), \
                self.assertLogs(level=logging.WARNING):
            stewardship.answered("turn-l", BOT, "Ack: seen.\nDecision: retry.")
        self.look(3700)
        self.assertEqual(self.comments(task), ["Ack: seen.\nDecision: retry."])

    def test_answer_survives_a_failed_board_open_and_later_event_read(self) -> None:
        self.stuck_goal()
        self.look()
        task = self.done()
        self.assertIsNotNone(stewardship.brief(self.home, "turn-open", f"[kanban] {task} completed"))
        reply = "Ack: seen.\nDecision: retry."
        with mock.patch.object(kbc, "connect_closing", side_effect=sqlite3.OperationalError("unavailable")), self.assertLogs(level=logging.WARNING):
            stewardship.answered("turn-open", BOT, reply)
        stewardship._briefed.clear()  # a new process picks up the saved answer
        with mock.patch.object(stewardship, "_ended", side_effect=sqlite3.OperationalError("locked")), self.assertLogs(level=logging.WARNING):
            self.look(3700)
        self.assertEqual(self.comments(task), [])
        self.look(3700)
        self.look(3700)
        self.assertEqual(self.comments(task), [reply])

    def test_event_read_failure_during_answer_is_retried(self) -> None:
        self.stuck_goal()
        self.look()
        task = self.done()
        self.assertIsNotNone(stewardship.brief(self.home, "turn-read", f"[kanban] {task} completed"))
        reply = "Ack: seen.\nDecision: retry."
        with mock.patch.object(stewardship, "_ended", side_effect=sqlite3.OperationalError("locked")), self.assertLogs(level=logging.WARNING):
            stewardship.answered("turn-read", BOT, reply)
        self.assertEqual(self.comments(task), [])
        self.look(3700)
        self.assertEqual(self.comments(task), [reply])

    def test_late_and_deferred_replies_cannot_acknowledge_a_new_report(self) -> None:
        self.stuck_goal()
        self.look()
        task = self.done()
        for turn in ("turn-deferred", "turn-late"):
            self.assertIsNotNone(stewardship.brief(self.home, turn, f"[kanban] {task} completed"))
        reply = "Ack: earlier report.\nDecision: retry."
        with mock.patch.object(kb, "add_comment", side_effect=sqlite3.OperationalError("locked")), self.assertLogs(level=logging.WARNING):
            stewardship.answered("turn-deferred", BOT, reply)
        with kbc.connect_closing() as conn, kb.write_txn(conn):
            kb._append_event(conn, task, "completed", {"summary": "a new report"})
        stewardship.answered("turn-late", BOT, reply)
        self.look(3700)
        self.assertEqual([body.split()[0] for body in self.comments(task)], ["resent"])

    def test_replay_after_a_committed_answer_does_not_duplicate_it(self) -> None:
        self.stuck_goal()
        self.look()
        task = self.done()
        self.assertIsNotNone(stewardship.brief(self.home, "turn-replay", f"[kanban] {task} completed"))
        reply = "Ack: seen.\nDecision: retry."
        write = stewardship.write_text_atomic

        def stop_before_cleanup(path, text):
            if path == stewardship._held(self.home) and json.loads(text) == {}:
                raise KeyboardInterrupt
            write(path, text)

        with mock.patch.object(stewardship, "write_text_atomic", stop_before_cleanup), self.assertRaises(KeyboardInterrupt):
            stewardship.answered("turn-replay", BOT, reply)
        self.assertEqual(self.comments(task), [reply])
        self.look(3700)
        self.assertEqual(self.comments(task), [reply])

    def test_same_second_reports_keep_the_new_answer_when_an_older_turn_finishes_last(self) -> None:
        self.stuck_goal()
        self.look()
        task = self.done()
        wake = f"[kanban] {task} completed"
        self.assertIsNotNone(stewardship.brief(self.home, "turn-slow", wake))
        self.assertIsNotNone(stewardship.brief(self.home, "turn-first", wake))
        first = "Ack: first report.\nDecision: retry."
        stewardship.answered("turn-first", BOT, first)
        with kbc.connect_closing() as conn, kb.write_txn(conn):
            kb._append_event(conn, task, "completed", {"summary": "another report"})
        self.assertIsNotNone(stewardship.brief(self.home, "turn-new", wake))
        second = "Ack: new report.\nDecision: escalate."
        with mock.patch.object(kbc, "connect_closing", side_effect=sqlite3.OperationalError("unavailable")), self.assertLogs(level=logging.WARNING):
            stewardship.answered("turn-new", BOT, second)
            stewardship.answered("turn-slow", BOT, first)
        self.look(3700)
        self.assertEqual(self.comments(task), [first, second])

    def test_an_undelivered_report_wakes_nobody_later(self) -> None:
        self.stuck_goal()
        self.look()
        task = self.done()
        for _ in range(4):
            self.look(3700)
        with kbc.connect_closing() as conn:
            self.assertEqual(notify.list_notify_subs(conn, task), [])

    def test_an_unreadable_rotated_log_hides_no_current_failure(self) -> None:
        self.log("Context engine 'omh' not found", 120, 60, 1)
        rotated = self.home / "logs" / "errors.log.1"
        rotated.write_text("old\n", encoding="utf-8")
        real = type(rotated).open

        def refuse(path, *args, **kwargs):
            if path.name == "errors.log.1":
                raise PermissionError("denied")
            return real(path, *args, **kwargs)

        with mock.patch.object(type(rotated), "open", refuse), self.assertLogs(level=logging.WARNING):
            self.look()
        self.assertEqual(len(self.filed("omh-steward:omh:")), 1)

if __name__ == "__main__":
    unittest.main()
