"""Tests for read-only `omh cron audit --json` CLI and `omh doctor` cron check."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from _cli_harness import run_cli
from omh.maintenance.cron_audit import CRON_AUDIT_SCHEMA, cron_audit_payload, read_proactive_policy
from omh.maintenance.doctor import run_doctor
from omh.paths import resolve_paths


class CronAuditCliAndDoctorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.omh_home = root / "omh"
        self.hermes_home = root / "hermes"
        self.omh_home.mkdir(parents=True, exist_ok=True)
        self.hermes_home.mkdir(parents=True, exist_ok=True)
        (self.hermes_home / "cron").mkdir(parents=True, exist_ok=True)

    def _run_audit(self, *extra: str) -> tuple[int, str, str]:
        return run_cli(
            [
                "--omh-home",
                str(self.omh_home),
                "--hermes-home",
                str(self.hermes_home),
                "cron",
                "audit",
                *extra,
            ],
            output_json=False,
        )

    def test_goals_opt_in_covers_only_the_managed_local_script(self) -> None:
        config = self.hermes_home / "config.yaml"
        config.write_text("plugins:\n  entries:\n    omh:\n      settings:\n        main_session: free\n        open_goals_cron: on\n")
        script = self.hermes_home / "scripts" / "omh-goals-by-oh-my-hermes.py"
        script.parent.mkdir()
        script.touch()
        goal = {"id": "managed", "name": "omh-goals", "script": script.name, "no_agent": True, "deliver": "local",
                "state": "scheduled", "enabled": True, "schedule": {"kind": "interval", "minutes": 30}, "repeat": {"times": None}}
        rows = [goal, {**goal, "id": "other", "script": "other.py"}, {**goal, "id": "agent", "no_agent": False},
                {**goal, "id": "fast", "schedule": {"kind": "interval", "minutes": 10}}]
        (self.hermes_home / "cron" / "jobs.json").write_text(json.dumps({"jobs": rows}))

        def findings() -> set[str]:
            result = cron_audit_payload(self.omh_home, self.hermes_home)
            return {row["id"] for row in result["unallowlisted_unbounded_jobs"]}

        self.assertEqual(findings(), {"other", "agent", "fast"})
        script.unlink()
        self.assertEqual(findings(), {"managed", "other", "agent", "fast"})

    def test_proactive_policy_variants(self) -> None:
        # Missing config defaults to "on".
        self.assertEqual(read_proactive_policy(self.hermes_home), ("on", ""))

        for off_val in ("off", "false", "0", "no"):
            (self.hermes_home / "config.yaml").write_text(f"cron:\n  proactive: {off_val}\n", encoding="utf-8")
            self.assertEqual(read_proactive_policy(self.hermes_home)[0], "off")

        for on_val in ("on", "true", "1", "yes"):
            (self.hermes_home / "config.yaml").write_text(f"cron:\n  proactive: {on_val}\n", encoding="utf-8")
            self.assertEqual(read_proactive_policy(self.hermes_home)[0], "on")

        # Non-mapping `cron:` scalar -> unavailable.
        (self.hermes_home / "config.yaml").write_text("cron: invalid\n", encoding="utf-8")
        policy, err = read_proactive_policy(self.hermes_home)
        self.assertEqual(policy, "unavailable")
        self.assertIn("not a mapping", err)

    def test_cli_json_reports_all_finding_classes_read_only(self) -> None:
        (self.hermes_home / "config.yaml").write_text("cron:\n  proactive: on\n", encoding="utf-8")
        (self.hermes_home / "cron" / "suggestions.json").write_text(
            json.dumps(
                {
                    "suggestions": [
                        {"id": "s1", "title": "Daily digest", "source": "usage", "status": "pending", "dedup_key": "k1"},
                        {"id": "s2", "title": "Old", "source": "usage", "status": "dismissed", "dedup_key": "k2"},
                    ]
                }
            ),
            encoding="utf-8",
        )
        (self.hermes_home / "cron" / "jobs.json").write_text(
            json.dumps(
                {
                    "jobs": [
                        {
                            "id": "job-a",
                            "name": "fast-agent",
                            "enabled": True,
                            "no_agent": False,
                            "schedule": {"kind": "interval", "minutes": 15},
                            "repeat": {"times": None, "completed": 2},
                        },
                        {
                            "id": "job-b",
                            "name": "fast-script",
                            "enabled": True,
                            "no_agent": True,
                            "script": "check.py",
                            "schedule": {"kind": "cron", "expr": "*/5 * * * *"},
                            "repeat": {"times": 50, "completed": 0},
                        },
                        {
                            "id": "job-c",
                            "name": "allowlisted-script",
                            "enabled": True,
                            "no_agent": True,
                            "script": "guard.py",
                            "schedule": {"kind": "interval", "minutes": 10},
                            "repeat": {"times": None, "completed": 10},
                        },
                        {
                            "id": "job-disabled",
                            "name": "disabled-unbounded",
                            "enabled": False,
                            "no_agent": False,
                            "schedule": {"kind": "interval", "minutes": 5},
                            "repeat": {"times": None, "completed": 0},
                        },
                    ]
                }
            ),
            encoding="utf-8",
        )
        (self.omh_home / "cron-allowlist.json").write_text(
            json.dumps({"jobs": [{"id": "job-c", "name": "allowlisted-script", "allow_unbounded": True}]}),
            encoding="utf-8",
        )
        with closing(sqlite3.connect(self.hermes_home / "cron" / "executions.db")) as conn, conn:
            conn.execute("CREATE TABLE executions (id TEXT, job_id TEXT, status TEXT, claimed_at TEXT)")
            conn.executemany(
                "INSERT INTO executions VALUES (?, ?, ?, ?)",
                [
                    ("e1", "job-a", "completed", "2026-12-30T08:00:00Z"),
                    ("e2", "job-a", "failed", "2026-12-30T08:15:00Z"),
                    ("e3", "job-a", "failed", "2026-12-30T08:30:00Z"),
                    ("e4", "job-b", "failed", "2026-12-30T08:00:00Z"),
                    ("e5", "job-b", "completed", "2026-12-30T08:05:00Z"),
                ],
            )

        jobs_before = (self.hermes_home / "cron" / "jobs.json").read_bytes()
        status, stdout, stderr = self._run_audit("--json")
        self.assertEqual(status, 0, stderr)
        payload = json.loads(stdout)

        self.assertEqual(payload["schema_version"], CRON_AUDIT_SCHEMA)
        self.assertTrue(payload["read_only"])
        self.assertFalse(payload["proactive_off"])
        self.assertEqual(payload["pending_suggestions"], 1)
        self.assertEqual(payload["total_jobs"], 4)
        self.assertEqual(payload["enabled_jobs"], 3)
        self.assertEqual(payload["unallowlisted_unbounded"], 1)
        self.assertEqual(payload["unallowlisted_unbounded_jobs"][0]["id"], "job-a")
        self.assertEqual(payload["failing_streaks"], 1)
        self.assertEqual(payload["failing_streak_jobs"][0]["id"], "job-a")
        self.assertEqual(payload["failing_streak_jobs"][0]["consecutive_errors"], 2)
        # job-a (96/day > 48) and job-b (288/day > 144) are over budget; job-c (144/day <= 144) is within budget.
        self.assertEqual(payload["over_budget_frequency"], 2)
        over_ids = {row["id"] for row in payload["over_budget_frequency_jobs"]}
        self.assertEqual(over_ids, {"job-a", "job-b"})
        self.assertFalse(payload["ok"])
        self.assertEqual((self.hermes_home / "cron" / "jobs.json").read_bytes(), jobs_before)

        # Plain-text output also succeeds cleanly.
        text_status, text_out, text_err = self._run_audit()
        self.assertEqual(text_status, 0, text_err)
        self.assertIn("Cron audit (FINDINGS):", text_out)
        self.assertIn("unallowlisted unbounded: 1", text_out)

    def test_doctor_includes_cron_policy_audit_check(self) -> None:
        (self.hermes_home / "config.yaml").write_text("cron:\n  proactive: off\n", encoding="utf-8")
        paths = resolve_paths(omh_home=self.omh_home, hermes_home=self.hermes_home)
        checks = run_doctor(paths, state_write=False)
        cron_checks = [c for c in checks if c.name == "cron_policy_audit"]
        self.assertEqual(len(cron_checks), 1)
        self.assertTrue(cron_checks[0].ok)
        self.assertEqual(cron_checks[0].severity, "ok")
        self.assertTrue(cron_checks[0].detail["proactive_off"])

        # Flip proactive back on -> warning check with detail payload, still non-blocking ok=True.
        (self.hermes_home / "config.yaml").write_text("cron:\n  proactive: on\n", encoding="utf-8")
        checks_warn = run_doctor(paths, state_write=False)
        cron_warn = next(c for c in checks_warn if c.name == "cron_policy_audit")
        self.assertTrue(cron_warn.ok)
        self.assertEqual(cron_warn.severity, "warning")
        self.assertIn("omh cron audit --json", cron_warn.next_action)

    def test_clean_audit_payload_with_allowlist_passes(self) -> None:
        (self.hermes_home / "config.yaml").write_text("cron:\n  proactive: off\n", encoding="utf-8")
        (self.hermes_home / "cron" / "jobs.json").write_text(
            json.dumps(
                {
                    "jobs": [
                        {
                            "id": "job-allowed",
                            "name": "storage-guard",
                            "enabled": True,
                            "no_agent": True,
                            "script": "guard.py",
                            "schedule": {"kind": "interval", "minutes": 10},
                            "repeat": {"times": None, "completed": 5},
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        (self.omh_home / "cron-allowlist.json").write_text(
            json.dumps({"jobs": [{"id": "job-allowed", "name": "storage-guard", "allow_unbounded": True}]}),
            encoding="utf-8",
        )
        payload = cron_audit_payload(self.omh_home, self.hermes_home)
        self.assertTrue(payload["proactive_off"])
        self.assertEqual(payload["pending_suggestions"], 0)
        self.assertEqual(payload["unallowlisted_unbounded"], 0)
        self.assertTrue(payload["ok"])


if __name__ == "__main__":
    unittest.main()
