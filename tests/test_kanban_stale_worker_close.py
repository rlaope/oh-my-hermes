"""A verified card left blocked by a process that refused its close is closed by the next look (`open_goals.look`).

A process keeps the plugin it loaded. The refusing worker is played by the reason it leaves on the card; the
look is the loop's own, which Hermes starts as a new process.
"""

from __future__ import annotations

import json
import sqlite3
from unittest import mock

from _local_package import load_local_package
from test_card_contract import CARD, ON, TASK, CardBoard

load_local_package()

from omh.plugin_bundle.omh import kanban_board_reader, kanban_lifecycle, open_goals  # noqa: E402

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

    def complete(self, conn: sqlite3.Connection, task_id: str, *, summary: str, metadata: dict) -> bool:
        # Hermes accepts even a card whose hold the operator has just lifted. Its summary opens a new audit run.
        with conn:
            if not conn.execute("UPDATE tasks SET status = 'done' WHERE id = ? AND status IN ('blocked', 'ready')", (task_id,)).rowcount:
                return False
            run = conn.execute("INSERT INTO task_runs (task_id, status, metadata, summary, started_at) "
                               "VALUES (?, 'completed', ?, ?, ?)", (task_id, json.dumps(metadata), summary, 2000000000)).lastrowid
            conn.execute("INSERT INTO task_events (task_id, run_id, kind) VALUES (?, ?, 'completed')", (task_id, run))
        return True

    def blocked(self, reason: str = REFUSED, kind: str = "transient", verified: bool = True, body: str = CARD) -> str:
        """A worked card that its worker then blocked, and what one look makes of it."""
        self.claim(body)
        self.fix()
        if verified:
            self.assertTrue(self.verify())
        self.sql("UPDATE task_runs SET status = 'blocked' WHERE id = 1")
        self.sql("UPDATE tasks SET status = 'blocked', block_kind = ?, current_run_id = NULL WHERE id = ?", kind, TASK)
        self.sql("INSERT INTO task_events (task_id, run_id, kind, payload) VALUES (?, 1, 'blocked', ?)", TASK,
                 json.dumps({"reason": reason, "kind": kind}))
        return self.look()

    def test_a_refused_close_of_verified_work_is_finished(self) -> None:
        self.assertEqual(self.blocked(), "done")
        self.assertIn("git_head_unreadable", self.sql("SELECT body FROM task_comments ORDER BY rowid DESC LIMIT 1")[0][0])

    def test_a_card_blocked_on_a_failed_check_closes_once_it_passes(self) -> None:
        self.claim()
        self.sql("UPDATE task_runs SET status = 'blocked' WHERE id = 1")
        self.sql("UPDATE tasks SET status = 'blocked', block_kind = 'capability', current_run_id = NULL WHERE id = ?", TASK)
        self.sql("INSERT INTO task_events (task_id, run_id, kind, payload) VALUES (?, 1, 'blocked', ?)", TASK,
                 json.dumps({"reason": "kanban_complete is refused with `checks_failed`."}))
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
        self.sql("UPDATE task_runs SET status = 'blocked' WHERE id = 1")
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

    def test_audit_run_keeps_the_verified_parent_and_board_receipt(self) -> None:
        self.assertEqual(self.blocked(), "done")
        expected = self.sql("SELECT MAX(id) FROM task_runs")[0][0]
        self.assertGreater(expected, 1)
        head = kanban_lifecycle._resolve_parent_commit_sha(
            omh_home=self.omh, hermes_home=self.hermes, board="default", parent_id=TASK)
        self.assertEqual(head, kanban_lifecycle._git_head_sha(self.repo))
        board = kanban_board_reader.read_kanban_board(self.hermes, omh_home=self.omh)
        self.assertEqual(board["tasks"][0]["verification_run_id"], 1)
        self.assertEqual(board["tasks"][0]["verified_commit_sha"], head)

    def test_a_newer_breaker_trip_wins_over_the_refused_close(self) -> None:
        with mock.patch.object(self.host.board, "complete_task", return_value=False):
            self.assertEqual(self.blocked(), "blocked")
        self.sql("INSERT INTO task_events (task_id, kind) VALUES (?, 'gave_up')", TASK)
        self.assertEqual(self.look(), "blocked")

    def test_only_an_explicit_completion_refusal_counts(self) -> None:
        for reason in ("checks_failed", "kanban_request_review is refused with checks_failed",
                       "kanban_complete succeeded but checks_failed", "OMH blocked `kanban_complete` for t_88888888 (checks_failed)"):
            self.assertEqual(kanban_lifecycle._refused_close({"reason": reason}, TASK), "")
        for code in ("deliverable_changed", "git_status_failed"):
            reason = f"OMH blocked `kanban_complete` for {TASK} ({code}): reason"
            self.assertEqual(kanban_lifecycle._refused_close({"reason": reason}, TASK), code)

    def test_replaced_hold_is_checked_inside_the_native_write(self) -> None:
        def replace(conn, task_id, **kwargs):
            self.sql("INSERT INTO task_events (task_id, run_id, kind, payload) VALUES (?, 1, 'blocked', ?)", TASK,
                     json.dumps({"reason": REFUSED}))
            return self.complete(conn, task_id, **kwargs)
        self.host.board.complete_task = replace
        self.assertEqual(self.blocked(), "blocked")
        self.assertEqual(self.said(), 0)

    def test_changed_block_kind_cannot_be_overwritten(self) -> None:
        def replace(conn, task_id, **kwargs):
            self.sql("UPDATE tasks SET block_kind = 'needs_input' WHERE id = ?", TASK)
            return self.complete(conn, task_id, **kwargs)
        self.host.board.complete_task = replace
        self.assertEqual(self.blocked(), "blocked")
        self.assertEqual(self.said(), 0)

    def test_an_operator_unblock_during_the_close_wins(self) -> None:
        def unblock(conn, task_id, **kwargs):
            self.sql("UPDATE tasks SET status = 'ready' WHERE id = ?", TASK)
            return self.complete(conn, task_id, **kwargs)
        self.host.board.complete_task = unblock
        self.assertEqual(self.blocked(), "ready")
        self.assertEqual(self.said(), 0)

    def test_unknown_dag_obligations_leave_the_card_blocked(self) -> None:
        folder = self.omh / "runtime" / "dag" / "worker"
        folder.mkdir(parents=True)
        (folder / "run.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.blocked(), "blocked")
