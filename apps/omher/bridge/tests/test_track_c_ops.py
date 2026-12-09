"""Unit tests for Track C bridge ops (rule 86: rollback, branch, /btw, context, subagents)."""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import time
import unittest

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

import omher_bridge as ob


class _FakeConn:
    name = "default"
    main_id = "sess-main-1"
    in_turn = False
    bot = {"name": "default", "path": Path(".")}
    prompts: dict = {}
    batches: dict = {}
    acked: dict = {}
    folders: dict = {}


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

        bridge._conn = _conn  # type: ignore[method-assign]
        bridge._target = _target  # type: ignore[method-assign]
        bridge._call = _call  # type: ignore[method-assign]
        return bridge, calls

    def test_chat_btw_branch_compress_and_context_match_hermes_v0236(self) -> None:
        future_deadline = time.time() + 1800
        bridge, calls = self._bridge({
            "prompt.btw": {"task_id": "btw-123"},
            "session.resume": {"revision": 7, "execution_generation": 3},
            "session.mutate": {
                "branched_session_id": "br-1",
                "copied_messages": 4,
                "title": "alt",
                "status": "compressed",
                "lines": ["Compacted 12 messages into summary."],
            },
            "session.context_breakdown": {
                "model": "claude-sonnet",
                "context_used": 12000,
                "context_max": 200000,
                "context_percent": 6.0,
                "estimated_total": 12000,
                "categories": [{"id": "system", "label": "System prompt", "tokens": 4000, "color": "blue"}],
                "prompt_cache": {
                    "tier": "5m",
                    "confidence": "proven",
                    "guaranteed_until": future_deadline,
                    "estimated_until": future_deadline,
                    "warming_off": False,
                    "reason": "",
                },
            },
        })
        self.assertEqual(asyncio.run(bridge.op_chat_btw({"bot": "default", "text": "quick check"})), {"task_id": "btw-123"})
        self.assertEqual(
            asyncio.run(bridge.op_chat_branch({"bot": "default", "name": "alt", "through_message_id": 12})),
            {"session_id": "br-1", "stored_session_id": "br-1", "title": "alt", "message_count": 4},
        )
        self.assertEqual(
            asyncio.run(bridge.op_chat_compress({"bot": "default"})),
            {"output": "Compacted 12 messages into summary."},
        )
        ctx = asyncio.run(bridge.op_session_context({"bot": "default"}))
        self.assertEqual(ctx["context_percent"], 6.0)
        self.assertEqual(ctx["categories"][0]["name"], "System prompt")
        self.assertEqual(ctx["categories"][0]["percent"], 2.0)
        self.assertEqual(ctx["prompt_cache"]["tier"], "5m")
        self.assertEqual(ctx["prompt_cache"]["confidence"], "proven")
        self.assertFalse(ctx["prompt_cache"]["warming_off"])
        self.assertGreater(ctx["prompt_cache"]["ttl_seconds"], 1000)

        methods = [c[0] for c in calls]
        self.assertEqual(
            methods,
            ["prompt.btw", "session.resume", "session.mutate", "session.resume", "session.mutate", "session.context_breakdown"],
        )
        # Verify canonical session.mutate payloads & fencing
        branch_kw = calls[2][1]
        self.assertEqual(branch_kw["operation"], "branch")
        self.assertEqual(branch_kw["expected_revision"], 7)
        self.assertEqual(branch_kw["expected_generation"], 3)
        self.assertEqual(branch_kw["payload"], {"title": "alt", "through_message_id": 12})
        compress_kw = calls[4][1]
        self.assertEqual(compress_kw["operation"], "compress")
        self.assertEqual(compress_kw["payload"], {})
        self.assertNotIn("mcp.servers.set_api_key", bridge.ops)

    def test_btw_complete_stream_event_emits_btw_answer(self) -> None:
        bridge = ob.Bridge(token="test")
        emitted: list[tuple[str, str, dict]] = []

        async def _chat_emit(conn, chat, event, **fields):
            emitted.append((conn.name, event, fields))

        bridge._chat_emit = _chat_emit  # type: ignore[method-assign]
        conn = _FakeConn()
        asyncio.run(
            bridge._main_event(
                conn,  # type: ignore[arg-type]
                "btw.complete",
                {},
                {"task_id": "t-1", "question": "why?", "text": "because"},
                None,
            )
        )
        self.assertEqual(
            emitted,
            [("default", "btw.answer", {"task_id": "t-1", "question": "why?", "text": "because", "error": ""})],
        )

    def test_rollback_and_subagent_ops_match_hermes_v0236(self) -> None:
        bridge, _calls = self._bridge({
            "rollback.list": {
                "enabled": True,
                "checkpoints": [{"hash": "abc12345", "timestamp": "2026-12-07T08:00:00Z", "message": "before edit"}],
            },
            "rollback.diff": {"stat": "1 file changed", "diff": "+hello"},
            "rollback.restore": {
                "success": True,
                "restored_to": "abc12345",
                "restored_files": ["a.py"],
                "history_removed": 2,
            },
            "subagent.list": {
                "subagents": [{
                    "subagent_id": "sa-1",
                    "goal": "scan",
                    "status": "running",
                    "model": "sonnet",
                    "last_tool": "search_files",
                    "tool_count": 5,
                    "accepting_steer": False,
                }],
            },
            "subagent.tail": {"subagent_id": "sa-1", "available": True, "text": "line 1", "truncated": False},
            "subagent.steer": {"status": "queued", "subagent_id": "sa-1"},
            "subagent.interrupt": {"found": True, "subagent_id": "sa-1"},
        })
        rlist = asyncio.run(bridge.op_rollback_list({"bot": "default"}))
        self.assertTrue(rlist["enabled"])
        self.assertEqual(rlist["checkpoints"][0]["hash"], "abc12345")
        self.assertEqual(rlist["checkpoints"][0]["label"], "before edit")
        self.assertEqual(rlist["checkpoints"][0]["ts"], "2026-12-07T08:00:00Z")
        self.assertNotIn("files", rlist["checkpoints"][0])
        self.assertEqual(asyncio.run(bridge.op_rollback_diff({"bot": "default", "hash": "abc12345"}))["diff"], "+hello")
        restored = asyncio.run(bridge.op_rollback_restore({"bot": "default", "hash": "abc12345"}))
        self.assertTrue(restored["success"])
        self.assertEqual(restored["history_removed"], 2)

        salist = asyncio.run(bridge.op_subagents_list({"bot": "default"}))
        row = salist["subagents"][0]
        self.assertEqual(row["subagent_id"], "sa-1")
        self.assertEqual(row["last_tool"], "search_files")
        self.assertEqual(row["tool_count"], 5)
        self.assertFalse(row["accepting_steer"])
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
