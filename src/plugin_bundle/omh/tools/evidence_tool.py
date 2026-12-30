from __future__ import annotations

from .. import behavior_evidence, runtime_paths
from ..todo_store import TodoStoreError

import ast
import contextlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path, PurePath
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, NamedTuple

from ..host_observation import OBSERVATION_SCHEMA, attach_public_observation, host_session_id, observe_plugin_tool_call
from . import _parameter

OMH_EVIDENCE_SCHEMA = {
    "name": "omh_gather_evidence",
    "description": (
        # The first sentence is the whole line Hermes' deferred-tool catalog
        # shows a model (it clips at 80 characters), so it names tests and the
        # call shape: a model looking for a test runner can call the tool from
        # the listing instead of searching and describing it first.
        'Run tests or allowlisted checks: commands=["python3 -m unittest tests.test_x"]. '
        "Explicit probe for verification evidence only."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "commands": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Allowlisted commands.",
            },
            "project_root": {
                "type": "string",
                "description": "Host cwd (default) or subdirectory.",
            },
            "workdir": _parameter("string", "Inside project_root."),
            "timeout": _parameter("integer", "Seconds per command, 60 default, 180 max."),
            "truncate": {
                "type": "integer",
                "description": "Tail characters per command, 4000 default, 20000 max.",
            },
            "observation": OBSERVATION_SCHEMA,
            "behavior": behavior_evidence.PARAMETER,
        },
        "required": ["commands"],
    },
}

SCHEMA_VERSION = "omh_evidence_probe/v1"
_MAX_COMMANDS = 8
_MAX_TIMEOUT_SECONDS = 180
_MAX_TRUNCATE_CHARS = 20_000
_DEFAULT_TIMEOUT_SECONDS = 60
_DEFAULT_TRUNCATE_CHARS = 4_000
_SHELL_METACHAR_RE = re.compile(r"[\n\r;&|`$<>(){}]")
# After a `-m unittest` prefix only these options may follow, plus, when the
# prefix names no test itself, a selection of test*.py modules inside workdir
# (`_unittest_selection_rejection`). Never `discover`, a start/top-level
# directory, or a module from outside workdir: a probe imports only the code
# default discovery from workdir could reach.
_UNITTEST_FLAGS = frozenset({
    "-v", "--verbose", "-q", "--quiet", "-f", "--failfast",
    "-b", "--buffer", "-c", "--catch", "--locals",
})
_UNITTEST_VALUE_FLAGS = frozenset({"-k"})
_UNITTEST_DOTTED_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
# The runner's own summary line; the last one in the output is the runner's.
_UNITTEST_RAN_RE = re.compile(r"^Ran ([0-9]{1,12}) tests?(?: in [^\n]*)?\s*$", re.MULTILINE)
# Python 3.12+ unittest and pytest both exit 5 when no test ran.
_NO_TESTS_RAN_EXIT_CODE = 5
# `git diff` options that write a file, run a configured external program, or
# read paths outside the repository. Every other argument that is not an option
# must name a path inside workdir: with two paths and one of them outside the
# repository, git switches to `--no-index` on its own and prints both files.
# That bounds filesystem paths only; a `:/` pathspec or `<rev>:<path>` still
# reaches the whole repository, which may extend above project_root.
_GIT_DIFF_REFUSED = ("--output", "--ext-diff", "--textconv", "--no-index")


class _OptionGrammar(NamedTuple):
    """The argparse options that may follow a prefix whose program opens paths.

    Anything not listed is refused, argparse abbreviations included. The value
    of a `paths` option names a path the program opens, and so does every
    positional argument when `operands` is set (at least one is then
    required); each must stay inside workdir. `refused` only adds the reason.
    """

    flags: frozenset[str] = frozenset()
    values: frozenset[str] = frozenset()
    paths: frozenset[str] = frozenset()
    refused: tuple[tuple[str, str], ...] = ()
    operands: bool = False


