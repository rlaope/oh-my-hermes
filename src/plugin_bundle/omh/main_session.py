"""`main_session: free`: a person's chat turns a line into a card, a board worker does it, the chat judges the result.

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

from . import card_contract, chat_card, kanban_board_reader, kanban_lifecycle, runtime_paths
from .hermes_session_commands import host_command_turn, person_request_text
from .local_middleware import local_llm_request_middleware
from .memory_state_files import state_file_lock, write_text_atomic
from .omher_surface import omher_turn
from .sqlite_readonly import connect_readonly
from .turn_authorship import turn_opened_by_person

_LOG = logging.getLogger("omh.main_session")
_CREATE, _STOP, _ANSWER, _NOTE = "kanban_create", "kanban_block", "kanban_unblock", "kanban_comment"
_READS = frozenset({"read_file", "search_files"})
_LOOKUPS = _READS | {"web_search", "web_extract"}
_LOOKS = 12  # lookups one message may cost; whatever needs more is the worker's job
# The worker's tools. A connected one (`mcp__github__push_files`) goes by its last name: it changes files, runs code or drives a browser.
_WORK = re.compile(
    r"terminal|process_manage|write_file|patch|execute_code|delegate_task|computer_use|drive_preview|browser_\w+|lsp_\w+|"
    r"omh_(?!remember$|memory$)\w+|kanban_(?!(?:create|show|list|block|unblock|comment)$)\w+|"
    r"\w+__(?:browser_\w+|bash|shell|terminal|\w*(?:write|edit|create|update|delete|move|push|replace|insert|patch|apply|append)\w*"
    r"(?:(?<!pro)file|director|symbol|branch|code)\w*|\w*(?:run|exec|start)\w*(?:command|shell|(?<!tran)script|code|process|terminal)\w*)", re.IGNORECASE)
# What a card takes from the chat. Mode, model and key are not the chat's choice, and a card with a key gets no memory record.
_CARD_FIELDS = ("title", "body", "assignee", "workspace_kind", "workspace_path", "parents", "board")
# Platforms Hermes binds to a turn that no person types into.
_MACHINES = frozenset({"", "cron", "api_server", "webhook", "msgraph_webhook", "a2a", "acp"})
_QUESTIONS = ("blocked", "block_loop_detected")
_NEWS = ("completed", *_QUESTIONS, "gave_up", "crashed", "timed_out", "review_requested", "changes_requested")
# A shared thread puts the sender's name in front (`[ana] [kanban] ...`); the rest of a wake is in the profile's language.
_TASK = re.compile(r"^(?:\[[^\]\n]*\] )?\[kanban\].*?\b(t_[0-9a-f]{4,64})\b", re.MULTILINE)
_REPORT = ("[OMH main session] A chat reads your kanban_complete summary and holds it against the card's Done when. Start it with "
           "the result itself, then say what you saw for each point and what you did not check or decided yourself. A "
           "kanban_block reason reaches the person as it stands: one whole question with its choices (background goes in a "
           "kanban_comment before it). Write both in the language of the request.")
_CHANGE = ("[OMH main session] For what the person adds to or changes about a task that exists, also one that runs or is finished; never "
           "file a second task for that. The worker starts again from the card you write here. To drop a task call kanban_block.")
_NEW_CARD = ("The whole card as it has to read now, not a note: a line `Reply:` as in kanban_create, a line `Title:` with the new title, "
             "then the five labels. The old wish is out of it, and the command in Done when fails until the new wish is done.")
_NEXT = ("If the person's message asks for something to be made, changed or fixed, or complains or hints that something is wrong here, the next "
         "step is a card (kanban_create, or kanban_comment for a task that exists), not an answer. A question gets its answer.")
_ACK = "If the person asked nothing else, your whole answer is this line, word for word: "
_SHORT = "Tell the person what they will have, in at most two short sentences. No cause, no list: the card holds the rest."
# After the report, not before it: there it is followed.
_JUDGE = ("[OMH main session] Send the person one text message about this, in the language they wrote in, without a tool and without a question: "
          "two or three lines for each card, on each line one sentence of at most 20 words, no headings.\n"
          "Line 1: what they have now.\n"
          "Line 2: what matters most of what is weak, was not checked or was decided for them.\n"
          "Line 3: the second such thing; no line if there is none.\n"
          "Hold the report against the card's Done when to find those two. Everything else stays on the card, tests that pass too: OMH's "
          "line about its own check goes below your message as it stands.")
_TROUBLE = ("[OMH main session] News about a task from the board; the person wrote nothing. Tell them in at most two short sentences, in the "
            "language they wrote in, what happened and what they have to do, if anything.")


@dataclass
class _Turn:
    chat: tuple[str, str, str]  # platform, chat and thread, as board subscriptions name them
    home: Path
    hand_over: str
    opened: str = "host"  # by whom: "person", "board", or Hermes itself
    narrowed: bool = False
    results: int = 0  # finished cards this turn tells about: one answer, no tool
    below: list[str] = field(default_factory=list)  # what goes under that answer as it stands
    marks: dict[str, int] = field(default_factory=dict)  # what counts as told once that answer is out
    looks: int = 0
    replies: dict[str, str] = field(default_factory=dict)  # tool call -> what the chat wrote above its card for the person
    words: str = ""  # the person's; "" when nobody typed this turn
    waiting: dict[str, tuple[str, int]] = field(default_factory=dict)  # task -> board and event of a question shown before
    restarted: set[str] = field(default_factory=set)  # tasks this turn put back to work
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
    place = f" with workspace_kind dir and workspace_path {folder}, or the folder the person names" if folder else ""
    board = " Use the board even where a note in this chat offers omher-thread blocks." if omher_turn() else ""
    return (f"[OMH main session] A small job (a message, a mail, a reminder, a note, a skill, connecting an account) you do yourself, now and "
            f"without a task, with the tools and connected tools you have. The chat stays free for the person: whatever changes files of a "
            f"project, runs something or takes research goes to the worker `{profile}` as one task{place}; never do it here, nor turn it down for a tool you lack: the worker has it.{board} A complaint, a wish or a hint that something in "
            "the project is wrong is such work too, however vague: file the task that finds the cause and settles it, and do not "
            "hand the person a diagnosis or a list of things to check. Conversation and questions that want an answer, about "
            "files, the web, tasks or how one would do something, are not work: answer those here.\n"
            "First look up what the card needs, in a few quick reads: the project, your memory, earlier tasks. Then write the body "
            "in the person's language, under these labels exactly as written:\n"
            "Reply: your whole answer to the person once this is filed, one line of at most two short sentences: what they will have, "
            "and what you decided for them. No cause, no file names; the worker does not see this line\n"
            "Goal: what the person has afterwards\n"
            "Constraints: what has to stay as it is, and what you decided where they left it open\n"
            "Done when: what anybody can see once it works (When/Then is fine), and in code marks the command that proves it in the "
            "project folder. It fails today and passes once the work is right, so name what is not there yet: a new test by its name, "
            "such as `pytest tests/test_name.py::test_what_it_does`, or `test -s docs/name.md` for a new document. What has to be gone "
            "goes into a test too. One plain command without `&&`, and nothing else in code marks here\n"
            "Evidence: what the worker shows for each point\n"
            "Known facts: the person's own words, then what you found and in which file\n"
            "Leave out steps and design, the worker chooses them. Decide small things yourself. Only when nothing here can answer "
            "and a wrong guess would waste the work, ask one question with options instead. Write nothing to the person before the "
            "task exists.")


def open_turn(**kwargs: Any) -> dict[str, str] | None:
    """`pre_llm_call`: the whole answer to board news, or a note for this turn's context (`alone`: and no other note)."""
    return _safe(_open, kwargs)


