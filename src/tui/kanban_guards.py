"""Fail-closed native guard & capability probe for Hermes Kanban mutations.

This module is the OMH-side contract layer for Lanes D, E, and F.  It never
writes to SQLite directly, never falls back to ``--force`` or preflight-only
checks, and never retries on unknown/timeout outcomes.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import json
import shutil
import subprocess
from typing import Any

CONTRACT_VERSION = "hermes-kanban-operator-preconditions-v1"
EXPECTED_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class OperationCapability:
    action: str
    guarded: bool
    atomic_comment: bool = False
    post_commit_worker_signal: bool = False
    supports_bulk: bool = False


@dataclass(frozen=True)
class CapabilityProbe:
    supported: bool
    contract: str = ""
    schema_version: int = 0
    revision_algorithm: str = ""
    operations: Mapping[str, OperationCapability] = field(default_factory=dict)
    unsupported: Mapping[str, str] = field(default_factory=dict)
    reason: str = ""

    def supports(self, action: str) -> bool:
        if not self.supported:
            return False
        op = self.operations.get(action)
        return bool(op and op.guarded)

    def refusal_reason(self, action: str) -> str | None:
        if not self.supported:
            return self.reason or "Host Hermes CLI does not support atomic operator preconditions."
        if action in self.unsupported:
            return self.unsupported[action]
        op = self.operations.get(action)
        if op is None or not op.guarded:
            return f"Action {action!r} is not supported as a guarded operation on this Hermes host."
        return None


@dataclass(frozen=True)
class PreconditionPin:
    expected_status: str | None = None
    expected_revision: str | None = None
    expected_claim: str | None = None
    expected_parents: tuple[str, ...] = ()

    def is_empty(self) -> bool:
        return (
            self.expected_status is None
            and self.expected_revision is None
            and self.expected_claim is None
            and not self.expected_parents
        )

    def to_cli_flags(self) -> list[str]:
        flags: list[str] = []
        if self.expected_status is not None:
            flags.extend(["--expected-status", self.expected_status])
        if self.expected_revision is not None:
            flags.extend(["--expected-revision", self.expected_revision])
        if self.expected_claim is not None:
            flags.extend(["--expected-claim", self.expected_claim])
        if self.expected_parents:
            flags.extend(["--expected-parents", ",".join(self.expected_parents)])
        flags.append("--json")
        return flags

    @classmethod
    def from_snapshot(cls, snapshot: Mapping[str, Any]) -> PreconditionPin:
        status = snapshot.get("status")
        revision = snapshot.get("revision")
        claim_lock = snapshot.get("claim_lock")
        run_id = snapshot.get("current_run_id")
        if run_id is not None:
            claim = f"run:{run_id}"
        elif claim_lock or snapshot.get("claimed") or snapshot.get("worker_pid"):
            claim = "claimed"
        else:
            claim = "none"
        raw_parents = snapshot.get("parents") or ()
        parents = tuple(str(p) for p in raw_parents if p)
        return cls(
            expected_status=str(status) if status is not None else None,
            expected_revision=str(revision) if revision is not None else None,
            expected_claim=claim,
            expected_parents=parents,
        )


@dataclass(frozen=True)
class TypedReceipt:
    ok: bool
    outcome: str
    action: str
    board: str
    task_id: str
    message: str
    conflict_code: str | None = None
    before: Mapping[str, Any] | None = None
    after: Mapping[str, Any] | None = None
    db_committed: bool | None = None
    comment_written: bool | None = None
    worker_signal: Any = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    @property
    def is_conflict(self) -> bool:
        return self.outcome in ("conflict", "not_found")

    @property
    def is_unknown(self) -> bool:
        return self.outcome == "unknown"

    @property
    def is_partial(self) -> bool:
        return self.outcome == "partial"

    @classmethod
    def from_payload(
        cls,
        payload: Mapping[str, Any],
        *,
        action: str,
        board: str,
        task_id: str,
    ) -> TypedReceipt:
        side = payload.get("side_effects")
        if not isinstance(side, Mapping):
            side = {}
        db_committed = side.get("db_committed")
        comment_written = side.get("comment_written")
        worker_signal = side.get("worker_signal")
        ok = bool(payload.get("ok"))
        raw_outcome = str(payload.get("outcome") or ("applied" if ok else "refused"))
        conflict_code = payload.get("conflict_code")
        if not ok and raw_outcome == "applied":
            raw_outcome = "refused"
        if (
            db_committed is True
            and isinstance(worker_signal, Mapping)
            and worker_signal.get("status") in ("error", "failed", "timeout")
        ):
            raw_outcome = "partial"
            ok = False
        extra = payload.get("extra")
        return cls(
            ok=ok,
            outcome=raw_outcome,
            action=str(payload.get("action") or action),
            board=str(payload.get("board") or board),
            task_id=str(payload.get("task_id") or task_id),
            message=str(payload.get("message") or ""),
            conflict_code=str(conflict_code) if conflict_code is not None else None,
            before=payload.get("before") if isinstance(payload.get("before"), Mapping) else None,
            after=payload.get("after") if isinstance(payload.get("after"), Mapping) else None,
            db_committed=db_committed if isinstance(db_committed, bool) else None,
            comment_written=comment_written if isinstance(comment_written, bool) else None,
            worker_signal=worker_signal,
            extra=extra if isinstance(extra, Mapping) else {},
        )


def parse_capabilities_payload(raw: str) -> CapabilityProbe:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return CapabilityProbe(
            supported=False,
            reason=f"Host Hermes capabilities probe returned invalid JSON: {exc}",
        )
    if not isinstance(data, Mapping):
        return CapabilityProbe(
            supported=False,
            reason="Host Hermes capabilities probe did not return a JSON object.",
        )
    contract = str(data.get("contract") or "")
    schema_version = int(data.get("schema_version") or 0)
    if contract != CONTRACT_VERSION or schema_version != EXPECTED_SCHEMA_VERSION:
        return CapabilityProbe(
            supported=False,
            contract=contract,
            schema_version=schema_version,
            reason=(
                f"Incompatible Hermes guard contract: got {contract!r} v{schema_version}, "
                f"expected {CONTRACT_VERSION!r} v{EXPECTED_SCHEMA_VERSION}."
            ),
        )
    raw_ops = data.get("operations")
    if not isinstance(raw_ops, Mapping):
        return CapabilityProbe(
            supported=False,
            contract=contract,
            schema_version=schema_version,
            reason="Host Hermes capabilities probe is missing the operations map.",
        )
    ops: dict[str, OperationCapability] = {}
    unsupported: dict[str, str] = {}
    for name, spec in raw_ops.items():
        if not isinstance(spec, Mapping):
            continue
        op_name = str(name)
        supported_flag = spec.get("supported")
        guarded = bool(spec.get("guarded")) if supported_flag is not False else False
        ops[op_name] = OperationCapability(
            action=op_name,
            guarded=guarded,
            atomic_comment=bool(spec.get("atomic_comment")),
            post_commit_worker_signal=bool(
                spec.get("post_commit_worker_signal") or spec.get("worker_signal_separated")
            ),
            supports_bulk=bool(spec.get("supports_bulk")),
        )
        if (supported_flag is False or not guarded) and spec.get("reason"):
            unsupported[op_name] = str(spec["reason"])
    raw_unsupported = data.get("unsupported")
    if isinstance(raw_unsupported, Mapping):
        for name, reason in raw_unsupported.items():
            unsupported[str(name)] = str(reason)
    return CapabilityProbe(
        supported=True,
        contract=contract,
        schema_version=schema_version,
        revision_algorithm=str(data.get("revision_algorithm") or ""),
        operations=ops,
        unsupported=unsupported,
    )


class GuardedHermesClient:
    """Fail-closed CLI client for guarded Hermes Kanban mutations."""

    def __init__(
        self,
        environ: Mapping[str, str],
        *,
        kanban_home: str | None = None,
        hermes_cmd: Sequence[str] | None = None,
        timeout_s: float = 30.0,
    ) -> None:
        self.env = dict(environ)
        if kanban_home is not None:
            self.env["HERMES_KANBAN_HOME"] = kanban_home
        self.hermes_cmd = tuple(hermes_cmd) if hermes_cmd else None
        self.timeout_s = timeout_s
        self._probe: CapabilityProbe | None = None

    def _resolve_cmd(self) -> tuple[str, ...]:
        if self.hermes_cmd is not None:
            return self.hermes_cmd
        binary = shutil.which("hermes", path=self.env.get("PATH"))
        if not binary:
            raise FileNotFoundError("Hermes CLI was not found on PATH.")
        return (binary,)

    def _run_raw(self, *args: str) -> subprocess.CompletedProcess[str]:
        cmd = [*self._resolve_cmd(), "kanban", *args]
        return subprocess.run(
            cmd,
            env=self.env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=self.timeout_s,
            check=False,
        )

    def probe_capabilities(self, *, force_refresh: bool = False) -> CapabilityProbe:
        if self._probe is not None and not force_refresh:
            return self._probe
        try:
            proc = self._run_raw("capabilities", "--json")
        except FileNotFoundError as exc:
            probe = CapabilityProbe(supported=False, reason=str(exc))
            self._probe = probe
            return probe
        except subprocess.TimeoutExpired:
            return CapabilityProbe(
                supported=False,
                reason="Hermes capabilities probe timed out; guarded writes are disabled.",
            )
        except OSError as exc:
            return CapabilityProbe(
                supported=False,
                reason=f"Failed to run Hermes capabilities probe: {exc}",
            )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip().splitlines()
            msg = detail[-1][:240] if detail else f"exit code {proc.returncode}"
            probe = CapabilityProbe(
                supported=False,
                reason=f"Host Hermes CLI does not support capabilities probe ({msg}).",
            )
            self._probe = probe
            return probe
        probe = parse_capabilities_payload(proc.stdout)
        self._probe = probe
        return probe

    def show_snapshot(self, board: str, task_id: str) -> Mapping[str, Any] | None:
        try:
            proc = self._run_raw("--board", board, "show", task_id, "--json")
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode != 0:
            return None
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, Mapping) else None

    def execute_guarded(
        self,
        board: str,
        action: str,
        args: Sequence[str],
        *,
        task_id: str,
        pin: PreconditionPin,
    ) -> TypedReceipt:
        probe = self.probe_capabilities()
        refusal = probe.refusal_reason(action)
        if refusal is not None:
            return TypedReceipt(
                ok=False,
                outcome="unsupported",
                action=action,
                board=board,
                task_id=task_id,
                message=refusal,
                db_committed=False,
                comment_written=False,
            )
        if pin.is_empty():
            return TypedReceipt(
                ok=False,
                outcome="invalid_argument",
                action=action,
                board=board,
                task_id=task_id,
                message="Guarded mutation requires at least one precondition pin.",
                db_committed=False,
                comment_written=False,
            )
        try:
            argv = list(args)
            end_of_options = argv.index("--") if "--" in argv else len(argv)
            argv[end_of_options:end_of_options] = pin.to_cli_flags()
            proc = self._run_raw("--board", board, action, *argv)
        except FileNotFoundError as exc:
            return TypedReceipt(
                ok=False,
                outcome="unsupported",
                action=action,
                board=board,
                task_id=task_id,
                message=str(exc),
                db_committed=False,
                comment_written=False,
            )
        except subprocess.TimeoutExpired:
            return TypedReceipt(
                ok=False,
                outcome="unknown",
                action=action,
                board=board,
                task_id=task_id,
                message="Hermes timed out; refresh state before retrying — the write may have landed.",
                db_committed=None,
                comment_written=None,
            )
        except OSError as exc:
            return TypedReceipt(
                ok=False,
                outcome="unknown",
                action=action,
                board=board,
                task_id=task_id,
                message=f"Could not invoke Hermes ({exc}); refresh state before retrying.",
                db_committed=None,
                comment_written=None,
            )

        raw_out = proc.stdout.strip()
        if not raw_out:
            err_lines = (proc.stderr or "").strip().splitlines()
            return TypedReceipt(
                ok=False,
                outcome="unknown",
                action=action,
                board=board,
                task_id=task_id,
                message=err_lines[-1][:240] if err_lines else "Hermes returned no receipt; refresh before retrying.",
                db_committed=None,
                comment_written=None,
            )
        try:
            parsed = json.loads(raw_out)
        except json.JSONDecodeError:
            return TypedReceipt(
                ok=False,
                outcome="unknown",
                action=action,
                board=board,
                task_id=task_id,
                message="Hermes returned a non-JSON receipt; refresh before retrying.",
                db_committed=None,
                comment_written=None,
            )
        if isinstance(parsed, list):
            match = next(
                (item for item in parsed if isinstance(item, Mapping) and item.get("task_id") == task_id),
                None,
            )
            if match is None:
                return TypedReceipt(
                    ok=False,
                    outcome="unknown",
                    action=action,
                    board=board,
                    task_id=task_id,
                    message="Hermes returned no receipt for the pinned ticket; refresh before retrying.",
                    db_committed=None,
                    comment_written=None,
                )
            parsed = match
        if not isinstance(parsed, Mapping):
            return TypedReceipt(
                ok=False,
                outcome="unknown",
                action=action,
                board=board,
                task_id=task_id,
                message="Hermes returned a malformed receipt; refresh before retrying.",
                db_committed=None,
                comment_written=None,
            )
        if (parsed.get("action"), parsed.get("board"), parsed.get("task_id")) != (action, board, task_id):
            return TypedReceipt(
                ok=False,
                outcome="unknown",
                action=action,
                board=board,
                task_id=task_id,
                message="Hermes receipt did not match the pinned action and ticket; refresh before retrying.",
            )
        return TypedReceipt.from_payload(parsed, action=action, board=board, task_id=task_id)
