"""Persistent Outcome v1 (spike): one approval card, a frozen metric, a no-model clock, script keep or ask.

The model only drafts the metric command. Every decision below is code.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import secrets
import sqlite3
import time
from typing import Iterator

from . import persistent_background, persistent_input
from .memory_state_files import state_file_lock, write_text_atomic
from .tools import evidence_tool

WAKE_EVENTS = frozenset({"budget_out", "two_discards", "permission", "target_met"})
WAKE_CAP = 3  # unprompted messages per outcome
# One written amount: "1,000.00" (thousands groups), "0.5" / "12", or no leading digit (".50"); "$1." is one dollar.
_NUMBER = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
_AMOUNT = r"(?:\$\s*" + _NUMBER + r"|" + _NUMBER + r"\s*(?:usd|dollars?)\b)"
# Only an amount tied to spending is a budget: in "keep unit price below $10" the $10 is the target.
# The cap forms persistent_input admits as a bound must parse here too, or a routed card renders "no $ cap".
_CAP = (r"at\s+most|up\s+to|no[t]?\s+(?:more|higher|greater)\s+than|no[t]?\s+above(?:\s+than)?|under|below|of"
        r"|(?:a\s+)?max(?:imum)?(?:\s+of)?")
_SPEND = re.compile(r"(?i)\b(?:spend(?:ing)?|budget|pay)\b(?:\s+(?:" + _CAP + r"))?"
                    r"\s*:?\s*" + _AMOUNT + r"|" + _AMOUNT + r"\s+(?:budget|to spend)\b")
# The approved terms. The card id is their digest, so a card or record edited after rendering is a different card.
TERMS = ("kind", "objective", "metric", "baseline", "target", "direction", "budget_usd", "max_attempts",
         "max_minutes", "frozen", "frozen_sha", "stop_rule", "hold", "work")
states_outcome = persistent_input.states_outcome  # one classifier for the natural parser and the card


def _digest(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _run(argv: list[str], workdir: Path, timeout: int) -> str:
    """Every spawn goes through the allowlisted evidence runner (shell=False, minimal env, no stdin)."""
    done = evidence_tool.run_verification_command(argv, workdir=workdir, timeout=timeout)
    if done.get("outcome") != "exited" or done.get("exit_code") != 0:
        raise ValueError(f"{argv[0]} did not exit 0: {done.get('outcome')}")
    return str(done.get("output") or "")


def measure(script: str | Path, *, timeout: int = 60) -> float:
    """Run the metric script with no model call; it must exit 0 and print one number last."""
    lines = [line for line in _run(["sh", str(script)], Path(script).parent, timeout).splitlines() if line.strip()]
    if not lines:
        raise ValueError("metric script failed")
    return float(lines[-1].strip())


def stated_budget(text: str) -> float | None:
    """A money budget only counts when the person wrote one; a drafted number is not their budget."""
    found = _SPEND.search(text or "")
    return float(next(g for g in found.groups() if g).replace(",", "")) if found else None


def _card_id(card: dict) -> str:
    terms = {key: card[key] for key in TERMS if key in card}
    return hashlib.sha256(json.dumps(terms, sort_keys=True).encode()).hexdigest()[:16]


def _tampered(record: dict) -> str | None:
    """Why the yardstick or the approved terms no longer match what the person approved, else None."""
    if _card_id(record) != record.get("id"):
        return "approved terms changed"
    for frozen, sha in record["frozen_sha"].items():
        if not Path(frozen).is_file() or _digest(frozen) != sha:
            return "frozen file changed"
    return None


def propose(text: str, script: str | Path, *, target: float, direction: str, budget_usd: float | None,
            max_attempts: int, frozen: list[str], hold: bool = False, max_minutes: int | None = None) -> dict | None:
    """Return ONE approval card (baseline measured once), or None when the text states no outcome.

    budget_usd None = no money budget was set: Kanban records no cost, so attempts and wall time bound it."""
    if (not states_outcome(text) or direction not in ("at_least", "at_most") or max_attempts < 1
            or (budget_usd is None and not (max_minutes or 0) >= 1) or (budget_usd is not None and budget_usd <= 0)):
        return None
    script = str(Path(script).resolve())
    card = {"kind": "outcome_approval", "objective": text.strip(), "metric": script,
            "baseline": measure(script), "target": float(target), "direction": direction,
            "budget_usd": None if budget_usd is None else float(budget_usd), "max_attempts": int(max_attempts),
            "max_minutes": int(max_minutes) if max_minutes else None,
            "frozen": sorted({script, *map(str, frozen)}),
            "stop_rule": "target met, budget out, or user stop"}
    if hold:  # "keep X at least N": in band is a quiet tick, not the end of the outcome
        card.update(hold=True, stop_rule="budget out or user stop")
    card["frozen_sha"] = {path: _digest(path) for path in card["frozen"] if Path(path).is_file()}
    card["id"] = _card_id(card)
    return card


def approve(card: dict, home: str | Path, *, job_pending: bool = False) -> Path:
    """Persist the outcome record. Nothing runs before this; the record freezes the yardstick.

    The terms must still be the ones rendered under this id, and the frozen files the ones measured.
    job_pending: the approval has not stored its cron job id yet, so a check that runs now does nothing."""
    if card.get("id") != _card_id(card) or _tampered(card):
        raise ValueError("card terms or frozen files changed after the card was shown; a new card is needed")
    record = dict(card, state="active", spent_usd=0.0, spent_seconds=0.0, attempts=0, discards=0, wakes=[], ticks=0,
                  gate={"command": "sh " + card["metric"], "timeout_seconds": 60, "max_retries": 0})
    if job_pending:
        record["approving"] = True
    path = Path(home) / "runtime" / "persistent" / "outcomes" / (card["id"] + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    with _locked(path):
        if path.exists():
            raise ValueError("already approved; a new budget or target needs a new card")
        _save(path, record)
    return path


def amend(path: str | Path, **changes) -> None:
    """Budget and target never widen silently."""
    if {"budget_usd", "target", "direction", "frozen", "max_attempts", "max_minutes"} & set(changes):
        raise PermissionError("changing budget, target or frozen paths needs a new approval card")


def _marker(path: str | Path) -> Path:
    """The stop marker beside the record. It needs nothing from the record, so a damaged record can still be stopped."""
    path = Path(path)
    return path.with_name(f".{path.stem}.stopped")


class Stopped(Exception):
    """The person stopped this outcome (its marker exists): nothing may run for it again."""


def _load(path: str | Path, *, honour_stop: bool = True) -> dict:
    if honour_stop and _marker(path).exists():
        raise Stopped(Path(path).stem)
    return json.loads(Path(path).read_text(encoding="utf-8"))


TERMINAL = frozenset({"stopped", "met", "budget_out"})


class StaleRecord(ValueError):
    """A write from an old copy of the record, or one that would leave a terminal state: refused, never applied."""


@contextmanager
def _locked(path: str | Path) -> Iterator[str]:
    """One lock per outcome record, across processes, POSIX and Windows (the bundle's state lock). Hold it only
    to read the record, decide and write it: never while measuring or waiting on the board. Not re-entrant."""
    with state_file_lock(Path(path)) as mechanism:
        yield mechanism


def _save(path: str | Path, record: dict) -> None:
    """Replace the record whole, under `_locked`. Every write path goes through here, so the two rules hold for all:
    a copy loaded before a newer write (another `rev`) is refused, and stopped, met and budget_out are final."""
    path = Path(path)
    if path.is_file():
        current = _load(path, honour_stop=False)
        if current.get("rev", 0) != record.get("rev", 0):
            raise StaleRecord(f"outcome record changed since it was read (rev {current.get('rev', 0)})")
        if current.get("state") in TERMINAL and record.get("state") != current["state"]:
            raise StaleRecord(f"outcome is {current['state']}; that is final")
    if _marker(path).exists() and record.get("state") not in TERMINAL:
        raise StaleRecord("outcome was stopped; that is final")
    record["rev"] = record.get("rev", 0) + 1
    write_text_atomic(path, json.dumps(record, sort_keys=True))


def met(record: dict, value: float) -> bool:
    return value >= record["target"] if record["direction"] == "at_least" else value <= record["target"]


def wake(record: dict, event: str) -> bool:
    """Message the user only for the four events, at most WAKE_CAP times, recorded before send."""
    if event not in WAKE_EVENTS or len(record["wakes"]) >= WAKE_CAP:
        return False
    record["wakes"].append({"event": event, "at": time.time()})
    return True


def tick(path: str | Path) -> dict:
    """The cron job body (no_agent script). In band -> wakeAgent false; terminal -> stop, never fire again.

    Measure first, with no lock held; then, under the record lock, apply the value only if the record is still
    active and nothing was written since it was read. Otherwise the measurement is dropped."""
    try:
        seen = _load(path)
    except Stopped:
        return {"wakeAgent": False, "stopJob": True, "state": "stopped"}
    if seen["state"] != "active":
        return {"wakeAgent": False, "stopJob": True, "state": seen["state"]}
    if seen.get("approving"):
        return {"wakeAgent": False, "waiting": "approval"}
    reason = _tampered(seen)
    value = None if reason else measure(seen["metric"])
    with _locked(path):
        record = _load(path)
        if _changed(record, seen):
            return _dropped(record)
        if reason:
            return _pause(path, record, reason)
        record["ticks"] += 1
        record["last"] = value
        if met(record, value) and record.get("hold"):
            _save(path, record)
            return {"wakeAgent": False, "in_band": True, "value": value}
        if met(record, value):
            record["state"] = "met"
            wake(record, "target_met")
            _save(path, record)
            return {"wakeAgent": False, "stopJob": True, "state": "met", "value": value}
        if _spent(record):
            record["state"] = "budget_out"
            wake(record, "budget_out")
            _save(path, record)
            return {"wakeAgent": False, "stopJob": True, "state": "budget_out", "value": value}
        _save(path, record)
        return {"wakeAgent": False, "drift": True, "value": value}


def _changed(record: dict, seen: dict) -> bool:
    """True when the record is no longer the active one that was read: stopped, settled or written since."""
    return record["state"] != "active" or record.get("rev", 0) != seen.get("rev", 0)


def _dropped(record: dict) -> dict:
    out = {"wakeAgent": False, "dropped": "the outcome record changed while measuring", "state": record["state"]}
    return dict(out, stopJob=True) if record["state"] != "active" else out


def _pause(path: str | Path, record: dict, reason: str, kind: str | None = None) -> dict:
    """Pause with one wake. The caller holds the record lock and read `record` under it."""
    record["state"] = "paused"
    record["paused_reason"] = reason
    if kind:
        record["paused_kind"] = kind
    woke = wake(record, "permission")
    _save(path, record)
    out = {"wakeAgent": False, "stopJob": True, "state": "paused", "reason": reason}
    return dict(out, woke=True) if woke else out


def stop(path: str | Path) -> dict:
    """The person's stop. Final: no later write leaves it (`_save`). An outcome already met or out of budget keeps
    that end state. Returns the record as it now stands.

    The stopped marker is written first, under the lock, so a record that cannot be read is still stopped: every
    later `_load` sees the marker (`Stopped`) before it reads the record."""
    path = Path(path)
    with _locked(path):
        write_text_atomic(_marker(path), "stopped\n")
        record = _load(path, honour_stop=False)
        if not isinstance(record, dict) or record.get("id") != path.stem or "state" not in record:
            raise ValueError("outcome record has the wrong shape")
        if record["state"] not in TERMINAL:
            record["state"] = "stopped"
            _save(path, record)
        return record


def _spent(record: dict) -> bool:
    """Attempts, wall time, and (only when the person set one) money."""
    minutes = record.get("max_minutes")
    return (record["attempts"] >= record["max_attempts"]
            or (minutes is not None and record.get("spent_seconds", 0.0) >= minutes * 60)
            or (record["budget_usd"] is not None and record["spent_usd"] >= record["budget_usd"]))


def budget_hold(record: dict, recorded_usd: float | None) -> str | None:
    """Money cap. Unrecorded cost holds paid work only where a money budget was explicitly set
    (same rule as persistent_evidence.spend_hold); with no money budget it is not spend."""
    if record["budget_usd"] is None:
        return None
    if recorded_usd is None:
        return "Spend evidence incomplete"
    if record["spent_usd"] + recorded_usd >= record["budget_usd"]:
        return "Outcome budget reached"
    return None


def settle(path: str | Path, before: float, recorded_usd: float | None, seconds: float = 0.0,
           after: float | None = None) -> str:
    """After the one bounded card: re-measure, then keep or mark worse by script. A one-shot target met here ends it.

    The measurement runs with no lock held; it is applied only to the record it was taken for."""
    seen = _load(path)
    value = measure(seen["metric"]) if after is None else after
    with _locked(path):
        record = _load(path)
        if _changed(record, seen):
            return "dropped"
        _account(record, recorded_usd, seconds)
        verdict = _judge(record, before, recorded_usd, value)
        _hold_budget(record, recorded_usd)
        _save(path, record)
    return verdict


def _account(record: dict, recorded_usd: float | None, seconds: float) -> None:
    """Count one finished attempt and what it spent. Called once per attempt, before anything can fail."""
    record["attempts"] += 1
    record["spent_usd"] += recorded_usd or 0.0
    record["spent_seconds"] = record.get("spent_seconds", 0.0) + max(0.0, float(seconds))


def _judge(record: dict, before: float, recorded_usd: float | None, after: float) -> str:
    """Keep or worse by the metric, in memory; the caller saves the record once. Nothing is undone here."""
    record["last"] = after
    better = after > before if record["direction"] == "at_least" else after < before
    verdict = "keep" if better else "worse"
    record["discards"] = 0 if better else record["discards"] + 1
    if better and met(record, after) and not record.get("hold"):
        record["state"] = "met"  # same terminal rule as tick: a met one-shot outcome never opens another card
        wake(record, "target_met")
    if record["discards"] >= 2:
        record["state"] = "paused"
        wake(record, "two_discards")
    return verdict


def _hold_budget(record: dict, recorded_usd: float | None) -> None:
    """After the verdict and any pause: an outcome still active past its money cap stops with one wake."""
    if record["state"] == "active" and budget_hold(record, 0.0 if recorded_usd is not None else None):
        record["state"] = "budget_out"
        wake(record, "budget_out")


# ---- wiring: parse -> card -> confirm gate -> cron (no_agent tick) -> Kanban bounded card -> keep or ask ----
# Hermes ask (open): cron/scheduler_prompt.py:21-35 parses only {"wakeAgent": false}. A no_agent script cannot end
# its own job, so "stopJob" is advisory: once the outcome is terminal every tick is an idempotent no-op, and the
# job is removed through the cron tool (stop_outcome), never by the tick itself.
ACTIONS = frozenset({"outcome", "approve", "reject", "outcome_stop"})
_DRAFT = ("You draft ONE metric for an outcome. Reply with a single JSON object only, no prose: "
          '{"metric": "<one POSIX sh line that prints one number>", "target": <number>, '
          '"direction": "at_least"|"at_most", "hold": true|false, "work": ["<absolute file the fix may edit>"], '
          '"max_minutes": <int <= 30>, "max_attempts": <int <= 3>}. Outcome: ')


def _dir(home: str | Path) -> Path:
    return Path(home) / "runtime" / "persistent" / "outcomes"


def draft(text: str, *, model: str = "claude-opus-5-5", provider: str = "claude-proxy") -> dict:
    """The only model call before approval: the model drafts the metric command, code decides the rest."""
    out = _run(["hermes", "chat", "-Q", "--ignore-rules", "--provider", provider, "-m", model,
                "--max-turns", "1", "-q", _DRAFT + text], Path.home(), 300)
    found = re.findall(r"\{.*\}", out, re.S)
    if not found:
        raise ValueError("metric draft failed")
    return json.loads(found[-1])


def card_for(home: str | Path, text: str, spec: dict) -> dict | None:
    """Write the drafted metric under the profile, measure the baseline once, park ONE pending card."""
    root = _dir(home) / "metrics"
    root.mkdir(parents=True, exist_ok=True)
    script = root / (hashlib.sha256(spec["metric"].encode()).hexdigest()[:12] + ".sh")
    script.write_text(spec["metric"].strip() + "\n", encoding="utf-8", newline="\n")  # sh reads CR as part of a word
    card = propose(text, script, target=spec["target"], direction=spec["direction"], budget_usd=stated_budget(text),
                   max_attempts=spec["max_attempts"], frozen=[], hold=bool(spec.get("hold")),
                   max_minutes=min(int(spec.get("max_minutes") or 30), 120))
    if card:
        card["work"] = sorted(map(str, spec.get("work", [])))
        card["id"] = _card_id(card)  # the edit scope is an approved term too
        pending = _dir(home) / "pending" / (card["id"] + ".json")
        pending.parent.mkdir(parents=True, exist_ok=True)
        pending.write_text(json.dumps(card, sort_keys=True), encoding="utf-8")
    return card


def render(card: dict) -> str:
    return (f"Outcome card {card['id']}: {card['objective']}\nmetric `{Path(card['metric']).read_text().strip()}` "
            f"baseline {card['baseline']:g} -> {card['direction']} {card['target']:g}"
            f"{' (hold)' if card.get('hold') else ''}; budget {_budget_text(card)}; "
            f"may edit {', '.join(card['work']) or 'nothing'}; stop: {card['stop_rule']}.\n"
            f"Reply /persistent approve {card['id']} or /persistent reject {card['id']}.")


def _budget_text(card: dict) -> str:
    wall = f", {card['max_minutes']} min wall time" if card.get("max_minutes") else ""
    if card["budget_usd"] is None:
        return (f"{card['max_attempts']} attempts{wall} (Kanban cost not recorded, so no $ cap: "
                "attempts and wall time bound it)")
    return f"${card['budget_usd']:g} (held while Kanban cost is unrecorded), {card['max_attempts']} attempts{wall}"


def _cron(**kwargs) -> dict:
    from tools.cronjob_tools import cronjob  # Hermes host tool, imported at the call
    return json.loads(cronjob(**kwargs))


# The cron script loads this bundle from the directory it is installed in (a profile's plugins/omh, or
# omh/plugin_bundle/omh in site-packages), never `src.*` off a checkout that an install does not have.
_TICK_SCRIPT = """import importlib, importlib.util, json, sys
bundle = {bundle!r}
spec = importlib.util.spec_from_file_location("_omh_outcome_bundle", bundle + "/__init__.py",
                                              submodule_search_locations=[bundle])
package = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = package
spec.loader.exec_module(package)
po = importlib.import_module(spec.name + ".persistent_outcome")
out = po.cron_tick({record!r})
print(out.get("message") or json.dumps(out))  # a message is not JSON, so Hermes delivers it: the one wake
"""


def decide(home: str | Path, card_id: str, choice: str, *, deliver: str, schedule: str = "every 1m") -> str:
    """The confirm gate. Reject leaves nothing behind; approve freezes the record and registers a no_agent job
    that delivers its one wake to `deliver`, the approving chat (`platform:chat_id[:thread_id]`).

    The record is written as still approving, so a check that runs before the job id is stored does nothing; the
    job id is then stored under the record lock. A stop that came in meanwhile wins: the new job is removed."""
    pending = _dir(home) / "pending" / (str(card_id) + ".json")
    if not re.fullmatch(r"[0-9a-f]{16}", card_id or "") or not pending.is_file():
        return "No pending outcome card with that id. Nothing changed."
    if choice == "reject":
        pending.unlink()
        return f"Outcome {card_id} rejected. Nothing scheduled."
    path = approve(json.loads(pending.read_text(encoding="utf-8")), home, job_pending=True)
    tick_script = Path(home) / "scripts" / f"omh-outcome-{card_id}.py"
    tick_script.parent.mkdir(parents=True, exist_ok=True)
    tick_script.write_text(_TICK_SCRIPT.format(bundle=str(Path(__file__).resolve().parent), record=str(path)),
                           encoding="utf-8")
    job = _cron(action="create", schedule=schedule, name=_job_name(card_id), script=tick_script.name,
                no_agent=True, deliver=deliver)
    with _locked(path):
        record = _load(path, honour_stop=False)
        record.pop("approving", None)
        if job.get("success"):
            record["job_id"] = job["job_id"]
        elif record["state"] not in TERMINAL:
            record["state"] = "stopped"
        _save(path, record)
    pending.unlink(missing_ok=True)
    if not job.get("success"):
        return f"Outcome {card_id} approved but the cron job was refused: {job.get('error')}. Stopped."
    if record["state"] != "active" or _marker(path).exists():  # stopped while the job was registered: stop wins
        _cron(action="remove", job_id=job["job_id"])
        return f"Outcome {card_id} was stopped during approval; its cron job was removed."
    return f"Outcome {card_id} approved. No-model check {schedule} (cron job {job['job_id']})."


def _job_name(card_id: str) -> str:
    """The cron job's name. Hermes' cron tool resolves a job by id or name, so a stop finds it without the record."""
    return f"omh-outcome-{card_id}"


# What a stop catches and reports instead of failing. A damaged record: missing, undecodable, too deeply nested,
# the wrong shape. The cron tool: absent (ImportError), its store unreadable, or an answer that is not JSON.
_UNREADABLE = (OSError, ValueError, RecursionError, KeyError, TypeError)
_CRON_DOWN = (ImportError, OSError, ValueError, RuntimeError, KeyError, TypeError)


def stop_outcome(home: str | Path, card_id: str) -> str:
    """The person's stop. It never fails: the stopped marker is written first (every later check honours it, even
    when the record cannot be read), then the record is stopped under its lock, then the schedule is removed by
    its name, then an attempt still open is archived through Hermes' own board (which ends its worker). The reply
    says what was stopped and names whatever could not be done or checked."""
    path = _dir(home) / (str(card_id) + ".json")
    if not re.fullmatch(r"[0-9a-f]{16}", card_id or "") or not path.is_file():
        return "No outcome with that id. Nothing changed."
    write_text_atomic(_marker(path), "stopped\n")
    record = unread = None
    try:
        record = stop(path)
    except _UNREADABLE as error:
        unread = type(error).__name__
    try:
        done = _cron(action="remove", job_id=_job_name(card_id))
        schedule = "schedule removed" if done.get("success") else (
            f"could not remove its schedule ({done.get('error') or 'refused'}); the next check will do nothing")
    except _CRON_DOWN as error:
        schedule = f"could not remove its schedule ({type(error).__name__}); the next check will do nothing"
    if record is None:
        return (f"Outcome {card_id} stopped; {schedule}. Its record could not be read ({unread}), so its attempts "
                "and spend could not be checked, and an attempt that may be running could not be ended; its "
                "result will be ignored.")
    end = "stopped" if record["state"] == "stopped" else f"stopped (it had already ended: {record['state']})"
    reply = f"Outcome {card_id} {end}; {schedule}."
    card = record.get("card")
    if card:
        attempt = card.get("n", record["attempts"] + 1)
        try:
            task = _end_attempt(record, card)
        except (*_BOARD_DOWN, ImportError):
            task = card.get("task")
        if task is not True:
            reply += (f" Attempt {attempt}{f' (card {task})' if task else ''} is still running; "
                      "its result will be ignored.")
        elif card.get("task") or card.get("nonce"):
            reply += f" Attempt {attempt} was stopped."
    return reply


# A Kanban board that is locked, missing or damaged: sqlite3 errors, a file the host cannot open, and the host's
# KanbanDbCorruptError (a RuntimeError).
_BOARD_DOWN = (sqlite3.Error, OSError, RuntimeError)


def _end_attempt(record: dict, card: dict) -> bool | str | None:
    """Archive the outcome's open attempt card (Hermes ends a running worker on archive). True when nothing of it is
    left running; otherwise the card id that may still run (None when it cannot be found)."""
    from hermes_cli import kanban_db, kanban_db_connect  # Hermes host modules, not bundle siblings
    task_id = card.get("task")
    with kanban_db_connect.connect_closing() as conn:
        if task_id is None:  # reserved, and the card may exist without its id stored yet: find it by its key
            found = [t for t in kanban_db.list_tasks(conn, include_archived=False)
                     if getattr(t, "idempotency_key", None) == _attempt_key(record, card)]
            if not found:
                return True
            task_id = found[0].id
        task = kanban_db.get_task(conn, task_id)
        if task is None or getattr(task, "status", None) in _ENDED:
            return True
        return True if kanban_db.archive_task(conn, task_id) else task_id


def handle(home: str | Path, action: str, arg: str, *, deliver: str) -> str:
    """Entry for the admitted /persistent outcome controls (gateway _redeem); `deliver` is the approving chat."""
    if action == "outcome":
        card = card_for(home, arg, draft(arg))
        return render(card) if card else "That message states no checkable outcome. Nothing changed."
    if action in ("approve", "reject"):
        return decide(home, arg, action, deliver=deliver)
    return stop_outcome(home, arg)


_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_ENDED = ("done", "archived", "blocked", "failed")
_CREATOR = "omh-outcome"  # created_by of every attempt card OMH opens; a card without it is never adopted
_RECOVER_AFTER = 120  # seconds: a reservation older than this with no card is a crash between reserve and create


class NotOurs(ValueError):
    """The board returned a card for the attempt key that OMH did not create for this reservation."""


def _attempt_key(record: dict, card: dict) -> str:
    """The attempt's idempotency key carries the reservation's random nonce, so nobody can pre-create it."""
    nonce = card.get("nonce")
    return f"omh-outcome-{record['id']}-{card.get('n', record['attempts'] + 1)}" + (f"-{nonce}" if nonce else "")


def _ours(task: object, nonce: str, since: float) -> bool:
    """A card is this attempt's only if OMH made it (creator), for this reservation (nonce in the body), after the
    reservation was written (creation time, whole seconds on the board)."""
    return (getattr(task, "created_by", None) == _CREATOR and nonce in str(getattr(task, "body", "") or "")
            and float(getattr(task, "created_at", 0) or 0) >= int(since) - 1)


def _open_card(path: str | Path, record: dict, value: float) -> dict:
    """ONE bounded Kanban card for the attempt reserved in `record["card"]`, capped by the approved Outcome budget.
    Hermes returns an existing card for the same key, which is how a crash after create is recovered; that card is
    adopted only when `_ours` says OMH made it for this reservation, else NotOurs."""
    from hermes_cli import kanban_db, kanban_db_connect  # Hermes host modules, not bundle siblings
    card = record.get("card") or {}
    n, nonce = card.get("n", record["attempts"] + 1), card.get("nonce") or secrets.token_hex(8)
    opened = card.get("opened") or time.time()
    money = None if record["budget_usd"] is None else record["budget_usd"] - record["spent_usd"]
    caps = persistent_background.outcome_limits(Path(path).parents[3], money)
    seconds = caps["minutes"] * 60
    if record.get("max_minutes"):  # the remaining wall time in seconds, never rounded up to a whole minute
        seconds = min(seconds, record["max_minutes"] * 60 - record.get("spent_seconds", 0.0))
    body = (f"Bounded Outcome attempt {n}/{record['max_attempts']}. Objective: {record['objective']}\n"
            f"Metric (frozen, do not edit): sh {record['metric']} -> now {value:g}, want {record['direction']} "
            f"{record['target']:g}. Edit only: {', '.join(record['work'])}. Make one change, commit it in the "
            f'git repository that holds those files, then complete the task with metadata {{"changed_files": '
            f'[<each file you edited>], "commit": "<full sha of that commit>"}}. A worse metric is never undone '
            f"automatically: the outcome pauses and the person is offered `git revert` of that commit.\n"
            f"(OMH outcome attempt {nonce})")
    # No max_retries=0: Hermes trips its breaker on the first crash at 0, so one worker crash after a landed
    # edit blocked the card (t_2e864d76). A crash retry is the same attempt; the Outcome budget bounds the work.
    with kanban_db_connect.connect_closing() as conn:
        task = kanban_db.create_task(conn, title=f"OMH Outcome {record['id'][:8]} attempt {n}", body=body,
                                     assignee="default", created_by=_CREATOR, workspace_kind="scratch",
                                     max_runtime_seconds=max(1, int(seconds)),
                                     idempotency_key=_attempt_key(record, {"n": n, "nonce": nonce}))
        task_id = getattr(task, "id", task)
        if not _ours(kanban_db.get_task(conn, task_id), nonce, opened):
            raise NotOurs(f"card {task_id} holds the attempt key but OMH did not open it for this attempt")
    return {"task": task_id, "before": value, "opened": opened, "n": n, "nonce": nonce, "cap": max(1, int(seconds))}


def _find_card(record: dict, card: dict) -> str | None:
    """The reserved attempt's card if it already exists on the board and is ours (no create)."""
    from hermes_cli import kanban_db, kanban_db_connect  # Hermes host modules, not bundle siblings
    key = _attempt_key(record, card)
    with kanban_db_connect.connect_closing() as conn:
        for task in kanban_db.list_tasks(conn, include_archived=False):
            if getattr(task, "idempotency_key", None) == key and _ours(task, card["nonce"], card["opened"]):
                return task.id
    return None


