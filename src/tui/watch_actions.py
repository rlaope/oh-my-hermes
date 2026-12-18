"""Bounded operator watch actions (`hermes -p <profile> cron ...`); all I/O runs off the UI thread."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

from ..maintenance.cron_proof import cron_proof_payload
from ..maintenance.gateway_health import DEFAULT_PROFILE, hermes_root
from .gateway import GATEWAY_PYTHONPATH_ENV
from .markdown import clean_text

HERMES_MAIN = "hermes_cli.main"
ACTION_TIMEOUT_SECONDS = 30
OUTPUT_LIMIT_CHARS = 4000

PROFILE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}\Z")
JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
INCIDENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# Refused whenever any worker/cron fencing marker is active so a child/worker
# never escalates into an operator control plane.
WORKER_MARKERS: tuple[str, ...] = (
    "HERMES_KANBAN_TASK",
    "HERMES_DELEGATED_CHILD_CONTEXT",
    "HERMES_KANBAN_DB",
    "HERMES_CRON_SESSION",
    "_HERMES_CRON_WORKER_BOOT",
)

# Stripped from child env so Hermes CLI never treats the invocation as running
# inside a gateway process.
GATEWAY_MARKERS: tuple[str, ...] = (
    "_HERMES_GATEWAY",
    "HERMES_GATEWAY",
    "HERMES_GATEWAY_MODE",
)

_OPEN_INCIDENT_STATES = frozenset({"detected", "alerted", "open", "escalated", "reopened"})

FAST_ACTIONS = frozenset({"pause", "resume", "cancel", "ack-incident", "doctor"})
ALL_ACTIONS = FAST_ACTIONS | frozenset({"run"})


class WatchActionError(ValueError):
    """Raised when a watch operator action is invalid or refused."""


class RefreshRequired(WatchActionError):
    """The watch snapshot is stale or changed before the action ran."""


@dataclass(frozen=True)
class WatchSnapshot:
    profile: str
    job_id: str
    name: str
    enabled: bool
    health_state: str
    execution_state: str
    delivery_state: str
    last_status: str
    last_error: str
    last_delivery_error: str
    paused_at: str
    paused_reason: str
    open_incident_ids: tuple[str, ...]
    latest_execution_id: str
    checkpoint: tuple[Any, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile": self.profile,
            "job_id": self.job_id,
            "name": self.name,
            "enabled": self.enabled,
            "health_state": self.health_state,
            "execution_state": self.execution_state,
            "delivery_state": self.delivery_state,
            "last_status": self.last_status,
            "last_error": self.last_error,
            "last_delivery_error": self.last_delivery_error,
            "paused_at": self.paused_at,
            "paused_reason": self.paused_reason,
            "open_incident_ids": list(self.open_incident_ids),
            "latest_execution_id": self.latest_execution_id,
            "checkpoint": list(_serializable_checkpoint(self.checkpoint)),
        }


@dataclass(frozen=True)
class WatchActionResult:
    action: str
    profile: str
    job_id: str | None
    incident_id: str | None
    status: str  # "changed" | "noop" | "ok" | "findings" | "failed" | "timed_out"
    changed: bool
    returncode: int | None
    argv: tuple[str, ...]
    summary: str
    output: str
    findings: tuple[str, ...] = ()
    snapshot: WatchSnapshot | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["argv"] = list(self.argv)
        data["findings"] = list(self.findings)
        data["snapshot"] = self.snapshot.to_dict() if self.snapshot is not None else None
        return data


def _serializable_checkpoint(checkpoint: tuple[Any, ...]) -> tuple[Any, ...]:
    items: list[Any] = []
    for item in checkpoint:
        if isinstance(item, tuple):
            items.append(list(_serializable_checkpoint(item)))
        else:
            items.append(item)
    return tuple(items)


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def _bounded_output(stdout: str, stderr: str) -> str:
    combined = "\n".join(clean_text(line) for line in (stdout + "\n" + stderr).splitlines()).strip()
    if len(combined) <= OUTPUT_LIMIT_CHARS:
        return combined
    return combined[: OUTPUT_LIMIT_CHARS - 3].rstrip() + "..."


def _validate_profile(profile: str) -> str:
    name = (profile or DEFAULT_PROFILE).strip() if isinstance(profile, str) else ""
    if not name or not PROFILE_RE.fullmatch(name):
        raise WatchActionError(f"Invalid Hermes profile name: {profile!r}.")
    return name


def _validate_job_id(job_id: str | None) -> str:
    if not isinstance(job_id, str) or job_id in (".", "..") or not JOB_ID_RE.fullmatch(job_id):
        raise WatchActionError(f"Invalid watch job ID: {job_id!r}.")
    return job_id


def _validate_incident_id(incident_id: str | None) -> str:
    if not isinstance(incident_id, str) or incident_id in (".", "..") or not INCIDENT_ID_RE.fullmatch(incident_id):
        raise WatchActionError(f"Invalid cron incident ID: {incident_id!r}.")
    return incident_id


def _parse_doctor_findings(stdout: str) -> tuple[str, ...]:
    clean = _bounded_output(stdout, "")
    lines: list[str] = []
    for raw in clean.splitlines():
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith("Review the findings above"):
            continue
        lines.append(stripped)
    return tuple(lines)


class WatchActions:
    """Bounded operator adapter for native `hermes -p <profile> cron ...` commands."""

    def __init__(self, root: Path, environ: Mapping[str, str] | None = None) -> None:
        self.root = hermes_root(Path(root).expanduser()).absolute()
        self.environ = dict(os.environ if environ is None else environ)
        self.path = self.environ.get("PATH")
        self.fenced = any(bool(self.environ.get(key)) for key in WORKER_MARKERS)
        self.in_tui = bool(self.environ.get("OMH_TUI_SESSION_FILE", "").strip())

    def _require_operator_env(self) -> None:
        if self.fenced:
            raise WatchActionError("Watch actions are unavailable in a fenced worker environment.")

    def _child_env(self) -> dict[str, str]:
        env = {key: value for key, value in self.environ.items() if key not in GATEWAY_MARKERS}
        env["HERMES_HOME"] = str(self.root)
        return env

    def _build_command(self, profile: str, *cron_args: str) -> tuple[tuple[str, ...], str | None, dict[str, str]]:
        python = self.environ.get("HERMES_PYTHON", "").strip()
        src_root = self.environ.get("HERMES_PYTHON_SRC_ROOT", "").strip()
        env = self._child_env()
        if python and src_root:
            launcher_path = env.get(GATEWAY_PYTHONPATH_ENV, "")
            env["PYTHONPATH"] = src_root + os.pathsep + launcher_path if launcher_path else src_root
            argv = (python, "-m", HERMES_MAIN, "-p", profile, "cron", *cron_args)
            return argv, src_root, env
        binary = shutil.which("hermes", path=self.path)
        if not binary:
            raise WatchActionError("Hermes was not found on PATH.")
        argv = (binary, "-p", profile, "cron", *cron_args)
        return argv, None, env

    def snapshot(self, profile: str, job_id: str) -> WatchSnapshot:
        self._require_operator_env()
        prof_name = _validate_profile(profile)
        valid_job_id = _validate_job_id(job_id)

        payload = cron_proof_payload(self.root)
        prof_entry = next(
            (item for item in payload.get("profiles", []) if item.get("profile") == prof_name),
            None,
        )
        if prof_entry is None:
            raise WatchActionError(f"Profile {prof_name!r} was not found under {self.root}.")
        prof_state = str(prof_entry.get("state") or "")
        if prof_state in ("refused", "unreadable", "no_ledger"):
            err = str(prof_entry.get("error") or prof_state)
            raise WatchActionError(f"Cannot inspect profile {prof_name!r} ({err}).")

        job_entry = next(
            (item for item in prof_entry.get("jobs", []) if item.get("id") == valid_job_id),
            None,
        )
        if job_entry is None:
            raise WatchActionError(f"Watch job {valid_job_id!r} was not found in profile {prof_name!r}.")

        open_incident_ids = tuple(
            str(inc["id"])
            for inc in job_entry.get("incidents", [])
            if isinstance(inc, dict)
            and inc.get("id")
            and not inc.get("closed_at")
            and inc.get("state") in _OPEN_INCIDENT_STATES
        )
        executions = job_entry.get("executions") or []
        latest_execution_id = (
            str(executions[0]["id"])
            if executions and isinstance(executions[0], dict) and executions[0].get("id")
            else ""
        )
        enabled = bool(job_entry.get("enabled", True))
        health_state = str(job_entry.get("health_state") or "")
        execution_state = str(job_entry.get("execution_state") or "")
        delivery_state = str(job_entry.get("delivery_state") or "")
        paused_at = str(job_entry.get("paused_at") or "")
        checkpoint = (
            enabled,
            health_state,
            execution_state,
            delivery_state,
            paused_at,
            latest_execution_id,
            open_incident_ids,
        )
        return WatchSnapshot(
            profile=prof_name,
            job_id=valid_job_id,
            name=str(job_entry.get("name") or valid_job_id),
            enabled=enabled,
            health_state=health_state,
            execution_state=execution_state,
            delivery_state=delivery_state,
            last_status=str(job_entry.get("last_status") or ""),
            last_error=str(job_entry.get("last_error") or ""),
            last_delivery_error=str(job_entry.get("last_delivery_error") or ""),
            paused_at=paused_at,
            paused_reason=str(job_entry.get("paused_reason") or ""),
            open_incident_ids=open_incident_ids,
            latest_execution_id=latest_execution_id,
            checkpoint=checkpoint,
        )

    def execute(
        self,
        action: str,
        profile: str,
        job_id: str | None = None,
        *,
        checkpoint: tuple[Any, ...] | None = None,
        incident_id: str | None = None,
        foreground: bool = False,
    ) -> WatchActionResult:
        self._require_operator_env()
        if action not in ALL_ACTIONS:
            raise WatchActionError(f"Unsupported watch action: {action!r}.")
        prof_name = _validate_profile(profile)

        if action == "run":
            if self.in_tui:
                raise WatchActionError("Refusing to run a cron job synchronously from inside the OMH TUI.")
            if not foreground:
                raise WatchActionError(
                    "Refusing to run a cron job without foreground=True; synchronous Hermes cron runs "
                    "can exceed 600s and must not run under a 30s timeout."
                )

        valid_job_id: str | None = None
        valid_incident_id: str | None = None
        if action in ("pause", "resume", "cancel", "run"):
            valid_job_id = _validate_job_id(job_id)
        elif action == "ack-incident":
            valid_incident_id = _validate_incident_id(incident_id)
            if job_id is not None:
                valid_job_id = _validate_job_id(job_id)
        elif action == "doctor":
            if job_id is not None:
                valid_job_id = _validate_job_id(job_id)

        if checkpoint is not None and valid_job_id is None:
            raise WatchActionError("A job_id is required when verifying a checkpoint.")

        before: WatchSnapshot | None = None
        if valid_job_id is not None and (action != "doctor" or checkpoint is not None):
            before = self.snapshot(prof_name, valid_job_id)
            if checkpoint is not None and before.checkpoint != checkpoint:
                raise RefreshRequired("Watch state changed. Nothing was submitted. Refresh to see its current state.")
            if action == "ack-incident" and checkpoint is not None and valid_incident_id not in before.open_incident_ids:
                raise RefreshRequired("The incident is no longer open on this watch. Nothing was submitted.")
            if (action == "pause" and not before.enabled) or (action == "resume" and before.enabled):
                state = "paused" if action == "pause" else "active"
                return WatchActionResult(
                    action, prof_name, valid_job_id, None, "noop", False, None, (),
                    f"{prof_name}:{valid_job_id} is already {state} (no-op).", "", snapshot=before,
                )

        if action == "pause":
            assert valid_job_id is not None
            cron_args: tuple[str, ...] = ("pause", valid_job_id)
        elif action == "resume":
            assert valid_job_id is not None
            cron_args = ("resume", valid_job_id)
        elif action == "cancel":
            assert valid_job_id is not None
            cron_args = ("cancel", valid_job_id)
        elif action == "ack-incident":
            assert valid_incident_id is not None
            cron_args = ("incidents", "ack", valid_incident_id)
        elif action == "doctor":
            cron_args = ("doctor",)
        else:  # action == "run"
            assert valid_job_id is not None
            cron_args = ("run", valid_job_id)

        argv, cwd, env = self._build_command(prof_name, *cron_args)

        if action == "run":
            try:
                proc = subprocess.run(
                    list(argv),
                    cwd=cwd,
                    env=env,
                    stdin=None,
                    stdout=None,
                    stderr=None,
                    timeout=None,
                    shell=False,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise WatchActionError(f"Failed to run Hermes CLI: {exc}") from exc
            after = self._safe_snapshot(prof_name, valid_job_id)
            ok = proc.returncode == 0
            return WatchActionResult(
                action=action,
                profile=prof_name,
                job_id=valid_job_id,
                incident_id=None,
                status="ok" if ok else "failed",
                changed=ok,
                returncode=proc.returncode,
                argv=argv,
                summary=(
                    f"Foreground run completed for {prof_name}:{valid_job_id}."
                    if ok
                    else f"Foreground run failed (exit {proc.returncode}) for {prof_name}:{valid_job_id}."
                ),
                output="",
                snapshot=after,
            )

        try:
            proc = subprocess.run(
                list(argv),
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=ACTION_TIMEOUT_SECONDS,
                shell=False,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return WatchActionResult(
                action=action,
                profile=prof_name,
                job_id=valid_job_id,
                incident_id=valid_incident_id,
                status="timed_out",
                changed=False,
                returncode=None,
                argv=argv,
                summary=f"Hermes timed out running cron {action}. Refresh to check the outcome before retrying.",
                output="",
                snapshot=before,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise WatchActionError(f"Failed to run Hermes CLI: {exc}") from exc

        return self._interpret_fast_result(
            action=action,
            profile=prof_name,
            job_id=valid_job_id,
            incident_id=valid_incident_id,
            argv=argv,
            proc=proc,
            before=before,
        )

    def _safe_snapshot(self, profile: str, job_id: str | None) -> WatchSnapshot | None:
        if job_id is None:
            return None
        try:
            return self.snapshot(profile, job_id)
        except (OSError, WatchActionError):
            return None

    def _interpret_fast_result(
        self,
        *,
        action: str,
        profile: str,
        job_id: str | None,
        incident_id: str | None,
        argv: tuple[str, ...],
        proc: subprocess.CompletedProcess[str],
        before: WatchSnapshot | None,
    ) -> WatchActionResult:
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
        output = _bounded_output(stdout, stderr)
        clean_stdout = _strip_ansi(stdout)
        code = proc.returncode

        if action == "doctor":
            if code == 0:
                return WatchActionResult(
                    action=action,
                    profile=profile,
                    job_id=job_id,
                    incident_id=None,
                    status="ok",
                    changed=False,
                    returncode=code,
                    argv=argv,
                    summary=f"Cron doctor found no issues for {profile}.",
                    output=output,
                    findings=(),
                    snapshot=before,
                )
            findings = _parse_doctor_findings(stdout)
            if code == 1 and findings:
                return WatchActionResult(
                    action=action,
                    profile=profile,
                    job_id=job_id,
                    incident_id=None,
                    status="findings",
                    changed=False,
                    returncode=code,
                    argv=argv,
                    summary=findings[0],
                    output=output,
                    findings=findings,
                    snapshot=before,
                )
            return WatchActionResult(
                action=action,
                profile=profile,
                job_id=job_id,
                incident_id=None,
                status="failed",
                changed=False,
                returncode=code,
                argv=argv,
                summary=f"Cron doctor failed (exit {code}) for {profile}.",
                output=output,
                findings=(),
                snapshot=before,
            )

        if code != 0:
            return WatchActionResult(
                action=action,
                profile=profile,
                job_id=job_id,
                incident_id=incident_id,
                status="failed",
                changed=False,
                returncode=code,
                argv=argv,
                summary=f"Hermes `cron {action}` failed (exit {code}).",
                output=output,
                snapshot=before,
            )

        after = self._safe_snapshot(profile, job_id)

        if action in ("pause", "resume") and after is None:
            return WatchActionResult(
                action, profile, job_id, None, "unverified", False, code, argv,
                f"Hermes returned successfully, but the current state of {profile}:{job_id} could not be verified.",
                output,
            )

        if action == "pause":
            if after is not None and not after.enabled:
                changed = before is None or before.enabled
                status = "changed" if changed else "noop"
                summary = (
                    f"Paused {profile}:{job_id}."
                    if changed
                    else f"{profile}:{job_id} was already paused (no-op)."
                )
            else:
                changed = False
                status = "noop"
                summary = f"Pause did not change enabled state for {profile}:{job_id}."
            return WatchActionResult(
                action=action,
                profile=profile,
                job_id=job_id,
                incident_id=None,
                status=status,
                changed=changed,
                returncode=code,
                argv=argv,
                summary=summary,
                output=output,
                snapshot=after,
            )

        if action == "resume":
            if after is not None and after.enabled:
                changed = before is None or not before.enabled
                status = "changed" if changed else "noop"
                summary = (
                    f"Resumed {profile}:{job_id}."
                    if changed
                    else f"{profile}:{job_id} was already active (no-op)."
                )
            else:
                changed = False
                status = "noop"
                summary = f"Resume did not enable {profile}:{job_id}."
            return WatchActionResult(
                action=action,
                profile=profile,
                job_id=job_id,
                incident_id=None,
                status=status,
                changed=changed,
                returncode=code,
                argv=argv,
                summary=summary,
                output=output,
                snapshot=after,
            )

        if action == "cancel":
            lowered = clean_stdout.lower()
            if "nothing to cancel" in lowered:
                changed = False
            elif "cancel requested" in lowered:
                changed = True
            elif before is not None and after is not None:
                changed = before.execution_state in ("running", "claimed") and after.execution_state not in (
                    "running",
                    "claimed",
                )
            else:
                changed = False
            status = "changed" if changed else "noop"
            summary = (
                f"Cancel requested for {profile}:{job_id}."
                if changed
                else f"Nothing to cancel for {profile}:{job_id} (no-op)."
            )
            return WatchActionResult(
                action=action,
                profile=profile,
                job_id=job_id,
                incident_id=None,
                status=status,
                changed=changed,
                returncode=code,
                argv=argv,
                summary=summary,
                output=output,
                snapshot=after,
            )

        # action == "ack-incident"
        lowered = clean_stdout.lower()
        if "not found or already closed" in lowered:
            changed = False
        elif "acknowledged" in lowered:
            if before is not None and after is not None and incident_id in after.open_incident_ids:
                changed = False
            else:
                changed = True
        elif before is not None and after is not None and incident_id is not None:
            changed = incident_id in before.open_incident_ids and incident_id not in after.open_incident_ids
        else:
            changed = False
        status = "changed" if changed else "noop"
        summary = (
            f"Acknowledged incident {incident_id} on {profile}."
            if changed
            else f"Incident {incident_id} on {profile} was not found or already closed (no-op)."
        )
        return WatchActionResult(
            action=action,
            profile=profile,
            job_id=job_id,
            incident_id=incident_id,
            status=status,
            changed=changed,
            returncode=code,
            argv=argv,
            summary=summary,
            output=output,
            snapshot=after,
        )
