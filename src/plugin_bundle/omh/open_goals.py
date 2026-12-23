"""Open goals (`main_session: free`): cards a worker comes back to, moved by one cron job, with news once a day at most.

A card is a goal when a person's chat wrote it with a line `Stays open: ...` (`card_contract.goal`), so the board is the only store. A
run ends by parking its card with `kanban_schedule`. `look` is that cron job, a script without a model: it starts the next run or
says why not. What a goal has to tell leaves through its card's notice, whose cursor says how far that is: `_MUTE` from a run's start
until `look` opens it, before the event while it is on its way, past it once Hermes has collected it.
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
_CHAT = ("platform", "chat_id", "thread_id")
_NEXT = re.compile(r"^Next look: (\S+)\Z", re.MULTILINE)  # OMH's own line, the last; a worker may write one too
WORKER = ("This card is an open goal, and you are one run of it: see how things stand now, do the next useful piece and show it. When the "
          "goal is reached, call kanban_complete; one with `no end` never is. Otherwise call kanban_schedule: `reason` says what you did, how "
          "things stand and what comes next, `until` is when another look is worth it. The person hears of this goal only through "
          "kanban_complete, or kanban_block when it cannot go on without them. Never message them another way.")
# A tool that sends, and a command that does it through Hermes. A reading tool of the same server stays.
_SENDS = re.compile(
    r"discord\w*|react_to_message|cronjob_manage|kanban_create|"
    r"(?:mcp|connectors)__[\w-]+?__(?!(?:[A-Z]+_)?(?:get|list|search|read|find|fetch)_)\w*(?:send|message|reply|forward|notify|sms)\w*", re.IGNORECASE)
_SHELL = re.compile(r"\bhermes(?:_cli)?\b[^\n]*?\b(?:send|chat|(?:cron|kanban) (?!list|show))")
_OURS = '".open_goals").look('
_SCRIPT = """import json, pathlib, sys
if not pathlib.Path({bundle!r}).is_dir():  # OMH was removed
    from tools.cronjob_tools import cronjob
    jobs = json.loads(cronjob(action="list", include_disabled=True))["jobs"]
    sys.exit(print(*(cronjob(action="remove", job_id=job["job_id"]) for job in jobs if job.get("script") == pathlib.Path(__file__).name)))
{load}print(importlib.import_module(spec.name + ".open_goals").look(pathlib.Path({home!r})))
"""
_loops: set[Path] = set()
_runs: dict[str, str] = {}
_sent_back: set[int] = set()  # runs whose question OMH held against the card's check


def _on(home: Path) -> bool:
    return card_contract.setting(home, "main_session") == "free"


def _at(when: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(when))


# ---- the person's chat ----


def person_wrote(home: Path) -> None:
    """A person's turn: it makes the loop when there is none, and it answers the last message nobody asked for."""
    script, bundle, new, now = _script(home), str(Path(__file__).resolve().parent), False, int(time.time())
    if home not in _loops or not script.exists():
        script.parent.mkdir(parents=True, exist_ok=True)
        with state_file_lock(main_session.told_path()):  # the gateway and a terminal chat may both be at their first message
            script.write_text(_SCRIPT.format(bundle=bundle, load=persistent_outcome.LOAD_BUNDLE.format(bundle=bundle), home=str(home)), encoding="utf-8")
            if (new := _loop(home) is None) and not persistent_outcome._cron(
                    action="create", schedule=f"every {_EVERY // 60}m", name=LOOP, script=script.name, no_agent=True, deliver="local").get("success"):
                raise RuntimeError("the scheduler did not take the loop")
        _loops.add(home)
    if _SAID not in (told := main_session._told()):  # nothing was ever said, or the record was lost: then count from now
        main_session._mark(told := {_SAID: 0 if new else now})
    if told.get(_HEARD, 0) <= told[_SAID]:
        main_session._mark({_HEARD: max(now, told[_SAID] + 1)})


def _script(home: Path) -> Path:
    """The loop's own file. A person's file of that name stays as it is."""
    names = (home / "scripts" / f"{LOOP}{end}.py" for end in ("", *(f"-{number}" for number in range(2, 100))))
    return next(path for path in names if not path.exists() or _OURS in path.read_text(encoding="utf-8", errors="replace"))