# The same options on Python 3.11 through 3.14. With no path compileall
# compiles every directory on sys.path, so a path is required.
_COMPILEALL_GRAMMAR = _OptionGrammar(
    flags=frozenset({"-l", "-f", "-q", "--hardlink-dupes"}),
    values=frozenset({"-r", "-x", "-o", "-j", "--workers", "--invalidation-mode"}),
    paths=frozenset({"-e"}),
    refused=(
        ("-i", "reads more paths from a file or stdin"),
        ("-b", "writes .pyc beside the sources, outside the private pycache"),
        ("-d", "rewrites the source path recorded in the bytecode"),
        ("-s", "rewrites the source path recorded in the bytecode"),
        ("-p", "rewrites the source path recorded in the bytecode"),
    ),
    operands=True,
)
# The omh prefixes with an option that opens a path or writes a file. The
# other shipped omh prefixes have no such option, and argparse refuses one they
# do not define.
_OMH_GRAMMARS = (
    (("omh", "doctor"), _OptionGrammar(
        flags=frozenset({"--json"}),
        values=frozenset({"--language"}),
        refused=(("--profile-isolation", "reads two profile homes named by the caller"),),
    )),
    (("omh", "docs", "workflows"), _OptionGrammar(
        flags=frozenset({"--check"}),
        paths=frozenset({"--output"}),
    )),
    (("omh", "release", "evidence-bundle"), _OptionGrammar(
        # A bare `--verify` reads the canonical bundle; a PATH after it is a
        # positional here, so it is refused.
        flags=frozenset({"--json", "--verify"}),
        values=frozenset({"--version", "--omh-command", "--archive-digest", "--artifact-digest"}),
        paths=frozenset({"--repo-root", "--artifact", "--notes-file"}),
        refused=(("--write", "writes the bundle into the OMH home"),),
    )),
    (("omh", "hermes", "kanban-dag-verdict"), _OptionGrammar(
        values=frozenset({"--board", "--task", "--kanban-run", "--dag-run"}),
    )),
)
_DEFAULT_ALLOWLIST = (
    "omh --help",
    "omh doctor",
    "omh probe",
    "omh harness validate",
    "omh docs workflows --check",
    "omh hermes kanban-dag-verdict",
    "omh release checklist",
    "omh release product-readiness",
    "omh release evidence-bundle",
    "python -m unittest",
    "python3 -m unittest",
    "python -m compileall",
    "python3 -m compileall",
    # No `uv run` prefix: `uv run` syncs and builds the project environment
    # (resolving indexes, running build backends) before the named command
    # starts, which is code execution and network access this probe cannot
    # bound by argv.
    "git diff --check",
    # Read-only prefix for the tests-first red-commit tamper probe
    # (`git diff <red-commit>.. -- <test paths>`), named by
    # `ulw-work/references/tdd-red-green.md`. Kept alongside the narrower
    # "git diff --check" entry for config compatibility.
    "git diff",
)


