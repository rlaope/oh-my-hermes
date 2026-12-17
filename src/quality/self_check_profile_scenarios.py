"""File-backed OMH profile probes. The caller supplies a fresh disposable root."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3


def memory_reopen(root: Path) -> tuple[str, list[str]]:
    """Only an approved record survives as recallable context across a setup refresh."""
    from ..plugin_bundle.omh.project_identity import mint_explicit_project_identity
    from ..profiles.setup import write_setup_profile
    from ..system.paths import OmhPaths
    from ..workflows import memory

    def paths() -> OmhPaths:
        return OmhPaths(root / ".omh", root / ".hermes")

    def recall(identity: str) -> list[dict]:
        pack = memory.build_project_memory_recall_pack(
            paths(), "copper lantern", executor_target="hermes",
            scope_kind="project", scope_ref=identity, inspection=False,
        )
        return pack["included_records"]

    steps = ["review-first", "capture", "recall-pending"]
    project = mint_explicit_project_identity(root)
    write_setup_profile(paths(), [], memory_mode="review-first")
    fact = "The copper lantern count is seven."
    pending = memory.capture_project_memory_candidate(paths(), fact)["candidate"]
    if pending["status"] != "pending_review" or recall(project):
        return "pending-exposed", steps
    steps.extend(["approve", "reopen"])
    record = memory.approve_project_memory_candidate(paths(), pending["candidate_id"])["record"]
    approved = recall(project)
    if len(approved) != 1 or approved[0]["record_id"] != record["record_id"] or approved[0]["summary"] != fact:
        return "approved-missing", steps
    steps.extend(["refresh-setup", "capture-update", "reopen"])
    write_setup_profile(paths(), [])
    changed = memory.capture_project_memory_candidate(paths(), "The copper lantern count is eight.")["candidate"]
    if changed["status"] != "pending_review":
        return "review-policy-lost", steps
    after = recall(project)
    if len(after) != 1 or after[0]["record_id"] != record["record_id"] or after[0]["summary"] != fact:
        return "approved-changed", steps
    steps.append("other-project")
    if recall(mint_explicit_project_identity(root / "other")):
        return "cross-project-recall", steps
    return "approved-only", steps


def cron_delivery(root: Path) -> tuple[str, list[str]]:
    """Read a real synthetic ledger as a completed job's delivery changes."""
    from ..maintenance.cron_proof import cron_proof_payload

    host = root / "hermes"
    directory = host / "cron"
    directory.mkdir(parents=True)
    steps = ["complete"]
    jobs = [{"id": "probe", "enabled": True, "last_status": "ok"}]
    (directory / "jobs.json").write_text(json.dumps({"jobs": jobs}), encoding="utf-8")
    with closing(sqlite3.connect(directory / "executions.db")) as db:
        db.execute("CREATE TABLE executions (id TEXT PRIMARY KEY, job_id TEXT, status TEXT)")
        db.execute("INSERT INTO executions VALUES ('run', 'probe', 'completed')")
        db.commit()
    with closing(sqlite3.connect(directory / "deliveries.db")) as db:
        db.execute("CREATE TABLE deliveries (execution_id TEXT PRIMARY KEY, status TEXT)")
        db.execute("INSERT INTO deliveries VALUES ('unrelated', 'delivered')")
        for outcome in ("none", "pending", "failed", "delivered"):
            steps.append(outcome)
            if outcome != "none":
                db.execute("INSERT OR REPLACE INTO deliveries VALUES ('run', ?)", (outcome,))
            db.commit()
            profile = cron_proof_payload(host, now=1_735_689_600.0)["profiles"][0]
            if profile["state"] in ("unreadable", "refused"):
                return "storage-unavailable", steps
            [job] = profile["jobs"]
            if job["execution_state"] != "completed":
                return "execution-changed", steps
            if job["delivery_state"] != outcome:
                return "delivery-mismatch", steps
            if outcome == "failed" and job["health_state"] != "needs_action":
                return "failure-hidden", steps
            if outcome == "delivered" and job["health_state"] != "healthy_quiet":
                return "recovery-missed", steps
    return "delivery-distinct", steps
