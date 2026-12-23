"""Open goals (`main_session: free`): cards a worker comes back to, moved by one cron job, with one message a day at most.

A line `Stays open: ...` in a card's body makes it a goal, so the board is the only store. A run ends by parking its card with
`kanban_schedule`. `look` is that cron job, a script without a model: it starts the next run or says why not. What a goal has to
tell leaves through its card's notice alone, which is mute from a run's start until `look` opens it.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Any

from . import card_contract, kanban_board_reader, kanban_lifecycle, main_session, persistent_outcome, runtime_paths
from .iso_datetime import strict_fromisoformat
from .memory_state_files import state_file_lock

LOOP = "omh-goals"
RUN_SECONDS = 3600
_EVERY, _DAY, _WEEK, _RUNS_A_DAY = 1800, 86400, 7 * 86400, 6
_MUTE = 2 ** 62  # a subscription that has seen every event there will be
MARKS = _SAID, _HEARD = "unasked", "answered"  # beside what each chat was told
_QUESTIONS = ("blocked", "block_loop_detected", "review_requested")
_NEXT = re.compile(r"^Next look: (\S+)\Z", re.MULTILINE)  # OMH's own line, the last; a worker may write one too
WORKER = ("This card is an open goal, and you are one run of it: see how things stand now, do the next useful piece and show it. When the "
          "goal is reached, call kanban_complete; one with `no end` never is. Otherwise call kanban_schedule: `reason` says what you did, how "
          "things stand and what comes next, `until` is when another look is worth it. The person hears of this goal only through "
          "kanban_complete, or kanban_block when it cannot go on without them. Never message them another way.")
# A tool that sends, and a command that does it through Hermes. A reading tool of the same server stays.
_SENDS = re.compile(
    r"discord|discord_admin|react_to_message|cronjob_manage|kanban_create|"
    r"(?:mcp|connectors)__\w+?__(?!(?:[A-Z]+_)?(?:get|list|search|read|find|fetch)_)\w*(?:send|message|reply|forward|notify|sms)\w*", re.IGNORECASE)
_SHELL = re.compile(r"\bhermes(?:_cli)?\b[^\n]*?\b(?:send|cron|kanban|chat)\b")
_SCRIPT = """import pathlib, sys
if not pathlib.Path({bundle!r}).is_dir():  # OMH was removed
    from tools.cronjob_tools import cronjob
    sys.exit(print(cronjob(action="remove", job_id={loop!r})))
{load}print(importlib.import_module(spec.name + ".open_goals").look(pathlib.Path({home!r})))
"""
_loops: set[Path] = set()
_runs: dict[str, str] = {}


def _on(home: Path) -> bool:
    return card_contract.setting(home, "main_session") == "free"


def _at(when: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(when))


# ---- the person's chat ----


def person_wrote(home: Path) -> None:
    """A person's turn: it answers the last message nobody asked for, and the first one of a process makes the loop."""
    told = main_session._told()
    if told.get(_HEARD, 0) <= told.get(_SAID, -1):
        main_session._mark({_HEARD: max(int(time.time()), told[_SAID] + 1)})
    if home in _loops:
        return
    script, bundle = home / "scripts" / f"{LOOP}.py", str(Path(__file__).resolve().parent)
    script.parent.mkdir(parents=True, exist_ok=True)
    with state_file_lock(main_session.told_path()):  # the gateway and a terminal chat may both be at their first message
        script.write_text(_SCRIPT.format(bundle=bundle, load=persistent_outcome.LOAD_BUNDLE.format(bundle=bundle), home=str(home), loop=LOOP),
                          encoding="utf-8")
        if _loop() is None and not persistent_outcome._cron(
                action="create", schedule=f"every {_EVERY // 60}m", name=LOOP, script=script.name, no_agent=True, deliver="local").get("success"):
            raise RuntimeError("the scheduler did not take the loop")
    _loops.add(home)


def _loop() -> str | None:
    jobs = persistent_outcome._cron(action="list", include_disabled=True).get("jobs", [])
    return next((job["job_id"] for job in jobs if job["name"] == LOOP), None)


def is_loop(job: object) -> bool:
    return bool(job) and job in (LOOP, _loop())


