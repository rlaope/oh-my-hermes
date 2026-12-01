"""A query that matches nothing still serves the active tier; duplicates take one slot.

Recall is lexical, so a chat message sharing no token with any record used to
produce an empty pack every such turn while approved active memories sat in
the store. These cases pin when the active-tier fallback fires and, as
importantly, every way it must not -- including a query that met the store
only on words most records hold (`common_terms_only`); and that two records
with one normalized summary never both occupy the pack.
"""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from _local_package import load_local_package

load_local_package()
from memory_recall_fixture import GLOBAL, PROJECT, Json, included_ids, mapping, payload, reviewed, selection, text  # noqa: E402
from omh.plugin_bundle.omh.memory_provider import RecallStatus, _askable_record_ids  # noqa: E402
from omh.plugin_bundle.omh.memory_recall_support import normalized_summary_key  # noqa: E402
from omh.workflows import memory, memory_recall_incident_model  # noqa: E402
from test_memory_prefetch_canonical import SESSION, approve, provider, rendered_ids  # noqa: E402

_NO_MATCH = "quantum ledger reconciliation"
_FALLBACK = {"mode": "active_tier", "reason": "no_query_overlap", "readmitted_count": 2}


def _excluded(result: object) -> dict[str, dict[str, Json]]:
    rows = payload(result)["excluded_records"]  # type: ignore[arg-type]
    assert isinstance(rows, list)
    return {text(mapping(row)["record_id"]): mapping(row) for row in rows}


def _tier(tier: str) -> dict[str, Json]:
    return {"attention": {"tier": tier}}


