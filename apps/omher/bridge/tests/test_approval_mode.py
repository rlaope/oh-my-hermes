"""Session approval is a local desktop privilege, never a profile edit."""
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_bridge import MAIN_RUNTIME, BridgeCase, Env, connect, ob  # noqa: E402

OP = "chat.approval_mode"


async def conversation(page, target):
    reply = await page.req(OP, **target)
    marker = reply["result"]["conversation"]
    if not isinstance(marker, str) or not marker:
        raise AssertionError(reply)
    return marker


class ApprovalMode(BridgeCase):
    async def asyncSetUp(self):
        self.env = await self.enterAsyncContext(Env())
        self.env.bridge.local_desktop = True
        self.page = await self.open(self.env)
        opened = await self.page.req("chat.open", bot="kami")
        self.assertEqual(opened["result"]["session_id"], MAIN_RUNTIME)
        self.gateway = self.env.clients["kami"]
        self.target = {"bot": "kami", "session": MAIN_RUNTIME}
        self.flag = "0"
        self.gateway.answers["config.get"] = lambda p: {"value": self.flag if p["key"] == "yolo" else "off"}

        def save(p):
            self.flag = p["value"]
            return {"key": "yolo", "value": self.flag, "scope": "session"}

        self.gateway.answers["config.set"] = save

    async def test_write_needs_exact_marker_even_for_no_op(self):
        target = {"bot": "kami", "session": MAIN_RUNTIME}
        read = await self.page.req(OP, **target)
        self.assertFalse(read["result"]["yolo"])
        marker = read["result"].get("conversation")
        self.gateway.calls.clear()
        for desired in (False, True):
            for extra in ({}, *({"conversation": m} for m in (None, 1, True, [], {}, "", " ", f"{marker} "))):
                with self.subTest(desired=desired, extra=extra):
                    reply = await self.page.req(OP, **target, **extra, yolo=desired)
                    self.assertFalse(reply["ok"], reply)
                    self.assertIn(reply["error"]["code"], ("bad_request", "not_found"))
        self.assertFalse(self.gateway.find("config.get"))
        self.assertFalse(self.gateway.find("config.set"))
        same = await self.page.req(OP, **target, conversation=marker, yolo=False)
        self.assertEqual(same["result"], {"yolo": False, "profile": "off", "conversation": marker})
        self.assertFalse(self.gateway.find("config.set"))

    async def test_marker_belongs_to_live_chat_not_turn_or_window(self):
        conn = self.env.bridge.conns["kami"]
        main = {"bot": "kami", "session": MAIN_RUNTIME}
        thread = {"bot": "kami", "session": "tid", "thread": True}
        conn.folders["tid"] = ob.FolderChat("tid", "", "rt-thread", "tid", kind="thread")
        other = await self.open(self.env)
        marker = await conversation(self.page, main)
        sibling = await conversation(other, thread)
        self.assertNotEqual(marker, sibling)
        conn.revision += 1
        conn.generation += 1
        self.assertEqual(marker, await conversation(other, main))
        wrong = await self.page.req(OP, **thread, conversation=marker, yolo=True)
        self.assertEqual(wrong["error"]["code"], "not_found")
        conn.folders["tid"] = ob.FolderChat("tid", "", "rt-thread", "tid", kind="thread")
        late = await other.req(OP, **thread, conversation=sibling, yolo=True)
        self.assertEqual(late["error"]["code"], "not_found")
        self.assertNotEqual(sibling, await conversation(other, thread))
        self.assertEqual(marker, await conversation(self.page, main))
        self.assertFalse(self.gateway.find("config.set"))

    async def test_concurrent_intents(self):
        bridge = self.env.bridge
        ws = next(iter(bridge.clients))
        marker = await conversation(self.page, self.target)
        rpc = bridge._call_optional_rpc
        for first, second in ((True, False), (False, True), (True, True), (False, False)):
            with self.subTest(first=first, second=second):
                self.flag = "0" if first else "1"
                entered, release, queued = asyncio.Event(), asyncio.Event(), asyncio.Event()
                writes = []

                async def delayed(conn, method, **params):
                    if method == "config.set":
                        writes.append(params["value"])
                        entered.set()
                        await release.wait()
                    return await rpc(conn, method, **params)

                async def change(on, waiting=False):
                    if waiting:
                        queued.set()
                    return await bridge.op_approval_mode({**self.target, "conversation": marker, "yolo": on}, ws)

                bridge._call_optional_rpc = delayed
                async with asyncio.timeout(5):
                    a = asyncio.create_task(change(first))
                    await entered.wait()
                    b = asyncio.create_task(change(second, waiting=True))
                    await queued.wait()
                    release.set()
                    replies = await asyncio.gather(a, b)
                self.assertTrue(all(reply["conversation"] == marker for reply in replies))
                self.assertEqual([reply["yolo"] for reply in replies], [first, second])
                self.assertEqual(self.flag, str(int(second)))
                self.assertEqual(writes, [str(int(first))] + ([] if first == second else [str(int(second))]))

    async def test_profile_changes_during_save(self):
        def read(params):
            if params["key"] == "yolo":
                return {"value": self.flag, "scope": "session", "session_id": MAIN_RUNTIME}
            return {"value": "manual" if self.flag == "0" else "off", "scope": "profile"}

        self.gateway.answers["config.get"] = read
        marker = await conversation(self.page, self.target)
        reply = await self.page.req(OP, **self.target, conversation=marker, yolo=True)
        self.assertEqual(reply["result"], {"yolo": True, "profile": "off", "conversation": marker})

    async def test_conflicting_metadata(self):
        bridge = self.env.bridge
        ws = next(iter(bridge.clients))
        marker = await conversation(self.page, self.target)
        rpc = bridge._call_optional_rpc
        for stage in ("yolo", "approval_mode", "save", "readback"):
            for field, wrong in (("key", "other"), ("session_id", "other"),
                                 ("scope", "session" if stage == "approval_mode" else "profile")):
                with self.subTest(stage=stage, field=field):
                    self.flag = "0"
                    before = len(self.gateway.find("config.set"))

                    async def conflict(conn, method, **params):
                        step = "save" if method == "config.set" else "readback" if self.flag == "1" else params["key"]
                        result = await rpc(conn, method, **params)
                        return {**result, field: wrong} if step == stage else result

                    bridge._call_optional_rpc = conflict
                    with self.assertRaises(ob.BridgeError) as caught:
                        await bridge.op_approval_mode({**self.target, "conversation": marker, "yolo": True}, ws)
                    changed = stage in ("save", "readback")
                    self.assertEqual(caught.exception.code, "unconfirmed" if changed else "unsupported")
                    self.assertEqual(len(self.gateway.find("config.set")) - before, int(changed))

    async def test_main_and_thread(self):
        conn = self.env.bridge.conns["kami"]
        conn.folders["tid"] = ob.FolderChat("tid", "", "runtime", "tid", "sub", kind="thread")
        for target, sid in (({"session": MAIN_RUNTIME}, MAIN_RUNTIME), ({"session": "tid", "thread": True}, "runtime")):
            marker = await conversation(self.page, {"bot": "kami", **target})
            for enabled in (True, False):
                reply = await self.page.req(OP, bot="kami", **target, conversation=marker, yolo=enabled)
                self.assertTrue(reply["ok"], reply)
                self.assertEqual(reply["result"], {"yolo": enabled, "profile": "off", "conversation": marker})
                self.assertEqual(self.gateway.find("config.set")[-1],
                                 {"session_id": sid, "key": "yolo", "value": "1" if enabled else "0"})
                self.assertIn(("config.get", {"session_id": sid, "key": "yolo"}), self.gateway.calls[-2:])

        for params in self.gateway.find("config.get"):
            self.assertEqual(set(params), {"key", "session_id"})

    async def test_refuse_before_write(self):
        self.assertNotIn(OP, ob.Bridge.PHONE_OPS)
        self.assertNotIn(OP, ob.PEER_FORWARD)
        marker = await conversation(self.page, self.target)
        self.gateway.calls.clear()
        intent = {**self.target, "yolo": True, "conversation": marker}
        self.env.bridge.conns["kami"].folders["f"] = ob.FolderChat("f", "", "runtime", "f")
        for change, reason in (({"session": "missing"}, "not_found"), ({"bot": "peer:kami"}, "unsupported"),
                               ({"yolo": 1}, "bad_request"), ({"yolo": None}, "bad_request"),
                               ({"thread": False}, "bad_request"), ({"thread": True, "session": "f"}, "not_found")):
            reply = await self.page.req(OP, **{**intent, **change})
            self.assertEqual(reply["error"]["code"], reason)
        async with connect(self.env.url(), proxy=None, additional_headers={"x-omher-client": "phone"}) as phone:
            await phone.send(json.dumps({"id": "phone", "op": OP, **intent}))
            self.assertEqual(json.loads(await phone.recv())["error"]["code"], "forbidden")
        self.env.bridge.read_only = True
        self.assertEqual((await self.page.req(OP, **intent))["error"]["code"], "real_home_guarded")
        self.env.bridge.read_only = False
        self.env.bridge.local_desktop = False
        self.assertEqual((await self.page.req(OP, **intent))["error"]["code"], "unsupported")
        self.assertFalse(self.gateway.find("config.get"))
        self.assertFalse(self.gateway.find("config.set"))

    async def test_unsupported_and_stale(self):
        def stale(params):
            self.env.bridge.conns["kami"].main_id = "other"
            return {"value": "0" if params["key"] == "yolo" else "manual"}

        marker = await conversation(self.page, self.target)
        for reply in ({}, {"value": "unknown"}, {"error": "unsupported"}, stale):
            self.gateway.answers["config.get"] = reply
            result = await self.page.req(OP, **self.target, conversation=marker, yolo=True)
            self.assertEqual(result["error"]["code"], "not_found" if reply is stale else "unsupported")
        self.assertFalse(self.gateway.find("config.set"))

    async def test_no_retry_on_mismatch(self):
        self.gateway.answers["config.set"] = {"key": "yolo", "value": "1", "scope": "session"}
        marker = await conversation(self.page, self.target)
        reply = await self.page.req(OP, **self.target, conversation=marker, yolo=True)
        self.assertEqual(reply["error"]["code"], "unconfirmed")
        self.assertEqual(len(self.gateway.find("config.set")), 1)
