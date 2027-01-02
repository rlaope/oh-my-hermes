"""The tools a person's chat keeps on every turn, and what each may do when no person started it."""

from __future__ import annotations

import unittest

from omh.plugin_bundle.omh import main_session
from test_main_session import HostCase, chat_tools

import _run_temp  # noqa: F401  (private temp directory for this run)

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
           "git stash list --output=x", "git stash list --outp=x", "rg x *", "cat ?", "ls [a]"]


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

    def test_a_compacted_or_synthetic_turn_keeps_them_read_only(self) -> None:
        for display_kind in ("context_summary", "hidden", "process_complete"):
            with self.subTest(display_kind):
                main_session._turns.clear()
                self.open("summary", kind=display_kind)
                self.assertEqual(self.offered(), ["read_file", *PERENNIAL])
                self.assertIsNone(self.before("terminal", {"command": "git status"}))
                self.assertIsNone(self.before("hindsight_recall"))
                self.assertIsNone(self.before("skill_view"))
                self.assertEqual(self.before("terminal", {"command": "touch x"})["action"], "block")
                self.assertEqual(self.before("hindsight_retain")["action"], "block")

    def test_an_automated_turn_reads_and_changes_nothing(self) -> None:
        self.automated()
        self.offered()
        for name in ALWAYS:
            with self.subTest(name):
                self.assertIsNone(self.before(name, {"name": "skill_view"} if name == "tool_call" else {}))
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

    def test_tool_call_holds_each_underlying_tool_to_the_same_rules(self) -> None:
        self.automated()
        self.offered()
        self.assertIsNone(self.before("tool_call", {"calls": [{"name": "hindsight_recall", "arguments": {"query": "x"}}]}))
        self.assertIsNone(self.before("tool_call", {"calls": [{"name": "terminal", "arguments": {"command": "git status"}}]}))
        self.assertIsNone(self.before("tool_call", {"calls": '[{"name":"terminal","arguments":{"command":"git status"}}]'}))
        for payload in (
            {},
            {"calls": []},
            {"calls": [{"name": "tool_call", "arguments": {"name": "send_message"}}]},
            {"name": "terminal", "arguments": "not JSON"},
            {"calls": [{"name": "hindsight_retain", "arguments": {"content": "x"}}]},
            {"calls": [{"name": "send_message", "arguments": {"text": "hi"}}]},
            {"calls": [{"name": "terminal", "arguments": {"command": "rm -rf build"}}]},
            {"calls": [{"name": "hindsight_recall", "arguments": {}}, {"name": "connectors__gmail__send", "arguments": {}}]},
            {"calls": [{"name": "tool_call", "arguments": {"calls": []}}]},
            {"calls": "bad"},
        ):
            with self.subTest(payload):
                self.assertEqual((self.before("tool_call", payload) or {}).get("action"), "block")

    def test_a_turn_that_only_tells_results_keeps_them(self) -> None:
        self.automated()
        self.offered()
        for turn in main_session._turns.values():
            turn.results = 1
        self.assertIsNone(self.before("skill_view"))
        self.assertIsNone(self.before("terminal", {"command": "ls"}))
        self.assertEqual(self.before("hindsight_retain")["action"], "block")

    def test_none_of_them_counts_against_the_look_up_limit(self) -> None:
        self.open("hello")
        self.offered()
        for _ in range(15):
            for name in PERENNIAL:
                args = {"command": "ls"} if name == "terminal" else {}
                self.assertIsNone(self.before(name, args))


if __name__ == "__main__":
    unittest.main()
