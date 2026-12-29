"""Trusted runner receipts for opt-in observed criteria on local DAG runs (#3629, #3755).

A prose-only DAG criterion (`{id, text}`) continues to be judged by a verify
node's `CRITERION <id> #<attempt>: met - ...` handoff line. When a criterion
opts into observed verification by declaring `check` (`{id, text, check}`) on a
local DAG run, acceptance and any Kanban completion guard require an
independent runner receipt bound to:

- the native Kanban dispatch or durable local session, and DAG run (`run`),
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
import stat
from typing import Any, Final

from . import behavior_evidence, dag_run, dag_scope_guard, runtime_paths
from .delegation_ledger import root_session
from .kanban_board_reader import conversation_session_ids
from .kanban_readback import receipt_verifies
from .kanban_receipt_store import lifecycle_command_digest, lifecycle_workdir_ref, load_lifecycle_receipt, normalize_check_id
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
_MAX_TREE_BYTES: Final = 64 * 1024 * 1024
_IGNORED_WALK_DIRS: Final = frozenset({".git", "__pycache__", ".venv", "node_modules", ".pytest_cache", ".mypy_cache"})


def _hash_file_bytes(path: Path, digest: hashlib._Hash, remaining: int) -> int:
    """Stream the complete file or refuse this snapshot. Return the unused budget."""
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode):
        target = os.fsencode(os.readlink(path))
        if len(target) > remaining:
            raise ValueError("tree byte limit")
        digest.update(b"L:" + target + b"\x00")
        return remaining - len(target)
    size = info.st_size
    if not stat.S_ISREG(info.st_mode) or size > remaining:
        raise ValueError("unsupported file or tree byte limit")
    # Untracked files and non-Git walks have no Git diff recording mode changes.
    if os.name == "posix":
        digest.update(f"M:{stat.S_IMODE(info.st_mode):o}:".encode("ascii"))
    digest.update(f"F:{size}:".encode("ascii"))
    with path.open("rb") as handle:
        left = size
        while left:
            chunk = handle.read(min(left, 65536))
            if not chunk:
                raise ValueError("file shrank during snapshot")
            digest.update(chunk)
            left -= len(chunk)
        if handle.read(1):
            raise ValueError("file grew during snapshot")
    digest.update(b"\x00")
    return remaining - size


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
    top = top_raw.removesuffix("\n")
    if rc_top != 0 or not top:
        return ""
    repo_root = Path(top)
    if not root.is_relative_to(repo_root):
        return ""
    rc_head, head_raw = _git_output(
        _evidence_tool.run_verification_command(["git", "rev-parse", "HEAD"], workdir=repo_root, timeout=_GIT_TIMEOUT_SECONDS)
    )
    head_sha = head_raw.strip() if rc_head == 0 and head_raw.strip() else "UNBORN"

    rc_staged, staged = _git_output(
        _evidence_tool.run_verification_command(
            ["git", "diff", "--cached", "--binary", "--no-ext-diff", "--no-textconv",
             "--ignore-submodules=none", "--submodule=short"],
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
            ["git", "ls-files", "--others", "--exclude-standard", "-z"],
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
    entries = sorted(line for line in untracked_raw.split("\x00") if line and not _evidence_tool.is_card_copy(line))
    if len(entries) > _MAX_WALK_FILES:
        raise ValueError("tree file limit")
    remaining = _MAX_TREE_BYTES
    for rel in entries:
        h.update(rel.encode("utf-8", errors="surrogateescape"))
        h.update(b":")
        remaining = _hash_file_bytes(repo_root / rel, h, remaining)
    return f"tree:{h.hexdigest()}"


def _dir_tree_digest(root: Path) -> str:
    h = hashlib.sha256()
    h.update(b"dir-tree/v1\x00")
    remaining = _MAX_TREE_BYTES
    count = 0

    def unreadable(error: OSError) -> None:
        raise error

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=unreadable):
        # os.walk lists directory symlinks in dirnames even with followlinks=False.
        descend = []
        for name in sorted(dirnames):
            if name in _IGNORED_WALK_DIRS:
                continue
            if (Path(dirpath) / name).is_symlink():
                filenames.append(name)
            else:
                descend.append(name)
        dirnames[:] = descend
        rel_dir = Path(dirpath).relative_to(root)
        for fname in sorted(filenames):
            if count >= _MAX_WALK_FILES:
                return ""
            rel_path = (rel_dir / fname).as_posix()
            h.update(rel_path.encode("utf-8", errors="surrogateescape"))
            h.update(b":")
            remaining = _hash_file_bytes(Path(dirpath) / fname, h, remaining)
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
    try:
        return _git_tree_digest(resolved) or _dir_tree_digest(resolved)
    except (OSError, ValueError):
        return ""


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
        _evidence_tool.run_verification_command(
            ["git", "status", "--porcelain=v1", "--untracked-files=all", "-z"],
            workdir=resolved, timeout=_GIT_TIMEOUT_SECONDS,
        )
    )
    if rc_status != 0 or any(row and not _evidence_tool.is_card_copy(row.removeprefix("?? ")) for row in status_raw.split("\0")):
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
    except (OSError, ValueError, TypeError, RecursionError):
        return None
    if not isinstance(parsed, dict) or parsed.get("schema_version") != EVIDENCE_RECEIPT_SCHEMA:
        return None
    status, source = parsed.get("status"), parsed.get("source")
    if not isinstance(status, str) or status not in VALID_EVIDENCE_STATUSES:
        return None
    if not isinstance(source, str) or source not in VALID_EVIDENCE_SOURCES:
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
    witness: dict[str, Any] | None = None,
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
    if witness is not None:
        receipt["behavior"] = witness
    _write_json_atomic(path, receipt)
    return receipt


def classify_probe_status(result: Mapping[str, Any]) -> str:
    """Map an allowlisted `omh_gather_evidence` command result to passed/failed/skipped."""
    exit_code = result.get("exit_code")
    # The local runner already checked the full output using the parsed command.
    # A second parser can mistake another framework's logged summary for this run.
    if result.get("evidence_type") == "observed_local_command":
        if result.get("reason") == "no tests ran":
            return "skipped"
        return "passed" if exit_code == 0 and result.get("passed") is True else "failed"

    combined = "\n".join(
        str(result.get(key) or "") for key in ("output", "output_tail", "stdout", "stderr", "reason") if result.get(key)
    )
    if exit_code == 5 or (exit_code == 0 and (
        _evidence_tool.unittest_none_executed(combined) or _evidence_tool.pytest_none_executed(combined)
    )):
        return "skipped"
    return "passed" if result.get("passed") is True else "failed"


def _binding(record: Mapping[str, Any], node: str) -> str:
    """Keep the native dispatch namespace. Separate local sessions and parallel verify nodes."""
    if record.get("kanban_dispatch"):
        return str(record["kanban_dispatch"])
    key = ["local-dag/v1", record["session_id"], record["run"], node]
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()


def probe_targets(
    omh_home: Path, hermes_home: Path, session_id: str, dispatch: str, argv: list[str], workdir: Path,
    allowlist: tuple[str, ...],
) -> list[dict[str, str]]:
    """Freeze open attempts before the runner starts. A child can attest only its ledger node."""
    durable = reading_session_id(hermes_home, session_id)
    if not durable:
        return []
    root = root_session(durable, hermes_home)
    candidates = []
    if root != durable:
        bound = dag_scope_guard.bound_child_node(durable, root, omh_home, hermes_home, current_attempt=True)
        if bound is not None:
            record, node, owner, _ = bound
            candidates.append((record, node, owner))
    else:
        for owner in sorted({durable, *conversation_session_ids(hermes_home, durable)}):
            for record, path in dag_run.session_runs(omh_home, owner):
                if path.stem == record.get("run"):
                    candidates.extend((record, node, owner) for node in record["nodes"])

    targets = []
    for record, node, owner in candidates:
        attempts = node.get("attempts")
        if (record.get("session_id") != owner or record.get("cancelled_at") is not None
                or record.get("backend") or record.get("handoff_root")
                or (record.get("kanban_dispatch") and record["kanban_dispatch"] != dispatch)
                or not dag_run.is_verification(node) or not attempts or not dag_run.attempt_open(attempts[-1])
                or not dag_run.attempt_token(node)):
            continue
        workspace = record.get("workspace_root")
        if workspace and (not isinstance(workspace, str) or Path(workspace) != workdir):
            continue
        for item in dag_run.run_criteria(record):
            if not item.get("check"):
                continue
            declared, rejection = _evidence_tool.parse_probe(item["check"], allowlist, workdir)
            if rejection is None and declared == argv:
                targets.append({
                    "dispatch_digest": _binding(record, node["id"]), "run": record["run"],
                    "node": node["id"], "attempt_token": dag_run.attempt_token(node),
                    "criterion": item["id"], "check": item["check"],
                    **({"control": item["control"]} if item.get("control") else {}),
                })
    return targets


def record_from_evidence_probe(
    omh_home: Path, targets: list[dict[str, str]], result: Mapping[str, Any], tree_before: str, tree_after: str,
    *, behavior: dict[str, Any] | None = None,
) -> None:
    """A tree that mutated while the command ran cannot attest a stable revision."""
    if not tree_before or tree_before != tree_after:
        return
    for target in targets:
        target = dict(target)
        control = target.pop("control", None)
        witness = None
        status = classify_probe_status(result)
        if control:
            # An ordinary green probe cannot substitute for a recorded red/green pair.
            if behavior and behavior["phase"] == "after":
                witness = next((row for row in behavior["items"] if row["id"] == target["criterion"]
                                and row["check"] == target["check"] and row["control"] == control), None)
            if status == "passed" and (not witness or witness["status"] != "reproduced_to_fixed"):
                status = "skipped"
        record_observed_receipt(
            omh_home, **target, tree_digest=tree_after, status=status,
            source="omh_gather_evidence", exit_code=result.get("exit_code"), witness=witness,
        )


def _receipt_absent(path: Path | None) -> bool:
    """Only a missing result permits fallback. A broken or unreadable one still takes precedence."""
    if path is None:
        return False
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def _is_current_dispatch(
    dispatch: str, *, board: str, task_id: str, kanban_run_id: str, hermes_home: str | Path | None = None
) -> bool:
    """Whether this process works the dispatch the run was defined under, and the named task and run are that one's."""
    named = _kanban_dag_guard.dispatch_binding(
        board=board, db=os.environ.get("HERMES_KANBAN_DB", "").strip(), task_id=task_id, kanban_run_id=kanban_run_id)
    return dispatch == named == _kanban_dag_guard.worker_binding(hermes_home=hermes_home)


