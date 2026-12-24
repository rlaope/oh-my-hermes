"""An Outcome (`main_session: free`): an open goal with a number. OMH measures it, works on it only after a yes, and ends it.

The lines `Metric:`, `Target:` and `Budget:` of a card only propose. What a person agreed to, each run's number and tokens, and the end
are events on that card, so the board is the only store and a changed text changes nothing without a new yes. Tokens come from Hermes'
own usage records, every session of the card's runs with all that was delegated from it.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
from dataclasses import asdict, dataclass, field, replace
import hashlib
import json
from pathlib import Path
import re
import shlex
import sqlite3
from typing import Any, Final

from . import card_contract, card_review, check_command, kanban_board_reader, kanban_lifecycle, open_goals, persistent_outcome, runtime_paths
from .memory_state_files import state_file_lock
from .sqlite_readonly import connect_readonly

FIRST_SECONDS: Final = 20  # the baseline is measured inside a tool hook, which Hermes ends after 30
_SECONDS: Final = 600
_LINE: Final = re.compile(r"^[ \t#*]*(metric|target|budget)[ \t*]*:[ \t*]*(.*?)[ \t*]*$", re.IGNORECASE | re.MULTILINE)
_N: Final = r"(?:\d{1,3}(?:[,_]\d{3}){1,99}|\d{1,300})(?:\.\d+)?(?![,_.]?\d|e[-+]?\d)"  # read whole or not at all, and never too long for a float
_TARGET: Final = re.compile(rf"(at most|at least|<=|>=|≤|≥)\s*([-+]?{_N})", re.IGNORECASE)
_BUDGET: Final = re.compile(rf"(?<![-−+.,\w])({_N})\s*(k|m|thousand|million)?\s*tokens?\b", re.IGNORECASE)
_NUMBER: Final = re.compile(rf"(?<!\S)([-+]?{_N})(?:%|[a-z]{{1,3}})?(?!\S)", re.IGNORECASE)
_LAST_CALLS: Final = frozenset({"terminal", "kanban_schedule", "kanban_block", "kanban_comment"})


@dataclass(frozen=True)
class Terms:
    """What a yes is given to; `held` is the project's own file that measures."""

    command: str
    argv: list[str]
    most: bool
    target: float
    budget: int
    folder: str
    held: str

    def met(self, value: float | None) -> bool:
        return value is not None and (value <= self.target if self.most else value >= self.target)


@dataclass
class State:
    """What the card's events say, folded in their order."""

    asked: Terms | None = None  # what a person was last asked, or agreed to
    yes: bool = False  # they agreed to it, and OMH has not asked again
    agreed_at: int | None = None  # the last run there was at their last yes
    ended: str = ""  # "target" while its card is still open, then "closed"
    values: dict[int, float | None] = field(default_factory=dict)  # run -> its number, None when none came; 0 is the baseline
    tokens: dict[int, int] = field(default_factory=dict)  # run -> what Hermes recorded for it
    sessions: dict[str, tuple[int, str]] = field(default_factory=dict)  # -> its run, and the home that holds its records

    @property
    def open(self) -> bool:
        return self.agreed_at is not None and self.ended != "closed"

    @property
    def used(self) -> int:
        return sum(self.tokens.values())


def lines(body: object) -> dict[str, str]:
    return {label.lower(): text for label, text in reversed(_LINE.findall(card_contract._FENCED.sub("", str(body or ""))))}


