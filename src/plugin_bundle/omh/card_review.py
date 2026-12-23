"""One line on a finished Kanban card: which model wrote it, which reviewed it, and whether that was independent.

Off unless ``plugins.entries.omh.settings.card_review`` is ``on``. When a card
closes, by any path that fires Hermes' ``kanban_task_completed``, the line goes
on it as a comment. Comments wake nobody and send no message.

Everything comes from what Hermes recorded, never from what a model said: the
card's runs, their worker sessions and every session delegated from those, and
the model of each API call (``session_model_usage``). The delegation ledger only
tells what a child was for: a DAG review node, a review route, or a goal that
opens with "Review" and edited no file. A child it does not know counts as a
writer and a session without a recorded call has an unknown model, so a gap in
the records can read "not independent" but never "independent".
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from pathlib import Path
import re
import sqlite3
from typing import Any, Final

from . import dag_run, runtime_paths
from .delegation_ledger import child_title
from .engagement_nudges import FILE_MUTATING_TOOLS
from .kanban_board_reader import _close_connections, _task_worker_usage, _worker_state_db, conversation_session_ids, hermes_root
from .sqlite_readonly import connect_readonly
from .tools import dag_tool

SETTING: Final = "card_review"
_LOG = logging.getLogger("omh.card_review")
_CAN_WRITE: Final = FILE_MUTATING_TOOLS | {"terminal", "execute_code"}
_UNKNOWN: Final = "an unknown model"
# One model under several ids: a provider path, a Bedrock region and vendor, a dated or versioned build, a `:free` tag.
_ID_PREFIX: Final = re.compile(r"^(?:.*/)?(?:[a-z]+\.)*")
_ID_SUFFIX: Final = re.compile(r"(?:[-@]20\d{6})?(?:-v\d+)?(?::[\w-]+)?$")


def _same_id(model: str) -> str:
    return _ID_SUFFIX.sub("", _ID_PREFIX.sub("", model.casefold())).replace(".", "-")


def _rows(home: Path, sql: str, ids: Iterable[str]) -> set[str]:
    ids = sorted(ids)
    connection = connect_readonly(home / "state.db", timeout=2.0)
    try:
        return {str(row[0]) for row in connection.execute(sql.format(",".join("?" * len(ids))), ids) if row[0]}
    finally:
        connection.close()


def _models(home: Path, segments: Iterable[str]) -> set[str]:
    """The models that answered in one conversation; auxiliary calls (compression, titles) wrote nothing."""
    return _rows(home, "SELECT DISTINCT model FROM session_model_usage WHERE session_id IN ({}) "
                       "AND COALESCE(task, '') = ''", segments) or {_UNKNOWN}


def _delegated(home: Path, segments: set[str]) -> list[set[str]]:
    """Every conversation delegated from these sessions, nested ones too, each as its segments."""
    found: list[set[str]] = []
    seen, frontier = set(segments), set(segments)
    while frontier:
        children = _rows(home, "SELECT id FROM sessions WHERE json_extract(model_config, '$._delegate_from') IN ({})",
                         frontier) - seen
        frontier = set()
        for child in sorted(children):
            if child not in seen:
                found.append({child, *conversation_session_ids(home, child)} - segments)
                seen |= found[-1]
                frontier |= found[-1]
    return found


def _role(child: dict[str, Any] | None, omh_home: Path, segments: list[str]) -> str:
    """What a child did for the card: ``review``, ``write``, or "" for neither."""
    if child is None:
        return "write"
    stop = child.get("stop") or {}
    binding = child.get("dag") or {}
    found = dag_tool._find(omh_home, segments, binding["run"]) if binding else None
    node = next((item for item in found[0]["nodes"] if item["id"] == binding["node"]), None) if found else None
    tools = (stop.get("tools") or {}).keys()
    review = (dag_run.node_role(node) == "review" if node else not FILE_MUTATING_TOOLS & tools and (
        child["route"].get("category") in dag_run.REVIEW_CATEGORIES
        or str((child.get("observed_route") or {}).get("label", "")).startswith("omh:reviewer")
        or dag_run.leading_check_role(child_title(child["subagent_id"])) == "review"))
    if review:
        return "review" if stop.get("status") == "completed" else ""
    if node and (node.get("read_only") or dag_run.node_role(node) != "build"):
        return ""
    return "write" if not tools or _CAN_WRITE & tools else ""


def review_line(task_id: str, runs: Iterable[Any], review_runs: set[int | None], hermes_home: Path, omh_home: Path) -> str:
    """``Written by A · reviewed by B · independent`` from the card's runs, or ``not independent`` for any gap."""
    root = hermes_root(hermes_home)
    connections: dict[Path, sqlite3.Connection | None] = {}
    writers: list[set[str]] = []
    reviews: list[set[str]] = []
    try:
        for run in runs:
            usage = _task_worker_usage(
                {"id": task_id, "assignee": run.profile, "run_metadata": json.dumps(run.metadata or {}),
                 "workspace_path": "", "run_started_at": run.started_at, "started_at": run.started_at},
                root=root, connections=connections)
            state_db = _worker_state_db(root, run.profile or "")
            if usage is None or state_db is None:
                if run.worker_pid is not None:  # a worker ran and left no session; without one a person closed the card
                    writers.append({_UNKNOWN})
                continue
            home = state_db.parent
            segments = {usage["session_id"], *conversation_session_ids(home, usage["session_id"])}
            if run.id not in review_runs:
                writers.append(_models(home, segments))
            elif run.outcome == "completed":
                reviews.append(_models(home, segments))
            ledger = {item["child_session_id"]: item for item in dag_tool._children(omh_home, sorted(segments), home)}
            for child in _delegated(home, segments):
                role = _role(next((ledger[item] for item in child if item in ledger), None), omh_home, sorted(segments))
                if role:
                    (reviews if role == "review" else writers).append(_models(home, child))
    finally:
        _close_connections(connections)
    wrote = set().union(*writers) or {_UNKNOWN}
    ids = {_same_id(model) for model in wrote}
    independent = _UNKNOWN not in wrote and any(
        _UNKNOWN not in models and not ids & {_same_id(model) for model in models} for models in reviews)
    reviewed = f"reviewed by {', '.join(sorted(set().union(*reviews)))}" if reviews else "no review on record"
    return f"Written by {', '.join(sorted(wrote))} · {reviewed} · {'independent' if independent else 'not independent'}"


def note_finished_card(task_id: str, board: str) -> None:
    """Put the line on a card that just closed (`hooks.ecosystem_hooks`). A failure is logged, never raised."""
    try:
        hermes_home = runtime_paths.plugin_home(hermes=True)
        config = (hermes_home / "config.yaml").read_text(encoding="utf-8")
        if str(runtime_paths.plugin_setting_text(config, SETTING)).strip().lower() not in {"1", "true", "on", "yes"}:
            return
        from hermes_cli import kanban_db, kanban_db_connect  # Hermes host modules, not bundle siblings
        with kanban_db_connect.connect_closing(board=board or None) as connection:
            task = kanban_db.get_task(connection, task_id)
            if task is None or task.status != "done":
                return
            review_runs = {event.run_id for event in kanban_db.list_events(connection, task_id)
                           if event.kind == "claimed" and (event.payload or {}).get("source_status") == "review"}
            line = review_line(task_id, kanban_db.list_runs(connection, task_id), review_runs, hermes_home,
                               runtime_paths.plugin_home())
            kanban_db.add_comment(connection, task_id, "omh", line)
    except (ImportError, OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error) as error:
        _LOG.warning("no review line for card %s: %s", task_id, type(error).__name__)
