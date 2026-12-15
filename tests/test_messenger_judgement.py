"""Model judgement in a Slack or Discord room where Hermes lets a silence marker stand."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import tempfile
import time
import unicodedata
import unittest
from contextvars import ContextVar
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

from _module_patch import patch_modules
from omh.plugin_bundle.omh import messenger_gate as gate
from omh.plugin_bundle.omh import messenger_judgement as judge
from omh.plugin_bundle.omh.hooks import llm_hooks, result_transforms

BOT = "UBOT"


def _schedule_like_hermes(coro, loop, **_kwargs):
    """`agent.async_utils.safe_schedule_threadsafe`: None and a closed coroutine when the loop is gone."""
    try:
        return asyncio.run_coroutine_threadsafe(coro, loop)
    except RuntimeError:
        coro.close()
        return None


def _reads_as_silence(text):
    """`gateway.response_filters.is_intentional_silence_response`: up to 64 characters, case and inner space folded,
    and edge Unicode punctuation stripped, which takes `-` and `•` but not `>`, a backtick or an emoji."""
    def edge(char):
        return char not in "[]" and unicodedata.category(char).startswith("P")

    stripped = text.strip() if isinstance(text, str) else ""
    if not 0 < len(stripped) <= 64:
        return False
    start, end = 0, len(stripped)
    while start < end and edge(stripped[start]):
        start += 1
    while end > start and edge(stripped[end - 1]):
        end -= 1
    forms = (stripped, stripped[start:end])
    return any(" ".join(form.strip().upper().split()) in {"[SILENT]", "SILENT", "NO_REPLY", "NO REPLY", "[静默]", "静默", "[沉默]", "沉默"}
               for form in forms)


def hermes_modules(*, platform="slack", chat_type="thread", chat_id="C1", thread_id="171.1", profile="", config=None,
                   with_display_config=False, with_stream_loader=False):
    """Stand-ins for Hermes' `gateway.session_context` and `gateway.response_filters`."""
    context = ModuleType("gateway.session_context")
    for name, value in (("_SESSION_PROFILE", profile), ("_SESSION_PLATFORM", platform), ("_SESSION_CHAT_ID", chat_id),
                        ("_SESSION_THREAD_ID", thread_id), ("_SESSION_CHAT_TYPE", chat_type)):
        var = ContextVar(name)
        var.set(value)
        vars(context)[name] = var
    filters = ModuleType("gateway.response_filters")
    filters.is_intentional_silence_response = _reads_as_silence
    run = ModuleType("gateway.run")
    run._load_gateway_config = lambda path: config if config is not None else {"model": {"default": "m"}}
    package = ModuleType("gateway")
    package.session_context = context
    package.response_filters = filters
    package.run = run
    patched = {
        "gateway": package, "gateway.session_context": context, "gateway.response_filters": filters,
        "gateway.run": run,
    }
    if with_display_config:
        run._platform_config_key = lambda plat: str(getattr(plat, "value", plat) or "").strip().lower()
        display_config = ModuleType("gateway.display_config")

        def _resolve(cfg, plat_key, setting):
            plats = (cfg.get("display") or {}).get("platforms") if isinstance(cfg, dict) else None
            plat = plats.get(plat_key) if isinstance(plats, dict) else None
            return plat.get(setting) if isinstance(plat, dict) else None

        display_config.resolve_display_setting = _resolve
        package.display_config = display_config
        patched["gateway.display_config"] = display_config
    if with_stream_loader:
        loaders = ModuleType("gateway.run_config_loaders")

        def _scfg(runner, source):
            cfg = getattr(runner, "config", None)
            if getattr(cfg, "multiplex_profiles", False) is True and source is not None:
                rt = getattr(source, "profile", None)
                if rt and rt != (getattr(runner, "_primary_profile_name", None) or "default"):
                    cfg = (getattr(runner, "_profile_configs", None) or {}).get(rt, cfg)
            return getattr(cfg, "streaming", None)

        loaders.streaming_config_for_source = _scfg
        package.run_config_loaders = loaders
        patched["gateway.run_config_loaders"] = loaders
    async_utils = ModuleType("agent.async_utils")
    async_utils.safe_schedule_threadsafe = _schedule_like_hermes
    agent = ModuleType("agent")
    agent.async_utils = async_utils
    patched["agent"] = agent
    patched["agent.async_utils"] = async_utils
    return patch_modules(patched)


def judged_gateway(adapter, *, allow=True, streaming=False, capable=True, loop=None):
    gateway = SimpleNamespace(
        adapters={}, _adapter_for_source=lambda source: adapter,
        config=SimpleNamespace(streaming=SimpleNamespace(globally_enabled=streaming)),
        _gateway_loop=loop,
    )
    if capable:
        gateway._room_allow_silence = lambda source: allow
        gateway._silence_allowed_for_source = lambda *args: True
    return gateway


def event(text, *, chat_type="thread", thread_id="171.1", raw_text=None):
    source = SimpleNamespace(platform=SimpleNamespace(value="slack"), chat_id="C1", thread_id=thread_id,
                             chat_type=chat_type, user_id="U9", profile=None)
    return SimpleNamespace(text=text, source=source, raw_message={"text": raw_text or text, "team": "T1"},
                           message_id="171.2", reply_to_is_own_message=False, reply_expected=None, internal=False)


class Reactions:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def add(self, *args):
        self.calls.append(args)
        return True


class StoreReset(unittest.TestCase):
    def setUp(self) -> None:
        judge._rooms.clear()
        judge._turns.clear()
        judge._worked.clear()
        judge._silence_rooms.clear()
        self.addCleanup(judge._rooms.clear)
        self.addCleanup(judge._turns.clear)
        self.addCleanup(judge._worked.clear)
        self.addCleanup(judge._silence_rooms.clear)
        hermes = hermes_modules()
        hermes.start()
        self.addCleanup(hermes.stop)
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.reactions = Reactions()
        self.adapter = SimpleNamespace(_team_bot_user_ids={"T1": BOT}, _add_reaction=self.reactions.add)

    def gate(self, message, gateway):
        return gate.gate_event(message, gateway, hermes_home=self.home / "hermes", omh_home=self.home / "omh")


# Tokens in a list, a quote, a table or a fence are shown, not said: a real answer listing them.
SHOWN_TOKEN_LINES = (
    "- [SILENT]\n- [SHUTUP]", "• [SILENT]\n• [SHUTUP]", "– [SILENT]\n– [SHUTUP]", "· [SHUTUP]\n· [SILENT]",
    "◦ [SILENT]\n◦ [SHUTUP]", "▪ [SILENT]\n▪ [SHUTUP]", "-[SILENT]\n-[SHUTUP]", "- [SILENT]\n[SHUTUP]",
    "•[SILENT]\n•[SHUTUP]", ">[SILENT]\n>[SHUTUP]", "|[SILENT]|\n|[SHUTUP]|",
    "> [SILENT]\n> [SHUTUP]", "> - [SILENT]\n> - [SHUTUP]", "| [SILENT] |\n| [SHUTUP] |",
    "```\n[SILENT]\n[SHUTUP]\n```", "```text\n[SILENT]\n[SHUTUP]\n```", "```\n[SILENT]\n[SILENT]\n```",
)
# A fence's opening line with words after its first: they are the answer, so the token shows.
PROSE_FENCE_OPENINGS = ("```Done for today\n[SHUTUP]\n```", "```Okay, going quiet\n[SHUTUP]\n```",
                        "```Not for me\n[SILENT]\n```")


