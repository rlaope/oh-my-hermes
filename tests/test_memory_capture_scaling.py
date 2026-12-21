"""A warmed capture may skip unrelated payloads, never revalidation of a match."""
from __future__ import annotations

from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _platform_support import requires_secure_dir_io

load_local_package()
from omh.plugin_bundle.omh import _memory_capture_scan as scan, memory_admission, memory_sqlite_index, memory_store_io
from omh.plugin_bundle.omh.tools import memory_tool
from omh.workflows.memory_multisession_bench import _bench_record, _seed_store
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

    def cold_store(self) -> None:
        _seed_store(self.store, [
            _bench_record(
                f"record_{i:06d}", f"The warehouse {i} stores crates at aisle {i}.",
                approved_at="2031-06-09T09:00:00Z", scope_kind="user-global", scope_ref="default",
            )
            for i in range(32)
        ])
        for memo in (scan._records, scan._reviews):
            self.enterContext(patch.object(memo, "entries", {}))

    @requires_secure_dir_io
    def test_first_save_reuses_only_unrelated_owner_reads(self) -> None:
        self.cold_store()
        # Account for uncacheable coarse clocks on real filesystems.
        eligible = {}
        for kind in ("records", "reviews"):
            directory = self.memory / kind
            eligible[kind] = {
                p.name for p in directory.iterdir() if scan._pack_stamp(p.stat(), hash(directory.absolute()))
            }
        provider(self.root)
        for kind, memo in (("records", scan._records), ("reviews", scan._reviews)):
            self.assertEqual(len(memo.entries), len(eligible[kind]))
            self.assertNotIn("warehouse", repr(memo.entries))
        with patch.object(memory_store_io, "_read_object_at", wraps=memory_store_io._read_object_at) as read:
            saved = self.save("The crew meets every Tuesday at noon.", scope="user")
        self.assertEqual(saved["receipt_state"], "replay_ready")
        opened = {call.args[1] for call in read.call_args_list}
        self.assertFalse(opened & (eligible["records"] | eligible["reviews"]))
        # A possible duplicate and its review must still be read from disk.
        with patch.object(memory_store_io, "_read_object_at", wraps=memory_store_io._read_object_at) as read:
            duplicate = self.save("The warehouse 9 stores crates at aisle 9.", scope="user")
        self.assertEqual(duplicate["status"], "already_remembered")
        self.assertEqual(duplicate["record_id"], "record_000009")
        self.assertIn("record_000009.json", {call.args[1] for call in read.call_args_list})

    @requires_secure_dir_io
    def test_first_save_checks_late_replacements_and_misnamed_reviews(self) -> None:
        self.cold_store()
        provider(self.root)
        record = json.loads((self.memory / "records" / "record_000009.json").read_text())
        reviews = self.memory / "reviews"
        review = json.loads((reviews / (record["admission"]["review_id"] + ".json")).read_text())
        memory_store_io.atomic_write_json(reviews / "zzz.json", {**review, "payload_digest": "0" * 64})
        retried = self.save(record["summary"], scope="user")
        self.assertEqual(retried["status"], "remembered")
        self.assertNotEqual(retried["record_id"], record["record_id"])

    @requires_secure_dir_io
    def test_cache_hits_cannot_seed_a_negative_capture_decision(self) -> None:
        self.cold_store()
        directory = self.memory / "records"
        memory_sqlite_index.load_cached_json_dir(self.memory, "records", directory)
        with patch.object(scan, "_record_keys", wraps=scan._record_keys) as project:
            memory_sqlite_index.load_cached_json_dir(self.memory, "records", directory, compact=True)
        project.assert_not_called()
        self.assertEqual(scan._records.entries, {})

    @requires_secure_dir_io
    def test_disappearing_section_cannot_escape_or_retry_by_path(self) -> None:
        self.cold_store()
        directory = self.memory / "records"
        errors = []
        with (
            patch.object(memory_store_io, "_open_flat_section", side_effect=FileNotFoundError),
            patch.object(memory_sqlite_index, "_read_json_file", side_effect=AssertionError("path retry")),
        ):
            rows = memory_sqlite_index.load_cached_json_dir(
                self.memory, "records", directory, compact=True, unreadable=errors,
            )
        self.assertEqual(rows, [])
        self.assertEqual(errors, sorted(path.name for path in directory.iterdir()))
        self.assertEqual(scan._records.entries, {})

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

    def test_warm_negative_keys_reach_the_old_tail_without_reusing_a_match(self) -> None:
        # Exercise a complete metadata pass with deterministic fine-grained
        # timestamps. Some real filesystems align every stamp to a microsecond.
        count = 16_401
        last = str(count - 1)
        opened = []
        data = {"summary": "different"}
        wanted = {"summary": "wanted"}
        memo = scan._Memo()
        info = SimpleNamespace(st_mode=0o100600, st_dev=3, st_ino=1, st_size=42, st_mtime_ns=7, st_ctime_ns=9)

        def metadata(name, **kwargs):
            info.st_ino = int(name) + 1
            return info

        def read(fd, name, **kwargs):
            opened.append(name)
            if "opened" in kwargs:
                kwargs["opened"].append(metadata(name))
            return wanted if name == last else data

        def files(home, directory, *, read_at):
            for index in range(count):
                name = str(index)
                yield read_at(3, name), name

        def matches():
            return list(scan._matching_files(self.store, "records", memo, lambda row: hash(row["summary"]),
                                             lambda key: key == hash("wanted")))

        with (
            patch.object(memory_store_io, "_CAN_SCAN_AT", True),
            patch.object(memory_store_io, "_iter_memory_json_files", files),
            patch.object(memory_store_io, "_read_object_at", read),
            patch.object(scan, "os", SimpleNamespace(stat=metadata)),
        ):
            self.assertEqual(matches(), [(wanted, last)])
            self.assertEqual(len(opened), count)
            opened.clear()
            self.assertEqual(matches(), [(wanted, last)])
            self.assertEqual(opened, [last])
            self.assertEqual(len(memo.entries), count)
            self.assertTrue(all(isinstance(stamp, bytes) and len(stamp) == 48 for stamp in memo.entries))

    @requires_secure_dir_io
    def test_cold_and_oversize_scans_check_only_the_admitted_prefix_after_open(self) -> None:
        folder = self.memory / "candidates"
        folder.mkdir(parents=True, exist_ok=True)
        for i in range(8):
            (folder / f"{i}.json").write_text(json.dumps({"summary": "last" if i == 7 else "other"}))
        stat_calls = []
        original = os.stat

        def observe(path, *args, **kwargs):
            if kwargs.get("dir_fd") is not None:
                stat_calls.append(path)
            return original(path, *args, **kwargs)

        with (
            patch.object(scan, "_MAX_FILES", 2),
            patch.object(scan, "_candidates", scan._Memo()),
            patch.object(scan.os, "stat", observe),
        ):
            self.assertEqual(list(scan.matching_candidates(self.store, "last")), [{"summary": "last"}])
            self.assertLessEqual(len(stat_calls), 2)
            self.assertLessEqual(len(scan._candidates.entries), 2)

    def test_file_stamps_never_truncate_wide_fields_or_trust_a_coarse_clock(self) -> None:
        info = SimpleNamespace(st_mode=0o100600, st_dev=1, st_ino=2**63 + 2,
                               st_size=4096, st_mtime_ns=-21, st_ctime_ns=123_456_001)
        first = scan._pack_stamp(info, -1)
        self.assertIsNotNone(first)
        info.st_ino = 2
        self.assertNotEqual(scan._pack_stamp(info, -1), first)
        info.st_ino = 2**64 + 2
        self.assertIsNone(scan._pack_stamp(info, -1))
        info.st_ino = 2
        info.st_ctime_ns = 123_456_000
        self.assertIsNone(scan._pack_stamp(info, -1))

    @requires_secure_dir_io
    def test_short_reads_and_large_objects_still_parse_one_complete_utf8_object(self) -> None:
        directory = self.memory / "records"
        directory.mkdir(parents=True, exist_ok=True)
        row = {"summary": "한글 text"}
        large = {"summary": "large" * 18_000}
        (directory / "a.json").write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")
        (directory / "b.json").write_text(json.dumps(large), encoding="utf-8")
        (directory / "c.json").write_bytes(b'{"summary":"\xff"}')
        (directory / "d.json").write_bytes(b'{"summary":"ok"} trailing')
        original = os.read
        requests = []

        def short(fd, size):
            requests.append(size)
            return original(fd, min(size, 14))

        with patch.object(memory_store_io.os, "read", short):
            rows = {name: obj for obj, name in memory_store_io.read_memory_record_files(self.store, directory)}
        self.assertTrue(requests)
        self.assertLess(max(requests), 70_000)
        self.assertEqual(rows, {"a.json": row, "b.json": large, "c.json": None, "d.json": None})
