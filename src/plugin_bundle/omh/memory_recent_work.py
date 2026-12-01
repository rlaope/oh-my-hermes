"""A short "Recent work" section for a session's first pack: the episodes approved today and yesterday.

A new session opened knowing what memory changed (``memory_session_digest``
counts it) but not what the operator had been doing. Episode records already
carry that -- one line per piece of work, approved when it was captured -- so
the first pack of a session lists the newest of them, one line each.

What is listed:

- approved ``episode`` records only; facts, decisions, lessons and procedures
  are recall's business;
- approved on today's or yesterday's calendar date in the profile's time zone
  (``timezone`` in the profile ``config.yaml``, else ``HERMES_TIMEZONE``, else
  the machine's local zone), never the UTC date: a record approved at 23:30 the
  evening before is yesterday's, whatever UTC says;
- only records the caller passes as live: the provider passes the ones its
  recall selection judged eligible under this render's lens, so a retired,
  superseded, expired or out-of-scope record never appears, and not the ones
  the records section already shows in full;
- newest first, at most ``RECENT_WORK_MAX_ITEMS`` lines of date and summary
  (cut to ``RECENT_WORK_SUMMARY_CHARS``), then one ``+N more`` line.

Stdlib only; vendored in the bundle because it runs inside the Hermes process.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, tzinfo
import os
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import runtime_paths
from .memory_session_digest import stamp_epoch

RECENT_WORK_RECORD_TYPE = "episode"
RECENT_WORK_MAX_ITEMS = 5
RECENT_WORK_SUMMARY_CHARS = 160
# Five lines of a date and a 160-character summary (escaping can lengthen one),
# the sentence, the tags and the "+N more" line: about 1,150 characters at most.
# A section that would exceed this drops its last lines until it fits.
RECENT_WORK_RENDER_BUDGET_CHARS = 1_200
RECENT_WORK_INSTRUCTION = (
    "Episodes approved in OMH memory today and yesterday (local time), newest first. "
    "Background only: mention one if it bears on the user's message; otherwise leave them out."
)


def profile_timezone(hermes_home: str | Path | None) -> tzinfo | None:
    """The profile's configured zone, as Hermes resolves it; None means the machine's local zone.

    The profile's own ``config.yaml`` ``timezone`` comes first: under Hermes'
    multiplexed gateway ``HERMES_TIMEZONE`` holds the default profile's zone,
    not this one's. A name this machine cannot resolve (no tz database on
    Windows) falls back to local time, as Hermes does.
    """
    name = ""
    if hermes_home is not None:
        try:
            text = (Path(hermes_home).expanduser() / "config.yaml").read_text(encoding="utf-8")
            name = (runtime_paths.config_scalar_text(text, ("timezone",)) or "").strip()
        except (OSError, ValueError, runtime_paths.RuntimeBindingError):
            name = ""
    name = name or os.environ.get("HERMES_TIMEZONE", "").strip()
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def local_day(epoch: float, tz: tzinfo | None) -> date | None:
    """The calendar date of ``epoch`` in ``tz`` (the machine's zone when None); None when unrepresentable."""
    try:
        moment = datetime.fromtimestamp(epoch, tz=tz) if tz is not None else datetime.fromtimestamp(epoch).astimezone()
    except (OverflowError, ValueError, OSError):
        return None
    return moment.date()


def select_recent_episodes(
    records: Iterable[dict[str, Any]],
    *,
    now: datetime,
    tz: tzinfo | None,
    live_ids: set[str] | frozenset[str],
    shown_ids: set[str] | frozenset[str] = frozenset(),
) -> list[tuple[date, str]]:
    """``(local date, summary)`` for every live episode approved today or yesterday, newest first."""
    today = local_day(now.timestamp(), tz)
    if today is None:
        return []
    days = {today, today - timedelta(days=1)}
    found: list[tuple[float, str, date, str]] = []
    seen: set[str] = set()
    for record in records:
        record_id = str(record.get("record_id", "") or "")
        if not record_id or record_id in seen or record_id not in live_ids or record_id in shown_ids:
            continue
        seen.add(record_id)
        if str(record.get("record_type", "") or "") != RECENT_WORK_RECORD_TYPE or record.get("superseded_by"):
            continue
        epoch = stamp_epoch(record.get("approved_at"))
        day = local_day(epoch, tz) if epoch is not None else None
        summary = " ".join(str(record.get("summary", "") or "").split())
        if epoch is None or day is None or day not in days or not summary:
            continue
        found.append((epoch, record_id, day, summary))
    found.sort(key=lambda item: (-item[0], item[1]))
    return [(day, summary) for _epoch, _record_id, day, summary in found]


def render_recent_work(episodes: list[tuple[date, str]]) -> str:
    """One ``<recent_work>`` section, or "" when there is nothing to list."""
    if not episodes:
        return ""
    lines = [f"- {day.isoformat()} {_line(summary)}" for day, summary in episodes[:RECENT_WORK_MAX_ITEMS]]

    def text(shown: list[str]) -> str:
        more = len(episodes) - len(shown)
        tail = [f"+{more} more"] if more else []
        return "\n".join(["<recent_work>", RECENT_WORK_INSTRUCTION, *shown, *tail, "</recent_work>"])

    while lines and len(text(lines)) > RECENT_WORK_RENDER_BUDGET_CHARS:
        lines.pop()
    return text(lines) if lines else ""


def _line(summary: str) -> str:
    cut = summary if len(summary) <= RECENT_WORK_SUMMARY_CHARS else summary[: RECENT_WORK_SUMMARY_CHARS - 1].rstrip() + "…"
    return cut.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


__all__ = [
    "RECENT_WORK_INSTRUCTION",
    "RECENT_WORK_MAX_ITEMS",
    "RECENT_WORK_RENDER_BUDGET_CHARS",
    "RECENT_WORK_SUMMARY_CHARS",
    "local_day",
    "profile_timezone",
    "render_recent_work",
    "select_recent_episodes",
]
