"""An Outcome (`main_session: free`): an open goal with a number. OMH measures it, works on it only after a yes, and ends it.

The lines `Metric:`, `Target:` and `Budget:` of a card only propose. What a person agreed to, each run's number and tokens, and the end
are events on that card, so the board is the only store and a changed text changes nothing without a new yes. Tokens come from Hermes'
own usage records, every session of the card's runs with all that was delegated from it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import asdict, dataclass, field, replace
import hashlib
import json
from pathlib import Path
import re
import shlex
import sqlite3
import statistics
import time
from typing import Any, Final

from . import card_contract, card_review, check_command, kanban_board_reader, kanban_lifecycle, open_goals, runtime_paths
from .memory_state_files import state_file_lock
from .sqlite_readonly import connect_readonly

FIRST_SECONDS: Final = 20  # the baseline is measured inside a tool hook, which Hermes ends after 30
_SECONDS: Final = 600
_READINGS: Final = 5  # one alone can be a swing: a start-up time reads up to a quarter more or less by itself
_LINE: Final = re.compile(r"^[ \t#*]*(metric|target|budget)[ \t*]*:[ \t*]*(.*?)[ \t*]*$", re.IGNORECASE | re.MULTILINE)
_N: Final = r"(?:\d{1,3}(?:[,_]\d{3}){1,99}|\d{1,300})(?:\.\d+)?(?![,_.]?\d|e[-+]?\d)"  # read whole or not at all, and never too long for a float
_TARGET: Final = re.compile(rf"(keep[\s*]+)?(at most|at least|<=|>=|≤|≥)\s*([-+]?{_N})", re.IGNORECASE)
_BUDGET: Final = re.compile(rf"(?<![-−+.,\w])({_N})\s*(k|m|thousand|million)?\s*tokens?\b", re.IGNORECASE)
_NUMBER: Final = re.compile(rf"[-+]?{_N}")
_PARTS: Final = {"folder": "folder", "command": "command", "most": "target", "target": "target", "keep": "target", "budget": "budget",
                 "held": "measuring script"}  # of `Terms`, as the person reads them
HOW: Final = (  # the chat reads it when it files such a card, not in every turn
    "an Outcome has three lines of its own, also for a number that is only to be watched: a worker starts when it leaves its range and does then what "
    "Constraints allow, even if that is only to tell the person. `Metric:` is in code marks the one command that prints the number alone on its last "
    "line, such as a committed script of the project or `grep -c`. Only if none can, file a task for such a script first, without "
    "`Metric:`, and say that the Outcome comes after it. `Target: at most N` or `Target: at least N`, with `keep` before it when the number has to stay "
    "there, also when it is there today. `Budget: N tokens` is for all runs together, and even a small run takes about 200,000. OMH measures, "
    "shows the person number, target and budget below your answer, and starts only after their yes, so Reply asks for it. Done when is what "
    "has to stay true, such as the tests")
_LAST_CALLS: Final = frozenset({"terminal", "kanban_schedule", "kanban_block", "kanban_comment"})


@dataclass(frozen=True)
class Terms:
    """What a yes is given to; `held` is the project's own file that measures."""

    command: str
    argv: list[str]
    most: bool
    target: float
    keep: bool  # the number has to stay there, so reaching it is no end
    budget: int
    folder: str
    held: str

    def met(self, value: float | None) -> bool | None:
        return None if value is None else value <= self.target if self.most else value >= self.target

    def closer(self, value: float, before: float) -> bool:
        return value < before if self.most else value > before


