"""Gateway events racing a local command's completion or a single-prompt response."""
from __future__ import annotations

import asyncio
from itertools import product
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
from test_bridge import FakeClient, GatewayClientError, GatewayRPCError, MAIN_RUNTIME, MAIN_STORED  # noqa: E402


class TurnRaces(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.now = 0.0
        self.bridge = ob.Bridge(token="test", hermes_home=home, omher_home=home, clock=lambda: self.now)

    def connect(self, thread=False):
        self.now = 0.0
        conn = ob.Conn({"name": "kami", "path": self.bridge.omher_home})
        conn.main_id, conn.main_stored = MAIN_RUNTIME, MAIN_STORED
        conn.client = FakeClient("kami")
        chat = None
        if thread:
            chat = ob.FolderChat("thread", str(self.bridge.omher_home), "rt-thread", "thread", kind="thread")
            conn.folders[chat.id] = chat
        self.bridge._conn = mock.AsyncMock(return_value=conn)
        self.bridge.emit = mock.AsyncMock()
        return conn, chat

    def events(self, name):
        return [c.kwargs for c in self.bridge.emit.await_args_list if c.args == (name, "kami")]

    async def test_command_probe_disconnect_and_connected_controls(self):
        drops = ("start", "before", "during")
        for thread, mode in product((False, True), ("empty", "rejected", *drops)):
            with self.subTest(thread=thread, mode=mode):
                conn, chat = self.connect(thread)
                client = conn.client
                self.bridge.conns[conn.name] = conn
                self.bridge._recovering.add(conn.name)
                pump = conn.pump = asyncio.create_task(self.bridge._pump(conn))
                tag = {"session": chat.id} if chat else {}
                sid = chat.runtime_id if chat else MAIN_RUNTIME

                async def rpc(method, **params):
                    if mode == "during":
                        client.events.put_nowait(GatewayClientError("lost"))
                        await asyncio.Future()  # only _drop waking the read can finish the probe
                    if mode == "rejected":
                        raise GatewayRPCError()
                    return {"processes": []}

                async def emit(event, bot, **fields):
                    if (event, mode) in (("turn.start", "start"), ("message", "before")):
                        client.events.put_nowait(GatewayClientError("lost"))
                        await pump

                client.rpc = mock.AsyncMock(side_effect=rpc)
                self.bridge.emit.side_effect = emit
                try:
                    async with asyncio.timeout(2):
                        await self.bridge.op_chat_send({"bot": "kami", "text": "/undo not-a-number", **tag})
                        if mode in drops:
                            await pump
                    self.assertEqual(self.events("turn.start"), [tag])
                    notes = [] if mode == "start" else ["Usage: /undo [N]"]
                    self.assertEqual([e["text"] for e in self.events("message")], notes)
                    if mode in ("start", "before"):
                        client.rpc.assert_not_awaited()
                    else:
                        client.rpc.assert_awaited_once_with("process.list", session_id=sid)
                    if mode in drops:
                        self.assertEqual(self.events("turn.end"), [{**tag, "outcome": "error", "error": "lost"}])
                        statuses = [] if chat or mode == "start" else [{"status": "online", "running": True}]
                        self.assertEqual(self.events("bot.status"), [*statuses, {"status": "offline", "running": False}])
                    else:
                        self.assertEqual(self.events("turn.end"), [{**tag, "outcome": "done"}])
                        self.assertTrue(conn.connected)
                finally:
                    await self.bridge._drop(conn, emit=False)

    async def test_single_prompt_settlement_during_or_after_a_reply(self):
        cases = product((False, True), ("approval", "clarify"), (False, True), (False, True), (10, 61))
        for thread, kind, during, failed, settled_at in cases:
            with self.subTest(thread=thread, kind=kind, during=during, failed=failed, settled_at=settled_at):
                await self.check_reply(thread, kind, during, failed, settled_at)

    async def check_reply(self, thread, kind, during, failed, settled_at):
        bridge = self.bridge
        conn, chat = self.connect(thread)
        client = conn.client
        tag = {"session": chat.id} if chat else {}
        sid = chat.runtime_id if chat else MAIN_RUNTIME
        t = chat or conn
        t.in_turn = True
        await bridge._main_event(conn, kind + ".request", {"execution_generation": 5, "admission_id": "turn"},
                                 {"prompt_id": "p", "timeout_s": 60, "command": "printf ok", "question": "Which?"}, chat)
        self.assertEqual(len(self.events(kind + ".request")), 1)
        fields = {"choice": "deny"} if kind == "approval" else {"answer": "blue"}
        respond = bridge.op_approval_respond if kind == "approval" else bridge.op_clarify_respond

        async def settle(generation):
            await bridge._main_event(conn, kind + ".settled", {},
                                     {"prompt_id": "p", "execution_generation": generation}, chat)

        async def rpc(method, **params):
            await settle(4)  # a stale generation never withdraws the current question
            if during:
                await settle(5)
                await settle(5)
                self.now = 90  # the deadline may pass while we wait for the RPC
            self.assertEqual(self.events("prompt.expired"), [])
            if failed:
                raise GatewayRPCError()
            return {"status": "resolved", "prompt_id": "p"}

        self.now = settled_at
        client.rpc = mock.AsyncMock(side_effect=rpc)
        request = {"bot": "kami", "request_id": "p", **tag, **fields}
        if failed:
            with self.assertRaises(GatewayRPCError):
                await respond(request)
            if not during:
                self.assertEqual(self.events("prompt.expired"), [])
                self.assertEqual(t.asked.get("p"), (0, 60))
                self.assertEqual(t.prompts.get("p"), 5)
        else:
            await respond(request)
        client.rpc.assert_awaited_once_with(kind + ".respond", session_id=sid, prompt_id="p",
                                            execution_generation=5, **fields)
        await settle(5)
        await settle(5)
        reason = "timeout" if settled_at >= 60 else "resolved"
        expired = {**tag, "request_id": "p", "reason": reason}
        self.assertEqual(self.events("prompt.expired"), [expired] if failed else [])
        self.assertFalse(t.asked or t.prompts or t.approval_targets or t.replying)

    async def test_late_reply_does_not_retire_a_new_generation_or_block_another_chat(self):
        conn, chat = self.connect(thread=True)
        bridge = self.bridge
        request = {"bot": "kami", "request_id": "p", "choice": "deny"}
        ask = {"prompt_id": "p", "timeout_s": 60}
        for target in (None, chat):
            await bridge._main_event(conn, "approval.request", {"execution_generation": 5}, ask, target)

        async def rpc(method, **params):
            if params["session_id"] == chat.runtime_id:
                return {"status": "resolved", "prompt_id": "p"}
            with self.assertRaises(ob.BridgeError) as duplicate:
                await bridge.op_approval_respond(request)
            self.assertEqual(duplicate.exception.code, "busy")
            await bridge.op_approval_respond({**request, "session": chat.id})
            await bridge._main_event(conn, "approval.settled", {"execution_generation": 5}, ask)
            self.now = 70
            await bridge._main_event(conn, "approval.request", {"execution_generation": 6}, ask)
            raise GatewayRPCError()

        conn.client.rpc = mock.AsyncMock(side_effect=rpc)
        with self.assertRaises(GatewayRPCError):
            await bridge.op_approval_respond(request)
        self.assertEqual(conn.client.rpc.await_count, 2)
        self.assertFalse(chat.prompts)
        await bridge._main_event(conn, "approval.settled", {"execution_generation": 5}, ask)
        self.assertEqual(self.events("prompt.expired"), [])
        self.assertEqual(conn.prompts, {"p": 6})
        await bridge._main_event(conn, "approval.settled", {"execution_generation": 6}, ask)
        self.assertEqual(self.events("prompt.expired"), [{"request_id": "p", "reason": "resolved"}])

    async def test_batch_uses_locks_and_its_own_cancellation_after_a_failed_lock(self):
        conn, _ = self.connect()
        client = conn.client
        client.answers["clarify.lock"] = GatewayRPCError()
        await self.bridge._on_frame(conn, {"method": "clarify", "id": "batch", "params": {
            "session_id": MAIN_RUNTIME, "questions": [{"qid": "one", "question": "Which?"}]}})
        with self.assertRaises(GatewayRPCError):
            await self.bridge.op_clarify_respond({"bot": "kami", "request_id": "batch", "answer": "blue"})
        await self.bridge._main_event(conn, "clarify.settled", {}, {"prompt_id": "batch"})
        self.assertFalse(self.events("prompt.expired"))
        self.assertEqual(client.calls, [("clarify.lock", {"request_id": "batch", "question_id": "one", "answer": "blue"})])
        await self.bridge._main_event(conn, "request.cancel", {}, {"id": "batch", "reason": "timeout"})
        self.assertEqual(self.events("prompt.expired"), [{"request_id": "batch", "reason": "timeout", "got": {}}])