def stop(home: Path, board: Any, task: str) -> bool:
    """For good: Hermes ends a run of an archived card, and nothing starts one. `kanban_block` cannot stop a parked card."""
    from hermes_cli import kanban_db, kanban_db_connect, kanban_db_notify

    with kanban_db_connect.connect_closing(board=board) as conn:
        card = kanban_db.get_task(conn, task)
        if card is None or not card_contract.stays_open(card.body):
            return False
        for sub in kanban_db_notify.list_notify_subs(conn, task):
            kanban_db_notify.remove_notify_sub(conn, task_id=task, **{key: sub[key] for key in ("platform", "chat_id", "thread_id")})
        return card.status == "archived" or kanban_db.archive_task(conn, task)


# ---- a run of a goal ----


def this_run(home: Path) -> str:
    """The `Stays open` of the card this process works on; "" anywhere else."""
    task = os.environ.get("HERMES_KANBAN_TASK", "")
    if task and task not in _runs:
        card = kanban_lifecycle._read_hermes_task_snapshot(home, kanban_lifecycle._board_slug("", home), task) if _on(home) else {}
        if card is None:
            return ""
        _runs[task] = card_contract.stays_open(card.get("body"))
    return _runs.get(task, "")


def before_tool(kwargs: Mapping[str, Any], args: Mapping[str, Any]) -> dict[str, Any] | None:
    if not os.environ.get("HERMES_KANBAN_TASK"):
        return None
    name, until = str(kwargs.get("tool_name") or ""), this_run(runtime_paths.plugin_home(kwargs.get("hermes_home"), hermes=True))
    if not until:
        return None
    if name == "kanban_schedule":
        return _park(args)
    if name == "kanban_complete" and until == "no end":
        return main_session._refuse("This goal has no end, so it is never complete. Park it with kanban_schedule.")
    if _SENDS.fullmatch(name) or (name in ("terminal", "execute_code") and _SHELL.search(str(args.get("command") or args.get("code") or ""))):
        return main_session._refuse(f"A goal messages nobody and files nothing beside its card, so {name} does not do that here. Go on in this "
                                    "card. What the person has to know goes into kanban_complete, or kanban_block when you need them.")
    return None


def _park(args: Mapping[str, Any]) -> dict[str, Any] | None:
    """The time goes from Hermes' timer into the reason: a card with a timer starts by itself, past the loop's limit and its log."""
    from hermes_cli.kanban_db_schedule import resolve_deadline

    now, reason = time.time(), args.get("reason") or ""
    try:
        due = resolve_deadline(reason, args.get("until")) or now + _DAY
    except (ValueError, TypeError, AttributeError):
        return None  # Hermes refuses it and says how to write it
    due = datetime.fromtimestamp(min(max(due, now + _EVERY), now + _WEEK)).astimezone()
    reason = re.sub(r"\s*SCHEDULED_UNTIL\S*", "", reason)
    return {"action": "modify", "args": {"until": "", "reason": f"{reason}\nNext look: {due.isoformat(timespec='minutes')}"}}


def mute(board: Any, task: str) -> None:
    """At the start of a run: nothing that happens to a goal is told until `look` lets it."""
    from hermes_cli import kanban_db, kanban_db_connect, kanban_db_notify

    if not _on(runtime_paths.plugin_home(hermes=True)):
        return
    with kanban_db_connect.connect_closing(board=board) as conn:
        card = kanban_db.get_task(conn, task)
        for sub in kanban_db_notify.list_notify_subs(conn, task) if card and card_contract.stays_open(card.body) else ():
            kanban_db_notify.advance_notify_cursor(conn, task_id=task, new_cursor=_MUTE,
                                                   **{key: sub[key] for key in ("platform", "chat_id", "thread_id")})


# ---- messages nobody asked for ----


def hold_back() -> str:
    """Take the one message goals and Outcomes may send now, or say why not. Without the choice there is no limit."""
    if not _on(runtime_paths.plugin_home(hermes=True)):
        return ""
    now = time.time()
    if main_session._mark({_SAID: int(now)}, lambda told: now >= _free(told)):
        return ""
    told = main_session._told()
    why = "one message in 24 hours" if told.get(_HEARD, 0) > told[_SAID] else "the last one got no answer"
    return f"{why}, so not before {_at(_free(told))}"


def _free(told: Mapping[str, int]) -> int:
    said = told.get(_SAID, 0)
    return said + (_DAY if told.get(_HEARD, 0) > said else _WEEK) if said else 0


# ---- the loop ----


