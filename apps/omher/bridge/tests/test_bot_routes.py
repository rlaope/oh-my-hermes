"""Where to reply (BOUNDARY rule 75): `bots.routes` reads the host gateway's Slack and Discord multiplex routes
(`gateway.profile_routes` of the default profile, Hermes' gateway/profile_routing.py) that send to one bot, read-only.
Every test uses a temp Hermes home: no real config, no real gateway, nothing written."""
from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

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
            self.assertEqual(set(r), {"name", "platform", "profile", "owner", "guild", "chat", "thread", "user", "enabled",
                                      "also"})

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
        self.assertFalse(got["writes"])
        self.assertFalse([p for p in opened if p.endswith(".env")])
        after = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.home.rglob("*") if p.is_file()}
        self.assertEqual(before, after)
        self.assertEqual(os.stat(self.cfg).st_mtime_ns, mtime)
        self.assertNotIn("xoxb", repr(got))

    def test_an_unreadable_config_is_said_never_read_as_no_route(self):
        write(self.home / "config.yaml", "gateway: [unclosed\n")
        self.assertEqual(self.read("friren"), {"state": "unreadable", "routes": [], "writes": False})

    def test_routes_do_not_apply_without_multiplexing(self):
        write(self.home / "config.yaml", CONFIG.replace("multiplex_profiles: true", "multiplex_profiles: false"))
        self.assertEqual(self.read("friren")["state"], "off")

    def test_top_level_profile_routes_win_as_hermes_reads_them(self):
        write(self.home / "config.yaml", "profile_routes:\n  - {name: top, platform: slack, profile: friren, chat_id: C9}\n"
                                         + CONFIG)
        self.assertEqual([r["name"] for r in self.read("friren")["routes"]], ["top"])

    def test_an_unknown_or_peer_bot_is_refused(self):
        with self.assertRaises(ob.BridgeError):
            self.read("nobody")
        self.assertIn("bots.routes", ob.PEER_REFUSED)
        self.assertNotIn("bots.routes", ob.PEER_FORWARD)


if __name__ == "__main__":
    unittest.main()