def _card_state(task_id: str, opened: float | None = None, cap: float | None = None
                ) -> tuple[str, float | None, float, list[str], object]:
    """Status ("missing" for a deleted card), recorded cost (Kanban rows carry none: None), the attempt's seconds,
    the files its last run declared it changed (completion metadata "changed_files"), and the commit it recorded
    (completion metadata "commit", unvalidated: only a full hex sha is ever shown to the person).

    Seconds: the run's own start and end when Hermes has them, else the card's; never below zero, and never above
    the runtime cap the card was opened with (Hermes ends a worker there), so a clock step cannot bill past it."""
    from hermes_cli import kanban_db, kanban_db_connect  # Hermes host modules, not bundle siblings
    with kanban_db_connect.connect_closing() as conn:
        task = kanban_db.get_task(conn, task_id)
        run = kanban_db.latest_run(conn, task_id)
    if task is None:
        return "missing", None, 0.0, [], None
    if getattr(run, "started_at", None) and getattr(run, "ended_at", None):
        start, end = run.started_at, run.ended_at
    else:
        start = getattr(task, "started_at", None) or opened or time.time()
        end = getattr(task, "completed_at", None) or getattr(run, "ended_at", None) or time.time()
    seconds = max(0.0, float(end) - float(start))
    if cap:
        seconds = min(seconds, float(cap))
    meta = getattr(run, "metadata", None)
    edited = meta.get("changed_files") if isinstance(meta, dict) else None
    edited = [str(p) for p in edited if isinstance(p, str)] if isinstance(edited, list) else []
    commit = meta.get("commit") if isinstance(meta, dict) else None
    return getattr(task, "status", "unknown"), None, seconds, edited, commit


