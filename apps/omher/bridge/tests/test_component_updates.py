"""Rule 102. Only this machine's supported, opted-in installations can read a fixed release feed."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import omher_bridge as ob  # noqa: E402

VERSION = "1.9.9"
NPM = {"name": "oh-my-hermes", "version": "1.10.0"}
RELEASE = {"tag_name": "v1.10.0", "draft": False, "prerelease": False}
LIMIT = 512 * 1024


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


class ComponentUpdates(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "hermes"
        self.store = self.root / "omh"
        self.manifest = self.home / "plugins" / "omh" / ".omh-plugin-manifest.json"
        self.enterContext(mock.patch.dict(os.environ, {
            "OMH_HOME": str(self.store), "OMH_VENV_DIR": str(self.root / "managed" / "venv"),
        }))
        for key in ("OMH_TUI_UPDATE_CHECK", "HERMES_UPDATE_CHECK"):
            os.environ.pop(key, None)
        self.https = self.enterContext(mock.patch("http.client.HTTPSConnection"))
        self.http = self.https.return_value
        self.response = self.http.getresponse.return_value
        self.response.status = 200
        self.git = self.enterContext(mock.patch.object(ob, "_git", return_value=None))
        for target in ("shutil.which", "subprocess.Popen", "socket.create_connection", "omher_bridge.omh_path"):
            trap = self.enterContext(mock.patch(target, side_effect=AssertionError(target)))
            self.addCleanup(trap.assert_not_called)

    def omh(self, *, managed=False):
        if managed:
            root = self.root / "managed"
            active = root / "generations" / "active"
            site = active / "venv" / "lib" / "python3.12" / "site-packages"
            site.mkdir(parents=True)
            (active / "venv" / "pyvenv.cfg").touch()
            self.state = root / "self-update.json"
            write_json(self.state, {"schema_version": "self_update_state/v1", "update_channel": "stable",
                                    "active": {"path": str(active), "id": active.name, "kind": "generation"},
                                    "activation_in_progress": None})
        else:
            digest = "a" * 64
            site = self.root / "cache" / f"{VERSION}-{digest}" / "site"
            self.ready = site.parent / "ready.json"
            write_json(self.ready, {"schema_version": "omh_npm_cache/v2", "version": VERSION,
                                    "wheel_sha256": digest, "cache_tree_sha256": "b" * 64})
        self.dist = site / f"oh_my_hermes-{VERSION}.dist-info"
        self.dist.mkdir(parents=True)
        (self.dist / "METADATA").write_text(f"Name: oh-my-hermes\nVersion: {VERSION}\n", encoding="utf-8")
        (self.dist / "RECORD").write_text("omh/__init__.py,,\n", encoding="utf-8")
        (site / "omh").mkdir()
        (site / "omh" / "__init__.py").touch()
        if managed:
            write_json(self.dist / "direct_url.json", {
                "url": f"https://github.com/rlaope/oh-my-hermes/archive/refs/tags/v{VERSION}.zip"})
        write_json(self.manifest, {"schema_version": "plugin_distribution/v1", "package": "oh-my-hermes",
                                   "plugin_name": "omh", "version": VERSION,
                                   "package_site": {"path": str(site), "version": VERSION}})

    def hermes(self):
        self.checkout = self.root / "running-agent"
        cli = types.ModuleType("hermes_cli")
        cli.__file__ = str(self.checkout / "hermes_cli" / "__init__.py")
        cli.__version__ = VERSION
        channels = cli.update_channel = types.ModuleType("hermes_cli.update_channel")
        channels.read_channel_config = mock.Mock(return_value={})
        channels._tracks_official_origin = mock.Mock(return_value=True)
        channels.resolve_update_channel = mock.Mock(return_value="stable")
        steward = types.ModuleType("hermes_cli.steward")
        self.stamp = steward.read_install_stamp = mock.Mock(return_value={})
        self.enterContext(mock.patch.dict(sys.modules, {m.__name__: m for m in (cli, channels, steward)}))
        return cli

    def check(self, component, mode="manual"):
        return ob.component_update(self.home, component, mode)

    def test_only_an_explicit_check_uses_the_components_own_feed(self):
        self.omh()
        cli = self.hermes()
        feeds = (("omh", "npm", "registry.npmjs.org", "/oh-my-hermes/latest", NPM),
                 ("hermes", "source", "api.github.com", "/repos/NousResearch/hermes-agent/releases/latest", RELEASE))
        for component, source, host, path, body in feeds:
            with self.subTest(component=component):
                self.https.reset_mock()
                self.assertEqual(self.check(component, "inspect"), {
                    "installed": VERSION, "source": source, "available": None, "status": "unchecked"})
                self.https.assert_not_called()
                for mode in ("manual", "background"):
                    self.https.reset_mock()
                    self.response.read.return_value = json.dumps({**body, "body": "untrusted notes"}).encode()
                    self.assertEqual(self.check(component, mode), {
                        "installed": VERSION, "source": source, "available": "1.10.0", "status": "available"})
                    self.https.assert_called_once_with(host, timeout=5)
                    self.http.request.assert_called_once_with("GET", path, headers={
                        "User-Agent": "omher", "Accept": "application/json"})
                    self.response.read.assert_called_once_with(LIMIT + 1)
                    self.http.close.assert_called_once_with()
        self.stamp.assert_called_with(self.checkout)
        cli.update_channel.read_channel_config.assert_called_with(self.home)
        cli.update_channel._tracks_official_origin.assert_called_with(self.checkout)
        cli.update_channel.resolve_update_channel.assert_called_with({}, self.checkout)

    def test_numeric_comparison_never_proposes_a_downgrade(self):
        self.omh(managed=True)
        for version, status in ((VERSION, "current"), ("1.8.100", "current"), ("1.9.10", "available")):
            self.response.read.return_value = json.dumps({**NPM, "version": version}).encode()
            self.assertEqual(self.check("omh"), {
                "installed": VERSION, "source": "installer", "status": status, "available": version})

    def test_managed_release_must_match_the_channel_activated_site_and_official_archive(self):
        self.omh(managed=True)
        state = json.loads(self.state.read_text(encoding="utf-8"))
        for patch in ({"update_channel": "main"}, {"schema_version": "unrecognized"},
                      {"active": {"path": str(self.root / "old")}}, {"activation_in_progress": {"phase": "pre_switch"}}):
            with self.subTest(patch=patch):
                write_json(self.state, {**state, **patch})
                self.assertEqual(self.check("omh")["status"], "unsupported")
        write_json(self.state, state)
        write_json(self.dist / "direct_url.json", {"url": f"https://example.org/archive/refs/tags/v{VERSION}.zip"})
        self.assertEqual(self.check("omh")["status"], "unsupported")
        self.https.assert_not_called()

    def test_windows_command_install_without_a_default_plugin_is_not_missing(self):
        local = self.root / "Local AppData"
        self.home = local / "hermes"
        venv = local / "omh" / "venv"
        site = venv / "Lib" / "site-packages"
        dist = site / f"oh_my_hermes-{VERSION}.dist-info"
        dist.mkdir(parents=True)
        (venv / "pyvenv.cfg").touch()
        (site / "omh").mkdir()
        (site / "omh" / "__init__.py").touch()
        metadata = dist / "METADATA"
        metadata.write_bytes(f"Name: oh-my-hermes\r\nVersion: {VERSION}\r\n".encode())
        with mock.patch.object(ob, "os", wraps=os) as win, mock.patch.dict(os.environ, {
            "LOCALAPPDATA": str(local), "XDG_DATA_HOME": "", "OMH_VENV_DIR": "",
        }):
            win.name, win.environ = "nt", os.environ
            for mode in ("inspect", "manual", "background"):
                self.assertEqual(self.check("omh", mode), {
                    "installed": VERSION, "source": "standalone", "available": None, "status": "unsupported"})
            metadata.write_bytes(b"Name: another\r\nVersion: 1.9.9\r\n")
            self.assertIsNone(self.check("omh")["installed"])
        self.https.assert_not_called()

    def test_standalone_prefers_current_and_rejects_ambiguous_or_incomplete_metadata(self):
        def install(venv, version):
            site = venv / ("Lib" if os.name == "nt" else "lib/python3.12") / "site-packages"
            dist = site / f"oh_my_hermes-{version}.dist-info"
            dist.mkdir(parents=True)
            (venv / "pyvenv.cfg").touch()
            (site / "omh").mkdir(exist_ok=True)
            (site / "omh" / "__init__.py").touch()
            (dist / "METADATA").write_text(f"Name: oh-my-hermes\nVersion: {version}\n", encoding="utf-8")

        legacy = Path(os.environ["OMH_VENV_DIR"])
        install(legacy, "1.0.0")
        self.assertEqual(self.check("omh")["installed"], "1.0.0")
        current = legacy.parent / "current" / "venv"
        current.mkdir(parents=True)
        self.assertIsNone(self.check("omh")["installed"])
        install(current, VERSION)
        self.assertEqual(self.check("omh")["installed"], VERSION)
        write_json(self.manifest, {"schema_version": "unrecognized"})
        self.assertIsNone(self.check("omh")["installed"])
        self.manifest.unlink()
        install(current, "1.8.0")
        self.assertIsNone(self.check("omh")["installed"])
        self.https.assert_not_called()

    def test_a_manifest_or_cache_record_alone_does_not_prove_the_installation(self):
        self.assertEqual(self.check("omh")["status"], "missing")
        self.omh()
        original = json.loads(self.manifest.read_text(encoding="utf-8"))
        for patch in ({"package": "another"}, {"plugin_name": "another"}, {"version": "1.9.9-rc.1"},
                      {"package_site": {**original["package_site"], "version": "1.9.8"}},
                      {"package_site": {"version": VERSION, "path": "relative/site"}}):
            with self.subTest(patch=patch):
                write_json(self.manifest, {**original, **patch})
                self.assertEqual(self.check("omh")["status"], "unsupported")
        write_json(self.manifest, original)
        ready = json.loads(self.ready.read_text(encoding="utf-8"))
        write_json(self.ready, {**ready, "wheel_sha256": "0" * 64})
        self.assertEqual(self.check("omh")["status"], "unsupported")
        write_json(self.ready, ready)
        (self.dist / "METADATA").write_text("Name: oh-my-hermes\nVersion: 1.9.8\n", encoding="utf-8")
        self.assertEqual(self.check("omh")["status"], "unsupported")
        self.https.assert_not_called()

    def test_hermes_missing_bundled_forks_and_nonstable_channels_never_read_a_feed(self):
        with mock.patch.dict(sys.modules, {"hermes_cli": None}):
            self.assertEqual(self.check("hermes")["status"], "missing")
        cli = self.hermes()
        for stamp in ({"payload": "bundled"}, {"payload": "light"}, {"payload": "runtime"},
                      {"updateMechanism": "electron-updater"}, {"updateMechanism": "app-installer"},
                      {"updateMechanism": "microsoft-store"}):
            self.stamp.return_value = stamp
            result = self.check("hermes")
            self.assertEqual((result["status"], result["source"]), ("unsupported", "bundled"))
        self.stamp.return_value = {"updateMechanism": "external"}
        result = self.check("hermes")
        self.assertEqual((result["status"], result["source"]), ("unsupported", "unknown"))
        self.stamp.return_value = {}
        channels = cli.update_channel
        channels._tracks_official_origin.return_value = False
        self.assertEqual(self.check("hermes")["status"], "unsupported")
        channels._tracks_official_origin.return_value = True
        for channel in ("main", "canary", "custom"):
            channels.resolve_update_channel.return_value = channel
            self.assertEqual(self.check("hermes")["status"], "unsupported")
        channels.resolve_update_channel.side_effect = ValueError("bad channel")
        self.assertEqual(self.check("hermes")["status"], "unsupported")
        self.https.assert_not_called()

    def test_hermes_placeholder_needs_a_unique_stable_release_at_head(self):
        cli = self.hermes()
        cli.__version__ = "0.0.0"
        for refs in (None, "HEAD -> main, origin/main", "HEAD, tag: v2026.7.1", "HEAD, tag: v1.9.9, tag: v1.9.8"):
            with self.subTest(refs=refs):
                self.git.return_value = refs
                self.assertEqual(self.check("hermes")["status"], "unsupported")
        self.https.assert_not_called()
        self.git.return_value = f"HEAD -> main, tag: v{VERSION}, origin/main"
        self.assertEqual(self.check("hermes", "inspect"), {
            "installed": VERSION, "source": "source", "available": None, "status": "unchecked"})
        self.assertEqual(self.git.call_args.args[1], self.checkout)
        self.https.assert_not_called()

    def test_self_managed_hermes_bootstrap_stamp_must_still_describe_this_checkout(self):
        cli = self.hermes()
        cli.__version__ = "1.0.4"
        commit = "a" * 40
        self.stamp.return_value = {"commit": commit, "source": "git", "distribution": None,
                                   "updateMechanism": "self", "baseVersion": cli.__version__,
                                   "payload": "bootstrap", "tag": None}

        def read_git(args, cwd, **kwargs):
            self.assertEqual(cwd, self.checkout)
            if args[0] == "rev-parse":
                self.assertIn("HEAD", args)
                return head + "\n"
            self.assertEqual(args[0], "log")
            return refs

        self.git.side_effect = read_git
        head, refs = commit, "HEAD -> main"
        self.assertEqual(self.check("hermes", "inspect"), {
            "installed": "1.0.4", "source": "source", "available": None, "status": "unchecked"})
        head = "b" * 40
        self.assertEqual(self.check("hermes")["status"], "unsupported")
        refs = "HEAD, tag: v1.0.5"
        self.assertEqual(self.check("hermes", "inspect"), {
            "installed": "1.0.5", "source": "source", "available": None, "status": "unchecked"})
        cli.update_channel._tracks_official_origin.return_value = False
        self.assertEqual(self.check("hermes")["status"], "unsupported")
        self.https.assert_not_called()

    def test_explicit_opt_outs_and_unreadable_preferences_never_make_requests(self):
        self.omh()
        cli = self.hermes()
        for mode in ("inspect", "manual", "background"):
            for name, key in (("omh", "OMH_TUI_UPDATE_CHECK"), ("hermes", "HERMES_UPDATE_CHECK")):
                with mock.patch.dict(os.environ, {key: "0"}):
                    self.assertEqual(self.check(name, mode)["status"], "disabled")
        cli.update_channel.read_channel_config.return_value = {"update": {"check": False}}
        self.assertEqual(self.check("hermes", "background")["status"], "disabled")
        for path, value in ((self.store / "tui" / "theme.json", {"update_check": "off"}),
                            (self.store / "setup-profile.json", {"update_check": {"mode": "off"}})):
            write_json(path, value)
            self.assertEqual(self.check("omh")["status"], "disabled")
            path.write_bytes(b"{")
            self.assertEqual(self.check("omh", "background")["status"], "unsupported")
            path.unlink()
        self.https.assert_not_called()

    def test_redirects_oversize_and_malformed_releases_fail_without_leaking_the_response(self):
        self.omh()
        self.hermes()
        failures = (("omh", 302, NPM), ("omh", 500, NPM), ("omh", 200, b"bad json"),
                    ("omh", 200, b" " * LIMIT + json.dumps(NPM).encode()),
                    ("omh", 200, {**NPM, "name": "other"}), ("omh", 200, {**NPM, "version": 2}),
                    ("omh", 200, {**NPM, "version": "1.9.10-beta.1"}),
                    ("hermes", 200, {**RELEASE, "draft": True}), ("hermes", 200, {**RELEASE, "prerelease": True}),
                    ("hermes", 200, {**RELEASE, "tag_name": "1.9.10"}),
                    ("hermes", 200, {**RELEASE, "tag_name": "v2026.12.1"}), ("hermes", 200, {}))
        for index, (component, status, body) in enumerate(failures):
            with self.subTest(index=index):
                self.https.reset_mock()
                self.response.status = status
                self.response.read.return_value = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.assertEqual(self.check(component), {"installed": VERSION, "available": None, "status": "failed",
                                                        "source": "npm" if component == "omh" else "source"})
                self.https.assert_called_once()
                self.http.request.assert_called_once()
                self.http.close.assert_called_once()
                if status != 200:
                    self.response.read.assert_not_called()
        self.http.getresponse.side_effect = TimeoutError("sensitive")
        self.assertEqual(self.check("hermes")["status"], "failed")
        self.http.getresponse.side_effect = None
        self.response.read.return_value = json.dumps(NPM).encode().ljust(LIMIT)
        self.assertEqual(self.check("omh")["status"], "available")

    async def test_operation_accepts_only_local_components_and_modes(self):
        self.omh()
        bridge = ob.Bridge(token="test", hermes_home=self.home, omher_home=self.root / "omher")
        op = bridge.ops["updates.component"]
        request = {"id": "1", "op": "updates.component", "component": "omh", "mode": "inspect"}
        for patch in ({"component": "omher"}, {"component": []}, {"mode": "install"},
                      {"mode": None}, {"url": "https://example.org"}, {"bot": "other"}, {"session": "s"}):
            with self.assertRaises(ob.BridgeError) as error:
                await op({**request, **patch})
            self.assertEqual(error.exception.code, "bad_request")
        peer = bridge.peers["remote"] = types.SimpleNamespace(call=mock.AsyncMock())
        bridge._send = mock.AsyncMock()
        await bridge._handle_frame(None, json.dumps({**request, "mode": "manual", "bot": "remote:kami"}))
        self.assertEqual(bridge._send.await_args.args[1]["error"]["code"], "remote_bot")
        peer.call.assert_not_awaited()
        self.assertEqual((await op(request))["status"], "unchecked")
        self.https.assert_not_called()
        self.response.read.return_value = json.dumps(NPM).encode()
        for mode in ("manual", "background"):
            self.assertEqual((await op({**request, "mode": mode}))["status"], "available")
        self.assertEqual(self.https.call_count, 2)
        self.assertFalse(bridge.conns)
