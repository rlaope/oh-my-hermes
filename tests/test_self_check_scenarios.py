"""Negative controls inject faults into the same code used by the installed probes."""
from __future__ import annotations

import json
import os
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from omh.quality import self_check_scenarios as checks  # noqa: E402


def _run(seed=7, trials=3):
    return {row["rule"]: row for row in checks.run_scenarios(seed=seed, trials=trials)}


class SelfCheckScenarioTests(unittest.TestCase):
    def test_real_controls_are_isolated_and_repeatable(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"OMH_HOME": tmp, "HERMES_HOME": tmp}):
                env, state = os.environ.copy(), random.getstate()
                rows = checks.run_scenarios(seed=42, trials=15)
                self.assertEqual(rows, checks.run_scenarios(seed=42, trials=15))
                self.assertEqual([row["rule"] for row in rows], list(checks.SCENARIO_RULES))
                self.assertEqual(len(rows), 8)
                for row in rows:
                    self.assertEqual(row["status"], "passed", row)
                    self.assertEqual(set(row), {"rule", "expected", "actual", "steps", "status"})
                    self.assertTrue(0 < len(row["steps"]) <= 16)
                    for token in [row["rule"], row["expected"], row["actual"], *row["steps"]]:
                        self.assertRegex(token, r"^[a-z0-9-]{1,40}$")
                self.assertEqual(list(Path(tmp).iterdir()), [])
                self.assertEqual(os.environ.copy(), env)
                self.assertEqual(random.getstate(), state)

    def test_bounds_reject_invalid_and_boolean_values(self):
        for seed, trials in [(-1, 1), (2**32, 1), (False, 1), (42, True), (0, 0), (0, 257)]:
            with self.subTest(seed=seed, trials=trials), self.assertRaises(ValueError):
                _run(seed, trials)

    def test_reproduces_normalization_regression_and_keeps_legacy_control(self):
        with patch.object(checks.work_resume, "_effective_surface", side_effect=lambda row: row["source"]):
            rows = _run()
        self.assertEqual(rows["resume-legacy"]["status"], "passed")
        self.assertEqual(rows["resume-normalized"]["status"], "failed")
        self.assertEqual(rows["resume-normalized"]["steps"][-1], "normalize-prior")

    def test_meaningful_isolation_check_detects_an_overbroad_local_fallback(self):
        original = checks.work_resume._effective_surface

        def fail_open(row):
            return "cli" if original(row) == "local" else original(row)

        with patch.object(checks.work_resume, "_effective_surface", side_effect=fail_open):
            rows = _run()
        self.assertEqual(rows["resume-normalized"]["status"], "passed")
        self.assertEqual(rows["resume-isolation"]["actual"], "work-exposed")
        self.assertEqual(rows["resume-isolation"]["steps"][-1], "unknown-caller")

    def test_detects_reoffer_of_confirmed_node_and_broken_loss_limit(self):
        original = checks.dag.offerable

        def repeat(record, derived, now):
            if len(record["nodes"]) == 1:
                return ["left"]
            return original(record, derived, now)

        with patch.object(checks.dag, "offerable", side_effect=repeat):
            rows = _run()
        self.assertEqual(rows["dag-confirmation"]["actual"], "confirmation-lost")
        self.assertEqual(rows["dag-recovery"]["actual"], "unbounded-reoffer")

    def test_missing_handoff_acceptance_is_caught(self):
        with patch.object(checks.dag, "settle", return_value="accepted"):
            self.assertEqual(_run()["dag-confirmation"]["actual"], "missing-check-broken")

    def test_order_variants_shrink_to_a_replayable_failure(self):
        # Only a stored pause loses its pause marker. Neither event alone is a counterexample.
        original = checks.dag.read_run

        def forget_pause(path):
            record = original(path)
            record.pop("paused_at", None)
            return record

        with patch.object(checks.dag, "read_run", side_effect=forget_pause):
            row = _run(trials=16)["dag-order"]
            self.assertEqual(row, _run(trials=16)["dag-order"])
            self.assertEqual(row["status"], "failed")
            self.assertEqual(row["steps"], ["pause", "reload"])
            with tempfile.TemporaryDirectory() as tmp:
                self.assertEqual(checks._play(Path(tmp), row["steps"]), row["actual"])
                for step in row["steps"]:
                    self.assertEqual(checks._play(Path(tmp), [step]), "order-preserved")

    def test_new_seed_exercises_another_order(self):
        self.assertNotEqual(_run(0, 1)["dag-order"]["steps"], _run(1, 1)["dag-order"]["steps"])

    def test_reopening_reviewed_memory_catches_data_loss_after_refresh(self):
        from omh.profiles import setup

        original = setup.write_setup_profile

        def drop_approvals(paths, *args, **kwargs):
            result = original(paths, *args, **kwargs)
            for record in (paths.memory_dir / "records").glob("*.json"):
                record.unlink()
            return result

        with patch.object(setup, "write_setup_profile", side_effect=drop_approvals):
            row = _run()["memory-reopen"]
        self.assertEqual(row["actual"], "approved-changed")
        self.assertEqual(row["status"], "failed")
        self.assertNotIn("lantern", json.dumps(row))

    def test_completed_execution_cannot_substitute_for_a_delivery_receipt(self):
        from omh.maintenance import cron_proof

        with patch.object(cron_proof, "_resolve_delivery_state", return_value="delivered"):
            row = _run()["cron-delivery"]
        self.assertEqual(row["actual"], "delivery-mismatch")
        self.assertEqual(row["steps"], ["complete", "none"])
        with patch.object(cron_proof, "_classify_health_state", return_value="healthy_quiet"):
            row = _run()["cron-delivery"]
        self.assertEqual(row["actual"], "failure-hidden")
        self.assertEqual(row["steps"][-1], "failed")

    def test_unavailable_storage_and_untrusted_responses_are_never_echoed(self):
        with patch.object(checks, "TemporaryDirectory", side_effect=OSError("private/path")):
            rows = _run()
        self.assertEqual({r["status"] for r in rows.values()}, {"unobserved"})
        self.assertNotIn("private", json.dumps(rows))
        with patch.object(checks.work_resume, "read_work_resume", return_value={"status": "private/path"}):
            rows = _run()
        self.assertEqual(rows["resume-normalized"]["actual"], "unexpected-status")
        self.assertNotIn("private", json.dumps(rows))
