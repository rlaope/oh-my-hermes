"""Pure-Python consumer watch view, 10-source parity, and CLI formatter.

Mirrors the 10-source catalog, 4 consumer health states, silent-green reason
words, truthful `never_ran` subtext, and plain-language watch prompt builders
for `omh watches` and `omh hermes cron-proof --text`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

WATCH_SOURCES: Final[tuple[str, ...]] = (
    "slack",
    "discord",
    "github",
    "linear",
    "jira",
    "sentry",
    "notion",
    "gmail",
    "calendar",
    "obsidian",
)

WATCH_EVERY: Final[tuple[int, ...]] = (5, 15, 60)

CONSUMER_HEALTH_STATES: Final[tuple[str, ...]] = (
    "needs_action",
    "retrying_transient",
    "healthy_quiet",
    "paused",
)

HEALTH_FILTER_CHOICES: Final[tuple[str, ...]] = (
    *CONSUMER_HEALTH_STATES,
    "never_ran",
    "unreadable",
)

CONSUMER_HEALTH_LABELS: Final[dict[str, str]] = {
    "needs_action": "Needs your action",
    "retrying_transient": "Retrying transiently",
    "healthy_quiet": "Healthy & quiet",
    "paused": "Paused",
}

NEVER_RAN_SUBTEXT: Final = "No recorded runs yet"

PLATFORM_NAME: Final[dict[str, str]] = {
    "slack": "Slack",
    "discord": "Discord",
    "github": "GitHub",
    "linear": "Linear",
    "jira": "Jira",
    "sentry": "Sentry",
    "notion": "Notion",
    "gmail": "Gmail",
    "calendar": "Calendar",
    "obsidian": "Obsidian",
}


@dataclass(frozen=True, slots=True)
class WatchSourceMeta:
    source: str
    family: str
    label: str
    target_label: str
    target_placeholder: str
    what_placeholder: str


WATCH_SOURCE_META: Final[dict[str, WatchSourceMeta]] = {
    "slack": WatchSourceMeta(
        source="slack",
        family="channel_watch",
        label="Slack",
        target_label="Channel",
        target_placeholder="#og or the channel ID",
        what_placeholder="an outage or an error",
    ),
    "discord": WatchSourceMeta(
        source="discord",
        family="channel_watch",
        label="Discord",
        target_label="Channel",
        target_placeholder="#og or the channel ID",
        what_placeholder="an outage or an error",
    ),
    "github": WatchSourceMeta(
        source="github",
        family="pr_watch",
        label="GitHub PR/CI",
        target_label="Where / Target",
        target_placeholder="owner/repo or PR #",
        what_placeholder="CI fails or a review is requested",
    ),
    "linear": WatchSourceMeta(
        source="linear",
        family="api_watch",
        label="Linear",
        target_label="Where / Target",
        target_placeholder="Team or project",
        what_placeholder="an urgent issue is assigned",
    ),
    "jira": WatchSourceMeta(
        source="jira",
        family="api_watch",
        label="Jira",
        target_label="Where / Target",
        target_placeholder="Project key or filter",
        what_placeholder="a blocker ticket changes",
    ),
    "sentry": WatchSourceMeta(
        source="sentry",
        family="api_watch",
        label="Sentry",
        target_label="Where / Target",
        target_placeholder="Project slug",
        what_placeholder="a new spike or regression",
    ),
    "notion": WatchSourceMeta(
        source="notion",
        family="api_watch",
        label="Notion",
        target_label="Where / Target",
        target_placeholder="Page or database",
        what_placeholder="a page is updated",
    ),
    "gmail": WatchSourceMeta(
        source="gmail",
        family="google_watch",
        label="Gmail",
        target_label="Where / Target",
        target_placeholder="From, label, or query",
        what_placeholder="an email needs a reply",
    ),
    "calendar": WatchSourceMeta(
        source="calendar",
        family="google_watch",
        label="Calendar",
        target_label="Where / Target",
        target_placeholder="Calendar name",
        what_placeholder="an event is added or moved",
    ),
    "obsidian": WatchSourceMeta(
        source="obsidian",
        family="vault_watch",
        label="Obsidian",
        target_label="Where / Target",
        target_placeholder="Vault or folder path",
        what_placeholder="a note matches a tag",
    ),
}

_CHANNEL_CODES: Final[frozenset[str]] = frozenset(
    {
        "not_in_channel",
        "channel_not_found",
        "access_denied",
        "is_archived",
        "not_found",
        "missing_access",
        "missing_permissions",
        "unknown_channel",
    }
)

_TOKEN_CODES: Final[frozenset[str]] = frozenset(
    {
        "invalid_auth",
        "not_authed",
        "token_revoked",
        "token_expired",
        "account_inactive",
        "unauthorized",
        "token_rejected",
        "bad_token",
    }
)

_SCOPE_CODES: Final[frozenset[str]] = frozenset(
    {
        "missing_scope",
        "not_allowed_token_type",
    }
)

_OK_STATUSES: Final[frozenset[str]] = frozenset(
    {"ok", "success", "done", "completed", "delivered"}
)

_EVERY_MIN_RE: Final = re.compile(r"^every (\d{1,6})m$")
_STEP_RE: Final = re.compile(r"^\*/(\d{1,3})$")
_WEEKDAY_NAMES: Final[tuple[str, ...]] = (
    "Sunday",
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
)


def _every_minutes(minutes: int) -> str:
    if minutes > 0 and minutes % 1440 == 0:
        days = minutes // 1440
        return "every day" if days == 1 else f"every {days} days"
    if minutes > 0 and minutes % 60 == 0:
        return f"every {minutes // 60} h"
    return f"every {minutes} min"


def _cron_int(token: str, lo: int, hi: int) -> int | None:
    if not re.fullmatch(r"\d{1,2}", token):
        return None
    val = int(token)
    return val if lo <= val <= hi else None


def schedule_words(schedule: str) -> str:
    """Turn common Hermes schedule strings into plain English, else keep verbatim."""
    s = schedule.strip()
    if not s:
        return ""
    every_match = _EVERY_MIN_RE.match(s)
    if every_match:
        return _every_minutes(int(every_match.group(1)))
    fields = s.split()
    if len(fields) == 5:
        mi, hr, dom, mon, dow = fields
        step_mi = _STEP_RE.match(mi)
        if hr == "*" and dom == "*" and mon == "*" and dow == "*" and step_mi:
            return _every_minutes(int(step_mi.group(1)))
        step_hr = _STEP_RE.match(hr)
        if mi == "0" and dom == "*" and mon == "*" and dow == "*" and step_hr:
            return _every_minutes(int(step_hr.group(1)) * 60)
        m = _cron_int(mi, 0, 59)
        h = _cron_int(hr, 0, 23)
        if m is not None and h is not None:
            at = f"{h:02d}:{m:02d}"
            if dom == "*" and mon == "*":
                if dow == "*":
                    return f"every day at {at}"
                if dow == "1-5":
                    return f"weekdays at {at}"
                d = _cron_int(dow, 0, 7)
                if d is not None:
                    return f"every {_WEEKDAY_NAMES[d % 7]} at {at}"
            day = _cron_int(dom, 1, 31)
            if day is not None and dow == "*" and mon == "*":
                return f"day {day} of every month at {at}"
    return s


def build_watch_prompt(
    source: str,
    target: str,
    what: str,
    minutes: int = 5,
) -> str:
    """Build the plain-language New Watch prompt."""
    src = source.strip().lower()
    if src not in WATCH_SOURCE_META:
        raise ValueError(f"Unsupported watch source: {source!r}")
    if minutes <= 0:
        raise ValueError(f"Watch interval must be positive: {minutes!r}")
    clean_target = target.strip()
    clean_what = what.strip().rstrip(".。")
    every = schedule_words(f"every {minutes}m")
    if src in ("slack", "discord"):
        return (
            f"Watch {PLATFORM_NAME[src]} {clean_target} and tell me first "
            f"when a post is about: {clean_what}. Check {every}."
        )
    meta = WATCH_SOURCE_META[src]
    return (
        f"Watch {meta.label} ({clean_target}) and tell me when: "
        f"{clean_what}. Check {every}."
    )


def reason_words(
    code: str,
    *,
    platform: str = "",
    target: str = "",
    family: str = "",
) -> str:
    """Plain-language explanation for a silent-green or unreadable watch reason code."""
    clean_code = (code or "").strip().lower() or "failed"
    plat_key = platform.strip().lower()
    plat_name = PLATFORM_NAME.get(plat_key, platform.strip()) if plat_key else ""
    is_channel = (
        (not family and not plat_key)
        or family == "channel_watch"
        or plat_key in ("slack", "discord")
    )
    clean_target = target.strip()

    if clean_code == "not_found" and not is_channel:
        subject = clean_target or "that target"
        return (
            f"Could not find {subject}. "
            "Check that it still exists and the bot can see it."
        )
    if clean_code in _CHANNEL_CODES:
        if clean_target:
            return (
                f"The bot isn't in {clean_target}, or the channel is gone or private. "
                "Invite the bot there."
            )
        return (
            "The bot isn't in that channel, or it is gone or private. "
            "Invite the bot there."
        )
    if clean_code in _TOKEN_CODES:
        if plat_name:
            return f"The {plat_name} bot token was rejected. Set a new one in the bot's .env."
        return "The bot token was rejected. Update the token in the bot's settings."
    if clean_code in _SCOPE_CODES:
        return "The bot token lacks a permission it needs to read history (Slack: channels:history)."
    if clean_code == "no_token":
        if plat_name:
            return f"No {plat_name} bot token is set for this bot."
        return "No token is set for this source."
    if clean_code == "sign_in_expired":
        return "Sign-in expired. Sign in again for this bot."
    if clean_code == "not_signed_in":
        return "This bot isn't signed in yet. Sign in to connect it."
    if clean_code == "forbidden":
        return "Access was denied (forbidden). Check permissions for this source."
    if clean_code == "vault_missing":
        return "The Obsidian vault path is missing. Check the vault location."
    if clean_code == "folder_missing":
        return "The watched folder is missing. Check the folder path."
    if clean_code == "state_unreadable":
        return "The watch status file couldn't be read. Ask the bot to check it."
    if clean_code == "config":
        return "The watch's settings file is missing or broken. Ask the bot to set the watch up again."
    if clean_code == "symlink":
        return "The watch output path is a symlink and was refused for safety."
    if clean_code == "read_error":
        return "The watch output file could not be read."
    return "The last check failed. Ask the bot what went wrong."


def infer_watch_source(job: Mapping[str, Any]) -> tuple[str, str]:
    """Best-effort `(source, family)` inference from `monitor_script` or `name`."""
    script = str(job.get("monitor_script") or "").strip().lower()
    name = str(job.get("name") or "").strip().lower()
    haystack = f"{script} {name}"
    for src in WATCH_SOURCES:
        if src in haystack:
            return src, WATCH_SOURCE_META[src].family
    if script.startswith("channel_watch"):
        return "slack", "channel_watch"
    if script.startswith("pr_watch"):
        return "github", "pr_watch"
    if script.startswith("api_watch"):
        return "", "api_watch"
    if script.startswith("google_watch"):
        return "", "google_watch"
    if script.startswith("vault_watch"):
        return "obsidian", "vault_watch"
    return "", ""


def consumer_health_of(job: Mapping[str, Any]) -> str:
    """Map a cron-proof job record into one of the 4 consumer health states."""
    if job.get("enabled") is False or job.get("paused_at") or job.get("paused_reason"):
        return "paused"
    raw_health = str(job.get("health_state") or "").strip().lower()
    if raw_health == "paused":
        return "paused"
    if raw_health == "retrying_transient":
        return "retrying_transient"
    if raw_health in ("needs_action", "unreadable"):
        return "needs_action"
    if raw_health in ("healthy_quiet", "never_ran"):
        return "healthy_quiet"
    last_status = str(job.get("last_status") or "").strip().lower()
    if job.get("last_run_at") and last_status and last_status not in _OK_STATUSES:
        return "needs_action"
    if job.get("last_error"):
        return "needs_action"
    return "healthy_quiet"


def is_never_ran(job: Mapping[str, Any]) -> bool:
    """True when the local ledger has no recorded runs for this job."""
    raw_health = str(job.get("health_state") or "").strip().lower()
    if raw_health == "never_ran":
        return True
    return (
        not job.get("executions")
        and not job.get("last_run_at")
        and not job.get("last_status")
        and str(job.get("execution_state") or "") == "no_recorded_execution"
    )


def job_subtext(job: Mapping[str, Any]) -> str:
    """Return truthful single-line consumer subtext for a cron-proof job."""
    signal = job.get("monitor_signal")
    source, family = infer_watch_source(job)
    if isinstance(signal, Mapping):
        kind = str(signal.get("kind") or "").strip()
        code = str(signal.get("reason") or "").strip()
        words = reason_words(code, platform=source, family=family)
        if signal.get("silent_green"):
            label = f"{kind}: {code}" if kind and code else (code or kind or "silent_green")
            return f"Silent-green ({label}): {words}"
        if kind in ("refused", "unreadable"):
            label = code or kind
            return f"Unreadable ({label}): {words}"

    retry = job.get("retry_pending")
    if isinstance(retry, Mapping) and (retry.get("at") or retry.get("cause")):
        attempt = retry.get("attempt", 0)
        at = str(retry.get("at") or "").strip() or "soon"
        cause = str(retry.get("cause") or "").strip() or "transient"
        return f"Retrying (attempt {attempt}, next {at}): {cause}"

    c_health = consumer_health_of(job)
    if c_health == "paused":
        paused_reason = " ".join(str(job.get("paused_reason") or "").split())
        if paused_reason:
            return f"Paused: {paused_reason}"
        if is_never_ran(job):
            return NEVER_RAN_SUBTEXT
        return "Paused"

    if c_health != "healthy_quiet":
        last_error = " ".join(str(job.get("last_error") or "").split())
        if last_error:
            return f"Error: {last_error}"

        delivery_error = " ".join(str(job.get("last_delivery_error") or "").split())
        if delivery_error:
            return f"Delivery error: {delivery_error}"

    if is_never_ran(job):
        return NEVER_RAN_SUBTEXT

    last_run_at = str(job.get("last_run_at") or "").strip()
    status = str(job.get("last_status") or job.get("execution_state") or "").strip()
    if last_run_at and status:
        return f"Last run: {last_run_at} ({status})"
    if last_run_at:
        return f"Last run: {last_run_at}"
    if status and status != "no_recorded_execution":
        return f"Last status: {status}"
    return NEVER_RAN_SUBTEXT


def _annotate_job(profile_name: str, job: Mapping[str, Any]) -> dict[str, Any]:
    consumer_health = consumer_health_of(job)
    never_ran = is_never_ran(job)
    source, family = infer_watch_source(job)
    subtext = job_subtext(job)
    entry = dict(job)
    entry["profile"] = profile_name
    entry["consumer_health"] = consumer_health
    entry["never_ran"] = never_ran
    if source:
        entry["inferred_source"] = source
    if family:
        entry["inferred_family"] = family
    entry["subtext"] = subtext
    return entry


def build_watches_view(
    proof_payload: Mapping[str, Any],
    *,
    profile: str | None = None,
    health: str | None = None,
    intent_links: Mapping[tuple[str, str], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Build a 4-state view; optionally add local intent links without changing the proof."""
    if health is not None and health not in HEALTH_FILTER_CHOICES:
        raise ValueError(
            f"Unsupported health filter {health!r}; expected one of {HEALTH_FILTER_CHOICES}"
        )

    raw_profiles = proof_payload.get("profiles") or []
    filtered_profiles: list[dict[str, Any]] = []
    groups: dict[str, list[dict[str, Any]]] = {state: [] for state in CONSUMER_HEALTH_STATES}
    counts: dict[str, int] = {
        "profiles": 0,
        "jobs": 0,
        "needs_action": 0,
        "retrying_transient": 0,
        "healthy_quiet": 0,
        "paused": 0,
        "never_ran": 0,
        "silent_green": 0,
    }

    for prof in raw_profiles:
        if not isinstance(prof, Mapping):
            continue
        prof_name = str(prof.get("profile") or "")
        if profile is not None and prof_name != profile:
            continue

        annotated_jobs: list[dict[str, Any]] = []
        for raw_job in prof.get("jobs") or []:
            if not isinstance(raw_job, Mapping):
                continue
            annotated = _annotate_job(prof_name, raw_job)
            if intent_links and (links := intent_links.get((prof_name, str(raw_job.get("id") or "")))):
                annotated["intent_links"] = links
            c_health = annotated["consumer_health"]
            raw_health = str(raw_job.get("health_state") or "").strip().lower()
            if health is not None:
                if health == "never_ran":
                    if not annotated["never_ran"]:
                        continue
                elif health == "unreadable":
                    if raw_health != "unreadable":
                        continue
                elif c_health != health:
                    continue
            annotated_jobs.append(annotated)
            groups[c_health].append(annotated)
            counts["jobs"] += 1
            counts[c_health] += 1
            if annotated["never_ran"]:
                counts["never_ran"] += 1
            sig = annotated.get("monitor_signal")
            if isinstance(sig, Mapping) and sig.get("silent_green"):
                counts["silent_green"] += 1

        prof_copy = dict(prof)
        prof_copy["jobs"] = annotated_jobs
        filtered_profiles.append(prof_copy)
        counts["profiles"] += 1

    return {
        "schema_version": "omh_watches/v1",
        "proof_schema": str(proof_payload.get("schema_version") or ""),
        "hermes_root": str(proof_payload.get("hermes_root") or ""),
        "generated_at": str(proof_payload.get("generated_at") or ""),
        "state": str(proof_payload.get("state") or "no_ledger"),
        "filters": {
            "profile": profile,
            "health": health,
        },
        "counts": counts,
        "groups": groups,
        "profiles": filtered_profiles,
    }


