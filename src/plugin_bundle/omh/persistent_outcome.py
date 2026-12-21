"""Persistent Outcome v1 (spike): one approval card, a frozen metric, a no-model clock, script keep/revert.

The model only drafts the metric command. Every decision below is code.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import time

from . import persistent_background, persistent_input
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


def approve(card: dict, home: str | Path) -> Path:
    """Persist the outcome record. Nothing runs before this; the record freezes the yardstick.

    The terms must still be the ones rendered under this id, and the frozen files the ones measured."""
    if card.get("id") != _card_id(card) or _tampered(card):
        raise ValueError("card terms or frozen files changed after the card was shown; a new card is needed")
    record = dict(card, state="active", spent_usd=0.0, spent_seconds=0.0, attempts=0, discards=0, wakes=[], ticks=0,
                  gate={"command": "sh " + card["metric"], "timeout_seconds": 60, "max_retries": 0})
    path = Path(home) / "runtime" / "persistent" / "outcomes" / (card["id"] + ".json")
    if path.exists():
        raise ValueError("already approved; a new budget or target needs a new card")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, sort_keys=True), encoding="utf-8")
    return path


def amend(path: str | Path, **changes) -> None:
    """Budget and target never widen silently."""
    if {"budget_usd", "target", "direction", "frozen", "max_attempts", "max_minutes"} & set(changes):
        raise PermissionError("changing budget, target or frozen paths needs a new approval card")


def _load(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _save(path: str | Path, record: dict) -> None:
    Path(path).write_text(json.dumps(record, sort_keys=True), encoding="utf-8")


def met(record: dict, value: float) -> bool:
    return value >= record["target"] if record["direction"] == "at_least" else value <= record["target"]


def wake(record: dict, event: str) -> bool:
    """Message the user only for the four events, at most WAKE_CAP times, recorded before send."""
    if event not in WAKE_EVENTS or len(record["wakes"]) >= WAKE_CAP:
        return False
    record["wakes"].append({"event": event, "at": time.time()})
    return True


def tick(path: str | Path) -> dict:
    """The cron job body (no_agent script). In band -> wakeAgent false; terminal -> stop, never fire again."""
    record = _load(path)
    if record["state"] != "active":
        return {"wakeAgent": False, "stopJob": True, "state": record["state"]}
    reason = _tampered(record)
    if reason:
        return _pause(path, record, reason)
    value = measure(record["metric"])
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


def _pause(path: str | Path, record: dict, reason: str) -> dict:
    record["state"] = "paused"
    record["paused_reason"] = reason
    wake(record, "permission")
    _save(path, record)
    return {"wakeAgent": False, "stopJob": True, "state": "paused", "reason": reason}


def stop(path: str | Path) -> None:
    record = _load(path)
    record["state"] = "stopped"
    _save(path, record)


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
    """After the one bounded card: re-measure, then keep or revert by script. A one-shot target met here ends it."""
    record = _load(path)
    _account(record, recorded_usd, seconds)
    verdict = _judge(record, before, recorded_usd, measure(record["metric"]) if after is None else after)
    _save(path, record)
    return verdict


def _account(record: dict, recorded_usd: float | None, seconds: float) -> None:
    """Count one finished attempt and what it spent. Called once per attempt, before anything can fail."""
    record["attempts"] += 1
    record["spent_usd"] += recorded_usd or 0.0
    record["spent_seconds"] = record.get("spent_seconds", 0.0) + max(0.0, float(seconds))


def _judge(record: dict, before: float, recorded_usd: float | None, after: float) -> str:
    """Keep or revert by the metric, in memory; the caller saves the record once."""
    record["last"] = after
    better = after > before if record["direction"] == "at_least" else after < before
    verdict = "keep" if better else "revert"
    record["discards"] = 0 if better else record["discards"] + 1
    if better and met(record, after) and not record.get("hold"):
        record["state"] = "met"  # same terminal rule as tick: a met one-shot outcome never opens another card
        wake(record, "target_met")
    if record["discards"] >= 2:
        record["state"] = "paused"
        wake(record, "two_discards")
    if record["state"] == "active" and budget_hold(record, 0.0 if recorded_usd is not None else None):
        record["state"] = "budget_out"
        wake(record, "budget_out")
    return verdict


# ---- wiring: parse -> card -> confirm gate -> cron (no_agent tick) -> Kanban bounded card -> keep/revert ----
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
    script.write_text(spec["metric"].strip() + "\n", encoding="utf-8")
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
print(json.dumps(po.cron_tick({record!r})))
"""


