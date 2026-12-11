"""Tests for `omh.maintenance.watch_view`, `omh watches`, and `omh hermes cron-proof --text`."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from _local_package import load_local_package

load_local_package()

from omh.commands.fast_dispatch import SUBCOMMAND_REGISTRARS, build_fast_parser, registrar_for  # noqa: E402
from omh.commands.main import build_parser, main  # noqa: E402
from omh.maintenance.cron_proof import CRON_PROOF_SCHEMA, cron_proof_payload  # noqa: E402
from omh.maintenance.watch_view import (  # noqa: E402
    CONSUMER_HEALTH_LABELS,
    CONSUMER_HEALTH_STATES,
    NEVER_RAN_SUBTEXT,
    WATCH_EVERY,
    WATCH_SOURCE_META,
    WATCH_SOURCES,
    build_watch_prompt,
    build_watches_view,
    consumer_health_of,
    format_watches_text,
    is_never_ran,
    job_subtext,
    reason_words,
    schedule_words,
)


def _create_executions_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute(
        """
        CREATE TABLE executions (
            id TEXT PRIMARY KEY,
            job_id TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'cron',
            status TEXT NOT NULL,
            claimed_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            error TEXT,
            delivery_outcome TEXT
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
            closed_at TEXT,
            error TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def _write_jobs(home: Path, jobs: list[dict[str, object]]) -> None:
    cron_dir = home / "cron"
    cron_dir.mkdir(parents=True, exist_ok=True)
    (cron_dir / "jobs.json").write_text(json.dumps({"jobs": jobs}), encoding="utf-8")


def _seed_multi_profile_hermes(root: Path) -> None:
    # Default profile: silent-green Slack watch + healthy job + never_ran job + paused job
    _write_jobs(
        root,
        [
            {
                "id": "watch-slack-ops",
                "name": "Slack Ops Watch",
                "enabled": True,
                "schedule": "every 5m",
                "monitor_script": "channel_watch_slack.py",
                "deliver": "bot-chat",
                "last_status": "ok",
                "last_run_at": "2026-12-09T10:00:00Z",
            },
            {
                "id": "job-healthy",
                "name": "Daily Digest",
                "enabled": True,
                "schedule": "0 9 * * 1-5",
                "deliver": "bot-chat",
                "last_status": "ok",
                "last_run_at": "2026-12-09T09:00:00Z",
            },
            {
                "id": "job-never-ran",
                "name": "New Obsidian Watch",
                "enabled": True,
                "schedule": "every 15m",
                "monitor_script": "vault_watch_obsidian.py",
            },
            {
                "id": "job-paused",
                "name": "Paused Jira Watch",
                "enabled": False,
                "schedule": "every 60m",
                "monitor_script": "api_watch_jira.py",
                "paused_reason": "Waiting on project key",
            },
        ],
    )
    out_dir = root / "cron" / "output" / "watch-slack-ops"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "monitor_last_output.txt").write_text(
        "error reason=not_in_channel channel=#ops\n",
        encoding="utf-8",
    )
    conn = _create_executions_db(root / "cron" / "executions.db")
    conn.execute(
        "INSERT INTO executions (id, job_id, status, claimed_at, started_at, finished_at) VALUES (?, ?, ?, ?, ?, ?)",
        ("ex-1", "watch-slack-ops", "ok", "2026-12-09T10:00:00Z", "2026-12-09T10:00:01Z", "2026-12-09T10:00:02Z"),
    )
    conn.execute(
        "INSERT INTO executions (id, job_id, status, claimed_at, started_at, finished_at) VALUES (?, ?, ?, ?, ?, ?)",
        ("ex-2", "job-healthy", "ok", "2026-12-09T09:00:00Z", "2026-12-09T09:00:01Z", "2026-12-09T09:00:05Z"),
    )
    conn.commit()
    conn.close()

    # Second profile: research, with a retrying_transient job
    research = root / "profiles" / "research"
    research.mkdir(parents=True, exist_ok=True)
    (research / "config.yaml").write_text("model: test\n", encoding="utf-8")
    _write_jobs(
        research,
        [
            {
                "id": "pr-watch-core",
                "name": "GitHub PR Watch",
                "enabled": True,
                "schedule": "every 5m",
                "monitor_script": "pr_watch_github.py",
                "unreachable_retry": {
                    "attempt": 2,
                    "at": "2026-12-09T10:05:00Z",
                    "cause": "rate_limit",
                },
            }
        ],
    )
    conn2 = _create_executions_db(research / "cron" / "executions.db")
    conn2.execute(
        "INSERT INTO cron_incidents (id, job_id, error_sig, state, failure_type, first_seen_at, last_seen_at, error) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("inc-1", "pr-watch-core", "429", "open", "rate_limit", "2026-12-09T10:00:00Z", "2026-12-09T10:02:00Z", "HTTP 429"),
    )
    conn2.commit()
    conn2.close()