def watch_intent_detail_rows(job: Mapping[str, Any]) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    for link in job.get("intent_links") or []:
        rows.append(("Recurring intent", link["intent_id"]))
        flags = link["drift_flags"]
        if flags:
            rows.extend(("Drift", flag) for flag in flags)
        elif link["state"] == "proof_unavailable":
            rows.append(("Drift", "Cron proof unavailable"))
    return rows


def _format_job_detail_lines(job: Mapping[str, Any]) -> list[str]:
    lines = [f"    {label}: {value}" for label, value in watch_intent_detail_rows(job)]
    exec_state = str(job.get("execution_state") or "no_recorded_execution")
    deliv_state = str(job.get("delivery_state") or "none")
    lines.append(f"    Execution: {exec_state} | Delivery: {deliv_state}")

    extras: list[str] = []
    if job.get("monitor_script"):
        extras.append(f"Monitor: {job['monitor_script']}")
    if job.get("deliver"):
        extras.append(f"Deliver: {job['deliver']}")
    if job.get("next_run_at"):
        extras.append(f"Next run: {job['next_run_at']}")
    if extras:
        lines.append(f"    {' | '.join(extras)}")

    execs = job.get("executions") or []
    if execs:
        recent_parts: list[str] = []
        for ex in execs[:3]:
            if not isinstance(ex, Mapping):
                continue
            ex_id = str(ex.get("id") or "?")
            ex_status = str(ex.get("status") or "unknown")
            when = str(
                ex.get("finished_at")
                or ex.get("started_at")
                or ex.get("claimed_at")
                or ""
            ).strip()
            part = f"{ex_id}:{ex_status}"
            if when:
                part += f"@{when}"
            recent_parts.append(part)
        if recent_parts:
            lines.append(f"    Recent runs: {', '.join(recent_parts)}")

    incidents = job.get("incidents") or []
    if incidents:
        for inc in incidents[:3]:
            if not isinstance(inc, Mapping):
                continue
            inc_id = str(inc.get("id") or "?")
            inc_state = str(inc.get("state") or "unknown")
            ftype = str(inc.get("failure_type") or "unknown")
            err = str(inc.get("error") or "").strip()
            msg = f"    Incident {inc_id} [{inc_state}/{ftype}]"
            if err:
                msg += f": {err}"
            lines.append(msg)
    return lines


