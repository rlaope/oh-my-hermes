"""`omh handover on|off`: every setting the hand-over needs or none, and off gives the file back as it was."""

from __future__ import annotations

from collections.abc import Iterable
import io
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

from _cli_harness import run_cli
from _module_patch import patch_modules
from omh.commands import setup as setup_command
from omh.install import config_adapter as adapter, hand_over
from omh.install.plugin_loader_observation import managed_settings, places_with_board
from omh.maintenance.doctor import hand_over_checks
from omh.paths import OmhPaths
from omh.plugin_bundle.omh import card_contract, main_session
from omh.plugin_bundle.omh.buzz_diagnostics import _dotenv_keys
from omh.plugin_bundle.omh.delegation_backend_mode import read_backend_mode
from omh.plugin_bundle.omh.runtime_paths import config_scalar_text
from omh.plugin_bundle.omh.tools.delegate_route_tool import route_tool_needed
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


def hermes_tools(text: str, places: Iterable[str]) -> dict[str, set[str]]:
    """The toolsets of a session in each place, for somebody with an xAI login."""
    with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"HERMES_HOME": home}):
        Path(home, "config.yaml").write_text(text, encoding="utf-8")
        config = load_config()
    with mock.patch.object(hermes, "_xai_credentials_present", return_value=True):
        return {place: hermes._get_platform_tools(config, place) for place in places}