def _settle_card(path: str | Path, seen: dict, card: dict) -> dict:
    """Total settlement of one finished card: the attempt is counted once, and the count, the verdict, the card's
    retirement and any pause land in ONE save. A read, decode or OS error pauses with a typed reason. A worse
    attempt touches no file and no git state (any automatic revert races the person): it pauses and wakes
    the person once with before/after, the suggested `git revert <sha>` and the changed-file list.

    The board read and the measurement run with no lock held; the result is applied under the lock only to the
    record they were taken for (still active, same attempt, nothing written since). A deleted card is one failed
    attempt, with a reason."""
    status, cost, seconds, edited, commit = _card_state(card["task"], card.get("opened"), card.get("cap"))
    if status not in _ENDED and status != "missing":
        return {"wakeAgent": False, "waiting": card["task"]}
    kind = reason = after = error = None
    if status == "missing":
        kind, reason = "deleted", "the attempt card was deleted before it finished; counted as a failed attempt"
    else:
        try:
            reason = _tampered(seen)
            if reason:  # never settle against an edited metric or widened terms: the measurement is not trusted
                kind = "tampered"
            else:
                after = measure(seen["metric"])
        except (OSError, ValueError, KeyError, TypeError) as caught:  # UnicodeDecodeError is a ValueError
            error = caught
    with _locked(path):
        record = _load(path)
        if _changed(record, seen) or (record.get("card") or {}).get("task") != card["task"]:
            return _dropped(record)
        _account(record, cost, seconds)
        verdict = "failed" if kind == "deleted" else "paused"
        if kind is None and error is None:
            try:
                verdict = _judge(record, card["before"], cost, after)
                if verdict == "worse":
                    kind, verdict, reason = "worse", "paused", "metric got worse; the person decides whether to undo it"
                else:
                    _hold_budget(record, cost)
            except (ValueError, KeyError, TypeError) as caught:
                error = caught
        if error is not None:
            kind, verdict, reason = "settle_error", "paused", f"settlement failed: {type(error).__name__}"
        woke = False
        if kind in ("tampered", "settle_error", "worse"):  # every typed reason but a deleted card pauses
            record.update(state="paused", paused_reason=reason, paused_kind=kind)
            woke = wake(record, "permission")
        record.pop("card", None)
        record.setdefault("settled", []).append({"task": card["task"], "verdict": verdict, "kind": kind,
                                                 "reason": reason if kind == "deleted" else None,
                                                 "card_status": status, "after": after, "edited": edited,
                                                 "commit": commit if isinstance(commit, str) else None})
        _save(path, record)
    out = {"wakeAgent": False, "settled": verdict, "state": record["state"]}
    if kind == "worse" and woke:
        undo = f"; to undo: git revert {commit}" if isinstance(commit, str) and _SHA.fullmatch(commit) else ""
        out.update(wakeAgent=True, message=(
            f"metric got worse after attempt {record['attempts']} (before {card['before']:g}, after {after:g}){undo}. "
            f"Changed files: {', '.join(edited) or 'none declared'}."))
    return dict(out, stopJob=True, reason=record.get("paused_reason")) if record["state"] == "paused" else out


