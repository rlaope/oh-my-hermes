"""Whether the round-end consistency check can pay off for the Python a turn edited.

The check (`hooks/verify_hooks.ROUND_END_CHECKLIST`) costs one more round of the turn, and it pays
off only when something outside the edited files has to change with the edit. This module decides,
deterministically and from the disk alone, whether such a thing exists:

1. ``snapshot_before_edit`` (``pre_tool_call``, before any gate):
   - At the turn's first tool call that is not a read (``_READ_TOOLS``), it records a bounded
     ``(mtime, size)`` index of the workspace's ``.py`` / ``.pyi`` files. A read changes no file, so
     the index taken after one is the index the turn started with, and a turn that only reads pays
     for no walk. A file modified within ``RACY_WINDOW_NS`` of the index is also given a digest of its
     bytes: a same-size rewrite inside one tick of the filesystem's clock keeps its
     ``(mtime, size)``, so only its bytes can show it changed.
   - Before each ``patch`` / ``write_file`` of such a file, it keeps the file's text, once per turn
     (``""`` for a file that does not exist yet). Before each ``terminal`` / ``execute_code`` call it
     does the same for every such file the call's arguments name (``printf ... >> tests/test_x.py``,
     ``sed -i ... a.py``), within a budget of their own; at the next tool call the ones the command left
     unchanged are dropped.
   - Root resolution, indexing and file reads share one caller-side deadline per call. An expired
     probe cannot publish a late baseline, even if a mounted directory eventually responds.
   - A file that changed since the index before its first snapshot (a command that did not name it,
     or a delegated child's edit) is marked as having no turn-start text.
   - No index is taken for a session whose platform never gets the check (``note_turn_posture``, from
     ``pre_llm_call``), or for a root whose last index ran over budget within ``OVER_BUDGET_SECONDS``.
   - No walk ever starts at the user's home directory or above it (`_covers_home`): such a root reaches
     macOS privacy-protected folders (``~/Desktop``, ``~/Documents``, ``~/Downloads``, ...), and from a
     background gateway ``open()`` on one can block in the kernel with no deadline check able to end it.
     The root is treated as over budget, as one too large to walk would be.
   - Residual: Hermes blocks a tool call whose ``pre_tool_call`` times out, so no call this hook
     missed that way runs, and an index missed at one call is taken at the next. The one gap is a
     host-internal exception in ``_dispatch_pre_tool_call_hooks``, which never blocks the call. If it
     hits the turn's first call that is not a read (``_READ_TOOLS``) and that tool changes a Python
     file, the index is taken at the next call, after the change, and the change is not seen. A file
     changed by something other than the turn's tools (an editor, a background process) before that
     first call is part of the index, not a change of the turn.
2. ``round_end_trigger`` (``pre_verify``, attempt 0):
   - It re-indexes the workspace to find every Python file the turn changed, by any tool.
   - It diffs each kept snapshot against the disk, and finds the definitions the changed lines touch
     with stdlib ``ast``. Module and class level are read, including ``if`` / ``try`` / ``with``
     bodies.
   - It scans the other files for one of four signals:

     - ``copy``: a touched top-level definition is also defined at the top level of another file;
     - ``renamed``: a definition the edit removed is still named in another Python file or a config
       file (``.toml`` ``.cfg`` ``.ini`` ``.yaml`` ``.yml`` ``.json``);
     - ``signature``: a touched function's parameters or return annotation changed, or a class's
       constructor shape did (``__init__`` / ``__new__`` / ``__call__``, annotated fields, abstract
       methods), and the function or class is named in another file;
     - ``line_copy``: a non-trivial line the edit replaced or removed also appears elsewhere.

   - A ``signature`` hit on a module-level function is dropped when every mention of its name in
     that file is proven to need no change (``_settled``): another object's member (``param.name``),
     or an import of it from the edited module used only in calls that bind the same way before and
     after the edit. Anything unproven keeps the hit.
3. ``shell_changed_files`` (``transform_tool_result`` of a ``terminal`` / ``execute_code`` call): Hermes
   calls ``pre_verify`` only after a ``patch`` / ``write_file`` landed, so for a turn that made neither it
   re-indexes the workspace after each command and, when the command changed a Python file, returns every
   Python file the turn changed. ``verify_hooks.shell_round_end_note`` gives those files the structural
   round-end notes, each check once per turn. Of a model message's calls only the last one that is not a read is
   looked at (``note_tool_batch``), and a turn whose state ``pre_verify`` already consumed gets none.

No signal means the check is skipped. Every other outcome fires it as it fired before this module:

- a changed source file that is not Python;
- a Python file changed this turn without a turn-start snapshot (``opaque_edit``), including a racy one
  too large or unreadable to digest, which counts as changed;
- a changed file that does not parse;
- a non-trivial change that touches no definition, import or docstring (``unattributed``);
- an index or scan over its entry or time budget, or a root cached as over budget;
- a Python file or a directory under the root that is a symlink leaving it (``outside_link``);
- a session that had no index taken because its platform never gets the check, if it is asked anyway;
- an unedited Python file too large or unreadable to rule out;
- any error.

State is per process and per session, reset when a new turn id reaches ``pre_tool_call`` and consumed
at the turn's first stop. Nothing here raises into a hook.
"""

from __future__ import annotations

import ast
import contextvars
import difflib
import hashlib
import json
import logging
import os
import re
import shlex
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import PurePosixPath
from typing import Any, Final, NamedTuple, TypeVar

from . import call_shape, export_check, lang_check, lsp_nav
from .impact_check import _imports_from, is_v4a_patch, module_names
from .lsp_nav import LspNavError, inside
from .tools.lsp_nav_tool import _workspace_root, workspace_relative

PYTHON_SUFFIXES: Final = (".py", ".pyi")
# Files a `renamed` name can be load-bearing in without being Python: entry points, tool and CI
# configuration. Prose (.md, .rst, .txt) is left out: docs and changelogs name old APIs on purpose.
CONFIG_SUFFIXES: Final = (".toml", ".cfg", ".ini", ".yaml", ".yml", ".json")
MAX_SNAPSHOT_FILES: Final = 32
MAX_SNAPSHOT_BYTES: Final = 4_000_000
MAX_FILE_BYTES: Final = 512_000
# Directory entries visited per walk (files and directories alike, pruned trees not counted).
MAX_SCAN_ENTRIES: Final = 5000
# The turn-start index runs inside `pre_tool_call`; the verdict (re-index plus scan) inside `pre_verify`.
INDEX_SECONDS: Final = 0.5
SCAN_SECONDS: Final = 2.0
# A file modified this close to the index's clock is racy: a later same-size rewrite can land in the
# same tick of the filesystem's clock (about 16 ms on Windows, a scheduler tick on Linux, 1 s on HFS+)
# and leave its (mtime, size) unmoved. Such a file is indexed with a digest of its bytes as well.
# Each digest is a read inside the index's budget, so a workspace with many files this fresh (a
# checkout seconds old) can run the index past INDEX_SECONDS, which fails open as `index_budget`.
# The window is measured on this machine's clock: on a network filesystem whose server clock lags it
# by more than the window less one tick, a fresh file is not digested and such a rewrite goes unseen.
RACY_WINDOW_NS: Final = 2_000_000_000
_DEADLINE_EVERY: Final = 64
# A root whose index ran over budget is not walked again for this long, in this process: later turns
# fire the check without paying for a walk that will not finish.
OVER_BUDGET_SECONDS: Final = 300.0
# Pruned like `lsp_nav` (VCS, virtualenvs, caches, hidden directories). Build outputs hold copies of
# the source that are not the source, but `build` and `dist` are also ordinary names for a scripts
# directory or a namespace subpackage, so each is pruned only on the shape a build tool leaves
# (`_build_output`): a `build` holding a setuptools/distutils work directory or no Python file in
# its first two levels (a CMake or JS build tree), a `dist` holding no top-level Python file.
_SKIP_DIRS: Final = lsp_nav._SKIP_DIRS
_BUILD_WORK_EXACT: Final = frozenset({"lib"})
_BUILD_WORK_PREFIXES: Final = ("lib.", "bdist.", "temp.", "__editable__")
# Subdirectories of a `build` listed when looking for Python one level down; past this many it is
# scanned as source rather than spend the index's time deciding.
_BUILD_PEEK_DIRS: Final = 64
# A replaced line shorter than this (after collapsing whitespace) is too common to call a copy.
MIN_COPY_LINE_CHARS: Final = 30
_MAX_SESSIONS: Final = 64
_EDIT_TOOLS: Final = frozenset({"patch", "write_file"})
# Tools that run a command or code, and so can change any file they name (`_named_python_files`).
_COMMAND_TOOLS: Final = frozenset({"terminal", "execute_code"})
# Tools that write no workspace file: the index is put off past them, to the turn's first other call.
# Closed on purpose: a tool not listed here (a delegated child, an MCP tool) may change a file, so it
# takes the index before it runs, as every call did.
_READ_TOOLS: Final = frozenset({"read_file", "search_files", "web_search", "web_extract"})
_V4A_HEADER: Final = re.compile(r"^\*\*\*\s*(?:Update|Add|Delete)\s+File:\s*(.+)$", re.MULTILINE)
_V4A_MOVE: Final = re.compile(r"^\*\*\*\s*Move\s+File:\s*(.+?)\s*->\s*(.+)$", re.MULTILINE)
# A Python file named in a non-edit call's argument (a shell command, a code string): a whole run of
# path characters that ends in `.py` / `.pyi` (so `x.pyc` and `a.py.bak` are not one). Only the first
# `MAX_NAMED_SCAN_CHARS` of each argument are read.
_PATH_RUN: Final = re.compile(r"[\w./@+~-]+")
MAX_NAMED_FILES: Final = 8
MAX_NAMED_SCAN_CHARS: Final = 65_536
# The command-named snapshots' own budget per session, apart from the edits' 32 files / 4 MB.
MAX_NAMED_SNAPSHOTS: Final = 16
MAX_NAMED_SNAPSHOT_BYTES: Final = 512_000
# Top-level names many unrelated modules define; one of them defined elsewhere is not a copy.
_COMMON_NAMES: Final = frozenset({"main", "log", "LOG", "logger", "LOGGER", "app"})
_CONSTRUCTOR_METHODS: Final = frozenset({"__init__", "__new__", "__call__"})
# Platforms `pre_verify` never gives the check (`verify_hooks._NO_CHECKLIST_PLATFORMS`, kept equal by a test).
NO_CHECK_PLATFORMS: Final = frozenset({"subagent"})
# The shell round end's checks (`verify_hooks.shell_round_end_note`), each said at most once per turn.
SHELL_NOTE_KINDS: Final = frozenset({"export", "test", "caller"})
# Statement bodies read as if their definitions sat at the enclosing level.
_BLOCK_FIELDS: Final = ("body", "orelse", "finalbody")

