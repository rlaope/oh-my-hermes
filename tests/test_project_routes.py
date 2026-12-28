"""Project presets refine actual delegation chains without reading the checkout."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from omh.plugin_bundle.omh import hermes_delegation as delegation
from omh.plugin_bundle.omh import project_routes, runtime_paths
from omh.plugin_bundle.omh.tools.delegate_route_tool import omh_delegate_route_handler


class ProjectRoutesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.profile, self.store = self.root / "hermes", self.root / "omh"
        self.folder = self.root / "workspace"
        self.profile.mkdir()
        self.folder.mkdir()
        (self.profile / "config.yaml").write_text("model:\n  provider: anthropic\n")
        self.path = project_routes.project_path(self.store, self.profile, self.folder)
        self.path.parent.mkdir(parents=True)
        self.preset = {"quick": [{"model": "claude-sonnet-5-6", "reasoning_effort": "medium"}]}
        self.document = {"schema_version": project_routes.SCHEMA, "active": "Docs", "presets": {"Docs": self.preset}}
        self.path.write_text(json.dumps(self.document))

    def chains(self, cwd):
        with patch.object(runtime_paths, "runtime_cwd", return_value=cwd):
            return delegation.effective_mixture_category_chains(self.store, self.profile, active_project=True)

    def test_dispatch_uses_preset_for_matching_hermes_context_only(self):
        with patch.object(runtime_paths, "runtime_cwd", return_value=self.folder):
            response = json.loads(omh_delegate_route_handler({
                "action": "set", "category": "quick", "hermes_home": str(self.profile), "omh_home": str(self.store),
            }, session_id="project-test-session", task_id="project-test-task"))
        self.assertEqual(response["status"], "routed")
        self.assertEqual(response["applied"]["alias"], "claude-sonnet-5-6")
        self.assertEqual(response["applied"]["reasoning_effort"], "medium")
        self.assertFalse(delegation.mixture_chain_overrides_path(self.store).exists())
        self.assertFalse(list(self.folder.iterdir()))

    def test_inheritance_same_basename_profile_isolation_and_no_checkout_config(self):
        other = self.root / "other" / self.folder.name
        other.mkdir(parents=True)
        other_profile = self.root / "other-hermes"
        other_profile.mkdir()
        self.assertNotEqual(self.path, project_routes.project_path(self.store, other_profile, self.folder))
        local = other / ".omh" / "routing" / "projects"
        local.mkdir(parents=True)
        (local / project_routes.project_path(self.store, self.profile, other).name).write_bytes(self.path.read_bytes())
        expected = delegation.effective_mixture_category_chains(self.store, self.profile)
        self.assertEqual(self.chains(other), expected)
        self.assertEqual(self.chains(None), expected)
        self.assertEqual(self.chains(self.folder), {**expected, "quick": (("claude-sonnet-5-6", "medium"),)})
        self.path.write_text(json.dumps({**self.document, "active": ""}))
        self.assertEqual(self.chains(self.folder), expected)

    def test_invalid_or_linked_settings_fall_back_atomically(self):
        expected = delegation.effective_mixture_category_chains(self.store, self.profile)
        for damaged in (
            '{"active": "", "active": "Docs"}',
            json.dumps({**self.document, "active": "Missing"}),
            json.dumps({**self.document, "presets": {"Docs": self.preset, "Bad": {"quick": [{"model": "x\ny"}]}}}),
            json.dumps({**self.document, "presets": {"Docs": self.preset, "docs": {}}}),
            "a" * (project_routes.MAX_BYTES + 1),
        ):
            self.path.write_text(damaged)
            with self.assertRaises(ValueError):
                project_routes.read(self.path)
            self.assertEqual(self.chains(self.folder), expected)
        target = self.folder / "settings.json"
        target.write_text(json.dumps(self.document))
        self.path.unlink()
        self.path.symlink_to(target)
        with self.assertRaises(ValueError):
            project_routes.read(self.path)
        self.assertEqual(self.chains(self.folder), expected)
