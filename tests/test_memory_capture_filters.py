"""An owner restart can rule out unchanged files without trusting cached approvals."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _platform_support import requires_secure_dir_io

load_local_package()
from omh.plugin_bundle.omh import _memory_capture_origin as origin, _memory_capture_scan as scan
from omh.plugin_bundle.omh import hermes_memory, memory_records, memory_sqlite_index as index, memory_store_io as store
from omh.workflows.memory_multisession_bench import _bench_record, _seed_store

_SUMMARY = "Blue cranes enter the warehouse at noon."
_NOW = datetime(2031, 6, 1, tzinfo=timezone.utc)


def _probe(home: Path) -> dict:
    restored, stamp = index.restore_owner_filters(home / "memory")

    def matches(summary: str, threshold: int, subject: str = "") -> list[str]:
        candidate = {"summary": summary, "subject": subject}
        return [row["record_id"] for row in scan.matching_records(home, candidate, threshold)]

    return {
        "restored": restored,
        "no_deadlines": stamp is not None,
        "duplicate": matches(_SUMMARY, 100),
        "similar": matches(_SUMMARY.replace("noon", "midnight"), 50),
        "subject": matches("Schedule the audit.", 100, "shipping"),
        "hints": [row["record_id"] for row in scan.unique_hint_records(home, {"cranes"}) or []],
        "reviews": list(scan.matching_reviews(home, {"review_cranes"})),
    }


@requires_secure_dir_io
class CaptureFilterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve() / ".omh"
        self.memory = self.home / "memory"
        self.db = index.sqlite_index_path(self.memory)
        self.enterContext(patch.object(origin, "_MIN_FILES", 1))
        for memo in (scan._records, scan._reviews):
            self.enterContext(patch.object(memo, "entries", {}))
        _seed_store(self.home, [
            _bench_record("cranes", _SUMMARY, approved_at="2031-05-03T10:00:00Z"),
            _bench_record("vans", "Vans leave every Monday.", approved_at="2031-05-04T10:00:00Z", subject="shipping"),
            _bench_record("docs", "Backups are stored offline.", approved_at="2031-05-05T10:00:00Z"),
        ])
        errors = []
        memory_records.RecordReadWindow().read(self.memory, errors)
        self.assertEqual(errors, [])
        # A filesystem with entirely coarse change times cannot reuse either section.
        self.reusable = all(
            any(scan._pack_stamp(path.stat(), 0) is not None for path in (self.memory / section).glob("*.json"))
            for section in ("records", "reviews")
        )
        scan._records.entries.clear()
        scan._reviews.entries.clear()

    def test_filter_matches_across_process_hash_seeds(self) -> None:
        code = (
            "import json, sys\n"
            "from pathlib import Path\n"
            "from test_memory_capture_filters import _probe\n"
            "print(json.dumps(_probe(Path(sys.argv[1]))))"
        )
        for seed in ("7", "529"):
            with self.subTest(seed=seed):
                result = subprocess.run(
                    [sys.executable, "-P", "-c", code, str(self.home)], capture_output=True, text=True, check=True,
                    env={**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(Path(__file__).resolve().parent)},
                    timeout=30,
                )
                self.assertEqual(json.loads(result.stdout), {
                    "restored": self.reusable, "no_deadlines": self.reusable,
                    "duplicate": ["cranes"], "similar": ["cranes"],
                    "subject": ["vans"], "hints": ["cranes"], "reviews": ["review_cranes"],
                })

    def test_missing_or_damaged_filters_rebuild_without_any_record_delta(self) -> None:
        for damage in ("missing", "corrupt"):
            with self.subTest(damage=damage):
                with closing(sqlite3.connect(self.db)) as db, db:
                    if damage == "missing":
                        db.execute("DELETE FROM index_meta WHERE key LIKE 'capture-filter/v1/%'")
                    else:
                        db.execute("UPDATE index_meta SET value=zeroblob(length(value)) WHERE key='capture-filter/v1/reviews'")
                scan._records.entries.clear()
                scan._reviews.entries.clear()
                self.assertEqual(index.restore_owner_filters(self.memory), (False, None))
                self.assertFalse(scan._records.entries)
                self.assertFalse(scan._reviews.entries)
                window = memory_records.RecordReadWindow()
                window.prime_capture(self.memory, hermes_memory.ExpiryReadWindow(index.directory_fingerprint))
                result = _probe(self.home)
                self.assertEqual(result["duplicate"], ["cranes"])
                self.assertEqual(result["restored"], self.reusable)

    def test_restore_never_follows_or_recreates_a_missing_key(self) -> None:
        key = self.memory / ".capture-cache.key"
        target = key.rename(self.home / "outside")
        key.symlink_to(target)
        self.assertEqual(index.restore_owner_filters(self.memory), (False, None))
        key.unlink()
        self.assertEqual(index.restore_owner_filters(self.memory), (False, None))
        self.assertFalse(key.exists())

    def test_changed_files_and_late_duplicate_review_win_after_restore(self) -> None:
        self.assertEqual(index.restore_owner_filters(self.memory)[0], self.reusable)
        path = self.memory / "records/cranes.json"
        row = json.loads(path.read_text())
        edited = {**row, "summary": "All deliveries now require signature."}
        store.atomic_write_json(path, edited)
        review = {"review_id": "review_cranes", "payload_digest": "0" * 64}
        store.atomic_write_json(self.memory / "reviews/zzz.json", review)
        self.assertEqual(scan.matching_records(self.home, edited, 100), [edited])
        self.assertEqual(scan.matching_reviews(self.home, {"review_cranes"}), {"review_cranes": review})

    def test_coarse_clock_expiry_uses_the_bytes_that_were_fingerprinted(self) -> None:
        path = self.memory / "records/new.json"
        store.atomic_write_json(path, {"ttl": {"expires_at": ""}})
        directory = path.parent
        check = scan.absence_check(directory)
        body = b'{"ttl": {"expires_at": "2001-01-01T00:00:00Z"}}'
        with (
            patch.object(index, "_coarse_clock", return_value=True),
            patch.object(index, "_checked_bytes", return_value=body),
            patch.object(store, "_read_text_at", side_effect=AssertionError("second read")),
        ):
            self.assertIsNone(index.directory_fingerprint(directory, require=check))

    def test_expiry_from_cached_or_new_legacy_files_requires_a_full_count(self) -> None:
        for section in ("ttl", "retention"):
            with self.subTest(section=section):
                path = self.memory / "records/legacy.json"
                store.atomic_write_json(path, {
                    "schema_version": "project_memory_record/v1", "review_status": "approved",
                    section: {"expires_at": "2031-05-29T10:00:00Z"},
                })
                for cached in (False, True):
                    if cached:
                        memory_records.RecordReadWindow().read(self.memory, [])
                    self.assertIsNone(index.restore_owner_filters(self.memory)[1])
                    expiry = hermes_memory.ExpiryReadWindow(index.directory_fingerprint)
                    memory_records.RecordReadWindow().prime_capture(self.memory, expiry)
                    counts = hermes_memory.count_record_expiry(self.home, now=_NOW, _window=expiry)
                    self.assertEqual(counts, {"expired": 1, "expiring_soon": 0})
