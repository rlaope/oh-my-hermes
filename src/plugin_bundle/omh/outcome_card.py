"""An Outcome (`main_session: free`): an open goal with a number. OMH measures it, works on it only after a yes, and ends it.

The card says `Metric:`, `Target:` and `Budget:`; what happened to it are events on that card (`EVENT`), so the board is the only
store. Tokens come from Hermes' own usage records, every session of the card's runs with all that was delegated from it.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass, field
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

EVENT: Final = "omh_outcome"
FIRST_SECONDS: Final = 20  # the baseline is measured inside a tool hook, which Hermes ends after 30
_SECONDS: Final = 600
_LINE: Final = re.compile(r"^[ \t#*]*(metric|target|budget)[ \t*]*:[ \t*]*(.*?)[ \t*]*$", re.IGNORECASE | re.MULTILINE)
_TARGET: Final = re.compile(r"(at most|at least|<=|>=|≤|≥)\s*([-+]?\d[\d,]*(?:\.\d+)?)", re.IGNORECASE)
_BUDGET: Final = re.compile(r"(\d[\d,_]*(?:\.\d+)?)\s*(k|m|thousand|million)?\s*tokens?\b", re.IGNORECASE)
_NUMBER: Final = re.compile(r"(?<!\S)([-+]?\d[\d,]*(?:\.\d+)?)(?:%|[a-z]{1,3})?(?!\S)", re.IGNORECASE)
_LAST_CALLS: Final = frozenset({"terminal", "kanban_schedule", "kanban_block", "kanban_comment"})
_OVER: Final = "The token budget of this Outcome is used up and its card is parked. End here, without another tool."


@dataclass(frozen=True)
class Terms:
    command: str
    argv: list[str]
    most: bool
    target: float
    budget: int

    def met(self, value: float | None) -> bool:
        return value is not None and (value <= self.target if self.most else value >= self.target)

    def digest(self, folder: str) -> str:
        """What a yes is given to: these terms, and the project's own file that measures."""
        script = check_command.project_file(self.argv)
        held = hashlib.sha256((Path(folder) / script).read_bytes()).hexdigest() if script and (Path(folder) / script).is_file() else ""
        return hashlib.sha256(json.dumps([self.argv, self.most, self.target, self.budget, held]).encode()).hexdigest()


@dataclass
class State:
    """What the card's events say, folded in their order."""

    yes: str = ""  # the digest a person agreed to; none while OMH asks
    open: bool = False  # a person agreed once, and it has not ended
    ended: str = ""  # "target" or "budget" while its card is still open, then "closed"
    points: list[dict[str, Any]] = field(default_factory=lambda: [{"value": None, "run": 0, "tokens": 0}])  # then the baseline and one for each run
    sessions: dict[str, dict[str, Any]] = field(default_factory=dict)  # of the runs: which run, and the home that holds the records


def _lines(body: object) -> dict[str, str]:
    return {label.lower(): text for label, text in reversed(_LINE.findall(card_contract._FENCED.sub("", str(body or ""))))}


def is_one(body: object) -> bool:
    return "metric" in _lines(body)


def terms(body: object) -> Terms:
    """The three lines; `ValueError` says what to write instead."""
    said = _lines(body)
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
    tokens = int(float(re.sub("[,_]", "", budget[1])) * scale) if budget else 0
    if tokens <= 0:
        raise ValueError("write `Budget: N tokens`, for all runs together")
    return Terms(command, argv, target[1].lower() in ("at most", "<=", "≤"), float(target[2].replace(",", "")), tokens)


def measure(asked: Terms, folder: str, seconds: float = _SECONDS) -> float:
    """The one number on the last line the command prints; `ValueError` when there is none."""
    if not folder or not Path(folder).is_dir():
        raise ValueError(f"`{asked.command}` needs the project's folder in workspace_path")
    run = kanban_lifecycle.run_check(asked.argv, workdir=Path(folder), timeout=seconds)
    none = check_command.program(asked.argv[0]) == "grep" and run["exit_code"] == 1  # it counted 0
    if run["outcome"] != "exited" or not (run["exit_code"] == 0 or none):
        why = f"gave no answer within {seconds:g} seconds" if run["outcome"] == "timeout" else f"failed: {str(run['output']).strip()[-300:]}"
        raise ValueError(f"`{asked.command}` {why}")
    last = next((line for line in reversed(str(run.get("stdout") or "").splitlines()) if line.strip()), "")
    if len(found := _NUMBER.findall(last)) != 1:
        raise ValueError(f"`{asked.command}` has to print one number on its last line, and that reads: {last.strip()[:200] or '(nothing)'}")
    return float(found[0].replace(",", ""))


