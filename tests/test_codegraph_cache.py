"""#4185: `omh codegraph` keeps a per-file parse cache outside the repository."""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from _test_temp_root import temporary_root
from _cli_harness import run_cli
from omh.codegraph import build_codegraph
from omh.codegraph import scanner as scanner_module
from omh.codegraph.cache import CACHE_FILE_NAME, codegraph_cache_dir


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def _sample_repo(root: Path) -> None:
    _write(root / "pkg" / "core.py", "def run():\n    return 1\n")
    _write(root / "pkg" / "util.py", "from pkg.core import run\n\ndef helper():\n    return run()\n")


class CodegraphCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.omh_home = Path(self.enterContext(TemporaryDirectory())).resolve()
        env_patch = patch.dict(os.environ, {"OMH_HOME": str(self.omh_home)})
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def test_second_build_reuses_the_cache_and_only_the_changed_file_is_reparsed(self) -> None:
        with temporary_root() as repo:
            _sample_repo(repo)
            first = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")

            with patch.object(
                scanner_module, "_scan_python_file", side_effect=AssertionError("cache miss")
            ):
                second = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")
            self.assertEqual(first, second)
            cache_file = codegraph_cache_dir(repo.resolve()) / CACHE_FILE_NAME
            cached_before = cache_file.read_text(encoding="utf-8")

            _write(repo / "pkg" / "core.py", "def changed():\n    return 2\n")
            calls: list[str] = []
            original = scanner_module._scan_python_file

            def counting(path, *, rel_path, primary_module):
                calls.append(rel_path)
                return original(path, rel_path=rel_path, primary_module=primary_module)

            with patch.object(scanner_module, "_scan_python_file", counting):
                third = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")

        self.assertEqual(calls, ["pkg/core.py"])
        files = {record["path"]: record for record in third["files"]}
        self.assertNotEqual(cache_file.read_text(encoding="utf-8"), cached_before)
        self.assertEqual(files["pkg/core.py"]["defines"], ["pkg.core.changed"])
        self.assertEqual(files["pkg/util.py"]["defines"], ["pkg.util.helper"])
        self.assertIn(
            ("pkg/util.py", "pkg/core.py"),
            {
                (edge["from"], edge["to"])
                for edge in third["edges"]
                if edge["kind"] == "imports_internal"
            },
        )

    def test_package_layout_is_normalized_once_per_build_across_cache_hits(self) -> None:
        with temporary_root(resolve=True) as repo:
            _sample_repo(repo)
            _write(repo / "pyproject.toml", '[tool.setuptools.package-dir]\n"lib" = "./pkg"\n')
            _write(repo / "main.py", "import lib.core\nimport pkg.core\nimport lib.core\n")
            first = build_codegraph(repo, generated_at="fixed")
            with patch.object(scanner_module, "Path", wraps=Path) as paths:
                warm = build_codegraph(repo, generated_at="fixed")
            self.assertEqual(first, warm)
            self.assertEqual(warm["symbols"][0]["qualified_name"], "lib.core.run")
            self.assertEqual(
                [(e["kind"], e["to"]) for e in warm["edges"] if e["from"] == "main.py"],
                [("imports", "lib.core"), ("imports", "pkg.core"), ("imports_internal", "pkg/core.py")],
            )
            self.assertLessEqual(sum(call.args == ("./pkg",) for call in paths.call_args_list), 1)

    def test_the_cache_lives_under_omh_home_and_leaves_the_repository_clean(self) -> None:
        with temporary_root(resolve=True) as repo:
            _sample_repo(repo)
            build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")

            cache_dir = codegraph_cache_dir(repo)
            self.assertTrue((cache_dir / CACHE_FILE_NAME).exists())
            self.assertTrue(cache_dir.resolve().is_relative_to(Path(os.environ["OMH_HOME"]).resolve()))
            self.assertFalse((repo / ".omh").exists())
            payload = json.loads((cache_dir / CACHE_FILE_NAME).read_text(encoding="utf-8"))
            self.assertEqual(sorted(payload["entries"]), ["pkg/core.py", "pkg/util.py"])

    def test_combined_visitor_preserves_nested_definitions_and_imports_in_all_suites(self) -> None:
        with TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()
            _write(repo / "pkg" / "flow.py", """
class Service:
    async def work(self, item):
        try:
            import sys as system
        except* ValueError:
            from .core import run as launch
            def recover(): pass
        else:
            match item:
                case "active":
                    import live
                    class Local: pass
        finally:
            import cleanup
""")
            uncached = build_codegraph(repo, generated_at="fixed", use_cache=False)
            self.assertEqual(uncached["warnings"], [])
            self.assertEqual([item["qualified_name"] for item in uncached["symbols"]], [
                "pkg.flow.Service", "pkg.flow.Service.work",
                "pkg.flow.Service.work.recover", "pkg.flow.Service.work.Local",
            ])
            imports = uncached["files"][0]["imports"]
            self.assertEqual([item["module"] for item in imports], ["sys", "pkg.core", "live", "cleanup"])
            self.assertEqual(imports[0]["alias"], "system")
            self.assertEqual((imports[1]["level"], imports[1]["name"], imports[1]["alias"]), (1, "run", "launch"))
            for _ in range(2):
                self.assertEqual(build_codegraph(repo, generated_at="fixed"), uncached)

    def test_a_corrupt_cache_file_is_a_miss_not_a_failure(self) -> None:
        with temporary_root(resolve=True) as repo:
            _sample_repo(repo)
            expected = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")
            cache_file = codegraph_cache_dir(repo) / CACHE_FILE_NAME
            cache_file.write_text("{not json", encoding="utf-8")

            rebuilt = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")

        self.assertEqual(rebuilt, expected)
        self.assertEqual(rebuilt["warnings"], [])

    def test_deeply_nested_or_malformed_cache_entries_fall_back_to_reparse(self) -> None:
        with temporary_root(resolve=True) as repo:
            _sample_repo(repo)
            expected = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")
            cache_file = codegraph_cache_dir(repo) / CACHE_FILE_NAME

            # Deep JSON nesting triggers RecursionError on json.loads and must degrade cleanly to a miss.
            cache_file.write_text("[" * 2000 + "]" * 2000, encoding="utf-8")
            rebuilt_deep = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")
            self.assertEqual(rebuilt_deep, expected)

            # Corrupt element shapes inside a cached entry must be treated as a miss, never KeyError/TypeError.
            payload = json.loads(cache_file.read_text(encoding="utf-8"))
            payload["entries"]["pkg/core.py"]["symbols"] = ["not-a-dict"]
            payload["entries"]["pkg/util.py"]["primary_module"] = "stale.module"
            cache_file.write_text(json.dumps(payload), encoding="utf-8")
            rebuilt_bad = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")
            self.assertEqual(rebuilt_bad, expected)
            self.assertEqual(rebuilt_bad["warnings"], [])

    def test_missing_required_fields_reparse_only_the_damaged_entry(self) -> None:
        with temporary_root(resolve=True) as repo:
            _sample_repo(repo)
            expected = build_codegraph(repo, generated_at="fixed")
            cache_file = codegraph_cache_dir(repo) / CACHE_FILE_NAME
            for group, fields in (("imports", ("module", "kind", "line")),
                                  ("symbols", ("path", "line", "kind", "name", "qualified_name"))):
                for field in fields:
                    with self.subTest(group=group, field=field):
                        payload = json.loads(cache_file.read_bytes())
                        del payload["entries"]["pkg/util.py"][group][0][field]
                        cache_file.write_text(json.dumps(payload), encoding="utf-8")
                        with patch.object(scanner_module, "_scan_python_file", wraps=scanner_module._scan_python_file) as scan:
                            actual = build_codegraph(repo, generated_at="fixed")
                        self.assertEqual(actual, expected)
                        self.assertEqual([call.kwargs["rel_path"] for call in scan.call_args_list], ["pkg/util.py"])

    def test_a_damaged_csharp_alias_reparses_only_its_file(self) -> None:
        with temporary_root(resolve=True) as repo:
            _write(repo / "Cart.cs", "namespace Shop; class Cart {}")
            _write(repo / "Page.cs", "using C = Shop.Cart; class Page { C cart; }")
            expected = build_codegraph(repo, generated_at="fixed")
            cache_file = codegraph_cache_dir(repo) / CACHE_FILE_NAME
            for alias in (None, [], ""):
                with self.subTest(alias=alias):
                    payload = json.loads(cache_file.read_bytes())
                    item = payload["entries"]["Page.cs"]["imports"][0]
                    if alias is None:
                        del item["name"]
                    else:
                        item["name"] = alias
                    cache_file.write_text(json.dumps(payload), encoding="utf-8")
                    with patch.object(scanner_module, "scan_csharp_file", wraps=scanner_module.scan_csharp_file) as scan:
                        actual = build_codegraph(repo, generated_at="fixed")
                    self.assertEqual(actual, expected)
                    self.assertEqual([call.kwargs["rel_path"] for call in scan.call_args_list], ["Page.cs"])

    def test_invalid_definitions_or_call_lines_invalidate_a_hit(self) -> None:
        with temporary_root(resolve=True) as repo:
            _sample_repo(repo)
            expected = build_codegraph(repo, generated_at="fixed")
            cache_file = codegraph_cache_dir(repo) / CACHE_FILE_NAME
            for field, value in (("defines", []), ("defines", ["wrong"]), ("call_lines", None), ("call_lines", ["1"])):
                with self.subTest(field=field, value=value):
                    payload = json.loads(cache_file.read_bytes())
                    entry = payload["entries"]["pkg/util.py"]
                    if field == "defines":
                        entry[field] = value
                    else:
                        entry["imports"][0][field] = value
                    cache_file.write_text(json.dumps(payload), encoding="utf-8")
                    self.assertEqual(build_codegraph(repo, generated_at="fixed"), expected)

    def test_a_truncated_scan_keeps_the_previous_cache_unless_forced(self) -> None:
        with temporary_root(resolve=True) as repo:
            for index in range(6):
                _write(repo / f"mod_{index}.py", f"def f{index}():\n    return {index}\n")
            build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")
            cache_file = codegraph_cache_dir(repo) / CACHE_FILE_NAME
            cached_before = cache_file.read_text(encoding="utf-8")

            for index in range(1, 6):
                (repo / f"mod_{index}.py").unlink()
            guarded = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")

            self.assertTrue(
                any(warning.startswith("cache_guard:") for warning in guarded["warnings"]),
                guarded["warnings"],
            )
            self.assertEqual(guarded["stats"]["file_count"], 1)
            self.assertEqual(cache_file.read_text(encoding="utf-8"), cached_before)

            forced = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z", force=True)
            self.assertEqual(forced["warnings"], [])
            payload = json.loads(cache_file.read_text(encoding="utf-8"))
            self.assertEqual(list(payload["entries"]), ["mod_0.py"])

    def test_cli_build_passes_force_through(self) -> None:
        with temporary_root(resolve=True) as repo:
            for index in range(6):
                _write(repo / f"mod_{index}.py", f"def f{index}():\n    return {index}\n")
            status, _, stderr = run_cli(["codegraph", "build", "--repo", str(repo), "--json"])
            self.assertEqual(status, 0, stderr)
            for index in range(1, 6):
                (repo / f"mod_{index}.py").unlink()

            status, stdout, stderr = run_cli(["codegraph", "build", "--repo", str(repo), "--force", "--json"])

        self.assertEqual(status, 0, stderr)
        payload = json.loads(stdout)
        self.assertEqual(payload["stats"]["file_count"], 1)
        self.assertFalse(any(warning.startswith("cache_guard:") for warning in payload["warnings"]))

    def test_cli_build_help_renders_percent_threshold(self) -> None:
        from contextlib import redirect_stdout
        from io import StringIO

        from omh.cli import main

        buf = StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit) as cm:
            main(["codegraph", "build", "--help"])
        self.assertEqual(cm.exception.code, 0)
        help_text = buf.getvalue()
        self.assertIn("--force", help_text)
        self.assertIn("20%", help_text)


if __name__ == "__main__":
    unittest.main()
