"""Tests for the incremental SQLite sidecar index (FTS5 + optional vector RRF)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _cli_harness import run_cli
from _local_package import load_local_package
from _platform_support import requires_posix_permissions, requires_secure_dir_io, requires_symlinks

load_local_package()
from memory_recall_fixture import GLOBAL, PROJECT, reviewed  # noqa: E402
from omh.plugin_bundle.omh import hermes_memory, memory_records, memory_sqlite_index  # noqa: E402
from omh.plugin_bundle.omh.memory_recall_selector import select_memory_recall  # noqa: E402
from omh.plugin_bundle.omh.memory_sqlite_index import (  # noqa: E402
    DEFAULT_SEMANTIC_THRESHOLD,
    compute_semantic_scores,
    cosine_similarity,
    ensure_record_embeddings,
    fuse_rrf_scores,
    pack_vector,
    query_fts_scores,
    query_hybrid_scores,
    sqlite_index_path,
    sync_record_store_index,
    unpack_vector,
)

NOW = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)


def _write_pair(root: Path, record: dict, review: dict) -> tuple[Path, Path]:
    memory = root / ".omh" / "memory"
    rpath = memory / "records" / f"{record['record_id']}.json"
    vpath = memory / "reviews" / f"{review['review_id']}.json"
    rpath.parent.mkdir(parents=True, exist_ok=True)
    vpath.parent.mkdir(parents=True, exist_ok=True)
    rpath.write_text(json.dumps(record, sort_keys=True), encoding="utf-8", newline="\n")
    vpath.write_text(json.dumps(review, sort_keys=True), encoding="utf-8", newline="\n")
    return rpath, vpath


def _direct_snapshot(omh_home: Path) -> tuple[list[dict], dict[str, dict], list[str]]:
    unreadable: list[str] = []
    memory_dir = omh_home / "memory"
    reviews = hermes_memory._read_reviews(memory_dir / "reviews", unreadable=unreadable)
    records = hermes_memory._reviewed_records(memory_dir, reviews, unreadable=unreadable)
    return records, reviews, unreadable


class DirectoryFingerprintTests(unittest.TestCase):
    @requires_secure_dir_io
    def test_same_size_restored_mtime_replace_and_delete_invalidate(self) -> None:
        with TemporaryDirectory() as tmp:
            directory = Path(tmp).resolve() / "reviews"
            directory.mkdir()
            file = directory / "review.json"
            file.write_bytes(b'{"a":1}')
            stamp = file.stat()
            fingerprint = memory_sqlite_index.directory_fingerprint
            first = fingerprint(directory)
            self.assertIsNotNone(first)
            self.assertIsNone(fingerprint(directory, max_files=0))
            self.assertEqual(first, fingerprint(directory, max_files=1))
            self.assertEqual(first, fingerprint(directory))
            # Move past coarse filesystem clock ticks before restoring mtime.
            time.sleep(0.02)
            file.write_bytes(b'{"a":2}')
            os.utime(file, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            edited = fingerprint(directory)
            self.assertIsNotNone(edited)
            self.assertNotEqual(first, edited)
            replacement = directory / "other"
            replacement.write_bytes(b'{"a":3}')
            os.utime(replacement, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            os.replace(replacement, file)
            swapped = fingerprint(directory)
            self.assertIsNotNone(swapped)
            self.assertNotEqual(edited, swapped)
            file.unlink()
            self.assertNotEqual(swapped, fingerprint(directory))

    @requires_secure_dir_io
    def test_coarse_clock_rechecks_content_before_window_and_sqlite_reuse(self) -> None:
        with TemporaryDirectory() as tmp:
            memory = Path(tmp).resolve() / "memory"
            directory = memory / "reviews"
            directory.mkdir(parents=True)
            file = directory / "review.json"
            file.write_bytes(b'{"a":1}')
            stamp = file.stat()
            self.assertTrue(memory_sqlite_index._coarse_clock(1_700_000_000_000_000_000))
            self.assertFalse(memory_sqlite_index._coarse_clock(1_700_000_000_000_000_099))
            # Simulate a filesystem that reports the same coarse change
            # time on both reads. Even the cached index metadata agrees.
            with (
                patch.object(memory_sqlite_index, "_coarse_clock", return_value=True),
                patch.object(memory_sqlite_index, "_file_id", return_value=b"same-stamp"),
            ):
                before = memory_sqlite_index.directory_fingerprint(directory)
                self.assertIsNotNone(before)
                for writable in (True, False):
                    self.assertEqual(
                        memory_sqlite_index.load_cached_json_dir(memory, "reviews", directory, write_cache=writable),
                        [{"a": 1}],
                    )
                file.write_bytes(b'{"a":2}')
                os.utime(file, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                after = memory_sqlite_index.directory_fingerprint(directory)
                with self.subTest(layer="window"):
                    self.assertNotEqual(before, after)
                with sqlite3.connect(sqlite_index_path(memory)) as conn:
                    conn.execute("UPDATE indexed_files SET ctime_ns = ?", (file.stat().st_ctime_ns,))
                conn.close()
                for writable in (False, True):
                    with self.subTest(layer="sqlite", writable=writable):
                        self.assertEqual(
                            memory_sqlite_index.load_cached_json_dir(memory, "reviews", directory, write_cache=writable),
                            [{"a": 2}],
                        )

    @requires_secure_dir_io
    def test_coarse_clock_recovers_in_place_repair_of_unreadable_row(self) -> None:
        with TemporaryDirectory() as tmp:
            memory = Path(tmp).resolve() / "memory"
            directory = memory / "reviews"
            directory.mkdir(parents=True)
            file = directory / "review.json"
            file.write_bytes(b"{xxxxx}")
            stamp = file.stat()
            read = memory_sqlite_index.load_cached_json_dir
            with patch.object(memory_sqlite_index, "_coarse_clock", return_value=True):
                errors = []
                self.assertEqual(read(memory, "reviews", directory, unreadable=errors), [])
                self.assertEqual(errors, ["review.json"])
                file.write_bytes(b'{"a":1}')
                os.utime(file, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                with sqlite3.connect(sqlite_index_path(memory)) as conn:
                    conn.execute("UPDATE indexed_files SET ctime_ns = ?", (file.stat().st_ctime_ns,))
                conn.close()
                for writable in (False, True):
                    with self.subTest(writable=writable):
                        self.assertEqual(read(memory, "reviews", directory, write_cache=writable), [{"a": 1}])

    @requires_symlinks
    def test_links_and_missing_directories_cannot_validate_reuse(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            directory = root / "memory" / "records"
            fingerprint = memory_sqlite_index.directory_fingerprint
            self.assertIsNone(fingerprint(directory))
            directory.mkdir(parents=True)
            link = root / "link"
            link.symlink_to(directory, target_is_directory=True)
            self.assertIsNone(fingerprint(link))
            link.unlink()
            link.symlink_to(directory.parent, target_is_directory=True)
            self.assertIsNone(fingerprint(link / "records"))
            target = root / "outside.json"
            target.write_bytes(b"{}")
            (directory / "record.json").symlink_to(target)
            self.assertIsNone(fingerprint(directory))

    def test_unsupported_scan_or_unreadable_directory_means_no_reuse(self) -> None:
        with TemporaryDirectory() as tmp:
            directory = Path(tmp).resolve()
            with patch.object(os, "supports_fd", set()):
                self.assertIsNone(memory_sqlite_index.directory_fingerprint(directory))
            (directory / "nested.json").mkdir()
            self.assertIsNone(memory_sqlite_index.directory_fingerprint(directory))


class IncrementalSyncTests(unittest.TestCase):
    def test_add_edit_same_second_size_and_mtime_and_delete_match_direct_json(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            omh_home = root / ".omh"
            memory_dir = omh_home / "memory"

            r1, v1 = reviewed("mem-1", scope=PROJECT, summary="Deploy via OCI auto-deploy pipeline")
            r2, v2 = reviewed("mem-2", scope=PROJECT, summary="Run pytest before pushing commits")
            p1, _ = _write_pair(root, r1, v1)
            p2, _ = _write_pair(root, r2, v2)

            # Cold read populates index.sqlite and matches direct JSON scan byte-for-byte.
            snap1 = memory_records.read_record_store_snapshot((omh_home,))
            direct_records, direct_reviews, direct_unreadable = _direct_snapshot(omh_home)
            self.assertEqual(list(snap1.records), direct_records)
            self.assertEqual(snap1.reviews, direct_reviews)
            self.assertEqual(list(snap1.unreadable), direct_unreadable)
            db_path = sqlite_index_path(memory_dir)
            self.assertTrue(db_path.is_file())
            if sys.platform != "win32":
                self.assertEqual(stat.S_IMODE(os.stat(db_path).st_mode), 0o600)

            # Warm read must skip reading JSON files from disk and keep index.sqlite byte-identical.
            before_db_bytes = db_path.read_bytes()
            with patch.object(Path, "read_text", side_effect=AssertionError("warm turn must not read JSON from disk")):
                snap_warm = memory_records.read_record_store_snapshot((omh_home,))
            self.assertEqual(list(snap_warm.records), direct_records)
            self.assertEqual(db_path.read_bytes(), before_db_bytes)

            # Edit 1: same-second SIZE change (force identical mtime_ns!).
            orig_stat = p1.stat()
            r1_edited, v1_edited = reviewed(
                "mem-1", scope=PROJECT, summary="Deploy via OCI auto-deploy pipeline with canary gates"
            )
            p1.write_text(json.dumps(r1_edited, sort_keys=True), encoding="utf-8", newline="\n")
            os.utime(p1, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))
            (memory_dir / "reviews" / f"{v1_edited['review_id']}.json").write_text(
                json.dumps(v1_edited, sort_keys=True), encoding="utf-8", newline="\n"
            )
            snap2 = memory_records.read_record_store_snapshot((omh_home,))
            direct_records2, direct_reviews2, _ = _direct_snapshot(omh_home)
            self.assertEqual(list(snap2.records), direct_records2)
            self.assertEqual(snap2.reviews, direct_reviews2)
            self.assertIn("canary gates", next(r["summary"] for r in snap2.records if r["record_id"] == "mem-1"))

            # Edit 2: same SIZE, changed mtime_ns.
            orig_stat2 = p2.stat()
            r2_same_size, v2_same_size = reviewed("mem-2", scope=PROJECT, summary="Run pytest before tagging commits")
            self.assertEqual(len(r2_same_size["summary"]), len(r2["summary"]))
            p2.write_text(json.dumps(r2_same_size, sort_keys=True), encoding="utf-8", newline="\n")
            os.utime(p2, ns=(orig_stat2.st_atime_ns, orig_stat2.st_mtime_ns + 5_000_000))
            (memory_dir / "reviews" / f"{v2_same_size['review_id']}.json").write_text(
                json.dumps(v2_same_size, sort_keys=True), encoding="utf-8", newline="\n"
            )
            snap3 = memory_records.read_record_store_snapshot((omh_home,))
            direct_records3, _, _ = _direct_snapshot(omh_home)
            self.assertEqual(list(snap3.records), direct_records3)
            self.assertIn("tagging", next(r["summary"] for r in snap3.records if r["record_id"] == "mem-2"))

            # Add corrupt JSON file -> reported in unreadable on both cold and warm turns.
            corrupt = memory_dir / "records" / "broken.json"
            corrupt.write_text("{not valid json", encoding="utf-8")
            snap4 = memory_records.read_record_store_snapshot((omh_home,))
            self.assertEqual(snap4.unreadable, ("broken.json",))
            # Fine-grained change stamps let us cache even a read failure.
            # Coarse stamps need a retry (covered by DirectoryFingerprintTests).
            with (
                patch.object(memory_sqlite_index, "_coarse_clock", return_value=False),
                patch.object(Path, "read_text", side_effect=AssertionError("warm turn caches unreadable status")),
            ):
                snap4_warm = memory_records.read_record_store_snapshot((omh_home,))
            self.assertEqual(snap4_warm.unreadable, ("broken.json",))

            # Delete both mem-2 and broken.json -> removed from snapshot and SQLite FTS.
            p2.unlink()
            corrupt.unlink()
            snap5 = memory_records.read_record_store_snapshot((omh_home,))
            direct_records5, direct_reviews5, direct_unreadable5 = _direct_snapshot(omh_home)
            self.assertEqual(list(snap5.records), direct_records5)
            self.assertEqual(snap5.reviews, direct_reviews5)
            self.assertEqual(list(snap5.unreadable), direct_unreadable5)
            self.assertEqual([r["record_id"] for r in snap5.records], ["mem-1"])

            fts_scores, fts_used = query_fts_scores(memory_dir, "pytest tagging")
            self.assertTrue(fts_used)
            self.assertNotIn("mem-2", fts_scores)

    def test_sync_counts_objects_without_rebuilding_them_in_memory(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            memory = root / ".omh" / "memory"
            for i in range(6):
                _write_pair(root, *reviewed(f"row-{i}"))
            (memory / "records" / "array.json").write_text("[{}]", encoding="utf-8")
            (memory / "reviews" / "scalar.json").write_text("0", encoding="utf-8")
            (memory / "reviews" / "broken.json").write_text("{", encoding="utf-8")
            cold = sync_record_store_index(memory)
            self.assertEqual((cold.indexed_records, cold.indexed_reviews), (6, 6))
            self.assertEqual(cold.unreadable, ("broken.json",))
            with sqlite3.connect(sqlite_index_path(memory)) as conn:
                try:
                    conn.execute("SELECT json_type('{}'), json_valid('{}')")
                except sqlite3.OperationalError:
                    has_json = False
                else:
                    has_json = True
            conn.close()
            before = sqlite_index_path(memory).read_bytes()
            with (
                patch.object(memory_sqlite_index, "_coarse_clock", return_value=False),
                patch.object(json, "loads", wraps=json.loads) as decode,
            ):
                warm = sync_record_store_index(memory)
                self.assertEqual((warm.indexed_records, warm.indexed_reviews), (6, 6))
                self.assertEqual(warm.unreadable, cold.unreadable)
                self.assertEqual(sqlite_index_path(memory).read_bytes(), before)
                if has_json:
                    self.assertEqual(decode.call_count, 0)

    def test_compact_cold_warm_and_readonly_share_strings_within_one_scan_only(self) -> None:
        with TemporaryDirectory() as tmp:
            memory = Path(tmp).resolve() / "memory"
            directory = memory / "records"
            directory.mkdir(parents=True)
            records = [
                {"record_id": name, "data": {"label": "same repeated label", "tags": ["one"]}}
                for name in ("alpha", "bravo", "charlie")
            ]
            for record in reversed(records):
                (directory / (record["record_id"] + ".json")).write_text(json.dumps(record), encoding="utf-8")
            old_label = None
            for write_cache in (True, True, False):
                compact = memory_sqlite_index.load_cached_json_dir(
                    memory, "records", directory, compact=True, write_cache=write_cache,
                )
                self.assertEqual(compact, records)
                label = compact[0]["data"]["label"]
                self.assertIs(label, compact[1]["data"]["label"])
                self.assertIsNot(label, old_label)
                old_label = label
                compact[0]["data"]["tags"].append("two")
                self.assertEqual(compact[1:], records[1:])

    def test_count_only_sync_without_sqlite_json_functions_uses_python(self) -> None:
        class NoJson(sqlite3.Connection):
            def execute(self, sql, parameters=()):
                if "json_valid(" in sql:
                    raise sqlite3.OperationalError("no such function: json_valid")
                return super().execute(sql, parameters)

        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            memory = root / ".omh" / "memory"
            _write_pair(root, *reviewed("article"))
            (memory / "records" / "array.json").write_text("[1]", encoding="utf-8")
            sync_record_store_index(memory)
            connect = sqlite3.connect
            with patch.object(sqlite3, "connect", side_effect=lambda *a, **kw: connect(*a, factory=NoJson, **kw)), \
                    patch.object(memory_sqlite_index, "_read_json_file", side_effect=AssertionError("disk miss")):
                refreshed = sync_record_store_index(memory)
            self.assertTrue(refreshed.used_sqlite)
            self.assertEqual((refreshed.indexed_records, refreshed.indexed_reviews), (1, 1))
            self.assertEqual(refreshed.unreadable, ())

    def test_sync_repairs_cached_corruption_and_prunes_removed_embeddings(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            memory = root / ".omh" / "memory"
            _write_pair(root, *reviewed("kept"))
            removed, _ = _write_pair(root, *reviewed("deleted"))
            result = sync_record_store_index(memory, include_embeddings=True, embed_fn=lambda _: [1.0, 0.0])
            self.assertEqual(result.embedding_count, 2)
            removed.unlink()
            with sqlite3.connect(sqlite_index_path(memory)) as conn:
                conn.execute("UPDATE indexed_files SET payload_json = '{' WHERE filename = 'kept.json'")
            conn.close()
            with patch.object(memory_sqlite_index, "_read_json_file", wraps=memory_sqlite_index._read_json_file) as read:
                repaired = sync_record_store_index(memory)
                self.assertEqual((repaired.indexed_records, repaired.indexed_reviews, repaired.embedding_count), (1, 2, 1))
                self.assertEqual([call.args[0].name for call in read.call_args_list], ["kept.json"])
            with patch.object(memory_sqlite_index, "_read_json_file", side_effect=AssertionError("cache miss")):
                snapshot = memory_records.read_record_store_snapshot((memory.parent,), write_cache=False)
            self.assertEqual([row["record_id"] for row in snapshot.records], ["kept"])

    def test_readonly_merges_changes_with_cache_in_canonical_filename_order(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            memory = root / ".omh" / "memory"
            _write_pair(root, *reviewed("mid"))
            gone, _ = _write_pair(root, *reviewed("gone"))
            sync_record_store_index(memory)
            before = sqlite_index_path(memory).read_bytes()
            gone.unlink()
            for name in ("zulu", "Alpha", "bravo"):
                _write_pair(root, *reviewed(name))
            current = memory_records.read_record_store_snapshot((memory.parent,), write_cache=False)
            self.assertEqual(list(current.records), _direct_snapshot(memory.parent)[0])
            self.assertEqual(sqlite_index_path(memory).read_bytes(), before)
            updated = memory_records.read_record_store_snapshot((memory.parent,))
            self.assertEqual(updated.records, current.records)
            self.assertEqual(updated.reviews, current.reviews)

    def test_bulk_sync_drops_stale_fts_rows_across_batches_in_disk_order(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home = root / ".omh"
            memory = home / "memory"
            names = [f"mem-{i:04d}" for i in reversed(range(280))]
            for name in names:
                _write_pair(root, *reviewed(name, summary="beforebulk"))
            self.assertTrue(sync_record_store_index(memory).fts5_enabled)
            for name in names[:260]:
                _write_pair(root, *reviewed(name, summary="afterbulk"))
            for name in names[260:270]:
                (memory / "records" / f"{name}.json").unlink()
            broken = memory / "records" / f"{names[270]}.json"
            broken.write_text("{", encoding="utf-8")
            connect = sqlite3.connect
            scans = []

            def tracing_connect(*args, **kwargs):
                connection = connect(*args, **kwargs)
                connection.set_trace_callback(
                    lambda query: scans.append(query) if query.startswith("DELETE FROM records_fts WHERE filename") else None
                )
                return connection

            with patch.object(sqlite3, "connect", side_effect=tracing_connect):
                for write_cache in (True, False):
                    snapshot = memory_records.read_record_store_snapshot((home,), write_cache=write_cache)
                    self.assertEqual(list(snapshot.records), _direct_snapshot(home)[0])
                    self.assertEqual(snapshot.unreadable, (broken.name,))
            # Filename is UNINDEXED in FTS5. A refresh must not scan the whole
            # FTS table once per batch, even when many filenames changed.
            self.assertLessEqual(len(scans), 1)
            for token, expected in (("beforebulk", names[271:]), ("afterbulk", names[:260])):
                scores, used = query_fts_scores(memory, token, limit=500)
                self.assertTrue(used)
                self.assertEqual(set(scores), set(expected))
            with sqlite3.connect(sqlite_index_path(memory)) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM records_fts").fetchone()[0], 269)
            conn.close()

    def test_structured_schema_or_over_nested_file_cannot_hide_healthy_records(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home = root / ".omh"
            good = reviewed("healthy")
            _write_pair(root, *good)
            bad = reviewed("invalid")
            bad[0]["schema_version"] = ["invalid"]
            _write_pair(root, *bad)
            broken = home / "memory" / "records" / "deep.json"
            nested = "[" * 3000 + "]" * 3000
            broken.write_text(nested, encoding="utf-8")
            # Python's JSON depth limit varies by interpreter. Model a
            # decoder reaching it without changing the process recursion limit.
            loads = json.loads

            def decode(text, *args, **kwargs):
                if text == nested:
                    raise RecursionError("JSON nesting is too deep")
                return loads(text, *args, **kwargs)

            with patch.object(json, "loads", decode):
                for write_cache in (False, True, False):
                    snapshot = memory_records.read_record_store_snapshot((home,), write_cache=write_cache)
                    self.assertEqual(list(snapshot.records), [good[0]])
                    self.assertEqual(snapshot.unreadable, ("deep.json",))
                direct, _, unreadable = _direct_snapshot(home)
                self.assertEqual(direct, [good[0]])
                self.assertEqual(unreadable, ["deep.json"])

    def test_unusable_index_metadata_is_a_cache_miss(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home = root / ".omh"
            memory = home / "memory"
            record, review = reviewed("mem-int")
            _write_pair(root, record, review)
            self.assertTrue(sync_record_store_index(memory).used_sqlite)
            with sqlite3.connect(sqlite_index_path(memory)) as conn:
                conn.execute("UPDATE indexed_files SET mtime_ns = 'broken' WHERE kind = 'records'")
            conn.close()
            for write_cache in (False, True):
                snapshot = memory_records.read_record_store_snapshot((home,), write_cache=write_cache)
                self.assertEqual(list(snapshot.records), [record])
                self.assertEqual(snapshot.unreadable, ())

    def test_atomic_replace_same_size_and_same_mtime_invalidates_via_inode(self) -> None:
        """atomic_write_json creates a new inode: even identical size + identical mtime_ns must invalidate."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            omh_home = root / ".omh"
            r1, v1 = reviewed("mem-ino", scope=PROJECT, summary="Deploy target alpha cluster")
            p1, vpath = _write_pair(root, r1, v1)
            snap1 = memory_records.read_record_store_snapshot((omh_home,))
            self.assertEqual(snap1.records[0]["summary"], "Deploy target alpha cluster")

            orig_stat = p1.stat()
            r1_new, v1_new = reviewed("mem-ino", scope=PROJECT, summary="Deploy target gamma cluster")
            self.assertEqual(len(json.dumps(r1_new, sort_keys=True)), len(json.dumps(r1, sort_keys=True)))
            tmp_file = p1.with_name(".mem-ino.tmp")
            tmp_file.write_text(json.dumps(r1_new, sort_keys=True), encoding="utf-8", newline="\n")
            os.utime(tmp_file, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))
            tmp_file.replace(p1)
            # Ensure both size and mtime_ns are identical while inode/ctime differ.
            self.assertEqual(p1.stat().st_size, orig_stat.st_size)
            self.assertEqual(p1.stat().st_mtime_ns, orig_stat.st_mtime_ns)
            self.assertNotEqual(
                (p1.stat().st_ino, p1.stat().st_ctime_ns),
                (orig_stat.st_ino, orig_stat.st_ctime_ns),
            )
            vpath.write_text(json.dumps(v1_new, sort_keys=True), encoding="utf-8", newline="\n")

            snap2 = memory_records.read_record_store_snapshot((omh_home,))
            self.assertEqual(snap2.records[0]["summary"], "Deploy target gamma cluster")

    def test_empty_or_nonexistent_store_does_not_create_sqlite(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            omh_home = root / ".omh"
            snap = memory_records.read_record_store_snapshot((omh_home,))
            self.assertEqual(snap.records, ())
            self.assertFalse((omh_home / "memory").exists())


class RecoveryAndSafetyTests(unittest.TestCase):
    def test_corrupt_sqlite_file_auto_recovers_cleanly(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            omh_home = root / ".omh"
            memory_dir = omh_home / "memory"
            r1, v1 = reviewed("mem-recover", scope=PROJECT, summary="SQLite cache can always be rebuilt from JSON")
            _write_pair(root, r1, v1)

            db_path = sqlite_index_path(memory_dir)
            db_path.write_bytes(b"definitely not a valid sqlite database file!!!" * 20)

            snap = memory_records.read_record_store_snapshot((omh_home,))
            self.assertEqual([r["record_id"] for r in snap.records], ["mem-recover"])
            self.assertEqual(snap.unreadable, ())
            conn = sqlite3.connect(str(db_path))
            try:
                count = conn.execute(
                    "SELECT COUNT(*) FROM indexed_files WHERE kind = 'records'"
                ).fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(count, 1)

    def test_readonly_cache_defers_to_canonical_files_with_active_sidecars(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            memory = root / ".omh" / "memory"
            record, review = reviewed("row")
            _write_pair(root, record, review)
            sync_record_store_index(memory)
            for suffix in ("-journal", "-wal", "-shm"):
                with self.subTest(suffix=suffix):
                    sidecar = memory / ("index.sqlite" + suffix)
                    sidecar.write_bytes(b"active")
                    with patch.object(memory_sqlite_index, "connect_readonly", side_effect=AssertionError("unsafe open")):
                        snapshot = memory_records.read_record_store_snapshot((memory.parent,), write_cache=False)
                    self.assertEqual(list(snapshot.records), [record])
                    self.assertEqual(snapshot.reviews, {review["review_id"]: review})
                    self.assertEqual(sidecar.read_bytes(), b"active")
                    sidecar.unlink()

    def test_operational_error_lock_contention_never_unlinks_active_sqlite_db(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            omh_home = root / ".omh"
            memory_dir = omh_home / "memory"
            r1, v1 = reviewed("mem-lock", scope=PROJECT, summary="Lock contention must never unlink DB")
            _write_pair(root, r1, v1)

            snap1 = memory_records.read_record_store_snapshot((omh_home,))
            self.assertEqual([r["record_id"] for r in snap1.records], ["mem-lock"])
            db_path = sqlite_index_path(memory_dir)
            before_ino = db_path.stat().st_ino
            before_bytes = db_path.read_bytes()

            with patch.object(
                memory_sqlite_index,
                "_sync_kind_on_connection",
                side_effect=sqlite3.OperationalError("database is locked"),
            ), patch.object(
                memory_sqlite_index,
                "_unlink_corrupt_sidecars",
                side_effect=AssertionError("OperationalError must not unlink active SQLite DB"),
            ):
                snap_locked = memory_records.read_record_store_snapshot((omh_home,))

            self.assertEqual([r["record_id"] for r in snap_locked.records], ["mem-lock"])
            self.assertTrue(db_path.is_file())
            self.assertEqual(db_path.stat().st_ino, before_ino)
            self.assertEqual(db_path.read_bytes(), before_bytes)

    @requires_posix_permissions
    def test_readonly_directory_falls_back_gracefully_without_chmod(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            omh_home = root / ".omh"
            memory_dir = omh_home / "memory"
            r1, v1 = reviewed("mem-ro", scope=PROJECT, summary="Read-only store fallback preserves all records")
            _write_pair(root, r1, v1)

            # Case 1: read-only memory_dir with no index.sqlite yet.
            memory_dir.chmod(0o500)
            try:
                snap = memory_records.read_record_store_snapshot((omh_home,))
                self.assertEqual([r["record_id"] for r in snap.records], ["mem-ro"])
                self.assertFalse(sqlite_index_path(memory_dir).exists())
                self.assertEqual(stat.S_IMODE(os.stat(memory_dir).st_mode), 0o500)
            finally:
                memory_dir.chmod(0o700)

            # Case 2: build index + embeddings, then make memory_dir read-only ->
            # snapshot, FTS5 query, and stored embedding lookup all work via immutable read-only open!
            sync_record_store_index(
                memory_dir,
                rebuild=True,
                include_embeddings=True,
                embed_fn=lambda _text: [1.0, 0.0],
            )
            self.assertTrue(sqlite_index_path(memory_dir).is_file())
            memory_dir.chmod(0o500)
            try:
                snap_ro = memory_records.read_record_store_snapshot((omh_home,))
                self.assertEqual([r["record_id"] for r in snap_ro.records], ["mem-ro"])
                fts_scores, fts_used = query_fts_scores(memory_dir, "Read-only fallback")
                self.assertTrue(fts_used)
                self.assertIn("mem-ro", fts_scores)
                hybrid_ro = query_hybrid_scores(memory_dir, "Read-only", embed_fn=lambda _text: [1.0, 0.0])
                self.assertAlmostEqual(hybrid_ro.semantic_scores.get("mem-ro", 0.0), 1.0, places=5)
                self.assertEqual(stat.S_IMODE(os.stat(memory_dir).st_mode), 0o500)
            finally:
                memory_dir.chmod(0o700)

    @requires_symlinks
    @requires_posix_permissions
    def test_symlinked_index_or_sidecars_are_never_followed_or_overwritten(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            with self.subTest(suffix=suffix), TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                omh_home = root / ".omh"
                memory_dir = omh_home / "memory"
                outside = root / "outside"
                outside.mkdir()
                victim = outside / "victim.dat"
                victim.write_bytes(b"SENSITIVE_VICTIM_BYTES")
                victim.chmod(0o644)

                r1, v1 = reviewed("mem-sym", scope=PROJECT, summary="Never follow planted symlinks")
                _write_pair(root, r1, v1)
                if suffix:
                    # Seed a legitimate index first, then plant symlink at -wal or -shm!
                    sync_record_store_index(memory_dir, rebuild=True)
                target_path = memory_dir / f"index.sqlite{suffix}"
                target_path.symlink_to(victim)

                # Passive snapshot falls back cleanly to JSON without touching victim.
                snap = memory_records.read_record_store_snapshot((omh_home,))
                self.assertEqual([r["record_id"] for r in snap.records], ["mem-sym"])
                self.assertEqual(victim.read_bytes(), b"SENSITIVE_VICTIM_BYTES")
                self.assertEqual(stat.S_IMODE(os.stat(victim).st_mode), 0o644)

                # Read-only FTS and embedding queries also refuse symlinked sidecars.
                fts_scores, fts_used = query_fts_scores(memory_dir, "symlinks")
                self.assertFalse(fts_used)
                self.assertEqual(fts_scores, {})
                stored_sem = memory_sqlite_index._score_stored_embeddings(
                    memory_dir, "symlinks", embed_fn=lambda _t: [1.0, 0.0]
                )
                self.assertEqual(stored_sem, {})

                # Explicit rebuild refuses the planted symlink BEFORE unlinking anything.
                with self.assertRaises(OSError):
                    sync_record_store_index(memory_dir, rebuild=True)
                self.assertTrue(target_path.is_symlink())
                self.assertEqual(victim.read_bytes(), b"SENSITIVE_VICTIM_BYTES")


class Fts5MultilingualTests(unittest.TestCase):
    def test_fts5_searches_cjk_and_ascii_and_handles_punctuation(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            omh_home = root / ".omh"
            memory_dir = omh_home / "memory"

            pairs = [
                reviewed(
                    "mem-ko",
                    scope=PROJECT,
                    summary="프로덕션 배포는 main 머지 후 자동으로 실행된다",
                    tags=["deploy", "배포"],
                ),
                reviewed(
                    "mem-en",
                    scope=PROJECT,
                    summary="Database migrations use PostgreSQL advisory locks",
                    tags=["postgres", "migrations"],
                ),
                reviewed(
                    "mem-ja",
                    scope=PROJECT,
                    summary="本番環境のデプロイ手順はチェックリストに従う",
                    tags=["release"],
                ),
                reviewed(
                    "mem-zh",
                    scope=PROJECT,
                    summary="发布流程需要通过自动化测试和代码审查",
                    tags=["ci"],
                ),
            ]
            for rec, rev in pairs:
                _write_pair(root, rec, rev)

            result = sync_record_store_index(memory_dir, rebuild=True)
            self.assertTrue(result.used_sqlite)
            self.assertEqual(result.indexed_records, 4)
            self.assertTrue(result.fts5_enabled)

            ko_scores, used = query_fts_scores(memory_dir, "배포 자동")
            self.assertTrue(used)
            self.assertIn("mem-ko", ko_scores)

            en_scores, _ = query_fts_scores(memory_dir, "PostgreSQL advisory locks")
            self.assertIn("mem-en", en_scores)

            ja_scores, _ = query_fts_scores(memory_dir, "デプロイ 手順")
            self.assertIn("mem-ja", ja_scores)

            zh_scores, _ = query_fts_scores(memory_dir, "自动化测试")
            self.assertIn("mem-zh", zh_scores)

            punct_scores, used_punct = query_fts_scores(memory_dir, 'deploy: (main) -NOT * "locks"')
            self.assertTrue(used_punct)
            self.assertTrue(set(punct_scores) & {"mem-ko", "mem-en"})

    def test_graceful_non_fts5_fallback(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            omh_home = root / ".omh"
            memory_dir = omh_home / "memory"
            r1, v1 = reviewed("mem-nofts", scope=PROJECT, summary="Works without FTS5 extension")
            _write_pair(root, r1, v1)

            real_ensure = memory_sqlite_index._ensure_schema

            def _ensure_without_fts5(conn: sqlite3.Connection) -> bool:
                real_ensure(conn)
                conn.execute("DROP TABLE IF EXISTS records_fts")
                conn.execute("INSERT OR REPLACE INTO index_meta (key, value) VALUES ('fts5_enabled', '0')")
                return False

            with patch.object(memory_sqlite_index, "_ensure_schema", side_effect=_ensure_without_fts5):
                result = sync_record_store_index(memory_dir, rebuild=True)
            self.assertTrue(result.used_sqlite)
            self.assertFalse(result.fts5_enabled)
            self.assertEqual(result.indexed_records, 1)
            scores, fts_used = query_fts_scores(memory_dir, "FTS5")
            self.assertFalse(fts_used)
            self.assertEqual(scores, {})


class VectorAndHybridRecallTests(unittest.TestCase):
    def test_vector_pack_unpack_and_cosine_similarity(self) -> None:
        vec = [0.25, -0.5, 0.75, 1.0]
        blob = pack_vector(vec)
        self.assertEqual(len(blob), 16)
        unpacked = unpack_vector(blob)
        self.assertEqual(len(unpacked), 4)
        for a, b in zip(vec, unpacked):
            self.assertAlmostEqual(a, b, places=5)

        self.assertAlmostEqual(cosine_similarity([1.0, 0.0], [1.0, 0.0]), 1.0, places=5)
        self.assertAlmostEqual(cosine_similarity([1.0, 0.0], [0.0, 1.0]), 0.0, places=5)
        self.assertAlmostEqual(cosine_similarity([1.0, 0.0], [-1.0, 0.0]), -1.0, places=5)
        self.assertEqual(cosine_similarity([0.0, 0.0], [1.0, 0.0]), 0.0)
        self.assertEqual(cosine_similarity([1.0], [1.0, 2.0]), 0.0)
        with self.assertRaises(ValueError):
            pack_vector([float("nan"), 1.0])

    def test_pure_offline_zero_network_modules_and_non_fatal_embed_fn_errors(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            omh_home = root / ".omh"
            r1, v1 = reviewed("mem-net", scope=PROJECT, summary="Deploy via OCI auto-deploy pipeline")
            _write_pair(root, r1, v1)

            snap = memory_records.read_record_store_snapshot((omh_home,))
            sel = memory_records.select_prefetch_records(snap, "배포 방식", allowed_scopes=[PROJECT], now=NOW)
            hybrid = query_hybrid_scores(omh_home / "memory", "배포 방식", list(snap.records))
            self.assertFalse(hybrid.semantic_used)
            self.assertEqual(hybrid.semantic_scores, {})
            self.assertNotIn("hybrid_semantic", sel.configuration)

            # Failing caller-supplied embed_fn degrades non-fatally to lexical-only recall.
            for exc in (ValueError("bad"), RuntimeError("down"), OSError("io")):
                with self.subTest(exc=type(exc).__name__):
                    def _failing(_text: str, _err: Exception = exc) -> list[float]:
                        raise _err

                    sel_fail = memory_records.select_prefetch_records(
                        snap,
                        "배포 방식",
                        allowed_scopes=[PROJECT],
                        now=NOW,
                        query_fallback=False,
                        embed_fn=_failing,
                    )
                    self.assertEqual(sel_fail.pack["included_records"], [])

    def test_hybrid_cross_lingual_korean_query_rescues_english_record_and_preserves_all_gates(self) -> None:
        """Korean query '배포 방식' rescues English OCI deploy record while respecting scope, expiry, archive, and subject collapse."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            omh_home = root / ".omh"
            memory_dir = omh_home / "memory"

            r_target, v_target = reviewed(
                "mem-deploy-current",
                scope=PROJECT,
                summary="Deploy via OCI auto-deploy pipeline",
                tags=["oci", "pipeline"],
                subject="deploy-method",
                approved_at="2026-10-10T00:00:00Z",
            )
            r_old_subject, v_old_subject = reviewed(
                "mem-deploy-old",
                scope=PROJECT,
                summary="Deploy via manual scp script",
                tags=["scp"],
                subject="deploy-method",
                approved_at="2026-09-01T00:00:00Z",
            )
            foreign_scope = {"kind": "project", "ref": "project:other-repo"}
            r_foreign, v_foreign = reviewed(
                "mem-deploy-foreign",
                scope=foreign_scope,
                summary="Deploy via OCI auto-deploy pipeline in foreign repo",
                approved_at="2026-10-12T00:00:00Z",
            )
            r_expired, v_expired = reviewed(
                "mem-deploy-expired",
                scope=PROJECT,
                summary="Staging OCI deploy window ended last week",
                retention={"class": "volatile", "admitted_at": "2026-09-20T00:00:00Z", "expires_at": "2026-10-01T00:00:00Z"},
                ttl={"expires_at": "2026-10-01T00:00:00Z"},
                approved_at="2026-09-20T00:00:00Z",
            )
            r_archived, v_archived = reviewed(
                "mem-deploy-archived",
                scope=PROJECT,
                summary="Deploy via OCI auto-deploy legacy runbook",
                attention={"tier": "archive"},
                approved_at="2026-10-05T00:00:00Z",
            )
            r_unrelated, v_unrelated = reviewed(
                "mem-standup",
                scope=PROJECT,
                summary="Team standup happens at 10am every Monday",
                tags=["standup"],
                approved_at="2026-10-11T00:00:00Z",
            )

            for rec, rev in (
                (r_target, v_target),
                (r_old_subject, v_old_subject),
                (r_foreign, v_foreign),
                (r_expired, v_expired),
                (r_archived, v_archived),
                (r_unrelated, v_unrelated),
            ):
                _write_pair(root, rec, rev)

            snapshot = memory_records.read_record_store_snapshot((omh_home,))

            lexical_only = memory_records.select_prefetch_records(
                snapshot,
                "배포 방식",
                allowed_scopes=[PROJECT, GLOBAL],
                now=NOW,
                query_fallback=False,
            )
            self.assertEqual(lexical_only.pack["included_records"], [])
            lexical_excluded = {e["record_id"]: e["reason"] for e in lexical_only.pack["excluded_records"]}
            self.assertEqual(lexical_excluded["mem-deploy-current"], "no_query_overlap")

            embed_calls: list[str] = []

            def mock_embed(text: str) -> list[float]:
                embed_calls.append(text)
                lowered = text.lower()
                if any(cue in lowered for cue in ("배포", "deploy", "oci", "pipeline", "scp")):
                    return [0.98, 0.10]
                return [0.05, 0.99]

            hybrid_sel = memory_records.select_prefetch_records(
                snapshot,
                "배포 방식",
                allowed_scopes=[PROJECT, GLOBAL],
                now=NOW,
                query_fallback=False,
                embed_fn=mock_embed,
            )
            included_ids = [item["record_id"] for item in hybrid_sel.pack["included_records"]]
            self.assertEqual(included_ids, ["mem-deploy-current"])
            self.assertTrue(hybrid_sel.configuration.get("hybrid_semantic"))
            self.assertGreaterEqual(
                hybrid_sel.pack["included_records"][0]["ranking"]["semantic_score"],
                DEFAULT_SEMANTIC_THRESHOLD,
            )

            excluded_reasons = {e["record_id"]: e["reason"] for e in hybrid_sel.pack["excluded_records"]}
            self.assertEqual(excluded_reasons["mem-deploy-old"], "superseded_by_subject")
            self.assertEqual(excluded_reasons["mem-deploy-expired"], "expired_volatile")
            self.assertEqual(excluded_reasons["mem-deploy-archived"], "archived_tier")
            self.assertEqual(excluded_reasons["mem-standup"], "no_query_overlap")
            self.assertNotIn("mem-deploy-foreign", excluded_reasons)
            self.assertEqual(hybrid_sel.exclusion_reason_counts["scope_mismatch"], 1)

            # Second query reuses cached record embeddings in index.sqlite (embeds query only!).
            calls_before_second = len(embed_calls)
            hybrid_sel_2 = memory_records.select_prefetch_records(
                snapshot,
                "배포 방식",
                allowed_scopes=[PROJECT, GLOBAL],
                now=NOW,
                query_fallback=False,
                embed_fn=mock_embed,
            )
            self.assertEqual([item["record_id"] for item in hybrid_sel_2.pack["included_records"]], ["mem-deploy-current"])
            self.assertEqual(len(embed_calls) - calls_before_second, 1)

            hybrid_scores = query_hybrid_scores(memory_dir, "배포 방식", list(snapshot.records), embed_fn=mock_embed)
            self.assertTrue(hybrid_scores.semantic_used)
            self.assertGreater(hybrid_scores.fused_scores.get("mem-deploy-current", 0.0), 0.0)

    def test_scoped_recall_does_not_wipe_other_scope_embeddings_and_reindex_prunes_deleted(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            omh_home = root / ".omh"
            memory_dir = omh_home / "memory"
            scope_a = {"kind": "project", "ref": "project:alpha"}
            scope_b = {"kind": "project", "ref": "project:beta"}

            ra, va = reviewed("mem-alpha", scope=scope_a, summary="Alpha uses OCI deploy pipeline")
            rb, vb = reviewed("mem-beta", scope=scope_b, summary="Beta uses blue-green cluster")
            pa, _ = _write_pair(root, ra, va)
            _write_pair(root, rb, vb)

            embed_fn = lambda text: (
                [1.0, 0.0] if any(cue in text.lower() for cue in ("alpha", "oci", "배포")) else [0.0, 1.0]
            )
            # Seed embeddings for both scopes via full reindex.
            res = sync_record_store_index(memory_dir, rebuild=True, include_embeddings=True, embed_fn=embed_fn)
            self.assertEqual(res.embedding_count, 2)

            # Run scoped recall for scope A only -> must NOT wipe scope B's cached embedding!
            snap = memory_records.read_record_store_snapshot((omh_home,))
            sel = memory_records.select_prefetch_records(
                snap, "배포 방식", allowed_scopes=[scope_a], now=NOW, query_fallback=False, embed_fn=embed_fn
            )
            self.assertEqual([item["record_id"] for item in sel.pack["included_records"]], ["mem-alpha"])

            conn = sqlite3.connect(str(sqlite_index_path(memory_dir)))
            try:
                stored_ids = {row[0] for row in conn.execute("SELECT record_id FROM record_embeddings").fetchall()}
            finally:
                conn.close()
            self.assertEqual(stored_ids, {"mem-alpha", "mem-beta"})

            # Delete alpha JSON and run full reindex -> prune_missing=True removes deleted record embedding.
            pa.unlink()
            res2 = sync_record_store_index(memory_dir, rebuild=False, include_embeddings=True, embed_fn=embed_fn)
            self.assertEqual(res2.embedding_count, 1)

    def test_write_cache_false_creates_zero_files_even_with_embeddings(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            omh_home = root / ".omh"
            memory_dir = omh_home / "memory"
            r1, v1 = reviewed("mem-ro-embed", scope=PROJECT, summary="Deploy via OCI auto-deploy pipeline")
            _write_pair(root, r1, v1)

            # Part 1: no index.sqlite yet -> write_cache=False creates nothing at all.
            before = {str(p.relative_to(memory_dir)): p.read_bytes() for p in sorted(memory_dir.rglob("*")) if p.is_file()}
            snap = memory_records.read_record_store_snapshot((omh_home,), write_cache=False)
            sel = memory_records.select_prefetch_records(
                snap,
                "배포 방식",
                allowed_scopes=[PROJECT],
                now=NOW,
                query_fallback=False,
                embed_fn=lambda _text: [1.0, 0.0],
            )
            after = {str(p.relative_to(memory_dir)): p.read_bytes() for p in sorted(memory_dir.rglob("*")) if p.is_file()}
            self.assertEqual([item["record_id"] for item in sel.pack["included_records"]], ["mem-ro-embed"])
            self.assertEqual(after, before)
            self.assertFalse(sqlite_index_path(memory_dir).exists())

            # Part 2: pre-existing warm WAL index.sqlite -> write_cache=False uses immutable=True
            # and never creates -shm/-wal files even while the connection is open!
            sync_record_store_index(memory_dir, rebuild=True)
            db_path = sqlite_index_path(memory_dir)
            shm_path = db_path.with_name(f"{db_path.name}-shm")
            wal_path = db_path.with_name(f"{db_path.name}-wal")
            self.assertTrue(db_path.is_file())
            self.assertFalse(shm_path.exists())
            self.assertFalse(wal_path.exists())

            shm_seen_during_open = False
            real_connect_ro = memory_sqlite_index.connect_readonly

            def spy_connect_ro(path: str | Path, *, timeout: float, immutable: bool = False) -> sqlite3.Connection:
                nonlocal shm_seen_during_open
                self.assertTrue(immutable, "write_cache=False must open with immutable=True to prevent -shm creation")
                conn = real_connect_ro(path, timeout=timeout, immutable=immutable)
                conn.execute("SELECT 1 FROM index_meta").fetchall()
                if shm_path.exists() or wal_path.exists():
                    shm_seen_during_open = True
                return conn

            before_warm = {str(p.relative_to(memory_dir)): p.read_bytes() for p in sorted(memory_dir.rglob("*")) if p.is_file()}
            with patch.object(memory_sqlite_index, "connect_readonly", side_effect=spy_connect_ro):
                snap_warm = memory_records.read_record_store_snapshot((omh_home,), write_cache=False)
                sel_warm = memory_records.select_prefetch_records(
                    snap_warm,
                    "배포 방식",
                    allowed_scopes=[PROJECT],
                    now=NOW,
                    query_fallback=False,
                    embed_fn=lambda _text: [1.0, 0.0],
                )
            after_warm = {str(p.relative_to(memory_dir)): p.read_bytes() for p in sorted(memory_dir.rglob("*")) if p.is_file()}
            self.assertEqual([item["record_id"] for item in sel_warm.pack["included_records"]], ["mem-ro-embed"])
            self.assertFalse(shm_seen_during_open)
            self.assertFalse(shm_path.exists())
            self.assertFalse(wal_path.exists())
            self.assertEqual(after_warm, before_warm)

    def test_multi_home_embeddings_write_only_to_each_records_owning_home(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home_a = root / "home_a"
            home_b = root / "home_b"

            ra, va = reviewed("mem-home-a", scope=PROJECT, summary="Deploy via OCI pipeline in home A")
            rb, vb = reviewed("mem-home-b", scope=GLOBAL, summary="Deploy via OCI pipeline in home B")
            for home, rec, rev in ((home_a, ra, va), (home_b, rb, vb)):
                rpath = home / "memory" / "records" / f"{rec['record_id']}.json"
                vpath = home / "memory" / "reviews" / f"{rev['review_id']}.json"
                rpath.parent.mkdir(parents=True, exist_ok=True)
                vpath.parent.mkdir(parents=True, exist_ok=True)
                rpath.write_text(json.dumps(rec, sort_keys=True), encoding="utf-8", newline="\n")
                vpath.write_text(json.dumps(rev, sort_keys=True), encoding="utf-8", newline="\n")

            snap = memory_records.read_record_store_snapshot((home_a, home_b))
            sel = memory_records.select_prefetch_records(
                snap,
                "배포 방식",
                allowed_scopes=[PROJECT, GLOBAL],
                now=NOW,
                query_fallback=False,
                embed_fn=lambda _text: [1.0, 0.0],
            )
            self.assertEqual(
                sorted(item["record_id"] for item in sel.pack["included_records"]),
                ["mem-home-a", "mem-home-b"],
            )

            for home, expected_id in ((home_a, "mem-home-a"), (home_b, "mem-home-b")):
                conn = sqlite3.connect(str(sqlite_index_path(home / "memory")))
                try:
                    ids = {row[0] for row in conn.execute("SELECT record_id FROM record_embeddings").fetchall()}
                finally:
                    conn.close()
                self.assertEqual(ids, {expected_id})

    def test_live_embed_cap_bounds_uncached_calls(self) -> None:
        records = [
            reviewed(f"mem-cap-{i}", scope=PROJECT, summary=f"Service note number {i}")[0]
            for i in range(25)
        ]
        calls: list[str] = []

        def mock_embed(text: str) -> list[float]:
            calls.append(text)
            return [1.0, 0.0]

        scores = compute_semantic_scores(records, "query", embed_fn=mock_embed, max_uncached=5, time_budget_s=5.0)
        # 1 query embed + at most 5 uncached record embeds.
        self.assertEqual(len(calls), 6)
        self.assertEqual(len(scores), 5)

        # Unbounded explicit ensure_record_embeddings processes all records.
        calls.clear()
        all_vecs = ensure_record_embeddings(None, records, embed_fn=mock_embed, max_uncached=None, time_budget_s=None)
        self.assertEqual(len(calls), 25)
        self.assertEqual(len(all_vecs), 25)

    def test_non_lexically_indexed_query_rescued_semantically_is_not_unqueried(self) -> None:
        """A Cyrillic/stopword-only query with semantic hit must rescue ONLY matching records and not act unqueried."""
        r_match, v_match = reviewed("mem-cyr-hit", scope=PROJECT, summary="Deploy via OCI auto-deploy pipeline")
        r_miss, v_miss = reviewed("mem-cyr-miss", scope=PROJECT, summary="Team standup happens on Monday")
        reviews = {v_match["review_id"]: v_match, v_miss["review_id"]: v_miss}

        sel = select_memory_recall(
            [r_match, r_miss],
            "деплой",
            allowed_scopes=[PROJECT],
            review_resolver=reviews,
            now=NOW,
            query_fallback=True,
            semantic_scores={"mem-cyr-hit": 0.91, "mem-cyr-miss": 0.10},
        )
        self.assertEqual([item["record_id"] for item in sel.pack["included_records"]], ["mem-cyr-hit"])
        self.assertNotIn("query_fallback", sel.pack)
        excluded_reasons = {e["record_id"]: e["reason"] for e in sel.pack["excluded_records"]}
        self.assertEqual(excluded_reasons["mem-cyr-miss"], "no_query_overlap")

    def test_rrf_ranks_dual_match_above_single_modality_matches(self) -> None:
        r_both, v_both = reviewed("mem-both", scope=PROJECT, summary="OCI deploy pipeline canary", approved_at="2026-10-01T00:00:00Z")
        r_lex, v_lex = reviewed("mem-lex", scope=PROJECT, summary="OCI deploy checklist", approved_at="2026-10-02T00:00:00Z")
        r_sem, v_sem = reviewed("mem-sem", scope=PROJECT, summary="Release automation workflow", approved_at="2026-10-03T00:00:00Z")
        reviews = {v["review_id"]: v for v in (v_both, v_lex, v_sem)}

        sel = select_memory_recall(
            [r_both, r_lex, r_sem],
            "OCI deploy",
            allowed_scopes=[PROJECT],
            review_resolver=reviews,
            now=NOW,
            semantic_scores={"mem-both": 0.92, "mem-lex": 0.20, "mem-sem": 0.88},
        )
        ids = [item["record_id"] for item in sel.pack["included_records"]]
        self.assertEqual(ids[0], "mem-both")
        self.assertEqual(set(ids), {"mem-both", "mem-lex", "mem-sem"})

        fused = fuse_rrf_scores({"mem-both": 2.0, "mem-lex": 1.5}, {"mem-both": 0.92, "mem-sem": 0.88})
        self.assertGreater(fused["mem-both"], fused["mem-lex"])
        self.assertGreater(fused["mem-both"], fused["mem-sem"])


class ScaleCacheHitAndCliTests(unittest.TestCase):
    def test_warm_sqlite_snapshot_avoids_all_disk_json_reads_on_550_records(self) -> None:
        count = 550
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            omh_home = root / ".omh"
            memory_dir = omh_home / "memory"
            records_dir = memory_dir / "records"
            reviews_dir = memory_dir / "reviews"
            records_dir.mkdir(parents=True)
            reviews_dir.mkdir(parents=True)

            for idx in range(count):
                rec, rev = reviewed(
                    f"mem-{idx:04d}",
                    scope=PROJECT,
                    summary=f"Service shard {idx} deploys through OCI pipeline with automated smoke test {idx}",
                    tags=["deploy", "oci", f"shard-{idx % 12}"],
                )
                (records_dir / f"{rec['record_id']}.json").write_text(
                    json.dumps(rec), encoding="utf-8", newline="\n"
                )
                (reviews_dir / f"{rev['review_id']}.json").write_text(
                    json.dumps(rev), encoding="utf-8", newline="\n"
                )

            # Cold sync reads every record and review JSON file once (2 * count).
            with patch.object(
                memory_sqlite_index, "_read_json_file", wraps=memory_sqlite_index._read_json_file
            ) as cold_reads:
                primed = memory_records.read_record_store_snapshot((omh_home,))
            self.assertEqual(len(primed.records), count)
            self.assertEqual(cold_reads.call_count, count * 2)

            # Warm read hits SQLite cache with ZERO JSON file reads from disk and matches direct scan.
            with patch.object(
                memory_sqlite_index, "_read_json_file", wraps=memory_sqlite_index._read_json_file
            ) as warm_reads:
                warm_snap = memory_records.read_record_store_snapshot((omh_home,))
            self.assertEqual(warm_reads.call_count, 0)
            self.assertEqual(len(warm_snap.records), count)
            direct_recs, direct_revs, _ = _direct_snapshot(omh_home)
            self.assertEqual(list(warm_snap.records), direct_recs)
            self.assertEqual(warm_snap.reviews, direct_revs)

            # Modifying 1 single record triggers exactly 1 disk JSON read on the next turn.
            edited_rec, _ = reviewed(
                "mem-0042",
                scope=PROJECT,
                summary="Service shard 42 deploys through OCI canary pipeline",
                tags=["deploy", "oci", "canary"],
            )
            (records_dir / "mem-0042.json").write_text(json.dumps(edited_rec), encoding="utf-8", newline="\n")
            with patch.object(
                memory_sqlite_index, "_read_json_file", wraps=memory_sqlite_index._read_json_file
            ) as delta_reads:
                delta_snap = memory_records.read_record_store_snapshot((omh_home,))
            self.assertEqual(delta_reads.call_count, 1)
            self.assertEqual(len(delta_snap.records), count)

    def test_cli_memory_reindex_rebuilds_and_reports_metrics(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            omh_home = root / ".omh"
            hermes_home = root / ".hermes"
            r1, v1 = reviewed("mem-cli-1", scope=PROJECT, summary="CLI reindex test record one")
            r2, v2 = reviewed("mem-cli-2", scope=PROJECT, summary="CLI reindex test record two")
            _write_pair(root, r1, v1)
            _write_pair(root, r2, v2)

            status, stdout, stderr = run_cli(
                ["--omh-home", str(omh_home), "--hermes-home", str(hermes_home), "memory", "reindex"]
            )
            self.assertEqual(status, 0, stderr)
            payload = json.loads(stdout)
            self.assertEqual(payload["schema_version"], "omh_memory_sqlite_reindex/v1")
            self.assertTrue(payload["rebuilt"])
            self.assertTrue(payload["used_sqlite"])
            self.assertEqual(payload["indexed_records"], 2)
            self.assertEqual(payload["indexed_reviews"], 2)
            self.assertEqual(payload["unreadable_count"], 0)
            self.assertIsInstance(payload["fts5_enabled"], bool)
            self.assertEqual(payload["embedding_count"], 0)
            self.assertGreaterEqual(payload["elapsed_ms"], 0.0)

    def test_standalone_plugin_bundle_imports_sqlite_index_stdlib_only(self) -> None:
        bundle = Path(__file__).resolve().parents[1] / "src" / "plugin_bundle"
        code = """
import sys
sys.path.insert(0, sys.argv[1])
from omh.memory_sqlite_index import pack_vector, unpack_vector, cosine_similarity, build_fts_tokens
blob = pack_vector([1.0, 0.0])
assert unpack_vector(blob) == (1.0, 0.0)
assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == 1.0
assert "배포" in build_fts_tokens("배포는 자동이다")
assert "omh.workflows" not in sys.modules
print("standalone sqlite index: OK")
"""
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-c", code, str(bundle)],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("standalone sqlite index: OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