def look(home: Path) -> str:
    """One wake of the loop, and what Hermes files as its record: a line for every open goal."""
    from hermes_cli import kanban_db_connect
    from hermes_cli.profiles import current_profile_name

    if not _on(home):
        persistent_outcome._cron(action="remove", job_id=LOOP)
        (home / "scripts" / f"{LOOP}.py").unlink(missing_ok=True)
        return "`main_session: free` is switched off, so the loop removed itself. Open goals stay on the board and wait."
    now, lines = time.time(), []
    for board in kanban_board_reader.board_slugs(home):
        if (path := kanban_board_reader.kanban_db_path(home, board)) is None or not path.is_file():
            continue
        with kanban_db_connect.connect_closing(board=board) as conn:
            for card in conn.execute("SELECT * FROM tasks WHERE status != 'archived' AND created_by = ? AND body LIKE '%stays open%' "
                                     "ORDER BY created_at, rowid", (current_profile_name("worker") or "worker",)).fetchall():
                if card_contract.stays_open(card["body"]):
                    line = main_session._safe(_step, conn, board, card, now, failed="failed: OMH could not read or move this card")
                    lines += [f"- {card['title']} ({card['id']}): {line}"] if line else []
    return "\n".join([*(main_session._safe(_before) or ()), *(lines or ["Nothing to do: no goal is open."])])


def _before() -> list[str]:
    """What Hermes' own ledger says of the time before this look, when that was no finished look."""
    from cron import executions

    return [f"Before this look Hermes was off or paused: {row['error']}." if row["status"] == "missed" else "The look before this one failed."
            for row in executions.list_executions(job_id=_loop() or LOOP, limit=2)[1:] if row["status"] != "completed"]


def _step(conn: sqlite3.Connection, board: str, card: sqlite3.Row, now: float) -> str:
    from hermes_cli import kanban_db

    state, task = card["status"], card["id"]
    if state == "running":
        since = conn.execute("SELECT MAX(started_at) FROM task_runs WHERE task_id = ?", (task,)).fetchone()[0] or now
        limit = card["max_runtime_seconds"] or RUN_SECONDS
        return f"busy: a worker is on it since {_at(since)}" if now <= since + limit + 60 else (
            f"failed: the run of {_at(since)} is past its limit of {limit // 60} minutes")
    if state not in ("scheduled", "blocked", "triage", "review", "done"):
        return "busy: it waits for a free worker"
    event = conn.execute("SELECT id, kind, payload, created_at FROM task_events WHERE task_id = ? AND kind IN "
                         "('scheduled', 'completed', 'gave_up', 'blocked', 'block_loop_detected', 'review_requested') ORDER BY id DESC LIMIT 1",
                         (task,)).fetchone()
    payload = json.loads(event["payload"] or "{}") or {}
    news = "" if state == "scheduled" else _tell(conn, board, task, event["id"])
    if state == "done":
        return f"reached; {news}" if news else ""
    if event["kind"] in _QUESTIONS:
        return f"paused: it waits for the person{news and '; '}{news}"
    reason = str(payload.get("reason") or payload.get("error") or "")
    due = _due(reason) or event["created_at"] + _DAY
    last = f"{' '.join(_NEXT.sub('', reason).split())[:300] or 'no word from the last run'}{news and '; '}{news}"
    if now < due:
        return f"nothing to do before {_at(due)}. Last: {last}"
    runs = [row[0] for row in conn.execute("SELECT started_at FROM task_runs WHERE task_id = ? AND started_at > ? ORDER BY id DESC", (task, now - _DAY))]
    if len(runs) >= _RUNS_A_DAY:
        return f"over the limit of {_RUNS_A_DAY} runs in 24 hours, next after {_at(runs[_RUNS_A_DAY - 1] + _DAY)}. Last: {last}"
    return f"woken, a worker goes on. Last: {last}" if kanban_db.unblock_task(conn, task) else "not woken: it changed a moment ago"


def _due(reason: str) -> float | None:
    found = _NEXT.search(reason)
    try:
        return strict_fromisoformat(found[1]).timestamp() if found else None
    except ValueError:
        return None


def _tell(conn: sqlite3.Connection, board: str, task: str, event: int) -> str:
    """Let the notice of `event` out of the card, once; "" when the person has read it."""
    from hermes_cli import kanban_db_notify

    subs = kanban_db_notify.list_notify_subs(conn, task)
    if not subs:
        return "no chat to tell it in"
    where = {key: subs[0][key] for key in ("platform", "chat_id", "thread_id")}
    if abs(main_session._told().get("|".join((*(value or "" for value in where.values()), board, task)), 0)) >= event:
        return ""
    if why := hold_back():
        return f"not told yet: {why}"
    kanban_db_notify.rewind_notify_cursor(conn, task_id=task, **where, claimed_cursor=subs[0]["last_event_id"], old_cursor=event - 1)
    return "the person is told now"
