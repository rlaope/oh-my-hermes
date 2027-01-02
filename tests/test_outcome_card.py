"""An Outcome (`main_session: free`): proposed with a measured number, worked on after a yes, ended by OMH, never started again.

The board cases drive Hermes' own board, usage records and tool functions; they skip where Hermes is not installed.
"""

from __future__ import annotations

import contextlib
from datetime import datetime
import itertools
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from omh.plugin_bundle.omh import main_session, open_goals, outcome_card
from omh.plugin_bundle.omh.hooks import ecosystem_hooks, tool_hooks
from test_kanban_lifecycle_e2e import _commit_file, _git, _init_repo
from test_open_goals import DAY, HOUR, GoalCase
import test_main_session as chats

import _run_temp  # noqa: F401  (private temp directory for this run)

try:
    from hermes_cli import kanban_db as kb, kanban_db_connect as kbc, kanban_db_dispatch
    from hermes_state import SessionDB
    from persistence.conversation.usage import BillingRoute, TokenCounts, UsageDelta
    from persistence_assembly import open_persistence, profile_scope
    from tools import kanban_tools
except ImportError:
    kb = None

LINES = "Metric: `python3 count.py`\nTarget: at most 2\nBudget: 1000 tokens\n"
CARD = LINES + chats.CARD.replace("python3 -m unittest test_auth", "python3 -m unittest test_app")
STORY = "`python3 count.py` {} (≤ 2) · {} / 1,000 tokens"
KEEP = CARD.replace("at most 2", "keep at most 5")
KEPT = "`python3 count.py` {} (keep ≤ 5) · {} / 1,000 tokens"


class ReadingTests(unittest.TestCase):
    def test_the_three_lines(self) -> None:
        for body, most, target, budget in (
                (CARD, True, 2, 1000), ("**Metric:** `python3 a.py`\n**Target:** at least 1,200.5\n**Budget:** 1.5 million tokens", False, 1200.5, 1_500_000),
                ("Metric: `grep -c TODO a.py`\nTarget: ≤ 0\nBudget: 300k tokens", True, 0, 300_000)):
            said = outcome_card.terms(body)
            self.assertEqual((said.most, said.target, said.budget), (most, target, budget))
        for target, keep in (("at most 2", False), ("**Keep** at least 2", True), ("keep ≥ 2", True)):
            self.assertEqual(outcome_card.terms(CARD.replace("at most 2", target)).keep, keep, target)
        for change, words in ((("`python3 count.py`", "`python3 -c 1`"), "inline_code"), (("`python3 count.py`", "the load time"), "cannot run the metric"),
                              (("`python3 count.py`", "`rm -r x`"), "forbidden_program"), (("at most 2", "fast"), "Target: at most N"),
                              (("1000 tokens", "$5"), "Budget: N tokens"), (("1000 tokens", "0 tokens"), "Budget: N tokens"),
                              (("1000 tokens", "-100 tokens"), "Budget: N tokens"), (("1000 tokens", "1,2 tokens"), "Budget: N tokens"),
                              (("1000 tokens", "9" * 350 + " tokens"), "Budget: N tokens"), (("1000 tokens", "1e6 tokens"), "Budget: N tokens"),
                              (("at most 2", "at most 1,2"), "Target: at most N"), (("at most 2", "at most 1e3"), "Target: at most N"), (("at most 2", "at most 2 ms"), "without a unit"),
                              (("at most 2", "at most 2%"), "without a unit"), (("at most 2", "at most 2, and keep the notes"), "without a unit"),
                              (("`python3 count.py`", "`wc -l a.txt`"), "cannot run the metric"), (("at most 2", "at most " + "9" * 350), "Target: at most N")):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, words):
                outcome_card.terms(CARD.replace(*change))
        for body in (chats.CARD, None, f"```\n{CARD}\n```", "Goal: a metric: page views"):
            self.assertNotIn("metric", outcome_card.lines(body))

    def test_one_number_on_the_last_line(self) -> None:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [path.unlink() for path in folder.iterdir()] and folder.rmdir())
        (folder / "a.txt").write_text("x\ny\n", encoding="utf-8")
        (folder / "say.py").write_text("import sys; print(open('out').read(), end=''); sys.exit(int(open('code').read()))", encoding="utf-8")
        asked = outcome_card.terms(LINES.replace("count.py", "say.py"), str(folder))
        for out, code, value in (("ran 3 of 4 ms\n 1,480 \n\n", 0, 1480), ("-0.5", 0, -0.5), ("12", 1, None), ("", 0, None),
                                 *((said, 0, None) for said in ("950ms", "80 MB/s", "74%", "12 open", "up in 950", "12 src/a.py", "3 4", "12.")),
                                 ("5 passed in 0.12s", 0, None), ("TOTAL 120 30 75%", 0, None), ("v2", 0, None), ("nan", 0, None),
                                 ("1,2", 0, None), ("9" * 350, 0, None), ("12,345,678.5", 0, 12345678.5)):
            (folder / "out").write_text(out, encoding="utf-8")
            (folder / "code").write_text(str(code), encoding="utf-8")
            with self.subTest(out=out, code=code):
                if value is None:
                    self.assertRaises(ValueError, outcome_card.measure, asked)
                else:
                    self.assertEqual(outcome_card.measure(asked), value)
        for command, value in (("grep -c x a.txt", 1), ("grep -c z a.txt", 0)):  # grep ends with 1 when it counts none
            self.assertEqual(outcome_card.measure(outcome_card.terms(LINES.replace("python3 count.py", command), str(folder))), value)
        self.assertRaisesRegex(ValueError, "workspace_path", outcome_card.measure, outcome_card.terms(LINES))

    def test_which_run_gets_credit(self) -> None:
        for what, credit, *seen in (  # keep at most 1,800; each is (run, number, Done when fails, how much the readings differ)
                ("one less", 1, (0, 1810, False, 0), (1, 1809, None, 0)), ("one more", 0, (0, 1810, False, 0), (1, 1811, None, 0)),
                ("within what it swings now", 0, (0, 2200, False, 0), (1, 2000, None, 300)),
                ("within what it swung before", 0, (0, 2200, False, 300), (1, 2000, None, 0)),
                ("by as much as it swings", 0, (0, 2200, False, 100), (1, 2100, None, 100)),
                ("by more than it swings", 1, (0, 2200, False, 100), (1, 2099, None, 100)),
                ("in range by what it swings", 1, (0, 1850, False, 300), (1, 1750, False, 300)),
                ("in range again after a run that did not help", 3,
                 (0, 1700, False, 200), (0, 2500, False, 200), (1, 1900, None, 200), (2, 1900, None, 200), (3, 1750, False, 200)),
                ("in range again after it broke and left", 3,
                 (0, 1700, False, 200), (0, 2500, False, 200), (1, 1650, True, 200), (2, 1850, None, 200), (3, 1650, False, 200)),
                ("two steps that together are more than it swings", 2, (0, 3000, False, 200), (1, 2850, None, 200), (1, 2780, None, 90), (2, 2700, None, 200)),
                ("in range by what it swings, and Done when is broken", 0, (0, 1850, False, 300), (1, 1750, True, 300)),
                ("brought back after one odd reading", 2, (0, 2200, False, 0), (1, 2200, None, 700), (2, 1500, False, 0)),
                ("the check repaired", 2, (0, 1900, False, 0), (1, 1700, True, 0), (2, 1700, False, 0)),
                ("brought back in range", 3, (0, 1900, False, 0), (1, 1700, True, 0), (2, 1900, None, 0), (3, 1700, False, 0)),
                ("up by itself, and less than that by the run", 1, (0, 2200, False, 300), (0, 2400, False, 300), (1, 2050, None, 300)),
                ("went up by itself before", 1, (0, 2200, False, 0), (0, 2400, False, 0), (1, 2300, None, 0)),
                ("went down by itself while it swung", 0, (0, 2200, False, 0), (0, 1500, False, 700), (0, 2000, False, 0), (1, 2000, None, 0)),
                ("went down by itself before, which counts once", 1, (0, 2200, False, 0), (0, 2000, False, 0), (1, 2000, None, 0))):
            with self.subTest(what=what):
                now = outcome_card.State(outcome_card.terms(KEEP.replace("most 5", "most 1800")))
                for run in seen:
                    now.saw(*run)
                self.assertEqual(now.helped, credit)


@unittest.skipIf(kb is None, "needs Hermes")
class OutcomeCase(GoalCase):
    def setUp(self) -> None:
        super().setUp()
        self._opt_in_loop()
        self.repo = Path(tempfile.mkdtemp(dir=self.home)) / "repo"
        _init_repo(self.repo)
        _commit_file(self.repo, "count.py", "print(len(open('todo.txt').read().split()))\n", "count")
        self.left(5)
        self.sessions = SessionDB(self.home / "state.db")
        self.addCleanup(self.sessions.close)
        self.store = open_persistence(profile_scope(home=self.home))
        self.addCleanup(self.store.close)
        self.number = 0

    def left(self, count: int) -> None:
        (self.repo / "todo.txt").write_text("x " * count, encoding="utf-8")
        _git(self.repo, "add", "todo.txt")
        _git(self.repo, "commit", "--allow-empty", "-m", f"{count} left")

    def person(self, text: str, **chat: str) -> str:
        return super().person(text, **{"platform": "discord", **chat})

    def calls(self, tool: str, chat: str = "chat-1", **args) -> dict:
        """The chat's model calls a tool in that turn."""
        with self.chat("discord", chat):
            return self.before(tool, args)

    def files(self, body: str = CARD, words: str = "Get the todos below 3", meanwhile=lambda: None, **chat: str) -> tuple[str, str]:
        """The chat's model files that card: (its id, or why not; what stands below the chat's answer)."""
        self.person(words, **chat)
        turn = f"turn-{self.turns}"
        args = {"title": "Todos", "body": f"Reply: Shall I?\n{body}", "assignee": "default", "workspace_kind": "dir", "workspace_path": str(self.repo)}
        with self.chat("discord", **chat):
            said = self.before("kanban_create", args)
            if said and said["action"] == "block":
                return said["message"], ""
            result = kanban_tools.registry.dispatch("kanban_create", {**args, **said["args"]})
        meanwhile()
        with self.chat("discord", **chat):
            main_session.after_tool({"tool_name": "kanban_create", "turn_id": turn, "tool_call_id": "c1", "result": result}, args)
            shown = main_session.written({"turn_id": turn, "response_text": "Shall I?"})
            main_session.answered(turn_id=turn)
        return json.loads(result)["task_id"], shown

    def on_the_board(self, tid: str, change: str, *values: str) -> None:
        """Somebody edits the card past the chat."""
        with kbc.connect_closing() as conn, kb.write_txn(conn):
            conn.execute(f"UPDATE tasks SET {change} WHERE id = ?", (*values, tid))

    def dies(self, tid: str, last: bool = False) -> None:
        """The worker is gone without a word, and Hermes starts the next one, or gives up after the `last`."""
        with kbc.connect_closing() as conn:
            kb._record_task_failure(conn, tid, "exit 1", outcome="crashed", release_claim=True, end_run=True, **({"failure_limit": 1} if last else {}))
            self.assertEqual(kb.get_task(conn, tid).status, "blocked" if last else "ready")

    def says(self, tid: str, words: str = "yes", **chat: str) -> dict:
        """The person's next message, which the chat's model takes for a yes."""
        self.person(words, **chat)
        said = self.calls("kanban_unblock", **chat, task_id=tid)
        if said["action"] == "modify":
            with kbc.connect_closing() as conn:
                self.assertTrue(kb.unblock_task(conn, tid))
        return said

    def agreed(self, **card) -> str:
        tid, _ = self.files(**card)
        self.assertEqual(self.says(tid)["action"], "modify")
        return tid

    def uses(self, session: str, tokens: int, **more) -> None:
        """Model calls as Hermes books them, cached tokens too."""
        part = tokens // 4
        counts = TokenCounts(input_tokens=tokens - 3 * part, output_tokens=part, cache_read_tokens=part, cache_write_tokens=part)
        self.store.usage.queue_usage(session, UsageDelta(tokens=counts, route=BillingRoute(model="m"), source="kanban", api_call_count=1, **more))
        self.assertTrue(self.store.usage.flush_usage())

    def begins(self, tid: str) -> dict | None:
        """The dispatcher takes the card and its worker's first turn opens; what OMH says to that turn."""
        self.run_of(tid)
        self.number += 1
        self.sessions.create_session(f"run-{self.number}", source="kanban")
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": tid, "HERMES_KANBAN_RUN_ID": self.runs[tid]}):
            return main_session.open_turn(session_id=f"run-{self.number}", turn_id="w1", hermes_home=str(self.home), user_message="work kanban task")

    def asked(self, tid: str, tool: str, args: dict | None = None, session: str = "") -> dict | None:
        env = {"HERMES_KANBAN_TASK": tid, "HERMES_KANBAN_RUN_ID": self.runs.get(tid, "")}
        with mock.patch.dict(os.environ, env), mock.patch.object(tool_hooks, "_pre_tool_call", return_value=None):
            return tool_hooks.pre_tool_call(tool_name=tool, args=args or {}, session_id=session or f"run-{self.number}", tool_call_id="w1", turn_id="worker-1",
                                            hermes_home=str(self.home))

    def run_once(self, tid: str, left: int, tokens: int = 100) -> None:
        self.assertIn("one run of it", self.begins(tid)["context"])
        self.left(left)
        self.uses(f"run-{self.number}", tokens)
        self.assertTrue((said := self.worker(tid, "kanban_schedule", reason=f"cut to {left}")).get("ok"), said)

    def works(self, tid: str, *lefts: int) -> str:
        """One run after the other, a day apart, and what the look after the last one says."""
        for left in lefts:
            self.look(DAY)
            self.run_once(tid, left)
            said = self.look()
        return said

    @contextlib.contextmanager
    def reads(self, *numbers: float | None):
        """The metric gives these numbers, the last one from then on; None is none. What was read stands in the list."""
        read = []

        def measure(*_) -> float:
            read.append(numbers[min(len(read), len(numbers) - 1)])
            if read[-1] is None:
                raise ValueError("no such file")
            return read[-1]

        with mock.patch.object(outcome_card, "measure", measure):
            yield read

    def stops(self, tid: str) -> None:
        self.person("stop that")
        self.calls("kanban_block", task_id=tid)

    def card(self, tid: str):
        with kbc.connect_closing() as conn:
            return kb.get_task(conn, tid)

    def results(self, tid: str) -> int:
        with kbc.connect_closing() as conn:
            return conn.execute("SELECT COUNT(*) FROM task_events WHERE task_id = ? AND kind = 'completed'", (tid,)).fetchone()[0]

    def comments(self, tid: str) -> list[str]:
        return self.state(tid)[1]

    def killed_before(self, write: int) -> bool:
        """A look whose process ends before its n-th write to the board; whether it got through before that. Two readings do for a number that stands."""
        class Killed(BaseException):
            pass

        writes, real = iter(range(1, 100)), kb.write_txn

        def dying(*args, **kwargs):
            if next(writes) == write:
                raise Killed
            return real(*args, **kwargs)

        with mock.patch.object(kb, "write_txn", dying), mock.patch.object(outcome_card, "_READINGS", 2):
            try:
                self.look(2 * DAY)
            except Killed:
                return False
        return True

    def never_again(self, tid: str) -> None:
        """Whatever a person, the board or the loop does with it, no worker gets to work."""
        self.person("go on with that")
        self.assertEqual(self.calls("kanban_comment", task_id=tid, body=f"Title: Todos\n{CARD}")["action"], "block")
        self.assertEqual(self.calls("kanban_unblock", task_id=tid)["action"], "block")
        results = self.results(tid)
        for meets in (lambda: self.look(2 * DAY), lambda: self.assertEqual(self.begins(tid)["action"], "block")):
            with kbc.connect_closing() as conn:
                self.assertEqual(self.status(tid) == "blocked", kb.unblock_task(conn, tid))
                with kb.write_txn(conn):  # the dashboard takes a finished or an archived card back
                    conn.execute("UPDATE tasks SET status = 'ready' WHERE id = ?", (tid,))
            meets()
            self.assertEqual((self.status(tid), self.results(tid)), ("archived", results), "and no second result")
        for _ in range(10):
            self.look(DAY)
        with kbc.connect_closing() as conn:
            kb.recompute_ready(conn)
            self.assertIsNone(kb.claim_task(conn, tid))
        self.assertEqual(self.status(tid), "archived")


