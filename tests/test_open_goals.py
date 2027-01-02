"""Open goals (`main_session: free`): they outlive a restart, one loop moves them, and nobody is told more than code allows.

The board cases drive Hermes' own board, cron and subscription functions; they skip where Hermes is not installed.
"""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from omh.plugin_bundle.omh import card_contract, chat_card, kanban_lifecycle, main_session, open_goals
from omh.plugin_bundle.omh.hooks import ecosystem_hooks, tool_hooks
from test_kanban_lifecycle_e2e import _commit_file, _init_repo
import test_main_session as chats

import _run_temp  # noqa: F401  (private temp directory for this run)

try:
    from cron import executions, jobs, scheduler
    from gateway.kanban_watchers_notifier import TERMINAL_KINDS
    from hermes_cli import kanban_db as kb, kanban_db_boards, kanban_db_connect as kbc, kanban_db_notify as kbn, profiles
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
                           ("```\nStays open: no end\n```\nGoal: x", ""), ("Goal: x\n~~~yaml\nStays open: no end", ""),
                           ("````\n```\nStays open: no end\n```\n````\nGoal: x", ""), ("````\n```\n````\nStays open: no end", "no end"),
                           ("```sh\nmake\n```\nStays open: no end\nGoal: x", "no end"), ("Stays open:\nGoal: x", ""), ("Stays open: no\nGoal: x", ""), ("The shop stays open: no end in sight?", "")):
            with self.subTest(body=body):
                self.assertEqual(card_contract.stays_open(body), said)
        self.assertEqual(card_contract.read(GOAL), card_contract.read(chats.CARD), "the line is no part of the contract")

    def test_which_tools_send(self) -> None:
        for name in ("discord", "discord_admin", "react_to_message", "cronjob_manage", "kanban_create", "mcp__mail__send_email",
                     "mcp__phone__send_message", "connectors__gmail__GMAIL_SEND_EMAIL", "connectors__slack__SLACK_POST_MESSAGE",
                     "mcp__slack__conversations_add_message", "mcp__slack__chat_postMessage", "mcp__mail__reply_to_mail", "connectors__google-chat__SEND_MESSAGE",
                     "mcp__mail__forward_mail", "mcp__pushover__notify"):
            self.assertIsNotNone(open_goals._SENDS.fullmatch(name), name)
        for name in ("kanban_show", "kanban_comment", "terminal", "read_file", "mcp__mail__search_messages", "mcp__slack__list_messages",
                     "connectors__gmail__GMAIL_GET_MESSAGE", "mcp__github__create_issue", "mcp__github__add_issue_comment",
                     "mcp__github__merge_pull_request", "connectors__google-chat__LIST_MESSAGES"):
            self.assertIsNone(open_goals._SENDS.fullmatch(name), name)
        for command in ("hermes send -t discord:1 hi", "echo x | hermes -p default send", "python -m hermes_cli.main send x",
                        "hermes cron create x", "cd /tmp && hermes kanban notify-subscribe t_1"):
            self.assertIsNotNone(open_goals._SHELL.search(command), command)
        for command in ("hermes --version", "hermes cron list", "hermes kanban show t_1", "git send-pack", "ls ~/.hermes\ncron", "python send.py"):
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
        self.addCleanup(open_goals._sent_back.clear)
        main_session._mark({open_goals._SAID: 0})  # as after the person's first message

    def goal(self, title: str = "Issues of shop-app below 10", body: str = GOAL, mode: str = "wake", folder: Path | None = None,
             platform: str = "discord", thread: str = "", profile: str = "") -> str:
        place = {"workspace_kind": "dir", "workspace_path": str(folder)} if folder else {}
        with kbc.connect_closing() as conn:
            tid = kb.create_task(conn, title=title, body=body, assignee="default", created_by="default", max_runtime_seconds=HOUR, **place)
            self.mark(conn, tid, self.home)
            kbn.add_notify_sub(conn, task_id=tid, platform=platform, chat_id="chat-1", delivery_mode=mode,
                               thread_id=thread or None, notifier_profile=profile or None)
        return tid

    def mark(self, conn, tid: str, home: Path) -> None:
        """What a person's chat leaves on the board when it files a goal; `WishTests` goes through the chat itself."""
        with kb.write_txn(conn):
            kb._append_event(conn, tid, "omh_goal", {"home": str(home)})

    def run_of(self, tid: str) -> None:
        """The dispatcher takes the card; OMH hears of it as in the gateway."""
        with kbc.connect_closing() as conn:
            run = kb.claim_task(conn, tid)
            self.assertIsNotNone(run, "no worker could start")
        self.runs[tid] = str(run.current_run_id)
        ecosystem_hooks.kanban_task_claimed(task_id=tid, board="default", assignee="default", run_id=run.current_run_id)
        with kbc.connect_closing() as conn, kb.write_txn(conn):  # last of all, also when OMH has parked the card at that claim
            kb._append_event(conn, tid, "spawned", {"pid": 1}, run_id=run.current_run_id)

    def worker(self, tid: str, tool: str, hooked: bool = True, **args) -> dict:
        """One tool call of the card's worker, through OMH's hooks and Hermes' own handler; not `hooked`: it dies before the second hook."""
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": tid, "HERMES_KANBAN_RUN_ID": self.runs.get(tid, ""), "HERMES_PROFILE": "default"}):
            said = self.asked(tid, tool, args)
            if said and said["action"] == "block":
                return {"refused": said["message"]}
            result = kanban_tools.registry.dispatch(tool, {**args, **(said or {}).get("args", {})})
            if hooked:
                tool_hooks.post_tool_call(tool_name=tool, args=args, result=result, session_id="worker", tool_call_id="w1", turn_id="worker-1",
                                          hermes_home=str(self.home), omh_home=str(self.home / "omh"))
            return json.loads(result)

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

    def _opt_in_loop(self, value: str = "on") -> None:
        text = (self.home / "config.yaml").read_text(encoding="utf-8")
        key = f"        {open_goals.LOOP_OPT_IN_SETTING}:"
        text = "".join(line for line in text.splitlines(keepends=True) if not line.startswith(key))
        text += f"{key} {value}\n"
        (self.home / "config.yaml").write_text(text, encoding="utf-8")

    def look(self, later: float = 0) -> str:
        self.clock.now += later
        return open_goals.look(self.home)

    def status(self, tid: str) -> str:
        return self.state(tid)[0]

    def reached(self, title: str) -> str:
        """A goal with an end whose worker completed it."""
        tid = self.goal(title, BY_FRIDAY)
        self.run_of(tid)
        with kbc.connect_closing() as conn:
            self.assertTrue(kb.complete_task(conn, tid, summary=f"{title} is there"))
        return tid

    def fetched(self) -> list[str]:
        """What Hermes' notifier takes from the board now."""
        out = []
        with kbc.connect_closing() as conn:
            for sub in kbn.list_notify_subs(conn):
                where = {key: sub[key] for key in ("task_id", "platform", "chat_id", "thread_id")}
                if kbn.claim_unseen_events_for_sub(conn, **where, kinds=TERMINAL_KINDS)[2]:
                    out.append(sub["task_id"])
        return out

    def told(self) -> list[str]:
        """The same, delivered to the chat and answered by it."""
        for tid in (out := self.fetched()):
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
            self.mark(conn, by_hand, self.home)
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

    def test_only_a_persons_chat_makes_a_goal(self) -> None:
        busy = self.task("Fix the login")
        self.run_of(busy)
        child = self.worker(busy, "kanban_create", title="x", body=GOAL, assignee="default")["task_id"]
        with kbc.connect_closing() as conn:
            other = kb.create_task(conn, title="x", body=GOAL, assignee="default", created_by="default")
            for tid in (child, other):
                kbn.add_notify_sub(conn, task_id=tid, platform="discord", chat_id="chat-1", delivery_mode="wake")
        for tid in (child, other):
            self.run_of(tid)
            self.assertIsNone(self.asked(tid, "mcp__mail__send_email"))
            with kbc.connect_closing() as conn:
                kb.complete_task(conn, tid, summary="Done.")
        self.assertEqual(set(self.told()), {child, other}, "their notices go out as Hermes sends them")
        self.assertEqual(self.look(9 * DAY), "Nothing to do: no goal is open.")

    def test_a_goal_whose_line_was_taken_out_on_the_board_is_a_task_again(self) -> None:
        tid = self.parked()
        with kbc.connect_closing() as conn, kb.write_txn(conn):
            conn.execute("UPDATE tasks SET body = ? WHERE id = ?", (GOAL.partition("\n")[2], tid))
        self.assertEqual((self.look(9 * DAY), self.status(tid)), ("Nothing to do: no goal is open.", "scheduled"))

    def test_a_goal_belongs_to_the_profile_whose_chat_made_it(self) -> None:
        home = self.home / "profiles" / "work"
        home.mkdir(parents=True)
        (home / "config.yaml").write_text("model:\n  default: m\n", encoding="utf-8")
        with kbc.connect_closing() as conn:
            tid = kb.create_task(conn, title="x", body=GOAL, assignee="default", created_by="work")
            kbn.add_notify_sub(conn, task_id=tid, platform="discord", chat_id="chat-1", delivery_mode="wake")
            self.mark(conn, tid, home)
        self.run_of(tid)  # this profile's dispatcher takes it
        with kbc.connect_closing() as conn:
            self.assertLess(kbn.list_notify_subs(conn, tid)[0]["last_event_id"], open_goals._MUTE, "that profile switched it off")
            kb.schedule_task(conn, tid, reason="later")
        self.assertEqual(self.look(9 * DAY), "Nothing to do: no goal is open.")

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

    def test_person_turn_does_not_create_loop_without_opt_in(self) -> None:
        self.person("hello")
        self.assertEqual(jobs.load_jobs(), [])
        self.assertFalse((self.home / "scripts" / open_goals._FILE).exists())

    def test_a_loop_made_earlier_stays_current_and_is_not_made_again_without_opt_in(self) -> None:
        self._opt_in_loop()
        self.person("hello")
        [job] = jobs.load_jobs()
        script = self.home / "scripts" / open_goals._FILE
        script.write_text("stale\n", encoding="utf-8")
        self._opt_in_loop("off")
        open_goals._loops.clear()  # a restart
        self.person("hello")
        self.assertIn("open_goals", script.read_text(encoding="utf-8"))
        self.assertEqual([each["id"] for each in jobs.load_jobs()], [job["id"]])
        open_goals._cron(action="remove", job_id=job["id"])
        open_goals._loops.clear()
        self.person("hello")
        self.assertEqual(jobs.load_jobs(), [])

    def test_the_first_message_makes_the_loop_once(self) -> None:
        self._opt_in_loop()
        self.person("hello")
        self.person("and again")
        open_goals._loops.clear()  # a restart
        self.person("hello")
        [job] = jobs.load_jobs()
        self.assertEqual((job["name"], job["no_agent"], job["deliver"], job["schedule_display"]), (open_goals.LOOP, True, "local", "every 30m"))
        self.assertTrue((self.home / "scripts" / job["script"]).is_file())

    def test_off_and_on_again_in_one_process_makes_it_again(self) -> None:
        self._opt_in_loop()
        self.person("hello")
        self.choose("off")
        self.look()
        self.assertEqual(jobs.load_jobs(), [])
        self.choose("free")
        self._opt_in_loop()
        self.person("hello")
        self.assertEqual([job["name"] for job in jobs.load_jobs()], [open_goals.LOOP])

    def test_a_persons_own_schedule_and_script_of_that_name_stay_theirs(self) -> None:
        self._opt_in_loop()
        own = self.home / "scripts" / "omh-goals.py"
        own.parent.mkdir()
        own.write_text("print('mine')\n", encoding="utf-8")
        theirs = open_goals._cron(action="create", schedule="every 1h", name="omh-goals", script=own.name, no_agent=True, deliver="local")["job_id"]
        self.person("hello")
        self.assertEqual(own.read_text(encoding="utf-8"), "print('mine')\n")
        [loop] = [job for job in jobs.load_jobs() if job["id"] != theirs]
        self.assertIn("open_goals", (self.home / "scripts" / loop["script"]).read_text(encoding="utf-8"))
        with self.chat():
            self.assertIsNone(self.before("cronjob_manage", {"action": "remove", "job_id": theirs}))
            self.assertIn("kanban_block", self.before("cronjob_manage", {"action": "remove", "job_id": loop["id"]})["message"])
        self.choose("off")
        self.look()
        self.assertEqual(([job["id"] for job in jobs.load_jobs()], own.exists()), ([theirs], True))

    def test_a_card_that_cannot_start_says_what_holds_it(self) -> None:
        with kbc.connect_closing() as conn:
            before = kb.create_task(conn, title="first", assignee="default")
        tid = self.parked()
        with kbc.connect_closing() as conn:
            kb.link_tasks(conn, before, tid)
        self.assertIn("busy: it waits for another card. Last: Closed 2 of 12", self.look(DAY))
        self.assertIn("busy: it waits for another card", self.look(HOUR))
        reviewed = self.goal("B")
        self.run_of(reviewed)
        with kbc.connect_closing() as conn:
            self.assertTrue(kb.request_review(conn, reviewed, summary="ready to look at"))
        self.assertIn(f"B ({reviewed}): busy: it is with a reviewer", self.look())
        self.assertEqual(self.told(), [])

    def cannot_start(self, tid: str) -> None:
        with kbc.connect_closing() as conn:
            self.assertIsNotNone(kb.claim_task(conn, tid))
            kb._record_task_failure(conn, tid, "permission denied", outcome="spawn_failed", release_claim=True, end_run=True, infrastructure=True)

    def test_a_worker_hermes_cannot_start_is_named_and_then_told(self) -> None:
        tid = self.goal()
        ecosystem_hooks.kanban_task_claimed(task_id=tid, board="default", assignee="default", run_id=1)
        self.cannot_start(tid)
        self.assertIn("failed: Hermes cannot start a worker for this: permission denied", self.look())
        self.assertEqual(self.told(), [])
        self.cannot_start(tid)
        self.assertIn("paused: it waits for the person; on its way", self.look(HOUR / 2))
        self.assertEqual(self.told(), [tid])
        self.assertIn("permission denied", self.person("try again", platform="discord"))
        with kbc.connect_closing() as conn:
            kb.unblock_task(conn, tid)
        self.assertIn("busy: it waits for a free worker", self.look(HOUR), "it gets its new try")

    def test_the_loops_script_runs_by_itself_and_ends_with_omh(self) -> None:
        self._opt_in_loop()
        self.person("hello")
        script = self.home / "scripts" / open_goals._FILE

        def run() -> str:
            done = subprocess.run([sys.executable, "-B", str(script)], capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout.strip()

        self.assertEqual(run(), "Nothing to do: no goal is open.")
        text = script.read_text(encoding="utf-8")
        script.write_text(text.replace("_omh_goals_bundle", "_omh_outcome_bundle"), encoding="utf-8")
        self.assertEqual(run(), "Nothing to do: no goal is open.", "one written before an update, until the next message")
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
        self._opt_in_loop()
        tid = self.parked()
        self.person("hello")
        self.choose("off")
        self.assertIn("removed itself", self.look(2 * DAY))
        self.assertEqual((jobs.load_jobs(), list((self.home / "scripts").iterdir()), self.status(tid)), ([], [], "scheduled"))

    def test_a_look_that_died_and_a_time_without_looks_are_named(self) -> None:
        self._opt_in_loop()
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

    def test_without_a_loop_a_goal_or_outcome_is_refused_before_work_begins(self) -> None:
        self.person("keep the README current")
        self.assertEqual(jobs.load_jobs(), [])
        with self.chat(), mock.patch.object(main_session, "_baseline") as measure:
            for body in (GOAL, "Metric: `python3 count.py`\n" + chats.CARD):
                verdict = self.before("kanban_create", {"title": "README", "body": body, "assignee": "default"})
                self.assertEqual(verdict["action"], "block")
                self.assertIn("open_goals_cron: on", verdict["message"])
            measure.assert_not_called()
            self.assertIsNone(self.before("kanban_create", {"title": "README", "body": chats.CARD, "assignee": "default"}))

    def test_without_a_loop_converting_a_card_does_not_mutate_it(self) -> None:
        with kbc.connect_closing() as conn:
            tid = kb.create_task(conn, title="Login", body=chats.CARD, assignee="default")
        self.person("and keep it so")
        with self.chat():
            denied = self.before("kanban_comment", {"task_id": tid, "body": f"Title: New wish\n{GOAL}"})
            self.assertIn("open_goals_cron: on", denied["message"])
        with kbc.connect_closing() as conn:
            card = kb.get_task(conn, tid)
            self.assertEqual((card.title, card.body), ("Login", chats.CARD))

    def test_an_existing_loop_still_works_but_a_paused_or_removed_job_does_not(self) -> None:
        from omh.maintenance.cron_audit import cron_audit_payload

        self._opt_in_loop()
        self.person("hello")
        [job] = jobs.load_jobs()
        self.assertEqual(cron_audit_payload(self.home / "omh", self.home)["unallowlisted_unbounded"], 0)
        self._opt_in_loop("off")
        self.person("continue checking the docs")
        args = {"title": "README", "body": GOAL, "assignee": "default"}
        with self.chat():
            self.assertEqual(self.before("kanban_create", args)["action"], "modify")
            self.assertTrue(open_goals._cron(action="pause", job_id=job["id"])["success"])
            self.assertEqual(self.before("kanban_create", args)["action"], "block")
            self.assertTrue(open_goals._cron(action="remove", job_id=job["id"])["success"])
            self.assertTrue((self.home / "scripts" / open_goals._FILE).is_file())
            self.assertEqual(self.before("kanban_create", args)["action"], "block")

    def test_a_goal_is_filed_though_its_check_holds_today(self) -> None:
        (self.home / "README.md").write_text("hello", encoding="utf-8")
        body = GOAL.replace("python3 -m unittest test_auth", "test -s README.md")
        self._opt_in_loop()
        self.person("keep the README")
        with self.chat():
            args = {"title": "README", "body": body, "assignee": "default", "workspace_kind": "dir", "workspace_path": str(self.home)}
            filed = self.before("kanban_create", args)
            self.assertEqual(filed, {"action": "modify", "args": {"max_runtime_seconds": HOUR}})
            result = kanban_tools.registry.dispatch("kanban_create", {**args, **filed["args"]})
            main_session.after_tool({"tool_name": "kanban_create", "turn_id": f"turn-{self.turns}", "result": result}, args)
            self.assertIn("passes today", self.before("kanban_create", {**args, "body": body.partition("\n")[2]})["message"])
        self.assertIn(f"README ({json.loads(result)['task_id']}): busy: it waits for a free worker", self.look())

    def test_a_task_becomes_a_goal_when_the_person_wants_it_kept_so(self) -> None:
        (self.home / "profiles" / "work").mkdir(parents=True)
        (self.home / "profiles" / "work" / "config.yaml").write_text("{}\n", encoding="utf-8")
        self.assertTrue(profiles.profile_exists("work"))
        with kbc.connect_closing() as conn:
            mine, by_hand, theirs = (kb.create_task(conn, title="Fix the login", body=chats.CARD, assignee="default", created_by=who)
                                     for who in (profiles.current_profile_name(), None, "work"))
        self.assertEqual(self.look(), "Nothing to do: no goal is open.")
        self._opt_in_loop()
        self.person("and keep it so")
        with self.chat():
            said = self.before("kanban_comment", {"task_id": theirs, "body": f"Title: Login\n{GOAL}"})
            self.assertIn("another profile", said.get("message", ""))
            with kbc.connect_closing() as conn:
                self.assertEqual(kb.get_task(conn, theirs).body, chats.CARD)
            self.assertEqual(self.look(), "Nothing to do: no goal is open.")
            for tid in (mine, by_hand):
                self.assertEqual(self.before("kanban_comment", {"task_id": tid, "body": f"Title: Login\n{GOAL}"})["action"], "modify")
            with kbc.connect_closing() as conn, kb.write_txn(conn):
                conn.execute("UPDATE tasks SET created_by = 'work' WHERE id = ?", (mine,))
            changed = self.before("kanban_comment", {"task_id": mine, "body": f"Title: Login\n{GOAL}"})
            self.assertEqual(changed["action"], "modify", "what is a goal already can still be changed")
        said = self.look()
        self.assertTrue(f"({mine}): busy" in said and f"({by_hand}): busy" in said and theirs not in said, said)

    def test_a_changed_wish_changes_the_goal_and_leaves_it_open(self) -> None:
        tid = self.parked()
        self._opt_in_loop()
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
        self.assertNotIn("still runs", self.stopped(tid))
        self.assertIn("refused", self.worker(tid, "kanban_schedule", reason="did a"))
        self.stays_stopped(tid)

    def test_a_worker_hermes_could_not_end_is_named_and_does_nothing_more(self) -> None:
        tid = self.goal()
        self.run_of(tid)
        lives = {"prev_pid": 4711, "host_local": True, "termination_attempted": False, "signal_refused": True, "terminated": False, "sigkill": False}
        with mock.patch.object(kb, "_terminate_reclaimed_worker", return_value=lives):
            said = self.stopped(tid)
        self.assertRegex(said, "stopped for good.*still runs")
        for tool in ("terminal", "write_file", "kanban_block"):
            self.assertIn("The person stopped this goal", self.worker(tid, tool, command="ls")["refused"])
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
        with kbc.connect_closing() as conn:
            self.assertEqual(self.stopped(kb.create_task(conn, title="x", body=GOAL, assignee="default")), "", "nor one only its text calls so")

    def test_the_loop_itself_is_not_the_way(self) -> None:
        self._opt_in_loop()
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


class QuestionTests(GoalCase):
    """A goal that cannot go on without the person asks at once; what only looks like a question is news."""

    def asks(self, tid: str, reason: str = "Which login page?", kind: str = "needs_input", **more) -> dict:
        return self.worker(tid, "kanban_block", reason=reason, kind=kind, **more)

    def asked_one(self, hooked: bool = True, **goal) -> str:
        tid = self.goal(**goal)
        self.run_of(tid)
        self.assertTrue((said := self.asks(tid, hooked=hooked)).get("ok"), said)
        return tid

    def answers(self, tid: str, words: str) -> None:
        self.person(words, platform="discord")
        with self.chat("discord"):
            self.assertEqual(self.before("kanban_unblock", {"task_id": tid})["action"], "modify")
        with kbc.connect_closing() as conn:
            self.assertTrue(kb.unblock_task(conn, tid))

    def test_it_goes_out_at_once_whatever_was_said_before_and_once(self) -> None:
        self.reached("Site")
        self.look()
        self.told()  # and no answer: seven days without news
        tid = self.asked_one()
        self.assertEqual(self.told(), [tid])
        for _ in range(10):
            self.assertRegex(self.look(DAY), r"paused: it waits for the person(\n|$)")
            self.assertEqual(self.told(), [])

    def test_one_whose_worker_died_goes_out_at_the_next_look(self) -> None:
        tid = self.asked_one(hooked=False)
        self.assertEqual(self.told(), [])
        self.assertIn("paused: it waits for the person; on its way to the person", self.look(HOUR / 2))
        self.assertEqual((self.told(), self.look(DAY).count("way"), self.told()), ([tid], 0, []))

    def test_it_neither_uses_nor_starts_the_limit(self) -> None:
        self.asked_one()
        self.told()
        site = self.reached("Site")
        self.look()
        self.assertEqual(self.told(), [site], "a question a moment ago holds no news back")
        shop = self.reached("Shop")
        self.look(3 * DAY)
        self.asked_one()
        self.assertEqual(len(self.told()), 1)
        self.look(4 * DAY - HOUR)
        self.assertEqual(self.told(), [])
        self.look(HOUR)
        self.assertEqual(self.told(), [shop], "seven days after the news, not after the question")

    def test_the_next_one_needs_an_answer_to_this_one(self) -> None:
        tid = self.asked_one()
        self.assertEqual(self.told(), [tid])
        other = self.task("Fix the login")
        self.run_of(other)
        self.assertIn("error", self.worker(other, "kanban_unblock", task_id=tid))
        with kbc.connect_closing() as conn:
            kb.recompute_ready(conn)
            self.assertIsNone(kb.claim_task(conn, tid))
        self.answers(tid, "the new one")
        self.run_of(tid)
        self.assertEqual(self.told(), [], "the open subscription is mute again once a run starts")
        self.asks(tid, "And which button?")
        self.assertEqual((self.told(), self.status(tid)), ([tid], "triage"), "Hermes files a second question so")
        self.assertIn("And which button?", self.person("which one was it?", platform="discord"))
        self.person("the blue one", platform="discord")
        with self.chat("discord"):
            self.assertIn("runs again", self.before("kanban_unblock", {"task_id": tid})["message"])
        self.assertIn("busy: it waits for a free worker", self.look())

    def test_one_that_waits_for_the_gateway_is_not_sent_again_and_takes_no_news(self) -> None:
        tid = self.asked_one()
        self.assertIn("on its way", self.look(HOUR))
        self.assertEqual(main_session._told()[open_goals._SAID], 0)
        self.assertEqual((self.told(), self.told()), ([tid], []))

    def test_the_loop_recovers_a_claim_without_another_person_turn(self) -> None:
        self._opt_in_loop()
        self.person("hello")  # installs the real no-model script
        self.clock.now = datetime.now().timestamp() - HOUR
        tid = self.asked_one(platform="local", thread="one", mode="notify+wake")
        self.assertEqual(self.fetched(), [tid])  # Hermes exited after collecting, before delivery
        self.notice(tid, platform="local", thread="one")  # a local ping does not reach the person
        self.look()
        self.assertEqual(self.fetched(), [], "give the running delivery time")
        script = self.home / "scripts" / open_goals._FILE
        done = subprocess.run([sys.executable, "-B", str(script)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("on its way", done.stdout)
        self.assertEqual(self.collect(thread="one"), [tid])
        self.assertIn("Which login page?", self.wake(tid, thread="one")["message"])
        self.assertEqual(self.status(tid), "blocked")
        self.look(DAY)
        self.assertEqual(self.fetched(), [])

    def test_the_loop_retries_a_lost_question_once_even_if_nobody_records_a_delivery(self) -> None:
        tid = self.asked_one()
        self.clock.now += DAY  # the gateway was down before it could claim
        self.assertEqual(self.fetched(), [tid])
        self.look()
        self.look(open_goals._EVERY - 1)
        self.assertEqual(self.fetched(), [])
        self.look(1)
        self.assertEqual(self.fetched(), [tid])
        for _ in range(3):
            self.look(DAY)
            self.assertEqual(self.fetched(), [])
        self.assertEqual(self.status(tid), "blocked")

    def test_a_second_question_in_triage_has_its_own_retry(self) -> None:
        tid = self.asked_one()
        self.assertEqual(self.told(), [tid])
        self.answers(tid, "the new one")
        self.run_of(tid)
        self.asks(tid, "And which button?")
        self.assertEqual(self.status(tid), "triage")
        self.assertEqual(self.fetched(), [tid])
        self.look()
        self.look(HOUR)
        self.assertEqual(self.fetched(), [tid])
        self.assertIn("And which button?", self.wake(tid, platform="discord")["message"])

    def test_a_claim_is_left_alone_for_a_plain_notice_another_profile_or_an_answer(self) -> None:
        for reason in ("ping", "notify", "machine", "other profile", "stopped", "in flight", "told"):
            with self.subTest(reason=reason):
                tid = self.asked_one(mode="notify" if reason == "notify" else "wake", platform="api_server" if reason == "machine" else "discord",
                                     profile="other" if reason == "other profile" else "")
                self.assertEqual(self.fetched(), [tid])
                self.look()
                if reason == "ping":
                    self.notice(tid)
                if reason in ("stopped", "in flight", "told"):
                    with kbc.connect_closing() as conn:
                        event = kbn.list_notify_subs(conn, tid)[0]["last_event_id"]
                    mark = {"stopped": -event, "in flight": event - main_session._BEGUN, "told": event}[reason]
                    main_session._mark({f"discord|chat-1||default|{tid}": mark})
                self.look(HOUR)
                self.assertEqual(self.fetched(), [])

    def test_a_newer_claim_wins_the_recovery_race(self) -> None:
        tid = self.asked_one()
        self.assertEqual(self.fetched(), [tid])
        self.look()
        rewind = kbn.rewind_notify_cursor

        def advance(conn, *, claimed_cursor, old_cursor, **where):
            kbn.advance_notify_cursor(conn, **where, new_cursor=claimed_cursor + 1)
            return rewind(conn, **where, claimed_cursor=claimed_cursor, old_cursor=old_cursor)

        with mock.patch.object(kbn, "rewind_notify_cursor", side_effect=advance) as called:
            self.assertNotIn("on its way", self.look(HOUR))
            called.assert_called_once()
        self.look(DAY)
        self.assertEqual(self.fetched(), [])

    def test_the_board_alone_says_what_was_told(self) -> None:
        for mode in ("wake", "notify"):
            tid = self.asked_one(mode=mode)
            self.assertEqual(self.fetched(), [tid])
            for damage in (None, "{", "[]"):
                main_session.told_path().unlink(missing_ok=True) if damage is None else main_session.told_path().write_text(damage, encoding="utf-8")
                self.assertNotIn("on its way", self.look(30 * DAY))
                self.assertEqual(self.fetched(), [])

    def project(self, body: str) -> str:
        """A goal in a repository whose check fails until app.py says 2, with its worker at work."""
        self.repo = Path(tempfile.mkdtemp(dir=self.home)) / "repo"
        _init_repo(self.repo)
        tid = self.goal(body=body.replace("python3 -m unittest test_auth", "grep -q 2 app.py"), folder=self.repo)
        self.run_of(tid)
        return tid

    def test_a_message_of_the_person_does_not_unmute_a_goal_at_work(self) -> None:
        tid = self.reached("Site")
        self.look()
        self.assertEqual(self.fetched(), [tid])
        self.assertIn("A worker finished", self.wake(tid, platform="discord")["context"])
        main_session._turns.clear()  # Hermes died before the message was out
        with kbc.connect_closing() as conn:
            chat_card._reopen(conn, tid)
        self.run_of(tid)
        self.person("hello?", platform="discord")
        with kbc.connect_closing() as conn:
            self.assertEqual(kbn.list_notify_subs(conn, tid)[0]["last_event_id"], open_goals._MUTE)

    def test_a_real_question_is_never_refused_for_good(self) -> None:
        for body, file in ((BY_FRIDAY, "hours.csv"), (BY_FRIDAY, "app.py"), (GOAL, "app.py")):
            with self.subTest(file=file, body=body[:30]):
                tid = self.project(body.replace("python3 -m unittest test_auth", f"test -s {file}"))
                if file == "app.py":
                    where = {"omh_home": self.home / "omh", "hermes_home": self.home, "board": "default", "task_id": tid}
                    self.assertTrue(kanban_lifecycle.verify_kanban_task(**where)["ok"], "the check is on record as passed")
                else:
                    (self.repo / file).write_text("Monday,9-18\n", encoding="utf-8")  # enough for the check, not for the goal
                self.assertIn("call kanban_block again", self.asks(tid, "What about Saturday?")["refused"])
                self.assertNotIn(tid, self.told())
                self.assertTrue((said := self.asks(tid, "What about Saturday?")).get("ok"), said)
                self.assertIn(tid, self.told())

    def test_a_passing_check_sends_the_worker_back_once_and_a_real_question_still_goes_out(self) -> None:
        for body, way in ((BY_FRIDAY, "kanban_complete"), (GOAL, "kanban_schedule")):
            with self.subTest(way=way):
                tid = self.project(body)
                _commit_file(self.repo, "app.py", "VALUE = 2\n", "two")
                self.assertIn(way, self.asks(tid, "All right so?")["refused"])
                self.assertTrue(self.asks(tid, "Which domain?").get("ok"))
                self.assertEqual(self.told(), [tid])

    def test_a_question_before_the_goal_is_reached_is_not_held_up(self) -> None:
        self.assertTrue(self.asks(self.project(BY_FRIDAY)).get("ok"))

    def test_what_passes_by_itself_is_no_question(self) -> None:
        tid = self.goal()
        self.run_of(tid)
        for kind in ("transient", "dependency"):
            self.assertIn("kanban_schedule", self.asks(tid, "GitHub is down", kind)["refused"])
        self.assertTrue(self.asks(tid, "I have no access to GitHub", "capability").get("ok"))


class MessageTests(GoalCase):
    def test_omhs_line_names_no_commit_that_does_not_hold_the_file(self) -> None:
        folder = Path(tempfile.mkdtemp(dir=self.home)) / "repo"
        _init_repo(folder)
        (folder / "june.csv").write_text("1\n", encoding="utf-8")
        tid = self.goal("June", BY_FRIDAY.replace("python3 -m unittest test_auth", "test -s june.csv"), folder=folder)
        self.run_of(tid)
        kanban_lifecycle.verify_kanban_task(omh_home=self.home / "omh", hermes_home=self.home, board="default", task_id=tid)
        with kbc.connect_closing() as conn:
            kb.complete_task(conn, tid, summary="It is in.")
        self.look()
        self.assertEqual(self.fetched(), [tid])
        self.assertIn("✓ OMH: `test -s june.csv` (in the folder as it is, in no commit)", self.wake(tid, platform="discord")["context"])

    def test_news_of_a_goal_waits_for_the_loop_and_is_told_once(self) -> None:
        tid = self.reached("Site")
        self.assertEqual(self.told(), [], "the card's own notice is mute")
        self.assertIn("reached; on its way to the person", self.look())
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
                self.assertEqual(self.look(2 * HOUR).count("on its way"), 1, "one message, not one for each")
                self.assertEqual(self.told(), [second])
                self.look(30 * DAY)
                self.assertEqual(self.told(), [third])

    def test_a_lost_record_repeats_nothing_and_counts_from_now(self) -> None:
        site, shop = self.reached("Site"), self.reached("Shop")
        self.look()
        self.assertEqual(self.told(), [site])
        main_session.told_path().unlink()
        self.assertIn("not told yet", self.look(8 * DAY))
        self.person("hello")
        self.assertIn("not told yet", self.look(DAY - HOUR))
        self.assertIn("on its way", self.look(2 * HOUR))
        self.assertIn("on its way", self.look(HOUR), "until Hermes has collected it")
        self.assertEqual(self.told(), [shop])
        for start in range(0, 1200, 300):
            main_session._mark({f"local|c||default|t_{number}": number for number in range(start, start + 300)})
        self.assertEqual((self.look(30 * DAY), self.told()), ("Nothing to do: no goal is open.", []))
        self.reached("Blog")
        self.assertIn("not told yet", self.look(), "the limit's own times were among the oldest: it counts from now")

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


class OldWatchTests(GoalCase):
    """`/persistent outcome` was a schedule of its own for each number, and an update leaves those schedules in a home."""

    KEY = "0123456789abcdef"
    SCRIPT = """import importlib, importlib.util, json, sys
bundle = {bundle!r}
spec = importlib.util.spec_from_file_location("_omh_outcome_bundle", bundle + "/__init__.py",
                                              submodule_search_locations=[bundle])
package = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = package
spec.loader.exec_module(package)
raise ImportError("the module it asks for next is gone")
"""

    def setUp(self) -> None:
        super().setUp()
        self.script = self.home / "scripts" / f"omh-outcome-{self.KEY}.py"
        self.record = self.home / "runtime" / "persistent" / "outcomes" / f"{self.KEY}.json"
        self.record.parent.mkdir(parents=True)

    def watched(self, record: object = None) -> str:
        """What that command left behind, with an attempt at work: its card."""
        self.record.write_text(json.dumps(record or {"state": "active", "objective": "keep the counter at least 10"}), encoding="utf-8")
        self.script.parent.mkdir(exist_ok=True)
        self.script.write_text(self.SCRIPT.format(bundle=str(Path(open_goals.__file__).resolve().parent)), encoding="utf-8")
        self.assertTrue(open_goals._cron(action="create", schedule="every 1m", name=self.script.stem, script=self.script.name,
                                        no_agent=True, deliver="discord:chat-1")["success"])
        with kbc.connect_closing() as conn:
            tid = kb.create_task(conn, title="OMH Outcome attempt 1", body="raise it", assignee="default",
                                 created_by="omh-outcome", idempotency_key=f"{self.script.stem}-1-{'ab' * 8}")
            kb.claim_task(conn, tid)
        return tid

    def tick(self) -> str:
        """What Hermes sends to the chat after one run of the schedule."""
        with mock.patch.object(scheduler, "_deliver_result", return_value=None) as sent:
            scheduler.run_one_job(jobs.load_jobs()[-1])
        return "\n".join(call.args[1] for call in sent.call_args_list)

    def left(self) -> list[str]:
        return [job["name"] for job in jobs.load_jobs()]

    def test_its_next_tick_ends_it_and_says_so(self) -> None:
        for choice, words in (("off", "omh handover on"), ("free", "say it in the chat")):
            with self.subTest(choice=choice):
                self.choose(choice)
                tid = self.watched()
                self.assertRegex(self.tick(), f'^OMH no longer watches "keep the counter at least 10".*{words}')
                self.assertEqual(self.status(tid), "archived")
                self.assertEqual((self.tick(), self.left()), ("", []), "and the tick after that takes the schedule away")
                shutil.rmtree(self.record.parent)
                self.record.parent.mkdir()

    def test_it_ends_its_attempt_on_another_board_too(self) -> None:
        tid = self.watched()
        kanban_db_boards.create_board("later")
        kb.set_current_board("later")
        self.addCleanup(kb.set_current_board, "default")
        self.assertIn("no longer watches", self.tick())
        with kbc.connect_closing(board="default") as conn:
            self.assertEqual(kb.get_task(conn, tid).status, "archived")

    def test_it_ends_no_card_that_somebody_else_made(self) -> None:
        with kbc.connect_closing() as conn:
            tid = kb.create_task(conn, title="mine", body="x", assignee="default", idempotency_key=f"{self.script.stem}-2")
        self.watched()
        self.assertIn("no longer watches", self.tick())
        self.assertEqual(self.status(tid), "ready")

    def test_one_that_had_ended_goes_without_a_word(self) -> None:
        for state in ("met", "budget_out", "stopped"):
            with self.subTest(state=state):
                self.watched({"state": state, "objective": "x"})
                self.assertEqual((self.tick(), self.left()), ("", []))
        marker = self.record.with_name(f".{self.KEY}.stopped")
        marker.write_text("stopped\n", encoding="utf-8")
        self.watched()
        self.assertEqual((self.tick(), self.left()), ("", []), "stopped, though its record says active")

    def test_a_damaged_or_missing_record_is_no_error(self) -> None:
        self.choose("off")
        for record in ([1], {"state": 5}, "x", "deep", None):
            with self.subTest(record=record):
                self.watched(record)
                if record == "deep":
                    self.record.write_text("[" * 100_000, encoding="utf-8")
                if record is None:
                    shutil.rmtree(self.record.parent)
                self.assertRegex(self.tick(), "^OMH no longer watches")
                self.assertEqual((self.tick(), self.left()), ("", []))
                shutil.rmtree(self.record.parent)
                self.record.parent.mkdir()

    def test_its_last_word_waits_for_its_turn(self) -> None:
        main_session._mark({open_goals._SAID: 2 ** 40})
        tid = self.watched()
        self.assertEqual(self.tick(), "")
        self.assertEqual((self.left(), self.status(tid)), ([self.script.stem], "archived"), "nothing works on, and it is told later")
        self.choose("off")
        self.assertIn("no longer watches", self.tick())


if __name__ == "__main__":
    unittest.main()
