from __future__ import annotations

import unittest

from omh.tui.places_initiatives import project_initiatives
from omh.tui.places_store import ExecutionRecord, IncidentRecord, SignalsProjection, WatchSignalRecord


class CronTitlesInitiativesTests(unittest.TestCase):
    def test_cron_cards_are_titled_by_job_name_and_time_not_job_id(self) -> None:
        incidents = tuple(
            IncidentRecord(
                id=f"inc-{n}", job_id="287ccfaf17ea", error_sig=f"sig-{n}", state="detected",
                failure_type="agent", first_seen_at=at, last_seen_at=at, error="HTTP 429\ndetail",
            )
            for n, at in ((1, 1_750_000_100.0), (2, 1_750_086_500.0))
        )
        signals = SignalsProjection(
            incidents=incidents,
            executions=(ExecutionRecord(execution_id="e1", job_id="3607d5fd94e4", status="failed", source="cron",
                                        started_at=1_750_000_100.0, ended_at=None, error="boom"),),
            watches=(WatchSignalRecord(id="w", job_id="287ccfaf17ea", job_name="Mail monitor",
                                       health="healthy", summary=""),),
        )
        titles = [card.title for card in project_initiatives(signals, connection_epoch="e1")]
        self.assertEqual(len(set(titles)), 3)
        self.assertEqual(sum(t.startswith("Mail monitor · ") and t.endswith(" · HTTP 429") for t in titles), 2)
        self.assertEqual(sum(t.startswith("Unnamed cron job · ") for t in titles), 1)
        self.assertFalse([t for t in titles if "287ccfaf17ea" in t or "3607d5fd94e4" in t])


if __name__ == "__main__":
    unittest.main()
