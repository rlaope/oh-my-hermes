"""Reviewed memory orders instants consistently across timestamp spellings."""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()
from omh.paths import OmhPaths
from omh.plugin_bundle.omh.memory_recall_support import _competition_ranks, _earliest_deadline, newest_record
from omh.plugin_bundle.omh.memory_records import prepare_prefetch_records, read_record_store_snapshot
from omh.workflows.memory_evaluation import _seed_retrieval_store
from omh.workflows.memory_retrieval_fixtures import FIXTURE_CLOCK, FIXTURE_PROJECT_IDENTITY, _case, _record


_EARLY = "2030-12-11T08:00:00+09:00"
_LATE = "2030-12-11T01:00:00Z"


class RecallChronologyTests(unittest.TestCase):
    def _prefetch(self, *records, pins=()):
        tmp = Path(self.enterContext(TemporaryDirectory()))
        paths = OmhPaths(tmp / ".omh", tmp / "hermes")
        _seed_retrieval_store(paths, _case("chronology", "deploy", records=records, pins=pins))
        snapshot = read_record_store_snapshot((paths.omh_home,))
        return prepare_prefetch_records(
            snapshot, "deploy branch", session_id="test", now=FIXTURE_CLOCK,
            allowed_scopes=[{"kind": "project", "ref": FIXTURE_PROJECT_IDENTITY}],
        ).selection.pack

    def test_subject_follows_the_latest_instant_even_across_midnight_and_fractions(self):
        for old, current in ((_EARLY, _LATE), (_LATE, "2030-12-11T01:00:00.542Z")):
            with self.subTest(current=current):
                pack = self._prefetch(
                    _record("mem_old", "Deploy branch is release.", approved_at=old, subject="branch"),
                    _record("mem_current", "Deploy branch is main.", approved_at=current, subject="branch"),
                )
                [winner] = pack["included_records"]
                self.assertEqual(winner["record_id"], "mem_current")
                self.assertEqual(winner["approved_at"], current)
                [other] = pack["excluded_records"]
                self.assertEqual((other["reason"], other["superseded_by"]), ("superseded_by_subject", "mem_current"))

    def test_stale_newer_subject_does_not_resurrect_a_wrong_value(self):
        pack = self._prefetch(
            _record("mem_old", "Deploy branch is release.", approved_at=_EARLY, subject="branch"),
            _record("mem_current", "Deploy branch is main.", approved_at=_LATE,
                    subject="branch", review_due_at="2030-12-22T03:00:00Z"),
        )
        self.assertEqual(pack["included_records"], [])
        self.assertEqual(
            {row["record_id"]: row["reason"] for row in pack["excluded_records"]},
            {"mem_old": "superseded_by_subject", "mem_current": "stale_review_required"},
        )

    def test_duplicate_choice_respects_pins_then_time(self):
        records = (
            _record("mem_old", "Deploy branch is main.", approved_at=_EARLY),
            _record("mem_current", "Deploy branch is main.", approved_at=_LATE),
        )
        for pins, expected in (((), "mem_current"), (("mem_old",), "mem_old")):
            with self.subTest(pins=pins):
                pack = self._prefetch(*records, pins=pins)
                [kept] = pack["included_records"]
                [cut] = pack["excluded_records"]
                self.assertEqual(kept["record_id"], expected)
                self.assertEqual((cut["reason"], cut["duplicate_of"]), ("duplicate_record", expected))

    def test_same_instant_has_one_recency_rank_and_a_stable_subject_winner(self):
        first = _record("mem_a", "Deploy branch is green.", approved_at="2030-12-11T01:00:00")
        second = _record("mem_b", "Deploy branch is blue.", approved_at="2030-12-11T10:00:00+09:00")
        older = _record("mem_c", "Deploy branch is gold.", approved_at=_EARLY)
        pack = self._prefetch(older, first, second)
        self.assertEqual(
            [(row["record_id"], row["ranking"]["recency_rank"]) for row in pack["included_records"]],
            [("mem_a", 1), ("mem_b", 1), ("mem_c", 3)],
        )
        self.assertIs(newest_record([second, first]), first)

    def test_competition_ranking_reads_each_key_once_and_preserves_id_order_in_ties(self):
        calls = []

        def key(row):
            calls.append(row["record_id"])
            return row["score"]

        rows = [{"record_id": rid, "score": score} for rid, score in (("c", 1), ("b", 4), ("a", 4))]
        self.assertEqual(list(_competition_ranks(rows, key).items()), [("a", 1), ("b", 1), ("c", 3)])
        self.assertCountEqual(calls, ["a", "b", "c"])

    def test_bad_approved_at_cannot_outvote_a_known_instant_or_crash_ranking(self):
        known = _record("mem_known", "Deploy branch is main.", approved_at=_LATE)
        for text in ("", "not-a-date", "9999-12-31T23:00:00-02:00"):
            with self.subTest(text=text):
                malformed = _record("mem_bad", "Deploy branch is release.", approved_at=text)
                self.assertIs(newest_record([malformed, known]), known)
                pack = self._prefetch(known, malformed)
                self.assertEqual(pack["included_records"][0]["record_id"], "mem_known")

    def test_naive_review_deadline_matches_utc_eligibility_on_non_utc_hosts(self):
        if hasattr(time, "tzset"):
            self.addCleanup(time.tzset)
            self.enterContext(patch.dict(os.environ, {"TZ": "KST-9"}))
            time.tzset()
        soon = "2031-01-02T04:00:00"
        earlier = "2031-01-02T03:30:00Z"
        pack = self._prefetch(_record("mem_deploy", "Deploy branch is main.", approved_at=_LATE, review_due_at=soon))
        [record] = pack["included_records"]
        self.assertEqual(record["eligibility_reason"], "eligible")
        self.assertEqual(record["staleness"]["reason"], "review_due_soon")
        self.assertEqual(_earliest_deadline(soon, earlier), earlier)
