"""Refuse a dag-ulw node's child writing outside the write scope its node declared.

`omh_dag define` refuses two nodes that share a write scope with no edge
between them. The guard checks structured writes. At settle, `dag_workspace`
separately compares the shared workspace over the attempt's window.

`pre_tool_call` blocks a `write_file` or `patch` (every V4A header
and move target) from a session the delegation ledger binds to a dag-ulw node
(`children[].dag`, from the `[dag:run/node]` marker the child's goal carries),
when the target is inside the run's workspace and no entry of that node's
`write_scope` covers it. When a target lies inside a linked git worktree of the
pinned workspace (such as `<repo>/.worktrees/<name>`), a scoped node's
`write_scope` is also checked relative to that worktree's root. The workspace
is the one `omh_dag define` pinned in
the run record (`workspace_root`), so a child that `cd`s elsewhere is still
judged against the same root; a run defined before the pin falls back to the
session's current workspace. A child the node's child spawned in turn follows
the outermost node binding on its chain, so a descendant's own marker cannot
move it to another node, and a child Hermes' compaction renamed is found
through its earlier segments. An entry covers a target when it names that file
or a directory the target is under (whether or not the directory exists yet),
compared literally first; an entry holding `*` or `?` is also tried as an
`fnmatch` glob over the workspace-relative path, where `*` may cross `/`.
Brackets are always literal, so `app/[slug]/page.tsx` covers itself and not
`app/s/page.tsx`. The node's own handoff
report, on this host or under a Docker/SSH run's `handoff_root`, always passes.

A node defined `read_only` (a review, verify or explore node that reports and
changes nothing; `omh_dag define` refuses one that also declares a write
scope) is held tighter: every `write_file` or `patch` target inside the
workspace (including a linked git worktree under it) is blocked except that
same handoff report, and the message tells the child to write its findings
there instead.

A dag-ulw fast run's verify node is the parent's own turn (`omh_dag` `fast`):
while that node's attempt is out on the parent lane, the parent session itself
is bound to the node's `write_scope` / `read_only` exactly as the child it
replaces would be, so a fast run does not lose the guard its verify child
would have carried. The run's own runtime dir (its handoff and record) stays
writable, and the binding ends when the attempt closes (a settle, or a provider
error's retry) or the run is cancelled. Were two such nodes out at once, every
one of them is enforced: a write passes only when none blocks it. The one-shot
parent lane is not bound: those nodes are the parent's
own work, as before.

What passes, on purpose: a session no ledger binds to a node (an ordinary child,
and a parent with no fast verify node out); a node with an empty write scope and
no `read_only`, which declared nothing to hold it to; a node already settled or
a run cancelled, whose late calls are not this run's work any more; and a target
outside the workspace (scratch files, another checkout). Shell commands are not
judged in general, except for whole-tree, index, or stash git commands from a
bound child while another writing node's attempt is out, and from a `read_only`
node's child at any time (`dag_shared_git`, #4097). An unresolvable lookup
passes and warns once.
"""

from __future__ import annotations

import logging
import os
import stat
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from . import dag_run
from .dag_shared_git import active_writing_siblings, shared_git_directive
from .dag_workspace import _comparable, _covered, _inside
from .consistency_trigger import _edit_targets
from .delegation_ledger import ROOT_WALK_LIMIT, read_ledger, root_session
from .engagement_nudges import FILE_MUTATING_TOOLS
from .kanban_board_reader import conversation_session_ids
from .tools.lsp_nav_tool import _workspace_root

_LOG = logging.getLogger("omh.dag_scope_guard")
_warned = False
_GIT_POINTER_LIMIT = 4096
_WORKTREE_WALK_LIMIT = 128


def _read_small_regular_file(path: Path, limit: int = _GIT_POINTER_LIMIT) -> str | None:
    """Read a small regular UTF-8 file without following a final symlink."""
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
            return None
        flags = (
            os.O_RDONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_BINARY", 0)
        )
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as stream:
            cur = os.fstat(stream.fileno())
            if not stat.S_ISREG(cur.st_mode) or not os.path.samestat(st, cur):
                return None
            data = stream.read(limit + 1)
        if len(data) > limit:
            return None
        return data.decode("utf-8")
    except (OSError, ValueError):
        return None


def _git_dir_pointer(marker: Path) -> str | None:
    """Extract the target path from a linked worktree's `.git` gitdir file."""
    text = _read_small_regular_file(marker)
    if text is None:
        return None
    line = text.strip()
    if not line or "\n" in line or "\r" in line or "\0" in line:
        return None
    if not line.startswith("gitdir:"):
        return None
    raw = line[len("gitdir:"):].strip()
    return raw or None


