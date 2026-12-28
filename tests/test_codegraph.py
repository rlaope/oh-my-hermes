from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from _cli_harness import run_cli
from omh.codegraph.scanner import build_codegraph
from omh.codegraph.schema import write_codegraph_artifact
from omh.commands.main import build_parser


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _sample_repo(root: Path) -> None:
    _write(
        root / "pyproject.toml",
        """
[project.scripts]
demo = "pkg.cli:amain"
""".lstrip(),
    )
    _write(root / "pkg" / "__init__.py", "")
    _write(
        root / "pkg" / "core.py",
        """
class Runner:
    def start(self):
        return "ok"

def run():
    return Runner().start()
""".lstrip(),
    )
    _write(
        root / "pkg" / "cli.py",
        """
import os
from pkg.core import Runner, run

async def amain():
    return run()

class Cli:
    def execute(self):
        return Runner().start()
""".lstrip(),
    )
    _write(
        root / "tests" / "test_core.py",
        """
from pkg.core import run

def test_run():
    assert run() == "ok"
""".lstrip(),
    )
    _write(
        root / "src" / "commands" / "demo.py",
        """
def cmd_demo(args):
    return 0
""".lstrip(),
    )
    _write(
        root / "src" / "plugin_bundle" / "omh" / "tools" / "demo_tool.py",
        """
def demo_tool_handler(args):
    return args
""".lstrip(),
    )


