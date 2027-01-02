"""Swarm boundary and recorded thread lifecycle, including peer recovery."""
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import omher_bridge as ob  # noqa: E402
from test_bridge import BridgeCase  # noqa: E402
from test_threads import ThreadEnv, ok  # noqa: E402


class SwarmBridgeTests(BridgeCase):
    async def test_desktop_only_and_no_implicit_dispatch(self):
        async with self.connected(ThreadEnv()) as (env, client):
            b = env.bridge
            op = "swarm.control"
            self.assertNotIn(op, b.PHONE_OPS | ob.PEER_FORWARD | ob.GUARDED_READ_OPS)
            self.assertFalse((await client.req(op, action="list"))["ok"])
            b.local_desktop = True
            self.assertEqual(ok(await client.req(op, action="list")), {"runs": []})
            for fields in ({"bots": ["kami", "kami"]}, {"bots": ["kami", "ghost"]},
                           {"bots": ["kami", "missing:bot"]}, {"bots": ["default", "kami"], "thread": "fake"},
                           {"bots": ["default", "kami"], "phone": True}):
                reply = await client.req(op, action="start", key="press", text="test", **fields)
                self.assertFalse(reply["ok"], fields)
            self.assertFalse(env.connects)
            self.assertFalse(ok(await client.req(op, action="list"))["runs"])

    async def test_transport_only_accepts_answer_in_submitted_thread(self):
        async with self.connected(ThreadEnv()) as (env, _client):
            transport = ob.SwarmTransport(env.bridge)
            transport.bind(["kami", "default"])
            tid = await transport.create("kami", "Work", "K" * 64)
            await transport.send("kami", tid, "question")
            self.assertEqual(env.clients["kami"].find("prompt.submit")[-1]["session_id"], "rt-" + tid)
            messages = [{"role": "user", "text": "question"}, {"role": "assistant", "text": "answer"}]
            env.store.rows[tid]["messages"] = messages
            self.assertEqual(await transport.read("kami", tid, "question"), "answer")
            messages.extend([{"role": "user", "text": "other"}, {"role": "assistant", "text": "stray"}])
            with self.assertRaisesRegex(ValueError, "changed outside"):
                await transport.read("kami", tid, "question")
            with self.assertRaises(ValueError):
                await transport.send("kami", "", "question")
            with self.assertRaises(ValueError):
                await transport.send("kami", tid, "/command")
            self.assertEqual(len(env.clients["kami"].find("prompt.submit")), 1)

    async def test_reconnect_preserves_peer_identity_and_handles_unavailable_samples(self):
        async with self.connected(ThreadEnv()) as (env, _client):
            b = env.bridge
            t = ob.SwarmTransport(b)
            link = ob.PeerLink("lab", "Lab", "first", "")
            link.connected = True
            link.rows = [{"name": "kami"}, {"name": "qa"}]
            b.peers["lab"] = link
            bots = ["lab:kami", "lab:qa", "default"]
            pins = t.bind(bots)
            telemetry = AsyncMock(side_effect=[{"cpu_percent": 95, "mem_percent": 97}] * 2)
            with patch.object(b, "op_system_telemetry", telemetry):
                self.assertEqual(await t.capacity(bots), dict.fromkeys(bots, 2))
                self.assertEqual(telemetry.await_count, 2)
            link.connected = False
            self.assertFalse(t.availability("lab:kami"))
            self.assertEqual(t.bind(bots, pins), pins)
            with self.assertRaises(ConnectionError):
                await t.read("lab:kami", "thread1", "q")
            link.connected = True
            link.host = "replacement"
            with self.assertRaisesRegex(ValueError, "machine has changed"):
                t.bind(bots, pins)
            with self.assertRaises(ValueError):
                await t.send("lab:kami", "thread1", "never send")
            b.peers.clear()

    async def test_busy_polling_no_false_success_or_steer_replay(self):
        async with self.connected(ThreadEnv()) as (env, _client):
            t = ob.SwarmTransport(env.bridge)
            t.bind(["kami", "default"])
            req = AsyncMock(return_value={"thread": "th", "running": True})
            with patch.object(t, "_call", req), patch.object(t, "_busy", return_value=True):
                self.assertIsNone(await t.read("kami", "th", "q"))
                count = req.await_count
                self.assertIsNone(await t.read("kami", "th", "q"))
                self.assertEqual(req.await_count, count)
                req.return_value = {"status": "uncertain"}
                with self.assertRaises(ValueError):
                    await t.steer("kami", "th", "guide")
                self.assertEqual(req.await_count, count + 1)
                self.assertEqual(req.await_args.args[1], "chat.steer")

    async def test_idle_thread_allows_late_transcript_then_blocks_without_resending(self):
        async with self.connected(ThreadEnv()) as (env, _client):
            t = ob.SwarmTransport(env.bridge)
            snap = {"thread": "th", "messages": [{"role": "user", "text": "q"}]}
            with patch.object(t, "_call", AsyncMock(return_value=snap)) as req:
                self.assertIsNone(await t.read("kami", "th", "q"))
                t.idle_since["kami", "th"] -= 31
                with self.assertRaisesRegex(ValueError, "idle without an answer"):
                    await t.read("kami", "th", "q")
                self.assertIsNone(await t.read("kami", "th", "q"))
                snap["messages"].append({"role": "assistant", "text": "late"})
                self.assertEqual(await t.read("kami", "th", "q"), "late")
                self.assertFalse(t.idle_since)
                self.assertNotIn("chat.send", [call.args[1] for call in req.await_args_list])
