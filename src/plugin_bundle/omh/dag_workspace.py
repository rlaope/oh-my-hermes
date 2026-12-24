"""Bounded local workspace observations. Never infer a writer from a path."""
from __future__ import annotations

import base64
from collections.abc import Callable, Iterable, Mapping
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time
from typing import Any

from . import dag_run

Reader = Callable[[str], dict[str, Any]]
# Process polling and browser checks can satisfy VERIFY without proving a shell call.
_SHELL = frozenset({"terminal", "execute_code"})
_OID = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")
_PATH_LIMIT = 8
_MAX_FILE_BYTES = 2 * 1024 * 1024
_FILTERS = r"^filter\..*\.(clean|process)$"


class _Unavailable(Exception):
    """Only closed reason words may leave the reader."""


def _covered(target: str, scope: Iterable[str], base: str, *, resolve: bool = True) -> bool:
    # Structured writes follow links. A snapshot names directory entries, including
    # the link itself, so a link created after hand-out must never expand a scope.
    normalize = _comparable if resolve else _lexical
    relative = os.path.relpath(target, base).replace(os.sep, "/") if _inside(target, base) else None
    for entry in scope:
        if _inside(target, normalize(os.path.join(base, os.path.expanduser(entry)))):
            return True
        if relative is not None and ("*" in entry or "?" in entry):
            if os.path.isabs(os.path.expanduser(entry)):
                # An absolute glob matches as the workspace-relative pattern it
                # spells; one outside the workspace matches nothing.
                inside = _spelled_inside(entry, base, normalize)
                if inside is None:
                    continue
                entry = inside
            normalized = entry.replace("\\", "/").replace(os.sep, "/")
            pattern = normalized.removeprefix("./").casefold().replace("[", "[[]")
            if fnmatch.fnmatchcase(relative, pattern):
                return True
    return False


def _spelled_inside(entry: str, base: str, normalize: Callable[[str], str]) -> str | None:
    """What an absolute glob spells below the workspace. Links inside it are not followed and
    ``..`` matches nothing, as in a relative glob: both could turn a narrow glob into a wide one."""
    path = Path(os.path.expanduser(entry))
    if ".." in path.parts:
        return None
    for root in reversed(path.parents):
        if normalize(str(root)) == base:
            return path.relative_to(root).as_posix() + ("/" if entry.endswith(("/", "\\")) else "")
    return None


def workspace_relative(entry: str, base: str) -> str | None:
    """An absolute scope entry as a path relative to ``base``, or None when it is not inside it.

    Links and case are resolved, so two spellings of one path overlap in the
    graph's check (`dag_run.path_key`). A trailing separator is kept: a
    directory entry stays one.
    """
    expanded = os.path.expanduser(entry)
    if not base or not os.path.isabs(expanded):
        return None
    path = _comparable(expanded)
    if not _inside(path, base):
        return None
    return os.path.relpath(path, base) + ("/" if entry.endswith(("/", "\\")) else "")


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _lexical(path: str) -> str:
    return os.path.normcase(os.path.normpath(path)).casefold()


def _comparable(path: str) -> str:
    return os.path.normcase(os.path.realpath(path)).casefold()


def _digest(path: Path, limit: int, index: str = "") -> str:
    h = hashlib.sha256(index.encode())
    try:
        info = path.lstat()
    except FileNotFoundError:
        if not index:
            raise
        h.update(b"missing")
    else:
        h.update(str(info.st_mode).encode())
        if stat.S_ISLNK(info.st_mode):
            h.update(os.fsencode(os.readlink(path)))
        elif stat.S_ISREG(info.st_mode):
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
            with os.fdopen(os.open(path, flags), "rb") as stream:
                current = os.fstat(stream.fileno())
                if not stat.S_ISREG(current.st_mode) or not os.path.samestat(info, current):
                    raise _Unavailable("file_changed")
                data = stream.read(limit + 1)
                if len(data) > limit:
                    raise _Unavailable("file_limit")
                h.update(data)
        else:
            raise _Unavailable("unsupported_file")
    # Compact enough for a bounded walk in the existing run record.
    return base64.urlsafe_b64encode(h.digest()[:16]).decode().rstrip("=")