def omh_evidence_handler(args: dict, **kwargs) -> str:
    observation = observe_plugin_tool_call("omh_gather_evidence", args, kwargs)
    commands = args.get("commands", [])
    if not isinstance(commands, list) or not commands:
        return _json(_with_observation({"error": "commands must be a non-empty list"}, observation))
    if len(commands) > _MAX_COMMANDS:
        return _json(_with_observation({"error": f"too many commands: {len(commands)} > {_MAX_COMMANDS}"}, observation))

    try:
        project_root = _project_root(args, kwargs)
        if isinstance(project_root, dict):
            return _json(_with_observation(project_root, observation))
        workdir = _workdir(args, project_root)
    except runtime_paths.RuntimeBindingError as exc:
        return _json(_with_observation({"error": str(exc)}, observation))
    if not project_root.is_dir():
        return _json(
            _with_observation(
                {"error": "project_root must be an existing directory", "project_root": str(project_root)},
                observation,
            )
        )
    if isinstance(workdir, dict):
        return _json(_with_observation(workdir, observation))

    timeout = min(_positive_int(args.get("timeout"), _DEFAULT_TIMEOUT_SECONDS), _MAX_TIMEOUT_SECONDS)
    truncate = min(_positive_int(args.get("truncate"), _DEFAULT_TRUNCATE_CHARS), _MAX_TRUNCATE_CHARS)
    allowlist = _allowlist()
    parsed: list[tuple[str, list[str]]] = []
    rejected = []
    for command in commands:
        command_text = str(command or "").strip()
        tokens, reason = parse_probe(command_text, allowlist, workdir)
        if reason is not None:
            rejected.append({"command": command_text, "reason": reason})
            continue
        parsed.append((command_text, tokens))

    results = [_rejected_result(item["command"], item["reason"]) for item in rejected]
    dispatch = _kanban_dag_guard.worker_binding()
    session_id = host_session_id(kwargs)
    batch = None
    behavior = None
    pending = []
    try:
        if "behavior" in args:
            if rejected or not session_id:
                return _json(_with_observation({"error": "Behavior checks need a host session and allowlisted pairs.",
                                                "all_pass": False, "results": results}, observation))
            omh_home, hermes_home = runtime_paths.resolve_homes()
            durable = _kanban_dag_evidence.reading_session_id(hermes_home, session_id)
            batch = behavior_evidence.Batch(
                args["behavior"], [cmd for cmd, _ in parsed], home=omh_home, hermes=hermes_home,
                owner=_kanban_dag_evidence.root_session(durable, hermes_home), workdir=workdir,
                environment=_minimal_child_environment(""), tree=_kanban_dag_evidence.workspace_tree_digest(workdir))
            if batch.phase == "status":
                parsed = []
        for command_text, tokens in parsed:
            targets = []
            if session_id:
                omh_home, hermes_home = runtime_paths.resolve_homes()
                targets = _kanban_dag_evidence.probe_targets(
                    omh_home, hermes_home, session_id, dispatch, tokens, workdir, allowlist)
            before = _kanban_dag_evidence.workspace_tree_digest(workdir) if targets and not batch else ""
            res = _run_command(command_text, _limit_compileall_symlinks(tokens), workdir=workdir,
                               timeout=timeout)
            if batch:
                pending.append(targets)
            elif targets and before:
                _kanban_dag_evidence.record_from_evidence_probe(
                    omh_home, targets, res, before, _kanban_dag_evidence.workspace_tree_digest(workdir))
            results.append(res)
        if batch:
            tree = batch.tree if batch.phase == "status" else _kanban_dag_evidence.workspace_tree_digest(workdir)
            behavior = batch.finish(results, tree)
            for targets, res in zip(pending, results):
                _kanban_dag_evidence.record_from_evidence_probe(
                    omh_home, targets, res, batch.tree, tree, behavior=behavior)
        # A display limit must never remove evidence before receipt classification.
        for res in results:
            output = str(res["output_tail"])
            if res["evidence_type"] == "observed_local_command" and len(output) > truncate:
                res.update(output_tail=output[-truncate:], truncated=True)
    except runtime_paths.RuntimeBindingError:
        return _json(_with_observation({"error": "OMH evidence runtime home binding is unavailable"}, observation))
    except (OSError, TodoStoreError, ValueError, RecursionError, SyntaxError) as exc:
        if "behavior" not in args:
            raise
        reason = str(exc) if type(exc) is ValueError and str(exc).startswith("invalid behavior pair") else (
            "Behavior evidence unavailable. Check the host session, probe pairs, stable workspace and ledger.")
        return _json(_with_observation({"error": reason, "all_pass": False}, observation))

    passed_count = sum(1 for result in results if result.get("passed"))
    payload = {
        "schema_version": SCHEMA_VERSION,
        "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "project_root": str(project_root),
        "workdir": str(workdir),
        "allowlist": list(allowlist),
        "results": results,
        "all_pass": bool(results) and passed_count == len(results),
        "summary": f"{passed_count}/{len(results)} passed",
        "privacy": "command_output_truncated",
        "claim_boundary": (
            "This is explicit local verification evidence only. It is not executor dispatch, "
            "implementation, review, CI, merge, or Hermes runtime-load evidence."
        ),
    }
    if behavior:
        items = behavior["items"]
        # The TUI shows the first three output lines and expands the rest on
        # demand. Batch orders open conditions first. Never copy raw test output.
        labels = {"reproduced_to_fixed": "reproduced → fixed · control passed",
                  "stale": "workspace changed · rerun checks", "missing_before": "missing baseline"}
        lines = [f"{row['id']} · " + labels.get(row["status"], row["status"].replace("_", " ")) for row in items]
        payload.update(behavior=behavior, all_pass=behavior["verified"], output="\n".join(lines),
                       summary=" | ".join(lines))
    return _json(_with_observation(payload, observation))


def _with_observation(payload: dict[str, Any], observation: dict[str, Any] | None) -> dict[str, Any]:
    return attach_public_observation(payload, observation)


def _project_root(args: dict, kwargs: dict) -> Path | dict[str, str]:
    """The requested root, bounded to the host's working directory.

    The model chooses `project_root`, so without this bound an allowlisted
    test runner would execute whatever test code sits in any directory on the
    machine. Both sides are resolved, so a symlink cannot step outside.
    """
    host_cwd = runtime_paths.runtime_cwd()
    value = args.get("project_root") or kwargs.get("project_root") or host_cwd
    if value is None or host_cwd is None:
        raise runtime_paths.RuntimeBindingError("OMH evidence requires a logical project root")
    bound = Path(host_cwd).resolve()
    return _inside(value, bound) or {"error": "project_root must be the host working directory or inside it",
                                     "project_root": str(value), "host_cwd": str(bound)}


def _inside(value: Any, root: Path) -> Path | None:
    """The path it names when that is in `root`. A text with a lone surrogate names none."""
    try:
        path = runtime_paths.expand_input_path(value).resolve()
    except UnicodeError:
        return None
    return path if path.is_relative_to(root) else None


def _workdir(args: dict, project_root: Path) -> Path | dict[str, str]:
    value = str(args.get("workdir") or project_root)
    workdir = _inside(value, project_root)
    if workdir is None:
        return {"error": "workdir must stay within project_root", "workdir": value, "project_root": str(project_root)}
    if not workdir.is_dir():
        return {"error": "workdir must be an existing directory", "workdir": str(workdir)}
    return workdir


