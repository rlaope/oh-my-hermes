"""`omh codegraph status` says what is there and changes nothing."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from _cli_harness import run_cli
from omh.codegraph import build_codegraph
from omh.codegraph.cache import codegraph_cache_dir
from omh.plugin_bundle.omh.codegraph_context import IMPACT_INDEX, SUMMARY_NAME


class CodegraphStatusTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root, self.home, self.hermes = tmp / "repo", tmp / "home", tmp / "hermes"
        self.root.mkdir()
        self.hermes.mkdir()
        self.write("app.py", "import core\n")
        self.write("core.py", "def run(): pass\n")
        self.write("lib/page.dart", "class Page {}\n")
        self.cache = codegraph_cache_dir(self.root, omh_home=self.home)

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def build(self):
        return build_codegraph(self.root, omh_home=self.home)

    def run_status(self, *extra):
        args = ["--omh-home", str(self.home), "--hermes-home", str(self.hermes), "codegraph", "status",
                "--repo", str(self.root), *extra]
        code, out, err = run_cli(args, output_json=False)
        self.assertEqual(code, 0, err)
        return out

    def status(self):
        return json.loads(self.run_status("--json"))

    def test_nothing_built_says_so_and_builds_nothing(self):
        status = self.status()
        self.assertEqual((status["state"], status["built_at"], status["file_count"]), ("missing", "", 0))
        self.assertEqual(status["drift"], {"changed_count": 0, "not_indexed_count": 0, "removed_count": 0, "examples": []})
        self.assertEqual((status["chat_overview"]["ready"], status["edit_hint"]["ready"]), (False, False))
        text = self.run_status()
        self.assertIn("Index: not built", text)
        self.assertIn("Run `omh codegraph build`", text)
        self.assertFalse(self.home.exists())

    def test_after_a_build_it_names_the_place_the_languages_and_the_time(self):
        self.build()
        before = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.cache.iterdir()}
        status = self.status()
        self.assertEqual((status["state"], status["file_count"], status["symbol_count"]), ("current", 3, 2))
        self.assertEqual(status["languages"], {"python": 2, "dart": 1})
        self.assertEqual(status["index_path"], str(self.cache / "entries.json"))
        self.assertTrue(status["built_at"].endswith("Z"))
        self.assertTrue(status["edit_hint"]["ready"])
        text = self.run_status()
        for line in ("Index: up to date (source metadata)", "Files: 3 (2 Python, 1 Dart)", "Nothing to do",
                     str(self.cache)):
            self.assertIn(line, text)
        self.assertEqual({p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.cache.iterdir()}, before)

    def assert_build_recommended(self):
        text = self.run_status()
        self.assertNotIn("Nothing to do", text)
        self.assertIn("Run `omh codegraph build`", text)

    def test_current_sources_still_need_a_missing_edit_hint(self):
        self.build()
        (self.cache / IMPACT_INDEX).unlink()
        status = self.status()
        self.assertEqual(status["state"], "current")
        self.assertFalse(status["edit_hint"]["ready"])
        self.assert_build_recommended()

    def test_a_missing_recent_overview_only_needs_a_build_when_enabled(self):
        self.build()
        (self.cache / SUMMARY_NAME).unlink()
        self.assertIn("Nothing to do", self.run_status())
        (self.hermes / "config.yaml").write_text(
            "plugins:\n  entries:\n    omh:\n      settings:\n        codegraph_context: true\n", encoding="utf-8")
        status = self.status()
        self.assertEqual(status["state"], "current")
        self.assertEqual(status["chat_overview"], {"enabled": True, "ready": False, "expired": False})
        self.assert_build_recommended()

    def test_a_scan_warning_prevents_an_all_clear_for_current_sources(self):
        self.build()
        self.write("pyproject.toml", "[broken\n")
        status = self.status()
        self.assertEqual(status["state"], "current")
        self.assertTrue(status["warnings"][0].startswith("pyproject_read_error:"))
        self.assert_build_recommended()

    def test_manifest_only_edits_do_not_change_source_stamps(self):
        self.write("pubspec.yaml", "name: old_name\n")
        self.build()
        self.write("pubspec.yaml", "name: new_name\n")
        self.assertEqual(self.status()["state"], "current")
        self.assertIn("Index: up to date (source metadata)", self.run_status())

    def test_edits_new_and_deleted_files_make_it_outdated_until_the_next_build(self):
        self.build()
        self.write("core.py", "def run(): pass\ndef more(): pass\n")
        self.write("new.go", "package x\n")
        (self.root / "app.py").unlink()
        status = self.status()
        self.assertEqual(status["state"], "outdated")
        self.assertEqual(status["drift"], {
            "changed_count": 1, "not_indexed_count": 1, "removed_count": 1, "examples": ["core.py", "new.go", "app.py"],
        })
        self.assertIn("Index: outdated (1 changed, 1 not indexed, 1 removed)", self.run_status())
        self.build()
        self.assertEqual(self.status()["state"], "current")

    def test_the_chat_overview_needs_its_setting_and_a_build_of_the_last_day(self):
        self.build()
        self.assertEqual(self.status()["chat_overview"], {"enabled": False, "ready": True, "expired": False})
        self.assertIn("off (plugins.entries.omh.settings.codegraph_context)", self.run_status())
        (self.hermes / "config.yaml").write_text(
            "plugins:\n  entries:\n    omh:\n      settings:\n        codegraph_context: true\n", encoding="utf-8")
        self.assertIn("Project overview in local chats: on, ready", self.run_status())
        old = time.time() - 25 * 60 * 60
        for file in self.cache.iterdir():
            os.utime(file, (old, old))
        self.assertEqual(self.status()["chat_overview"], {"enabled": True, "ready": False, "expired": True})
        text = self.run_status()
        self.assertIn("waiting for a build (older than 24 hours)", text)
        self.assertIn("Run `omh codegraph build`", text)

    def test_an_index_of_another_format_or_a_damaged_one_asks_for_a_build(self):
        self.build()
        index = self.cache / "entries.json"
        payload = json.loads(index.read_text(encoding="utf-8"))
        index.write_text(json.dumps({**payload, "schema_version": "omh_codegraph_cache/v1"}), encoding="utf-8")
        status = self.status()
        self.assertEqual((status["state"], status["file_count"], status["edit_hint"]["ready"]), ("unusable", 0, False))
        self.assertIn("built by another OMH version", self.run_status())
        index.write_text("{", encoding="utf-8")
        self.assertEqual(self.status()["state"], "missing")

    def test_a_missing_folder_is_an_error(self):
        code, _, err = run_cli(["codegraph", "status", "--repo", str(self.root / "nope")], output_json=False)
        self.assertNotEqual(code, 0)
        self.assertIn("does not exist", err)


if __name__ == "__main__":
    unittest.main()
