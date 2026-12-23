"""`main_session: free`: a person's chat hands work to the Hermes board and hears each result once.

Off unless the profile's `plugins.entries.omh.settings.main_session` is `free`. `open_turn` decides once per turn, from
Hermes' own records, whether a person's chat runs it and who opened it; the rest of the turn reads that `_Turn`, and
without one nothing changes. Hermes has no setting for this: chats and workers read one list, `platform_toolsets.cli`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass, field, replace
import json
import logging
from pathlib import Path
import re
import sqlite3
from typing import Any

from . import kanban_board_reader, runtime_paths
from .hermes_session_commands import host_command_turn, person_request_text
from .local_middleware import local_llm_request_middleware
from .memory_state_files import state_file_lock, write_text_atomic
from .omher_surface import omher_turn
from .sqlite_readonly import connect_readonly
from .turn_authorship import turn_opened_by_person

_LOG = logging.getLogger("omh.main_session")
_CREATE, _STOP, _ANSWER = "kanban_create", "kanban_block", "kanban_unblock"
# `tool_call` reaches deferred tools; `before_tool` judges each one it runs.
_KEPT = frozenset({_CREATE, "kanban_show", "kanban_list", _STOP, _ANSWER, "clarify", "memory", "omh_remember", "session_search",
                   "cronjob_manage", "web_search", "web_extract", "tool_search", "tool_describe", "tool_call"})
# Platforms Hermes binds to a turn that no person types into.
_MACHINES = frozenset({"", "cron", "api_server", "webhook", "msgraph_webhook", "a2a", "acp"})
_QUESTIONS = ("blocked", "block_loop_detected")
_NEWS = ("completed", *_QUESTIONS, "gave_up", "crashed", "timed_out", "review_requested", "changes_requested")
_TASK = re.compile(r"^\[kanban\].*?\b(t_[0-9a-f]{4,64})\b", re.MULTILINE)  # the rest of a wake is in the profile's language
_REPORT = ("[OMH main session] The person may see only the first line of your kanban_complete summary, cut at 200 characters, "
           "and a kanban_block reason cut at 160. Write the first line as the result itself, and the reason as one whole "
           "question with its choices (background goes in a kanban_comment before it), both in the language of the request.")


@dataclass
class _Turn:
    chat: tuple[str, str, str]  # platform, chat and thread, as board subscriptions name them
    home: Path
    hand_over: str
    narrowed: bool = False
    words: str = ""  # the person's; "" when nobody typed this turn
    waiting: dict[str, tuple[str, int]] = field(default_factory=dict)  # task -> board and event of a question shown before
    before: _Turn | None = None  # the person's turn before it, when a question waited then and got no answer


_choice: dict[Path, tuple[tuple[int, int], bool]] = {}  # what a config.yaml of this time and size chose
_turns: dict[str, _Turn] = {}
_earlier: dict[tuple[str, str, str], _Turn] = {}  # per chat, the next turn's `before`


def _safe(step: Callable[..., Any], *args: Any, failed: Any = None) -> Any:
    try:
        return step(*args)
    except Exception as exc:  # noqa: BLE001 - this module may not cost a turn its other OMH steps
        _LOG.warning("omh: main_session %s failed (%s)", getattr(step, "__name__", "step"), type(exc).__name__)
        return failed


def chosen(home: Path) -> bool:
    try:
        stat = (home / "config.yaml").stat()
        if _choice.get(home, (None,))[0] != (stat.st_mtime_ns, stat.st_size):
            text = runtime_paths.plugin_setting_text((home / "config.yaml").read_text(encoding="utf-8"), "main_session")
            _choice[home] = ((stat.st_mtime_ns, stat.st_size), (text or "").strip().lower() == "free")
        return _choice[home][1]
    except (OSError, ValueError, runtime_paths.RuntimeBindingError):
        return False


def _title(home: Path, session: str) -> str:
    with closing(connect_readonly(home / "state.db", timeout=1.0)) as db:
        row = db.execute("SELECT title FROM sessions WHERE id = ?", (session,)).fetchone()
    return str(row[0] or "") if row else ""


def _chat(home: Path, session: str) -> tuple[str, str, str] | None:
    """The chat this turn runs in, when a person types into it and Hermes says which of its turns are board wakes."""
    from gateway.session_context import bound_session_env
    from hermes_cli import plugin_session as host

    platform, chat, thread = (bound_session_env(f"HERMES_SESSION_{key}") for key in ("PLATFORM", "CHAT_ID", "THREAD_ID"))
    source = host.session_source()
    if platform == "local":  # omher's threads are `cli` sessions like its main chat, which alone has Hermes' fixed title
        free = source in ("tui", "gui") or (source == "cli" and _title(home, session) == "Bot Chat")
    else:  # a messaging chat has no launch label
        free = not source and platform not in _MACHINES
    return (platform, chat, thread) if free and chat and not host.in_delegated_child() and not host.fork_origin() else None


def _hand_over(home: Path) -> str:
    folder = _safe(runtime_paths.runtime_cwd)
    profile = home.name if home.parent.name == "profiles" else "default"
    place = f" with the project folder {folder} as its workspace (workspace_kind dir)" if folder else ""
    board = " Use the board even where a note in this chat offers omher-thread blocks." if omher_turn() else ""
    return (f"[OMH main session] This chat stays free for the person. Work goes to the worker `{profile}`: give it one "
            f"kanban_create task{place}, keep the person's own words in its body, and confirm in one line. Reading "
            f"or changing files is work too. Conversation, web questions and questions about tasks are not: answer those here.{board}")


def open_turn(**kwargs: Any) -> dict[str, str] | None:
    """`pre_llm_call`: the whole answer to board news, or a note for this turn's context."""
    return _safe(_open, kwargs)