def _is_current_contract(
    omh_home: str | Path, *, board: str, task_id: str, checks_digest: str, hermes_home: str | Path | None = None
) -> bool:
    """Whether the contract registered for the card still exists and asks for the checks the receipt ran."""
    try:
        home = Path(hermes_home) if hermes_home else runtime_paths.default_hermes_home()
        contract = _kanban_lifecycle.load_task_contract(
            omh_home=omh_home, board=board, task_id=task_id, hermes_home=home)
    except (OSError, ValueError):  # no profile owns this session, so its board cannot be asked
        return False
    # `verify-task` requires a registered contract; a missing or unreadable binding must fail closed.
    return isinstance(contract, Mapping) and contract.get("checks_digest") == checks_digest


def _matching_lifecycle_receipt(
    omh_home: str | Path,
    *,
    dispatch: str,
    board: str,
    task_id: str,
    kanban_run_id: str,
    check: str,
    workspace: str | Path | None,
    hermes_home: str | Path | None = None,
) -> dict[str, Any] | None:
    """Reuse an OMH `kanban_verification_receipt/v1` that passed ``check`` for this dispatch, in this folder, at this commit."""
    wanted = normalize_check_id(check)
    if not board or not task_id or not kanban_run_id or not wanted or not workspace:
        return None
    if not _is_current_dispatch(
        dispatch, board=board, task_id=task_id, kanban_run_id=kanban_run_id, hermes_home=hermes_home
    ):
        return None
    clean_head = _git_clean_head(workspace)
    if not clean_head:
        return None
    receipt = load_lifecycle_receipt(omh_home, board=board, task_id=task_id)
    if receipt is None or str(receipt.get("run_id")) != str(kanban_run_id):
        return None
    if not receipt_verifies(receipt, {"id": task_id}, run_id=receipt.get("run_id"), head_sha=clean_head):
        return None
    # The same command line in a subfolder, or in another checkout of this commit, can run other tests.
    if receipt["snapshot_mode"] != "clean_worktree" or receipt.get("workdir_ref") != lifecycle_workdir_ref(workspace):
        return None
    if not _is_current_contract(
        omh_home, board=board, task_id=task_id, checks_digest=receipt["checks_digest"], hermes_home=hermes_home
    ):
        return None
    digest = lifecycle_command_digest(wanted)
    return receipt if any(entry.get("command_digest") == digest for entry in receipt["checks"]) else None


