"""Rule 97: a bridge the omher app did not start, pointed at the person's own Hermes home, serves reads only."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

import omher_bridge as ob


class _WS:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, raw: str) -> None:
        self.sent.append(json.loads(raw))


def _frame(bridge: ob.Bridge, op: str, **params) -> dict:
    ws = _WS()
    asyncio.run(bridge._handle_frame(ws, json.dumps({"id": "r1", "op": op, **params})))
    return ws.sent[0]


class RealHomeDetection(unittest.TestCase):
    def test_the_default_home_is_real_and_a_scratch_home_is_not(self) -> None:
        with TemporaryDirectory() as home:
            env = {"HOME": home}
            real = Path(home) / ".hermes"
            self.assertTrue(ob.is_real_hermes_home(real, env, "darwin"))
            self.assertTrue(ob.is_real_hermes_home(Path(home) / ".hermes" / ".", env, "darwin"))
            self.assertFalse(ob.is_real_hermes_home(Path(home) / "scratch-hermes", env, "darwin"))

    def test_a_profile_dir_of_the_real_home_is_the_real_home(self) -> None:
        with TemporaryDirectory() as home:
            root = Path(home) / ".hermes"
            (root / "profiles" / "kami").mkdir(parents=True)
            (root / "config.yaml").write_text("{}", encoding="utf-8")
            self.assertTrue(ob.is_real_hermes_home(root / "profiles" / "kami", {"HOME": home}, "darwin"))

    def test_hermes_home_in_the_environment_does_not_move_the_real_home(self) -> None:
        # a script that exports HERMES_HOME=~/.hermes and starts the bridge is still on the real home
        with TemporaryDirectory() as home:
            env = {"HOME": home, "HERMES_HOME": str(Path(home) / "elsewhere")}
            self.assertTrue(ob.is_real_hermes_home(Path(home) / ".hermes", env, "darwin"))
            self.assertFalse(ob.is_real_hermes_home(Path(home) / "elsewhere", env, "darwin"))


class ReadOnlyBridge(unittest.TestCase):
    def _bridge(self, read_only: bool) -> tuple[ob.Bridge, list[str]]:
        bridge = ob.Bridge(token="t", read_only=read_only)
        called: list[str] = []

        async def create(p):
            called.append("rooms.create")
            return {"room_id": "room-x", "name": p.get("name"), "members": []}

        async def listed(p):
            called.append("rooms.list")
            return {"rooms": []}

        bridge.ops["rooms.create"] = create
        bridge.ops["rooms.list"] = listed
        return bridge, called

    def test_a_write_op_is_refused_before_it_runs(self) -> None:
        bridge, called = self._bridge(True)
        out = _frame(bridge, "rooms.create", bot="default", name="Release Triage", members=["default", "kami"])
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"]["code"], "real_home_guarded")
        self.assertIn("rooms.create", out["error"]["message"])
        self.assertEqual(called, [])

    def test_a_listed_read_still_runs(self) -> None:
        bridge, called = self._bridge(True)
        out = _frame(bridge, "rooms.list", bot="default")
        self.assertTrue(out["ok"], out)
        self.assertEqual(called, ["rooms.list"])

    def test_the_app_bridge_is_unchanged(self) -> None:
        bridge, called = self._bridge(False)
        out = _frame(bridge, "rooms.create", bot="default", name="Team", members=["default", "kami"])
        self.assertTrue(out["ok"], out)
        self.assertEqual(called, ["rooms.create"])

    def test_every_listed_read_is_a_real_op_and_no_state_changing_op_is_listed(self) -> None:
        bridge = ob.Bridge(token="t")
        self.assertEqual(sorted(ob.GUARDED_READ_OPS - set(bridge.ops)), [])
        for op in bridge.ops:
            if op.startswith(("rooms.", "thread.", "chat.", "automations.", "plugins.", "accounts.", "apps.",
                              "bots.", "folder.", "panel.", "peers.", "memory.", "computer.", "cloud.")):
                verb = op.split(".", 1)[1]
                if verb in ("create", "send", "add", "remove", "install", "restart", "delete", "disband", "push",
                            "commit", "open_pr", "attach", "set_active", "toggle", "update", "rename", "open"):
                    self.assertNotIn(op, ob.GUARDED_READ_OPS, op)

    def test_no_emoji_sync_is_scheduled_on_a_guarded_bridge(self) -> None:
        bridge = ob.Bridge(token="t", read_only=True)
        bridge._maybe_schedule_discord_emoji_sync({"name": "default", "path": "/nowhere"})
        self.assertEqual(bridge._discord_emoji_sync_attempted, set())


class LaunchFlags(unittest.TestCase):
    def _read_only(self, argv: list[str], home: str) -> bool:
        seen: dict = {}

        async def fake_amain(args):
            h = Path(args.hermes_home) if args.hermes_home else ob.default_hermes_home()
            seen["ro"] = not (args.app or args.allow_real_home) and ob.is_real_hermes_home(h)
            return 0

        real_amain, real_root = ob.amain, ob.activate_hermes_dependencies
        ob.amain, ob.activate_hermes_dependencies = fake_amain, lambda _root: None
        try:
            import os
            prev = dict(os.environ)
            os.environ["HOME"] = home
            os.environ["LOCALAPPDATA"] = home  # Windows: Hermes' default home is %LOCALAPPDATA%\hermes
            os.environ.pop("HERMES_HOME", None)
            try:
                ob.main(argv)
            finally:
                os.environ.clear()
                os.environ.update(prev)
        finally:
            ob.amain, ob.activate_hermes_dependencies = real_amain, real_root
        return seen["ro"]

    def test_flags(self) -> None:
        with TemporaryDirectory() as home:
            # the home Hermes uses with no HERMES_HOME: ~/.hermes, or %LOCALAPPDATA%\hermes on Windows
            real = str(Path(home) / ("hermes" if sys.platform == "win32" else ".hermes"))
            scratch = str(Path(home) / "scratch")
            self.assertTrue(self._read_only(["--token", "t", "--hermes-home", real], home))
            self.assertTrue(self._read_only(["--token", "t"], home))
            self.assertFalse(self._read_only(["--token", "t", "--app"], home))
            self.assertFalse(self._read_only(["--token", "t", "--allow-real-home"], home))
            self.assertFalse(self._read_only(["--token", "t", "--hermes-home", scratch], home))

    def test_amain_applies_the_same_rule(self) -> None:
        main = Path(ob.__file__).read_text(encoding="utf-8").split("async def amain(args) -> int:", 1)[1]
        self.assertIn("read_only = not (args.app or args.allow_real_home) and is_real_hermes_home(home)", main)


if __name__ == "__main__":
    unittest.main()