class ActiveTierFallbackTests(unittest.TestCase):
    def test_no_overlap_readmits_every_active_record_and_says_so(self) -> None:
        pairs = [reviewed("mem-a", summary="Deploys wait for nightly"), reviewed("mem-b", summary="Parser owner is platform")]
        result = selection(pairs, _NO_MATCH)
        self.assertEqual(included_ids(result), ["mem-a", "mem-b"])
        self.assertEqual(payload(result)["query_fallback"], _FALLBACK)
        self.assertEqual(result.exclusion_reason_counts, {})
        self.assertEqual(memory.validate_project_memory_recall_pack(payload(result)), [])

    def test_a_record_that_never_set_a_tier_counts_as_active(self) -> None:
        record, review = reviewed("mem-untiered", summary="Deploys wait for nightly")
        self.assertNotIn("attention", record)
        result = selection([(record, review)], _NO_MATCH)
        self.assertEqual(included_ids(result), ["mem-untiered"])

    def test_reference_and_archive_stay_out_while_active_is_readmitted(self) -> None:
        pairs = [
            reviewed("mem-active", summary="Deploys wait for nightly"),
            reviewed("mem-reference", summary="Parser owner is platform", **_tier("reference")),
            reviewed("mem-archive", summary="Flags removed after two releases", **_tier("archive")),
        ]
        result = selection(pairs, _NO_MATCH)
        self.assertEqual(included_ids(result), ["mem-active"])
        self.assertEqual(payload(result)["query_fallback"], {**_FALLBACK, "readmitted_count": 1})
        excluded = _excluded(result)
        self.assertEqual(excluded["mem-reference"]["reason"], "no_query_overlap")
        self.assertEqual(excluded["mem-archive"]["reason"], "archived_tier")
        archived_query = selection(pairs, _NO_MATCH, include_archived=True)
        self.assertEqual(included_ids(archived_query), ["mem-active"], "archive stays explicit, never a fallback")
        self.assertEqual(_excluded(archived_query)["mem-archive"]["reason"], "no_query_overlap")

    def test_a_reference_only_store_stays_empty_and_named(self) -> None:
        pairs = [reviewed("mem-ref-1", summary="Deploys wait for nightly", **_tier("reference")),
                 reviewed("mem-ref-2", summary="Parser owner is platform", **_tier("reference"))]
        result = selection(pairs, _NO_MATCH)
        self.assertEqual(included_ids(result), [])
        self.assertNotIn("query_fallback", payload(result))
        self.assertEqual(result.exclusion_reason_counts, {"no_query_overlap": 2})

    def test_a_partial_match_never_falls_back(self) -> None:
        pairs = [reviewed("mem-match", summary="Deploys wait for nightly"), reviewed("mem-miss", summary="Parser owner is platform")]
        result = selection(pairs, "nightly quantum")
        self.assertEqual(included_ids(result), ["mem-match"])
        self.assertNotIn("query_fallback", payload(result))
        self.assertEqual(_excluded(result)["mem-miss"]["reason"], "no_query_overlap")

    def test_a_pin_is_a_match_and_blocks_the_fallback(self) -> None:
        pairs = [reviewed("mem-pinned", summary="Deploys wait for nightly"), reviewed("mem-other", summary="Parser owner is platform")]
        result = selection(pairs, _NO_MATCH, pins={"mem-pinned"})
        self.assertEqual(included_ids(result), ["mem-pinned"])
        self.assertNotIn("query_fallback", payload(result))
        self.assertEqual(_excluded(result)["mem-other"]["reason"], "no_query_overlap")

    def test_an_unqueried_pack_carries_no_fallback(self) -> None:
        result = selection([reviewed("mem-a", summary="Deploys wait for nightly")], "")
        self.assertEqual(included_ids(result), ["mem-a"])
        self.assertNotIn("query_fallback", payload(result))

    def test_overlap_only_on_store_common_words_does_not_fall_back(self) -> None:
        # "tally" is in four of six records, so it never matches alone; the
        # query met the store on it and nothing else, and that is not "matched
        # nothing": the pack stays empty and says why for each record.
        pairs = [
            reviewed("mem-t1", summary="Tally list view pages by fifty"),
            reviewed("mem-t2", summary="Tally keeps its data in sqlite"),
            reviewed("mem-t3", summary="Tally ships on fridays"),
            reviewed("mem-t4", summary="Tally exports go to the finance bucket"),
            reviewed("mem-o1", summary="Standups start at nine thirty"),
            reviewed("mem-o2", summary="Lunch is at noon"),
        ]
        result = selection(pairs, "tally quantum")
        self.assertEqual(included_ids(result), [])
        self.assertNotIn("query_fallback", payload(result))
        self.assertEqual(result.exclusion_reason_counts, {"common_terms_only": 4, "no_query_overlap": 2})
        self.assertEqual(_excluded(result)["mem-t1"]["reason"], "common_terms_only")
        self.assertEqual(memory.validate_project_memory_recall_pack(payload(result)), [])
        # The same store still falls back for a query that overlaps nothing.
        unmatched = selection(pairs, _NO_MATCH)
        self.assertEqual(len(included_ids(unmatched)), 6)
        self.assertEqual(payload(unmatched)["query_fallback"], {**_FALLBACK, "readmitted_count": 6})

    def test_a_replaced_subject_value_on_a_common_word_never_blocks_the_fallback(self) -> None:
        # The live records hold "team" only through a "teams" tag: they match
        # on it, but only by stemming, so nothing servable overlaps and the
        # query falls back. The one record that met the query on the common
        # word alone is a replaced subject value, and that never counts.
        pairs = [
            reviewed("mem-l1", summary="Squash merges for every pull request", tags=["teams"]),
            reviewed("mem-l2", summary="Lunch is on fridays", tags=["teams"]),
            reviewed("mem-l3", summary="Docs live in the wiki", tags=["teams"]),
            reviewed("mem-l4", summary="Billing service owners rotate", tags=["teams"]),
            reviewed("mem-old", summary="The team rotates on-call weekly", subject="on-call", approved_at="2026-08-01T00:00:00Z"),
            reviewed("mem-new", summary="On-call moved to pagerduty", subject="on-call", approved_at="2026-09-01T00:00:00Z"),
            reviewed("mem-o1", summary="Standups start at nine thirty"),
        ]
        result = selection(pairs, "team quantum")
        self.assertEqual(sorted(included_ids(result)), ["mem-l1", "mem-l2", "mem-l3", "mem-l4", "mem-new", "mem-o1"])
        self.assertEqual(payload(result)["query_fallback"], {**_FALLBACK, "readmitted_count": 6})
        self.assertEqual(_excluded(result)["mem-old"]["reason"], "superseded_by_subject")

    def test_the_fallback_still_honours_the_budget(self) -> None:
        pairs = [reviewed(f"mem-{index}", summary=f"Distinct fact number {index}") for index in range(3)]
        result = selection(pairs, _NO_MATCH, limit=2)
        self.assertEqual(len(included_ids(result)), 2)
        self.assertEqual(payload(result)["query_fallback"], {**_FALLBACK, "readmitted_count": 3})
        self.assertEqual(result.exclusion_reason_counts, {"over_budget": 1})
        self.assertTrue(payload(result)["truncated"])


