"""The bulk reader must reproduce the portable memory window byte for byte."""

from __future__ import annotations

import os
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _platform_support import requires_secure_dir_io, requires_symlinks

load_local_package()
from omh.plugin_bundle.omh import _memory_darwin as bulk, memory_records as records, memory_sqlite_index as index  # noqa: E402


def _block(name=b"entry.json\0", *, error=0, offset=64, kind=1, files=0x200, common=bulk._COMMON, nsec=12):
    size = (92 + len(name) + 7) & ~7
    header = struct.pack("=7IiIIIqqqqQq", size, common, 0, 0, files, 0, error,
                         offset, len(name), 7, kind, 23, nsec, 24, 16, 11, 345)
    return (header + name).ljust(size, b"\0")


class BulkAttributeTests(unittest.TestCase):
    def test_consumes_each_length_and_only_regular_json_files(self):
        buf = _block(b"notes\0", kind=2, files=0) + _block() + _block("배포.json\0".encode())
        self.assertEqual(list(bulk._entries(buf, 3)), [
            (name, 7, 11, 23000000012, 24000000016, 345) for name in (b"entry.json\0", "배포.json\0".encode())
        ])

    def test_incomplete_metadata_or_invalid_name_abandons_scan(self):
        for bad in (_block(error=1), _block(kind=5), _block(files=0), _block(common=1), _block(offset=-1),
                    _block(nsec=1000000000), _block(b"a/b.json\0"), _block(b"x\0.json\0"), _block(b"noend"),
                    _block()[:-1], _block()[:70]):
            with self.subTest(block=bad), self.assertRaises((ValueError, struct.error)):
                list(bulk._entries(bad, 1))


class BulkFingerprintTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.directory = self.root / "records"
        self.directory.mkdir()
        self.path = self.directory / "first.json"
        self.path.write_bytes(b"{}")

    @requires_secure_dir_io
    def test_index_metadata_preserves_order_and_restarts_after_partial_batch(self):
        def batched(fd):
            self.assertEqual(os.fstat(fd).st_ino, self.directory.stat().st_ino)
            yield b"z.json\0", 7, 13, 23, 29, 31
            yield b"a.json\0", 5, 11, 17, 19, 37

        def interrupted(fd):
            yield from batched(fd)
            raise ValueError("unsupported JSON entry")

        regular = index._scan_json_dir_metadata(self.directory)
        large = SimpleNamespace(st_size=16384, st_mode=self.directory.stat().st_mode)
        with patch.object(index, "sys", SimpleNamespace(platform="darwin", maxsize=2**63 - 1)), \
                patch.object(Path, "lstat", return_value=large):
            with patch.object(bulk, "json_entries", side_effect=batched):
                self.assertEqual(index._scan_json_dir_metadata(self.directory), ([
                    ("a.json", 17, 37, 11, 19), ("z.json", 23, 31, 13, 29),
                ], [], False))
            with patch.object(bulk, "json_entries", side_effect=interrupted) as scan:
                self.assertEqual(index._scan_json_dir_metadata(self.directory), regular)
                scan.assert_called_once()

    @requires_secure_dir_io
    def test_restart_after_partial_result_and_require_uses_real_stat(self):
        def interrupted(fd):
            yield b"fake.json\0", 12, 34, 56, 67, 89
            raise OSError("unsupported volume")

        fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        with patch.object(index, "sys", SimpleNamespace(platform="darwin", maxsize=2**63 - 1)), \
                patch.object(bulk, "json_entries", side_effect=interrupted) as called:
            rows = index._fingerprint_rows(fd, SimpleNamespace(st_size=16384), None, None)
            self.assertEqual(len(rows), 1)
            self.assertIn(b"first.json\0", rows[0])
            seen = []
            index._fingerprint_rows(fd, SimpleNamespace(st_size=16384), None,
                                    lambda _, name, info, data: seen.append((name, info.st_ino)) is None)
            self.assertEqual(seen, [("first.json", self.path.stat().st_ino)])
            called.assert_called_once_with(fd)

    @requires_secure_dir_io
    def test_batched_clock_checks_and_cap_use_the_original_directory(self):
        info = self.path.stat()
        def batched(fd):
            yield b"first.json\0", info.st_dev, info.st_ino, 123, 1000, 2

        fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        large = SimpleNamespace(st_size=16384)
        with patch.object(index, "sys", SimpleNamespace(platform="darwin", maxsize=2**63 - 1)), \
                patch.object(bulk, "json_entries", batched):
            a = index._fingerprint_rows(fd, large, 1, None)
            self.path.write_bytes(b"[]")
            self.assertNotEqual(a, index._fingerprint_rows(fd, large, 1, None))
            self.assertIsNone(index._fingerprint_rows(fd, large, 0, None))
            self.path.unlink()
            self.assertIsNone(index._fingerprint_rows(fd, large, 1, None))

    @requires_secure_dir_io
    @requires_symlinks
    def test_real_directory_matches_full_stat_including_late_edits_and_links(self):
        # On Darwin exercise the real ABI across multiple bufferfuls. On
        # other systems the ordinary reader must keep the same contract.
        for number in range(1250):
            (self.directory / f"배포-{number:06d}.json").write_bytes(b"{}")
        (self.directory / "ignore.txt").write_bytes(b"ignore")
        with patch.object(index, "sys", SimpleNamespace(platform="portable", maxsize=sys.maxsize)):
            portable_entries = index._scan_json_dir_metadata(self.directory)
        self.assertEqual(index._scan_json_dir_metadata(self.directory), portable_entries)
        count = []
        portable = index.directory_fingerprint(self.directory, require=lambda *_: True)
        self.assertIsNotNone(portable)
        with patch.object(bulk, "json_entries", wraps=bulk.json_entries) as reader:
            self.assertEqual(index.directory_fingerprint(self.directory, file_count=count), portable)
            self.assertEqual(count, [1251])
            if sys.platform == "darwin" and self.directory.stat().st_size >= 8192:
                reader.assert_called_once()
                fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    self.assertEqual(len(list(bulk.json_entries(fd))), 1251)
                finally:
                    os.close(fd)
        stamp = self.path.stat()
        self.path.write_bytes(b"[]")
        os.utime(self.path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        changed = index.directory_fingerprint(self.directory)
        self.assertNotEqual(changed, portable)
        self.assertEqual(changed, index.directory_fingerprint(self.directory, require=lambda *_: True))
        self.path.unlink()
        self.path.symlink_to(self.directory / "ignore.txt")
        self.assertIsNone(index.directory_fingerprint(self.directory))
        entries, unreadable, missing = index._scan_json_dir_metadata(self.directory)
        self.assertEqual(len(entries), 1250)
        self.assertFalse(unreadable)
        self.assertFalse(missing)


class WindowRecheckTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path("sample")
        self.home = records._DecodedHome((b"a", b"b"), {}, [{}], [], 0, True)
        self.enterContext(patch.object(records, "sys", SimpleNamespace(platform="darwin", maxsize=2**63 - 1)))
        self.enterContext(patch.object(records, "_PARALLEL_STAMP_ROWS", 1))

    def test_first_read_joins_both_scans_before_loading_and_before_retention(self):
        caller = threading.current_thread()
        for after, count in ((b"old", 1), (b"old", 2), (b"new", 1), (None, 1)):
            window = records.RecordReadWindow()
            workers = []
            barrier = threading.Barrier(2, timeout=5)

            def scan(path, *, max_files, file_count=None):
                self.assertEqual(max_files, records._MAX_WINDOW_ROWS)
                barrier.wait()
                if path.name == "reviews":
                    self.assertIsNone(file_count)
                    workers.append(threading.current_thread())
                    return b"old" if len(workers) == 1 else after
                self.assertIs(threading.current_thread(), caller)
                if file_count is not None:
                    file_count.append(count)
                return b"records"

            def read_reviews(*args, **kwargs):
                self.assertEqual(len(workers), 1)
                self.assertFalse(workers[0].is_alive())
                return {}

            with self.subTest(after=after, count=count), \
                    patch.object(Path, "lstat", return_value=SimpleNamespace(st_nlink=3)), \
                    patch.object(records, "directory_fingerprint", scan), \
                    patch.object(records, "_read_reviews", read_reviews), \
                    patch.object(records, "_reviewed_records", return_value=[{}]):
                self.assertEqual(window.read(self.directory, []), ({}, [{}], []))
                self.assertEqual(len(workers), 2)
                self.assertFalse(any(worker.is_alive() for worker in workers))
                if after == b"old":
                    self.assertEqual(window._homes[self.directory].covers_all_records, count == 1)
                else:
                    self.assertNotIn(self.directory, window._homes)

    def test_small_or_unavailable_size_hint_keeps_the_serial_reader(self):
        with patch.object(records, "_home_stamp", return_value=(b"a", b"b")) as serial, \
                patch("concurrent.futures.ThreadPoolExecutor") as pool, \
                patch.object(Path, "lstat", side_effect=[SimpleNamespace(st_nlink=2), OSError]) as hint:
            self.assertEqual(records._window_stamp(self.directory), (b"a", b"b"))
            self.assertEqual(records._window_stamp(self.directory), (b"a", b"b"))
            self.assertEqual(records._window_stamp(self.directory, row_count=0), (b"a", b"b"))
            with patch.object(records, "sys", SimpleNamespace(platform="portable", maxsize=2**63 - 1)):
                self.assertEqual(records._window_stamp(self.directory), (b"a", b"b"))
            self.assertEqual(hint.call_count, 2)
            self.assertEqual(serial.call_count, 4)
            pool.assert_not_called()

    def test_serial_fallback_reports_the_observed_file_count(self):
        count = []

        def scan(path, *, max_files, file_count=None):
            if path.name == "records":
                file_count.append(7)
            else:
                self.assertIsNone(file_count)
            return path.name.encode()

        with patch("concurrent.futures.ThreadPoolExecutor.submit", side_effect=OSError), \
                patch.object(records, "directory_fingerprint", scan):
            self.assertEqual(records._window_stamp(self.directory, row_count=3, file_count=count),
                             (b"records", b"reviews"))
        self.assertEqual(count, [7])

    def test_parallel_recheck_joins_both_full_scans_even_on_a_miss(self):
        packed = records._pack_home(self.home, remaining=4096, input_remaining=4096)
        self.assertIsNotNone(packed)
        for home in (self.home, packed):
            for a, b in ((b"a", b"b"), (b"new", b"b"), (b"a", b"new"), (None, b"b"), (b"a", None)):
                scans = {}
                barrier = threading.Barrier(2, timeout=5)

                def scan(path, *, max_files):
                    self.assertEqual(max_files, records._MAX_WINDOW_ROWS)
                    scans[path] = threading.current_thread()
                    barrier.wait()
                    return a if path.name == "records" else b

                with self.subTest(stamps=(a, b)), patch.object(records, "directory_fingerprint", scan):
                    self.assertEqual(records._recheck_stamp(self.directory, home), (a, b) if a and b else None)
                    self.assertEqual(set(scans), {self.directory / "records", self.directory / "reviews"})
                    self.assertIs(scans[self.directory / "records"], threading.current_thread())
                    self.assertFalse(scans[self.directory / "reviews"].is_alive())

    def test_recheck_falls_back_to_serial_and_never_to_the_cached_stamp(self):
        with patch("concurrent.futures.ThreadPoolExecutor.submit", side_effect=RuntimeError), \
                patch.object(records, "directory_fingerprint", side_effect=[b"a", b"changed"]) as read:
            self.assertEqual(records._recheck_stamp(self.directory, self.home), (b"a", b"changed"))
            self.assertEqual([call.args[0].name for call in read.call_args_list], ["records", "reviews"])
        with patch.object(records, "_PARALLEL_STAMP_ROWS", 2), patch.object(records, "_home_stamp", return_value=None):
            self.assertIsNone(records._recheck_stamp(self.directory, self.home))
