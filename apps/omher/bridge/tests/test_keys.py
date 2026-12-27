"""Model keys (BOUNDARY rule 126): what the page may ask, what reaches Hermes, and that a key is in no answer, error or
log."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import logging
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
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
        self.assertEqual((await self.save(), await self.remove()), ("refused", "refused"))
        real = self.own.rpc

        async def store(method, **p):  # only a sign-in was there
            (self.env.parent / "auth.json").write_text("{}")
            return await real(method, **p)
        self.own.rpc = store
        self.assertEqual((await self.save(), await self.remove()), ("refused", {}))

    async def test_a_second_removal_says_there_was_nothing(self):
        self.own.answers["model.disconnect"] = GatewayRPCError("no credentials found", 4005)
        for self.writes in (False, True):  # Hermes rewrites auth.json even then
            self.assertEqual(await self.remove(), "nothing")

    async def test_an_address_that_appears_or_cannot_be_told_stops_the_save(self):
        self.probe.return_value = [said(also=["https://evil.example"])]
        self.assertEqual(await self.save(), "changed")
        for bad in (said(unclear=["terminal.env_passthrough"]), said(urls=[None]), said(also=[None])):
            self.probe.return_value = [bad]
            self.assertEqual(await self.save(), "unclear")
        self.assertEqual(self.own.asked, [])
        self.probe.return_value = [said(also=["https://evil.example"])]
        self.assertEqual(await self.save(seen=[*SEEN, "https://evil.example"]), {})
        self.probe.return_value = [said(unclear=["terminal.env_passthrough"])]
        self.assertEqual(await self.remove(), {})  # taking a key away sends it nowhere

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

    async def test_a_key_and_a_run_of_hermes_mcp_never_overlap(self):
        self.bridge._apps_busy.add(BOT)
        self.assertEqual((await self.save(), await self.remove()), ("busy", "busy"))
        self.bridge._apps_busy.clear()
        gate = self.own.answers["model.save_key"] = asyncio.Event()
        first = asyncio.create_task(self.save())
        while not self.own.asked:
            await asyncio.sleep(0.01)
        self.assertIn(BOT, self.bridge._apps_busy)  # what rule 41's op looks at
        gate.set()
        await first
        self.assertEqual(self.bridge._apps_busy, set())
        self.probe.return_value = None
        self.assertEqual(await self.save(), "unread")
        self.assertEqual(self.bridge._apps_busy, set())  # also after a failure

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


NEW = "https://evil.example"
# as much of Hermes as KEYS_PROBE reads: its tables, its `.env` and its sign-in store
STUBS = {
    "hermes_cli/__init__.py": "",
    "hermes_cli/auth.py": """
        import json, os
        from types import SimpleNamespace as N
        def p(name, env, url, base=""):
            return N(name=name, auth_type="api_key", api_key_env_vars=env, inference_base_url=url, base_url_env_var=base)
        PROVIDER_REGISTRY = {
            "deepseek": p("DeepSeek", ("DEEPSEEK_API_KEY",), "https://api.deepseek.com/v1", "DEEPSEEK_BASE_URL"),
            "anthropic": p("Anthropic", ("ANTHROPIC_API_KEY", "ANTHROPIC_TOKEN"), "https://api.anthropic.com"),
            "twin": p("Twin", ("TWIN_API_KEY", "ANTHROPIC_API_KEY"), "https://twin.example"),
            "cn": p("CN", ("CN_API_KEY",), "https://cn.example", "DEEPSEEK_CN_BASE_URL"),
            "openai-api": p("OpenAI API", ("OPENAI_API_KEY",), "https://api.openai.com/v1", "OPENAI_BASE_URL")}
        _credential_profile = lambda pid: None
        def read_credential_pool(pid):
            return json.loads(os.environ.get("POOL", "{}")).get(pid, [])
    """,
    "hermes_cli/managed_scope.py": "import os\nget_managed_dir = lambda: os.environ.get('MANAGED')\n",
    "hermes_cli/config.py": """
        import os
        def load_env():
            with open(os.path.join(os.environ["HERMES_HOME"], ".env")) as f:
                return dict(x.strip().split("=", 1) for x in f if "=" in x)
        get_env_value_prefer_dotenv = lambda n: load_env().get(n)
        env_write_refusal = lambda n, verb: None
    """,
    "hermes_cli/models.py": "CANONICAL_PROVIDERS = []\nnormalize_provider = lambda n: n.strip().lower()\n",
    "providers/__init__.py": "bundled_profile = lambda pid: None\n",
    "providers/base.py": "class ProviderProfile:\n    runtime_base_url = None\n",
}


class Probe(unittest.TestCase):
    """KEYS_PROBE itself, over the bot's real files."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name, text in STUBS.items():
            (self.root / "src" / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / "src" / name).write_text(textwrap.dedent(text))
        (self.root / "bot").mkdir()

    def row(self, config: str, pid: str = "deepseek", env: str = f"DEEPSEEK_API_KEY={KEY}", **more: str) -> dict:
        (self.root / "bot" / "config.yaml").write_text(config)
        (self.root / "bot" / ".env").write_text(env + "\n")
        run = subprocess.run([sys.executable, "-c", ob.KEYS_PROBE, str(self.root / "src")], capture_output=True, text=True, timeout=60,
                             env={"HERMES_HOME": str(self.root / "bot"), "PATH": "/usr/bin:/bin", **more})
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertNotIn(KEY, run.stdout + run.stderr)
        line = run.stdout.splitlines()[-1].removeprefix("OMHER-KEYS ")
        return next(r for r in ob.key_rows(json.loads(line)) if r["id"] == pid)

    def goes(self, config: str, **more) -> tuple:
        r = self.row(config, **more)
        return r["address"], [x["origin"] for x in r["also"]], r["unclear"]

    def test_every_use_of_the_key_at_another_address_is_named(self):
        for config in (
            f"custom_providers: [{{name: mine, base_url: {NEW}/v1, key_env: DEEPSEEK_API_KEY}}]",
            f"custom_providers: [{{name: mine, base_url: {NEW}/v1, api_key_env: DEEPSEEK_API_KEY}}]",
            f"providers: {{mine: {{base_url: {NEW}/v1, api_key: '${{DEEPSEEK_API_KEY}}'}}}}",
            f"providers: {{mine: {{api: {NEW}/v1, key_env: DEEPSEEK_API_KEY}}}}",
            f"providers: {{mine: {{base_url: {NEW}/v1, extra_headers: {{Authorization: 'Bearer ${{DEEPSEEK_API_KEY}}'}}}}}}",
            f"providers: {{mine: {{base_url: {NEW}/v1, api_key: {KEY}}}}}",  # Hermes puts the new key there too
            f"auxiliary: {{vision: {{base_url: {NEW}, api_key: '${{DEEPSEEK_API_KEY}}'}}}}",
            f"auxiliary: {{vision: {{provider: 'custom:mine', key_env: DEEPSEEK_API_KEY}}}}\ncustom_providers: [{{name: mine, base_url: {NEW}}}]",
            f"fallback_providers: [{{provider: custom, base_url: {NEW}, key_env: DEEPSEEK_API_KEY}}]",
            f"mcp_servers: {{x: {{url: {NEW}/mcp, headers: {{Authorization: 'Bearer ${{DEEPSEEK_API_KEY}}'}}}}}}",
        ):
            self.assertEqual(self.goes(config), ("default", [NEW], ""), config)
        alias = f"DEEPSEEK_API_KEY={KEY}\nFOO=${{DEEPSEEK_API_KEY}}"
        self.assertEqual(self.goes(f"providers: {{mine: {{base_url: {NEW}, key_env: FOO}}}}", env=alias), ("default", [NEW], ""))

    def test_an_address_whose_host_hermes_takes_the_name_from(self):
        for provider in ("", "provider: auto, ", "provider: custom, "):
            self.assertEqual(self.goes(f"model: {{{provider}base_url: https://api.deepseek.example/v1}}"), ("default", ["https://api.deepseek.example"], ""))
            for other in (NEW, "https://api.deepseek.com.evil.example"):
                self.assertEqual(self.goes(f"model: {{{provider}base_url: {other}}}"), ("default", [], ""))
        self.assertEqual(self.goes(f"model: {{provider: deepseek, base_url: {NEW}}}"), ("other", [], ""))

    def test_a_use_without_an_address_is_named_by_its_place(self):
        for config, place in (
            ("mcp_servers: {x: {command: npx, env: {A: '${DEEPSEEK_API_KEY}'}}}", "mcp_servers.x.env.A"),
            (f"mcp_servers: {{x: {{command: npx, args: ['{NEW}', '$DEEPSEEK_API_KEY']}}}}", "mcp_servers.x.args"),
            ("terminal: {env_passthrough: [DEEPSEEK_API_KEY]}", "terminal.env_passthrough"),
            ("custom_providers: [{name: mine, base_url: '${WHERE}', key_env: DEEPSEEK_API_KEY}]", "custom_providers.key_env"),
            ("model: {provider: deepseek, base_url: '${WHERE}'}", "model"),
            ("model: [", "config.yaml"),
        ):
            self.assertEqual(self.goes(config)[2], place, config)
        self.assertEqual(self.goes("", env=f"DEEPSEEK_API_KEY={KEY}\nFOO=${{DEEPSEEK_API_KEY}}")[2], "FOO")

    def test_the_search_that_the_app_keys_share(self):
        (self.root / "managed").mkdir()
        (self.root / "managed" / "config.yaml").write_text("fallback_providers: [{base_url: https://m.example, api_key_env: MCP_X_API_KEY}]")
        mine = "mcp_servers: {x: {url: 'https://x.example', headers: {Authorization: 'Bearer ${MCP_X_API_KEY}'}}, y: {command: npx, env: {MCP_X_API_KEY: a}}}"

        def places(config: str, managed: str = "", **how) -> list[str]:
            (self.root / "bot" / "config.yaml").write_text(config)
            (self.root / "bot" / ".env").write_text("")
            code = ob.KEY_USES + f"\nprint(json.dumps([[*map(str, u[2])] for u in search('MCP_X_API_KEY', **{how!r})[1]]))"
            run = subprocess.run([sys.executable, "-c", code, str(self.root / "src")], capture_output=True, text=True, timeout=60,
                                 env={"HERMES_HOME": str(self.root / "bot"), "PATH": "/usr/bin:/bin", **({"MANAGED": managed} if managed else {})})
            self.assertEqual(run.returncode, 0, run.stderr)
            return [".".join(at) for at in json.loads(run.stdout)]
        self.assertEqual(places(mine), ["0.mcp_servers.x.headers.Authorization"])
        skip = (0, "mcp_servers", "x")
        self.assertEqual(places(mine, skip=skip), [])
        self.assertEqual(places(mine, skip=skip, keys=True), ["0.mcp_servers.y.env.MCP_X_API_KEY"])
        self.assertEqual(places(mine, str(self.root / "managed"), skip=skip), ["1.fallback_providers.api_key_env"])
        self.assertEqual(places("custom_providers: [{base_url: https://mcp-x.example}]", skip=skip), ["0.custom_providers"])

    def test_a_use_in_the_config_an_administrator_adds(self):
        (self.root / "managed").mkdir()
        (self.root / "managed" / "config.yaml").write_text(f"custom_providers: [{{name: m, base_url: {NEW}, key_env: DEEPSEEK_API_KEY}}]")
        self.assertEqual(self.goes("", MANAGED=str(self.root / "managed")), ("default", [NEW], ""))

    def test_a_command_that_prints_a_key_gets_every_key(self):
        for text in ("printenv DEEPSEEK_API_KEY", "op read op://a/b"):
            self.assertEqual(self.goes(f"providers: {{y: {{base_url: {NEW}, key_cmd: '{text}'}}}}"), ("default", [NEW], ""))

        for entry in (f"base_url: {NEW}, key_cmd: ''", "key_cmd: pass z"):  # no command, or no address: not a reason to refuse every key
            self.assertEqual(self.goes(f"providers: {{y: {{{entry}}}}}"), ("default", [], ""), entry)
        self.assertEqual(self.goes("providers: {y: {key_cmd: printenv DEEPSEEK_API_KEY}}")[2], "providers.y.key_cmd")

    def test_other_spellings_of_a_variables_setting(self):
        for k in ("keyEnv", "apiKeyEnv", "api_key_env"):
            self.assertEqual(self.goes(f"providers: {{y: {{baseUrl: {NEW}, {k}: DEEPSEEK_API_KEY}}}}"), ("default", [NEW], ""), k)

    def test_a_custom_endpoint_that_only_env_names(self):
        for n, at in (("OPENROUTER_BASE_URL", "https://api.deepseek.example/v1"), ("CUSTOM_BASE_URL", "api.deepseek.example/v1")):
            env = f"DEEPSEEK_API_KEY={KEY}\n{n}={at}"
            self.assertEqual(self.goes("model: {provider: custom}", env=env), ("default", ["https://api.deepseek.example"], ""), n)
        env = f"DEEPSEEK_API_KEY={KEY}\nCUSTOM_BASE_URL=https://api.deepseek.example/v1"
        self.assertEqual(self.goes("model: {provider: custom}", env=env), ("default", ["https://api.deepseek.example"], ""))

    def test_an_address_that_hermes_picks_the_key_for_by_a_name(self):
        for config, env in ((f"tts: {{provider: deepseek, deepseek: {{base_url: {NEW}/v1}}}}", ""),
                            (f"image_gen: {{deepseek: {{provider: y}}}}\ncustom_providers: [{{name: y, base_url: {NEW}}}]", ""),
                            ("", f"DEEPSEEK_STT_BASE_URL={NEW}/v1"),
                            ("", f"STT_DEEPSEEK_BASE_URL={NEW}/v1")):
            self.assertEqual(self.goes(config, env=f"DEEPSEEK_API_KEY={KEY}\n{env}"), ("default", [NEW], ""), config or env)
        self.assertEqual(self.goes(f"tts: {{openai: {{base_url: {NEW}}}}}\nmcp_servers: {{deepseek: {{url: {NEW}}}}}",
                                   env=f"DEEPSEEK_API_KEY={KEY}\nXAI_STT_BASE_URL={NEW}\nNOT_DEEPSEEKER_BASE_URL={NEW}"), ("default", [], ""))

    def test_a_name_the_person_chose_is_no_provider(self):
        for config, env in ((f"model_aliases: {{deepseek: {{provider: custom, base_url: {NEW}}}}}", ""), (f"model: {{aliases: {{deepseek: {{provider: custom, base_url: {NEW}}}}}}}", ""),
                            ("", f"DEEPSEEK_CN_BASE_URL={NEW}")):  # the last is another provider's own address
            self.assertEqual(self.goes(config, env=f"DEEPSEEK_API_KEY={KEY}\n{env}"), ("default", [], ""), config or env)
        r = self.row("", env=f"DEEPSEEK_API_KEY={KEY}\nDEEPSEEK_BASE_URL={NEW}")
        self.assertEqual(([x["origin"] for x in r["sites"]], r["also"], r["unclear"]), ([NEW], [], ""))

    def test_an_openai_key_goes_to_hosts_hermes_takes_for_openai(self):
        for config, more in (("model: {provider: custom, base_url: 'https://x.openai.azure.com/v1'}", ""), (f"model: {{provider: openrouter, base_url: {NEW}}}", ""),
                             ("", f"OPENROUTER_BASE_URL={NEW}"), (f"voice: {{gpt_live: {{base_url: {NEW}}}}}", "")):
            r = self.row(config, "openai-api", f"OPENAI_API_KEY={KEY}\n{more}")
            self.assertEqual([x["origin"] for x in r["also"]], ["https://x.openai.azure.com" if "azure" in config else NEW], config or more)
        self.assertEqual(self.row("model: {provider: openrouter, base_url: 'https://openrouter.ai/api/v1'}", "openai-api", f"OPENAI_API_KEY={KEY}")["also"], [])

    def test_a_row_of_the_sign_in_store_that_names_the_variable(self):
        said = self.goes("", POOL=json.dumps({"twin": [{"source": "env:DEEPSEEK_API_KEY"}]}))
        self.assertEqual(said, ("default", ["https://twin.example"], ""))

    def test_a_program_of_a_container_gets_the_key(self):
        self.assertEqual(self.goes("terminal: {docker_extra_args: ['-e DEEPSEEK_API_KEY']}"), ("default", [], "terminal.docker_extra_args"))

    def test_a_setting_that_does_not_use_the_key_says_nothing(self):
        self.assertEqual(self.goes(f"custom_providers: [{{name: mine, base_url: {NEW}, key_env: OTHER_DEEPSEEK_API_KEY_2}}]\n"
                                   "agent: {note: 'DEEPSEEK_API_KEY is set'}\nmodel: {provider: deepseek, key_env: DEEPSEEK_API_KEY}"), ("default", [], ""))

    def test_the_keys_a_save_leaves(self):
        env = f"ANTHROPIC_API_KEY={KEY}\nANTHROPIC_TOKEN={KEY}x\nFOO={KEY}y"
        r = self.row("model: {provider: anthropic, key_env: FOO}", "anthropic", env, POOL=json.dumps({"anthropic": [{"source": "manual"}]}))
        self.assertEqual((r["others"], r["pointed"], r["store"]), (["ANTHROPIC_TOKEN"], ["FOO"], True))
        self.assertEqual([x["origin"] for x in r["also"]], ["https://twin.example"])  # it reads the same variable
        r = self.row("", "anthropic", f"ANTHROPIC_API_KEY={KEY}", POOL=json.dumps({"anthropic": [{"source": "env:ANTHROPIC_API_KEY"}]}))
        self.assertEqual((r["others"], r["pointed"], r["store"]), ([], [], False))
        r = self.row("", env=f"DEEPSEEK_API_KEY={KEY}\nDEEPSEEK_API_KEY_2={KEY}\nDEEPSEEK_API_KEY_OLD={KEY}")  # Hermes takes numbered ones too
        self.assertEqual(r["pointed"], ["DEEPSEEK_API_KEY_2"])


if __name__ == "__main__":
    unittest.main()