def decide(home: str | Path, card_id: str, choice: str, *, schedule: str = "every 1m") -> str:
    """The confirm gate. Reject leaves nothing behind; approve freezes the record and registers a no_agent job."""
    pending = _dir(home) / "pending" / (str(card_id) + ".json")
    if not re.fullmatch(r"[0-9a-f]{16}", card_id or "") or not pending.is_file():
        return "No pending outcome card with that id. Nothing changed."
    if choice == "reject":
        pending.unlink()
        return f"Outcome {card_id} rejected. Nothing scheduled."
    path = approve(json.loads(pending.read_text(encoding="utf-8")), home)
    tick_script = Path(home) / "scripts" / f"omh-outcome-{card_id}.py"
    tick_script.parent.mkdir(parents=True, exist_ok=True)
    tick_script.write_text(_TICK_SCRIPT.format(bundle=str(Path(__file__).resolve().parent), record=str(path)),
                           encoding="utf-8")
    job = _cron(action="create", schedule=schedule, name=f"omh-outcome-{card_id}", script=tick_script.name,
                no_agent=True, deliver="local")
    if not job.get("success"):
        stop(path)
        return f"Outcome {card_id} approved but the cron job was refused: {job.get('error')}. Stopped."
    record = _load(path)
    record["job_id"] = job["job_id"]
    _save(path, record)
    pending.unlink()
    return f"Outcome {card_id} approved. No-model check {schedule} (cron job {job['job_id']})."


def stop_outcome(home: str | Path, card_id: str) -> str:
    path = _dir(home) / (str(card_id) + ".json")
    if not re.fullmatch(r"[0-9a-f]{16}", card_id or "") or not path.is_file():
        return "No outcome with that id. Nothing changed."
    stop(path)
    job = _load(path).get("job_id")
    removed = bool(job) and _cron(action="remove", job_id=job).get("success", False)
    return f"Outcome {card_id} stopped{'; cron job removed' if removed else ''}."


def handle(home: str | Path, action: str, arg: str) -> str:
    """Entry for the admitted /persistent outcome controls (gateway _redeem)."""
    if action == "outcome":
        card = card_for(home, arg, draft(arg))
        return render(card) if card else "That message states no checkable outcome. Nothing changed."
    if action in ("approve", "reject"):
        return decide(home, arg, action)
    return stop_outcome(home, arg)


def _snapshot(record: dict) -> dict:
    """Byte-exact pre-attempt image of every work path (base64 of the raw bytes, so the JSON record holds any
    encoding or line ending unchanged); None = absent, so a file the attempt creates is undone too."""
    return {p: None if (raw := _current(p)) is None else base64.b64encode(raw).decode("ascii")
            for p in record.get("work", [])}


def _current(path: str) -> bytes | None:
    """Raw bytes, never decoded: a CRLF or UTF-16 save by the user is a different file, not the same text."""
    return Path(path).read_bytes() if Path(path).is_file() else None


def _sha(raw: bytes | None) -> str | None:
    return None if raw is None else hashlib.sha256(raw).hexdigest()


def _revert(record: dict, snapshot: dict, edited: list[str], written: object) -> str:
    """Undo only the attempt's own diff: restore what it modified, delete what it created.

    Ownership must be provable or nothing is touched ("revert_refused", the caller pauses): an undeclared
    work file that moved, a declared path outside the work scope, or a declared path whose content hash is
    not the one recorded at the attempt's end (completion metadata "written_sha256"; null = it deleted the
    file). A timestamp is never the proof: a rename keeps the older mtime of the file moved in.

    All or nothing, on raw bytes: every file of the rollback set is read and checked before any byte is written,
    every declared end hash is checked before no-ops are filtered out, and the restored images are staged next to
    their targets first, so one mismatch or one failed write leaves every file exactly as it is."""
    work, edited = set(record.get("work", [])), set(edited)
    if edited - work or not isinstance(written, dict):
        return "revert_refused"
    before = {p: None if snapshot.get(p) is None else base64.b64decode(snapshot[p], validate=True) for p in work}
    now = {p: _current(p) for p in work}
    if any(now[p] != before[p] for p in work - edited) or any(
            p not in written or written[p] != _sha(now[p]) for p in edited):
        return "revert_refused"
    undo = [p for p in sorted(edited) if now[p] != before[p]]
    staged = []
    try:
        for path in undo:
            if before[path] is not None:
                temp = Path(path).with_name(f".{Path(path).name}.omh-revert")
                staged.append((temp, path))
                temp.write_bytes(before[path])
                if now[path] is not None:
                    os.chmod(temp, Path(path).stat().st_mode & 0o7777)
    except OSError:
        for temp, _ in staged:
            temp.unlink(missing_ok=True)
        raise
    for temp, path in staged:
        os.replace(temp, path)
    for path in undo:
        if before[path] is None:
            Path(path).unlink()
    return "revert"


