"""Rule 101. Draft limits, concurrent cancellation and request identity on a real loopback socket."""
import asyncio
import json
import multiprocessing
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import omher_bridge as ob  # noqa: E402
from test_bridge import BridgeCase, Env  # noqa: E402


def _cancel(home, item_id, ready, writing, results):
    publish = ob._omher_state_write_nofollow

    def pause(*args, **kwargs):
        try:
            writing.wait(0.5)  # Only two writers acting on the same snapshot could meet here.
        except threading.BrokenBarrierError:
            pass
        publish(*args, **kwargs)

    with mock.patch.object(ob, "_omher_state_write_nofollow", pause):
        ready.wait(10)
        results.put(ob.term_queue_cancel(item_id, home)["removed"])


class Drafts(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.home / "term-queue.json"

    def test_only_one_bridge_can_remove_a_draft(self):
        item = ob.term_queue_add("s", "한글", omher_home=self.home)["item"]
        ctx = multiprocessing.get_context("spawn")
        results = ctx.Queue()
        args = self.home, item["id"], ctx.Barrier(2), ctx.Barrier(2), results
        children = [ctx.Process(target=_cancel, args=args) for _ in range(2)]
        try:
            for child in children:
                child.start()
            for child in children:
                child.join(15)
                self.assertEqual(child.exitcode, 0)
            self.assertCountEqual([results.get(timeout=2) for _ in children], [True, False])
            self.assertEqual(ob.term_queue_list("s", self.home)["items"], [])
        finally:
            for child in children:
                if child.is_alive():
                    child.kill()
                    child.join()
            results.close()

    def test_full_unicode_and_escaped_drafts_round_trip_without_clipping(self):
        for text in ("한日中🙂" * 2000, "\x01" * 7999 + "x"):
            with self.subTest(first=text[0]):
                rows = [{"id": str(i), "text": text, "session_id": "s", "created_at": i, "scheduled_at": None}
                        for i in range(199)]
                self.path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
                self.path.chmod(0o600)
                last = ob.term_queue_add("s", text, omher_home=self.home)["item"]
                actual = ob.term_queue_list("s", self.home)["items"]
                self.assertEqual(len(actual), 200)
                self.assertTrue(all(a == b for a, b in zip(actual, [*rows, last], strict=True)))
                with self.assertRaises(ob.BridgeError) as err:
                    ob.term_queue_add("s", "extra", omher_home=self.home)
                self.assertEqual(err.exception.code, "limit_exceeded")

    def test_a_read_failure_cannot_turn_into_an_empty_queue(self):
        item = ob.term_queue_add("s", "first", omher_home=self.home)["item"]
        with mock.patch.object(os, "read", side_effect=OSError("read failure")):
            with self.assertRaises(ob.BridgeError) as err:
                ob.term_queue_add("s", "second", omher_home=self.home)
            self.assertEqual(err.exception.code, "bad_state")
        self.assertEqual(ob.term_queue_list("s", self.home)["items"], [item])

    def test_never_rewrite_bad_queues_or_truncate_existing_drafts(self):
        item = ob.term_queue_add("s", "draft", omher_home=self.home)["item"]
        for raw in (b"{", b"null", b"{}", b'{"items":[null]}', b'{"version":2,"items":[]}',
                    b'{"items":[null],"items":[]}',
                    json.dumps([{**item, "other": "unknown"}]).encode(), json.dumps([item, item]).encode(),
                    json.dumps([{**item, "text": "x" * 8001}]).encode()):
            with self.subTest(bytes=len(raw)):
                self.path.write_bytes(raw)
                with self.assertRaises(ob.BridgeError) as err:
                    ob.term_queue_add("s", "next", omher_home=self.home)
                self.assertEqual(err.exception.code, "bad_state")
                self.assertEqual(self.path.read_bytes(), raw)


class QueueWire(BridgeCase):
    async def test_list_on_the_same_socket_observes_earlier_queue_mutations(self):
        async with Env() as env:
            client = await self.open(env)
            entered, release = asyncio.Event(), asyncio.Event()
            add = env.bridge.ops["term_queue.add"]

            async def paused(frame):
                entered.set()
                await asyncio.wait_for(release.wait(), 10)
                return await add(frame)

            env.bridge.ops["term_queue.add"] = paused
            added = asyncio.create_task(client.req("term_queue.add", session_id="s", text="draft"))
            await asyncio.wait_for(entered.wait(), 5)
            listed = asyncio.create_task(client.req("term_queue.list", session_id="s"))
            try:
                # The unrelated request can finish after the list frame arrives, even while the add waits.
                heartbeat = asyncio.create_task(client.req("hello"))
                self.assertTrue((await asyncio.wait_for(heartbeat, 5))["ok"])
            finally:
                release.set()
            result, after = await asyncio.gather(added, listed)
            self.assertEqual(after["result"]["items"], [result["result"]["item"]])

    async def test_cancel_uses_only_the_item_id_and_reports_a_second_attempt(self):
        async with Env() as env:
            client = await self.open(env)
            reply = await client.req("term_queue.add", session_id="s", text="draft")
            item = reply["result"]["item"]
            with self.assertRaises(ob.BridgeError):
                await env.bridge.op_term_queue_cancel({"id": item["id"]})
            missing = await client.req("term_queue.cancel")
            self.assertEqual(missing.get("error", {}).get("code"), "bad_request")
            for removed in (True, False):
                reply = await client.req("term_queue.cancel", item_id=item["id"])
                self.assertEqual(reply["result"], {"removed": removed, "items": []})