def _positive_int(value: Any, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return parsed if parsed > 0 else default


def _allowlist() -> tuple[str, ...]:
    configured = _read_config_allowlist(Path(__file__).resolve().parents[1] / "config.yaml")
    return tuple(configured or _DEFAULT_ALLOWLIST)


def _read_config_allowlist(path: Path) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    values: list[str] = []
    in_evidence = False
    in_allowlist = False
    for raw_line in lines:
        line = raw_line.split("#", 1)[0].rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent == 0:
            in_evidence = stripped == "evidence:"
            in_allowlist = False
            continue
        if in_evidence and indent == 2:
            in_allowlist = stripped == "allowlist_prefixes:"
            continue
        if in_evidence and in_allowlist and indent >= 4 and stripped.startswith("- "):
            values.append(_unquote(stripped[2:].strip()))
    return values


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def _probe_tokens(command: str) -> tuple[list[str], str | None]:
    if not command:
        return [], "empty command"
    if _SHELL_METACHAR_RE.search(command):
        return [], "shell metacharacters are not allowed"
    try:
        tokens = shlex.split(command)
    except ValueError as exc:
        return [], f"parse failed: {exc}"
    return tokens, None


def parse_probe(command: str, allowlist: tuple[str, ...], workdir: Path) -> tuple[list[str], str | None]:
    """Validate on the current tree before execution and receipt matching."""
    tokens, error = _probe_tokens(command)
    return tokens, error or _allowlist_rejection(tokens, allowlist, workdir)


def declaration_rejection(command: str, allowlist: tuple[str, ...], workdir: Path) -> str | None:
    """Preflight only. A DAG may be about to create its test modules."""
    tokens, error = _probe_tokens(command)
    return error or _allowlist_rejection(tokens, allowlist, workdir, planned=True)


def _allowlist_rejection(tokens: list[str], allowlist: tuple[str, ...], workdir: Path,
                         *, planned: bool = False) -> str | None:
    """None when some allowlist entry admits `tokens`, else the reason to refuse."""
    reason = "command not in allowlist"
    for prefix in allowlist:
        prefix_tokens = prefix.split()
        if not prefix_tokens or tokens[: len(prefix_tokens)] != prefix_tokens:
            continue
        refused = _suffix_rejection(prefix_tokens, tokens[len(prefix_tokens):], workdir, planned=planned)
        if refused is None:
            return None
        reason = refused
    return reason


def _suffix_rejection(prefix_tokens: list[str], suffix: list[str], workdir: Path,
                      *, planned: bool = False) -> str | None:
    """Bound the free suffix after a prefix whose program would run it as code
    or open a path it names outside workdir."""
    if _has_pair(prefix_tokens, "-m", "unittest"):
        # An operator entry that already names a test keeps exactly that test.
        selection_allowed = prefix_tokens[-2:] == ["-m", "unittest"]
        index = 0
        while index < len(suffix):
            token = suffix[index]
            if token in _UNITTEST_VALUE_FLAGS and index + 1 < len(suffix):
                index += 2
                continue
            if token not in _UNITTEST_FLAGS:
                # Any other option fails the selection's name grammar.
                refused = _unittest_selection_rejection(token, workdir, planned=planned) if selection_allowed else ""
                if refused is not None:
                    return f"unittest argument not allowed: {token[:80]}" + (f" ({refused})" if refused else "")
            index += 1
    if _has_pair(prefix_tokens, "-m", "compileall"):
        return _grammar_rejection("compileall", _COMPILEALL_GRAMMAR, suffix, workdir)
    for command, grammar in _OMH_GRAMMARS:
        if tuple(prefix_tokens[: len(command)]) == command:
            return _grammar_rejection(" ".join(command), grammar, suffix, workdir)
    if " ".join(prefix_tokens[:2]) == "git diff":
        options_end = False
        for token in suffix:
            if not options_end and token.startswith("-") and token != "-":
                if token == "--":
                    options_end = True
                elif token.split("=", 1)[0] in _GIT_DIFF_REFUSED:
                    return f"git diff option not allowed: {token[:80]}"
                elif not token.startswith("--") and "O" in token:
                    # `-O<file>` reads an order file, also inside a cluster such as `-pO<file>`.
                    return "git diff option not allowed: -O (reads an order file)"
                continue
            refused = _path_rejection("git diff", token, workdir)
            if refused is not None:
                return refused
    return None


def _unittest_selection_rejection(token: str, workdir: Path, *, planned: bool = False) -> str | None:
    """None when `token` selects tests that default discovery from workdir runs.

    Two forms, read the way `python -m unittest` reads them: a relative `.py`
    path (`tests/test_x.py`, which unittest turns into `tests.test_x`), or a
    dotted name (`tests.test_x`, `tests.test_x.Case.test_y`). The leading parts
    must be regular packages inside workdir (a directory with `__init__.py`,
    the only kind discovery descends into) and the module a `test*.py` file
    inside workdir, the discovery pattern; what follows it is checked by
    `_unittest_attribute_rejection`. So the selection runs only code bare
    `-m unittest` from workdir would run anyway: a standard-library name, a
    symlink out of workdir, or a module discovery would not run is refused,
    and so is `discover` in every form.
    """
    if token.lower() == "discover":
        return "discover is not allowed"
    if token.lower().endswith(".py"):
        refused = _path_rejection("unittest", token, workdir)
        if refused is not None:
            return refused
        parts = list(PurePath(token[:-3]).parts)
        if not parts or not all(_UNITTEST_DOTTED_NAME_RE.fullmatch(part) and "." not in part for part in parts):
            return "not a test file path"
    elif _UNITTEST_DOTTED_NAME_RE.fullmatch(token):
        parts = token.split(".")
    else:
        return "not a dotted test name"
    # A standard-library package the interpreter may already hold would be
    # imported in place of the workdir one. (`sys.stdlib_module_names` leaves
    # out CPython's own `test` package, which a workdir `test/` shadows.)
    if parts[0] in sys.stdlib_module_names:
        return "names a standard-library module"
    base = workdir
    for index, part in enumerate(parts):
        package, module = base / part, base / f"{part}.py"
        if package.is_dir() and (package / "__init__.py").is_file():
            found = package
        elif module.is_file():
            found = module
        elif planned:
            # A missing package or module can be created by the producer.
            # Follow every existing link and still require a test*.py selector.
            found = package if (package.is_dir() or any(p.startswith("test") for p in parts[index + 1:])) else module
        else:
            break
        if not all(Path(os.path.realpath(path)).is_relative_to(workdir)
                   for path in (found, found / "__init__.py") if path.exists()):
            return "resolves outside workdir"
        if found is module:
            if not part.startswith("test"):
                return "names no test*.py module inside workdir"
            attributes = parts[index + 1:]
            if planned and token.lower().endswith(".py") and attributes:
                return "not a test file path"
            return _unittest_attribute_rejection(None if planned else module, attributes)
        base = found
    return "names no test*.py module inside workdir"


def _unittest_attribute_rejection(module: Path | None, attributes: list[str]) -> str | None:
    """None when `attributes` name what discovery would run in `module`.

    unittest calls any callable a dotted name reaches that is not a TestCase,
    so `tests.test_x.helper` would run a helper and `tests.test_x.os.<f>` a
    function of a module the test imported. Allowed: nothing, a class defined
    at the top of the test file, or such a class and a `test*` method, which
    is the shape discovery itself runs.
    """
    if not attributes:
        return None
    if module is not None:  # Only preflight may name a class the producer has not written yet.
        try:
            tree = ast.parse(module.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError, ValueError):
            return "test module cannot be read"
        classes = {node.name for node in tree.body if isinstance(node, ast.ClassDef)}
        if attributes[0] not in classes:
            return "names no class defined in the test module"
    if len(attributes) > 2:
        return "names more than a test class and method"
    if len(attributes) == 2 and not attributes[1].startswith("test"):
        return "names a method that is not test*"
    return None


def _grammar_rejection(program: str, grammar: _OptionGrammar, suffix: list[str], workdir: Path) -> str | None:
    """None when every token of `suffix` fits `grammar`, read the way argparse reads it."""
    refused = dict(grammar.refused)
    operand_count = 0
    options_end = False
    index = 0
    while index < len(suffix):
        token = suffix[index]
        index += 1
        if options_end or token == "-" or not token.startswith("-"):
            if not grammar.operands:
                return f"{program} argument not allowed"
            reason = _path_rejection(program, token, workdir)
            if reason is not None:
                return reason
            operand_count += 1
            continue
        if token == "--":
            options_end = True
            continue
        if token.startswith("--"):
            option, equals, inline = token.partition("=")
            pieces = [(option, inline if equals else None)]
        elif "=" in token:
            # argparse drops the `=` from `-e=DIR` and `-fe=DIR` alike; the
            # token is refused rather than mirrored.
            return f"{program} option not allowed: {token[:2]} with '='"
        else:
            pieces = _short_option_cluster(token, grammar.flags)
        for option, inline in pieces:
            if option in refused:
                return f"{program} option not allowed: {option} ({refused[option]})"
            if option in grammar.flags and inline is None:
                continue
            if option not in grammar.values and option not in grammar.paths:
                return f"{program} option not allowed: {option[:80]}"
            value = inline
            if value is None:
                if index == len(suffix):
                    return f"{program} option needs a value: {option}"
                value = suffix[index]
                index += 1
            if option in grammar.paths:
                reason = _path_rejection(program, value, workdir)
                if reason is not None:
                    return reason
    if grammar.operands and not operand_count:
        return f"{program} needs a path inside workdir"
    return None


def _short_option_cluster(token: str, flags: frozenset[str]) -> list[tuple[str, str | None]]:
    """Split `-fqr5` as argparse does: flags chain, the next option takes the rest as its value."""
    pieces: list[tuple[str, str | None]] = []
    rest = token[1:]
    while rest:
        option, rest = "-" + rest[0], rest[1:]
        if option in flags:
            pieces.append((option, None))
            continue
        pieces.append((option, rest or None))
        break
    return pieces


def _path_rejection(program: str, value: str, workdir: Path) -> str | None:
    """Why `value`, read relative to workdir, could name a path outside it.

    The reason never repeats the value or what it resolves to, so a symlink
    that leads out of workdir does not tell the caller where it leads.
    """
    path = PurePath(value)
    if not value:
        return f"{program} path not allowed: empty"
    if path.anchor or value.startswith("~"):
        return f"{program} path not allowed: absolute or home-relative"
    if ".." in path.parts:
        return f"{program} path not allowed: '..' component"
    try:
        resolved = Path(os.path.realpath(workdir / path))
    except (OSError, ValueError):
        return f"{program} path not allowed: cannot be resolved"
    if not resolved.is_relative_to(workdir):
        return f"{program} path not allowed: resolves outside workdir"
    return None


def _limit_compileall_symlinks(tokens: list[str]) -> list[str]:
    """Add `-e .` after `-m compileall`, so a symlink found below a path
    argument that leads out of workdir is skipped instead of compiled. A
    caller's own `-e DIR` comes later on the command line and wins; it is
    bounded to workdir like every path."""
    for index in range(len(tokens) - 1):
        if tokens[index : index + 2] == ["-m", "compileall"]:
            return [*tokens[: index + 2], "-e", ".", *tokens[index + 2 :]]
    return tokens


def _has_pair(tokens: list[str], first: str, second: str) -> bool:
    return any(tokens[index : index + 2] == [first, second] for index in range(len(tokens) - 1))


def _end(proc: subprocess.Popen) -> None:
    """End a command and everything it started, parents first: a parent left alive would start its next child.

    Not by a process group of its own, which would outlive a worker Hermes stops. A child whose parent already ended is not found.
    """
    if proc.poll() is not None:
        return
    family = [proc.pid]
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=5)
        else:
            table = subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True, text=True, timeout=5).stdout.splitlines()
            for parent in family:
                family += [int(pid) for pid, ppid in map(str.split, table) if int(ppid) == parent and int(pid) not in family]
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    proc.kill()
    for pid in family[1:]:
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGKILL)


