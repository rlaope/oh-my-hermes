"""Capture optimizations preserve live duplicate, scope and tie decisions."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _platform_support import requires_secure_dir_io, requires_symlinks

load_local_package()
from omh.plugin_bundle.omh import memory_admission as admission, memory_graph as graph, memory_store_io as store
from omh.plugin_bundle.omh import _memory_capture_scan as scan


_QUERY = "The archive for flight QZ2246 is in blue cabinet 318."
_SAME_TERMS = "The archive for flight QZ2246 is in cabinet 318 blue."
_SCOPE = {"kind": "user-global", "ref": "default"}


class SaveEfficiencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve() / ".omh"
        self.folder = self.home / "memory" / "records"
        self.folder.mkdir(parents=True)
        self.enterContext(patch.object(scan, "_records", scan._Memo()))

    def put(self, name: str, number: int, summary: str = _SAME_TERMS, **fields: object) -> dict:
        row = {
            "schema_version": "project_memory_record/v2",
            "scope": _SCOPE,
            "summary": summary,
            "record_id": f"mem_{number:02x}00000000000000",
            "approved_at": "2026-02-01T10:00:00Z",
            **fields,
        }
        store.atomic_write_json(self.folder / f"{name}.json", row)
        return row

    def scan(self, **fields: object) -> list[dict]:
        return admission._capture_records(
            self.home,
            candidate={"summary": _QUERY, "scope": _SCOPE, **fields},
            confined_only=True,
            hint_admits=lambda row: not row.get("hidden"),
        )

    def test_auto_safe_publishes_once_with_review_and_candidate_under_one_index_lock(self) -> None:
        index_path = store.memory_index_path(self.home)
        held: list[Path] = []
        writes: list[dict] = []
        locks: list[Path] = []
        real_write = store.atomic_write_json

        @contextmanager
        def lock(path):
            locks.append(path)
            with store.memory_store_lock(path):
                held.append(path)
                try:
                    yield
                finally:
                    held.pop()

        def observed(path, data):
            self.assertIn(index_path, held)
            if path == index_path:
                writes.append(data)
            real_write(path, data)

        with (
            patch.object(store, "atomic_write_json", observed),
            patch.object(admission, "atomic_write_json", observed),
            patch.object(store, "_index_files", wraps=store._index_files) as inventory,
        ):
            saved = admission.capture_project_memory_candidate(self.home, _QUERY, scope_kind="user-global", lock=lock)
        self.assertEqual(saved["receipt_state"], "replay_ready")
        self.assertEqual(locks, [store.memory_capture_lock_path(self.home), index_path])
        self.assertCountEqual([call.args[1].name for call in inventory.call_args_list], ["records", "candidates", "reviews"])
        self.assertEqual(writes, [json.loads(index_path.read_text())])
        self.assertEqual(writes[0]["candidate_files"], [f"candidates/{saved['candidate']['candidate_id']}.json"])
        self.assertEqual(writes[0]["record_files"], [f"records/{saved['record']['record_id']}.json"])
        self.assertEqual(writes[0]["review_files"], [f"reviews/{saved['candidate']['review_id']}.json"])

    def test_failed_review_leaves_candidate_inventory_without_promoting_partial_record(self) -> None:
        previous = admission.capture_project_memory_candidate(self.home, "The office is in Tokyo.", scope_kind="user-global")
        index_path = store.memory_index_path(self.home)
        before = json.loads(index_path.read_text())
        with patch.object(admission, "write_project_memory_review_decision", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                admission.capture_project_memory_candidate(self.home, _QUERY, scope_kind="user-global")
        after = json.loads(index_path.read_text())
        self.assertEqual(len(after["candidate_files"]), 2)
        self.assertEqual(after["record_files"], before["record_files"])
        self.assertEqual(after["review_files"], before["review_files"])
        self.assertEqual(after["record_files"], [f"records/{previous['record']['record_id']}.json"])
        self.assertEqual(len(list(self.folder.glob("*.json"))), 2)

    def test_an_interruption_at_publication_keeps_candidate_only_inventory(self) -> None:
        with patch.object(admission, "write_memory_index_unlocked", side_effect=InterruptedError("publish")):
            with self.assertRaisesRegex(InterruptedError, "publish"):
                admission.capture_project_memory_candidate(self.home, _QUERY, scope_kind="user-global")
        pending = json.loads(store.memory_index_path(self.home).read_text())
        self.assertEqual(len(pending["candidate_files"]), 1)
        self.assertEqual(pending["record_files"], [])
        self.assertEqual(pending["review_files"], [])
        self.assertEqual(len(list(self.folder.glob("*.json"))), 1)
        self.assertEqual(len(list(store.memory_reviews_dir(self.home).glob("*.json"))), 1)

    @requires_symlinks
    def test_flat_path_optimizations_still_resolve_linked_names_and_directories(self) -> None:
        outside = self.home.parent / "private.json"
        outside.write_text("{}")
        alias = self.folder / "copy.json"
        alias.symlink_to(outside)
        with self.assertRaises(ValueError):
            store.memory_record_path(self.home, "copy")
        alias.unlink()
        self.put("source", 0)
        alias.symlink_to(self.folder / "source.json")
        self.assertEqual(store.memory_record_path(self.home, "copy"), alias)
        with self.assertRaises(OSError):
            store.atomic_write_json(alias, {})
        store.memory_reviews_dir(self.home).symlink_to(outside.parent, target_is_directory=True)
        with self.assertRaises(ValueError):
            store.memory_review_path(self.home, "private")
        with self.assertRaises((ValueError, OSError)):
            admission.capture_project_memory_candidate(self.home, _QUERY, scope_kind="user-global")
        self.assertEqual(outside.read_text(), "{}")
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), ["copy.json", "source.json"])

    @requires_secure_dir_io
    def test_atomic_publication_has_private_permissions_before_rename(self) -> None:
        path = self.folder / "item.json"
        data = {"summary": "한글", "number": 123}
        real_replace = Path.replace
        checks = []

        def observed(source, target):
            checks.append(source.stat().st_mode & 0o777)
            return real_replace(source, target)

        with patch.object(Path, "replace", observed), patch.object(Path, "chmod", side_effect=AssertionError("path chmod")):
            store.atomic_write_json(path, data)
        self.assertEqual(checks, [0o600])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.read_bytes(), (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8"))

    def test_only_proven_losers_are_removed_and_a_replaced_or_deleted_winner_does_not_stick(self) -> None:
        rows = [self.put(f"{i:02}", i) for i in range(24)]
        self.assertEqual(self.scan(), rows[:1])
        self.assertEqual(self.scan(), rows[:1])
        (self.folder / "00.json").unlink()
        self.assertEqual(self.scan(), rows[1:2])
        path = self.folder / "20.json"
        old = path.stat()
        newer = self.put("20", 20, approved_at="2026-02-01T10:00:01Z")
        os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
        expected = admission._similar_wording(store.read_project_memory_records(self.home), _QUERY, skip=set())
        self.assertEqual(expected, (newer["record_id"], newer["summary"], 100))
        self.assertEqual(admission._similar_wording(self.scan(), _QUERY, skip=set()), expected)

    def test_ambiguous_order_uses_the_full_id_and_datetime(self) -> None:
        self.put("first", 1, record_id="mem_0100000000000002")
        smaller = self.put("second", 1, record_id="mem_0100000000000001")
        self.assertEqual(admission._similar_wording(self.scan(), _QUERY, skip=set())[0], smaller["record_id"])
        latest = self.put("third", 2, approved_at="2026-02-01T11:00:00.001+01:00")
        self.assertEqual(admission._similar_wording(self.scan(), _QUERY, skip=set())[0], latest["record_id"])
        self.assertIn(self.put("unknown", 3, approved_at="unknown"), self.scan())
        self.assertIn(self.put("legacy", 4, record_id="custom"), self.scan())

    def test_disallowed_rows_never_set_a_bound_and_subject_and_duplicate_remain_visible(self) -> None:
        self.put("a", 0, hidden=True)
        self.put("b", 1, scope={"kind": "project", "ref": "elsewhere"})
        self.put("c", 2, ttl={"expires_at": "2000-01-01T00:00:00Z"})
        excluded = self.put("d", 3)
        exact = self.put("e", 4, _QUERY)
        weak = self.put("f", 5, _QUERY.replace("318", "311").replace("2246", "2240"))
        stronger = self.put("g", 6, _QUERY.replace("318", "312"))
        holder = self.put("h", 7, "Training starts at noon.", subject="archive")
        skip = {excluded["record_id"], exact["record_id"]}
        for _ in range(2):
            rows = self.scan(subject="archive", derived_from=[excluded["record_id"]])
            self.assertIn(weak, rows)
            self.assertEqual(admission._duplicate_in(rows, {"summary": _QUERY}), exact["record_id"])
            self.assertEqual(admission._subject_holder(rows, "archive", skip=skip), holder["record_id"])
            self.assertEqual(admission._similar_wording(rows, _QUERY, skip=skip)[0], stronger["record_id"])

    @requires_secure_dir_io
    def test_index_refuses_a_directory_replaced_during_enumeration(self) -> None:
        self.put("first", 1)
        store.write_memory_index(self.home)
        index = store.memory_index_path(self.home)
        before = json.loads(index.read_text())
        original = os.scandir

        def swapped(target):
            entries = original(target)
            if isinstance(target, int) and os.path.samestat(os.fstat(target), self.folder.stat()):
                self.folder.rename(self.folder.with_name("previous"))
                self.folder.mkdir()
            return entries

        with patch.object(store.os, "scandir", swapped), self.assertRaises(OSError):
            store.write_memory_index(self.home)
        self.assertEqual(json.loads(index.read_text()), before)

    def test_ascii_grammar_matches_the_full_grammar_and_unicode_remains_available(self) -> None:
        for text in (
            "API switched to PostgreSQL. Billing uses Valkey.",
            "Alice maintains OrderAPI. Replaced foo-bar with src/bar.py",
            "Decided to keep PostgreSQL",
        ):
            with self.subTest(text=text):
                direct = graph.extract_relations_from_text(text)
                with patch.object(graph, "_relation_patterns", graph._unicode_relation_patterns):
                    self.assertEqual(graph.extract_relations_from_text(text), direct)
                self.assertTrue(direct)
        self.assertEqual(graph.extract_relations_from_text("Billing uses 韓國DB"), [("billing", "uses", "韓國db")])