class WatchSourceParityTests(unittest.TestCase):
    def test_ten_source_catalog_parity(self) -> None:
        self.assertEqual(
            WATCH_SOURCES,
            ("slack", "discord", "github", "linear", "jira", "sentry", "notion", "gmail", "calendar", "obsidian"),
        )
        self.assertEqual(WATCH_EVERY, (5, 15, 60))
        self.assertEqual(set(WATCH_SOURCE_META), set(WATCH_SOURCES))
        self.assertEqual(WATCH_SOURCE_META["slack"].family, "channel_watch")
        self.assertEqual(WATCH_SOURCE_META["discord"].family, "channel_watch")
        self.assertEqual(WATCH_SOURCE_META["github"].family, "pr_watch")
        for api_src in ("linear", "jira", "sentry", "notion"):
            self.assertEqual(WATCH_SOURCE_META[api_src].family, "api_watch")
        self.assertEqual(WATCH_SOURCE_META["gmail"].family, "google_watch")
        self.assertEqual(WATCH_SOURCE_META["calendar"].family, "google_watch")
        self.assertEqual(WATCH_SOURCE_META["obsidian"].family, "vault_watch")

    def test_prompt_builders_and_schedule_words(self) -> None:
        self.assertEqual(schedule_words("every 5m"), "every 5 min")
        self.assertEqual(schedule_words("every 60m"), "every 1 h")
        self.assertEqual(schedule_words("every 1440m"), "every day")
        self.assertEqual(schedule_words("0 9 * * 1-5"), "weekdays at 09:00")
        self.assertEqual(
            build_watch_prompt("slack", "#ops", "an outage or error.", 5),
            "Watch Slack #ops and tell me first when a post is about: an outage or error. Check every 5 min.",
        )
        self.assertEqual(
            build_watch_prompt("github", "org/repo", "CI fails", 15),
            "Watch GitHub PR/CI (org/repo) and tell me when: CI fails. Check every 15 min.",
        )
        with self.assertRaises(ValueError):
            build_watch_prompt("unknown", "x", "y", 5)

    def test_reason_words_for_silent_green_and_unreadable(self) -> None:
        self.assertIn("Invite the bot there", reason_words("not_in_channel", platform="slack", target="#ops"))
        self.assertIn("Could not find org/repo", reason_words("not_found", platform="github", target="org/repo", family="pr_watch"))
        self.assertIn("Slack bot token was rejected", reason_words("invalid_auth", platform="slack"))
        self.assertIn("channels:history", reason_words("missing_scope"))
        self.assertIn("No GitHub bot token", reason_words("no_token", platform="github"))
        self.assertIn("Sign-in expired", reason_words("sign_in_expired"))
        self.assertIn("Obsidian vault path", reason_words("vault_missing"))