def terms(body: object, folder: str = "") -> Terms:
    """The three lines; `ValueError` says what to write instead."""
    said = lines(body)
    command = (re.search(r"`([^`]+)`", said.get("metric", "")) or ["", said.get("metric", "")])[1].strip()
    try:
        argv = shlex.split(command)
    except ValueError:
        argv = []
    # `wc` only counts what a file holds; as a check it could never fail, so cards may not name it there.
    counts = bool(argv) and check_command.program(argv[0]) == "wc"
    if not argv or (refusal := check_command.judge(["grep", *argv[1:]] if counts else argv, card=True)):
        raise ValueError(f"OMH cannot run the metric `{command}`{f' ({refusal.reason})' if argv else ''}; name one command in code marks "
                         "that prints the number, such as a committed script of the project. If there is none yet, file a task for "
                         "that script first, without `Metric:`")
    target, budget = _TARGET.search(said.get("target", "")), _BUDGET.search(said.get("budget", ""))
    if not target:
        raise ValueError("write `Target: at most N` or `Target: at least N`")
    scale = {"k": 1e3, "t": 1e3, "m": 1e6}.get((budget[2] or " ")[0].lower(), 1) if budget else 0
    tokens = int(_float(budget[1]) * scale) if budget else 0
    if tokens <= 0:
        raise ValueError("write `Budget: N tokens`, for all runs together")
    return Terms(command, argv, target[1].lower() in ("at most", "<=", "≤"), _float(target[2]), tokens, folder, _held(argv, folder))


def _float(number: str) -> float:
    return float(re.sub("[,_]", "", number))


def _held(argv: list[str], folder: str) -> str:
    script = check_command.project_file(argv)
    path = Path(folder, script or "")
    return hashlib.sha256(path.read_bytes()).hexdigest() if script and path.is_file() else ""


def measure(asked: Terms, seconds: float = _SECONDS) -> float:
    """The one number on the last line the command prints; `ValueError` when there is none."""
    if not asked.folder or not Path(asked.folder).is_dir():
        raise ValueError(f"`{asked.command}` needs the project's folder in workspace_path")
    run = kanban_lifecycle.run_check(asked.argv, workdir=Path(asked.folder), timeout=seconds)
    none = check_command.program(asked.argv[0]) == "grep" and run["exit_code"] == 1  # it counted 0
    if run["outcome"] != "exited" or not (run["exit_code"] == 0 or none):
        why = f"gave no answer within {seconds:g} seconds" if run["outcome"] == "timeout" else f"failed: {str(run['output']).strip()[-300:]}"
        raise ValueError(f"`{asked.command}` {why}")
    last = next((line for line in reversed(str(run.get("stdout") or "").splitlines()) if line.strip()), "")
    if len(found := _NUMBER.findall(last)) != 1:
        raise ValueError(f"`{asked.command}` has to print one number on its last line, and that reads: {last.strip()[:200] or '(nothing)'}")
    return _float(found[0])


# ---- what the card's events say ----


def state(conn: sqlite3.Connection, task: str) -> State:
    now = State()
    for kind, payload in conn.execute("SELECT kind, payload FROM task_events WHERE task_id = ? AND kind IN (?, 'blocked', 'completed', 'archived') ORDER BY id",
                                      (task, card_contract.OUTCOME)):
        said = json.loads(payload or "{}") or {}
        if kind in ("completed", "archived"):  # for good, though Hermes' dashboard can take the card back
            now.ended = "closed"
        elif kind == "blocked":
            if said.get("proposal"):
                now.asked, now.yes = Terms(**said["proposal"]), False
        elif "yes" in said:
            now.asked, now.yes, now.agreed_at = Terms(**said["yes"]), True, max(now.tokens)
        else:
            now.tokens = {int(run): tokens for run, tokens in said["tokens"].items()}
            if "session" in said:
                now.sessions[said["session"]] = said["run"], said["home"]
            if "value" in said:
                now.values[said["run"]], now.ended = said["value"], now.ended or said["ended"]
    return now


def _note(conn: sqlite3.Connection, task: str, **said: Any) -> None:
    from hermes_cli import kanban_db

    with kanban_db.write_txn(conn, allow_nested=True):
        kanban_db._append_event(conn, task, card_contract.OUTCOME, said)


