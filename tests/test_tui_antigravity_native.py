"""Native ACP traffic at the foreground Session boundary, with no process or account."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from omh.paths import OmhPaths
from omh.tui import antigravity
from omh.tui.agent_switch import from_transcript
from omh.tui.antigravity_session import PROMPT, AgentError, Session
from omh.tui.theme import DEFAULT_THEME
from omh.tui.transcript import (
    TOOL_ERROR, TOOL_OK, AssistantBlock, NoticeBlock, SteerBlock, ToolGroup, UserBlock, block_rows,
)


AGENT = "Antigravity ACP Server"


def initialize(*, name=AGENT, version="1.6.7", sessions=None, prompts=None, load=True):
    if sessions is None:
        sessions = {key: {} for key in ("list", "load", "resume", "close", "fork", "additionalDirectories")}
    if prompts is None:
        prompts = {"image": True, "audio": True, "embeddedContext": True}
    return {"protocolVersion": 1, "agentInfo": {"name": name, "version": version}, "agentCapabilities": {
        "sessionCapabilities": sessions, "loadSession": load, "promptCapabilities": prompts}}


class NativeSession(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.paths = OmhPaths(self.root / "omh", self.root / "hermes")
        self.extra = self.root / "extra project"
        self.extra.mkdir()
        self.fresh()

    def fresh(self, resume=None):
        self.sent = []
        self.chat = Session(self.sent.append, self.paths, resume, False)
        self.chat.transcript.cwd = str(self.root)

    def start(self, **options):
        self.chat.start()
        self.reply(1, **initialize(**options))

    def open(self, **options):
        self.start(**options)
        self.reply(2, sessionId="chat")

    def reply(self, request_id, **result):
        self.chat.receive({"jsonrpc": "2.0", "id": request_id, "result": result})

    def refuse(self, request_id):
        self.chat.receive({"jsonrpc": "2.0", "id": request_id,
                           "error": {"code": -32602, "message": "PRIVATE", "data": {"token": "SECRET"}}})

    def update(self, kind, /, *, sid="chat", **fields):
        self.chat.receive({"jsonrpc": "2.0", "method": "session/update", "params": {
            "sessionId": sid, "update": {"sessionUpdate": kind, **fields}}})

    def text(self, text, role="agent", **fields):
        self.update(f"{role}_message_chunk", content={"type": "text", "text": text}, **fields)

    def methods(self):
        return [frame["method"] for frame in self.sent if "method" in frame]

    def permission(self, request_id="p"):
        self.chat.receive({"jsonrpc": "2.0", "method": "session/request_permission", "id": request_id,
                           "params": {"sessionId": "chat", "toolCall": {"toolCallId": "tool", "name": "edit", "args": {}},
                                      "options": [{"kind": "reject_once", "optionId": "no"}]}})

    def question(self, request_id="q", sid="chat", method="elicitation/create"):
        params = {"sessionId": sid, "mode": "form", "message": "Pick a name", "requestedSchema": {
            "type": "object", "properties": {"name": {"type": "string"}}}}
        self.chat.receive({"jsonrpc": "2.0", "method": method, "id": request_id, "params": params})
        return params

    def callbacks(self):
        self.synced, self.settled, self.ended = [], [], []
        self.chat.on_complete = self.synced.append
        self.chat.on_settled = lambda reason, stopped: self.settled.append((reason, stopped))
        self.chat.on_question_end = lambda: self.ended.append(True)


class LifecycleTests(NativeSession):
    def test_fast_listing_without_load_filters_and_paginates_in_the_same_workspace(self):
        self.open(sessions={"list": {}, "resume": {}}, load=False)
        pages = []
        self.chat.on_list = lambda rows, cursor: pages.append((rows, cursor))
        self.chat.list_sessions()
        self.assertFalse(self.chat.supports_list or self.chat.pending)
        self.assertEqual(self.methods(), ["initialize", "session/new"])
        self.assertTrue(getattr(self.chat, "supports_resume_list", False))
        self.chat.list_sessions(fast=True)
        self.assertEqual(self.sent[-1]["params"], {"cwd": str(self.root)})
        self.reply(3, sessions=[{"sessionId": "foreign", "cwd": str(self.extra)}], nextCursor="next")
        self.assertEqual(pages, [([], "next")])
        self.chat.list_sessions(pages[-1][1], fast=True)
        self.assertEqual(self.sent[-1]["params"], {"cwd": str(self.root), "cursor": "next"})
        self.reply(4, sessions=[{"sessionId": "pick", "cwd": str(self.root)}])
        self.assertEqual(pages[-1], ([("pick", "pick")], ""))
        self.assertEqual(self.methods(), ["initialize", "session/new", "session/list", "session/list"])

    def test_resume_listing_requires_list_and_either_resume_or_legacy_load(self):
        for sessions, load, allowed in (({"list": {}}, True, True), ({"resume": {}}, True, False),
                                        ({"list": {}, "resume": True}, False, False)):
            with self.subTest(sessions=sessions, load=load):
                self.fresh()
                self.open(sessions=sessions, load=load)
                self.assertIs(self.chat.supports_list, allowed)
                self.assertIs(getattr(self.chat, "supports_resume_list", None), allowed)
                self.chat.list_sessions(fast=True)
                self.assertEqual(self.methods().count("session/list"), int(allowed))

    def test_fast_resume_is_opt_in_and_does_not_replay_history(self):
        self.fresh("chat")
        self.chat.fast_resume = True
        self.chat.extra_dirs = (str(self.extra),)
        self.start(load=False)
        self.assertEqual(self.sent[-1], {"jsonrpc": "2.0", "id": 2, "method": "session/resume", "params": {
            "sessionId": "chat", "cwd": str(self.root), "mcpServers": [], "additionalDirectories": [str(self.extra)]}})
        self.text("not history")
        self.reply(2)
        self.assertEqual(self.chat.session_id, "chat")
        self.assertFalse(self.chat.transcript.blocks)
        self.assertTrue(self.chat.supports_resume and self.chat.supports_dirs and self.chat.supports_fork)
        self.assertTrue(self.chat.supports_audio and self.chat.supports_embedded)
        self.chat.close()
        self.chat.close()
        self.reply(3, sessionId="other")
        self.chat.submit("closed")
        self.assertEqual(self.methods(), ["initialize", "session/resume", "session/close"])
        self.assertEqual(self.sent[-1]["params"], {"sessionId": "chat"})
        self.assertNotEqual(self.chat.session_id, "other")

    def test_normal_load_and_legacy_fast_fallback_have_no_implicit_retry(self):
        for fast in (False, True):
            with self.subTest(fast=fast):
                self.fresh("chat")
                self.chat.fast_resume = fast
                self.start(sessions={} if fast else None)
                self.assertEqual(self.methods(), ["initialize", "session/load"])
                self.assertNotIn("additionalDirectories", self.sent[-1]["params"])
        self.fresh("chat")
        self.chat.fast_resume = True
        self.start()
        with self.assertRaisesRegex(AgentError, "chat"):
            self.refuse(2)
        self.assertEqual(self.methods(), ["initialize", "session/resume"])

    def test_fork_has_its_own_id_and_only_explicit_source_and_point(self):
        for point in ("", "m-1"):
            with self.subTest(point=point):
                self.fresh()
                self.chat.fork_from = "source"
                self.chat.fork_point = point
                self.chat.extra_dirs = (str(self.extra),)
                self.start()
                params = {"sessionId": "source", "cwd": str(self.root), "mcpServers": [],
                          "additionalDirectories": [str(self.extra)]}
                if point:
                    params["_meta"] = {"jetbrains": {"air": {"fork": {"messageId": point}}}}
                self.assertEqual(self.sent[-1], {"jsonrpc": "2.0", "id": 2, "method": "session/fork", "params": params})
                self.text("not the new chat", sid="source")
                self.reply(2, sessionId="branch")
                self.assertEqual(self.chat.session_id, "branch")
                self.assertFalse(self.chat.transcript.blocks)
                self.chat.submit("continue")
                self.assertEqual(self.sent[-1]["params"]["sessionId"], "branch")

    def test_unsupported_or_ambiguous_open_never_degrades_to_new_or_load(self):
        for resume, source, point, extra, options in (
            (None, "source", "", (), {"sessions": {"fork": True}}),
            (None, "source", "m1", (), {"version": "1.5.27"}),
            (None, "source", "m1", (), {"name": "other"}),
            (None, "", "m1", (), {}), (None, "../bad", "", (), {}), (None, "source", "m\x1b", (), {}),
            ("elsewhere", "source", "", (), {}), ("bad id", "", "", (), {}),
            ("chat", "", "", (str(self.extra),), {"sessions": {"additionalDirectories": False}}),
            (None, "", "", ("relative",), {}), (None, "", "", (str(self.extra) + "\n",), {}),
            (None, "", "", (str(self.extra), str(self.extra)), {}),
        ):
            with self.subTest(resume=resume, source=source, point=point, extra=extra, options=options):
                self.fresh(resume)
                self.chat.fork_from, self.chat.fork_point, self.chat.extra_dirs = source, point, extra
                with self.assertRaises(AgentError):
                    self.start(**options)
                self.assertFalse(self.chat.session_id)
                self.assertFalse(set(self.methods()) - {"initialize"})

    def test_open_never_rebinds_a_session_or_forks_back_to_the_source(self):
        for resume, source, returned in (("chat", "", "other"), (None, "source", "source"),
                                         (None, "source", ""), (None, "source", "../other")):
            with self.subTest(returned=returned):
                self.fresh(resume)
                self.chat.fast_resume, self.chat.fork_from = bool(resume), source
                self.start()
                with self.assertRaises(AgentError):
                    self.reply(2, sessionId=returned)
                self.assertFalse(self.chat.session_id)
                self.assertEqual(len(self.sent), 2)

    def test_new_and_load_include_only_the_reviewed_roots_and_close_is_optional(self):
        for resume in (None, "chat"):
            with self.subTest(resume=resume):
                self.fresh(resume)
                self.chat.extra_dirs = (str(self.extra),)
                self.open(sessions={"additionalDirectories": {}, "close": True})
                self.assertEqual(self.sent[-1]["params"].get("additionalDirectories"), [str(self.extra)])
                self.chat.close()
                self.assertEqual(len(self.sent), 2)


class SteeringTests(NativeSession):
    def test_only_known_builds_can_steer_live_plain_text(self):
        for name, version, enabled in ((AGENT, "1.5.0", True), (AGENT, "1.6.7", True), ("other", "1.6.7", False),
                                       (AGENT, "1.4.99", False), (AGENT, "1.6.7-rc1", False), (AGENT, None, False)):
            with self.subTest(name=name, version=version):
                self.fresh()
                self.open(name=name, version=version)
                self.assertIs(getattr(self.chat, "supports_steer", None), enabled)
                self.assertFalse(self.chat.steer("idle"))
                self.chat.submit("original")
                for bad in (" ", "  /usage", "!date", "x" * 64001):
                    self.assertFalse(self.chat.steer(bad))
                self.assertIs(self.chat.steer("guidance"), enabled)
                self.assertEqual(self.methods().count(PROMPT), 2 if enabled else 1)
                self.chat.cancel()
                self.assertFalse(self.chat.steer("stopping"))

    def test_both_reply_orders_hold_approval_stats_and_queue_until_all_ids_settle(self):
        for first, last in ((3, 4), (4, 3)):
            with self.subTest(first=first):
                self.fresh()
                self.callbacks()
                self.open()
                self.chat.submit("one", outgoing="context plus one")
                self.update("tool_call", toolCallId="tool", name="edit", status="in_progress")
                self.permission()
                approval = self.chat.permission
                self.assertIsNotNone(approval)
                self.assertTrue(self.chat.steer("two"))
                self.assertEqual(self.sent[-1], {"jsonrpc": "2.0", "method": PROMPT, "id": 4, "params": {
                    "sessionId": "chat", "prompt": [{"type": "text", "text": "two"}]}})
                self.assertFalse(self.chat.stopping)
                self.reply(first, stopReason="end_turn", usage={"totalTokens": 23 if first == 3 else 999})
                self.reply(first, stopReason="cancelled")
                self.reply(str(last), stopReason="cancelled")
                self.assertEqual(self.chat.pending, PROMPT)
                self.assertTrue(self.chat.transcript.tool_running())
                self.assertIs(self.chat.permission, approval)
                self.assertFalse(self.synced or self.settled or self.ended)
                self.assertIn("1 running", self.chat.stats.report())
                self.chat.answer(False)
                self.assertEqual(self.sent[-1]["result"]["outcome"]["optionId"], "no")
                self.update("tool_call_update", toolCallId="tool", status="completed")
                self.text("whole reply")
                self.reply(last, stopReason="end_turn", usage={"totalTokens": 23 if last == 3 else 999})
                self.assertFalse(self.chat.pending or self.synced)
                self.assertEqual(self.settled, [("end_turn", False)])
                self.assertEqual(self.ended, [True])
                self.assertEqual(self.chat.copy_reply.text, "whole reply")
                self.assertIn("1 turn · 1 completed", self.chat.stats.report())
                self.assertIn("23 total", self.chat.stats.report())
                self.assertEqual(self.methods(), ["initialize", "session/new", PROMPT, PROMPT])

    def test_multiple_steers_and_late_ack_cannot_settle_a_reentrant_queued_turn(self):
        self.callbacks()
        self.open()
        self.chat.submit("one")
        self.text("before ")
        self.assertTrue(self.chat.steer("alpha"))
        self.assertTrue(self.chat.steer("beta"))

        def advance(reason, stopped):
            self.settled.append((reason, stopped))
            if len(self.settled) == 1:
                self.chat.submit("queued")

        self.chat.on_settled = advance
        self.reply(5)
        self.text("after")
        self.reply(3, stopReason="end_turn")
        self.assertFalse(self.settled)
        self.assertEqual(self.chat.sequence, 5)
        self.reply(4, stopReason="end_turn")
        self.assertEqual(self.chat.sequence, 6)
        self.assertEqual(self.sent[-1]["params"]["prompt"][0]["text"], "queued")
        self.refuse(5)
        self.reply(3, stopReason="end_turn")
        self.assertEqual(self.chat.pending, PROMPT)
        self.assertEqual(len(self.settled), 1)
        self.assertFalse(self.synced)
        self.text("new")
        self.reply(6, stopReason="end_turn")
        self.assertEqual(self.synced, [self.chat.transcript])
        self.assertEqual([b.text for b in self.chat.transcript.blocks if isinstance(b, AssistantBlock)],
                         ["before after", "new"])
        self.assertIn("2 turns · 2 completed", self.chat.stats.report())

    def test_refused_steer_never_becomes_a_retry_or_a_synchronized_turn(self):
        self.callbacks()
        self.open()
        self.chat.submit("original")
        self.assertTrue(self.chat.steer("not for retry"))
        self.refuse(4)
        self.assertFalse(self.settled)
        self.text("original answer")
        self.reply(3, stopReason="end_turn")
        self.assertEqual(self.methods(), ["initialize", "session/new", PROMPT, PROMPT])
        self.assertFalse(self.synced)
        self.assertEqual(len(self.settled), 1)
        steer, = [b for b in self.chat.transcript.blocks if isinstance(b, SteerBlock)]
        self.assertEqual(steer.state, "refused")
        self.assertNotIn("PRIVATE", steer.outcome)
        self.assertIn("1 completed", self.chat.stats.report())

    def test_unconfirmed_steer_blocks_queue_settlement_but_keeps_original_stats(self):
        original = {"id": 3, "result": {"stopReason": "end_turn", "usage": {"totalTokens": 23}}}
        for refusal in ({"error": {"code": -32602}}, {"result": {"stopReason": "cancelled"}}, {"result": None}):
            steer = {"id": 4, **refusal}
            for first, last in ((original, steer), (steer, original)):
                with self.subTest(refusal=refusal, first=first["id"]):
                    self.fresh()
                    self.callbacks()
                    self.open()
                    self.chat.submit("original")
                    self.assertTrue(self.chat.steer("guidance"))
                    self.chat.receive({"jsonrpc": "2.0", **first})
                    self.assertFalse(self.settled)
                    self.chat.receive({"jsonrpc": "2.0", **last})
                    self.assertEqual(self.settled, [("error", False)])
                    self.assertFalse(self.synced or self.chat.pending)
                    self.assertIn("1 turn · 1 completed", self.chat.stats.report())
                    self.assertIn("23 total", self.chat.stats.report())
                    self.assertEqual(self.methods().count(PROMPT), 2)

    def test_cancel_or_error_across_steering_ends_the_turn_once(self):
        for cancel in (True, False):
            with self.subTest(cancel=cancel):
                self.fresh()
                self.callbacks()
                self.open()
                self.chat.submit("one")
                self.assertTrue(self.chat.steer("two"))
                if cancel:
                    self.chat.cancel()
                    self.chat.cancel()
                    self.reply(3, stopReason="cancelled")
                else:
                    self.refuse(3)
                self.assertFalse(self.settled)
                self.reply(4, stopReason="end_turn")
                self.assertEqual(self.settled, [("cancelled" if cancel else "error", cancel)])
                self.assertEqual(self.methods().count("session/cancel"), int(cancel))
                self.assertFalse(self.synced or self.chat.stopping)
                self.assertIn("1 interrupted" if cancel else "1 failed", self.chat.stats.report())


class QuestionTests(NativeSession):
    def test_cancel_with_permission_answers_only_the_still_open_form_once(self):
        for answered in (False, True):
            with self.subTest(answered=answered):
                self.fresh()
                self.chat.on_question = lambda *_: True
                self.chat.on_question_end = lambda: not answered
                self.open()
                self.chat.submit("ask")
                self.question(0)
                if answered:
                    self.chat.send({"jsonrpc": "2.0", "id": 0, "result": {"action": "decline"}})
                self.permission()
                self.assertIsNotNone(self.chat.permission)
                self.chat.cancel()
                self.chat.cancel()
                self.reply(3, stopReason="cancelled")
                self.assertEqual(self.sent[3:], [
                    {"jsonrpc": "2.0", "id": 0, "result": {"action": "decline" if answered else "cancel"}},
                    {"jsonrpc": "2.0", "id": "p", "result": {"outcome": {"outcome": "cancelled"}}},
                    {"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": "chat"}},
                ])

    def test_forms_are_opt_in_session_scoped_and_distinct_from_permissions(self):
        questions = []
        self.chat.on_question = lambda request_id, params: not questions.append((request_id, params))
        self.callbacks()
        self.open()
        self.assertEqual(self.sent[0]["params"]["clientCapabilities"], {"elicitation": {"form": {}}})
        self.question("idle")
        self.chat.submit("ask me")
        self.question("foreign", "other")
        self.assertFalse(questions)
        self.assertEqual([frame["id"] for frame in self.sent if "result" in frame], ["idle", "foreign"])
        before = len(self.sent)
        params = self.question(7)
        self.assertEqual(questions, [(7, params)])
        self.assertIsNone(self.chat.permission)
        self.assertEqual(len(self.sent), before)
        self.chat.cancel()
        self.assertEqual(self.ended, [True])
        self.question("stopping")
        self.assertEqual(self.sent[-1]["result"], {"action": "cancel"})
        self.reply(3, stopReason="cancelled")
        self.assertEqual(self.ended, [True])
        self.assertEqual(questions, [(7, params)])

    def test_unhandled_requests_decline_without_breaking_the_prompt(self):
        for callback in (None, lambda *_: False):
            with self.subTest(callback=callback):
                self.fresh()
                self.chat.on_question = callback
                self.open()
                if not callback:
                    self.assertEqual(self.sent[0]["params"]["clientCapabilities"], {})
                self.chat.submit("hello")
                for method in ("elicitation/create", "session/request_elicitation"):
                    self.question(method, method=method)
                    self.assertEqual(self.sent[-1], {"jsonrpc": "2.0", "id": method, "result": {"action": "cancel"}})
                self.assertEqual(self.chat.pending, PROMPT)
                self.reply(3, stopReason="end_turn")

    def test_terminal_response_or_disconnect_dismisses_the_form_once(self):
        for end in ("error", "reply", "close"):
            with self.subTest(end=end):
                self.fresh()
                self.callbacks()
                self.chat.on_question = lambda *_: True
                self.open()
                self.chat.submit("question")
                self.question()
                if end == "error":
                    self.refuse(3)
                elif end == "reply":
                    self.reply(3, stopReason="end_turn")
                self.chat.close()
                self.chat.close()
                self.assertEqual(self.ended, [True])


class UsageTests(NativeSession):
    def advertise(self, *names, sid="chat"):
        self.update("available_commands_update", sid=sid, availableCommands=[{"name": name} for name in names])

    def test_only_an_exact_live_advertisement_from_a_compatible_server_allows_usage(self):
        for name, version, allowed in ((AGENT, "1.5.31", True), (AGENT, "1.5.30", False), ("other", "1.6.7", False),
                                       (AGENT, "1.5.31-custom", False), (AGENT, "1.6.7", True)):
            with self.subTest(name=name, version=version):
                self.fresh()
                self.open(name=name, version=version)
                self.assertFalse(self.chat.native_usage())
                self.advertise("usage", sid="other")
                self.assertFalse(self.chat.native_usage())
                self.advertise("Usage", "usage\x00", "/usage", "usage ", None)
                self.assertFalse(self.chat.native_usage())
                self.advertise("usage")
                self.advertise("plan")
                self.assertFalse(self.chat.native_usage())
                self.advertise("usage")
                self.assertIs(self.chat.native_usage(), allowed)
                self.assertEqual(self.methods().count(PROMPT), int(allowed))

    def test_usage_is_a_bounded_notice_not_dialogue_stats_queue_or_an_action(self):
        self.chat.on_question = lambda *_: self.fail("usage opened a question")
        self.open()
        self.advertise("usage")
        self.chat.submit("original")
        self.assertFalse(self.chat.native_usage())
        self.text("copy this")
        self.reply(3, stopReason="end_turn", usage={"totalTokens": 42})
        self.callbacks()
        self.update("usage_update", used=8, size=32)
        previous = self.chat.copy_reply, self.chat.stats.report(), self.chat.usage
        dialogue = from_transcript(self.chat.transcript, "Antigravity")
        self.assertTrue(self.chat.native_usage())
        self.assertEqual(self.sent[-1], {"jsonrpc": "2.0", "id": 4, "method": PROMPT, "params": {
            "sessionId": "chat", "prompt": [{"type": "text", "text": "/usage"}]}})
        self.assertFalse(self.chat.native_usage() or self.chat.steer("new steer"))
        self.chat.submit("not queued")
        self.permission()
        self.assertIsNone(self.chat.permission)
        self.assertEqual(self.sent[-1]["result"]["outcome"], {"outcome": "cancelled"})
        self.question()
        self.assertEqual(self.sent[-1]["result"], {"action": "cancel"})
        self.update("usage_update", used=13, size=4096)
        self.text("FOREIGN", sid="other")
        self.text("hidden", role="user")
        self.text("history: ")
        self.text("150 tokens\x1b[31m\u202e\x00\n" + "x" * 50000 + "END")
        self.update("tool_call", toolCallId="1", title="PRIVATE")
        self.reply(4, stopReason="end_turn", usage={"totalTokens": 9999})
        self.assertFalse(self.synced or self.settled or self.ended or self.chat.pending)
        self.assertEqual(previous, (self.chat.copy_reply, self.chat.stats.report(), self.chat.usage))
        self.assertEqual(dialogue, from_transcript(self.chat.transcript, "Antigravity"))
        notice = self.chat.transcript.blocks[-1]
        self.assertIsInstance(notice, NoticeBlock)
        self.assertIn("history: 150 tokens", notice.text)
        self.assertLess(len(notice.text), 17000)
        for hidden in ("\x1b", "\x00", "\u202e", "END", "FOREIGN", "PRIVATE", "hidden"):
            self.assertNotIn(hidden, notice.text)
        self.assertEqual(self.methods(), ["initialize", "session/new", PROMPT, PROMPT])

    def test_usage_keeps_bound_configuration_changes_and_rejects_withdrawn_options(self):
        self.open()
        old = [{"id": "model", "type": "select", "currentValue": "old", "options": [{"value": "old"}]}]
        self.update("config_option_update", configOptions=old)
        self.assertIn("old", self.chat.choices["model"])
        self.advertise("usage")
        self.assertTrue(self.chat.native_usage())
        self.update("config_option_update", configOptions=[
            {"id": "model", "type": "select", "currentValue": "new", "options": [{"value": "new"}, {"value": "alt"}]},
            {"id": "mode", "type": "select", "category": "mode", "currentValue": "plan", "options": [{"value": "plan"}]},
        ])
        self.update("config_option_update", sid="other", configOptions=old)
        self.text("history")
        self.reply(3, stopReason="end_turn")
        self.assertFalse(self.chat.configure("model", "old"))
        self.assertEqual(self.chat.selected, {"model": "new", "mode": "plan"})
        self.assertEqual(self.chat.model, "new")
        self.assertTrue(self.chat.configure("model", "alt"))
        self.assertEqual(self.sent[-1]["params"]["value"], "alt")

    def test_direct_submission_cannot_bypass_the_native_usage_gate(self):
        self.open()
        for text, outgoing in ((" /usage", None), ("message", "/usage"), ("/usage quota", None)):
            with self.subTest(text=text), self.assertRaises(AgentError):
                self.chat.submit(text, outgoing=outgoing)
        self.assertEqual(len(self.sent), 2)
        self.assertFalse(self.chat.transcript.blocks or self.chat.pending)

    def test_refused_and_cancelled_usage_discards_its_stream_without_fallback(self):
        self.open()
        self.callbacks()
        self.advertise("usage")
        self.assertTrue(self.chat.native_usage())
        self.text("failed detail")
        self.refuse(3)
        self.assertTrue(self.chat.native_usage())
        self.text("cancelled detail")
        self.chat.cancel()
        self.reply(4, stopReason="end_turn")
        self.assertEqual(self.methods(), ["initialize", "session/new", PROMPT, PROMPT, "session/cancel"])
        self.assertFalse(self.synced or self.settled or self.ended or self.chat.pending)
        notices = " ".join(block.text for block in self.chat.transcript.blocks)
        self.assertIn("usage", notices.lower())
        for private in ("PRIVATE", "SECRET", "failed detail", "cancelled detail"):
            self.assertNotIn(private, notices)
        self.assertIn("0 turns", self.chat.stats.report())


class ResourceTests(NativeSession):
    image = {"type": "image", "mimeType": "image/png", "data": "AQ=="}
    audio = {"type": "audio", "mimeType": "audio/wav", "data": "Ag=="}
    text_file = {"type": "resource", "resource": {"uri": "file:///note", "text": "内容"}}
    pdf = {"type": "resource", "resource": {"uri": "file:///report", "mimeType": "application/pdf", "blob": "Aw=="}}

    def test_submit_preserves_block_order_but_does_not_echo_the_data(self):
        self.open()
        resources = (self.audio, self.text_file, self.pdf)
        self.chat.submit("question", outgoing="quoted", images=(self.image,), resources=resources)
        self.assertEqual(self.sent[-1]["params"], {"sessionId": "chat", "prompt": [
            {"type": "text", "text": "quoted"}, self.image, *resources]})
        self.assertEqual([b.text for b in self.chat.transcript.blocks if isinstance(b, UserBlock)], ["question"])

    def test_capabilities_and_shapes_are_checked_for_every_block_before_admission(self):
        for caps, images, resources in (
            ({"image": True}, (self.image,), (self.audio,)), ({"audio": 1}, (), (self.audio,)),
            ({"audio": True}, (), (self.audio, self.pdf)), ({"embeddedContext": {}}, (), (self.text_file,)),
            (None, (self.audio,), ()), (None, (), ({"type": "text", "text": "sneaky"},)),
            (None, (), ({"type": "resource", "resource": {"uri": "file:///only"}},)),
        ):
            with self.subTest(caps=caps, images=images, resources=resources):
                self.fresh()
                self.open(prompts=caps)
                with self.assertRaises(AgentError):
                    self.chat.submit("question", images=images, resources=resources)
                self.assertEqual(len(self.sent), 2)
                self.assertFalse(self.chat.pending or self.chat.transcript.blocks)
                self.assertIn("0 turns", self.chat.stats.report())

    def test_wire_limit_counts_escaped_text_id_envelope_and_newline_before_admission(self):
        self.open()
        request = {"jsonrpc": "2.0", "id": 3, "method": PROMPT, "params": {"sessionId": "chat", "prompt": [
            {"type": "text", "text": "⛰"}, self.image, self.text_file]}}
        wire = json.dumps(request, separators=(",", ":")).encode() + b"\n"
        with patch.object(antigravity, "MAX_FRAME", len(wire) - 1), self.assertRaisesRegex(AgentError, "too large"):
            self.chat.submit("x", outgoing="⛰", images=(self.image,), resources=(self.text_file,))
        self.assertEqual(self.chat.sequence, 2)
        self.assertFalse(self.chat.pending or self.chat.transcript.blocks)
        with patch.object(antigravity, "MAX_FRAME", len(wire)):
            self.chat.submit("x", outgoing="⛰", images=(self.image,), resources=(self.text_file,))
            self.assertEqual(self.sent[-1], antigravity.decode(wire))


class SessionInfoTests(NativeSession):
    def test_title_updates_are_local_to_the_bound_chat_bounded_and_single_line(self):
        self.start()
        self.update("session_info_update", title="unsolicited")
        self.reply(2, sessionId="chat", title="Opened chat")
        self.assertEqual(getattr(self.chat, "title", None), "Opened chat")
        self.update("session_info_update", title="foreign", sid="other")
        self.update("session_info_update", updatedAt="timestamp only")
        self.assertEqual(self.chat.title, "Opened chat")
        self.update("session_info_update", title="Notes\x1b[2J\r\n\u202e" + "a" * 500)
        self.assertTrue(self.chat.title.startswith("Notes") and self.chat.title.isprintable())
        self.assertLessEqual(len(self.chat.title), 160)
        self.assertNotIn("[2J", self.chat.title)
        self.update("session_info_update", title=None)
        self.assertEqual(self.chat.title, "")
        self.assertFalse(self.chat.transcript.blocks)

    def test_fork_points_wait_for_success_and_keep_the_exact_chunk_identity(self):
        self.open()
        self.chat.submit("solve it")
        self.text("question", "user", messageId="user:1")
        self.text("part ", messageId="a.1")
        self.text("two\x1b[31m\n\u202e" + "x" * 400, messageId="a.1")
        self.text("part three", messageId="b_2")
        self.text("no id")
        self.text("bad id", messageId="../bad")
        self.text("foreign", sid="other", messageId="alien")
        self.update("agent_thought_chunk", messageId="thought", content={"type": "text", "text": "private"})
        self.assertEqual(getattr(self.chat, "fork_points", None), [])
        self.reply(3, stopReason="end_turn")
        labels = {point: label for label, point in self.chat.fork_points}
        self.assertEqual(set(labels), {"user:1", "a.1", "b_2"})
        self.assertEqual(len(self.chat.fork_points), 3)
        self.assertIn("part two", labels["a.1"])
        self.assertTrue(all(label.isprintable() and len(label) <= 160 for label in labels.values()))
        self.assertNotIn("[31m", labels["a.1"])
        self.assertIn("question", labels["user:1"])

    def test_failed_interrupted_and_unanswered_streams_never_offer_partial_fork_points(self):
        self.open()
        for number, outcome in enumerate(("error", "stopped", "approval", "success"), 3):
            self.chat.submit("next")
            self.text("answer", messageId=outcome)
            if outcome == "error":
                self.refuse(number)
                continue
            if outcome == "approval":
                self.permission()
            if outcome == "stopped":
                self.chat.cancel()
            self.reply(number, stopReason="end_turn")
        self.assertEqual([key for _, key in getattr(self.chat, "fork_points", [])], ["success"])

    def test_load_seals_a_bounded_menu_of_replayed_points_only_after_confirmation(self):
        self.fresh("chat")
        self.start(version="1.5.28")
        self.text("old", "user", messageId="first")
        for n in range(300):
            self.text("reply", messageId=f"msg-{n}")
        self.assertEqual(getattr(self.chat, "fork_points", None), [])
        self.reply(2)
        ids = [key for _, key in self.chat.fork_points]
        self.assertLessEqual(len(ids), 256)
        self.assertIn("msg-299", ids)
        self.assertNotIn("first", ids)
        self.assertIn("0 turns", self.chat.stats.report())


class ToolEventTests(NativeSession):
    def setUp(self):
        super().setUp()
        self.open()
        self.chat.submit("look")

    def tools(self):
        return [row for block in self.chat.transcript.blocks if isinstance(block, ToolGroup) for row in block.tools]

    def details(self):
        return "\n".join("".join(span.text for span in row) for block in self.chat.transcript.blocks
                         if isinstance(block, ToolGroup) for row in block_rows(block, 118, DEFAULT_THEME, expanded=True))

    @staticmethod
    def content(text):
        return {"type": "content", "content": {"type": "text", "text": text}}

    def test_interleaved_updates_use_the_right_tool_detail_not_dialogue(self):
        self.update("tool_call", toolCallId="read", name="read_file", title="Inspect source",
                    locations=[{"path": "src/main.py", "line": 19}], rawInput={"token": "RAW IN"})
        self.update("tool_call", toolCallId="test", name="run_command", title="Run tests")
        self.update("tool_call_update", toolCallId="read", content=[self.content("partial")])
        self.update("tool_call_update", toolCallId="test", status="failed", locations=[{"path": "test.py"}],
                    content=[self.content("Test failure\x1b[2J on line 8")], rawOutput={"stderr": "PRIVATE"})
        self.update("tool_call_update", toolCallId="read", status="completed", content=[
            self.content("first line\nsecond line"), self.content("third line"),
            {"type": "content", "content": {"type": "image", "data": "BINARY"}}])
        self.text("only answer")
        self.reply(3, stopReason="end_turn")
        read, run = self.tools()
        self.assertEqual((read.status, run.status), (TOOL_OK, TOOL_ERROR))
        self.assertEqual(read.output, ("first line", "second line", "third line"))
        self.assertIn("Test failure on line 8", run.output)
        details = self.details()
        for expected in ("src/main.py:19", "test.py", "Test failure", "second line"):
            self.assertIn(expected, details)
        for hidden in ("partial", "RAW IN", "PRIVATE", "BINARY", "[2J"):
            self.assertNotIn(hidden, details)
        self.assertEqual(self.chat.copy_reply.text, "only answer")
        dialogue = from_transcript(self.chat.transcript, "Antigravity")
        self.assertNotIn("Test failure", dialogue)
        self.assertNotIn("first line", dialogue)

    def test_diff_and_locations_survive_a_status_only_completion(self):
        self.update("tool_call", toolCallId="edit", kind="edit", title="Patch")
        self.update("tool_call_update", toolCallId="edit", locations=[{"path": "main.py", "line": 3}], content=[
            self.content("Updated two files"),
            {"type": "diff", "path": "main.py", "oldText": "header\nold\n", "newText": "header\nnew\n"},
            {"type": "diff", "path": "next.py", "oldText": None, "newText": "created\n"}])
        self.update("tool_call_update", toolCallId="edit", status="completed")
        row, = self.tools()
        diff = row.inline_diff.decode()
        for visible in ("main.py", "@@", "-old", "+new", "next.py", "+created"):
            self.assertIn(visible, diff)
        details = self.details()
        for visible in ("main.py:3", "Updated two files", "old", "new", "created"):
            self.assertIn(visible, details)

    def test_failed_diff_without_locations_shows_the_error_in_expanded_details(self):
        self.update("tool_call_update", toolCallId="edit", kind="edit", status="failed", content=[
            self.content("Patch conflict"),
            {"type": "diff", "path": "main.py", "oldText": "before", "newText": "after"}])
        row, = self.tools()
        self.assertEqual(row.status, TOOL_ERROR)
        details = self.details()
        self.assertIn("before", details)
        self.assertIn("after", details)
        self.assertIn("Patch conflict", details)

    def test_tool_previews_are_bounded_escaped_and_do_not_dump_auth_material(self):
        self.update("tool_call_update", toolCallId="output", name="run\x1b[2J\x00", status="completed",
                    title="line\r\u202e" + "X" * 6000, locations=[{"path": "file\x1b[2J.py", "line": True}],
                    content=[self.content("result\x1b]0;hidden\x07\x00\u202e" + "y" * 100000 + "END")])
        self.update("tool_call_update", toolCallId="error", kind="execute", title="Authorization: Bearer PRIVATE",
                    status="failed", rawOutput={"output": "RAW"}, content=[self.content("access_token=OPAQUE")])
        self.update("tool_call_update", toolCallId="diff", kind="edit", status="completed", content=[
            {"type": "diff", "path": "a\n.py", "oldText": "before", "newText": "after\x00\u202e"},
            {"type": "diff", "path": "big.txt", "newText": "z\n" * 20000 + "END"}, None, {"type": "diff"}])
        first, second, third = self.tools()
        self.assertIn("result", "".join(first.output))
        self.assertLessEqual(len("\n".join(first.output)), 8192)
        self.assertLess(len(first.args_summary), 1024)
        self.assertEqual(second.status, TOOL_ERROR)
        self.assertIn("after", third.inline_diff.decode())
        self.assertLessEqual(len(third.inline_diff.decode()), 16384)
        stored = " ".join(" ".join([t.args_summary, t.name, t.summary, *t.output, t.inline_diff.decode()])
                          for t in self.tools())
        for hidden in ("END", "[2J", "hidden", "\x1b", "\x07", "\x00", "\u202e", "\r", "PRIVATE", "RAW", "OPAQUE", ":True"):
            self.assertNotIn(hidden, stored)
