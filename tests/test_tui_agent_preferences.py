"""Agent defaults belong to the person, never the checkout or an approval."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from omh.cli import main
from omh.commands import bare_launch
from omh.paths import OmhPaths
from omh.skin_pack import write_runtime_choice
from omh.tui import live_sessions
from omh.tui.agent_preferences import load_preferences, save_preferences
from omh.tui.agent_runtime import AgentRuntime
from omh.tui.launch import CLOSED_EXIT


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


class PreferenceHome(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.project = self.home / "checkout"
        self.paths = OmhPaths(self.project / ".omh", self.project / ".hermes")
        self.paths.omh_home.mkdir(parents=True)
        self.paths.hermes_home.mkdir()
        self.enterContext(patch.dict(os.environ, {
            "HOME": str(self.home), "USERPROFILE": str(self.home),
            "OMH_HOME": str(self.paths.omh_home), "HERMES_HOME": str(self.paths.hermes_home),
            "TERM": "xterm-256color", "TMUX_PANE": "%9", "OMH_TUI_UPDATE_CHECK": "0",
        }, clear=True))
        self.enterContext(patch("sys.stdin", _Tty()))
        self.enterContext(patch("sys.stdout", _Tty()))
        self.err = self.enterContext(patch("sys.stderr", io.StringIO()))
        self.store = self.home / ".omh" / "tui" / "agent-preferences"


class PreferenceTests(PreferenceHome):
    def test_passive_read_creates_nothing_and_only_the_default_is_shared(self) -> None:
        self.assertEqual(load_preferences(self.paths, "hermes"), {})
        self.assertFalse((self.home / ".omh").exists())
        hermes = {"model": "vendor/chat:4b", "thought_level": "max", "theme": "amber",
                  "timestamps": "on", "wallpaper": "off"}
        agy = {"model": "gemini-4-neon", "thought_level": "high", "hud": "compact", "theme": "mono"}
        save_preferences(self.paths, "hermes", hermes)
        save_preferences(self.paths, "antigravity", agy)
        save_preferences(self.paths, "antigravity", {"model": "gemini-4-carbon", "default_agent": "antigravity"},
                         account="work")
        self.assertEqual(load_preferences(self.paths, "hermes"), {**hermes, "default_agent": "antigravity"})
        self.assertEqual(load_preferences(self.paths, "antigravity"), {**agy, "default_agent": "antigravity"})
        self.assertEqual(load_preferences(self.paths, "antigravity", "work"),
                         {"model": "gemini-4-carbon", "default_agent": "antigravity"})
        self.assertEqual(load_preferences(self.paths, "antigravity", "other"), {"default_agent": "antigravity"})
        self.assertEqual(list(self.paths.omh_home.iterdir()), [])
        self.assertEqual(list(self.paths.hermes_home.iterdir()), [])
        self.assertFalse((self.home / ".omh-antigravity").exists())
        if os.name == "posix":
            record, = self.store.glob("*.json")
            self.assertEqual(record.stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.store.stat().st_mode & 0o777, 0o700)

    def test_updates_patch_only_the_named_fields_and_empty_strings_clear_them(self) -> None:
        save_preferences(self.paths, "hermes", {"model": "a", "theme": "sky", "default_agent": "hermes"})
        save_preferences(self.paths, "hermes", {"model": "", "wallpaper": "on"})
        self.assertEqual(load_preferences(self.paths, "hermes"),
                         {"theme": "sky", "wallpaper": "on", "default_agent": "hermes"})
        save_preferences(self.paths, "antigravity", {"default_agent": ""})
        self.assertEqual(load_preferences(self.paths, "hermes"), {"theme": "sky", "wallpaper": "on"})
        self.assertEqual(load_preferences(self.paths, "antigravity"), {})

    def test_changing_either_home_never_inherits_a_default(self) -> None:
        save_preferences(self.paths, "hermes", {"default_agent": "antigravity", "model": "base"})
        for other in (OmhPaths(self.home / "other", self.paths.hermes_home),
                      OmhPaths(self.paths.omh_home, self.paths.hermes_home / "profiles" / "work")):
            with self.subTest(other=other):
                self.assertEqual(load_preferences(other, "hermes"), {})
                save_preferences(other, "hermes", {"model": "other"})
                self.assertEqual(load_preferences(other, "hermes"), {"model": "other"})
        self.assertEqual(load_preferences(self.paths, "hermes"), {"default_agent": "antigravity", "model": "base"})

    def test_rejects_invalid_or_authority_bearing_updates_as_a_unit(self) -> None:
        save_preferences(self.paths, "hermes", {"timestamps": "on"})
        for key, value in (("sync", "on"), ("login", "main"), ("approval", "allow"), ("mode", "auto"),
                           ("account", "work"), ("mcp", ""), ("default_agent", "other"), ("thought_level", "auto"),
                           ("hud", "auto"), ("theme", "missing"), ("wallpaper", True), ("timestamps", "maybe"),
                           ("model", "--global"), ("model", "base --once"), ("model", " "), ("model", "m\x1b[1m"),
                           ("model", "x" * 1024), ("model", None)):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                save_preferences(self.paths, "hermes", {"theme": "amber", key: value})
        for agent, account in (("unknown", "main"), ("antigravity", "context"), ("antigravity", "../work")):
            with self.subTest(agent=agent, account=account), self.assertRaises(ValueError):
                save_preferences(self.paths, agent, {"theme": "amber"}, account)
        self.assertEqual(load_preferences(self.paths, "hermes"), {"timestamps": "on"})

    def test_untrusted_or_corrupt_records_cannot_select_an_agent_or_be_republished(self) -> None:
        save_preferences(self.paths, "hermes", {"default_agent": "antigravity", "theme": "amber"})
        record, = self.store.glob("*.json")
        original = json.loads(record.read_bytes())
        for raw in (b"[", b"\xff", b"[" * 4096, b" " * 100_000 + record.read_bytes(),
                    json.dumps({**original, "scope": "another"}).encode(),
                    json.dumps({**original, "sync": "on"}).encode(),
                    json.dumps({**original, "agents": {"hermes:main": {"mode": "auto"}}}).encode()):
            with self.subTest(size=len(raw)):
                record.write_bytes(raw)
                self.assertEqual(load_preferences(self.paths, "hermes"), {})
                with self.assertRaises((ValueError, OSError)):
                    save_preferences(self.paths, "hermes", {"theme": "mono"})
                self.assertEqual(record.read_bytes(), raw)

    @unittest.skipUnless(os.name == "posix", "POSIX permission and link checks")
    def test_neither_a_link_nor_a_writable_record_can_supply_the_opt_in(self) -> None:
        save_preferences(self.paths, "hermes", {"default_agent": "antigravity"})
        record, = self.store.glob("*.json")
        original = record.read_bytes()
        record.chmod(0o666)
        self.assertEqual(load_preferences(self.paths, "hermes"), {})
        record.chmod(0o600)
        target = self.project / "link-target"
        record.rename(target)
        record.symlink_to(target)
        self.assertEqual(load_preferences(self.paths, "hermes"), {})
        with self.assertRaises((ValueError, OSError)):
            save_preferences(self.paths, "hermes", {"theme": "mono"})
        self.assertEqual(target.read_bytes(), original)
        record.unlink()
        target.rename(record)
        self.store.rename(target)
        self.store.symlink_to(target, target_is_directory=True)
        self.assertEqual(load_preferences(self.paths, "hermes"), {})
        with self.assertRaises((ValueError, OSError)):
            save_preferences(self.paths, "hermes", {"theme": "mono"})
        self.assertEqual((target / record.name).read_bytes(), original)


@unittest.skipUnless(os.name == "posix", "The TUI's own runtime requires POSIX.")
class OwnRuntimeLaunchTests(PreferenceHome):
    def test_explicit_fresh_antigravity_and_bare_launch_share_the_selected_home(self) -> None:
        shared = OmhPaths(self.paths.omh_home, self.paths.hermes_home, omh_home_named=False)
        own = OmhPaths(shared.omh_home, shared.hermes_home / "profiles" / "omh-tui", omh_home_named=False)
        with (patch.object(bare_launch, "_launch_hermes_tui", return_value=7) as hermes,
              patch("omh.tui.own_runtime.build_tui_home") as build,
              patch("omh.tui.antigravity.run", return_value=17) as agy):
            self.assertEqual(main(["--antigravity"]), 17)
            opened, resume = agy.call_args.args
            self.assertIsNone(resume)
            runtime = AgentRuntime("antigravity", opened, self.project)
            self.assertIn("Bare omh will open antigravity.", runtime.defaults("agent antigravity", {}, self.fail)[0])
            self.assertEqual(main([]), 17)
            self.assertEqual(opened, own)
            self.assertEqual(agy.call_args.args, (own, None))
            self.assertEqual(load_preferences(self.paths, "hermes"), {})
            self.assertEqual(main(["--antigravity", "--resume", "hermes:chat"]), 17)
            self.assertEqual(agy.call_args.args[0], shared)
            self.assertEqual(agy.call_args.kwargs["other"], own.hermes_home)
            hermes.assert_not_called()
            build.assert_not_called()
            runtime.defaults("agent hermes", {}, self.fail)
            self.assertEqual(main([]), 7)

    def test_bare_launch_round_trips_the_homes_handed_to_the_tui(self) -> None:
        with (patch("shutil.which", return_value="/fake/hermes"),
              patch.object(bare_launch, "_omh_tui_blocker", return_value=""),
              patch("subprocess.Popen") as child, patch("omh.tui.antigravity.run", return_value=17) as agy):
            child.return_value.wait.return_value = CLOSED_EXIT
            self.assertEqual(main([]), 0)
            env = child.call_args.kwargs["env"]
            opened = OmhPaths(Path(env["OMH_HOME"]), Path(env["HERMES_HOME"]))
            self.assertEqual(opened, OmhPaths(self.paths.omh_home, self.paths.hermes_home / "profiles" / "omh-tui"))
            for owner in ("hermes", "antigravity"):
                with self.subTest(owner=owner):
                    runtime = AgentRuntime(owner, opened, self.project)
                    self.assertIn("Bare omh will open antigravity.", runtime.defaults("agent antigravity", {}, self.fail)[0])
                    self.assertEqual(load_preferences(self.paths, "hermes"), {})
                    with patch("omh.tui.own_runtime.build_tui_home") as build:
                        self.assertEqual(main([]), 17)
                        build.assert_not_called()
                    paths, resume = agy.call_args.args
                    self.assertEqual((paths.omh_home, paths.hermes_home), (opened.omh_home, opened.hermes_home))
                    self.assertIsNone(resume)
                    self.assertEqual(agy.call_args.kwargs["account"], "main")
                    runtime.defaults("agent hermes", {}, self.fail)
                    self.assertEqual(main([]), 0)
            self.assertEqual(agy.call_count, 2)
            self.assertEqual(child.call_count, 3)

    def test_runtime_choices_and_explicit_profiles_do_not_borrow_an_opt_in(self) -> None:
        own = OmhPaths(self.paths.omh_home, self.paths.hermes_home / "profiles" / "omh-tui")
        own.hermes_home.mkdir(parents=True)
        save_preferences(self.paths, "antigravity", {"default_agent": "antigravity"})
        with (patch.object(bare_launch, "_launch_hermes_tui", return_value=7) as hermes,
              patch("omh.tui.antigravity.run", return_value=17) as agy):
            self.assertEqual(main([]), 7)  # A shared opt-in is not an own-runtime opt-in.
            save_preferences(self.paths, "hermes", {"default_agent": "hermes"})
            save_preferences(own, "antigravity", {"default_agent": "antigravity"})
            for argv in (["-p", "work"], ["--hermes-home", str(own.hermes_home)], ["--new"], ["--resume"]):
                with self.subTest(argv=argv):
                    self.assertEqual(main(argv), 7)
            for stream in ("sys.stdin", "sys.stdout"):
                with self.subTest(stream=stream), patch(stream, io.StringIO()):
                    self.assertEqual(main([]), 7)
            write_runtime_choice(self.paths.omh_home, "shared")
            self.assertEqual(main([]), 7)
            agy.assert_not_called()
            hermes.reset_mock()
            self.assertEqual(main(["--antigravity", "-p", "work"]), 17)
            self.assertEqual(agy.call_args.args[0].hermes_home, self.paths.hermes_home / "profiles" / "work")
            write_runtime_choice(self.paths.omh_home, "own")
            self.assertEqual(main([]), 17)
            self.assertEqual(agy.call_args.args[0].hermes_home, own.hermes_home)
            hermes.assert_not_called()


class DefaultLaunchTests(PreferenceHome):
    def setUp(self) -> None:
        super().setUp()
        # These choices belong to the shared root or its sticky profile.
        write_runtime_choice(self.paths.omh_home, "shared")

    def test_only_the_private_user_record_opts_a_pair_of_homes_in(self) -> None:
        # An identical document in the checkout is not launch authority.
        identity = [os.path.normcase(str(p)) for p in (self.paths.omh_home, self.paths.hermes_home)]
        scope = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        document = json.dumps({"schema_version": "omh_tui_agent_preferences/v1", "scope": scope,
                               "default_agent": "antigravity", "agents": {}})
        local = self.paths.omh_home / "tui" / "agent-preferences" / f"{scope}.json"
        local.parent.mkdir(mode=0o700, parents=True)
        local.write_text(document, encoding="utf-8")
        local.chmod(0o600)
        with (patch.object(bare_launch, "_launch_hermes_tui", return_value=7) as hermes,
              patch("omh.tui.antigravity.run", return_value=17) as agy):
            self.assertEqual(main([]), 7)
            agy.assert_not_called()
            self.store.mkdir(mode=0o700, parents=True)
            local.rename(self.store / local.name)
            self.assertEqual(main([]), 17)
            self.assertEqual(agy.call_args.kwargs["account"], "main")
            self.assertIsNone(agy.call_args.args[1])
            hermes.assert_called_once()

    def test_only_literal_bare_uses_the_default_and_explicit_routes_still_win(self) -> None:
        save_preferences(self.paths, "hermes", {"default_agent": "antigravity"})
        with (patch.object(bare_launch, "_launch_hermes_tui", return_value=7) as hermes,
              patch("omh.tui.antigravity.run", return_value=17) as agy):
            for argv in (["--resume"], ["-r", "saved"], ["--continue"], ["-c", "named"], ["--new"], ["-w"],
                         ["-p", "default"], ["--pretty"], ["--omh-home", str(self.paths.omh_home)],
                         ["--hermes-home", str(self.paths.hermes_home)], ["--scope", "user"]):
                with self.subTest(argv=argv):
                    self.assertEqual(main(argv), 7)
            agy.assert_not_called()
            hermes.reset_mock()
            self.assertEqual(main(["--agy-account", "work"]), 2)
            self.assertEqual(main(["--new", "--resume", "saved"]), 2)
            self.assertEqual(main([]), 17)
            self.assertEqual(agy.call_args.kwargs["account"], "main")
            hermes.assert_not_called()
            save_preferences(self.paths, "antigravity", {"default_agent": "hermes"})
            self.assertEqual(main([]), 7)
            self.assertEqual(main(["--antigravity", "--agy-account", "work", "-r", "agy:saved"]), 17)
            self.assertEqual(agy.call_args.args[1], "agy:saved")
            self.assertEqual(agy.call_args.kwargs["account"], "work")
            hermes.assert_called_once()

    def test_sticky_profile_does_not_borrow_the_root_preference(self) -> None:
        save_preferences(self.paths, "antigravity", {"default_agent": "antigravity"})
        (self.paths.hermes_home / "active_profile").write_text("work\n", encoding="utf-8")
        profile = self.paths.hermes_home / "profiles" / "work"
        with (patch.object(bare_launch, "_launch_hermes_tui", return_value=7),
              patch("omh.tui.antigravity.run", return_value=17) as agy):
            self.assertEqual(main([]), 7)
            agy.assert_not_called()
            save_preferences(OmhPaths(self.paths.omh_home, profile), "hermes", {"default_agent": "antigravity"})
            self.assertEqual(main([]), 17)
            self.assertEqual(agy.call_args.args[0].hermes_home, profile)

    def test_a_matching_drop_is_recovered_once_before_the_default(self) -> None:
        self.check_shared_drop(self.paths)

    @unittest.skipUnless(os.name == "posix", "The TUI's own runtime requires POSIX.")
    def test_a_shared_drop_is_recovered_before_an_own_runtime_default(self) -> None:
        write_runtime_choice(self.paths.omh_home, "own")
        self.check_shared_drop(OmhPaths(self.paths.omh_home, self.paths.hermes_home / "profiles" / "omh-tui"))

    def check_shared_drop(self, preferred: OmhPaths) -> None:
        save_preferences(preferred, "hermes", {"default_agent": "antigravity"})
        with sqlite3.connect(self.paths.hermes_home / "state.db") as db:
            db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, message_count INT)")
            db.execute("INSERT INTO sessions VALUES ('mine', 'Interrupted', 3)")
        db.close()
        live_sessions.record_live(self.paths.omh_home, "mine", str(self.paths.hermes_home), str(self.project), os.environ)
        live_sessions.record_end(self.paths.omh_home, "mine", live_sessions.DROPPED)
        with (patch("shutil.which", return_value="/fake/hermes"),
              patch.object(bare_launch, "_run_terminal", return_value=7) as terminal,
              patch("omh.tui.antigravity.run", return_value=17) as agy):
            with patch.dict(os.environ, {"OMH_AUTO_RESUME": "0"}):
                self.assertEqual(main([]), 17)
                self.assertEqual(live_sessions.entries(self.paths.omh_home)[0]["state"], live_sessions.DROPPED)
            self.assertEqual(main([]), 7)
            self.assertEqual(terminal.call_args.args[1].tui_resume, "mine")
            self.assertEqual(live_sessions.entries(self.paths.omh_home)[0]["state"], live_sessions.RESUMED)
            self.assertEqual(main([]), 17)
            self.assertEqual(agy.call_count, 2)
            terminal.assert_called_once()

    def test_restart_and_session_recovery_stay_with_hermes(self) -> None:
        save_preferences(self.paths, "hermes", {"default_agent": "antigravity"})
        with (patch.object(bare_launch, "_launch_hermes_tui", return_value=7),
              patch("omh.tui.antigravity.run", return_value=17) as agy):
            for env in ({"OMH_TUI_UPDATED": "plan"}, {"HERMES_TUI_RESUME": "existing"}, {"OMH_TUI_PICK_SESSION": "1"}):
                with self.subTest(env=env), patch.dict(os.environ, env):
                    self.assertEqual(main([]), 7)
            agy.assert_not_called()

    def test_cancel_and_missing_executable_never_open_another_agent(self) -> None:
        save_preferences(self.paths, "antigravity", {"default_agent": "antigravity"}, account="work")
        with (patch.object(bare_launch, "_launch_hermes_tui", return_value=7) as hermes,
              patch("omh.tui.antigravity.terminal_blocker", return_value=""),
              patch("omh.tui.antigravity.Terminal"), patch("omh.tui.antigravity.connected") as connected,
              patch("omh.tui.antigravity_view.choose_bridge", return_value=None) as offer):
            # A POSIX dummy path isn't a valid Windows executable, even with which stubbed.
            with patch("shutil.which", return_value=str(self.home / "agy.exe")):
                self.assertEqual(main([]), 0)
            offer.assert_called_once()
            link = offer.call_args.args[1]
            self.assertEqual(link.account, "main")
            self.assertFalse(link.sync)
            self.assertEqual(link.shell, ("omh", "--antigravity"))
            with patch("shutil.which", return_value=None):
                self.assertEqual(main([]), 2)
            self.assertIn("agy", self.err.getvalue())
            hermes.assert_not_called()
            connected.assert_not_called()
