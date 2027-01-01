"""Foreground Antigravity owns its turns. These tests never use a Google account."""
from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from omh.cli import main
from omh.commands import bare_launch
from omh.paths import OmhPaths
from omh.tui import antigravity_session as agy
from omh.tui.theme import DEFAULT_THEME
from omh.tui.transcript import Transcript


RECORDINGS = Path(__file__).resolve().parents[1] / "apps/omher/src-tauri/tests/fixtures/acp"


def recording(name):
    return [json.loads(line) for line in (RECORDINGS / f"agy-{name}.jsonl").read_text(encoding="utf-8").splitlines()]


def rendered(transcript):
    return "\n".join("".join(span.text for span in row)
                     for row in transcript.take_stable_lines(90, DEFAULT_THEME, final=True))


class LaunchTests(unittest.TestCase):
    def test_bare_launch_is_opt_in_and_never_falls_through_to_hermes(self) -> None:
        self.assertIsNotNone(bare_launch.bare_launch_args(["--antigravity"]))
        with patch.object(bare_launch, "_launch_hermes_tui", return_value=7) as hermes:
            with patch("omh.tui.antigravity.run", return_value=17) as agy:
                self.assertEqual(main([]), 7)
                agy.assert_not_called()
                self.assertEqual(main(["--antigravity"]), 17)
                self.assertIsNone(agy.call_args.args[1])
                self.assertEqual(main(["--antigravity", "--resume", "saved-agy-session"]), 17)
                self.assertEqual(agy.call_args.args[1], "saved-agy-session")
                self.assertEqual(agy.call_count, 2)
                hermes.assert_called_once()

    def test_no_silent_reinterpretation_of_hermes_options_or_subcommands(self) -> None:
        for extra in (["--resume"], ["--continue"], ["--profile", "../bot"], ["-w"], ["--new"],
                      ["--resume", "../private"], ["status"]):
            with self.subTest(extra=extra), contextlib.redirect_stderr(io.StringIO()) as err:
                with patch.object(bare_launch, "_launch_hermes_tui") as hermes:
                    self.assertEqual(main(["--antigravity", *extra]), 2)
                    self.assertIn("--antigravity", err.getvalue())
                    hermes.assert_not_called()

    def test_no_piped_prompts_and_no_fallback(self) -> None:
        with patch("sys.stdin", io.StringIO("not a prompt")), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(["--antigravity"]), 2)
            self.assertIn("terminal", err.getvalue())


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.paths = OmhPaths(Path.cwd() / "omh home", Path.cwd() / "hermes home")

    def open(self, name="1-plain", *, tools=True, resume=None):
        self.chat = agy.Session(self.sent.append, self.paths, resume, tools)
        self.chat.start()
        self.assertEqual(self.sent[0]["method"], "initialize")
        self.assertEqual(self.sent[0]["params"]["clientCapabilities"], {})
        init, opened, *turn = recording(name)
        self.chat.receive(init)
        self.chat.receive(opened)
        return turn

    def test_agent_label_belongs_to_each_transcript_not_process_state(self):
        first, other = Transcript(), Transcript()
        first.agent_name = "Antigravity"
        first.add_assistant("One")
        other.add_assistant("Two")
        self.assertIn("Antigravity", rendered(first))
        self.assertIn("Hermes", rendered(other))

    def test_scoped_bridge_and_recorded_turn(self):
        frames = self.open()
        new = self.sent[1]
        self.assertEqual(new["method"], "session/new")
        self.assertEqual(new["params"]["cwd"], str(Path.cwd()))
        server, = new["params"]["mcpServers"]
        self.assertEqual(server, {"name": "omh", "command": sys.executable, "env": [], "args": [
            "-I", "-P", "-m", "omh.cli", "--omh-home", str(self.paths.omh_home),
            "--hermes-home", str(self.paths.hermes_home), "mcp", "serve",
        ]})
        self.chat.submit("Hello\n世界")
        self.assertEqual(self.sent[-1]["method"], "session/prompt")
        self.assertEqual(self.sent[-1]["params"], {"sessionId": self.chat.session_id,
                                                   "prompt": [{"type": "text", "text": "Hello\n世界"}]})
        for item in frames:
            self.chat.receive(item)
        self.assertEqual(len(self.sent), 3)
        self.assertFalse(self.chat.pending)
        self.assertIn("26,205", self.chat.usage)
        screen = rendered(self.chat.transcript)
        self.assertIn("Antigravity", screen)
        self.assertIn("Gemini 4 Neon", screen)
        self.assertIn("pineapple", screen)
        self.assertNotIn("Hermes", screen)

    def test_resume_calls_load_without_resending_history_or_installing_tools(self):
        sid = recording("2-resume")[1]["result"]["sessionId"]
        self.open("2-resume", tools=False, resume=sid)
        self.assertEqual(self.sent[-1]["method"], "session/load")
        self.assertEqual(self.sent[-1]["params"], {"sessionId": sid, "cwd": str(Path.cwd()), "mcpServers": []})
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.chat.session_id, sid)

    def test_signed_out_no_oauth_fallback_or_prompt(self):
        with self.assertRaisesRegex(agy.AgentError, "agy login"):
            self.open("signed-out")
        self.assertEqual([f["method"] for f in self.sent], ["initialize", "session/new"])

    def test_a_refused_reopen_names_the_chat_and_the_way_out(self):
        chat = agy.Session(self.sent.append, self.paths, "gone-1", False)
        chat.start()
        chat.receive(recording("2-resume")[0])
        with self.assertRaisesRegex(agy.AgentError, r"gone-1 .*-32602.* F "):
            chat.receive({"jsonrpc": "2.0", "id": 2, "error": {"code": -32602, "message": "private detail"}})
        self.assertEqual(len(self.sent), 2)

    def test_loading_history_renders_once_and_seals_the_last_reply_without_a_turn(self):
        init, opened, *turn = recording("2-resume")
        sid = opened["result"]["sessionId"]
        chat = agy.Session(self.sent.append, self.paths, sid, False)
        chat.start()
        chat.receive(init)
        message = next(f for f in turn if f.get("params", {}).get("update", {}).get("sessionUpdate") == "agent_message_chunk")
        chat.receive(message)
        chat.receive(opened)
        self.assertTrue(chat.transcript.blocks[-1].done)
        self.assertIn(message["params"]["update"]["content"]["text"].strip(), rendered(chat.transcript))
        self.assertEqual(len(self.sent), 2)

    def test_resume_matches_advertised_effort_once_and_respects_manual_override(self):
        for want, target in (("max", "xhigh"), ("ultra", "xhigh"), ("minimal", "low"), ("none", "low"),
                             ("medium", "medium"), ("high", None), ("default", None), ("unknown", None)):
            with self.subTest(want=want):
                sent = []
                init, opened = recording("2-resume")[:2]
                chat = agy.Session(sent.append, self.paths, opened["result"]["sessionId"], False)
                chat.inherit_effort = want
                chat.start()
                chat.receive(init)
                chat.receive(opened)
                self.assertEqual(sent[1]["method"], "session/load")
                self.assertEqual(len(sent), 3 if target else 2)
                if not target:
                    continue
                self.assertEqual(sent[-1]["params"]["value"], target)
                self.assertFalse(chat.configure("thought_level", "low"))
                chat.submit("never queued")
                config = next(r for r in opened["result"]["configOptions"] if r["id"] == "thought_level")
                config["currentValue"] = target
                chat.receive({**opened, "id": 3})
                self.assertEqual(chat.selected["thought_level"], target)
                self.assertTrue(chat.configure("thought_level", "high"))
                config["currentValue"] = "high"
                chat.receive({**opened, "id": 4})
                self.assertEqual(chat.selected["thought_level"], "high")
                self.assertFalse(chat.pending)
                self.assertEqual(len(sent), 4)

    def test_late_effort_options_are_used_before_first_turn_only_and_refusal_is_nonfatal(self):
        init, opened = recording("1-plain")[:2]
        options = opened["result"].pop("configOptions")
        chat = agy.Session(self.sent.append, self.paths, None, False)
        chat.inherit_effort = "max"
        chat.start()
        chat.receive(init)
        chat.receive(opened)
        self.assertFalse(chat.pending)
        update = {"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": chat.session_id,
                  "update": {"sessionUpdate": "config_option_update", "configOptions": options}}}
        chat.receive(update)
        self.assertEqual(chat.pending, agy.CONFIGURE)
        chat.receive({"jsonrpc": "2.0", "id": 3, "error": {"code": -32602}})
        chat.receive(update)
        self.assertFalse(chat.pending)
        self.assertEqual(chat.selected["thought_level"], "high")
        self.assertIn("effort", rendered(chat.transcript))
        chat.submit("real request")
        self.assertEqual(self.sent[-1]["method"], agy.PROMPT)

    def test_only_advertised_models_and_confirmed_changes(self):
        frames = self.open("7-lifecycle")
        self.assertFalse(self.chat.configure("model", "not-offered"))
        self.assertFalse(self.chat.configure("mode", "auto"))
        self.assertTrue(self.chat.configure("model", "gemini-4-carbon"))
        self.assertIn("Neon", self.chat.model)
        self.assertEqual(self.sent[-1]["method"], "session/set_config_option")
        self.assertEqual(self.sent[-1]["params"], {"sessionId": self.chat.session_id,
                                                   "configId": "model", "value": "gemini-4-carbon"})
        self.chat.receive(frames[0])
        self.chat.receive(frames[1])
        self.assertIn("Carbon", self.chat.model)
        self.assertTrue(self.chat.configure("thought_level", "low"))
        self.assertEqual(len(self.sent), 4)

    def test_tool_steps_are_only_displayed_and_once_permission_needs_a_person(self):
        for name, allow, option in (("3-allow-once", True, "allow"), ("4-deny", False, "deny")):
            self.sent.clear()
            frames = self.open(name)
            self.chat.submit("Try a command")
            for item in frames:
                self.chat.receive(item)
                if item.get("method") == "session/request_permission":
                    self.assertEqual(len(self.sent), 3)
                    self.assertIn("echo", self.chat.permission.detail)
                    self.chat.answer(allow)
                    self.assertEqual(self.sent[-1], {"jsonrpc": "2.0", "id": item["id"], "result": {
                        "outcome": {"outcome": "selected", "optionId": option}}})
            self.assertIsNone(self.chat.permission)
            self.assertEqual(len(self.sent), 4)
            self.assertIn("run_command", rendered(self.chat.transcript))

    def test_cancel_refuses_permission_and_waits_for_terminal_result(self):
        frames = self.open("5-stop")
        self.chat.submit("wait")
        for item in frames:
            self.chat.receive(item)
            if self.chat.permission:
                self.chat.cancel()
                self.assertEqual(self.sent[-2]["result"]["outcome"], {"outcome": "cancelled"})
                self.assertEqual(self.sent[-1], {"jsonrpc": "2.0", "method": "session/cancel",
                                                 "params": {"sessionId": self.chat.session_id}})
                self.chat.submit("must not replay")
                self.assertTrue(self.chat.pending)
        self.assertFalse(self.chat.pending)
        self.assertEqual(len(self.sent), 5)

    def test_wrong_session_unsupported_method_and_persistent_grant_fail_closed(self):
        frames = self.open("3-allow-once")
        self.chat.submit("try")
        prompt = next(f for f in frames if f.get("method") == "session/request_permission")
        self.chat.receive({**prompt, "method": "fs/write_text_file"})
        self.assertEqual(self.sent[-1]["error"]["code"], -32601)
        self.chat.receive({**prompt, "params": {**prompt["params"], "sessionId": "foreign"}})
        self.assertEqual(self.sent[-1]["result"]["outcome"], {"outcome": "cancelled"})
        prompt["params"]["options"] = [{"kind": "allow_always", "optionId": "remember"}]
        self.chat.receive(prompt)
        self.assertIsNone(self.chat.permission)
        self.assertEqual(self.sent[-1]["result"]["outcome"], {"outcome": "cancelled"})

    def test_ambiguous_or_undisplayable_permission_is_cancelled(self):
        prompt = next(f for f in recording("3-allow-once") if f.get("method") == "session/request_permission")
        params = prompt["params"]
        for reason, change in (
            ("no input", {"toolCall": {"title": "summary only"}}),
            ("ambiguous", {"options": [*params["options"], {"kind": "allow_once", "optionId": "another"}]}),
            ("too large", {"toolCall": {**params["toolCall"], "rawInput": "x" * 200_000}}),
        ):
            with self.subTest(reason=reason):
                self.open("3-allow-once")
                self.chat.submit("try")
                self.chat.receive({**prompt, "params": {**params, **change}})
                self.assertFalse(bool(self.chat.permission), "cannot safely review this action")
                self.assertEqual(self.sent[-1]["result"]["outcome"], {"outcome": "cancelled"})
