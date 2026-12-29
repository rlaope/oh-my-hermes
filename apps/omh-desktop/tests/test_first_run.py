"""The desktop discovers the runtime created by the Hermes installer without running a launcher."""

from pathlib import Path
from unittest.mock import patch
import shlex
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

from environment import Environment, _packaged_python


class FirstRun(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name).resolve() / "Person's Mac"
        self.source = self.root / ".hermes" / "hermes-agent"
        (self.source / "tui_gateway").mkdir(parents=True)
        self.launcher = self.source / ".hermes" / "bin" / "hermes"
        self.launcher.parent.mkdir(parents=True)
        self.python = self.root / "tools" / "bin" / "python3"
        self.python.parent.mkdir(parents=True)
        self.python.symlink_to(sys.executable)
        self.env = {"HOME": str(self.root), "PATH": ""}

    def test_pm_only_install_is_discovered_without_running_shell(self):
        marker = self.root / "launched"
        self.launcher.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\n"
                                 f"exec {shlex.quote(str(self.python))} -I -c 'import sys\n'\n")
        profile = Environment(self.env)
        self.assertTrue(profile.describe()["hermes"])
        _env, spawn, _info = profile.connect("default")
        self.assertEqual(spawn.argv[0], str(self.python))
        self.assertEqual(spawn.env["HERMES_PYTHON_SRC_ROOT"], str(self.source))
        self.assertFalse(marker.exists())

    def test_explicit_python_wins_and_broken_pm_falls_back_to_the_venv(self):
        self.launcher.write_text(f"exec {shlex.quote(str(self.python))} -I -c '...'\n")
        venv = self.source / "venv" / "bin" / "python"
        venv.parent.mkdir(parents=True)
        venv.symlink_to(sys.executable)
        self.assertEqual(Environment(self.env).install[1], self.python)
        explicit = Environment({**self.env, "HERMES_PYTHON": sys.executable})
        self.assertEqual(explicit.install[1], Path(sys.executable))
        self.python.unlink()
        self.assertEqual(Environment(self.env).install[1], venv)

    def test_invalid_or_dynamic_executable_is_not_inferred(self):
        for command in ("python3", "/bin/sh", "'/unterminated/python3", "$HOME/tools/python3", ""):
            with self.subTest(command=command):
                self.launcher.write_text(f"exec {command} -I -c '...'\n")
                self.assertIsNone(_packaged_python(self.source))

    def test_discovery_uses_the_selected_hermes_stamp_without_importing_hermes(self):
        self.launcher.write_text(f"exec {shlex.quote(str(self.python))} -I -c '...'\n")
        profile = Environment(self.env)
        stamp = self.source / "install-stamp.json"
        cli = self.source / "hermes_cli"
        cli.mkdir()
        (cli / "__init__.py").write_text('raise RuntimeError()\n__version__ = "1.0.1"\n')
        (self.source / "pyproject.toml").write_text('version = "1.0.0"')
        with patch("environment.metadata.version", return_value="7.0.0"):
            stamp.write_text('\ufeff{"displayVersion":"1.0.8+4","baseVersion":"1.0.8","other":"stamp-must-not-leak"}')
            discovery = profile.describe()
            self.assertEqual(discovery["hermes_version"], "1.0.8+4")
            self.assertEqual(discovery["version"], "7.0.0")
            self.assertNotIn("stamp-must-not-leak", str(discovery))
            stamp.write_text('{"baseVersion":"1.0.5","displayVersion":false}')
            self.assertEqual(profile.describe()["hermes_version"], "1.0.5")
            for invalid in ("[]", "{", '{"displayVersion":"<invalid>"}'):
                stamp.write_text(invalid)
                self.assertEqual(profile.describe()["hermes_version"], "1.0.1")
            (cli / "__init__.py").write_text("raise RuntimeError()")
            self.assertEqual(profile.describe()["hermes_version"], "")
            (self.source / ".git").mkdir()
            (self.source / ".git/HEAD").write_text("a" * 40)
            self.assertEqual(profile.describe()["hermes_version"], "git.aaaaaaa")
            profile.install = None
            self.assertEqual(profile.describe()["hermes_version"], "")
