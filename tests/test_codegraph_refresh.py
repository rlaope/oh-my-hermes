"""Compare the summary-only cache with a fresh materialized graph."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _cli_harness import run_cli
from omh.codegraph import refresh, scanner, summarize_codegraph
from omh.codegraph.cache import CACHE_FILE_NAME, codegraph_cache_dir
from omh.plugin_bundle.omh.codegraph_context import IMPACT_INDEX, SUMMARY_NAME, file_stamp


class OverviewTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root, self.home = tmp / "repo", tmp / "home"
        self.root.mkdir()
        self.enterContext(patch.dict(os.environ, {"OMH_HOME": str(self.home), "HERMES_HOME": str(tmp / "hermes")}))
        self.cache = codegraph_cache_dir(self.root)
        self.write("a.py", "def base(): pass\n")
        self.write("bbb.py", "import a\n")
        self.write("test_b.py", "import bbb\n")
        self.write("한글.py", "def sample(): pass\n")
        self.check_overview()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def check_overview(self):
        result = scanner.build_overview(self.root)
        reference = scanner.build_codegraph(self.root, use_cache=False, generated_at=result["generated_at"])
        self.assertEqual(result, summarize_codegraph(reference))
        return result

    def projections(self):
        header, *buckets = (self.cache / IMPACT_INDEX).read_bytes().splitlines(keepends=True)
        header = json.loads(header)
        self.assertEqual(header["sizes"], list(map(len, buckets)))
        summary = json.loads((self.cache / SUMMARY_NAME).read_bytes())
        for item in (header, summary):
            self.assertEqual(item.pop("cache_stamp"), file_stamp(self.cache / CACHE_FILE_NAME))
        return summary, list(map(json.loads, buckets))

    def test_refresh_first_middle_last_and_duplicate_definitions(self):
        names = sorted(p.name for p in self.root.iterdir())
        for name in names:
            with self.subTest(name=name):
                self.write(name, (self.root / name).read_text(encoding="utf-8") + "def f(): pass\ndef f(): pass\n")
                with (patch.object(scanner, "load_codegraph_cache", side_effect=AssertionError("full cache load")),
                      patch.object(scanner, "summary_slice", side_effect=AssertionError("full ranking")),
                      patch.object(scanner, "_scan_python_file", wraps=scanner._scan_python_file) as scan):
                    result = scanner.build_overview(self.root)
                    self.assertEqual(scanner.build_overview(self.root)["stats"], result["stats"])
                    self.assertEqual([c.kwargs["rel_path"] for c in scan.call_args_list], [name])
                reference = scanner.build_codegraph(self.root, use_cache=False, generated_at=result["generated_at"])
                self.assertEqual(result, summarize_codegraph(reference))
        hints = self.projections()
        with patch.object(scanner, "_scan_python_file", side_effect=AssertionError("stale entry")):
            self.assertEqual(scanner.build_codegraph(self.root, generated_at=result["generated_at"]), reference)
        self.assertEqual(hints, self.projections())
        self.assertEqual(names, sorted(p.name for p in self.root.iterdir()))

    def test_import_change_reuses_parse_and_relinks(self):
        self.write("bbb.py", "import newlib\n")
        with patch.object(scanner, "_scan_python_file", wraps=scanner._scan_python_file) as scan:
            self.assertEqual(scanner.build_overview(self.root)["stats"]["internal_import_edge_count"], 1)
            self.assertEqual(scan.call_count, 1)
        self.write("newlib.py", "class Another: pass")
        self.assertEqual(self.check_overview()["stats"]["internal_import_edge_count"], 2)
        (self.root / "newlib.py").unlink()
        self.assertEqual(self.check_overview()["stats"]["internal_import_edge_count"], 1)
        self.write("a.py", "import test_b\n")
        self.write("test_b.py", "import a\n")
        self.check_overview()
        self.write(".gitignore", "test_b.py\n")
        self.assertEqual(self.check_overview()["stats"]["file_count"], 3)

    def test_manifest_and_typescript_call_site_changes(self):
        self.write("cmd/main.go", 'package main\nimport "example.com/demo/lib"\n')
        self.write("lib/api.go", "package lib\nfunc Run() {}\n")
        self.write("go.mod", "module example.com/demo\n")
        self.write("api.ts", "export function run() {}\n")
        self.write("app.ts", "import {run} from './api'\nrun()\n")
        old = self.check_overview()
        self.write("go.mod", "module elsewhere\n")
        self.assertEqual(self.check_overview()["stats"]["edge_count"], old["stats"]["edge_count"] - 1)
        self.write("pyproject.toml", '[project.scripts]\nrunner = "a:base"\n')
        self.assertGreater(self.check_overview()["entrypoint_file_count"], old["entrypoint_file_count"])
        self.write("app.ts", "import {run} from './api'\n\nrun()\n")
        self.check_overview()
        hints = self.projections()
        scanner.build_codegraph(self.root, force=True)
        self.assertEqual(hints, self.projections())

    def test_dart_package_rename_and_edit(self):
        self.write("app/pubspec.yaml", "name: demo\n")
        self.write("app/lib/a.dart", "class A {}\n")
        self.write("app/lib/b.dart", "import 'package:demo/a.dart';\n")
        old = self.check_overview()
        self.write("app/lib/a.dart", "class A {}\nclass B {}\n")
        with patch.object(scanner, "load_codegraph_cache", side_effect=AssertionError("full cache load")):
            self.assertEqual(scanner.build_overview(self.root)["stats"]["symbol_count"], old["stats"]["symbol_count"] + 1)
        self.projections()
        # No source changed, but `package:demo/` no longer names this package.
        self.write("app/pubspec.yaml", "name: renamed\n")
        self.assertEqual(self.check_overview()["stats"]["internal_import_edge_count"],
                         old["stats"]["internal_import_edge_count"] - 1)

    def test_corrupt_or_interrupted_publication_recovers(self):
        for file in (refresh._INDEX, SUMMARY_NAME, IMPACT_INDEX, CACHE_FILE_NAME):
            with self.subTest(file=file):
                (self.cache / file).write_bytes(b"broken")
                self.check_overview()
                self.projections()
        self.write("bbb.py", "import a\nclass Changed: pass\n")
        write = refresh.write_private_parts

        def interrupt(path, parts):
            if path.name == IMPACT_INDEX:
                raise OSError("interrupted after entries")
            write(path, parts)

        with patch.object(refresh, "write_private_parts", side_effect=interrupt):
            self.check_overview()
        self.projections()

    def test_symbol_drop_and_invalid_source_cannot_bypass_guard(self):
        self.write("a.py", "".join(f"def name{i}(): pass\n" for i in range(15)))
        self.check_overview()
        cache = self.cache / CACHE_FILE_NAME
        original = cache.read_bytes()
        for text in ("pass", "def broken(", "x\x00"):
            self.write("a.py", text)
            self.assertIn("cache_guard:", str(scanner.build_overview(self.root)["warnings"]))
            self.assertEqual(cache.read_bytes(), original)
        self.write("a.py", "pass")
        self.assertFalse(scanner.build_codegraph(self.root, force=True)["warnings"])
        self.check_overview()

    def test_lock_failure_preserves_cache_and_returns_uncached_stats(self):
        before = (self.cache / CACHE_FILE_NAME).read_bytes()
        self.write("bbb.py", "class Update: pass")
        with patch.object(scanner, "file_lock", side_effect=TimeoutError("busy")):
            result = scanner.build_overview(self.root)
        self.assertIn("cache_write_error:", str(result["warnings"]))
        self.assertEqual(result["stats"]["symbol_count"], 3)
        self.assertEqual((self.cache / CACHE_FILE_NAME).read_bytes(), before)
        self.check_overview()

    @unittest.skipIf(os.name == "nt", "Windows symlink privileges vary")
    def test_index_and_lock_links_never_redirect_writes(self):
        outside = self.home / "outside"
        outside.write_bytes(b"keep")
        for name in (refresh._INDEX, f".{CACHE_FILE_NAME}.lock"):
            path = self.cache / name
            path.unlink()
            path.symlink_to(outside)
            scanner.build_overview(self.root)
            self.assertEqual(outside.read_bytes(), b"keep")
            self.assertTrue(path.is_symlink())

    def test_full_build_flags_keep_complete_graph(self):
        args = ["codegraph", "build", "--repo", str(self.root)]
        with patch("omh.commands.codegraph.build_overview", side_effect=AssertionError("summary only")):
            for option in ("--write", "--force", "--json"):
                status, output, err = run_cli([*args, option])
                self.assertEqual(status, 0, err)
                if option == "--json":
                    self.assertEqual(len(json.loads(output)["files"]), 4)
        self.assertTrue((self.root / ".omh/codegraph/codegraph.json").is_file())