class DuplicateSummaryCollapseTests(unittest.TestCase):
    def test_the_newest_approval_keeps_the_slot_and_the_other_names_it(self) -> None:
        pairs = [
            reviewed("mem-old", summary="Release checklist requires tests", approved_at="2026-08-01T00:00:00Z"),
            reviewed("mem-new", summary="  release CHECKLIST requires   tests ", approved_at="2026-09-01T00:00:00Z"),
        ]
        result = selection(pairs)
        self.assertEqual(included_ids(result), ["mem-new"])
        cut = _excluded(result)["mem-old"]
        self.assertEqual((cut["reason"], cut["duplicate_of"]), ("duplicate_record", "mem-new"))
        self.assertEqual(result.exclusion_reason_counts, {"duplicate_record": 1})
        self.assertEqual(memory.validate_project_memory_recall_pack(payload(result)), [])

    def test_an_approval_tie_keeps_the_smaller_record_id(self) -> None:
        same = "Release checklist requires tests"
        result = selection([reviewed("mem-b", summary=same), reviewed("mem-a", summary=same)])
        self.assertEqual(included_ids(result), ["mem-a"])
        self.assertEqual(_excluded(result)["mem-b"]["duplicate_of"], "mem-a")

    def test_a_pinned_duplicate_is_never_the_one_cut(self) -> None:
        same = "Release checklist requires tests"
        pairs = [
            reviewed("mem-old", summary=same, approved_at="2026-08-01T00:00:00Z"),
            reviewed("mem-new", summary=same, approved_at="2026-09-01T00:00:00Z"),
        ]
        result = selection(pairs, pins={"mem-old"})
        self.assertEqual(included_ids(result), ["mem-old"])
        self.assertEqual(_excluded(result)["mem-new"]["duplicate_of"], "mem-old")

    def test_summaries_that_only_look_alike_both_stay(self) -> None:
        pairs = [reviewed("mem-a", summary="Release checklist requires tests"), reviewed("mem-b", summary="Release checklist requires lint")]
        result = selection(pairs)
        self.assertEqual(included_ids(result), ["mem-a", "mem-b"])
        self.assertEqual(result.exclusion_reason_counts, {})

    def test_the_bundle_normalizer_agrees_with_capture(self) -> None:
        for value in ("Release  Checklist\trequires tests", "  Ｃａｆｅ́ ", "", "배포는  금요일"):
            with self.subTest(value=value):
                self.assertEqual(normalized_summary_key(value), memory._normalized_summary_key(value))


_COPIES = (
    ("mem-copy-a", "On 2026-11-27 the team decided release checklists live in the docs folder", "2026-11-25T00:00:00Z"),
    ("mem-copy-b", "The team decided on 2026-11-27: release checklists live in the docs folder", "2026-11-28T00:00:00Z"),
    ("mem-copy-c", "On 2026-11-27, the team decided that release checklists live in the docs folder", "2026-11-26T00:00:00Z"),
)


def _stay_apart(test: unittest.TestCase, left: str, right: str, *, record_type: str = "fact", subject: str = "") -> None:
    extra: dict[str, Json] = {"record_type": record_type, **({"subject": subject} if subject else {})}
    result = selection([reviewed("mem-l", summary=left), reviewed("mem-r", summary=right, **extra)], "release", limit=6)
    test.assertEqual(sorted(included_ids(result)), ["mem-l", "mem-r"])
    test.assertEqual(result.exclusion_reason_counts, {})


