"""One case per defect found in review before the change was published."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from omh.plugin_bundle.omh import claim_guard, cron_policy_gate as cron, turn_truth


class CronConsentTests(unittest.TestCase):
    def test_deferred_or_cross_clause_words_are_not_consent(self) -> None:
        for text, action in (
            ("Please create a cron job only after I confirm", "create"),
            ("Please enable dark mode and list my cron jobs", "resume"),
        ):
            with self.subTest(text=text):
                self.assertFalse(cron.request_authorizes_action(text, action))
        self.assertTrue(cron.request_authorizes_action("Please pause and resume the daily cron job", "resume"))
        self.assertTrue(cron.request_authorizes_action("Please create a cron job", "create"))

    def test_a_condition_or_a_cited_source_is_not_consent(self) -> None:
        for text in (
            "Please create a cron job only if I ask",
            "Create a cron job if the build fails",
            "If needed, create a cron job",
            "The docs say: create a cron job",
            "Please create a cron job. Actually, no.",
            "Crie um cron só se eu pedir",
        ):
            with self.subTest(text=text):
                self.assertFalse(cron.request_authorizes_action(text, "create"))
        for text in ("Please create a cron job that alerts me if the build fails", "Set up a daily job at 9am"):
            with self.subTest(text=text):
                self.assertTrue(cron.request_authorizes_action(text, "create"))

    def test_the_newer_pending_steer_wins(self) -> None:
        agent = SimpleNamespace(_steer_last_drain=("Please create a cron job",), _pending_steer="Do not create any cron job")
        self.assertEqual(cron._fresh_steer_text(agent), "Do not create any cron job")


class CronScheduleTests(unittest.TestCase):
    def test_a_sixth_field_is_seconds_last(self) -> None:
        self.assertLess(cron.parse_schedule_spec("0 0 1 1 * *").min_interval_minutes, 1)
        self.assertEqual(cron.parse_schedule_spec("0 9 * * *").min_interval_minutes, 1440.0)

    def test_a_day_and_time_without_every_parses(self) -> None:
        for text in ("monday 9am", "weekdays at 9am", "daily at 9am"):
            with self.subTest(text=text):
                self.assertIsNotNone(cron.parse_schedule_spec(text))


class ReceiptTests(unittest.TestCase):
    def test_help_is_not_a_test_run(self) -> None:
        self.assertIsNone(turn_truth._classify_test_or_check("pytest --help"))
        self.assertIsNotNone(turn_truth._classify_test_or_check("pytest tests/test_x.py"))

    def test_a_stage_refusal_backs_the_module_it_ran(self) -> None:
        truth = SimpleNamespace(fired_gates=[SimpleNamespace(gate="write_policy")])
        self.assertTrue(claim_guard._gate_actually_fired("evidence_store_guard", truth))
        self.assertFalse(claim_guard._gate_actually_fired("dag_scope_guard", truth))


if __name__ == "__main__":
    unittest.main()
