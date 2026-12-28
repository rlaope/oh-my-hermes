"""One line on a finished Kanban card: which model wrote it, which reviewed it, and whether that was independent.

When a card closes, by any path that fires Hermes' ``kanban_task_completed``, the
line goes on it as a comment where OMH wanted a second reader for it
(`kanban_lifecycle._unread_change`) or picks the children's models
(``delegation.backend: omh``). ``plugins.entries.omh.settings.card_review: on``
puts it on every card, ``off`` on none. Comments wake nobody and send no message.

``independent`` is said only when the records show it plainly. A conversation
(a run of the card, or a session delegated from one, however deep) is a clean
review when it was asked to review, is on record as finished within its steps, delegated nothing, called only
tools in ``_READS``, got something back from one in ``_LOOKS``, and has a model with a known maker on
record for every segment. Every other conversation counts as writing. The card
is independent when the maker of a clean review wrote nothing on it and the
maker of everything written is known. What a terminal command changed is not
on record. A review counts for the committed code its reader started on
(`same_code`): after a later change, or where OMH does not know, the line says so.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import closing, suppress
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
from typing import Any, Final

from . import card_contract, kanban_lifecycle, runtime_paths
from .dag_run import handoff_path
from .delegation_backend_mode import OMH_BACKEND, read_backend_mode
from .delegation_ledger import read_ledger, with_background_exits
from .hermes_delegation import _conversation_session_ids
from .kanban_board_reader import _worker_state_db, hermes_root
from .sqlite_readonly import connect_readonly

SETTING: Final = "card_review"
_LOG = logging.getLogger("omh.card_review")
_UNKNOWN: Final = "an unknown model"
_BOARD_ERRORS: Final = (AttributeError, ImportError, OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error)
# Makers, not models: a dated, regional or `-latest` id needs no rule, and an id that names none or two is a gap.
_MAKERS: Final = re.compile(r"(?<![a-z])(claude|gpt|gemini|grok|glm|deepseek|qwen|kimi|minimax)(?![a-z])")
_LOOKS: Final = frozenset({"read_file", "search_files", "terminal", "web_extract"})  # what can show a reviewer the change; a picture of it is not the change
_READS: Final = _LOOKS | {"vision_analyze", "process_manage", "skill_view", "skills_list", "web_search", "tool_search", "tool_describe",
                          "kanban_show", "kanban_comment", "kanban_heartbeat", "kanban_complete"}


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
    """The tools one recorded call ran: those inside a `tool_call`, and none for a write to the child's own report."""
    try:
        given = json.loads(arguments) if isinstance(arguments, str) else {}
        if name == "tool_call":
            return {tool for call in given["calls"] for tool in _ran(call["name"], json.dumps(call["arguments"]), own_reports)}
        return set() if name == "write_file" and given["path"] in own_reports else {name}
    except (KeyError, TypeError, ValueError, RecursionError):
        return {name}


def _showed(result: object) -> bool:
    """Whether a tool's result has something to read in it: a failed, refused or empty call has not, nor one whose exit code is not known.
    Of `_LOOKS` only the terminal answers before the work is done, and then always with the `session_id` of the process it left running."""
    if isinstance(result, dict):
        failed = result.get("error") or result.get("exit_code", 0) != 0 or result.get("success") is False or result.get("session_id")
        return not failed and any(_showed(result.get(key)) for key in ("output", "content", "matches", "matches_text", "files", "results", "text"))
    return any(map(_showed, result)) if isinstance(result, list) else bool(str(result or "").strip())


def _parsed(content: object) -> object:
    """A stored result as its tool gave it, or None when it is not whole. These tools answer in JSON. What Hermes adds stands behind it, and
    only the untrusted wrapper's one paragraph before it. Of a result too large to keep, Hermes puts the short fields first, with the name
    of the long one, or the number of rows a search found; one cut without them tells nobody whether it failed."""
    text, decode = str(content or "").removeprefix("\x00json:"), json.JSONDecoder().raw_decode
    if text.startswith("<untrusted"):
        text = text.partition("\n\n")[2] or text.partition("\n")[2]
    with suppress(ValueError, RecursionError):
        if text.startswith(("{", "[")):
            return decode(text)[0]
        if text.startswith("<"):
            kept = decode(text, text.index("{"))[0]
            return {kept.get("text_field") or ("matches" if kept.get("total_count") else ""): text, **kept}
    return None


def same_code(closed: str, read: str) -> bool | None:
    """Whether a reader started on this state of the code (`kanban_lifecycle.code_state`); None where either is not known."""
    return closed == read if closed and read else None