class NearDuplicateSummaryCollapseTests(unittest.TestCase):
    def test_three_rewordings_of_one_record_take_one_slot(self) -> None:
        result = selection([reviewed(rid, summary=text_, approved_at=at) for rid, text_, at in _COPIES])
        self.assertEqual(included_ids(result), ["mem-copy-b"])
        for loser in ("mem-copy-a", "mem-copy-c"):
            cut = _excluded(result)[loser]
            self.assertEqual((cut["reason"], cut["duplicate_of"]), ("near_duplicate_record", "mem-copy-b"))
        self.assertEqual(result.exclusion_reason_counts, {"near_duplicate_record": 2})
        self.assertEqual(memory.validate_project_memory_recall_pack(payload(result)), [])

    def test_the_freed_slots_go_to_the_next_records_before_the_budget_cut(self) -> None:
        # The copies rank first (active tier); the others are reference tier,
        # so without the collapse the three copies would fill all three slots.
        others = [
            reviewed(f"mem-other{index}", summary=summary, tags=["release"], attention={"tier": "reference"})
            for index, summary in enumerate(("Release owners rotate weekly", "Release builds run on the nightly runner", "Release tags are signed"), 1)
        ]
        pairs = [reviewed(rid, summary=text_, approved_at=at) for rid, text_, at in _COPIES] + others
        result = selection(pairs, limit=3)
        self.assertEqual(included_ids(result)[0], "mem-copy-b")
        self.assertEqual(len(included_ids(result)), 3)
        self.assertEqual(len([rid for rid in included_ids(result) if rid.startswith("mem-other")]), 2)
        self.assertEqual(result.exclusion_reason_counts, {"near_duplicate_record": 2, "over_budget": 1})
        apart = selection(pairs, limit=3, near_duplicate_collapse=False)
        self.assertEqual(sorted(included_ids(apart)), ["mem-copy-a", "mem-copy-b", "mem-copy-c"])

    def test_a_pinned_copy_keeps_the_slot(self) -> None:
        result = selection([reviewed(rid, summary=text_, approved_at=at) for rid, text_, at in _COPIES], pins={"mem-copy-a"})
        self.assertEqual(included_ids(result), ["mem-copy-a"])
        self.assertEqual(_excluded(result)["mem-copy-b"]["duplicate_of"], "mem-copy-a")

    def test_punctuation_alone_is_a_near_duplicate_not_an_exact_one(self) -> None:
        result = selection([reviewed("mem-a", summary="Release checklist requires tests"), reviewed("mem-b", summary="Release checklist requires tests!")])
        self.assertEqual(included_ids(result), ["mem-a"])
        self.assertEqual(result.exclusion_reason_counts, {"near_duplicate_record": 1})

    def test_a_swapped_key_binding_stays_two_decisions(self) -> None:
        _stay_apart(
            self,
            "In the release notes editor, Enter sends the draft and Shift+Enter adds a new line",
            "In the release notes editor, Ctrl+Enter sends the draft and Enter adds a new line",
        )

    def test_a_changed_number_or_date_stays_two_facts(self) -> None:
        _stay_apart(self, "The release gateway timeout is 30s for every provider call", "The release gateway timeout is 90s for every provider call")
        _stay_apart(self, "Release freeze starts on 2026-12-18 for the holidays", "Release freeze starts on 2026-12-21 for the holidays")
        # A longer restatement adds more than a short edit's words, so only the number tells the two apart.
        said = (
            "The release gateway timeout is 30s for every provider call that the billing, search, checkout, ledger, invoice"
            " and refund services make in production"
        )
        restated = (
            "In production, the release gateway timeout is {} for every single outbound remote provider call that the"
            " billing, search, checkout, ledger, invoice and refund services make"
        )
        _stay_apart(self, said, restated.format("90s"))
        result = selection([reviewed("mem-l", summary=said), reviewed("mem-r", summary=restated.format("30s"))])
        self.assertEqual(result.exclusion_reason_counts, {"near_duplicate_record": 1})

    def test_a_negation_or_a_swapped_role_stays_two_facts(self) -> None:
        _stay_apart(self, "Release builds must run the full test suite first", "Release builds must not run the full test suite first")
        _stay_apart(self, "Release builds can run on fridays", "Release builds can't run on fridays")
        _stay_apart(self, "Release staging runs before production", "Release production runs before staging")
        _stay_apart(self, "Release data migrates from mysql to postgres", "Release data migrates from postgres to mysql")

    def test_one_more_detail_stays_two_facts(self) -> None:
        _stay_apart(self, "Release handoffs cite the branch name", "Release handoffs cite the branch name and the base revision")

    def test_another_scope_type_or_subject_stays_apart(self) -> None:
        same = "Release notes are written in the changelog before tagging"
        reworded = "Before tagging, the release notes are written in the changelog"
        _stay_apart(self, same, reworded, record_type="decision")
        _stay_apart(self, same, reworded, subject="release-notes")
        pairs = [reviewed("mem-l", summary=same), reviewed("mem-r", summary=reworded, scope=GLOBAL)]
        result = selection(pairs, allowed_scopes=[PROJECT, GLOBAL])
        self.assertEqual(sorted(included_ids(result)), ["mem-l", "mem-r"])

    def test_korean_rewording_collapses_and_a_korean_different_fact_stays(self) -> None:
        result = selection(
            [reviewed("mem-ko-a", summary="금요일에는 릴리스 배포를 하지 않는다"), reviewed("mem-ko-b", summary="릴리스 배포를 금요일에는 하지 않는다")],
            "릴리스",
        )
        self.assertEqual(included_ids(result), ["mem-ko-a"])
        self.assertEqual(_excluded(result)["mem-ko-b"]["reason"], "near_duplicate_record")
        for left, right in (
            ("릴리스 배포는 금요일에 한다", "릴리스 배포는 월요일에 한다"),
            ("릴리스 전에 전체 테스트를 반드시 돌린다", "릴리스 전에 전체 테스트를 반드시 돌리지 않는다"),
            ("릴리스 서버 백업 결제", "릴리스 결제 서버 백업"),
        ):
            with self.subTest(left=left):
                pairs = [reviewed("mem-l", summary=left), reviewed("mem-r", summary=right)]
                self.assertEqual(sorted(included_ids(selection(pairs, "릴리스"))), ["mem-l", "mem-r"])

    def test_the_reason_reads_like_a_duplicate_everywhere_it_is_consumed(self) -> None:
        result = selection([reviewed(rid, summary=text_, approved_at=at) for rid, text_, at in _COPIES])
        # Not askable, like `duplicate_record`: the reminder asks about the record kept.
        self.assertEqual(_askable_record_ids(result.pack), {"mem-copy-b"})
        stage = memory_recall_incident_model.diagnose_synthetic_recall_stage("near_duplicate_record")
        self.assertEqual(stage["stage"], memory_recall_incident_model.diagnose_synthetic_recall_stage("duplicate_record")["stage"])