def _open(kwargs: dict[str, Any]) -> dict[str, str] | None:
    home = runtime_paths.plugin_home(kwargs.get("hermes_home"), hermes=True)
    if not chosen(home) or not kwargs.get("turn_id"):
        return None
    from agent.delegation_context import owned_kanban_task
    from hermes_cli.plugin_session import turn_origin

    if owned_kanban_task():
        return {"context": _REPORT}
    message = str(kwargs.get("user_message") or "")
    if (chat := _chat(home, str(kwargs.get("session_id") or ""))) is None:
        return None
    turn = _Turn(chat, home, _hand_over(home))
    _turns[str(kwargs["turn_id"])] = turn
    while len(_turns) > 500:
        del _turns[next(iter(_turns))]
    if turn_origin() == "kanban_wake":
        return _news(turn, message)
    if not turn_opened_by_person(message, kwargs.get("display_kind") or "") or host_command_turn(message):
        return None
    turn.words = person_request_text(message, messaging=chat[0] != "local").partition("\n\n[omher] ")[0].strip()
    turn.before, told, lines = _earlier.pop(chat, None), _told(), []
    for (board, task), rows in _events(turn, "t.status IN ('blocked', 'triage')").items():
        last, mark = rows[-1], told.get(_key(turn, board, task), 0)
        if last["kind"] in _QUESTIONS and _text(last) and mark != -last["id"] and max(mark, last["ping"]) >= last["id"]:
            turn.waiting[task] = (board, last["id"])
            lines.append(f"- {task} \"{last['title']}\": {_text(last)[:1500]}")
    if not lines:
        return None
    _earlier[chat] = replace(turn, before=None)  # the same `waiting`: what this turn answers leaves both
    return {"context": "[OMH main session] Workers wait for the person's answer:\n" + "\n".join(lines) + "\nIf this message answers "
                       f"one, call {_ANSWER} with its task_id: the worker gets the person's own words. If it could mean more than "
                       "one, or may not be an answer, ask which one is meant. Never answer in the person's place."}


