"""Failing cron jobs become repair cards (`cron_repair: on`); Hermes' own board, jobs and run ledger, skipped without them."""

from __future__ import annotations

from datetime import datetime
import os
import unittest
from unittest import mock

from omh.plugin_bundle.omh import card_contract, kanban_lifecycle, open_goals
import test_open_goals as goals

try:
    from cron import executions, jobs
    from hermes_cli import kanban_db as kb, kanban_db_connect as kbc, kanban_db_notify as notify
except ImportError:
    kb = None


@unittest.skipIf(kb is None, "Hermes is not installed")
class CronRepairTests(goals.GoalCase):
    def setUp(self) -> None:
        super().setUp()
        clock = mock.patch.object(executions, "_hermes_now", lambda: datetime.fromtimestamp(self.clock.now).astimezone())  # the ledger reads its own clock
        clock.start()
        self.addCleanup(clock.stop)
        self.turn_on("on")
        script = self.home / "scripts" / "nightly.py"
        script.parent.mkdir(exist_ok=True)
        script.write_text("print(1)", encoding="utf-8")
        self.job = jobs.create_job(None, "every 1h", name="nightly", script="nightly.py", no_agent=True, deliver="local")["id"]

    def turn_on(self, value: str) -> None:
        self.choose("free")
        config = self.home / "config.yaml"
        config.write_text(f"{config.read_text(encoding='utf-8')}        cron_repair: {value}\n", encoding="utf-8")
        self.assertEqual(card_contract.setting(self.home, "cron_repair"), value)

    def ran(self, ok: bool, later: float = 60) -> None:
        self.clock.now += later
        run = executions.create_execution(self.job, source="test")
        executions.finish_execution(run["id"], success=ok, error=None if ok else "boom `x`")

    def cards(self) -> list:
        with kbc.connect_closing() as conn:
            return conn.execute("SELECT * FROM tasks WHERE created_by = 'omh-cron-repair' ORDER BY rowid").fetchall()

    def test_two_failures_file_one_card_and_a_good_run_closes_it(self) -> None:
        self.ran(False)
        self.look()
        self.assertEqual(self.cards(), [])
        self.ran(False)
        self.assertIn("nightly: failed 2 times, filed", self.look())
        self.ran(False)
        self.look()
        [card] = self.cards()
        missing, checks = card_contract.read(card["body"])
        self.assertEqual((card["status"], card["assignee"], missing), ("ready", "default", ""))
        folder = goals.Path(card["workspace_path"])
        self.assertFalse(kanban_lifecycle.passes_now(folder, checks), "the check fails before the repair")
        self.ran(True)
        self.assertTrue(kanban_lifecycle.passes_now(folder, checks))
        self.assertIn("runs again", self.look())
        self.assertEqual(self.cards()[0]["status"], "done")

    def test_a_parked_card_wakes_after_another_failure_and_closes_from_parked(self) -> None:
        self.ran(False)
        self.ran(False)
        self.look()
        [card] = self.cards()
        with kbc.connect_closing() as conn:
            kb.claim_task(conn, card["id"])
            self.clock.now += 60
            self.assertTrue(kb.schedule_task(conn, card["id"], reason="fixed, waits for the next run"))
        self.look(60)
        self.assertEqual(self.cards()[0]["status"], "scheduled", "nothing ran since")
        self.ran(False)
        self.assertIn("failed again", self.look())
        with kbc.connect_closing() as conn:
            kb.claim_task(conn, card["id"])
            self.assertTrue(kb.schedule_task(conn, card["id"], reason="fixed again"))
        self.ran(True)
        self.look()
        self.assertEqual(self.cards()[0]["status"], "done")

    def test_a_blocked_repair_speaks_where_the_job_delivers_and_only_then(self) -> None:
        jobs.update_job(self.job, {"deliver": "telegram:42"})
        self.ran(False)
        self.ran(False)
        self.look()
        [card] = self.cards()
        with kbc.connect_closing() as conn:
            self.assertEqual(notify.list_notify_subs(conn, card["id"]), [], "a repair under way says nothing")
            self.assertTrue(kb.block_task(conn, card["id"], reason="sign in to Slack", kind="needs_input"))
        self.assertIn("needs you", self.look())
        self.assertNotIn("needs you", self.look())
        with kbc.connect_closing() as conn:
            [row] = notify.list_notify_subs(conn, card["id"])
            self.assertEqual((row["platform"], row["chat_id"]), ("telegram", "42"))
            *_, events = notify.claim_unseen_events_for_sub(
                conn, task_id=card["id"], platform="telegram", chat_id="42", kinds=("blocked",))
        self.assertEqual([event.kind for event in events], ["blocked"])

    def test_off_paused_and_archived_file_nothing(self) -> None:
        self.ran(False)
        self.ran(False)
        self.turn_on("off")
        self.look()
        self.assertEqual(self.cards(), [])
        self.turn_on("on")
        jobs.pause_job(self.job)
        self.look()
        self.assertEqual(self.cards(), [])
        jobs.resume_job(self.job)
        self.look()
        with kbc.connect_closing() as conn:
            kb.archive_task(conn, self.cards()[0]["id"])
        self.ran(False)
        self.look()
        self.assertEqual([card["status"] for card in self.cards()], ["archived"])
        for _ in range(25):  # longer than the runs the loop reads
            self.ran(False)
        self.look()
        self.assertEqual([card["status"] for card in self.cards()], ["archived"], "dismissed through a long streak")
        self.ran(True)
        self.ran(False)
        self.ran(False)
        self.look()
        self.assertEqual([card["status"] for card in self.cards()], ["archived", "ready"], "a new streak is new")

    def test_the_repair_worker_sends_and_runs_nothing(self) -> None:
        self.ran(False)
        self.ran(False)
        self.look()
        [card] = self.cards()
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": card["id"]}):
            for name, args in (("terminal", {"command": f"hermes cron run {self.job}"}), ("cronjob_manage", {}), ("mcp__slack__send_message", {})):
                got = open_goals.before_tool({"tool_name": name, "hermes_home": str(self.home)}, args)
                self.assertEqual((got or {}).get("action"), "block", name)
            self.assertIsNone(open_goals.before_tool({"tool_name": "terminal", "hermes_home": str(self.home)}, {"command": "hermes cron list"}))


if __name__ == "__main__":
    unittest.main()