# ---- what the card's events say ----


def state(conn: sqlite3.Connection, task: str) -> State:
    now = State()
    for kind, payload in conn.execute("SELECT kind, payload FROM task_events WHERE task_id = ? AND kind IN (?, 'blocked', 'completed', 'archived') ORDER BY id",
                                      (task, EVENT)):
        said = json.loads(payload or "{}") or {}
        if kind in ("completed", "archived"):  # for good, though Hermes' dashboard can take the card back
            now.ended, now.open = "closed", False
        elif kind == "blocked":
            now.yes = "" if said.get("proposal") else now.yes
        elif "value" in said:
            now.points.append(said)
        elif "session" in said:
            now.sessions[said["session"]] = said
        else:
            now.yes, now.ended = said.get("yes", now.yes), now.ended or said.get("ended", "")
            now.open = not now.ended
    return now


def _note(conn: sqlite3.Connection, task: str, **said: Any) -> None:
    from hermes_cli import kanban_db

    with kanban_db.write_txn(conn):
        kanban_db._append_event(conn, task, EVENT, said)


def usage(now: State) -> tuple[int, set[str]]:
    """All tokens Hermes recorded for the card's runs, cached ones too, as its own `insights` counts them; and every session they are in."""
    total, seen = 0, set()
    for home in {said["home"] for said in now.sessions.values()}:
        with closing(connect_readonly(Path(home) / "state.db", timeout=2.0)) as db:
            here: set[str] = set()
            for session in (name for name, said in now.sessions.items() if said["home"] == home):
                card_review._conversations(db, session, here)
            total += db.execute("SELECT COALESCE(SUM(input_tokens + output_tokens + cache_read_tokens + cache_write_tokens), 0) FROM "
                                f"session_model_usage WHERE session_id IN ({','.join('?' * len(here))})", sorted(here)).fetchone()[0]
        seen |= here
    return max(total, now.points[-1]["tokens"]), seen  # Hermes may have deleted an old session


def _amount(value: float | None) -> str:
    return "?" if value is None else format(value, ",.10g")


def story(asked: Terms, now: State) -> str:
    """`cmd` 1,480 → 1,320 → 940 (≤ 1,000) · 1,204,331 / 2,000,000 tokens"""
    values = [_amount(point["value"]) for point in now.points[1:]] or ["?"]
    values = values if len(values) < 9 else [values[0], "…", *values[-6:]]
    return (f"`{asked.command}` {' → '.join(values)} ({'≤' if asked.most else '≥'} {_amount(asked.target)}) · "
            f"{now.points[-1]['tokens']:,} / {asked.budget:,} tokens")


# ---- the yes ----


def open_one(home: Path, besides: str = "") -> str:
    """The Outcome of this home that is open, by name, or "". One that waits for its yes is not open yet."""
    for board, card in _cards(home):
        if card["id"] != besides and card["status"] != "done":
            with closing(connect_readonly(kanban_board_reader.kanban_db_path(home, board), timeout=2.0)) as db:
                if state(db, card["id"]).open:
                    return f"\"{card['title']}\" ({card['id']})"
    for record in sorted(persistent_outcome._dir(home).glob("*.json")):  # /persistent outcome
        said = persistent_outcome._step(persistent_outcome._load, record)[0]
        if isinstance(said, dict) and said.get("state") == "active":
            return f"\"{said.get('objective')}\" ({record.stem}, /persistent unwatch {record.stem})"
    return ""


def _cards(home: Path) -> list[tuple[str, sqlite3.Row]]:
    found = []
    for board in kanban_board_reader.board_slugs(home):
        if (path := kanban_board_reader.kanban_db_path(home, board)) and path.is_file():
            with closing(connect_readonly(path, timeout=2.0)) as db:
                db.row_factory = sqlite3.Row
                found += [(board, card) for card in db.execute(
                    "SELECT t.*, e.payload AS made FROM tasks t JOIN task_events e ON e.task_id = t.id AND e.kind = ? WHERE t.status != 'archived'",
                    (card_contract.GOAL,)) if json.loads(card["made"])["home"] == str(home) and is_one(card["body"])]
    return found


