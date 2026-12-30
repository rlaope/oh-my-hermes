from __future__ import annotations

from . import runtime_paths

from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import hashlib
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Iterator
import uuid

try:
    import fcntl
except ImportError:  # pragma: no cover - absent on Windows.
    fcntl = None

try:
    import msvcrt
except ImportError:  # pragma: no cover - present only on Windows.
    msvcrt = None


PLUGIN_HOST_OBSERVATION_SCHEMA_VERSION = "omh_plugin_host_observation/v1"
PLUGIN_HOST_ACTIVE_OBSERVATION_EVENTS = ("plugin_load", "tool_call", "hook_call", "status_query")
PLUGIN_HOST_HISTORICAL_OBSERVATION_EVENTS = ("session_end", "plugin_unload")
PLUGIN_HOST_TEXT_LIMITS = {
    "host": 96,
    "session": 160,
    "source": 64,
    "tool": 96,
    "hook": 96,
    "evidence_ref": 180,
    "message": 280,
}
PLUGIN_HOST_SENSITIVE_PATTERNS = (
    "api_key",
    "apikey",
    "authorization:",
    "bearer ",
    "ghp_",
    "password",
    "private-token",
    "raw prompt",
    "secret",
    "token",
    "xoxb-",
    "xoxp-",
)
PLUGIN_HOST_OBSERVATION_CLAIM_BOUNDARY = (
    "An OMH plugin host observation is metadata supplied by a Hermes host or wrapper "
    "that observed plugin load or use. It proves only that host plugin event, not coding "
    "dispatch, implementation, verification, review, CI, merge, or unrecorded tool/hook calls."
)
_STANDALONE_OBSERVATION_LOCK = threading.Lock()
_STANDALONE_LOCK_TIMEOUT_SECONDS = 1.0
_STANDALONE_LOCK_POLL_INTERVAL = 0.001
_LOCK_BUSY_ERRNOS = frozenset(
    {errno.EACCES, errno.EAGAIN, errno.EDEADLK, getattr(errno, "EDEADLOCK", errno.EDEADLK)}
)

OBSERVATION_SCHEMA: dict[str, object] = {
    "type": "object",
    "description": "Host-supplied plugin-use metadata; never execution evidence. Models omit it.",
    "properties": {
        "host": {"type": "string"},
        "session_id": {"type": "string"},
        "evidence_ref": {"type": "string"},
        "evidence_refs": {"type": "array", "items": {"type": "string"}},
        "source": {"type": "string"},
        "message": {"type": "string", "description": "Metadata only, no raw prompts."},
    },
}


def observe_plugin_tool_call(tool_name: str, args: dict[str, Any], kwargs: dict[str, Any]) -> dict[str, Any] | None:
    return _observe_callback(args, kwargs, event="tool_call", tool=tool_name, hook="")


def host_session_id(kwargs: dict[str, Any]) -> str:
    """The session the host dispatched this tool call for.

    Hermes passes ``session_id`` as a keyword on every tool dispatch and no
    ``host`` alongside it, while an observation record needs both, so a tool
    that keeps per-session state must read the id here or it never learns
    its session. Only the keyword counts: tool ``args`` are model-supplied,
    and a per-session store must not let the model name another session's
    record to read, replace, or clear.
    """
    return str(kwargs.get("session_id", "") or "").strip()


def observe_plugin_hook_call(
    hook_name: str, kwargs: dict[str, Any], *, bound_homes: tuple[Path, Path] | None = None,
) -> dict[str, Any] | None:
    return _observe_callback({}, kwargs, event="hook_call", tool="", hook=hook_name, bound_homes=bound_homes)


def public_observation(record: dict[str, Any] | None) -> dict[str, Any] | None:
    if not record:
        return None
    return {
        "schema_version": str(record.get("schema_version", "")),
        "event": str(record.get("event", "")),
        "status": str(record.get("status", "")),
        "host": str(record.get("host", "")),
        "session_id": str(record.get("session_id", "")),
        "tool": str(record.get("tool", "")),
        "hook": str(record.get("hook", "")),
        "runtime_readiness": str(record.get("runtime_readiness", "")),
        "claim_boundary": str(record.get("claim_boundary", "")),
    }


def attach_public_observation(payload: dict[str, Any], record: dict[str, Any] | None) -> dict[str, Any]:
    # Native observations are for doctor, not an extra receipt in model context.
    if not record or runtime_paths._host() is not None:
        return payload
    public = public_observation(record)
    if public:
        payload["plugin_host_observation"] = public
    return payload


