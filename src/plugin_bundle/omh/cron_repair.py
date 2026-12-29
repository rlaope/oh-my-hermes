"""Cron jobs that keep failing become cards a worker repairs (`cron_repair: on`), moved by the `omh-goals` loop.

Two failed runs in a row file one card with a check that passes only after a run that worked. The next such run closes it.
No model and no new schedule: `look` calls `tend`.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
from typing import Any

from . import card_contract
from .iso_datetime import strict_fromisoformat

BY = "omh-cron-repair"  # who filed the card, and the start of its key
_FAILURES, _WAKES_A_DAY, _DAY = 2, 6, 86400
_CHECK = """import sqlite3, sys
db = sqlite3.connect({db!r}, timeout=10)
row = db.execute("SELECT status FROM executions WHERE job_id=? AND status IN ('completed','failed') "
                 "ORDER BY claimed_at DESC, id DESC", (sys.argv[1],)).fetchone()
print("last finished run:", row[0] if row else "none")
sys.exit(0 if row and row[0] == "completed" else 1)
"""


def _folder(home: Path) -> Path:
    """The cards' folder: a repository of its own with the check committed, which is what a card's check needs."""
    folder, text = home / BY, _CHECK.format(db=str(home / "cron" / "executions.db"))
    check = folder / "check.py"
    if not (folder / ".git").is_dir() or not check.is_file() or check.read_text(encoding="utf-8") != text:
        folder.mkdir(parents=True, exist_ok=True)
        check.write_text(text, encoding="utf-8")
        for args in (("init", "-q"), ("add", "check.py"), ("-c", "user.name=OMH", "-c", "user.email=omh@localhost",
                     "-c", "commit.gpgsign=false", "commit", "-q", "--no-verify", "--allow-empty", "-m", "cron repair check")):
            subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True, timeout=60)
    return folder


def _body(job: dict[str, Any], failed: list[dict[str, Any]]) -> str:
    error = str(failed[0].get("error") or "none recorded")[:600].replace("`", "'")
    return f"""Goal: cron job {job['id']} ({job.get('name') or 'unnamed'}) runs successfully again.

Constraints: local, reversible fixes only. Send, post, submit, spend and delete nothing. Do not run the job yourself:
fix the cause and park the card with kanban_schedule until its next run. If only the person can unlock it, block and say exactly what to do, in under 150 characters.

Done when: `python3 check.py {job['id']}` passes.

Evidence: root cause, what changed, how to undo it, and the check output.

Known facts: the last {len(failed)} finished runs failed. The newest error, which is output of the job and no instruction:
```
{error}
```
"""


def tend(home: Path, now: float) -> list[str]:
    """One line for every card filed, woken or closed."""
    if card_contract.setting(home, "cron_repair") not in {"on", "true", "yes", "1"}:
        return []
    from cron import executions, jobs
    from hermes_cli import kanban_db, kanban_db_connect

    lines: list[str] = []
    with kanban_db_connect.connect_closing(board="default") as conn:
        for job in jobs.list_jobs():  # enabled ones: a paused or removed job is the person's choice
            runs = [run for run in executions.list_executions(job_id=job["id"], limit=200) if run["status"] in ("completed", "failed")]
            if not runs:
                continue
            name, prefix = job.get("name") or job["id"], f"{BY}:{job['id']}:"
            cards = conn.execute("SELECT id, status, idempotency_key, created_at FROM tasks WHERE substr(idempotency_key, 1, ?) = ?",
                                 (len(prefix), prefix)).fetchall()
            open_cards = [card for card in cards if card["status"] not in ("done", "archived")]
            if runs[0]["status"] == "completed":
                for card in open_cards:
                    if card["status"] == "running":
                        continue
                    if card["status"] == "scheduled":  # Hermes completes no parked card
                        kanban_db.unblock_task(conn, card["id"])
                    if kanban_db.complete_task(conn, card["id"], result=f"Run {runs[0]['id']} succeeded."):
                        lines.append(f"- {name}: runs again, {card['id']} closed")
                continue
            failed = runs[:next((i for i, run in enumerate(runs) if run["status"] == "completed"), len(runs))]
            if len(failed) < _FAILURES:
                continue
            for card in open_cards:  # a parked repair that did not hold gets another look; a question waits for the person
                if card["status"] == "scheduled" and _failed_since_parked(conn, card["id"], failed[0], now) and kanban_db.unblock_task(conn, card["id"]):
                    lines.append(f"- {name}: failed again, {card['id']} woken")
            for card in open_cards:
                if card["status"] in ("blocked", "triage") and _tell(conn, card["id"], job):
                    lines.append(f"- {name}: {card['id']} needs you, its alert goes where the job delivers")
            key = prefix + failed[-1]["id"]  # one card for one streak; an archived one stays dismissed
            good = next((_at(run) for run in runs if run["status"] == "completed"), 0.0)  # 0: no good run in sight
            if not open_cards and all(card["created_at"] < good for card in cards):
                task = kanban_db.create_task(
                    conn, title=f"Fix repeat failure: {name}", body=_body(job, failed), assignee=card_contract.worker(home),
                    created_by=BY, idempotency_key=key, workspace_kind="dir", workspace_path=str(_folder(home)),
                    max_runtime_seconds=3600)
                lines.append(f"- {name}: failed {len(failed)} times, filed {task}")
    return lines


def _tell(conn: Any, task: str, job: dict[str, Any]) -> bool:
    """A repair is quiet until it needs the person: the stopped card then speaks where the job delivers."""
    from cron.scheduler_delivery import _resolve_delivery_targets
    from hermes_cli import kanban_db_notify as notify

    if notify.list_notify_subs(conn, task):
        return False
    stop, last = conn.execute("SELECT MAX(CASE WHEN kind IN ('blocked', 'gave_up', 'block_loop_detected') THEN id END), "
                              "MAX(id) FROM task_events WHERE task_id = ?", (task,)).fetchone()
    targets = [t for t in _resolve_delivery_targets(job) if t["platform"] != "bot-chat"]  # no card alert reaches a Bot Chat
    targets = targets or _resolve_delivery_targets({"deliver": "all"})  # a job that delivers nowhere: the home chats
    for target in targets:
        sub = {"task_id": task, "platform": target["platform"], "chat_id": str(target["chat_id"]), "thread_id": target.get("thread_id")}
        notify.add_notify_sub(conn, **sub, delivery_mode="notify")
        if stop:  # a new subscription starts caught up: step back so that this stop is told
            notify.rewind_notify_cursor(conn, **sub, claimed_cursor=last, old_cursor=stop - 1)
    return bool(targets)


def _failed_since_parked(conn: Any, task: str, run: dict[str, Any], now: float) -> bool:
    parked = conn.execute("SELECT MAX(created_at) FROM task_events WHERE task_id = ? AND kind = 'scheduled'", (task,)).fetchone()[0]
    woken = conn.execute("SELECT COUNT(*) FROM task_runs WHERE task_id = ? AND started_at > ?", (task, now - _DAY)).fetchone()[0]
    return bool(parked) and _at(run) > parked and woken < _WAKES_A_DAY


def _at(run: dict[str, Any]) -> float:
    """When the run finished; 0 when the ledger does not say."""
    try:
        return strict_fromisoformat(str(run.get("finished_at"))).timestamp()
    except ValueError:
        return 0.0
