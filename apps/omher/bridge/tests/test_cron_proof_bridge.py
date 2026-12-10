"""Bridge unit tests for `automations.proof` (`cron_proof_rows`, `op_automations_proof`) and monitor `_watch_names`."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402


def _sample_proof() -> dict:
    return {
        "schema_version": "omh_cron_proof/v1",
        "state": "ok",
        "generated_at": "2026-12-09T06:00:00Z",
        "truncated": False,
        "proof_boundary": {
            "read_only": True,
            "local_ledger_only": True,
            "missing_row_meaning": "no_recorded_execution",
            "execution_separate_from_delivery": True,
        },
        "counts": {
            "profiles": 1,
            "jobs": 1,
            "healthy_quiet": 0,
            "retrying_transient": 0,
            "needs_action": 1,
            "paused": 0,
            "never_ran": 0,
            "unreadable": 0,
            "open_incidents": 1,
            "pending_deliveries": 2,
        },
        "profiles": [
            {
                "profile": "default",
                "state": "ok",
                "error": "",
                "deliveries_present": True,
                "deliveries_queue": {"pending": 2, "delivering": 0, "failed": 0, "unknown": 0},
                "jobs": [
                    {
                        "id": "job_1",
                        "name": "pr-watch\x00",
                        "enabled": True,
                        "schedule": "every 5m",
                        "deliver": "bot-chat:default",
                        "monitor_script": "pr_watch_demo.py",
                        "health_state": "needs_action",
                        "execution_state": "completed",
                        "delivery_state": "pending",
                        "last_status": "ok",
                        "last_run_at": "2026-12-09T05:55:00Z",
                        "next_run_at": "2026-12-09T06:00:00Z",
                        "failure_streak": 0,
                        "last_error": "",
                        "last_delivery_error": "",
                        "paused_at": "",
                        "paused_reason": "",
                        "retry_pending": None,
                        "monitor_signal": {"kind": "error", "reason": "rate_limited", "silent_green": True},
                        "executions": [{"id": "ex1", "status": "ok", "handoff_pending": True}],
                        "incidents": [{"id": "inc1", "state": "open", "failure_type": "permanent", "error": "bad\x07"}],
                    }
                ],
            }
        ],
    }


class CronProofRowsTests(unittest.TestCase):
    def test_valid_payload_is_kept_and_cleaned(self) -> None:
        raw = json.dumps(_sample_proof())
        parsed = ob.cron_proof_rows(raw)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["schema_version"], "omh_cron_proof/v1")
        self.assertEqual(parsed["counts"]["pending_deliveries"], 2)
        job = parsed["profiles"][0]["jobs"][0]
        self.assertEqual(job["name"], "pr-watch")
        self.assertEqual(job["monitor_signal"], {"kind": "error", "reason": "rate_limited", "silent_green": True})
        self.assertEqual(job["incidents"][0]["error"], "bad")

    def test_invalid_or_oversized_payload_returns_none(self) -> None:
        self.assertIsNone(ob.cron_proof_rows(None))
        self.assertIsNone(ob.cron_proof_rows("not json"))
        self.assertIsNone(ob.cron_proof_rows(json.dumps({"schema_version": "other/v1"})))
        self.assertIsNone(ob.cron_proof_rows("x" * (ob.OMH_READ_OUTPUT_MAX + 1)))


class OpAutomationsProofTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.bridge = ob.Bridge(token="test", hermes_home=Path(self._tmp.name))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_missing_omh_returns_missing(self) -> None:
        with mock.patch.object(ob, "omh_path", return_value=None):
            res = asyncio.run(self.bridge.op_automations_proof({"ignored": "x"}))
        self.assertEqual(res, {"omh": "missing", "proof": None})

    def test_valid_omh_read_returns_ok(self) -> None:
        raw = json.dumps(_sample_proof())
        with mock.patch.object(ob, "omh_path", return_value="/usr/local/bin/omh"), \
             mock.patch.object(ob, "run_omh_read", return_value=raw) as run_mock:
            res = asyncio.run(self.bridge.op_automations_proof({"bot": "evil"}))
        run_mock.assert_called_once_with("/usr/local/bin/omh", self.bridge.home, "cron_proof")
        self.assertEqual(res["omh"], "ok")
        self.assertEqual(res["proof"]["schema_version"], "omh_cron_proof/v1")

    def test_bad_or_empty_omh_read_returns_unavailable(self) -> None:
        with mock.patch.object(ob, "omh_path", return_value="/usr/local/bin/omh"), \
             mock.patch.object(ob, "run_omh_read", return_value=None):
            res = asyncio.run(self.bridge.op_automations_proof({}))
        self.assertEqual(res, {"omh": "unavailable", "proof": None})

    def test_watch_names_includes_monitor_watches(self) -> None:
        self.bridge._bot_chat_jobs["kami"] = [
            ("kami", "pr-watch", True),
            ("kami", "plain-cron", False),
            ("other", "other-watch", True),
        ]
        self.assertEqual(self.bridge._watch_names("kami"), {"pr-watch"})


if __name__ == "__main__":
    unittest.main()
