"""Pure-OMH Kanban verification ledger, lineage checks, and fail-closed completion gates.

This module owns the OMH-side unified Kanban execution lifecycle on stock
Hermes (no Hermes core patch, no new plugin tools, no new subprocess module).

What lives under ``<omh_home>/runtime/kanban_lifecycle/<board_ref>/``:
  - ``contracts/<idempotency_digest>.json``: declarative verification and
    lineage contracts registered when OMH compiles a DAG to Kanban tasks.
  - ``bindings/<task_id>.json``: host-observed bindings from a concrete Hermes
    task id (``t_xxxxxxxx``) to its contract, declared parent task ids, and
    recorded completion commit SHAs.
  - ``filed/<board file>/<task_id>.json``, beside the boards: what the turn that filed the card could read (`note_filing`).
  - ``receipts/<task_id>.json``: OMH-minted ``kanban_verification_receipt/v1``
    records written only after OMH runs the contract's verification commands
    through ``tools/evidence_tool.py::run_verification_command`` against a clean
    git worktree and verifies that ``HEAD`` stayed unchanged before and after
    the commands ran.

Authority boundary (stated plainly):
  - Within Hermes agent sessions where the OMH plugin is loaded,
    ``pre_tool_call`` fails closed on ``kanban_complete`` and
    ``kanban_request_review`` whenever a task has a registered OMH verification
    contract and lacks a matching clean receipt or required parent commit
    ancestry.
  - Direct out-of-band operator mutations (for example raw ``hermes kanban``
    CLI or dashboard moves) happen outside ``pre_tool_call``; OMH read-only
    surfaces (HUD lanes, board view, TUI, and ``kanban_show`` readback) still
    project those tasks fail-closed as ``reported done`` / ``unverified``
    unless a valid matching receipt exists for the task's run and commit.
  - With ``card_contract: on`` (off by default) the contract is the card's own
    body (``card_contract``). Hermes has no veto before a claim or a CLI close,
    so OMH answers right after the commit, on every path: a card without a
    contract is blocked before its worker reaches a model, and one closed without a
    passing check is reopened. A tool call or an agent's shell command that
    would close it is refused before it runs.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import shlex
import sqlite3
import sys
import tempfile
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing
from functools import partial
from pathlib import Path
from typing import Any, Final

from . import card_contract, check_command, dag_run
from .check_command import validate_verification_argv
from .kanban_board_reader import current_board, kanban_db_path
from .kanban_receipt_store import (
    KANBAN_LIFECYCLE_STORE_DIR,
    RECEIPT_SCHEMA_VERSION,
    _MAX_RECORD_BYTES,
    _clean_sha,
    _clean_task_id,
    _read_json,
    _sha256_text,
    lifecycle_board_ref,
    lifecycle_command_digest,
    lifecycle_workdir_ref,
    load_lifecycle_receipt,
    load_lifecycle_recorded_head_sha,
)
from .memory_thread_parent import filing_access
from .local_deliverable import WorkspaceFileStamp, open_workspace_file, validate_workspace_relative, workspace_file_stamp
from .pr_delivery_gate import _segments, _tokens
from .sqlite_readonly import connect_readonly
from .tools import evidence_tool as _evidence_tool

CONTRACT_SCHEMA_VERSION: Final = "omh_kanban_contract/v1"
BINDING_SCHEMA_VERSION: Final = "omh_kanban_task_binding/v1"
RECEIPT_LEDGER_SCHEMA_VERSION: Final = "omh_kanban_receipt_ledger/v1"

_SHA256_HEX_RE: Final = re.compile(r"[0-9a-f]{64}\Z")
_UTC_ISO_RE: Final = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\Z")
_VALID_SNAPSHOT_MODES: Final = frozenset({"detached_commit", "clean_worktree"})
_VALID_CHECK_TIERS: Final = frozenset({"unit", "integration", "ui_preview"})
_VALID_CHECK_STATUSES: Final = frozenset({"passed", "failed"})
_VALID_LIFECYCLE_GATED_TOOLS: Final = frozenset({"kanban_complete", "kanban_request_review"})
_CLI_GATED: Final = {"complete": "kanban_complete", "request-review": "kanban_request_review"}
_CARD_UNREADABLE: Final = "the card cannot be read"
CHECKED: Final = "checked"
_COMMIT_FIRST: Final = "commit the work there (`git init` first in a new folder)"
_GIT_READ_TIMEOUT_SECONDS: Final = 15
_FIRST_LOOK_SECONDS: Final = 10  # a worker's first turn waits for it, and Hermes gives all plugin work of a turn 30
_CLOSE_LOOK_SECONDS: Final = 20
_MAX_OUTPUT_EXCERPT_CHARS: Final = 1_200
_SECRET_LINE_RE: Final = re.compile(
    r"(?i)(bearer\s+[a-z0-9._\-+/=]{8,}|(?:api[_-]?key|token|secret|password)\s*[:=]\s*\S+|gh[pousr]_[A-Za-z0-9_]{12,}|sk-[A-Za-z0-9_-]{12,})"
)


def _utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canonical_json(payload: object) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _board_slug(board: object, hermes_home: str | Path | None = None) -> str:
    text = str(board or "").strip().lower()
    if text:
        return text
    if hermes_home:
        return current_board(hermes_home)
    return "default"


def board_ref(board: object, hermes_home: str | Path | None = None) -> str:
    """Stable filesystem-safe identifier for one board name."""
    slug = _board_slug(board, hermes_home)
    return lifecycle_board_ref(slug)


def _store_root(omh_home: str | Path, board: object, hermes_home: str | Path | None = None) -> Path:
    return Path(omh_home).expanduser() / "runtime" / KANBAN_LIFECYCLE_STORE_DIR / board_ref(board, hermes_home)


def _contract_path(omh_home: str | Path, board: object, idempotency_key: str, hermes_home: str | Path | None = None) -> Path:
    return _store_root(omh_home, board, hermes_home) / "contracts" / f"{_sha256_text(idempotency_key)}.json"


def _binding_path(omh_home: str | Path, board: object, task_id: str, hermes_home: str | Path | None = None) -> Path:
    return _store_root(omh_home, board, hermes_home) / "bindings" / f"{task_id}.json"


def _filed_path(omh_home: str | Path, board_db: Path, task_id: str) -> Path | None:
    """The note of one creation of a card, by the number of its `created` event: Hermes gives no number twice, an id it may."""
    try:
        with closing(connect_readonly(board_db, timeout=2.0)) as db:
            made = db.execute("SELECT id, created_at FROM task_events WHERE task_id = ? AND kind = 'created' ORDER BY id DESC LIMIT 1", (task_id,)).fetchone()
    except (OSError, sqlite3.Error):
        made = None
    if made is None:
        return None
    board = _sha256_text(os.path.realpath(board_db))[:24]
    return Path(omh_home).expanduser() / "runtime" / KANBAN_LIFECYCLE_STORE_DIR / "filed" / board / f"{task_id}-{made[0]}-{made[1]}.json"


def _receipt_path(omh_home: str | Path, board: object, task_id: str, hermes_home: str | Path | None = None) -> Path:
    return _store_root(omh_home, board, hermes_home) / "receipts" / f"{task_id}.json"


def _render_json(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def _is_too_large(payload: Mapping[str, Any]) -> bool:
    """Whether every reader would drop the stored file whole. Windows stores a line end as two bytes."""
    rendered = _render_json(payload)
    return len(rendered) + rendered.count("\n") > _MAX_RECORD_BYTES


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("refusing to write kanban lifecycle store through a symlink")
    rendered = _render_json(payload)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(rendered)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


def normalize_verify_commands(raw_commands: object) -> list[dict[str, Any]]:
    """Validate and canonicalize a list of declarative verification checks."""
    if not isinstance(raw_commands, Sequence) or isinstance(raw_commands, (str, bytes)):
        raise ValueError("verify_commands must be a non-empty list")
    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for raw in raw_commands:
        if not isinstance(raw, Mapping):
            raise ValueError("each verify_command must be an object")
        check_id = str(raw.get("check_id") or "").strip()
        if not check_id or check_id in seen_ids:
            raise ValueError(f"invalid or duplicate check_id: {check_id!r}")
        seen_ids.add(check_id)
        tier = str(raw.get("tier") or "").strip()
        if tier not in _VALID_CHECK_TIERS:
            raise ValueError(f"invalid verify_command tier: {tier!r}")
        argv_raw = raw.get("argv")
        if not isinstance(argv_raw, Sequence) or isinstance(argv_raw, (str, bytes)) or not argv_raw:
            raise ValueError(f"verify_command {check_id!r} requires a non-empty argv list")
        argv: list[str] = []
        for token in argv_raw:
            if not isinstance(token, str) or not token.strip():
                raise ValueError(f"verify_command {check_id!r} contains an invalid argv token")
            argv.append(token)
        safety_err = validate_verification_argv(argv)
        if safety_err:
            raise ValueError(f"verify_command {check_id!r} rejected: {safety_err}")
        entry: dict[str, Any] = {"check_id": check_id, "tier": tier, "argv": argv}
        env_keys_raw = raw.get("env_keys")
        if env_keys_raw is not None:
            if not isinstance(env_keys_raw, Sequence) or isinstance(env_keys_raw, (str, bytes)):
                raise ValueError(f"verify_command {check_id!r} env_keys must be a list of strings")
            env_keys: list[str] = []
            for key in env_keys_raw:
                if not isinstance(key, str) or not key.strip() or "=" in key:
                    raise ValueError(f"verify_command {check_id!r} contains an invalid env_key")
                env_keys.append(key.strip())
            entry["env_keys"] = env_keys
        timeout_raw = raw.get("timeout_s")
        if timeout_raw is not None:
            if isinstance(timeout_raw, bool) or not isinstance(timeout_raw, int) or not (1 <= timeout_raw <= 86_400):
                raise ValueError(f"verify_command {check_id!r} timeout_s must be an int in 1..86400")
            entry["timeout_s"] = timeout_raw
        claim_scope = raw.get("claim_scope")
        if claim_scope is not None:
            if not isinstance(claim_scope, str) or not claim_scope.strip():
                raise ValueError(f"verify_command {check_id!r} claim_scope must be a non-empty string")
            entry["claim_scope"] = claim_scope.strip()
        if "deliverable" in raw:
            entry["deliverable"] = validate_workspace_relative(raw["deliverable"])
        normalized.append(entry)
    if not normalized:
        raise ValueError("verify_commands must contain at least one check")
    return normalized


def compute_checks_digest(verify_commands: Sequence[Mapping[str, Any]]) -> str:
    """Deterministic SHA-256 digest over ordered verification commands."""
    canonical = [
        {
            "check_id": str(item.get("check_id") or ""),
            "tier": str(item.get("tier") or ""),
            "argv": [str(tok) for tok in item.get("argv", [])],
            **({"env_keys": [str(k) for k in item["env_keys"]]} if isinstance(item.get("env_keys"), list) else {}),
            **({"timeout_s": int(item["timeout_s"])} if isinstance(item.get("timeout_s"), int) and not isinstance(item.get("timeout_s"), bool) else {}),
            **({"deliverable": item["deliverable"]} if "deliverable" in item else {}),
            **({"claim_scope": str(item["claim_scope"])} if isinstance(item.get("claim_scope"), str) and item["claim_scope"] else {}),
        }
        for item in verify_commands
    ]
    return _sha256_text(_canonical_json({"schema": "kanban_checks_digest/v1", "checks": canonical}))


def run_check(argv: Sequence[str], *, workdir: Path, timeout: float) -> dict[str, Any]:
    """Start one check the way `check_command` allows and say what happened, also when it could not start."""
    command, settings = check_command.started(argv, workdir)
    try:
        run = dict(_evidence_tool.run_verification_command(
            command, workdir=workdir, timeout=timeout, **({"settings": settings} if settings else {})))
    except OSError as exc:
        return {"outcome": "not_started", "exit_code": None, "output": str(exc)}
    if run["outcome"] == "not_found":
        run["output"] = f"no program {argv[0]} in the project (.venv, node_modules) or on this machine"
    elif run["exit_code"] and check_command.skips_install(argv):
        run["output"] = f"{run['output']}\nOMH installs nothing for a check; if something is missing, install it in the workspace first."
    return run


def _check_passed(argv: Sequence[str], run: Mapping[str, Any]) -> bool:
    return run["outcome"] == "exited" and run["exit_code"] == 0 and not _evidence_tool._no_tests_ran(list(argv), 0, str(run["output"]))


def _scrub_excerpt(text: str) -> str:
    clipped = text.strip()
    if len(clipped) > _MAX_OUTPUT_EXCERPT_CHARS:
        clipped = clipped[-_MAX_OUTPUT_EXCERPT_CHARS:]
    return _SECRET_LINE_RE.sub("[REDACTED]", clipped)


def _git_read(workdir: Path, argv: list[str]) -> tuple[int | None, str]:
    """Run one bounded read-only git command via the allowlisted evidence runner."""
    run = _evidence_tool.run_verification_command(argv, workdir=workdir, timeout=_GIT_READ_TIMEOUT_SECONDS)
    if run.get("outcome") != "exited":
        return None, str(run.get("output") or "")
    code = run.get("exit_code")
    # Without stderr: a warning git prints there is no changed file and no commit id.
    return (code if isinstance(code, int) else None), str(run.get("stdout", run.get("output")) or "")


def _not_in_commit(ws: Path, argv: Sequence[str]) -> str | None:
    """Why a card's own script is not a file of the project, or None. An ignored one leaves the worktree clean."""
    script = check_command.project_file(argv)
    if not script or not (ws / script).exists():
        return None  # nothing to run: the check fails on its own
    known, _ = _git_read(ws, ["git", "-c", "core.fsmonitor=false", "--no-optional-locks", "ls-files", "--error-unmatch", "--", script])
    return None if known == 0 else f"{script} is not in the commit"


