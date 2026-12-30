from __future__ import annotations

from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from omh.install import desktop_app as desktop
from omh.commands.fast_dispatch import registrar_for
from omh.commands.main import build_parser


class DesktopInstallLockTests(unittest.TestCase):
    def test_other_hosts_get_the_download_page_without_a_false_mac_installation_status(self):
        for system in ("Linux", "Windows"):
            with self.subTest(system=system), patch.object(desktop.platform, "system", return_value=system):
                result = desktop.status()
                self.assertFalse(result["supported"])
                self.assertIsNone(result["installed"])
                self.assertNotIn("path", result)
                self.assertEqual(result["downloads"], "https://omher.app/#desktop")
                with self.assertRaisesRegex(desktop.DesktopInstallError, "omher.app/#desktop"):
                    desktop.release_url()

    def test_install_lock_is_mac_only_exclusive_and_rejects_linked_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(desktop.platform, "system", return_value="Windows"), patch.object(desktop, "_lock") as lock:
                with self.assertRaisesRegex(desktop.DesktopInstallError, "Macs"):
                    desktop.install(root / "Oh-My-Hermes.app", home=root)
            lock.assert_not_called()
            self.assertFalse((root / "Applications").exists())
            if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
                return
            with desktop._lock(root):
                with self.assertRaisesRegex(desktop.DesktopInstallError, "Another Desktop install"):
                    with desktop._lock(root):
                        self.fail("A second install entered the same directory")
            lock = root / ".omh-desktop-install.lock"
            lock.rename(root / "existing")
            lock.symlink_to(root / "existing")
            with self.assertRaises(OSError):
                with desktop._lock(root):
                    self.fail("A symbolic link was used as the install lock")


class DesktopInstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source" / desktop.APP_NAME
        self.home = self.root / "home"
        self.home.mkdir()
        self.make_app(self.source)
        self.addCleanup(patch.stopall)
        patch.object(desktop.platform, "system", return_value="Darwin").start()
        patch.object(desktop.platform, "machine", return_value="arm64").start()
        if os.name == "nt":
            patch.object(desktop, "_lock", side_effect=lambda _: nullcontext()).start()
        self.run = patch.object(desktop, "_run", side_effect=lambda argv: subprocess.CompletedProcess(argv, 0, "", "")).start()

    def make_app(self, app, version="0.1.10"):
        binary = app / "Contents/MacOS/omh-desktop"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"desktop fixture")
        binary.chmod(0o755)
        with (app / "Contents/Info.plist").open("wb") as stream:
            plistlib.dump({"CFBundleIdentifier": desktop.BUNDLE_ID, "CFBundleExecutable": "omh-desktop", "CFBundleShortVersionString": version}, stream)
        return app

    def archive(self):
        archive = self.root / "desktop.zip"
        with zipfile.ZipFile(archive, "w") as z:
            for file in self.source.rglob("*"):
                if file.is_dir():
                    continue
                # The fixture represents a macOS release even on a Windows runner.
                entry = zipfile.ZipInfo(file.relative_to(self.source.parent).as_posix())
                entry.create_system = 3  # Unix
                mode = 0o755 if file.name == "omh-desktop" else 0o644
                entry.external_attr = (stat.S_IFREG | mode) << 16
                z.writestr(entry, file.read_bytes())
        checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
        archive.with_name(archive.name + ".sha256").write_text(checksum + "  " + archive.name + "\n")
        return archive, checksum

    def test_local_install_and_status(self):
        with patch.object(desktop, "_download") as download:
            result = desktop.install(self.source, home=self.home)
        self.assertTrue(result["installed"])
        self.assertFalse(result["replaced"])
        self.assertEqual(desktop.status(home=self.home)["version"], "0.1.10")
        download.assert_not_called()
        self.assertEqual((Path(result["path"]) / "Contents/MacOS/omh-desktop").read_bytes(), b"desktop fixture")

    def test_status_missing_never_downloads_or_spawns(self):
        with patch.object(desktop, "_download") as download:
            self.assertFalse(desktop.status(home=self.home)["installed"])
        download.assert_not_called()
        self.run.assert_not_called()

    def test_release_asset_is_architecture_specific(self):
        self.assertEqual(desktop.release_url(), desktop.RELEASE_ROOT + "Oh-My-Hermes-macos-arm64.zip")
        with patch.object(desktop.platform, "machine", return_value="x86_64"):
            self.assertTrue(desktop.release_url().endswith("-x86_64.zip"))
        with patch.object(desktop.platform, "system", return_value="Windows"):
            with self.assertRaises(desktop.DesktopInstallError):
                desktop.install(self.source, home=self.home)

    def test_default_download_uses_only_release_pair(self):
        archive, checksum = self.archive()
        calls = []
        def download(url, target, limit):
            calls.append(url)
            if url.endswith(".sha256"):
                target.write_text(checksum)
            else:
                shutil.copyfile(archive, target)
        with patch.object(desktop, "_download", side_effect=download):
            self.assertTrue(desktop.install(home=self.home)["installed"])
        self.assertEqual(calls, [desktop.release_url() + ".sha256", desktop.release_url()])

    def test_download_failure_keeps_existing_app(self):
        desktop.install(self.source, home=self.home)
        with patch.object(desktop, "_download", side_effect=desktop.DesktopInstallError("unavailable")):
            with self.assertRaisesRegex(desktop.DesktopInstallError, "unavailable"):
                desktop.install(home=self.home)
        self.assertEqual(desktop.status(home=self.home)["version"], "0.1.10")

    def test_archive_checksum_and_permissions(self):
        archive, _ = self.archive()
        digest, name = archive.with_suffix(".zip.sha256").read_text(encoding="ascii").split()
        self.assertEqual((digest, name), (hashlib.sha256(archive.read_bytes()).hexdigest(), archive.name))
        # NTFS cannot report Unix execute bits. Observe the requested modes while
        # still performing the real chmod and extracting the checksummed archive.
        with patch.object(Path, "chmod", autospec=True, side_effect=Path.chmod) as chmod:
            result = desktop.install(archive, home=self.home)
        modes = {call.args[0].name: call.args[1] for call in chmod.call_args_list}
        self.assertEqual(modes["omh-desktop"], 0o755)
        self.assertEqual(modes["Info.plist"], 0o644)
        contents = Path(result["path"]) / "Contents"
        binary = contents / "MacOS/omh-desktop"
        self.assertEqual(binary.read_bytes(), b"desktop fixture")
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(binary.stat().st_mode), 0o755)
            self.assertEqual(stat.S_IMODE((contents / "Info.plist").stat().st_mode), 0o644)

    def test_appledouble_metadata_is_not_installed_as_a_resource(self):
        archive, _ = self.archive()
        with zipfile.ZipFile(archive, "a") as z:
            z.writestr(desktop.APP_NAME + "/Contents/._Info.plist", b"\x00\x05\x16\x07metadata")
        checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
        result = desktop.install(archive, checksum, home=self.home)
        self.assertFalse((Path(result["path"]) / "Contents/._Info.plist").exists())

    def test_checksum_mismatch_and_missing_checksum_refused(self):
        archive, _ = self.archive()
        with self.assertRaisesRegex(desktop.DesktopInstallError, "does not match"):
            desktop.install(archive, "0" * 64, home=self.home)
        archive.with_name(archive.name + ".sha256").unlink()
        with self.assertRaisesRegex(desktop.DesktopInstallError, "Provide"):
            desktop.install(archive, home=self.home)
        self.assertFalse(desktop.status(home=self.home)["installed"])

    def test_unsafe_archive_cannot_escape(self):
        for name in ("../outside", "/outside", desktop.APP_NAME + "/../../outside"):
            archive = self.root / "escape.zip"
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr(name, "bad")
            checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
            with self.assertRaisesRegex(desktop.DesktopInstallError, "invalid path"):
                desktop.install(archive, checksum, home=self.home)
        self.assertFalse((self.root / "outside").exists())

    def test_internal_relative_bundle_symlink_is_preserved(self):
        (self.source / "Contents/MacOS/link").symlink_to("omh-desktop")
        result = desktop.install(self.source, home=self.home)
        link = Path(result["path"]) / "Contents/MacOS/link"
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve().read_bytes(), b"desktop fixture")

    def test_external_links_refused(self):
        (self.source / "Contents/outside").symlink_to(self.root)
        with self.assertRaisesRegex(desktop.DesktopInstallError, "links outside"):
            desktop.install(self.source, home=self.home)
        self.assertFalse(desktop.status(home=self.home)["installed"])

    def test_invalid_bundle_and_signature_do_not_replace(self):
        desktop.install(self.source, home=self.home)
        self.run.side_effect = lambda argv: subprocess.CompletedProcess(argv, int("codesign" in argv[0]), "", "")
        with self.assertRaisesRegex(desktop.DesktopInstallError, "signature"):
            desktop.install(self.source, home=self.home)
        self.assertTrue(desktop.status(home=self.home)["installed"])
        with (self.source / "Contents/Info.plist").open("wb") as stream:
            plistlib.dump({"CFBundleIdentifier": "another.app"}, stream)
        with self.assertRaisesRegex(desktop.DesktopInstallError, "not Oh-My-Hermes"):
            desktop.install(self.source, home=self.home)

    def test_activation_failure_rolls_back_old_version(self):
        desktop.install(self.source, home=self.home)
        next_app = self.make_app(self.root / "new" / desktop.APP_NAME, "0.1.11")
        original = desktop._validate
        destination = self.home / "Applications" / desktop.APP_NAME
        def validate(app):
            result = original(app)
            if app == destination:
                raise desktop.DesktopInstallError("post-activation failure")
            return result
        with patch.object(desktop, "_validate", side_effect=validate):
            with self.assertRaisesRegex(desktop.DesktopInstallError, "post-activation"):
                desktop.install(next_app, home=self.home)
        self.assertEqual(desktop.status(home=self.home)["version"], "0.1.10")

    def test_failed_rollback_keeps_previous_app_for_recovery(self):
        desktop.install(self.source, home=self.home)
        next_app = self.make_app(self.root / "new" / desktop.APP_NAME, "0.1.11")
        original_validate = desktop._validate
        original_rename = Path.rename
        destination = self.home / "Applications" / desktop.APP_NAME
        def validate(app):
            if app == destination:
                raise desktop.DesktopInstallError("post-activation failure")
            return original_validate(app)
        def rename(path, target):
            if path.name == "previous.app":
                raise PermissionError("rollback temporarily unavailable")
            return original_rename(path, target)
        with patch.object(desktop, "_validate", side_effect=validate), patch.object(Path, "rename", rename):
            with self.assertRaisesRegex(desktop.DesktopInstallError, "Recovery files were preserved"):
                desktop.install(next_app, home=self.home)
        retained = list((self.home / "Applications").glob(".omh-desktop-stage-*/previous.app"))
        self.assertEqual(len(retained), 1)
        self.assertEqual(desktop._metadata(retained[0])["version"], "0.1.10")
        self.assertEqual((retained[0] / "Contents/MacOS/omh-desktop").read_bytes(), b"desktop fixture")

    def test_cli_and_live_desktop_cannot_downgrade(self):
        desktop.install(self.source, home=self.home)
        older = self.make_app(self.root / "old" / desktop.APP_NAME, "0.1.9")
        for allow_running in (False, True):
            with self.subTest(allow_running=allow_running):
                with self.assertRaisesRegex(desktop.DesktopInstallError, "older"):
                    desktop.install(older, home=self.home, allow_running=allow_running)
                self.assertEqual(desktop.status(home=self.home)["version"], "0.1.10")
        self.assertLess(desktop._version_key("1.0.0-rc.9"), desktop._version_key("1.0.0-rc.10"))
        self.assertLess(desktop._version_key("1.0.0-rc.10"), desktop._version_key("1.0.0"))

    def test_running_app_requires_quit_but_internal_confirmed_update_can_stage(self):
        desktop.install(self.source, home=self.home)
        exe = self.home / "Applications" / desktop.APP_NAME / "Contents/MacOS/omh-desktop"
        self.run.side_effect = lambda argv: subprocess.CompletedProcess(argv, 0, str(exe) + "\n" if "ps" in argv[0] else "", "")
        with self.assertRaisesRegex(desktop.DesktopInstallError, "Quit"):
            desktop.install(self.source, home=self.home)
        result = desktop.install(self.source, allow_running=True, home=self.home)
        self.assertTrue(result["restart_required"])

    def test_symlink_destination_refused(self):
        destination = self.home / "Applications"
        destination.symlink_to(self.root / "other")
        with self.assertRaisesRegex(desktop.DesktopInstallError, "local directory"):
            desktop.install(self.source, home=self.home)
        self.assertFalse((self.root / "other").exists())

    def test_redirect_policy(self):
        for url in ("http://github.com/x", "https://evil.example/x", "https://user@github.com/x", "https://github.com:123/x"):
            self.assertFalse(desktop._trusted_url(url))
            with self.assertRaises(desktop.DesktopInstallError):
                desktop._ReleaseRedirect().redirect_request(None, None, 302, "", {}, url)
        self.assertTrue(desktop._trusted_url("https://release-assets.githubusercontent.com/a"))

    def test_cli_fast_and_full_registration(self):
        parsed = build_parser().parse_args(["desktop", "install", "--from", str(self.source), "--json"])
        self.assertEqual(parsed.source, self.source)
        self.assertIsNotNone(registrar_for(["desktop", "status"]))
        with patch("omh.commands.desktop.install", return_value={"installed": True}) as installed, patch("builtins.print") as emit:
            self.assertEqual(parsed.func(parsed), 0)
        installed.assert_called_once_with(self.source, None)
        self.assertTrue(json.loads(emit.call_args.args[0])["installed"])

    def test_unpack_enforces_streaming_size_limit_and_rejects_chained_symlink_escape(self):
        archive = self.root / "bomb.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr(desktop.APP_NAME + "/Contents/blob", b"a" * 4096)
        with patch.object(desktop, "MAX_EXPANDED", 1024):
            with self.assertRaisesRegex(desktop.DesktopInstallError, "too large"):
                desktop._unpack(archive, self.root / "out-bomb")

        if os.name == "posix":
            loop_app = self.root / "loop" / desktop.APP_NAME
            self.make_app(loop_app)
            (loop_app / "Contents/a").symlink_to("b")
            (loop_app / "Contents/b").symlink_to("a")
            with self.assertRaisesRegex(desktop.DesktopInstallError, "links outside"):
                desktop._validate(loop_app)

            chain_zip = self.root / "chain.zip"
            with zipfile.ZipFile(chain_zip, "w") as z:
                dir_link = zipfile.ZipInfo(desktop.APP_NAME + "/Contents/escape")
                dir_link.create_system = 3
                dir_link.external_attr = (stat.S_IFLNK | 0o777) << 16
                z.writestr(dir_link, "..")
                child_link = zipfile.ZipInfo(desktop.APP_NAME + "/Contents/escape/nested")
                child_link.create_system = 3
                child_link.external_attr = (stat.S_IFLNK | 0o777) << 16
                z.writestr(child_link, "Info.plist")
            with self.assertRaisesRegex(desktop.DesktopInstallError, "links outside"):
                desktop._unpack(chain_zip, self.root / "out-chain")
