"""A memory window shares lexical work without sharing decisions or mutable rankings."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import memory_recall_support as support  # noqa: E402
from omh.plugin_bundle.omh.memory_principals import audience_policy_digest  # noqa: E402


class MemoryProjectionTests(unittest.TestCase):
    def test_uniform_full_hits_skip_counting_but_a_partial_match_still_counts(self):
        rows = [{"summary": f"orchid tulip {i}"} for i in range(6)]
        terms = ["orchid", "tulip"]
        docs = support._query_documents(rows, set(terms), set(terms))
        with patch.object(support, "normalized_summary_key", wraps=support.normalized_summary_key) as normalize:
            self.assertEqual(support._store_common_terms(rows, docs, terms, None), frozenset())
            normalize.assert_not_called()
        partial = ["orchid", "lilac"]
        docs = support._query_documents(rows, set(partial), set(partial))
        self.assertEqual(support._store_common_terms(rows, docs, partial, None), {"orchid"})
        self.assertEqual(support._store_common_terms(rows, docs, partial, [True] * 4 + [False] * 2), frozenset())
        rows[0] = {"summary": "orchid tulip tulip"}
        docs = support._query_documents(rows, set(terms), set(terms))
        self.assertEqual(docs[0].fields["summary"]["tulip"], 2)
        self.assertEqual(docs[1].fields["summary"]["tulip"], 1)

    def test_projection_sharing_stays_within_one_selection_and_preserves_each_score_input(self):
        rows = [{"summary": text} for text in (
            "plan now", "plan later", "planning now", "plan", "third choice", "second chance", "alternative",
        )]
        terms = {"plan"}
        docs = support._query_documents(rows, terms, terms)
        self.assertIs(docs[0], docs[1])
        self.assertIs(docs[4], docs[5])
        self.assertNotEqual(docs[4], docs[6])
        self.assertIsNotNone(docs[0].fields)
        self.assertTrue(docs[0].unstemmed)
        self.assertFalse(docs[2].unstemmed)
        self.assertNotEqual(docs[0].length, docs[3].length)
        self.assertIsNone(docs[4].fields)
        fresh = support._query_documents(rows, terms, terms)
        self.assertEqual(docs, fresh)
        self.assertIsNot(docs[0], fresh[0])
        self.assertIsNot(docs[4], fresh[4])
        rows[0]["tags"] = ["plan"]
        tagged = support._query_documents(rows, terms, terms)
        self.assertNotEqual(tagged[0], tagged[1])
        self.assertEqual(tagged[1], docs[1])

    def test_empty_audience_and_absent_audience_remain_distinct(self):
        missing = hashlib.sha256(b"").hexdigest()
        for record in ({}, {"identity": None}, {"identity": {"audience": "invalid"}}):
            self.assertEqual(audience_policy_digest(record), missing)
        self.assertEqual(audience_policy_digest({"identity": {"audience": {}}}), hashlib.sha256(b"{}").hexdigest())
        record = {"identity": {"audience": {"kind": "subject_only"}}}
        before = audience_policy_digest(record)
        record["identity"]["audience"]["kind"] = "explicit_principals"
        self.assertNotEqual(before, audience_policy_digest(record))

    def test_normalization_shares_a_window_budget_and_never_retains_packed_text(self):
        index = support.LiveTerms()
        summary = "  CAFE\u0301  Release  "
        original_budget = index._remaining
        with patch.object(support, "normalized_summary_key", wraps=support.normalized_summary_key) as normalize:
            self.assertEqual(index.summary_key(summary), "café release")
            charged = index._remaining
            self.assertLess(charged, original_budget)
            self.assertEqual(index.summary_key(summary), "café release")
            self.assertEqual(index._remaining, charged)
            self.assertEqual(normalize.call_count, 1)
        index._remaining = 0
        self.assertEqual(index.summary_key("Other"), "other")
        self.assertNotIn("Other", index._summary_keys)
        packed = support.LiveTerms(packed=True)
        self.assertEqual(packed.summary_key(summary), "café release")
        self.assertFalse(packed._summary_keys)

    def test_decoded_rows_share_stemming_only_within_the_current_selection(self):
        index = support.LiveTerms()
        records = [{"summary": f"Deploying components to cluster {i}"} for i in range(24)]
        query = {"deploy"}
        expected = support._query_documents(records, query, query)
        with patch.object(support, "_stem_memory_token", wraps=support._stem_memory_token) as stem:
            self.assertEqual(support._query_documents(records, query, query, index=index), expected)
            self.assertEqual(sum(call.args == ("deploying",) for call in stem.call_args_list), 1)
            stem.reset_mock()
            self.assertEqual(support._query_documents(records, query, query, index=index), expected)
            stem.assert_not_called()
            # New rows in the same window use a fresh selection's bounded memo.
            copies = [dict(record) for record in records]
            self.assertEqual(support._query_documents(copies, query, query, index=index), expected)
            self.assertEqual(sum(call.args == ("deploying",) for call in stem.call_args_list), 1)

    def test_cached_summaries_do_not_hold_a_previous_query_or_lens(self):
        index = support.LiveTerms()
        records = [
            {"summary": f"Service build {i}", "tags": ["blue" if i % 2 else "green"]}
            for i in range(40)
        ]
        records.append({"summary": "  SERVICE  BUILD 1", "tags": ["green"]})
        for query in ("service green", "blue build", "service green"):
            for lane in (0, 1):
                live = [i % 2 == lane for i in range(len(records))]
                self.assertEqual(
                    support._memory_relevance(records, query, live, index_terms=index),
                    support._memory_relevance(records, query, live),
                )
        self.assertTrue(index._summary_keys)

    def test_compact_exclusions_keep_explicit_freshness_notices(self):
        entries = [
            {"record_id": "fresh", "reason": "over_budget", "eligibility_reason": "eligible"},
            {"record_id": "due", "reason": "over_budget", "eligibility_reason": "source_changed"},
        ]
        warnings = support._freshness_warnings([], entries)
        self.assertEqual([(w["record_id"], w["reason_code"]) for w in warnings], [("due", "source_changed")])


class MemoryRankingProjectionTests(unittest.TestCase):
    def test_bulk_ranking_only_collapses_complete_ties(self):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        items = [dict(record_id=str(i), approved_at="2025-01-01T00:00:00Z", score=7) for i in range(15)]
        coverage = {str(i): 3 for i in range(15)}
        with patch.object(support, "_competition_ranks", wraps=support._competition_ranks) as rank:
            support._attach_recall_ranking(items, {}, now=now, coverage=coverage, temporal=True)
            self.assertEqual([len(call.args[0]) for call in rank.call_args_list], [1])
        self.assertTrue(all(item["ranking"]["coverage"] == 3 for item in items))
        for change, field in (({"score": 6}, "relevance_rank"), ({"approved_at": ""}, "recency_rank"),
                              ({"attention_tier": "reference"}, "attention_rank"),
                              ({"admission_mode": "approved_manual"}, "veracity_weight_pct")):
            with self.subTest(field=field):
                varied = [*items[:-1], {**items[-1], **change}]
                support._attach_recall_ranking(varied, {}, now=now, coverage=coverage)
                self.assertNotEqual(varied[0]["ranking"][field], varied[-1]["ranking"][field])
        support._attach_recall_ranking(items, {}, now=now, coverage={**coverage, "14": 2})
        self.assertEqual(items[-1]["ranking"]["relevance_rank"], 15)

    def test_bulk_ties_reuse_scores_without_sharing_mutable_rankings(self):
        items = [dict(record_id=str(i), approved_at="2026-01-01T00:00:00Z", score=3) for i in range(40)]
        with patch.object(support, "_age_tier_at", wraps=support._age_tier_at) as age:
            support._attach_recall_ranking(items, {}, now=datetime(2026, 1, 2, tzinfo=timezone.utc))
            self.assertEqual(age.call_count, 1)
        self.assertEqual(items[0]["ranking"], items[1]["ranking"])
        self.assertEqual({item["ranking"]["recency_rank"] for item in items}, {1})
        items[0]["ranking"]["graph_hop"] = 1
        self.assertNotIn("graph_hop", items[1]["ranking"])
        support._attach_recall_ranking(items, {}, now=datetime(2027, 1, 2, tzinfo=timezone.utc))
        self.assertEqual(items[0]["ranking"]["age_tier"], 2)
        self.assertNotIn("graph_hop", items[0]["ranking"])

    def test_tied_scores_keep_individual_pins_counts_and_tiers(self):
        items = [dict(record_id=str(i), approved_at="2026-01-01T00:00:00Z", score=3) for i in range(12)]
        items[3]["admission_mode"] = "approved_manual"
        items[4]["attention_tier"] = "archive"
        usage = {"1": {"times_recalled": 1}, "2": {"times_recalled": 2}}
        support._attach_recall_ranking(items, usage, pins={"5"}, now=datetime(2026, 1, 2, tzinfo=timezone.utc))
        rows = [i["ranking"] for i in items]
        self.assertEqual(rows[1]["usage_rank"], rows[2]["usage_rank"])
        self.assertEqual([r["times_recalled"] for r in rows[:3]], [0, 1, 2])
        self.assertNotEqual(rows[3]["veracity_weight_pct"], rows[0]["veracity_weight_pct"])
        self.assertNotEqual(rows[4]["attention_rank"], rows[0]["attention_rank"])
        self.assertEqual([i for i, row in enumerate(rows) if row["pinned"]], [5])
