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
import sys
import time
from typing import Any

from . import card_contract, cron_policy_gate, cron_repair, kanban_board_reader, kanban_lifecycle, main_session, native_question_watch, outcome_card, persistent_input, runtime_paths, stewardship
from .iso_datetime import strict_fromisoformat
from .memory_state_files import state_file_lock

LOOP = "omh-goals"
LOOP_OPT_IN_SETTING = "open_goals_cron"
LOOP_REQUIRED = (
    "This needs an active omh-goals job. Set main_session: free and open_goals_cron: on in "
    "plugins.entries.omh.settings and open a personal chat, or resume the existing paused job. "
    "No goal was filed or changed. Ask before switching to a one-time task."
)
_OPT_IN_ON = frozenset({"1", "true", "on", "yes"})
RUN_SECONDS = 3600
_EVERY, _DAY, _WEEK, _RUNS_A_DAY = 1800, 86400, 7 * 86400, 6
_MUTE = 2 ** 62  # a subscription that has seen every event there will be
_SAID, _HEARD = "unasked", "answered"  # beside what each chat was told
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
_FILE = "omh-goals-by-oh-my-hermes.py"  # what the loop runs, and how it is known; a person may call a schedule or a script `omh-goals` too
_SCRIPT = """import importlib, importlib.util, json, pathlib, sys
bundle = {bundle!r}
if not pathlib.Path(bundle).is_dir():  # OMH was removed
    from tools.cronjob_tools import cronjob
    jobs = json.loads(cronjob(action="list", include_disabled=True))["jobs"]
    sys.exit(print(*(cronjob(action="remove", job_id=job["job_id"]) for job in jobs if job.get("script") == {file!r})))
spec = importlib.util.spec_from_file_location("_omh_goals_bundle", bundle + "/__init__.py", submodule_search_locations=[bundle])
package = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = package
spec.loader.exec_module(package)
print(importlib.import_module(spec.name + ".open_goals").look(pathlib.Path({home!r})))
"""
_loops: set[Path] = set()
_runs: dict[str, str] = {}
_sent_back: set[int] = set()  # runs whose question OMH held against the card's check


def _on(home: Path) -> bool:
    return card_contract.setting(home, "main_session") == "free"


def loop_opt_in(home: Path, omh_home: Path | None = None) -> bool:
    """Return True only when automatic ``omh-goals`` cron creation is explicitly opted in or allowlisted."""
    setting = card_contract.setting(home, LOOP_OPT_IN_SETTING)
    if setting in _OPT_IN_ON:
        return True
    if setting is not None:
        return False
    try:
        resolved_omh = Path(omh_home) if omh_home is not None else runtime_paths.plugin_homes(None, home)[0]
    except (OSError, ValueError, RuntimeError):
        resolved_omh = runtime_paths.standalone_default_omh_home(home)
    entries, _, error = cron_policy_gate.load_allowlist(resolved_omh)
    entry = cron_policy_gate.find_allowlist_entry(entries, name=LOOP)
    return bool(not error and entry and entry.allow_unbounded and entry.max_repeat is None
                and (entry.min_interval_minutes is None or entry.min_interval_minutes <= _EVERY / 60))


def managed_job(home: Path, job: Mapping[str, Any]) -> bool:
    """The live half-hour script job for this profile. A name or a leftover script alone is insufficient."""
    if job.get("script") != _FILE or job.get("no_agent") is not True or job.get("deliver") != "local":
        return False
    if job.get("enabled") is not True or job.get("paused") or job.get("state") not in ("scheduled", "running"):
        return False
    schedule, repeat = job.get("schedule"), job.get("repeat")
    if not isinstance(schedule, Mapping) or schedule.get("kind") != "interval" or schedule.get("minutes") != _EVERY // 60:
        return False
    if not isinstance(repeat, Mapping) or "times" not in repeat or repeat["times"] is not None:
        return False
    script = home / "scripts" / _FILE
    return bool(job.get("id") and _on(home) and not script.is_symlink() and script.is_file())


def loop_ready(home: Path) -> bool:
    """Read Hermes' local state even from the standalone CLI, without starting or resuming jobs."""
    jobs, error = cron_policy_gate._load_stored_jobs(home)
    return not error and any(managed_job(home, job) for job in jobs)


