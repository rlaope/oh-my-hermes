"""Delete bot (BOUNDARY rule 76): one fixed `hermes -p default profile delete -y <name>` through the shared Hermes
runner, only for the exact name the person typed, the bot from the bridge's own list; refused for `default`, a name
Hermes keeps, an unknown bot, a bot whose own gateway runs, a bot omher runs a turn for and a bot on another computer.
Every test uses a temp Hermes home and a fake runner: no real profile, no real `hermes`."""
from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class Argv(unittest.TestCase):
    def test_the_one_argv_names_the_main_profile_and_the_bot_as_one_element(self):
        self.assertEqual(ob.profile_delete_argv("/h/hermes", "ops-bot"),
                         ["/h/hermes", "-p", "default", "profile", "delete", "-y", "ops-bot"])

    def test_a_name_that_reads_as_a_flag_or_breaks_hermes_rule_is_refused(self):
        for name in ("-y", "--", "--yes", "-p", "default", "hermes", "test", "Ops", "a b", "../x", "x;y", "", None, 3, "a" * 65,
                     "far:ops-bot"):
            with self.assertRaises(ValueError, msg=repr(name)):
                ob.profile_delete_argv("/h/hermes", name)

    def test_the_shared_runner_runs_it_with_a_60_second_stop(self):
        seen: dict = {}

        def fake(argv, home, timeout):
            seen.update(argv=argv, home=home, timeout=timeout)
            return 0, "ok"

        with mock.patch.object(ob, "_run_hermes_argv", fake):
            ob.run_hermes_profile_delete("/h/hermes", "ops-bot", Path("/home/h"), ob.PROFILE_DELETE_TIMEOUT)
        self.assertEqual(seen, {"argv": ["/h/hermes", "-p", "default", "profile", "delete", "-y", "ops-bot"],
                                "home": Path("/home/h"), "timeout": 60.0})


