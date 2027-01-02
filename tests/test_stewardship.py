"""`stewardship: on`: each kind of trouble files one card, its owner is woken with the report and answers it once."""

from __future__ import annotations

from datetime import datetime
import json
import os
import sqlite3
import unittest
from unittest import mock

from omh.plugin_bundle.omh import card_contract, kanban_lifecycle, main_session, open_goals, stewardship
import test_cron_repair as cron
import test_open_goals as goals

import _run_temp  # noqa: F401  (private temp directory for this run)

try:
    from hermes_cli import kanban_db as kb, kanban_db_connect as kbc, kanban_db_notify as notify
except ImportError:
    kb = None

BOT, PARENT = "bot-chat-1", "local-parent-1"


class StewardshipCase(goals.GoalCase):
    def setUp(self) -> None:
        super().setUp()
        cron.schedule(self)
        config = self.home / "config.yaml"
        config.write_text(f"{config.read_text(encoding='utf-8')}        stewardship: on\n", encoding="utf-8")
        db = sqlite3.connect(self.home / "state.db")
        with db:
            db.execute("DROP TABLE IF EXISTS sessions")
            db.execute("DROP TABLE IF EXISTS messages")
            db.execute("DROP TABLE IF EXISTS state_meta")
            db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, title TEXT, session_key TEXT, origin_json TEXT, "
                       "parent_session_id TEXT, started_at REAL, ended_at REAL, last_activity_at REAL, archived INT DEFAULT 0, hidden INT DEFAULT 0)")
            db.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, tool_calls TEXT)")
            db.execute("CREATE TABLE state_meta (key TEXT PRIMARY KEY, value TEXT)")
        db.close()
        self.session(BOT, "desktop", title="Bot Chat", idle=100)

    ran = cron.ran
    turn_on = cron.turn_on

    def sql(self, sql: str, *args) -> None:
        db = sqlite3.connect(self.home / "state.db")
        with db:
            db.execute(sql, args)
        db.close()

    def session(self, sid: str, source: str, *, title: str = "", idle: float = 0, age: float = 0, parent: str = "", local: bool = True) -> None:
        now = self.clock.now
        origin = json.dumps({"platform": "local" if local else "telegram", "chat_id": sid, "chat_type": "dm"})
        self.sql("INSERT INTO sessions (id, source, title, session_key, origin_json, parent_session_id, started_at, last_activity_at) "
                 "VALUES (?,?,?,?,?,?,?,?)", sid, source, title, f"agent:main:local:dm:{sid}", origin, parent, now - max(age, idle), now - idle)

    def filed(self, kind: str) -> list:
        with kbc.connect_closing() as conn:
            return conn.execute("SELECT * FROM tasks WHERE idempotency_key LIKE ? ORDER BY rowid", (kind + "%",)).fetchall()


