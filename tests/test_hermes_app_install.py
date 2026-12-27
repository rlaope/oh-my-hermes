"""Which Hermes OMH reads when the person moved to the Hermes desktop app.

The app runs from its own payload and keeps `~/.local/bin/hermes` a link into
it, while an older checkout stays behind in `~/.hermes/hermes-agent`. Doctor
compared the running gateway with that checkout and called it stale, and the
loader probe asked the app's launcher for `--print-runtime-command`, which it
does not have.
"""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from omh.install.plugin_loader_observation import observe_real_loader_registration, resolve_hermes_code_root
from omh.install.release_smoke_core import CommandResult
from omh.plugin_bundle.omh.metadata import PROVIDED_HOOKS, PROVIDED_TOOLS
from omh.system.hermes_install import hermes_app_at, hermes_install_dir, installed_hermes_commit

OLD = "a" * 40
NEW = "b" * 40
PYTHON = "tools/python-3.14.9/bin/python3"


class HermesAppInstallTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory(prefix="omh-hermes-app-")
        self.addCleanup(tmp.cleanup)
        root = Path(os.path.realpath(tmp.name))
        self.user = root / "user"
        self.home = self.user / ".hermes"
        self.checkout = self.home / "hermes-agent"
        (self.checkout / "hermes_cli").mkdir(parents=True)
        (self.checkout / ".git").mkdir()
        (self.checkout / ".git" / "HEAD").write_text(OLD + "\n", encoding="utf-8")
        self.payload = root / "Hermes Agent.app" / "Contents" / "Resources" / "agent-payload"
        self.tree = self.payload / "hermes-agent"
        (self.tree / "hermes_cli").mkdir(parents=True)
        (self.tree / "install-stamp.json").write_text(json.dumps({"commit": NEW}), encoding="utf-8")
        self.launcher = self.payload / "bin" / "hermes"
        self.python = self.payload.joinpath(*PYTHON.split("/"))
        for file in (self.launcher, self.python):
            file.parent.mkdir(parents=True)
            file.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
        self.manifest({"repo": "hermes-agent", "runtime": {"storePython": PYTHON}})
        self.command = self.user / ".local" / "bin" / "hermes"
        self.command.parent.mkdir(parents=True)
        patcher = mock.patch.object(Path, "home", return_value=self.user)
        patcher.start()
        self.addCleanup(patcher.stop)

    def manifest(self, data: object) -> None:
        (self.payload / "manifest.json").write_text(json.dumps(data), encoding="utf-8")

    def link(self, target: Path) -> None:
        try:
            self.command.symlink_to(target)
        except OSError:
            self.skipTest("this account cannot create symlinks")

    def test_the_linked_app_wins_over_the_checkout_left_behind(self) -> None:
        self.assertEqual(hermes_install_dir(self.home), self.checkout)
        self.link(self.launcher)
        self.assertEqual(hermes_install_dir(self.home), self.tree)
        self.assertEqual(resolve_hermes_code_root(self.home / "profiles" / "work"), self.tree)
        self.assertEqual(installed_hermes_commit(self.tree), NEW)
        self.assertEqual(installed_hermes_commit(self.checkout), OLD)

    def test_another_home_and_a_command_of_the_checkout_keep_the_checkout(self) -> None:
        other = self.user / "elsewhere"
        self.link(self.launcher)
        self.assertEqual(hermes_install_dir(other), other / "hermes-agent")
        self.command.unlink()
        own = self.checkout / "venv" / "bin" / "hermes"
        own.parent.mkdir(parents=True)
        own.write_text("#!/bin/sh\n", encoding="utf-8")
        self.link(own)
        self.assertEqual(hermes_install_dir(self.home), self.checkout)

    def test_a_removed_app_leaves_the_checkout(self) -> None:
        self.link(self.payload.parent / "gone" / "agent-payload" / "bin" / "hermes")
        self.assertEqual(hermes_install_dir(self.home), self.checkout)

    def test_a_damaged_manifest_is_not_followed(self) -> None:
        for data in ([], {}, {"repo": 3}, {"repo": ""}, {"repo": ".."}, {"repo": "../agent-payload/hermes-agent"},
                     {"repo": str(self.tree)}, {"repo": "gone"}):
            with self.subTest(data=data):
                self.manifest(data)
                self.assertIsNone(hermes_app_at(self.launcher))
        for text in ("{", "[" * 100_000):
            (self.payload / "manifest.json").write_text(text, encoding="utf-8")
            self.assertIsNone(hermes_app_at(self.launcher))

    def test_the_python_must_be_a_file_inside_the_app(self) -> None:
        for named in (None, 3, "", "/usr/bin/python3", "../../python3", "tools/gone/python3"):
            with self.subTest(named=named):
                self.manifest({"repo": "hermes-agent", "runtime": {"storePython": named}})
                app = hermes_app_at(self.launcher)
                self.assertEqual((app.install_dir, app.python), (self.tree, None))

    def observe(self, which: str | None) -> tuple[dict, list[list[str]]]:
        plugin = self.user / "plugins" / "omh"
        plugin.mkdir(parents=True, exist_ok=True)
        commands: list[list[str]] = []
        payload = {"enabled": True, "error": None, "tools": sorted(PROVIDED_TOOLS), "hooks": sorted(PROVIDED_HOOKS)}

        def run(command, timeout, env):
            commands.append(command)
            return CommandResult(command, 0, "OMH_PLUGIN_LOADER_OBSERVATION=" + json.dumps(payload) + "\n", "")

        with mock.patch.dict(os.environ, {"HERMES_PYTHON": ""}), \
                mock.patch("omh.install.plugin_loader_observation.shutil.which", return_value=which):
            result = observe_real_loader_registration(plugin, hermes_code_root=self.checkout, runner=run)
        return result, commands

    def test_the_loader_probe_runs_on_the_apps_own_python_and_tree(self) -> None:
        self.link(self.launcher)
        for which in (str(self.command), None):  # `~/.local/bin` is not on every PATH
            with self.subTest(which=which):
                result, commands = self.observe(which)
                self.assertTrue(result["ok"], result)
                self.assertEqual(len(commands), 1)
                self.assertEqual(commands[0][:3], [str(self.python), "-I", "-c"])
                self.assertIn(repr(str(self.tree)), commands[0][3])
                self.assertNotIn(repr(str(self.checkout)), commands[0][3])

    def test_an_app_without_its_python_is_a_broken_runtime(self) -> None:
        self.python.unlink()
        result, commands = self.observe(str(self.launcher))
        self.assertEqual((result["reason"], commands), ("hermes_runtime_command_failed", []))


if __name__ == "__main__":
    unittest.main()
