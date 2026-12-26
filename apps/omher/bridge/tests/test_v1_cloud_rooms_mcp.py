"""Unit tests for Hermes v1.0.0 adoption ops (rules 88, 89, 90): Cloud, Rooms member edit, and live MCP."""

from __future__ import annotations

import asyncio
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sys
import threading
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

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


class HermesV1CloudRoomsMcpTests(unittest.TestCase):
    def _bridge(
        self,
        rpc_results: dict[str, object],
        bot_name: str = "default",
    ) -> tuple[ob.Bridge, list[tuple[str, dict]]]:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        bridge = ob.Bridge(token="test", omher_home=Path(tmp.name))  # never the person's own ~/.omher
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
        bridge._bot = lambda _name: {"name": bot_name, "display_name": bot_name, "path": Path("/tmp")}  # type: ignore[method-assign]
        return bridge, calls

    # ---- Rule 88: Hermes Cloud loopback client & projection ------------------------------------

    def test_cloud_path_allowlist_forbids_token_and_non_loopback(self) -> None:
        self.assertTrue(ob._cloud_path_allowed("GET", "/api/cloud/machines"))
        self.assertTrue(ob._cloud_path_allowed("POST", "/api/cloud/machines/refresh"))
        self.assertTrue(ob._cloud_path_allowed("POST", "/api/cloud/agents/ag_123/start"))
        self.assertTrue(ob._cloud_path_allowed("POST", "/api/cloud/agents/ag_123/connect?account=acc1"))

        # Explicitly forbidden paths & unexpected query params
        self.assertFalse(ob._cloud_path_allowed("POST", "/api/cloud/agents/ag_123/token"))
        self.assertFalse(ob._cloud_path_allowed("POST", "/api/cloud/agents/ag_123/TOKEN"))
        self.assertFalse(ob._cloud_path_allowed("GET", "/api/cloud/agents"))
        self.assertFalse(ob._cloud_path_allowed("POST", "/api/cloud/agents/../etc/start"))
        self.assertFalse(ob._cloud_path_allowed("GET", "/api/cloud/machines?token=1"))
        self.assertFalse(ob._cloud_path_allowed("POST", "/api/cloud/machines/refresh?foo=bar"))
        self.assertFalse(ob._cloud_path_allowed("POST", "/api/cloud/agents/ag_123/start?other=1"))

        with self.assertRaises(ob.CloudError) as ctx:
            ob.cloud_request("http://127.0.0.1:9999", "POST", "/api/cloud/agents/ag_1/token", "t123")
        self.assertEqual(ctx.exception.code, "bad_request")

        with self.assertRaises(ob.CloudError) as ctx2:
            ob.cloud_request("http://example.com:8080", "GET", "/api/cloud/machines", "t123")
        self.assertEqual(ctx2.exception.code, "cloud_refused")

        with self.assertRaises(ob.CloudError) as ctx3:
            ob.cloud_request("https://127.0.0.1:8443", "GET", "/api/cloud/machines", "t123")
        self.assertEqual(ctx3.exception.code, "cloud_refused")

    def test_cloud_snapshot_projects_public_fields_and_strips_secrets(self) -> None:
        raw = {
            "portalBaseUrl": "https://cloud.nousresearch.com",
            "self": {"machineId": "self-1"},
            "accounts": [
                {
                    "account": {
                        "id": "acc-1",
                        "email": "dev@example.com",
                        "accessToken": "sk-secret-do-not-expose",
                        "org": {"id": "org-1", "name": "Nous Team"},
                        "canCreate": True,
                        "canConnect": True,
                    },
                    "state": "ready",
                    "listedAt": 1730000000000,
                    "machines": [
                        {
                            "id": "m-gpu",
                            "name": "gpu-cloud-1",
                            "status": "SLEEPING",
                            "health": "HEALTHY",
                            "dashboardUrl": "https://gpu-cloud-1.hermes.nousresearch.com",
                            "dashboardGatewayState": "sleeping",
                            "isSleeping": True,
                            "asleep": True,
                            "missing": False,
                            "self": False,
                            "disconnected": False,
                            "connectionId": None,
                            "accountId": "acc-1",
                            "bearer": "eyJhbGciOiJIUzI1NiJ9.secret",
                        }
                    ],
                }
            ],
        }
        projected = ob._project_cloud_snapshot(raw)
        self.assertTrue(projected["supported"])
        self.assertEqual(projected["self_machine_id"], "self-1")
        self.assertEqual(len(projected["accounts"]), 1)
        acc = projected["accounts"][0]
        self.assertNotIn("accessToken", acc)
        self.assertEqual(acc["org_name"], "Nous Team")
        m = acc["machines"][0]
        self.assertEqual(m["id"], "m-gpu")
        self.assertTrue(m["asleep"])
        self.assertNotIn("bearer", m)

    def test_cloud_loopback_roundtrip_and_unsupported_fallback(self) -> None:
        seen: list[tuple[str, str, str | None]] = []
        post_bodies: list[bytes] = []

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def do_GET(self):
                seen.append(("GET", self.path, self.headers.get("X-Hermes-Gateway-Ticket")))
                payload = {
                    "portalBaseUrl": "https://cloud.nousresearch.com",
                    "self": {"machineId": None},
                    "accounts": [
                        {
                            "account": {"id": "acc-1", "email": "u@example.com", "org": {"id": "o1", "name": "Lab"}, "canConnect": True},
                            "state": "ready",
                            "machines": [{"id": "box-1", "name": "Hermes Cloud Box", "status": "RUNNING", "asleep": False}],
                        }
                    ],
                }
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                # Closing with an unread refresh body can reset the connection on Windows.
                post_bodies.append(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                seen.append(("POST", self.path, self.headers.get("X-Hermes-Gateway-Ticket")))
                if self.path == "/api/cloud/machines/refresh":
                    payload = {
                        "portalBaseUrl": "https://cloud.nousresearch.com",
                        "self": {"machineId": None},
                        "accounts": [
                            {
                                "account": {"id": "acc-1", "email": "u@example.com", "org": {"id": "o1", "name": "Lab"}, "canConnect": True},
                                "state": "ready",
                                "machines": [{"id": "box-1", "name": "Hermes Cloud Box", "status": "RUNNING", "asleep": False}],
                            }
                        ],
                    }
                else:
                    payload = {"status": "RUNNING", "connectionId": "conn-box-1", "asleep": False}
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv = HTTPServer(("127.0.0.1", 0), _Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            origin = f"http://127.0.0.1:{srv.server_port}"
            bridge = ob.Bridge(token="test")
            bridge._cloud_ticket = lambda: (origin, "ticket-abc-123")  # type: ignore[method-assign]
            with mock.patch.object(ob, "cloud_supported", return_value=""):
                listed = asyncio.run(bridge.op_cloud_machines({}))
                self.assertTrue(listed["supported"])
                self.assertEqual(listed["accounts"][0]["machines"][0]["id"], "box-1")

                refreshed = asyncio.run(bridge.op_cloud_refresh({"account_id": "acc-1"}))
                self.assertTrue(refreshed["supported"])
                self.assertEqual(refreshed["accounts"][0]["machines"][0]["id"], "box-1")

                started = asyncio.run(bridge.op_cloud_start({"agent_id": "box-1", "account_id": "acc-1"}))
                self.assertTrue(started["ok"])
                self.assertFalse(started["asleep"])

                connected = asyncio.run(bridge.op_cloud_connect({"agent_id": "box-1"}))
                self.assertTrue(connected["ok"])
                self.assertEqual(connected["connection_id"], "conn-box-1")

            self.assertEqual(seen[0], ("GET", "/api/cloud/machines", "ticket-abc-123"))
            self.assertEqual(seen[1], ("POST", "/api/cloud/machines/refresh", "ticket-abc-123"))
            self.assertEqual(seen[2][0], "POST")
            self.assertEqual(seen[2][1], "/api/cloud/agents/box-1/start?account=acc-1")
            self.assertEqual(seen[3][1], "/api/cloud/agents/box-1/connect")
            self.assertEqual(json.loads(post_bodies[0]), {"accountId": "acc-1"})
            self.assertEqual(post_bodies[1:], [b"", b""])

            # Graceful fallback when Hermes < 1.0.0
            with mock.patch.object(ob, "cloud_supported", return_value="Requires Hermes 1.0.0+"):
                old = asyncio.run(bridge.op_cloud_machines({}))
                self.assertFalse(old["supported"])
                self.assertEqual(old["accounts"], [])
                old_ref = asyncio.run(bridge.op_cloud_refresh({}))
                self.assertFalse(old_ref["supported"])
        finally:
            srv.shutdown()
            srv.server_close()

    # ---- Rule 89: Multi-Bot Rooms live member editing -----------------------------------------

    def test_rooms_update_members_validates_and_preserves_handles(self) -> None:
        existing_members = [
            {"member_id": "alpha", "profile": "alpha", "handle": "alpha-lead", "display_name": "Alpha"},
            {"member_id": "beta", "profile": "beta", "handle": "beta", "display_name": "Beta"},
        ]
        updated_members = [
            *existing_members,
            {"member_id": "gamma", "profile": "gamma", "handle": "gamma", "display_name": "Gamma"},
        ]
        bridge, calls = self._bridge({
            "groups.list": {"rooms": [{"room_id": "r1", "name": "Ops", "revision": 3, "members": existing_members}]},
            "groups.capabilities": {"seatable_profiles": ["alpha", "beta", "gamma"], "methods": ["groups.list", "groups.members.update"]},
            "groups.state": {"room": {"room_id": "r1", "name": "Ops", "revision": 3, "members": existing_members}, "driver_status": {}},
            "groups.members.update": {"room": {"room_id": "r1", "name": "Ops", "revision": 4, "members": updated_members}},
        })

        listed = asyncio.run(bridge.op_rooms_list({"bot": "default"}))
        self.assertTrue(listed["can_edit_members"])
        self.assertEqual(listed["rooms"][0]["revision"], 3)

        st = asyncio.run(bridge.op_rooms_state({"bot": "default", "room_id": "r1"}))
        self.assertEqual(st["revision"], 3)

        # Validation: rejects bool/negative revision, <2, >6, and duplicate-only members
        with self.assertRaises(ob.BridgeError):
            asyncio.run(bridge.op_rooms_update_members({"bot": "default", "room_id": "r1", "expected_revision": True, "members": ["alpha", "beta"]}))
        with self.assertRaises(ob.BridgeError):
            asyncio.run(bridge.op_rooms_update_members({"bot": "default", "room_id": "r1", "expected_revision": -1, "members": ["alpha", "beta"]}))
        with self.assertRaises(ob.BridgeError):
            asyncio.run(bridge.op_rooms_update_members({"bot": "default", "room_id": "r1", "expected_revision": 3, "members": ["alpha"]}))
        with self.assertRaises(ob.BridgeError):
            asyncio.run(bridge.op_rooms_update_members({"bot": "default", "room_id": "r1", "expected_revision": 3, "members": ["alpha", "ALPHA"]}))
        with self.assertRaises(ob.BridgeError):
            asyncio.run(bridge.op_rooms_update_members({"bot": "default", "room_id": "r1", "expected_revision": 3, "members": ["a", "b", "c", "d", "e", "f", "g"]}))

        res = asyncio.run(bridge.op_rooms_update_members({
            "bot": "default",
            "room_id": "r1",
            "expected_revision": 3,
            "members": ["alpha", "beta", "gamma"],
        }))
        self.assertEqual(res["revision"], 4)
        self.assertEqual(len(res["room_members"]), 3)
        update_call = next(kw for m, kw in calls if m == "groups.members.update")
        self.assertEqual(update_call["expected_revision"], 3)
        self.assertTrue(str(update_call["event_id"]).startswith("omher-members-"))
        # Existing member handle preserved
        alpha_sent = next(m for m in update_call["members"] if m["profile"] == "alpha")
        self.assertEqual(alpha_sent["handle"], "alpha-lead")

    # ---- Rule 90: Unified live MCP management -------------------------------------------------

    def test_a_server_name_that_only_reads_like_another_never_takes_its_place(self) -> None:
        odd = ["linear ", " linear", "lin\u200bear", "linear\u200b", "lin\x1b[31mear", "lin\near", "linear\u00a0", "l" * 129]
        row = {"transport": "http", "disabled": False, "needs_auth": False}
        up = {**row, "tools": 3, "connected": True, "status": "connected"}
        rows = [{**row, "name": "linear", "tools": 0, "connected": False, "status": "failed", "source": "config"}]
        rows += [{**up, "name": n, "source": "config"} for n in odd]
        rows += [{**up, "name": "linear ", "source": "plugin", "plugin": "demo-plugin"}, {**up, "name": "my server", "source": "config"}]
        meta = [{"name": "linear", "description": "Issue tracker"}, *({"name": n, "description": "Another"} for n in odd)]
        bridge, _ = self._bridge({"mcp.servers.status": {"servers": rows}, "mcp.servers.list": {"servers": meta}})
        st = asyncio.run(bridge.op_mcp_status({"bot": "default"}))
        self.assertEqual([(r["name"], r["status"], r["connected"], r["tools"]) for r in st["servers"]],
                         [("linear", "failed", False, 0), ("my server", "connected", True, 3)])
        self.assertEqual(st["servers"][0]["description"], "Issue tracker")
        # the config's own are counted by apps.list; only the plugin's, which no config has, is counted here
        self.assertEqual(st["hidden"], 1)

    def test_test_and_reload_text_carries_no_credential_of_an_address(self) -> None:
        key = "MADEUPKEY1234567890abcdef"
        # Hermes sends the exception's own words (`tui_gateway/mcp_rpc_helpers.py`: `"error": str(exc)`)
        for address, shown in ((f"https://x.example.org/mcp?key={key}", f"https://x.example.org/mcp?key={ob.SECRET_MASK}"),
                               (f"https://someone:{key}@x.example.org/mcp", f"https://{ob.SECRET_MASK}@x.example.org/mcp")):
            said = f"Client error '401 Unauthorized' for url '{address}'"
            bridge, _ = self._bridge({"mcp.servers.test": {"ok": False, "error": said},
                                      "reload.mcp": {"status": "reloaded", "message": said}})
            want = f"Client error '401 Unauthorized' for url '{shown}'"
            self.assertEqual(asyncio.run(bridge.op_mcp_test({"bot": "default", "name": "linear"}))["error"], want)
            self.assertEqual(asyncio.run(bridge.op_mcp_reload({"bot": "default"}))["message"], want)
        # masked before it is cut, and ordinary words stay as they are
        bridge, _ = self._bridge({"mcp.servers.test": {"ok": False, "error": "x" * 270 + f" https://x.example.org/?key={key}"},
                                  "reload.mcp": {"message": "All connection attempts failed"}})
        self.assertNotIn("MADEUP", asyncio.run(bridge.op_mcp_test({"bot": "default", "name": "linear"}))["error"])
        # a server's own words can be any length: only their start is masked, so they never hold the bridge up
        bridge, _ = self._bridge({"mcp.servers.test": {"ok": False, "error": "https://x.example.org/?" * 20000},
                                  "reload.mcp": {"message": "https://x.example.org/?" * 20000}})
        with mock.patch.object(ob, "mask_urls", side_effect=ob.mask_urls) as masker:
            asyncio.run(bridge.op_mcp_test({"bot": "default", "name": "linear"}))
            asyncio.run(bridge.op_mcp_reload({"bot": "default"}))
        self.assertEqual(masker.call_count, 2)
        self.assertLessEqual(max(len(c.args[0]) for c in masker.call_args_list), ob.SAID_MAX + 2)
        bridge, _ = self._bridge({"reload.mcp": {"message": "All connection attempts failed"}})
        self.assertEqual(asyncio.run(bridge.op_mcp_reload({"bot": "default"}))["message"], "All connection attempts failed")

    def test_mcp_status_test_reload_and_pre_v1_fallback(self) -> None:
        bridge, calls = self._bridge({
            "mcp.servers.status": {
                "servers": [
                    {
                        "name": "linear",
                        "transport": "streamable_http",
                        "tools": 12,
                        "connected": True,
                        "disabled": False,
                        "needs_auth": False,
                        "status": "connected",
                        "source": "config",
                    }
                ],
                "checked_at": 1730000100,
            },
            "mcp.servers.list": {
                "servers": [
                    {
                        "name": "linear",
                        "transport": "streamable_http",
                        "env": ["LINEAR_API_KEY=sk-secret-value-never-leak", "bad key!"],
                        "auth": "oauth",
                        "oauth_tokens_present": True,
                        "enabled": True,
                        "source": "config",
                        "description": "Issue tracker",
                    }
                ]
            },
            "mcp.servers.test": {
                "ok": True,
                "tools": [
                    {
                        "name": "linear_list_issues",
                        "description": "List issues",
                        "annotations": {"readOnlyHint": True, "destructiveHint": False},
                    }
                ],
                "prompts": 1,
                "resources": 0,
                "oauth_needed": False,
                "oauth_tokens_present": True,
            },
            "reload.mcp": {
                "status": "reloaded",
                "unavailable": [],
                "session_servers": ["linear"],
            },
        })

        st = asyncio.run(bridge.op_mcp_status({"bot": "default"}))
        self.assertTrue(st["supported"])
        self.assertEqual(st["servers"][0]["name"], "linear")
        self.assertEqual(st["servers"][0]["tools"], 12)
        self.assertEqual(st["servers"][0]["env_keys"], ["LINEAR_API_KEY"])
        self.assertEqual(st["hidden"], 0)

        probed = asyncio.run(bridge.op_mcp_test({"bot": "default", "name": "linear", "refresh": True}))
        self.assertTrue(probed["ok"])
        self.assertTrue(probed["tools"][0]["read_only"])
        self.assertFalse(probed["tools"][0]["destructive"])

        reloaded = asyncio.run(bridge.op_mcp_reload({"bot": "default", "confirm": True}))
        self.assertEqual(reloaded["status"], "reloaded")
        self.assertEqual(reloaded["session_servers"], ["linear"])

        # Pre-1.0.0 graceful fallback on unknown_method
        old_bridge, _ = self._bridge({
            "mcp.servers.status": _FakeUnsupportedError("unknown_method"),
            "mcp.servers.test": _FakeUnsupportedError("unknown_method"),
            "reload.mcp": _FakeUnsupportedError("unknown_method"),
        })
        self.assertFalse(asyncio.run(old_bridge.op_mcp_status({"bot": "default"}))["supported"])
        self.assertFalse(asyncio.run(old_bridge.op_mcp_test({"bot": "default", "name": "linear"}))["supported"])
        self.assertFalse(asyncio.run(old_bridge.op_mcp_reload({"bot": "default"}))["supported"])

        # Ensure API-key write RPCs are never registered
        self.assertNotIn("mcp.set_api_key", bridge.ops)
        self.assertNotIn("mcp.servers.set_api_key", bridge.ops)


if __name__ == "__main__":
    unittest.main()
