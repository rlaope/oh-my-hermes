"""Date-qualified retrieval and non-destructive aging in the common selector."""
from __future__ import annotations

from datetime import datetime, timezone
import unittest

from _local_package import load_local_package

load_local_package()
from memory_recall_fixture import included_ids, reviewed, selection  # noqa: E402


_CLOCK = datetime(2027, 1, 1, 13, tzinfo=timezone.utc)


class CalendarRecallTests(unittest.TestCase):
    def test_approval_window_uses_instants_and_crosses_the_year_boundary(self):
        records = [
            reviewed("outside", summary="Deploy 배포 uses green.", approved_at="2027-01-01T00:00:00Z"),
            reviewed("inside", summary="Deploy 배포 uses blue.", approved_at="2027-01-01T07:30:00+09:00"),
            reviewed("unknown", summary="Deploy 배포 uses red.", approved_at="not-a-time"),
        ]
        for query in ("Deploy approved last month", "지난달 승인한 배포", "지난 달에 승인된 배포", "Deploy approved yesterday"):
            with self.subTest(query=query):
                result = selection(records, query, now=_CLOCK)
                self.assertEqual(included_ids(result), ["inside"])
                self.assertEqual(result.exclusion_reason_counts, {"outside_approval_period": 2})
        self.assertEqual(included_ids(selection(records, "Deploy approved today", now=_CLOCK)), ["outside"])

    def test_time_filter_never_recovers_a_superseded_fact_or_drops_a_pin(self):
        records = [
            reviewed("previous", summary="Deploy branch was beta.", subject="branch", approved_at="2026-12-04T18:00:00Z"),
            reviewed("now", summary="Deploy branch is main.", subject="branch", approved_at="2027-01-01T01:00:00Z"),
        ]
        result = selection(records, "deploy approved last month", now=_CLOCK)
        self.assertEqual(included_ids(result), [])
        self.assertEqual(result.exclusion_reason_counts, {"superseded_by_subject": 1, "outside_approval_period": 1})
        pinned = selection(records, "deploy approved last month", pins={"now", "previous"}, now=_CLOCK)
        self.assertEqual(included_ids(pinned), ["now"])

    def test_ambiguous_or_negated_dates_leave_the_existing_ladder_alone(self):
        records = [
            reviewed("a", summary="Release branch is green.", approved_at="2027-01-01T00:00:00Z"),
            reviewed("b", summary="Release version is blue.", approved_at="2026-12-31T00:00:00Z"),
        ]
        for query in ("release not approved yesterday", "release approved yesterday and today",
                      "release wasn't approved yesterday", "release isn’t approved yesterday",
                      "release approved yesterday unless new", "if approved yesterday release",
                      "어제 승인한 release 아니면", "만약 어제 승인한 release 라면",
                      "release approved yesterday and older", "release approved last month or earlier",
                      "어제 승인한 release 말고", "어제 승인한 release 빼고",
                      "release approved last month or this month", "release from last month",
                      "release approved yesterday?", "지난달 승인한 release 말고 오늘 승인한 release"):
            with self.subTest(query=query):
                expected = ["b"] if query.endswith("?") else ["a", "b"]
                self.assertCountEqual(included_ids(selection(records, query, now=_CLOCK)), expected)
        self.assertCountEqual(included_ids(selection(records, "release approved yesterday",
                                                       now=_CLOCK, query_intent="default")), ["a", "b"])

    def test_old_usage_does_not_lock_out_a_recently_used_peer(self):
        records = [reviewed("a", summary="Release from archive A."), reviewed("b", summary="Release from archive B.")]
        usage = {"a": {"times_recalled": 100, "last_recalled_at": "2025-01-01T00:00:00Z"},
                 "b": {"times_recalled": 1, "last_recalled_at": "2026-12-31T00:00:00Z"}}
        result = selection(records, "release", usage=usage, now=_CLOCK)
        self.assertEqual(included_ids(result), ["b", "a"])
        self.assertEqual(result.pack["included_records"][1]["ranking"]["times_recalled"], 100)
        for timestamp in (None, "bad-stamp", "2026-12-31T14:00:00Z"):
            usage["a"]["last_recalled_at"] = timestamp
            self.assertEqual(included_ids(selection(records, "release", usage=usage, now=_CLOCK)), ["a", "b"])
