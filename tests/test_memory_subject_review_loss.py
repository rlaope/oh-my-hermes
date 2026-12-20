"""A missing review can withhold a known replacement but cannot approve one."""
from __future__ import annotations

from contextlib import chdir
import json
from pathlib import Path
from unittest.mock import patch

from _cli_harness import run_cli
from memory_recall_fixture import GLOBAL, NOW, reviewed
from omh.plugin_bundle.omh import memory_admission
from omh.plugin_bundle.omh.memory_admission import approve_project_memory_candidate, capture_project_memory_candidate
from omh.plugin_bundle.omh.memory_records import read_record_store_snapshot, select_prefetch_records
from omh.workflows.memory import set_memory_pin
from test_memory_lifecycle_tool import _Home, start
from test_memory_prefetch_canonical import included_ids, rendered_ids, serve

_SUBJECT = "titanium-queue"
_QUERY = "Titanium queue"
_OLD = "Titanium queue limit is ten."
_NEW = "Titanium queue limit is twenty."
_EARLY = "2026-09-01T00:00:00Z"
_LATE = "2026-09-02T00:00:00Z"


class SubjectReviewLossTests(_Home):
    def _legacy(self, name: str, *, home: Path | None = None, **fields) -> Path:
        """Write a pair as it would exist before any provider opened this store."""
        memory = (home or self.store) / "memory"
        fields.setdefault("scope", GLOBAL)
        fields.setdefault("summary", _OLD if name == "old" else _NEW)
        fields.setdefault("approved_at", _EARLY if name == "old" else _LATE)
        record, review = reviewed(name, subject=_SUBJECT, **fields)
        record_path = memory / "records" / f"{name}.json"
        review_path = memory / "reviews" / f"{review['review_id']}.json"
        for path, row in ((record_path, record), (review_path, review)):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(row), encoding="utf-8")
        return review_path

    def _selected(self, *homes: Path, writable: bool = False, target: str = "hermes") -> list[str]:
        snapshot = read_record_store_snapshot(homes or (self.store,), write_cache=writable)
        return included_ids(select_prefetch_records(
            snapshot, _QUERY, allowed_scopes=[GLOBAL], required_scope_kinds=(),
            executor_target=target, query_fallback=False, now=NOW,
        ))

    def _cli(self) -> list[str]:
        with chdir(self.root):
            status, stdout, stderr = run_cli([
                "--omh-home", str(self.store), "--hermes-home", str(self.root / ".hermes"),
                "memory", "recall", _QUERY,
            ])
        self.assertEqual(status, 0, stderr)
        return [item["record_id"] for item in json.loads(stdout)["included_records"]]

    def test_lost_review_after_a_writable_read_blocks_a_pinned_predecessor_until_restoration(self) -> None:
        self._legacy("old")
        review = self._legacy("new")
        set_memory_pin(self.paths, "old", pinned=True)
        self.assertEqual(self._selected(writable=True), ["new"])
        contents = review.read_bytes()
        review.unlink()

        before = self.store_bytes()
        self.assertEqual(self._selected(), [])
        self.assertEqual(self.store_bytes(), before)
        self.assertEqual(self._cli(), [])
        live = start(self.store, self.root, "after-loss")
        self.assertEqual(self.recalled(_SUBJECT, session_id="after-loss"), [])
        self.assertEqual(rendered_ids(serve(live, _QUERY)), [])
        receipt = live.latest_prefetch_receipt()
        self.assertIsNotNone(receipt)
        self.assertNotIn('"new"', json.dumps(receipt))
        self.assertNotIn(_NEW, json.dumps(receipt))
        self.assertFalse(review.exists())

        review.write_bytes(contents)
        restored = start(self.store, self.root, "after-restoration")
        self.assertEqual(rendered_ids(serve(restored, _QUERY)), ["new"])

    def test_successful_approval_protects_the_subject_before_the_first_snapshot(self) -> None:
        def approve(summary: str, stamp: str) -> dict:
            candidate = capture_project_memory_candidate(
                self.store, summary, scope_kind="user-global", scope_ref="default",
                subject=_SUBJECT, force_review=True, clock=lambda: stamp,
            )["candidate"]
            return approve_project_memory_candidate(
                self.store, candidate["candidate_id"], clock=lambda: stamp,
            )["record"]

        old = approve(_OLD, _EARLY)
        current = approve(_NEW, _LATE)
        review = self.memory / "reviews" / f"{current['admission']['review_id']}.json"
        contents = review.read_bytes()
        review.unlink()
        self.assertEqual(self._selected(), [])
        self.assertEqual(self._cli(), [])
        self.assertEqual(rendered_ids(serve(start(self.store, self.root, "cold-start"), _QUERY)), [])
        review.write_bytes(contents)
        self.assertEqual(self._selected(), [current["record_id"]])
        self.assertTrue(self.record_path(old["record_id"]).is_file())

    def test_never_reviewed_file_cannot_hide_an_approved_fact(self) -> None:
        self._legacy("old")
        self._legacy("orphan").unlink()
        self.assertEqual(self._cli(), ["old"])
        self.assertEqual(rendered_ids(serve(self.live, _QUERY)), ["old"])
        self.assertEqual(self._selected(), ["old"])

    def test_interrupted_approval_cannot_hide_the_still_reviewed_value(self) -> None:
        self._legacy("old")
        candidate = capture_project_memory_candidate(
            self.store, _NEW, scope_kind="user-global", scope_ref="default", subject=_SUBJECT,
            force_review=True, clock=lambda: _LATE,
        )["candidate"]
        with patch.object(memory_admission, "write_project_memory_review_decision", side_effect=OSError("full disk")):
            with self.assertRaises(OSError):
                approve_project_memory_candidate(self.store, candidate["candidate_id"], clock=lambda: _LATE)
        self.assertEqual(self._cli(), ["old"])
        self.assertEqual(self._selected(writable=True), ["old"])
        self.assertEqual(rendered_ids(serve(self.live, _QUERY)), ["old"])

    def test_newer_approval_can_replace_a_value_whose_review_went_missing(self) -> None:
        self._legacy("old")
        review = self._legacy("new")
        self.assertEqual(self._selected(writable=True), ["new"])
        review.unlink()
        self._legacy("latest", approved_at="2026-09-03T00:00:00Z", summary="Titanium queue limit is thirty.")
        self.assertEqual(self._selected(), ["latest"])
        self.assertEqual(self._cli(), ["latest"])
        self.assertEqual(rendered_ids(serve(self.live, _QUERY)), ["latest"])

    def test_a_lost_review_only_holds_back_records_for_the_same_lens(self) -> None:
        self._legacy("old")
        review = self._legacy("private", perspective={"observer": "hermes", "observed": "codex"})
        self.assertEqual(self._selected(target="codex", writable=True), ["private"])
        review.unlink()
        self.assertEqual(self._selected(target="codex"), [])
        self.assertEqual(self._selected(target="hermes"), ["old"])
        self.assertEqual(rendered_ids(serve(self.live, _QUERY)), ["old"])

    def test_a_reviewed_copy_in_another_home_can_still_supply_the_current_value(self) -> None:
        self._legacy("old")
        review = self._legacy("new")
        self.assertEqual(self._selected(writable=True), ["new"])
        review.unlink()
        other = self.root / "second"
        self._legacy("new", home=other)
        self.assertEqual(self._selected(self.store, other), ["new"])
        self.assertEqual(self._selected(other, self.store), ["new"])

    def test_unrelated_reviewed_id_in_another_home_cannot_unblock_an_old_subject(self) -> None:
        self._legacy("old")
        review = self._legacy("new")
        self.assertEqual(self._selected(writable=True), ["new"])
        review.unlink()
        other = self.root / "second"
        self._legacy("new", home=other, scope={"kind": "project", "ref": "unrelated"})
        self.assertEqual(self._selected(self.store, other), [])
        self.assertEqual(self._selected(other, self.store), [])

    def test_a_damaged_review_cannot_restore_a_previously_replaced_value(self) -> None:
        self._legacy("old")
        review = self._legacy("new")
        self.assertEqual(self._selected(writable=True), ["new"])
        data = json.loads(review.read_text(encoding="utf-8"))
        review.write_text(json.dumps({**data, "payload_digest": "0" * 64}), encoding="utf-8")
        self.assertEqual(self._selected(), [])
        self.assertEqual(self._cli(), [])
        self.assertEqual(rendered_ids(serve(self.live, _QUERY)), [])

    def test_an_orphan_cannot_move_a_previous_approval_to_a_new_subject(self) -> None:
        self._legacy("old")
        review = self._legacy("new")
        self.edit_record("new", subject="unrelated")
        self.assertCountEqual(self._selected(writable=True), ["old", "new"])
        review.unlink()
        # The normal payload digest does not bind the subject.
        self.edit_record("new", subject=_SUBJECT)
        self.assertEqual(self._cli(), ["old"])
        self.assertEqual(self._selected(), ["old"])

    def test_an_invisible_same_id_cannot_expose_a_missing_holder_in_the_receipt(self) -> None:
        self._legacy("old")
        review = self._legacy("new")
        self.assertEqual(self._selected(writable=True), ["new"])
        review.unlink()
        other = self.root / "codex"
        self._legacy("new", home=other, perspective={"observer": "hermes", "observed": "codex"})
        snapshot = read_record_store_snapshot((self.store, other), write_cache=False)
        selection = select_prefetch_records(
            snapshot, _QUERY, allowed_scopes=[GLOBAL], required_scope_kinds=(), executor_target="hermes", now=NOW,
        )
        self.assertEqual(included_ids(selection), [])
        self.assertNotIn('"new"', json.dumps(selection.pack))
        self.assertEqual(selection.exclusion_reason_counts.get("subject_review_missing"), 1)

    def test_proof_has_only_digests_and_ignores_incomplete_operations(self) -> None:
        self._legacy("old")
        self._legacy("new", operation_id="pending")
        self._selected(writable=True)
        path = self.memory / "subject-reviews.json"
        proofs = json.loads(path.read_text(encoding="utf-8"))["records"]
        self.assertEqual(len(proofs), 1)
        operations = self.memory / "operations"
        operations.mkdir(exist_ok=True)
        (operations / "pending.json").write_text('{"state":"completed"}', encoding="utf-8")
        self.assertEqual(self._selected(writable=True), ["new"])
        proofs = json.loads(path.read_text(encoding="utf-8"))["records"]
        self.assertEqual(len(proofs), 2)
        for key, values in proofs.items():
            self.assertEqual(len(values), 2)
            for digest in [key, *values]:
                self.assertRegex(digest, r"^[0-9a-f]{64}$")

    def test_malformed_proof_never_substitutes_for_a_missing_review(self) -> None:
        self._legacy("old")
        review = self._legacy("new")
        self.assertEqual(self._selected(writable=True), ["new"])
        review.unlink()
        path = self.memory / "subject-reviews.json"
        path.write_text("{", encoding="utf-8")
        self.assertEqual(self._selected(), ["old"])
        self.assertEqual(path.read_text(encoding="utf-8"), "{")
