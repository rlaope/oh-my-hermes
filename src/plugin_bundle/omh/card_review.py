"""One line on a finished Kanban card: which model wrote it, which reviewed it, and whether that was independent.

Off unless ``plugins.entries.omh.settings.card_review`` is ``on``, or OMH picks
the children's models (``delegation.backend: omh``) and so asks the same
question before a review starts (`author_makers`). When a card closes, by any
path that fires Hermes' ``kanban_task_completed``, the line goes on it as a
comment. Comments wake nobody and send no message.

``independent`` is said only when the records show it plainly. A conversation
(a run of the card, or a session delegated from one, however deep) is a clean
review when it was asked to review, completed, delegated nothing, called only
tools in ``_READS`` and at least one, and has a model with a known maker on
record for every segment. Every other conversation counts as writing. The card
is independent when the maker of a clean review wrote nothing on it and the
maker of everything written is known. What a terminal command changed is not
on record.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import closing
from dataclasses import replace
import json
import logging
from pathlib import Path
import re
import sqlite3
from typing import Any, Final

from . import runtime_paths
from .dag_run import node_handoff, read_run, record_path
from .delegation_backend_mode import OMH_BACKEND, read_backend_mode
from .delegation_ledger import current_children, cut_short, has_own_notice, has_own_stop, read_ledger, was_continued, with_unjoined_stop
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


def maker(model: str) -> str:
    found = set(_MAKERS.findall(model.casefold()))
    return found.pop() if len(found) == 1 else ""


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


def _ran(name: str, arguments: object, own_reports: set[str]) -> set[str]:
    """The tools one recorded call ran: those inside a `tool_call`, and a read for a write to the child's own report."""
    try:
        given = json.loads(arguments) if isinstance(arguments, str) else {}
        if name == "tool_call":
            return {tool for call in given["calls"] for tool in _ran(call["name"], json.dumps(call["arguments"]), own_reports)}
        return {"read_file"} if name == "write_file" and given["path"] in own_reports else {name}
    except (KeyError, TypeError, ValueError, RecursionError):
        return {name}


def _judged(state_db: Path, session: str, omh_home: Path, asked_run: bool, outcome: str) -> list[tuple[set[str], bool, bool]]:
    """Per conversation of a card's run, or of a chat: its models, whether it is a review that wrote nothing so far, and
    whether it is a clean review."""
    judged = []
    with closing(connect_readonly(state_db, timeout=2.0)) as db:
        seen: set[str] = set()
        conversations = _conversations(db, session, seen)
        asked = {session} if asked_run else set()
        stops = {(session, outcome)}
        reports: dict[str, set[str]] = {}
        ledgers = [ledger for segment in conversations[0][0] if (ledger := read_ledger(omh_home, segment))]
        started = [child for ledger in ledgers for child in ledger["children"]]
        for child in started:
            if child["review"]:
                asked.add(name := child["child_session_id"])
                if node := child.get("dag"):
                    reports[name] = {
                        # Its own attempt's file; the first one's got its number only when the next attempt went out.
                        node_handoff(record, omh_home, node["node"], {**attempt, "report": attempt.get("report") if attempt["n"] > 1 else None})
                        for segment in conversations[0][0] if (record := read_run(record_path(omh_home, segment, node["run"])))
                        for item in record["nodes"] if item["id"] == node["node"]
                        for attempt in item.get("attempts", ()) if attempt["n"] == node.get("attempt", 1)}
        told = [stop for ledger in ledgers for stop in ledger["unjoined_stops"]]
        segments_of = {name: segments for segments, _ in conversations for name in segments}
        current = current_children(state_db, started)
        children = [with_unjoined_stop(child, told, segments_of.get(child["child_session_id"], ())) for child in current]
        stops |= {(child["child_session_id"], child["stop"]["status"]) for child in children if has_own_stop(child)}
        unjoined = {(stop["child_session_id"], stop["status"]) for stop in told}
        continued = {child["child_session_id"]: has_own_notice(child) for child in current if was_continued(child)}
        short = {child["child_session_id"] for child in children if cut_short(child)}
        if {child["child_session_id"] for child in started} - seen:  # a child whose session is gone
            judged.append(({_UNKNOWN}, False, False))
        for segments, delegated in conversations:
            usage = _rows(db, "SELECT session_id, model FROM session_model_usage "
                              "WHERE COALESCE(task, '') = '' AND session_id IN ({})", segments)
            models = {model or _UNKNOWN for _, model in usage}
            if segments - {name for name, _ in usage}:
                models.add(_UNKNOWN)
            # Hermes saves the calls before it runs them, so the batch that closes the card is on record too.
            own = set().union(*(reports.get(name, set()) for name in segments))
            tools = {tool for name, arguments in _rows(
                db, "SELECT json_extract(value, '$.function.name'), json_extract(value, '$.function.arguments') "
                    "FROM messages, json_each(messages.tool_calls) WHERE role = 'assistant' AND session_id IN ({})", segments)
                for tool in _ran(name, arguments, own)}
            reading = bool(asked & segments) and not delegated and tools <= _READS
            # One of a continued review may be of an earlier run: it proves no end, and a failure counts until this run's own end is known.
            ends = stops | {end for end in unjoined if all(not known and end[1] != "completed" for name, known in continued.items() if name in segments)}
            clean = (reading and bool(tools) and all(map(maker, models)) and not short & segments
                     and {status for name, status in ends if name in segments} == {"completed"})
            judged.append((models, reading, clean))
    return judged