def _judged(state_db: Path, session: str, omh_home: Path, asked_run: bool, outcome: str,
            code: str = "") -> list[tuple[set[str], bool, bool, str]]:
    """Per conversation of a card's run, or of a chat: its models, whether it is a review that wrote nothing so far,
    whether it is a clean review, and the state of the code it was started on."""
    judged = []
    with closing(connect_readonly(state_db, timeout=2.0)) as db:
        seen: set[str] = set()
        # Hermes' own number of a call. Its prune puts a result's old text behind later rows, so their order alone would mislead.
        numbered = "tool_call_uid" in {row[1] for row in db.execute("PRAGMA table_info(messages)")}
        uids_of, uid_of = ("tool_call_uids", "tool_call_uid") if numbered else ("NULL", "NULL")
        conversations = _conversations(db, session, seen)
        asked = {session} if asked_run else set()
        stops = {(session, outcome)}
        reports: dict[str, set[str]] = {}
        codes = {session: code}
        for ledger in filter(None, (read_ledger(omh_home, segment) for segment in conversations[0][0])):
            children = {child["child_session_id"]: child for child in ledger["children"]}
            for name, child in children.items():
                if child["review"]:
                    asked.add(name)
                    codes[name] = child.get("code", "")
                    if node := child.get("dag"):
                        reports[name] = {str(handoff_path(omh_home, segment, node["run"], node["node"]))
                                         for segment in conversations[0][0]}
                if "stop" in child:
                    stops.add((name, child["stop"]["status"]))
            # Its stop can be on another segment's record, and says `completed` also of one that ran out of steps. Only the result of its last
            # run says that it finished; without that record nobody knows.
            readers = [{"stop": {}, **child} for child in children.values() if child["review"]]
            stops |= {(child["child_session_id"], "not known to have finished") for child in with_background_exits(state_db.parent, readers)
                      if child.get("exit", {}).get("exit_reason") != "completed"}
            stops |= {(stop["child_session_id"], stop["status"]) for stop in ledger["unjoined_stops"]}
            if children.keys() - seen:  # a child whose session is gone
                judged.append(({_UNKNOWN}, False, False, ""))
        for segments, delegated in conversations:
            usage = _rows(db, "SELECT session_id, model FROM session_model_usage "
                              "WHERE COALESCE(task, '') = '' AND session_id IN ({})", segments)
            models = {model or _UNKNOWN for _, model in usage}
            if segments - {name for name, _ in usage}:
                models.add(_UNKNOWN)
            # Hermes saves the calls before it runs them, so the batch that closes the card is on record too.
            own = set().union(*(reports.get(name, set()) for name in segments))
            tools: set[str] = set()
            answers: dict[tuple[str, str], set[str]] = {}  # what a result may belong to: a model can give two calls one id
            for at, uids, call, name, arguments in _rows(
                    db, f"SELECT session_id, {uids_of}, COALESCE(NULLIF(json_extract(value, '$.call_id'), ''), json_extract(value, '$.id')), "
                        "json_extract(value, '$.function.name'), json_extract(value, '$.function.arguments') "
                        "FROM messages, json_each(messages.tool_calls) WHERE role = 'assistant' AND session_id IN ({})", segments):
                ran, call = _ran(name, arguments, own), str(call).split("|")[0]
                tools |= ran
                given = json.loads(uids or "{}").get(call)
                for key in ((at, call), *(("", item) for item in (given if isinstance(given, list) else [given]))):
                    answers.setdefault(key, set()).update(ran or {name})
            reading = bool(asked & segments) and not delegated and tools <= _READS
            clean = (reading and all(map(maker, models)) and {status for name, status in stops if name in segments} == {"completed"}
                     and any(answers.get(("", uid) if uid else (at, str(call).split("|")[0]), {""}) <= _LOOKS and _showed(_parsed(content))
                             for at, call, uid, content in _rows(
                                 db, f"SELECT session_id, tool_call_id, {uid_of}, content FROM messages WHERE role = 'tool' AND session_id IN ({{}})", segments)))
            judged.append((models, reading, clean, next((codes[name] for name in segments if name in codes), "")))
    return judged


def _card_runs(kanban_db: Any, connection: Any, task_id: str) -> tuple[list[tuple[Any, str]], set[int | None]]:
    """The runs of a card that somebody held, each with the session Hermes itself let work on that claim ("" for not known), and the ids of those
    claimed as the review. What a completion says of its session is not read: anybody who closes a card can write another card's there. A close
    without a claim is a run to Hermes too, one that never had a lock, a worker or a length; a claim event that is gone says nothing."""
    events = kanban_db.list_events(connection, task_id)
    admitted = {event.run_id: str((event.payload or {}).get("session_id") or "") for event in events if event.kind == "owner_admitted"}
    claimed = {event.run_id: (event.payload or {}).get("source_status") for event in events if event.kind == "claimed"}
    return [(run, admitted.get(run.id, "")) for run in kanban_db.list_runs(connection, task_id)
            if run.id in claimed or run.claim_lock or run.worker_pid or run.started_at != run.ended_at], {
                number for number, source in claimed.items() if source == "review"}


