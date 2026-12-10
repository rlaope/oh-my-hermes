"""Reproducible 10k+archive and multi-board fixture generator for Hermes Kanban.

Uses a disposable HERMES_HOME and Hermes' own schema/board helpers when
available, never touching the user's active ~/.hermes directory.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

DEFAULT_HERMES_REPO = Path.home() / ".hermes" / "workspace" / "full-kanban-hermes-baseline"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS tasks (
  id                   TEXT PRIMARY KEY,
  title                TEXT NOT NULL,
  body                 TEXT,
  assignee             TEXT,
  status               TEXT NOT NULL,
  priority             INTEGER DEFAULT 0,
  created_by           TEXT,
  created_at           INTEGER NOT NULL,
  started_at           INTEGER,
  completed_at         INTEGER,
  workspace_kind       TEXT NOT NULL DEFAULT 'scratch',
  workspace_path       TEXT,
  branch_name          TEXT,
  project_id           TEXT,
  claim_lock           TEXT,
  claim_expires        INTEGER,
  tenant               TEXT,
  result               TEXT,
  last_failure_error   TEXT,
  idempotency_key      TEXT,
  consecutive_failures INTEGER NOT NULL DEFAULT 0,
  worker_pid           INTEGER,
  worker_started_at    INTEGER,
  current_run_id       INTEGER,
  max_runtime_seconds  INTEGER,
  skills               TEXT,
  max_retries          INTEGER,
  model_override       TEXT,
  provider_override    TEXT,
  reasoning_effort     TEXT,
  completion_contract  TEXT,
  goal_mode            INTEGER NOT NULL DEFAULT 0,
  goal_max_turns       INTEGER,
  workflow_template_id TEXT,
  current_step_key     TEXT,
  step_started_at      INTEGER,
  scheduled_until      INTEGER,
  block_kind           TEXT
);

CREATE TABLE IF NOT EXISTS task_links (
  parent_id  TEXT NOT NULL,
  child_id   TEXT NOT NULL,
  PRIMARY KEY (parent_id, child_id)
);

CREATE TABLE IF NOT EXISTS task_comments (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id    TEXT NOT NULL,
  author     TEXT NOT NULL,
  body       TEXT NOT NULL,
  created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS task_events (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id    TEXT NOT NULL,
  run_id     INTEGER,
  kind       TEXT NOT NULL,
  payload    TEXT,
  created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS task_runs (
  id                  INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id             TEXT NOT NULL,
  profile             TEXT,
  step_key            TEXT,
  status              TEXT NOT NULL,
  claim_lock          TEXT,
  claim_expires       INTEGER,
  worker_pid          INTEGER,
  worker_started_at   INTEGER,
  max_runtime_seconds INTEGER,
  last_heartbeat_at   INTEGER,
  started_at          INTEGER NOT NULL,
  ended_at            INTEGER,
  outcome             TEXT,
  summary             TEXT,
  metadata            TEXT,
  error               TEXT
);

CREATE TABLE IF NOT EXISTS task_attachments (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id      TEXT NOT NULL,
  filename     TEXT NOT NULL,
  stored_path  TEXT NOT NULL,
  content_type TEXT,
  size         INTEGER NOT NULL DEFAULT 0,
  uploaded_by  TEXT,
  created_at   INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS kanban_notify_subs (
  task_id            TEXT NOT NULL,
  platform           TEXT NOT NULL,
  chat_id            TEXT NOT NULL,
  thread_id          TEXT NOT NULL DEFAULT '',
  user_id            TEXT,
  user_id_alt        TEXT,
  chat_type          TEXT,
  notifier_profile   TEXT,
  delivery_mode      TEXT NOT NULL DEFAULT 'notify',
  delivery_metadata  TEXT,
  created_at         INTEGER NOT NULL,
  last_event_id      INTEGER NOT NULL DEFAULT 0,
  last_ping_event_id INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (task_id, platform, chat_id, thread_id)
);
"""


