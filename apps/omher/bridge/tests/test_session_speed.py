"""Real picker operation with a synthetic owner, never a profile or a provider."""
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import omher_bridge as ob  # noqa: E402


class SessionSpeed(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.conn = ob.Conn({"name": "bot", "model": "model", "provider": "p"})
        self.conn.main_id = "main"
        self.conn.client = object()
        self.thread = ob.FolderChat("t", "", "runtime", "stored", kind="thread", title="Topic")
        self.conn.folders["t"] = self.thread
        self.bridge = object.__new__(ob.Bridge)
        self.bridge.conns = {"bot": self.conn}
        self.bridge._call = AsyncMock(side_effect=self.rpc)
        self.route = {"model": "model", "provider": "p"}
        self.main = dict(bot="bot", expected="main", **self.route)
        self.values = {"main": "cold", "runtime": "normal"}
        self.options = ["normal", "fast", "auto", "cold"]
        self.writes = []
        self.ignore = False

    def rpc(self, conn, method, session_id, **params):
        if method == "session.info":
            return dict(self.route)
        if method == "config.get":
            self.assertEqual(params, {"key": "service_tier"})
            return {"value": self.values[session_id], "options": self.options, "extra": "private"}
        self.assertEqual(method, "config.set")
        self.assertEqual(params["key"], "fast")
        self.writes.append((session_id, params["value"]))
        if not self.ignore:
            self.values[session_id] = params["value"]
        return params

    async def test_isolated_round_trip(self):
        speed = self.bridge.op_speed
        main = await speed(self.main)
        self.assertEqual(set(main), {"ticket", "value", "options"})
        self.assertEqual(main["value"], "cold")
        thread = dict(self.main, session="t", expected="t")
        offered = await speed(thread)
        self.assertFalse(self.writes)
        for choice in ("fast", "normal"):
            offered = await speed(dict(thread, value=choice, ticket=offered["ticket"]))
            self.assertEqual(offered["value"], choice)
        self.assertEqual(self.writes, [("runtime", "fast"), ("runtime", "normal")])
        self.assertEqual(self.values["main"], "cold")

    async def test_stale_or_unoffered_never_writes(self):
        speed = self.bridge.op_speed
        ticket = (await speed(self.main))["ticket"]
        for change in (dict(value="ultrafast"), dict(expected="other"), dict(ticket="old"),
                       dict(session="t", expected="t"), dict(value="toggle")):
            with self.assertRaises(ob.BridgeError):
                await speed(dict(self.main, ticket=ticket, value="fast") | change)
        self.conn.client = object()
        with self.assertRaises(ob.BridgeError):
            await speed(dict(self.main, ticket=ticket, value="fast"))
        ticket = (await speed(self.main))["ticket"]
        self.route["model"] = "different"
        with self.assertRaises(ob.BridgeError):
            await speed(dict(self.main, ticket=ticket, value="fast"))
        self.assertFalse(self.writes)

    async def test_entitlement_revoked_before_click(self):
        self.options = [*self.options, "ultrafast"]
        offered = await self.bridge.op_speed(self.main)
        self.options = self.options[:-1]
        with self.assertRaises(ob.BridgeError):
            await self.bridge.op_speed(dict(self.main, ticket=offered["ticket"], value="ultrafast"))
        self.assertFalse(self.writes)

    async def test_disconnected_menu_never_opens_a_chat(self):
        self.conn.client = None
        with self.assertRaises(ob.BridgeError):
            await self.bridge.op_speed(self.main)
        self.bridge._call.assert_not_called()

    async def test_unconfirmed_and_unsupported(self):
        speed = self.bridge.op_speed
        self.ignore = True
        ticket = (await speed(self.main))["ticket"]
        with self.assertRaises(ob.BridgeError):
            await speed(dict(self.main, ticket=ticket, value="fast"))
        for self.options in ([], None, ["normal", "fast", "private"]):
            with self.assertRaises(ob.BridgeError):
                await speed(self.main)
        self.assertEqual(self.writes, [("main", "fast")])