def _jobs() -> list[dict[str, Any]]:
    return persistent_outcome._cron(action="list", include_disabled=True).get("jobs", [])


def _loop(home: Path) -> str | None:
    return next((job["job_id"] for job in _jobs() if job.get("script") == _script(home).name), None)


def is_loop(home: Path, name: object) -> bool:
    return [job["job_id"] for job in _jobs() if name in (job["job_id"], job["name"])] == [_loop(home)]


def stop(board: Any, task: str) -> str:
    """For good: Hermes ends a run of an archived card, and nothing starts one. What to tell the person, or "" for a card that is no goal."""
    from hermes_cli import kanban_db, kanban_db_connect, kanban_db_notify

    with kanban_db_connect.connect_closing(board=board) as conn:
        card = kanban_db.get_task(conn, task)
        if card is None or not card_contract.goal(conn, task, card.body):
            return ""
        for sub in kanban_db_notify.list_notify_subs(conn, task):
            kanban_db_notify.remove_notify_sub(conn, task_id=task, **{key: sub[key] for key in _CHAT})
        kanban_db.archive_task(conn, task)
        end = conn.execute("SELECT payload FROM task_events WHERE task_id = ? AND kind = 'archive_worker_termination' ORDER BY id DESC", (task,)).fetchone()
    lives = end and (how := json.loads(end[0])).get("prev_pid") and not how.get("terminated")
    return ("Done, not an error: this goal is stopped for good and no worker comes back to it. Tell the person in one line." + (
        " Say too that its last worker still runs: Hermes could not end it, and OMH refuses its next tool call." if lives else ""))


def seen(board: Any, task: str, event: int) -> bool:
    """The person read a goal's question in the chat before the loop let it out, so nothing is left to tell. False for a card that is no goal."""
    from hermes_cli import kanban_db, kanban_db_connect, kanban_db_notify

    with kanban_db_connect.connect_closing(board=board) as conn:
        if not card_contract.goal(conn, task, kanban_db.get_task(conn, task).body):
            return False
        for sub in kanban_db_notify.list_notify_subs(conn, task):
            _let_out(conn, sub, event)
    return True


# ---- a run of a goal ----


def _card(home: Path) -> dict[str, Any] | None:
    return kanban_lifecycle._read_hermes_task_snapshot(home, kanban_lifecycle._board_slug("", home), os.environ.get("HERMES_KANBAN_TASK", ""))


def this_run(home: Path) -> str:
    """The `Stays open` of the goal this process works on; "" anywhere else."""
    task = os.environ.get("HERMES_KANBAN_TASK", "")
    if task and task not in _runs and (card := _card(home)):
        _runs[task] = card["goal"]
    return _runs.get(task, "")


def before_tool(kwargs: Mapping[str, Any], args: Mapping[str, Any]) -> dict[str, Any] | None:
    name, home = str(kwargs.get("tool_name") or ""), runtime_paths.plugin_home(kwargs.get("hermes_home"), hermes=True)
    if not (until := this_run(home)):
        return None
    card = _card(home) or {}
    if card.get("status") == "archived":
        return main_session._refuse("The person stopped this goal. End here, without another tool.")
    if name == "kanban_schedule":
        return _park(args)
    if name == "kanban_complete" and until == "no end":
        return main_session._refuse("This goal has no end, so it is never complete. Park it with kanban_schedule.")
    if name == "kanban_block" and card and (why := _no_question(home, card, until, args.get("kind"))):
        return main_session._refuse(why)
    if _SENDS.fullmatch(name) or (name in ("terminal", "execute_code") and _SHELL.search(str(args.get("command") or args.get("code") or ""))):
        return main_session._refuse(f"A goal messages nobody and files nothing beside its card, so {name} does not do that here. Go on in this "
                                    "card. What the person has to know goes into kanban_complete, or kanban_block when you need them.")
    return None