class TokenTests(unittest.TestCase):
    def test_a_whole_reply_token_is_the_marker(self) -> None:
        zero_width, bom = chr(0x200b), chr(0xfeff)
        for text in ("[SHUTUP]", "  [shutup]\n", "*[SHUTUP]*", "[SHUTUP].", "[Shut Up]", "[SHUT_UP]", "`[SHUTUP]`",
                     "```\n[SHUTUP]\n```", "```text\n[SHUTUP]\n```", "```c++\n[SHUTUP]\n```", "``` objective-c\n[SHUTUP]\n```",
                     # One word after the ticks is the fence's label in any script, whatever its marks.
                     "```완료\n[SHUTUP]\n```", "```了解\n[SHUTUP]\n```", "```Okay!\n[SHUTUP]\n```", "```Done.\n[SHUTUP]\n```",
                     "```text:\n[SHUTUP]\n```",
                     "~~[SHUTUP]~~", "［SHUTUP］", "[ SHUTUP ]",
                     "\U0001fae1 [SHUTUP]", zero_width + "[SHUTUP]", bom + "[SHUTUP]",
                     "[SHUTUP] okay, going quiet", "[SHUTUP] 넵"):
            with self.subTest(text=text):
                self.assertEqual(judge.reply_marker(text), judge.SHUTUP_TOKEN)
        with hermes_modules():
            for text in ("[SILENT]", "`[SILENT]`", "```\n[SILENT]\n```", "`SILENT`"):
                with self.subTest(text=text):
                    self.assertEqual(judge.reply_marker(text), judge.SILENT_TOKEN)

    def test_anything_else_is_not_a_marker(self) -> None:
        for text in ("Fine [SHUTUP] I'll stop now.", "use `[SHUTUP]` here", "SHUTUP", "shut up", "[SHUTUP", "", None,
                     "[SHUTUP]" + " " * 80 + "x", "one\nI said [SHUTUP] to it\ntwo", "[SHUTUP]\n\nOK", "OK.\n\n[SHUTUP]",
                     "[shutup] okay, going quiet", "[Shut Up] is a 2003 single", "The token is [SILENT]",
                     "x = [SILENT]", "[SILENT] = True", "fine. [SHUTUP]", "okay. [SILENT]", "[SILENT] not for me",
                     "[SILENT] is the marker.", *PROSE_FENCE_OPENINGS):
            with self.subTest(text=text):
                self.assertIsNone(judge.reply_marker(text))

    def test_a_reply_of_only_token_lines_is_a_marker(self) -> None:
        zero_width = chr(0x200b)
        for text, marker in (
            ("[SILENT]\n\n[SHUTUP]", judge.SHUTUP_TOKEN),
            ("[SHUTUP]\n[SHUTUP]", judge.SHUTUP_TOKEN),
            ("[SHUTUP]\n[SILENT]", judge.SHUTUP_TOKEN),
            ("`[SILENT]`\n~~[Shut Up]~~", judge.SHUTUP_TOKEN),
            ("［SILENT］\r\n［SHUTUP］", judge.SHUTUP_TOKEN),
            ("[SILENT]" + "\n" * 70 + "[SHUTUP]", judge.SHUTUP_TOKEN),
            ("[SILENT]\n" + " " * 80 + "\n[SHUTUP]", judge.SHUTUP_TOKEN),
            ("[SHUTUP]\n" * 8, judge.SHUTUP_TOKEN),
            ("[SILENT]\n" * 8, judge.SILENT_TOKEN),
            ("__[SILENT]__\n_[SHUTUP]_", judge.SHUTUP_TOKEN),
            (zero_width + "[SILENT]\n" + zero_width + "[SHUTUP]", judge.SHUTUP_TOKEN),
            ("[SILENT]\n[SILENT]", judge.SILENT_TOKEN),
            ("*[SILENT]*\n\n`[silent]`.", judge.SILENT_TOKEN),
        ):
            with self.subTest(text=text):
                self.assertEqual(judge.reply_marker(text), marker)

    def test_lines_that_are_not_all_tokens_are_not_a_marker(self) -> None:
        for text in ("[SILENT]\n\nHere is the answer", "[SHUTUP]\n\nreal answer", "Here is the answer\n\n[SILENT]",
                     "* [SHUTUP]\n* [SHUTUP]", "[SILENT]\n```\n[SHUTUP]\n```", "SILENT\nSILENT", "[SILENT]\nSILENT",
                     "[SHUTUP\n[SILENT]", *SHOWN_TOKEN_LINES):
            with self.subTest(text=text):
                self.assertIsNone(judge.reply_marker(text))

    def test_instruction_by_mode_and_address(self) -> None:
        on = judge.instruction("on")
        self.assertIn(judge.SHUTUP_TOKEN, on)
        self.assertIn(judge.SILENT_TOKEN, on)
        self.assertNotIn(judge.SILENT_TOKEN, judge.instruction("mute_only"))
        addressed = judge.instruction("on", True)
        self.assertIn(judge.SHUTUP_TOKEN, addressed)
        self.assertNotIn(judge.SILENT_TOKEN, addressed)


