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
        chosen = first[1]["model"]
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