def _at(when: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(when))


# ---- the person's chat ----


def person_wrote(home: Path) -> None:
    """A person's turn: it makes the loop only when explicitly opted in, and answers the last message nobody asked for."""
    script, bundle, new, now = home / "scripts" / _FILE, str(Path(__file__).resolve().parent), False, int(time.time())
    if home not in _loops or not script.exists():
        allowed = loop_opt_in(home)
        body = _SCRIPT.format(bundle=bundle, file=_FILE, home=str(home))
        # A loop made earlier keeps a current script; only making one needs the opt-in.
        if allowed or (script.exists() and script.read_text(encoding="utf-8") != body):
            script.parent.mkdir(parents=True, exist_ok=True)
            with state_file_lock(main_session.told_path()):  # the gateway and a terminal chat may both be at their first message
                script.write_text(body, encoding="utf-8")
                if allowed and (new := not _loop()) and not _cron(
                        action="create", schedule=f"every {_EVERY // 60}m", name=LOOP, script=_FILE, no_agent=True, deliver="local").get("success"):
                    raise RuntimeError("the scheduler did not take the loop")
            if allowed:
                _loops.add(home)
    if _SAID not in (told := main_session._told()):  # nothing was ever said, or the record was lost: then count from now
        main_session._mark(told := {_SAID: 0 if new else now})
    if told.get(_HEARD, 0) <= told[_SAID]:
        main_session._mark({_HEARD: max(now, told[_SAID] + 1)})
        main_session._safe(_now_that_they_write, home, now)


def _now_that_they_write(home: Path, now: float) -> None:
    """What an Outcome had to ask or tell in the silent days goes out."""
    from hermes_cli import kanban_db_connect

    for board, card, _ in outcome_card._cards(home):
        if card["status"] in ("blocked", "triage", "done"):
            with kanban_db_connect.connect_closing(board=board) as conn:
                _step(conn, card, now, board)


def _cron(**kwargs: Any) -> dict[str, Any]:
    from tools.cronjob_tools import cronjob

    return json.loads(cronjob(**kwargs))


def _loop(name: object = None) -> str | None:
    """The id of the schedule that is the loop; with a name or an id, only when it is that one."""
    jobs = _cron(action="list", include_disabled=True).get("jobs", [])
    return next((job["job_id"] for job in jobs if job.get("script") == _FILE and name in (None, job["job_id"], job["name"])), None)


def end_old_watch(script: Path) -> None:
    """What a schedule still runs that `/persistent outcome` left in this home: it says once that it is over, then it goes. It may not fail each minute."""
    if re.fullmatch(r"omh-outcome-[0-9a-f]{16}\.py", script.name):
        print(main_session._safe(_last_word, script, script.parent.parent, failed=""))
        sys.exit()


def _last_word(script: Path, home: Path) -> str:
    from hermes_cli import kanban_db, kanban_db_connect

    for board in kanban_board_reader.board_slugs(home):
        with kanban_db_connect.connect_closing(board=board) as conn:
            for (task,) in conn.execute("SELECT id FROM tasks WHERE idempotency_key LIKE ? AND created_by = 'omh-outcome' "
                                        "AND status NOT IN ('done', 'archived')", (f"{script.stem}-%",)).fetchall():
                kanban_db.archive_task(conn, task)
    record = home / "runtime" / "persistent" / "outcomes" / f"{script.stem.removeprefix('omh-outcome-')}.json"
    stopped, what = record.with_name(f".{record.stem}.stopped"), "a number"
    over = stopped.exists()
    try:
        old = json.loads(record.read_text(encoding="utf-8"))
        over, what = over or old["state"] in ("met", "budget_out", "stopped"), f"\"{old['objective']}\""
    except (OSError, ValueError, RecursionError, TypeError, KeyError):
        pass  # damaged: then without its name
    if over:
        if _cron(action="remove", job_id=script.stem).get("success"):
            script.unlink()
        return ""
    if hold_back():
        return ""
    stopped.parent.mkdir(parents=True, exist_ok=True)
    stopped.touch()  # Hermes drops what a run says that removes its own schedule, so that is for the next one
    return f"OMH no longer watches {what}: `/persistent outcome` is gone. {persistent_input.OUTCOME}"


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
        task = os.environ.get("HERMES_KANBAN_TASK", "")
        card = (_card(home) or {}) if task else {}
        # A locked board must not open the guard: the cards' folder names a diagnosis without reading it.
        if task and (stewardship.is_diagnosis_key(card.get("idempotency_key"))
                     or Path(os.environ.get("HERMES_KANBAN_WORKSPACE") or "").name == stewardship.BY):
            if why := stewardship.diagnosis_tool_block(home, task, card, name, args):
                return main_session._refuse(why)
        return None
    card = _card(home) or {}
    if card.get("status") == "archived":
        return main_session._refuse("The person stopped this goal. End here, without another tool.")
    if card.get("outcome") and (why := main_session._safe(_held, home, card, str(kwargs.get("session_id") or ""), name,
                                                          failed="OMH could not read this Outcome. Try again.")):
        return main_session._refuse(why)
    if name == "kanban_schedule":
        return _park(args)
    if name == "kanban_complete" and until == "no end":
        return main_session._refuse("This goal has no end, so it is never complete. Park it with kanban_schedule.")
    if name == "kanban_block" and card and (why := _no_question(home, card, until, args.get("kind"))):
        return main_session._refuse(why)
    if _sends(name, args):
        return main_session._refuse(f"A goal messages nobody and files nothing beside its card, so {name} does not do that here. Go on in this "
                                    "card. What the person has to know goes into kanban_complete, or kanban_block when you need them.")
    return None