def _deliverable_stamp(ws: Path, path: str) -> WorkspaceFileStamp | None:
    try:
        return workspace_file_stamp(str(ws), path)
    except (OSError, ValueError):
        return None


def _deliverable_ref(ws: Path, head: str, path: str, stamp: WorkspaceFileStamp | None) -> dict[str, Any] | None:
    """Bind the observed bytes to a regular blob retrievable from this exact commit."""
    if stamp is None:
        return None
    # A clean git status alone misses ignored files and assume-unchanged entries.
    # Ask only for tree metadata. Never pass file contents through the text runner.
    code, listing = _git_read(ws, ["git", "--no-replace-objects", "--literal-pathspecs", "ls-tree", "-l", head, "--", path])
    fields = listing.partition("\t")[0].split()
    if (code != 0 or len(fields) != 4 or fields[0] not in {"100644", "100755"}
            or fields[1] != "blob" or fields[3] != str(stamp.size)):
        return None
    size = stamp.size
    blob = hashlib.sha1(f"blob {size}\0".encode("ascii"), usedforsecurity=False)
    digest = hashlib.sha256()
    try:
        with open_workspace_file(str(ws), path, stamp) as stream:
            remaining = size
            while remaining:
                chunk = stream.read(min(remaining, 1024 * 1024))
                if not chunk:
                    return None
                remaining -= len(chunk)
                blob.update(chunk)
                digest.update(chunk)
    except (OSError, ValueError):
        return None
    if blob.hexdigest() != fields[2]:
        return None
    return {"path": path, "size_bytes": size, "sha256": digest.hexdigest()}


def _git_head_sha(workdir: Path) -> str:
    code, out = _git_read(workdir, ["git", "-c", "core.fsmonitor=false", "--no-optional-locks", "rev-parse", "HEAD"])
    if code != 0:
        return ""
    return _clean_sha(out.splitlines()[0] if out.splitlines() else "")


def _git_is_clean(workdir: Path) -> tuple[bool, str]:
    code, out = _git_read(
        workdir,
        ["git", "-c", "core.fsmonitor=false", "--no-optional-locks", "status", "--porcelain=v1", "--untracked-files=all", "-z"],
    )
    if code != 0:
        return False, "git_status_failed"
    if any(row and not _evidence_tool.is_card_copy(row.removeprefix("?? ")) for row in out.split("\0")):
        return False, "dirty_worktree"
    return True, ""


def _as_it_is(ws: Path, contract: Mapping[str, Any]) -> bool:
    """Whether a goal's check only looks at files, and at one that no commit holds, such as a file from outside."""
    if not contract.get("reads"):
        return False
    paths = [word for check in contract["verify_commands"] for word in check["argv"][1:] if word[0] != "-" and os.path.exists(ws / word)]
    code, seen = _git_read(ws, ["git", "--literal-pathspecs", "-c", "core.fsmonitor=false", "--no-optional-locks", "status", "--porcelain=v1",
                                "--untracked-files=all", "--ignored", "--", *(paths or ["."])])
    return code not in (0, None) or bool(seen) and all(line[:2] in ("??", "!!") for line in seen.splitlines())


def _commit_state(ws: Path, as_it_is: bool) -> tuple[str, bool, str]:
    """(HEAD, clean, why not); a folder that counts as it is has neither."""
    return ("", True, "") if as_it_is else (_git_head_sha(ws), *_git_is_clean(ws))


def _git_is_ancestor(workdir: Path, ancestor_sha: str, descendant_ref: str = "HEAD") -> bool:
    clean = _clean_sha(ancestor_sha)
    if not clean:
        return False
    code, _ = _git_read(
        workdir,
        ["git", "-c", "core.fsmonitor=false", "--no-optional-locks", "merge-base", "--is-ancestor", clean, descendant_ref],
    )
    return code == 0


