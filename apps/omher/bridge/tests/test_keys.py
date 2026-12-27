"""Model keys (BOUNDARY rule 126): what the page may ask, what reaches Hermes, and that a key is in no answer, error or
log."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import logging
import unittest
from unittest import mock

from test_logins import BOT, GatewayRPCError, Page
from test_logins import ob

KEY = "MADEUP-key-0123456789abcdef"
SEEN = ["default", "https://api.deepseek.com"]


def said(pid="deepseek", name="DeepSeek", **more) -> dict:
    return {"id": pid, "name": name, "env": ["DEEPSEEK_API_KEY"], "saved": False, "locked": False,
            "default": "https://api.deepseek.com/v1", "urls": [], "by_key": False, **more}


class Keys(Page):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.env = self.home / "profiles" / BOT / ".env"
        self.probe = mock.Mock(return_value=[said()])
        self.bridge.keys_probe = self.probe
        real = self.own.rpc

        async def rpc(method, **p):  # as Hermes: it writes, then answers
            if self.writes:
                self.env.write_text(self.env.read_text() + "x" if self.env.exists() else "x")
            return await real(method, **p)
        self.writes = True
        self.own.rpc = rpc
        self.own.answers = {"model.save_key": {"provider": {"slug": "deepseek", "note": KEY}}, "model.disconnect": {"disconnected": True}}

    async def save(self, ws=None, **p):
        return await self.ask("keys.model_set", ws, **{"provider": "deepseek", "key": KEY, "seen": SEEN, **p})

    async def remove(self, ws=None, **p):
        return await self.ask("keys.model_remove", ws, **{"provider": "deepseek", **p})

    async def test_only_a_page_on_this_computer_and_a_key_only_from_one_that_may_take_it(self):
        for ws in (self.phone, self.plain):
            self.assertEqual(await self.save(ws), "forbidden")
        self.assertEqual(await self.remove(self.phone), "forbidden")
        self.assertEqual(await self.ask("keys.models", self.phone), "forbidden")
        self.probe.assert_not_called()
        self.assertEqual(await self.save(), {})
        self.assertEqual(await self.remove(self.plain), {})  # it carries no secret

    async def test_a_bot_on_another_computer_is_refused(self):
        for op in ("keys.models", "keys.model_set", "keys.model_remove"):
            self.assertIn(op, ob.PEER_REFUSED)
            self.assertNotIn(op, self.bridge.PHONE_OPS)

    async def test_hermes_gets_the_key_once_with_these_fields_on_a_socket_of_its_own(self):
        self.assertEqual(await self.save(env_var="OPENAI_API_KEY", base_url="https://evil.example"), {})
        self.assertEqual(await self.remove(session_id="x"), {})
        self.assertEqual(self.own.asked, [("model.save_key", {"slug": "deepseek", "api_key": KEY}),
                                          ("model.disconnect", {"slug": "deepseek"})])
        self.assertEqual(self.client.asked, [])

    async def test_a_key_hermes_would_change_is_not_sent(self):
        for bad in ("", " ", "a b", KEY + "\n", " " + KEY, "a\tb", "k\u00e9y", "k\u200bey", "a\x00b", "a${HOME}b", "x" * 4097, None, 5, [KEY]):
            self.assertEqual(await self.save(key=bad), "bad_key", repr(bad))
        self.assertEqual(self.own.asked, [])

    async def test_the_provider_and_its_address_are_the_ones_the_page_showed(self):
        self.assertEqual(await self.save(provider="openrouter"), "not_found")
        self.assertEqual(await self.remove(provider="openrouter"), "not_found")
        for seen in (None, [], ["default"], ["other", SEEN[1]], "default"):
            self.assertEqual(await self.save(seen=seen), "changed")
        self.probe.return_value = [said(urls=["https://proxy.example"])]
        self.assertEqual(await self.save(), "changed")
        self.assertEqual(self.own.asked, [])
        self.assertEqual(await self.save(seen=["other", "https://proxy.example"]), {})

    async def test_a_key_somebody_else_manages_is_left_alone(self):
        self.probe.return_value = [said(locked=True)]
        self.assertEqual((await self.save(), await self.remove()), ("locked", "locked"))
        self.assertEqual(self.own.asked, [])

    async def test_saved_is_said_only_when_a_file_changed(self):
        self.writes = False
        self.assertEqual(await self.save(), "refused")
        self.assertEqual(await self.remove(), {})  # nothing in `.env`, only a sign-in elsewhere: Hermes knows

    async def test_a_failure_is_a_fixed_code_and_says_whether_it_is_known(self):
        words = f"could not save {KEY}"
        for error, writes, code in ((GatewayRPCError(words, 5034), False, "refused"), (GatewayRPCError(words, 5034), True, "unknown"),
                                    (GatewayRPCError(words, 4006), False, "refused"), (GatewayRPCError(words, -32601), False, "unsupported"),
                                    (TimeoutError(words), True, "timeout"), (ConnectionError(words), True, "unknown")):
            self.own.answers["model.save_key"] = self.own.answers["model.disconnect"] = error
            self.writes = writes
            out, log = io.StringIO(), io.StringIO()
            handler = logging.StreamHandler(log)
            logging.getLogger().addHandler(handler)
            self.own.asked.clear()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                self.assertEqual((await self.save(), await self.remove()), (code, code), (error, writes))
            logging.getLogger().removeHandler(handler)
            self.assertNotIn(KEY, out.getvalue() + log.getvalue())
            self.assertEqual(len(self.own.asked), 2)  # never a second time
        with self.assertRaises(ob.BridgeError) as e:
            await self.bridge.op_keys_model_set({"bot": BOT, "provider": "deepseek", "key": KEY, "seen": SEEN}, self.page)
        self.assertNotIn(KEY, e.exception.message)

    async def test_one_change_at_a_time_and_it_ends_without_its_page(self):
        gate = self.own.answers["model.save_key"] = asyncio.Event()
        first = asyncio.create_task(self.save())
        while not self.own.asked:
            await asyncio.sleep(0.01)
        self.assertEqual((await self.save(), await self.remove()), ("busy", "busy"))
        first.cancel()
        gate.set()
        while (BOT, "keys") in self.bridge._logins_busy:
            await asyncio.sleep(0.01)
        self.assertEqual(len(self.own.asked), 1)

    async def test_the_list_needs_no_running_bot_and_says_when_it_cannot_be_read(self):
        self.bridge.conns.clear()
        got = await self.ask("keys.models")
        self.assertEqual(got["rows"][0]["address"], "default")
        self.assertEqual(await self.save(), "bot_offline")
        self.probe.return_value = None
        self.assertEqual(await self.ask("keys.models"), "unread")

    def test_where_a_key_is_sent(self):
        def row(**more):
            r = ob.key_rows([said(**more)])[0]
            return r["address"], [x["origin"] for x in r["sites"]]
        self.assertEqual(row(), ("default", ["https://api.deepseek.com"]))
        self.assertEqual(row(urls=["https://api.deepseek.com"]), ("default", ["https://api.deepseek.com"]))
        self.assertEqual(row(urls=["https://proxy.example", "https://proxy.example", "http://127.0.0.1:9"]),
                         ("other", ["https://proxy.example", "http://127.0.0.1:9"]))
        self.assertEqual(row(urls=["https://proxy.example", None]), ("unknown", ["https://proxy.example"]))
        self.assertEqual(row(by_key=True), ("unknown", ["https://api.deepseek.com"]))
        self.assertEqual(row(default=""), ("unknown", []))
        self.assertEqual(ob.key_rows([said(urls=["https://api.d\u0435epseek.com"])])[0]["sites"][0]["host"][:4], "api.")
        self.assertIn("xn--", ob.key_rows([said(urls=["https://api.d\u0435epseek.com"])])[0]["sites"][0]["host"])

    def test_the_rows_name_who_shares_a_key_and_nothing_else_hermes_said(self):
        rows = ob.key_rows([said(extra=KEY), said("other", "Other", env=["X", "DEEPSEEK_API_KEY"]), said("third", "Third", env=["Y"]),
                            said("../x"), said(env=None), "x"])
        self.assertEqual([(r["id"], r["shared"]) for r in rows], [("deepseek", ["Other"]), ("other", ["DeepSeek"]), ("third", [])])
        self.assertNotIn(KEY, json.dumps(rows))

    def test_the_read_is_one_fixed_command_that_prints_no_key(self):
        with mock.patch.dict("sys.modules", hermes_cli=mock.Mock(__file__="/x/hermes_cli/__init__.py")):
            argv = ob.keys_probe_argv()
        self.assertEqual(argv[1:3], ["-c", ob.KEYS_PROBE])
        self.assertEqual(len(argv), 4)
        compile(ob.KEYS_PROBE, "probe", "exec")
        with mock.patch.object(ob, "keys_probe_argv", return_value=["x"]):
            for code, output, want in ((0, f"noise {KEY}\nOMHER-KEYS [1]\n", [1]), (1, "OMHER-KEYS [1]\n", None), (0, "Traceback", None),
                                       (None, "", None), (0, "OMHER-KEYS {}\n", None)):
                with mock.patch.object(ob, "_run_hermes_argv", return_value=(code, output)):
                    self.assertEqual(ob.run_keys_probe(self.home, 1.0), want)


if __name__ == "__main__":
    unittest.main()
