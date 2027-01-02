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
from omh.tui.antigravity_session import MAX_PERMISSION, AgentError, Permission, Session
from omh.tui.keys import BACKSPACE, CHAR, DOWN, END, ENTER, ESCAPE, HOME, RIGHT, TAB, Key, KeyDecoder, Paste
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

    def screen(self, view, cols=96, rows=20):
        frame = view.frame(cols, rows)
        self.assertLessEqual(len(frame.lines), rows)
        self.assertTrue(all(line_width(line) <= cols for line in frame.lines))
        if frame.cursor:
            y, x = frame.cursor
            self.assertTrue(0 <= y < rows and 0 <= x < cols)
        return "\n".join("".join(span.text for span in line) for line in frame.lines)

    def test_tab_discovers_only_commands_for_this_visit_and_stages_an_edit(self):
        view = self.view()
        self.chat.receive(recording("1-plain")[2])
        view.key(Key(TAB))
        screen = self.screen(view, 98, 54)
        self.assertIn("Commands", screen)
        self.assertIn("/hermes context", screen)
        self.assertIn("/compact", screen)
        self.assertIn("/sessions", screen)
        for char in "compacx":
            view.key(Key(CHAR, char))
        self.assertIn("No matches", self.screen(view))
        view.key(Key(ENTER))
        view.key(Key(BACKSPACE))
        self.assertIn("/compact", self.screen(view))
        view.key(Key(ENTER))
        self.assertEqual(view.composer.text, "/compact")
        self.assertEqual(len(self.sent), 2)
        view.key(Key(ENTER))
        self.assertEqual(self.sent[-1]["params"]["prompt"][0]["text"], "/compact")

    def test_tab_respects_prefix_cancel_and_ordinary_draft(self):
        view = self.view()
        view.key(Paste("/mo"))
        view.key(Key(TAB))
        self.assertIn("/model", self.screen(view))
        self.assertNotIn("/usage", self.screen(view))
        view.key(Key(ESCAPE))
        self.assertEqual(view.composer.text, "/mo")
        view.key(Key(TAB))
        view.key(Key(ENTER))
        self.assertEqual(view.composer.text, "/model")
        for draft in ("my request", "/omh plan a release", "/hermes\nnotes"):
            view.composer.replace(0, len(view.composer.text), draft)
            view.key(Key(TAB))
            self.assertIsNone(view.menu)
            self.assertEqual(view.composer.expanded(), draft)
        self.assertFalse(view.done)
        self.assertEqual(len(self.sent), 2)

    def test_model_shortcut_filters_labels_and_ids_without_submitting_the_draft(self):
        view = self.view()
        draft = "check these lines\n" * 80
        view.key(Paste(draft))
        original = view.composer.text, view.composer.caret, dict(view.composer.pastes)
        self.assertTrue(original[2])
        view.key(Key(CHAR, "g", ctrl=True))
        screen = self.screen(view)
        self.assertIn("Gemini 4 Neon", screen)
        self.assertIn("current", screen)
        self.assertIn("gemini-4-carbon", screen)
        for char in "4-CARB":
            view.key(Key(CHAR, char))
        self.assertNotIn("Neon", self.screen(view))
        self.assertIn("Gemini 4 Carbon", self.screen(view))
        view.key(Key(ESCAPE))
        self.assertEqual((view.composer.text, view.composer.caret, view.composer.pastes), original)
        view.key(Key(CHAR, "g", ctrl=True))
        for char in "4 carbon":
            view.key(Key(CHAR, char))
        self.assertIn("Gemini 4 Carbon", self.screen(view))
        view.key(Key(ENTER))
        self.assertEqual(self.sent[-1]["method"], "session/set_config_option")
        self.assertEqual(self.sent[-1]["params"]["value"], "gemini-4-carbon")
        view.key(Key(ENTER))
        view.key(Key(CHAR, "t", ctrl=True))
        self.assertIsNone(view.menu)
        self.assertEqual(self.chat.model, "Gemini 4 Neon")
        self.chat.receive(recording("7-lifecycle")[2])
        self.assertEqual(self.chat.model, "Gemini 4 Carbon")
        self.assertEqual(len(self.sent), 3)
        self.assertEqual((view.composer.text, view.composer.caret, view.composer.pastes), original)
        view.key(Key(ENTER))
        self.assertEqual(self.sent[-1]["params"]["prompt"][0]["text"], draft)

    def test_thinking_shortcut_reselect_is_local_and_a_stale_choice_cannot_apply(self):
        view = self.view()
        view.key(Key(CHAR, "t", ctrl=True))
        self.assertIn("Thinking level", self.screen(view))
        view.key(Key(ENTER))
        self.assertIsNone(view.menu)
        self.assertEqual(len(self.sent), 2)
        view.key(Key(CHAR, "t", ctrl=True))
        for char in "Extra":
            view.key(Key(CHAR, char))
        self.assertIn("xhigh", self.screen(view))
        self.chat.choices["thought_level"].pop("xhigh")
        view.key(Key(ENTER))
        self.assertIn("changed", rendered(self.chat.transcript))
        self.assertEqual(len(self.sent), 2)
        view.key(Key(CHAR, "t", ctrl=True))
        for char in "low":
            view.key(Key(CHAR, char))
        view.key(Key(ENTER))
        self.assertEqual(self.sent[-1]["params"], {"configId": "thought_level", "value": "low",
                                                    "sessionId": self.chat.session_id})

    def test_search_normalizes_only_for_matching_and_survives_narrow_frames(self):
        view = self.view()
        self.chat.choices["model"]["exact-id"] = "Café 東京"
        view.key(Paste("/model"))
        view.key(Key(ENTER))
        for char in "CAFE\u0301 東京z":
            view.key(Key(CHAR, char))
        for size in ((8, 3), (1, 1), (20, 6), (80, 24)):
            self.screen(view, *size)
        self.assertIn("No matches", self.screen(view))
        view.key(Key(DOWN))
        view.key(Key(ENTER))
        self.assertEqual(len(self.sent), 2)
        view.key(Key(BACKSPACE))
        self.assertIn("Café 東京", self.screen(view))
        view.key(Key(ENTER))
        self.assertEqual(self.sent[-1]["params"]["value"], "exact-id")

    def test_control_d_dismisses_the_picker_not_the_session(self):
        view = self.view()
        view.key(Key(TAB))
        view.key(Key(CHAR, "d", ctrl=True))
        self.assertFalse(view.done)
        self.assertIsNone(view.menu)
        view.key(Key(CHAR, "d", ctrl=True))
        self.assertTrue(view.done)

    def test_paste_filters_without_confirming_and_hidden_rows_cannot_change_model(self):
        view = self.view()
        view.key(Key(CHAR, "g", ctrl=True))
        view.key(Paste("ort\n/exit"))
        self.assertIn("Gemini 4 Neon", self.screen(view))
        view.key(Paste("claude"))
        self.assertNotIn("Gemini 4 Neon", self.screen(view))
        view.key(Key(CHAR, "n", ctrl=True))
        self.assertIn("› Claude Sonnet", self.screen(view))
        self.assertIn("Enlarge", self.screen(view, 20, 3))
        view.key(Key(ENTER))
        self.assertEqual(len(self.sent), 2)
        self.assertIn("› Claude Sonnet", self.screen(view))
        view.key(Key(ENTER))
        self.assertEqual(self.sent[-1]["params"]["value"], "claude-sonnet-5-5")

    def test_tab_can_filter_on_the_task_and_does_not_offer_unbound_agent_commands(self):
        view = self.view()
        self.chat.commands = ["compact", "compact", "bad name", "hermes", "bad/part", "exit"]
        view.key(Key(TAB))
        page = self.screen(view, 90, 5 + len(view.menu.rows))
        self.assertNotIn("bad", page)
        self.assertEqual(page.count("/compact"), 1)
        self.assertNotIn("/hermes   agy", page)
        for char in "workflow":
            view.key(Key(CHAR, char))
        self.assertIn("› /omh", self.screen(view))
        view.key(Key(ENTER))
        self.assertEqual(view.composer.text, "/omh ")
        self.assertEqual(len(self.sent), 2)

    def test_edit_a_rejected_command_or_cancelled_workflow_with_its_paste_intact(self):
        for prefix in ("/typo ", "/omh plan a software release "):
            with self.subTest(prefix=prefix):
                self.check_cancelled_draft(self.view(), prefix)
        self.assertEqual(len(self.sent), 2)

    def check_cancelled_draft(self, view, prefix):
        view.key(Paste(prefix))
        view.key(Paste("line\n" * 10))
        shown = view.composer.text
        self.assertTrue(view.composer.pastes)
        view.key(Key(ENTER))
        if prefix.startswith("/omh"):
            self.assertIn("workflows", self.screen(view))
            view.key(Key(ESCAPE))
        self.assertEqual(view.composer.text, shown)
        self.assertEqual(view.composer.expanded(), prefix + "line\n" * 10)

    def test_only_advertise_picker_shortcuts_when_they_work(self):
        view = self.view()
        self.assertIn("Tab commands", self.screen(view))
        self.chat.submit("working")
        self.assertNotIn("Tab commands", self.screen(view))
        for key in (Key(TAB), Key(CHAR, "g", ctrl=True), Key(CHAR, "t", ctrl=True)):
            view.key(key)
            self.assertIsNone(view.menu)

    def test_recalled_command_cannot_replace_mix_in_or_drop_a_waiting_draft(self):
        view = self.view()
        view.link.context = "private quote"
        view.key(Paste("keep this draft"))
        for command in ("/omh plan a release", "/hermes context", "/typo", "/exit", "/hermes"):
            view.composer.record(command)
            view.composer.recall(command)
            self.assertEqual(view.composer.text, command)
            view.key(Key(ENTER))
            self.assertIsNone(view.menu)
            self.assertEqual(view.composer.text, "keep this draft")
            self.assertFalse(view.done or view.link.returning)
        self.assertEqual(len(self.sent), 2)

    def test_split_paste_or_buffered_enter_closing_a_picker_never_sends_the_draft(self):
        from omh.tui import antigravity_view
        from omh.tui.agent_switch import Link

        for close, queued in ((b"\x03\r", []), (b"\x03\x1b[200~", [b"\r\x1b[201~"]), (b"\x03", [b"\r"])):
            with self.subTest(close=close, queued=queued):
                sent, shown = [], []
                wire = SimpleNamespace(incoming=Queue(), send=sent.append)
                for frame in recording("1-plain")[:2]:
                    wire.incoming.put(frame)
                keys = iter([b"draft\x07", close, b"!", b"\r", b"\x04"])
                buffered = []

                def read(timeout):
                    if buffered:
                        return buffered.pop(0)
                    if not timeout:
                        return b""
                    data = next(keys)
                    if data == close:
                        self.assertIn("Filter:", "".join(shown))
                        buffered.extend(queued)
                    return data

                terminal = SimpleNamespace(write=shown.append, size=lambda: (100, 30), resized=lambda: False, read=read)
                antigravity_view.interact(terminal, wire, Link(self.paths, Path(self.temp.name)), False)
                prompts = [f["params"]["prompt"][0]["text"] for f in sent if f.get("method") == "session/prompt"]
                self.assertEqual(prompts, ["draft!"])

    def drive(self, read, write, sent, clock):
        from omh.tui import antigravity_view
        from omh.tui.agent_switch import Link

        wire = SimpleNamespace(incoming=Queue(), send=sent.append)
        for frame in recording('1-plain')[:2]:
            wire.incoming.put(frame)
        terminal = SimpleNamespace(write=write, size=lambda: (108, 45), resized=lambda: False,
                                   read=lambda timeout: read(timeout, wire.incoming))
        with (patch.object(antigravity_view, 'KeyDecoder', return_value=KeyDecoder(clock)),
              patch.object(antigravity_view, 'time', SimpleNamespace(monotonic=clock))):
            antigravity_view.interact(terminal, wire, Link(self.paths, Path(self.temp.name)), False)

    def test_enter_received_while_busy_cannot_submit_when_it_settles_after_ready(self):
        for tail in (b'ft\r', b'ft\x1b[200~'):
            with self.subTest(tail=tail):
                sent, shown, now = [], [], [50.0]
                keys = iter([b'first\x1b[13u', b'dra', tail, b'' if tail.endswith(b'\r') else b'!\x1b[201~',
                             b'?', b'\x1b[13u', b'\x04'])

                def read(timeout, incoming):
                    if not timeout:
                        return b''
                    data = next(keys)
                    now[0] += 0.001 if data == tail else 0.1
                    if data == tail:
                        self.assertIn('Working', ''.join(shown))
                        shown.clear()
                        incoming.put({'jsonrpc': '2.0', 'id': 3, 'result': {'stopReason': 'end_turn'}})
                    if data == b'?':
                        self.assertIn('Ready', ''.join(shown))
                        self.assertEqual(len(sent), 3)
                    return data

                self.drive(read, shown.append, sent, lambda: now[0])
                prompts = [m['params']['prompt'][0]['text'] for m in sent if m.get('method') == 'session/prompt']
                self.assertEqual(prompts, ['first', 'draft?' if tail.endswith(b'\r') else 'draft!?'])

    def test_enter_waiting_in_terminal_during_ready_paint_keeps_edits_without_sending(self):
        for enter in (b'\r', b'\x1b[13u', b'\x1b[13;5u'):
            with self.subTest(enter=enter):
                sent, queued, now = [], [], [5.0]
                keys = iter([b'first\x1b[13u', b'draft', b'?', b'\x1b[13u', b'\x04'])
                finishing = False

                def write(data):
                    nonlocal finishing
                    if finishing and 'Ready' in data:
                        finishing = False
                        queued.extend([b'!', enter])

                def read(timeout, incoming):
                    nonlocal finishing
                    now[0] += 0.1
                    if queued:
                        return queued.pop(0)
                    if not timeout:
                        return b''
                    data = next(keys)
                    if data == b'draft':
                        finishing = True
                        incoming.put({'jsonrpc': '2.0', 'id': 3, 'result': {'stopReason': 'end_turn'}})
                    if data == b'?':
                        self.assertFalse(finishing)
                        self.assertEqual(len(sent), 3)
                    return data

                self.drive(read, write, sent, lambda: now[0])
                self.assertEqual([m['method'] for m in sent[2:]],
                                 ['session/prompt', 'session/prompt', 'session/cancel', 'session/close'])
                self.assertEqual([m['params']['prompt'][0]['text'] for m in sent[2:4]], ['first', 'draft!?'])

    def test_cancelling_session_listing_requires_enter_after_ready(self):
        enter, esc = b'\x1b[13u', b'\x1b[27u'
        for held, waiting, rest in ((enter, b'', b''), (enter[:3], b'', enter[3:]), (b'', b'!\r', b'')):
            with self.subTest(held=held, waiting=waiting):
                sent, queued, now = [], [], [10.0]
                keys = iter([b'/sessions' + enter, b'draft', esc + held, rest, b'?', enter, b'\x04'])
                states = []

                def write(data):
                    if not states and 'Listing sessions' in data:
                        states.append('busy')
                    elif states == ['busy'] and 'Ready' in data:
                        states.append('ready')
                        if waiting:
                            queued.append(waiting)

                def read(timeout, incoming):
                    now[0] += 0.1
                    if queued:
                        return queued.pop(0)
                    if not timeout:
                        return b''
                    data = next(keys)
                    if data == b'?':
                        self.assertEqual([m['method'] for m in sent[2:]], ['session/list'])
                        self.assertEqual(states, ['busy', 'ready'])
                    return data

                self.drive(read, write, sent, lambda: now[0])
                prompts = [m['params']['prompt'][0]['text'] for m in sent if m.get('method') == 'session/prompt']
                self.assertEqual(prompts, ['draft!?' if waiting else 'draft?'])

    def test_coarse_monotonic_tick_accepts_fresh_enter_and_still_drops_pre_ready_split_enter(self):
        enter, esc = b'\x1b[13u', b'\x1b[27u'
        sent = []
        keys = iter([b'/sessions' + enter, b'draft', esc + enter[:3], enter[3:], b'?', enter, b'\x04'])

        def read(timeout, incoming):
            return next(keys) if timeout else b''

        # A constant monotonic clock mirrors Windows GetTickCount64 ticks where Ready and the
        # next key read share one timestamp: fresh Enter must still submit, pre-Ready split Enter must not.
        self.drive(read, lambda _data: None, sent, lambda: 1000.0)
        prompts = [m['params']['prompt'][0]['text'] for m in sent if m.get('method') == 'session/prompt']
        self.assertEqual(prompts, ['draft?'])

    def test_confirmation_queued_during_paint_is_not_a_fresh_decision(self):
        for mode in (True, False):
            with self.subTest(mode=mode):
                sent, buffered, now = [], [], [50.0]
                enter = b'\x1b[13u'
                keys = iter([(b'/permissions auto' if mode else b'edit') + enter, b'', b'\x1b[C', enter, b'\x04'])
                injected = []

                def write(data):
                    if ('› Apply' if mode else '› Allow once') in data and not injected:
                        injected.append(True)
                        buffered.append(b'\r')

                def read(timeout, incoming):
                    if buffered:
                        return buffered.pop(0)
                    if not timeout:
                        return b''
                    data = next(keys)
                    now[0] += 1
                    if data == b'' and not mode:
                        ask = next(f for f in recording('3-allow-once') if f.get('method') == 'session/request_permission')
                        ask['params']['sessionId'] = self.chat.session_id
                        incoming.put(ask)
                    if data == enter:
                        self.assertTrue(injected)
                        self.assertEqual(len(sent), 2 if mode else 3)
                    return data

                self.drive(read, write, sent, lambda: now[0])
                if mode:
                    self.assertEqual([m['params']['value'] for m in sent if m.get('method') == 'session/set_config_option'], ['auto'])
                else:
                    self.assertEqual([m['result']['outcome']['optionId'] for m in sent if 'result' in m], ['allow'])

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

    def test_large_write_is_reviewable_through_its_final_character(self):
        view = self.view()
        self.chat.submit("new file")
        ask = next(f for f in recording("3-allow-once") if f.get("method") == "session/request_permission")
        args = {"Path": "notes.md", "Content": "abc\n" * 17000 + "final marker"}
        call = {"toolCallId": "edit", "name": "write_file", "title": "File notes.md", "args": args, "rawInput": args}
        ask["params"].update(sessionId=self.chat.session_id, toolCall=call)
        self.chat.receive(ask)
        self.assertIsInstance(self.chat.permission, Permission)
        self.assertTrue(json.loads(self.chat.permission.detail) == call)
        self.assertIn("PgDn", self.screen(view))
        view.key(Key(RIGHT))
        view.key(Key(ENTER))
        self.assertIsNotNone(self.chat.permission)
        view.key(Key(END))
        self.assertIn("final marker", self.screen(view).replace("\n", ""))
        view.key(Key(RIGHT))
        self.assertIn("› Allow once", self.screen(view))
        view.key(Key(HOME))
        self.assertNotIn("› Allow once", self.screen(view))
        view.key(Key(END))
        self.screen(view)
        view.key(Key(RIGHT))
        self.screen(view)
        view.key(Key(ENTER))
        self.assertEqual(self.sent[-1]["result"]["outcome"]["optionId"], "allow")

    def test_missing_title_with_named_input_and_oversized_call(self):
        self.chat.submit("test")
        ask = next(f for f in recording("3-allow-once") if f.get("method") == "session/request_permission")
        call = {"toolCallId": "read-1", "name": "read_file", "rawInput": {"Path": "../sibling/file"}}
        ask["params"].update(sessionId=self.chat.session_id, toolCall=call)
        self.chat.receive(ask)
        self.assertIsNotNone(self.chat.permission)
        self.assertIn("../sibling/file", self.chat.permission.detail)
        self.chat.answer(False)
        call["rawInput"] = {"Content": "x" * MAX_PERMISSION}
        self.chat.receive({**ask, "id": "large"})
        self.assertIsNone(self.chat.permission)
        self.assertEqual(self.sent[-1]["result"]["outcome"], {"outcome": "cancelled"})
        self.assertIn("smaller", rendered(self.chat.transcript))

    def test_local_status_keys_permissions_and_effort_timeout(self):
        view = self.view()
        for command in ("/status", "/keys", "/permissions"):
            view.key(Paste(command))
            view.key(Key(ENTER))
        notice = rendered(self.chat.transcript)
        for label in ("Gemini 4 Neon", "high", "Ctrl+T", "Allow once"):
            self.assertIn(label, notice)
        self.assertNotIn(self.chat.session_id, notice)
        self.assertEqual(len(self.sent), 2)
        self.assertIn("session mode", self.screen(view))
        view.key(Key(ESCAPE))
        view.key(Paste("/effort max"))
        view.key(Key(ENTER))
        self.assertEqual(self.sent[-1]["params"]["value"], "xhigh")
        view.key(Paste("not sent"))
        self.assertIn("Setting effort", self.screen(view))
        self.chat.config_deadline = 0
        self.assertTrue(self.chat.expire_config())
        self.chat.receive({"jsonrpc": "2.0", "id": 3, "result": {"configOptions": []}})
        self.assertEqual(self.chat.selected["thought_level"], "high")
        self.assertEqual(view.composer.text, "not sent")
        self.assertEqual(len(self.sent), 3)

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
        self.assertIsNotNone(self.chat.permission)
        view.key(Key(ESCAPE))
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
        self.assertEqual(self.chat.permission.request_id, "third")
        view.key(Key(ESCAPE))
        self.assertEqual(self.sent[-1]["id"], "third")
        self.assertEqual(self.sent[-1]["result"]["outcome"]["optionId"], "deny")

    def test_typing_continue_does_not_decide_even_after_allow_is_selected(self):
        view = self.view()
        self.chat.submit("test")
        ask = next(f for f in recording("3-allow-once") if f.get("method") == "session/request_permission")
        ask["params"]["sessionId"] = self.chat.session_id
        self.chat.receive(ask)
        for select in (False, True):
            view.frame(100, 45)
            if select:
                view.key(Key(RIGHT))
                view.frame(100, 45)
            for letter in "continue":
                view.key(Key(CHAR, letter))
            view.key(Key(ENTER))
            self.assertIsNotNone(self.chat.permission)
            self.assertIn("Not sent", self.screen(view, 100, 45))
        view.key(Key(RIGHT))
        view.frame(100, 45)
        view.key(Key(ENTER))
        self.assertEqual(self.sent[-1]["result"]["outcome"]["optionId"], "allow")

    def test_parallel_requests_with_empty_arguments_are_reviewed_one_at_a_time(self):
        view = self.view()
        self.chat.submit("test")
        ask = next(f for f in recording("3-allow-once") if f.get("method") == "session/request_permission")
        for i in (1, 2, 3):
            call = {"toolCallId": str(i), "title": f"omh_status {i}", "rawInput": {}}
            self.chat.receive({**ask, "id": i, "params": {**ask["params"], "sessionId": self.chat.session_id,
                                                          "toolCall": call}})
        self.assertEqual(len(self.sent), 3)
        self.assertIn("omh_status 1", self.screen(view))
        view.key(Key(ESCAPE))
        self.assertEqual(self.sent[-1]["id"], 1)
        self.assertIn("omh_status 2", self.screen(view))
        self.chat.cancel()
        self.assertEqual([f["id"] for f in self.sent if "result" in f], [1, 2, 3])
        self.assertIsNone(self.chat.permission)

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

    def test_another_sessions_offer_drops_old_input_before_accepting_a_new_choice(self):
        from omh.tui.agent_switch import Link
        from omh.tui.antigravity_view import choose_bridge

        for previous in ([b'y'], [b'\x1b[200~', b'y\x1b[201~'], [b's', b'\r']):
            with self.subTest(previous=previous):
                shown, queued = [], list(previous)

                def read(timeout):
                    if queued:
                        return queued.pop(0)
                    return b'n' if timeout else b''

                terminal = SimpleNamespace(write=shown.append, size=lambda: (108, 40), read=read)
                link = Link(self.paths, Path(self.temp.name), 'owner', 'other-session')
                self.assertIs(choose_bridge(terminal, link, '/usr/bin/agy'), False)
                self.assertIn('Resume other-session', ''.join(shown))
                self.assertFalse(link.sync)

    def test_opening_screen_can_start_a_new_chat_instead_of_the_paired_one(self):
        from omh.tui.agent_switch import Link
        from omh.tui.antigravity_view import choose_bridge

        shown = []

        class Terminal:
            keys = iter((b"f", b"f", b"f", b"n"))
            write = staticmethod(shown.append)
            size = staticmethod(lambda: (100, 30))

            def read(self, timeout):
                return next(self.keys) if timeout else b''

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
