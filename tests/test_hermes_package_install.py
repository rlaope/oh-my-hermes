"""Which Hermes the loader probe reads when Hermes is installed as a Python package.

A Nix or pip install has no `hermes-agent` checkout: `hermes_cli` is in the
interpreter's `site-packages`. Doctor looked only for a checkout, so it
reported `hermes_code_tree_absent` beside a Hermes that loads the plugin.
Nix also puts a shell script in front of the console script.
"""

import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from _platform_support import requires_posix
from omh.install.plugin_loader_observation import observe_real_loader_registration, resolve_hermes_code_root
from omh.install.release_smoke_core import CommandResult
from omh.system.hermes_install import packaged_hermes_at, packaged_hermes_for

WHICH = "omh.install.plugin_loader_observation.shutil.which"


@requires_posix
class HermesPackageInstallTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(os.path.realpath(self.enterContext(TemporaryDirectory(prefix="omh-hermes-package-"))))
        self.home = self.root / "user" / ".hermes"
        self.plugin = self.home / "plugins" / "omh"
        self.plugin.mkdir(parents=True)
        self.env = self.root / "store" / "hermes-agent-env"
        self.site = self.env / "lib" / "python3.14" / "site-packages"
        (self.site / "hermes_cli").mkdir(parents=True)
        self.python = self.env / "bin" / "python3.14"
        self.python.parent.mkdir()
        self.python.write_bytes(b"stub")
        self.console = self.script(self.env / "bin" / "hermes", f"#!{self.python}", "import sys")
        self.share = self.root / "store" / "hermes-agent" / "share" / "hermes-agent"
        self.share.mkdir(parents=True)
        self.wrapper = self.script(
            self.root / "store" / "hermes-agent" / "bin" / "hermes",
            "#! /bin/bash -e", f"export HERMES_INSTALL_ROOT='{self.share}'",
            f'exec "{self.console}"  "$@" ', "",
        )
        patcher = mock.patch.dict(os.environ, {"HERMES_PYTHON": ""})
        patcher.start()
        self.addCleanup(patcher.stop)

    def script(self, path: Path, *lines: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def observe(self, launcher: Path | None):
        commands = []

        def run(command, timeout_seconds, env):
            commands.append((list(command), env))
            return CommandResult(list(command), 0, "", "")

        with mock.patch(WHICH, return_value=None if launcher is None else str(launcher)):
            root = resolve_hermes_code_root(self.home)
            result = observe_real_loader_registration(self.plugin, hermes_code_root=root, runner=run)
        return root, result, commands

    def test_the_probe_runs_the_packages_own_python(self) -> None:
        for name, launcher, install_root in (
            ("console script", self.console, None), ("nix wrapper", self.wrapper, str(self.share)),
        ):
            with self.subTest(name):
                root, _, commands = self.observe(launcher)
                self.assertEqual(root, self.site)
                [(command, env)] = commands
                self.assertEqual(command[:2], [str(self.python), "-c"])
                self.assertEqual(env["PYTHONPATH"], str(self.site))
                self.assertEqual(env.get("HERMES_INSTALL_ROOT"), install_root)

    def test_the_working_directory_does_not_hide_hermes_modules(self) -> None:
        # `tools` is a Hermes package and a common directory name in a project.
        (self.site / "tools").mkdir()
        (self.site / "tools" / "__init__.py").write_text("", encoding="utf-8")
        (self.site / "tools" / "registry.py").write_text("", encoding="utf-8")
        (self.site / "hermes_cli" / "plugins.py").write_text(
            "import tools.registry\n"
            "class PluginManager:\n"
            "    _plugins = {}\n"
            "    def discover_and_load(self, force=False): pass\n",
            encoding="utf-8",
        )
        project = self.root / "project"
        (project / "tools").mkdir(parents=True)
        (project / "tools" / "__init__.py").write_text("", encoding="utf-8")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(project)
        result = observe_real_loader_registration(
            self.plugin, python_executable=Path(sys.executable), hermes_code_root=self.site
        )
        self.assertTrue(result["observed"], result)

    def test_an_override_names_the_packages_python(self) -> None:
        with mock.patch.dict(os.environ, {"HERMES_PYTHON": str(self.python)}):
            for launcher, install_root in ((None, None), (self.wrapper, str(self.share))):
                with self.subTest(launcher=launcher):
                    root, _, commands = self.observe(launcher)
                    self.assertEqual(root, self.site)
                    self.assertEqual(commands[0][0][0], str(self.python))
                    self.assertEqual(commands[0][1].get("HERMES_INSTALL_ROOT"), install_root)

    def test_a_checkout_in_the_home_still_decides(self) -> None:
        checkout = self.home / "hermes-agent"
        (checkout / "hermes_cli").mkdir(parents=True)
        root, _, commands = self.observe(self.wrapper)
        self.assertEqual(root, checkout)
        self.assertEqual(commands[0][0], [str(self.wrapper), "--print-runtime-command"])
        self.assertNotIn("HERMES_INSTALL_ROOT", commands[0][1])

    def test_without_a_package_the_tree_is_still_absent(self) -> None:
        (self.site / "hermes_cli").rmdir()
        for launcher in (self.wrapper, None):
            with self.subTest(launcher=launcher):
                root, result, commands = self.observe(launcher)
                self.assertEqual(root, self.home / "hermes-agent")
                self.assertEqual(result["reason"], "hermes_code_tree_absent")
                self.assertEqual(commands, [])

    def test_a_linked_interpreter_keeps_its_own_environment(self) -> None:
        base = self.root / "base" / "bin" / "python3.14"
        base.parent.mkdir(parents=True)
        base.write_bytes(b"stub")
        self.python.unlink()
        self.python.symlink_to(base)
        found = packaged_hermes_for(self.python)
        self.assertEqual((found.site_packages, found.python), (self.site, self.python))

    def test_the_exec_line_forms_a_wrapper_uses(self) -> None:
        for line in (f'exec -a "$0" "{self.console}" "$@"', f"exec {self.console}"):
            with self.subTest(line):
                launcher = self.script(self.root / "bin" / "hermes", "#!/bin/sh", line)
                self.assertEqual(packaged_hermes_at(launcher).site_packages, self.site)

    def test_a_launcher_that_names_no_package_is_not_followed(self) -> None:
        loop = self.root / "loop" / "hermes"
        cases = {
            "relative target": ("#!/bin/sh", 'exec hermes "$@"'),
            "variable target": ("#!/bin/sh", 'exec "$HERMES" "$@"'),
            "no exec": ("#!/bin/sh", f'"{self.console}" "$@"'),
            "unbalanced quote": ("#!/bin/sh", f'exec "{self.console}'),
            "missing target": ("#!/bin/sh", f'exec "{self.root}/gone" "$@"'),
            "env python": ("#!/usr/bin/env python3", "import sys"),
            "a loop": ("#!/bin/sh", f'exec "{loop}" "$@"'),
            "no shebang": ("plain text",),
        }
        for name, lines in cases.items():
            with self.subTest(name):
                self.assertIsNone(packaged_hermes_at(self.script(loop, *lines)))


if __name__ == "__main__":
    unittest.main()
