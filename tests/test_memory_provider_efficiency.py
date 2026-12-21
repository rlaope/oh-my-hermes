"""Attended maintenance may reuse decoded inputs, never a prior approval."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()
from memory_recall_fixture import GLOBAL, reviewed  # noqa: E402
from omh.plugin_bundle.omh import hermes_memory, memory_provider, memory_records  # noqa: E402
from test_memory_prefetch_canonical import provider  # noqa: E402
from test_memory_render_cost import _write  # noqa: E402


class AttendedMaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        # Keep project discovery inside the fixture even for an in-repo TMPDIR.
        (self.root / ".git").mkdir()
        self.home = self.root / ".omh"
        self.store = self.home / "memory"
        self.now = datetime.now(timezone.utc)
        approved = (self.now - timedelta(days=45)).isoformat()
        self.record, self.review = reviewed(
            "mem-blue", scope=GLOBAL, approved_at=approved,
            retention={"class": "standard", "admitted_at": approved,
                       "expires_at": (self.now + timedelta(days=2)).isoformat()},
        )
        _write(self.root, self.record, self.review)
        self.path = self.store / "records" / "mem-blue.json"
        self.review_path = self.store / "reviews" / "review-mem-blue.json"
        self.supported = all(
            memory_records.directory_fingerprint(path.parent) is not None for path in (self.path, self.review_path)
        )

    def counts(self, live):
        return live._evaluation_inputs("manual", now=self.now)[2]

    def candidates(self, live):
        return [row["record_id"] for row in live._recall_candidates((), now=self.now)]

    def test_due_brief_reads_live_pins_and_avoids_a_second_full_snapshot(self):
        live = provider(self.root)
        with (
            patch.object(memory_provider, "read_record_store_snapshot", wraps=memory_records.read_record_store_snapshot) as snapshot,
            patch.object(hermes_memory, "_json_candidates", wraps=hermes_memory._json_candidates) as listing,
        ):
            self.assertEqual(self.counts(live), {"expired": 0, "expiring_soon": 1})
            self.assertEqual(self.candidates(live), ["mem-blue"])
            (self.store / "pins.json").write_text(json.dumps({
                "schema_version": memory_records.MEMORY_PINS_SCHEMA_VERSION, "record_ids": ["mem-blue"],
            }), encoding="utf-8")
            self.assertEqual(self.candidates(live), [])
            snapshot.assert_not_called()
            if self.supported:
                listing.assert_not_called()

    def test_same_length_edits_missing_reviews_and_repairs_change_the_live_verdict(self):
        live = provider(self.root)
        for path, old, new in (
            (self.path, "Release", "Another"),
            (self.review_path, "mem-blue", "mem-lime"),
        ):
            with self.subTest(directory=path.parent.name):
                original = path.read_bytes()
                edited = original.replace(old.encode(), new.encode())
                self.assertNotEqual(original, edited)
                self.assertEqual(len(original), len(edited))
                stat = path.stat()
                path.write_bytes(edited)
                os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
                self.assertEqual(self.counts(live)["expiring_soon"], 0)
                self.assertEqual(self.candidates(live), [])
                path.write_bytes(b"{")
                self.assertEqual(self.counts(live)["expiring_soon"], 0)
                self.assertEqual(self.candidates(live), [])
                path.unlink()
                self.assertEqual(self.counts(live)["expiring_soon"], 0)
                self.assertEqual(self.candidates(live), [])
                path.write_bytes(original)
                self.assertEqual(self.counts(live)["expiring_soon"], 1)
                self.assertEqual(self.candidates(live), ["mem-blue"])

    def test_legacy_and_unreviewed_deadlines_are_not_lost_from_a_partial_projection(self):
        self.review_path.unlink()
        legacy = self.path.with_name("legacy.json")
        legacy.write_text(json.dumps({
            "schema_version": "project_memory_record/v1", "review_status": "approved",
            "ttl": {"expires_at": (self.now - timedelta(days=1)).isoformat()},
        }), encoding="utf-8")
        self.path.with_name("unknown.json").write_text("[]", encoding="utf-8")
        live = provider(self.root)
        self.assertEqual(self.counts(live), {"expired": 1, "expiring_soon": 0})
        self.review_path.write_text(json.dumps(self.review), encoding="utf-8")
        self.assertEqual(self.counts(live), {"expired": 1, "expiring_soon": 1})
        self.assertEqual(self.candidates(live), ["mem-blue"])

    def test_colliding_ids_use_the_first_approved_record_with_its_own_review(self):
        project = self.root / "repo"
        (project / ".git").mkdir(parents=True)
        _write(project, *reviewed("mem-blue", scope=GLOBAL, approved_at=self.now.isoformat()))
        live = provider(self.root, cwd=project)
        self.assertEqual(self.candidates(live), [], "The newer project record wins.")
        (project / ".omh/memory/reviews/review-mem-blue.json").unlink()
        self.assertEqual(self.candidates(live), ["mem-blue"], "Only the user record still has its own review.")

    def test_a_change_while_counting_discards_decoded_rows_and_retries_once(self):
        live = provider(self.root)
        window = live._expiry_window
        fingerprint = window.fingerprint
        scans = []

        def edit_between_scans(directory):
            scans.append(directory)
            if len(scans) == 2:
                self.path.unlink()
            return fingerprint(directory)

        if self.supported:
            with patch.object(window, "fingerprint", side_effect=edit_between_scans):
                self.assertEqual(self.counts(live)["expiring_soon"], 0)
            self.assertEqual(len(scans), 2)
        else:
            self.path.unlink()
        self.assertEqual(self.counts(live)["expiring_soon"], 0)
        self.assertEqual(self.candidates(live), [])

    def test_uncertain_stamps_recheck_both_inputs(self):
        live = provider(self.root)
        with (
            patch.object(memory_records, "directory_fingerprint", return_value=None),
            patch.object(live._expiry_window, "fingerprint", return_value=None),
            patch.object(hermes_memory, "_json_candidates", wraps=hermes_memory._json_candidates) as listing,
        ):
            self.assertEqual(self.counts(live)["expiring_soon"], 1)
            self.assertEqual(self.candidates(live), ["mem-blue"])
            self.assertCountEqual([call.args[0].name for call in listing.call_args_list], ["records", "reviews"] * 2)
