"""A card's check has to fail on the project as it is (`chat_card.already_passes`). A changed wish is in test_main_session."""

from __future__ import annotations

import contextlib
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from omh.plugin_bundle.omh import chat_card

TEST = "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_it(self):\n        {}\n"


def card(*commands: str) -> str:
    marks = "\n".join(f"- `{command}`" for command in commands)
    return f"Goal: g\nConstraints: none\nDone when:\n{marks}\nEvidence: the run\nKnown facts: none"


class CheckTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.project = Path(folder.name).resolve() / "shop"
        files = {"README.md": "hello\n", "tests/__init__.py": "", "tests/test_green.py": TEST.format("pass"),
                 "tests/test_red.py": TEST.format("self.fail()"), "tests/test_tmp.py": TEST.format("open('/tmp/x')"), "run.py": ""}
        for name, text in files.items():
            (self.project / name).parent.mkdir(parents=True, exist_ok=True)
            (self.project / name).write_text(text, encoding="utf-8")
        for argv in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "start"]):
            subprocess.run(["git", *argv], cwd=self.project, check=True, capture_output=True)

    def why(self, *commands: str) -> str:
        return chat_card.already_passes(card(*commands), self.project)

    def test_a_check_that_passes_before_the_work_is_named(self) -> None:
        for command in ("test -s README.md", "grep -q hello README.md", "python3 -m unittest tests.test_green", "python3 run.py"):
            with self.subTest(command=command):
                self.assertIn(f"`{command}`", self.why(command))

    def test_a_check_does_not_fail_for_packages_git_does_not_hold(self) -> None:
        (self.project / "run.py").write_text("open('node_modules/pad.js')\n", encoding="utf-8")
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "use it"], cwd=self.project, check=True)
        self.assertEqual(self.why("python3 run.py"), "", "not installed: it fails today")
        (self.project / "node_modules").mkdir()
        (self.project / "node_modules/pad.js").touch()
        self.assertIn("passes today", self.why("python3 run.py"))

    def test_a_look_for_what_has_to_go_is_refused_beside_a_good_check(self) -> None:
        for command in ("grep -rn /tmp tests", "git grep -n /tmp", "ls README.md"):
            with self.subTest(command=command):
                self.assertIn(f"`{command}`", self.why("test -s docs/new.md", command))

    def test_a_name_in_code_marks_is_no_script(self) -> None:
        for name in ("./empty", "./tests", "./README.md", "./a/one.txt"):
            with self.subTest(name=name):
                self.assertIn(f"`{name}`", self.why("pytest tests/test_new.py::test_empty_folders_are_kept", name))
        (self.project / "check").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        self.assertEqual(self.why("test -s docs/new.md", "./check"), "", "a script that is there needs no ending")

    def test_a_check_that_fails_today_is_taken(self) -> None:
        for command in ("test -s docs/new.md", "grep -q goodbye README.md", "pytest tests/test_new.py", "./check.sh", "python3 new.py",
                        "pytest tests/test_green.py::T::test_new", "python3 -m unittest tests.test_new", "python3 -m unittest tests.test_red",
                        "npx jest web/new.test.js"):
            with self.subTest(command=command):
                self.assertEqual(self.why(command), "")
        self.assertEqual(self.why("python3 -m unittest tests.test_green", "pytest tests/test_new.py"), "", "the old tests may ride along")

    def test_a_check_nobody_saw_fail_is_no_check(self) -> None:
        (self.project / "tests/test_green.py").write_text(TEST.format("__import__('time').sleep(9)"), encoding="utf-8")
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "slow"], cwd=self.project, check=True)
        with mock.patch.object(chat_card, "_SECONDS", 2.0):
            self.assertIn("tests.test_green", self.why("python3 -m unittest tests.test_green"))
        with mock.patch.object(chat_card.kanban_lifecycle, "run_check", return_value={
                "outcome": "exited", "exit_code": 1, "output": "/usr/bin/python3: No module named pytest"}):
            self.assertIn("pytest", self.why("python3 -m pytest"))

    def test_a_project_inside_a_repository(self) -> None:
        shop, self.project = self.project, self.project / "tests"
        self.assertEqual(self.why("python3 -m unittest test_red"), "")
        self.assertIn("passes today", self.why("python3 -m unittest test_green"))
        with contextlib.chdir(self.project):
            self.project = Path(".")
            self.assertEqual(self.why("python3 -m unittest test_red"), "")
        self.project = shop

    def test_packages_at_the_root_count_for_a_project_inside(self) -> None:
        self.project = self.project / "tests"
        for folder in ("../node_modules", "../.venv", ".venv"):
            (self.project / "uses.py").write_text(f"open('{folder}/pad.js')\n", encoding="utf-8")
            subprocess.run(["git", "add", "uses.py"], cwd=self.project, check=True)
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "use it"], cwd=self.project, check=True)
            self.assertEqual(self.why("python3 uses.py"), "", "not installed: it fails today")
            (self.project / folder).mkdir()
            (self.project / folder / "pad.js").touch()
            self.assertIn("passes today", self.why("python3 uses.py"))

    def test_no_check_starts_once_the_time_is_over(self) -> None:
        ran, now = [], [0.0]

        def slow(argv, *, workdir, timeout) -> dict:
            ran.append(timeout)
            now[0] += 5
            return {"outcome": "exited", "exit_code": 0, "output": ""}

        with (mock.patch.object(chat_card.kanban_lifecycle, "run_check", slow),
              mock.patch.object(chat_card.time, "monotonic", lambda: now[0])):
            self.assertIn("passes today", self.why("python3 run.py", *(f"python3 -m unittest tests.test_green tests.test_{n}" for n in ("green", "red", "tmp"))))
        self.assertEqual(ran, [12.0, 7.0, 2.0])

    def test_the_look_leaves_the_project_as_it_is(self) -> None:
        (self.project / "run.py").write_text("open('made.txt', 'w').close()\n", encoding="utf-8")
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "writes"], cwd=self.project, check=True)
        self.assertIn("run.py", self.why("python3 run.py"))
        status = subprocess.run(["git", "status", "--porcelain"], cwd=self.project, check=True, capture_output=True, text=True)
        self.assertEqual(status.stdout, "")

    def test_without_a_project_there_is_nothing_to_look_at(self) -> None:
        for folder in ("", "/nowhere/at/all"):
            self.assertEqual(chat_card.already_passes(card("test -s README.md"), folder), "")


if __name__ == "__main__":
    unittest.main()