_LOG = logging.getLogger("omh.consistency_trigger")
_lock = threading.Lock()
# root -> (monotonic time, (reason, detail)) of its last index that could not finish.
_over_budget: "OrderedDict[str, tuple[float, tuple[str, str]]]" = OrderedDict()
# session -> False when the session's platform never gets the check (`note_turn_posture`).
_posture: "OrderedDict[str, bool]" = OrderedDict()
# session -> {"turn", "root", "indexed": bool, "index": {realpath: (mtime_ns, size[, digest])} | None,
#             "before": {realpath: str}, "opaque": set[str], "bytes": int}
_sessions: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
# session -> the turn whose round end already ran (`discard_snapshots`): state Hermes' `pre_verify` dropped
# mid-turn is rebuilt for the same turn without a shell round end, whose baseline would be mid-turn text.
_ended: "OrderedDict[str, str]" = OrderedDict()
# session -> (every id of the latest model message's tool calls, the ids of its last call that is not a
# read): the shell round end waits for that call, so a note never names a line a later call of the same
# message changed (`note_tool_batch`, from `post_api_request`).
_batches: "OrderedDict[str, tuple[frozenset[str], frozenset[str]]]" = OrderedDict()
# sessions where an earlier shell call in the current batch deferred its check to `last_writer`.
_deferred_batches: set[str] = set()


class Verdict(NamedTuple):
    fire: bool
    reason: str
    detail: str = ""


class _Budget(Exception):
    """A walk ran past its entry count or deadline."""


class _OutsideLink(Exception):
    """A Python file or a directory under the root is a symlink that leaves it."""


# A blocked syscall cannot be interrupted safely. Limit outstanding reads across
# sessions, with no queue and no executor shutdown that waits for a hung mount.
_PROBE_SLOTS = threading.BoundedSemaphore(4)
_T = TypeVar("_T")


def _bounded_probe(read: Callable[[], _T], deadline: float) -> _T:
    """Only the caller can publish a result. A late read releases its slot and is discarded."""
    if time.monotonic() >= deadline:
        raise _Budget("deadline")
    result: Future[_T] = Future()
    slots = _PROBE_SLOTS

    def run_workspace_probe() -> None:
        try:
            result.set_result(read())
        except Exception as exc:  # noqa: BLE001 - return the original exception to the observing hook
            result.set_exception(exc)
        finally:
            slots.release()

    worker = threading.Thread(target=run_workspace_probe, name="omh-workspace-probe", daemon=True)
    if not slots.acquire(blocking=False):
        raise _Budget("busy")
    try:
        worker.start()
    except RuntimeError:
        slots.release()
        raise _Budget("busy") from None
    worker.join(max(0.0, deadline - time.monotonic()))
    if not result.done() or time.monotonic() >= deadline:
        raise _Budget("deadline")
    return result.result()


# Single-segment shell commands that cannot mutate workspace files, shared by
# `note_tool_batch` and `verify_hooks.annotate_shell_round_end`. Any compound
# operator, redirection, command substitution, or mutating flag fails open to
# `False` (the full workspace check runs).
_SHELL_MUTATION_METACHARS: Final = re.compile(r"[><;|&\n`]|[$]\(")
_ENV_ASSIGN_RE: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*")
_READONLY_BINARIES: Final = frozenset(
    {"cat", "head", "tail", "wc", "ls", "stat", "file", "grep", "egrep", "fgrep", "pwd", "which", "echo"}
)
_READONLY_GIT_SUBCOMMANDS: Final = frozenset(
    {"status", "diff", "log", "show", "rev-parse", "ls-files", "grep", "blame", "describe"}
)
_READONLY_GIT_BRANCH_FLAGS: Final = frozenset(
    {"-a", "--all", "-r", "--remotes", "-v", "-vv", "--verbose", "--show-current", "--no-color", "--color", "--merged", "--no-merged"}
)
_RUFF_WRITE_FLAGS: Final = frozenset(
    {"--fix", "--fix-only", "--unsafe-fixes", "--fix-unsafe", "--add-noqa", "-o", "--output", "--output-file"}
)
_RUFF_WRITE_PREFIXES: Final = ("--output=", "--output-file=", "--fix-only", "--unsafe-fixes", "--add-noqa=")
_PYTEST_WRITE_FLAGS: Final = frozenset(
    {"--snapshot-update", "--update-snapshots", "--basetemp", "--junitxml", "--junit-xml", "--cache-clear", "--cov-report", "-o", "--output", "--write", "--fix", "-i", "--in-place"}
)
_PYTEST_WRITE_PREFIXES: Final = (
    "--basetemp=", "--junitxml=", "--junit-xml=", "--snapshot", "--update-snapshot", "--output=", "--cov-report=",
)
_LINT_WRITE_FLAGS: Final = frozenset(
    {"--output", "-o", "--output-file", "--html-report", "--xml-report", "--txt-report", "--cobertura-xml-report", "--junit-xml", "--write", "--fix", "-i", "--in-place"}
)
_LINT_WRITE_PREFIXES: Final = (
    "--output=", "--output-file=", "--html-report=", "--xml-report=", "--txt-report=", "--junit-xml=",
)


def _has_disallowed_flags(tokens: list[str], exact: frozenset[str], prefixes: tuple[str, ...]) -> bool:
    return any(tok in exact or tok.startswith(prefixes) for tok in tokens)