class Delete(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name) / "hermes"
        write(self.home / "config.yaml", "model: x\n")
        write(self.home / "profiles" / "ops-bot" / "config.yaml", "model: x\n")
        write(self.home / "profiles" / "ops-bot" / "profile.yaml", "description: Watches deploys\n")
        self.bridge = ob.Bridge(token="t", hermes_home=self.home)
        self.runs: list[tuple] = []
        self.effect = self.gone
        self.events: list[tuple] = []

        def fake(hermes, name, home, timeout):
            self.runs.append((hermes, name, Path(home), timeout))
            return self.effect(name)

        async def emit(event, bot, **kw):
            self.events.append((event, bot))

        self.bridge.emit = emit
        self._patches = [mock.patch.object(ob, "run_hermes_profile_delete", fake),
                         mock.patch.object(ob, "hermes_path", lambda *a, **k: "/stub/hermes"),
                         mock.patch.object(ob, "_hermes_gateway_pid", lambda home: None)]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def gone(self, name: str):
        shutil.rmtree(self.home / "profiles" / name)
        return 0, f"✓ Removed {self.home / 'profiles' / name}\n\nProfile '{name}' deleted.\n"

    def op(self, **p):
        return asyncio.run(self.bridge.op_bots_delete(p))

    def refused(self, code: str, **p) -> str:
        with self.assertRaises(ob.BridgeError) as cm:
            self.op(**p)
        self.assertEqual(cm.exception.code, code, cm.exception.message)
        return cm.exception.message

    def test_delete_runs_the_one_argv_and_reads_the_folder_back(self):
        self.assertEqual(self.op(bot="ops-bot", confirm="ops-bot"), {"outcome": "ok", "bot": "ops-bot"})
        self.assertEqual(self.runs, [("/stub/hermes", "ops-bot", self.home, ob.PROFILE_DELETE_TIMEOUT)])
        self.assertNotIn("ops-bot", [b["name"] for b in ob.discover_bots(self.home)])
        self.assertEqual(self.events, [("bots.update", "ops-bot")])

    def test_the_typed_name_must_be_the_profile_id_exactly(self):
        for typed in (None, "", "Ops-bot", " ops-bot", "ops-bot ", "оps-bot", "ops‐bot", 7):
            self.refused("bad_request", bot="ops-bot", confirm=typed)
        self.assertEqual(self.runs, [])

    def test_default_a_kept_name_an_unknown_bot_and_flag_names_run_nothing(self):
        self.assertIn("main profile", self.refused("bad_request", bot="default", confirm="default"))
        self.refused("unknown_bot", bot="nope", confirm="nope")
        for name in ("-y", "--", "--yes", "", None, "a b"):
            self.refused("bad_request", bot=name, confirm=name)
        self.assertEqual(self.runs, [])

    def test_a_bot_whose_own_gateway_runs_is_refused(self):
        with mock.patch.object(ob, "_hermes_gateway_pid", lambda home: 4242 if Path(home).name == "ops-bot" else None):
            msg = self.refused("gateway_running", bot="ops-bot", confirm="ops-bot")
        self.assertIn("hermes -p ops-bot gateway stop", msg)
        self.assertEqual(self.runs, [])
        self.assertTrue((self.home / "profiles" / "ops-bot").is_dir())

    def test_a_bot_omher_runs_a_turn_for_is_refused(self):
        conn = ob.Conn(ob.discover_bots(self.home)[1])
        conn.in_turn = True
        self.bridge.conns["ops-bot"] = conn
        self.refused("busy", bot="ops-bot", confirm="ops-bot")
        self.assertEqual(self.runs, [])

    def test_a_bot_on_another_computer_is_refused_before_anything(self):
        self.bridge.peers["far"] = ob.PeerLink("far", "Far", "h", "ws://127.0.0.1:1/x")
        with self.assertRaises(ob.BridgeError) as cm:
            asyncio.run(self.bridge._peer_op({"op": "bots.delete", "bot": "far:ops-bot", "confirm": "ops-bot"}))
        self.assertEqual(cm.exception.code, "remote_bot")
        self.assertIn("on the computer it runs on", cm.exception.message)
        self.assertNotIn("bots.delete", ob.PEER_FORWARD)
        self.assertEqual(self.runs, [])

    def test_a_failed_or_stopped_delete_shows_hermes_own_words_and_keeps_the_bot_listed(self):
        self.effect = lambda name: (1, "Error: a running gateway still owns this profile; retry the delete once it settles\n")
        r = self.op(bot="ops-bot", confirm="ops-bot")
        self.assertEqual((r["outcome"], r["reason"]), ("failed", "hermes"))
        self.assertIn("still owns this profile", r["line"])
        self.effect = lambda name: (None, "")
        self.assertEqual(self.op(bot="ops-bot", confirm="ops-bot")["reason"], "stopped")
        # exit 0 without Hermes' own last line, or the folder still there: not counted as deleted
        self.effect = lambda name: (0, "")
        self.assertEqual(self.op(bot="ops-bot", confirm="ops-bot")["outcome"], "failed")
        self.assertIn("ops-bot", [b["name"] for b in ob.discover_bots(self.home)])
        self.assertEqual(self.events, [])

    def test_no_hermes_runs_nothing(self):
        with mock.patch.object(ob, "hermes_path", lambda *a, **k: None):
            self.assertEqual(self.op(bot="ops-bot", confirm="ops-bot")["reason"], "no_hermes")
        self.assertEqual(self.runs, [])


class Info(unittest.TestCase):
    def test_bots_info_carries_the_role_line_and_every_session(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "hermes"
            write(home / "config.yaml", "model: x\n")
            d = home / "profiles" / "ops-bot"
            write(d / "config.yaml", "model: x\n")
            write(d / "profile.yaml", "description: Watches deploys\n")
            con = sqlite3.connect(d / "state.db")
            con.execute("CREATE TABLE sessions (id TEXT, source TEXT, started_at REAL, last_activity_at REAL)")
            con.executemany("INSERT INTO sessions VALUES (?, ?, ?, ?)",
                            [("a", "slack", 1.0, 2.0), ("b", "tui", 1.0, 2.0), ("c", "subagent", 1.0, 2.0)])
            con.commit()
            con.close()
            r = asyncio.run(ob.Bridge(token="t", hermes_home=home).op_bots_info({"bot": "ops-bot"}))
        self.assertEqual(r["description"], "Watches deploys")
        self.assertEqual(r["sessions"], 3)
        self.assertEqual(r["places"], {"slack": 1})


if __name__ == "__main__":
    unittest.main()
