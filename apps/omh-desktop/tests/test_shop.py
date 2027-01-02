"""Plugin changes keep Hermes' own checks and never approve anything for the person."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

from omh.tui.gateway import GatewayCallError, GatewayTimeout
import protocol
from shop import Shop

SHA, HASH = "a" * 40, "b" * 64


def entry(name, tier, **extra):
    return {"name": name, "title": name.title(), "description": "", "tier": tier, "category": "tools",
            "repo": f"https://github.com/{name}-org/{name}", **extra}


class TestShop(unittest.TestCase):
    def setUp(self):
        self.calls, self.answers = [], {}
        self.shop = Shop(self.gateway, {"HOME": "/nowhere"})
        rows = [entry("curated", "official", image="https://github.com/a/b/raw/c.png"), entry("made", "community")]
        with patch("shop.plugin_shop", return_value={"source": "live", "plugins": rows}):
            self.shop.handle("plugins.catalog", {})
        self.answers["inspect"] = {"ok": True, "agent": True, "desktop": False, "sha": SHA}

    def gateway(self, method, params, timeout=None):
        self.calls.append((method, dict(params)))
        answer = self.answers.get(params.get("action"), {"ok": True})
        if isinstance(answer, Exception):
            raise answer
        return answer(params) if callable(answer) else answer

    def actions(self):
        return [params["action"] for _, params in self.calls]

    def test_a_curated_plugin_with_nothing_to_approve_installs_in_one_press(self):
        self.answers["install"] = {"ok": True, "missing_env": ["EXAMPLE_KEY"], "restart_required": True}
        self.assertEqual(self.shop.handle("plugins.install", {"name": "curated"}),
                         {"ok": True, "missing_env": ["EXAMPLE_KEY"], "warnings": [], "restart": True})
        # Even with nothing to approve, only the commit that was inspected may be installed.
        self.assertEqual(self.calls[-1], ("plugins.manage", {
            "action": "install", "catalog_name": "curated", "enable": True, "inspected_sha": SHA}))

    def test_every_install_names_the_inspected_commit_and_a_moved_one_is_refused(self):
        client = protocol.DesktopClient(None)
        install = {"action": "install", "catalog_name": "curated", "enable": True}
        with patch.object(client, "_write") as write:
            for params in (install, {**install, "inspected_sha": "main"}, {**install, "inspected_sha": None},
                           {"action": "update", "name": "curated", "inspected_sha": SHA}):
                with self.subTest(params=params), self.assertRaises(ValueError):
                    client._send_call("plugins.manage", params, set())
            write.assert_not_called()
            client._send_call("plugins.manage", {**install, "inspected_sha": SHA}, set())
            write.assert_called_once()
        self.answers["install"] = GatewayCallError("plugins.manage", 5026, "moved", {"reason": "source_moved"})
        self.assertEqual(self.shop.handle("plugins.install", {"name": "curated"})["reason"], "moved")

    def test_what_hermes_warns_about_is_passed_on(self):
        self.answers["inspect"]["warnings"] = ["Known issue: slow start", "", 4]
        review = self.shop.handle("plugins.review", {"name": "made"})
        self.assertEqual(review["warnings"], ["Known issue: slow start"])
        self.answers["install"] = {"ok": True, "warnings": ["Scan: reads files"]}
        result = self.shop.handle("plugins.install", {"name": "made", "approved": SHA})
        self.assertEqual(result["warnings"], ["Scan: reads files"])

    def test_community_plugins_and_requested_permissions_wait_for_the_exact_review(self):
        result = self.shop.handle("plugins.install", {"name": "made"})
        self.assertEqual((result["reason"], self.actions()), ("confirm", ["inspect"]))
        # Another commit is not what the person saw.
        again = self.shop.handle("plugins.install", {"name": "made", "approved": "c" * 40})
        self.assertEqual((again["reason"], self.actions()), ("confirm", ["inspect"]))
        self.assertTrue(self.shop.handle("plugins.install", {"name": "made", "approved": SHA})["ok"])

        self.answers["inspect"]["capabilities"] = {"declared": ["host"], "hash": HASH,
                                                   "descriptions": {"host": "Runs commands"}}
        result = self.shop.handle("plugins.install", {"name": "curated"})
        self.assertEqual((result["reason"], result["review"]["capabilities"]), ("confirm", ["Runs commands"]))
        self.assertNotIn("install", self.actions()[-1:])
        self.shop.handle("plugins.install", {"name": "curated", "approved": SHA})
        self.assertEqual(self.calls[-1][1]["capability_consent"], {"sha": SHA, "hash": HASH})

    def test_a_plugin_for_another_app_and_hermes_refusals_change_nothing(self):
        self.answers["inspect"]["agent"] = False
        self.assertEqual(self.shop.handle("plugins.install", {"name": "curated"})["reason"], "other_app")
        self.assertEqual(self.actions(), ["inspect"])
        self.answers["inspect"]["agent"] = True
        for error, reason in (
            (GatewayCallError("plugins.manage", 5026, "Security scan blocked plugin install: x\n\nreport"), "scan"),
            (GatewayCallError("plugins.manage", 5026, "Already there", {"reason": "exists"}), "exists"),
            (GatewayCallError("plugins.manage", 5026, "git failed\nsecond line"), "failed"),
            (GatewayTimeout("plugins.manage", 1), "timeout"),
        ):
            with self.subTest(reason=reason):
                self.answers["install"] = error
                result = self.shop.handle("plugins.install", {"name": "curated"})
                self.assertEqual((result["ok"], result["reason"]), (False, reason))
                self.assertNotIn("\n", result.get("detail", ""))
                self.assertFalse(any("force" in params for _, params in self.calls))

    def test_updates_show_added_permissions_before_they_are_accepted(self):
        self.answers["list"] = {"plugins": [
            {"key": "curated", "name": "curated", "status": "enabled", "source": "git", "install_dir": "/private/x"},
            {"key": "web", "name": "web", "status": "not enabled", "source": "bundled"},
        ]}
        rows = self.shop.installed()["plugins"]
        self.assertEqual([row["enabled"] for row in rows], [True, False])
        self.assertNotIn("install_dir", rows[0])
        self.answers["update"] = {"ok": False, "consent_required": True, "sha": SHA, "delta_lines": ["adds a hook"]}
        offered = self.shop.handle("plugins.update", {"key": "curated"})
        self.assertEqual(offered["review"], {"sha": SHA, "capabilities": ["adds a hook"]})
        self.assertNotIn("accept_capabilities", self.calls[-1][1])
        with self.assertRaises(ValueError):
            self.shop.handle("plugins.update", {"key": "curated", "approved": "d" * 40})
        self.shop.handle("plugins.update", {"key": "curated"})
        before = len(self.calls)
        self.answers["update"] = lambda params: {"ok": True} if params.get("accept_capabilities") else {
            "ok": False, "consent_required": True, "sha": SHA, "delta_lines": ["adds a hook"]}
        self.assertTrue(self.shop.handle("plugins.update", {"key": "curated", "approved": SHA})["ok"])
        self.assertEqual([params.get("accept_capabilities") for _, params in self.calls[before:]], [None, True])

        # The update moved on after the person read it: nothing is accepted, the new one is shown.
        self.shop.handle("plugins.update", {"key": "curated"})
        before = len(self.calls)
        self.answers["update"] = {"ok": False, "consent_required": True, "sha": "e" * 40, "delta_lines": ["runs commands"]}
        again = self.shop.handle("plugins.update", {"key": "curated", "approved": SHA})
        self.assertEqual((again["reason"], again["review"]), ("confirm", {"sha": "e" * 40, "capabilities": ["runs commands"]}))
        self.assertEqual(["accept_capabilities" in params for _, params in self.calls[before:]], [False])
        # It no longer asks for anything, and the first question already updated it.
        self.answers["update"] = {"ok": True}
        self.assertTrue(self.shop.handle("plugins.update", {"key": "curated", "approved": "e" * 40})["ok"])
        self.assertNotIn("accept_capabilities", self.calls[-1][1])
        self.answers["update"] = {"ok": False, "scan_blocked": True, "scan_verdict": "caution"}
        self.assertEqual(self.shop.handle("plugins.update", {"key": "curated"}), {"ok": False, "reason": "scan"})

    def test_only_listed_names_and_keys_are_accepted(self):
        self.answers["list"] = {"plugins": [{"key": "web", "name": "web", "status": "enabled", "source": "bundled"}]}
        self.shop.installed()
        before = len(self.calls)
        for method, params in (
            ("plugins.install", {"name": "unknown"}), ("plugins.install", {"name": ["curated"]}),
            ("plugins.install", {"name": "curated", "force": True}), ("plugins.remove", {"key": "web"}),
            ("plugins.update", {"key": "web"}), ("plugins.toggle", {"key": "other", "enable": True}),
            ("plugins.toggle", {"key": "web", "enable": 1}), ("plugins.images", {"kind": "url", "ids": []}),
            ("plugins.images", {"kind": "owner", "ids": ["curated"] * 99}),
            ("plugins.images", {"kind": "banner", "ids": ["curated"] * 5}),
        ):
            with self.subTest(method=method, params=params), self.assertRaises(ValueError):
                self.shop.handle(method, params)
        self.assertEqual(len(self.calls), before)

    def test_pictures_are_named_by_plugin_and_resolved_from_the_catalog(self):
        with patch("shop.shop_images.images", return_value={}) as images:
            self.shop.handle("plugins.images", {"kind": "owner", "ids": ["curated", "https://example.org/x.png"]})
            self.assertEqual(images.call_args.args[2], {"curated": "https://github.com/curated-org.png?size=96"})
            self.shop.handle("plugins.images", {"kind": "banner", "ids": ["curated", "made"]})
            self.assertEqual(images.call_args.args[2], {"curated": "https://github.com/a/b/raw/c.png"})


if __name__ == "__main__":
    unittest.main()