def is_readonly_shell_command(tool_name: object, args: object) -> bool:
    """True only for a single, strictly read-only terminal command that cannot edit workspace files."""
    if tool_name != "terminal" or not isinstance(args, dict):
        return False
    command = args.get("command")
    if not isinstance(command, str) or not command.strip():
        return False
    if _SHELL_MUTATION_METACHARS.search(command):
        return False
    try:
        tokens = shlex.split(command)
    except ValueError:
        return False
    if not tokens:
        return False
    idx = 0
    while idx < len(tokens) and _ENV_ASSIGN_RE.fullmatch(tokens[idx]):
        idx += 1
    if idx >= len(tokens):
        return False
    head = PurePosixPath(tokens[idx].replace("\\", "/")).name.lower()
    rest = tokens[idx + 1 :]
    if head in _READONLY_BINARIES:
        return True
    if head == "rg":
        return not any(tok == "--pre" or tok.startswith("--pre=") for tok in rest)
    if head == "git" and rest:
        sub = rest[0].lower()
        sub_args = rest[1:]
        if sub in _READONLY_GIT_SUBCOMMANDS:
            return not any(tok == "--output" or tok.startswith("--output=") for tok in sub_args)
        if sub == "branch":
            return all(tok in _READONLY_GIT_BRANCH_FLAGS for tok in sub_args)
        return False
    if head == "ruff":
        return bool(rest) and rest[0].lower() == "check" and not _has_disallowed_flags(
            rest[1:], _RUFF_WRITE_FLAGS, _RUFF_WRITE_PREFIXES
        )
    if head == "pytest":
        return not _has_disallowed_flags(rest, _PYTEST_WRITE_FLAGS, _PYTEST_WRITE_PREFIXES)
    if head in {"mypy", "pyright", "flake8"}:
        return not _has_disallowed_flags(rest, _LINT_WRITE_FLAGS, _LINT_WRITE_PREFIXES)
    if head in {"python", "python3"} and len(rest) >= 2 and rest[0] == "-m":
        mod = rest[1].lower()
        if mod == "pytest":
            return not _has_disallowed_flags(rest[2:], _PYTEST_WRITE_FLAGS, _PYTEST_WRITE_PREFIXES)
        if mod in {"unittest", "compileall", "py_compile"}:
            return not _has_disallowed_flags(rest[2:], _LINT_WRITE_FLAGS, _LINT_WRITE_PREFIXES)
    return False


def _parsed_call_arguments(call: dict[str, Any], function: object) -> object:
    raw = None
    if isinstance(function, dict):
        raw = function.get("arguments")
        if raw is None:
            raw = function.get("input")
    if raw is None:
        raw = call.get("arguments")
    if raw is None:
        raw = call.get("input")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError, RecursionError):
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def snapshot_before_edit(kwargs: dict[str, Any], tool_input: object) -> None:
    """``pre_tool_call``: index the workspace at the turn's first call that is not a read (``_READ_TOOLS``);
    snapshot Python files before edits."""
    try:
        session_id = str(kwargs.get("session_id", "") or kwargs.get("task_id", "") or "")
        if not session_id:
            return
        deadline = time.monotonic() + INDEX_SECONDS
        state = _turn_state(session_id, kwargs, deadline)
        if state["root"] is None:
            return
        tool_name = kwargs.get("tool_name")
        if tool_name in _EDIT_TOOLS:
            with _lock:
                state["edit_tool"] = True  # Hermes ends this turn through `pre_verify`: no shell round end
        elif tool_name not in _READ_TOOLS:
            with _lock:
                state["other_tool"] = True
        if tool_name not in _READ_TOOLS:
            _take_index(session_id, state, deadline)
        _prune_named(state, deadline)
        if not isinstance(tool_input, dict):
            return
        if tool_name in _EDIT_TOOLS:
            requested_paths = _edit_targets(str(tool_name), tool_input)
        elif tool_name in _COMMAND_TOOLS:
            # A command or a code string that names a Python file may change it: its text is kept now,
            # before the call runs, so a `printf >> tests/x.py` or a `sed -i` on a named file is
            # diffed like a patch instead of firing as opaque. A file the call changes without naming
            # it still has no snapshot, and fires as before.
            requested_paths = _named_python_files(tool_input)
        else:
            return
        root = state["root"]
        index = state["index"]
        named = tool_name in _COMMAND_TOOLS
        if named and index is None:
            return  # without an index every verdict fires anyway; a command's snapshot buys nothing
        if not requested_paths:
            return
        with _lock:
            known = set(state["before"]).union(state["named"], state["opaque"], state["lang_before"])
        snapshots, opaque = _bounded_probe(
            lambda: _snapshot_paths(root, requested_paths, known, index, named, deadline), deadline)
        with _lock:
            state["opaque"].update(opaque)
            for path, text, python in snapshots:
                if path in state["before"] or path in state["named"] or path in state["opaque"]:
                    continue
                if not python:
                    if (path not in state["lang_before"] and len(state["lang_before"]) < MAX_SNAPSHOT_FILES
                            and state["lang_bytes"] + len(text) <= MAX_SNAPSHOT_BYTES):
                        state["lang_before"][path] = text
                        state["lang_bytes"] += len(text)
                elif named:
                    # A command's snapshots never take slots an edit needs.
                    if (len(state["named"]) < MAX_NAMED_SNAPSHOTS
                            and state["named_bytes"] + len(text) <= MAX_NAMED_SNAPSHOT_BYTES):
                        state["named"][path] = text
                        state["named_bytes"] += len(text)
                        state["pending"].append(path)
                elif len(state["before"]) < MAX_SNAPSHOT_FILES and state["bytes"] + len(text) <= MAX_SNAPSHOT_BYTES:
                    state["before"][path] = text
                    state["bytes"] += len(text)
    except _Budget:
        # A missing pre-edit snapshot is conservative: a later change is opaque.
        return
    except Exception as exc:  # noqa: BLE001 - never fail the call; a missing snapshot fires the check
        _LOG.warning("consistency_trigger snapshot failed=%s: %s", type(exc).__name__, exc)


def _snapshot_paths(root: str, requested_paths: list[str], known: set[str],
                    index: dict[str, tuple[Any, ...]] | None, named: bool,
                    deadline: float) -> tuple[list[tuple[str, str, bool]], set[str]]:
    """Collect a bounded batch privately, without mutating shared turn state."""
    snapshots: list[tuple[str, str, bool]] = []
    opaque: set[str] = set()
    sizes = {True: 0, False: 0}
    counts = {True: 0, False: 0}
    for requested in requested_paths:
        if time.monotonic() >= deadline:
            raise _Budget("deadline")
        python = requested.endswith(PYTHON_SUFFIXES)
        if not python and (named or lang_check.language_for(requested) is None):
            continue
        path = _resolve(requested, root)
        if path is None or path in known:
            continue
        known.add(path)
        if python and index is not None and _differs(index.get(path), _stat(path), path):
            # Already changed since the index: the text on disk is not the turn's starting text.
            opaque.add(path)
            continue
        if counts[python] >= MAX_SNAPSHOT_FILES:
            continue
        if time.monotonic() >= deadline:
            raise _Budget("deadline")
        text = _read(path, missing="")
        if text is not None and sizes[python] + len(text) <= (MAX_NAMED_SNAPSHOT_BYTES if named else MAX_SNAPSHOT_BYTES):
            snapshots.append((path, text, python))
            counts[python] += 1
            sizes[python] += len(text)
    return snapshots, opaque


def _prune_named(state: dict[str, Any], deadline: float) -> None:
    """Drop the command-named snapshots the previous command left unchanged."""
    index = state["index"]
    with _lock:
        pending, state["pending"] = state["pending"], []
    if not pending or index is None:
        return

    def unchanged() -> list[str]:
        matches = []
        for path in pending:
            if time.monotonic() >= deadline:
                raise _Budget("deadline")
            if not _differs(index.get(path), _stat(path), path):
                matches.append(path)
        return matches

    paths = _bounded_probe(unchanged, deadline)
    with _lock:
        for path in paths:
            text = state["named"].pop(path, None)
            if text is not None:
                state["named_bytes"] -= len(text)


def round_end_trigger(session_id: str, code_paths: tuple[str, ...]) -> Verdict:
    """``pre_verify`` attempt 0: whether the consistency check should fire for this turn's changed source
    files (``code_paths``). Consumes the session's state."""
    with _lock:
        state = _sessions.pop(session_id, None) if session_id else None
        if state is not None:
            _end_turn(session_id, state["turn"])
    started = time.monotonic()
    try:
        verdict = _decide(state, code_paths, started + SCAN_SECONDS)
    except Exception as exc:  # noqa: BLE001 - an undecidable turn fires the check, as before this module
        verdict = Verdict(True, "error", type(exc).__name__)
    _LOG.info("consistency_trigger session=%s fire=%s reason=%s detail=%s ms=%d", session_id, verdict.fire,
              verdict.reason, verdict.detail, (time.monotonic() - started) * 1000)
    return verdict