def _observation_metadata(args: dict[str, Any], kwargs: dict[str, Any]) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    for source in (args.get("observation"), kwargs.get("observation"), kwargs.get("omh_observation")):
        if isinstance(source, dict):
            metadata.update(source)
    for key in ("host", "session_id", "source", "message"):
        if args.get(key) is not None:
            metadata.setdefault(key, args.get(key))
        if kwargs.get(key) is not None:
            metadata.setdefault(key, kwargs.get(key))
    if args.get("evidence_ref") is not None:
        metadata.setdefault("evidence_ref", args.get("evidence_ref"))
    if kwargs.get("evidence_ref") is not None:
        metadata.setdefault("evidence_ref", kwargs.get("evidence_ref"))
    if args.get("evidence_refs") is not None:
        metadata.setdefault("evidence_refs", args.get("evidence_refs"))
    if kwargs.get("evidence_refs") is not None:
        metadata.setdefault("evidence_refs", kwargs.get("evidence_refs"))
    # Only standalone operator arguments may name homes. Nested observation
    # metadata never grants store authority, even on a standalone invocation.
    for key in ("omh_home", "hermes_home"):
        metadata.pop(key, None)
        if kwargs.get(key) is not None:
            metadata[key] = kwargs[key]
        elif args.get(key) is not None:
            metadata[key] = args[key]
    return metadata


NATIVE_HERMES_HOST = "hermes-agent"


# Readiness evidence, not a trace. Reserve before I/O so concurrent callbacks
# do not queue on the writer. Never reuse a binding or a previous payload.
_NATIVE_WINDOW_SECONDS = 60
_NATIVE_MAX_KEYS = 512
_NATIVE_LOCK = threading.Lock()
_NATIVE_RECENT: OrderedDict[tuple[object, ...], float] = OrderedDict()


def _observe_callback(
    args: dict[str, Any], kwargs: dict[str, Any], *, event: str, tool: str, hook: str,
    bound_homes: tuple[Path, Path] | None = None,
) -> dict[str, Any] | None:
    try:
        if runtime_paths._host() is None:
            # Only standalone operators can supply a wrapper envelope. An
            # omitted pre_verify session arrives here as an empty string.
            metadata = _observation_metadata(args, kwargs)
            for field in ("host", "session_id"):
                if str(kwargs.get(field) or "").strip():
                    metadata[field] = kwargs[field]
            return _record_observation(metadata, event=event, tool=tool, hook=hook)

        # Hermes passes model arguments separately. Never merge them: messages,
        # references and home overrides are as untrusted as identity.
        fields = ("child_session_id", "parent_session_id") if hook == "subagent_start" else ("session_id", "task_id")
        session = next((v.strip() for field in fields if isinstance(v := kwargs.get(field), str) and v.strip()), "")
        if not session:
            return None
        host = kwargs.get("host")
        if host is not None and not isinstance(host, str):
            return None
        host = (host or "").strip() or NATIVE_HERMES_HOST
        homes = bound_homes or runtime_paths.plugin_homes()
    except (ImportError, OSError, RuntimeError, runtime_paths.RuntimeBindingError):
        # A broken native binding must not downgrade to a standalone writer.
        return None

    key = (*homes, host, session, event, tool, hook)
    with _NATIVE_LOCK:
        now = time.monotonic()
        if key in _NATIVE_RECENT and now - _NATIVE_RECENT[key] < _NATIVE_WINDOW_SECONDS:
            return None
        _NATIVE_RECENT[key] = now
        _NATIVE_RECENT.move_to_end(key)
        if len(_NATIVE_RECENT) > _NATIVE_MAX_KEYS:
            _NATIVE_RECENT.popitem(last=False)
    record = _record_observation({"host": host, "session_id": session}, event=event, tool=tool, hook=hook, homes=homes)
    if not record or not record.get("observed"):
        with _NATIVE_LOCK:
            if _NATIVE_RECENT.get(key) == now:
                del _NATIVE_RECENT[key]
    return record


