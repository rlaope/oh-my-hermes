"""`omh_agent_board` prepare asks for what done looks like (K8): a durable create whose arguments carry no
`completion_contract` and no `Done means:` line in its body is still prepared, and its `say` asks for one and for
what will unblock it if it gets stuck. A create that states either, and every other operation, adds no such line.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import agent_board_bridge  # noqa: E402
from omh.plugin_bundle.omh.orchestration_say import LANE_ROLE_SAY  # noqa: E402
from omh.plugin_bundle.omh.tools.agent_board_tool import DONE_MEANS_SAY, omh_agent_board_handler  # noqa: E402
from omh.quality.reply_lint import build_reply_lint  # noqa: E402
from omh.workflows.agent_board import HostIdentity  # noqa: E402


class DoneMeansAsk(unittest.TestCase):
    def setUp(self) -> None:
        from five_issue_cases.kanban import supplied_schemas

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        bridge = agent_board_bridge.AgentBoardBridge(Path(tmp.name), root_identity="fixture-root")
        hooks = frozenset({"pre_tool_call", "post_tool_call"})
        for name, value in (
            ("installed_bridge", lambda board: bridge),
            ("host_capabilities", lambda: (supplied_schemas(), hooks)),
            ("handler_identity", lambda args, kwargs: HostIdentity("session", "host-task", "prepare")),
        ):
            patcher = mock.patch.object(agent_board_bridge, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def call(self, operation: str, request_id: str, arguments: dict, **extra) -> dict:
        from five_issue_cases.kanban import request

        return json.loads(omh_agent_board_handler(request(operation, request_id, arguments, **extra)))

    def test_a_create_without_done_means_is_prepared_and_asks(self) -> None:
        got = self.call("create", "dm-1", {"title": "Ship it", "assignee": "kami"})
        self.assertEqual(got["state"], "prepared")  # asked, never refused
        self.assertIsNotNone(got["native_action"])
        self.assertEqual(got["say"], DONE_MEANS_SAY)
        for words in ("done looks like", "completion_contract", "Done means:", "unblock", "CI on #N", "18:00"):
            self.assertIn(words, got["say"])
        self.assertTrue(build_reply_lint(got["say"])["ok"], build_reply_lint(got["say"])["findings"])

    def test_a_role_create_keeps_its_role_line_first(self) -> None:
        got = self.call("create", "dm-2", {"title": "Ship it", "assignee": "kami", "lane_role": "builder"})
        self.assertEqual(got["say"], f"{LANE_ROLE_SAY['builder']} {DONE_MEANS_SAY}")

    def test_a_contract_or_a_done_means_line_is_enough(self) -> None:
        for request_id, arguments in (
            ("dm-3", {"title": "t", "assignee": "kami", "completion_contract": "rlaope/oh-my-hermes"}),
            ("dm-4", {"title": "t", "assignee": "kami", "completion_contract": "local-only"}),
            ("dm-5", {"title": "t", "assignee": "kami", "body": "Fix the parser.\nDone means: tests/test_x passes."}),
            ("dm-6", {"title": "t", "assignee": "kami", "body": "done when the PR merges"}),
        ):
            with self.subTest(request_id=request_id):
                got = self.call("create", request_id, arguments)
                self.assertEqual(got["state"], "prepared")
                self.assertNotIn("say", got)

    def test_other_operations_and_refusals_never_ask(self) -> None:
        self.assertNotIn("say", self.call("comment", "dm-7", {"body": "hi"}, task_id="t_00000001"))
        refused = self.call("create", "dm-8", {"title": "t"})  # missing assignee: refused
        self.assertNotEqual(refused["state"], "prepared")
        self.assertNotIn("say", refused)


if __name__ == "__main__":
    unittest.main()
