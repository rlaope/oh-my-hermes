"""Bridge-owned chat.open / thread.open read lifetime (#3281):
- One chat.open / thread.open in flight per chat (local or peer): overlapping requests coalesce onto the first so
  only one session.resume reaches Hermes and waiting prompts are replayed once.
- Phase-computed read bounds (attach + RPCs, or peer forward): multi-phase slow reads where each phase stays inside
  its limit succeed (37 s chat.open, 39 s cold thread.open), while a hung RPC or dropped gateway answers with a
  definite timeout / lost instead of hanging forever.
"""
from __future__ import annotations

import asyncio
import sys
import unittest
from contextlib import AsyncExitStack
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
from test_bridge import BridgeCase  # noqa: E402
from test_threads import HermesStore, ThreadEnv, ok  # noqa: E402

PEER_TOKEN = "ef" * 16


class ReadLifetime(BridgeCase):
    async def test_overlapping_thread_open_coalesces_to_one_session_resume(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            tid = ok(await s.req("thread.create", bot="kami", title="slow thread"))["thread"]
            ok(await s.req("chat.send", bot="kami", session=tid, text="hi"))
            c = env.clients["kami"]
            c.pending_prompts[tid] = [
                {"prompt_id": "p-th-1", "kind": "approval", "title": "Approve tool", "choices": ["once", "deny"]}
            ]
            before = len(c.find("session.resume"))
            gate = asyncio.Event()
            real = c.rpc

            async def held(method, **params):
                if method == "session.resume":
                    await gate.wait()
                return await real(method, **params)

            c.rpc = held
            r1 = asyncio.ensure_future(s.req("thread.open", bot="kami", thread=tid))
            r2 = asyncio.ensure_future(s.req("thread.open", bot="kami", thread=tid))
            for _ in range(20):
                await asyncio.sleep(0)
            gate.set()
            out1, out2 = await asyncio.wait_for(asyncio.gather(r1, r2), 5)
            self.assertEqual(ok(out1)["thread"], tid)
            self.assertEqual(ok(out2)["thread"], tid)
            self.assertEqual(len(c.find("session.resume")) - before, 1)
            await s.until(lambda ev: any(e["event"] == "approval.request" and e.get("request_id") == "p-th-1" for e in ev))
            await asyncio.sleep(0.05)
            approvals = [e for e in s.events if e["event"] == "approval.request" and e.get("request_id") == "p-th-1"]
            self.assertEqual(len(approvals), 1)
            self.assertEqual(env.bridge._opening, {})

    async def test_overlapping_chat_open_coalesces_to_one_session_resume(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            # seed Bot Chat first so session.list finds it
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            before_list = len(c.find("session.list"))
            before_resume = len(c.find("session.resume"))
            gate = asyncio.Event()
            real = c.rpc

            async def held(method, **params):
                if method == "session.resume":
                    await gate.wait()
                return await real(method, **params)

            c.rpc = held
            r1 = asyncio.ensure_future(s.req("chat.open", bot="kami"))
            r2 = asyncio.ensure_future(s.req("chat.open", bot="kami"))
            for _ in range(20):
                await asyncio.sleep(0)
            gate.set()
            out1, out2 = await asyncio.wait_for(asyncio.gather(r1, r2), 5)
            self.assertEqual(ok(out1)["session_id"], ok(out2)["session_id"])
            self.assertEqual(len(c.find("session.list")) - before_list, 1)
            self.assertEqual(len(c.find("session.resume")) - before_resume, 1)
            self.assertEqual(env.bridge._opening, {})

    async def test_existing_only_overlap_never_blocks_full_chat_open_creation(self):
        async with ThreadEnv(bot_chat=False) as env:
            s = await self.open(env)
            await env.bridge._conn("kami")
            c = env.clients["kami"]
            gate = asyncio.Event()
            real = c.rpc

            async def held(method, **params):
                if method == "session.list":
                    await gate.wait()
                return await real(method, **params)

            c.rpc = held
            peek = asyncio.ensure_future(s.req("chat.open", bot="kami", existing_only=True))
            full = asyncio.ensure_future(s.req("chat.open", bot="kami"))
            for _ in range(20):
                await asyncio.sleep(0)
            gate.set()
            r_peek, r_full = await asyncio.wait_for(asyncio.gather(peek, full), 5)
            self.assertFalse(r_peek["ok"])
            self.assertEqual(r_peek["error"]["code"], "not_found")
            self.assertTrue(r_full["ok"])
            self.assertEqual(len(c.find("session.create")), 1)
            self.assertEqual(env.bridge._opening, {})

    async def test_overlapping_peer_chat_and_thread_open_coalesce(self):
        async with AsyncExitStack() as stack:
            local = await stack.enter_async_context(ThreadEnv(profiles=("kami",)))
            remote = ThreadEnv(HermesStore(), profiles=("mini",))
            remote.bridge = ob.Bridge(token=PEER_TOKEN, hermes_home=remote.home, gateway_factory=remote.factory, poll_s=3600)
            await stack.enter_async_context(remote)
            s = await self.open(local)
            url = f"ws://127.0.0.1:{remote.port}/?token={PEER_TOKEN}"
            ok(await s.req("peers.attach", peer="mac", label="Mac mini", host="demo@host.example", url=url))
            ok(await s.req("chat.open", bot="mac:mini"))
            tid = ok(await s.req("thread.create", bot="mac:mini", title="peer slow"))["thread"]
            c = remote.clients["mini"]
            before = len(c.find("session.resume"))
            gate = asyncio.Event()
            real = c.rpc

            async def held(method, **params):
                if method == "session.resume":
                    await gate.wait()
                return await real(method, **params)

            c.rpc = held
            t1 = asyncio.ensure_future(s.req("thread.open", bot="mac:mini", thread=tid))
            t2 = asyncio.ensure_future(s.req("thread.open", bot="mac:mini", thread=tid))
            for _ in range(25):
                await asyncio.sleep(0)
            gate.set()
            o1, o2 = await asyncio.wait_for(asyncio.gather(t1, t2), 5)
            self.assertEqual(ok(o1)["thread"], tid)
            self.assertEqual(ok(o2)["thread"], tid)
            self.assertEqual(len(c.find("session.resume")) - before, 1)
            self.assertEqual(local.bridge._opening, {})
            self.assertEqual(remote.bridge._opening, {})

    async def test_read_budget_reflects_bridge_phases(self):
        async with ThreadEnv() as env:
            b = env.bridge
            self.assertEqual(
                b.read_budget("thread.open", bot="kami"),
                ob.CONNECT_TIMEOUT + ob.READ_RPC_TIMEOUT + ob.BG_PROBE_TIMEOUT,
            )
            self.assertEqual(
                b.read_budget("chat.open", bot="kami"),
                ob.CONNECT_TIMEOUT + 4 * ob.READ_RPC_TIMEOUT + ob.READ_POST_TIMEOUT + ob.BG_PROBE_TIMEOUT,
            )
            self.assertEqual(
                b.read_budget("chat.open", bot="kami", existing_only=True),
                ob.CONNECT_TIMEOUT + 2 * ob.READ_RPC_TIMEOUT + ob.READ_POST_TIMEOUT + ob.BG_PROBE_TIMEOUT,
            )
            self.assertEqual(b.read_budget("chat.open", bot="mac:mini"), ob.PEER_CALL_TIMEOUT)
            self.assertEqual(b.read_budget("thread.open", bot="mac:mini"), ob.PEER_CALL_TIMEOUT)
            await b._conn("kami")
            self.assertEqual(b.read_budget("thread.open", bot="kami"), ob.READ_RPC_TIMEOUT + ob.BG_PROBE_TIMEOUT)
            self.assertEqual(
                b.read_budget("chat.open", bot="kami"),
                4 * ob.READ_RPC_TIMEOUT + ob.READ_POST_TIMEOUT + ob.BG_PROBE_TIMEOUT,
            )
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            self.assertEqual(
                b.read_budget("chat.open", bot="kami"),
                2 * ob.READ_RPC_TIMEOUT + ob.READ_POST_TIMEOUT + ob.BG_PROBE_TIMEOUT,
            )

    async def test_hung_thread_open_answers_definite_timeout_and_recovers(self):
        env = ThreadEnv()
        env.bridge = ob.Bridge(
            token=env.bridge.token,
            hermes_home=env.home,
            gateway_factory=env.factory,
            poll_s=3600,
            read_rpc_timeout=0.06,
            connect_timeout=0.1,
            read_post_timeout=0.06,
        )
        async with env:
            s = await self.open(env)
            tid = ok(await s.req("thread.create", bot="kami", title="hang"))["thread"]
            c = env.clients["kami"]
            real = c.rpc
            hang = True

            async def slow(method, **params):
                if method == "session.resume" and hang:
                    await asyncio.sleep(5)
                return await real(method, **params)

            c.rpc = slow
            r1, r2 = await asyncio.wait_for(
                asyncio.gather(s.req("thread.open", bot="kami", thread=tid), s.req("thread.open", bot="kami", thread=tid)),
                2,
            )
            self.assertFalse(r1["ok"])
            self.assertFalse(r2["ok"])
            self.assertEqual(r1["error"]["code"], "timeout")
            self.assertEqual(r2["error"]["code"], "timeout")
            self.assertEqual(env.bridge._opening, {})
            hang = False
            self.assertEqual(ok(await s.req("thread.open", bot="kami", thread=tid))["thread"], tid)

    async def test_hung_chat_open_answers_definite_timeout_and_recovers(self):
        env = ThreadEnv()
        env.bridge = ob.Bridge(
            token=env.bridge.token,
            hermes_home=env.home,
            gateway_factory=env.factory,
            poll_s=3600,
            read_rpc_timeout=0.06,
            connect_timeout=0.1,
            read_post_timeout=0.06,
        )
        async with env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            real = c.rpc
            hang = True

            async def slow(method, **params):
                if method == "session.list" and hang:
                    await asyncio.sleep(5)
                return await real(method, **params)

            c.rpc = slow
            r1, r2 = await asyncio.wait_for(
                asyncio.gather(s.req("chat.open", bot="kami"), s.req("chat.open", bot="kami")),
                2,
            )
            self.assertEqual(r1["error"]["code"], "timeout")
            self.assertEqual(r2["error"]["code"], "timeout")
            self.assertEqual(env.bridge._opening, {})
            hang = False
            self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])

    async def test_gateway_drop_mid_read_answers_immediately_with_lost(self):
        env = ThreadEnv()
        env.bridge = ob.Bridge(
            token=env.bridge.token,
            hermes_home=env.home,
            gateway_factory=env.factory,
            poll_s=3600,
            read_rpc_timeout=5.0,
        )
        async with env:
            s = await self.open(env)
            tid = ok(await s.req("thread.create", bot="kami", title="drop"))["thread"]
            c = env.clients["kami"]
            started = asyncio.Event()
            real = c.rpc

            async def stuck(method, **params):
                if method == "session.resume":
                    started.set()
                    await asyncio.sleep(10)
                return await real(method, **params)

            c.rpc = stuck
            req = asyncio.ensure_future(s.req("thread.open", bot="kami", thread=tid))
            await asyncio.wait_for(started.wait(), 2)
            # simulate _pump observing disconnect while the RPC coroutine itself is stuck
            await env.bridge._drop(env.bridge.conns["kami"], reason="gateway closed")
            res = await asyncio.wait_for(req, 1.0)
            self.assertFalse(res["ok"])
            self.assertEqual(res["error"]["code"], "lost")
            self.assertEqual(env.bridge._opening, {})

    async def test_multi_phase_slow_reads_within_per_phase_limits_succeed(self):
        """Reproduces #3281's 37 s chat.open (18 s list + 19 s resume) and 39 s cold thread.open (25 s attach + 14 s
        resume) scaled to 0.4 s RPC / 0.8 s attach budgets. Every phase keeps 140 ms or more of slack under its own limit,
        so a loaded runner (or Windows' ~15 ms timer) cannot push a phase over it."""
        env = ThreadEnv()
        base_factory = env.factory
        attach_delay = 0.0

        async def slow_factory(stack, path, **kw):
            if attach_delay:
                await asyncio.sleep(attach_delay)
            return await base_factory(stack, path, **kw)

        env.bridge = ob.Bridge(
            token=env.bridge.token,
            hermes_home=env.home,
            gateway_factory=slow_factory,
            poll_s=3600,
            read_rpc_timeout=0.40,
            connect_timeout=0.80,
            read_post_timeout=0.40,
        )
        async with env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            tid = ok(await s.req("thread.create", bot="kami", title="slow cold"))["thread"]
            c = env.clients["kami"]
            real = c.rpc

            # 1) chat.open: session.list (0.24 s) + session.resume (0.26 s) = 0.50 s > single RPC limit (0.40 s)
            async def slow_chat(method, **params):
                if method == "session.list":
                    await asyncio.sleep(0.24)
                elif method == "session.resume":
                    await asyncio.sleep(0.26)
                return await real(method, **params)

            c.rpc = slow_chat
            res = await asyncio.wait_for(s.req("chat.open", bot="kami"), 5)
            self.assertTrue(res["ok"], res)

            # 2) cold thread.open: attach (0.36 s < 0.80 s) + session.resume (0.20 s < 0.40 s) = 0.56 s > single RPC limit
            await env.bridge._drop(env.bridge.conns["kami"], emit=False)
            env.bridge.conns["kami"].failed_at = 0.0
            env.bridge.conns["kami"].threads[tid] = {"id": tid, "title": ob.THREAD_PREFIX + "slow cold", "started_at": 1.0}
            attach_delay = 0.36
            orig_factory = slow_factory

            async def cold_factory(stack, path, **kw):
                client = await orig_factory(stack, path, **kw)
                orig_rpc = client.rpc

                async def slow_resume(method, **params):
                    if method == "session.resume":
                        await asyncio.sleep(0.20)
                    return await orig_rpc(method, **params)

                client.rpc = slow_resume
                return client

            env.bridge.gateway_factory = cold_factory
            res2 = await asyncio.wait_for(s.req("thread.open", bot="kami", thread=tid), 5)
            self.assertTrue(res2["ok"], res2)
            self.assertEqual(res2["result"]["thread"], tid)

    async def test_overlapping_cold_thread_open_during_gateway_attach_resumes_once(self):
        env = ThreadEnv()
        base_factory = env.factory
        gate = asyncio.Event()
        hold_attach = False

        async def gated_factory(stack, path, **kw):
            if hold_attach:
                await gate.wait()
            return await base_factory(stack, path, **kw)

        env.bridge = ob.Bridge(token=env.bridge.token, hermes_home=env.home, gateway_factory=gated_factory, poll_s=3600)
        async with env:
            s = await self.open(env)
            tid = ok(await s.req("thread.create", bot="kami", title="cold overlap"))["thread"]
            await env.bridge._drop(env.bridge.conns["kami"], emit=False)
            env.bridge.conns["kami"].failed_at = 0.0
            env.bridge.conns["kami"].threads[tid] = {"id": tid, "title": ob.THREAD_PREFIX + "cold overlap", "started_at": 1.0}
            hold_attach = True
            r1 = asyncio.ensure_future(s.req("thread.open", bot="kami", thread=tid))
            r2 = asyncio.ensure_future(s.req("thread.open", bot="kami", thread=tid))
            for _ in range(20):
                await asyncio.sleep(0)
            gate.set()
            out1, out2 = await asyncio.wait_for(asyncio.gather(r1, r2), 5)
            self.assertEqual(ok(out1)["thread"], tid)
            self.assertEqual(ok(out2)["thread"], tid)
            self.assertEqual(len(env.clients["kami"].find("session.resume")), 1)
            self.assertEqual(env.bridge._opening, {})

    async def test_hung_peer_chat_open_answers_definite_timeout_within_peer_budget(self):
        async with AsyncExitStack() as stack:
            local = ThreadEnv(profiles=("kami",))
            local.bridge = ob.Bridge(
                token=local.bridge.token,
                hermes_home=local.home,
                gateway_factory=local.factory,
                poll_s=3600,
                peer_call_timeout=0.08,
            )
            await stack.enter_async_context(local)
            remote = ThreadEnv(HermesStore(), profiles=("mini",))
            remote.bridge = ob.Bridge(token=PEER_TOKEN, hermes_home=remote.home, gateway_factory=remote.factory, poll_s=3600)
            await stack.enter_async_context(remote)
            s = await self.open(local)
            url = f"ws://127.0.0.1:{remote.port}/?token={PEER_TOKEN}"
            ok(await s.req("peers.attach", peer="mac", label="Mac mini", host="demo@host.example", url=url))
            ok(await s.req("chat.open", bot="mac:mini"))
            c = remote.clients["mini"]
            real = c.rpc

            async def stall(method, **params):
                if method == "session.resume":
                    await asyncio.sleep(5)
                return await real(method, **params)

            c.rpc = stall
            r1, r2 = await asyncio.wait_for(
                asyncio.gather(s.req("chat.open", bot="mac:mini"), s.req("chat.open", bot="mac:mini")),
                2,
            )
            self.assertEqual(r1["error"]["code"], "timeout")
            self.assertEqual(r2["error"]["code"], "timeout")
            self.assertEqual(local.bridge._opening, {})


if __name__ == "__main__":
    unittest.main()
