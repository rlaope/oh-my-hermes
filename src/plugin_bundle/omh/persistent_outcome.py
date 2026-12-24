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

from . import open_goals, outcome_card, persistent_background, persistent_input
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
         "max_minutes", "frozen", "frozen_sha", "stop_rule", "hold", "work", "draw")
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
        return "the approved terms were changed after approval."
    for frozen, sha in record["frozen_sha"].items():
        if not Path(frozen).is_file() or _digest(frozen) != sha:
            return "the measuring script or a file it reads was changed after approval."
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
            "stop_rule": "goal met, a limit used up, or you stop it"}
    if hold:  # "keep X at least N": in band is a quiet tick, not the end of the outcome
        card.update(hold=True, stop_rule="a limit used up or you stop it")
    card["frozen_sha"] = {path: _digest(path) for path in card["frozen"] if Path(path).is_file()}
    card["draw"] = secrets.token_hex(8)  # each card its own id: the same goal sent again is a new outcome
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
        if path.exists() or _marker(path).exists():  # one approval per card: a stop is final for its id
            raise ApprovedBefore(card["id"])
        _save(path, record)
    return path


class ApprovedBefore(ValueError):
    """This card's id has a record or a stop marker: it is never approved again, nothing is removed."""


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
    """A write that would leave a terminal state: refused, never applied."""


def _fields(record: object) -> dict:
    """The fields a stop, a save and a reply read, from a record that may be damaged: a field that is missing or of
    the wrong type reads as absent (None, 0), never as an error."""
    def take(source: dict, key: str, kind: type | tuple, empty: object = None) -> object:
        value = source.get(key)
        return value if isinstance(value, kind) and not isinstance(value, bool) else empty
    raw = record if isinstance(record, dict) else {}
    card = raw.get("card")
    card = None if card is None else card if isinstance(card, dict) else {}
    return {"id": take(raw, "id", str), "state": take(raw, "state", str), "attempts": take(raw, "attempts", int, 0),
            "rev": take(raw, "rev", int, 0),
            "card": None if card is None else {"task": take(card, "task", str), "n": take(card, "n", int),
                              "nonce": take(card, "nonce", str), "opened": take(card, "opened", (int, float), 0)}}


@contextmanager
def _locked(path: str | Path) -> Iterator[str]:
    """One lock per outcome record, across processes, POSIX and Windows (the bundle's state lock). Hold it only
    to read the record, decide and write it: never while measuring or waiting on the board. Not re-entrant."""
    with state_file_lock(Path(path)) as mechanism:
        yield mechanism


def _save(path: str | Path, record: dict) -> None:
    """Replace the record whole; callers hold `_locked` and read `record` under it. Stopped, met and budget_out are
    final for every writer. `rev` counts writes, so a measurement taken before a newer write is dropped (`_changed`)."""
    path = Path(path)
    if path.is_file():
        current = _fields(_load(path, honour_stop=False))["state"]
        if current in TERMINAL and record.get("state") != current:
            raise StaleRecord(f"outcome is {current}; that is final")
    record["rev"] = _fields(record)["rev"] + 1
    write_text_atomic(path, json.dumps(record, sort_keys=True))


def met(record: dict, value: float) -> bool:
    return value >= record["target"] if record["direction"] == "at_least" else value <= record["target"]


def wake(record: dict, event: str, text: str | None = None) -> bool:
    """Message the user only for the four events, at most WAKE_CAP times, recorded before send: the sentence waits
    in the record's outbox, saved with the event, until a tick sends it (`_send`)."""
    if event not in WAKE_EVENTS or len(record["wakes"]) >= WAKE_CAP:
        return False
    record["wakes"].append({"event": event, "at": time.time()})
    if text:
        _tell(record, text)
    return True


def _tell(record: dict, text: str) -> None:
    """Queue a message as its own entry with its own id, behind any still waiting: each reaches the person, in order."""
    record.setdefault("outbox", []).append({"id": secrets.token_hex(8), "text": text})


