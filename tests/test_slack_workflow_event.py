"""Replay Hermes Slack message and slash event shapes through the real dispatch hook."""
from __future__ import annotations

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

from _local_package import load_local_package
from _module_patch import patch_modules

load_local_package()

from omh.plugin_bundle.omh import persistent_gateway as pg, slack_workflow_event as slack  # noqa: E402
from omh.plugin_bundle.omh.hooks import gateway_hooks  # noqa: E402


def source(chat="D1", *, team="T1", user="U1", thread=None):
    return NS(platform=NS(value="slack"), user_id=user, chat_id=chat, scope_id=team,
              chat_type="dm" if chat.startswith("D") else "group", thread_id=thread)


def slash(text="persistent start Check tests", *, native="/hermes", shown=None, sender=None, trigger="tr.123"):
    sender = sender or source()
    raw = dict(command=native, user_id=sender.user_id, channel_id=sender.chat_id, team_id=sender.scope_id,
               trigger_id=trigger, text=text)
    if sender.thread_id:
        raw["thread_ts"] = sender.thread_id
    if shown is None:
        shown = "/" + text if native == "/hermes" else native + " " + text
    return NS(text=shown, source=sender, raw_message=raw, message_id=None, allow_gateway_control=True,
              message_type=NS(value="command" if shown.startswith("/") else "text"))


def message(text="/persistent start Check tests", *, sender=None, ts="123.45", raw_text=None):
    sender = sender or source()
    raw = dict(type="message", user=sender.user_id, channel=sender.chat_id, team=sender.scope_id,
               ts=ts, text=raw_text or text, channel_type="im" if sender.chat_type == "dm" else "channel")
    if sender.thread_id and sender.thread_id != ts:
        raw["thread_ts"] = sender.thread_id
    return NS(text=text, source=sender, raw_message=raw, message_id=ts, allow_gateway_control=True,
              reply_to_message_id=raw.get("thread_ts"), message_type=NS(value="command" if text.startswith("/") else "text"))


