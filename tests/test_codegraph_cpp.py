"""C and C++ files in the code graph: includes, implementations, tests, and what a hint may say about them."""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from omh.codegraph import build_codegraph, scanner, select_tests_for_changes, summarize_codegraph
from omh.codegraph.cpp import is_cpp_test
from omh.codegraph.render import summary_slice
from omh.plugin_bundle.omh import runtime_paths
from omh.plugin_bundle.omh.codegraph_hint import pre_edit_hint


class CppGraphTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root, self.home = tmp / "repo", tmp / "home"
        self.root.mkdir()

    def write(self, name, content=""):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def build(self):
        return build_codegraph(self.root, omh_home=self.home)

    def symbols(self, source, name="sample.cpp"):
        self.write(name, source)
        graph = self.build()
        self.assertEqual(graph["warnings"], [])
        return [(s["name"], s["kind"], s["line"]) for s in graph["symbols"]]

    def links(self):
        return {(e["from"], e["to"]) for e in self.build()["edges"] if e["kind"] == "imports_internal"}

    def test_an_include_links_to_the_file_it_can_only_mean(self):
        for name in ("lib/include/shop/cart.h", "lib/src/detail.h", "lib/src/string.h", "game/Source/Game/Public/Hero/Hero.h",
                     "a/config.h", "b/config.h", "far/one/twice.h", "far/two/twice.h", "root.h"):
            self.write(name)
        self.write("lib/src/cart.cpp", '#include "detail.h"\n#include <shop/cart.h>\n#  include "root.h"\n#include <string.h>\n')
        self.write("lib/tests/use.cpp", '#include "shop/cart.h"\n#include "../src/detail.h"\n#include <vector>\n')
        self.write("game/Source/Game/Private/Boss.cpp", '#include "Hero/Hero.h"\n#include "twice.h"\n#include "Boss.generated.h"\n')
        self.write("a/main.c", '#include "config.h"\n// #include "root.h"\n/*\n#include "root.h"\n*/\n')
        self.write("b/deep/main.c", '#include "config.h"\n#if 0\n#include "root.h"\n#else\n#include "..\\\\config.h"\n#endif\n')
        self.assertEqual(self.links(), {
            ("lib/src/cart.cpp", "lib/src/detail.h"), ("lib/src/cart.cpp", "lib/include/shop/cart.h"),
            ("lib/src/cart.cpp", "root.h"), ("lib/include/shop/cart.h", "lib/src/cart.cpp"),
            ("lib/tests/use.cpp", "lib/include/shop/cart.h"), ("lib/tests/use.cpp", "lib/src/detail.h"),
            ("game/Source/Game/Private/Boss.cpp", "game/Source/Game/Public/Hero/Hero.h"),
            ("a/main.c", "a/config.h"), ("b/deep/main.c", "b/config.h"),
        })

    def test_every_kind_of_top_level_declaration(self):
        self.assertEqual(self.symbols(
            "#pragma once\n#define GUARD_H\n#define LIMIT 3\n#define TWICE(x) ((x) * 2)\n"
            "namespace shop::core { inline namespace v1 {\n"
            "class API_EXPORT Cart final : public Base<int>, private Other { void hidden(); int also_hidden; };\n"
            "template <typename T, bool = (sizeof(T) > 4)> struct Box { T value; };\n"
            "enum class [[nodiscard]] Size : unsigned char { Small, Large };\n"
            "class Forward;\n"
            "template <class T> concept Small = sizeof(T) < 4;\n"
            "using Names = std::map<std::string, std::vector<int>>;\nusing std::swap;\n"
            "constexpr int kMax = 1 << 4, kSecond = 2;\n"
            "std::function<void(int)> callback;\nextern const char* const labels[];\nWidget widget{1, {2}};\n"
            "} }  // namespace\n"
            "extern \"C\" {\n__attribute__((noreturn)) void stop(int code);\n}\n"
            "[[nodiscard]] static inline std::pair<int, int> split(const Cart& cart, int (*pick)(int)) noexcept;\n"
            "auto Cart::total() const -> std::vector<int> { return {}; }\n"
            "Cart::Cart(int a) : Base<int>{a}, count_(a) { struct Hidden { }; }\nCart::~Cart() = default;\n"
            "bool operator==(const Cart& a, const Cart& b) { return true; }\nint Cart::operator()(int x) { return x; }\n"
            "Cart::operator bool() const { return true; }\nint Cart::count = 0;\n"
        ), [
            ("LIMIT", "macro", 3), ("TWICE", "macro", 4), ("Cart", "class", 6), ("Cart::hidden", "method", 6), ("Box", "struct", 7), ("Size", "enum", 8),
            ("Small", "concept", 10), ("Names", "type", 11), ("kMax", "const", 13), ("callback", "var", 14),
            ("labels", "const", 15), ("widget", "var", 16), ("stop", "function", 19), ("split", "function", 21),
            ("Cart::total", "function", 22), ("Cart::Cart", "function", 23), ("Cart::~Cart", "function", 24),
            ("operator==", "function", 25), ("Cart::operator()", "function", 26), ("Cart::operator bool", "function", 27),
            ("Cart::count", "var", 28),
        ])

    def test_class_members(self):
        self.assertEqual(self.symbols(
            "namespace shop {\nclass API Cart : public Base {\n  Q_OBJECT\n public:\n"
            "  explicit Cart(int size) : size_(size) { run(); }\n  Cart(const Cart&) = delete;\n  virtual ~Cart();\n"
            "  Cart& operator=(const Cart&) = delete;\n  explicit operator bool() const { return true; }\n"
            "  template <typename T> std::vector<T> load(T value) const noexcept { return {}; }\n"
            "  UFUNCTION(BlueprintCallable)\n  void Buy(int count = 1);\n  virtual int total() const = 0;\n"
            "  struct Line {\n    int price() { return 1; }\n  } first;\n  enum Size { Small };\n  friend class Other;\n"
            "  friend bool operator==(const Cart& a, const Cart& b) { return true; }\n  using Names = std::vector<int>;\n"
            "  void (*hook)(int);\n  static constexpr int kMax = 3;\n  int bits : 3, more{2};\n  int size_ GUARDED_BY(lock_);\n"
            "signals:\n  void changed();\n private:\n  int last_ = 0;\n};\n}\nint after();\n", "cart.h",
        ), [
            ("Cart", "class", 2), ("Cart::Cart", "method", 5), ("Cart::~Cart", "method", 7), ("Cart::operator=", "method", 8),
            ("Cart::operator bool", "method", 9), ("Cart::load", "method", 10), ("Cart::Buy", "method", 12),
            ("Cart::total", "method", 13), ("Cart::Line", "struct", 14), ("Cart::Line::price", "method", 15),
            ("Cart::Size", "enum", 17), ("Cart::changed", "method", 26), ("after", "function", 31),
        ])

    def test_c_declarations(self):
        self.assertEqual(self.symbols(
            "typedef struct Node { struct Node *next; } Node;\ntypedef struct { int x; } Point, *PointRef;\n"
            "typedef int (*Compare)(const void *, const void *);\ntypedef void Job(void *args[]);\ntypedef unsigned long Id;\n"
            "struct Node *find(struct Node *start);\nstatic struct Node nodes[4] = {{0}};\nstruct { int y; } single;\n"
            "union Any { int i; float f; };\nenum { ANON };\nvoid (*hook)(int) = 0;\nint (parens)(int a);\n"
            "LIKE_PRINTF(1, 2) void report(const char *text, ...);\nvoid quiet(int a) NO_THROW(a);\n"
            "static int later(void);\nstatic int later(void) { return 1; }\n", "sample.c",
        ), [
            ("Node", "struct", 1), ("Point", "typedef", 2), ("Compare", "typedef", 3), ("Job", "typedef", 4),
            ("Id", "typedef", 5), ("find", "function", 6), ("nodes", "var", 7), ("single", "var", 8), ("Any", "union", 9),
            ("hook", "var", 11), ("parens", "function", 12), ("report", "function", 13), ("quiet", "function", 14),
            ("later", "function", 16),
        ])

    def test_macros_branches_and_text_do_not_confuse_the_rest(self):
        self.assertEqual(self.symbols(
            "WARNINGS_OFF(4251)\n#define USED 1\nnamespace a {\nREGISTER(x) { int hidden; }\nTEST(Suite, Case) { int hidden; }\n"
            "UCLASS(Blueprintable)\nclass GAME_API AHero : public AActor { GENERATED_BODY() };\n"
            "class AVAILABLE(macos(11)) Layer : public Base { };\n"
            "#ifdef A\nint start(int a) {\n#else\nint start(void) {\n#endif\n  return 1;\n}\n"
            "#if 0\nit's } broken {{\n#endif\n"
            "const char *text = \"} class Hidden1 { \\\" \";\nauto raw = R\"x(} class Hidden2 { )\" )x\";\n"
            "// class Hidden3 {}; \\\nclass Hidden4 {};\n/* class Hidden5 {}; */ char quote = '\"', brace = '{';\n"
            "int big = 1'000'000;\n}\nclass Last { };\n"
        ), [
            ("USED", "macro", 2), ("AHero", "class", 7), ("Layer", "class", 8), ("start", "function", 10),
            ("text", "const", 19), ("raw", "var", 20), ("quote", "var", 23), ("big", "var", 24), ("Last", "class", 26),
        ])

    def test_unfinished_source_is_no_error(self):
        for source in ("", "#", "#if", "#endif\n#else", "class", "template<", "int f(", "}}} class Late { };", "/* open", "\"open",
                       "R\"x(open", "operator", "using", "typedef", "::", "~", "#define", "#include", "a<b", "enum class", "= {"):
            with self.subTest(source=source):
                self.write("broken.cpp", source)
                self.assertEqual(self.build()["stats"]["parse_error_count"], 0)

    def test_a_header_leads_to_the_sources_that_implement_it(self):
        self.write("include/filter.h", "class Filter;\nFilter* make_filter(int bits);\n")
        self.write("src/bloom.cc", '#include "filter.h"\nFilter* make_filter(int bits) { return 0; }\n')
        self.write("src/os.h", "class Os {\n  void open();\n};\n")
        for system in ("unix", "windows"):
            self.write(f"src/os_{system}.cc", '#include "os.h"\nnamespace app { }\nvoid app::Os::open() { }\n')
        self.write("src/user.cc", '#include "filter.h"\n#include "os.h"\nvoid use() { make_filter(1); }\n')
        self.write("test/filter_test.cc", '#include "filter.h"\nFilter* make_filter(int bits) { return 0; }\n')
        # Through a header that everything implements, every file would use every other.
        self.write("src/server.h", "".join(f"void part{i}();\n" for i in range(5)))
        for i in range(5):
            self.write(f"src/part{i}.c", f'#include "server.h"\nvoid part{i}() {{ }}\n')
        self.assertEqual({link for link in self.links() if link[0].endswith(".h")}, {
            ("include/filter.h", "src/bloom.cc"), ("src/os.h", "src/os_unix.cc"), ("src/os.h", "src/os_windows.cc"),
        })

    def test_an_angle_include_can_be_the_projects_own(self):
        for name in ("deps/redis/client.h", "deps/redis/string.h", "src/ae.h"):
            self.write(name)
        self.write("deps/adapters/ae.h", "#include <ae.h>\n")
        self.write("src/main.c", "#include <client.h>\n#include <string.h>\n#include <missing.h>\n")
        self.assertEqual(self.links(), {("src/main.c", "deps/redis/client.h"), ("deps/adapters/ae.h", "src/ae.h")})

    def test_open_classes_in_many_branches_stay_cheap(self):
        self.write("deep.cpp", "class a{\n#if A\n" * 15_000 + "};\n#endif\n" * 15_000 + "class Last { };\n")
        self.assertEqual(self.build()["symbols"][-1]["name"], "Last")

    def test_generated_files_are_left_out_and_old_encodings_read(self):
        for name in ("shop.pb.h", "shop.pb.cc", "Hero.generated.h", "moc_window.cpp"):
            self.write(name, "int made;\n")
        (self.root / "old.c").write_bytes("// Gr\u00f6\u00dfe\nint old;\n".encode("cp1252"))
        graph = self.build()
        self.assertEqual([(record["path"], record["kind"]) for record in graph["files"]], [("old.c", "cpp")])
        self.assertEqual(graph["warnings"], [])

    def test_the_fast_refresh_follows_includes(self):
        self.write("cart.h", "int total();\n")
        self.write("cart.cpp", "int total() { return 1; }\n")

        def refreshed():
            result = scanner.build_overview(self.root, omh_home=self.home)
            full = scanner.build_codegraph(self.root, use_cache=False, generated_at=result["generated_at"])
            self.assertEqual(result, summarize_codegraph(full))
            return result["stats"]["internal_import_edge_count"]

        self.assertEqual(refreshed(), 0)
        self.write("cart.cpp", '#include "cart.h"\nint total() { return 1; }\n')
        self.assertEqual(refreshed(), 2)  # and back, to what implements the header
        with patch.object(scanner, "load_codegraph_cache", side_effect=AssertionError("full cache load")):
            self.write("cart.cpp", '#include "cart.h"\nint total() { return 2; }\n')
            scanner.build_overview(self.root, omh_home=self.home)
        # The includes stay, but another source implements the header now.
        self.write("other.cpp", '#include "cart.h"\nint other() { return 1; }\n')
        self.assertEqual(refreshed(), 3)
        self.write("other.cpp", '#include "cart.h"\nint total() { return 1; }\n')
        self.assertEqual(refreshed(), 4)

    def test_which_paths_are_tests(self):
        for path in ("db/log_test.cc", "test/unit/test_cart.c", "a/cart_unittest.cc", "Private/Tests/CartTest.cpp",
                     "Tests/Cart.spec.cpp", "tests/test_cart.h", "core-tests.cpp"):
            self.assertTrue(is_cpp_test(path), path)
        for path in ("core/contest.cpp", "core/latest.h", "core/Contest.cpp", "core/testing.cc", "tests/helper.h"):
            self.assertFalse(is_cpp_test(path), path)

    def test_a_changed_source_selects_the_tests_of_its_header_and_a_chat_gets_the_hint(self):
        self.write("include/shop/plan.h", "int plan();\n")
        self.write("src/plan.cc", '#include "shop/plan.h"\nint plan() { return 1; }\n')
        self.write("src/page.cc", '#include "other.h"\n\n#include "shop/plan.h"\nint page() { return plan(); }\n')
        self.write("test/plan_test.cc", '#include "shop/plan.h"\nTEST(Plan, Works) { plan(); }\n')
        graph = self.build()
        self.assertEqual(select_tests_for_changes(graph, ["src/plan.cc"])["selected_test_paths"], ["test/plan_test.cc"])
        overview = summary_slice(graph)
        self.assertIn("include/shop/plan.h", overview)
        self.assertNotIn("test/", overview)
        with patch.dict(os.environ, {"HERMES_HOME": str(self.home)}), \
                patch.object(runtime_paths, "runtime_cwd", return_value=self.root):
            hint = pre_edit_hint("Fix `src/plan.cc`", omh_home=self.home)
        self.assertIn("src/page.cc:3", hint)
        self.assertIn("Candidate test test/plan_test.cc", hint)


if __name__ == "__main__":
    unittest.main()
