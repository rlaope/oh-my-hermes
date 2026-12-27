"""Saved logins and password managers (BOUNDARY rule 124): what the page may ask, what reaches Hermes, and that a value
is in no answer, error or log."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import omher_bridge as ob  # noqa: E402

BOT, OTHER = "demo-bot", "other-bot"
PASSWORD, OTP, MASTER = "MADEUP-pass-0123456789", "JBSWY3DPEHPK3PXP", "MADEUP-master-0123456789"
ITEM = "vault_0123456789ab"
OPS = ("logins.list", "logins.add", "logins.update", "logins.remove", "managers.set", "managers.unlock", "managers.lock")


class GatewayClientError(Exception):
    pass


class GatewayRPCError(GatewayClientError):
    def __init__(self, reason, code=None):
        super().__init__(reason)
        self.code = code


def login(item=ITEM, origin="https://github.com", **more) -> dict:
    return {"id": item, "kind": "login", "label": "Work", "origin": origin, "identifier": "me@example.com", "revision": 3,
            "has_otp": True, "backend": "local", "otp_secret": OTP, "notes": "a note", "password": PASSWORD, **more}


ITEMS = [login(), login("vault_aaaaaaaaaaaa", "https://xn--pple-43d.com", has_otp=False),
         {"id": "vault_bbbbbbbbbbbb", "kind": "payment", "label": "A card", "backend": "local"},
         *({"id": f"op:{n}", "kind": "login", "label": f"Bank {n}", "origin": "https://bank.example.com",
            "identifier": "person@example.com", "backend": "onepassword"} for n in range(3))]
SOURCES = [{"name": "local", "enabled": True, "unlocked": True, "installed": True},
           {"name": "onepassword", "enabled": True, "unlocked": True, "installed": True},
           {"name": "bitwarden", "enabled": False, "unlocked": False, "installed": False}]


class Client:
    def __init__(self) -> None:
        self.asked: list[tuple[str, dict]] = []
        self.answers = {"vault.list": {"items": ITEMS}, "vault.sources": {"sources": SOURCES}, "vault.add": {"id": ITEM},
                        "vault.update": {"id": ITEM}, "vault.remove": {"removed": True}, "vault.unlock": {}, "vault.lock": {},
                        "vault.source.set": {}}

    async def rpc(self, method: str, *, _timeout=None, **params):
        self.asked.append((method, params))
        answer = self.answers[method]
        if isinstance(answer, asyncio.Event):
            await answer.wait()
            return {}
        if isinstance(answer, Exception):
            raise answer
        return answer

    def sent(self, method: str) -> list[dict]:
        return [{k: v for k, v in p.items() if k != "profile"} for m, p in self.asked if m == method]


class Logins(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "hermes"
        for name in (BOT, OTHER):
            (self.home / "profiles" / name).mkdir(parents=True)
            (self.home / "profiles" / name / "config.yaml").write_text("model: x\n", encoding="utf-8")
        (self.home / "config.yaml").write_text("model: x\n", encoding="utf-8")

    async def asyncSetUp(self) -> None:
        self.bridge = ob.Bridge(token="t", hermes_home=self.home, omher_home=self.home.parent / "omher")
        self.bridge._conn = mock.AsyncMock(side_effect=AssertionError("started a gateway"))
        self.client = self.attach(BOT)
        self.own = Client()  # the socket an unlock opens for itself
        self.bridge.gateway_probe = mock.AsyncMock(return_value="endpoint")
        self.bridge.gateway_factory = mock.AsyncMock(return_value=self.own)
        self.page, self.plain, self.phone = object(), object(), object()
        self.bridge.secure_pages.update({self.page: False, self.phone: True})
        self.bridge._is_phone_ws = lambda ws: ws is self.phone

    def attach(self, bot: str) -> Client:
        conn = ob.Conn(self.bridge._bot(bot))
        conn.client = Client()
        self.bridge.conns[bot] = conn
        return conn.client

    async def ask(self, op: str, ws=None, **p):
        try:
            return await self.bridge.ops[op]({"bot": BOT, **p}, ws or self.page)
        except ob.BridgeError as e:
            for value in (PASSWORD, OTP, MASTER):
                self.assertNotIn(value, e.message)
            return e.code

    async def test_the_list_shows_sites_and_counts_the_rest(self):
        got = await self.ask("logins.list")
        self.assertEqual(got["rows"][0], {"id": ITEM, "origin": "https://github.com", "host": "github.com", "label": "Work",
                                          "identifier": "me@example.com", "has_otp": True, "revision": 3})
        self.assertEqual((got["rows"][1]["host"], got["rows"][1]["reads_as"]), ("xn--pple-43d.com", "\u0430pple.com"))
        self.assertEqual((len(got["rows"]), got["others"]), (2, 1))
        self.assertEqual(got["managers"], [
            {"id": "onepassword", "name": "onepassword", "installed": True, "enabled": True, "unlocked": True, "items": 3},
            {"id": "bitwarden", "name": "bitwarden", "installed": False, "enabled": False, "unlocked": False, "items": None}])
        said = json.dumps(got)
        for text in (PASSWORD, OTP, "a note", "A card", "bank.example.com", "person@example.com"):
            self.assertNotIn(text, said)
        self.client.answers["vault.sources"] = {"sources": [SOURCES[0], {**SOURCES[1], "unlocked": False}]}
        self.assertIsNone((await self.ask("logins.list"))["managers"][0]["items"])  # Hermes left it out: locked, not empty

    async def test_a_read_that_could_start_chrome_waits_for_a_yes(self):
        config = self.home / "profiles" / BOT / "config.yaml"
        for text in ("browser:\n  use_real_profile: true\n", "browser: [\n"):  # one that cannot be read asks too
            config.write_text(text, encoding="utf-8")
            got = await self.ask("logins.list")
            self.assertEqual((got["needs_browser"], got["rows"], got["managers"][0]["items"]), (True, [], None))
            self.assertEqual(self.client.sent("vault.list"), [])
        self.assertEqual(len((await self.ask("logins.list", browser_ok=True))["rows"]), 2)
        config.write_text("browser:\n  use_real_profile: false\n", encoding="utf-8")
        self.assertEqual((await self.ask("logins.list"))["needs_browser"], False)

    async def test_a_managed_config_can_turn_the_browser_on(self):
        managed = self.home.parent / "managed"
        managed.mkdir()
        with mock.patch.dict("os.environ", {"HERMES_MANAGED_DIR": str(managed)}):
            self.assertEqual((await self.ask("logins.list"))["needs_browser"], False)
            for text in ("browser:\n  use_real_profile: true\n", "browser: [\n"):
                (managed / "config.yaml").write_text(text, encoding="utf-8")
                self.assertEqual((await self.ask("logins.list"))["needs_browser"], True)

    async def test_who_may_ask(self):
        params = {"logins.add": {"address": "github.com", "identifier": "me", "password": PASSWORD},
                  "logins.update": {"login": ITEM, "revision": 3, "site": "https://github.com", "label": "x"}, "logins.remove": {"login": ITEM},
                  "managers.set": {"name": "onepassword", "enabled": True}, "managers.lock": {"name": "onepassword"},
                  "managers.unlock": {"name": "onepassword", "password": MASTER}, "logins.list": {}}
        self.assertEqual(set(params), set(OPS))
        for op, p in params.items():
            self.assertEqual(await self.ask(op, self.phone, **p), "forbidden", op)
            self.assertEqual(await self.ask(op, bot=OTHER, **p), "bot_offline", op)
            self.assertIn(op, ob.PEER_REFUSED)
            self.assertNotIn(op, ob.GUARDED_READ_OPS)
        for op in ("logins.add", "logins.update", "managers.unlock"):
            self.assertEqual(await self.ask(op, self.plain, **params[op]), "forbidden", op)
        self.assertEqual(self.client.asked, [])

    async def test_an_added_login(self):
        self.assertEqual(await self.ask("logins.add", address=" https://GitHub.com/login?next=1 ", identifier=" me@example.com ",
                                        password=f" {PASSWORD} ", otp=OTP), {})
        self.assertEqual(self.client.sent("vault.add"), [{
            "kind": "login", "origin": "https://github.com", "label": "github.com",
            "secret": {"identifier_type": "email", "identifier": "me@example.com", "password": f" {PASSWORD} ", "otp_secret": OTP}}])
        for who, kind in (("+82 10-1234-5678", "phone"), ("12345", "username"), ("me", "username")):
            self.assertEqual(ob.login_who(who)["identifier_type"], kind)

    async def test_what_is_not_an_address(self):
        for bad in ("http://github.com", "http://127.0.0.1.evil.com", "http://localhost.evil.com", "https://me@github.com",
                    "https://github.com\\\\@evil.com", "ftp://github.com", "javascript:alert(1)", "a b.com", "", None, 5):
            self.assertIsNone(ob.login_site(bad), bad)
            self.assertEqual(await self.ask("logins.add", address=bad, identifier="me", password=PASSWORD), "bad_address")
        for good in ("http://localhost:3000", "http://127.0.0.1", "http://[::1]:8080"):
            self.assertEqual(ob.login_site(good)["origin"], good)
        self.assertEqual(ob.login_site("\u0430pple.com")["host"], "xn--pple-43d.com")
        self.assertEqual(self.client.asked, [])

    async def test_a_login_moves_only_with_its_password_and_leaves_its_2fa_key(self):
        await self.ask("logins.list")
        ask = {"login": ITEM, "revision": 3, "site": "https://github.com"}
        for moved in ({"address": "evil.example.com"}, {"identifier": "someone"}, {"address": "https://github.com"}):
            for password in ({}, {"password": ""}, {"password": "  "}, {"password": None}):
                self.assertEqual(await self.ask("logins.update", **ask, **moved, **password), "needs_password")
        self.assertEqual(self.client.sent("vault.update"), [])
        await self.ask("logins.update", **ask, address="gitlab.com", password=PASSWORD)
        await self.ask("logins.update", **ask, identifier="someone", password=PASSWORD, otp=OTP)
        await self.ask("logins.update", **ask, label="Home")
        await self.ask("logins.update", **ask, password=PASSWORD)
        await self.ask("logins.update", **ask, otp="")
        same = {"id": ITEM, "expected_revision": 3}
        self.assertEqual(self.client.sent("vault.update"), [
            {**same, "origin": "https://gitlab.com", "label": "gitlab.com", "secret": {"password": PASSWORD, "otp_secret": ""}},
            {**same, "secret": {"identifier_type": "username", "identifier": "someone", "password": PASSWORD, "otp_secret": OTP}},
            {**same, "label": "Home"}, {**same, "secret": {"password": PASSWORD}}, {**same, "secret": {"otp_secret": ""}}])
        self.assertEqual(await self.ask("logins.update", login=ITEM, label="Home"), "bad_request")
        for otp, ok in (("jbsw y3dp-ehpk 3pxp", True), ("otpauth://totp/x?secret=JBSWY3DPEHPK3PXP", True), ("123456", False), ("234567", False), ("JBSWY3DPEHPK3PX", False), ("JBSW" * 13, True),
                        ("otpauth://hotp/x?secret=JBSW", False)):
            self.assertEqual(await self.ask("logins.update", **ask, otp=otp), {} if ok else "bad_otp")

    async def test_a_password_typed_for_one_site_never_reaches_a_login_that_is_for_another_now(self):
        await self.ask("logins.list")
        self.client.answers["vault.list"] = {"items": [
            {**i, "origin": "https://gitlab.com", "revision": 4} if i["id"] == ITEM else i for i in self.client.answers["vault.list"]["items"]]}
        await self.ask("logins.list")  # another page read it
        for revision in (3, 4):  # also with the new version, as only the site tells what the person saw
            for site in ({"site": "https://github.com"}, {"site": None}, {}):
                self.assertEqual(await self.ask("logins.update", login=ITEM, revision=revision, password=PASSWORD, **site), "changed")
        self.assertEqual(self.client.sent("vault.update"), [])
        self.assertEqual(await self.ask("logins.update", login=ITEM, revision=4, password=PASSWORD, site="https://gitlab.com"), {})

    async def test_only_a_login_this_bot_listed_can_be_changed(self):
        self.assertEqual(await self.ask("logins.remove", login=ITEM), "not_found")
        await self.ask("logins.list")
        self.attach(OTHER)
        for op in ("logins.update", "logins.remove"):
            for item in ("vault_bbbbbbbbbbbb", "op:1", "vault_cccccccccccc", None, [ITEM]):  # the first one is a card
                self.assertEqual(await self.ask(op, login=item, revision=3, label="x"), "not_found")
            self.assertEqual(await self.ask(op, bot=OTHER, login=ITEM, revision=3, label="x"), "not_found")
        self.assertEqual(await self.ask("logins.remove", login=ITEM), {"removed": True})
        self.assertEqual(self.client.sent("vault.remove"), [{"id": ITEM}])

    async def test_a_failure_is_a_fixed_word_said_once_and_keeps_the_bot(self):
        await self.ask("logins.list")
        with self.assertNoLogs(ob.log):
            for error, code in ((GatewayRPCError(f"bad {PASSWORD}", 5095), "refused"), (GatewayRPCError("x", 5195), "changed"),
                                (GatewayRPCError("x", -32601), "unsupported"), (TimeoutError(), "timeout"),
                                (GatewayClientError(PASSWORD), "unknown")):
                self.client.answers["vault.update"] = error
                self.client.asked.clear()
                self.assertEqual(await self.ask("logins.update", login=ITEM, revision=3, site="https://github.com", password=PASSWORD), code)
                self.assertEqual(len(self.client.asked), 1)
        self.assertTrue(self.bridge.conns[BOT].connected)

    async def test_managers(self):
        self.assertEqual(await self.ask("managers.set", name="onepassword", enabled=False), {})
        self.assertEqual(self.client.sent("vault.source.set"), [{"name": "onepassword", "enabled": False}])
        for op, more in (("managers.set", {"enabled": True}), ("managers.unlock", {"password": MASTER})):
            self.assertEqual(await self.ask(op, name="bitwarden", **more), "not_installed")
            self.assertEqual(await self.ask(op, name="local", **more), "bad_request")
        for name in (None, "", "local"):  # without a name Hermes would lock them all
            self.assertEqual(await self.ask("managers.lock", name=name), "bad_request")
        self.assertEqual(await self.ask("managers.lock", name="onepassword"), {})
        self.assertEqual(self.client.sent("vault.lock"), [{"name": "onepassword"}])
        self.client.answers["vault.sources"] = {"sources": [{**SOURCES[1], "enabled": False}]}
        self.assertEqual(await self.ask("managers.unlock", name="onepassword", password=MASTER), "off")
        self.assertEqual(await self.ask("managers.unlock", name="onepassword", password=" "), "needs_password")
        self.assertEqual(self.own.asked, [])

    async def test_one_unlock_at_a_time_on_a_socket_of_its_own_even_when_its_page_is_gone(self):
        gate = self.own.answers["vault.unlock"] = asyncio.Event()
        ask = {"name": "onepassword", "password": MASTER}
        first = asyncio.ensure_future(self.ask("managers.unlock", **ask))
        while not self.own.asked:
            await asyncio.sleep(0)
        self.assertEqual(await self.ask("managers.unlock", **ask), "busy")
        first.cancel()
        await asyncio.sleep(0)
        self.assertEqual(await self.ask("managers.unlock", **ask), "busy")
        gate.set()
        while self.bridge._logins_busy:
            await asyncio.sleep(0)
        self.assertEqual(await self.ask("managers.unlock", **ask), {})
        self.assertEqual(self.own.sent("vault.unlock"), [ask, ask])
        self.assertEqual(self.client.sent("vault.unlock"), [])
        self.bridge.gateway_probe.return_value = None
        self.assertEqual(await self.ask("managers.unlock", **ask), "bot_offline")
        self.assertEqual({c.kwargs.get("endpoint") for c in self.bridge.gateway_factory.call_args_list}, {"endpoint"})

    async def test_a_lock_that_overtakes_an_unlock_is_still_a_lock(self):
        gate = asyncio.Event()
        order = []

        async def unlock(method, *, _timeout=None, **params):  # it reaches Hermes only after the first Lock
            await gate.wait()
            order.append(method)
            if refused:
                raise GatewayRPCError("nope", 5095)
            return {}

        async def rpc(method, *, _timeout=None, **params):
            order.append(method)
            return self.client.answers[method]
        for n, (fails, refused) in enumerate(((False, False), (False, True), (True, False)), 1):
            order.clear()
            gate.clear()
            self.own.rpc, self.client.rpc = unlock, rpc
            first = asyncio.ensure_future(self.ask("managers.unlock", name="onepassword", password=MASTER))
            while self.bridge.gateway_factory.await_count < n:
                await asyncio.sleep(0)
            lock = asyncio.ensure_future(self.ask("managers.lock", name="onepassword"))
            while "vault.lock" not in order:
                await asyncio.sleep(0)
            await asyncio.sleep(0)
            self.assertFalse(lock.done())
            if fails:
                self.bridge._logins_busy[(BOT, "onepassword")].cancel()  # however it ends, the last word is Lock
                with self.assertRaises(asyncio.CancelledError):
                    await first
            else:
                gate.set()
                self.assertEqual(await first, "locked")  # accepted or not: no word about the password
            self.assertEqual(await lock, {})
            self.assertEqual(order[-1], "vault.lock")
            self.assertEqual(order.count("vault.lock"), 2)
        # the next one without a Lock in its way is told the truth again
        gate.set()
        for refused, said in ((True, "refused"), (False, {})):
            self.assertEqual(await self.ask("managers.unlock", name="onepassword", password=MASTER), said)

    async def test_a_lock_whose_own_call_fails_still_locks_after_the_unlock(self):
        ask = {"name": "onepassword"}
        # what the two Locks meet, whether Hermes refuses the unlock, whether it ends before the first Lock fails -> Lock says
        for n, (locks, refused, ends_first, said) in enumerate((
                ((TimeoutError(), {}), False, False, {}), ((TimeoutError(), {}), True, False, {}),
                ((TimeoutError(), {}), False, True, {}), (({}, TimeoutError()), False, False, "timeout"),
                ((TimeoutError(), OSError()), False, False, "unknown")), 1):
            gate, sent, fail = asyncio.Event(), asyncio.Event(), asyncio.Event()
            order, answers = [], iter(locks)

            async def unlock(method, *, _timeout=None, **params):
                await gate.wait()
                order.append("unlock")
                if refused:
                    raise GatewayRPCError("nope", 5095)
                return {}

            async def rpc(method, *, _timeout=None, **params):
                if method != "vault.lock":
                    return self.client.answers[method]
                order.append("lock")
                sent.set()
                await fail.wait()
                answer = next(answers)
                if isinstance(answer, Exception):
                    raise answer
                return answer
            self.own.rpc, self.client.rpc = unlock, rpc
            first = asyncio.ensure_future(self.ask("managers.unlock", password=MASTER, **ask))
            while self.bridge.gateway_factory.await_count < n:
                await asyncio.sleep(0)
            lock = asyncio.ensure_future(self.ask("managers.lock", **ask))
            await sent.wait()
            for step in (gate, fail) if ends_first else (fail, gate):
                step.set()
                for _ in range(20):
                    await asyncio.sleep(0)
            self.assertEqual(await first, "locked", n)
            self.assertEqual(await lock, said, n)
            self.assertEqual(order, ["lock", "unlock", "lock"], n)
            self.assertEqual(self.bridge._logins_locking, [])


if __name__ == "__main__":
    unittest.main()
