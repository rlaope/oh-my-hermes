"""The foreground agent view handles input, never owns execution."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
from queue import Queue
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from omh.paths import OmhPaths
from omh.tui import antigravity
from omh.tui.antigravity_session import AgentError, Session
from omh.tui.keys import CHAR, DOWN, ENTER, ESCAPE, RIGHT, Key, KeyDecoder, Paste
from omh.tui.theme import DEFAULT_THEME
from omh.tui.width import line_width
from test_tui_antigravity import recording, rendered


class ViewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.sent = []
        self.paths = OmhPaths(root / "omh", root / "hermes")
        self.chat = Session(self.sent.append, self.paths, None, False)
        self.chat.start()
        for frame in recording("1-plain")[:2]:
            self.chat.receive(frame)

    def view(self):
        from omh.tui.antigravity_view import View
        return View(self.chat, self.paths, DEFAULT_THEME)

    def test_workflow_picker_stages_not_sends_and_dag_is_local(self):
        view = self.view()
        view.key(Paste("/omh plan a software release"))
        view.key(Key(ENTER))
        self.assertIn("workflow", view.menu.title.lower())
        view.key(Key(ENTER))
        self.assertIn("plan a software release", view.composer.text)
        self.assertEqual(len(self.sent), 2)
        view.key(Key(CHAR, "c", ctrl=True))
        view.key(Paste("/dag plan a release"))
        view.key(Key(ENTER))
        self.assertIn("not executed", rendered(self.chat.transcript))
        self.assertFalse(self.paths.omh_home.exists())
        self.assertEqual(len(self.sent), 2)

    def test_usage_never_spends_a_turn_to_get_account_quota(self):
        view = self.view()
        for frame in recording("1-plain")[2:4]:
            self.chat.receive(frame)
        self.assertTrue(self.chat.usage)
        view.key(Paste("/usage"))
        view.key(Key(ENTER))
        self.assertEqual(len(self.sent), 2)
        output = rendered(self.chat.transcript)
        self.assertIn("agy usage", output)
        self.assertIn(self.chat.usage, output)

    def test_select_model_native_command_cancel_and_no_draft_replay(self):
        view = self.view()
        view.key(Paste("/model"))
        view.key(Key(ENTER))
        view.key(Key(DOWN))
        view.key(Key(ENTER))
        self.assertEqual(self.sent[-1]["params"]["value"], "gemini-4-carbon")
        self.chat.receive(recording("7-lifecycle")[2])
        self.chat.receive(recording("1-plain")[2])
        view.key(Paste("/compact"))
        view.key(Key(ENTER))
        self.assertEqual(self.sent[-1]["params"]["prompt"][0]["text"], "/compact")
        view.key(Paste("next prompt"))
        view.key(Key(ENTER))
        self.assertEqual(view.composer.text, "next prompt")
        view.key(Key(ESCAPE))
        self.assertEqual(self.sent[-1]["method"], "session/cancel")
        self.chat.receive({"jsonrpc": "2.0", "id": 4, "result": {"stopReason": "cancelled"}})
        self.assertEqual(len(self.sent), 5)
        self.assertEqual(view.composer.text, "next prompt")

    def test_permission_requires_separate_explicit_keys_and_cannot_swallow_paste(self):
        view = self.view()
        self.chat.submit("test")
        ask = next(f for f in recording("3-allow-once") if f.get("method") == "session/request_permission")
        ask["params"]["sessionId"] = self.chat.session_id
        self.chat.receive(ask)
        view.frame(100, 45)
        view.key(Paste("y\n"))
        self.assertEqual(len(self.sent), 3)
        view.key(Key(ENTER))
        self.assertEqual(self.sent[-1]["result"]["outcome"]["optionId"], "deny")
        self.chat.receive({**ask, "id": "another"})
        view.frame(100, 45)
        view.key(Key(RIGHT))
        view.frame(100, 45)
        view.key(Key(ENTER))
        self.assertEqual(self.sent[-1]["result"]["outcome"]["optionId"], "allow")
        self.chat.receive({**ask, "id": "third"})
        view.frame(22, 4)
        view.key(Key(RIGHT))
        view.key(Key(ENTER))
        self.assertNotEqual(self.sent[-1]["result"]["outcome"].get("optionId"), "allow")

    def test_permission_cannot_be_approved_before_the_selection_is_painted(self):
        view = self.view()
        self.chat.submit("test")
        ask = next(f for f in recording("3-allow-once") if f.get("method") == "session/request_permission")
        ask["params"]["sessionId"] = self.chat.session_id
        self.chat.receive(ask)
        view.frame(80, 24)
        for key in KeyDecoder().feed(b"\x1b[C\r"):
            view.key(key)
        self.assertEqual(len(self.sent), 3)
        self.assertIsNotNone(self.chat.permission)
        view.frame(80, 24)
        view.key(Key(RIGHT))
        view.frame(80, 24)
        view.frame(95, 30)
        view.key(Key(ENTER))
        self.assertEqual(self.sent[-1]["result"]["outcome"]["optionId"], "deny")

    def test_small_and_resized_frames_remain_bounded(self):
        view = self.view()
        for draft in ("", "/model"):
            view.key(Paste(draft))
            view.key(Key(ENTER))
            for width, height in ((18, 6), (44, 12), (120, 38)):
                frame = view.frame(width, height)
                self.assertLessEqual(len(frame.lines), height)
                self.assertTrue(all(line_width(line) <= width for line in frame.lines))

    def test_missing_or_non_absolute_cli_is_an_error_before_a_terminal_opens(self):
        with patch.object(antigravity, "terminal_blocker", return_value=""), patch.object(antigravity, "Terminal") as term:
            for found in (None, "./agy"):
                with patch("shutil.which", return_value=found), patch("sys.stderr", new=io.StringIO()):
                    self.assertEqual(antigravity.run(self.paths, None), 2)
            term.assert_not_called()

    def test_agy_gets_the_network_settings_but_no_provider_or_hermes_variables(self):
        # connected passes "acp" as argv[1]. Let a real Python executable run that file
        # on every host, including Windows where a shebang cannot launch a script.
        cwd = Path(self.temp.name)
        (cwd / "acp").write_text(
            "import json, os, sys\n"
            "assert sys.argv[1:] == ['--process-per-session']\n"
            "print(json.dumps({'jsonrpc': '2.0', 'id': 1, 'result': dict(os.environ)}), flush=True)\n",
            encoding="utf-8",
        )
        env = {"PATH": "/usr/bin", "HTTPS_PROXY": "http://proxy.example:3128", "no_proxy": "localhost",
               "SSL_CERT_FILE": "/etc/ca.pem", "SSH_AUTH_SOCK": "/run/agent.sock",
               "GEMINI_API_KEY": "x", "ANTHROPIC_API_KEY": "x", "HERMES_HOME": "/h", "OMH_HOME": "/o", "TELEGRAM_BOT_TOKEN": "x"}
        if os.name == "nt":
            env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
        with patch.dict("os.environ", env, clear=True), antigravity.connected(sys.executable, cwd) as wire:
            seen = wire.incoming.get(timeout=5)["result"]
        for name in ("HTTPS_PROXY", "no_proxy", "SSL_CERT_FILE", "SSH_AUTH_SOCK"):
            self.assertEqual(seen[name.upper() if os.name == "nt" else name], env[name])
        self.assertFalse({"GEMINI_API_KEY", "ANTHROPIC_API_KEY", "HERMES_HOME", "OMH_HOME", "TELEGRAM_BOT_TOKEN"} & seen.keys())

    def test_opening_screen_can_start_a_new_chat_instead_of_the_paired_one(self):
        from omh.tui.agent_switch import Link
        from omh.tui.antigravity_view import choose_bridge

        shown = []

        class Terminal:
            keys = iter((b"f", b"f", b"f", b"n"))
            write = staticmethod(shown.append)
            size = staticmethod(lambda: (100, 30))

            def read(self, _timeout):
                return next(self.keys)

        link = Link(self.paths, Path(self.temp.name), "regular-1", "google-2")
        self.assertIs(choose_bridge(Terminal(), link, "/usr/bin/agy"), False)
        self.assertEqual((link.agy, link.replaces), (None, "google-2"))
        self.assertIn("New chat instead", "".join(shown))
        self.assertIn("instead of google-2", "".join(shown))

    def test_only_a_silent_agent_times_out_not_a_long_history(self):
        from omh.tui import antigravity_view
        from omh.tui.agent_switch import Link

        hello, opened = recording("2-resume")[:2]
        sid = opened["result"]["sessionId"]
        part = {"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
            "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "earlier reply "}}}}

        def reopen(*frames):
            now, waiting, shown = [0.0], iter(frames), []
            wire = SimpleNamespace(incoming=Queue(), send=self.sent.append)

            def read(_timeout):
                now[0] += 30
                frame = next(waiting, None)
                if frame:
                    wire.incoming.put(frame)
                return b"\x04" if not frame and (opened in frames or now[0] > 300) else b""

            terminal = SimpleNamespace(write=shown.append, size=lambda: (100, 30), resized=lambda: False, read=read)
            with patch.object(antigravity_view, "time", SimpleNamespace(monotonic=lambda: now[0])):
                antigravity_view.interact(terminal, wire, Link(self.paths, Path(self.temp.name), agy=sid), False)
            return "".join(shown)

        self.assertIn("earlier reply", reopen(hello, part, part, part, opened))
        with self.assertRaisesRegex(AgentError, "Timed out"):
            reopen(hello)

    def test_wire_rejects_truncated_or_non_rpc_data(self):
        for line in (b"{}", b"[]\n", b"not a frame\n", b"\xff\n",
                     b'{"jsonrpc":"2.0","id":3}\n', b'{"jsonrpc":"2.0","id":true,"result":{}}\n',
                     b'{"jsonrpc":"2.0","id":1,"result":{},"error":{}}\n'):
            with self.subTest(line=line), self.assertRaises(AgentError):
                antigravity.decode(line)
        self.assertEqual(antigravity.decode(b'{"jsonrpc":"2.0","id":3,"result":{}}\n')["id"], 3)

    def test_scoped_bridge_really_serves_mcp_without_the_workspace_on_sys_path(self):
        import subprocess

        frames = [{"jsonrpc": "2.0", "method": "initialize", "params": {}, "id": 1},
                  {"jsonrpc": "2.0", "method": "tools/list", "params": {}, "id": 2}]
        spec, = Session(self.sent.append, self.paths, None, True).servers
        self.assertEqual(spec["command"], sys.executable)
        # The regular suite runs an installed OMH; source-only test runners may not have it.
        if subprocess.run([sys.executable, "-I", "-P", "-c", "import omh.cli"], cwd=self.temp.name,
                          capture_output=True, timeout=15).returncode:
            self.skipTest("needs an installed omh to exercise the isolated MCP interpreter")
        got = subprocess.run([spec["command"], *spec["args"]], cwd=self.temp.name, text=True, capture_output=True,
                             input="".join(json.dumps(v) + "\n" for v in frames), timeout=20, check=True)
        hello, listed = map(json.loads, got.stdout.splitlines())
        self.assertEqual(hello["result"]["serverInfo"]["name"], "omh")
        self.assertIn("omh_dag_plan", [row["name"] for row in listed["result"]["tools"]])