def _open(kwargs: dict[str, Any]) -> dict[str, str] | None:
    home = runtime_paths.plugin_home(kwargs.get("hermes_home"), hermes=True)
    if not chosen(home) or not kwargs.get("turn_id"):
        return None
    from agent.delegation_context import owned_kanban_task

    if owned_kanban_task():
        return {"context": _REPORT}
    message = str(kwargs.get("user_message") or "")
    if (chat := _chat(home, str(kwargs.get("session_id") or ""))) is None:
        return None
    turn = _Turn(chat, home, _hand_over(home))
    _turns[str(kwargs["turn_id"])] = turn
    while len(_turns) > 500:
        del _turns[next(iter(_turns))]
    if _board_wake():
        turn.opened = "board"
        return _news(turn, message)
    if turn_opened_by_person(message, kwargs.get("display_kind") or ""):
        turn.opened = "person"
    if turn.opened != "person" or host_command_turn(message):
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
                       f"one, or may not be an answer, ask which one is meant. If it changes what a card asks for, call {_NOTE}. Never answer in the "
                       "person's place."}


def _events(turn: _Turn, where: str, *values: str) -> dict[tuple[str, str], list[sqlite3.Row]]:
    """(board, task) -> its news so far, oldest first, for the tasks this chat follows. An unreadable board has none.

    `ping` is the last event Hermes' plain notice told; it counts one in a local chat as sent too, but shows none there."""
    found: dict[tuple[str, str], list[sqlite3.Row]] = {}
    query = ("SELECT e.id, e.kind, e.payload, r.summary, t.id AS task, t.title, t.body, t.status, "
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


def _news(turn: _Turn, wake: str) -> dict[str, Any] | None:
    """Answer a board wake with what this chat was not told yet. A result goes to the chat's model for one judging answer,
    a question to the person as it stands; None leaves anything else to the model."""
    told, marks, done, asks, others, tasks = _told(), {}, [], [], [], dict.fromkeys(_TASK.findall(wake))
    for task in tasks:
        found = _events(turn, "t.id = ?", task)
        if not found:
            return None
        for (board, _), rows in found.items():
            last, mark = rows[-1], told.get(_key(turn, board, task), 0)
            closed = [row for row in rows if row["kind"] == "completed" and last["status"] in ("done", "archived")][-1:]
            for row in rows:
                if row["id"] <= max(abs(mark), row["ping"]):
                    continue
                if row in closed:
                    done.append(_finished(turn, board, row))
                elif row is last and row["kind"] in _QUESTIONS and row["status"] in ("blocked", "triage") and _text(row):
                    asks.append(f"⏸ {row['title']} ({task})\n\n{_text(row)}")
                elif row is last and row["kind"] != "completed" and (
                        row["kind"] not in _QUESTIONS or row["status"] in ("blocked", "triage")):  # a reopened card has no result
                    others.append(f"⚠ {row['title']} ({task}): {row['kind']}")
            if last["id"] > abs(mark):
                marks[_key(turn, board, task)] = last["id"]
    if not tasks:
        return None
    if others and not done and not asks:
        return {"context": _TROUBLE}
    if not done:
        _safe(_mark, marks)
        return {"action": "block", "message": "\n\n".join(asks + others) or "[SILENT]"}
    turn.results, turn.marks = len(done), marks
    turn.below += asks + others
    return {"context": "\n\n".join(["[OMH main session] A worker finished.", *done, _JUDGE]), "alone": True}


def written(kwargs: Mapping[str, Any]) -> str | None:
    """`transform_llm_output`: a result is cut to three lines a card, and what OMH saw itself goes below it in OMH's words."""
    turn, reply = _turns.get(str(kwargs.get("turn_id"))), kwargs.get("response_text")
    if turn is None or not turn.results or not isinstance(reply, str):
        return None
    if _safe(_board_wake):
        lines = [line for line in reply.splitlines() if line.strip()][:3 * turn.results]
        reply = "\n".join(chat_card.first(line, 1 if at else 2) for at, line in enumerate(lines))
    return "\n\n".join([reply, *turn.below])


def answered(**kwargs: Any) -> None:
    """`post_llm_call`, which only a turn with an answer reaches: a result lost with its turn is told by the next wake."""
    turn = _turns.get(str(kwargs.get("turn_id")))
    if turn and turn.marks:
        _safe(_mark, turn.marks)


def _finished(turn: _Turn, board: str, row: sqlite3.Row) -> str:
    receipt = kanban_lifecycle.load_task_receipt(
        omh_home=runtime_paths.plugin_home(), board=board, task_id=row["task"], hermes_home=turn.home) or {}
    checks = ", ".join(f"`{check['check_id']}`" for check in receipt.get("checks", ())) if receipt.get("ok") is True else ""
    if checks:
        turn.below.append(f"✓ OMH: {checks} ({receipt['commit_sha'][:10]})")
    seen = f"OMH's line: {turn.below[-1]}" if checks else "OMH ran no check for this card."
    # Hermes moves a note over 10,000 characters to a file, which this turn could not open.
    return (f"Card \"{row['title']}\":\n{(row['body'] or '')[:3500]}\n\n{seen}\n\n"
            f"The worker's report:\n{_text(row)[:4500] or '(none)'}")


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
    kept = [tool for tool, name in zip(tools, names) if name.startswith(wire) and not _WORK.fullmatch(name[len(wire):])]
    for at, tool in enumerate(kept):
        inner = tool.get("function") or tool
        name = inner["name"][len(wire):]
        if name in (_CREATE, _NOTE):  # the hand-over text sits on the tool, so a chat without it is told nothing
            text = turn.hand_over if name == _CREATE else _CHANGE
            inner = {**inner, "description": f"{text}\n\n{inner.get('description') or ''}"}
            for key in {"parameters", "input_schema"} & inner.keys():
                fields = inner[key].get("properties") or {}
                fields = {field: fields[field] for field in fields if field in _CARD_FIELDS} if name == _CREATE else {
                    **fields, "body": {"type": "string", "description": _NEW_CARD}}
                inner[key] = {**inner[key], "properties": fields}
            kept[at] = {**tool, "function": inner} if "function" in tool else inner
    mark = next((tool["cache_control"] for tool in tools if "cache_control" in tool), None)
    if mark is not None and not any("cache_control" in tool for tool in kept):
        kept[-1] = {**kept[-1], "cache_control": mark}
    return {**request, "tools": kept}


def before_tool(kwargs: Mapping[str, Any], args: object) -> dict[str, Any] | None:
    """`pre_tool_call`, after OMH's own gates: refuse what the chat was not offered, and pass on an answer."""
    turn, name = _turns.get(str(kwargs.get("turn_id"))), str(kwargs.get("tool_name") or "")
    if turn is None or not turn.narrowed:
        return None
    persons = turn.opened == "person" or (turn.opened == "board" and _safe(_board_wake) is False)
    if not persons and (turn.results or name not in _READS | {"kanban_show", "kanban_list"}):
        return _refuse("Nobody typed this turn, so it sends and changes nothing. Write your answer to the person now, without a tool; what else "
                       "should happen is theirs to say.")
    if work := next((tool for tool in (name, *_wrapped(name, args)) if _WORK.fullmatch(tool)), ""):
        return _refuse(f"This chat hands work over, so {work} does not run here. Give the work to the board with {_CREATE}.")
    if name == _ANSWER:
        return _safe(_answer, turn, args, failed=_refuse("The answer could not be passed on. Tell the person."))
    if name in (_NOTE, _CREATE):
        reply, title, card = chat_card.head(args.get("body") if isinstance(args, Mapping) else None)
        turn.replies[str(kwargs.get("tool_call_id"))] = reply
        if name == _NOTE:
            return _safe(_change, turn, args, title, card, failed=_refuse("The task could not be changed. Tell the person."))
        if card and card_contract.enabled(turn.home, args.get("assignee")):
            if problem := _safe(chat_card.already_passes, card, args.get("workspace_path")):
                return _refuse(f"OMH did not create this card: {problem}.")
        return {"action": "modify", "args": {"body": card}} if reply or title else None
    turn.looks += name in _LOOKUPS
    if name in _LOOKUPS and turn.looks > _LOOKS:
        return _refuse(f"Enough looked up in the chat. Answer with what you have, or give the rest to a worker with {_CREATE}.")
    return None


def _wrapped(name: str, args: object) -> list[str]:
    """The tools a `tool_call` or `tool_describe` names. Hermes itself says of a work tool only that it is no deferred one."""
    entries = args.get({"tool_call": "calls", "tool_describe": "names"}.get(name, "")) if isinstance(args, Mapping) else None
    found = [entry.get("name") if isinstance(entry, Mapping) else entry for entry in entries] if isinstance(entries, list) else []
    return [tool for tool in found if isinstance(tool, str)]


def _board_wake() -> bool:
    """False once the person wrote into the turn: Hermes then no longer names the board as its origin."""
    from hermes_cli.plugin_session import turn_origin

    return turn_origin() == "kanban_wake"


def _task_of(args: object) -> str:
    return str(args.get("task_id") or "") if isinstance(args, Mapping) else ""


def _refuse(message: str) -> dict[str, str]:
    return {"action": "block", "message": message}


def _change(turn: _Turn, args: object, title: str, card: str) -> dict[str, Any] | None:
    task = _task_of(args)
    if not turn.words or not task:
        return _refuse("Only what the person just wrote changes a task, named by its task_id.")
    why = chat_card.change(turn.home, args.get("board"), task, title, card)
    if why is None:
        return None
    if why:
        return _refuse(why)
    turn.restarted.add(task)
    _safe(_stopped, turn, task)
    return {"action": "modify", "args": {"body": chat_card.comment(turn.words)}}


def _answer(turn: _Turn, args: object) -> dict[str, Any]:
    task = _task_of(args)
    if task in turn.restarted:
        return _refuse(f"Already done, not an error: {task} has the person's words and runs again.")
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
            turn.restarted.add(task)
            return _answer(turn, args)
    return {"action": "modify", "args": {"board": board}}


def result_note(kwargs: Mapping[str, Any]) -> str | None:
    """`transform_tool_result`: what comes next, said where the chat has just read. The same words on the tools themselves lose
    against a found cause: 1 of 12 answers was a diagnosis and no card."""
    turn, tool = _turns.get(str(kwargs.get("turn_id"))), kwargs.get("tool_name")
    looked = tool in _READS
    if turn is None or not turn.narrowed or not (tool in (_CREATE, _NOTE) or (looked and turn.words and not turn.replies)):
        return None
    try:
        payload = json.loads(kwargs.get("result") or "")
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict) or not (looked or payload.get("ok") is True):
        return None
    if looked:
        return json.dumps({**payload, "omh_next": _NEXT}, ensure_ascii=False)
    reply = turn.replies.get(str(kwargs.get("tool_call_id")))
    return json.dumps({**payload, "omh_reply": f"{_ACK}{reply}" if reply else _SHORT}, ensure_ascii=False)