@dataclass
class State:
    """What the card's events say, folded in their order."""

    asked: Terms | None = None  # what a person was last asked, or agreed to
    yes: bool = False  # they agreed to it, and OMH has not asked again
    agreed_at: int | None = None  # the last run there was at their last yes
    ended: str = ""  # "target" while its card is still open, then "closed"
    undone: bool | None = False  # Done when fails since a run, wherever the number is; None: nobody has looked since that run
    stuck: bool = False  # it is blocked because OMH gets no number, and nothing followed
    answered: bool = False  # they said yes, and nothing followed: Hermes ended in between
    given_up: str = ""  # Hermes gave up on its worker, and none has worked since: "new" until OMH looks, then "seen"
    done: str = ""  # which Done when OMH has last looked at, or was there when the card was filed
    last: tuple[float, float] | None = None  # the last number that came, and how much its own readings differed
    before: tuple[float, float] | None = None  # the same for the one that the next runs have to improve
    helped: int = 0  # the last run that improved it, or after which all was as it should be, or the last one before their yes
    values: dict[int, list[float | None]] = field(default_factory=dict)  # run -> its number, None when none came, and what it was later; 0 is before any
    tokens: dict[int, int] = field(default_factory=dict)  # run -> what Hermes recorded for it
    sessions: dict[str, tuple[int, str]] = field(default_factory=dict)  # -> its run, and the home that holds its records

    @property
    def open(self) -> bool:
        return self.agreed_at is not None and self.ended != "closed"

    @property
    def used(self) -> int:
        return sum(self.tokens.values())

    @property
    def value(self) -> float | None:
        return self.values[max(self.values)][-1]

    @property
    def rests(self) -> bool:
        """There is nothing for a worker to do: the number is where it should be, or nobody knows one to keep or after Hermes gave up."""
        stands = self.asked and self.asked.met(self.value)
        return bool(stands and not self.undone or self.asked and stands is None and (self.asked.keep or self.given_up))

    def saw(self, run: int, value: float | None, undone: bool | None, differ: float) -> None:
        """The number after that run, or one that it had later by itself, and how much its readings `differ`."""
        later = run in self.values
        self.values.setdefault(run, []).append(value)
        self.undone = undone
        if value is None:
            return
        self.last = value, differ
        if self.before is None or self.asked.keep and self.asked.met(value) and undone is False or not later and (
                self.asked.closer(value, self.before[0]) and abs(value - self.before[0]) > max(differ, self.before[1])):
            self.helped, self.before = run, self.last
        elif later and self.asked.closer(self.before[0], value):  # it went worse by itself, and the next run starts from there
            self.before = self.last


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
    if not argv or (refusal := check_command.judge(argv, card=True)):
        raise ValueError(f"OMH cannot run the metric `{command}`{f' ({refusal.reason})' if argv else ''}; {HOW}")
    target, budget = _TARGET.fullmatch(said.get("target", "")), _BUDGET.search(said.get("budget", ""))
    scale = {"k": 1e3, "t": 1e3, "m": 1e6}.get((budget[2] or " ")[0].lower(), 1) if budget else 0
    tokens = int(_float(budget[1]) * scale) if budget else 0
    if not target or tokens <= 0:
        raise ValueError(f"`Target:` holds only the comparison and a bare number, without a unit or a word after it; {HOW}")
    return Terms(command, argv, target[2].lower() in ("at most", "<=", "≤"), _float(target[3]), bool(target[1]), tokens, folder, _held(argv, folder))


def _float(number: str) -> float:
    return float(re.sub("[,_]", "", number))


def _held(argv: list[str], folder: str) -> str:
    script = check_command.project_file(argv)
    path = Path(folder, script or "")
    return hashlib.sha256(path.read_bytes()).hexdigest() if script and path.is_file() else ""


def measure(asked: Terms, seconds: float = _SECONDS) -> float:
    """The number that is all of the last line the command prints; `ValueError` when it is not, so no unit is ever read as something else."""
    if not asked.folder or not Path(asked.folder).is_dir():
        raise ValueError(f"`{asked.command}` needs the project's folder in workspace_path")
    run = kanban_lifecycle.run_check(asked.argv, workdir=Path(asked.folder), timeout=seconds)
    none = check_command.program(asked.argv[0]) == "grep" and run["exit_code"] == 1  # it counted 0
    if run["outcome"] != "exited" or not (run["exit_code"] == 0 or none):
        why = f"gave no answer within {seconds:g} seconds" if run["outcome"] == "timeout" else f"failed: {str(run['output']).strip()[-300:]}"
        raise ValueError(f"`{asked.command}` {why}")
    last = next((line.strip() for line in reversed(str(run.get("stdout") or "").splitlines()) if line.strip()), "")
    if not _NUMBER.fullmatch(last):
        raise ValueError(f"the last line of `{asked.command}` reads: {last[:200] or '(nothing)'}. Use a command that prints the bare number there, without a unit")
    return _float(last)


