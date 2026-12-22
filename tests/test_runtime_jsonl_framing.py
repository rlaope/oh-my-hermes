"""Physical record boundaries for runtime JSONL, including retained tails."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from omh.codex_progress import summarize_codex_jsonl_text
from omh.plugin_bundle.omh import (
    jev_ask_store,
    memory_provider,
    memory_session_digest,
    messenger_gate,
    pr_delivery,
    runtime_reader,
)
from omh.plugin_bundle.omh.tools import probe_tool
from omh.workflows import _memory_lifecycle_scan, _memory_migration_scan, research_receipt_check

LABEL = "a\u0085b\u2028c\u2029d"


def _line(**fields: str) -> str:
    return json.dumps({"label": LABEL, **fields}, ensure_ascii=False)


class RuntimeJsonlFramingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(TemporaryDirectory()))

    def test_invalid_utf8_is_local_to_one_journal_row(self) -> None:
        path = self.home / "events.jsonl"
        rows = [{"run_id": "café", "index": i} for i in range(2)]
        first, last = (json.dumps(row, ensure_ascii=False).encode() for row in rows)
        path.write_bytes(first + b'\r{"broken":"\xff"}\r\n' + last)
        self.assertEqual(runtime_reader._read_jsonl(path), rows)
        self.assertEqual(runtime_reader._read_jsonl_for_runs(path, {"café"}), rows)

    def test_runtime_readers_recover_after_bad_rows(self) -> None:
        path = self.home / "runtime" / "plugin_host_observations.jsonl"
        path.parent.mkdir()
        line = _line(schema_version="omh_plugin_host_observation/v1")
        path.write_bytes(f"bad\r{line}\r\n[]\n".encode())
        for reader in (runtime_reader._read_jsonl, runtime_reader._read_hud_jsonl):
            with self.subTest(reader=reader.__name__):
                self.assertEqual(reader(path), [json.loads(line)])
        self.assertEqual(probe_tool._latest_plugin_observation(self.home), json.loads(line))

    def test_probe_skips_rows_json_refuses_beyond_syntax(self) -> None:
        # A 5000-digit number raises a ValueError that is not a JSONDecodeError, and deep nesting raises
        # RecursionError; either one is a bad row to skip, like `bad`, not the end of the probe.
        path = self.home / "runtime" / "plugin_host_observations.jsonl"
        path.parent.mkdir()
        line = _line(schema_version="omh_plugin_host_observation/v1")
        path.write_text("\n".join((line, "1" * 5000, "[" * 200_000 + "]" * 200_000, "")), encoding="utf-8")
        self.assertEqual(probe_tool._latest_plugin_observation(self.home), json.loads(line))

    def test_memory_journal(self) -> None:
        path = self.home / "write_journal.jsonl"
        line = _line(schema_version="journal/v1")
        path.write_bytes(f"\r\n{line}\r".encode())
        with self.subTest("retention"):
            self.assertEqual(memory_provider._metadata_journal_lines(path), [line])
        with self.subTest("digest"):
            self.assertEqual(memory_session_digest._journal_entries(path), [json.loads(line)])
        with self.subTest("lifecycle"):
            _, errors, preserved = _memory_lifecycle_scan.journal_findings(self.home, "other", 1)
            self.assertEqual(errors, [])
            self.assertEqual(len(preserved), 1)
        with self.subTest("migration counts the real blank row"):
            rows = []
            _memory_migration_scan._append_journal(rows, path, "provider_write_journal")
            self.assertEqual([row["classification"] for row in rows], ["corrupt", "v1"])

    def test_skip_tail_and_trim(self) -> None:
        path = messenger_gate.skip_log_path(self.home)
        path.parent.mkdir()
        path.write_bytes(f'{{}}\r{_line()}\r\n'.encode())
        with patch.multiple(messenger_gate, SKIP_LOG_LIMIT=2, SKIP_LOG_TRIM_BYTES=0):
            with self.subTest("read"):
                self.assertEqual(messenger_gate.read_skips(self.home), [{}, {"label": LABEL}])
            self.assertTrue(messenger_gate.append_skip(self.home, {"new": True}))
            self.assertEqual(path.read_bytes(), f'{_line()}\n{{"new": true}}\n'.encode())

    def test_pr_tail_counts_blank_rows_and_excludes_final_terminator(self) -> None:
        profile = self.home / "profile"
        path = pr_delivery.opened_prs_path(self.home, profile)
        path.parent.mkdir(parents=True)
        schema = pr_delivery.OPENED_PR_SCHEMA_VERSION
        line = _line(schema_version=schema)
        path.write_bytes(f'{line}\n{line}\r \r\n'.encode())
        with patch.object(pr_delivery, "MAX_OPENED_RECORDS", 2):
            self.assertEqual(pr_delivery._opened_rows(self.home, profile), [json.loads(line)])
        self.assertEqual(pr_delivery._jsonl_rows(path, schema, 2, 4096), [json.loads(line)])

    def test_blocked_trim_keeps_whitespace_and_unterminated_last_row(self) -> None:
        path = self.home / "blocked.jsonl"
        with patch.multiple(pr_delivery, BLOCKED_TRIM_AT=2, MAX_BLOCKED_RECORDS=2):
            for ending in ("", "\n"):
                with self.subTest(ending=ending):
                    tail = f"  \n{_line()}{ending}"
                    path.write_bytes(f"old\n{tail}".encode())
                    pr_delivery._trim_blocked(path)
                    self.assertEqual(path.read_text(encoding="utf-8"), tail)

    def test_jev_ledger(self) -> None:
        path = jev_ask_store.ledger_path(self.home)
        path.parent.mkdir(parents=True)
        line = _line(schema_version=jev_ask_store.LEDGER_SCHEMA_VERSION)
        path.write_bytes(f"{{bad\r{line}\n".encode())
        self.assertEqual(jev_ask_store.read_ledger_records(self.home), [json.loads(line)])

    def test_receipts(self) -> None:
        path = research_receipt_check.receipt_path(self.home, "session")
        path.parent.mkdir(parents=True)
        receipt = {"kind": research_receipt_check.KIND_FETCHED, "url_key": "key"}
        line = _line(schema_version=research_receipt_check.RECEIPT_SCHEMA_VERSION, **receipt)
        path.write_bytes(f"bad\r{line}\n".encode())
        self.assertEqual(research_receipt_check.read_session_receipts(self.home, "session"), [receipt])

    def test_progress_counts_only_the_malformed_record(self) -> None:
        for ending in ("\n", "\r\n", "\r"):
            with self.subTest(ending=ending):
                event = _line(role="assistant", content="Targeted tests passed.")
                result = summarize_codex_jsonl_text(ending.join(["bad", event, ""]))
                self.assertEqual(result["event_count"], 2)
                self.assertEqual(result["malformed_event_count"], 1)
                self.assertEqual(result["status"], "completed_or_passed_observed")
