"""Large index publication keeps canonical bytes and a single visibility point."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _platform_support import requires_symlinks

load_local_package()
from omh.plugin_bundle.omh import memory_store_io as store


class MemoryIndexPublicationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve() / ".omh"
        self.index = store.memory_index_path(self.home)

    def test_large_index_encodes_in_batches_and_is_visible_only_at_replace(self) -> None:
        data = store.memory_index_payload_unlocked(self.home, updated_at="now")
        data["record_files"] = [f'records/記憶 "{i:05d}".json' for i in range(16000)]
        data["review_files"] = ["reviews/\\line\nbreak.json"]
        expected = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode()
        store.atomic_write_json(self.index, {})
        previous = self.index.read_bytes()
        sizes = []
        chunks = store._index_json_chunks

        def observe(payload):
            for chunk in chunks(payload):
                sizes.append(len(chunk))
                yield chunk
                self.assertEqual(self.index.read_bytes(), previous)

        with patch.object(store, "_index_json_chunks", observe):
            store.atomic_write_json(self.index, data)
        self.assertLess(max(sizes), len(expected) // 2)
        self.assertLess(len(sizes), 100)
        self.assertEqual(self.index.read_bytes(), expected)
        if os.name == "posix":
            self.assertEqual(self.index.stat().st_mode & 0o777, 0o600)

    def test_late_encoding_failure_keeps_the_old_index_and_removes_staging_file(self) -> None:
        data = store.memory_index_payload_unlocked(self.home, updated_at="now")
        store.atomic_write_json(self.index, data)
        previous = self.index.read_bytes()
        data["record_files"] = ["records/example.json"] * 16000 + [object()]
        with self.assertRaises(TypeError):
            store.atomic_write_json(self.index, data)
        self.assertEqual(self.index.read_bytes(), previous)
        self.assertEqual(list(self.index.parent.glob(".index.json.*.tmp")), [])

    def test_sorted_inventory_preserves_names_and_host_suffix_rules(self) -> None:
        directory = store.memory_records_dir(self.home)
        directory.mkdir(parents=True)
        names = ["z.json", ".a.json", "B.json", "大.json", "mixed.JSON", "no.txt"]
        for name in names:
            (directory / name).touch()
        (directory / "folder.json").mkdir()
        expected = sorted("records/" + name for name in names if os.path.normcase(name).endswith(".json"))
        for anchored in {False, store._CAN_SCAN_AT}:
            with self.subTest(anchored=anchored), patch.object(store, "_CAN_SCAN_AT", anchored):
                self.assertEqual(store._index_files(self.home, directory), expected)

    @requires_symlinks
    def test_inventory_excludes_symlinks_even_to_regular_files_in_the_store(self) -> None:
        directory = store.memory_records_dir(self.home)
        directory.mkdir(parents=True)
        (directory / "row.json").touch()
        (directory / "alias.json").symlink_to(directory / "row.json")
        self.assertEqual(store._index_files(self.home, directory), ["records/row.json"])