def _no_question(home: Path, card: Mapping[str, Any], until: str, kind: object) -> str:
    """Why this is the end of a run and no question. A question goes out past the limit, so news may not pass for one."""
    if kind in ("transient", "dependency"):
        return "Nobody has to answer this. Park the card with kanban_schedule and say in `until` when to try again."
    where = {"omh_home": runtime_paths.plugin_home(), "hermes_home": home, "board": kanban_lifecycle._board_slug("", home), "task_id": card["id"]}
    checks = (kanban_lifecycle.load_task_contract(**where) or {}).get("verify_commands") or ()
    if not kanban_lifecycle.passes_now(Path(card["workspace_path"] or ""), checks):
        return ""
    run, receipt = card["current_run_id"], kanban_lifecycle.load_task_receipt(**where) or {}
    if until != "no end" and receipt.get("ok") and receipt["run_id"] == run and kanban_lifecycle.evaluate_completion_gate(
            **where, tool_name="kanban_complete")[0]:
        return ("OMH ran this card's check and it passed, so the goal is reached and nothing is left to ask: call kanban_complete. What the "
                "person should know goes into its summary.")
    if run in _sent_back:
        return ""
    _sent_back.add(run)
    way = "park the card with kanban_schedule" if until == "no end" else "commit what you changed, run `omh coding verify-task` and call kanban_complete"
    return f"The command in Done when passes now. If that settles it, {way}. If the goal cannot go on without the person, call kanban_block again."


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

    with kanban_db_connect.connect_closing(board=board) as conn:
        card = kanban_db.get_task(conn, task)
        for sub in kanban_db_notify.list_notify_subs(conn, task) if card and card_contract.goal(conn, task, card.body) else ():
            kanban_db_notify.advance_notify_cursor(conn, task_id=task, new_cursor=_MUTE, **{key: sub[key] for key in _CHAT})


# ---- messages nobody asked for ----


def hold_back() -> str:
    """Take the one message goals and Outcomes may send now, or say why not. Without the choice there is no limit."""
    if not _on(runtime_paths.plugin_home(hermes=True)):
        return ""
    now = time.time()
    main_session._mark({_SAID: int(now)}, lambda told: _SAID not in told)  # the record was lost: count from now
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

    if not _on(home):
        persistent_outcome._cron(action="remove", job_id=_loop(home))
        _script(home).unlink(missing_ok=True)
        return "`main_session: free` is switched off, so the loop removed itself. Open goals stay on the board and wait."
    now, lines = time.time(), []
    for board in kanban_board_reader.board_slugs(home):
        if (path := kanban_board_reader.kanban_db_path(home, board)) is None or not path.is_file():
            continue
        with kanban_db_connect.connect_closing(board=board) as conn:
            for card in conn.execute("SELECT t.*, e.payload AS made FROM tasks t JOIN task_events e ON e.task_id = t.id AND e.kind = ? "
                                     "WHERE t.status != 'archived' ORDER BY t.created_at, t.rowid", (card_contract.GOAL,)).fetchall():
                if json.loads(card["made"])["home"] == str(home) and card_contract.stays_open(card["body"]):
                    line = main_session._safe(_step, conn, card, now, failed="failed: OMH could not read or move this card")
                    lines += [f"- {card['title']} ({card['id']}): {line}"] if line else []
    return "\n".join([*(main_session._safe(_before, home) or ()), *(lines or ["Nothing to do: no goal is open."])])


def _before(home: Path) -> list[str]:
    """What Hermes' own ledger says of the time before this look, when that was no finished look."""
    from cron import executions

    return [f"Before this look Hermes was off or paused: {row['error']}." if row["status"] == "missed" else "The look before this one failed."
            for row in executions.list_executions(job_id=_loop(home) or LOOP, limit=2)[1:] if row["status"] != "completed"]


