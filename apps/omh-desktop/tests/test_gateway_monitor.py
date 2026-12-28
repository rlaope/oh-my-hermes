"""Cross-profile snapshots are isolated from chat and discarded on close."""

from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

from gateway_monitor import GatewayMonitor


class TestGatewayMonitor(unittest.TestCase):
    def test_revisions_lazy_profile_discovery_and_private_documents(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp).resolve()
            (home / "SOUL.md").write_text("not part of the inventory")
            records = {"default": {"home": str(home)}}
            calls = []

            def discover():
                calls.append(1)
                return SimpleNamespace(profiles=records.copy())

            monitor = GatewayMonitor(discover)
            self.assertFalse(calls)
            first = monitor.read("gateway.snapshot", {})
            self.assertEqual(monitor.read("gateway.status", {}), {"bots": first["bots"]})
            self.assertNotIn("not part", str(first))
            self.assertNotIn(str(home), str(first))
            self.assertEqual(monitor.read("gateway.snapshot", {"revision": first["revision"]}), {"unchanged": True})
            self.assertEqual(len(calls), 1)
            doc = monitor.read("gateway.document", {"profile": "default", "name": "SOUL.md"})
            self.assertEqual(doc["text"], "not part of the inventory")
            records.clear()
            after = monitor.read("gateway.snapshot", {"refresh": True, "revision": first["revision"]})
            self.assertEqual(after["bots"], [])
            with self.assertRaises(ValueError):
                monitor.read("gateway.document", {"profile": "default", "name": "SOUL.md"})
            monitor.read("gateway.close", {})
            reopened = monitor.read("gateway.snapshot", {"revision": after["revision"]})
            self.assertNotEqual(after["revision"], reopened["revision"])

    def test_reject_unlisted_methods_and_foreign_handles(self):
        monitor = GatewayMonitor(lambda: SimpleNamespace(profiles={}))
        for method, payload in [("gateway.history", {"id": "../path"}), ("gateway.history", {"id": []}),
                                ("gateway.document", {"profile": [], "name": "USER.md"}),
                                ("gateway.restart", {})]:
            with self.assertRaises(ValueError):
                monitor.read(method, payload)