def _readings(asked: Terms, enough: Callable[[list[float | None]], bool] | None = None) -> tuple[list[float | None], str]:
    """(Up to five readings, None for one that gave no number; why it gave none.) Before the proposal as many as the tool hook has time for,
    in the loop at least two unless one is `enough`, and no third past ten minutes."""
    seen, why, began, limit = [], "", time.monotonic(), _SECONDS if enough else FIRST_SECONDS
    while len(seen) < _READINGS and not (enough and seen and enough(seen)):
        spent = time.monotonic() - began
        if len(seen) > bool(enough) and spent * (len(seen) + 1) / len(seen) > limit:
            break
        try:
            seen.append(measure(asked, _SECONDS if enough else FIRST_SECONDS - spent))
        except ValueError as error:
            seen.append(None)
            why = " ".join(str(error).split())
    return seen, why


def _middle(asked: Terms, seen: list[float | None]) -> float | None:
    """The middle one, of two the one farther from the target; None when most gave no number."""
    numbers = [value for value in seen if value is not None]
    return (statistics.median_high if asked.most else statistics.median_low)(numbers) if 2 * len(numbers) >= len(seen) else None


def _differ(seen: list[float | None]) -> float:
    numbers = [value for value in seen if value is not None]
    return max(numbers) - min(numbers) if numbers else 0


def _agree(asked: Terms, seen: list[float | None]) -> bool:
    """Whether every reading says the same about the target, and missed is missed by twice what they differ among themselves."""
    said = {asked.met(value) for value in seen}
    return len(said) == 1 and (said != {False} or min(abs(value - asked.target) for value in seen) >= 2 * _differ(seen))


# ---- what the card's events say ----


def state(conn: sqlite3.Connection, task: str) -> State:
    now = State()
    for kind, payload in conn.execute("SELECT kind, payload FROM task_events WHERE task_id = ? AND kind IN "
                                      "(?, 'blocked', 'completed', 'archived', 'unblocked', 'scheduled', 'claimed', 'gave_up') ORDER BY id",
                                      (task, card_contract.OUTCOME)):
        said = json.loads(payload or "{}") or {}
        now.answered = kind == card_contract.OUTCOME and ("yes" in said or now.answered)
        now.stuck = "stuck" in said or kind == card_contract.OUTCOME and now.stuck
        now.given_up = "new" if kind == "gave_up" else "seen" if now.given_up and {"looked", "proposal"} & said.keys() else now.given_up
        if kind in ("completed", "archived") or "over" in said:  # for good, though Hermes' dashboard can take the card back
            now.ended = "closed"
        elif said.get("proposal"):
            now.asked, now.yes = Terms(**said["proposal"]), False
        elif kind != card_contract.OUTCOME:
            continue
        elif "yes" in said:
            now.asked, now.yes, now.agreed_at = Terms(**said["yes"]), True, max(now.tokens)
            now.helped, now.before = now.agreed_at, now.last
        else:  # whoever writes adds what it saw, so nobody takes back what another one wrote meanwhile
            for run, tokens in {said.get("run", 0): 0, **said.get("tokens", {})}.items():
                now.tokens[int(run)] = max(tokens, now.tokens.get(int(run), 0))
            now.ended = "" if "reopened" in said and now.ended == "target" else now.ended
            if "session" in said:
                now.sessions[said["session"]], now.given_up = (said["run"], said["home"]), ""
            if "value" in said:
                now.saw(said["run"], said["value"], said.get("undone", False), said["differ"])
                now.ended, now.done = now.ended or said.get("ended", ""), said.get("done", now.done)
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
    values = [_amount(value) for run in sorted(now.tokens) for value in now.values.get(run, [])]
    values = values if len(values) < 9 else [values[0], "…", *values[-6:]]
    return (f"`{now.asked.command}` {' → '.join(values)} ({'keep ' * now.asked.keep}{'≤' if now.asked.most else '≥'} {_amount(now.asked.target)}) · "
            f"{now.used:,} / {now.asked.budget:,} tokens")


# ---- the yes ----


def open_one(home: Path, besides: str = "") -> str:
    """The Outcome of this home that is open, by name, or "". One that waits for its first yes is not open yet."""
    for _, card, now in _cards(home):
        if card["id"] != besides and now.open:
            return f"\"{card['title']}\" ({card['id']})"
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


