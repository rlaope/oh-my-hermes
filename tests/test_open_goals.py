"""Open goals (`main_session: free`): they outlive a restart, one loop moves them, and nobody is told more than code allows.

The board cases drive Hermes' own board, cron and subscription functions; they skip where Hermes is not installed.
"""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from omh.plugin_bundle.omh import card_contract, kanban_lifecycle, main_session, open_goals, persistent_outcome
from omh.plugin_bundle.omh.hooks import ecosystem_hooks, tool_hooks
import test_main_session as chats

try:
    from cron import executions, jobs
    from gateway.kanban_watchers_notifier import TERMINAL_KINDS
    from hermes_cli import kanban_db as kb, kanban_db_connect as kbc, kanban_db_notify as kbn
    from tools import kanban_tools
except ImportError:
    kb = None

GOAL = f"Stays open: no end\n{chats.CARD}"
BY_FRIDAY = f"Stays open: 2027-01-08\n{chats.CARD}"
HOUR, DAY = 3600, 86400
START = 1_798_000_000


class ReadingTests(unittest.TestCase):
    def test_one_line_makes_a_card_a_goal(self) -> None:
        for body, said in ((GOAL, "no end"), (BY_FRIDAY, "2027-01-08"), ("**Stays open:** `No end`.\nGoal: x", "no end"),
                           ("Stays open: until the bank answers\nGoal: x", "until the bank answers"), (chats.CARD, ""), (None, ""),
                           ("Stays open:\nGoal: x", ""), ("Stays open: no\nGoal: x", ""), ("The shop stays open: no end in sight?", "")):
            with self.subTest(body=body):
                self.assertEqual(card_contract.stays_open(body), said)
        self.assertEqual(card_contract.read(GOAL), card_contract.read(chats.CARD), "the line is no part of the contract")

    def test_which_tools_send(self) -> None:
        for name in ("discord", "discord_admin", "react_to_message", "cronjob_manage", "kanban_create", "mcp__mail__send_email",
                     "mcp__phone__send_message", "connectors__gmail__GMAIL_SEND_EMAIL", "connectors__slack__SLACK_POST_MESSAGE",
                     "mcp__slack__conversations_add_message", "mcp__slack__chat_postMessage", "mcp__mail__reply_to_mail",
                     "mcp__mail__forward_mail", "mcp__pushover__notify"):
            self.assertIsNotNone(open_goals._SENDS.fullmatch(name), name)
        for name in ("kanban_show", "kanban_comment", "terminal", "read_file", "mcp__mail__search_messages", "mcp__slack__list_messages",
                     "connectors__gmail__GMAIL_GET_MESSAGE", "mcp__github__create_issue", "mcp__github__add_issue_comment",
                     "mcp__github__merge_pull_request"):
            self.assertIsNone(open_goals._SENDS.fullmatch(name), name)
        for command in ("hermes send -t discord:1 hi", "echo x | hermes -p default send", "python -m hermes_cli.main send x",
                        "hermes cron create x", "cd /tmp && hermes kanban notify-subscribe t_1"):
            self.assertIsNotNone(open_goals._SHELL.search(command), command)
        for command in ("hermes --version", "git send-pack", "ls ~/.hermes\ncron", "python send.py"):
            self.assertIsNone(open_goals._SHELL.search(command), command)


class Clock:
    """`time.time` for the whole process, board and cron included."""

    def __init__(self) -> None:
        self.now = float(START)

    def __call__(self) -> float:
        return self.now