def _start_attempt(path: str | Path, out: dict) -> dict:
    """Drift: under the lock, check state, attempts, time and money again, then reserve attempt n in the record.
    The card is created after the lock is released, and its id stored under the lock again (`_store_card`)."""
    with _locked(path):
        record = _load(path)
        if record["state"] != "active" or record.get("card") or record.get("approving"):
            return _dropped(record)
        if _spent(record):
            record["state"] = "budget_out"
            wake(record, "budget_out")
            _save(path, record)
            return {"wakeAgent": False, "stopJob": True, "state": "budget_out", "value": out["value"]}
        if record["budget_usd"] is not None:  # what the approval card promised: held while cost is unrecorded
            paused = _pause(path, record, "a money limit is set but Kanban records no cost, so no attempt starts",
                            "money_unrecorded")
            if paused.pop("woke", False):
                paused.update(wakeAgent=True, message=(
                    f"Outcome {record['id']} is paused before its first attempt: it has a ${record['budget_usd']:g} "
                    "limit, but Kanban records no cost, so OMH cannot hold it. Nothing started. Approve a new card "
                    "with an attempt or time limit instead (for example: at most 2 attempts, 20 minutes)."))
            return paused
        record["card"] = {"n": record["attempts"] + 1, "nonce": secrets.token_hex(8), "before": out["value"],
                          "opened": time.time(), "task": None}
        _save(path, record)
    return _store_card(path, record, out, create=True)


