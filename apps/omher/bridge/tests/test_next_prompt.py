"""Rule 96 wire controls. Gateway and both page sockets are isolated; no provider runs."""
from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
import json
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import test_bridge as fixtures
from test_bridge import MAIN_RUNTIME, MAIN_STORED, BridgeCase, Env  # noqa: E402

CLOSED = "한국어 예시:\n\n```omh-next\n린터를 실행해 줘\n```"
OPEN = CLOSED.rsplit("\n", 1)[0]
SUGGEST = {"text": "검증 결과를 요약해 줘", "turn_id": "screen-turn"}


def candidates(socket):
    return [x for x in socket.events if x["event"] == "prompt.suggestion"]


def push(client, kind, payload, *, aid="adm1", seq, sid=MAIN_RUNTIME):
    client.push(kind, payload, sid=sid, admission_id=aid, execution_generation=4,
                replay_epoch="epoch", seq=seq)


class NextPrompt(BridgeCase):
    PEER_TOKEN = fixtures.Peers.PEER_TOKEN
    async def opened(self, env):
        env.bridge.local_desktop = True
        owner = await self.open(env)
        other = await self.open(env)
        self.assertTrue((await owner.req("chat.open", bot="kami"))["ok"])
        return owner, other, env.clients["kami"]

    async def barrier(self, other, client):
        # A trailing known frame through the same gateway pump fences the negative assertions.
        marker = f"barrier-{len(other.events)}"
        client.push("status.update", {"text": marker})
        await other.until(lambda events: any(x.get("text") == marker for x in events))

    async def test_reuses_one_official_event_only_on_owner_after_terminal(self):
        async with Env() as env:
            owner, other, client = await self.opened(env)
            sent = await owner.req("chat.send", bot="kami", text="테스트해 줘", auto_thread=False)
            self.assertTrue(sent["ok"], sent)
            push(client, "message.start", {"turn_id": "screen-turn"}, seq=1)
            push(client, "prompt.suggestion", SUGGEST, seq=2)  # before terminal: not eligible
            await self.barrier(other, client)
            self.assertEqual(candidates(owner), [])
            push(client, "message.complete", {"text": "통과했습니다.", "status": "complete"}, seq=3)
            push(client, "prompt.suggestion", {**SUGGEST, "turn_id": "internal-model-id"}, seq=4)
            push(client, "prompt.suggestion", SUGGEST, seq=5)
            push(client, "prompt.suggestion", SUGGEST, seq=6)
            await self.barrier(other, client)
            expected = {"event": "prompt.suggestion", "bot": "kami", **SUGGEST,
                        "admission_key": sent["result"]["admission_key"]}
            self.assertEqual(candidates(owner), [expected])
            self.assertEqual(candidates(other), [])
            self.assertLess(owner.kinds().index("turn.end"), owner.kinds().index("prompt.suggestion"))
            self.assertEqual([p["text"] for p in client.find("prompt.submit")], ["테스트해 줘"])

    async def test_thread_message_reply_keeps_the_offer_on_the_original_page_and_thread(self):
        from test_threads import ThreadEnv

        async with ThreadEnv() as env:
            owner, other, client = await self.opened(env)
            thread = (await owner.req("thread.create", bot="kami", title="One"))["result"]["thread"]
            row = (await owner.req("thread.open", bot="kami", thread=thread))["result"]["messages"][-1]
            sid = f"rt-{thread}"
            client.history[sid] = [{"role": "user", "row_id": 1, "text": "first"},
                                   {"role": "assistant", "row_id": 2, "text": "answer"}]
            ref = {"id": row["id"], "stamp": row["reply_stamp"], "request": str(uuid.uuid4())}
            params = dict(bot="kami", session=thread, text="why?", message_reply=ref)
            sent = await owner.req("chat.send", **params)
            self.assertTrue(sent["ok"], sent)
            self.assertEqual((await other.req("chat.send", **params))["result"], sent["result"])
            [submit] = client.find("prompt.submit")
            self.assertEqual(submit["session_id"], sid)
            for seq, (kind, payload) in enumerate([
                ("message.start", {"turn_id": SUGGEST["turn_id"]}),
                ("message.complete", {"text": "done", "status": "complete"}),
                ("prompt.suggestion", SUGGEST), ("prompt.suggestion", SUGGEST),
            ], 1):
                push(client, kind, payload, seq=seq, sid=sid, aid="adm")
            await self.barrier(other, client)
            self.assertEqual(candidates(owner), [{"event": "prompt.suggestion", "bot": "kami", "session": thread,
                                                  **SUGGEST, "admission_key": sent["result"]["admission_key"]}])
            self.assertEqual(candidates(other), [])

    async def reply_params(self, owner, client):
        opened = await owner.req("chat.open", bot="kami")
        row = opened["result"]["messages"][-1]
        # The fake gateway keeps session.history separate from the resume snapshot.
        client.history[MAIN_RUNTIME] = [{"role": "assistant", "row_id": int(row["id"]), "text": row["text"]}]
        return {"bot": "kami", "text": "이 답변을 확인해 줘", "message_reply": {
            "id": row["id"], "stamp": row["reply_stamp"], "request": str(uuid.uuid4()),
        }}

    async def test_message_reply_retry_cannot_claim_or_repeat_the_first_pages_offer(self):
        async with Env() as env:
            owner, other, client = await self.opened(env)
            params = await self.reply_params(owner, client)
            sent = await owner.req("chat.send", **params)
            self.assertTrue(sent["ok"], sent)
            retry = await other.req("chat.send", **params)
            self.assertTrue(retry["ok"], retry)
            self.assertEqual(retry["result"], sent["result"])
            push(client, "message.start", {"turn_id": SUGGEST["turn_id"]}, seq=1)
            push(client, "message.complete", {"text": "완료", "status": "complete"}, seq=2)
            client.push("prompt.suggestion", SUGGEST, replay_epoch="epoch", seq=3)
            client.push("prompt.suggestion", SUGGEST, replay_epoch="epoch", seq=4)
            await self.barrier(other, client)
            await self.barrier(owner, client)
            self.assertEqual([p["input_id"] for p in client.find("prompt.submit")], [params["message_reply"]["request"]])
            self.assertEqual([f["outcome"] for f in owner.events if f["event"] == "turn.end"], ["done"])
            self.assertEqual(candidates(other), [])
            self.assertEqual(candidates(owner), [{"event": "prompt.suggestion", "bot": "kami", **SUGGEST,
                                                  "admission_key": sent["result"]["admission_key"]}])

    async def test_message_reply_start_before_receipt_respects_profile_epoch(self):
        for stale in (False, True):
            with self.subTest(stale=stale):
                async with Env() as env:
                    owner, other, client = await self.opened(env)
                    params = await self.reply_params(owner, client)
                    rpc, submitted, release = client.rpc, asyncio.Event(), asyncio.Event()

                    async def hold_receipt(method, **kwargs):
                        result = await rpc(method, **kwargs)
                        if method == "prompt.submit":
                            submitted.set()
                            await release.wait()
                        return result

                    client.rpc = hold_receipt
                    sending = asyncio.create_task(owner.req("chat.send", **params))
                    try:
                        await asyncio.wait_for(submitted.wait(), 3)
                        push(client, "message.start", {"turn_id": SUGGEST["turn_id"]}, seq=1)
                        await other.until(lambda events: any(x["event"] == "turn.start" for x in events))
                        if stale:
                            await env.bridge._suggestion_profile_invalidate("kami", pending=True)
                            await env.bridge._suggestion_profile_invalidate("kami", pending=False)
                        self.assertFalse(sending.done())
                    finally:
                        release.set()
                    self.assertTrue((await sending)["ok"])
                    push(client, "message.complete", {"text": "완료", "status": "complete"}, seq=2)
                    client.push("prompt.suggestion", SUGGEST, replay_epoch="epoch", seq=3)
                    await self.barrier(owner, client)
                    await self.barrier(other, client)
                    self.assertEqual(candidates(other), [])
                    self.assertEqual([x["text"] for x in candidates(owner)], [] if stale else [SUGGEST["text"]])

    async def test_message_reply_refusal_releases_request_for_retry(self):
        async with Env() as env:
            first, retry, client = await self.opened(env)
            params = await self.reply_params(first, client)
            client.answers["prompt.submit"] = fixtures.GatewayRPCError("invalid_params", {"reason": "invalid_params"})
            self.assertFalse((await first.req("chat.send", **params))["ok"])
            del client.answers["prompt.submit"]
            self.assertTrue((await retry.req("chat.send", **params))["ok"])
            self.assertEqual([p["input_id"] for p in client.find("prompt.submit")], [params["message_reply"]["request"]] * 2)
            push(client, "message.start", {"turn_id": SUGGEST["turn_id"]}, seq=1)
            push(client, "message.complete", {"text": "완료", "status": "complete"}, seq=2)
            client.push("prompt.suggestion", SUGGEST, replay_epoch="epoch", seq=3)
            await self.barrier(first, client)
            await self.barrier(retry, client)
            self.assertEqual(candidates(first), [])
            self.assertEqual([x["text"] for x in candidates(retry)], [SUGGEST["text"]])

    async def test_legacy_modes_never_parse_examples_or_make_fallback(self):
        for mode in (None, "off", "state", "hermes"):
            for text, status in ((CLOSED, "complete"), (OPEN, "complete"), (OPEN, "interrupted")):
                with self.subTest(mode=mode, status=status, closed=text == CLOSED):
                    async with Env() as env:
                        home = env.home / "omh"
                        (home / "tui").mkdir(parents=True)
                        theme = home / "tui" / "theme.json"
                        saved = json.dumps({"schema_version": "omh_tui_theme/v1", "suggest": mode}).encode()
                        if mode is not None:
                            theme.write_bytes(saved)
                        dag = home / "runtime" / "dag" / f"{MAIN_STORED}-control"
                        dag.mkdir(parents=True)
                        (dag / "paused.json").write_text(json.dumps({
                            "schema_version": "omh_dag/v1", "run": "paused", "name": "Paused", "session_id": MAIN_STORED,
                            "cancelled_at": None, "defined_at": 1.0, "updated_at": 2.0, "paused_at": 1.5,
                            "nodes": [{"id": "a", "label": "a", "depends_on": [], "attempts": []}],
                        }), encoding="utf-8")
                        cfg = env.home / "profiles" / "kami" / "config.yaml"
                        cfg.write_text(cfg.read_text() + f"plugins:\n  entries:\n    omh:\n      settings:\n        omh_home: {home.as_posix()}\n")
                        owner, other, client = await self.opened(env)
                        client.push("message.start")
                        for i in range(0, len(text), 4):
                            client.push("message.delta", {"text": text[i:i+4]})
                        client.push("message.complete", {"text": text, "status": status})
                        await self.barrier(other, client)
                        self.assertEqual("".join(x["text"] for x in owner.events if x["event"] == "delta"), text)
                        self.assertEqual([x["text"] for x in owner.events if x["event"] == "message"], [text])
                        ends = [x for x in owner.events if x["event"] == "turn.end"]
                        self.assertEqual([x["outcome"] for x in ends], ["interrupted" if status == "interrupted" else "done"])
                        self.assertNotIn("suggestion", ends[0])
                        self.assertEqual(candidates(owner), [])
                        self.assertEqual(client.find("prompt.submit"), [])
                        self.assertEqual(theme.read_bytes() if theme.exists() else None, saved if mode else None)

    async def test_profile_transition_and_replayed_and_failed_turns_are_inert(self):
        async with Env() as env:
            owner, other, client = await self.opened(env)
            client.answers["prompt.submit"] = lambda params: {"admission_id": params["text"], "status": "started"}
            send = lambda aid: owner.req("chat.send", bot="kami", text=aid, auto_thread=False)
            for i, kind in enumerate(("foreign", "interrupted", "partial", "paused", "error", "epoch", "replay", "done")):
                sid, aid, turn_id = MAIN_RUNTIME, f"adm-{kind}", f"turn-{kind}"
                if kind != "foreign":
                    self.assertTrue((await send(aid))["ok"])
                push(client, "message.start", {"turn_id": turn_id}, aid=aid, seq=3*i+1)
                if kind == "epoch":
                    await self.barrier(other, client)
                    await env.bridge._suggestion_profile_invalidate("kami", pending=True)
                    await env.bridge._suggestion_profile_invalidate("kami", pending=False)
                if kind == "replay":
                    client.push("session.replay_gap")
                completion = {"text": "검증 완료", "status": kind if kind in ("interrupted", "error") else "complete"}
                if kind in ("partial", "paused"):
                    completion[kind] = True
                push(client, "message.complete", completion, aid=aid, seq=3*i+2)
                client.push("prompt.suggestion", {**SUGGEST, "turn_id": turn_id}, sid=sid,
                            replay_epoch="epoch", seq=3*i+3)  # official frame has no execution stamp
                await self.barrier(other, client)
                self.assertEqual([x["turn_id"] for x in candidates(owner)], [turn_id] if kind == "done" else [])
            self.assertEqual(candidates(other), [])
            self.assertEqual([p["text"] for p in client.find("prompt.submit")],
                             [f"adm-{k}" for k in ("interrupted", "partial", "paused", "error", "epoch", "replay", "done")])

    async def test_start_can_beat_the_receipt(self):
        async with Env(slow={"prompt.submit"}) as env:
            owner, other, client = await self.opened(env)
            submitting = asyncio.create_task(owner.req("chat.send", bot="kami", text="검사해 줘", auto_thread=False))
            async with asyncio.timeout(3):
                while not client.find("prompt.submit"):
                    await asyncio.sleep(0)
            self.assertFalse(submitting.done())
            push(client, "message.start", {"turn_id": "screen-turn"}, seq=1)
            await other.until(lambda ev: any(x["event"] == "turn.start" for x in ev))
            self.assertFalse(submitting.done())
            self.assertTrue((await submitting)["ok"])
            push(client, "message.complete", {"text": "완료", "status": "complete"}, seq=2)
            client.push("prompt.suggestion", SUGGEST, replay_epoch="epoch", seq=3)
            await self.barrier(other, client)
            self.assertEqual([x["text"] for x in candidates(owner)], [SUGGEST["text"]])

    async def test_ssh_bridge_delivers_only_to_the_submitting_page(self):
        async with AsyncExitStack() as stack:
            local, peer, url = await fixtures.Peers._two(self, stack)
            local.bridge.local_desktop = True
            peer.bridge.suggestion_profile_app = True
            owner = await self.open(local)
            other = await self.open(local)
            self.assertTrue((await owner.req("peers.attach", peer="mac", label="Fixture", host="demo@host.example", url=url))["ok"])
            bot = "mac:mini"
            self.assertTrue((await owner.req("chat.open", bot=bot))["ok"])
            sent = await owner.req("chat.send", bot=bot, text="테스트해 줘", auto_thread=False)
            self.assertTrue(sent["ok"], sent)
            client = peer.clients["mini"]
            push(client, "message.start", {"turn_id": "screen-turn"}, seq=1)
            push(client, "message.complete", {"text": "끝", "status": "complete"}, seq=2)
            client.push("prompt.suggestion", SUGGEST, replay_epoch="epoch", seq=3)
            await self.barrier(other, client)
            self.assertEqual(candidates(owner), [{"event": "prompt.suggestion", "bot": bot, **SUGGEST,
                                                  "admission_key": sent["result"]["admission_key"]}])
            self.assertEqual(candidates(other), [])
            self.assertEqual(len(client.find("prompt.submit")), 1)

    async def test_peer_save_retirement(self):
        for order in ("settle-first", "replace", "detach"):
            with self.subTest(order=order):
                await self.check_peer_save_retirement(order)

    async def test_peer_completion_reaches_slow_page_after_reader_retires(self):
        for reason in ("conflict", "disconnect"):
            for timing in ("before", "after", "superseded"):
                with self.subTest(reason=reason, timing=timing):
                    await self.check_peer_save_retirement(reason, slow=timing)

    async def check_peer_save_retirement(self, order, *, slow=None):
        async with AsyncExitStack() as stack:
            local = await stack.enter_async_context(Env())
            local.bridge.local_desktop = True
            old, fresh = Env(), Env()
            for peer in (old, fresh):
                peer.bridge.token = self.PEER_TOKEN
                peer.bridge.suggestion_profile_app = True
                await stack.enter_async_context(peer)
            owner, other = await self.open(local), await self.open(local)
            bot = "far:kami"
            release = asyncio.Event()
            writes = []

            async def held(home, payload):
                writes.append(home)
                await release.wait()
                return {"error": "suggestion_conflict"}

            async def read(home, payload):
                if payload is not None:
                    writes.append(home)
                return {"configured": True, "effective": True, "writable": True, "revision": "b" * 64}

            def changes(events):
                return [e["pending"] for e in events if e["event"] == "suggestion.profile.changed" and e["bot"] == bot]

            old.bridge._suggestion_profile_call = held
            fresh.bridge._suggestion_profile_call = read
            await fixtures.Peers._attach(self, other, old.url(self.PEER_TOKEN), peer="far")
            retired = local.bridge.peers["far"]
            write = asyncio.create_task(owner.req("suggestion.profile.set", bot=bot, enabled=False,
                                                  expected="a" * 64, confirmed=True))
            self.addCleanup(write.cancel)
            try:
                await other.until(lambda events: changes(events) == [True])
                if order == "settle-first":
                    release.set()
                    self.assertEqual((await write)["error"]["code"], "suggestion_conflict")
                if order == "detach":
                    self.assertTrue((await other.req("peers.detach", peer="far"))["ok"])
                if slow is None:
                    await fixtures.Peers._attach(self, other, fresh.url(self.PEER_TOKEN), peer="far")
                else:
                    await self.replace_with_slow_page(local, owner, other, retired, fresh, release,
                                                      changes, order, slow, write)
            finally:
                release.set()
            self.assertEqual(retired.pending, {}, "retiring the link must settle outstanding RPCs")
            result = await owner.req("suggestion.profile.get", bot=bot)
            self.assertEqual(result["result"]["revision"], "b" * 64)
            self.assertTrue((await owner.req("chat.open", bot=bot))["ok"])
            sent = await owner.req("chat.send", bot=bot, text="테스트해 줘", auto_thread=False)
            self.assertTrue(sent["ok"], sent)
            client = fresh.clients["kami"]
            push(client, "message.start", {"turn_id": "screen-turn"}, seq=1)
            push(client, "message.complete", {"text": "끝", "status": "complete"}, seq=2)
            client.push("prompt.suggestion", SUGGEST, replay_epoch="epoch", seq=3)
            await self.barrier(other, client)
            self.assertEqual(len(client.find("prompt.submit")), 1)
            self.assertEqual(candidates(other), [])
            expected = [True, False]
            if slow == "superseded":
                expected = [True, True, False]
            self.assertEqual((changes(other.events), len(candidates(owner))), (expected, 1))
            self.assertEqual(changes(owner.events), [True, False] * (2 if slow == "superseded" else 1))
            self.assertEqual(candidates(owner)[0]["admission_key"], sent["result"]["admission_key"])
            settled = order == "settle-first" or (order == "conflict" and slow == "before")
            self.assertEqual((await write)["error"]["code"],
                             "suggestion_conflict" if settled else "suggestion_unverified")
            # Windows may give the fixture an 8.3 temp root; the bridge resolves it.
            self.assertEqual(writes, [old.home.resolve() / "profiles" / "kami"])
            self.assertFalse(local.connects)
            # A delayed completion or loss callback from the old link cannot unlock a new save.
            current = local.bridge.peers["far"]
            frame = {"event": "suggestion.profile.changed", "bot": "kami", "pending": True}
            await local.bridge._peer_event(current, frame)
            await local.bridge._peer_event(retired, {**frame, "pending": False})
            await local.bridge._peer_lost(retired)
            self.assertFalse(local.bridge._suggestion_profile_ready(bot))
            await local.bridge._peer_event(current, {**frame, "pending": False})
            await self.barrier(other, client)
            self.assertEqual(changes(other.events), expected + [True, False])

    async def replace_with_slow_page(self, local, owner, other, retired, fresh, release, changes, reason, timing, write):
        # Block one desktop socket only. The writer seeing false proves retirement has already started.
        bridge = local.bridge
        lock = next(lock for ws, lock in bridge._send_locks.items() if ws.remote_address == other.ws.local_address)
        frame = {"event": "suggestion.profile.changed", "bot": "kami", "pending": True}
        async with lock:
            if reason == "conflict":
                release.set()
            else:
                await retired.ws.close()
            await owner.until(lambda events: changes(events) == [True, False])
            self.assertEqual(changes(other.events), [True])
            if timing != "before":
                attach = asyncio.create_task(fixtures.Peers._attach(self, owner, fresh.url(self.PEER_TOKEN), peer="far"))
                self.addCleanup(attach.cancel)
                done, _ = await asyncio.wait([retired.reader], timeout=3)
                self.assertIn(retired.reader, done)
                if timing == "superseded":
                    newer = asyncio.create_task(bridge._peer_event(bridge.peers["far"], frame))
                    self.addCleanup(newer.cancel)
                    await owner.until(lambda events: changes(events) == [True, False, True])
        if timing == "before":
            await write  # Fence the control reply before replacing the link.
            await other.until(lambda events: changes(events) == [True, False])
            await fixtures.Peers._attach(self, owner, fresh.url(self.PEER_TOKEN), peer="far")
        else:
            await attach
            if timing == "superseded":
                await newer
                await other.until(lambda events: len(changes(events)) >= 2)
                self.assertEqual(changes(other.events), [True, True])
                self.assertFalse(bridge._suggestion_profile_ready("far:kami"))
                await bridge._peer_event(bridge.peers["far"], {**frame, "pending": False})

    async def test_replacement_write_can_start_before_old_close_finishes(self):
        async with AsyncExitStack() as stack:
            local, peer, url = await fixtures.Peers._two(self, stack)
            local.bridge.local_desktop = True
            page = await self.open(local)
            await fixtures.Peers._attach(self, page, url)
            old = local.bridge.peers["mac"]
            frame = {"event": "suggestion.profile.changed", "bot": "mini", "pending": True}
            await local.bridge._peer_event(old, frame)
            close = old.close

            async def overlap():
                current = local.bridge.peers["mac"]
                self.assertIsNot(current, old)
                await local.bridge._peer_event(current, frame)
                await close()

            old.close = overlap
            await fixtures.Peers._attach(self, page, url)
            self.assertFalse(local.bridge._suggestion_profile_ready("mac:mini"))
            current = local.bridge.peers["mac"]
            await current.ws.close()
            await page.until(lambda es: any(e["event"] == "suggestion.profile.changed" and not e["pending"] for e in es))
            self.assertTrue(local.bridge._suggestion_profile_ready("mac:mini"))
            self.assertEqual([e["pending"] for e in page.events if e["event"] == "suggestion.profile.changed"],
                             [True, True, False])

    async def test_tool_and_interim_boundaries_preserve_literal_text_and_terminal(self):
        async with Env() as env:
            owner, other, client = await self.opened(env)
            client.push("message.start")
            client.push("message.delta", {"text": OPEN, "turn_id": "screen", "segment": 0})
            client.push("message.interim", {"text": OPEN, "turn_id": "screen", "segment": 0, "already_streamed": True})
            client.push("tool.start", {"tool_id": "term", "name": "terminal", "args": {"command": "ls"}})
            client.push("tool.complete", {"tool_id": "term", "name": "terminal", "duration_s": 0.1})
            client.push("message.delta", {"text": CLOSED, "turn_id": "screen", "segment": 1})
            client.push("message.delta", {"text": None})
            client.push("message.complete", {"text": None, "status": "complete"})
            await self.barrier(other, client)
            self.assertEqual([(x["event"], x.get("text")) for x in owner.events
                              if x["event"] in ("delta", "progress", "tool.start", "tool.end", "turn.end")],
                             [("delta", OPEN), ("progress", OPEN), ("tool.start", None), ("tool.end", None),
                              ("delta", CLOSED), ("turn.end", None)])
            self.assertEqual(candidates(owner), [])

    async def test_gateway_and_page_reconnects_do_not_replay_candidates(self):
        async with Env() as env:
            owner, observer, old = await self.opened(env)
            self.assertTrue((await owner.req("chat.send", bot="kami", text="첫 요청", auto_thread=False))["ok"])
            push(old, "message.start", {"turn_id": "screen-turn"}, seq=1)
            push(old, "message.complete", {"text": "완료", "status": "complete"}, seq=2)
            await self.barrier(observer, old)
            await owner.ws.close()
            await env.bridge._drop(env.bridge.conns["kami"], emit=False)
            fresh = await self.open(env)
            self.assertTrue((await fresh.req("chat.open", bot="kami"))["ok"])
            client = env.clients["kami"]
            self.assertIsNot(client, old)
            push(client, "message.start", {"turn_id": "screen-turn"}, seq=1)
            push(client, "message.complete", {"text": "완료", "status": "complete"}, seq=2)
            client.push("prompt.suggestion", SUGGEST, replay_epoch="epoch", seq=3)
            await self.barrier(observer, client)
            self.assertEqual(candidates(fresh), [])
            self.assertEqual(candidates(observer), [])
            self.assertEqual(client.find("prompt.submit"), [])
            client.answers["prompt.submit"] = {"admission_id": "adm-new", "status": "started"}
            self.assertTrue((await fresh.req("chat.send", bot="kami", text="새 요청", auto_thread=False))["ok"])
            push(client, "message.start", {"turn_id": "fresh-turn"}, aid="adm-new", seq=4)
            push(client, "message.complete", {"text": "완료", "status": "complete"}, aid="adm-new", seq=5)
            client.push("prompt.suggestion", SUGGEST, replay_epoch="epoch", seq=6)
            client.push("prompt.suggestion", {**SUGGEST, "turn_id": "fresh-turn"}, replay_epoch="epoch", seq=7)
            await self.barrier(observer, client)
            self.assertEqual([x["turn_id"] for x in candidates(fresh)], ["fresh-turn"])