@unittest.skipIf(kb is None, "Hermes is not installed")
class StewardshipTests(StewardshipCase):
    def one_report_answered(self, kind: str, owner: str) -> None:
        """One card for its owner; the worker's report wakes it, its answer is kept, and another look adds nothing."""
        self.look()
        [card] = self.filed(kind)
        self.assertEqual(card_contract.read(card["body"])[0], "")
        with kbc.connect_closing() as conn:
            [sub] = notify.list_notify_subs(conn, card["id"])
            self.assertEqual((sub["chat_id"], sub["delivery_mode"]), (owner, "wake"))
            self.assertTrue(kb.complete_task(conn, card["id"], summary="the token expired; sign in again"))
        context = stewardship.brief(self.home, "turn-s", f"[kanban] {card['id']} completed")["context"]
        self.assertIn("the token expired", context)
        main_session.answered(turn_id="turn-s", session_id=owner, assistant_response="Ack: token expired.\nDecision: ask Danilo.")
        with kbc.connect_closing() as conn:
            [comment] = kb.list_comments(conn, card["id"])
        self.assertEqual((comment.author, comment.body.splitlines()[1]), (f"owner:{owner}", "Decision: ask Danilo."))
        before = len(self.filed(""))
        self.look(60)
        self.assertEqual(len(self.filed("")), before, "the repeat tick files nothing")
        self.look(7200)
        with kbc.connect_closing() as conn:
            self.assertEqual(len(notify.list_notify_subs(conn, card["id"])), 1, "an answered report goes nowhere else")

    def test_a_struggling_subagent_reaches_its_parent_once(self) -> None:
        self.session(PARENT, "local")
        self.session("sub-1", "subagent", age=3000, idle=1200, parent=PARENT)
        self.session("sub-busy", "subagent", age=3000, idle=10, parent=PARENT)
        self.one_report_answered("omh-steward:subagent:", PARENT)

    def test_a_looping_subagent_counts_and_a_dead_parent_falls_to_the_main_bot(self) -> None:
        self.session("sub-1", "subagent", age=3000, parent="gone")
        call = json.dumps([{"function": {"name": "terminal", "arguments": "{}"}}])
        for _ in range(4):
            self.sql("INSERT INTO messages (session_id, role, content, tool_calls) VALUES ('sub-1', 'assistant', '', ?)", call)
        self.one_report_answered("omh-steward:subagent:sub-1:loop", BOT)

    def test_an_idle_goal_reaches_its_bot_once_and_personal_chats_are_left_alone(self) -> None:
        for sid, local in (("local-goal", True), ("tg-goal", False)):
            self.session(sid, "local" if local else "telegram", idle=3600, local=local)
            self.sql("INSERT INTO state_meta VALUES (?, ?)", f"goal:{sid}",
                     json.dumps({"goal": "ship it", "status": "paused", "paused_reason": "judged unachievable: no key"}))
        self.one_report_answered("omh-steward:goal:local-goal", BOT)
        self.assertEqual(len(self.filed("omh-steward:goal:")), 1)

    def test_a_failing_job_reaches_the_main_bot_once(self) -> None:
        self.ran(False)
        self.ran(False)
        self.one_report_answered("omh-steward:cron:", BOT)

    def test_a_failing_job_routes_to_its_delivery_bot_and_refuses_subagent_stop(self) -> None:
        from cron import jobs
        resp = self.home / "profiles" / "resp"
        resp.mkdir(parents=True)
        db = sqlite3.connect(resp / "state.db")
        with db:
            db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, title TEXT, session_key TEXT, origin_json TEXT, last_activity_at REAL)")
            db.execute("INSERT INTO sessions VALUES (?, 'desktop', 'Bot Chat', ?, ?, ?)",
                       ("resp-bot-1", "agent:main:local:dm:resp-bot-1", json.dumps({"platform": "local", "chat_id": "resp-bot-1"}), self.clock.now))
        db.close()
        jobs.update_job(self.job, {"deliver": "bot-chat:resp"})
        self.ran(False)
        self.ran(False)
        self.one_report_answered("omh-steward:cron:", "resp-bot-1")
        [card] = self.filed("omh-steward:cron:")
        with goals.mock.patch.dict(goals.os.environ, {"HERMES_KANBAN_TASK": card["id"]}):
            self.assertEqual(main_session.before_tool({"tool_name": "delegate_task", "hermes_home": str(self.home)}, {"action": "stop"})["action"], "block")

    def test_a_recurring_omh_failure_reaches_the_main_bot_once(self) -> None:
        (self.home / "logs").mkdir(exist_ok=True)
        stamp = datetime.fromtimestamp(self.clock.now).strftime("%Y-%m-%d %H:%M:%S,000")
        (self.home / "logs" / "errors.log").write_text(
            "".join(f"{stamp} WARNING agent.context: Context engine 'omh' not found {n}\n" for n in range(3)), encoding="utf-8")
        self.one_report_answered("omh-steward:omh:", BOT)

    def test_an_unanswered_report_goes_to_the_main_bot(self) -> None:
        self.session(PARENT, "local")
        self.session("sub-1", "subagent", age=3000, idle=1200, parent=PARENT)
        self.look()
        [card] = self.filed("omh-steward:subagent:")
        with kbc.connect_closing() as conn:
            kb.complete_task(conn, card["id"], summary="stuck on a lock")
        self.clock.now = card["created_at"] + 8000
        self.assertIn("sent to the main bot", self.look())
        self.assertNotIn("sent to the main bot", self.look())

    def test_parked_card_retries_wake_registration_before_release(self) -> None:
        self.session(PARENT, "local")
        self.session("sub-1", "subagent", age=3000, idle=1200, parent=PARENT)
        with goals.mock.patch.object(notify, "add_notify_sub", side_effect=RuntimeError("transient")):
            self.look()
        [card] = self.filed("omh-steward:subagent:")
        self.assertEqual(card["status"], "blocked", "unregistered card stays non-dispatchable")
        self.assertIn("wake registered and released", self.look(60))
        [card] = self.filed("omh-steward:subagent:")
        self.assertEqual(card["status"], "ready")
        with kbc.connect_closing() as conn:
            [sub] = notify.list_notify_subs(conn, card["id"])
        self.assertEqual((sub["chat_id"], sub["delivery_mode"]), (PARENT, "wake"))

    def test_routed_cli_parent_wake_briefs_and_records_answer_before_free_chat_filter(self) -> None:
        from gateway import session_context
        from hermes_cli import plugin_session

        self.session(PARENT, "cli", title="Work")
        self.session("sub-1", "subagent", age=3000, idle=1200, parent=PARENT)
        self.look()
        [card] = self.filed("omh-steward:subagent:")
        with kbc.connect_closing() as conn:
            kb.complete_task(conn, card["id"], summary="waiting on a lock")
        env = {"HERMES_SESSION_PLATFORM": "local", "HERMES_SESSION_CHAT_ID": PARENT, "HERMES_SESSION_THREAD_ID": ""}
        with (
            goals.mock.patch.object(session_context, "bound_session_env", side_effect=lambda k: env.get(k, "")),
            goals.mock.patch.object(plugin_session, "session_source", return_value="cli"),
            goals.mock.patch.object(plugin_session, "turn_origin", return_value="kanban_wake"),
            goals.mock.patch.object(plugin_session, "in_delegated_child", return_value=False),
            goals.mock.patch.object(plugin_session, "fork_origin", return_value=""),
        ):
            opened = main_session.open_turn(
                hermes_home=str(self.home), turn_id="turn-work", session_id=PARENT,
                user_message=f"[kanban] Task {card['id']} done.\nTitle: Struggling subagent",
            )
        self.assertIn("waiting on a lock", (opened or {}).get("context", ""))
        main_session.answered(turn_id="turn-work", session_id=PARENT, assistant_response="Ack: lock held.\nDecision: escalate.")
        with kbc.connect_closing() as conn:
            [comment] = kb.list_comments(conn, card["id"])
        self.assertEqual(comment.author, f"owner:{PARENT}")

    def test_failure_deliver_overrides_deliver_and_falls_back_to_main_bot(self) -> None:
        from cron import jobs

        for prof, cid in (("normal", "norm-bot"), ("failure", "fail-bot")):
            pdir = self.home / "profiles" / prof
            pdir.mkdir(parents=True)
            db = sqlite3.connect(pdir / "state.db")
            with db:
                db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, title TEXT, session_key TEXT, origin_json TEXT, last_activity_at REAL)")
                db.execute("INSERT INTO sessions VALUES (?, 'desktop', 'Bot Chat', ?, ?, ?)",
                           (cid, f"agent:main:local:dm:{cid}", json.dumps({"platform": "local", "chat_id": cid}), self.clock.now))
            db.close()
        jobs.update_job(self.job, {"deliver": "bot-chat:normal", "failure_deliver": "bot-chat:failure"})
        self.ran(False)
        self.ran(False)
        self.one_report_answered("omh-steward:cron:", "fail-bot")
        # Structural opt-out `failure_deliver: local` falls back to main bot, not `normal`
        jobs.update_job(self.job, {"deliver": "bot-chat:normal", "failure_deliver": "local"})
        self.ran(True)
        self.ran(False)
        self.ran(False)
        self.look()
        cards = self.filed("omh-steward:cron:")
        with kbc.connect_closing() as conn:
            [sub] = notify.list_notify_subs(conn, cards[-1]["id"])
        self.assertEqual(sub["chat_id"], BOT)

    def test_canonical_bot_chat_ignores_archived_numbered_sibling_and_follows_head(self) -> None:
        self.sql("INSERT INTO sessions (id, source, title, session_key, origin_json, started_at, last_activity_at, archived, hidden) "
                 "VALUES (?, 'desktop', 'Bot Chat #2', ?, ?, ?, ?, 1, 0)",
                 "archived-2", "agent:main:local:dm:archived-2",
                 json.dumps({"platform": "local", "chat_id": "archived-2"}), self.clock.now, self.clock.now + 500)
        self.assertEqual(stewardship.bot(self.home), ("default", BOT))
        # Compression head child of canonical Bot Chat wins
        self.sql("INSERT INTO sessions (id, source, title, session_key, origin_json, parent_session_id, started_at, last_activity_at, archived, hidden) "
                 "VALUES (?, 'desktop', 'Bot Chat #3', ?, ?, ?, ?, ?, 0, 0)",
                 "head-3", "agent:main:local:dm:head-3",
                 json.dumps({"platform": "local", "chat_id": "head-3"}), BOT, self.clock.now, self.clock.now + 600)
        self.assertEqual(stewardship.bot(self.home), ("default", "head-3"))

    def test_brief_extracts_header_only_and_rejects_empty_or_error_replies(self) -> None:
        self.session(PARENT, "local")
        self.session("sub-a", "subagent", age=3000, idle=1200, parent=PARENT)
        self.session("sub-b", "subagent", age=3000, idle=1200, parent=PARENT)
        self.look()
        card_a, card_b = self.filed("omh-steward:subagent:")
        with kbc.connect_closing() as conn:
            kb.complete_task(conn, card_a["id"], summary=f"blocked by sibling {card_b['id']}")
        msg = f"[kanban] Task {card_a['id']} done.\nSummary: blocked by sibling {card_b['id']}"
        ctx = stewardship.brief(self.home, "turn-err", msg)
        self.assertIn(card_a["id"], ctx["context"])
        self.assertNotIn(f"({card_b['id']})", ctx["context"], "a sibling named in the summary is not briefed as a report")
        # Error reply must NOT count as ack or suppress fallback
        main_session.answered(turn_id="turn-err", session_id=PARENT, assistant_response="I could not complete the request.")
        with kbc.connect_closing() as conn:
            self.assertEqual(kb.list_comments(conn, card_a["id"]), [])
            self.assertEqual(kb.list_comments(conn, card_b["id"]), [])
        self.clock.now = card_a["created_at"] + 8000
        self.assertIn("sent to the main bot", self.look())

    def test_deleted_cron_job_does_not_escalate_to_main_bot(self) -> None:
        from cron import jobs

        resp = self.home / "profiles" / "resp"
        resp.mkdir(parents=True)
        db = sqlite3.connect(resp / "state.db")
        with db:
            db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, title TEXT, session_key TEXT, origin_json TEXT, last_activity_at REAL)")
            db.execute("INSERT INTO sessions VALUES (?, 'desktop', 'Bot Chat', ?, ?, ?)",
                       ("resp-bot-2", "agent:main:local:dm:resp-bot-2", json.dumps({"platform": "local", "chat_id": "resp-bot-2"}), self.clock.now))
        db.close()
        jobs.update_job(self.job, {"deliver": "bot-chat:resp"})
        self.ran(False)
        self.ran(False)
        self.look()
        [card] = self.filed("omh-steward:cron:")
        with kbc.connect_closing() as conn:
            kb.complete_task(conn, card["id"], summary="missing key")
        jobs.remove_job(self.job)
        self.clock.now = card["created_at"] + 8000
        self.assertNotIn("sent to the main bot", self.look())

    def test_recurring_omh_failure_files_fresh_episode_after_quiet_days(self) -> None:
        (self.home / "logs").mkdir(exist_ok=True)
        log_path = self.home / "logs" / "errors.log"
        t1 = self.clock.now
        stamp1 = datetime.fromtimestamp(t1).strftime("%Y-%m-%d %H:%M:%S,000")
        log_path.write_text(
            "".join(f"{stamp1} WARNING agent.context: Context engine 'omh' not found {n}\n" for n in range(3)),
            encoding="utf-8",
        )
        self.one_report_answered("omh-steward:omh:", BOT)
        # 3 quiet days later -> new episode files a fresh card, then repeat tick adds nothing
        self.clock.now = t1 + 3 * 86400
        stamp2 = datetime.fromtimestamp(self.clock.now).strftime("%Y-%m-%d %H:%M:%S,000")
        log_path.write_text(
            log_path.read_text(encoding="utf-8")
            + "".join(f"{stamp2} WARNING agent.context: Context engine 'omh' not found {n}\n" for n in range(3)),
            encoding="utf-8",
        )
        self.look()
        self.assertEqual(len(self.filed("omh-steward:omh:")), 2)
        self.look(60)
        self.assertEqual(len(self.filed("omh-steward:omh:")), 2)

    def test_guard_refuses_flags_other_programs_and_patch_bodies(self) -> None:
        card = {"idempotency_key": "omh-steward:x", "workspace_path": str(self.home)}
        report = stewardship.report_name("omh-steward:x")
        def blocked(name, **args):
            return stewardship.diagnosis_tool_block(self.home, "t_00000001", card, name, args)
        for command in ("hermes doctor --fix", "rg --pre cat needle f", "date 010100002030", "git -c core.pager=x log",
                        "/tmp/hermes status", "omh coding verify-task --task-id t_00000002",
                        "omh coding verify-task --task-id t_00000001 --workdir /tmp"):
            self.assertTrue(blocked("terminal", command=command), command)
        self.assertIsNone(blocked("terminal", command="omh coding verify-task --board default --task-id t_00000001"))
        self.assertTrue(blocked("patch", path=report, mode="patch", patch="*** Update File: /etc/hosts"))
        self.assertIsNone(blocked("patch", path=report, old_string="a", new_string="b"))
        self.assertFalse(stewardship._valid_answer("Ack:\nDecision: investigate."))

    def test_an_unreadable_card_stays_guarded(self) -> None:
        env = {"HERMES_KANBAN_TASK": "t_00000001", "HERMES_KANBAN_WORKSPACE": str(self.home / stewardship.BY)}
        with mock.patch.dict(os.environ, env), mock.patch.object(open_goals, "_card", return_value=None):
            got = open_goals.before_tool({"tool_name": "write_file", "hermes_home": str(self.home)}, {"path": "x"})
        self.assertEqual((got or {}).get("action"), "block")

    def test_a_personal_local_goal_is_left_alone(self) -> None:
        self.session("mourning", "desktop", idle=3600)
        self.sql("INSERT INTO state_meta VALUES (?, ?)", "goal:mourning",
                 json.dumps({"goal": "Help me grieve my father's death", "status": "active"}))
        self.look()
        self.assertEqual(self.filed("omh-steward:goal:"), [])

    def test_rotation_neither_hides_nor_refiles_an_episode(self) -> None:
        logs = self.home / "logs"
        logs.mkdir(exist_ok=True)

        def lines(at: float, count: int) -> str:
            stamp = datetime.fromtimestamp(at).strftime("%Y-%m-%d %H:%M:%S,000")
            return f"{stamp} WARNING agent.context: Context engine 'omh' not found 1\n" * count

        start = self.clock.now
        (logs / "errors.log.1").write_text(lines(start - 3600, 2), encoding="utf-8")
        (logs / "errors.log").write_text(lines(start, 1), encoding="utf-8")
        self.look()
        self.assertEqual(len(self.filed("omh-steward:omh:")), 1)
        with kbc.connect_closing() as conn:
            kb.complete_task(conn, self.filed("omh-steward:omh:")[0]["id"], summary="cause found")
        (logs / "errors.log.1").unlink()  # the first lines rotate away
        (logs / "errors.log").write_text(lines(start, 3), encoding="utf-8")
        self.look(60)
        self.assertEqual(len(self.filed("omh-steward:omh:")), 1)

    def test_quiet_hours_hold_everything_but_a_live_parent(self) -> None:
        config = self.home / "config.yaml"
        at = datetime.fromtimestamp(self.clock.now)
        window = f"{at.hour:02d}:00-{(at.hour + 2) % 24:02d}:00"
        config.write_text(f'{config.read_text(encoding="utf-8")}        stewardship_quiet: "{window}"\n', encoding="utf-8")
        self.assertTrue(stewardship.quiet(self.home, self.clock.now))
        self.session("stuck", "desktop", idle=3600)
        self.sql("INSERT INTO state_meta VALUES (?, ?)", "goal:stuck", json.dumps({"goal": "ship it", "status": "active"}))
        self.session(PARENT, "local")
        self.session("sub-1", "subagent", age=3000, idle=1200, parent=PARENT)
        self.look()
        self.assertEqual(len(self.filed("omh-steward:subagent:")), 1)
        self.assertEqual(len(self.filed("")), 1)

    def test_one_failure_logged_in_two_wordings_files_one_card(self) -> None:
        (self.home / "logs").mkdir(exist_ok=True)
        stamp = datetime.fromtimestamp(self.clock.now).strftime("%Y-%m-%d %H:%M:%S,000")
        (self.home / "logs" / "errors.log").write_text(
            f"{stamp} WARNING plugins.context_engine: Context engine 'omh' has no instance\n"
            f"{stamp} WARNING run_agent: Context engine 'omh' not found\n" * 3, encoding="utf-8")
        self.look()
        self.assertEqual(len(self.filed("omh-steward:omh:")), 1)

    def test_a_parked_card_of_a_paused_job_is_not_released(self) -> None:
        with kbc.connect_closing() as conn:
            task = kb.create_task(conn, title="parked", body="", idempotency_key="omh-steward:cron:gone:run1",
                                  initial_status="blocked")
            self.assertEqual(stewardship.recover_parked(conn, self.home), [])
            self.assertEqual(kb.get_task(conn, task).status, "blocked")

    def test_the_diagnosis_card_can_be_verified(self) -> None:
        self.session("stuck", "desktop", idle=3600)
        self.sql("INSERT INTO state_meta VALUES (?, ?)", "goal:stuck", json.dumps({"goal": "ship it", "status": "active"}))
        self.look()
        [card] = self.filed("omh-steward:goal:")
        (stewardship.folder(self.home) / stewardship.report_name(card["idempotency_key"])).write_text("cause", encoding="utf-8")
        with kbc.connect_closing() as conn:
            kb.claim_task(conn, card["id"])
        out = kanban_lifecycle.verify_kanban_task(omh_home=self.home / "omh", board="default", task_id=card["id"],
                                                  hermes_home=self.home)
        self.assertTrue(out.get("ok") or out.get("passed") or out.get("status") == "passed", out)
        allowed, code, detail = kanban_lifecycle.evaluate_completion_gate(
            omh_home=self.home / "omh", hermes_home=self.home, board="default", task_id=card["id"], tool_name="kanban_complete")
        self.assertTrue(allowed, (code, detail))
        self.assertFalse((stewardship.folder(self.home) / ".git").exists())

    def test_idle_gui_session_with_active_goal_is_reported(self) -> None:
        self.session("gui-goal", "gui", idle=3600, local=True)
        self.sql("INSERT INTO state_meta VALUES (?, ?)", "goal:gui-goal",
                 json.dumps({"goal": "finish release", "status": "active"}))
        self.one_report_answered("omh-steward:goal:gui-goal", BOT)


if __name__ == "__main__":
    unittest.main()