@contextmanager
def disposable_hermes_env(hermes_home: Path) -> Iterator[dict[str, str]]:
    """Temporarily point HERMES_HOME at a disposable directory."""
    old_home = os.environ.get("HERMES_HOME")
    old_board = os.environ.get("HERMES_KANBAN_BOARD")
    os.environ["HERMES_HOME"] = str(hermes_home)
    os.environ.pop("HERMES_KANBAN_BOARD", None)
    try:
        yield dict(os.environ)
    finally:
        if old_home is None:
            os.environ.pop("HERMES_HOME", None)
        else:
            os.environ["HERMES_HOME"] = old_home
        if old_board is not None:
            os.environ["HERMES_KANBAN_BOARD"] = old_board


def _init_board_db(db_path: Path, hermes_repo: Path | None = None) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if hermes_repo and (hermes_repo / "hermes_cli/kanban_db.py").is_file():
        repo_str = str(hermes_repo)
        if repo_str not in sys.path:
            sys.path.insert(0, repo_str)
        from hermes_cli import kanban_db_connect as kbc  # type: ignore

        return kbc.connect(db_path=db_path)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA_SQL)
    return conn


def _create_profile_marker(hermes_home: Path, name: str) -> None:
    pdir = hermes_home / "profiles" / name
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "profile.yaml").write_text(f"name: {name}\n", encoding="utf-8")


