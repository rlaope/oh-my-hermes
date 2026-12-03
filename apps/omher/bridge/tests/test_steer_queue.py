"""Steer queue: the bridge's `chat.steer` op (Hermes' `session.steer`, in the main chat or a folder chat / thread the
bridge created, never any other session; a refusal is passed back, never sent another way)."""
from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
from test_bridge import MAIN_RUNTIME, BridgeCase, Env, GatewayRPCError  # noqa: E402


def steer_answers(env: Env, *answers) -> None:
    """The kami client's `session.steer` answers, in order (a dict, or an exception to raise)."""
    c = env.clients["kami"]
    plain = c.rpc
    queue = list(answers)

    async def rpc(method, *, _timeout=None, **params):
        if method == "session.steer":
            c.calls.append((method, params))
            # the canonical gateway refuses a steer without the turn's generation (invalid_params, 4001)
            if type(params.get("execution_generation")) is not int:
                raise GatewayRPCError("invalid_params")
            a = queue.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
        return await plain(method, _timeout=_timeout, **params)

    c.rpc = rpc


class ChatSteer(BridgeCase):
    async def test_steer_goes_to_the_main_chat_and_passes_hermes_answer_back(self):
        async with Env() as env:
            s = await self.open(env)
            self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
            steer_answers(env, {"status": "queued", "text": "also check the logs"})
            r = await s.req("chat.steer", bot="kami", text="also check the logs")
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["result"], {"status": "queued"})
            c = env.clients["kami"]
            [call] = c.find("session.steer")
            self.assertEqual({k: call[k] for k in ("session_id", "text")}, {"session_id": MAIN_RUNTIME, "text": "also check the logs"})
            self.assertIsInstance(call["execution_generation"], int)
            self.assertEqual(c.find("prompt.submit"), [])
            self.assertEqual(c.find("session.interrupt"), [])

    async def test_rejected_is_passed_back_with_no_fallback_inside_the_bridge(self):
        async with Env() as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            steer_answers(env, {"status": "rejected", "text": "x"}, {"status": "weird"})
            r = await s.req("chat.steer", bot="kami", text="x")
            self.assertEqual(r["result"], {"status": "rejected"})
            # an answer Hermes never gives: it cannot be told apart from delivery, so the person decides
            r = await s.req("chat.steer", bot="kami", text="y")
            self.assertEqual(r["result"], {"status": "uncertain"})
            c = env.clients["kami"]
            self.assertEqual(len(c.find("session.steer")), 2)
            for m in ("prompt.submit", "session.interrupt", "session.redirect"):
                self.assertEqual(c.find(m), [], m)

    async def test_a_gateway_refusal_is_an_error_and_nothing_else_is_sent(self):
        async with Env() as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            steer_answers(env, GatewayRPCError("agent does not support steer"))
            r = await s.req("chat.steer", bot="kami", text="x")
            # Hermes answered no (4010): a definite refusal, the app may send it normally after the turn
            self.assertEqual(r["result"], {"status": "rejected"})
            self.assertEqual(env.clients["kami"].find("prompt.submit"), [])

    async def test_a_live_agents_plain_rejected_is_uncertain_only_delivered_false_is_rejected(self):
        async with Env() as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            steer_answers(env, {"status": "rejected", "text": "x", "execution_generation": 3, "authority_epoch": 1},
                          {"status": "rejected", "text": "x", "execution_generation": 3, "authority_epoch": 1, "delivered": False},
                          {"status": "rejected", "text": "x"})
            # may already be with the agent (Hermes' contract): never re-sent on its own
            self.assertEqual((await s.req("chat.steer", bot="kami", text="x"))["result"], {"status": "uncertain"})
            # no agent saw it: safe to send as a normal message
            self.assertEqual((await s.req("chat.steer", bot="kami", text="x"))["result"], {"status": "rejected"})
            # the older tui_gateway idle reply (no generation in it): not delivered
            self.assertEqual((await s.req("chat.steer", bot="kami", text="x"))["result"], {"status": "rejected"})

    async def test_a_lost_answer_stays_an_error_never_rejected(self):
        async with Env() as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            steer_answers(env, TimeoutError())
            r = await s.req("chat.steer", bot="kami", text="x")
            self.assertFalse(r["ok"])
            self.assertEqual(r["error"]["code"], "timeout")
            self.assertEqual(env.clients["kami"].find("prompt.submit"), [])

    async def test_a_held_message_goes_out_queued(self):
        async with Env() as env:
            s = await self.open(env)
            self.assertTrue((await s.req("chat.send", bot="kami", text="held one", queued=True))["ok"])
            self.assertTrue((await s.req("chat.send", bot="kami", text="plain"))["ok"])
            sub = env.clients["kami"].find("prompt.submit")
            self.assertEqual([p.get("queued") for p in sub], [True, None])
            self.assertEqual({p["session_id"] for p in sub}, {MAIN_RUNTIME})

    async def test_a_folder_chat_takes_it_any_other_session_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            async with Env() as env:
                s = await self.open(env)
                fid = (await s.req("folder.open", bot="kami", cwd=folder))["result"]["session"]
                # an id this bridge did not create (a stored session, the main chat's runtime id, not a string)
                for sid in ("20261108_235229_aaaf70c4", MAIN_RUNTIME, 3):
                    r = await s.req("chat.steer", bot="kami", session=sid, text="x")
                    self.assertFalse(r["ok"], sid)
                    self.assertEqual(r["error"]["code"], "not_found", sid)
                c = env.clients["kami"]
                self.assertEqual(c.find("session.steer"), [])
                steer_answers(env, {"status": "queued"}, {"status": "queued"})
                # the folder chat the bridge created: its own runtime id
                r = await s.req("chat.steer", bot="kami", session=fid, text="x")
                self.assertTrue(r["ok"], r)
                # a client-supplied session_id is never used: the steer still targets the main chat
                r = await s.req("chat.steer", bot="kami", text="x", session_id="20261108_235229_aaaf70c4")
                self.assertTrue(r["ok"], r)
                ids = [p["session_id"] for p in c.find("session.steer")]
                self.assertEqual(len(ids), 2)
                self.assertNotEqual(ids[0], MAIN_RUNTIME)
                self.assertEqual(ids[1], MAIN_RUNTIME)
                self.assertEqual(c.find("prompt.submit"), [])

    async def test_needs_text(self):
        async with Env() as env:
            s = await self.open(env)
            for text in (None, "", "   ", 5):
                r = await s.req("chat.steer", bot="kami", text=text)
                self.assertEqual(r["error"]["code"], "bad_request", text)
            self.assertNotIn("kami", env.clients)  # refused before reaching any gateway

    def test_a_peers_bot_takes_it_through_its_own_bridge(self):
        self.assertIn("chat.steer", ob.PEER_FORWARD)