def turn_root(session_id: object) -> str | None:
    """The workspace root this session's tools resolved against this turn, without consuming its state."""
    if not isinstance(session_id, str) or not session_id:
        return None
    with _lock:
        state = _sessions.get(session_id)
        return state["root"] if state is not None else None


def turn_snapshots(session_id: object) -> dict[str, str]:
    """A copy of this turn's turn-start texts (realpath -> text, ``""`` for a file that did not exist),
    without consuming the session's state. Empty when the session has none."""
    if not isinstance(session_id, str) or not session_id:
        return {}
    with _lock:
        state = _sessions.get(session_id)
        return {**state["named"], **state["before"]} if state is not None else {}


def note_tool_batch(session_id: object, tool_calls: object) -> None:
    """``post_api_request``: keep the ids of the model message's tool calls, and of its last call that is
    not a read, for ``shell_changed_files``. Hermes runs a message's commands one after another and gives
    each result to ``transform_tool_result`` as it lands, but the model reads them all at once."""
    if not isinstance(session_id, str) or not session_id:
        return
    every: set[str] = set()
    last: frozenset[str] = frozenset()
    for call in tool_calls if isinstance(tool_calls, list) else ():
        if not isinstance(call, dict):
            continue
        ids = frozenset(value for key in ("id", "call_id") if isinstance(value := call.get(key), str) and value)
        function = call.get("function")
        name = function.get("name") if isinstance(function, dict) else call.get("name")
        call_args = _parsed_call_arguments(call, function)
        every |= ids
        if ids and name not in _READ_TOOLS and not is_readonly_shell_command(name, call_args):
            last = ids
    with _lock:
        _batches[session_id] = (frozenset(every), last)
        _batches.move_to_end(session_id)
        _deferred_batches.discard(session_id)
        while len(_batches) > _MAX_SESSIONS:
            evicted, _ = _batches.popitem(last=False)
            _deferred_batches.discard(evicted)


def has_deferred_shell_call(session_id: object) -> bool:
    """True when an earlier shell call in the current batch deferred its round-end check to ``last_writer``."""
    if not isinstance(session_id, str) or not session_id:
        return False
    with _lock:
        return session_id in _deferred_batches


def shell_changed_files(session_id: object, turn_id: object, tool_call_id: object = "") -> tuple[str, ...]:
    """After a ``terminal`` / ``execute_code`` call (``transform_tool_result``): every Python file this turn
    changed, when the call just changed one. Empty otherwise, and always empty for a turn that made a
    ``patch`` / ``write_file`` call (Hermes ends that turn through ``pre_verify``), a turn without an index,
    one whose shell round end is spent, or a re-index over budget.

    Hermes calls ``pre_verify`` only when a ``patch`` / ``write_file`` landed this turn, so a turn that
    edits only through the shell gets no round-end check. The evidence here is the files themselves: the
    workspace is re-indexed and compared with the index this function saw last (the turn-start one at
    first), so a call that changed no Python file costs one walk and says nothing. A call that a later call
    of the same model message may undo is not looked at: the last such call is (``note_tool_batch``). A call
    id the latest message does not hold is looked at, as every call was before batches were kept."""
    try:
        if not isinstance(session_id, str) or not session_id:
            return ()
        with _lock:
            every, last_writer = _batches.get(session_id, (frozenset(), frozenset()))
            if tool_call_id in every and tool_call_id not in last_writer:
                _deferred_batches.add(session_id)
                return ()
            _deferred_batches.discard(session_id)
            state = _sessions.get(session_id)
            if state is None or state["turn"] != str(turn_id or "") or state["index"] is None \
                    or state["edit_tool"] or state["shell_closed"] or state["shell_spent"] >= SHELL_NOTE_KINDS:
                return ()
            start, last, root = state["index"], state["shell_index"] or state["index"], state["root"]
        deadline = time.monotonic() + INDEX_SECONDS
        current = _bounded_probe(lambda: _index(root, deadline), deadline)
        with _lock:
            state["shell_index"] = current
        if not any(_differs(last.get(path), current.get(path), path) for path in set(last) | set(current)):
            return ()
        return tuple(sorted(path for path in set(start) | set(current)
                            if _differs(start.get(path), current.get(path), path)))
    except _Budget as exc:  # a walk past its entries or deadline: the designed undecidable case, not a fault
        _LOG.debug("consistency_trigger shell_changed skipped=%s: %s", type(exc).__name__, exc)
        return ()
    except Exception as exc:  # noqa: BLE001 - an undecidable call says nothing, as on a turn without this check
        _LOG.warning("consistency_trigger shell_changed failed=%s: %s", type(exc).__name__, exc)
        return ()


def spend_shell_round_end(session_id: object, kinds: object) -> None:
    """These checks of the shell round end (``SHELL_NOTE_KINDS``) have spoken for this turn: each is said
    once, like ``pre_verify``'s attempt 0. One that spoke does not silence the others: a caller note early in
    the turn leaves the test check free to name an expectation the turn rewrites later."""
    if isinstance(session_id, str) and session_id and isinstance(kinds, (set, frozenset, tuple, list)):
        with _lock:
            state = _sessions.get(session_id)
            if state is not None:
                state["shell_spent"] |= {kind for kind in kinds if kind in SHELL_NOTE_KINDS}


def shell_spent_kinds(session_id: object) -> frozenset[str]:
    """The checks of the shell round end that already spoke this turn."""
    if not isinstance(session_id, str) or not session_id:
        return frozenset()
    with _lock:
        state = _sessions.get(session_id)
        return frozenset(state["shell_spent"]) if state is not None else frozenset()


def discard_snapshots(session_id: object) -> None:
    """Drop the session's state without reading it (the turn's first stop did not need a verdict)."""
    if isinstance(session_id, str) and session_id:
        with _lock:
            state = _sessions.pop(session_id, None)
            if state is not None:
                _end_turn(session_id, state["turn"])


def note_turn_posture(session_id: object, platform: object) -> None:
    """``pre_llm_call``: remember whether this session's platform can get the check at all, so
    ``pre_tool_call`` (which is given no platform) spends no index on one that cannot. Only the platform
    rule `pre_verify` itself applies is used (`verify_hooks._NO_CHECKLIST_PLATFORMS`); the coding posture
    is not re-derived here, because a wrong guess would quietly turn every verdict into a fail-open."""
    if not isinstance(session_id, str) or not session_id:
        return
    with _lock:
        _posture[session_id] = str(platform or "") not in NO_CHECK_PLATFORMS
        _posture.move_to_end(session_id)
        while len(_posture) > _MAX_SESSIONS:
            _posture.popitem(last=False)


def turn_lang_snapshots(session_id: object) -> dict[str, str]:
    """Pre-edit snapshots of non-Python supported files (TS/JS/Go/Rust) edited this turn."""
    if not isinstance(session_id, str) or not session_id:
        return {}
    with _lock:
        state = _sessions.get(session_id)
        if state is None:
            return {}
        return dict(state.get("lang_before", {}))


def turn_removed_symbols(session_id: object) -> dict[str, set[str]]:
    """Top-level Python names removed from edited modules this turn (for rebound stale-alias detection)."""
    if not isinstance(session_id, str) or not session_id:
        return {}
    with _lock:
        state = _sessions.get(session_id)
        if state is None:
            return {}
        snaps = {**state.get("named", {}), **state.get("before", {})}
    removed: dict[str, set[str]] = {}
    for path, before_text in snaps.items():
        if not path.endswith(".py"):
            continue
        after_text = _read(path, missing="")
        if after_text is None:
            continue
        before_tree, after_tree = _parse(before_text), _parse(after_text)
        if before_tree is None or after_tree is None:
            continue
        try:
            before_names = export_check._bound_names(before_tree)
            after_names = export_check._bound_names(after_tree)
        except export_check._Unknown:
            continue
        diff = before_names - after_names
        if diff:
            removed[path] = diff
    return removed


