"""Phone remote-web guard: connections tagged `X-Omher-Client: phone` (added by `remote/server.mjs`)
may ask only for the ops `remote/phone-allow.json` names (`PHONE_OPS`), while desktop connections
remain unchanged."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402


class _FakeHeaders:
    def __init__(self, pairs: list[tuple[str, str]]):
        self._pairs = [(k.lower(), v) for k, v in pairs]

    def get_all(self, name: str) -> list[str]:
        low = name.lower()
        return [v for k, v in self._pairs if k == low]

    def get(self, name: str, default: str = "") -> str:
        vals = self.get_all(name)
        return vals[0] if vals else default


class _FakeWs:
    def __init__(self, headers: list[tuple[str, str]] | None = None):
        self.request = SimpleNamespace(headers=_FakeHeaders(headers or []))
        self.sent: list[dict] = []

    async def send(self, payload: str) -> None:
        self.sent.append(json.loads(payload))


class _BrokenHeaders:
    def get_all(self, _name: str):
        raise RuntimeError("corrupt headers")


class PhoneBridgeGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.bridge = ob.Bridge(token="test-token", hermes_home=Path(self._tmp.name), eager=False, brief_setup=False)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_phone_ops_are_the_allow_list_and_real_ops(self) -> None:
        allow = json.loads((HERE.parent.parent / "remote" / "phone-allow.json").read_text(encoding="utf-8"))
        self.assertEqual(self.bridge.PHONE_OPS, frozenset(n for g in allow["ops"] for n in g["names"]))
        self.assertEqual(self.bridge.PHONE_OPS - set(self.bridge.ops), frozenset())

    def test_phone_ws_refuses_every_other_op_and_runs_none(self) -> None:
        ws = _FakeWs([("X-Omher-Client", "phone")])
        ran: list[str] = []

        def spy(op):
            async def fn(_frame):
                ran.append(op)
                return {}
            return fn

        self.bridge.ops = {op: spy(op) for op in self.bridge.ops}
        others = sorted(set(self.bridge.ops) - self.bridge.PHONE_OPS)
        for named in ("term.git_status", "term_queue.add", "accounts.add", "panel.terminal", "files.read", "bots.delete",
                      "computer.grant", "device.declare", "runs.node_session_sub", "rooms.create", "folder.open",
                      "apps.list", "apps.login", "apps.remove", "mcp.reload", "accounts.set_active", "machines.set", "cloud.connect",
                      "peers.attach", "peers.detach", "fallback.set"):
            self.assertIn(named, others)
        for op in [*others, "secure.ready", "secure.respond", "an.op_added_tomorrow", ""]:
            ws.sent.clear()
            asyncio.run(self.bridge._handle_frame(ws, json.dumps({"id": f"req-{op}", "op": op, "bot": "peer:kami"})))
            self.assertEqual(ws.sent, [{"id": f"req-{op}", "ok": False,
                                        "error": {"code": "forbidden", "message": f"{op} is not available from a phone"}}])
        self.assertEqual(ran, [])

    def test_malformed_header_container_fails_closed_as_phone(self) -> None:
        ws = SimpleNamespace(request=SimpleNamespace(headers=_BrokenHeaders()), sent=[])
        self.assertTrue(self.bridge._is_phone_ws(ws))

    def test_desktop_ws_is_not_treated_as_phone(self) -> None:
        ws = _FakeWs([])
        self.assertFalse(self.bridge._is_phone_ws(ws))
        asyncio.run(self.bridge._handle_frame(ws, json.dumps({"id": "d-1", "op": "bots.delete"})))
        self.assertEqual(len(ws.sent), 1)
        # Reaches the handler (bad_request / not_found) instead of being rejected with phone `forbidden`.
        self.assertNotEqual(ws.sent[0]["error"]["code"], "forbidden")

    def test_phone_ws_still_allows_read_ops(self) -> None:
        ws = _FakeWs([("X-Omher-Client", "Phone")])
        self.assertTrue(self.bridge._is_phone_ws(ws))
        asyncio.run(self.bridge._handle_frame(ws, json.dumps({"id": "r-1", "op": "bots.list"})))
        self.assertEqual(len(ws.sent), 1)
        self.assertTrue(ws.sent[0]["ok"])


if __name__ == "__main__":
    unittest.main()
