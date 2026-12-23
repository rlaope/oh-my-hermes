"""Kept planner tests of the retired `omh_document_plan` tool (F7).

What a plan file must hold for `omh coding fanout --from-document-plan`.
"""

from __future__ import annotations

import unittest

from _local_package import load_local_package

load_local_package()
from omh.plugin_bundle.omh import document_chunk_plan as planner  # noqa: E402


class PlanFileValidationTests(unittest.TestCase):
    """The shape a later consumer (a fanout planner, a wrapper) may rely on."""

    def _plan(self) -> dict:
        request = planner.normalize_plan_request({"source": "paper.pdf", "pages": 300})
        return planner.build_document_plan(request, planner.fingerprint_source("paper.pdf", None), now="2026-09-13T00:00:00Z")

    def test_a_built_plan_validates(self) -> None:
        plan = self._plan()
        self.assertIs(planner.validate_document_plan(plan), plan)
        self.assertEqual(plan["created_at"], "2026-09-13T00:00:00Z")

    def test_a_plan_without_ranges_or_with_a_broken_ledger_is_refused(self) -> None:
        for mutate, fragment in (
            (lambda plan: plan.__setitem__("ranges", []), "no ranges"),
            (lambda plan: plan.__setitem__("range_count", 2), "range_count disagrees"),
            (lambda plan: plan["ledger"].pop("3"), "ledger does not cover"),
            (lambda plan: plan["ledger"]["1"].__setitem__("state", "done"), "no valid state"),
            (lambda plan: plan.__setitem__("schema_version", "document_chunk_plan/v0"), "schema_version"),
            (lambda plan: plan["ranges"][0].pop("read_window"), "no read window"),
        ):
            plan = self._plan()
            mutate(plan)
            with self.subTest(fragment=fragment), self.assertRaises(planner.DocumentPlanError) as caught:
                planner.validate_document_plan(plan)
            self.assertIn(fragment, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
