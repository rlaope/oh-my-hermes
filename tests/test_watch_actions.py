from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from omh.tui.watch_actions import (
    ACTION_TIMEOUT_SECONDS,
    GATEWAY_MARKERS,
    HERMES_MAIN,
    WORKER_MARKERS,
    RefreshRequired,
    WatchActionError,
    WatchActions,
    WatchActionResult,
    WatchSnapshot,
)


def _create_sandbox_hermes_home(root: Path) -> None:
    """Create a minimal sandbox HERMES_HOME with default + named profile."""
    for prof_dir in (root, root / "profiles" / "alpha"):
        prof_dir.mkdir(parents=True, exist_ok=True)
        (prof_dir / "config.yaml").write_text("model: test\n", encoding="utf-8")
        cron_dir = prof_dir / "cron"
        cron_dir.mkdir(parents=True, exist_ok=True)
        jobs = [
            {
                "id": "job123",
                "name": "Morning Sync",
                "enabled": True,
                "state": "active",
                "last_status": "ok",
                "last_error": "",
                "last_delivery_error": "",
                "paused_at": None,
                "paused_reason": None,
            }
        ]
        (cron_dir / "jobs.json").write_text(json.dumps({"jobs": jobs}), encoding="utf-8")
        db_path = cron_dir / "executions.db"
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS executions (
                    id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    status TEXT,
                    started_at REAL,
                    finished_at REAL,
                    duration_seconds REAL,
                    trigger TEXT,
                    error TEXT,
                    delivery_status TEXT,
                    delivery_error TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cron_incidents (
                    id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    state TEXT NOT NULL,
                    failure_type TEXT,
                    error TEXT,
                    first_seen_at TEXT,
                    closed_at TEXT
                )
                """
            )
            conn.execute(
                "INSERT INTO executions (id, job_id, status, started_at, finished_at) VALUES (?, ?, ?, ?, ?)",
                ("exec-1", "job123", "ok", 100.0, 105.0),
            )
            conn.execute(
                "INSERT INTO cron_incidents (id, job_id, state, failure_type, error, first_seen_at) VALUES (?, ?, ?, ?, ?, ?)",
                ("inc-1", "job123", "open", "delivery", "delivery failed", "2026-12-10T16:00:00Z"),
            )
            conn.commit()
        finally:
            conn.close()


class WatchActionsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "hermes_home"
        _create_sandbox_hermes_home(self.root)
        self.base_env = {
            "PATH": os.environ.get("PATH", ""),
            "HERMES_PYTHON": sys.executable,
            "HERMES_PYTHON_SRC_ROOT": str(Path(self._tmp.name) / "hermes_src"),
            "_HERMES_GATEWAY": "1",
            "HERMES_GATEWAY": "1",
            "HERMES_GATEWAY_MODE": "daemon",
        }
        Path(self.base_env["HERMES_PYTHON_SRC_ROOT"]).mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_refuses_all_five_worker_markers(self) -> None:
        for marker in WORKER_MARKERS:
            with self.subTest(marker=marker):
                env = {**self.base_env, marker: "1"}
                client = WatchActions(self.root, environ=env)
                self.assertTrue(client.fenced)
                with self.assertRaises(WatchActionError):
                    client.snapshot("default", "job123")
                with self.assertRaises(WatchActionError):
                    client.execute("pause", "default", "job123")

    def test_validates_profile_job_id_and_incident_id(self) -> None:
        client = WatchActions(self.root, environ=self.base_env)
        for bad_profile in ("../etc", "BadProfile", "a b", "x;rm"):
            with self.subTest(bad_profile=bad_profile):
                with self.assertRaises(WatchActionError):
                    client.execute("doctor", bad_profile)
        for bad_job in ("", ".", "..", "../job", "job id", "job;ls"):
            with self.subTest(bad_job=bad_job):
                with self.assertRaises(WatchActionError):
                    client.execute("pause", "default", bad_job)
        for bad_inc in ("", ".", "..", "../inc", "inc id"):
            with self.subTest(bad_inc=bad_inc):
                with self.assertRaises(WatchActionError):
                    client.execute("ack-incident", "default", "job123", incident_id=bad_inc)

    def test_snapshot_and_stale_checkpoint_raises_refresh_required(self) -> None:
        client = WatchActions(self.root, environ=self.base_env)
        snap = client.snapshot("default", "job123")
        self.assertIsInstance(snap, WatchSnapshot)
        self.assertEqual(snap.profile, "default")
        self.assertEqual(snap.job_id, "job123")
        self.assertTrue(snap.enabled)
        self.assertEqual(snap.open_incident_ids, ("inc-1",))
        self.assertEqual(snap.latest_execution_id, "exec-1")
        json.dumps(snap.to_dict())

        stale = (False,) + snap.checkpoint[1:]
        with self.assertRaises(RefreshRequired):
            client.execute("pause", "default", "job123", checkpoint=stale)

    def test_pause_builds_explicit_profile_strips_gateway_markers_and_detects_change_vs_noop(self) -> None:
        client = WatchActions(self.root, environ=self.base_env)
        snap = client.snapshot("default", "job123")
        seen: dict[str, object] = {}

        def fake_run(argv, **kwargs):
            seen["argv"] = argv
            seen["kwargs"] = kwargs
            # Simulate Hermes updating jobs.json to disabled.
            jobs_file = self.root / "cron" / "jobs.json"
            data = json.loads(jobs_file.read_text(encoding="utf-8"))
            data["jobs"][0]["enabled"] = False
            data["jobs"][0]["paused_at"] = "2026-12-10T17:00:00Z"
            jobs_file.write_text(json.dumps(data), encoding="utf-8")
            return subprocess.CompletedProcess(argv, 0, stdout="Paused job123\n", stderr="")

        with patch("omh.tui.watch_actions.subprocess.run", side_effect=fake_run):
            res = client.execute("pause", "default", "job123", checkpoint=snap.checkpoint)

        self.assertIsInstance(res, WatchActionResult)
        self.assertEqual(res.status, "changed")
        self.assertTrue(res.changed)
        self.assertEqual(res.returncode, 0)
        self.assertEqual(
            seen["argv"],
            [sys.executable, "-m", HERMES_MAIN, "-p", "default", "cron", "pause", "job123"],
        )
        kwargs = seen["kwargs"]
        assert isinstance(kwargs, dict)
        self.assertFalse(kwargs["shell"])
        self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["timeout"], ACTION_TIMEOUT_SECONDS)
        child_env = kwargs["env"]
        assert isinstance(child_env, dict)
        self.assertEqual(child_env["HERMES_HOME"], str(client.root))
        for marker in GATEWAY_MARKERS:
            self.assertNotIn(marker, child_env)
        json.dumps(res.to_dict())

        # Second pause when already disabled -> noop
        with patch(
            "omh.tui.watch_actions.subprocess.run",
            return_value=subprocess.CompletedProcess([], 0, stdout="Already paused\n", stderr=""),
        ):
            noop_res = client.execute("pause", "default", "job123")
        self.assertEqual(noop_res.status, "noop")
        self.assertFalse(noop_res.changed)

    def test_cancel_and_ack_incident_distinguish_noop_from_changed(self) -> None:
        client = WatchActions(self.root, environ=self.base_env)

        with patch(
            "omh.tui.watch_actions.subprocess.run",
            return_value=subprocess.CompletedProcess([], 0, stdout="Nothing to cancel for job123.\n", stderr=""),
        ):
            cancel_noop = client.execute("cancel", "alpha", "job123")
        self.assertEqual(cancel_noop.status, "noop")
        self.assertFalse(cancel_noop.changed)

        with patch(
            "omh.tui.watch_actions.subprocess.run",
            return_value=subprocess.CompletedProcess([], 0, stdout="Cancel requested for job123.\n", stderr=""),
        ):
            cancel_changed = client.execute("cancel", "alpha", "job123")
        self.assertEqual(cancel_changed.status, "changed")
        self.assertTrue(cancel_changed.changed)

        with patch(
            "omh.tui.watch_actions.subprocess.run",
            return_value=subprocess.CompletedProcess([], 0, stdout="Incident inc-1 not found or already closed.\n", stderr=""),
        ):
            ack_noop = client.execute("ack-incident", "alpha", "job123", incident_id="inc-1")
        self.assertEqual(ack_noop.status, "noop")
        self.assertFalse(ack_noop.changed)

        def fake_ack(argv, **kwargs):
            conn = sqlite3.connect(str(self.root / "profiles" / "alpha" / "cron" / "executions.db"))
            try:
                conn.execute("UPDATE cron_incidents SET state='closed', closed_at='2026-12-10T17:00:00Z' WHERE id='inc-1'")
                conn.commit()
            finally:
                conn.close()
            return subprocess.CompletedProcess(argv, 0, stdout="Acknowledged incident inc-1.\n", stderr="")

        with patch("omh.tui.watch_actions.subprocess.run", side_effect=fake_ack):
            ack_changed = client.execute("ack-incident", "alpha", "job123", incident_id="inc-1")
        self.assertEqual(ack_changed.status, "changed")
        self.assertTrue(ack_changed.changed)
        assert ack_changed.snapshot is not None
        self.assertEqual(ack_changed.snapshot.open_incident_ids, ())

    def test_doctor_exit_1_findings_not_a_crash(self) -> None:
        client = WatchActions(self.root, environ=self.base_env)
        with patch(
            "omh.tui.watch_actions.subprocess.run",
            return_value=subprocess.CompletedProcess(
                [],
                1,
                stdout="[WARN] job123: stale claimed execution\nReview the findings above.\n",
                stderr="",
            ),
        ):
            res = client.execute("doctor", "default")
        self.assertEqual(res.status, "findings")
        self.assertFalse(res.changed)
        self.assertEqual(res.returncode, 1)
        self.assertEqual(res.findings, ("[WARN] job123: stale claimed execution",))

        with patch(
            "omh.tui.watch_actions.subprocess.run",
            return_value=subprocess.CompletedProcess([], 0, stdout="All checks passed.\n", stderr=""),
        ):
            ok_res = client.execute("doctor", "default")
        self.assertEqual(ok_res.status, "ok")
        self.assertEqual(ok_res.findings, ())

    def test_timeout_returns_timed_out_status(self) -> None:
        client = WatchActions(self.root, environ=self.base_env)
        with patch(
            "omh.tui.watch_actions.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["hermes"], timeout=ACTION_TIMEOUT_SECONDS),
        ):
            res = client.execute("pause", "default", "job123")
        self.assertEqual(res.status, "timed_out")
        self.assertFalse(res.changed)
        self.assertIsNone(res.returncode)

    def test_run_refused_without_foreground_and_refused_in_tui(self) -> None:
        client = WatchActions(self.root, environ=self.base_env)
        with self.assertRaises(WatchActionError):
            client.execute("run", "default", "job123", foreground=False)

        tui_client = WatchActions(self.root, environ={**self.base_env, "OMH_TUI_SESSION_FILE": "/tmp/session.json"})
        with self.assertRaises(WatchActionError):
            tui_client.execute("run", "default", "job123", foreground=True)

        with patch(
            "omh.tui.watch_actions.subprocess.run",
            return_value=subprocess.CompletedProcess([], 0),
        ) as run_mock:
            fg_res = client.execute("run", "default", "job123", foreground=True)
        self.assertEqual(fg_res.status, "ok")
        self.assertTrue(fg_res.changed)
        self.assertIsNone(run_mock.call_args.kwargs["timeout"])


if __name__ == "__main__":
    unittest.main()