def build_kanban_full_fixture(
    hermes_home: Path,
    *,
    total_default_tasks: int = 10050,
    archived_count: int = 750,
    hermes_repo: Path | None = DEFAULT_HERMES_REPO,
    now: int | None = None,
) -> dict[str, Any]:
    """Populate a disposable HERMES_HOME with 10k+archive and multi-board state.

    Returns a summary dict with exact counts and sentinel task IDs for D2/D4/D6/D9.
    """
    if total_default_tasks < archived_count + 200:
        raise ValueError("total_default_tasks must exceed archived_count + 200")
    base_ts = int(now or time.time()) - total_default_tasks * 10
    hermes_home.mkdir(parents=True, exist_ok=True)
    for prof in ("builder", "reviewer", "triage-bot"):
        _create_profile_marker(hermes_home, prof)

    boards_root = hermes_home / "kanban" / "boards"
    boards_root.mkdir(parents=True, exist_ok=True)
    (boards_root / "current").write_text("default\n", encoding="utf-8")

    # Board metadata files
    for slug, meta in (
        ("alpha-ops", {"slug": "alpha-ops", "name": "Alpha Ops", "description": "Secondary active board"}),
        ("beta-release", {"slug": "beta-release", "name": "Beta Release", "description": "Release verification board"}),
    ):
        bdir = boards_root / slug
        bdir.mkdir(parents=True, exist_ok=True)
        (bdir / "board.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    with disposable_hermes_env(hermes_home):
        conn = _init_board_db(hermes_home / "kanban.db", hermes_repo=hermes_repo)
        try:
            task_rows: list[tuple[Any, ...]] = []
            comment_rows: list[tuple[Any, ...]] = []
            event_rows: list[tuple[Any, ...]] = []
            run_rows: list[tuple[Any, ...]] = []
            link_rows: list[tuple[Any, ...]] = []

            # Distribute statuses deterministically; oldest rows include archived + done + sentinel needle.
            active_count = total_default_tasks - archived_count
            status_counts: dict[str, int] = {
                "archived": 0,
                "done": 0,
                "triage": 0,
                "todo": 0,
                "scheduled": 0,
                "ready": 0,
                "running": 0,
                "blocked": 0,
                "review": 0,
            }

            for idx in range(total_default_tasks):
                tid = f"t-{idx + 1:05d}"
                created_at = base_ts + idx * 10
                title = f"Fixture ticket {idx + 1:05d}"
                body = f"Body for {tid}"
                assignee: str | None = "builder"
                priority = idx % 4
                block_kind: str | None = None
                scheduled_until: int | None = None
                claim_lock: str | None = None
                claim_expires: int | None = None
                started_at: int | None = None
                completed_at: int | None = None
                result: str | None = None

                if idx == 0:
                    status = "archived"
                    title = "Oldest archived needle beyond 500"
                    completed_at = created_at + 5
                    result = "Archived historical outcome"
                elif idx == 1:
                    status = "todo"
                    title = "Oldest open needle beyond 500"
                    assignee = None
                elif idx <= archived_count:
                    status = "archived"
                    completed_at = created_at + 5
                    result = "Archived batch result"
                else:
                    rel = idx - archived_count
                    if rel < 50:
                        status = "review"
                        assignee = "reviewer" if rel % 2 == 0 else "builder"
                        title = f"Review ticket {idx + 1:05d} ({'active-reviewer' if rel % 2 == 0 else 'parked'})"
                    elif rel < 100:
                        status = "blocked"
                        kind_cycle = ("needs_input", "capability", "dependency", "transient")
                        block_kind = kind_cycle[rel % 4]
                        title = f"Blocked ({block_kind}) ticket {idx + 1:05d}"
                    elif rel < 130:
                        status = "scheduled"
                        scheduled_until = base_ts + total_default_tasks * 10 + 3600
                    elif rel < 150:
                        status = "running"
                        claim_lock = f"run-lock-{idx + 1}"
                        claim_expires = base_ts + total_default_tasks * 10 + 900
                        started_at = created_at + 2
                    elif rel < 200:
                        status = "ready"
                    elif rel < 250:
                        status = "triage"
                        assignee = None
                    elif rel < active_count - 1500:
                        status = "done"
                        completed_at = created_at + 5
                        result = "Completed"
                    else:
                        status = "todo"

                status_counts[status] += 1
                task_rows.append((
                    tid, title, body, assignee, status, priority, "fixture", created_at,
                    started_at, completed_at, "scratch", None, None, None,
                    claim_lock, claim_expires, "fixture", result, None, 0,
                    None, None, None, None, None, None, None, None, None, 0, None,
                    None, None, scheduled_until, block_kind,
                ))

            with conn:
                conn.executemany(
                    """
                    INSERT INTO tasks (
                        id, title, body, assignee, status, priority, created_by, created_at,
                        started_at, completed_at, workspace_kind, workspace_path, branch_name, project_id,
                        claim_lock, claim_expires, tenant, result, idempotency_key, consecutive_failures,
                        worker_pid, worker_started_at, max_runtime_seconds, skills, max_retries,
                        model_override, provider_override, reasoning_effort, completion_contract,
                        goal_mode, goal_max_turns, workflow_template_id, current_step_key,
                        scheduled_until, block_kind
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?
                    )
                    """,
                    task_rows,
                )

                # Add sample parent-child links, comments, runs, events, and an attachment on sentinel tasks
                parent_id = f"t-{archived_count + 1:05d}"
                child_id = f"t-{archived_count + 2:05d}"
                link_rows.append((parent_id, child_id))
                conn.executemany("INSERT INTO task_links (parent_id, child_id) VALUES (?, ?)", link_rows)

                for i, tid in enumerate(("t-00001", "t-00002", parent_id, child_id)):
                    comment_rows.append((tid, "operator", f"Seeded note {i + 1} on {tid}", base_ts + i))
                    run_rows.append((
                        tid, "builder", None, "done", None, None, None, None, None,
                        None, base_ts + i, base_ts + i + 3, "completed", f"Run summary for {tid}",
                        None, None,
                    ))
                    event_rows.append((tid, i + 1, "created", json.dumps({"fixture": True}), base_ts + i))

                conn.executemany(
                    "INSERT INTO task_comments (task_id, author, body, created_at) VALUES (?, ?, ?, ?)",
                    comment_rows,
                )
                conn.executemany(
                    """
                    INSERT INTO task_runs (
                        task_id, profile, step_key, status, claim_lock, claim_expires,
                        worker_pid, worker_started_at, max_runtime_seconds, last_heartbeat_at,
                        started_at, ended_at, outcome, summary, metadata, error
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    run_rows,
                )
                conn.executemany(
                    "INSERT INTO task_events (task_id, run_id, kind, payload, created_at) VALUES (?, ?, ?, ?, ?)",
                    event_rows,
                )
                att_dir = boards_root / "default" / "attachments" / "t-00001"
                att_dir.mkdir(parents=True, exist_ok=True)
                att_file = att_dir / "note.txt"
                att_file.write_text("Seeded attachment note\n", encoding="utf-8")
                conn.execute(
                    "INSERT INTO task_attachments (task_id, filename, stored_path, content_type, size, uploaded_by, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ("t-00001", "note.txt", str(att_file), "text/plain", att_file.stat().st_size, "operator", base_ts),
                )
        finally:
            conn.close()

        # Populate secondary active boards and archived board
        for slug, count in (("alpha-ops", 15), ("beta-release", 10)):
            bconn = _init_board_db(boards_root / slug / "kanban.db", hermes_repo=hermes_repo)
            try:
                with bconn:
                    bconn.executemany(
                        "INSERT INTO tasks (id, title, body, assignee, status, priority, created_by, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        [
                            (
                                f"{slug[:2]}-{i + 1:03d}",
                                f"{slug} task {i + 1}",
                                f"Task on {slug}",
                                "builder",
                                "review" if i == 0 else ("blocked" if i == 1 else "ready"),
                                1,
                                "fixture",
                                base_ts + i,
                            )
                            for i in range(count)
                        ],
                    )
            finally:
                bconn.close()

        live_legacy_dir = boards_root / "legacy-board"
        live_legacy_dir.mkdir(parents=True, exist_ok=True)
        (live_legacy_dir / "board.json").write_text(
            json.dumps({"slug": "legacy-board", "name": "Legacy Board"}, indent=2),
            encoding="utf-8",
        )
        aconn = _init_board_db(live_legacy_dir / "kanban.db", hermes_repo=hermes_repo)
        try:
            with aconn:
                aconn.execute(
                    "INSERT INTO tasks (id, title, body, assignee, status, priority, created_by, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    ("lg-001", "Legacy archived board task", "Historical", None, "archived", 0, "fixture", base_ts),
                )
        finally:
            aconn.close()
        (live_legacy_dir / "board.json").write_text(
            json.dumps({"slug": "legacy-board", "name": "Legacy Board", "archived": True}, indent=2),
            encoding="utf-8",
        )
        arch_parent = boards_root / "_archived"
        arch_parent.mkdir(parents=True, exist_ok=True)
        live_legacy_dir.rename(arch_parent / "legacy-board")

    return {
        "hermes_home": str(hermes_home),
        "boards": ["default", "alpha-ops", "beta-release"],
        "archived_boards": ["legacy-board"],
        "default_total_tasks": total_default_tasks,
        "status_counts": status_counts,
        "sentinels": {
            "oldest_archived": "t-00001",
            "oldest_open_todo": "t-00002",
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build disposable 10k+archive multi-board Kanban fixture.")
    parser.add_argument("--out", type=Path, default=None, help="Disposable HERMES_HOME output path (temp dir if omitted)")
    parser.add_argument("--total", type=int, default=10050, help="Total tasks on default board")
    parser.add_argument("--archived", type=int, default=750, help="Archived tasks on default board")
    parser.add_argument("--hermes-repo", type=Path, default=DEFAULT_HERMES_REPO)
    args = parser.parse_args(argv)

    out_dir = args.out or Path(tempfile.mkdtemp(prefix="omh-kanban-fixture-"))
    summary = build_kanban_full_fixture(
        out_dir,
        total_default_tasks=args.total,
        archived_count=args.archived,
        hermes_repo=args.hermes_repo,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
