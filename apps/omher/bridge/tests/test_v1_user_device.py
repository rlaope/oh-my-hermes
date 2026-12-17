"""Unit tests for Hermes v1.0.0 reverse user_device bridge relay (OMHER-BOUNDARY rule 92)."""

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


class _FakeGatewayClient:
    def __init__(self, caps: dict | None = None) -> None:
        self.caps = caps if caps is not None else {"device_bridge": True}
        self.calls: list[tuple[str, dict]] = []
        self.responses: list[dict] = []

    async def rpc(self, method: str, **params):
        self.calls.append((method, params))
        if method == "client.capabilities":
            return self.caps
        return {}

    async def send_response(self, frame: dict) -> None:
        self.responses.append(frame)


class _FakeUiClient:
    pass


class HermesV1UserDeviceBridgeTests(unittest.TestCase):
    def _setup_bridge(
        self,
        *,
        bot: str = "kami",
        caps: dict | None = None,
        with_ui: bool = True,
    ) -> tuple[ob.Bridge, ob.Conn, _FakeGatewayClient, list[tuple[str, str, dict]]]:
        bridge = ob.Bridge(token="test")
        client = _FakeGatewayClient(caps=caps)
        conn = ob.Conn({"name": bot, "display_name": bot, "path": Path("/tmp")})
        conn.client = client
        conn.main_id = "sess-main-1"
        bridge.conns[bot] = conn
        if with_ui:
            bridge.clients.add(_FakeUiClient())
        emitted: list[tuple[str, str, dict]] = []

        async def _emit(event: str, bot_name: str, **fields) -> None:
            emitted.append((event, bot_name, fields))

        bridge.emit = _emit  # type: ignore[method-assign]
        return bridge, conn, client, emitted

    def test_peer_forward_and_session_ops_membership(self) -> None:
        self.assertIn("device.declare", ob.PEER_FORWARD)
        self.assertIn("device.respond", ob.PEER_FORWARD)
        self.assertNotIn("device.declare", ob.PEER_SESSION_OPS)
        self.assertNotIn("device.respond", ob.PEER_SESSION_OPS)

    def test_declare_off_strips_machine_facts_and_skips_legacy_gateways(self) -> None:
        bridge, _conn, client, _emitted = self._setup_bridge(caps={"device_bridge": True})
        res = asyncio.run(bridge.op_device_declare({
            "bot": "kami",
            "device": {
                "device_id": "omher_1234567890",
                "mode": "off",
                "hostname": "secret-laptop",
                "username": "alice",
                "home": "/Users/alice",
            },
        }))
        self.assertEqual(res, {"ok": True, "declared": ["kami"], "unsupported": []})
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(client.calls[0], ("client.capabilities", {"client": ob.OMHER_CLIENT}))
        self.assertEqual(client.calls[1], (
            "client.capabilities",
            {"server_requests": True, "device": {"device_id": "omher_1234567890", "mode": "off"}},
        ))

        # Legacy gateway (< 1.0.0, device_bridge absent/false): never sends device param.
        legacy_bridge, _lconn, legacy_client, _ = self._setup_bridge(caps={"canonical_clarify_batch": True})
        lres = asyncio.run(legacy_bridge.op_device_declare({
            "bot": "kami",
            "device": None,
        }))
        self.assertEqual(lres, {"ok": True, "declared": [], "unsupported": ["kami"]})
        self.assertEqual(legacy_client.calls, [("client.capabilities", {"client": ob.OMHER_CLIENT})])

    def test_declare_active_and_withdraw_null(self) -> None:
        bridge, _conn, client, _ = self._setup_bridge(caps={"device_bridge": True})
        desc = {
            "device_id": "omher_abcdef1234",
            "mode": "ask",
            "os": "macos",
            "os_version": "macos (aarch64)",
            "arch": "aarch64",
            "hostname": "my-mac",
            "username": "dev",
            "home": "/Users/dev",
            "shell": "/bin/bash",
            "shell_available": True,
            "cwd": "/Users/dev",
            "temp_dir": "/tmp",
            "computer_use": False,
            "app_version": "1.2.8",
        }
        res = asyncio.run(bridge.op_device_declare({"device": desc}))
        self.assertEqual(res["declared"], ["kami"])
        self.assertEqual(client.calls[-1][1]["device"]["mode"], "ask")
        self.assertEqual(client.calls[-1][1]["device"]["device_id"], "omher_abcdef1234")

        res_null = asyncio.run(bridge.op_device_declare({"device": None}))
        self.assertEqual(res_null["declared"], ["kami"])
        self.assertIsNone(client.calls[-1][1]["device"])

    def test_server_request_relay_and_response_roundtrip(self) -> None:
        bridge, conn, client, emitted = self._setup_bridge(with_ui=True)

        async def _run() -> None:
            await bridge._on_frame(conn, {
                "jsonrpc": "2.0",
                "id": "srq-auth-1",
                "method": "device.authorize",
                "params": {
                    "session_id": "sess-main-1",
                    "device_id": "omher_abcdef1234",
                    "tool": "terminal",
                    "summary": "Run git status",
                    "detail": "git status -s",
                    "tool_call_id": "tc-1",
                },
            })
            self.assertEqual(len(emitted), 1)
            ev, bot_name, fields = emitted[0]
            self.assertEqual(ev, "device.authorize")
            self.assertEqual(bot_name, "kami")
            self.assertEqual(fields["request_id"], "srq-auth-1")
            self.assertEqual(fields["tool"], "terminal")
            self.assertEqual(fields["detail"], "git status -s")

            ans = await bridge.op_device_respond({
                "bot": "kami",
                "request_id": "srq-auth-1",
                "result": {"grant": "tok-1", "scope": "once", "expires_in_s": 300},
            })
            self.assertEqual(ans, {"ok": True})
            self.assertEqual(client.responses[-1], {
                "jsonrpc": "2.0",
                "id": "srq-auth-1",
                "result": {"grant": "tok-1", "scope": "once", "expires_in_s": 300},
            })

            # Stale duplicate response is ignored cleanly.
            dup = await bridge.op_device_respond({
                "bot": "kami",
                "request_id": "srq-auth-1",
                "result": {"denied": True},
            })
            self.assertEqual(dup, {"ok": False, "stale": True})

            # Error response preserves exact error code (e.g. 4404).
            await bridge._on_frame(conn, {
                "jsonrpc": "2.0",
                "id": "srq-exec-2",
                "method": "device.exec",
                "params": {
                    "device_id": "other_device",
                    "exec_id": "ex-1",
                    "grant": "tok-1",
                    "command": "echo hi",
                },
            })
            await bridge.op_device_respond({
                "bot": "kami",
                "request_id": "srq-exec-2",
                "error": {"code": 4404, "message": "request is for another device"},
            })
            self.assertEqual(client.responses[-1], {
                "jsonrpc": "2.0",
                "id": "srq-exec-2",
                "error": {"code": 4404, "message": "request is for another device"},
            })

        asyncio.run(_run())

    def test_fail_closed_when_no_ui_connected(self) -> None:
        bridge, conn, client, emitted = self._setup_bridge(with_ui=False)
        asyncio.run(bridge._on_frame(conn, {
            "jsonrpc": "2.0",
            "id": "srq-no-ui",
            "method": "device.exec",
            "params": {"device_id": "omher_abcdef1234", "exec_id": "e1", "grant": "g1", "command": "ls"},
        }))
        self.assertEqual(emitted, [])
        self.assertEqual(len(client.responses), 1)
        self.assertEqual(client.responses[0]["id"], "srq-no-ui")
        self.assertEqual(client.responses[0]["error"]["code"], 4403)

    def test_request_cancel_and_disconnect_expire_open_requests(self) -> None:
        bridge, conn, client, emitted = self._setup_bridge(with_ui=True)

        async def _run() -> None:
            await bridge._on_frame(conn, {
                "jsonrpc": "2.0",
                "id": "srq-cancel-1",
                "method": "device.authorize",
                "params": {"device_id": "omher_abcdef1234", "tool": "terminal", "summary": "ls"},
            })
            await bridge._on_frame(conn, {
                "jsonrpc": "2.0",
                "method": "event",
                "params": {
                    "type": "request.cancel",
                    "session_id": "sess-main-1",
                    "payload": {"id": "srq-cancel-1", "method": "device.authorize", "reason": "timeout"},
                },
            })
            self.assertEqual(emitted[-1], ("device.expired", "kami", {"request_id": "srq-cancel-1", "reason": "timeout"}))
            self.assertNotIn("srq-cancel-1", conn.device_requests)

            # Open another request and drop the connection.
            await bridge._on_frame(conn, {
                "jsonrpc": "2.0",
                "id": "srq-drop-2",
                "method": "device.authorize",
                "params": {"device_id": "omher_abcdef1234", "tool": "write_file", "summary": "edit"},
            })
            await bridge._drop(conn, emit=True, reason="closed")
            self.assertIsNone(conn.device_bridge)
            self.assertEqual(conn.device_requests, {})
            self.assertTrue(any(
                ev == "device.expired" and f.get("request_id") == "srq-drop-2" and f.get("reason") == "disconnected"
                for ev, _b, f in emitted
            ))
            self.assertEqual(client.responses, [])

        asyncio.run(_run())

    def test_broadcast_declare_reaches_peers_and_ui_disconnect_fails_closed(self) -> None:
        bridge, conn, client, _emitted = self._setup_bridge(with_ui=True)

        class _FakePeerLink:
            peer = "gpu"
            connected = True
            threads: dict[str, set[str]] = {}
            her: dict[str, str] = {}
            running: set[str] = set()
            thread_running: set[tuple[str, str]] = set()

            def __init__(self) -> None:
                self.calls: list[tuple[str, dict]] = []

            async def call(self, op: str, params: dict, timeout: float = 5.0):
                self.calls.append((op, params))
                if op == "device.declare":
                    return {"ok": True, "declared": ["remote-bot"], "unsupported": []}
                return {"ok": True}

        peer = _FakePeerLink()
        bridge.peers["gpu"] = peer  # type: ignore[assignment]

        async def _run() -> None:
            # Broadcast declare (bot omitted) fans out to connected SSH peer bridges too.
            res = await bridge.op_device_declare({"device": {"device_id": "omher_abcdef1234", "mode": "off"}})
            self.assertIn("kami", res["declared"])
            self.assertIn("gpu:remote-bot", res["declared"])
            self.assertEqual(peer.calls[-1][0], "device.declare")

            # Integer id 0 in request.cancel works cleanly.
            await bridge._on_frame(conn, {
                "jsonrpc": "2.0",
                "id": 0,
                "method": "device.authorize",
                "params": {"device_id": "omher_abcdef1234", "tool": "terminal", "summary": "id-zero"},
            })
            self.assertIn("0", conn.device_requests)
            await bridge._on_frame(conn, {
                "jsonrpc": "2.0",
                "method": "event",
                "params": {"type": "request.cancel", "payload": {"id": 0, "reason": "timeout"}},
            })
            self.assertNotIn("0", conn.device_requests)

            # Oversized device.exec command fails closed with 4500.
            await bridge._on_frame(conn, {
                "jsonrpc": "2.0",
                "id": "srq-big",
                "method": "device.exec",
                "params": {
                    "device_id": "omher_abcdef1234",
                    "exec_id": "e-big",
                    "grant": "g1",
                    "command": "x" * (300 * 1024),
                },
            })
            self.assertEqual(client.responses[-1]["id"], "srq-big")
            self.assertEqual(client.responses[-1]["error"]["code"], 4500)

            # Last UI client disconnecting fails closed all pending device.* asks with 4403.
            await bridge._on_frame(conn, {
                "jsonrpc": "2.0",
                "id": "srq-open-1",
                "method": "device.authorize",
                "params": {"device_id": "omher_abcdef1234", "tool": "terminal", "summary": "open"},
            })
            bridge.clients.clear()
            await bridge._fail_closed_device_asks("omher desktop UI disconnected")
            self.assertEqual(conn.device_requests, {})
            self.assertEqual(client.responses[-1]["id"], "srq-open-1")
            self.assertEqual(client.responses[-1]["error"]["code"], 4403)

            # Peer device event arriving while no UI is connected immediately replies 4403 to peer.
            await bridge._peer_event(peer, {
                "event": "device.authorize",
                "bot": "remote-bot",
                "request_id": "srq-peer-no-ui",
                "device_id": "omher_abcdef1234",
                "tool": "terminal",
                "summary": "peer ask",
            })
            self.assertEqual(peer.calls[-1][0], "device.respond")
            self.assertEqual(peer.calls[-1][1]["error"]["code"], 4403)

        asyncio.run(_run())

    def test_unsupported_server_request_with_id_declines_with_32601(self) -> None:
        for with_ui in (True, False):
            with self.subTest(with_ui=with_ui):
                bridge, conn, client, emitted = self._setup_bridge(with_ui=with_ui)

                async def _run() -> None:
                    await bridge._on_frame(conn, {
                        "jsonrpc": "2.0",
                        "id": "probe-1",
                        "method": "plugin.request",
                        "params": {
                            "session_id": "demo",
                            "plugin": "example",
                            "name": "ping",
                            "payload": {},
                        },
                    })
                    self.assertEqual(emitted, [])
                    self.assertEqual(len(client.responses), 1)
                    reply = client.responses[0]
                    self.assertEqual(reply["jsonrpc"], "2.0")
                    self.assertEqual(reply["id"], "probe-1")
                    self.assertEqual(reply["error"]["code"], -32601)
                    self.assertIn("plugin.request", reply["error"]["message"])

                    # Integer IDs (including 0) are echoed with exact type preserved.
                    for req_id in (0, 42):
                        await bridge._on_frame(conn, {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "method": "plugin.request",
                            "params": {},
                        })
                        self.assertEqual(client.responses[-1]["id"], req_id)
                        self.assertIs(type(client.responses[-1]["id"]), int)
                        self.assertEqual(client.responses[-1]["error"]["code"], -32601)

                asyncio.run(_run())

    def test_unsupported_notifications_and_non_requests_receive_no_reply(self) -> None:
        bridge, conn, client, emitted = self._setup_bridge(with_ui=True)

        async def _run() -> None:
            ignored_frames = [
                {"jsonrpc": "2.0", "method": "plugin.request", "params": {"name": "ping"}},
                {"jsonrpc": "2.0", "method": "unknown.notify", "params": {}},
                {"jsonrpc": "2.0", "id": None, "method": "plugin.request", "params": {}},
                {"jsonrpc": "2.0", "id": True, "method": "plugin.request", "params": {}},
                {"jsonrpc": "2.0", "id": "empty-method", "method": "", "params": {}},
                {"jsonrpc": "2.0", "id": "resp-1", "result": {"ok": True}},
                "not-a-dict",
            ]
            for frame in ignored_frames:
                await bridge._on_frame(conn, frame)
            self.assertEqual(client.responses, [])
            self.assertEqual(emitted, [])

            # Existing clarify, device.*, and event handling stay unaffected.
            await bridge._on_frame(conn, {
                "jsonrpc": "2.0",
                "id": "clarify-1",
                "method": "clarify",
                "params": {
                    "session_id": "sess-main-1",
                    "questions": [{"qid": "q1", "question": "Proceed?"}],
                },
            })
            self.assertEqual(client.responses, [])
            self.assertEqual(emitted[-1][0], "clarify.request")

            await bridge._on_frame(conn, {
                "jsonrpc": "2.0",
                "method": "event",
                "params": {"type": "sessions.changed", "session_id": "sess-main-1", "payload": {}},
            })
            self.assertEqual(client.responses, [])

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
