"""The watch commands exercise the same minimal cron database and job file."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path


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