class RoomTests(StoreReset):
    def test_judged_room_needs_allow_silence_capability_and_no_streaming(self) -> None:
        self.assertTrue(judge.judged_room(judged_gateway(self.adapter), None, self.home))
        self.assertFalse(judge.judged_room(judged_gateway(self.adapter, allow=None), None, self.home))
        self.assertFalse(judge.judged_room(judged_gateway(self.adapter, allow=False), None, self.home))
        self.assertFalse(judge.judged_room(judged_gateway(self.adapter, streaming=True), None, self.home))
        self.assertFalse(judge.judged_room(judged_gateway(self.adapter, capable=False), None, self.home))
        no_config = judged_gateway(self.adapter)
        no_config.config = None
        self.assertFalse(judge.judged_room(no_config, None, self.home))

        def broken(source):
            raise LookupError("override table")

        failing = judged_gateway(self.adapter)
        failing._room_allow_silence = broken
        self.assertFalse(judge.judged_room(failing, None, self.home))

    def test_codex_app_server_or_an_unreadable_runtime_is_not_judged(self) -> None:
        gateway = judged_gateway(self.adapter)
        for config, judged in (
            ({"model": {"openai_runtime": "codex_app_server", "default": "m"}}, False),
            ({"model": {"openai_runtime": " Codex_App_Server "}}, False),
            ({"model": {"api_mode": "codex_app_server"}}, False),
            ({}, False),
            ({"model": {"provider": "mine"}, "providers": {"mine": {"api_mode": "codex_app_server"}}}, False),
            ({"model": {"provider": "other"}, "providers": {"mine": {"api_mode": "codex_app_server"}}}, True),
            ({"model": {"provider": ["mine"]}, "providers": {"mine": {"api_mode": "codex_app_server"}}}, True),
            ({"model": {"openai_runtime": "auto"}}, True),
            ({"model": "gpt-x"}, True),
            ({"streaming": {"enabled": False}}, True),
        ):
            with self.subTest(config=config), hermes_modules(config=config):
                self.assertEqual(judge.judged_room(gateway, None, self.home), judged)
        self.assertFalse(judge.judged_room(gateway, None, None))
        with patch_modules({"gateway.run": None}):
            self.assertFalse(judge.judged_room(gateway, None, self.home))

    def test_codex_app_server_keeps_the_word_list_gate(self) -> None:
        with hermes_modules(config={"model": {"openai_runtime": "codex_app_server"}}):
            result, ack = self.gate(event("조용히 해"), judged_gateway(self.adapter))
        self.assertEqual(result["reason"], gate.REASON_QUIET)
        self.assertTrue(asyncio.run(ack))
        self.assertEqual(judge._rooms, {})

    def test_judged_room_leaves_quiet_words_and_names_to_the_model(self) -> None:
        result, ack = self.gate(event("조용히 해"), judged_gateway(self.adapter))
        self.assertIsNone(result)
        self.assertIsNone(ack)
        self.assertEqual(gate.read_mutes(self.home / "omh"), {})
        self.assertIn(gate.thread_key("", "slack", "C1", "171.1"), judge._rooms)
        # R1 still skips before a turn, and a muted thread stays skipped.
        result, _ = self.gate(event("look", raw_text="<@UOTHER> look"), judged_gateway(self.adapter))
        self.assertEqual(result["reason"], gate.REASON_OTHER_MENTION)

    def test_rooms_without_allow_silence_keep_the_word_list_gate(self) -> None:
        for gateway in (judged_gateway(self.adapter, allow=None), judged_gateway(self.adapter, streaming=True),
                        judged_gateway(self.adapter, capable=False)):
            with self.subTest(gateway=gateway):
                judge._rooms.clear()
                home = Path(self.enterContext(tempfile.TemporaryDirectory()))
                result, ack = gate.gate_event(event("조용히 해"), gateway, hermes_home=home, omh_home=home / "omh")
                self.assertEqual(result["reason"], gate.REASON_QUIET)
                self.assertTrue(asyncio.run(ack))
                self.assertEqual(judge._rooms, {})

    def test_a_room_noted_on_one_profile_copy_reaches_a_turn_on_another(self) -> None:
        # A multiplexed gateway's ingress runs on the launch profile's copy of the bundle and the
        # turn on the serving profile's, each its own module object under its own name.
        name = "_test_omh_judgement_other_profile_copy"
        spec = importlib.util.spec_from_file_location(name, judge.__file__)
        other = importlib.util.module_from_spec(spec)
        self.addCleanup(sys.modules.pop, name, None)
        sys.modules[name] = other
        spec.loader.exec_module(other)
        self.assertIsNot(other, judge)

        muted: list[float] = []
        judge.note_room("kami/slack/C1/171.1", judge.Room(1.0, "on", muted.append, lambda: None, None))
        self.addCleanup(judge._turns.clear)
        self.assertEqual(other.turn_instruction("t7", "kami/slack/C1/171.1", now=2.0), judge.instruction("on"))
        self.assertEqual(other.judged_reply("t7", "[SHUTUP]", now=3.0), (True, judge.SILENT_TOKEN))
        self.assertEqual(muted, [3.0])

    def test_room_store_is_bounded(self) -> None:
        for n in range(judge.ROOM_LIMIT + 5):
            judge.note_room(f"k{n}", judge.Room(0.0, "on", lambda t: None, lambda: None, None))
        self.assertEqual(len(judge._rooms), judge.ROOM_LIMIT)
        self.assertNotIn("k0", judge._rooms)

    def test_multiplexed_routed_profile_with_streaming_off_is_judged(self) -> None:
        # Launch profile has streaming on, while the routed profile disables it.
        routed_source = SimpleNamespace(
            platform=SimpleNamespace(value="slack"), chat_id="C1", thread_id="171.1",
            chat_type="group", user_id="U9", profile="alpha-bot",
        )
        gateway = judged_gateway(self.adapter, streaming=True)
        gateway.config.multiplex_profiles = True
        gateway._primary_profile_name = "default"
        gateway._profile_configs = {
            "alpha-bot": SimpleNamespace(streaming=SimpleNamespace(globally_enabled=False)),
        }
        # Works both via Hermes' streaming_config_for_source seam and via _profile_configs fallback.
        for use_loader in (True, False):
            with self.subTest(use_loader=use_loader), hermes_modules(with_stream_loader=use_loader):
                self.assertFalse(judge.streaming_possible(gateway, routed_source, self.home))
                self.assertTrue(judge.judged_room(gateway, routed_source, self.home))
        # A different profile without an override stays on the launch profile's streaming=True.
        other_source = SimpleNamespace(
            platform=SimpleNamespace(value="slack"), chat_id="C1", thread_id="171.1",
            chat_type="group", user_id="U9", profile="default",
        )
        self.assertTrue(judge.streaming_possible(gateway, other_source, self.home))
        self.assertFalse(judge.judged_room(gateway, other_source, self.home))

    def test_uncached_or_non_multiplex_routed_profile_fails_closed_even_if_yaml_says_false(self) -> None:
        # Hermes keeps gateway.config.streaming when multiplex_profiles is False or the profile is uncached.
        routed_source = SimpleNamespace(
            platform=SimpleNamespace(value="slack"), chat_id="C1", thread_id="171.1",
            chat_type="group", user_id="U9", profile="alpha-bot",
        )
        gateway = judged_gateway(self.adapter, streaming=True)
        with hermes_modules(config={"model": {"default": "m"}, "streaming": {"enabled": False}}):
            self.assertTrue(judge.streaming_possible(gateway, routed_source, self.home))
            self.assertFalse(judge.judged_room(gateway, routed_source, self.home))
        gateway.config.multiplex_profiles = True
        gateway._profile_configs = {}
        with hermes_modules(config={"model": {"default": "m"}, "streaming": {"enabled": False}}, with_stream_loader=True):
            self.assertTrue(judge.streaming_possible(gateway, routed_source, self.home))
            self.assertFalse(judge.judged_room(gateway, routed_source, self.home))

    def test_per_platform_display_streaming_false_uses_hermes_capability_seam(self) -> None:
        slack_source = SimpleNamespace(
            platform=SimpleNamespace(value="slack"), chat_id="C1", thread_id="171.1",
            chat_type="group", user_id="U9", profile="alpha-bot",
        )
        discord_source = SimpleNamespace(
            platform=SimpleNamespace(value="discord"), chat_id="D1", thread_id="171.1",
            chat_type="group", user_id="U9", profile="alpha-bot",
        )
        gateway = judged_gateway(self.adapter, streaming=True)
        cfg = {
            "model": {"default": "m"},
            "display": {"platforms": {"slack": {"streaming": False}, "discord": {"streaming": True}}},
        }
        # With Hermes' display_config seam present: Slack is judged, Discord stays streaming.
        with hermes_modules(config=cfg, with_display_config=True):
            self.assertFalse(judge.streaming_possible(gateway, slack_source, self.home))
            self.assertTrue(judge.judged_room(gateway, slack_source, self.home))
            self.assertTrue(judge.streaming_possible(gateway, discord_source, self.home))
            self.assertFalse(judge.judged_room(gateway, discord_source, self.home))
        # Without Hermes' display_config seam (older Hermes): fails closed to streaming=True.
        with hermes_modules(config=cfg, with_display_config=False):
            self.assertTrue(judge.streaming_possible(gateway, slack_source, self.home))
            self.assertFalse(judge.judged_room(gateway, slack_source, self.home))
        # Unreadable config ({}): fails closed.
        with hermes_modules(config={}, with_display_config=True):
            self.assertTrue(judge.streaming_possible(gateway, slack_source, self.home))
            self.assertFalse(judge.judged_room(gateway, slack_source, self.home))


