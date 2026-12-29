"""The tools a person's chat keeps on every turn, and what each may do when no person started it."""

from __future__ import annotations

import unittest

from omh.plugin_bundle.omh import main_session
from test_main_session import HostCase, chat_tools

ALWAYS = ["tool_search", "tool_describe", "tool_call", "hindsight_recall", "hindsight_reflect", "hindsight_search_pages",
          "hindsight_read_page", "hindsight_list_pages", "skills_list", "skill_view"]
PERENNIAL = ["terminal", *ALWAYS, "hindsight_retain"]
READS = ["ls -la src", "cat README.md", "git status", "git -C /tmp log --oneline -5", "git diff --stat 2>/dev/null",
         "git branch --show-current", "git remote -v", "git worktree list", "rg -n 'a|b' src", "grep -rn TODO . | head -5",
         "find . -name '*.py'", "git log --oneline | wc -l", "sort README.md", "echo 'a; b'", "cd src && ls 2>&1",
         "rtk git status", "rtk read README.md"]
CHANGES = ["rm -rf build", "touch x", "echo hi > x", "cat a >> b", "ls; rm x", "ls && rm x", "ls & rm x", "ls\nrm x",
           "ls | xargs rm", "echo $(rm x)", "echo `rm x`", 'echo "$(rm x)"', "find . -delete", "find . -de'lete'",
           "find . -{delete,print}", "find . -exec rm {} +", "find . '|' cat -delete", "find . -fprint out", "sort -o out in",
           "sort -ro out in", "sort --outp=out in", "git commit -m x", "git push", "git fetch", "git branch new",
           "git remote show origin", "git worktree add ../x", "git diff --output=x", "git diff --outp=x", "git grep -Ovim x",
           "git -c core.pager=rm log", "rg --pre rm x", "curl https://example.com", "ssh host ls", "python3 -c 'print(1)'",
           "pytest", "sed -i s/a/b/ f", "tree -o out", "/tmp/cat x", "FOO=1 cat x", "ls 2>&1ete", "rtk proxy rm x",
           "cat x ||", "cat 'unclosed", "", r"echo \'; rm x; \'", "git grep -nOvim x", "rtk grep x --pre=rm .",
           "rg x *", "cat ?", "ls [a]"]


class PerennialToolTests(HostCase):
    def automated(self) -> None:
        self.host["origin"] = "kanban_wake"
        self.open("news")

    def offered(self) -> list[str]:
        kept = self.request(chat_tools("kanban_create", "read_file", "send_message", "execute_code", *PERENNIAL))
        return [tool["function"]["name"] for tool in kept]

    def test_an_automated_turn_is_still_offered_them(self) -> None:
        self.automated()
        self.assertEqual(self.offered(), ["read_file", *PERENNIAL])

    def test_an_automated_turn_reads_and_changes_nothing(self) -> None:
        self.automated()
        self.offered()
        for name in ALWAYS:
            with self.subTest(name):
                self.assertIsNone(self.before(name))
        for command in READS:
            with self.subTest(command):
                self.assertIsNone(self.before("terminal", {"command": command}))
        for command in CHANGES:
            with self.subTest(command):
                self.assertEqual((self.before("terminal", {"command": command}) or {}).get("action"), "block")
        self.assertEqual(self.before("terminal", {"command": "ls", "background": True})["action"], "block")
        for name in ("hindsight_retain", "send_message", "skill_manage"):
            with self.subTest(name):
                self.assertEqual(self.before(name)["action"], "block")

    def test_a_turn_that_only_tells_results_keeps_them(self) -> None:
        self.automated()
        self.offered()
        for turn in main_session._turns.values():
            turn.results = 1
        self.assertIsNone(self.before("skill_view"))
        self.assertIsNone(self.before("terminal", {"command": "ls"}))

    def test_none_of_them_counts_against_the_look_up_limit(self) -> None:
        self.open("hello")
        self.offered()
        for _ in range(30):
            self.assertIsNone(self.before("hindsight_recall"))
            self.assertIsNone(self.before("terminal", {"command": "ls"}))
        self.assertIsNone(self.before("hindsight_retain"))


if __name__ == "__main__":
    unittest.main()
