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
sys.path.insert(0, str(Path(__file__).resolve().parent))

import omher_bridge as ob
from symlink_support import CAN_SYMLINK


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


    def test_a_profile_without_a_root_config_is_still_the_real_home(self) -> None:
        with TemporaryDirectory() as home:
            root = Path(home) / ".hermes"
            (root / "profiles" / "kami").mkdir(parents=True)
            self.assertTrue(ob.is_real_hermes_home(root / "profiles" / "kami", {"HOME": home}, "darwin"))
            # a scratch dir that only sits below the root is not the person's home
            (root / "cache" / "scratch").mkdir(parents=True)
            self.assertFalse(ob.is_real_hermes_home(root / "cache" / "scratch", {"HOME": home}, "darwin"))

    def test_another_spelling_of_the_same_directory_is_the_real_home(self) -> None:
        with TemporaryDirectory() as home:
            root = Path(home) / ".hermes"
            root.mkdir()
            env = {"HOME": home}
            self.assertTrue(ob.is_real_hermes_home(Path(home) / "x" / ".." / ".hermes", env, "darwin"))
            if CAN_SYMLINK:
                link = Path(home) / "link-to-hermes"
                link.symlink_to(root)
                self.assertTrue(ob.is_real_hermes_home(link, env, "darwin"))
            upper = Path(home) / ".HERMES"
            if upper.exists():  # a case-insensitive file system (macOS' default APFS)
                self.assertTrue(ob.is_real_hermes_home(upper, env, "darwin"))

    def test_hermes_real_home_counts_when_hermes_moved_home(self) -> None:
        # Hermes' per-profile terminal HOME keeps the real root in HERMES_REAL_HOME
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "real" / ".hermes"
            root.mkdir(parents=True)
            env = {"HOME": str(Path(tmp) / "profile-home"), "HERMES_REAL_HOME": str(root)}
            self.assertTrue(ob.is_real_hermes_home(root, env, "darwin"))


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

    def test_manual_emoji_sync_is_refused_on_a_guarded_bridge(self) -> None:
        self.assertNotIn("memory.sync_discord_emoji", ob.GUARDED_READ_OPS)
        calls: list[tuple[str, str]] = []
        bridge = ob.Bridge(
            token="t",
            read_only=True,
            discord_emoji_request=lambda m, p, _t, _b=None: calls.append((m, p)) or (500, {}),
        )
        out = _frame(bridge, "memory.sync_discord_emoji", bot="default")
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"]["code"], "real_home_guarded")
        self.assertEqual(calls, [])

    def test_a_thread_block_opens_nothing_on_a_guarded_bridge(self) -> None:
        # _split_effects calls op_thread_create / op_chat_send directly, past _handle_frame's guard
        bridge = ob.Bridge(token="t", read_only=True)
        called: list[str] = []
        events: list[tuple[str, dict]] = []

        async def nope(p, **_kw):
            called.append("write")
            return {"thread": "t1", "title": "x"}

        async def emit(event, bot, **fields):
            events.append((event, fields))

        bridge.op_thread_create = nope  # type: ignore[method-assign]
        bridge.op_chat_send = nope  # type: ignore[method-assign]
        bridge.emit = emit  # type: ignore[method-assign]

        class _C:
            name = "default"
            folders: dict = {}

        asyncio.run(bridge._split_effects(_C(), "m1", [{"title": "A", "task": "do"}, {"title": "B", "task": "do"}],
                                          None))
        self.assertEqual(called, [])
        self.assertEqual([(e, f["title"], f["stage"]) for e, f in events],
                         [("thread.split_failed", "A", "create"), ("thread.split_failed", "B", "create")])
        self.assertIn("thread.create", events[0][1]["error"])

    def test_a_guarded_bridge_dials_only_a_running_gateway(self) -> None:
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "profiles" / "kami").mkdir(parents=True)
            (home / "profiles" / "kami" / "config.yaml").write_text("{}", encoding="utf-8")  # a bot needs its config
            dials: list = []

            async def factory(stack, path, endpoint=None):
                dials.append(endpoint)
                raise RuntimeError("stop here")

            async def offline(_path):
                return None

            async def running(_path):
                return "ep-1"

            bridge = ob.Bridge(token="t", hermes_home=home, read_only=True, gateway_factory=factory,
                               gateway_probe=offline)
            with self.assertRaises(ob.BridgeError) as ctx:
                asyncio.run(bridge._conn("kami"))
            self.assertEqual(ctx.exception.code, "bot_offline")
            self.assertEqual(dials, [])  # never connect_gateway() with no endpoint: that starts the gateway
            bridge = ob.Bridge(token="t", hermes_home=home, read_only=True, gateway_factory=factory,
                               gateway_probe=running)
            with self.assertRaises(ob.BridgeError):
                asyncio.run(bridge._conn("kami"))
            self.assertEqual(dials, ["ep-1"])  # the running owner, as-is
            dials.clear()
            app = ob.Bridge(token="t", hermes_home=home, gateway_factory=factory, gateway_probe=offline)
            with self.assertRaises(ob.BridgeError):
                asyncio.run(app._conn("kami"))
            self.assertEqual(dials, [None])  # the app's bridge still starts a stopped gateway, as before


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

    def test_the_token_from_the_environment_is_not_handed_down(self) -> None:
        # git, gh, omh, hermes and a gateway the bridge starts must not inherit the launch token
        import os
        seen: dict = {}

        async def fake_amain(args):
            seen["token"] = args.token
            seen["env"] = os.environ.get("OMHER_BRIDGE_TOKEN")
            return 0

        real_amain, real_root = ob.amain, ob.activate_hermes_dependencies
        ob.amain, ob.activate_hermes_dependencies = fake_amain, lambda _root: None
        prev = dict(os.environ)
        try:
            os.environ["OMHER_BRIDGE_TOKEN"] = "secret-from-env"
            ob.main(["--app"])
        finally:
            os.environ.clear()
            os.environ.update(prev)
            ob.amain, ob.activate_hermes_dependencies = real_amain, real_root
        self.assertEqual(seen["token"], "secret-from-env")
        self.assertIsNone(seen["env"])

    def test_the_token_on_stdin_is_one_line_and_leaves_the_rest(self) -> None:
        import os
        saved = os.dup(0)
        try:
            for sent, token, rest in ((b"made-up-token\nrest", "made-up-token", b"rest"),
                                      (b"made-up-token\r\n", "made-up-token", b""),
                                      (b"half-a-tok", "", b""), (b"", "", b""), (b"x" * 300 + b"\n", "", b"x" * 44 + b"\n")):
                with self.subTest(sent=sent[:20]):
                    read, write = os.pipe()
                    os.write(write, sent)
                    os.close(write)
                    os.dup2(read, 0)
                    os.close(read)
                    self.assertEqual(ob._token_from_stdin(), token)
                    self.assertEqual(os.read(0, 4096), rest)
        finally:
            os.dup2(saved, 0)
            os.close(saved)

    def test_amain_applies_the_same_rule(self) -> None:
        main = Path(ob.__file__).read_text(encoding="utf-8").split("async def amain(args) -> int:", 1)[1]
        self.assertIn("read_only = not (args.app or args.allow_real_home) and is_real_hermes_home(home)", main)


if __name__ == "__main__":
    unittest.main()
