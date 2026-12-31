from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

from _cli_harness import assert_cli_ok, run_cli
from _test_temp_root import temporary_root
from omh.codegraph import CODEGRAPH_VIEW_SCHEMA_VERSION
from omh.codegraph.cochange import compute_git_cochange, git_changed_paths
from omh.codegraph.view import build_codegraph_view


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        cwd=str(repo),
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


class CodegraphViewAndCochangeTests(unittest.TestCase):
    def test_view_includes_edges_affected_tests_changed_flag_and_cochange(self) -> None:
        with temporary_root() as repo:
            _git(repo, "init", "-b", "main")
            _write(repo / "src" / "app" / "__init__.py", "")
            _write(
                repo / "src" / "app" / "core.py",
                "def parse_token(x):\n    return x.strip()\n",
            )
            _write(
                repo / "src" / "app" / "cli.py",
                "from src.app.core import parse_token\n\ndef main(v):\n    return parse_token(v)\n",
            )
            _write(
                repo / "tests" / "test_core.py",
                "from src.app.core import parse_token\n\ndef test_parse():\n    assert parse_token(' a ') == 'a'\n",
            )
            # Dot-tool cache dir must be ignored by scanner
            _write(repo / ".omc" / "scratch" / "noise.py", "x = 1\n")
            _git(repo, "add", "src", "tests")
            _git(repo, "commit", "-m", "initial")

            # Co-change core.py and test_core.py together twice
            _write(
                repo / "src" / "app" / "core.py",
                "def parse_token(x):\n    return x.strip().lower()\n",
            )
            _write(
                repo / "tests" / "test_core.py",
                "from src.app.core import parse_token\n\ndef test_parse():\n    assert parse_token(' A ') == 'a'\n",
            )
            _git(repo, "add", "src/app/core.py", "tests/test_core.py")
            _git(repo, "commit", "-m", "lowercase tokens with test")

            # Leave cli.py modified in working tree
            _write(
                repo / "src" / "app" / "cli.py",
                "from src.app.core import parse_token\n\ndef main(v):\n    return parse_token(v or '')\n",
            )

            changed = git_changed_paths(repo)
            self.assertIn("src/app/cli.py", changed)

            co = compute_git_cochange(repo, {"src/app/core.py", "src/app/cli.py", "tests/test_core.py"})
            self.assertIn("src/app/core.py", co)
            self.assertEqual(co["src/app/core.py"][0]["path"], "tests/test_core.py")
            self.assertGreaterEqual(co["src/app/core.py"][0]["count"], 2)

            payload = build_codegraph_view(repo, max_nodes=20)
            self.assertEqual(payload["schema_version"], CODEGRAPH_VIEW_SCHEMA_VERSION)
            self.assertEqual(payload["truth_level"], "static_analysis_hint")
            self.assertIn("Static local analysis is prepared context only", payload["claim_boundary"])

            nodes = {node["path"]: node for node in payload["nodes"]}
            self.assertNotIn(".omc/scratch/noise.py", nodes)
            self.assertIn("src/app/core.py", nodes)
            self.assertIn("src/app/cli.py", nodes)
            self.assertTrue(nodes["src/app/cli.py"]["changed"])
            self.assertFalse(nodes["src/app/core.py"]["changed"])

            core = nodes["src/app/core.py"]
            self.assertGreaterEqual(core["imported_by_count"], 2)
            self.assertIn("parse_token", core["symbols"])
            self.assertEqual(core["affected_tests"][0]["path"], "tests/test_core.py")
            self.assertEqual(core["affected_tests"][0]["distance"], 1)
            self.assertEqual(core["cochange"][0]["path"], "tests/test_core.py")

            edge_pairs = {(e["source"], e["target"]) for e in payload["edges"]}
            self.assertIn(("src/app/cli.py", "src/app/core.py"), edge_pairs)

            # CLI subcommand returns valid JSON view
            out = assert_cli_ok(self, run_cli(["codegraph", "view", "--repo", str(repo), "--json"]))
            self.assertIn(CODEGRAPH_VIEW_SCHEMA_VERSION, out)

    def test_view_works_outside_git_repo(self) -> None:
        with temporary_root() as repo:
            _write(repo / "mod_a.py", "def alpha():\n    return 1\n")
            _write(repo / "mod_b.py", "import mod_a\n\ndef beta():\n    return mod_a.alpha()\n")
            payload = build_codegraph_view(repo, max_nodes=10)
            nodes = {node["path"]: node for node in payload["nodes"]}
            self.assertEqual(nodes["mod_a.py"]["cochange"], [])
            self.assertEqual(payload["stats"]["changed_count"], 0)
            self.assertEqual(nodes["mod_a.py"]["imported_by_count"], 1)

    def test_view_names_symbols_without_the_file_extension(self) -> None:
        with temporary_root() as repo:
            _write(repo / "lib" / "a.dart", "class Counter {}\n")
            _write(repo / "src" / "lib.rs", "pub fn count() {}\n")
            _write(repo / "src" / "a.ts", "export function total() {}\n")
            _write(repo / "src" / "b.tsx", "export function View() { return null; }\n")
            payload = build_codegraph_view(repo, max_nodes=10)
            self.assertEqual(
                {node["path"]: (node["kind"], node["symbols"]) for node in payload["nodes"]},
                {
                    "lib/a.dart": ("dart", ["Counter"]),
                    "src/lib.rs": ("rust", ["count"]),
                    "src/a.ts": ("typescript", ["total"]),
                    "src/b.tsx": ("typescript", ["View"]),
                },
            )

    def test_count_lines_handles_large_source_files_above_512kb(self) -> None:
        with temporary_root() as repo:
            # 600KB file (> old 512KB line-count cap) should report its actual line count
            large = repo / "src" / "big.py"
            _write(large, ("x = 1  # " + ("a" * 50) + "\n") * 10500)
            from omh.codegraph.view import _count_lines

            self.assertEqual(_count_lines(large), 10500)


if __name__ == "__main__":
    unittest.main()
