"""Store status and operation counts must refer to the same review snapshot."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _platform_support import requires_secure_dir_io, requires_symlinks

load_local_package()
from memory_recall_fixture import reviewed
from omh.paths import OmhPaths
from omh.plugin_bundle.omh import hermes_memory, memory_store_io
from omh.workflows.memory import build_project_memory_status


class MemoryStatusScalingTests(unittest.TestCase):
    def test_one_review_scan_per_status_and_refresh_on_next_request(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = OmhPaths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            records = paths.memory_dir / "records"
            reviews = paths.memory_dir / "reviews"
            records.mkdir(parents=True)
            reviews.mkdir()
            for index in range(12):
                record, review = reviewed(f"mem_{index}")
                (records / f"mem_{index}.json").write_text(json.dumps(record), encoding="utf-8")
                (reviews / f"review-{index}.json").write_text(json.dumps(review), encoding="utf-8")

            with patch.object(memory_store_io, "read_project_memory_reviews",
                              wraps=memory_store_io.read_project_memory_reviews) as scan:
                counts = build_project_memory_status(paths)["counts"]
                self.assertEqual(counts["eligible_records"], 12)
                self.assertEqual(counts["review_records"], 12)
                self.assertEqual(scan.call_count, 1)
                (reviews / "review-8.json").unlink()
                counts = build_project_memory_status(paths)["counts"]
                self.assertEqual(counts["review_records"], 11)
                self.assertEqual(counts["eligible_records"], 11)
                self.assertEqual(counts["ineligible_records"], 1)
                self.assertEqual(scan.call_count, 2)

    def test_portable_and_native_scans_have_identical_order_and_corruption_handling(self) -> None:
        with TemporaryDirectory() as tmp:
            home = Path(tmp) / ".omh"
            directory = home / "memory" / "records"
            directory.mkdir(parents=True)
            for name, data in (("z.json", "{}"), ("c.json", "[]"), ("a.json", "{"), ("other.txt", "{}")):
                (directory / name).write_text(data, encoding="utf-8")
            (directory / "bad.json").write_bytes(b"\xff")
            (directory / "sub.json").mkdir()
            for use_fd in (False, memory_store_io._CAN_SCAN_AT):
                with patch.object(memory_store_io, "_CAN_SCAN_AT", use_fd):
                    self.assertEqual(
                        memory_store_io.read_memory_record_files(home, directory),
                        [(None, "a.json"), (None, "bad.json"), (None, "c.json"), ({}, "z.json")],
                    )

    @requires_secure_dir_io
    @requires_symlinks
    def test_directory_swap_and_late_leaf_link_cannot_redirect_an_active_scan(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / ".omh"
            directory = home / "memory" / "reviews"
            directory.mkdir(parents=True)
            moved = directory.with_name("moved")
            outside = root / "outside"
            outside.mkdir()
            for name in ("a.json", "b.json", "c.json"):
                (directory / name).write_text('{"id":"inside"}', encoding="utf-8")
                (outside / name).write_text('{"id":"outside"}', encoding="utf-8")
            scan = memory_store_io._iter_memory_json_files(home, directory)
            self.assertEqual(next(scan), ({"id": "inside"}, "a.json"))
            directory.rename(moved)
            directory.symlink_to(outside, target_is_directory=True)
            (moved / "c.json").unlink()
            (moved / "c.json").symlink_to(outside / "c.json")
            self.assertEqual(list(scan), [({"id": "inside"}, "b.json"), (None, "c.json")])
            with self.assertRaises(ValueError):
                memory_store_io.read_project_memory_reviews(home)

    def test_bridge_tokenizes_each_summary_and_hermes_entry_once(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            memory = root / ".hermes" / "memories" / "MEMORY.md"
            memory.parent.mkdir(parents=True)
            entries = ["alpha guide", "beta guide", "beta guide", "pin release"]
            memory.write_text(hermes_memory.HERMES_MEMORY_DELIMITER.join(entries), encoding="utf-8")
            rows = [
                {"record_id": str(index), "summary": text}
                for index, text in enumerate(["beta guide", "alpha beta", "a", "pin release", "zz"])
            ]
            with (
                patch.object(hermes_memory, "read_approved_records", return_value=rows),
                patch.object(hermes_memory, "text_tokens", wraps=hermes_memory.text_tokens) as tokenize,
            ):
                bridge = hermes_memory.build_hermes_memory_bridge(root / ".omh", root / ".hermes")
            self.assertLessEqual(tokenize.call_count, len(entries) + len(rows))
            self.assertEqual(
                [row["nearest_entry_index"] for row in bridge["already_in_hermes"]], [1, 3],
            )
            self.assertEqual(
                [row["nearest_entry_index"] for row in bridge["promotable"]], [0, -1, -1],
            )
