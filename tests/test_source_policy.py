"""Source policies are operator opt-ins, independent of task or benchmark names."""

import unittest
from unittest import mock

import _load_local_omh  # noqa: F401
from omh.plugin_bundle.omh import source_policy


class SourcePolicyTests(unittest.TestCase):
    def check(self, tool, arguments=None, mode="repo-first"):
        return source_policy.pre_tool_call(tool, arguments, environ={"OMH_SOURCE_POLICY": mode})

    def test_default_leaves_every_tool_unchanged(self):
        for mode in ("", "off", " OFF "):
            for tool in ("terminal", "web_search", "delegate_task", "unknown"):
                with self.subTest(mode=mode, tool=tool):
                    self.assertIsNone(self.check(tool, {"command": "curl https://example.org"}, mode))

    def test_local_files_work_in_both_modes(self):
        for mode in ("repo-first", "local-only"):
            for tool in ("read_file", "write_file", "patch", "search_files"):
                with self.subTest(mode=mode, tool=tool):
                    self.assertIsNone(self.check(tool, {"path": "src/main.py"}, mode))

    def test_external_delegation_and_unknown_tools_fail_closed(self):
        for mode in ("repo-first", "local-only"):
            for tool in ("web_search", "web_extract", "browser", "execute_code", "delegate_task",
                         "mcp__web__fetch", "new_tool", "read_file_remote", None):
                with self.subTest(mode=mode, tool=tool):
                    self.assertEqual(self.check(tool, {}, mode)["action"], "block")

    def test_local_only_disallows_even_local_execution(self):
        self.assertEqual(self.check("terminal", {"command": "python -m unittest"}, "local-only")["action"], "block")

    def test_repo_first_allows_local_builds_tests_and_inspection(self):
        for command in ("python -m unittest discover -s tests", "uv run pytest tests/test_api.py",
                        "git diff --check", "npm test", "rg TODO src"):
            with self.subTest(command=command):
                self.assertIsNone(self.check("terminal", {"command": command}))

    def test_repo_first_blocks_recognizable_remote_access(self):
        for command in ("curl example.org", "'/usr/bin/curl' example.org", "wget example.org",
                        "git -C /tmp/repo fetch origin", "gh api repos/owner/repo",
                        "python -c 'import requests; requests.get(url)'",
                        "node -e 'fetch(url)'", "cat <(curl https://example.org)",
                        "echo hello;curl example.org", "cat $(wget example.org)",
                        "python script.py https://example.org", "ssh host cat /data"):
            with self.subTest(command=command):
                self.assertEqual(self.check("terminal", {"command": command})["action"], "block")

    def test_malformed_terminal_input_is_blocked(self):
        for arguments in (None, [], {}, {"command": 1}, {"command": ""}, {"command": "'"}):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.check("terminal", arguments)["action"], "block")

    def test_invalid_policy_is_blocked_without_echoing_configuration(self):
        result = self.check("read_file", {}, "secret-invalid-value")
        self.assertEqual(result["action"], "block")
        self.assertNotIn("secret-invalid-value", result["message"])

    def test_arguments_cannot_disable_operator_policy(self):
        with mock.patch.dict("os.environ", {"OMH_SOURCE_POLICY": "local-only"}):
            result = source_policy.pre_tool_call("terminal", {"command": "echo hi", "OMH_SOURCE_POLICY": "off"})
        self.assertEqual(result["action"], "block")

    def test_block_does_not_echo_command_or_secret(self):
        result = self.check("terminal", {"command": "curl https://example.org?secret=private"})
        self.assertNotIn("private", result["message"])
        self.assertIn("not network isolation", result["message"])

    def test_operator_can_permit_exact_https_documentation_hosts(self):
        env = {"OMH_SOURCE_POLICY": "repo-first", "OMH_SOURCE_DOC_HOSTS": "docs.example.org, python.org"}
        self.assertIsNone(source_policy.pre_tool_call("web_extract", {
            "urls": ["https://docs.example.org/api", "https://python.org:443/doc"]}, environ=env))
        self.assertIsNone(source_policy.pre_tool_call("web_extract", {
            "urls": ["https://docs.example.org/api"], "char_limit": 2000}, environ=env))
        for arguments in ({"urls": ["https://docs.example.org/api"], "char_limit": "invalid"},
                          {"urls": ["https://docs.example.org/api", "https://other.org"]},
                          {"url": "http://docs.example.org"},
                          {"url": "https://sub.docs.example.org"},
                          {"url": "https://docs.example.org.evil.org"},
                          {"url": "https://user@docs.example.org"},
                          {"url": "https://docs.example.org:8080"},
                          {"url": "https://docs.example.org", "urls": ["https://evil.org"]},
                          {"url": "https://docs.example.org", "other_url": "https://evil.org"},
                          {"urls": []}, {"urls": "https://docs.example.org"}):
            with self.subTest(arguments=arguments):
                self.assertEqual(source_policy.pre_tool_call("web_extract", arguments, environ=env)["action"], "block")
        env["OMH_SOURCE_POLICY"] = "local-only"
        self.assertEqual(source_policy.pre_tool_call("web_extract", {"url": "https://docs.example.org"}, environ=env)["action"], "block")


if __name__ == "__main__":
    unittest.main()