def register_compiled_dag_contracts(
    *,
    omh_home: str | Path,
    board: str,
    dag_id: str,
    node_bindings: Mapping[str, Mapping[str, Any]],
    hermes_home: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Persist per-node verification/lineage contracts keyed by idempotency_key."""
    written: list[dict[str, Any]] = []
    board_name = _board_slug(board, hermes_home)
    now = _utc_now()
    for node_id, binding in sorted(node_bindings.items()):
        idempotency_key = str(binding.get("idempotency_key") or "").strip()
        if not idempotency_key:
            continue
        verify_required = bool(binding.get("verify_required", False))
        raw_commands = binding.get("verify_commands")
        commands: list[dict[str, Any]] = []
        checks_digest = ""
        if raw_commands:
            commands = normalize_verify_commands(raw_commands)
            checks_digest = compute_checks_digest(commands)
            verify_required = True
        parent_nodes = [str(p).strip() for p in binding.get("depends_on", []) if isinstance(p, str) and p.strip()]
        parent_idempotency_keys = [
            str(node_bindings[p].get("idempotency_key") or "").strip()
            for p in parent_nodes
            if p in node_bindings and str(node_bindings[p].get("idempotency_key") or "").strip()
        ]
        record: dict[str, Any] = {
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "board": board_name,
            "dag_id": str(dag_id),
            "node_id": str(node_id),
            "idempotency_key": idempotency_key,
            "verify_required": verify_required,
            "verify_commands": commands,
            "checks_digest": checks_digest,
            "depends_on_nodes": parent_nodes,
            "parent_idempotency_keys": parent_idempotency_keys,
            "lane_role": str(binding.get("lane_role") or ""),
            "registered_at": now,
        }
        _atomic_write_json(_contract_path(omh_home, board_name, idempotency_key, hermes_home), record)
        written.append(record)
    return written


def register_task_contract(
    *,
    omh_home: str | Path,
    board: str,
    task_id: str,
    verify_required: bool = True,
    verify_commands: Sequence[Mapping[str, Any]] | None = None,
    parent_task_ids: Sequence[str] = (),
    idempotency_key: str = "",
    dag_id: str = "",
    node_id: str = "",
    hermes_home: str | Path | None = None,
) -> dict[str, Any]:
    """Directly register or update a task-level verification/lineage contract."""
    clean_tid = _clean_task_id(task_id)
    if not clean_tid:
        raise ValueError(f"invalid task_id: {task_id!r}")
    board_name = _board_slug(board, hermes_home)
    commands = normalize_verify_commands(verify_commands) if verify_commands else []
    if verify_required and not commands:
        raise ValueError("verify_required=True requires at least one verify_command")
    checks_digest = compute_checks_digest(commands) if commands else ""
    existing = _read_json(_binding_path(omh_home, board_name, clean_tid, hermes_home)) or {}
    parents = sorted({_clean_task_id(p) for p in parent_task_ids if _clean_task_id(p)})
    record: dict[str, Any] = {
        **existing,
        "schema_version": BINDING_SCHEMA_VERSION,
        "board": board_name,
        "task_id": clean_tid,
        "idempotency_key": idempotency_key or str(existing.get("idempotency_key") or ""),
        "dag_id": dag_id or str(existing.get("dag_id") or ""),
        "node_id": node_id or str(existing.get("node_id") or ""),
        "verify_required": bool(verify_required or bool(commands)),
        "verify_commands": commands,
        "checks_digest": checks_digest,
        "parent_task_ids": parents or list(existing.get("parent_task_ids") or []),
        "updated_at": _utc_now(),
    }
    _atomic_write_json(_binding_path(omh_home, board_name, clean_tid, hermes_home), record)
    return record


def pinned_board_db(hermes_home: str | Path, board: object = "") -> Path | None:
    """The board file Hermes' tools use here: a worker's pin (`HERMES_KANBAN_DB`) outranks a board it names."""
    pin, slug = os.environ.get("HERMES_KANBAN_DB", "").strip(), str(board or "").strip().lower()
    fenced = os.environ.get("HERMES_KANBAN_TASK") or os.environ.get("HERMES_DELEGATED_CHILD_CONTEXT")
    return Path(pin).expanduser() if pin and (fenced or not slug) else kanban_db_path(hermes_home, slug)


def note_filing(*, omh_home: str | Path, hermes_home: str | Path, board_db: Path | None, task_id: object, session_id: str) -> None:
    """Note once what the turn that files a card may read: its worker may read the same, whatever becomes of the session or of who may write there.

    Only for a card the caller knows it made: Hermes answers a create under a used idempotency key with somebody's older card.
    A chat can write any `session_id` on a card, so that is not read. A worker files for whoever filed its own card.
    Without a note a worker gets nothing personal."""
    task_id, own = _clean_task_id(task_id), os.environ.get("HERMES_KANBAN_TASK", "")
    if own:
        try:
            from agent.delegation_context import owned_kanban_task  # a cron run inside a worker inherits the variable, not the card
            own = owned_kanban_task()
        except ImportError:
            pass
    note = filing_note(omh_home, hermes_home, own) if own else filing_access(omh_home, hermes_home, session_id)
    path = _filed_path(omh_home, board_db, task_id) if note and task_id and board_db else None
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.parent.is_symlink():
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as handle:
                json.dump(note, handle)
    except OSError:
        return  # noted before, or no note


def filing_note(omh_home: str | Path, hermes_home: str | Path, task_id: object) -> dict[str, Any]:
    """What the turn that filed this card of the current board could read, or {}."""
    task_id, board_db = _clean_task_id(task_id), pinned_board_db(hermes_home)
    path = _filed_path(omh_home, board_db, task_id) if task_id and board_db else None
    return path and _read_json(path) or {}


def bind_created_task_from_tool_result(
    *,
    omh_home: str | Path,
    hermes_home: str | Path,
    tool_args: Mapping[str, Any],
    tool_result: object,
    session_id: str = "",
) -> dict[str, Any] | None:
    """When ``kanban_create`` succeeds, note who filed the card and bind it to any registered DAG contract."""
    parsed = _parse_tool_result_dict(tool_result)
    if not parsed or parsed.get("ok") is not True:
        return None
    task_id = _clean_task_id(parsed.get("task_id"))
    if not task_id:
        return None
    board_name = _board_slug(tool_args.get("board"), hermes_home)
    if not tool_args.get("idempotency_key"):  # with one, Hermes does not say whether this call made the card
        note_filing(omh_home=omh_home, hermes_home=hermes_home, board_db=pinned_board_db(hermes_home, tool_args.get("board")),
                    task_id=task_id, session_id=session_id)
    idempotency_key = str(tool_args.get("idempotency_key") or "").strip()
    contract = _read_json(_contract_path(omh_home, board_name, idempotency_key, hermes_home)) if idempotency_key else None
    raw_parents = tool_args.get("parents")
    parent_ids = sorted(
        {_clean_task_id(p) for p in raw_parents if _clean_task_id(p)}
        if isinstance(raw_parents, Sequence) and not isinstance(raw_parents, (str, bytes))
        else set()
    )
    if contract is None and not idempotency_key:
        return None
    existing = _read_json(_binding_path(omh_home, board_name, task_id, hermes_home)) or {}
    record: dict[str, Any] = {
        **existing,
        "schema_version": BINDING_SCHEMA_VERSION,
        "board": board_name,
        "task_id": task_id,
        "idempotency_key": idempotency_key or str(existing.get("idempotency_key") or ""),
        "dag_id": str((contract or {}).get("dag_id") or existing.get("dag_id") or ""),
        "node_id": str((contract or {}).get("node_id") or existing.get("node_id") or ""),
        "verify_required": bool((contract or {}).get("verify_required", existing.get("verify_required", False))),
        "verify_commands": list((contract or {}).get("verify_commands") or existing.get("verify_commands") or []),
        "checks_digest": str((contract or {}).get("checks_digest") or existing.get("checks_digest") or ""),
        "parent_idempotency_keys": list((contract or {}).get("parent_idempotency_keys") or existing.get("parent_idempotency_keys") or []),
        "parent_task_ids": sorted(set(existing.get("parent_task_ids") or []) | set(parent_ids)),
        "updated_at": _utc_now(),
    }
    _atomic_write_json(_binding_path(omh_home, board_name, task_id, hermes_home), record)
    return record


def record_linked_parent_from_tool_result(
    *,
    omh_home: str | Path,
    hermes_home: str | Path,
    tool_args: Mapping[str, Any],
    tool_result: object,
) -> dict[str, Any] | None:
    """Record ``kanban_link(parent_id, child_id)`` edges in the child binding if one exists."""
    parsed = _parse_tool_result_dict(tool_result)
    if not parsed or parsed.get("ok") is not True:
        return None
    parent_id = _clean_task_id(tool_args.get("parent_id"))
    child_id = _clean_task_id(tool_args.get("child_id"))
    if not parent_id or not child_id:
        return None
    board_name = _board_slug(tool_args.get("board"), hermes_home)
    path = _binding_path(omh_home, board_name, child_id, hermes_home)
    existing = _read_json(path)
    if existing is None:
        return None
    parents = sorted(set(existing.get("parent_task_ids") or []) | {parent_id})
    existing["parent_task_ids"] = parents
    existing["updated_at"] = _utc_now()
    _atomic_write_json(path, existing)
    return existing


def _parse_tool_result_dict(tool_result: object) -> dict[str, Any] | None:
    if isinstance(tool_result, Mapping):
        return dict(tool_result)
    if not isinstance(tool_result, str) or not tool_result.strip():
        return None
    text = tool_result.strip()
    if text.startswith("[OMH board readback]") and "\n" in text:
        text = text.split("\n", 1)[1].strip()
    try:
        parsed = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _read_hermes_task_snapshot(
    hermes_home: str | Path,
    board: str,
    task_id: str,
) -> dict[str, Any] | None:
    """Read one task, its latest run, parents, and review_requested run from stock Hermes DB (read-only)."""
    clean_tid = _clean_task_id(task_id)
    if not clean_tid:
        return None
    db = kanban_db_path(hermes_home, board)
    if db is None or not db.is_file():
        return None
    conn: sqlite3.Connection | None = None
    try:
        conn = connect_readonly(db, timeout=0.25)
        conn.row_factory = sqlite3.Row
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
        select_cols = ["id", "status", "assignee", "workspace_kind", "workspace_path"]
        for optional in ("branch_name", "idempotency_key", "current_run_id", "body"):
            if optional in cols:
                select_cols.append(optional)
        row = conn.execute(
            f"SELECT {', '.join(select_cols)} FROM tasks WHERE id = ?",
            (clean_tid,),
        ).fetchone()
        if row is None:
            return None
        task = {col: row[col] for col in select_cols}
        runs = conn.execute(
            "SELECT id, status, outcome, metadata, started_at, ended_at FROM task_runs WHERE task_id = ? ORDER BY id DESC LIMIT 5",
            (clean_tid,),
        ).fetchall()
        latest_run = dict(runs[0]) if runs else None
        parents = [
            str(r[0])
            for r in conn.execute("SELECT parent_id FROM task_links WHERE child_id = ? ORDER BY parent_id", (clean_tid,)).fetchall()
            if _clean_task_id(r[0])
        ]
        review_req = conn.execute(
            "SELECT run_id, payload FROM task_events WHERE task_id = ? AND kind = 'review_requested' ORDER BY id DESC LIMIT 1",
            (clean_tid,),
        ).fetchone()
        # The last run that did the work: a review run, and the one Hermes opens for a close by hand, do none.
        task["work_run_id"] = next((run for run, payload in conn.execute(
            "SELECT run_id, payload FROM task_events WHERE task_id = ? AND kind = 'claimed' ORDER BY id DESC", (clean_tid,))
            if (_parse_tool_result_dict(payload) or {}).get("source_status") != "review"), None)
        claimed_src = ""
        if latest_run is not None:
            claimed = conn.execute(
                "SELECT payload FROM task_events WHERE task_id = ? AND kind = 'claimed' AND run_id = ? ORDER BY id DESC LIMIT 1",
                (clean_tid, latest_run["id"]),
            ).fetchone()
            if claimed and isinstance(claimed["payload"], str):
                try:
                    cp = json.loads(claimed["payload"])
                    if isinstance(cp, dict) and isinstance(cp.get("source_status"), str):
                        claimed_src = cp["source_status"]
                except (ValueError, RecursionError):
                    pass
        task["latest_run"] = latest_run
        task["goal"] = card_contract.goal(conn, clean_tid, task.get("body"))
        task["outcome"] = card_contract.is_outcome(conn, clean_tid)
        task["first_started_at"], task["first_run_id"] = conn.execute(
            "SELECT MIN(started_at), MIN(id) FROM task_runs WHERE task_id = ?", (clean_tid,)).fetchone()
        task["parent_ids"] = parents
        task["review_requested_run_id"] = int(review_req["run_id"]) if review_req and isinstance(review_req["run_id"], int) else None
        task["claimed_source_status"] = claimed_src
        return task
    except (OSError, sqlite3.Error):
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


def _card_contract(hermes_home: str | Path, board: str, task_id: str) -> dict[str, Any] | None:
    """The contract in the card's own body; None when the profile that works the card does not ask for one."""
    snap = _read_hermes_task_snapshot(hermes_home, board, task_id) or {}
    if (not card_contract.enabled(hermes_home, snap.get("assignee"))
            or card_contract.opened_by_omh(hermes_home, board, snap.get("idempotency_key"))):
        return None
    problem, commands = card_contract.read(snap.get("body")) if snap else (_CARD_UNREADABLE, [])
    return {"card": True, "card_problem": problem, "verify_required": True, "verify_commands": commands,
            "checks_digest": compute_checks_digest(commands) if commands else "",
            "reads": bool(snap.get("goal")) and all(check_command.program(check["argv"][0]) in check_command.READERS for check in commands)}


def load_task_contract(
    *,
    omh_home: str | Path,
    board: str,
    task_id: str,
    idempotency_key: str = "",
    hermes_home: str | Path | None = None,
) -> dict[str, Any] | None:
    """The contract registered for ``task_id``, else the one its card carries (`_card_contract`)."""
    board_name = _board_slug(board, hermes_home)
    found = _registered_contract(
        omh_home=omh_home, board=board_name, task_id=task_id, idempotency_key=idempotency_key, hermes_home=hermes_home)
    pinned = bool((found or {}).get("card"))
    if not hermes_home or not _clean_task_id(task_id) or ((found or {}).get("verify_commands") and not pinned):
        return found
    card = _card_contract(hermes_home, board_name, _clean_task_id(task_id))
    if card is None:
        return None if pinned else found  # switched off since the card started
    return found if pinned else {**(found or {}), **card}


def _registered_contract(
    *,
    omh_home: str | Path,
    board: str,
    task_id: str,
    idempotency_key: str = "",
    hermes_home: str | Path | None = None,
) -> dict[str, Any] | None:
    """Resolve the active verification/lineage contract OMH registered for ``task_id``."""
    clean_tid = _clean_task_id(task_id)
    if not clean_tid:
        return None
    board_name = _board_slug(board, hermes_home)
    binding = _read_json(_binding_path(omh_home, board_name, clean_tid, hermes_home))
    # A binding carries the contract only once `kanban_create` was observed or
    # the task was registered directly. `verify-task` and the completion
    # observer also write bare bindings (run heads only); such a binding must
    # not hide the idempotency-keyed contract, or one failed verify-task run
    # (or a task created outside this session's hooks) opens the gate.
    if binding is not None and ("verify_required" in binding or binding.get("verify_commands")):
        return binding
    idem = idempotency_key.strip() or str((binding or {}).get("idempotency_key") or "").strip()
    if not idem and hermes_home:
        snap = _read_hermes_task_snapshot(hermes_home, board_name, clean_tid)
        if snap and isinstance(snap.get("idempotency_key"), str):
            idem = snap["idempotency_key"].strip()
    if idem:
        contract = _read_json(_contract_path(omh_home, board_name, idem, hermes_home))
        if contract is not None:
            if binding is not None:
                return {**binding, **contract, "parent_task_ids": list(binding.get("parent_task_ids") or [])}
            return contract
    return binding


def load_task_receipt(
    *,
    omh_home: str | Path,
    board: str,
    task_id: str,
    hermes_home: str | Path | None = None,
) -> dict[str, Any] | None:
    """Load the latest OMH-minted verification receipt for ``task_id``, if any."""
    return load_lifecycle_receipt(omh_home, board=_board_slug(board, hermes_home), task_id=task_id)


def load_task_recorded_head_sha(
    *,
    omh_home: str | Path,
    board: str,
    task_id: str,
    run_id: int | None = None,
    hermes_home: str | Path | None = None,
) -> str:
    """Return the commit SHA observed by OMH for ``task_id`` (optionally scoped to ``run_id``)."""
    return load_lifecycle_recorded_head_sha(
        omh_home,
        board=_board_slug(board, hermes_home),
        task_id=task_id,
        run_id=run_id,
    )


def _resolve_target_run_id(snapshot: Mapping[str, Any], *, explicit_run_id: int | None = None) -> int | None:
    if isinstance(explicit_run_id, int) and not isinstance(explicit_run_id, bool) and explicit_run_id > 0:
        return explicit_run_id
    latest = snapshot.get("latest_run")
    latest_id = latest.get("id") if isinstance(latest, Mapping) else None
    current_id = snapshot.get("current_run_id")
    active_id = current_id if isinstance(current_id, int) and not isinstance(current_id, bool) and current_id > 0 else (
        latest_id if isinstance(latest_id, int) and not isinstance(latest_id, bool) and latest_id > 0 else None
    )
    status = str(snapshot.get("status") or "").strip().lower()
    claimed_src = str(snapshot.get("claimed_source_status") or "").strip().lower()
    is_review_run = status == "review" or claimed_src == "review"
    if isinstance(latest, Mapping) and isinstance(latest.get("metadata"), str):
        try:
            meta = json.loads(latest["metadata"])
            if isinstance(meta, dict) and str(meta.get("source_status") or "").strip().lower() == "review":
                is_review_run = True
        except (ValueError, RecursionError):
            pass
    rev_run = snapshot.get("review_requested_run_id")
    if is_review_run and isinstance(rev_run, int) and not isinstance(rev_run, bool) and rev_run > 0:
        if active_id is None or rev_run <= active_id:
            return rev_run
    return active_id


def _resolve_parent_commit_sha(
    *,
    omh_home: str | Path,
    hermes_home: str | Path,
    board: str,
    parent_id: str,
) -> str:
    snap = _read_hermes_task_snapshot(hermes_home, board, parent_id)
    if snap is not None:
        if str(snap.get("status") or "").strip().lower() not in {"done", "review", "archived"}:
            return ""
        parent_contract = load_task_contract(
            omh_home=omh_home,
            board=board,
            task_id=parent_id,
            idempotency_key=str(snap.get("idempotency_key") or ""),
            hermes_home=hermes_home,
        )
        target_run_id = _resolve_target_run_id(snap)
        if parent_contract and parent_contract.get("verify_required"):
            receipt = load_task_receipt(omh_home=omh_home, board=board, task_id=parent_id, hermes_home=hermes_home)
            if (
                receipt is not None
                and target_run_id is not None
                and _receipt_is_structurally_valid(receipt, expected_task_id=parent_id, contract=parent_contract)
                and receipt.get("run_id") == target_run_id
                and receipt.get("dirty") is False
                and receipt.get("ok") is True
                and all(c.get("status") == "passed" and c.get("exit_code") == 0 for c in receipt.get("checks", []))
            ):
                expected_digest = str(parent_contract.get("checks_digest") or "")
                if not expected_digest and parent_contract.get("verify_commands"):
                    expected_digest = compute_checks_digest(normalize_verify_commands(parent_contract["verify_commands"]))
                if expected_digest and receipt.get("checks_digest") == expected_digest:
                    return _clean_sha(receipt.get("commit_sha"))
            return ""
        recorded = load_task_recorded_head_sha(
            omh_home=omh_home,
            board=board,
            task_id=parent_id,
            run_id=target_run_id,
            hermes_home=hermes_home,
        )
        if recorded:
            return recorded
        latest = snap.get("latest_run")
        if isinstance(latest, Mapping) and isinstance(latest.get("metadata"), str):
            try:
                meta = json.loads(latest["metadata"])
                if isinstance(meta, dict):
                    sha = _clean_sha(meta.get("head_sha") or meta.get("commit_sha"))
                    if sha:
                        return sha
            except (ValueError, RecursionError):
                pass
        ws = str(snap.get("workspace_path") or "").strip()
        if ws and Path(ws).is_dir():
            return _git_head_sha(Path(ws))
        return ""
    return load_task_recorded_head_sha(omh_home=omh_home, board=board, task_id=parent_id, hermes_home=hermes_home)


def _required_parents(snapshot: Mapping[str, Any], contract: Mapping[str, Any]) -> list[str]:
    """Parents whose commit must be in HEAD. A card's own contract asks for none: its parent may hold no code."""
    return [] if contract.get("card") else sorted(set(snapshot.get("parent_ids") or []) | set(contract.get("parent_task_ids") or []))


def _check_parent_lineage(
    *,
    omh_home: str | Path,
    hermes_home: str | Path,
    board: str,
    workdir: Path,
    parent_ids: Sequence[str],
) -> tuple[bool, str, dict[str, str]]:
    """Verify that every parent's verified/recorded commit is an ancestor of ``workdir`` HEAD."""
    resolved: dict[str, str] = {}
    for parent_id in sorted({_clean_task_id(p) for p in parent_ids if _clean_task_id(p)}):
        parent_sha = _resolve_parent_commit_sha(
            omh_home=omh_home,
            hermes_home=hermes_home,
            board=board,
            parent_id=parent_id,
        )
        if not parent_sha:
            return False, f"parent_commit_unrecorded:{parent_id}", resolved
        if not _git_is_ancestor(workdir, parent_sha, "HEAD"):
            return False, f"parent_lineage_missing:{parent_id}:{parent_sha[:12]}", resolved
        resolved[parent_id] = parent_sha
    return True, "", resolved


def _verification_workspace(snapshot: Mapping[str, Any], contract: Mapping[str, Any],
                            override: str | Path | None = None) -> Path | None:
    # A card follows Hermes' assignment, never the caller's current directory.
    raw = str(snapshot.get("workspace_path") or "").strip()
    if override is not None and not contract.get("card"):
        raw = str(override)
    ws = Path(raw).expanduser() if raw else None
    if ws is None or (contract.get("card") and not ws.is_absolute()) or not ws.is_dir():
        return None
    return ws


def verify_kanban_task(
    *,
    omh_home: str | Path,
    hermes_home: str | Path,
    board: str,
    task_id: str,
    run_id: int | None = None,
    workdir_override: str | Path | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Run the registered verification contract for ``task_id`` and persist a host-minted receipt."""
    clean_tid = _clean_task_id(task_id)
    if not clean_tid:
        raise ValueError(f"invalid task_id: {task_id!r}")
    board_name = _board_slug(board, hermes_home)
    snapshot = _read_hermes_task_snapshot(hermes_home, board_name, clean_tid)
    if snapshot is None:
        raise ValueError(f"task_not_found:{clean_tid}")
    contract = load_task_contract(
        omh_home=omh_home,
        board=board_name,
        task_id=clean_tid,
        idempotency_key=str(snapshot.get("idempotency_key") or ""),
        hermes_home=hermes_home,
    )
    if contract is None or not contract.get("verify_commands"):
        raise ValueError(f"missing_verify_contract:{clean_tid}")

    commands = normalize_verify_commands(contract["verify_commands"])
    checks_digest = compute_checks_digest(commands)
    target_run_id = _resolve_target_run_id(snapshot, explicit_run_id=run_id)
    if target_run_id is None and snapshot.get("outcome"):
        target_run_id = 0  # a number that is where it should be is looked after before its first run too
    if target_run_id is None:
        raise ValueError(f"missing_active_run:{clean_tid}")

    ws = _verification_workspace(snapshot, contract, workdir_override)
    if ws is None:
        raise ValueError(f"workspace_unavailable:{clean_tid}")
    if workdir_override is not None and contract.get("card"):
        requested = Path(workdir_override).expanduser()
        if not requested.is_dir() or not ws.samefile(requested):
            raise ValueError(f"workspace_mismatch:{clean_tid}; work and verify in the card workspace; "
                             "for isolated development use workspace_kind worktree at creation")

    outputs = {cmd["deliverable"] for cmd in commands if "deliverable" in cmd}
    if outputs:
        task_root = str(snapshot.get("workspace_path") or "")
        if not task_root or ws.is_symlink() or not ws.samefile(Path(task_root).expanduser()):
            raise ValueError(f"deliverable_workspace_mismatch:{clean_tid}")
        ws = ws.resolve(strict=True)
    workdir_ref = lifecycle_workdir_ref(ws)
    as_it_is = _as_it_is(ws, contract)
    head_before, clean_before, clean_err = _commit_state(ws, as_it_is)
    if not head_before and not as_it_is:
        raise ValueError(f"git_head_unreadable:{clean_tid}; {_COMMIT_FIRST}")
    keep_receipt = partial(_persist_and_return_receipt, omh_home=omh_home, hermes_home=hermes_home, board=board_name, task_id=clean_tid,
                           run_id=target_run_id, workdir_ref=workdir_ref, commit_sha=head_before, checks_digest=checks_digest)
    if not clean_before:
        return keep_receipt(dirty=True, ok=False, checks=[], lineage_parents={}, refusal_reason=clean_err or "dirty_worktree")

    all_parents = _required_parents(snapshot, contract)
    lineage_ok, lineage_err, lineage_parents = _check_parent_lineage(
        omh_home=omh_home,
        hermes_home=hermes_home,
        board=board_name,
        workdir=ws,
        parent_ids=all_parents,
    )
    if not lineage_ok:
        return keep_receipt(dirty=False, ok=False, checks=[], lineage_parents=lineage_parents, refusal_reason=lineage_err)

    # Pin every declaration before any check runs. A later check may replace
    # an earlier one's output even when git status stays clean.
    stamps = {path: _deliverable_stamp(ws, path) for path in outputs}
    end = time.monotonic() + (limit or 0)
    check_results: list[dict[str, Any]] = []
    all_passed = True
    for cmd in commands:
        argv = list(cmd["argv"])
        unsafe = validate_verification_argv(argv) or (_not_in_commit(ws, argv) if contract.get("card") else None)
        if unsafe is not None:
            all_passed = False
            check_results.append(
                {
                    "check_id": cmd["check_id"],
                    "command_digest": lifecycle_command_digest(shlex.join(argv)),
                    "tier": cmd["tier"],
                    "status": "failed",
                    "exit_code": -1,
                    "artifact_refs": [],
                    "failure_excerpt": unsafe,
                }
            )
            continue
        # The contract's declared timeout (validated 1..86400) is the bound; a
        # hidden lower cap would time out a slow suite on every run and block
        # completion for good.
        timeout_s = max(0, end - time.monotonic()) if limit else int(cmd.get("timeout_s") or 60)
        run = run_check(argv, workdir=ws, timeout=timeout_s)
        outcome = str(run.get("outcome") or "")
        if limit and outcome == "timeout":
            raise TimeoutError(f"no answer within {limit} seconds")
        exit_code = run.get("exit_code") if isinstance(run.get("exit_code"), int) else -1
        output = str(run.get("output") or "")
        passed = _check_passed(argv, run)
        if not passed:
            all_passed = False
        entry: dict[str, Any] = {
            "check_id": cmd["check_id"],
            "command_digest": lifecycle_command_digest(shlex.join(argv)),
            "tier": cmd["tier"],
            "status": "passed" if passed else "failed",
            "exit_code": 0 if passed else (exit_code if exit_code != 0 else 5),
            "artifact_refs": [],
        }
        if not passed:
            entry["failure_excerpt"] = "verification_command_failed" if "deliverable" in cmd else _scrub_excerpt(output or outcome)
        check_results.append(entry)

    if outputs:
        for cmd, check in zip(commands, check_results, strict=True):
            if "deliverable" not in cmd or check["status"] != "passed":
                continue
            path = cmd["deliverable"]
            ref = _deliverable_ref(ws, head_before, path, stamps[path])
            if ref is None:
                check.update(status="failed", exit_code=-1, failure_excerpt="deliverable_missing_or_changed")
                all_passed = False
            else:
                check["artifact_refs"] = [ref]

    head_after, clean_after, clean_after_err = _commit_state(ws, as_it_is)
    dirty_final = not clean_after or head_after != head_before
    if dirty_final and outputs:
        for check in check_results:
            check["artifact_refs"] = []
    final_ok = all_passed and not dirty_final and bool(check_results)
    refusal = ""
    if not clean_after:
        refusal = clean_after_err or "worktree_dirtied_during_verification"
    elif head_after != head_before:
        refusal = "head_moved_during_verification"
    elif not all_passed:
        refusal = "checks_failed"

    return keep_receipt(dirty=dirty_final, ok=final_ok, checks=check_results, lineage_parents=lineage_parents, refusal_reason=refusal,
                        code=code_state(str(ws), head_before) if final_ok else "")


def _persist_and_return_receipt(
    *,
    omh_home: str | Path,
    hermes_home: str | Path,
    board: str,
    task_id: str,
    run_id: int,
    commit_sha: str,
    checks_digest: str,
    dirty: bool,
    ok: bool,
    checks: list[dict[str, Any]],
    lineage_parents: dict[str, str],
    refusal_reason: str = "",
    workdir_ref: str = "",
    code: str = "",
) -> dict[str, Any]:
    verified_at = _utc_now()
    receipt: dict[str, Any] = {
        "schema_version": RECEIPT_SCHEMA_VERSION,
        "task_id": task_id,
        "run_id": run_id,
        "commit_sha": commit_sha,
        "code": code,  # `code_state` of that commit; the workspace can be gone when somebody asks
        "snapshot_mode": "clean_worktree" if commit_sha else "folder",
        "workdir_ref": workdir_ref,
        "checks_digest": checks_digest,
        "verified_at": verified_at,
        "dirty": bool(dirty),
        "ok": bool(ok),
        "checks": checks,
        "lineage_parents": lineage_parents,
    }
    if refusal_reason:
        receipt["refusal_reason"] = refusal_reason
    envelope = {
        "schema_version": RECEIPT_LEDGER_SCHEMA_VERSION,
        "board": board,
        "task_id": task_id,
        "recorded_at": verified_at,
        "receipt": receipt,
    }
    # These two only serve DAG reuse, so they give way before the verdict is lost.
    if _is_too_large(envelope):
        for check in checks:
            check.pop("command_digest", None)
        if _is_too_large(envelope):
            del receipt["workdir_ref"]
    _atomic_write_json(_receipt_path(omh_home, board, task_id, hermes_home), envelope)

    # Record run head SHA on binding so downstream children and read-only views can bind strictly.
    bpath = _binding_path(omh_home, board, task_id, hermes_home)
    binding = _read_json(bpath) or {
        "schema_version": BINDING_SCHEMA_VERSION,
        "board": board,
        "task_id": task_id,
    }
    run_heads = dict(binding.get("run_heads") or {}) if isinstance(binding.get("run_heads"), Mapping) else {}
    if commit_sha:
        run_heads[str(run_id)] = commit_sha
    binding["run_heads"] = run_heads
    if ok and not dirty and commit_sha:
        binding["last_verified_commit_sha"] = commit_sha
        binding["last_verified_run_id"] = run_id
    binding["updated_at"] = verified_at
    _atomic_write_json(bpath, binding)
    return receipt


def record_completed_task_head_sha(
    *,
    omh_home: str | Path,
    hermes_home: str | Path,
    board: str,
    task_id: str,
) -> str:
    """After ``kanban_complete`` or ``kanban_request_review`` succeeds, stamp the observed git HEAD."""
    clean_tid = _clean_task_id(task_id)
    if not clean_tid:
        return ""
    board_name = _board_slug(board, hermes_home)
    snapshot = _read_hermes_task_snapshot(hermes_home, board_name, clean_tid)
    if snapshot is None:
        return ""
    ws_raw = str(snapshot.get("workspace_path") or "").strip()
    if not ws_raw or not Path(ws_raw).is_dir():
        return ""
    head = _git_head_sha(Path(ws_raw))
    if not head:
        return ""
    bpath = _binding_path(omh_home, board_name, clean_tid, hermes_home)
    binding = _read_json(bpath) or {
        "schema_version": BINDING_SCHEMA_VERSION,
        "board": board_name,
        "task_id": clean_tid,
    }
    run_id = _resolve_target_run_id(snapshot)
    run_heads = dict(binding.get("run_heads") or {}) if isinstance(binding.get("run_heads"), Mapping) else {}
    if run_id is not None:
        run_heads[str(run_id)] = head
    binding["run_heads"] = run_heads
    binding["completed_commit_sha"] = head
    binding["updated_at"] = _utc_now()
    _atomic_write_json(bpath, binding)
    return head


def _receipt_is_structurally_valid(
    receipt: Mapping[str, Any], *, expected_task_id: str, contract: Mapping[str, Any],
) -> bool:
    if receipt.get("schema_version") != RECEIPT_SCHEMA_VERSION:
        return False
    if receipt.get("task_id") != expected_task_id:
        return False
    run_id = receipt.get("run_id")
    if isinstance(run_id, bool) or not isinstance(run_id, int) or run_id <= 0:
        return False
    if not _clean_sha(receipt.get("commit_sha")) and receipt.get("snapshot_mode") != "folder":
        return False
    if receipt.get("snapshot_mode") not in _VALID_SNAPSHOT_MODES | {"folder"}:
        return False
    digest = receipt.get("checks_digest")
    if not isinstance(digest, str) or not _SHA256_HEX_RE.fullmatch(digest):
        return False
    verified_at = receipt.get("verified_at")
    if not isinstance(verified_at, str) or not _UTC_ISO_RE.fullmatch(verified_at):
        return False
    if not isinstance(receipt.get("dirty"), bool) or not isinstance(receipt.get("ok"), bool):
        return False
    checks = receipt.get("checks")
    if not isinstance(checks, list) or not checks:
        return False
    commands = contract.get("verify_commands") or []
    if not isinstance(commands, list) or not all(isinstance(cmd, Mapping) for cmd in commands):
        return False
    declared = any("deliverable" in cmd for cmd in commands)
    if declared and len(checks) != len(commands):
        return False
    for index, check in enumerate(checks):
        if not isinstance(check, Mapping):
            return False
        if not isinstance(check.get("check_id"), str) or not check["check_id"]:
            return False
        if check.get("tier") not in _VALID_CHECK_TIERS:
            return False
        if check.get("status") not in _VALID_CHECK_STATUSES:
            return False
        code = check.get("exit_code")
        if isinstance(code, bool) or not isinstance(code, int):
            return False
        refs = check.get("artifact_refs")
        if not isinstance(refs, list):
            return False
        if declared:
            cmd = commands[index]
            if check["check_id"] != cmd.get("check_id") or check["tier"] != cmd.get("tier"):
                return False
            if "deliverable" not in cmd and refs:
                return False
            if "deliverable" in cmd and (receipt["ok"] or refs):
                if len(refs) != 1 or not isinstance(refs[0], dict):
                    return False
                ref = refs[0]
                size = ref.get("size_bytes")
                if (set(ref) != {"path", "size_bytes", "sha256"} or ref["path"] != cmd["deliverable"]
                        or type(size) is not int or size < 0 or not isinstance(ref["sha256"], str)
                        or not _SHA256_HEX_RE.fullmatch(ref["sha256"])):
                    return False
                continue
        if not all(isinstance(r, str) for r in refs):
            return False
    return True


def evaluate_completion_gate(
    *,
    omh_home: str | Path,
    hermes_home: str | Path,
    board: str,
    task_id: str,
    tool_name: str,
) -> tuple[bool, str, str]:
    """Fail-closed gate for ``kanban_complete`` / ``kanban_request_review`` on contracted tasks.

    Returns ``(allowed, code, detail)``. `CHECKED` is the code where the receipt of the contract in
    force was accepted; every other yes has none: no contract, or one switched off, holds nothing back.
    """
    if tool_name not in _VALID_LIFECYCLE_GATED_TOOLS:
        return True, "", ""
    clean_tid = _clean_task_id(task_id)
    if not clean_tid:
        return True, "", ""
    board_name = _board_slug(board, hermes_home)
    snapshot = _read_hermes_task_snapshot(hermes_home, board_name, clean_tid)
    idem = str(snapshot.get("idempotency_key") or "") if snapshot else ""
    contract = load_task_contract(
        omh_home=omh_home,
        board=board_name,
        task_id=clean_tid,
        idempotency_key=idem,
        hermes_home=hermes_home,
    )
    if contract is None or not contract.get("verify_required"):
        return True, "", ""
    if snapshot is None:
        return False, "task_unreadable", f"could not read Hermes task {clean_tid} from board {board_name!r}"
    if contract.get("card_problem"):
        return False, "no_card_contract", str(contract["card_problem"])

    ws = _verification_workspace(snapshot, contract)
    if ws is None:
        return False, "workspace_unavailable", f"task {clean_tid} has no readable git workspace"
    as_it_is = _as_it_is(ws, contract)
    current_head, clean_now, clean_err = _commit_state(ws, as_it_is)
    if not current_head and not as_it_is:
        return False, "git_head_unreadable", f"could not resolve HEAD in workspace for {clean_tid}; {_COMMIT_FIRST}"
    if not clean_now:
        return False, clean_err or "dirty_worktree", f"workspace for {clean_tid} has uncommitted or untracked changes"

    all_parents = _required_parents(snapshot, contract)
    lineage_ok, lineage_err, _ = _check_parent_lineage(
        omh_home=omh_home,
        hermes_home=hermes_home,
        board=board_name,
        workdir=ws,
        parent_ids=all_parents,
    )
    if not lineage_ok:
        return False, "parent_lineage_missing", f"{clean_tid} failed parent commit ancestry check ({lineage_err})"

    target_run_id = _resolve_target_run_id(snapshot)
    if target_run_id is None:
        return False, "missing_active_run", f"task {clean_tid} has no active or reviewed run to bind verification"

    oldest = 0
    if contract.get("reads"):  # what passed may be gone since: no commit holds a file outside, not even behind a link
        try:
            verify_kanban_task(omh_home=omh_home, hermes_home=hermes_home, board=board_name, task_id=clean_tid, limit=_CLOSE_LOOK_SECONDS)
        except TimeoutError:  # that look says nothing, so what OMH saw earlier in this run decides
            oldest = snapshot.get("work_run_id") or target_run_id
        except (OSError, ValueError) as exc:
            return False, "check_not_run", str(exc)
    receipt = load_task_receipt(omh_home=omh_home, board=board_name, task_id=clean_tid, hermes_home=hermes_home)
    if receipt is None:
        return (
            False,
            "missing_receipt",
            f"no OMH verification receipt recorded for {clean_tid}; run `omh coding verify-task --board {board_name} --task-id {clean_tid}` first",
        )
    if not _receipt_is_structurally_valid(receipt, expected_task_id=clean_tid, contract=contract):
        return False, "malformed_receipt", f"verification receipt for {clean_tid} is malformed"
    # Hermes opens a new run for a close by hand. The commit and the checks below already tie a card's receipt.
    if receipt["run_id"] < oldest or receipt["run_id"] != target_run_id and not contract.get("card"):
        return (
            False,
            "stale_receipt_run",
            f"receipt run_id={receipt.get('run_id')} does not match target run_id={target_run_id}",
        )
    if _clean_sha(receipt.get("commit_sha")) != current_head:
        return (
            False,
            "stale_receipt_commit",
            f"receipt commit_sha={receipt.get('commit_sha')} does not match current HEAD={current_head}",
        )
    expected_digest = str(contract.get("checks_digest") or "")
    if not expected_digest and contract.get("verify_commands"):
        expected_digest = compute_checks_digest(normalize_verify_commands(contract["verify_commands"]))
    if not expected_digest or receipt.get("checks_digest") != expected_digest:
        return False, "checks_digest_mismatch", f"receipt checks_digest does not match registered contract for {clean_tid}"
    if receipt.get("dirty") is not False:
        return False, "dirty_worktree", f"verification receipt for {clean_tid} recorded dirty=True"
    if receipt.get("ok") is not True:
        failed = next((c for c in receipt["checks"] if c["status"] != "passed"), None)
        ended = f"; `{failed['check_id']}` ended with exit code {failed['exit_code']}" if failed else ""
        return False, "checks_failed", f"verification receipt for {clean_tid} recorded ok=False{ended}"
    if any(c.get("status") != "passed" or c.get("exit_code") != 0 for c in receipt.get("checks", [])):
        return False, "checks_failed", f"verification receipt for {clean_tid} contains a failed check"
    for cmd, check in zip(contract.get("verify_commands") or [], receipt["checks"]):
        if "deliverable" in cmd:
            path = cmd["deliverable"]
            try:
                root = ws.resolve(strict=True)
                ref = _deliverable_ref(root, current_head, path, _deliverable_stamp(root, path))
            except (OSError, RuntimeError):
                ref = None
            if ws.is_symlink() or ref != check["artifact_refs"][0]:
                return False, "deliverable_changed", f"a declared output for {clean_tid} is missing or changed"
    return True, CHECKED, ""


def kanban_lifecycle_pre_tool_directive(
    *,
    tool_name: object,
    tool_input: object,
    omh_home: str,
    hermes_home: str,
) -> dict[str, str] | None:
    """``pre_tool_call`` directive that fails closed on unverified contracted Kanban completions."""
    name = str(tool_name or "")
    if not omh_home or not hermes_home:
        return None
    args = tool_input if isinstance(tool_input, Mapping) else {}
    if name == "kanban_create":
        return _card_create_directive(args, omh_home, hermes_home)
    if name == "terminal":
        for tool, board, task_id in _cli_closes(str(args.get("command") or "")):
            contract = load_task_contract(omh_home=omh_home, board=board, task_id=task_id, hermes_home=hermes_home) or {}
            if contract.get("card") and contract["card_problem"] != _CARD_UNREADABLE:  # that id is on another board
                blocked = kanban_lifecycle_pre_tool_directive(
                    tool_name=tool, tool_input={"task_id": task_id, "board": board}, omh_home=omh_home, hermes_home=hermes_home)
                if blocked:
                    return blocked
        return None
    if name not in _VALID_LIFECYCLE_GATED_TOOLS:
        return None
    task_id = _clean_task_id(args.get("task_id")) or _clean_task_id(os.environ.get("HERMES_KANBAN_TASK"))
    if not task_id:
        return None
    board_name = _board_slug(args.get("board"), hermes_home)
    allowed, code, detail = evaluate_completion_gate(
        omh_home=omh_home,
        hermes_home=hermes_home,
        board=board_name,
        task_id=task_id,
        tool_name=name,
    )
    if allowed:
        unread = _unread_change(omh_home, hermes_home, board_name, task_id) if (name, code) == ("kanban_complete", CHECKED) else ""
        return {"action": "block", "message": unread} if unread else None
    if code == "no_card_contract":
        return {"action": "block", "message": f"OMH kept {task_id} open: {detail}."}
    return {
        "action": "block",
        "message": (
            f"OMH blocked `{name}` for {task_id} ({code}): {detail}. "
            f"Commit clean changes, ensure required parent commits are in HEAD ancestry, "
            f"and run `omh coding verify-task --board {board_name} --task-id {task_id}` before retrying."
        ),
    }


def code_state(where: str, commit: str = "HEAD") -> str:
    """The code of a commit in a workspace's whole repository as one digest, without its docs; "" where git cannot tell. Never raises."""
    try:
        code, files = _git_read(Path(where), ["git", "-c", "core.fsmonitor=false", "ls-tree", "-r", "--full-tree", commit]) if where else (None, "")  # no -z: git escapes a line end in a name, and text loses nothing
    except (OSError, ValueError):  # no folder any more, or a file name that is no text
        return ""
    kept = [line for line in files.split("\n") if line and dag_run.writes_code({"write_scope": [line.partition("\t")[2].strip('"')]})]
    return _sha256_text("\n".join(kept)) if code == 0 else ""


def _unread_change(omh_home: str, hermes_home: str, board: str, task_id: str) -> str:
    """Why a worker's checked card stays open once more: it changed code nobody else has read. Said once per run, so none gets stuck.
    Where OMH cannot tell, the card closes, and the same note gets it the line that nobody reviewed it (`card_review`)."""
    path, task = _binding_path(omh_home, board, task_id, hermes_home), _read_hermes_task_snapshot(hermes_home, board, task_id) or {}
    card, run, brief = _read_json(path) or {}, task.get("current_run_id") or 0, _sha256_text(str(task.get("body")))
    if task_id != os.environ.get("HERMES_KANBAN_TASK") or not card.get("card"):
        return ""
    where, since, own = str(task.get("workspace_path") or ""), task.get("first_started_at"), os.environ.get("HERMES_SESSION_ID", "")
    # What the card changed since its work started, or by commit time where OMH or this folder does not know the start.
    asks = [["git", "-c", "core.fsmonitor=false", "diff", "--no-relative", card.get("card_start"), "HEAD"],
            ["git", "-c", "core.fsmonitor=false", "log", "--no-relative", f"--since=@{int(since or 0)}"]]
    argv: list[str] = []
    code, ask = code_state(where), task.get("claimed_source_status") != "review" and card.get("card_read_asked") != run
    if ask:
        known, files = None, ""
        for argv in asks[not card.get("card_start"):1 + bool(since)] if where else ():
            known, files = _git_read(Path(where), [*argv, "--no-show-signature", "--format=", "--no-renames", "--name-only", "-z"])
            if known == 0:
                break
        ask = known == 0 and dag_run.writes_code({"write_scope": list(filter(None, files.split("\0")))})
        if ask or known != 0:
            card["card_read_asked"] = run
    if ask:
        before = card.get("card_read_in") or ["", ""]  # the session a reader was started in, and the card as it was then
        read_in = next((session for session in (own, before[0] if before[1] == brief else "")
                        if session and _card_review.was_read(code, Path(hermes_home) / "state.db", session, Path(omh_home))), "")
        card["card_read_in"], ask = [read_in or own, brief], not read_in
    try:
        _atomic_write_json(path, card)
    except OSError:  # without a note it would be sent away at every close
        return ""
    if not ask:
        return ""
    return (f"The check of {task_id} passed. Before OMH closes it, somebody else reads the change: start one delegate_task helper with the goal "
            f"`Review {task_id}: read git -C {shlex.quote(where)} {' '.join(argv[3:])}{' -p' * (argv[3] == 'log')} against the card, change nothing, "
            "name each fault with its line`. Settle what it "
            "finds, then call kanban_complete again. Without a helper that closes the card too, and OMH writes on it that nobody reviewed it.")


def _card_create_directive(args: Mapping[str, Any], omh_home: str, hermes_home: str) -> dict[str, str] | None:
    """Refuse a new card that could not start. A parked one (triage, blocked) is judged when it is claimed."""
    parked = str(args.get("triage")).strip().lower() in {"true", "1", "yes"} or args.get("initial_status") == "blocked"
    if parked or not card_contract.enabled(hermes_home, args.get("assignee")):
        return None
    key = str(args.get("idempotency_key") or "").strip()
    if key and (_read_json(_contract_path(omh_home, _board_slug(args.get("board"), hermes_home), key)) or {}).get("verify_commands"):
        return None
    problem, _ = card_contract.read(args.get("body"))
    if problem and card_contract.setting(Path(hermes_home), "main_session") == "free":
        problem += f". And {_outcome_card.HOW}" if "metric" in _outcome_card.lines(args.get("body")) else ""
    return {"action": "block", "message": f"OMH did not create this card: {problem}."} if problem else None


def _cli_closes(command: str) -> Iterator[tuple[str, str, str]]:
    """(gated tool, board, task id) for every `kanban complete <id>` a shell command runs, also inside quotes."""
    if "kanban" not in command:
        return
    for words in _segments(_tokens(command)):
        for word in words:
            if word != command and re.search(r"\s", word):
                yield from _cli_closes(word)
        rest = words[words.index("kanban") + 1:] if "kanban" in words else []
        board = next((after for option, after in zip(rest, rest[1:]) if option == "--board"), "")
        board = next((word[8:] for word in rest if word.startswith("--board=")), board)
        verb = next((word for word in rest if word in _CLI_GATED), "")
        for word in rest[rest.index(verb) + 1:] if verb else []:
            if _clean_task_id(word):
                yield _CLI_GATED[verb], board, word


def start_card(*, omh_home: str | Path, hermes_home: str | Path, board: str, task_id: str, run_id: int) -> str:
    """Judge a claimed card before its worker acts: the refusal, with the card blocked, or "".

    A card that may run gets its checks pinned to this run, so an edit of the body while the work is
    under way does not change what closes it. A review run keeps the checks of the work it reviews.
    """
    pinned = _registered_contract(omh_home=omh_home, board=board, task_id=task_id, hermes_home=hermes_home) or {}
    snapshot = _read_hermes_task_snapshot(hermes_home, board, task_id) or {}
    if pinned.get("verify_commands") and (
            not pinned.get("card") or pinned.get("card_run_id") == run_id or snapshot.get("claimed_source_status") == "review"):
        return ""
    card = _card_contract(hermes_home, board, task_id)
    if card is None:
        return ""
    if card["card_problem"]:
        reason = f"OMH did not start {task_id}: {card['card_problem']}"
        _block_card(board, task_id, reason, run_id=run_id)
        return reason
    _atomic_write_json(_binding_path(omh_home, board, task_id, hermes_home), {
        **(_read_json(_binding_path(omh_home, board, task_id, hermes_home)) or {}), **card, "card_run_id": run_id,
        "schema_version": BINDING_SCHEMA_VERSION, "board": board, "task_id": task_id, "updated_at": _utc_now()})
    return ""


def start_worker_card(*, omh_home: str | Path, hermes_home: str | Path) -> str:
    """`start_card` for the dispatched worker this process is, before its first model call."""
    if not os.environ.get("HERMES_KANBAN_TASK"):
        return ""
    try:
        from agent.delegation_context import owned_kanban_task
    except ImportError:
        return ""
    task_id, run_id = _clean_task_id(owned_kanban_task()), os.environ.get("HERMES_KANBAN_RUN_ID", "")
    if not task_id or not run_id.isdecimal():
        return ""
    board = _board_slug("", hermes_home)
    refusal = start_card(omh_home=omh_home, hermes_home=hermes_home, board=board, task_id=task_id, run_id=int(run_id))
    if not refusal:
        _look_before_work(omh_home, hermes_home, board, task_id)
    return refusal


def _note_start(path: Path, task: Mapping[str, Any]) -> None:
    """Note once the commit a card's first run starts from, and the code a run claimed as the review starts on (`_unread_change`, `card_review`)."""
    note, run, where = _read_json(path) or {}, task.get("current_run_id"), str(task.get("workspace_path") or "")
    codes = note.get("card_codes") or {}
    if task.get("claimed_source_status") == "review" and str(run) not in codes:
        _atomic_write_json(path, {**note, "card_codes": {**codes, str(run): code_state(where)}})
    elif note.get("card") and "card_start" not in note and where and run == task["first_run_id"]:
        _atomic_write_json(path, {**note, "card_start": _git_head_sha(Path(where))})


def _look_before_work(omh_home: str | Path, hermes_home: str | Path, board: str, task_id: str) -> None:
    """Say on the card when its checks pass before the work began: passing them again then proves nothing new.

    They run once, in the worker's own checkout, as they do at the close. No failure in here stops a card.
    """
    try:
        _note_start(_binding_path(omh_home, board, task_id, hermes_home), _read_hermes_task_snapshot(hermes_home, board, task_id) or {})
        contract = load_task_contract(omh_home=omh_home, board=board, task_id=task_id, hermes_home=hermes_home) or {}
        if not contract.get("card") or contract.get("card_looked_at") == contract["checks_digest"]:
            return
        _atomic_write_json(_binding_path(omh_home, board, task_id, hermes_home), {**contract, "card_looked_at": contract["checks_digest"]})
        task = _read_hermes_task_snapshot(hermes_home, board, task_id) or {}
        ws = Path(task.get("workspace_path") or "")
        if not ws.is_absolute() or not ws.is_dir() or not _git_is_clean(ws)[0]:
            return
        head = _git_head_sha(ws)
        _, committed = _git_read(ws, ["git", "-c", "core.fsmonitor=false", "log", "-1", "--no-show-signature", "--format=%ct", head])
        if int(committed) > task["first_started_at"]:
            return  # an earlier run of this card may have worked already
        passed = passes_now(ws, contract["verify_commands"])
        # A check that wrote files or committed says nothing about the state before the work. What it wrote stays, as it does when
        # the worker runs it: a reset here could erase what a person or another card saved meanwhile.
        if passed and _git_head_sha(ws) == head and _git_is_clean(ws)[0]:
            from hermes_cli import kanban_db, kanban_db_connect  # Hermes host modules, not bundle siblings
            checks = " and ".join(f"`{shlex.join(check['argv'])}`" for check in contract["verify_commands"])
            with kanban_db_connect.connect_closing(board=board) as conn:
                if conn.execute("SELECT 1 FROM tasks WHERE id = ? AND status = 'running'", (task_id,)).fetchone():
                    kanban_db.add_comment(conn, task_id, "omh", f"This card's check already passed before the work began ({checks}), "
                                                                "so passing it again proves nothing new.")
    except Exception as exc:
        print(f"OMH did not look at the check of {task_id} before the work: {type(exc).__name__}", file=sys.stderr)


def passes_now(ws: Path, commands: Sequence[Mapping[str, Any]]) -> bool:
    """Whether every check passes in this folder, committed or not, within the time a hook has."""
    end = time.monotonic() + _FIRST_LOOK_SECONDS
    return bool(commands) and all(
        _not_in_commit(ws, check["argv"]) is None
        and _check_passed(check["argv"], run_check(check["argv"], workdir=ws, timeout=max(0, end - time.monotonic())))
        for check in commands)


def closing_receipt(*, omh_home: str | Path, hermes_home: str | Path, board: str, task_id: str, run_id: object = None) -> dict[str, Any]:
    """The receipt a finished card stands on once Hermes removed its scratch workspace, which it does before it fires the hook: the one that
    passed the checks of the contract in force, in the last run that worked or after it. Else {}: an earlier run's, or a refused check, says nothing."""
    contract = load_task_contract(omh_home=omh_home, board=board, task_id=task_id, hermes_home=hermes_home) or {}
    receipt = load_task_receipt(omh_home=omh_home, board=board, task_id=task_id, hermes_home=hermes_home) or {}
    worked = (_read_hermes_task_snapshot(hermes_home, board, task_id) or {}).get("work_run_id") or run_id
    fits = (receipt.get("ok") is True and isinstance(worked, int) and receipt.get("run_id", 0) >= worked
            and receipt.get("checks_digest") == contract.get("checks_digest"))
    return receipt if fits else {}


def reopen_unverified_card(*, omh_home: str | Path, hermes_home: str | Path, board: str, task_id: str, run_id: object) -> str:
    """Take back a close no check stands behind, whichever process made it; the reason, or "".

    A close from a profile without OMH never gets here, and nothing takes it back. So the line of proof goes on the card
    when there is one, and names the close it stands behind by the time Hermes shows for it: a close without a line of its own was not checked."""
    contract = load_task_contract(omh_home=omh_home, board=board, task_id=task_id, hermes_home=hermes_home)
    if not (contract or {}).get("card"):
        return ""
    allowed, code, detail = evaluate_completion_gate(
        omh_home=omh_home, hermes_home=hermes_home, board=board, task_id=task_id, tool_name="kanban_complete")
    checked = code == CHECKED
    if code == "workspace_unavailable":
        allowed = checked = bool(closing_receipt(omh_home=omh_home, hermes_home=hermes_home, board=board, task_id=task_id, run_id=run_id))
    if checked:
        _note_check(board, task_id, load_task_receipt(omh_home=omh_home, board=board, task_id=task_id, hermes_home=hermes_home) or {})
    if allowed:
        return ""
    reason = f"OMH reopened {task_id}: it was closed without a passing check ({code}): {detail}"
    return reason if _block_card(board, task_id, reason, reopen=True) else ""


def _note_check(board: str, task_id: str, receipt: Mapping[str, Any]) -> None:
    if receipt.get("ok") is not True:
        return
    try:
        from hermes_cli import kanban_db, kanban_db_connect  # Hermes host modules, not bundle siblings
        checks = ", ".join(f"`{check['check_id']}`" for check in receipt["checks"])
        with kanban_db_connect.connect_closing(board=board) as conn:
            where = f"on commit {receipt['commit_sha'][:10]}" if receipt["commit_sha"] else "in the folder as it was"
            closed = conn.execute("SELECT completed_at FROM tasks WHERE id = ?", (task_id,)).fetchone()[0]
            if closed:
                at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(closed))
                kanban_db.add_comment(conn, task_id, "omh", f"✓ OMH checked the close of {at}: {checks} passed {where}")
    except (ImportError, OSError, ValueError, KeyError, sqlite3.Error) as error:
        print(f"OMH could not note the check of {task_id}: {type(error).__name__}", file=sys.stderr)


def unpin_card(*, omh_home: str | Path, hermes_home: str | Path, board: object, task_id: str) -> None:
    """The card's text changed by its owner's wish, so the check of the old text no longer closes it, not even by hand."""
    path = _binding_path(omh_home, board, task_id, hermes_home)
    pinned = _read_json(path) or {}
    if pinned.get("card"):
        pins = {"card", "reads", "card_problem", "card_run_id", "verify_required", "verify_commands", "checks_digest"}
        _atomic_write_json(path, {key: value for key, value in pinned.items() if key not in pins})


def _block_card(board: str, task_id: str, reason: str, *, run_id: int | None = None, reopen: bool = False) -> bool:
    """Block the card through Hermes, so the board shows why. Hermes has no call that reopens a done card."""
    try:
        from hermes_cli import kanban_db, kanban_db_connect  # Hermes host modules, not bundle siblings
        with kanban_db_connect.connect_closing(board=board) as conn:
            if reopen:
                with kanban_db.write_txn(conn):
                    changed = conn.execute(
                        "UPDATE tasks SET status = 'ready', completed_at = NULL WHERE id = ? AND status = 'done'", (task_id,)).rowcount
                if changed != 1:
                    return False
            done = kanban_db.block_task(conn, task_id, reason=reason, kind="needs_input", expected_run_id=run_id)
            if reopen:
                kanban_db.invalidate_descendants_for_parent_reopen(conn, task_id, author="omh")
    except (ImportError, OSError, ValueError, sqlite3.Error):
        return False
    if done:
        print(reason, file=sys.stderr)
    return done


def kanban_lifecycle_post_tool_observe(
    *,
    tool_name: object,
    tool_input: object,
    result: object,
    status: str,
    omh_home: str,
    hermes_home: str,
    session_id: str = "",
) -> None:
    """Observe successful stock Kanban calls to maintain OMH task bindings and commit lineage."""
    if not omh_home or not hermes_home or status.strip().lower() == "blocked":
        return
    name = str(tool_name or "")
    args = tool_input if isinstance(tool_input, Mapping) else {}
    try:
        if name == "kanban_create":
            bind_created_task_from_tool_result(
                omh_home=omh_home,
                hermes_home=hermes_home,
                tool_args=args,
                tool_result=result,
                session_id=session_id,
            )
        elif name == "kanban_link":
            record_linked_parent_from_tool_result(
                omh_home=omh_home,
                hermes_home=hermes_home,
                tool_args=args,
                tool_result=result,
            )
        elif name in _VALID_LIFECYCLE_GATED_TOOLS:
            parsed = _parse_tool_result_dict(result)
            if parsed is None or parsed.get("ok") is True:
                task_id = _clean_task_id(args.get("task_id")) or _clean_task_id(os.environ.get("HERMES_KANBAN_TASK"))
                if task_id:
                    record_completed_task_head_sha(
                        omh_home=omh_home,
                        hermes_home=hermes_home,
                        board=_board_slug(args.get("board"), hermes_home),
                        task_id=task_id,
                    )
    except (OSError, ValueError, TypeError):
        return


def worker_lineage_context_line(*, omh_home: str | Path, hermes_home: str | Path) -> str:
    """Compact one-line lineage & verification reminder for a dispatched Kanban worker turn."""
    task_id = _clean_task_id(os.environ.get("HERMES_KANBAN_TASK"))
    if not task_id or not omh_home or not hermes_home:
        return ""
    board_name = _board_slug(os.environ.get("HERMES_KANBAN_BOARD"), hermes_home)
    snapshot = _read_hermes_task_snapshot(hermes_home, board_name, task_id)
    idem = str(snapshot.get("idempotency_key") or "") if snapshot else ""
    contract = load_task_contract(
        omh_home=omh_home,
        board=board_name,
        task_id=task_id,
        idempotency_key=idem,
        hermes_home=hermes_home,
    )
    if contract is None or not contract.get("verify_required"):
        return ""
    all_parents = _required_parents(snapshot or {}, contract)
    parent_parts: list[str] = []
    for pid in all_parents[:4]:
        sha = _resolve_parent_commit_sha(omh_home=omh_home, hermes_home=hermes_home, board=board_name, parent_id=pid)
        parent_parts.append(f"{pid}@{sha[:12]}" if sha else f"{pid}@unrecorded")
    lineage_note = f" Required parent commits in HEAD: {', '.join(parent_parts)}." if parent_parts else ""
    needs = "OMH's own look at its files (commit what you changed; a file from outside stays as it is):" if contract.get("reads") else "a clean commit and"
    return (
        f"[OMH kanban lifecycle] Task {task_id} on board {board_name} requires {needs} "
        f"`omh coding verify-task --board {board_name} --task-id {task_id}` before completion/review.{lineage_note}"
        + (" Work, commit and verify in HERMES_KANBAN_WORKSPACE, not a second checkout." if contract.get("card") else "")
    )


from . import card_review as _card_review  # noqa: E402 - it reads through this module
from . import outcome_card as _outcome_card  # noqa: E402 - it runs its commands through this module