class WatchHealthAndFormattingTests(unittest.TestCase):
    def test_four_state_mapping_and_never_ran_copy(self) -> None:
        self.assertEqual(
            CONSUMER_HEALTH_STATES,
            ("needs_action", "retrying_transient", "healthy_quiet", "paused"),
        )
        self.assertEqual(set(CONSUMER_HEALTH_LABELS), set(CONSUMER_HEALTH_STATES))
        self.assertEqual(consumer_health_of({"health_state": "never_ran"}), "healthy_quiet")
        self.assertEqual(consumer_health_of({"health_state": "unreadable"}), "needs_action")
        self.assertEqual(consumer_health_of({"health_state": "retrying_transient"}), "retrying_transient")
        self.assertEqual(consumer_health_of({"health_state": "paused"}), "paused")

        never_job = {"id": "j1", "health_state": "never_ran", "execution_state": "no_recorded_execution"}
        self.assertTrue(is_never_ran(never_job))
        self.assertEqual(job_subtext(never_job), NEVER_RAN_SUBTEXT)
        self.assertEqual(NEVER_RAN_SUBTEXT, "No recorded runs yet")

        recovered_job = {
            "id": "j2",
            "health_state": "healthy_quiet",
            "last_status": "ok",
            "last_run_at": "2026-12-09T09:00:00Z",
            "last_error": "{'at': '2026-12-07', 'detail': 'older transient failure'}",
        }
        self.assertEqual(job_subtext(recovered_job), "Last run: 2026-12-09T09:00:00Z (ok)")

    def test_grouped_text_and_filters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hermes"
            _seed_multi_profile_hermes(root)
            proof = cron_proof_payload(root)
            view = build_watches_view(proof)
            self.assertEqual(view["counts"]["jobs"], 5)
            self.assertEqual(view["counts"]["needs_action"], 1)
            self.assertEqual(view["counts"]["retrying_transient"], 1)
            self.assertEqual(view["counts"]["healthy_quiet"], 2)
            self.assertEqual(view["counts"]["paused"], 1)
            self.assertEqual(view["counts"]["never_ran"], 3)
            self.assertEqual(view["counts"]["silent_green"], 1)

            text = format_watches_text(view, detail=True)
            self.assertIn("Needs your action (1):", text)
            self.assertIn("Retrying transiently (1):", text)
            self.assertIn("Healthy & quiet (2):", text)
            self.assertIn("Paused (1):", text)
            self.assertIn("Silent-green (error: not_in_channel):", text)
            self.assertIn("No recorded runs yet", text)
            self.assertIn("Recent runs: ex-1:ok", text)
            self.assertIn("Incident inc-1 [open/rate_limit]: HTTP 429", text)


