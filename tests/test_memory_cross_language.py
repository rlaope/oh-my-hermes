"""Conservative, whole-phrase recall when the user switches language."""
from __future__ import annotations

import unittest

from _local_package import load_local_package

load_local_package()
from memory_recall_fixture import NOW, PROJECT, Pair, reviewed
from omh.plugin_bundle.omh.memory_records import RecordStoreSnapshot, prepare_prefetch_records
from omh.plugin_bundle.omh.memory_recall_support import LiveTerms, _memory_relevance, memory_summary_terms


def recall(pairs: list[Pair], query: str, *, fallback: bool = False) -> list[str]:
    snapshot = RecordStoreSnapshot(
        records=tuple(record for record, _ in pairs),
        reviews={str(review["review_id"]): review for _, review in pairs},
        operation_states={}, usage={}, pins=frozenset(), home_digests=(),
    )
    selected = prepare_prefetch_records(
        snapshot, query, allowed_scopes=[PROJECT], now=NOW,
        query_fallback=fallback, index_fallback=fallback, session_id="test",
    )
    return [entry["record_id"] for entry in selected.section.rendered]


class BilingualTopicRecallTests(unittest.TestCase):
    def test_switching_language_finds_the_exact_technical_phrase_in_both_surfaces(self) -> None:
        for query, summary in (
            ("Where are the database backups?", "데이터베이스 백업은 프랑크푸르트에 보관한다."),
            ("게이트웨이 타임아웃은 얼마야?", "The gateway timeout is thirty seconds."),
            ("Deployment rollback", "배포 롤백에는 승인이 필요하다."),
            ("캐시 무효화는 어떻게 해?", "Cache invalidation uses a versioned namespace."),
            ("What is our server log retention policy?", "서버 로그 보존 정책은 삼십 일이다."),
            ("저장소 브랜치 보호", "Repository branch protection requires two approvals."),
        ):
            pairs = [reviewed("other", summary="The build queue is empty."), reviewed("target", summary=summary)]
            for fallback in (False, True):
                with self.subTest(query=query, fallback=fallback):
                    self.assertEqual(recall(pairs, query, fallback=fallback), ["target"])

    def test_qualifiers_partial_words_and_negation_do_not_create_translated_matches(self) -> None:
        one = reviewed("one", summary="데이터베이스 백업은 동부 리전에 보관한다.")
        for query in ("backup", "backup plan", "no database backup", "database or backup", "test database backup",
                      "database backup 2023", "production database backup", "folder/database backup", "database_backup"):
            with self.subTest(query=query):
                self.assertEqual(recall([one], query), [])
        for summary in ("데이터베이스 백업기록", "데이터베이스 백업은 하지 않는다.", "데이터베이스 오류 후 백업했다."):
            with self.subTest(summary=summary):
                self.assertEqual(recall([reviewed("other", summary=summary)], "database backup"), [])
        for summary in ("No database backups are stored.", "src/database backup.md", "Database backup-api is noisy.",
                        "Database backups aren't enabled.", "Database backup isn’t configured."):
            with self.subTest(summary=summary):
                self.assertEqual(recall([reviewed("other", summary=summary)], "데이터베이스 백업"), [])

    def test_direct_lexical_matches_take_priority_and_ambiguity_stays_unanswered(self) -> None:
        ko = reviewed("ko", summary="데이터베이스 백업은 프랑크푸르트에 있다.")
        second = reviewed("second", summary="데이터베이스 백업은 더블린에 있다.")
        en = reviewed("en", summary="The database backups are in Dublin.")
        self.assertEqual(recall([en, ko], "database backups"), ["en"])
        self.assertEqual(recall([ko, second], "database backups"), [])
        self.assertEqual(recall([ko, second], "database backups", fallback=True), [])

    def test_no_match_can_cross_the_review_scope_or_subject_boundary(self) -> None:
        foreign = reviewed("denied", summary="데이터베이스 백업은 브뤼셀에 있다.", scope={"kind": "project", "ref": "other"})
        expired = reviewed("expired", summary="데이터베이스 백업은 더블린에 있다.", revalidation={"deadline": "2000-01-01T00:00:00Z"})
        old = reviewed("old", subject="store", summary="데이터베이스 백업은 프랑크푸르트에 있다.")
        new = reviewed("new", subject="store", summary="모든 데이터는 서울에 둔다.", approved_at="2026-09-05T00:00:00Z")
        broken, review = reviewed("lost", summary="데이터베이스 백업은 마드리드에 있다.")
        review["payload_digest"] = "0" * 64
        self.assertEqual(recall([foreign, expired, old, new, (broken, review)], "database backup"), [])
        self.assertEqual(recall([foreign, expired, old, (broken, review)], "database backup"), ["old"])

    def test_only_summary_text_can_supply_the_compound_and_capture_terms_stay_literal(self) -> None:
        self.assertEqual(_memory_relevance([{"summary": "가이드", "tags": ["서버", "로그"]}], "server logs").scores, [0])
        self.assertNotIn("server", memory_summary_terms("서버 로그"))
        self.assertNotIn("백업", memory_summary_terms("database backup"))

    def test_common_only_overlap_and_accent_folded_literal_still_outrank_aliases(self) -> None:
        translated = {"summary": "데이터베이스 백업은 서울에 있다."}
        common = [{"summary": f"Database index number {n}."} for n in range(5)]
        result = _memory_relevance([translated, *common], "database backup")
        self.assertTrue(any(result.common_only))
        self.assertEqual(result.scores[0], 0)
        accented = _memory_relevance([translated, {"summary": "Databáse backup"}], "database backup")
        self.assertEqual(accented.scores[0], 0)
        self.assertGreater(accented.scores[1], 0)

    def test_warmed_live_terms_do_not_reuse_a_query_or_an_earlier_liveness_decision(self) -> None:
        records = [{"summary": "서버 로그는 서울에 보관한다."}, {"summary": "알림은 오후 세 시다."}]
        index = LiveTerms()
        for query, live, expected in (
            ("unrelated words", [True, True], False), ("server logs", [True, True], True),
            ("server logs", [False, True], False), ("server logs", [True, True], True),
        ):
            result = _memory_relevance(records, query, live, index_terms=index)
            self.assertEqual(result, _memory_relevance(records, query, live))
            self.assertEqual(bool(result.scores[0]), expected)
