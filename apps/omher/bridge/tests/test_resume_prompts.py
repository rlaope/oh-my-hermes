"""Only prompts still live after a chat's resume reply may reach the person."""
from __future__ import annotations

from pathlib import Path
import sys
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

from test_bridge import BridgeCase, Env, MAIN_RUNTIME, MAIN_STORED  # noqa: E402
from test_threads import ThreadEnv, ok  # noqa: E402


def snapshot(*prompts):
    return {"session_id": MAIN_RUNTIME, "stored_session_id": MAIN_STORED, "running": True,
            "execution_generation": 5, "messages": [], "prompts": list(prompts),
            "pending": [{"status": "started", "admission_id": "a", "text": "Check"}]}


def approval(pid, generation=5):
    return {"kind": "approval", "prompt_id": pid, "execution_generation": generation, "command": "printf ok"}


def requests(emit):
    return [call.kwargs["request_id"] for call in emit.await_args_list
            if call.args[2] in ("approval.request", "clarify.request")]


class ResumePrompts(BridgeCase):
    async def test_open_keeps_work_only_if_the_same_turn_is_still_live_after_history_reads(self):
        snap = snapshot()
        snap["messages"] = [
            {"role": "user", "content": "Check", "message_id": "a"},
            {"role": "assistant", "tool_calls": [
                {"id": "f", "function": {"name": "read_file", "arguments": {"path": "one"}}}]},
            {"role": "tool", "tool_call_id": "f"},
            {"role": "assistant", "tool_calls": [
                {"id": "t", "function": {"name": "terminal", "arguments": {"command": "# Checking\\nprintf ok"}}}]},
        ]
        for aid, generation, current in (("a", 5, True), ("a", 6, False), ("b", 5, False)):
            with self.subTest(aid=aid, generation=generation):
                async with Env(answers={"session.resume": snap}) as env:
                    bridge = env.bridge

                    async def start(conn, sent):
                        await bridge._main_event(conn, "message.start", {
                            "admission_id": aid, "execution_generation": generation}, {})

                    with mock.patch.object(bridge, "_own_acks", start):
                        reply = await bridge.op_chat_open({"bot": "kami"})
                    self.assertEqual("active_work" in reply.result, current)
                    self.assertEqual("active_label" in reply.result, current)

    async def test_settled_during_history_read_leaves_the_other_prompt_answerable(self):
        snap = snapshot(approval("expired"), approval("live"))
        async with Env(answers={"session.resume": snap}) as env:
            bridge = env.bridge

            async def settle(conn, sent):
                await bridge._main_event(conn, "approval.settled", {}, {"prompt_id": "expired"})

            with mock.patch.object(bridge, "_own_acks", settle), mock.patch.object(bridge, "_chat_emit") as emit:
                reply = await bridge.op_chat_open({"bot": "kami"})
                await reply.after()
                self.assertEqual(requests(emit), ["live"])
            conn = bridge.conns["kami"]
            self.assertEqual(conn.prompts, {"live": 5})
            self.assertEqual(set(conn.approval_targets), {"live"})
            await bridge.op_approval_respond({"bot": "kami", "request_id": "live", "choice": "once"})
            self.assertEqual(env.clients["kami"].find("approval.respond"), [
                {"session_id": MAIN_RUNTIME, "prompt_id": "live", "execution_generation": 5, "choice": "once"}])

    async def test_cancelled_asks_and_a_locally_resolved_approval_stay_closed(self):
        snap = snapshot(approval("answered"), {"kind": "clarify", "prompt_id": "question", "question": "Which?"})
        snap["open_requests"] = [{"id": "interview", "method": "clarify", "params": {
            "session_id": MAIN_RUNTIME, "questions": [{"qid": "q", "question": "Which?"}]}}]
        async with Env(answers={"session.resume": snap, "approval.respond": {
                "status": "resolved", "prompt_id": "answered"}}) as env:
            bridge = env.bridge
            with mock.patch.object(bridge, "_chat_emit") as emit:
                reply = await bridge.op_chat_open({"bot": "kami"})
                conn = bridge.conns["kami"]
                await bridge._main_event(conn, "clarify.settled", {}, {"prompt_id": "question"})
                await bridge._main_event(conn, "request.cancel", {}, {"id": "interview", "reason": "timeout"})
                await bridge.op_approval_respond({"bot": "kami", "request_id": "answered", "choice": "once"})
                await reply.after()
                self.assertEqual(requests(emit), [])
                self.assertFalse(conn.prompts or conn.asked or conn.batches or conn.approval_targets)

    async def test_newer_live_request_wins_and_an_old_settlement_cannot_cancel_it(self):
        snap = snapshot(approval("p"), approval("q"))
        async with Env(answers={"session.resume": snap}) as env:
            bridge = env.bridge
            with mock.patch.object(bridge, "_chat_emit") as emit:
                reply = await bridge.op_chat_open({"bot": "kami"})
                conn = bridge.conns["kami"]
                await bridge._main_event(conn, "approval.request", {"admission_id": "a"}, approval("p"))
                await bridge._main_event(conn, "approval.settled", {"execution_generation": 4},
                                         {"prompt_id": "q", "execution_generation": 4})
                await reply.after()
                self.assertEqual(requests(emit), ["p", "q"])
                self.assertEqual(conn.prompts, {"p": 5, "q": 5})
                self.assertEqual(conn.generation, 5)

    async def test_a_missing_snapshot_generation_and_an_unconfirmed_reply_do_not_hide_a_live_ask(self):
        async with Env() as env:
            bridge = env.bridge
            await bridge.op_chat_open({"bot": "kami"})  # caches an earlier generation
            snap = snapshot(approval("p"))
            del snap["execution_generation"]
            env.clients["kami"].answers["session.resume"] = snap
            with mock.patch.object(bridge, "_chat_emit") as emit:
                reply = await bridge.op_chat_open({"bot": "kami"})
                await bridge.op_approval_respond({"bot": "kami", "request_id": "p", "choice": "once"})
                await reply.after()
                self.assertEqual(requests(emit), ["p"])
                self.assertEqual(bridge.conns["kami"].prompts, {"p": 5})

    async def test_turn_completion_retires_the_ask_before_awaiting_the_final_message(self):
        async with Env(answers={"session.resume": snapshot(approval("p"))}) as env:
            bridge = env.bridge
            with mock.patch.object(bridge, "_chat_emit") as emit:
                reply = await bridge.op_chat_open({"bot": "kami"})
                # Replay at the first await in completion, before any final message can be emitted.
                leftover = bridge._leftover_steer

                async def replay_then_continue(*args):
                    await reply.after()
                    await leftover(*args)

                with mock.patch.object(bridge, "_leftover_steer", side_effect=replay_then_continue) as fence:
                    await bridge._main_event(bridge.conns["kami"], "message.complete", {}, {"text": "Done"})
                    fence.assert_awaited_once()
                self.assertEqual(requests(emit), [])

    async def test_thread_end_or_new_generation_between_reply_and_replay_retires_only_that_snapshot(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            tid = ok(await s.req("thread.create", bot="kami"))["thread"]
            c = env.clients["kami"]
            c.running.add("rt-" + tid)
            c.pending_prompts[tid] = [approval("pending")]
            bridge = env.bridge
            conn = bridge.conns["kami"]
            chat = conn.folders[tid]
            with mock.patch.object(bridge, "_chat_emit") as emit:
                for event in ("end", "next", "settled"):
                    with self.subTest(event=event):
                        reply = await bridge.op_thread_open({"bot": "kami", "thread": tid})
                        if event == "end":
                            await bridge._end_turn(conn, "complete", chat=chat)
                        elif event == "next":
                            await bridge._main_event(conn, "message.start", {"execution_generation": 6}, {}, chat)
                        else:
                            await bridge._main_event(conn, "approval.settled", {}, {"prompt_id": "pending"}, chat)
                        await reply.after()
                        self.assertEqual(requests(emit), [])
                        self.assertFalse(chat.prompts or chat.approval_targets or chat.asked)
                reply = await bridge.op_thread_open({"bot": "kami", "thread": tid})
                await reply.after()
                self.assertEqual(requests(emit), ["pending"])
                self.assertEqual(chat.prompts, {"pending": 5})
