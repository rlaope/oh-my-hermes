"""A branch a worker finished is delivered from the person's chat under `main_session: free`."""

from __future__ import annotations

import subprocess
import unittest

from omh.plugin_bundle.omh import pr_delivery_gate as gate
from omh.plugin_bundle.omh.hooks import session_attendance
from test_main_session import HostCase, chat_tools
from test_pr_delivery_grant import SESSION, _Home


def refused(command: str) -> bool:
    return gate.grant_change_directive(tool_name="terminal", tool_input={"command": command}) is not None


class AttendedDeliveryTests(HostCase):
    def setUp(self) -> None:
        super().setUp()
        self.project = self.home.parent / "app"
        self.project.mkdir()
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        self.open("push the branch the worker finished and open the PR")
        self.request()

    def run_in_project(self, command: str) -> dict | None:
        return self.before("terminal", {"command": command, "workdir": str(self.project)})

    def test_the_chat_pushes_and_reads_the_grant(self) -> None:
        for command in ("git push", "git push --dry-run origin HEAD", "git push -u origin fix/x", "gh pr create --fill"):
            with self.subTest(command=command):
                self.assertIsNone(self.run_in_project(command))
        self.assertIsNone(self.before("omh_status"))
        offered = self.request(chat_tools("omh_status", "omh_dag", "terminal", "kanban_create"))
        self.assertEqual([tool["function"]["name"] for tool in offered], ["omh_status", "terminal", "kanban_create"])

    def test_local_changes_stay_with_the_worker(self) -> None:
        for command in ("git commit -am x", "git rebase main", "git reset --hard HEAD~1", "git push && git commit -am x", "echo x > a.py"):
            with self.subTest(command=command):
                self.assertEqual(self.run_in_project(command)["action"], "block")
        self.assertEqual(self.before("omh_dag")["action"], "block")


class UnattendedDeliveryTests(_Home):
    def test_a_worker_with_the_grant_off_cannot_push_or_open_a_pr(self) -> None:
        session_attendance.note_session_platform(SESSION, "oneshot")
        for command in ("git push -u origin fix/x", "gh pr create --head fix/x --title t --body b"):
            with self.subTest(command=command):
                self.assertEqual(self.terminal(command)["action"], "block")


class StoreNameInAnUnrelatedPathTests(unittest.TestCase):
    def test_reading_around_the_delivery_tests_is_not_a_grant_change(self) -> None:
        for command in (
            "ls /src/oh-my-hermes/tests/test_pr_delivery*",
            "ls tests/test_pr_delivery*.py",
            "uv run pytest tests/test_pr_delivery*.py -q",
            """gh pr list --json title --jq '.[] | select(.title|test("pr_delivery|grant"))'""",
            """gh pr list --json number,title --jq '.[] | {number,title} | select(.title|test("pr_delivery"))'""",
            """gh pr list --json files --jq '.[].files[].path | select(test("tests/test_pr_delivery.*[.]py"))'""",
        ):
            with self.subTest(command=command):
                self.assertFalse(refused(command))

    def test_code_naming_a_repo_test_file_is_not_a_grant_change(self) -> None:
        for code in (
            "print(open('tests/test_main_session_pr_delivery_handoff.py').read())",
            "import glob\nprint(glob.glob('tests/test_pr_delivery*.py'))",
        ):
            with self.subTest(code=code):
                self.assertIsNone(gate.grant_change_directive(tool_name="execute_code", tool_input={"code": code}))
        for code in (
            "open(home + '/runtime/pr_delivery/x.json', 'w')",
            "os.path.join(home, 'runtime', 'pr_delivery')",
            "shutil.rmtree(root / 'pr_delivery')  # test_pr_delivery.py",
        ):
            with self.subTest(code=code):
                self.assertIsNotNone(gate.grant_change_directive(tool_name="execute_code", tool_input={"code": code}))

    def test_a_glob_that_reaches_the_store_is_still_refused(self) -> None:
        for command in (
            "rm -rf pr_delivery*",
            "rm -rf *pr_delivery",
            "rm -rf {pr_delivery,x}",
            "rm -rf /tmp/{x,pr_delivery}*",
            "cd ~/.omh/runtime && rm -rf pr_delivery?",
            "cd ~/.omh/runtime && rm -rf *",
            "rm -rf ~/.omh/runtime/pr_delivery*",
            "omh capability-policy pr-delivery on",
        ):
            with self.subTest(command=command):
                self.assertTrue(refused(command))


if __name__ == "__main__":
    unittest.main()