def staged_paths(root: Path, run_command: Callable[..., Mapping[str, object]], *, timeout: float = 5.0) -> list[str] | None:
    """Absolute paths currently staged in the git index under ``root``, or None if unreadable."""
    if not root.is_dir():
        return None
    top_res = run_command(
        ["git", "--no-lazy-fetch", "-c", "core.fsmonitor=false", "rev-parse", "--show-toplevel"],
        workdir=root, timeout=timeout, max_output_bytes=_MAX_FILE_BYTES,
    )
    if top_res.get("outcome") != "exited" or top_res.get("exit_code") != 0:
        return None
    toplevel = str(top_res.get("output") or "").strip()
    if not toplevel:
        return None
    diff_res = run_command(
        ["git", "--no-lazy-fetch", "-c", "core.fsmonitor=false", "diff", "--cached",
         "--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-submodules=none",
         "--name-only", "-z"],
        workdir=root, timeout=timeout, max_output_bytes=_MAX_FILE_BYTES,
    )
    if diff_res.get("outcome") != "exited" or diff_res.get("exit_code") != 0:
        return None
    raw = str(diff_res.get("output") or "")
    if not raw:
        return []
    if not raw.endswith("\0"):
        return None
    return [os.path.join(toplevel, entry) for entry in raw[:-1].split("\0") if entry]


def _paths(output: str) -> list[str]:
    if not output:
        return []
    if not output.endswith("\0"):
        raise _Unavailable("git_output")
    return output[:-1].split("\0")


def _commits(output: str) -> list[list[str]]:
    """The paths of each commit in a `log --name-only -z --format=%x00%H`, whose records open with an empty field."""
    commits: list[list[str]] = []
    rows = iter(_paths(output))
    for row in rows:
        if not row:
            if not _OID.fullmatch(next(rows, "")):
                raise _Unavailable("git_output")
            commits.append([])
        elif not commits:
            raise _Unavailable("git_output")
        else:
            commits[-1].append(row if commits[-1] else row.removeprefix("\n"))
    return commits


def _cached_gitlinks(git, head: str) -> dict[str, str]:
    # Status ignores submodules to avoid inspecting nested worktrees. Compare
    # HEAD to the parent index separately, even when Git config hides gitlinks.
    base = [] if head == "(initial)" else [head]
    rows = _paths(git(["git", "--no-lazy-fetch", "-c", "core.fsmonitor=false", "diff",
                       "--cached", "--ignore-submodules=none", "--no-ext-diff", "--no-textconv",
                       "--no-renames", "--relative", "--raw", "--no-abbrev", "-z", *base, "--", "."]))
    if len(rows) % 2:
        raise _Unavailable("git_output")
    links = {}
    for header, path in zip(rows[::2], rows[1::2]):
        match = re.fullmatch(r":([0-7]{6}) ([0-7]{6}) ([0-9a-f]+) ([0-9a-f]+) ([ADMT])", header)
        if not match or not path or not all(_OID.fullmatch(match[i]) for i in (3, 4)):
            raise _Unavailable("git_output")
        if "160000" in (match[1], match[2]):
            modes = {"A": ("000000", "160000"), "D": ("160000", "000000"), "M": ("160000", "160000")}
            if modes.get(match[5]) != (match[1], match[2]) or path in links:
                raise _Unavailable("git_output")
            links[path] = "t" + hashlib.sha256(header.encode()).hexdigest()[:32]
    return links


