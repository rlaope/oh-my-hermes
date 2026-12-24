"""`omh handover on|off`: every setting the hand-over needs or none, and off gives the file back as it was."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from _cli_harness import run_cli
from omh.commands import setup as setup_command
from omh.install import config_adapter as adapter, hand_over
from omh.maintenance.doctor import hand_over_checks
from omh.paths import OmhPaths
from omh.plugin_bundle.omh import card_contract, main_session
from omh.runtime.artifacts import update_state

try:
    from hermes_cli.config import load_config
    from tools import toolsets as hermes
except ImportError:
    hermes = None

# What Hermes' installer writes, cut to the parts that matter here.
FRESH = ("model:\n  default: claude-sonnet-5-6\nplugins:\n  enabled:\n    - omh\nplatform_toolsets:\n  cli: [hermes-cli]\n"
         "  telegram: [hermes-telegram]  # phone\nauth:\n  adopt_external_logins: true\n")
# What `hermes profile create` writes: no tool list at all.
SMALL = "model:\n  default: claude-sonnet-5-6\nplugins:\n  enabled:\n  - omh\n"


class HandOverCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "hermes"
        self.paths = OmhPaths(omh_home=Path(folder.name) / "omh", hermes_home=self.root)
        self.write(FRESH)

    def write(self, text: str, profile: str = "") -> OmhPaths:
        home = self.root / "profiles" / profile if profile else self.root
        home.mkdir(parents=True, exist_ok=True)
        (home / "config.yaml").write_text(text, encoding="utf-8")
        return OmhPaths(omh_home=self.paths.omh_home, hermes_home=home)

    def text(self, paths: OmhPaths | None = None) -> str:
        return (paths or self.paths).hermes_config_path.read_text(encoding="utf-8")

    def refused(self, *needles: str, paths: OmhPaths | None = None) -> None:
        before = self.text(paths)
        result = hand_over.switch(paths or self.paths, True)
        self.assertEqual(result["status"], "refused", result)
        for needle in needles:
            self.assertIn(needle, result["reason"])
        self.assertEqual(self.text(paths), before)


class SwitchTests(HandOverCase):
    def test_on_sets_everything_and_off_gives_the_file_back(self) -> None:
        block = FRESH.replace("[hermes-cli]", "\n  - hermes-cli").replace("cli: \n", "cli:\n")
        for name, before in {
                "fresh": FRESH, "small": SMALL, "block lists": block, "document": f"---\n{FRESH}",
                "kanban there": f"{FRESH}\nkanban:\n  max_spawn: 2\n",
                "a comment on a list's key": FRESH.replace("telegram: [hermes-telegram]  # phone", "telegram: # work\n    - hermes-telegram  # phone"),
                "comments between": block.replace("  - hermes-cli\n", "  - hermes-cli\n# mine\n").replace("auth:", "# a note\nauth:  # login"),
                "quotes": FRESH.replace("[hermes-cli]", "['hermes-cli', \"web\"]").replace("omh\n", "'omh'\n"),
                "block text": f"{FRESH}agent:\n  prompt: |\n    kanban:\n      # not a comment\n    end\n",
                "channel ids": f"{FRESH}platforms:\n  discord:\n    channel_overrides:\n      \"1234567890\":\n        model: m\n"
                               "      '77': {\"model\": m}\nsky: {\"a\": 1, 'b c': 2}\n",
                "a name for the assignee list": f"{FRESH}\nkanban:\n  dispatch_profiles: [Default, sage]\n"}.items():
            with self.subTest(name=name):
                self.write(before)
                self.assertEqual(hand_over.switch(self.paths, True)["status"], "on")
                text = self.text()
                self.assertEqual(card_contract.setting(self.root, "main_session"), "free")
                self.assertTrue(card_contract.enabled(self.root), "the card check comes with it")
                self.assertIn("default_assignee: default", text)
                self.assertIn("oneshot_max_children: 3", text)
                self.assertIn("auto_decompose: false", text)
                lists = hand_over.tool_lists(text)
                self.assertTrue(all("kanban" in tools for place, tools in lists.items() if place not in hand_over._NO_CHAT), lists)
                self.assertEqual(lists["cli"], ["hermes-cli", "web", "kanban"] if name == "quotes" else ["hermes-cli", "kanban", "x_search"],
                                 "an xAI login keeps its X search")
                self.assertFalse(hand_over.switch(self.paths, True)["changed"], "twice changes nothing")
                self.assertEqual(self.text(), text)
                self.assertEqual(hand_over.switch(self.paths, False)["status"], "off")
                self.assertEqual(self.text(), before)
                self.assertFalse(hand_over.switch(self.paths, False)["changed"])

    def test_what_the_person_set_or_changed_stays(self) -> None:
        own = f"{FRESH}\nkanban:\n  auto_decompose: true\n\ndelegation:\n  oneshot_max_children: 7\n"
        self.write(own)
        hand_over.switch(self.paths, True)
        self.assertIn("auto_decompose: true", self.text())
        self.assertIn("oneshot_max_children: 7", self.text())
        self.write(self.text().replace("cli: [hermes-cli, kanban, x_search]", "cli: [hermes-cli, web, kanban, x_search]")
                   .replace("default_assignee: default", "default_assignee: coder"))
        hand_over.switch(self.paths, False)
        self.assertIn("cli: [hermes-cli, web]", self.text())
        self.assertIn("default_assignee: coder", self.text())
        self.assertIn("oneshot_max_children: 7", self.text())
        self.assertNotIn("main_session", self.text())

    def test_kanban_that_was_there_before_stays_after_off(self) -> None:
        before = FRESH.replace("[hermes-cli]", "[hermes-cli, kanban]")
        self.write(before)
        hand_over.switch(self.paths, True)
        hand_over.switch(self.paths, False)
        self.assertEqual(self.text(), before)

    def test_a_setting_that_stands_against_it_changes_nothing(self) -> None:
        settings = "  entries:\n    omh:\n      settings:\n        {}\nplatform_toolsets:"
        older = settings.replace("settings:", "config:")
        for name, text, needle in (
                ("chat keeps its work, said the older way", FRESH.replace("platform_toolsets:", older.format("main_session: 'off'")), "main_session"),
                ("no card check, said the older way", FRESH.replace("platform_toolsets:", older.format("card_contract: 'off'")), "card_contract"),
                ("off for every platform, on one line", f"{FRESH}agent:\n  disabled_toolsets: kanban\n", "hermes tools enable kanban"),
                ("nobody on the dispatcher's list", f"{FRESH}kanban:\n  dispatch_profiles:\n", "dispatch_profiles"),
                ("no worker at a time", f"{FRESH}kanban:\n  max_spawn: 0\n", "max_spawn"),
                ("chat keeps its work", FRESH.replace("platform_toolsets:", settings.format("main_session: 'off'")), "main_session"),
                ("no card check", FRESH.replace("platform_toolsets:", settings.format("card_contract: 'off'")), "card_contract"),
                ("unchecked in hermes tools", f"{FRESH}known_builtin_toolsets:\n  cli:\n    - kanban\n", "hermes tools enable kanban"),
                ("off for every platform", f"{FRESH}agent:\n  disabled_toolsets: [kanban]\n", "hermes tools enable kanban"),
                ("no tools at all", FRESH.replace("[hermes-cli]", "[]"), "hermes tools enable kanban"),
                ("no dispatcher", f"{FRESH}kanban:\n  dispatch_in_gateway: false\n", "dispatch_in_gateway"),
                ("not on the dispatcher's list", f"{FRESH}kanban:\n  dispatch_profiles: [sage]\n", "dispatch_profiles"),
                ("a quoted key at the top", FRESH.replace("platform_toolsets:", '"platform_toolsets":'), "config.yaml"),
                ("a quoted key where OMH edits", f"{FRESH}kanban:\n  \"max_spawn\": 2\n", "config.yaml"),
                ("a shape no line editor follows", FRESH.replace("platform_toolsets:\n  cli: [hermes-cli]", "platform_toolsets:\n  <<: *base"),
                 "config.yaml")):
            with self.subTest(name=name):
                self.write(text)
                self.refused(needle)

    def test_a_worker_of_their_own_is_used_or_named_with_the_reason(self) -> None:
        self.write(f"{FRESH}\nkanban:\n  default_assignee: coder\n")
        self.refused("`coder`", "no such profile")
        coder = self.write(SMALL, "coder")
        self.refused("`coder`", "omh handover on --profile coder")
        self.assertEqual(hand_over.switch(coder, True)["status"], "on")
        self.assertIn("default_assignee: coder", self.text(coder))
        self.assertEqual(hand_over.switch(self.paths, True)["status"], "on")
        self.assertNotIn("oneshot_max_children", self.text(), "only the worker's home allows its helpers")
        self.assertIn("the worker `coder` as one task", main_session._hand_over(self.root))
        hand_over.switch(self.paths, False)
        self.assertEqual(self.text(), f"{FRESH}\nkanban:\n  default_assignee: coder\n")

    def test_off_takes_out_only_what_is_noted_and_the_switch(self) -> None:
        hand_over.switch(self.paths, True)
        free = "  entries:\n    omh:\n      settings:\n        main_session: free  # my choice\nplatform_toolsets:"
        own = self.write(FRESH.replace("platform_toolsets:", free).replace("[hermes-cli]", "[web, kanban]"), "own")
        self.assertEqual(hand_over.switch(own, False), {"status": "off", "changed": True, "unrecorded": True})
        self.assertIsNone(card_contract.setting(own.hermes_home, "main_session"))
        self.assertIn("cli: [web, kanban]", self.text(own), "the main profile's note says nothing about this one")

    def test_what_a_person_wrote_into_omhs_sections_stays_or_nothing_changes(self) -> None:
        hand_over.switch(self.paths, True)
        on = self.text()
        self.write(on.replace("main_session: free", "main_session: free  # use worker").replace("kanban:\n", "kanban:\n# mine\n  max_spawn: 1\n"))
        self.assertEqual(hand_over.switch(self.paths, False)["status"], "off")
        self.assertEqual(self.text(), f"{FRESH}\nkanban:\n# mine\n  max_spawn: 1\n")
        self.write(FRESH)
        hand_over.switch(self.paths, True)
        moved = "plugins: {enabled: [omh], entries: {omh: {settings: {main_session: free}}}}\nmodel:\n  default: m\n"
        self.write(moved)
        self.assertEqual(hand_over.switch(self.paths, False)["status"], "refused", "a shape it cannot follow is left as it is")
        self.assertEqual(self.text(), moved)

    def test_no_note_no_change(self) -> None:
        state = self.paths.runtime_state_path
        state.mkdir(parents=True)
        self.refused(str(state))
        state.rmdir()

    def test_the_terminal_names_the_main_profile_as_worker(self) -> None:
        # `omh` runs on a profile of its own that nobody gives work to.
        self.write(FRESH, "omh-tui")
        self.assertIn("the worker `default` as one task", main_session._hand_over(self.root / "profiles" / "omh-tui"))
        self.write(FRESH, "shop")
        self.assertIn("the worker `shop` as one task", main_session._hand_over(self.root / "profiles" / "shop"))

    def test_a_run_cut_short_is_finished_or_taken_back(self) -> None:
        for step in ("before the config", "after the config"):
            with self.subTest(step=step):
                self.write(FRESH)
                real = adapter.update_config

                def cut(*args, **kwargs):
                    if not kwargs.get("dry_run"):
                        if step == "after the config":
                            real(*args, **kwargs)
                        raise KeyboardInterrupt
                    return real(*args, **kwargs)

                with mock.patch.object(adapter, "update_config", cut), self.assertRaises(KeyboardInterrupt):
                    hand_over.switch(self.paths, True)
                self.assertEqual(self.text() == FRESH, step == "before the config", "all of it or none")
                self.assertEqual(hand_over.at_setup(self.paths)["status"], "on")
                self.assertEqual(card_contract.setting(self.root, "main_session"), "free")
                hand_over.switch(self.paths, False)
                self.assertEqual(self.text(), FRESH)
        own = FRESH.replace("[hermes-cli]", "[hermes-cli, kanban]")
        for on, off in (("before the config", own), ("after the config", FRESH)):
            with self.subTest(then_off=on):
                step = on
                self.write(FRESH)
                with mock.patch.object(adapter, "update_config", cut), self.assertRaises(KeyboardInterrupt):
                    hand_over.switch(self.paths, True)
                self.write(own if step == "before the config" else self.text())
                if step == "before the config":  # a setup that is refused in between changes nothing about that
                    self.write(f"{own}kanban:\n  max_spawn: 0\n")
                    self.assertEqual(hand_over.at_setup(self.paths)["status"], "refused")
                    self.assertEqual(hand_over.at_setup(self.paths)["status"], "off", "said once, not tried again")
                    self.write(own)
                hand_over.switch(self.paths, False)
                self.assertEqual(self.text(), off, "what the person added after a run that wrote nothing is theirs")
        step = "after the config"
        self.write(FRESH)
        with mock.patch.object(adapter, "update_config", cut), self.assertRaises(KeyboardInterrupt):
            hand_over.switch(self.paths, True)
        self.write(self.text().replace("oneshot_max_children: 3", "oneshot_max_children: 9"))
        hand_over.switch(self.paths, False)
        self.assertEqual(self.text(), f"{FRESH}\ndelegation:\n  oneshot_max_children: 9\n", "their own value keeps nothing else in the file")

    def test_an_off_cut_short_is_finished_by_the_next_setup(self) -> None:
        for step in ("before the config", "after the config"):
            with self.subTest(step=step):
                self.write(FRESH)
                hand_over.switch(self.paths, True)
                real = adapter.update_config

                def cut(*args, **kwargs):
                    if kwargs.get("dry_run") or step == "after the config":
                        change = real(*args, **kwargs)
                        if kwargs.get("dry_run"):
                            return change
                    raise KeyboardInterrupt

                with mock.patch.object(adapter, "update_config", cut), self.assertRaises(KeyboardInterrupt):
                    hand_over.switch(self.paths, False)
                self.assertEqual(hand_over.at_setup(self.paths)["status"], "off")
                self.assertEqual(self.text(), FRESH)
                self.assertFalse(hand_over.at_setup(self.paths)["changed"])

    def test_a_last_note_that_fails_does_not_hide_the_change(self) -> None:
        note, notes = hand_over.remember, []

        def fails(paths, record) -> None:
            notes.append(record)
            if len(notes) % 2 == 0:
                raise OSError("disk full")
            note(paths, record)

        for on, status in ((True, "on"), (False, "off")):
            with self.subTest(status=status), mock.patch.object(hand_over, "remember", fails):
                result = hand_over.switch(self.paths, on)
                self.assertEqual((result["status"], result["changed"]), (status, True))
            self.assertEqual(hand_over.at_setup(self.paths)["status"], status)
        self.assertEqual(self.text(), FRESH, "the first note holds what `off` needs")

    def test_off_takes_the_tools_out_of_a_list_the_person_wrapped(self) -> None:
        for wrapped, left in (("[hermes-cli,\n    kanban, x_search]", "[hermes-cli]"), ("[\n    hermes-cli,\n    web, kanban,\n    x_search\n  ]  # mine", "[hermes-cli, web]  # mine")):
            with self.subTest(wrapped=wrapped):
                self.write(FRESH)
                hand_over.switch(self.paths, True)
                self.write(self.text().replace("[hermes-cli, kanban, x_search]", wrapped))
                self.assertEqual(hand_over.switch(self.paths, False)["status"], "off")
                self.assertEqual("".join(self.text().split()), "".join(FRESH.replace("[hermes-cli]", left).split()))
        self.write(FRESH)
        hand_over.switch(self.paths, True)
        noted = self.text().replace("[hermes-cli, kanban, x_search]", "[hermes-cli,  # mine\n    kanban, x_search]")
        self.write(noted)
        self.assertEqual(hand_over.switch(self.paths, False)["status"], "refused", "it does not say off while its tools are still there")
        self.assertEqual(self.text(), noted)


class ChatTests(HandOverCase):
    """Every chat a person writes in can file a card, connected before or after; what nobody chats in stays as it was."""

    CHATS = ("cli", "discord", "telegram", "slack")
    OTHERS = {"email": "[hermes-email]", "webhook": "[hermes-webhook]", "api_server": "[hermes-api-server]", "cron": "[hermes-cron]", "a2a": "[hermes-a2a]",
              "acp": "[hermes-acp]", "msgraph_webhook": "[context_engine]"}

    def boards(self, *places: str, paths: OmhPaths | None = None) -> list[str]:
        """Those of `places` where a session gets the `kanban` tools: Hermes' own answer where it is installed, else its rule."""
        lists, everywhere = hand_over.tool_lists(self.text(paths)), hand_over._everywhere(self.text(paths)) or []
        found = [place for place in places if "kanban" in lists.get(place, everywhere)]
        if hermes:
            with mock.patch.dict(os.environ, {"HERMES_HOME": str((paths or self.paths).hermes_home)}):
                config = load_config()
            self.assertEqual([place for place in places if "kanban" in hermes._get_platform_tools(config, place)], found)
        return found

    def test_every_chat_gets_the_board_whenever_it_is_connected(self) -> None:
        saved = "platform_toolsets:\n  cli: [hermes-cli]\n"
        for name, before in {
                "none connected": SMALL, "Discord connected, no list": f"{SMALL}discord:\n  auto_thread: false\n",
                "a list for each": f"{SMALL}{saved}  discord: [hermes-discord]\n  telegram: [web, file]\n  slack: [hermes-slack]\n",
                "their own `toolsets`": f"{SMALL}toolsets: [web, hermes-cli]  # mine\n{saved}", "one per line": f"toolsets:\n- hermes-cli\n- file\n{SMALL}",
                "an empty one": f"{SMALL}toolsets: []\n", "one without a value": f"toolsets:\n{SMALL}"}.items():
            with self.subTest(name=name):
                self.write(before)
                self.assertEqual(self.boards(*self.CHATS, "matrix", *self.OTHERS), [])
                self.assertEqual(hand_over.switch(self.paths, True)["status"], "on")
                self.assertEqual(self.boards(*self.CHATS, "matrix", *self.OTHERS), [*self.CHATS, "matrix"])
                text = self.text()
                self.assertFalse(hand_over.switch(self.paths, True)["changed"])
                self.assertEqual(self.text(), text)
                hand_over.switch(self.paths, False)
                self.assertEqual(self.text(), before)
        self.write(f"{SMALL}toolsets: [web, hermes-cli]  # mine\n")
        hand_over.switch(self.paths, True)
        self.assertIn("toolsets: [web, hermes-cli, kanban]  # mine\n", self.text(), "their order and entries stay")

    def test_what_nobody_chats_in_keeps_the_tools_it_had(self) -> None:
        self.assertEqual({"", *self.OTHERS}, {*main_session._MACHINES, main_session._ANYBODY}, "where the chat does not hand over")
        # A card starts a worker with a shell, which a webhook has none of on purpose; a mail could only be answered any more.
        self.write(f"{SMALL}platform_toolsets:\n  webhook: [web]\n")
        hand_over.switch(self.paths, True)
        lists = adapter._section_lists(self.text(), "platform_toolsets")[0]
        self.assertEqual({place: lists[place] for place in self.OTHERS}, {**{place: [row[1:-1]] for place, row in self.OTHERS.items()}, "webhook": ["web"]})
        hand_over.switch(self.paths, False)
        own = f"{SMALL}toolsets: [hermes-cli, kanban]\n"  # who has given it to every place keeps it there
        self.write(own)
        hand_over.switch(self.paths, True)
        self.assertEqual(self.boards(*self.CHATS, *self.OTHERS), [*self.CHATS, *self.OTHERS])
        hand_over.switch(self.paths, False)
        self.assertEqual(self.text(), own)

    def test_what_the_person_switched_off_stays_off(self) -> None:
        before = f"{SMALL}platform_toolsets:\n  telegram: [web, file]\n  slack: []\nknown_builtin_toolsets:\n  telegram: [kanban, web, file]\n"
        self.write(before)
        hand_over.switch(self.paths, True)
        self.assertEqual(self.boards(*self.CHATS), ["cli", "discord"])
        hand_over.switch(self.paths, False)
        self.assertEqual(self.text(), before)

    def test_a_list_over_several_lines_is_read_whole(self) -> None:
        for name, more, said in (
                ("switched off everywhere", "agent:\n  disabled_toolsets: [tts,\n    kanban]\n", "`hermes tools enable kanban`"),
                ("with a note in it", "agent:\n  disabled_toolsets: [tts,  # mine\n    # and\n    kanban]\n", "`hermes tools enable kanban`"),
                ("others work the cards", "kanban:\n  dispatch_profiles: [sage,\n    coder]\n", "`kanban.dispatch_profiles` leaves out `default`")):
            with self.subTest(name=name):
                self.write(f"{SMALL}{more}")
                self.assertIn(said, hand_over.switch(self.paths, True)["reason"])
        self.write(f"{SMALL}kanban:\n  dispatch_profiles: [sage,\n    Default]\n")
        self.assertEqual(hand_over.switch(self.paths, True)["status"], "on")

    def test_an_install_from_before_is_repaired_once(self) -> None:
        # What main wrote until this change: `kanban` in every saved list, one for `cli`, and nothing for a messenger without one.
        old = (f"{SMALL}  entries:\n    omh:\n      settings:\n        main_session: free\n\nkanban:\n  default_assignee: default\n  auto_decompose: false\n"
               "\ndelegation:\n  oneshot_max_children: 3\n\nplatform_toolsets:\n  cli: [hermes-cli, kanban, x_search]\n")
        record = {"wrote": {"plugins.entries.omh.settings.main_session": "free", "kanban.default_assignee": "default", "kanban.auto_decompose": "false",
                            "delegation.oneshot_max_children": "3", "platform_toolsets.cli": "[hermes-cli, kanban, x_search]"},
                  "made": ["plugins.entries", "plugins.entries.omh", "plugins.entries.omh.settings", "kanban", "delegation", "platform_toolsets"]}
        shop = self.write(old.replace("assignee: default", "assignee: shop"), "shop")
        hand_over.remember(shop, {**record, "wrote": {**record["wrote"], "kanban.default_assignee": "shop"}})
        self.write(old)
        hand_over.remember(self.paths, record)
        self.assertEqual(self.boards(*self.CHATS), ["cli"])
        self.assertTrue(hand_over.at_setup(self.paths, dry_run=True)["changed"])
        self.assertEqual(self.text(), old)
        self.assertEqual(hand_over.at_setup(self.paths), {"status": "on", "changed": True})
        for paths in (self.paths, shop):
            self.assertEqual(self.boards(*self.CHATS, *self.OTHERS, paths=paths), [*self.CHATS])
        text = self.text()
        self.assertFalse(hand_over.at_setup(self.paths)["changed"])
        self.write(text.replace("toolsets: [hermes-cli, kanban]\n", "toolsets: [hermes-cli]\n"))
        self.assertFalse(hand_over.at_setup(self.paths)["changed"], "taken out after the repair, it stays out")
        self.write(text)
        for paths in (self.paths, shop):
            hand_over.switch(paths, False)
            self.assertEqual(self.text(paths), SMALL)
        for name, now, gone in (
                ("switched off", old.replace("main_session: free", "main_session: 'off'"), ""),
                ("no board tools in the terminal", f"{old.replace(', kanban, x_search', '')}known_builtin_toolsets:\n  cli: [kanban]\n", ""),
                ("no board tools anywhere", f"{old}agent:\n  disabled_toolsets: [kanban]\n", ""),
                ("a line of OMH's taken out", old.replace("  auto_decompose: false\n", ""), "auto_decompose")):
            with self.subTest(name=name):
                self.write(now)
                hand_over.remember(self.paths, record)
                hand_over.at_setup(self.paths)
                self.assertEqual(self.text() == now, not gone)
                self.assertFalse(gone and gone in self.text(), "it is not written again")