def baseline(body: str, folder: str, home: Path) -> dict[str, Any]:
    """Where the number stands before any work, for the card's first event; `ValueError` says why this Outcome cannot be proposed."""
    asked = terms(body, folder)
    if other := open_one(home):
        raise ValueError(f"one Outcome at a time, and {other} is open. Tell the person: that one has to end or be stopped first")
    seen, why = _readings(asked)
    if (value := _middle(asked, seen)) is None:
        raise ValueError(why)
    if asked.met(value) and not asked.keep:
        raise ValueError(f"`{asked.command}` gives {_amount(value)} today, so that target is reached already")
    return {"value": value, "differ": _differ(seen)}


def _today(card: Mapping[str, Any], agreed: Terms) -> Terms:
    """The terms as the card and the project have them now. Lines nobody can read change nothing, but for a target `_doubts` asks."""
    folder = card["workspace_path"] or ""
    try:
        return terms(card["body"], folder)
    except ValueError:
        return replace(agreed, folder=folder, held=_held(agreed.argv, folder))


def _as_agreed(card: Mapping[str, Any], agreed: Terms) -> bool:
    """Whether the card says what was agreed to, in lines OMH can read."""
    try:
        return terms(card["body"], card["workspace_path"] or "") == agreed
    except ValueError:
        return False


def _doubts(card: Mapping[str, Any], now: State) -> tuple[str, str, str]:
    """Why the last yes does not cover what comes next: other terms, a run that nobody could count, or two in a row that did not help. A run
    that nobody has measured did not."""
    uncounted = any(not tokens and run > now.agreed_at and run != card["current_run_id"] for run, tokens in now.tokens.items())
    today, target = _today(card, now.asked), lines(card["body"]).get("target")
    changed = ", ".join(dict.fromkeys(name for part, name in _PARTS.items() if getattr(today, part) != getattr(now.asked, part)))
    if target is not None and not _TARGET.fullmatch(target):
        changed = f"OMH cannot read its target `{target[:60]}`, and starts nothing before that is corrected"
    elif not changed and now.asked.met(now.value) and not now.asked.keep and not _as_agreed(card, now.asked):
        changed = "OMH cannot read its Metric, Target and Budget lines, and ends nothing before they are corrected"
    idle, swings = sum(now.helped < run != card["current_run_id"] for run in now.tokens) > 1, max(now.before[1], now.last[1])
    return (f"what you agreed to was changed after your yes: {changed}. " if changed else "",
            "Hermes recorded no tokens for one of its runs, so the budget cannot hold. " if uncounted else "",
            f"two runs in a row brought it no closer{f', beyond the {_amount(swings)} it swings by itself' if swings else ''}. Shall the next one start? "
            if idle else "")


def _put(conn: sqlite3.Connection, task: str, status: str, seen: str = "", **said: Any) -> int:
    """Block or park a card nobody works on, which Hermes does not do with a parked one. The event, or 0 when a worker has just taken it or it is
    not in the status any more in which it was `seen`."""
    from hermes_cli import kanban_db

    with kanban_db.write_txn(conn, allow_nested=True):
        if not conn.execute("UPDATE tasks SET status = ?, block_kind = ? WHERE id = ? AND status NOT IN ('running', 'done', 'archived') "
                            "AND ? IN ('', status)", (status, said.get("kind"), task, seen)).rowcount:
            return 0
        kanban_db._append_event(conn, task, status, said)
        return conn.execute("SELECT MAX(id) FROM task_events WHERE task_id = ?", (task,)).fetchone()[0]


def _ask(conn: sqlite3.Connection, task: str, now: State, why: str = "") -> int:
    """Hold the card until a person says yes to those terms, under the number they gave just now."""
    return _put(conn, task, "blocked", reason=f"◎ OMH: {why}{story(now)}", kind="needs_input", proposal=asdict(now.asked))


def _one_at_a_time() -> Any:
    return state_file_lock(runtime_paths.plugin_home() / "runtime" / "outcome")


def propose(conn: sqlite3.Connection, task: str, home: Path) -> tuple[int, str]:
    """The question about a card just filed. An older proposal nobody agreed to is gone with it."""
    from hermes_cli import kanban_db, kanban_db_connect

    with _one_at_a_time():
        for board, card, now in _cards(home):
            if now.asked and not now.open and not now.ended:
                with kanban_db_connect.connect_closing(board=board) as other:
                    kanban_db.archive_task(other, card["id"])
        now = state(conn, task)
        now.asked = _today(conn.execute("SELECT * FROM tasks WHERE id = ?", (task,)).fetchone(), now.asked)
        event = _ask(conn, task, now)
    with kanban_db.write_txn(conn):  # the chat that filed it shows it, so Hermes does not
        conn.execute("UPDATE kanban_notify_subs SET last_event_id = ? WHERE task_id = ?", (event, task))
    return event, f"◎ OMH: {story(now)}"


