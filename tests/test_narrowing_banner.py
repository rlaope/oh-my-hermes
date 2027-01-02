from __future__ import annotations

import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from _module_patch import patch_module_stubs
from omh.plugin_bundle.omh import main_session

import _run_temp  # noqa: F401  (private temp directory for this run)

BANNER = "[OMH narrow] mode=free_chat removed=2 kept_perennial=yes reason=project_work_goes_to_board"
NAMES = ("kanban_create", "read_file", "tool_call", "skill_view", "execute_code", "delegate_task")


def tools(*names: str, wire: str = "") -> list[dict]:
    return [{"type": "function", "function": {"name": wire + name, "parameters": {"properties": {}}}} for name in names]


class NotesCase(unittest.TestCase):
    """A free chat's turn built directly, and a `turn_origin` of nobody, so no Hermes is needed."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        session_module = types.ModuleType("hermes_cli.plugin_session")
        session_module.turn_origin = lambda: None
        hermes = patch_module_stubs({"hermes_cli": types.ModuleType("hermes_cli"), "hermes_cli.plugin_session": session_module})
        hermes.__enter__()
        self.addCleanup(hermes.__exit__, None, None, None)
        for state in (main_session._turns, main_session._compacted):
            state.clear()
            self.addCleanup(state.clear)

    def turn(self, turn_id: str = "turn-1", persons: bool = True) -> main_session._Turn:
        turn = main_session._Turn(("local", "chat-1", ""), "k", frozenset(), "", self.home, "hand over", None)
        turn.persons = persons
        main_session._turns[turn_id] = turn
        return turn

    def send(self, request: dict, turn_id: str = "turn-1", call: int = 1, session: str = "s1") -> dict:
        result = main_session.llm_request_middleware(
            request=request, turn_id=turn_id, session_id=session, api_call_count=call,
            omh_home=str(self.home / "omh"), hermes_home=str(self.home / "hermes"))
        return result["request"] if result else request


class BannerTests(NotesCase):
    def test_an_explicit_chat_run_does_not_send_project_work_back_to_the_board(self) -> None:
        self.turn().in_chat = True
        user = {"role": "user", "content": "use subagents on this project"}
        sent = self.send({"messages": [user], "tools": tools(*NAMES, "kanban_complete")})
        self.assertIn("delegate_task", main_session._names(sent))
        self.assertIn("reason=in_chat_run", sent["messages"][-1]["content"])
        self.assertNotIn("project_work_goes_to_board", sent["messages"][-1]["content"])

    def test_a_turn_that_lost_tools_is_told_once_however_often_it_asks(self) -> None:
        self.turn()
        for field, user in (("messages", {"role": "user", "content": "hello"}), ("input", {"role": "user", "content": "hello"})):
            history = [user]
            for call in (1, 2, 3):
                with self.subTest(field=field, call=call):
                    sent = self.send({field: history, "tools": tools(*NAMES)}, call=call)
                    self.assertEqual(json.dumps(sent[field]).count("[OMH narrow]"), 1)
                    self.assertEqual(sent[field][0]["content"], f"hello\n\n{BANNER}")
                    self.assertEqual(user["content"], "hello", "Hermes' own history is not written to")
                    history = [*history, {"role": "tool", "content": "done"}]

    def test_the_perennial_tools_stay(self) -> None:
        self.turn()
        sent = self.send({"messages": [{"role": "user", "content": "hi"}], "tools": tools(*NAMES)})
        self.assertEqual({tool["function"]["name"] for tool in sent["tools"]}, {"kanban_create", "read_file", "tool_call", "skill_view"})

    def test_a_banner_already_in_the_request_is_not_added_again(self) -> None:
        self.turn()
        sent = self.send({"messages": [{"role": "user", "content": "hi"}], "tools": tools(*NAMES)})
        again = self.send({**sent, "tools": tools(*NAMES)}, call=2)
        self.assertEqual(json.dumps(again["messages"]).count("[OMH narrow]"), 1)

    def test_typed_and_untyped_content_and_string_input_take_it(self) -> None:
        self.turn()
        for field, content, part in (
            ("messages", [{"type": "text", "text": "hi"}], {"type": "text", "text": BANNER}),
            ("input", [{"type": "input_text", "text": "hi"}], {"type": "input_text", "text": BANNER}),
            ("messages", [{"text": "hi"}], {"text": BANNER}),
        ):
            with self.subTest(content=content):
                sent = self.send({field: [{"role": "user", "content": content}], "tools": tools(*NAMES)})
                self.assertEqual(sent[field][0]["content"], [*content, part])
        self.assertEqual(self.send({"input": "hi", "tools": tools(*NAMES)})["input"], f"hi\n\n{BANNER}")

    def test_nothing_removed_or_nobody_there_means_no_banner(self) -> None:
        self.turn("kept")
        self.turn("automated", persons=False)
        rows = [{"role": "user", "content": "hi"}]
        for turn_id, names in (("kept", ("kanban_create", "read_file")), ("automated", NAMES), ("unknown", NAMES),
                               ("kept", ("read_file", "execute_code"))):  # a chat without the board keeps its tools
            with self.subTest(turn=turn_id, names=names):
                self.assertEqual(self.send({"messages": rows, "tools": tools(*names)}, turn_id=turn_id)["messages"], rows)

    def test_the_names_sent_are_recorded(self) -> None:
        self.turn()
        seen: list[tuple] = []
        record = types.SimpleNamespace(record_bound=lambda *args: seen.append(args))
        with patch.object(main_session, "turn_truth", record):
            self.send({"messages": [], "tools": tools(*NAMES)})
            self.send({"messages": [], "tools": tools(*NAMES, wire="mcp__")}, turn_id="other")
        self.assertEqual(seen[0], ("s1", "turn-1", ["kanban_create", "read_file", "tool_call", "skill_view"]))
        self.assertEqual(seen[1], ("s1", "other", list(NAMES)), "a turn OMH does not govern, prefix taken off")


if __name__ == "__main__":
    unittest.main()
