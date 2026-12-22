"""Kept planner tests of the retired `omh_document_plan` tool (F7).

What a plan file must hold for `omh coding fanout --from-document-plan`, and
that a failed write never leaves a half-written plan behind.
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from _local_package import load_local_package

load_local_package()
from omh.plugin_bundle.omh import document_chunk_plan as planner  # noqa: E402
from _module_patch import patch_modules


class _HomeCase(unittest.TestCase):
    def setUp(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.omh_home = self.root / ".omh"
        self.enterContext(
            mock.patch.dict(
                os.environ,
                {"OMH_HOME": str(self.omh_home), "HERMES_HOME": str(self.root / ".hermes")},
            )
        )
        # Force the standalone boundary regardless of the developer's host.
        self.enterContext(patch_modules({"hermes_constants": None}))


class WriteFailureTests(_HomeCase):
    def test_a_failed_write_and_a_failed_cleanup_both_surface_as_plan_errors(self) -> None:
        request = planner.normalize_plan_request({"source": "paper.pdf", "pages": 3})
        plan = planner.build_document_plan(request, planner.fingerprint_source("paper.pdf", None))
        with mock.patch.object(planner.os, "replace", side_effect=PermissionError("replace denied")):
            with self.assertRaises(planner.DocumentPlanError) as caught:
                planner.write_document_plan(self.omh_home, plan)
            self.assertIn("not writable", str(caught.exception))
            with mock.patch.object(Path, "unlink", side_effect=PermissionError("unlink denied")):
                with self.assertRaises(planner.DocumentPlanError):
                    planner.write_document_plan(self.omh_home, plan)
        leftovers = sorted(p.name for p in (self.omh_home / "documents" / plan["plan_id"]).iterdir())
        self.assertTrue(all(name.endswith(".tmp") for name in leftovers), leftovers)
        self.assertFalse((self.omh_home / "documents" / plan["plan_id"] / "plan.json").exists())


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