class SlackWorkflowEvents(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(pg, "_pending", {}))
        self.enterContext(patch.object(slack, "_seen", {}))
        self.enterContext(patch.object(gateway_hooks, "gate_event", return_value=(None, None)))
        self.muted = self.enterContext(patch.object(pg.messenger_gate, "workflow_muted", return_value=False))
        self.enterContext(patch.object(gateway_hooks, "workflow_muted", self.muted))
        self.execute = self.enterContext(patch.object(pg.persistent_chat, "execute",
                                                     return_value="Queued. Use /persistent pause or /persistent stop."))
        self.adapter = NS(_team_bot_user_ids={"T1": "Ubot", "T2": "Uother"})
        self.gateway = NS(
            config=NS(group_sessions_per_user=True, thread_sessions_per_user=True),
            _adapter_for_source=lambda _: self.adapter,
            _hm_quick_command=Mock(return_value=("unused", None)),
            _is_user_authorized_for_source=Mock(return_value=True),
            _check_slash_access=Mock(return_value=None),
            _resolve_profile_home_for_source=Mock(return_value=home),
            _session_key_for_source=Mock(return_value="session"),
            _run_in_executor_with_context=AsyncMock(side_effect=lambda f, *args: f(*args)),
        )
        self.store = NS(resolve_session_id_for_key=Mock(return_value=None), _persistence_for_key=lambda key: home)
        skills = {"dag-ulw": "/dag-ulw", "ulw-work": "/ulw-work"}
        self.enterContext(patch_modules({
            "agent.skill_commands": NS(resolve_skill_command_key=skills.get),
            "agent.skill_bundles": NS(resolve_bundle_command_key=lambda key: None),
            "hermes_cli.commands": NS(resolve_command=lambda key: key == "agents"),
            "hermes_cli.plugins": NS(registered_plugin_command=lambda key: key == "persistent",
                                     get_plugin_command_handler=lambda key: pg.command if key == "persistent" else None),
        }))

    def dispatch(self, event):
        return asyncio.run(gateway_hooks.pre_gateway_dispatch(event, self.gateway, self.store))

    def grant(self, event):
        result = self.dispatch(event)
        self.assertEqual(result["action"], "rewrite")
        self.assertRegex(result["text"], r"^/persistent admit [a-f0-9]{32}$")
        return result["text"].removeprefix("/persistent ")

    def redeem(self, event, key):
        return pg.command(key, source=event.source, platform="slack", session_key="session")

    def test_slash_without_message_id_requires_original_trigger_and_one_native_admission(self):
        event = slash()
        key = self.grant(event)
        self.execute.assert_not_called()
        self.assertEqual(self.dispatch(slash())["action"], "skip")
        self.assertIn("/hermes persistent pause", self.redeem(event, key))
        self.assertIn("No change confirmed", self.redeem(event, key))
        self.execute.assert_called_once()
        self.assertEqual(self.execute.call_args.args[3:], ("start", "Check tests"))
        self.assertNotIn("tr.123", repr(slack._seen))
        self.assertIn("/hermes persistent start", pg.command("help", platform="slack"))
        self.assertIn("No change confirmed", pg.command("start X", platform="slack"))
        self.assertNotIn("/goal --", pg.command("start X", platform="slack"))

    def test_direct_dm_channel_and_thread_have_separate_objectives_across_senders_and_teams(self):
        events = [message(), message(sender=source(team="T2")), message(sender=source(thread="1.2"), ts="2.0"),
                  slash("status", native="/persistent", sender=source("C1")),
                  slash("persistent status", sender=source("C1", user="U2"), trigger="tr.2"),
                  message(sender=source("C1", thread="2.3"), raw_text="<@Ubot> /persistent start Check tests")]
        for event in events:
            with self.subTest(event=event):
                reply = self.redeem(event, self.grant(event))
                self.assertIn("Queued", reply)
                if event.source.thread_id:
                    self.assertIn("mention the bot", reply)
        self.assertEqual(len({c.args[2] for c in self.execute.call_args_list}), len(events))
        self.assertEqual([c.args[3] for c in self.execute.call_args_list], ["start"] * 3 + ["status"] * 2 + ["start"])

    def test_slack_gateway_dispatches_only_the_requested_workflow(self):
        cases = [
            (slash("dag implement the API", shown="dag implement the API"), "/dag-ulw implement the API"),
            (slash("agents review the release", trigger="tr.2"), "/ulw-work review the release"),
            (slash("implement the API", native="/dag", trigger="tr.3"), "/dag-ulw implement the API"),
            (slash("review the release", native="/agents", trigger="tr.4"), "/ulw-work review the release"),
            (message("DAG: implement the API", sender=source("C1", thread="123.45"),
                     raw_text="<@Ubot> DAG: implement the API"), "/dag-ulw implement the API"),
            (message("agents review the release", sender=source("C1", thread="123.45"), ts="123.46"), "/ulw-work review the release"),
            (message("/agents review the release", raw_text="!agents review the release"), "/ulw-work review the release"),
        ]
        for event, expected in cases:
            with self.subTest(event=event):
                self.assertEqual(self.dispatch(event), {"action": "rewrite", "text": expected})
                self.assertEqual(self.dispatch(event)["action"], "skip")
        self.assertIsNone(self.dispatch(slash("agents")))
        self.assertIsNone(self.dispatch(slash("dag status")))
        self.assertIsNone(self.dispatch(slash("agents review the tests", shown="/agents review the release")))
        self.assertIsNone(self.dispatch(message("agents review the release", raw_text="<@Uother> agents review the release")))
        self.assertIsNone(self.dispatch(message("persistent start Check tests")))
        self.assertIsNone(self.dispatch(message("What does DAG do?")))
        self.execute.assert_not_called()
        self.store.resolve_session_id_for_key.assert_not_called()

    def test_ambiguous_raw_payloads_never_authorize_work(self):
        for factory, cases in (
            (slash, [dict(command="/other"), dict(text="persistent start Other"), dict(user_id="U2"),
                     dict(team_id="T2"), dict(channel_id="C2"), dict(trigger_id=""), dict(thread_ts="4.5"),
                     dict(text="persistent\nstart Check tests"), dict(text="persistent \nstart Check tests"),
                     dict(user="Uother"), dict(channel="C2")]),
            (message, [dict(ts="other"), dict(user="U2"), dict(team="T2"), dict(user_team="T2"), dict(team=""),
                       dict(channel="C2"), dict(thread_ts="4.5"), dict(channel_type="mpim"), dict(bot_id="B1"),
                       dict(user_profile={"is_bot": True}), dict(app_id="A1"), dict(subtype="bot_message"),
                       dict(_slack_changed_event_ts="1.2"), dict(edited={"ts": "1.2"}), dict(_hermes_force_process=True),
                       dict(attachments=[{"is_share": True}]), dict(text="> /persistent start Check tests"),
                       dict(blocks=[dict(type="rich_text", elements=[dict(type="rich_text_quote")])])]),
        ):
            for fields in cases:
                event = factory()
                event.raw_message.update(fields)
                with self.subTest(fields=fields):
                    self.assertEqual(self.dispatch(event)["text"], "/persistent scope")
        self.store.resolve_session_id_for_key.assert_not_called()
        self.assertFalse(pg._pending)
        self.execute.assert_not_called()

    def test_only_exact_thread_anchors_and_sender_isolated_events_are_admitted(self):
        event = slash(sender=source("C1", thread="1.2"))
        event.raw_message["container"] = {"thread_ts": "other"}
        self.assertEqual(self.dispatch(event)["text"], "/persistent scope")
        event.raw_message["container"]["thread_ts"] = event.raw_message.pop("thread_ts")
        self.gateway.config.thread_sessions_per_user = False
        self.assertEqual(self.dispatch(event)["text"], "/persistent scope")
        self.gateway.config.thread_sessions_per_user = True
        key = self.grant(event)
        self.gateway.config.group_sessions_per_user = False
        self.assertIn("requires access", self.redeem(event, key))
        dm = message(sender=source(thread="1.2"))
        dm.reply_to_message_id = "other"
        self.assertEqual(self.dispatch(dm)["text"], "/persistent scope")
        dm.reply_to_message_id = "1.2"
        key = self.grant(dm)
        dm.source.scope_id = "T2"
        self.assertIn("requires access", self.redeem(dm, key))
        self.execute.assert_not_called()

    def test_mute_blocks_background_starts_but_preserves_controls_and_late_revocation(self):
        event = slash()
        key = self.grant(event)
        self.muted.return_value = True
        self.assertIn("No change confirmed", self.redeem(event, key))
        for action in ("start Work", "background Work", "resume"):
            self.assertEqual(self.dispatch(slash("persistent " + action))["reason"], "muted_workflow")
        for index, action in enumerate(("status", "stop", "pause")):
            self.grant(slash("persistent " + action, trigger=f"tr.{index}"))
        self.execute.assert_not_called()

    def test_authorization_and_command_priority_precede_execution(self):
        event = slash()
        self.gateway._is_user_authorized_for_source.return_value = False
        self.assertIsNone(self.dispatch(event))
        self.assertIsNone(self.dispatch(message("dag implement the API")))
        self.gateway._is_user_authorized_for_source.return_value = True
        self.gateway._check_slash_access.side_effect = lambda _, key: "denied" if key == "kanban" else None
        self.assertEqual(self.dispatch(event)["text"], "/persistent access")
        self.gateway._hm_quick_command.side_effect = lambda key: (key, {"type": "exec"} if key == "persistent" else None)
        self.assertIsNone(self.dispatch(event))
        self.assertFalse(pg._pending)
        self.execute.assert_not_called()
