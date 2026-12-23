"""Exercise the Desktop theme through the public CLI in disposable Hermes homes."""

from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _cli_harness import run_cli

BUNDLE = Path(__file__).resolve().parents[1] / "src" / "install" / "desktop" / "omh-celestials" / "plugin.js"


class DesktopThemeLifecycleTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="omh-desktop-theme-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.hermes = self.root / "custom-hermes"
        self.store = self.root / "store"
        self.theme = self.hermes / "desktop-plugins" / "omh-celestials"
        self.plugin = self.theme / "plugin.js"
        self.marker = self.theme / ".omh-celestials.json"
        # Keep the default home separate from the explicitly targeted one.
        env = patch.dict(os.environ, {
            "HOME": str(self.root), "USERPROFILE": str(self.root),
            "OMH_HOME": str(self.root / ".omh"), "HERMES_HOME": str(self.root / ".hermes"),
            "OMH_AGENT_SKILLS_HOME": str(self.root / "agents"),
        })
        env.start()
        self.addCleanup(env.stop)

    def cli(self, command, *flags):
        options = {
            "setup": ["--core", "--yes", "--no-interactive", "--no-menubar"],
            "update": ["--core", "--yes", "--no-restart-gateway"],
            "uninstall": ["--keep-command"],
            "apply": ["--profile", "saffron"],
        }
        status, _, stderr = run_cli([
            "--hermes-home", str(self.hermes), "--omh-home", str(self.store),
            command, *options[command], *flags,
        ])
        self.assertEqual(status, 0, (command, flags, stderr))
        self.assertFalse((self.root / ".hermes" / "desktop-plugins").exists())

    def assert_installed(self):
        self.assertTrue(self.marker.is_file())
        self.assertEqual(self.plugin.read_bytes(), BUNDLE.read_bytes())

    def test_setup_and_registered_update_install_only_in_the_primary_home(self):
        profile = self.hermes / "profiles" / "saffron"
        profile.mkdir(parents=True)
        (profile / "SOUL.md").write_text("Saffron\n", encoding="utf-8")
        config = self.hermes / "config.yaml"
        config.write_text("display:\n  skin: orchid\n", encoding="utf-8")

        self.cli("setup")
        self.assert_installed()
        self.cli("apply")
        self.assertTrue((profile / "plugins" / "omh").is_dir(), "the profile must actually participate in sync")
        self.assertFalse((profile / "desktop-plugins").exists())

        # The registered installation now looks like a release before Celestials.
        self.theme.rename(self.root / "before-upgrade")
        self.cli("update", "--dry-run")
        self.assertFalse(self.theme.exists())
        self.cli("update")
        self.assert_installed()
        self.assertFalse((profile / "desktop-plugins").exists())
        self.assertIn("skin: orchid", config.read_text(encoding="utf-8"))

    def test_update_can_bootstrap_and_full_uninstall_preserves_other_desktop_plugins(self):
        other = self.hermes / "desktop-plugins" / "another" / "plugin.js"
        other.parent.mkdir(parents=True)
        other.write_bytes(b"// local theme\n")
        self.cli("update")
        self.assert_installed()
        self.cli("uninstall", "--all", "--dry-run")
        self.assert_installed()
        self.cli("uninstall", "--all")
        self.assertFalse(self.plugin.exists())
        self.assertFalse(self.marker.exists())
        self.assertEqual(other.read_bytes(), b"// local theme\n")

    def test_registration_only_preserves_theme_and_update_respects_unregistration(self):
        self.cli("setup")
        self.cli("uninstall", "--registration-only")
        self.assert_installed()
        self.theme.rename(self.root / "removed-by-owner")
        self.cli("update")
        self.assertFalse(self.theme.exists())

    def test_remove_files_retains_desktop_theme(self):
        self.cli("setup")
        self.cli("uninstall", "--remove-files")
        self.assert_installed()

    def test_dry_run_and_skip_apply_leave_desktop_alone(self):
        self.cli("setup", "--dry-run")
        self.assertFalse(self.theme.exists())
        self.cli("setup", "--skip-apply")
        self.assertFalse(self.theme.exists())

    def test_explicit_local_update_installs_only_content(self):
        source = self.root / "source" / "loop"
        source.mkdir(parents=True)
        (source / "SKILL.md").write_text("---\nname: loop\ndescription: Loop\n---\n# Loop\n", encoding="utf-8")
        self.cli("update", "--from-skills-dir", str(source.parent))
        self.assertTrue(any((self.store / "skills").rglob("SKILL.md")))
        self.assertFalse(self.theme.exists())
