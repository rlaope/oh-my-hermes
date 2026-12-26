"""Phone remote-web guard: connections tagged `X-Omher-Client: phone` (added by `remote/server.mjs`)
are refused destructive or host-privilege bridge ops (`PHONE_REFUSED_OPS`), while desktop connections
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

    def test_phone_ws_refuses_all_phone_refused_ops(self) -> None:
        ws = _FakeWs([("X-Omher-Client", "phone")])
        self.assertTrue(self.bridge._is_phone_ws(ws))
        self.assertIn("connections.status", self.bridge.PHONE_REFUSED_OPS)
        for op in sorted(self.bridge.PHONE_REFUSED_OPS):
            ws.sent.clear()
            asyncio.run(self.bridge._handle_frame(ws, json.dumps({"id": f"req-{op}", "op": op})))
            self.assertEqual(len(ws.sent), 1, op)
            reply = ws.sent[0]
            self.assertEqual(reply["id"], f"req-{op}")
            self.assertFalse(reply["ok"])
            self.assertEqual(reply["error"]["code"], "forbidden")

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