def agree(conn: sqlite3.Connection, task: str, home: Path, proposal: Mapping[str, Any], *, event: int | None = None) -> str:
    """The person said yes to that proposal. Why it does not start, or ""."""
    from hermes_cli import kanban_db

    with _one_at_a_time(), kanban_db.write_txn(conn):
        if other := open_one(home, task):
            return f"Not started: one Outcome at a time, and {other} is open. Tell the person; that one has to be stopped first."
        card = conn.execute("SELECT * FROM tasks WHERE id = ?", (task,)).fetchone()
        now = state(conn, task)
        latest = conn.execute("SELECT MAX(id) FROM task_events WHERE task_id = ? AND kind = 'blocked'", (task,)).fetchone()[0]
        if (not card or card["status"] != "blocked" or not event or event != latest or now.ended or now.yes
                or not now.asked or asdict(now.asked) != proposal):
            return "Not started: the proposal changed or was already answered. Check the card and show current terms before asking again."
        try:
            current = terms(card["body"], card["workspace_path"] or "")
        except ValueError:
            target = lines(card["body"]).get("target")
            if now.open and target is not None and not _TARGET.fullmatch(target):
                # Acknowledge the question, not the broken target. hold() still refuses work without a yes.
                return ""
            return "Not started: the proposal changed. Correct the unreadable terms or stop this card and propose a new one."
        if current != now.asked:
            if (current.folder, current.command, current.held) != (now.asked.folder, now.asked.command, now.asked.held):
                return "Not started: the proposal changed. Stop this card and propose a new one to measure the new baseline."
            now.asked = current
            _ask(conn, task, now, "The proposal changed. Please confirm the new terms: ")
            return "Not started: the proposal changed. Wait for a new yes to the updated question on this card."
        _note(conn, task, yes=proposal)
    return ""


def rest(conn: sqlite3.Connection, task: str) -> str:
    """Instead of a worker for a number that is where it should be: the loop looks at it next. What to tell the person, or ""."""
    if not card_contract.is_outcome(conn, task) or not (now := state(conn, task)).rests:
        return ""
    why = "the metric gives no number yet" if now.value is None else "the number is where it should be"
    _put(conn, task, "scheduled", reason=f"OMH looks at it first: {why}.{open_goals.next_look()}")
    return (f"Done, not an error: their words are on the card, and no worker starts, because {why}. OMH measures it again within half an hour "
            "and goes on from there by itself. Tell the person in one line.")


# ---- a run ----


def hold(conn: sqlite3.Connection, card: Mapping[str, Any], session: str = "", home: Path | None = None, tool: str = "") -> str:
    """Why nobody works on this Outcome now, or "". The one gate: a claim, a worker's first turn and each of its tools ask it."""
    from hermes_cli import kanban_db

    task, run, now = card["id"], card["current_run_id"], state(conn, card["id"])
    if now.ended == "closed":
        kanban_db.archive_task(conn, task)
        return "This Outcome has ended, and an ended one never starts again. End here, without another tool."
    seen = usage(now)
    unmeasured = now.tokens.keys() - now.values - {run}  # Hermes starts the next run right after a crash, before OMH has looked
    if not now.yes or not tool and (now.rests or now.given_up == "new" or unmeasured or any(_doubts(card, now))):
        if card["status"] in ("ready", "running"):  # the loop asks, under a number it has measured then
            kanban_db.schedule_task(conn, task, reason=f"OMH looks at it first.{open_goals.next_look()}")
        return "The person has not said yes to this Outcome as it stands, or it needs no worker now. End here, without another tool."
    if session and run and session not in seen:  # a delegated or a continued one is in there
        now.sessions[session], now.tokens = (run, str(home)), {run: 0} | now.tokens
        usage(now)
        _note(conn, task, run=run, session=session, home=str(home))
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
    now = state(conn, card["id"])
    ends = "when the tokens are used up; while the number is there it starts no run" if now.asked.keep else (
        "at the target, once Done when passes on the commit, or when the tokens are used up")
    return (f"This card is an Outcome, and you are one run of it. So far: {story(now)}. OMH runs that command after every run and "
            "writes the number on the card. Make one change that should move it towards the target, commit it, and park the card with "
            "kanban_schedule: `reason` says what you changed and what you expect of it, `until` is now unless something has to pass first. "
            "When an earlier change made the number worse, undo it first. Never change what is measured or how. OMH ends the card "
            f"{ends}. The person hears of it only through that, or kanban_block when it cannot go on without them. Never message them another way.")


