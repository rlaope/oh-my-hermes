"""Run the distributed regression witness against disposable local repositories."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from _assertions import assert_fields
from _platform_support import requires_posix

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "src/skills/verification_gate_toolkit/scripts/witness.py"
CMD = f'"{sys.executable}" test_value.py'
TEST = 'from value import value\nassert value == 2, "wrong value"\n'


class WitnessTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Witness Test")
        self.git("config", "user.email", "witness@example.org")
        self.base = self.commit({"value.py": "value = 1\n"})
        self.addCleanup(self.check_checkout)

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True).strip()

    def commit(self, files):
        for name, data in files.items():
            path = self.repo / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(data, encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def check_checkout(self):
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.git("worktree", "list", "--porcelain").count("worktree "), 1)

    def invoke(self, code, *args, cmd=CMD, ref="HEAD", repo=None):
        argv = [sys.executable, str(SCRIPT), ref, "--repo", str(repo or self.repo)]
        if cmd is not None:
            argv.extend(["--cmd", cmd])
        result = subprocess.run([*argv, *args], cwd=self.root, text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertTrue(result.stderr)
        if code == 4:
            self.assertEqual(result.stdout, "")
            return result.stderr
        receipt = json.loads(result.stdout)
        directory = (Path(args[args.index("--receipt-dir") + 1]) if "--receipt-dir" in args
                     else self.repo / ".git/omh-witness")
        saved = directory / (self.git("rev-parse", ref) + ".json")
        self.assertEqual(json.loads(saved.read_text(encoding="utf-8")), receipt)
        self.assertEqual(receipt["verdict"], ("witnessed", "first_run_pass", "not_a_witness", "fix_still_red")[code])
        return receipt

    def test_witnessed_receipt(self):
        fix = self.commit({"value.py": "value = 2\n", "test_value.py": TEST})
        self.assertEqual(self.invoke(0, "--expect", "wrong v.lue"), {
            "schema": "regression_witness/v1", "base": self.base, "fix": fix,
            "cmd": CMD, "test_files": ["test_value.py"], "expect": "wrong v.lue",
            "base_exit": 1, "fix_exit": 0, "verdict": "witnessed",
        })

    def test_unrelated_stale_worktree_is_preserved(self):
        self.commit({"test_value.py": "assert True\n"})
        stale = self.root / "unrelated"
        self.git("worktree", "add", "-q", "--detach", str(stale))
        parked = stale.rename(self.root / "parked")
        before = self.git("worktree", "list", "--porcelain")
        try:
            self.invoke(1)
            self.assertEqual(self.git("worktree", "list", "--porcelain"), before)
        finally:
            parked.rename(stale)
            self.git("worktree", "remove", str(stale))

    def test_expect_only_searches_output_tail(self):
        test = (
            'from value import value\n'
            'if value == 1:\n'
            '    print("discarded symptom", flush=True)\n'
            '    print("x" * (1 << 20), flush=True)\n'
            '    raise SystemExit("retained symptom")\n'
        )
        self.commit({"value.py": "value = 2\n", "test_value.py": test})
        self.invoke(2, "--expect", "discarded symptom")
        self.invoke(0, "--expect", "retained symptom")

    def test_early_infra_survives_tail_truncation_and_chunk_split(self):
        for padding in (0, 65536 - len("Import")):
            with self.subTest(padding=padding):
                test = (
                    'from value import value\n'
                    'if value == 1:\n'
                    f'    print("x" * {padding} + "ImportError" + "x" * (1 << 21), flush=True)\n'
                    '    raise SystemExit("retained symptom")\n'
                )
                self.commit({"value.py": "value = 2\n", "test_value.py": test})
                receipt = self.invoke(2, "--base", self.base, "--expect", "retained symptom")
                self.assertEqual((receipt["base_exit"], receipt["fix_exit"]), (1, 0))

    @requires_posix
    def test_expect_timeout_is_a_usage_error(self):
        test = 'from value import value\nif value == 1: raise SystemExit("a" * 100 + "!")\n'
        self.commit({"value.py": "value = 2\n", "test_value.py": test})
        error = self.invoke(4, "--expect", "^(a+)+$")
        self.assertIn("--expect regex timed out", error)
        self.assertFalse((self.repo / ".git/omh-witness").exists())

    def test_oversized_test_blob_is_a_usage_error(self):
        self.commit({"test_value.py": "#" + "x" * (8 << 20)})
        self.invoke(4)

    @requires_posix
    def test_receipt_symlink_is_rejected_before_creating_children(self):
        self.commit({"test_value.py": "assert True\n"})
        link = self.root / "link"
        link.symlink_to(self.repo, target_is_directory=True)
        for directory in (link, link / "nested"):
            self.invoke(4, "--receipt-dir", str(directory))
        self.assertFalse((self.repo / "nested").exists())

    def test_first_run_pass(self):
        self.commit({"test_value.py": "assert True\n"})
        self.invoke(1)

    def test_zero_tests_on_either_side_cannot_count_as_green(self):
        for value, side in ((1, "base"), (2, "fix")):
            with self.subTest(side=side):
                # TextTestRunner reproduces the zero exit of an empty suite on Python 3.11.
                self.commit({"value.py": "value = 2\n", "test_value.py": (
                    'from value import value\nimport unittest\n'
                    f'if value == {value}:\n'
                    '    unittest.TextTestRunner().run(unittest.TestSuite())\n'
                    'else:\n'
                    '    assert value == 2, "wrong value"\n'
                )})
                receipt = self.invoke(2, "--base", self.base, "--expect", "wrong value")
                self.assertEqual(receipt[side + "_reason"], "no_tests_ran")
                self.assertEqual(receipt[side + "_exit"], 0)

    def test_skipping_the_regression_on_the_fix_is_not_a_witness(self):
        self.commit({"value.py": "value = 2\n", "test_value.py": (
            'from value import value\nimport unittest\n'
            'class Check(unittest.TestCase):\n'
            '    @unittest.skipIf(value == 2, "unavailable")\n'
            '    def test_value(self): self.assertEqual(value, 2, "wrong value")\n'
            'unittest.main()\n'
        )})
        receipt = self.invoke(2, "--expect", "wrong value")
        assert_fields(self, receipt, fix_exit=0, fix_reason="all_tests_skipped")

    def test_a_skipped_class_does_not_hide_that_every_test_was_skipped(self):
        # A skipped `setUpClass` adds a skip and no test: "Ran 1 test", "skipped=2".
        self.commit({"value.py": "value = 2\n", "test_value.py": (
            'import unittest\nfrom value import value\n'
            'class Whole(unittest.TestCase):\n'
            '    @classmethod\n'
            '    def setUpClass(cls):\n'
            '        if value == 2: raise unittest.SkipTest("not here")\n'
            '    def test_other(self): pass\n'
            'class Value(unittest.TestCase):\n'
            '    def test_value(self):\n'
            '        if value == 2: self.skipTest("not here")\n'
            '        self.fail("wrong value")\n'
            'unittest.main()\n'
        )})
        receipt = self.invoke(2, "--expect", "wrong value")
        self.assertEqual(receipt["fix_reason"], "all_tests_skipped")

    def test_mixed_skips_and_an_earlier_quoted_summary_still_run_the_regression(self):
        self.commit({"value.py": "value = 2\n", "test_value.py": (
            'from value import value\nimport unittest\n'
            'print("Ran 0 tests in 0.001s\\n\\nOK", flush=True)\n'
            'class Check(unittest.TestCase):\n'
            '    def test_other(self): self.skipTest("unavailable")\n'
            '    def test_value(self): self.assertEqual(value, 2, "wrong value")\n'
            'unittest.main()\n'
        )})
        self.invoke(0, "--expect", "wrong value")

    def test_pytest_summaries_distinguish_a_skip_only_run_from_partial_skips(self):
        for summary, expected in (
            ("no tests ran in 0.01s", "no_tests_ran"),
            ("==== 2 skipped in 0.02s ====", "all_tests_skipped"),
            ("1 passed, 1 skipped in 0.02s", None),
        ):
            with self.subTest(summary=summary):
                self.commit({"value.py": "value = 2\n", "test_value.py": TEST + f'print({summary!r})\n'})
                receipt = self.invoke(2 if expected else 0, "--base", self.base)
                self.assertEqual(receipt.get("fix_reason"), expected)

    def test_import_error_is_not_a_witness(self):
        self.commit({"value.py": "added = 2\n", "test_value.py": "from value import added\n"})
        self.invoke(2, "--expect", "ImportError")

    def test_collection_and_infrastructure_errors_are_not_witnesses(self):
        for error in ("ModuleNotFoundError", "Cannot find module", "no tests ran", "SyntaxError",
                      "IndentationError", "compile error", "ERROR collecting tests/test_value.py"):
            with self.subTest(error=error):
                test = f"from value import value\nif value == 1: raise SystemExit({error!r})\n"
                self.commit({"value.py": "value = 2\n", "test_value.py": test})
                self.invoke(2, "--base", self.base)

    def test_missing_symptom(self):
        self.commit({"value.py": "value = 2\n", "test_value.py": TEST})
        self.invoke(2, "--expect", "different symptom")

    def test_fix_still_red(self):
        self.commit({"test_value.py": TEST})
        self.invoke(3)

    def test_usage_errors(self):
        self.commit({"value.py": "value = 2\n"})
        self.invoke(4)
        self.invoke(4, ref="missing")
        self.invoke(4, repo=self.root)
        self.invoke(4, cmd=None)
        self.commit({"test_value.py": TEST})
        for args in [("--base", "missing"), ("--expect", "["), ("--tests", "missing"),
                     ("--tests", "../value.py"), ("--tests", str(self.repo / "value.py"))]:
            with self.subTest(args=args):
                self.invoke(4, *args)

    def test_explicit_file_base_and_receipt_directory(self):
        self.commit({"value.py": "value = 2\n"})
        self.commit({"check.py": TEST})
        receipt = self.invoke(0, "--tests", "check.py", "--base", self.base,
                              "--receipt-dir", str(self.root / "receipts"), cmd=CMD.replace("test_value", "check"))
        self.assertEqual(receipt["test_files"], ["check.py"])
        self.assertEqual(receipt["base"], self.base)

    def test_explicit_file_adds_to_discovery_and_preserves_bytes(self):
        (self.repo / "fixture.bin").write_bytes(bytes(range(256)))
        test = (
            'from pathlib import Path\n'
            'assert Path("fixture.bin").read_bytes() == bytes(range(256))\n'
            'Path("scratch").write_text("temporary")\n'
        )
        self.commit({"test_value.py": test})
        receipt = self.invoke(1, "--tests", "fixture.bin")
        self.assertEqual(receipt["test_files"], ["fixture.bin", "test_value.py"])

    def test_modified_and_nested_tests(self):
        self.commit({"test_value.py": "assert True\n"})
        names = ["x_test.py", "app.spec.js", "app.test.ts", "tests/a b", "src/__tests__/data"]
        self.commit({"test_value.py": TEST, "value.py": "value = 2\n", **dict.fromkeys(names, "fixture")})
        self.assertEqual(self.invoke(0)["test_files"], sorted([*names, "test_value.py"]))

    @requires_posix
    def test_symlink_parent_cannot_escape_base(self):
        outside = self.root / "outside"
        outside.mkdir()
        link = self.repo / "tests"
        link.symlink_to(outside)
        self.commit({})
        link.unlink()
        self.commit({"tests/escape": "data"})
        self.invoke(4)
        self.assertEqual(list(outside.iterdir()), [])

    def test_timeout_is_red_and_cleaned_up(self):
        self.commit({"test_value.py": "import time\ntime.sleep(10)\n"})
        receipt = self.invoke(3, "--timeout", "0.2")
        assert_fields(self, receipt, fix_reason="timeout", base_reason="timeout")

    def test_only_base_times_out(self):
        self.commit({"value.py": "value = 2\n", "test_value.py":
                     "from value import value\nimport time\nif value == 1: time.sleep(10)\n"})
        # The same bound covers shell and interpreter startup on the passing side.
        # Give that control room to launch while the base still exceeds the bound.
        receipt = self.invoke(2, "--timeout", "5")
        assert_fields(self, receipt, base_reason="timeout", base_exit=124, fix_exit=0)
