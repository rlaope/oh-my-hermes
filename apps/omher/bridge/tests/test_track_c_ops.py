"""Unit tests for Track C bridge ops (rule 86: rollback, branch, /btw, context, subagents)."""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import unittest
from unittest import mock

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

import omher_bridge as ob


class _FakeConn:
    main_id = "sess-main-1"
    in_turn = False


class TrackCBridgeOpsTests(unittest.TestCase):
    def _bridge(self, rpc_results: dict[str, dict]) -> tuple[ob.Bridge, list[tuple[str, dict]]]:
        bridge = ob.Bridge(token="test")
        calls: list[tuple[str, dict]] = []
        conn = _FakeConn()

        async def _conn(_bot):
            return conn

        async def _target(_c, _p):
            return "sess-main-1", None

        async def _call(_c, method, **kwargs):
            calls.append((method, kwargs))
            return rpc_results.get(method, {})

        async def _note(*_a, **_kw):
            return None

        bridge._conn = _conn  # type: ignore[method-assign]
        bridge._target = _target  # type: ignore[method-assign]
        bridge._call = _call  # type: ignore[method-assign]
        bridge._command_note = _note  # type: ignore[method-assign]
        return bridge, calls

    def test_chat_btw_branch_compress_reload_and_context(self) -> None:
        bridge, calls = self._bridge({
            "prompt.btw": {"task_id": "btw-123"},
            "session.branch": {"session_id": "br-1", "stored_session_id": "br-1", "title": "alt", "message_count": 4},
            "slash.exec": {"output": "ok"},
            "session.context_breakdown": {
                "model": "claude-sonnet",
                "context_used": 12000,
                "context_max": 200000,
                "context_percent": 6.0,
                "estimated_total": 12000,
                "categories": [{"name": "system", "tokens": 4000, "percent": 2.0}],
                "prompt_cache": {"hits": 8000, "writes": 1000, "hit_rate": 0.8},
            },
        })
        self.assertEqual(asyncio.run(bridge.op_chat_btw({"bot": "default", "text": "quick check"})), {"task_id": "btw-123"})
        self.assertEqual(
            asyncio.run(bridge.op_chat_branch({"bot": "default", "name": "alt"})),
            {"session_id": "br-1", "stored_session_id": "br-1", "title": "alt", "message_count": 4},
        )
        self.assertEqual(asyncio.run(bridge.op_chat_compress({"bot": "default"})), {"output": "compressed"})
        self.assertEqual(asyncio.run(bridge.op_mcp_reload({"bot": "default"})), {"output": "reloaded"})
        ctx = asyncio.run(bridge.op_session_context({"bot": "default"}))
        self.assertEqual(ctx["context_percent"], 6.0)
        self.assertEqual(ctx["prompt_cache"]["hit_rate"], 0.8)
        self.assertEqual([c[0] for c in calls], ["prompt.btw", "session.branch", "slash.exec", "slash.exec", "session.context_breakdown"])
        self.assertEqual(calls[2][1]["command"], "compress")
        self.assertEqual(calls[3][1]["command"], "reload-mcp")

    def test_rollback_and_subagent_ops_enforce_required_fields(self) -> None:
        bridge, calls = self._bridge({
            "rollback.list": {"enabled": True, "checkpoints": [{"hash": "abc12345", "label": "before edit", "files": 2}]},
            "rollback.diff": {"stat": "1 file changed", "diff": "+hello"},
            "rollback.restore": {"success": True, "restored_to": "abc12345", "restored_files": ["a.py"]},
            "subagent.list": {"subagents": [{"subagent_id": "sa-1", "goal": "scan", "status": "running"}]},
            "subagent.tail": {"subagent_id": "sa-1", "available": True, "text": "line 1", "truncated": False},
            "subagent.steer": {"status": "queued", "subagent_id": "sa-1"},
            "subagent.interrupt": {"found": True, "subagent_id": "sa-1"},
        })
        rlist = asyncio.run(bridge.op_rollback_list({"bot": "default"}))
        self.assertTrue(rlist["enabled"])
        self.assertEqual(rlist["checkpoints"][0]["hash"], "abc12345")
        self.assertEqual(asyncio.run(bridge.op_rollback_diff({"bot": "default", "hash": "abc12345"}))["diff"], "+hello")
        self.assertTrue(asyncio.run(bridge.op_rollback_restore({"bot": "default", "hash": "abc12345"}))["success"])

        salist = asyncio.run(bridge.op_subagents_list({"bot": "default"}))
        self.assertEqual(salist["subagents"][0]["subagent_id"], "sa-1")
        self.assertEqual(asyncio.run(bridge.op_subagents_tail({"bot": "default", "subagent_id": "sa-1"}))["text"], "line 1")
        self.assertEqual(asyncio.run(bridge.op_subagents_steer({"bot": "default", "subagent_id": "sa-1", "text": "focus"}))["status"], "queued")
        self.assertTrue(asyncio.run(bridge.op_subagents_interrupt({"bot": "default", "subagent_id": "sa-1"}))["found"])

        with self.assertRaises(ob.BridgeError):
            asyncio.run(bridge.op_chat_btw({"bot": "default", "text": "   "}))
        with self.assertRaises(ob.BridgeError):
            asyncio.run(bridge.op_rollback_diff({"bot": "default"}))
        with self.assertRaises(ob.BridgeError):
            asyncio.run(bridge.op_subagents_steer({"bot": "default", "subagent_id": "sa-1", "text": ""}))


if __name__ == "__main__":
    unittest.main()
