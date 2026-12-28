"""Compare local recurring intents with bounded, read-only Hermes cron proof."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from ..maintenance.cron_proof import CRON_PROOF_SCHEMA
from ..plugin_bundle.omh.iso_datetime import strict_fromisoformat
from ..system.hashutil import sha256_text
from ..system.paths import OmhPaths
from .recurring_intents import (
    _dict_at,
    failure_pause_holds_this_revision,
    list_recurring_intents_for_reconcile,
    record_recurring_intent_occurrence,
    update_recurring_intent,
    validate_recurring_intent,
)

_OUTCOMES = {"completed": "ran", "failed": "failed"}
_OPEN_INCIDENT_STATES = ("detected", "alerted", "open", "escalated", "reopened")


def _instant(value: object) -> datetime | None:
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        parsed = strict_fromisoformat(value)
        return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _rows(value: Any) -> list[Mapping[str, Any]]:
    return [row for row in value if isinstance(row, Mapping)] if isinstance(value, list) else []


def _new_executions(
    record: dict[str, Any], job: Mapping[str, Any], observed: datetime | None,
) -> dict[str, tuple[datetime, str]]:
    revision = record["revision"]["revision_id"]
    activation = next((
        entry for entry in reversed(_rows(record["lifecycle"]["transitions"]))
        if entry.get("transition") == "activated" and entry.get("intent_revision_id") == revision
    ), {})
    activated = _instant(activation.get("recorded_at"))
    binding_time = _instant(record["cron_binding"]["bound_at"])
    if activated is None or binding_time is None:
        return {}
    cutoff = max(activated, binding_time)
    linked = {
        run["run_ref"]
        for entry in record["occurrences"]
        if isinstance(run := entry.get("runtime_run"), dict) and isinstance(run.get("run_ref"), str)
    }
    executions: dict[str, tuple[datetime, str]] = {}
    for execution in _rows(job.get("executions")):
        run_id = execution.get("id")
        started = _instant(execution.get("started_at"))
        finished = _instant(execution.get("finished_at"))
        status = execution.get("status")
        if (
            not isinstance(run_id, str) or not run_id or run_id != run_id.strip() or run_id in linked
            or not isinstance(status, str) or status not in _OUTCOMES
            or started is None or finished is None or not cutoff <= started <= finished
            # A run the proof says finishes after the proof was taken is not an
            # observed execution yet (clock skew or a hand-written row).
            or observed is None or finished > observed
        ):
            continue
        executions[run_id] = (finished, _OUTCOMES[status])
    return dict(sorted(executions.items(), key=lambda item: (item[1][0], item[0])))


def _job_evidence(
    binding: Mapping[str, str], proof: Mapping[str, Any],
) -> tuple[str, Mapping[str, Any] | None]:
    profiles = [p for p in _rows(proof.get("profiles")) if p.get("profile") == binding["profile"]]
    if len(profiles) > 1:
        return "proof_unavailable", None
    profile = profiles[0] if profiles else {}
    matches = [job for job in _rows(profile.get("jobs")) if job.get("id") == binding["job_id"]]
    if len(matches) == 1 and profile.get("state") in ("ok", "needs_hermes"):
        return "linked", matches[0]
    if len(matches) > 1 or proof.get("truncated") or profile.get("state") not in ("ok", "no_ledger", None):
        return "proof_unavailable", None
    return "job_missing", None


def _active_links(records: list[dict[str, Any]]) -> Counter[tuple[str, str]]:
    """How many activated intents link each job. A paused one is reported but does not block the active one."""
    bindings = [_dict_at(record, "cron_binding") for record in records if _dict_at(record, "lifecycle").get("state") == "activated"]
    return Counter((str(binding.get("profile")), str(binding.get("job_id"))) for binding in bindings)


def _reconcile_record(
    record: dict[str, Any], proof: Mapping[str, Any], observed: datetime | None, links: Counter[tuple[str, str]],
) -> tuple[dict[str, Any], dict[str, tuple[datetime, str]]]:
    entry: dict[str, Any] = {"intent_id": record.get("intent_id", ""), "drift_flags": [], "recorded_run_refs": []}
    if validate_recurring_intent(record):
        return entry | {"state": "invalid_intent"}, {}
    binding = record.get("cron_binding")
    if binding is None:
        return entry | {"state": "unlinked", "drift_flags": ["unlinked"]}, {}
    state, job = _job_evidence(binding, proof)
    entry.update(state=state, profile=binding["profile"], job_id=binding["job_id"])
    flags = entry["drift_flags"]
    if job is None:
        if state == "job_missing":
            flags.append(state)
        return entry, {}
    host_paused = (
        job.get("enabled") is False or job.get("health_state") == "paused"
        or bool(job.get("paused_at") or job.get("paused_reason"))
    )
    if host_paused != (record["lifecycle"]["state"] == "paused"):
        flags.append("paused_mismatch")
    # One Hermes run cannot be the receipt of two intents: while several
    # activated intents link the same job, none of them may claim its runs.
    shared = links[binding["profile"], binding["job_id"]] > 1
    pending = {} if shared else _new_executions(record, job, observed)
    if shared:
        flags.append("shared_job_binding")
    if pending:
        flags.append("unrecorded_executions")
    signal = job.get("monitor_signal")
    if isinstance(signal, Mapping) and signal.get("silent_green") is True:
        flags.append("silent_green_failure")
    if any(not row.get("closed_at") and row.get("state") in _OPEN_INCIDENT_STATES for row in _rows(job.get("incidents"))):
        flags.append("open_incident")
    if failure_pause_holds_this_revision(record) and not host_paused:
        flags.append("policy_drift_host_no_autopause")
    entry["unrecorded_run_refs"] = list(pending)
    return entry, pending


def reconcile_recurring_intents(
    paths: OmhPaths,
    cron_proof: Mapping[str, Any],
    *,
    record_observed: bool = False,
    observer: str = "",
    now: str | None = None,
    intent_id: str | None = None,
) -> dict[str, Any]:
    """Optionally record completed/failed runs of the current, active binding.

    Only the bounded proof window is visible. A missing row is not proof that
    no run occurred. An execution must have started after both activation and
    binding to avoid attributing old job history to a different revision.
    """
    if cron_proof.get("schema_version") != CRON_PROOF_SCHEMA or not isinstance(cron_proof.get("profiles"), list):
        raise ValueError("recurring intent reconciliation needs Hermes cron proof")
    observed_at = now if now is not None else cron_proof.get("generated_at")
    if record_observed and (not observer.strip() or _instant(observed_at) is None):
        raise ValueError("recording Hermes executions requires a named observer and a valid proof timestamp")
    records = list_recurring_intents_for_reconcile(paths)
    observed = _instant(observed_at)
    selected = [record for record in records if intent_id in (None, record["intent_id"])]
    if intent_id is not None and not selected:
        raise FileNotFoundError(intent_id)
    recorded: list[str] = []

    def record_pending(updated: dict[str, Any]) -> dict[str, Any] | None:
        recorded.clear()
        if updated["revision"] != record["revision"]:
            return None  # the runs of the proof were looked up for the revision before
        # The list may be older than the lock: links and runs are looked up again.
        _, pending = _reconcile_record(updated, cron_proof, observed, _active_links(list_recurring_intents_for_reconcile(paths)))
        for run_id, (_, outcome) in pending.items():
            if updated["lifecycle"]["state"] != "activated":
                break
            occurrence_id = f"cron-{sha256_text(updated['intent_id'] + ':' + run_id)[:24]}"
            updated = record_recurring_intent_occurrence(
                updated, runtime_run_ref=run_id, runtime_surface="hermes_cron", observer=observer,
                outcome=outcome, observed_at=observed_at, occurrence_id=occurrence_id,
            )
            recorded.append(run_id)
        return updated if recorded else None

    results, links = [], _active_links(records)
    for record in selected:
        entry, pending = _reconcile_record(record, cron_proof, observed, links)
        if record_observed and pending and record["lifecycle"]["state"] == "activated":
            updated = update_recurring_intent(paths, record["intent_id"], record_pending)
            entry, _ = _reconcile_record(updated, cron_proof, observed, _active_links(list_recurring_intents_for_reconcile(paths)))
            entry["recorded_run_refs"] = list(recorded)
        results.append(entry)
    return {
        "schema_version": "omh_recurring_intent_reconcile/v1",
        "proof_truncated": bool(cron_proof.get("truncated")),
        "intents": results,
        "claim_boundary": {
            "bounded_proof_window": True,
            "omh_runs_no_scheduler": True,
            "hermes_cron_does_not_auto_pause": True,
        },
    }


def watch_intent_links(
    paths: OmhPaths, proof: Mapping[str, Any],
) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """Project only the local intent IDs and drift labels a watch can display."""
    links: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in reconcile_recurring_intents(paths, proof)["intents"]:
        if "profile" in row:
            key = (row["profile"], row["job_id"])
            links.setdefault(key, []).append({
                "intent_id": row["intent_id"],
                "state": row["state"],
                "drift_flags": row["drift_flags"],
            })
    return links


def render_recurring_intent_reconcile_text(result: Mapping[str, Any]) -> str:
    lines = ["Recurring intent reconciliation (bounded Hermes cron proof)"]
    if result["proof_truncated"]:
        lines.append("Cron proof was truncated; missing bindings cannot be verified.")
    if not result["intents"]:
        lines.append("No recurring intents recorded.")
    for entry in result["intents"]:
        target = f" ({entry['profile']}:{entry['job_id']})" if "profile" in entry else ""
        lines.append(f"  {entry['intent_id']}{target}: {entry['state']}")
        if entry["drift_flags"]:
            lines.append(f"    Drift: {', '.join(entry['drift_flags'])}")
        if entry["recorded_run_refs"]:
            lines.append(f"    Recorded runs: {', '.join(entry['recorded_run_refs'])}")
    lines.append("OMH does not schedule runs or auto-pause Hermes jobs.")
    return "\n".join(lines)
