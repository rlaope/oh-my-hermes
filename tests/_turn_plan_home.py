"""Temporary plan homes for turn precedence, deferral and continuation checks."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from omh.plugin_bundle.omh.hooks import nudge_budget
from omh.plugin_bundle.omh.todo_store import build_todo_record, write_todo

SESSION = "tui-session"


class PlanHomeTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "omh"
        self.hermes = Path(self._tmp.name) / "hermes"
        self.hermes.mkdir(parents=True, exist_ok=True)
        # The turn-end budget keeps its last-nudge baseline in a process-global
        # map and the CI shard planner reorders tests run to run, so a baseline
        # left behind here surfaces as a failure in whichever test runs next.
        # Cleared through the module's named seam on the way in and out.
        nudge_budget.reset_nudge_budget()
        self.addCleanup(nudge_budget.reset_nudge_budget)



class DeferrablePlanHomeTest(PlanHomeTest):
    def _write_plan(self, items, *, deferred_reason="", session_ref=SESSION):
        """`items` is a list of `(text, state)` pairs, or `(text, state, blocked_reason)`."""
        record = build_todo_record(
            "plan",
            [
                {
                    "text": item[0],
                    "state": item[1],
                    "blocked_reason": item[2] if len(item) > 2 else "",
                }
                for item in items
            ],
            source="test",
            session_ref=session_ref,
            deferred_reason=deferred_reason,
        )
        _ = write_todo(self.home, record)
        return record
