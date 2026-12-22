"""Admission and control of an explicit persistent request on a Hermes messaging gateway."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import persistent_gateway as pg  # noqa: E402
from omh.plugin_bundle.omh.hooks import gateway_hooks  # noqa: E402


class GatewayPersistent(unittest.TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.addCleanup(pg._pending.clear)
        self.source = NS(platform=NS(value="telegram"), user_id="21", chat_id="21", chat_type="dm")
        self.raw = NS(from_user=NS(id=21, is_bot=False))
        self.event = NS(source=self.source, raw_message=self.raw, message_id="1", allow_gateway_control=True,
                        message_type=NS(value="command"))
        self.gateway = NS(_hm_quick_command=Mock(return_value=("unused", None)),
                          _is_user_authorized_for_source=Mock(return_value=True),
                          _check_slash_access=Mock(return_value=None),
                          _resolve_profile_home_for_source=Mock(return_value=self.home),
                          _session_key_for_source=Mock(return_value="profile:chat"),
                          _goal_max_turns_from_config=Mock(return_value=250))
        self.rows = {}
        self.db = NS(lineage=NS(tip=Mock(return_value="tip")), state_meta=self.rows)
        self.store = NS(resolve_session_id_for_key=Mock(return_value=("initial", self.db)),
                        _persistence_for_key=Mock(return_value=self.db))
        owned = patch.object(pg, "_owned", return_value=True)
        self.owner = owned.start()
        self.addCleanup(owned.stop)
        self.goal = dict(goal="[OMH Persistent] Check the build", status="paused", max_turns=12, turns_used=8)

    def route(self, text):
        self.event.text = self.raw.text = text
        result = pg.route(self.event, self.gateway, self.store)
        if result:
            self.assertEqual(result["action"], "rewrite")
            return result["text"]
        return None

    def invoke(self, route, **changes):
        self.assertRegex(route, r"^/persistent admit [a-f0-9]{32}$")
        context = dict(source=self.source, session_key="profile:chat", platform=self.source.platform.value)
        return pg.command(route.removeprefix("/persistent "), **{**context, **changes})

    def settings(self, **values):
        (self.home / "config.yaml").write_text("plugins:\n  entries:\n    omh:\n      settings:\n" + "".join(
            f"        {key}: {value}\n" for key, value in values.items()), encoding="utf-8")

    def test_discord_and_telegram_hold_until_the_original_sender_passes_native_auth(self):
        self.store.resolve_session_id_for_key.return_value = None
        run = self.enterContext(patch.object(pg.persistent_chat, "execute", return_value="ready"))
        route = self.route("/persistent start clear all tests")
        run.assert_not_called()
        self.assertNotIn("clear all tests", route)
        self.assertEqual(self.invoke(route), "ready")
        self.assertEqual(run.call_args.args[3:], ("start", "clear all tests"))
        self.assertRegex(run.call_args.args[2], "^[a-f0-9]{64}$")
        self.assertIn("No change confirmed", self.invoke(route))
        run.assert_called_once()
        self.source.platform.value = "discord"
        option = {"name": "args", "type": 3, "value": "background Fix it"}
        self.event.raw_message = NS(user=NS(id=21, bot=False), id=713,
                                    data={"name": "persistent", "options": [option]})
        self.event.message_id = None
        self.assertEqual(self.invoke(self.route("/persistent background Fix it")), "ready")
        self.assertEqual(run.call_args.args[3:], ("background", "Fix it"))
        self.assertEqual({c.args[1] for c in self.gateway._check_slash_access.call_args_list},
                         {"persistent", "goal", "kanban"})
        self.store.resolve_session_id_for_key.assert_called_with("profile:chat")
        option["value"] = "status"
        self.assertEqual(self.route("/persistent start Fix it"), "/persistent scope")
        self.event.raw_message.data["name"] = "ask"
        self.assertEqual(self.route("/persistent start Fix it"), "/persistent scope")

    def test_grants_are_single_use_short_lived_and_rechecked_after_native_admission(self):
        run = self.enterContext(patch.object(pg.persistent_chat, "execute"))
        for change in ({"platform": "discord"}, {"session_key": "other"},
                       {"source": NS(**vars(self.source))}):
            ticket = self.route("/persistent start X")
            self.assertIn("No change confirmed", self.invoke(ticket, **change))
            self.assertIn("No change confirmed", self.invoke(ticket))
        with patch.object(pg.time, "monotonic", return_value=1):
            ticket = self.route("/persistent start X")
        with patch.object(pg.time, "monotonic", return_value=33):
            self.assertIn("No change confirmed", self.invoke(ticket))
        for attr, value in (("_is_user_authorized_for_source", False), ("_session_key_for_source", "other"),
                            ("_resolve_profile_home_for_source", self.home / "other"),
                            ("_check_slash_access", "denied")):
            ticket = self.route("/persistent start X")
            with patch.object(self.gateway, attr, return_value=value):
                self.assertIn("requires access", self.invoke(ticket))
        ticket = self.route("/persistent start X")
        with patch.object(self.source, "user_id", "987"):
            self.assertIn("requires access", self.invoke(ticket))
        ticket = self.route("/persistent start X")
        self.settings(persistent_mode="off")
        self.assertIn("disabled", self.invoke(ticket))
        run.assert_not_called()

    def test_kanban_permission_and_quick_command_name_are_required(self):
        self.gateway._check_slash_access.side_effect = lambda _src, key: "denied" if key == "kanban" else None
        self.assertEqual(self.route("/persistent start X"), "/persistent access")
        self.gateway._check_slash_access.side_effect = None
        self.gateway._hm_quick_command.side_effect = lambda key: (key, {} if key == "kanban" else None)
        self.assertEqual(self.route("/persistent start X"), "/persistent access")
        self.assertFalse(pg._pending)

    # #4043 final review P1: the outcome job was registered deliver="local", so the pause wake reached nobody
    def test_an_approved_outcome_wakes_the_chat_that_approved_it(self):
        po = pg.persistent_outcome
        spec = {"metric": "printf 4", "target": 10, "direction": "at_least", "hold": True, "work": [],
                "max_attempts": 1, "max_minutes": 5}
        for thread, deliver in ((None, "telegram:21"), ("7", "telegram:21:7")):
            with self.subTest(thread=thread):
                self.source.thread_id = thread
                card = po.card_for(self.home, f"keep the counter at least 1{thread or 0}", spec)
                cron = self.enterContext(patch.object(po, "_cron", return_value={"success": True, "job_id": "j1"}))
                self.assertIn("approved", self.invoke(self.route(f"/persistent approve {card['id']}")))
                self.assertEqual((cron.call_args.kwargs["deliver"], cron.call_args.kwargs["no_agent"]),
                                 (deliver, True))

    def test_an_unsupported_or_failed_host_never_downgrades_to_a_native_goal(self):
        with patch.object(pg.persistent_chat, "execute", side_effect=ImportError):
            result = self.invoke(self.route("/persistent start PRIVATE"))
        self.assertIn("No change confirmed", result)
        self.assertNotIn("PRIVATE", result)
        self.assertNotIn("/goal", result)

    def test_no_natural_or_phantom_trigger_even_when_local_natural_mode_is_on(self):
        self.settings(persistent_mode="natural")
        for value in ("끝날 때까지 계속해줘", "persistent fix this issue", "Keep working until done",
                      "> /persistent start X", "`/persistent start X`", "Example: /persistent start X",
                      "/persistent-mode start X", "/persistent start\n", "/persistent\nstart run",
                      "/persistent resume 23", "/persistent start X\n/goal clear", "/persistent start " + "a" * 3901):
            with self.subTest(value=value[:35]):
                self.assertFalse((self.route(value) or "").startswith(("/goal", "/persistent admit")))
        self.store.resolve_session_id_for_key.assert_not_called()

    def test_replays_bots_edits_replies_transformed_messages_and_missing_auth_never_start(self):
        for obj, attr, value in (
            (self.event, "internal", True), (self.event, "allow_gateway_control", False),
            (self.event, "reply_to_message_id", "2"), (self.event, "_hermes_startup_restore_replay", True),
            (self.event, "media_urls", ["local"]), (self.event, "edit_revision", "7"),
            (self.source, "delivered_via_upstream_relay", True), (self.source, "detached_route", "old"),
            (self.source, "is_bot", True), (self.source, "user_id", "22"), (self.source, "shared_session", True),
            (self.raw, "forward_origin", "message"), (self.raw, "webhook_id", 18), (self.raw, "edited_at", "now"),
            (self.raw.from_user, "is_bot", True), (self.event, "raw_message", None),
            (self.event, "message_type", NS(value="voice")),
        ):
            with self.subTest(attr=attr), patch.object(obj, attr, value, create=True):
                self.assertEqual(self.route("/persistent start X"), "/persistent scope")
        self.raw.text = "different content"
        self.assertEqual(pg.route(self.event, self.gateway, self.store)["text"], "/persistent scope")
        self.gateway._is_user_authorized_for_source.return_value = False
        self.assertIsNone(self.route("/persistent start X"))
        self.gateway._is_user_authorized_for_source.return_value = True
        self.gateway._check_slash_access.side_effect = lambda _src, key: "denied" if key == "goal" else None
        self.assertIsNone(self.route("/persistent start X"))
        self.store.resolve_session_id_for_key.assert_not_called()

    def test_shared_groups_threads_and_other_clients_cannot_drive_the_chat(self):
        self.source.chat_type = "group"
        self.assertEqual(self.route("/persistent start X"), "/persistent scope")
        self.gateway.config = NS(group_sessions_per_user=True, thread_sessions_per_user=False)
        self.source.thread_id = "23"
        self.assertEqual(self.route("/persistent start X"), "/persistent scope")
        self.gateway.config.thread_sessions_per_user = True
        self.assertTrue(self.route("/persistent start X").startswith("/persistent admit "))
        self.source.platform.value = "slack"
        # A Telegram payload with a different platform label cannot prove a Slack sender.
        self.assertEqual(self.route("/persistent start X"), "/persistent scope")
        self.source.platform.value = "matrix"
        self.assertIsNone(self.route("/persistent start X"))
        self.source.platform.value = "telegram"
        self.owner.return_value = False
        self.assertIsNone(self.route("/persistent start X"))

    def test_quick_commands_are_never_used_as_native_goal_controls(self):
        for alias, expected in (("persistent", None), ("goal", "/persistent blocked")):
            self.gateway._hm_quick_command.side_effect = lambda key: (key, {"type": "exec"} if key == alias else None)
            self.assertEqual(self.route("/persistent start X"), expected)
        self.store.resolve_session_id_for_key.assert_not_called()

    def test_busy_fallback_never_claims_that_a_control_took_effect(self):
        self.assertIn("has not been stopped", pg.command("stop"))
        self.assertIn("/goal clear", pg.command("stop"))
        self.assertIn("/stop", pg.command("stop"))
        self.assertIn("has not been paused", pg.command("pause"))
        self.assertIn("fresh budget", pg.command("resume"))

    def test_existing_goals_and_foreign_controls_are_left_alone(self):
        for state in ("active", "paused", "unknown"):
            self.rows["goal:tip"] = json.dumps(dict(goal="Unrelated", status=state))
            self.assertEqual(self.route("/persistent start X"), "/persistent busy")
            for action in ("resume", "stop", "pause", "status"):
                self.assertFalse((self.route("/persistent " + action) or "").startswith("/goal"))
        self.rows.clear()
        for other in ("heartbeat", "loop"):
            self.rows[other + ":tip"] = '{"status":"active"}'
            self.assertEqual(self.route("/persistent start X"), "/persistent busy")
            self.rows.clear()
        self.db.lineage.tip.assert_called_with("initial")

    def test_control_reads_current_compression_segment_and_resumes_only_with_unspent_turns(self):
        self.rows["goal:tip"] = json.dumps(self.goal)
        self.assertEqual(self.route("/persistent resume"), "/goal resume 4")
        self.assertEqual(self.route("/persistent stop"), "/goal clear")
        self.assertEqual(self.route("/persistent status"), "/goal status")
        self.rows["goal:tip"] = json.dumps(dict(self.goal, status="active"))
        self.assertEqual(self.route("/persistent pause"), "/goal pause")
        self.assertEqual(self.route("/persistent resume"), "/persistent busy")
        for used in (12, -1, None, True):
            self.rows["goal:tip"] = json.dumps(dict(self.goal, turns_used=used))
            self.assertEqual(self.route("/persistent resume"), "/persistent budget")

    def test_profile_opt_out_and_unenforceable_limits_keep_stop_available(self):
        self.settings(persistent_mode="off")
        self.assertEqual(self.route("/persistent start X"), "/persistent disabled")
        self.rows["goal:tip"] = json.dumps(self.goal)
        self.assertEqual(self.route("/persistent resume"), "/persistent disabled")
        self.assertEqual(self.route("/persistent stop"), "/goal clear")
        self.settings(persistent_max_spend_usd="0.5")
        self.assertEqual(self.route("/persistent resume"), "/persistent limits")
        self.settings(persistent_max_rounds=5)
        self.rows.clear()
        # New work uses the independent Kanban budget. The old /goal limit applies only to legacy goals.
        self.gateway._goal_max_turns_from_config.return_value = 3
        self.assertTrue(self.route("/persistent start X").startswith("/persistent admit "))
        self.rows["goal:tip"] = json.dumps(self.goal)
        self.assertEqual(self.route("/persistent resume"), "/persistent limits")

    def test_absent_profile_store_or_invalid_data_never_replaces_work(self):
        self.rows["goal:tip"] = "bad state"
        self.assertEqual(self.route("/persistent start X"), "/persistent blocked")
        self.store.resolve_session_id_for_key.return_value = None
        self.store._persistence_for_key.return_value = None
        self.assertEqual(self.route("/persistent start X"), "/persistent blocked")
        self.store.resolve_session_id_for_key.side_effect = OSError
        self.assertEqual(self.route("/persistent start X"), "/persistent blocked")

    def test_existing_messenger_gate_wins_and_only_direct_commands_use_the_host_executor(self):
        self.gateway._run_in_executor_with_context = AsyncMock(side_effect=lambda f, *args: f(*args))
        def invoke(text):
            self.event.text = self.raw.text = text
            return asyncio.run(gateway_hooks.pre_gateway_dispatch(self.event, self.gateway, self.store))
        with patch.object(gateway_hooks, "gate_event", return_value=({"action": "skip"}, None)):
            self.assertEqual(invoke("/persistent start X"), {"action": "skip"})
        with patch.object(gateway_hooks, "gate_event", return_value=(None, None)):
            self.assertIsNone(invoke("hello"))
            self.gateway._run_in_executor_with_context.assert_not_called()
            grant = invoke("/persistent start X")
            self.assertEqual(grant["action"], "rewrite")
            self.assertTrue(grant["text"].startswith("/persistent admit "))
            self.gateway._run_in_executor_with_context.assert_awaited_once()
