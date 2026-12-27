"""Tests for `omh.workflows.watch_remediation`, `KanbanClient` triage ticket creation, and `omh watches remediate`."""

from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import subprocess
import tempfile
from typing import Any
import unittest
from pathlib import Path
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from omh.commands.main import build_parser, main  # noqa: E402
from omh.tui.kanban_actions import (  # noqa: E402
    GATEWAY_MARKERS,
    WORKER_FENCE_VARS,
    KanbanClient,
    KanbanError,
    RefreshRequired,
)
from omh.workflows.watch_remediation import (  # noqa: E402
    REMEDIATION_STATE_PREPARED,
    REMEDIATION_STATE_TICKET_CREATED,
    REMEDIATION_STATE_TICKET_DEDUPLICATED,
    WATCH_REMEDIATION_SCHEMA,
    WatchRemediationError,
    parse_watch_target,
    prepare_watch_remediation,
    remediate_watch,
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


def _create_projects_db(path: Path, *, project_id: str, slug: str, primary_path: str, archived: int = 0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute(
        """
        CREATE TABLE projects (
            id TEXT PRIMARY KEY,
            slug TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            board_slug TEXT,
            primary_path TEXT,
            created_at INTEGER NOT NULL,
            archived INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute(
        "INSERT INTO projects (id, slug, name, board_slug, primary_path, created_at, archived) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (project_id, slug, slug.title(), "default", primary_path, 1700000000, archived),
    )
    conn.commit()
    conn.close()


def _create_kanban_db(path: Path, *, existing_id: str | None = None, idempotency_key: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(str(path))
    conn.execute(
        """
        CREATE TABLE tasks (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            body TEXT,
            assignee TEXT,
            status TEXT NOT NULL,
            block_kind TEXT,
            claim_lock TEXT,
            worker_pid INTEGER,
            current_run_id TEXT,
            model_override TEXT,
            provider_override TEXT,
            idempotency_key TEXT,
            workspace_kind TEXT,
            workspace_path TEXT,
            branch_name TEXT,
            project_id TEXT,
            created_at INTEGER NOT NULL DEFAULT 1700000000
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE task_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            payload TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE task_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            summary TEXT,
            started_at INTEGER,
            ended_at INTEGER
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE task_comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            author TEXT,
            body TEXT,
            created_at INTEGER
        )
        """
    )
    if existing_id:
        conn.execute(
            "INSERT INTO tasks (id, title, status, idempotency_key, workspace_kind, project_id) "
            "VALUES (?, ?, 'triage', ?, 'worktree', 'proj_1')",
            (existing_id, "Existing triage ticket", idempotency_key),
        )
    conn.commit()
    conn.close()


def _seed_watch_fixture(
    hermes_home: Path,
    *,
    profile: str = "default",
    job_id: str = "pr_watch_1",
    with_incident: bool = True,
    with_execution: bool = True,
) -> Path:
    prof_home = hermes_home if profile == "default" else hermes_home / "profiles" / profile
    cron_dir = prof_home / "cron"
    cron_dir.mkdir(parents=True, exist_ok=True)
    if profile != "default":
        (prof_home / "config.yaml").write_text("model: test\n", encoding="utf-8")
    (cron_dir / "jobs.json").write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "id": job_id,
                        "name": "PR Watch #1",
                        "enabled": True,
                        "schedule": "every 5m",
                        "deliver": "slack:#ops",
                        "monitor_script": "scripts/pr_watch.py",
                        "last_status": "error",
                        "last_run_at": "2026-12-10T10:00:00Z",
                        "failure_streak": 2,
                        "last_error": "channel_not_found",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    conn = _create_executions_db(cron_dir / "executions.db")
    if with_execution:
        conn.execute(
            "INSERT INTO executions (id, job_id, status, claimed_at, started_at, finished_at, error) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("exec_99", job_id, "failed", "2026-12-10T10:00:00Z", "2026-12-10T10:00:01Z", "2026-12-10T10:00:05Z", "channel_not_found"),
        )
    if with_incident:
        conn.execute(
            "INSERT INTO cron_incidents (id, job_id, error_sig, state, failure_type, first_seen_at, last_seen_at, error) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("inc_42", job_id, "sig1", "open", "delivery", "2026-12-10T10:00:05Z", "2026-12-10T10:05:05Z", "channel_not_found"),
        )
    conn.commit()
    conn.close()
    return prof_home


class WatchRemediationTests(unittest.TestCase):
    def test_parse_watch_target_accepts_profile_and_default(self) -> None:
        self.assertEqual(parse_watch_target("ops-bot:pr_watch_1"), ("ops-bot", "pr_watch_1"))
        self.assertEqual(parse_watch_target("pr_watch_1"), ("default", "pr_watch_1"))
        for bad in ("", "a:b:c", "../evil:job", "default:bad/job", "default:job\x00"):
            with self.assertRaises(WatchRemediationError):
                parse_watch_target(bad)

    def test_prepare_watch_remediation_dry_run_is_zero_subprocess_and_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hermes"
            omh_home = Path(tmp) / "omh"
            _seed_watch_fixture(root, profile="ops-bot", job_id="pr_watch_1", with_incident=True)

            intents_dir = omh_home / "hermes-ops" / "recurring-intents" / "intents"
            intents_dir.mkdir(parents=True, exist_ok=True)
            (intents_dir / "intent-1.json").write_text(
                json.dumps(
                    {
                        "intent_id": "intent-1",
                        "title": "Watch PR #1",
                        "cron_binding": {"profile": "ops-bot", "job_id": "pr_watch_1"},
                    }
                ),
                encoding="utf-8",
            )

            with patch("subprocess.run", side_effect=AssertionError("dry-run must not spawn subprocess")):
                packet = prepare_watch_remediation(
                    root,
                    "ops-bot:pr_watch_1",
                    board="eng",
                    project="omh",
                    assignee="ops-bot",
                    omh_home=omh_home,
                )

            self.assertEqual(packet["schema_version"], WATCH_REMEDIATION_SCHEMA)
            self.assertEqual(packet["state"], REMEDIATION_STATE_PREPARED)
            self.assertTrue(packet["prepared_only"])
            self.assertFalse(packet["ticket_created"])
            self.assertFalse(packet["dispatched"])
            self.assertFalse(packet["merged"])
            self.assertEqual(packet["idempotency_key"], "watch-remediate:ops-bot:pr_watch_1:inc_42")
            self.assertEqual(packet["launch_hint"]["command"], "omh -w")
            self.assertIn("never claim a run from inferred or silent-green signals", packet["prompt"])
            self.assertEqual(packet["bound_intent"]["intent_id"], "intent-1")
            argv = packet["kanban_recipe"]["argv"]
            self.assertIn("--workspace", argv)
            self.assertIn("worktree", argv)
            self.assertIn("--triage", argv)
            self.assertIn("--idempotency-key", argv)
            self.assertIn("watch-remediate:ops-bot:pr_watch_1:inc_42", argv)

    def test_idempotency_key_falls_back_to_execution_when_no_incident(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hermes"
            _seed_watch_fixture(root, profile="default", job_id="job_a", with_incident=False, with_execution=True)
            packet = prepare_watch_remediation(root, "job_a")
            self.assertEqual(packet["idempotency_key"], "watch-remediate:default:job_a:exec_99")

    def test_worker_fence_env_vars_all_refused(self) -> None:
        for var in WORKER_FENCE_VARS:
            client = KanbanClient({"HERMES_HOME": "/tmp/nonexistent", var: "1"})
            self.assertTrue(client.fenced, f"{var} should fence KanbanClient")
            with self.assertRaises(KanbanError):
                client.validate_worktree_board_and_project("default")

    def test_project_and_board_validation_refuses_unknown_project_or_unanchored_board(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hermes"
            repo = Path(tmp) / "repo"
            repo.mkdir()
            _create_projects_db(root / "projects.db", project_id="proj_1", slug="omh", primary_path=str(repo))
            _create_kanban_db(root / "kanban.db")

            client = KanbanClient({"HERMES_HOME": str(root), "HERMES_KANBAN_HOME": str(root)})
            with self.assertRaisesRegex(KanbanError, "was not found or is archived"):
                client.validate_worktree_board_and_project("default", project="missing-proj")

            with self.assertRaisesRegex(KanbanError, "no linked project or default_workdir"):
                client.validate_worktree_board_and_project("default")

            with self.assertRaisesRegex(KanbanError, "was not found"):
                client.validate_worktree_board_and_project("nonexistent-board", project="omh")

            ok = client.validate_worktree_board_and_project("default", project="omh")
            self.assertEqual(ok["project_id"], "proj_1")
            self.assertEqual(ok["repo_path"], str(repo))

    def test_project_resolution_prefers_exact_id_and_refuses_archived_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            other = root / "other"
            repo.mkdir()
            other.mkdir()
            _create_kanban_db(root / "kanban.db")
            _create_projects_db(root / "projects.db", project_id="slug-owner", slug="match", primary_path=str(other))
            with contextlib.closing(sqlite3.connect(root / "projects.db")) as conn, conn:
                conn.execute(
                    "INSERT INTO projects (id, slug, name, board_slug, primary_path, created_at, archived) "
                    "VALUES ('match', 'canonical', 'Exact', 'default', ?, 1700000000, 0)", (str(repo),),
                )
            client = KanbanClient(environ={"HERMES_HOME": str(root), "HERMES_KANBAN_HOME": str(root)})
            self.assertEqual(client.validate_worktree_board_and_project("default", project="match")["project_id"], "match")
            with contextlib.closing(sqlite3.connect(root / "projects.db")) as conn, conn:
                conn.execute("UPDATE projects SET archived = 1 WHERE id = 'match'")
            with self.assertRaisesRegex(KanbanError, "not found or is archived"):
                client.validate_worktree_board_and_project("default", project="match")

    def test_default_board_metadata_is_read_where_hermes_writes_it(self) -> None:
        # Hermes keeps the default board's board.json at <root>/kanban/boards/default/, not beside <root>/kanban.db.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hermes"
            repo = Path(tmp) / "repo"
            repo.mkdir()
            _create_kanban_db(root / "kanban.db")
            meta = root / "kanban" / "boards" / "default" / "board.json"
            meta.parent.mkdir(parents=True)
            meta.write_text(json.dumps({"default_workdir": str(repo)}), encoding="utf-8")
            client = KanbanClient({"HERMES_HOME": str(root), "HERMES_KANBAN_HOME": str(root)})
            ok = client.validate_worktree_board_and_project("default")
            self.assertEqual(ok["source"], "board_default_workdir")
            self.assertEqual(ok["repo_path"], str(repo))

    def test_unreadable_projects_db_refuses_without_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hermes"
            root.mkdir()
            _create_kanban_db(root / "kanban.db")
            (root / "projects.db").write_bytes(b"not a sqlite database" * 64)
            client = KanbanClient({"HERMES_HOME": str(root), "HERMES_KANBAN_HOME": str(root)})
            with (
                patch("omh.tui.kanban_actions.subprocess.run", side_effect=AssertionError("must not spawn")),
                self.assertRaisesRegex(KanbanError, "Could not read Hermes project or board metadata"),
            ):
                client.create_triage_worktree_ticket(
                    board="default",
                    title="Test",
                    body="Body",
                    idempotency_key="watch-remediate:default:j1:inc_1",
                    project="omh",
                )

    def test_create_triage_worktree_ticket_scrubs_gateway_and_detects_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hermes"
            repo = Path(tmp) / "repo"
            repo.mkdir()
            _seed_watch_fixture(root, profile="ops-bot", job_id="pr_watch_1", with_incident=True)
            _create_projects_db(root / "projects.db", project_id="proj_1", slug="omh", primary_path=str(repo))
            _create_kanban_db(root / "kanban.db")

            fake_hermes = Path(tmp) / "bin" / "hermes"
            captured: dict[str, Any] = {}
            filed_before: list[str] = []

            def _fake_run(argv, **kwargs):
                captured["argv"] = argv
                captured["env"] = kwargs["env"]
                captured["input"] = kwargs["input"]
                captured["timeout"] = kwargs["timeout"]
                return subprocess.CompletedProcess(
                    argv,
                    0,
                    stdout=json.dumps(
                        {
                            "id": "t_1234abcd",
                            "status": "triage",
                            "workspace_kind": "worktree",
                            "workspace_path": str(repo / ".worktrees" / "t_1234abcd"),
                            "branch_name": "wt/omh-t_1234abcd",
                            "project_id": "proj_1",
                            "assignee": "ops-bot",
                            # Hermes answers with the card's own author: the older card keeps the one it was filed with.
                            "created_by": filed_before[0] if filed_before else argv[argv.index("--created-by") + 1],
                        }
                    ),
                    stderr="",
                )

            base_env = {
                "PATH": str(fake_hermes.parent),
                "HERMES_HOME": str(root),
                "HERMES_KANBAN_HOME": str(root),
                **{m: "1" for m in GATEWAY_MARKERS},
            }
            with (
                patch("omh.tui.kanban_actions.shutil.which", return_value=str(fake_hermes)) as discover,
                patch("omh.tui.kanban_actions.subprocess.run", side_effect=_fake_run),
            ):
                packet = remediate_watch(
                    root,
                    "ops-bot:pr_watch_1",
                    board="default",
                    assignee="ops-bot",
                    project="omh",
                    create_ticket=True,
                    environ=base_env,
                )

            discover.assert_called_once_with("hermes", path=base_env["PATH"])
            self.assertEqual(captured["argv"][0], str(fake_hermes))
            self.assertEqual(packet["state"], REMEDIATION_STATE_TICKET_CREATED)
            self.assertTrue(packet["ticket_created"])
            self.assertFalse(packet["deduplicated"])
            self.assertEqual(packet["ticket"]["task_id"], "t_1234abcd")
            self.assertEqual(captured["timeout"], 30)
            self.assertIn("--triage", captured["argv"])
            self.assertEqual(captured["argv"][captured["argv"].index("--project") + 1], "proj_1")
            self.assertIn("--body-file", captured["argv"])
            self.assertIn("-", captured["argv"])
            for marker in GATEWAY_MARKERS:
                self.assertNotIn(marker, captured["env"])

            # Now seed the existing task with the same idempotency_key to verify deduplication reporting.
            filed_before.append("user")
            _create_kanban_db(
                root / "kanban.db",
                existing_id="t_1234abcd",
                idempotency_key="watch-remediate:ops-bot:pr_watch_1:inc_42",
            )
            with (
                patch("omh.tui.kanban_actions.shutil.which", return_value=str(fake_hermes)),
                patch("omh.tui.kanban_actions.subprocess.run", side_effect=_fake_run),
            ):
                dedup = remediate_watch(
                    root,
                    "ops-bot:pr_watch_1",
                    board="default",
                    assignee="ops-bot",
                    project="omh",
                    create_ticket=True,
                    environ=base_env,
                )
            self.assertEqual(dedup["state"], REMEDIATION_STATE_TICKET_DEDUPLICATED)
            self.assertFalse(dedup["ticket_created"])
            self.assertTrue(dedup["deduplicated"])

    def test_timeout_raises_refresh_required(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hermes"
            repo = Path(tmp) / "repo"
            repo.mkdir()
            _create_projects_db(root / "projects.db", project_id="proj_1", slug="omh", primary_path=str(repo))
            _create_kanban_db(root / "kanban.db")
            fake_hermes = Path(tmp) / "bin" / "hermes"
            client = KanbanClient({"PATH": str(fake_hermes.parent), "HERMES_HOME": str(root), "HERMES_KANBAN_HOME": str(root)})
            with (
                patch("omh.tui.kanban_actions.shutil.which", return_value=str(fake_hermes)),
                patch(
                    "omh.tui.kanban_actions.subprocess.run",
                    side_effect=subprocess.TimeoutExpired(cmd="hermes", timeout=30),
                ),
            ):
                with self.assertRaises(RefreshRequired):
                    client.create_triage_worktree_ticket(
                        board="default",
                        title="Test",
                        body="Body",
                        idempotency_key="watch-remediate:default:j1:inc_1",
                        project="omh",
                    )

    def test_cli_watches_and_watches_remediate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hermes"
            omh_home = Path(tmp) / "omh"
            _seed_watch_fixture(root, profile="default", job_id="pr_watch_1")

            # Bare `omh watches --json` still works.
            out_watches = io.StringIO()
            with contextlib.redirect_stdout(out_watches):
                rc = main(["--hermes-home", str(root), "--omh-home", str(omh_home), "watches", "--json"])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out_watches.getvalue())["schema_version"], "omh_watches/v1")

            # `omh watches remediate` defaults to dry-run (`prepared_not_observed`).
            out_rem = io.StringIO()
            with patch("subprocess.run", side_effect=AssertionError("CLI default must be dry-run")), contextlib.redirect_stdout(out_rem):
                rc_rem = main(
                    [
                        "--hermes-home",
                        str(root),
                        "--omh-home",
                        str(omh_home),
                        "watches",
                        "remediate",
                        "default:pr_watch_1",
                        "--json",
                    ]
                )
            self.assertEqual(rc_rem, 0)
            payload = json.loads(out_rem.getvalue())
            self.assertEqual(payload["schema_version"], WATCH_REMEDIATION_SCHEMA)
            self.assertEqual(payload["state"], REMEDIATION_STATE_PREPARED)

            # `--dry-run` and `--create-ticket` are mutually exclusive.
            parser = build_parser()
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc_info:
                parser.parse_args(["watches", "remediate", "default:pr_watch_1", "--dry-run", "--create-ticket"])
            self.assertEqual(exc_info.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