class DoctorTests(HandOverCase):
    def found(self, running: bool = True, *connected: str) -> list[str]:
        record = {"platforms": {name: {"state": "connected"} for name in connected}} if running else None
        with mock.patch("omh.maintenance.hermes_gateway._running_gateway_record", return_value=record):
            return [f"{check.severity}: {check.message} {check.next_action}" for check in hand_over_checks(self.paths, self.text())]

    def test_it_speaks_only_when_no_worker_can_take_a_card(self) -> None:
        self.assertEqual(self.found(running=False), [], "nothing to say while the chat keeps its work")
        hand_over.switch(self.paths, True)
        self.assertEqual([row.partition(":")[0] for row in self.found()], ["ok"])
        self.assertIn("hermes gateway start", self.found(running=False)[0])
        self.write(self.text().replace("default_assignee: default", "default_assignee: gone"))
        self.assertIn("warning", self.found()[0])
        self.assertIn("`gone`", self.found()[0])
        self.write(self.text().replace("default_assignee: gone", "dispatch_in_gateway: false"))
        self.assertIn("hermes config set kanban.dispatch_in_gateway true", self.found()[0])

    def test_it_names_a_chat_that_cannot_hand_over(self) -> None:
        free = "  entries:\n    omh:\n      settings:\n        main_session: free\n"
        self.write(f"{SMALL}{free}platform_toolsets:\n  cli: [hermes-cli, kanban]\n  telegram: [web]\nknown_builtin_toolsets:\n  telegram: [kanban]\n")
        self.assertIn("ok", self.found()[0], "no messenger is connected")
        row = self.found(True, "discord", "telegram", "email", "webhook", "shop:slack")[0]
        for part in ("warning", "discord, telegram", "`omh handover on` and `hermes tools enable kanban --platform telegram` change that"):
            self.assertIn(part, row)
        self.assertNotIn("email", row)
        self.assertNotIn("shop", row, "a bot profile's chat reads another config")
        hand_over.switch(self.paths, True)
        self.assertIn("ok", self.found(True, "discord", "email")[0])
        self.write(f"{self.text()}agent:\n  disabled_toolsets: [kanban]\n")
        self.assertIn("`hermes tools enable kanban`", self.found(True, "discord")[0])