def _goal(record: dict) -> str:
    return f"{record['direction'].replace('_', ' ')} {record['target']:g}"


def _unwatch(record: dict) -> str:  # the cron job stays until removed: Hermes keeps a no_agent job that ended
    return f"To remove its schedule, send /persistent unwatch {record['id']}."


def _end(record: dict, state: str) -> None:
    """Goal met or a limit used up: final, with one sentence carrying the numbers the person needs."""
    record["state"] = state
    minutes, spent = record.get("max_minutes"), record.get("spent_seconds", 0.0)
    if state == "met":
        what = f"met its goal: the value is {record['last']:g} (goal: {_goal(record)}) after {record['attempts']} " \
               f"of {record['max_attempts']} attempts"
    else:
        what = ("did not meet its goal: it used " + (
            f"its attempt limit ({record['attempts']} of {record['max_attempts']} attempts)"
            if record["attempts"] >= record["max_attempts"] else
            f"its time limit ({round(spent / 60, 1):g} of {minutes} minutes)" if minutes and spent >= minutes * 60
            else f"its money limit (${record['spent_usd']:.2f} of ${record['budget_usd']:.2f})")
            + f". The value is {record.get('last', 0):g} (goal: {_goal(record)})")
    wake(record, "target_met" if state == "met" else "budget_out",
         f"Outcome {record['id']} ({record['objective']}) {what}. No more attempts will start. {_unwatch(record)}")


def _paused_text(record: dict, why: str, retry: str = "send the goal again") -> str:
    return (f"Outcome {record['id']} ({record['objective']}) is paused: {why} No more attempts will start. "
            f"To try again, {retry}. {_unwatch(record)}")



def tick(path: str | Path) -> dict:
    """The cron job body (no_agent script). In band -> wakeAgent false; terminal -> stop, never fire again.

    Measure first, with no lock held; then, under the record lock, apply the value only if the record is still
    active, nothing was written since it was read, and the terms and frozen files are still the approved ones."""
    try:
        seen = _load(path)
    except Stopped:
        return {"wakeAgent": False, "stopJob": True, "state": "stopped"}
    if seen["state"] != "active":
        return {"wakeAgent": False, "stopJob": True, "state": seen["state"]}
    if seen.get("approving"):
        return {"wakeAgent": False, "waiting": "approval"}
    value = failed = None
    if not _tampered(seen):  # never run a metric that is no longer the frozen one
        try:
            value = measure(seen["metric"])
        except (ValueError, OSError) as error:  # no number, not exit 0, or timed out: counted below
            failed = error
    with _locked(path):
        record = _load(path)
        if _changed(record, seen):
            return _dropped(record)
        reason = _tampered(record)  # again: the record or the metric may have changed while measuring
        if reason:
            return _pause(path, record, reason, text=_paused_text(record, reason))
        if failed:  # silence means "in range", so the third failure in a row is said, once until a value comes back
            record["failed_checks"] = record.get("failed_checks", 0) + 1
            if record["failed_checks"] == 3:
                _tell(record, f"Outcome {record['id']} ({record['objective']}) cannot be measured: its measuring "
                              "command gave no number in the last 3 checks. Until it gives one, nothing is judged "
                              f"and no attempt starts. To stop watching it, send /persistent unwatch {record['id']}.")
            _save(path, record)
            return {"wakeAgent": False, "error": f"{type(failed).__name__}: {failed}"}
        record.pop("failed_checks", None)
        record["ticks"] += 1
        record["last"] = value
        if met(record, value) and record.get("hold"):
            _save(path, record)
            return {"wakeAgent": False, "in_band": True, "value": value}
        if met(record, value) or _spent(record):
            _end(record, "met" if met(record, value) else "budget_out")
            _save(path, record)
            return {"wakeAgent": False, "stopJob": True, "state": record["state"], "value": value}
        _save(path, record)
        return {"wakeAgent": False, "drift": True, "value": value}


def _changed(record: dict, seen: dict) -> bool:
    """True when the record is no longer the active one that was read: stopped, settled or written since."""
    return _fields(record)["rev"] != _fields(seen)["rev"]