def _events(turn: _Turn, where: str, *values: str) -> dict[tuple[str, str], list[sqlite3.Row]]:
    """(board, task) -> its news so far, oldest first, for the tasks this chat follows. An unreadable board has none.

    `ping` is the last event Hermes' plain notice told; it counts one in a local chat as sent too, but shows none there."""
    found: dict[tuple[str, str], list[sqlite3.Row]] = {}
    query = ("SELECT e.id, e.kind, e.payload, r.summary, t.id AS task, t.title, t.status, "
             "CASE s.platform WHEN 'local' THEN 0 ELSE s.last_ping_event_id END AS ping "
             "FROM kanban_notify_subs s JOIN tasks t ON t.id = s.task_id JOIN task_events e ON e.task_id = t.id "
             "LEFT JOIN task_runs r ON r.id = e.run_id WHERE s.platform = ? AND s.chat_id = ? AND "
             f"COALESCE(s.thread_id, '') = ? AND e.kind IN ({','.join('?' * len(_NEWS))}) AND {where} ORDER BY e.id")
    for board in kanban_board_reader.board_slugs(turn.home):
        if path := kanban_board_reader.kanban_db_path(turn.home, board):
            try:
                with closing(connect_readonly(path, timeout=1.0)) as db:
                    db.row_factory = sqlite3.Row
                    for row in db.execute(query, (*turn.chat, *_NEWS, *values)):
                        found.setdefault((board, row["task"]), []).append(row)
            except sqlite3.Error:
                continue
    return found


def _text(row: sqlite3.Row) -> str:
    """The finished run's whole summary, or the question; the event itself keeps only a summary's first line."""
    payload = json.loads(row["payload"] or "{}") or {}
    return str((payload.get("reason") if row["kind"] in _QUESTIONS else row["summary"] or payload.get("summary")) or "").strip()


def _news(turn: _Turn, wake: str) -> dict[str, str] | None:
    """End a board wake with everything this chat was not told yet; None leaves it to the model."""
    told, marks, parts, others, tasks = _told(), {}, [], [], dict.fromkeys(_TASK.findall(wake))
    for task in tasks:
        found = _events(turn, "t.id = ?", task)
        if not found:
            return None
        for (board, _), rows in found.items():
            mark, last = told.get(_key(turn, board, task), 0), rows[-1]
            for row in rows:
                kind, title, text = row["kind"], row["title"], _text(row)
                if row["id"] <= max(abs(mark), row["ping"]) or (kind in _QUESTIONS and row["status"] not in ("blocked", "triage")):
                    continue
                if kind == "completed" and text:
                    parts.append(f"✅ {title}\n\n{text}")
                elif row is last:
                    asks = kind in _QUESTIONS and text
                    (parts if asks else others).append(f"⏸ {title} ({task})\n\n{text}" if asks else f"⚠ {title} ({task}): {kind}")
            if last["id"] > abs(mark):
                marks[_key(turn, board, task)] = last["id"]
    if not tasks or (others and not parts):
        return None
    _safe(_mark, marks)
    return {"action": "block", "message": "\n\n".join(parts + others) or "[SILENT]"}


def _key(turn: _Turn, board: str, task: str) -> str:
    return "|".join((*turn.chat, board, task))


