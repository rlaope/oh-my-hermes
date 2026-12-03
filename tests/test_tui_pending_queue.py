"""Recovery of a queue Hermes persisted across a shared gateway restart."""

from __future__ import annotations

import unittest
from unittest.mock import Mock

from test_tui_modes import SID, answer, make_app, notices, type_text
from omh.tui.gateway import Event
from omh.tui.keys import CHAR, ENTER, Key
from omh.tui.session_picker import SessionPicker, SessionRow


LOST = {"admission_id": "lost", "status": "unknown", "execution_generation": 7, "text": "interrupted input"}
FOLLOWER = {"admission_id": "later", "status": "queued", "execution_generation": None, "text": "queued input"}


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
        self.resume(LOST, FOLLOWER)
        self.app.read_waiting_run = Mock()
        self.app._offer_resume_continue({})
        self.app.read_waiting_run.assert_not_called()
        self.assertIsNone(self.app.auto_continue)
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

    def test_delete_refusal_points_to_queue_recovery_instead_of_retrying(self) -> None:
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
