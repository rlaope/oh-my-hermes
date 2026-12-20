"""Build one bounded Hermes Kanban request for an explicit, local background objective.

Only the terminal's and local desktop's existing Hermes clients run it. Never
turn a foreground conversation, an attachment or a model reply into a task.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re

from . import persistent, persistent_input, runtime_paths

_UNKNOWN = "No confirmed task receipt. Check Hermes Kanban before retrying."
_PROFILE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}")
_TASK = re.compile(r"t_[0-9a-f]{4,64}")
_STATES = frozenset({"triage", "todo", "ready", "running", "blocked", "scheduled", "done", "review", "archived"})
_GUIDANCE = (
    "This is one independent background objective. Stay within the request and normal approval rules. "
    "For code changes, use dag-ulw with independent read-only review and verification. "
    "Report checks and unresolved work. Block for missing access or a human decision. "
    "Do not start another persistent task or create recurring work.\n\nObjective:\n"
)


def prepare(hermes_home: str | Path, profile: str, session: str, objective: str) -> tuple[tuple[str, ...], str]:
    """Return argv after 'kanban' and the private stdin body. Repeating a request reuses the native card."""
    if not isinstance(session, str) or not session.strip() or not isinstance(profile, str) or not _PROFILE.fullmatch(profile):
        raise ValueError("A stored session and a known Hermes profile are required.")
    if (not isinstance(objective, str) or not objective.strip() or len(objective) > 4000
            or any(ord(char) < 32 and char not in "\n\r\t" for char in objective)):
        raise ValueError("Use /persistent background <objective> with 1 to 4000 characters.")
    if (os.environ.get("HERMES_KANBAN_TASK") or os.environ.get("HERMES_KANBAN_RUN_ID")
            or os.environ.get("OMH_ISOLATED_HERMES_DEPTH", "0") != "0"):
        raise ValueError("A delegated worker cannot start a persistent background task.")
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
    objective = objective.strip()
    binding = json.dumps([str(home), profile, session, objective], ensure_ascii=True)
    key = "omh-persistent-" + hashlib.sha256(binding.encode()).hexdigest()
    argv = ("create", "OMH Persistent " + key[-8:], "--body-file", "-", "--assignee", profile,
            "--workspace", "scratch", "--goal", "--goal-max-turns", str(limits["rounds"]),
            "--max-runtime", str(limits["minutes"] * 60), "--max-retries", "1",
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
    if not all(isinstance(name, str) and _PROFILE.fullmatch(name) for name in (profile, board)):
        return _UNKNOWN
    return (f"Hermes Kanban task {task} · {state}. You can close this window. Keep the gateway running. "
            "Files in the scratch workspace are deleted on completion. "
            f"Check with hermes -p {profile} kanban --board {board} show {task}. "
            "To hold a ready or running task, replace show with block.")