def _open_card(path: str | Path, record: dict, value: float) -> dict:
    """On drift: ONE bounded Kanban card, capped by the approved Outcome budget."""
    from hermes_cli import kanban_db, kanban_db_connect  # Hermes host modules, not bundle siblings
    money = None if record["budget_usd"] is None else record["budget_usd"] - record["spent_usd"]
    caps = persistent_background.outcome_limits(Path(path).parents[3], money)
    seconds = caps["minutes"] * 60
    if record.get("max_minutes"):  # the remaining wall time in seconds, never rounded up to a whole minute
        seconds = min(seconds, record["max_minutes"] * 60 - record.get("spent_seconds", 0.0))
    n = record["attempts"] + 1
    body = (f"Bounded Outcome attempt {n}/{record['max_attempts']}. Objective: {record['objective']}\n"
            f"Metric (frozen, do not edit): sh {record['metric']} -> now {value:g}, want {record['direction']} "
            f"{record['target']:g}. Edit only: {', '.join(record['work'])}. Make one change, then complete the "
            f'task with metadata {{"changed_files": [<each file you edited>], "written_sha256": {{"<file>": '
            f'"<sha256 of its content as you leave it, or null if you deleted it>"}}}}; an undeclared edit, or one '
            f"whose hash no longer matches, is never reverted.")
    # No max_retries=0: Hermes trips its breaker on the first crash at 0, so one worker crash after a landed
    # edit blocked the card (t_2e864d76). A crash retry is the same attempt; the Outcome budget bounds the work.
    with kanban_db_connect.connect_closing() as conn:
        task = kanban_db.create_task(conn, title=f"OMH Outcome {record['id'][:8]} attempt {n}", body=body,
                                     assignee="default", workspace_kind="scratch",
                                     max_runtime_seconds=max(1, int(seconds)),
                                     idempotency_key=f"omh-outcome-{record['id']}-{n}")
    return {"task": getattr(task, "id", task), "before": value, "snapshot": _snapshot(record), "opened": time.time()}


def _card_state(task_id: str, opened: float | None = None) -> tuple[str, float | None, float, list[str], object]:
    """Status, recorded cost (Kanban rows carry none: None), the card's wall seconds, the files its last
    run declared it changed (completion metadata "changed_files"), and their content hashes at the attempt's
    end (completion metadata "written_sha256", unvalidated: _revert refuses anything that does not match)."""
    from hermes_cli import kanban_db, kanban_db_connect  # Hermes host modules, not bundle siblings
    with kanban_db_connect.connect_closing() as conn:
        task = kanban_db.get_task(conn, task_id)
        run = kanban_db.latest_run(conn, task_id)
    start = getattr(task, "started_at", None) or opened or time.time()
    ended = getattr(task, "completed_at", None) or getattr(run, "ended_at", None)
    end = ended or time.time()
    meta = getattr(run, "metadata", None)
    edited = meta.get("changed_files") if isinstance(meta, dict) else None
    edited = [str(p) for p in edited if isinstance(p, str)] if isinstance(edited, list) else []
    written = meta.get("written_sha256") if isinstance(meta, dict) else None
    return getattr(task, "status", "unknown"), None, max(0.0, float(end) - float(start)), edited, written


def _settle_card(path: str | Path, record: dict, card: dict, status: str, cost: float | None, seconds: float,
                 edited: list[str], written: object) -> dict:
    """Total settlement of one finished card: the attempt is counted once, and the count, the verdict, the card's
    retirement and any pause land in ONE save. A read, decode or OS error pauses with a typed reason."""
    _account(record, cost, seconds)
    kind = reason = after = None
    try:
        reason = _tampered(record)
        if reason:  # never settle against an edited metric or widened terms: the measurement is not trusted
            kind, verdict = "tampered", "paused"
        else:
            after = measure(record["metric"])
            verdict = _judge(record, card["before"], cost, after)
            if verdict == "revert":
                verdict = _revert(record, card["snapshot"], edited, written)
            if verdict == "revert_refused":
                kind, reason = "revert_refused", "work files changed outside the attempt"
    except (OSError, ValueError, KeyError, TypeError) as error:  # UnicodeDecodeError and bad base64 are ValueError
        kind, verdict, reason = "settle_error", "paused", f"settlement failed: {type(error).__name__}"
    if kind and (kind != "revert_refused" or record["state"] == "active"):
        record.update(state="paused", paused_reason=reason, paused_kind=kind)
        wake(record, "permission")
    record.pop("card", None)
    record.setdefault("settled", []).append({"task": card["task"], "verdict": verdict, "kind": kind,
                                             "card_status": status, "after": after, "edited": edited})
    _save(path, record)
    out = {"wakeAgent": False, "settled": verdict, "state": record["state"]}
    return dict(out, stopJob=True, reason=record.get("paused_reason")) if record["state"] == "paused" else out


def cron_tick(path: str | Path) -> dict:
    """The no_agent cron body. Settles a finished card (keep/revert), otherwise ticks; drift opens one card."""
    record = _load(path)
    card = record.get("card")
    if record["state"] == "active" and card:
        if any(done.get("task") == card["task"] for done in record.get("settled", [])):
            record.pop("card")  # this attempt was already counted: retire the card, never count it again
            _save(path, record)
            return {"wakeAgent": False, "settled": "already", "state": record["state"]}
        status, cost, seconds, edited, written = _card_state(card["task"], card.get("opened"))
        if status not in ("done", "archived", "blocked", "failed"):
            return {"wakeAgent": False, "waiting": card["task"]}
        return _settle_card(path, record, card, status, cost, seconds, edited, written)
    out = tick(path)
    if out.get("drift"):
        record = _load(path)
        record["card"] = _open_card(path, record, out["value"])
        _save(path, record)
        out["card"] = record["card"]["task"]
    return out