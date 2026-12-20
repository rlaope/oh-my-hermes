"""Technical acronym recall stays separate from indexing arbitrary paths."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()
from omh.paths import OmhPaths
from omh.plugin_bundle.omh import memory_recall_support
from omh.plugin_bundle.omh.memory_records import prepare_prefetch_records, read_record_store_snapshot
from omh.plugin_bundle.omh.memory_recall_support import (
    _memory_relevance,
    _memory_token_list,
    _query_documents,
    memory_summary_terms,
)
from omh.workflows.memory_evaluation import _seed_retrieval_store
from omh.workflows.memory_retrieval_fixtures import FIXTURE_CLOCK, FIXTURE_PROJECT_IDENTITY, _case, _record


class AcronymRecallTests(unittest.TestCase):
    def test_skip_scanning_plain_text_and_queries_without_an_acronym_candidate(self):
        with patch.object(memory_recall_support, "_named_acronyms") as scan:
            _memory_relevance([{"summary": "CI deployment rule"}], "CI")
            _memory_relevance([{"summary": "Read docs/CI/CD.md"}], "배포 방법 deployment")
            scan.assert_not_called()

    def test_specific_acronym_breaks_a_tie_with_a_newer_generic_memory(self):
        for summary, other, query in (
            ("CI/CD 배포 정책은 승인 필수.", "배포는 자동화한다.", "CI에서 어떻게 배포해?"),
            ("ETL/ELT jobs run nightly.", "Jobs use a scheduler.", "ETL jobs"),
            ("フィルタはCSV/TSV形式に対応", "形式の例", "CSV の形式"),
            ("JSON/XML 文件保留九十天", "文件已更新", "XML 文件"),
        ):
            with self.subTest(query=query), TemporaryDirectory() as tmp:
                paths = OmhPaths(Path(tmp) / ".omh", Path(tmp) / "hermes")
                records = (
                    _record("mem_target", summary, approved_at="2030-12-11T08:00:00Z"),
                    _record("mem_other", other, approved_at="2030-12-12T08:00:00Z"),
                )
                _seed_retrieval_store(paths, _case("acronym", "qualified query", records=records))
                snapshot = read_record_store_snapshot((paths.omh_home,))
                pack = prepare_prefetch_records(
                    snapshot, query, allowed_scopes=[{"kind": "project", "ref": FIXTURE_PROJECT_IDENTITY}],
                    session_id="test", now=FIXTURE_CLOCK, query_fallback=False, limit=1,
                ).selection.pack
                [winner] = pack["included_records"]
                self.assertEqual(winner["record_id"], "mem_target")

    def test_both_halves_match_as_content_without_altering_length_or_capture(self):
        text = "Check CI/CD."
        self.assertEqual(memory_summary_terms(text), frozenset({"check", "ci/cd"}))
        [doc] = _query_documents([{"summary": text}], {"ci", "cd"}, {"ci", "cd"})
        self.assertEqual(doc.length, len(_memory_token_list(text)))
        self.assertTrue(doc.unstemmed)
        self.assertEqual(doc.fields["summary"], {"ci": 1, "cd": 1})
        result = _memory_relevance([{"summary": text}], "CI CD")
        self.assertEqual(result.coverage, [4])

    def test_paths_identifiers_and_lowercase_pairs_stay_opaque(self):
        values = (
            "src/CI/CD", "/CI/CD/jobs", "./CI/CD", "CI/CD.txt", r"C:\CI/CD\logs",
            "https://example.test/?file=CI/CD", "ENV_CI/CD", "CI/CD-runner", "CI/CD2",
            "CI/CD/QA", "ci/cd", "CI/cd", "ÉCI/CD", "ABCDEF/CI", "ON/CI", "OK/CI",
            "env~CI/CD", "https://example.test/?CI/CD", "CI/CD?build", "CI/CD:latest",
        )
        result = _memory_relevance([{"summary": text} for text in values], "CI")
        self.assertEqual(result.scores, [0] * len(values))

    def test_acronyms_in_prose_can_be_delimited_by_quotes_or_punctuation(self):
        values = ('"CI/CD"', "CI/CD: review", "(CI/CD)", "CI/CD, then", "「CI/CD」", "测试CI/CD。")
        result = _memory_relevance([{"summary": text} for text in values], "CI")
        self.assertEqual(result.coverage, [2] * len(values))

    def test_literal_compound_query_and_tags_do_not_expand(self):
        self.assertEqual(_memory_relevance([{"summary": "CI build"}], "CI/CD").coverage, [0])
        self.assertEqual(_memory_relevance([{"summary": "Unknown", "tags": ["CI/CD"]}], "CI").coverage, [0])
        self.assertEqual(_memory_relevance([{"summary": "CI/CD deploy"}], "CI/CD").coverage, [2])