class YesTests(OutcomeCase):
    def test_it_is_proposed_with_a_measured_number_and_starts_after_the_yes(self) -> None:
        tid, shown = self.files()
        self.assertEqual(shown, f"Shall I?\n\n◎ OMH: {STORY.format('5', '0')}")
        self.assertEqual((self.status(tid), self.card(tid).body.splitlines()[0]), ("blocked", "Stays open: no end"))
        self.assertIn("paused: it waits for the person", self.look(HOUR))
        with kbc.connect_closing() as conn:
            kb.recompute_ready(conn)
            self.assertIsNone(kb.claim_task(conn, tid))
        self.assertEqual(self.told(), [], "the chat has shown it already")
        self.assertIn("Only a clear yes", self.person("what does it cost?"))
        self.assertEqual(self.says(tid)["action"], "modify")
        self.assertTrue(self.comments(tid)[0].startswith("yes"), "the person's own words stay on the card")
        self.assertIn(STORY.format("5", "0"), self.begins(tid)["context"])

    def test_a_yes_cannot_start_changed_target_or_maintenance_terms(self) -> None:
        for original, old, new in ((CARD, "at most 2", "at most 1"), (KEEP, "keep at most 5", "at most 5"),
                                   (KEEP, "1000 tokens", "9000 tokens")):
            with self.subTest(change=old):
                tid, _ = self.files(original)
                self.on_the_board(tid, "body = replace(body, ?, ?)", old, new)
                answer = self.says(tid)
                self.assertEqual(answer["action"], "block", answer)
                self.assertIn("proposal changed", answer["message"])
                self.assertEqual(self.status(tid), "blocked")
                with kbc.connect_closing() as conn:
                    self.assertFalse(outcome_card.state(conn, tid).yes)
                    self.assertIsNone(kb.claim_task(conn, tid))
                self.stops(tid)

    def test_a_second_budget_change_needs_a_fresh_question_on_the_same_card(self) -> None:
        tid = self.agreed()
        self.on_the_board(tid, "body = replace(body, '1000 tokens', '2000 tokens')")
        self.look()
        self.assertEqual(self.told(), [tid])
        self.assertIn("2,000 tokens", self.person("hm"))
        self.on_the_board(tid, "body = replace(body, '2000 tokens', '3000 tokens')")
        self.assertEqual(self.says(tid)["action"], "block")
        with kbc.connect_closing() as conn:
            self.assertFalse(outcome_card.state(conn, tid).yes)
            self.assertIsNone(kb.claim_task(conn, tid))
        self.assertEqual(self.told(), [tid])
        self.assertIn("3,000 tokens", self.person("hm"))
        self.assertEqual(self.says(tid)["action"], "modify")
        self.assertIn("3,000 tokens", self.begins(tid)["context"])

    def test_a_worker_tool_call_is_not_a_yes_to_an_outcome(self) -> None:
        tid, _ = self.files()
        for words in ("no", "not yet", "Yes, but lower the budget", f"{tid}: no"):
            with self.subTest(words=words):
                self.assertEqual(self.says(tid, words)["action"], "block")
                self.assertEqual(self.status(tid), "blocked")
        self.assertEqual(self.says(tid, f"{tid}: yes")["action"], "modify")

    def test_nobody_starts_it_past_the_chat(self) -> None:
        tid, _ = self.files()
        with kbc.connect_closing() as conn:
            self.assertTrue(kb.unblock_task(conn, tid))
        self.assertEqual(self.begins(tid)["action"], "block", "no model is called")
        self.assertEqual(self.status(tid), "scheduled")
        self.assertIn("refused", self.worker(tid, "write_file"))
        self.assertIn("on its way to the person", self.look())
        self.assertEqual(self.status(tid), "blocked")
        self.assertEqual(self.says(tid)["action"], "block", "the person has to see it first")
        self.assertEqual(self.told(), [tid])
        self.assertEqual(self.says(tid)["action"], "modify")
        self.assertIn("context", self.begins(tid))

    def test_one_that_could_not_be_proposed_does_not_run_without_its_budget(self) -> None:
        with mock.patch.object(outcome_card, "propose", side_effect=TimeoutError):
            tid, _ = self.files()
        with kbc.connect_closing() as conn:
            self.assertTrue(kb.unblock_task(conn, tid))
        self.assertEqual(self.begins(tid)["action"], "block")
        self.look()
        self.told()
        self.assertEqual(self.says(tid)["action"], "modify")
        self.assertIn(STORY.format("5", "0"), self.begins(tid)["context"])

    def test_a_no_ends_it_and_another_number_replaces_it(self) -> None:
        first, _ = self.files()
        second, shown = self.files(CARD.replace("most 2", "most 1"), "make it 1")
        self.assertEqual((self.status(first), self.status(second)), ("archived", "blocked"))
        self.assertIn("(≤ 1)", shown)
        self.person("no")
        self.assertIn("stopped for good", self.calls("kanban_block", task_id=second)["message"])
        self.assertEqual(self.status(second), "archived")

    def test_what_cannot_be_proposed_says_what_to_write(self) -> None:
        for change, words in ((("python3 count.py", "python3 none.py"), "failed"), (("python3 count.py", "python3 app.py"), "bare number"),
                              (("most 2", "most 5"), "reached already"), (("Budget: 1000 tokens\n", ""), "Budget: N tokens")):
            with self.subTest(change=change):
                self.assertIn(words, self.files(CARD.replace(*change))[0])
        with mock.patch.object(outcome_card, "baseline", side_effect=OSError):
            self.assertIn("could not measure", self.files()[0], "it is not filed as an ordinary card")
        self.assertEqual(self.look(), "Nothing to do: no goal is open.")

    def test_a_second_one_is_refused_while_one_is_open(self) -> None:
        tid = self.agreed()
        self.assertRegex(self.files()[0], f"one Outcome at a time, and \"Todos\" \\({tid}\\) is open")
        self.person("stop that")
        self.calls("kanban_block", task_id=tid)
        self.assertRegex(self.files()[0], "^t_")

    def test_two_chats_with_a_proposal_each_get_one(self) -> None:
        with mock.patch.object(outcome_card, "_cards", return_value=[]):  # both were filed in the same moment
            first, second = self.files()[0], self.files(chat="chat-2")[0]
        self.assertEqual(self.says(first)["action"], "modify")
        self.assertIn("one Outcome at a time", self.says(second, chat="chat-2")["message"])
        self.assertEqual(self.status(second), "blocked")

    def test_its_numbers_do_not_change_after_the_yes(self) -> None:
        tid = self.agreed()
        self.person("and leave the notes alone")
        with self.chat("discord"):
            for body, action in ((CARD.replace("1000", "9000"), "block"), (chats.CARD, "block"),
                                 (CARD.replace("Constraints: none", "Constraints: the notes stay"), "modify")):
                said = self.before("kanban_comment", {"task_id": tid, "body": f"Title: Todos\n{body}"})
                self.assertEqual(said["action"], action, said)
        self.on_the_board(tid, "body = replace(body, '1000 tokens', '9000 tokens')")
        self.assertEqual(self.begins(tid)["action"], "block")
        self.look()
        self.assertEqual(self.status(tid), "blocked")

    def test_a_budget_raised_during_a_run_gives_that_run_nothing(self) -> None:
        tid = self.agreed()
        self.begins(tid)
        self.on_the_board(tid, "body = replace(body, '1000 tokens', '9000 tokens')")
        self.assertIsNone(self.asked(tid, "write_file"))
        self.uses("run-1", 1000)
        self.assertIn("used up", self.asked(tid, "write_file")["message"])
        self.assertIn("paused: it waits for the person", self.look())
        self.told()
        self.assertRegex(self.person("hm"), r"was changed after your yes: budget\. .* 1,000 / 9,000 tokens")
        self.assertEqual(self.says(tid)["action"], "modify")
        self.assertIn("context", self.begins(tid))
        self.assertIsNone(self.asked(tid, "write_file"))

    def test_another_folder_needs_another_yes(self) -> None:
        tid = self.agreed()
        shutil.copytree(self.repo, other := self.repo.with_name("other"))
        self.on_the_board(tid, "workspace_path = ?", str(other))
        self.assertEqual(self.begins(tid)["action"], "block")
        self.assertIn("paused: it waits for the person", self.look())
        self.assertEqual(self.status(tid), "blocked")
        self.told()
        self.assertIn("was changed after your yes: folder. `python3 count.py`", self.person("hm"))
        self.stops(tid)
        tid = self.agreed()
        _commit_file(other, "count.py", "print(4)\n", "counts otherwise")
        self.on_the_board(tid, "workspace_path = ?, body = replace(replace(body, 'at most 2', 'at least 9'), 'count.py', './count.py')", str(other))
        self.look()
        self.told()
        self.assertIn("was changed after your yes: folder, command, target, measuring script. ", self.person("hm"))

    def test_the_question_about_another_folder_carries_the_number_there(self) -> None:
        for there, said, action, line in ((8, "5 → 8", "modify", "busy"), (1, "5 → 1", "block", "ended")):
            with self.subTest(there=there):
                tid = self.agreed()
                shutil.copytree(self.repo, other := self.repo.with_name(f"other-{there}"))
                _commit_file(other, "todo.txt", "x " * there, "others")
                self.on_the_board(tid, "workspace_path = ?", str(other))
                self.assertEqual(self.begins(tid)["action"], "block")
                self.look()
                self.told()
                self.assertIn(STORY.format(said, "0"), self.person("hm"))
                answer = self.says(tid)
                self.assertEqual(answer["action"], action, answer)
                self.assertIn(line, self.look(), "nothing starts for a number that is where it should be")
                self.person("stop that")
                self.calls("kanban_block", task_id=tid)

    def test_lines_nobody_can_read_change_nothing(self) -> None:
        for body in (chats.CARD, CARD, "Stays open: no end\n" + CARD.replace("Metric:", "Measure:"),
                     "Stays open: no end\n" + CARD.replace("Budget: 1000 tokens", "Budget: plenty")):
            with self.subTest(body=body[:30]):
                tid = self.agreed()
                self.on_the_board(tid, "body = ?", body)
                self.assertIn("one Outcome at a time", self.files()[0])
                self.begins(tid)
                self.uses(f"run-{self.number}", 1000)
                self.assertIn("used up", self.asked(tid, "write_file")["message"])
                self.assertIn(f"{STORY.format('5 → 5', '1,000')}; ended", self.look(2 * DAY))
                self.told()

    def test_two_proposals_at_once_leave_one_and_the_other_chat_hears_it(self) -> None:
        second = []
        first, _ = self.files(meanwhile=lambda: second.append(self.files(chat="chat-2")[0]))
        self.assertEqual(sorted((self.status(first), self.status(second[0]))), ["archived", "blocked"])
        for tid, chat in ((first, "chat-1"), (second[0], "chat-2")):
            said = self.says(tid, chat=chat) if self.status(tid) == "blocked" else None
            if said is None:
                self.person("yes", chat=chat)
                self.assertRegex(self.calls("kanban_unblock", chat, task_id=tid)["message"], "newer proposal .* Tell the person")
            else:
                self.assertEqual(said["action"], "modify")

    def test_two_that_propose_in_the_same_moment_take_turns(self) -> None:
        with mock.patch.object(outcome_card, "propose", return_value=(0, "")):
            tids = [self.files(chat=chat)[0] for chat in ("chat-1", "chat-2")]
        both, cards = threading.Barrier(2), outcome_card._cards

        def slowly(home: Path):
            found = cards(home)
            with contextlib.suppress(threading.BrokenBarrierError):
                both.wait(1)
            return found

        def proposes(tid: str) -> None:
            with kbc.connect_closing() as conn:
                outcome_card.propose(conn, tid, self.home)

        with mock.patch.object(outcome_card, "_cards", slowly):
            threads = [threading.Thread(target=proposes, args=(tid,)) for tid in tids]
            for step in (threading.Thread.start, threading.Thread.join):
                for thread in threads:
                    step(thread)
        self.assertEqual(sorted(map(self.status, tids)), ["archived", "blocked"])