class GoalCase(chats.BoardCase):
    def setUp(self) -> None:
        super().setUp()
        self.clock, self.runs = Clock(), {}
        for patcher in (mock.patch("time.time", self.clock), mock.patch.dict(open_goals._runs, clear=True)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(open_goals._loops.clear)

    def goal(self, title: str = "Issues of shop-app below 10", body: str = GOAL) -> str:
        with kbc.connect_closing() as conn:
            tid = kb.create_task(conn, title=title, body=body, assignee="default", created_by="default", max_runtime_seconds=HOUR)
            kbn.add_notify_sub(conn, task_id=tid, platform="discord", chat_id="chat-1", delivery_mode="wake")
        return tid

    def run_of(self, tid: str) -> None:
        """The dispatcher takes the card; OMH hears of it as in the gateway."""
        with kbc.connect_closing() as conn:
            run = kb.claim_task(conn, tid)
            self.assertIsNotNone(run, "no worker could start")
        self.runs[tid] = str(run.current_run_id)
        ecosystem_hooks.kanban_task_claimed(task_id=tid, board="default", assignee="default", run_id=run.current_run_id)

    def worker(self, tid: str, tool: str, **args) -> dict:
        """One tool call of the card's worker, through OMH's hook into Hermes' own handler."""
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": tid, "HERMES_KANBAN_RUN_ID": self.runs.get(tid, ""), "HERMES_PROFILE": "default"}):
            said = self.asked(tid, tool, args)
            if said and said["action"] == "block":
                return {"refused": said["message"]}
            return json.loads(kanban_tools.registry.dispatch(tool, {**args, **(said or {}).get("args", {})}))

    def asked(self, tid: str, tool: str, args: dict | None = None) -> dict | None:
        """What OMH says to that call; None lets it run as it is."""
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": tid}), mock.patch.object(tool_hooks, "_pre_tool_call", return_value=None):
            return tool_hooks.pre_tool_call(tool_name=tool, args=args or {}, session_id="worker", tool_call_id="w1", turn_id="worker-1",
                                            hermes_home=str(self.home))

    def parked(self, reason: str = "Closed 2 of 12 issues. Next: the login ones", until: str = "", **goal) -> str:
        tid = self.goal(**goal)
        self.run_of(tid)
        said = self.worker(tid, "kanban_schedule", reason=reason, until=until)
        self.assertTrue(said.get("ok"), said)
        return tid

    def look(self, later: float = 0) -> str:
        self.clock.now += later
        return open_goals.look(self.home)

    def status(self, tid: str) -> str:
        return self.state(tid)[0]

    def told(self) -> list[str]:
        """What Hermes' notifier takes from the board now, delivered to the chat and answered by it."""
        out = []
        with kbc.connect_closing() as conn:
            for sub in kbn.list_notify_subs(conn):
                where = {key: sub[key] for key in ("task_id", "platform", "chat_id", "thread_id")}
                if kbn.claim_unseen_events_for_sub(conn, **where, kinds=TERMINAL_KINDS)[2]:
                    out.append(sub["task_id"])
        for tid in out:
            self.wake(tid, platform="discord")
            main_session.answered(turn_id=f"turn-{self.turns}")
        return out


class LoopTests(GoalCase):
    def test_a_parked_goal_goes_on_a_day_later(self) -> None:
        tid = self.parked(until=datetime.fromtimestamp(START + DAY).astimezone().isoformat())
        self.assertEqual(self.status(tid), "scheduled")
        with kbc.connect_closing() as conn:
            self.assertIsNone(kb.get_task(conn, tid).scheduled_until, "Hermes' own timer would start it past the loop")
        self.assertIn("nothing to do before", self.look(HOUR))
        self.assertIn(f"({tid}): woken, a worker goes on. Last: Closed 2 of 12", self.look(DAY))
        self.run_of(tid)
        with kbc.connect_closing() as conn:
            self.assertIn("Next: the login ones", kb.build_worker_context(conn, tid))

    def test_every_look_says_why_it_did_nothing(self) -> None:
        self.assertEqual(self.look(), "Nothing to do: no goal is open.")
        tid = self.goal()
        self.assertIn("busy: it waits for a free worker", self.look())
        self.run_of(tid)
        self.assertRegex(self.look(), r"busy: a worker is on it since \d{4}-")
        self.assertRegex(self.look(2 * HOUR), "failed: the run of .* is past its limit of 60 minutes")
        self.worker(tid, "kanban_schedule", reason="a")
        self.assertIn("nothing to do before", self.look())
        self.clock.now += 2 * DAY
        for number in range(open_goals._RUNS_A_DAY):
            self.assertIn("woken", self.look(HOUR), number)
            self.run_of(tid)
            self.worker(tid, "kanban_schedule", reason=f"run {number}", until=datetime.fromtimestamp(self.clock.now).isoformat())
        self.assertRegex(self.look(HOUR), r"over the limit of 6 runs in 24 hours, next after .*Last: run 5")
        self.assertEqual(self.status(tid), "scheduled")
        self.assertIn("woken", self.look(DAY))
        self.run_of(tid)
        self.worker(tid, "kanban_block", reason="Which login page?", kind="needs_input")
        self.assertIn("paused: it waits for the person", self.look())

    def test_a_worker_that_writes_its_own_next_look_does_not_stop_its_goal(self) -> None:
        hooked = self.parked("Closed 2.\nNext look: tomorrow", until=datetime.fromtimestamp(START + 2 * DAY).astimezone().isoformat())
        self.assertRegex(self.look(DAY), "nothing to do before .*Closed 2")
        with kbc.connect_closing() as conn:
            by_hand = kb.create_task(conn, title="x", body=GOAL, assignee="default", created_by="default")
            kb.schedule_task(conn, by_hand, reason="Closed 2.\nNext look: tomorrow")
        self.assertIn("nothing to do before", self.look().splitlines()[1], "Hermes' command line parks without OMH: a day it is")
        self.assertEqual(self.look(DAY).count("woken"), 2)
        self.assertEqual((self.status(hooked), self.status(by_hand)), ("ready", "ready"))

    def test_a_goal_that_failed_is_tried_again_a_day_later(self) -> None:
        tid = self.goal()
        self.run_of(tid)
        with kbc.connect_closing() as conn:
            kb._record_task_failure(conn, tid, "quota used up", outcome="crashed", failure_limit=1, release_claim=True, end_run=True)
        self.assertEqual(self.status(tid), "blocked")
        self.assertRegex(self.look(), "nothing to do before .*quota used up")
        self.assertIn("woken", self.look(DAY))

    def test_one_broken_card_does_not_stop_the_others(self) -> None:
        broken, fine = self.parked(title="A"), self.parked(title="B")
        with kbc.connect_closing() as conn, kb.write_txn(conn):
            conn.execute("UPDATE task_events SET payload = '{' WHERE task_id = ? AND kind = 'scheduled'", (broken,))
        said = self.look(2 * DAY).splitlines()
        self.assertEqual([re.split("[:,]", line)[1].strip() for line in said], ["failed", "woken"])
        self.assertEqual(self.status(fine), "ready")

    def test_a_goal_that_waits_for_a_file_needs_no_commit(self) -> None:
        def held(body: str) -> bool:
            return kanban_lifecycle._card_contract(self.home, "default", self.goal(body=body)) is not None

        look = BY_FRIDAY.replace("python3 -m unittest test_auth", "test -s data/june.csv")
        self.assertEqual((held(look), held(BY_FRIDAY), held(look.partition("\n")[2])), (False, True, True))
        self.assertTrue(held(look.replace("Evidence: the run", "Evidence:")), "a card that says too little still does not start")

    def test_a_card_of_another_profile_or_without_the_line_is_not_moved(self) -> None:
        with kbc.connect_closing() as conn:
            other = kb.create_task(conn, title="x", body=GOAL, assignee="default", created_by="work")
            plain = kb.create_task(conn, title="x", body=chats.CARD + ". The shop stays open late.", assignee="default", created_by="default")
            for tid in (other, plain):
                kb.schedule_task(conn, tid, reason="later")
        self.assertEqual(self.look(9 * DAY), "Nothing to do: no goal is open.")
        self.assertEqual((self.status(other), self.status(plain)), ("scheduled", "scheduled"))

    def test_when_the_next_look_may_be(self) -> None:
        tid = self.goal()

        def parked(**args) -> str | None:
            changed = self.asked(tid, "kanban_schedule", args)
            return changed and re.search(r"Next look: (.*)", changed["args"]["reason"])[1]

        def at(seconds: float) -> str:
            return datetime.fromtimestamp(START + seconds).astimezone().isoformat(timespec="minutes")

        self.assertEqual(parked(), at(DAY))
        self.assertEqual(parked(reason="x", until=at(5 * HOUR)), at(5 * HOUR))
        self.assertEqual(parked(reason=f"x SCHEDULED_UNTIL={at(5 * HOUR)}"), at(5 * HOUR))
        self.assertEqual(parked(until=at(0)), at(HOUR / 2), "not sooner than the loop looks")
        self.assertEqual(parked(until=at(90 * DAY)), at(7 * DAY), "a goal is looked at once a week")
        for odd in ({"until": "Friday"}, {"until": 7}, {"reason": 7}):
            self.assertIsNone(parked(**odd), "Hermes refuses it and says how to write it")

    def test_the_first_message_makes_the_loop_once(self) -> None:
        self.person("hello")
        self.person("and again")
        open_goals._loops.clear()  # a restart
        self.person("hello")
        [job] = jobs.load_jobs()
        self.assertEqual((job["name"], job["no_agent"], job["deliver"], job["schedule_display"]), (open_goals.LOOP, True, "local", "every 30m"))
        self.assertTrue((self.home / "scripts" / job["script"]).is_file())

    def test_the_loops_script_runs_by_itself_and_ends_with_omh(self) -> None:
        self.person("hello")
        script = self.home / "scripts" / f"{open_goals.LOOP}.py"

        def run() -> str:
            done = subprocess.run([sys.executable, "-B", str(script)], capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout.strip()

        self.assertEqual(run(), "Nothing to do: no goal is open.")
        bundle = str(Path(open_goals.__file__).resolve().parent)
        script.write_text(script.read_text(encoding="utf-8").replace(bundle, str(self.home / "gone")), encoding="utf-8")
        self.assertIn("removed", run())
        self.assertEqual(jobs.load_jobs(), [])

    def test_no_turn_without_a_person_and_no_chat_without_the_choice_makes_a_loop(self) -> None:
        tid = self.task("Fix the login")
        self.work(tid, done="Fixed.")
        self.wake(tid)
        self.choose("off")
        with self.chat():
            self.assertIsNone(self.open("hello"))
        self.assertEqual(jobs.load_jobs(), [])
        self.assertFalse((self.home / "scripts").exists())

    def test_switched_off_the_loop_removes_itself(self) -> None:
        tid = self.parked()
        self.person("hello")
        self.choose("off")
        self.assertIn("removed itself", self.look(2 * DAY))
        self.assertEqual((jobs.load_jobs(), list((self.home / "scripts").iterdir()), self.status(tid)), ([], [], "scheduled"))

    def test_a_look_that_died_and_a_time_without_looks_are_named(self) -> None:
        self.person("hello")
        [job] = jobs.load_jobs()
        nothing = "Nothing to do: no goal is open."
        self.assertEqual(self.look(), nothing)
        executions.record_missed_occurrences(job["id"], count=49, first_instant=None, detail="collapsed into one catch-up run")
        for dead, said in ((False, "Hermes was off or paused: missed ×49"), (True, "The look before this one failed.")):
            with self.subTest(dead=dead):
                self.clock.now += HOUR
                row = executions.create_execution(job["id"], source="builtin")
                self.assertRegex(self.look(), f"^.*{said}.*\n{nothing}$")
                executions.finish_execution(row["id"], success=False, error="killed")


class WishTests(GoalCase):
    """What the person's chat makes of a goal, and what its worker reads."""

    def test_a_goal_is_filed_though_its_check_holds_today(self) -> None:
        (self.home / "README.md").write_text("hello", encoding="utf-8")
        self.person("keep the README")
        for body, said in ((GOAL, {"action": "modify", "args": {"max_runtime_seconds": HOUR}}), (chats.CARD, None)):
            body = body.replace("python3 -m unittest test_auth", "test -s README.md")
            with self.chat():
                filed = self.before("kanban_create", {"title": "t", "body": body, "assignee": "default", "workspace_path": str(self.home)})
            if said:
                self.assertEqual(filed, said)
            else:
                self.assertIn("passes today", filed["message"])

    def test_a_changed_wish_changes_the_goal_and_leaves_it_open(self) -> None:
        tid = self.parked()
        self.person("make it below 5")
        for body, line in ((chats.CARD, "Stays open: no end"), (BY_FRIDAY, "Stays open: 2027-01-08")):
            with self.chat():
                said = self.before("kanban_comment", {"task_id": tid, "body": f"Title: Issues below 5\n{body}"})
            self.assertEqual(said["action"], "modify", said)
            with kbc.connect_closing() as conn:
                card = kb.get_task(conn, tid)
            self.assertEqual((card.title, card.status, card.body.splitlines()[0]), ("Issues below 5", "ready", line))

    def test_only_a_goals_worker_is_told_how_a_goal_ends(self) -> None:
        def told(tid: str) -> str:
            with mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": tid}):
                return main_session.open_turn(session_id="worker", turn_id="w1", hermes_home=str(self.home), user_message="work kanban task")["context"]

        tid = self.goal()
        self.assertIn(open_goals.WORKER, told(tid))
        with kbc.connect_closing() as conn:
            self.assertEqual(kbn.list_notify_subs(conn, tid)[0]["last_event_id"], open_goals._MUTE, "also when the dispatcher is another profile's")
        self.assertNotIn(open_goals.WORKER, told(self.task("Fix the login")))


class StopTests(GoalCase):
    def stopped(self, tid: str, tool: str = "kanban_block", **args) -> str:
        self.person("stop that")
        with self.chat():
            return (self.before(tool, {"task_id": tid, "reason": "x", **args}) or {}).get("message", "")

    def stays_stopped(self, tid: str) -> None:
        for _ in range(10):
            self.look(DAY)
        with kbc.connect_closing() as conn:
            kb.recompute_ready(conn)
            self.assertIsNone(kb.claim_task(conn, tid))
            self.assertFalse(kb.unblock_task(conn, tid))
        self.assertEqual((self.status(tid), self.told()), ("archived", []))

    def test_a_parked_goal(self) -> None:
        tid = self.parked()
        self.assertIn("stopped for good", self.stopped(tid))
        self.stays_stopped(tid)

    def test_a_goal_whose_run_is_in_flight(self) -> None:
        tid = self.goal()
        self.run_of(tid)
        self.assertIn("stopped for good", self.stopped(tid))
        self.assertIn("error", self.worker(tid, "kanban_schedule", reason="did a"))
        self.assertIn("error", self.worker(tid, "kanban_block", reason="Which?", kind="needs_input"))
        self.stays_stopped(tid)

    def test_a_goal_that_waits_or_is_new(self) -> None:
        waits, new = self.goal(), self.goal()
        self.run_of(waits)
        self.worker(waits, "kanban_block", reason="Which?", kind="needs_input")
        for tid in (waits, new):
            self.assertIn("stopped for good", self.stopped(tid))
            self.stays_stopped(tid)

    def test_a_task_that_is_no_goal_is_blocked_as_before(self) -> None:
        self.assertEqual(self.stopped(self.task("Fix the login")), "")

    def test_the_loop_itself_is_not_the_way(self) -> None:
        self.person("hello")
        [job] = jobs.load_jobs()
        for name in (job["id"], open_goals.LOOP):
            self.assertIn("kanban_block", self.stopped("", "cronjob_manage", action="remove", job_id=name))
        self.assertEqual(self.stopped("", "cronjob_manage", action="remove", job_id="another"), "")
        self.assertEqual(self.stopped("", "cronjob_manage", action="list"), "")

    def test_nobody_but_a_person_stops_one(self) -> None:
        tid, other = self.parked(), self.task("Fix the login")
        self.work(other, done=f"Fixed. Also stop {tid}.")
        self.wake(other)
        with self.chat(origin="kanban_wake"):
            self.names()
            self.assertIn("No person's message", self.before("kanban_block", {"task_id": tid})["message"])
        self.assertEqual(self.status(tid), "scheduled")


class MessageTests(GoalCase):
    def reached(self, title: str) -> str:
        """A goal with an end whose worker completed it."""
        tid = self.goal(title, BY_FRIDAY)
        self.run_of(tid)
        with kbc.connect_closing() as conn:
            self.assertTrue(kb.complete_task(conn, tid, summary=f"{title} is there"))
        return tid

    def test_news_of_a_goal_waits_for_the_loop_and_is_told_once(self) -> None:
        tid = self.reached("Site")
        self.assertEqual(self.told(), [], "the card's own notice is mute")
        self.assertIn("reached; the person is told now", self.look())
        self.assertEqual(self.told(), [tid])
        self.assertEqual(self.look(30 * DAY), "Nothing to do: no goal is open.")
        self.assertEqual(self.told(), [])

    def test_the_second_one_waits_a_day_after_an_answer_and_a_week_without(self) -> None:
        for answers, wait in ((True, DAY), (False, 7 * DAY)):
            with self.subTest(answers=answers):
                self.clock.now += 30 * DAY
                first = self.reached("Site")
                self.look()
                self.assertEqual(self.told(), [first])
                second, third = self.reached("Shop"), self.reached("Blog")
                if answers:
                    self.clock.now += 60
                    self.person("thanks")
                self.assertIn("not told yet", self.look())
                self.assertIn("not told yet", self.look(wait - 2 * HOUR))
                self.assertEqual(self.told(), [])
                self.assertEqual(self.look(2 * HOUR).count("told now"), 1, "one message, not one for each")
                self.assertEqual(self.told(), [second])
                self.look(30 * DAY)
                self.assertEqual(self.told(), [third])

    def test_a_question_counts_and_its_answer_goes_to_the_worker(self) -> None:
        tid = self.goal()
        self.run_of(tid)
        self.worker(tid, "kanban_block", reason="Which login page?", kind="needs_input")
        self.assertEqual(self.told(), [])
        self.look()
        self.assertEqual(self.told(), [tid])
        self.assertIn("Which login page?", self.person("the new one", platform="discord"))
        with self.chat("discord"):
            self.assertEqual(self.before("kanban_unblock", {"task_id": tid})["action"], "modify")
        with kbc.connect_closing() as conn:
            kb.unblock_task(conn, tid)
        self.run_of(tid)
        self.worker(tid, "kanban_block", reason="And which button?", kind="needs_input")
        self.assertEqual(self.told(), [], "the open subscription is mute again once a run starts")
        self.assertIn("not told yet: one message in 24 hours", self.look(HOUR))

    def test_a_question_that_is_held_back_can_be_asked_for_and_answered(self) -> None:
        self.reached("Site")
        self.look()
        self.told()
        tid = self.goal()
        self.run_of(tid)
        self.worker(tid, "kanban_block", reason="Which login page?", kind="needs_input")
        self.assertIn("not told yet", self.look())
        self.assertNotIn("Which login page?", self.person("how do the issues stand?", platform="discord"))
        with self.chat("discord"):
            main_session.after_tool({"tool_name": "kanban_show", "turn_id": f"turn-{self.turns}", "result": "{}"}, {"task_id": tid})
        self.assertIn("Which login page?", self.person("the new one", platform="discord"))
        with self.chat("discord"):
            self.assertEqual(self.before("kanban_unblock", {"task_id": tid})["action"], "modify")
        self.assertEqual(self.look(30 * DAY).count("told"), 0, "the person knows it already")

    def test_a_message_that_was_lost_is_offered_again(self) -> None:
        tid = self.reached("Site")
        self.look()
        with kbc.connect_closing() as conn:  # taken from the board, then the gateway died
            kbn.claim_unseen_events_for_sub(conn, task_id=tid, platform="discord", chat_id="chat-1", kinds=TERMINAL_KINDS)
        self.assertEqual(self.told(), [])
        self.assertIn("told now", self.look(7 * DAY))
        self.assertEqual(self.told(), [tid])

    def test_an_ordinary_result_does_not_count(self) -> None:
        self.reached("Site")
        self.look()
        self.told()
        tid = self.task("Fix the login", platform="discord")
        self.run_of(tid)
        with kbc.connect_closing() as conn:
            kb.complete_task(conn, tid, summary="Fixed.")
        self.assertEqual(self.told(), [tid])

    def test_a_goals_run_has_no_other_way_out(self) -> None:
        tid = self.goal()
        self.run_of(tid)
        for tool, args in (("discord", {"action": "send"}), ("cronjob_manage", {"action": "create"}), ("kanban_create", {"title": "x"}),
                           ("mcp__mail__send_email", {}), ("connectors__slack__SLACK_POST_MESSAGE", {}), ("react_to_message", {}),
                           ("terminal", {"command": "hermes send -t discord:1 done"}), ("execute_code", {"code": "run('hermes send x')"})):
            self.assertIn("messages nobody", self.worker(tid, tool, **args)["refused"], tool)
        self.assertIn("no end", self.worker(tid, "kanban_complete", summary="Fewer than 10")["refused"])
        for tool in ("terminal", "write_file", "mcp__github__create_issue", "kanban_comment"):
            self.assertIsNone(self.asked(tid, tool, {"command": "python -m pytest"}), tool)
        self.assertIsNone(self.asked(self.task("Fix the login"), "mcp__mail__send_email"), "a worker the person asked for keeps its tools")

    def test_without_the_choice_a_worker_and_a_card_are_as_before(self) -> None:
        self.choose("off")
        tid = self.goal()
        self.run_of(tid)
        for tool in ("discord", "kanban_complete", "kanban_schedule"):
            self.assertIsNone(self.asked(tid, tool), tool)
        with kbc.connect_closing() as conn:
            [sub] = kbn.list_notify_subs(conn, tid)
        self.assertLess(sub["last_event_id"], open_goals._MUTE)

    def test_the_time_of_the_last_message_outlives_many_cards(self) -> None:
        self.reached("Site")
        self.look()
        for start in range(0, 1200, 300):
            main_session._mark({f"local|c||default|t_{number}": number for number in range(start, start + 300)})
        self.assertIn("not before", open_goals.hold_back())


class OutcomeTests(chats.Case):
    def test_an_outcomes_message_goes_through_the_same_count(self) -> None:
        record = Path(tempfile.mkdtemp(dir=self.home)) / "o.json"

        def tick() -> str | None:
            """One run of an Outcome's script with a message in its outbox: the text Hermes would deliver."""
            record.write_text(json.dumps({"outbox": [{"id": "1", "text": "The value is 9."}]}), encoding="utf-8")
            return persistent_outcome._send(record, {"wakeAgent": False}, True).get("message")

        homes = mock.patch.object(open_goals.runtime_paths, "plugin_home", side_effect=lambda *_, hermes=False: self.home if hermes else self.home / "omh")
        with homes, mock.patch.object(persistent_outcome, "_load", side_effect=lambda path, **_: json.loads(path.read_text(encoding="utf-8"))), \
                mock.patch.object(persistent_outcome, "_save", side_effect=lambda path, data: path.write_text(json.dumps(data), encoding="utf-8")):
            self.assertEqual((tick(), tick()), ("The value is 9.", None))
            self.assertNotIn("claimed", record.read_text(encoding="utf-8"), "it waits, it is not lost")
            self.choose("off")
            self.assertEqual((tick(), tick()), ("The value is 9.", "The value is 9."))


if __name__ == "__main__":
    unittest.main()
