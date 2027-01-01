"""Approval intent cannot cross a thread archive, a replay gap or a new gateway."""
import asyncio
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_approval_mode import OP, conversation  # noqa: E402
from test_approval_mode_edges import ApprovalFixture  # noqa: E402
from test_bridge import GatewayRPCError, MAIN_RUNTIME, ob  # noqa: E402
from test_replay_gap import _approval  # noqa: E402

THREAD = {"bot": "kami", "session": "tid", "thread": True}


class ApprovalLifecycle(ApprovalFixture):
    def listed_thread(self):
        self.conn.thread_ids.add("tid")
        self.gateway.sessions = [{"id": "tid", "title": "Thread", "session_id": "rt-thread"}]
        self.gateway.answers["session.resume"] = {
            "session_id": "rt-thread", "stored_session_id": "stored", "messages": [], "info": {"cwd": "old"}}

    async def threads(self):
        listed = await self.page.req("thread.list", bot="kami")
        return [row["thread"] for row in listed["result"]["threads"]]

    async def open_thread(self):
        return await self.page.req("thread.open", bot="kami", thread="tid")

    async def running_chat(self, thread):
        other = await self.open(self.env)
        if thread:
            self.listed_thread()
            self.assertEqual(await self.threads(), ["tid"])
            self.assertTrue((await self.open_thread())["ok"])
        target = self.conn.folders["tid"] if thread else self.conn
        sid = target.runtime_id if thread else target.main_id
        self.gateway.push("message.start", {"execution_generation": 5}, sid=sid)
        self.gateway.push("approval.request", _approval("stale"), sid=sid)
        await self.page.until(lambda _: "approval.request" in self.page.kinds())
        self.page.events.clear()
        self.assertIn("stale", target.prompts)
        return other, target, sid

    async def crossed_gap(self, thread, *, fail=False):
        other, target, sid = await self.running_chat(thread)
        self.gateway.answers["session.resume"] = {
            "session_id": sid, "running": True, "execution_generation": 5,
            "messages": [], "prompts": [_approval("obsolete")]}
        rpc = self.gateway.rpc
        entered, release = self.hold_reply("session.resume")
        delayed = self.gateway.rpc

        async def first(name, **params):
            result = await delayed(name, **params)
            if fail and name == "session.resume":
                raise RuntimeError("late failure")
            return result

        self.gateway.rpc = first
        async with asyncio.timeout(6):
            recovery = asyncio.create_task(self.bridge._handle_replay_gap(self.conn, target if thread else None))
            await entered.wait()
            self.gateway.rpc = rpc
            self.gateway.answers["session.resume"] = {
                "session_id": "new-runtime", "stored_session_id": "new-store", "running": True,
                "execution_generation": 5, "messages": [], "prompts": [_approval("valid")]}
            opened = await other.req("thread.open", bot="kami", thread="tid") if thread else await other.req("chat.open", bot="kami")
            self.assertTrue(opened["result"]["running"])
            await self.page.until(lambda _: "approval.request" in self.page.kinds())
            release.set()
            await recovery
            self.assertTrue((await self.page.req("bots.list"))["ok"])
        self.assertEqual(target.runtime_id if thread else target.main_id, "new-runtime")
        self.assertEqual(set(target.prompts), {"valid"})
        self.assertTrue(target.gap_cut)
        for kind in ("chat.resync", "prompt.expired", "approval.request"):
            self.assertEqual(self.page.kinds().count(kind), 1, kind)

    async def test_main_gap_uses_newer_open(self):
        await self.crossed_gap(False)

    async def test_thread_gap_uses_newer_open(self):
        await self.crossed_gap(True)

    async def test_failed_gap_uses_successful_open(self):
        await self.crossed_gap(False, fail=True)

    async def check_recovered(self, target, params, old):
        self.assertTrue((await self.page.req("bots.list"))["ok"])  # drain preceding frames
        self.assertEqual(self.page.kinds().count("chat.resync"), 1)
        for kind, expected in (("prompt.expired", "stale"), ("approval.request", "live")):
            self.assertEqual([e["request_id"] for e in self.page.events if e["event"] == kind], [expected])
        self.assertEqual(set(target.prompts), {"live"})
        self.assertTrue(target.in_turn and target.gap_cut)
        self.assertFalse((await self.page.req(OP, **params, conversation=old, yolo=True))["ok"])
        self.assertEqual(self.gateway.find("config.set"), [])
        self.assertNotEqual(await conversation(self.page, params), old)

    async def reset_across_gap(self, thread, outcome):
        other, target, sid = await self.running_chat(thread)
        params = THREAD if thread else self.target
        old = await conversation(self.page, params)
        self.gateway.answers["session.resume"] = {
            "session_id": sid, "running": True, "execution_generation": 5,
            "revision": 9, "messages": [], "prompts": [_approval("live")]}
        rpc = self.gateway.rpc
        entered, release = self.hold_reply("session.resume")
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            gap = tasks.create_task(self.bridge._handle_replay_gap(self.conn, target if thread else None))
            await entered.wait()
            self.gateway.rpc = rpc
            resetting, finish = asyncio.Event(), asyncio.Event()

            async def delayed(method, **kw):
                if method == "session.mutate":
                    resetting.set()
                    await finish.wait()
                return await rpc(method, **kw)

            self.gateway.rpc = delayed
            self.gateway.answers["session.mutate"] = (
                {"target_session_id": "fresh"} if outcome == "success" else GatewayRPCError("busy"))
            reset_params = {"bot": "kami", **({"session": "tid"} if thread else {})}
            reset = tasks.create_task(other.req("chat.reset", **reset_params))
            await resetting.wait()
            release.set()
            await gap  # the gateway pump must be free before the mutation answers
            self.assertFalse(reset.done())
            self.assertFalse((await self.page.req(OP, **params, conversation=old, yolo=True))["ok"])
            self.assertNotIn("chat.resync", self.page.kinds())
            self.assertNotIn("approval.request", self.page.kinds())
            if outcome == "replace":
                await self.bridge._drop(self.conn, reason="test")
                self.conn.failed_msg = ""
                await self.bridge._conn("kami", endpoint="endpoint-kami")
                self.assertIsNot(self.conn.client, self.gateway)
            if outcome == "external":
                self.gateway.push("session.updated", {"operation": "reset", "target_session_id": "fresh"}, sid=sid)
                await self.page.until(lambda _: "chat.reset" in self.page.kinds())
            finish.set()
        self.assertEqual(len(self.gateway.find("session.mutate")), 1)
        self.assertFalse(self.gateway.find("config.set"))
        if outcome != "success":
            self.assertEqual(reset.result()["error"]["code"], "busy")
        else:
            self.assertTrue(reset.result()["ok"])
        if outcome == "busy":
            await self.check_recovered(target, params, old)
        else:
            self.assertTrue((await self.page.req("bots.list"))["ok"])
            self.assertNotIn("chat.resync", self.page.kinds())
            self.assertNotIn("approval.request", self.page.kinds())
            self.assertEqual(self.page.kinds().count("chat.reset"), int(outcome != "replace"))
            self.assertFalse(target.gap_cut)

    async def test_main_gap_survives_late_busy_reset(self):
        await self.reset_across_gap(False, "busy")

    async def test_thread_gap_survives_late_busy_reset(self):
        await self.reset_across_gap(True, "busy")

    async def interrupted_reset(self, thread, *, retry=False, cancel=False, dispatched=False, gap_first=True):
        other, target, sid = await self.running_chat(thread)
        params = THREAD if thread else self.target
        old = await conversation(self.page, params)
        self.gateway.calls.clear()
        self.gateway.answers["session.resume"] = {
            "session_id": sid, "running": True, "execution_generation": 5,
            "revision": 9, "messages": [], "prompts": [_approval("live")]}
        rpc = self.gateway.rpc
        entered, release = asyncio.Event(), asyncio.Event()

        async def interrupt(method, **kw):
            result = await rpc(method, **kw)
            attempts = len(self.gateway.find("session.mutate"))
            if retry and method == "session.mutate" and attempts == 1:
                # No revision in the refusal: another read must precede the retry.
                raise GatewayRPCError("revision_conflict")
            preflight = method == "session.resume" and kw.get("omit_messages")
            if (method == "session.mutate" if dispatched else preflight) and attempts >= int(retry):
                entered.set()
                await release.wait()
                raise TimeoutError()
            return result

        self.gateway.rpc = interrupt
        reset_params = {"bot": "kami", **({"session": "tid"} if thread else {})}
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            call = self.bridge.op_chat_reset(reset_params) if cancel else other.req("chat.reset", **reset_params)
            reset = tasks.create_task(call)
            await entered.wait()
            waiting, finish = self.hold_reply("session.resume")
            gap = tasks.create_task(self.bridge._handle_replay_gap(self.conn, target if thread else None))
            await waiting.wait()
            if gap_first:
                finish.set()
                await gap
            if cancel:
                reset.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await reset
            else:
                release.set()
                self.assertEqual((await reset)["error"]["code"], "timeout")
            finish.set()
        self.assertEqual(len(self.gateway.find("session.mutate")), int(retry) + int(dispatched))
        self.assertNotIn("chat.reset", self.page.kinds())
        if dispatched:
            self.assertFalse((await self.page.req(OP, **params))["ok"])
            self.assertNotIn("chat.resync", self.page.kinds())
            self.assertNotIn("approval.request", self.page.kinds())
            self.assertFalse((await self.page.req(OP, **params, conversation=old, yolo=True))["ok"])
            self.assertFalse(self.gateway.find("config.set"))
            return
        await self.check_recovered(target, params, old)
        denied = await other.req("approval.respond", request_id="live", choice="deny", **reset_params)
        self.assertTrue(denied["ok"], denied)
        self.assertEqual(len(self.gateway.find("approval.respond")), 1)

    async def test_main_preflight_timeout_preserves_recovered_question(self):
        await self.interrupted_reset(False)

    async def test_thread_preflight_timeout_preserves_recovered_question(self):
        await self.interrupted_reset(True, gap_first=False)

    async def test_conflict_then_preflight_timeout_preserves_recovered_question(self):
        await self.interrupted_reset(True, retry=True)

    async def test_cancelled_preflight_preserves_recovered_question(self):
        await self.interrupted_reset(False, cancel=True)

    async def test_cancelled_reset_after_dispatch_does_not_publish(self):
        await self.interrupted_reset(True, cancel=True, dispatched=True)

    async def test_timeout_after_retry_dispatch_does_not_publish(self):
        await self.interrupted_reset(False, retry=True, dispatched=True)

    async def reset_reply_after_gap(self, thread, answer, expected):
        other, target, sid = await self.running_chat(thread)
        params = THREAD if thread else self.target
        old = await conversation(self.page, params)
        self.gateway.answers["session.resume"] = {
            "session_id": sid, "running": True, "execution_generation": 5,
            "messages": [], "prompts": [_approval("live")]}
        self.gateway.answers["session.mutate"] = answer
        rpc = self.gateway.rpc
        entered, release = asyncio.Event(), asyncio.Event()

        async def delayed(method, **kw):
            if method == "session.mutate":
                entered.set()
                await release.wait()
            return await rpc(method, **kw)

        self.gateway.rpc = delayed
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            reset = tasks.create_task(other.req("chat.reset", bot="kami", **({"session": "tid"} if thread else {})))
            await entered.wait()
            await self.bridge._handle_replay_gap(self.conn, target if thread else None)
            self.assertIn(("prompt", "live"), target.prompt_replay)
            self.assertNotIn("approval.request", self.page.kinds())
            self.assertNotIn("chat.resync", self.page.kinds())
            release.set()
        self.assertEqual(len(self.gateway.find("session.mutate")), 1)
        if expected == "unsupported":
            self.assertEqual(reset.result()["error"]["code"], expected)
            await self.check_recovered(target, params, old)
            self.assertFalse(target.prompt_replay)
            return
        self.assertEqual(reset.result()["ok"], expected == "success")
        self.assertFalse((await self.page.req(OP, **params, conversation=old, yolo=True))["ok"])
        self.assertFalse(self.gateway.find("config.set"))
        self.assertNotIn("approval.request", self.page.kinds())
        self.assertNotIn("chat.resync", self.page.kinds())
        self.assertEqual(self.page.kinds().count("chat.reset"), int(expected == "success"))
        read = await self.page.req(OP, **params)
        if expected == "success":
            self.assertFalse(target.prompts or target.prompt_replay)
            self.assertTrue(read["ok"], read)
            self.assertNotEqual(read["result"]["conversation"], old)
        else:
            self.assertFalse(read["ok"], read)

    async def test_main_gap_survives_unsupported_reset(self):
        await self.reset_reply_after_gap(False, GatewayRPCError("unknown_method"), "unsupported")

    async def test_thread_gap_survives_method_not_found_reset(self):
        refusal = GatewayRPCError()
        refusal.code = -32601
        await self.reset_reply_after_gap(True, refusal, "unsupported")

    async def test_main_gap_reset_timeout_does_not_publish(self):
        await self.reset_reply_after_gap(False, TimeoutError(), "unknown")

    async def test_thread_gap_unknown_reset_does_not_publish(self):
        await self.reset_reply_after_gap(True, RuntimeError("lost reply"), "unknown")

    async def test_main_gap_committed_reset_allows_fresh_read(self):
        await self.reset_reply_after_gap(False, {"target_session_id": "fresh"}, "success")

    async def test_thread_gap_committed_reset_allows_fresh_read(self):
        await self.reset_reply_after_gap(True, {"target_session_id": "fresh"}, "success")

    async def reset_before_recovery(self, thread, *, timeout=False, history=False, remap=False, reopen=False,
                                    early_read=False):
        other, target, sid = await self.running_chat(thread)
        params = THREAD if thread else self.target
        if early_read:
            self.flag = "1"
        old = await conversation(self.page, params)
        self.gateway.answers["session.resume"] = {
            "session_id": sid, "running": True, "execution_generation": 5,
            "messages": [], "prompts": [_approval("obsolete")]}
        self.gateway.answers["session.mutate"] = TimeoutError() if timeout else {
            "target_session_id": "fresh", "execution_generation": 6}
        if early_read:
            self.gateway.answers["session.mutate"]["session_id"] = sid
        rpc = self.gateway.rpc
        entered, finish = asyncio.Event(), asyncio.Event()

        async def delayed(method, **kw):
            if method == "session.mutate":
                entered.set()
                await finish.wait()
            return await rpc(method, **kw)

        def opening():
            return self.open_thread() if thread else self.page.req("chat.open", bot="kami")

        self.gateway.rpc = delayed
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            reset = tasks.create_task(other.req("chat.reset", bot="kami", **({"session": "tid"} if thread else {})))
            await entered.wait()
            if remap:
                self.gateway.answers["session.resume"]["session_id"] = "other-runtime"
            if history:
                await self.bridge._handle_replay_gap(self.conn, target if thread else None)
                waiting, release = self.hold_history()
                pending = tasks.create_task(opening())
            else:
                waiting, release = self.hold_reply("session.resume")
                pending = tasks.create_task(self.bridge._handle_replay_gap(self.conn, target if thread else None))
            await waiting.wait()
            finish.set()
            await reset
            self.assertFalse(pending.done())
            if early_read:
                # The composer reads once on chat.reset. No focus event or retry after resume.
                await self.page.until(lambda _: "chat.reset" in self.page.kinds())
                self.flag = "0"
                self.gateway.calls.clear()
                first = await self.page.req(OP, **params)
                self.assertTrue(first["ok"], first)
                self.assertFalse(first["result"]["yolo"])
                self.assertEqual(self.gateway.find("config.get"), [
                    {"session_id": sid, "key": key} for key in ("approval_mode", "yolo")])
                marker = first["result"]["conversation"]
                self.assertNotEqual(marker, old)
                for intent in (old, marker):
                    refused = await self.page.req(OP, **params, conversation=intent, yolo=True)
                    self.assertEqual(refused["error"]["code"], "not_found")
                self.assertFalse(self.gateway.find("config.set"))
                self.assertFalse(pending.done())
            if reopen:
                join = self.bridge._join_opening

                async def joining(previous):
                    release.set()  # a regression should report the stale reply, not hang
                    return await join(previous)

                self.bridge._join_opening = joining
                self.gateway.answers["session.resume"] = {
                    "session_id": sid, "running": False, "execution_generation": 6, "messages": []}
                opened = await opening()
            release.set()
        if reopen:
            self.assertTrue(opened["ok"], opened)
            self.assertFalse(opened["result"]["running"])
            self.assertEqual(pending.result().get("error", {}).get("code"), "lost")
        self.assertEqual(reset.result().get("error", {}).get("code"), "timeout" if timeout else None)
        self.assertTrue((await self.page.req("bots.list"))["ok"])
        self.assertEqual(self.page.kinds().count("chat.reset"), int(not timeout))
        for kind in ("approval.request", "prompt.expired", "chat.resync"):
            self.assertNotIn(kind, self.page.kinds())
        self.assertNotIn("obsolete", target.prompts)
        self.assertFalse((await self.page.req(OP, **params, conversation=old, yolo=True))["ok"])
        self.assertFalse(self.gateway.find("config.set"))
        if (timeout or remap) and not reopen:
            self.assertFalse((await self.page.req(OP, **params))["ok"])
            self.gateway.answers["session.resume"] = {
                "session_id": sid, "running": False, "execution_generation": 6, "messages": []}
            self.assertTrue((await opening())["ok"])
        else:
            self.assertEqual(target.generation, 6)
        read = await self.page.req(OP, **params)
        self.assertTrue(read["ok"], read)
        fresh = read["result"]["conversation"]
        self.assertNotEqual(old, fresh)
        if early_read:
            self.assertEqual(fresh == marker, not remap)
        self.assertEqual(await conversation(self.page, params), fresh)
        self.assertTrue((await self.page.req(OP, **params, conversation=fresh, yolo=True))["ok"])
        self.assertEqual(self.gateway.find("config.set"), [{"session_id": sid, "key": "yolo", "value": "1"}])

    async def test_main_reset_before_resume(self):
        await self.reset_before_recovery(False)

    async def test_thread_reset_before_resume(self):
        await self.reset_before_recovery(True)

    async def test_main_reset_refresh_before_resume(self):
        await self.reset_before_recovery(False, early_read=True)

    async def test_thread_reset_refresh_before_resume(self):
        await self.reset_before_recovery(True, early_read=True)

    async def test_reset_refresh_marker_cannot_survive_mismatched_resume(self):
        await self.reset_before_recovery(True, early_read=True, remap=True)

    async def test_reset_before_different_runtime_resume(self):
        await self.reset_before_recovery(False, remap=True)

    async def test_main_reset_timeout_before_resume(self):
        await self.reset_before_recovery(False, timeout=True)

    async def test_thread_reset_timeout_before_resume(self):
        await self.reset_before_recovery(True, timeout=True)

    async def test_main_reset_timeout_during_open_history(self):
        await self.reset_before_recovery(False, timeout=True, history=True)

    async def test_thread_reset_timeout_during_open_history(self):
        await self.reset_before_recovery(True, timeout=True, history=True)

    async def test_main_reopen_after_timeout_skips_old_history(self):
        await self.reset_before_recovery(False, timeout=True, history=True, reopen=True)

    async def test_thread_reopen_after_timeout_skips_old_history(self):
        await self.reset_before_recovery(True, timeout=True, history=True, reopen=True)

    async def live_before_busy(self, thread, *, settle=False, reuse=False):
        other, target, sid = await self.running_chat(thread)
        params = THREAD if thread else self.target
        old = await conversation(self.page, params)
        if reuse:
            self.gateway.push("approval.request", _approval("live"), sid=sid)
            await self.page.until(lambda _: "approval.request" in self.page.kinds())
            previous = target.asked["live"]
            self.page.events.clear()
        self.gateway.answers["session.resume"] = {
            "session_id": sid, "running": True, "execution_generation": 5, "revision": 9,
            "messages": [], "prompts": [_approval("settled"), _approval("live")] if settle else []}
        rpc = self.gateway.rpc
        entered, release = self.hold_reply("session.resume")
        resetting, finish = asyncio.Event(), asyncio.Event()

        async def delayed(method, **kw):
            if method == "session.mutate" and kw.get("operation") == "reset":
                resetting.set()
                await finish.wait()
            return await rpc(method, **kw)

        self.gateway.answers["session.mutate"] = GatewayRPCError("busy")
        async with asyncio.timeout(6), asyncio.TaskGroup() as tasks:
            self.gateway.push("session.replay_gap", {"replay_epoch": 2, "latest_seq": 101}, sid=sid)
            await entered.wait()
            self.gateway.rpc = delayed  # don't hold the reset's own revision read
            reset = tasks.create_task(other.req("chat.reset", bot="kami", **({"session": "tid"} if thread else {})))
            await resetting.wait()
            release.set()
            # The same gateway pump processes these frames only after resume returns.
            if settle:
                self.gateway.push("approval.settled", {"prompt_id": "settled"}, sid=sid)
            if reuse:
                self.gateway.push("approval.settled", {"prompt_id": "live"}, sid=sid)
                await self.page.until(lambda _: "prompt.expired" in self.page.kinds())
                self.assertNotIn("live", target.prompts)
                self.page.events.clear()
            self.gateway.push("approval.request", _approval("live"), sid=sid)
            await self.page.until(lambda events: any(e["event"] == "approval.request" and e["request_id"] == "live"
                                                     for e in events))
            self.assertFalse(reset.done())
            self.assertNotIn("chat.resync", self.page.kinds())
            self.assertEqual(set(target.prompts), {"stale", "live"})
            current = target.asked["live"]
            if reuse:
                self.assertIsNot(current, previous)
            finish.set()
        self.assertEqual(reset.result()["error"]["code"], "busy")
        await self.check_recovered(target, params, old)
        self.assertIs(target.asked["live"], current)

    async def test_main_live_approval_before_busy_reply(self):
        await self.live_before_busy(False)

    async def test_thread_live_approval_before_busy_reply(self):
        await self.live_before_busy(True)

    async def test_same_generation_reused_id_before_busy_reply(self):
        await self.live_before_busy(False, reuse=True)

    async def test_settled_snapshot_not_replayed_before_busy_reply(self):
        await self.live_before_busy(True, settle=True)

    async def stream_before_busy(self, thread, transition):
        other, target, sid = await self.running_chat(thread)
        old = await conversation(self.page, THREAD if thread else self.target)
        renewed = "renewed" if transition == "remap" else sid
        running = transition != "next"
        messages = [{"role": "user", "text": "go", "row_id": 4}]
        if not running:
            messages.append({"role": "assistant", "text": "done", "row_id": 5})
        self.gateway.answers["session.resume"] = {
            "session_id": renewed, "running": running, "execution_generation": 5, "revision": 9,
            "messages": messages, "pending": [{"status": "started", "admission_id": "first"}] if running else [],
            "prompts": [_approval("missed")] if transition == "end" else []}
        rpc = self.gateway.rpc
        entered, release = self.hold_reply("session.resume")
        resetting, finish = asyncio.Event(), asyncio.Event()

        async def delayed(method, **kw):
            if method == "session.mutate" and kw.get("operation") == "reset":
                resetting.set()
                await finish.wait()
            return await rpc(method, **kw)

        self.gateway.answers["session.mutate"] = GatewayRPCError("busy")
        async with asyncio.timeout(6), asyncio.TaskGroup() as tasks:
            self.gateway.push("session.replay_gap", sid=sid)
            await entered.wait()
            self.gateway.rpc = delayed
            reset = tasks.create_task(other.req("chat.reset", bot="kami", **({"session": "tid"} if thread else {})))
            await resetting.wait()
            release.set()
            generation = 6 if transition == "next" else 5
            if transition == "next":
                self.gateway.push("message.start", {"admission_id": "second"}, sid=renewed,
                                  execution_generation=generation, revision=10)
            if transition == "end":
                self.gateway.push("message.complete", {"text": "done", "persisted_turn": {"final_assistant_row_id": 5}},
                                  sid=renewed, execution_generation=generation, revision=10)
            else:
                self.gateway.push("approval.request", _approval("fresh", generation), sid=renewed,
                                  execution_generation=generation, revision=10)
            # A frame on the main stored id drains the same pump even if the new runtime was not routed.
            self.gateway.push("status.update", {"text": "drained"}, sid=self.conn.main_stored)
            await self.page.until(lambda events: any(e.get("text") == "drained" for e in events))
            self.assertFalse(reset.done())
            self.assertNotIn("chat.resync", self.page.kinds())
            before = (target.runtime_id if thread else target.main_id, target.in_turn, target.generation,
                      target.revision, set(target.prompts))
            finish.set()
        self.assertEqual(reset.result()["error"]["code"], "busy")
        params = THREAD if thread else {"bot": "kami", "session": renewed}
        self.assertFalse((await self.page.req(OP, **params, conversation=old, yolo=True))["ok"])
        self.assertFalse(self.gateway.find("config.set"))
        self.assertNotEqual(await conversation(self.page, params), old)
        active = transition != "end"
        expected = {"fresh"} if active else set()
        self.assertEqual((target.in_turn, target.generation, target.revision, set(target.prompts)),
                         (active, generation, 10, expected))
        self.assertEqual(before, (renewed, active, generation, 10, {"stale", "fresh"} if transition == "remap" else expected))
        self.assertEqual(target.gap_cut, transition == "remap")
        self.assertEqual(self.page.kinds().count("chat.resync"), 1)
        self.assertEqual([e["request_id"] for e in self.page.events if e["event"] == "prompt.expired"], ["stale"])
        self.assertEqual([e["request_id"] for e in self.page.events if e["event"] == "approval.request"], list(expected))
        turns = [k for k in self.page.kinds() if k in ("turn.start", "turn.end")]
        self.assertEqual(turns, {"next": ["turn.end", "turn.start"], "remap": [], "end": ["turn.end"]}[transition])

    async def test_main_next_turn_before_busy(self):
        await self.stream_before_busy(False, "next")

    async def test_thread_next_turn_before_busy(self):
        await self.stream_before_busy(True, "next")

    async def test_main_remap_before_busy(self):
        await self.stream_before_busy(False, "remap")

    async def test_thread_remap_before_busy(self):
        await self.stream_before_busy(True, "remap")

    async def test_main_turn_end_before_busy(self):
        await self.stream_before_busy(False, "end")

    async def test_thread_turn_end_before_busy(self):
        await self.stream_before_busy(True, "end")

    async def test_committed_reset_supersedes_gap(self):
        await self.reset_across_gap(False, "success")

    async def test_external_reset_supersedes_gap_before_busy_reply(self):
        await self.reset_across_gap(True, "external")

    async def test_replacement_drops_gap_before_busy_reply(self):
        await self.reset_across_gap(False, "replace")

    async def history_across_gap(self, thread, *, gap_first, timeout=True):
        other, target, sid = await self.running_chat(thread)
        params = THREAD if thread else self.target
        old = await conversation(self.page, params)
        self.gateway.answers["session.resume"] = {
            "session_id": sid, "running": True, "execution_generation": 5,
            "stored_session_id": "older", "messages": [], "prompts": [_approval("obsolete")]}
        rpc = self.gateway.rpc
        entered, release = self.hold_reply("session.resume")
        history, finish = self.hold_history(timeout=timeout)
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            gap = tasks.create_task(self.bridge._handle_replay_gap(self.conn, target if thread else None))
            await entered.wait()
            self.gateway.rpc = rpc
            self.gateway.answers["session.resume"] = {
                "session_id": sid, "running": True, "execution_generation": 5, "stored_session_id": "latest",
                "messages": [], "prompts": [_approval("settled"), _approval("live")]}
            opening = tasks.create_task(other.req("thread.open", bot="kami", thread="tid") if thread
                                        else other.req("chat.open", bot="kami"))
            await history.wait()
            await self.bridge._main_event(self.conn, "approval.settled", {}, {"prompt_id": "settled"},
                                          target if thread else None)
            if gap_first:
                release.set()
                await gap
                self.assertFalse(opening.done())
            finish.set()
            result = await opening
            if timeout:
                self.assertEqual(result["error"]["code"], "timeout")
            else:
                self.assertTrue(result["result"]["running"])
            release.set()
        self.assertEqual(target.stored_id if thread else target.main_stored, "latest")
        await self.check_recovered(target, params, old)

    async def test_main_history_timeout_before_gap_returns(self):
        await self.history_across_gap(False, gap_first=False)

    async def test_thread_history_timeout_before_gap_returns(self):
        await self.history_across_gap(True, gap_first=False)

    async def test_main_history_timeout_after_gap_returns(self):
        await self.history_across_gap(False, gap_first=True)

    async def test_thread_history_timeout_after_gap_returns(self):
        await self.history_across_gap(True, gap_first=True)

    async def test_successful_open_after_gap_does_not_repeat_prompts(self):
        await self.history_across_gap(True, gap_first=True, timeout=False)

    async def gap_during_open_history(self, thread, *, reset=False):
        other = await self.open(self.env)
        if thread:
            self.listed_thread()
            self.assertEqual(await self.threads(), ["tid"])
            self.assertNotIn("tid", self.conn.folders)
        sid = "rt-thread" if thread else MAIN_RUNTIME
        params = THREAD if thread else self.target

        def snapshot(text, pid):
            return {"session_id": sid, "stored_session_id": "stored", "running": True,
                    "execution_generation": 5, "prompts": [_approval(pid)],
                    "messages": [{"role": "user", "row_id": 1, "text": text}]}

        def opening(page):
            return page.req("thread.open", bot="kami", thread="tid") if thread else page.req("chat.open", bot="kami")

        self.gateway.calls.clear()
        self.gateway.answers["session.resume"] = snapshot("before", "obsolete")
        entered, release = self.hold_history()
        join = self.bridge._join_opening
        joined = asyncio.Event()

        async def joining(pending):
            joined.set()
            return await join(pending)

        self.bridge._join_opening = joining
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            first = tasks.create_task(opening(self.page))
            await entered.wait()
            old = await conversation(other, params)
            self.gateway.answers["session.resume"] = snapshot("gap", "live")
            self.gateway.push("session.replay_gap", sid=sid)
            await other.until(lambda _: "chat.resync" in other.kinds())
            self.assertFalse(first.done())
            follower = tasks.create_task(opening(other))
            await joined.wait()
            self.gateway.answers["session.resume"] = snapshot("latest", "live")
            if reset:
                self.gateway.push("session.updated", {"operation": "reset", "target_session_id": "fresh"}, sid=sid)
                await other.until(lambda _: "chat.reset" in other.kinds())
            release.set()
        replies = [first.result(), follower.result()]
        if reset:
            self.assertEqual([r.get("error", {}).get("code") for r in replies], ["lost", "lost"])
        else:
            self.assertTrue(all(r["ok"] for r in replies), replies)
            self.assertEqual([r["result"]["messages"][0]["text"] for r in replies], ["latest", "latest"])
        self.assertEqual(len(self.gateway.find("session.resume")), 2 if reset else 3)
        self.assertFalse(self.gateway.find("session.create") or self.gateway.find("session.mutate"))
        self.assertFalse(self.bridge._opening)
        self.assertFalse((await self.page.req(OP, **params, conversation=old, yolo=True))["ok"])
        self.assertFalse(self.gateway.find("config.set"))
        self.assertNotEqual(await conversation(self.page, params), old)
        target = self.conn.folders["tid"] if thread else self.conn
        self.assertEqual(set(target.prompts), set() if reset else {"live"})
        for page in (self.page, other):
            self.assertTrue((await page.req("bots.list"))["ok"])
            self.assertEqual(page.kinds().count("chat.resync"), 1)
            self.assertEqual([e["request_id"] for e in page.events if e["event"] == "approval.request"], ["live"])

    async def test_first_thread_open_recovers_gap_during_history(self):
        await self.gap_during_open_history(True)

    async def test_main_open_recovers_gap_during_history(self):
        await self.gap_during_open_history(False)

    async def test_first_thread_open_cannot_retry_across_reset(self):
        await self.gap_during_open_history(True, reset=True)

    async def test_main_open_cannot_retry_across_reset(self):
        await self.gap_during_open_history(False, reset=True)

    async def reopen_after_refused_archive(self, *, gap=False, history=False):
        other, chat, sid = await self.running_chat(True)
        old = await conversation(self.page, THREAD)
        sibling = await conversation(self.page, self.target)
        asked = chat.asked["stale"]
        self.gateway.calls.clear()
        self.gateway.answers["session.resume"] = {
            "session_id": sid, "stored_session_id": "stored", "running": True, "execution_generation": 5,
            "messages": [{"role": "user", "text": "m1", "row_id": 1}], "prompts": [_approval("obsolete")]}
        self.gateway.answers["session.interrupt"] = GatewayRPCError("busy")
        rpc, join = self.gateway.rpc, self.bridge._join_opening
        entered, release = self.hold_history() if history else self.hold_reply("session.resume")
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            first = tasks.create_task(self.open_thread())
            await entered.wait()
            previous, = self.bridge._opening.values()
            self.gateway.rpc = rpc
            self.gateway.answers["session.resume"] = {
                "session_id": sid, "stored_session_id": "stored", "running": True, "execution_generation": 5,
                "revision": 12, "messages": [{"role": "user", "text": "m2", "row_id": 2}],
                "prompts": [_approval("stale")]}
            if gap:
                self.gateway.push("session.replay_gap", sid=sid)
                await self.page.until(lambda _: "chat.resync" in self.page.kinds())
                self.page.events.clear()
            refused = await other.req("thread.remove", bot="kami", thread="tid")
            self.assertEqual(refused["error"]["code"], "busy")
            self.assertIs(chat.asked["stale"], asked)
            _, finish = self.hold_reply("session.resume")

            async def joining(pending):
                # Release only the read the follower actually joined, even on regression.
                (release if pending is previous else finish).set()
                return await join(pending)

            self.bridge._join_opening = joining
            replies = await asyncio.gather(self.open_thread(), self.open_thread())
            marker = await conversation(self.page, THREAD)
            release.set()
        self.assertEqual([r["result"]["messages"][0]["text"] if r["ok"] else r["error"]["code"] for r in replies],
                         ["m2", "m2"])
        self.assertEqual(first.result().get("error", {}).get("code"), "lost")
        self.assertEqual(self.gateway.find("session.resume").count({"session_id": "stored"}), 2 + int(gap))
        self.assertEqual((chat.revision, set(chat.prompts)), (12, {"stale"}))
        self.assertIs(chat.asked["stale"], asked)
        self.assertTrue((await self.page.req("bots.list"))["ok"])
        self.assertEqual([e["request_id"] for e in self.page.events if e["event"] == "approval.request"], ["stale"])
        self.assertNotIn("prompt.expired", self.page.kinds())
        self.assertFalse(self.gateway.find("approval.respond"))
        self.assertFalse(self.bridge._opening)
        self.assertEqual(await conversation(self.page, self.target), sibling)
        self.assertNotEqual(marker, old)
        self.assertEqual(await conversation(self.page, THREAD), marker)
        self.assertFalse((await self.page.req(OP, **THREAD, conversation=old, yolo=True))["ok"])
        self.assertFalse(self.gateway.find("config.set"))
        self.assertTrue((await self.page.req(OP, **THREAD, conversation=marker, yolo=True))["ok"])
        self.assertEqual(self.gateway.find("config.set"), [{"session_id": sid, "key": "yolo", "value": "1"}])

    async def test_refused_archive_reopens_before_old_resume_returns(self):
        await self.reopen_after_refused_archive()

    async def test_refused_archive_reopens_after_gap_during_old_resume(self):
        await self.reopen_after_refused_archive(gap=True)

    async def test_refused_archive_reopens_before_old_history_returns(self):
        await self.reopen_after_refused_archive(history=True)

    async def resume_during_archive(self, subscription, *, refused=False):
        other, chat, sid = await self.running_chat(True)
        chat.generation = 5
        chat.subscription_id = "original"
        self.gateway.calls.clear()
        self.gateway.answers["session.resume"] = {
            "session_id": sid, "stored_session_id": chat.stored_id, "subscription_id": subscription,
            "messages": [], "prompts": [_approval("obsolete")]}
        entered, release = self.hold_reply("session.resume")
        changing, finish = asyncio.Event(), asyncio.Event()
        rpc = self.gateway.rpc

        async def mutate(name, **params):
            if name == "session.mutate":
                changing.set()
                await finish.wait()
                if refused:
                    raise GatewayRPCError("busy")
            return await rpc(name, **params)

        self.gateway.rpc = mutate
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            opening = tasks.create_task(self.open_thread())
            await entered.wait()
            removal = tasks.create_task(other.req("thread.remove", bot="kami", thread="tid"))
            await changing.wait()
            release.set()
            self.assertFalse((await opening)["ok"])
            self.assertFalse(self.gateway.find("session.detach"))
            self.assertEqual(chat.subscription_id, "original")
            finish.set()
        self.assertNotIn("tid", self.conn.archiving_threads)
        self.assertNotIn("obsolete", chat.prompts)
        self.assertFalse(self.gateway.find("config.set"))
        if refused:
            self.assertEqual(removal.result()["error"]["code"], "busy")
            self.assertIs(self.conn.folders["tid"], chat)
            self.assertFalse(self.gateway.find("session.detach"))
        else:
            self.assertTrue(removal.result()["result"]["archived"])
            self.assertNotIn("tid", self.conn.folders)
            self.assertCountEqual(self.gateway.find("session.detach"), [
                {"session_id": sid, "subscription_id": sub, "end_reason": "omher_archive"}
                for sub in {"original", subscription}])

    async def test_archive_releases_subscription_from_retired_resume(self):
        await self.resume_during_archive("extra")

    async def test_archive_detaches_reused_subscription_once(self):
        await self.resume_during_archive("original")

    async def test_refused_mutation_keeps_live_subscription(self):
        await self.resume_during_archive("original", refused=True)

    async def test_committed_archive_still_detaches_late_first_resume(self):
        self.listed_thread()
        await self.threads()
        self.gateway.answers["session.resume"]["subscription_id"] = "unused"
        entered, release = self.hold_reply("session.resume")
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            opening = tasks.create_task(self.open_thread())
            await entered.wait()
            self.assertTrue((await self.page.req("thread.remove", bot="kami", thread="tid"))["ok"])
            release.set()
        self.assertFalse(opening.result()["ok"])
        self.assertNotIn("tid", self.conn.folders)
        self.assertEqual(self.gateway.find("session.detach"), [
            {"session_id": "rt-thread", "subscription_id": "unused", "end_reason": "omher_archive"}])

    async def test_external_archive_invalidates_open_thread_even_after_restore(self):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        old = await conversation(self.page, THREAD)
        self.gateway.sessions[0]["archived"] = True
        hidden = await self.threads()
        self.assertNotIn("tid", self.conn.threads)
        late = await self.page.req(OP, **THREAD, conversation=old, yolo=True)
        self.assertEqual(self.gateway.find("config.set"), [], late)
        self.assertEqual(late["error"]["code"], "not_found")
        self.assertEqual(hidden, [])
        self.assertEqual((await self.open_thread())["error"]["code"], "not_found")
        self.gateway.sessions[0]["archived"] = False
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        self.assertNotEqual(await conversation(self.page, THREAD), old)
        self.assertFalse((await self.page.req(OP, **THREAD, conversation=old, yolo=True))["ok"])
        self.assertEqual(self.gateway.find("config.set"), [])

    async def test_stored_alias_archive_during_probe_leaves_other_work_alone(self):
        self.listed_thread()
        await self.threads()
        self.assertTrue((await self.open_thread())["ok"])
        old = await conversation(self.page, THREAD)
        sibling = ob.FolderChat("other", "", "rt-other", "other", kind="thread")
        sibling.in_turn = True
        self.conn.folders["other"] = sibling
        other = {**THREAD, "session": "other"}
        marker = await conversation(self.page, other)
        self.gateway.sessions = []  # omission alone is not an archive
        self.assertCountEqual(await self.threads(), ["tid", "other"])
        self.assertEqual(await conversation(self.page, THREAD), old)
        entered, release = self.hold_reply("config.get", "yolo")
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            change = tasks.create_task(self.page.req(OP, **THREAD, conversation=old, yolo=True))
            await entered.wait()
            self.gateway.sessions = [{"id": "stored", "archived": 1}]
            visible = await self.threads()
            release.set()
        self.assertEqual(self.gateway.find("config.set"), [])
        self.assertEqual(change.result()["error"]["code"], "not_found")
        self.assertEqual(visible, ["other"])
        self.gateway.sessions = []
        self.assertEqual(await self.threads(), ["other"])
        self.assertFalse((await self.page.req(OP, **THREAD))["ok"])
        self.assertEqual(await conversation(self.page, other), marker)
        self.assertTrue(sibling.in_turn)
        self.assertFalse(self.gateway.find("session.interrupt"))
        self.assertFalse(self.gateway.find("session.detach"))
        self.gateway.sessions = [{"id": "stored", "archived": False}]
        self.assertCountEqual(await self.threads(), ["tid", "other"])
        self.assertNotEqual(await conversation(self.page, THREAD), old)

    async def test_older_list_cannot_clear_an_archive_seen_while_it_waited(self):
        self.listed_thread()
        await self.threads()
        self.assertTrue((await self.open_thread())["ok"])
        self.gateway.sessions[0]["archived"] = False
        rpc = self.gateway.rpc
        entered, release = self.hold_reply("session.list")
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            earlier = tasks.create_task(self.threads())
            await entered.wait()
            self.gateway.rpc = rpc
            self.gateway.sessions[0]["archived"] = True
            self.assertEqual(await self.threads(), [])
            release.set()
        self.assertEqual(earlier.result(), [])
        self.assertFalse((await self.page.req(OP, **THREAD))["ok"])

    async def test_first_resume_cannot_attach_an_archived_alias(self):
        self.listed_thread()
        await self.threads()
        entered, release = self.hold_reply("session.resume")
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            opening = tasks.create_task(self.open_thread())
            await entered.wait()
            self.gateway.sessions.append({"id": "stored", "archived": True})
            await self.threads()
            release.set()
        self.assertFalse(opening.result()["ok"], opening.result())
        self.assertNotIn("tid", self.conn.folders)
        self.assertEqual(await self.threads(), [])  # the resume proved which thread the archived alias names
        self.assertNotIn("tid", self.conn.threads)
        self.assertFalse((await self.page.req(OP, **THREAD))["ok"])
        self.assertFalse(self.gateway.find("session.detach"))

    async def test_gap_rejects_old_confirmation_before_resume_and_queued_reset(self):
        old = await conversation(self.page, self.target)
        self.gateway.answers["session.resume"] = {
            "session_id": MAIN_RUNTIME, "stored_session_id": "remapped", "messages": []}
        entered, release = self.hold_reply("session.resume")
        async with asyncio.timeout(5):
            self.gateway.push("session.replay_gap")
            await entered.wait()
            self.gateway.push("session.updated", {"operation": "reset", "target_session_id": "remapped"})
            pending = await self.page.req(OP, **self.target, conversation=old, yolo=True)
            read = await self.page.req(OP, **self.target)
            release.set()
            await self.page.until(lambda events: "chat.reset" in self.page.kinds())
        self.assertEqual(self.gateway.find("config.set"), [])
        self.assertEqual(pending["error"]["code"], "not_found")
        self.assertFalse(read["ok"])
        self.assertEqual(self.conn.main_stored, "remapped")
        self.assertNotEqual(await conversation(self.page, self.target), old)

    async def test_same_id_thread_gap_rejects_inflight_and_queued_reads_and_write(self):
        self.listed_thread()
        await self.threads()
        self.assertTrue((await self.open_thread())["ok"])
        old = await conversation(self.page, THREAD)
        sibling = await conversation(self.page, self.target)
        entered, release = self.hold_reply("config.get", "yolo")
        queued = asyncio.Event()

        async def request(**params):
            queued.set()
            try:
                return await self.bridge.op_approval_mode({**THREAD, **params}, self.ws)
            except ob.BridgeError as exc:
                return exc.code

        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            calls = [tasks.create_task(request())]
            await entered.wait()
            for params in ({}, {"conversation": old, "yolo": True}):
                queued.clear()
                calls.append(tasks.create_task(request(**params)))
                await queued.wait()
                self.assertFalse(calls[-1].done())
            self.gateway.push("session.replay_gap", sid="rt-thread")
            await self.page.until(lambda events: "chat.resync" in self.page.kinds())
            release.set()
        self.assertEqual([call.result() for call in calls], ["not_found"] * 3)
        self.assertFalse(self.gateway.find("config.set"))
        self.assertEqual(await conversation(self.page, self.target), sibling)
        fresh = await conversation(self.page, THREAD)
        self.assertNotEqual(old, fresh)
        self.assertTrue((await self.page.req(OP, **THREAD, conversation=fresh, yolo=True))["ok"])
        self.assertEqual(self.gateway.find("config.set"), [{"session_id": "rt-thread", "key": "yolo", "value": "1"}])

    async def test_failed_gap_requires_confirmed_reopen(self):
        old = await conversation(self.page, self.target)
        self.gateway.answers["session.resume"] = RuntimeError("lost snapshot")
        await self.bridge._handle_replay_gap(self.conn, None)
        self.assertFalse((await self.page.req(OP, **self.target, conversation=old, yolo=True))["ok"])
        self.assertFalse((await self.page.req(OP, **self.target))["ok"])
        del self.gateway.answers["session.resume"]
        self.assertTrue((await self.page.req("chat.open", bot="kami"))["ok"])
        self.assertNotEqual(old, await conversation(self.page, self.target))
        self.assertFalse(self.gateway.find("config.set"))

    async def test_cancelled_gap_does_not_block_thread_reopen_or_restore_intent(self):
        self.listed_thread()
        await self.threads()
        self.assertTrue((await self.open_thread())["ok"])
        old = await conversation(self.page, THREAD)
        entered, release = self.hold_reply("session.resume")
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            gap = tasks.create_task(self.bridge._handle_replay_gap(self.conn, self.conn.folders["tid"]))
            await entered.wait()
            gap.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await gap
            release.set()
        self.assertFalse((await self.page.req(OP, **THREAD))["ok"])
        self.assertTrue((await self.open_thread())["ok"])
        self.assertNotEqual(old, await conversation(self.page, THREAD))
        self.assertFalse((await self.page.req(OP, **THREAD, conversation=old, yolo=True))["ok"])
        self.assertFalse(self.gateway.find("config.set"))

    def hold_history(self, *, timeout=False):
        entered, release = asyncio.Event(), asyncio.Event()
        to_thread = asyncio.to_thread

        async def delayed(fn, *args, **kwargs):
            if fn is ob._chat_history and not entered.is_set():
                entered.set()
                await release.wait()
                if timeout:
                    raise TimeoutError("history timed out")
            return await to_thread(fn, *args, **kwargs)

        self.enterContext(patch.object(asyncio, "to_thread", delayed))
        return entered, release

    async def replace_gateway(self):
        await self.bridge._drop(self.conn, reason="test")
        self.conn.failed_msg = ""
        await self.bridge._conn("kami", endpoint="endpoint-kami")
        new = self.env.clients["kami"]
        self.assertIsNot(new, self.gateway)
        new.answers.update(self.gateway.answers)
        new.answers["session.resume"] = {**new.answers["session.resume"], "info": {"cwd": "new"}}
        new.sessions = self.gateway.sessions
        self.assertEqual(await self.threads(), ["tid"])
        new.calls.clear()
        return new

    async def test_replacement_during_first_thread_history_coalesces_only_same_attachment(self):
        self.listed_thread()
        await self.threads()
        entered, release = self.hold_history()
        joined = asyncio.Event()
        join = self.bridge._join_opening

        async def joining(pending):
            joined.set()
            return await join(pending)

        self.bridge._join_opening = joining
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            first = tasks.create_task(self.open_thread())
            await entered.wait()
            follower = tasks.create_task(self.open_thread())
            await joined.wait()
            self.assertIn("tid", self.conn.folders)
            marker = await conversation(self.page, THREAD)
            new = await self.replace_gateway()
            self.assertNotIn("tid", self.conn.folders)
            joined.clear()
            fresh = [tasks.create_task(self.open_thread()) for _ in range(2)]
            await joined.wait()
            release.set()
        self.assertEqual([r.result().get("error", {}).get("code") for r in (first, follower)], ["lost", "lost"])
        self.assertEqual([r.result()["result"]["cwd"] for r in fresh], ["new", "new"])
        self.assertEqual(new.find("session.resume"), [{"session_id": "tid"}])
        self.assertEqual(len(new.find("process.list")), 1)
        self.assertFalse((await self.page.req(OP, **THREAD, conversation=marker, yolo=True))["ok"])
        self.assertNotEqual(marker, await conversation(self.page, THREAD))
        self.assertFalse(new.find("config.set"))
        self.assertFalse(self.bridge._opening)

    async def test_obsolete_first_resume_cannot_install_or_detach_on_replacement(self):
        self.listed_thread()
        await self.threads()
        entered, release = asyncio.Event(), asyncio.Event()
        read = self.bridge._read_call

        async def delayed(conn, method, **params):
            result = await read(conn, method, **params)
            if method == "session.resume" and not entered.is_set():
                entered.set()
                await release.wait()
            return result

        self.bridge._read_call = delayed
        self.gateway.answers["session.resume"]["subscription_id"] = "obsolete"
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            first = tasks.create_task(self.open_thread())
            await entered.wait()
            new = await self.replace_gateway()
            release.set()
        self.assertEqual(first.result().get("error", {}).get("code"), "lost")
        self.assertNotIn("tid", self.conn.folders)
        self.assertEqual(new.calls, [])
        self.assertEqual((await self.open_thread())["result"]["cwd"], "new")
        self.assertTrue(await conversation(self.page, THREAD))

    async def test_external_archive_during_thread_history_rejects_pending_open(self):
        self.listed_thread()
        await self.threads()
        entered, release = self.hold_history()
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            first = tasks.create_task(self.open_thread())
            await entered.wait()
            self.gateway.sessions = [{"session_id": "rt-thread", "archived": True}]
            self.assertEqual(await self.threads(), [])
            release.set()
        self.assertEqual(first.result().get("error", {}).get("code"), "not_found")
        self.assertFalse((await self.page.req(OP, **THREAD))["ok"])

    def saved_main_hints(self):
        profile = Path(self.conn.bot["path"])
        home = self.env.home / "omh"
        self.enterContext(patch.dict("os.environ", {"OMH_HOME": str(home)}))
        (profile / "config.yaml").write_text("plugins:\n  entries:\n    omh:\n      settings:\n        persistent_mode: natural\n")
        saved = ob.persistent_contract().state_path(home, profile, self.conn.main_stored)
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text("{}")  # the reopen hint checks presence, not controller contents
        return saved

    async def test_main_existing_only_hints_after_two_gaps_during_open(self):
        saved = self.saved_main_hints()
        self.gateway.calls.clear()
        self.gateway.answers["session.resume"] = {
            "session_id": MAIN_RUNTIME, "stored_session_id": self.conn.main_stored, "running": True, "messages": []}
        entered, release = self.hold_history()
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            first = tasks.create_task(self.page.req("chat.open", bot="kami"))
            await entered.wait()
            self.gateway.push("session.replay_gap")
            await self.page.until(lambda _: "chat.resync" in self.page.kinds())
            retry, finish = self.hold_history()
            release.set()
            await retry.wait()
            self.gateway.answers["session.resume"]["messages"] = [{"role": "user", "row_id": 1, "text": "latest"}]
            self.gateway.push("session.replay_gap")
            await self.page.until(lambda _: self.page.kinds().count("chat.resync") == 2)
            finish.set()
        self.assertEqual(first.result()["error"]["code"], "lost")
        result = (await self.page.req("chat.open", bot="kami", existing_only=True))["result"]
        self.assertEqual([m["text"] for m in result["messages"]], ["latest"])
        self.assertEqual([method for method, _ in self.gateway.calls],
                         ["session.list", "session.resume", "session.resume", "session.resume", "session.resume",
                          "session.list", "session.resume"])
        self.assertIsNone(self.conn.persistent)
        self.assertEqual(saved.read_text(), "{}")
        self.assertEqual((result.get("persistent"), result.get("persistent_natural")), (True, True))

    async def test_main_existing_only_hints_follow_current_stored_chat_and_policy(self):
        self.saved_main_hints()
        full = (await self.page.req("chat.open", bot="kami"))["result"]
        self.assertTrue(full["persistent"] and full["persistent_natural"])
        self.gateway.answers["session.resume"] = {"session_id": MAIN_RUNTIME, "stored_session_id": "other", "messages": []}
        changed = (await self.page.req("chat.open", bot="kami", existing_only=True))["result"]
        self.assertNotIn("persistent", changed)
        self.assertTrue(changed.get("persistent_natural"))
        del self.gateway.answers["session.resume"]
        (Path(self.conn.bot["path"]) / "config.yaml").write_text("")
        restored = (await self.page.req("chat.open", bot="kami", existing_only=True))["result"]
        self.assertTrue(restored.get("persistent"))
        self.assertNotIn("persistent_natural", restored)
        self.assertFalse(self.gateway.find("session.create") or self.gateway.find("session.mutate") or self.gateway.find("config.set"))

    async def test_main_existing_only_hints_are_private_when_phone_and_desktop_share_open(self):
        from test_bridge import Session, connect

        self.saved_main_hints()
        ws = await connect(self.env.url(), proxy=None, additional_headers={"x-omher-client": "phone"})
        self.addAsyncCleanup(ws.close)
        phone = Session(ws)
        self.addCleanup(phone.task.cancel)
        for leader, follower in ((self.page, phone), (phone, self.page)):
            with self.subTest(phone_first=leader is phone):
                self.gateway.calls.clear()
                entered, release = self.hold_history()
                joined = asyncio.Event()
                join = self.bridge._join_opening

                async def joining(pending):
                    joined.set()
                    return await join(pending)

                with patch.object(self.bridge, "_join_opening", joining):
                    async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
                        reads = {leader: tasks.create_task(leader.req("chat.open", bot="kami"))}
                        await entered.wait()
                        reads[follower] = tasks.create_task(follower.req("chat.open", bot="kami", existing_only=True))
                        await joined.wait()
                        release.set()
                self.assertEqual(len(self.gateway.find("session.resume")), 1)
                desktop = reads[self.page].result()["result"]
                mobile = reads[phone].result()["result"]
                self.assertTrue(desktop["persistent"] and desktop["persistent_natural"])
                self.assertNotIn("persistent", mobile)
                self.assertNotIn("persistent_natural", mobile)

    async def test_main_existing_only_hints_do_not_follow_a_controller_across_gap_remap(self):
        from test_bridge import goal_control

        self.enterContext(patch.dict("os.environ", {"OMH_HOME": str(self.env.home / "omh")}))
        self.gateway.answers["session.control.read"] = goal_control(None)
        armed = await self.page.req("chat.persistent", **self.target, action="input", text="/persistent start")
        self.assertEqual(armed["result"]["state"], "armed")
        self.gateway.calls.clear()
        self.assertTrue((await self.page.req("chat.open", bot="kami"))["result"]["persistent"])
        self.gateway.answers["session.resume"] = {"session_id": MAIN_RUNTIME, "stored_session_id": "new", "messages": []}
        self.gateway.push("session.replay_gap")
        await self.page.until(lambda _: "chat.resync" in self.page.kinds())
        self.assertNotIn("persistent", (await self.page.req("chat.open", bot="kami", existing_only=True))["result"])
        self.assertNotIn("persistent", (await self.page.req("chat.open", bot="kami"))["result"])
        self.assertFalse(self.gateway.find("session.control.read") or self.gateway.find("prompt.submit"))

    async def test_main_existing_only_hints_do_not_cross_peer_or_read_only_boundary(self):
        self.saved_main_hints()
        self.bridge.local_desktop = False
        server = (await self.page.req("chat.open", bot="kami", existing_only=True))["result"]
        self.assertNotIn("persistent", server)
        self.assertNotIn("persistent_natural", server)
        self.bridge.local_desktop = True
        self.bridge.read_only = True
        denied = await self.page.req("chat.open", bot="kami", existing_only=True)
        self.assertEqual(denied["error"]["code"], "real_home_guarded")
        self.bridge.read_only = False
        link = self.bridge.peers["other"] = ob.PeerLink("other", "Other", "host", "ws://127.0.0.1:1/")
        link.rows = [{"name": "kami"}]
        remote = {"session_id": "peer", "messages": [], "persistent": True, "persistent_natural": True}
        with patch.object(link, "call", return_value=remote):
            peer = await self.page.req("chat.open", bot="other:kami", existing_only=True)
        self.assertEqual(peer["result"], {"session_id": "peer", "messages": []})

    async def paused_list(self, tasks, *rows):
        # Hold both independent snapshots, not just the first half of a live/stored pair.
        entered, release = asyncio.Event(), asyncio.Event()
        scopes = set()
        rpc = self.gateway.rpc

        async def delayed(name, **params):
            result = await rpc(name, **params)
            if name == "session.list":
                scopes.add(params.get("scope", "live"))
                if scopes == {"live", "stored"}:
                    entered.set()
                await release.wait()
            return result

        self.gateway.sessions = list(rows)
        with patch.object(self.gateway, "rpc", delayed):
            listing = tasks.create_task(self.threads())
            await entered.wait()
        return listing, release

    async def test_nested_archive_replies_cannot_retire_a_newer_restored_marker(self):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        original = await conversation(self.page, THREAD)
        self.gateway.sessions = [{"id": "tid", "archived": True}]
        self.assertEqual(await self.threads(), [])
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            first, release_first = await self.paused_list(tasks, {"id": "stored", "archived": 1})
            second, release_second = await self.paused_list(tasks, {"session_id": "rt-thread", "archived": True})
            self.gateway.sessions = [{"id": "tid", "archived": False}]
            self.assertEqual(await self.threads(), ["tid"])
            fresh = await conversation(self.page, THREAD)
            self.assertNotEqual(fresh, original)
            for listing, release in ((second, release_second), (first, release_first)):
                release.set()
                self.assertEqual(await listing, ["tid"])
                self.assertEqual(await conversation(self.page, THREAD), fresh)
        stale = await self.page.req(OP, **THREAD, conversation=original, yolo=True)
        self.assertEqual(stale["error"]["code"], "not_found")
        self.assertFalse(self.gateway.find("config.set"))
        self.assertTrue((await self.page.req(OP, **THREAD, conversation=fresh, yolo=True))["ok"])
        self.assertEqual(self.gateway.find("config.set"), [{"key": "yolo", "session_id": "rt-thread", "value": "1"}])

    async def test_overlapping_restore_after_archive_wins_in_request_order(self):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        marker = await conversation(self.page, THREAD)
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            archive, hide = await self.paused_list(tasks, {"id": "tid", "archived": True})
            restore, show = await self.paused_list(tasks, {"id": "stored", "archived": False})
            hide.set()
            self.assertEqual(await archive, [])
            self.assertEqual((await self.open_thread())["error"]["code"], "not_found")
            show.set()
        self.assertEqual(restore.result(), ["tid"])
        self.assertNotEqual(await conversation(self.page, THREAD), marker)
        self.assertFalse(self.gateway.find("config.set"))

    async def test_failed_and_partial_sibling_lists_do_not_cancel_a_restore(self):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        self.gateway.sessions = [{"id": "tid", "archived": True}]
        self.assertEqual(await self.threads(), [])
        self.conn.folders["other"] = ob.FolderChat("other", "", "rt-other", "other", kind="thread")
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            restore, show = await self.paused_list(tasks, {"id": "tid", "archived": 0})
            self.gateway.answers["session.list"] = GatewayRPCError("busy")
            self.assertFalse((await self.page.req("thread.list", bot="kami"))["ok"])
            self.gateway.answers["session.list"] = lambda p: (
                GatewayRPCError("unsupported") if p.get("scope") else {"sessions": [{"id": "other", "archived": 1}]})
            self.assertEqual(await self.threads(), [])
            show.set()
        self.assertEqual(restore.result(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        denied = await self.page.req(OP, **{**THREAD, "session": "other"})
        self.assertEqual(denied["error"]["code"], "not_found")
        self.assertFalse(self.gateway.find("config.set"))

    async def test_late_list_cannot_reintroduce_a_removed_thread(self):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        old = await conversation(self.page, THREAD)
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            earlier, release = await self.paused_list(tasks, {"id": "tid", "archived": False})
            self.assertTrue((await self.page.req("thread.remove", bot="kami", thread="tid"))["ok"])
            release.set()
        self.assertEqual(earlier.result(), [])
        self.assertEqual((await self.open_thread())["error"]["code"], "not_found")
        self.assertEqual(await self.threads(), ["tid"])  # a subsequent explicit restore still works
        self.assertTrue((await self.open_thread())["ok"])
        self.assertNotEqual(await conversation(self.page, THREAD), old)
        self.assertFalse(self.gateway.find("config.set"))

    async def test_late_active_list_cannot_mark_a_newer_idle_row_running(self):
        self.listed_thread()
        self.gateway.sessions[0]["archived"] = False
        entered, release = asyncio.Event(), asyncio.Event()
        rpc = self.gateway.rpc

        async def delayed(name, **params):
            if name == "session.active_list":
                entered.set()
                await release.wait()
                return {"sessions": [{"session_key": "tid", "status": "working"}]}
            return await rpc(name, **params)

        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            with patch.object(self.gateway, "rpc", delayed):
                tasks.create_task(self.threads())
                await entered.wait()
            self.gateway.answers["session.active_list"] = {"sessions": []}
            self.assertEqual(await self.threads(), ["tid"])
            self.assertFalse(self.conn.threads["tid"].get("running"))
            release.set()
        self.assertFalse(self.conn.threads["tid"].get("running"))

    async def test_late_background_count_cannot_replace_newer_idle_state(self):
        self.listed_thread()
        self.gateway.sessions[0]["archived"] = False
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        entered, release = asyncio.Event(), asyncio.Event()

        async def delayed(conn, runtime):
            if entered.is_set():
                return 0
            entered.set()
            await release.wait()
            return 2

        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            with patch.object(self.bridge, "_session_bg_waiting", delayed):
                tasks.create_task(self.threads())
                await entered.wait()
                self.assertEqual(await self.threads(), ["tid"])
                release.set()
        self.assertEqual(self.conn.folders["tid"].bg_waiting, 0)

    async def test_live_archive_then_stored_restore_without_runtime(self):
        self.listed_thread()
        self.gateway.answers["session.resume"]["stored_session_id"] = "tid"
        live = [{"id": "tid", "session_id": "rt-thread", "archived": True}]
        stored = [{"id": "tid", "archived": 0}]
        self.gateway.answers["session.list"] = lambda p: {"sessions": stored if p.get("scope") else live}
        self.assertEqual(await self.threads(), [])  # a positive archive wins within one scan
        stored.clear()
        live[0].pop("archived")
        self.assertEqual(await self.threads(), [])  # omission is not an explicit restore
        live.clear()
        stored.append({"id": "tid", "archived": False})
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        self.assertTrue(await conversation(self.page, THREAD))
        self.assertFalse(self.gateway.find("config.set"))

    async def test_delayed_archive_by_previously_listed_runtime_loses_to_stored_restore(self):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            old, release = await self.paused_list(tasks, {"id": "rt-thread", "archived": 1})
            self.gateway.sessions = [{"id": "tid", "archived": 0}]
            self.assertEqual(await self.threads(), ["tid"])
            release.set()
        self.assertEqual(old.result(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])

    async def first_archived_resume(self):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        other = await self.open(self.env)
        entered, release = self.hold_reply("session.resume")
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            opening = tasks.create_task(self.open_thread())
            await entered.wait()
            self.gateway.sessions.append({"id": "stored", "archived": 1})
            self.assertTrue((await other.req("thread.list", bot="kami"))["ok"])
            release.set()
        self.assertNotIn("tid", self.conn.folders)
        self.assertEqual(await self.threads(), [])
        return opening.result()["error"]

    async def test_first_resume_alias_can_be_restored_by_stored_id_alone(self):
        await self.first_archived_resume()
        self.gateway.sessions[1]["archived"] = False
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        self.assertFalse(self.gateway.find("config.set"))

    async def test_first_resume_alias_can_be_restored_by_thread_id_alone(self):
        await self.first_archived_resume()
        self.gateway.sessions[0]["archived"] = False
        self.assertEqual(await self.threads(), [])  # the stored alias still says archived
        self.gateway.sessions.pop()
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        self.assertFalse(self.gateway.find("config.set"))

    async def test_shared_runtime_does_not_restore_or_archive_a_sibling(self):
        self.listed_thread()
        self.conn.thread_ids.add("other")
        self.gateway.sessions[0]["archived"] = True
        self.gateway.sessions.append({"id": "other", "session_id": "rt-thread", "archived": False})
        self.assertEqual(await self.threads(), ["other"])
        self.gateway.sessions[0].pop("archived")
        self.assertEqual(await self.threads(), ["other"])
        self.assertEqual((await self.open_thread())["error"]["code"], "not_found")
        self.assertFalse(self.gateway.find("config.set"))

    async def restore_during_cleanup(self, *, reconnect=False, finish_first=False):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        old = await conversation(self.page, THREAD)
        entered, release = asyncio.Event(), asyncio.Event()
        to_thread = asyncio.to_thread

        async def delayed(fn, *args, **kwargs):
            if fn is ob._update_approvals:
                entered.set()
                await release.wait()
            return await to_thread(fn, *args, **kwargs)

        async with asyncio.timeout(6), asyncio.TaskGroup() as tasks:
            with patch.object(asyncio, "to_thread", delayed):
                removing = tasks.create_task(self.page.req("thread.remove", bot="kami", thread="tid"))
                await entered.wait()
                self.assertEqual(self.gateway.find("session.mutate")[-1]["operation"], "archive")
                if reconnect:
                    await self.bridge._drop(self.conn, reason="test")
                    self.conn.failed_msg = ""
                    await self.bridge._conn("kami", endpoint="endpoint-kami")
                    new = self.env.clients["kami"]
                    self.assertIsNot(new, self.gateway)
                    new.answers.update(self.gateway.answers)
                    self.gateway = new
                listing, show = await self.paused_list(tasks, {"id": "tid", "archived": False})
                if finish_first:
                    show.set()
                    self.assertEqual(await listing, ["tid"])
                    early = await self.open_thread()
                release.set()
                self.assertTrue((await removing)["ok"])
                show.set()
        self.assertEqual(listing.result(), ["tid"])
        if finish_first:
            self.assertTrue(early["ok"], early)
        self.assertTrue((await self.open_thread())["ok"])
        self.assertNotEqual(await conversation(self.page, THREAD), old)
        self.assertFalse(self.gateway.find("config.set"))
        self.assertFalse(self.conn.thread_lists or self.conn.archiving_threads)

    async def test_restore_started_after_commit_survives_cleanup(self):
        await self.restore_during_cleanup()

    async def test_restore_completed_after_commit_survives_cleanup(self):
        await self.restore_during_cleanup(finish_first=True)

    async def test_reconnected_restore_started_after_commit_survives_cleanup(self):
        await self.restore_during_cleanup(reconnect=True)

    async def test_reconnected_restore_completed_after_commit_survives_cleanup(self):
        await self.restore_during_cleanup(reconnect=True, finish_first=True)

    async def test_precommit_snapshot_cannot_resurrect_a_removed_thread(self):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        entered, release = self.hold_reply("session.mutate")
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            removal = tasks.create_task(self.page.req("thread.remove", bot="kami", thread="tid"))
            await entered.wait()
            stale, show = await self.paused_list(tasks, {"id": "tid", "archived": 0})
            release.set()
            self.assertTrue((await removal)["ok"])
            show.set()
        self.assertEqual(stale.result(), [])
        self.gateway.sessions = [{"id": "tid", "session_id": "rt-thread"}]
        self.assertEqual(await self.threads(), [])  # still no explicit restore
        self.assertNotIn("thread_archived", (await self.open_thread())["error"])

    async def test_only_desktop_open_gets_archive_hint_on_shared_resume(self):
        from test_bridge import Session, connect

        ws = await connect(self.env.url(), proxy=None, additional_headers={"x-omher-client": "phone"})
        self.addAsyncCleanup(ws.close)
        phone = Session(ws)
        self.addCleanup(phone.task.cancel)
        self.listed_thread()
        self.gateway.answers["session.active_list"] = {"sessions": [{"session_key": "tid", "status": "working"}]}
        self.assertEqual(await self.threads(), ["tid"])
        self.gateway.calls.clear()
        entered, release = self.hold_reply("session.resume")
        join = self.bridge._join_opening
        joined = asyncio.Event()

        async def joining(pending):
            joined.set()
            return await join(pending)

        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            with patch.object(self.bridge, "_join_opening", joining):
                mobile = tasks.create_task(phone.req("thread.open", bot="kami", thread="tid"))
                await entered.wait()
                desktop = tasks.create_task(self.open_thread())
                await joined.wait()
                joined.clear()
                removal = tasks.create_task(self.page.req("thread.remove", bot="kami", thread="tid"))
                await joined.wait()
                self.gateway.sessions.append({"id": "stored", "archived": 1})
                await self.threads()
                release.set()
        plain = {"code": "not_found", "message": "no such thread"}
        self.assertEqual(mobile.result()["error"], plain)
        self.assertEqual(removal.result()["error"], plain)
        self.assertEqual((await self.open_thread())["error"], plain)  # refused before resume
        self.assertEqual(self.gateway.find("session.resume"), [{"session_id": "tid"}])
        self.assertFalse(self.gateway.find("session.mutate") or self.gateway.find("config.set"))
        self.assertEqual(desktop.result()["error"], {**plain, "thread_archived": True})
        self.assertIs(desktop.result()["error"]["thread_archived"], True)

    async def test_unrelated_not_found_and_non_desktop_omit_archive_hint(self):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        with patch.dict(self.gateway.answers, {"session.resume": GatewayRPCError("not_found")}):
            error = (await self.open_thread())["error"]
            self.assertEqual(error["code"], "not_found")
            self.assertNotIn("thread_archived", error)
        self.bridge.local_desktop = False
        self.assertEqual(await self.first_archived_resume(), {"code": "not_found", "message": "no such thread"})
        self.bridge.local_desktop = True
        link = self.bridge.peers["other"] = ob.PeerLink("other", "Other", "host", "ws://127.0.0.1:1/")
        link.rows = [{"name": "kami"}]
        link.threads["kami"] = {"tid"}
        with patch.object(link, "call", side_effect=ob.BridgeError("not_found", "no such thread")) as forwarded:
            peer = await self.page.req("thread.open", bot="other:kami", thread="tid")
        forwarded.assert_awaited_once()
        self.assertEqual(peer["error"], {"code": "not_found", "message": "no such thread"})

    async def test_archive_confirmed_during_open_history_has_desktop_hint(self):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        entered, release = self.hold_history()
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            opening = tasks.create_task(self.open_thread())
            await entered.wait()
            self.gateway.sessions = [{"id": "stored", "archived": True}]
            self.assertEqual(await self.threads(), [])
            release.set()
        self.assertEqual(opening.result()["error"], {
            "code": "not_found", "message": "no such thread", "thread_archived": True})

    async def test_archive_binding_survives_a_conflicting_live_row_until_explicit_restore(self):
        await self.first_archived_resume()
        self.gateway.sessions[0].update(stored_session_id="tid", archived=False)
        self.assertEqual(await self.threads(), [])
        for field in ("stored_session_id", "resolved_id", "session_id", "id"):
            with self.subTest(field=field):
                self.gateway.sessions = [{field: "stored", "archived": 0}]
                self.assertEqual(await self.threads(), ["tid"])
                self.gateway.sessions = [{field: "stored", "archived": 1}]
                self.assertEqual(await self.threads(), [])
        self.assertFalse(self.gateway.find("config.set"))

    async def test_unrecorded_runtime_row_is_not_a_thread_admission(self):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        self.gateway.sessions = []
        self.assertEqual(await self.threads(), [])
        self.gateway.sessions = [{"id": "rt-thread", "title": "Unrelated"}]
        self.assertEqual(await self.threads(), [])
        self.assertEqual((await self.open_thread())["error"]["code"], "not_found")

    async def test_reopen_discovers_archived_remap_without_installing_it(self):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        old = await conversation(self.page, THREAD)
        self.gateway.answers["session.resume"]["stored_session_id"] = "remapped"
        self.gateway.sessions.append({"id": "remapped", "archived": True})
        await self.threads()
        self.assertIs((await self.open_thread())["error"]["thread_archived"], True)
        self.assertEqual(self.conn.folders["tid"].stored_id, "stored")
        self.gateway.sessions[1]["archived"] = False
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        self.assertNotEqual(old, await conversation(self.page, THREAD))
        self.assertFalse(self.gateway.find("config.set"))

    async def test_archive_conflict_on_old_attachment_cannot_retry_on_replacement(self):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        entered, release = asyncio.Event(), asyncio.Event()
        rpc = self.gateway.rpc

        async def delayed(method, **params):
            if method == "session.mutate":
                entered.set()
                await release.wait()
                refusal = GatewayRPCError("revision_conflict")
                refusal.data = {"revision": 5}
                raise refusal
            return await rpc(method, **params)

        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            with patch.object(self.gateway, "rpc", delayed):
                removing = tasks.create_task(self.page.req("thread.remove", bot="kami", thread="tid"))
                await entered.wait()
                new = await self.replace_gateway()
                self.assertTrue((await self.open_thread())["ok"])
                fresh = await conversation(self.page, THREAD)
                release.set()
        self.assertEqual(removing.result()["error"]["code"], "lost")
        self.assertFalse(new.find("session.mutate") or new.find("session.archive") or new.find("session.detach"))
        self.assertEqual(await conversation(self.page, THREAD), fresh)

    async def test_multi_id_report_can_identify_the_attached_stored_session(self):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        old = await conversation(self.page, THREAD)
        self.gateway.sessions = [{"id": "db-row", "stored_session_id": "stored", "archived": True}]
        self.assertEqual(await self.threads(), [])
        self.assertFalse((await self.page.req(OP, **THREAD, conversation=old, yolo=True))["ok"])
        self.gateway.sessions[0]["archived"] = False
        self.assertEqual(await self.threads(), ["tid"])
        self.assertNotEqual(old, await conversation(self.page, THREAD))
        self.assertFalse(self.gateway.find("config.set"))

    async def test_first_resume_matches_secondary_id_of_unbound_archive_report(self):
        self.listed_thread()
        self.gateway.sessions = [{"id": "tid"}, {"id": "db-row", "session_id": "rt-thread", "archived": True}]
        self.assertEqual(await self.threads(), ["tid"])
        self.assertIs((await self.open_thread())["error"]["thread_archived"], True)
        self.gateway.sessions = [{"id": "tid", "archived": False}]
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        self.assertFalse(self.gateway.find("config.set"))

    async def test_foreign_row_reusing_runtime_cannot_restore_an_archived_thread(self):
        self.listed_thread()
        self.gateway.sessions[0]["archived"] = True
        self.assertEqual(await self.threads(), [])
        self.gateway.sessions[0].pop("archived")
        self.gateway.sessions.append({"id": "foreign", "session_id": "rt-thread", "archived": False})
        self.assertEqual(await self.threads(), [])
        self.assertFalse((await self.open_thread())["ok"])
        self.gateway.sessions = [{"id": "tid", "archived": False}]
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])

    async def test_secondary_stored_id_restores_the_rejected_first_resume(self):
        await self.first_archived_resume()
        self.gateway.sessions = [{"id": "db-row", "stored_session_id": "stored", "archived": False}]
        self.assertEqual(await self.threads(), ["tid"])
        self.assertEqual(await self.threads(), ["tid"])
        self.assertFalse((await self.page.req("thread.open", bot="kami", thread="db-row"))["ok"])
        self.assertTrue((await self.open_thread())["ok"])
        self.assertFalse(self.gateway.find("config.set"))

    async def test_secondary_stored_id_restores_only_after_local_archive(self):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        old = await conversation(self.page, THREAD)
        row = {"id": "db-row", "stored_session_id": "stored", "archived": 0}
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            stale, release = await self.paused_list(tasks, row)
            self.assertTrue((await self.page.req("thread.remove", bot="kami", thread="tid"))["ok"])
            release.set()
        self.assertEqual(stale.result(), [])
        self.assertFalse((await self.open_thread())["ok"])
        self.gateway.sessions = [{"id": "foreign", "session_id": "rt-thread", "archived": False}]
        self.assertEqual(await self.threads(), [])
        self.gateway.answers["session.list"] = lambda p: {"sessions": [row] if p.get("scope") else []}
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        self.assertNotEqual(old, await conversation(self.page, THREAD))
        self.assertFalse((await self.page.req(OP, **THREAD, conversation=old, yolo=True))["ok"])
        self.assertFalse(self.gateway.find("config.set"))

    async def test_only_a_complete_saved_listing_can_imply_restore(self):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        saved = {"id": "tid", "message_count": 1, "title": "omher · Saved"}
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            stale, release = await self.paused_list(tasks, saved)
            self.assertTrue((await self.page.req("thread.remove", bot="kami", thread="tid"))["ok"])
            release.set()
        self.assertEqual(stale.result(), [])
        for live, stored in [([saved], {}), ([], {"sessions": [saved], "next_cursor": "loop"}),
                             ([], {"sessions": [{**saved, "message_count": 0}]}),
                             ([], {"sessions": [{**saved, "hidden": 1}]}),
                             ([], {"sessions": [{**saved, "archived": None}]}),
                             ([{"id": "tid", "archived": 1}], {"sessions": [saved]}),
                             ([], {"sessions": [{**saved, "id": "unrecorded"}]})]:
            with self.subTest(live=live, stored=stored):
                self.gateway.answers["session.list"] = lambda p, s=stored, live_rows=live: (
                    s if p.get("scope") else {"sessions": live_rows})
                self.assertEqual(await self.threads(), [])
                self.assertFalse((await self.open_thread())["ok"])
        self.gateway.answers["session.list"] = lambda p: {"sessions": [saved] if p.get("scope") else []}
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])

    async def test_saved_thread_reappears_without_an_archive_field(self):
        from test_threads import ThreadEnv, ok

        async with self.connected(ThreadEnv()) as (env, page):
            ok(await page.req("chat.open", bot="kami"))
            tid = ok(await page.req("thread.create", bot="kami", title="Topic"))["thread"]
            ok(await page.req("chat.send", bot="kami", session=tid, text="Save this"))
            ok(await page.req("thread.remove", bot="kami", thread=tid))
            self.assertTrue(env.store.rows[tid]["archived"])
            self.assertEqual(ok(await page.req("thread.list", bot="kami"))["threads"], [])
            env.store.rows[tid]["archived"] = False
            rows = ok(await page.req("thread.list", bot="kami"))["threads"]
            self.assertEqual([r["thread"] for r in rows], [tid])
            ok(await page.req("thread.open", bot="kami", thread=tid))
            self.assertFalse(env.clients["kami"].find("config.set"))

    async def test_renamed_record_requires_visible_active_database_row_to_restore(self):
        import sqlite3
        from contextlib import closing

        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.page.req("thread.remove", bot="kami", thread="tid"))["ok"])
        self.gateway.sessions = []
        with closing(sqlite3.connect(self.conn.bot["path"] / "state.db")) as db:
            db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, archived INT, hidden INT)")
            db.execute("INSERT INTO sessions VALUES ('other', 'omher · Unrecorded', 0, 0)")
            for flags in ((1, 0), (0, 1), (None, 0), (0, None)):
                db.execute("INSERT OR REPLACE INTO sessions VALUES ('tid', 'Renamed', ?, ?)", flags)
                db.commit()
                self.assertEqual(await self.threads(), [])
                self.assertFalse((await self.open_thread())["ok"])
            db.execute("UPDATE sessions SET archived=0, hidden=0 WHERE id='tid'")
            db.commit()
            self.gateway.sessions = [{"id": "tid", "archived": True}]
            self.assertEqual(await self.threads(), [])
            self.gateway.sessions = []
            rows = (await self.page.req("thread.list", bot="kami"))["result"]["threads"]
            self.assertEqual([(r["thread"], r["title"]) for r in rows], [("tid", "Renamed")])
            self.assertEqual(await self.threads(), ["tid"])
            self.assertTrue((await self.open_thread())["ok"])
            self.assertFalse(self.gateway.find("config.set"))

    async def test_another_saved_session_reusing_the_runtime_is_not_a_restore(self):
        await self.first_archived_resume()
        for field in ("stored_session_id", "resolved_id"):
            with self.subTest(field=field):
                self.gateway.sessions = [{field: "foreign", "session_id": "rt-thread", "archived": 0}]
                self.assertEqual(await self.threads(), [])
                self.assertFalse((await self.open_thread())["ok"])
        self.gateway.sessions = [{"stored_session_id": "stored", "session_id": "rt-thread", "archived": 0}]
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])

    async def test_saved_alias_can_reappear_after_a_complete_list_omits_it(self):
        await self.first_archived_resume()
        saved = {"id": "db-row", "stored_session_id": "stored", "archived": False}
        self.gateway.sessions = [saved]
        self.assertEqual(await self.threads(), ["tid"])
        self.gateway.sessions = []
        self.assertEqual(await self.threads(), [])
        self.assertFalse((await self.open_thread())["ok"])
        self.gateway.sessions = [{"id": "rt-thread", "archived": False}]
        self.assertEqual(await self.threads(), [])
        self.gateway.sessions = [saved]
        self.assertEqual(await self.threads(), ["tid"])
        self.assertFalse((await self.page.req("thread.open", bot="kami", thread="db-row"))["ok"])
        self.assertTrue((await self.open_thread())["ok"])
        self.assertFalse(self.gateway.find("config.set"))

    async def check_runtime_reuse(self, *, archived):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        self.assertTrue((await self.page.req("thread.remove", bot="kami", thread="tid"))["ok"])
        self.conn.thread_ids.add("other")
        ours = {"id": "tid", "stored_session_id": "stored", "archived": False,
                "title": "omher · Topic", "preview": "a"}
        sibling = {"id": "other", "stored_session_id": "other", "archived": False,
                   "title": "omher · Sibling", "preview": "b"}
        self.gateway.sessions = [sibling, ours]
        self.assertCountEqual(await self.threads(), ["tid", "other"])
        self.gateway.sessions = [sibling]
        self.assertEqual(await self.threads(), ["other"])
        self.assertEqual((await self.open_thread())["error"]["code"], "not_found")
        if not archived:
            self.gateway.sessions = [sibling, dict(ours, archived=True)]
            self.assertEqual(await self.threads(), ["other"])

        foreign = dict(sibling, id="rt-thread", session_id="rt-thread", archived=archived)
        expected = [("tid", "Topic", "a")] if archived else [("other", "Sibling", "b")]
        # Swap the two feeds: neither archive evidence nor row metadata can follow the old runtime.
        visible = ours if archived else sibling
        for stored, live in ((visible, foreign), (foreign, visible)):
            with self.subTest(stored=stored):
                self.gateway.answers["session.list"] = lambda p, s=stored, l=live: {"sessions": [s if p.get("scope") else l]}
                rows = (await self.page.req("thread.list", bot="kami"))["result"]["threads"]
                self.assertEqual([(r["thread"], r["title"], r["preview"]) for r in rows], expected)
        self.assertFalse((await self.page.req("thread.open", bot="kami", thread="rt-thread"))["ok"])
        if not archived:
            self.assertEqual((await self.open_thread())["error"]["code"], "not_found")
        del self.gateway.answers["session.list"]
        self.gateway.sessions = [dict(ours, id="rt-thread"), sibling]
        self.assertCountEqual(await self.threads(), ["tid", "other"])
        self.assertTrue((await self.open_thread())["ok"])
        self.assertFalse(self.gateway.find("config.set"))

    async def test_foreign_runtime_primary_cannot_restore_an_archived_thread(self):
        await self.check_runtime_reuse(archived=False)

    async def test_foreign_runtime_primary_cannot_archive_a_restored_thread(self):
        await self.check_runtime_reuse(archived=True)

    async def test_foreign_archive_without_primary_preserves_attached_thread(self):
        self.listed_thread()
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        original = await conversation(self.page, THREAD)
        self.gateway.sessions = [{"session_id": "rt-thread", "stored_session_id": "foreign", "archived": True}]
        self.assertEqual(await self.threads(), ["tid"])
        self.assertEqual(await conversation(self.page, THREAD), original)
        self.assertTrue((await self.open_thread())["ok"])
        self.assertFalse(self.gateway.find("config.set"))

    async def test_resolved_id_distinguishes_a_restore_from_runtime_reuse(self):
        await self.first_archived_resume()
        row = {"id": "rt-thread", "resolved_id": "foreign", "archived": False,
               "title": "omher · Other", "preview": "b", "message_count": 3}
        self.gateway.answers["session.list"] = lambda p: {"sessions": [row] if p.get("scope") else []}
        self.assertEqual(await self.threads(), [])
        self.assertEqual((await self.open_thread())["error"]["code"], "not_found")

        row.update(resolved_id="stored", title="omher · Restored", preview="a")
        rows = (await self.page.req("thread.list", bot="kami"))["result"]["threads"]
        self.assertEqual([(r["thread"], r["title"], r["preview"]) for r in rows], [("tid", "Restored", "a")])
        self.assertTrue((await self.open_thread())["ok"])
        self.assertFalse(self.gateway.find("config.set"))

    async def test_distinct_recorded_rows_release_a_stale_cross_field_alias(self):
        self.listed_thread()
        self.conn.thread_ids.add("other")
        ours = {"id": "tid", "stored_session_id": "stored", "archived": False}
        self.gateway.sessions = [ours, {"id": "other", "resolved_id": "stored", "archived": True}]
        self.assertEqual(await self.threads(), ["tid"])

        self.gateway.sessions = [ours, {"id": "other", "stored_session_id": "other", "archived": False}]
        self.assertCountEqual(await self.threads(), ["tid", "other"])
        self.gateway.sessions = [dict(ours, id="db-row", title="omher · Restored", preview="a")]
        rows = (await self.page.req("thread.list", bot="kami"))["result"]["threads"]
        self.assertEqual([(r["thread"], r["title"], r["preview"]) for r in rows], [("tid", "Restored", "a")])
        self.assertTrue((await self.open_thread())["ok"])
        self.assertFalse(self.gateway.find("config.set"))

    async def check_shared_saved_id(self, *reports):
        self.listed_thread()
        self.conn.thread_ids.add("other")
        ours = {"id": "tid", "resolved_id": "stored", "archived": False}
        sibling = {"id": "other", "archived": False}
        for stored, live, partial in reports:
            def listing(p):
                if not p.get("scope"):
                    return {"sessions": [dict(sibling, **live)] if live else []}
                rows = [ours, dict(sibling, **stored)] if stored else [ours]
                if partial:
                    return {"sessions": [] if p.get("cursor") else rows, "next_cursor": "loop"}
                return {"sessions": rows}

            self.gateway.answers["session.list"] = listing
            self.assertCountEqual(await self.threads(), ["tid", "other"] if stored else ["tid"])

        alias = dict(ours, id="db-row", title="omher · Uncertain", preview="?")
        self.gateway.answers["session.list"] = lambda p: {"sessions": [alias] if p.get("scope") else []}
        resumes = list(self.gateway.find("session.resume"))
        with self.subTest(action="list"):
            self.assertEqual(await self.threads(), [])
        for tid in ("db-row", "tid", "other"):
            with self.subTest(action="open", thread=tid):
                reply = await self.page.req("thread.open", bot="kami", thread=tid)
                self.assertFalse(reply["ok"])
                self.assertEqual(reply["error"]["code"], "not_found")
        self.assertEqual(self.gateway.find("session.resume"), resumes)
        self.assertFalse(self.gateway.find("config.set"))

    async def test_omitting_one_saved_field_does_not_release_a_shared_id(self):
        await self.check_shared_saved_id(
            ({"stored_session_id": "other", "resolved_id": "stored"}, None, False),
            ({"stored_session_id": "other"}, None, False))

    async def test_live_disagreement_cannot_replace_a_shared_saved_id(self):
        await self.check_shared_saved_id(
            ({"resolved_id": "stored"}, {"resolved_id": "other"}, False))

    async def test_returning_thread_can_newly_share_a_saved_id(self):
        await self.check_shared_saved_id(
            (None, {"resolved_id": "other", "archived": True}, False),
            ({"resolved_id": "stored"}, None, False))

    async def test_partial_page_cannot_replace_a_shared_saved_id(self):
        await self.check_shared_saved_id(
            ({"resolved_id": "stored"}, None, False),
            ({"resolved_id": "other"}, None, True))

    async def check_new_alias_on_return(self, field):
        self.listed_thread()
        self.conn.thread_ids.add("other")
        ours = {"id": "tid", field: "stored", "archived": False}
        sibling = {"id": "other", field: "other", "archived": False}
        self.gateway.sessions = [{"id": "tid", "archived": True}, sibling]
        self.assertEqual(await self.threads(), ["other"])

        # The first report linking tid to stored also contains a competing claim.
        self.gateway.answers["session.list"] = lambda p: {
            "sessions": [ours, dict(ours, id="other")] if p.get("scope") else [sibling]}
        self.assertCountEqual(await self.threads(), ["tid", "other"])
        del self.gateway.answers["session.list"]
        alias = dict(ours, id="db-row")
        self.gateway.sessions = [alias]
        before = len(self.gateway.find("session.resume"))
        listed = await self.threads()
        reply = await self.open_thread()
        resumes = self.gateway.find("session.resume")[before:]
        self.assertEqual((listed, reply["ok"] or reply["error"]["code"], resumes), ([], "not_found", []))

        self.gateway.sessions = [ours, sibling]
        self.assertCountEqual(await self.threads(), ["tid", "other"])
        self.gateway.sessions = [alias]
        self.assertEqual(await self.threads(), ["tid"])
        self.assertTrue((await self.open_thread())["ok"])
        self.assertEqual([p["session_id"] for p in self.gateway.find("session.resume")[before:]], ["tid"])
        self.assertFalse(self.gateway.find("config.set"))

    async def test_return_with_disputed_resolved_id(self):
        await self.check_new_alias_on_return("resolved_id")

    async def test_return_with_disputed_stored_session_id(self):
        await self.check_new_alias_on_return("stored_session_id")

    async def disputed_thread_return(self, field):
        self.listed_thread()
        self.conn.thread_ids.add("other")
        ours = {"id": "tid", field: "stored", "archived": False}
        sibling = {"id": "other", field: "other", "archived": False}
        self.gateway.sessions = [{"id": "tid", "archived": True}, sibling]
        self.assertEqual(await self.threads(), ["other"])
        self.gateway.answers["session.list"] = lambda p: {
            "sessions": [ours, dict(ours, id="other")] if p.get("scope") else [sibling]}
        self.assertCountEqual(await self.threads(), ["tid", "other"])
        del self.gateway.answers["session.list"]
        return ours, sibling, dict(ours, id="db-row", preview="saved preview")

    async def test_distinct_rows_clear_prior_alias_archive_before_first_open(self):
        ours, sibling, alias = await self.disputed_thread_return("resolved_id")
        self.gateway.sessions = [dict(alias, archived=True)]
        self.assertEqual(await self.threads(), [])
        self.gateway.sessions = [sibling, ours]
        self.assertCountEqual(await self.threads(), ["tid", "other"])
        before = len(self.gateway.find("session.resume"))
        reply = await self.open_thread()
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["thread"], "tid")
        self.assertEqual([p["session_id"] for p in self.gateway.find("session.resume")[before:]], ["tid"])

    async def test_saved_id_round_trip_cannot_settle_an_absent_siblings_claim(self):
        ours, sibling, alias = await self.disputed_thread_return("stored_session_id")
        for row in (dict(ours, stored_session_id="new"), ours):
            self.gateway.sessions = [row]
            self.assertEqual(await self.threads(), ["tid"])
        self.gateway.sessions = [alias]
        before = len(self.gateway.find("session.resume"))
        listed = await self.threads()
        replies = [await self.page.req("thread.open", bot="kami", thread=tid) for tid in ("db-row", "tid")]
        outcomes = [r["ok"] or r["error"]["code"] for r in replies]
        self.assertEqual((listed, outcomes, self.gateway.find("session.resume")[before:]),
                         ([], ["not_found", "not_found"], []))

        self.gateway.sessions = [ours, sibling]
        self.assertCountEqual(await self.threads(), ["tid", "other"])
        self.gateway.sessions = [alias]
        rows = (await self.page.req("thread.list", bot="kami"))["result"]["threads"]
        self.assertEqual([(r["thread"], r["preview"]) for r in rows], [("tid", "saved preview")])
        self.assertTrue((await self.open_thread())["ok"])
        self.assertEqual([p["session_id"] for p in self.gateway.find("session.resume")[before:]], ["tid"])
        self.assertFalse(self.gateway.find("config.set"))

    async def successive_disputes(self, field):
        ours, sibling, alias = await self.disputed_thread_return(field)
        for value in ("second", "third"):
            moved = dict(ours, **{field: value})
            self.gateway.answers["session.list"] = lambda p: {
                "sessions": [sibling] if p.get("scope") else [dict(moved, id="other"), moved]}
            self.assertCountEqual(await self.threads(), ["tid", "other"])
        del self.gateway.answers["session.list"]
        self.gateway.sessions = [dict(ours, **{field: "away"})]
        self.assertEqual(await self.threads(), ["tid"])
        self.gateway.sessions = [ours]
        self.assertEqual(await self.threads(), ["tid"])
        return ours, sibling, alias

    async def test_successive_disputes_keep_first_alias_blocked_but_not_an_unrelated_thread(self):
        self.conn.thread_ids.add("unrelated")
        ours, _, alias = await self.successive_disputes("resolved_id")
        independent = {"id": "unrelated", "resolved_id": "distinct", "archived": False}
        self.gateway.sessions = [ours, independent]
        self.assertCountEqual(await self.threads(), ["tid", "unrelated"])
        self.gateway.sessions = [alias, dict(independent, id="another-row", preview="independent")]
        before = len(self.gateway.find("session.resume"))
        rows = (await self.page.req("thread.list", bot="kami"))["result"]["threads"]
        replies = [await self.page.req("thread.open", bot="kami", thread=tid) for tid in ("db-row", "tid")]
        outcomes = [r["ok"] or r["error"]["code"] for r in replies]
        self.assertEqual(([(r["thread"], r["preview"]) for r in rows], outcomes,
                          self.gateway.find("session.resume")[before:]),
                         ([("unrelated", "independent")], ["not_found", "not_found"], []))
        self.gateway.answers["session.resume"] = {
            "session_id": "rt-unrelated", "stored_session_id": "distinct", "messages": [], "info": {}}
        reply = await self.page.req("thread.open", bot="kami", thread="unrelated")
        self.assertEqual(reply["result"]["thread"], "unrelated")
        self.assertEqual([p["session_id"] for p in self.gateway.find("session.resume")[before:]], ["unrelated"])
        self.assertFalse(self.gateway.find("config.set"))

    async def test_successive_disputes_allow_first_open_after_explicit_separation(self):
        ours, sibling, alias = await self.successive_disputes("stored_session_id")
        self.gateway.sessions = [dict(alias, archived=True)]
        self.assertEqual(await self.threads(), [])
        self.gateway.sessions = [sibling, ours]
        self.assertCountEqual(await self.threads(), ["tid", "other"])
        before = len(self.gateway.find("session.resume"))
        reply = await self.open_thread()
        self.assertEqual(reply["result"]["thread"], "tid")
        self.assertEqual([p["session_id"] for p in self.gateway.find("session.resume")[before:]], ["tid"])
        self.assertFalse(self.gateway.find("config.set"))

    async def check_undisputed_alias(self, field, *, archive):
        self.listed_thread()
        self.conn.thread_ids.add("other")
        for shared in ("first", "second"):
            self.gateway.sessions = [{"id": tid, field: shared, "archived": False} for tid in ("tid", "other")]
            self.assertCountEqual(await self.threads(), ["tid", "other"])
        primary = {"id": "tid", field: "clean", "archived": False}
        self.gateway.sessions = [primary]
        self.assertEqual(await self.threads(), ["tid"])
        self.gateway.sessions = [dict(primary, id="picker-row", archived=archive)]
        self.assertEqual(await self.threads(), [] if archive else ["tid"])
        if archive:
            self.gateway.sessions = [primary]
            self.assertEqual(await self.threads(), ["tid"])
        self.gateway.answers["session.resume"] = {
            "session_id": "rt-thread", "stored_session_id": "clean", "messages": [], "info": {}}
        before = len(self.gateway.find("session.resume"))
        reply = await self.open_thread()
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["thread"], "tid")
        self.assertEqual([p["session_id"] for p in self.gateway.find("session.resume")[before:]], ["tid"])
        self.assertFalse(self.gateway.find("config.set"))

    async def test_uncontested_picker_row_after_multiple_disputes(self):
        await self.check_undisputed_alias("resolved_id", archive=False)

    async def test_uncontested_resolved_restore_opens_first_time(self):
        await self.check_undisputed_alias("resolved_id", archive=True)

    async def test_uncontested_stored_restore_opens_first_time(self):
        await self.check_undisputed_alias("stored_session_id", archive=True)

    async def check_unconfirmed_shared_id(self, *prior, partial=False):
        self.listed_thread()
        self.conn.thread_ids.add("other")
        ours = {"id": "tid", "resolved_id": "stored", "archived": False}
        sibling = {"id": "other", "stored_session_id": "stored", "archived": False}
        distinct = [dict(ours, resolved_id="left"), dict(sibling, stored_session_id="right")]
        for left, right in prior:
            self.gateway.sessions = [dict(ours, resolved_id=left), dict(sibling, stored_session_id=right)]
            self.assertCountEqual(await self.threads(), ["tid", "other"])

        def listing(p):
            if not p.get("scope"):
                return {"sessions": [] if partial else distinct}
            if partial and p.get("cursor"):
                return {"sessions": [], "next_cursor": "more"}
            return {"sessions": [ours, sibling], "next_cursor": "more" if partial else None}

        self.gateway.answers["session.list"] = listing
        self.assertCountEqual(await self.threads(), ["tid", "other"])
        del self.gateway.answers["session.list"]
        # Only one thread confirms the new id. The missing sibling has not withdrawn it.
        self.gateway.sessions = [ours]
        self.assertEqual(await self.threads(), ["tid"])
        alias = dict(ours, id="picker-row", preview="shared preview")
        self.gateway.sessions = [alias]
        before = len(self.gateway.find("session.resume"))
        listed = await self.threads()
        replies = [await self.page.req("thread.open", bot="kami", thread=tid)
                   for tid in ("picker-row", "other", "tid")]
        outcomes = [r["ok"] or r["error"]["code"] for r in replies]
        self.assertEqual((listed, outcomes, self.gateway.find("session.resume")[before:]),
                         ([], ["not_found"] * 3, []))

        self.gateway.sessions = [ours, distinct[1]]
        self.assertCountEqual(await self.threads(), ["tid", "other"])
        self.gateway.sessions = [alias]
        rows = (await self.page.req("thread.list", bot="kami"))["result"]["threads"]
        self.assertEqual([(r["thread"], r["preview"]) for r in rows], [("tid", "shared preview")])
        self.assertEqual((await self.open_thread())["result"]["thread"], "tid")
        self.assertEqual([p["session_id"] for p in self.gateway.find("session.resume")[before:]], ["tid"])
        self.assertFalse(self.gateway.find("config.set"))

    async def test_partial_scan_disputes_new_id_despite_distinct_bindings(self):
        await self.check_unconfirmed_shared_id(("left", "right"), partial=True)

    async def test_partial_scan_disputes_new_id_after_repeated_conflicts(self):
        await self.check_unconfirmed_shared_id(("first", "first"), ("second", "second"), partial=True)

    async def test_disagreeing_sources_dispute_new_id_without_prior_bindings(self):
        await self.check_unconfirmed_shared_id()

    async def test_disagreeing_sources_dispute_new_id_despite_distinct_bindings(self):
        await self.check_unconfirmed_shared_id(("left", "right"))

    async def unconfirmed_sibling(self, *, contradictory=False, split=False):
        self.listed_thread()
        self.conn.thread_ids.add("other")
        ours = {"id": "tid", "resolved_id": "stored", "archived": False}
        sibling = {"id": "other", "stored_session_id": "right", "archived": False}
        self.gateway.sessions = [dict(ours, resolved_id="left"), sibling]
        self.assertCountEqual(await self.threads(), ["tid", "other"])

        async def report(row):
            def listing(p):
                if not p.get("scope"):
                    return {"sessions": [sibling] if contradictory else []}
                return {"sessions": [] if p.get("cursor") else [row],
                        "next_cursor": None if contradictory else "more"}

            self.gateway.answers["session.list"] = listing
            self.assertEqual(await self.threads(), [row["id"]])
            del self.gateway.answers["session.list"]

        await report(dict(sibling, stored_session_id="stored"))
        if not contradictory:
            await report(dict(sibling, stored_session_id="another"))
        # Neither an omitted field nor an empty list withdraws a claim. A claim
        # alone cannot make the picker row a preview for the sibling either.
        self.gateway.sessions = [{"id": "other", "archived": False}]
        self.assertEqual(await self.threads(), ["other"])
        self.gateway.sessions = []
        self.assertEqual(await self.threads(), [])
        picker = dict(ours, id="picker-row", preview="saved preview")
        self.gateway.sessions = [picker]
        self.assertEqual(await self.threads(), [])
        if split:
            await report(ours)
        return ours, sibling, picker

    async def check_picker_open(self, picker, *, allowed):
        self.gateway.sessions = [picker]
        before = len(self.gateway.find("session.resume"))
        rows = (await self.page.req("thread.list", bot="kami"))["result"]["threads"]
        replies = [await self.page.req("thread.open", bot="kami", thread=tid)
                   for tid in ("picker-row", "other", "tid")]
        result = [(r["thread"], r["preview"]) for r in rows]
        opened = [r["result"]["thread"] if r["ok"] else r["error"]["code"] for r in replies]
        resumed = [p["session_id"] for p in self.gateway.find("session.resume")[before:]]
        self.assertFalse(self.gateway.find("config.set"))
        self.assertEqual((result, opened, resumed),
                         ([("tid", "saved preview")], ["not_found", "not_found", "tid"], ["tid"])
                         if allowed else ([], ["not_found"] * 3, []))

    async def test_partial_sibling_claim_precedes_owner_and_survives_field_omission(self):
        ours, sibling, picker = await self.unconfirmed_sibling()
        self.gateway.sessions = [ours]
        self.assertEqual(await self.threads(), ["tid"])
        self.gateway.sessions = [ours, {"id": "other", "resolved_id": "right", "archived": False}]
        self.assertCountEqual(await self.threads(), ["tid", "other"])
        await self.check_picker_open(picker, allowed=False)
        self.gateway.sessions = [ours, sibling]
        self.assertCountEqual(await self.threads(), ["tid", "other"])
        await self.check_picker_open(picker, allowed=True)

    async def test_contradictory_sibling_claim_precedes_owner(self):
        ours, _, picker = await self.unconfirmed_sibling(contradictory=True)
        self.gateway.sessions = [ours]
        self.assertEqual(await self.threads(), ["tid"])
        await self.check_picker_open(picker, allowed=False)

    async def test_complete_correction_before_collision_allows_first_open(self):
        ours, sibling, picker = await self.unconfirmed_sibling()
        self.gateway.sessions = [sibling]
        self.assertEqual(await self.threads(), ["other"])
        self.gateway.sessions = [ours]
        self.assertEqual(await self.threads(), ["tid"])
        await self.check_picker_open(picker, allowed=True)

    async def test_separate_partial_claims_need_joint_separation(self):
        ours, sibling, picker = await self.unconfirmed_sibling(split=True)
        self.gateway.sessions = [sibling]
        self.assertEqual(await self.threads(), ["other"])
        self.gateway.sessions = [ours]
        self.assertEqual(await self.threads(), ["tid"])
        await self.check_picker_open(picker, allowed=False)

    async def report_one_thread(self, row, *, partial=False):
        def listing(p):
            if not p.get("scope"):
                return {"sessions": []}
            return {"sessions": [] if p.get("cursor") else [row],
                    "next_cursor": "more" if partial else None}

        self.gateway.answers["session.list"] = listing
        self.assertEqual(await self.threads(), [row["id"]])
        del self.gateway.answers["session.list"]

    async def check_first_saved_overlap(self, *, reverse=False, partial=False):
        self.listed_thread()
        self.conn.thread_ids.add("other")
        ours = {"id": "tid", "resolved_id": "stored", "archived": False}
        sibling = {"id": "other", "stored_session_id": "stored", "archived": False}
        first, second = (ours, sibling) if reverse else (sibling, ours)
        await self.report_one_thread(first, partial=partial)
        await self.report_one_thread(second, partial=partial)
        # The first claimant moves away; separate confirmations cannot settle the overlap.
        corrected = dict(first, resolved_id="left") if reverse else dict(first, stored_session_id="right")
        await self.report_one_thread(corrected)
        await self.report_one_thread(second)
        picker = dict(ours, id="picker-row", preview="saved preview")
        await self.check_picker_open(picker, allowed=False)

        self.gateway.sessions = [ours, dict(sibling, stored_session_id="right")]
        self.assertCountEqual(await self.threads(), ["tid", "other"])
        await self.check_picker_open(picker, allowed=True)

    async def test_first_saved_binding_disputed_across_complete_lists(self):
        await self.check_first_saved_overlap()

    async def test_first_saved_binding_disputed_across_partial_lists_in_reverse(self):
        await self.check_first_saved_overlap(reverse=True, partial=True)

    async def test_first_saved_binding_corrected_before_overlap(self):
        self.listed_thread()
        self.conn.thread_ids.add("other")
        sibling = {"id": "other", "stored_session_id": "stored", "archived": False}
        await self.report_one_thread(sibling, partial=True)
        await self.report_one_thread(dict(sibling, stored_session_id="right"))
        ours = {"id": "tid", "resolved_id": "stored", "archived": False}
        await self.report_one_thread(ours)
        await self.check_picker_open(dict(ours, id="picker-row", preview="saved preview"), allowed=True)

    async def test_runtime_only_overlap_does_not_dispute_a_saved_binding(self):
        self.listed_thread()
        self.conn.thread_ids.add("other")
        sibling = {"id": "other", "session_id": "stored", "archived": False}
        await self.report_one_thread(sibling)
        ours = {"id": "tid", "resolved_id": "stored", "archived": False}
        await self.report_one_thread(ours)
        await self.report_one_thread(dict(sibling, session_id="new-runtime"))
        await self.check_picker_open(dict(ours, id="picker-row", preview="saved preview"), allowed=True)
