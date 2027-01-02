#!/usr/bin/env python3
"""Run the tests that need a real Hermes, and fail when one of them is skipped.

A CI helper, not a product feature. The unit-test jobs have no Hermes, so these tests skip there. Here each module runs in a process of its own
with the interpreter and the source of one Hermes checkout, the OMH of a built wheel, a temporary home and a working directory outside the
repository, whose own `tools` package would otherwise hide Hermes' one. No variable of the caller but PATH and the like is passed on.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

MODULES = ("test_main_session", "test_main_session_in_chat", "test_main_session_pr_delivery_handoff", "test_perennial_tools", "test_desktop_reply_authorship", "test_handover_answer_binding", "test_handover_answer_clarification", "test_everyday_requests", "test_open_goals", "test_native_question_watch", "test_cron_repair", "test_stewardship", "test_stewardship_resilience", "test_stewardship_wip", "test_outcome_card", "test_card_contract")
CHILD = """
import os, sys, threading, unittest
parent = os.dup(0)  # held open by the runner; its end means the runner is gone
null = os.open(os.devnull, os.O_RDONLY)
os.dup2(null, 0)
os.close(null)
def exit_with_runner():
    os.read(parent, 1)
    os._exit(1)
threading.Thread(target=exit_with_runner, daemon=True).start()
hermes, omh, tests, module = sys.argv[1:]
sys.path[:0] = [tests, omh, hermes]
import gateway, omh as package
for found, root in ((gateway, hermes), (package, omh)):
    if not (found.__file__ or "").startswith(root):
        sys.exit(f"{found.__name__} comes from {found.__file__}, not from {root}")
result = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromName(module))
for test, reason in result.skipped:
    print(f"SKIPPED {test}: {reason}")
sys.exit(not result.testsRun or bool(result.skipped) or not result.wasSuccessful())
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes-root", type=Path, required=True)
    parser.add_argument("--hermes-python", type=Path, required=True, help="the interpreter with Hermes' dependencies")
    parser.add_argument("--omh-wheel", type=Path, required=True)
    parser.add_argument("--tests", type=Path, default=Path(__file__).resolve().parents[1] / "tests")
    parser.add_argument("modules", nargs="*", default=MODULES)
    args = parser.parse_args()
    hermes, python, failed = args.hermes_root.resolve(), args.hermes_python.absolute(), []  # not resolved: a venv is known by its link
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory).resolve()
        with zipfile.ZipFile(args.omh_wheel) as wheel:
            wheel.extractall(work / "omh")
        for module in args.modules:
            home = work / module
            (home / ".hermes").mkdir(parents=True)
            env = {name: os.environ[name] for name in ("PATH", "LANG", "LC_ALL", "OMH_TEST_RUN_TMP", "SYSTEMROOT") if name in os.environ}
            env |= {"HOME": str(home), "HERMES_HOME": str(home / ".hermes"),
                    "HERMES_KANBAN_HOME": str(home / ".hermes"), "OMH_HOME": str(home / ".omh"),
                    "TMPDIR": str(home), "TEMP": str(home), "TMP": str(home), "PYTHONSAFEPATH": "1", "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONPATH": str(hermes), "HERMES_DISABLE_LAZY_INSTALLS": "1",
                    "OMH_TEST_HERMES_STOCK_REPO": str(hermes), "OMH_TEST_HERMES_STOCK_PYTHON": str(python)}
            print(f"== {module}", flush=True)
            command = [str(python), "-c", CHILD, str(hermes), str(work / "omh"), str(args.tests.resolve()), module]
            with subprocess.Popen(command, cwd=home, env=env, stdin=subprocess.PIPE) as child:
                try:
                    if child.wait():
                        failed.append(module)
                finally:
                    child.kill()  # an interrupted run leaves no child writing into its removed directory
    print(f"failed or skipped: {', '.join(failed)}" if failed else "every test ran and passed")
    return bool(failed)


if __name__ == "__main__":
    _tests_dir = str(Path(__file__).resolve().parents[1] / "tests")
    if _tests_dir not in sys.path:
        sys.path.insert(0, _tests_dir)
    import _run_temp  # noqa: F401  (private temp directory for this run)

    sys.exit(main())