def _judged_run(run: Any, session: str, review_runs: set[int | None], hermes_home: Path, omh_home: Path,
                code: str = "") -> list[tuple[set[str], bool, bool, str]]:
    state_db = _worker_state_db(hermes_root(hermes_home), run.profile or "")
    if not session or state_db is None:
        return [({_UNKNOWN}, False, False, "")]
    return _judged(state_db, session, omh_home, run.id in review_runs, run.outcome, code)


def author_makers(hermes_home: Path, session: str, omh_home: Path) -> set[str]:
    """Whose models wrote in ``session``'s conversation so far, its children included, and in the runs of the card it works on;
    "" for one that is unknown."""
    judged = _judged(hermes_home / "state.db", session, omh_home, False, "")
    if card := os.environ.get("HERMES_KANBAN_TASK"):
        try:
            from hermes_cli import kanban_db, kanban_db_connect  # Hermes host modules, not bundle siblings
            with kanban_db_connect.connect_closing(board=None) as connection:  # the worker's own board
                runs, review_runs = _card_runs(kanban_db, connection, card)
            judged += [item for run, held in runs for item in _judged_run(run, held, review_runs, hermes_home, omh_home)]
        except _BOARD_ERRORS as error:
            _LOG.warning("the earlier runs of card %s are not counted: %s", card, type(error).__name__)
    return {maker(model) for models, reading, _clean, _code in judged if not reading for model in models}


def was_read(code: str, state_db: Path, session: str, omh_home: Path) -> bool:
    """Whether a helper of ``session`` did a clean review of this state of the code."""
    try:
        return any(clean and same_code(code, read) for _models, _reading, clean, read in _judged(state_db, session, omh_home, False, ""))
    except (OSError, sqlite3.Error):
        return False


def review_line(runs: Iterable[tuple[Any, str]], review_runs: set[int | None], hermes_home: Path, omh_home: Path,
                code: str = "", run_codes: Mapping[str, str] | None = None) -> str:
    """``Written by A · reviewed by B · independent``, or ``not independent``, from the card's runs, the ``code`` it closed with
    and the code each run claimed as the review started on."""
    writers: list[set[str]] = []  # the models of each conversation
    reviews: list[tuple[set[str], bool | None]] = []  # and whether it read what the card closed with
    for run, session in runs:
        for models, _reading, clean, read in _judged_run(run, session, review_runs, hermes_home, omh_home, (run_codes or {}).get(str(run.id), "")):
            if clean:
                reviews.append((models, same_code(code, read)))
            else:
                writers.append(models)
    wrote = set().union(*writers) or {_UNKNOWN}
    makers = set(map(maker, wrote))
    final = [(models, same) for models, same in reviews if same]  # who read what the card closed with; else everybody, and the line says so
    independent = "" not in makers and any(not makers & set(map(maker, models)) for models, _ in final)
    reviewed = f"reviewed by {', '.join(sorted(set().union(*(models for models, _ in final or reviews))))}" if reviews else "no clean review"
    if reviews and not final:
        reviewed += ", OMH cannot tell whether the code changed since" if None in (same for _, same in reviews) else ", the code changed after that"
    return f"Written by {', '.join(sorted(wrote))} · {reviewed} · {'independent' if independent else 'not independent'}"


def note_finished_card(task_id: str, board: str) -> None:
    """Put the line on a card that just closed (`hooks.ecosystem_hooks`, `outcome_card`). A failure is logged, never raised."""
    try:
        hermes_home, omh_home = runtime_paths.plugin_home(hermes=True), runtime_paths.plugin_home()
        said = card_contract.setting(hermes_home, SETTING)
        note = kanban_lifecycle._read_json(kanban_lifecycle._binding_path(omh_home, board, task_id, hermes_home)) or {}
        if said not in {"1", "true", "on", "yes"}:
            if said in {"0", "false", "off", "no"} or "card_read_asked" not in note and read_backend_mode(hermes_home)["backend"] != OMH_BACKEND:
                return
        from hermes_cli import kanban_db, kanban_db_connect  # Hermes host modules, not bundle siblings
        with kanban_db_connect.connect_closing(board=board or None) as connection:
            task = kanban_db.get_task(connection, task_id)
            if task is None or task.status != "done":
                return
            runs, review_runs = _card_runs(kanban_db, connection, task_id)
            code = kanban_lifecycle.code_state(getattr(task, "workspace_path", "")) or kanban_lifecycle.closing_receipt(
                omh_home=omh_home, hermes_home=hermes_home, board=board, task_id=task_id).get("code", "")  # a scratch one is gone by now
            line = review_line(runs, review_runs, hermes_home, omh_home, code, note.get("card_codes"))
            kanban_db.add_comment(connection, task_id, "omh", line)
    except _BOARD_ERRORS as error:
        _LOG.warning("no review line for card %s: %s", task_id, type(error).__name__)