class HermesOrderFallbackTests(unittest.TestCase):
    def test_a_greeting_selects_the_approved_active_record_and_shows_nothing(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".hermes").mkdir()
            record = approve(root, "OMH uses deterministic token recall for memory packs")
            live = provider(root)
            live.on_turn_start(1, "hello there")
            pack = live.prefetch("hello there")
            # The fallback still selects it; the live pack withholds it and names it nowhere.
            self.assertEqual(pack, "")
            self.assertIsNone(live.recall_status())
            receipt = live.latest_prefetch_receipt()
            assert isinstance(receipt, dict)
            self.assertEqual(receipt["selection"]["query_fallback"], {**_FALLBACK, "readmitted_count": 1})
            self.assertEqual(receipt["rendering"]["indexed_records"], [record["record_id"]])

    def test_a_greeting_still_serves_the_record_captured_in_this_session(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".hermes").mkdir()
            record = approve(root, "OMH uses deterministic token recall for memory packs",
                             source_ref=f"hermes-session:{SESSION}")
            live = provider(root, session_id=SESSION)
            live.on_turn_start(1, "hello there")
            pack = live.prefetch("hello there")
            self.assertIn(record["summary"], pack)
            self.assertEqual(rendered_ids(pack), [record["record_id"]])
            self.assertEqual(live.recall_status(), RecallStatus(provider_label="OMH", count=1))
            receipt = live.latest_prefetch_receipt()
            assert isinstance(receipt, dict)
            self.assertEqual(receipt["selection"]["query_fallback"], {**_FALLBACK, "readmitted_count": 1})
            self.assertEqual(receipt["rendering"]["indexed_records"], [])


if __name__ == "__main__":
    unittest.main()
