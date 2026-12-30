"""Cron jobs that keep failing get diagnosed and reported (`cron_repair: on`), from the `omh-goals` loop.

Two failed runs in a row file one `stewardship` card: a worker finds the root cause and changes nothing, and the
owner of the job (the Bot Chat it delivers to, else the main bot) decides. A run that works dismisses an open card.
No model in detection and no new schedule: `look` calls `tend`.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from . import card_contract, stewardship
from .iso_datetime import strict_fromisoformat
from .memory_state_files import state_file_lock

logger = logging.getLogger(__name__)

_FAILURES = 2


def _owner(home: Path, job: dict[str, Any]) -> stewardship.Owner | None:
    from cron import scheduler_delivery

    for target in scheduler_delivery._resolve_delivery_targets(job, for_failure=True):
        if str(target.get("platform") or "").lower() == "bot-chat":
            if owner := stewardship.bot(home, str(target.get("chat_id") or "")):
                return owner
    lane = scheduler_delivery._delivery_lane_value(job, for_failure=True)
    parts = lane if isinstance(lane, (list, tuple)) else str(lane or "").split(",")
    for raw in parts:
        kind, _, profile = str(raw).strip().partition(":")
        if kind.lower() == "bot-chat" and (owner := stewardship.bot(home, profile)):
            return owner
    return stewardship.bot(home)


def tend(home: Path, now: float) -> list[str]:
    """One line for every card filed or dismissed."""
    if card_contract.setting(home, "cron_repair") not in {"on", "true", "yes", "1"} or stewardship.quiet(home, now):
        return []  # quiet hours too: an owner's reply to a report may ring the person's phone
    try:
        with state_file_lock(home / f"{stewardship.BY}-cron"):
            return _look(home, now)
    except TimeoutError:
        return ["- cron repair: another look is running"]


def _look(home: Path, now: float) -> list[str]:
    from cron import jobs
    from hermes_cli import kanban_db, kanban_db_connect

    lines: list[str] = []
    with kanban_db_connect.connect_closing(board="default") as conn:
        lines += stewardship.recover_parked(conn, home, prefix=f"{stewardship.PREFIX}cron:")
        legacy_running: set[str] = set()
        legacy_prefix = stewardship.LEGACY_CRON_PREFIX
        for card in conn.execute(
            "SELECT id, status, idempotency_key FROM tasks WHERE substr(idempotency_key, 1, ?) = ? "
            "AND status NOT IN ('done', 'archived')",
            (len(legacy_prefix), legacy_prefix),
        ).fetchall():
            if card["status"] == "running":
                parts = str(card["idempotency_key"] or "").split(":", 2)
                if len(parts) >= 2 and parts[1]:
                    legacy_running.add(parts[1])
            elif kanban_db.archive_task(conn, card["id"]):
                lines.append(f"- {card['id']}: retired legacy cron repair card")
        for job in jobs.list_jobs():  # enabled ones: a paused or removed job is the person's choice
            try:
                lines += _job(conn, home, job, job["id"] in legacy_running)
            except stewardship.ERRORS as err:
                logger.warning("omh: cron repair skipped job %s (%s)", job.get("id"), err)
                if not stewardship.TRANSIENT.search(str(err)):
                    lines.append(f"- cron repair: job {job.get('id')} failed ({str(err)[:200]})")
        if not stewardship.on(home):  # stewardship chases every report; without it, repair chases its own
            lines += stewardship.unheard(conn, home, now, prefix=f"{stewardship.PREFIX}cron:")
    return lines


def _job(conn: Any, home: Path, job: dict[str, Any], guarded: bool) -> list[str]:
    from cron import executions
    from hermes_cli import kanban_db

    lines: list[str] = []
    runs = [run for run in executions.list_executions(job_id=job["id"], limit=200) if run["status"] in ("completed", "failed")
            and run.get("error") != "Fire claim was not acquired"]  # refused before it was dispatched
    if not runs:
        return lines
    name, prefix = job.get("name") or job["id"], f"{stewardship.PREFIX}cron:{job['id']}:"
    cards = conn.execute("SELECT id, status, created_at FROM tasks WHERE substr(idempotency_key, 1, ?) = ?", (len(prefix), prefix)).fetchall()
    if runs[0]["status"] == "completed":
        for card in cards:
            if card["status"] not in ("done", "archived", "running") and kanban_db.archive_task(conn, card["id"]):
                lines.append(f"- {name}: runs again, {card['id']} dismissed")
        return lines
    failed = runs[:next((i for i, run in enumerate(runs) if run["status"] == "completed"), len(runs))]
    good = next((_at(run) for run in runs if run["status"] == "completed"), 0.0)  # 0: no good run in sight
    # Errors that clear up by themselves need one more run in a row to count as persisting.
    needs = _FAILURES + all(bool(stewardship.TRANSIENT.search(str(run.get("error") or ""))) for run in failed)
    if guarded or len(failed) < needs or any(card["created_at"] >= good for card in cards):
        return lines  # one report for one streak, also once it is done or dismissed
    error = str(failed[0].get("error") or "none recorded")[:600]
    if task := stewardship.report(
            conn, home, prefix + failed[-1]["id"], f"Failing cron job: {name}",  # one card for one streak
            f"find the root cause of the repeated failure of cron job {job['id']} ({name}). Do not run it.",
            f"the last {len(failed)} finished runs failed; script: {job.get('script') or 'none'}\n"
            f"newest error: {error}\nrun ledger: {home / 'cron' / 'executions.db'}", _owner(home, job)):
        lines.append(f"- {name}: failed {len(failed)} times, filed {task}")
    return lines


def _at(run: dict[str, Any]) -> float:
    """When the run finished; 0 when the ledger does not say."""
    try:
        return strict_fromisoformat(str(run.get("finished_at"))).timestamp()
    except ValueError:
        return 0.0
