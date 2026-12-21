"""Scaling invariants for approved memory, including sensitive edits and cache pressure."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()
from memory_recall_fixture import GLOBAL, reviewed  # noqa: E402
from omh.plugin_bundle.omh import hermes_memory
from omh.plugin_bundle.omh import _governance_safety as safety  # noqa: E402
from omh.plugin_bundle.omh import memory_recall_selector as selector, memory_records  # noqa: E402
from omh.plugin_bundle.omh import memory_recall_support as support  # noqa: E402
from test_memory_prefetch_canonical import NOW, provider, rendered_ids, serve  # noqa: E402
from test_memory_render_cost import _write  # noqa: E402


class StoreSafetyCostTests(unittest.TestCase):
    def test_second_pass_over_ten_thousand_clean_rows_avoids_rescanning(self):
        with patch.dict(safety._renderable_verdicts, clear=True):
            for i in range(10_000):
                self.assertEqual(safety.evaluate_renderable_strings({"revision": i})["status"], "safe")
            with patch.object(safety, "_renderable_verdict", wraps=safety._renderable_verdict) as check:
                for i in range(10_000):
                    safety.evaluate_renderable_strings({"revision": i})
                self.assertEqual(check.call_count, 0)
                edited = {"revision": 9284, "summary": "password=hunter2hunter2"}
                self.assertEqual(safety.evaluate_renderable_strings(edited)["status"], "blocked")
                self.assertEqual(check.call_count, 1)

    def test_shared_metadata_is_classified_once_but_new_field_still_blocks(self):
        text = "Plan reference for deployment window alpha test 940."
        with patch.dict(safety._renderable_verdicts, clear=True), patch.object(
            safety, "classify_memory_admission", wraps=safety.classify_memory_admission,
        ) as classify:
            for i in range(32):
                safety.evaluate_renderable_strings({"revision": i, "detail": {"source": text}})
            calls = [call for call in classify.call_args_list if call.args[0] == text]
            self.assertLessEqual(len(calls), 1)
            changed = {"revision": 31, "detail": {"source": text + " password=hunter2hunter2"}}
            self.assertEqual(safety.evaluate_renderable_strings(changed)["status"], "blocked")


class LiveExclusionTests(unittest.TestCase):
    def test_live_miss_preserves_receipt_without_audit_objects_per_discard(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in range(32):
                _write(root, *reviewed(f"mem-{i}", scope=GLOBAL, summary=f"The eucalyptus grove is at parcel {i}."))
            live = provider(root)
            with patch.object(selector, "_recall_exclusion", wraps=selector._recall_exclusion) as audit:
                serve(live, "zirconium", now=NOW)
            receipt = live.latest_prefetch_receipt()["selection"]
            self.assertGreater(receipt["exclusion_reason_counts"]["over_budget"], 0)
            self.assertEqual(audit.call_count, 0)
            snapshot = memory_records.read_record_store_snapshot([root / ".omh"])
            full = memory_records.select_prefetch_records(
                snapshot, "zirconium", allowed_scopes=[GLOBAL], required_scope_kinds=(), now=NOW,
            )
            self.assertEqual(full.exclusion_reason_counts, receipt["exclusion_reason_counts"])
            self.assertEqual(receipt["selected_record_ids"], [r["record_id"] for r in full.pack["included_records"]])
            self.assertTrue(all("replay_evaluation" in item for item in full.pack["excluded_records"]))


class StoreReuseTests(unittest.TestCase):
    def test_owner_rechecks_both_directories_and_never_reuses_a_missing_review(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            record, review = reviewed("mem-scale", scope=GLOBAL, summary="The amberquartz service ships on Mondays.")
            _write(root, record, review)
            live = provider(root)
            live._read_window.clear()
            supported = memory_records.directory_fingerprint(root / ".omh/memory/reviews") is not None
            with patch.object(memory_records, "_read_reviews", wraps=memory_records._read_reviews) as read:
                self.assertEqual(rendered_ids(serve(live, "amberquartz")), ["mem-scale"])
                serve(live, "orchard")
                self.assertEqual(read.call_count, 1 if supported else 2)
                (root / ".omh/memory/reviews" / (review["review_id"] + ".json")).unlink()
                self.assertNotIn("amberquartz", serve(live, "amberquartz"))
                self.assertEqual(read.call_count, 2 if supported else 3)
                self.assertNotIn("mem-scale", str(live.latest_prefetch_receipt()["selection"]["selected_record_ids"]))

    def test_unchanged_approval_is_reused_but_crossing_deadline_still_expires(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            deadline = NOW + timedelta(hours=2)
            _write(root, *reviewed("mem-evergreen", scope=GLOBAL, summary="Glacier stores cold reports.", revalidation={}))
            _write(root, *reviewed("mem-soon", scope=GLOBAL, summary="Glacier also stores warm reports.",
                                  revalidation={"deadline": deadline.isoformat()}))
            live = provider(root)
            live.queue_prefetch("Glacier", now=NOW)
            with patch.object(selector, "_evaluate_memory_artifact", wraps=selector._evaluate_memory_artifact) as checks:
                self.assertEqual(rendered_ids(live.render_pack(now=deadline)), ["mem-evergreen"])
                if memory_records.directory_fingerprint(root / ".omh/memory/reviews") is not None:
                    self.assertNotIn("mem-evergreen", [call.args[0]["record_id"] for call in checks.call_args_list])
            live.shutdown()
            self.assertFalse(live._read_window._homes)

    def test_unavailable_fingerprints_revalidate_each_time(self):
        with TemporaryDirectory() as tmp, patch.object(memory_records, "directory_fingerprint", return_value=None):
            root = Path(tmp)
            _write(root, *reviewed("mem-01", scope=GLOBAL, summary="Glacier compliance rules."))
            live = provider(root)
            with patch.object(memory_records, "_read_reviews", wraps=memory_records._read_reviews) as read:
                live.queue_prefetch("Glacier")
                self.assertEqual(rendered_ids(live.render_pack()), ["mem-01"])
                self.assertEqual(read.call_count, 2)
            self.assertFalse(live._read_window._homes)

    def test_unrelated_queries_do_not_retokenize_unchanged_eligible_summaries(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            summary = "The RFC/ADR reference is filed under sundial."
            _write(root, *reviewed("reference", scope=GLOBAL, summary=summary))
            live = provider(root)
            serve(live, "nothing")
            with patch.object(support, "_memory_token_list", wraps=support._memory_token_list) as tokenize:
                self.assertIn("reference", rendered_ids(serve(live, "sundial")))
            if memory_records.directory_fingerprint(root / ".omh/memory/records") is not None:
                self.assertNotIn(summary, [call.args[0] for call in tokenize.call_args_list])
            _write(root, *reviewed("reference", scope=GLOBAL, summary="The backup keyword is rhodolite."))
            self.assertIn("reference", rendered_ids(serve(live, "rhodolite")))

    def test_overflow_and_shutdown_release_both_rows_and_derived_terms(self):
        for name, small in (("_MAX_WINDOW_ROWS", 1), ("_MAX_WINDOW_BYTES", 12)):
            with self.subTest(limit=name), TemporaryDirectory() as tmp:
                root = Path(tmp)
                _write(root, *reviewed("first", scope=GLOBAL, summary="Sundial beta rules.", revalidation={}))
                live = provider(root)
                self.assertIn("first", rendered_ids(serve(live, "Sundial")))
                _write(root, *reviewed("second", scope=GLOBAL, summary="Sundial alpha rules."))
                with patch.object(memory_records, name, small):
                    self.assertIn("second", rendered_ids(serve(live, "Sundial")))
                self.assertFalse(live._read_window._homes)
                self.assertFalse(live._read_window.memo.entries)
                self.assertFalse(live._read_window.memo.terms._rows)
                live.render_pack()
                live.shutdown()
                self.assertFalse(live._read_window._homes)
                self.assertFalse(live._read_window.memo.entries)
                self.assertFalse(live._read_window.memo.terms._rows)

    def test_source_dependent_record_is_never_cached_as_timeless(self):
        import hashlib

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "decision.md"
            source.write_text("blue", encoding="utf-8")
            _write(root, *reviewed(
                "with-source", scope=GLOBAL, summary="Sundial uses blue.", revalidation={},
                source_evidence={"path": str(source), "sha256": hashlib.sha256(b"blue").hexdigest()},
            ))
            live = provider(root)
            live.queue_prefetch("Sundial", now=NOW)
            self.assertIn("with-source", rendered_ids(live.render_pack(now=NOW)))
            source.write_text("green", encoding="utf-8")
            self.assertNotIn("with-source", rendered_ids(live.render_pack(now=NOW)))
            self.assertFalse(live._read_window.memo.entries)


class ExpiryReadTests(unittest.TestCase):
    def test_attended_turn_skips_body_reads_only_while_no_deadline_can_fire(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, *reviewed("stable", scope=GLOBAL, summary="Stable quartzservice routing."))
            live = provider(root)
            directory = root / ".omh/memory/records"
            supported = memory_records.directory_fingerprint(directory) is not None
            with patch.object(hermes_memory, "_json_candidates", wraps=hermes_memory._json_candidates) as listing:
                live.on_turn_start(1, "quartzservice")
                self.assertIn("stable", rendered_ids(live.prefetch("quartzservice")))
                if supported:
                    self.assertNotIn("records", [call.args[0].name for call in listing.call_args_list])
            now = datetime(2027, 1, 1, tzinfo=timezone.utc)
            legacy = directory / "legacy.json"
            record = {"schema_version": "project_memory_record/v1", "review_status": "approved",
                      "retention": {"expires_at": "2027-01-09T09:00:00+09:00"}}
            legacy.write_text(json.dumps(record), encoding="utf-8")
            def totals(day):
                return live._evaluation_inputs("manual", now=now + timedelta(days=day))[2]
            empty = {"expired": 0, "expiring_soon": 0}
            self.assertEqual(totals(0), empty)
            self.assertEqual(totals(1), {"expired": 0, "expiring_soon": 1})
            self.assertEqual(totals(8), {"expired": 1, "expiring_soon": 0})
            record["ttl"] = {"expires_at": ""}
            legacy.write_text(json.dumps(record), encoding="utf-8")
            self.assertEqual(totals(8), empty)
            legacy.unlink()
            self.assertEqual(totals(8), empty)
            live.shutdown()

    def test_impossible_utc_deadline_cannot_abort_the_other_reminders(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = root / "memory/records"
            directory.mkdir(parents=True)
            for key, expiry in (("over", "0001-01-01T00:00:00+09:00"), ("due", "2026-01-01T00:00:00Z")):
                (directory / f"{key}.json").write_text(json.dumps({
                    "schema_version": "project_memory_record/v1", "review_status": "approved",
                    "ttl": {"expires_at": expiry},
                }), encoding="utf-8")
            self.assertEqual(hermes_memory.count_record_expiry(root, now=NOW), {"expired": 1, "expiring_soon": 0})

    def test_due_or_repaired_records_recheck_approval_and_live_deadlines(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = datetime.now(timezone.utc)
            record, review = reviewed(
                "due", scope=GLOBAL, summary="Pending renewal for quartzservice.",
                retention={"class": "standard", "admitted_at": now.isoformat(),
                           "expires_at": (now + timedelta(days=2)).isoformat()},
                revalidation={"deadline": "2099-01-01T00:00:00Z"},
            )
            _write(root, record, review)
            live = provider(root)
            def soon():
                return live._evaluation_inputs("manual", now=now)[2]["expiring_soon"]
            self.assertEqual(soon(), 1)
            review_path = next((root / ".omh/memory/reviews").glob("*.json"))
            review_path.unlink()
            self.assertEqual(soon(), 0)
            _write(root, record, review)
            self.assertEqual(soon(), 1)
            path = next((root / ".omh/memory/records").glob("*.json"))
            path.write_text("{", encoding="utf-8")
            self.assertEqual(soon(), 0)
            _write(root, record, review)
            self.assertEqual(soon(), 1)
            live.shutdown()