def _record_observation(
    metadata: dict[str, Any], *, event: str, tool: str, hook: str, homes: tuple[Path, Path] | None = None,
) -> dict[str, Any] | None:
    raw_host = str(metadata.get("host", "") or "").strip()
    raw_session_id = str(metadata.get("session_id", "") or "").strip()
    if not raw_host or not raw_session_id:
        return None

    try:
        host = _bounded_metadata_text(raw_host, field="host")
        session_id = _bounded_metadata_text(raw_session_id, field="session")
        source = _bounded_metadata_text(str(metadata.get("source", "") or "plugin"), field="source") or "plugin"
        clean_tool = _bounded_metadata_text(tool, field="tool")
        clean_hook = _bounded_metadata_text(hook, field="hook")
        message = _bounded_metadata_text(
            str(metadata.get("message", "") or _default_message(event=event, tool=clean_tool, hook=clean_hook)),
            field="message",
        )
        evidence_refs = _evidence_refs(
            metadata,
            event=event,
            tool=clean_tool,
            hook=clean_hook,
            host=host,
            session_id=session_id,
        )
    except ValueError as exc:
        return _observation_error(
            event=event,
            tool=tool,
            hook=hook,
            error=str(exc),
        )

    try:
        omh_home, hermes_home = homes or runtime_paths.plugin_homes(metadata.get("omh_home"), metadata.get("hermes_home"))
        try:
            from omh.paths import resolve_paths
            from omh.plugin_observations import record_plugin_host_observation

            paths = resolve_paths(omh_home=omh_home, hermes_home=hermes_home)
            return record_plugin_host_observation(
                paths,
                host=host,
                session_id=session_id,
                event=event,
                status="observed",
                source=source,
                tool=clean_tool,
                hook=clean_hook,
                evidence_refs=evidence_refs,
                message=message,
            )
        except (ImportError, ModuleNotFoundError):
            return _record_standalone_observation(
                omh_home,
                host=host,
                session_id=session_id,
                event=event,
                source=source,
                tool=clean_tool,
                hook=clean_hook,
                evidence_refs=evidence_refs,
                message=message,
            )
    except Exception as exc:
        return _observation_error(
            event=event,
            tool=clean_tool,
            hook=clean_hook,
            host=host,
            session_id=session_id,
            error=str(exc),
        )


def _evidence_refs(
    metadata: dict[str, Any],
    *,
    event: str,
    tool: str,
    hook: str,
    host: str,
    session_id: str,
) -> list[str]:
    refs: list[str] = []
    raw_refs = metadata.get("evidence_refs")
    if isinstance(raw_refs, list):
        refs.extend(
            _bounded_metadata_text(str(item or ""), field="evidence_ref")
            for item in raw_refs
            if str(item or "").strip()
        )
    raw_ref = str(metadata.get("evidence_ref", "") or "").strip()
    if raw_ref:
        refs.append(_bounded_metadata_text(raw_ref, field="evidence_ref"))
    if refs:
        return refs
    target = tool or hook or "unknown"
    ref = f"plugin:{event}:{target}:host={host}:session={session_id}"
    if len(ref) > PLUGIN_HOST_TEXT_LIMITS["evidence_ref"]:
        # Individually valid identifiers can exceed a single reference's budget.
        digest = hashlib.sha256(json.dumps([target, host, session_id]).encode()).hexdigest()
        ref = f"plugin:{event}:sha256:{digest}"
    return [ref]


def _default_message(*, event: str, tool: str, hook: str) -> str:
    if event == "tool_call":
        return f"OMH plugin tool {tool} observed with host/session metadata."
    if event == "hook_call":
        return f"OMH plugin hook {hook} observed with host/session metadata."
    return "OMH plugin host observation recorded with metadata-only context."


def _record_standalone_observation(
    omh_home: Path,
    *,
    host: str,
    session_id: str,
    event: str,
    source: str,
    tool: str,
    hook: str,
    evidence_refs: list[str],
    message: str,
) -> dict[str, Any]:
    runtime_dir = omh_home / "runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    try:
        runtime_dir.chmod(0o700)
    except OSError:
        pass
    recorded_at = _utc_now()
    runtime_readiness = _plugin_host_runtime_readiness(event=event, status="observed")
    record: dict[str, Any] = {
        "schema_version": PLUGIN_HOST_OBSERVATION_SCHEMA_VERSION,
        "host": host,
        "session_id": session_id,
        "event": event,
        "status": "observed",
        "observed": True,
        "runtime_readiness": runtime_readiness,
        "native_integration_active": runtime_readiness == "active_runtime_observed",
        "source": source,
        "tool": tool,
        "hook": hook,
        "evidence_refs": evidence_refs,
        "message": message,
        "redaction_policy": "metadata_only_bounded",
        "recorded_at": recorded_at,
        "observed_at": recorded_at,
        "claim_boundary": PLUGIN_HOST_OBSERVATION_CLAIM_BOUNDARY,
    }
    observations_path = runtime_dir / "plugin_host_observations.jsonl"
    with _STANDALONE_OBSERVATION_LOCK, _standalone_observation_file_lock(observations_path):
        _append_jsonl(observations_path, record)
        _update_standalone_state(runtime_dir / "state.json", record, runtime_readiness)
    return record


