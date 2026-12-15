"""Only the verified, unmodified Desktop bundle belongs to the OMH installer."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from omh.install import desktop_themes as themes


class DesktopThemeOwnershipTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "custom"
        self.folder = self.home / "desktop-plugins" / "omh-celestials"
        self.plugin = self.folder / "plugin.js"
        self.marker = self.folder / ".omh-celestials.json"

    def sync(self, *, dry_run=False, remove=False):
        return themes.sync_desktop_themes(self.home, dry_run=dry_run, remove=remove)["status"]

    def test_install_recheck_upgrade_and_uninstall(self):
        self.assertEqual(self.sync(dry_run=True), "would_install")
        self.assertFalse(self.home.exists())
        self.assertEqual(self.sync(), "installed")
        original = self.plugin.read_bytes()
        stamp = self.plugin.stat().st_mtime_ns, self.marker.stat().st_mtime_ns
        self.assertEqual(self.sync(), "unchanged")
        self.assertEqual(stamp, (self.plugin.stat().st_mtime_ns, self.marker.stat().st_mtime_ns))
        newer = original + b"\n// newer release\n"
        with patch.object(themes, "_bundle", return_value=newer):
            self.assertEqual(self.sync(dry_run=True), "would_update")
            self.assertEqual(self.plugin.read_bytes(), original)
            self.assertEqual(self.sync(), "updated")
            self.assertEqual(self.plugin.read_bytes(), newer)
            receipt = json.loads(self.marker.read_bytes())
            self.assertEqual(receipt["sha256"], hashlib.sha256(newer).hexdigest())
            self.assertEqual(self.sync(), "unchanged")
        self.assertEqual(self.sync(remove=True, dry_run=True), "would_remove")
        self.assertEqual(self.plugin.read_bytes(), newer)
        self.assertEqual(self.sync(remove=True), "removed")
        self.assertFalse(self.folder.exists())
        self.assertEqual(self.sync(remove=True), "absent")

    def test_even_an_identical_standalone_copy_is_never_adopted(self):
        self.folder.mkdir(parents=True)
        self.plugin.write_bytes(themes._bundle())
        for standalone in (False, True):
            if standalone:
                (self.folder / "README.md").write_bytes(b"standalone")
            self.assertEqual(self.sync(), "kept")
            self.assertEqual(self.sync(remove=True), "kept")
            self.assertFalse(self.marker.exists())
            self.assertEqual(self.plugin.read_bytes(), themes._bundle())

    def test_local_modification_corrupt_marker_and_foreign_package_are_preserved(self):
        self.assertEqual(self.sync(), "installed")
        for path in (self.plugin, self.marker, self.folder / ".hermes-package.json", self.folder / "notes"):
            with self.subTest(path=path):
                initial = path.read_bytes() if path.exists() else None
                path.write_bytes(b"local edits")
                with patch.object(themes, "_bundle", return_value=b"next"):
                    self.assertEqual(self.sync(), "kept")
                    self.assertEqual(self.sync(remove=True), "kept")
                self.assertEqual(path.read_bytes(), b"local edits")
                if initial is None:
                    path.unlink()
                else:
                    path.write_bytes(initial)

    def test_links_are_never_followed_even_when_the_contents_match(self):
        self.assertEqual(self.sync(), "installed")
        for item in (self.home, self.folder.parent, self.folder, self.plugin, self.marker):
            with self.subTest(item=item):
                real = item.rename(self.root / "outside")
                try:
                    item.symlink_to(real, target_is_directory=real.is_dir())
                except OSError as exc:
                    real.rename(item)
                    self.skipTest(f"symlinks unavailable: {exc}")
                with patch.object(themes, "_bundle", return_value=b"next"):
                    self.assertEqual(self.sync(), "kept")
                    self.assertEqual(self.sync(remove=True), "kept")
                self.assertTrue(item.is_symlink())
                item.unlink()
                real.rename(item)
                self.assertEqual(self.sync(), "unchanged")

    def test_profile_never_installs_into_itself_or_its_parent(self):
        profile = self.home / "profiles" / "named"
        result = themes.sync_desktop_themes(profile, dry_run=False)
        self.assertEqual(result["status"], "not_requested")
        self.assertFalse(self.home.exists())

    def test_read_only_desktop_home_is_reported_without_breaking_setup(self):
        with patch.object(Path, "mkdir", side_effect=PermissionError("read only")):
            self.assertEqual(self.sync(), "failed")
        self.assertFalse(self.folder.exists())

    def interrupt_upgrade(self, stop_at):
        original = self.plugin.read_bytes()
        updated = original + b"\n// release\n"
        replace = themes.atomic_replace_text
        calls = 0

        def interrupt(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == stop_at:
                raise PermissionError("interrupted")
            return replace(*args, **kwargs)

        with patch.object(themes, "_bundle", return_value=updated), patch.object(
            themes, "atomic_replace_text", side_effect=interrupt
        ):
            self.assertEqual(self.sync(), "failed")
        self.assertEqual(self.plugin.read_bytes(), original if stop_at == 2 else updated)
        return updated

    def test_interrupted_upgrade_can_resume_on_either_side_of_plugin_swap(self):
        for stop_at in (2, 3):
            with self.subTest(stop_at=stop_at):
                self.assertEqual(self.sync(), "installed")
                target = self.interrupt_upgrade(stop_at)
                with patch.object(themes, "_bundle", return_value=target):
                    self.assertEqual(self.sync(), "updated")
                    self.assertEqual(self.sync(), "unchanged")
                self.assertEqual(self.plugin.read_bytes(), target)
                self.assertNotIn("pending_sha256", json.loads(self.marker.read_bytes()))
                self.assertEqual(self.sync(remove=True), "removed")

    def test_interruption_permits_removal_but_never_adopts_a_later_edit(self):
        self.assertEqual(self.sync(), "installed")
        self.interrupt_upgrade(3)
        self.assertEqual(self.sync(remove=True), "removed")
        self.assertEqual(self.sync(), "installed")
        self.interrupt_upgrade(2)
        self.plugin.write_bytes(b"local edits")
        self.assertEqual(self.sync(), "kept")
        self.assertEqual(self.sync(remove=True), "kept")
        self.assertEqual(self.plugin.read_bytes(), b"local edits")

    def test_personal_edit_during_upgrade_wins(self):
        self.assertEqual(self.sync(), "installed")
        replace = themes.atomic_replace_text

        def edit_before_commit(*args, **kwargs):
            self.plugin.write_bytes(b"local edits")
            return replace(*args, **kwargs)

        with patch.object(themes, "_bundle", return_value=b"next"), patch.object(
            themes, "atomic_replace_text", side_effect=edit_before_commit
        ):
            self.assertEqual(self.sync(), "kept")
        self.assertEqual(self.plugin.read_bytes(), b"local edits")
        self.assertEqual(self.sync(remove=True), "kept")
