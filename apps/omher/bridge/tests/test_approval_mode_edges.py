"""Lifecycle checks using the isolated desktop and gateway fixtures."""
import asyncio
import gc
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_approval_mode as base  # noqa: E402
from test_bridge import BridgeCase, MAIN_RUNTIME, ob  # noqa: E402


class ApprovalFixture(BridgeCase):
    async def asyncSetUp(self):
        await base.ApprovalMode.asyncSetUp(self)
        self.bridge = self.env.bridge
        self.conn = self.bridge.conns["kami"]
        self.ws = next(iter(self.bridge.clients))

    def hold_reply(self, method, key=None):
        """Pause after the fake gateway has handled the RPC, before the bridge sees the result."""
        entered, release = asyncio.Event(), asyncio.Event()
        rpc = self.gateway.rpc

        async def delayed(name, **params):
            result = await rpc(name, **params)
            if name == method and (key is None or params.get("key") == key):
                entered.set()
                await release.wait()
            return result

        self.gateway.rpc = delayed
        return entered, release


class ApprovalEdges(ApprovalFixture):
    async def delayed_confirmation(self, target, sid):
        # A's confirmation dialog is still open when B resets the same live runtime.
        other = await self.open(self.env)
        before = await self.page.req(base.OP, **target)
        self.assertFalse(before["result"]["yolo"])
        old = before["result"].get("conversation")
        self.gateway.answers["session.mutate"] = {
            "operation": "reset", "session_id": sid, "target_session_id": "fresh"}
        reset = await other.req("chat.reset", bot="kami", **({"session": "tid"} if target.get("thread") else {}))
        self.assertEqual(reset["result"]["session_id"], sid)
        self.assertEqual(reset["result"]["target_session_id"], "fresh")
        stale = await self.page.req(base.OP, **target, conversation=old, yolo=True)
        self.assertEqual(self.gateway.find("config.set"), [], stale)
        self.assertFalse(stale["ok"], stale)
        self.assertEqual(stale["error"]["code"], "not_found")
        self.assertIsInstance(old, str)
        self.assertTrue(old)
        fresh = await base.conversation(self.page, target)
        self.assertNotEqual(old, fresh)
        for enabled in (False, True):  # even a no-op needs the current conversation
            late = await self.page.req(base.OP, **target, conversation=old, yolo=enabled)
            self.assertEqual(late["error"]["code"], "not_found")
        self.assertEqual(self.gateway.find("config.set"), [])
        confirmed = await self.page.req(base.OP, **target, conversation=fresh, yolo=True)
        self.assertEqual(confirmed["result"], {"yolo": True, "profile": "off", "conversation": fresh})
        self.assertEqual(self.gateway.find("config.set"), [{"key": "yolo", "session_id": sid, "value": "1"}])

    async def test_delayed_main_confirmation_after_another_window_resets(self):
        await self.delayed_confirmation(self.target, MAIN_RUNTIME)

    async def test_delayed_thread_confirmation_after_another_window_resets(self):
        self.conn.folders["tid"] = ob.FolderChat("tid", "", "rt-thread", "tid", kind="thread")
        await self.delayed_confirmation({"bot": "kami", "session": "tid", "thread": True}, "rt-thread")

    async def test_reset_event_before_rpc_refreshes_once_without_waiting_writes(self):
        before = await self.page.req(base.OP, **self.target)
        self.assertFalse(before["result"]["yolo"])
        old = before["result"].get("conversation")
        self.gateway.answers["session.mutate"] = {
            "operation": "reset", "session_id": MAIN_RUNTIME, "target_session_id": "fresh"}
        entered, release = self.hold_reply("session.mutate")
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            reset = tasks.create_task(self.page.req("chat.reset", bot="kami"))
            await entered.wait()
            self.gateway.push("session.updated", {"operation": "reset", "target_session_id": "fresh"})
            await self.page.until(lambda events: any(e["event"] == "chat.reset" for e in events))
            refresh = tasks.create_task(self.page.req(base.OP, **self.target))
            await asyncio.sleep(0)  # send the refresh frame before the write on this socket
            stale = await self.page.req(base.OP, **self.target, conversation=old, yolo=True)
            release.set()
        self.assertTrue(reset.result()["ok"])
        self.assertEqual(self.page.kinds().count("chat.reset"), 1)
        self.assertFalse(stale["ok"])
        self.assertEqual(self.gateway.find("config.set"), [])
        self.assertTrue(refresh.result()["ok"], refresh.result())
        fresh = refresh.result()["result"]["conversation"]
        self.assertNotEqual(fresh, old)
        self.assertEqual(fresh, await base.conversation(self.page, self.target))

    async def test_replay_gap_remaps_stored_id_while_probing(self):
        before = await self.page.req(base.OP, **self.target)
        old = before["result"].get("conversation")
        entered, release = self.hold_reply("config.get", "yolo")
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            change = tasks.create_task(self.page.req(base.OP, **self.target, conversation=old, yolo=True))
            await entered.wait()
            self.gateway.answers["session.resume"] = {
                "session_id": MAIN_RUNTIME, "stored_session_id": "different", "running": False,
                "messages": [], "prompts": [], "revision": 9, "execution_generation": 4}
            self.gateway.push("session.replay_gap")
            await self.page.until(lambda events: any(e["event"] == "chat.resync" for e in events))
            self.assertEqual(self.conn.main_stored, "different")
            release.set()
        self.assertEqual(self.gateway.find("config.set"), [], change.result())
        self.assertEqual(change.result()["error"]["code"], "not_found")
        late = await self.page.req(base.OP, **self.target, conversation=old, yolo=True)
        self.assertEqual(late["error"]["code"], "not_found")
        self.assertNotEqual(old, await base.conversation(self.page, self.target))

    async def test_gateway_reattachment_with_same_session_ids(self):
        before = await self.page.req(base.OP, **self.target)
        old = before["result"].get("conversation")
        stored = self.conn.main_stored
        await self.bridge._drop(self.conn, reason="test")
        self.conn.failed_msg = ""
        await self.bridge._conn("kami", endpoint="endpoint-kami")
        client = self.env.clients["kami"]
        self.assertIsNot(client, self.gateway)
        client.answers.update(self.gateway.answers)
        closed = await self.page.req(base.OP, **self.target)
        self.assertEqual(closed["error"]["code"], "not_found")
        reopened = await self.page.req("chat.open", bot="kami")
        self.assertEqual(reopened["result"]["session_id"], MAIN_RUNTIME)
        self.assertEqual(self.conn.main_stored, stored)
        late = await self.page.req(base.OP, **self.target, conversation=old, yolo=True)
        self.assertEqual(client.find("config.set"), [], late)
        self.assertFalse(self.gateway.find("config.set"))
        self.assertEqual(late["error"]["code"], "not_found")
        fresh = await base.conversation(self.page, self.target)
        self.assertNotEqual(fresh, old)
        reply = await self.page.req(base.OP, **self.target, conversation=fresh, yolo=True)
        self.assertEqual(reply["result"], {"yolo": True, "profile": "off", "conversation": fresh})
        self.assertEqual(len(client.find("config.set")), 1)

    async def test_replay_round_trip_does_not_revive_an_old_marker(self):
        before = await self.page.req(base.OP, **self.target)
        old = before["result"].get("conversation")
        for n, stored in enumerate(("different", self.conn.main_stored), 1):
            self.gateway.answers["session.resume"] = {
                "session_id": MAIN_RUNTIME, "stored_session_id": stored, "running": False,
                "messages": [], "prompts": []}
            self.gateway.push("session.replay_gap")
            await self.page.until(lambda events: self.page.kinds().count("chat.resync") == n)
            self.assertEqual(self.conn.main_stored, stored)
        late = await self.page.req(base.OP, **self.target, conversation=old, yolo=True)
        self.assertEqual(self.gateway.find("config.set"), [], late)
        self.assertEqual(late["error"]["code"], "not_found")
        self.assertNotEqual(old, await base.conversation(self.page, self.target))

    async def reset_during_rpc(self, method, target, sid):
        marker = await base.conversation(self.page, target)
        entered, release = self.hold_reply(method, "yolo")
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            change = tasks.create_task(self.page.req(base.OP, **target, conversation=marker, yolo=True))
            await entered.wait()
            await self.bridge._on_frame(self.conn, {"method": "event", "params": {
                "type": "session.updated", "session_id": sid,
                "payload": {"operation": "reset", "target_session_id": "fresh"},
            }})
            release.set()
        return change.result()

    async def test_reset_during_probe_requires_fresh_intent(self):
        stale = await self.reset_during_rpc("config.get", self.target, MAIN_RUNTIME)
        self.assertEqual(self.conn.last_reset_target, "fresh")
        self.assertEqual(self.conn.main_id, MAIN_RUNTIME)
        self.assertEqual(self.gateway.find("config.set"), [])
        self.assertFalse(stale["ok"], stale)
        marker = await base.conversation(self.page, self.target)
        fresh = await self.page.req(base.OP, **self.target, conversation=marker, yolo=True)
        self.assertEqual(fresh["result"], {"yolo": True, "profile": "off", "conversation": marker})
        self.assertEqual(self.gateway.find("config.set"), [
            {"key": "yolo", "session_id": MAIN_RUNTIME, "value": "1"}])

    async def test_thread_reset_during_probe_keeps_same_ids(self):
        chat = ob.FolderChat("tid", "", "rt-thread", "tid", kind="thread")
        self.conn.folders["tid"] = chat
        target = {"bot": "kami", "session": "tid", "thread": True}
        stale = await self.reset_during_rpc("config.get", target, chat.runtime_id)
        self.assertEqual(chat.last_reset_target, "fresh")
        self.assertIs(self.conn.folders["tid"], chat)
        self.assertEqual(chat.runtime_id, "rt-thread")
        self.assertEqual(self.gateway.find("config.set"), [])
        self.assertFalse(stale["ok"], stale)

    async def test_reset_after_dispatch_does_not_confirm_or_replay(self):
        stale = await self.reset_during_rpc("config.set", self.target, MAIN_RUNTIME)
        self.assertEqual(self.conn.last_reset_target, "fresh")
        self.assertEqual(self.gateway.find("config.set"), [
            {"key": "yolo", "session_id": MAIN_RUNTIME, "value": "1"}])
        self.assertFalse(stale["ok"], stale)

    async def test_reset_without_target_invalidates_queued_writer(self):
        marker = await base.conversation(self.page, self.target)
        entered, release = self.hold_reply("config.get", "yolo")
        queued = asyncio.Event()

        async def writer():
            queued.set()
            try:
                return await self.bridge.op_approval_mode({**self.target, "yolo": True, "conversation": marker}, self.ws)
            except ob.BridgeError as exc:
                return exc.code

        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            reader = tasks.create_task(self.page.req(base.OP, **self.target))
            await entered.wait()
            waiting = tasks.create_task(writer())
            await queued.wait()
            self.assertFalse(waiting.done())
            reset = await self.page.req("chat.reset", bot="kami")
            self.assertEqual(reset["result"]["target_session_id"], "")
            release.set()
        self.assertEqual(self.gateway.find("config.set"), [])
        self.assertEqual(waiting.result(), "not_found")
        self.assertFalse(reader.result()["ok"])

    async def test_no_write_while_local_reset_reply_is_pending(self):
        marker = await base.conversation(self.page, self.target)
        entered, release = self.hold_reply("session.mutate")
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            reset = tasks.create_task(self.page.req("chat.send", bot="kami", text="/new"))
            await entered.wait()
            self.assertEqual(self.gateway.find("session.mutate")[-1]["operation"], "reset")
            stale = await self.page.req(base.OP, **self.target, conversation=marker, yolo=True)
            release.set()
        self.assertTrue(reset.result()["result"]["reset"])
        self.assertEqual(self.gateway.find("config.set"), [])
        self.assertFalse(stale["ok"], stale)
        fresh = await base.conversation(self.page, self.target)
        self.assertNotEqual(marker, fresh)
        self.assertTrue((await self.page.req(base.OP, **self.target, conversation=fresh, yolo=True))["ok"])
        self.assertEqual(len(self.gateway.find("config.set")), 1)

    async def test_archive_committed_before_folder_cleanup_blocks_yolo(self):
        chat = ob.FolderChat("tid", "", "rt-thread", "tid", kind="thread")
        self.conn.folders["tid"] = chat
        thread = {"bot": "kami", "session": "tid", "thread": True}
        target = {**thread, "yolo": True, "conversation": await base.conversation(self.page, thread)}
        probed, resume = self.hold_reply("config.get", "yolo")
        archived, cleanup = asyncio.Event(), asyncio.Event()
        set_meta = self.bridge._set_meta

        async def after_archive(*args, **kwargs):
            result = await set_meta(*args, **kwargs)
            archived.set()
            await cleanup.wait()
            return result

        self.bridge._set_meta = after_archive
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            change = tasks.create_task(self.page.req(base.OP, **target))
            await probed.wait()
            remove = tasks.create_task(self.page.req("thread.remove", bot="kami", thread="tid"))
            await archived.wait()
            self.assertEqual(self.gateway.find("session.mutate")[-1]["operation"], "archive")
            self.assertIs(self.conn.folders["tid"], chat)
            resume.set()
            stale = await change
            late = await self.page.req(base.OP, **target)
            cleanup.set()
        self.assertTrue(remove.result()["result"]["archived"])
        self.assertNotIn("tid", self.conn.folders)
        self.assertEqual(self.gateway.find("config.set"), [])
        self.assertFalse(stale["ok"], stale)
        self.assertFalse(late["ok"], late)

    async def test_external_revocation_during_profile_readback(self):
        marker = await base.conversation(self.page, self.target)
        def read(p):
            if p["key"] == "yolo":
                return {"value": self.flag}
            if self.gateway.find("config.set"):
                self.flag = "0"  # another owner revoked the grant
            return {"value": "smart"}

        self.gateway.answers["config.get"] = read
        reply = await self.page.req(base.OP, **self.target, conversation=marker, yolo=True)
        self.assertEqual(len(self.gateway.find("config.set")), 1)
        self.assertEqual(self.flag, "0")
        self.assertFalse(reply["ok"], reply)
        self.assertEqual(reply["error"]["code"], "unconfirmed")

    async def test_external_change_during_profile_lookup(self):
        def read(p):
            if p["key"] == "yolo":
                return {"value": self.flag}
            self.flag = "1"
            return {"value": "manual"}

        self.gateway.answers["config.get"] = read
        reply = await self.page.req(base.OP, **self.target)
        marker = await base.conversation(self.page, self.target)
        self.assertEqual(reply["result"], {"yolo": True, "profile": "manual", "conversation": marker})
        self.assertFalse(self.gateway.find("config.set"))

    async def test_remapped_thread_and_forgotten_locks(self):
        chat = ob.FolderChat("tid", "", "old", "tid", "sub", kind="thread")
        self.conn.folders["tid"] = chat
        thread = {"bot": "kami", "session": "tid", "thread": True}
        target = {**thread, "yolo": True, "conversation": await base.conversation(self.page, thread)}
        original = self.gateway.answers["config.get"]

        def remap(p):
            chat.runtime_id = "new"
            return original(p)

        self.gateway.answers["config.get"] = remap
        self.assertFalse((await self.page.req(base.OP, **target))["ok"])
        self.assertFalse(self.gateway.find("config.set"))
        self.gateway.answers["config.get"] = original
        stale = await self.page.req(base.OP, **target)
        self.assertEqual(stale["error"]["code"], "not_found")
        target["conversation"] = await base.conversation(self.page, thread)
        self.assertTrue((await self.page.req(base.OP, **target))["ok"])
        self.assertEqual(self.gateway.find("config.set"), [
            {"key": "yolo", "session_id": "new", "value": "1"}])
        del self.conn.folders["tid"]
        self.assertFalse((await self.page.req(base.OP, **target))["ok"])
        gc.collect()
        self.assertFalse(self.conn.approval_locks)

    async def test_disconnect_with_late_results(self):
        rpc = self.bridge._call_optional_rpc
        for stage in ("config.get", "config.set"):
            with self.subTest(stage=stage):
                marker = await base.conversation(self.page, self.target)

                async def disconnect(conn, method, **params):
                    reply = await rpc(conn, method, **params)
                    if method == stage:
                        conn.client = None
                    return reply

                self.bridge._call_optional_rpc = disconnect
                try:
                    with self.assertRaises(ob.BridgeError) as err:
                        await self.bridge.op_approval_mode({**self.target, "yolo": True, "conversation": marker}, self.ws)
                    self.assertEqual(err.exception.code, "not_found")
                    self.assertEqual(len(self.gateway.find("config.set")), int(stage == "config.set"))
                finally:
                    self.conn.client = self.gateway
                    self.bridge._call_optional_rpc = rpc
        self.assertTrue((await self.page.req(base.OP, **self.target))["result"]["yolo"])
        self.assertEqual(len(self.gateway.find("config.set")), 1)

    async def test_cancel_queued_writer(self):
        marker = await base.conversation(self.page, self.target)
        entered, release, queued = asyncio.Event(), asyncio.Event(), asyncio.Event()
        rpc = self.bridge._call_optional_rpc

        async def hold(conn, method, **params):
            entered.set()
            await release.wait()
            return await rpc(conn, method, **params)

        async def writer():
            queued.set()
            return await self.bridge.op_approval_mode({**self.target, "yolo": True, "conversation": marker}, self.ws)

        self.bridge._call_optional_rpc = hold
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            reader = tasks.create_task(self.bridge.op_approval_mode(self.target, self.ws))
            await entered.wait()
            waiting = tasks.create_task(writer())
            await queued.wait()
            waiting.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiting
            release.set()
            self.assertFalse((await reader)["yolo"])
            self.assertFalse(self.gateway.find("config.set"))
            self.assertTrue((await writer())["yolo"])
            self.assertEqual(len(self.gateway.find("config.set")), 1)

    async def test_profile_changes_before_write(self):
        marker = await base.conversation(self.page, self.target)
        profile = "manual"

        def read(p):
            nonlocal profile
            if p["key"] == "yolo":
                profile = "smart"
                return {"value": self.flag}
            return {"value": profile}

        self.gateway.answers["config.get"] = read
        reply = await self.page.req(base.OP, **self.target, conversation=marker, yolo=True)
        self.assertEqual(reply["result"], {"yolo": True, "profile": "smart", "conversation": marker})
        self.assertEqual(self.gateway.find("config.set"), [
            {"key": "yolo", "session_id": MAIN_RUNTIME, "value": "1"}])


