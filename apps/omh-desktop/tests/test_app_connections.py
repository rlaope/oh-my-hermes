"""App connections stay with the person: nothing is created, opened or removed they did not ask for."""

import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

from app_connections import Apps, _sign_in_page
from nous_sign_in import SignIn
from omh.tui.gateway import GatewayCallError, GatewayTimeout
import protocol

ROW = {"slug": "gmail", "name": "Gmail", "description": "Read email", "category": "Communication",
       "logo_url": "https://logos.composio.dev/api/gmail"}
PAGE = "https://connect.example.org/start"
REVISION = "0" * 26


def refused(reason, method="connectors.list"):
    return GatewayCallError(method, 5034, "refused", {"reason": reason})


class TestApps(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.calls = []
        self.answers = {
            "connectors.catalog": {"connectors": [ROW]},
            "connectors.list": {"available": True, "connectors": [
                {"connector": "gmail", "enabled": True, "connected": False, "connection_status": None}]},
            "connectors.connect": self.operation("initiated"),
            "connectors.operation.status": self.operation("initiated"),
            "connectors.accounts": {"accounts": [
                {"connection_id": "one", "connector": "gmail", "label": "Work", "status": "active", "active": True},
                {"connection_id": "old", "connector": "gmail", "label": "Old", "disabled": True}]},
            "connectors.policy.get": {"layers": [{"kind": "org", "revision": "1" * 26},
                                                 {"kind": "member", "revision": REVISION}],
                                      "effective": {"revision": "2" * 26}},
        }
        self.apps = Apps(self.gateway, {"HOME": folder.name})
        self.env = {"HOME": folder.name}
        self.apps.handle("apps.catalog", {})
        self.calls.clear()
        pause = patch("app_connections.time.sleep")
        pause.start()
        self.addCleanup(pause.stop)

    def gateway(self, method, params, timeout=None):
        # Everything this module sends must also pass the client's own check.
        with patch.object(protocol.DesktopClient, "_write"):
            protocol.DesktopClient(None)._send_call(method, params, set())
        self.calls.append((method, params))
        answer = self.answers.get(method, {"status": "ok"})
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    @staticmethod
    def operation(state, settled=False, **target):
        return {"op_id": "op-1", "settled": settled,
                "targets": [{"name": "gmail", "state": state, "connect_url": PAGE, **target}]}

    def methods(self):
        return [method for method, _ in self.calls]

    def test_the_list_falls_back_from_live_to_the_last_copy_to_the_bundled_one(self):
        live = self.apps.handle("apps.catalog", {})
        self.assertEqual((live["source"], live["apps"][0]["image"]), ("live", True))
        self.assertNotIn("composio", json.dumps(live))
        self.assertTrue(self.apps.handle("apps.catalog", {"known": live["revision"]})["unchanged"])
        self.calls.clear()
        self.assertEqual(self.apps.handle("apps.catalog", {"cached": True})["apps"], live["apps"])
        self.assertEqual(self.calls, [])
        self.answers["connectors.catalog"] = refused("CATALOG_UNAVAILABLE")
        self.assertEqual(self.apps.handle("apps.catalog", {})["source"], "cache")
        self.assertEqual(len(self.calls), 2)
        with tempfile.TemporaryDirectory() as empty:
            fresh = Apps(self.gateway, {"HOME": empty})
            self.assertEqual(fresh.handle("apps.catalog", {"cached": True}), {**fresh.handle(
                "apps.catalog", {"cached": True}), "source": "unavailable", "apps": []})
            self.assertEqual(fresh.handle("apps.catalog", {})["source"], "bundled")
            self.answers["connectors.catalog"] = GatewayCallError("connectors.catalog", -32601, "unknown method")
            self.assertEqual(fresh.handle("apps.catalog", {})["source"], "unsupported")

    def test_a_first_connection_without_an_account_or_guest_waits_for_the_persons_choice(self):
        self.answers["connectors.list"] = {"available": True, "connectors": []}
        self.answers["free_tier.status"] = {"has_guest": False}
        self.assertEqual(self.apps.handle("apps.state", {})["identity"], "none")
        self.assertEqual(self.apps.handle("apps.connect", {"slug": "gmail"}), {"ok": False, "reason": "choose"})
        self.assertNotIn("connectors.connect", self.methods())
        self.assertEqual(self.apps.handle("apps.connect", {"slug": "gmail", "guest": True})["url"], PAGE)
        self.answers["free_tier.status"] = {"has_guest": True}
        self.assertTrue(self.apps.handle("apps.connect", {"slug": "gmail"})["ok"])
        # When it cannot be known, nothing is created either.
        self.answers["connectors.list"] = refused("CONNECTOR_REQUEST_FAILED")
        self.calls.clear()
        self.assertEqual(self.apps.handle("apps.connect", {"slug": "gmail"})["reason"], "failed")
        self.assertEqual(self.methods(), ["connectors.list", "connectors.list"])

    def test_a_connection_is_followed_cancelled_and_ends_in_one_state(self):
        started = self.apps.handle("apps.connect", {"slug": "gmail"})
        self.assertEqual(started, {"ok": True, "op": "op-1", "state": "initiated", "url": PAGE})
        self.assertEqual(self.calls[-1][1], {"owner": {"type": "account"}, "connectors": ["gmail"]})
        for state, settled, shown in (("initiated", False, "initiated"), ("connected", True, "connected"),
                                      ("initiated", True, "expired"), ("surprise", True, "failed")):
            self.answers["connectors.operation.status"] = self.operation(state, settled)
            answer = self.apps.handle("apps.status", {"op": "op-1"})
            self.assertEqual(answer["state"], shown)
            self.assertEqual("url" in answer, shown == "initiated")
        self.apps.handle("apps.wake", {"op": "op-1"})
        self.apps.handle("apps.cancel", {"op": "op-1"})
        self.assertEqual(self.calls[-1][1]["result"], {"targets": [{"name": "gmail", "status": "skipped"}]})
        for method in ("apps.status", "apps.cancel", "apps.wake"):
            with self.assertRaises(ValueError):
                self.apps.handle(method, {"op": "another"})

    def test_only_plain_https_pages_reach_the_browser(self):
        for url in ("http://example.org", "javascript:alert(1)", "file:///etc/hosts", "https://user:x@example.org",
                    "https://example.org/\nx", "https://", None, "https://example.org/" + "a" * 9000):
            with self.subTest(url=url):
                self.answers["connectors.connect"] = self.operation("initiated", connect_url=url)
                self.assertEqual(self.apps.handle("apps.connect", {"slug": "gmail"})["url"], "")
        self.assertEqual(_sign_in_page(PAGE), PAGE)

    def test_accounts_must_be_listed_before_they_can_be_removed_or_repaired(self):
        with self.assertRaises(ValueError):
            self.apps.handle("apps.disconnect", {"slug": "gmail", "account": "one"})
        listed = self.apps.handle("apps.accounts", {"slug": "gmail"})["accounts"]
        self.assertEqual(listed, [{"id": "one", "label": "Work", "active": True, "status": "active"}])
        with self.assertRaises(ValueError):
            self.apps.handle("apps.disconnect", {"slug": "gmail", "account": "old"})
        self.assertTrue(self.apps.handle("apps.disconnect", {"slug": "gmail", "account": "one"})["ok"])
        self.apps.handle("apps.connect", {"slug": "gmail", "account": "one"})
        self.assertEqual(self.calls[-1][1]["connection_id"], "one")
        self.assertIs(self.calls[-1][1]["reconnect"], True)

    def test_allowing_an_app_uses_this_persons_rules_and_rereads_them_after_a_conflict(self):
        self.answers["connectors.policy.set"] = [refused("POLICY_CONFLICT", "connectors.policy.set"), {}]
        self.assertTrue(self.apps.handle("apps.allow", {"slug": "gmail", "enabled": False})["ok"])
        self.assertEqual(self.methods(), ["connectors.policy.get", "connectors.policy.set"] * 2)
        self.assertEqual(self.calls[-1][1], {"expected_revision": REVISION, "change": {
            "type": "connector", "connector": "gmail", "enabled": False}})

    def test_refusals_become_one_short_reason(self):
        for error, reason in ((refused("NEEDS_NOUS_AUTH"), "sign_in"), (refused("ORG_ACCESS_DENIED"), "not_allowed"),
                              (GatewayTimeout("connectors.connect", 1), "timeout"), (refused("OTHER"), "failed"),
                              (GatewayCallError("connectors.connect", -32601, "unknown"), "unsupported")):
            with self.subTest(reason=reason):
                self.answers["connectors.connect"] = error
                self.assertEqual(self.apps.handle("apps.connect", {"slug": "gmail"}), {"ok": False, "reason": reason})
        for method, params in (("apps.connect", {"slug": "unknown"}), ("apps.connect", {"slug": "gmail", "url": PAGE}),
                               ("apps.allow", {"slug": "gmail", "enabled": 1}), ("apps.state", {"profile": "x"})):
            with self.assertRaises(ValueError):
                self.apps.handle(method, params)

    def test_the_client_refuses_every_wider_connector_call(self):
        client = protocol.DesktopClient(None)
        mine = {"owner": {"type": "account"}}
        with patch.object(client, "_write") as write:
            for method, params in (
                ("connectors.list", {"owner": {"type": "session", "session_id": "x"}}), ("connectors.list", {}),
                ("connectors.connect", {**mine, "connectors": ["gmail", "slack"]}),
                ("connectors.connect", {**mine, "connectors": ["gmail"], "reconnect": True}),
                ("connectors.connect", {**mine, "connectors": ["gmail"], "alias": "work"}),
                ("connection.respond", {**mine, "op_id": "x", "result": {"targets": [{"name": "gmail", "status": "connected"}]}}),
                ("connection.respond", {**mine, "op_id": "x", "result": {"targets": []}}),
                ("connectors.policy.set", {"expected_revision": REVISION, "change": {
                    "type": "tools", "connector": "gmail", "disabled_tools": []}}),
                ("connectors.accounts", {}), ("connectors.accounts.remove", {"connection_id": ""}),
                ("connectors.accounts.rename", {"connection_id": "x", "alias": "y"}), ("free_tier.status", {"profile": "x"}),
            ):
                with self.subTest(method=method, params=params), self.assertRaises(ValueError):
                    client._send_call(method, params, set())
            write.assert_not_called()


HERMES = """
import os, time
from pathlib import Path
class State:
    def __init__(self, kind, **more): self.kind = kind; self.__dict__.update(more)
def run_sign_in(*, timeout_seconds, cancelled):
    home = Path(os.environ["HERMES_HOME"])
    yield State("code", link="https://portal.example.org/device?c=AB", code="AB", expires_in=60, interval=1)
    yield State("waiting")
    end = time.monotonic() + 20
    while time.monotonic() < end:
        if cancelled():
            (home / "cancelled").touch()
            yield State("cancelled"); return
        if (home / "approved").exists():
            (home / "saved").touch()
            yield State("completed", email="do-not-share@example.org"); return
        time.sleep(.01)
"""


class TestNousSignIn(unittest.TestCase):
    """Runs the real helper process against a small stand-in for Hermes' sign-in."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        source, self.home = Path(folder.name, "source"), Path(folder.name, "home")
        (source / "hermes_cli").mkdir(parents=True)
        self.home.mkdir()
        for name, text in (("__init__", ""), ("auth", ""), ("anon_auth", HERMES),
                           ("guest_handoff", "def drain(): return []")):
            (source / f"hermes_cli/{name}.py").write_text(text)
        self.sign_in = SignIn({**{k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ},
                               "HERMES_HOME": str(self.home), "HERMES_PYTHON_SRC_ROOT": str(source),
                               "HERMES_PYTHON": sys.executable})
        self.addCleanup(self.sign_in.close)

    def wait(self, number, *states):
        end = time.monotonic() + 15
        while (answer := self.sign_in.status(number))["state"] not in states:
            self.assertLess(time.monotonic(), end, answer)
            time.sleep(.01)
        return answer

    def test_the_window_sees_the_link_then_only_how_it_ended(self):
        number = self.sign_in.start()["id"]
        self.assertEqual(self.wait(number, "code")["url"], "https://portal.example.org/device?c=AB")
        (self.home / "approved").touch()
        self.assertEqual(self.wait(number, "completed"), {"ok": True, "state": "completed"})

    def test_cancelling_stops_the_helper_before_anything_is_saved(self):
        number = self.sign_in.start()["id"]
        self.wait(number, "code")
        self.sign_in.cancel(number)
        self.assertEqual(self.sign_in.status(number)["state"], "cancelled")
        end = time.monotonic() + 15
        while not (self.home / "cancelled").exists():
            self.assertLess(time.monotonic(), end)
            time.sleep(.01)
        (self.home / "approved").touch()
        self.assertFalse((self.home / "saved").exists())
        again = self.sign_in.start()["id"]
        with self.assertRaises(ValueError):
            self.sign_in.status(number)
        self.assertEqual(self.wait(again, "completed")["state"], "completed")

    def test_a_helper_that_cannot_run_reports_a_failure(self):
        self.sign_in.env = {**self.sign_in.env, "HERMES_PYTHON": str(self.home / "missing")}
        self.assertEqual(self.wait(self.sign_in.start()["id"], "failed")["state"], "failed")


if __name__ == "__main__":
    unittest.main()
