"""Tests for BOUNDARY rule 100: thread/chat `bg_waiting` count from read-only `process.list`."""
from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

import omher_bridge as ob


class _FakeClient:
    def __init__(self, handler):
        self._handler = handler
        self.calls: list[tuple[str, dict]] = []

    async def rpc(self, method: str, **params):
        self.calls.append((method, params))
        res = self._handler(method, params)
        if isinstance(res, Exception):
            raise res
        return res


class _FakeGatewayError(Exception):
    pass


_FakeGatewayError.__name__ = "GatewayRPCError"


class WaitingBgCountTests(unittest.TestCase):
    def test_counts_only_running_waiting_processes(self) -> None:
        procs = [
            {"session_id": "proc_1", "status": "running", "notify_on_complete": True, "command": "watch ci"},
            {"session_id": "proc_2", "status": "running", "watch_patterns": ["READY"], "command": "vite"},
            {"session_id": "proc_3", "status": "running", "command": "dev server without notify"},
            {"session_id": "proc_4", "status": "exited", "notify_on_complete": True, "command": "done job"},
            {"session_id": "proc_5", "status": "running", "notify_on_complete": False, "watch_patterns": []},
            {"session_id": "proc_6", "status": "running", "watch_patterns": ["READY"], "watch_hit": True},
            {"session_id": "proc_7", "status": "running", "watch_patterns": ["", "  "]},
            # Canonical gateway /api/ws process_snapshot shape (started_epoch, no notify/watch metadata)
            {"session_id": "proc_8", "status": "running", "started_epoch": 1734000000.0, "command": "watch_merge.py"},
            {"session_id": "proc_9", "status": "exited", "started_epoch": 1734000000.0, "exit_code": 0},
            "bad-entry",
        ]
        self.assertEqual(ob._waiting_bg_count(procs), 3)
        self.assertEqual(ob._waiting_bg_count(None), 0)
        self.assertEqual(ob._waiting_bg_count([]), 0)

    def test_clean_bg_waiting_sanitizes_peer_payloads(self) -> None:
        self.assertEqual(ob._clean_bg_waiting({"thread": "t1", "bg_waiting": 2}), {"thread": "t1", "bg_waiting": 2})
        for bad in (True, False, -1, "2", 1.5, None):
            self.assertEqual(ob._clean_bg_waiting({"thread": "t1", "bg_waiting": bad}), {"thread": "t1"})