def _sends(name: str, args: Mapping[str, Any]) -> bool:
    return bool(_SENDS.fullmatch(name) or (name in ("terminal", "execute_code") and _SHELL.search(str(args.get("command") or args.get("code") or ""))))


def _held(home: Path, card: Mapping[str, Any], session: str, tool: str) -> str:
    from hermes_cli import kanban_db, kanban_db_connect

    run = os.environ.get("HERMES_KANBAN_RUN_ID", "")
    with kanban_db_connect.connect_closing() as conn:
        why = outcome_card.hold(conn, card, session, home, tool) if str(card["current_run_id"] or "") == run else (
            "This run of the card is over. End here, without another tool.")
        over = why and conn.execute("SELECT * FROM task_runs WHERE id = ? AND task_id = ? AND ended_at IS NOT NULL", (run, card["id"])).fetchone()
        if over:  # a model that goes on all the same costs tokens until Hermes ends it, two minutes later
            kanban_db._terminate_reclaimed_worker(over["worker_pid"], over["claim_lock"], started_at=over["worker_started_at"])
        return why


def _no_question(home: Path, card: Mapping[str, Any], until: str, kind: object) -> str:
    """Why this is the end of a run and no question. A question goes out past the limit, so news may not pass for one."""
    if kind in ("transient", "dependency"):
        return "Nobody has to answer this. Park the card with kanban_schedule and say in `until` when to try again."
    if card["current_run_id"] in _sent_back:
        return ""  # what a check sees may be enough for it and not for the goal
    where = {"omh_home": runtime_paths.plugin_home(), "hermes_home": home, "board": kanban_lifecycle._board_slug("", home), "task_id": card["id"]}
    checks = (kanban_lifecycle.load_task_contract(**where) or {}).get("verify_commands") or ()
    if not kanban_lifecycle.passes_now(Path(card["workspace_path"] or ""), checks):
        return ""
    _sent_back.add(card["current_run_id"])
    way = ("park the card with kanban_schedule" if until == "no end" else "commit what you changed, run `omh coding verify-task` and call "
           "kanban_complete; what the person should know goes into its summary")
    return f"The command in Done when passes now, so {way}. Only if the goal cannot go on without the person, call kanban_block again."


def asked(home: Path) -> None:
    """A question goes out as soon as it is on the board. One that this misses goes out at the next look."""
    from hermes_cli import kanban_db_connect

    if this_run(home):
        with kanban_db_connect.connect_closing() as conn:
            card = conn.execute("SELECT * FROM tasks WHERE id = ?", (os.environ["HERMES_KANBAN_TASK"],)).fetchone()
            _step(conn, card, time.time(), kanban_board_reader.current_board(home))


