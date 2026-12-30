"""Mixed-language graph behavior and the read-only local pre-edit surface."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _cli_harness import run_cli
from omh.codegraph import build_codegraph, select_tests_for_changes
from omh.codegraph import scanner
from omh.codegraph.cache import codegraph_cache_dir
from omh.plugin_bundle.omh import codegraph_hint
from omh.plugin_bundle.omh.hooks.llm_hooks import pre_llm_call


class CodegraphTypescriptTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root, self.home = tmp / "repo", tmp / "omh"
        # A TMPDIR inside a checkout must not bind hints to the outer repository.
        (self.root / ".git").mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, {
            "OMH_HOME": str(self.home), "HERMES_HOME": str(tmp / "hermes"),
        }))
        self.enterContext(patch.object(codegraph_hint.runtime_paths, "runtime_cwd", return_value=self.root))
        self.cache = codegraph_cache_dir(self.root)
        self.index = self.cache / codegraph_hint.IMPACT_INDEX
        self.write("src/core.ts", "export function run() {return 1}")
        self.write("src/api/index.ts", "export {run as renamed} from '../core.js';")
        self.write("src/client.ts", "import {\n renamed as start,\n} from './api';\nstart();")
        self.write("src/page.tsx", "import {run as Panel} from './core';\nconst page = <Panel/>;")
        self.write("test/client.spec.ts", "import '../src/client.ts';")
        self.write("test/page.test.tsx", "import '../src/page.jsx';")

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def hint(self, text="Edit src/core.ts."):
        return codegraph_hint.pre_edit_hint(text, omh_home=self.home)

    def test_reexports_aliases_tsx_and_test_distances(self):
        self.write("src/other.ts", "export * from './api';")
        self.write("src/__tests__/bar.ts", "import * as api from '../other'; api.renamed();")
        self.write("src/__init__.py", "")
        graph = build_codegraph(self.root)
        self.assertEqual(graph["warnings"], [])
        self.assertEqual(graph["stats"]["typescript_file_count"], 8)
        self.assertEqual(graph["stats"]["python_file_count"], 1)
        result = select_tests_for_changes(graph, ["src/core.ts"])
        self.assertEqual(
            {test["path"]: test["distance"] for test in result["selected_tests"]},
            {"test/client.spec.ts": 3, "test/page.test.tsx": 2, "src/__tests__/bar.ts": 3},
        )
        self.assertEqual(select_tests_for_changes(graph, ["src/__init__.py"])["selected_tests"], [])
        self.assertEqual(select_tests_for_changes(graph, ["test/client.spec.ts"])["selected_tests"][0]["distance"], 0)
        imports = {item["path"]: item["imports"] for item in graph["files"]}
        self.assertEqual(imports["src/client.ts"][0]["call_lines"], [4])
        self.assertEqual(imports["src/__tests__/bar.ts"][0]["call_lines"], [1])
        self.assertEqual(imports["src/page.tsx"][0]["call_lines"], [2])
        self.assertEqual(imports["src/api/index.ts"][0]["kind"], "re_export")
        self.assertIn("src/core.ts:run", {item["qualified_name"] for item in graph["symbols"]})

    def test_no_edges_for_comments_strings_dynamic_paths_generated_files_or_other_languages(self):
        for path in ("src/generated/test.ts", "src/a.generated.tsx", "src/types.d.ts", "node_modules/x.ts",
                     ".next/a.ts", "build/x.ts", "dist/x.ts", "__generated__/x.ts", "src/core.js"):
            self.write(path, "import '../src/core';")
        self.write("src/false.test.ts", """