def _dropped(record: dict) -> dict:
    out = {"wakeAgent": False, "dropped": "the outcome record changed while measuring", "state": record["state"]}
    return dict(out, stopJob=True) if record["state"] != "active" else out


def _pause(path: str | Path, record: dict, reason: str, kind: str | None = None, *, text: str) -> dict:
    """Pause with one wake carrying `text`. The caller holds the record lock and read `record` under it."""
    record["state"] = "paused"
    record["paused_reason"] = reason
    if kind:
        record["paused_kind"] = kind
    wake(record, "permission", text)
    _save(path, record)
    return {"wakeAgent": False, "stopJob": True, "state": "paused", "reason": reason}


def stop(path: str | Path) -> dict:
    """Set the record to stopped under its lock (an outcome already met or out of budget keeps that end state) and
    return its fields as `_fields` reads them. Raises when the record cannot be read as this outcome's or written."""
    path = Path(path)
    with _locked(path):
        record = _load(path, honour_stop=False)
        fields = _fields(record)
        if fields["id"] != path.stem:
            raise ValueError("the record is not this outcome's")
        if fields["state"] not in TERMINAL:
            record["state"] = fields["state"] = "stopped"
            _save(path, record)
        return fields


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
        if _changed(record, seen) or record["state"] != "active":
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
        _end(record, "met")  # same terminal rule as tick: a met one-shot outcome never opens another card
    if record["discards"] >= 2:
        record["state"] = "paused"
        wake(record, "two_discards")
    return verdict


def _hold_budget(record: dict, recorded_usd: float | None) -> None:
    """After the verdict and any pause: an outcome still active past its money cap stops with one wake."""
    if record["state"] == "active" and budget_hold(record, 0.0 if recorded_usd is not None else None):
        _end(record, "budget_out")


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
            f"baseline {card['baseline']:g} -> {_goal(card)}"
            f"{' (keeps checking after it is reached)' if card.get('hold') else ''}; budget {_budget_text(card)}; "
            f"may edit {', '.join(card['work']) or 'nothing'}; stop: {card['stop_rule']}.\n"
            f"Reply /persistent approve {card['id']} or /persistent reject {card['id']}.")


def _budget_text(card: dict) -> str:
    wall = f", {card['max_minutes']} min wall time" if card.get("max_minutes") else ""
    if card["budget_usd"] is None:
        return (f"{card['max_attempts']} attempts{wall} (the task board does not record cost, so no $ cap: "
                "attempts and wall time bound it)")
    return (f"${card['budget_usd']:.2f} (no attempt starts while the task board does not record cost), "
            f"{card['max_attempts']} attempts{wall}")


def _cron(**kwargs) -> dict:
    from tools.cronjob_tools import cronjob  # Hermes host tool, imported at the call
    return json.loads(cronjob(**kwargs))