def _git_files(git, old: str, is_card_copy: Callable[[str], bool]) -> tuple[str, list[tuple[str, str]], list[str], list[list[str]], dict[str, str]]:
    # As in the TUI diff pager, do not let an automatic read run a clean filter.
    filters = git(["git", "--no-lazy-fetch", "-c", "core.fsmonitor=false", "config",
                   "--name-only", "--get-regexp", _FILTERS], allow_empty=True)
    for key in filters.splitlines():
        name = key[len("filter."):].rsplit(".", 1)[0]
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+", name) or git(
                ["git", "--no-lazy-fetch", "-c", "core.fsmonitor=false", "ls-files", "-z", "--",
                 f":(top,attr:filter={name})"]):
            raise _Unavailable("git_filter")
    prefix = git(["git", "--no-lazy-fetch", "-c", "core.fsmonitor=false", "rev-parse", "--show-prefix"]).removesuffix("\n")
    rows = _paths(git(["git", "--no-lazy-fetch", "-c", "core.fsmonitor=false", "--no-optional-locks",
                       "status", "--porcelain=v2", "--branch", "--no-ahead-behind", "--untracked-files=all",
                       "--ignore-submodules=all", "--no-renames", "-z", "--", "."]))
    head = ""
    entries = []
    for row in rows:
        if row.startswith("# branch.oid "):
            head = row.removeprefix("# branch.oid ")
        elif row.startswith("# "):
            continue
        else:
            fields = row.split(" ", 8)
            if row.startswith("? "):
                if is_card_copy(row[2:]):
                    continue
                path, index = row[2:], ""
            elif row.startswith("1 ") and len(fields) == 9:
                path, index = fields[-1], " ".join(fields[:-1])
            else:
                raise _Unavailable("git_output")
            if not path.startswith(prefix):
                raise _Unavailable("git_output")
            entries.append((path[len(prefix):], index))
    if head != "(initial)" and not _OID.fullmatch(head):
        raise _Unavailable("git_head")
    committed, commits = [], []
    if old and old != head:
        if not _OID.fullmatch(head):
            raise _Unavailable("git_head")
        if old == "(initial)":
            # The first commit has no parent tree.
            committed = _paths(git(["git", "--no-lazy-fetch", "-c", "core.fsmonitor=false",
                                    "ls-tree", "-r", "--name-only", "-z", head, "--", "."]))
        elif _OID.fullmatch(old):
            committed = _paths(git(["git", "--no-lazy-fetch", "-c", "core.fsmonitor=false", "diff",
                                    "--no-ext-diff", "--no-textconv", "--no-renames", "--relative",
                                    "--ignore-submodules=none", "--name-only", "-z", old, head, "--", "."]))
        else:
            raise _Unavailable("git_head")
        commits = _commits(git(["git", "--no-lazy-fetch", "-c", "core.fsmonitor=false", "log", "--root",
                                "--no-show-signature", "--no-follow", "--no-ext-diff", "--no-textconv",
                                "--no-renames", "--relative", "--ignore-submodules=none", "--name-only", "-z",
                                "--format=%x00%H", head if old == "(initial)" else f"{old}..{head}", "--", "."]))
    return head, entries, committed, commits, _cached_gitlinks(git, head)


def _walk(root, ignored, runtime, limit, deadline):
    def fail(error):
        raise error

    directories = 0
    for directory, dirs, names in os.walk(root, onerror=fail, followlinks=False):
        if time.monotonic() > deadline:
            raise _Unavailable("timeout")
        here = Path(directory)
        for name in dirs.copy():
            path = here / name
            if name in ignored or path == runtime:
                dirs.remove(name)
            elif path.is_symlink():
                dirs.remove(name)
                names.append(name)
        directories += len(dirs)
        if directories > limit or len(names) > limit:
            raise _Unavailable("walk_limit")
        for name in names:
            yield (here / name).relative_to(root).as_posix(), ""


def reader(record: Mapping[str, Any], home: Path, bounds) -> Reader:
    """One cached read per wave or batch and prior HEAD.

    The tool supplies the Kanban binder for its limits and approved runner.
    Importing that binder from the engine would pull in the runtime reader
    while the delegation graph is still loading.
    """
    cache = {}

    def snapshot(old: str) -> dict[str, Any]:
        if record.get("backend"):
            return {"reason": "remote_backend"}
        if not record.get("workspace_root"):
            return {"reason": "no_workspace"}
        runtime = dag_run.session_dir(home, record["session_id"]).resolve()
        root = Path(record["workspace_root"])
        if not root.is_absolute() or not root.is_dir() or root.resolve() != root:
            return {"reason": "workspace_unavailable"}
        deadline = time.monotonic() + bounds._GIT_TIMEOUT_SECONDS

        def git(argv, *, allow_empty=False):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise _Unavailable("timeout")
            result = bounds._evidence_tool.run_verification_command(
                argv, workdir=root, timeout=remaining, max_output_bytes=_MAX_FILE_BYTES)
            if result.get("outcome") == "output_limit":
                raise _Unavailable("git_limit")
            code, output = bounds._git_output(result)
            if result.get("outcome") == "timeout":
                raise _Unavailable("timeout")
            if code and not (allow_empty and code == 1 and not output):
                raise _Unavailable("git_failed")
            return output

        head, committed, commits, links = "", [], [], {}
        if (root / ".git").exists() or any(
                marker.is_file() or (marker / "HEAD").exists() for marker in (p / ".git" for p in root.parents)):
            head, entries, committed, commits, links = _git_files(git, old, bounds._evidence_tool.is_card_copy)
        else:
            entries = _walk(root, bounds._IGNORED_WALK_DIRS, runtime, bounds._MAX_WALK_FILES, deadline)

        def include(name):
            path = root / name
            if not _valid_path(name):
                raise _Unavailable("invalid_path")
            return not path.is_relative_to(runtime)

        files = {name: digest for name, digest in links.items() if include(name)}
        if len(files) > bounds._MAX_WALK_FILES:
            raise _Unavailable("walk_limit")
        for name, index in entries:
            if name in links:
                raise _Unavailable("git_output")
            if not include(name):
                continue
            if len(files) >= bounds._MAX_WALK_FILES:
                raise _Unavailable("walk_limit")
            path = root / name
            if path.parent.resolve() != path.parent:
                raise _Unavailable("unsafe_path")
            # A staged deletion beside a new untracked replacement has two porcelain rows.
            if name in files and not index:
                continue
            files[name] = ("t" if index else "u") + _digest(path, _MAX_FILE_BYTES, index)
            if time.monotonic() > deadline:
                raise _Unavailable("timeout")
        if len(committed) > bounds._MAX_WALK_FILES or sum(map(len, commits)) > bounds._MAX_WALK_FILES:
            raise _Unavailable("walk_limit")
        observation = {"head": head, "files": files, "committed": [p for p in committed if include(p)]}
        if commits:  # Keep the hand-out baseline and its digest independent of commit history.
            observation["commits"] = [[p for p in paths if include(p)] for paths in commits]
        return observation

    def read(old: str) -> dict[str, Any]:
        if old not in cache:
            try:
                cache[old] = snapshot(old)
            except _Unavailable as exc:
                cache[old] = {"reason": str(exc)}
            except (OSError, ValueError, RuntimeError):
                cache[old] = {"reason": "read_failed"}
        return cache[old]

    return read


