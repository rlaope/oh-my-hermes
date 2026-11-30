"""Where to reply (BOUNDARY rule 75): `bots.routes` reads the host gateway's Slack and Discord multiplex routes
(`gateway.profile_routes` of the default profile, Hermes' gateway/profile_routing.py) that send to one bot, read-only.
Every test uses a temp Hermes home: no real config, no real gateway, nothing written."""
from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import tempfile
import json
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402

# a host whose app owner is kami (only kami's profile holds the Slack and Discord apps), default holding none
CONFIG = """model: x
gateway:
  multiplex_profiles: true
  profile_routes:
    - name: friren-research
      platform: slack
      profile: friren
      bot_profile: kami
      guild_id: T0000000001
      chat_id: C0000000003
    - name: hermes-research
      platform: slack
      profile: hermes
      bot_profile: kami
      guild_id: T0000000001
      chat_id: C0000000003
    - name: friren-other-workspace
      platform: slack
      profile: friren
      bot_profile: kami
      guild_id: T0000000002
      chat_id: C0000000003
    - name: friren-discord
      platform: discord
      profile: friren
      guild_id: 1100000000000000001
      chat_id: 1100000000000000010
    - name: friren-one-thread
      platform: discord
      profile: friren
      guild_id: 1100000000000000001
      chat_id: 1100000000000000010
      thread_id: 1100000000000000099
    - name: manual-kami-dm
      platform: telegram
      profile: kami
      chat_id: 42
    - name: bad-target
      platform: slack
      profile: ../etc
      chat_id: C1
    - platform: slack
      profile: friren
      chat_id: "C0000000004; rm -rf ~"
      enabled: false
"""


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class Routes(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name) / "hermes"
        self.cfg = write(self.home / "config.yaml", CONFIG)
        for bot in ("kami", "friren", "hermes"):
            write(self.home / "profiles" / bot / "config.yaml", "model: x\n")
        # the app owner's token file: its name only matters to Hermes; the read must never open it
        self.env = write(self.home / "profiles" / "kami" / ".env", "SLACK_BOT_TOKEN=xoxb-never-read\n")
        self.bridge = ob.Bridge(token="t", hermes_home=self.home)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def read(self, bot: str) -> dict:
        return asyncio.run(self.bridge.op_bots_routes({"bot": bot}))

    def test_a_named_transport_owner_is_kept_and_default_lacks_an_app(self):
        rows = self.read("friren")["routes"]
        slack = [r for r in rows if r["platform"] == "slack" and r["enabled"]]
        self.assertEqual({r["owner"] for r in slack}, {"kami"})
        # a route that names no bot_profile goes through the default profile's app
        self.assertEqual({r["owner"] for r in rows if r["platform"] == "discord"}, {"default"})

    def test_two_bots_reusing_one_app_are_named_on_the_shared_place(self):
        rows = {r["name"]: r for r in self.read("friren")["routes"]}
        self.assertEqual(rows["friren-research"]["also"], ["hermes"])
        self.assertEqual({r["name"]: r["also"] for r in self.read("hermes")["routes"]}, {"hermes-research": ["friren"]})

    def test_platform_guild_and_channel_stay_separate(self):
        rows = {r["name"]: r for r in self.read("friren")["routes"]}
        # the same channel id in another workspace is another place: no conflict with the first
        self.assertEqual(rows["friren-other-workspace"]["guild"], "T0000000002")
        self.assertEqual(rows["friren-other-workspace"]["also"], [])
        # Discord ids that YAML reads as numbers come back as their text, as Hermes matches them
        self.assertEqual(rows["friren-discord"]["chat"], "1100000000000000010")
        # a more specific route (one thread) is listed as its own route, not folded into the channel's
        self.assertEqual(rows["friren-one-thread"]["thread"], "1100000000000000099")
        self.assertIsNone(rows["friren-discord"]["thread"])

    def test_only_slack_and_discord_routes_to_this_bot_and_only_checked_fields(self):
        names = [r["name"] for r in self.read("friren")["routes"]]
        self.assertNotIn("manual-kami-dm", names)
        self.assertEqual([r["name"] for r in self.read("kami")["routes"]], [])  # its Telegram route is not this page's
        bad = [r for r in self.read("friren")["routes"] if not r["enabled"]]
        self.assertEqual(len(bad), 1)
        self.assertIsNone(bad[0]["chat"])  # an id of another shape is left out, never passed on
        for r in self.read("friren")["routes"]:
            self.assertEqual(set(r), {"index", "name", "platform", "profile", "owner", "guild", "chat", "thread", "user",
                                      "enabled", "also", "owned"})

    def test_the_read_writes_nothing_and_opens_no_token_file(self):
        before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.home.rglob("*") if p.is_file()}
        mtime = os.stat(self.cfg).st_mtime_ns
        opened: list[str] = []
        real_open = open

        def spy(file, *a, **k):
            opened.append(str(file))
            return real_open(file, *a, **k)

        import builtins
        builtins.open, saved = spy, builtins.open
        try:
            got = self.read("friren")
        finally:
            builtins.open = saved
        self.assertFalse([p for p in opened if p.endswith(".env")])
        after = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.home.rglob("*") if p.is_file()}
        self.assertEqual(before, after)
        self.assertEqual(os.stat(self.cfg).st_mtime_ns, mtime)
        self.assertNotIn("xoxb", repr(got))

    def test_an_unreadable_config_is_said_never_read_as_no_route(self):
        write(self.home / "config.yaml", "gateway: [unclosed\n")
        got = self.read("friren")
        self.assertEqual((got["state"], got["routes"], got["editable"], got["base"]), ("unreadable", [], False, None))

    def test_a_retired_multiplex_false_does_not_turn_routes_off(self):
        # F1: Hermes 0.23.5 retired `multiplex_profiles: false` (gateway_multiplex_mode.resolve_multiplex_mode settles it
        # like an unset key), so the config alone never says routes do not apply
        write(self.home / "config.yaml", CONFIG.replace("multiplex_profiles: true", "multiplex_profiles: false"))
        got = self.read("friren")
        self.assertEqual(got["state"], "ok")
        self.assertTrue(got["routes"])
        write(self.home / "config.yaml", "multiplex_profiles: false\n" + CONFIG)
        self.assertEqual(self.read("friren")["state"], "ok")

    def test_routes_are_off_only_when_the_live_host_says_it_runs_standalone(self):
        write(self.home / "gateway_state.json", json.dumps({"multiplex_standalone_reason": "kami still runs its own gateway"}))
        with mock.patch.object(ob, "_hermes_gateway_pid", lambda home: None):
            self.assertEqual(self.read("friren")["state"], "ok")  # no live host: its old record is history
        status = type(sys)("gateway.status")
        status.read_runtime_status = lambda path: json.loads(Path(path).read_text(encoding="utf-8"))
        with mock.patch.object(ob, "_hermes_gateway_pid", lambda home: 4242), \
                mock.patch.dict(sys.modules, {"gateway": type(sys)("gateway"), "gateway.status": status}):
            got = self.read("friren")
        self.assertEqual((got["state"], got["why"]), ("off", "kami still runs its own gateway"))

    def test_a_null_top_level_list_does_not_hide_the_gateway_list(self):
        # F2: Hermes' `_bridge_lookup` mode `none` falls back to `gateway.profile_routes` when the top-level value is null
        write(self.home / "config.yaml", "profile_routes: null\n" + CONFIG)
        got = self.read("friren")
        self.assertIn("friren-research", [r["name"] for r in got["routes"]])
        self.assertTrue(got["editable"])

    def test_top_level_profile_routes_win_as_hermes_reads_them(self):
        write(self.home / "config.yaml", "profile_routes:\n  - {name: top, platform: slack, profile: friren, chat_id: C9}\n"
                                         + CONFIG)
        got = self.read("friren")
        self.assertEqual([r["name"] for r in got["routes"]], ["top"])
        # the commands write `gateway.profile_routes`, which this list shadows: no change offered
        self.assertEqual((got["editable"], got["blocked"]), (False, "top_level"))

    def test_an_unknown_or_peer_bot_is_refused(self):
        with self.assertRaises(ob.BridgeError):
            self.read("nobody")
        self.assertIn("bots.routes", ob.PEER_REFUSED)
        self.assertNotIn("bots.routes", ob.PEER_FORWARD)


