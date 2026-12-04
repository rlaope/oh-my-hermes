"""The per-turn state readers read back only as far as the answer needs.

`read_omh_status` projected at most `limit` runs and still parsed the whole
runtime journal, and the executor-progress projection kept one row per log and
still parsed both logs whole. Both costs grew with state that every run and
every turn adds to, so a turn's read cost grew with history.

These tests pin the bounded read itself: the newest valid progress row comes
from the tail of the file, a journal read parses only the wanted runs' rows, and
both answer exactly what a full scan answers.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import runtime_reader  # noqa: E402


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(f"{json.dumps(row, sort_keys=True)}\n" for row in rows), encoding="utf-8"
    )


def _progress_event(binding_id: str, instance_id: str, index: int) -> dict[str, object]:
    return {
        "schema_version": runtime_reader.EXECUTOR_PROGRESS_EVENT_SCHEMA_VERSION,
        "binding_id": binding_id,
        "instance_id": instance_id,
        "event_type": "progress_observed",
        "executor_profile": "codex",
        "summary": f"synthetic event {index}",
        "transition_fingerprint": f"fp-{index:08d}",
        "claim_boundary": "metadata only; not result or completion evidence",
        "observed_at": f"2026-12-03T00:00:{index % 60:02d}+00:00",
    }


def _filler_row(index: int) -> dict[str, object]:
    """A row that is not a valid progress event for any binding."""
    return {"schema_version": "other/v1", "scale": "filler", "index": index}


class ReversedJsonlLinesTests(unittest.TestCase):
    def test_yields_every_line_newest_first(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.jsonl"
            path.write_bytes(b"a\nbb\nccc\n")
            self.assertEqual(
                list(runtime_reader._iter_jsonl_lines_reversed(path)),
                [b"", b"ccc", b"bb", b"a"],
            )

    def test_order_survives_tiny_chunks_that_split_every_line(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.jsonl"
            path.write_bytes(b"a\nbb\nccc\n")
            for chunk_size in (1, 2, 3, 4, 5, 7):
                with self.subTest(chunk_size=chunk_size):
                    self.assertEqual(
                        list(runtime_reader._iter_jsonl_lines_reversed(path, chunk_size=chunk_size)),
                        [b"", b"ccc", b"bb", b"a"],
                    )

    def test_missing_file_yields_nothing(self) -> None:
        with TemporaryDirectory() as tmp:
            self.assertEqual(
                list(runtime_reader._iter_jsonl_lines_reversed(Path(tmp) / "absent.jsonl")),
                [],
            )


class LastValidProgressRowTests(unittest.TestCase):
    def test_reads_only_the_tail_of_a_large_log(self) -> None:
        binding_id = "run:run-a:codex"
        instance_id = "inst-a"
        rows: list[dict[str, object]] = [_filler_row(index) for index in range(20_000)]
        rows.append(_progress_event(binding_id, instance_id, 20_000))
        read_bytes = {"total": 0}

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.jsonl"
            _write_jsonl(path, rows)
            size = path.stat().st_size
            real_open = io.open

            def counting_open(*args: object, **kwargs: object):
                handle = real_open(*args, **kwargs)
                original_read = handle.read

                def read(size_argument: int = -1) -> bytes:
                    data = original_read(size_argument)
                    read_bytes["total"] += len(data)
                    return data

                handle.read = read  # type: ignore[method-assign]
                return handle

            with patch.object(io, "open", side_effect=counting_open):
                row = runtime_reader._last_valid_jsonl_row(
                    path,
                    runtime_reader._valid_progress_event,
                    binding_id,
                    instance_id,
                    canonical=runtime_reader.canonical_progress_record,
                )

        self.assertEqual(row, _progress_event(binding_id, instance_id, 20_000))
        # The answer sits in the final line, so one chunk is the whole read.
        self.assertLessEqual(read_bytes["total"], 65_536)
        self.assertLess(read_bytes["total"], size)

    def test_matches_full_scan_when_the_tail_is_invalid(self) -> None:
        binding_id = "run:run-a:codex"
        instance_id = "inst-a"
        rows: list[dict[str, object]] = [
            _progress_event(binding_id, instance_id, index) for index in range(50)
        ]
        rows.extend(_filler_row(index) for index in range(50, 400))

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.jsonl"
            _write_jsonl(path, rows)
            expected = [
                event
                for event in runtime_reader._read_jsonl(path)
                if runtime_reader._valid_progress_event(event, binding_id, instance_id)
            ][-1]
            row = runtime_reader._last_valid_jsonl_row(
                path,
                runtime_reader._valid_progress_event,
                binding_id,
                instance_id,
                canonical=runtime_reader.canonical_progress_record,
            )

        self.assertEqual(row, expected)

    def test_absent_log_reads_as_empty(self) -> None:
        with TemporaryDirectory() as tmp:
            row = runtime_reader._last_valid_jsonl_row(
                Path(tmp) / "absent.jsonl",
                runtime_reader._valid_progress_event,
                "run:run-a:codex",
                "inst-a",
                canonical=runtime_reader.canonical_progress_record,
            )
        self.assertEqual(row, {})


class JournalForRunsTests(unittest.TestCase):
    def _journal(self, rows: list[dict[str, object]]) -> Path:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "events.jsonl"
        _write_jsonl(path, rows)
        return path

    def test_groups_exactly_what_a_full_scan_groups_for_the_wanted_runs(self) -> None:
        rows: list[dict[str, object]] = []
        for index in range(300):
            rows.append(
                {
                    "schema_version": runtime_reader.OBSERVATION_EVENT_SCHEMA_VERSION,
                    "run_id": f"run-{index % 40:03d}",
                    "event_id": f"event-{index}",
                    "event": "runtime_start",
                    "status": "observed",
                }
            )
        # A run id that contains another wanted id as a substring: the byte
        # filter passes it, and the grouping has to be what rejects it.
        rows.append({"schema_version": runtime_reader.OBSERVATION_EVENT_SCHEMA_VERSION, "run_id": "run-001-extra"})
        rows.append({"schema_version": "other/v1", "run_id": "run-002"})
        rows.append({"schema_version": runtime_reader.OBSERVATION_EVENT_SCHEMA_VERSION, "run_id": ""})

        path = self._journal(rows)
        wanted = {"run-001", "run-002", "run-003"}
        full = runtime_reader._group_rows_by_run_id(runtime_reader._read_jsonl(path))
        filtered = runtime_reader._group_rows_by_run_id(
            runtime_reader._read_jsonl_for_runs(path, wanted)
        )
        # `run-001-extra` rides through the byte filter; `read_omh_status`
        # only ever looks up the ids it selected, so the wanted groups are
        # what has to match a full scan.
        self.assertEqual(
            {run_id: filtered[run_id] for run_id in wanted if run_id in filtered},
            {run_id: full[run_id] for run_id in wanted if run_id in full},
        )
        self.assertIn("run-001-extra", filtered)

    def test_keeps_file_order(self) -> None:
        rows = [
            {"schema_version": runtime_reader.OBSERVATION_EVENT_SCHEMA_VERSION, "run_id": "run-a", "event_id": f"e{index}"}
            for index in range(10)
        ]
        path = self._journal(rows)
        self.assertEqual(
            [row["event_id"] for row in runtime_reader._read_jsonl_for_runs(path, {"run-a"})],
            [f"e{index}" for index in range(10)],
        )

    def test_empty_wanted_set_reads_nothing(self) -> None:
        rows = [{"schema_version": runtime_reader.OBSERVATION_EVENT_SCHEMA_VERSION, "run_id": "run-a"}]
        path = self._journal(rows)
        self.assertEqual(runtime_reader._read_jsonl_for_runs(path, set()), [])

    def test_escaped_run_id_falls_back_to_the_full_scan(self) -> None:
        rows = [{"schema_version": runtime_reader.OBSERVATION_EVENT_SCHEMA_VERSION, "run_id": "run-a"}]
        path = self._journal(rows)
        self.assertIsNone(runtime_reader._run_id_needles({"run-a", 'run"b'}))
        self.assertEqual(
            runtime_reader._read_jsonl_for_runs(path, {"run-a", 'run"b'}),
            runtime_reader._read_jsonl(path),
        )

    def test_plain_run_ids_keep_the_filter(self) -> None:
        needles = runtime_reader._run_id_needles({"run-a", "run-b"})
        self.assertIsNotNone(needles)
        self.assertEqual(sorted(needles or []), ["run-a", "run-b"])

    def test_missing_file_reads_as_empty(self) -> None:
        with TemporaryDirectory() as tmp:
            self.assertEqual(runtime_reader._read_jsonl_for_runs(Path(tmp) / "absent.jsonl", {"run-a"}), [])

    def test_undecodable_row_is_skipped_not_raised(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.jsonl"
            path.write_bytes(
                b'{"schema_version":"x","run_id":"run-a"}\n\xff\xfe broken\n'
                b'{"schema_version":"x","run_id":"run-a","event_id":"second"}\n'
            )
            self.assertEqual(
                [row.get("event_id") for row in runtime_reader._read_jsonl_for_runs(path, {"run-a"})],
                [None, "second"],
            )

    def test_chunk_boundary_does_not_split_a_row(self) -> None:
        rows = [
            {"schema_version": runtime_reader.OBSERVATION_EVENT_SCHEMA_VERSION, "run_id": "run-a", "event_id": f"e{index}"}
            for index in range(200)
        ]
        path = self._journal(rows)
        expected = runtime_reader._read_jsonl(path)
        with patch.object(runtime_reader, "_JSONL_SCAN_CHUNK_BYTES", 97):
            self.assertEqual(runtime_reader._read_jsonl_for_runs(path, {"run-a"}), expected)


if __name__ == "__main__":
    unittest.main()