class ApprovalOwnership(ApprovalFixture):
    async def test_main_and_thread_must_not_share_runtime_or_stored_ids(self):
        thread = {"bot": "kami", "session": "tid", "thread": True}
        main = await base.conversation(self.page, self.target)
        for runtime, stored in ((MAIN_RUNTIME, "tid"), ("rt-thread", self.conn.main_stored),
                                (self.conn.main_stored, "tid"), ("rt-thread", MAIN_RUNTIME)):
            with self.subTest(runtime=runtime, stored=stored):
                self.conn.folders["tid"] = ob.FolderChat("tid", "", runtime, stored, kind="thread")
                self.gateway.calls.clear()
                refused = await self.page.req(base.OP, **thread)
                stale = await self.page.req(base.OP, **self.target, conversation=main, yolo=True)
                self.assertFalse(self.gateway.find("config.set"))
                self.assertFalse(self.gateway.find("config.get"))
                self.assertEqual(refused["error"]["code"], "not_found")
                self.assertEqual(stale["error"]["code"], "not_found")
                del self.conn.folders["tid"]
                fresh = await base.conversation(self.page, self.target)
                self.assertNotEqual(main, fresh)
                main = fresh

    async def test_ambiguous_thread_during_probe_retires_only_its_confirmation(self):
        thread = {"bot": "kami", "session": "tid", "thread": True}
        self.conn.folders["tid"] = ob.FolderChat("tid", "", "runtime", "stored", kind="thread")
        main = await base.conversation(self.page, self.target)
        marker = await base.conversation(self.page, thread)
        entered, release = self.hold_reply("config.get", "yolo")
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            write = tasks.create_task(self.page.req(base.OP, **thread, conversation=marker, yolo=True))
            await entered.wait()
            self.conn.folders["other"] = ob.FolderChat("other", "", "other-runtime", "runtime", kind="thread")
            release.set()
        self.assertFalse(self.gateway.find("config.set"))
        self.assertEqual(write.result()["error"]["code"], "not_found")
        self.assertEqual(main, await base.conversation(self.page, self.target))
        del self.conn.folders["other"]
        self.assertNotEqual(marker, await base.conversation(self.page, thread))