def _store_card(path: str | Path, seen: dict, out: dict, *, create: bool) -> dict:
    """Create (or find) the reserved attempt's card, then store its id under the lock. If the outcome was stopped or
    moved on meanwhile, the new card is archived at once: no card runs for an outcome that is not active."""
    card = seen["card"]
    try:
        made = _open_card(path, seen, card["before"]) if create else {"task": _find_card(seen, card)}
    except NotOurs as error:
        with _locked(path):
            record = _load(path)
            if _changed(record, seen):
                return _dropped(record)
            record.pop("card", None)
            paused = _pause(path, record, str(error), "key_taken")
        if paused.pop("woke", False):
            paused.update(wakeAgent=True, message=f"Outcome {seen['id']} is paused: {error}. Nothing started.")
        return paused
    task = made.get("task")
    if task is None:
        return {"wakeAgent": False, "waiting": f"attempt {card['n']} is being opened"}
    with _locked(path):
        record = _load(path, honour_stop=False)
        current = record.get("card") or {}
        if (record["state"] == "active" and not _marker(path).exists()
                and current.get("nonce") == card.get("nonce")):
            if current.get("task") != task:
                current.update(made, task=task)
                record["card"] = current
                _save(path, record)
            return dict(out, card=task)
    try:  # the outcome moved on while the card was being made: end the card, never leave it running
        _end_attempt(record, dict(card, task=task))
    except (*_BOARD_DOWN, ImportError):
        pass
    return _dropped(dict(record, state="stopped") if _marker(path).exists() else record)


