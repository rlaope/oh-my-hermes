"""Build one bounded Hermes Kanban request for an explicit, local background objective.

Only the terminal's and local desktop's existing Hermes clients run it. Never
turn a foreground conversation, an attachment or a model reply into a task.
"""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

from . import kanban_board_reader, persistent, persistent_input, persistent_objectives, runtime_paths
from .sqlite_readonly import connect_readonly

_UNKNOWN = "No confirmed task receipt. Check Hermes Kanban before retrying."
RECEIPT = "Hermes Kanban task "  # how a confirmed card's line opens, and no other line does
_NO_TASK = "No matching persistent task could be confirmed. Check the task ID, board and profile."
_BOARD = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_PROFILE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}")
_TASK = re.compile(r"t_[0-9a-f]{4,64}")
_STATES = frozenset({"triage", "todo", "ready", "running", "blocked", "scheduled", "done", "review", "archived"})
_GUIDANCE = (
    "This is one independent background objective. Stay within the request and normal approval rules. "
    "For code changes, use dag-ulw with independent read-only review and verification. "
    "Report checks and unresolved work. Block for missing access or a human decision. "
    "Do not start another persistent task or create recurring work.\n\nObjective:\n"
)


def limits(hermes_home: str | Path) -> dict:
    """Re-read the current profile policy on enrollment, recovery and admission."""
    if persistent_input.policy(hermes_home) == "off":
        raise ValueError(persistent_input.DISABLED)
    home = Path(hermes_home)

    try:
        try:
            config = (home / "config.yaml").read_text(encoding="utf-8")
        except FileNotFoundError:
            config = ""
        enabled = runtime_paths.config_scalar_text(config, ("kanban", "dispatch_in_gateway"))
        limits = persistent._limits(home)
    except (OSError, ValueError, OverflowError):
        raise ValueError("Check the Hermes profile's Kanban and persistent limits.") from None
    if (os.environ.get("HERMES_KANBAN_DISPATCH_IN_GATEWAY", "").strip().lower() in ("0", "false", "no", "off")
            or (enabled is not None and enabled.lower() not in ("true", "yes", "on", "1"))):
        raise ValueError("The Hermes Kanban dispatcher is disabled in this profile.")
    if limits["spend"] is not None:
        raise ValueError("Background tasks cannot enforce the foreground spend limit. No task queued.")
    return limits


def outcome_limits(hermes_home: str | Path, budget_usd: float | None) -> dict:
    """An approved Outcome money budget is enforced by persistent_outcome.budget_hold, so it may cap a card.

    None = no money budget was set: the card is bounded by attempts and wall time. A profile spend cap is an
    explicit money budget that Kanban cannot record, so it still holds the card."""
    if budget_usd is None:
        caps = limits(hermes_home)
        return dict(caps, spend=None)
    if not isinstance(budget_usd, (int, float)) or budget_usd <= 0:
        raise ValueError("An approved positive Outcome budget is required.")
    try:
        limits(hermes_home)
    except ValueError as error:
        if "spend limit" not in str(error):
            raise
    return dict(persistent._limits(Path(hermes_home)), spend=float(budget_usd))


def prepare(hermes_home: str | Path, profile: str, session: str, objective: str, *,
            board: str = "default") -> tuple[tuple[str, ...], str]:
    """Return argv after 'kanban' and the private stdin body. Repeating a request reuses the native card."""
    if not isinstance(session, str) or not session.strip() or not isinstance(profile, str) or not _PROFILE.fullmatch(profile):
        raise ValueError("A stored session and a known Hermes profile are required.")
    if (not isinstance(objective, str) or not objective.strip() or len(objective) > 4000
            or any(ord(char) < 32 and char not in "\n\r\t" for char in objective)):
        raise ValueError("Use /persistent background <objective> with 1 to 4000 characters.")
    if (os.environ.get("HERMES_KANBAN_TASK") or os.environ.get("HERMES_KANBAN_RUN_ID")
            or os.environ.get("OMH_ISOLATED_HERMES_DEPTH", "0") != "0"):
        raise ValueError("A delegated worker cannot start a persistent background task.")
    home = Path(hermes_home)
    budget = limits(home)
    objective = objective.strip()
    binding = json.dumps([str(home), profile, session, objective], ensure_ascii=True)
    key = persistent_objectives.PREFIX + hashlib.sha256(binding.encode()).hexdigest()
    persistent_objectives.enrol(home, board, key, profile, session, _GUIDANCE + objective, budget)
    argv = ("create", "OMH Persistent " + key[-8:], "--body-file", "-", "--assignee", profile,
            "--workspace", "scratch", "--goal", "--goal-max-turns", str(budget["rounds"]),
            "--max-runtime", str(budget["minutes"] * 60), "--max-retries", "2",
            "--idempotency-key", key, "--json")
    return argv, _GUIDANCE + objective


