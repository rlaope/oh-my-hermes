"""Prepare watch remediation packets and explicitly create deduplicated Kanban worktree triage tickets."""

from __future__ import annotations

from collections.abc import Mapping
import json
import os
from pathlib import Path
import re
import shlex
from typing import Any, Final

from ..maintenance.cron_proof import cron_proof_payload
from ..maintenance.gateway_health import DEFAULT_PROFILE, hermes_root
from ..system.paths import OmhPaths
from ..system.secure_regular_file import SecureFileError, open_regular_read, read_bounded
from ..tui.kanban_actions import KanbanClient, SLUG

WATCH_REMEDIATION_SCHEMA: Final = "hermes_watch_remediation/v1"
REMEDIATION_STATE_PREPARED: Final = "prepared_not_observed"
REMEDIATION_STATE_TICKET_CREATED: Final = "ticket_created_not_dispatched"
REMEDIATION_STATE_TICKET_DEDUPLICATED: Final = "ticket_deduplicated_not_dispatched"

_PROFILE_RE: Final = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}\Z")
_JOB_ID_RE: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
_KEY_TOKEN_RE: Final = re.compile(r"[^A-Za-z0-9_.-]+")
_OPEN_INCIDENT_STATES: Final = frozenset({"detected", "alerted", "open", "escalated", "reopened"})


class WatchRemediationError(ValueError):
    """Raised when a watch target, board, project, or remediation state is invalid."""


def parse_watch_target(target: str) -> tuple[str, str]:
    """Parse ``<profile>:<job_id>`` (defaulting profile to ``default`` when omitted)."""
    raw = str(target or "").strip()
    if not raw or "\x00" in raw:
        raise WatchRemediationError("Watch target must be <profile>:<job_id> or <job_id>.")
    if ":" in raw:
        profile_part, sep, job_part = raw.partition(":")
        if not sep or ":" in job_part:
            raise WatchRemediationError(
                f"Invalid watch target {target!r}: expected <profile>:<job_id> or <job_id>."
            )
        profile = profile_part.strip()
        job_id = job_part.strip()
    else:
        profile = DEFAULT_PROFILE
        job_id = raw

    if not _PROFILE_RE.fullmatch(profile):
        raise WatchRemediationError(f"Invalid Hermes profile name in watch target: {profile!r}")
    if not _JOB_ID_RE.fullmatch(job_id):
        raise WatchRemediationError(f"Invalid Hermes cron job id in watch target: {job_id!r}")
    return profile, job_id