LEFT = "and herdr orca are rivals too"


def receipt_with(env: Env, pending_steer, *, fail=None) -> None:
    """Hermes' `prompt.receipt` for the turn that just ended: its committed result carries `pending_steer` (a steer
    queued after the turn's last tool batch, which no drain handed to the model)."""
    def answer(p):
        if fail is not None:
            return fail
        return {"admission_id": p["admission_id"], "status": "terminal", "outcome": "completed",
                "result": {"final_response": "done", **({"pending_steer": pending_steer} if pending_steer else {})}}
    env.clients["kami"].answers["prompt.receipt"] = answer


class LeftoverSteer(BridgeCase):
    """A classic-CLI session (`info.source` cli: every chat this bridge makes) hands a steer that arrived after the
    turn's last tool batch back as the receipt's `pending_steer` and runs no follow-up for it (Hermes'
    `take_cli_result_fields`): the CLI viewer is meant to send it as its next turn. The bridge reads it and tells the
    app (`steer.leftover`) before `turn.end`, so the message goes out instead of vanishing."""

    async def _turn_with_steer(self, env, s, *, sid=MAIN_RUNTIME, session=None):
        c = env.clients["kami"]
        c.push("message.start", {}, sid=sid, execution_generation=5)
        await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
        steer_answers(env, {"status": "queued", "text": LEFT, "execution_generation": 5, "authority_epoch": 1})
        r = await s.req("chat.steer", bot="kami", text=LEFT, **({"session": session} if session else {}))
        self.assertEqual(r["result"], {"status": "queued"})
        c.push("message.complete", {"text": "the answer", "status": "complete", "admission_id": "adm-9"}, sid=sid)
        await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
        return c

    async def test_the_main_chats_leftover_steer_reaches_the_app_before_turn_end(self):
        async with Env(source="cli") as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            receipt_with(env, LEFT)
            c = await self._turn_with_steer(env, s)
            kinds = s.kinds()
            self.assertIn("steer.leftover", kinds)
            self.assertLess(kinds.index("steer.leftover"), kinds.index("turn.end"))
            [ev] = [e for e in s.events if e["event"] == "steer.leftover"]
            self.assertEqual(ev["text"], LEFT)
            self.assertNotIn("unknown", ev)
            [call] = c.find("prompt.receipt")
            self.assertEqual(call, {"session_id": MAIN_RUNTIME, "admission_id": "adm-9", "include_result": True})
            # the app sends it as a normal message; the bridge sends nothing another way
            self.assertEqual(c.find("prompt.submit"), [])

    async def test_a_folder_chats_leftover_steer_reaches_the_app_too(self):
        with tempfile.TemporaryDirectory() as folder:
            async with Env(source="cli") as env:
                s = await self.open(env)
                fid = (await s.req("folder.open", bot="kami", cwd=folder))["result"]["session"]
                receipt_with(env, LEFT)
                await self._turn_with_steer(env, s, sid="rt-folder-0", session=fid)
                [ev] = [e for e in s.events if e["event"] == "steer.leftover"]
                self.assertEqual((ev["text"], ev.get("session")), (LEFT, fid))

    async def test_a_steer_the_turn_read_leaves_nothing(self):
        async with Env(source="cli") as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            receipt_with(env, None)
            await self._turn_with_steer(env, s)
            [settled] = [e for e in s.events if e["event"] == "steer.leftover"]
            self.assertEqual(settled["text"], "")

    async def test_an_unreadable_receipt_says_the_steer_may_be_lost(self):
        async with Env(source="cli") as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            receipt_with(env, None, fail=GatewayRPCError("not_found"))
            await self._turn_with_steer(env, s)
            [ev] = [e for e in s.events if e["event"] == "steer.leftover"]
            self.assertEqual((ev.get("text"), ev.get("unknown")), (None, True))

    async def test_a_tui_or_desktop_session_is_left_to_hermes(self):
        # Hermes' own gateway runs a non-CLI session's leftover steer as the next turn: reading it here would send twice
        async with Env(source="tui") as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            receipt_with(env, LEFT)
            c = await self._turn_with_steer(env, s)
            [ev] = [e for e in s.events if e["event"] == "steer.leftover"]
            self.assertEqual(ev["text"], "")
            self.assertEqual(c.find("prompt.receipt"), [])

    async def test_a_thread_returns_the_leftover_in_its_own_session(self):
        from test_threads import ThreadEnv
        async with ThreadEnv(source="cli") as env:
            s = await self.open(env)
            tid = (await s.req("thread.create", bot="kami", title="receipt test"))["result"]["thread"]
            receipt_with(env, LEFT)
            await self._turn_with_steer(env, s, sid="rt-" + tid, session=tid)
            [ev] = [e for e in s.events if e["event"] == "steer.leftover"]
            self.assertEqual((ev["text"], ev.get("session")), (LEFT, tid))

    async def test_completion_can_arrive_before_the_steer_rpc_reply(self):
        async with Env(source="cli") as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            receipt_with(env, LEFT)
            c = env.clients["kami"]
            c.push("message.start", {}, execution_generation=5)
            await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            plain = c.rpc

            async def rpc(method, **params):
                if method == "session.steer":
                    c.calls.append((method, params))
                    c.push("message.complete", {"text": "old answer", "status": "complete", "admission_id": "adm-race"})
                    await asyncio.sleep(0.03)
                    return {"status": "queued", "execution_generation": 5}
                return await plain(method, **params)

            c.rpc = rpc
            reply = await s.req("chat.steer", bot="kami", text=LEFT)
            self.assertEqual(reply["result"]["status"], "queued")
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            [ev] = [e for e in s.events if e["event"] == "steer.leftover"]
            self.assertEqual(ev["text"], LEFT)

    async def test_a_stopped_turns_leftover_is_never_queued_for_an_automatic_send(self):
        # Stop: whatever the receipt holds, the person decides; the app gets `unknown`, never the text to auto-send
        async with Env(source="cli") as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            receipt_with(env, LEFT)
            c = env.clients["kami"]
            c.push("message.start", {}, execution_generation=5)
            await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            steer_answers(env, {"status": "queued", "text": LEFT, "execution_generation": 5, "authority_epoch": 1})
            await s.req("chat.steer", bot="kami", text=LEFT)
            c.push("message.complete", {"text": "", "status": "interrupted", "admission_id": "adm-9"})
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            [ev] = [e for e in s.events if e["event"] == "steer.leftover"]
            self.assertEqual((ev.get("text"), ev.get("unknown")), (None, True))
            self.assertEqual(c.find("prompt.receipt"), [])
            self.assertEqual(c.find("prompt.submit"), [])

    async def test_a_turn_with_no_steer_reads_no_receipt(self):
        async with Env(source="cli") as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            receipt_with(env, LEFT)
            c = env.clients["kami"]
            c.push("message.start", {}, execution_generation=5)
            c.push("message.complete", {"text": "x", "status": "complete", "admission_id": "adm-9"})
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            self.assertEqual(c.find("prompt.receipt"), [])


if __name__ == "__main__":
    unittest.main()