def usage(now: State) -> set[str]:
    """Count each run's tokens again, cached ones too, as Hermes' own `insights` does; every session they are in."""
    seen, counted = set(), dict.fromkeys(now.tokens, 0)
    for session, (run, home) in now.sessions.items():
        with closing(connect_readonly(Path(home) / "state.db", timeout=2.0)) as db:
            before = set(seen)
            card_review._conversations(db, session, seen)
            new = sorted(seen - before)
            counted[run] += db.execute("SELECT COALESCE(SUM(input_tokens + output_tokens + cache_read_tokens + cache_write_tokens), 0) FROM "
                                       f"session_model_usage WHERE session_id IN ({','.join('?' * len(new))})", new).fetchone()[0]
    now.tokens = {run: max(tokens, counted[run]) for run, tokens in now.tokens.items()}  # Hermes may have deleted an old session
    return seen


def _amount(value: float | None) -> str:
    return "?" if value is None else format(value, ",.10g")


def story(now: State) -> str:
    """`cmd` 1,480 → 1,320 → ? → 940 (≤ 1,000) · 1,204,331 / 2,000,000 tokens"""
    values = [_amount(now.values.get(run)) for run in sorted(now.tokens) if run in now.values or run != max(now.tokens)]
    values = values if len(values) < 9 else [values[0], "…", *values[-6:]]
    return (f"`{now.asked.command}` {' → '.join(values)} ({'≤' if now.asked.most else '≥'} {_amount(now.asked.target)}) · "
            f"{now.used:,} / {now.asked.budget:,} tokens")


# ---- the yes ----


def open_one(home: Path, besides: str = "") -> str:
    """The Outcome of this home that is open, by name, or "". One that waits for its first yes is not open yet."""
    for _, card, now in _cards(home):
        if card["id"] != besides and now.open:
            return f"\"{card['title']}\" ({card['id']})"
    for record in sorted(persistent_outcome._dir(home).glob("*.json")):  # /persistent outcome
        said = persistent_outcome._step(persistent_outcome._load, record)[0]
        if isinstance(said, dict) and said.get("state") == "active":
            return f"\"{said.get('objective')}\" ({record.stem}, /persistent unwatch {record.stem})"
    return ""


def _cards(home: Path) -> list[tuple[str, sqlite3.Row, State]]:
    found = []
    for board in kanban_board_reader.board_slugs(home):
        if (path := kanban_board_reader.kanban_db_path(home, board)) and path.is_file():
            with closing(connect_readonly(path, timeout=2.0)) as db:
                db.row_factory = sqlite3.Row
                found += [(board, card, state(db, card["id"])) for card in db.execute(
                    "SELECT t.*, e.payload AS made FROM tasks t JOIN task_events e ON e.task_id = t.id AND e.kind = ? WHERE t.status != 'archived'",
                    (card_contract.GOAL,)).fetchall() if json.loads(card["made"])["home"] == str(home) and card_contract.is_outcome(db, card["id"])]
    return found


def baseline(body: str, folder: str, home: Path) -> float:
    """Where the number stands before any work; `ValueError` says why this Outcome cannot be proposed."""
    asked = terms(body, folder)
    if other := open_one(home):
        raise ValueError(f"one Outcome at a time, and {other} is open. Tell the person: that one has to end or be stopped first")
    value = measure(asked, FIRST_SECONDS)
    if asked.met(value):
        raise ValueError(f"`{asked.command}` gives {_amount(value)} today, so that target is reached already")
    return value


def _today(card: Mapping[str, Any], agreed: Terms) -> Terms:
    """The terms as the card and the project have them now. Lines nobody can read change nothing."""
    folder = card["workspace_path"] or ""
    try:
        return terms(card["body"], folder)
    except ValueError:
        return replace(agreed, folder=folder, held=_held(agreed.argv, folder))


def _doubts(card: Mapping[str, Any], now: State) -> tuple[str, str]:
    """Why the last yes does not cover what comes next: other terms, or a run that nobody could count."""
    uncounted = any(not tokens and run > now.agreed_at and run != card["current_run_id"] for run, tokens in now.tokens.items())
    return ("what you agreed to was changed after your yes. " if _today(card, now.asked) != now.asked else "",
            "Hermes recorded no tokens for one of its runs, so the budget cannot hold. " if uncounted else "")


