"""The CI step that runs the tests which need Hermes: a test that does not run there counts as a failure."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from _local_package import load_local_package

load_local_package()

REPO = Path(__file__).resolve().parents[1]
RUNNER = REPO / "tools" / "run_hermes_tests.py"
WORKFLOW = REPO / ".github" / "workflows" / "hermes-compatibility.yml"


class RunHermesTestsTests(unittest.TestCase):
    def run_case(self, body: str, *, hermes: bool = True) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "hermes" / "gateway").mkdir(parents=True)
            if hermes:
                (root / "hermes" / "gateway" / "__init__.py").touch()
            (root / "tests").mkdir()
            (root / "tests" / "test_sample.py").write_text(
                f"import os, unittest\nimport gateway, omh\nclass T(unittest.TestCase):\n    def test_it(self):\n        {body}\n", encoding="utf-8")
            with zipfile.ZipFile(root / "omh.whl", "w") as wheel:
                wheel.writestr("omh/__init__.py", "BUILT = True\n")
            return subprocess.run(
                [sys.executable, "-P", str(RUNNER), "--hermes-root", str(root / "hermes"), "--hermes-python", sys.executable, "--omh-wheel",
                 str(root / "omh.whl"), "--tests", str(root / "tests"), "test_sample"], capture_output=True, text=True, timeout=60)

    def test_only_a_run_without_a_failure_or_a_skip_passes(self) -> None:
        for body, code in (("self.assertTrue(omh.BUILT)", 0), ("self.fail()", 1), ("self.skipTest('no Hermes')", 1)):
            with self.subTest(body=body):
                done = self.run_case(body)
                self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        self.assertIn("no Hermes", done.stdout + done.stderr)

    def test_the_named_hermes_has_to_be_the_one_that_runs(self) -> None:
        self.assertEqual(self.run_case("pass", hermes=False).returncode, 1)

    def test_a_test_runs_in_a_home_of_its_own_outside_the_repository(self) -> None:
        done = self.run_case(f"self.assertFalse(os.getcwd().startswith({str(REPO)!r})); self.assertNotEqual(os.environ['HOME'], {str(Path.home())!r})")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_the_workflow_runs_every_module_that_needs_hermes(self) -> None:
        runner = RUNNER.read_text(encoding="utf-8")
        for path in (REPO / "tests").glob("test_*.py"):
            if path != Path(__file__) and "BoardCase" in path.read_text(encoding="utf-8"):
                self.assertIn(f'"{path.stem}"', runner)
        jobs = WORKFLOW.read_text(encoding="utf-8").split("\n  matrix-host:", 1)
        for job in jobs:
            self.assertEqual(job.count('python "$GITHUB_WORKSPACE/tools/run_hermes_tests.py"'), 1)
        self.assertIn("if: matrix.omh == 'candidate'", jobs[1])


if __name__ == "__main__":
    unittest.main()
