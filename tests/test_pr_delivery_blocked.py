"""The PR delivery gate's refusal record and the recent rows `show --json` carries.

Every hook case drives the real `pre_tool_call` entry with the argument shape
Hermes sends, against a temporary OMH home: a refusal of this gate writes one
redacted row, an allowed call writes none, a record that cannot be written
never changes the refusal, and the file stays capped.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _cli_harness import run_cli
from _local_package import load_local_package

load_local_package()

from omh.commands import pr_delivery as pr_delivery_cli  # noqa: E402
from omh.plugin_bundle.omh import pr_delivery  # noqa: E402
from omh.plugin_bundle.omh.hooks import nudge_budget, session_attendance, tool_hooks  # noqa: E402
from omh.plugin_bundle.omh.hooks.tool_hooks import pre_tool_call  # noqa: E402

SESSION = "20261203_101010_abc123"
PR_CREATE = "gh pr create --head bot/fix-ci --title 'fix: ci' --body 'Fixes the lint job.'"
HERMES_MARKERS = ("HERMES_SESSION_ID", "HERMES_SINGLE_QUERY_SESSION", "HERMES_UI_SESSION_ID", "HERMES_CRON_SESSION",
                  "HERMES_AGENT", "HERMES_EXEC_ASK")


class _Home(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.home = root / "omh"
        self.hermes = root / "hermes"
        for path in (self.home / "runtime", self.hermes, root / "repo"):
            path.mkdir(parents=True)
        session_attendance.reset_session_attendance()
        nudge_budget.reset_nudge_budget()
        self.addCleanup(session_attendance.reset_session_attendance)
        self.addCleanup(nudge_budget.reset_nudge_budget)
        env = {key: value for key, value in os.environ.items()
               if key not in HERMES_MARKERS and not key.startswith("HERMES_SESSION_")}
        env["TERMINAL_CWD"] = str(root / "repo")
        patched = mock.patch.dict(os.environ, env, clear=True)
        patched.start()
        self.addCleanup(patched.stop)
        tool_hooks.delivery_record_failures.clear()
        self.addCleanup(tool_hooks.delivery_record_failures.clear)
        session_attendance.note_session_platform(SESSION, "webhook")

    def cli(self, *argv: str):
        with mock.patch.object(pr_delivery_cli, "confirm_on_terminal", return_value=True):
            return run_cli(["--omh-home", str(self.home), "--hermes-home", str(self.hermes), "capability-policy",
                            "pr-delivery", *argv], output_json=False)

    def grant_on(self) -> None:
        code, stdout, stderr = self.cli("on", "--branch-prefix", "bot/", "--json")
        self.assertEqual(code, 0, stdout + stderr)

    def terminal(self, command: str) -> dict | None:
        return pre_tool_call(tool_name="terminal", args={"command": command}, session_id=SESSION, task_id=SESSION,
                             turn_id="turn-1", omh_home=str(self.home), hermes_home=str(self.hermes))

    def rows(self) -> list[dict]:
        path = pr_delivery.blocked_path(self.home, self.hermes)
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class RefusalRecordTests(_Home):
    def test_a_refused_pr_create_writes_one_row(self):
        directive = self.terminal(PR_CREATE)
        self.assertIsNotNone(directive)
        self.assertEqual(directive["action"], "block")
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["schema_version"], pr_delivery.BLOCKED_SCHEMA_VERSION)
        self.assertEqual((row["session_id"], row["tool_name"]), (SESSION, "terminal"))
        self.assertEqual(row["command"], PR_CREATE)
        self.assertEqual(row["reason"], directive["message"][:pr_delivery.BLOCKED_REASON_CHARS])
        self.assertTrue(row["at"].endswith("Z"))

    def test_no_secret_reaches_the_row(self):
        token = "ghp_" + "A1b2C3d4" * 5
        commands = (
            f"GH_TOKEN={token} {PR_CREATE}",
            f"GITHUB_TOKEN='{token}' gh pr merge 42 --squash",
            f"env MY_SECRET=hunter2 API_KEY=abc PASSWORD=pw git push origin HEAD:main",
            f"git push https://x:{token}@github.com/acme/widgets HEAD:main",
            "git push https://x:github_pat_11ABCDEF_xyz@github.com/acme/widgets HEAD:main",
        )
        for command in commands:
            self.assertEqual(self.terminal(command)["action"], "block", command)
        text = pr_delivery.blocked_path(self.home, self.hermes).read_text(encoding="utf-8")
        for secret in ("ghp_", "github_pat_", token, "hunter2", "=abc", "=pw"):
            self.assertNotIn(secret, text)
        self.assertEqual(len(self.rows()), len(commands))
        self.assertIn("GH_TOKEN=[redacted]", self.rows()[0]["command"])

    def test_the_command_and_reason_are_cut(self):
        long_command = f"{PR_CREATE} {'x' * 500}"
        self.terminal(long_command)
        row = self.rows()[0]
        self.assertEqual(row["command"], long_command[:pr_delivery.BLOCKED_COMMAND_CHARS])
        self.assertLessEqual(len(row["reason"]), pr_delivery.BLOCKED_REASON_CHARS)

    def test_an_allowed_command_writes_nothing(self):
        self.grant_on()
        self.assertIsNone(self.terminal(PR_CREATE))
        self.assertIsNone(self.terminal("git status"))
        self.assertEqual(self.rows(), [])

    def test_an_attended_session_writes_nothing(self):
        session_attendance.note_session_platform(SESSION, "cli")
        self.assertIsNone(self.terminal(PR_CREATE))
        self.assertEqual(self.rows(), [])

    def test_another_gate_refusal_writes_nothing(self):
        # A model write into an OMH evidence store is refused by `evidence_store_guard`, not by this gate.
        target = str(self.home / "runtime" / "todo.json")
        directive = pre_tool_call(tool_name="write_file", args={"path": target, "content": "{}"},
                                  session_id=SESSION, task_id=SESSION, turn_id="turn-1",
                                  omh_home=str(self.home), hermes_home=str(self.hermes))
        self.assertEqual(directive["action"], "block")
        self.assertEqual(self.rows(), [])


class WriteFailureTests(_Home):
    def test_a_store_that_is_a_file_still_refuses(self):
        pr_delivery.store_dir(self.home).write_text("not a directory", encoding="utf-8")
        directive = self.terminal(PR_CREATE)
        self.assertIsNotNone(directive)
        self.assertEqual(directive["action"], "block")
        self.assertEqual(tool_hooks.delivery_record_failures["write_failed"], 1)
        self.assertFalse(pr_delivery.append_blocked(self.home, self.hermes, tool_name="terminal", command="x",
                                                    reason="y", session_id=SESSION))

    def test_a_record_that_raises_still_refuses(self):
        with mock.patch.object(pr_delivery, "append_blocked", side_effect=RuntimeError("boom")):
            directive = self.terminal(PR_CREATE)
        self.assertIsNotNone(directive)
        self.assertEqual(directive["action"], "block")
        self.assertEqual(tool_hooks.delivery_record_failures["RuntimeError"], 1)


class CapTests(_Home):
    def test_650_appends_keep_at_most_600_rows_newest_last(self):
        for index in range(650):
            self.assertTrue(pr_delivery.append_blocked(self.home, self.hermes, tool_name="terminal",
                                                       command=f"git push origin HEAD:main #{index}",
                                                       reason="refused", session_id=SESSION))
        rows = self.rows()
        self.assertLessEqual(len(rows), pr_delivery.BLOCKED_TRIM_AT)
        self.assertGreaterEqual(len(rows), pr_delivery.MAX_BLOCKED_RECORDS)
        self.assertEqual(rows[-1]["command"], "git push origin HEAD:main #649")
        leftovers = [path.name for path in pr_delivery.store_dir(self.home).iterdir() if path.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])


class ShowJsonTests(_Home):
    def test_show_json_carries_recent_rows_newest_first(self):
        for index in range(25):
            pr_delivery.append_blocked(self.home, self.hermes, tool_name="terminal", command=f"refused #{index}",
                                       reason="refused", session_id=SESSION)
        for number in (1, 2, 3):
            pr_delivery.append_opened_pr(self.home, self.hermes, url=f"https://github.com/acme/widgets/pull/{number}",
                                         head_branch=f"bot/t{number}", session_id=SESSION)
        code, stdout, stderr = self.cli("show", "--json")
        self.assertEqual(code, 0, stdout + stderr)
        payload = json.loads(stdout)
        blocked = payload["recent_blocked"]
        self.assertEqual(len(blocked), pr_delivery_cli.RECENT_LIMIT)
        self.assertEqual([row["command"] for row in blocked[:2]], ["refused #24", "refused #23"])
        self.assertEqual([row["number"] for row in payload["recent_opened"]], [3, 2, 1])

    def test_show_json_on_an_empty_home(self):
        code, stdout, stderr = self.cli("show", "--json")
        self.assertEqual(code, 0, stdout + stderr)
        payload = json.loads(stdout)
        self.assertEqual((payload["recent_opened"], payload["recent_blocked"]), ([], []))

    def test_show_text_counts_the_rows(self):
        self.terminal(PR_CREATE)
        code, stdout, stderr = self.cli("show")
        self.assertEqual(code, 0, stdout + stderr)
        self.assertIn("Recently opened PRs: 0", stdout)
        self.assertIn("Recently refused commands: 1", stdout)


if __name__ == "__main__":
    unittest.main()