class InstructionTests(StoreReset):
    def note(self):
        self.gate(event("anyone?"), judged_gateway(self.adapter))

    def test_instruction_only_for_a_noted_group_room(self) -> None:
        self.note()
        with hermes_modules():
            self.assertEqual(gate.session_room_key(), gate.thread_key("", "slack", "C1", "171.1"))
            payload = llm_hooks._with_room_instruction(
                None, llm_hooks._room_instruction({"turn_id": "t1", "platform": "slack"}))
        self.assertIn(judge.SHUTUP_TOKEN, payload["context"])
        self.assertTrue(payload["context"].startswith(llm_hooks.OMH_CONTEXT_FENCE_OPEN))
        self.assertIn("t1", judge._turns)

    def test_dms_other_platforms_other_threads_and_forks_get_nothing(self) -> None:
        self.note()
        for modules in (hermes_modules(chat_type="dm"), hermes_modules(platform="telegram"),
                        hermes_modules(thread_id="999.1")):
            with self.subTest(modules=modules), modules:
                self.assertEqual(llm_hooks._room_instruction({"turn_id": "t1", "platform": "slack"}), "")
        with hermes_modules():
            self.assertEqual(llm_hooks._room_instruction({"turn_id": "t1", "platform": "slack", "session_id": "s",
                                                          "parent_session_id": "s"}), "")
            self.assertEqual(llm_hooks._room_instruction({"platform": "slack"}), "")
        self.assertEqual(judge._turns, {})
        # Without Hermes' session ContextVars at all.
        with patch_modules({"gateway": None}):
            self.assertEqual(gate.session_room_key(), "")

    def test_a_delegated_child_in_the_parents_context_gets_nothing(self) -> None:
        # The child's copy_context still names the person's thread; its session id is its own.
        self.note()
        with hermes_modules():
            self.assertTrue(gate.session_room_key())
            for child in (
                {"turn_id": "c1", "session_id": "child", "parent_session_id": "parent", "platform": "subagent"},
                {"turn_id": "c1", "session_id": "child", "parent_session_id": "parent", "platform": "slack"},
                {"turn_id": "c1", "session_id": "child", "parent_session_id": "", "platform": "subagent"},
            ):
                with self.subTest(child=child):
                    self.assertEqual(llm_hooks._room_instruction(child), "")
        self.assertEqual(judge._turns, {})
        self.assertEqual(judge.judged_reply("c1", "[SHUTUP]"), (False, None))
        self.assertEqual(gate.read_mutes(self.home / "omh"), {})

    def test_addressed_stays_until_a_turn_takes_it(self) -> None:
        self.gate(event("hey", raw_text=f"<@{BOT}> hey"), judged_gateway(self.adapter))
        self.gate(event("thanks all"), judged_gateway(self.adapter))
        key = gate.thread_key("", "slack", "C1", "171.1")
        self.assertNotIn(judge.SILENT_TOKEN, judge.turn_instruction("t5", key))
        self.assertIn(judge.SILENT_TOKEN, judge.turn_instruction("t6", key))

    def test_a_message_addressed_to_the_bot_is_not_offered_silent(self) -> None:
        self.gate(event("hey", raw_text=f"<@{BOT}> hey"), judged_gateway(self.adapter))
        key = gate.thread_key("", "slack", "C1", "171.1")
        text = judge.turn_instruction("t2", key)
        self.assertIn(judge.SHUTUP_TOKEN, text)
        self.assertNotIn(judge.SILENT_TOKEN, text)

    def test_stale_room_gets_nothing(self) -> None:
        self.note()
        key = gate.thread_key("", "slack", "C1", "171.1")
        self.assertEqual(judge.turn_instruction("t1", key, now=judge._rooms[key].noted + judge.ROOM_TTL_SECONDS + 1), "")

    def test_instruction_rides_inside_the_existing_fence(self) -> None:
        fenced = llm_hooks.fence_omh_context(["[OMH] route hint"])
        merged = llm_hooks._with_room_instruction({"context": fenced}, "NOTE")["context"]
        self.assertEqual(merged, llm_hooks.fence_omh_context(["[OMH] route hint", "NOTE"]))
        plain = llm_hooks._with_room_instruction({"context": "degraded"}, "NOTE")["context"]
        self.assertTrue(plain.startswith("degraded\n\n" + llm_hooks.OMH_CONTEXT_FENCE_OPEN))
        self.assertIsNone(llm_hooks._with_room_instruction(None, ""))

    def test_pre_llm_call_appends_the_instruction(self) -> None:
        self.note()
        with hermes_modules(), mock.patch.object(llm_hooks, "_turn_context", return_value=None):
            payload = llm_hooks.pre_llm_call(session_id="s", turn_id="t1", platform="Slack")
        self.assertIn(judge.ELSEWHERE_LINE, payload["context"])


class WakeTests(StoreReset):
    def setUp(self) -> None:
        super().setUp()
        self.gateway = judged_gateway(self.adapter)
        self.adapter._team_bot_names = {"T1": "team-lumi"}
        self.room = gate.thread_key("", "slack", "C1", "171.1")
        self.store = self.home / "omh"
        self.assertTrue(gate.write_mute(self.store, self.room, {"muted_ts": time.time(), "judged": True}))

    def test_stripped_mention_cannot_reapply_the_previous_quiet_request(self) -> None:
        other = gate.thread_key("", "slack", "C1", "171.9")
        self.assertTrue(gate.write_mute(self.store, other, {"muted_ts": 1.0}))
        ping = event("", raw_text=f"<@{BOT}>")
        ping.reply_expected = True
        self.assertEqual(self.gate(ping, self.gateway), (None, None))
        self.assertEqual(list(gate.read_mutes(self.store)), [other])
        prompt = llm_hooks._room_instruction({"turn_id": "ping", "platform": "slack"})
        self.assertIn("visible", prompt)
        self.assertNotIn(judge.SHUTUP_TOKEN, prompt)
        self.assertNotIn(judge.SILENT_TOKEN, prompt)
        self.assertEqual(judge.turn_instruction("ping", self.room), prompt)
        self.assertEqual(judge.judged_reply("ping", "[SHUTUP]"), (True, judge.SILENT_TOKEN))
        self.assertEqual(gate.read_skips(self.store)[-1]["marker"], judge.NOT_MUTED_ON_CALL)
        self.assertEqual(list(gate.read_mutes(self.store)), [other])
        self.assertEqual(self.reactions.calls, [])
        self.assertEqual(self.gate(event("Can we continue?"), self.gateway), (None, None))
        self.assertEqual(judge.turn_instruction("next", self.room), judge.instruction("on"))

    def test_old_room_and_in_flight_turn_survive_a_plugin_reload(self) -> None:
        from collections import namedtuple
        previous = namedtuple("Room", "noted mode mute react loop addressed log")
        muted = []
        record = previous(1.0, "on", muted.append, lambda: None, None, True, None)
        judge._rooms[self.room] = record
        judge._turns["already-running"] = record
        self.assertEqual(judge.turn_instruction("new", self.room, now=2.0), judge.instruction("on", addressed=True))
        self.assertEqual(judge.judged_reply("already-running", "[SHUTUP]", now=3.0), (True, judge.SILENT_TOKEN))
        self.assertEqual(muted, [3.0])

    def test_configured_name_wakes_a_muted_thread_and_keeps_the_request(self) -> None:
        # The Slack handle and the spoken name can be different. Add an alias without restarting.
        config = self.home / "hermes" / "config.yaml"
        config.parent.mkdir()
        config.write_text("plugins: {}\n", encoding="utf-8")
        request = event("루미야 항목별로 정리해 줘. " + "누락된 항목도 확인해 줘. " * 20)
        skipped, reaction = self.gate(request, self.gateway)
        self.assertEqual(skipped["reason"], gate.REASON_MUTED)
        reaction.close()
        config.write_text('plugins:\n  entries:\n    omh:\n      settings:\n        messenger_self_names: "루미, lumi"\n',
                          encoding="utf-8")
        for aside in ("루미가 한 말이야", "민수야 확인해 줘"):
            skipped, reaction = self.gate(event(aside), self.gateway)
            self.assertEqual(skipped["reason"], gate.REASON_MUTED)
            reaction.close()
        self.assertEqual(self.gate(request, self.gateway), (None, None))
        self.assertNotIn(self.room, gate.read_mutes(self.store))
        self.assertEqual(judge.turn_instruction("work", self.room), judge.instruction("on", addressed=True))
        self.assertEqual(judge.judged_reply("work", "정리했습니다."), (False, None))
        self.assertEqual(self.gate(event("루미야!"), self.gateway), (None, None))
        self.assertIn("visible", judge.turn_instruction("name", self.room))
        self.assertEqual(judge.judged_reply("name", "네, 듣고 있어요."), (False, None))

    def test_mention_retry_does_not_consume_a_new_explicit_quiet_request(self) -> None:
        self.gate(event("", raw_text=f"<@{BOT}>"), self.gateway)
        ping = judge.turn_instruction("ping", self.room)
        self.assertTrue(ping)
        self.gate(event("잠깐만 조용히 해 줘", raw_text=f"<@{BOT}> 잠깐만 조용히 해 줘"), self.gateway)
        self.assertEqual(judge.turn_instruction("ping", self.room), ping)
        self.assertEqual(judge.judged_reply("ping", "I'm here."), (False, None))
        self.assertEqual(judge.turn_instruction("quiet", self.room), judge.instruction("on", addressed=True))
        self.assertEqual(judge.judged_reply("quiet", "[SHUTUP]"), (True, judge.SILENT_TOKEN))
        self.assertTrue(gate.read_mutes(self.store)[self.room]["judged"])

    def test_work_retry_leaves_a_new_ping_for_its_own_turn(self) -> None:
        self.gate(event("please check", raw_text=f"<@{BOT}> please check"), self.gateway)
        original = judge.turn_instruction("working", self.room)
        self.assertEqual(original, judge.instruction("on", addressed=True))
        self.gate(event("", raw_text=f"<@{BOT}>"), self.gateway)
        self.assertEqual(judge.turn_instruction("working", self.room), original)
        self.assertEqual(judge.judged_reply("working", "Done."), (False, None))
        self.assertIn("visible", judge.turn_instruction("ping", self.room))
        self.assertEqual(judge.judged_reply("ping", "[SHUTUP]"), (True, judge.SILENT_TOKEN))
        self.assertNotIn(self.room, gate.read_mutes(self.store))

    def test_raw_content_and_other_mentions_are_not_a_bare_call(self) -> None:
        for raw in (f"<@{BOT}> <@UOTHER>", f"<@{BOT}> please stop replying"):
            with self.subTest(raw=raw):
                self.gate(event("", raw_text=raw), self.gateway)
                self.assertEqual(judge.turn_instruction(raw, self.room), judge.instruction("on", addressed=True))

    def test_only_attachments_on_the_call_count_as_current_input(self) -> None:
        ping = event("", raw_text=f"<@{BOT}>")
        ping.media_urls = ["thread-root.png"]
        self.gate(ping, self.gateway)
        self.assertIn("visible", judge.turn_instruction("root", self.room))
        ping.raw_message["files"] = [{"id": "F1"}]
        self.gate(ping, self.gateway)
        self.assertEqual(judge.turn_instruction("file", self.room), judge.instruction("on", addressed=True))

    def test_discord_mention_without_text_wakes_only_the_called_bot(self) -> None:
        self.adapter._client = SimpleNamespace(user=SimpleNamespace(id=123))
        ping = event("")
        ping.source.platform = SimpleNamespace(value="discord")
        key = gate.thread_key("", "discord", "C1", "171.1")
        self.assertTrue(gate.write_mute(self.store, key, {"muted_ts": 1.0}))
        ping.raw_message = SimpleNamespace(content="<@!456>", mentions=[SimpleNamespace(id=456)])
        self.assertEqual(self.gate(ping, self.gateway)[0]["reason"], gate.REASON_MUTED)
        self.assertIn(key, gate.read_mutes(self.store))
        ping.raw_message = SimpleNamespace(content="<@!123>", mentions=[self.adapter._client.user])
        self.assertEqual(self.gate(ping, self.gateway), (None, None))
        self.assertIn("visible", judge.turn_instruction("discord", key))
        self.assertEqual(judge.judged_reply("discord", "[SHUTUP]"), (True, judge.SILENT_TOKEN))
        self.assertEqual(list(gate.read_mutes(self.store)), [self.room])


