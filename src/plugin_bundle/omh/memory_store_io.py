"""The OMH memory store on disk: layout, lock, atomic writes, readers, index.

Memory admission (``memory_admission``) writes candidates, records, review
decisions and the index through this module, and both of its callers -- the
``omh_memory`` tool in a Hermes session and the ``omh memory`` CLI through
``omh.workflows.memory`` -- reach the same files with the same bytes. Every
function takes an explicit ``omh_home``; the store is ``<omh_home>/memory``.

The lock sidecars are the names the CLI has always used (``.index.json.lock``,
``.capture.lock``) on the same OS primitive, so a CLI process and a plugin
session against one home still exclude each other. Stdlib only; no import of
the ``omh`` control plane (Hermes loads this directory with its own
interpreter).
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import errno
from itertools import islice
import json
import os
from pathlib import Path
import re
import secrets
import stat
from typing import Any, Callable, Iterable, Iterator

from .awareness_delivery import _awareness_delivery_lock, _with_windows_retry
from .memory_governance import PRINCIPAL_PROJECT_MEMORY_RECORD_SCHEMA_VERSION, contains_credential_like_material
# From the validation module, not `memory_principals`: that module guards the
# principal key with `guard_store_write`, so it imports this one.
from ._memory_principal_validation import memory_identity_errors
from .memory_recall_support import (
    LEGACY_PROJECT_MEMORY_RECORD_SCHEMA_VERSION,
    MEMORY_SUBJECT_PATTERN,
    PROJECT_MEMORY_RECORD_SCHEMA_VERSION,
    _redact_admitted_text,
    is_safe_spatial_slug,
)

MEMORY_INDEX_SCHEMA_VERSION = "omh_memory_index/v1"
# The store lock's wait before it raises TimeoutError: the CLI's long-standing
# default, so moving the lock into the bundle did not shorten anyone's wait.
STORE_LOCK_TIMEOUT_SECONDS = 10.0
_SAFE_REF = re.compile(r"^[A-Za-z0-9_.:-]{1,120}$")
_PROJECT_MEMORY_RECORD_KEYS = {
    "schema_version",
    "record_id",
    "candidate_id",
    "revision",
    "record_type",
    "summary",
    "scope",
    "tags",
    "source",
    "source_class",
    "source_ref",
    "source_evidence",
    "admission",
    "retention",
    "revalidation",
    "approved_at",
    "created_at",
    "updated_at",
    "ttl",
    "staleness",
    "safety",
    "derived_from",
    "perspective",
    "attention",
    "superseded_by",
    "redaction_policy",
    "claim_boundary",
    "identity",
    "subject",
    "wing",
    "room",
    "has_drawer",
}
_HANDOFF_CONTEXT_SCOPE_KEYS = {"kind", "ref"}
# Perspective is honcho's peer paradigm reinterpreted deterministically: an
# optional (observer, observed) pair naming whose view a record is and which
# actor it is about. Unscoped records behave exactly as before; a scoped
# record surfaces only through a matching lens, so an executor-specific
# lesson never leaks into another executor's handoff.
_PERSPECTIVE_KEYS = {"observer", "observed"}
UNREADABLE_RECORD_REASONS = ("unsupported_record_schema", "legacy_review_status_missing", "unreadable_file")

StoreLock = Callable[[Path], Any]
Clock = Callable[[], str]


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def memory_dir(omh_home: Path) -> Path:
    return (omh_home if isinstance(omh_home, Path) else Path(omh_home)) / "memory"


def memory_index_path(omh_home: Path) -> Path:
    return memory_dir(omh_home) / "index.json"


def memory_capture_lock_path(omh_home: Path) -> Path:
    # The lock sidecar is `.<name>.lock`, so this is `memory/.capture.lock`.
    return memory_dir(omh_home) / "capture"


@contextmanager
def memory_store_lock(path: Path) -> Iterator[str]:
    """Exclusive lock on the ``.<name>.lock`` sidecar of ``path``.

    Not re-entrant: an flock is per open file description, so the capture
    lock and the index lock are different files and admission holds the
    first across a call that takes the second.

    The delivery lock creates and chmods the sidecar's directory by path, so
    the store chain and ``path`` are checked first (``guard_store_write``).
    """
    guard_store_write(path)
    with _awareness_delivery_lock(path, timeout_seconds=STORE_LOCK_TIMEOUT_SECONDS) as mechanism:
        yield mechanism


def _is_link_stat(info: os.stat_result) -> bool:
    """A symlink, or a Windows junction (``lstat`` reports its reparse tag)."""
    if stat.S_ISLNK(info.st_mode):
        return True
    junction = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", None)
    return junction is not None and getattr(info, "st_reparse_tag", None) == junction


def _store_refusal(path: Path, what: str, code: int = errno.ELOOP) -> OSError:
    return OSError(code, f"memory store refuses {what}", str(path))


def _store_root_for(directory: Path, omh_home: Path | None) -> Path:
    if omh_home is not None:
        return Path(os.path.abspath(memory_dir(Path(omh_home).expanduser())))
    # Every store path is composed as `<omh_home>/memory/...`; the nearest
    # `memory` component is that root.
    if directory.name == "memory":
        return directory
    for candidate in directory.parents:
        if candidate.name == "memory":
            return candidate
    raise _store_refusal(directory, "a path outside any memory store", errno.EINVAL)


def _ensure_store_component(path: Path) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            pass
        info = os.lstat(path)
    if _is_link_stat(info):
        raise _store_refusal(path, "a symlinked or junctioned directory")
    if not stat.S_ISDIR(info.st_mode):
        raise _store_refusal(path, "a non-directory on the store path", errno.ENOTDIR)


def _chmod_private_dir(path: Path) -> None:
    nofollow, directory_flag = getattr(os, "O_NOFOLLOW", 0), getattr(os, "O_DIRECTORY", 0)
    if not (nofollow and directory_flag and hasattr(os, "fchmod")):
        # Windows: the component was just lstat-checked as a real directory.
        _with_windows_retry(lambda: path.chmod(0o700))
        return
    descriptor = os.open(path, os.O_RDONLY | nofollow | directory_flag)
    try:
        os.fchmod(descriptor, 0o700)
    finally:
        os.close(descriptor)


def ensure_private_dir(path: Path, *, omh_home: Path | None = None) -> None:
    """Create or verify a private directory inside the memory store, failing closed.

    Every component from ``<omh_home>/memory`` down to ``path`` must be a real
    directory: a symlink or junction anywhere on that chain would carry the
    write, the chmod and the lock sidecar outside the store, so it raises
    ``OSError`` (``ELOOP``) and nothing is created or chmodded through it. The
    resolved directory must also sit under the resolved root. ``omh_home``
    names the root exactly; without it the nearest ``memory`` component does.
    """
    directory = path if isinstance(path, Path) else Path(path)
    if not directory.is_absolute() or ".." in directory.parts:
        directory = Path(os.path.abspath(directory.expanduser()))
    root = _store_root_for(directory, omh_home)
    try:
        relative = directory.relative_to(root)
    except ValueError:
        raise _store_refusal(directory, "a directory outside the memory store", errno.EXDEV) from None
    if not root.parent.is_dir():
        root.parent.mkdir(parents=True, exist_ok=True)
    current = root
    _ensure_store_component(current)
    for part in relative.parts:
        current = current / part
        _ensure_store_component(current)
    # A flat section can be proven to sit directly under the real
    # store by opening both components without following links. Check the
    # named directory before applying permissions through the descriptor.
    if _CAN_SCAN_AT and hasattr(os, "fchmod") and len(relative.parts) == 1:
        with _open_flat_section(root, relative.name) as fd:
            if not os.path.samestat(os.fstat(fd), os.lstat(directory)):
                raise _store_refusal(directory, "a changed store directory")
            os.fchmod(fd, 0o700)
        return
    # A root has no intervening components to resolve. It was checked
    # above and the chmod opens the directory itself with O_NOFOLLOW.
    if relative.parts:
        real_root = os.path.normcase(os.path.realpath(root))
        real_directory = os.path.normcase(os.path.realpath(directory))
        if real_directory != real_root and not real_directory.startswith(real_root.rstrip(os.sep) + os.sep):
            raise _store_refusal(directory, "a directory that resolves outside the memory store", errno.EXDEV)
    _chmod_private_dir(directory)


def guard_store_write(path: Path, *, omh_home: Path | None = None) -> None:
    """The one check every writer under ``<omh_home>/memory`` runs before it writes.

    ``ensure_private_dir`` on the parent chain, then the target itself: an
    existing entry that is a link, junction or anything but a regular file is
    refused with ``OSError``, so no write, chmod or open lands on what it
    points at.
    """
    if not isinstance(path, Path):
        path = Path(path)
    ensure_private_dir(path.parent, omh_home=omh_home)
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    if _is_link_stat(info) or not stat.S_ISREG(info.st_mode):
        raise _store_refusal(path, "a write target that is a link or not a regular file")


def _open_private_file(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)


def _index_json_chunks(data: dict[str, Any]) -> Iterator[str]:
    """Bound temporary strings while preserving the canonical pretty JSON."""
    parts = json.JSONEncoder(indent=2, sort_keys=True).iterencode(data)
    # Each filename is an encoder fragment. Batch them to avoid both a
    # write per filename and whole-index copies for the newline and UTF-8.
    while chunk := "".join(islice(parts, 4096)):
        yield chunk
    yield "\n"


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    """Replace ``path`` whole with private permissions; the store's one write shape."""
    guard_store_write(path)
    chunks = (
        _index_json_chunks(data) if data.get("schema_version") == MEMORY_INDEX_SCHEMA_VERSION
        else (json.dumps(data, indent=2, sort_keys=True) + "\n",)
    )
    tmp = path.with_name(f".{path.name}.{os.getpid()}-{secrets.token_hex(8)}.tmp")
    created_tmp = False
    try:
        # On POSIX create it private from the start. Renaming preserves
        # that mode, so there is no chmod through a path after publication.
        # A restrictive umask may also have removed owner permissions.
        if os.name == "posix" and hasattr(os, "fchmod"):
            with open(tmp, "xb", opener=_open_private_file) as handle:
                created_tmp = True
                fd = handle.fileno()
                if stat.S_IMODE(os.fstat(fd).st_mode) != 0o600:
                    os.fchmod(fd, 0o600)
                for chunk in chunks:
                    handle.write(chunk.encode("utf-8"))
            tmp.replace(path)
        else:
            with tmp.open("x", encoding="utf-8", newline="") as handle:
                created_tmp = True
                handle.writelines(chunks)
            tmp.chmod(0o600)
            _with_windows_retry(lambda: tmp.replace(path))
            _with_windows_retry(lambda: path.chmod(0o600))
        created_tmp = False
    finally:
        # Encoding a later index chunk can also fail after staging began.
        if created_tmp and tmp.exists() and not tmp.is_symlink():
            tmp.unlink()