class ArchiveHistory(ApprovalFixture):
    async def interrupted_remove(self, stage):
        from unittest.mock import patch

        home = self.bridge.omher_home
        self.conn.folders["tid"] = ob.FolderChat("tid", "", "runtime", "stored", "sub", kind="thread")
        for stored in ("stored", "sibling"):
            receipt = ob._work_receipt("kami", stored, "turn", "step", "inert")
            ob._update_approvals(home, "kami", receipt={**receipt, "choice": "once"})
            key = ob._duration_key(ob._work_hash("turn")[:24], ob._work_hash("step")[:24], "terminal")
            ob._update_durations(home, "kami", stored, key=key, ms=100)

        def history(stored):
            return len(ob._chat_receipts(home, "kami", stored)), len(ob._chat_durations(home, "kami", stored))

        self.assertEqual(history("stored"), (1, 1))
        entered, release = asyncio.Event(), asyncio.Event()
        rpc, to_thread = self.gateway.rpc, asyncio.to_thread

        async def pause(name):
            if stage == name:
                entered.set()
                await release.wait()

        async def delayed(name, **kwargs):
            await pause(name)
            return await rpc(name, **kwargs)

        async def worker(fn, *args, **kwargs):
            if fn is ob._update_approvals:
                await pause("receipts")
            return await to_thread(fn, *args, **kwargs)

        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            with patch.object(self.gateway, "rpc", delayed), patch.object(asyncio, "to_thread", worker):
                remove = tasks.create_task(self.bridge.op_thread_remove({"bot": "kami", "thread": "tid"}))
                await entered.wait()
                remove.cancel()
                await asyncio.sleep(0)
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await remove
        self.assertEqual(history("stored"), (1, 1) if stage == "session.mutate" else (0, 0))
        self.assertEqual(history("sibling"), (1, 1))
        self.assertFalse(self.conn.archiving_threads)
        self.assertFalse(self.gateway.find("config.set"))

    async def test_cancel_before_archive_keeps_history(self):
        await self.interrupted_remove("session.mutate")

    async def test_cancel_during_detach_forgets_archived_history(self):
        await self.interrupted_remove("session.detach")

    async def test_cancel_during_cleanup_finishes_both_history_updates(self):
        await self.interrupted_remove("receipts")