def verify_observed_criteria(
    record: Mapping[str, Any],
    verify_node: Mapping[str, Any],
    *,
    omh_home: str | Path,
    workspace: str | Path | None,
    board: str = "",
    task_id: str = "",
    kanban_run_id: str = "",
    hermes_home: str | Path | None = None,
) -> tuple[str, list[str], dict[str, dict[str, str]]]:
    """Validate all opt-in observed criteria (`check` set) for one verify node attempt.

    Returns ``(refusal_reason, failing_criterion_ids, observed_summary)``.
    ``refusal_reason`` is ``""`` when every observed criterion has a valid passing receipt for the exact
    dispatch, run, node, current attempt token, check identity, and current workspace tree digest.
    """
    observed_criteria = [item for item in dag_run.run_criteria(record) if item.get("check")]
    if not observed_criteria:
        return "", [], {}

    run_id = str(record.get("run") or "")
    node_id = str(verify_node.get("id") or "")
    dispatch = _binding(record, node_id)
    token = dag_run.attempt_token(verify_node)
    if record.get("backend") or record.get("handoff_root"):
        return "criteria_unobserved", [str(item["id"]) for item in observed_criteria], {}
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
            path = receipt_path(omh_home, dispatch, run_id, cid)
            reused = not item.get("control") and record.get("kanban_dispatch") and _receipt_absent(path) and _matching_lifecycle_receipt(
                omh_home,
                dispatch=dispatch,
                board=board,
                task_id=task_id,
                kanban_run_id=kanban_run_id,
                check=wanted_check,
                workspace=workspace,
                hermes_home=hermes_home,
            )
            if reused:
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
        if item.get("control") and (
                receipt.get("source") != "omh_gather_evidence"
                or not behavior_evidence.verified_witness(
                    item, receipt.get("behavior"), current_tree, workspace=Path(workspace).resolve(),
                    environment=_evidence_tool._minimal_child_environment(""))):
            buckets["criteria_evidence_missing"].append(cid)
            continue
        summary[cid] = {
            "status": "passed",
            "source": str(receipt.get("source") or "omh_gather_evidence"),
            "check": wanted_check,
            "tree_digest": current_tree,
        }
        if item.get("control"):
            summary[cid].update(behavior="reproduced_to_fixed", control=item["control"],
                                before_tree=receipt["behavior"]["before_tree"],
                                environment=receipt["behavior"]["environment"])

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
from . import kanban_dag_guard as _kanban_dag_guard  # noqa: E402
from . import kanban_lifecycle as _kanban_lifecycle  # noqa: E402
from .tools import evidence_tool as _evidence_tool  # noqa: E402
