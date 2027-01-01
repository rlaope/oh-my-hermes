"""C# files in the code graph: links by type name, projects, tests, and what a hint may say about them."""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from omh.codegraph import build_codegraph, scanner, select_tests_for_changes, summarize_codegraph
from omh.codegraph.csharp import in_csharp_tests, is_csharp_test
from omh.codegraph.render import summary_slice
from omh.plugin_bundle.omh import runtime_paths
from omh.plugin_bundle.omh.codegraph_hint import pre_edit_hint


class CSharpGraphTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root, self.home = tmp / "repo", tmp / "home"
        self.root.mkdir()

    def write(self, name, content, **options):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", **options)

    def build(self):
        return build_codegraph(self.root, omh_home=self.home)

    def links(self, graph=None):
        graph = graph or self.build()
        return {(e["from"], e["to"]) for e in graph["edges"] if e["kind"] == "imports_internal"}

    def used(self, source):
        """Which of the types A to H, one per file in namespace Lib, a file with this source links to."""
        for name in "ABCDEFGH":
            self.write(f"Lib/{name}.cs", f"namespace Lib;\npublic class {name} {{ }}\n")
        self.write("Use.cs", source)
        return "".join(sorted(target[4] for path, target in self.links() if path == "Use.cs"))

    def test_every_kind_of_top_level_declaration(self):
        self.write("All.cs", (
            "global using System;\n"
            "using Text = System.Text.StringBuilder;\n"
            "[assembly: Marker(\"class Hidden1 {}\")]\n"
            "namespace Shop.Core\n"
            "{\n"
            "    public abstract partial class Cart<T> : Base<T>, IThing where T : class where U : struct { class Hidden2 { } }\n"
            "    internal readonly struct Price { public enum Hidden3 { A } }\n"
            "    interface IThing { }\n"
            "    [Flags] enum Size : byte { Small = 1, Large }\n"
            "    public record Item(string Name, int Count) : Thing(Name);\n"
            "    public readonly record struct Point(int X, int Y);\n"
            "    record class Line { }\n"
            "    public delegate Dictionary<string, (int, int)> Load<T>(T value) where T : new();\n"
            "    namespace Deep { class Inner { } }\n"
            "}\n"
            "#if DEBUG\n"
            "class Branch : A {\n"
            "#else\n"
            "class Branch : B {\n"
            "#endif\n"
            "}\n"
            "class @event { }\n"
            "class After { }\n"
        ))
        graph = self.build()
        self.assertEqual(graph["warnings"], [])
        self.assertEqual([(s["name"], s["kind"], s["line"]) for s in graph["symbols"]], [
            ("Cart", "class", 6), ("Hidden2", "class", 6), ("Price", "struct", 7), ("Hidden3", "enum", 7), ("IThing", "interface", 8), ("Size", "enum", 9),
            ("Item", "record", 10), ("Point", "record", 11), ("Line", "record", 12), ("Load", "delegate", 13),
            ("Inner", "class", 14), ("Branch", "class", 17), ("Branch", "class", 19), ("event", "class", 22),
            ("After", "class", 23),
        ])
        self.assertEqual(graph["stats"]["csharp_file_count"], 1)
        # The published imports are the directives, not the names the linker works with.
        self.assertEqual([item["kind"] for item in graph["files"][0]["imports"]], ["using", "using_alias"])

    def test_methods_and_nested_types_carry_their_type(self):
        self.write("Shop.cs", (
            "namespace Shop;\n"
            "class Cart : IThing\n"
            "{\n"
            "    readonly Func<int> next = () => Helper(1);\n"
            "    public Cart(int size) : base(size) { Prepare(); }\n"
            "    public int Total => Sum(1);\n"
            "    [Test] public async Task<List<int>> Load<T>(T value) where T : class { int Local(int a) => a; return Run(value); }\n"
            "    void Add(int a) { }\n"
            "    void Add(string a) => Add(1);\n"
            "    void IThing.Reset() { }\n"
            "    class Line { (int, int) Pair() => (1, 2); }\n"
            "}\n"
        ))
        prefix = "Shop.cs:"
        self.assertEqual([(s["qualified_name"].removeprefix(prefix), s["kind"], s["line"]) for s in self.build()["symbols"]], [
            ("Cart", "class", 2), ("Cart.Load", "method", 7), ("Cart.Add", "method", 8), ("Cart.Reset", "method", 10),
            ("Cart.Line", "class", 11), ("Cart.Line.Pair", "method", 11),
        ])

    def test_a_generic_type_is_another_type_than_the_plain_one(self):
        self.write("Plain.cs", "namespace Lib;\nclass Box { }\n")
        self.write("One.cs", "namespace Lib;\nclass Box<T> { }\n")
        self.write("Two.cs", "namespace Lib;\nclass Box<TKey, TValue> { }\n")
        self.write("Only.cs", "namespace Lib;\nclass Only<T> { }\n")
        for name, use in {
            "UsePlain": "Box box;", "UseOne": "Box<int> box;", "UseTwo": "Box<int, List<(int, int)>> box;",
            "UseOnly": "string name = nameof(Only);",
        }.items():
            self.write(f"{name}.cs", f"namespace Lib;\nclass {name} {{ {use} }}\n")
        self.assertEqual(self.links(), {
            ("UsePlain.cs", "Plain.cs"), ("UseOne.cs", "One.cs"), ("UseTwo.cs", "Two.cs"), ("UseOnly.cs", "Only.cs"),
        })

    def test_a_call_links_to_the_extension_method_it_can_only_mean(self):
        self.write("Text.cs", "namespace Lib.Text;\nstatic class TextTools {\n  public static string Shorten(this string text) => text;\n"
                              "  public static bool Contains(this string text, char c) => true;\n  public static int Run(this int a) => a;\n}\n")
        self.write("Jobs.cs", "namespace Lib.Jobs;\nclass Job { public void Run() { } }\n")
        self.write("Opened.cs", "using Lib.Text;\nclass Opened { string Go(string a) => a.Trim().Shorten(); }\n")
        self.write("Closed.cs", "class Closed { string Go(string a) => a.Shorten(); }\n")
        # A .NET method and an ordinary one of the same name are the likelier meaning.
        self.write("Common.cs", "using Lib.Text;\nclass Common { void Go(string a) { a.Contains('b'); a.Run(); Shorten(a); } }\n")
        self.assertEqual(self.links(), {("Opened.cs", "Text.cs")})

    def test_text_and_comments_name_nothing(self):
        self.assertEqual(self.used(
            "using Lib;\n"
            "class Use {\n"
            "  // new A()\n"
            "  /* new A() */\n"
            "  string a = \"new A() \\\" new A()\", b = @\"C:\\\" + \"new A()\", c = @\"say \"\"new A()\"\" \";\n"
            "  string d = \"\"\"\n    \" new A() \"\" {A.X}\n    \"\"\", e = $@\"\\{B.Name}{{A.X}}\";\n"
            "  string f = $\"{new C { X = 1 }:0.00} A.X {$\"{D.Name}\"}\", g = $$\"\"\"{A.X} \"q\" {{E.Name}}\"\"\";\n"
            "  char h = '\"'; F last;\n"
            "}\n"
        ), "BCDEF")

    def test_a_type_counts_wherever_it_is_named(self):
        self.assertEqual(self.used(
            "using Lib;\n[A] class Use<T> : B where T : C {\n"
            "  void Run([Some] D[] items, E? maybe) { if (items is [F f]) { } var g = (G)f; H.Go(); }\n}\n"
        ), "ABCDEFGH")

    def test_a_name_that_is_no_type_links_nothing(self):
        self.assertEqual(self.used(
            "using Lib;\nclass Use<H> {\n"
            "  int A; string B { get; set; } void C() { } enum Local { D } class E { }\n"
            "  H Run(int F) { A = 1; C(); B.Trim(); x.G(); y?.G.Z(); Call(F: 2); return new Thing { G = 3 }.G; }\n"
            "  E own; Local.D other;\n}\n"
        ), "")

    def test_a_name_resolves_through_its_namespaces_and_directives(self):
        self.write("Core/Core.csproj", "<Project/>\n")
        self.write("Core/Global.cs", "global using Shop.Everywhere;\n")
        self.write("Core/Everywhere.cs", "namespace Shop.Everywhere;\nclass Shared { }\n")
        self.write("Core/Cart.cs", "namespace Shop.Core;\nclass Cart { }\n")
        self.write("Core/Outer.cs", "namespace Shop;\nclass Outer { }\n")
        self.write("Core/Tools.cs", "namespace Shop.Text.Tools;\nstatic class Tool { }\nclass MarkAttribute { }\nclass Mark { }\n")
        self.write("Core/Same.cs", "namespace Shop.Core.Deep;\nclass User { Cart cart; Outer outer; Shared shared; }\n")
        self.write("Core/Alias.cs", "using T = Shop.Text.Tools;\nusing C = Shop.Core.Cart;\nclass Alias { T.Tool tool; C cart; }\n")
        self.write("Core/Static.cs", "using static Shop.Text.Tools.Tool;\nclass Static { }\n")
        self.write("Core/Whole.cs", "class Whole { global::Shop.Core.Cart cart; void Go() { Shop.Text.Tools.Tool.Run(); } }\n")
        self.write("Core/Unopened.cs", "class Unopened { Cart cart; }\n")
        self.assertEqual(self.links(), {
            ("Core/Same.cs", "Core/Cart.cs"), ("Core/Same.cs", "Core/Outer.cs"), ("Core/Same.cs", "Core/Everywhere.cs"),
            ("Core/Alias.cs", "Core/Tools.cs"), ("Core/Alias.cs", "Core/Cart.cs"), ("Core/Static.cs", "Core/Tools.cs"),
            ("Core/Whole.cs", "Core/Cart.cs"), ("Core/Whole.cs", "Core/Tools.cs"),
        })

    def test_global_qualification_ignores_shadowing_namespaces_in_directives_and_uses(self):
        self.write("Widget.cs", "class Widget {}")
        self.write("Local.cs", "namespace App; class Widget {}")
        self.write("Root.cs", "namespace Lib; class Product {}")
        self.write("Inner.cs", "namespace App.Lib; class Product {}")
        self.write("Use.cs", "namespace App; class Use { global::Widget a; global::Lib.Product b; }")
        self.write("Alias.cs", "namespace App; using L = global::Lib; class Alias { L.Product p; }")
        self.write("Static.cs", "namespace App; using static global::Lib.Product; class Static {}")
        self.write("Open.cs", "namespace App; using global::Lib; class Open { Product p; }")
        self.write("Relative.cs", "namespace App; class Relative { Widget a; Lib.Product b; }")
        self.assertEqual(self.links(), {
            ("Use.cs", "Widget.cs"), ("Use.cs", "Root.cs"), ("Alias.cs", "Root.cs"),
            ("Static.cs", "Root.cs"), ("Open.cs", "Root.cs"),
            ("Relative.cs", "Local.cs"), ("Relative.cs", "Inner.cs"),
        })

    def test_partial_types_and_a_name_two_projects_declare(self):
        for project in ("One", "Two"):
            self.write(f"{project}/{project}.asmdef", "{}\n")
            self.write(f"{project}/Program.cs", "namespace App;\nclass Program { }\n")
            self.write(f"{project}/Run.cs", "namespace App;\nclass Run { Program program; }\n")
        self.write("One/Match.cs", "namespace App;\npartial class Match { }\n")
        self.write("One/Match.Rules.cs", "namespace App;\npartial class Match { Match other; }\n")
        self.write("Three/Three.csproj", "<Project/>\n")
        self.write("Three/Out.cs", "namespace App;\nclass Out { Match match; Program unclear; }\n")
        self.assertEqual(self.links(), {
            ("One/Run.cs", "One/Program.cs"), ("Two/Run.cs", "Two/Program.cs"),
            ("Three/Out.cs", "One/Match.cs"), ("Three/Out.cs", "One/Match.Rules.cs"),
        })

    def test_generated_files_and_build_output_are_left_out_and_old_encodings_read(self):
        for name in ("Form.Designer.cs", "Json.g.cs", "obj/Debug/Made.cs", "bin/Copy.cs"):
            self.write(name, "class Made { }\n")
        (self.root / "Old.cs").write_bytes("// Gr\u00f6\u00dfe\nclass Old { }\n".encode("cp1252"))
        graph = self.build()
        self.assertEqual([record["path"] for record in graph["files"]], ["Old.cs"])
        self.assertEqual(graph["warnings"], [])

    def test_unfinished_source_is_no_error(self):
        for source in ("", "@", "class", "using", "using A =", "namespace", "namespace A.", "delegate int", "record", "#", "#else",
                       "x = $\"{", "x = $\"{a:", "x = \"\"\"", "x = @\"", "/* open", "'", "}}} class Late { }", "Foo<Bar", "[", "new"):
            with self.subTest(source=source):
                self.write("Broken.cs", source)
                self.assertEqual(self.build()["stats"]["parse_error_count"], 0)

    def test_open_braces_in_many_branches_stay_cheap(self):
        self.write("Deep.cs", "{\n#if A\n" * 20_000 + "}\n#endif\n" * 20_000 + "class Last { }\n")
        self.assertEqual([s["name"] for s in self.build()["symbols"]], ["Last"])

    def test_the_fast_refresh_sees_a_type_that_another_file_names(self):
        self.write("Core/Use.cs", "namespace App;\nclass Use { Cart cart; }\n")
        self.write("Core/Cart.cs", "namespace App;\nclass Basket { int count; }\n")

        def refreshed():
            result = scanner.build_overview(self.root, omh_home=self.home)
            full = scanner.build_codegraph(self.root, use_cache=False, generated_at=result["generated_at"])
            self.assertEqual(result, summarize_codegraph(full))
            return result["stats"]["internal_import_edge_count"]

        self.assertEqual(refreshed(), 0)
        # Only the declaring file changes, each time.
        self.write("Core/Cart.cs", "namespace App;\nclass Cart { int count; }\n")
        self.assertEqual(refreshed(), 1)
        self.write("Core/Cart.cs", "namespace App.Other;\nclass Cart { int count; }\n")
        self.assertEqual(refreshed(), 0)
        self.write("Core/Cart.cs", "namespace App;\nclass Cart { int count; }\n")
        self.write("Copy/Cart.cs", "namespace App;\nclass Cart { }\n")
        self.assertEqual(refreshed(), 2)
        # No source changes, but the copy is a project of its own now.
        self.write("Copy/Copy.csproj", "<Project/>\n")
        self.assertEqual(refreshed(), 1)
        with patch.object(scanner, "load_codegraph_cache", side_effect=AssertionError("full cache load")):
            self.write("Core/Cart.cs", "namespace App;\nclass Cart { int total; }\n")
            scanner.build_overview(self.root, omh_home=self.home)
        # An ordinary method takes a name away from the extension method.
        self.write("Core/Tools.cs", "namespace App;\nstatic class Tools { public static void Pack(this int a) { } }\n")
        self.write("Core/Call.cs", "namespace App;\nclass Call { void Go(int a) { a.Pack(); } }\n")
        self.assertEqual(refreshed(), 2)
        self.write("Core/Cart.cs", "namespace App;\nclass Cart { int total; void Pack() { } }\n")
        self.assertEqual(refreshed(), 1)

    def test_which_paths_are_tests(self):
        for path in ("Shop.Tests/CartTests.cs", "Assets/Tests/EditMode/CartTest.cs", "Tests/CartTests.Prices.cs"):
            self.assertTrue(is_csharp_test(path), path)
        for path in ("Core/Contest.cs", "Core/Latest.cs", "Shop.Tests/Helper.cs", "Core/TestsRunner.cs"):
            self.assertFalse(is_csharp_test(path), path)
        self.assertTrue(in_csharp_tests("Shop.Tests/Helper.cs"))
        self.assertFalse(in_csharp_tests("Core/Contests/Entry.cs"))

    def test_a_change_selects_its_tests_and_a_chat_gets_the_hint(self):
        self.write("Core/Plan.cs", "namespace App;\npublic class Plan { }\n")
        self.write("Core/Page.cs", "namespace App;\npublic class Page\n{\n    Plan plan;\n}\n")
        self.write("App.Tests/PageTests.cs", "using App;\nnamespace App.Tests;\npublic class PageTests { Page page; }\n")
        self.write("App.Tests/Helper.cs", "namespace App.Tests;\npublic class Helper { Page page; }\n")
        graph = self.build()
        self.assertEqual(select_tests_for_changes(graph, ["Core/Plan.cs"])["selected_test_paths"], ["App.Tests/PageTests.cs"])
        overview = summary_slice(graph)
        self.assertIn("Core/Plan.cs", overview)
        self.assertNotIn("App.Tests/", overview)
        with patch.dict(os.environ, {"HERMES_HOME": str(self.home)}), \
                patch.object(runtime_paths, "runtime_cwd", return_value=self.root):
            hint = pre_edit_hint("Fix `Core/Plan.cs`", omh_home=self.home)
        self.assertIn("Core/Page.cs:4", hint)
        self.assertIn("Candidate test App.Tests/PageTests.cs", hint)


if __name__ == "__main__":
    unittest.main()