class CodegraphTests(unittest.TestCase):
    def test_build_graph_json_shape_and_internal_edges(self) -> None:
        with TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _sample_repo(repo)

            from omh.codegraph import build_codegraph

            graph = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")

        self.assertEqual(graph["schema_version"], "omh_codegraph/v1")
        self.assertEqual(graph["generated_at"], "2026-01-01T00:00:00Z")
        self.assertEqual(graph["stats"]["parse_error_count"], 0)
        self.assertIn("Static local analysis is not execution/review/CI/merge evidence", graph["claim_boundary"])

        files = {record["path"]: record for record in graph["files"]}
        self.assertEqual(files["pkg/cli.py"]["kind"], "python")
        self.assertIn("package_script:demo", files["pkg/cli.py"]["entrypoint_tags"])
        self.assertIn("cli_command", files["src/commands/demo.py"]["entrypoint_tags"])
        self.assertIn("plugin_tool", files["src/plugin_bundle/omh/tools/demo_tool.py"]["entrypoint_tags"])
        self.assertIn("test", files["tests/test_core.py"]["entrypoint_tags"])

        cli_imports = {(item["kind"], item["module"], item.get("name")) for item in files["pkg/cli.py"]["imports"]}
        self.assertIn(("import", "os", None), cli_imports)
        self.assertIn(("from_import", "pkg.core", "Runner"), cli_imports)
        self.assertIn("pkg.cli.amain", files["pkg/cli.py"]["defines"])
        self.assertIn("pkg.cli.Cli.execute", files["pkg/cli.py"]["defines"])

        symbols = {record["qualified_name"]: record for record in graph["symbols"]}
        self.assertEqual(symbols["pkg.core.Runner"]["kind"], "class")
        self.assertEqual(symbols["pkg.cli.amain"]["kind"], "async_function")

        internal_imports = {
            (edge["from"], edge["to"])
            for edge in graph["edges"]
            if edge["kind"] == "imports_internal"
        }
        self.assertIn(("pkg/cli.py", "pkg/core.py"), internal_imports)

    def test_written_artifact_store_ignores_itself(self) -> None:
        with TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()
            _sample_repo(repo)
            # Only oh-my-hermes' own .gitignore lists `.omh/`. In any other
            # repository the artifact was untracked, so `git add -A` after a
            # codegraph build committed it.
            (repo / ".git").mkdir()

            status, _, stderr = run_cli(["codegraph", "build", "--repo", str(repo), "--write"])

            self.assertEqual(status, 0, stderr)
            self.assertEqual((repo / ".omh" / ".gitignore").read_text(encoding="utf-8"), "*\n")

    def test_written_artifact_outside_a_repository_gets_no_ignore_file(self) -> None:
        with TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()
            _sample_repo(repo)

            with patch("omh.system.paths.find_project_root", return_value=None):
                write_codegraph_artifact(build_codegraph(repo))

            self.assertTrue((repo / ".omh" / "codegraph" / "codegraph.json").exists())
            self.assertFalse((repo / ".omh" / ".gitignore").exists())

    def test_build_command_writes_artifact_and_prints_json(self) -> None:
        with TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _sample_repo(repo)

            status, stdout, stderr = run_cli(["codegraph", "build", "--repo", str(repo), "--write", "--json"])

            self.assertEqual(status, 0, stderr)
            self.assertEqual(stderr, "")
            payload = json.loads(stdout)
            artifact_path = repo.resolve() / ".omh" / "codegraph" / "codegraph.json"
            self.assertTrue(artifact_path.exists())
            written = json.loads(artifact_path.read_text(encoding="utf-8"))

        self.assertEqual(payload["schema_version"], "omh_codegraph/v1")
        self.assertEqual(written["schema_version"], "omh_codegraph/v1")
        self.assertEqual(payload["artifact_path"], str(artifact_path))
        self.assertEqual(written["artifact_path"], str(artifact_path))

    def test_summary_human_output_keeps_boundary_visible(self) -> None:
        with TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _sample_repo(repo)

            status, stdout, stderr = run_cli(["codegraph", "summary", "--repo", str(repo)], output_json=False)

        self.assertEqual(status, 0, stderr)
        self.assertEqual(stderr, "")
        self.assertIn("OMH codegraph summary", stdout)
        self.assertIn("Files:", stdout)
        self.assertIn("Static local analysis is not execution/review/CI/merge evidence", stdout)

    def test_handoff_context_is_compact_prepared_context(self) -> None:
        with TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _sample_repo(repo)

            status, stdout, stderr = run_cli(
                ["codegraph", "handoff", "--repo", str(repo), "--task", "update runner command", "--json"],
                output_json=False,
            )

        self.assertEqual(status, 0, stderr)
        self.assertEqual(stderr, "")
        payload = json.loads(stdout)
        self.assertEqual(payload["schema_version"], "omh_codegraph_context/v1")
        self.assertEqual(payload["task"], "update runner command")
        self.assertIn("Static local analysis is not execution/review/CI/merge evidence", payload["claim_boundary"])
        candidate_paths = {item["path"] for item in payload["focus_files"]}
        self.assertIn("pkg/core.py", candidate_paths)
        self.assertLessEqual(len(payload["focus_files"]), 12)
        self.assertLessEqual(len(payload["focus_symbols"]), 20)

    def test_latin1_module_preserves_symbols_and_imports(self) -> None:
        with TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "helper.py").touch()
            source = "# coding: latin-1\nimport helper\ndef greet(): return 'café'\n"
            (repo / "legacy.py").write_bytes(source.encode("latin-1"))

            from omh.codegraph import build_codegraph

            graph = build_codegraph(repo, use_cache=False)

        self.assertEqual(graph["warnings"], [])
        self.assertIn("legacy.greet", {symbol["qualified_name"] for symbol in graph["symbols"]})
        self.assertIn(
            {"from": "legacy.py", "to": "helper.py", "kind": "imports_internal"},
            graph["edges"],
        )

    def test_parse_errors_are_file_warnings_not_command_failures(self) -> None:
        with TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _write(repo / "good.py", "def ok():\n    return True\n")
            _write(repo / "broken.py", "def bad(:\n")

            status, stdout, stderr = run_cli(["codegraph", "build", "--repo", str(repo), "--json"])

        self.assertEqual(status, 0, stderr)
        self.assertEqual(stderr, "")
        payload = json.loads(stdout)
        files = {record["path"]: record for record in payload["files"]}
        self.assertEqual(payload["stats"]["parse_error_count"], 1)
        self.assertIn("parse_error", files["broken.py"])
        self.assertTrue(any("broken.py" in warning for warning in payload["warnings"]))
        self.assertIn("good.ok", files["good.py"]["defines"])

    def test_src_layout_package_dir_does_not_invent_omh_modules(self) -> None:
        with TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _write(
                repo / "pyproject.toml",
                """
[tool.setuptools.package-dir]
realpkg = "src/realpkg"
""".lstrip(),
            )
            _write(repo / "src" / "realpkg" / "core.py", "def run():\n    return 1\n")
            _write(repo / "src" / "realpkg" / "cli.py", "from .core import run\n\ndef main():\n    return run()\n")

            from omh.codegraph import build_codegraph

            graph = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")

        files = {record["path"]: record for record in graph["files"]}
        self.assertIn("realpkg.cli.main", files["src/realpkg/cli.py"]["defines"])
        self.assertNotIn("omh.realpkg.cli.main", files["src/realpkg/cli.py"]["defines"])
        self.assertIn(
            ("src/realpkg/cli.py", "src/realpkg/core.py"),
            {
                (edge["from"], edge["to"])
                for edge in graph["edges"]
                if edge["kind"] == "imports_internal"
            },
        )

    def test_package_dir_name_is_canonical_before_src_alias(self) -> None:
        with TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _write(
                repo / "pyproject.toml",
                """
[tool.setuptools.package-dir]
omh = "src"
""".lstrip(),
            )
            _write(repo / "src" / "codegraph" / "schema.py", "VALUE = 1\n")
            _write(repo / "src" / "codegraph" / "scanner.py", "from .schema import VALUE\n\ndef build():\n    return VALUE\n")

            from omh.codegraph import build_codegraph

            graph = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")

        files = {record["path"]: record for record in graph["files"]}
        self.assertIn("omh.codegraph.scanner.build", files["src/codegraph/scanner.py"]["defines"])
        self.assertNotIn("codegraph.scanner.build", files["src/codegraph/scanner.py"]["defines"])
        self.assertIn(
            ("src/codegraph/scanner.py", "src/codegraph/schema.py"),
            {
                (edge["from"], edge["to"])
                for edge in graph["edges"]
                if edge["kind"] == "imports_internal"
            },
        )

    def test_relative_imports_from_top_level_module_and_root_init(self) -> None:
        with TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _write(repo / "helper.py", "def run():\n    return 1\n")
            _write(repo / "app.py", "from .helper import run\n\ndef main():\n    return run()\n")
            _write(repo / "__init__.py", "from .helper import run\n")

            graph = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")

        files = {record["path"]: record for record in graph["files"]}
        app_imports = {(item["kind"], item["module"], item.get("name")) for item in files["app.py"]["imports"]}
        init_imports = {(item["kind"], item["module"], item.get("name")) for item in files["__init__.py"]["imports"]}
        self.assertIn(("from_import", "helper", "run"), app_imports)
        self.assertIn(("from_import", "helper", "run"), init_imports)

        internal_imports = {
            (edge["from"], edge["to"])
            for edge in graph["edges"]
            if edge["kind"] == "imports_internal"
        }
        self.assertIn(("app.py", "helper.py"), internal_imports)
        self.assertIn(("__init__.py", "helper.py"), internal_imports)

    def test_scanner_skips_python_symlink_files(self) -> None:
        with TemporaryDirectory() as tmp, TemporaryDirectory() as outside_tmp:
            repo = Path(tmp)
            outside = Path(outside_tmp) / "outside.py"
            outside.write_text("def outside_symbol():\n    return True\n", encoding="utf-8")
            try:
                (repo / "linked.py").symlink_to(outside)
            except (NotImplementedError, OSError) as exc:
                self.skipTest(f"symlink creation unavailable: {exc}")
            _write(repo / "inside.py", "def inside_symbol():\n    return True\n")

            from omh.codegraph import build_codegraph

            graph = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")

        paths = {record["path"] for record in graph["files"]}
        qualified_names = {symbol["qualified_name"] for symbol in graph["symbols"]}
        self.assertEqual(paths, {"inside.py"})
        self.assertIn("inside.inside_symbol", qualified_names)
        self.assertNotIn("linked.outside_symbol", qualified_names)
        self.assertTrue(any("skipped_symlink: linked.py" in warning for warning in graph["warnings"]))

    def test_build_write_filesystem_error_is_cli_error_not_traceback(self) -> None:
        with TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _write(repo / "keep.py", "def keep():\n    return True\n")
            (repo / ".omh").write_text("not a directory", encoding="utf-8")

            status, stdout, stderr = run_cli(["codegraph", "build", "--repo", str(repo), "--write"])

        self.assertNotEqual(status, 0)
        self.assertEqual(stdout, "")
        self.assertIn("omh:", stderr)
        self.assertNotIn("Traceback", stderr)

    def test_scanner_excludes_runtime_and_build_directories(self) -> None:
        with TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _write(repo / "keep.py", "def keep():\n    return True\n")
            for rel_path in (
                ".git/ignored.py",
                ".venv/ignored.py",
                "venv/ignored.py",
                "__pycache__/ignored.py",
                ".mypy_cache/ignored.py",
                ".pytest_cache/ignored.py",
                ".ruff_cache/ignored.py",
                ".omh/codegraph/ignored.py",
                "node_modules/ignored.py",
                "dist/ignored.py",
                "build/ignored.py",
            ):
                _write(repo / rel_path, "def ignored():\n    return False\n")

            from omh.codegraph import build_codegraph

            graph = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")

        paths = {record["path"] for record in graph["files"]}
        self.assertEqual(paths, {"keep.py"})

    def test_codegraph_command_is_wired_into_root_help(self) -> None:
        help_text = build_parser().format_help()

        self.assertIn("codegraph", help_text)
        self.assertIn("Build static local codegraph artifacts", help_text)


