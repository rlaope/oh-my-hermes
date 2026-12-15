"""Trusted runner receipts for opt-in observed criteria on Kanban-bound DAG runs (#3629).

A prose-only DAG criterion (`{id, text}`) continues to be judged by a verify
node's `CRITERION <id> #<attempt>: met - ...` handoff line. When a criterion
opts into observed verification by declaring `check` (`{id, text, check}`) on a
Kanban-bound DAG run (`kanban_dispatch` present), settling the verifier as
accepted and passing `kanban_dag_guard.completion_directive` require an
independent runner receipt bound to:

- the native Kanban dispatch (`kanban_dispatch`) and DAG run (`run`),
- the criterion id (`criterion`) and declared check identity (`check`),
- the verify node (`node`) and current attempt token (`attempt_token`), and
- the exact evaluated workspace tree including dirty/untracked changes (`tree_digest`).

Receipts live under `<omh_home>/runtime/kanban_dag_evidence/`, which
`evidence_store_guard` protects from model `write_file`/`patch` edits. Nothing
here reads or executes commands supplied by a handoff file.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
from typing import Any, Final

from . import dag_run
from .kanban_board_reader import conversation_session_ids
from .kanban_receipt_store import load_lifecycle_receipt
from .runtime_reader import reading_session_id

EVIDENCE_RECEIPT_SCHEMA: Final = "omh_kanban_dag_evidence/v1"
EVIDENCE_STORE_DIR: Final = "kanban_dag_evidence"
VALID_EVIDENCE_STATUSES: Final = frozenset({"passed", "failed", "skipped"})
VALID_EVIDENCE_SOURCES: Final = frozenset({"omh_gather_evidence", "kanban_lifecycle", "host_ci"})
_DISPATCH_RE: Final = re.compile(r"[0-9a-f]{64}\Z")
_TREE_DIGEST_RE: Final = re.compile(r"tree:[0-9a-f]{64}\Z")
_RUN_OR_ID_RE: Final = re.compile(r"[a-z0-9][a-z0-9-]{0,31}\Z")
_ATTEMPT_RE: Final = re.compile(r"[A-Za-z0-9]{1,16}\Z")
_MAX_RECEIPT_BYTES: Final = 32_768
_GIT_TIMEOUT_SECONDS: Final = 15
_MAX_WALK_FILES: Final = 4_000
_MAX_FILE_BYTES: Final = 2 * 1024 * 1024
_IGNORED_WALK_DIRS: Final = frozenset({".git", "__pycache__", ".venv", "node_modules", ".pytest_cache", ".mypy_cache"})
_PYTEST_ZERO_PASSED_RE: Final = re.compile(
    r"(?:no tests ran|\b0 passed\b|\bcollected 0 items\b)", re.IGNORECASE
)
_PYTEST_SKIPPED_ONLY_RE: Final = re.compile(r"\b\d+\s+(?:skipped|deselected|xfailed)\b", re.IGNORECASE)
_PYTEST_PASSED_RE: Final = re.compile(r"\b([1-9]\d*)\s+passed\b", re.IGNORECASE)


def normalize_check_id(value: object) -> str:
    """Canonical single-space form for comparing a declared check against a runner check."""
    return " ".join(str(value or "").strip().split())


def _hash_file_bytes(path: Path, digest: hashlib._Hash) -> None:
    if path.is_symlink():
        digest.update(b"L:")
        try:
            digest.update(os.readlink(path).encode("utf-8", errors="surrogateescape"))
        except OSError:
            digest.update(b"<unreadable-link>")
        digest.update(b"\x00")
        return
    try:
        size = path.stat().st_size
    except OSError:
        digest.update(b"E\x00")
        return
    digest.update(f"F:{size}:".encode("ascii"))
    if size <= _MAX_FILE_BYTES:
        try:
            with path.open("rb") as handle:
                while chunk := handle.read(65536):
                    digest.update(chunk)
        except OSError:
            digest.update(b"<unreadable>")
    else:
        # Hash head + tail + size for oversized files without blowing memory.
        try:
            with path.open("rb") as handle:
                digest.update(handle.read(65536))
                handle.seek(max(0, size - 65536))
                digest.update(handle.read(65536))
        except OSError:
            digest.update(b"<unreadable>")
    digest.update(b"\x00")


def _git_output(result: Mapping[str, object]) -> tuple[int, str]:
    code = result.get("exit_code")
    if result.get("outcome") != "exited" or not isinstance(code, int) or isinstance(code, bool):
        return -1, ""
    return code, str(result.get("output") or "")


def _git_tree_digest(root: Path) -> str:
    rc, inside = _git_output(
        _evidence_tool.run_verification_command(["git", "rev-parse", "--is-inside-work-tree"], workdir=root, timeout=_GIT_TIMEOUT_SECONDS)
    )
    if rc != 0 or inside.strip() != "true":
        return ""
    rc_top, top_raw = _git_output(
        _evidence_tool.run_verification_command(["git", "rev-parse", "--show-toplevel"], workdir=root, timeout=_GIT_TIMEOUT_SECONDS)
    )
    if rc_top != 0 or not top_raw.strip():
        return ""
    repo_root = Path(top_raw.strip())
    rc_head, head_raw = _git_output(
        _evidence_tool.run_verification_command(["git", "rev-parse", "HEAD"], workdir=repo_root, timeout=_GIT_TIMEOUT_SECONDS)
    )
    head_sha = head_raw.strip() if rc_head == 0 and head_raw.strip() else "UNBORN"

    rc_staged, staged = _git_output(
        _evidence_tool.run_verification_command(
            ["git", "diff", "--cached", "--binary", "--no-ext-diff", "--no-textconv"],
            workdir=repo_root,
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    )
    rc_unstaged, unstaged = _git_output(
        _evidence_tool.run_verification_command(
            ["git", "diff", "--binary", "--no-ext-diff", "--no-textconv"],
            workdir=repo_root,
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    )
    rc_untracked, untracked_raw = _git_output(
        _evidence_tool.run_verification_command(
            ["git", "ls-files", "--others", "--exclude-standard"],
            workdir=repo_root,
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    )
    if rc_staged != 0 or rc_unstaged != 0 or rc_untracked != 0:
        return ""

    h = hashlib.sha256()
    h.update(b"git-tree/v1\x00HEAD:")
    h.update(head_sha.encode("utf-8", errors="surrogateescape"))
    h.update(b"\x00STAGED:")
    h.update(hashlib.sha256(staged.encode("utf-8", errors="surrogateescape")).digest())
    h.update(b"\x00UNSTAGED:")
    h.update(hashlib.sha256(unstaged.encode("utf-8", errors="surrogateescape")).digest())
    h.update(b"\x00UNTRACKED:")
    entries = sorted(line for line in untracked_raw.splitlines() if line)
    for rel in entries[:_MAX_WALK_FILES]:
        h.update(rel.encode("utf-8", errors="surrogateescape"))
        h.update(b":")
        _hash_file_bytes(repo_root / rel, h)
    if len(entries) > _MAX_WALK_FILES:
        h.update(f"TRUNC:{len(entries)}".encode("ascii"))
    return f"tree:{h.hexdigest()}"


def _dir_tree_digest(root: Path) -> str:
    h = hashlib.sha256()
    h.update(b"dir-tree/v1\x00")
    count = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(name for name in dirnames if name not in _IGNORED_WALK_DIRS)
        rel_dir = Path(dirpath).relative_to(root)
        for fname in sorted(filenames):
            if count >= _MAX_WALK_FILES:
                h.update(b"TRUNC\x00")
                return f"tree:{h.hexdigest()}"
            rel_path = (rel_dir / fname).as_posix()
            h.update(rel_path.encode("utf-8", errors="surrogateescape"))
            h.update(b":")
            _hash_file_bytes(Path(dirpath) / fname, h)
            count += 1
    return f"tree:{h.hexdigest()}"


def workspace_tree_digest(workspace: str | Path | None) -> str:
    """Exact SHA-256 digest of the workspace tree, including staged, unstaged, and untracked changes."""
    if not workspace:
        return ""
    path = Path(workspace).expanduser()
    if path.is_symlink() or not path.is_dir():
        return ""
    resolved = path.resolve()
    git_digest = _git_tree_digest(resolved)
    return git_digest or _dir_tree_digest(resolved)


def _git_clean_head(workspace: str | Path | None) -> str:
    """Return 40-hex HEAD SHA only when the git worktree has no staged, unstaged, or untracked changes."""
    if not workspace:
        return ""
    path = Path(workspace).expanduser()
    if path.is_symlink() or not path.is_dir():
        return ""
    resolved = path.resolve()
    rc, inside = _git_output(
        _evidence_tool.run_verification_command(["git", "rev-parse", "--is-inside-work-tree"], workdir=resolved, timeout=_GIT_TIMEOUT_SECONDS)
    )
    if rc != 0 or inside.strip() != "true":
        return ""
    rc_status, status_raw = _git_output(
        _evidence_tool.run_verification_command(["git", "status", "--porcelain"], workdir=resolved, timeout=_GIT_TIMEOUT_SECONDS)
    )
    if rc_status != 0 or status_raw.strip():
        return ""
    rc_head, head_raw = _git_output(
        _evidence_tool.run_verification_command(["git", "rev-parse", "HEAD"], workdir=resolved, timeout=_GIT_TIMEOUT_SECONDS)
    )
    head = head_raw.strip().lower()
    return head if rc_head == 0 and re.fullmatch(r"[0-9a-f]{40}", head) else ""


def receipt_path(omh_home: str | Path, dispatch_digest: str, run: str, criterion_id: str) -> Path | None:
    if (
        not _DISPATCH_RE.fullmatch(dispatch_digest)
        or not _RUN_OR_ID_RE.fullmatch(run)
        or not _RUN_OR_ID_RE.fullmatch(criterion_id)
    ):
        return None
    base = Path(omh_home).expanduser() / "runtime" / EVIDENCE_STORE_DIR
    return base / dispatch_digest / run / f"{criterion_id}.json"


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("evidence receipt path cannot be a symlink")
    data = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
    tmp = path.with_name(f".{path.name}.{os.getpid()}-{secrets.token_hex(6)}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists() and not tmp.is_symlink():
            tmp.unlink()


def read_observed_receipt(
    omh_home: str | Path,
    *,
    dispatch_digest: str,
    run: str,
    criterion_id: str,
) -> dict[str, Any] | None:
    path = receipt_path(omh_home, dispatch_digest, run, criterion_id)
    if path is None or path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        return None
    try:
        if path.stat().st_size > _MAX_RECEIPT_BYTES:
            return None
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(parsed, dict) or parsed.get("schema_version") != EVIDENCE_RECEIPT_SCHEMA:
        return None
    if parsed.get("status") not in VALID_EVIDENCE_STATUSES or parsed.get("source") not in VALID_EVIDENCE_SOURCES:
        return None
    if not isinstance(parsed.get("tree_digest"), str) or not _TREE_DIGEST_RE.fullmatch(parsed["tree_digest"]):
        return None
    return parsed


def record_observed_receipt(
    omh_home: str | Path,
    *,
    dispatch_digest: str,
    run: str,
    node: str,
    attempt_token: str,
    criterion: str,
    check: str,
    tree_digest: str,
    status: str,
    source: str,
    exit_code: int | None = None,
) -> dict[str, Any]:
    """Persist an independent trusted runner receipt bound to one criterion and exact tree."""
    clean_check = normalize_check_id(check)
    if (
        not _DISPATCH_RE.fullmatch(dispatch_digest)
        or not _RUN_OR_ID_RE.fullmatch(run)
        or not _RUN_OR_ID_RE.fullmatch(node)
        or not _RUN_OR_ID_RE.fullmatch(criterion)
        or not _ATTEMPT_RE.fullmatch(attempt_token)
        or not clean_check
        or not _TREE_DIGEST_RE.fullmatch(tree_digest)
        or status not in VALID_EVIDENCE_STATUSES
        or source not in VALID_EVIDENCE_SOURCES
    ):
        raise ValueError("invalid observed evidence receipt binding")
    path = receipt_path(omh_home, dispatch_digest, run, criterion)
    if path is None:
        raise ValueError("invalid observed evidence receipt path")
    receipt: dict[str, Any] = {
        "schema_version": EVIDENCE_RECEIPT_SCHEMA,
        "kanban_dispatch": dispatch_digest,
        "run": run,
        "node": node,
        "attempt_token": attempt_token,
        "criterion": criterion,
        "check": clean_check,
        "tree_digest": tree_digest,
        "status": status,
        "source": source,
        "exit_code": exit_code if isinstance(exit_code, int) and not isinstance(exit_code, bool) else None,
        "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    _write_json_atomic(path, receipt)
    return receipt


def classify_probe_status(result: Mapping[str, Any]) -> str:
    """Map an allowlisted `omh_gather_evidence` command result to passed/failed/skipped."""
    exit_code = result.get("exit_code")
    combined = "\n".join(
        str(result.get(key) or "") for key in ("output", "stdout", "stderr", "reason") if result.get(key)
    )
    if exit_code == 5:
        return "skipped"
    if result.get("passed") is not True:
        # `evidence_tool` rejects `Ran 0 tests` with passed=False and exit_code=0 (Python 3.11).
        if exit_code == 0 and (
            "Ran 0 tests" in combined
            or "no tests ran" in combined.lower()
            or _PYTEST_ZERO_PASSED_RE.search(combined) is not None
        ):
            return "skipped"
        return "failed"
    # Even on exit 0, refuse pytest runs that reported 0 passed or only skipped/deselected tests.
    if _PYTEST_ZERO_PASSED_RE.search(combined) and not _PYTEST_PASSED_RE.search(combined):
        return "skipped"
    if _PYTEST_SKIPPED_ONLY_RE.search(combined) and not _PYTEST_PASSED_RE.search(combined):
        return "skipped"
    return "passed"


def record_from_evidence_probe(
    *,
    omh_home: str | Path,
    hermes_home: str | Path,
    session_id: str,
    dispatch_digest: str,
    command_text: str,
    result: Mapping[str, Any],
    tree_before: str,
    tree_after: str,
) -> list[dict[str, Any]]:
    """Bind a trusted `omh_gather_evidence` probe result to matching observed criteria of active Kanban DAGs."""
    if not dispatch_digest or not session_id or not tree_before or not tree_after:
        return []
    clean_cmd = normalize_check_id(command_text)
    if not clean_cmd:
        return []
    # A tree that mutated while the command ran cannot attest a stable revision.
    if tree_before != tree_after:
        return []
    status = classify_probe_status(result)
    durable = reading_session_id(str(hermes_home), session_id)
    if not durable:
        return []
    recorded: list[dict[str, Any]] = []
    segments = sorted({durable, *conversation_session_ids(str(hermes_home), durable)})
    for segment in segments:
        for record, path in dag_run.session_runs(Path(omh_home), segment):
            if (
                record.get("kanban_dispatch") != dispatch_digest
                or record.get("cancelled_at") is not None
                or record.get("session_id") != segment
                or path.stem != record.get("run")
            ):
                continue
            observed_items = [
                item for item in dag_run.run_criteria(record)
                if item.get("check") and normalize_check_id(item.get("check")) == clean_cmd
            ]
            if not observed_items:
                continue
            verify_nodes = [
                node for node in record.get("nodes") or []
                if dag_run.is_verification(node) and node.get("attempts")
            ]
            # Prefer currently open (unsettled) verify attempts; fall back to the latest attempt only if open.
            open_verifiers = [
                node for node in verify_nodes
                if node["attempts"][-1].get("stage") != "settled"
            ]
            if not open_verifiers:
                continue
            for vnode in open_verifiers:
                token = dag_run.attempt_token(vnode)
                for item in observed_items:
                    receipt = record_observed_receipt(
                        omh_home,
                        dispatch_digest=dispatch_digest,
                        run=str(record["run"]),
                        node=str(vnode["id"]),
                        attempt_token=token,
                        criterion=str(item["id"]),
                        check=str(item["check"]),
                        tree_digest=tree_after,
                        status=status,
                        source="omh_gather_evidence",
                        exit_code=result.get("exit_code") if isinstance(result.get("exit_code"), int) else None,
                    )
                    recorded.append(receipt)
    return recorded


def _matching_lifecycle_receipt(
    omh_home: str | Path,
    *,
    board: str,
    task_id: str,
    kanban_run_id: str,
    check: str,
    workspace: str | Path | None,
) -> dict[str, Any] | None:
    """Reuse an existing OMH `kanban_verification_receipt/v1` when the worktree is clean at its exact commit."""
    if not board or not task_id or not kanban_run_id:
        return None
    clean_head = _git_clean_head(workspace)
    if not clean_head:
        return None
    receipt = load_lifecycle_receipt(omh_home, board=board, task_id=task_id)
    if not isinstance(receipt, dict):
        return None
    if str(receipt.get("run_id") or "") != str(kanban_run_id):
        return None
    if str(receipt.get("head_sha") or "").strip().lower() != clean_head:
        return None
    if str(receipt.get("overall_status") or "") != "verified":
        return None
    wanted = normalize_check_id(check)
    for entry in receipt.get("checks") or []:
        if not isinstance(entry, Mapping):
            continue
        if normalize_check_id(entry.get("command")) == wanted and entry.get("status") == "passed":
            return receipt
    return None


def verify_observed_criteria(
    record: Mapping[str, Any],
    verify_node: Mapping[str, Any],
    *,
    omh_home: str | Path,
    workspace: str | Path | None,
    board: str = "",
    task_id: str = "",
    kanban_run_id: str = "",
) -> tuple[str, list[str], dict[str, dict[str, str]]]:
    """Validate all opt-in observed criteria (`check` set) for one verify node attempt on a Kanban-bound run.

    Returns ``(refusal_reason, failing_criterion_ids, observed_summary)``.
    ``refusal_reason`` is ``""`` when every observed criterion has a valid passing receipt for the exact
    dispatch, run, node, current attempt token, check identity, and current workspace tree digest.
    """
    dispatch = str(record.get("kanban_dispatch") or "")
    observed_criteria = [item for item in dag_run.run_criteria(record) if item.get("check")]
    if not dispatch or not observed_criteria:
        return "", [], {}

    run_id = str(record.get("run") or "")
    node_id = str(verify_node.get("id") or "")
    token = dag_run.attempt_token(verify_node)
    current_tree = workspace_tree_digest(workspace)
    if not current_tree:
        return "criteria_evidence_missing", [str(item["id"]) for item in observed_criteria], {}

    buckets: dict[str, list[str]] = {
        "criteria_evidence_failed": [],
        "criteria_evidence_skipped": [],
        "criteria_evidence_stale": [],
        "criteria_evidence_missing": [],
    }
    summary: dict[str, dict[str, str]] = {}

    for item in observed_criteria:
        cid = str(item["id"])
        wanted_check = normalize_check_id(item["check"])
        receipt = read_observed_receipt(omh_home, dispatch_digest=dispatch, run=run_id, criterion_id=cid)
        if receipt is None:
            reused = _matching_lifecycle_receipt(
                omh_home,
                board=board,
                task_id=task_id,
                kanban_run_id=kanban_run_id,
                check=wanted_check,
                workspace=workspace,
            )
            if reused is not None:
                summary[cid] = {
                    "status": "passed",
                    "source": "kanban_lifecycle",
                    "check": wanted_check,
                    "tree_digest": current_tree,
                }
                continue
            buckets["criteria_evidence_missing"].append(cid)
            continue

        binding_ok = (
            receipt.get("kanban_dispatch") == dispatch
            and receipt.get("run") == run_id
            and receipt.get("criterion") == cid
            and receipt.get("node") == node_id
            and receipt.get("attempt_token") == token
            and normalize_check_id(receipt.get("check")) == wanted_check
            and receipt.get("tree_digest") == current_tree
        )
        if not binding_ok:
            buckets["criteria_evidence_stale"].append(cid)
            continue
        status = str(receipt.get("status") or "")
        if status == "failed":
            buckets["criteria_evidence_failed"].append(cid)
            continue
        if status == "skipped":
            buckets["criteria_evidence_skipped"].append(cid)
            continue
        if status != "passed":
            buckets["criteria_evidence_missing"].append(cid)
            continue
        summary[cid] = {
            "status": "passed",
            "source": str(receipt.get("source") or "omh_gather_evidence"),
            "check": wanted_check,
            "tree_digest": current_tree,
        }

    for reason in (
        "criteria_evidence_failed",
        "criteria_evidence_skipped",
        "criteria_evidence_stale",
        "criteria_evidence_missing",
    ):
        if buckets[reason]:
            return reason, buckets[reason], summary
    return "", [], summary


# Bound at module scope, after this module's own definitions: `tools.evidence_tool`
# binds this module (and `kanban_dag_guard`, which imports from it) at its own end,
# so the cycle finds every name it needs. Read at call time (#1979).
from .tools import evidence_tool as _evidence_tool  # noqa: E402