def ask(conn: sqlite3.Connection, card: Mapping[str, Any], why: str = "") -> int:
    """Hold the card until a person says yes to its terms as they are now; the event that asks."""
    from hermes_cli import kanban_db

    task, now = card["id"], state(conn, card["id"])
    now.asked = _today(card, now.asked)
    text = f"◎ OMH: {why}{story(now)}"
    if kanban_db.get_task(conn, task).status == "running":
        kanban_db.block_task(conn, task, reason=text, kind="needs_input")
    with kanban_db.write_txn(conn, allow_nested=True):  # Hermes blocks no parked card
        conn.execute("UPDATE tasks SET status = 'blocked', block_kind = 'needs_input' WHERE id = ? AND status NOT IN ('running', 'done', 'archived')", (task,))
        kanban_db._append_event(conn, task, "blocked", {"reason": text, "kind": "needs_input", "proposal": asdict(now.asked)})
        return conn.execute("SELECT MAX(id) FROM task_events WHERE task_id = ?", (task,)).fetchone()[0]


def _one_at_a_time() -> Any:
    return state_file_lock(runtime_paths.plugin_home() / "runtime" / "outcome")


def propose(conn: sqlite3.Connection, task: str, home: Path, value: float) -> tuple[int, str]:
    """A card just filed: its baseline, and the question. An older proposal nobody agreed to is gone with it."""
    from hermes_cli import kanban_db, kanban_db_connect

    with _one_at_a_time():
        for board, card, now in _cards(home):
            if not now.open and not now.ended:
                with kanban_db_connect.connect_closing(board=board) as other:
                    kanban_db.archive_task(other, card["id"])
        with kanban_db.write_txn(conn):
            _note(conn, task, run=0, value=value, ended="", tokens={0: 0})
            event = ask(conn, conn.execute("SELECT * FROM tasks WHERE id = ?", (task,)).fetchone())
            # the chat that filed it shows it, so Hermes does not
            conn.execute("UPDATE kanban_notify_subs SET last_event_id = ? WHERE task_id = ?", (event, task))
    return event, f"◎ OMH: {story(state(conn, task))}"


def agree(conn: sqlite3.Connection, task: str, home: Path, proposal: Mapping[str, Any]) -> str:
    """The person said yes to that proposal. Why it does not start, or ""."""
    with _one_at_a_time():
        if other := open_one(home, task):
            return f"Not started: one Outcome at a time, and {other} is open. Tell the person; that one has to be stopped first."
        _note(conn, task, yes=proposal)
    return ""


# ---- a run ----


def hold(conn: sqlite3.Connection, card: Mapping[str, Any], session: str = "", home: Path | None = None, tool: str = "") -> str:
    """Why nobody works on this Outcome now, or "". The one gate: a claim, a worker's first turn and each of its tools ask it."""
    from hermes_cli import kanban_db

    task, run, now = card["id"], card["current_run_id"], state(conn, card["id"])
    if now.ended == "closed":
        kanban_db.archive_task(conn, task)
        return "This Outcome has ended, and an ended one never starts again. End here, without another tool."
    seen = usage(now)
    why = "".join(_doubts(card, now)) if now.yes and not tool else ""
    if why or not now.yes:
        if card["status"] in ("ready", "running"):
            ask(conn, card, why)
        return "The person has not said yes to this Outcome as it stands. End here, without another tool."
    if session and run and session not in seen:  # a delegated or a continued one is in there
        now.sessions[session], now.tokens = (run, str(home)), {run: 0} | now.tokens
        usage(now)
        _note(conn, task, run=run, session=session, home=str(home), tokens=now.tokens)
    left = now.asked.budget - now.used
    if (left <= 0 or now.ended) and tool != "kanban_schedule":
        kanban_db.schedule_task(conn, task, reason="The target is reached." if now.ended else "The token budget is used up.")
        return "The target of this Outcome is reached or its token budget is used up, and its card is parked. End here, without another tool."
    if tool and left * 10 < now.asked.budget and tool not in _LAST_CALLS:
        return (f"Only {left:,} tokens of this Outcome's budget are left. Commit what holds, undo the rest, and park the card with "
                "kanban_schedule; other tools do not run any more.")
    return ""