class ArchiveConfirmation(ApprovalFixture):
    async def recorded_alias(self, alias):
        other = await self.open(self.env)
        for tid in ("tid", "stored"):
            ob.record_thread(self.bridge.omher_home, "kami", tid)
        self.gateway.sessions = [{"id": "tid", "title": "T", "session_id": "runtime"},
                                 {"id": "stored", "title": "S"}]
        self.gateway.answers["session.resume"] = {
            "session_id": "runtime", "stored_session_id": alias, "messages": []}
        target = {"bot": "kami", "session": "tid", "thread": True}
        await self.page.req("thread.list", bot="kami")
        self.assertTrue((await self.page.req("thread.open", bot="kami", thread="tid"))["ok"])
        before = await base.conversation(self.page, target)
        main = await base.conversation(self.page, self.target)
        self.gateway.calls.clear()
        for archived in (True, False):
            self.gateway.sessions[1]["archived"] = archived
            reply = await other.req("thread.list", bot="kami")
            visible = {row["thread"] for row in reply["result"]["threads"]}
            self.assertEqual("tid" in visible, not archived or alias != "stored")
        self.assertTrue((await other.req("thread.open", bot="kami", thread="tid"))["ok"])
        after = await base.conversation(other, target)
        self.assertEqual(before == after, alias != "stored")
        self.assertEqual(main, await base.conversation(self.page, self.target))
        self.assertFalse(self.gateway.find("config.set"))

    async def test_archive_retires_confirmation_for_an_attached_recorded_alias(self):
        await self.recorded_alias("stored")

    async def test_unrelated_record_preserves_confirmation(self):
        await self.recorded_alias("different")
