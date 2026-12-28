"""A shop request can only read bounded public catalog metadata."""

import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

from plugin_shop import _catalog, _public, plugin_shop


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
        self.assertEqual(_catalog(self.native), {"plugins": [self.entry], "source": "live"})
        self.assertEqual(self.native.entry_from_mapping.call_count, 3)
        self.native.load_catalog.assert_not_called()
        self.native.load_catalog.return_value = [SimpleNamespace(**row) for row in
                                                 self.native.fetch_live_catalog.return_value["entries"]]
        self.assertEqual(_catalog(self.native, offline=True), {"plugins": [self.entry], "source": "bundled"})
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
        self.assertEqual(len(data["plugins"][1]["description"]), 500)
        self.assertNotIn("do-not-share", json.dumps(data))
        for invalid in (None, {}, {"source": "cache", "plugins": []}, {"source": "live", "plugins": "bad"}):
            self.assertEqual(_public(invalid), {"plugins": [], "source": "unavailable"})

    @patch("plugin_shop.subprocess.run")
    def test_shop_uses_only_the_selected_interpreter_and_fixed_script_without_inheriting_secrets(self, run):
        env = {"HOME": "/user", "HERMES_HOME": "/user/profile", "HERMES_PYTHON_SRC_ROOT": "/selected",
               "HERMES_PYTHON": "/tools/python", "API_KEY": "do-not-share", "PYTHONPATH": "/project"}
        expected = {"source": "bundled", "plugins": [self.entry]}
        run.side_effect = [subprocess.TimeoutExpired("catalog", timeout=60),
                           SimpleNamespace(stdout=json.dumps(expected).encode())]
        self.assertEqual(plugin_shop(env), expected)
        for call, mode in zip(run.call_args_list, ("live", "offline"), strict=True):
            command = call.args[0]
            self.assertEqual(command[:3], [env["HERMES_PYTHON"], "-I", "-B"])
            self.assertEqual(Path(command[3]).name, "plugin_shop.py")
            self.assertEqual(command[4:], [mode])
            self.assertEqual(call.kwargs["cwd"], Path("/selected"))
            self.assertNotIn("API_KEY", call.kwargs["env"])
            self.assertNotIn("PYTHONPATH", call.kwargs["env"])
            self.assertNotIn("shell", call.kwargs)
        self.assertEqual(plugin_shop(dict(env, HERMES_PYTHON="relative"))["source"], "unavailable")
        self.assertEqual(run.call_count, 2)