def reset() -> None:
    """Forget every session's state and every cached over-budget root (tests)."""
    with _lock:
        _sessions.clear()
        _over_budget.clear()
        _posture.clear()
        _ended.clear()
        _batches.clear()
        _deferred_batches.clear()


def _end_turn(session_id: str, turn: str) -> None:
    """Under ``_lock``: the turn's round end ran (``pre_verify`` consumed its state)."""
    if not turn:
        return
    _ended[session_id] = turn
    _ended.move_to_end(session_id)
    while len(_ended) > _MAX_SESSIONS:
        _ended.popitem(last=False)


def _turn_state(session_id: str, kwargs: dict[str, Any], deadline: float) -> dict[str, Any]:
    """The session's state for this turn, started over when a new turn id arrives. Its index is not
    taken here: `_take_index` takes it at the turn's first call that is not a read."""
    turn = str(kwargs.get("turn_id", "") or "")
    with _lock:
        prior = _sessions.get(session_id)
        if prior is not None and prior["turn"] == turn:
            return prior
    # On Windows a previous turn's cwd can be an offline share. Even canonicalizing
    # it may block. Preserve Hermes' task-local context in the resolver only.
    task = kwargs.get("task_id")
    context = contextvars.copy_context()
    unindexed = ("", "")

    def resolve() -> str:
        base = context.run(_workspace_root, task)
        if time.monotonic() >= deadline:
            raise _Budget("deadline")
        return os.path.realpath(base or os.getcwd())

    try:
        root = _bounded_probe(resolve, deadline)
    except _Budget as exc:
        # No fallback to the gateway's own cwd, and no retry after a tool could have edited files.
        root = None
        unindexed = ("index_budget", f"root_{exc}")
    with _lock:
        state = _sessions.get(session_id)
        if state is not None and state["turn"] == turn:  # a parallel first call got here first
            return state
        if state is not prior:
            # A different turn claimed the session during resolution. Neither overwrite
            # its baseline nor let the older call add snapshots to the newer turn.
            raise _Budget("stale_turn")
        state = {"turn": turn, "root": root, "indexed": root is None, "index": None, "unindexed": unindexed, "before": {},
                 "opaque": set(), "bytes": 0, "named": {}, "named_bytes": 0, "pending": [],
                 "lang_before": {}, "lang_bytes": 0,
                 "edit_tool": False, "other_tool": False, "shell_index": None, "shell_spent": set(),
                 "shell_closed": bool(turn) and _ended.get(session_id) == turn}
        _sessions.pop(session_id, None)
        _sessions[session_id] = state
        while len(_sessions) > _MAX_SESSIONS:
            _sessions.popitem(last=False)
        return state


def _take_index(session_id: str, state: dict[str, Any], deadline: float) -> None:
    """Index the turn's root once, before the turn's first call that can change a file runs."""
    with _lock:
        if state["indexed"]:
            return
        eligible = _posture.get(session_id, True)
        cached = _over_budget.get(state["root"])
    root = state["root"]
    index: dict[str, tuple[Any, ...]] | None = None
    unindexed: tuple[str, str] = ("", "")
    if not eligible:
        unindexed = ("no_check_session", "")
    elif cached is not None and time.monotonic() - cached[0] < OVER_BUDGET_SECONDS:
        unindexed = cached[1]
    else:
        try:
            index = _bounded_probe(lambda: _index(root, deadline), deadline)
        except (_Budget, _OutsideLink) as exc:
            unindexed = ("outside_link", str(exc)) if isinstance(exc, _OutsideLink) else ("index_budget", str(exc))
            if unindexed != ("index_budget", "busy"):  # contention says nothing about this workspace
                with _lock:
                    _over_budget[root] = (time.monotonic(), unindexed)
                    _over_budget.move_to_end(root)
                    while len(_over_budget) > _MAX_SESSIONS:
                        _over_budget.popitem(last=False)
    with _lock:
        if not state["indexed"]:  # a parallel call may have indexed first; the first index stands
            state["indexed"], state["index"], state["unindexed"] = True, index, unindexed


def _decide(state: dict[str, Any] | None, code_paths: tuple[str, ...], deadline: float) -> Verdict:
    if state is None:
        return Verdict(True, "no_snapshot")
    root = state["root"]
    if root is None:
        return Verdict(True, *state["unindexed"])
    reported: set[str] = set()
    clean_non_python = False
    for item in code_paths:
        path = os.path.realpath(item if os.path.isabs(item) else os.path.join(root, item))
        if not path.endswith(PYTHON_SUFFIXES):
            lang_before = state.get("lang_before", {})
            if lang_check.language_for(path) is not None and path in lang_before:
                after_text = _read(path, missing="")
                if after_text is not None:
                    if lang_check.has_public_symbol_change(path, lang_before[path], after_text):
                        return Verdict(True, "lang_public_change", os.path.basename(path))
                    clean_non_python = True
                    continue
            return Verdict(True, "not_python", os.path.basename(path))
        reported.add(path)
    if not reported and clean_non_python and not state.get("other_tool"):
        return Verdict(False, "no_public_symbol_change")
    if not state["indexed"]:
        # Only reads ran this turn, so no tool changed a file and none has a snapshot: a reported
        # file fires as opaque, as it did when the index was taken at the turn's first call.
        if reported:
            return Verdict(True, "opaque_edit", _relative(min(reported), root))
        return Verdict(False, "no_public_symbol_change" if clean_non_python else "nothing_changed")
    if state["index"] is None:
        reason, detail = state["unindexed"]
        return Verdict(True, reason or "index_budget", detail)
    try:
        current = _index(root, deadline)
    except _Budget:
        return Verdict(True, "scan_budget", "index")
    except _OutsideLink as exc:
        return Verdict(True, "outside_link", str(exc))
    before_index = state["index"]
    changed = {path for path in set(before_index) | set(current)
               if _differs(before_index.get(path), current.get(path), path)}
    changed |= reported
    needles = _Needles()
    for path in sorted(changed):
        before = state["before"].get(path, state["named"].get(path))
        if path in state["opaque"] or before is None:
            return Verdict(True, "opaque_edit", _relative(path, root))
        after = _read(path, missing="")
        if after is None:
            return Verdict(True, "too_large", _relative(path, root))
        status = _collect(before, after, needles, path)
        if status != "ok":
            return Verdict(True, status, _relative(path, root))
    if needles.empty():
        if clean_non_python and not changed:
            return Verdict(False, "no_public_symbol_change")
        return Verdict(False, "nothing_changed")
    return _scan(root, changed, needles, deadline)


class _Needles:
    def __init__(self) -> None:
        self.defined: set[str] = set()   # copy: defined at the top level elsewhere
        self.renamed: set[str] = set()   # renamed: named elsewhere, Python or config
        self.signature: set[str] = set()  # signature: named elsewhere
        self.lines: set[str] = set()     # line_copy: appears as a line elsewhere
        # signature needles that are module-level functions (`_callable`): name -> (edited file, the
        # definition before, after); None when the name cannot be settled reference by reference.
        self.callables: dict[str, tuple[str, ast.AST, ast.AST] | None] = {}

    def empty(self) -> bool:
        return not (self.defined or self.renamed or self.signature or self.lines)

    def note_callable(self, name: str, path: str, qualified: str, old: list[tuple[int, int, ast.AST]],
                      new: list[tuple[int, int, ast.AST]]) -> None:
        """Keep a module-level function whose signature changed, for `_settled`; any other shape, or a
        second definition of the name in this turn's files, makes the name unsettleable."""
        if name in self.callables:
            self.callables[name] = None
            return
        nodes = [node for _s, _e, node in old] + [node for _s, _e, node in new]
        ok = ("." not in qualified and len(old) == 1 and len(new) == 1 and all(map(_is_function, nodes))
              and type(nodes[0]) is type(nodes[1]) and not any(node.decorator_list for node in nodes)
              and ast.dump(nodes[0].returns or ast.Constant(None)) == ast.dump(nodes[1].returns or ast.Constant(None)))
        self.callables[name] = (path, nodes[0], nodes[1]) if ok else None