# ---- after a run, in the loop ----


def settle(conn: sqlite3.Connection, card: sqlite3.Row, home: Path, board: str, due: bool = False) -> tuple[str, bool]:
    """Measure what the last run left, whether a number to keep is still there, or, when a worker is `due`, whether it is still needed; then
    end the Outcome, hold it for the person or let it rest.

    (How it stands, or "" where a goal's own steps say all of it; whether there is nothing more to do at this look.)
    """
    from hermes_cli import kanban_db

    task, now = card["id"], state(conn, card["id"])
    if card["status"] in ("running", "done") or not now.values:
        return "", False
    if now.ended == "closed":
        kanban_db.archive_task(conn, task)
        return "it has ended already, so its card is put away again", True
    if not now.yes and now.asked and card["status"] == "blocked":
        return "", False
    gave_up = card["status"] == "blocked" and now.given_up == "new"
    if card["status"] == "blocked" and now.answered or now.given_up == "new" and due:
        _put(conn, task, "scheduled", reason=f"{'The person said yes' if now.answered else 'Its day is over'}.{open_goals.next_look()}", looked=True)
        card = conn.execute("SELECT * FROM tasks WHERE id = ?", (task,)).fetchone()
    due = due and not now.rests
    noted, run = now.used, max(now.tokens)
    usage(now)
    changed, uncounted, _ = _doubts(card, now) if now.open else ("", "", "")
    why, fresh, problem, fails, sure = changed + uncounted, run not in now.values, "", "", True
    now.stuck = now.stuck or not now.asked  # Hermes ended between the filing and the question
    # The only cards OMH moves: one that waits for its turn, and one that nothing but the missing number or question holds. Any other waits for
    # somebody: a worker's question (Hermes puts the second one into `triage`), a review, a worker Hermes gave up on, until its day is over.
    parked = card["status"] in ("todo", "ready", "scheduled") or card["status"] == "blocked" and now.stuck
    if asks := not now.ended and (parked or gave_up) and (bool(why) or not now.yes):
        now.asked = _today(card, now.asked)
    if not now.ended and (asks or fresh or parked and (due or now.asked.keep or now.rests)):
        asked, new = now.asked, asks or fresh
        stood, decides = asked.met(now.value), new or due or not asked.keep and now.rests  # a worker may start now, or it may end
        wish = done_when(card["body"])
        unseen = stood and (now.undone is None or wish not in ("", now.done))  # nobody has looked at its Done when

        def enough(seen: list[float | None]) -> bool:
            """What changes nothing is read once, and a number that says both changes nothing."""
            return not (decides or unseen) and (asked.met(seen[0]) is stood or now.value is not None and len(set(map(asked.met, seen))) > 1)

        seen, problem = _readings(asked, enough)
        value = middle = _middle(asked, seen)
        sure = _agree(asked, seen)
        if now.value is not None and (not decides or due and not new and asked.met(value) is stood) and (
                not sure and (not decides or None in seen) or value is not None and min(seen) <= now.value <= max(seen)):
            value = now.value  # it swings by itself
        stands, ended, done, problem = asked.met(value), "", now.done, "" if value is not None else problem
        undone = None if fresh or asks and now.undone else now.undone
        if stands and asked.met(middle) and not (asks or changed) and (
                undone is None or (due or stood is None) and undone or sure and not asked.keep or wish not in ("", done)):
            if not fresh:  # what the card says today counts; a run is held against what it said when that run began
                kanban_lifecycle.unpin_card(omh_home=runtime_paths.plugin_home(), hermes_home=home, board=board, task_id=task)
                done = wish or done
            fails, checked = _not_done(home, board, task)
            undone, done = bool(fails), fresh and checked or done
            ended = "" if undone or asked.keep or not sure else "target"
            problem = fails and f"The number is where it should be, but the card stays open: {fails}"
        if fresh or ended or (undone, done) != (now.undone, now.done) or (value != now.value if asks or due else stands != stood):
            now.saw(run, value, undone, _differ(seen))
            now.ended, now.done = ended, done
            with kanban_db.write_txn(conn):  # all of it or nothing: what follows is read from the card
                _note(conn, task, run=run, value=value, differ=_differ(seen), ended=ended, undone=undone, done=done, tokens=now.tokens)
                kanban_db.add_comment(conn, task, "omh", f"{story(now)}\n{problem}".strip())
                if (asked.keep or now.stuck) and not new and value is not None:  # a worker is due now, not when the last one said
                    _put(conn, task, "scheduled", card["status"], reason=f"The number is {_amount(value)} now.{open_goals.next_look()}")
    elif now.used > noted:
        _note(conn, task, tokens=now.tokens)
    idle = _doubts(card, now)[2] if now.agreed_at is not None and not now.rests else ""
    if now.ended:
        card = conn.execute("SELECT * FROM tasks WHERE id = ?", (task,)).fetchone()
        if not _as_agreed(card, now.asked) or done_when(card["body"]) != now.done:
            _note(conn, task, reopened=True)
            return f"{story(now)}; its card was changed meanwhile, so OMH looks at it again before it ends", True
    if now.ended or now.yes and not changed and now.used >= now.asked.budget:
        _end(conn, task, now, board, now.undone and (fails or _not_done(home, board, task)[0]) or "")
    elif asks or idle and (parked or gave_up):
        open_goals.quiet(conn, task)
        _ask(conn, task, now, f"{why}{idle}{problem and f'{problem}. '}")
    elif parked and now.rests:
        if value is not None:
            return f"{story(now)}; {_amount(value)} now, {'where it should be' if sure else 'and it swings, so nothing starts or ends'}", True
        if not now.stuck:
            open_goals.quiet(conn, task)
            _put(conn, task, "blocked", card["status"], reason=f"◎ OMH: The metric gives no number, so no worker starts. {problem}",
                 kind="needs_input", stuck=True)
    return story(now), False


