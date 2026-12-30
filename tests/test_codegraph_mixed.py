"""Offline, mixed repositories and the publication boundary of the parse cache."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _cli_harness import run_cli
from omh.codegraph import build_codegraph, scanner, select_tests_for_changes
from omh.codegraph.cache import codegraph_cache_dir


class MixedGraphTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root, self.home = tmp / "repo", tmp / "home"
        self.root.mkdir()
        self.enterContext(patch.dict(os.environ, {"OMH_HOME": str(self.home), "HERMES_HOME": str(tmp / "hermes")}))
        self.cache = codegraph_cache_dir(self.root)

    def test_python_encoding_and_parser_errors_are_local(self):
        (self.root / "legacy.py").write_bytes(b"# coding: latin-1\ndef ol\xe9(): pass\n")
        self.write("noisy.py", "value = 1")
        parse = scanner.ast.parse

        def limited(data, *, filename):
            if filename == "noisy.py":
                raise RecursionError("nesting limit")
            return parse(data, filename=filename)

        with patch.object(scanner.ast, "parse", limited):
            result = build_codegraph(self.root, use_cache=False)
        by_path = {row["path"]: row for row in result["files"]}
        self.assertIn("legacy.olé", by_path["legacy.py"]["defines"])
        self.assertIn("RecursionError", by_path["noisy.py"]["parse_error"])
        self.assertEqual(result["stats"]["parse_error_count"], 1)

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_mixed_cli_links_modules_and_only_reparses_the_edit(self):
        for name, source in {
            "entry.py": "def start(): pass",
            "web/app.ts": "import {api} from './api.js'; export interface Entry {}",
            "web/api.js": "export function api() { const hidden = 1; }",
            "web/page.jsx": "export {api} from './api'; export class View {}",
            "web/index.mjs": "import './page.jsx'; export let version = 1;",
            "web/load.cjs": "const page = require('./index.mjs'); exports.load = page;",
            "web/api.spec.js": "import './api.js';",
            "rust/src/lib.rs": "pub mod service; pub mod util; pub trait Task { fn hidden(); }",
            "rust/src/service/mod.rs": "use crate::util::Job; mod data; pub async fn run() {}",
            "rust/src/service/data.rs": "use super::run; pub enum State { Ok }",
            "rust/src/util.rs": "pub(crate) struct Job;",
            "backend/go.mod": "module example.org/backend\n",
            "backend/cmd/app.go": 'package main\nimport (\n alias "example.org/backend/core"\n "fmt"\n)\nfunc main() {}',
            "backend/core/lib.go": "package core\ntype API interface {}\ntype Client struct {}\nfunc (c *Client) Run() {}",
            "backend/core/lib_test.go": "package core\nfunc TestClient() {}",
        }.items():
            self.write(name, source)
        status, out, err = run_cli(["codegraph", "build", "--repo", str(self.root), "--json"])
        self.assertEqual(status, 0, err)
        graph = json.loads(out)
        self.assertEqual(graph["schema_version"], "omh_codegraph/v1")
        counts = {"python": 1, "typescript": 1, "javascript": 5, "rust": 4, "go": 3}
        self.assertEqual({r["kind"] for r in graph["files"]}, set(counts))
        for lang, count in counts.items():
            self.assertEqual(graph["stats"][lang + "_file_count"], count)
        names = {s["name"] for s in graph["symbols"]}
        self.assertTrue({"start", "Entry", "api", "View", "load", "version", "Task", "run", "State", "Job",
                         "main", "API", "Client", "Run"} <= names, names)
        self.assertNotIn("hidden", names)
        links = {(e["from"], e["to"]) for e in graph["edges"] if e["kind"] == "imports_internal"}
        self.assertEqual(links, {
            ("web/app.ts", "web/api.js"), ("web/page.jsx", "web/api.js"), ("web/index.mjs", "web/page.jsx"),
            ("web/load.cjs", "web/index.mjs"), ("web/api.spec.js", "web/api.js"),
            ("rust/src/lib.rs", "rust/src/service/mod.rs"), ("rust/src/lib.rs", "rust/src/util.rs"),
            ("rust/src/service/mod.rs", "rust/src/util.rs"), ("rust/src/service/mod.rs", "rust/src/service/data.rs"),
            ("rust/src/service/data.rs", "rust/src/service/mod.rs"), ("backend/cmd/app.go", "backend/core/lib.go"),
        })
        self.assertEqual(select_tests_for_changes(graph, ["web/api.js"])["selected_test_paths"], ["web/api.spec.js"])
        self.assertFalse((self.root / ".omh").exists())
        self.write("rust/src/util.rs", "pub struct Updated;")
        with patch.object(scanner, "_scan_python_file", side_effect=AssertionError), \
                patch.object(scanner, "scan_typescript_file", side_effect=AssertionError), \
                patch.object(scanner, "scan_native_file", wraps=scanner.scan_native_file) as scan:
            edited = build_codegraph(self.root, generated_at="fixed")
            self.assertEqual([call.kwargs["rel_path"] for call in scan.call_args_list], ["rust/src/util.rs"])
        self.assertEqual(edited, build_codegraph(self.root, generated_at="fixed", use_cache=False))
        self.write("backend/go.mod", "module another.example/test\n")
        self.assertEqual(build_codegraph(self.root)["stats"]["internal_import_edge_count"], len(links) - 1)

    def test_comments_literals_nested_declarations_and_external_packages(self):
        self.write("lib.rs", '/* fn bogus(){} */ pub fn ok() { fn private() {} }\nconst S: &str = "mod fake;";')
        self.write("src.go", 'package app\nvar text = `\nfunc bogus() {}\n`\n// import "./lib"\nfunc Good() {}')
        self.write("app.js", "// const bogus = 1\nfunction run(){ function nested(){} } import('lazy');")
        graph = build_codegraph(self.root)
        self.assertEqual({s["name"] for s in graph["symbols"]}, {"ok", "S", "text", "Good", "run"})
        self.assertFalse(any(f["imports"] for f in graph["files"]))

    def test_explicit_home_private_cache_and_guard_by_symbols_instead_of_file_count(self):
        local = self.home.parent / "explicit"
        self.write("main.rs", "pub fn start() {}\n" * 10)
        self.write("lib.go", "package lib\nfunc Lib() {}")
        args = ["--omh-home", str(local), "codegraph", "build", "--repo", str(self.root), "--json"]
        status, _, err = run_cli(args)
        self.assertEqual(status, 0, err)
        cache = codegraph_cache_dir(self.root, omh_home=local)
        self.assertTrue((cache / "entries.json").is_file())
        self.assertFalse(self.cache.exists())
        if os.name == "posix":
            for file in cache.iterdir():
                self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        before = (cache / "entries.json").read_bytes()
        self.write("main.rs", "// temporary")
        status, out, err = run_cli(args)
        self.assertIn("cache_guard:", out)
        self.assertEqual((cache / "entries.json").read_bytes(), before)
        status, out, err = run_cli([*args, "--force"])
        self.assertNotIn("cache_guard:", out)
        self.assertNotEqual((cache / "entries.json").read_bytes(), before)

    def test_unreadable_files_keep_cache_and_exactly_eighty_percent_is_allowed(self):
        for i in range(5):
            self.write(f"fn{i}.go", f"package lib\nfunc F{i}() {{}}")
        build_codegraph(self.root)
        cache_file = self.cache / "entries.json"
        before = cache_file.read_bytes()
        with patch.object(scanner, "_source_files", return_value={f"fn{i}.go": PermissionError() for i in range(5)}):
            graph = build_codegraph(self.root)
        self.assertTrue(any(w.startswith("cache_guard:") for w in graph["warnings"]))
        self.assertEqual(before, cache_file.read_bytes())
        for i in range(4):
            (self.root / f"fn{i}.go").unlink()
        self.assertEqual(build_codegraph(self.root)["warnings"], [])
        self.assertEqual(list(json.loads(cache_file.read_bytes())["entries"]), ["fn4.go"])

    def test_warm_edit_does_not_resolve_missing_manifests(self):
        self.write("nested/lib.go", "package lib")
        self.write("entry.py", "def before(): pass")
        build_codegraph(self.root)
        self.write("entry.py", "def after(): pass")
        resolve = Path.resolve
        checked = []

        def track(path, *args, **kwargs):
            if path.name in {".gitignore", "go.mod"}:
                checked.append(path)
            return resolve(path, *args, **kwargs)

        with patch.object(Path, "resolve", track):
            graph = build_codegraph(self.root)
        self.assertEqual(graph["warnings"], [])
        self.assertEqual(graph["files"][0]["defines"], ["entry.after"])
        self.assertEqual(checked, [])

    def test_literal_ignores_obey_later_globs_directory_scope_and_nested_overrides(self):
        self.write(".gitignore", "*.py\n!keep.py\nkeep.py/\nold.ts\n!o?d.ts\n!keep.js\n[ak]*.js\n"
                   "blocked.rs\n!sub/**/blocked.rs\n/sub/exact.go\n")
        self.write("sub/.gitignore", "keep.py\n!keep.js\nblocked.rs\n!/deep/blocked.rs\n")
        for name in ("keep.py", "foo.py", "lib/keep.py/member.ts", "lib/old.ts", "keep.js", "blocked.rs",
                     "sub/keep.py", "sub/keep.js", "sub/blocked.rs", "sub/deep/blocked.rs", "sub/exact.go",
                     "sub/deep/exact.go"):
            self.write(name, "")
        graph = build_codegraph(self.root)
        self.assertEqual([f["path"] for f in graph["files"]], [
            "keep.py", "lib/old.ts", "sub/deep/blocked.rs", "sub/deep/exact.go", "sub/keep.js",
        ])
        self.write("sub/.gitignore", "old.ts\n")
        graph = build_codegraph(self.root)
        self.assertEqual([f["path"] for f in graph["files"]], [
            "keep.py", "lib/old.ts", "sub/blocked.rs", "sub/deep/blocked.rs", "sub/deep/exact.go", "sub/keep.py",
        ])

    def test_nested_ignores_binary_secrets_and_size_limit(self):
        self.write(".gitignore", "/out/\n**/scratch/*.js\n*.local.py\n!keep.local.py\n")
        self.write("sub/.gitignore", "ignored.rs\n")
        for item in ("out/app.go", "pkg/scratch/file.js", "foo.local.py", "sub/ignored.rs", "target/main.rs",
                     "vendor/pkg/a.go", ".env.local.ts", "credentials.js", "private_key.py", "secrets/a.go",
                     "token.key.ts", "node_modules/react/index.js"):
            self.write(item, "")
        self.write("huge.go", " " * (512 * 1024 + 1))
        self.write("binary.py", "\x00binary")
        self.write("keep.local.py", "")
        self.write("sub/out/keep.go", "")
        graph = build_codegraph(self.root)
        self.assertEqual([f["path"] for f in graph["files"]], ["keep.local.py", "sub/out/keep.go"])
        self.assertEqual(graph["warnings"], [])

    @unittest.skipUnless(os.name == "posix", "POSIX symlink fixture")
    def test_cache_directory_links_cannot_redirect_any_publication(self):
        self.write("app.js", "export const a = 1;")
        self.cache.parent.mkdir(parents=True)
        outside = self.home.parent / "outside"
        outside.mkdir()
        self.cache.symlink_to(outside, target_is_directory=True)
        graph = build_codegraph(self.root)
        self.assertEqual(graph["stats"]["parsed_file_count"], 1)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertTrue(graph["warnings"])

    def test_external_go_imports_and_rust_crate_roots_do_not_cross_projects(self):
        self.write("go.mod", "module example.org/app\n")
        self.write("fmt/impl.go", "package fmt")
        self.write("cmd/main.go", 'package main\nimport "fmt"\nimport "../fmt"')
        self.write("src/lib.rs", "pub mod helper;")
        self.write("src/helper.rs", "pub fn run() {}")
        self.write("other/src/lib.rs", "use crate::helper::run;")
        self.write("other/src.rs", "pub fn nope() {}")
        self.write("web/entry.ts", "import './binary.js';")
        self.write("web/binary.js", "\0")
        graph = build_codegraph(self.root)
        links = [(e["from"], e["to"]) for e in graph["edges"] if e["kind"] == "imports_internal"]
        self.assertEqual(links, [("cmd/main.go", "fmt/impl.go"), ("src/lib.rs", "src/helper.rs")])
        self.write("cmd/main.go", 'package main\nimport "fmt"')
        self.assertEqual(build_codegraph(self.root)["stats"]["internal_import_edge_count"], 1)

    def test_cache_rejects_cross_file_symbol_and_changed_layout_cannot_disable_guard(self):
        self.write("api.py", "def api(): pass")
        graph = build_codegraph(self.root, generated_at="fixed")
        path = self.cache / "entries.json"
        record = json.loads(path.read_bytes())
        record["entries"]["api.py"]["symbols"][0]["path"] = "other.py"
        path.write_bytes(json.dumps(record).encode())
        self.assertEqual(build_codegraph(self.root, generated_at="fixed"), graph)
        before = path.read_bytes()
        self.write("pyproject.toml", '[tool.setuptools.package-dir]\n"pkg" = "src"')
        (self.root / "api.py").unlink()
        self.assertIn("cache_guard:", str(build_codegraph(self.root)["warnings"]))
        self.assertEqual(path.read_bytes(), before)

    def test_guard_also_preserves_explicit_project_artifact(self):
        module = self.write("api.js", "export function hello() {}")
        args = ["codegraph", "build", "--repo", str(self.root), "--write", "--json"]
        self.assertEqual(run_cli(args)[0], 0)
        artifact = self.root / ".omh/codegraph/codegraph.json"
        before = artifact.read_bytes()
        module.unlink()
        status, output, _ = run_cli(args)
        self.assertNotIn("artifact_path", json.loads(output))
        self.assertEqual(status, 0)
        self.assertEqual(artifact.read_bytes(), before)
        self.assertEqual(run_cli([*args, "--force"])[0], 0)
        self.assertEqual(json.loads(artifact.read_bytes())["files"], [])

    @unittest.skipUnless(os.name == "posix", "POSIX symlink fixture")
    def test_explicit_artifact_refuses_redirected_store(self):
        self.write("entry.py", "")
        outside = self.root.parent / "outside"
        outside.mkdir()
        (self.root / ".omh").symlink_to(outside, target_is_directory=True)
        status, _, err = run_cli(["codegraph", "build", "--repo", str(self.root), "--write"])
        self.assertNotEqual(status, 0)
        self.assertNotIn("Traceback", err)
        self.assertEqual(list(outside.iterdir()), [])