def _park(args: Mapping[str, Any]) -> dict[str, Any] | None:
    """The time goes from Hermes' timer into the reason: a card with a timer starts by itself, past the loop's limit and its log."""
    from hermes_cli.kanban_db_schedule import resolve_deadline

    now, reason = time.time(), args.get("reason") or ""
    try:
        due = resolve_deadline(reason, args.get("until")) or now + _DAY
    except (ValueError, TypeError, AttributeError):
        return None  # Hermes refuses it and says how to write it
    reason = re.sub(r"\s*SCHEDULED_UNTIL\S*", "", reason)
    return {"action": "modify", "args": {"until": "", "reason": f"{reason}{next_look(min(max(due, now + _EVERY), now + _WEEK))}"}}


def next_look(when: float = 0) -> str:
    return f"\nNext look: {datetime.fromtimestamp(when or time.time()).astimezone().isoformat(timespec='minutes')}"


def mute(board: Any, task: str, session: str = "", home: Path | None = None) -> tuple[str, str]:
    """At the start of a run: nothing that happens to a goal is told until `look` lets it. (Why it may not run, what its worker reads.)"""
    from hermes_cli import kanban_db_connect

    with kanban_db_connect.connect_closing(board=board) as conn:
        card = conn.execute("SELECT * FROM tasks WHERE id = ?", (task,)).fetchone()
        if card is None or not card_contract.goal(conn, task, card["body"]):
            return "", ""
        quiet(conn, task)
        if not card_contract.is_outcome(conn, task):
            return "", WORKER
        return (why, "") if (why := outcome_card.hold(conn, card, session, home)) else ("", outcome_card.brief(conn, card))


def quiet(conn: sqlite3.Connection, task: str) -> None:
    from hermes_cli import kanban_db_notify

    for sub in kanban_db_notify.list_notify_subs(conn, task):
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


def _silent() -> bool:
    """The days after a message that got no answer."""
    told = main_session._told()
    return told.get(_HEARD, 0) <= told.get(_SAID, 0) and time.time() < _free(told)


def _free(told: Mapping[str, int]) -> int:
    said = told.get(_SAID, 0)
    return said + (_DAY if told.get(_HEARD, 0) > said else _WEEK) if said else 0


# ---- the loop ----


def look(home: Path) -> str:
    """One wake of the loop, and what Hermes files as its record: a line for every open goal."""
    from hermes_cli import kanban_db_connect

    if not _on(home):
        _cron(action="remove", job_id=_loop())
        (home / "scripts" / _FILE).unlink(missing_ok=True)
        return "`main_session: free` is switched off, so the loop removed itself. Open goals stay on the board and wait."
    now, lines = time.time(), []
    for board in kanban_board_reader.board_slugs(home):
        if (path := kanban_board_reader.kanban_db_path(home, board)) is None or not path.is_file():
            continue
        try:  # one broken board or card costs only itself
            with kanban_db_connect.connect_closing(board=board) as conn:
                for task, made in conn.execute("SELECT t.id, e.payload FROM tasks t JOIN task_events e ON e.task_id = t.id AND e.kind = ? "
                                               "WHERE t.status != 'archived' ORDER BY t.created_at, t.rowid", (card_contract.GOAL,)).fetchall():
                    try:
                        # as it is now: the cards before it may have taken an hour
                        card = conn.execute("SELECT * FROM tasks WHERE id = ? AND status != 'archived'", (task,)).fetchone()
                        if card and json.loads(made)["home"] == str(home) and card_contract.goal(conn, task, card["body"]):
                            line = main_session._safe(_moved, conn, card, now, home, board, failed="failed: OMH could not read or move this card")
                            lines += [f"- {card['title']} ({card['id']}): {line}"] if line else []
                    except stewardship.ERRORS as err:
                        lines.append(f"- {task}: failed: OMH could not read this card ({str(err)[:200]})")
                held = [row[0] for row in conn.execute("SELECT id FROM tasks WHERE status = 'blocked' ORDER BY created_at, rowid")]
            omh_home = runtime_paths.plugin_homes(None, home)[0]
            for task in held:  # this look is a new process, so it judges with the plugin installed now
                line = main_session._safe(lambda: kanban_lifecycle.close_verified_card(
                    omh_home=omh_home, hermes_home=home, board=board, task_id=task), failed="failed: OMH could not close this verified card")
                lines += [f"- {task}: {line}"] if line else []
        except stewardship.ERRORS as err:
            lines.append(f"- board {board}: failed: OMH could not read it ({str(err)[:200]})")
    lines += main_session._safe(native_question_watch.reconcile, home, now, failed=["- native question watch: unavailable"]) or []
    lines += main_session._safe(cron_repair.tend, home, now, failed=["- cron repair: OMH could not look at the cron jobs"]) or []
    lines += main_session._safe(stewardship.tend, home, now, failed=["- stewardship: OMH could not look"]) or []
    return "\n".join([*(main_session._safe(_before) or ()), *(lines or ["Nothing to do: no goal is open."])])


