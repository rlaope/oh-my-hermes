"""Native enrollment changes only notification recovery, through real Hermes APIs."""
from __future__ import annotations

from datetime import datetime
import json
import os
import subprocess
import sys
from unittest import mock

from _cli_harness import run_cli
from omh.plugin_bundle.omh import card_contract, main_session, native_question_watch as watch, open_goals
import test_open_goals as goals

import _run_temp  # noqa: F401  (private temp directory for this run)

HOUR, kb = goals.HOUR, goals.kb
kbc, kbn = getattr(goals, "kbc", None), getattr(goals, "kbn", None)


class NativeQuestionWatchTests(goals.GoalCase):
    def native(self, *, platform="local", goal=True):
        self._opt_in_loop()  # the watch runs in the goals job, which only an opted-in profile makes
        self.person("hello")
        with kbc.connect_closing() as conn:
            tid = kb.create_task(conn, title="Native goal", body="Find the answer", goal_mode=goal, assignee="default")
            kbn.add_notify_sub(conn, task_id=tid, platform=platform, chat_id="chat-1", delivery_mode="wake")
            kb.block_task(conn, tid, reason="Which source?", kind="needs_input")
        return tid

    def enroll(self, tid):
        return watch.control(self.home, "enable", task=tid, chat="chat-1", confirm=True)

    def retry(self):
        self.look()
        return self.look(HOUR)

    def test_a_leftover_script_does_not_enable_question_recovery(self):
        tid = self.native()
        self.assertTrue(open_goals._cron(action="remove", job_id=open_goals._loop())["success"])
        self.assertTrue((self.home / "scripts" / open_goals._FILE).is_file())
        with self.assertRaisesRegex(ValueError, "active omh-goals"):
            self.enroll(tid)
        self.assertFalse(watch.control(self.home, "status")["enabled"])

    def test_native_claim_waits_and_retries_once_without_adoption_or_task_mutation(self):
        tid = self.native()
        self.assertEqual(self.fetched(), [tid])
        self.retry()
        self.assertEqual(self.fetched(), [])
        with kbc.connect_closing() as conn:
            runs_before = [tuple(row) for row in conn.execute("SELECT * FROM task_runs WHERE task_id = ?", (tid,))]
        self.enroll(tid)
        self.look()
        self.look(open_goals._EVERY - 1)
        self.assertEqual(self.fetched(), [])
        self.assertIn("retry queued", self.look(1))
        self.assertEqual(self.fetched(), [tid])
        self.retry()
        self.assertEqual(self.fetched(), [])
        with kbc.connect_closing() as conn:
            card = kb.get_task(conn, tid)
            self.assertEqual((card.status, card.body, card.goal_mode), ("blocked", "Find the answer", True))
            self.assertFalse(card_contract.goal(conn, tid, card.body))
            self.assertEqual([tuple(row) for row in conn.execute("SELECT * FROM task_runs WHERE task_id = ?", (tid,))], runs_before)

    def test_generated_job_recovers_in_fresh_process_then_acknowledgment_stops_it(self):
        self.clock.now = datetime.now().timestamp() - HOUR
        tid = self.native()
        self.enroll(tid)
        self.fetched()
        self.look()
        script = self.home / "scripts" / open_goals._FILE
        # The fixture clock is in the past, so the child sees a complete grace interval.
        with mock.patch("time.time", wraps=datetime.now().timestamp):
            result = subprocess.run([sys.executable, "-B", str(script)], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("retry queued", result.stdout)
        self.assertEqual(self.fetched(), [tid])
        self.assertIn("Which source?", self.wake(tid)["message"])
        self.retry()
        self.assertEqual(self.fetched(), [])

    def test_disable_preserves_subscription_and_does_not_rearm_spent_retry(self):
        tid = self.native()
        self.enroll(tid)
        self.fetched()
        self.retry()
        self.fetched()
        with kbc.connect_closing() as conn:
            before = kbn.list_notify_subs(conn, tid)
        self.assertFalse(watch.control(self.home, "disable")["enabled"])
        self.retry()
        self.enroll(tid)
        self.retry()
        with kbc.connect_closing() as conn:
            self.assertEqual(before, kbn.list_notify_subs(conn, tid))

    def test_changed_owner_muted_or_answered_event_cannot_be_recovered(self):
        for mode in ("owner", "mute", "delivered", "answer", "inflight", "profile"):
            with self.subTest(mode=mode):
                watch.control(self.home, "disable")
                tid = self.native()
                self.enroll(tid)
                self.fetched()
                self.look()
                with kbc.connect_closing() as conn:
                    sub = kbn.list_notify_subs(conn, tid)[0]
                    event = sub["last_event_id"]
                    if mode == "owner":
                        kbn.add_notify_sub(conn, task_id=tid, platform="local", chat_id="chat-1", user_id="new-owner", delivery_mode="wake")
                    if mode == "mute":
                        kbn.advance_notify_cursor(conn, task_id=tid, platform="local", chat_id="chat-1", new_cursor=open_goals._MUTE)
                if mode in ("delivered", "answer", "inflight"):
                    value = {"delivered": event, "answer": -event, "inflight": event - main_session._BEGUN}[mode]
                    main_session._mark({main_session._chat_key(("local", "chat-1", ""), "default", tid): value})
                with mock.patch.dict(os.environ, {"HERMES_PROFILE": "other" if mode == "profile" else "default"}):
                    self.retry()
                self.assertEqual(self.fetched(), [])

    def test_lost_delivery_ledger_does_not_rearm_observed_event(self):
        tid = self.native()
        self.enroll(tid)
        self.fetched()
        self.retry()
        self.fetched()
        main_session.told_path().unlink()
        self.enroll(tid)
        self.retry()
        self.assertEqual(self.fetched(), [])

    def test_named_profile_works_and_other_profile_cannot_retry(self):
        with mock.patch.dict(os.environ, {"HERMES_PROFILE": "work"}):
            tid = self.native()
            watch.control(self.home, "enable", task=tid, chat="chat-1", profile="work", confirm=True)
            self.fetched()
            self.look()
        self.assertNotIn("retry queued", self.look(HOUR))
        with mock.patch.dict(os.environ, {"HERMES_PROFILE": "work"}):
            self.assertIn("retry queued", self.look())

    def test_non_question_pause_and_malformed_state_do_not_move_cursor(self):
        tid = self.native()
        self.enroll(tid)
        self.fetched()
        self.look()
        with kbc.connect_closing() as conn:
            conn.execute("UPDATE tasks SET block_kind = 'approval' WHERE id = ?", (tid,))
            conn.commit()
        self.assertNotIn("retry queued", self.look(HOUR))
        self.assertEqual(self.fetched(), [])
        source = self.home / "runtime" / watch.FILE
        for text in ("{", "x" * 8193):
            source.write_text(text)
            self.assertIn("native question watch: unavailable", self.look())
            self.assertEqual(self.fetched(), [])
            self.assertFalse(watch.control(self.home, "disable")["enabled"])

    def test_deleted_board_is_not_recreated_and_old_schema_does_not_interrupt_job(self):
        tid = self.native()
        self.enroll(tid)
        record = watch.read(self.home)
        from pathlib import Path
        db = Path(record["binding"]["board_path"])
        saved = db.with_suffix(".saved")
        db.rename(saved)
        self.assertEqual(watch.reconcile(self.home, self.clock.now), [])
        self.assertFalse(db.exists())
        saved.rename(db)
        with kbc.connect_closing() as conn:
            conn.execute("ALTER TABLE kanban_notify_subs RENAME COLUMN delivery_metadata TO old_delivery_metadata")
            conn.commit()
        self.assertEqual(main_session._safe(watch.reconcile, self.home, self.clock.now, failed="unavailable"), "unavailable")
        self.assertNotIn("retry queued", self.look())
        self.assertFalse(watch.control(self.home, "disable")["enabled"])

    def test_board_alias_cannot_bypass_a_delivered_receipt(self):
        tid = self.native()
        self.fetched()
        self.assertIn("Which source?", self.wake(tid)["message"])
        for board in ("", " default ", "default "):
            with self.assertRaises(ValueError):
                watch.control(self.home, "enable", board=board, task=tid, chat="chat-1", confirm=True)
        self.assertFalse(watch.control(self.home, "status")["enabled"])
        self.enroll(tid)
        self.retry()
        self.assertEqual(self.fetched(), [])

    def test_new_question_gets_its_own_grace_and_retry(self):
        tid = self.native()
        self.enroll(tid)
        self.fetched()
        self.retry()
        self.fetched()
        with kbc.connect_closing() as conn:
            kb.unblock_task(conn, tid)
            kb.block_task(conn, tid, reason="Which account?", kind="needs_input")
        self.assertEqual(self.fetched(), [tid])
        self.look()
        self.assertEqual(self.fetched(), [])
        self.assertIn("retry queued", self.look(HOUR))
        self.assertEqual(self.fetched(), [tid])

    def test_enrollment_is_explicit_and_cannot_silently_replace_another_task(self):
        tid = self.native()
        with self.assertRaises(ValueError):
            watch.control(self.home, "enable", task=tid, chat="chat-1")
        with self.assertRaises(ValueError):
            watch.control(self.home, "enable", task=tid, chat="wrong", confirm=True)
        self.enroll(tid)
        with self.assertRaises(ValueError):
            self.enroll(self.native())
        state = watch.control(self.home, "status")
        self.assertEqual(state["watch"]["task"], tid)
        watch.control(self.home, "disable")
        for invalid in (self.native(goal=False), self.native(platform="discord")):
            with self.assertRaises(ValueError):
                self.enroll(invalid)

    def test_operator_cli_and_profile_copy_are_scoped(self):
        tid = self.native()
        base = ["--hermes-home", str(self.home), "goal", "question-watch"]
        status, raw, err = run_cli([*base, "enable", "--task", tid, "--chat", "chat-1", "--confirm"])
        self.assertEqual(status, 0, err)
        self.assertTrue(json.loads(raw)["enabled"])
        source = self.home / "runtime" / watch.FILE
        text = source.read_text()
        self.assertNotIn("Which source?", text)
        clone = self.home / "other"
        (clone / "runtime").mkdir(parents=True)
        (clone / "runtime" / watch.FILE).write_text(text)
        with self.assertRaises(ValueError):
            watch.read(clone)
        status, raw, err = run_cli([*base, "disable"])
        self.assertEqual(status, 0, err)
        self.assertFalse(json.loads(raw)["enabled"])