def _step(conn: sqlite3.Connection, card: sqlite3.Row, now: float) -> str:
    from hermes_cli import kanban_db

    state, task = card["status"], card["id"]
    if state == "running":
        since = conn.execute("SELECT MAX(started_at) FROM task_runs WHERE task_id = ?", (task,)).fetchone()[0] or now
        limit = card["max_runtime_seconds"] or RUN_SECONDS
        return f"busy: a worker is on it since {_at(since)}" if now <= since + limit + 60 else (
            f"failed: the run of {_at(since)} is past its limit of {limit // 60} minutes")
    event = conn.execute("SELECT id, kind, payload, created_at FROM task_events WHERE task_id = ? AND kind IN "
                         "('spawned', 'spawn_failed', 'scheduled', 'completed', 'gave_up', 'blocked', 'block_loop_detected') ORDER BY id DESC LIMIT 1",
                         (task,)).fetchone()
    payload = event and json.loads(event["payload"] or "{}") or {}
    if state in ("ready", "blocked") and event and "spawn_failed" in (event["kind"], payload.get("trigger_outcome")):
        why = f"Hermes cannot start a worker for this: {payload.get('error')}"
        first = conn.execute("SELECT MIN(created_at) FROM task_events WHERE task_id = ?1 AND kind IN ('spawn_failed', 'gave_up') AND id > COALESCE((SELECT "
                             "MAX(id) FROM task_events WHERE task_id = ?1 AND kind IN ('spawned', 'unblocked')), 0)", (task,)).fetchone()[0]
        if now - (first or now) < _EVERY or not kanban_db.block_task(conn, task, reason=why, kind="capability"):
            return f"failed: {why}"
        return _step(conn, conn.execute("SELECT * FROM tasks WHERE id = ?", (task,)).fetchone(), now)  # the second look: now the person has to know
    if state not in ("scheduled", "blocked", "triage", "done"):
        return _waits(state, card["last_failure_error"])
    asks = event["kind"] in main_session._QUESTIONS
    news = "" if state == "scheduled" else _tell(conn, task, event["id"], asks)
    if state == "done":
        return f"reached; {news}" if news else ""
    if asks:
        return f"paused: it waits for the person{news and '; '}{news}"
    reason = str(payload.get("reason") or payload.get("error") or "")
    due = _due(reason) or event["created_at"] + _DAY
    last = f"{' '.join(_NEXT.sub('', reason).split())[:300] or 'no word from the last run'}{news and '; '}{news}"
    if now < due:
        return f"nothing to do before {_at(due)}. Last: {last}"
    runs = [row[0] for row in conn.execute("SELECT started_at FROM task_runs WHERE task_id = ? AND started_at > ? ORDER BY id DESC", (task, now - _DAY))]
    if len(runs) >= _RUNS_A_DAY:
        return f"over the limit of {_RUNS_A_DAY} runs in 24 hours, next after {_at(runs[_RUNS_A_DAY - 1] + _DAY)}. Last: {last}"
    if not kanban_db.unblock_task(conn, task):
        return "not woken: it changed a moment ago"
    landed = kanban_db.get_task(conn, task).status  # not `ready` while a card it depends on is open
    return f"{'woken, a worker goes on' if landed == 'ready' else _waits(landed)}. Last: {last}"


def _waits(state: str, error: str | None = None) -> str:
    why = {"ready": "it waits for a free worker", "todo": "it waits for another card", "review": "it is with a reviewer"}.get(state, state)
    return f"busy: {why}" + (f". Hermes' last error: {error[:300]}" if error else "")


def _due(reason: str) -> float | None:
    found = _NEXT.search(reason)
    try:
        return strict_fromisoformat(found[1]).timestamp() if found else None
    except ValueError:
        return None


def _tell(conn: sqlite3.Connection, task: str, event: int, asks: bool) -> str:
    """Let the notice of `event` out of the card, once; "" when Hermes has collected it. Only news waits for its turn."""
    from hermes_cli import kanban_db_notify

    subs = kanban_db_notify.list_notify_subs(conn, task)
    if not subs:
        return "nobody hears of it: Hermes keeps no chat for this card"
    if event <= subs[0]["last_event_id"] < _MUTE:
        return ""
    if subs[0]["last_event_id"] == _MUTE:
        if not asks and (why := hold_back()):
            return f"not told yet: {why}"
        _let_out(conn, subs[0], event - 1)
    return "on its way to the person"


def _let_out(conn: sqlite3.Connection, sub: Mapping[str, Any], cursor: int) -> None:
    from hermes_cli import kanban_db_notify

    kanban_db_notify.rewind_notify_cursor(conn, task_id=sub["task_id"], **{key: sub[key] for key in _CHAT}, claimed_cursor=_MUTE, old_cursor=cursor)