def brief(conn: sqlite3.Connection, card: Mapping[str, Any]) -> str:
    """What a run of an Outcome reads instead of a goal's."""
    so_far = story(state(conn, card["id"]))
    return (f"This card is an Outcome, and you are one run of it. So far: {so_far}. OMH runs that command after every run and "
            "writes the number on the card. Make one change that should move it towards the target, commit it, and park the card with "
            "kanban_schedule: `reason` says what you changed and what you expect of it, `until` is now unless something has to pass first. "
            "When an earlier change made the number worse, undo it first. Never change what is measured or how. OMH ends the card at the "
            "target, once Done when passes on the commit, or when the tokens are used up. The person hears of it only through that, or "
            "kanban_block when it cannot go on without them. Never message them another way.")


# ---- after a run, in the loop ----


def settle(conn: sqlite3.Connection, card: sqlite3.Row, home: Path, board: str) -> str:
    """Measure what the last run left, then end the Outcome or hold it for the person, as its events say. How it stands, or ""."""
    from hermes_cli import kanban_db

    task, now = card["id"], state(conn, card["id"])
    if card["status"] in ("running", "done") or not now.asked:
        return ""
    if now.ended == "closed":
        kanban_db.archive_task(conn, task)
        return "it has ended already, so its card is put away again"
    if not now.yes:
        return ""
    noted, run = now.used, max(now.tokens)
    usage(now)
    changed, uncounted = _doubts(card, now)
    if run not in now.values and not changed:
        try:
            value, why = measure(now.asked), ""
        except ValueError as error:
            value, why = None, str(error)
        if now.asked.met(value):
            why = _not_done(home, board, task)
            now.ended = "" if why else "target"
            why = why and f"The target is reached, but the card stays open: {why}"
        now.values[run] = value
        with kanban_db.write_txn(conn):  # all of it or nothing: what follows is read from the card
            _note(conn, task, run=run, value=value, ended=now.ended, tokens=now.tokens)
            kanban_db.add_comment(conn, task, "omh", f"{story(now)}\n{why}".strip())
    elif now.used > noted:
        _note(conn, task, tokens=now.tokens)
    if now.ended or now.used >= now.asked.budget and not changed:
        _end(conn, task, now)
    elif changed or uncounted:
        ask(conn, card, changed + uncounted)
    return story(now)


def _not_done(home: Path, board: str, task: str) -> str:
    """Why the card's own Done when does not hold on the commit, or ""."""
    try:
        seen = kanban_lifecycle.verify_kanban_task(omh_home=runtime_paths.plugin_home(), hermes_home=home, board=board, task_id=task)
    except (ValueError, OSError) as error:
        return str(error)
    failed = [check["check_id"] for check in seen["checks"] if check["status"] != "passed"]
    return "" if seen["ok"] else f"`{failed[0]}` fails" if failed else str(seen.get("refusal_reason"))


def _end(conn: sqlite3.Connection, task: str, now: State) -> None:
    from hermes_cli import kanban_db

    open_goals.quiet(conn, task)
    with kanban_db.write_txn(conn):  # Hermes completes no parked card; one that a worker has just taken waits for the next look
        if not conn.execute("UPDATE tasks SET status = 'blocked' WHERE id = ? AND status NOT IN ('running', 'done', 'archived')", (task,)).rowcount:
            return
    how = "The target is reached." if now.ended else "The token budget is used up and the target is not reached. Nothing more is done."
    last = kanban_db.latest_run(conn, task)
    said = open_goals._NEXT.sub("", last.summary or "").strip() if last else ""
    kanban_db.complete_task(conn, task, summary=f"◎ OMH: {story(now)}\n{how}\nThe last run said: {said or '(nothing)'}", fire_lifecycle_hook=False)
