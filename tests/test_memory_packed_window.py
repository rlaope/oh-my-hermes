"""Large owner windows keep bounded bytes, never an expanded corpus between turns."""
from __future__ import annotations

from datetime import timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()
from memory_recall_fixture import GLOBAL, reviewed  # noqa: E402
from omh.plugin_bundle.omh import memory_recall_selector as selector, memory_records as records  # noqa: E402
from omh.plugin_bundle.omh import memory_recall_support as support  # noqa: E402
from test_memory_prefetch_canonical import NOW, provider, rendered_ids, serve  # noqa: E402
from test_memory_render_cost import _write  # noqa: E402


class PackedWindowTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.directory = self.root / ".omh" / "memory"
        self.first = reviewed("mem-a", scope=GLOBAL, summary="Quartz delivery happens on Friday.", revalidation={})
        self.second = reviewed("mem-b", scope=GLOBAL, summary="Jade hours are on Tuesday.",
                               revalidation={"deadline": (NOW + timedelta(hours=1)).isoformat()})
        for pair in (self.first, self.second):
            _write(self.root, *pair)
        if records.directory_fingerprint(self.directory / "records") is None:
            self.skipTest("A reliable POSIX fingerprint is required for reuse")
        cap = patch.object(records, "_DECODED_WINDOW_ROWS", 1)
        cap.start()
        self.addCleanup(cap.stop)
        self.live = provider(self.root)
        self.addCleanup(self.live.shutdown)
        self.live._read_window.clear()

    def test_warm_read_reuses_validated_bytes_without_retaining_rows_or_lexical_references(self):
        with patch.object(records, "_read_reviews", wraps=records._read_reviews) as read:
            self.assertIn("mem-a", rendered_ids(serve(self.live, "Quartz", now=NOW)))
            window = self.live._read_window
            self.assertFalse(window.memo.entries)
            self.assertFalse(window.memo.terms._rows)
            self.assertTrue(window.memo.packed_entries)
            self.assertTrue(all(isinstance(value, bytes) for value in window.memo.packed_entries.values()))
            self.live.queue_prefetch("Jade", now=NOW)
            self.assertIn("mem-b", rendered_ids(self.live.render_pack(now=NOW)))
            with patch.object(selector, "_evaluate_memory_artifact", wraps=selector._evaluate_memory_artifact) as checks:
                later = self.live.render_pack(now=NOW + timedelta(hours=2))
                self.assertNotIn("mem-b", rendered_ids(later))
                self.assertEqual([call.args[0]["record_id"] for call in checks.call_args_list], ["mem-b"])
            self.assertEqual(read.call_count, 1)
        self.live.shutdown()
        self.assertFalse(window._homes)
        self.assertFalse(window.memo.packed_entries)

    def test_in_place_edit_and_review_removal_revoke_cached_approval(self):
        # Queue without consuming the pack: a consumed revision is withheld
        # on later turns independently of its eligibility.
        self.live.queue_prefetch("Quartz", now=NOW)
        self.assertIn("mem-a", rendered_ids(self.live.render_pack(now=NOW)))
        path = self.directory / "records" / "mem-a.json"
        original = path.read_bytes()
        self.assertIn(b"Friday", original)
        info = path.stat()
        path.write_bytes(original.replace(b"Friday", b"Monday"))
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        self.assertNotIn("mem-a", rendered_ids(self.live.render_pack(now=NOW)))
        _write(self.root, *self.first)
        self.assertIn("mem-a", rendered_ids(self.live.render_pack(now=NOW)))
        (self.directory / "reviews" / (self.first[1]["review_id"] + ".json")).unlink()
        self.assertNotIn("mem-a", rendered_ids(self.live.render_pack(now=NOW)))

    def test_overflow_falls_back_to_full_reader_and_never_drops_tail(self):
        for name in ("_MAX_WINDOW_BYTES", "_MAX_PACKED_INPUT_BYTES", "_MAX_WINDOW_ROWS"):
            with self.subTest(name=name), patch.object(records, name, 1):
                live = provider(self.root)
                self.assertIn("mem-b", rendered_ids(serve(live, "Jade", now=NOW)))
                self.assertFalse(live._read_window._homes)
                self.assertFalse(live._read_window.memo.packed_entries)
                live.shutdown()

    def test_reviewed_rows_are_independent_and_expiry_coverage_requires_all_files(self):
        window = self.live._read_window
        first = records.read_record_store_snapshot([self.directory.parent], _window=window)
        self.assertEqual(first.digest_records(self.directory.parent), list(first.records))
        first.records[0]["summary"] = "changed after loading"
        current, reviews = window.reviewed_rows(self.directory)
        self.assertEqual(current[0]["summary"], self.first[0]["summary"])
        self.assertEqual(reviews, window.current_reviews(self.directory))
        stamp = records.directory_fingerprint(self.directory / "records")
        self.assertEqual(window.complete_records(self.directory, stamp), current)
        (self.directory / "records" / "unadmitted.json").write_text(json.dumps({"legacy": True}))
        self.assertIsNone(first.digest_records(self.directory.parent))
        changed = records.read_record_store_snapshot([self.directory.parent], _window=window)
        self.assertIsNone(changed.digest_records(self.directory.parent))
        stamp = records.directory_fingerprint(self.directory / "records")
        self.assertIsNone(window.complete_records(self.directory, stamp))

    def test_identical_ids_cannot_reuse_an_unrelated_pair_of_payloads(self):
        serve(self.live, "Quartz", now=NOW)
        memo = self.live._read_window.memo
        record, review = self.first
        self.assertIsNotNone(memo.lookup(record, review))
        self.assertIsNone(memo.lookup(dict(record, summary="New value"), review))
        self.assertIsNone(memo.lookup(record, dict(review, decision="denied")))
        self.assertIsNone(memo.lookup(record, None))

    def test_terms_key_on_content_and_tags_and_stop_growing_at_budget(self):
        terms = support.LiveTerms(packed=True)
        record, _ = self.first
        original = terms.lookup(record, record["summary"])
        with patch.object(support, "_memory_token_list", wraps=support._memory_token_list) as tokenize:
            self.assertEqual(terms.lookup(dict(record), record["summary"]), original)
            self.assertFalse(tokenize.called)
            updated = terms.lookup(dict(record, tags=["Jade"]), record["summary"])
            self.assertEqual(updated[2], "jade")
            self.assertTrue(tokenize.called)
        terms._remaining = 0
        self.assertIsNone(terms.lookup(record, "Replacement"))
        self.assertEqual(terms.lookup(record, record["summary"]), original)

    def test_digest_avoids_second_disk_read_only_for_complete_v2_directory(self):
        from omh.plugin_bundle.omh import memory_session_digest as digest

        home = self.directory.parent
        snapshot = records.read_record_store_snapshot([home], _window=self.live._read_window)
        def counts():
            return digest.session_digest_counts(
                [home], home, since=NOW - timedelta(days=1000), until=NOW + timedelta(days=1000),
                journal_limit=20, _snapshot_rows=snapshot.digest_records,
            )[0]
        with patch.object(digest, "_records", wraps=digest._records) as scan:
            original = counts()
            scan.assert_not_called()
            legacy = {"schema_version": "project_memory_record/v1", "review_status": "approved",
                      "record_id": "legacy", "created_at": NOW.isoformat()}
            (self.directory / "records" / "legacy.json").write_text(json.dumps(legacy))
            self.assertEqual(counts()["remembered"], original["remembered"] + 1)
            scan.assert_called_once_with(home)