def _git_common_dir(repo_root: Path) -> str | None:
    """Comparable git common dir for a main repo or linked worktree root."""
    marker = repo_root / ".git"
    try:
        st = os.lstat(marker)
    except OSError:
        return None
    if stat.S_ISDIR(st.st_mode):
        return _comparable(str(marker))
    if not stat.S_ISREG(st.st_mode):
        return None
    raw = _git_dir_pointer(marker)
    if not raw:
        return None
    gitdir = Path(os.path.realpath(os.path.join(str(repo_root), raw)))
    if not gitdir.is_dir():
        return None
    common = _read_small_regular_file(gitdir / "commondir")
    if common is not None:
        common_rel = common.strip()
        if common_rel and "\n" not in common_rel and "\r" not in common_rel and "\0" not in common_rel:
            return _comparable(os.path.join(str(gitdir), common_rel))
    return _comparable(str(gitdir))


def _linked_worktree_root(real_target: str, real_base: str, base_comp: str) -> str | None:
    """Comparable root of a verified linked git worktree of `real_base` enclosing `real_target`."""
    base_common = _git_common_dir(Path(real_base))
    if base_common is None:
        return None
    worktrees_admin = base_common.rstrip(os.sep) + os.sep + "worktrees"
    candidate = Path(real_target).parent
    for _ in range(_WORKTREE_WALK_LIMIT):
        cand_comp = _comparable(str(candidate))
        if cand_comp == base_comp or not _inside(cand_comp, base_comp):
            break
        dot_git = candidate / ".git"
        raw = _git_dir_pointer(dot_git)
        if raw:
            admin_dir = Path(os.path.realpath(os.path.join(str(candidate), raw)))
            admin_comp = _comparable(str(admin_dir))
            if admin_dir.is_dir() and _inside(admin_comp, worktrees_admin) and admin_comp != worktrees_admin:
                commondir_text = _read_small_regular_file(admin_dir / "commondir")
                backref_text = _read_small_regular_file(admin_dir / "gitdir")
                if commondir_text is not None and backref_text is not None:
                    common_rel = commondir_text.strip()
                    backref_rel = backref_text.strip()
                    if (
                        common_rel
                        and backref_rel
                        and "\n" not in common_rel
                        and "\r" not in common_rel
                        and "\0" not in common_rel
                        and "\n" not in backref_rel
                        and "\r" not in backref_rel
                        and "\0" not in backref_rel
                    ):
                        resolved_common = _comparable(os.path.join(str(admin_dir), common_rel))
                        resolved_backref = _comparable(os.path.join(str(admin_dir), backref_rel))
                        if resolved_common == base_common and resolved_backref == _comparable(str(dot_git)):
                            return cand_comp
        parent = candidate.parent
        if parent == candidate:
            break
        candidate = parent
    return None


def dag_scope_directive(
    *,
    tool_name: object,
    tool_input: object,
    session_id: object,
    task_id: object,
    omh_home: str,
    hermes_home: str,
    run_command: Callable[..., Mapping[str, object]] | None = None,
) -> dict[str, str] | None:
    """A `block` naming the node and its scope, when a node's child writes outside it; else None."""
    session = str(session_id or "").strip()
    tool = str(tool_name or "")
    if not isinstance(tool_input, dict) or not session or not omh_home:
        return None
    if tool == "terminal":
        return _shared_git_terminal_directive(
            tool_input=tool_input,
            session=session,
            task_id=task_id,
            omh_home=omh_home,
            hermes_home=hermes_home,
            run_command=run_command,
        )
    if tool not in FILE_MUTATING_TOOLS:
        return None
    try:
        home = Path(omh_home).expanduser()
        # A child is bound to one node; the parent to every fast verify node out on its lane, and any of them blocks.
        bindings = [bound for bound in _bindings(session, home, Path(hermes_home).expanduser())
                    if bound[1].get("read_only") is True or bound[1].get("write_scope")]
        if not bindings:
            return None
        cwd = _workspace_root(task_id) or os.getcwd()
        handoffs: set[str] = set()
        runtimes: list[str] = []
        for record, node, owner, parent_lane in bindings:
            own = dag_run.handoff_path(home, owner, str(record["run"]), str(node["id"]))
            handoffs.add(_comparable(str(own.with_name(dag_run.report_name(node)))))
            attempt = (node.get("attempts") or [None])[-1]
            handoffs.add(_comparable(dag_run.node_handoff(record, home, str(node["id"]), attempt)))
            if parent_lane:
                # The run's own runtime dir is the parent's to write while it holds the node: its handoff, the record.
                runtimes.append(_comparable(str(dag_run.session_dir(home, owner))))
        for requested in _edit_targets(str(tool_name), tool_input):
            real_target = os.path.realpath(os.path.join(cwd, os.path.expanduser(requested)))
            target = _comparable(real_target)
            if target in handoffs or any(_inside(target, runtime) for runtime in runtimes):
                continue
            for record, node, _owner, parent_lane in bindings:
                pinned = record.get("workspace_root")
                real_base = os.path.realpath(pinned if isinstance(pinned, str) and pinned else cwd)
                base = _comparable(real_base)
                if not _inside(target, base):
                    continue
                if node.get("read_only") is True:
                    return {"action": "block", "message": dag_read_only_message(requested, str(record["run"]), node,
                                                                                parent_lane=parent_lane)}
                scope = [str(entry) for entry in node.get("write_scope") or []]
                if not _covered(target, scope, base):
                    wt_base = _linked_worktree_root(real_target, real_base, base)
                    if not (wt_base and _covered(target, scope, wt_base)):
                        return {"action": "block", "message": dag_scope_message(requested, str(record["run"]), node, scope,
                                                                               parent_lane=parent_lane)}
    except (OSError, ValueError, TypeError, KeyError) as exc:
        _warn_once(exc)
    return None