def _bounded_output(tokens: list[str], workdir: Path, env: dict[str, str], timeout: float,
                    limit: int) -> dict[str, object]:
    """Drain both pipes concurrently under one byte budget and one deadline."""
    if limit < 0:
        raise ValueError("negative output limit")
    deadline = time.monotonic() + timeout
    stdout, stderr = bytearray(), bytearray()
    lock = threading.Lock()
    failure = None
    with subprocess.Popen(tokens, cwd=str(workdir), shell=False, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0, env=env) as proc:
        def drain(stream, buffer):
            nonlocal failure
            try:
                while chunk := stream.read(min(65536, limit + 1)):
                    with lock:
                        if failure:
                            return
                        if len(stdout) + len(stderr) + len(chunk) > limit:
                            failure = "output_limit"
                            _end(proc)
                            return
                        buffer.extend(chunk)
            except (OSError, ValueError):
                with lock:
                    failure = failure or "read_failed"
                _end(proc)

        readers = [threading.Thread(target=drain, args=(pipe, buffer), daemon=True)
                   for pipe, buffer in ((proc.stdout, stdout), (proc.stderr, stderr))]
        try:
            for reader in readers:
                reader.start()
            proc.wait(timeout=max(0, deadline - time.monotonic()))
            for reader in readers:
                reader.join(max(0, deadline - time.monotonic()))
                if reader.is_alive():
                    raise subprocess.TimeoutExpired(tokens, timeout)
        finally:
            _end(proc)
            proc.wait()
    if failure:
        return {"outcome": failure, "exit_code": None, "output": ""}
    return {"outcome": "exited", "exit_code": proc.returncode, "output": os.fsdecode(bytes(stdout)) + os.fsdecode(bytes(stderr))}


