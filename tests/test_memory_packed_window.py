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

    def test_byte_overflow_below_the_row_limit_retains_a_complete_packed_snapshot(self):
        window = self.live._read_window
        original = window.read(self.directory, [])
        limit = window._homes[self.directory].size
        window.clear()
        with patch.object(records, "_DECODED_WINDOW_ROWS", 100), patch.object(records, "_MAX_WINDOW_BYTES", limit):
            with patch.object(records, "_read_reviews", wraps=records._read_reviews) as read:
                self.assertEqual(window.read(self.directory, []), original)
                self.assertIsInstance(window._homes[self.directory], records._PackedHome)
                self.assertEqual(window.read(self.directory, []), original)
                self.assertEqual(read.call_count, 1)
                (self.directory / "reviews" / (self.first[1]["review_id"] + ".json")).unlink()
                self.assertNotEqual(window.read(self.directory, []), original)
                self.assertEqual(read.call_count, 2)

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

    def test_warm_provider_uses_verified_page_positions_only_for_timeless_pairs(self):
        self.live.queue_prefetch("Quartz", now=NOW)
        window = self.live._read_window
        home = self.live._omh_home
        page = window._homes[home / "memory"]
        self.assertEqual(len(page.pair_keys), 2)
        self.assertIsNone(page.pair_keys[1])
        self.assertIn(page.pair_keys[0], window.memo.packed_entries)
        with patch.object(selector.LiveReplayMemo, "_pair_key", wraps=window.memo._pair_key) as digest:
            self.assertIn("mem-a", rendered_ids(self.live.render_pack(now=NOW)))
            digest.assert_not_called()
        # A caller may edit a restored row before selection. Public snapshots
        # must keep comparing the pair even when backed by these same pages.
        snapshot = records.read_record_store_snapshot([home], _window=window)
        self.assertIsNone(snapshot._packed_pair_keys)
        snapshot.records[0]["summary"] = "Tampered Quartz delivery."
        selected = records.select_prefetch_records(
            snapshot, "Quartz", allowed_scopes=[GLOBAL], required_scope_kinds=(), now=NOW, _live_receipt=True,
        )
        self.assertNotIn("mem-a", [row["record_id"] for row in selected.pack["included_records"]])
        self.assertIn("mem-a", rendered_ids(self.live.render_pack(now=NOW)))

    def test_narrowing_scope_does_not_move_a_later_deadline_into_a_cached_slot(self):
        thread = {"kind": "thread", "ref": "s1"}
        _write(self.root, *reviewed("mem-a", scope=thread, summary="Quartz delivery.", revalidation={}))
        with patch.object(self.live, "_prefetch_scopes", return_value=[thread, GLOBAL]):
            self.live.queue_prefetch("Quartz", now=NOW)
            self.assertIn("mem-a", rendered_ids(self.live.render_pack(now=NOW)))
        with patch.object(self.live, "_prefetch_scopes", return_value=[GLOBAL]):
            self.live.queue_prefetch("Jade", now=NOW)
            self.assertIn("mem-b", rendered_ids(self.live.render_pack(now=NOW)))
            self.assertFalse(rendered_ids(self.live.render_pack(now=NOW + timedelta(hours=2))))

    def test_other_home_can_supply_a_different_review_at_same_record_position(self):
        self.live.queue_prefetch("Quartz", now=NOW)
        self.assertIn("mem-a", rendered_ids(self.live.render_pack(now=NOW)))
        other = self.root / "project"
        review = self.first[1]
        path = other / "memory" / "reviews" / (review["review_id"] + ".json")
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(dict(review, payload_digest="0" * 64)))
        with patch.object(self.live, "_record_homes", return_value=(other, self.live._omh_home)):
            self.assertNotIn("mem-a", rendered_ids(self.live.render_pack(now=NOW)))
        self.assertIn("mem-a", rendered_ids(self.live.render_pack(now=NOW)))

    def test_replayed_label_uses_the_masked_value_only_for_the_same_pair(self):
        memo = selector.LiveReplayMemo(packed=True)
        record, review = self.first
        with patch.object(selector, "_redacted_metadata_label", return_value="redacted"):
            memo.remember(record, review, {"eligible": True}, {"state": "fresh"})
        cached, _ = memo.lookup(record, review)
        self.assertEqual(selector._rank_label(record, cached), "redacted")
        self.assertIsNone(memo.lookup(dict(record, record_id="different"), review))
        self.assertEqual(selector._rank_label(record, {}), "mem-a")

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


class DecodedOwnerWindowTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / ".omh"
        self.directory = self.home / "memory"
        self.window = records.RecordReadWindow()
        self.first = reviewed("mem-a", scope=GLOBAL, summary="Quartz delivery.", revalidation={})
        self.second = reviewed("mem-b", scope=GLOBAL, summary="Jade delivery.", revalidation={})
        for pair in (self.first, self.second):
            _write(self.root, *pair)
        # The directory tests cover platform-specific stamp generation.
        # Exercise the same decoded logic on hosts lacking descriptor scans.
        def stamp(directory, *, file_count=None):
            if file_count is not None:
                file_count.append(len(list((directory / "records").glob("*.json"))))
            return b"records", b"reviews"
        stamps = patch.object(records, "_home_stamp", side_effect=stamp)
        stamps.start()
        self.addCleanup(stamps.stop)

    def snapshot(self, private=True):
        return records.read_record_store_snapshot([self.home], _window=self.window, _provider_render=private)

    def select(self, snapshot, *, scopes=(GLOBAL,), now=NOW):
        return records.select_prefetch_records(
            snapshot, "delivery", allowed_scopes=scopes, required_scope_kinds=(), now=now, _live_receipt=True,
        )

    def test_only_private_complete_windows_build_indexes_with_room_for_the_references(self):
        with patch.object(records._DecodedOwnerRows, "build", wraps=records._DecodedOwnerRows.build) as build:
            initial = self.snapshot(private=False)
            self.assertIsNone(initial._owner_rows)
            build.assert_not_called()
            base = self.window._homes[self.directory].size
            with patch.object(records, "_MAX_WINDOW_BYTES", base):
                self.assertIsNone(self.snapshot()._owner_rows)
                self.assertEqual(self.window._homes[self.directory].size, base)
            self.window.clear()
            indexed = self.snapshot()
            self.assertIsNotNone(indexed._owner_rows)
            self.assertEqual(self.window._homes[self.directory].size, base + indexed._owner_rows.size())
            self.assertIs(self.snapshot()._owner_rows, indexed._owner_rows)
            self.assertEqual(build.call_count, 2)
            self.window.clear()
            (self.directory / "records" / "unknown.json").write_text("{}")
            self.assertIsNone(self.snapshot()._owner_rows)
            self.assertEqual(build.call_count, 2)

    def test_replay_rechecks_principal_and_scope_and_refuses_a_replaced_review(self):
        snapshot = self.snapshot()
        original = self.select(snapshot)
        self.assertEqual(original.pack["record_count"], 2)
        check = selector.principal_recall_decision

        def deny_second(record, *args, **kwargs):
            if record["record_id"] == "mem-b":
                return {"allowed": False, "reason_code": "principal_mismatch"}
            return check(record, *args, **kwargs)

        with patch.object(selector, "principal_recall_decision", side_effect=deny_second):
            limited = self.select(self.snapshot())
            self.assertEqual([item["record_id"] for item in limited.pack["included_records"]], ["mem-a"])
            self.assertEqual(limited.principal_decision["denied_count"], 1)
        self.assertEqual(self.select(self.snapshot(), scopes=({"kind": "thread", "ref": "other"},)).pack["record_count"], 0)
        with patch.dict(snapshot.reviews, {self.second[1]["review_id"]: dict(self.second[1], payload_digest="0" * 64)}):
            self.assertEqual(self.select(snapshot).pack["record_count"], 1)
        self.assertEqual(self.select(self.snapshot()), original)

    def test_warm_selection_still_reads_usage_pins_and_current_time(self):
        original = self.snapshot()
        self.select(original)
        (self.directory / "pins.json").write_text(json.dumps({
            "schema_version": records.MEMORY_PINS_SCHEMA_VERSION, "record_ids": ["mem-b"],
        }))
        (self.directory / "usage.json").write_text(json.dumps({
            "schema_version": records.MEMORY_RECALL_USAGE_SCHEMA_VERSION, "records": {"mem-b": {"times_recalled": 8}},
        }))
        warm = self.snapshot()
        self.assertIs(warm._owner_rows, original._owner_rows)
        later = NOW + timedelta(hours=2)
        optimized = self.select(warm, now=later)
        reference = self.select(records.read_record_store_snapshot([self.home]), now=later)
        self.assertEqual(optimized, reference)
        ranking = optimized.pack["included_records"][0]["ranking"]
        self.assertTrue(ranking["pinned"])
        self.assertEqual(ranking["times_recalled"], 8)

    def test_nonuniform_inputs_and_duplicate_ids_use_the_normal_reader(self):
        a, review_a = self.first
        b, review_b = self.second
        reviews = {row["review_id"]: row for row in (review_a, review_b)}
        for changed in (
            dict(b, record_id=a["record_id"]), dict(b, admission=a["admission"]), dict(b, admission={}),
            dict(b, admission={"review_id": []}), dict(b, attention={"tier": "archive"}),
            dict(b, subject="topic"), dict(b, operation_id="pending"), dict(b, perspective={"observed": "codex"}),
            dict(b, identity={}), dict(b, schema_version="project_memory_record/v3"),
        ):
            with self.subTest(row=changed):
                self.assertIsNone(records._DecodedOwnerRows.build(self.directory, [a, changed], reviews))
        self.assertIsNone(records._DecodedOwnerRows.build(self.directory, [a, b], {review_a["review_id"]: review_a}))

    def test_caller_mutations_cannot_enter_a_private_render_in_either_order(self):
        for private_first in (False, True):
            with self.subTest(private_first=private_first):
                self.window.clear()
                if private_first:
                    self.assertEqual(self.select(self.snapshot()).pack["record_count"], 2)
                public = self.snapshot(private=False)
                self.assertIsNone(public._replay_memo)
                public.records[0]["summary"] = "Unreviewed delivery"
                public.records[0]["admission"]["review_id"] = "edited"
                public.reviews[self.second[1]["review_id"]]["decision"] = "denied"
                reviews, rows, _ = self.window.read(self.directory, [])
                rows[1]["attention"] = {"tier": "archive"}
                reviews[self.first[1]["review_id"]]["payload_digest"] = "0" * 64
                self.assertEqual(public.records[0]["summary"], "Unreviewed delivery")
                self.assertEqual(rows[1]["attention"]["tier"], "archive")
                # The caller's in-place edits must affect neither the next
                # private snapshot nor its already memoized approval.
                private = self.snapshot()
                self.assertEqual(private.records[0]["summary"], "Quartz delivery.")
                self.assertNotIn("attention", private.records[1])
                self.assertEqual(private.reviews[self.second[1]["review_id"]], self.second[1])
                self.assertEqual(self.select(private).pack["record_count"], 2)
                with patch.object(selector, "_evaluate_memory_artifact", wraps=selector._evaluate_memory_artifact) as evaluate:
                    self.assertEqual(self.select(self.snapshot()).pack["record_count"], 2)
                    evaluate.assert_not_called()

    def test_maintenance_readers_do_not_expose_private_nested_values(self):
        initial = self.snapshot()
        review_id = self.first[1]["review_id"]
        rows, reviews = self.window.reviewed_rows(self.directory)
        rows[0]["scope"]["ref"] = "changed"
        reviews[review_id]["payload_digest"] = "changed"
        self.window.complete_records(self.directory, b"records")[0]["summary"] = "Unreviewed delivery"
        with patch.object(records, "directory_fingerprint", return_value=b"reviews"):
            self.window.current_reviews(self.directory)[review_id]["review_id"] = "changed"
        self.assertEqual(initial.records[0], self.first[0])
        self.assertEqual(initial.reviews[review_id], self.first[1])