class HandOverCase(unittest.TestCase):
    def setUp(self) -> None:
        # The Hermes in this process answers, or nobody does; `AnswerTests` starts the real one.
        self.asked = mock.patch.object(hand_over, "places_with_board", side_effect=lambda text, places, _home: [
            place for place, tools in hermes_tools(text, places).items() if "kanban" in tools] if hermes else None)
        self.asked.start()
        self.addCleanup(self.asked.stop)
        self.managed: dict | None = {}  # what Hermes says that an administrator set
        said = mock.patch.object(hand_over, "managed_settings", side_effect=lambda *_: self.managed)
        said.start()
        self.addCleanup(said.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environ = mock.patch.dict(os.environ)
        environ.start()
        self.addCleanup(environ.stop)
        os.environ.pop("HERMES_TOOL_PROGRESS_MODE", None)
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

    def not_quiet(self) -> list[str]:
        return sorted(key for key in hand_over._POSTED if config_scalar_text(self.text(), ("display", "platforms", "discord", key)) != "false")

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
                self.assertEqual(read_backend_mode(self.root)["backend"], "omh", "a review runs on another maker's model")
                lists = hand_over.tool_lists(text)
                self.assertTrue(all("kanban" in tools for tools in lists.values()), lists)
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

    def test_a_chat_shows_only_its_messages_and_the_terminal_everything(self) -> None:
        def shown(chat: str, key: str) -> str | None:
            return config_scalar_text(self.text(), ("display", "platforms", chat, key))

        hand_over.switch(self.paths, True)
        self.assertEqual({chat: (shown(chat, "tool_progress"), shown(chat, "interim_assistant_messages")) for chat in hand_over._CHATS}, {
            **dict.fromkeys(("discord", "whatsapp", "matrix"), ("false", "false")), **dict.fromkeys(("telegram", "slack"), (None, "false")),
            "mattermost": ("false", None), **dict.fromkeys(("cli", "whatsapp_cloud", "signal", "bluebubbles"), (None, None))}, "the rest is quiet in Hermes itself")
        self.assertEqual([config_scalar_text(self.text(), ("display", key)) for key in hand_over._POSTED], [None, None], "what a terminal reads")
        hand_over.switch(self.paths, False)
        for own, chat, key, value in (("  tool_progress: verbose\n", "discord", "tool_progress", None),
                                      ("  platforms:\n    discord:\n      tool_progress: new\n", "discord", "tool_progress", "new"),
                                      ("  tool_progress_overrides:\n    discord: verbose\n", "discord", "tool_progress", None),
                                      ("  tool_progress_overrides:\n    discord: verbose\n", "whatsapp", "tool_progress", "false"),
                                      ("  tool_progress_overrides: {discord: verbose}\n", "discord", "tool_progress", None),
                                      ("  tool_progress_overrides:\n    {discord: verbose}\n", "discord", "tool_progress", None),
                                      ("  interim_assistant_messages: true\n", "slack", "interim_assistant_messages", None)):
            with self.subTest(own=own):
                self.write(f"{FRESH}display:\n{own}")
                hand_over.switch(self.paths, True)
                self.assertEqual(shown(chat, key), value, "what the person chose stays")
                hand_over.switch(self.paths, False)
                self.assertEqual(self.text(), f"{FRESH}display:\n{own}")

    def test_a_progress_chosen_by_environment_is_not_overridden(self) -> None:
        name = "HERMES_TOOL_PROGRESS_MODE"
        for dotenv, environ, chosen in ((f"{name}=verbose\n", {}, True), (f"export {name}='new'\n", {}, True), ("", {name: "verbose"}, True),
                                        (f"# {name}=verbose\n{name}=\nOTHER=1\n", {}, False),
                                        (f"\ufeff{name}=verbose\n", {}, True), (f"A='one\n{name}=verbose\n'\n", {}, False), (f'A="\n"\n\'{name}\' = new # x\n', {}, True),
                                        (f'{name}=verbose\n{name}=""\n', {}, False), (f'{name}="new" x\n', {}, False), (f"A='open\n{name}=new\n", {}, True)):
            with self.subTest(dotenv=dotenv, environ=environ), mock.patch.dict(os.environ, environ):
                self.write(FRESH)
                (self.root / ".env").write_text(dotenv, encoding="utf-8")
                self.assertEqual(hand_over.switch(self.paths, True)["status"], "on")
                said = [config_scalar_text(self.text(), ("display", "platforms", "discord", key)) for key in hand_over._POSTED]
                self.assertEqual(said, [None if chosen else "false", "false"], "what the model says between two calls has no such variable")
                hand_over.switch(self.paths, False)
                self.assertEqual(self.text(), FRESH)

    def test_a_choice_saved_anywhere_hermes_reads_one_stays(self) -> None:
        """The gateway exports a scalar at the root of config.yaml at its start; an administrator's folder lies over both files."""
        name, both = "HERMES_TOOL_PROGRESS_MODE", sorted(hand_over._POSTED)
        for own, files, managed, kept in (
                (f"{name}: verbose\n", {}, {}, ["tool_progress"]), (f"'{name}': new\n", {}, {}, both), ("OTHER: verbose\n", {}, {}, []),
                (f"note: |\n  {name}: verbose\n", {}, {}, []), ("", {".op.env": f"{name}=verbose\n"}, {}, ["tool_progress"]),
                ("", {"hermes-agent/.env": f"{name}=verbose\n"}, {}, ["tool_progress"]), ("", {}, {name: "verbose"}, ["tool_progress"]),
                ("", {}, {"display": {"tool_progress": False}}, ["tool_progress"]), ("", {}, {"display": {"interim_assistant_messages": True}}, both[:1]),
                ("", {}, {"display": {"tool_progress": None}, name: ""}, []), ("", {}, {"display": "ours"}, both)):
            with self.subTest(own=own, files=files, managed=managed):
                self.managed = managed
                self.write(FRESH + own)
                for path, text in files.items():
                    (self.root / path).parent.mkdir(exist_ok=True)
                    (self.root / path).write_text(text, encoding="utf-8")
                hand_over.switch(self.paths, True)
                self.assertEqual(self.not_quiet(), kept)
                hand_over.switch(self.paths, False)
                self.assertEqual(self.text(), FRESH + own)
                for path in files:
                    (self.root / path).unlink()

    def test_the_dotenv_reader_agrees_with_hermes_own(self) -> None:
        try:
            from dotenv.main import DotEnv
        except ImportError:
            self.skipTest("python-dotenv is not here")
        for text in ("A=1\n", "A='x\nB=2\n'\nC=3", 'export A="x"\r\nB= \r\nC=y # z\r\n', "A=\"x\" y\nB='it\\'s'\nC", "'A B'=1\nB=\n B = 2\nA#=1", "A='open\nB=1", "A= #x\nB=''#y"):
            with self.subTest(text=text), patch_modules({"hermes_cli": None}):
                (self.root / ".env").write_text(text, encoding="utf-8", newline="")
                said = DotEnv(None, stream=io.StringIO(text), interpolate=False).dict()
                self.assertEqual(_dotenv_keys(self.root / ".env"), {key for key, value in said.items() if (value or "").strip()})

    def test_the_words_in_a_text_are_no_choice(self) -> None:
        for own in ('display:\n  note: "my\n  tool_progress: verbose\n  here"\n', 'delegation:\n  note: "my\n  model: haiku\n  here"\n'):
            with self.subTest(own=own):
                self.write(FRESH + own)
                hand_over.switch(self.paths, True)
                self.assertIn("backend: omh", self.text())
                self.assertIn("tool_progress: false", self.text())
        self.write(f'{FRESH}display:\n  tool_progress: verbose\n  note: "my\n  tool_progress:\n  here"\n')
        hand_over.switch(self.paths, True)
        self.assertNotIn("tool_progress: false", self.text(), "the person's own line stands above the text")

    def test_brackets_below_a_key_omh_leaves_alone_refuse_nothing(self) -> None:
        for own in ("delegation:\n  fallback_providers:\n    []\n", "plugins:\n  enabled:\n    [omh]\n", "kanban:\n  notes:\n    {a: b}\n"):
            with self.subTest(own=own):
                text = FRESH.replace("plugins:\n  enabled:\n    - omh\n", own) if own.startswith("plugins") else FRESH + own
                self.assertIn(own, text)
                self.write(text)
                self.assertEqual(hand_over.switch(self.paths, True)["status"], "on")
                self.assertEqual(hand_over.switch(self.paths, False)["status"], "off")
                self.assertEqual(self.text(), text)
        for own in ("delegation:\n  {max_iterations: 3}\n", "kanban:\n  # mine\n  {max_spawn: 2}\n"):
            with self.subTest(own=own):
                self.write(FRESH + own)
                self.refused("OMH does not edit")

    def test_text_that_looks_like_yaml_is_text(self) -> None:
        prompt = "      prompt: |\n        Reply in this format:\n        [answer]\n"
        for own in (FRESH.replace("    - omh\n", f"    - omh\n  entries:\n    other:\n{prompt}"),
                    f"{FRESH}display:\n  note: |\n    In this form:\n    {{a: b}}\n",
                    f'{FRESH}display:\n  note: "my\n  platforms:\n  here"\n',
                    f"{FRESH}kanban:\n  note: |\n    default_assignee: x\n    [answer]\n"):
            with self.subTest(own=own[len(SMALL):]):
                self.write(own)
                self.assertEqual(hand_over.switch(self.paths, True)["status"], "on")
                text = self.text()
                for line in ("tool_progress: false", "default_assignee: default", "main_session: free"):
                    self.assertIn(line, text)
                note = own[own.index("note:"):] if "note:" in own else prompt
                self.assertIn(note.rstrip("\n"), text, "nothing is written into it")
                self.assertEqual(hand_over.switch(self.paths, False)["status"], "off")
                self.assertEqual(self.text(), own)

    def test_a_display_omh_cannot_edit_stays_as_it_is_and_the_work_is_handed_over(self) -> None:
        for own in ("display: {skin: mine}\n", "display: {}\n", "display: null\n", "display :\n  skin: mine\n",
                    "display:\n  platforms: {discord: {tool_progress: new}}\n", 'display:\n  platforms:\n    "discord":\n      tool_progress: new\n',
                    "display:\n  platforms:\n    {discord: {tool_progress: new}}\n", "display:\n  {skin: mine}\n"):
            for text in (f"{FRESH}{own}", f"{own}{FRESH}"):
                with self.subTest(text=text[:60], own=own):
                    self.write(text)
                    self.assertEqual(hand_over.switch(self.paths, True)["status"], "on", "quiet chats are no reason to refuse it")
                    self.assertEqual(card_contract.setting(self.root, "main_session"), "free")
                    self.assertIn(own, self.text())
                    for key in ("display", *hand_over._POSTED):
                        self.assertEqual(self.text().count(key), text.count(key), "nothing is written beside it")
                    self.assertFalse(hand_over.switch(self.paths, True)["changed"], "twice changes nothing")
                    hand_over.switch(self.paths, False)
                    self.assertEqual(self.text(), text)

    def test_an_anchor_a_quoted_section_or_one_set_twice_keeps_the_config_byte_for_byte(self) -> None:
        for own in ("display: &d\n  skin: mine\n", '"display":\n  skin: mine\n', "display:\n  skin: a\ndisplay:\n  skin: b\n"):
            for text in (f"{FRESH}{own}", f"{own}{FRESH}"):
                with self.subTest(text=text[:60], own=own):
                    self.write(text)
                    self.refused("OMH does not edit")

    def test_who_named_a_model_for_the_helpers_keeps_it(self) -> None:
        with mock.patch.dict(os.environ, {"HERMES_HOME": str(self.root)}):
            self.assertTrue(route_tool_needed())
            for own, backend in (("model: haiku", "default"), ("provider: local", "default"), ("backend: model_map", "model_map"), ("model: ''", "omh"),
                                 ("base_url: http://localhost:8001/v1", "default"), ("api_key: k", "default"), ("api_mode: codex_responses", "default"),
                                 ("reasoning_effort: low  # mine", "default"), ("service_tier: fast", "default"), ("fallback_providers: []", "default"),
                                 ("fallback_providers:\n  - provider: x\n    model: y", "default"), ("fallback_providers:\n\n    # one\n    - {provider: x, model: y}", "default"),
                                 ("request_overrides:\n    extra_body: {a: 1}", "default"), ("request_overrides: {extra_body: {a: 1}}", "default"),
                                 ("<<: *mine", "default"), ("request_overrides: {}", "omh"), ("fallback_providers: null\n  base_url: ''  # none", "omh"),
                                 ("model: # none\n  max_iterations: 3", "omh")):
                with self.subTest(own=own):
                    self.write(f"{FRESH}delegation:\n  {own}\n")
                    hand_over.switch(self.paths, True)
                    self.assertEqual(read_backend_mode(self.root)["backend"], backend)
                    self.assertEqual(route_tool_needed(), backend != "omh", "OMH then answers Hermes itself, so no turn carries that tool")
                    hand_over.switch(self.paths, False)
                    self.assertEqual(self.text(), f"{FRESH}delegation:\n  {own}\n")

    def test_what_an_administrator_set_goes_before_what_omh_would_write(self) -> None:
        """Hermes lays that config over the person's. Mutations: read the person's alone; write on where Hermes gives no answer."""
        ours = {"default_assignee": "default", "auto_decompose": False}
        for managed, backend in (({}, "omh"), ({"delegation": {"model": "haiku"}}, None), ({"delegation": {"backend": "default"}}, None),
                                 ({"delegation": {"max_iterations": 9}}, "omh"), ({"kanban": ours}, "omh")):
            with self.subTest(managed=managed):
                self.managed = managed
                self.write(FRESH)
                self.assertEqual(hand_over.switch(self.paths, True)["status"], "on")
                self.assertEqual(config_scalar_text(self.text(), ("delegation", "backend")), backend)
        self.write(FRESH)
        for managed in ({"kanban": {"default_assignee": "coder"}}, {"kanban": {"auto_decompose": True}}, {"kanban": "x"}, None):
            with self.subTest(managed=managed):
                self.managed = managed
                self.refused("administrator")

    def test_an_administrator_who_says_what_the_person_chose_is_no_reason_to_refuse(self) -> None:
        """A text is on for Hermes, whatever it says, also one from a variable. Mutation: compare with what OMH would write into an empty config."""
        self.assertEqual(hand_over.switch(self.write(SMALL, "coder"), True)["status"], "on")
        for own, managed, fits in (("default_assignee: coder", {"default_assignee": "Coder"}, True), ("default_assignee: coder", {"default_assignee": "default"}, False),
                                   ("auto_decompose: yes", {"auto_decompose": True}, True), ("auto_decompose: true", {"auto_decompose": False}, True),
                                   ("auto_decompose: false", {"auto_decompose": True}, False),
                                   ("auto_decompose: 'off'", {"auto_decompose": "off"}, True), ('auto_decompose: "false"  # mine', {"auto_decompose": True}, True), ("auto_decompose: 0", {"auto_decompose": True}, False),
                                   ("auto_decompose: null", {"auto_decompose": True}, False), ("auto_decompose: ''", {"auto_decompose": True}, False), ("auto_decompose: no  # 'mine'", {"auto_decompose": "off"}, False),
                                   ("max_spawn: 2", {"auto_decompose": False}, True), ("max_spawn: 2", {"auto_decompose": "off"}, False)):
            with self.subTest(own=own, managed=managed):
                self.managed = {"kanban": managed}
                hand_over.remember(self.paths, {})  # each a config OMH has not written to
                self.write(f"{FRESH}\nkanban:\n  {own}\n")
                if fits:
                    self.assertEqual(hand_over.switch(self.paths, True)["status"], "on")
                    self.assertIn(own, self.text())
                else:
                    self.refused("administrator")

    def test_on_again_follows_what_was_chosen_since(self) -> None:
        """Its own unchanged lines go where they would not be written now. Mutations: keep them; take a changed one; judge by its own `backend`."""
        shown, quiet = "  tool_progress: all\n", "      tool_progress: false\n"
        for old, new, managed, gone, stay in (
                ("delegation:\n", "delegation:\n  model: haiku\n", {}, ("backend: omh",), ("oneshot_max_children: 3", quiet)),
                ("display:\n", f"display:\n{shown}", {}, (quiet,), ("interim_assistant_messages: false", "backend: omh")),
                ("model:\n", "HERMES_TOOL_PROGRESS_MODE: all\nmodel:\n", {}, (quiet,), ("interim_assistant_messages: false",)),
                ("default_assignee: default", "default_assignee: coder", {}, ("backend: omh", "oneshot_max_children: 3"), (quiet, "default_assignee: coder")),
                ("model:\n", "model:\n", {"delegation": {"model": "haiku"}, "display": {"interim_assistant_messages": True}}, ("backend: omh", "interim_assistant_messages: false"), (quiet,)),
                ("backend: omh", "backend: default\n  model: haiku", {}, ("backend: omh",), ("backend: default",)),
                (f"    discord:\n{quiet}", "    discord:\n      tool_progress: new\n", {}, (), ("tool_progress: new", quiet))):
            with self.subTest(new=new, managed=managed):
                self.managed = {}
                self.assertEqual(hand_over.switch(self.write(SMALL, "coder"), True)["status"], "on")
                self.write(FRESH)
                hand_over.switch(self.paths, True)
                self.assertIn(old, self.text())
                self.write(self.text().replace(old, new, 1))
                self.managed = managed
                self.assertEqual(hand_over.switch(self.paths, True), {"status": "on", "changed": bool(gone) and "backend: default" not in stay})
                for line in gone:
                    self.assertNotIn(line, self.text())
                for line in stay:
                    self.assertIn(line, self.text())
                self.assertFalse(hand_over.switch(self.paths, True)["changed"], "twice changes nothing")
                hand_over.switch(self.paths, False)
                self.assertNotIn("false", self.text())

    def test_quotes_that_make_a_text_of_what_omh_wrote_are_the_persons_edit(self) -> None:
        """Whose a line is follows from its value as Hermes types it. Mutations: strip every quote; count every quote; count them for the switch alone."""
        for line, edit, theirs in (("auto_decompose: false", 'auto_decompose: "false"', True), ("auto_decompose: false", "auto_decompose: 'false'  # mine", True),
                                   ("oneshot_max_children: 3", "oneshot_max_children: '3'", True), ("tool_progress: false", 'tool_progress: "false"', True),
                                   ("interim_assistant_messages: false", "interim_assistant_messages: 'false'", True), ("auto_decompose: false", "auto_decompose: false  # mine", False),
                                   ("default_assignee: default", "default_assignee: 'default'", False), ("main_session: free", 'main_session: "free"', False)):
            with self.subTest(edit=edit):
                self.managed = {}
                self.write(FRESH)
                hand_over.remember(self.paths, {})
                hand_over.switch(self.paths, True)
                self.assertIn(line, self.text())
                self.write(self.text().replace(line, edit, 1).replace("delegation:\n", "delegation:\n  provider: local\n"))
                self.managed = {"kanban": {"auto_decompose": theirs and line.startswith("auto")}}  # the same as the person's
                self.assertEqual(hand_over.switch(self.paths, True), {"status": "on", "changed": True})
                self.assertIn(edit, self.text())
                self.assertNotIn("backend: omh", self.text(), "outdated since the person named a provider")
                self.assertFalse(hand_over.switch(self.paths, True)["changed"], "twice changes nothing")
                self.assertEqual(hand_over.switch(self.paths, False)["status"], "off")
                self.assertEqual(edit in self.text(), theirs)
        self.write(FRESH)
        hand_over.switch(self.paths, True)
        self.write(self.text().replace("backend: omh", "backend: 'omh'\n  provider: local"))
        hand_over.switch(self.paths, True)
        self.assertNotIn("backend", self.text(), "the same text in quotes is still OMH's")
        self.managed = {"kanban": {"auto_decompose": True}}
        self.refused("administrator")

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
                self.write(self.text().replace("cli: [hermes-cli, kanban, x_search]", f"cli: {wrapped}"))
                self.assertEqual(hand_over.switch(self.paths, False)["status"], "off")
                self.assertEqual("".join(self.text().split()), "".join(FRESH.replace("[hermes-cli]", left).split()))
        self.write(FRESH)
        hand_over.switch(self.paths, True)
        noted = self.text().replace("cli: [hermes-cli, kanban, x_search]", "cli: [hermes-cli,  # mine\n    kanban, x_search]")
        self.write(noted)
        self.assertEqual(hand_over.switch(self.paths, False)["status"], "refused", "it does not say off while its tools are still there")
        self.assertEqual(self.text(), noted)


class ChatTests(HandOverCase):
    """Every chat OMH knows can file a card, connected before or after; no other place can, whatever Hermes or a person adds or takes out."""

    MACHINES = ("email", "webhook", "api_server", "cron", "a2a", "acp", "msgraph_webhook")
    UNKNOWN = ("irc", "homeassistant", "a_later_one")

    def tools(self, *places: str) -> dict[str, set[str]]:
        """The toolsets a session there gets: Hermes' answer where it is installed, else its rule."""
        lists = hand_over.tool_lists(self.text())
        return hermes_tools(self.text(), places) if hermes else {
            place: {*(lists.get(place) or ["hermes-cli"])} - {f"hermes-{place}", "x_search"} | {"hermes-cli"} for place in places}

    def boards(self, *places: str) -> list[str]:
        return [place for place, tools in self.tools(*places).items() if "kanban" in tools]

    def test_every_chat_omh_knows_gets_the_board_and_nothing_else(self) -> None:
        chats = hand_over._CHATS
        self.assertFalse({*chats} & {*main_session._MACHINES, main_session._ANYBODY}, "where `main_session` hands nothing over")
        saved = "platform_toolsets:\n  cli: [hermes-cli]\n"
        for name, before in {
                "none connected": SMALL, "Discord connected, no list": f"{SMALL}discord:\n  auto_thread: false\n",
                "a list for some": f"{SMALL}{saved}  discord: [hermes-discord]\n  telegram: [web, file]\n  slack: [hermes-slack]\n",
                "their own `toolsets`": f"{SMALL}toolsets: [web, hermes-cli]  # mine\n{saved}"}.items():
            with self.subTest(name=name):
                self.write(before)
                had = self.tools(*chats)
                self.assertEqual(self.boards(*chats), [])
                self.assertEqual(hand_over.switch(self.paths, True)["status"], "on")
                self.assertEqual(self.tools(*chats), {chat: {*tools, "kanban"} for chat, tools in had.items()})
                hand_over.switch(self.paths, False)
                self.assertEqual(self.text(), before)

    def test_a_place_omh_does_not_know_gets_no_board(self) -> None:
        # A card starts a worker with a shell, which a webhook has none of on purpose.
        for name, lists in {"no lists": "", "without a value": "platform_toolsets:\n  webhook:\n  irc: null\n",
                            "lists of their own": "platform_toolsets:\n  webhook: [web]\n  irc: [hermes-irc]\n  homeassistant: [web]\n  msgraph_webhook: [web]\n"}.items():
            with self.subTest(name=name):
                self.write(f"{SMALL}{lists}")
                places = (*self.MACHINES, *self.UNKNOWN)
                had, noted = self.tools(*places), hand_over.tool_lists(self.text())
                hand_over.switch(self.paths, True)
                self.assertEqual(self.tools(*places), had)
                self.assertEqual({place: hand_over.tool_lists(self.text()).get(place) for place in noted}, noted)
                on = self.text()
                for chat in hand_over._CHATS:  # a line the person takes out gives nothing to anybody
                    self.write("".join(line for line in on.splitlines(True) if not line.startswith(f"  {chat}: ")))
                    self.assertEqual(self.boards(chat, *places), [])

    def test_who_gave_the_board_to_a_machine_keeps_it_there(self) -> None:
        before = f"{SMALL}platform_toolsets:\n  webhook: [web, kanban]\ntoolsets: [hermes-cli, kanban]\n"
        self.write(before)
        had = self.tools(*self.MACHINES)
        hand_over.switch(self.paths, True)
        self.assertEqual(self.tools(*self.MACHINES), had)
        self.assertIn("  webhook: [web, kanban]\n", self.text())
        hand_over.switch(self.paths, False)
        self.assertEqual(self.text(), before)

    def test_what_the_person_switched_off_stays_off(self) -> None:
        before = f"{SMALL}platform_toolsets:\n  telegram: [web, file]\n  slack: []\nknown_builtin_toolsets:\n  telegram: [kanban, web, file]\n"
        self.write(before)
        hand_over.switch(self.paths, True)
        self.assertEqual(self.boards("cli", "discord", "telegram", "slack"), ["cli", "discord"])
        hand_over.switch(self.paths, False)
        self.assertEqual(self.text(), before)

    def save(self, place: str, *, add: str = "", drop: str = "") -> None:
        """What `hermes tools` saves: every toolset by name, and which ones it offered."""
        named = {"browser", "terminal", add, *hand_over.tool_lists(self.text())[place]} - {"", "hermes-cli", drop}
        lines = "".join(f"  - {tool}\n" for tool in sorted(named))
        offered = f"known_builtin_toolsets:\n  {place}:\n    - browser\n    - file\n    - kanban\n    - web\n    - x_search\n"
        self.write(re.sub(rf"(?m)^  {place}: .*\n", f"  {place}:\n{lines}", self.text()) + offered)

    def test_off_and_on_again_brings_an_install_from_main_up_to_date(self) -> None:
        # What main wrote until now: `kanban` in every saved list, a webhook's too, one for `cli`, and nothing for another messenger.
        old = (f"{SMALL}  entries:\n    omh:\n      settings:\n        main_session: free\nplatform_toolsets:\n  telegram: [web, kanban]\n  webhook: [web, kanban]\n"
               "  cli: [hermes-cli, kanban, x_search]\n\nkanban:\n  default_assignee: default\n  auto_decompose: false\n\ndelegation:\n  oneshot_max_children: 3\n")
        record = {"wrote": {"plugins.entries.omh.settings.main_session": "free", "kanban.default_assignee": "default", "kanban.auto_decompose": "false",
                            "delegation.oneshot_max_children": "3", "platform_toolsets.cli": "[hermes-cli, kanban, x_search]",
                            "platform_toolsets.telegram": ["kanban"], "platform_toolsets.webhook": ["kanban"]},
                  "made": ["plugins.entries", "plugins.entries.omh", "plugins.entries.omh.settings", "kanban", "delegation"]}
        for name, edit in {"as main left it": lambda: None, "file added to Telegram": lambda: self.save("telegram", add="file"),
                           "the terminal's tools saved": lambda: self.save("cli"), "X search taken out": lambda: self.save("cli", drop="x_search")}.items():
            with self.subTest(name=name):
                self.write(old)
                hand_over.remember(self.paths, record)
                edit()
                self.assertEqual("kanban" in hand_over.tool_lists(self.text())["telegram"], True)
                had = {place: hand_over.tool_lists(self.text())[place] for place in ("cli", "telegram")}
                self.assertEqual(hand_over.switch(self.paths, False)["status"], "off")
                self.assertEqual(self.boards(*hand_over._CHATS, "webhook"), [])
                self.assertEqual(hand_over.switch(self.paths, True), {"status": "on", "changed": True})
                self.assertEqual(self.boards(*hand_over._CHATS, "webhook"), [*hand_over._CHATS])
                now = hand_over.tool_lists(self.text())
                self.assertEqual({place: {*now[place]} for place in had}, {place: {*tools} for place, tools in had.items()}, "every other tool stays, X search too")
        self.write(FRESH)
        hand_over.remember(self.paths, {})
        hand_over.switch(self.paths, True)
        self.save("cli", drop="kanban")
        saved = hand_over.tool_lists(self.text())["cli"]
        hand_over.switch(self.paths, False)
        self.assertEqual(hand_over.tool_lists(self.text())["cli"], saved)
        self.refused("`hermes tools enable kanban`")

    def test_off_after_an_edit_by_hand_takes_its_tools_out(self) -> None:
        offered = f"{SMALL}known_builtin_toolsets:\n  cli: [kanban, web]\n"  # and no list: an edit by hand is not a save
        self.write(offered)
        hand_over.switch(self.paths, True)
        self.write(self.text().replace("cli: [hermes-cli, ", "cli: [hermes-cli, web, "))
        hand_over.switch(self.paths, False)
        self.assertEqual(self.text(), f"{offered}\nplatform_toolsets:\n  cli: [hermes-cli, web]\n")
        self.write(offered)
        hand_over.remember(self.paths, {})
        hand_over.switch(self.paths, True)
        self.write(self.text().replace("cli: [hermes-cli, ", "cli: [\n    hermes-cli, "))
        hand_over.switch(self.paths, False)
        self.assertEqual(hand_over.tool_lists(self.text()), {"cli": ["hermes-cli"]})
        self.write(FRESH)
        hand_over.remember(self.paths, {})
        hand_over.switch(self.paths, True)
        self.write(self.text().replace("cli: [hermes-cli, kanban, x_search]", "cli: [kanban]"))
        hand_over.switch(self.paths, False)
        self.assertEqual(self.text(), FRESH.replace("[hermes-cli]", "[]"))

    def test_off_opens_no_tools_where_only_the_board_was_left(self) -> None:
        # Hermes gives a chat whose key has no value every default tool, the shell too.
        for row in ("  telegram:  # phone\n    - web\n    # and\n", "  telegram:\n  - web\n", "  telegram: [web]\n"):
            with self.subTest(row=row):
                self.write(f"{SMALL}platform_toolsets:\n{row}  slack: [web]\n")
                hand_over.switch(self.paths, True)
                self.write(self.text().replace("    - web\n", "").replace("  - web\n", "").replace("telegram: [web, ", "telegram: ["))
                self.assertEqual(hand_over.tool_lists(self.text())["telegram"], ["kanban"])
                hand_over.switch(self.paths, False)
                self.assertRegex(self.text(), r"  telegram: \[\]")
                self.assertEqual(hand_over.tool_lists(self.text())["slack"], ["web"])

    def test_on_again_writes_a_line_that_was_taken_out(self) -> None:
        hand_over.switch(self.paths, True)
        on = self.text()
        for line in ("  auto_decompose: false\n", "  discord: [hermes-cli, kanban, x_search]\n"):
            with self.subTest(line=line):
                self.write(on.replace(line, ""))
                self.assertEqual(hand_over.switch(self.paths, True), {"status": "on", "changed": True})
                self.assertIn(line, self.text())
                hand_over.switch(self.paths, False)
                self.assertEqual(self.text(), FRESH)
                hand_over.switch(self.paths, True)

    def test_a_list_over_several_lines_is_read_whole(self) -> None:
        self.write(f"{SMALL}kanban:\n  dispatch_profiles: [sage,\n    coder]\n")
        self.refused("`kanban.dispatch_profiles` leaves out `default`")
        self.write(f"{SMALL}kanban:\n  dispatch_profiles: [sage,\n    Default]\n")
        self.assertEqual(hand_over.switch(self.paths, True)["status"], "on")


class AnswerTests(HandOverCase):
    """Whether the board is switched off is Hermes' answer: it reads more forms than a line shows."""

    OFF = ("agent: {disabled_toolsets: kanban}", "agent: {disabled_toolsets: [tts, kanban]}", "agent:\n  disabled_toolsets: \"['kanban']\"",
           "agent:\n  disabled_toolsets: |\n    kanban", "agent:\n  disabled_toolsets:\n    kanban", "x: &off [kanban]\nagent:\n  disabled_toolsets: *off",
           "agent:\n  disabled_toolsets: [tts,  # mine\n    kanban]")
    ONLY_HERMES_KNOWS = "agent:\n  disabled_toolsets: [all]"

    def test_a_board_that_is_off_is_not_said_to_be_on(self) -> None:
        free = "  entries:\n    omh:\n      settings:\n        main_session: free\nplatform_toolsets:\n  cli: [hermes-cli, kanban]\n"
        for form in (*self.OFF, *([self.ONLY_HERMES_KNOWS] if hermes else [])):
            with self.subTest(form=form):
                self.write(f"{SMALL}{form}\n")
                self.refused("config.yaml" if "&off" in form else "`hermes tools enable kanban`")
                self.write(f"{SMALL}{free}{form}\n")
                self.assertIn("warning", DoctorTests.found(self)[0])
        self.write(f"{SMALL}agent:\n  disabled_toolsets:  # kanban\n    - tts\n  note: kanban\n")
        self.assertEqual(hand_over.switch(self.paths, True)["status"], "on")
        self.assertIn("ok", DoctorTests.found(self)[0])

    @unittest.skipUnless(hermes, "asks the Hermes that is installed")
    def test_hermes_own_python_is_asked(self) -> None:
        self.asked.stop()
        with mock.patch.dict(os.environ, {"HERMES_PYTHON": sys.executable}):
            self.assertEqual(places_with_board("toolsets: [kanban]\nplatform_toolsets:\n  cli: [web]\n", ["cli", "irc"], self.root), ["irc"])
            self.write(f"{SMALL}{self.OFF[0]}\n")
            self.refused("`hermes tools enable kanban`")
        self.asked.start()

    def test_a_choice_counts_however_it_is_written(self) -> None:
        """Hermes' own parser says what an administrator wrote. Mutation: read lines, and a spelling nobody thought of is overridden."""
        def asked(keys: Iterable[str], _home: Path) -> dict | None:
            return managed_settings(keys, Path.home() / ".hermes")  # only its code is used there

        managed, nothing, both = self.root / "managed", (), ("interim_assistant_messages", "tool_progress")
        managed.mkdir()
        progress = [text.format("tool_progress", "all") for text in (
            "display:\n  !!str {}: {}\n", "display:\n  &a {}: {}\n", "display:\n  ? {}\n  : {}\n", '"display":\n  "\\u0074ool_progress": {1}\n', "display: !!map\n  {}: {}\n",
            "x: &d {{{}: {}}}\ndisplay: *d\n", "x: &d {{{}: {}}}\ndisplay:\n  <<: *d\n", "x: &d display\n*d :\n  {}: {}\n", "--- {{display: {{{}: {}}}}}\n")]
        model, worker = (['"delegation":\n  !!str model: haiku\n', "x: &d {model: haiku}\ndelegation:\n  <<: *d\n"],
                         ["kanban:\n  !!str default_assignee: coder\n", "!!str kanban:\n  default_assignee: coder\n", "x: &d {default_assignee: coder}\nkanban: *d\n"])
        with mock.patch.object(hand_over, "managed_settings", asked), mock.patch.dict(os.environ, {"HERMES_MANAGED_DIR": str(managed)}):
            if asked((), self.root) is None:
                self.skipTest("asks the Hermes that is installed")
            for text, quiet in ((SMALL, nothing), *((text, both[1:]) for text in progress), ("display: ours\n", both)):
                with self.subTest(administrator=text):
                    (managed / "config.yaml").write_text(text, encoding="utf-8")
                    self.write(FRESH)
                    self.assertEqual((hand_over.switch(self.paths, True)["status"], self.not_quiet()), ("on", [*quiet]))
            for text in model:
                with self.subTest(administrator=text):
                    (managed / "config.yaml").write_text(text, encoding="utf-8")
                    self.write(FRESH)
                    self.assertEqual(hand_over.switch(self.paths, True)["status"], "on")
                    self.assertNotIn("backend: omh", self.text())
            self.write(FRESH)
            for text in (*worker, "x: [\n"):
                with self.subTest(administrator=text):
                    (managed / "config.yaml").write_text(text, encoding="utf-8")
                    self.refused("administrator")
            (managed / "config.yaml").unlink()
            (managed / ".env").write_text("HERMES_TOOL_PROGRESS_MODE=new\n", encoding="utf-8")
            hand_over.switch(self.paths, True)
            self.assertEqual(self.not_quiet(), ["tool_progress"])
            (managed / ".env").unlink()
        with mock.patch.object(hand_over, "managed_settings", managed_settings), mock.patch.dict(os.environ, {"HERMES_MANAGED_DIR": str(managed), "PATH": "", "HOME": str(self.root),
                                                                                                                     "USERPROFILE": str(self.root)}):
            self.refused("Hermes did not say")
            os.environ["HERMES_MANAGED_DIR"] = str(managed / "none")
            self.assertEqual(managed_settings((), self.root), {} if not Path("/etc/hermes").is_dir() else None)
        for default, texts in ((" tool_progress: false", progress[:-1]), ("backend: omh", model), ("default_assignee: default", worker)):
            for own in texts:  # in the person's OMH edits only what it can read
                with self.subTest(person=own):
                    self.write(FRESH + own)
                    hand_over.switch(self.paths, True)
                    self.assertNotIn(default, self.text())

    def test_a_name_from_a_variable_is_the_one_hermes_resolves(self) -> None:
        """An administrator's and a person's, from the environment or an env file. Mutations: compare it as written; show what it stands for."""
        managed = self.root / "managed"
        managed.mkdir()
        coder = self.write(SMALL, "coder")
        code = Path.home() / ".hermes" / "hermes-agent"  # only its code is used there
        variables = {"HERMES_MANAGED_DIR": str(managed), "WORKER": "Default", "SPLIT": "false", "NONE": "", "A_KEY": "sk-not-to-be-seen"}
        with mock.patch.object(hand_over, "managed_settings", managed_settings), mock.patch.dict(os.environ, variables), mock.patch.multiple(
                "omh.install.plugin_loader_observation", resolve_hermes_code_root=lambda _home: code,
                _places=lambda home, words: [str(home), str(self.root), *words]):  # no env file beside that code is read
            if managed_settings((), self.root) is None:
                self.skipTest("asks the Hermes that is installed")
            self.assertEqual(hand_over.switch(coder, True)["status"], "on")
            for text, person, on in (("default_assignee: ${WORKER}", "", True), ("default_assignee: '${env:WORKER}'", "", True),
                                     ("default_assignee: ${WORKER}", "default_assignee: coder", False), ("default_assignee: ${UNSET_HERE}", "", False),
                                     ("auto_decompose: ${SPLIT}", "", False), ("auto_decompose: ${NONE}", "", True),
                                     ("default_assignee: ${FROM_FILE}", "", True), ("max_spawn: 2", "dispatch_profiles: ['${WORKER}']", True),
                                     ("max_spawn: 2", "dispatch_profiles:\n    - ${A_KEY}", False), ("max_spawn: 2", "default_assignee: ${WORKER}", True),
                                     ("max_spawn: 2", "dispatch_in_gateway: ${SPLIT}", True)):
                with self.subTest(administrator=text, person=person):
                    (managed / "config.yaml").write_text(f"kanban:\n  {text}\n", encoding="utf-8")
                    (self.root / ".env").write_text("FROM_FILE=default\n", encoding="utf-8")
                    self.write(f"{FRESH}kanban:\n  {person}\n" if person else FRESH)
                    if on:
                        self.assertEqual(hand_over.switch(self.paths, True)["status"], "on")
                        self.assertIn(person, self.text())
                    else:
                        self.refused("administrator" if "max_spawn" not in text else "dispatch_profiles")
            (managed / "config.yaml").write_text("delegation:\n  api_key: ${A_KEY}\n  model: ${NONE}\n", encoding="utf-8")
            self.assertEqual(managed_settings(("delegation",), self.root), {"delegation": {"api_key": True, "model": ""}})
            (managed / "config.yaml").unlink()
            self.write(f"{FRESH}kanban:\n  default_assignee: ${{A_KEY}}\n")
            self.refused("`${A_KEY}`, and there is no such profile")
            self.assertNotIn(variables["A_KEY"], json.dumps(hand_over.switch(self.paths, True)))

    def test_a_chat_names_the_worker_hermes_resolves(self) -> None:
        """In Hermes the plugin asks it directly. Mutation: name the chat's own profile for a variable."""
        self.write("kanban:\n  default_assignee: ${WORKER}\n")
        config = types.SimpleNamespace(_expand_env_vars=lambda text: text.replace("${WORKER}", "Coder"))
        with patch_modules({"hermes_cli": types.SimpleNamespace(config=config), "hermes_cli.config": config}):
            self.assertEqual(card_contract.worker(self.root), "coder")

    def test_no_answer_is_none(self) -> None:
        for name, more in {"no Hermes": {}, "no such file": {"HERMES_PYTHON": str(self.root / "none")}}.items():
            with self.subTest(name=name), mock.patch.dict(os.environ, {"PATH": "", "HOME": str(self.root), "USERPROFILE": str(self.root), **more}):
                self.assertIsNone(places_with_board("", ["cli"], self.root))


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

    def test_it_names_a_chat_that_cannot_hand_over_and_what_helps(self) -> None:
        # The lists an install from main has: one for the terminal, and Telegram's saved without the board.
        free = "  entries:\n    omh:\n      settings:\n        main_session: free\n"
        self.write(f"{SMALL}{free}platform_toolsets:\n  cli: [hermes-cli, kanban]\n  telegram: [web]\n")
        self.assertIn("ok", self.found()[0], "no messenger is connected")
        self.assertIn("ok", self.found(True, "webhook", "email", "homeassistant", "shop:slack")[0], "nobody hands work over there, and a bot's chat reads another config")
        again, telegram, irc = "`omh handover off` and then `omh handover on`", "`hermes tools enable kanban --platform telegram`", "`hermes tools enable kanban --platform irc`"
        for connected, said, helps in ((("discord",), "in: discord", again), (("telegram",), "in: telegram", telegram), (("irc",), "in: irc", f"{irc}, if only people you trust write there"),
                                       (("discord", "slack", "telegram"), "in: discord, slack, telegram", f"{again}; {telegram}")):
            with self.subTest(connected=connected):
                row = self.found(True, *connected)[0]
                self.assertTrue(row.startswith("warning") and row.endswith(helps) and said in row, row)
        hand_over.switch(self.paths, False)
        hand_over.switch(self.paths, True)
        self.assertIn("ok", self.found(True, "discord", "telegram", "slack")[0])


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
                setup_command, "_ask_mcp_host_choice", side_effect=answered):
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
