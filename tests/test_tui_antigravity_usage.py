"""Offline checks for the foreground visit. Never run agy or use a real login."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from omh.tui import antigravity_usage as usage
from test_tui_antigravity import recording


PIN = str(Path.cwd() / "pinned cli" / ("agy.exe" if os.name == "nt" else "agy"))
# Same native envelope and windows as omher/bridge/tests/test_usage_ocx_agy.py.
GROUPS = [
    {"name": "Gemini Models", "buckets": [
        {"window": "weekly", "remaining_fraction": 0.82, "reset_time": "2026-12-12T22:26:13Z"},
        {"window": "5h", "remaining_fraction": 0.05, "reset_time": "2026-12-08T02:54:55Z"},
    ]},
    {"name": "Claude and GPT models", "buckets": [
        {"window": "weekly", "remaining_fraction": 1, "reset_time": "1970-01-01T00:00:00Z"},
    ]},
]
SUCCESS = {"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": GROUPS}}}


class QuotaTests(unittest.TestCase):
    def setUp(self):
        self.spawn = self.enterContext(patch("subprocess.Popen"))
        self.timer = self.enterContext(patch("threading.Timer"))
        self.enterContext(patch("time.time", return_value=1796695000.0))
        self.enterContext(patch("os.environ", {
            "HOME": "/fixture", "PATH": "/different/bin", "HERMES_HOME": "private",
            "GOOGLE_API_KEY": "private", "SSH_AUTH_SOCK": "private", "AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "true",
        }))
        self.child = self.spawn.return_value
        self.child.wait.return_value = 0
        self.child.stdout.read.return_value = json.dumps(SUCCESS).encode()

    def test_named_or_invalid_account_never_queries_main(self):
        for account in ("work", "", "MAIN", "main ", "main\nprivate"):
            with self.subTest(account=account):
                text = usage.quota(account, PIN)
                self.assertIn("not available", text)
                self.assertNotIn("agy usage", text)
                self.assertNotIn("private", text)
                if account == "work":
                    self.assertIn("work", text)
        self.spawn.assert_not_called()

    def test_missing_pin_never_looks_up_another_binary(self):
        for pin in ("", "agy", "./agy", None, PIN + "\x00other"):
            with self.subTest(pin=pin):
                self.assertIn("not available", usage.quota("main", pin))
        self.spawn.assert_not_called()

    def test_one_pinned_native_read_and_only_quota_windows(self):
        text = usage.quota("main", PIN)
        self.spawn.assert_called_once_with(
            [PIN, "usage", "--json"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={"HOME": "/fixture", "PATH": "/different/bin", "AGY_CLI_DISABLE_AUTO_UPDATE": "true"},
        )
        self.assertEqual(text.splitlines(), [
            "Account quota (main · agy usage)",
            "Gemini Models · 5 hours: 95% used · resets 2026-12-08 02:54 UTC",
            "Gemini Models · Weekly: 18% used · resets 2026-12-12 22:26 UTC",
            "Claude and GPT models · Weekly: 0% used",
        ])

    def test_untrusted_labels_and_error_text_are_never_shown(self):
        payload = {"data": {"groups": [{"name": "private\x1b[2J", "buckets": [
            {"id": "private", "window": "5hr", "remainingPercent": 65.5, "resetAt": 1797114373000},
            {"name": "private", "window": "week", "used_percent": 97, "resets_at": 1796695000},
            {"window": "private", "usedPercent": 99},
        ]}]}, "message": "private"}
        self.child.stdout.read.return_value = json.dumps(payload).encode()
        text = usage.quota("main", PIN)
        self.assertIn("Group 1 · 5 hours: 34.5% used · resets 2026-12-12 22:26 UTC", text)
        self.assertIn("Weekly: stale", text)
        self.assertNotIn("97%", text)
        self.assertNotIn("private", text)
        self.assertNotIn("\x1b", text)

    def test_invalid_reset_hour_is_not_reported_as_tomorrows_midnight(self):
        payload = {"groups": [{"buckets": [
            {"window": "5h", "usedPercent": 25, "reset_time": "2026-12-31T24:00:00Z"},
            {"window": "weekly", "usedPercent": 50, "reset_time": "2027-01-01T00:00:00Z"},
        ]}]}
        self.child.stdout.read.return_value = json.dumps(payload).encode()
        rows = usage.quota("main", PIN).splitlines()
        self.assertIn("Group 1 · Weekly: 50% used · resets 2027-01-01 00:00 UTC", rows)
        self.assertIn("Group 1 · 5 hours: 25% used", rows)

    def test_flat_payload_and_missing_reset(self):
        payload = {"groups": [{"buckets": [
            {"window": "five_hour", "remaining_percent": 0}, {"window": "7d", "usedPercent": 12.5},
        ]}]}
        self.child.stdout.read.return_value = json.dumps(payload).encode()
        text = usage.quota("main", PIN)
        self.assertIn("5 hours: 100% used", text)
        self.assertIn("Weekly: 12.5% used", text)

    def test_bad_responses_do_not_disclose_output_or_imply_zero_usage(self):
        malformed = [{"window": "5h", "remaining_fraction": value}
                     for value in (None, True, -1, 2, "private", float("nan"), float("inf"), 10**400)]
        for value in (None, [], {"status": "FAILURE", "groups": GROUPS, "message": "private"},
                      {"command": {"name": "other", "data": {"groups": GROUPS}}},
                      {"error": "private", "groups": GROUPS}, {"groups": [None, {"buckets": malformed}]},
                      {"groups": "private"}, b"private", b"\xff", b"[" * 3000):
            with self.subTest(value=type(value)):
                self.child.stdout.read.return_value = value if isinstance(value, bytes) else json.dumps(value).encode()
                self.assertEqual(usage.quota("main", PIN), "Account quota (main · agy usage): not available.")

    def test_nonzero_exit_and_launch_error_neither_retry_nor_echo_diagnostics(self):
        self.child.wait.return_value = 1
        self.assertEqual(usage.quota("main", PIN), "Account quota (main · agy usage): not available.")
        self.spawn.side_effect = OSError("private")
        self.assertEqual(usage.quota("main", PIN), "Account quota (main · agy usage): not available.")
        self.assertEqual(self.spawn.call_count, 2)

    def test_oversize_valid_json_is_rejected_at_the_pipe(self):
        self.child.stdout.read.return_value = json.dumps(SUCCESS).encode().ljust(512 * 1024 + 1)
        self.assertIn("not available", usage.quota("main", PIN))
        self.child.stdout.read.assert_called_once_with(512 * 1024 + 1)
        self.child.kill.assert_called_once()
        self.child.wait.assert_called_once()

    def test_timeout_discards_even_valid_partial_output(self):
        def late_read(size):
            seconds, expire = self.timer.call_args.args
            self.assertTrue(0 < seconds <= 10)
            expire()
            return json.dumps(SUCCESS).encode()

        self.child.stdout.read.side_effect = late_read
        self.assertIn("timed out", usage.quota("main", PIN))
        self.timer.return_value.start.assert_called_once()
        self.child.kill.assert_called_once()
        self.child.wait.assert_called_once()
        self.spawn.assert_called_once()

    def test_limit_notice_instead_of_flooding_the_transcript(self):
        self.child.stdout.read.return_value = json.dumps({"groups": GROUPS * 100}).encode()
        text = usage.quota("main", PIN)
        self.assertIn("95% used", text)
        self.assertIn("more windows", text)
        self.assertLessEqual(len(text.splitlines()), 18)


class StatsTests(unittest.TestCase):
    def test_recorded_prompt_results_not_context_or_quota(self):
        stats = usage.Stats()
        for name in ("1-plain", "2-resume", "5-stop"):
            stats.start()
            stats.finish(recording(name)[-1]["result"], stopped=False)
        # Native totals include cache reads here, but not an additional charge for thought tokens.
        self.assertEqual(stats.report().splitlines(), [
            "This visit: 3 turns · 2 completed · 1 interrupted · 0 failed",
            "ACP tokens: 79,153 total · 54,667 input · 353 output · 24,133 cache read · 0 cache write · 296 thought",
        ])

    def test_count_only_open_turns_and_keep_each_visit_local(self):
        stats = usage.Stats()
        result = recording("3-allow-once")[-1]["result"]
        stats.finish(result, False)
        self.assertIn("0 turns", stats.report())
        self.assertIn("not reported", stats.report())
        stats.start()
        stats.start()
        self.assertIn("1 turn ·", stats.report())
        self.assertIn("1 running", stats.report())
        stats.finish(result, False)
        stats.finish(result, False)
        self.assertNotIn("running", stats.report())
        self.assertIn("1 completed", stats.report())
        self.assertIn("52,881 total", stats.report())
        self.assertNotIn("26,497", stats.report())  # usage_update.used, not this turn's total
        self.assertIn("0 turns", usage.Stats().report())

    def test_refusal_failure_and_user_stop_are_distinct(self):
        stats = usage.Stats()
        for result in ({}, {"stopReason": "refusal", "message": "private"}):
            stats.start()
            stats.finish(result, stopped=False)
        stats.start()
        stats.finish({"stopReason": "end_turn", "usage": {"totalTokens": 15}}, stopped=True)
        self.assertEqual(stats.report().splitlines(), [
            "This visit: 3 turns · 0 completed · 1 interrupted · 2 failed",
            "ACP tokens: 15 total (1/3 turns)",
        ])

    def test_missing_or_invalid_counts_are_not_zero_and_partial_totals_are_labeled(self):
        stats = usage.Stats()
        stats.start()
        stats.finish({"stopReason": "end_turn", "usage": {"totalTokens": False, "inputTokens": -2,
                      "outputTokens": "private", "cachedReadTokens": 1.5, "thoughtTokens": 10**100,
                      "used": 999, "size": 1024}}, False)
        self.assertIn("ACP tokens: not reported", stats.report())
        stats.start()
        stats.finish({"stopReason": "end_turn", "usage": {"inputTokens": 12, "outputTokens": 0}}, False)
        stats.start()
        stats.finish({"stopReason": "cancelled", "usage": {"inputTokens": 4}}, False)
        self.assertEqual(stats.report().splitlines()[-1], "ACP tokens: 16 input (2/3 turns) · 0 output (1/3 turns)")

    def test_reporting_never_starts_a_quota_read(self):
        with patch("subprocess.Popen") as spawn:
            stats = usage.Stats()
            stats.start()
            stats.finish({"stopReason": "end_turn", "usage": ["private"]}, False)
            self.assertIn("not reported", stats.report())
            spawn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
