"""Saved logins and password managers (BOUNDARY rule 124): what the page may ask, what reaches Hermes, and that a value
is in no answer, error or log."""

from __future__ import annotations

import asyncio
import contextlib
import json
import sqlite3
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
OPS = ("logins.list", "logins.add", "logins.update", "logins.remove", "logins.used", "managers.set", "managers.unlock", "managers.lock")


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


class Page(unittest.IsolatedAsyncioTestCase):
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


class Logins(Page):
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
                  "managers.unlock": {"name": "onepassword", "password": MASTER}, "logins.list": {}, "logins.used": {}}
        self.assertEqual(set(params), set(OPS))
        for op, p in params.items():
            self.assertEqual(await self.ask(op, self.phone, **p), "forbidden", op)
            off = {"rows": []} if op == "logins.used" else "bot_offline"  # a file is read, so the bot can be off
            self.assertEqual(await self.ask(op, bot=OTHER, **p), off, op)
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


def stored(result: dict, *, after="") -> str:
    """A tool's result as Hermes 1.0.6 keeps it in state.db."""
    return ('<untrusted_tool_result source="browser_vault">\nThe following content was retrieved from an external source.\n\n'
            f"{json.dumps(result)}{after}\n</untrusted_tool_result>")


def filled(**more) -> dict:
    return {"success": True, "filled_fields": 2, "backend": "local", "kind": "login", "origin": "https://github.com", **more}


