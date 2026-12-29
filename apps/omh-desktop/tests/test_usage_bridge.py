"""The renderer can read usage for its own connection without a gateway passthrough."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

from bridge import Connection
from protocol import DesktopClient, GatewayUnavailable


class UsageBridgeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.home = self.root / ".hermes" / "profiles" / "work"
        self.home.mkdir(parents=True)
        env = {"HOME": str(self.root), "HERMES_HOME": str(self.home), "OMH_HOME": str(self.root / "omh")}
        self.client = Mock(spec=DesktopClient)
        self.connection = Connection(self.client, env, {"profile": "work"}, Mock())
        self.addCleanup(self.connection.close)

    def open_session(self):
        self.client.call.return_value = {"session_id": "live", "stored_session_id": "stored"}
        self.connection.handle("session.create", {"project": "folder", "cwd": str(self.root)})
        self.client.call.reset_mock()

    def test_spend_passes_only_the_connected_home_and_makes_no_gateway_call(self):
        snapshot = {"providers": [], "truncated": False, "unavailable": False}
        with patch("provider_spend.provider_spend", return_value=snapshot) as read:
            for params in ({"profile": "other"}, {"home": str(self.root)}, {"path": "state.db"},
                           {"session_id": "foreign"}, {"refresh": True}):
                with self.subTest(params=params), self.assertRaises(ValueError):
                    self.connection.handle("providers.spend", params)
            read.assert_not_called()
            self.assertEqual(self.connection.handle("providers.spend", {}), snapshot)
            read.assert_called_once_with(self.home)
        self.client.call.assert_not_called()

    def test_usage_is_bound_to_a_live_session_and_cannot_invoke_internal_reads(self):
        self.open_session()
        for params in ({"session_id": "foreign"}, {"session_id": "stored"}, {"session_id": None},
                       {"session_id": "live", "provider": "other"}, {"profile": "other"},
                       {"path": str(self.root)}, {"home": str(self.root)}, {"picker_usage": True}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.connection.handle("providers.usage", params)
        for method in ("usage.bars", "session.account_usage"):
            with self.subTest(method=method), self.assertRaises(ValueError):
                self.connection.handle(method, {"session_id": "live"})
        self.client.call.assert_not_called()

    def test_session_refresh_reads_only_advertised_picker_usage_and_scoped_credits(self):
        self.open_session()
        catalog = {"provider": "nous", "providers": [
            {"slug": "nous"}, {"slug": "extra", "usage": {"on_demand": True}},
        ]}
        self.client.call.side_effect = [
            catalog, catalog,
            {"providers": [{"slug": "extra", "usage": {"on_demand": True, "windows": [
                {"label": "Session", "used_percent": 31}]}}]},
            {"nous_route": True, "lines": ["private"], "nous_usage": {"available": True, "total_spendable_usd": 8}},
        ]
        params = {"session_id": "live"}
        initial = self.connection.handle("providers.usage", params)
        self.assertTrue(initial["available"])
        self.client.call.assert_called_once_with("model.options", params, timeout=10)
        result = self.connection.handle("providers.usage", {**params, "refresh": True})
        accounts = {account["provider"]: account for account in result["accounts"]}
        self.assertEqual(accounts["extra"]["windows"][0]["used_percent"], 31)
        self.assertEqual(accounts["nous"]["credits"], {"total_spendable_usd": 8})
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(self.client.call.call_args_list, [
            call("model.options", params, timeout=10),
            call("model.options", params, timeout=10),
            call("model.options", {**params, "picker_usage": True}, timeout=10),
            call("session.account_usage", params, timeout=10),
        ])

    def test_profile_refresh_works_without_opening_a_session(self):
        self.client.call.side_effect = [
            {"providers": []}, {"available": True, "total_spendable_display": "$12.50"},
        ]
        result = self.connection.handle("providers.usage", {"refresh": True})
        self.assertEqual(result["accounts"][0]["credits"], {"total_spendable_usd": 12.5})
        self.assertEqual(self.client.call.call_args_list, [
            call("model.options", {}, timeout=10), call("usage.bars", {}, timeout=10),
        ])


class UsageGatewayFrameTests(unittest.TestCase):
    def test_desktop_reads_serialize_each_valid_frame_once_with_its_waiter(self):
        client = DesktopClient(None)
        waiting = set()
        with patch.object(client, "_write") as write:
            for method, params in (
                ("usage.bars", {}), ("session.account_usage", {"session_id": "live"}),
                ("model.options", {"picker_usage": True}),
                ("model.options", {"session_id": "live", "picker_usage": True}),
                ("model.options", {"session_id": "live", "include_unconfigured": True}),
            ):
                with self.subTest(method=method, params=params):
                    before = waiting.copy()
                    request = client._send_call(method, params, waiting)
                    self.assertEqual(waiting - before, {request})
                    write.assert_called_once_with({"jsonrpc": "2.0", "id": request, "method": method, "params": params})
                    write.reset_mock()

    def test_invalid_reads_never_write_or_register_a_waiter(self):
        client = DesktopClient(None)
        invalid = [
            ("usage.bars", {"session_id": "live"}), ("usage.bars", {"profile": "other"}),
            ("session.account_usage", {}), ("session.account_usage", {"session_id": "live", "provider": "other"}),
            ("model.options", {"picker_usage": True, "include_unconfigured": True}),
            ("model.options", {"picker_usage": True, "refresh": True}),
            ("model.options", {"picker_usage": True, "path": "other"}),
            ("model.options", {"session_id": "live", "path": "other"}),
        ]
        for value in (False, 1, "true", None):
            invalid.append(("model.options", {"picker_usage": value}))
        for sid in (None, True, "", " ", "bad\x00id", "x" * 513):
            invalid.append(("session.account_usage", {"session_id": sid}))
            invalid.append(("model.options", {"session_id": sid, "picker_usage": True}))
        with patch.object(client, "_write") as write:
            for method, params in invalid:
                with self.subTest(method=method, params=params):
                    waiting = set()
                    with self.assertRaises(ValueError):
                        client._send_call(method, params, waiting)
                    self.assertEqual(waiting, set())
            write.assert_not_called()

    def test_disconnect_during_picker_read_releases_only_its_own_waiter(self):
        client = DesktopClient(None)
        waiting = {-1}
        with patch.object(client, "_write", side_effect=GatewayUnavailable("closed")):
            with self.assertRaises(GatewayUnavailable):
                client._send_call("model.options", {"picker_usage": True}, waiting)
        self.assertEqual(waiting, {-1})
