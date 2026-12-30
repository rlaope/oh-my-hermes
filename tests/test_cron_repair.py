"""Failing cron jobs become diagnosis cards (`cron_repair: on`); Hermes' own board, jobs and run ledger, skipped without them."""

from __future__ import annotations

from datetime import datetime
import os
import unittest
from unittest import mock

from omh.plugin_bundle.omh import card_contract, kanban_lifecycle, open_goals
import test_open_goals as goals

try:
    from cron import executions, jobs
    from hermes_cli import kanban_db as kb, kanban_db_connect as kbc
except ImportError:
    kb = None


def schedule(case: goals.GoalCase) -> None:
    """One hourly job, `cron_repair: on`, and the run ledger on the test's clock."""
    clock = mock.patch.object(executions, "_hermes_now", lambda: datetime.fromtimestamp(case.clock.now).astimezone())
    clock.start()
    case.addCleanup(clock.stop)
    turn_on(case, "on")
    script = case.home / "scripts" / "nightly.py"
    script.parent.mkdir(exist_ok=True)
    script.write_text("print(1)", encoding="utf-8")
    case.job = jobs.create_job(None, "every 1h", name="nightly", script="nightly.py", no_agent=True, deliver="local")["id"]


def turn_on(case: goals.GoalCase, value: str) -> None:
    case.choose("free")
    config = case.home / "config.yaml"
    config.write_text(f"{config.read_text(encoding='utf-8')}        cron_repair: {value}\n", encoding="utf-8")
    case.assertEqual(card_contract.setting(case.home, "cron_repair"), value)


def ran(case: goals.GoalCase, ok: bool, later: float = 60) -> None:
    case.clock.now += later
    run = executions.create_execution(case.job, source="test")
    executions.finish_execution(run["id"], success=ok, error=None if ok else "boom `x`")


@unittest.skipIf(kb is None, "Hermes is not installed")
class CronRepairTests(goals.GoalCase):
    turn_on = turn_on
    ran = ran

    def setUp(self) -> None:
        super().setUp()
        schedule(self)

    def cards(self) -> list:
        with kbc.connect_closing() as conn:
            return conn.execute("SELECT * FROM tasks WHERE idempotency_key LIKE 'omh-steward:cron:%' ORDER BY rowid").fetchall()

    def test_two_failures_file_one_diagnosis_and_a_good_run_dismisses_it(self) -> None:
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
        self.assertFalse(kanban_lifecycle.passes_now(goals.Path(card["workspace_path"]), checks), "no report yet")
        self.ran(True)
        self.assertIn("runs again", self.look())
        self.assertEqual(self.cards()[0]["status"], "archived")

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

    def test_the_diagnosing_worker_sends_and_runs_nothing(self) -> None:
        from omh.plugin_bundle.omh import stewardship

        self.ran(False)
        self.ran(False)
        self.look()
        [card] = self.cards()
        report_file = stewardship.report_name(card["idempotency_key"])
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": card["id"]}):
            for name, args in (
                ("terminal", {"command": f"hermes cron run {self.job}"}),
                ("terminal", {"command": "hermes cron list && touch pwned"}),
                ("cronjob_manage", {"action": "run"}),
                ("mcp__slack__send_message", {}),
                ("process_manage", {"action": "kill", "session_id": "proc-1"}),
                ("write_file", {"path": str(self.home / "config.yaml"), "content": "x"}),
                ("execute_code", {"code": "print(1)"}),
                ("tool_call", {"calls": [{"name": "process_manage", "arguments": {"action": "kill"}}]}),
                ("kanban_complete", {"task_id": "t_00000000", "summary": "wrong card"}),
            ):
                got = open_goals.before_tool({"tool_name": name, "hermes_home": str(self.home)}, args)
                self.assertEqual((got or {}).get("action"), "block", name)
            for name, args in (
                ("terminal", {"command": "hermes cron list"}),
                ("read_file", {"path": str(self.home / "config.yaml")}),
                ("write_file", {"path": report_file, "content": "# root cause"}),
                ("kanban_complete", {"summary": "root cause found"}),
            ):
                self.assertIsNone(open_goals.before_tool({"tool_name": name, "hermes_home": str(self.home)}, args), name)

    def test_legacy_cron_repair_cards_retire_and_keep_guard_while_running(self) -> None:
        self.ran(False)
        self.ran(False)
        with kbc.connect_closing() as conn:
            ready_legacy = kb.create_task(conn, title="Old repair", body="legacy", assignee="default",
                                          idempotency_key=f"omh-cron-repair:{self.job}:r1")
        out = self.look()
        self.assertIn("retired legacy cron repair card", out)
        with kbc.connect_closing() as conn:
            self.assertEqual(kb.get_task(conn, ready_legacy).status, "archived")
        self.assertEqual(len(self.cards()), 1)
        # A running legacy card stays guarded and avoids filing a second concurrent diagnosis
        with kbc.connect_closing() as conn:
            kb.archive_task(conn, self.cards()[0]["id"])
            running_legacy = kb.create_task(conn, title="Running old repair", body="legacy", assignee="default",
                                            idempotency_key=f"omh-cron-repair:{self.job}:r2")
            conn.execute("UPDATE tasks SET status = 'running' WHERE id = ?", (running_legacy,))
        self.ran(True)
        self.ran(False)
        self.ran(False)
        self.look()
        self.assertEqual(len(self.cards()), 1, "no duplicate while legacy card runs")
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": running_legacy}):
            for name, args in (("cronjob_manage", {"action": "run"}), ("write_file", {"path": "report.md", "content": "x"})):
                got = open_goals.before_tool({"tool_name": name, "hermes_home": str(self.home)}, args)
                self.assertEqual((got or {}).get("action"), "block", name)


if __name__ == "__main__":
    unittest.main()