class WatchesCliTests(unittest.TestCase):
    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = main(argv)
        return rc, out.getvalue(), err.getvalue()

    def test_detail_joins_intent_without_modifying_the_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hermes = root / "hermes"
            _seed_multi_profile_hermes(hermes)
            args = ["--omh-home", str(root / "omh"), "--hermes-home", str(hermes)]
            rc, out, err = self._run_cli(args + ["ops", "recurring-intent", "check daily", "--json"])
            self.assertEqual(rc, 0, err)
            intent_id = json.loads(out)["intent"]["intent_id"]
            rc, _, err = self._run_cli(args + ["ops", "recurring-intent-bind", intent_id,
                                              "--job-id", "watch-slack-ops", "--bound-by", "operator"])
            self.assertEqual(rc, 0, err)
            rc, out, err = self._run_cli(args + ["watches", "--detail"])
            self.assertEqual(rc, 0, err)
            self.assertIn(f"Recurring intent: {intent_id}", out)
            self.assertIn("Drift: silent_green_failure", out)
            self.assertNotIn(intent_id, self._run_cli(args + ["watches"])[1])
            self.assertNotIn("intent_links", self._run_cli(args + ["hermes", "cron-proof"])[1])

    def test_operator_dispatch_supports_profile_and_json_on_either_side(self) -> None:
        from unittest.mock import patch

        from omh.tui.watch_actions import WatchActionResult

        with tempfile.TemporaryDirectory() as tmp, patch("omh.tui.watch_actions.WatchActions") as adapter:
            root = Path(tmp)
            args = ["--omh-home", str(root / "omh"), "--hermes-home", str(root / "hermes"), "watches"]
            execute = adapter.return_value.execute
            execute.return_value = WatchActionResult("cancel", "agent", "job-1", None, "noop", False, 0, (), "No-op", "")
            for suffix in (["--profile", "agent", "--json", "cancel", "job-1"],
                           ["cancel", "agent:job-1", "--json"],
                           ["cancel", "job-1", "--profile", "agent", "--json"]):
                status, out, err = self._run_cli(args + suffix)
                self.assertEqual(status, 0, err)
                self.assertEqual(json.loads(out)["status"], "noop")
                execute.assert_called_with("cancel", "agent", "job-1", incident_id=None, foreground=False)
            execute.reset_mock()
            status, _, err = self._run_cli(args + ["run", "job-1"])
            self.assertNotEqual(status, 0)
            self.assertIn("--foreground", err)
            execute.assert_not_called()

    def test_omh_watches_text_json_and_filters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            omh_home = Path(tmp) / "omh"
            hermes_home = Path(tmp) / "hermes"
            _seed_multi_profile_hermes(hermes_home)

            rc, stdout, _ = self._run_cli(
                ["--omh-home", str(omh_home), "--hermes-home", str(hermes_home), "watches"]
            )
            self.assertEqual(rc, 0)
            self.assertIn("Needs your action (1):", stdout)
            self.assertIn("No recorded runs yet", stdout)
            self.assertIn("Invite the bot there", stdout)

            rc_json, json_out, _ = self._run_cli(
                [
                    "--omh-home",
                    str(omh_home),
                    "--hermes-home",
                    str(hermes_home),
                    "watches",
                    "--profile",
                    "research",
                    "--health",
                    "retrying_transient",
                    "--json",
                ]
            )
            self.assertEqual(rc_json, 0)
            payload = json.loads(json_out)
            self.assertEqual(payload["schema_version"], "omh_watches/v1")
            self.assertEqual(payload["counts"]["profiles"], 1)
            self.assertEqual(payload["counts"]["jobs"], 1)
            self.assertEqual(payload["groups"]["retrying_transient"][0]["id"], "pr-watch-core")

            rc_detail, detail_out, _ = self._run_cli(
                [
                    "--omh-home",
                    str(omh_home),
                    "--hermes-home",
                    str(hermes_home),
                    "watches",
                    "--detail",
                ]
            )
            self.assertEqual(rc_detail, 0)
            self.assertIn("Execution: ok | Delivery:", detail_out)

            rc_never, never_out, _ = self._run_cli(
                [
                    "--omh-home",
                    str(omh_home),
                    "--hermes-home",
                    str(hermes_home),
                    "watches",
                    "--health",
                    "never_ran",
                    "--json",
                ]
            )
            self.assertEqual(rc_never, 0)
            never_payload = json.loads(never_out)
            self.assertEqual(never_payload["counts"]["jobs"], 3)
            self.assertEqual(never_payload["counts"]["never_ran"], 3)

    def test_bare_cron_proof_stays_raw_json_and_text_flag_renders_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            omh_home = Path(tmp) / "omh"
            hermes_home = Path(tmp) / "hermes"
            _seed_multi_profile_hermes(hermes_home)

            rc_bare, bare_out, _ = self._run_cli(
                ["--omh-home", str(omh_home), "--hermes-home", str(hermes_home), "hermes", "cron-proof"]
            )
            self.assertEqual(rc_bare, 0)
            bare_payload = json.loads(bare_out)
            self.assertEqual(bare_payload["schema_version"], CRON_PROOF_SCHEMA)
            self.assertEqual(bare_payload["counts"]["jobs"], 5)

            rc_text, text_out, _ = self._run_cli(
                ["--omh-home", str(omh_home), "--hermes-home", str(hermes_home), "hermes", "cron-proof", "--text"]
            )
            self.assertEqual(rc_text, 0)
            self.assertIn("Needs your action (1):", text_out)
            self.assertIn("No recorded runs yet", text_out)

    def test_fast_dispatch_parity_for_watches(self) -> None:
        self.assertIn("watches", SUBCOMMAND_REGISTRARS)
        reg = registrar_for(["watches"])
        self.assertIsNotNone(reg)
        full_argv = ["watches", "--profile", "default", "--health", "needs_action", "--detail", "--json"]
        full_ns = vars(build_parser().parse_args(full_argv))
        fast_ns = vars(build_fast_parser(reg).parse_args(full_argv))
        self.assertEqual(fast_ns, full_ns)

        # Ensure `omh watches --help` takes fast path without importing `omh.commands.main`.
        probe = (
            "import sys, contextlib, io\n"
            "from omh.cli import main\n"
            "buf = io.StringIO()\n"
            "with contextlib.redirect_stdout(buf):\n"
            "    try:\n"
            "        main(['watches', '--help'])\n"
            "    except SystemExit as exc:\n"
            "        code = exc.code\n"
            "print('main_imported:', 'omh.commands.main' in sys.modules)\n"
            "sys.exit(code)\n"
        )
        env = os.environ.copy()
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        proc = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("main_imported: False", proc.stdout)


if __name__ == "__main__":
    unittest.main()