class CommandTests(HandOverCase):
    def setUp(self) -> None:
        super().setUp()
        still = mock.patch.object(setup_command, "_command_package_self_update_plan", return_value={"should_update": False, "reason": "test"})
        still.start()
        self.addCleanup(still.stop)

    def run_omh(self, *argv: str) -> tuple[int, str]:
        code, out, err = run_cli(["--omh-home", str(self.paths.omh_home), "--hermes-home", str(self.root), *argv], output_json=False)
        return code, out + err

    def setup(self, *, new_installs: bool = True) -> dict:
        with mock.patch.object(hand_over, "ON_FOR_NEW_INSTALLS", new_installs):
            code, out = self.run_omh("setup", "--no-interactive", "--no-menubar", "--json")
        self.assertEqual(code, 0, out[-2000:])
        return json.loads(out)["steps"]["hand_over"]

    def test_a_new_install_has_it_and_keeps_what_was_chosen_after(self) -> None:
        self.write(FRESH.replace("  enabled:\n    - omh\n", "  enabled: []\n"))
        self.assertEqual(self.setup()["status"], "on")
        self.assertEqual(card_contract.setting(self.root, "main_session"), "free")
        text = self.text()
        self.assertEqual(self.setup()["status"], "on")
        self.assertEqual(self.text(), text, "a second setup changes nothing")
        code, out = self.run_omh("handover", "off")
        self.assertEqual((code, card_contract.setting(self.root, "main_session")), (0, None), out)
        self.assertEqual(self.setup()["status"], "off")
        self.assertIsNone(card_contract.setting(self.root, "main_session"), "off stays off")
        self.run_omh("handover", "on")
        home = OmhPaths(omh_home=self.paths.omh_home, hermes_home=self.root.resolve())  # as every command names it
        hand_over.remember(home, {**(hand_over._recorded(home) or {}), "pending": "off"})  # an `off` that was cut short
        code, out = self.run_omh("setup", "--no-interactive", "--no-menubar")
        self.assertEqual((code, card_contract.setting(self.root, "main_session"), "project work" in out), (0, None, False), out[-900:])
        self.assertNotIn("kanban", self.text())
        self.run_omh("handover", "on")
        text = self.text()
        self.assertIn("Dry run, nothing changed", self.run_omh("handover", "off", "--dry-run")[1])
        self.assertEqual(self.text(), text)
        self.write(self.text().replace("  enabled:\n", "  disabled: [omh]\n  enabled:\n"))
        self.assertIn("hermes plugins enable omh", self.run_omh("handover", "on")[1])
        self.assertEqual(self.run_omh("uninstall", "--all")[0], 0)
        self.assertNotIn("kanban", self.text())
        self.assertNotIn("oneshot_max_children", self.text())

    def test_setup_and_update_repair_an_install_from_before(self) -> None:
        self.write(FRESH.replace("  enabled:\n    - omh\n", "  enabled: []\n").replace("  telegram: [hermes-telegram]  # phone\n", ""))
        self.setup()
        new, home = self.text(), OmhPaths(omh_home=self.paths.omh_home, hermes_home=self.root.resolve())
        record = hand_over._recorded(home)
        rows = [path for path in record["wrote"] if path == "toolsets" or path.rpartition(".")[2] in ChatTests.OTHERS]
        self.assertEqual(len(rows), 1 + len(ChatTests.OTHERS))
        for command in (["setup", "--no-interactive", "--no-menubar"], ["update"]):
            with self.subTest(command=command[0]):
                old = "".join(line for line in new.splitlines(True) if line.strip().partition(":")[0] not in {row.rpartition(".")[2] for row in rows})
                self.write(old)
                hand_over.remember(home, {**record, "wrote": {path: value for path, value in record["wrote"].items() if path not in rows}})
                code, said = self.run_omh(*command)
                self.assertEqual(code, 0)
                self.assertIn("(`hermes gateway start`); until then it does the work itself", said)
                self.assertIn("toolsets: [hermes-cli, kanban]", self.text())
                repaired = self.text()
                code, said = self.run_omh(*command)
                self.assertEqual(code, 0)
                self.assertNotIn("omh handover off", said)
                self.assertEqual(self.text(), repaired)

    def test_the_line_says_what_is_missing_while_nothing_starts_a_worker(self) -> None:
        self.write(FRESH.replace("  enabled:\n    - omh\n", "  enabled: []\n"))
        self.assertIn("hermes gateway start", self.run_omh("setup", "--no-interactive", "--no-menubar")[1])
        self.assertIn("until then it does the work itself", self.run_omh("handover", "on")[1])
        with mock.patch.object(setup_command, "gateway_is_running", return_value=True):
            self.assertNotIn("hermes gateway start", self.run_omh("handover", "on")[1])

    def test_a_trace_of_omh_or_a_choice_from_before_is_not_new(self) -> None:
        new, home = FRESH.replace("  enabled:\n    - omh\n", "  enabled: []\n"), self.paths.omh_home

        def earlier() -> None:  # what OMH 1.0.0 leaves after `omh uninstall`
            home.joinpath("runtime").mkdir(parents=True)
            home.joinpath("runtime/state.json").write_text('{"schema_version": 1, "last_setup": {"ok": true}}', encoding="utf-8")

        for name, text, before in (("off before the first setup", new, lambda: self.run_omh("handover", "off")),
                                   ("switched on in Hermes", FRESH, lambda: None), ("a setup from before", new, earlier)):
            with self.subTest(name=name):
                shutil.rmtree(home, ignore_errors=True)
                self.write(text)
                before()
                self.assertNotEqual(self.setup()["status"], "on")
                self.assertIsNone(card_contract.setting(self.root, "main_session"))

    def test_uninstall_leaves_a_choice_it_did_not_write(self) -> None:
        free = "  entries:\n    omh:\n      settings:\n        main_session: free\nplatform_toolsets:"
        self.write(FRESH.replace("platform_toolsets:", free))
        self.setup()
        self.assertEqual(self.run_omh("uninstall", "--all")[0], 0)
        self.assertEqual(card_contract.setting(self.root, "main_session"), "free")

    def test_new_is_read_before_the_first_question(self) -> None:
        self.write(FRESH.replace("  enabled:\n    - omh\n", "  enabled: []\n"))

        def answered(_args, paths, _language) -> None:
            update_state(paths, {"update_check": "off"})
            if leaves:
                raise KeyboardInterrupt

        with mock.patch.object(setup_command, "_setup_should_interact", return_value=True), mock.patch.object(
                setup_command, "_run_setup_wizard", side_effect=answered):
            leaves = True
            with self.assertRaises(KeyboardInterrupt):
                self.run_omh("setup", "--no-menubar", "--json")
            leaves = False
            self.assertEqual(self.setup()["status"], "on", "also after a first run that was left at a question")

    def test_an_install_that_is_there_already_is_only_told(self) -> None:
        self.write(SMALL.replace("  - omh\n", "  - other\n"))
        self.assertEqual(self.setup(new_installs=False)["status"], "available", "one constant decides for new installs")
        text = self.text()
        self.assertNotIn("kanban", text)
        self.assertEqual(self.setup()["status"], "available")
        self.assertEqual(self.run_omh("update")[0], 0)
        self.assertEqual(self.text(), text)

    def test_a_config_no_one_can_read_is_named_and_left_alone(self) -> None:
        broken = FRESH.encode() + b"\xff\xfe"
        (self.root / "config.yaml").write_bytes(broken)
        for argv in (["setup", "--no-interactive", "--no-menubar"], ["handover", "on"]):
            with self.subTest(argv=argv):
                code, _out, err = run_cli(["--hermes-home", str(self.root), *argv], output_json=False)
                self.assertEqual(code, 2)
                self.assertIn("config.yaml", err)
        self.assertEqual((self.root / "config.yaml").read_bytes(), broken)

    def test_another_profile_only_when_named(self) -> None:
        self.write(FRESH.replace("  enabled:\n    - omh\n", "  enabled: []\n"))
        self.setup()
        shop = self.write(SMALL.replace("  - omh\n", "  - other\n"), "shop")
        code, out = self.run_omh("handover", "on", "--profile", "shop")
        self.assertEqual((code, self.text(shop)), (2, SMALL.replace("  - omh\n", "  - other\n")))
        self.assertIn("omh apply --profile shop", out)
        self.assertEqual(self.run_omh("apply", "--profile", "shop")[0], 0)
        self.assertNotIn("kanban", self.text(shop))
        before = self.text(shop)
        main_text = self.text()
        code, out = self.run_omh("handover", "on", "--profile", "shop")
        self.assertEqual(code, 0, out)
        self.assertIn("omh handover off --profile shop", out)
        self.assertIn("default_assignee: shop", self.text(shop))
        self.write(main_text.replace("kanban:\n", "kanban:\n  dispatch_profiles: [default]\n"))
        self.assertIn("`kanban.dispatch_profiles` leaves out `shop`", self.run_omh("handover", "on", "--profile", "shop")[1], "said again when asked")
        self.write(main_text)
        self.assertEqual(self.run_omh("handover", "off", "--profile", "shop")[0], 0)
        self.assertEqual((self.text(shop), self.text()), (before, main_text))
        code, out = self.run_omh("handover", "on", "--profile", "nobody", "--json")
        self.assertEqual((code, json.loads(out)["status"]), (2, "refused"))


if __name__ == "__main__":
    unittest.main()