def _before() -> list[str]:
    """What Hermes' own ledger says of the time before this look, when that was no finished look."""
    from cron import executions

    return [f"Before this look Hermes was off or paused: {row['error']}." if row["status"] == "missed" else "The look before this one failed."
            for row in executions.list_executions(job_id=_loop() or LOOP, limit=2)[1:] if row["status"] != "completed"]


def _moved(conn: sqlite3.Connection, card: sqlite3.Row, now: float, home: Path, board: str) -> str:
    event, payload, due = _stands(conn, card["id"], now)
    if card["status"] == "blocked" and "over" in payload:
        return _step(conn, card, now, board)
    waits = card["status"] == "scheduled" or card["status"] == "blocked" and event and event["kind"] == "gave_up"
    said, rests = outcome_card.settle(conn, card, home, board, card["status"] in ("todo", "ready") or bool(waits and now >= due))
    if said and not rests:
        card = conn.execute("SELECT * FROM tasks WHERE id = ?", (card["id"],)).fetchone()
    return said if rests else "; ".join(filter(None, (said, _step(conn, card, now, board, reconcile=True))))


def _stands(conn: sqlite3.Connection, task: str, now: float) -> tuple[sqlite3.Row | None, dict[str, Any], float]:
    """(The last event that says how the card stands, its payload, when the next run is due.) Hermes writes `spawned` for a run that OMH has parked, too."""
    event = conn.execute("SELECT id, kind, payload, created_at FROM task_events WHERE task_id = ? AND kind IN "
                         "('spawned', 'spawn_failed', 'scheduled', 'completed', 'gave_up', 'blocked', 'block_loop_detected') AND NOT (kind = 'spawned' AND "
                         "EXISTS (SELECT 1 FROM task_events e WHERE e.run_id = task_events.run_id AND e.kind = 'scheduled')) ORDER BY id DESC LIMIT 1",
                         (task,)).fetchone()
    payload = event and json.loads(event["payload"] or "{}") or {}
    return event, payload, _due(_said(payload)) or (event["created_at"] if event else now) + _DAY


def _said(payload: Mapping[str, Any]) -> str:
    return str(payload.get("reason") or payload.get("error") or "")