def _collect(before: str, after: str, needles: _Needles, path: str = "") -> str:
    """Add what this file's edit could have a copy or a reference of elsewhere.

    Returns ``"ok"``, ``"parse_error"`` (either side does not parse) or ``"unattributed"`` (a
    non-trivial changed hunk touches no definition or import, so nothing here can be searched for).
    """
    before_tree, after_tree = _parse(before), _parse(after)
    if before_tree is None or after_tree is None:
        return "parse_error"
    old_lines, new_lines = before.splitlines(), after.splitlines()
    old_defs, new_defs = _definitions(before_tree), _definitions(after_tree)
    old_spans = [span for entries in old_defs.values() for span in entries] + _import_spans(before_tree)
    new_spans = [span for entries in new_defs.values() for span in entries] + _import_spans(after_tree)
    touched_lines: set[int] = set()
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        lines = {i1, i1 + 1} if i1 == i2 else set(range(i1 + 1, i2 + 1))
        touched_lines |= lines
        # Attributed when the hunk's old lines sit in a definition or import before the edit, or its
        # new lines in one after it (a definition or import the edit added). A pure insertion is
        # judged by its new lines only: sitting next to a definition does not make it part of one.
        old_side = set() if i1 == i2 else lines
        if not _trivial(old_lines[i1:i2] + new_lines[j1:j2]) and not _covered(old_side, old_spans) \
                and not _covered(set(range(j1 + 1, j2 + 1)), new_spans):
            return "unattributed"
        for line in old_lines[i1:i2]:
            normalized = " ".join(line.split())
            if len(normalized) >= MIN_COPY_LINE_CHARS and not normalized.startswith(("import ", "from ")):
                needles.lines.add(normalized)
    for qualified, entries in old_defs.items():
        name = qualified.rsplit(".", 1)[-1]
        if qualified not in new_defs:
            if not _dunder(name):
                needles.renamed.add(name)
            continue
        if not any(touched_lines.intersection(range(start, end + 1)) for start, end, _node in entries):
            continue
        top = qualified.split(".", 1)[0]
        if not _dunder(top) and top not in _COMMON_NAMES and not top.startswith("test"):
            needles.defined.add(top)
        old_sigs = sorted(_signature(node) for _s, _e, node in entries if _is_function(node))
        new_sigs = sorted(_signature(node) for _s, _e, node in new_defs[qualified] if _is_function(node))
        if old_sigs != new_sigs and not _dunder(name):
            needles.signature.add(name)
            needles.note_callable(name, path, qualified, entries, new_defs[qualified])
    # A constructor's signature, a field or an abstract method changes what callers of the class
    # depend on; callers name the class, not `__init__`, so the class is what is searched for.
    for qualified, entries in old_defs.items():
        new_entries = new_defs.get(qualified)
        classes = [node for _s, _e, node in entries if isinstance(node, ast.ClassDef)]
        new_classes = [node for _s, _e, node in new_entries or () if isinstance(node, ast.ClassDef)]
        if classes and new_classes and sorted(map(_class_shape, classes)) != sorted(map(_class_shape, new_classes)):
            needles.signature.add(qualified.rsplit(".", 1)[-1])
            needles.callables[qualified.rsplit(".", 1)[-1]] = None
    return "ok"


def _scan(root: str, edited: set[str], needles: _Needles, deadline: float) -> Verdict:
    defined = {name: re.compile(rf"^(?:async[ \t]+def|def|class)[ \t]+{re.escape(name)}\b|^{re.escape(name)}[ \t]*(?::[^=\n]*)?=(?!=)",
                                re.MULTILINE) for name in sorted(needles.defined)}
    named = {name: re.compile(rf"\b{re.escape(name)}\b") for name in sorted(needles.renamed | needles.signature)}
    renamed = {name: named[name] for name in sorted(needles.renamed)}
    suffixes = PYTHON_SUFFIXES + (CONFIG_SUFFIXES if renamed else ())
    settled: set[str] = set()
    try:
        for path in _walk(root, suffixes, deadline):
            if path in edited:
                continue
            where = workspace_relative(path, root)
            python = path.endswith(PYTHON_SUFFIXES)
            text = _read(path)
            if text is None:
                if python:  # cannot rule a reference out
                    return Verdict(True, "unreadable", where)
                continue  # an oversized config is a lockfile or a data dump, not a place a def is named
            if not python:
                for name, pattern in renamed.items():
                    if name in text and pattern.search(text):
                        return Verdict(True, "renamed", f"{name} in {where}")
                continue
            for name, pattern in defined.items():
                if name in text and pattern.search(text):
                    return Verdict(True, "copy", f"{name} in {where}")
            for name, pattern in named.items():
                if name in text and pattern.search(text):
                    if name not in needles.renamed and _settled(name, needles.callables.get(name), path, text, root,
                                                                edited, deadline):
                        settled.add(name)
                        continue
                    reason = "renamed" if name in needles.renamed else "signature"
                    return Verdict(True, reason, f"{name} in {where}")
            if needles.lines:
                lines = {" ".join(line.split()) for line in text.splitlines()}
                if any(line in lines for line in needles.lines):
                    return Verdict(True, "line_copy", where)
    except _Budget as exc:
        return Verdict(True, "scan_budget", str(exc))
    except _OutsideLink as exc:
        return Verdict(True, "outside_link", str(exc))
    return Verdict(False, "no_copy_or_reference", f"settled {','.join(sorted(settled))}" if settled else "")


def _settled(name: str, changed: tuple[str, ast.AST, ast.AST] | None, path: str, text: str, root: str,
             edited: set[str], deadline: float) -> bool:
    """Whether every mention of ``name`` in the unedited file ``path`` is proven not to need the
    signature change of the module-level function ``changed`` (its file, its definition before and
    after). Each ``\\bname\\b`` match in the text must be one of:

    - ``p.name``, an attribute of a name the file binds only as a function parameter: another
      object's member, not the edited module's function;
    - ``from <the edited module> import name [as alias]``, where the name the import binds is bound
      nowhere else in the file and is used only as ``alias(...)`` calls that bind the same way
      before and after the change (`_same_binding`) or as an ``__all__`` entry, and an alias that is
      not ``name`` appears in no other unedited Python or config file;
    - such a call ``name(...)``.

    A match in a comment, a string or any other use is unproven, and so is the whole file: the
    trigger then fires as before. Residual: a module object passed in as a parameter
    (``def f(mod): mod.name(...)``) is read as another object.
    """
    if changed is None:
        return False
    target, old, new = changed
    tree = _parse(text)
    if tree is None:
        return False
    nodes = list(ast.walk(tree))
    bindings = _bindings(nodes)
    parameters = _parameter_only_names(nodes, bindings)
    names = module_names(target, root)
    proven = 0
    aliases: dict[str, int] = {}
    for node in nodes:
        if isinstance(node, ast.Attribute) and node.attr == name and _root_name(node.value) in parameters:
            proven += 1
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == name and _imports_from(node, path, target, names) == "module":
                    proven += 1
                    bound = alias.asname or name
                    aliases[bound] = aliases.get(bound, 0) + 1
    for bound, count in aliases.items():
        if count != 1 or bindings.get(bound, 0) != 1:
            return False
        calls = [node for node in nodes if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                 and node.func.id == bound]
        if not all(_same_binding(call, old.args, new.args) for call in calls):
            return False
        if bound == name:
            proven += len(calls)
            continue
        if len(re.findall(rf"\b{re.escape(bound)}\b", text)) != 1 + len(calls) + _all_entries(nodes).count(bound):
            return False
        if _named_elsewhere(bound, root, edited | {path}, deadline):
            return False
    return proven == len(re.findall(rf"\b{re.escape(name)}\b", text))


