"""A test run keeps its receipt in ordinary shell shapes, and a hidden failure never earns one."""
from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from omh.plugin_bundle.omh import turn_truth

PASSING = "import unittest\nclass T(unittest.TestCase):\n    def test_it(self):\n        pass\n"
FAILING = PASSING.replace("pass\n", "self.fail('x')\n")
SKIPPED = PASSING.replace("pass\n", "self.skipTest('x')\n")
EMPTY = "import unittest\n"
XFAIL = FAILING.replace("    def test_it", "    @unittest.expectedFailure\n    def test_it")

# {run} is the test command.
SHAPES = (
    "P=/x; {run}",
    "P=/x\n{run}",
    "cd .\n{run}",
    "cd .; {run}",
    "set -e\ncd .\n{run}",
    "set -e; {run}",
    "git --version; {run}",
    "{run} 2>&1 | tail -5",
    "{run} 2>&1 | tail -n 3",
    "cd . && {run} 2>&1 | tail -5",
    "{run} 2>&1; echo done",
    "{run} 2>&1\necho done",
    "{run} 2>&1 | tail -5; echo \"exit=$?\"",
    "PY={py}\n$PY -m unittest test_case 2>&1; echo \"unittest_exit=$?\"",
    "export PY={py}; \"$PY\" -B -m unittest test_case 2>&1 | tail -n 5",
    "{py} -B -u -m unittest test_case",
    "{run} > t.log 2>&1; echo \"test_rc=$?\"; tail -n 5 t.log",
    "{run} 2>&1; {py} --version",
)
# The runner is hidden, may not have run, or another command could have printed the summary.
NEVER = (
    "{run} || true",
    "{run} 2>&1 | head -2",
    "{run} 2>&1 | grep Ran",
    "{run} >/dev/null 2>&1; echo OK",
    "{run} 2>&1 | tail -0; echo done",
    "{run} &\necho done",
    "exit 0\n{run}",
    "echo \"{run}\"; echo done",
    "cat <<EOF\n{run}\nEOF",
    "{run} > t.log 2>&1; echo done",
    "{run} > t.log 2>&1; tail -n 1 t.log",
    "$PY -m unittest test_case; echo done",
    "{run} 2>/dev/null",
    "PYTEST_ADDOPTS=--collect-only {py} -B -m pytest -q test_case.py",
    "{py} -B -m pytest --setup-only test_case.py",
    # Each of these once earned a receipt for a failed or unrun runner.
    "mkdir -p sub; {run} > t.log 2>&1; cd sub; tail -n 3 t.log",
    "{run} > 1t.log 2>&1; tail -n 3 t.log",
    "LOG=a.log; {run} > $LOG 2>&1; LOG=b.log; tail -n 3 $LOG",
    "command {run}; {run} >/dev/null 2>&1; echo $?; tail -n 3 /dev/null",
    "{run} >/dev/null 2>&1; printf '1 passed in 0.01s\\n'",
    "{run} >/dev/null 2>&1; echo '1 passed in 0.01s'",
    "false && {run} > t.log 2>&1; tail -n 3 t.log",
    ". ./stop.sh; {run}",
    "source ./stop.sh; {run}",
    "builtin exit 0; {run}",
    "PY={py}; PY=true; $PY -m unittest test_case; echo done",
    "{run} --help; echo done",
    "PYTEST_ADDOPTS=--collect-only {run}; echo done",
    "{py} -m pytest --version; echo done",
    "{py} -m pytest --setup-only test_case.py; echo done",
    "{py} -m pytest -qq -s --tb=no --no-summary test_case.py 2>&1 | tail -n 5",
    "{run}; echo 'Ran 1 test in 0s'; echo; echo OK",
    "{run} 2>&1 | tail -n 3 0",
    "{run} > ro.log 2>&1; tail -n 3 ro.log",
    "{run} > t.log 2>&1; cat b.log t.log",
    "trap 'exit 0' EXIT && {run}",
    "{run} >/dev/null 2>&1 && echo done",
    "{run} > t.log 2>&1 && echo done",
    "echo $'it\\'s' # ' && {run}",
    ". ./stop.sh && {run}",
    "eval exit 0 && {run}",
    "F=--collect-only && {py} -m pytest -q $F test_case.py",
    "export PYTEST_ADDOPTS=--collect-only && {py} -B -m pytest -q test_case.py",
    "{py} -B -m pytest -q -o addopts=--collect-only test_case.py",
)


