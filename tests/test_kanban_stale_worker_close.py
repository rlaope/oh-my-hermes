"""A verified card left blocked by a process that refused its close is closed by the next look (`open_goals.look`).

A process keeps the plugin it loaded. The refusing worker is played by the reason it leaves on the card; the
look is the loop's own, which Hermes starts as a new process.
"""

from __future__ import annotations

import json
import sqlite3
import unittest
from unittest import mock

from _local_package import load_local_package
from test_card_contract import CARD, ON, TASK, CardBoard

load_local_package()

from omh.plugin_bundle.omh import open_goals  # noqa: E402

# What the stale worker of the real card wrote: a refusal of the gate, asked as a question.
REFUSED = "All checks passed, but kanban_complete is refused with `git_head_unreadable`. Shell close, or unblock?"


class StaleWorkerCloseTests(CardBoard):
    def setUp(self) -> None:
        super().setUp()
        self.host.board.complete_task = self.complete
        self.switch(ON + "        main_session: free\n")
        patcher = mock.patch.object(open_goals, "_before", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)

    def look(self) -> str:
        """One wake of the loop, with the stores the test made."""
        with mock.patch.object(open_goals.runtime_paths, "plugin_homes", return_value=(self.omh, self.hermes)):
            open_goals.look(self.hermes)
        return self.status()

    def complete(self, conn: sqlite3.Connection, task_id: str, *, summary: str) -> bool:
        with conn:
            return bool(conn.execute("UPDATE tasks SET status = 'done' WHERE id = ? AND status = 'blocked'", (task_id,)).rowcount)

    def blocked(self, reason: str = REFUSED, kind: str = "transient", verified: bool = True, body: str = CARD) -> str:
        """A worked card that its worker then blocked, and what one look makes of it."""
        self.claim(body)
        self.fix()
        if verified:
            self.assertTrue(self.verify())
        self.sql("UPDATE tasks SET status = 'blocked', block_kind = ?, current_run_id = NULL WHERE id = ?", kind, TASK)
        self.sql("INSERT INTO task_events (task_id, run_id, kind, payload) VALUES (?, 1, 'blocked', ?)", TASK,
                 json.dumps({"reason": reason, "kind": kind}))
        return self.look()

    def test_a_refused_close_of_verified_work_is_finished(self) -> None:
        self.assertEqual(self.blocked(), "done")
        self.assertIn("git_head_unreadable", self.sql("SELECT body FROM task_comments ORDER BY rowid DESC LIMIT 1")[0][0])

    def test_a_card_blocked_on_a_failed_check_closes_once_it_passes(self) -> None:
        self.claim()
        self.sql("UPDATE tasks SET status = 'blocked', block_kind = 'capability', current_run_id = NULL WHERE id = ?", TASK)
        self.sql("INSERT INTO task_events (task_id, run_id, kind, payload) VALUES (?, 1, 'blocked', ?)", TASK,
                 json.dumps({"reason": "The close is refused with `checks_failed`."}))
        self.assertEqual(self.look(), "blocked")
        self.fix()
        self.assertTrue(self.verify())
        self.assertEqual(self.look(), "done")

    def test_unverified_work_stays_open(self) -> None:
        self.assertEqual(self.blocked(verified=False), "blocked")

    def test_work_changed_after_its_check_stays_open(self) -> None:
        self.claim()
        self.fix()
        self.assertTrue(self.verify())
        (self.repo / "app.py").write_text("VALUE = 3\n", encoding="utf-8")
        self.assertEqual(self.blocked_without_work(), "blocked")

    def blocked_without_work(self) -> str:
        self.sql("UPDATE tasks SET status = 'blocked', block_kind = 'transient', current_run_id = NULL WHERE id = ?", TASK)
        self.sql("INSERT INTO task_events (task_id, run_id, kind, payload) VALUES (?, 1, 'blocked', ?)", TASK,
                 json.dumps({"reason": REFUSED}))
        return self.look()

    def test_a_question_for_the_person_waits(self) -> None:
        self.assertEqual(self.blocked("Which colour should the button be?"), "blocked")

    def test_a_needs_input_block_waits_even_when_it_names_a_refusal(self) -> None:
        self.assertEqual(self.blocked(kind="needs_input"), "blocked")

    def test_a_card_that_stays_open_is_not_closed(self) -> None:
        self.assertEqual(self.blocked(body=CARD + "Stays open: until the release\n"), "blocked")

    def said(self) -> int:
        return self.sql("SELECT COUNT(*) FROM task_comments WHERE body LIKE 'OMH closed this card%'")[0][0]

    def test_an_interrupted_close_is_finished_by_the_next_look(self) -> None:
        self.host.board.complete_task = mock.Mock(side_effect=sqlite3.OperationalError("database is locked"))
        self.assertEqual(self.blocked(), "blocked")
        self.assertEqual(self.said(), 0)
        self.host.board.complete_task = self.complete
        self.assertEqual(self.look(), "done")
        self.assertEqual(self.said(), 1)

    def test_a_close_hermes_declines_leaves_the_card_and_says_nothing(self) -> None:
        self.host.board.complete_task = mock.Mock(return_value=False)
        self.assertEqual(self.blocked(), "blocked")
        self.assertEqual(self.said(), 0)

    def test_an_interruption_after_the_close_leaves_it_closed(self) -> None:
        self.host.board.add_comment = mock.Mock(side_effect=sqlite3.OperationalError("database is locked"))
        self.assertEqual(self.blocked(), "done")
        self.assertEqual(self.look(), "done")
        self.assertEqual(self.said(), 0)  # the reason stays in the close's summary; only the comment is lost

    def test_a_second_look_says_nothing_more(self) -> None:
        self.assertEqual(self.blocked(), "done")
        self.assertEqual(self.look(), "done")
        self.assertEqual(self.said(), 1)

    def test_nothing_closes_when_the_loop_is_not_opted_in(self) -> None:
        self.switch(ON)
        with mock.patch.object(open_goals, "_cron", return_value={"jobs": []}):
            self.assertEqual(self.blocked(), "blocked")

    def test_a_card_without_a_contract_is_left_alone(self) -> None:
        self.switch(ON.replace('card_contract: "on"', 'card_contract: "off"') + "        main_session: free\n")
        self.assertEqual(self.blocked(verified=False), "blocked")


def test_verified_card_closes_without_asking_the_person() -> None:
    """The whole rule by one name: the verified card closes, and every case above that must wait still waits."""
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(StaleWorkerCloseTests)
    assert unittest.TextTestRunner().run(suite).wasSuccessful()


if __name__ == "__main__":
    unittest.main()
