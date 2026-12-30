"""Release notices use installed channels and report only observed newer versions."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.request import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))
import update_check as check

_RELEASE = Path(__file__).resolve().parents[1] / "scripts/release.py"
spec = importlib.util.spec_from_file_location("desktop_release", _RELEASE)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class UpdateCheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.omh = self.root / "omh"
        self.hermes = self.root / "hermes"
        self.omh.mkdir()
        self.hermes.mkdir()
        self.versions = {"hermes": "1.0.8", "omh": "7.0.0", "desktop": "0.1.10"}
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def call(self, **kwargs):
        return check.check_updates(self.hermes, self.omh, self.versions, **kwargs)

    def test_only_plain_newer_versions(self):
        for ahead, here, newer in [("7.0.1", "7.0.0", True), ("7.0", "7.0.0", False),
                                    ("7.1", "7.0.9", True), ("7.0.0", "8.0.0", False),
                                    ("7.1-rc1", "7.0.0", False), ("7.1.0", "unknown", False),
                                    (None, "1.0", False), ("v8.0.0", "7.0.0", False)]:
            with self.subTest(ahead=ahead, here=here):
                self.assertEqual(check._newer(ahead, here), newer)

    @patch.object(check, "_latest")
    def test_cache_refresh_and_installed_version_change(self, latest):
        latest.side_effect = lambda tool, home: {"hermes": "1.1.2", "omh": "7.0.0", "desktop": "0.2.0"}[tool]
        self.assertEqual(self.call(), {"hermes": "1.1.2", "omh": "", "desktop": "0.2.0", "unavailable": []})
        self.call()
        self.assertEqual(latest.call_count, 3)
        self.call(refresh=True)
        self.assertEqual(latest.call_count, 6)
        self.versions["hermes"] = "1.1.2"
        self.assertEqual(self.call()["hermes"], "")
        self.assertEqual(latest.call_count, 9)

    @patch.object(check, "_latest", side_effect=TimeoutError("offline"))
    def test_failures_are_cached_and_do_not_offer_a_stale_update(self, latest):
        expected = {"hermes": "", "omh": "", "desktop": "", "unavailable": ["hermes", "omh", "desktop"]}
        self.assertEqual(self.call(), expected)
        self.assertEqual(self.call(), expected)
        self.assertEqual(latest.call_count, 3)
        self.call(refresh=True)
        self.assertEqual(latest.call_count, 6)

    @patch.object(check, "_latest")
    def test_explicit_opt_out_survives_refresh_without_cache_or_network(self, latest):
        for key in ("OMH_DESKTOP_UPDATE_CHECK", "OMH_TUI_UPDATE_CHECK"):
            with patch.dict(os.environ, {key: "0"}):
                self.assertTrue(self.call(refresh=True)["disabled"])
        (self.omh / "setup-profile.json").write_text('{"update_check":{"mode":"off"}}')
        self.call(refresh=True)
        (self.omh / "setup-profile.json").unlink()
        (self.omh / "tui").mkdir()
        (self.omh / "tui/theme.json").write_text('{"update_check":"off"}')
        self.call(refresh=True)
        latest.assert_not_called()
        self.assertFalse((self.omh / "desktop").exists())

    @patch.object(check, "_latest", return_value="1.1.2")
    def test_invalid_installed_versions_are_unavailable_without_query(self, latest):
        self.versions = {"hermes": "unknown", "omh": "7.0.0-dev", "desktop": None}
        self.assertEqual(self.call()["unavailable"], ["hermes", "omh", "desktop"])
        latest.assert_not_called()

    @patch.object(check, "_latest", return_value="8.0.0")
    def test_invalid_and_future_cache_are_rechecked(self, latest):
        self.call()
        cached = next((self.omh / "desktop").glob("*.json"))
        value = json.loads(cached.read_text())
        value["checked_at"] = time.time() + 3600
        cached.write_text(json.dumps(value))
        self.call()
        self.assertEqual(latest.call_count, 6)
        value["checked_at"] = time.time()
        value["latest"] = []
        cached.write_text(json.dumps(value))
        self.call()
        self.assertEqual(latest.call_count, 9)

    def test_public_metadata_has_size_limit_and_no_identity_headers(self):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b'x' * (check.LIMIT + 1)
        opener = Mock()
        opener.open.return_value = response
        with patch.object(check, "build_opener", return_value=opener):
            with self.assertRaises(ValueError):
                check._fetch(check.DESKTOP_URL)
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, check.DESKTOP_URL)
        self.assertEqual(set(dict(request.header_items())), {"Accept", "User-agent"})
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 3)
        response.read.assert_called_once_with(check.LIMIT + 1)

    def test_redirects_allow_only_https_original_or_release_hosts(self):
        redirects = check._Redirects()
        request = Request(check.DESKTOP_URL)
        okay = redirects.redirect_request(request, None, 302, "Found", {},
                                           "https://release-assets.githubusercontent.com/asset")
        self.assertEqual(okay.host, "release-assets.githubusercontent.com")
        for url in ("http://github.com/file", "https://example.com/file", "https://github.com:8443/file"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                redirects.redirect_request(request, None, 302, "Found", {}, url)

    @patch.object(check, "_hermes_channel", return_value="stable")
    @patch.object(check, "_fetch")
    def test_hermes_requires_published_stable_and_desktop_requires_schema(self, fetch, channel):
        fetch.return_value = {"tag_name": "v1.1.2", "draft": False, "prerelease": False}
        self.assertEqual(check._latest("hermes", self.hermes), "1.1.2")
        fetch.assert_called_with(check.HERMES_URL)
        fetch.return_value["prerelease"] = True
        with self.assertRaises(ValueError):
            check._latest("hermes", self.hermes)
        fetch.return_value = {"version": "0.2.0"}
        with self.assertRaises(ValueError):
            check._latest("desktop", self.hermes)
        fetch.return_value["schema_version"] = "omh_desktop_release/v1"
        self.assertEqual(check._latest("desktop", self.hermes), "0.2.0")

    @patch.object(check, "_hermes_install")
    @patch.object(check.subprocess, "run")
    def test_installed_channel_reader_is_bounded_and_drops_provider_secrets(self, run, install):
        install.return_value = (self.root / "source", self.root / "python")
        run.return_value = SimpleNamespace(stdout=b'{"channel":"stable","official":true}')
        with patch.dict(os.environ, {"API_KEY": "private", "PYTHONPATH": "project", "HOME": str(self.root)}):
            self.assertEqual(check._hermes_channel(self.hermes), "stable")
        args, options = run.call_args.args[0], run.call_args.kwargs
        self.assertEqual(args[:6], [str(self.root / "python"), "-I", "-B", "-X", "utf8", "-c"])
        self.assertEqual(options["timeout"], 5)
        self.assertEqual(options["stdin"], subprocess.DEVNULL)
        self.assertNotIn("API_KEY", options["env"])
        self.assertNotIn("PYTHONPATH", options["env"])
        run.return_value.stdout = b'{"channel":"canary","official":true}'
        with self.assertRaises(ValueError):
            check._hermes_channel(self.hermes)
        run.return_value.stdout = b'{"channel":"stable","official":false}'
        with self.assertRaises(ValueError):
            check._hermes_channel(self.hermes)

    def test_packaged_hermes_uses_its_committed_dependencies_without_activation(self):
        source = self.hermes / "hermes-agent"
        cli, pm = source / "hermes_cli", source / "pm"
        cli.mkdir(parents=True)
        pm.mkdir()
        for directory in (cli, pm):
            (directory / "__init__.py").touch()
        (cli / "source_releases.py").write_text(
            'OFFICIAL_REPOSITORY = "official"\ndef source_repository(**kwargs): return OFFICIAL_REPOSITORY\n')
        (cli / "update_channel.py").write_text(
            'def read_channel_config():\n    import desktop_channel_dependency as dep\n    return dep.channel\n'
            'def resolve_update_channel(config, source): return config\n')
        (pm / "environments.py").write_text(
            'import sys\ndef committed_venv(source): return source / "committed"\n'
            'def site_packages(env): return env / "packages"\n'
            'def venv_python_version(env): return sys.version_info[:2]\n'
            'def activate_dependencies(source): raise AssertionError("read-only check")\n')
        packages = source / "committed/packages"
        packages.mkdir(parents=True)
        (packages / "desktop_channel_dependency.py").write_text('channel = "stable"\n')
        with patch.object(check, "_hermes_install", return_value=(source, Path(sys.executable))):
            self.assertEqual(check._hermes_channel(self.hermes), "stable")

    def test_omh_uses_installer_channel_before_package_metadata(self):
        prefix = self.root / "installer/generations/test/venv"
        prefix.mkdir(parents=True)
        state = self.root / "installer/self-update.json"
        with patch.object(check.sys, "prefix", str(prefix)):
            state.write_text('{"update_channel":"preview"}')
            self.assertEqual(check._omh_url(), check.OMH_MAIN_URL)
            state.write_text('{"update_channel":"stable"}')
            self.assertEqual(check._omh_url(), check.OMH_STABLE_URL)
            state.write_text('{"update_channel":"unknown"}')
            with self.assertRaises(ValueError):
                check._omh_url()

    def test_omh_direct_url_tracks_only_the_official_feed(self):
        repo = "https://github.com/rlaope/oh-my-hermes"
        fake = Mock()
        cases = [(repo + "/archive/refs/tags/v7.0.0.zip", check.OMH_STABLE_URL),
                 (repo + "/releases/download/main-latest/oh_my_hermes-7.0.0-py3-none-any.whl", check.OMH_MAIN_URL),
                 (repo + "/archive/" + "a" * 40 + ".zip", check.OMH_MAIN_URL)]
        with patch.object(check.sys, "prefix", str(self.root / "empty/venv")), patch.object(check.metadata, "distribution", return_value=fake):
            for url, wanted in cases:
                fake.read_text.return_value = json.dumps({"url": url, "archive_info": {}})
                self.assertEqual(check._omh_url(), wanted)
            fake.read_text.return_value = json.dumps({"url": "https://example.org/releases/7.0.0.zip", "archive_info": {}})
            with self.assertRaises(ValueError):
                check._omh_url()

    def test_import_script_is_self_contained_for_rust_include_str(self):
        source = Path(check.__file__).read_text()
        child = subprocess.run([sys.executable, "-I", "-B", "-c", source + '\nprint(_newer("1.1.2", "1.0.8"))'],
                               capture_output=True, text=True, timeout=10, check=True)
        self.assertEqual(child.stdout.strip(), "True")


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for key, name in release.ASSETS.items():
            archive = self.root / name
            archive.write_bytes(b"unit test artifact " + key.encode())
            archive.with_name(name + ".sha256").write_text(f"{release.digest(archive)}  {archive.name}\n")
            (self.root / f"build-{key}.json").write_text(json.dumps({"version": "0.1.10", "commit_sha": "a" * 40}))

    def test_manifest_verifies_all_payloads_and_retains_mac_keys(self):
        data = release.manifest(self.root)
        self.assertEqual(data["schema_version"], "omh_desktop_release/v1")
        self.assertEqual({key: item["name"] for key, item in data["assets"].items()}, {
            "arm64": "Oh-My-Hermes-macos-arm64.zip",
            "x86_64": "Oh-My-Hermes-macos-x86_64.zip",
            "windows-x86_64": "Oh-My-Hermes-windows-x86_64.exe",
            "linux-x86_64": "Oh-My-Hermes-linux-x86_64.AppImage",
            "linux-x86_64-deb": "Oh-My-Hermes-linux-x86_64.deb",
        })
        self.assertEqual(json.loads((self.root / "desktop-latest.json").read_text()), data)
        for asset in data["assets"].values():
            self.assertEqual(asset["sha256"], release.digest(self.root / asset["name"]))
            self.assertEqual(asset["url"], release.BASE + asset["name"])

    def test_any_missing_package_or_checksum_blocks_publication(self):
        for name in release.ASSETS.values():
            for filename in (name, name + ".sha256"):
                with self.subTest(filename=filename):
                    file = self.root / filename
                    saved = file.read_bytes()
                    file.unlink()
                    with self.assertRaisesRegex(ValueError, "Missing release asset"):
                        release.manifest(self.root)
                    self.assertFalse((self.root / "desktop-latest.json").exists())
                    file.write_bytes(saved)

    def test_commit_and_version_must_match_the_workflow_even_if_all_builds_agree(self):
        with patch.object(release, "app_version", return_value="0.1.10"):
            release.manifest(self.root, "a" * 40)
            with self.assertRaisesRegex(ValueError, "workflow"):
                release.manifest(self.root, "b" * 40)
        with patch.object(release, "app_version", return_value="0.1.11"):
            with self.assertRaisesRegex(ValueError, "workflow"):
                release.manifest(self.root, "a" * 40)

    def test_wrong_native_architecture_and_missing_adapter_are_rejected(self):
        program = self.root / "omh-desktop.exe"
        header = b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\x00\x00"
        program.write_bytes(header + b"\x4c\x01")
        with self.assertRaisesRegex(ValueError, "x86_64 Windows"):
            release.check_windows(self.root)
        program.write_bytes(header + b"\x64\x86")
        with self.assertRaisesRegex(ValueError, "adapter"):
            release.check_windows(self.root)
        program = self.root / "usr/bin/omh-desktop"
        program.parent.mkdir(parents=True)
        program.write_bytes(b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00")
        with self.assertRaisesRegex(ValueError, "x86_64 Linux"):
            release.check_linux(self.root)

    def test_collector_refuses_ambiguous_installers_before_running_one(self):
        folder = self.root / "nsis"
        folder.mkdir()
        for label in ("one", "two"):
            (folder / f"{label}_{release.app_version()}_x64-setup.exe").touch()
        with patch.object(release.subprocess, "run") as run, self.assertRaisesRegex(ValueError, "Expected one"):
            release.collect(self.root, "windows", self.root / "artifacts", "a" * 40)
        run.assert_not_called()

    def test_collector_retains_the_exact_checked_windows_install_for_launch(self):
        folder = self.root / "nsis"
        folder.mkdir()
        source = folder / f"desktop_{release.app_version()}_x64-setup.exe"
        source.write_bytes(b"test installer")
        install = self.root / "smoke" / "app"
        artifacts = self.root / "artifacts"

        def install_package(args, *, check, timeout):
            self.assertEqual(args, [str(source.resolve()), "/S", "/D=" + str(install)])
            self.assertTrue(check)
            self.assertTrue(install.is_dir())
            header = b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\x00\x00\x64\x86"
            (install / "omh-desktop.exe").write_bytes(header)
            (install / "adapter").mkdir()
            for module in (release.APP / "adapter").glob("*.py"):
                (install / "adapter" / module.name).write_bytes(module.read_bytes())

        with patch.object(release.subprocess, "run", side_effect=install_package) as run:
            release.collect(self.root, "windows", artifacts, "a" * 40, install)
            run.assert_called_once()
        release.check_windows(install)
        self.assertEqual((artifacts / release.ASSETS["windows-x86_64"]).read_bytes(), source.read_bytes())
        with patch.object(release.subprocess, "run") as run:
            with self.assertRaises(FileExistsError):
                release.collect(self.root, "windows", self.root / "other", "a" * 40, install)
            for platform, path in (("linux", install), ("windows", Path("relative"))):
                with self.assertRaisesRegex(ValueError, "absolute directory"):
                    release.collect(self.root, platform, artifacts, "a" * 40, path)
            run.assert_not_called()

    def test_corrupt_checksum_or_mismatched_build_refuses_manifest(self):
        file = self.root / "Oh-My-Hermes-macos-arm64.zip"
        file.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "checksum"):
            release.manifest(self.root)
        file.with_suffix(".zip.sha256").write_text(f"{release.digest(file)}  {file.name}\n")
        (self.root / "build-arm64.json").write_text(json.dumps({"version": "0.1.11", "commit_sha": "a" * 40}))
        with self.assertRaisesRegex(ValueError, "same version"):
            release.manifest(self.root)

    def test_publish_guard_allows_exact_retry_and_new_version(self):
        current = release.manifest(self.root)
        release.guard(current, dict(current))
        release.guard(current, dict(current, version="0.1.11"))
        for version, commit in (("0.1.9", "a" * 40), ("0.1.10", "b" * 40)):
            with self.subTest(version=version), self.assertRaises(ValueError):
                release.guard(current, dict(current, version=version, commit_sha=commit))


if __name__ == "__main__":
    unittest.main()