class BridgeBgWaitingTests(unittest.TestCase):
    def _make_bridge(self, tmp: str, handler):
        home = Path(tmp) / "hermes"
        omher = Path(tmp) / "omher"
        home.mkdir(parents=True, exist_ok=True)
        omher.mkdir(parents=True, exist_ok=True)
        bridge = ob.Bridge(token="test-token", hermes_home=home, omher_home=omher)
        bot = {"name": "kami", "path": home, "model": "m", "provider": "p", "reasoning": "high"}
        conn = ob.Conn(bot)
        client = _FakeClient(handler)
        conn.client = client  # type: ignore[assignment]
        conn.main_id = "main-rt"
        conn.main_stored = "main-st"
        bridge.conns["kami"] = conn
        events: list[tuple[str, str, dict]] = []

        async def _capture_emit(event: str, bot_name: str, **fields):
            events.append((event, bot_name, fields))

        bridge.emit = _capture_emit  # type: ignore[method-assign]
        bridge._bot = lambda name: bot  # type: ignore[method-assign]
        async def _conn(_name):
            return conn
        bridge._conn = _conn  # type: ignore[method-assign]
        return bridge, conn, client, events

    def test_end_turn_emits_bg_waiting_and_watcher_clears_when_done(self) -> None:
        state = {"procs": [{"session_id": "proc_a", "status": "running", "notify_on_complete": True}]}

        def handler(method: str, params: dict):
            if method == "process.list":
                self.assertEqual(params.get("session_id"), "rt-t1")
                return {"processes": list(state["procs"])}
            return {}

        with tempfile.TemporaryDirectory() as tmp:
            bridge, conn, _client, events = self._make_bridge(tmp, handler)
            chat = ob.FolderChat("t1", tmp, "rt-t1", "t1", kind="thread", title="Watch CI")
            chat.in_turn = True
            conn.folders["t1"] = chat

            async def scenario():
                with mock.patch.object(ob, "BG_WATCH_POLL", 0.02):
                    await bridge._end_turn(conn, "done", chat=chat)
                    self.assertEqual(chat.bg_waiting, 1)
                    self.assertEqual(events[-1][0], "turn.end")
                    self.assertEqual(events[-1][2].get("session"), "t1")
                    self.assertEqual(events[-1][2].get("bg_waiting"), 1)
                    self.assertIsNotNone(conn.bg_watch)

                    # Process finishes without waking another turn: watcher observes 0 and emits chat.bg
                    state["procs"] = [{"session_id": "proc_a", "status": "exited", "notify_on_complete": True}]
                    for _ in range(30):
                        if any(ev == "chat.bg" and f.get("bg_waiting") == 0 for ev, _, f in events):
                            break
                        await asyncio.sleep(0.02)
                    self.assertEqual(chat.bg_waiting, 0)
                    bg_events = [f for ev, _, f in events if ev == "chat.bg"]
                    self.assertTrue(bg_events)
                    self.assertEqual(bg_events[-1], {"session": "t1", "bg_waiting": 0})
                    if conn.bg_watch is not None:
                        await asyncio.wait_for(conn.bg_watch, timeout=1.0)
                    self.assertIsNone(conn.bg_watch)

            asyncio.run(scenario())

    def test_thread_list_and_open_include_bg_waiting_and_fallback_on_old_gateway(self) -> None:
        def handler(method: str, params: dict):
            if method == "session.list":
                if params.get("scope") == "stored":
                    return {"sessions": []}
                return {
                    "sessions": [
                        {"id": "t-wait", "session_id": "rt-wait", "title": "omher · Watch PR", "started_at": 200, "message_count": 4},
                        {"id": "t-old", "session_id": "rt-old", "title": "omher · Old", "started_at": 100, "message_count": 2},
                    ]
                }
            if method == "session.active_list":
                return {"sessions": []}
            if method == "process.list":
                if params.get("session_id") == "rt-wait":
                    return {"processes": [{"session_id": "proc_1", "status": "running", "notify_on_complete": True}]}
                return _FakeGatewayError("method not found")
            if method == "session.resume":
                return {
                    "session_id": "rt-wait",
                    "stored_session_id": "t-wait",
                    "running": False,
                    "messages": [],
                    "info": {"cwd": "/tmp", "model": "m", "provider": "p"},
                }
            return {}

        with tempfile.TemporaryDirectory() as tmp:
            bridge, conn, _client, _events = self._make_bridge(tmp, handler)
            ob.record_thread(bridge.omher_home, "kami", "t-wait")
            ob.record_thread(bridge.omher_home, "kami", "t-old")

            async def scenario():
                listed = await bridge.op_thread_list({"bot": "kami"})
                by_id = {r["thread"]: r for r in listed["threads"]}
                self.assertEqual(by_id["t-wait"].get("bg_waiting"), 1)
                self.assertNotIn("bg_waiting", by_id["t-old"])

                reply = await bridge.op_thread_open({"bot": "kami", "thread": "t-wait"})
                self.assertEqual(reply.result.get("bg_waiting"), 1)
                await bridge._drop(conn, emit=False)

            asyncio.run(scenario())

    def test_drop_cancels_watcher_and_clears_waiting_state(self) -> None:
        def handler(method: str, params: dict):
            if method == "process.list":
                return {"processes": [{"session_id": "proc_x", "status": "running", "notify_on_complete": True}]}
            return {}

        with tempfile.TemporaryDirectory() as tmp:
            bridge, conn, _client, events = self._make_bridge(tmp, handler)
            chat = ob.FolderChat("t2", tmp, "rt-t2", "t2", kind="thread", title="Build")
            chat.in_turn = True
            conn.folders["t2"] = chat

            async def scenario():
                with mock.patch.object(ob, "BG_WATCH_POLL", 60.0):
                    await bridge._end_turn(conn, "done", chat=chat)
                    self.assertIsNotNone(conn.bg_watch)
                    await bridge._drop(conn, emit=True, reason="lost")
                    self.assertIsNone(conn.bg_watch)
                    self.assertTrue(any(ev == "chat.bg" and f == {"session": "t2", "bg_waiting": 0} for ev, _, f in events))

            asyncio.run(scenario())

    def test_watcher_preserves_waiting_on_transient_error(self) -> None:
        calls = {"n": 0}

        def handler(method: str, params: dict):
            if method == "process.list":
                calls["n"] += 1
                if calls["n"] == 1:
                    return {"processes": [{"session_id": "p1", "status": "running", "started_epoch": 1.0}]}
                if calls["n"] == 2:
                    return _FakeGatewayError("transient timeout")
                return {"processes": [{"session_id": "p1", "status": "exited", "started_epoch": 1.0}]}
            return {}

        with tempfile.TemporaryDirectory() as tmp:
            bridge, conn, _client, events = self._make_bridge(tmp, handler)
            chat = ob.FolderChat("t3", tmp, "rt-t3", "t3", kind="thread", title="Flaky probe")
            chat.in_turn = True
            conn.folders["t3"] = chat

            async def scenario():
                with mock.patch.object(ob, "BG_WATCH_POLL", 0.02):
                    await bridge._end_turn(conn, "done", chat=chat)
                    self.assertEqual(chat.bg_waiting, 1)
                    for _ in range(40):
                        if any(ev == "chat.bg" and f.get("bg_waiting") == 0 for ev, _, f in events):
                            break
                        await asyncio.sleep(0.02)
                    # Watcher survived call #2 error and cleared only on call #3 exited
                    self.assertGreaterEqual(calls["n"], 3)
                    self.assertEqual(chat.bg_waiting, 0)
                    if conn.bg_watch is not None:
                        await asyncio.wait_for(conn.bg_watch, timeout=1.0)

            asyncio.run(scenario())

    def test_end_turn_does_not_emit_online_if_probe_drops_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bridge_box: dict = {}

            def handler(method: str, params: dict):
                if method == "process.list":
                    conn = bridge_box["conn"]
                    conn.client = None
                    return _FakeGatewayError("disconnected")
                return {}

            bridge, conn, _client, events = self._make_bridge(tmp, handler)
            bridge_box["conn"] = conn
            conn.in_turn = True

            async def scenario():
                await bridge._end_turn(conn, "done", chat=None)
                self.assertEqual(events, [])

            asyncio.run(scenario())

    def test_thread_list_probes_newest_first_and_preserves_unprobed_attached_bg(self) -> None:
        probed: list[str] = []

        def handler(method: str, params: dict):
            if method == "session.list":
                if params.get("scope") == "stored":
                    return {"sessions": []}
                return {
                    "sessions": [
                        {"id": "t-old", "session_id": "rt-old", "title": "omher · Old", "started_at": 10, "message_count": 1},
                        {"id": "t-new", "session_id": "rt-new", "title": "omher · New", "started_at": 999, "message_count": 1},
                    ]
                }
            if method == "session.active_list":
                return {"sessions": []}
            if method == "process.list":
                probed.append(params["session_id"])
                return {"processes": [{"session_id": "p", "status": "running", "started_epoch": 2.0}]}
            return {}

        with tempfile.TemporaryDirectory() as tmp:
            bridge, conn, _client, _events = self._make_bridge(tmp, handler)
            ob.record_thread(bridge.omher_home, "kami", "t-old")
            ob.record_thread(bridge.omher_home, "kami", "t-new")
            attached_old = ob.FolderChat("t-old", tmp, "rt-old", "t-old", kind="thread", title="Old")
            attached_old.bg_waiting = 2
            conn.folders["t-old"] = attached_old

            async def scenario():
                with mock.patch.object(ob, "BG_LIST_PROBE_MAX", 1):
                    res = await bridge.op_thread_list({"bot": "kami"})
                by_id = {r["thread"]: r for r in res["threads"]}
                self.assertEqual(probed, ["rt-new"])
                self.assertEqual(by_id["t-new"].get("bg_waiting"), 1)
                # Attached older thread outside the 1-item probe cap keeps its known bg_waiting
                self.assertEqual(by_id["t-old"].get("bg_waiting"), 2)

            asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