class ReplyTests(StoreReset):
    def keep_turn(self, turn_id="t1", gateway=None):
        async def ingress():
            _, ack = self.gate(event("hey"), gateway or judged_gateway(self.adapter, loop=asyncio.get_running_loop()))
            if ack is not None:  # a thread an earlier step muted: its 🔇 is not what these tests look at
                ack.close()
            key = gate.thread_key("", "slack", "C1", "171.1")
            self.assertTrue(judge.turn_instruction(turn_id, key))

        return ingress

    def test_shutup_mutes_reacts_and_becomes_silent(self) -> None:
        async def run():
            await self.keep_turn()()
            with hermes_modules():
                verdict = await asyncio.to_thread(result_transforms.transform_llm_output, response_text=" [SHUTUP]\n",
                                                  turn_id="t1", session_id="s", platform="slack")
            for _ in range(5):
                await asyncio.sleep(0)
            return verdict

        self.assertEqual(asyncio.run(run()), judge.SILENT_TOKEN)
        mutes = gate.read_mutes(self.home / "omh")
        self.assertEqual(list(mutes), [gate.thread_key("", "slack", "C1", "171.1")])
        self.assertTrue(next(iter(mutes.values()))["judged"])
        self.assertEqual(self.reactions.calls, [("C1", "171.2", gate.SLACK_ACK_EMOJI, "T1")])
        skips = gate.read_skips(self.home / "omh")
        self.assertEqual([(s["reason"], s["marker"], s["text"]) for s in skips],
                         [(gate.REASON_JUDGED_SILENT, judge.SHUTUP_TOKEN, "hey")])
        # The muted thread is skipped until the bot is addressed.
        result, muted_ack = self.gate(event("and then?"), judged_gateway(self.adapter))
        self.assertEqual(result["reason"], gate.REASON_MUTED)
        muted_ack.close()

    def test_a_turn_that_ran_a_tool_answering_shutup_stays_silent_and_never_mutes(self) -> None:
        # Seen live: "fix it and merge" in a thread, six tool calls, then `[SHUTUP]`; the thread stayed muted.
        async def run(tools):
            await self.keep_turn()()
            for name in tools:
                judge.note_tool_call("t1", name)
            with hermes_modules():
                verdict = await asyncio.to_thread(result_transforms.transform_llm_output, response_text="[SHUTUP]",
                                                  turn_id="t1", session_id="s", platform="slack")
            for _ in range(5):
                await asyncio.sleep(0)
            return verdict

        self.assertEqual(asyncio.run(run(["memory", "terminal", "read_file"])), judge.SILENT_TOKEN)
        self.assertEqual(gate.read_mutes(self.home / "omh"), {})
        self.assertEqual(self.reactions.calls, [])
        skips = gate.read_skips(self.home / "omh")
        self.assertEqual([s["marker"] for s in skips], [judge.NOT_MUTED_AFTER_WORK])
        self.assertEqual(judge._worked, {})

    def test_note_saving_tools_alone_still_let_shutup_mute(self) -> None:
        async def run():
            await self.keep_turn()()
            for name in sorted(judge.QUIET_TURN_TOOLS):
                judge.note_tool_call("t1", name)
            with hermes_modules():
                verdict = await asyncio.to_thread(result_transforms.transform_llm_output, response_text="[SHUTUP]",
                                                  turn_id="t1", session_id="s", platform="slack")
            for _ in range(5):
                await asyncio.sleep(0)
            return verdict

        self.assertEqual(asyncio.run(run()), judge.SILENT_TOKEN)
        self.assertEqual(len(gate.read_mutes(self.home / "omh")), 1)
        self.assertEqual(self.reactions.calls, [("C1", "171.2", gate.SLACK_ACK_EMOJI, "T1")])

    def test_tool_calls_of_turns_never_kept_are_not_recorded(self) -> None:
        for name in ("terminal", "read_file"):
            judge.note_tool_call("unkept", name)
        judge.note_tool_call("", "terminal")
        judge.note_tool_call(None, "terminal")
        self.assertEqual(judge._worked, {})

    def test_pre_tool_call_records_the_work(self) -> None:
        from omh.plugin_bundle.omh.hooks import tool_hooks
        judge._turns["t7"] = judge.Room(time.time(), "on", lambda t: True, lambda: None, None)
        with mock.patch.object(tool_hooks, "snapshot_before_edit"), \
                mock.patch.object(tool_hooks, "forget_other_turn"), \
                mock.patch.object(tool_hooks.runtime_paths, "plugin_home", side_effect=RuntimeError("stop here")):
            tool_hooks.pre_tool_call(tool_name="terminal", args={"command": "true"}, session_id="s", turn_id="t7",
                                     tool_call_id="c1")
        self.assertIn("t7", judge._worked)
        self.assertEqual(judge.judged_reply("t7", "[SHUTUP]"), (True, judge.SILENT_TOKEN))


    def test_own_silent_marker_passes_untouched(self) -> None:
        asyncio.run(self.keep_turn()())
        with hermes_modules():
            self.assertEqual(judge.judged_reply("t1", "[SILENT]"), (True, None))
            self.assertIsNone(result_transforms.transform_llm_output(response_text="NO_REPLY", turn_id="t1"))
        self.assertEqual(gate.read_mutes(self.home / "omh"), {})
        self.assertEqual([s["marker"] for s in gate.read_skips(self.home / "omh")], [judge.SILENT_TOKEN])

    def test_wrapped_silent_comes_back_clean(self) -> None:
        for text in ("`[SILENT]`", "```\n[SILENT]\n```", "~~[SILENT]~~", "`SILENT`"):
            with self.subTest(text=text):
                asyncio.run(self.keep_turn()())
                self.assertEqual(judge.judged_reply("t1", text), (True, judge.SILENT_TOKEN))
        self.assertEqual(gate.read_mutes(self.home / "omh"), {})

    def test_an_acknowledged_shutup_mutes_and_posts_nothing(self) -> None:
        asyncio.run(self.keep_turn()())
        self.assertEqual(judge.judged_reply("t1", "[SHUTUP] okay, going quiet"), (True, judge.SILENT_TOKEN))
        self.assertEqual(len(gate.read_mutes(self.home / "omh")), 1)

    def test_a_token_line_at_a_real_answers_edge_is_removed_with_no_mute(self) -> None:
        answer = "Here is the answer. The deploy failed because the disk is full."
        long_answer = "The deploy failed. " * 70 + "Done."
        for text, delivered in (
            (answer + "\n\n[SILENT]", answer),
            (answer + "\n\n[SHUTUP]", answer),
            (long_answer + "\n\n[SILENT]", long_answer),
            (long_answer + "\n\n[SHUTUP]", long_answer),
            ("[SHUTUP]\n\n" + answer, answer),
            ("Yes, the tests pass. [SHUTUP]", "Yes, the tests pass."),
            ("네, 테스트 통과했어요. [SHUTUP]", "네, 테스트 통과했어요."),
            ("Deployed to prod at 10:30. [SILENT]", "Deployed to prod at 10:30."),
            ("배포 끝났습니다. [SILENT]", "배포 끝났습니다."),
            ("First line.\nDeployed at 10:30. [SILENT]", "First line.\nDeployed at 10:30."),
            ("fine. [SHUTUP]", "fine."),
            ("[SHUTUP]\n\nreal answer", "real answer"),
            ("Done. [SILENT]", "Done."),
            ("끝났습니다. [SHUTUP]", "끝났습니다."),
            ("完了。 [SILENT]", "完了。"),
            ("Done! [SILENT]", "Done!"),
            ("Really? [SILENT]", "Really?"),
            ("Wait… [SILENT]", "Wait…"),  # NFKC reads it as `...`; what is delivered keeps it as written
            ("Done！ [SILENT]", "Done！"),
            ("Really？ [SILENT]", "Really？"),
            ("Done‽ [SILENT]", "Done‽"),
            ("هل انتهى؟ [SILENT]", "هل انتهى؟"),
            ("काम पूरा हुआ। [SILENT]", "काम पूरा हुआ।"),
            ("کام ہو گیا۔ [SILENT]", "کام ہو گیا۔"),
        ):
            with self.subTest(text=text[:40]):
                asyncio.run(self.keep_turn()())
                self.assertEqual(judge.judged_reply("t1", text), (False, delivered))
        self.assertEqual(gate.read_mutes(self.home / "omh"), {})
        self.assertEqual(gate.read_skips(self.home / "omh"), [])
        asyncio.run(self.keep_turn()())
        self.assertEqual(result_transforms.transform_llm_output(response_text=answer + "\n\n[SHUTUP]", turn_id="t1"),
                         answer)

    def test_real_answers_come_out_byte_identical_with_no_mute(self) -> None:
        for text in (
            "The marker Hermes drops is this one:\n\n```\n[SILENT]\n```",
            "To go quiet the bot replies:\n\n```\n[SHUTUP]\n```",
            "I use two markers:\n- [SILENT]\n- [SHUTUP]",
            "The token is:\n`[SILENT]`",
            "The token is:\n\n[SHUTUP]",
            "- first\n- second\n[SILENT]",
            "```\nunclosed\n[SILENT]",
            "[Silent]\nThe film came out in 1927 and ran for two hours.",
            "[Shut Up]\nA 2003 single that charted in several countries.",
            "Silent\n\nThat is the word you wanted.",
            "It is one word.\n\nSilent",
            'if reply == "[SILENT]":',
            'markers = ["[SILENT]", "[SHUTUP]"]',
            "flags[SILENT] = True",
            "value = options[silent]",
            "See [silent](https://example.com/silent-mode) for the details.",
            "exactly `[SILENT]`, and the plugin turns `[SHUTUP]` into it.",
            "Replying with [SILENT] tells Hermes to drop it.",
            "Fine [SHUTUP] I'll stop now.",
            "Use this one: [SHUTUP]",
            "조용히 할 땐 이걸 씁니다: [SHUTUP]",
            "The token is: [SILENT]",
            "Answer: [SILENT]",
            "토큰은 이겁니다: [SILENT]",
            "토큰은 이겁니다：[SILENT]",
            "토큰은 이겁니다： [SILENT]",
            "토큰은 이겁니다：\n\n[SHUTUP]",
            "The token is [SILENT]",
            "- done. [SILENT]",
            "Run this:\nDone. [SHUTUP]",
            "[SILENT] is the marker.",
            "[SILENT] tells Hermes to drop a reply.",
            "[SILENT] 은 마커입니다.",
            "[SILENT] not for me",
            "[SILENT]\nThis token drops a reply.",
            "[SILENT]\n\nHere is the answer",
            *SHOWN_TOKEN_LINES,
            "The marker - [SILENT]",
            "One, [SILENT]",
            "Done; [SILENT]",
            "Done — [SILENT]",
            "Done» [SILENT]",
            "1. [SILENT]",
            "１． [SILENT]",
            "1． [SILENT]",
            "⒈ [SILENT]",
            *PROSE_FENCE_OPENINGS,
        ):
            with self.subTest(text=text):
                asyncio.run(self.keep_turn()())
                self.assertEqual(judge.judged_reply("t1", text), (False, None))
                asyncio.run(self.keep_turn()())
                self.assertIsNone(result_transforms.transform_llm_output(response_text=text, turn_id="t1"))
        self.assertEqual(gate.read_mutes(self.home / "omh"), {})
        self.assertEqual(gate.read_skips(self.home / "omh"), [])

    def test_token_lines_and_nothing_else_mute_when_one_is_shutup(self) -> None:
        for text, marker in (("[SILENT]\n\n[SHUTUP]", judge.SHUTUP_TOKEN), ("[SHUTUP]\n[SHUTUP]", judge.SHUTUP_TOKEN),
                             ("[SHUTUP]\n[SILENT]", judge.SHUTUP_TOKEN), ("[SILENT]\n[SILENT]", judge.SILENT_TOKEN)):
            with self.subTest(text=text):
                muted: list[float] = []
                reacted: list[int] = []
                logged: list[str] = []
                judge._turns["t1"] = judge.Room(1.0, "on", lambda tick: muted.append(tick) or True,
                                                lambda: reacted.append(1), object(),
                                                log=lambda said, tick: logged.append(said))
                self.assertEqual(judge.judged_reply("t1", text, now=2.0), (True, judge.SILENT_TOKEN))
                once = marker == judge.SHUTUP_TOKEN
                self.assertEqual((muted, reacted, logged), ([2.0] if once else [], [1] if once else [], [marker]))

    def outcome(self, text: str) -> tuple[tuple[bool, str | None], int, list[str]]:
        """`judged_reply` for `text` in a kept turn: what it returned, the mutes written, and what it logged."""
        muted: list[float] = []
        logged: list[str] = []
        judge._turns["t1"] = judge.Room(1.0, "on", lambda tick: muted.append(tick) or True, lambda: None, object(),
                                        log=lambda said, tick: logged.append(said))
        return judge.judged_reply("t1", text, now=2.0), len(muted), logged

    def test_what_edge_removal_leaves_is_a_marker_only_as_hermes_or_the_token_lines_read_it(self) -> None:
        for text, mutes in (
            ("[SILENT]" + "\n" * 70 + "[SHUTUP]", 1),
            ("[SILENT]\n" + " " * 80 + "\n[SHUTUP]", 1),
            ("[SHUTUP]\nSILENT", 1),
            ("[SHUTUP]\nNO_REPLY", 1),
            ("NO_REPLY\n[SHUTUP]", 1),
            ("No reply\n\n[SHUTUP]", 1),
            ("Silent. [SHUTUP]", 1),
            ("[SHUTUP]\n\nSilent.", 1),
            ("Silent. [SILENT]", 0),
            ("SILENT\n[SILENT]", 0),
            ("[静默]\n[SILENT]", 0),
            ("[SHUTUP]\n[静默]", 1),
            ("[SHUTUP] Okay\n[SILENT]", 1),
            ("[SHUTUP] understood\n[SHUTUP]", 1),
            ("［SHUTUP］. [SILENT]", 1),  # no `[` for the closing token's guard to see, and what is left is a token line
            ("[SHUTUP]\n" * 8, 1),
            ("[SILENT]\n" * 8, 0),
            ("[SHUTUP]\n- [SILENT]", 1),  # Hermes strips `-` and `•` as punctuation
            ("• [SILENT]\n[SHUTUP]", 1),
            ("- [SILENT]\n\n[SHUTUP]", 1),
            ("[SILENT]\n---\n[SHUTUP]", 1),
        ):
            with self.subTest(text=text[:40]):
                verdict, muted, logged = self.outcome(text)
                self.assertEqual(verdict, (True, judge.SILENT_TOKEN))
                self.assertEqual(muted, mutes)
                self.assertEqual(logged, [judge.SHUTUP_TOKEN if mutes else judge.SILENT_TOKEN])

    def test_a_real_answer_with_a_stray_edge_token_is_posted_without_it_and_no_mute(self) -> None:
        # What is left holds words Hermes would post, at either edge: marks around them are not a marker's wrapping.
        for text, delivered in (
            ("✅ No reply\n\n[SILENT]", "✅ No reply"),
            ("→ silent\n\n[SILENT]", "→ silent"),
            ("`silent`\n\n[SILENT]", "`silent`"),
            ("```log\nsilent\n```\n\n[SILENT]", "```log\nsilent\n```"),
            ("> No reply\n\n[SILENT]", "> No reply"),
            ("| silent |\n\n[SILENT]", "| silent |"),
            ("🔇 No reply\n\n[SHUTUP]", "🔇 No reply"),
            ("```log\nNo reply\n```\n\n[SHUTUP]", "```log\nNo reply\n```"),
            ("[SHUTUP]\n```\nsilent\n```", "```\nsilent\n```"),
            ("[SHUTUP]\n✅ No reply", "✅ No reply"),
            ("[SHUTUP]\n\n`silent`", "`silent`"),
            ("[SHUTUP]\n\nOkay, here it is.", "Okay, here it is."),
            # Hermes reads what is left as written, not NFKC-folded: fullwidth letters are words to it.
            ("[SHUTUP]\n\nＳＩＬＥＮＴ", "ＳＩＬＥＮＴ"),
            # Past Hermes' 64-character cap nothing is a silence marker, whatever it folds to.
            ("[SHUTUP]\n\nSilent" + "." * 60, "Silent" + "." * 60),
            ("Okay, here it is.\n\n[SHUTUP]", "Okay, here it is."),
            ("Okay, here it is. [SILENT]", "Okay, here it is."),
            # A token left showing is acceptable: `>` and an emoji are not punctuation to Hermes.
            ("> [SILENT]\n[SHUTUP]", "> [SILENT]"),
            ("🫡 [SHUTUP]\n[SILENT]", "🫡 [SHUTUP]"),
            ("[SILENT]\n🫡\n[SHUTUP]", "[SILENT]\n🫡"),
            ("[SHUTUP]\n- [SHUTUP]", "- [SHUTUP]"),
            ("- [SHUTUP]\n\n[SILENT]", "- [SHUTUP]"),
        ):
            with self.subTest(text=text[:40]):
                verdict, muted, logged = self.outcome(text)
                self.assertEqual(verdict, (False, delivered))
                self.assertEqual((muted, logged), (0, []))

    def test_an_unhandled_reply_is_never_what_hermes_reads_as_silence_nor_token_lines(self) -> None:
        # The caller may add to a reply it was not told to leave alone, and Hermes would then post the marker with it.
        for head in ("", "- ", "• ", "> ", "1. ", "[SHUTUP] ", "[SILENT] ", "SILENT ", "```\n", "🫡 ", "Done. ", "No reply\n",
                     "✅ No reply\n", "`silent`\n"):
            for middle in ("", "\n", "\n\n", "\n🫡\n", "\n---\n", "\nSILENT\n", "\n[静默]\n", "\n" + " " * 80 + "\n", "\n" * 70):
                for tail in ("[SILENT]", "[SHUTUP]", "SILENT", "- [SILENT]", "[SHUTUP] Okay", "Okay", "[SILENT]\n```"):
                    for text in (head + "[SHUTUP]" + middle + tail, head + "[SILENT]" + middle + tail, head + tail):
                        handled, replacement = self.outcome(text)[0]
                        if not handled:
                            posted = text if replacement is None else replacement
                            with self.subTest(text=text[:60]):
                                self.assertFalse(_reads_as_silence(posted), posted)
                                self.assertIsNone(judge._token_lines_marker(posted), posted)

    def test_token_lines_reach_the_real_mute_and_the_hook_sends_only_silent(self) -> None:
        asyncio.run(self.keep_turn()())
        self.assertEqual(result_transforms.transform_llm_output(response_text="[SILENT]\n\n[SHUTUP]", turn_id="t1"),
                         judge.SILENT_TOKEN)
        self.assertEqual(len(gate.read_mutes(self.home / "omh")), 1)

    def test_a_round_end_restore_cannot_bring_back_a_marker(self) -> None:
        asyncio.run(self.keep_turn()())
        with mock.patch.object(result_transforms, "restore_round_end_answer", return_value="[SHUTUP]"):
            self.assertEqual(result_transforms.transform_llm_output(response_text="sentinel", turn_id="t1"),
                             judge.SILENT_TOKEN)
        self.assertEqual(len(gate.read_mutes(self.home / "omh")), 1)
        asyncio.run(self.keep_turn()())
        with mock.patch.object(result_transforms, "restore_round_end_answer", return_value="[SILENT]"):
            self.assertEqual(result_transforms.transform_llm_output(response_text="sentinel", turn_id="t1"),
                             judge.SILENT_TOKEN)

    def test_the_turns_age_starts_when_it_is_kept(self) -> None:
        judge.note_room("k", judge.Room(100.0, "on", lambda t: True, lambda: None, None))
        kept_at = 100.0 + judge.ROOM_TTL_SECONDS - 1
        self.assertTrue(judge.turn_instruction("t3", "k", now=kept_at))
        self.assertEqual(judge.judged_reply("t3", "[SHUTUP]", now=kept_at + judge.TURN_TTL_SECONDS - 1),
                         (True, judge.SILENT_TOKEN))

    def test_the_reaction_needs_a_written_mute(self) -> None:
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        reacted = []
        judge._turns["t4"] = judge.Room(1.0, "on", lambda t: False, lambda: reacted.append(1), loop)
        self.assertEqual(judge.judged_reply("t4", "[SHUTUP]", now=2.0), (True, judge.SILENT_TOKEN))
        self.assertEqual(reacted, [])

    def test_turns_without_the_instruction_or_with_prose_are_not_handled(self) -> None:
        self.assertEqual(judge.judged_reply("never-kept", "[SHUTUP]"), (False, None))
        asyncio.run(self.keep_turn()())
        self.assertEqual(judge.judged_reply("t1", "All done, here is your answer."), (False, None))
        # The turn is used once.
        self.assertEqual(judge.judged_reply("t1", "[SHUTUP]"), (False, None))
        self.assertEqual(gate.read_mutes(self.home / "omh"), {})

    def test_failed_mute_or_reaction_still_never_sends_the_token(self) -> None:
        def boom(_tick):
            raise RuntimeError("disk")

        def boom_react():
            raise KeyError("adapter")

        for room in (judge.Room(0.0, "on", boom, lambda: None, None),
                     judge.Room(0.0, "on", lambda t: True, boom_react, asyncio.new_event_loop())):
            with self.subTest(room=room):
                judge._turns["t9"] = room._replace(noted=1.0)
                self.assertEqual(judge.judged_reply("t9", "[SHUTUP]", now=2.0), (True, judge.SILENT_TOKEN))
                judge._turns["t9"] = room._replace(noted=1.0, log=boom)
                self.assertEqual(judge.judged_reply("t9", "[SHUTUP]", now=2.0), (True, judge.SILENT_TOKEN))
                if room.loop is not None:
                    room.loop.close()

    def test_reaction_needs_a_loop_and_hermes_helper(self) -> None:
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        # Without Hermes' scheduling helper the coroutine is closed, never left unawaited.
        pending = self.reactions.add("C1")
        with patch_modules({"agent.async_utils": None}):
            self.assertFalse(judge._schedule(lambda: pending, loop))
        self.assertIsNone(pending.cr_frame)
        self.assertFalse(judge._schedule(lambda: None, loop))
        self.assertFalse(judge._schedule(lambda: self.fail("no loop, no call"), None))
        self.assertEqual(self.reactions.calls, [])

    def test_invisible_only_reply_in_judged_turn_becomes_silent_not_blank_message(self) -> None:
        for blank in ("\u200b", "\u200b\n", "\ufeff", " \u200b ", "\u200c\u200d", "\u2800", "\u3164"):
            with self.subTest(blank=repr(blank)):
                verdict, muted, logged = self.outcome(blank)
                self.assertEqual(verdict, (True, judge.SILENT_TOKEN))
                self.assertEqual(muted, 0)
                self.assertEqual(logged, [judge.SILENT_TOKEN])
        # Real text containing a zero-width character still passes untouched.
        verdict, muted, logged = self.outcome("hello\u200bworld")
        self.assertEqual(verdict, (False, None))
        self.assertEqual((muted, logged), (0, []))

    def test_invisible_only_reply_in_allow_silence_room_suppressed_even_when_streaming_kept_judged_off(self) -> None:
        # Streaming is on so judged_room is False, yet the room allows silence: a lone ZWSP must not post blank.
        streaming_gw = judged_gateway(self.adapter, allow=True, streaming=True)
        result, ack = self.gate(event("아니 민수야"), streaming_gw)
        self.assertIsNone(result)
        self.assertIsNone(ack)
        self.assertEqual(judge._rooms, {})
        with hermes_modules():
            self.assertEqual(
                result_transforms.transform_llm_output(response_text="\u200b", turn_id="unkept", platform="slack"),
                judge.SILENT_TOKEN,
            )
            self.assertEqual(
                result_transforms.transform_llm_output(response_text="\u2800", turn_id="unkept2", platform="slack"),
                judge.SILENT_TOKEN,
            )
            # Plain empty string is Hermes' empty-response path, never rewritten here.
            self.assertIsNone(
                result_transforms.transform_llm_output(response_text="", turn_id="unkept3", platform="slack"),
            )
            # Non-gated platforms (subagents, etc.) are never rewritten.
            self.assertIsNone(
                result_transforms.transform_llm_output(response_text="\u200b", turn_id="c1", platform="subagent"),
            )
        # Turning allow_silence off evicts the stale silence-room entry immediately.
        no_silence_gw = judged_gateway(self.adapter, allow=False, streaming=True)
        self.gate(event("still there?"), no_silence_gw)
        with hermes_modules():
            self.assertIsNone(
                result_transforms.transform_llm_output(response_text="\u200b", turn_id="unkept4", platform="slack"),
            )

    def test_silence_room_store_is_bounded_and_expires(self) -> None:
        for n in range(judge.ROOM_LIMIT + 5):
            judge.note_silence_room(f"s{n}", now=100.0)
        self.assertEqual(len(judge._silence_rooms), judge.ROOM_LIMIT)
        self.assertNotIn("s0", judge._silence_rooms)
        self.assertEqual(
            judge.judged_reply("unkept", "\u200b", room_key="s10", now=100.0 + judge.TURN_TTL_SECONDS),
            (True, judge.SILENT_TOKEN),
        )
        self.assertEqual(
            judge.judged_reply("unkept", "\u200b", room_key="s10", now=100.0 + judge.TURN_TTL_SECONDS + 1),
            (False, None),
        )


