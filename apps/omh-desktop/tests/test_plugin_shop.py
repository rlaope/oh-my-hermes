"""A shop request can only read bounded public catalog metadata."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

import hermes_child
from plugin_shop import _catalog, _public, for_screen, plugin_shop
import shop_cache


class TestPluginShop(unittest.TestCase):
    def setUp(self):
        self.entry = {"name": "example", "repo": "https://github.com/org/example", "category": "tools",
                      "tier": "verified", "title": "Example", "description": "Some tools"}
        self.native = Mock()
        self.native.entry_from_mapping.side_effect = lambda item, label: SimpleNamespace(**item)
        self.native.match_removed.side_effect = lambda key, removed: key in removed
        self.native.cached_removed_entries.return_value = {"gone", "https://github.com/old/repo"}
        self.native.live_cache_signature.side_effect = [None, "fresh"]
        self.native.fetch_live_catalog.return_value = {
            "entries": [self.entry, dict(self.entry, name="gone"),
                        dict(self.entry, name="old", repo="https://github.com/old/repo")],
        }

    def test_native_validation_and_removals_apply_to_live_and_bundled_entries(self):
        def shown(data):
            return [{key: row[key] for key in self.entry} for row in data["plugins"]], data["source"]

        self.assertEqual(shown(_catalog(self.native)), ([self.entry], "live"))
        self.assertEqual(self.native.entry_from_mapping.call_count, 3)
        self.native.load_catalog.assert_not_called()
        self.native.load_catalog.return_value = [SimpleNamespace(**row) for row in
                                                 self.native.fetch_live_catalog.return_value["entries"]]
        self.assertEqual(shown(_catalog(self.native, offline=True)), ([self.entry], "bundled"))
        self.native.fetch_live_catalog.assert_called_once_with()

    def test_public_rows_drop_configuration_unsafe_links_and_invalid_names(self):
        unsafe = dict(self.entry, name="okay", repo="https://example.org/?secret",
                      private="do-not-share", description="x" * 2000)
        data = _public({"source": "cache", "plugins": [
            self.entry, self.entry, None, unsafe, dict(self.entry, name="../source"),
            dict(self.entry, name="--force"), dict(self.entry, name="untrusted", tier="admin"),
        ]})
        self.assertEqual(len(data["plugins"]), 2)
        self.assertEqual(data["plugins"][1]["repo"], "")
        self.assertEqual(len(data["plugins"][1]["description"]), 1001)
        self.assertTrue(data["plugins"][1]["description"].endswith("…"))
        self.assertNotIn("do-not-share", json.dumps(data))
        for invalid in (None, {}, {"source": "cache", "plugins": []}, {"source": "live", "plugins": "bad"}):
            self.assertEqual(_public(invalid), {"plugins": [], "source": "unavailable"})

    def test_details_keep_only_declared_lists_and_known_platforms(self):
        row = dict(self.entry, version="1.2", image="https://github.com/org/example/raw/a.png",
                   capabilities={"provides_tools": ["read", 4], "requires_env": ["EXAMPLE_KEY"], "grant": ["all"]},
                   known_issues=["Needs a\nrestart"], platforms=["macos", "plan9"])
        shown = _public({"source": "live", "plugins": [row]})["plugins"][0]
        self.assertEqual(shown["capabilities"], {"provides_tools": ["read"], "requires_env": ["EXAMPLE_KEY"]})
        self.assertEqual((shown["known_issues"], shown["platforms"]), (["Needs a restart"], ["macos"]))
        # The window learns that a picture exists, never where it is.
        screen = for_screen({"source": "live", "plugins": [shown]})
        self.assertIs(screen["plugins"][0]["image"], True)
        again = for_screen({"source": "cache", "plugins": [shown]}, screen["revision"])
        self.assertEqual((again["unchanged"], again["plugins"]), (True, []))

    def env(self, home, **extra):
        return {"HOME": home, "HERMES_HOME": home + "/profile", "HERMES_PYTHON_SRC_ROOT": home + "/source",
                "HERMES_PYTHON": "/tools/python", **extra}

    @patch("plugin_shop.subprocess.run")
    def test_shop_uses_only_the_selected_interpreter_and_fixed_script_without_inheriting_secrets(self, run):
        with tempfile.TemporaryDirectory() as home:
            env = self.env(home, API_KEY="do-not-share", PYTHONPATH="/project")
            expected = {"source": "bundled", "plugins": [self.entry]}
            run.side_effect = [subprocess.TimeoutExpired("catalog", timeout=60),
                               SimpleNamespace(stdout=json.dumps(expected).encode())]
            self.assertEqual(plugin_shop(env), expected)
            for call, mode in zip(run.call_args_list, ("live", "offline"), strict=True):
                command = call.args[0]
                self.assertEqual(command[:3], [env["HERMES_PYTHON"], "-I", "-B"])
                self.assertEqual(Path(command[3]).name, "plugin_shop.py")
                self.assertEqual(command[4:], [mode])
                self.assertEqual(call.kwargs["cwd"], Path(home, "source"))
                self.assertNotIn("API_KEY", call.kwargs["env"])
                self.assertNotIn("PYTHONPATH", call.kwargs["env"])
                self.assertNotIn("shell", call.kwargs)
            self.assertEqual(plugin_shop(dict(env, HERMES_PYTHON="relative"))["source"], "unavailable")
            self.assertEqual(run.call_count, 2)

    @patch("plugin_shop.subprocess.run")
    def test_an_interpreter_without_dependencies_hands_over_to_the_environment_beside_the_source(self, run):
        for platform, relative in (("darwin", "bin/python"), ("linux", "bin/python"), ("win32", "Scripts/python.exe")):
            for folder in (".venv", "venv"):
                with self.subTest(platform=platform, folder=folder), tempfile.TemporaryDirectory() as home, \
                        patch("hermes_child.sys.platform", platform):
                    python = Path(home, "source", folder, relative)
                    python.parent.mkdir(parents=True)
                    python.touch(mode=0o755)
                    live = {"source": "live", "plugins": [self.entry]}
                    run.reset_mock()
                    run.side_effect = [subprocess.CalledProcessError(hermes_child.NO_DEPENDENCIES, "catalog"),
                                       SimpleNamespace(stdout=json.dumps(live).encode())]
                    self.assertEqual(plugin_shop(self.env(home)), live)
                    self.assertEqual([call.args[0][0] for call in run.call_args_list], ["/tools/python", str(python)])

    @patch("plugin_shop.subprocess.run")
    def test_the_last_good_catalog_answers_first_and_replaces_an_older_bundled_one(self, run):
        with tempfile.TemporaryDirectory() as home:
            env = self.env(home)
            self.assertEqual(plugin_shop(env, cached=True)["source"], "unavailable")
            live = {"source": "live", "plugins": [self.entry]}
            bundled = {"source": "bundled", "plugins": [dict(self.entry, name="older")]}
            run.return_value = SimpleNamespace(stdout=json.dumps(live).encode())
            plugin_shop(env)
            run.reset_mock()
            self.assertEqual(plugin_shop(env, cached=True)["plugins"], [self.entry])
            run.assert_not_called()
            run.return_value = SimpleNamespace(stdout=json.dumps(bundled).encode())
            self.assertEqual(plugin_shop(env)["plugins"], [self.entry])
            # A damaged copy is ignored, and never stops the screen.
            (shop_cache.folder(env) / "plugins.json").write_text("{")
            self.assertEqual(plugin_shop(env)["plugins"][0]["name"], "older")


PACKAGE_MANAGER = """
from pathlib import Path
def committed_venv(root): return Path(root) / "installed"
def venv_python_version(venv): return None
def site_packages(venv): return venv / "packages"
"""


class TestHermesChild(unittest.TestCase):
    def test_a_helper_uses_the_same_shared_login_folder_and_gets_no_secret(self):
        env = {"HERMES_PYTHON_SRC_ROOT": "/src", "HERMES_SHARED_AUTH_DIR": "/shared", "EXAMPLE_API_KEY": "x"}
        self.assertEqual(hermes_child.options(env)["env"], {key: env[key] for key in list(env)[:2]})

    """Runs the real entry step in a real bare interpreter, against a small stand-in install."""

    def child(self, source, *, packaged):
        (source / "hermes_cli").mkdir(parents=True)
        (source / "hermes_cli/__init__.py").touch()
        (source / "hermes_cli/auth.py").write_text("import third_party_module")
        (source / "installed/packages").mkdir(parents=True)
        (source / "installed/packages/third_party_module.py").touch()
        if packaged:
            (source / "pm").mkdir()
            (source / "pm/__init__.py").touch()
            (source / "pm/environments.py").write_text(PACKAGE_MANAGER)
        script = ("import sys; sys.path.insert(0, sys.argv[1]); import hermes_child; hermes_child.enter(); "
                  "import third_party_module")
        bare = getattr(sys, "_base_executable", sys.executable)
        return subprocess.run([bare, "-I", "-B", "-c", script, str(hermes_child.ADAPTER)],
                              env={**hermes_child.options({"HERMES_PYTHON_SRC_ROOT": str(source), **{
                                  key: os.environ[key] for key in ("PATH", "SYSTEMROOT") if key in os.environ}})["env"]},
                              capture_output=True).returncode

    def test_a_bare_interpreter_finds_the_selected_dependencies_or_says_they_are_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(self.child(Path(folder, "packaged"), packaged=True), 0)
            self.assertEqual(self.child(Path(folder, "older"), packaged=False), hermes_child.NO_DEPENDENCIES)


if __name__ == "__main__":
    unittest.main()
