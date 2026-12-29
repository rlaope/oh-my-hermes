from __future__ import annotations

import unittest

from _awesome_hermes_fixture import synthetic_item as _synthetic_item
from omh.catalogs.awesome_hermes_agent import PLUGIN_SUBSECTION
from omh.catalogs.awesome_hermes_agent_rules import coverage_for_item


class DynamicOrchestrationRulePostureTests(unittest.TestCase):
    def test_dynamic_orchestration_summary_defers_to_native_kanban_and_delegate_task(self) -> None:
        coverage = coverage_for_item(
            _synthetic_item(
                item_id="hermes-dynamic-workflows-posture-check",
                summary="Dynamic workflow scripts for subagents, swarm, and multi-agent parallel long running task execution with progress tracking, checkpoints, and failure recovery.",
                section="Skills & Plugins",
                subsection=PLUGIN_SUBSECTION,
            )
        )

        self.assertEqual(coverage.matched_rule_id, "dynamic_orchestration")
        summary = coverage.notes[0]
        self.assertIn("Kanban", summary)
        self.assertIn("delegate_task", summary)
        self.assertNotIn("does not import external worker runtimes", summary)


if __name__ == "__main__":
    unittest.main()
