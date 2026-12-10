"""Tests for `omh.maintenance.cron_proof` and `omh hermes cron-proof`."""

from __future__ import annotations

import ast
import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from omh.commands.main import main  # noqa: E402
from omh.maintenance import cron_proof as cron_proof_module  # noqa: E402
from omh.maintenance.cron_proof import (  # noqa: E402
    CRON_PROOF_SCHEMA,
    OUTPUT_MAX,
    _fit,
    cron_proof_payload,
)


def _create_executions_db(path: Path, *, wal: bool = False, old_schema: bool = False) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    if wal:
        conn.execute("PRAGMA journal_mode=WAL")
    if old_schema:
        conn.execute(
            """
            CREATE TABLE executions (
                id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL,
                status TEXT NOT NULL,
                claimed_at TEXT NOT NULL,
                error TEXT
            )
            """
        )
    else:
        conn.execute(
            """
            CREATE TABLE executions (
                id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'cron',
                process_id TEXT NOT NULL DEFAULT 'p1',
                pid INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL,
                handoff_pending INTEGER NOT NULL DEFAULT 0,
                claimed_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                error TEXT,
                delivery_outcome TEXT,
                scheduled_instant TEXT,
                progress_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE cron_incidents (
                id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL,
                error_sig TEXT NOT NULL,
                state TEXT NOT NULL,
                failure_type TEXT NOT NULL DEFAULT 'unknown',
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                acked_at TEXT,
                alerted_at TEXT,
                closed_at TEXT,
                error TEXT NOT NULL
            )
            """
        )
    conn.commit()
    return conn


def _create_deliveries_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute(
        """
        CREATE TABLE deliveries (
            execution_id TEXT PRIMARY KEY,
            job_json TEXT NOT NULL DEFAULT '{}',
            content TEXT NOT NULL DEFAULT '',
            for_failure INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            finished_at TEXT,
            error TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE delivery_tombstones (
            execution_id TEXT PRIMARY KEY,
            terminal_status TEXT NOT NULL,
            finished_at TEXT
        )
        """
    )
    conn.commit()
    return conn


def _write_jobs(home: Path, jobs: list[dict[str, object]]) -> None:
    cron_dir = home / "cron"
    cron_dir.mkdir(parents=True, exist_ok=True)
    (cron_dir / "jobs.json").write_text(json.dumps({"jobs": jobs}), encoding="utf-8")