class MuteLifetimeTests(StoreReset):
    key = gate.thread_key("", "slack", "C1", "171.1")

    def test_a_judged_mute_lapses_and_a_quiet_word_mute_holds(self) -> None:
        home = self.home / "omh"
        gate.write_mute(home, self.key, {"muted_ts": 1000.0, "by": "U9", "judged": True})
        held = gate.gate_event(event("and then?"), judged_gateway(self.adapter), hermes_home=self.home / "hermes",
                               omh_home=home, now=1000.0 + gate.JUDGED_MUTE_TTL_SECONDS - 1)
        self.assertEqual(held[0]["reason"], gate.REASON_MUTED)
        held[1].close()
        lapsed = gate.gate_event(event("and then?"), judged_gateway(self.adapter), hermes_home=self.home / "hermes",
                                 omh_home=home, now=1000.0 + gate.JUDGED_MUTE_TTL_SECONDS)
        self.assertEqual(lapsed, (None, None))
        self.assertEqual(gate.read_mutes(home), {})
        # A mute the person set with a quiet word does not lapse.
        gate.write_mute(home, self.key, {"muted_ts": 1000.0, "by": "U9"})
        kept = gate.gate_event(event("and then?"), judged_gateway(self.adapter), hermes_home=self.home / "hermes",
                               omh_home=home, now=1000.0 + 30 * 24 * 3600)
        self.assertEqual(kept[0]["reason"], gate.REASON_MUTED)
        kept[1].close()

    def test_mute_active_reads_unknown_records_as_not_muted(self) -> None:
        self.assertFalse(gate.mute_active(None, 0.0))
        self.assertFalse(gate.mute_active("x", 0.0))
        self.assertTrue(gate.mute_active({"muted_ts": 0.0}, 10**9))
        self.assertFalse(gate.mute_active({"judged": True}, 10**9))

    def test_a_message_a_muted_thread_skips_gets_the_muted_reaction(self) -> None:
        gate.write_mute(self.home / "omh", self.key, {"muted_ts": time.time(), "by": "U9", "judged": True})
        result, ack = self.gate(event("and then?"), judged_gateway(self.adapter))
        self.assertEqual(result["reason"], gate.REASON_MUTED)
        asyncio.run(ack)
        self.assertEqual(self.reactions.calls, [("C1", "171.2", gate.SLACK_MUTED_EMOJI, "T1")])
        # A message meant for someone else is skipped too, but gets no 🔇.
        other, other_ack = self.gate(event("look", raw_text="<@UOTHER> look"), judged_gateway(self.adapter))
        self.assertEqual(other["reason"], gate.REASON_MUTED)
        self.assertIsNone(other_ack)

    def test_discord_muted_reaction_is_the_muted_speaker(self) -> None:
        seen = []
        raw = object()

        async def react(message, emoji):
            seen.append((message, emoji))

        asyncio.run(gate.ack_call(SimpleNamespace(_add_reaction=react), SimpleNamespace(raw_message=raw), "discord",
                                  muted=True))
        self.assertEqual(seen, [(raw, "\U0001f507")])


if __name__ == "__main__":
    unittest.main()