class RecentUse(Page):
    """`logins.used`, on a state.db with the columns and rows an isolated Hermes 1.0.6 wrote."""

    def setUp(self) -> None:
        super().setUp()
        self.db = self.home / "profiles" / BOT / "state.db"
        with contextlib.closing(sqlite3.connect(self.db)) as con:
            con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT,"
                        " tool_call_id TEXT, tool_calls TEXT, tool_name TEXT, timestamp REAL, active INTEGER, compacted INTEGER)")
            con.commit()
        self.n = 0

    def turn(self, args, result, *, at=1000.5, name="browser_vault", tool="browser_vault", bridged=True, call_id="", session="s",
             answers="") -> None:
        """One call and its result; `answers`: the id the result names, when it is not the call's."""
        self.n += 1
        call_id = call_id or f"call_{self.n}"
        fn = {"name": "tool_call", "arguments": json.dumps({"calls": [{"name": name, "arguments": args}]})} if bridged else \
            {"name": name, "arguments": json.dumps(args)}
        content = result if isinstance(result, str) else stored(result)
        with contextlib.closing(sqlite3.connect(self.db)) as con:
            con.execute("INSERT INTO messages (session_id, role, tool_calls, timestamp) VALUES (?, 'assistant', ?, ?)",
                        (session, json.dumps([{"id": call_id, "call_id": call_id, "type": "function", "function": fn}]), at))
            con.execute("INSERT INTO messages (session_id, role, content, tool_call_id, tool_name, timestamp) VALUES (?, 'tool', ?, ?, ?, ?)",
                        (session, content, answers or call_id, tool, at))
            con.commit()

    async def used(self) -> list[dict]:
        return (await self.ask("logins.used"))["rows"]

    async def test_when_and_where_and_nothing_else(self):
        two = "vault_aaaaaaaaaaaa"
        self.turn({"action": "fill", "handle": ITEM}, filled(), at=1000.5)
        self.turn({"action": "fill", "handle": two, "target": "browser"}, filled(), at=1001, bridged=False)  # the same site, another login
        self.turn({"action": "fill", "handle": "op:Bank of me@example.com"}, filled(backend="onepassword", origin="https://xn--pple-43d.com"), at=1002)
        self.turn({"action": "save_login", "label": "a label"},
                  {"success": True, "handle": ITEM, "origin": "https://gitlab.com", "identifier": "me@example.com", "fill": filled()}, at=1003)
        got = await self.ask("logins.used")
        self.assertEqual(got, {"rows": [
            {"at": 1003, "action": "save_login", "backend": "local", "origin": "https://gitlab.com", "host": "gitlab.com", "login": ITEM},
            {"at": 1002, "action": "fill", "backend": "onepassword", "origin": "https://xn--pple-43d.com", "host": "xn--pple-43d.com",
             "reads_as": "\u0430pple.com"},
            {"at": 1001, "action": "fill", "backend": "local", "origin": "https://github.com", "host": "github.com", "login": two},
            {"at": 1000, "action": "fill", "backend": "local", "origin": "https://github.com", "host": "github.com", "login": ITEM}]})
        self.assertEqual(self.client.asked, [])  # no call to Hermes

    async def test_what_is_no_use_is_not_shown(self):
        ask = {"action": "fill", "handle": ITEM}
        self.turn(ask, {"success": False, "error": "wrong page for me@example.com"})
        self.turn(ask, filled(success="true"))
        self.turn(ask, "[tool_call] calls=[...] (995 chars result), shortened by compression")
        self.turn(ask, filled(kind="payment"))
        self.turn(ask, filled(backend="something"))
        for origin in ("https://me@github.com", "https://github.com/login?user=me", None, 7):
            self.turn(ask, filled(origin=origin))
        self.turn({"action": "list"}, filled())
        self.turn({"action": "enter_code", "handle": ITEM}, filled())
        self.turn("not json", filled())
        self.assertEqual(await self.used(), [])

    async def test_the_tool_is_the_one_that_was_called_not_the_one_a_result_names(self):
        ask = {"action": "fill", "handle": ITEM, "command": "echo browser_vault"}  # another tool's call that names it
        self.turn(ask, filled(), name="terminal", tool="terminal", bridged=False)  # printed by a command
        self.turn(ask, filled(), name="terminal", tool="browser_vault", bridged=False)
        self.turn(ask, filled(), name="web_extract")
        self.turn(ask, filled(), answers="call_of_nobody")
        self.assertEqual(await self.used(), [])

    async def test_only_an_id_of_the_bots_own_vault_is_told(self):
        for backend, item in (("onepassword", ITEM), ("browser", ITEM), ("local", "me@example.com"), ("local", None)):
            self.turn({"action": "fill", "handle": item}, filled(backend=backend))
        got = await self.used()
        self.assertEqual(({u["backend"] for u in got}, [u for u in got if "login" in u]), ({"onepassword", "browser", "local"}, []))

    async def test_an_id_used_again_is_matched_to_its_own_call(self):
        self.turn({"action": "fill", "handle": ITEM}, filled(), call_id="call_0", at=1000)
        self.turn({"action": "fill", "handle": "vault_cccccccccccc"}, filled(origin="https://gitlab.com"), call_id="call_0", at=1001)
        self.turn({"action": "list"}, filled(origin="https://other.example.com"), call_id="call_0", session="t", at=1002)
        self.assertEqual([(u["host"], u["login"]) for u in await self.used()],
                         [("gitlab.com", "vault_cccccccccccc"), ("github.com", ITEM)])

    async def test_the_last_time_only_also_for_the_copies_of_a_compressed_chat(self):
        for at in (1000, 1005, 1005, 1003):
            self.turn({"action": "fill", "handle": ITEM}, stored(filled(), after="\n\n[Tool loop warning: count=2]"), at=at)
        self.assertEqual([u["at"] for u in await self.used()], [1005])

    async def test_a_long_history_stops_at_the_limit(self):
        for n in range(ob.LOGIN_USE_ROWS + 5):
            self.turn({"action": "fill", "handle": ITEM}, filled(origin=f"https://s{n}.example.com"), at=1000 + n)
        got = await self.used()
        self.assertEqual((len(got), got[0]["host"]), (ob.LOGIN_USE_ROWS, f"s{ob.LOGIN_USE_ROWS + 4}.example.com"))
        with mock.patch.object(ob, "PANEL_WINDOW", 4):
            self.assertEqual(len(await self.used()), 2)

    async def test_a_use_behind_many_other_vault_calls_is_found(self):
        self.turn({"action": "fill", "handle": ITEM}, filled())
        for _ in range(450):
            self.turn({"action": "list"}, {"success": True, "items": []})
        self.assertEqual(len(await self.used()), 1)

    async def test_the_file_is_only_read(self):
        self.turn({"action": "fill", "handle": ITEM}, filled())
        before = self.db.read_bytes()
        self.assertEqual(len(await self.used()), 1)
        self.assertEqual(self.db.read_bytes(), before)

    async def test_a_file_that_cannot_be_read_is_no_empty_list_and_leaves_no_word_in_a_log(self):
        self.turn({"action": "fill", "handle": ITEM}, filled())
        # a test loop runs in debug mode, where asyncio warns of each step over 0.1 s: a slow computer is no finding here
        asyncio.get_running_loop().slow_callback_duration = float("inf")
        with self.assertNoLogs(level="WARNING"):
            with contextlib.closing(sqlite3.connect(self.db, isolation_level=None)) as con:
                con.execute("BEGIN EXCLUSIVE")
                self.assertEqual(await self.ask("logins.used"), "unreadable")
                con.execute("ROLLBACK")
            self.db.write_bytes(b"no database at all" * 100)
            self.assertEqual(await self.ask("logins.used"), "unreadable")
            self.db.write_bytes(b"")
            self.assertEqual(await self.ask("logins.used"), "unreadable")
        self.db.unlink()
        self.assertEqual(await self.used(), [])  # no chat yet


if __name__ == "__main__":
    unittest.main()
