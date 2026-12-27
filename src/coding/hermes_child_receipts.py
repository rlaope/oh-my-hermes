"""Authenticated persisted Hermes-child observation receipts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
from typing import Final, Mapping, TypeAlias, TypeVar

from .hermes_child_arm_setup import ArmSetup, parse_arm_setup
from .hermes_child_dispatch import HermesChildObservation, is_dispatch_observation
from .hermes_child_trace import CellTrace, parse_cell_trace
from .hermes_child_evaluation import (
    HermesChildEvaluationBinding,
    parse_evaluation_binding,
    seal_evaluation_binding,
)
from .routing_observation import validate_routing_observation
from ..system.local_store import locked_json_update
from ..system.metadata_safety import require_opaque_metadata_ref
from ..system.secure_regular_file import (
    SecureFileError,
    append_bytes,
    open_regular_read,
    read_bounded,
)

JsonScalar: TypeAlias = str | int | float | bool | None
JsonValue: TypeAlias = JsonScalar | list["JsonValue"] | dict[str, "JsonValue"]
_ObservationValue = TypeVar("_ObservationValue")
_SIGNATURE_SCHEMA: Final = "hermes_child_observation_signature/v1"
_KEY_BYTES: Final = 32
_MAX_OBSERVATION_BYTES: Final = 65_536
_MAX_SIGNATURE_BYTES: Final = 4_096
_TERMINAL_STATUSES: Final = frozenset({"completed", "failed", "timed_out", "cancelled"})
_UTC_Z: Final = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$")


class ReceiptVerificationError(Exception):
    __slots__ = ("reason",)

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _ReceiptAuthority:
    pass


_AUTHORITY: Final = _ReceiptAuthority()


@dataclass(frozen=True, slots=True)
class VerifiedHermesChildReceipt:
    """Process-sealed proof that one persisted dispatch observation verified."""

    run_id: str
    claim: str
    status: str
    observed_at: str
    receipt_ref: str
    evaluation_binding: HermesChildEvaluationBinding | None
    # The signed wall-clock seconds from spawn to the terminal event, or None
    # when the observation carried none (older receipts, no process started).
    elapsed_seconds: float | None
    # The signed paired-run arm setup, or None outside paired-run evaluation.
    arm_setup: ArmSetup | None
    _authority: _ReceiptAuthority
    # The signed metadata-only cell trace (`hermes_child_trace`), or None
    # outside paired-run evaluation or when the arm home held no readable row.
    cell_trace: CellTrace | None = None

    def has_receipt_authority(self) -> bool:
        """Return whether persisted receipt verification minted this value."""
        return self._authority is _AUTHORITY


def is_verified_receipt(value: VerifiedHermesChildReceipt) -> bool:
    return value.has_receipt_authority()


def canonical_observation(observation: Mapping[str, _ObservationValue]) -> bytes:
    return json.dumps(
        observation,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")


def observation_key_open_flags() -> int:
    return os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)


def hermes_child_run_dir(omh_home: Path, run_id: str, *, create_root: bool) -> Path:
    try:
        safe_run_id = require_opaque_metadata_ref(run_id, field="run_id")
    except ValueError as exc:
        raise ReceiptVerificationError(str(exc)) from exc
    if safe_run_id in {".", ".."} or "/" in safe_run_id or "\\" in safe_run_id:
        raise ReceiptVerificationError("run_id must be a single safe opaque metadata reference")
    home = omh_home.expanduser()
    coding = home / "coding"
    root = coding / "hermes-child"
    for component in (home, coding, root):
        if component.is_symlink() or (
            component.exists() and component.resolve(strict=True) != component
        ):
            raise ReceiptVerificationError("Hermes child storage path must not contain a symlink")
    if create_root:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
    candidate = root / safe_run_id
    if (
        candidate.is_symlink()
        or (candidate.exists() and candidate.resolve(strict=True) != candidate)
        or candidate.parent != root
    ):
        raise ReceiptVerificationError("run_id resolves outside the Hermes child run directory")
    return candidate


def load_or_create_observation_key(root: Path) -> bytes:
    """Return the integrity key one OMH home shares, creating it if absent.

    Every run directory under one home signs with this key, and a paired run
    executes sibling cells on threads, so two creators reach here at once. The
    key is therefore filled in a private temporary file and published with
    ``os.link``, which makes the key name appear only once it already holds
    every byte: a concurrent reader cannot observe it short. ``os.link`` also
    fails with ``FileExistsError`` for every creator but the first, which is
    the same single-creator election ``O_EXCL`` made on the key path itself.
    ``os.replace`` publishes atomically too, but it would let a late creator
    overwrite a key an earlier one has already signed a receipt with.
    """
    key_path = root / ".observation-hmac-key"
    if not key_path.exists():
        _publish_observation_key(key_path)
    return _read_observation_key(key_path)


def _publish_observation_key(key_path: Path) -> None:
    temporary = key_path.with_name(f"{key_path.name}.{os.getpid()}-{secrets.token_hex(8)}.tmp")
    descriptor = os.open(temporary, observation_key_open_flags(), 0o600)
    try:
        try:
            append_bytes(descriptor, os.urandom(_KEY_BYTES))
        finally:
            os.close(descriptor)
        try:
            os.link(temporary, key_path)
        except FileExistsError:
            # Another creator published first. Its key is the home's key, and
            # receipts already signed with it have to keep verifying.
            pass
    finally:
        os.unlink(temporary)


def write_signed_observation(
    run_dir: Path,
    observation: Mapping[str, JsonValue],
    dispatch_observation: HermesChildObservation | None = None,
) -> dict[str, JsonValue]:
    """Sign prepared state or a process-sealed real dispatch observation.

    Returns the exact payload that was signed, so a caller can show what the
    receipt holds rather than the mapping it passed in.
    """
    payload: dict[str, JsonValue] = dict(observation)
    # Only the dispatcher's own from-disk reading fills arm_setup; a caller
    # mapping can neither supply nor keep one. The same holds for cell_trace.
    payload.pop("arm_setup", None)
    payload.pop("cell_trace", None)
    if dispatch_observation is None:
        payload.pop("evaluation_binding", None)
    claim = payload.get("claim")
    status = payload.get("status")
    if claim == "prepared" and status == "prepared" and dispatch_observation is None:
        pass
    elif (
        dispatch_observation is None
        or not is_dispatch_observation(dispatch_observation)
        or claim != "observed"
        or status != dispatch_observation.status
        or payload.get("run_id") != dispatch_observation.run_id
    ):
        raise ReceiptVerificationError(
            "observed receipts require a matching process-sealed Hermes dispatch event"
        )
    else:
        payload["observed_at"] = dispatch_observation.observed_at
        # Only the dispatcher's own clock fills elapsed time, rounded to the
        # millisecond so the signed bytes are stable; a caller mapping cannot
        # supply or keep one of its own.
        elapsed = dispatch_observation.elapsed_seconds
        payload["elapsed_seconds"] = (
            round(elapsed, 3)
            if elapsed is not None and dispatch_observation.status in _TERMINAL_STATUSES
            else None
        )
        if dispatch_observation.arm_setup is not None:
            payload["arm_setup"] = dispatch_observation.arm_setup.to_record()
        if dispatch_observation.cell_trace is not None and dispatch_observation.status in _TERMINAL_STATUSES:
            payload["cell_trace"] = dispatch_observation.cell_trace.to_record()
        context = dispatch_observation.evaluation_context
        if context is None:
            payload.pop("evaluation_binding", None)
        else:
            payload["evaluation_binding"] = seal_evaluation_binding(
                context,
                dispatch_observation.request_model,
                dispatch_observation.timeout_seconds,
            ).to_record()
    if validate_routing_observation(payload):
        raise ReceiptVerificationError("Hermes child observation is invalid")
    key = load_or_create_observation_key(run_dir.parent)
    signature = hmac.new(key, canonical_observation(payload), hashlib.sha256).hexdigest()

    def signed(stored: dict[str, JsonValue]) -> dict[str, JsonValue]:
        if claim == "prepared" and stored.get("claim") == "observed":
            raise ReceiptVerificationError(f"Hermes child run {run_dir.name} has started; its record stays, prepare another run id")
        return {**payload, "hmac_sha256": signature}

    # One file, so no reader and no crash can pair a record with another record's signature.
    locked_json_update(run_dir / "observation.json", signed, private=True)
    return payload


def load_hermes_child_receipt(
    omh_home: Path,
    run_id: str,
) -> VerifiedHermesChildReceipt:
    """Verify persisted bytes and return a process-sealed receipt."""
    run_dir = hermes_child_run_dir(omh_home, run_id, create_root=False)
    observation = read_hermes_child_observation(run_dir)
    if observation.get("claim") != "observed":
        raise ReceiptVerificationError("Hermes child observation is not the requested observed run")
    if observation.get("status") not in _TERMINAL_STATUSES:
        raise ReceiptVerificationError("Hermes child observation is not terminal")
    observed_at = observation.get("observed_at")
    if not isinstance(observed_at, str) or _UTC_Z.fullmatch(observed_at) is None:
        raise ReceiptVerificationError("Hermes child observation time must be signed UTC-Z")
    try:
        datetime.fromisoformat(observed_at.removesuffix("Z") + "+00:00")
    except ValueError as exc:
        raise ReceiptVerificationError("Hermes child observation time must be signed UTC-Z") from exc
    binding_value = observation.get("evaluation_binding")
    binding = (
        parse_evaluation_binding(binding_value)
        if binding_value is not None
        else None
    )
    if binding_value is not None and binding is None:
        raise ReceiptVerificationError("Hermes child evaluation binding is invalid")
    elapsed_value = observation.get("elapsed_seconds")
    elapsed = (
        float(elapsed_value)
        if isinstance(elapsed_value, (int, float)) and not isinstance(elapsed_value, bool)
        else None
    )
    arm_setup_value = observation.get("arm_setup")
    arm_setup = parse_arm_setup(arm_setup_value) if arm_setup_value is not None else None
    if arm_setup_value is not None and arm_setup is None:
        raise ReceiptVerificationError("Hermes child arm setup is invalid")
    cell_trace_value = observation.get("cell_trace")
    cell_trace = parse_cell_trace(cell_trace_value) if cell_trace_value is not None else None
    if cell_trace_value is not None and cell_trace is None:
        raise ReceiptVerificationError("Hermes child cell trace is invalid")
    digest = hmac.new(
        _read_observation_key(run_dir.parent / ".observation-hmac-key"),
        canonical_observation(observation) + b"\0receipt",
        hashlib.sha256,
    ).hexdigest()
    return VerifiedHermesChildReceipt(
        run_id,
        "observed",
        str(observation["status"]),
        observed_at,
        f"hermes-child:{run_id}:{digest}",
        binding,
        elapsed,
        arm_setup,
        _AUTHORITY,
        cell_trace,
    )


def read_hermes_child_observation(run_dir: Path) -> dict[str, JsonValue]:
    """Read the bounded no-follow record of this run, once its shape, its run id and its signature hold."""
    observation = _read_json_object(run_dir / "observation.json", _MAX_OBSERVATION_BYTES)
    one_file = "hmac_sha256" in observation
    signature = observation.pop("hmac_sha256", None)
    if validate_routing_observation(observation) or observation.get("run_id") != run_dir.name:
        raise ReceiptVerificationError("Hermes child observation is invalid")
    if not one_file:  # up to 7.0.0 the signature was a second file
        pair = _read_json_object(run_dir / "observation.signature.json")
        signature = pair.get("hmac_sha256") if pair.get("schema_version") == _SIGNATURE_SCHEMA and len(pair) == 2 else None
    key = _read_observation_key(run_dir.parent / ".observation-hmac-key")
    try:
        expected = hmac.new(key, canonical_observation(observation), hashlib.sha256).hexdigest()
        signed = hmac.compare_digest(signature, expected)
    except (TypeError, ValueError):  # a signature that is not ASCII text, or a value JSON cannot carry
        signed = False
    if not signed:
        raise ReceiptVerificationError("Hermes child observation signature is invalid")
    return observation


def reserve_hermes_child_run(run_dir: Path) -> None:
    """Give a run id to one dispatch, for good. Called before the spawn, so no id ever gets two children."""
    run_dir.mkdir(mode=0o700, exist_ok=True)
    try:
        (run_dir / "dispatch.reserved").touch(0o600, exist_ok=False)
    except FileExistsError as exc:
        raise ReceiptVerificationError(f"Hermes child run already exists: {run_dir.name}") from exc


def _read_json_object(path: Path, maximum: int = _MAX_SIGNATURE_BYTES) -> dict[str, JsonValue]:
    try:
        with open_regular_read(path) as descriptor:
            value = json.loads(read_bounded(descriptor, maximum).decode("utf-8"))
    except (SecureFileError, OSError, ValueError, UnicodeError, RecursionError) as exc:
        raise ReceiptVerificationError("Hermes child receipt file is unreadable") from exc
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ReceiptVerificationError("Hermes child receipt file must contain an object")
    return value


def _read_observation_key(path: Path) -> bytes:
    try:
        with open_regular_read(path) as descriptor:
            key = read_bounded(descriptor, _KEY_BYTES)
    except (SecureFileError, OSError) as exc:
        raise ReceiptVerificationError(
            "Hermes child observation integrity key could not be read"
        ) from exc
    if len(key) != _KEY_BYTES:
        # Two different faults used to share one "is invalid" message, so a
        # reader was told the key was bad when the file was merely the wrong
        # size. Report the size that was read; the key is published whole, so
        # a wrong size now means the file itself is damaged.
        raise ReceiptVerificationError(
            f"Hermes child observation integrity key is {len(key)} bytes, not {_KEY_BYTES}"
        )
    return key