def _bindings(nodes: list[ast.AST]) -> dict[str, int]:
    """How many times each name is bound in a file: by imports, ``def`` / ``class``, assignment,
    ``for`` / ``with`` / comprehension targets, ``except ... as``, ``global`` / ``nonlocal`` and
    ``match`` captures. Parameters are not counted."""
    counts: dict[str, int] = {}

    def add(item: str | None) -> None:
        if item:
            counts[item] = counts.get(item, 0) + 1

    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                add(alias.asname or alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                add(alias.asname or alias.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            add(node.name)
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            add(node.id)
        elif isinstance(node, ast.ExceptHandler):
            add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            for item in node.names:
                add(item)
        elif type(node).__name__ in ("MatchAs", "MatchStar"):
            add(getattr(node, "name", None))
        elif type(node).__name__ == "MatchMapping":
            add(getattr(node, "rest", None))
    return counts


def _parameter_only_names(nodes: list[ast.AST], bindings: dict[str, int]) -> set[str]:
    """Names the file binds only as function parameters."""
    return {node.arg for node in nodes if isinstance(node, ast.arg)} - set(bindings)


def _root_name(node: ast.AST) -> str | None:
    """The name an attribute chain starts from (``a`` for ``a.b.c``); None for any other base."""
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def _all_entries(nodes: list[ast.AST]) -> list[str]:
    """The string entries of every ``__all__`` assignment in a file."""
    entries: list[str] = []
    for node in nodes:
        targets = (node.targets if isinstance(node, ast.Assign)
                   else [node.target] if isinstance(node, (ast.AugAssign, ast.AnnAssign)) else [])
        if any(isinstance(target, ast.Name) and target.id == "__all__" for target in targets):
            value = getattr(node, "value", None)
            entries += [item.value for item in ast.walk(value) if isinstance(item, ast.Constant)
                        and isinstance(item.value, str)] if value is not None else []
    return entries


def _named_elsewhere(name: str, root: str, skip: set[str], deadline: float) -> bool:
    """Whether ``name`` appears as a word in any Python or config file under ``root`` outside ``skip``
    (or in a Python file too large or unreadable to rule out). Raises `_Budget` / `_OutsideLink` like
    the scan it runs inside."""
    pattern = re.compile(rf"\b{re.escape(name)}\b")
    for path in _walk(root, PYTHON_SUFFIXES + CONFIG_SUFFIXES, deadline):
        if path in skip:
            continue
        text = _read(path)
        if text is None:
            if path.endswith(PYTHON_SUFFIXES):
                return True
            continue
        if name in text and pattern.search(text):
            return True
    return False


def _same_binding(call: ast.Call, old: ast.arguments, new: ast.arguments) -> bool:
    """Whether ``call`` binds under both parameter lists (`call_shape.bind`) and the same way: each
    argument reaches a parameter of the same name and annotation, and the parameters it leaves to
    their defaults have the same defaults. A ``*args`` / ``**kwargs`` at the call, or an argument that
    only a ``*args`` / ``**kwargs`` parameter takes, is unproven."""
    if call_shape.bind(call_shape.shape(old), call) != "" or call_shape.bind(call_shape.shape(new), call) != "":
        return False
    before = _binding(call, old)
    return before is not None and before == _binding(call, new)


def _binding(call: ast.Call, params: ast.arguments) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    """For a call that binds: the parameters it binds, in call order with their annotations, and the
    sorted defaults of the ones it leaves unbound. None when an argument reaches ``*args`` /
    ``**kwargs``."""
    positional = params.posonlyargs + params.args
    if len(call.args) > len(positional):
        return None
    by_name = {arg.arg: arg for arg in params.args + params.kwonlyargs}
    bound = list(positional[:len(call.args)])
    for keyword in call.keywords:
        if keyword.arg not in by_name:
            return None
        bound.append(by_name[keyword.arg])
    defaults = dict(zip([arg.arg for arg in positional][len(positional) - len(params.defaults):], params.defaults))
    defaults.update((arg.arg, value) for arg, value in zip(params.kwonlyargs, params.kw_defaults) if value is not None)
    unbound = [arg for arg in positional + params.kwonlyargs if arg not in bound]
    shown = tuple(f"{arg.arg}:{ast.dump(arg.annotation) if arg.annotation else ''}" for arg in bound)
    return shown, tuple(sorted(f"{arg in params.kwonlyargs}:{ast.dump(defaults[arg.arg])}" for arg in unbound))


def _walk(root: str, suffixes: tuple[str, ...], deadline: float):
    """Realpaths of files under ``root`` with ``suffixes`` (sorted walk, pruned by `_SKIP_DIRS` and hidden
    directories). Raises `_Budget` past ``MAX_SCAN_ENTRIES`` entries visited or past ``deadline``, and
    `_OutsideLink` for a Python file or a directory that is a symlink leaving the root: what it points at
    is never read, and a reference could sit there."""
    if _covers_home(root):
        raise _Budget("home")
    visited = 0
    for dirpath, dirnames, filenames in os.walk(root):
        if time.monotonic() >= deadline:
            raise _Budget("deadline")
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")
                             and not _build_output(dirpath, d, deadline))
        visited += len(dirnames)
        if visited > MAX_SCAN_ENTRIES:
            raise _Budget("entries")
        # A wide level can spend the entire budget on link checks without visiting a file.
        if time.monotonic() >= deadline:
            raise _Budget("deadline")
        for name in dirnames:
            linked = os.path.join(dirpath, name)
            if os.path.islink(linked) and not inside(os.path.realpath(linked), root):
                raise _OutsideLink(workspace_relative(linked, root))
            if time.monotonic() >= deadline:
                raise _Budget("deadline")
        for filename in sorted(filenames):
            visited += 1
            if visited > MAX_SCAN_ENTRIES:
                raise _Budget("entries")
            if visited % _DEADLINE_EVERY == 0 and time.monotonic() >= deadline:
                raise _Budget("deadline")
            if not filename.endswith(suffixes):
                continue
            path = os.path.realpath(os.path.join(dirpath, filename))
            if not inside(path, root):
                if filename.endswith(PYTHON_SUFFIXES):
                    raise _OutsideLink(workspace_relative(os.path.join(dirpath, filename), root))
                continue
            if os.path.isfile(path):
                yield path


def _covers_home(root: str) -> bool:
    """Whether ``root`` is the user's home directory or one of its ancestors. A walk from there visits
    the home's privacy-protected folders, where a background process's ``open()`` can wait forever on
    a permission prompt no one sees; the walk's deadline is checked between entries, never inside one."""
    home = os.path.expanduser("~")
    if not home or home == "~":
        return False
    home = os.path.normcase(os.path.realpath(home))
    real_root = os.path.normcase(os.path.realpath(root))
    return real_root == home or home.startswith(real_root.rstrip(os.sep) + os.sep)


def _build_output(dirpath: str, name: str, deadline: float) -> bool:
    """A `build` or `dist` directory a build tool wrote, not source. A `build` is output when it holds
    a `lib`, `lib.*`, `bdist.*`, `temp.*` or `__editable__*` directory (setuptools and distutils work
    directories), or no Python file in its first two levels (a CMake or JS build tree); a `dist` when
    it holds no top-level `.py` file (wheels, sdists, bundles). Anything else under those names (a
    scripts directory, a namespace subpackage) is scanned."""
    if name not in ("build", "dist"):
        return False
    directory = os.path.join(dirpath, name)
    children = _children(directory, deadline)
    if children is None:
        return False
    if name == "dist":
        return not any(child.endswith(PYTHON_SUFFIXES) and not is_dir for child, is_dir in children)
    if any(child == "__init__.py" for child, _ in children):
        return False
    if any(is_dir and (child in _BUILD_WORK_EXACT or child.startswith(_BUILD_WORK_PREFIXES))
           for child, is_dir in children):
        return True
    if any(child.endswith(PYTHON_SUFFIXES) and not is_dir for child, is_dir in children):
        return False
    subdirectories = [child for child, is_dir in children if is_dir]
    if len(subdirectories) > _BUILD_PEEK_DIRS:
        return False
    for child in subdirectories:
        grandchildren = _children(os.path.join(directory, child), deadline)
        if grandchildren is None or any(item.endswith(PYTHON_SUFFIXES) and not is_dir
                                        for item, is_dir in grandchildren):
            return False
    return True


def _children(directory: str, deadline: float) -> list[tuple[str, bool]] | None:
    """``(name, is_dir)`` per entry of ``directory``, or None when it cannot be listed."""
    if time.monotonic() >= deadline:
        raise _Budget("deadline")
    try:
        with os.scandir(directory) as entries:
            children = []
            if time.monotonic() >= deadline:
                raise _Budget("deadline")
            for entry in entries:
                if time.monotonic() >= deadline:
                    raise _Budget("deadline")
                children.append((entry.name, entry.is_dir()))
                # is_dir() can consume the remaining time before the next iterator read.
                if time.monotonic() >= deadline:
                    raise _Budget("deadline")
            return children
    except OSError:
        return None


def _index(root: str, deadline: float) -> dict[str, tuple[Any, ...]]:
    """``(mtime_ns, size)`` per Python file under ``root``, with the digest of its bytes appended when it
    was modified within ``RACY_WINDOW_NS`` of the walk. A digest is read between the walk's own deadline
    checks, so it is paid for out of the same budget."""
    racy_from = time.time_ns() - RACY_WINDOW_NS
    index: dict[str, tuple[Any, ...]] = {}
    for path in _walk(root, PYTHON_SUFFIXES, deadline):
        stat = _stat(path)
        if stat is not None:
            index[path] = stat + (_digest(path),) if stat[0] >= racy_from else stat
    return index


def _differs(indexed: tuple[Any, ...] | None, current: tuple[Any, ...] | None, path: str) -> bool:
    """Whether ``path`` changed since the index saw it as ``indexed`` (None: absent then). ``current`` is
    its stat or index entry now (None: absent now). An unmoved stat proves nothing for a racy entry, so
    its bytes are compared; one too large or unreadable to digest counts as changed."""
    if indexed is None or current is None:
        return indexed is not current
    if indexed[:2] != current[:2]:
        return True
    if len(indexed) < 3:
        return False
    return indexed[2] is None or indexed[2] != (current[2] if len(current) > 2 else _digest(path))


def _digest(path: str) -> str | None:
    """A digest of a racy file's bytes; None when it is larger than ``MAX_FILE_BYTES`` (checked before
    any read, so the pre-edit snapshot, which has no deadline, never reads a large file whole) or cannot
    be read. ``_differs`` counts None as changed, as the scan counts a file it cannot read."""
    try:
        with open(path, "rb") as handle:
            if os.fstat(handle.fileno()).st_size > MAX_FILE_BYTES:
                return None
            data = handle.read(MAX_FILE_BYTES + 1)
    except OSError:
        return None
    return hashlib.sha256(data).hexdigest() if len(data) <= MAX_FILE_BYTES else None


def _stat(path: str) -> tuple[int, int] | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return (info.st_mtime_ns, info.st_size)


def _definitions(tree: ast.AST) -> dict[str, list[tuple[int, int, ast.AST]]]:
    """Module- and class-level functions, classes and assigned names, including those inside ``if`` /
    ``try`` / ``with`` bodies: qualified name -> every (first line, last line, node) defining it."""
    found: dict[str, list[tuple[int, int, ast.AST]]] = {}

    def visit(body: list[ast.stmt], prefix: str) -> None:
        for node in body:
            start = min([node.lineno] + [item.lineno for item in getattr(node, "decorator_list", [])])
            end = getattr(node, "end_lineno", None) or node.lineno
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                found.setdefault(prefix + node.name, []).append((start, end, node))
                if isinstance(node, ast.ClassDef):
                    visit(node.body, prefix + node.name + ".")
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for name in (item for target in targets for item in _target_names(target)):
                    found.setdefault(prefix + name, []).append((start, end, node))
            elif isinstance(node, (ast.If, ast.Try, ast.With, ast.AsyncWith)) or type(node).__name__ == "TryStar":
                for field in _BLOCK_FIELDS:
                    visit(getattr(node, field, None) or [], prefix)
                for handler in getattr(node, "handlers", None) or []:
                    visit(handler.body, prefix)

    visit(getattr(tree, "body", []), "")
    return found


def _target_names(target: ast.AST) -> list[str]:
    """Every name an assignment target binds: plain names, starred names, and nested tuples or lists.
    Attribute and subscript targets bind no module- or class-level name."""
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, ast.Starred):
        return _target_names(target.value)
    if isinstance(target, (ast.Tuple, ast.List)):
        return [name for item in target.elts for name in _target_names(item)]
    return []


