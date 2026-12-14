"""Structural performance checks for the bridge. No host profiles, real gateways or timing thresholds."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import omher_bridge as ob  # noqa: E402


class UsageFiles(unittest.TestCase):
    def test_newest_keeps_discovery_order_at_the_cutoff_and_skips_vanished_files(self):
        with tempfile.TemporaryDirectory() as d:
            paths = [Path(d) / f"{i}.jsonl" for i in range(8)]
            for p, stamp in zip(paths, (1, 3, 4, 1, 2, 2, 2, 9)):
                p.touch()
                os.utime(p, (stamp, stamp))
            paths[7].unlink()
            self.assertEqual(ob._newest(iter(paths)), [(4, paths[2]), (3, paths[1]), (2, paths[4]),
                                                       (2, paths[5]), (2, paths[6])])
            self.assertEqual(ob._newest(iter(paths), 3), [(4, paths[2]), (3, paths[1]), (2, paths[4])])


class BridgeLimits(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bridge = ob.Bridge(token="test", hermes_home=self.root / "hermes", omher_home=self.root / "omher")

    def connect(self, name):
        conn = ob.Conn({"name": name, "path": self.root / name})
        conn.client = object()
        self.bridge.conns[name] = conn
        return conn

    async def test_send_reads_only_the_selected_bot_and_skips_unneeded_terminal_work(self):
        for name in ("alpha", "beta", "gamma"):
            folder = self.bridge.home / "profiles" / name
            folder.mkdir(parents=True)
            (folder / "config.yaml").write_text(f"model: {name}\n")
        conn = self.connect("beta")
        conn.main_id, conn.clarify_batch = "main", False
        self.bridge._call = mock.AsyncMock(return_value={})
        expected = self.bridge.home / "profiles" / "beta"
        with mock.patch.object(ob, "_load_yaml", wraps=ob._load_yaml) as read, \
                mock.patch.object(ob, "term_link_blocks", return_value="") as blocks:
            await self.bridge.op_chat_send({"bot": "beta", "text": "hello"})
            self.assertEqual([c.args[0] for c in read.call_args_list],
                             [expected / "config.yaml", expected / "profile.yaml"])
            blocks.assert_not_called()
            self.assertEqual(conn.bot["model"], "beta")
            link = "omher://terminal/abcdefgh23"
            await self.bridge.op_chat_send({"bot": "beta", "text": link})
            blocks.assert_called_once_with(link, self.bridge.omher_home)
        self.assertEqual(self.bridge._call.await_count, 2)

    def test_lookup_never_treats_a_supplied_name_as_a_path_or_keeps_a_deleted_profile(self):
        folder = self.bridge.home / "profiles" / "beta"
        folder.mkdir(parents=True)
        cfg = folder / "config.yaml"
        cfg.write_text("model: beta\n")
        self.assertEqual(self.bridge._bot("beta")["path"], folder)
        self.assertEqual(self.bridge._bot("default")["path"], self.bridge.home)
        for name in ("../profiles/beta", "./beta", str(folder), "beta/"):
            with self.assertRaises(ob.BridgeError, msg=name):
                self.bridge._bot(name)
        cfg.unlink()
        with self.assertRaises(ob.BridgeError):
            self.bridge._bot("beta")

    async def test_only_opening_the_list_reads_details_and_the_poll_uses_the_same_window(self):
        conn = self.connect("bot")
        conn.main_id = "main"
        rows = [{"id": f"s{i}", "source": "discord", "started_at": i} for i in range(24)]
        rows.extend([{"id": "main", "source": "discord", "started_at": 26},
                     {"id": "local", "source": "cli", "started_at": 27}])

        async def call(_conn, method, **kwargs):
            return {"sessions": rows if method == "session.list" else []}

        self.bridge._call = call
        self.bridge.emit = mock.AsyncMock()
        with mock.patch.object(ob, "read_session_facts", return_value={"s23": {"last_reply": "yes"}}) as read:
            await self.bridge.poll_elsewhere_once()
            expected = [f"s{i}" for i in range(23, 3, -1)]
            self.assertEqual(conn.elsewhere_sig, [(sid, False, 0) for sid in expected])
            rows[0]["message_count"] = 4  # outside this window
            await self.bridge.poll_elsewhere_once()
            self.bridge.emit.assert_not_awaited()
            rows[23]["message_count"] = 5
            await self.bridge.poll_elsewhere_once()
            await self.bridge.poll_elsewhere_once()
            self.bridge.emit.assert_awaited_once_with("elsewhere.update", "bot")
            read.assert_not_called()
            listed = await self.bridge._elsewhere(conn)
            read.assert_called_once_with(conn.bot["path"], expected)
            self.assertEqual([a["id"] for a in listed], expected)
            self.assertEqual(listed[0]["last_reply"], "yes")

    async def test_one_slow_poll_does_not_block_healthy_bots_or_replace_a_reconnects_signature(self):
        count = 12
        conns = [self.connect(str(i)) for i in range(count)]
        for conn in conns:
            conn.elsewhere_sig = []
        conns[-1].client = None
        release, healthy_done = asyncio.Event(), asyncio.Event()
        active = peak = 0
        polled, notified = [], []

        async def rows(conn):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            polled.append(conn.name)
            try:
                if conn is conns[0]:
                    await release.wait()
                elif conn is conns[1]:
                    raise ob.BridgeError("lost", "offline")
                await asyncio.sleep(0)
                return [{"id": "row", "running": False, "message_count": 2}]
            finally:
                active -= 1

        async def emit(event, name):
            notified.append((event, name))
            if len(notified) == count - 3:
                healthy_done.set()

        self.bridge._elsewhere_rows = rows
        self.bridge.emit = emit
        poll = asyncio.create_task(self.bridge.poll_elsewhere_once())
        try:
            await asyncio.wait_for(healthy_done.wait(), 3)
            self.assertFalse(poll.done())
            conns[0].dropped.set()
            conns[0].dropped = asyncio.Event()
            conns[0].client = object()
        finally:
            release.set()
            await poll
        self.assertLessEqual(peak, ob.ELSEWHERE_POLL_WORKERS)
        self.assertCountEqual(polled, [c.name for c in conns[:-1]])
        self.assertCountEqual(notified, [("elsewhere.update", c.name) for c in conns[2:-1]])
        self.assertEqual(conns[0].elsewhere_sig, [])
        self.assertEqual(conns[1].elsewhere_sig, [])

    async def test_slow_page_keeps_order_without_delaying_a_second_page_or_detaching_sends(self):
        release, received = asyncio.Event(), asyncio.Event()

        class Page:
            def __init__(self, slow):
                self.slow = slow
                self.frames = []

            async def send(self, text):
                frame = json.loads(text)
                if self.slow and frame["event"] == "approval.request":
                    await release.wait()
                self.frames.append(frame["event"])
                if not self.slow and len(self.frames) == 3:
                    received.set()

        slow, normal = Page(True), Page(False)
        # Specify the order to reproduce a blocked first page deterministically.
        self.bridge.clients = [slow, normal]
        self.bridge._send_locks = {page: asyncio.Lock() for page in self.bridge.clients}
        events = ["approval.request", "request.cancel", "turn.end"]
        sends = [asyncio.create_task(self.bridge.emit(event, "bot")) for event in events]
        try:
            await asyncio.wait_for(received.wait(), 3)
            self.assertEqual(normal.frames, events)
            self.assertEqual(slow.frames, [])
            self.assertTrue(all(not task.done() for task in sends))
        finally:
            release.set()
            await asyncio.gather(*sends)
        self.assertEqual(slow.frames, events)
        self.assertEqual(self.bridge._tasks, set())

    async def test_late_gateway_failure_cannot_drop_a_reconnected_bot(self):
        class GatewayClientError(Exception):
            pass

        conn = self.connect("bot")
        replacement = object()

        async def old_call(method, **params):
            conn.dropped.set()
            conn.dropped = asyncio.Event()
            conn.client = replacement
            raise GatewayClientError("old gateway closed")

        conn.call = old_call
        with self.assertRaises(ob.BridgeError):
            await self.bridge._call(conn, "session.list")
        self.assertIs(conn.client, replacement)
        self.assertFalse(conn.dropped.is_set())

    async def test_disconnect_cannot_make_a_later_inline_event_overtake_a_broadcast(self):
        class Page:
            def __init__(self):
                self.closed = asyncio.Event()
                self.frames = []

            def __aiter__(self):
                return self

            async def __anext__(self):
                await self.closed.wait()
                raise StopAsyncIteration

            async def send(self, text):
                self.frames.append(json.loads(text)["event"])

        a, b = Page(), Page()
        handlers = [asyncio.create_task(self.bridge._handler(page)) for page in (a, b)]
        await asyncio.sleep(0)
        try:
            self.assertEqual(set(self.bridge._send_locks), {a, b})
            # The second page closes after the first emit schedules its sends, before those sends run.
            first = asyncio.create_task(self.bridge.emit("approval.request", "bot"))
            b.closed.set()
            await asyncio.sleep(0)
            self.assertEqual(self.bridge.clients, {a})
            await self.bridge.emit("request.cancel", "bot")
            await first
            self.assertEqual(a.frames, ["approval.request", "request.cancel"])
        finally:
            a.closed.set()
            b.closed.set()
            await asyncio.gather(*handlers)
        self.assertEqual(self.bridge._send_locks, {})
        self.assertEqual(self.bridge._broadcasts, 0)