class FakeHermes:
    """`hermes -p default config get|set gateway.profile_routes` as Hermes 0.23.5 does them on the temp home (proved
    against the real v0.23.5 CLI in a scratch home, see the PR): `get --json` prints the stored list as JSON (`[]` when
    absent); `set` parses the one JSON argument and stores it under `gateway`. `before_set` runs just before a set
    writes (another writer), `drift` changes what a set stores (a read-back mismatch)."""

    def __init__(self, home: Path):
        self.home, self.argvs, self.before_set, self.drift, self.set_code = home, [], None, None, 0

    def __call__(self, argv, home, timeout):
        import yaml
        self.argvs.append(list(argv))
        path = self.home / "config.yaml"
        cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if argv[4] == "get":
            return 0, json.dumps((cfg.get("gateway") or {}).get("profile_routes") or [], ensure_ascii=False) + "\n"
        if self.before_set:
            self.before_set()
            cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if self.set_code:
            return self.set_code, "✗ Value for 'gateway.profile_routes' is not valid — nothing was written."
        value = yaml.safe_load(argv[6])
        if self.drift:
            value = self.drift(value)
        cfg.setdefault("gateway", {})["profile_routes"] = value
        path.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
        return 0, f"✓ Set gateway.profile_routes = {value!r} in {path}\n  Running gateway applied it now: restarted slack\n"