# The cron script loads this bundle from the directory it is installed in (a profile's plugins/omh, or
# omh/plugin_bundle/omh in site-packages), never `src.*` off a checkout that an install does not have.
LOAD_BUNDLE = """import importlib, importlib.util, json, sys
bundle = {bundle!r}
spec = importlib.util.spec_from_file_location("_omh_outcome_bundle", bundle + "/__init__.py",
                                              submodule_search_locations=[bundle])
package = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = package
spec.loader.exec_module(package)
"""
_TICK_SCRIPT = LOAD_BUNDLE + """po = importlib.import_module(spec.name + ".persistent_outcome")
out = po.cron_tick({record!r}, hand_back=True)
print(out.get("message") or json.dumps(out), flush=True)  # a message is not JSON, so Hermes delivers it: the one wake
if out.get("message"):
    po.handed_over({record!r}, out["sent"])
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
        return f"Outcome {card_id} rejected. Nothing will run."
    try:
        path = approve(json.loads(pending.read_text(encoding="utf-8")), home, job_pending=True)
    except ApprovedBefore:
        return (f"Outcome {card_id} was approved before and cannot be approved again. To watch this goal again, "
                "send it again for a new card.")
    except (ValueError, RecursionError):  # changed terms or frozen files, or a pending card json cannot read
        return f"Outcome card {card_id} no longer matches what was shown, so it was not approved. Send the goal again."
    tick_script = Path(home) / "scripts" / f"omh-outcome-{card_id}.py"
    tick_script.parent.mkdir(parents=True, exist_ok=True)
    tick_script.write_text(_TICK_SCRIPT.format(bundle=str(Path(__file__).resolve().parent), record=str(path)),
                           encoding="utf-8")
    job, raised = _step(_cron, action="create", schedule=schedule, name=_job_name(card_id), script=tick_script.name,
                        no_agent=True, deliver=deliver)
    job_id = job.get("job_id") if isinstance(job, dict) and job.get("success") else None
    with _locked(path):
        record = _load(path, honour_stop=False)
        record.pop("approving", None)
        if job_id:
            record["job_id"] = job_id
        elif record["state"] not in TERMINAL:
            record["state"] = "stopped"
        _save(path, record)
    pending.unlink(missing_ok=True)
    if not job_id:  # a create that raised or answered oddly may still have registered the job: remove it by name
        left = isinstance(job, dict) and job.get("success") is False or _remove_schedule(_job_name(card_id)) in (
            "schedule removed", "its schedule was already removed")
        return f"Outcome {card_id} was not started: the scheduler did not accept its check. " + (
            "Nothing will run." if left else "A schedule may have been left; its checks do nothing because the "
            f"outcome is stopped. To remove it, send /persistent unwatch {card_id}.") + " Send the goal again to try again."
    if record["state"] != "active" or _marker(path).exists():  # stopped while the job was registered: stop wins
        return f"Outcome {card_id} was stopped during approval; {_remove_schedule(job_id)}."
    keep = record.get("hold")
    return (f"Outcome {card_id} approved: its value is checked {schedule}, without a model. You get a message "
            + ("when a limit is used up or it needs you; nothing is sent while the value stays in range." if keep else
               "when the goal is met, a limit is used up, or it needs you."))


def _job_name(card_id: str) -> str:
    """The cron job's name. Hermes' cron tool resolves a job by id or name, so a stop finds it without the record."""
    return f"omh-outcome-{card_id}"


# Anything a step of a stop can raise, from a damaged record (any JSON type, NaN, Infinity), the Kanban board or the
# cron tool (sqlite3 errors, a reply that is not a dict). Listing each would miss the next one; the reply names it.
def _step(fn, *args, **kwargs) -> tuple[object, str | None]:
    """Run one step of a stop: (its result, None), or (None, what went wrong in plain words)."""
    try:
        return fn(*args, **kwargs), None
    except Exception as error:  # the boundary of one step: classified in tests/test_broad_exception_policy.py
        return None, _plain(error)


def _plain(error: Exception) -> str:
    if isinstance(error, NotOurs):
        return f"OMH cannot prove that this outcome made card {error} on the task board, so it did not touch it"
    if isinstance(error, sqlite3.Error):
        return "the task board could not be read"
    if isinstance(error, TimeoutError):
        return "another check held it too long"
    if isinstance(error, OSError):
        return {28: "the disk is full", 13: "no permission to write there"}.get(error.errno, "a file could not be used")
    if isinstance(error, (ValueError, RecursionError, TypeError, KeyError, AttributeError)):
        return "its saved data is damaged"
    return "something unexpected went wrong"


def _remove_schedule(job: str) -> str:
    """Remove the cron job (by id or name) and say what happened; a refusal or an error is said, never raised."""
    done, error = _step(_cron, action="remove", job_id=job)
    if isinstance(done, dict) and done.get("success"):
        return "schedule removed"
    if isinstance(done, dict) and "not found" in str(done.get("error")).lower():
        return "its schedule was already removed"
    return f"could not remove its schedule ({'the scheduler refused' if isinstance(done, dict) else 'the scheduler did not answer'})"


def _read_fields(path: Path) -> dict:
    fields = _fields(_load(path, honour_stop=False))
    if fields["id"] != path.stem:
        raise ValueError("the record is not this outcome's")
    return fields


def stop_outcome(home: str | Path, card_id: str) -> str:
    """The person's stop. It never raises. Four steps, each inside one boundary (`_step`), so whatever goes wrong in
    one becomes "could not ..." in the reply and the next step still runs: the stopped marker (which every later
    check honours, even when the record cannot be read), the record (its fields read before it is written), the
    schedule (by its job name, so the record is not needed), and an open attempt card (archived through Hermes'
    board, which ends its worker). What cannot be known is said as unknown, never guessed."""
    path = _dir(home) / (str(card_id) + ".json")
    if not re.fullmatch(r"[0-9a-f]{16}", card_id or "") or not path.is_file():
        return "No outcome with that id. Nothing changed."
    marker = _step(write_text_atomic, _marker(path), "stopped\n")[1]
    fields, unread = _step(_read_fields, path)
    unwritten = _step(stop, path)[1] if fields else unread
    schedule = _remove_schedule(_job_name(card_id))
    if marker and unwritten:
        why = marker if marker == unwritten else f"stop file: {marker}; record: {unwritten}"
        reply = (f"Outcome {card_id} could not be stopped: neither its stop file nor its record could be saved "
                 f"({why}), so it may start again; {schedule}. Free disk space or make its folder writable, then "
                 f"send /persistent unwatch {card_id} again.")
    else:
        end = {"met": " (it had already met its goal)", "budget_out": " (it had already used up a limit)"}.get(
            fields and fields["state"], "")
        reply = f"Outcome {card_id} stopped{end}; {schedule}."
        if unread:
            reply += f" Its record could not be read ({unread}), so its attempts and spend could not be checked."
        elif unwritten:
            reply += f" Its record could not be saved ({unwritten}); the stop file holds the stop."
        if marker:
            reply += f" Its stop file could not be saved ({marker}); the record holds the stop."
    card = fields["card"] if fields else None
    if fields and card is None:
        return reply
    said, error = _step(_end_attempt, fields, card) if fields else (None, unread)
    if said is None:
        name = "an attempt" if card is None else f"attempt {card['n'] or fields['attempts'] + 1}" + (
            f" (card {card['task']})" if card["task"] else "")
        said = f"Whether {name} is running is unknown ({error}); if it is, its result will be ignored."
    if marker and unwritten:  # nothing holds the stop: promise nothing about the attempt
        said = said.split(";")[0].rstrip(".") + "."
    return f"{reply} {said}"


def _end_attempt(fields: dict, card: dict) -> str:
    """Archive the outcome's open attempt card if it is ours (Hermes ends a running worker on archive); return the
    sentence for the stop reply. Raises when the board cannot be read, or when a card of this outcome is open that
    the reservation does not match (a damaged reservation): the caller says unknown."""
    from hermes_cli import kanban_db, kanban_db_connect  # Hermes host modules, not bundle siblings
    attempt = f"Attempt {card['n'] or fields['attempts'] + 1}"
    with kanban_db_connect.connect_closing() as conn:
        task = _our_task(conn, kanban_db, fields, card)
        if task is None:
            if not (card["task"] or card["nonce"]):  # a reservation that cannot be read: unknown, never guessed
                raise ValueError("the attempt's reservation is damaged")
            prefix = f"omh-outcome-{fields['id']}-"
            if any(str(getattr(other, "idempotency_key", "") or "").startswith(prefix)
                   and getattr(other, "status", None) not in _ENDED
                   for other in kanban_db.list_tasks(conn, include_archived=True)):
                raise ValueError("a card of this outcome is open that its reservation does not match")
            if card["task"]:
                return f"{attempt} (card {card['task']}) is no longer on the board."
            return f"{attempt} had not started; it will not start."
        name = f"{attempt} (card {task.id})"
        if getattr(task, "status", None) in _ENDED:
            return f"{name} had already ended ({task.status})."
        if kanban_db.archive_task(conn, task.id):
            return f"{name} was stopped."
        now = kanban_db.get_task(conn, task.id)  # archived, finished or deleted by someone else in between
    if now is None:
        return f"{name} is no longer on the board."
    if getattr(now, "status", None) in _ENDED:
        return f"{name} had already ended ({now.status})."
    return f"{name} is still running; its result will be ignored."


def handle(home: str | Path, action: str, arg: str, *, deliver: str) -> str:
    """Entry for the admitted /persistent outcome controls (gateway _redeem); `deliver` is the approving chat."""
    if action in ("outcome", "approve") and open_goals._on(Path(home)) and (other := outcome_card.open_one(Path(home))):
        return f"One Outcome at a time, and {other} is open. Nothing changed."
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
    return f"omh-outcome-{record['id']}-{card.get('n') or record['attempts'] + 1}" + (f"-{nonce}" if nonce else "")


def _ours(task: object, nonce: str, since: float) -> bool:
    """A card is this attempt's only if OMH made it (creator), for this reservation (nonce in the body), after the
    reservation was written (creation time, whole seconds on the board)."""
    return (getattr(task, "created_by", None) == _CREATOR and nonce in str(getattr(task, "body", "") or "")
            and float(getattr(task, "created_at", 0) or 0) >= int(since) - 1)


def _our_task(conn: object, kanban_db: object, record: dict, card: dict) -> object | None:
    """The one lookup of an attempt's card, for stop and for recovery: by its stored id, else by key among all cards,
    archived ones too. Either way a card counts only if it has this attempt's key and `_ours` says OMH made it for
    this reservation; a stored id that names any other card (reused, damaged, another outcome's) raises NotOurs."""
    def proven(task: object) -> bool:
        return (bool(card.get("nonce")) and getattr(task, "idempotency_key", None) == _attempt_key(record, card)
                and _ours(task, card["nonce"], card["opened"]))
    if card.get("task"):
        task = kanban_db.get_task(conn, card["task"])
        if task is not None and not proven(task):
            raise NotOurs(card["task"])
        return task
    return next((task for task in kanban_db.list_tasks(conn, include_archived=True) if proven(task)), None) \
        if card.get("nonce") else None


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
            raise NotOurs(task_id)
    return {"task": task_id, "before": value, "opened": opened, "n": n, "nonce": nonce, "cap": max(1, int(seconds))}


def _find_card(record: dict, card: dict) -> str | None:
    """The reserved attempt's card if it already exists on the board and is ours (no create): `_our_task`."""
    from hermes_cli import kanban_db, kanban_db_connect  # Hermes host modules, not bundle siblings
    with kanban_db_connect.connect_closing() as conn:
        task = _our_task(conn, kanban_db, record, card)
    return getattr(task, "id", None)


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
    record they were taken for (still active, same attempt, nothing written since, terms and metric unchanged).
    A card deleted or archived by a person is one failed attempt with a reason, never a verdict on the metric."""
    status, cost, seconds, edited, commit = _card_state(card["task"], card.get("opened"), card.get("cap"))
    if status not in _ENDED and status != "missing":
        return {"wakeAgent": False, "waiting": card["task"]}
    kind = reason = after = error = None
    if status in ("missing", "archived"):  # the attempt was taken off the board: nothing to judge
        kind = "deleted" if status == "missing" else "archived"
        reason = f"the attempt card was {kind} before it finished; counted as a failed attempt"
    elif not _tampered(seen):  # never run a metric that is no longer the frozen one
        try:
            after = measure(seen["metric"])
        except (OSError, ValueError, KeyError, TypeError) as caught:  # UnicodeDecodeError is a ValueError
            error = caught
    with _locked(path):
        record = _load(path)
        if _changed(record, seen) or (record.get("card") or {}).get("task") != card["task"]:
            return _dropped(record)
        _account(record, cost, seconds)
        slots = len(record["wakes"])
        verdict = "failed" if kind else "paused"
        tampered = None if kind else _tampered(record)  # again: the record or metric may have changed meanwhile
        if tampered:
            kind, reason = "tampered", tampered
        elif kind is None and error is None:
            try:
                verdict = _judge(record, card["before"], cost, after)
                if verdict == "worse":
                    kind, verdict, reason = "worse", "paused", "metric got worse; the person decides whether to undo it"
                else:
                    _hold_budget(record, cost)
            except (ValueError, KeyError, TypeError) as caught:
                error = caught
        if error is not None and kind is None:
            kind, verdict, reason = "settle_error", "paused", f"settlement failed: {type(error).__name__}"
        if kind in ("tampered", "settle_error", "worse"):  # a card taken off the board is counted, not paused
            record.update(state="paused", paused_reason=reason, paused_kind=kind)
            n, undo = record["attempts"], f" To undo that change: git revert {commit}." if isinstance(
                commit, str) and _SHA.fullmatch(commit) else ""
            files = f" Changed files: {', '.join(edited) or 'none reported'}."
            text = _paused_text(record, {
                "worse": lambda: (f"attempt {n} did not change the value (still {after:g})." if after == card["before"]
                                  else f"attempt {n} made the value worse ({card['before']:g} to {after:g}).")
                + files + undo,
                "tampered": lambda: reason,
                "settle_error": lambda: f"the result of attempt {n} could not be measured."}[kind]())
            if len(record["wakes"]) == slots:  # one pause, one wake slot: _judge may have taken it (two_discards)
                wake(record, "permission")
            if len(record["wakes"]) > slots:
                _tell(record, text)
        record.pop("card", None)
        record.setdefault("settled", []).append({"task": card["task"], "verdict": verdict, "kind": kind,
                                                 "reason": reason if kind in ("deleted", "archived") else None,
                                                 "card_status": status, "after": after, "edited": edited,
                                                 "commit": commit if isinstance(commit, str) else None})
        _save(path, record)
    out = {"wakeAgent": False, "settled": verdict, "state": record["state"]}
    return dict(out, stopJob=True, reason=record.get("paused_reason")) if record["state"] == "paused" else out


def _start_attempt(path: str | Path, out: dict) -> dict:
    """Drift: under the lock, check state, attempts, time and money again, then reserve attempt n in the record.
    The card is created after the lock is released, and its id stored under the lock again (`_store_card`)."""
    with _locked(path):
        record = _load(path)
        if record["state"] != "active" or record.get("card") or record.get("approving"):
            return _dropped(record)
        if _spent(record):
            _end(record, "budget_out")
            _save(path, record)
            return {"wakeAgent": False, "stopJob": True, "state": "budget_out", "value": out["value"]}
        if record["budget_usd"] is not None:  # what the approval card promised: held while cost is unrecorded
            return _pause(path, record, "a money limit is set but Kanban records no cost, so no attempt starts",
                          "money_unrecorded", text=_paused_text(
                              record, f"it has a ${record['budget_usd']:.2f} money limit, but the task board does not "
                              "record what attempts cost, so the limit cannot be kept. Nothing was started.",
                              "send the goal again with an attempt or time limit instead (for example: at most 2 "
                              "attempts, 20 minutes)"))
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
            return _pause(path, record, str(error), "key_taken", text=_paused_text(
                record, f"the task board already has a card ({error.args[0]}) under the name kept for attempt "
                f"{card['n']}, and this outcome did not create it. Nothing was started."))
    task = made.get("task")
    if task is None:
        return {"wakeAgent": False, "waiting": f"attempt {card['n']} is being opened"}
    with _locked(path):
        record = _step(_load, path, honour_stop=False)[0]  # damaged: read as absent, the card is ended below
        fields = _fields(record)
        if (fields["state"] == "active" and not _marker(path).exists()
                and (fields["card"] or {}).get("nonce") == card.get("nonce")):
            if fields["card"]["task"] != task:
                record["card"].update(made, task=task)
                _save(path, record)
            return dict(out, card=task)
    # the outcome moved on while the card was being made: end the card, proved against the record it was made for;
    # if that fails, the reservation stays in the record, so a second stop finds the card again through _our_task
    _step(_end_attempt, _fields(seen), dict(_fields(seen)["card"], task=task))
    return _dropped({"state": "stopped" if _marker(path).exists() else fields["state"]})


def cron_tick(path: str | Path, hand_back: bool = False) -> dict:
    """The no_agent cron body. Settles a finished card (keep or ask), otherwise ticks; drift opens one card.

    A stopped outcome (its marker) does nothing and sends nothing, even when its record cannot be read. A write that
    a final state refuses (`StaleRecord`) is dropped quietly. A metric that fails or times out, or a lock that cannot
    be had in time, is a quiet result naming the error: a traceback on stdout would wake the agent."""
    try:
        return _send(path, _cron_tick(path), hand_back)
    except Stopped:
        return {"wakeAgent": False, "stopJob": True, "state": "stopped"}
    except StaleRecord as error:
        return {"wakeAgent": False, "dropped": str(error)}
    except (ValueError, OSError) as error:  # metric did not exit 0 or timed out; TimeoutError is an OSError
        return {"wakeAgent": False, "error": f"{type(error).__name__}: {error}"}


def _send(path: str | Path, out: dict, hand_back: bool) -> dict:
    """The first message waiting in the record's outbox goes out with this tick's output, so order is kept: the cron
    script prints it, Hermes delivers a no_agent script's stdout to the approving chat, and the script hands back the
    entry's id (`handed_over`), which alone removes it. Until then it is claimed; a claim older than _RECOVER_AFTER is
    a tick that died first, so it is sent again. A script written before ids (no `hand_back`) cannot hand it back:
    its entry goes when it is printed the second time, so it is sent once or twice, never lost or sent endlessly."""
    if '"outbox"' not in Path(path).read_text(encoding="utf-8"):
        return out  # the quiet tick: no lock, no write
    with _locked(path):
        record = _load(path)
        box = record.get("outbox") or [{}]
        entry = box[0]
        if not entry or time.time() - (entry.get("claimed") or 0) < _RECOVER_AFTER or open_goals.hold_back():
            return out
        entry.update(claimed=time.time(), sends=entry.get("sends", 0) + 1)
        if not hand_back and entry["sends"] > 1:
            _drop(record, entry["id"])
        _save(path, record)
    return dict(out, wakeAgent=True, message=entry["text"], **({"sent": entry["id"]} if hand_back else {}))


def _drop(record: dict, sent: object) -> bool:
    """Remove the waiting entry with id `sent`, and nothing else; True when there was one."""
    box = record.get("outbox") or []
    rest = [entry for entry in box if entry.get("id") != sent]
    if rest:
        record["outbox"] = rest
    else:
        record.pop("outbox", None)
    return len(rest) < len(box)


def handed_over(path: str | Path, sent: object = None) -> None:
    """The cron script printed and flushed the entry with id `sent`: remove that entry, and only it. Anything else
    (an id no longer waiting from a late or repeated hand-over, or what a script from before ids passes) changes
    nothing. Whether Hermes then delivers it cannot be seen from the script (Hermes sends after the script exits); a
    failed send is Hermes' `last_delivery_error`. If this write fails, the claim expires and it is sent once more."""
    try:
        with _locked(path):
            record = _load(path, honour_stop=False)
            if _drop(record, sent):
                _save(path, record)
    except (OSError, ValueError):  # lock timeout, unreadable record: the resend path covers it
        pass


def _cron_tick(path: str | Path) -> dict:
    seen = _load(path)
    if _fields(seen)["id"] != Path(path).stem:
        raise ValueError("the record is not this outcome's")
    card = seen.get("card")
    if seen["state"] == "active" and card:
        if card.get("task") is None:  # reserved, no card id stored: another check is opening it, or it crashed
            stale = time.time() - float(card.get("opened") or 0) > _RECOVER_AFTER
            return _store_card(path, seen, {"wakeAgent": False}, create=stale)
        return _settle_card(path, seen, card)
    out = tick(path)
    return _start_attempt(path, out) if out.get("drift") else out