def run_verification_command(tokens: list[str], *, workdir: Path, timeout: float,
                             max_output_bytes: int | None = None, settings: dict[str, str] | None = None) -> dict[str, object]:
    """Run one already-approved argv and say what happened, without judging it.

    The runner only: no allowlist, no metacharacter check, no pass/fail
    verdict. Its callers approve a command first -- this tool by the allowlist
    below -- and each needs to tell a command that ran and
    exited non-zero apart from one that never ran, which a bare
    `passed: False` cannot. So the outcome is ``exited`` (with
    ``exit_code``), ``not_found`` or ``timeout``. The DAG workspace reader
    sets a joint stdout and stderr byte cap. Overflow or a pipe error returns
    ``output_limit`` or ``read_failed`` without exposing partial output.

    ``shell=False``, no stdin, the minimal child environment, and a private
    pycache are the same for both callers. A `-m compileall` run also gets
    ``PYTHONSAFEPATH`` (honoured from Python 3.11), so a ``compileall.py`` in
    workdir cannot stand in for the stdlib module; `-m unittest` keeps the
    working directory on ``sys.path`` because it imports test modules by name.
    ``settings`` are added to that environment (`check_command.started`).
    ``stdout`` repeats that part of ``output`` alone, for a caller that parses it.
    """
    try:
        with tempfile.TemporaryDirectory(prefix="omh-evidence-pycache-") as pycache_dir:
            env = {**_minimal_child_environment(pycache_dir), **(settings or {})}
            if _has_pair(tokens, "-m", "compileall"):
                env["PYTHONSAFEPATH"] = "1"
            if max_output_bytes is not None:
                return _bounded_output(tokens, workdir, env, timeout, max_output_bytes)
            # git writes UTF-8 names and the bytes of the files. Korean Windows reads code page 949 by default and lost all of it.
            encoding, errors = ("utf-8", "surrogateescape") if tokens[0] == "git" else (None, None)
            with subprocess.Popen(tokens, cwd=str(workdir), shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, encoding=encoding, errors=errors, env=env) as proc:
                try:
                    stdout, stderr = proc.communicate(timeout=timeout)
                finally:
                    _end(proc)
    except FileNotFoundError:
        return {"outcome": "not_found", "exit_code": None, "output": ""}
    except subprocess.TimeoutExpired:
        return {"outcome": "timeout", "exit_code": None, "output": ""}
    stdout, stderr = stdout or "", stderr or ""  # None on Windows for output that is no text
    # unittest writes progress to stderr. Application stdout must not extend its marker line.
    marker = "\n[unittest stderr]\n" if _has_pair(tokens, "-m", "unittest") and stdout and stderr else ""
    return {"outcome": "exited", "exit_code": proc.returncode, "output": stdout + marker + stderr, "stdout": stdout}