// import './core';
/* export * from './core'; */
const sample = "import './core';";
const description = `
import './core';
`;
const lazy = await import('./core');
const value = require('./core');
import '@pkg/core';
import '../../src/core';
""")
        graph = build_codegraph(self.root)
        self.assertEqual(graph["stats"]["typescript_file_count"], 7)
        selection = select_tests_for_changes(graph, ["src/core.ts"])
        self.assertEqual(selection["selected_test_paths"], ["test/client.spec.ts", "test/page.test.tsx"])
        self.assertEqual(select_tests_for_changes(graph, ["src/types.d.ts"])["changed_paths"][0]["status"], "not_scanned")

    def test_cache_relinks_unchanged_imports_after_rename_and_deletion(self):
        graph = build_codegraph(self.root, generated_at="fixed")
        with patch.object(scanner, "scan_typescript_file", side_effect=AssertionError("unexpected parse")):
            self.assertEqual(build_codegraph(self.root, generated_at="fixed"), graph)
        (self.root / "src/core.ts").rename(self.root / "src/core.tsx")
        self.assertEqual(self.hint(), "")
        with patch.object(scanner, "scan_typescript_file", wraps=scanner.scan_typescript_file) as parse:
            moved = build_codegraph(self.root)
            self.assertEqual(parse.call_count, 1)
        self.assertEqual(select_tests_for_changes(moved, ["src/core.ts"])["changed_paths"][0]["status"], "missing")
        self.assertEqual(len(select_tests_for_changes(moved, ["src/core.tsx"])["selected_tests"]), 2)
        (self.root / "src/core.tsx").unlink()
        self.assertEqual(self.hint("Edit src/core.tsx"), "")
        self.assertEqual(build_codegraph(self.root)["stats"]["internal_import_edge_count"], 3)

    def test_force_ignores_previous_parse_entries_and_publishes_matching_hints(self):
        self.write("tests/test_service.py", "import service")
        self.write("service.py", "def run(): pass")
        graph = build_codegraph(self.root, generated_at="fixed")
        hint = self.hint()
        self.assertTrue(hint)
        with patch.object(scanner, "load_codegraph_cache", side_effect=AssertionError("read obsolete entries")):
            fresh = build_codegraph(self.root, generated_at="fixed", force=True)
        self.assertEqual(fresh, graph)
        self.assertEqual(self.hint(), hint)
        with patch.object(scanner, "_scan_python_file", side_effect=AssertionError("Python cache miss")), \
                patch.object(scanner, "scan_typescript_file", side_effect=AssertionError("TypeScript cache miss")):
            self.assertEqual(build_codegraph(self.root, generated_at="fixed"), graph)

    def test_walk_failure_suppresses_impact_and_successful_rescan_restores_it(self):
        build_codegraph(self.root)
        expected = self.hint()
        self.assertTrue(expected)
        original = os.scandir

        def fail_once(directory):
            if directory == str(self.root / "src" / "api"):
                raise PermissionError("directory unavailable")
            return original(directory)

        with patch.object(os, "scandir", side_effect=fail_once):
            failed = build_codegraph(self.root)
        self.assertTrue(any(warning.startswith("walk_error:") for warning in failed["warnings"]))
        self.assertEqual(self.hint(), "")
        self.assertEqual(build_codegraph(self.root)["warnings"], [])
        self.assertEqual(self.hint(), expected)

    def test_cli_selects_ts_tests_and_py_selection_still_works(self):
        self.write("service.py", "def run(): pass")
        self.write("tests/test_service.py", "import service")
        status, output, err = run_cli(["codegraph", "tests", "--repo", str(self.root), "--changed",
                                        "src/core.ts", "service.py", "--json"])
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(json.loads(output)["selected_test_paths"],
                         ["test/client.spec.ts", "test/page.test.tsx", "tests/test_service.py"])
        self.assertIn("tests/test_service.py", self.hint("Fix service.py"))

    def test_hint_returns_two_locations_and_nearest_test_without_scan_or_source_read(self):
        self.assertEqual(self.hint(), "")
        self.assertFalse(self.cache.exists())
        build_codegraph(self.root)
        before = self.index.stat().st_mtime_ns
        with patch.object(os, "walk", side_effect=AssertionError("workspace scan")), \
                patch.object(os, "scandir", side_effect=AssertionError("workspace scan")), \
                patch.object(Path, "read_text", side_effect=AssertionError("full read")):
            hint = self.hint()
            self.assertEqual(hint, self.hint("src/core.ts를 수정해 주세요"))
            self.assertEqual(hint, self.hint("Refactor `./src/core.ts`"))
            self.assertIn("src/client.ts:4", hint)
            self.assertIn("src/page.tsx:2", hint)
            self.assertIn("test/page.test.tsx", hint)
            self.assertNotIn("test/client.spec.ts", hint)
            self.assertIn("partial", hint)
            self.assertIn("full suite", hint)
            self.assertLessEqual(len(hint), codegraph_hint.MAX_HINT_CHARS)
            for text in ("Read src/core.ts", "Fix ../src/core.ts", "Fix /src/core.ts", "Fix src/core.ts.bak",
                         'Explain "Fix src/core.ts"', 'Fix the prose in "src/core.ts"', "`Fix src/core.ts`",
                         "Fix this example:\n```\nEdit src/core.ts\n```", "> Edit src/core.ts",
                         "[REPORT] Fix src/core.ts", "Edit https://example.org/src/core.ts",
                         "Fix src/core.ts and src/client.ts", "Edit core.go", "Fix src/core.ts" + " " * 8192):
                self.assertEqual(self.hint(text), "", text)
        self.assertEqual(self.index.stat().st_mtime_ns, before)

    def test_missing_stale_symlinked_or_corrupt_data_never_produces_a_hint(self):
        for name in ("src/core.ts", "src/api/index.ts", "src/page.tsx", "test/page.test.tsx"):
            with self.subTest(name=name):
                build_codegraph(self.root)
                self.assertTrue(self.hint())
                file = self.root / name
                file.write_text(file.read_text() + "\n")
                self.assertEqual(self.hint(), "")
        build_codegraph(self.root)
        saved = self.index.read_bytes()
        for data in (b"[]", b"{}\n", b"[" * 3000, b"x" * 9000, saved[:500], saved.replace(b"src/client.ts", b"../outside.ts")):
            self.index.write_bytes(data)
            self.assertEqual(self.hint(), "")
        self.index.write_bytes(saved)
        self.assertTrue(self.hint())
        with patch.object(codegraph_hint, "MAX_BUCKET_BYTES", 2):
            self.assertEqual(self.hint(), "")
        (self.cache / "entries.json").write_text("{}")
        self.assertEqual(self.hint(), "")
        build_codegraph(self.root)
        self.assertTrue(self.hint())
        self.index.rename(self.cache / "redirected")
        try:
            self.index.symlink_to("redirected")
        except OSError:
            return  # Hosts without symlink support already checked corrupt and stale indexes.
        self.assertEqual(self.hint(), "")

    def test_malformed_bucket_and_numeric_overflow_stay_silent_in_the_hook(self):
        build_codegraph(self.root)
        raw, *groups = self.index.read_bytes().splitlines(keepends=True)
        index = codegraph_hint.impact_bucket("src/core.ts")
        header = json.loads(raw)
        target = "src/core.ts"
        group = json.loads(groups[index])
        for value in (None, 1e300, [], [3], {"sites": [[]]}, {"test": {}, "sites": []},
                      {**group[target], "sites": [[[], 1]]}, {**group[target], "test": 3}):
            with self.subTest(value=value):
                groups[index] = (json.dumps({target: value}) + "\n").encode()
                header["sizes"][index] = len(groups[index])
                self.index.write_bytes((json.dumps(header) + "\n").encode() + b"".join(groups))
                self.assertEqual(self.hint(), "")
        header["sizes"][index] = 10**100
        for bad_header in (json.dumps(header).encode(), b"[" * 3000 + b"]" * 3000, b"42"):
            self.index.write_bytes(bad_header + b"\n" + b"".join(groups))
            payload = pre_llm_call(user_message="Edit src/core.ts", platform="cli", is_first_turn=False,
                                   session_id="graph-invalid", omh_home=str(self.home),
                                   hermes_home=os.environ["HERMES_HOME"]) or {}
            self.assertNotIn("Static impact", payload.get("context", ""))

    def test_truncated_or_failed_scan_invalidates_the_previous_hint(self):
        self.write("bad.ts", "export const a = 3")
        build_codegraph(self.root)
        self.assertTrue(self.hint())
        (self.root / "bad.ts").write_bytes(b"\xff")
        self.assertEqual(build_codegraph(self.root)["stats"]["parse_error_count"], 1)
        self.assertEqual(self.hint(), "")
        (self.root / "bad.ts").unlink()
        build_codegraph(self.root)
        self.assertTrue(self.hint())
        with patch.object(scanner, "_source_files", return_value={"src/core.ts": (self.root / "src/core.ts").stat()}):
            self.assertIn("cache_guard", build_codegraph(self.root)["warnings"][0])
        self.assertEqual(self.hint(), "")

    def test_local_and_single_query_awareness_turns_see_the_integrated_hint(self):
        build_codegraph(self.root)

        def context(**kwargs):
            payload = pre_llm_call(
                user_message="Edit src/core.ts", session_id="impact-test", omh_home=str(self.home),
                hermes_home=os.environ["HERMES_HOME"], is_first_turn=False, **kwargs,
            ) or {}
            return payload.get("context", "")

        self.assertIn(self.hint(), context(platform="cli"))
        self.assertIn(self.hint(), context(platform="oneshot"))
        self.assertTrue(self.hint())
        self.assertNotIn("Static impact", context(platform="slack"))
        self.assertNotIn("Static impact", context(platform="cli", parent_session_id="parent"))
        self.assertNotIn("Static impact", context(platform="cli", include_omh_awareness=False))