def read_json_object(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except RecursionError as problem:
        raise ValueError("nested too deep") from problem
    if not isinstance(data, dict):
        raise ValueError("expected JSON object")
    return data


def read_json_object_result(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    try:
        return read_json_object(path), None
    except (OSError, json.JSONDecodeError, RecursionError, ValueError) as exc:
        return None, str(exc)


def memory_candidates_dir(omh_home: Path) -> Path:
    return memory_dir(omh_home) / "candidates"


def memory_records_dir(omh_home: Path) -> Path:
    return memory_dir(omh_home) / "records"


def memory_reviews_dir(omh_home: Path) -> Path:
    return memory_dir(omh_home) / "reviews"


def _check_flat_path(omh_home: Path, path: Path) -> None:
    """A fixed section and a validated basename can only escape through a link.

    Resolve aliases as before (including links to another file inside the
    store). For a regular file or a new name there is no need to resolve
    the same chain of ancestors twice. Writers also run guard_store_write.
    """
    if _CAN_SCAN_AT:
        try:
            if not _is_link_stat(os.lstat(path.parent)) and not _is_link_stat(os.lstat(path)):
                return
        except FileNotFoundError:
            return
        except OSError:
            pass
    assert_under_memory_root(omh_home, path)


def memory_candidate_path(omh_home: Path, candidate_id: str) -> Path:
    if not _SAFE_REF.match(candidate_id):
        raise ValueError(f"unsafe memory candidate id: {candidate_id!r}")
    path = memory_candidates_dir(omh_home) / f"{candidate_id}.json"
    _check_flat_path(omh_home, path)
    return path


def memory_record_path(omh_home: Path, record_id: str) -> Path:
    if not _SAFE_REF.match(record_id):
        raise ValueError(f"unsafe memory record id: {record_id!r}")
    path = memory_records_dir(omh_home) / f"{record_id}.json"
    _check_flat_path(omh_home, path)
    return path


def memory_review_path(omh_home: Path, review_id: str) -> Path:
    if not _SAFE_REF.match(review_id):
        raise ValueError(f"unsafe memory review id: {review_id!r}")
    path = memory_reviews_dir(omh_home) / f"{review_id}.json"
    _check_flat_path(omh_home, path)
    return path


def assert_under_memory_root(omh_home: Path, path: Path) -> None:
    _assert_under_root(memory_root(omh_home), path)


def _assert_under_root(root: Path, path: Path) -> None:
    if not path.resolve(strict=False).is_relative_to(root):
        raise ValueError(f"memory write path escapes .omh/memory: {path}")


def memory_root(omh_home: Path) -> Path:
    return memory_dir(omh_home).resolve(strict=False)


def read_project_memory_candidate(omh_home: Path, candidate_id: str) -> dict[str, Any] | None:
    if not _SAFE_REF.match(candidate_id) or contains_credential_like_material(candidate_id):
        raise ValueError("unsafe memory candidate id")
    return read_json_object(memory_candidate_path(omh_home, candidate_id))


def read_project_memory_candidates(omh_home: Path) -> list[dict[str, Any]]:
    return list(iter_project_memory_candidates(omh_home))


def iter_project_memory_candidates(omh_home: Path) -> Iterator[dict[str, Any]]:
    """A capture needs only matching held copies, not a list of every past candidate."""
    for data, _name in _iter_memory_json_files(omh_home, memory_candidates_dir(omh_home)):
        if data is not None:
            yield data


def read_project_memory_records(omh_home: Path) -> list[dict[str, Any]]:
    return scan_project_memory_records(omh_home)[0]


def scan_project_memory_records(omh_home: Path) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Approved records, and the record files this reader cannot answer for.

    Failing closed on an unrecognized record is right. Failing closed *silently*
    is what this exists to stop: a v1 record without an approved review status
    and any record from a newer schema were dropped here with no count, no
    exclusion entry, and nothing in `omh doctor`, so four files on disk read as
    two and the store simply got smaller. The forward case is the one that will
    happen -- the record schema has already moved once, and a shared `~/.omh`
    across two machines on different `omh` versions, a downgrade, or a partly
    finished migration all produce records this build cannot admit.

    The rest of the module already holds this line: the archive attention tier
    leaves the working context NAMED, never silently, and retirement reports a
    corrupt or malformed file per path with its reason. This is the same
    courtesy for the read every other surface goes through.
    """
    return _classify_record_files(_iter_memory_json_files(omh_home, memory_records_dir(omh_home)))


def _classify_record_files(
    files: Iterable[tuple[dict[str, Any] | None, str]],
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    records: list[dict[str, Any]] = []
    unreadable: list[dict[str, str]] = []
    for record, path_name in files:
        safe_path_name = _redact_admitted_text(path_name)
        if record is None:
            unreadable.append({"path_name": safe_path_name, "reason": "unreadable_file", "schema_version": ""})
            continue
        schema_version = str(record.get("schema_version", "") or "")
        safe_schema_version = _redact_admitted_text(schema_version)
        if schema_version == PROJECT_MEMORY_RECORD_SCHEMA_VERSION:
            records.append(record)
        elif schema_version == PRINCIPAL_PROJECT_MEMORY_RECORD_SCHEMA_VERSION:
            if validate_project_memory_record(record):
                unreadable.append({"path_name": safe_path_name, "reason": "unsupported_record_schema", "schema_version": safe_schema_version})
            else:
                records.append(record)
        elif schema_version == LEGACY_PROJECT_MEMORY_RECORD_SCHEMA_VERSION:
            if record.get("review_status") == "approved":
                # Legacy records stay review/status visible, but the evaluator
                # will fail them closed as review_required_legacy before replay.
                records.append(record)
            else:
                unreadable.append({"path_name": safe_path_name, "reason": "legacy_review_status_missing", "schema_version": safe_schema_version})
        else:
            unreadable.append({"path_name": safe_path_name, "reason": "unsupported_record_schema", "schema_version": safe_schema_version})
    return records, unreadable


def read_memory_record_files(omh_home: Path, directory: Path) -> list[tuple[dict[str, Any] | None, str]]:
    """Every record file with its name, `None` for the ones that would not parse.

    `read_memory_json_files` drops an unparseable file and keeps no trace of
    it, which is correct for a reader that only wants the good rows and wrong
    for one that has to say what it skipped.
    """
    return list(_iter_memory_json_files(omh_home, directory))


_CAN_SCAN_AT = (
    os.open in os.supports_dir_fd and os.scandir in os.supports_fd
    and hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY")
)


def _read_text_at(directory_fd: int, name: str) -> tuple[str, os.stat_result]:
    """Return UTF-8 and the identity of the open file, never of a later replacement."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(name, flags, dir_fd=directory_fd)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError("Not a regular file")
        # Most objects fit in one read. Request the extra byte to
        # detect growth. Finish short reads before decoding UTF-8.
        raw = os.read(fd, info.st_size + 1) if 0 <= info.st_size <= 64 * 1024 else b""
        if len(raw) != info.st_size:
            with open(fd, "rb", buffering=0, closefd=False) as handle:
                raw += handle.read()
        return raw.decode("utf-8"), info
    finally:
        os.close(fd)


def _read_object_at(
    directory_fd: int, name: str, *, opened: list[os.stat_result] | None = None,
) -> dict[str, Any] | None:
    """Read a scanned basename. A late link or FIFO must never redirect or stall a scan."""
    try:
        text, info = _read_text_at(directory_fd, name)
        if opened is not None:
            opened.append(info)
        data = json.loads(text)
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


_RowReader = Callable[[int, str], dict[str, Any] | None]


@contextmanager
def _open_flat_section(root: Path, section: str) -> Iterator[int]:
    """Anchor a flat scan to one real child directory of the store."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    root_fd = os.open(root, flags)
    try:
        directory_fd = os.open(section, flags, dir_fd=root_fd)
    finally:
        os.close(root_fd)
    try:
        yield directory_fd
    finally:
        os.close(directory_fd)


def _scan_flat_store(
    root: Path, section: str, *, read_at: _RowReader | None = None,
) -> Iterator[tuple[dict[str, Any] | None, str]]:
    """Open the store and its immediate child once, then stay on that directory."""
    with _open_flat_section(root, section) as directory_fd:
        with os.scandir(directory_fd) as entries:
            names = sorted(
                entry.name for entry in entries
                if entry.name.endswith(".json") and entry.is_file(follow_symlinks=False)
            )
        read = read_at or _read_object_at
        for name in names:
            yield read(directory_fd, name), name


def _iter_memory_json_files(
    omh_home: Path, directory: Path, *, read_at: _RowReader | None = None,
) -> Iterator[tuple[dict[str, Any] | None, str]]:
    if not directory.is_dir():
        return
    if (
        _CAN_SCAN_AT and directory.parent == memory_dir(omh_home)
        and directory.name in {"candidates", "records", "reviews"} and not directory.is_symlink()
    ):
        # Both opens use O_NOFOLLOW. Preserve the reader's support for a
        # linked store root, resolving that alias only when present.
        root = directory.parent
        if root.is_symlink():
            root = memory_root(omh_home)
        yield from _scan_flat_store(root, directory.name, read_at=read_at)
        return
    # The portable path still checks every resolved target under the same root.
    root = memory_root(omh_home)
    for path in sorted(directory.glob("*.json")):
        if path.is_symlink() or not path.is_file():
            continue
        _assert_under_root(root, path)
        data, _error = read_json_object_result(path)
        yield data, path.name


def read_project_memory_reviews(omh_home: Path) -> list[dict[str, Any]]:
    return read_memory_json_files(omh_home, memory_reviews_dir(omh_home))


def read_memory_json_files(omh_home: Path, directory: Path) -> list[dict[str, Any]]:
    # One unreadable file must cost only itself, not the whole read.
    return [data for data, _name in _iter_memory_json_files(omh_home, directory) if data is not None]


def project_memory_review_resolver(omh_home: Path) -> dict[str, dict[str, object]]:
    return index_project_memory_reviews(read_project_memory_reviews(omh_home))


def index_project_memory_reviews(reviews: list[dict[str, Any]]) -> dict[str, dict[str, object]]:
    """Index one scan in file order, preserving the last review for each id."""
    return {
        str(review.get("review_id", "")): review
        for review in reviews
        if str(review.get("review_id", ""))
    }


def recall_operation_states(omh_home: Path, records: list[dict[str, Any]]) -> dict[str, str]:
    states: dict[str, str] = {}
    for record in records:
        operation_id = record.get("operation_id")
        if not isinstance(operation_id, str) or not operation_id or operation_id in states:
            continue
        if not _SAFE_REF.fullmatch(operation_id):
            states[operation_id] = "invalid"
            continue
        operation, error = read_json_object_result(memory_dir(omh_home) / "operations" / f"{operation_id}.json")
        states[operation_id] = str(operation.get("state", "")) if not error and isinstance(operation, dict) else "unavailable"
    return states


def write_project_memory_candidate_unlocked(omh_home: Path, candidate: dict[str, object]) -> None:
    """Candidate write with NO index rewrite: for callers already holding the store lock."""
    path = memory_candidate_path(omh_home, str(candidate.get("candidate_id", "")))
    atomic_write_json(path, candidate)


def write_project_memory_record(omh_home: Path, record: dict[str, object]) -> None:
    errors = validate_project_memory_record(record)
    if errors:
        raise ValueError("; ".join(errors))
    atomic_write_json(memory_record_path(omh_home, str(record.get("record_id", ""))), record)


def write_project_memory_review_decision(omh_home: Path, review: dict[str, object]) -> dict[str, object]:
    review_id = str(review.get("review_id", ""))
    if not _SAFE_REF.match(review_id):
        raise ValueError(f"unsafe memory review id: {review_id!r}")
    atomic_write_json(memory_review_path(omh_home, review_id), review)
    return review


def write_memory_index(omh_home: Path, *, lock: StoreLock = memory_store_lock, clock: Clock = utc_now) -> None:
    ensure_private_dir(memory_dir(omh_home), omh_home=omh_home)
    with lock(memory_index_path(omh_home)):
        write_memory_index_unlocked(omh_home, updated_at=clock())


def write_memory_index_unlocked(omh_home: Path, *, updated_at: str) -> None:
    """Index rewrite for callers already inside the store lock.

    The lock flocks a fresh handle, so it is not reentrant: the retirement and
    approval transactions that already hold the lock must come through here,
    or they wait out the full timeout against themselves.
    """
    payload = memory_index_payload_unlocked(omh_home, updated_at=updated_at)
    atomic_write_json(memory_index_path(omh_home), payload)


def memory_index_payload_unlocked(omh_home: Path, *, updated_at: str) -> dict[str, Any]:
    """Inventory the store while holding its index lock, without publishing yet."""
    root = memory_dir(omh_home)
    ensure_private_dir(root, omh_home=omh_home)
    scopes = [path.relative_to(root).as_posix() for path in memory_scope_paths(omh_home)]
    return {
        "schema_version": MEMORY_INDEX_SCHEMA_VERSION,
        "updated_at": updated_at,
        "scope_files": sorted(scopes),
        "candidate_files": _index_files(omh_home, memory_candidates_dir(omh_home)),
        "record_files": _index_files(omh_home, memory_records_dir(omh_home)),
        "review_files": _index_files(omh_home, memory_reviews_dir(omh_home)),
        "claim_boundary": "OMH local memory only; this index is not Hermes internal memory.",
    }


def _index_files(omh_home: Path, directory: Path) -> list[str]:
    """List a flat index section without resolving the same ancestry per item.

    Entries come straight from a checked directory, never caller-supplied
    relative paths. Only regular files qualify, and no symlink is followed.
    This is an inventory only: readers and writers still check their targets.
    """
    root = memory_dir(omh_home)
    prefix = directory.relative_to(root).as_posix()

    def inventory(target: Path | int) -> list[str]:
        stem = prefix + "/"
        posix = os.name == "posix"
        with os.scandir(target) as entries:
            paths = [
                stem + entry.name
                for entry in entries
                if (entry.name if posix else os.path.normcase(entry.name)).endswith(".json")
                and entry.is_file(follow_symlinks=False)
            ]
        paths.sort()
        return paths

    if not directory.exists():
        return []
    if _CAN_SCAN_AT and prefix in {"candidates", "records", "reviews"} and not directory.is_symlink():
        # O_NOFOLLOW on both opens prevents a swapped directory redirecting
        # the scan. Check that the same directory is still named at the end.
        with _open_flat_section(root, prefix) as fd:
            paths = inventory(fd)
            if not os.path.samestat(os.fstat(fd), os.lstat(directory)):
                raise _store_refusal(directory, "a changed index directory")
            return paths
    assert_under_memory_root(omh_home, directory)
    paths = inventory(directory)
    assert_under_memory_root(omh_home, directory)
    return paths


def memory_scope_paths(omh_home: Path) -> list[Path]:
    scopes_dir = memory_dir(omh_home) / "scopes"
    if not scopes_dir.exists():
        return []
    safe_paths: list[Path] = []
    for path in scopes_dir.rglob("*.json"):
        if path.is_symlink() or not path.is_file():
            continue
        assert_under_memory_root(omh_home, path)
        safe_paths.append(path)
    return sorted(safe_paths)


def validate_project_memory_record(value: Any, *, label: str = "project_memory_record") -> list[str]:
    errors: list[str] = []
    if not isinstance(value, dict):
        return [f"{label} must be an object"]
    _validate_allowed_keys(value, _PROJECT_MEMORY_RECORD_KEYS, errors, label)
    schema_version = value.get("schema_version")
    if schema_version not in {PROJECT_MEMORY_RECORD_SCHEMA_VERSION, PRINCIPAL_PROJECT_MEMORY_RECORD_SCHEMA_VERSION}:
        errors.append(f"{label}.schema_version is unsupported")
    if schema_version == PRINCIPAL_PROJECT_MEMORY_RECORD_SCHEMA_VERSION:
        errors.extend(f"{label}.{error}" for error in memory_identity_errors(value.get("identity")))
    if not isinstance(value.get("revision"), int) or int(value.get("revision", 0)) <= 0:
        errors.append(f"{label}.revision must be a positive integer")
    admission = value.get("admission")
    if not isinstance(admission, dict) or admission.get("state") not in {"approved_manual", "approved_auto_safe"}:
        errors.append(f"{label}.admission must carry an approved v2 decision")
    if not isinstance(value.get("retention"), dict):
        errors.append(f"{label}.retention must be an object")
    _validate_context_scope(value.get("scope"), errors, f"{label}.scope")
    if "perspective" in value:
        _validate_perspective(value.get("perspective"), errors, f"{label}.perspective", require_observed=True)
    if "subject" in value and not (isinstance(value["subject"], str) and MEMORY_SUBJECT_PATTERN.fullmatch(value["subject"])):
        errors.append(f"{label}.subject must match [a-z0-9][a-z0-9-]{{0,47}}")
    for spatial_key in ("wing", "room"):
        if spatial_key in value and value[spatial_key] is not None:
            if not is_safe_spatial_slug(value[spatial_key]):
                errors.append(f"{label}.{spatial_key} must be a safe cross-platform slug matching [a-z0-9][a-z0-9._-]{{0,47}}")
    if "has_drawer" in value and not isinstance(value["has_drawer"], bool):
        errors.append(f"{label}.has_drawer must be a boolean")
    if value.get("redaction_policy") != "metadata_only":
        errors.append(f"{label}.redaction_policy must be metadata_only")
    if _contains_sensitive_text(value):
        errors.append(f"{label} contains sensitive-looking text")
    return errors


def _validate_allowed_keys(value: dict[str, Any], allowed: set[str], errors: list[str], label: str) -> None:
    extra_keys = sorted(set(value) - allowed)
    if extra_keys:
        errors.append(f"{label} has unsupported keys: {extra_keys}")


def _validate_context_scope(value: Any, errors: list[str], label: str) -> None:
    if not isinstance(value, dict):
        errors.append(f"{label} must be an object")
        return
    _validate_allowed_keys(value, _HANDOFF_CONTEXT_SCOPE_KEYS, errors, label)
    kind = value.get("kind")
    ref = value.get("ref")
    if not isinstance(kind, str) or not kind:
        errors.append(f"{label}.kind must be a non-empty string")
    if not isinstance(ref, str) or not ref:
        errors.append(f"{label}.ref must be a non-empty string")


def _validate_perspective(value: Any, errors: list[str], label: str, *, require_observed: bool = False) -> None:
    if not isinstance(value, dict):
        errors.append(f"{label} must be an object")
        return
    _validate_allowed_keys(value, _PERSPECTIVE_KEYS, errors, label)
    for key in ("observer", "observed"):
        actor = value.get(key, "")
        if not isinstance(actor, str) or (actor and not _SAFE_REF.match(actor)):
            errors.append(f"{label}.{key} must be a safe actor label")
    if require_observed and not str(value.get("observed", "") or ""):
        errors.append(f"{label}.observed must name an actor")


def _contains_sensitive_text(value: Any) -> bool:
    if isinstance(value, dict):
        return any(
            (isinstance(key, str) and contains_credential_like_material(key))
            or _contains_sensitive_text(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(_contains_sensitive_text(item) for item in value)
    if isinstance(value, str):
        return contains_credential_like_material(value)
    return False