class CronProofTests(unittest.TestCase):
    def test_no_subprocess_or_network_imports(self) -> None:
        src = Path(__file__).resolve().parents[1] / "src" / "maintenance" / "cron_proof.py"
        tree = ast.parse(src.read_text(encoding="utf-8"))
        forbidden = {"subprocess", "urllib", "http", "socket", "requests", "httpx", "aiohttp"}
        found: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    found.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                found.add(node.module.split(".")[0])
        self.assertEqual(found & forbidden, set())

    def test_multi_profile_discovery_and_missing_deliveries_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / ".hermes"
            root.mkdir()
            _write_jobs(
                root,
                [
                    {
                        "id": "job_ok_1",
                        "name": "Morning digest",
                        "enabled": True,
                        "last_status": "ok",
                        "last_run_at": "2026-12-09T08:00:00Z",
                        "schedule_display": "0 8 * * *",
                    },
                    {
                        "id": "job_no_row",
                        "name": "External run",
                        "enabled": True,
                        "last_status": "ok",
                        "last_run_at": "2026-12-09T07:00:00Z",
                    },
                    {
                        "id": "job_never",
                        "name": "Never ran",
                        "enabled": True,
                    },
                    {
                        "id": "job_paused",
                        "name": "Paused job",
                        "enabled": False,
                        "paused_reason": "manual pause",
                    },
                ],
            )
            exec_conn = _create_executions_db(root / "cron" / "executions.db")
            for i in range(12):
                exec_conn.execute(
                    "INSERT INTO executions (id, job_id, status, claimed_at, delivery_outcome) VALUES (?, ?, ?, ?, ?)",
                    (f"ex_{i:02d}", "job_ok_1", "completed", f"2026-12-09T08:{i:02d}:00Z", "delivered"),
                )
            exec_conn.commit()
            exec_conn.close()

            bot = root / "profiles" / "opsbot"
            bot.mkdir(parents=True)
            (bot / "config.yaml").write_text("model: test\n", encoding="utf-8")
            _write_jobs(bot, [{"id": "bot_job", "name": "Bot job", "enabled": True, "last_status": "ok"}])
            bot_exec = _create_executions_db(bot / "cron" / "executions.db")
            bot_exec.execute(
                "INSERT INTO executions (id, job_id, status, claimed_at) VALUES (?, ?, ?, ?)",
                ("bx_1", "bot_job", "completed", "2026-12-09T08:00:00Z"),
            )
            bot_exec.commit()
            bot_exec.close()

            # Calling from a profile home still resolves the root and discovers both profiles.
            payload = cron_proof_payload(bot, now=1796803200.0)
            self.assertEqual(payload["schema_version"], CRON_PROOF_SCHEMA)
            self.assertEqual(payload["state"], "ok")
            profiles = {p["profile"]: p for p in payload["profiles"]}
            self.assertEqual(set(profiles), {"default", "opsbot"})
            self.assertFalse(profiles["default"]["deliveries_present"])
            self.assertEqual(profiles["default"]["deliveries_queue"], {"pending": 0, "delivering": 0, "failed": 0, "unknown": 0})

            jobs = {j["id"]: j for j in profiles["default"]["jobs"]}
            self.assertEqual(len(jobs["job_ok_1"]["executions"]), 10)
            self.assertEqual(jobs["job_ok_1"]["health_state"], "healthy_quiet")
            self.assertEqual(jobs["job_ok_1"]["execution_state"], "completed")
            self.assertEqual(jobs["job_ok_1"]["delivery_state"], "delivered")

            self.assertEqual(jobs["job_no_row"]["execution_state"], "no_recorded_execution")
            self.assertEqual(jobs["job_no_row"]["health_state"], "healthy_quiet")
            self.assertEqual(jobs["job_never"]["health_state"], "never_ran")
            self.assertEqual(jobs["job_paused"]["health_state"], "paused")

    def test_wal_live_reads_without_immutable_and_wal_error_unreadable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / ".hermes"
            root.mkdir()
            _write_jobs(root, [{"id": "wal_job", "enabled": True, "last_status": "ok"}])
            exec_conn = _create_executions_db(root / "cron" / "executions.db", wal=True)
            # Keep an open write transaction / uncheckpointed WAL frame.
            exec_conn.execute(
                "INSERT INTO executions (id, job_id, status, claimed_at) VALUES (?, ?, ?, ?)",
                ("wal_ex_1", "wal_job", "running", "2026-12-09T08:05:00Z"),
            )
            exec_conn.commit()
            try:
                payload = cron_proof_payload(root, now=1796803200.0)
            finally:
                exec_conn.close()

            prof = payload["profiles"][0]
            self.assertEqual(prof["state"], "ok")
            self.assertEqual(prof["jobs"][0]["execution_state"], "running")

            # Corrupt DB / WAL error -> unreadable (never crash).
            (root / "cron" / "executions.db").write_bytes(b"not a sqlite database")
            bad = cron_proof_payload(root, now=1796803200.0)
            self.assertEqual(bad["profiles"][0]["state"], "unreadable")

    def test_old_schema_degrades_without_operational_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / ".hermes"
            root.mkdir()
            _write_jobs(root, [{"id": "old_job", "enabled": True, "last_status": "ok"}])
            exec_conn = _create_executions_db(root / "cron" / "executions.db", old_schema=True)
            exec_conn.execute(
                "INSERT INTO executions (id, job_id, status, claimed_at, error) VALUES (?, ?, ?, ?, ?)",
                ("old_1", "old_job", "completed", "2026-12-09T08:00:00Z", None),
            )
            exec_conn.commit()
            exec_conn.close()

            payload = cron_proof_payload(root, now=1796803200.0)
            prof = payload["profiles"][0]
            self.assertEqual(prof["state"], "ok")
            self.assertEqual(prof["jobs"][0]["execution_state"], "completed")
            self.assertEqual(prof["jobs"][0]["incidents"], [])

    def test_symlink_guards_refuse_profile_and_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / ".hermes"
            root.mkdir()
            outside = Path(tmp) / "outside"
            outside.mkdir()
            (outside / "jobs.json").write_text('{"jobs":[]}', encoding="utf-8")

            # Symlinked cron/ directory on default profile.
            (root / "cron").symlink_to(outside)

            # Symlinked profile directory under profiles/.
            bot_target = Path(tmp) / "bot_target"
            bot_target.mkdir()
            (bot_target / "config.yaml").write_text("model: x\n", encoding="utf-8")
            (root / "profiles").mkdir()
            (root / "profiles" / "symbot").symlink_to(bot_target)

            # Regular profile with symlinked -wal sidecar.
            sidecar_bot = root / "profiles" / "sidecarbot"
            sidecar_bot.mkdir(parents=True)
            (sidecar_bot / "config.yaml").write_text("model: x\n", encoding="utf-8")
            _write_jobs(sidecar_bot, [{"id": "j1", "enabled": True}])
            c = _create_executions_db(sidecar_bot / "cron" / "executions.db")
            c.close()
            (sidecar_bot / "cron" / "executions.db-wal").symlink_to(outside / "jobs.json")

            payload = cron_proof_payload(root, now=1796803200.0)
            profiles = {p["profile"]: p for p in payload["profiles"]}
            self.assertEqual(profiles["default"]["state"], "refused")
            self.assertEqual(profiles["symbot"]["state"], "refused")
            self.assertEqual(profiles["sidecarbot"]["state"], "refused")

    def test_tick2_silent_green_detection_and_retrying_transient(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / ".hermes"
            root.mkdir()
            _write_jobs(
                root,
                [
                    {
                        "id": "silent_err",
                        "enabled": True,
                        "last_status": "ok",
                        "last_run_at": "2026-12-09T08:00:00Z",
                    },
                    {
                        "id": "silent_stop",
                        "enabled": True,
                        "last_status": "ok",
                        "last_run_at": "2026-12-09T08:00:00Z",
                    },
                    {
                        "id": "retry_job",
                        "enabled": True,
                        "last_status": "error",
                        "failure_streak": 1,
                        "next_run_at": "2026-12-09T08:15:00Z",
                    },
                ],
            )
            exec_conn = _create_executions_db(root / "cron" / "executions.db")
            exec_conn.execute(
                "INSERT INTO executions (id, job_id, status, claimed_at) VALUES (?, ?, ?, ?)",
                ("e1", "silent_err", "completed", "2026-12-09T08:00:00Z"),
            )
            exec_conn.execute(
                "INSERT INTO executions (id, job_id, status, claimed_at) VALUES (?, ?, ?, ?)",
                ("e2", "silent_stop", "completed", "2026-12-09T08:00:00Z"),
            )
            exec_conn.execute(
                "INSERT INTO executions (id, job_id, status, claimed_at, error) VALUES (?, ?, ?, ?, ?)",
                ("e3", "retry_job", "failed", "2026-12-09T08:00:00Z", "HTTP 503"),
            )
            exec_conn.execute(
                """
                INSERT INTO cron_incidents (id, job_id, error_sig, state, failure_type, first_seen_at, last_seen_at, error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("inc1", "retry_job", "sig_503", "open", "transient", "2026-12-09T08:00:00Z", "2026-12-09T08:00:00Z", "HTTP 503"),
            )
            exec_conn.commit()
            exec_conn.close()

            deliv_conn = _create_deliveries_db(root / "cron" / "deliveries.db")
            deliv_conn.execute(
                "INSERT INTO deliveries (execution_id, status, created_at) VALUES (?, ?, ?)",
                ("e3", "pending", "2026-12-09T08:00:01Z"),
            )
            deliv_conn.commit()
            deliv_conn.close()

            out_dir = root / "cron" / "output"
            (out_dir / "silent_err").mkdir(parents=True)
            (out_dir / "silent_err" / "monitor_last_output.txt").write_text(
                "status=changed\nerror reason=gh_auth_expired\n", encoding="utf-8"
            )
            (out_dir / "silent_stop").mkdir(parents=True)
            (out_dir / "silent_stop" / "monitor_last_output.txt").write_text(
                "next=stop_watch reason=state_unreadable path=/x/state.json\n", encoding="utf-8"
            )

            payload = cron_proof_payload(root, now=1796803200.0)
            jobs = {j["id"]: j for j in payload["profiles"][0]["jobs"]}
            self.assertEqual(jobs["silent_err"]["health_state"], "needs_action")
            self.assertEqual(jobs["silent_err"]["monitor_signal"]["kind"], "error")
            self.assertEqual(jobs["silent_err"]["monitor_signal"]["reason"], "gh_auth_expired")

            self.assertEqual(jobs["silent_stop"]["health_state"], "needs_action")
            self.assertEqual(jobs["silent_stop"]["monitor_signal"]["kind"], "stop_watch")
            self.assertEqual(jobs["silent_stop"]["monitor_signal"]["reason"], "state_unreadable")

            self.assertEqual(jobs["retry_job"]["health_state"], "retrying_transient")
            self.assertEqual(jobs["retry_job"]["execution_state"], "failed")
            self.assertEqual(jobs["retry_job"]["delivery_state"], "pending")

    def test_a_watch_that_ended_on_its_own_is_not_a_silent_failure(self) -> None:
        # pr_watch.py prints these when the PR merged or closed, or the deadline passed (src/skills/pr_watch_toolkit)
        for reason in ("merged", "closed", "deadline"):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as tmp:
                job_dir = Path(tmp) / "w"
                job_dir.mkdir()
                (job_dir / "monitor_last_output.txt").write_text(f"next=stop_watch reason={reason}\n", encoding="utf-8")
                signal = cron_proof_module._read_monitor_signal(Path(tmp), "w")
                self.assertEqual(signal["kind"], "stop_watch")
                self.assertFalse(signal["silent_green"])
                self.assertNotEqual(
                    cron_proof_module._classify_health_state({"enabled": True}, [], [], signal, "none"), "needs_action"
                )
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = Path(tmp) / "w"
            job_dir.mkdir()
            (job_dir / "monitor_last_output.txt").write_text("next=stop_watch reason=state_unreadable\n", encoding="utf-8")
            signal = cron_proof_module._read_monitor_signal(Path(tmp), "w")
            self.assertTrue(signal["silent_green"])
            self.assertEqual(cron_proof_module._classify_health_state({"enabled": True}, [], [], signal, "none"), "needs_action")

    def test_redaction_and_never_reads_dotenv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / ".hermes"
            root.mkdir()
            (root / ".env").write_text("DISCORD_BOT_TOKEN=secret_should_never_be_read\n", encoding="utf-8")
            _write_jobs(
                root,
                [
                    {
                        "id": "secret_job",
                        "enabled": True,
                        "last_status": "error",
                        "last_error": "Bearer supersecrettokenvalue12345678901234567890\x1b[31m boom",
                    }
                ],
            )
            c = _create_executions_db(root / "cron" / "executions.db")
            c.close()

            payload = cron_proof_payload(root, now=1796803200.0)
            err = payload["profiles"][0]["jobs"][0]["last_error"]
            self.assertNotIn("supersecrettokenvalue12345678901234567890", err)
            self.assertNotIn("\x1b", err)
            self.assertNotIn("secret_should_never_be_read", json.dumps(payload))

    def test_fit_enforces_one_mib_cap(self) -> None:
        huge_execs = [{"id": f"ex_{i}", "status": "completed", "error": "x" * 280} for i in range(5000)]
        payload = {
            "schema_version": CRON_PROOF_SCHEMA,
            "hermes_root": "/tmp/.hermes",
            "generated_at": "2026-12-09T08:00:00Z",
            "state": "ok",
            "truncated": False,
            "counts": {},
            "profiles": [
                {
                    "profile": "default",
                    "home": "/tmp/.hermes",
                    "state": "ok",
                    "error": "",
                    "deliveries_present": False,
                    "deliveries_queue": {"pending": 0, "delivering": 0, "failed": 0, "unknown": 0},
                    "jobs": [
                        {
                            "id": "huge",
                            "name": "Huge",
                            "enabled": True,
                            "schedule": "",
                            "deliver": "",
                            "monitor_script": "",
                            "health_state": "healthy_quiet",
                            "execution_state": "completed",
                            "delivery_state": "none",
                            "last_status": "ok",
                            "last_run_at": "",
                            "next_run_at": "",
                            "failure_streak": 0,
                            "last_error": "",
                            "last_delivery_error": "",
                            "paused_at": "",
                            "paused_reason": "",
                            "monitor_signal": None,
                            "executions": huge_execs,
                            "incidents": [],
                        }
                    ],
                }
            ],
        }
        fitted = _fit(payload)
        self.assertTrue(fitted["truncated"])
        encoded = json.dumps(fitted, sort_keys=True, separators=(",", ":")).encode("utf-8")
        self.assertLess(len(encoded), OUTPUT_MAX)

    def test_cli_omh_hermes_cron_proof(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / ".hermes"
            root.mkdir()
            omh = Path(tmp) / ".omh"
            stdout = io.StringIO()
            with patch("sys.stdout", stdout), contextlib.redirect_stderr(io.StringIO()):
                rc = main(["--omh-home", str(omh), "--hermes-home", str(root), "hermes", "cron-proof"])
            self.assertEqual(rc, 0)
            parsed = json.loads(stdout.getvalue())
            self.assertEqual(parsed["schema_version"], CRON_PROOF_SCHEMA)
            self.assertEqual(parsed["state"], "no_ledger")
            self.assertEqual(
                parsed["proof_boundary"]["missing_row_meaning"],
                "no_recorded_execution_not_proof_of_non_execution",
            )
            self.assertTrue(parsed["proof_boundary"]["read_only"])

    def test_detected_incident_and_unreachable_retry_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / ".hermes"
            root.mkdir()
            _write_jobs(
                root,
                [
                    {
                        "id": "detected_auth",
                        "enabled": True,
                        "last_status": "ok",
                        "last_run_at": "2026-12-09T08:00:00Z",
                    },
                    {
                        "id": "vpn_retry",
                        "enabled": True,
                        "last_status": "error",
                        "last_fire_error": "DNS lookup failed",
                        "unreachable_retry": {
                            "attempt": 1,
                            "at": "2026-12-09T08:05:00Z",
                            "expr": "*/5 * * * *",
                            "cause": "model_unreachable",
                        },
                    },
                ],
            )
            exec_conn = _create_executions_db(root / "cron" / "executions.db")
            exec_conn.execute(
                """
                INSERT INTO cron_incidents (id, job_id, error_sig, state, failure_type, first_seen_at, last_seen_at, error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("inc_det", "detected_auth", "sig_401", "detected", "auth", "2026-12-09T08:00:00Z", "2026-12-09T08:00:00Z", "401 unauthorized"),
            )
            exec_conn.commit()
            exec_conn.close()

            payload = cron_proof_payload(root, now=1796803200.0)
            jobs = {j["id"]: j for j in payload["profiles"][0]["jobs"]}
            self.assertEqual(jobs["detected_auth"]["health_state"], "needs_action")
            self.assertEqual(payload["counts"]["open_incidents"], 1)
            self.assertEqual(jobs["vpn_retry"]["health_state"], "retrying_transient")
            self.assertEqual(jobs["vpn_retry"]["retry_pending"]["cause"], "model_unreachable")
            self.assertEqual(jobs["vpn_retry"]["retry_pending"]["attempt"], 1)
            self.assertIn("DNS lookup failed", jobs["vpn_retry"]["last_error"])

    def test_symlinked_hermes_root_is_read_but_linked_profile_is_refused(self) -> None:
        # A dotfiles `~/.hermes -> <real dir>` link is the user's own home, not an escape.
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real-hermes"
            real.mkdir()
            _write_jobs(real, [{"id": "j1", "enabled": True, "last_status": "ok"}])
            _create_executions_db(real / "cron" / "executions.db").close()
            outside = Path(tmp) / "outside-bot"
            outside.mkdir()
            (outside / "config.yaml").write_text("model: x\n", encoding="utf-8")
            (real / "profiles").mkdir()
            (real / "profiles" / "linked").symlink_to(outside)
            link = Path(tmp) / ".hermes"
            link.symlink_to(real)

            payload = cron_proof_payload(link, now=1796803200.0)
            profiles = {p["profile"]: p for p in payload["profiles"]}
            self.assertEqual(profiles["default"]["state"], "ok")
            self.assertEqual([j["id"] for j in profiles["default"]["jobs"]], ["j1"])
            self.assertEqual(profiles["linked"]["state"], "refused")

    def test_fit_serializes_whole_payload_a_bounded_number_of_times(self) -> None:
        # 400 jobs x 10 executions is ~1.4 MiB; trimming row by row re-encoded the whole
        # payload once per dropped row (800 jobs took ~24 s before the fix).
        jobs = [
            {
                "id": f"j{i}",
                "health_state": "healthy_quiet",
                "executions": [{"id": f"e{i}-{k}", "status": "completed", "error": "x" * 300} for k in range(10)],
                "incidents": [],
            }
            for i in range(400)
        ]
        payload = {
            "schema_version": CRON_PROOF_SCHEMA,
            "truncated": False,
            "counts": {},
            "profiles": [{"profile": "default", "state": "ok", "deliveries_queue": {}, "jobs": jobs}],
        }
        calls = 0
        real_size = cron_proof_module._serialized_size

        def counting(value):
            nonlocal calls
            calls += 1
            return real_size(value)

        with patch.object(cron_proof_module, "_serialized_size", counting):
            fitted = _fit(payload)
        self.assertTrue(fitted["truncated"])
        self.assertLess(real_size(fitted), OUTPUT_MAX)
        self.assertEqual(len(fitted["profiles"][0]["jobs"]), 400)
        self.assertLessEqual(calls, 10)


if __name__ == "__main__":
    unittest.main()
