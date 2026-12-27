"""Hermes emits ``session.replay_gap`` when a session's event buffer overflows and retires that subscription.
The bridge must re-attach with ``session.resume`` (never leaving a running turn stuck or later messages silent),
reconcile missed answers / lost turns / open asks, keep ``gap_cut`` across running reloads, and emit ``chat.resync``.
No Hermes, no network beyond loopback."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

from test_bridge import BridgeCase, Env, GatewayRPCError, MAIN_RUNTIME, MAIN_STORED  # noqa: E402
from test_threads import ThreadEnv, ok  # noqa: E402


def _approval(pid: str, generation: int = 5) -> dict:
    return {"kind": "approval", "prompt_id": pid, "execution_generation": generation, "command": "echo hi"}


class ReplayGapTests(BridgeCase):
    async def test_main_chat_finished_during_gap_emits_answer_ends_turn_and_resumes_live(self):
        async with Env() as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            c.push("message.start", {"execution_generation": 4})
            await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            s.events.clear()

            c.answers["session.resume"] = {
                "session_id": MAIN_RUNTIME,
                "stored_session_id": MAIN_STORED,
                "running": False,
                "execution_generation": 4,
                "revision": 8,
                "messages": [
                    {"role": "user", "text": "hi", "timestamp": 100.5, "row_id": 1},
                    {"role": "assistant", "text": "hello", "timestamp": 102.0, "row_id": 3},
                    {"role": "user", "text": "work", "timestamp": 110.0, "row_id": 4},
                    {"role": "assistant", "text": "finished while overflowed", "timestamp": 112.0, "row_id": 5},
                ],
                "prompts": [],
                "info": dict(c.model_info),
            }
            c.push("session.replay_gap", {"replay_epoch": 2, "latest_seq": 99})
            await s.until(lambda ev: any(e["event"] == "chat.resync" for e in ev))

            self.assertEqual(
                [(e["event"], e.get("id"), e.get("text"), e.get("outcome"), e.get("running"))
                 for e in s.events if e["event"] in ("message", "turn.end", "bot.status", "chat.resync")],
                [
                    ("message", "5", "finished while overflowed", None, None),
                    ("turn.end", None, None, "done", None),
                    ("bot.status", None, None, None, False),
                    ("chat.resync", None, None, None, None),
                ],
            )
            self.assertFalse(env.bridge.conns["kami"].in_turn)
            self.assertEqual(c.find("session.resume")[-1], {"session_id": MAIN_STORED})

            # Subsequent messages/turns stream normally on the renewed subscription.
            s.events.clear()
            c.push("message.start", {"execution_generation": 5})
            c.push("message.delta", {"text": "next"})
            c.push("message.complete", {"text": "next done", "persisted_turn": {"final_assistant_row_id": 7}})
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            self.assertTrue(any(e["event"] == "delta" and e.get("text") == "next" for e in s.events))
            self.assertTrue(any(e["event"] == "message" and e.get("text") == "next done" for e in s.events))

    async def test_main_chat_running_during_gap_reconciles_asks_and_keeps_gap_cut_across_reload(self):
        async with Env() as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            c.push("message.start", {"execution_generation": 5})
            c.push("approval.request", _approval("stale", generation=5))
            await s.until(lambda ev: any(e["event"] == "approval.request" and e.get("request_id") == "stale" for e in ev))
            s.events.clear()

            c.answers["session.resume"] = {
                "session_id": MAIN_RUNTIME,
                "stored_session_id": MAIN_STORED,
                "running": True,
                "execution_generation": 5,
                "revision": 9,
                "messages": [{"role": "user", "text": "go", "timestamp": 110.0, "row_id": 4}],
                "pending": [{"status": "started", "admission_id": "a1", "text": "go"}],
                "prompts": [_approval("live", generation=5)],
                "info": dict(c.model_info),
            }
            c.push("session.replay_gap", {"replay_epoch": 2, "latest_seq": 100})
            await s.until(lambda ev: any(e["event"] == "chat.resync" for e in ev))

            conn = env.bridge.conns["kami"]
            self.assertTrue(conn.in_turn)
            self.assertTrue(conn.gap_cut)
            self.assertTrue(any(e["event"] == "prompt.expired" and e.get("request_id") == "stale" for e in s.events))
            self.assertTrue(any(e["event"] == "approval.request" and e.get("request_id") == "live" for e in s.events))
            self.assertNotIn("stale", conn.prompts)
            self.assertIn("live", conn.prompts)

            # A chat.resync-triggered reload while running must keep gap_cut until message.complete arrives.
            opened = ok(await s.req("chat.open", bot="kami"))
            self.assertTrue(opened["running"])
            self.assertTrue(conn.gap_cut)

            s.events.clear()
            c.push("message.complete", {"persisted_turn": {"final_assistant_row_id": 6}})
            await s.until(lambda ev: any(e["event"] == "chat.resync" for e in ev))
            self.assertTrue(any(e["event"] == "turn.end" and e.get("outcome") == "done" for e in s.events))
            self.assertFalse(conn.in_turn)
            self.assertFalse(conn.gap_cut)

    async def test_main_chat_ended_without_answer_emits_lost_and_does_not_repeat_old_answer(self):
        async with Env() as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            c.push("message.start", {"execution_generation": 4})
            await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            s.events.clear()

            c.answers["session.resume"] = {
                "session_id": MAIN_RUNTIME,
                "stored_session_id": MAIN_STORED,
                "running": False,
                "execution_generation": 4,
                "revision": 8,
                "messages": [
                    {"role": "user", "text": "hi", "timestamp": 100.5, "row_id": 1},
                    {"role": "assistant", "text": "hello", "timestamp": 102.0, "row_id": 3},
                ],
                "pending": [{"status": "unknown", "admission_id": "a-lost", "text": "run job", "execution_generation": 4}],
                "prompts": [],
                "info": dict(c.model_info),
            }
            c.push("session.replay_gap", {"replay_epoch": 2, "latest_seq": 101})
            await s.until(lambda ev: any(e["event"] == "chat.resync" for e in ev))

            self.assertFalse(any(e["event"] == "message" for e in s.events))
            lost_events = [e for e in s.events if e["event"] == "chat.lost"]
            self.assertEqual(len(lost_events), 1)
            self.assertEqual(lost_events[0]["lost"], [{"id": "a-lost", "text": "run job"}])
            self.assertTrue(any(e["event"] == "turn.end" and e.get("outcome") == "interrupted" for e in s.events))
            self.assertFalse(env.bridge.conns["kami"].in_turn)

    async def test_empty_chat_idle_recovery_emits_first_answer_completed_during_gap(self):
        empty_snap = {
            "session_id": MAIN_RUNTIME,
            "stored_session_id": MAIN_STORED,
            "running": False,
            "execution_generation": 0,
            "revision": 1,
            "messages": [],
            "prompts": [],
            "info": {"model": "claude-opus-5-5", "provider": "claude-proxy", "reasoning_effort": "high"},
        }
        async with Env(answers={"session.resume": empty_snap}) as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            self.assertEqual(env.bridge.conns["kami"].last_answer_id, "")
            s.events.clear()

            c.answers["session.resume"] = {
                "session_id": MAIN_RUNTIME,
                "stored_session_id": MAIN_STORED,
                "running": False,
                "execution_generation": 1,
                "revision": 2,
                "messages": [
                    {"role": "user", "text": "hi", "timestamp": 100.0, "row_id": 1},
                    {"role": "assistant", "text": "first answer", "timestamp": 101.0, "row_id": 2},
                ],
                "prompts": [],
                "info": dict(c.model_info),
            }
            c.push("session.replay_gap", {"replay_epoch": 2, "latest_seq": 50})
            await s.until(lambda ev: any(e["event"] == "chat.resync" for e in ev))

            self.assertTrue(any(e["event"] == "message" and e.get("id") == "2" and e.get("text") == "first answer"
                                for e in s.events))
            self.assertEqual(env.bridge.conns["kami"].last_answer_id, "2")

    async def test_folder_and_thread_replay_gap_reattach_and_stream_on_new_runtime_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = str(Path(tmp) / "web-app")
            Path(folder).mkdir()
            async with Env() as env:
                s = await self.open(env)
                opened = ok(await s.req("folder.open", bot="kami", cwd=folder))
                c = env.clients["kami"]
                fid = opened["session"]
                c.push("message.start", {"execution_generation": 1}, sid="rt-folder-0")
                await s.until(lambda ev: any(e["event"] == "turn.start" and e.get("session") == fid for e in ev))
                s.events.clear()

                c.answers["session.resume"] = {
                    "session_id": "rt-folder-new",
                    "stored_session_id": "stored-folder-0",
                    "subscription_id": "sub-folder-new",
                    "running": False,
                    "execution_generation": 1,
                    "revision": 2,
                    "messages": [
                        {"role": "user", "text": "check", "timestamp": 100.0, "row_id": 1},
                        {"role": "assistant", "text": "folder recovered", "timestamp": 101.0, "row_id": 2},
                    ],
                    "prompts": [],
                    "info": {**c.model_info, "cwd": folder},
                }
                c.push("session.replay_gap", {"replay_epoch": 2, "latest_seq": 20}, sid="rt-folder-0")
                await s.until(lambda ev: any(e["event"] == "chat.resync" and e.get("session") == fid for e in ev))

                chat = env.bridge.conns["kami"].folders[fid]
                self.assertEqual(chat.runtime_id, "rt-folder-new")
                self.assertEqual(chat.subscription_id, "sub-folder-new")
                self.assertEqual(c.find("session.resume")[-1], {"session_id": "stored-folder-0"})
                self.assertTrue(any(e["event"] == "message" and e.get("session") == fid
                                    and e.get("text") == "folder recovered" for e in s.events))
                self.assertTrue(any(e["event"] == "turn.end" and e.get("session") == fid
                                    and e.get("outcome") == "done" for e in s.events))

                s.events.clear()
                c.push("message.start", {"execution_generation": 2}, sid="rt-folder-new")
                c.push("message.complete", {"text": "folder live again", "persisted_turn": {"final_assistant_row_id": 4}}, sid="rt-folder-new")
                await s.until(lambda ev: any(e["event"] == "turn.end" and e.get("session") == fid for e in ev))
                self.assertTrue(any(e["event"] == "message" and e.get("session") == fid
                                    and e.get("text") == "folder live again" for e in s.events))

        async with ThreadEnv() as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            tid = ok(await s.req("thread.create", bot="kami"))["thread"]
            c.push("message.start", {"execution_generation": 1}, sid="rt-" + tid)
            await s.until(lambda ev: any(e["event"] == "turn.start" and e.get("session") == tid for e in ev))
            s.events.clear()

            orig_rpc = c.rpc
            recovered = {
                "session_id": "rt-thread-new",
                "stored_session_id": tid,
                "subscription_id": "sub-thread-new",
                "running": False,
                "execution_generation": 1,
                "revision": 3,
                "messages": [
                    {"role": "user", "text": "thread q", "timestamp": 100.0, "row_id": 1},
                    {"role": "assistant", "text": "thread recovered", "timestamp": 101.0, "row_id": 2},
                ],
                "prompts": [],
                "info": dict(c.model_info),
            }

            async def resume_override(method, *, _timeout=None, **params):
                if method == "session.resume" and params.get("session_id") == tid:
                    c.calls.append((method, params))
                    return recovered
                return await orig_rpc(method, _timeout=_timeout, **params)

            c.rpc = resume_override
            c.push("session.replay_gap", {"replay_epoch": 2, "latest_seq": 30}, sid="rt-" + tid)
            await s.until(lambda ev: any(e["event"] == "chat.resync" and e.get("session") == tid for e in ev))

            chat = env.bridge.conns["kami"].folders[tid]
            self.assertEqual(chat.runtime_id, "rt-thread-new")
            self.assertEqual(chat.subscription_id, "sub-thread-new")
            self.assertEqual(c.find("session.resume")[-1], {"session_id": tid})
            self.assertTrue(any(e["event"] == "message" and e.get("session") == tid
                                and e.get("text") == "thread recovered" for e in s.events))
            self.assertTrue(any(e["event"] == "turn.end" and e.get("session") == tid
                                and e.get("outcome") == "done" for e in s.events))

            s.events.clear()
            c.push("message.start", {"execution_generation": 2}, sid="rt-thread-new")
            c.push("message.complete", {"text": "thread live again", "persisted_turn": {"final_assistant_row_id": 4}}, sid="rt-thread-new")
            await s.until(lambda ev: any(e["event"] == "turn.end" and e.get("session") == tid for e in ev))
            self.assertTrue(any(e["event"] == "message" and e.get("session") == tid
                                and e.get("text") == "thread live again" for e in s.events))

    async def test_reattach_failure_expires_asks_and_ends_running_turn(self):
        async with Env() as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            c.push("message.start", {"execution_generation": 5})
            c.push("approval.request", _approval("stale", generation=5))
            await s.until(lambda ev: any(e["event"] == "approval.request" and e.get("request_id") == "stale" for e in ev))
            s.events.clear()

            c.answers["session.resume"] = GatewayRPCError("boom")
            c.push("session.replay_gap", {"replay_epoch": 2, "latest_seq": 77})
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))

            conn = env.bridge.conns["kami"]
            self.assertFalse(conn.in_turn)
            self.assertFalse(conn.prompts)
            self.assertTrue(any(e["event"] == "prompt.expired" and e.get("request_id") == "stale" for e in s.events))
            self.assertTrue(any(e["event"] == "turn.end" and e.get("outcome") == "interrupted" for e in s.events))

    async def test_streamed_null_text_complete_updates_last_answer_id_before_idle_gap(self):
        async with Env() as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            c.push("message.start", {"execution_generation": 4, "admission_id": "a-stream"})
            c.push("message.delta", {"text": "streamed answer"})
            c.push("message.complete", {"text": None, "persisted_turn": {"final_assistant_row_id": 9}})
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            self.assertEqual(env.bridge.conns["kami"].last_answer_id, "9")

            s.events.clear()
            c.answers["session.resume"] = {
                "session_id": MAIN_RUNTIME,
                "stored_session_id": MAIN_STORED,
                "running": False,
                "execution_generation": 4,
                "revision": 9,
                "messages": [
                    {"role": "user", "text": "q", "timestamp": 110.0, "row_id": 8},
                    {"role": "assistant", "text": "streamed answer", "timestamp": 111.0, "row_id": 9},
                ],
                "prompts": [],
                "info": dict(c.model_info),
            }
            c.push("session.replay_gap", {"replay_epoch": 2, "latest_seq": 88})
            await s.until(lambda ev: any(e["event"] == "chat.resync" for e in ev))
            self.assertFalse(any(e["event"] == "message" for e in s.events))

    async def test_duplicate_message_start_keeps_gap_cut_and_non_null_complete_resyncs(self):
        async with Env() as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            c.push("message.start", {"execution_generation": 5, "admission_id": "a-dup"})
            await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            s.events.clear()

            c.answers["session.resume"] = {
                "session_id": MAIN_RUNTIME,
                "stored_session_id": MAIN_STORED,
                "running": True,
                "execution_generation": 5,
                "revision": 10,
                "messages": [{"role": "user", "text": "go", "timestamp": 110.0, "row_id": 4}],
                "pending": [{"status": "started", "admission_id": "a-dup", "text": "go"}],
                "prompts": [],
                "info": dict(c.model_info),
            }
            c.push("session.replay_gap", {"replay_epoch": 2, "latest_seq": 102})
            await s.until(lambda ev: any(e["event"] == "chat.resync" for e in ev))
            conn = env.bridge.conns["kami"]
            self.assertTrue(conn.gap_cut)

            # Re-sent message.start for the same active turn must not clear gap_cut.
            c.push("message.start", {"execution_generation": 5, "admission_id": "a-dup"})
            await s.until(lambda _ev: True)
            self.assertTrue(conn.gap_cut)

            # Even a non-null final text must trigger chat.resync so missed pre-gap steps are restored.
            s.events.clear()
            c.push("message.complete", {"text": "done after gap", "persisted_turn": {"final_assistant_row_id": 11}})
            await s.until(lambda ev: any(e["event"] == "chat.resync" for e in ev))
            self.assertFalse(conn.gap_cut)
            self.assertEqual(conn.last_answer_id, "11")

    async def test_replay_gap_turn_end_clears_steered_and_preserves_prior_answer_id_when_user_is_last(self):
        async with Env() as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            conn = env.bridge.conns["kami"]
            c.push("message.start", {"execution_generation": 4})
            await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            conn.steered = True
            s.events.clear()

            c.answers["session.resume"] = {
                "session_id": MAIN_RUNTIME,
                "stored_session_id": MAIN_STORED,
                "running": False,
                "execution_generation": 4,
                "revision": 8,
                "messages": [
                    {"role": "user", "text": "hi", "timestamp": 100.5, "row_id": 1},
                    {"role": "assistant", "text": "hello", "timestamp": 102.0, "row_id": 3},
                    {"role": "user", "text": "aborted prompt", "timestamp": 110.0, "row_id": 4},
                ],
                "prompts": [],
                "info": dict(c.model_info),
            }
            c.push("session.replay_gap", {"replay_epoch": 2, "latest_seq": 103})
            await s.until(lambda ev: any(e["event"] == "chat.resync" for e in ev))

            self.assertFalse(conn.steered)
            self.assertTrue(any(e["event"] == "steer.leftover" and e.get("unknown") is True for e in s.events))
            self.assertEqual(conn.last_answer_id, "3")
