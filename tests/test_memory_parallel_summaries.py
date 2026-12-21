"""Named lookups should not fill the pack with peers that share a label."""
from __future__ import annotations

import unittest

from memory_recall_fixture import GLOBAL, PROJECT, included_ids, reviewed, selection
from omh.plugin_bundle.omh.memory_recall_support import _memory_relevance


class ParallelSummaryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fleet = [
            reviewed(name, summary=f"Shuttle {name} leaves from gate {i}.")
            for i, name in enumerate(("Kepler", "Orion", "Pioneer", "Voyager"))
        ]
        self.other = [reviewed(f"note-{i}", summary=f"Editorial review item {i}") for i in range(5)]
        self.store = self.fleet + self.other

    def test_named_subset_and_reordering(self) -> None:
        actual = selection(self.store, "Which gate does the Orion shuttle leave from?")
        self.assertEqual(included_ids(actual), ["Orion"])
        self.assertEqual(actual.exclusion_reason_counts, {"common_terms_only": 3, "no_query_overlap": 5})
        self.assertEqual(set(included_ids(selection(self.store, "Which gates do shuttle Orion and Voyager leave from?"))), {"Orion", "Voyager"})

    def test_unseen_name_between_two_anchors_never_replaces_the_name(self) -> None:
        result = selection(self.store, "Which gate does shuttle Cassini leave from?")
        self.assertEqual(included_ids(result), [])
        self.assertNotIn("query_fallback", result.pack)
        # Without two anchors a broad question may still be useful.
        self.assertEqual(len(included_ids(selection(self.store, "Which shuttle uses a gate?"))), 4)

    def test_broad_and_comparative_queries_keep_peers(self) -> None:
        for query in (
            "Every shuttle gate including Pioneer", "Any shuttle that leaves from the same gate as Pioneer?",
            "Shuttle Pioneer compared with the rest", "List shuttle gates except Pioneer",
            "List shuttle gates such as Orion.", "Shuttle Orion and its peers leave from which gates?",
            "What gates do shuttles leave from, starting with Orion?", "List shuttle gates, for example Orion.",
            "Which gate does shuttle Orion share with its peers?",
        ):
            with self.subTest(query=query):
                self.assertEqual(len(included_ids(selection(self.store, query))), 4)

    def test_korean_single_and_comparison_queries(self) -> None:
        branches = [
            reviewed(name, summary=f"도서관 {name} 운영 시간은 {i}시입니다.")
            for i, name in enumerate(("중앙", "북부", "남부", "동부"), 9)
        ]
        store = branches + self.other
        self.assertEqual(included_ids(selection(store, "중앙 도서관 운영 시간 알려줘.")), ["중앙"])
        for query in (
            "중앙 도서관 운영 시간을 기준으로 주변 도서관 운영 시간도 비교해서 알려줘.",
            "도서관 중앙 운영 시간과 인근 지점 운영 시간 알려줘.",
            "도서관 중앙 포함 도서관 운영 시간 전부 알려줘.",
        ):
            with self.subTest(query=query):
                self.assertEqual(len(included_ids(selection(store, query))), 4)

    def test_scopes_pins_tags_and_conflicts(self) -> None:
        query = "Which gate does shuttle Orion leave from?"
        alternatives = [
            reviewed("second", summary="Shuttle Orion leaves from gate 44."),
            reviewed("tagged", summary="Shuttle Comet leaves from gate 38.", tags=["gate"]),
            reviewed("foreign", summary="Shuttle Cosmos leaves from gate 22.", scope=GLOBAL),
        ]
        extra = [reviewed(f"staff-{i}", summary=f"Staff travel policy {i}") for i in range(3)]
        actual = selection(self.store + alternatives + extra, query, pins={"Voyager"}, allowed_scopes=[PROJECT, GLOBAL])
        self.assertEqual(set(included_ids(actual)), {"Orion", "second", "tagged", "Voyager", "foreign"})

    def test_distinct_live_alternatives_required(self) -> None:
        rows = [row for row, _ in self.store]
        query = "Which gate does shuttle Orion leave from?"
        relevance = _memory_relevance(rows, query, [True, True, False, False, *([True] * 5)])
        self.assertFalse(any(relevance.common_only))
        self.assertEqual(len(included_ids(selection(self.fleet[:2] + self.other, query))), 2)

    def test_unequal_text_and_tag_terms_cannot_share_scores(self) -> None:
        docs = [
            {"summary": "Running", "tags": []},
            {"summary": "run", "tags": []},
            {"summary": "run " + "extra " * 30, "tags": []},
            {"summary": "run", "tags": ["run"]},
        ]
        result = _memory_relevance(docs, "run")
        self.assertEqual(result.unstemmed, [False, True, True, True])
        self.assertEqual(result.scores[0], result.scores[1])
        self.assertGreater(result.scores[1], result.scores[2])
        self.assertGreater(result.scores[3], result.scores[1])
