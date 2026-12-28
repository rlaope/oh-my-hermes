"""One local, versioned model override. No test touches the user's Hermes profile."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

import context_settings as settings


PROVIDER = "acme.ai"
MODEL = "vendor/gpt-5.6-sol"
PATH = r"model_overrides.acme\.ai.vendor/gpt-5\.6-sol.context_window"


class ContextSettingsTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.home = Path(root.name).resolve()
        self.file = self.home / "config.yaml"
        self.file.write_text("model: desktop\n")
        self.env = {"HERMES_HOME": str(self.home), "HERMES_PYTHON": sys.executable,
                    "HERMES_PYTHON_SRC_ROOT": str(self.home)}
        self.enterContext(patch.dict(os.environ, self.env))
        self.entry = {"supports_vision": True}
        self.models = {MODEL: self.entry, "_default": {"supports_tools": False}}
        self.config = {"model": {"default": MODEL, "provider": PROVIDER},
                       "model_overrides": {PROVIDER: self.models}}
        self.store = Mock()
        self.store.cas_version.return_value = ("config", 1)
        self.store.read.return_value = self.config
        self.store.patch_keys.side_effect = self.write
        self.managed = set()
        self.backend = Mock(return_value="file")
        self.alias = Mock(return_value=self.models)
        self.modules = {
            "agent": SimpleNamespace(),
            "agent.model_metadata": SimpleNamespace(MINIMUM_CONTEXT_LENGTH=64_000),
            "agent.models_dev": SimpleNamespace(_provider_override_section=self.alias),
            "hermes_cli.config_defaults": SimpleNamespace(DEFAULT_CONFIG={"model_overrides": {}}),
            "hermes_cli.config_backend_selection": SimpleNamespace(selected_backend_name=self.backend),
            "hermes_cli.config_store": SimpleNamespace(ConfigStore=SimpleNamespace(for_home=lambda home: self.store)),
            "hermes_cli.config": SimpleNamespace(
                is_managed=lambda: False, get_compatible_custom_providers=lambda config: [],
                get_custom_provider_context_length=lambda *args, **kwargs: None,
                split_model_config_default=lambda value: (value, ""),
            ),
            "hermes_cli.managed_scope": SimpleNamespace(is_key_managed=self.managed.__contains__),
        }
        self.enterContext(patch.dict(sys.modules, self.modules))

    def write(self, *, expected_version, set_keys=None, unset_keys=None):
        self.assertEqual(expected_version, self.store.cas_version.return_value)
        self.store.cas_version.return_value = ("config", expected_version[1] + 1)
        if set_keys:
            self.assertEqual(list(set_keys), [PATH])
            self.entry["context_window"] = set_keys[PATH]
        else:
            self.assertEqual(unset_keys, (PATH,))
            self.entry.pop("context_window")

    def get(self, change=None, maximum=500_000):
        return settings._profile_settings(PROVIDER, MODEL, maximum, change)

    def test_known_window_defaults_to_maximum_and_only_writes_the_literal_leaf_on_confirmation(self):
        before = self.get()
        self.assertEqual((before["minimum"], before["maximum"], before["override"]), (64000, 500000, 0))
        self.assertTrue(before["editable"])
        self.store.patch_keys.assert_not_called()
        for call in self.store.read.call_args_list:
            self.assertEqual(call.kwargs, {"readonly": True, "on_error": "raise", "backup": False})
        changed = self.get({"revision": before["revision"], "tokens": 96_123})
        self.assertEqual(changed["override"], 96_123)
        self.assertNotEqual(changed["revision"], before["revision"])
        restored = self.get({"revision": changed["revision"], "tokens": 0})
        self.assertEqual(restored["override"], 0)
        self.assertEqual(self.models, {MODEL: {"supports_vision": True}, "_default": {"supports_tools": False}})

    def test_no_stale_cross_route_or_out_of_range_write(self):
        before = self.get()
        for tokens in (1, 63_999, 500_001):
            with self.assertRaises(ValueError):
                self.get({"tokens": tokens, "revision": before["revision"]})
        change = {"tokens": 64_000, "revision": before["revision"]}
        with self.assertRaises(ValueError):
            self.get(change, maximum=100_000)
        with self.assertRaises(ValueError):
            settings._profile_settings(PROVIDER, "another", 500_000, change)
        self.store.cas_version.return_value = ("config", 2)
        with self.assertRaises(ValueError):
            self.get(change)
        self.store.patch_keys.assert_not_called()

    def test_non_file_managed_default_pin_and_alias_are_read_only(self):
        self.backend.return_value = "remote"
        self.assertFalse(self.get()["editable"])
        self.store.read.assert_not_called()
        self.backend.return_value = "file"
        for path in (PATH, PATH.replace("\\.", ".")):
            self.managed.add(path)
            self.assertFalse(self.get()["editable"])
            self.managed.clear()
        self.config["model"]["context_length"] = 90000
        self.assertFalse(self.get()["editable"])
        self.config["model"]["default"] = "elsewhere"
        self.assertTrue(self.get()["editable"])
        self.models["upper"] = self.entry  # two YAML aliases would share a write
        self.assertFalse(self.get()["editable"])
        self.models.pop("upper")
        self.models[MODEL.upper()] = {}
        self.assertFalse(self.get()["editable"])
        self.config["model_overrides"] = {"another": self.models}
        self.assertFalse(self.get()["editable"])
        self.store.patch_keys.assert_not_called()

    def test_no_malformed_parent_or_ambiguous_dotted_key_is_replaced(self):
        for value in ("bad", {MODEL: False}, {MODEL: {"context_window": True}}, {MODEL + ".context_window": 80_000}):
            self.config["model_overrides"][PROVIDER] = value
            with self.assertRaises(ValueError):
                self.get()
        self.store.patch_keys.assert_not_called()

    def test_unsafe_paths_and_changes_never_start_the_helper(self):
        with patch.object(settings.subprocess, "run") as run:
            for p, m in (("_default", "model"), ("x", "_default"), ("bad\\key", "x"), ("p", "bad\\key"),
                         ("p", "model\n"), ("p", "../other"), ("p", "*"), (None, "x"), ("p", "")):
                with self.assertRaises(ValueError):
                    settings.context_settings(self.env, p, m, 200_000)
            for c in ({"tokens": 1, "revision": ""}, {"revision": "a" * 64, "tokens": True},
                      {"revision": "a" * 64, "tokens": 1234, "key": "other"}, {}, []):
                with self.assertRaises(ValueError):
                    settings.context_settings(self.env, PROVIDER, MODEL, 200_000, c)
            run.assert_not_called()
        self.file.rename(self.home / "elsewhere")
        self.file.symlink_to("elsewhere")
        with self.assertRaises(ValueError):
            self.get()
        self.store.read.assert_not_called()

    def test_unknown_window_can_clear_an_existing_override_but_never_pin_an_estimate(self):
        with patch.object(settings, "_offline_limit", return_value=0):
            self.assertFalse(self.get(maximum=0)["editable"])
            self.entry["context_window"] = 100_000
            old = self.get(maximum=0)
            with self.assertRaises(ValueError):
                self.get({"tokens": 80_000, "revision": old["revision"]}, maximum=0)
            cleared = self.get({"tokens": 0, "revision": old["revision"]}, maximum=0)
            self.assertEqual(cleared["override"], 0)
            self.assertFalse(cleared["editable"])

    def test_offline_only_ignores_config_overrides_and_rejects_fallbacks(self):
        from contextlib import nullcontext
        agent = self.modules["agent"]
        agent.model_metadata_http = Mock()
        agent.model_metadata_http.offline.return_value = nullcontext()
        agent.model_metadata = Mock()
        agent.model_metadata.get_model_context_length.return_value = 256_000
        record = agent.context_default_record = Mock()
        record.last_defaulted_context_length.return_value = 256_000
        record.was_context_defaulted.return_value = False
        self.assertEqual(settings._offline_limit(PROVIDER, MODEL), 0)
        agent.model_metadata_http.offline.assert_called_once_with(config={"model_overrides": {}})
        agent.model_metadata.get_model_context_length.assert_called_once_with(MODEL, provider=PROVIDER, custom_providers=[])
        record.last_defaulted_context_length.return_value = None
        self.assertEqual(settings._offline_limit(PROVIDER, MODEL), 256_000)
        record.was_context_defaulted.return_value = True
        self.assertEqual(settings._offline_limit(PROVIDER, MODEL), 0)

    def test_advertised_account_limit_precedes_brackets_and_no_child_diagnostics_escape(self):
        with patch.object(settings.subprocess, "run", return_value=SimpleNamespace(stdout="PRIVATE")) as run:
            for model, supplied, maximum in [
                ("opus[1m]", 800000, 800000), ("opus[1m]", 0, 1000000), ("opus[200K]", None, 200000),
                ("gpt-6-astra-900k", 0, 0), ("x", True, 0),
            ]:
                snapshot = settings.context_settings(self.env, PROVIDER, model, supplied)
                self.assertFalse(snapshot["editable"])
                self.assertNotIn("PRIVATE", json.dumps(snapshot))
                self.assertEqual(snapshot["maximum"], maximum)
            self.assertEqual(run.call_args.args[0][1:3], ["-I", "-B"])
            self.assertEqual(run.call_args.kwargs["cwd"], str(self.home))
            with self.assertRaisesRegex(ValueError, "could not confirm"):
                settings.context_settings(self.env, PROVIDER, MODEL, 90000, {"tokens": 70000, "revision": "0" * 64})
