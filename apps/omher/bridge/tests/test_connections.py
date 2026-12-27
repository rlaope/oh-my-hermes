"""`connections.status` (BOUNDARY rule 122): what each source says about one bot's services, read alone, kept with its time,
with no gateway started and nothing secret, nor any words of Hermes, in the answer."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import omher_bridge as ob  # noqa: E402

BOT = "demo-bot"
KEY = "sk-demo-0123456789abcdefghij"
AUTH_LIST = f"""openrouter (2 credentials):
  #1  {KEY} api_key id=abc123 priority=0 env:OPENROUTER_API_KEY ←
  #2  spare                api_key id=abc124 priority=1 manual rate-limited (429) (2h 0m left)

anthropic (1 credentials):
  #1  me@example.com       oauth   id=abc125 priority=0 manual signed out token_revoked (left rotation; sign in again)

"""
VAULT = {"sources": [
    {"name": "local", "display_name": "Hermes vault", "enabled": True, "unlocked": True, "installed": True},
    {"name": "onepassword", "display_name": "1Password", "enabled": True, "unlocked": False, "installed": True},
    {"name": "bitwarden", "display_name": "Bitwarden", "enabled": True, "unlocked": False, "installed": False}]}
PLUGINS = {"plugins": [
    {"name": "weather", "status": "enabled", "settings_schema": [
        {"type": "secret", "env": "WEATHER_KEY", "has_value": False, "value": KEY, "required": True},
        {"type": "secret", "env": "WEATHER_MAP_KEY", "has_value": False, "required": False}, {"type": "text", "key": "city"}]},
    {"name": "notes", "status": "disabled", "settings_schema": [{"type": "secret", "env": "NOTES_KEY", "has_value": True}]},
    {"name": "plain", "status": "enabled", "settings_schema": []}]}
MCP = {"checked_at": 1, "servers": [
    {"name": "notion", "status": "failed", "needs_auth": True, "source": "config"},
    {"name": "deepwiki", "status": "connected", "connected": True, "source": "config"},
    {"name": "from-plugin", "status": "lazy", "source": "plugin", "plugin": "notes"}]}


class Client:
    def __init__(self, **answers) -> None:
        self.answers = {"mcp.servers.status": MCP, "mcp.servers.list": {"servers": []}, "vault.sources": VAULT,
                        "plugins.manage": PLUGINS, **answers}
        self.asked: list[str] = []

    async def rpc(self, method: str, **_params):
        self.asked.append(method)
        answer = self.answers[method]
        if answer == "hang":
            await asyncio.sleep(60)
        if isinstance(answer, Exception):
            raise answer
        return answer


class Connections(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name) / "hermes"
        profile = home / "profiles" / BOT
        profile.mkdir(parents=True)
        (home / "config.yaml").write_text("model: x\n", encoding="utf-8")
        (profile / "config.yaml").write_text(
            "model: x\nmcp_servers:\n  notion:\n    url: https://mcp.example.com/mcp\n    auth: oauth\n"
            f"  deepwiki:\n    url: https://wiki.example.com/{KEY}\n    headers:\n      Authorization: Bearer {KEY}\n"
            "  resting:\n    url: https://rest.example.com\n    enabled: false\n", encoding="utf-8")
        self.bridge = ob.Bridge(token="t", hermes_home=home, omher_home=Path(tmp.name) / "omher")
        self.bridge.platforms.read = mock.Mock(return_value={"available": True, "bots": {BOT: {"log": "read", "platforms": [
            {"platform": "discord", "status": "failed", "reason_kind": "discord_token_rejected", "detail": KEY}]}}})
        for name, value in (("hermes_path", "/x/hermes"), ("hermes_version", "1.0.6"), ("via_cpa", False),
                            ("run_hermes_pool_list", (0, AUTH_LIST))):
            patch = mock.patch.object(ob, name, return_value=value)
            setattr(self, name, patch.start())
            self.addCleanup(patch.stop)
        # the one way to start a gateway: any call of it fails the test
        self.started = mock.AsyncMock(side_effect=AssertionError("started a gateway"))
        self.bridge._conn = self.started

    def attach(self, **answers) -> Client:
        client = Client(**answers)
        conn = ob.Conn(self.bridge._bot(BOT))
        conn.client = client
        self.bridge.conns[BOT] = conn
        return client

    def read(self, source: str, **p) -> dict:
        return asyncio.run(self.bridge.op_connections_status({"bot": BOT, "source": source, **p}))

    def all(self) -> dict[str, dict]:
        async def go():
            answers = await asyncio.gather(*(self.bridge.op_connections_status({"bot": BOT, "source": s})
                                             for s in ob.CONNECTION_SOURCES))
            return {a["source"]: a for a in answers}
        return asyncio.run(go())

    def test_a_bot_that_is_off_is_not_started(self):
        got = self.all()
        self.assertEqual({s: a["why"] for s, a in got.items()},
                         {"messengers": "", "apps": "", "models": "", "plugins": "offline", "managers": "offline"})
        self.assertEqual({r["id"]: (r["config"], r["live"], r["live_why"]) for r in got["apps"]["rows"]},
                         {"notion": ("needs_signin", "", "offline"), "deepwiki": ("installed", "", "offline"),
                          "resting": ("disabled", "", "offline")})
        self.started.assert_not_called()
        self.assertEqual(self.bridge.conns, {})

    def test_each_source_of_a_running_bot(self):
        client = self.attach()
        got = self.all()
        self.assertEqual({a["why"] for a in got.values()}, {""})
        self.assertEqual(got["messengers"]["rows"], [{"id": "discord", "status": "failed", "reason": "discord_token_rejected"}])
        apps = {r["id"]: (r["config"], r["live"], r["needs_auth"]) for r in got["apps"]["rows"]}
        self.assertEqual(apps["notion"], ("needs_signin", "failed", True))
        self.assertEqual(apps["deepwiki"], ("installed", "connected", False))
        self.assertEqual(apps["from-plugin"], ("installed", "lazy", False))
        models = {r["id"]: r for r in got["models"]["rows"]}
        self.assertEqual((models["openrouter"]["ok"], models["openrouter"]["exhausted"]), (1, 1))
        self.assertGreater(models["openrouter"]["resets_at"], got["models"]["checked_at"] + 7000)
        self.assertEqual(models["anthropic"]["dead"], 1)  # Hermes 1.0.6 says "signed out"
        self.assertEqual(got["plugins"]["rows"], [
            {"id": "weather", "enabled": True, "saved": 0, "missing": ["WEATHER_KEY"], "missing_n": 1,
             "optional": ["WEATHER_MAP_KEY"], "optional_n": 1},
            {"id": "notes", "enabled": False, "saved": 1, "missing": [], "missing_n": 0, "optional": [], "optional_n": 0}])
        self.assertEqual(got["managers"]["rows"], [{"id": "onepassword", "name": "1Password", "enabled": True, "unlocked": False}])
        self.assertNotIn("vault.list", client.asked)
        self.assertNotIn("vault.unlock", client.asked)
        self.started.assert_not_called()

    def test_no_key_account_or_hermes_words_in_the_answer(self):
        self.attach(**{"vault.sources": RuntimeError(f"refused {KEY}")})
        said = json.dumps(self.all())
        for secret in (KEY, "me@example.com", "OPENROUTER_API_KEY", "abc123", "refused", "example.com"):
            self.assertNotIn(secret, said)

    def test_one_that_hangs_or_fails_says_so_alone(self):
        self.attach(**{"plugins.manage": "hang", "vault.sources": RuntimeError("no"), "mcp.servers.status": "hang"})
        with mock.patch.object(ob, "CONNECTIONS_TIMEOUT", 0.4):
            got = self.all()
        self.assertEqual({s: a["why"] for s, a in got.items()},
                         {"messengers": "", "apps": "", "models": "", "plugins": "timeout", "managers": "failed"})
        self.assertEqual({r["live_why"] for r in got["apps"]["rows"]}, {"timeout"})

    def test_sources_that_could_not_be_read(self):
        self.bridge.platforms.read.return_value = {"available": False, "bots": {}}
        self.run_hermes_pool_list.return_value = (1, "Traceback")
        self.assertEqual(self.read("messengers")["why"], "failed")
        self.assertEqual(self.read("models")["why"], "failed")
        self.hermes_path.return_value = None
        self.bridge._connections.clear()
        self.assertEqual(self.read("models")["why"], "missing")
        with self.assertRaises(ob.BridgeError):
            self.read("secrets")

    def test_an_answer_is_kept_with_its_time_and_shared(self):
        async def go():
            ask = {"bot": BOT, "source": "models"}
            one, two = await asyncio.gather(self.bridge.op_connections_status(ask), self.bridge.op_connections_status(ask))
            return one, two, await self.bridge.op_connections_status(ask), await self.bridge.op_connections_status({**ask, "fresh": True})
        one, *rest = asyncio.run(go())
        self.assertTrue(all(r == one for r in rest))
        self.assertEqual(self.run_hermes_pool_list.call_count, 1)  # `fresh` within the floor is the same read
        with mock.patch.object(ob, "CONNECTIONS_FLOOR", 0):
            self.read("models", fresh=True)
        self.assertEqual(self.run_hermes_pool_list.call_count, 2)

    def test_a_change_shows_at_once_and_a_failure_is_not_kept(self):
        self.read("models")
        self.read("models")
        self.assertEqual(self.run_hermes_pool_list.call_count, 1)
        home = self.bridge.home
        for path in (home / "profiles" / BOT / "auth.json", home / "profiles" / BOT / ".env", home / "auth.json"):
            path.write_text("{}", encoding="utf-8")  # a sign-in or a key, made anywhere
            n = self.run_hermes_pool_list.call_count
            self.read("models")
            self.read("models")
            self.assertEqual(self.run_hermes_pool_list.call_count, n + 1, path)
        n = self.run_hermes_pool_list.call_count
        self.assertEqual(self.read("plugins")["why"], "offline")
        client = self.attach()  # the bot's gateway came up
        self.read("models")
        self.assertEqual(self.run_hermes_pool_list.call_count, n + 1)
        self.assertEqual(self.read("plugins")["rows"][0]["missing"], ["WEATHER_KEY"])
        client.answers["plugins.manage"] = {"plugins": [{"name": "weather", "status": "enabled", "settings_schema": [
            {"type": "secret", "env": "WEATHER_KEY", "has_value": True}]}]}
        self.assertEqual(self.read("plugins")["rows"][0]["missing"], [])  # what a gateway tells is never kept
        self.run_hermes_pool_list.return_value = (1, "no")
        with mock.patch.object(ob, "CONNECTIONS_FLOOR", 0):
            self.assertEqual(self.read("models", fresh=True)["why"], "failed")
        self.run_hermes_pool_list.return_value = (0, AUTH_LIST)
        self.assertEqual(self.read("models")["why"], "")

    def test_a_file_written_with_its_old_time_and_size(self):
        env = self.bridge.home / "profiles" / BOT / ".env"
        env.write_text("A=1", encoding="utf-8")
        was = env.stat()
        before = self.bridge._connections_stamp(self.bridge._bot(BOT))
        self.assertEqual(self.bridge._connections_stamp(self.bridge._bot(BOT)), before)
        time.sleep(0.02)
        env.write_text("A=2", encoding="utf-8")
        os.utime(env, ns=(was.st_atime_ns, was.st_mtime_ns))
        after = self.bridge._connections_stamp(self.bridge._bot(BOT))
        if os.name == "nt":  # its ctime is when the file was made: the next test is what still ends the kept answer
            self.assertEqual(after, before)
        else:
            self.assertNotEqual(after, before)

    def test_a_change_the_stamp_misses_shows_with_fresh_or_when_the_minute_is_over(self):
        clock = [1000.0]
        with mock.patch.object(self.bridge, "_connections_stamp", return_value=("the same",)), \
                mock.patch.object(ob.time, "monotonic", side_effect=lambda: clock[0]):
            self.assertEqual(len(self.read("models")["rows"]), 2)
            self.run_hermes_pool_list.return_value = (0, "")
            clock[0] += 3
            self.assertEqual(len(self.read("models")["rows"]), 2)  # not seen
            self.assertEqual(self.read("models", fresh=True)["rows"], [])  # Check again
            self.run_hermes_pool_list.return_value = (0, AUTH_LIST)
            clock[0] += 59
            self.assertEqual(self.read("models")["rows"], [])
            clock[0] += 2
            self.assertEqual(len(self.read("models")["rows"]), 2)

    def test_every_attachment_is_a_change_even_with_the_same_client_and_a_new_conn(self):
        async def go():
            self.bridge.gateway_factory = mock.AsyncMock(return_value=Client())
            self.bridge._pump = self.bridge._monitor_connection = mock.AsyncMock()
            stamps = []
            for _ in range(2):
                await ob.Bridge._conn(self.bridge, BOT)
                stamps.append(self.bridge._connections_stamp(self.bridge._bot(BOT)))
                self.bridge.conns.clear()
            return stamps
        one, two = asyncio.run(go())
        self.assertNotEqual(one, two)

    def test_messengers_are_asked_again_after_a_failed_run_and_not_kept_here(self):
        platforms = {"available": True, "bots": {BOT: {"log": "read", "platforms": [
            {"platform": "discord", "status": "connected", "reason_kind": ""}]}}}
        run, clock = mock.Mock(return_value=None), [0.0]
        self.bridge.platforms = ob.PlatformStates(self.bridge.home, find=lambda: "omh", run=run, clock=lambda: clock[0])
        with mock.patch.object(ob, "platform_rows", side_effect=lambda got: got and platforms["bots"]):
            self.assertEqual(self.read("messengers")["why"], "failed")
            run.return_value = platforms
            clock[0] = 3.0  # well within the two minutes a failed run is kept for others
            self.assertEqual(self.read("messengers")["rows"][0]["status"], "connected")
            self.read("messengers")
            self.assertEqual(run.call_count, 2)
            platforms["bots"][BOT]["platforms"][0]["status"] = "failed"
            clock[0] = 34.0
            self.assertEqual(self.read("messengers")["rows"][0]["status"], "failed")

    def test_asks_that_wait_for_a_slow_messenger_run_share_it(self):
        clock, began, gate, runs = [0.0], threading.Event(), threading.Event(), []

        def run(*_):
            runs.append(1)
            began.set()
            gate.wait(5)
            clock[0] = 10.0  # the run took ten seconds
        states = ob.PlatformStates(self.bridge.home, find=lambda: "omh", run=run, clock=lambda: clock[0])
        asks = [threading.Thread(target=states.read, args=(True,)) for _ in range(4)]
        asks[0].start()
        began.wait(5)
        for t in asks[1:]:
            t.start()
        time.sleep(0.1)
        gate.set()
        for t in asks:
            t.join(5)
        self.assertEqual(len(runs), 1)

    def test_a_fresh_ask_gets_a_read_that_starts_after_it(self):
        async def go():
            client = self.attach()
            gate, began = asyncio.Event(), []
            real = client.rpc

            async def rpc(method, **params):
                began.append(len(client.answers["vault.sources"]["sources"]))
                answer = await real(method, **params)
                await gate.wait()
                return answer
            client.rpc = rpc
            ask = {"bot": BOT, "source": "managers"}
            first = asyncio.ensure_future(self.bridge.op_connections_status(ask))
            while not began:
                await asyncio.sleep(0)
            client.answers["vault.sources"] = {"sources": []}  # what the person just changed
            later = [asyncio.ensure_future(self.bridge.op_connections_status({**ask, "fresh": True})) for _ in range(2)]
            joined = asyncio.ensure_future(self.bridge.op_connections_status(ask))
            await asyncio.sleep(0.05)
            gate.set()
            return [len(a["rows"]) for a in await asyncio.gather(first, joined, *later)], len(began)
        self.assertEqual(asyncio.run(go()), ([1, 1, 0, 0], 2))

    def test_messengers_carry_the_time_of_the_real_read(self):
        self.bridge.platforms.read_at = 1000.5
        self.assertEqual(self.read("messengers")["checked_at"], 1000)
        clock = [0.0]
        states = ob.PlatformStates(self.bridge.home, find=lambda: "omh", run=lambda *_: None, clock=lambda: clock[0])
        with mock.patch.object(ob.time, "time", return_value=50.0):
            states.read()
        with mock.patch.object(ob.time, "time", return_value=60.0):
            states.read()
        self.assertEqual(states.read_at, 50.0)


if __name__ == "__main__":
    unittest.main()