def cron_tick(path: str | Path) -> dict:
    """The no_agent cron body. Settles a finished card (keep or ask), otherwise ticks; drift opens one card.

    A stopped outcome (its marker) does nothing and sends nothing, even when its record cannot be read. A write that
    lost to a newer one (`StaleRecord`) is dropped quietly: the newer write already decided."""
    try:
        return _cron_tick(path)
    except Stopped:
        return {"wakeAgent": False, "stopJob": True, "state": "stopped"}
    except StaleRecord as error:
        return {"wakeAgent": False, "dropped": str(error)}


def _cron_tick(path: str | Path) -> dict:
    seen = _load(path)
    card = seen.get("card")
    if seen["state"] == "active" and card:
        if card.get("task") is None:  # reserved, no card id stored: another check is opening it, or it crashed
            stale = time.time() - float(card.get("opened") or 0) > _RECOVER_AFTER
            return _store_card(path, seen, {"wakeAgent": False}, create=stale)
        if any(done.get("task") == card["task"] for done in seen.get("settled", [])):
            with _locked(path):
                record = _load(path)
                if _changed(record, seen):
                    return _dropped(record)
                record.pop("card")  # this attempt was already counted: retire the card, never count it again
                _save(path, record)
            return {"wakeAgent": False, "settled": "already", "state": record["state"]}
        return _settle_card(path, seen, card)
    out = tick(path)
    return _start_attempt(path, out) if out.get("drift") else out
