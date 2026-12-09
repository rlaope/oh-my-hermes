"""Unit tests for PR 3 bridge ops (rule 91: subagents.roster, delegation.status, delegation.pause)."""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import unittest

BRIDGE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[3]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

import omher_bridge as ob


class _FakeConn:
    main_id = "sess-main-1"


class _FakeUnsupportedError(Exception):
    code = -32601


_FakeUnsupportedError.__name__ = "GatewayRPCError"


class AutostartParityBridgeOpsTests(unittest.TestCase):
    def _bridge(self, rpc_results: dict[str, object]) -> tuple[ob.Bridge, list[tuple[str, dict]]]:
        bridge = ob.Bridge(token="test")
        calls: list[tuple[str, dict]] = []
        conn = _FakeConn()

        async def _conn(_bot):
            return conn

        async def _call(_c, method, **kwargs):
            calls.append((method, kwargs))
            val = rpc_results.get(method)
            if isinstance(val, BaseException):
                raise val
            return val if val is not None else {}

        bridge._conn = _conn  # type: ignore[method-assign]
        bridge._call = _call  # type: ignore[method-assign]
        bridge._bot = lambda _name: {"name": "default", "display_name": "Hermes", "path": Path("/tmp")}  # type: ignore[method-assign]
        return bridge, calls

    def test_subagents_roster_and_delegation_ops(self) -> None:
        bridge, calls = self._bridge({
            "subagent.roster": {
                "sessions": [
                    {"session_id": "sess-1", "active_children": 2, "active_processes": 1},
                ]
            },
            "delegation.status": {
                "paused": False,
                "max_spawn_depth": 2,
                "max_concurrent_children": 3,
                "active": [
                    {
                        "subagent_id": "sub-1",
                        "parent_id": "root",
                        "depth": 1,
                        "goal": "Audit API with token sk-proj-secret1234567890123456789012345",
                        "delegation_id": "del-1",
                        "model": "claude-sonnet",
                        "status": "running",
                        "tool_count": 4,
                        "started_at": float("nan"),
                    }
                ],
            },
            "delegation.pause": {"paused": True},
        })

        roster = asyncio.run(bridge.op_subagents_roster({"bot": "default"}))
        self.assertTrue(roster["supported"])
        self.assertEqual(roster["sessions"][0]["active_children"], 2)

        st = asyncio.run(bridge.op_delegation_status({"bot": "default"}))
        self.assertTrue(st["supported"])
        self.assertFalse(st["paused"])
        self.assertEqual(st["max_concurrent_children"], 3)
        self.assertEqual(st["active"][0]["subagent_id"], "sub-1")
        self.assertNotIn("sk-proj-secret", st["active"][0]["goal"])
        self.assertIsNone(st["active"][0]["started_at"])

        # Rejects non-bool paused (str, int, None)
        for bad in ("yes", 1, 0, None):
            with self.assertRaises(ob.BridgeError):
                asyncio.run(bridge.op_delegation_pause({"bot": "default", "paused": bad}))

        # Peer routing invariants: forwarded as profile ops, NOT session ops
        for op in ("subagents.roster", "delegation.status", "delegation.pause"):
            self.assertIn(op, ob.PEER_FORWARD)
            self.assertNotIn(op, ob.PEER_SESSION_OPS)

        paused = asyncio.run(bridge.op_delegation_pause({"bot": "default", "paused": True}))
        self.assertTrue(paused["supported"])
        self.assertTrue(paused["paused"])
        self.assertEqual(calls[-1], ("delegation.pause", {"profile": "default", "paused": True}))

    def test_graceful_fallback_on_pre_v1_gateway(self) -> None:
        bridge, _ = self._bridge({
            "subagent.roster": _FakeUnsupportedError("unknown_method"),
            "delegation.status": _FakeUnsupportedError("unknown_method"),
            "delegation.pause": _FakeUnsupportedError("unknown_method"),
        })
        self.assertFalse(asyncio.run(bridge.op_subagents_roster({"bot": "default"}))["supported"])
        self.assertFalse(asyncio.run(bridge.op_delegation_status({"bot": "default"}))["supported"])
        self.assertFalse(asyncio.run(bridge.op_delegation_pause({"bot": "default", "paused": True}))["supported"])


if __name__ == "__main__":
    unittest.main()
