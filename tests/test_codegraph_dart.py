"""Dart files in the code graph: libraries, parts, packages, tests, and what a hint may say about them."""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from omh.codegraph import build_codegraph, select_tests_for_changes
from omh.codegraph.render import summary_slice
from omh.plugin_bundle.omh import runtime_paths
from omh.plugin_bundle.omh.codegraph_hint import pre_edit_hint


class DartGraphTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root, self.home = tmp / "repo", tmp / "home"
        self.root.mkdir()

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def build(self):
        return build_codegraph(self.root, omh_home=self.home)

    def symbols(self, source):
        self.write("lib/sample.dart", source)
        return [(s["name"], s["kind"], s["line"]) for s in self.build()["symbols"]]

    def links(self, graph):
        return {(e["from"], e["to"]) for e in graph["edges"] if e["kind"] == "imports_internal"}

    def test_links_follow_packages_relative_paths_parts_and_every_platform(self):
        for name, source in {
            "app/pubspec.yaml": "name: shop_app\n",
            "app/lib/main.dart": "import 'package:shop_app/cart.dart';\nimport 'package:shop_core/core.dart' as core;\n"
                                 "import 'package:flutter/material.dart';\nimport 'dart:async';\nvoid main() {}\n",
            "app/lib/cart.dart": "library;\nimport 'store.dart'\n  if (dart.library.io) 'store_io.dart' show Store;\n"
                                 "part 'cart_item.dart';\nclass Cart {}\n",
            "app/lib/cart_item.dart": "part of 'cart.dart';\nclass Item {}\n",
            "app/lib/store.dart": "class Store {}\n",
            "app/lib/store_io.dart": "class Store {}\n",
            "core/pubspec.yaml": "description: x\nname: 'shop_core' # shared\n",
            "core/lib/core.dart": "@Deprecated('x')\nexport 'src/price.dart';\n",
            "core/lib/src/price.dart": "part of shop.old;\nint price() => 1;\n",
            "core/lib/src/price.g.dart": "class Generated {}\n",
            "app/.dart_tool/cached.dart": "class Cached {}\n",
        }.items():
            self.write(name, source)
        graph = self.build()
        self.assertEqual(graph["warnings"], [])
        self.assertEqual(graph["stats"]["dart_file_count"], 7)
        self.assertEqual(self.links(graph), {
            ("app/lib/main.dart", "app/lib/cart.dart"), ("app/lib/main.dart", "core/lib/core.dart"),
            ("app/lib/cart.dart", "app/lib/store.dart"), ("app/lib/cart.dart", "app/lib/store_io.dart"),
            ("app/lib/cart.dart", "app/lib/cart_item.dart"), ("app/lib/cart_item.dart", "app/lib/cart.dart"),
            ("core/lib/core.dart", "core/lib/src/price.dart"),
        })

    def test_a_package_name_used_twice_means_the_package_around_the_file(self):
        for package in ("a/example", "b/example"):
            self.write(f"{package}/pubspec.yaml", "name: example\n")
            self.write(f"{package}/lib/app.dart", "class App {}\n")
            self.write(f"{package}/test/app_test.dart", "import 'package:example/app.dart';\nvoid main() {}\n")
        self.write("tool/run.dart", "import 'package:example/app.dart';\n")
        self.assertEqual(self.links(self.build()), {
            ("a/example/test/app_test.dart", "a/example/lib/app.dart"),
            ("b/example/test/app_test.dart", "b/example/lib/app.dart"),
        })

    def test_every_kind_of_top_level_declaration(self):
        self.assertEqual(self.symbols(
            "abstract interface class Shape<T extends Object> implements A, B { void hidden() {} }\n"
            "mixin class Both {}\n"
            "base mixin Moves on Shape {}\n"
            "class Alias = Shape with Moves;\n"
            "enum Size { small, large; int get hidden => 1; }\n"
            "extension Text on String { bool get hidden => true; }\n"
            "extension on int { int hidden() => 1; }\n"
            "extension type const Id(int value) {}\n"
            "typedef Json = Map<String, List<int>>;\n"
            "typedef int Compare(int a, int b);\n"
            "@pragma('vm:entry-point')\n"
            "Future<Map<String, (int, int)>> load<T>({int a = 1, required T b}) async { var hidden = {}; }\n"
            "(int, String) pair() => (1, 'x');\n"
            "void Function(int) maker() { return (int hidden) {}; }\n"
            "int? Function(String)? callback;\n"
            "const limits = {'a': 1, 'b': {'c': 2}};\n"
            "late final Set<int> seen = {for (final hidden in [1]) hidden};\n"
            "int get total => 1;\n"
            "set total(int value) {}\n"
            "external int native();\n"
            "final base = 3;\n"
            "main() {}\n"
        ), [
            ("Shape", "class", 1), ("hidden", "method", 1), ("Both", "class", 2), ("Moves", "mixin", 3), ("Alias", "class", 4),
            ("Size", "enum", 5), ("hidden", "method", 5), ("Text", "extension", 6), ("hidden", "method", 6), ("Id", "extension_type", 8), ("Json", "typedef", 9),
            ("Compare", "typedef", 10), ("load", "function", 12), ("pair", "function", 13), ("maker", "function", 14),
            ("callback", "var", 15), ("limits", "const", 16), ("seen", "final", 17), ("total", "getter", 18),
            ("total", "setter", 19), ("native", "function", 20), ("base", "final", 21), ("main", "function", 22),
        ])

    def test_text_and_comments_declare_nothing(self):
        self.assertEqual(self.symbols(
            "#!/usr/bin/env dart\n"
            "/* outer /* class A {} */ class B {} */\n"
            "import '' as self;\n"
            "final a = 'it\\'s ${names.map((n) => '${n['}']} {').join(\"}\")} class C {}';\n"
            "final b = r'\\';\n"
            "final c = '''\nclass D {}\n${1 + 1} ''';\n"
            "final d = r\"\"\"$ { class E {} \"\"\";\n"
            "// class F {}\n"
            "class Real {}\n"
        ), [("a", "final", 4), ("b", "final", 5), ("c", "final", 6), ("d", "final", 9), ("Real", "class", 11)])

    def test_unfinished_source_is_no_error(self):
        for source in ("", "@", "class", "import 'x.dart", "final x = '${", "/* open", "}}} ; class Late {}", "<;", "get"):
            with self.subTest(source=source):
                self.write("lib/broken.dart", source)
                self.assertEqual(self.build()["stats"]["parse_error_count"], 0)

    def test_a_change_selects_its_tests_and_a_chat_gets_the_hint(self):
        self.write("pubspec.yaml", "name: app\n")
        self.write("lib/plan.dart", "class Plan {}\n")
        self.write("lib/all.dart", "export 'plan.dart';\n")
        self.write("lib/page.dart", "import 'dart:io';\nimport 'all.dart';\nclass Page {}\n")
        self.write("test/page_test.dart", "import 'package:app/page.dart';\nvoid main() {}\n")
        self.write("test/helper.dart", "class Helper {}\n")
        graph = self.build()
        self.assertEqual(select_tests_for_changes(graph, ["lib/plan.dart"])["selected_test_paths"], ["test/page_test.dart"])
        overview = summary_slice(graph)
        self.assertIn("lib/plan.dart", overview)
        self.assertNotIn("test/", overview)
        with patch.dict(os.environ, {"HERMES_HOME": str(self.home)}), \
                patch.object(runtime_paths, "runtime_cwd", return_value=self.root):
            hint = pre_edit_hint("Fix `lib/plan.dart`", omh_home=self.home)
        self.assertIn("lib/page.dart:2", hint)
        self.assertIn("Candidate test test/page_test.dart", hint)


if __name__ == "__main__":
    unittest.main()
