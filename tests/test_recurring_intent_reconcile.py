from __future__ import annotations

import json
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from _cli_harness import run_cli
from _local_package import load_local_package

load_local_package()
from omh.maintenance.cron_proof import cron_proof_payload
from omh.system.paths import OmhPaths
from omh.workflows import recurring_intent_reconcile
from omh.workflows.recurring_intent_reconcile import reconcile_recurring_intents
from omh.workflows.recurring_intents import (
    activate_recurring_intent,
    bind_recurring_intent_cron,
    build_recurring_intent,
    revise_recurring_intent,
    show_recurring_intent,
    unbind_recurring_intent_cron,
    update_recurring_intent,
    write_recurring_intent,
)
from tests.test_cron_proof import _create_executions_db, _write_jobs


class RecurringIntentReconcileTests(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(self.enterContext(TemporaryDirectory()))
        self.paths = OmhPaths(root / ".omh", root / ".hermes")
        self.home = self.paths.hermes_home
        _write_jobs(self.home, [{"id": "watch", "enabled": False}])
        monitor = self.home / "cron" / "output" / "watch" / "monitor_last_output.txt"
        monitor.parent.mkdir(parents=True)
        monitor.write_text("error reason=not_found\n", encoding="utf-8")
        with closing(_create_executions_db(self.home / "cron" / "executions.db")) as conn, conn:
            for minute, (run_id, status, started) in enumerate([
                ("old", "completed", True), ("run-1", "completed", True), ("run-2", "failed", True),
                ("claimed-only", "failed", False), ("unknown", "unknown", True),
            ]):
                at = f"2026-01-01T00:{minute:02d}:00+00:00"
                conn.execute(
                    "INSERT INTO executions(id, job_id, status, claimed_at, started_at, finished_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (run_id, "watch", status, at, at if started else None, at),
                )
            conn.execute(
                "INSERT INTO cron_incidents(id, job_id, error_sig, state, first_seen_at, last_seen_at, error) "
                "VALUES ('incident', 'watch', 'error', 'detected', '2026-01-01', '2026-01-01', 'test error')",
            )

    def intent(self, job_id: str | None = "watch", *, active: bool = True, threshold: int = 3) -> dict:
        intent = build_recurring_intent(
            "check daily", policy_preset="quiet_swe_watch", failure_pause_threshold=threshold,
            created_at="2026-01-01T00:00:00Z",
        )
        if active:
            intent = activate_recurring_intent(
                intent, observer="operator", approval_ref="approval-1", activation_surface="hermes",
                observed_at="2026-01-01T00:01:00Z",
            )
        if job_id is not None:
            intent = bind_recurring_intent_cron(
                intent, profile="default", job_id=job_id, bound_by="operator", binding_surface="cli",
                bound_at="2026-01-01T00:01:00Z",
            )
        return write_recurring_intent(self.paths, intent)

    def test_default_is_read_only_and_reports_exact_drift(self) -> None:
        bound, missing, unbound = self.intent(), self.intent("missing"), self.intent(None)
        proof = cron_proof_payload(self.home)
        result = reconcile_recurring_intents(self.paths, proof)
        rows = {row["intent_id"]: row for row in result["intents"]}
        row = rows[bound["intent_id"]]
        self.assertEqual(row["drift_flags"], [
            "paused_mismatch", "unrecorded_executions", "silent_green_failure", "open_incident",
        ])
        self.assertEqual(row["unrecorded_run_refs"], ["run-1", "run-2"])
        self.assertEqual(rows[missing["intent_id"]]["drift_flags"], ["job_missing"])
        self.assertEqual(rows[unbound["intent_id"]]["drift_flags"], ["unlinked"])
        self.assertEqual(show_recurring_intent(self.paths, bound["intent_id"]), bound)
        self.assertTrue(result["claim_boundary"]["hermes_cron_does_not_auto_pause"])

    def test_truncated_or_unreadable_proof_does_not_claim_job_missing(self) -> None:
        intent = self.intent("not-listed")
        proof = cron_proof_payload(self.home)
        for sample in [dict(proof, truncated=True), dict(proof, profiles=[{
            "profile": "default", "state": "unreadable", "jobs": [],
        }])]:
            result = reconcile_recurring_intents(self.paths, sample, intent_id=intent["intent_id"])
            self.assertEqual(result["intents"][0]["state"], "proof_unavailable")
            self.assertEqual(result["intents"][0]["drift_flags"], [])

    def test_recording_is_opt_in_idempotent_and_stops_at_local_pause(self) -> None:
        intent = self.intent(threshold=1)
        paused = self.intent(active=False)
        jobs_file = self.home / "cron" / "jobs.json"
        _write_jobs(self.home, [{"id": "watch", "enabled": True}])
        before = jobs_file.read_bytes()
        proof = cron_proof_payload(self.home)
        for expected in [["run-1", "run-2"], []]:
            result = reconcile_recurring_intents(self.paths, proof, record_observed=True, observer="operator")
            rows = {row["intent_id"]: row for row in result["intents"]}
            recorded = rows[intent["intent_id"]]
            self.assertEqual(recorded["recorded_run_refs"], expected)
            self.assertIn("policy_drift_host_no_autopause", recorded["drift_flags"])
            self.assertFalse(rows[paused["intent_id"]]["recorded_run_refs"])
        self.assertEqual(jobs_file.read_bytes(), before)
        updated = show_recurring_intent(self.paths, intent["intent_id"])
        self.assertEqual(updated["lifecycle"]["state"], "paused")
        self.assertEqual([occ["outcome"] for occ in updated["occurrences"]], ["ran", "failed"])
        self.assertEqual([occ["observer_kind"] for occ in updated["occurrences"]], ["approved_runtime_surface"] * 2)

    def test_a_run_finishing_after_the_proof_is_not_recorded(self) -> None:
        intent = self.intent()
        with closing(sqlite3.connect(self.home / "cron" / "executions.db")) as conn, conn:
            conn.execute(
                "INSERT INTO executions(id, job_id, status, claimed_at, started_at, finished_at) VALUES (?, ?, ?, ?, ?, ?)",
                ("future", "watch", "completed", "2099-01-01T00:00:00+00:00", "2099-01-01T00:00:00+00:00",
                 "2099-01-01T00:01:00+00:00"),
            )
        proof = cron_proof_payload(self.home)
        result = reconcile_recurring_intents(self.paths, proof, record_observed=True, observer="operator")
        self.assertEqual(result["intents"][0]["recorded_run_refs"], ["run-1", "run-2"])
        stored = show_recurring_intent(self.paths, intent["intent_id"])
        self.assertNotIn("future", [occ["runtime_run"]["run_ref"] for occ in stored["occurrences"]])

    def test_intents_sharing_one_job_cannot_both_claim_its_runs(self) -> None:
        first, second = self.intent(), self.intent()
        proof = cron_proof_payload(self.home)
        result = reconcile_recurring_intents(self.paths, proof, record_observed=True, observer="operator")
        for row in result["intents"]:
            self.assertIn("shared_job_binding", row["drift_flags"])
            self.assertEqual(row["recorded_run_refs"], [])
        for intent in (first, second):
            self.assertEqual(show_recurring_intent(self.paths, intent["intent_id"])["occurrences"], [])
        update_recurring_intent(self.paths, second["intent_id"], unbind_recurring_intent_cron)
        result = reconcile_recurring_intents(
            self.paths, proof, record_observed=True, observer="operator", intent_id=first["intent_id"],
        )
        self.assertEqual(result["intents"][0]["recorded_run_refs"], ["run-1", "run-2"])
        self.assertNotIn("shared_job_binding", result["intents"][0]["drift_flags"])

    def reconcile_after(self, intent: dict, *command: str) -> dict:
        """Reconcile while another `omh ops` command changes the intent between the list and the write."""
        write = recurring_intent_reconcile.update_recurring_intent

        def changed_first(*args: object) -> dict:
            status, _, err = run_cli(["--omh-home", str(self.paths.omh_home), "ops", command[0], intent["intent_id"], *command[1:]])
            self.assertEqual(status, 0, err)
            return write(*args)

        with mock.patch.object(recurring_intent_reconcile, "update_recurring_intent", changed_first):
            return reconcile_recurring_intents(
                self.paths, cron_proof_payload(self.home), record_observed=True, observer="operator",
            )["intents"][0]

    def test_an_occurrence_recorded_between_list_and_write_is_kept(self) -> None:
        """Mutation: write the record built from the list: the person's entry for run-1 is replaced."""
        intent = self.intent()
        row = self.reconcile_after(intent, "recurring-intent-occurrence", "--runtime-run-ref", "run-1",
                                   "--runtime-surface", "hermes", "--observer", "ann", "--outcome", "failed")
        stored = show_recurring_intent(self.paths, intent["intent_id"])
        self.assertEqual([(occ["runtime_run"]["run_ref"], occ["observer"]) for occ in stored["occurrences"]],
                         [("run-1", "ann"), ("run-2", "operator")])
        self.assertEqual(row["recorded_run_refs"], ["run-2"])

    def test_a_link_changed_between_list_and_write_takes_no_runs_of_the_old_job(self) -> None:
        """Mutation: decide on the listed link: the old link is back, with its runs."""
        for command, state in ((["--unbind"], "unlinked"), (["--job-id", "other", "--bound-by", "ann"], "job_missing")):
            with self.subTest(state=state):
                intent = self.intent()
                row = self.reconcile_after(intent, "recurring-intent-bind", *command)
                self.assertEqual((row["state"], row["recorded_run_refs"]), (state, []))
                self.assertEqual(show_recurring_intent(self.paths, intent["intent_id"])["occurrences"], [])
                (self.paths.recurring_intents_dir / f"{intent['intent_id']}.json").unlink()

    def test_a_run_of_the_revision_before_is_no_failure_of_the_new_one(self) -> None:
        """Mutations: ask for the revision under the lock alone; keep the time of an activation to the second."""
        intent = self.intent(threshold=1)
        write = recurring_intent_reconcile.update_recurring_intent
        weekly = revise_recurring_intent(intent, schedule="weekly", revised_at="2026-01-01T00:02:00Z")
        weekly = activate_recurring_intent(weekly, observer="ann", approval_ref="approval-2", activation_surface="hermes",
                                           observed_at="2026-01-01T00:02:00Z")

        def approved_first(paths: OmhPaths, intent_id: str, change: object) -> dict:
            write(paths, intent_id, lambda _: weekly)
            return write(paths, intent_id, change)

        with mock.patch.object(recurring_intent_reconcile, "update_recurring_intent", approved_first):
            row = reconcile_recurring_intents(
                self.paths, cron_proof_payload(self.home), record_observed=True, observer="operator")["intents"][0]
        self.assertEqual((row["recorded_run_refs"], show_recurring_intent(self.paths, intent["intent_id"])), ([], weekly))

        started = datetime.now(timezone.utc).isoformat()
        activated = activate_recurring_intent(self.intent(active=False), observer="ann", approval_ref="approval-3", activation_surface="hermes")
        linked = bind_recurring_intent_cron(unbind_recurring_intent_cron(activated), profile="default", job_id="watch", bound_by="ann", binding_surface="cli")
        self.assertLess(started, activated["lifecycle"]["transitions"][-1]["recorded_at"].replace("Z", "+00:00"))
        self.assertLess(started, linked["cron_binding"]["bound_at"].replace("Z", "+00:00"))

    def test_the_links_are_counted_once_however_many_intents_there_are(self) -> None:
        """Mutation: look through every intent again for each linked one."""
        read = []

        class Records(list):
            def __iter__(self):
                read.append(len(self))
                return super().__iter__()

        records, proof = recurring_intent_reconcile.list_recurring_intents_for_reconcile, cron_proof_payload(self.home)
        with mock.patch.object(recurring_intent_reconcile, "list_recurring_intents_for_reconcile", lambda paths: Records(records(paths))):
            for count in (1, 12):
                while len(records(self.paths)) < count:
                    self.intent()
                read.clear()
                rows = reconcile_recurring_intents(self.paths, proof)["intents"]
                self.assertEqual(["shared_job_binding" in row["drift_flags"] for row in rows], [count > 1] * count)
                self.assertEqual(read, [count] * 2)

    def test_a_job_linked_twice_between_list_and_write_takes_no_runs(self) -> None:
        """Mutation: count the links from the list: one Hermes run can become the receipt of two intents."""
        first, second = self.intent(), self.intent("other")
        write = recurring_intent_reconcile.update_recurring_intent

        def linked_first(*args: object) -> dict:
            status, _, err = run_cli(["--omh-home", str(self.paths.omh_home), "ops", "recurring-intent-bind",
                                      second["intent_id"], "--job-id", "watch", "--bound-by", "ann"])
            self.assertEqual(status, 0, err)
            return write(*args)

        with mock.patch.object(recurring_intent_reconcile, "update_recurring_intent", linked_first):
            row = reconcile_recurring_intents(
                self.paths, cron_proof_payload(self.home), record_observed=True, observer="operator",
                intent_id=first["intent_id"],
            )["intents"][0]
        self.assertEqual(row["recorded_run_refs"], [])
        self.assertIn("shared_job_binding", row["drift_flags"])
        self.assertEqual(show_recurring_intent(self.paths, first["intent_id"])["occurrences"], [])

    def test_cli_requires_observer_and_supports_a_single_intent(self) -> None:
        intent = self.intent()
        base = ["--omh-home", str(self.paths.omh_home), "--hermes-home", str(self.home),
                "ops", "recurring-intent-reconcile", "--intent-id", intent["intent_id"]]
        status, _, err = run_cli(base + ["--record-observed"])
        self.assertNotEqual(status, 0)
        self.assertIn("--record-observed requires --observer", err)
        status, out, err = run_cli(base + ["--record-observed", "--observer", "operator"])
        self.assertEqual(status, 0, err)
        self.assertEqual(json.loads(out)["intents"][0]["recorded_run_refs"], ["run-1", "run-2"])