@unittest.skipIf(shutil.which("bash") is None, "needs bash")
class ReceiptCommandShapeTests(unittest.TestCase):
    def _receipts(self, body: str, shape: str) -> tuple:
        turn_truth.reset_for_tests()
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "test_case.py").write_text(body)
            Path(tmp, "stop.sh").write_text("exit 0\n")
            # A stale passing log, for the shapes that read the wrong file.
            Path(tmp, "ro.log").write_text("Ran 1 test in 0.001s\n\nOK\n")
            Path(tmp, "ro.log").chmod(0o444)
            Path(tmp, "0").write_text("Ran 1 test in 0.001s\n\nOK\n")
            for log in ("t.log", "b.log"):
                Path(tmp, log).write_text("Ran 1 test in 0.001s\n\nOK\n")
            py = shlex.quote(sys.executable)
            command = shape.format(py=py, run=f"{py} -m unittest test_case")
            done = subprocess.run(["bash", "-c", command], cwd=tmp, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, timeout=60)
        turn_truth.record_tool({
            "session_id": "s", "turn_id": "t", "tool_name": "terminal", "args": {"command": command},
            "result": json.dumps({"output": done.stdout, "exit_code": done.returncode}), "status": "ok",
        })
        truth = turn_truth.get("s", "t")
        return tuple(r for r in truth.receipts.test_checks if r.exit_code == 0) if truth else ()

    def test_passing_run_earns_a_receipt(self) -> None:
        for shape in SHAPES:
            with self.subTest(shape=shape):
                self.assertTrue(self._receipts(PASSING, shape))

    def test_failed_zero_or_skipped_run_earns_none(self) -> None:
        for body in (FAILING, EMPTY, SKIPPED, XFAIL):
            for shape in SHAPES + NEVER:
                with self.subTest(body=body, shape=shape):
                    self.assertEqual(self._receipts(body, shape), ())

    def test_hidden_or_unrun_runner_earns_none(self) -> None:
        for shape in NEVER:
            with self.subTest(shape=shape):
                self.assertEqual(self._receipts(PASSING, shape), ())

    def test_pytest_that_exits_mid_run_or_only_xfails_earns_none(self) -> None:
        stopped = "import pytest\ndef test_a():\n    pass\ndef test_b():\n    pytest.exit('down', returncode=2)\n"
        xfail = "import pytest\n@pytest.mark.xfail\ndef test_a():\n    assert False\n"
        run = "{py} -B -m pytest -q test_case.py"
        for shape in (run + '; echo "exit $?"', run + " 2>&1 | tail -5"):
            self.assertEqual(self._receipts(stopped, shape), ())
        self.assertEqual(self._receipts(xfail, "{py} -B -m pytest test_case.py"), ())

    def test_quiet_pytest_that_only_skipped_earns_none(self) -> None:
        self.assertEqual(self._receipts(SKIPPED, "{py} -B -m pytest -qq test_case.py"), ())
        self.assertTrue(self._receipts(PASSING, "{py} -B -m pytest -qq test_case.py"))

    def test_one_visible_pass_does_not_cover_a_second_hidden_run(self) -> None:
        shape = "{run} 2>&1; {run} 2>&1 | tail -0; echo done"
        self.assertEqual(self._receipts(PASSING, shape), ())


class ForeignRunnerZeroTests(unittest.TestCase):
    def test_a_cargo_or_ctest_run_that_ran_nothing_earns_no_receipt(self) -> None:
        for command, output in (
            ("cargo test", "running 0 tests\n\ntest result: ok. 0 passed; 0 failed; 0 ignored"),
            ("ctest -N", "Test #1: a\n\nTotal Tests: 1"),
        ):
            turn_truth.reset_for_tests()
            turn_truth.record_tool({"session_id": "s", "turn_id": "t", "tool_name": "terminal",
                                    "args": {"command": command},
                                    "result": json.dumps({"output": output, "exit_code": 0}), "status": "ok"})
            truth = turn_truth.get("s", "t")
            self.assertFalse(truth and any(r.exit_code == 0 for r in truth.receipts.test_checks), command)


if __name__ == "__main__":
    unittest.main()