@contextmanager
def _standalone_observation_file_lock(path: Path) -> Iterator[None]:
    """Serialize the standalone JSONL/state transaction across host processes."""
    lock_path = path.with_name(f".{path.name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        os.chmod(lock_path, 0o600)
        with os.fdopen(descriptor, "a+", encoding="utf-8") as handle:
            descriptor = -1
            mechanism = _acquire_standalone_file_lock(handle, lock_path)
            try:
                yield
            finally:
                _release_standalone_file_lock(handle, mechanism)
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _acquire_standalone_file_lock(
    handle: Any,
    lock_path: Path,
    *,
    timeout_seconds: float = _STANDALONE_LOCK_TIMEOUT_SECONDS,
    poll_interval: float = _STANDALONE_LOCK_POLL_INTERVAL,
    label: str = "standalone observation lock",
) -> str:
    deadline = time.monotonic() + timeout_seconds
    while True:
        try:
            if fcntl is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return "fcntl"
            if msvcrt is None:
                return "none"
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return "msvcrt"
        except OSError as exc:
            if exc.errno not in _LOCK_BUSY_ERRNOS:
                raise
            if time.monotonic() >= deadline:
                raise TimeoutError(f"timed out waiting for {label}: {lock_path}") from exc
            time.sleep(poll_interval)


def _release_standalone_file_lock(handle: Any, mechanism: str) -> None:
    if mechanism == "fcntl":
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    elif mechanism == "msvcrt":
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def _append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _update_standalone_state(path: Path, record: dict[str, Any], runtime_readiness: str) -> None:
    current: dict[str, Any] = {"schema_version": 1}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                current = loaded
        except (OSError, ValueError, RecursionError):
            pass
    patch: dict[str, Any] = {
        "last_plugin_host_observation": record,
        "last_plugin_runtime_observed": record if record["native_integration_active"] else None,
        "last_plugin_runtime_readiness": runtime_readiness,
        "schema_version": 1,
        "updated_at": _utc_now(),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps({**current, **patch}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    try:
        tmp.replace(path)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass


def _observation_error(
    *,
    event: str,
    tool: str,
    hook: str,
    error: str,
    host: str = "",
    session_id: str = "",
) -> dict[str, Any]:
    return {
        "schema_version": "omh_plugin_host_observation_error/v1",
        "event": event,
        "status": "not_recorded",
        "host": host,
        "session_id": session_id,
        "tool": tool,
        "hook": hook,
        "runtime_readiness": "not_observed",
        "message": _safe_error_message(error),
        "claim_boundary": "Plugin observation recording failed; no host runtime evidence was persisted.",
    }


def _safe_error_message(error: str) -> str:
    lowered = str(error or "").lower()
    if any(pattern in lowered for pattern in PLUGIN_HOST_SENSITIVE_PATTERNS):
        return "Plugin observation metadata was rejected because it was not metadata-only."
    return str(error or "Plugin observation recording failed.")[:180]


def _plugin_host_runtime_readiness(*, event: str, status: str) -> str:
    if status != "observed":
        return "not_observed"
    if event in PLUGIN_HOST_ACTIVE_OBSERVATION_EVENTS:
        return "active_runtime_observed"
    if event in PLUGIN_HOST_HISTORICAL_OBSERVATION_EVENTS:
        return "historical_runtime_observed"
    return "observed_unknown_event"


def _bounded_metadata_text(value: str, *, field: str) -> str:
    text = str(value or "").strip()
    limit = PLUGIN_HOST_TEXT_LIMITS[field]
    if len(text) > limit:
        raise ValueError(f"plugin host observation --{field.replace('_', '-')} must be {limit} characters or fewer")
    if _looks_sensitive_metadata(text):
        raise ValueError(
            f"plugin host observation --{field.replace('_', '-')} must be metadata-only and must not include secrets, tokens, passwords, or raw prompts"
        )
    return text


def _looks_sensitive_metadata(text: str) -> bool:
    lowered = text.lower()
    if any(pattern in lowered for pattern in PLUGIN_HOST_SENSITIVE_PATTERNS):
        return True
    words = lowered.replace("=", " ").replace(":", " ").replace(",", " ").split()
    return any(word.startswith("sk-") for word in words)


def _expand_path(value: str) -> Path:
    return Path(os.path.expandvars(value)).expanduser()


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