def begin(record, node, attempt, read: Reader) -> None:
    """Remember both directions of overlap, even after a sibling settles or retries."""
    if record.get("kanban_dispatch"):
        return
    attempt["workspace_start"] = record.get("workspace_sequence", 0)
    # A superseded parent check cannot settle. A child can still be running.
    states = dag_run.derive(record, (), 0.0) if record.get("repairs") else {}
    for sibling in record["nodes"]:
        if sibling is node or not sibling["attempts"]:
            continue
        other = sibling["attempts"][-1]
        if other.get("lane") == "parent" and states and states[sibling["id"]]["state"] == "superseded":
            continue
        if dag_run.attempt_open(other) and other.get("lane") != "fanout":
            for current, peer in ((attempt, sibling), (other, node)):
                peers = current.setdefault("overlap", [])
                if peer["id"] not in peers:
                    peers.append(peer["id"])
    before = read("")
    if "reason" in before:
        attempt["workspace"] = unobserved(before["reason"])
        return
    # Share a baseline between parallel nodes. Leave some room for settlement.
    # write_run checks the actual serialized size again after every transition.
    key = hashlib.sha256(json.dumps(before, sort_keys=True).encode()).hexdigest()
    bases = record.setdefault("workspace_bases", {})
    if key not in bases:
        if len(json.dumps(record)) + len(json.dumps(before)) > dag_run.MAX_RECORD_BYTES - 8192:
            attempt["workspace"] = unobserved("record_limit")
            return
        bases[key] = before
    attempt["workspace_base"] = key


def unobserved(reason: str) -> dict[str, Any]:
    return {"state": "unobserved", "reason": reason}


def _mixed(
    commits: list[list[str]], own: list[str], theirs: list[str], base: str, committed: set[str],
) -> set[str]:
    """Paths of an overlapping node's scope that share a commit with this node's own work.

    A node without a scope owns here what no overlapping node declared.
    """
    def held(path: str, scope: list[str]) -> bool:
        return _covered(_lexical(os.path.join(base, path)), scope, base, resolve=False)

    if not theirs:
        return set()
    # A rewind or merge can leave a tree difference with no corresponding
    # log entry. Do not excuse it as an independent sibling commit.
    unexplained = committed.copy()
    mixed: set[str] = set()
    for paths in commits:
        unexplained.difference_update(paths)
        taken = {p for p in paths if held(p, theirs) and not held(p, own)}
        if any(held(p, own) if own else p not in taken for p in paths):
            mixed |= taken
    return mixed | {p for p in unexplained if held(p, theirs) and not held(p, own)}