def is_card_copy(path: str) -> bool:
    """Whether git's untracked ``path`` is the checkout Hermes keeps for a worktree card. Only for a checkout git ends it with a slash."""
    return re.fullmatch(r"\.worktrees/[^/]+/", path) is not None


def _run_command(command_text: str, tokens: list[str], *, workdir: Path, timeout: int) -> dict[str, object]:
    try:
        run = run_verification_command(tokens, workdir=workdir, timeout=timeout)
    except OSError:
        return _rejected_result(command_text, "could not launch command")
    except UnicodeDecodeError:
        return _rejected_result(command_text, "could not decode command output")
    if run["outcome"] == "not_found":
        return _rejected_result(command_text, f"command not found: {tokens[0] if tokens else command_text}")
    if run["outcome"] == "timeout":
        return _rejected_result(command_text, f"timeout after {timeout}s")
    output = str(run["output"])
    no_tests_ran = _no_tests_ran(tokens, run["exit_code"], output)
    result = {
        "command": command_text,
        "exit_code": run["exit_code"],
        "output_tail": output,
        "truncated": False,
        "passed": run["exit_code"] == 0 and not no_tests_ran,
        "evidence_type": "observed_local_command",
    }
    if no_tests_ran:
        result["reason"] = "no tests ran"
    return result


def unittest_none_executed(output: str) -> bool:
    """Compare the last unittest run count with skips in its own OK summary."""
    runs = list(_UNITTEST_RAN_RE.finditer(output))
    if not runs:
        return False
    last = runs[-1]
    total = int(last[1])
    summary = re.match(r"\s*OK \(([^)\n]*)\)", output[last.end():])
    skipped = summary and re.search(r"\bskipped=([0-9]{1,12})\b", summary[1])
    if total == 0:
        return True
    if not skipped or int(skipped[1]) < total:
        return False

    # A skipped setUpClass adds a skip without incrementing testsRun.
    # Require positive progress from this run when the counts are ambiguous.
    start = runs[-2].end() if len(runs) > 1 else 0
    progress = output[start:last.start()].rstrip().removesuffix("-" * 70).rstrip()
    markers = progress.rpartition("\n")[2]
    if re.fullmatch(r"[.sx]+", markers):
        return "." not in markers or markers.count("s") != int(skipped[1])

    # Only the trailing verbose result block belongs to this summary.
    passed = False
    skips = 0
    lines = reversed(progress.splitlines())
    for line in lines:
        if line.startswith(("skipped '", 'skipped "')):  # before Python 3.11 a skipped setUpClass is named without its class
            skips += 1
            continue
        result = re.fullmatch(r"(.+) \.\.\. (ok|skipped .*|expected failure)", line)
        if not result:
            break
        # With a docstring, unittest -v prints the test identity one line
        # above the description and outcome. Require that identity in either form.
        identity = r"\S+ \([^)]+\)"
        if not re.fullmatch(identity, result[1]) and not re.fullmatch(identity, next(lines, "")):
            break
        if result[2] == "ok":
            passed = True
        elif result[2].startswith("skipped "):
            skips += 1
    return not passed or skips != int(skipped[1])


