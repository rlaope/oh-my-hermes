"""Drive the real chat.set_model handler with an in-memory session owner."""
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import omher_bridge as ob  # noqa: E402


class RestoreDefault(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.conn = ob.Conn({"name": "bot", "model": "cached", "provider": "old"})
        self.conn.main_id = "main"
        self.thread = ob.FolderChat("t", "", "runtime", "stored", kind="thread", title="Keep")
        self.conn.folders["t"] = self.thread
        self.bridge = object.__new__(ob.Bridge)
        self.bridge._conn = AsyncMock(return_value=self.conn)
        self.bridge._main = AsyncMock(return_value="main")
        self.bridge._route_levels = Mock(return_value=["low", "high"])
        self.bridge._call = AsyncMock(side_effect=self.rpc)
        self.info = {"model": "custom", "provider": "p", "reasoning_effort": "high"}
        self.writes = []
        self.responses = {}
        self.read = 0
        self.revision = 10
        self.generation = 1
        self.pin_before_read = None

    def rpc(self, conn, method, **params):
        if method == "session.resume":
            self.read += 1
            if self.read == self.pin_before_read:
                self.info["reasoning_effort"] = "high"
                self.generation += 1
                self.revision += 1
            self.revision += 1  # Attaching can advance revision without changing policy.
            return {"revision": self.revision, "execution_generation": self.generation, "info": dict(self.info),
                    "session_id": params["session_id"]}
        self.assertEqual(method, "session.mutate")
        self.writes.append(params)
        op = params["operation"]
        receipt = {"session_id": params["session_id"], "operation": op}
        if op in self.responses:
            receipt.update(self.responses[op])
        elif op == "model":
            self.info["model"] = "default"
            receipt.update(model="default", provider="p")
        else:
            self.info["reasoning_effort"] = "low"
            receipt.update(effort=None)
        if receipt.get("status") == "noop":
            return receipt  # Read-only gateway report, no commit fences.
        if receipt.get("status") is None:
            self.revision += 1
            self.generation += 1
        return {"revision": self.revision, "execution_generation": self.generation, **receipt}

    async def restore(self, **params):
        return await self.bridge.op_set_model({"bot": "bot", "restore_default": True, **params})

    async def test_thread_fresh_fences_and_owner_readback(self):
        result = await self.restore(session="t")
        self.assertEqual([(p["session_id"], p["operation"], p["payload"], p["expected_revision"],
                           p["expected_generation"]) for p in self.writes],
                         [("runtime", "model", {"model": "reset"}, 11, 1),
                          ("runtime", "reasoning", {"effort": None}, 13, 2)])
        self.assertEqual((result["restore"], result["model"], result["reasoning"]), ("inherited", "default", "low"))
        self.assertEqual(self.thread.title, "Keep")
        self.assertEqual(self.conn.bot["model"], "cached")

    async def test_noop_model_still_unpins(self):
        self.responses["model"] = {"status": "noop", "model": "custom"}
        result = await self.restore()
        self.assertEqual(result["reasoning"], "low")
        self.assertEqual([p["session_id"] for p in self.writes], ["main", "main"])

    async def test_deferred_and_refused_stop_before_unpin(self):
        for status in ("deferred", "refused", "confirmation_required"):
            self.writes.clear()
            self.responses["model"] = {"status": status, "confirm": "secret"}
            result = await self.restore()
            self.assertEqual(result["restore"], "pending" if status == "deferred" else "refused")
            self.assertEqual(len(self.writes), 1)
            self.assertNotIn("secret", str(result))

    async def test_partial_reports_actual_route(self):
        self.responses["reasoning"] = {"status": "refused"}
        result = await self.restore()
        self.assertEqual((result["restore"], result["model"], result["reasoning"]), ("partial", "default", "high"))

    async def test_conflicting_readback_is_not_success(self):
        self.responses["model"] = {"model": "different"}
        self.assertEqual((await self.restore())["restore"], "unconfirmed")

    async def test_rejects_mixed_and_unknown_targets(self):
        for params in ({"session": "foreign"}, {"model": "x"}, {"reasoning": "low"}, {"provider": "x"}):
            with self.assertRaises(ob.BridgeError):
                await self.restore(**params)
        self.assertFalse(self.writes)

    async def test_explicit_model_omits_reasoning(self):
        await self.bridge.op_set_model({"bot": "bot", "model": "default"})
        self.assertEqual([p["payload"] for p in self.writes], [{"model": "default"}])

    async def test_busy_or_pending_chat_does_not_start_restore(self):
        self.thread.in_turn = True
        self.assertEqual((await self.restore(session="t"))["restore"], "busy")
        self.assertFalse(self.writes)

    async def test_explicit_deferred_pick_keeps_its_outcome(self):
        self.responses["model"] = {"status": "deferred", "model": "chosen"}
        result = await self.bridge.op_set_model({"bot": "bot", "session": "t", "model": "chosen"})
        self.assertEqual(result["status"], "deferred")
        self.assertEqual((await self.restore(session="t"))["restore"], "busy")
        self.bridge._chat_emit = AsyncMock()
        await self.bridge._model_updated(self.conn, self.thread, {}, {
            "session_id": "runtime", "status": "refused", "target_model": "chosen", "model": "custom", "provider": "p"})
        self.assertEqual(self.bridge._chat_emit.await_args.kwargs["request_id"], result["request_id"])
        self.assertIsNone(self.thread.pending_model)
        self.assertEqual(len(self.writes), 1)

    async def test_concrete_receipt_provider_requires_matching_readback(self):
        self.info.pop("provider")
        result = await self.restore()
        self.assertEqual((result["restore"], result["provider"]), ("unconfirmed", ""))
        self.assertEqual(len(self.writes), 1)

    async def test_deferred_reset_can_be_retried_without_an_event(self):
        self.responses["model"] = {"status": "deferred", "model": "default"}
        result = await self.restore(session="t")
        self.assertEqual(result["restore"], "pending")
        self.assertNotIn("request_id", result)
        self.assertIsNone(self.thread.pending_model)
        self.assertEqual(len(self.writes), 1)
        self.info["model"] = "default"
        self.responses["model"] = {"status": "noop", "model": "default"}
        self.assertEqual((await self.restore(session="t"))["restore"], "inherited")

    async def test_concurrent_pin_after_model_stops_before_reasoning(self):
        self.pin_before_read = 2
        self.assertEqual((await self.restore())["restore"], "unconfirmed")
        self.assertEqual(len(self.writes), 1)

    async def test_concurrent_pin_after_noop_stops_before_reasoning(self):
        self.responses["model"] = {"status": "noop", "model": "custom"}
        self.pin_before_read = 2
        self.assertEqual((await self.restore())["restore"], "unconfirmed")
        self.assertEqual(len(self.writes), 1)

    async def test_concurrent_pin_after_reasoning_is_not_inherited(self):
        self.pin_before_read = 3
        result = await self.restore()
        self.assertEqual((result["restore"], result["reasoning"]), ("unconfirmed", "high"))
        self.assertEqual(len(self.writes), 2)

    async def test_lazy_auto_noop_unpins_without_guessing_provider(self):
        self.info.pop("provider")
        self.info["lazy"] = True
        self.responses["model"] = {"status": "noop", "model": "custom"}
        result = await self.restore()
        self.assertEqual((result["restore"], result["provider"], result["reasoning"]), ("inherited", "", "low"))
        self.assertEqual([p["payload"] for p in self.writes], [{"model": "reset"}, {"effort": None}])

    async def test_deferred_or_unverified_reasoning_is_not_inherited(self):
        for receipt, status in (({"status": "deferred"}, "pending"), ({}, "unconfirmed"), ({"effort": "high"}, "unconfirmed")):
            self.responses["reasoning"] = receipt
            self.assertEqual((await self.restore())["restore"], status)

    async def test_lost_reasoning_reply_reads_back_model(self):
        def rpc(conn, method, **params):
            if params.get("operation") == "reasoning":
                raise ob.BridgeError("refused", "no")
            return self.rpc(conn, method, **params)
        self.bridge._call.side_effect = rpc
        result = await self.restore()
        self.assertEqual((result["restore"], result["model"]), ("partial", "default"))

    async def test_missing_second_fence_stops_after_model(self):
        def rpc(conn, method, **params):
            result = self.rpc(conn, method, **params)
            if method == "session.resume" and self.read == 2:
                result.pop("execution_generation")
            return result
        self.bridge._call.side_effect = rpc
        self.assertEqual((await self.restore())["restore"], "unconfirmed")
        self.assertEqual(len(self.writes), 1)

    async def test_replaced_thread_cannot_receive_second_write(self):
        def rpc(conn, method, **params):
            result = self.rpc(conn, method, **params)
            if method == "session.mutate":
                self.thread.runtime_id = "replacement"
            return result
        self.bridge._call.side_effect = rpc
        with self.assertRaises(ob.BridgeError):
            await self.restore(session="t")
        self.assertEqual([p["session_id"] for p in self.writes], ["runtime"])