def describe(stdout: str, returncode: int | None, *, profile: str, board: str) -> str:
    """Only report the returned card and its state, never a submitted objective or an inferred worker run."""
    if returncode != 0 or not isinstance(stdout, str) or len(stdout) > 131072:
        return _UNKNOWN
    try:
        row = json.loads(stdout)
    except (ValueError, RecursionError):
        return _UNKNOWN
    if not isinstance(row, dict):
        return _UNKNOWN
    task, state = row.get("id"), row.get("status")
    if not isinstance(task, str) or not _TASK.fullmatch(task) or not isinstance(state, str) or state not in _STATES:
        return _UNKNOWN
    if not isinstance(profile, str) or not _PROFILE.fullmatch(profile) or not isinstance(board, str) or not _BOARD.fullmatch(board):
        return _UNKNOWN
    return (f"{RECEIPT}{task} · {state}. You can close this window. Keep the gateway running. "
            f"Check progress from any local chat in this profile with /persistent status {task} {board}. "
            "Files in the scratch workspace are deleted on completion. "
            f"Check with hermes -p {profile} kanban --board {board} show {task}. "
            "To hold a ready or running task, replace show with block.")


def task_status(hermes_home: str | Path, profile: str, reference: str, *, board_root: Path) -> str:
    """Inspect a single bound card from another local session without claiming or resuming it."""
    home = Path(hermes_home)
    owner = home.name if home.parent.name == "profiles" else "default"
    if (profile != owner or not isinstance(reference, str) or not reference.strip()
            or any(os.environ.get(key) for key in ("HERMES_KANBAN_TASK", "HERMES_KANBAN_DB",
                    "HERMES_KANBAN_RUN_ID", "HERMES_DELEGATED_CHILD_CONTEXT", "HERMES_CRON_SESSION",
                    "_HERMES_CRON_WORKER_BOOT")) or os.environ.get("OMH_ISOLATED_HERMES_DEPTH", "0") != "0"):
        return _NO_TASK
    task, *parts = reference.split()
    if not _TASK.fullmatch(task) or len(parts) > 1:
        return _NO_TASK
    try:
        board = parts[0] if parts else kanban_board_reader.current_board(home)
        if not _BOARD.fullmatch(board):
            return _NO_TASK
        db = kanban_board_reader.kanban_db_path(home, board)
        root = Path(board_root).resolve()
        folder = root if board == "default" else root / "kanban" / "boards" / board
        if not db or db.resolve() != folder / "kanban.db" or not db.is_file():
            return _NO_TASK
        with closing(connect_readonly(db, timeout=0.25)) as connection:
            connection.execute("BEGIN")
            row = connection.execute(
                "SELECT idempotency_key, status, body FROM tasks WHERE id = ? AND assignee = ? "
                "AND goal_mode = 1 AND workspace_kind = 'scratch' AND length(CAST(body AS BLOB)) <= 20000",
                (task, profile)).fetchone()
            if not row or row[1] not in _STATES or not isinstance(row[0], str) or not isinstance(row[2], str):
                return _NO_TASK
            key, status, body = row
            record = persistent_objectives.snapshot(home, board, key)
            if (not record or record["profile"] != profile or record["body"] != persistent_objectives.digest(body)
                    or record["task_id"] not in ("", task)):
                return _NO_TASK
            if not record["task_id"]:
                # A new card can still be waiting for the first worker. Do not bind it on a read.
                if record["state"] != "queued" or connection.execute(
                        "SELECT id FROM tasks WHERE idempotency_key = ? LIMIT 2", (key,)).fetchall() != [(task,)]:
                    return _NO_TASK
    except (OSError, ValueError, RuntimeError, sqlite3.Error):
        return _NO_TASK
    state = record["state"]
    if status == "done" and state != "completed":
        state = "unverified"
    elif status == "blocked" and state not in ("stopped", "completed"):
        state = "paused"
    strategy = record["strategy"]
    if strategy not in ("initial", "isolate-regression", "change-design"):
        return _NO_TASK
    runs = record["runs"]
    targets = [run["unresolved"] for run in runs if "unresolved" in run and "successor" not in run]
    if any(not isinstance(ids, list) for ids in targets):
        return _NO_TASK
    detail = ""
    if targets and record.get("review") != "passed":
        detail = f" · criteria to recheck {sum(map(len, targets))}"
    return (f"Persistent task {task} · {state} · Kanban {status} · strategy {strategy} "
            f"· {record['turns']}/{record['max_turns']} turns · {record['attempts']}/2 replans "
            f"· sessions {len(record['sessions'])} · DAG runs {len(runs)}{detail}")