def done_when(body: object) -> str:
    """The checks that the card names, to see when they change; "" when it names none."""
    checks = card_contract.read(body)[1]
    return kanban_lifecycle.compute_checks_digest(checks) if checks else ""


def _not_done(home: Path, board: str, task: str) -> tuple[str, str]:
    """(Why the card's own Done when does not hold on the commit, or ""; which one that was.)"""
    try:
        seen = kanban_lifecycle.verify_kanban_task(omh_home=runtime_paths.plugin_home(), hermes_home=home, board=board, task_id=task)
    except (ValueError, OSError) as error:
        return str(error), ""
    failed = [check["check_id"] for check in seen["checks"] if check["status"] != "passed"]
    return "" if seen["ok"] else f"`{failed[0]}` fails" if failed else str(seen.get("refusal_reason")), seen["checks_digest"]


def _end(conn: sqlite3.Connection, task: str, now: State, board: str, fails: str) -> None:
    from hermes_cli import kanban_db

    open_goals.quiet(conn, task)
    how = "The target is reached." if now.ended else (
        f"The token budget is used up{'' if now.asked.keep or now.asked.met(now.value) else ' and the target is not reached'}. "
        f"{fails and f'Done when does not hold: {fails}. '}Nothing more is done{', and OMH looks at the number no more' * now.asked.keep}.")
    last = kanban_db.latest_run(conn, task)
    said = open_goals._NEXT.sub("", last.summary or "").strip() if last else ""
    report = f"◎ OMH: {story(now)}\n{how}\nThe last run said: {said or '(nothing)'}"
    if not now.ended:  # Hermes shows what it completes as done, and starts what waits for it
        _put(conn, task, "blocked", reason=report, kind="needs_input", over=True)
        return
    if not _put(conn, task, "blocked", reason=how, stuck=True):  # Hermes completes no parked card; one that a worker has just taken waits for the next look
        return
    kanban_db.complete_task(conn, task, summary=report, fire_lifecycle_hook=False)  # that hook would hold the card against its contract
    card_review.note_finished_card(task, board, {session: run for session, (run, _) in now.sessions.items()})