def baseline(body: str, folder: str, home: Path) -> float:
    """Where the number stands before any work; `ValueError` says why this Outcome cannot be proposed."""
    asked = terms(body)
    if other := open_one(home):
        raise ValueError(f"one Outcome at a time, and {other} is open. Tell the person: that one has to end or be stopped first")
    value = measure(asked, folder, FIRST_SECONDS)
    if asked.met(value):
        raise ValueError(f"`{asked.command}` gives {_amount(value)} today, so that target is reached already")
    return value


def ask(conn: sqlite3.Connection, task: str, body: str, folder: str, why: str = "") -> int:
    """Hold the card until a person says yes to its terms as they are now; the event that asks."""
    from hermes_cli import kanban_db

    asked, now = terms(body), state(conn, task)
    text = f"◎ OMH: {why}{story(asked, now)}"
    if kanban_db.get_task(conn, task).status == "running":
        kanban_db.block_task(conn, task, reason=text, kind="needs_input")
    with kanban_db.write_txn(conn):  # Hermes blocks no parked card
        conn.execute("UPDATE tasks SET status = 'blocked', block_kind = 'needs_input' WHERE id = ? AND status NOT IN ('running', 'done', 'archived')", (task,))
        kanban_db._append_event(conn, task, "blocked", {"reason": text, "kind": "needs_input", "proposal": asked.digest(folder)})
        return conn.execute("SELECT MAX(id) FROM task_events WHERE task_id = ?", (task,)).fetchone()[0]


def propose(conn: sqlite3.Connection, task: str, home: Path, value: float) -> tuple[int, str]:
    """A card just filed: its baseline, and the question. An older proposal nobody agreed to is gone with it."""
    from hermes_cli import kanban_db, kanban_db_connect

    for board, card in _cards(home):
        if card["id"] != task and card["status"] != "done":
            with kanban_db_connect.connect_closing(board=board) as other:
                if not state(other, card["id"]).open:
                    kanban_db.archive_task(other, card["id"])
    card = kanban_db.get_task(conn, task)
    _note(conn, task, value=value, run=0, tokens=0)
    event = ask(conn, task, card.body, card.workspace_path)
    with kanban_db.write_txn(conn):  # the chat that filed it shows it, so Hermes does not
        conn.execute("UPDATE kanban_notify_subs SET last_event_id = ? WHERE task_id = ?", (event, task))
    return event, f"◎ OMH: {story(terms(card.body), state(conn, task))}"


def agree(conn: sqlite3.Connection, task: str, home: Path, digest: str) -> str:
    """The person said yes to that proposal. Why it does not start, or ""."""
    with state_file_lock(runtime_paths.plugin_home() / "runtime" / "outcome"):  # two chats may both get a yes
        if other := open_one(home, task):
            return f"Not started: one Outcome at a time, and {other} is open. Tell the person; that one has to be stopped first."
        _note(conn, task, yes=digest)
    return ""


# ---- a run ----


def hold(conn: sqlite3.Connection, card: Mapping[str, Any], session: str = "", home: Path | None = None, tool: str = "") -> str:
    """Why nobody works on this Outcome now, or "". The one gate: a claim, a worker's first turn and each of its tools ask it."""
    from hermes_cli import kanban_db

    now, asked = state(conn, card["id"]), terms(card["body"])
    if now.ended:
        kanban_db.archive_task(conn, card["id"])
        return "This Outcome has ended, and an ended one never starts again. End here, without another tool."
    if not now.yes or not tool and now.yes != asked.digest(card["workspace_path"]):
        if card["status"] in ("ready", "running"):
            ask(conn, card["id"], card["body"], card["workspace_path"])
        return "The person has not said yes to this Outcome as it stands. End here, without another tool."
    used, seen = usage(now)
    if session and session not in seen:  # a delegated or a continued one is in there
        _note(conn, card["id"], session=session, home=str(home), run=card["current_run_id"])
        used, _ = usage(state(conn, card["id"]))
    left = asked.budget - used
    if left <= 0 and tool != "kanban_schedule":
        kanban_db.schedule_task(conn, card["id"], reason="The token budget is used up.")
        return _OVER
    if tool and left * 10 < asked.budget and tool not in _LAST_CALLS:
        return (f"Only {left:,} tokens of this Outcome's budget are left. Commit what holds, undo the rest, and park the card with "
                "kanban_schedule; other tools do not run any more.")
    return ""


