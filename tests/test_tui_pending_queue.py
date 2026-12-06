"""Recovery of a queue Hermes persisted across a shared gateway restart."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from _tui_lines import line_text
from test_tui_modes import SID, answer, make_app, notices, type_text
from omh.tui.app import App
from omh.tui.gateway import Event
from omh.tui.keys import CHAR, DOWN, ENTER, ESCAPE, Key, UP
from omh.tui.session_picker import SessionPicker, SessionRow
from omh.tui.theme import DEFAULT_THEME


LOST = {"admission_id": "lost", "status": "unknown", "execution_generation": 7, "text": "interrupted input"}
FOLLOWER = {"admission_id": "later", "status": "queued", "execution_generation": None, "text": "queued input"}
CTRL_D = Key(CHAR, "d", ctrl=True)


class PendingQueueTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app, self.client = make_app()

    def resume(self, *pending: dict, sid: str = SID) -> None:
        self.app._adopt_session({"session_id": sid, "subscription_id": "sub", "pending": list(pending),
                                 "authority_epoch": 2, "running": False})

    def send(self, words: str) -> None:
        type_text(self.app, words)
        self.app._on_input(Key(ENTER))

    def update(self, *pending: dict, sid: str = SID) -> None:
        self.app._on_event(Event("session.info", sid, {"pending": list(pending)}))

    def test_a_resumed_session_shows_lost_and_queued_inputs_and_the_way_out(self) -> None:
        self.send("/resume paused-session")
        self.assertEqual(self.client.calls[-1][0], "session.resume")
        answer(self.app, self.client, {"session_id": "paused-session", "subscription_id": "sub", "running": False,
                                      "pending": [LOST, FOLLOWER]})
        self.assertIn("/queue", "\n".join(notices(self.app)))
        calls = self.client.calls.copy()
        self.send("/queue")
        output = "\n".join(notices(self.app))
        self.assertIn("1. [lost in restart] interrupted input", output)
        self.assertIn("2. [queued] queued input", output)
        self.assertIn("/queue cancel 2", output)
        self.assertIn("/queue discard 1", output)
        self.assertEqual(self.client.calls, calls)

    def test_cancel_and_discard_address_the_listed_admissions_not_the_session_history(self) -> None:
        self.resume(LOST, FOLLOWER)
        self.send("/queue")
        self.send("/queue cancel 2")
        self.assertEqual(self.client.calls, [("prompt.cancel", {"session_id": SID, "admission_id": "later"})])
        self.update(LOST)
        answer(self.app, self.client, {"admission_id": "later", "ref": {"session_id": SID},
                                      "status": "terminal", "outcome": "cancelled"})
        self.send("/queue discard 1")
        self.assertEqual(self.client.calls[-1], ("prompt.resolve_unknown", {
            "session_id": SID, "admission_id": "lost", "execution_generation": 7,
        }))
        self.assertNotIn("session.delete", [method for method, _ in self.client.calls])
        self.assertEqual(self.client.named("prompt.submit"), [])

    def test_a_stale_number_cannot_cancel_the_new_item_at_that_position(self) -> None:
        self.resume({**FOLLOWER, "admission_id": "first"}, FOLLOWER)
        self.send("/queue")
        self.update(FOLLOWER)
        self.send("/queue cancel 1")
        self.assertEqual(self.client.calls, [])
        self.assertIn("Run /queue again", "\n".join(notices(self.app)))

    def test_the_prior_sessions_number_is_not_adopted_on_switch(self) -> None:
        self.resume(FOLLOWER)
        self.send("/queue")
        self.resume({**FOLLOWER, "admission_id": "other"}, sid="other-session")
        self.send("/queue cancel 1")
        self.assertEqual(self.client.calls, [])
        self.assertIn("Run /queue", "\n".join(notices(self.app)))

    def test_a_prompt_in_a_paused_session_stays_in_the_draft(self) -> None:
        self.resume(LOST, FOLLOWER)
        self.send("do not queue this again")
        self.assertEqual(self.app.composer.text, "do not queue this again")
        self.assertEqual(self.client.named("prompt.submit"), [])
        self.assertFalse(self.app.turn_pending)

    def test_resume_does_not_schedule_auto_continue_while_the_owner_has_pending_work(self) -> None:
        """Mutation: drop `pending_queue.rows` from `_auto_continue_held`: a `continue` is armed behind Hermes' own
        queue. The session has work a resume would go on with, so only the pending rows hold it; without them the
        same call arms it."""
        with patch.object(App, "_resume_evidence", return_value="Hermes interrupted its last turn"):
            for pending in ((LOST, FOLLOWER), (FOLLOWER,)):
                with self.subTest(pending=[row["admission_id"] for row in pending]):
                    self.resume(*pending)
                    self.app._offer_resume_continue({})
                    self.assertIsNone(self.app.auto_continue)
            self.resume()
            self.app._offer_resume_continue({})
            self.assertIsNotNone(self.app.auto_continue, "nothing pending: the same resume goes on by itself")
        self.assertEqual(self.client.calls, [])

    def test_a_line_queued_in_this_terminal_is_not_sent_while_a_lost_turn_holds_the_session(self) -> None:
        """Mutation: drop `pending_queue.paused` from `_drain_queue`: a local line goes into the paused session."""
        self.resume()
        self.app.turn_pending = True  # a turn runs, so Enter queues the line here
        self.send("a line queued here")
        self.assertEqual(len(self.app.queued), 1)
        self.app.turn_pending = False
        self.update(LOST)
        self.app._drain_queue()
        self.assertEqual(self.client.named("prompt.submit"), [])
        self.assertEqual(len(self.app.queued), 1)
        self.update()  # the lost turn was settled
        # Called by hand: nothing drains by itself when the pause clears. The next turn's end does, or the person.
        self.app._drain_queue()
        self.assertEqual([call["text"] for call in self.client.named("prompt.submit")], ["a line queued here"])

    def test_cancel_is_for_a_queued_input_and_discard_for_a_lost_turn(self) -> None:
        """Mutation: drop the verb check: `/queue cancel` on the lost turn sends `prompt.cancel` for it."""
        self.resume(LOST, FOLLOWER)
        self.send("/queue")
        self.send("/queue cancel 1")
        self.send("/queue discard 2")
        self.assertEqual(self.client.calls, [])
        self.assertEqual(notices(self.app)[-2:], ["Use cancel for queued input and discard for a lost turn."] * 2)

    def test_a_second_change_waits_for_the_answer_to_the_first(self) -> None:
        """Mutation: drop the in-flight check: a discard goes out while the cancel before it is unanswered."""
        self.resume(LOST, FOLLOWER)
        self.send("/queue")
        self.send("/queue cancel 2")
        self.send("/queue discard 1")
        self.assertEqual([method for method, _ in self.client.calls], ["prompt.cancel"])
        answer(self.app, self.client, {"admission_id": "later", "ref": {"session_id": SID},
                                      "status": "terminal", "outcome": "cancelled"})
        # what the second command said is shown under its own echo, once the first one's answer is in
        self.assertEqual(notices(self.app)[-2:], ["Queued input cancelled.",
                                                  "Hermes has not answered the previous queue change yet."])
        self.assertEqual([method for method, _ in self.client.calls], ["prompt.cancel"])

    def test_a_number_that_names_no_listed_row_sends_nothing(self) -> None:
        self.resume(LOST, FOLLOWER)
        self.send("/queue")
        for words in ("/queue cancel 0", "/queue cancel -1", "/queue cancel abc", "/queue cancel", "/queue remove 2",
                      "/queue cancel 2 1", "/queue cancel 2.0"):
            with self.subTest(words=words):
                self.send(words)
                self.assertEqual(notices(self.app)[-1], "Usage: /queue, /queue cancel N, or /queue discard N.")
        self.send("/queue cancel 3")
        self.assertIn("Run /queue again", notices(self.app)[-1])
        self.assertEqual(self.client.calls, [])

    def test_info_without_pending_and_info_for_another_session_leave_the_list_intact(self) -> None:
        self.resume(FOLLOWER)
        self.send("/queue")
        self.app._on_event(Event("session.info", SID, {"model": "test-model"}))
        self.update(sid="other-session")
        self.send("/queue cancel 1")
        self.assertEqual(self.client.named("prompt.cancel"), [{"session_id": SID, "admission_id": "later"}])

    def test_gap_requires_a_fresh_listing_and_a_late_resume_cannot_restore_cancelled_rows(self) -> None:
        self.resume(FOLLOWER)
        self.send("/queue")
        self.app._on_event(Event("session.replay_gap", SID, {}))
        self.send("/queue")
        self.send("/queue cancel 1")
        self.assertEqual([method for method, _ in self.client.calls], ["session.resume"])
        self.update()  # the newly attached view saw the cancellation before the resume reply
        answer(self.app, self.client, {"session_id": SID, "pending": [FOLLOWER], "running": False})
        self.send("/queue")
        self.assertEqual(notices(self.app)[-1], "Nothing is queued.")
        self.send("/queue cancel 1")
        self.assertEqual(self.client.named("prompt.cancel"), [])

    def test_legacy_stdio_does_not_send_owner_queue_controls(self) -> None:
        self.app._adopt_session({"session_id": SID, "pending": [LOST, FOLLOWER]})
        self.send("/queue")
        self.assertEqual(notices(self.app)[-1], "Nothing is queued.")
        self.send("/queue discard 1")
        self.assertEqual(self.client.calls, [])
        # it says why, not that a selection went stale: this gateway never lists such a row
        self.assertIn("shared Hermes gateway", notices(self.app)[-1])
        self.assertNotIn("Run /queue again", notices(self.app)[-1])

    def test_the_two_lists_say_which_one_a_number_names(self) -> None:
        """Both lists count from 1. Mutation: drop the header's words: `/queue cancel 1` reads as the local line 1."""
        self.resume(FOLLOWER)
        self.app.turn_pending = True
        self.send("a line queued here")
        self.send("/queue")
        shown = notices(self.app)[-1].splitlines()
        self.assertEqual(shown[0], "Queued in this terminal (sent one at a time as each turn ends):")
        self.assertEqual(shown[1], "1. a line queued here")
        self.assertEqual(shown[2], "Held by Hermes (its own numbers; /queue cancel and /queue discard act on this list only):")
        self.assertEqual(shown[3], "1. [queued] queued input  (/queue cancel 1)")
        self.send("/queue cancel 1")
        self.assertEqual(self.client.calls, [("prompt.cancel", {"session_id": SID, "admission_id": "later"})])
        self.assertEqual(len(self.app.queued), 1, "the local line is untouched")

    def test_third_ctrl_d_confirms_discard_and_delete_without_switching(self) -> None:
        self.resume()
        row = SessionRow("stored-paused", "Paused session", "", 1, 5, profile="night")
        picker = self.app.picker = SessionPicker([row], current=SID, profiles=("night",))
        lost = {"session_id": row.id, "admission_id": "lost", "execution_generation": 7}

        self.app._on_input(CTRL_D)
        self.assertEqual(self.client.calls, [])
        self.app._on_input(CTRL_D)
        self.app._on_input(CTRL_D)  # a press before Hermes answers must not confirm the discard
        ordinary = ("session.delete", {"session_id": row.id})
        self.assertEqual(self.client.calls, [ordinary])
        answer(self.app, self.client, error={"code": 4001, "message": "unknown_execution",
                                             "data": {"reason": "unknown_execution", "lost_turn": lost}})
        self.assertEqual(self.client.calls, [ordinary])
        for width, height in ((80, 24), (120, 40)):
            with self.subTest(width=width, height=height):
                shown = "\n".join(map(line_text, picker.lines(width, DEFAULT_THEME, height, 450)))
                self.assertIn("Ctrl+D to discard the lost turn and delete", shown)
        self.app._on_input(CTRL_D)
        self.app._on_input(CTRL_D)
        self.assertEqual(self.client.calls, [ordinary, ("session.delete", {
            "session_id": row.id, "discard_lost_turn": lost,
        })])
        self.assertEqual(picker.rows, [row])
        answer(self.app, self.client, {"deleted": row.id})
        self.assertEqual(picker.rows, [])
        self.assertEqual(self.app.sid, SID)

    def test_third_ctrl_d_names_two_queued_inputs_and_confirms_only_the_shown_batch(self) -> None:
        self.resume()
        row = SessionRow("stored-paused", "Paused session", "", 1, 5, profile="night")
        picker = self.app.picker = SessionPicker([row], current=SID, profiles=("night",))
        discard = {"session_id": row.id, "admission_id": "lost", "execution_generation": 7,
                   "queued_admission_ids": ["first", "second"]}
        self.app._on_input(CTRL_D)
        self.app._on_input(CTRL_D)
        ordinary = ("session.delete", {"session_id": row.id})
        answer(self.app, self.client, error={"code": 4001, "message": "unknown_execution",
                                             "data": {"reason": "unknown_execution", "lost_turn": discard}})
        self.assertEqual(self.client.calls, [ordinary])
        for width, height in ((80, 24), (120, 40)):
            with self.subTest(width=width, height=height):
                shown = "\n".join(map(line_text, picker.lines(width, DEFAULT_THEME, height, 450)))
                self.assertIn("Ctrl+D: discard lost turn and 2 queued inputs; delete", shown)
        self.app._on_input(CTRL_D)
        self.assertEqual(self.client.calls, [ordinary, ("session.delete", {
            "session_id": row.id, "discard_lost_turn": discard,
        })])
        self.assertEqual(picker.rows, [row])
        answer(self.app, self.client, {"deleted": row.id})
        self.assertEqual(picker.rows, [])
        self.assertEqual(self.app.sid, SID)

    def test_moving_away_and_back_drops_the_extra_delete_confirmation(self) -> None:
        for move_before_refusal in (True, False):
            with self.subTest(move_before_refusal=move_before_refusal):
                self.app, self.client = make_app()
                self.resume()
                row = SessionRow("stored-paused", "Paused session", "", 1, 5)
                other = SessionRow("other", "Other session", "", 1, 5)
                self.app.picker = SessionPicker([row, other], current=SID)
                self.app._on_input(CTRL_D)
                self.app._on_input(CTRL_D)
                if move_before_refusal:
                    self.app._on_input(Key(DOWN))
                    self.app._on_input(Key(UP))
                answer(self.app, self.client, error={"code": 4001, "message": "unknown_execution", "data": {
                    "reason": "unknown_execution",
                    "lost_turn": {"session_id": row.id, "admission_id": "lost", "execution_generation": 7},
                }})
                if not move_before_refusal:
                    self.app._on_input(Key(DOWN))
                    self.app._on_input(Key(UP))
                ordinary = ("session.delete", {"session_id": row.id})
                self.app._on_input(CTRL_D)
                self.assertEqual(self.client.calls, [ordinary])
                self.app._on_input(CTRL_D)
                self.assertEqual(self.client.calls, [ordinary, ordinary])

    def test_esc_or_enter_on_the_discard_offer_only_takes_it_back(self) -> None:
        # The offer is a confirmation like the first Ctrl+D: Esc must not close the picker and Enter must not
        # switch into the session the person was deleting; either key only takes the offer back.
        for key in (Key(ESCAPE), Key(ENTER)):
            with self.subTest(key=key.name):
                self.app, self.client = make_app()
                self.resume()
                row = SessionRow("stored-paused", "Paused session", "", 1, 5, profile="night")
                picker = self.app.picker = SessionPicker([row], current=SID, profiles=("night",))
                self.app._on_input(CTRL_D)
                self.app._on_input(CTRL_D)
                ordinary = ("session.delete", {"session_id": row.id})
                answer(self.app, self.client, error={"code": 4001, "message": "unknown_execution", "data": {
                    "reason": "unknown_execution",
                    "lost_turn": {"session_id": row.id, "admission_id": "lost", "execution_generation": 7},
                }})
                self.app._on_input(key)
                self.assertIs(self.app.picker, picker)
                self.assertEqual(self.client.calls, [ordinary])
                self.app._on_input(CTRL_D)
                self.assertEqual(self.client.calls, [ordinary], "a later Ctrl+D starts over at the first press")

    def test_delete_refusal_without_a_lost_admission_still_points_to_queue_recovery(self) -> None:
        self.resume()
        row = SessionRow("stored-paused", "Paused session", "", 1, 5)
        picker = self.app.picker = SessionPicker([row], current=SID)
        self.app._on_input(Key(CHAR, "d", ctrl=True))
        self.assertEqual(self.client.calls, [])
        self.app._on_input(Key(CHAR, "d", ctrl=True))
        self.assertEqual(self.client.calls, [("session.delete", {"session_id": row.id})])
        answer(self.app, self.client, error={"code": 4001, "message": "refused",
                                             "data": {"reason": "unknown_execution"}})
        self.assertIn("open this session and run /queue", picker.notes[row.id])
        self.assertEqual(picker.rows, [row])
        self.assertEqual(len(self.client.calls), 1)

    def test_model_switch_refusal_explains_the_lost_turn_without_retrying(self) -> None:
        self.resume(LOST)
        self.send("/model replacement-model")
        self.assertEqual([method for method, _ in self.client.calls], ["config.set"])
        answer(self.app, self.client, error={"code": 4001, "message": "refused",
                                             "data": {"reason": "unknown_execution"}})
        self.assertIn("Run /queue", notices(self.app)[-1])
        self.assertNotEqual(self.app.model, "replacement-model")
        self.assertEqual(len(self.client.calls), 1)