def find_watch_in_proof(
    proof: Mapping[str, Any],
    profile: str,
    job_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Locate the exact ``(profile_record, job_record)`` in a cron-proof payload."""
    profiles = proof.get("profiles") or []
    matched_prof: Mapping[str, Any] | None = None
    for prof in profiles:
        if isinstance(prof, Mapping) and str(prof.get("profile") or "") == profile:
            matched_prof = prof
            break
    if matched_prof is None:
        raise WatchRemediationError(f"Hermes profile {profile!r} was not found in cron proof.")

    prof_state = str(matched_prof.get("state") or "no_ledger")
    if prof_state in ("refused", "unreadable"):
        err = str(matched_prof.get("error") or "").strip()
        suffix = f" ({err})" if err else ""
        raise WatchRemediationError(
            f"Hermes profile {profile!r} cron ledger is {prof_state}{suffix}."
        )

    for job in matched_prof.get("jobs") or []:
        if isinstance(job, Mapping) and str(job.get("id") or "") == job_id:
            return dict(matched_prof), dict(job)

    raise WatchRemediationError(
        f"Cron job {job_id!r} was not found in Hermes profile {profile!r} (state={prof_state})."
    )


def _clean_key_token(value: str) -> str:
    cleaned = _KEY_TOKEN_RE.sub("-", str(value or "").strip()).strip("-")
    return cleaned[:64] or "unknown"


def _select_incident_or_exec_id(job: Mapping[str, Any]) -> tuple[str, str | None, str | None]:
    incidents = [inc for inc in (job.get("incidents") or []) if isinstance(inc, Mapping)]
    executions = [ex for ex in (job.get("executions") or []) if isinstance(ex, Mapping)]
    newest_exec_id = str(executions[0].get("id") or "").strip() or None if executions else None

    open_incidents = [
        inc
        for inc in incidents
        if not inc.get("closed_at") and str(inc.get("state") or "") in _OPEN_INCIDENT_STATES
    ]
    chosen_inc = open_incidents[0] if open_incidents else (incidents[0] if incidents else None)
    if chosen_inc is not None:
        inc_id = str(chosen_inc.get("id") or "").strip() or None
        if inc_id:
            return _clean_key_token(inc_id), inc_id, newest_exec_id

    if newest_exec_id:
        return _clean_key_token(newest_exec_id), None, newest_exec_id

    last_run_at = str(job.get("last_run_at") or "").strip()
    if last_run_at:
        return f"run-{_clean_key_token(last_run_at)}", None, None

    return "no-run", None, None


def _find_bound_intent(paths: OmhPaths | None, profile: str, job_id: str) -> dict[str, Any] | None:
    if paths is None:
        return None
    for path in sorted(paths.recurring_intents_dir.glob("*.json")):
        try:
            with open_regular_read(path) as descriptor:
                data = json.loads(read_bounded(descriptor, 1 << 20))
        except (OSError, SecureFileError, ValueError, RecursionError):
            continue
        if not isinstance(data, dict) or data.get("intent_id") != path.stem:
            continue
        binding = data.get("cron_binding")
        if not isinstance(binding, Mapping):
            continue
        if str(binding.get("profile") or "") == profile and str(binding.get("job_id") or "") == job_id:
            return {
                "intent_id": str(data.get("intent_id") or path.stem),
                "title": str(data.get("title") or ""),
            }
    return None


def _build_remediation_prompt(
    *,
    profile: str,
    profile_home: str,
    job: Mapping[str, Any],
    incident_id: str | None,
    execution_id: str | None,
    bound_intent: Mapping[str, Any] | None,
) -> str:
    job_id = str(job.get("id") or "")
    job_name = str(job.get("name") or job_id)
    lines = [
        f"Remediate failing Hermes watch `{profile}:{job_id}` ({job_name}) in an isolated worktree.",
        "",
        "## Observed Watch State",
        f"- Profile: {profile} ({profile_home})",
        f"- Job ID: {job_id}",
        f"- Health state: {job.get('health_state') or 'unknown'}",
        f"- Execution state: {job.get('execution_state') or 'no_recorded_execution'}",
        f"- Delivery state: {job.get('delivery_state') or 'none'}",
    ]
    if job.get("schedule"):
        lines.append(f"- Schedule: {job['schedule']}")
    if job.get("deliver"):
        lines.append(f"- Deliver: {job['deliver']}")
    if job.get("monitor_script"):
        lines.append(f"- Monitor script: {job['monitor_script']}")
    if job.get("last_run_at"):
        lines.append(f"- Last run at: {job['last_run_at']}")
    if job.get("failure_streak"):
        lines.append(f"- Failure streak: {job['failure_streak']}")
    if job.get("last_error"):
        lines.append(f"- Last error: {job['last_error']}")
    if job.get("last_delivery_error"):
        lines.append(f"- Last delivery error: {job['last_delivery_error']}")

    monitor_signal = job.get("monitor_signal")
    if isinstance(monitor_signal, Mapping) and monitor_signal.get("status"):
        sig_reason = str(monitor_signal.get("reason") or "").strip()
        sig_detail = f" ({sig_reason})" if sig_reason else ""
        lines.append(f"- Monitor signal: {monitor_signal['status']}{sig_detail}")

    if incident_id:
        for inc in job.get("incidents") or []:
            if isinstance(inc, Mapping) and str(inc.get("id") or "") == incident_id:
                lines.append(
                    f"- Incident {incident_id}: [{inc.get('state')}/{inc.get('failure_type')}] "
                    f"{inc.get('error') or ''}".rstrip()
                )
                break
    if execution_id:
        lines.append(f"- Latest execution ID: {execution_id}")

    if bound_intent is not None:
        lines.append(
            f"- Bound recurring intent: {bound_intent.get('intent_id')} ({bound_intent.get('title')})"
        )

    lines.extend(
        [
            "",
            "## Remediation & Verification Rules",
            "1. Inspect the watch configuration, monitor script, and recent cron execution/incident logs.",
            "2. Reproduce and fix the root cause in this isolated worktree without modifying unrelated files.",
            "3. Verify the fix with concrete tests or an explicit local check; never claim a run from inferred or silent-green signals.",
        ]
    )
    return "\n".join(lines)


def _build_kanban_create_recipe(
    *,
    board: str,
    title: str,
    body: str,
    idempotency_key: str,
    project: str | None,
    assignee: str | None,
) -> dict[str, Any]:
    argv = [
        "hermes",
        "kanban",
        "--board",
        board,
        "create",
        title,
        "--body-file",
        "-",
        "--workspace",
        "worktree",
        "--triage",
        "--idempotency-key",
        idempotency_key,
        "--json",
    ]
    if project:
        argv.extend(["--project", project])
    if assignee:
        argv.extend(["--assignee", assignee])
    return {
        "argv": argv,
        "command": shlex.join(argv),
        "stdin_body": body,
    }


def prepare_watch_remediation(
    hermes_home: Path,
    target: str,
    *,
    board: str = "default",
    assignee: str | None = None,
    project: str | None = None,
    omh_home: Path | None = None,
    proof: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a deterministic, read-only watch remediation packet (`prepared_not_observed`)."""
    profile, job_id = parse_watch_target(target)
    clean_board = str(board or "default").strip().lower()
    if not SLUG.fullmatch(clean_board):
        raise WatchRemediationError(f"Invalid Kanban board slug: {board!r}")

    clean_assignee = (assignee or "").strip() or None
    if clean_assignee is not None and not SLUG.fullmatch(clean_assignee):
        raise WatchRemediationError(f"Invalid Hermes assignee profile: {assignee!r}")

    clean_project = (project or "").strip() or None
    if clean_project is not None and (any(ch.isspace() for ch in clean_project) or "\x00" in clean_project):
        raise WatchRemediationError(f"Invalid Kanban project identifier: {project!r}")

    resolved_proof = (
        dict(proof) if proof is not None else cron_proof_payload(Path(hermes_home))
    )
    prof_rec, job_rec = find_watch_in_proof(resolved_proof, profile, job_id)
    if job_rec.get("health_state") != "needs_action":
        raise WatchRemediationError(f"Watch {profile}:{job_id} is not marked as needing action.")
    token, incident_id, execution_id = _select_incident_or_exec_id(job_rec)
    idempotency_key = f"watch-remediate:{profile}:{job_id}:{token}"

    profile_home = str(prof_rec.get("home") or "")
    job_name = str(job_rec.get("name") or job_id)
    paths = OmhPaths(omh_home, hermes_home) if omh_home is not None else None
    bound_intent = _find_bound_intent(paths, profile, job_id)
    prompt = _build_remediation_prompt(
        profile=profile,
        profile_home=profile_home,
        job=job_rec,
        incident_id=incident_id,
        execution_id=execution_id,
        bound_intent=bound_intent,
    )
    title = f"Remediate watch {profile}:{job_id} ({job_name})"[:180]
    recipe = _build_kanban_create_recipe(
        board=clean_board,
        title=title,
        body=prompt,
        idempotency_key=idempotency_key,
        project=clean_project,
        assignee=clean_assignee,
    )

    return {
        "schema_version": WATCH_REMEDIATION_SCHEMA,
        "state": REMEDIATION_STATE_PREPARED,
        "prepared_only": True,
        "ticket_created": False,
        "deduplicated": False,
        "dispatched": False,
        "merged": False,
        "profile": profile,
        "profile_home": profile_home,
        "job_id": job_id,
        "job_name": job_name,
        "health_state": str(job_rec.get("health_state") or ""),
        "execution_state": str(job_rec.get("execution_state") or ""),
        "delivery_state": str(job_rec.get("delivery_state") or ""),
        "incident_id": incident_id,
        "execution_id": execution_id,
        "idempotency_key": idempotency_key,
        "board": clean_board,
        "project": clean_project,
        "assignee": clean_assignee,
        "bound_intent": bound_intent,
        "launch_hint": {
            "command": "omh -w",
            "args": ["omh", "-w"],
            "note": "Launch an isolated native Hermes worktree session to investigate and fix.",
        },
        "title": title,
        "prompt": prompt,
        "kanban_recipe": recipe,
        "ticket": None,
        "boundary": (
            "prepared_not_observed: local read-only remediation packet; "
            "no ticket was created, no worktree was created, and no worker was dispatched."
        ),
    }


def remediate_watch(
    hermes_home: Path,
    target: str,
    *,
    board: str = "default",
    assignee: str | None = None,
    project: str | None = None,
    create_ticket: bool = False,
    omh_home: Path | None = None,
    environ: Mapping[str, str] | None = None,
    proof: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Prepare a watch remediation packet and optionally create a deduplicated Kanban triage ticket."""
    packet = prepare_watch_remediation(
        hermes_home,
        target,
        board=board,
        assignee=assignee,
        project=project,
        omh_home=omh_home,
        proof=proof,
    )
    if not create_ticket:
        return packet

    root = hermes_root(Path(hermes_home))
    env = dict(environ if environ is not None else os.environ)
    env["HERMES_HOME"] = str(root)
    if not env.get("HERMES_KANBAN_HOME", "").strip():
        env["HERMES_KANBAN_HOME"] = str(root)

    client = KanbanClient(env)
    ticket = client.create_triage_worktree_ticket(
        board=packet["board"],
        title=packet["title"],
        body=packet["prompt"],
        idempotency_key=packet["idempotency_key"],
        project=packet["project"],
        assignee=packet["assignee"],
    )
    deduplicated = bool(ticket.get("deduplicated"))
    packet["state"] = (
        REMEDIATION_STATE_TICKET_DEDUPLICATED if deduplicated else REMEDIATION_STATE_TICKET_CREATED
    )
    packet["prepared_only"] = False
    packet["ticket_created"] = not deduplicated
    packet["deduplicated"] = deduplicated
    packet["ticket"] = ticket
    packet["boundary"] = (
        "ticket_created_not_dispatched: created or deduplicated a Kanban worktree triage ticket; "
        "no worker was dispatched and no merge was attempted."
    )
    return packet


def format_watch_remediation_text(packet: Mapping[str, Any]) -> str:
    """Format a watch remediation packet for terminal output."""
    lines = [
        f"Watch Remediation ({packet.get('state', REMEDIATION_STATE_PREPARED)})",
        f"  Target: {packet.get('profile')}:{packet.get('job_id')} ({packet.get('job_name')})",
        f"  Health: {packet.get('health_state')} | Execution: {packet.get('execution_state')} | Delivery: {packet.get('delivery_state')}",
        f"  Idempotency key: {packet.get('idempotency_key')}",
        f"  Launch hint: {((packet.get('launch_hint') or {}).get('command') or 'omh -w')}",
    ]
    ticket = packet.get("ticket")
    if isinstance(ticket, Mapping):
        status_note = "deduplicated existing" if packet.get("deduplicated") else "created"
        lines.append(
            f"  Ticket ({status_note}): {ticket.get('task_id')} on board={ticket.get('board')} "
            f"[status={ticket.get('status')}, workspace={ticket.get('workspace_kind')}]"
        )
        if ticket.get("repo_path"):
            lines.append(f"  Repo: {ticket.get('repo_path')}")
    else:
        recipe = packet.get("kanban_recipe") or {}
        lines.append(f"  Dry-run Kanban recipe: {recipe.get('command', '')}")
    lines.append(f"  Boundary: {packet.get('boundary', '')}")
    return "\n".join(lines)