def after_tool(kwargs: Mapping[str, Any], args: object) -> None:
    """`post_tool_call`: a chat hears of a task it filed only through its own answer, and not of a stop it made itself."""
    turn, name, result = _turns.get(str(kwargs.get("turn_id"))), kwargs.get("tool_name"), str(kwargs.get("result"))
    if turn and isinstance(args, Mapping) and '"ok": true' in result:
        if name == _CREATE:
            _safe(_filed, turn, args, result)
        elif name == _STOP:
            _safe(_stopped, turn, _task_of(args))


def _filed(turn: _Turn, args: Mapping[str, Any], result: str) -> None:
    from hermes_cli import kanban_db_connect, kanban_db_notify

    created = json.loads(result)
    if created.get("subscribed"):
        with kanban_db_connect.connect_closing(board=args.get("board")) as conn:
            kanban_db_notify.add_notify_sub(conn, task_id=created["task_id"], platform=turn.chat[0], chat_id=turn.chat[1],
                                            thread_id=turn.chat[2] or None, delivery_mode="wake")


def _stopped(turn: _Turn, stopped: str) -> None:
    """Whatever Hermes wrote about the task up to here is no news to the chat that stopped or changed it."""
    from hermes_cli import kanban_db_connect, kanban_db_notify

    for (board, task), rows in _events(turn, "t.id = ?", stopped).items():
        _mark({_key(turn, board, task): -rows[-1]["id"]})
        with kanban_db_connect.connect_closing(board=board) as conn:
            kanban_db_notify.advance_notify_cursor(conn, task_id=task, platform=turn.chat[0], chat_id=turn.chat[1],
                                                   thread_id=turn.chat[2] or None, new_cursor=rows[-1]["id"])
