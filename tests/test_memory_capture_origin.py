"""Owner restarts can reconstruct negative filters only from verified source rows."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _platform_support import requires_secure_dir_io

load_local_package()
from omh.plugin_bundle.omh import _memory_capture_origin as origin, _memory_capture_scan as scan
from omh.plugin_bundle.omh import memory_admission, memory_records, memory_sqlite_index as index, memory_store_io as store
from omh.workflows.memory_multisession_bench import _bench_record, _seed_store


@requires_secure_dir_io
class CaptureOriginTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve() / ".omh"
        self.memory = self.home / "memory"
        self.key = self.memory / ".capture-cache.key"
        self.db = index.sqlite_index_path(self.memory)
        self.enterContext(patch.object(origin, "_MIN_FILES", 1))
        for memo in (scan._records, scan._reviews, scan._candidates):
            self.enterContext(patch.object(memo, "entries", {}))
        _seed_store(self.home, [
            _bench_record(
                f"record_{i}", f"Warehouse {i} stores crates at aisle {i}.",
                approved_at="2031-06-09T09:00:00Z", scope_kind="user-global", scope_ref="default",
            )
            for i in range(8)
        ])
        self.record = json.loads((self.memory / "records/record_0.json").read_text())
        review_id = self.record["admission"]["review_id"]
        self.review = json.loads((self.memory / "reviews" / (review_id + ".json")).read_text())

    def restart(self) -> list[dict]:
        scan._records.entries = {}
        scan._reviews.entries = {}
        errors = []
        _, rows, _ = memory_records.RecordReadWindow().read(self.memory, errors)
        self.assertEqual(errors, [])
        return rows

    def fine_files(self, section: str) -> set[str]:
        directory = self.memory / section
        return {p.name for p in directory.iterdir() if scan._pack_stamp(p.stat(), hash(directory.absolute()))}

    def test_restart_and_first_save_skip_unrelated_canonical_payloads(self) -> None:
        self.restart()
        self.assertEqual(self.key.stat().st_mode & 0o777, 0o600)
        eligible = self.fine_files("records") | self.fine_files("reviews")
        with patch.object(store, "_read_text_at", wraps=store._read_text_at) as read:
            self.restart()
            result = memory_admission.capture_project_memory_candidate(
                self.home, "The shipping team meets every Wednesday.", scope_kind="user-global", on_duplicate="skip",
            )
        self.assertEqual(result["receipt_state"], "replay_ready")
        self.assertFalse({call.args[1] for call in read.call_args_list} & eligible)
        # A new record and review join the next window without dropping older proofs.
        self.assertEqual(len(self.restart()), 9)
        with patch.object(store, "_read_text_at", wraps=store._read_text_at) as read:
            self.assertEqual(len(self.restart()), 9)
        read.assert_not_called()

    def test_changed_sqlite_payload_cannot_hide_a_duplicate(self) -> None:
        self.restart()
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute(
                "UPDATE indexed_files SET payload_json=? WHERE kind='records' AND filename='record_0.json'",
                (json.dumps({**self.record, "summary": "An unrelated cached value."}),),
            )
        with patch.object(store, "_read_text_at", wraps=store._read_text_at) as read:
            self.assertIn(self.record, self.restart())
        self.assertEqual([call.args[1] for call in read.call_args_list], ["record_0.json"])
        self.assertIn(self.record, scan.matching_records(self.home, self.record, 100))

    def test_late_duplicate_review_still_wins_in_file_order(self) -> None:
        self.restart()
        self.restart()
        replacement = {**self.review, "payload_digest": "0" * 64}
        store.atomic_write_json(self.memory / "reviews/zzz.json", replacement)
        wanted = self.review["review_id"]
        self.assertEqual(scan.matching_reviews(self.home, {wanted})[wanted], replacement)

    def test_missing_or_damaged_origins_require_one_canonical_refresh(self) -> None:
        self.restart()
        for damage in ("delete", "replace", "remove key"):
            with self.subTest(damage=damage):
                if damage == "remove key":
                    self.key.unlink()
                else:
                    with closing(sqlite3.connect(self.db)) as db, db:
                        change = "DELETE FROM index_meta" if damage == "delete" else "UPDATE index_meta SET value=zeroblob(32)"
                        db.execute(change + " WHERE key='capture-origin/v1/records'")
                with patch.object(store, "_read_text_at", wraps=store._read_text_at) as read:
                    self.assertIn(self.record, self.restart())
                names = {call.args[1] for call in read.call_args_list}
                self.assertEqual(names & self.fine_files("records"), self.fine_files("records"))
                with patch.object(store, "_read_text_at", wraps=store._read_text_at) as read:
                    self.assertIn(self.record, self.restart())
                read.assert_not_called()

    def test_unavailable_nonprivate_or_incomplete_key_cannot_seed_from_sqlite(self) -> None:
        self.restart()
        self.key.chmod(0o644)
        self.restart()
        self.assertEqual(scan._records.entries, {})
        self.key.chmod(0o600)
        self.key.write_bytes(b"partial")
        self.restart()
        self.assertEqual(scan._records.entries, {})
        self.assertEqual(self.key.read_bytes(), b"partial")
        with patch.object(origin, "_local_key", side_effect=PermissionError):
            self.restart()
        self.assertEqual(scan._reviews.entries, {})
        self.assertIn(self.record, scan.matching_records(self.home, self.record, 100))

    def test_readonly_lookup_never_creates_a_key_or_writes_provenance(self) -> None:
        folder = self.memory / "records"
        index.load_cached_json_dir(self.memory, "records", folder)
        before = self.db.read_bytes()
        rows = index.load_cached_json_dir(self.memory, "records", folder, compact=True, write_cache=False)
        self.assertIn(self.record, rows)
        self.assertFalse(self.key.exists())
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(scan._records.entries, {})

    def test_coarse_clock_cannot_contribute_a_negative_filter(self) -> None:
        with patch.object(origin, "CaptureOrigins", autospec=True) as origins:
            seed = scan.CaptureSeed(self.memory / "records", origins)
            seed.cached(("record_0.json", 123, 456, 1, 1000), json.dumps(self.record), self.record)
            seed.publish()
        origins.verify.assert_not_called()
        self.assertEqual(scan._records.entries, {})
