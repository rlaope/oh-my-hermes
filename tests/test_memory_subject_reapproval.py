"""A lifecycle correction must rejoin subject ordering only on approval."""
from __future__ import annotations

from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from memory_recall_fixture import NOW, PROJECT, included_ids, reviewed
from omh.local_store import atomic_write_json
from omh.paths import OmhPaths
from omh.plugin_bundle.omh.memory_records import read_record_store_snapshot, select_prefetch_records
from omh.workflows.memory_lifecycle import (
    apply_memory_correction,
    apply_memory_reapproval,
    build_memory_correction,
    build_memory_reapproval,
)
from omh.workflows.memory_lifecycle_executor import execute_memory_lifecycle


class SubjectReapprovalTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = OmhPaths(Path(tmp.name) / "omh", Path(tmp.name) / "hermes")
        self.memory = self.paths.memory_dir
        for name, day in (("corrected", "01"), ("other", "02")):
            record, review = reviewed(name, subject="release-rule", approved_at=f"2026-09-{day}T00:00:00Z")
            atomic_write_json(self.memory / f"records/{name}.json", record, private=True)
            atomic_write_json(self.memory / f"reviews/{review['review_id']}.json", review, private=True)
        correction = build_memory_correction(
            self.paths, "corrected", 1, "Release checklist requires signoff.",
            candidate_id="change", now=NOW - timedelta(days=1),
        )
        apply_memory_correction(self.paths, correction, transaction_executor=execute_memory_lifecycle)
        self.plan = build_memory_reapproval(self.paths, "change", reviewer_claim="operator", now=NOW)
        self.record_path = self.memory / "records/corrected.json"

    def selected(self) -> list[str]:
        snapshot = read_record_store_snapshot((self.paths.omh_home,), write_cache=False)
        return included_ids(select_prefetch_records(snapshot, "Release", allowed_scopes=[PROJECT], now=NOW))

    def test_reapproval_wins_by_its_own_date_and_review_loss_cannot_revive_earlier_value(self) -> None:
        self.assertEqual(self.selected(), ["other"])
        apply_memory_reapproval(self.paths, self.plan, transaction_executor=execute_memory_lifecycle)
        record = json.loads(self.record_path.read_text(encoding="utf-8"))
        self.assertEqual(record.get("subject"), "release-rule")
        self.assertEqual(record.get("approved_at"), "2026-09-11T00:00:00Z")
        review = self.memory / f"reviews/{record['admission']['review_id']}.json"
        contents = review.read_bytes()
        review.unlink()
        self.assertEqual(self.selected(), [])
        review.write_bytes(contents)
        self.assertEqual(self.selected(), ["corrected"])

    def test_replaying_a_completed_operation_cannot_replace_a_newer_approval(self) -> None:
        apply_memory_reapproval(self.paths, self.plan, transaction_executor=execute_memory_lifecycle)
        correction = build_memory_correction(
            self.paths, "corrected", 2, "Release checklist requires two signoffs.",
            candidate_id="second", now=NOW,
        )
        apply_memory_correction(self.paths, correction, transaction_executor=execute_memory_lifecycle)
        latest = build_memory_reapproval(self.paths, "second", reviewer_claim="operator", now=NOW)
        apply_memory_reapproval(self.paths, latest, transaction_executor=execute_memory_lifecycle)
        execute_memory_lifecycle(self.paths, self.plan)
        record = json.loads(self.record_path.read_text(encoding="utf-8"))
        self.assertEqual(record["revision"], 3)
        (self.memory / f"reviews/{record['admission']['review_id']}.json").unlink()
        self.assertEqual(self.selected(), [])

    def test_malformed_subject_in_replacement_does_not_group_unrelated_records(self) -> None:
        path = self.memory / "candidates/change.json"
        candidate = json.loads(path.read_text(encoding="utf-8"))
        candidate["replacement"]["subject"] = "RELEASE RULE"
        atomic_write_json(path, candidate, private=True)
        plan = build_memory_reapproval(self.paths, "change", reviewer_claim="operator", now=NOW)
        apply_memory_reapproval(self.paths, plan, transaction_executor=execute_memory_lifecycle)
        self.assertNotIn("subject", json.loads(self.record_path.read_text(encoding="utf-8")))
        self.assertCountEqual(self.selected(), ["other", "corrected"])

    def test_failed_preflight_cannot_make_an_unreviewed_copy_supersede_a_fact(self) -> None:
        def refuse(paths: OmhPaths) -> None:
            raise ValueError("refused")

        with self.assertRaisesRegex(ValueError, "refused"):
            execute_memory_lifecycle(self.paths, self.plan, preflight=refuse)
        record = next(m.payload for m in self.plan.mutations if m.artifact_kind == "record")
        atomic_write_json(self.record_path, record, private=True)
        self.assertEqual(self.selected(), ["other"])