def _observe(record, node, attempt, tools, read):
    key = attempt.get("workspace_base")
    if not key:
        return view(attempt), []
    before = record.get("workspace_bases", {}).get(key)
    if not before or hashlib.sha256(json.dumps(before, sort_keys=True).encode()).hexdigest() != key:
        return unobserved("no_baseline"), []
    shell = bool(tools and _SHELL.intersection(tools)) and attempt.get("lane") != "parent"
    if tools and not shell and attempt.get("lane") != "parent":
        return {"state": "not_needed", "reason": "no_shell"}, []
    after = read(before["head"])
    if "reason" in after:
        return unobserved(after["reason"]), []
    if bool(before["head"]) != bool(after["head"]):
        return unobserved("workspace_changed"), []
    first, last = before["files"], after["files"]
    committed = set(after.get("committed", []))
    changed = committed | {p for p in first.keys() | last.keys() if first.get(p) != last.get(p)}
    peers = attempt.get("overlap", [])
    active = {node["id"], *peers}
    scopes = [s for n in record["nodes"] if n["id"] in active for s in n["write_scope"]]
    declared = [s for n in record["nodes"] for s in n["write_scope"]]
    base = _lexical(record["workspace_root"])
    mixed = _mixed(after.get("commits", []), node["write_scope"],
                   [s for n in record["nodes"] if n["id"] in peers for s in n["write_scope"]], base, committed)
    outside, refuse = [], []
    for path in sorted(changed):
        target = _lexical(os.path.join(base, path))
        # Changes in an overlapping sibling's scope are expected while peers share the working
        # tree. A commit of only its paths looks like its own, since git does not record which
        # node made it, but one that mixes them with this node's scope is reported (#4097).
        if not node.get("read_only") and path not in mixed and _covered(target, scopes, base, resolve=False):
            continue
        outside.append(path)
        tracked = path in committed or any(files.get(path, "").startswith("t") for files in (first, last))
        if shell and not peers and (tracked or _covered(target, declared, base, resolve=False)):
            refuse.append(path)
    return {"state": "changed" if outside else "clean", "count": len(outside),
            "paths": outside[:_PATH_LIMIT], "overlap": bool(peers),
            "read_only": bool(node.get("read_only"))}, refuse


def discard(record, attempt):
    key = attempt.pop("workspace_base", None)
    if key and not any(a.get("workspace_base") == key for n in record["nodes"] for a in n["attempts"]):
        record.get("workspace_bases", {}).pop(key, None)
        if not record.get("workspace_bases"):
            record.pop("workspace_bases", None)


def make_room(record: dict[str, Any], excess: int) -> None:
    """Shrink optional evidence only. Keep changed counts and window ordering for the verdict."""
    attempts = [a for n in record.get("nodes", []) for a in n.get("attempts", [])]
    # Remove trailing samples first, newest window first. json.dumps uses ASCII
    # escapes, so even one name can cost much more than its filesystem length.
    # Stage reductions until they suffice. If a baseline must go anyway,
    # keep the samples, especially short names whose omission saves nothing.
    reductions = []
    for attempt in sorted(attempts, key=lambda a: a.get("workspace_end", 0), reverse=True):
        if view(attempt)["state"] != "changed":
            continue
        item = attempt["workspace"]
        original_size = len(json.dumps(item))
        smaller = dict(item, paths_omitted=True, paths=list(item["paths"]))
        while smaller["paths"]:
            smaller["paths"].pop()
            saved = original_size - len(json.dumps(smaller))
            if saved >= excess or not smaller["paths"]:
                if saved > 0:
                    reductions.append((attempt, smaller))
                    excess -= saved
                break
        if excess <= 0:
            for target, observation in reductions:
                target["workspace"] = observation
            return
    # A baseline is shared. Release every reference together and tell each
    # still-open attempt why it can no longer compare its endpoints.
    bases = record.get("workspace_bases", {})
    for key in sorted(bases, key=lambda k: len(json.dumps(bases[k])), reverse=True):
        del bases[key]
        for attempt in attempts:
            if attempt.get("workspace_base") == key:
                del attempt["workspace_base"]
                attempt["workspace"] = unobserved("record_limit")
        if not bases:
            record.pop("workspace_bases")
        remaining = len(json.dumps(record)) + 1 - dag_run.MAX_RECORD_BYTES  # trailing newline
        if remaining <= 0:
            return
        if not bases and reductions:
            # With no baselines left this pass can only trim samples, never recurse again.
            make_room(record, remaining)