class RunTests(OutcomeCase):
    def test_each_run_is_measured_and_the_target_ends_it(self) -> None:
        tid = self.agreed()
        self.run_once(tid, 4)
        self.assertIn(f"{STORY.format('5 → 4', '100')}; nothing to do before", self.look())
        self.assertEqual(len(self.comments(tid)), 2)
        self.look(HOUR)
        self.assertEqual(len(self.comments(tid)), 2, "one number for each run")
        self.look(DAY)
        self.run_once(tid, 6)
        self.look(DAY)
        with kbc.connect_closing() as conn:
            self.assertIn(STORY.format("5 → 4 → 6", "200"), kb.build_worker_context(conn, tid))
        self.run_once(tid, 1)
        self.assertIn("; ended; on its way to the person", self.look())
        self.assertEqual((self.status(tid), self.told()), ("done", [tid]))
        self.never_again(tid)

    def test_the_result_carries_omhs_own_line(self) -> None:
        tid = self.agreed()
        self.run_once(tid, 1)
        self.look()
        said = self.wake(tid, platform="discord")
        self.assertIn("The target is reached.", said["context"])
        shown = main_session.written({"turn_id": f"turn-{self.turns}", "response_text": "One left.\n◎ OMH: 0"})
        self.assertEqual(shown, f"One left.\n\n◎ OMH: {STORY.format('5 → 1', '100')}")

    def test_a_stopped_one_never_starts_again(self) -> None:
        for way, left in (("chat", 4), ("board", 3)):
            with self.subTest(way=way):
                tid = self.agreed()
                self.run_once(tid, left)
                if way == "chat":
                    self.person("stop that")
                    self.calls("kanban_block", task_id=tid)
                else:
                    with kbc.connect_closing() as conn:
                        self.assertTrue(kb.archive_task(conn, tid))
                self.assertEqual(self.status(tid), "archived")
                self.never_again(tid)
                for body in ("", chats.CARD, "Stays open: no end\n" + CARD.replace("Metric:", "Measure:")):
                    self.on_the_board(tid, "status = 'ready', body = ?", body)
                    self.assertEqual(self.begins(tid)["action"], "block", body[:30])
                    self.assertEqual(self.status(tid), "archived")
                    self.on_the_board(tid, "status = 'ready'")
                    self.look()
                    self.assertEqual(self.status(tid), "archived")

    def test_the_budget_ends_it(self) -> None:
        tid = self.agreed()
        self.run_once(tid, 4, 600)
        self.look()
        self.look(DAY)
        self.begins(tid)
        self.assertIsNone(self.asked(tid, "write_file"))
        self.uses("run-2", 310)
        self.assertIn("Only 90 tokens", self.asked(tid, "write_file")["message"])
        self.assertIsNone(self.asked(tid, "terminal"), "it can still commit or undo")
        self.uses("run-2", 100)
        for tool in ("terminal", "read_file", "kanban_comment", "kanban_schedule"):
            self.assertEqual(self.asked(tid, tool)["action"], "block", tool)
        self.assertEqual(self.status(tid), "scheduled")
        self.assertIn(f"{STORY.format('5 → 4 → 4', '1,010')}; ended", self.look())
        self.assertIn("budget is used up", self.wake(tid, platform="discord")["context"])
        self.never_again(tid)

    def test_only_one_that_reached_its_target_is_done_on_the_board(self) -> None:
        for body, start, left, status in ((CARD, 5, 4, "blocked"), (CARD, 5, 1, "done"), (KEEP, 8, 7, "blocked")):
            with self.subTest(body=body[-40:], left=left):
                self.clock.now += DAY
                self.left(start)
                tid = self.agreed(body=body)
                self.run_once(tid, left, 1000)
                self.assertIn("; ended; on its way to the person", self.look())
                self.assertEqual((self.status(tid), self.results(tid)), (status, int(status == "done")))
                self.assertEqual(self.fetched(), [tid])
                said = self.wake(tid, platform="discord")["context"]
                self.assertIn("The target is reached." if left == 1 else "The token budget is used up", said)
                main_session.answered(turn_id=f"turn-{self.turns}")
                self.assertNotIn(tid, self.person("yes, go on"), "it is no question")
                self.assertIn("is closed", self.calls("kanban_unblock", task_id=tid)["message"])
                for _ in range(8):
                    self.assertEqual(self.look(DAY), "Nothing to do: no goal is open.")
                self.assertEqual((self.told(), self.status(tid)), ([], status))
                other, _ = self.files(CARD.replace("most 2", "most 0"))
                self.assertRegex(other, "^t_", "it keeps no other one out")
                self.stops(other)
                self.never_again(tid)

    def test_a_worker_that_does_not_end_is_ended(self) -> None:
        for closes in ("budget", "park"):
            with self.subTest(closes=closes):
                tid = self.agreed()
                self.begins(tid)
                process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
                self.addCleanup(process.wait)
                self.addCleanup(process.kill)
                with kbc.connect_closing() as conn:
                    kanban_db_dispatch._set_worker_pid(conn, tid, process.pid)
                self.uses(f"run-{self.number}", 950)
                self.assertIn("Only 50 tokens", self.asked(tid, "write_file")["message"])
                self.assertIsNone(process.poll())
                if closes == "budget":
                    self.uses(f"run-{self.number}", 100)
                else:
                    self.worker(tid, "kanban_schedule", reason="enough")
                self.assertEqual(self.asked(tid, "terminal")["action"], "block")
                self.assertNotEqual(process.wait(timeout=10), 0)
                self.person("stop that")
                self.calls("kanban_block", task_id=tid)

    def test_a_run_over_the_budget_may_still_say_what_it_did(self) -> None:
        tid = self.agreed()
        self.begins(tid)
        self.uses("run-1", 1000)
        self.assertTrue(self.worker(tid, "kanban_schedule", reason="half way").get("ok"))
        self.look()
        self.assertIn("half way", self.wake(tid, platform="discord")["context"])

    def test_helpers_continued_sessions_and_dead_runs_count(self) -> None:
        tid = self.agreed()
        self.begins(tid)
        self.sessions.create_session("helper", source="kanban", model_config={"_delegate_from": "run-1"})
        self.uses("helper", 500)
        self.assertIsNone(self.asked(tid, "write_file", session="helper"))
        self.store.usage.record_auxiliary_usage("run-1", "compression", model="m", tokens=TokenCounts(input_tokens=300))
        self.dies(tid)
        self.look()
        self.begins(tid)
        self.uses("run-2", 200)
        self.assertIn("used up", self.asked(tid, "write_file", session="run-2")["message"])

    def test_what_was_counted_stays_counted_when_hermes_deletes_the_session(self) -> None:
        tid = self.agreed()
        self.run_once(tid, 4, 600)
        self.look()
        self.sessions.delete_session("run-1")
        self.look(DAY)
        self.begins(tid)
        self.uses("run-2", 500)
        self.assertIn("used up", self.asked(tid, "write_file")["message"])
        self.assertIn(STORY.format("5 → 4 → 4", "1,100"), self.look())

    def test_a_late_entry_of_one_run_does_not_hide_that_the_next_has_none(self) -> None:
        tid = self.agreed()
        self.run_once(tid, 4, 100)
        self.look()
        self.look(DAY)
        self.uses("run-1", 10)
        self.run_once(tid, 3, 0)
        self.assertIn("paused: it waits for the person", self.look())
        self.told()
        self.assertIn("recorded no tokens", self.person("hm"))
        self.assertEqual(self.says(tid)["action"], "modify")
        self.assertIn("context", self.begins(tid), "one yes is enough for that run")

    def test_a_run_that_died_without_a_trace_is_asked_about(self) -> None:
        tid = self.agreed()
        self.begins(tid)
        self.left(4)
        self.dies(tid)
        self.assertEqual(self.begins(tid)["action"], "block")
        self.look()
        self.told()
        self.assertIn("recorded no tokens", self.person("hm"))
        self.assertEqual(self.says(tid)["action"], "modify")
        self.run_once(tid, 3)
        self.assertIn(f"{STORY.format('5 → 4 → 3', '100')}; nothing to do before", self.look())

    def crashes(self, tid: str, left: int, tokens: int = 100, last: bool = False) -> None:
        self.begins(tid)
        self.left(left)
        self.uses(f"run-{self.number}", tokens)
        self.dies(tid, last)

    def test_a_run_that_crashed_is_measured_before_the_next_one_starts(self) -> None:
        for body, story in ((CARD, STORY), (KEEP, KEPT)):
            with self.subTest(body=body[-40:]):
                self.left(9)
                tid = self.agreed(body=body)
                self.crashes(tid, 8)
                self.assertEqual(self.begins(tid)["action"], "block")
                self.assertIn(f"{story.format('9 → 8', '100')}; woken", self.look())
                self.crashes(tid, 1)
                self.assertEqual(self.begins(tid)["action"], "block")
                said = self.look()
                self.assertIn(story.format("9 → 8 → 1", "200"), said)
                self.assertNotIn("woken", said, "the crashed one did it")
                self.stops(tid)

    def test_a_crash_costs_half_an_hour_and_no_day(self) -> None:
        self.left(9)
        tid = self.agreed()
        for left in (8, 7, 6, 5):
            self.crashes(tid, left, 10)
            self.assertEqual(self.begins(tid)["action"], "block")
            self.assertIn("woken, a worker goes on", self.look(HOUR / 2), "the first look that has measured it")

    def test_the_loop_goes_by_what_a_card_is_when_its_turn_comes(self) -> None:
        self.goal("Site")
        moved = open_goals._moved
        for meanwhile, says in ((self.begins, "busy: a worker is on it"), (self.stops, None)):
            tid = self.agreed()

            def turn(conn, card, *rest):
                if card["id"] != tid:
                    meanwhile(tid)
                return moved(conn, card, *rest)

            with mock.patch.object(open_goals, "_moved", turn):
                said = self.look()
            self.assertEqual((says or "Todos") in said, says is not None, said)
            if says:
                self.left(1)
                self.uses(f"run-{self.number}", 100)
                self.dies(tid)
                self.assertEqual(self.begins(tid)["action"], "block", "nobody has measured what it left")
                self.assertIn("5 → 1 ", self.look())
                self.stops(tid)
                self.left(5)

    def test_a_card_that_a_worker_has_just_taken_stays_with_it(self) -> None:
        tid = self.agreed()
        self.begins(tid)
        with kbc.connect_closing() as conn:
            self.assertEqual(outcome_card._put(conn, tid, "scheduled", reason="x"), 0)
        self.assertEqual(self.status(tid), "running")

    def test_the_first_refusal_says_all_that_a_number_needs(self) -> None:
        def refused(body: str) -> str:
            with self.chat("discord", "chat-1"):
                return tool_hooks.pre_tool_call(  # with every gate, which `before` leaves out
                    tool_name="kanban_create", args={"title": "t", "body": body, "assignee": "default", "workspace_path": str(self.repo)}, session_id=chats.SESSION,
                    tool_call_id="c1", turn_id=f"turn-{self.turns}", hermes_home=str(self.home), omh_home=str(self.home / "omh"))["message"]

        self.person("watch that the todos stay at two")
        no_check = re.sub(r"(?m)^Done when:.*$", "Done when: ana hears of it", CARD)
        said = refused(re.sub(r"(?m)^(?:Target|Budget):.*\n", "", no_check))
        self.assertRegex(said, "names no command.*only to be watched.*Target: at most N.*Budget: N tokens")
        ordinary = re.sub(r"(?m)^(?:Metric|Target|Budget):.*\n", "", no_check)
        self.assertNotIn("Budget", refused(ordinary))
        self.choose("off\n        card_contract: on")
        self.assertNotIn("Budget", refused(no_check), "without the free chat there is no Outcome")

    def test_a_restart_right_after_the_yes_loses_nothing(self) -> None:
        for body, left, history, line in ((KEEP, 5, KEPT.format("5", "0"), "5 now, where it should be"), (KEEP, 8, KEPT.format("8", "0"), "woken"),
                                          (CARD, 5, STORY.format("5", "0"), "woken")):
            for lost in ("add_comment", "unblock"):
                with self.subTest(left=left, body=body[-40:], lost=lost):
                    self.left(left)
                    tid, _ = self.files(body)
                    self.person("yes")
                    with mock.patch.object(kb, "add_comment", side_effect=KeyboardInterrupt) if lost == "add_comment" else mock.patch.object(
                            outcome_card, "rest", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                        self.calls("kanban_unblock", task_id=tid)
                    self.assertEqual(self.status(tid), "blocked")
                    self.assertIn(f"{history}; {line}", self.look())
                    if body == KEEP and left == 5:
                        self.assertEqual((self.told(), self.status(tid)), ([], "scheduled"))
                        self.left(8)
                        self.assertIn("woken", self.look(HOUR / 2))
                    self.assertIn("one run of it", self.begins(tid)["context"])
                    self.person("stop that")
                    self.calls("kanban_block", task_id=tid)

    def test_a_worker_hermes_gave_up_on_after_the_yes_is_not_started_again_by_that_yes(self) -> None:
        tid = self.agreed()
        with kbc.connect_closing() as conn:
            for _ in range(9):
                if kb.claim_task(conn, tid):
                    kb._record_task_failure(conn, tid, "exit 1", outcome="crashed", release_claim=True, end_run=True)
        self.assertEqual(self.status(tid), "blocked")
        self.look()
        self.assertEqual(self.status(tid), "blocked")

    def test_a_run_that_is_due_while_the_crashed_one_is_measured_waits_for_it(self) -> None:
        tid = self.agreed()
        self.crashes(tid, 4)
        measure = outcome_card.measure

        def meanwhile(*args):
            if self.number == 1:
                self.assertEqual(self.begins(tid)["action"], "block")
            return measure(*args)

        with mock.patch.object(outcome_card, "measure", meanwhile):
            self.assertIn(f"{STORY.format('5 → 4', '100')}; woken", self.look())
        self.run_once(tid, 3)
        self.assertIn(STORY.format("5 → 4 → 3", "200"), self.look())

    def test_a_restart_between_any_two_writes_of_a_look_loses_nothing(self) -> None:
        for left, tokens, status, history in ((1, 100, "done", "6 → 1"), (4, 1000, "blocked", "6 → 4"), (4, 0, "blocked", "6 → 4")):
            for write in range(1, 20):
                whole = True
                with self.subTest(left=left, tokens=tokens, write=write):
                    self.left(6)
                    tid = self.agreed()
                    self.run_once(tid, left, tokens)
                    whole = self.killed_before(write)
                    if not whole:
                        self.look(8 * DAY)  # it may have died with the one message in its hand, which counts as sent
                    self.assertEqual((self.status(tid), self.results(tid)), (status, int(status == "done")))
                    self.assertEqual(sum(history in said for said in self.comments(tid)), 1, "measured once")
                    self.assertEqual(self.told(), [tid])
                    self.person("stop that")
                    self.calls("kanban_block", task_id=tid)
                if whole:
                    self.assertGreater(write, 3)
                    break

    def test_only_the_worker_of_this_card_is_ended(self) -> None:
        other = self.reached("Site")
        tid = self.agreed()
        self.begins(tid)
        with mock.patch.dict(self.runs, {tid: self.runs[other]}), mock.patch.object(kb, "_terminate_reclaimed_worker") as ends:
            self.assertIn("is over", self.asked(tid, "terminal")["message"])
        ends.assert_not_called()

    def test_a_last_answer_after_the_measurement_cannot_keep_it_open(self) -> None:
        tid = self.agreed()
        self.run_once(tid, 4, 990)
        self.look()
        self.uses("run-1", 20)
        self.assertIn("; ended", self.look())
        self.assertEqual(self.status(tid), "blocked")

    def test_tokens_nobody_counts_are_asked_about(self) -> None:
        tid = self.agreed()
        self.run_once(tid, 4, 0)
        self.assertIn("paused: it waits for the person; on its way", self.look())
        self.assertEqual(self.told(), [tid])
        self.assertIn("recorded no tokens", self.person("hello"))

    def test_the_target_counts_with_done_when_and_a_commit(self) -> None:
        tid = self.agreed()
        self.begins(tid)
        _commit_file(self.repo, "app.py", "VALUE = 0\n", "breaks a test")
        self.left(1)
        self.uses("run-1", 100)
        self.worker(tid, "kanban_schedule", reason="cut")
        self.assertIn("nothing to do before", self.look())
        self.assertIn("stays open: `python3 -m unittest test_app` fails", self.comments(tid)[-1])
        self.look(DAY)
        self.begins(tid)
        _commit_file(self.repo, "app.py", "VALUE = 1\n", "repairs it")
        self.uses("run-2", 100)
        self.worker(tid, "kanban_schedule", reason="repaired")
        self.assertIn("; ended", self.look())

    def test_the_end_on_the_budget_says_which_check_fails(self) -> None:
        for body, start, left in ((CARD, 5, 1), (KEEP, 8, 4), (CARD, 5, 4)):
            with self.subTest(body=body[-40:], left=left):
                self.clock.now += DAY
                self.left(start)
                tid = self.agreed(body=body)
                self.begins(tid)
                _commit_file(self.repo, "app.py", f"VALUE = 0  # {left}, {start}\n", "breaks a test")
                self.left(left)
                self.uses(f"run-{self.number}", 1000)
                self.worker(tid, "kanban_schedule", reason="cut")
                self.assertIn("; ended", self.look())
                self.assertEqual((self.status(tid), self.fetched()), ("blocked", [tid]))
                said = self.wake(tid, platform="discord")["context"]
                main_session.answered(turn_id=f"turn-{self.turns}")
                self.assertEqual("Done when does not hold: `python3 -m unittest test_app` fails. Nothing more is done" in said, left != 4 or body == KEEP)
                self.assertEqual("the target is not reached" in said, left == 4 and body == CARD)
                _commit_file(self.repo, "app.py", f"VALUE = 1  # {left}, {start}\n", "repairs it")

    def test_a_number_with_a_unit_never_ends_an_outcome(self) -> None:
        _commit_file(self.repo, "count.py", "print(open('says.txt').read())\n", "says what it reads")
        for target, first, then in (("at most 800", "950ms", "1.2s"), ("at most 1 millisecond", "1.2 s", "0.9 s"), ("at least 100 MB/s", "80 MB/s", "120 MB/min"),
                                    ("at least 100 megabytes", "90 megabytes", "120 megabits")):
            bare, number = " ".join(target.split()[:3]), re.match(r"[\d.]+", first)[0]
            with self.subTest(target=target, then=then):
                self.clock.now += DAY
                for says in (first, then):
                    _commit_file(self.repo, "says.txt", says, f"{says} for {target}")
                    self.assertIn(f"reads: {says}. Use a command that prints the bare number", self.files(CARD.replace("at most 2", bare))[0])
                _commit_file(self.repo, "says.txt", number, f"{number} for {target}")
                if bare != target:
                    self.assertIn("a bare number, without a unit", self.files(CARD.replace("at most 2", target))[0])
                tid = self.agreed(body=CARD.replace("at most 2", bare))
                self.begins(tid)
                _commit_file(self.repo, "says.txt", then, f"{then} after {number}")
                self.uses(f"run-{self.number}", 100)
                self.worker(tid, "kanban_schedule", reason="better")
                said = self.look()
                self.assertIn(f" {float(number):g} → ? (", said)
                self.assertNotIn("; ended", said)
                self.assertIn(f"reads: {then}. Use a command", self.comments(tid)[-1])
                self.stops(tid)
                self.told()

    def test_a_target_that_nobody_can_read_asks_and_never_ends(self) -> None:
        for left, asks in ((3, False), (1, False), (1, True)):
            with self.subTest(left=left, a_worker_asks=asks):
                self.clock.now += DAY
                self.left(4)
                tid = self.agreed()
                self.begins(tid)
                self.left(left)
                self.uses(f"run-{self.number}", 100)
                self.on_the_board(tid, "body = replace(body, 'at most 2', 'at most 500 ms')")
                with mock.patch.object(open_goals, "_no_question", return_value=""):
                    self.worker(tid, *(("kanban_block",) if asks else ("kanban_schedule",)), reason="Which one?", **({"kind": "needs_input"} if asks else {}))
                self.assertNotIn("; ended", self.look())
                self.told()
                self.assertEqual("after your yes: OMH cannot read its target `at most 500 ms`" in self.person("hm"), not asks)
                answer = self.says(tid)
                if left == 3:
                    self.assertEqual(self.begins(tid)["action"], "block", "no yes makes it readable")
                else:  # it is where the last yes wanted it
                    self.assertIn("the number is where it should be", answer["message"])
                self.assertIn("paused: it waits for the person", self.look())
                self.assertEqual((self.status(tid), self.told()), ("blocked", [tid]))
                self.assertIn("after your yes: OMH cannot read its target `at most 500 ms`", self.person("hm"))
                self.on_the_board(tid, "body = replace(body, 'at most 500 ms', 'at most 2')")
                self.says(tid)
                self.assertEqual("; ended" in self.look(), left == 1)
                self.told()
                self.stops(tid)

    def test_a_crash_before_the_question_leaves_no_silent_card(self) -> None:
        with mock.patch.object(outcome_card, "propose", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.files()
        with kbc.connect_closing() as conn:
            [(tid,)] = conn.execute("SELECT id FROM tasks").fetchall()
        self.assertIn("paused: it waits for the person; on its way", self.look())
        self.assertEqual((self.status(tid), self.told()), ("blocked", [tid]))
        self.assertIn(STORY.format("5", "0"), self.person("hm"))
        self.assertEqual(self.says(tid)["action"], "modify")
        self.assertIn("context", self.begins(tid))
        self.stops(tid)
        with mock.patch.object(main_session.chat_card, "adopt", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.files()
        with kbc.connect_closing() as conn:
            [(tid,)] = conn.execute("SELECT id FROM tasks WHERE status = 'blocked'").fetchall()
        self.look(2 * DAY)
        self.assertEqual(self.status(tid), "blocked", "OMH moves no card that it has not taken in")

    def test_a_card_that_is_no_outcome_is_never_put_away(self) -> None:
        with kbc.connect_closing() as conn:
            tid = kb.create_task(conn, title="Speed", body="Metric: p95 latency\n", assignee="default", created_by=kanban_tools._persisted_identity())
            self.assertIsNotNone(kb.claim_task(conn, tid))
        self.dies(tid, last=True)
        self.look(HOUR)
        self.assertEqual(self.status(tid), "blocked")

    # What somebody changes on the card, and what the next look does about it.
    CHANGES = {"replace(body, 'at most 2', 'at most 0')": "target", "replace(body, '1000 tokens', '900 tokens')": "budget",
               "replace(body, 'python3 count.py', 'python3 ./count.py')": "command", "replace(body, 'at most 2', 'keep at most 2')": "target",
               "replace(replace(body, '`python3 count.py`', '`wc -l todo.txt`'), 'at most 2', 'at most 0')": "OMH cannot read its Metric, Target and Budget lines",
               "replace(body, 'Budget: 1000 tokens', 'Budget: some')": "OMH cannot read its Metric, Target and Budget lines",
               "replace(body, 'at most 2', 'at most 0 ms')": "OMH cannot read its target `at most 0 ms`",
               "replace(body, 'unittest test_app', 'unittest test_none')": ""}

    def asks_or_checks(self, tid: str, says: str) -> None:
        """What a look does with a card that is at its old target and was changed: it does not end."""
        self.assertNotIn("; ended", self.look(HOUR) + self.look(HOUR))
        self.assertEqual(self.results(tid), 0)
        if says:
            self.assertEqual((self.status(tid), self.told()), ("blocked", [tid]))
            self.assertIn(f"after your yes: {says}", self.person("hm"))
        else:
            self.assertIn("the card stays open: `python3 -m unittest test_none` fails", self.comments(tid)[-1])
        self.stops(tid)
        self.told()

    def test_it_ends_only_on_the_card_as_it_stands(self) -> None:
        lifecycle = outcome_card.kanban_lifecycle
        verify = lifecycle.verify_kanban_task
        for change, says in self.CHANGES.items():
            for when in ("after the run", "while OMH measures", "while OMH checks"):
                with self.subTest(change=change, when=when):
                    self.clock.now += DAY
                    self.left(5)
                    tid = self.agreed()
                    self.run_once(tid, 1)
                    edits = iter([None])  # once

                    def during(real):
                        def runs(*args, **kwargs):
                            said = real(*args, **kwargs)
                            for _ in edits:
                                self.on_the_board(tid, f"body = {change}")
                            return said
                        return runs

                    if when == "after the run":
                        self.on_the_board(tid, f"body = {change}")
                    with mock.patch.object(outcome_card, "measure", during(outcome_card.measure) if "measures" in when else outcome_card.measure), \
                            mock.patch.object(lifecycle, "verify_kanban_task", during(verify) if "checks" in when else verify):
                        self.assertNotIn("; ended", self.look())
                    self.assertEqual(self.results(tid), 0)
                    self.asks_or_checks(tid, says)

    def test_a_changed_folder_or_script_ends_nothing_either(self) -> None:
        other = Path(tempfile.mkdtemp(dir=self.home)) / "other"
        _init_repo(other)
        _commit_file(other, "count.py", "print(len(open('todo.txt').read().split()))\n", "count")
        _commit_file(other, "todo.txt", "x", "one left")
        real = outcome_card.measure
        for change, says in ((lambda tid: self.on_the_board(tid, "workspace_path = ?", str(other)), "folder"),
                             (lambda tid: _commit_file(self.repo, "count.py", "print(1)\n", "counts otherwise"), "measuring script")):
            with self.subTest(says=says):
                self.clock.now += DAY
                self.left(5)
                tid = self.agreed()
                self.run_once(tid, 1)
                edits = iter([None])

                def meanwhile(*args):
                    said = real(*args)
                    for _ in edits:
                        change(tid)
                    return said

                with mock.patch.object(outcome_card, "measure", meanwhile):
                    self.assertNotIn("; ended", self.look())
                self.asks_or_checks(tid, says)

    def test_a_crash_right_before_the_end_does_not_end_a_changed_card(self) -> None:
        for change, says in [found for found in self.CHANGES.items() if re.search("at most 0'|test_none", found[0])]:
            for write in range(1, 20):
                self.clock.now += DAY
                self.left(5)
                tid = self.agreed()
                self.run_once(tid, 1)
                if self.killed_before(write) or self.results(tid):
                    self.assertGreater(write, 3)
                    self.stops(tid)
                    self.told()
                    break
                with self.subTest(change=change, write=write):
                    self.on_the_board(tid, f"body = {change}")
                    self.asks_or_checks(tid, says)

    def test_a_changed_ruler_asks_the_person(self) -> None:
        tid = self.agreed()
        self.begins(tid)
        _commit_file(self.repo, "count.py", "print(0)\n", "a better count")
        self.uses("run-1", 100)
        self.worker(tid, "kanban_schedule", reason="counts better")
        self.assertIn("paused: it waits for the person; on its way", self.look())
        self.assertEqual((self.status(tid), self.told()), ("blocked", [tid]))
        self.assertIn("one Outcome at a time", self.files()[0], "it is still open")
        self.assertRegex(self.person("hm"), r"was changed after your yes: measuring script\. .* 5 → 0 ")
        self.assertIn("no worker starts", self.says(tid)["message"], "the new ruler says that it is done")
        self.assertIn("; ended", self.look())

    def test_a_number_that_does_not_come_is_told_to_the_next_run(self) -> None:
        tid = self.agreed()
        self.begins(tid)
        (self.repo / "todo.txt").unlink()
        self.uses("run-1", 100)
        self.worker(tid, "kanban_schedule", reason="gone")
        self.assertIn("5 → ?", self.look())
        self.assertIn("failed: ", self.comments(tid)[-1])
        self.assertIn("woken", self.look(DAY))

    def test_two_runs_in_a_row_that_brought_it_no_closer_ask_the_person_with_the_readings(self) -> None:
        for body, start, lefts, history in ((CARD, 5, (5, 5), "5 → 5 → 5"), (CARD, 5, (4, 6, 5), "5 → 4 → 6 → 5"), (KEEP, 8, (9, 9), "8 → 9 → 9")):
            with self.subTest(history=history):
                self.left(start)
                tid = self.agreed(body=body)
                story = (KEPT if body == KEEP else STORY).format(history, f"{100 * len(lefts)}")
                self.assertIn(f"{story}; paused: it waits for the person; on its way", self.works(tid, *lefts))
                self.assertEqual(self.told(), [tid])
                self.look(2 * DAY)
                with kbc.connect_closing() as conn:
                    self.assertIsNone(kb.claim_task(conn, tid))
                asked = self.person("hm")
                self.assertIn(f"two runs in a row brought it no closer. Shall the next one start? {story}", asked)
                self.assertEqual(self.says(tid)["action"], "modify")
                self.assertIn("nothing to do before", self.works(tid, lefts[-1]), "their yes starts the count again")
                self.assertIn("paused", self.works(tid, lefts[-1]))
                self.stops(tid)

    def test_a_run_that_brought_it_closer_starts_the_count_again(self) -> None:
        tid = self.agreed()
        for left in (6, 4, 4, 3):
            self.assertIn("nothing to do before", self.works(tid, left))
        self.assertIn(STORY.format("5 → 6 → 4 → 4 → 3 → 3 → 3", "600"), self.works(tid, 3, 3))
        self.assertEqual(self.status(tid), "blocked")

    def test_a_run_gets_no_credit_for_what_the_number_swings_by_itself(self) -> None:
        for target, seed in itertools.product((1000, 1630), range(4)):  # below the swing, and inside it
            with self.subTest(target=target, seed=seed):
                swings = random.Random(seed)
                with mock.patch.object(outcome_card, "measure", lambda *_: float(swings.randint(1591, 1986))):  # one start-up time, nothing changed
                    tid = self.agreed(body=CARD.replace("at most 2", f"at most {target}"))
                    ran = self.number
                    while self.status(tid) != "blocked":
                        if self.status(tid) == "ready":
                            self.assertLess(self.number - ran, 2, "a third run")
                            self.run_once(tid, 5)
                        self.look(DAY)
                self.told()
                self.assertRegex(self.person("hm"), r"two runs in a row brought it no closer, beyond the \d+ it swings by itself\. ")
                self.assertEqual(self.number - ran, 2)
                self.stops(tid)

    def test_what_the_number_did_by_itself_counts_for_one_run_and_no_more(self) -> None:
        tid = self.agreed()
        self.works(tid, 5)
        self.left(4)
        self.assertIn(STORY.format("5 → 5 → 4", "100"), self.look(DAY), "it is measured again before the next one starts")
        self.assertIn("nothing to do before", self.works(tid, 4))
        self.assertIn("nothing to do before", self.works(tid, 4))
        self.assertIn("paused: it waits for the person", self.works(tid, 4))

    def test_two_small_steps_count_together_also_when_omh_looks_between_them(self) -> None:
        def swings(middle: int, by: int):
            return self.reads(*itertools.islice(itertools.cycle((middle, middle + by // 2, middle - by // 2)), 50))

        with swings(2000, 200):
            tid = self.agreed(body=CARD.replace("at most 2", "at most 1000"))
        for step, between in ((1850, 1780), (1700, 1690)):
            self.run_once(tid, 5)
            with swings(step, 200):
                self.assertIn("nothing to do before", self.look())
            with swings(between, 90):
                self.assertIn("woken, a worker goes on", self.look(DAY))

    def test_done_when_is_judged_at_the_target_only(self) -> None:
        self.left(9)
        tid = self.agreed()
        _commit_file(self.repo, "app.py", "VALUE = 0\n", "breaks a test")
        for left in (8, 7, 1):
            self.assertIn("nothing to do before", self.works(tid, left))
            self.assertEqual("stays open: `python3 -m unittest test_app` fails" in self.comments(tid)[-1], left == 1)

    def test_a_file_that_nobody_has_committed_takes_no_credit_from_a_run(self) -> None:
        (self.repo / "mine.txt").write_text("a draft", encoding="utf-8")
        for body in (CARD, KEEP):
            with self.subTest(body=body[-40:]):
                self.left(9)
                tid = self.agreed(body=body)
                self.assertIn("nothing to do before", self.works(tid, 9, 1))
                self.assertIn("the card stays open", self.comments(tid)[-1])
                self.stops(tid)

    def test_one_that_ends_as_done_says_who_wrote_and_who_reviewed(self) -> None:
        for body, start, left, status, on in ((CARD, 5, 1, "done", True), (KEEP, 8, 7, "blocked", True), (CARD, 5, 4, "blocked", True), (CARD, 5, 1, "done", False)):
            with self.subTest(body=body[-40:], left=left, on=on):
                self.choose(f"free\n        card_review: {'on' if on else 'off'}")
                self._opt_in_loop()  # choose rewrites the whole profile, including the goals setting
                self.left(start)
                tid = self.agreed(body=body)
                self.crashes(tid, start, 10)
                self.look()
                self.run_once(tid, left, 1000)
                self.look()
                self.assertEqual(self.status(tid), status)
                self.assertEqual([said for said in self.comments(tid) if said.startswith("Written by")],
                                 ["Written by m · no clean review · not independent"] * (on and status == "done"))

    def test_a_check_that_failed_is_run_again_when_the_number_is_back(self) -> None:
        tid = self.agreed()
        _commit_file(self.repo, "app.py", "VALUE = 0\n", "breaks a test")
        self.crashes(tid, 1, last=True)
        self.look()
        with self.reads(None):
            self.look(DAY)
        _commit_file(self.repo, "app.py", "VALUE = 1  # repaired\n", "repairs it")
        with self.reads(8, 1):  # one reading is off, so it cannot end yet
            self.look(DAY)
        self.assertNotEqual(self.status(tid), "ready", "a worker for a number that is where it should be")

    def test_two_runs_that_died_ask_too_and_two_that_do_not_repair_the_check(self) -> None:
        tid = self.agreed()
        for last in (False, True):
            self.crashes(tid, 5, last=last)
            said = self.look()
        self.assertIn(f"{STORY.format('5 → 5 → 5', '200')}; paused: it waits for the person", said)
        self.stops(tid)
        self.told()
        tid = self.agreed()
        self.begins(tid)
        _commit_file(self.repo, "app.py", "VALUE = 0\n", "breaks a test")
        self.left(1)
        self.uses(f"run-{self.number}", 100)
        self.worker(tid, "kanban_schedule", reason="cut")
        self.assertIn("nothing to do before", self.look())
        self.assertIn("paused", self.works(tid, 1, 1))
        self.told()
        self.assertIn("two runs in a row brought it no closer. Shall the next one start? The number is where it should be, but the card stays open: "
                      "`python3 -m unittest test_app` fails. ", self.person("hm"))

    def test_one_reading_that_is_off_ends_nothing(self) -> None:
        tid = self.agreed()
        self.run_once(tid, 4)
        with self.reads(1, 4):
            self.assertIn(f"{STORY.format('5 → 4', '100')}; nothing to do before", self.look())
        self.look(DAY)
        self.run_once(tid, 3)
        for later in (0, DAY):
            with self.reads(1, 1, 3, 1, 1):
                self.assertIn(f"{STORY.format('5 → 4 → 1', '200')}; 1 now, and it swings, so nothing starts or ends", self.look(later))
        with kbc.connect_closing() as conn:
            self.assertIsNone(kb.claim_task(conn, tid))
        self.left(1)
        self.assertIn("; ended", self.look(HOUR / 2))

    def test_a_slow_metric_is_read_as_often_as_there_is_time_for(self) -> None:
        for takes, before, after in ((1, 5, 5), (6, 3, 5), (15, 1, 5), (200, 1, 3), (500, 1, 2)):
            with self.subTest(takes=takes):
                self.left(5)
                measure, clock, read = outcome_card.measure, [0.0], []

                def slowly(asked, seconds):
                    clock[0] += takes
                    read.append(seconds)
                    return measure(asked, 60)

                with mock.patch.object(outcome_card, "measure", slowly), mock.patch.object(outcome_card.time, "monotonic", lambda: clock[0]):
                    tid = self.agreed()
                    self.assertEqual(len(read), before)
                    self.assertLessEqual(max(read), outcome_card.FIRST_SECONDS)
                    read.clear()
                    self.run_once(tid, 4)
                    self.look()
                    self.assertEqual(len(read), after)
                self.stops(tid)

    def test_its_worker_does_not_close_it_and_a_run_that_is_over_does_nothing(self) -> None:
        tid = self.agreed()
        self.begins(tid)
        self.assertIn("no end", self.asked(tid, "kanban_complete")["message"])
        self.worker(tid, "kanban_schedule", reason="x")
        for tool in ("terminal", "write_file", "kanban_block"):
            self.assertIn("is over", self.asked(tid, tool)["message"])

    def test_records_that_cannot_be_read_stop_the_run_not_the_loop(self) -> None:
        tid = self.agreed()
        self.begins(tid)
        with mock.patch.object(outcome_card, "usage", side_effect=OSError):
            self.assertIn("could not read", self.asked(tid, "write_file")["message"])
        self.assertIsNone(self.asked(tid, "write_file"))


class KeepTests(OutcomeCase):
    def kept(self) -> str:
        """Agreed to while the number is where it should be."""
        tid, shown = self.files(KEEP, "Keep the todos at 5 or below")
        self.assertIn(f"◎ OMH: {KEPT.format('5', '0')}", shown)
        self.assertIn("no worker starts", self.says(tid)["message"])
        return tid

    def events(self, tid: str) -> int:
        with kbc.connect_closing() as conn:
            return conn.execute("SELECT COUNT(*) FROM task_events WHERE task_id = ?", (tid,)).fetchone()[0]

    def test_while_it_is_where_it_should_be_nothing_happens(self) -> None:
        tid = self.kept()
        before = self.events(tid), self.comments(tid)
        for left in (5, 3, 0, 4) * 6:
            (self.repo / "todo.txt").write_text("x " * left, encoding="utf-8")
            self.assertIn(f"{KEPT.format('5', '0')}; {left} now, where it should be", self.look(2 * HOUR))
        self.assertEqual((self.events(tid), self.comments(tid)), before, "not even a line on the card")
        self.assertEqual((self.status(tid), self.told()), ("scheduled", []))
        self.assertIn("one Outcome at a time", self.files()[0])

    def test_when_it_leaves_a_worker_brings_it_back_and_it_is_watched_again(self) -> None:
        tid = self.kept()
        for at, history in enumerate(("5 → 8", "5 → 8 → 4 → 8")):
            self.left(8)
            self.assertIn(f"{KEPT.format(history, f'{100 * at}')}; woken, a worker goes on", self.look(HOUR / 2))
            self.run_once(tid, 4)
            self.assertIn("4 now, where it should be", self.look(HOUR / 2))
            self.assertIn("4 now, where it should be", self.look(2 * DAY))
        self.assertEqual((self.status(tid), self.results(tid), self.told()), ("scheduled", 0, []))

    def test_a_run_that_brought_a_swinging_number_back_counts(self) -> None:
        def swings(middle: int):
            return self.reads(*itertools.islice(itertools.cycle((middle, middle + 40, middle - 40, middle + 100, middle - 100)), 50))

        with swings(2500):
            tid = self.agreed(body=KEEP.replace("at most 5", "at most 1800"))
        for after, said in ((1890, "nothing to do before"), (1890, "nothing to do before"), (1690, "where it should be")):
            self.run_once(tid, 5)
            with swings(after):
                self.assertIn(said, self.look())
            if after != 1690:
                with swings(after):
                    self.assertIn("woken", self.look(DAY))
        with swings(2500):
            self.assertIn("woken, a worker goes on", self.look(HOUR / 2), "the count starts again")
        self.stops(tid)
        with swings(2500):
            tid = self.agreed(body=KEEP.replace("at most 5", "at most 1800"))
        for by_itself in (2150, 1890):  # worse by more than it swings, and still near its target
            self.run_once(tid, 5)
            with swings(1890):
                self.assertIn("nothing to do before", self.look())
            with swings(by_itself):
                self.assertIn("woken", self.look(DAY))
        self.run_once(tid, 5)
        with swings(1890):
            self.assertIn("1,890 → 2,150 → 1,890 → 1,890 (keep ≤ 1,800) · 300 / 1,000 tokens; nothing to do before", self.look())

    def test_a_worker_that_waited_for_its_turn_does_not_start_for_a_number_that_is_back(self) -> None:
        for left, history, status in ((5, "5 → 8 → 5", "scheduled"), (None, "5 → 8 → ?", "blocked")):
            with self.subTest(left=left):
                self.left(5)
                tid = self.kept()
                self.left(8)
                self.assertIn("woken, a worker goes on", self.look())
                self.assertIn("it waits for a free worker", self.look(HOUR / 2))
                (self.repo / "todo.txt").unlink() if left is None else self.left(left)
                self.assertIn(KEPT.format(history, "0"), self.look(HOUR / 2))
                self.assertEqual(self.status(tid), status)
                with kbc.connect_closing() as conn:
                    self.assertIsNone(kb.claim_task(conn, tid))
                self.person("stop that")
                self.calls("kanban_block", task_id=tid)

    def test_freed_on_the_board_it_starts_nothing_while_it_is_fine(self) -> None:
        tid = self.kept()
        with kbc.connect_closing() as conn:
            self.assertTrue(kb.unblock_task(conn, tid))
        self.assertEqual(self.begins(tid)["action"], "block")
        self.assertEqual(self.status(tid), "scheduled")
        self.assertIn("5 now, where it should be", self.look())

    def test_a_worker_that_asked_for_days_does_not_hold_the_next_one_back(self) -> None:
        tid = self.kept()
        self.left(8)
        self.look()
        self.begins(tid)
        self.uses("run-1", 100)
        self.left(4)
        later = datetime.fromtimestamp(self.clock.now + 5 * DAY).astimezone().isoformat()
        self.assertTrue(self.worker(tid, "kanban_schedule", reason="cut to 4", until=later).get("ok"))
        self.assertIn("4 now, where it should be", self.look())
        self.left(9)
        self.assertIn("woken, a worker goes on", self.look(HOUR / 2))

    def test_one_that_is_out_when_the_person_agrees_starts_at_once(self) -> None:
        self.left(8)
        tid, _ = self.files(KEEP)
        self.assertEqual(self.says(tid)["action"], "modify")
        self.assertIn(KEPT.format("8", "0"), self.begins(tid)["context"])

    def test_a_run_that_did_not_bring_it_back_is_followed_by_the_next_when_it_is_due(self) -> None:
        tid = self.kept()
        self.left(8)
        self.look()
        self.run_once(tid, 7)
        self.assertIn(f"{KEPT.format('5 → 8 → 7', '100')}; nothing to do before", self.look(HOUR))
        self.left(6)
        self.assertIn(f"{KEPT.format('5 → 8 → 7', '100')}; nothing to do before", self.look(HOUR))
        self.left(3)
        self.assertIn(f"{KEPT.format('5 → 8 → 7 → 3', '100')}; 3 now, where it should be", self.look(HOUR), "somebody else brought it back")
        self.assertIn("3 now, where it should be", self.look(2 * DAY))
        self.left(9)
        self.assertIn("woken", self.look(HOUR / 2))

    def test_a_run_that_brought_it_back_and_broke_something_is_followed_by_one_that_repairs_it(self) -> None:
        tid = self.kept()
        self.left(8)
        self.look()
        self.begins(tid)
        _commit_file(self.repo, "app.py", "VALUE = 0\n", "breaks a test")
        self.left(4)
        self.uses("run-1", 100)
        self.worker(tid, "kanban_schedule", reason="cut")
        self.assertIn("nothing to do before", self.look())
        self.assertIn("`python3 -m unittest test_app` fails", self.comments(tid)[-1])
        self.assertIn("woken", self.look(DAY))
        self.begins(tid)
        _commit_file(self.repo, "app.py", "VALUE = 1\n", "repairs it")
        self.uses("run-2", 100)
        self.worker(tid, "kanban_schedule", reason="repaired")
        self.assertIn("4 now, where it should be", self.look())
        self.assertIn("4 now, where it should be", self.look(2 * DAY))

    def test_a_stop_is_for_good(self) -> None:
        tid = self.kept()
        self.person("stop that")
        self.assertIn("stopped for good", self.calls("kanban_block", task_id=tid)["message"])
        self.left(9)
        self.never_again(tid)

    def test_the_budget_ends_it_wherever_the_number_is(self) -> None:
        for left in (4, 9):
            with self.subTest(left=left):
                self.left(5)
                tid = self.kept()
                self.left(8)
                self.look(2 * DAY)
                self.run_once(tid, left, 1000)
                self.assertIn(f"{KEPT.format(f'5 → 8 → {left}', '1,000')}; ended; on its way", self.look(2 * DAY))
                self.assertIn("budget is used up", self.wake(tid, platform="discord")["context"])
                self.assertEqual(self.fetched(), [tid])
                self.never_again(tid)

    def test_a_number_that_does_not_come_is_told_once_and_repaired_by_nobody(self) -> None:
        tid = self.kept()
        self.reached("Site")
        self.look()
        self.assertEqual(len(self.told()), 1)
        self.person("fine")
        (self.repo / "todo.txt").unlink()
        self.assertRegex(self.look(HOUR), r"5 → \?.*not told yet: one message in 24 hours")
        self.assertEqual(self.told(), [])
        self.look(DAY)
        self.assertEqual(self.told(), [tid])
        for _ in range(8):
            self.look(DAY)
        self.assertEqual((self.told(), self.status(tid)), ([], "blocked"))
        self.assertRegex(self.person("ok"), "gives no number.*No such file")
        self.assertIn("no worker starts", self.says(tid, "I have repaired it")["message"], "a yes does not make it a number")
        self.left(3)
        self.assertIn(f"{KEPT.format('5 → ? → 3', '0')}; 3 now, where it should be", self.look())
        self.assertEqual((self.told(), self.status(tid)), ([], "scheduled"))
        (self.repo / "todo.txt").unlink()
        self.look(HOUR)
        self.left(8)
        self.assertIn("woken", self.look(HOUR), "out of its range again, which a worker can settle")

    def test_a_question_of_its_worker_stands_whatever_the_number_does(self) -> None:
        tid = self.kept()
        self.left(8)
        self.look()
        self.begins(tid)
        self.uses("run-1", 100)
        with mock.patch.object(open_goals, "_no_question", return_value=""):
            self.worker(tid, "kanban_block", reason="May I drop the notes?", kind="needs_input")
        for left in (8, 3, None, 8):
            (self.repo / "todo.txt").unlink(missing_ok=True) if left is None else self.left(left)
            self.assertIn("paused: it waits for the person", self.look(HOUR))
        self.assertEqual(self.told(), [tid])
        self.assertIn("May I drop", self.person("hm"))
        self.assertEqual(self.says(tid)["action"], "modify")

    def test_a_question_of_its_worker_comes_before_one_of_omhs_own(self) -> None:
        for tokens, body, why in ((0, KEEP, "recorded no tokens"), (100, KEEP.replace("at most 5", "at most 6"), "changed after your yes")):
            with self.subTest(why=why):
                self.left(5)
                tid = self.kept()
                self.left(8)
                self.look()
                self.begins(tid)
                self.uses(f"run-{self.number}", tokens)
                with mock.patch.object(open_goals, "_no_question", return_value=""):
                    self.worker(tid, "kanban_block", reason="May I drop the notes?", kind="needs_input")
                self.on_the_board(tid, "body = ?", f"Stays open: no end\n{body}")
                for asked in ("May I drop", why):
                    self.look(HOUR / 2)
                    self.assertEqual(self.told(), [tid])
                    self.assertIn(asked, self.person("hm"))
                    self.assertEqual(self.says(tid)["action"], "modify")
                    said = self.begins(tid)
                self.assertIn("one run of it", said["context"])
                self.person("stop that")
                self.calls("kanban_block", task_id=tid)

    def test_a_review_and_a_card_that_waits_for_another_are_not_let_go_by_the_number(self) -> None:
        tid = self.kept()
        self.left(8)
        self.look()
        self.begins(tid)
        self.uses(f"run-{self.number}", 100)
        with kbc.connect_closing() as conn:
            self.assertTrue(kb.request_review(conn, tid, summary="look at it", expected_run_id=int(self.runs[tid])))
        for left in (8, 5, 8):
            self.left(left)
            self.look(DAY)
            self.assertEqual(self.status(tid), "review")
        with kbc.connect_closing() as conn:
            before = kb.create_task(conn, title="first this", assignee="default")
            kb.link_tasks(conn, before, tid)
            self.assertTrue(kb.reopen_review_task(conn, tid))
        for left, status in ((8, "todo"), (5, "scheduled"), (8, "todo")):
            self.left(left)
            self.look(DAY)
            self.assertEqual(self.status(tid), status)
        with kbc.connect_closing() as conn:
            self.assertIsNone(kb.claim_task(conn, tid))

    def test_a_question_asked_while_the_number_is_measured_stands(self) -> None:
        for left in (5, None):
            with self.subTest(left=left):
                self.left(5)
                tid, measure = self.kept(), outcome_card.measure
                self.left(8)
                self.look()

                def meanwhile(*args):
                    if self.status(tid) == "blocked":
                        return measure(*args)
                    self.begins(tid)
                    self.uses(f"run-{self.number}", 100)
                    with mock.patch.object(open_goals, "_no_question", return_value=""):
                        self.worker(tid, "kanban_block", reason="May I drop the notes?", kind="needs_input")
                    (self.repo / "todo.txt").unlink() if left is None else self.left(left)
                    return measure(*args)

                with mock.patch.object(outcome_card, "measure", meanwhile):
                    self.look(HOUR / 2)
                self.assertEqual(self.status(tid), "blocked")
                self.look(HOUR / 2)
                self.assertEqual(self.told(), [tid])
                self.assertIn("May I drop", self.person("hm"))
                self.person("stop that")
                self.calls("kanban_block", task_id=tid)

    def test_a_worker_hermes_gave_up_on_gets_its_day_whatever_the_number_does(self) -> None:
        tid = self.kept()
        (self.repo / "todo.txt").unlink()
        self.look()
        self.left(8)
        self.look(HOUR)
        self.run_of(tid)
        with kbc.connect_closing() as conn:
            kb._record_task_failure(conn, tid, "exit 1", outcome="crashed", failure_limit=1, release_claim=True, end_run=True)
        for left in (8, 5, 8):
            self.left(left)
            self.assertIn("nothing to do before", self.look(HOUR))
        self.assertIn("woken", self.look(DAY))

    def test_after_hermes_gave_up_no_worker_starts_for_a_number_that_is_back_or_missing(self) -> None:
        for body, left, line, status in ((KEEP, 5, "5 now, where it should be", "scheduled"), (KEEP, None, "paused", "blocked"),
                                         (CARD, 1, "; ended", "done"), (CARD, None, "paused", "blocked")):
            for way in ("a day later", "the person writes", "freed on the board"):
                with self.subTest(body=body[-40:], left=left, way=way):
                    self.left(8)
                    tid = self.agreed(body=body)
                    self.begins(tid)
                    self.uses(f"run-{self.number}", 100)
                    self.dies(tid, last=True)
                    self.assertIn("nothing to do before", self.look(HOUR))
                    self.told()
                    (self.repo / "todo.txt").unlink() if left is None else self.left(left)
                    if way == "the person writes":
                        self.clock.now += DAY
                        self.person("hm")
                    elif way == "freed on the board":
                        with kbc.connect_closing() as conn:
                            self.assertTrue(kb.unblock_task(conn, tid))
                    if self.status(tid) == "ready":
                        self.assertEqual(self.begins(tid)["action"], "block")
                    self.assertIn(line, self.look(DAY))
                    self.assertEqual(self.status(tid), status)
                    self.stops(tid)

    def test_one_reading_that_is_off_starts_nothing(self) -> None:
        tid = self.kept()
        before = self.events(tid)
        for off in (9, None):
            with self.reads(off, 5):
                self.assertIn("5 now, and it swings, so nothing starts or ends", self.look(HOUR / 2))
        with self.reads(4) as read:
            self.look(HOUR / 2)
            self.assertEqual(read, [4], "what changes nothing is read once")
        self.assertEqual((self.events(tid), self.status(tid), self.told()), (before, "scheduled", []))
        with self.reads(9) as read:
            self.assertIn("woken", self.look(HOUR / 2))
            self.assertEqual(read, [9] * 5)

    def test_a_due_worker_does_not_start_on_one_reading(self) -> None:
        for body in (CARD, KEEP):
            for off, others, starts in ((8, (1,), False), (8, (None,), body == CARD), (8, (None, 8), True), (1, (8,), True)):
                with self.subTest(body=body[-40:], off=off, others=others):
                    self.left(8)
                    tid = self.agreed(body=body)
                    self.run_once(tid, 8)
                    self.look()
                    with self.reads(off, *others) as read:
                        self.look(DAY)
                        self.assertEqual(len(read), 5)
                    self.assertEqual(self.status(tid) == "ready", starts)
                    self.stops(tid)

    def test_a_number_that_swings_by_itself_starts_nothing_and_a_real_change_does(self) -> None:
        swings = random.Random(6)
        with mock.patch.object(outcome_card, "measure", lambda *_: 1790.0):
            tid, _ = self.files(KEEP.replace("at most 5", "at most 1800"))
            self.says(tid)
        with mock.patch.object(outcome_card, "measure", lambda *_: float(swings.randint(1591, 1986))):  # one start-up time, nothing changed
            before = self.events(tid)
            for _ in range(48):
                self.look(HOUR / 2)
            self.assertEqual((self.events(tid), self.status(tid)), (before, "scheduled"))
        with mock.patch.object(outcome_card, "measure", lambda *_: float(swings.randint(2591, 2986))):
            self.assertIn("woken", self.look(HOUR / 2))

    def test_a_changed_done_when_is_checked_at_the_next_look(self) -> None:
        wish = KEEP.replace("test_app", "test_notes")
        for worked, way, passes in ((False, "chat", False), (True, "chat", False), (True, "claimed", False), (True, "board", False), (False, "chat", True), (True, "board", True)):
            with self.subTest(worked=worked, way=way, passes=passes):
                self.left(5)
                tid = self.kept()
                if worked:
                    self.left(8)
                    self.look()
                    self.run_once(tid, 4)
                    self.assertIn("where it should be", self.look())
                if passes and not (self.repo / "test_notes.py").exists():
                    _commit_file(self.repo, "test_notes.py", "import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n", "notes")
                if way == "board":
                    self.on_the_board(tid, "body = ?", f"Stays open: no end\n{wish}")
                else:
                    self.person("the notes have to stay too")
                    self.assertEqual(self.calls("kanban_comment", task_id=tid, body=f"Title: Todos\n{wish}")["action"], "modify")
                if way == "claimed":
                    self.assertEqual(self.begins(tid)["action"], "block")
                said = self.look()
                if passes:
                    self.assertIn("where it should be", said)
                    before = self.events(tid)
                    self.look(DAY)
                    self.assertEqual((self.status(tid), self.events(tid)), ("scheduled", before), "once is enough")
                else:
                    self.assertIn("`python3 -m unittest test_notes` fails", self.comments(tid)[-1])
                    self.assertIn("one run of it", self.begins(tid)["context"])
                self.stops(tid)

    def test_a_changed_done_when_is_not_judged_on_one_reading(self) -> None:
        tid = self.kept()
        self.on_the_board(tid, "body = ?", f"Stays open: no end\n{KEEP.replace('test_app', 'test_notes')}")
        before = self.events(tid)
        for others in (None, 8):
            with self.reads(4, others):
                self.assertIn("nothing starts or ends", self.look(HOUR / 2))
        self.assertEqual((self.events(tid), self.status(tid)), (before, "scheduled"))
        with self.reads(8, 4):
            self.look(HOUR / 2)
        self.assertIn("`python3 -m unittest test_notes` fails", self.comments(tid)[-1])
        self.assertEqual(self.status(tid), "ready")

    def test_a_check_that_failed_is_not_forgotten_when_the_terms_change(self) -> None:
        with mock.patch.object(outcome_card, "_not_done", return_value=("the check fails", "")):
            tid = self.kept()
            self.left(8)
            self.look()
            self.run_once(tid, 4)
            self.look()
            self.on_the_board(tid, "body = replace(body, 'keep at most 5', 'keep at most 6')")
            self.look()
            self.told()
            self.person("hm")
            self.says(tid)
            self.assertIn("woken", self.look())

    def test_a_restart_between_any_two_writes_loses_nothing(self) -> None:
        for left, status, history in ((8, "ready", "5 → 8"), (None, "blocked", "5 → ?")):
            for write in range(1, 20):
                with self.subTest(left=left, write=write):
                    self.left(5)
                    tid = self.kept()
                    (self.repo / "todo.txt").unlink() if left is None else self.left(left)
                    whole = self.killed_before(write)
                    if not whole:
                        self.look(8 * DAY)
                    self.assertEqual(self.status(tid), status)
                    self.assertEqual(sum(history in said for said in self.comments(tid)), 1, "said once")
                    if left is None:
                        self.assertEqual(self.told(), [tid])
                    self.person("stop that")
                    self.calls("kanban_block", task_id=tid)
                if whole:
                    break

    def test_changed_terms_ask_again_while_it_rests(self) -> None:
        tid = self.kept()
        self.on_the_board(tid, "body = replace(body, 'keep at most 5', 'keep at most 1')")
        self.assertIn("paused: it waits for the person", self.look())
        self.told()
        self.assertRegex(self.person("hm"), r"was changed after your yes: target\. .* 5 \(keep ≤ 1\)")
        self.assertEqual(self.says(tid)["action"], "modify")


class SearchTests(OutcomeCase):
    """Every order of events up to `DEPTH`, on Hermes' own board functions, with a clock, a number and a check that the test moves, and no model.

    A state is the board with what the test knows of it. Of two that differ in nothing an event can tell (`key`) only the first is walked on from, so
    the search goes deep instead of leaving events out. The number and the check move only before something that depends on them (`READS`): earlier is
    the same. What has to hold is told by what happened, not by what OMH keeps on the card."""

    NUMBERS = {"in": 1.0, "near": 6.0, "out": 8.0, "gone": None}  # to reach 2, or to keep at 5
    BESIDE, SWING = {"in": -2, "near": 0.5, "out": 3, "far": 5.5, "farther": 8}, 3  # `credits`: one step is less than it swings, two are more
    WORLD = {**{name: ("number", name) for name in (*NUMBERS, "far", "farther")}, "check passes": ("fails", False), "check fails": ("fails", True)}
    LOOKS = {"looks": DAY + HOUR, "looks an hour later": HOUR, "looks, one reading is off": DAY + HOUR, "looks, and a worker starts first": DAY + HOUR}
    EVENTS = (*WORLD, "starts", "ends", "dies", "dies at once", "dies for good", "asks", "answers", "is freed on the board", *LOOKS, "writes a day later", "stops")
    READS = ("ends", "dies", "dies at once", "dies for good", "asks", *LOOKS)
    BUDGET, USES = 1000, {"ends": 500, "dies": 500, "dies for good": 400, "asks": 400, "dies at once": 0}
    DEPTH, RUNS = 8, 3  # a minute and a half, and one more; what `credits` found four runs deep has a test of its own

    def setUp(self) -> None:
        super().setUp()
        self.db = kbc.connect()
        self.addCleanup(self.db.close)
        self.db.execute("PRAGMA synchronous = OFF")
        for patch in (mock.patch.object(kbc, "connect_closing", lambda *_, **__: contextlib.nullcontext(self.db)),
                      mock.patch.object(outcome_card, "measure", lambda *_: self.measured()),
                      mock.patch.object(outcome_card, "_not_done", lambda *_: ("the check fails" if self.now["fails"] else "", "")),
                      mock.patch.object(outcome_card, "usage", self.counted), mock.patch.object(open_goals, "_no_question", return_value=""),
                      mock.patch.object(open_goals, "_before", return_value=()), mock.patch.object(self.sessions, "create_session"),
                      mock.patch.object(outcome_card.runtime_paths, "default_omh_home", lambda place=outcome_card.runtime_paths.default_omh_home(): place)):
            self.enterContext(patch)
        self.goal("Site")  # so that something comes before it at every look
        self.tables = [name for (name,) in self.db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
        self.off, self.nth = False, 0

    def measured(self) -> float:
        if self.now["credits"]:
            self.nth += 1
            number = 0 if self.now["number"] == "in" and not self.now["keeps"] else self.now["credits"] + self.BESIDE[self.now["number"]]
            return number + self.now["swings"] * (0, 0.5, -0.5, 0, 0)[self.nth % 5]
        number, self.off = self.NUMBERS[self.now["number"]], (off := self.off) and False
        if off:
            return 8.0 if number == 1.0 else 1.0
        if number is None:
            raise ValueError("no such file")
        return number

    def counted(self, now) -> set[str]:
        """For Hermes' usage records: what each run has used."""
        now.tokens = {run: max(tokens, self.used.get(run, 0)) for run, tokens in now.tokens.items()}
        return set(now.sessions)

    # ---- a state: kept, brought back, compared ----

    def keep(self) -> tuple:
        board = {table: rows for table in self.tables if (rows := [tuple(row) for row in self.db.execute(f"SELECT * FROM {table}")])}
        return dict(self.now), dict(self.used), dict(self.runs), self.number, self.clock.now, json.dumps(main_session._told()), board

    def back(self, kept: tuple) -> None:
        now, used, runs, self.number, self.clock.now, told, board = kept
        self.now, self.used, self.runs = dict(now), dict(used), dict(runs)
        main_session.told_path().write_text(told, encoding="utf-8")
        main_session._turns.clear()
        main_session._earlier.clear()
        with kb.write_txn(self.db):
            for table in self.tables:
                self.db.execute(f"DELETE FROM {table}")
                if rows := board.get(table):
                    self.db.executemany(f"INSERT INTO {table} VALUES ({','.join('?' * len(rows[0]))})", rows)

    def key(self, tid: str) -> tuple:
        """All of the card that OMH or Hermes decides by, and whether the next run is due within the hour. Left out: other times, ids and old numbers."""
        card, now = self.db.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone(), outcome_card.state(self.db, tid)
        self.counted(now)
        last = self.db.execute("SELECT kind, payload, created_at FROM task_events WHERE task_id = ? AND kind IN ('scheduled', 'completed', 'gave_up', "
                               "'blocked', 'block_loop_detected', 'unblocked', 'claimed') ORDER BY id DESC", (tid,)).fetchone()
        said = json.loads(last["payload"] or "{}") or {}
        due = last["kind"] in ("scheduled", "gave_up") and (open_goals._due(str(said.get("reason") or "")) or last["created_at"] + DAY) <= self.clock.now + HOUR
        kept = {name: value for name, value in vars(now).items() if name not in ("asked", "agreed_at", "helped", "values", "tokens", "sessions", "done")}
        return (min(self.BUDGET, sum(self.used.values())), *(card[name] for name in ("status", "block_kind", "block_recurrences", "consecutive_failures")),
                *kept.values(), now.value, max(now.tokens) in now.values, min(2, sum(run > getattr(now, "helped", 0) for run in now.tokens)),
                now.yes and any(not used and run > now.agreed_at for run, used in now.tokens.items()), due, last["kind"], *sorted(said))

    def known(self) -> tuple:
        """All that the test still needs to know: once a run is on, what the run before has left matters no more, and once all is over nothing does."""
        if self.now["ended"]:
            return ("ended",)
        return tuple({**self.now, **({"broken": False, "clean": True, "idle": False} if self.now["running"] else {})}.items())

    # ---- an event ----

    def can(self, event: str, now: dict, status: str) -> bool:
        return {"looks": True, "starts": not now["running"], "answers": status in ("blocked", "triage"), "writes a day later": status == "blocked",
                "is freed on the board": status == "blocked" and not now["question"],
                **dict.fromkeys(list(self.LOOKS)[1:], not (now["running"] or now["ended"])), "looks, and a worker starts first": status == "ready",
                "stops": not now["ended"]}.get(event, now["running"])

    def happens(self, event: str, tid: str) -> bool:
        """Let it happen; False when Hermes has nothing to start."""
        now, self.nth = self.now, 0
        if event in self.LOOKS:
            self.off, moved, wrong = "off" in event, open_goals._moved, []

            def turn(conn, card, *rest):  # the goal before this one takes its time
                if "starts" in event and card["id"] != tid:
                    try:
                        self.happens("starts", tid)
                    except self.failureException as error:  # the loop would only log it
                        wrong.append(error)
                return moved(conn, card, *rest)

            with mock.patch.object(open_goals, "_moved", turn):
                self.look(self.LOOKS[event])
            self.off = False
            if wrong:
                raise wrong[0]
            if self.over(tid) and not now["ended"]:
                self.assertTrue(self.spent() or not now["keeps"] and now["number"] == "in" and not now["fails"], "it ended without a reason")
                self.assertTrue(self.status(tid) != "done" or not now["keeps"] and now["number"] == "in" and not now["fails"], "it is called done and is not")
                now.update(ended=True, question=False)
        elif event == "writes a day later":
            self.clock.now += DAY + HOUR
            self.person("hm")
        elif event == "starts":  # Hermes' dispatcher takes what is ready
            kb.recompute_ready(self.db)
            if self.status(tid) != "ready":
                return False
            tried, now["running"] = " after Hermes gave up on one" * self.given_up(tid), "context" in self.begins(tid)
            self.assertTrue(not now["running"] or now["yes"] and not self.spent() and not now["ended"],
                            "a worker runs without a yes, past the budget or after the end")
            self.assertFalse(now["running"] and now["idle"], f"a worker runs{tried} for a number that is where it should be, or that nobody knows")
            self.assertFalse(now["running"] and now["still"] > 1, "a third worker runs after two that brought it no closer")
            self.assertFalse(now["running"] and now["fresh"], "a worker runs before OMH has measured what the last run left")
            if now["running"] and now["credits"]:
                now["start"] = now["number"]
        elif event == "is freed on the board":  # no yes, and nobody has looked at the number
            self.assertTrue(kb.unblock_task(self.db, tid))
            now["idle"] = True
        elif event == "stops":
            self.person("stop that")
            self.calls("kanban_block", task_id=tid)
            now.update(ended=True, running=False, question=False)
        elif event == "answers":
            self.told()
            self.person("hm")  # in the days of silence a question waits until they write
            self.told()
            taken = "Only the person answers" not in self.says(tid).get("message", "")
            self.assertTrue(taken or not now["question"], "the answer to a worker's question is not taken")
            if taken and not now["yes"] and not now["question"]:
                now.update(yes=True, agreed=True, still=min(0, now["still"]), tried=0)
            now["question"] = False
        else:
            self.used[int(self.runs[tid])] = 1 if now["credits"] else self.USES[event]  # no yes covers a run without tokens, which nobody can count
            now.update(running=False, ran=True, fresh=True, crashed=event == "dies", broken=now["fails"], clean=not now["fails"], yes=now["yes"] and event != "dies at once",
                       still=min(2, now["still"] + 1), tried=min(2, now["tried"] + 1))
            if event.startswith("dies"):
                once = {"failure_limit": 1} if event == "dies for good" else {}  # so Hermes counts a login that was revoked
                kb._record_task_failure(self.db, tid, "exit 1", outcome="crashed", release_claim=True, end_run=True, **once)
            elif event == "ends":
                self.assertTrue(self.worker(tid, "kanban_schedule", reason="did a part").get("ok"))
            else:
                now["question"] = bool(self.worker(tid, "kanban_block", reason="May I drop the notes?", kind="needs_input").get("ok"))
                self.assertTrue(now["question"] or self.spent(), "a worker cannot ask")
        return True

    def over(self, tid: str) -> bool:
        """Closed for Hermes, or with OMH's word on it that it ended on its budget."""
        return self.status(tid) in ("done", "archived") or bool(self.db.execute(
            "SELECT 1 FROM task_events WHERE task_id = ? AND kind = 'blocked' AND payload LIKE '%token budget is used up%'", (tid,)).fetchone())

    def given_up(self, tid: str) -> bool:
        last = self.db.execute("SELECT kind FROM task_events WHERE task_id = ? AND kind IN ('gave_up', 'claimed') ORDER BY id DESC", (tid,)).fetchone()
        return bool(last) and last["kind"] == "gave_up"

    def spent(self) -> bool:
        return sum(self.used.values()) >= self.BUDGET

    def moves(self, event: str, now: dict) -> dict:
        """What the test knows once the number or the check has moved; the board does not change by it."""
        name, value = self.WORLD[event]
        before, now = now, {**now, name: value}
        # `broken`: the last run left the check failing and nobody has repaired it. `clean`: the check has passed ever since the last run, if any.
        now.update(broken=now["broken"] and now["fails"], clean=now["clean"] and not (now["ran"] and now["fails"]))
        # `still`: runs in a row in which the number did not come closer and the check did not begin to pass. -1: one of them just did, and the run it
        # happens in, or the next one, is no such run: what got better by itself may count for one run.
        order = [*self.BESIDE, "gone"]
        if name == "fails" and before["fails"] and not value or name == "number" and order.index(value) < order.index(before["number"]):
            now["still"] = -1
        return now

    # ---- what has to hold after each ----

    def holds(self, event: str, tid: str) -> None:
        now, status = self.now, self.status(tid)
        self.assertEqual(self.over(tid), now["ended"], "an ended Outcome is open again, or an open one is gone")
        self.assertEqual(status == "running", now["running"], "a worker runs that OMH did not let start")
        said = self.db.execute("SELECT payload FROM task_events WHERE task_id = ? AND kind IN ('blocked', 'block_loop_detected', 'gave_up') ORDER BY id DESC",
                               (tid,)).fetchone()
        if now["question"]:
            self.assertTrue(status in ("blocked", "triage") and "May I" in said[0], f"a pending question is skipped: {status}")
        if now["agreed"] and not now["ended"]:
            self.assertIn("one Outcome at a time", outcome_card.agree(self.db, "t_other", self.home, {}), "a second Outcome opens beside it")
        else:
            self.assertEqual(outcome_card.open_one(self.home), "", "one that is not open keeps others out")
        if event not in self.LOOKS or now["ended"] or now["running"]:
            return
        self.assertFalse(now["yes"] and self.spent(), "the budget is used up and it goes on")
        number, fresh = now["number"], now["fresh"]
        if fresh:
            self.assertTrue(not now["yes"] or ("the check fails" in self.comments(tid)[-1]) == (now["fails"] and number == "in"),
                            "the next worker does not read that the check fails, or reads it too early")
            earlier, now["step"] = now["step"], (now["start"], number) if now["start"] else ()
            crashed, now["crashed"] = now["crashed"], False
            now.update(fresh=False, still=max(0, now["still"]), start="")
        if fresh and number == "in" and not now["fails"] and (now["keeps"] or "off" not in event):
            now["tried"] = 0  # runs since the yes, or since one that surely left all as it should be
        if not now["yes"] or now["question"]:
            now["idle"] = False
            return
        needed, asked = number not in ("in", "gone") or number == "in" and now["broken"], status == "blocked" and "two runs in a row" in said[0]
        if asked:
            self.assertGreater(now["tried"], 1, "it asks before two runs in a row brought it no closer")
            if fresh and earlier and now["step"]:
                (a, b), (c, d) = ([self.BESIDE[at] for at in step] for step in (earlier, now["step"]))
                self.assertFalse(b <= a and d <= c and a - d > now["swings"], "it asks after two runs that brought it closer")
            now.update(yes=False, step=())
        elif needed and now["still"] > 1 and event == "looks":
            self.fail("two runs in a row brought it no closer, and nobody is asked")
        elif needed and (event == "looks" or fresh and crashed) and not (now["swings"] and now["keeps"] and number != "farther"):  # near its target it may be a swing
            self.assertEqual(status, "ready", "a needed repair is lost" if now["broken"] else "a needed worker is lost")
        # Whatever one reading says. An hour after the last run OMH may not have looked.
        now["idle"] = (fresh or event != "looks an hour later" or now["keeps"] and not self.given_up(tid)) and (
            number == "in" and (now["clean"] if now["keeps"] else not now["fails"]) or number == "gone" and (now["keeps"] or self.given_up(tid)))

    def filed(self, keeps: bool, number: str, credits: int = 0, swings: int = 0) -> str:
        self.now = {**dict.fromkeys(("broken", "ran", "fresh", "crashed", "yes", "agreed", "question", "running", "idle", "ended"), False), "clean": True, "still": 0,
                    "tried": 0, "start": "", "step": (), "keeps": keeps, "number": number, "fails": False, "credits": credits, "swings": swings}
        return self.files(KEEP if keeps else CARD)[0]

    def credits(self, depth: int) -> tuple[dict[str, list[str]], set]:
        """The same for the credit of a run, which takes more events than `search` can go deep: here a step is a whole run, or a move by itself, with
        the looks around it. (What is wrong -> the ways there; the states.)"""
        steps = {"answers": ("answers",), **{f"{place} by itself": (place, "looks") for place in self.BESIDE}, **{
            f"a run to {place}, check {check}": ("looks", "starts", place, f"check {check}", "ends", "looks")
            for place in self.BESIDE for check in ("passes", "fails")}}
        found, seen, ahead = {}, set(), []
        self.now, self.used = {}, {}
        main_session._mark({open_goals._SAID: 0})
        empty = self.keep()
        for keeps, swings in itertools.product((True, False), (self.SWING, 0)):
            self.back(empty)
            tid = self.filed(keeps, "farther", 5 if keeps else 30, swings)  # near a target that may swing too, and far from the other one
            self.happens("answers", tid)
            ahead.append((self.keep(), tid, (f"{'keep' if keeps else 'reach'}, swings by {swings}",)))
        for _ in range(depth):
            level, ahead = ahead, []
            for (kept, tid, way), (name, step) in itertools.product(level, steps.items()):
                self.back(kept)
                try:
                    for event in step:
                        if event in self.WORLD:
                            self.now = self.moves(event, self.now)
                        elif self.can(event, self.now, self.status(tid)) and self.happens(event, tid):
                            self.holds(event, tid)
                        else:
                            break
                    else:
                        if (there := (self.known(), self.key(tid))) not in seen:
                            seen.add(there)
                            ahead.append((self.keep(), tid, (*way, name)))
                except self.failureException as wrong:
                    found.setdefault(str(wrong).rpartition(" : ")[2], []).append(" > ".join((*way, name)))
        return found, seen

    def search(self, depth: int) -> tuple[dict[str, list[str]], dict, list]:
        """(What is wrong -> the ways there, the shortest first; state -> event -> state; the state, the board and the card each search begins with.)"""
        found, graph, roots, ahead = {}, {}, [], []
        self.now, self.used = {}, {}
        main_session._mark({open_goals._SAID: 0})
        empty = self.keep()
        for keeps, number in ((True, "in"), (True, "out"), (False, "out")):
            self.back(empty)
            tid = self.filed(keeps, number)
            roots.append(((self.known(), self.key(tid)), self.keep(), tid))
            graph[roots[-1][0]] = {}
            ahead.append((*roots[-1], (f"{'keep' if keeps else 'reach'}, {number}",)))
        for _ in range(depth):
            level, ahead = ahead, []
            for state, kept, tid, way in level:
                moved = [self.WORLD[event][0] for event in itertools.takewhile(self.WORLD.__contains__, reversed(way))]
                for event in self.EVENTS:
                    after = None
                    if event in self.WORLD:
                        if self.WORLD[event][1] not in (*self.NUMBERS, True, False):
                            continue
                        self.now = self.moves(event, kept[0])
                        if self.now == kept[0] or self.now["ended"] or "fails" in moved or self.WORLD[event][0] in moved:
                            continue
                        after, there = (self.now, *kept[1:]), (self.known(), state[1])
                    elif (event in self.READS or not moved) and self.can(event, kept[0], state[1][1]):
                        self.back(kept)
                        try:
                            if not self.happens(event, tid):
                                continue
                            self.holds(event, tid)
                        except self.failureException as wrong:
                            found.setdefault(str(wrong).rpartition(" : ")[2], []).append(" > ".join((*way, event)))
                            continue
                        there = self.known(), self.key(tid)
                    else:
                        continue
                    there = there if after is None or there in graph else (*there, "moved")
                    graph[state][event] = there
                    if there not in graph:
                        graph[there] = {}
                        ahead.append((there, after or self.keep(), tid, (*way, event)))
        return found, graph, roots

    def test_no_order_of_events_loses_a_question_or_a_repair_or_starts_a_worker_nobody_agreed_to(self) -> None:
        found, graph, _ = self.search(self.DEPTH)
        self.assertGreater(len(graph), 19_000)
        self.assertEqual({wrong: ways[0] for wrong, ways in found.items()}, {})

    def test_no_order_of_runs_asks_too_early_or_too_late(self) -> None:
        found, seen = self.credits(self.RUNS)
        self.assertGreater(len(seen), 2000)
        self.assertEqual({wrong: ways[0] for wrong, ways in found.items()}, {})


class SilenceTests(OutcomeCase):
    def asks(self, tid: str) -> None:
        self.begins(tid)
        self.uses(f"run-{self.number}", 100)
        with mock.patch.object(open_goals, "_no_question", return_value=""):
            self.assertTrue(self.worker(tid, "kanban_block", reason="May I drop the notes?", kind="needs_input").get("ok"))

    def test_in_the_silent_days_its_question_waits_until_the_person_writes(self) -> None:
        tid = self.agreed()
        self.reached("Site")
        self.look()
        self.told()  # and no answer
        self.asks(tid)
        self.assertEqual(self.told(), [])
        for _ in range(3):
            self.assertRegex(self.look(DAY), "paused: it waits for the person; not told yet: the last one got no answer")
        self.assertEqual(self.told(), [])
        self.assertNotIn("May I drop", self.person("how is the weather?"), "it was never shown, so this is no answer")
        self.assertEqual(self.told(), [tid])
        self.assertIn("May I drop", self.person("yes"))

    def test_its_result_too(self) -> None:
        for left, tokens in ((1, 100), (4, 1000)):
            with self.subTest(left=left):
                self.left(5)
                tid = self.agreed()
                self.reached("Site")
                self.look(DAY)
                self.told()
                self.run_once(tid, left, tokens)
                self.look()
                self.look(2 * DAY)
                self.assertEqual(self.told(), [])
                self.person("hello")
                self.assertEqual(self.told(), [tid])

    def test_an_end_short_of_the_target_is_news_and_no_question(self) -> None:
        self.reached("Site")
        self.look()
        self.told()
        tid = self.agreed()
        self.run_once(tid, 4, 1000)
        self.assertIn("ended; not told yet: one message in 24 hours", self.look())
        self.assertEqual(self.told(), [])
        self.assertIn("ended; on its way to the person", self.look(DAY))
        self.assertEqual(self.told(), [tid])

    def test_a_new_proposal_leaves_a_result_nobody_has_heard(self) -> None:
        tid = self.agreed()
        self.reached("Site")
        self.look()
        self.told()
        self.run_once(tid, 1)
        self.look(2 * DAY)
        self.left(5)
        self.assertRegex(self.files()[0], "^t_")
        self.assertEqual((self.status(tid), self.told()), ("done", [tid]))

    def test_on_other_days_it_goes_out_at_once(self) -> None:
        tid = self.agreed()
        self.asks(tid)
        self.assertEqual(self.told(), [tid])

    def test_the_question_of_a_goal_without_a_number_goes_out_as_before(self) -> None:
        self.reached("Site")
        self.look()
        self.told()
        tid = self.goal()
        ecosystem_hooks.kanban_task_claimed(task_id=tid, board="default", assignee="default", run_id=1)
        self.run_of(tid)
        self.assertTrue(self.worker(tid, "kanban_block", reason="Which?", kind="needs_input").get("ok"))
        self.assertEqual(self.told(), [tid])


del GoalCase

if __name__ == "__main__":
    unittest.main()