def _import_spans(tree: ast.AST) -> list[tuple[int, int, ast.AST]]:
    """Imports and docstrings (the first string statement of the module, a class or a function): a
    change there is attributed, and nothing in it is searched for."""
    nodes: list[ast.AST] = [node for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))]
    for owner in [tree] + [node for node in ast.walk(tree)
                           if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]:
        body = getattr(owner, "body", None) or []
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                and isinstance(body[0].value.value, str):
            nodes.append(body[0])
    return [(node.lineno, getattr(node, "end_lineno", None) or node.lineno, node) for node in nodes]


def _class_shape(node: ast.ClassDef) -> str:
    """What a caller constructing or subclassing ``node`` depends on: constructor signatures, annotated
    fields (with whether each has a default), and abstract methods."""
    constructors = sorted(f"{item.name}:{_signature(item)}" for item in node.body
                          if _is_function(item) and item.name in _CONSTRUCTOR_METHODS)
    fields = [f"{item.target.id}={item.value is not None}" for item in node.body
              if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)]
    abstract = sorted(item.name for item in node.body if _is_function(item) and any(
        (isinstance(d, ast.Name) and d.id == "abstractmethod")
        or (isinstance(d, ast.Attribute) and d.attr == "abstractmethod") for d in item.decorator_list))
    return f"{constructors}|{fields}|{abstract}"


def _is_function(node: ast.AST) -> bool:
    return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))


def _signature(node: ast.AST) -> str:
    args = getattr(node, "args", None)
    returns = getattr(node, "returns", None)
    return f"{type(node).__name__}|{ast.dump(args) if args else ''}|{ast.dump(returns) if returns else ''}"


def _covered(lines: set[int], spans: list[tuple[int, int, ast.AST]]) -> bool:
    return any(start <= line <= end for line in lines for start, end, _node in spans)


def _trivial(lines: list[str]) -> bool:
    """Blank and comment-only lines: nothing a copy or a caller could depend on."""
    return all(not line.strip() or line.strip().startswith("#") for line in lines)


def _dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__")


def _relative(path: str, root: str) -> str:
    """A verdict's path: workspace-relative with `/` on every platform, or the bare name outside it."""
    return workspace_relative(path, root) if inside(path, root) else os.path.basename(path)


def _named_python_files(args: dict[str, Any]) -> list[str]:
    """The ``.py`` / ``.pyi`` paths spelled in a call's top-level string arguments, at most
    ``MAX_NAMED_FILES`` of them. Each is resolved against the workspace root, so one written relative
    to a directory the shell moved into resolves to another file or to none: the file the call
    really changed then has no snapshot and fires as opaque, as it did before."""
    found: list[str] = []
    for value in args.values():
        if not isinstance(value, str):
            continue
        for match in _PATH_RUN.finditer(value, 0, MAX_NAMED_SCAN_CHARS):
            token = match.group(0)
            # `~` is the shell's, not a workspace path; a bare `.py` is a glob's leftover (`*.py`).
            if token.startswith("~") or os.path.basename(token) in PYTHON_SUFFIXES:
                continue
            if token.endswith(PYTHON_SUFFIXES) and token not in found:
                found.append(token)
                if len(found) >= MAX_NAMED_FILES:
                    return found
    return found


def _edit_targets(tool_name: str, args: dict[str, Any]) -> list[str]:
    if tool_name == "patch" and is_v4a_patch(args):
        body = args.get("patch")
        if not isinstance(body, str):
            return []
        paths = [match.group(1).strip() for match in _V4A_HEADER.finditer(body)]
        for match in _V4A_MOVE.finditer(body):
            paths += [match.group(1).strip(), match.group(2).strip()]
        return paths
    path = args.get("path")
    return [path] if isinstance(path, str) and path else []


def _resolve(requested: str, root: str) -> str | None:
    try:
        return lsp_nav.resolve_path(requested, root)
    except LspNavError:
        return None


def _read(path: str, missing: str | None = None) -> str | None:
    """The file's text; ``missing`` when it does not exist; None when it is too large or unreadable."""
    try:
        if not os.path.isfile(path):
            return missing if not os.path.exists(path) else None
        with open(path, "rb") as handle:
            data = handle.read(MAX_FILE_BYTES + 1)
    except OSError:
        return None
    if len(data) > MAX_FILE_BYTES:
        return None
    return data.decode("utf-8", errors="replace")


def _parse(text: str) -> ast.AST | None:
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError):
        return None


__all__ = ["Verdict", "discard_snapshots", "has_deferred_shell_call", "is_readonly_shell_command",
           "note_tool_batch", "note_turn_posture", "reset", "round_end_trigger", "shell_changed_files",
           "shell_spent_kinds", "snapshot_before_edit", "spend_shell_round_end", "turn_lang_snapshots",
           "turn_removed_symbols", "turn_root", "turn_snapshots"]