def _shared_git_terminal_directive(
    *,
    tool_input: Mapping[str, Any],
    session: str,
    task_id: object,
    omh_home: str,
    hermes_home: str,
    run_command: Callable[..., Mapping[str, object]] | None = None,
) -> dict[str, str] | None:
    """Refuse whole-tree, index, or stash git commands from a bound child while another writer is out,
    and from a `read_only` node's child at any time."""
    raw_cmd = tool_input.get("command")
    if not isinstance(raw_cmd, str) or not raw_cmd.strip():
        raw_cmd = tool_input.get("cmd")
    if not isinstance(raw_cmd, str) or "git" not in raw_cmd.lower():
        return None
    try:
        home = Path(omh_home).expanduser()
        hermes = Path(hermes_home).expanduser()
        root = root_session(session, hermes)
        if root == session:
            return None
        bound = bound_child_node(session, root, home, hermes)
        if bound is None:
            return None
        record, node, _owner, _parent_lane = bound
        siblings = active_writing_siblings(record, node)
        if not siblings and node.get("read_only") is not True:
            return None
        cwd = _workspace_root(task_id) or os.getcwd()
        workdir = str(tool_input.get("workdir") or "").strip()
        return shared_git_directive(
            command=raw_cmd,
            cwd=cwd,
            workdir=workdir,
            record=record,
            node=node,
            active_siblings=siblings,
            worktree_root=_linked_worktree_root,
            run_command=run_command,
        )
    except (OSError, ValueError, TypeError, KeyError) as exc:
        _warn_once(exc)
    return None


def dag_scope_message(requested: str, run: str, node: Mapping[str, Any], scope: Iterable[str], *,
                      parent_lane: bool = False) -> str:
    listed = ", ".join(scope)
    if parent_lane:
        # The parent is running this node's check itself (`dag_scope_guard._parent_lane_nodes`): same held scope,
        # worded for the session that holds it rather than for a child.
        return (
            f"OMH blocked this write: {requested!r} is outside the write scope of DAG node {node['id']} in run "
            f"{run} ({listed}), which this session is running itself. Do not retry this write or route it through the "
            "shell; finish what the scope covers and name the file you could not change in the node's handoff report, "
            "so the parent can repair or extend the run."
        )
    return (
        f"OMH blocked this write: {requested!r} is outside the write scope of DAG node "
        f"{node['id']} in run {run} ({listed}). Other nodes of the run own the files outside it, and two "
        "children writing the same file overwrite each other. Do not retry this write or route it through the "
        "shell; finish what your scope covers and name the file you could not change in your handoff report, "
        "so the parent can repair or extend the run."
    )


def dag_read_only_message(requested: str, run: str, node: Mapping[str, Any], *, parent_lane: bool = False) -> str:
    if parent_lane:
        return (
            f"OMH blocked this write: DAG node {node['id']} in run {run} is read-only, and this session is "
            f"running that node's check itself, so no file in the workspace changes ({requested!r}). Do not retry "
            "this write or route it through the shell; write findings into the node's handoff report instead."
        )
    return (
        f"OMH blocked this write: DAG node {node['id']} in run {run} is read-only, so its child changes no file "
        f"in the workspace ({requested!r}). Do not retry this write or route it through the shell; write findings "
        "into your handoff report instead."
    )