class TestPathNoiseTests(unittest.TestCase):
    """#4185: test paths stay behind production paths in compact summaries."""

    def test_summary_lists_production_entrypoints_before_test_entrypoints_under_the_cap(self) -> None:
        from omh.codegraph import summarize_codegraph

        with TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _write(repo / "src" / "commands" / "demo.py", "def cmd_demo(args):\n    return 0\n")
            # Sorted by path these test files come first and fill the 20-entry
            # cap, pushing the only production entrypoint out of the summary.
            _write(repo / "aaa" / "test_case.py", "def test_case():\n    assert True\n")
            for index in range(23):
                _write(repo / "aaa" / f"test_more_{index:02d}.py", "def test_more():\n    assert True\n")

            graph = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")
            summary = summarize_codegraph(graph)

        paths = [record["path"] for record in summary["entrypoint_files"]]
        self.assertEqual(paths[0], "src/commands/demo.py", paths)
        self.assertEqual(paths[1], "aaa/test_case.py", paths)
        self.assertEqual(summary["entrypoint_file_count"], 25)
        self.assertEqual(len(paths), 20)
        self.assertIn("test", summary["entrypoint_files"][1]["entrypoint_tags"])

    def test_uniform_handoff_ranks_production_ahead_of_a_test_module(self) -> None:
        from omh.codegraph import build_handoff_context

        with TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _write(repo / "pkg" / "core.py", "def persist(value):\n    return value\n")
            _write(repo / "pkg" / "app.py", "import pkg.core\n\ndef run():\n    return pkg.core.persist(1)\n")
            _write(repo / "tests" / "test_fixtures.py", "def build():\n    return 1\n")
            _write(
                repo / "tests" / "test_one.py",
                "import tests.test_fixtures\n\ndef test_one():\n    return tests.test_fixtures.build()\n",
            )
            _write(
                repo / "tests" / "test_two.py",
                "import tests.test_fixtures\n\ndef test_two():\n    return tests.test_fixtures.build()\n",
            )

            graph = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")
            # No term matches and no changed path: the restart is uniform, and
            # the test module two files import outranks production on rank.
            unseeded = build_handoff_context(graph, task="zzz qqq")
            seeded = build_handoff_context(graph, task="test_fixtures build")

        unseeded_paths = [record["path"] for record in unseeded["focus_files"]]
        self.assertEqual(unseeded_paths[:2], ["pkg/core.py", "pkg/app.py"], unseeded_paths)
        # A task that names the test module still ranks it first.
        self.assertEqual(seeded["focus_files"][0]["path"], "tests/test_fixtures.py")

    def test_e2e_directory_counts_as_a_test_path_in_the_uniform_ranking(self) -> None:
        from omh.codegraph import build_handoff_context

        with TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _write(repo / "src" / "cli" / "__init__.py", "def main():\n    return 0\n")
            _write(repo / "e2e" / "helpers.py", "def drive():\n    return 1\n")
            _write(repo / "e2e" / "flow_a.py", "import e2e.helpers\n\ndef flow():\n    return e2e.helpers.drive()\n")
            _write(repo / "e2e" / "flow_b.py", "import e2e.helpers\n\ndef flow():\n    return e2e.helpers.drive()\n")

            graph = build_codegraph(repo, generated_at="2026-01-01T00:00:00Z")
            context = build_handoff_context(graph, task="zzz qqq")

        paths = [record["path"] for record in context["focus_files"]]
        self.assertEqual(paths[0], "src/cli/__init__.py", paths)
        self.assertLess(paths.index("src/cli/__init__.py"), paths.index("e2e/helpers.py"), paths)


if __name__ == "__main__":
    unittest.main()
