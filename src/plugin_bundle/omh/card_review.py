"""One line on a finished Kanban card: which model wrote it, which reviewed it, and whether that was independent.

Off unless ``plugins.entries.omh.settings.card_review`` is ``on``. When a card
closes, by any path that fires Hermes' ``kanban_task_completed``, the line goes
on it as a comment. Comments wake nobody and send no message.

``independent`` is said only when the records show it plainly. A conversation
(a run of the card, or a session delegated from one, however deep) is a clean
review when it was asked to review, completed, delegated nothing, called only
tools in ``_READS`` and at least one, wrote no file but its own DAG report, and
has a model with a known maker on record for every segment. Every other conversation counts as writing. The card
is independent when the maker of a clean review wrote nothing on it and the
maker of everything written is known. What a terminal command changed is not
on record.
"""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing
import json
import logging
from pathlib import Path
import re
import sqlite3
from typing import Any, Final

from . import runtime_paths
from .dag_run import DAG_DIRNAME, leading_check_role
from .delegation_ledger import child_title, read_ledger
from .hermes_delegation import _conversation_session_ids
from .kanban_board_reader import _worker_state_db, hermes_root
from .sqlite_readonly import connect_readonly

SETTING: Final = "card_review"
_LOG = logging.getLogger("omh.card_review")
_UNKNOWN: Final = "an unknown model"
# Makers, not models: a dated, regional or `-latest` id needs no rule, and an id that names none or two is a gap.
_MAKERS: Final = re.compile(r"(?<![a-z])(claude|gpt|gemini|grok|glm|deepseek|qwen|kimi|minimax)(?![a-z])")
_READS: Final = frozenset({
    "read_file", "search_files", "terminal", "process_manage", "skill_view", "skills_list", "web_search", "web_extract",
    "vision_analyze", "tool_search", "tool_describe", "kanban_show", "kanban_comment", "kanban_heartbeat", "kanban_complete"})


def _maker(model: str) -> str:
    found = set(_MAKERS.findall(model.casefold()))
    return found.pop() if len(found) == 1 else ""


def _own_report(tool: str, arguments: Any, omh_home: Path) -> bool:
    """Whether a call wrote a DAG node's handoff report, which every such child is told to write."""
    try:
        path = Path(json.loads(arguments)["path"]).resolve()
    except (KeyError, TypeError, ValueError, OSError):
        return False
    return tool == "write_file" and path.suffix == ".md" and path.is_relative_to((omh_home / "runtime" / DAG_DIRNAME).resolve())


def _rows(db: sqlite3.Connection, sql: str, segments: set[str]) -> set[tuple[Any, ...]]:
    return set(db.execute(sql.format(",".join("?" * len(segments))), sorted(segments)))


def _conversations(db: sqlite3.Connection, session: str, seen: set[str]) -> list[tuple[set[str], bool]]:
    """A session and all delegated from it, nested ones too: the segments of each, and whether it delegated."""
    segments = _conversation_session_ids(db, session) | {session}
    seen |= segments
    children = {row[0] for row in _rows(
        db, "SELECT id FROM sessions WHERE json_extract(model_config, '$._delegate_from') IN ({})", segments)}
    found = [(segments, bool(children))]
    for child in sorted(children):
        if child not in seen:
            found += _conversations(db, child, seen)
    return found


def review_line(runs: Iterable[Any], review_runs: set[int | None], hermes_home: Path, omh_home: Path) -> str:
    """``Written by A · reviewed by B · independent``, or ``not independent``, from the card's runs."""
    writers: list[set[str]] = []  # the models of each conversation
    reviews: list[set[str]] = []
    for run in runs:
        session = (run.metadata or {}).get("worker_session_id")
        state_db = _worker_state_db(hermes_root(hermes_home), run.profile or "")
        if not session or state_db is None:
            writers.append({_UNKNOWN})
            continue
        with closing(connect_readonly(state_db, timeout=2.0)) as db:
            seen: set[str] = set()
            conversations = _conversations(db, session, seen)
            asked = {session} if run.id in review_runs else set()
            stops = {(session, run.outcome)}
            for ledger in filter(None, (read_ledger(omh_home, segment) for segment in conversations[0][0])):
                children = {child["child_session_id"]: child for child in ledger["children"]}
                asked |= {name for name, child in children.items()
                          if leading_check_role(child_title(child["subagent_id"])) == "review"}
                stops |= {(name, child["stop"]["status"]) for name, child in children.items() if "stop" in child}
                stops |= {(stop["child_session_id"], stop["status"]) for stop in ledger["unjoined_stops"]}
                if children.keys() - seen:  # a child whose session is gone
                    writers.append({_UNKNOWN})
            for segments, delegated in conversations:
                usage = _rows(db, "SELECT session_id, model FROM session_model_usage "
                                  "WHERE COALESCE(task, '') = '' AND session_id IN ({})", segments)
                models = {model or _UNKNOWN for _, model in usage}
                if segments - {name for name, _ in usage}:
                    models.add(_UNKNOWN)
                # Hermes saves the calls before it runs them, so the batch that closes the card is on record too.
                calls = _rows(
                    db, "SELECT json_extract(value, '$.function.name'), json_extract(value, '$.function.arguments') "
                        "FROM messages, json_each(messages.tool_calls) WHERE role = 'assistant' AND session_id IN ({})", segments)
                clean = (asked & segments and {status for name, status in stops if name in segments} == {"completed"}
                         and not delegated and calls and all(map(_maker, models))
                         and all(tool in _READS or _own_report(tool, arguments, omh_home) for tool, arguments in calls))
                (reviews if clean else writers).append(models)
    wrote = set().union(*writers) or {_UNKNOWN}
    makers = set(map(_maker, wrote))
    independent = "" not in makers and any(not makers & set(map(_maker, models)) for models in reviews)
    reviewed = f"reviewed by {', '.join(sorted(set().union(*reviews)))}" if reviews else "no clean review"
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
            line = review_line(kanban_db.list_runs(connection, task_id), review_runs, hermes_home,
                               runtime_paths.plugin_home())
            kanban_db.add_comment(connection, task_id, "omh", line)
    except (AttributeError, ImportError, OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error) as error:
        _LOG.warning("no review line for card %s: %s", task_id, type(error).__name__)
