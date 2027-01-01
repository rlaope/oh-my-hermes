"""How TypeScript, JavaScript, Python, Go and Rust files of one repository find each other."""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from omh.codegraph import build_codegraph, scanner, select_tests_for_changes, summarize_codegraph
from omh.plugin_bundle.omh import runtime_paths
from omh.plugin_bundle.omh.codegraph_hint import pre_edit_hint


class _GraphCase(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root, self.home = tmp / "repo", tmp / "home"
        (self.root / ".git").mkdir(parents=True)

    def write(self, files):
        for name, content in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")

    def build(self, files=None):
        self.write(files or {})
        graph = build_codegraph(self.root, omh_home=self.home, generated_at="fixed")
        # What an edit refreshed must equal what a scan from nothing finds.
        self.assertEqual(graph, build_codegraph(self.root, use_cache=False, generated_at="fixed"))
        return graph

    def links(self, files=None):
        return {(e["from"], e["to"]) for e in self.build(files)["edges"] if e["kind"] == "imports_internal"}

    def symbols(self, name, source):
        self.write({name: source})
        graph = build_codegraph(self.root, use_cache=False)
        self.assertEqual(graph["warnings"], [])
        return [(s["qualified_name"].partition(":")[2], s["kind"], s["line"])
                for s in graph["symbols"] if s["path"] == name]


class WebTests(_GraphCase):
    def test_tsconfig_aliases_through_extends_references_comments_and_base_url(self):
        links = self.links({
            "web/tsconfig.json": '{\n  // the editor reads this one\n  "files": [],\n'
                                 '  "references": [{"path": "./tsconfig.app.json"},],\n}',
            "web/tsconfig.app.json": '{"compilerOptions": {"baseUrl": ".", "paths": {"@/*": ["./src/*"], "@/ui/*": '
                                     '["./kit/*", "./src/ui/*"], "~env": ["src/env.ts"]}} /* end */}',
            "web/src/page.tsx": 'import {Button} from "@/ui/button";\nimport {cn} from "@/lib/cn";\nimport "~env";\n'
                                'import {load} from "src/lib/load";\nimport React from "react";\n',
            "web/src/ui/button.tsx": "export function Button() {}\n",
            "web/src/lib/cn.ts": "export const cn = 1;\n",
            "web/src/lib/load.ts": "export const load = 1;\n",
            "web/src/env.ts": "export {};\n",
            "admin/tsconfig.json": '{"extends": "../base.json"}',
            "base.json": '{"compilerOptions": {"paths": {"@shared/*": ["./shared/*"]}}}',
            "admin/main.ts": 'import {a} from "@shared/a";\nimport {cn} from "@/lib/cn";\n',
            "shared/a/index.ts": "export const a = 1;\n",
        })
        self.assertEqual(links, {
            ("web/src/page.tsx", "web/src/ui/button.tsx"), ("web/src/page.tsx", "web/src/lib/cn.ts"),
            ("web/src/page.tsx", "web/src/env.ts"), ("web/src/page.tsx", "web/src/lib/load.ts"),
            ("admin/main.ts", "shared/a/index.ts"),
        })

    def test_packages_of_the_repository_lead_to_their_source(self):
        links = self.links({
            "packages/core/package.json": '{"name": "@shop/core", "exports": {".": {"types": "./dist/index.d.ts", '
                                          '"default": "./dist/index.js"}, "./tax/*": "./dist/tax/*.js"}}',
            "packages/core/src/index.ts": "export const total = 1;\n",
            "packages/core/src/tax/eu.ts": "export const rate = 1;\n",
            "packages/ui/package.json": '{"name": "ui", "main": "dist/ui.js", "imports": {"#theme": "./src/theme.ts"}}',
            "packages/ui/src/index.tsx": 'import {theme} from "#theme";\n',
            "packages/ui/src/theme.ts": "export const theme = 1;\n",
            "packages/hooks/package.json": '{"name": "hooks", "source": "lib/main.js"}',
            "packages/hooks/lib/main.js": "export const use = 1;\n",
            # Two fixtures share a name: a guess, so neither is linked.
            "test/a/package.json": '{"name": "twin", "main": "index.js"}', "test/a/index.js": "",
            "test/b/package.json": '{"name": "twin", "main": "index.js"}', "test/b/index.js": "",
            "app/main.ts": 'import {total} from "@shop/core";\nimport {rate} from "@shop/core/tax/eu";\n'
                           'import {Ui} from "ui";\nimport "hooks";\nimport "twin";\nimport "ui/missing";\n',
        })
        self.assertEqual(links, {
            ("app/main.ts", "packages/core/src/index.ts"), ("app/main.ts", "packages/core/src/tax/eu.ts"),
            ("app/main.ts", "packages/ui/src/index.tsx"), ("app/main.ts", "packages/hooks/lib/main.js"),
            ("packages/ui/src/index.tsx", "packages/ui/src/theme.ts"),
        })

    def test_a_package_that_ignores_its_manifest_is_still_known(self):
        self.assertEqual(self.links({
            "lib/.gitignore": "package.json\n", "lib/package.json": '{"name": "zed"}', "lib/src/index.ts": "export {};\n",
            "app.ts": 'import "zed";\n',
        }), {("app.ts", "lib/src/index.ts")})

    def test_require_anywhere_in_javascript_and_odd_module_paths(self):
        links = self.links({
            "index.js": "module.exports = require('./lib/express');\n",
            "lib/express.js": "function lazy() { return require('./view') }\nobj.require('./not');\n",
            "lib/view.js": "", "lib/not.js": "",
            "test/app.js": "var express = require('..')\n  , {View} = require('../lib/view');\nexpress();\n",
            "app/[slug]/page.ts": "import {x} from '../(group)/x?raw';\n",
            "app/(group)/x.ts": "export const x = 1;\n",
            "old.cts": "import view = require('./lib/view');\n",
        })
        self.assertEqual(links, {
            ("index.js", "lib/express.js"), ("lib/express.js", "lib/view.js"), ("test/app.js", "index.js"),
            ("test/app.js", "lib/view.js"), ("app/[slug]/page.ts", "app/(group)/x.ts"), ("old.cts", "lib/view.js"),
        })
        self.assertEqual(select_tests_for_changes(self.build(), ["lib/view.js"])["selected_test_paths"], ["test/app.js"])

    def test_declarations_after_text_that_looks_like_code(self):
        self.assertEqual(self.symbols("page.tsx", (
            "const quote = /['\"`{]/g, slash = a / b / c;\n"
            "const text = `a ${items.map(i => `${i} {`)} } class No {}`;\n"
            "export const Bar = <T, R = T,>(value: T) => value;\n"
            "const Icon = () => <p title=\"it's {\">Don't {name} <b>class No {'{'}</b></p>;\n"
            "const sizes = {small: 1} as const\n"
            "export type Pair<T = {a: 1}> = [T, T]\n"
            "declare const given: Map<string, number>, other: string;\n"
            "const seen = new Map<string, {count: number}>();\n"
            "const {a, b: [c], d = {e: 1}, ...rest} = props;\n"
            "const enum Mode { On }\n"
            "export default async function load() { function hidden() {} }\n"
            "export abstract class Cart<T> extends Base<{a: 1}> {\n"
            "  static readonly #limit = 3; count = add(1);\n"
            "  constructor(private x: number) { super() }\n"
            "  @memo() private async *total<T>(a = {b: 1}): Promise<void> { inner(1) }\n"
            "  get size() { return 1 }\n"
            "  onClick = async (event: Event): Promise<void> => {};\n"
            "  #secret() {}\n"
            "}\n"
            "Cart.Row = function Row() {};\n"
            "namespace Shop.Inner {}\n"
        )), [
            ("quote", "const", 1), ("slash", "const", 1), ("text", "const", 2), ("Bar", "const", 3), ("Icon", "const", 4),
            ("sizes", "const", 5), ("Pair", "type", 6), ("given", "const", 7), ("other", "const", 7), ("seen", "const", 8),
            ("a", "const", 9), ("c", "const", 9), ("d", "const", 9), ("rest", "const", 9), ("Mode", "enum", 10),
            ("load", "function", 11), ("Cart", "class", 12), ("Cart.total", "method", 15), ("Cart.size", "method", 16),
            ("Cart.onClick", "method", 17), ("Cart.secret", "method", 18), ("Row", "function", 20),
            ("Shop", "namespace", 21),
        ])

    def test_commonjs_exports_and_unfinished_source(self):
        self.assertEqual(self.symbols("lib.cjs", (
            "#!/usr/bin/env node's\nexports.load = 1;\nmodule.exports.save = () => {};\nmodule.exports = {};\n"
            "app.listen = function () {};\napp.count = 3;\n"
        )), [("load", "export", 2), ("save", "export", 3), ("listen", "function", 5)])
        for source in ("import {", "import", "export", "const {a", "class", "`${", "<", "<a", "</", "class A { b(", "require("):
            with self.subTest(source=source):
                self.assertIsInstance(self.symbols("broken.jsx", source), list)


class PythonTests(_GraphCase):
    def test_imports_resolve_from_the_nearest_likely_root(self):
        links = self.links({
            "backend/pyproject.toml": "", "backend/app/__init__.py": "", "backend/app/models.py": "",
            "backend/app/types.py": "", "backend/app/api/routes.py": "from app.models import User\nimport types, json\n",
            "backend/tests/test_api.py": "from app import models\nfrom tests.helpers import make\n",
            "backend/tests/helpers.py": "",
            "packages/shop-core/setup.cfg": "", "packages/shop-core/src/shop_core/__init__.py": "",
            "packages/shop-core/src/shop_core/tax.py": "from . import __init__\n",
            "packages/shop-web/shop_web/__init__.py": "import shop_core.tax\n",
            "tests/helpers.py": "", "tests/test_all.py": "import shop_web\nfrom tests.helpers import make\n",
            # A script sees the files beside it. Nobody else does.
            "tools/run.py": "import report\n", "tools/report.py": "", "other/run.py": "import report\n",
        })
        self.assertEqual(links, {
            ("backend/app/api/routes.py", "backend/app/models.py"),
            ("backend/tests/test_api.py", "backend/app/__init__.py"), ("backend/tests/test_api.py", "backend/app/models.py"),
            ("backend/tests/test_api.py", "backend/tests/helpers.py"),
            ("packages/shop-core/src/shop_core/tax.py", "packages/shop-core/src/shop_core/__init__.py"),
            ("packages/shop-web/shop_web/__init__.py", "packages/shop-core/src/shop_core/tax.py"),
            ("tests/test_all.py", "packages/shop-web/shop_web/__init__.py"), ("tests/test_all.py", "tests/helpers.py"),
            ("tools/run.py", "tools/report.py"),
        })

    def test_two_equally_near_modules_are_a_guess(self):
        files = {f"{name}/pyproject.toml": "" for name in ("a", "b")}
        files.update({f"{name}/core/__init__.py": "" for name in ("a", "b")})
        self.assertEqual(self.links({**files, "main.py": "import core\n", "a/main.py": "import core\n"}),
                         {("a/main.py", "a/core/__init__.py")})

    def test_a_parser_that_runs_out_of_memory_costs_one_file(self):
        self.write({"deep.py": "x = 1\n", "ok.py": "def ok(): pass\n"})
        parse = scanner.ast.parse

        def limited(data, *, filename):
            if filename == "deep.py":
                raise MemoryError("parser stack")
            return parse(data, filename=filename)

        with patch.object(scanner.ast, "parse", limited):
            graph = build_codegraph(self.root, use_cache=False)
        self.assertEqual([s["name"] for s in graph["symbols"]], ["ok"])
        self.assertIn("MemoryError", graph["warnings"][0])


class GoTests(_GraphCase):
    def test_a_name_leads_to_the_file_that_declares_it(self):
        links = self.links({
            "go.mod": "module example.org/shop\n",
            "cart/cart.go": "package cart\n\ntype Cart struct {\n\tPrice int\n\tTax\n}\n\nfunc New() *Cart { return &Cart{Price: 1} }\n"
                            "func init() {}\n",
            "cart/price.go": "package cart\n\nfunc Price() int { return limit }\nfunc init() {}\n",
            "cart/tax.go": "package cart\n\ntype Tax struct{}\n\nconst (\n\tlimit = iota\n\tother\n)\n",
            "cart/cart_test.go": "package cart\n\nfunc TestNew(t *testing.T) { New(); helper() }\n",
            "cart/help_test.go": "package cart\n\nfunc helper() {}\n",
            "cart/out_test.go": "package cart_test\n\nimport \"example.org/shop/cart\"\n\nfunc TestPrice() { cart.Price() }\n",
            "cmd/main.go": "package main\n\nimport (\n\tbasket \"example.org/shop/cart\"\n\t_ \"example.org/shop/db\"\n)\n\n"
                           "func main() {\n\tPrice := 1\n\tbasket.New()\n\tuse(Price)\n}\n",
            "db/db.go": "package db\n\nfunc init() {}\n", "db/query.go": "package db\n\nfunc Query() {}\n",
        })
        self.assertEqual(links, {
            ("cart/cart.go", "cart/tax.go"), ("cart/price.go", "cart/tax.go"), ("cart/cart_test.go", "cart/cart.go"),
            ("cart/cart_test.go", "cart/help_test.go"), ("cart/out_test.go", "cart/price.go"),
            ("cmd/main.go", "cart/cart.go"), ("cmd/main.go", "db/db.go"),
        })
        graph = self.build()
        self.assertEqual(select_tests_for_changes(graph, ["cart/tax.go"])["selected_test_paths"],
                         ["cart/cart_test.go", "cart/out_test.go"])
        # The names the linker needs are no part of the published graph.
        self.assertEqual({item["kind"] for file in graph["files"] for item in file["imports"]}, {"import"})

    def test_grouped_declarations_methods_and_function_types(self):
        self.assertEqual(self.symbols("lib.go", (
            "package lib\n\nconst (\n\tA, B = 1, 2\n\tC\n)\n\nvar (\n\tone = map[string]int{\n\t\t\"x\": 1,\n\t}\n\ttwo func(a int) error\n)\n\n"
            "type (\n\tShape interface{ Area() int }\n\tList[T any] struct{ next *List[T] }\n)\n\n"
            "func (l *List[T]) Len() int { return 0 }\n\nfunc Run(f func() error) (err error) { var hidden int; return f() }\n\nvar _ Shape = nil\n"
        )), [("A", "const", 4), ("B", "const", 4), ("C", "const", 5), ("one", "var", 9), ("two", "var", 12),
             ("Shape", "interface", 16), ("List", "struct", 17), ("Len", "method", 20), ("Run", "function", 22)])


class RustTests(_GraphCase):
    def test_paths_through_groups_reexports_globs_and_crates(self):
        links = self.links({
            "Cargo.toml": '[workspace]\nmembers = ["*"]\n',
            "shop-core/Cargo.toml": '[package]\nname = "shop-core"\n',
            "shop-core/src/lib.rs": "mod cart;\npub mod tax;\n#[macro_use]\nmod macros;\npub use cart::{Cart, item::*};\n",
            "shop-core/src/cart.rs": "pub mod item;\nuse crate::tax::{self, rate};\npub struct Cart;\n"
                                     "fn total() -> u32 { check!(1); tax::rate() }\n",
            "shop-core/src/cart/item.rs": "pub struct Item;\n",
            "shop-core/src/tax.rs": "pub fn rate() -> u32 { 1 }\n\n#[cfg(test)]\nmod tests;\n",
            "shop-core/src/tax/tests.rs": "use super::*;\n#[test]\nfn works() { rate(); }\n",
            "shop-core/src/macros.rs": "macro_rules! check { ($x:expr) => { $x } }\n",
            "shop-core/tests/cart.rs": "use shop_core::Cart;\nfn run() { let _: shop_core::Item; }\n",
            "app/Cargo.toml": '[package]\nname = "app"\n[dependencies]\ncore2 = {package = "shop-core", path = "../shop-core"}\n',
            "app/src/main.rs": "fn main() { core2::tax::rate(); std::process::exit(0); }\n",
        })
        self.assertEqual(links, {
            ("shop-core/src/lib.rs", "shop-core/src/cart.rs"), ("shop-core/src/lib.rs", "shop-core/src/tax.rs"),
            ("shop-core/src/lib.rs", "shop-core/src/macros.rs"), ("shop-core/src/lib.rs", "shop-core/src/cart/item.rs"),
            ("shop-core/src/cart.rs", "shop-core/src/cart/item.rs"), ("shop-core/src/cart.rs", "shop-core/src/tax.rs"),
            ("shop-core/src/cart.rs", "shop-core/src/macros.rs"), ("shop-core/src/tax.rs", "shop-core/src/tax/tests.rs"),
            ("shop-core/src/tax/tests.rs", "shop-core/src/tax.rs"), ("shop-core/tests/cart.rs", "shop-core/src/lib.rs"),
            ("shop-core/tests/cart.rs", "shop-core/src/cart.rs"), ("shop-core/tests/cart.rs", "shop-core/src/cart/item.rs"),
            ("app/src/main.rs", "shop-core/src/tax.rs"),
        })
        self.assertEqual(select_tests_for_changes(self.build(), ["shop-core/src/tax.rs"])["selected_test_paths"],
                         ["shop-core/src/tax/tests.rs", "shop-core/tests/cart.rs"])

    def test_a_module_for_each_system_and_modules_that_import_each_other(self):
        links = self.links({
            "src/lib.rs": '#[cfg(unix)]\n#[path = "unix_impl.rs"]\nmod sys;\n#[cfg(windows)]\n#[path = "win_impl.rs"]\nmod sys;\n'
                          "mod a;\nmod b;\nfn go() { sys::open(); a::Missing; }\n",
            "src/unix_impl.rs": "pub fn open() {}\n", "src/win_impl.rs": "pub fn open() {}\n",
            "src/a.rs": "pub use crate::b::*;\nfn f() { Nowhere::new(); }\n", "src/b.rs": "pub use crate::a::*;\npub struct B;\n",
        })
        self.assertEqual(links, {
            ("src/lib.rs", "src/unix_impl.rs"), ("src/lib.rs", "src/win_impl.rs"), ("src/lib.rs", "src/a.rs"),
            ("src/lib.rs", "src/b.rs"), ("src/a.rs", "src/b.rs"), ("src/b.rs", "src/a.rs"),
        })

    def test_methods_inline_modules_and_items_inside_macros(self):
        self.assertEqual(self.symbols("lib.rs", (
            "/* outer /* fn no() {} */ fn no() {} */\n"
            "const TEXT: &str = r#\"fn no() { \"quoted\" }\"#;\n"
            "pub struct List<T = u8>(Vec<T>);\n"
            "impl<T: Into<Vec<u8>>> From<T> for List<T> where T: Sized { fn from(x: T) -> Self { fn no() {} } }\n"
            "pub trait Shape { fn area(&self) -> u32; fn twice(&self) -> u32 { 2 } }\n"
            "cfg_io! {\n    pub(crate) fn read<'a>(x: &'a str) -> char { '{' }\n}\n"
            "#[cfg(test)]\nmod tests {\n    use super::*;\n    #[test]\n    fn works() {}\n}\n"
            "macro_rules! check { () => { fn no() {} } }\n"
        )), [("TEXT", "const", 2), ("List", "struct", 3), ("List::from", "method", 4), ("Shape", "trait", 5),
             ("Shape::twice", "method", 5), ("read", "function", 7), ("tests", "module", 10), ("tests::works", "function", 13),
             ("check", "macro", 15)])


class BoundsTests(_GraphCase):
    def test_half_typed_cpp_and_a_reader_that_fails_cost_no_other_file(self):
        self.write({"half.cc": "e({())}e(};\n", "ok.go": "package m\n\nfunc Ok() {}\n"})
        self.assertEqual(build_codegraph(self.root, use_cache=False)["warnings"], [])
        with patch.object(scanner, "scan_cpp_file", side_effect=IndexError("list index out of range")):
            graph = build_codegraph(self.root, use_cache=False)
        self.assertEqual([s["name"] for s in graph["symbols"]], ["Ok"])
        self.assertEqual(graph["warnings"], ["parse_error: half.cc: IndexError: list index out of range"])

    def test_a_hostile_file_costs_seconds_at_most(self):
        # Each of these made an earlier reader scan the rest of the file at every word.
        size = 400 * 1024
        for name, unit in (("a.rs", 'r#"a '), ("b.rs", "mod a { "), ("a.js", "= /[a"), ("a.ts", "type a<\n"),
                           ("a.go", "func("), ("b.ts", "const a: <\n"), ("a.dart", "class A { void b() {} ")):
            with self.subTest(name=name, unit=unit):
                self.write({name: unit * (size // len(unit))})
                begin = time.process_time()
                build_codegraph(self.root, use_cache=False)
                self.assertLess(time.process_time() - begin, 10)
                (self.root / name).unlink()


class HintTests(_GraphCase):
    def test_an_edit_hint_names_the_line_that_uses_a_go_rust_or_python_file(self):
        graph = self.build({
            "go.mod": "module example.org/shop\n", "tax.go": "package shop\n\nfunc Rate() {}\n",
            "cart.go": "package shop\n\nfunc Total() {\n\tRate()\n}\n", "cart_test.go": "package shop\n\nfunc TestTotal() { Total() }\n",
            "src/lib.rs": "mod tax;\nmod cart;\n", "src/tax.rs": "pub fn rate() {}\n",
            "src/cart.rs": "fn total() {\n    crate::tax::rate();\n}\n",
            "web/tax.js": "exports.rate = 1;\n", "web/cart.js": "const tax = require('./tax');\n\ntax.rate();\n",
            "shop/tax.py": "", "shop/cart.py": "import os\nfrom shop import tax\n",
        })
        self.assertEqual(graph["warnings"], [])
        with patch.dict(os.environ, {"HERMES_HOME": str(self.home)}), \
                patch.object(runtime_paths, "runtime_cwd", return_value=self.root):
            for target, use in (("tax.go", "cart.go:4"), ("src/tax.rs", "src/cart.rs:2"), ("web/tax.js", "web/cart.js:3"),
                                ("shop/tax.py", "shop/cart.py:2")):
                with self.subTest(target=target):
                    self.assertIn(use, pre_edit_hint(f"Fix `{target}`", omh_home=self.home))
            self.assertIn("Candidate test cart_test.go", pre_edit_hint("Fix `tax.go`", omh_home=self.home))

    def test_an_edit_that_moves_a_declaration_links_again(self):
        from omh.codegraph.scanner import build_overview
        self.build({"go.mod": "module m\n", "a.go": "package m\n\nfunc A() { B() }\n", "b.go": "package m\n\nfunc B() {}\n",
                    "c.go": "package m\n"})
        build_overview(self.root, omh_home=self.home)
        for change in ({"c.go": "package m\n\nfunc B() {}\n"}, {"b.go": "package m\n"}):
            self.write(change)
            overview = build_overview(self.root, omh_home=self.home)
            fresh = summarize_codegraph(build_codegraph(self.root, use_cache=False))
            self.assertEqual(overview["stats"], fresh["stats"])
        self.assertEqual(self.links(), {("a.go", "c.go")})


if __name__ == "__main__":
    unittest.main()