def _step(conn: sqlite3.Connection, card: sqlite3.Row, now: float, board: str, *, reconcile: bool = False) -> str:
    from hermes_cli import kanban_db

    state, task = card["status"], card["id"]
    if state == "running":
        since = conn.execute("SELECT MAX(started_at) FROM task_runs WHERE task_id = ?", (task,)).fetchone()[0] or now
        limit = card["max_runtime_seconds"] or RUN_SECONDS
        return f"busy: a worker is on it since {_at(since)}" if now <= since + limit + 60 else (
            f"failed: the run of {_at(since)} is past its limit of {limit // 60} minutes")
    event, payload, due = _stands(conn, task, now)
    if state in ("ready", "blocked") and event and "spawn_failed" in (event["kind"], payload.get("trigger_outcome")):
        why = f"Hermes cannot start a worker for this: {payload.get('error')}"
        first = conn.execute("SELECT MIN(created_at) FROM task_events WHERE task_id = ?1 AND kind IN ('spawn_failed', 'gave_up') AND id > COALESCE((SELECT "
                             "MAX(id) FROM task_events WHERE task_id = ?1 AND kind IN ('spawned', 'unblocked')), 0)", (task,)).fetchone()[0]
        if now - (first or now) < _EVERY or not kanban_db.block_task(conn, task, reason=why, kind="capability"):
            return f"failed: {why}"
        return _step(conn, conn.execute("SELECT * FROM tasks WHERE id = ?", (task,)).fetchone(), now, board)  # the second look: now the person has to know
    if state not in ("scheduled", "blocked", "triage", "done"):
        return _waits(state, card["last_failure_error"])
    asks = event["kind"] in main_session._QUESTIONS
    urgent = asks and not {"stuck", "over"} & payload.keys()  # that OMH gets no number, or has ended it, is news: nobody has to answer it
    number = card_contract.is_outcome(conn, task)  # its question waits in the silent days too, and then until they write
    ask_now = urgent and not (number and _silent())
    question = ask_now and state in ("blocked", "triage") and bool(str(payload.get("reason") or "").strip())
    news = "" if state == "scheduled" else _tell(conn, task, event["id"], ask_now, board if question else "", now if reconcile else None)
    if state == "done" or "over" in payload:
        return f"{'ended' if number else 'reached'}; {news}" if news else ""
    if asks:
        return f"paused: it waits for the person{news and '; '}{news}"
    last = f"{' '.join(_NEXT.sub('', _said(payload)).split())[:300] or 'no word from the last run'}{news and '; '}{news}"
    if now < due:
        return f"nothing to do before {_at(due)}. Last: {last}"
    runs = [row[0] for row in conn.execute("SELECT started_at FROM task_runs WHERE task_id = ? AND started_at > ? AND COALESCE(summary, '') NOT LIKE "
                                           "'OMH looks at it first.%' ORDER BY id DESC", (task, now - _DAY))]  # in such a one no model was called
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


def _retry_question(sub: Mapping[str, Any], board: str, task: str, event: int, now: float | None = None) -> bool:
    """Only retry a release we remember. A lost or evicted receipt must not cause a replay."""
    from hermes_cli.profiles import current_profile_name

    if (sub["delivery_mode"] not in ("wake", "notify+wake") or sub["platform"] in main_session._MACHINES or not sub["chat_id"]
            or sub["notifier_profile"] and sub["notifier_profile"] != current_profile_name("default")):
        return False
    key = main_session._chat_key((sub["platform"], sub["chat_id"], sub["thread_id"] or ""), board, task)
    retry = f"retry:{event}:{key}"
    ping = 0 if sub["platform"] == "local" else sub["last_ping_event_id"]

    def missing(told: dict[str, float]) -> bool:
        mark = told.get(key, 0)
        return event > max(abs(mark), ping) and mark != event - main_session._BEGUN

    if now is None:  # the question has just been released for the first time
        main_session._mark({retry: 0}, lambda told: retry not in told and missing(told))
        return False
    if not missing(told := main_session._told()):
        return False
    # A gateway can claim an old question just before this look. Give it a whole interval from the first observed claim.
    seen = told.get(retry, -1)
    if seen == 0:
        main_session._mark({retry: now}, lambda told: told.get(retry) == 0 and missing(told))
    # Spend the retry under the ledger lock before the board CAS, even if the process dies between the two.
    return seen > 0 and now >= seen + _EVERY and main_session._mark({retry: -1}, lambda told: told.get(retry) == seen and missing(told))


def _tell(conn: sqlite3.Connection, task: str, event: int, asks: bool, question_board: str, look_time: float | None) -> str:
    """Let the notice of `event` out of the card. Only an unanswered question can get one more try after collection."""
    from hermes_cli import kanban_db_notify

    if not (subs := kanban_db_notify.list_notify_subs(conn, task)):
        return "nobody hears of it: Hermes keeps no chat for this card"
    sub = subs[0]
    cursor = sub["last_event_id"]
    if cursor < event:
        return "on its way to the person"
    recover = question_board and len(subs) == 1
    if cursor == _MUTE:
        if not asks and (why := hold_back()):
            return f"not told yet: {why}"
    elif cursor != event or not recover or look_time is None:
        return ""
    elif not main_session._safe(_retry_question, sub, question_board, task, event, look_time):
        return ""
    if not kanban_db_notify.rewind_notify_cursor(conn, task_id=task, **{key: sub[key] for key in _CHAT}, claimed_cursor=cursor, old_cursor=event - 1):
        return ""
    if cursor == _MUTE and recover:
        main_session._safe(_retry_question, sub, question_board, task, event)
    return "on its way to the person"