def author_makers(state_db: Path, session: str, omh_home: Path) -> set[str]:
    """Whose models wrote in ``session``'s conversation so far, its children included; "" for one that is unknown."""
    return {maker(model) for models, reading, _clean in _judged(state_db, session, omh_home, False, "")
            if not reading for model in models}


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
        for models, _reading, clean in _judged(state_db, session, omh_home, run.id in review_runs, run.outcome):
            (reviews if clean else writers).append(models)
    wrote = set().union(*writers) or {_UNKNOWN}
    makers = set(map(maker, wrote))
    independent = "" not in makers and any(not makers & set(map(maker, models)) for models in reviews)
    reviewed = f"reviewed by {', '.join(sorted(set().union(*reviews)))}" if reviews else "no clean review"
    return f"Written by {', '.join(sorted(wrote))} · {reviewed} · {'independent' if independent else 'not independent'}"


def note_finished_card(task_id: str, board: str, sessions: Mapping[str, int] | None = None) -> None:
    """Put the line on a card that just closed (`hooks.ecosystem_hooks`). A failure is logged, never raised.

    ``sessions`` names the run of each session of an Outcome (`outcome_card`): Hermes keeps none for a run that ends parked."""
    try:
        hermes_home = runtime_paths.plugin_home(hermes=True)
        config = (hermes_home / "config.yaml").read_text(encoding="utf-8")
        if (str(runtime_paths.plugin_setting_text(config, SETTING)).strip().lower() not in {"1", "true", "on", "yes"}
                and read_backend_mode(hermes_home)["backend"] != OMH_BACKEND):
            return
        from hermes_cli import kanban_db, kanban_db_connect  # Hermes host modules, not bundle siblings
        with kanban_db_connect.connect_closing(board=board or None) as connection:
            task = kanban_db.get_task(connection, task_id)
            if task is None or task.status != "done":
                return
            review_runs = {event.run_id for event in kanban_db.list_events(connection, task_id)
                           if event.kind == "claimed" and (event.payload or {}).get("source_status") == "review"}
            runs = kanban_db.list_runs(connection, task_id)
            if sessions is not None:
                runs = [replace(run, metadata={"worker_session_id": name}) for name, number in sessions.items() for run in runs if run.id == number]
            line = review_line(runs, review_runs, hermes_home, runtime_paths.plugin_home())
            kanban_db.add_comment(connection, task_id, "omh", line)
    except (AttributeError, ImportError, OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error) as error:
        _LOG.warning("no review line for card %s: %s", task_id, type(error).__name__)