def format_watches_text(
    payload: Mapping[str, Any],
    *,
    detail: bool = False,
) -> str:
    """Format a watches view or raw cron-proof payload as grouped 4-state text."""
    view = (
        dict(payload)
        if payload.get("schema_version") == "omh_watches/v1"
        else build_watches_view(payload)
    )

    counts = view.get("counts") or {}
    state = str(view.get("state") or "no_ledger")
    total_jobs = int(counts.get("jobs", 0))
    total_profiles = int(counts.get("profiles", 0))

    header = f"Watches & Cron Health ({state}) — {total_jobs} jobs across {total_profiles} profiles"
    lines: list[str] = [header]

    if total_jobs > 0:
        summary = (
            f"  needs_action: {counts.get('needs_action', 0)}"
            f" | retrying_transient: {counts.get('retrying_transient', 0)}"
            f" | healthy_quiet: {counts.get('healthy_quiet', 0)}"
            f" | paused: {counts.get('paused', 0)}"
        )
        if counts.get("never_ran", 0):
            summary += f" | never_ran: {counts['never_ran']}"
        lines.append(summary)

    for prof in view.get("profiles") or []:
        if not isinstance(prof, Mapping):
            continue
        p_state = str(prof.get("state") or "no_ledger")
        p_err = str(prof.get("error") or "").strip()
        if p_state in ("refused", "unreadable", "needs_hermes") or p_err:
            prof_name = str(prof.get("profile") or "default")
            msg = f"  Profile {prof_name}: {p_state}"
            if p_err:
                msg += f" ({p_err})"
            lines.append(msg)

    if total_jobs == 0:
        filters = view.get("filters") or {}
        if filters.get("profile") or filters.get("health"):
            lines.append("No watches match the selected filters.")
        else:
            lines.append("No watches or cron jobs found.")
        return "\n".join(lines)

    groups = view.get("groups") or {}
    for c_state in CONSUMER_HEALTH_STATES:
        items = groups.get(c_state) or []
        if not items:
            continue
        label = CONSUMER_HEALTH_LABELS[c_state]
        lines.append("")
        lines.append(f"{label} ({len(items)}):")
        for job in items:
            prof_name = str(job.get("profile") or "default")
            name = str(job.get("name") or job.get("id") or "unknown")
            job_id = str(job.get("id") or "")
            sched_raw = str(job.get("schedule") or "").strip()
            sched = schedule_words(sched_raw) if sched_raw else ""

            title = f"  [{prof_name}] {name}"
            if job_id and job_id != name:
                title += f" ({job_id})"
            if sched:
                title += f" — {sched}"
            lines.append(title)
            lines.append(f"    {job.get('subtext') or NEVER_RAN_SUBTEXT}")
            if detail:
                lines.extend(_format_job_detail_lines(job))

    return "\n".join(lines)
