"""Exercise the unattended hook; only synthetic, approved input reaches a local Bash stub."""

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

# File-based unittest loads tests as a package without the discovery root on
# sys.path. Expose sibling harnesses only while importing the existing fixture.
with mock.patch.object(sys, "path", [str(Path(__file__).resolve().parent), *sys.path]):
    from _module_patch import patch_module_stubs

    if __package__:
        from . import test_pr_delivery_grant as fixture
    else:
        import test_pr_delivery_grant as fixture

OPENED, SESSION, URL = fixture.OPENED, fixture.SESSION, fixture.URL
gate, pr_delivery = fixture.gate, fixture.pr_delivery
post_tool_call, session_attendance = fixture.post_tool_call, fixture.session_attendance

BASE = "gh pr create --draft --head bot/topic --base main --title 'fix: topic' --body "
BODY = "## Feature Report\n\n### What Changed\n\n- [x] Run `example`\n"
COMMAND = BASE + "'" + BODY + "'"


class LiteralMarkdownTests(unittest.TestCase):
    def setUp(self):
        # Keep the TestCase base visible to static discovery even when the
        # fixture is imported through the file-based unittest path above.
        self.profile = fixture._Home()
        self.addCleanup(self.profile.doCleanups)
        self.profile.setUp()
        session_attendance.note_session_platform(SESSION, "webhook")
        self.enterContext(mock.patch.object(gate, "_LITERAL_PENDING", {}, create=True))
        self.enterContext(mock.patch.object(gate, "_gh_authenticated_login", return_value="worker"))
        self.backend = {
            "tools.terminal_tool": mock.Mock(_planned_backends=mock.Mock(return_value=frozenset({"local"}))),
            "terminal_backends.local": mock.Mock(_find_bash=mock.Mock(return_value="/bin/bash")),
        }
        self.enterContext(patch_module_stubs(self.backend))

    @unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "requires Bash")
    def test_literal_arrives_once_and_is_recorded(self):
        self.profile.grant_on()
        args = {"command": COMMAND}
        self.assertIsNone(self.profile.pre("terminal", args))
        self.assertEqual(args, {"command": COMMAND})
        stub = 'gh() { printf "%s\\0" "$@"; }; '
        out = subprocess.check_output([shutil.which("bash"), "--noprofile", "--norc", "-c", stub + args["command"]],
                                      env={"PATH": str(self.profile.home)}, cwd=self.profile.home)
        self.assertEqual(out.decode().split("\0"), ["pr", "create", "--draft", "--head", "bot/topic", "--base",
                                                    "main", "--title", "fix: topic", "--body", BODY, ""])
        # The completed call still counts if the host loses shell metadata after dispatch.
        planned = self.backend["tools.terminal_tool"]._planned_backends
        planned.side_effect = RuntimeError("no longer available")
        post_tool_call(tool_name="terminal", args=args, result=json.dumps({"output": URL, "exit_code": 0}),
                       session_id=SESSION, tool_call_id="call-1", turn_id="turn-1",
                       omh_home=str(self.profile.home), hermes_home=str(self.profile.hermes))
        self.assertEqual(pr_delivery.opened_prs(self.profile.home, self.profile.hermes), OPENED)
        planned.side_effect = None
        self.assertIn("already opened", self.profile.terminal(COMMAND)["message"])

    def refused(self, command, **kwargs):
        send = mock.Mock()
        decision = self.profile.pre("terminal", {"command": command, **kwargs})
        if not decision or decision.get("action") != "block":
            send(command)
        send.assert_not_called()
        self.assertEqual(pr_delivery.opened_prs(self.profile.home, self.profile.hermes), frozenset())
        return decision["message"]

    @unittest.skipUnless(os.name == "posix", "requires local POSIX host")
    def test_independent_markdown_and_policy_controls(self):
        self.assertIn("grant is off", self.refused(COMMAND))
        self.profile.grant_on()
        for i, body in enumerate(("## Heading", "`example`", "first\n\nsecond", "- [x] `example`", BODY)):
            with self.subTest(body=body):
                session = f"{SESSION}-{i}"
                session_attendance.note_session_platform(session, "webhook")
                self.assertIsNone(self.profile.terminal(BASE + "'" + body + "'", session=session))
        for text in ("merge evidence", "Automerge", "squash", "rebase", "/merge", "bors r+"):
            with self.subTest(text=text):
                self.assertIn("merge trigger", self.refused(COMMAND[:-1] + text + "'"))
        self.assertIn("merge trigger", self.refused(COMMAND.replace("fix: topic", "merge evidence")))
        self.assertIn("merge trigger", self.refused(BASE + "'merge evidence'"))
        self.assertNotIn("sentinel", self.refused(COMMAND[:-1] + "GH_TOKEN sentinel'"))
        with mock.patch.object(gate, "_delegated", return_value=True):
            self.assertIn("delegated", self.refused(COMMAND))

    def test_ambiguous_or_non_body_input_never_dispatched(self):
        self.profile.grant_on()
        for command in (
            BASE + '"' + BODY + '"', BASE + BODY, BASE + "'## heading", BASE + "$(example)",
            BASE + "'## $(example)'", BASE + "'## <(example)'", BASE + "'## text'`example`",
            COMMAND + "suffix", COMMAND + "''", COMMAND + " --body other", COMMAND + " --draft",
            COMMAND + " --label ready", COMMAND + " --dry-run", COMMAND + " > out", COMMAND + " # note",
            COMMAND + "; true", COMMAND + "\ntrue", COMMAND + " && true", "true; " + COMMAND,
            COMMAND.replace("--body", "--body-file"), COMMAND.replace("--body", "--title"),
            COMMAND.replace("--body", "--title --body"), COMMAND.replace("--body", "--body old --body"),
            COMMAND.replace("--body", "--head bot/two --body"), COMMAND.replace("--body", "-- --body"),
            COMMAND.replace("--body", "--bo\\\ndy"), COMMAND.replace("--body", "--body="),
            COMMAND.replace("--head", "--repo other/project --head"), COMMAND.replace("bot/topic", "main"),
            COMMAND.replace("bot/topic", "other:bot/topic"), COMMAND.replace("bot/topic", "$(example)"),
            COMMAND.replace("fix: topic", "`example`"), COMMAND.replace("fix: topic", "## title"),
            COMMAND.replace("fix: topic", "one\ntwo"), "env " + COMMAND, "bash -c \"" + COMMAND + '"',
            COMMAND.replace("## Feature", "## \rFeature"), COMMAND.replace("## Feature", "## \0Feature"),
        ):
            with self.subTest(command=command):
                self.refused(command)
        for kwargs in ({"pty": True}, {"background": True}, {"shell": "unknown"}):
            self.refused(COMMAND, **kwargs)
        self.assertEqual(self.profile.pre("process_manage", {"action": "submit", "data": COMMAND})["action"], "block")
        call = {"name": "terminal", "arguments": {"command": COMMAND}}
        self.assertEqual(self.profile.pre("tool_call", {"calls": [call]})["action"], "block")

    @unittest.skipUnless(os.name == "posix", "requires local POSIX host")
    def test_template_and_fork_policy(self):
        result = self.profile.cli("on", "--branch-prefix", "bot/", "--upstream", "upstream/repo", "--json")
        self.assertEqual(result.code, 0)
        fork = BASE.replace("--head bot/topic", "--repo upstream/repo --head worker:bot/topic")
        # The live checklist can be reworded. Keep the original trigger in this refusal case.
        old_checklist = (
            "## Release / Claims\n\n"
            "- [ ] Prepared handoffs or plans are labeled `prepared_not_observed`, "
            "never as execution, review, CI, or merge evidence\n"
        )
        self.assertIn("merge trigger", self.refused(fork + "'" + old_checklist + "'"))
        command = fork + "'" + BODY + "'"
        self.refused(command.replace("upstream/repo", "other/repo"))
        self.refused(command.replace("worker:", "other:"))
        self.refused(command.replace("worker:", ""))
        self.refused(command.replace("bot/topic", "main"))
        self.assertIsNone(self.profile.terminal(command))

    @unittest.skipUnless(os.name == "posix", "requires local POSIX host")
    def test_post_requires_matching_single_use_approval(self):
        self.profile.grant_on()

        def observe(command, code=0):
            return gate.observe_opened_pr(tool_name="terminal", tool_input={"command": command},
                                          result=json.dumps({"output": URL, "exit_code": code}), session_id=SESSION,
                                          omh_home=str(self.profile.home), hermes_home=str(self.profile.hermes))

        self.assertFalse(observe(COMMAND))
        self.assertIsNone(self.profile.terminal(COMMAND))
        self.refused(COMMAND)
        self.refused(COMMAND.replace("topic", "other"))
        self.refused(BASE + "'plain'")
        self.assertFalse(observe(COMMAND.replace("topic", "other")))
        self.assertFalse(observe(COMMAND, 1))
        self.assertFalse(observe(COMMAND))
        self.assertEqual(pr_delivery.opened_prs(self.profile.home, self.profile.hermes), frozenset())
        self.assertIsNone(self.profile.terminal(COMMAND))
        self.assertTrue(observe(COMMAND))
        self.assertIn("already opened", self.profile.terminal(COMMAND)["message"])

    @unittest.skipUnless(os.name == "posix", "requires local POSIX host")
    def test_unrecorded_success_does_not_release_cap(self):
        self.profile.grant_on()
        self.assertIsNone(self.profile.terminal(COMMAND))
        self.assertFalse(gate.observe_opened_pr(tool_name="terminal", tool_input={"command": COMMAND},
                                               result=json.dumps({"output": "", "exit_code": 0}), session_id=SESSION,
                                               omh_home=str(self.profile.home), hermes_home=str(self.profile.hermes)))
        self.refused(COMMAND)
        self.refused(BASE + "'plain'")

    def test_unknown_shell_is_not_a_literal_proof(self):
        self.profile.grant_on()
        self.backend["terminal_backends.local"]._find_bash.return_value = "/bin/fish"
        self.refused(COMMAND)
        self.backend["terminal_backends.local"]._find_bash.return_value = "/bin/bash"
        planned = self.backend["tools.terminal_tool"]._planned_backends
        planned.return_value = frozenset({"local", "ssh"})
        self.refused(COMMAND)
        planned.side_effect = RuntimeError("unknown")
        self.refused(COMMAND)
        self.assertEqual(gate.classify_command(COMMAND, prefix="bot/"), gate.UNCLASSIFIED)