def _bindings(session: str, omh_home: Path, hermes_home: Path
              ) -> list[tuple[dict[str, Any], dict[str, Any], str, bool]]:
    """Every (run record, node, the session the run is stored under, whether this is the parent's own lane) that
    holds this session.

    A child session binds to one node, through the delegation ledger's `dag` marker. The root session binds to every
    fast verify node out on its parent lane (`_parent_lane_nodes`), with the last element True: it is running those
    checks itself, so it is held to each one's scope as the child it replaces would have been. `ready` hands the
    parent one such node at a time; the guard still reads all of them, so no ordering of records picks the scope.
    """
    root = root_session(session, hermes_home)
    if root == session:
        return [(*found, True) for found in _parent_lane_nodes(session, omh_home, hermes_home)]
    bound = bound_child_node(session, root, omh_home, hermes_home)
    return [] if bound is None else [bound]


def bound_child_node(
    session: str, root: str, omh_home: Path, hermes_home: Path, *, current_attempt: bool = False,
) -> tuple[dict[str, Any], dict[str, Any], str, bool] | None:
    """A child session's node, through the delegation ledger's `dag` marker; None when nothing resolves."""
    ledger = read_ledger(omh_home, root)
    if not ledger:
        return None
    by_child = {str(child["child_session_id"]): child for child in ledger["children"]}
    current = session
    if current not in by_child:
        # A child Hermes' rotating compaction renamed is in the ledger under an earlier segment's id.
        current = next((segment for segment in sorted(conversation_session_ids(hermes_home, session))
                        if segment in by_child), "")
    bound_child = None
    binding: Mapping[str, Any] | None = None
    for _ in range(ROOT_WALK_LIMIT):
        entry = by_child.get(current)
        if entry is None:
            break
        if isinstance(entry.get("dag"), Mapping):
            bound_child = entry
            binding = entry["dag"]  # keep walking: the outermost binding on the chain is the node
        current = str(entry.get("parent_session_id") or "")
    if binding is None:
        return None
    run, node_id = str(binding["run"]), str(binding["node"])
    for owner in sorted({root, *conversation_session_ids(hermes_home, root)}):
        record = dag_run.read_run(dag_run.record_path(omh_home, owner, run))
        if record is None:
            continue
        if record.get("cancelled_at") is not None:
            return None
        node = next((item for item in record["nodes"] if str(item.get("id")) == node_id), None)
        if node is None:
            return None
        attempts = node.get("attempts") or []
        # A child is bound to its node, not to one attempt: only a public settle releases it. A provider error's
        # `retry` leaves the node due again, so its child stays held, as it was before the parent lane existed.
        if attempts and attempts[-1].get("outcome") in dag_run.OUTCOMES:
            return None
        if current_attempt:
            if record.get("session_id") != owner or record.get("run") != run:
                return None
            # Evidence, unlike scope, belongs only to the child of this attempt.
            children = dag_run.bound_children(ledger["children"], run).get(node_id, [])
            if (not attempts or not bound_child or bound_child.get("stop") is not None
                    or attempts[-1].get("lane") == "parent"
                    or dag_run.attempt_child(attempts[-1], children, dag_run.is_verification(node)) is not bound_child):
                return None
        # Its report is its own attempt's: one given up must not write the report of the attempt after it.
        return record, {**node, "attempts": attempts[:binding.get("attempt")]}, owner, False
    return None


def _parent_lane_nodes(session: str, omh_home: Path, hermes_home: Path
                       ) -> list[tuple[dict[str, Any], dict[str, Any], str]]:
    """(run record, node, the session the run is stored under) for each fast verify node that is this session's turn.

    The root session is bound to no node otherwise: it defines and settles runs, and its writes are its own. A fast
    run's verify node is the one exception (`dag_run.parent_nodes`): `ready` hands it out on
    ``attempt["lane"] = "parent"`` for this session to run, so while that attempt is open (`dag_run.attempt_open`:
    not settled, not closed for a retry) the session is held to the node's ``read_only`` / ``write_scope`` exactly as
    the child it replaces would have been. The binding ends when the attempt closes, the run is cancelled, or the
    record goes away.
    """
    found: list[tuple[dict[str, Any], dict[str, Any], str]] = []
    for owner in sorted({session, *conversation_session_ids(hermes_home, session)}):
        directory = dag_run.session_dir(omh_home, owner)
        try:
            paths = sorted(directory.glob("*.json"))
        except OSError:
            continue
        for path in paths:
            record = dag_run.read_run(path)
            if record is None or str(record.get("session_id")) != owner:
                continue
            out = set(dag_run.parent_lane_open(record))
            found.extend((record, node, owner) for node in record["nodes"] if str(node["id"]) in out)
    return found


def _warn_once(exc: BaseException) -> None:
    global _warned
    if not _warned:
        _warned = True
        _LOG.warning("dag scope guard could not resolve a node or a write target (%s); the write was allowed",
                     type(exc).__name__)