def brief(conn: sqlite3.Connection, card: Mapping[str, Any]) -> str:
    """What a run of an Outcome reads instead of a goal's."""
    now, asked = state(conn, card["id"]), terms(card["body"])
    return (f"This card is an Outcome, and you are one run of it. So far: {story(asked, now)}. OMH runs that command after every run and "
            "writes the number on the card. Make one change that should move it towards the target, commit it, and park the card with "
            "kanban_schedule: `reason` says what you changed and what you expect of it, `until` is now unless something has to pass first. "
            "When an earlier change made the number worse, undo it first. Never change what is measured or how. OMH ends the card at the "
            "target, once Done when passes on the commit, or when the tokens are used up. The person hears of it only through that, or "
            "kanban_block when it cannot go on without them. Never message them another way.")


# ---- after a run, in the loop ----


def settle(conn: sqlite3.Connection, card: sqlite3.Row, home: Path, board: str) -> str:
    """Measure what the last run left, and end the Outcome or hold it for the person. How it stands, or "" when there is nothing to say."""
    from hermes_cli import kanban_db

    task, folder, now = card["id"], card["workspace_path"], state(conn, card["id"])
    if card["status"] in ("running", "done"):
        return ""
    if now.ended == "closed":
        kanban_db.archive_task(conn, task)
        return "it has ended already, so its card is put away again"
    if not now.yes:
        return ""
    asked, run, (used, _) = terms(card["body"]), max((said["run"] for said in now.sessions.values()), default=0), usage(now)
    if not now.ended and now.yes != asked.digest(folder):
        ask(conn, task, card["body"], folder, "what is measured was changed after your yes. ")
        return story(asked, now)
    if not now.ended and run > now.points[-1]["run"]:
        try:
            value, why = measure(asked, folder), ""
        except ValueError as error:
            value, why = None, str(error)
        free = used == now.points[-1]["tokens"]
        _note(conn, task, value=value, run=run, tokens=used, commit=kanban_lifecycle._git_head_sha(Path(folder))[:10])
        now = state(conn, task)
        if asked.met(value):
            why = _not_done(home, board, task)
            now.ended = "" if why else "target"
            why = why and f"The target is reached, but the card stays open: {why}"
        kanban_db.add_comment(conn, task, "omh", f"{story(asked, now)}\n{why}".strip())
        if free and not now.ended:
            ask(conn, task, card["body"], folder, "Hermes recorded no tokens for the last run, so the budget cannot hold. ")
            return story(asked, now)
    now.ended = now.ended or ("budget" if used >= asked.budget else "")
    if now.ended:
        _end(conn, task, asked, now)
    return story(asked, now)


def _not_done(home: Path, board: str, task: str) -> str:
    """Why the card's own Done when does not hold on the commit, or ""."""
    try:
        seen = kanban_lifecycle.verify_kanban_task(omh_home=runtime_paths.plugin_home(), hermes_home=home, board=board, task_id=task)
    except (ValueError, OSError) as error:
        return str(error)
    failed = [check["check_id"] for check in seen["checks"] if check["status"] != "passed"]
    return "" if seen["ok"] else f"`{failed[0]}` fails" if failed else str(seen.get("refusal_reason"))


def _end(conn: sqlite3.Connection, task: str, asked: Terms, now: State) -> None:
    from hermes_cli import kanban_db

    open_goals.quiet(conn, task)
    with kanban_db.write_txn(conn):  # Hermes completes no parked card; one that a worker has just taken waits for the next look
        if not conn.execute("UPDATE tasks SET status = 'blocked' WHERE id = ? AND status NOT IN ('running', 'done', 'archived')", (task,)).rowcount:
            return
        kanban_db._append_event(conn, task, EVENT, {"ended": now.ended})
    how = "The target is reached." if now.ended == "target" else "The token budget is used up and the target is not reached. Nothing more is done."
    last = kanban_db.latest_run(conn, task)
    said = open_goals._NEXT.sub("", last.summary or "").strip() if last else ""
    kanban_db.complete_task(conn, task, summary=f"◎ OMH: {story(asked, now)}\n{how}\nThe last run said: {said or '(nothing)'}", fire_lifecycle_hook=False)
