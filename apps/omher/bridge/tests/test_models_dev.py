"""The model menu's release dates (BOUNDARY rule 90): the bridge reads Hermes' models.dev cache file, read-only, and tells
the page when a model came out and what the catalog calls it. A throwaway folder stands in for the Hermes home."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402

CATALOG = {
    "anthropic": {"models": {
        "claude-fable-5-1": {"name": "Claude Fable 5.1", "release_date": "2026-09-01", "family": "claude-fable"},
        "claude-fable-5-2": {"name": "Claude Fable 5.2", "release_date": "2026-11-09", "family": "claude-fable"},
        "claude-opus-5-5": {"name": "Claude Opus 5.5", "release_date": "2026-10-01"},
    }},
    "openai": {"models": {
        "gpt-6.2-sol": {"name": "GPT-6.2 Sol", "release_date": "2026-11-17", "family": "gpt-sol"},
        "gpt-6.2-sol-healthcare": {"name": "GPT-6.2 Sol Healthcare", "release_date": "2026-11-24", "family": "gpt-sol"},
    }},
    "openrouter": {"models": {"anthropic/claude-fable-5.2": {"name": "Anthropic: Claude Fable 5.2", "release_date": "2026-11-12"}}},
    "broken": {"models": {"x": "not an object", "y": {"release_date": "soon"}}},
}


class ModelsDev(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.file = self.home / ob.MODELS_DEV_FILE
        ob._models_dev_seen.update(key=None, ids={}, names={})

    def write(self, data) -> None:
        self.file.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def info(self, *models: str) -> dict:
        return ob.models_dev_info(list(models), self.home)

    def test_one_model_of_every_provider_spelling_is_one_key(self) -> None:
        keys = {ob._model_key(m) for m in ("claude-opus-5-5", "anthropic/claude-opus-5.5", "us.anthropic.claude-opus-5-5-20261001-v1:0",
                                          "claude-opus-5-5[1m]", "anthropic/claude-opus-5.5:high", "Claude-Opus-5.5")}
        self.assertEqual(keys, {"claudeopus55"})
        self.assertNotEqual(ob._model_key("gpt-6.2-sol"), ob._model_key("gpt-6.2-sol-healthcare"))

    def test_the_date_and_name_of_a_model_by_its_id_in_any_spelling(self) -> None:
        self.write(CATALOG)
        got = self.info("claude-fable-5-2", "anthropic/claude-fable-5.2", "gpt-6.2-sol-healthcare", "never-heard-of-it")
        self.assertEqual(got["claude-fable-5-2"], {"released": "2026-11-09", "name": "Claude Fable 5.2"})
        self.assertEqual(got["anthropic/claude-fable-5.2"]["released"], "2026-11-09")
        self.assertEqual(got["gpt-6.2-sol-healthcare"], {"released": "2026-11-24", "name": "GPT-6.2 Sol Healthcare"})
        self.assertNotIn("never-heard-of-it", got)

    def test_a_display_name_finds_the_model_by_the_catalogs_name(self) -> None:
        self.write(CATALOG)
        self.assertEqual(self.info("Opus 5.5")["Opus 5.5"]["released"], "2026-10-01")
        self.assertEqual(self.info("Fable 5.2")["Fable 5.2"]["released"], "2026-11-09")

    def test_a_malformed_entry_is_skipped_not_fatal(self) -> None:
        self.write(CATALOG)
        self.assertEqual(self.info("x", "y"), {})

    def test_nothing_when_the_file_is_missing_not_json_or_not_an_object(self) -> None:
        self.assertEqual(self.info("claude-fable-5-2"), {})
        for text in ("{not json", "[]", "null", '{"anthropic": 7}', ""):
            ob._models_dev_seen.update(key=None)
            self.write(text)
            self.assertEqual(self.info("claude-fable-5-2"), {}, text)

    def test_a_file_over_the_cap_is_not_read(self) -> None:
        self.write(CATALOG)
        old = ob.MODELS_DEV_MAX
        ob.MODELS_DEV_MAX = 64
        self.addCleanup(setattr, ob, "MODELS_DEV_MAX", old)
        self.assertEqual(self.info("claude-fable-5-2"), {})

    @unittest.skipUnless(hasattr(os, "symlink") and hasattr(os, "O_NOFOLLOW"), "needs symbolic links")
    def test_a_link_in_its_place_is_refused(self) -> None:
        real = self.home / "elsewhere.json"
        real.write_text(json.dumps(CATALOG), encoding="utf-8")
        self.file.symlink_to(real)
        self.assertEqual(self.info("claude-fable-5-2"), {})

    def test_the_file_is_read_again_only_when_it_changes(self) -> None:
        self.write(CATALOG)
        self.info("claude-fable-5-2")
        calls = []
        real = ob._read_models_dev
        ob._read_models_dev = lambda p: calls.append(p) or real(p)
        self.addCleanup(setattr, ob, "_read_models_dev", real)
        self.info("claude-fable-5-2")
        self.assertEqual(calls, [])
        newer = {"anthropic": {"models": {"claude-fable-5-3": {"name": "Claude Fable 5.3", "release_date": "2026-12-01"}}}}
        self.write(newer)
        os.utime(self.file, ns=(1, 1))
        self.assertEqual(self.info("claude-fable-5-3")["claude-fable-5-3"]["released"], "2026-12-01")
        self.assertEqual(len(calls), 1)