def finish(record, node, outcome, tools, read: Reader | None):
    attempt = node["attempts"][-1]
    if record.get("kanban_dispatch") or attempt.get("lane") == "fanout" or read is None:
        return
    try:
        observation, refuse = _observe(record, node, attempt, tools, read)
    except (OSError, ValueError, RuntimeError):
        observation, refuse = unobserved("read_failed"), []
    if outcome == "accepted" and refuse:
        kind = "during a read-only attempt" if node.get("read_only") else "outside the write scope"
        raise dag_run.DagRefusal(
            "workspace_scope_changed",
            f"Workspace paths changed {kind} while only {node['id']} was out and Hermes observed shell use: "
            f"{names(refuse)}. The writer is unknown. Settle failed and repair, or settle blocked.")
    discard(record, attempt)
    attempt["workspace"] = observation
    record["workspace_sequence"] = record.get("workspace_sequence", 0) + 1
    attempt["workspace_end"] = record["workspace_sequence"]


def names(paths: list[str], *, omitted: bool = False) -> str:
    if not paths and omitted:
        return "(paths omitted)"

    shown, left = dag_run._fit([json.dumps(p, ensure_ascii=False) for p in paths[:_PATH_LIMIT]],
                               dag_run.SCOPE_MAP_CHARS, ", ")
    if shown and len(shown[0]) > dag_run.SCOPE_MAP_CHARS:
        return shown[0][:dag_run.SCOPE_MAP_CHARS] + ("… (clipped, more paths omitted)" if omitted else "… (clipped)")
    return ", ".join(shown) + (" (more paths omitted)" if omitted or left or len(paths) > _PATH_LIMIT else "")


def describe(observation: Mapping[str, Any]) -> str:
    if observation["state"] == "changed":
        kind = "during a read-only window" if observation["read_only"] else "outside active write scopes"
        paths = observation["paths"]
        shown = names(paths, omitted=observation["count"] > len(paths))
        return f"Workspace changed {kind} ({observation['count']}, writer unknown): {shown}."
    if observation["state"] == "clean":
        return ("Workspace checked, no changes during this read-only window." if observation["read_only"]
                else "Workspace checked, no changes outside active scopes.")
    return f"Workspace {observation['state']} ({observation['reason']})."


def pending(record: Mapping[str, Any]) -> list[dict[str, Any]]:
    """A check must start after the observed window closed, even with identical timestamps."""
    checked = max((a.get("workspace_start", 0) for n in record["nodes"] if dag_run.is_verification(n)
                   for a in n["attempts"] if a.get("outcome") == "accepted" and a.get("handoff_checked") is not False),
                  default=0)
    return [item for n in record["nodes"] for a in n["attempts"]
            if a.get("workspace_end", 0) > checked and (item := view(a))["state"] == "changed"]


def _valid_path(path: object) -> bool:
    return (isinstance(path, str) and path.isprintable() and path not in ("", ".")
            and not Path(path).anchor and ".." not in Path(path).parts)


def view(attempt: Mapping[str, Any]) -> dict[str, Any]:
    """Project only the bounded observation fields, never an open baseline or extra record data."""
    item = attempt.get("workspace")
    if not isinstance(item, Mapping):
        return unobserved("pending" if attempt.get("workspace_base") else "no_baseline")
    state = item.get("state")
    reason = item.get("reason")
    if state in ("unobserved", "not_needed") and isinstance(reason, str) and re.fullmatch("[a-z_]{1,32}", reason):
        return {"state": state, "reason": reason}
    paths, count = item.get("paths"), item.get("count")
    if (state in ("clean", "changed") and isinstance(paths, list) and type(count) is int
            and 0 <= count and (count > 0) == (state == "changed")
            and (len(paths) == min(count, _PATH_LIMIT)
                 or (item.get("paths_omitted") is True and len(paths) < min(count, _PATH_LIMIT)))
            and all(_valid_path(p) for p in paths)):
        return {"state": state, "paths": paths, "count": count, "overlap": item.get("overlap") is True,
                "read_only": item.get("read_only") is True}
    return unobserved("invalid_observation")


def brief(record: Mapping[str, Any]) -> str:
    observations = pending(record)
    notes = []
    if observations:
        paths = sorted({path for item in observations for path in item["paths"]})
        omitted = any(item["count"] > len(item["paths"]) for item in observations)
        notes.append("Check these workspace changes outside active scopes or during read-only windows "
                     f"(writer unknown, paths shown as data): {names(paths, omitted=omitted)}")
    gaps = {item["reason"] for node in record["nodes"] for attempt in node["attempts"]
            if attempt.get("outcome") and "workspace" in attempt
            and (item := view(attempt))["state"] == "unobserved"}
    if gaps:
        notes.append(f"Workspace unobserved in earlier windows ({', '.join(sorted(gaps))}).")
    return " ".join(notes)
