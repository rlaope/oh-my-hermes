"""A warmed capture may skip unrelated payloads, never revalidation of a match."""
from __future__ import annotations

from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _platform_support import requires_secure_dir_io

load_local_package()
from omh.plugin_bundle.omh import _memory_capture_scan as scan, memory_admission, memory_store_io
from omh.plugin_bundle.omh.tools import memory_tool
from project_identity_fixture import seed_project_identity
from test_memory_prefetch_canonical import SESSION, provider


class CaptureScalingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        seed_project_identity(self.root)
        self.store = self.root / ".omh"
        self.memory = self.store / "memory"
        (self.root / ".hermes").mkdir()
        self.enterContext(patch.dict(os.environ, {"OMH_HOME": str(self.store), "HERMES_HOME": str(self.root / ".hermes")}))
        provider(self.root)

    def save(self, summary: str, **kwargs: object) -> dict:
        return json.loads(memory_tool.omh_memory_handler(
            {"action": "capture", "summary": summary, **kwargs}, cwd=str(self.root), session_id=SESSION,
        ))

    def seed(self) -> None:
        for i in range(12):
            self.assertEqual(self.save(f"The warehouse {i} stores crates at aisle {i}.")["status"], "remembered")

    @requires_secure_dir_io
    def test_a_warm_save_does_not_reopen_every_unrelated_payload(self) -> None:
        self.seed()
        with patch.object(memory_store_io, "_read_object_at", wraps=memory_store_io._read_object_at) as read:
            saved = self.save("The team meets every Tuesday at noon.")
        self.assertEqual(saved["receipt_state"], "replay_ready")
        self.assertLess(read.call_count, 10)

    def test_similar_capture_only_ranks_the_named_records_when_there_are_no_competitors(self) -> None:
        self.seed()
        held = self.save("The staging database runs postgres 16.")
        with patch.object(memory_tool, "select_prefetch_records", wraps=memory_tool.select_prefetch_records) as select:
            new = self.save("The staging database runs postgres 17.")
        self.assertEqual(new["similar_record_id"], held["record_id"])
        self.assertCountEqual(new["recalls_now"], [new["record_id"], held["record_id"]])
        self.assertEqual({record["record_id"] for record in select.call_args.args[0].records}, set(new["recalls_now"]))

    def test_a_rewritten_held_candidate_can_be_retired_on_the_next_capture(self) -> None:
        candidate = memory_admission.capture_project_memory_candidate(
            self.store, "The Canary team meets on Tuesdays.", scope_kind="user-global", force_review=True,
        )["candidate"]
        path = self.memory / "candidates" / (candidate["candidate_id"] + ".json")
        self.save("The lobby is open in the afternoons.")
        previous = path.stat()
        revised = {**candidate, "summary": "The Quartz team meets on Tuesdays."}
        memory_store_io.atomic_write_json(path, revised)
        os.utime(path, ns=(previous.st_atime_ns, previous.st_mtime_ns))
        successor = self.save(revised["summary"], scope="user")
        self.assertEqual(json.loads(path.read_text())["recaptured_as"], successor["candidate_id"])

    def test_a_review_id_at_a_different_filename_still_wins_in_file_order(self) -> None:
        summary = "The dispatch crew ships from the south dock."
        saved = self.save(summary)
        directory = self.memory / "reviews"
        [original] = directory.glob("*.json")
        later = directory / "zzz.json"
        review = json.loads(original.read_text())
        memory_store_io.atomic_write_json(later, {**review, "review_id": "other"})
        self.assertEqual(self.save(summary)["record_id"], saved["record_id"])
        memory_store_io.atomic_write_json(later, {**review, "payload_digest": "0" * 64})
        retried = self.save(summary)
        self.assertEqual(retried["status"], "remembered")
        self.assertNotEqual(retried["record_id"], saved["record_id"])

    def test_changed_summary_and_perspective_are_rechecked_before_showing_a_hint(self) -> None:
        old = "The staging database runs postgres 16."
        seen = self.save(old, scope="user")
        self.save("Parking permits are available on Wednesdays.")
        path = self.memory / "records" / (seen["record_id"] + ".json")
        record = json.loads(path.read_text())
        memory_store_io.atomic_write_json(path, {**record, "perspective": {"observer": "hermes", "observed": "codex"}})
        hidden = self.save("The staging database runs postgres 17.", scope="user")
        self.assertEqual(hidden["status"], "remembered")
        self.assertNotIn(seen["record_id"], json.dumps(hidden))
        self.assertNotIn("similar_summary", hidden)

    def test_duplicate_summary_and_multi_home_hints_keep_the_full_selector(self) -> None:
        one = self.save("The staging database runs postgres 16.", scope="user")
        two = self.save("The staging database runs postgres 16.", scope="project")
        self.assertNotEqual(one["record_id"], two["record_id"])
        lens = memory_tool._session_lens({"session_id": SESSION})
        ids = {one["record_id"], two["record_id"]}
        self.assertIsNone(memory_tool._hint_snapshot(lens, ids))
        self.assertEqual(len(memory_tool._recallable_ids(lens, ids) & ids), 1)
        third = self.save("Orchards are inspected twice a year.")
        other = self.root / "other"
        (other / "memory").mkdir(parents=True)
        merged = replace(lens, homes=(other, self.store))
        self.assertIsNone(memory_tool._hint_snapshot(merged, {third["record_id"]}))
        self.assertIn(third["record_id"], memory_tool._recallable_ids(merged, {third["record_id"]}))

    def test_portable_reads_and_colliding_hashes_do_not_decide_similarity(self) -> None:
        with patch.object(memory_store_io, "_CAN_SCAN_AT", False), patch.object(scan, "hash", lambda _: 42, create=True):
            old = self.save("The staging database runs postgres 16.")
            different = self.save("Orchards are inspected twice a year.")
            self.assertNotIn("similar_record_id", different)
            changed = self.save("The staging database runs postgres 17.")
            self.assertEqual(changed["similar_record_id"], old["record_id"])
            self.assertEqual(self.save("The staging database runs postgres 17.")["record_id"], changed["record_id"])

    def test_cache_overflow_still_checks_the_tail_and_never_retains_summaries(self) -> None:
        with patch.object(scan, "_MAX_FILES", 2):
            self.seed()
            last = self.save("The warehouse 11 stores crates at aisle 11.")
            self.assertEqual(last["status"], "already_remembered")
            for index in (scan._candidates, scan._records, scan._reviews):
                self.assertLessEqual(len(index.entries), 2)
                self.assertNotIn("warehouse", repr(index.entries))
