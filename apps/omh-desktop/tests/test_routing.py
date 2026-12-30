"""Exercise the desktop category API against OMH's actual delegation reader."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

from omh.plugin_bundle.omh import hermes_delegation as delegation

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

from bridge import Connection
from routing import routing


def row(data, category="writing"):
    return next(item for item in data["rows"] if item["category"] == category)


class TestRouting(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "hermes"
        self.home.mkdir()
        self.store = self.root / "omh"
        self.directory = self.store / "routing"
        self.file = self.directory / "model-chains.json"
        self.config = self.home / "config.yaml"
        self.initial = "model:\n  provider: anthropic\n  default: claude-sonnet-5-6\n  api_key: PRIVATE-KEY\n"
        self.config.write_text(self.initial)
        self.env = {"HERMES_HOME": str(self.home), "OMH_HOME": str(self.store)}
        self.peer = Mock()
        self.conn = Connection(self.peer, self.env, {"profile": "demo"}, Mock())
        self.addCleanup(self.conn.close)

    def load(self):
        return self.conn.handle("routing.get", {})

    def edit(self, before, **params):
        return self.conn.handle("routing.set", {"category": "writing", "revision": before["revision"], **params})

    def test_open_uses_real_picker_without_writes_or_credentials(self):
        data = self.load()
        self.assertEqual({r["category"] for r in data["rows"]}, set(delegation.HERMES_MIXTURE_CATEGORY_CHAINS))
        expected = delegation.effective_mixture_category_chains(self.store, self.home)
        self.assertEqual(row(data, "quick")["effective"][0]["model"], expected["quick"][0][0])
        self.assertFalse(self.directory.exists())
        self.assertNotIn("PRIVATE-KEY", json.dumps(data))
        self.assertNotIn(str(self.root), json.dumps(data))
        self.peer.call.assert_not_called()

    def test_promote_fallback_keep_other_categories_and_reset(self):
        initial = self.load()
        first = row(initial)["chain"]
        # This profile already runs the first Anthropic fallback. Selecting
        # it edits effort in place. Pick a different fallback to test promotion.
        active = row(initial)["effective"][0]["model"]
        chosen = next(entry["model"] for entry in first[1:] if entry["model"] != active)
        levels = next(m["efforts"] for m in initial["models"] if m["model"] == chosen)
        effort = levels[0]
        other = self.edit(initial, category="quick", model=chosen, effort=effort)
        data = self.edit(other, model=chosen, effort=effort)
        self.assertEqual(row(data)["origin"], "override")
        self.assertEqual(row(data)["chain"], [
            {"model": chosen, "reasoning_effort": effort},
            *(entry for entry in first[1:] if entry["model"] != chosen),
        ])
        self.assertEqual(row(data, "quick"), row(other, "quick"))
        stored, status = delegation.load_mixture_chain_overrides(self.store)
        self.assertEqual(status, "applied")
        self.assertEqual(stored["writing"][0], (chosen, effort))
        self.assertEqual(self.load(), data)
        reset = self.edit(data, reset=True)
        self.assertEqual(row(reset), row(initial))
        self.assertEqual(set(json.loads(self.file.read_text())["categories"]), {"quick"})
        self.assertEqual(self.config.read_text(), self.initial)
        self.peer.call.assert_not_called()

    def test_explicit_provider_alias_and_effort_ladder(self):
        self.directory.mkdir(parents=True)
        (self.directory / "model-providers.json").write_text(json.dumps({
            "schema_version": "model_provider_routes/v1", "models": {
                "my-alias": {"provider": "anthropic", "model": "my-provider/my-wire"},
            },
        }))
        (self.directory / "model-efforts.json").write_text(json.dumps({
            "schema_version": "model_effort_options/v1", "models": {"my-provider/my-wire": {"efforts": ["low", "high"]}},
        }))
        before = self.load()
        custom = next(m for m in before["models"] if m["model"] == "my-alias")
        self.assertEqual(custom["providers"], ["anthropic"])
        self.assertTrue(custom["pinned"])
        self.assertEqual(custom["wire"], "my-provider/my-wire")
        self.assertEqual(custom["efforts"], ["low", "high"])
        with self.assertRaises(ValueError):
            self.edit(before, model="my-alias", effort="medium")
        self.assertFalse(self.file.exists())
        saved = self.edit(before, model="my-alias", effort="high")
        effective = delegation.effective_mixture_category_chains(self.store, self.home)
        self.assertEqual(effective["writing"][0], ("my-alias", "high"))
        self.assertEqual(row(saved)["effective"][0]["model"], "my-alias")

    def test_matched_fallback_effort_preserves_the_unmatched_first_choice(self):
        self.directory.mkdir(parents=True)
        (self.directory / "model-providers.json").write_text(json.dumps({
            "schema_version": "model_provider_routes/v1", "models": {
                "first-choice": {"provider": "unlinked", "model": "remote"},
            },
        }))
        self.file.write_text(json.dumps({
            "schema_version": delegation.MIXTURE_CHAIN_OVERRIDES_SCHEMA_VERSION,
            "categories": {"quick": [
                {"model": "first-choice", "reasoning_effort": "low"},
                {"model": "claude-sonnet-5-6", "reasoning_effort": "medium"},
            ]},
        }))
        before = self.load()
        self.assertEqual(row(before, "quick")["effective"][0]["model"], "claude-sonnet-5-6")
        with self.assertRaisesRegex(ValueError, "supported effort"):
            self.edit(before, category="quick", model="claude-sonnet-5-6", effort="invented")
        saved = self.edit(before, category="quick", model="claude-sonnet-5-6", effort="high")
        self.assertEqual(row(saved, "quick")["chain"], [
            {"model": "first-choice", "reasoning_effort": "low"},
            {"model": "claude-sonnet-5-6", "reasoning_effort": "high"},
        ])
        self.assertEqual(row(saved, "quick")["effective"][0]["reasoning_effort"], "high")
        self.assertEqual(row(before), row(saved))

    def test_other_profile_or_changed_entries_require_refresh(self):
        snapshot = self.load()
        other = {**self.env, "OMH_HOME": str(self.root / "other")}
        with self.assertRaisesRegex(ValueError, "Refresh"):
            routing(other, "routing.set", {"category": "writing", "revision": snapshot["revision"], "reset": True})
        self.assertFalse((self.root / "other").exists())
        self.edit(snapshot, model="claude-sonnet-5-6", effort="medium")
        previous = self.file.read_bytes()
        with self.assertRaisesRegex(ValueError, "Refresh"):
            self.edit(snapshot, reset=True)
        self.assertEqual(self.file.read_bytes(), previous)

    def test_decline_unknown_or_extra_fields(self):
        snapshot = self.load()
        for request in (
            {"reset": True, "path": str(self.root)}, {"category": "identity:invented", "reset": True},
            {"category": "quick", "model": "../anything", "effort": "high"},
            {"model": "claude-sonnet-5-6", "effort": "invented"}, {"reset": 1},
        ):
            with self.subTest(request=request), self.assertRaises(ValueError):
                self.edit(snapshot, **request)
        self.assertFalse(self.directory.exists())

    def test_bad_or_linked_config_is_not_replaced(self):
        self.directory.mkdir(parents=True)
        self.file.write_text('{"unrelated":"PRIVATE-KEY"}')
        with self.assertRaisesRegex(ValueError, "Repair model-chains") as caught:
            self.load()
        self.assertNotIn("PRIVATE-KEY", str(caught.exception))
        self.assertEqual(self.file.read_text(), '{"unrelated":"PRIVATE-KEY"}')
        self.file.unlink()
        before = self.load()
        self.file.symlink_to(self.config)
        with self.assertRaisesRegex(ValueError, "Check model-chains"):
            self.edit(before, model="claude-sonnet-5-6", effort="high")
        self.assertEqual(self.config.read_text(), self.initial)
        self.assertTrue(self.file.is_symlink())

    def project(self, folder, before=None, **changes):
        target = {"project": "folder", "cwd": str(folder)}
        if before is None:
            return self.conn.handle("routing.get", target)
        return self.conn.handle("routing.set", {**target, "revision": before["revision"], **changes})

    def test_project_preset_reaches_delegate_route_and_preserves_profile(self):
        from unittest.mock import patch
        from omh.plugin_bundle.omh.tools.delegate_route_tool import omh_delegate_route_handler

        folder = self.root / "project"
        folder.mkdir()
        initial = self.project(folder)
        self.assertFalse(self.directory.exists())
        self.assertEqual(initial["project"], {"name": "project", "active": "", "presets": []})
        self.assertEqual(row(initial)["origin"], "profile")
        self.assertNotIn(str(folder), json.dumps(initial))
        created = self.project(folder, initial, create="Docs")
        chosen = self.project(folder, created, category="quick", model="claude-sonnet-5-6", effort="medium")
        self.assertEqual(row(chosen, "quick")["origin"], "project")
        self.assertEqual(row(chosen, "quick")["defaults"], row(initial, "quick")["chain"])
        self.assertEqual(self.project(folder), chosen)
        self.assertEqual(self.config.read_text(), self.initial)
        self.assertFalse(self.file.exists())
        self.assertFalse(list(folder.iterdir()))
        with patch.object(delegation.runtime_paths, "runtime_cwd", return_value=folder):
            result = json.loads(omh_delegate_route_handler({
                "hermes_home": str(self.home), "omh_home": str(self.store), "action": "set", "category": "quick",
            }, session_id="desktop-project", task_id="project-check"))
        self.assertEqual(result["status"], "routed")
        self.assertEqual(result["applied"]["alias"], "claude-sonnet-5-6")
        self.assertEqual(result["applied"]["reasoning_effort"], "medium")

    def test_preset_switch_duplicate_reset_and_delete_inherit_live_profile(self):
        folder = self.root / "folder"
        folder.mkdir()
        created = self.project(folder, self.project(folder), create="Base")
        saved = self.project(folder, created, category="quick", model="claude-sonnet-5-6", effort="medium")
        copied = self.project(folder, saved, create="Copy")
        self.assertEqual(row(copied, "quick"), row(saved, "quick"))
        reset = self.project(folder, copied, category="quick", reset=True)
        self.assertEqual(row(reset, "quick")["origin"], "profile")
        self.edit(self.load(), category="quick", model="claude-sonnet-5-6", effort="high")
        profile = self.file.read_bytes()
        current = self.project(folder)
        self.assertEqual(row(current, "quick")["effective"][0]["reasoning_effort"], "high")
        switched = self.project(folder, current, activate="Base")
        self.assertEqual(row(switched, "quick")["effective"][0]["reasoning_effort"], "medium")
        inherited = self.project(folder, switched, activate="")
        self.assertEqual(row(inherited, "quick"), row(current, "quick"))
        active = self.project(folder, inherited, activate="Copy")
        removed = self.project(folder, active, delete="Copy")
        self.assertEqual(removed["project"]["presets"], ["Base"])
        self.assertEqual(removed["project"]["active"], "")
        self.assertEqual(self.file.read_bytes(), profile)

    def test_scope_and_stale_checks_reject_cross_project_and_cross_profile_writes(self):
        folder = self.root / "one" / "docs"
        other = self.root / "two" / "docs"
        for target in (folder, other):
            target.mkdir(parents=True)
        before = self.project(folder)
        with self.assertRaisesRegex(ValueError, "Refresh"):
            self.project(other, before, create="Docs")
        active = self.project(folder, before, create="Docs")
        self.assertNotEqual(active["revision"], self.project(other)["revision"])
        self.assertEqual(self.project(other)["project"]["presets"], [])
        with self.assertRaisesRegex(ValueError, "Refresh"):
            self.project(folder, before, activate="")
        with self.assertRaisesRegex(ValueError, "Refresh"):
            self.edit(active, reset=True)
        for invalid in (
            {"create": "docs"}, {"create": ""}, {"create": "  "}, {"create": "x\ny"}, {"create": "a" * 49},
            {"activate": "Unknown"}, {"delete": "Other"}, {"category": "quick", "model": "bad", "effort": "low"},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.project(folder, active, **invalid)
        self.assertEqual(self.project(folder), active)
        self.assertFalse(self.file.exists())

    def test_session_uses_its_own_project_only_and_bad_data_is_never_overwritten(self):
        folder = self.root / "project"
        folder.mkdir()
        self.conn.sessions["working"] = {"info": {"project": "folder", "cwd": str(folder)}}
        target = {"session_id": "working"}
        self.assertEqual(self.conn.handle("routing.get", target), self.project(folder))
        with self.assertRaises(ValueError):
            self.conn.handle("routing.get", {**target, "project": "folder", "cwd": str(self.root)})
        self.conn.sessions["private"] = {"info": {"project": "none", "cwd": str(folder)}}
        with self.assertRaises(ValueError):
            self.conn.handle("routing.get", {"session_id": "private"})
        before = self.project(folder)
        active = self.conn.handle("routing.set", {**target, "revision": before["revision"], "create": "Web"})
        self.assertEqual(self.project(folder), active)
        path, = (self.directory / "projects").glob("*.json")
        path.write_text("invalid")
        with self.assertRaisesRegex(ValueError, "Repair"):
            self.project(folder, active, delete="Web")
        self.assertEqual(path.read_text(), "invalid")
        path.unlink()
        path.symlink_to(self.config)
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            self.project(folder, active, delete="Web")
        self.assertTrue(path.is_symlink())
        self.assertEqual(self.config.read_text(), self.initial)

    def test_stale_installed_plugin_cannot_report_project_support(self):
        plugin = self.home / "plugins" / "omh"
        plugin.mkdir(parents=True)
        (plugin / "plugin.yaml").write_text("name: omh\n")
        with self.assertRaisesRegex(ValueError, "Update the OMH plugin"):
            self.project(self.root)
        self.assertNotIn("project", self.load())
        self.assertFalse(self.directory.exists())