class Assign(unittest.TestCase):
    """bots.routes_set: compare before write, one entry changed, read back; all on a temp home with a fake Hermes."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name) / "hermes"
        # a manual thread route (more specific), a manual route with quotes and a newline in its name, ids YAML reads as
        # numbers: none of them may change when omher adds, removes or replaces its own
        self.cfg = write(self.home / "config.yaml", """model: x
gateway:
  profile_routes:
    - name: "manual \\"q\\" line\\nbreak"
      platform: discord
      guild_id: 1100000000000000001
      chat_id: '1100000000000000010'
      thread_id: '1100000000000000099'
      profile: friren
    - name: hermes-research
      platform: slack
      profile: hermes
      bot_profile: kami
      guild_id: T0000000001
      chat_id: C0000000003
      enabled: true
    - {name: off-one, platform: slack, profile: hermes, chat_id: C0000000009, enabled: false}
""")
        for bot in ("kami", "friren", "hermes", "solo"):
            write(self.home / "profiles" / bot / "config.yaml", "model: x\n")
        write(self.home / "profiles" / "solo" / "config.yaml", "gateway:\n  standalone: true\n")
        self.env = write(self.home / "profiles" / "kami" / ".env", "SLACK_BOT_TOKEN=***\n")
        self.hermes = FakeHermes(self.home)
        self._patches = [mock.patch.object(ob, "_run_hermes_argv", self.hermes),
                         mock.patch.object(ob, "hermes_path", lambda *a, **k: "/stub/hermes"),
                         mock.patch.object(ob, "_hermes_gateway_pid", lambda home: None)]
        for pt in self._patches:
            pt.start()
        self.bridge = ob.Bridge(token="t", hermes_home=self.home)

    def tearDown(self) -> None:
        for pt in reversed(self._patches):
            pt.stop()
        self._tmp.cleanup()

    def stored(self) -> list:
        import yaml
        return yaml.safe_load(self.cfg.read_text(encoding="utf-8"))["gateway"]["profile_routes"]

    def read(self, bot: str = "friren") -> dict:
        return asyncio.run(self.bridge.op_bots_routes({"bot": bot}))

    def change(self, **p) -> dict:
        p.setdefault("bot", "friren")
        p.setdefault("base", self.read(p["bot"])["base"])
        return asyncio.run(self.bridge.op_bots_routes_set(p))

    def assertRefused(self, code: str, **p) -> None:
        with self.assertRaises(ob.BridgeError) as cm:
            self.change(**p)
        self.assertEqual(cm.exception.code, code, cm.exception.message)

    def test_the_two_argv_forms_exactly(self):
        self.assertEqual(ob.routes_get_argv("/h"), ["/h", "-p", "default", "config", "get", "gateway.profile_routes", "--json"])
        argv = ob.routes_set_argv("/h", [{"name": 'a "q"\nb; $(id)', "platform": "slack"}])
        self.assertEqual(argv[:6], ["/h", "-p", "default", "config", "set", "gateway.profile_routes"])
        # quotes and a newline in a name stay inside the one JSON argument
        self.assertEqual(len(argv), 7)
        self.assertEqual(json.loads(argv[6]), [{"name": 'a "q"\nb; $(id)', "platform": "slack"}])
        with self.assertRaises(ValueError):
            ob.routes_set_argv("C:/hermes/hermes.cmd", [])

    def test_add_keeps_every_other_route_byte_equal_and_names_the_app_owner(self):
        before = self.stored()
        got = self.change(action="add", platform="slack", owner="kami", guild="T0000000001", chat="C0000000004")
        self.assertEqual(got["outcome"], "ok", got)
        self.assertEqual(got["note"], "Running gateway applied it now: restarted slack")
        after = self.stored()
        self.assertEqual([json.dumps(e) for e in after[:3]], [json.dumps(e) for e in before])
        self.assertEqual(after[3], {"name": "omher-friren-slack-C0000000004", "platform": "slack", "guild_id": "T0000000001",
                                    "chat_id": "C0000000004", "profile": "friren", "bot_profile": "kami"})
        # get, set, get: exactly the two argv forms
        self.assertEqual([a[4] for a in self.hermes.argvs], ["get", "set", "get"])
        self.assertEqual([r["name"] for r in got["routes"] if r["owned"]], ["omher-friren-slack-C0000000004"])
        self.assertTrue(self.env.read_text().startswith("SLACK_BOT_TOKEN"))  # the app and its credential stay

    def test_a_default_app_gets_no_bot_profile(self):
        self.change(action="add", platform="discord", owner="default", guild="1100000000000000001", chat="1100000000000000011")
        self.assertNotIn("bot_profile", self.stored()[-1])

    def test_remove_drops_only_the_owned_route(self):
        self.change(action="add", platform="slack", owner="kami", chat="C0000000004")
        before = self.stored()
        idx = next(r["index"] for r in self.read()["routes"] if r["owned"])
        got = self.change(action="remove", index=idx)
        self.assertEqual(got["outcome"], "ok", got)
        self.assertEqual(self.stored(), before[:idx] + before[idx + 1:])
        # a manual route of this bot is never removed by omher
        self.assertRefused("bad_request", action="remove", index=0)
        self.assertTrue(self.env.exists())

    def test_an_existing_assignment_is_a_conflict_and_replace_changes_only_that_entry(self):
        self.assertRefused("conflict", action="add", platform="slack", owner="kami", guild="T0000000001", chat="C0000000003")
        self.assertEqual(self.hermes.argvs[-1][4], "get")  # refused after the read, before any set
        before = self.stored()
        got = self.change(action="replace", index=1, platform="slack", owner="kami", guild="T0000000001", chat="C0000000003")
        self.assertEqual(got["outcome"], "ok", got)
        after = self.stored()
        self.assertEqual([after[0], after[2]], [before[0], before[2]])
        self.assertEqual(after[1]["profile"], "friren")
        # the same channel with no workspace named is held too (the route that names it would win silently)
        self.assertRefused("conflict", action="add", platform="slack", owner="kami", chat="C0000000003", bot="kami")
        # a disabled route at a place is no conflict; another workspace's same channel id is another place
        self.assertEqual(self.change(action="add", platform="slack", owner="default", chat="C0000000009")["outcome"], "ok")
        self.assertEqual(self.change(action="add", platform="slack", owner="kami", guild="T0000000002",
                                     chat="C0000000003", bot="kami")["outcome"], "ok")

    def test_a_changed_list_is_refused_and_nothing_is_written(self):
        base = self.read()["base"]
        text = self.cfg.read_text(encoding="utf-8").replace("off-one", "off-two")
        self.cfg.write_text(text, encoding="utf-8")
        self.assertRefused("changed", action="add", platform="slack", owner="kami", chat="C0000000004", base=base)
        self.assertEqual(self.cfg.read_text(encoding="utf-8"), text)
        self.assertNotIn("set", [a[4] for a in self.hermes.argvs])

    def test_a_read_back_that_differs_is_not_saved(self):
        self.hermes.drift = lambda v: v[:-1]
        got = self.change(action="add", platform="slack", owner="kami", chat="C0000000004")
        self.assertEqual(got["outcome"], "failed")
        self.assertIn("not the one omher wrote", got["line"])
        self.hermes.drift = None
        self.hermes.set_code = 1
        got = self.change(action="add", platform="slack", owner="kami", chat="C0000000005")
        self.assertEqual((got["outcome"], got["line"]), ("failed", "✗ Value for 'gateway.profile_routes' is not valid — nothing was written."))

    def test_invalid_targets_are_refused_before_anything_runs(self):
        for bad in ({"chat": "C1; rm -rf ~"}, {"chat": "-p"}, {"platform": "telegram"}, {"owner": "nobody"},
                    {"owner": "../etc"}, {"guild": "T 1"}, {"chat": None}):
            self.hermes.argvs.clear()
            p = {"action": "add", "platform": "slack", "owner": "kami", "chat": "C0000000004", **bad}
            with self.assertRaises(ob.BridgeError, msg=bad):
                self.change(**p)
            self.assertNotIn("set", [a[4] for a in self.hermes.argvs], bad)
        self.assertRefused("bad_request", bot="default", action="add", platform="slack", owner="kami", chat="C0000000004")
        # a standalone bot or app owner is not served by the host's routes
        self.assertRefused("standalone", bot="solo", action="add", platform="slack", owner="kami", chat="C0000000004")
        self.assertRefused("standalone", action="add", platform="slack", owner="solo", chat="C0000000004")
        self.assertIn("bots.routes_set", ob.PEER_REFUSED)
        self.assertNotIn("bots.routes_set", ob.PEER_FORWARD)

    def test_the_new_list_passes_hermes_own_parser_rules(self):
        new, entry = ob.route_change([], "friren", "add", None, "slack", "kami", "T1", "C1")
        self.assertEqual(ob.route_entry_problem(entry), "")
        for bad in ({"platform": "slack", "profile": "friren", "chat_id": "C1", "user_id": " "},
                    {"platform": "slack", "profile": "Bad Name", "chat_id": "C1"},
                    {"platform": "", "profile": "friren", "chat_id": "C1"}):
            self.assertTrue(ob.route_entry_problem(bad), bad)


if __name__ == "__main__":
    unittest.main()
