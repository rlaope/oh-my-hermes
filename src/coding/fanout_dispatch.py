from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED
from concurrent.futures import CancelledError as FuturesCancelledError
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from concurrent.futures import wait as futures_wait
from dataclasses import dataclass, replace
from hashlib import sha1, sha256
import json
import os
from pathlib import Path, PurePosixPath
import random
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from tempfile import TemporaryDirectory
from uuid import uuid4
from contextlib import ExitStack, contextmanager, nullcontext
from typing import Any, BinaryIO, Callable, Collection, Iterable, Iterator, Mapping, Sequence

from ..runtime.artifacts import append_journal_observation, create_run, show_run
from ..system.approval_tier import TIER_AUTO_ALLOWED, resolve_approval_tier
from ..system.local_store import (
    FileLockTimeout,
    atomic_write_json,
    ensure_dir,
    file_lock,
    locked_json_update,
    read_json_object_result,
    utc_now,
)
from ..system.security_posture import resolve_security_posture
from ..system.metadata_safety import redact_metadata_text
from .fanout_output import FanoutOutput
from .fanout_executor_sessions import (
    FILE_EXPORT_PROTOCOL,
    FILE_EXPORT_REF,
    SessionBinding,
    SessionCapability,
    SessionDecoder,
    SessionReceipt,
    WorkspaceSnapshot,
    bound_session_fields,
    build_file_export_receipt,
    observe_session_export,
    observe_session_workspace,
    read_session_receipt,
)
from .executor_readiness import negotiate_session_capability, observe_session_binary, session_launch_path
from .executors import EXECUTOR_PROFILES, canonical_executor_profile
from . import user_executors
from .user_executors import ExecutorConfigError, ExecutorSpec, declares_cloud
from .fanout_remote_pr import REFUSAL_REMOTE_PR_NOT_AVAILABLE
from .fanout_capacity import (
    AdmissionBinding, CapacityBlocked, CapacityTrip, CodexAdmissionObserver, CodexAdmissionSource, LaunchCallable,
    CODEX_ADMISSION_SUPPORT, CAPACITY_STATUSES, OwnerLaunchGate, capacity_fields,
    capacity_summary, codex_admission_source, read_capacity_fields,
)
from .fanout_artifacts import fanout_contract_digest
from ..workflows.observation_journal import project_run_executor_session, read_observation_events
from .fanout_failure_diagnostics import build_failure_diagnostic
from ..workflows.observation_journal import project_run_failure_diagnostic
from ..system.paths import OmhPaths, find_project_root
from ..quality.cross_harness_adapter_sandbox import user_session_bus_hidden
from ._hermes_child_process import terminate_process_group
from .action_gate import recheck_safety_profile_revision
from .cause_recovery import attempt_conditions, limit_reset_text, plan_summary_line, recovery_plan
from .dispatch_failure_recovery import (
    FAILURE_KIND_CAPABILITY_GATE,
    HERMES_LANE_CONSENT,
    dispatch_unit_via_hermes_child,
    hermes_routing_available,
    CHOICE_HERMES,
    CHOICE_REPORT,
    CHOICE_RETARGET,
    CHOICE_WAIT,
    COOLDOWN_STATUS_AUTH,
    COOLDOWN_STATUS_LIMIT,
    ON_FAILURE_HERMES,
    ON_FAILURE_REPORT,
    ON_FAILURE_WAIT,
    FAILURE_KIND_AUTH_SHAPED,
    FAILURE_KIND_CREDENTIAL_HIDDEN,
    FAILURE_KIND_BINARY_MISSING,
    FAILURE_KIND_CRASH,
    FAILURE_KIND_LIMIT_SHAPED,
    FAILURE_KIND_WORKSPACE_BLOCKED,
    FAILURE_RECOVERY_CLAIM_BOUNDARY,
    FAILURE_RECOVERY_SCHEMA_VERSION,
    auth_shaped_label,
    credential_hidden_by_fence,
    build_repair_card,
    classify_failure_kind,
    clear_auth_failure_signal,
    prompt_recovery_choice,
    record_auth_failure_signal,
    recovery_candidates,
    recovery_decision,
    recovery_options,
    retarget_candidates,
    spawn_cooldown,
)
from .executor_capability_snapshots import (
    complete_executor_capability_snapshot,
    validate_executor_capability_snapshot,
)
from .executor_capabilities import legacy_executor_capability_projection
from .media_handoff_capabilities import FAIL_CLOSED_VERDICTS, build_executor_modality_decision
from .executor_progress import (
    ExecutorProgressError,
    build_progress_binding,
    build_safe_progress_signal,
    normalize_executor_profile,
    observe_executor_progress,
    write_progress_binding,
)
from .executor_readiness import probe_executor_readiness
from .fanout_admission import AdaptiveFanoutAdmission, reproduction_hold_released
from .fanout_artifact_sharing import plan_and_link_shared_artifacts
from .fanout_diagnostics_hook import run_post_green_diagnostics
from .fanout_final_review_hook import FinalReviewWaveEngine, run_final_review_after_integration
from .fanout_health_events import (
    FanoutHealthEvents,
    monotonic_milliseconds,
    write_fanout_health_event,
)
from .fanout_confinement import (
    FanoutFilesystemConfinement,
    external_search_path,
    observe_named_launch,
    named_launch_identity_holds,
    confinement_receipt,
    dispatcher_git_environment,
    owner_state_directories,
    git_roots_skip_reason,
    planned_fanout_filesystem_confinement,
    prepare_dispatcher_git_fence,
    prepare_fanout_filesystem_confinement,
)
from .fanout_environment import (
    ChildEnvironmentDecision,
    finalize_child_environment,
    resolve_child_environment,
)
from .diagnostic_execution import DiagnosticExecutionEngine
from .fanout_contracts import (
    FANOUT_CLAIM_BOUNDARY,
    FANOUT_CONTRACT_SCHEMA_VERSION,
    FANOUT_REPRODUCTION_CLAIM_BOUNDARY,
    FANOUT_REPRODUCTION_SCHEMA_VERSION,
    LEGACY_FANOUT_CONTRACT_SCHEMA_VERSION,
    REPRODUCTION_OBSERVED_EVENT,
    REPRODUCTION_UNIT_KIND,
    UNIT_VERIFICATION_OBSERVATION_SOURCE,
    FanoutContractError,
    require_shell_free_command,
    verification_command_argv,
)
from .fanout_clarification_dispatch import (
    bind_clarification, clarification_resume_journal, claim_answered_worktree,
    record_answer_redispatch, reported_producer_head,
)
from .fanout_clarification_records import ClarificationRecord
from .fanout_clarification_schema import ClarificationError
from .fanout_clarification import read_clarification, clarification_path
from .fanout_journal import (
    RESUME_HOLD_ACTIONS,
    RESUME_HOLD_SUCCEEDED,
    TERMINAL_SUCCEEDED,
    build_fanout_run_journal,
    gave_up,
    journal_unit_entry,
    never_started,
    plan_fanout_resume,
    resume_counts,
    write_fanout_run_journal,
)
from .fanout_review_budget import (
    ReviewDispatchBudget,
    normalized_review_role,
)
from .executor_account import observed_account_tag
from .inflight import (
    InflightMarkerError,
    clear_inflight_marker,
    read_inflight_markers,
    write_inflight_marker,
)
from .parallelism_policy import FANOUT_MAX_DEPTH_DEFAULT, FANOUT_RUN_SPAWN_CEILING_DEFAULT
from .codex_windows_sandbox import CODEX_WINDOWS_SANDBOX_BACKENDS
from .fanout_settings import merged_environment_policy, stored_codex_windows_sandbox
from .fanout_repair import (
    REPAIR_ATTEMPT_OBSERVED_EVENT,
    REPAIR_ATTEMPT_STARTED_EVENT,
    REPAIR_BUDGET_EXHAUSTED,
    REPAIR_IN_FLIGHT_STATUS,
    REPAIR_STATE_BLOCKED,
    REPAIR_STATE_NONE,
    REPAIR_STATE_PENDING,
    REPAIR_WORKTREE_MISSING,
    journal_repair_checks,
    declared_max_repair_attempts,
    observed_check_failure,
    project_unit_repair,
    repair_record,
    repair_trigger_checks,
)
from .fanout_retry import (
    FANOUT_MAX_RETRIES,
    RETRY_CLAIM_BOUNDARY,
    RETRY_POLICY_SCHEMA_VERSION,
    classify_unit_failure,
    evaluate_unit_retry,
)
from .unit_execution_state import (
    UNIT_STATE_AWAITING_INPUT,
    UNIT_STATE_FAILED,
    UNIT_STATE_PERMISSION_BLOCKED,
    UNIT_STATE_UNVERIFIED,
    UNIT_STATE_VERIFIED,
)
from .unit_progress import (
    assess_progress,
    empty_progress_evidence,
    stalled_for_seconds,
)
from .unit_prompt_assembly import (
    EDIT_ONLY_OMITTED_BLOCKS,
    AssembledPrompt,
    assemble_unit_prompt,
    recorded_model_route,
    unit_role as _unit_role,
)
from .workspace_preflight import (
    probe_workspace,
    workspace_preflight_reason,
    workspace_preflight_unit_state,
)
from .verification_execution import VerificationExecutionGate
from .verification_integration import run_post_integration_verification
from .verification_plan import VERIFICATION_PLAN_SCHEMA_VERSION, compile_verification_plan
from .postconditions import resolve_task_linked_postcondition, unresolved_task_linked_postcondition
from ..codegraph import build_codegraph
from .verification_receipts import SingleFlight
from .verification_runner import PlanRunContext, run_verification_plan
from .fanout_unit_results import (
    validate_check_rows,
    validate_unit_result,
    read_unit_result_input,
)
from .unit_telemetry import native_unit_telemetry, parse_unit_telemetry
from .pi_family_interop import (
    PI_DISTRIBUTION_AGENT_DIR_ENV,
    PI_DISTRIBUTION_BRAND_ENV,
    PI_DISTRIBUTION_HOST,
    PI_FORK_HOST,
)
from ..plugin_bundle.omh.run_records import FANOUT_DISPATCH_SCHEMA_VERSION, RUN_FILE

# A frozen unit whose owner is a profile id an older release wrote. The
# contract's digest pins that id, so the unit is refused under this status and
# the units are re-frozen, rather than reported as an invalid snapshot.
OWNER_PROFILE_RENAMED = "owner_profile_renamed"

# Grace between SIGTERM and SIGKILL when a unit group must die — the
# pi-family runtime's launcher uses the same 10s window before re-raising on itself.
UNIT_TERMINATE_GRACE_SECONDS = 10.0

# Unit statuses for a batch that was stopped. Four words, because the four
# facts an operator has to act on differently used to arrive as one
# (`interrupted`) or as `failed`:
#
#   cancelled                       -- this unit's process was running and the
#                                      dispatcher terminated its group. It may
#                                      have left a dirty worktree, so a resume
#                                      still asks the replay-safety question.
#   cancelled_outcome_unknown       -- the unit was in flight and its worker did
#                                      not come back within the terminate grace.
#                                      Whether it wrote anything is not known,
#                                      and saying so is the honest answer.
#   not_started_cancelled           -- the unit never spawned. Nothing exists to
#                                      preserve, so a resume re-attempts it.
#   blocked_by_cancelled_dependency -- the unit was admissible only behind a
#                                      unit that was cancelled. It is not a
#                                      failure of this unit and not the same as
#                                      being blocked behind one that failed.
#
# OMH records these; it does not claim it can cancel every external executor.
# The dispatcher can only terminate the process groups it spawned itself, and
# these words describe what it OBSERVED of that termination.
UNIT_STATUS_CANCELLED = "cancelled"
UNIT_STATUS_CANCELLED_OUTCOME_UNKNOWN = "cancelled_outcome_unknown"
UNIT_STATUS_NOT_STARTED_CANCELLED = "not_started_cancelled"
UNIT_STATUS_BLOCKED_BY_CANCELLED_DEPENDENCY = "blocked_by_cancelled_dependency"
CANCELLED_UNIT_STATUSES = frozenset(
    {
        UNIT_STATUS_CANCELLED,
        UNIT_STATUS_CANCELLED_OUTCOME_UNKNOWN,
        UNIT_STATUS_NOT_STARTED_CANCELLED,
        UNIT_STATUS_BLOCKED_BY_CANCELLED_DEPENDENCY,
    }
)

# Live unit process groups, registered by the signal-safe default runner so
# an interrupt terminates them instead of orphaning them to pid 1. The
# pi-family runtime shipped exactly this incident: a launcher blocked in spawnSync died on
# SIGTERM and its engine reparented to init, still writing into the tree.
# Injected test runners never register here. The lock is reentrant because
# the SIGTERM handler can fire while the main thread already holds it.
_LIVE_UNIT_LOCK = threading.RLock()
_LIVE_UNIT_GROUPS: dict[int, subprocess.Popen] = {}

# Set BEFORE any group is terminated, checked by workers before and after
# the owner gate and by the runner immediately after registering its child
# (register-then-check): either the terminator's snapshot contains the
# process, or the worker sees the flag — no spawn slips through the gap.
# One dispatch per process is the supported shape; the flag is cleared at
# dispatch entry.
_INTERRUPT_FLAG = threading.Event()


def _register_live_unit(process: subprocess.Popen) -> None:
    with _LIVE_UNIT_LOCK:
        _LIVE_UNIT_GROUPS[process.pid] = process


def _unregister_live_unit(process: subprocess.Popen) -> None:
    with _LIVE_UNIT_LOCK:
        _LIVE_UNIT_GROUPS.pop(process.pid, None)


def terminate_live_unit_groups(*, grace: float = UNIT_TERMINATE_GRACE_SECONDS) -> list[int]:
    """SIGTERM every live unit group, escalating to SIGKILL after `grace`.

    Sets the interrupt flag first so a worker that has not spawned yet
    refuses to, and a spawn racing this snapshot terminates itself on the
    runner's register-then-check.
    """
    _INTERRUPT_FLAG.set()
    with _LIVE_UNIT_LOCK:
        processes = list(_LIVE_UNIT_GROUPS.values())
    terminated: list[int] = []
    for process in processes:
        # The child may have been reaped between snapshot and signal; a
        # freed pid must not be signalled — the reaper refuses recycled
        # pids and the in-process path holds the same line.
        if process.poll() is None:
            terminate_process_group(process, grace, signal.SIGTERM)
        terminated.append(process.pid)
        _unregister_live_unit(process)
    return terminated


class _ExternalFenceLost(Exception):
    """A previously admitted external command no longer has its launch proof."""


def signal_safe_unit_runner(
    argv: Sequence[str],
    *,
    cwd: str | None = None,
    env: Mapping[str, str] | None = None,
    text: bool | None = None,
    errors: str | None = None,
    capture_output: bool = False,
    timeout: float | None = None,
    input: str | bytes | None = None,
    on_spawn: Callable[[subprocess.Popen[bytes] | subprocess.Popen[str]], None] | None = None,
    on_output: Callable[[str], None] | None = None,
    confinement_command: Sequence[str] | None = None,
    checked_command: Callable[[], Sequence[str]] | None = None,
    output_capture: FanoutOutput | None = None,
    launch: LaunchCallable | None = None,
) -> subprocess.CompletedProcess[bytes] | subprocess.CompletedProcess[str]:
    """Drop-in for `subprocess.run` that owns each child as a process group.

    A blocking `subprocess.run` orphans the agent CLI when the dispatcher
    dies: the child reparents to pid 1 and keeps writing into the worktree.
    A session-leader child can be terminated as a group on interrupt or
    timeout, and its pid is real state the fanout reaper can verify against
    the inflight marker. `on_spawn` hands the live process to the caller
    (the dispatch path records the pid in the unit's inflight marker).

    `on_output` receives the stdout captured SO FAR, at a fixed poll cadence
    while the child runs — the seam the dispatch path uses to read a unit's
    cumulative token telemetry mid-run instead of only after exit. It only
    engages for text-mode captured output (the dispatch path's shape); any
    other shape keeps the plain blocking `communicate` exactly as before.
    `input`, as for `subprocess.run`, is written to the child's stdin on that
    plain path (the workspace preflight hands git its blob this way, #2040).
    Without `input` the child's stdin is the null device, never the
    dispatcher's own (#2402): `codex exec` reads a piped stdin to EOF even
    with the prompt in argv, so a unit that inherited an agent shell's open
    pipe waited for an EOF that never came until its deadline.
    """
    if input is not None and (output_capture is not None or on_output is not None):
        raise ValueError("input is only supported on the plain communicate path")
    pipe = subprocess.PIPE if capture_output else None
    def spawn():
        return subprocess.Popen(
            list(checked_command() if checked_command is not None else (confinement_command or argv)),
            cwd=cwd,
            env=dict(env) if env is not None else None,
            text=False if output_capture is not None else text,
            errors=None if output_capture is not None else errors,
            stdin=subprocess.DEVNULL if input is None else subprocess.PIPE,
            stdout=pipe,
            stderr=pipe,
            start_new_session=os.name != "nt",
        )
    process = spawn() if launch is None else launch(spawn)
    with process:
        _register_live_unit(process)
        try:
            # Register-then-check: a spawn racing the interrupt either lands
            # in the terminator's snapshot or sees the flag here and dies at
            # once instead of outliving the dispatcher.
            if _INTERRUPT_FLAG.is_set():
                terminate_process_group(process, UNIT_TERMINATE_GRACE_SECONDS, signal.SIGTERM)
            try:
                if on_spawn is not None:
                    on_spawn(process)
            except Exception:
                # A raising hook must not leak the child it was handed.
                terminate_process_group(process, UNIT_TERMINATE_GRACE_SECONDS, signal.SIGTERM)
                raise
            if output_capture is not None:
                _capture_binary_output(process, output_capture, timeout=timeout, on_output=on_output)
                stdout, stderr = '', ''
            elif on_output is not None and capture_output and text:
                stdout, stderr = _communicate_with_output_polls(
                    process,
                    timeout=timeout,
                    on_output=on_output,
                    poll_seconds=UNIT_OUTPUT_POLL_SECONDS,
                )
            else:
                stdout, stderr = process.communicate(input=input, timeout=timeout)
        except subprocess.TimeoutExpired:
            # The whole group dies with the leader — a timed-out unit must
            # not leave grandchildren running against the worktree.
            terminate_process_group(process, UNIT_TERMINATE_GRACE_SECONDS, signal.SIGTERM)
            raise
        finally:
            if output_capture is not None:
                output_capture.finish_pending()
            _unregister_live_unit(process)
    return subprocess.CompletedProcess(list(argv), int(process.returncode or 0), stdout, stderr)


# Capability marker, not an identity check: a wrapper (functools.partial, a
# retry decorator) can propagate it so the dispatch path keeps recording the
# reapable pid instead of silently dropping it.
signal_safe_unit_runner.accepts_on_spawn = True  # type: ignore[attr-defined]
# Same marker pattern for the mid-run stdout seam: injected test runners keep
# the plain protocol unless they opt in, exactly like `accepts_on_spawn`.
signal_safe_unit_runner.accepts_on_output = True  # type: ignore[attr-defined]
setattr(signal_safe_unit_runner, 'accepts_output_capture', True)
setattr(signal_safe_unit_runner, 'accepts_launch', True)


def _capture_binary_output(
    process: subprocess.Popen[bytes], capture: FanoutOutput, *, timeout: float | None,
    on_output: Callable[[str], None] | None,
) -> None:
    """Drain bounded binary chunks, propagate observer faults, and always reap.

    Each reader owns one pipe. A fault terminates the owned group immediately;
    readers continue draining without observers until EOF, then the caller sees
    the original fault. Neither reader accumulates a raw stream.
    """
    errors: list[BaseException] = []
    failed = threading.Event()
    deadline = None if timeout is None else time.monotonic() + timeout

    def drain(name: str, stream: BinaryIO) -> None:
        try:
            while chunk := os.read(stream.fileno(), 8192):
                if not failed.is_set():
                    capture.feed(name, chunk)
                    if name == 'stdout' and on_output is not None:
                        # Only bounded allowlisted counters enter the old HUD hook.
                        _snapshot_output(on_output, [json.dumps({'usage': capture.usage})])
        except BaseException as exc:
            errors.append(exc)
            failed.set()
            _ = terminate_process_group(process, UNIT_TERMINATE_GRACE_SECONDS, signal.SIGTERM)

    threads = [threading.Thread(target=drain, args=(name, stream))
               for name, stream in (('stdout', process.stdout), ('stderr', process.stderr))
               if stream is not None]
    for thread in threads:
        thread.start()
    complete = False
    try:
        _ = process.wait(timeout=timeout)
        for thread in threads:
            remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
            thread.join(timeout=remaining)
            if thread.is_alive():
                assert timeout is not None
                raise subprocess.TimeoutExpired(process.args, timeout)
        if errors:
            raise errors[0]
        complete = True
    finally:
        if not complete:
            failed.set()
            _ = terminate_process_group(process, UNIT_TERMINATE_GRACE_SECONDS, signal.SIGTERM)
        for thread in threads:
            thread.join(timeout=UNIT_TERMINATE_GRACE_SECONDS)
            if thread.is_alive():
                raise RuntimeError('fanout_output_drain_not_reaped')
        capture.finish_pending(complete=complete)

# Cadence of mid-run stdout snapshots handed to `on_output`. Also the upper
# bound the poll loop waits between liveness checks, so timeout precision is
# never worse than one poll step.
UNIT_OUTPUT_POLL_SECONDS = 5.0


def _drain_stream(stream: Any, chunks: list[str]) -> None:
    # Line-at-a-time on purpose: a text stream's `read(n)` blocks until n
    # characters accumulate, which starves the mid-run snapshots of
    # everything until EOF. `readline` returns as each line lands — the
    # exact granularity of the JSONL telemetry the snapshots exist to carry.
    try:
        while True:
            line = stream.readline()
            if not line:
                return
            chunks.append(line)
    except (OSError, ValueError):
        # A pipe closing mid-read (interrupt, group kill) ends the drain; the
        # chunks captured before that still return to the caller.
        return


def _snapshot_output(on_output: Callable[[str], None], chunks: list[str]) -> None:
    try:
        on_output("".join(chunks))
    except Exception:
        # A raising snapshot hook is telemetry-only narration; unlike a
        # raising on_spawn hook it must never kill the unit it observes.
        return


def _communicate_with_output_polls(
    process: subprocess.Popen,
    *,
    timeout: float | None,
    on_output: Callable[[str], None],
    poll_seconds: float,
) -> tuple[str, str]:
    """`communicate()` with periodic mid-run stdout snapshots.

    Reader threads drain both pipes continuously (the same deadlock guard
    `communicate` provides), while the waiting thread wakes every poll step
    to hand `on_output` the stdout collected so far. The overall timeout
    keeps `communicate`'s contract: `TimeoutExpired` raises to the caller,
    who terminates the group.
    """
    collected: dict[str, list[str]] = {"stdout": [], "stderr": []}
    threads: list[threading.Thread] = []
    for name, stream in (("stdout", process.stdout), ("stderr", process.stderr)):
        if stream is None:
            continue
        thread = threading.Thread(target=_drain_stream, args=(stream, collected[name]), daemon=True)
        thread.start()
        threads.append(thread)
    deadline = None if timeout is None else time.monotonic() + float(timeout)
    step = max(0.2, float(poll_seconds))
    while True:
        wait_for = step
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(process.args, float(timeout or 0))
            wait_for = min(step, remaining)
        try:
            process.wait(timeout=wait_for)
            break
        except subprocess.TimeoutExpired:
            _snapshot_output(on_output, collected["stdout"])
    for thread in threads:
        thread.join(timeout=UNIT_TERMINATE_GRACE_SECONDS)
    return "".join(collected["stdout"]), "".join(collected["stderr"])


# Spacing between real agent-CLI spawn starts of one fanout. Providers cache
# prompt prefixes by exact bytes, and a cache entry is readable only once the
# first response starts streaming — parallel identical-prefix requests each
# pay a full cache write. Two seconds gives the first dispatch a head start
# at writing the cache its siblings read without materially delaying a batch.
CACHE_WARM_SPAWN_STAGGER_SECONDS: float = 2.0


class _SpawnStagger:
    """Spaces real agent-CLI spawn starts so the first request writes the
    provider prompt cache the siblings read; parallel identical requests
    would each pay a full cache write."""

    def __init__(
        self,
        interval: float,
        *,
        # The clock and sleep are injected, same seam as the retry policy's
        # `sleep` parameter below, so the reservation schedule this class
        # computes is assertable without a real clock and without a single
        # wall-clock sleep in a test.
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._interval = max(0.0, interval)
        self._lock = threading.Lock()
        self._next = 0.0
        self._monotonic = monotonic
        self._sleep = sleep

    def reserve(self) -> None:
        with self._lock:
            now = self._monotonic()
            slot = max(now, self._next)
            self._next = slot + self._interval
        # time.sleep can wake up to a timer tick early on Windows waitable
        # timers, which would collapse the spacing; loop until the slot is
        # actually reached on the monotonic clock.
        while True:
            now = self._monotonic()
            if now >= slot:
                return
            self._sleep(slot - now)


# Lineage stamp carried into every child environment this module spawns.
# `_DEPTH` is how many dispatch generations deep that child already is (the
# operator's own invocation is depth 0, its children run at depth 1);
# `_LINEAGE` is the human-readable chain of `<fanout_id>:<unit_id>` steps that
# got there, so a refusal names which run it came out of instead of only
# reporting a number. Both are namespaced under OMH_ and are the only thing
# the guard reads: a child cannot be trusted to report its own depth, but it
# cannot forge a smaller one either without the operator editing the env by
# hand, which is the same trust boundary every other env tunable has.
FANOUT_DEPTH_ENV_VAR = "OMH_FANOUT_DEPTH"
FANOUT_LINEAGE_ENV_VAR = "OMH_FANOUT_LINEAGE"
# Hermes injects the spawning conversation's session-db id into every terminal
# command's environment (`tools/environments/local._inject_session_context_env`,
# the same value `processes.json` records as `parent_session_id`). Recorded on
# the units a dispatch ran so a cost receipt can attribute them to that
# conversation from a field, never from timing.
HERMES_SESSION_ID_ENV_VAR = "HERMES_SESSION_ID"
_ORIGIN_SESSION_ID_RE = re.compile(r"[A-Za-z0-9_.:@-]{1,160}")


def hermes_origin_session_id(environ: Mapping[str, str] | None = None) -> str:
    """The originating Hermes session id, or "" when absent or not id-shaped."""
    value = str((os.environ if environ is None else environ).get(HERMES_SESSION_ID_ENV_VAR, "") or "").strip()
    return value if _ORIGIN_SESSION_ID_RE.fullmatch(value) else ""
# A lineage chain is metadata on a refusal, not a queue: bound it so a
# pathological nesting cannot grow the child environment without limit.
_MAX_LINEAGE_CHARS = 512
FANOUT_DEPTH_REFUSAL_REASON = "fanout_depth_exceeded"
SPAWN_CEILING_STATUS = "spawn_ceiling_reached"
FANOUT_SPAWN_GUARD_CLAIM_BOUNDARY = (
    "The spawn guard bounds how many local agent-CLI processes one `omh coding fanout dispatch` run may "
    "start and how deep dispatch may nest. It is a refusal, not verification, review, or merge evidence, "
    "and a run inside its bounds is not thereby correct."
)


def read_fanout_depth(env: Mapping[str, str]) -> int:
    """The dispatch generation this process is already running at.

    Anything this module did not write reads as depth 0 — an absent marker is
    the ordinary operator invocation, and a corrupt one must not accidentally
    read as a LARGER depth that refuses a legitimate run. ASCII digits only:
    `str.isdigit()` alone accepts Arabic-Indic and other decimal forms that
    `int()` then parses into a depth nothing here ever stamped.
    """
    raw = str(env.get(FANOUT_DEPTH_ENV_VAR, "") or "").strip()
    if not raw.isascii() or not raw.isdigit():
        return 0
    return int(raw)


def fanout_child_environment(
    base_env: Mapping[str, str],
    *,
    depth: int,
    fanout_id: str,
    unit_id: str,
    owner: str = "",
    purpose: str = "owner",
    declaration: Mapping[str, object] | None = None,
) -> ChildEnvironmentDecision:
    """Build one policy-filtered child environment before confinement or spawn."""
    decision = resolve_child_environment(
        base_env,
        owner=owner,
        purpose=purpose,
        declaration=declaration,
    )
    if not decision.ready:
        return decision
    lineage_step = f"{fanout_id or 'unrecorded'}:{unit_id}"
    parent_lineage = str(base_env.get(FANOUT_LINEAGE_ENV_VAR, "") or "").strip()
    lineage = f"{parent_lineage}/{lineage_step}" if parent_lineage else lineage_step
    child_env = {
        **decision.environment,
        FANOUT_DEPTH_ENV_VAR: str(depth + 1),
        FANOUT_LINEAGE_ENV_VAR: lineage[-_MAX_LINEAGE_CHARS:],
    }
    if "PYTHONDONTWRITEBYTECODE" not in decision._denied:
        child_env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    if owner == "pi-family-runtime" and purpose == "owner":
        host = pi_family_host()
        environment_variable = {
            "pi": "PI_CODING_AGENT_DIR",
            PI_DISTRIBUTION_HOST: PI_DISTRIBUTION_AGENT_DIR_ENV,
            PI_FORK_HOST: "PI_CODING_AGENT_DIR",
        }.get(host)
        if environment_variable is not None:
            state_directories = owner_state_directories(owner, child_env)
            if len(state_directories) == 1:
                # A direct pi-family spawn must not inherit an ambient distribution brand.
                child_env.pop(PI_DISTRIBUTION_BRAND_ENV, None)
                child_env[environment_variable] = str(state_directories[0])
    return finalize_child_environment(decision, child_env)


def fanout_child_env(
    base_env: Mapping[str, str],
    *,
    depth: int,
    fanout_id: str,
    unit_id: str,
    owner: str = "",
) -> dict[str, str]:
    """Compatibility view of the policy-filtered owner child environment."""
    return fanout_child_environment(
        base_env,
        depth=depth,
        fanout_id=fanout_id,
        unit_id=unit_id,
        owner=owner,
    ).environment


class _SpawnLedger:
    """The per-run total-spawn budget, claimed once per real agent-CLI start.

    Separate from the pool width on purpose: the pool bounds how many units
    run at once, this bounds how many are ever started by one run. A claim is
    taken BEFORE the unit worktree is created, so a refused unit costs nothing
    and leaves nothing behind to clean up.
    """

    def __init__(self, ceiling: int) -> None:
        self.ceiling = max(1, int(ceiling))
        self._lock = threading.Lock()
        self._claimed = 0

    def claim(self) -> bool:
        with self._lock:
            if self._claimed >= self.ceiling:
                return False
            self._claimed += 1
            return True

    def release(self) -> None:
        """Return a claim when a later admission reservation refuses the spawn."""
        with self._lock:
            self._claimed -= 1

    @property
    def claimed(self) -> int:
        with self._lock:
            return self._claimed


DISPATCH_CLAIM_BOUNDARY = (
    "A dispatch summary records observed local subprocess activity only. It is not verification, review, CI, "
    "merge-readiness, or merge evidence, and omh never merges unit branches itself."
)
UNIT_VERIFICATION_CLAIM_BOUNDARY = (
    "A dispatcher verification row records that omh itself ran one command the contract declared, in that "
    "unit's worktree, and what it exited with. It is not review, CI, merge-readiness, or merge evidence, "
    "and a passing command proves only that command."
)
# Ten minutes per command. The field exists to carry unit-test and byte-gate
# commands, which finish well inside that; the ceiling is here so one hung
# command cannot hold a whole dispatch open.
_VERIFICATION_COMMAND_TIMEOUT = 600
EXECUTOR_LIMIT_SIGNALS_SCHEMA_VERSION = "executor_limit_signals/v1"
EXECUTOR_LIMIT_SIGNALS_CLAIM_BOUNDARY = (
    "A limit signal records that one observed local dispatch failure matched a rate/usage-limit shape. "
    "It is not provider quota truth, not an entitlement statement, and it expires as evidence the moment "
    "the provider state changes."
)

# Deterministic limit-shape patterns, matched case-insensitively over the
# in-memory stdout/stderr tails of a FAILED spawn only. Only the boolean and
# the matched label are persisted — never the matched text itself. Every
# pattern is anchored to limit context: bare "429" or "quota" would match a
# stack-trace line number or a disk-quota message and fabricate provider
# evidence from unrelated text.
_LIMIT_SHAPED_PATTERNS: tuple[tuple[str, str], ...] = (
    ("rate_limit", "rate limit"),
    ("usage_limit", "usage limit"),
    ("quota_exceeded", "quota exceed"),
    ("quota_exceeded", "quota exhaust"),
    ("quota_exceeded", "api quota"),
    ("http_429", "status 429"),
    ("http_429", "error 429"),
    ("http_429", "http 429"),
    ("http_429", "429 too many"),
    ("credit", "insufficient credit"),
    ("credit", "out of credits"),
    ("limit_reached", "limit reached"),
    # Observed 2026-09-11: two dispatches ended with "You've hit your session
    # limit · resets 6:10pm (Asia/Seoul)" and classified as `crash`, because
    # every pattern above wants "rate", "usage", "quota", a 429, a credit, or
    # the exact words "limit reached". A session limit is the same thing those
    # describe -- the provider declining to serve this owner until a stated
    # reset -- so it belongs in the recoverable lane, not the terminal one.
    # Anchored on the possessive phrasing and on "session limit" together:
    # a bare "session" matches half of this repo's own narration.
    ("session_limit", "session limit"),
    ("session_limit", "hit your limit"),
)

# Spawnability is a data property: profiles listed here have a local headless
# CLI template. Every other profile (hermes, the omx/pi-family/omc runtimes, generic,
# unassigned) gets a prepared-prompt fallback and is never spawned.
DISPATCH_COMMAND_TEMPLATES: dict[str, tuple[str, ...]] = {
    "codex": ("codex", "exec", "{prompt}"),
    # acceptEdits alone lets Claude edit files but blocks the `git add/commit`
    # the unit prompt asks for (observed in the first live dispatch);
    # allowedTools grants exactly those two git verbs, nothing broader.
    "claude-code": (
        "claude",
        "-p",
        "{prompt}",
        "--permission-mode",
        "acceptEdits",
        "--allowedTools",
        "Bash(git add:*),Bash(git commit:*)",
    ),
    # The pi-family runtime ships as an extension of a pi-family host CLI
    # (usually `pi`, or pi's distribution host with the same headless surface) or of
    # opencode. The host is DETECTED at dispatch time in a fixed order —
    # see PI_FAMILY_HOST_CANDIDATES — and the placeholder below is
    # replaced by the detected host's template; no personal stack is
    # hardcoded. The pi-family surface was validated in a live bridge
    # dispatch (2026-07, the distribution host): `--print --no-session` completes
    # non-interactively with clean exit codes on failure, and the
    # `workspace` permission preset allowed file creation plus exactly the
    # `git add`/`git commit` the unit prompt asks for. The opencode
    # template is prepared from `opencode run --help` (model/variant flags
    # verified locally); its permission behavior validates on first live
    # dispatch, claude-template precedent.
    "pi-family-runtime": (
        PI_DISTRIBUTION_HOST,
        "--print",
        "--no-session",
        "--permission-preset",
        "workspace",
        "{prompt}",
    ),
}

# Fixed detection order for the pi-family runtime's local host CLI: first on PATH
# wins ("usually pi" — user-stated common case; then pi's distribution host;
# then the pi fork host; opencode hosts the runtime as a plugin). Both layouts — pi-family host CLI and
# opencode plugin — are first-class dispatch hosts. Detection is
# presence-only and recorded implicitly by argv[0]/probe command. Model
# CONFIG, by contrast, is currently read only from the opencode config path
# (see MODEL_INVENTORY_CATALOG_PROFILE in model_inventory): a pi-only
# install still dispatches, but its routes degrade to `no_model_catalog`.
PI_FAMILY_HOST_CANDIDATES: tuple[str, ...] = ("pi", PI_DISTRIBUTION_HOST, PI_FORK_HOST, "opencode")

_PI_FAMILY_HOST_TEMPLATES: dict[str, dict[str, tuple[str, ...] | int | None]] = {
    "pi": {
        "argv": ("pi", "--print", "--no-session", "--permission-preset", "workspace", "{prompt}"),
        "model": ("--model", "{model}"),
        "effort": ("--thinking", "{effort}"),
        "insert": 5,
    },
    PI_DISTRIBUTION_HOST: {
        "argv": (PI_DISTRIBUTION_HOST, "--print", "--no-session", "--permission-preset", "workspace", "{prompt}"),
        "model": ("--model", "{model}"),
        "effort": ("--thinking", "{effort}"),
        "insert": 5,
    },
    # The fork host's print mode (`--print`, `--no-session`) matches pi's, but
    # it has no `--permission-preset`: approvals are `--approval-mode`, whose
    # default is `yolo`. Print mode cannot answer an approval prompt, so a
    # stricter mode would refuse the first shell call; no approval flag is
    # passed and the default applies. Write confinement does not come from a
    # flag on any host: it is the dispatcher's unit worktree cwd plus the
    # fanout filesystem confinement. `--` ends flag parsing, so a prompt that
    # starts with `-` stays message text.
    PI_FORK_HOST: {
        "argv": (PI_FORK_HOST, "--print", "--no-session", "--", "{prompt}"),
        "model": ("--model", "{model}"),
        "effort": ("--thinking", "{effort}"),
        "insert": 3,
    },
    "opencode": {
        "argv": ("opencode", "run", "{prompt}"),
        "model": ("--model", "{model}"),
        "effort": ("--variant", "{effort}"),
        "insert": 2,
    },
}


def pi_family_host(which: Callable[[str], str | None] | None = None) -> str | None:
    """Return the first pi-family host CLI present on PATH, or None.

    The default resolves `shutil.which` at CALL time (a def-time default
    would freeze the binding and make the probe untestable/unpatchable).
    """
    resolved_which = shutil.which if which is None else which
    for candidate in PI_FAMILY_HOST_CANDIDATES:
        if resolved_which(candidate):
            return candidate
    return None


# Model routing is prepared metadata on the unit handoff; these fragments turn
# it into argv only at dispatch time. Codex takes options before the prompt
# positional; claude accepts them anywhere, so they append after the pinned
# base argv to keep the no-route argv byte-identical to the template.
DISPATCH_MODEL_OPTION_TEMPLATES: dict[str, tuple[str, ...]] = {
    "codex": ("--model", "{model}"),
    "claude-code": ("--model", "{model}"),
    # pi-family hosts take `provider/model` ids — exactly the form inventory-derived
    # routes carry.
    "pi-family-runtime": ("--model", "{model}"),
}
DISPATCH_REASONING_OPTION_TEMPLATES: dict[str, tuple[str, ...]] = {
    # `-c` values parse as TOML with a raw-string fallback, so a bare effort
    # level is accepted verbatim (verified against `codex exec --help`).
    "codex": ("--config", "model_reasoning_effort={effort}"),
    "claude-code": ("--effort", "{effort}"),
    # pi-family thinking levels (off|minimal|low|medium|high|xhigh|max) are a
    # superset of the effort ladder, so routed efforts map verbatim.
    "pi-family-runtime": ("--thinking", "{effort}"),
}
# pi-family hosts treat trailing tokens as message positionals, so options insert
# before the prompt like codex; claude accepts them anywhere and appends.
_DISPATCH_OPTION_INSERT_INDEX: dict[str, int | None] = {"codex": 2, "claude-code": None, "pi-family-runtime": 5}


# What the journal says when the executor's own sandbox explains a unit with no
# result. Each names the fix, since the cause is otherwise visible only in the
# executor's session log (#2471).
_SANDBOX_REFUSAL_SUMMARIES = {
    'executor_sandbox_read_only': (
        "Executor sandbox was read-only; the unit's writes were refused. On native Windows set "
        "[windows] sandbox in Codex config.toml or codex.windows_sandbox in OMH fanout settings."
    ),
    'executor_sandbox_start_failed': (
        "Executor sandbox failed to start; the unit's shell commands never ran. Check the "
        "variables the sandbox names against the child environment receipt."
    ),
}


def build_dispatch_argv(
    owner: str,
    prompt: str,
    model_route: Mapping[str, Any] | None = None,
) -> list[str] | None:
    """Return the spawn argv for one owner, or None when the owner has no template.

    Without a model route the argv is byte-identical to the base template; a
    routed model/effort inserts the per-owner option fragments only.

    The shipped tables are the only authority here, so codex, claude-code and
    the pi family stay byte-identical. The signature stays (owner, prompt,
    model_route): fixtures across the suite substitute this function. A
    user-declared or preset executor renders through `build_user_executor_argv`.
    """
    if owner == "pi-family-runtime":
        host = pi_family_host()
        if host is None:
            return None
        host_table = _PI_FAMILY_HOST_TEMPLATES[host]
        template = host_table["argv"]
        model_template = host_table["model"]
        effort_template = host_table["effort"]
        insert_index = host_table["insert"]
    else:
        template = DISPATCH_COMMAND_TEMPLATES.get(owner)
        model_template = DISPATCH_MODEL_OPTION_TEMPLATES.get(owner, ())
        effort_template = DISPATCH_REASONING_OPTION_TEMPLATES.get(owner, ())
        insert_index = _DISPATCH_OPTION_INSERT_INDEX.get(owner)
    if template is None:
        return None
    argv = [part.replace("{prompt}", prompt) for part in template]
    route = model_route or {}
    options: list[str] = []
    model = str(route.get("selected_model", "") or "")
    effort = str(route.get("selected_reasoning_effort", "") or "")
    if model:
        options.extend(part.replace("{model}", model) for part in model_template)
    if effort:
        options.extend(part.replace("{effort}", effort) for part in effort_template)
    if not options:
        return argv
    insert_at = insert_index
    if insert_at is None:
        return argv + options
    return argv[:insert_at] + options + argv[insert_at:]


def build_user_executor_argv(
    owner: str,
    prompt: str,
    model_route: Mapping[str, Any] | None = None,
    *,
    spec: object | None,
    prompt_file: Path | None = None,
    session_file: Path | None = None,
    session_id: str | None = None,
) -> list[str] | None:
    """The spawn argv for a user-declared or preset executor.

    `{prompt}` is one argv element whatever it contains; `{prompt_file}` names
    the dispatcher-written file the caller prepared. A built-in owner never
    renders here, so its argv cannot depend on the registry.

    `None` still means unspawnable: a built-in owner with no template (hermes,
    the runtimes, generic) and an owner with no loaded definition both keep
    their prepared-prompt fallback. A spec answers only for its own id, so a
    caller cannot hand one owner's definition to another.
    """
    if spec is None or str(getattr(spec, "id", "")) != owner:
        return None
    from .executors import EXECUTOR_PROFILES
    from .user_executors import render_user_argv

    if owner in EXECUTOR_PROFILES:
        return None
    route = model_route or {}
    return render_user_argv(
        spec,  # type: ignore[arg-type]
        prompt=prompt,
        prompt_file=prompt_file,
        model=str(route.get("selected_model", "") or ""),
        effort=str(route.get("selected_reasoning_effort", "") or ""),
        session_file=session_file,
        session_id=session_id,
    )


EXECUTOR_SCRATCH_PREFIX = ".omh-executor-tmp-"


def _declared_session_export(spec: object | None) -> tuple[str, ...]:
    """The `session.export` fragment an executor declared, or an empty tuple."""
    return tuple(str(part) for part in (getattr(spec, "export", ()) or ()))


def _declared_session_resume(spec: object | None) -> tuple[str, ...]:
    """The `session.resume` fragment an executor declared, or an empty tuple."""
    return tuple(str(part) for part in (getattr(spec, "resume", ()) or ()))


def _plan_executor_resume(
    *, owner: str, spec: object | None, repair: Mapping[str, Any] | None,
    receipt: SessionReceipt | None, recovery_snapshot: str | None,
    workspace: WorkspaceSnapshot | None, capability: SessionCapability | None,
    fanout_id: str, unit_id: str, run_ref: str, contract_digest: str, base_sha: str,
    foreign_references: frozenset[str],
) -> tuple[str | None, str]:
    """The id a budgeted repair may re-enter one session with, and the reason.

    Only an explicit budgeted repair qualifies, and only against the receipt the
    immediately preceding attempt recorded: same owner and frozen contract,
    same fanout/unit/run/base, the same worktree incarnation at the very head
    that receipt ended on, the same binary bytes, and a recovery state that the
    dispatcher re-observed rather than assumed. An id another unit also claims
    is ambiguous and is never reused. Anything short of that starts a FRESH
    repair and says which check it failed, so a later reader is never told a
    session continued when it did not.
    """
    if not _declared_session_resume(spec):
        return None, "no_resume_declared"
    if repair is None:
        return None, "not_a_repair"
    if receipt is None:
        return None, "no_prior_receipt"
    if receipt.capability.protocol != FILE_EXPORT_PROTOCOL:
        return None, "not_user_export"
    binding = receipt.binding
    if (receipt.capability.executor != owner or binding.fanout_id != fanout_id
            or binding.unit_id != unit_id or binding.run_ref != run_ref
            or binding.contract_digest != contract_digest or binding.base_sha != base_sha):
        return None, "binding_changed"
    if receipt.reference is None:
        return None, "no_id"
    if receipt.reference in foreign_references:
        return None, "duplicate_reference"
    if receipt.end_head is None:
        return None, "end_revision_not_observed"
    if (workspace is None or workspace.path != binding.worktree_path
            or workspace.incarnation != binding.worktree_incarnation
            or workspace.head != receipt.end_head):
        return None, "stale_workspace"
    if (workspace.dirty or recovery_snapshot is not None) and (
        recovery_snapshot is None or workspace.recovery_snapshot != recovery_snapshot
    ):
        return None, "recovery_snapshot_mismatch"
    if capability is None or capability.binary_identity != receipt.capability.binary_identity:
        return None, "binary_changed"
    return receipt.reference, "same_session"


@dataclass(frozen=True)
class _ExecutorScratch:
    path: Path
    parent_fd: int
    fd: int

    def still_named(self) -> bool:
        return os.path.samestat(os.fstat(self.fd), os.stat(
            self.path.name, dir_fd=self.parent_fd, follow_symlinks=False))


def _prepare_executor_scratch(worktree: Path, attempt_id: str, prompt: str) -> _ExecutorScratch | None:
    """Exclusively allocate and pin the private exchange directory for this attempt."""
    if not (getattr(os, "O_NOFOLLOW", 0) and getattr(os, "O_DIRECTORY", 0)
            and os.open in os.supports_dir_fd and os.listdir in os.supports_fd
            and shutil.rmtree.avoids_symlink_attacks):
        return None
    path = worktree / f"{EXECUTOR_SCRATCH_PREFIX}{attempt_id}"
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        parent_fd = os.open(worktree, flags)
    except OSError:
        return None
    try:
        os.mkdir(path.name, mode=0o700, dir_fd=parent_fd)
        fd = os.open(path.name, flags, dir_fd=parent_fd)
    except OSError:
        os.close(parent_fd)
        return None  # Never clean a preexisting or substituted directory.
    scratch = _ExecutorScratch(path, parent_fd, fd)
    try:
        for name, data in ((".gitignore", "*\n"), ("prompt.txt", prompt)):
            file_fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            with os.fdopen(file_fd, "wb") as stream:
                stream.write(data.encode("utf-8"))
    except OSError:
        _remove_executor_scratch(scratch)
        return None
    return scratch


def _remove_executor_scratch(scratch: _ExecutorScratch | None) -> None:
    """Clean all entries through the original descriptor, never a replacement."""
    if scratch is None:
        return
    try:
        # Even after a rename, our original handle (not the new pathname)
        # still owns the raw exchange and any backup copies in it.
        os.fchmod(scratch.fd, 0o700)
        for name in os.listdir(scratch.fd):
            try:
                os.unlink(name, dir_fd=scratch.fd)  # Links are unlinked, not followed.
            except (IsADirectoryError, PermissionError):
                shutil.rmtree(name, dir_fd=scratch.fd)  # fd-safe implementation required above.
        if scratch.still_named():
            os.rmdir(scratch.path.name, dir_fd=scratch.parent_fd)
    except OSError:
        pass  # May have disappeared; never try again by absolute pathname.
    finally:
        os.close(scratch.fd)
        os.close(scratch.parent_fd)


def _external_history_refusal(runner: Callable[..., Any], worktree: Path, base: str) -> str:
    """Inspect each base..HEAD commit against all its parents, including merge parents."""
    head = (_git_text(runner, worktree, ["git", "--no-lazy-fetch", "rev-parse", "HEAD"]) or "").strip()
    oid = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
    if not all(oid.fullmatch(value) for value in (base, head)):
        return "executor_history_unverified"
    if _git_text(runner, worktree, ["git", "--no-lazy-fetch", "merge-base", "--is-ancestor", base, head]) is None:
        return "executor_history_unverified"

    pending, seen = [head], {base}
    while pending:
        commit = pending.pop()
        if commit in seen:
            continue
        seen.add(commit)
        # Stop at every ancestor of base, not just base itself: a merged
        # branch can fork from older history. --independent returns only
        # base exactly when the commit is already reachable from it.
        tips = _git_text(runner, worktree, ["git", "--no-lazy-fetch", "merge-base", "--independent", base, commit])
        if not tips:
            return "executor_history_unverified"
        if tips.strip() == base:
            continue
        parent_ids = _git_text(runner, worktree, ["git", "--no-lazy-fetch", "rev-parse", "--revs-only", f"{commit}^@"])
        if parent_ids is None:
            return "executor_history_unverified"
        parents = parent_ids.splitlines()
        if not all(oid.fullmatch(parent) for parent in parents):
            return "executor_history_unverified"
        pending.extend(parents)
        if not parents:
            # A merged, unrelated root adds its paths relative to Git's empty tree.
            parents = [(sha1 if len(commit) == 40 else sha256)(b"tree 0\0", usedforsecurity=False).hexdigest()]
        for parent in parents:
            changed = _git_bytes(runner, worktree, ["git", "--no-lazy-fetch", "diff", "--name-only", "--no-renames",
                                 "-z", parent, commit, "--", f":(top,glob)**/{EXECUTOR_SCRATCH_PREFIX}*",
                                 f":(top,glob)**/{EXECUTOR_SCRATCH_PREFIX}*/**"])
            if changed is None:
                return "executor_history_unverified"
            if changed:
                return "executor_scratch_committed"
    return ""


def _dispatch_executor_entries(paths: OmhPaths, units: object, retarget: str = "") -> Mapping[str, ExecutorSpec]:
    """One immutable snapshot across admission, recovery, readiness and launch."""
    from .user_executors import load_user_executors, operator_executor_home

    owners = {retarget}
    if isinstance(units, list):
        owners.update(str(unit.get("owner") or "choose") for unit in units if isinstance(unit, Mapping))
    if not owners.difference((*EXECUTOR_PROFILES, "", "choose")):
        return {}
    return load_user_executors(operator_executor_home(paths=paths)).entries


def with_codex_windows_sandbox(argv: list[str] | None, owner: str, backend: str) -> list[str] | None:
    """`argv` with `--config windows.sandbox=<backend>` before the codex prompt (#2471).

    Separate from `build_dispatch_argv` so its three-argument shape, which
    tests and wrappers substitute, stays the same. No backend, another
    owner, or no argv: returned unchanged. The codex prompt is the last
    positional in every codex argv `build_dispatch_argv` returns.
    """
    if not backend or owner != "codex" or not argv:
        return argv
    if backend not in CODEX_WINDOWS_SANDBOX_BACKENDS:
        raise ValueError(f"unknown codex Windows sandbox backend: {backend!r}")
    return [*argv[:-1], "--config", f"windows.sandbox={backend}", argv[-1]]


_CODEX_SANDBOX_CHOICE_FLAGS = frozenset({
    "-s", "--sandbox", "--full-auto", "--dangerously-bypass-approvals-and-sandbox", "--yolo",
})


def _codex_sandbox_chosen(options: Sequence[str]) -> bool:
    previous = ""
    for token in options:
        if (
            token in _CODEX_SANDBOX_CHOICE_FLAGS
            or token.startswith("--sandbox=")
            or (token.startswith("-s") and not token.startswith("--"))
            or token.startswith("--config=sandbox_mode=")
            or (previous in {"-c", "--config"} and token.startswith("sandbox_mode="))
        ):
            return True
        previous = token
    return False


def with_codex_fenced_sandbox(
    argv: list[str] | None, owner: str, confinement: FanoutFilesystemConfinement | None
) -> list[str] | None:
    """`argv` with `--sandbox danger-full-access` before the codex prompt when the fence is enforced.

    `codex exec` defaults to a read-only session, and `workspace-write`
    starts Codex's own sandbox, which cannot nest inside an enforced bwrap
    or sandbox-exec fence ("read-only filesystem" on Linux,
    `sandbox_apply: Operation not permitted` on macOS). Every write is then
    refused. Inside the fence the dispatcher's confinement is the write
    boundary, so Codex's own sandbox is turned off. No fence, an unenforced
    or other backend, another owner, or an argv that already chooses a
    sandbox: returned unchanged. The codex prompt is the last positional.
    """
    if (
        owner != "codex"
        or not argv
        or len(argv) < 3
        or argv[1] != "exec"
        or confinement is None
        or confinement.receipt.get("enforced") is not True
        or confinement.selected not in {"bwrap", "sandbox-exec"}
        or _codex_sandbox_chosen(argv[2:-1])
    ):
        return argv
    return [*argv[:-1], "--sandbox", "danger-full-access", argv[-1]]


def with_devin_fenced_permissions(
    argv: list[str] | None, executor_spec: Any, confinement: FanoutFilesystemConfinement | None
) -> list[str] | None:
    """`argv` with Devin's permission mode raised to `dangerous` when the fence is enforced.

    The Devin preset runs `--permission-mode accept-edits`, which in a headless run rejects every
    shell tool call ("rejected a tool call that requires confirmation"). The unit can then edit
    files but never `git add` / `git commit`, so it can never leave the commit the dispatcher
    requires. Inside an enforced fence the dispatcher's confinement is the write boundary, the same
    reasoning `with_codex_fenced_sandbox` applies to Codex. No fence, an unenforced or other
    backend, another preset, or an argv that already chose a mode: returned unchanged.
    """
    if (
        not argv
        or getattr(executor_spec, "preset_id", None) != "devin"
        or confinement is None
        or confinement.receipt.get("enforced") is not True
        or confinement.selected not in {"bwrap", "sandbox-exec"}
        or "--permission-mode" not in argv
    ):
        return argv
    index = argv.index("--permission-mode") + 1
    if index >= len(argv) or argv[index] != "accept-edits":
        return argv
    return [*argv[:index], "dangerous", *argv[index + 1:]]


def build_unit_prompt(
    unit: Mapping[str, Any],
    goal_text: str,
    discovery: Mapping[str, Any] | None = None,
    *,
    unit_result_contract: Mapping[str, Any] | None = None,
) -> str:
    """The unit prompt text for the unit's recorded route.

    A thin view of `assemble_unit_prompt`, which owns every block, its order,
    and every dispatch variant.
    """
    return assemble_unit_prompt(
        unit,
        goal_text,
        route=recorded_model_route(unit),
        binding=unit_result_contract,
        discovery=discovery,
    ).text


def _unit_prompt_record(assembled: AssembledPrompt) -> dict[str, Any]:
    """Which blocks a unit was sent, and how large, without the text itself.

    The last attempt's prompt: a retry re-assembles with its own sidecar
    path, so its digest is the one the executor actually received.
    """
    return {"blocks": list(assembled.names()), "size_bytes": assembled.size_bytes, "sha256": assembled.digest()}


def _owner_skill_discoveries(
    units: Iterable[Mapping[str, Any]],
    project_root: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Observe declared skills once per distinct spawnable owner in this contract.

    Only owners that actually spawn are probed — a prepared-prompt fallback
    owner never reaches `build_unit_prompt`, so scanning for it would be IO
    nobody reads. `project_root` is the dispatch target repo, so repo-local
    definitions (`.claude/skills` for Claude Code, `.agents/skills` for
    Codex) are discovered alongside the operator-level ones.
    """
    from .executor_skill_discovery import discovered_executor_skills

    owners = {
        str(unit.get("handoff", {}).get("executor_target", ""))
        for unit in units
        if isinstance(unit.get("handoff"), Mapping)
    }
    return {
        owner: discovered_executor_skills(owner, project_root=project_root)
        for owner in sorted(owners)
        if owner and DISPATCH_COMMAND_TEMPLATES.get(owner) is not None
    }


def verify_goal_matches_contract(contract: Mapping[str, Any], goal_text: str) -> None:
    """Refuse dispatch when the supplied goal diverges from the frozen contract.

    The contract stores the goal as a digest only (privacy); the operator
    re-supplies the text at dispatch time, so integrity must be re-proven.
    """
    from hashlib import sha256

    normalized = " ".join(goal_text.split())
    digest = sha256(normalized.encode("utf-8")).hexdigest()
    expected = str(contract.get("goal", {}).get("sha256", ""))
    if digest != expected:
        raise ValueError(
            "goal text does not match the digest frozen in the fanout contract; "
            "dispatch refuses to run a diverged goal (re-run fanout prepare for a new goal)"
        )


def _live_safety_profile_revision() -> str | None:
    """The live safety-profile revision, or None when that lane is not installed."""
    try:
        from ..quality.safety_preflight import safety_profile_revision
    except ImportError:
        return None
    return safety_profile_revision()


def verify_safety_profile_matches_contract(contract: Mapping[str, Any], live_revision: str | None = None) -> None:
    """Refuse dispatch when the safety profile moved after the contract froze.

    The boundary re-check re-proves what the contract was prepared under; it does
    not re-decide it. It runs beside the goal-digest check and *before* any
    confirmation is requested, because a user who pays a prompt for work that
    then hard-fails on drift pays a second prompt on the retry.

    A contract that froze no revision is not gated at all. A contract that froze
    one in an environment that can no longer produce one refuses: an
    unprovable profile is drift, not a pass.
    """
    carried = str(contract.get("safety_profile_revision", "") or "")
    if not carried:
        return
    observed = live_revision if live_revision is not None else _live_safety_profile_revision()
    reason = recheck_safety_profile_revision(carried, observed)
    if reason:
        raise ValueError(
            f"{reason}; dispatch refuses to run under a drifted safety profile "
            "(re-run fanout prepare to refreeze the contract)"
        )


def _dispatch_status_ladder(
    *,
    process_succeeded: bool = False,
    result_schema_valid: bool = False,
    unit_verification_observed: bool = False,
    merge_order_position_satisfied: bool = False,
) -> dict[str, bool]:
    """Build the dispatch-only evidence ladder without inferring later rungs."""
    integration_ready = bool(
        process_succeeded
        and result_schema_valid
        and unit_verification_observed
        and merge_order_position_satisfied
    )
    return {
        "process_succeeded": bool(process_succeeded),
        "result_schema_valid": bool(result_schema_valid),
        "unit_verification_observed": bool(unit_verification_observed),
        "integration_ready": integration_ready,
    }


def _dispatch_capability_snapshot(
    paths: OmhPaths,
    handoff: Mapping[str, Any],
    owner: str,
) -> tuple[dict[str, Any] | None, list[str]]:
    frozen_snapshot = handoff.get("executor_capability_snapshot")
    policy = handoff.get("executor_capability_snapshot_policy")
    if policy is not None and policy != "frozen_required":
        return None, ["executor_capability_snapshot_policy is unsupported"]
    if frozen_snapshot is None:
        return None, ["executor_capability_snapshot is required by this handoff"]
    if not isinstance(frozen_snapshot, Mapping):
        return None, ["executor_capability_snapshot must be a mapping"]
    if frozen_snapshot.get("executor") != owner:
        return None, ["executor_capability_snapshot executor does not match the handoff owner"]
    errors = validate_executor_capability_snapshot(frozen_snapshot)
    if errors:
        return None, errors
    return complete_executor_capability_snapshot(frozen_snapshot), []


def _unit_capability_precheck(
    paths: OmhPaths,
    unit: Mapping[str, Any],
    *,
    contract_schema_version: str,
    executor_entries: Mapping[str, ExecutorSpec] | None = None,
) -> tuple[str, dict[str, Any] | None, list[str]]:
    # No snapshot means no configured executor: a unit bound to one is refused.
    executor_entries = executor_entries or {}
    declared_owner = str(unit.get("owner") or "choose")
    current_owner = canonical_executor_profile(declared_owner)
    if current_owner != declared_owner:
        # A contract frozen by an older release; its digest pins the old id,
        # so it is refused by name instead of falling back to a prompt.
        return declared_owner, None, [
            f"{OWNER_PROFILE_RENAMED}: unit owner {declared_owner!r} is a renamed profile id; "
            f"re-freeze the units to record {current_owner!r}"
        ]
    handoff = unit.get("handoff", {}) if isinstance(unit.get("handoff"), Mapping) else {}
    handoff_owner = str(handoff.get("executor_target", "choose"))
    if handoff_owner != declared_owner:
        return declared_owner, None, ["unit owner does not match the handoff owner"]
    if declared_owner == "choose":
        return declared_owner, {}, []
    refusal = _user_executor_binding_refusal(unit, executor_entries.get(declared_owner))
    if refusal:
        return declared_owner, None, [f"user_executor_binding_refused: {refusal}"]
    if declared_owner in executor_entries:
        if not user_executors.USER_EXECUTOR_LAUNCH_SUPPORTED:
            return declared_owner, None, [user_executors.USER_EXECUTOR_PLATFORM_UNSUPPORTED]
        # A user-declared executor is admitted by its argv spec, not by a
        # shipped capability snapshot: extension ids get no implicit native
        # skills, capabilities or model catalog (design §2/§4). Its argv and
        # declared version probe are checked when the unit launches, and the
        # result is still judged from git heads, never the CLI's own output.
        return declared_owner, {}, []
    if (
        contract_schema_version == FANOUT_CONTRACT_SCHEMA_VERSION
        and declared_owner != "choose"
    ):
        if handoff.get("executor_capability_snapshot_policy") != "frozen_required":
            return declared_owner, None, [
                "executor_capability_snapshot_policy must be frozen_required"
            ]
        if "executor_capability_snapshot" not in handoff:
            return declared_owner, None, [
                "executor_capability_snapshot is required by this contract"
            ]
    snapshot, errors = _dispatch_capability_snapshot(paths, handoff, declared_owner)
    if errors or snapshot is None:
        return declared_owner, snapshot, errors
    decision = build_executor_modality_decision(
        input_representation=handoff.get("input_representation", "text_only"),
        snapshot=snapshot,
        route=recorded_model_route(unit),
        transformation=handoff.get("executor_modality_decision", {}).get("transformation")
        if isinstance(handoff.get("executor_modality_decision"), Mapping)
        else None,
    )
    verdict = str(decision["verdict"])
    if verdict != "dispatch":
        return declared_owner, snapshot, [f"{verdict}: {_modality_refusal_detail(decision)}"]
    return declared_owner, snapshot, []


def _modality_refusal_detail(decision: Mapping[str, Any]) -> str:
    """Why the media gate refused, followed by the one action that unblocks it."""
    return "; ".join(
        part
        for part in (str(decision.get("fallback_reason", "") or ""), str(decision.get("remaining_user_action", "") or ""))
        if part
    )


def fanout_dispatch_preflight(
    paths: OmhPaths,
    contract: Mapping[str, Any],
    *,
    only_units: Sequence[str] | None = None,
    goal_text: str | None = None,
    executor_entries: Mapping[str, ExecutorSpec] | None = None,
    live_safety_profile_revision: str | None = None,
) -> dict[str, Any]:
    """Validate persisted dispatch identity before any local tool activity."""
    if goal_text is not None:
        verify_goal_matches_contract(contract, goal_text)
        verify_safety_profile_matches_contract(
            contract,
            live_safety_profile_revision,
        )
    schema_version = str(contract.get("schema_version", ""))
    if schema_version == LEGACY_FANOUT_CONTRACT_SCHEMA_VERSION:
        raise ValueError(
            "fanout_contract/v1 must be migrated with "
            "'omh coding fanout migrate-legacy' before dispatch"
        )
    if schema_version != FANOUT_CONTRACT_SCHEMA_VERSION:
        raise ValueError(
            f"unsupported fanout contract schema_version: {schema_version or 'missing'}"
        )
    raw_units = contract.get("units")
    if not isinstance(raw_units, list) or not all(
        isinstance(unit, Mapping) for unit in raw_units
    ):
        raise ValueError("fanout contract units must be a list of objects")
    unit_ids = [str(unit.get("unit_id", "")) for unit in raw_units]
    if any(not unit_id for unit_id in unit_ids) or len(set(unit_ids)) != len(unit_ids):
        raise ValueError("fanout contract unit ids must be nonempty and unique")
    units = {unit_id: unit for unit_id, unit in zip(unit_ids, raw_units, strict=True)}
    merge_plan = contract.get("merge_plan")
    raw_order = merge_plan.get("merge_order") if isinstance(merge_plan, Mapping) else None
    if not isinstance(raw_order, list) or not all(
        isinstance(unit_id, str) for unit_id in raw_order
    ):
        raise ValueError("fanout contract merge_order must be a list of unit ids")
    order = list(raw_order)
    if len(set(order)) != len(order) or set(order) != set(units):
        raise ValueError("fanout contract merge_order must name every unit exactly once")
    selected = set(only_units) if only_units else set(order)
    unknown_selected = sorted(selected - set(units))
    if unknown_selected:
        raise ValueError(
            "selected fanout units are not in the contract: "
            + ", ".join(unknown_selected)
        )
    if executor_entries is None:
        executor_entries = _dispatch_executor_entries(paths, raw_units)
    capability_prechecks = {
        unit_id: _unit_capability_precheck(
            paths,
            unit,
            contract_schema_version=schema_version,
            executor_entries=executor_entries,
        )
        for unit_id, unit in units.items()
    }
    invalid_selected = [
        unit_id
        for unit_id in order
        if unit_id in selected and capability_prechecks[unit_id][2]
    ]
    return {
        "schema_version": schema_version,
        "units": units,
        "order": order,
        "selected": selected,
        "capability_prechecks": capability_prechecks,
        "invalid_selected": invalid_selected,
    }


def _apply_integration_readiness(units: Sequence[dict[str, Any]]) -> None:
    """Fold integration eligibility in declared merge order."""
    merge_order_position_satisfied = True
    for entry in units:
        ladder = _dispatch_status_ladder(
            process_succeeded=bool(entry.get("process_succeeded")),
            result_schema_valid=bool(entry.get("result_schema_valid")),
            unit_verification_observed=bool(entry.get("unit_verification_observed")),
            merge_order_position_satisfied=merge_order_position_satisfied,
        )
        entry.update(ladder)
        # A later unit cannot become eligible ahead of an earlier unit whose
        # complete dispatcher-observed evidence chain is still missing.
        merge_order_position_satisfied = ladder["integration_ready"]


def _verification_unit_state(verification_status: object, verification_observed: bool) -> tuple[str, str]:
    """The terminal state of a unit whose process and result rungs both held.

    Three answers, because there are three things the dispatcher can have
    seen. Every declared check passed: `verified`. A check ran and failed:
    `failed`, reason `verification_failed`. Nothing was observed at all (no
    check declared, `--run-verification` not given, or integration-tier checks
    still held): `unverified`, reason `verification_not_observed`. That last
    one used to read `failed`, which overstated failure counts and sent
    retry automation after work that had succeeded (#2461).
    """
    if verification_observed:
        return UNIT_STATE_VERIFIED, ""
    if verification_status == "failed":
        return UNIT_STATE_FAILED, "verification_failed"
    return UNIT_STATE_UNVERIFIED, "verification_not_observed"


def _unit_verification_is_observed(paths: OmhPaths, run_ref: str) -> bool:
    """Project the complete journal so an old receipt cannot fall off a tail."""
    from ..workflows.observation_journal import project_run_lifecycle, read_observation_events

    try:
        events = read_observation_events(paths, run_id=run_ref, limit=None)
    except (OSError, ValueError, KeyError):
        return False
    projection = project_run_lifecycle(events, run_id=run_ref)
    return bool(projection.get("unit_verification_observed"))


def _reproduction_receipt(
    unit: Mapping[str, Any], status: str, *, reason: str = "", exit_code: int | None = None
) -> dict[str, Any]:
    """One reproduction unit's `fanout_reproduction/v1` receipt. Metadata only."""
    return {
        "schema_version": FANOUT_REPRODUCTION_SCHEMA_VERSION,
        "command": str(unit.get("reproduction_command") or ""),
        "status": status,
        # Named only when the dispatcher saw an exit code of its own run.
        "observed_by": None if status == "not_observed" else "dispatcher",
        "exit_code": exit_code,
        "reason": reason,
        "claim_boundary": FANOUT_REPRODUCTION_CLAIM_BOUNDARY,
    }


def _observe_reproduction(
    paths: OmhPaths,
    unit: Mapping[str, Any],
    *,
    ready: bool,
    run_verification: bool,
    run_ref: str,
    unit_id: str,
    worktree: Path,
    owner: str,
    runner: Callable[..., Any],
    child_env: Mapping[str, str] | None,
    confinement: FanoutFilesystemConfinement | None,
    environment_policy: Mapping[str, object] | None,
    known_secrets: tuple[str, ...],
    attempt_id: str,
    observed_revision: str,
) -> dict[str, Any]:
    """Run a reproduction unit's declared command and receipt what was observed.

    Runs under the same gate as declared verification (`--run-verification`,
    the unit exited 0, its sidecar validated, no input pending) and through the
    same `shell=False` runner. Only a process exit code the dispatcher saw
    counts: nonzero is `failure_reproduced`, zero is `not_reproduced`, and a
    command that could not start or timed out is `not_observed` -- a hang is
    not a reproduction. Both observed outcomes are journaled, so a later
    dispatch that skips this completed unit reads the latest verdict instead of
    re-running it.
    """
    if not run_verification:
        return _reproduction_receipt(unit, "not_observed", reason="verification_not_requested")
    if not ready:
        return _reproduction_receipt(unit, "not_observed", reason="unit_not_completed")
    observed: dict[str, Any] = {}

    def on_failure(_capture: FanoutOutput, reason: str, code: int | None, source: str) -> None:
        observed.update(reason=reason, code=code, source=source)

    outcome, _detail, _truncation = _run_verification_command(
        str(unit.get("reproduction_command") or ""),
        worktree,
        runner,
        child_env,
        confinement=confinement,
        environment_policy=environment_policy,
        on_failure=on_failure,
        known_secrets=known_secrets,
    )
    if outcome == "passed":
        receipt = _reproduction_receipt(unit, "not_reproduced", reason="command_exited_zero", exit_code=0)
    elif observed.get("source") == "process" and isinstance(observed.get("code"), int) and observed["code"] != 0:
        receipt = _reproduction_receipt(
            unit, "failure_reproduced", reason="command_exited_nonzero", exit_code=int(observed["code"])
        )
    else:
        return _reproduction_receipt(
            unit, "not_observed", reason=f"command_{observed.get('reason') or 'not_run'}"
        )
    append_journal_observation(
        paths,
        {
            "target_type": "run",
            "target_id": run_ref,
            "run_id": run_ref,
            "event": REPRODUCTION_OBSERVED_EVENT,
            # `not_observed` reads literally for a zero exit -- the failure was
            # not observed -- and, unlike `failed`, does not fold into the run
            # projection as a failed run: the unit itself did complete.
            "status": "observed" if receipt["status"] == "failure_reproduced" else "not_observed",
            "summary": f"dispatcher ran the reproduction command for unit {unit_id}: {receipt['reason']}",
            "worker_ref": unit_id,
            "worktree_ref": str(worktree),
            "runtime_profile": owner,
            "attempt_id": attempt_id,
            **({"observed_revision": observed_revision} if observed_revision else {}),
        },
    )
    return receipt


def _journaled_reproduction(paths: OmhPaths, unit: Mapping[str, Any]) -> dict[str, Any]:
    """The receipt a completed reproduction unit left in the journal, or not_observed.

    The latest reproduction event decides, so a later attempt that did not
    reproduce the failure is not outlived by an earlier one that did.
    """
    run_ref = str(unit.get("run_ref", ""))
    try:
        events = read_observation_events(paths, run_id=run_ref, limit=None)
    except (OSError, ValueError, KeyError):
        events = []
    latest = [event for event in events if event.get("event") == REPRODUCTION_OBSERVED_EVENT]
    if not latest:
        return _reproduction_receipt(unit, "not_observed", reason="no_journaled_reproduction")
    if latest[-1].get("status") == "observed":
        return _reproduction_receipt(unit, "failure_reproduced", reason="journaled_in_earlier_dispatch")
    return _reproduction_receipt(unit, "not_reproduced", reason="journaled_in_earlier_dispatch")


def declared_verification_commands(unit: Mapping[str, Any]) -> list[str]:
    """The runnable commands one contract unit declares, or an empty list."""
    declared = unit.get("verification_commands")
    if not isinstance(declared, (list, tuple)):
        return []
    return [str(entry).strip() for entry in declared if str(entry).strip()]


# One process-wide single-flight registry for verification receipts: two
# consumers resolving the same revision-bound key in this process share one
# check process and one receipt.
_VERIFICATION_SINGLE_FLIGHT = SingleFlight()


# Untracked runtime state that Codex and Claude Code workflow plugins keep in a worktree (.omx/, .omc/).
_EXECUTOR_RUNTIME_STATE_ROOTS = (".omx/", ".omc/")
_PYTHON_BYTECODE_EXTENSIONS = (".pyc", ".pyo")
_MAX_WORKTREE_DIRTY_PREVIEW = 5
_EXTERNAL_NO_COMMIT_REASON = (
    "the executor exited 0 but left no clean descendant commit in the unit worktree; "
    "its stdout is not evidence of an edit"
)


def _porcelain_path(line: str) -> str:
    raw = line[3:]
    return raw[1:-1] if raw.startswith('"') and raw.endswith('"') else raw


def _is_ignorable_producer_untracked(line: str) -> bool:
    """Whether an untracked porcelain entry is ephemeral executor or Python bytecode state."""
    if line[:3] not in {"?? ", "!! "}:
        return False
    # Porcelain quotes non-ASCII paths; the literal ASCII root stays intact.
    if line[3:].removeprefix('"').startswith(_EXECUTOR_RUNTIME_STATE_ROOTS):
        return True
    path = _porcelain_path(line)
    parts = path.split("/")
    if path.endswith("/"):
        return len(parts) >= 2 and parts[-2] == "__pycache__"
    return len(parts) >= 2 and parts[-2] == "__pycache__" and parts[-1].endswith(_PYTHON_BYTECODE_EXTENSIONS)


def _producer_worktree_unclean_detail(runner: Callable[..., Any], worktree: Path) -> str:
    """Return a bounded summary of tracked/untracked paths blocking producer cleanliness."""
    status = _git_text(runner, worktree, ["git", "status", "--porcelain=v1", "--untracked-files=all"])
    if status is None:
        return ""
    tracked_dirty: list[str] = []
    untracked: list[str] = []
    for line in status.splitlines():
        if not line or _is_ignorable_producer_untracked(line):
            continue
        (untracked if line[:3] in {"?? ", "!! "} else tracked_dirty).append(_porcelain_path(line))
    combined = [*tracked_dirty, *untracked]
    if not combined:
        return ""
    preview = ", ".join(combined[:_MAX_WORKTREE_DIRTY_PREVIEW])
    if len(combined) > _MAX_WORKTREE_DIRTY_PREVIEW:
        preview = f"{preview} (+{len(combined) - _MAX_WORKTREE_DIRTY_PREVIEW} more)"
    if tracked_dirty and untracked:
        return f"worktree has uncommitted changes and untracked paths: {preview}"
    return f"worktree has {'untracked paths' if untracked else 'uncommitted changes'}: {preview}"


def _external_producer_commit_failure_reason(
    runner: Callable[..., Any], worktree: Path, base_sha: str, *, observed_head: str | None
) -> str:
    """Distinguish 'no descendant commit' from 'committed but worktree is dirty/untracked'."""
    if observed_head is not None:
        return _EXTERNAL_NO_COMMIT_REASON
    raw_head = (_git_text(runner, worktree, ["git", "rev-parse", "HEAD"]) or "").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", raw_head) or raw_head == base_sha:
        return _EXTERNAL_NO_COMMIT_REASON
    detail = _producer_worktree_unclean_detail(runner, worktree)
    if detail:
        return f"the executor exited 0 and committed {raw_head[:12]}, but the unit {detail}"
    return _EXTERNAL_NO_COMMIT_REASON


def _verification_worktree_revision(
    runner: Callable[..., Any], worktree: Path, *, producer_head: bool = False
) -> str | None:
    """Return a tree revision only when the relevant worktree state is clean.

    Verification reuse and integration require an exactly clean worktree:
    `HEAD^{tree}` cannot describe tracked edits or untracked files. Only producer
    HEAD intake may disregard untracked executor runtime state and Python
    bytecode caches, which are not part of the committed producer result.
    Tracked changes are never exempt.
    """
    status = _git_text(
        runner, worktree, ["git", "status", "--porcelain=v1", "--untracked-files=all"]
    )
    if status is None:
        return None
    for line in status.splitlines():
        if not line:
            continue
        if producer_head and _is_ignorable_producer_untracked(line):
            continue
        return None
    revision = _git_text(runner, worktree, ["git", "rev-parse", "HEAD^{tree}"])
    return revision.strip() if revision else None


def _observed_clean_producer_head(runner: Callable[..., Any], worktree: Path) -> str | None:
    """Return the canonical full producer commit only after proving its worktree clean."""
    if _verification_worktree_revision(runner, worktree, producer_head=True) is None:
        return None
    head_sha = _git_text(runner, worktree, ["git", "rev-parse", "HEAD"])
    if head_sha is None:
        return None
    normalized = head_sha.strip()
    return normalized if re.fullmatch(r"[0-9a-f]{40}", normalized) else None


def _run_verification_command(
    command: str,
    worktree: Path,
    runner: Callable[..., Any],
    child_env: Mapping[str, str] | None = None,
    spill_dir: Path | None = None,
    timeout: int | None = None,
    confinement: FanoutFilesystemConfinement | None = None,
    environment_policy: Mapping[str, object] | None = None,
    on_failure: Callable[[FanoutOutput, str, int | None, str], None] | None = None,
    known_secrets: tuple[str, ...] = (),
) -> tuple[str, str, dict[str, Any] | None]:
    """Run a check with bounded separate streams and no raw spill.

    Never raises: a command that cannot start is a failed check, not a failed
    dispatch. `shell=False`, so the argv comes from the contract's own frozen
    split and nothing in the command string is reinterpreted here.

    The third element is the `omh_output_truncation/v1` record for the captured
    output, present whenever output was actually captured -- including when it
    fit, so a reader can tell "this is the whole failure output" from "the tail
    of a longer one". It is `None` for the paths that never ran a command and
    so have a constructed message rather than captured output.

    `timeout` lets a planned check narrow the per-command ceiling; the module
    ceiling remains the default and nothing here can widen it.
    """
    effective_timeout = timeout if isinstance(timeout, int) and timeout > 0 else _VERIFICATION_COMMAND_TIMEOUT
    capture = FanoutOutput(known_secrets=known_secrets)
    binary_capture = bool(getattr(runner, 'accepts_output_capture', False))

    def failed(reason: str, code: int | None, source: str, detail: str):
        capture.finish_pending()
        if on_failure is not None:
            on_failure(capture, reason, code, source)
        return 'failed', detail, None

    try:
        # A contract frozen before the freeze-time refusal can still carry a
        # shell operator. Running it would only report the program's own
        # usage error (exit 2) as if the work had failed, and a repair could
        # never make it pass, so it is refused here as not observed (#2460).
        require_shell_free_command(command)
        env_overrides, argv = verification_command_argv(command)
    except FanoutContractError as exc:
        return failed('denial', None, 'not_observed', f'invalid verification command: {exc}')
    try:
        environment_decision = resolve_child_environment(
            os.environ if child_env is None else child_env,
            owner="",
            purpose="verification",
            declaration=environment_policy,
            overrides=env_overrides,
        )
        if not environment_decision.ready:
            missing = ", ".join(environment_decision.receipt["missing"])
            denied = ", ".join(environment_decision.receipt["denied"])
            return failed('denial', None, 'not_observed',
                          f"child environment policy not ready: missing={missing}; denied={denied}")
        environment = environment_decision.environment
        active_confinement = confinement
        if runner is signal_safe_unit_runner and active_confinement is None:
            active_confinement = prepare_fanout_filesystem_confinement(
                worktree, environment, (argv,)
            )
        confinement_command = (
            active_confinement.command(argv) if active_confinement is not None else None
        )
        if (
            confinement_command is None
            and active_confinement is not None
            and active_confinement.receipt.get("enforced") is True
        ):
            # The fence knows the owner CLI and the checks declared when it was
            # prepared. A reproduction or task-linked command is resolved later,
            # and it runs code the unit wrote: fence it by this command's own
            # PATH, or do not run it. It never runs outside an enforced fence.
            confinement_command = active_confinement.dispatcher_command(argv, path=environment.get("PATH"))
            if confinement_command is None:
                return failed('missing_binary', None, 'not_observed',
                              "verification binary not found, so it was not run outside the unit's write fence")
        if (
            confinement_command is None
            and active_confinement is not None
            and not active_confinement.unconfined_allowed
        ):
            # No proven fence and no operator opt-in: a check runs code the
            # unit wrote, so it does not run with full write access (#1982).
            reason_code = str(active_confinement.receipt.get("reason_code") or "sandbox_command_not_fenced")
            return failed('denial', None, 'not_observed',
                          f"no filesystem write fence could be proven ({reason_code}), so the check was not "
                          "run; pass --allow-unconfined to run it with the operator's full write access")
        if active_confinement is not None:
            environment = active_confinement.command_environment(environment)
        completed = runner(
            argv,
            cwd=str(worktree),
            # The dispatcher's lineage stamp when the caller passed one: a
            # declared verification command is a child of this dispatch too,
            # and a depth guard a command can shell around is not a guard.
            env=environment,
            text=True,
            capture_output=True,
            timeout=effective_timeout,
            **({'output_capture': capture} if binary_capture else {}),
            **({"confinement_command": confinement_command} if confinement_command is not None else {}),
        )
        exit_code = int(getattr(completed, "returncode", 1))
        if not binary_capture:
            capture.feed_legacy('stdout', getattr(completed, 'stdout', None))
            capture.feed_legacy('stderr', getattr(completed, 'stderr', None))
    except FileNotFoundError:
        return failed('missing_binary', None, 'not_observed', 'verification binary not found on PATH')
    except subprocess.TimeoutExpired as exc:
        if not binary_capture:
            capture.feed_legacy('stdout', exc.output, complete=False)
            capture.feed_legacy('stderr', exc.stderr, complete=False)
        return failed('deadline', None, 'not_observed', f'timed out after {effective_timeout}s')
    except (OSError, subprocess.SubprocessError, TypeError, ValueError):
        return failed('spawn_error', None, 'not_observed', 'verification command could not run')
    if exit_code == 0:
        return 'passed', '', None
    detail = '; '.join(f"{stream['stream']}: {stream['text']}" for stream in capture.streams()
                       if stream['text'])
    return failed('nonzero', exit_code, 'process', f'exit {exit_code}: {detail}')


def _failure_naming_command(
    command: str,
    on_failure: Callable[[FanoutOutput, str, int | None, str], None] | None,
    on_check_failure: Callable[[str, str, int | None, str], None] | None,
) -> Callable[[FanoutOutput, str, int | None, str], None] | None:
    """The failure callback for one check, also told WHICH check failed.

    `on_failure` never learns the command: checks can run in parallel, so
    order cannot tell it. The repair loop needs the pairing, so it gets its own
    callback; with none, the original callback is returned unchanged.
    """
    if on_check_failure is None:
        return on_failure

    def failed(capture: FanoutOutput, reason: str, code: int | None, source: str) -> None:
        on_check_failure(command, reason, code, source)
        if on_failure is not None:
            on_failure(capture, reason, code, source)

    return failed


def _run_planned_verification(
    paths: OmhPaths,
    unit: Mapping[str, Any],
    *,
    fanout_id: str,
    run_ref: str,
    unit_id: str,
    worktree: Path,
    owner: str,
    runner: Callable[..., Any],
    child_env: Mapping[str, str] | None,
    wave_width: int,
    execution_gate: VerificationExecutionGate | None,
    integration_ready: Callable[[], bool],
    required_revision: str | None = None,
    post_integration: bool = False,
    producer_evidence: bool = False,
    confinement: FanoutFilesystemConfinement | None = None,
    environment_policy: Mapping[str, object] | None = None,
    on_failure: Callable[[FanoutOutput, str, int | None, str], None] | None = None,
    known_secrets: tuple[str, ...] = (),
    on_check_failure: Callable[[str, str, int | None, str], None] | None = None,
) -> dict[str, Any]:
    """Run a metadata-carrying unit's checks through the revision-bound plan engine.

    Rows keep the exact dispatcher-observed shape the legacy loop writes (plus
    additive `check_id`/`tier`/`reused` keys) and pass through the same
    `validate_check_rows` gate. The `unit_verification_observed` journal event
    is appended only when every check holds fresh or reused in-scope passing
    evidence: a failed, blocked, or fan-in-deferred check appends nothing,
    which is the HOLD semantics the aggregate has always had. Integration-tier
    checks defer while `integration_ready` is closed; the post-pool fan-in
    wave re-resolves the plan with the gate open and unit-tier receipts then
    share the one process the worker already ran.
    """
    plan = compile_verification_plan(unit, fanout_id=fanout_id, unit_id=unit_id)
    if plan is None:
        return {}
    revision = _verification_worktree_revision(_fenced_dispatcher_runner(runner, confinement, worktree), worktree)
    if required_revision is not None and revision != required_revision:
        revision = None
    execution_environment = resolve_child_environment(
        os.environ if child_env is None else child_env,
        owner=owner,
        purpose="verification",
        declaration=environment_policy,
    ).environment
    context = PlanRunContext(
        paths=paths,
        worktree=worktree,
        revision=revision,
        max_workers=max(1, wave_width),
        integration_ready=integration_ready,
        single_flight=_VERIFICATION_SINGLE_FLIGHT,
        execution_environment=execution_environment,
        execution_gate=execution_gate,
    )

    def run_node(node: Any) -> tuple[str, str, dict[str, Any] | None]:
        return _run_verification_command(
            node.command,
            worktree,
            runner,
            execution_environment,
            spill_dir=paths.runtime_output_spills_dir,
            timeout=node.timeout,
            confinement=confinement,
            environment_policy=environment_policy,
            on_failure=_failure_naming_command(node.command, on_failure, on_check_failure),
            known_secrets=known_secrets,
        )

    result = (
        run_post_integration_verification(
            context, plan, producer_evidence=producer_evidence, run_node=run_node
        )
        if post_integration
        else run_verification_plan(context, plan, run_node=run_node)
    )
    rows: list[dict[str, object]] = []
    for outcome in result.outcomes:
        row: dict[str, object] = {
            "command": outcome.node.command,
            "status": outcome.status,
            "evidence_ref": f"journal:{UNIT_VERIFICATION_OBSERVATION_SOURCE}:{run_ref}",
            "reported_by": "dispatcher",
            "observed_by": "dispatcher",
            "observation_source": UNIT_VERIFICATION_OBSERVATION_SOURCE,
            "check_id": outcome.node.check_id,
            "tier": outcome.node.tier,
        }
        if outcome.reused and outcome.receipt_key:
            row["reused"] = True
            row["receipt_ref"] = f"verification_receipt:{outcome.receipt_key}"
        if outcome.status == "skipped" and outcome.detail:
            row["note"] = outcome.detail
        rows.append(row)
    validated_rows = validate_check_rows(rows)
    if result.all_passed:
        append_journal_observation(
            paths,
            {
                "target_type": "run",
                "target_id": run_ref,
                "run_id": run_ref,
                "event": "unit_verification_observed",
                "status": "observed",
                "summary": (
                    f"dispatcher ran {len(validated_rows)} declared verification command(s) "
                    f"for unit {unit_id}; all passed"
                ),
                "worker_ref": unit_id,
                "worktree_ref": str(worktree),
                "runtime_profile": owner,
            },
        )
    verification: dict[str, Any] = {
        "verification_status": (
            "passed" if result.all_passed else ("held" if result.deferred and not result.failures else "failed")
        ),
        "verification_checks": validated_rows,
        "verification_claim_boundary": UNIT_VERIFICATION_CLAIM_BOUNDARY,
        "verification_plan_schema": VERIFICATION_PLAN_SCHEMA_VERSION,
    }
    receipt_keys = sorted(
        {outcome.receipt_key for outcome in result.outcomes if outcome.receipt_key}
    )
    if receipt_keys:
        verification["verification_receipts"] = receipt_keys
    if result.failures:
        verification["verification_failures"] = result.failures
    if result.truncations:
        verification["verification_output_truncation"] = result.truncations
    if result.deferred and not result.failures:
        verification["verification_integration_deferred"] = True
    return verification


def _producer_verification_is_sufficient(entry: Mapping[str, Any]) -> bool:
    """Whether one producer's unit-tier verification passed or was absent."""
    if not (entry.get("process_succeeded") and entry.get("result_schema_valid")):
        return False
    rows = entry.get("verification_checks")
    if not isinstance(rows, list):
        return True
    unit_rows = [row for row in rows if isinstance(row, Mapping) and row.get("tier", "unit") == "unit"]
    return all(row.get("status") == "passed" for row in unit_rows)


def _integration_tier_verification_passed(
    results: Mapping[str, Mapping[str, object]], selected_unit_ids: set[str]
) -> bool:
    """Whether every selected producer has dispatcher-observed integration GREEN."""
    if not selected_unit_ids:
        return False
    for unit_id in selected_unit_ids:
        entry = results.get(unit_id)
        rows = entry.get("verification_checks") if entry is not None else None
        if not isinstance(rows, list) or not any(
            isinstance(row, Mapping)
            and row.get("tier") == "integration"
            and row.get("status") == "passed"
            for row in rows
        ):
            return False
    return True


def _integrated_checkout_contains_producer_heads(
    runner: Callable[..., Any], integrated_worktree: Path, results: Mapping[str, dict[str, Any]]
) -> bool:
    """Prove the supplied checkout contains every dispatcher-observed producer commit."""
    for entry in results.values():
        head_sha = entry.get("producer_head_sha")
        if not isinstance(head_sha, str) or re.fullmatch(r"[0-9a-f]{40}", head_sha) is None:
            return False
        if _git_text(
            runner, integrated_worktree, ["git", "merge-base", "--is-ancestor", head_sha, "HEAD"]
        ) is None:
            return False
    return True


def _run_integration_verification_wave(
    paths: OmhPaths,
    *,
    results: Mapping[str, dict[str, Any]],
    units: Mapping[str, Mapping[str, Any]],
    order: Sequence[str],
    selected_unit_ids: set[str],
    runner: Callable[..., Any],
    wave_width: int,
    fanout_id: str,
    integrated_worktree: Path | None,
    integrated_revision: str | None,
    execution_gate: VerificationExecutionGate,
    diagnostic_engine: DiagnosticExecutionEngine | None,
    base_env: Mapping[str, str],
    dispatch_depth: int,
    environment_policy: Mapping[str, object] | None,
    allow_unconfined: bool = False,
) -> None:
    """Run integration-tier checks once the producer lanes have fanned in.

    Reached after the dispatch pool drained, so every selected unit is
    terminal by construction — that fan-in is the gate the worker deferred
    on. Only units whose unit-tier evidence all passed (`held`) re-resolve;
    the engine then runs just their integration-tier checks while unit-tier
    checks resolve as receipt reuses of the one process the worker ran. A
    pass appends the same `unit_verification_observed` event the worker
    withheld, and the ladder projection after this wave folds it in.
    """
    if integrated_worktree is None or not integrated_revision:
        return
    producer_results = {
        unit_id: results[unit_id] for unit_id in selected_unit_ids if unit_id in results
    }
    producer_evidence = bool(producer_results) and all(
        _producer_verification_is_sufficient(entry) for entry in producer_results.values()
    )
    producer_evidence = producer_evidence and _integrated_checkout_contains_producer_heads(
        runner, integrated_worktree, producer_results
    )
    for unit_id in order:
        if unit_id not in selected_unit_ids:
            continue
        entry = results.get(unit_id)
        unit = units.get(unit_id)
        if entry is None or unit is None or not entry.get("verification_integration_deferred"):
            continue
        integration_decision = fanout_child_environment(
            base_env,
            depth=dispatch_depth,
            fanout_id=fanout_id,
            unit_id=unit_id,
            owner=str(entry.get("owner") or "choose"),
            purpose="verification",
            declaration=environment_policy,
        )
        if not integration_decision.ready:
            entry["integration_environment_policy"] = integration_decision.receipt
            entry["verification_status"] = "failed"
            entry["verification_failures"] = ["child environment policy not ready for integration verification"]
            entry["unit_state"], entry["unit_state_reason"] = _verification_unit_state("failed", False)
            continue
        integration_environment = integration_decision.environment
        integration_argv: list[list[str]] = []
        for command in declared_verification_commands(unit):
            try:
                _overrides, check_argv = verification_command_argv(command)
            except FanoutContractError:
                continue
            integration_argv.append(check_argv)
        integration_confinement = (
            prepare_fanout_filesystem_confinement(
                integrated_worktree, integration_environment, tuple(integration_argv),
                allow_unconfined=allow_unconfined,
            )
            if runner is signal_safe_unit_runner
            else None
        )
        if integration_confinement is not None:
            integration_environment = integration_confinement.command_environment(integration_environment)
        rerun = _run_planned_verification(
            paths,
            unit,
            fanout_id=fanout_id,
            run_ref=str(entry["run_ref"]),
            unit_id=unit_id,
            worktree=integrated_worktree,
            owner=str(entry.get("owner") or "choose"),
            runner=runner,
            child_env=integration_environment,
            wave_width=wave_width,
            execution_gate=execution_gate,
            integration_ready=lambda: True,
            required_revision=integrated_revision,
            post_integration=True,
            producer_evidence=producer_evidence,
            confinement=integration_confinement,
            environment_policy=environment_policy,
        )
        if not rerun:
            continue
        integration_rows = rerun.pop("verification_checks", [])
        unit_rows = [
            row for row in entry.get("verification_checks", []) if row.get("tier") != "integration"
        ]
        entry["verification_checks"] = [*unit_rows, *integration_rows]
        entry["integration_filesystem_confinement"] = confinement_receipt(
            integration_confinement, integrated_worktree
        )
        entry["integration_environment_policy"] = integration_decision.receipt
        entry.pop("verification_integration_deferred", None)
        entry.pop("verification_failures", None)
        entry.update(rerun)
        entry["unit_verification_observed"] = _unit_verification_is_observed(paths, str(entry["run_ref"]))
        # The worker stamped this unit before the fan-in, while its
        # integration-tier checks were still held; the wave is what observed
        # them, so the state follows the wave rather than the stale stamp.
        entry["unit_state"], entry["unit_state_reason"] = _verification_unit_state(
            entry.get("verification_status"), bool(entry["unit_verification_observed"])
        )
        if diagnostic_engine is not None and diagnostic_engine.settings.enabled:
            diagnostics = run_post_green_diagnostics(
                diagnostic_engine,
                owner=str(entry.get("owner") or "choose"),
                workspace_id=f"{fanout_id}:{unit_id}:integrated",
                workspace_path=str(integrated_worktree),
                baseline_revision=str(entry.get("unit_result", {}).get("base_sha", "")),
                end_revision=integrated_revision,
                verification_passed=entry.get("verification_status") == "passed",
                producer_evidence=(
                    producer_evidence
                    and _verification_worktree_revision(runner, integrated_worktree) == integrated_revision
                ),
            )
            if diagnostics is not None:
                entry.update(diagnostics)


def _task_linked_postcondition(
    runner: Callable[..., Any], worktree: Path, *, base_sha: str, head_sha: str, test_runner: str
) -> dict[str, Any]:
    """Resolve a unit's task-linked tests from the diff the dispatcher observed.

    The changed paths come from git between the base and the committed head the
    dispatcher already verified as clean, never from the executor's own list.
    """
    # `-z` so a path git would otherwise quote arrives as its literal text.
    listing = _git_text(runner, worktree, ["git", "diff", "--name-only", "--no-renames", "-z", base_sha, head_sha])
    if listing is None:
        return unresolved_task_linked_postcondition(test_runner, "the committed diff could not be read")
    changed = [entry for entry in listing.split("\0") if entry.strip()]
    try:
        graph = build_codegraph(worktree)
    except (OSError, ValueError) as exc:
        return unresolved_task_linked_postcondition(
            test_runner, f"the codegraph could not be built ({type(exc).__name__})"
        )
    return resolve_task_linked_postcondition(graph, changed, test_runner)


def _unresolved_task_verification(task_linked: dict[str, Any]) -> dict[str, Any]:
    return {
        "task_linked_postcondition": task_linked,
        "verification_status": "failed",
        "verification_checks": [],
        "verification_failures": [f"task-linked postcondition not resolved: {task_linked['reason']}"],
        "verification_claim_boundary": UNIT_VERIFICATION_CLAIM_BOUNDARY,
    }


def _run_unit_verification(
    paths: OmhPaths,
    unit: Mapping[str, Any],
    *,
    run_ref: str,
    unit_id: str,
    worktree: Path,
    owner: str,
    runner: Callable[..., Any],
    child_env: Mapping[str, str] | None = None,
    fanout_id: str = "",
    wave_width: int = 1,
    execution_gate: VerificationExecutionGate | None = None,
    confinement: FanoutFilesystemConfinement | None = None,
    environment_policy: Mapping[str, object] | None = None,
    on_failure: Callable[[FanoutOutput, str, int | None, str], None] | None = None,
    known_secrets: tuple[str, ...] = (),
    on_check_failure: Callable[[str, str, int | None, str], None] | None = None,
) -> dict[str, Any]:
    """Run one unit's declared verification commands and record what was observed.

    Every row is dispatcher-reported AND dispatcher-observed: omh ran the
    command itself, which is the only way the result schema allows an
    observation to be claimed. All rows passing is what appends the per-unit
    `unit_verification_observed` journal event, so the ladder flips from the
    same evidence an operator would otherwise record by hand. Any failure
    appends nothing, leaving the unit short of `integration_ready`.

    A unit carrying `verification_checks` metadata runs through the
    revision-bound plan engine instead of the serial loop below; a
    metadata-free unit keeps the legacy loop byte-for-byte.
    """
    commands = declared_verification_commands(unit)
    if not commands:
        return {}
    if unit.get("verification_checks"):
        return _run_planned_verification(
            paths,
            unit,
            fanout_id=fanout_id,
            run_ref=run_ref,
            unit_id=unit_id,
            worktree=worktree,
            owner=owner,
            runner=runner,
            child_env=child_env,
            wave_width=wave_width,
            execution_gate=execution_gate,
            integration_ready=lambda: False,
            confinement=confinement,
            environment_policy=environment_policy,
            on_failure=on_failure, known_secrets=known_secrets,
            on_check_failure=on_check_failure,
        )
    rows: list[dict[str, object]] = []
    failures: list[str] = []
    truncations: list[dict[str, Any]] = []
    for command in commands:
        def run_command(command: str = command) -> tuple[str, str, dict[str, Any] | None]:
            return _run_verification_command(
                command,
                worktree,
                runner,
                child_env,
                confinement=confinement,
                environment_policy=environment_policy,
                on_failure=_failure_naming_command(command, on_failure, on_check_failure),
                known_secrets=known_secrets,
            )

        outcome = (
            run_command()
            if execution_gate is None
            else execution_gate.submit_legacy(run_command).result()
        )
        status, detail, truncation = outcome
        if truncation is not None:
            truncations.append(truncation)
        rows.append(
            {
                "command": command,
                "status": status,
                "evidence_ref": f"journal:{UNIT_VERIFICATION_OBSERVATION_SOURCE}:{run_ref}",
                "reported_by": "dispatcher",
                "observed_by": "dispatcher",
                "observation_source": UNIT_VERIFICATION_OBSERVATION_SOURCE,
            }
        )
        if status != "passed":
            failures.append(f"{command}: {detail}")
    # Through the shared validator, not beside it: rows omh writes about itself
    # are held to the schema every executor-written row goes through.
    validated_rows = validate_check_rows(rows)
    if not failures:
        append_journal_observation(
            paths,
            {
                "target_type": "run",
                "target_id": run_ref,
                "run_id": run_ref,
                "event": "unit_verification_observed",
                "status": "observed",
                "summary": (
                    f"dispatcher ran {len(validated_rows)} declared verification command(s) "
                    f"for unit {unit_id}; all passed"
                ),
                "worker_ref": unit_id,
                "worktree_ref": str(worktree),
                "runtime_profile": owner,
            },
        )
    verification: dict[str, Any] = {
        "verification_status": "failed" if failures else "passed",
        "verification_checks": validated_rows,
        "verification_claim_boundary": UNIT_VERIFICATION_CLAIM_BOUNDARY,
    }
    if failures:
        verification["verification_failures"] = failures
    # Carried whenever a command produced captured output, truncated or not.
    # The failure strings already read the notice inline; this is the same
    # thing in a form a consumer can branch on without parsing prose.
    if truncations:
        verification["verification_output_truncation"] = truncations
    return verification


def dispatch_fanout(
    paths: OmhPaths,
    contract: Mapping[str, Any],
    *,
    goal_text: str,
    repo_root: Path,
    base_sha: str,
    source_ref: str = "",
    # Conservative library fallback only: the CLI resolves the pool width
    # from the setup profile's `parallelism` block (default 5, ceiling 8).
    concurrency: int = 2,
    adaptive_concurrency: bool = False,
    timeout: int = 1800,
    only_units: Sequence[str] | None = None,
    dry_run: bool = False,
    run_verification: bool = False,
    integrated_worktree: Path | None = None,
    integrated_revision: str | None = None,
    runner: Callable[..., Any] = signal_safe_unit_runner,
    readiness: Callable[..., dict[str, object]] = probe_executor_readiness,
    live_safety_profile_revision: str | None = None,
    per_owner_lanes: Mapping[str, int] | None = None,
    concurrency_policy: Mapping[str, Any] | None = None,
    max_depth: int | None = None,
    spawn_ceiling: int | None = None,
    env: Mapping[str, str] | None = None,
    environment_policy: Mapping[str, object] | None = None,
    # A prior run's terminal-state journal. Present, it decides per unit
    # whether this dispatch attempts it again; absent, every selected unit is
    # attempted exactly as before.
    resume_journal: Mapping[str, Any] | None = None,
    # The retry policy's two impure inputs, injected so the whole ladder is
    # assertable without a clock and without a single sleep in a test.
    max_retries: int = FANOUT_MAX_RETRIES,
    rng: Callable[[], float] = random.random,
    sleep: Callable[[float], None] = time.sleep,
    # Failure-recovery inputs. `on_failure` is the closed degradation mode
    # (`report` changes nothing, which is the pre-recovery behavior); the
    # interview only ever runs when the caller states BOTH that this session is
    # interactive and how to read a line, so nothing here can block on a
    # terminal that is not there.
    ignore_limit_signal: bool = False,
    on_failure: str = ON_FAILURE_REPORT,
    retarget_owner: str = "",
    interactive: bool = False,
    read_line: Callable[[str], str] | None = None,
    write_line: Callable[[str], None] | None = None,
    hermes_routing: Mapping[str, Any] | None = None,
    hermes_child: Callable[..., Mapping[str, Any]] | None = None,
    goal_attempt_id: str = "attempt-1",
    goal_attempt_progressed: bool = False,
    review_dispatch_budget: int = 1,
    diagnostic_engine: DiagnosticExecutionEngine | None = None,
    final_review_engine: FinalReviewWaveEngine | None = None,
    emit_health_events: bool = False,
    capacity_sources: Sequence[CodexAdmissionSource] | None = None,
    health_clock: Callable[[], int] = monotonic_milliseconds,
    # The operator's explicit consent to run a unit, and its checks, with no
    # proven write fence. Off, such a unit is refused before it spawns (#1982).
    allow_unconfined: bool = False,
    # The invocation half of the remote PR lane's double opt-in. It is plumbed
    # now and refused immediately: the lane needs a dispatcher network git
    # fetch that no approved policy covers, so every non-local combination
    # stops here with `remote_pr_not_available` instead of a local fallback.
    allow_remote_pr: bool = False,
    executor_entries: Mapping[str, ExecutorSpec] | None = None,
) -> dict[str, Any]:
    # The spawn guard runs before every other check, including the two
    # boundary re-checks below: it is the only one whose whole job is that no
    # subprocess starts, and a refusal must not depend on a contract read, a
    # readiness probe, or a worktree first.
    guard_env: Mapping[str, str] = os.environ if env is None else env
    # The operator's stored grants join the command's own (#2471), so an
    # agent-driven dispatch gets the same environment as a hand-typed one.
    environment_policy = merged_environment_policy(paths.omh_home, environment_policy)
    effective_max_depth = FANOUT_MAX_DEPTH_DEFAULT if max_depth is None else max(1, int(max_depth))
    current_depth = read_fanout_depth(guard_env)
    if current_depth >= effective_max_depth:
        depth_decision = resolve_approval_tier(
            "fanout_recursion_depth", posture=resolve_security_posture(guard_env)
        )
        if depth_decision.tier != TIER_AUTO_ALLOWED:
            summary = _depth_refusal_summary(
                contract,
                dry_run=dry_run,
                base_sha=base_sha,
                depth=current_depth,
                max_depth=effective_max_depth,
                lineage=str(guard_env.get(FANOUT_LINEAGE_ENV_VAR, "") or ""),
            )
            if adaptive_concurrency:
                summary["adaptive_admission"] = AdaptiveFanoutAdmission(
                    ceiling=concurrency,
                    dry_run=dry_run,
                ).receipt()
            return summary
    launch_gate = OwnerLaunchGate()
    spawn_ledger = _SpawnLedger(
        FANOUT_RUN_SPAWN_CEILING_DEFAULT if spawn_ceiling is None else spawn_ceiling
    )
    # Both boundary re-checks run first, before discovery, readiness probing,
    # any unit spawn, and any summary write: nothing downstream should observe a
    # contract whose goal or safety profile no longer matches the live state.
    verify_goal_matches_contract(contract, goal_text)
    verify_safety_profile_matches_contract(contract, live_safety_profile_revision)
    if executor_entries is None:
        executor_entries = _dispatch_executor_entries(paths, contract.get("units"), retarget_owner)
    preflight = fanout_dispatch_preflight(
        paths,
        contract,
        only_units=only_units,
        executor_entries=executor_entries,
        goal_text=goal_text,
        live_safety_profile_revision=live_safety_profile_revision,
    )
    units = preflight["units"]
    order = preflight["order"]
    selected = preflight["selected"]
    capability_prechecks = preflight["capability_prechecks"]
    invalid_units = preflight["invalid_selected"]
    platform_reason = user_executors.USER_EXECUTOR_PLATFORM_UNSUPPORTED
    if any(platform_reason in capability_prechecks[uid][2] for uid in invalid_units):
        return _refused_dispatch_summary(contract, dry_run, base_sha, platform_reason,
                                        "External executors require macOS or Linux.")
    # Before the catalog digest, discovery, readiness or any worktree: a unit
    # that asked for the remote lane is refused rather than quietly turned
    # into a local one. `None` leaves every ordinary dispatch untouched.
    remote_pr_refusal = _remote_pr_lane_refusal(
        executor_entries,
        contract,
        units,
        order,
        selected,
        allow_remote_pr=allow_remote_pr,
        dry_run=dry_run,
        base_sha=base_sha,
    )
    if remote_pr_refusal is not None:
        return remote_pr_refusal
    selected_capability_invalid = bool(invalid_units)
    capability_valid_units = [
        unit
        for unit_id, unit in units.items()
        if capability_prechecks[unit_id][1] is not None
        and not capability_prechecks[unit_id][2]
    ]
    current_catalog_digest = (
        ""
        if selected_capability_invalid
        else _current_catalog_digest(capability_valid_units)
    )
    # Resolved up here rather than beside the summary write below: the dispatch
    # loop needs it to write per-unit in-flight markers while units are running.
    fanout_id = str(contract.get("fanout_id", "") or "")
    health_events = (
        FanoutHealthEvents(
            fanout_id=fanout_id,
            revision=base_sha,
            emit=lambda event: write_fanout_health_event(paths, fanout_id, event),
            clock=health_clock,
        )
        if emit_health_events and fanout_id
        else None
    )
    review_budget = ReviewDispatchBudget(
        paths=paths,
        fanout_id=fanout_id,
        attempt_id=goal_attempt_id,
        limit=review_dispatch_budget,
        progressed=goal_attempt_progressed,
    )
    # Observed once per distinct owner, here at the dispatch boundary rather
    # than inside the prompt builder: `build_unit_prompt` stays a pure function
    # of its arguments, so a prompt built without discovery is byte-identical
    # across machines.
    discoveries = (
        {}
        if selected_capability_invalid
        else _owner_skill_discoveries(capability_valid_units, project_root=repo_root)
    )
    results: dict[str, dict[str, Any]] = {}
    prior_rows = _stored_rows(paths, fanout_id)
    # Read once, before any unit is considered: the plan is a pure function of
    # the prior journal and the contract's own dependency edges, so it is the
    # same plan on every machine and can be printed before anything spawns.
    resume_journal = clarification_resume_journal(paths, contract, {
        "journal": resume_journal, "base_sha": base_sha,
        "goal_attempt_id": goal_attempt_id, "only_units": list(only_units or []),
    })
    if resume_journal is not None:
        # Up to 1.0.12 the journal called a unit that gave up a success; its stored row knows better.
        resume_journal = {**resume_journal, "units": [
            journal_unit_entry(prior_rows[row["unit_id"]], fanout_id=fanout_id)
            if row["terminal_state"] == TERMINAL_SUCCEEDED and gave_up(prior_rows.get(row["unit_id"], {})) else row
            for row in resume_journal["units"]]}
    resume_plan = (
        None
        if resume_journal is None
        else plan_fanout_resume(
            resume_journal,
            order=order,
            depends_on={
                unit_id: [str(dep) for dep in (unit.get("depends_on") or [])]
                for unit_id, unit in units.items()
            },
        )
    )
    resume_decisions: dict[str, Mapping[str, Any]] = (
        {}
        if resume_plan is None
        else {str(decision["unit_id"]): decision for decision in resume_plan["decisions"]}
    )

    if resume_plan is not None and not only_units:
        for row in (resume_journal or {}).get('units', []):
            if isinstance(row, Mapping) and read_capacity_fields(row):
                decision = {'unit_id': str(row['unit_id']), 'prior_state': str(row['terminal_state']),
                    'action': 'hold_replay_unsafe', 'reason': 'capacity_requires_explicit_unit_selection',
                    'carry_forward': dict(row)}
                resume_decisions[str(row['unit_id'])] = decision
        resume_plan['decisions'] = [resume_decisions[str(row['unit_id'])] for row in resume_plan['decisions']]
        resume_plan['selected_units'] = [uid for uid in resume_plan['selected_units']
                                         if resume_decisions[uid]['action'] not in RESUME_HOLD_ACTIONS]
        resume_plan['held_units'] = [uid for uid in order if resume_decisions[uid]['action'] in RESUME_HOLD_ACTIONS]

    # A unit whose repair loop an earlier dispatch left pending -- its checks
    # observed failing with budget left -- is dispatched again as a repair,
    # ahead of the hold and completion probes that would otherwise skip it as
    # the exit-0 unit it was. The count continues from the journal.
    repair_resume: dict[str, dict[str, Any]] = {}
    repair_journal = {uid: _journaled_unit_repair(paths, units[uid]) for uid in order if declared_max_repair_attempts(units[uid])}
    if run_verification and not dry_run and not selected_capability_invalid:
        for unit_id in repair_journal:
            if unit_id in selected and repair_journal[unit_id]["state"] == REPAIR_STATE_PENDING:
                repair_resume[unit_id] = repair_journal[unit_id]
                # Its resume-plan verdict (typically `hold_succeeded` for
                # an exit-0 unit) no longer describes what this run does.
                resume_decisions.pop(unit_id, None)

    def _completed(unit: Mapping[str, Any]) -> bool:
        uid = str(unit["unit_id"])
        # A blocked repair loop spent its budget: its hold stays, and no new attempt starts.
        return _already_completed(paths, unit, prior_rows.get(uid, {}),
                                  blocked=repair_journal.get(uid, {}).get("state") == REPAIR_STATE_BLOCKED)

    if selected_capability_invalid:
        invalid_reason = (
            "selected batch refused because capability evidence is invalid for "
            + ", ".join(invalid_units)
        )
        for unit_id in order:
            unit = units[unit_id]
            held = _resume_hold(paths, unit, resume_decisions.get(unit_id))
            if held is not None:
                results[unit_id] = held
                continue
            if _completed(unit):
                results[unit_id] = _skipped_completed(paths, unit)
                continue
            if unit_id not in selected:
                results[unit_id] = _skipped(unit, "not_selected")
                continue
            owner, _snapshot, errors = capability_prechecks[unit_id]
            if errors:
                results[unit_id] = _capability_refusal_entry(unit, owner, errors)
            elif any(
                _dependency_failed(results.get(str(dependency)))
                for dependency in unit.get("depends_on", []) or []
            ):
                results[unit_id] = _blocked(unit, results)
            else:
                results[unit_id] = {
                    "unit_id": unit_id,
                    "run_ref": str(unit.get("run_ref", unit_id)),
                    "owner": owner,
                    "status": "capability_snapshot_invalid",
                    **_dispatch_status_ladder(),
                    "reason": invalid_reason,
                }

    for unit_id in order if not selected_capability_invalid else ():
        unit = units[unit_id]
        if unit_id in repair_resume:
            continue
        # The resume verdict is read BEFORE the completion probe on purpose: a
        # unit the journal held as replay-unsafe must stay held even where the
        # run journal it would be probed against has since been pruned.
        held = _resume_hold(paths, unit, resume_decisions.get(unit_id))
        if held is not None:
            if unit_id in selected and (word := gave_up(prior_rows.get(unit_id, {}))):
                held["unit_state_reason"] = word  # Asked for and still not done: a nonzero exit, as for a spent repair.
            results[unit_id] = held
        elif _completed(unit):
            # Completed units satisfy dependencies whether or not they are in
            # the current selection, so partial re-dispatch of downstream
            # units works after an earlier run (or manual recovery) finished
            # their prerequisites.
            results[unit_id] = _skipped_completed(paths, unit)
            # Skipped, not re-run: the hold is released by the verdict the
            # earlier dispatch journaled, or stays closed without one.
            if unit.get("kind") == REPRODUCTION_UNIT_KIND:
                results[unit_id]["reproduction"] = _journaled_reproduction(paths, unit)
        elif unit_id not in selected:
            results[unit_id] = _skipped(unit, "not_selected")
        # A skipped unit whose loop an earlier dispatch ran still reports it:
        # a budget spent then is still spent, and the batch must say so.
        if unit_id in results and repair_journal.get(unit_id, {}).get("state", REPAIR_STATE_NONE) != REPAIR_STATE_NONE:
            _with_repair_record(paths, unit, results[unit_id], sets_exit_code=unit_id in selected and not dry_run)

    pending = [unit_id for unit_id in order if unit_id not in results]

    def _reproduction_held(dependency: str) -> bool:
        # Finished and satisfied as an ordinary dependency, but a reproduction
        # whose receipt does not release the hold. Terminal for this dispatch:
        # the receipt of a finished unit does not change afterwards.
        result = results.get(dependency)
        return (
            result is not None
            and _dependency_satisfied(result)
            and not reproduction_hold_released(units.get(dependency, {}), result)
        )
    admission = (
        AdaptiveFanoutAdmission(ceiling=concurrency, dry_run=dry_run)
        if adaptive_concurrency
        else None
    )
    # Per-owner lanes (the pi-family runtime's per-provider limiter, reduced to what this
    # blocking pool can honor): only owners the policy names get a lane
    # semaphore — the global pool alone governs everyone else. The gate
    # wraps the unit's WHOLE lifecycle (readiness probe, worktree, spawn,
    # and local verification when requested), so an over-subscribed owner
    # holds a pool slot while it waits and can delay other owners' ready
    # units queued behind it; with the pool sized to the global
    # ceiling that is the same trade the pi-family runtime's global permit makes.
    owner_gates = {
        owner: threading.BoundedSemaphore(int(width))
        for owner, width in (per_owner_lanes or {}).items()
        if isinstance(width, int) and not isinstance(width, bool) and int(width) >= 1
    }
    # One stagger per run: real spawns of this fanout space out so the first
    # request writes the provider prompt cache the siblings read. It engages
    # only for runners carrying the real-runner `accepts_on_spawn` seam, so
    # injected test runners and dry runs never wait.
    spawn_stagger = _SpawnStagger(CACHE_WARM_SPAWN_STAGGER_SECONDS)
    verification_execution_gate = (
        VerificationExecutionGate(max(1, concurrency)) if run_verification and not dry_run else None
    )
    # Every per-unit argument except the unit and its capability precheck.
    # Named once so the post-run recovery pass re-dispatches a retargeted unit
    # through exactly the arguments the pool used, rather than a second
    # hand-maintained copy of them that would drift on the next new parameter.
    unit_dispatch_kwargs: dict[str, Any] = {
        "executor_entries": executor_entries,
        "goal_text": goal_text,
        "repo_root": repo_root,
        "base_sha": base_sha,
        "source_ref": source_ref,
        "timeout": timeout,
        "dry_run": dry_run,
        "run_verification": run_verification,
        "allow_unconfined": allow_unconfined,
        "runner": runner,
        "readiness": readiness,
        "current_catalog_digest": current_catalog_digest,
        "fanout_id": fanout_id,
        "discoveries": discoveries,
        "spawn_stagger": spawn_stagger,
        "spawn_ledger": spawn_ledger,
        "dispatch_depth": current_depth,
        "base_env": guard_env,
        "environment_policy": environment_policy,
        "max_retries": max_retries,
        "rng": rng,
        "sleep": sleep,
        "ignore_limit_signal": ignore_limit_signal,
        "review_budget": review_budget,
        # The check wave inside each unit rides the same policy-resolved width
        # as the unit pool itself — never a new unbounded pool.
        "verification_wave_width": max(1, concurrency),
        "verification_execution_gate": verification_execution_gate,
        # One caller-owned engine carries its cache and single-flight identity
        # across every eligible unit in this dispatch.
        "diagnostic_engine": diagnostic_engine,
        "health_events": health_events,
        "invocation_id": str(uuid4()),
        "session_contract_digest": fanout_contract_digest(contract),
        "launch_gate": launch_gate,
        "capacity_sources": capacity_sources,
        "capacity_resume_rows": {
            str(row.get('unit_id')): row for row in (resume_journal or {}).get('units', [])
            if isinstance(row, Mapping) and only_units and row.get('unit_id') in only_units
            and row.get('status') in CAPACITY_STATUSES
        },
    }

    def _dispatch_with_owner_gate(unit: Mapping[str, Any], **kwargs: Any) -> dict[str, Any]:
        # A worker that reaches its turn after the interrupt — queued in the
        # pool, or parked on the owner gate while the batch died — must not
        # start a fresh agent CLI nobody will ever collect.
        if _INTERRUPT_FLAG.is_set():
            return _skipped(unit, UNIT_STATUS_NOT_STARTED_CANCELLED)
        gate = owner_gates.get(str(unit.get("owner") or "choose"))
        resume = repair_resume.get(str(unit["unit_id"]))
        if gate is None:
            if health_events is not None:
                health_events.started(str(unit["unit_id"]))
            return _dispatch_unit_until_repaired(paths, unit, resume=resume, **kwargs)
        with gate:
            if _INTERRUPT_FLAG.is_set():
                return _skipped(unit, UNIT_STATUS_NOT_STARTED_CANCELLED)
            if health_events is not None:
                health_events.started(str(unit["unit_id"]))
            return _dispatch_unit_until_repaired(paths, unit, resume=resume, **kwargs)

    # SIGTERM must not orphan the spawned agent CLIs (the pi-family runtime's
    # launcher incident): the handler terminates every live unit group and raises so
    # the interrupt path below records the batch honestly, then the original
    # signal is re-raised to the caller — a supervisor still observes the
    # death it asked for. Installed only in the main thread; anywhere else
    # Python forbids signal.signal and the default disposition stands.
    # One dispatch per process is the supported shape, so clearing the
    # interrupt flag here cannot strand another run's interrupt.
    _INTERRUPT_FLAG.clear()
    installed_term = False
    previous_term: Any = None
    interrupted_by: BaseException | None = None
    dispatcher_error: Exception | None = None
    futures: dict[str, Any] = {}
    pool = ThreadPoolExecutor(max_workers=max(1, concurrency))
    try:
        if threading.current_thread() is threading.main_thread():
            def _on_sigterm(signum: int, frame: Any) -> None:
                terminate_live_unit_groups()
                raise SystemExit(128 + signum)

            previous_term = signal.signal(signal.SIGTERM, _on_sigterm)
            installed_term = True
        # Dependency-frontier admission, learned from the pi-family runtime's DAG scheduler: a
        # unit is admitted the moment EVERY unit it depends on completed —
        # never because a wave boundary was reached — so an unrelated slow
        # sibling cannot starve ready dependents behind a barrier the
        # contract never promised. `merge_order`'s wave grouping is
        # informational from here on; admission is per-completion.
        def _submit(unit_id: str) -> None:
            if health_events is not None:
                health_events.queued(
                    unit_id,
                    dependencies=tuple(str(dep) for dep in units[unit_id].get("depends_on", []) or []),
                    resource_class=str(units[unit_id].get("owner") or "choose"),
                )
            futures[unit_id] = pool.submit(
                _dispatch_with_owner_gate,
                units[unit_id],
                **unit_dispatch_kwargs,
                capability_precheck=capability_prechecks[unit_id],
            )

        def _admit_frontier() -> None:
            # Blocking on a failed dependency is safe to do eagerly here:
            # unit failure is terminal in this engine (no revive), unlike the
            # pi-family runtime's scheduler whose quiescence-gated cascade protects revivable
            # nodes. The no-progress fallback below still catches a pending
            # set that can neither run nor block (validated cycles aside).
            for unit_id in list(pending):
                if unit_id in futures:
                    continue
                deps = units[unit_id].get('depends_on', [])
                held = [dep for dep in deps if _reproduction_held(dep)]
                if all(dep in results for dep in deps) and (
                    held or any(_dependency_failed(results.get(dep)) for dep in deps)
                ):
                    results[unit_id] = _blocked(units[unit_id], results, reproduction_held=held)
                    pending.remove(unit_id)
            available_slots = (
                admission.available_slots(
                    sum(1 for unit_id in pending if unit_id in futures)
                )
                if admission is not None
                else None
            )
            for unit_id in list(pending):
                if available_slots is not None and available_slots <= 0:
                    break
                if unit_id in futures:
                    continue
                # A unit held by a reproduction never reaches this line: every
                # dependency satisfied means every dependency has a result, and
                # the blocking pass above already took it out of `pending`.
                if all(_dependency_satisfied(results.get(dep)) for dep in units[unit_id].get("depends_on", [])):
                    _submit(unit_id)
                    if available_slots is not None:
                        available_slots -= 1

        _admit_frontier()
        while pending:
            inflight = {unit_id: futures[unit_id] for unit_id in pending if unit_id in futures}
            if not inflight:
                # Nothing running and nothing admissible: the remainder can
                # only be waiting on units that will never complete.
                for unit_id in list(pending):
                    results[unit_id] = _blocked(units[unit_id], results)
                    pending.remove(unit_id)
                break
            done, _ = futures_wait(inflight.values(), return_when=FIRST_COMPLETED)
            for unit_id, future in inflight.items():
                if future in done:
                    result = future.result()
                    results[unit_id] = result
                    if admission is not None:
                        admission.observe(unit_id, result)
                    pending.remove(unit_id)
            _admit_frontier()
        pool.shutdown(wait=True)
    except (KeyboardInterrupt, SystemExit) as exc:
        # Ctrl-C or a handled SIGTERM: stop admitting work, kill every live
        # unit group (children run in their own sessions now, so the tty no
        # longer delivers SIGINT to them), collect what the killed workers
        # still return, and mark everything never started as interrupted —
        # a unit silently missing from the rollup would read as never
        # planned rather than cut short.
        interrupted_by = exc
        _INTERRUPT_FLAG.set()
        pool.shutdown(wait=False, cancel_futures=True)
        terminate_live_unit_groups()
        for unit_id, future in list(futures.items()):
            if unit_id in results:
                continue
            try:
                result = future.result(timeout=UNIT_TERMINATE_GRACE_SECONDS + 5)
                results[unit_id] = result
                if admission is not None:
                    admission.observe(unit_id, result)
            except (FuturesCancelledError, KeyboardInterrupt, SystemExit):
                # `shutdown(cancel_futures=True)` cancels only futures the pool
                # never started, so a cancelled future is a unit that never
                # spawned: there is nothing on disk to preserve.
                results[unit_id] = _skipped(units[unit_id], UNIT_STATUS_NOT_STARTED_CANCELLED)
            except FuturesTimeoutError:
                # It was in flight and did not come back inside the terminate
                # grace. Whether it wrote anything is genuinely unknown, and a
                # resume has to ask rather than assume either way.
                results[unit_id] = _skipped(units[unit_id], UNIT_STATUS_CANCELLED_OUTCOME_UNKNOWN)
            if unit_id in pending:
                pending.remove(unit_id)
        for unit_id in list(pending):
            if unit_id not in results:
                results[unit_id] = _skipped(units[unit_id], UNIT_STATUS_NOT_STARTED_CANCELLED)
            pending.remove(unit_id)
        # A group-terminated unit exits with a negative signal code. Reported as
        # `failed` it reads as a genuine model failure in the merged summary and
        # sends the next reader hunting a defect that does not exist, so the
        # observed termination is recorded as the terminal state it was. The
        # failure classification goes with it: a stop is not a crash, and a
        # cancelled unit's `failure_kind` would otherwise steer the recovery
        # interview toward a fault nobody observed.
        for entry in results.values():
            exit_code = entry.get("exit_code")
            if isinstance(exit_code, int) and exit_code < 0:
                entry["interrupted"] = True
                entry["status"] = UNIT_STATUS_CANCELLED
                entry.pop("failure_kind", None)
                entry.pop("limit_shaped", None)
                entry.pop("limit_pattern", None)
    except Exception as exc:
        # Preserve completed siblings and the failing attempt before propagating
        # the original error. No replacement process or recovery is authorized.
        dispatcher_error = exc
        _INTERRUPT_FLAG.set()
        pool.shutdown(wait=False, cancel_futures=True)
        terminate_live_unit_groups()
        pool.shutdown(wait=True)
        for unit_id in pending:
            future = futures.get(unit_id)
            if future is None or future.cancelled():
                results[unit_id] = _skipped(units[unit_id], UNIT_STATUS_NOT_STARTED_CANCELLED)
            elif future.exception() is None:
                results[unit_id] = future.result()
            else:
                run_ref = str(units[unit_id]['run_ref'])
                owner = str(units[unit_id].get('owner') or 'choose')
                events = read_observation_events(paths, run_id=run_ref)
                projection: dict[str, object] = project_run_failure_diagnostic(events, run_id=run_ref)
                attempt_id = str(projection.get('attempt_id') or uuid4().hex)
                if 'failure_diagnostic' not in projection:
                    projection = {'attempt_id': attempt_id, 'failure_diagnostic':
                        build_failure_diagnostic(
                            fanout_id=fanout_id, unit_id=unit_id, run_ref=run_ref, owner=owner,
                            attempt_id=attempt_id, worktree_ref=None, base_sha=base_sha,
                            observed_revision=None, phase='dispatcher', reason='internal_error',
                            returncode=None, exit_code_source='not_observed')}
                projection.update(project_run_executor_session(events, run_id=run_ref))
                results[unit_id] = {
                    'unit_id': unit_id, 'run_ref': run_ref, 'owner': owner,
                    'status': 'dispatcher_failed', **_dispatch_status_ladder(), **projection}
                if (worktree := _worktree_path(repo_root, unit_id)).is_dir():
                    results[unit_id]['worktree_path'] = str(worktree)
        pending.clear()
    finally:
        # Idempotent after the success/interrupt shutdowns; without it, a
        # worker exception re-raised by future.result() leaks live pool
        # threads that the interpreter then joins at exit. A plain exception
        # unwinding here (not the handled interrupt) must also not orphan
        # live agent groups — the same hazard the signal path closes.
        if sys.exc_info()[0] is not None and interrupted_by is None:
            terminate_live_unit_groups()
            if verification_execution_gate is not None:
                verification_execution_gate.shutdown()
        pool.shutdown(wait=False, cancel_futures=True)
        if installed_term:
            signal.signal(signal.SIGTERM, previous_term)

    try:
        # Recovery runs on the collected results and before the summary is built, so
        # a retarget attempt's own outcome and a `wait` mark are both in hand when
        # the run journal is projected. An interrupted batch is skipped entirely:
        # the operator already asked for it to stop.
        failure_recovery = (
            None
            if (dry_run or interrupted_by is not None or dispatcher_error is not None)
            else _run_failure_recovery(
                paths,
                results=results,
                order=order,
                units=units,
                repo_root=repo_root,
                timeout=timeout,
                mode=on_failure,
                retarget_owner=retarget_owner,
                interactive=interactive,
                read_line=read_line,
                write_line=write_line,
                hermes_routing=hermes_routing,
                hermes_child=hermes_child,
                unit_dispatch_kwargs=unit_dispatch_kwargs,
            )
        )
        # The fan-in gate the unit workers deferred integration-tier checks on:
        # the pool has drained, so every selected unit is terminal and those
        # checks may run now — once per integrated revision, with unit-tier
        # receipts sharing the process the worker already ran.
        if run_verification and not dry_run and interrupted_by is None and dispatcher_error is None and verification_execution_gate is not None:
            _run_integration_verification_wave(
                paths,
                results=results,
                units=units,
                order=order,
                selected_unit_ids=selected,
                runner=runner,
                wave_width=max(1, concurrency),
                fanout_id=fanout_id,
                integrated_worktree=integrated_worktree,
                integrated_revision=integrated_revision,
                execution_gate=verification_execution_gate,
                diagnostic_engine=diagnostic_engine,
                base_env=guard_env,
                dispatch_depth=current_depth,
                environment_policy=environment_policy,
                allow_unconfined=allow_unconfined,
            )
    finally:
        if verification_execution_gate is not None:
            verification_execution_gate.shutdown()
    final_review: dict[str, object] | None = None
    if final_review_engine is not None and dispatcher_error is None:
        current_integrated_revision = (
            _verification_worktree_revision(runner, integrated_worktree)
            if integrated_worktree is not None
            else None
        )
        producer_results = {unit_id: results[unit_id] for unit_id in selected if unit_id in results}
        producer_evidence = (
            len(producer_results) == len(selected)
            and bool(producer_results)
            and integrated_worktree is not None
            and all(_producer_verification_is_sufficient(entry) for entry in producer_results.values())
            and _integrated_checkout_contains_producer_heads(runner, integrated_worktree, producer_results)
        )
        integration_green = (
            _integration_tier_verification_passed(results, selected)
            and current_integrated_revision == integrated_revision
        )
        review_task = f"{fanout_id}:review"
        if health_events is not None and integration_green and producer_evidence:
            health_events.queued(
                review_task,
                dependencies=tuple(sorted(selected)),
                resource_class="final_review",
                phase="review",
                revision=current_integrated_revision,
            )
            health_events.started(review_task, phase="review")
        final_review = run_final_review_after_integration(
            final_review_engine,
            integrated_revision=integrated_revision or "",
            integration_green=integration_green,
            producer_evidence=producer_evidence,
            workspace_revision=(
                lambda: _verification_worktree_revision(
                    runner, integrated_worktree
                )
                if integrated_worktree is not None
                else None
            ),
        )
        if health_events is not None and integration_green and producer_evidence:
            health_events.finished(
                review_task,
                terminal_status=(
                    "succeeded" if final_review.get("final_review_status") == "PASS" else "failed"
                ),
                phase="review",
            )
    summary_units = [results[unit_id] for unit_id in order]
    for entry in summary_units:
        if entry.get('status') == 'blocked_by_capacity_dependency' and not entry.get('capacity'):
            trigger = next((results[dep].get('capacity') for dep in entry['blocked_on']
                            if results.get(dep, {}).get('capacity')), None)
            if trigger is not None:
                trip = launch_gate.rejection(str(trigger['owner']))
                if trip is not None:
                    binding = AdmissionBinding(str(entry['owner']), fanout_id, str(entry['unit_id']),
                        str(entry['run_ref']), 1, base_sha, str(_worktree_path(repo_root, str(entry['unit_id']))),
                        str(unit_dispatch_kwargs['invocation_id']), str(uuid4()))
                    entry.update(_capacity_entry(paths, units[str(entry['unit_id'])], binding, trip,
                        status='blocked_by_capacity_dependency', contract_digest=fanout_contract_digest(contract)))
        decision = resume_decisions.get(str(entry.get("unit_id", "")))
        if decision is not None and "resume" not in entry:
            # A re-dispatched unit says which resume rule admitted it, so the
            # summary answers "why did this run again" without the reader
            # having to join it back against the plan.
            entry["resume"] = _resume_note(decision)
    origin_session_id = hermes_origin_session_id()
    if origin_session_id:
        for entry in summary_units:
            if entry.get("status") not in _DISPATCH_SKIP_STATUSES:
                entry["origin_session_id"] = origin_session_id
    _apply_integration_readiness(summary_units)
    summary = {
        "schema_version": FANOUT_DISPATCH_SCHEMA_VERSION,
        "fanout_id": contract.get("fanout_id", ""),
        "dry_run": dry_run,
        "observed_at": utc_now(),
        "merge_order": order,
        "units": summary_units,
        "integration_ready_units": [
            entry["unit_id"] for entry in summary_units if entry.get("integration_ready")
        ],
        # Units the operator let run with no proven write fence
        # (`--allow-unconfined`): they wrote with the operator's full access.
        "unconfined_units": [
            entry["unit_id"] for entry in summary_units
            if isinstance(entry.get("filesystem_confinement"), Mapping)
            and entry["filesystem_confinement"].get("unconfined_opt_in") is True
        ],
        # The counterpart to process success: units that failed but left work worth
        # looking at before anyone re-runs them from scratch.
        "recovery_available_units": _recovery_available(summary_units),
        "auto_merge": False,
        "dependency_bar": (
            "A satisfied dependency means only that the owner agent process exited 0. "
            "It is not verified, reviewed, or correct work."
        ),
        "base_sha": base_sha,
        "claim_boundary": f"{DISPATCH_CLAIM_BOUNDARY} {FANOUT_CLAIM_BOUNDARY}",
    }
    summary['capacity'] = capacity_summary(summary_units,
        requested=(concurrency_policy or {}).get('requested', concurrency), effective=max(1, concurrency),
        recognized_sources=launch_gate.recognized_sources())
    if final_review is not None:
        summary.update(final_review)
    summary["review_dispatch_budget"] = {
        "schema_version": "fanout_review_dispatch_budget/v1",
        "attempt_id": review_budget.attempt_id,
        "limit_per_role": review_budget.limit,
        "progressed": review_budget.progressed,
        "state_path": str(review_budget.path),
        "claim_boundary": "Budget accounting is not review, verification, CI, or merge evidence.",
    }
    if admission is not None:
        summary["adaptive_admission"] = admission.receipt()
    if concurrency_policy:
        # How the pool width was chosen (policy default vs flag, any clamp)
        # so a dispatch record answers "why did only N run at once".
        summary["concurrency"] = dict(concurrency_policy)
    # The bounds this run actually ran under, and how much of the budget it
    # used: a unit refused as `spawn_ceiling_reached` is otherwise the only
    # trace, and a summary that hit the ceiling exactly should say so.
    summary["spawn_guard"] = {
        "depth": current_depth,
        "max_depth": effective_max_depth,
        "run_spawn_ceiling": spawn_ledger.ceiling,
        "spawns_claimed": spawn_ledger.claimed,
        "claim_boundary": FANOUT_SPAWN_GUARD_CLAIM_BOUNDARY,
    }
    if origin_session_id:
        # Covers this invocation's recovery attempts, which live on the
        # summary rather than on a unit row.
        summary["origin_session_id"] = origin_session_id
    if failure_recovery is not None:
        summary["failure_recovery"] = failure_recovery
    if resume_plan is not None:
        summary["resume"] = {**resume_plan, "counts": resume_counts(resume_plan["decisions"])}
    if interrupted_by is not None:
        # A cut-short batch says so; units that never started carry the
        # `not_started_cancelled` status rather than silently vanishing from the
        # rollup as if they were never planned.
        summary["interrupted"] = True
        # Which units ended in which cancellation state, so the summary answers
        # "what happened to each of them" without a reader re-deriving it from
        # per-unit rows. Present only on a cancelled batch: an ordinary dispatch
        # has nothing to say here and should not carry an empty section.
        summary["cancellation"] = _cancellation_rollup(summary_units)
    if not dry_run and fanout_id:
        from .fanout_artifacts import fanout_dispatch_summary_path, fanout_run_journal_path

        # Metadata-only persistence so `omh coding fanout brief` can join
        # observed telemetry without replaying the journal. The validated
        # helper re-checks the id pattern and containment because this
        # fanout_id comes from the contract body, not the CLI argument.
        # Per-unit entries merge with the stored summary so a partial
        # re-dispatch (`--unit b`) does not erase unit a's observed telemetry
        # with a skipped placeholder.
        summary_path = fanout_dispatch_summary_path(paths, fanout_id)
        summary['contract_digest'] = fanout_contract_digest(contract)
        stored = _merged_dispatch_summary(_stored_rows(paths, fanout_id), summary)
        atomic_write_json(summary_path, stored, private=True)
        # What is printed agrees with what is stored; only `status` stays this run's own answer, so
        # `already_completed` still means "I did not re-run this". The journal is a view of the stored rows, except
        # for a unit an explicit journal holds: that verdict rides on this run's row.
        held = {str(entry["unit_id"]): entry for entry in summary["units"] if (entry.get("resume") or {}).get("carry_forward")}
        summary["units"] = _with_carried_recovery(summary["units"], stored["units"])
        summary.update({key: stored[key] for key in ("integration_ready_units", "recovery_available_units")})
        journal = build_fanout_run_journal(
            {**summary, "units": [held.get(str(row.get("unit_id")), row) for row in stored["units"]]})
        summary["run_journal_path"] = str(
            write_fanout_run_journal(fanout_run_journal_path(paths, fanout_id), journal)
        )
    if dispatcher_error is not None:
        raise dispatcher_error
    if isinstance(interrupted_by, SystemExit):
        # The summary is written; now honor the termination that was asked
        # for, so a supervisor still observes the death it requested (the pi-family
        # runtime's launcher discipline). Ctrl-C returns the summary instead — the
        # operator is at the keyboard reading it.
        raise interrupted_by
    return summary


def _silent_write_line(_line: str) -> None:
    """Default narration sink: a library call prints nothing.

    The decisions and their options ride the summary, so a programmatic caller
    already has everything the narration would have said. The CLI passes a real
    writer (stderr, so a piped JSON stdout stays clean).
    """
    return None


def _run_failure_recovery(
    paths: OmhPaths,
    *,
    results: dict[str, dict[str, Any]],
    order: Sequence[str],
    units: Mapping[str, Mapping[str, Any]],
    repo_root: Path,
    timeout: int,
    mode: str,
    retarget_owner: str,
    interactive: bool,
    read_line: Callable[[str], str] | None,
    write_line: Callable[[str], None] | None,
    hermes_routing: Mapping[str, Any] | None,
    hermes_child: Callable[..., Mapping[str, Any]] | None,
    unit_dispatch_kwargs: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Offer, record, and carry out one recovery action per recoverable failure.

    Returns None when nothing failed recoverably, so a clean run's summary is
    byte-identical to what it was before this lane existed. Every decision is
    recorded whether or not it changed anything: `report` is a decision too, and
    an operator who was shown three options and picked none should be able to
    see that in the record.

    The one invariant this function exists to hold: no coding owner is ever
    switched without an explicit choice — an interview answer, or an explicit
    `--on-failure=retarget:<owner>` on the command line.
    """
    # Markers for THIS fanout only, read once. They are what the plan's
    # live-worker rule is checked against: a unit whose scope another session
    # still occupies must be waited on, never given a second worker. Marker
    # presence is not liveness and the plan says so when it fires.
    candidates = recovery_candidates(
        [results[unit_id] for unit_id in order if unit_id in results],
        inflight=_recovery_inflight(paths, str(unit_dispatch_kwargs["fanout_id"])),
    )
    if not candidates:
        return None
    emit = write_line if write_line is not None else _silent_write_line
    hermes_available = hermes_routing_available(hermes_routing)
    context: dict[str, Any] | None = None

    def _choice_context() -> Mapping[str, Any]:
        nonlocal context
        if context is None:
            from .executor_readiness import executor_choice_context

            try:
                context = dict(executor_choice_context(paths))
            except (OSError, ValueError):
                # Ranking context is advisory. Losing it costs the operator the
                # readiness column on the retarget list, never the choice.
                context = {"candidates": []}
        return context

    decisions: list[dict[str, Any]] = []
    for candidate in candidates:
        unit_id = str(candidate["unit_id"])
        entry = results[unit_id]
        retargets = retarget_candidates(_choice_context(), exclude_owner=str(candidate["owner"]))
        options = recovery_options(
            candidate=candidate, retargets=retargets, hermes_available=hermes_available
        )
        chosen = _chosen_recovery(
            candidate=candidate,
            options=options,
            mode=mode,
            retarget_owner=retarget_owner,
            interactive=interactive,
            read_line=read_line,
            emit=emit,
        )
        decision = recovery_decision(
            candidate=candidate,
            choice=str(chosen["choice"]),
            target_owner=str(chosen.get("target_owner", "")),
            consent=HERMES_LANE_CONSENT if chosen["choice"] == CHOICE_HERMES else "",
            reason=str(chosen.get("reason", "")),
        )
        decision["options"] = options
        if entry.get("repair_card") is not None:
            decision["repair_card"] = entry["repair_card"]
        if decision["choice"] == CHOICE_RETARGET:
            decision["attempt"] = _retarget_dispatch(
                paths,
                unit=units[unit_id],
                new_owner=str(decision["target_owner"]),
                failed_owner=str(candidate["owner"]),
                unit_dispatch_kwargs=unit_dispatch_kwargs,
            )
        elif decision["choice"] == CHOICE_HERMES:
            with _unit_lock(paths, units[unit_id]) as busy:
                decision["attempt"] = busy or _hermes_recovery_dispatch(
                    paths,
                    unit=units[unit_id],
                    repo_root=repo_root,
                    timeout=timeout,
                    routing=hermes_routing or {},
                    hermes_child=hermes_child,
                    unit_dispatch_kwargs=unit_dispatch_kwargs,
                )
        elif decision["choice"] == CHOICE_WAIT:
            # No re-dispatch: the mark on the unit is the whole action, and the
            # run journal turns it into the next resume's selection.
            entry["awaiting_retry"] = True
        entry["recovery_choice"] = {
            "choice": decision["choice"],
            "failure_kind": str(candidate["failure_kind"]),
            **({"target_owner": decision["target_owner"]} if decision.get("target_owner") else {}),
        }
        decisions.append(decision)
    return {
        "schema_version": FAILURE_RECOVERY_SCHEMA_VERSION,
        "mode": mode,
        "interactive": bool(interactive and read_line is not None),
        "decisions": decisions,
        "awaiting_retry_units": [
            str(decision["unit_id"]) for decision in decisions if decision["choice"] == CHOICE_WAIT
        ],
        "claim_boundary": FAILURE_RECOVERY_CLAIM_BOUNDARY,
    }


def _chosen_recovery(
    *,
    candidate: Mapping[str, Any],
    options: Sequence[Mapping[str, Any]],
    mode: str,
    retarget_owner: str,
    interactive: bool,
    read_line: Callable[[str], str] | None,
    emit: Callable[[str], None],
) -> dict[str, Any]:
    """Resolve one unit's recovery choice from the mode, or by asking.

    A named mode is obeyed without a prompt even on a terminal: the operator
    already answered on the command line. `report` prompts only when the caller
    stated the session is interactive AND supplied a reader — which is how a
    non-tty invocation can never block.
    """
    by_choice = {str(option.get("choice")): option for option in options}
    if mode == CHOICE_RETARGET:
        if retarget_owner == str(candidate.get("owner", "")):
            return {
                "choice": CHOICE_REPORT,
                "reason": f"--on-failure named {retarget_owner}, the owner that just failed",
            }
        return {"choice": CHOICE_RETARGET, "target_owner": retarget_owner}
    if mode == ON_FAILURE_HERMES:
        option = by_choice.get(CHOICE_HERMES, {})
        if not option.get("available"):
            return {"choice": CHOICE_REPORT, "reason": str(option.get("unavailable_reason", ""))}
        return {"choice": CHOICE_HERMES}
    if mode == ON_FAILURE_WAIT:
        return {"choice": CHOICE_WAIT}
    if interactive and read_line is not None:
        return prompt_recovery_choice(
            candidate=candidate, options=options, read_line=read_line, write_line=emit
        )
    _report_recovery_options(candidate=candidate, options=options, emit=emit)
    return {"choice": CHOICE_REPORT, "reason": "no recovery action was requested"}


def _report_recovery_options(
    *,
    candidate: Mapping[str, Any],
    options: Sequence[Mapping[str, Any]],
    emit: Callable[[str], None],
) -> None:
    emit(
        f"Unit {candidate.get('unit_id')} failed on {candidate.get('owner')} as "
        f"{candidate.get('failure_kind')}. Recovery options (none taken; pass --on-failure to choose):"
    )
    # Same line the interview prints: the operator reading a non-interactive
    # report needs the cause and its precondition as much as the one answering
    # a prompt does.
    plan_line = plan_summary_line(candidate.get("plan"))
    if plan_line:
        emit(f"  {plan_line}")
    for option in options:
        suffix = "" if option.get("available") else f"  (unavailable: {option.get('unavailable_reason')})"
        emit(f"  [{option.get('key')}] {option.get('title')}{suffix}")


def _capability_refusal_status(errors: Sequence[str]) -> str:
    for status in (*FAIL_CLOSED_VERDICTS, OWNER_PROFILE_RENAMED, "user_executor_binding_refused"):
        if any(str(error).startswith(f"{status}:") for error in errors):
            return status
    return "capability_snapshot_invalid"


def _capability_refusal_entry(
    unit: Mapping[str, Any],
    owner: str,
    errors: Sequence[str],
) -> dict[str, Any]:
    """The unit row for a spawn the frozen capability evidence refused.

    The refusal is a failed unit, not a skipped one: the work did not happen,
    and a shell reading only the exit status must learn that. `failure_kind`
    is the one signal `_fanout_dispatch_exit_code` reads, so the row carries
    it -- the same way a workspace-blocked spawn does -- and the status keeps
    naming which gate refused.
    """
    unit_id = str(unit.get("unit_id", ""))
    return {
        "unit_id": unit_id,
        "run_ref": str(unit.get("run_ref", unit_id)),
        "owner": owner,
        "status": _capability_refusal_status(errors),
        **_dispatch_status_ladder(),
        "reason": "; ".join(errors),
        "failure_kind": FAILURE_KIND_CAPABILITY_GATE,
    }


def _retarget_dispatch(
    paths: OmhPaths,
    *,
    unit: Mapping[str, Any],
    new_owner: str,
    failed_owner: str,
    unit_dispatch_kwargs: Mapping[str, Any],
) -> dict[str, Any]:
    """Re-dispatch one failed unit under an explicitly chosen different owner.

    The attempt runs as a DERIVED unit id, which is what gives it its own
    worktree and branch. Reusing the failed unit's worktree would mean either
    building on state a refused spawn left behind or deleting an operator's
    directory, and this engine does neither — `worktree_creator` refuses a
    pre-existing path for exactly that reason.

    The frozen model route is dropped rather than carried across: a model id
    belongs to the CLI it was resolved for, and handing codex's route to claude
    substitutes a value the contract never froze for this owner. The retarget
    falls through to the new owner's own dispatch-model preference, or its CLI
    default, both of which are recorded.
    """
    from .executor_capability_snapshots import (
        ExecutorCapabilitySnapshotError,
        resolved_executor_capability_snapshot,
    )

    unit_id = str(unit.get("unit_id", ""))
    retarget_id = f"{unit_id}-retarget-{new_owner}"
    try:
        snapshot = resolved_executor_capability_snapshot(
            new_owner, paths.executor_capability_snapshots_dir
        )
    except (ExecutorCapabilitySnapshotError, ValueError) as exc:
        return {
            "unit_id": retarget_id,
            "owner": new_owner,
            "status": "capability_snapshot_invalid",
            "reason": str(exc),
        }
    handoff = dict(unit.get("handoff") or {})
    handoff.pop("user_executor", None)
    entry = unit_dispatch_kwargs.get("executor_entries", {}).get(new_owner)
    if entry is not None:
        handoff["user_executor"] = {"id": entry.id, "definition_sha256": entry.definition_sha256}
    handoff["executor_target"] = new_owner
    handoff["executor_capability_snapshot"] = snapshot
    handoff["executor_capability_snapshot_policy"] = "frozen_required"
    handoff.pop("model_route", None)
    decision = build_executor_modality_decision(
        input_representation=handoff.get("input_representation", "text_only"),
        snapshot=snapshot,
        transformation=handoff.get("executor_modality_decision", {}).get("transformation")
        if isinstance(handoff.get("executor_modality_decision"), Mapping)
        else None,
    )
    handoff["executor_modality_decision"] = decision
    if decision["verdict"] != "dispatch":
        return {
            "unit_id": retarget_id,
            "owner": new_owner,
            "status": str(decision["verdict"]),
            "reason": _modality_refusal_detail(decision),
            "retargeted_from": {"unit_id": unit_id, "owner": failed_owner},
        }
    retargeted = {
        **dict(unit),
        "unit_id": retarget_id,
        "run_ref": f"{unit.get('run_ref', unit_id)}-retarget-{new_owner}",
        "owner": new_owner,
        "branch_suggestion": f"agent/{retarget_id}",
        "handoff": handoff,
        "depends_on": [],
        "max_repair_attempts": 0,
    }
    retarget_kwargs = dict(unit_dispatch_kwargs)
    retarget_kwargs['ignore_limit_signal'] = False
    with _unit_lock(paths, retargeted) as busy:
        result = busy or _dispatch_unit(
            paths,
            retargeted,
            **retarget_kwargs,
            capability_precheck=(new_owner, snapshot, []),
        )
    result["retargeted_from"] = {"unit_id": unit_id, "owner": failed_owner}
    return result


def _hermes_recovery_dispatch(
    paths: OmhPaths,
    *,
    unit: Mapping[str, Any],
    repo_root: Path,
    timeout: int,
    routing: Mapping[str, Any],
    hermes_child: Callable[..., Mapping[str, Any]] | None,
    unit_dispatch_kwargs: Mapping[str, Any],
) -> dict[str, Any]:
    """Re-run one failed unit through the Hermes subagent lane, in its worktree.

    The child runs in the unit's OWN worktree or not at all: pointing it at the
    dispatch repo root would let a recovery attempt edit the operator's main
    checkout, which no unit of a fanout is ever allowed to do.

    The child has file tools and nothing else (`--toolsets file`), so it can
    neither run a check nor commit. It gets the edit-only prompt, and when it
    completes the dispatcher commits what it wrote on the unit branch, then
    runs the unit's declared checks on that commit as it does for a dispatched
    unit under `--run-verification`, both inside the unit's write fence (or
    unfenced only under `--allow-unconfined`). Whatever the failed attempt left
    in the worktree is committed on its own before the child starts, so each
    commit says where its changes came from, and a new file outside the
    unit's `file_scope` is never committed (`_commit_recovery_edits`). The
    attempt's `unit_state` is `verified` only when the child changed
    something, all of it was committed, and those checks ran on it and passed.
    """
    unit_id = str(unit.get("unit_id", ""))
    worktree = _worktree_path(repo_root, unit_id)
    if not worktree.is_dir():
        return {
            "unit_id": unit_id,
            "owner": "hermes",
            "status": "hermes_child_refused",
            "reason": (
                f"unit worktree {worktree} does not exist; the Hermes lane never runs against the "
                "dispatch repo root"
            ),
            "unit_state": UNIT_STATE_FAILED,
            "unit_state_reason": "worktree_missing",
        }
    fanout_id = str(unit_dispatch_kwargs["fanout_id"])
    goal_text = str(unit_dispatch_kwargs["goal_text"])
    runner = unit_dispatch_kwargs["runner"]
    run_verification = bool(unit_dispatch_kwargs["run_verification"])
    environment_policy = unit_dispatch_kwargs["environment_policy"]
    base_env = unit_dispatch_kwargs["base_env"]
    verification_environment = fanout_child_environment(
        os.environ if base_env is None else base_env,
        depth=int(unit_dispatch_kwargs["dispatch_depth"]),
        fanout_id=fanout_id,
        unit_id=unit_id,
        owner="hermes",
        purpose="verification",
        declaration=environment_policy,
    )
    # Both refusals below come before the child, as a dispatched unit's do
    # before its spawn: the commit and checks that settle the attempt could
    # not run afterwards, and edits nobody commits or checks are the state
    # this lane exists to leave behind.
    if run_verification and not verification_environment.ready:
        return {
            "unit_id": unit_id,
            "owner": "hermes",
            "status": "hermes_child_refused",
            "reason_code": "environment_not_ready",
            "reason": "required verification environment capabilities are missing or denied",
            "verification_environment_policy": verification_environment.receipt,
            "unit_state": UNIT_STATE_PERMISSION_BLOCKED,
            "unit_state_reason": "environment_not_ready",
        }
    verification_argv: list[list[str]] = []
    for command in declared_verification_commands(unit) if run_verification else ():
        try:
            _overrides, check_argv = verification_command_argv(command)
        except FanoutContractError:
            continue
        verification_argv.append(check_argv)
    # A program name for the fence to resolve, not an argv: the commit below
    # spells its git subcommands as literals for the no-remote-mutation gate.
    git_program = "git"
    confinement = (
        prepare_fanout_filesystem_confinement(
            worktree, verification_environment.environment, ((git_program,), *verification_argv),
            unit_branch=str(unit.get("branch_suggestion", f"agent/{unit_id}")),
            repo_root=repo_root,
            allow_unconfined=bool(unit_dispatch_kwargs["allow_unconfined"]),
        )
        if runner is signal_safe_unit_runner
        else None
    )
    if (
        confinement is not None
        and confinement.receipt.get("enforced") is not True
        and not confinement.unconfined_allowed
    ):
        reason_code = str(confinement.receipt.get("reason_code") or "sandbox_command_not_fenced")
        return {
            "unit_id": unit_id,
            "owner": "hermes",
            "status": "hermes_child_refused",
            "reason_code": "filesystem_confinement_unavailable",
            "reason": (
                f"no filesystem write fence could be proven for this unit ({reason_code}), so the "
                "dispatcher could not commit or check the recovery; pass --allow-unconfined to run it "
                "with the operator's full write access"
            ),
            "filesystem_confinement": confinement.receipt,
            "unit_state": UNIT_STATE_PERMISSION_BLOCKED,
            "unit_state_reason": "filesystem_confinement_unavailable",
        }
    # Whatever the failed attempt left is committed on its own before the
    # child starts. The recovery commit then holds the child's edits and
    # nothing else, and a child that changed nothing is seen to have changed
    # nothing rather than credited with the failed attempt's leftovers. A new
    # file outside the unit's declared scope is never committed: the lane
    # refuses before the child and names it, since it may be a secret or a
    # build artifact the failed attempt wrote.
    git_runner = _fenced_dispatcher_runner(runner, confinement, worktree)
    branch = str(unit.get("branch_suggestion", f"agent/{unit_id}"))
    boundary = unit.get("boundary") if isinstance(unit.get("boundary"), Mapping) else {}
    file_scope = tuple(str(path) for path in boundary.get("file_scope", []) or [] if str(path).strip())
    pre_existing = _commit_recovery_edits(
        git_runner, worktree, branch,
        f"Work left in fanout unit {unit_id} by its failed {unit.get('owner', '')} attempt",
        file_scope, refuse_out_of_scope=True,
    )
    if pre_existing["status"] == "refused":
        return {
            "unit_id": unit_id,
            "owner": "hermes",
            "status": "hermes_child_refused",
            "reason_code": "untracked_leftovers",
            "reason": (
                "the failed attempt left new files outside the unit's file scope; they were not committed "
                "and the Hermes child was not started, so inspect the paths named in pre_existing_commit"
            ),
            "pre_existing_commit": pre_existing,
            "unit_state": UNIT_STATE_FAILED,
            "unit_state_reason": "untracked_leftovers",
        }
    if pre_existing["status"] == "failed":
        return {
            "unit_id": unit_id,
            "owner": "hermes",
            "status": "hermes_child_refused",
            "reason_code": "worktree_not_committable",
            "reason": (
                f"the work the failed attempt left could not be committed apart from the recovery "
                f"({pre_existing['reason']}), so the Hermes child was not started"
            ),
            "pre_existing_commit": pre_existing,
            "unit_state": UNIT_STATE_FAILED,
            "unit_state_reason": "commit_failed",
        }
    dispatcher = hermes_child if hermes_child is not None else dispatch_unit_via_hermes_child
    run_ref = str(unit.get("run_ref", unit_id))
    binding = AdmissionBinding('hermes', fanout_id, unit_id, run_ref, 1,
                               str(unit_dispatch_kwargs['base_sha']), str(worktree),
                               str(unit_dispatch_kwargs['invocation_id']), str(uuid4()))
    launch = (unit_dispatch_kwargs['launch_gate'] or OwnerLaunchGate()).context(binding).launch
    # The recovery variant: no sidecar contract and no discovery, because the
    # Hermes child lane collects neither, and edit-only.
    assembled = assemble_unit_prompt(unit, goal_text, route=recorded_model_route(unit), omit=EDIT_ONLY_OMITTED_BLOCKS)
    try:
        attempt = dispatcher(
            prompt=assembled.text,
            routing=routing,
            parent_run_id=run_ref,
            run_id=f"{run_ref}-hermes-recovery",
            cwd=worktree,
            timeout_seconds=float(timeout),
            **({'launch': launch} if hermes_child is None or getattr(hermes_child, 'accepts_launch', False) else {}),
        )
    except CapacityBlocked as exc:
        attempt = {'status': 'not_started_capacity_blocked',
                   'capacity': capacity_fields(binding, exc.trip, status='not_started_capacity_blocked', process_started=False)}
    record = {
        "unit_id": unit_id,
        "owner": "hermes",
        "worktree_path": str(worktree),
        "consent": HERMES_LANE_CONSENT,
        "unit_prompt": _unit_prompt_record(assembled),
        # Where the dispatcher's own commits and checks run, not the child.
        "filesystem_confinement": confinement_receipt(confinement, worktree),
        "pre_existing_commit": pre_existing,
        **dict(attempt),
    }
    if record.get("status") != "completed":
        record.update(unit_state=UNIT_STATE_FAILED, unit_state_reason="process_not_completed")
        return record
    # Commit first: nothing but ignored files was uncommitted when the child
    # started, so the commit holds the child's edits, and the checks run on a
    # committed revision -- the order a dispatched unit's executor and
    # dispatcher already keep. Checks run before the commit would have their
    # own output swept into it.
    commit = _commit_recovery_edits(
        git_runner, worktree, branch, f"Hermes recovery of fanout unit {unit_id}", file_scope,
    )
    record["recovery_commit"] = commit
    if commit["status"] == "failed":
        record.update(unit_state=UNIT_STATE_FAILED, unit_state_reason="commit_failed")
        return record
    if commit["left_uncommitted"]:
        # The child wrote new files outside the unit's scope, and they stay
        # out of the commit. The checks would run on a worktree that still
        # holds them, so a pass could not speak for the commit: no checks,
        # and the names are on the record for the operator.
        record.update(unit_state=UNIT_STATE_FAILED, unit_state_reason="out_of_scope_files")
        return record
    if commit["status"] == "nothing_to_commit":
        # The child exited 0 and changed nothing (a model that declined exits
        # 0 too). The unit's checks would only re-check the work the failed
        # attempt left, so they are not run and nothing is verified.
        record.update(unit_state=UNIT_STATE_FAILED, unit_state_reason="no_changes")
        return record
    verification: dict[str, Any] = {}
    if run_verification:
        # The checks' journal events go under the recovery's own run, the
        # child's `run_id`: the journal admits a verification only after an
        # observed executor result on the same run, and an observed result on
        # the unit's own run would make every later dispatch skip the unit as
        # already completed. `worker_ref` stays the unit's, since the child
        # worked in the unit's own worktree and branch.
        recovery_run_ref = f"{run_ref}-hermes-recovery"
        _ensure_unit_run(paths, {"unit_id": unit_id, "run_ref": recovery_run_ref}, "hermes")
        for event, summary in (
            ("worker_dispatch", f"Hermes recovery of unit {unit_id}, after its {unit.get('owner', '')} dispatch failed"),
            ("worker_result", f"Hermes recovery child completed; dispatcher committed {commit['head_sha']}"),
        ):
            append_journal_observation(paths, {
                "target_type": "run", "target_id": recovery_run_ref, "run_id": recovery_run_ref,
                "event": event, "status": "observed", "summary": summary, "evidence_refs": [],
                "worker_ref": unit_id, "worktree_ref": str(worktree), "runtime_profile": "hermes",
            })
        verification = _run_unit_verification(
            paths,
            unit,
            run_ref=recovery_run_ref,
            unit_id=unit_id,
            worktree=worktree,
            owner="hermes",
            runner=runner,
            child_env=verification_environment.environment,
            fanout_id=fanout_id,
            wave_width=int(unit_dispatch_kwargs["verification_wave_width"]),
            execution_gate=unit_dispatch_kwargs["verification_execution_gate"],
            confinement=confinement,
            environment_policy=environment_policy,
            known_secrets=(goal_text, assembled.text, *tuple(
                value for key, value in verification_environment.environment.items()
                if any(marker in key.upper() for marker in ('TOKEN', 'SECRET', 'PASSWORD', 'API_KEY'))
            )[:126]),
        )
    record.update(verification)
    outcome = verification.get("verification_status")
    unit_state, unit_state_reason = _verification_unit_state(outcome, outcome == "passed")
    record.update(unit_state=unit_state, unit_state_reason=unit_state_reason)
    return record


def _commit_recovery_edits(
    runner: Callable[..., Any],
    worktree: Path,
    branch: str,
    message: str,
    file_scope: Sequence[str],
    *,
    refuse_out_of_scope: bool = False,
) -> dict[str, Any]:
    """Commit the unit worktree's changes on the unit's own branch; never raises.

    What is committed: every modification or deletion of a tracked file, and
    each new file inside the unit's declared `file_scope`. A new file outside
    it -- untracked and not ignored, or in the index but never committed,
    intent-to-add included -- is named in `left_uncommitted`; with `refuse_out_of_scope` the call then changes
    nothing and returns `status` `refused`. That mode is the checkpoint before
    the child, the only point where the failed attempt's staged files can
    exist, so a staged file is never committed past this rule. No scope means
    no new file is committed.

    `status` is `committed`, `nothing_to_commit`, `refused`, or `failed`.
    `paths` names every committed path and `left_uncommitted` every new file
    left out, by name only. A failure names its `step` (`branch`, `status`,
    `add`, `commit`, or `head`) and git's `exit_code` (None when the command
    could not run), never git's output: a hook's message can carry anything.
    A worktree whose HEAD is not the unit branch fails at `branch` before
    anything is staged, so the commit cannot land on another branch.
    """
    # Bytes in, decoded with `surrogateescape`: a file name that is not UTF-8
    # then round-trips to the same bytes for `lexists` and `git add`, where
    # `replace` would turn it into a name no file has.
    def git(argv: list[str]) -> tuple[int | None, str]:
        try:
            completed = runner(argv, cwd=str(worktree), capture_output=True, timeout=60)
            code = int(getattr(completed, "returncode", 1))
            stdout = getattr(completed, "stdout", b"") or b""
        except (OSError, subprocess.SubprocessError, ValueError, TypeError):
            return None, ""
        return code, stdout if isinstance(stdout, str) else stdout.decode("utf-8", "surrogateescape")

    def failed(step: str, code: int | None, reason: str) -> dict[str, Any]:
        return {"status": "failed", "step": step, "exit_code": code, "reason": reason}

    def names(output: str) -> list[str]:
        return sorted({name for name in output.split("\0") if name})

    def shown(paths: Sequence[str]) -> list[str]:
        # What a record carries: such a name's undecodable bytes read U+FFFD,
        # so no record holds a lone surrogate.
        return [path.encode("utf-8", "surrogateescape").decode("utf-8", "replace") for path in paths]

    code, head_ref = git(["git", "symbolic-ref", "-q", "HEAD"])
    if code != 0 or head_ref.strip() != f"refs/heads/{branch}":
        return failed("branch", code, f"the unit worktree does not have its branch {branch} checked out")
    code, untracked = git(["git", "ls-files", "--others", "--exclude-standard", "-z"])
    if code != 0:
        return failed("status", code, "git could not list the unit worktree's new files")
    # New in the index but not in HEAD, intent-to-add entries included: the
    # dispatcher's own probe of a failed unit marks every new file that way
    # (`git add -N -- .`), which hides it from `--others` and would let
    # `add -u` below stage it. `--no-renames`, which also turns off copy
    # detection and outranks `diff.renames`: a `git mv seed.txt .env` would
    # otherwise list as a rename, never as an addition, and `add -u` would
    # stage the new path's content.
    staged_code, staged_new = git(
        ["git", "diff", "--cached", "--no-renames", "--ita-visible-in-index", "--name-only", "--diff-filter=A", "-z"]
    )
    if staged_code != 0:
        return failed("status", staged_code, "git could not list the unit worktree's staged files")
    scope = [entry.strip().rstrip("/") for entry in file_scope if entry.strip().rstrip("/")]
    candidates = names(untracked) + names(staged_new)
    inside = sorted({path for path in candidates if any(path == entry or path.startswith(entry + "/") for entry in scope)})
    outside = sorted(set(candidates) - set(inside))
    if refuse_out_of_scope and outside:
        return {"status": "refused", "paths": [], "left_uncommitted": shown(outside)}
    code, _ = git(["git", "add", "-u"])
    if code != 0:
        return failed("add", code, "git could not stage the unit worktree's tracked changes")
    # A file staged and then deleted is no longer on disk; literal pathspecs,
    # so a name holding `*` or `:(` stages that one file.
    inside = [path for path in inside if os.path.lexists(worktree / path)]
    if inside:
        code, _ = git(["git", "--literal-pathspecs", "add", "--", *inside])
        if code != 0:
            return failed("add", code, "git could not stage the new files inside the unit's scope")
    # Both sides of a move are named, the same way the addition was found.
    code, staged = git(["git", "diff", "--cached", "--no-renames", "--name-only", "-z"])
    if code != 0:
        return failed("status", code, "git could not list what was staged")
    committed = names(staged)
    if committed:
        code, _ = git(["git", "commit", "-q", "-m", message])
        if code != 0:
            return {**failed("commit", code, "git commit did not complete in the unit worktree"),
                    "left_uncommitted": shown(outside)}
    code, head = git(["git", "rev-parse", "HEAD"])
    if code != 0 or not re.fullmatch(r"[0-9a-f]{40}", head.strip()):
        return failed("head", code, "git could not read the unit branch's commit")
    return {
        "status": "committed" if committed else "nothing_to_commit",
        "head_sha": head.strip(),
        "paths": shown(committed),
        "left_uncommitted": shown(outside),
    }


def _remote_pr_lane_refusal(
    executor_entries: Mapping[str, ExecutorSpec],
    contract: Mapping[str, Any],
    units: Mapping[str, Mapping[str, Any]],
    order: Sequence[str],
    selected: Collection[str],
    *,
    allow_remote_pr: bool,
    dry_run: bool,
    base_sha: str,
) -> dict[str, Any] | None:
    """The refusal for a selected batch that asked for the remote PR lane.

    The lane is not implemented: importing a PR head needs a dispatcher network
    `git fetch`, and INVARIANT 3 has no approved exception for one. So a unit
    whose owner entry declares `remote_pr`, and any invocation that passed
    `--allow-remote-pr`, is refused here -- before discovery, readiness, a
    worktree or a child -- with the closed reason the module names. Local lanes
    are untouched: `None` means every selected unit runs exactly as before.

    The registry is read at most once and only when it can matter: a batch of
    built-ins with no flag cannot opt in, so an ordinary dispatch reads no
    operator config at all. Reading it spawns and probes nothing.
    """
    from .fanout_remote_pr import plan_remote_pr_dispatch

    selected_ids = [unit_id for unit_id in order if unit_id in selected]
    owners = {
        unit_id: str(units[unit_id].get("owner") or "choose")
        for unit_id in selected_ids
    }
    declared = {unit_id: bool(owner in executor_entries and executor_entries[owner].remote_pr)
                for unit_id, owner in owners.items()}
    refusal = plan_remote_pr_dispatch(
        entry_remote_pr_by_unit=declared, allow_remote_pr=allow_remote_pr
    )
    if refusal is None:
        return None
    return _remote_pr_refusal_summary(
        contract, refusal=refusal, dry_run=dry_run, base_sha=base_sha
    )


def _remote_pr_refusal_summary(
    contract: Mapping[str, Any],
    *,
    refusal: Any,
    dry_run: bool,
    base_sha: str,
) -> dict[str, Any]:
    """A refused dispatch summary: the same shape, an empty `units` list.

    Shaped like `_depth_refusal_summary` so a wrapper parses one schema either
    way, with the closed `refusal_reason` and the unit ids that asked. Never
    persisted for the same reason: nothing ran, and a blank summary would erase
    the parent run's observed telemetry.
    """
    return {
        **_refused_dispatch_summary(contract, dry_run, base_sha, refusal.reason,
                                   "dispatch refused: the opt-in remote PR lane is not implemented "
                                   "pending a policy decision, so no cloud executor was launched and "
                                   "no unit ran locally in its place"),
        "remote_pr": {
            "allow_remote_pr": bool(refusal.allow_remote_pr),
            "declared_unit_ids": list(refusal.remote_pr_declared_unit_ids),
            "refused_unit_ids": list(refusal.refused_unit_ids),
            "claim_boundary": refusal.claim_boundary,
        },
    }


def _refused_dispatch_summary(contract: Mapping[str, Any], dry_run: bool, base_sha: str,
                             code: str, reason: str) -> dict[str, Any]:
    return {
        "schema_version": FANOUT_DISPATCH_SCHEMA_VERSION,
        "fanout_id": contract.get("fanout_id", ""),
        "dry_run": dry_run,
        "observed_at": utc_now(),
        "merge_order": [],
        "units": [],
        "integration_ready_units": [],
        "recovery_available_units": [],
        "auto_merge": False,
        "refused": True,
        "refusal_reason": code,
        "reason": reason,
        "base_sha": base_sha,
        "claim_boundary": f"{DISPATCH_CLAIM_BOUNDARY} {FANOUT_CLAIM_BOUNDARY}",
    }


def _depth_refusal_summary(
    contract: Mapping[str, Any],
    *,
    dry_run: bool,
    base_sha: str,
    depth: int,
    max_depth: int,
    lineage: str,
) -> dict[str, Any]:
    """The refusal a too-deeply-nested dispatch returns instead of spawning.

    Shaped as a dispatch summary so a wrapper parses one schema either way,
    with an empty `units` list because nothing ran and a machine-readable
    `refusal_reason` so the refusal is a code, not prose to grep. Never
    persisted: no unit was dispatched, and overwriting the stored summary
    would erase the parent run's observed telemetry with a blank.
    """
    return {
        "schema_version": FANOUT_DISPATCH_SCHEMA_VERSION,
        "fanout_id": contract.get("fanout_id", ""),
        "dry_run": dry_run,
        "observed_at": utc_now(),
        "merge_order": [],
        "units": [],
        "integration_ready_units": [],
        "recovery_available_units": [],
        "auto_merge": False,
        "refused": True,
        "refusal_reason": FANOUT_DEPTH_REFUSAL_REASON,
        "spawn_guard": {
            "depth": depth,
            "max_depth": max_depth,
            "lineage": lineage,
            "claim_boundary": FANOUT_SPAWN_GUARD_CLAIM_BOUNDARY,
        },
        "reason": (
            f"dispatch refused at depth {depth} (max_depth {max_depth}): a dispatched agent CLI "
            "must not start another fanout dispatch; run this contract from the operator's own shell"
        ),
        "base_sha": base_sha,
        "claim_boundary": f"{DISPATCH_CLAIM_BOUNDARY} {FANOUT_CLAIM_BOUNDARY}",
    }


def _with_carried_recovery(
    units: list[dict[str, Any]],
    merged_units: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """This run's entries, plus the recovery a unit that did not re-run still has."""
    merged_by_id = {str(entry.get("unit_id", "")): entry for entry in merged_units if isinstance(entry, Mapping)}
    carried: list[dict[str, Any]] = []
    for entry in units:
        merged = merged_by_id.get(str(entry.get("unit_id", "")))
        if isinstance(merged, Mapping):
            entry = {**entry, "integration_ready": merged["integration_ready"]}
        if isinstance(merged, Mapping) and entry.get('status') in _DISPATCH_SKIP_STATUSES:
            read = read_session_receipt(merged.get('executor_session')).receipt
            if read is not None and all(entry.get(key) == merged.get(key) for key in ('unit_id', 'run_ref', 'owner')):
                fields = bound_session_fields(merged, fanout_id=read.binding.fanout_id,
                    unit_id=str(entry['unit_id']), run_ref=str(entry['run_ref']))
                if fields:
                    entry = {**entry, 'attempt_id': read.binding.attempt_id, **fields}
        if "recovery" not in entry and isinstance(merged, Mapping) and isinstance(merged.get("recovery"), Mapping):
            carried.append({**entry, "recovery": dict(merged["recovery"])})
        else:
            carried.append(entry)
    return carried


def _cancellation_rollup(units: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Which units this cancelled batch stopped, never started, or lost track of.

    Metadata only: unit ids and the closed status words above, never output,
    prompts, or signal detail. `operator_initiated_cancel` is deliberately
    false-by-construction wording rather than a field: OMH RECORDS an observed
    cancellation, and the only cancellation it performs is of the process groups
    its own dispatcher spawned.
    """
    by_status: dict[str, list[str]] = {status: [] for status in sorted(CANCELLED_UNIT_STATUSES)}
    for entry in units:
        if not isinstance(entry, Mapping):
            continue
        status = str(entry.get("status", ""))
        if status in by_status:
            by_status[status].append(str(entry.get("unit_id", "")))
    return {
        "cancelled": by_status[UNIT_STATUS_CANCELLED],
        "outcome_unknown": by_status[UNIT_STATUS_CANCELLED_OUTCOME_UNKNOWN],
        "never_started": by_status[UNIT_STATUS_NOT_STARTED_CANCELLED],
        "blocked_by_cancelled_dependency": by_status[UNIT_STATUS_BLOCKED_BY_CANCELLED_DEPENDENCY],
        "claim_boundary": (
            "A cancellation rollup records the terminal state each unit reached when this dispatch was "
            "stopped. OMH terminates only the process groups its own dispatcher spawned; it is not a "
            "claim that any external executor was cancelled, and it is not execution, verification, "
            "review, CI, merge-readiness, or merge evidence."
        ),
    }


def _recovery_available(units: Sequence[Mapping[str, Any]]) -> list[str]:
    return [
        str(entry.get("unit_id"))
        for entry in units
        if isinstance(entry, Mapping)
        and isinstance(entry.get("recovery"), Mapping)
        and entry["recovery"].get("outcome") == "recovery_available"
    ]


_DISPATCH_SKIP_STATUSES = frozenset({"already_completed", "not_selected", REPAIR_IN_FLIGHT_STATUS})


def _merged_dispatch_summary(previous_units: Mapping[str, dict[str, Any]], summary: dict[str, Any]) -> dict[str, Any]:
    merged_units = []
    for entry in summary.get("units", []):
        if not isinstance(entry, dict):
            continue
        unit_id = str(entry.get("unit_id", ""))
        earlier = previous_units.get(unit_id)
        if earlier is not None and (entry.get("status") in _DISPATCH_SKIP_STATUSES or (
                never_started(entry) and not entry.get("worktree_created") and not never_started(earlier))):
            # Only an attempt replaces an attempt: a skip, or a refusal before the process, says nothing about the
            # earlier one. A provider limit that hit after this run built the unit's worktree anew does replace it.
            preserved = dict(earlier)
            receipt = read_session_receipt(preserved.get('executor_session')).receipt
            if receipt is not None and (
                receipt.binding.contract_digest != summary.get('contract_digest')
                or receipt.binding.fanout_id != summary.get('fanout_id')
                or receipt.binding.base_sha != summary.get('base_sha')
                or any(earlier.get(key) != entry.get(key) for key in ('unit_id', 'run_ref', 'owner'))
            ):
                preserved.pop('executor_session', None)
                preserved.pop('session_recovery_snapshot', None)
            merged_units.append(preserved)
        else:
            merged_units.append(entry)
    _apply_integration_readiness(merged_units)
    merged = dict(summary)
    merged["units"] = merged_units
    merged["integration_ready_units"] = [
        str(entry.get("unit_id"))
        for entry in merged_units
        if isinstance(entry, dict) and entry.get("integration_ready")
    ]
    # Recomputed for the same reason integration_ready_units is: the current run's
    # rollup only names units it dispatched, so carrying it through unchanged
    # would erase an earlier run's salvageable unit from the one field an
    # operator reads first — while that unit's own `recovery` record, merged
    # just above, still says otherwise.
    merged["recovery_available_units"] = _recovery_available(merged_units)
    return merged


def _config_fingerprint_note(
    paths: OmhPaths, model_route: Mapping[str, Any] | None
) -> dict[str, object] | None:
    """Prepare-vs-dispatch skew note for config-sourced route fingerprints.

    `identities.json` and `category-maestro.json` fingerprints carry a
    `source` key naming their file. Re-reading that file here produces the
    only digest the frozen value can honestly be compared against — the
    local-inventory digest `catalog_fingerprint_note` uses is a different
    basis and would report permanent false skew. Same advisory shape, plus
    the `source` field so the reader knows which document drifted; absent or
    validates-to-nothing reads compare as "no current basis" (`match` False).
    """
    if not isinstance(model_route, Mapping):
        return None
    fingerprint = model_route.get("catalog_fingerprint")
    if not isinstance(fingerprint, Mapping):
        return None
    source = str(fingerprint.get("source", "") or "")
    if not source:
        return None
    frozen = str(fingerprint.get("digest", "") or "")
    current = ""
    if source == "identities.json":
        from .identity_profiles import read_identity_profiles_config

        config = read_identity_profiles_config(paths.omh_home)
    elif source == "category-maestro.json":
        from .category_maestro import read_category_maestro_config

        config = read_category_maestro_config(paths.omh_home)
    else:
        config = None
    if isinstance(config, Mapping):
        live = config.get("fingerprint")
        if isinstance(live, Mapping):
            current = str(live.get("digest", "") or "")
    return {
        "source": source,
        "frozen_digest": frozen,
        "current_digest": current,
        "match": bool(frozen) and bool(current) and frozen == current,
    }


def _current_catalog_digest(units: Iterable[Mapping[str, Any]]) -> str:
    """Observe the current local-catalog digest once per dispatch, and only
    when some unit's frozen route actually carries a local-inventory
    fingerprint — contracts routed purely from built-in catalogs never
    trigger the read, and a fingerprint naming another source
    (`identities.json`, `category-maestro.json`) compares against that
    file's own re-read, not this one."""
    for unit in units:
        route = recorded_model_route(unit)
        fingerprint = route.get("catalog_fingerprint") if isinstance(route, Mapping) else None
        if isinstance(fingerprint, Mapping) and fingerprint.get("source") is None:
            break
    else:
        return ""
    from .model_inventory import inventory_model_catalog, local_model_inventory

    catalog = inventory_model_catalog(local_model_inventory())
    if not isinstance(catalog, Mapping):
        return ""
    fingerprint = catalog.get("fingerprint")
    return str(fingerprint.get("digest", "") or "") if isinstance(fingerprint, Mapping) else ""


# Telemetry keys copied onto a dispatch result. `parse_unit_telemetry` also
# returns schema/owner/parsed/source, which describe the READING rather than the
# unit, and would be noise on every row of the summary.
_TELEMETRY_RESULT_KEYS: tuple[str, ...] = (
    "tokens_total",
    "tokens_billable",
    "tokens_billable_source",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "reasoning_tokens",
    "cost_usd",
    "session_ref",
)


def _write_inflight(paths: OmhPaths, fanout_id: str, unit_id: str, fields: dict[str, str]) -> None:
    """Best-effort marker write. Observability must never fail a dispatch."""
    if not fanout_id:
        return
    try:
        write_inflight_marker(paths, fanout_id, unit_id, fields)
    except (InflightMarkerError, OSError):
        return


class _UnitProgressObserver:
    """Turns the mid-run stdout snapshots into a verdict on the unit's WORK.

    The snapshots `_communicate_with_output_polls` already takes were used
    only for token telemetry, so every surface downstream could say a process
    existed and none could say whether the work was moving -- the exact gap
    the 2026-09-11 incident fell into (36 minutes of new output that was the
    same git workaround again, read as progress because the PID was alive).
    This holds the previous evidence, assesses each snapshot against it, and
    writes the answer onto the in-flight marker so another session reads the
    state rather than inferring one from a file's existence.

    Best-effort throughout, like every other marker write on this path:
    observability must never fail a dispatch.
    """

    def __init__(self, paths: OmhPaths, fanout_id: str, unit_id: str, fields: dict[str, str]) -> None:
        self._paths = paths
        self._fanout_id = fanout_id
        self._unit_id = unit_id
        # The SAME dict the dispatch keeps its marker fields in, so a pid
        # recorded after the spawn is carried by every later progress write
        # instead of being erased by one.
        self._fields = fields
        self._evidence: dict[str, Any] = empty_progress_evidence(now=time.monotonic())
        # Wall-clock twin of the evidence's monotonic `last_new_output_at`,
        # restamped only when that reading moves. A reader in another process
        # can subtract this from its own clock; it can do nothing at all with
        # a monotonic value from a process it never ran.
        self._last_new_output_stamp = utc_now()

    def observe(self, stdout_snapshot: str) -> None:
        self._assess(stdout_snapshot, result_record_present=False)
        self._fields.update(
            _inflight_progress_fields(self._evidence, last_new_output_at=self._last_new_output_stamp)
        )
        _write_inflight(self._paths, self._fanout_id, self._unit_id, self._fields)

    def finalize(self, stdout_text: str, *, result_record_present: bool) -> dict[str, Any]:
        """One last assessment after exit, with the result record's answer in.

        Still non-terminal: `failed` and `verified` are the caller's to assign
        from the evidence ladder, not this module's to guess from stdout.
        """
        self._assess(stdout_text, result_record_present=result_record_present)
        return self._evidence

    def _assess(self, stdout_text: str, *, result_record_present: bool) -> None:
        previous_new_output_at = self._evidence.get("last_new_output_at")
        try:
            self._evidence = assess_progress(
                self._evidence,
                stdout_text,
                now=time.monotonic(),
                result_record_present=result_record_present,
            )
        except (TypeError, ValueError, re.error):
            # A malformed snapshot must not cost the dispatch its run; the
            # previous evidence stands and the next snapshot tries again.
            return
        if self._evidence.get("last_new_output_at") != previous_new_output_at:
            self._last_new_output_stamp = utc_now()


def _inflight_progress_fields(evidence: Mapping[str, Any], *, last_new_output_at: str) -> dict[str, str]:
    """Progress evidence as the marker's flat, scalar, string-only fields."""
    markers = evidence.get("phase_markers")
    return {
        "unit_state": str(evidence.get("state", "") or ""),
        "state_reason": str(evidence.get("reason", "") or ""),
        "last_new_output_at": last_new_output_at,
        "stalled_for_seconds": str(stalled_for_seconds(evidence)),
        "repeat_count": str(evidence.get("repeat_count", 0) or 0),
        "phase_markers": ",".join(str(marker) for marker in markers) if isinstance(markers, list) else "",
    }


def _clear_inflight(paths: OmhPaths, fanout_id: str, unit_id: str) -> None:
    """Runs inside `finally`, so it must never mask the dispatch exception."""
    if not fanout_id:
        return
    try:
        clear_inflight_marker(paths, fanout_id, unit_id)
    except (InflightMarkerError, OSError):
        return


def _recovery_inflight(paths: OmhPaths, fanout_id: str) -> list[dict[str, Any]]:
    """Markers for one fanout, for the recovery plan's live-worker rule.

    `read_inflight_markers` already never raises and skips what it cannot
    parse, so the empty list here means only "no marker was listed" — which the
    plan reads as "no live worker was observed", never as "the scope is free".
    """
    if not fanout_id:
        return []
    return read_inflight_markers(paths, fanout_id=fanout_id)


DISPATCH_MODEL_PREFERENCE_SCHEMA_VERSION = "omh_dispatch_model_preferences/v1"

# Owners that spawn a headless coding CLI directly accept a `--model` string
# (see DISPATCH_MODEL_OPTION_TEMPLATES); this is the operator preference read
# when a unit's prepared handoff carries no routed model at all -- it never
# overrides a frozen route, only fills the gap when there is none. No profile
# ships a default here: a model the account is not entitled to is an observed
# exit failure with no fallback walk, and a user who never opted into a
# specific model choice should not be defaulted into that failure. The unset
# entry -- meaning the spawned CLI's own default -- is therefore the honest
# out-of-the-box behavior for every profile, including claude-code.
# `docs/FANOUT.md` documents "opus" as the recommended claude-code value for
# an operator who wants the strongest tier and knows their account carries
# it (this codebase's own model-family alias set, `_CLAUDE_TIER_ALIASES` in
# `src/coding/model_routing.py`, recognizes "opus" as a claude-family model
# id; whether `claude --help` itself documents "opus" as a `--model` alias on
# a given install is unverified here). One operator's own preference for it
# (2026-08 directive: "use fable-5 opus wherever reasonably possible") is set
# the same way, in that operator's own `dispatch-models.json`, not as a
# package-wide default. Codex ships no default either: this repo has no
# local `codex` CLI to confirm its `--model` value space against. An
# operator sets either profile in `dispatch-models.json`; an explicit empty
# string clears an entry back to unset.
_SHIPPED_DISPATCH_MODEL_DEFAULTS: dict[str, str] = {}


def dispatch_model_preferences_path(omh_home: Path) -> Path:
    return Path(omh_home) / "routing" / "dispatch-models.json"


def _dispatch_model_preference(paths: OmhPaths, owner: str) -> str:
    """The operator's preferred `--model` value for `owner`, or "" for the CLI default.

    Never raises: a missing, unreadable, or malformed document reads the same
    as an absent one, and the shipped default still applies -- a broken
    preference file must not block a dispatch or silently downgrade the
    model choice below the shipped default.
    """
    document, _error = read_json_object_result(dispatch_model_preferences_path(paths.omh_home))
    if isinstance(document, dict) and document.get("schema_version") == DISPATCH_MODEL_PREFERENCE_SCHEMA_VERSION:
        profiles = document.get("profiles")
        if isinstance(profiles, dict) and owner in profiles:
            value = profiles.get(owner)
            return value.strip() if isinstance(value, str) else ""
    return _SHIPPED_DISPATCH_MODEL_DEFAULTS.get(owner, "")


# `source` on the progress binding this lane opens. The HUD reader keys off
# this exact string (`_hud_subagent_summary` in runtime_reader.py) to label a
# row `(<executor>/maestro)` instead of rendering it like a Hermes-native
# delegate_task child -- `omh coding fanout dispatch` spawning an external CLI
# directly IS the Maestro lane (CONTEXT.md "Maestro" / "Fanout dispatch").
_FANOUT_PROGRESS_SOURCE = "fanout_dispatch"


def _open_fanout_progress_binding(
    paths: OmhPaths,
    *,
    run_ref: str,
    owner: str,
    worktree: Path,
    started_at: str,
    routed_model: str,
    routed_effort: str,
    title: str,
    external: bool = False,
) -> dict[str, Any] | None:
    """Best-effort: open and report the initial live row for one dispatched unit.

    Returns None when the owner has no progress lane (never raises) so the
    caller's later pid/close calls become no-ops rather than every dispatch
    growing a try/except of its own -- observability must never fail a
    dispatch, the same rule `_write_inflight` already holds for markers.

    `external` maps a user-declared executor to its tagged progress dialect
    (`external.<id>`, design §2). The tag is written by the dispatcher only;
    a history reader accepts the tagged grammar without loading executable
    config, and no external owner is given a native usage decoder.
    """
    try:
        profile = normalize_executor_profile(
            f"external.{owner}" if external else owner
        )
    except ExecutorProgressError:
        return None
    try:
        binding = build_progress_binding(
            target_type="run",
            target_id=run_ref,
            executor_profile=profile,
            now=started_at,
            worktree=str(worktree),
            source=_FANOUT_PROGRESS_SOURCE,
            # The default 120s repeat interval would suppress the mid-run
            # token updates `_live_unit_telemetry_reporter` posts (same event
            # type each time) down to two-minute granularity on the HUD row.
            # A unit binding is short-lived and its reporter only writes when
            # the count moved, so the journal cadence matches the reporter's
            # own throttle instead.
            minimum_repeat_interval_seconds=int(LIVE_UNIT_TELEMETRY_MIN_INTERVAL_SECONDS),
        )
        binding = write_progress_binding(paths, binding)
        signal = build_safe_progress_signal(
            executor_profile=profile,
            process_status="dispatched",
            routed_model=routed_model,
            routed_reasoning_effort=routed_effort,
            explicit_summary=title,
        )
        observation = observe_executor_progress(paths, binding, signal, observed_at=started_at)
        return observation["binding"]
    except (ExecutorProgressError, OSError):
        return None


def _record_fanout_progress_pid(
    paths: OmhPaths,
    binding: dict[str, Any] | None,
    pid: int,
) -> dict[str, Any] | None:
    if binding is None:
        return None
    try:
        updated = dict(binding)
        updated["process"] = {**binding.get("process", {}), "pid": pid}
        return write_progress_binding(paths, updated)
    except (ExecutorProgressError, OSError):
        return binding


def _close_fanout_progress_binding(
    paths: OmhPaths,
    binding: dict[str, Any] | None,
    *,
    exit_code: int,
    routed_model: str,
    routed_effort: str,
    title: str,
    owner: str,
    stdout_text: str,
    reported_telemetry: Mapping[str, object] | None = None,
) -> None:
    """Best-effort: report the unit's terminal state and close its row.

    A closed binding drops out of the HUD's active-executor projection on the
    very next read, which is what stops the row the moment the process ends —
    the same lifecycle every other executor-progress binding already has, not
    a bespoke lingering rule invented for this lane.

    Telemetry parsing lives INSIDE this guard rather than being handed in
    already-parsed: a caller evaluating `parse_unit_telemetry(...)` as an
    argument to this function runs it outside any try/except of its own --
    from inside a `finally`, that would propagate straight out and mask
    whatever the dispatch itself was doing, which is exactly the failure mode
    this whole binding lifecycle is "best-effort" to avoid.
    """
    if binding is None:
        return
    try:
        telemetry = (parse_unit_telemetry(owner, stdout_text) if reported_telemetry is None
                     else dict(reported_telemetry))
        cost_usd = telemetry.get("cost_usd")
        # A dispatcher-terminated unit closes its binding as cancelled, not as
        # failed. `_INTERRUPT_FLAG` is the host's own observation that it sent
        # the signal, which is the corroboration the progress lane requires
        # before it will accept a cancellation at all.
        if exit_code == 0:
            observed_process_status = "completed"
        elif _INTERRUPT_FLAG.is_set():
            observed_process_status = "cancelled"
        else:
            observed_process_status = "failed"
        signal = build_safe_progress_signal(
            executor_profile=str(binding.get("executor_profile", "")),
            process_status=observed_process_status,
            routed_model=routed_model,
            routed_reasoning_effort=routed_effort,
            explicit_summary=title,
            tokens_total=_reported_unit_tokens(telemetry),
            cost_usd=cost_usd if isinstance(cost_usd, (int, float)) and not isinstance(cost_usd, bool) else None,
        )
        observe_executor_progress(paths, binding, signal)
    except (ExecutorProgressError, OSError):
        return


def _consider_unit_retry(
    paths: OmhPaths,
    *,
    attempt: int,
    exit_code: int,
    output_tail: str,
    stderr_tail: str,
    sidecar_path: Path | None,
    worktree: Path,
    base_sha: str,
    runner: Callable[..., Any],
    max_retries: int,
    rng: Callable[[], float],
) -> dict[str, Any]:
    """Decide whether this failed attempt earns another one, and say why.

    The replay-safety half is measured, not assumed: the SAME recovery probe
    that reports what a failed unit left behind answers "has this unit produced
    an observed side effect", and it is called with an empty `fanout_id` so a
    mid-flight probe never persists an intermediate record over the real one
    written at the end. The probe only runs for a failure already classified as
    transient -- a terminal failure is not retried whatever the worktree holds,
    so measuring it would be work spent on an answer nobody reads.
    """
    # Derived once and passed to both calls: the retry verdict and the
    # persisted provider-limit evidence must never disagree about whether this
    # failure was limit-shaped.
    limit_label = _limit_shaped_label(output_tail, stderr_tail)
    classification = classify_unit_failure(
        exit_code=exit_code,
        output_tail=output_tail,
        stderr_tail=stderr_tail,
        limit_shaped=limit_label,
    )
    recovery: dict[str, Any] | None = None
    artifact_observed = False
    if classification["retryable"] and attempt <= max_retries:
        artifact_observed = sidecar_path is not None and sidecar_path.is_file()
        if not artifact_observed:
            recovery = _capture_unit_recovery(
                paths,
                fanout_id="",
                unit_id="",
                worktree=worktree,
                base_sha=base_sha,
                runner=runner,
            )
    return evaluate_unit_retry(
        attempt=attempt,
        exit_code=exit_code,
        output_tail=output_tail,
        stderr_tail=stderr_tail,
        limit_shaped=limit_label,
        recovery=recovery,
        artifact_observed=artifact_observed,
        max_retries=max_retries,
        rng=rng,
    )


def _reported_unit_tokens(telemetry: Mapping[str, Any]) -> int | None:
    """The one display count a unit's reported telemetry supports.

    `tokens_total` when the CLI itself stated a total (codex's cumulative
    `total_token_usage` carries one); otherwise the sum of the reported input
    and output counts — the same input+output convention the Hermes-native
    HUD rows already use, and aggregation of stated values in the
    `tokens_billable` sense, never an estimate. Claude's result object states
    input and output but no total, so without this fallback its rows carried
    no count at all. Absent counts stay absent: None, never zero.
    """
    total = telemetry.get("tokens_total")
    if isinstance(total, int) and not isinstance(total, bool):
        return total
    parts = (telemetry.get("input_tokens"), telemetry.get("output_tokens"))
    counts = [part for part in parts if isinstance(part, int) and not isinstance(part, bool)]
    return sum(counts) if counts else None


# Minimum spacing between mid-run telemetry parses of one unit's stdout.
# The runner snapshots every UNIT_OUTPUT_POLL_SECONDS; parsing (bounded but
# not free) and journal writes throttle further, and a write only happens
# when the reported count actually moved.
LIVE_UNIT_TELEMETRY_MIN_INTERVAL_SECONDS = 10.0


def _live_unit_telemetry_reporter(
    paths: OmhPaths,
    *,
    owner: str,
    routed_model: str,
    routed_effort: str,
    title: str,
    binding_ref: Callable[[], dict[str, Any] | None],
    binding_set: Callable[[dict[str, Any]], None],
) -> Callable[[str], None]:
    """Best-effort mid-run token reporting for a unit's HUD row.

    Before this seam existed, a Maestro-lane row showed no token count until
    the process exited — and the closed binding dropped the row on the next
    poll, so the count was never visible live at all ('maestro세션은 어캐
    tokens 측정함?'). The runner hands this hook the stdout captured so far;
    it parses the same `omh_unit_telemetry/v1` surface the terminal close
    already uses (codex's cumulative token events mid-run; claude reports
    usage only in its terminal result, so its live rows stay honestly blank)
    and reports the count as a `running` progress signal on the unit's
    binding. Reporting only — never execution or result evidence, and a
    failure here never disturbs the dispatch.
    """
    throttle: dict[str, Any] = {"next_at": 0.0, "count": None}

    def report(stdout_snapshot: str) -> None:
        binding = binding_ref()
        if binding is None or not stdout_snapshot:
            return
        now = time.monotonic()
        if now < throttle["next_at"]:
            return
        throttle["next_at"] = now + LIVE_UNIT_TELEMETRY_MIN_INTERVAL_SECONDS
        tokens = _reported_unit_tokens(parse_unit_telemetry(owner, stdout_snapshot))
        if tokens is None or tokens == throttle["count"]:
            return
        try:
            signal = build_safe_progress_signal(
                executor_profile=str(binding.get("executor_profile", "")),
                process_status="running",
                routed_model=routed_model,
                routed_reasoning_effort=routed_effort,
                explicit_summary=title,
                tokens_total=tokens,
            )
            observation = observe_executor_progress(paths, binding, signal)
        except (ExecutorProgressError, OSError):
            return
        throttle["count"] = tokens
        # Hand the caller the updated binding so the later pid/close calls
        # carry this observation's reporter state instead of a stale copy.
        updated = observation.get("binding")
        if isinstance(updated, dict):
            binding_set(updated)

    return report


def _record_capacity(paths: OmhPaths, unit: Mapping[str, object], capacity: Mapping[str, object]) -> None:
    owner, run_ref = str(capacity['owner']), str(capacity['run_ref'])
    _ensure_unit_run(paths, unit, owner)
    append_journal_observation(paths, {
        'target_type': 'run', 'target_id': run_ref, 'run_id': run_ref,
        'event': 'capacity_admission_observed', 'status': 'blocked',
        'worker_ref': str(unit['unit_id']), 'runtime_profile': owner,
        'attempt_id': str(capacity['attempt_id']), 'invocation_id': str(capacity['invocation_id']),
        'capacity': dict(capacity), 'summary': str(capacity['status'])})


def _capacity_entry(paths: OmhPaths, unit: Mapping[str, object], binding: AdmissionBinding,
                    trip: CapacityTrip, *, status: str = 'not_started_capacity_blocked',
                    worktree_created: bool = False, contract_digest: str = '',
                    confinement: FanoutFilesystemConfinement | None = None) -> dict[str, object]:
    capacity = capacity_fields(binding, trip, status=status, process_started=False)
    entry: dict[str, object] = {**_skipped(unit, status), 'attempt_id': binding.attempt_id,
             'invocation_id': binding.invocation_id, 'capacity': capacity,
             'planned_worktree_path': binding.worktree, 'worktree_created': worktree_created,
             'depends_on': unit.get('depends_on') or [],
             'capacity_lineage': _capacity_lineage(unit, binding, contract_digest, observed_created=worktree_created,
                                                   confinement=confinement)}
    if worktree_created:
        entry['worktree_path'] = binding.worktree
    _record_capacity(paths, unit, capacity)
    return entry


def _capacity_lineage(unit: Mapping[str, object], binding: AdmissionBinding, contract_digest: str,
                      *, observed_created: bool = True,
                      confinement: FanoutFilesystemConfinement | None = None) -> dict[str, object]:
    workspace = observe_session_workspace(binding.worktree, confinement=confinement) if observed_created else None
    return {'fanout_id': binding.fanout_id, 'unit_id': binding.unit_id, 'run_ref': binding.run_ref,
            'owner': binding.owner, 'base_sha': binding.base_sha, 'worktree_path': str(Path(binding.worktree).resolve()),
            'branch': str(unit.get('branch_suggestion', f'agent/{binding.unit_id}')),
            'contract_digest': contract_digest,
            'incarnation_id': workspace.incarnation.incarnation_id if workspace is not None else None}


def _journaled_unit_repair(paths: OmhPaths, unit: Mapping[str, Any]) -> dict[str, Any]:
    """The repair loop's state for one unit, read from its whole journal."""
    run_ref = str(unit.get("run_ref", ""))
    try:
        events = read_observation_events(paths, run_id=run_ref, limit=None)
    except (OSError, ValueError, KeyError):
        events = []
    return project_unit_repair(events, run_id=run_ref, max_repair_attempts=declared_max_repair_attempts(unit))


def _append_repair_verdict(
    paths: OmhPaths,
    unit: Mapping[str, Any],
    result: Mapping[str, Any],
    *,
    status: str,
    attempt: int,
    checks: Sequence[Mapping[str, Any]],
    stop_reason: str = "",
) -> None:
    unit_id = str(unit["unit_id"])
    run_ref = str(unit.get("run_ref", unit_id))
    append_journal_observation(paths, {
        "target_type": "run", "target_id": run_ref, "run_id": run_ref,
        "event": REPAIR_ATTEMPT_OBSERVED_EVENT, "status": status,
        "summary": (
            f"dispatcher observed unit {unit_id} after repair attempt {attempt}: "
            f"{len(checks)} repairable failing check(s)"
        ),
        "worker_ref": unit_id, "runtime_profile": str(result.get("owner", "")),
        "attempt_id": str(result.get("attempt_id", "") or ""),
        "repair_attempt": attempt, "repair_checks": journal_repair_checks(checks),
        **({"repair_stop_reason": stop_reason} if stop_reason else {}),
    })


def _record_repair_verdict(
    paths: OmhPaths,
    unit: Mapping[str, Any],
    result: Mapping[str, Any],
    *,
    attempt: int,
    max_repair_attempts: int,
    prior_checks: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Journal what the dispatcher observed after one attempt; return what still fails.

    Three results carry no verdict, and each leaves the journal saying the
    loop is still owed: a refusal before the spawn (spawn ceiling, readiness)
    changed nothing; a spawn the dispatcher's own interrupt killed (negative
    exit) ended without an answer, and its `repair_attempt_started` event
    keeps it counted and pending. A repair whose worktree has vanished is the
    one refusal that is terminal: it is recorded `blocked` with the checks
    that were owed.
    """
    if result.get("reason_code") == REPAIR_WORKTREE_MISSING:
        _append_repair_verdict(
            paths, unit, result, status="blocked", attempt=attempt, checks=prior_checks,
            stop_reason=REPAIR_WORKTREE_MISSING,
        )
        return []
    exit_code = result.get("exit_code")
    if not isinstance(exit_code, int) or exit_code < 0:
        return []
    failing = repair_trigger_checks(result)
    if result.get("unit_state") == UNIT_STATE_VERIFIED:
        status = "observed"
    elif failing and attempt >= max_repair_attempts:
        status = "blocked"
    else:
        status = "failed"
    _append_repair_verdict(
        paths, unit, result, status=status, attempt=attempt, checks=failing,
        stop_reason=REPAIR_BUDGET_EXHAUSTED if status == "blocked" else "",
    )
    return failing


def repair_unit(
    paths: OmhPaths,
    unit: Mapping[str, Any],
    failing_checks: Sequence[Mapping[str, Any]],
    *,
    attempt: int,
    max_repair_attempts: int,
    **dispatch_kwargs: Any,
) -> dict[str, Any]:
    """Re-dispatch one unit's executor in its existing worktree with a repair brief.

    The one entry point for a repair: it takes the unit and the check set the
    dispatcher observed failing, and runs the same `_dispatch_unit` path --
    readiness, spawn budget, confinement, sidecar intake, declared
    verification -- with the worktree and branch continued rather than
    rebuilt. The caller owns the attempt number, the budget, and the unit's
    repair lock (see `_dispatch_unit_until_repaired`).
    """
    return _dispatch_unit(
        paths,
        unit,
        repair={
            "attempt": attempt,
            "max_repair_attempts": max_repair_attempts,
            "failing_checks": [dict(check) for check in failing_checks],
        },
        **dispatch_kwargs,
    )


@contextmanager
def _unit_lock(paths: OmhPaths, unit: Mapping[str, Any]) -> Iterator[dict[str, Any] | None]:
    """Hold one unit against every other dispatch, without waiting; yields the row of a unit another one is running.

    An OS lock, so a dispatcher that died releases it. A unit with a repair budget is locked where the released
    versions lock it, any other one beside its run folder: a dispatch refused before its start leaves no run.
    """
    path = paths.runtime_runs_dir / str(unit.get("run_ref", unit["unit_id"]))
    if declared_max_repair_attempts(unit):
        path /= "repair_loop"
    busy = None
    with ExitStack() as stack:
        try:
            stack.enter_context(file_lock(path, timeout_seconds=0, private=True))
        except FileLockTimeout:
            busy = {**_skipped(unit, REPAIR_IN_FLIGHT_STATUS), "reason": "another dispatch is running this unit; nothing was spawned"}
        yield busy


def _dispatch_unit_until_repaired(
    paths: OmhPaths, unit: Mapping[str, Any], *, resume: Mapping[str, Any] | None = None, **dispatch_kwargs: Any
) -> dict[str, Any]:
    """Dispatch one unit and repair it until an explicit stop criterion holds.

    Everything but a dry run holds the unit's lock from before its worktree
    is made until its verdict: a second dispatch that finds it held skips the
    unit as `repair_in_flight`. A unit without a repair budget and a run that
    does not verify have no loop to run.
    """
    limit = declared_max_repair_attempts(unit)
    if dispatch_kwargs.get("dry_run"):
        return _dispatch_unit(paths, unit, **dispatch_kwargs)
    with _unit_lock(paths, unit) as busy:
        if busy is not None:
            return _with_repair_record(paths, unit, busy, sets_exit_code=False) if limit else busy
        if not limit or not dispatch_kwargs.get("run_verification"):
            return _dispatch_unit(paths, unit, **dispatch_kwargs)
        return _repair_loop(paths, unit, resume=resume, limit=limit, **dispatch_kwargs)


def _repair_loop(
    paths: OmhPaths, unit: Mapping[str, Any], *, resume: Mapping[str, Any] | None, limit: int, **dispatch_kwargs: Any
) -> dict[str, Any]:
    """The loop body. The count is re-read under the lock and never reset."""
    journal = _journaled_unit_repair(paths, unit)
    attempt = int(journal["attempts_used"])
    result: dict[str, Any] | None = None
    if resume is None:
        result = _dispatch_unit(paths, unit, **dispatch_kwargs)
        failing = _record_repair_verdict(
            paths, unit, result, attempt=attempt, max_repair_attempts=limit, prior_checks=[]
        )
    elif journal["state"] != REPAIR_STATE_PENDING:
        # Another dispatch finished the loop between the selection read and
        # this lock: report what it left instead of spawning again.
        return _with_repair_record(paths, unit, _skipped_completed(paths, unit))
    else:
        failing = [dict(check) for check in journal["failing_checks"]]
    while failing and attempt < limit and not _INTERRUPT_FLAG.is_set():
        attempt += 1
        prior = failing
        result = repair_unit(
            paths, unit, prior, attempt=attempt, max_repair_attempts=limit, **dispatch_kwargs
        )
        failing = _record_repair_verdict(
            paths, unit, result, attempt=attempt, max_repair_attempts=limit, prior_checks=prior
        )
    if result is None:
        # Interrupted before a resumed repair could start: nothing ran.
        result = _skipped(unit, UNIT_STATUS_NOT_STARTED_CANCELLED)
    return _with_repair_record(paths, unit, result)


def _with_repair_record(
    paths: OmhPaths, unit: Mapping[str, Any], result: dict[str, Any], *, sets_exit_code: bool = True
) -> dict[str, Any]:
    """Attach the journal-derived repair block, so every surface reads one answer.

    A blocked loop names its reason as the unit's `unit_state_reason` -- the
    field the dispatch exit code reads -- only for a unit this dispatch
    selected; an unselected unit's history rides the record for `show` and
    `brief` without deciding this batch's exit code.
    """
    record = repair_record(
        _journaled_unit_repair(paths, unit), max_repair_attempts=declared_max_repair_attempts(unit)
    )
    result["repair"] = record
    if record["status"] == REPAIR_STATE_BLOCKED and sets_exit_code:
        result["unit_state_reason"] = record["blocked_reason"]
    return result


def _external_declaration_refusal(unit_id: str, run_ref: str, owner: str, reason: str) -> dict[str, Any]:
    return {"unit_id": unit_id, "run_ref": run_ref, "owner": owner,
            "status": "executor_declaration_refused", "reason": reason,
            "failure_kind": FAILURE_KIND_CAPABILITY_GATE, **_dispatch_status_ladder()}


def _user_executor_binding_refusal(unit: Mapping[str, Any], spec: object | None) -> str:
    """Why this unit's frozen user-executor binding no longer admits a spawn, or "".

    The contract froze the id and the definition digest. This invocation read
    the registry once; a changed, renamed or removed definition is refused
    before any probe or child, with re-freeze as the only recovery -- never a
    silent fall-back to a prompt, a different entry, or a mid-wave reload.
    """
    handoff = unit.get("handoff")
    binding = handoff.get("user_executor") if isinstance(handoff, Mapping) else None
    if binding is None:
        return ("missing frozen user executor binding; re-freeze the contract"
                if unit.get("owner") not in (*EXECUTOR_PROFILES, "choose", None) else "")
    if not isinstance(binding, Mapping):
        return "the frozen user executor binding is malformed"
    owner = str(unit.get("owner") or "")
    if str(binding.get("id", "")) != owner:
        return (
            f"the frozen user executor binding names {binding.get('id')!r}, not {owner!r}; "
            "re-freeze the contract"
        )
    if spec is None:
        return f"user executor {owner!r} is not configured in this OMH home; re-freeze or re-add it"
    if str(binding.get("definition_sha256", "")) != str(getattr(spec, "definition_sha256", "")):
        return (
            f"user executor {owner!r} changed since the contract was frozen; "
            "re-freeze the units to record the current definition"
        )
    return ""


def _dispatch_unit(
    paths: OmhPaths,
    unit: Mapping[str, Any],
    *,
    goal_text: str,
    repo_root: Path,
    base_sha: str,
    timeout: int,
    dry_run: bool,
    run_verification: bool = False,
    allow_unconfined: bool = False,
    source_ref: str = "",
    runner: Callable[..., Any],
    readiness: Callable[..., dict[str, object]],
    current_catalog_digest: str = "",
    fanout_id: str = "",
    discoveries: Mapping[str, Mapping[str, Any]] | None = None,
    capability_precheck: tuple[str, dict[str, Any] | None, list[str]],
    spawn_stagger: _SpawnStagger | None = None,
    spawn_ledger: _SpawnLedger | None = None,
    dispatch_depth: int = 0,
    base_env: Mapping[str, str] | None = None,
    environment_policy: Mapping[str, object] | None = None,
    max_retries: int = FANOUT_MAX_RETRIES,
    rng: Callable[[], float] = random.random,
    sleep: Callable[[float], None] = time.sleep,
    ignore_limit_signal: bool = False,
    review_budget: ReviewDispatchBudget,
    verification_wave_width: int = 1,
    verification_execution_gate: VerificationExecutionGate | None = None,
    diagnostic_engine: DiagnosticExecutionEngine | None = None,
    health_events: FanoutHealthEvents | None = None,
    invocation_id: str = "",
    intake_root: Path | None = None,
    session_contract_digest: str = "",
    launch_gate: OwnerLaunchGate | None = None,
    capacity_sources: Sequence[CodexAdmissionSource] | None = None,
    capacity_resume_rows: Mapping[str, Mapping[str, object]] | None = None,
    repair: Mapping[str, Any] | None = None,
    executor_entries: Mapping[str, ExecutorSpec] | None = None,
) -> dict[str, Any]:
    if intake_root is None:
        # One owner for all return inputs, including exceptions and refusals.
        # Dry-run names a planned path but creates no resource.
        holder = (nullcontext(str(repo_root / '.omh-planned-intake')) if dry_run
                  else TemporaryDirectory(prefix='omh-fanout-intake-'))
        with holder as directory:
            return _dispatch_unit(
                paths, unit, goal_text=goal_text, repo_root=repo_root, base_sha=base_sha,
                timeout=timeout, dry_run=dry_run, run_verification=run_verification,
                allow_unconfined=allow_unconfined,
                source_ref=source_ref, runner=runner, readiness=readiness,
                current_catalog_digest=current_catalog_digest, fanout_id=fanout_id,
                discoveries=discoveries, capability_precheck=capability_precheck,
                spawn_stagger=spawn_stagger, spawn_ledger=spawn_ledger,
                dispatch_depth=dispatch_depth, base_env=base_env, environment_policy=environment_policy,
                max_retries=max_retries, rng=rng, sleep=sleep, ignore_limit_signal=ignore_limit_signal,
                review_budget=review_budget, verification_wave_width=verification_wave_width,
                verification_execution_gate=verification_execution_gate,
                diagnostic_engine=diagnostic_engine, health_events=health_events,
                invocation_id=invocation_id or str(uuid4()), intake_root=Path(directory),
                session_contract_digest=session_contract_digest,
                launch_gate=launch_gate, capacity_sources=capacity_sources,
                capacity_resume_rows=capacity_resume_rows, repair=repair, executor_entries=executor_entries)
    from .model_inventory import catalog_fingerprint_note

    unit_id = str(unit["unit_id"])
    run_ref = str(unit.get("run_ref", unit_id))
    owner, capability_snapshot, capability_errors = capability_precheck
    if executor_entries is None:  # A standalone repair invocation, not a batch worker.
        executor_entries = _dispatch_executor_entries(paths, [unit])
    executor_spec = executor_entries.get(owner)
    binding_refusal = _user_executor_binding_refusal(unit, executor_spec)
    if binding_refusal:
        return {
            "unit_id": unit_id,
            "run_ref": run_ref,
            "owner": owner,
            "status": "user_executor_binding_refused",
            **_dispatch_status_ladder(),
            "reason": binding_refusal,
            "failure_kind": FAILURE_KIND_CAPABILITY_GATE,
        }
    # Recovery can reach a unit without repeating the batch preflight.
    if executor_spec is not None and not user_executors.USER_EXECUTOR_LAUNCH_SUPPORTED:
        return _external_declaration_refusal(unit_id, run_ref, owner, user_executors.USER_EXECUTOR_PLATFORM_UNSUPPORTED)
    if executor_spec is not None and executor_spec.remote_pr:
        return _external_declaration_refusal(unit_id, run_ref, owner, REFUSAL_REMOTE_PR_NOT_AVAILABLE)
    launch_gate = launch_gate or OwnerLaunchGate()
    blocked = launch_gate.rejection(owner)
    if blocked is not None and not dry_run:
        binding = AdmissionBinding(owner, fanout_id, unit_id, run_ref, 1, base_sha,
            str(_worktree_path(repo_root, unit_id)), invocation_id, str(uuid4()))
        return _capacity_entry(paths, unit, binding, blocked, contract_digest=session_contract_digest)
    if capability_errors or capability_snapshot is None:
        return _capability_refusal_entry(unit, owner, capability_errors)
    model_route = recorded_model_route(unit)
    routed_model = str(model_route.get("selected_model", "") or "") if model_route else ""
    routed_effort = str(model_route.get("selected_reasoning_effort", "") or "") if model_route else ""
    fingerprint_note = catalog_fingerprint_note(model_route, current_catalog_digest)
    if fingerprint_note is None:
        # The catalog fingerprint names a source other than the local
        # inventory (identities.json or category-maestro.json): comparing its
        # digest to the inventory's would report permanent false skew, so the
        # skew check runs against the config the fingerprint actually names.
        fingerprint_note = _config_fingerprint_note(paths, model_route)
    if model_route is not None and str(model_route.get("status", "")) == "choice_required":
        # A frozen choice_required route means the contract explicitly says
        # "a human or wrapper must pick the model". Spawning anyway would
        # silently substitute the executor CLI default for a choice the
        # contract reserved — fail closed and name the unresolved choice
        # instead. Recovery: re-prepare the unit with an explicit `model`
        # (or a role that resolves), then re-run dispatch for this unit.
        return {
            "unit_id": unit_id,
            "run_ref": run_ref,
            "owner": owner,
            "status": "model_choice_required",
            **_dispatch_status_ladder(),
            "reason": (
                "the frozen route requires an explicit model choice; re-prepare the unit with a "
                "declared model or resolvable role, then re-dispatch"
            ),
        }
    if DISPATCH_COMMAND_TEMPLATES.get(owner) is None and executor_spec is None:
        return {
            "unit_id": unit_id,
            "run_ref": run_ref,
            "owner": owner,
            "status": "unsupported_for_local_dispatch",
            **_dispatch_status_ladder(),
            "fallback": "use the unit handoff as a prepared prompt for this owner",
        }
    # The one place an observed signal vetoes a spawn instead of ranking one.
    # It is checked before the readiness probe because the cheapest refusal is
    # the one that runs no subprocess at all, and it never fires on a dry run,
    # which spawns nothing to begin with. See COOLDOWN_CLAIM_BOUNDARY for why
    # this does not contradict the advisory-marker principle: the input is a
    # runtime failure omh observed from a real spawn of this owner, not the
    # absence of a local login file.
    if not dry_run and not ignore_limit_signal:
        cooldown = spawn_cooldown(paths, owner)
        if cooldown is not None:
            return {
                "unit_id": unit_id,
                "run_ref": run_ref,
                "owner": owner,
                "status": str(cooldown["status"]),
                "failure_kind": str(cooldown["failure_kind"]),
                **_dispatch_status_ladder(),
                "reason": str(cooldown["reason"]),
                "cooldown": {
                    key: value
                    for key, value in cooldown.items()
                    if key in {"pattern_label", "observed_at", "cooldown_remaining_seconds", "claim_boundary"}
                },
                "repair_card": cooldown["repair_card"],
            }
    launch_identity = None
    if executor_spec is not None and not dry_run:
        source_env = os.environ if base_env is None else base_env
        repos = tuple(root for root in (repo_root, find_project_root(Path.cwd())) if root is not None)
        write_roots = (intake_root, *(
            root for profile in DISPATCH_COMMAND_TEMPLATES
            for root in owner_state_directories(profile, source_env)))
        base_env = {**source_env, "PATH": external_search_path(
            source_env, binary=executor_spec.argv[0], repositories=repos, write_roots=write_roots)}
        launch_identity = observe_named_launch(executor_spec.argv[0], base_env)
    readiness_observation: dict[str, str] = {}

    def readiness_refusal() -> dict[str, Any] | None:
        if executor_spec is not None:
            # A plan makes no observation at all, even through an injected probe.
            if dry_run:
                return None
            probe = readiness(paths, owner, executor_spec=executor_spec, probe_environment=base_env,
                              repo_root=repo_root, write_roots=(intake_root,))
        else:
            probe = readiness(paths, owner)
        pre_handoff = probe.get("pre_handoff_readiness")
        if (executor_spec is None and probe.get("status") == "stale" and isinstance(pre_handoff, Mapping)
                and pre_handoff.get("changed_axes") == ["workspace"]):
            # The cached observation is binary_version_only: it never vouched for
            # a workspace. Dispatch runs workspace_preflight in the unit's own
            # isolation before spawning, so reobserve only this moved-workspace
            # decision once; every other invalidation still needs its repair card.
            probe = readiness(paths, owner, force=True)
            readiness_observation["readiness_reobserved"] = "workspace"
        if str(probe.get("status", "")) != "ready":
            # The pre-handoff recheck (#837) can turn a once-ready owner into
            # `stale` right here. Carrying its repair card through means the unit
            # result names the prerequisite that moved and the command that
            # confirms it, instead of only reporting that the owner was not ready.
            not_ready: dict[str, Any] = {
                "unit_id": unit_id,
                "run_ref": run_ref,
                "owner": owner,
                "status": "executor_not_ready",
                "readiness_status": str(probe.get("status", "unknown")),
                **readiness_observation,
                **_dispatch_status_ladder(),
            }
            # The unit never spawned, so a live dispatch carries the failure
            # signal the exit mapper reads (#2029); a dry run keeps its exit code.
            # An owner CLI that is absent is the binary_missing kind; any other
            # readiness status has no process to classify, and its repair card
            # (below) names the prerequisite that actually moved.
            if not dry_run:
                not_ready["failure_kind"] = (
                    FAILURE_KIND_BINARY_MISSING if str(probe.get("status", "")) == "missing" else FAILURE_KIND_CRASH
                )
            repair_card = probe.get("repair_card")
            if isinstance(repair_card, Mapping):
                not_ready["repair_card"] = dict(repair_card)
            if dry_run:
                not_ready["filesystem_confinement"] = planned_fanout_filesystem_confinement(
                    _worktree_path(repo_root, unit_id),
                    owner=owner,
                    environment=os.environ if base_env is None else base_env,
                )
            return not_ready
        return None

    if executor_spec is None and (refusal := readiness_refusal()) is not None:
        return refusal
    discovery = (discoveries or {}).get(owner)
    attempt_id = str(uuid4())
    sidecar_path = intake_root / f"{attempt_id}.json" if fanout_id else None
    def _assemble_prompt(path: Path | None, decision: ClarificationRecord | None = None) -> AssembledPrompt:
        # A repair or parent decision appends after the unchanged unit prompt,
        # so the goal, scope, and criteria the executor reads are the ones it
        # was first given; a retry re-assembles with its own sidecar path.
        return assemble_unit_prompt(
            unit,
            goal_text,
            route=model_route,
            binding=(
                {"path": str(path), "unit_id": unit_id, "run_id": run_ref,
                 "fanout_id": fanout_id, "base_sha": base_sha}
                if path is not None
                else None
            ),
            discovery=discovery,
            repair=repair,
            parent_decision=decision,
        )

    assembled = _assemble_prompt(sidecar_path)
    prompt = assembled.text
    # The unit's prepared handoff routes a model whenever the contract
    # resolved one; when it did not (no route at all, or a route that
    # resolved with no model), the operator's dispatch-model preference fills
    # the gap so the spawn — and the row it opens — never silently falls back
    # to "whatever the CLI defaults to" without a recorded reason. A frozen
    # `choice_required` route already returned above and never reaches here.
    effective_model_route = model_route
    if not routed_model:
        preference = _dispatch_model_preference(paths, owner)
        if preference:
            routed_model = preference
            effective_model_route = {**(model_route or {}), "selected_model": preference}
    worktree = _worktree_path(repo_root, unit_id)
    clarification = None
    if not dry_run and fanout_id and repair is None:
        clarification = read_clarification(clarification_path(paths, fanout_id, unit_id))
    # `-c windows.sandbox=<backend>` for codex when the operator stored one;
    # without it native-Windows Codex runs read-only (#2471).
    codex_sandbox_backend = stored_codex_windows_sandbox(paths.omh_home) if owner == "codex" else ""

    # Dispatcher-owned scratch for an external executor's file transport, and
    # the closed reason when its declaration cannot be rendered. Both are
    # per-attempt: the scratch directory is created after this attempt's
    # worktree exists and removed before any result or cleanliness check.
    executor_prompt_file: dict[str, object] = {"path": None}
    # A declared `session.export` fragment names a file in the same scratch
    # dir. `executor_resume` holds the id ONE repair attempt may re-enter, the
    # closed reason it does or does not have one, and whether it was spent.
    executor_session_file: dict[str, object] = {"path": None}
    executor_resume: dict[str, object] = {"id": None, "reason": "", "used": False}
    executor_scratch: _ExecutorScratch | None = None
    executor_refusal: dict[str, str] = {}

    def dispatch_argv(*, plan_files: bool = False) -> list[str] | None:
        prompt_file = executor_prompt_file.get("path")
        session_file = executor_session_file.get("path")
        render_spec, render_prompt = executor_spec, prompt
        if plan_files and executor_spec is not None and "{prompt_file}" in executor_spec.argv:
            # The live renderer checks file existence. Plan the same single
            # token as inert data; never touch the filesystem for a plan.
            render_spec = replace(executor_spec, argv=tuple(
                "{prompt}" if arg == "{prompt_file}" else arg for arg in executor_spec.argv))
            render_prompt = "<prompt file>"
        if (not isinstance(session_file, Path) and plan_files
                and executor_spec is not None and _declared_session_export(executor_spec)):
            # The plan names the flag with an inert path: the real file lives in
            # this attempt's dispatcher-owned scratch, assigned at launch.
            session_file = Path("<session export>")
        resume_id = executor_resume.get("id")
        session_id = (resume_id if isinstance(resume_id, str)
                      and not executor_resume.get("used") else None)
        if (render_spec is not None and "{prompt_file}" in render_spec.argv
                and not isinstance(prompt_file, Path)):
            # Not a refusal: a `{prompt_file}` declaration cannot render until
            # this attempt's worktree exists. The caller writes it there and
            # renders again.
            return None
        try:
            if executor_spec is None:
                # The three-argument shape stays exactly as it was: test
                # fixtures and wrappers substitute this function, and a
                # built-in owner's argv must not depend on the registry.
                command = with_codex_windows_sandbox(
                    build_dispatch_argv(owner, prompt, effective_model_route),
                    owner, codex_sandbox_backend,
                )
            else:
                command = with_codex_windows_sandbox(
                    build_user_executor_argv(
                        owner, render_prompt, effective_model_route,
                        spec=render_spec,
                        prompt_file=prompt_file if isinstance(prompt_file, Path) else None,
                        session_file=session_file if isinstance(session_file, Path) else None,
                        session_id=session_id,
                    ),
                    owner, codex_sandbox_backend,
                )
                if command and declares_cloud(command[1:]):
                    raise ExecutorConfigError(REFUSAL_REMOTE_PR_NOT_AVAILABLE)
        except ExecutorConfigError as exc:
            # A selected model/effort/session the declaration cannot carry, or
            # a `{prompt_file}` vector whose file is not written yet. Both are
            # refusals before any spawn, reported by their closed reason.
            executor_refusal["reason"] = str(exc)
            return None
        # acceptEdits covers the cwd, not the dispatcher-owned intake directory.
        # Only the real Claude template receives CLI flags, never patched script
        # fixtures. Apply before session_argv resolves the template executable.
        if (owner == "claude-code" and sidecar_path is not None and command
                and Path(command[0]).name == "claude"):
            command = [*command, "--add-dir", str(sidecar_path.parent)]
        return command

    argv = dispatch_argv(plan_files=dry_run)
    if executor_spec is not None:
        # Check the complete layout before the version child, including any
        # fragments which will only acquire real file paths after allocation.
        if not dry_run:
            dispatch_argv(plan_files=True)
        if executor_refusal:
            return _external_declaration_refusal(unit_id, run_ref, owner, executor_refusal["reason"])
        if (refusal := readiness_refusal()) is not None:
            return refusal
    child_environment = fanout_child_environment(
        os.environ if base_env is None else base_env,
        depth=dispatch_depth,
        fanout_id=fanout_id,
        unit_id=unit_id,
        owner=owner,
        declaration=environment_policy,
    )
    verification_environment = fanout_child_environment(
        os.environ if base_env is None else base_env,
        depth=dispatch_depth,
        fanout_id=fanout_id,
        unit_id=unit_id,
        owner=owner,
        purpose="verification",
        declaration=environment_policy,
    )
    if not child_environment.ready or (run_verification and not verification_environment.ready):
        return {
            "unit_id": unit_id,
            "run_ref": run_ref,
            "owner": owner,
            "status": "environment_not_ready",
            "child_environment_policy": child_environment.receipt,
            "verification_environment_policy": verification_environment.receipt,
            **_dispatch_status_ladder(),
            "reason": "required child environment capabilities are missing or denied",
            # Refused before the spawn like a workspace blocker, so it carries
            # the same failure signal the exit mapper reads (#2029). A dry run
            # asked for a plan, not for work, so it keeps its exit code.
            **(
                {}
                if dry_run
                else {
                    "failure_kind": FAILURE_KIND_WORKSPACE_BLOCKED,
                    "unit_state": UNIT_STATE_PERMISSION_BLOCKED,
                }
            ),
        }
    if dry_run:
        from .executor_skill_discovery import skill_selection_card, suggested_skill_sequence

        planned: dict[str, Any] = {
            "unit_id": unit_id,
            "run_ref": run_ref,
            "owner": owner,
            "model": routed_model,
            "status": "dry_run_planned",
            **readiness_observation,
            "planned_argv": [part if part != prompt else "<unit prompt>" for part in argv],
            "unit_prompt": _unit_prompt_record(assembled),
            "worktree_path": str(worktree),
            "child_environment_policy": child_environment.receipt,
            "verification_environment_policy": verification_environment.receipt,
            "filesystem_confinement": planned_fanout_filesystem_confinement(
                worktree,
                owner=owner,
                environment=os.environ if base_env is None else base_env,
            ),
            **_dispatch_status_ladder(),
        }
        if fingerprint_note is not None:
            key = "inventory_fingerprint" if fingerprint_note.get("source") is None else "config_fingerprint"
            planned[key] = fingerprint_note
        # Only when the operator asked for verification: a plan that named
        # commands nothing was going to run would read as a promise.
        if run_verification:
            declared_commands = declared_verification_commands(unit)
            if declared_commands:
                planned["planned_verification_commands"] = declared_commands
        # The deep-interview surface: when the unit has not answered (no
        # declared skill_sequence) and the environment offers a genuine
        # arrangement choice, the dry run carries the question card so a
        # wrapper can double-check with the user before live dispatch. Live
        # dispatch never blocks on it — unanswered means option 1.
        declared = unit.get("skill_sequence")
        if isinstance(declared, (list, tuple)):
            planned["skill_sequence_source"] = "declared" if any(str(v).strip() for v in declared) else "declared_none"
        else:
            card = skill_selection_card(discovery, _unit_role(unit))
            if card is not None:
                planned["skill_sequence_source"] = "auto_recommended"
                planned["skill_selection"] = card
            else:
                auto_steps = suggested_skill_sequence(discovery, _unit_role(unit))
                if auto_steps:
                    planned["skill_sequence_source"] = "auto"
                    # Name the sequence that will actually ride the prompt:
                    # "auto" alone told the operator a skill was chosen
                    # without saying which one.
                    planned["skill_sequence"] = [str(step["invocation"]) for step in auto_steps]
                else:
                    planned["skill_sequence_source"] = "none"
        # A planned reproduction is prepared, not observed: its receipt says so
        # and keeps the hold closed, so a dry run shows the edit units held.
        if unit.get("kind") == REPRODUCTION_UNIT_KIND:
            planned["reproduction"] = _reproduction_receipt(unit, "not_observed", reason="dry_run")
        return planned
    if repair is not None and not worktree.is_dir():
        # A repair continues the unit's own worktree or does not run, and this
        # is checked before any budget is claimed: building a fresh worktree
        # from base would discard the commits being repaired.
        return {
            "unit_id": unit_id,
            "run_ref": run_ref,
            "owner": owner,
            "status": "worktree_failed",
            "attempt_id": attempt_id,
            "reason_code": REPAIR_WORKTREE_MISSING,
            "failure_kind": FAILURE_KIND_WORKSPACE_BLOCKED,
            "reason": f"the unit worktree no longer exists, so repair attempt {repair['attempt']} cannot continue it",
            **_dispatch_status_ladder(),
        }
    # Claimed here, after the dry-run return and BEFORE either durable review
    # accounting or worktree creation. A ceiling refusal therefore leaves both
    # durable state and the filesystem untouched. If the review reservation
    # refuses afterward, its claim is returned before that refusal is exposed.
    spawn_claimed = spawn_ledger is not None and spawn_ledger.claim()
    if spawn_ledger is not None and not spawn_claimed:
        return {
            "unit_id": unit_id,
            "run_ref": run_ref,
            "owner": owner,
            "status": SPAWN_CEILING_STATUS,
            **_dispatch_status_ladder(),
            "reason": (
                f"run spawn ceiling of {spawn_ledger.ceiling} reached before this unit started; "
                "re-dispatch the remaining units, or raise `run_spawn_ceiling` in the setup "
                "profile's parallelism block"
            ),
        }
    review_role = normalized_review_role(_unit_role(unit))
    if review_role is not None:
        reservation = review_budget.reserve(review_role, unit_id)
        if not reservation.granted:
            if spawn_ledger is not None:
                spawn_ledger.release()
            reason_codes = {
                "attempt_not_progressed": "review_dispatch_attempt_not_progressed",
                "configuration_mismatch": "review_dispatch_budget_configuration_mismatch",
                "exhausted": "review_dispatch_no_progress",
            }
            reason_code = reason_codes.get(reservation.status, "review_dispatch_no_progress")
            reasons = {
                "attempt_not_progressed": (
                    "a new goal attempt was named without explicitly confirming concrete progress"
                ),
                "configuration_mismatch": (
                    "the requested review dispatch budget differs from the durable attempt budget"
                ),
                "exhausted": "the normalized reviewer role has no dispatch allowance left in this goal attempt",
            }
            return {
                "unit_id": unit_id,
                "run_ref": run_ref,
                "owner": owner,
                "status": "review_dispatch_budget_exhausted",
                "reason_code": reason_code,
                "reason": reasons.get(reservation.status, "review dispatch made no progress"),
                "review_dispatch_budget": reservation.as_dict(),
                **_dispatch_status_ladder(),
            }
    child_env = child_environment.environment
    from .worktree_creator import ensure_fanout_unit_worktree

    diagnostic_context = {
        "fanout_id": fanout_id, "unit_id": unit_id, "run_ref": run_ref, "owner": owner,
        "attempt_id": attempt_id, "worktree_ref": str(worktree), "base_sha": base_sha,
        "observed_revision": None,
    }
    prior = project_run_executor_session(read_observation_events(paths, run_id=run_ref), run_id=run_ref)
    previous_receipt = read_session_receipt(prior.get('executor_session')).receipt
    predecessor_attempt_id = previous_receipt.binding.attempt_id if previous_receipt is not None else None
    # A worktree that exists already was written by an earlier attempt, and this
    # attempt's fence is not prepared yet: the claim and reuse probes below read
    # it from inside a fence of their own (#1999).
    probe_fence = (
        prepare_dispatcher_git_fence(worktree, allow_unconfined=allow_unconfined)
        if runner is signal_safe_unit_runner and worktree.is_dir()
        else None
    )
    if (
        probe_fence is not None
        and probe_fence.receipt.get("enforced") is not True
        and not probe_fence.unconfined_allowed
    ):
        return _unfenced_unit_refusal(unit_id, run_ref, owner, attempt_id, worktree, probe_fence.receipt)
    # A declared `session.export` makes this attempt's session evidence a FILE,
    # not a decoded native stream. The binary identity is observed from the
    # same resolved program the launch will use, so a receipt can name the
    # bytes that produced it.
    file_export_capability: SessionCapability | None = None
    if executor_spec is not None and _declared_session_export(executor_spec):
        export_identity = observe_session_binary(executor_spec.argv[0], env=child_env)
        if export_identity is not None:
            file_export_capability = SessionCapability(
                owner, FILE_EXPORT_PROTOCOL, export_identity, None)
    if repair is not None and file_export_capability is not None:
        # An id another UNIT also claims is ambiguous; repeated attempts of
        # this unit sharing one id are the permitted predecessor chain. This
        # reads the journal across units once, on a repair only.
        foreign_references: set[str] = set()
        for event in read_observation_events(paths):
            if (event.get("event") != "executor_session_observed"
                    or str(event.get("run_id", "")) == run_ref):
                continue
            other = read_session_receipt(event.get("executor_session")).receipt
            if other is not None and other.reference is not None:
                foreign_references.add(other.reference)
        resume_id, resume_reason = _plan_executor_resume(
            owner=owner, spec=executor_spec, repair=repair, receipt=previous_receipt,
            recovery_snapshot=(str(prior["session_recovery_snapshot"])
                               if isinstance(prior.get("session_recovery_snapshot"), str) else None),
            # A reused worktree was written by the unit, so its git runs inside
            # this attempt's fence or the workspace is not observed at all.
            workspace=(observe_session_workspace(str(worktree), confinement=probe_fence)
                       if probe_fence is not None else None),
            capability=file_export_capability,
            fanout_id=fanout_id, unit_id=unit_id, run_ref=run_ref,
            contract_digest=session_contract_digest, base_sha=base_sha,
            foreign_references=frozenset(foreign_references),
        )
    elif executor_spec is not None and _declared_session_export(executor_spec):
        resume_id, resume_reason = None, (
            "no_resume_declared" if not _declared_session_resume(executor_spec) else "not_a_repair")
    else:
        resume_id, resume_reason = None, ""
    executor_resume["id"], executor_resume["reason"] = resume_id, resume_reason
    if clarification is not None:
        clarification = claim_answered_worktree(paths, fanout_id, {
            "unit_id": unit_id, "run_ref": run_ref, "base_sha": base_sha,
            "contract_digest": session_contract_digest, "goal_attempt_id": review_budget.attempt_id,
            "worktree_path": str(worktree), "attempt_id": clarification["attempt_id"],
        }, confinement=probe_fence)
        # The early read is not authority: serialize only the atomically validated claim.
        assembled = _assemble_prompt(sidecar_path, clarification)
        prompt = assembled.text
        argv = dispatch_argv()
    known_secrets = (goal_text, prompt, *tuple(
        value for key, value in child_env.items()
        if any(marker in key.upper() for marker in ('TOKEN', 'SECRET', 'PASSWORD', 'API_KEY'))
    )[:126])
    worktree_record = ({"created": False, "reused": True, "worktree_path": str(worktree)}
        if clarification is not None or repair is not None else ensure_fanout_unit_worktree(
        paths,
        repo_root=repo_root,
        unit_id=unit_id,
        branch=str(unit.get("branch_suggestion", f"agent/{unit_id}")),
        base_sha=base_sha,
        source_ref=source_ref,
        run_ref=run_ref,
        runner=runner,
        failure_diagnostic_context={**diagnostic_context, "known_secrets": known_secrets},
        capacity_resume=(capacity_resume_rows or {}).get(unit_id),
        contract_digest=session_contract_digest,
        confinement=probe_fence,
    ))
    if not worktree_record.get("created") and not worktree_record.get('reused'):
        return {
            "unit_id": unit_id,
            "run_ref": run_ref,
            "owner": owner,
            "status": "worktree_failed",
            "attempt_id": attempt_id,
            **({"failure_diagnostic": worktree_record["failure_diagnostic"]}
               if "failure_diagnostic" in worktree_record else {}),
            "refusal": str(worktree_record.get("refusal", "")),
            "reason": (
                f"worktree path already exists: {worktree}; look at the work in it before you run this unit again"
                if worktree_record.get("refusal") == "worktree_path_already_exists"
                else str(worktree_record.get("reason", ""))
            ),
            "failure_kind": FAILURE_KIND_WORKSPACE_BLOCKED,
            **_dispatch_status_ladder(),
        }
    # From here to the end of the spawn, every path out -- a refusal or an
    # exception -- passes the `finally` below, which clears this unit's
    # in-flight marker. A capacity-reuse reservation has already written that
    # marker inside `ensure_fanout_unit_worktree`, so a refusal before the
    # spawn must clear it too. The refusal just above stays outside: a worktree
    # this attempt did not get may be another dispatch's, marker and all. The
    # `finally` reads the five names below, so they exist before it can run.
    unit_title = str(unit.get("title") or unit.get("unit_id", unit_id))
    progress_binding: dict[str, Any] | None = None
    telemetry: dict[str, object] = {}
    stdout_text = ""
    exit_code = 1
    try:
        worktree = Path(str(worktree_record["worktree_path"]))
        needs_export_file = (executor_spec is not None
                             and bool(_declared_session_export(executor_spec))
                             and not isinstance(executor_session_file.get("path"), Path))
        if executor_spec is not None and not executor_refusal and (argv is None or needs_export_file):
            # A `{prompt_file}` or `session.export` declaration cannot render
            # until this attempt's worktree exists: both files live in
            # dispatcher-owned scratch inside it, written after allocation and
            # before the fenced launch.
            scratch = _prepare_executor_scratch(worktree, attempt_id, prompt)
            if scratch is None:
                return {
                    "unit_id": unit_id,
                    "run_ref": run_ref,
                    "owner": owner,
                    "status": "executor_file_transport_unavailable",
                    **_dispatch_status_ladder(),
                    "reason": "this platform cannot give the executor prompt file a private, no-follow path",
                }
            executor_scratch = scratch
            if "{prompt_file}" in tuple(getattr(executor_spec, "argv", ())):
                executor_prompt_file["path"] = scratch.path / "prompt.txt"
            if _declared_session_export(executor_spec):
                executor_session_file["path"] = scratch.path / FILE_EXPORT_REF
            argv = dispatch_argv()
        if executor_refusal:
            return {
                "unit_id": unit_id,
                "run_ref": run_ref,
                "owner": owner,
                "status": "executor_declaration_refused",
                **_dispatch_status_ladder(),
                "reason": executor_refusal.get("reason", ""),
                "failure_kind": FAILURE_KIND_CAPABILITY_GATE,
            }
        # The isolation now exists; whether the work can be DONE in it is a
        # separate question, and the 2026-09-11 incident is what happens when only
        # the first one is asked. A readiness probe says the executor binary runs.
        # It cannot say that this worktree takes a file write, that its index can
        # be written, that the commits the unit merges are present rather than
        # promised by a partial clone, or that its tracked filenames survive a
        # case-insensitive filesystem. Those four are observed HERE, in the path
        # the unit was handed, before any process is spawned -- because none of
        # them is cleared by running the unit and finding out.
        #
        # `target_ref` is deliberately None: the worktree was just created at
        # `base_sha`, so the unit has no head of its own yet and HEAD is the only
        # other commit there is to check. A REUSED worktree holds what an earlier
        # attempt wrote, git config included, so its preflight waits for this
        # attempt's fence below (#1999); a fresh one holds only the checkout.
        reused_worktree = bool(worktree_record.get("reused"))
        if not reused_worktree:
            workspace_preflight = probe_workspace(
                worktree, base_ref=base_sha or None, target_ref=None, runner=runner
            )
            if not workspace_preflight["ok"]:
                return _workspace_preflight_refusal(unit_id, run_ref, owner, attempt_id, workspace_preflight)
        session_capability = (negotiate_session_capability(owner, argv[0], env=child_env)
                              if argv and executor_spec is None
                              and getattr(runner, 'accepts_output_capture', False) else None)
        if session_capability is not None or file_export_capability is not None:
            # One canonical path for the receipt and for every journal
            # `worktree_ref`, so a later reader can bind the two.
            worktree = worktree.resolve()
        def session_argv(command: list[str]) -> list[str]:
            if session_capability is None or session_capability.protocol is None:
                return command
            flags = ['--json'] if owner == 'codex' else ['--output-format', 'stream-json', '--verbose']
            # Keep the Codex positional prompt last and all original model/permission options.
            index = 2 if owner == 'codex' else 1
            # The owner's own name, so a multi-call shim still picks its tool (#3014).
            launch = session_launch_path(command[0], session_capability.binary_identity, env=child_env)
            return [launch, *command[1:index], *flags, *command[index:]]
        if argv is not None:
            argv = session_argv(argv)
        verification_argv: list[list[str]] = []
        for command in declared_verification_commands(unit):
            try:
                _overrides, check_argv = verification_command_argv(command)
            except FanoutContractError:
                continue
            verification_argv.append(check_argv)
        confinement = (
            prepare_fanout_filesystem_confinement(
                worktree, child_env, (argv, *verification_argv),
                # A user executor's state home follows its preset (devin), not its free-form id.
                owner=(executor_spec.preset_id or owner) if executor_spec is not None else owner,
                intake_root=intake_root,
                # Same expression ensure_fanout_unit_worktree used to create this unit's branch.
                unit_branch=str(unit.get("branch_suggestion", f"agent/{unit_id}")),
                repo_root=repo_root,
                allow_unconfined=allow_unconfined,
                # A user-declared executor is argv data, so its launch takes
                # the shell-free named-path branch below. Built-ins pass no
                # extra keyword at all and keep the byte-identical `exec -a`
                # shim (and any substituted fence a test supplies).
                **({"external_worker": True} if executor_spec is not None else {}),
            )
            if runner is signal_safe_unit_runner
            else None
        )
        # Codex's own sandbox cannot start inside the fence; the fence is the boundary.
        argv = with_codex_fenced_sandbox(argv, owner, confinement)
        argv = with_devin_fenced_permissions(argv, executor_spec, confinement)
        filesystem_confinement = confinement_receipt(confinement, worktree)
        if confinement is not None and isinstance(filesystem_confinement, dict):
            filesystem_confinement["git_roots_skip"] = git_roots_skip_reason(worktree.resolve())
        def owner_command(command: list[str]) -> tuple[str, ...] | None:
            """The fenced argv for this unit's owner, or None when no fence proves it."""
            if confinement is None:
                return None
            return (
                confinement.external_command(command) if executor_spec is not None
                else confinement.command(command)
            )

        def checked_external_command() -> tuple[str, ...]:
            if (not argv or launch_identity is None
                    or external_search_path(child_env, binary=argv[0], repositories=repos, write_roots=write_roots)
                    != child_env.get("PATH") or not named_launch_identity_holds(launch_identity)
                    or observe_named_launch(argv[0], child_env) != launch_identity):
                raise _ExternalFenceLost
            command = owner_command(argv)
            if not named_launch_identity_holds(launch_identity):
                raise _ExternalFenceLost
            if command:
                return command
            if allow_unconfined and (confinement is None or confinement.unconfined_allowed):
                # Explicit host opt-in still pins the trusted absolute shim.
                return (launch_identity.link_path, *argv[1:])
            raise _ExternalFenceLost

        def refresh_executor_scratch() -> bool:
            """Rotate a user executor's file transport for a new attempt."""
            nonlocal executor_scratch
            _remove_executor_scratch(executor_scratch)
            executor_scratch = None
            executor_prompt_file["path"] = None
            executor_session_file["path"] = None
            needs_prompt = "{prompt_file}" in tuple(getattr(executor_spec, "argv", ()))
            needs_export = bool(_declared_session_export(executor_spec))
            if not needs_prompt and not needs_export:
                return True
            scratch = _prepare_executor_scratch(worktree, attempt_id, prompt)
            if scratch is not None:
                executor_scratch = scratch
                if needs_prompt:
                    executor_prompt_file["path"] = scratch.path / "prompt.txt"
                if needs_export:
                    executor_session_file["path"] = scratch.path / FILE_EXPORT_REF
            return scratch is not None

        if executor_spec is not None:
            try:
                checked_external_command()
            except _ExternalFenceLost:
                return _unfenced_unit_refusal(unit_id, run_ref, owner, attempt_id, worktree, filesystem_confinement)
        if (
            executor_spec is None and confinement is not None
            and argv is not None
            and owner_command(argv) is None
            and not confinement.unconfined_allowed
        ):
            # No proven fence, so the spawn below would run the owner CLI with the
            # operator's full write access (#1982). The receipt alone said so, and
            # nothing read it. Refused before anything runs in the worktree, the
            # same setup-phase shape as a workspace preflight blocker: the next
            # attempt on this host inherits the same missing fence, and only a
            # host with a backend or the operator's `--allow-unconfined` clears it.
            return _unfenced_unit_refusal(unit_id, run_ref, owner, attempt_id, worktree, filesystem_confinement)
        if confinement is not None:
            child_env = confinement.command_environment()
        # From here on, git the dispatcher runs in this worktree runs inside the
        # unit's own fence (#1990).
        unit_git_runner = _fenced_dispatcher_runner(runner, confinement, worktree)
        if reused_worktree:
            workspace_preflight = probe_workspace(
                worktree, base_ref=base_sha or None, target_ref=None, runner=unit_git_runner
            )
            if not workspace_preflight["ok"]:
                return _workspace_preflight_refusal(unit_id, run_ref, owner, attempt_id, workspace_preflight)
        # After the worktree exists and before anything else touches it: a linked
        # artifact must be in place before the unit's process spawns to be worth
        # anything, and re-checking from inside the worktree (see
        # fanout_artifact_sharing) requires the worktree's own git metadata, which
        # `git worktree add` has just finished writing.
        shared_artifacts = plan_and_link_shared_artifacts(
            repo_root=repo_root,
            worktree_path=worktree,
            runner=unit_git_runner,
        )
        if fanout_id:
            # Before the spawn, like the in-flight marker below. A record from an
            # earlier attempt describes a worktree that has just been rebuilt from
            # base, so leaving it would advertise a stale digest and a recover_with
            # pointing at work that no longer exists. If this run also fails, the
            # probe writes a fresh one.
            from .fanout_artifacts import clear_fanout_unit_recovery

            clear_fanout_unit_recovery(paths, fanout_id, unit_id)
        if sidecar_path is not None:
            # A re-dispatch must never consume an earlier attempt's report. Create
            # only the managed parent; the executor owns the sidecar write itself.
            ensure_dir(sidecar_path.parent, private=True)
            sidecar_path.unlink(missing_ok=True)
        _ensure_unit_run(paths, unit, owner)
        if repair is not None:
            # Before the spawn, so an interrupted attempt is still counted and a
            # later dispatch continues past it rather than re-spending it.
            append_journal_observation(paths, {
                "target_type": "run", "target_id": run_ref, "run_id": run_ref,
                "event": REPAIR_ATTEMPT_STARTED_EVENT, "status": "observed",
                "summary": f"dispatcher started repair attempt {repair['attempt']} for unit {unit_id}",
                "worker_ref": unit_id, "worktree_ref": str(worktree), "runtime_profile": owner,
                "attempt_id": attempt_id, "repair_attempt": int(repair["attempt"]),
                "repair_checks": journal_repair_checks(repair["failing_checks"]),
            })
        dispatch_summary = f"local dispatch of unit {unit_id} to {owner}"
        if shared_artifacts.get("linked"):
            # Named in the journal, not just the eventual result dict, so a run
            # stays explainable from the journal alone: the observation schema
            # carries only fixed fields, so the note rides in free-text summary.
            dispatch_summary = f"{dispatch_summary} (shared_artifacts: {', '.join(shared_artifacts['linked'])})"
        dispatch_recorded: set[str] = set()

        def dispatch_observed() -> None:
            # Idempotent PER ATTEMPT: the pre-spawn recovery below must not
            # double-record a dispatch the launch callback already observed, and a
            # retry must still record its own, so the live view switches to the
            # fresh attempt instead of holding the previous failure.
            if attempt_id in dispatch_recorded:
                return
            dispatch_recorded.add(attempt_id)
            # One decision claim can cover bounded process retries; each attempt
            # still receives its own worker_dispatch observation below.
            if clarification is not None and len(dispatch_recorded) == 1:
                record_answer_redispatch(paths, clarification)
            append_journal_observation(paths, {
                'target_type': 'run', 'target_id': run_ref, 'run_id': run_ref,
                'event': 'worker_dispatch', 'attempt_id': attempt_id, 'status': 'observed',
                'summary': dispatch_summary, 'worker_ref': unit_id,
                'worktree_ref': str(worktree), 'runtime_profile': owner})
        if not getattr(runner, 'accepts_launch', False):
            dispatch_observed()
        started_at = utc_now()
        started_clock = time.monotonic()
        stderr_tail = ""
        owner_host = pi_family_host() or "" if owner == "pi-family-runtime" else ""
        # Which account this owner's CLI is configured as, read once here from that
        # CLI's own config file and redacted on the way out. Read at spawn rather
        # than at failure time because the failure is what makes it interesting and
        # by then the operator may already have switched: without the tag recorded
        # beside the limit, "wait for the reset" is the only recovery omh can offer,
        # including to the operator for whom that window no longer applies. No
        # token or key is read, and an unreadable file is an empty tag.
        account_tag = observed_account_tag(owner)
        # Written BEFORE the spawn and cleared in `finally`. This call blocks for
        # the whole unit, so the dispatching process cannot report on itself; the
        # marker is what lets ANOTHER session see that this unit is running and
        # compute its elapsed time. Marker failures never block a dispatch.
        # One dict for the unit's whole lifetime: the pid recorded after the spawn
        # and the progress evidence written from each stdout snapshot both update
        # it in place, so no later write erases what an earlier one recorded.
        marker_fields: dict[str, str] = {
            "owner": owner,
            "owner_host": owner_host,
            "model": routed_model,
            "reasoning_effort": routed_effort,
            "run_ref": run_ref,
            "worktree": str(worktree),
            "started_at": started_at,
        }
        _write_inflight(paths, fanout_id, unit_id, marker_fields)
        # Holds the evidence across snapshots. Opened here rather than beside the
        # on_output wiring below so the post-exit record has one to finalize even
        # when the runner never accepted the snapshot hook at all.
        progress_observer = _UnitProgressObserver(paths, fanout_id, unit_id, marker_fields)
        spawn_kwargs: dict[str, Any] = {}
        # One entry per FAILED attempt, each carrying why it did or did not lead to
        # another one. An empty list means the unit succeeded first try.
        retry_decisions: list[dict[str, Any]] = []
        attempt = 0
        capture = FanoutOutput(known_secrets=known_secrets)
        failure_diagnostic = None
        session_fields: dict[str, object] = {}
        capacity_trip: CapacityTrip | None = None

        def diagnostic(phase: str, reason: str, code: int | None, source: str):
            return build_failure_diagnostic(
                fanout_id=fanout_id, unit_id=unit_id, run_ref=run_ref, owner=owner,
                attempt_id=attempt_id, worktree_ref=str(worktree), base_sha=base_sha,
                observed_revision=None, phase=phase, reason=reason, returncode=code,
                exit_code_source=source, streams=capture.streams())

        # Best-effort HUD row for this unit: opened inside the same try whose
        # finally below closes it, so the row can never outlive the process it
        # describes -- opening it BEFORE the try left a window (a Ctrl-C during
        # the stagger sleep just below, in particular) where the binding was on
        # disk but the finally that closes it never ran, orphaning a live row for
        # up to its freshness window. See _open_fanout_progress_binding.
        progress_binding = _open_fanout_progress_binding(
            paths,
            run_ref=run_ref,
            owner=owner,
            worktree=worktree,
            started_at=started_at,
            routed_model=routed_model,
            routed_effort=routed_effort,
            title=unit_title,
            external=executor_spec is not None,
        )
        if getattr(runner, "accepts_on_spawn", False):
            # The signal-safe runner hands back the live process so the marker
            # carries the real group-leader pid the fanout reaper verifies
            # against; injected test runners keep the plain protocol.
            def _record_pid(process: subprocess.Popen) -> None:
                nonlocal progress_binding
                if getattr(runner, 'accepts_launch', False):
                    dispatch_observed()
                marker_fields["pid"] = str(process.pid)
                _write_inflight(paths, fanout_id, unit_id, marker_fields)
                progress_binding = _record_fanout_progress_pid(paths, progress_binding, process.pid)

            spawn_kwargs["on_spawn"] = _record_pid
        if getattr(runner, "accepts_on_output", False):
            # Mid-run token telemetry for the unit's HUD row, from the stdout
            # captured so far. Same opt-in marker pattern as accepts_on_spawn:
            # injected plain-protocol test runners never see the kwarg. Wired
            # once, outside the attempt loop: the reporter's own throttle is
            # per-unit, so a retry keeps reporting into the same row rather
            # than opening a second one.
            def _replace_binding(updated: dict[str, Any]) -> None:
                nonlocal progress_binding
                progress_binding = updated

            telemetry_reporter = _live_unit_telemetry_reporter(
                paths,
                owner=owner,
                routed_model=routed_model,
                routed_effort=routed_effort,
                title=unit_title,
                binding_ref=lambda: progress_binding,
                binding_set=_replace_binding,
            )

            def _observe_snapshot(stdout_snapshot: str) -> None:
                # The same snapshot answers two different questions: how many
                # tokens the unit has spent (the HUD row) and whether its work
                # is moving at all (the marker). The progress verdict goes
                # first: it is the one a supervisor acts on, and the telemetry
                # reporter's own throttle can swallow a whole poll.
                progress_observer.observe(stdout_snapshot)
                telemetry_reporter(stdout_snapshot)

            spawn_kwargs["on_output"] = _observe_snapshot
        confinement_command = owner_command(argv) if executor_spec is None and confinement is not None and argv else None
        if confinement_command is not None:
            spawn_kwargs["confinement_command"] = confinement_command
        while True:
            attempt += 1
            output_tail = ""
            stdout_text = ""
            stderr_tail = ""
            if attempt > 1:
                previous_path = sidecar_path
                predecessor_attempt_id = attempt_id
                attempt_id = str(uuid4())
                sidecar_path = intake_root / f"{attempt_id}.json" if fanout_id else None
                if previous_path is not None and sidecar_path is not None:
                    assembled = _assemble_prompt(sidecar_path, clarification)
                    prompt = assembled.text
                if executor_spec is not None:
                    # A retry gets a fresh private scratch and prompt file; an
                    # earlier attempt's is never reused or inherited.
                    if not refresh_executor_scratch():
                        return _external_declaration_refusal(unit_id, run_ref, owner, "executor_file_transport_unavailable")
                    argv = dispatch_argv()
                    if argv is None:
                        return _external_declaration_refusal(unit_id, run_ref, owner,
                            executor_refusal.get("reason", "executor_file_transport_unavailable"))
                elif previous_path is not None and sidecar_path is not None:
                    argv = dispatch_argv()
                    assert argv is not None  # Same previously admitted owner and route.
                    argv = with_codex_fenced_sandbox(session_argv(argv), owner, confinement)
                    if confinement is not None:
                        spawn_kwargs['confinement_command'] = owner_command(argv)
                if not getattr(runner, 'accepts_launch', False):
                    dispatch_observed()
            launch_workspace = (observe_session_workspace(str(worktree), confinement=confinement)
                                if session_capability is not None or file_export_capability is not None
                                else None)
            decoder = SessionDecoder(session_capability) if session_capability is not None else None
            admission_observer = CodexAdmissionObserver()
            admission_binding = AdmissionBinding(owner, fanout_id, unit_id, run_ref, attempt,
                base_sha, str(worktree), invocation_id, attempt_id)
            source = codex_admission_source(session_capability, capacity_sources)
            launch_context = launch_gate.context(admission_binding, support=CODEX_ADMISSION_SUPPORT if source else None)
            if getattr(runner, 'accepts_launch', False):
                spawn_kwargs['launch'] = launch_context.launch
            session_binding = (SessionBinding(fanout_id, unit_id, run_ref, attempt_id,
                session_contract_digest, str(worktree.resolve()), launch_workspace.incarnation,
                base_sha, launch_workspace.head, predecessor_attempt_id)
                if launch_workspace is not None and session_contract_digest else None)
            telemetry = {}
            def observe_native(stream: str, event: dict[str, object]) -> None:
                admission_observer.observe(stream, event)
                if stream != 'stdout' or decoder is None:
                    return
                decoder.observe(event, event_ref=f'stdout:{decoder.event_count + 1}')
                if event.get('parent_tool_use_id') is None and event.get('type') == (
                        'turn.completed' if owner == 'codex' else 'result'):
                    telemetry.clear()
                    telemetry.update(native_unit_telemetry(owner, event))
            protocol = ('codex' if owner == 'codex' else 'claude') if (
                session_capability is not None and session_capability.protocol is not None) else 'plain'
            capture = FanoutOutput(protocol=protocol, observer=observe_native, known_secrets=known_secrets)
            failure_diagnostic = None
            binary_capture = bool(getattr(runner, 'accepts_output_capture', False))
            if binary_capture:
                spawn_kwargs['output_capture'] = capture
            exit_code = 1
            if health_events is not None and attempt > 1:
                health_events.queued(
                    unit_id,
                    dependencies=tuple(str(dep) for dep in unit.get("depends_on", []) or []),
                    resource_class=owner,
                    retry=attempt - 1,
                )
            # Real spawns only (the same seam as the pid hook): stagger this
            # unit's start so the first dispatch of the fanout writes the
            # provider prompt cache the byte-identical sibling preambles read.
            # Inside the loop, so a retry is spaced from its siblings too.
            if spawn_stagger is not None and "on_spawn" in spawn_kwargs:
                spawn_stagger.reserve()
            if health_events is not None and attempt > 1:
                health_events.started(unit_id, retry=attempt - 1)
            # The declared resume fragment is spent by THIS attempt's launch. A
            # transient retry inside the same repair therefore starts fresh
            # instead of forking the same conversation a second time.
            if isinstance(executor_resume.get("id"), str):
                executor_resume["used"] = True
            try:
                if executor_spec is not None:
                    spawn_kwargs["confinement_command"] = checked_external_command()
                    if getattr(runner, "accepts_launch", False):
                        # Recheck after the admission lock, immediately at Popen.
                        spawn_kwargs["checked_command"] = checked_external_command
                completed = runner(
                    argv,
                    cwd=str(worktree),
                    # The lineage stamp goes in at the Popen boundary, not into
                    # the dispatcher's own environment: an agent CLI that reads
                    # its instructions and reaches for `omh coding fanout
                    # dispatch` refuses on the depth it inherits here.
                    env={**child_env, 'RUST_LIB_BACKTRACE': '0'} if source is not None else child_env,
                    text=True,
                    capture_output=True,
                    timeout=timeout,
                    **spawn_kwargs,
                )
                exit_code = int(getattr(completed, "returncode", 1))
                if not binary_capture:
                    raw_stdout = getattr(completed, 'stdout', None)
                    if isinstance(raw_stdout, str):
                        telemetry = parse_unit_telemetry(owner, raw_stdout)
                    capture.feed_legacy('stdout', raw_stdout)
                    capture.feed_legacy('stderr', getattr(completed, 'stderr', None))
                    del raw_stdout
                del completed
                if source is not None and (session_capability is None or
                        observe_session_binary(source.resolved_path) != session_capability.binary_identity):
                    source = None
                if source is not None and binary_capture and 'launch' in spawn_kwargs:
                    launch_gate.observe_source(source)
                receipt = admission_observer.receipt(capture, binding=admission_binding, source=source,
                    returncode=exit_code, process_started=binary_capture and 'launch' in spawn_kwargs,
                    fresh_exec=bool(argv and len(argv) > 2 and argv[1] == 'exec' and '--json' in argv
                                    and not any(part in ('resume', 'review', 'fork', '--resume', '--fork') for part in argv[2:-1])),
                    artifact_observed=sidecar_path is not None and sidecar_path.exists())
                capacity_trip = launch_context.reject(receipt, process_started=True,
                    returncode=exit_code, implementation_started=False) if receipt is not None else None
                output_tail = capture.error_window('stdout')
                stderr_tail = capture.error_window('stderr')
                if exit_code != 0:
                    failure_diagnostic = diagnostic(
                        'worker', capture.sandbox_refusal() or 'nonzero', exit_code, 'process')
            except _ExternalFenceLost:
                return _unfenced_unit_refusal(unit_id, run_ref, owner, attempt_id, worktree, filesystem_confinement)
            except CapacityBlocked as exc:
                entry = _capacity_entry(paths, unit, admission_binding, exc.trip,
                                        worktree_created=True, contract_digest=session_contract_digest,
                                        confinement=confinement)
                if retry_decisions:
                    entry['prior_attempts'] = retry_decisions
                return entry
            except FileNotFoundError:
                capture.finish_pending()
                # No spawn callback ran, so a launch-gated runner has not
                # recorded this attempt's dispatch yet; the result below needs it.
                dispatch_observed()
                exit_code, output_tail = 127, f"{argv[0]} not found on PATH"
                failure_diagnostic = diagnostic('launch', 'missing_binary', None, 'not_observed')
            except subprocess.TimeoutExpired as exc:
                if not binary_capture:
                    capture.feed_legacy('stdout', exc.output, complete=False)
                    capture.feed_legacy('stderr', exc.stderr, complete=False)
                capture.finish_pending()
                exit_code, output_tail = 124, f"unit timed out after {timeout}s"
                stderr_tail = capture.error_window('stderr')
                failure_diagnostic = diagnostic('timeout', 'deadline', None, 'not_observed')
            except OSError:
                capture.finish_pending()
                dispatch_observed()  # Spawn faulted before the launch callback.
                exit_code, output_tail = 1, 'spawn failed'
                failure_diagnostic = diagnostic('launch', 'spawn_error', None, 'not_observed')
            except Exception:
                capture.finish_pending()
                dispatch_observed()  # A pre-spawn dispatcher fault owns this attempt too.
                failure_diagnostic = diagnostic('dispatcher', 'internal_error', None, 'not_observed')
                append_journal_observation(paths, {
                    'target_type': 'run', 'target_id': run_ref, 'run_id': run_ref,
                    'event': 'failed', 'status': 'failed', 'summary': 'Dispatcher observer failed',
                    'worker_ref': unit_id, 'runtime_profile': owner, 'attempt_id': attempt_id,
                    'failure_diagnostic': failure_diagnostic})
                if decoder is not None and session_binding is not None:
                    # A complete ID event remains historical even when a later
                    # observer faults. No end revision means no resume instruction.
                    append_journal_observation(paths, {
                        'target_type': 'run', 'target_id': run_ref, 'run_id': run_ref,
                        'event': 'executor_session_observed', 'status': 'observed',
                        'worker_ref': unit_id, 'runtime_profile': owner, 'attempt_id': attempt_id,
                        'worktree_ref': str(worktree),
                        'executor_session': decoder.receipt(session_binding).to_dict()})
                export_path = executor_session_file.get("path")
                if (file_export_capability is not None and session_binding is not None
                        and isinstance(export_path, Path) and executor_scratch is not None):
                    # A file this attempt already wrote is still historical; no
                    # end revision means no resume instruction. Only the
                    # builder's own validation refusal is absorbed, because the
                    # observer fault below is the error worth reporting.
                    try:
                        export_receipt = build_file_export_receipt(
                            capability=file_export_capability, binding=session_binding,
                            observation=observe_session_export(export_path, scratch_fd=executor_scratch.fd), end_head=None,
                            resume_reason=("fresh_retry" if attempt > 1 else
                                           str(executor_resume.get("reason") or "not_a_repair")))
                    except ValueError:
                        export_receipt = None
                    if export_receipt is not None:
                        append_journal_observation(paths, {
                            'target_type': 'run', 'target_id': run_ref, 'run_id': run_ref,
                            'event': 'executor_session_observed', 'status': 'observed',
                            'worker_ref': unit_id, 'runtime_profile': owner, 'attempt_id': attempt_id,
                            'worktree_ref': str(worktree),
                            'executor_session': export_receipt.to_dict()})
                raise
            stdout_text = capture.take_final_text()
            session_fields = {}
            if decoder is not None and session_binding is not None:
                # Only decoded stdout identity events can conflict with a UUID.
                # Ordinary non-JSON stderr is not a session event. Shared budget
                # loss is conservative because later candidate frames may be lost.
                if any(issue in capture.issues for issue in ('event_limit', 'frame_limit', 'depth_limit')):
                    decoder.invalidate_capture()
                complete_capture = all(stream['original_bytes'] is not None for stream in capture.streams())
                end_workspace = observe_session_workspace(str(worktree), confinement=confinement)
                receipt = decoder.receipt(session_binding,
                    end_head=end_workspace.head if end_workspace is not None and complete_capture else None)
                session_fields = {'executor_session': receipt.to_dict()}
                if end_workspace is not None and end_workspace.recovery_snapshot is not None:
                    session_fields['session_recovery_snapshot'] = end_workspace.recovery_snapshot
                append_journal_observation(paths, {
                    'target_type': 'run', 'target_id': run_ref, 'run_id': run_ref,
                    'event': 'executor_session_observed', 'status': 'observed',
                    'worker_ref': unit_id, 'runtime_profile': owner, 'attempt_id': attempt_id,
                    'worktree_ref': str(worktree), **session_fields})
            export_path = executor_session_file.get("path")
            if (file_export_capability is not None and session_binding is not None
                    and isinstance(export_path, Path) and executor_scratch is not None):
                # This executor's only session evidence is the file it wrote.
                # Digest it here, before the scratch dir is removed; the body
                # is hashed, never read into the record or kept under `.omh`.
                export_workspace = observe_session_workspace(str(worktree), confinement=confinement)
                export_receipt = build_file_export_receipt(
                    capability=file_export_capability,
                    binding=session_binding,
                    observation=observe_session_export(export_path, scratch_fd=executor_scratch.fd),
                    end_head=export_workspace.head if export_workspace is not None else None,
                    resume_reason=("fresh_retry" if attempt > 1 else
                                   str(executor_resume.get("reason") or "not_a_repair")),
                )
                session_fields = {'executor_session': export_receipt.to_dict(),
                                  'executor_session_status': export_receipt.state}
                append_journal_observation(paths, {
                    'target_type': 'run', 'target_id': run_ref, 'run_id': run_ref,
                    'event': 'executor_session_observed', 'status': 'observed',
                    'worker_ref': unit_id, 'runtime_profile': owner, 'attempt_id': attempt_id,
                    'worktree_ref': str(worktree), **session_fields})
            # Export observation belongs to the attempt, even when its Git result is refused.
            if executor_spec is not None:
                history_refusal = _external_history_refusal(unit_git_runner, worktree, base_sha)
                if history_refusal:
                    return {"unit_id": unit_id, "run_ref": run_ref, "owner": owner,
                            "status": "failed", "failure_kind": FAILURE_KIND_CAPABILITY_GATE,
                            "reason_code": history_refusal, "reason": history_refusal,
                            "attempt_id": attempt_id, "worktree_path": str(worktree),
                            **session_fields, **_dispatch_status_ladder()}
            if failure_diagnostic is not None:
                append_journal_observation(paths, {
                    'target_type': 'run', 'target_id': run_ref, 'run_id': run_ref,
                    'event': 'worker_result', 'status': 'failed', 'summary': 'Worker attempt failed',
                    'worker_ref': unit_id, 'runtime_profile': owner, 'attempt_id': attempt_id,
                    'failure_diagnostic': failure_diagnostic})
            if health_events is not None:
                health_events.finished(
                    unit_id,
                    terminal_status="succeeded" if exit_code == 0 else "failed",
                    retry=attempt - 1,
                )
            if exit_code == 0 or capacity_trip is not None:
                break
            decision = _consider_unit_retry(
                paths,
                attempt=attempt,
                exit_code=exit_code,
                output_tail=output_tail,
                stderr_tail=stderr_tail,
                sidecar_path=sidecar_path,
                worktree=worktree,
                base_sha=base_sha,
                runner=unit_git_runner,
                max_retries=max_retries,
                rng=rng,
            )
            decision['attempt_id'] = attempt_id
            retry_decisions.append(decision)
            if not decision.get("retry"):
                break
            # A retry is another real spawn and spends the run's budget like
            # any other; when the budget is gone the unit stops here with its
            # decision already recorded.
            if spawn_ledger is not None and not spawn_ledger.claim():
                decision["retry"] = False
                decision["decision"] = "spawn_ceiling_reached"
                break
            # An interrupted batch must not start a fresh attempt nobody will
            # collect -- the same rule the pool's own workers follow.
            if _INTERRUPT_FLAG.is_set():
                decision["retry"] = False
                decision["decision"] = "interrupted"
                break
            sleep(float(decision["delay_seconds"]))
    finally:
        _remove_executor_scratch(executor_scratch)
        _clear_inflight(paths, fanout_id, unit_id)
        _close_fanout_progress_binding(
            paths,
            progress_binding,
            exit_code=exit_code,
            routed_model=routed_model,
            routed_effort=routed_effort,
            title=unit_title,
            owner=owner,
            stdout_text=stdout_text,
            reported_telemetry=telemetry,
        )
    finished_at = utc_now()
    duration_seconds = round(time.monotonic() - started_clock, 3)
    limit_label = _limit_shaped_label(output_tail, stderr_tail) if exit_code != 0 else ""
    auth_label = auth_shaped_label(output_tail, stderr_tail) if exit_code != 0 else ""
    # A keyring login the fence hid (#3253) is not a rejected credential: no
    # auth cooldown, and a card that names the fence.
    credential_hidden = exit_code != 0 and bool(argv) and credential_hidden_by_fence(
        str(argv[0]),
        bus_hidden=_fence_hides_user_bus(confinement),
        auth_label=auth_label,
        output_tail=output_tail,
        stderr_tail=stderr_tail,
    )
    # One closed-enum answer per failed unit, derived once so the envelope, the
    # persisted signal, and the recovery interview cannot disagree about what
    # kind of failure this was.
    failure_kind = classify_failure_kind(
        exit_code=exit_code, limit_label=limit_label, auth_label=auth_label, credential_hidden=credential_hidden
    )
    # Auth takes the persisted signal when both shapes match, for the same
    # reason it takes the enum: a credential rejection filed as a limit would be
    # waited out forever. `limit_shaped` stays on the envelope either way, so no
    # existing consumer of that flag loses its answer.
    if failure_kind == FAILURE_KIND_AUTH_SHAPED:
        record_auth_failure_signal(
            paths, owner, run_ref=run_ref, unit_id=unit_id, pattern_label=auth_label
        )
    elif limit_label:
        _record_limit_signal(
            paths,
            owner,
            run_ref=run_ref,
            unit_id=unit_id,
            pattern_label=limit_label,
            account_tag=account_tag,
            # The literal reset phrase the provider wrote ("resets 6:10pm
            # (Asia/Seoul)"), carried for display only. Nothing converts it to
            # an instant; the elapsed answer stays the cooldown window's.
            reset_text=limit_reset_text(output_tail, stderr_tail),
        )
    elif exit_code == 0:
        # A successful dispatch to this executor is the freshest evidence the
        # provider is serving it again; a stale limit or auth signal must not
        # keep down-ranking (or vetoing) the executor forever.
        _clear_limit_signal(paths, owner)
        clear_auth_failure_signal(paths, owner)
    summary = f"unit {unit_id} exit {exit_code} after {duration_seconds}s"
    if failure_kind == FAILURE_KIND_AUTH_SHAPED:
        summary = f"auth-shaped failure ({auth_label}); {summary}"
    elif failure_kind == FAILURE_KIND_CREDENTIAL_HIDDEN:
        summary = f"credential hidden by the fence (keyring over the user D-Bus session); {summary}"
    elif limit_label:
        summary = f"limit-shaped failure ({limit_label}); {summary}"
    unit_result = _intake_unit_result(
        paths,
        runner=unit_git_runner,
        confinement=confinement,
        sidecar_path=sidecar_path,
        file_scope=unit["boundary"]["file_scope"],
        run_ref=run_ref,
        unit_id=unit_id,
        fanout_id=fanout_id,
        base_sha=base_sha,
        worktree=worktree,
        owner=owner,
        stdout_text=stdout_text,
        known_secrets=known_secrets,
    )
    input_required = (unit_result.get("result_schema_valid")
                      and unit_result.get("unit_result", {}).get("process_status") == "input_required")
    reported = gave_up(unit_result)
    succeeded = exit_code == 0 and not input_required and not reported
    test_runner = str(unit.get("task_linked_test_runner") or "")
    checks_follow = bool(run_verification and succeeded and unit_result.get("result_schema_valid"))
    if input_required:
        bind_clarification(paths, unit_result["unit_result"], {
            "fanout_id": fanout_id, "unit_id": unit_id, "run_ref": run_ref,
            "attempt_id": attempt_id, "goal_attempt_id": review_budget.attempt_id,
            "base_sha": base_sha, "contract_digest": session_contract_digest,
            "worktree_path": str(worktree),
        }, confinement=confinement)
    append_journal_observation(paths, {
        "target_type": "run", "target_id": run_ref, "run_id": run_ref,
        "event": "worker_result", "status": "blocked" if input_required else "observed" if succeeded else "failed",
        # Read back by `_already_completed`: with this phase the attempt has no verdict before its checks do.
        "phase": "verification" if checks_follow and (test_runner or declared_verification_commands(unit)) else "",
        "summary": summary, "evidence_refs": [], "attempt_id": attempt_id,
        **({'failure_diagnostic': failure_diagnostic} if failure_diagnostic is not None else {}),
        "worker_ref": unit_id, "worktree_ref": str(worktree), "runtime_profile": owner,
    })
    if failure_diagnostic is None and not unit_result.get('result_schema_valid'):
        # A sandbox that refused the unit's writes, or never started, exits 0
        # with no result: name that cause instead of the missing result (#2471).
        sandbox_refusal = capture.sandbox_refusal()
        failure_diagnostic = diagnostic('unit_result', sandbox_refusal or 'malformed_result', exit_code, 'process')
        append_journal_observation(paths, {
            'target_type': 'run', 'target_id': run_ref, 'run_id': run_ref,
            'event': 'unit_result_invalid', 'status': 'failed',
            'summary': _SANDBOX_REFUSAL_SUMMARIES.get(sandbox_refusal, 'Unit return contract unavailable or invalid'),
            'worker_ref': unit_id, 'runtime_profile': owner, 'attempt_id': attempt_id,
            'failure_diagnostic': failure_diagnostic})
    # Both rungs below it must already hold: a unit whose process failed has
    # nothing to verify, and one whose sidecar did not validate has not yet
    # reported what it did. Runs before the ladder is built, so the journal
    # event it may append is visible to `_unit_verification_is_observed`.
    verification: dict[str, Any] = {}
    if run_verification and exit_code == 0 and test_runner and unit_result.get("scope_failed"):
        # Intake already rejected the diff. Keep the declared check's failure
        # visible without building a graph or executing anything in that tree.
        verification = _unresolved_task_verification(unresolved_task_linked_postcondition(
            test_runner, "the committed diff did not pass the file scope check"
        ))
    elif checks_follow:
        verification_task = f"{unit_id}:verification"
        producer_revision = str(unit_result["producer_head_sha"])
        if health_events is not None:
            health_events.queued(
                verification_task,
                dependencies=(unit_id,),
                resource_class="verification",
                phase="verification",
                revision=producer_revision,
            )
            health_events.started(verification_task, phase="verification")
        def verification_failed(check_capture: FanoutOutput, reason: str,
                                code: int | None, source: str) -> None:
            nonlocal failure_diagnostic
            failure_diagnostic = build_failure_diagnostic(
                fanout_id=fanout_id, unit_id=unit_id, run_ref=run_ref, owner=owner,
                attempt_id=attempt_id, worktree_ref=str(worktree), base_sha=base_sha,
                observed_revision=producer_revision, phase='verification', reason=reason,
                returncode=code, exit_code_source=source, streams=check_capture.streams())
            append_journal_observation(paths, {
                'target_type': 'run', 'target_id': run_ref, 'run_id': run_ref,
                'event': 'failed', 'phase': 'verification', 'status': 'failed',
                'summary': 'Dispatcher verification failed', 'worker_ref': unit_id,
                'runtime_profile': owner, 'attempt_id': attempt_id,
                'failure_diagnostic': failure_diagnostic})

        # Which check failed and how, captured only for a unit that declared a
        # repair budget: the repair loop's trigger reads it, nothing else does.
        observed_check_failures: list[dict[str, Any]] = []

        def check_failed(command: str, reason: str, code: int | None, source: str) -> None:
            observed_check_failures.append(observed_check_failure(command, reason, code, source))

        repair_enabled = declared_max_repair_attempts(unit) > 0
        # The task-linked postcondition joins the declared checks as one more
        # dispatcher-run command, so its exit status moves the same ladder.
        # One the dispatcher could not resolve fails closed: nothing runs and
        # no observation is appended.
        verification_unit: Mapping[str, Any] = unit
        task_linked: dict[str, Any] | None = None
        if test_runner:
            task_linked = _task_linked_postcondition(
                unit_git_runner, worktree, base_sha=base_sha, head_sha=producer_revision, test_runner=test_runner
            )
            if task_linked["command"]:
                verification_unit = {
                    **unit,
                    "verification_commands": [*declared_verification_commands(unit), task_linked["command"]],
                }
        if task_linked is not None and task_linked["status"] == "not_resolved":
            verification = _unresolved_task_verification(task_linked)
        else:
            verification = _run_unit_verification(
                paths,
                verification_unit,
                run_ref=run_ref,
                unit_id=unit_id,
                worktree=worktree,
                owner=owner,
                runner=runner,
                child_env=verification_environment.environment,
                fanout_id=fanout_id,
                wave_width=verification_wave_width,
                execution_gate=verification_execution_gate,
                confinement=confinement,
                environment_policy=environment_policy,
                on_failure=verification_failed, known_secrets=known_secrets,
                on_check_failure=check_failed if repair_enabled else None,
            )
            if task_linked is not None:
                verification["task_linked_postcondition"] = task_linked
        if observed_check_failures:
            verification["verification_observed_failures"] = observed_check_failures
        if health_events is not None:
            health_events.finished(
                verification_task,
                terminal_status="succeeded" if verification.get("verification_status") == "passed" else "failed",
                reused=any(
                    isinstance(row, Mapping) and bool(row.get("reused"))
                    for row in verification.get("verification_checks", [])
                ),
                phase="verification",
            )
    # A reproduction unit's own receipt, beside (never inside) its ordinary
    # verification: the command it declares has to exit NONZERO to count, so it
    # cannot ride the check rows whose failure moves the ladder to failed.
    reproduction: dict[str, Any] | None = None
    if unit.get("kind") == REPRODUCTION_UNIT_KIND:
        reproduction = _observe_reproduction(
            paths,
            unit,
            ready=checks_follow,
            run_verification=run_verification,
            run_ref=run_ref,
            unit_id=unit_id,
            worktree=worktree,
            owner=owner,
            runner=runner,
            child_env=verification_environment.environment,
            confinement=confinement,
            environment_policy=environment_policy,
            known_secrets=known_secrets,
            attempt_id=attempt_id,
            observed_revision=str(unit_result.get("producer_head_sha") or ""),
        )
    diagnostics: dict[str, object] = {}
    if diagnostic_engine is not None and diagnostic_engine.settings.enabled:
        producer_head = _observed_clean_producer_head(unit_git_runner, worktree)
        diagnostics = run_post_green_diagnostics(
            diagnostic_engine,
            owner=owner,
            workspace_id=f"{fanout_id}:{unit_id}",
            workspace_path=str(worktree),
            baseline_revision=base_sha,
            end_revision=producer_head or "",
            verification_passed=verification.get("verification_status") == "passed",
            producer_evidence=(
                producer_head is not None
                and producer_head == unit_result.get("producer_head_sha")
            ),
        ) or {}
    # The ladder's own two rungs, read once so the envelope and the unit state
    # below it cannot disagree about what was observed.
    result_schema_valid = bool(unit_result.get("result_schema_valid"))
    # An external executor's completion is judged from git, never from what its
    # stdout claimed: exit 0 with no clean descendant commit means the unit
    # edited nothing, however confident the output was. Built-in owners keep
    # the existing ladder untouched.
    external_no_commit = ""
    if executor_spec is not None and exit_code == 0 and not input_required:
        observed_head = _observed_clean_producer_head(unit_git_runner, worktree)
        if not observed_head or observed_head == base_sha:
            external_no_commit = _external_producer_commit_failure_reason(
                unit_git_runner, worktree, base_sha, observed_head=observed_head
            )
    succeeded = succeeded and not external_no_commit and not unit_result.get("scope_failed")
    # The journal event is sticky for the run, so an earlier attempt's pass
    # would otherwise outlive a check that failed in this one.
    verification_failed_now = verification.get("verification_status") == "failed"
    verification_observed = _unit_verification_is_observed(paths, run_ref) and not verification_failed_now
    # `unit_result_missing` is the intake path's word for "no result record
    # appeared at all", as opposed to one that appeared and failed validation.
    result_record_present = str(unit_result.get("unit_result_status", "")) != "unit_result_missing"
    progress_evidence = progress_observer.finalize(
        stdout_text, result_record_present=result_record_present
    )
    # `observed_at` and `last_new_output_at` inside the evidence are monotonic
    # readings from THIS process and mean nothing in a reader's. The
    # difference between them does, so the record carries it derived rather
    # than leaving a reader to subtract two numbers it cannot interpret.
    progress_evidence = {
        **progress_evidence,
        "stalled_for_seconds": stalled_for_seconds(progress_evidence),
    }
    # The only terminal answer, and it is the ladder's, never the exit code's:
    # a unit that exited 0 without a validated result and an observed
    # verification has not verified anything. `result_missing` is called out by
    # name because exit 0 with no record at all is the shape that used to read
    # as success everywhere.
    if input_required:
        unit_state, unit_state_reason = UNIT_STATE_AWAITING_INPUT, "parent_decision_required"
    elif reported:
        unit_state, unit_state_reason = UNIT_STATE_FAILED, reported
    elif result_schema_valid and verification_observed:
        unit_state, unit_state_reason = UNIT_STATE_VERIFIED, ""
    elif unit_result.get("scope_failed"):
        unit_state, unit_state_reason = UNIT_STATE_FAILED, "out_of_scope_files"
    elif not result_record_present:
        unit_state, unit_state_reason = UNIT_STATE_FAILED, "result_missing"
    elif not result_schema_valid:
        unit_state, unit_state_reason = UNIT_STATE_FAILED, "result_invalid"
    else:
        unit_state, unit_state_reason = _verification_unit_state(
            verification.get("verification_status"), verification_observed
        )
    result = {
        "unit_id": unit_id,
        "run_ref": run_ref,
        "owner": owner,
        "model": routed_model,
        "reasoning_effort": routed_effort,
        "status": (
            "input_required" if input_required else "completed" if succeeded else "failed"
        ),
        **((
            {"reason": external_no_commit, "failure_kind": FAILURE_KIND_CRASH}
        ) if external_no_commit else {}),
        **readiness_observation,
        "exit_code": exit_code,
        "unit_state": unit_state,
        "unit_state_reason": unit_state_reason,
        "progress": progress_evidence,
        # Which output contract this unit actually ran under, and why it was
        # not the structured one when it was not. `plain` means no token
        # counts and no session id were obtainable for the whole unit -- an
        # absence with a cause, rather than an empty token column that reads
        # like a unit which spent nothing.
        "session_protocol": (
            ("codex" if owner == "codex" else "claude")
            if session_capability is not None and session_capability.protocol is not None
            else (FILE_EXPORT_PROTOCOL if file_export_capability is not None else "plain")
        ),
        "session_protocol_reason": (
            "" if (session_capability is not None and session_capability.protocol is not None)
            or file_export_capability is not None
            else (session_capability.reason if session_capability is not None
                  else "no_session_capability_negotiated")
        ),
        "worktree_path": str(worktree),
        "filesystem_confinement": filesystem_confinement,
        "child_environment_policy": child_environment.receipt,
        "verification_environment_policy": verification_environment.receipt,
        "shared_artifacts": shared_artifacts,
        **_dispatch_status_ladder(
            process_succeeded=succeeded,
            result_schema_valid=result_schema_valid,
            unit_verification_observed=verification_observed,
        ),
        **unit_result,
        **verification,
        **({"reproduction": reproduction} if reproduction is not None else {}),
        **diagnostics,
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_seconds": duration_seconds,
    }
    if unit_result.get("scope_failed"):
        result["failure_kind"] = FAILURE_KIND_WORKSPACE_BLOCKED
    if capacity_trip is not None:
        result['status'] = 'executor_capacity_rejected'
        result['capacity'] = capacity_fields(admission_binding, capacity_trip,
            status='executor_capacity_rejected', process_started=True)
        result['capacity_lineage'] = _capacity_lineage(unit, admission_binding, session_contract_digest,
                                                       confinement=confinement)
        _record_capacity(paths, unit, result['capacity'])
    result['worktree_created'] = bool(worktree_record.get('created'))
    result['worktree_reused'] = bool(worktree_record.get('reused'))
    if account_tag:
        # Only when observed. An absent key is "no account was readable"; an
        # empty string recorded as a value would compare equal to the next
        # unreadable one and make an account switch look like no switch at all.
        result["account_tag"] = account_tag
    if owner_host:
        result["owner_host"] = owner_host
    result['attempt_id'] = attempt_id
    result['invocation_id'] = invocation_id
    result["unit_prompt"] = _unit_prompt_record(assembled)
    result.update(session_fields)
    if not session_fields:
        result['executor_session_status'] = 'not_available'
    if failure_diagnostic is not None:
        result['failure_diagnostic'] = failure_diagnostic
    result["executor_capability_snapshot"] = capability_snapshot
    result["executor_capability"] = legacy_executor_capability_projection(capability_snapshot)
    # `tokens_total` and `session_ref` were READ by `omh coding fanout brief`
    # and had no write site anywhere, so both columns always printed "unknown".
    # Only keys the executor actually reported are copied: an absent count stays
    # absent rather than becoming a zero that would read as an observation.
    for key, value in telemetry.items():
        if key in _TELEMETRY_RESULT_KEYS:
            result[key] = value
    if fingerprint_note is not None:
        key = "inventory_fingerprint" if fingerprint_note.get("source") is None else "config_fingerprint"
        result[key] = fingerprint_note
    if limit_label:
        result["limit_shaped"] = True
        result["limit_pattern"] = limit_label
    if failure_kind and capacity_trip is None:
        # Every failed envelope carries exactly one closed-enum kind, including
        # `crash` -- the fallback exists so a reader never has to infer "no kind
        # recorded" from an absent key.
        result["failure_kind"] = failure_kind
    if failure_kind == FAILURE_KIND_AUTH_SHAPED:
        result["auth_shaped"] = True
        result["auth_pattern"] = auth_label
    if failure_kind in {FAILURE_KIND_AUTH_SHAPED, FAILURE_KIND_LIMIT_SHAPED, FAILURE_KIND_CREDENTIAL_HIDDEN}:
        result["repair_card"] = build_repair_card(
            owner=owner,
            failure_kind=failure_kind,
            detail=f"unit {unit_id} exited {exit_code} on {owner} with a {failure_kind} output shape",
            # The cause-specific precondition, computed from this envelope. No
            # in-flight markers are consulted: this unit's own marker is being
            # cleared in the `finally` above, so a live-worker verdict here
            # would be about a worker that is on its way out.
            plan=recovery_plan(result, last_attempt=attempt_conditions(result)),
        )
    if retry_decisions:
        # Only when something actually failed once: a unit that succeeded on
        # its first attempt carries no retry key at all, so the presence of
        # this block is itself the signal.
        final = retry_decisions[-1]
        result["retry"] = {
            "schema_version": RETRY_POLICY_SCHEMA_VERSION,
            "attempts": attempt,
            "max_retries": max_retries,
            "final_decision": str(final.get("decision", "")),
            "decisions": retry_decisions,
            "claim_boundary": RETRY_CLAIM_BOUNDARY,
        }
        if final.get("decision") == "surfaced_for_continuation":
            # The headline of the replay-safety predicate: this unit COULD
            # have been retried and deliberately was not, because re-running
            # it from base would destroy the work its failure left behind.
            # The recovery record captured just below is how it is continued.
            result["retry_blocked_by_side_effects"] = True
    if exit_code != 0:
        # A failed unit still owns its worktree, and whatever it managed to
        # write is the only thing standing between the operator and redoing
        # the work. Capture what survived before the summary claims the unit
        # produced nothing.
        recovery = _capture_unit_recovery(
            paths,
            fanout_id=fanout_id,
            unit_id=unit_id,
            worktree=worktree,
            base_sha=base_sha,
            runner=unit_git_runner,
        )
        if recovery is not None:
            result["recovery"] = recovery
        # The existing recovery capture may add intent-to-add entries; measure the
        # final state independently after it, without trusting its old diff digest.
        if session_fields:
            snapshot = observe_session_workspace(str(worktree), confinement=confinement)
            _ = result.pop('session_recovery_snapshot', None)
            if snapshot is not None and snapshot.recovery_snapshot is not None:
                result['session_recovery_snapshot'] = snapshot.recovery_snapshot
            append_journal_observation(paths, {
                'target_type': 'run', 'target_id': run_ref, 'run_id': run_ref,
                'event': 'executor_session_observed', 'status': 'observed',
                'worker_ref': unit_id, 'runtime_profile': owner, 'attempt_id': attempt_id,
                'worktree_ref': str(worktree), 'executor_session': result['executor_session'],
                **({'session_recovery_snapshot': result['session_recovery_snapshot']}
                   if 'session_recovery_snapshot' in result else {})})
    return result


_UNIT_RESULT_TOP_LEVEL_KEYS = (
    "schema_version",
    "unit_id",
    "run_id",
    "fanout_id",
    "base_sha",
    "head_sha",
    "process_status",
    "decline_reason",
)
_UNIT_RESULT_CHECK_KEYS = (
    "command",
    "status",
    "evidence_ref",
    "reported_by",
    "observed_by",
    "observation_source",
)
_MAX_UNIT_RESULT_PATHS = 100
_MAX_UNIT_RESULT_CHECKS = 50
_MAX_UNIT_RESULT_FINDINGS = 20
_MAX_UNIT_RESULT_TEXT = 300


class _ScopeError(ValueError):
    """The committed range could not be shown to stay within the unit's frozen scope."""


def _check_committed_scope(
    runner: Callable[..., Any], worktree: Path, base: str, head: str,
    file_scope: Sequence[str], known_secrets: tuple[str, ...],
) -> None:
    """Compare Git's actual changed paths, including deletions and both sides of renames."""
    scope = tuple(PurePosixPath(entry) for entry in file_scope if entry.strip())
    if base == head or PurePosixPath(".") in scope:
        return
    changes = _git_bytes(runner, worktree, [
        "git", "diff", "--no-ext-diff", "--no-renames", "--ignore-submodules=none", "--name-only", "-z", base, head, "--",
    ])
    if changes is None or (changes and not changes.endswith(b"\0")):
        raise _ScopeError("cannot read committed paths to check boundary.file_scope")
    for raw in changes.split(b"\0"):
        if not raw:
            continue
        path = PurePosixPath(os.fsdecode(raw))
        if not any(path.is_relative_to(entry) for entry in scope):
            name = raw.decode("utf-8", "replace")
            if any(secret and secret in name for secret in known_secrets):
                name = "[redacted]"
            raise _ScopeError(f"committed path outside boundary.file_scope: {name!r}")


def _intake_unit_result(
    paths: OmhPaths,
    *,
    runner: Callable[..., Any],
    file_scope: Sequence[str],
    confinement: FanoutFilesystemConfinement | None = None,
    sidecar_path: Path | None,
    run_ref: str,
    unit_id: str,
    fanout_id: str,
    base_sha: str,
    worktree: Path,
    owner: str,
    stdout_text: str = "",
    known_secrets: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Read one unit return after process exit and classify shape, never truth.

    The sidecar file is the primary machine-read return. When a sidecar was
    contracted but the executor never wrote the file, the return protocol's
    redundant fenced ```json block is the fallback: the last fenced block in
    captured stdout goes through the same provenance, schema, and dispatch
    identity validation the sidecar gets. Only a missing sidecar with no
    fenced block at all stays `unit_result_missing`.
    """
    if sidecar_path is None or not os.path.lexists(sidecar_path):
        if sidecar_path is not None:
            fallback = _intake_stdout_unit_result(
                paths,
                stdout_text=stdout_text,
                file_scope=file_scope,
                run_ref=run_ref,
                unit_id=unit_id,
                fanout_id=fanout_id,
                base_sha=base_sha,
                worktree=worktree,
                owner=owner,
                runner=runner,
                confinement=confinement,
                known_secrets=known_secrets,
            )
            if fallback is not None:
                return fallback
        return _unit_result_failure(
            paths,
            event="unit_result_missing",
            reason=(
                "sidecar is missing"
                if sidecar_path is None
                else "sidecar is missing and stdout has no fenced json block"
            ),
            sidecar_path=None,
            run_ref=run_ref,
            unit_id=unit_id,
            worktree=worktree,
            owner=owner,
        )
    try:
        payload = read_unit_result_input(sidecar_path)
        validated = _validated_unit_result_payload(
            payload,
            unit_id=unit_id,
            run_ref=run_ref,
            fanout_id=fanout_id,
            base_sha=base_sha,
        )
        producer_head_sha = (reported_producer_head(validated, worktree, confinement=confinement)
            if validated['process_status'] == 'input_required' else _observed_clean_producer_head(runner, worktree))
        if producer_head_sha is None:
            detail = _producer_worktree_unclean_detail(runner, worktree)
            suffix = f" ({detail})" if detail else ""
            raise ValueError(f"dispatcher could not observe a clean committed producer HEAD{suffix}")
        if validated["head_sha"] != producer_head_sha:
            raise ValueError("head_sha does not match dispatcher-observed producer HEAD")
        if validated["process_status"] != "input_required":
            _check_committed_scope(runner, worktree, base_sha, producer_head_sha, file_scope, known_secrets)
        bounded = _bounded_unit_result(validated, known_secrets=known_secrets)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError, RecursionError) as exc:
        return _unit_result_failure(
            paths,
            event="unit_result_invalid",
            scope_failed=isinstance(exc, _ScopeError),
            reason=str(exc),
            sidecar_path=sidecar_path,
            run_ref=run_ref,
            unit_id=unit_id,
            worktree=worktree,
            owner=owner,
        )

    append_journal_observation(
        paths,
        {
            "target_type": "run",
            "target_id": run_ref,
            "run_id": run_ref,
            "event": "unit_result_validated",
            "status": "observed",
            "summary": f"fanout unit result shape validated for {unit_id}",
            "worker_ref": unit_id,
            "worktree_ref": str(worktree),
            "runtime_profile": owner,
            "evidence_refs": [],
        },
    )
    return {
        "unit_result_status": "unit_result_validated",
        "result_schema_valid": True,
        "unit_result_source": "sidecar",
        "producer_head_sha": producer_head_sha,
        "unit_result": bounded,
    }


def _stdout_fenced_json_blocks(stdout_text: str) -> list[str]:
    """Bodies of fenced ```json blocks in stdout, in order of appearance.

    A deliberately plain line scan: a block opens on a line that is exactly
    ```json (after strip) and closes on the next line that is exactly ```.
    An unclosed trailing block is dropped rather than guessed at.
    """
    blocks: list[str] = []
    body: list[str] | None = None
    for line in stdout_text.splitlines():
        stripped = line.strip()
        if body is None:
            if stripped == "```json":
                body = []
        elif stripped == "```":
            blocks.append("\n".join(body))
            body = None
        else:
            body.append(line)
    return blocks


# Shared parsing contract; retain the original internal callable identity.
stdout_fenced_json_blocks = _stdout_fenced_json_blocks


def _intake_stdout_unit_result(
    paths: OmhPaths,
    *,
    runner: Callable[..., Any],
    file_scope: Sequence[str],
    confinement: FanoutFilesystemConfinement | None = None,
    stdout_text: str,
    run_ref: str,
    unit_id: str,
    fanout_id: str,
    base_sha: str,
    worktree: Path,
    owner: str,
    known_secrets: tuple[str, ...] = (),
) -> dict[str, Any] | None:
    """Fallback intake from the fenced stdout block when the sidecar is absent.

    Returns None when stdout carries no fenced ```json block (the caller then
    reports `unit_result_missing`). The report protocol says the final report
    ENDS with the block, so the last one is the return; it faces exactly the
    validation the sidecar faces, and a block that fails it is reported as
    `unit_result_invalid` rather than silently ignored.
    """
    blocks = _stdout_fenced_json_blocks(stdout_text)
    if not blocks:
        return None
    try:
        payload = json.loads(blocks[-1])
        validated = _validated_unit_result_payload(
            payload,
            unit_id=unit_id,
            run_ref=run_ref,
            fanout_id=fanout_id,
            base_sha=base_sha,
        )
        producer_head_sha = (reported_producer_head(validated, worktree, confinement=confinement)
            if validated['process_status'] == 'input_required' else _observed_clean_producer_head(runner, worktree))
        if producer_head_sha is None:
            detail = _producer_worktree_unclean_detail(runner, worktree)
            suffix = f" ({detail})" if detail else ""
            raise ValueError(f"dispatcher could not observe a clean committed producer HEAD{suffix}")
        if validated["head_sha"] != producer_head_sha:
            raise ValueError("head_sha does not match dispatcher-observed producer HEAD")
        if validated["process_status"] != "input_required":
            _check_committed_scope(runner, worktree, base_sha, producer_head_sha, file_scope, known_secrets)
        bounded = _bounded_unit_result(validated, known_secrets=known_secrets)
    except (ValueError, TypeError, RecursionError) as exc:
        return _unit_result_failure(
            paths,
            event="unit_result_invalid",
            scope_failed=isinstance(exc, _ScopeError),
            reason=f"stdout fenced json block (sidecar missing): {exc}",
            sidecar_path=None,
            run_ref=run_ref,
            unit_id=unit_id,
            worktree=worktree,
            owner=owner,
        )
    append_journal_observation(
        paths,
        {
            "target_type": "run",
            "target_id": run_ref,
            "run_id": run_ref,
            "event": "unit_result_validated",
            "status": "observed",
            "summary": (
                f"fanout unit result shape validated for {unit_id} "
                "from stdout fenced json block (sidecar missing)"
            ),
            "worker_ref": unit_id,
            "worktree_ref": str(worktree),
            "runtime_profile": owner,
            "evidence_refs": [],
        },
    )
    return {
        "unit_result_status": "unit_result_validated",
        "result_schema_valid": True,
        "unit_result_source": "stdout_fenced_block",
        "producer_head_sha": producer_head_sha,
        "unit_result": bounded,
    }


def _validated_unit_result_payload(
    payload: Any,
    *,
    unit_id: str,
    run_ref: str,
    fanout_id: str,
    base_sha: str,
) -> dict[str, Any]:
    """One validation ladder for both return lanes (sidecar and stdout block)."""
    if isinstance(payload, Mapping):
        # Enforce executor provenance before the general shape validator,
        # so even an internally inconsistent laundering attempt receives
        # the intake contract's stable checks[i].reported_by error.
        _validate_executor_sidecar_checks(payload)
    validated = validate_unit_result(payload)
    if validated["process_status"] == "input_required" and validated["input_required"]["affected_unit_ids"] != [unit_id]:
        raise ClarificationError("affected_unit_ids outside reporting unit authority")
    _validate_unit_result_identity(
        validated,
        unit_id=unit_id,
        run_ref=run_ref,
        fanout_id=fanout_id,
        base_sha=base_sha,
    )
    return validated


def _validate_unit_result_identity(
    validated: Mapping[str, Any],
    *,
    unit_id: str,
    run_ref: str,
    fanout_id: str,
    base_sha: str,
) -> None:
    expected = {
        "unit_id": unit_id,
        "run_id": run_ref,
        "fanout_id": fanout_id,
        "base_sha": base_sha,
    }
    for field, expected_value in expected.items():
        reported_value = validated.get(field)
        if reported_value != expected_value:
            raise ValueError(f"{field} does not match dispatch identity")


def _validate_executor_sidecar_checks(validated: Mapping[str, Any]) -> None:
    for index, row in enumerate(validated.get("checks", [])):
        if not isinstance(row, Mapping):
            continue
        if (
            row.get("reported_by") != "executor"
            or row.get("observed_by") is not None
            or row.get("observation_source") is not None
        ):
            raise ValueError(
                f"checks[{index}].reported_by must be 'executor' and dispatcher-owned "
                "observed_by/observation_source must be null in an executor-written sidecar"
            )


def _unit_result_failure(
    paths: OmhPaths,
    *,
    event: str,
    scope_failed: bool = False,
    reason: str,
    sidecar_path: Path | None,
    run_ref: str,
    unit_id: str,
    worktree: Path,
    owner: str,
) -> dict[str, Any]:
    # Validator field paths are useful; offending untrusted values are not.
    bounded_reason = redact_metadata_text(reason.split('; got ', 1)[0], limit=_MAX_UNIT_RESULT_TEXT)
    append_journal_observation(
        paths,
        {
            "target_type": "run",
            "target_id": run_ref,
            "run_id": run_ref,
            "event": event,
            "status": "observed",
            "summary": f"fanout unit result {event.removeprefix('unit_result_')} for {unit_id}: "
            f"{bounded_reason}",
            "worker_ref": unit_id,
            "worktree_ref": str(worktree),
            "runtime_profile": owner,
            "evidence_refs": [],
        },
    )
    result: dict[str, Any] = {
        "unit_result_status": event,
        "result_schema_valid": False,
    }
    if event == "unit_result_invalid":
        result["unit_result_error"] = bounded_reason
    if scope_failed:
        result["scope_failed"] = True
    return result


def _bounded_unit_result(validated: Mapping[str, Any], *,
                         known_secrets: tuple[str, ...] = ()) -> dict[str, Any]:
    """Allowlist and size-bound sidecar fields before summary persistence."""
    bounded: dict[str, object] = {
        key: redact_metadata_text(str(validated.get(key, "")), limit=_MAX_UNIT_RESULT_TEXT)
        for key in _UNIT_RESULT_TOP_LEVEL_KEYS if key in validated
    }
    # Executor-authored free text cannot be proven to be a path/command rather
    # than a prompt or source body. Preserve report shape and provenance, not
    # those bodies. Actual changed paths remain independently observed recovery.
    if 'input_required' in validated:
        request = validated['input_required']
        text = json.dumps(request)
        if any(secret and secret in text for secret in known_secrets):
            raise ClarificationError("input_required contains private dispatch content")
        bounded['input_required'] = request
    bounded['changed_paths'] = [
        'reported-path-withheld'
        for _value in list(validated.get('changed_paths', []))[:_MAX_UNIT_RESULT_PATHS]
    ]
    bounded["checks"] = [
        {
            key: (
                'executor-command-withheld' if key == 'command'
                else None if key == 'evidence_ref' or row.get(key) is None
                else redact_metadata_text(str(row.get(key)), limit=_MAX_UNIT_RESULT_TEXT)
            )
            for key in _UNIT_RESULT_CHECK_KEYS
        }
        for row in list(validated.get("checks", []))[:_MAX_UNIT_RESULT_CHECKS]
        if isinstance(row, Mapping)
    ]
    bounded['findings'] = [
        _safe_report_text(str(value), known_secrets)
        for value in list(validated.get('findings', []))[:_MAX_UNIT_RESULT_FINDINGS]
    ]
    if 'schema_error' in validated:
        bounded['schema_error'] = _safe_report_text(str(validated['schema_error']), known_secrets)
    return validate_unit_result(bounded)


def _safe_report_text(text: str, known_secrets: tuple[str, ...]) -> str:
    capture = FanoutOutput(known_secrets=known_secrets)
    capture.feed_legacy('stdout', text)
    return capture.streams()[0]['text']


# One unit's salvage report is a few dozen paths at most; past that the list
# stops being a recovery aid and starts being a second copy of the diff.
_MAX_RECOVERY_PATHS = 50
RECOVERY_SCHEMA_VERSION = "fanout_unit_recovery/v1"
RECOVERY_CLAIM_BOUNDARY = (
    "A recovery record measures what a failed unit left in its worktree. It is not verification, review, "
    "or evidence that the captured work is correct, complete, or safe to merge."
)


def _capture_unit_recovery(
    paths: OmhPaths,
    *,
    fanout_id: str,
    unit_id: str,
    worktree: Path,
    base_sha: str,
    runner: Callable[..., Any],
) -> dict[str, Any] | None:
    """Metadata for whatever a failed unit left behind, or None when unmeasurable.

    Metadata only, on purpose: the changed paths, how many lines moved, and the
    size and SHA-256 of the diff that carries them. The diff itself is hashed
    and dropped — it stays in the unit worktree, which is the one place it is
    already allowed to live.

    Capture never raises. A unit that failed must not fail differently because
    the salvage probe did.
    """
    # Each argv is spelled with a literal subcommand, never `["git", verb]`:
    # INVARIANT 3 in tests/test_handoff_safety_contract_enforcement.py resolves
    # git verbs statically and fails closed on a runtime one.
    #
    # Git discovery walks UP from cwd, and a unit worktree is a sibling of the
    # repo root. If the unit destroyed its own `.git` link, an unguarded write
    # here would land in whatever repository encloses the parent directory —
    # possibly the operator's. Confirm the worktree is its own toplevel before
    # writing anything, so the allowlist's "never the operator's repository"
    # claim is checked rather than asserted.
    toplevel = _git_text(runner, worktree, ["git", "rev-parse", "--show-toplevel"])
    if toplevel is None or not _same_directory(toplevel.strip(), worktree):
        return _capture_failed("the unit worktree no longer resolves as its own git toplevel")
    # `git diff` does not see untracked files, and a failed unit's brand-new
    # files are the most common thing worth salvaging. `add -N` records the
    # paths without staging content, which both completes the measurement and
    # makes the `recover_with` command below actually produce a full patch.
    # It respects .gitignore, so build output stays out of the report.
    untracked_measured = _git_text(runner, worktree, ["git", "add", "-N", "--", "."]) is not None
    # Bytes, not text. `-z` deliberately disables git's C-quoting so paths are
    # emitted raw, and decoding them through the host locale (cp1252 on the
    # enforcing Windows job) silently rewrites a non-ASCII filename into
    # mojibake the operator then cannot find. Decoded strictly as UTF-8 below,
    # which is what git records paths as.
    numstat_bytes = _git_bytes(runner, worktree, ["git", "diff", "--numstat", "-z", base_sha])
    # Captured as BYTES, never decoded. A partial file in a non-UTF-8 encoding
    # is ordinary debris in a failed unit, and `text=True` would raise
    # UnicodeDecodeError straight through this function and abort the whole
    # dispatch. Hashing raw bytes also makes the digest describe what git
    # actually emits, rather than a decode/re-encode round trip through
    # whatever the host locale happens to be.
    patch_bytes = _git_bytes(runner, worktree, ["git", "diff", base_sha])
    if numstat_bytes is None or patch_bytes is None:
        return _capture_failed("git refused to diff the unit worktree against the dispatch base")
    paths_changed, lines_changed = _parse_numstat(numstat_bytes.decode("utf-8", "surrogateescape"))
    if not untracked_measured and not paths_changed and not patch_bytes:
        # `add -N` writes the index, which a fence carrying no git paths refuses
        # even on a worktree nobody touched. An empty porcelain status is a
        # complete answer that writes nothing: no tracked change and no created
        # file. Without it an untouched worktree would read as unmeasured, and
        # a transient failure there would never be retried.
        status = _git_text(runner, worktree, ["git", "status", "--porcelain=v1", "--untracked-files=all"])
        if status is not None and not status.strip():
            return {
                "schema_version": RECOVERY_SCHEMA_VERSION,
                "outcome": "no_changes",
                "claim_boundary": RECOVERY_CLAIM_BOUNDARY,
            }
    if not untracked_measured:
        # `add -N` failed, so anything the unit CREATED is invisible to
        # `git diff`. Whatever the tracked diff shows, this record cannot make
        # the completeness promise its `recover_with` command advertises, and a
        # partial answer an operator acts on is worse than an honest refusal.
        # `tracked_paths_seen` says the worktree is not empty so nobody deletes
        # it on the strength of this record.
        failed = _capture_failed(
            "git add -N failed, so files the unit created could not be measured; "
            "the tracked diff alone is not a complete patch"
        )
        failed["tracked_paths_seen"] = len(paths_changed)
        return failed
    if not paths_changed and not patch_bytes:
        return {
            "schema_version": RECOVERY_SCHEMA_VERSION,
            "outcome": "no_changes",
            "claim_boundary": RECOVERY_CLAIM_BOUNDARY,
        }
    record: dict[str, Any] = {
        "schema_version": RECOVERY_SCHEMA_VERSION,
        "outcome": "recovery_available",
        "unit_id": unit_id,
        "base_sha": base_sha,
        "worktree_path": str(worktree),
        "paths_changed": len(paths_changed),
        "lines_changed": lines_changed,
        "paths": paths_changed[:_MAX_RECOVERY_PATHS],
        "paths_truncated": len(paths_changed) > _MAX_RECOVERY_PATHS,
        "diff_bytes": len(patch_bytes),
        "diff_sha256": sha256(patch_bytes).hexdigest(),
        "recover_with": f"git -C {shlex.quote(str(worktree))} diff {shlex.quote(base_sha)}",
        "claim_boundary": RECOVERY_CLAIM_BOUNDARY,
    }
    if fanout_id:
        from .fanout_artifacts import fanout_unit_recovery_path, write_fanout_unit_recovery

        try:
            # The ref goes INTO the record before it is serialized. Writing
            # first and assigning after left the on-disk file missing a key the
            # summary's copy carried, so two shapes advertised the same
            # schema_version and a consumer reading the documented path got a
            # KeyError.
            record["recovery_ref"] = str(fanout_unit_recovery_path(paths, fanout_id, unit_id))
            write_fanout_unit_recovery(paths, fanout_id, unit_id, record)
        except (OSError, ValueError):
            # Same posture as the in-flight marker: a persistence failure is
            # reported by omission, never by losing the unit result.
            record["recovery_ref"] = ""
    return record


def _capture_failed(reason: str) -> dict[str, Any]:
    """A recovery record that reports the probe could not answer.

    Distinct from `no_changes` on purpose: "the unit left nothing" and "I could
    not tell" lead an operator to opposite actions.
    """
    return {
        "schema_version": RECOVERY_SCHEMA_VERSION,
        "outcome": "capture_failed",
        "reason": reason,
        "claim_boundary": RECOVERY_CLAIM_BOUNDARY,
    }


def _same_directory(reported: str, worktree: Path) -> bool:
    if not reported:
        return False
    try:
        return Path(reported).resolve(strict=False) == worktree.resolve(strict=False)
    except OSError:
        return False


def _workspace_preflight_refusal(
    unit_id: str, run_ref: str, owner: str, attempt_id: str, workspace_preflight: dict[str, Any],
) -> dict[str, Any]:
    """A blocked workspace preflight, as the unit's setup-phase refusal.

    `worktree_failed` rather than a new status word: the closed status
    vocabulary is a wire contract external wrappers gate on, and this IS a
    setup-phase failure of the worktree. `reason_code` is what separates "the
    worktree could not be created" from "the worktree was created and cannot be
    worked in"; `workspace_preflight` carries which check failed and why. The
    worktree is left exactly as it is -- the repair happens at the preparation
    step, on what is on disk.
    """
    return {
        "unit_id": unit_id,
        "run_ref": run_ref,
        "owner": owner,
        "status": "worktree_failed",
        "attempt_id": attempt_id,
        "reason_code": "workspace_preflight_blocked",
        "failure_kind": FAILURE_KIND_WORKSPACE_BLOCKED,
        "unit_state": workspace_preflight_unit_state(workspace_preflight),
        "workspace_preflight": workspace_preflight,
        "reason": workspace_preflight_reason(workspace_preflight),
        **_dispatch_status_ladder(),
    }


def _unfenced_unit_refusal(
    unit_id: str, run_ref: str, owner: str, attempt_id: str, worktree: Path, receipt: Mapping[str, object],
) -> dict[str, Any]:
    """No proven fence and no `--allow-unconfined`: refused before anything runs in the worktree.

    The spawn would run the owner CLI with the operator's full write access
    (#1982), and a reused worktree's probes would run git the unit configured
    (#1999). The same setup-phase shape as a workspace preflight blocker: the
    next attempt on this host inherits the same missing fence, and only a host
    with a backend or the operator's `--allow-unconfined` clears it.
    """
    reason_code = str(receipt.get("reason_code") or "sandbox_command_not_fenced")
    return {
        "unit_id": unit_id,
        "run_ref": run_ref,
        "owner": owner,
        "status": "worktree_failed",
        "attempt_id": attempt_id,
        "reason_code": "filesystem_confinement_unavailable",
        "failure_kind": FAILURE_KIND_WORKSPACE_BLOCKED,
        "unit_state": UNIT_STATE_PERMISSION_BLOCKED,
        "worktree_path": str(worktree),
        "filesystem_confinement": receipt,
        "reason": (
            f"no filesystem write fence could be proven for this unit ({reason_code}), so it was not "
            "spawned; pass --allow-unconfined to run it with the operator's full write access"
        ),
        **_dispatch_status_ladder(),
    }


def _fenced_dispatcher_runner(
    runner: Callable[..., Any], confinement: FanoutFilesystemConfinement | None, worktree: Path
) -> Callable[..., Any]:
    """Runner for what the dispatcher itself runs in a unit worktree the unit has written.

    Git takes its configuration from the worktree it runs in, and the unit owns
    that worktree, so a dispatcher git call there is not the dispatcher's own
    code alone (#1990). With an enforced fence, every call whose cwd is the unit
    worktree is wrapped in that same fence, and a call that cannot be wrapped
    raises rather than running outside it: the git helpers report that as a
    failed read. That includes a cwd BELOW the worktree, which the fence cannot
    keep (bwrap starts every command at the worktree itself). A call whose cwd
    is outside the worktree passes through. A wrapped call has no network and
    only the environment git needs (#2035): every caller here runs git to read
    or measure the worktree, which needs neither. Where the operator let the
    unit run unfenced (`--allow-unconfined`), a call in the worktree runs
    unfenced too, but still with only that environment: the worktree is the
    unit's either way. With no confinement at all (an injected runner), the
    runner is returned unchanged.
    """
    if confinement is None:
        return runner
    fenced_cwd = worktree.resolve()
    enforced = confinement.receipt.get("enforced") is True

    def run(argv: Sequence[str], **kwargs: Any) -> Any:
        cwd = kwargs.get("cwd")
        if cwd is None:
            return runner(argv, **kwargs)
        resolved = Path(cwd).resolve()
        if resolved != fenced_cwd and not resolved.is_relative_to(fenced_cwd):
            return runner(argv, **kwargs)
        if not enforced:
            return runner(argv, **{**kwargs, "env": dispatcher_git_environment(None, kwargs.get("env"))})
        fenced = confinement.dispatcher_git_command(argv, kwargs.get("env")) if resolved == fenced_cwd else None
        if fenced is None:
            raise OSError("the command could not be placed inside the unit's write fence")
        command, environment = fenced
        return runner(argv, confinement_command=command, **{**kwargs, "env": environment})

    return run


def _git_text(runner: Callable[..., Any], worktree: Path, argv: list[str]) -> str | None:
    """Decoded stdout of one git command in the unit worktree, or None on failure.

    Callers pass the complete argv, subcommand included, so the verb stays a
    literal at every construction site. Decoding is lenient: this is used for
    git's own structured output (paths, refs), where an undecodable byte
    should degrade one field rather than abort a dispatch.
    """
    try:
        completed = runner(
            argv, cwd=str(worktree), text=True, errors="replace", capture_output=True, timeout=60
        )
        # Inside the try: a runner that reports a non-numeric returncode makes
        # `int(...)` raise TypeError, which would escape this "never raises"
        # helper exactly the way UnicodeDecodeError used to.
        if int(getattr(completed, "returncode", 1)) != 0:
            return None
        stdout = getattr(completed, "stdout", "") or ""
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        return None
    return stdout if isinstance(stdout, str) else stdout.decode("utf-8", "replace")


def _git_bytes(runner: Callable[..., Any], worktree: Path, argv: list[str]) -> bytes | None:
    """Raw stdout of one git command, undecoded, or None on failure.

    Used for the patch: it may contain any byte sequence a failed unit wrote,
    and decoding it would both risk raising and make any digest describe the
    round trip rather than git's actual output.
    """
    try:
        completed = runner(argv, cwd=str(worktree), capture_output=True, timeout=60)
        if int(getattr(completed, "returncode", 1)) != 0:
            return None
        stdout = getattr(completed, "stdout", b"") or b""
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        return None
    return stdout if isinstance(stdout, bytes) else str(stdout).encode("utf-8", "surrogateescape")


def _parse_numstat(numstat: str) -> tuple[list[str], int]:
    """Sorted changed paths and total moved lines from `git diff --numstat -z`.

    `-z` is what makes this parseable: it NUL-terminates records and turns off
    the C-quoting that would otherwise mangle a path containing a tab or a
    quote. Binary files report `-` for both counts; they still count as a
    changed path and contribute no lines.

    A rename or copy emits an empty path field followed by two more records —
    the old path then the new one. Both are counted, because both are things
    the operator has to reconcile.
    """
    tokens = numstat.split("\0")
    paths_changed: list[str] = []
    lines_changed = 0
    index = 0
    while index < len(tokens):
        record = tokens[index]
        index += 1
        # Split on the first two tabs only. `-z` emits the path raw, so a
        # filename containing a tab would otherwise be truncated at it.
        fields = record.split("\t", 2)
        if len(fields) < 3:
            continue
        added, removed, path = fields[0], fields[1], fields[2]
        for count in (added, removed):
            if count.isdigit():
                lines_changed += int(count)
        if path:
            paths_changed.append(path)
            continue
        # Rename/copy: the next two tokens are the old and new paths.
        for offset in (0, 1):
            if index + offset < len(tokens) and tokens[index + offset]:
                paths_changed.append(tokens[index + offset])
        index += 2
    return sorted(set(paths_changed)), lines_changed


def _ensure_unit_run(paths: OmhPaths, unit: Mapping[str, Any], owner: str) -> None:
    run_ref = str(unit.get("run_ref", unit.get("unit_id", "")))
    run_path = paths.runtime_runs_dir / run_ref / RUN_FILE
    if run_path.exists():
        return
    create_run(
        paths,
        {
            "run_id": run_ref,
            "skill": "fanout-unit",
            "harness": "coding-handling",
            "trigger": f"fanout:dispatch:{unit.get('unit_id')}",
            "privacy": "metadata_only",
            "inputs_summary": f"fanout unit {unit.get('unit_id')} owned by {owner}",
            "outputs_summary": "local dispatch bridge run",
            "verification_summary": "observed via journal worker_dispatch/worker_result events",
        },
    )


def _stored_rows(paths: OmhPaths, fanout_id: str) -> dict[str, dict[str, Any]]:
    """The stored row of each unit's newest attempt, which is its verdict."""
    from .fanout_artifacts import fanout_dispatch_summary_path

    summary = read_json_object_result(fanout_dispatch_summary_path(paths, fanout_id))[0] if fanout_id else None
    rows = {str(row.get("unit_id", "")): row for row in (summary or {}).get("units", []) if isinstance(row, dict)}
    for row in rows.values():
        if row.get("process_succeeded") and gave_up(row):  # Up to 1.0.12 exit 0 outranked the unit's own word.
            row.update(_dispatch_status_ladder(result_schema_valid=True), status="failed",
                       unit_state=UNIT_STATE_FAILED, unit_state_reason=gave_up(row))
    return rows


def _already_completed(paths: OmhPaths, unit: Mapping[str, Any], row: Mapping[str, Any], *, blocked: bool) -> bool:
    """Whether the unit's newest attempt ended, and not in a failure (#3978).

    Its stored row says so. Until the dispatcher has stored one, the journal does: behind the attempt's result stands
    a failure, or that its checks passed, or nothing. Nothing is not known, so not completed, when checks were to follow.
    """
    if not blocked and (row.get("unit_state") == UNIT_STATE_FAILED or row.get("status") in {"failed", "worktree_failed"}):
        return False
    try:
        events = show_run(paths, str(unit.get("run_ref", "")), history_limit=None)["journal_events"]
    except (OSError, ValueError, KeyError):
        return False
    failed, checked = set(), False
    for event in reversed(events):
        name, attempt = event.get("event"), event.get("attempt_id")
        if name in {"failed", "unit_result_invalid"}:
            failed.add(attempt)
        elif name == "unit_verification_observed":
            checked = True
        elif name in {"worker_result", "executor_result_observed"}:
            return event.get("status") == "observed" and (blocked or bool(attempt) and row.get("attempt_id") == attempt or (
                attempt not in failed and (checked or event.get("phase") != "verification")))
        elif name in {"worker_dispatch", "executor_dispatch_observed"}:
            return False
    return False


def _dependency_satisfied(result: dict[str, Any] | None) -> bool:
    if result is None or _dependency_failed(result):
        return False
    # dry_run_planned satisfies dependencies so a --dry-run renders the full
    # plan; live dispatch only advances on an observed exit-0 result.
    return (
        result.get("status") in {"completed", "already_completed", "dry_run_planned"}
        or bool(result.get("process_succeeded"))
    )


def _dependency_failed(result: dict[str, Any] | None) -> bool:
    if result is None:
        return False
    if result.get("verification_status") == "failed" or (result.get("repair") or {}).get("status") == REPAIR_STATE_BLOCKED:
        return True
    return result.get("status") in {
        "capability_snapshot_invalid",
        OWNER_PROFILE_RENAMED,
        "failed",
        "input_required",
        "blocked_by_dependency",
        "environment_not_ready",
        # A cancelled dependency produced nothing a dependent can build on. It
        # is admitted as a prerequisite by neither this predicate's opposite
        # (`_dependency_satisfied`, which requires an observed exit-0) nor by
        # any other path, and naming it here is what lets the dependent say
        # WHICH unit it is waiting on rather than blocking on nothing.
        *CANCELLED_UNIT_STATUSES,
        *CAPACITY_STATUSES,
        "executor_not_ready",
        "unsupported_for_local_dispatch",
        "worktree_failed",
        "not_selected",
        "review_dispatch_budget_exhausted",
        # A vetoed spawn never ran, so a dependent must block on it exactly as
        # it would on an unready executor -- admitting the dependent would run
        # it against work that does not exist.
        COOLDOWN_STATUS_AUTH,
        COOLDOWN_STATUS_LIMIT,
    } and not result.get("process_succeeded")


def _blocked(
    unit: Mapping[str, Any],
    results: Mapping[str, dict[str, Any]],
    *,
    reproduction_held: Sequence[str] = (),
) -> dict[str, Any]:
    deps = [str(dep) for dep in unit.get("depends_on", []) or []]
    capacity_deps = [dep for dep in deps if str((results.get(dep) or {}).get('status', '')) in CAPACITY_STATUSES]
    cancelled_deps = [
        dep
        for dep in deps
        if str((results.get(dep) or {}).get("status", "")) in CANCELLED_UNIT_STATUSES
    ]
    # A dependent held behind a cancelled unit is not held behind a defect. The
    # two read the same in a rollup that has only `blocked_by_dependency`, and
    # they call for different next steps: one waits on a fix, the other waits on
    # a decision to re-dispatch.
    entry = _skipped(
        unit,
        'blocked_by_capacity_dependency' if capacity_deps else
        UNIT_STATUS_BLOCKED_BY_CANCELLED_DEPENDENCY if cancelled_deps else "blocked_by_dependency",
    )
    # A finished reproduction that did not release the hold is named beside
    # the failed dependencies: it did not fail, but a dependent cannot build on
    # it, and `reproduction_not_observed` says which receipt is missing.
    held = [str(dep) for dep in reproduction_held]
    failed = [dep for dep in deps if _dependency_failed(results.get(dep)) or dep in held]
    # A dependency stuck in a non-terminal verdict (for example
    # model_choice_required) is neither satisfied nor failed; the entry must
    # still name what it was waiting on rather than blocking on nothing.
    entry["blocked_on"] = failed or [
        dep for dep in deps if not _dependency_satisfied(results.get(dep))
    ]
    entry['blocked_reasons'] = {dep: ('reproduction_not_observed' if dep in held else
        'awaiting_input' if (results.get(dep) or {}).get('status') == 'input_required' else
        'capacity' if dep in capacity_deps else
        'cancelled' if dep in cancelled_deps else 'failure') for dep in entry['blocked_on']}
    return entry


def _skipped(
    unit: Mapping[str, Any],
    status: str,
    *,
    process_succeeded: bool = False,
    unit_verification_observed: bool = False,
) -> dict[str, Any]:
    return {
        "unit_id": str(unit["unit_id"]),
        "run_ref": str(unit.get("run_ref", "")),
        "owner": str(unit.get("owner") or "choose"),
        "status": status,
        **_dispatch_status_ladder(
            process_succeeded=process_succeeded,
            unit_verification_observed=unit_verification_observed,
        ),
    }


def _skipped_completed(paths: OmhPaths, unit: Mapping[str, Any]) -> dict[str, Any]:
    return _skipped(unit, "already_completed", process_succeeded=True,
                    unit_verification_observed=_unit_verification_is_observed(paths, str(unit.get("run_ref", unit["unit_id"]))))


def _resume_note(decision: Mapping[str, Any]) -> dict[str, Any]:
    note: dict[str, Any] = {
        "action": str(decision.get("action", "")),
        "prior_state": str(decision.get("prior_state", "")),
        "reason": str(decision.get("reason", "")),
    }
    carried = decision.get("carry_forward")
    if isinstance(carried, Mapping):
        # A held unit is recorded in THIS run's summary as a skip, which on its
        # own would journal as "never attempted" and make the next resume
        # re-dispatch exactly what this one refused to. The prior journal row
        # rides along so the verdict survives every further resume.
        note["carry_forward"] = dict(carried)
    return note


def _resume_hold(
    paths: OmhPaths,
    unit: Mapping[str, Any],
    decision: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    """The skip entry for a unit a resume plan holds back, or None to dispatch.

    Held units reuse the existing skip vocabulary rather than inventing a
    status: a succeeded unit reads `already_completed` so it keeps satisfying
    its dependents, and a refused replay reads `not_selected` so its dependents
    stay blocked. The `resume` block is what says which of the two it was and
    why. Nothing else runs for a held unit -- no readiness probe, no worktree,
    no spawn, and above all no progress binding, so the live telemetry reporter
    never reports a unit this run did not actually run.
    """
    if decision is None or str(decision.get("action", "")) not in RESUME_HOLD_ACTIONS:
        return None
    if str(decision.get("action", "")) == RESUME_HOLD_SUCCEEDED:
        entry = _skipped_completed(paths, unit)
    else:
        entry = _skipped(unit, "not_selected")
    entry["resume"] = _resume_note(decision)
    carried = decision.get('carry_forward')
    if isinstance(carried, Mapping):
        if carried.get('terminal_state') == 'input_required':
            entry['status'] = 'input_required'
            entry['attempt_id'] = carried.get('attempt_id')
        capacity = read_capacity_fields(carried)
        if capacity:
            entry.update(capacity)
            entry['status'] = carried['status']
            entry['attempt_id'] = carried['attempt_id']
            capacity_record = capacity['capacity']
            assert isinstance(capacity_record, Mapping)
            entry['invocation_id'] = capacity_record['invocation_id']
            for key in ('blocked_on', 'blocked_reasons', 'planned_worktree_path', 'worktree_path', 'worktree_created', 'depends_on'):
                if key in carried:
                    entry[key] = carried[key]
    return entry


def _worktree_path(repo_root: Path, unit_id: str) -> Path:
    return repo_root.parent / f"{repo_root.name}-fanout-{unit_id}"


def _fence_hides_user_bus(confinement: FanoutFilesystemConfinement | None) -> bool:
    """Whether this unit ran inside an enforced fence that hid the user D-Bus session (#3253)."""
    return (
        confinement is not None
        and confinement.receipt.get("enforced") is True
        and user_session_bus_hidden(confinement.selected)
    )


def _limit_shaped_label(output_tail: str, stderr_tail: str) -> str:
    haystack = f"{output_tail}\n{stderr_tail}".casefold()
    for label, pattern in _LIMIT_SHAPED_PATTERNS:
        if pattern in haystack:
            return label
    return ""


def _record_limit_signal(
    paths: OmhPaths,
    owner: str,
    *,
    run_ref: str,
    unit_id: str,
    pattern_label: str,
    account_tag: str = "",
    reset_text: str = "",
) -> None:
    """Persist one owner's limit observation, with the account it happened under.

    `account_tag` and `reset_text` are written only when they were observed: an
    empty tag is "nothing readable named an account", and recording it as a
    value would let a later comparison read two unknowns as the same account.
    `last_limit_signal_for_profile` copies every stored key, so both reach the
    readiness advisory without a second reader.
    """

    def _update(state: dict[str, Any]) -> dict[str, Any]:
        state["schema_version"] = EXECUTOR_LIMIT_SIGNALS_SCHEMA_VERSION
        profiles = state.setdefault("profiles", {})
        profiles[owner] = {
            "last_limit_shaped_at": utc_now(),
            "run_ref": run_ref,
            "unit_id": unit_id,
            "pattern_label": pattern_label,
            **({"account_tag": account_tag} if account_tag else {}),
            **({"reset_text": reset_text} if reset_text else {}),
        }
        state["claim_boundary"] = EXECUTOR_LIMIT_SIGNALS_CLAIM_BOUNDARY
        return state

    try:
        locked_json_update(paths.executor_limit_signals_path, _update, private=True)
    except (OSError, TimeoutError):
        # An advisory that cannot be written must never abort the dispatch —
        # losing the whole summary over a lock timeout would be worse than
        # missing one ranking hint.
        pass


def _clear_limit_signal(paths: OmhPaths, owner: str) -> None:
    if not paths.executor_limit_signals_path.exists():
        return

    def _update(state: dict[str, Any]) -> dict[str, Any]:
        profiles = state.get("profiles")
        if isinstance(profiles, dict):
            profiles.pop(owner, None)
        return state

    try:
        locked_json_update(paths.executor_limit_signals_path, _update, private=True)
    except (OSError, TimeoutError):
        pass