def _told() -> dict[str, int]:
    """Per chat and task, the last event told there; negative when it is a stop the chat made itself."""
    try:
        return dict(json.loads((runtime_paths.plugin_home() / "runtime" / "main_session_told.json").read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, RecursionError):
        return {}


def _mark(marks: dict[str, int]) -> None:
    path = runtime_paths.plugin_home() / "runtime" / "main_session_told.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with state_file_lock(path):  # the newest at the end; the oldest go first
        told = {key: event for key, event in _told().items() if key not in marks} | marks
        write_text_atomic(path, json.dumps(dict(list(told.items())[-500:])))


def llm_request_middleware(*, request: Any = None, **kwargs: Any) -> dict[str, Any] | None:
    """The bundle's one `llm_request` step: a free chat loses its work tools, then the local-model rules run."""
    narrowed = _safe(_narrow, request, _turns.get(str(kwargs.get("turn_id"))))
    result = local_llm_request_middleware(request=narrowed or request, **kwargs)
    return result or (narrowed and {"request": narrowed, "source": "omh", "reason": "main_session"})


def _narrow(request: Any, turn: _Turn | None) -> dict[str, Any] | None:
    tools = request.get("tools") if turn else None
    if not tools:
        return None
    names = [(tool.get("function") or tool).get("name") or "" for tool in tools]
    wire = "" if _CREATE in names else "mcp__"  # Anthropic OAuth prefixes every tool, so there this is not an MCP name
    turn.narrowed = wire + _CREATE in names
    if not turn.narrowed:
        return None
    kept = [tool for tool, name in zip(tools, names) if name.startswith(wire) and name[len(wire):] in _KEPT]
    for at, tool in enumerate(kept):
        inner = tool.get("function") or tool
        if inner["name"] == wire + _CREATE:  # the hand-over text sits on the tool, so a chat without it is told nothing
            inner = {**inner, "description": f"{turn.hand_over}\n\n{inner.get('description') or ''}"}
            kept[at] = {**tool, "function": inner} if "function" in tool else inner
    mark = next((tool["cache_control"] for tool in tools if "cache_control" in tool), None)
    if mark is not None and not any("cache_control" in tool for tool in kept):
        kept[-1] = {**kept[-1], "cache_control": mark}
    return {**request, "tools": kept}


def before_tool(kwargs: Mapping[str, Any], args: object) -> dict[str, Any] | None:
    """`pre_tool_call`, after OMH's own gates: refuse what the chat was not offered, and pass on an answer."""
    turn, name = _turns.get(str(kwargs.get("turn_id"))), str(kwargs.get("tool_name") or "")
    if turn and turn.narrowed and name == _ANSWER:
        return _safe(_answer, turn, args, failed=_refuse("The answer could not be passed on. Tell the person."))
    return None if turn is None or not turn.narrowed or name in _KEPT else _refuse(
        f"This chat hands work over, so {name} does not run here. Give the work to the board with {_CREATE}.")


def _refuse(message: str) -> dict[str, str]:
    return {"action": "block", "message": message}


def _answer(turn: _Turn, args: object) -> dict[str, Any]:
    task = str(args.get("task_id") or "") if isinstance(args, Mapping) else ""
    board, event = turn.waiting.pop(task, ("", 0))
    rows = _events(turn, "t.id = ?", task).get((board, task))
    if not turn.words or not rows or rows[-1]["id"] != event:
        return _refuse("Only the person answers a worker, with a message sent after they saw its question. Ask them.")
    from hermes_cli import kanban_db, kanban_db_connect

    _earlier.pop(turn.chat, None)
    words, before = turn.words, turn.before
    if before and before.words and before.waiting.get(task) == (board, event):  # "which one?" was asked in between
        words += f"\n\n(The person's message before that one: {before.words})"
    with kanban_db_connect.connect_closing(board=board) as conn:
        kanban_db.add_comment(conn, task, "user", words)
        # Hermes parks a worker's second question in triage, where kanban_unblock does not reach it.
        if rows[-1]["status"] == "triage" and kanban_db.specify_triage_task(conn, task):
            return _refuse(f"Already done, not an error: {task} has the person's words and runs again.")
    return {"action": "modify", "args": {"board": board}}


def after_tool(kwargs: Mapping[str, Any], args: object) -> None:
    """`post_tool_call`: a chat is not told about a stop it made itself."""
    turn = _turns.get(str(kwargs.get("turn_id")))
    if turn and kwargs.get("tool_name") == _STOP and isinstance(args, Mapping) and '"ok": true' in str(kwargs.get("result")):
        _safe(_stopped, turn, str(args.get("task_id") or ""))


def _stopped(turn: _Turn, stopped: str) -> None:
    from hermes_cli import kanban_db_connect, kanban_db_notify

    for (board, task), rows in _events(turn, "t.id = ?", stopped).items():
        _mark({_key(turn, board, task): -rows[-1]["id"]})
        with kanban_db_connect.connect_closing(board=board) as conn:
            kanban_db_notify.advance_notify_cursor(conn, task_id=task, platform=turn.chat[0], chat_id=turn.chat[1],
                                                   thread_id=turn.chat[2] or None, new_cursor=rows[-1]["id"])