def pytest_none_executed(output: str) -> bool:
    """Use the last pytest result line so earlier logged counts cannot mask a skip."""
    # Forced color places SGR codes immediately before digits and markers.
    output = re.sub(r"\x1b\[[0-9;]*m", "", output)
    # Classic progress (also -qq -s) has no suffix. Only treat a standalone
    # marker stream as evidence so an isolated log line cannot decide a run.
    if re.fullmatch(r"[sx]+", output.strip()):
        return True
    lines = reversed(output.splitlines())
    for line in lines:
        # pytest -qq omits the counts. A pass can be on an earlier wrapped
        # row, but a previous completed run cannot supply one.
        final = re.fullmatch(r"([.sx]+)\s+\[ *(?:100%|([0-9]+)/\2)\]", line.strip())
        if final:
            if "." in final[1]:
                return False
            for earlier in lines:
                if final[2]:
                    row = re.fullmatch(r"([.sx]+)\s+\[ *([0-9]+)/([0-9]+)\]", earlier.strip())
                    if not row or row[3] != final[2] or row[2] == row[3]:
                        break
                else:
                    row = re.fullmatch(r"([.sx]+)\s+\[ *[0-9]{1,2}%\]", earlier.strip())
                    if not row:
                        break
                if "." in row[1]:
                    return False
            return True
        if re.search(r"\b[1-9]\d*\s+passed\b", line, re.IGNORECASE):
            return False
        if re.search(r"\b(?:no tests ran|0 passed|collected 0 items|\d+\s+(?:skipped|deselected|xfailed))\b",
                     line, re.IGNORECASE):
            return True
    return False


def _no_tests_ran(tokens: list[str], exit_code: object, output: str) -> bool:
    """True when a test runner exited without running a test, which proves nothing.

    Python before 3.12 prints `Ran 0 tests` and exits 0 when unittest finds no
    test; 3.12+ and pytest exit 5 instead. Read from the whole output, before
    truncation, and from the runner's own (last) summary line.
    """
    if _has_pair(tokens, "-m", "unittest"):
        if exit_code == _NO_TESTS_RAN_EXIT_CODE:
            return True
        return exit_code == 0 and unittest_none_executed(output)
    if _has_pair(tokens, "-m", "pytest") or (tokens[:1] == ["pytest"]):
        return exit_code == _NO_TESTS_RAN_EXIT_CODE or (exit_code == 0 and pytest_none_executed(output))
    return False


def _minimal_child_environment(pycache_dir: str) -> dict[str, str]:
    """Return only non-secret process basics for allowlisted evidence probes."""

    return {
        "HOME": str(Path.home()),
        "OMH_HOME": str(runtime_paths.default_omh_home()),
        "HERMES_HOME": str(runtime_paths.default_hermes_home()),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "LC_ALL": os.environ.get("LC_ALL", os.environ.get("LANG", "C.UTF-8")),
        "PATH": os.environ.get("PATH", os.defpath),
        "PYTHONNOUSERSITE": "1",
        "PYTHONPYCACHEPREFIX": pycache_dir,
        "TMPDIR": os.environ.get("TMPDIR", tempfile.gettempdir()),
        # Windows: without these `import asyncio` fails, node does not start, and the home and temp folders are not found.
        # Without SYSTEMDRIVE a program can leave a folder named `%SystemDrive%` in the project.
        **{name: os.environ[name] for name in ("SYSTEMDRIVE", "SYSTEMROOT", "TEMP", "USERPROFILE") if name in os.environ},
    }


def _rejected_result(command: str, reason: str) -> dict[str, object]:
    return {
        "command": command,
        "exit_code": -1,
        "output_tail": reason,
        "truncated": False,
        "passed": False,
        "evidence_type": "rejected",
    }


def _json(payload: dict[str, object]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8", "replace").decode("utf-8")


# Bound at module scope, after this module's own definitions: `kanban_dag_evidence`
# imports `run_verification_command` from here, so the cycle finds every name it
# needs. Read at call time, so Hermes evicting the bundle from sys.modules (#1979)
# leaves the handler working.
from .. import kanban_dag_evidence as _kanban_dag_evidence  # noqa: E402
from .. import kanban_dag_guard as _kanban_dag_guard  # noqa: E402
