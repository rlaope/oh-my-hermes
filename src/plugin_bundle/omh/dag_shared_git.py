"""Refuse whole-tree, index, or stash git commands from a dag-ulw child while another writer is active.

Parallel dag-ulw nodes share one checkout, including its git index and stash.
`dag_scope_guard` blocks structured `write_file`/`patch` calls outside a node's
declared scope; this module adds the matching `terminal` guard for git commands
that can discard (`git stash`, `git reset --hard`, `git clean -f`, broad
`git checkout`/`restore`/`switch`), rewrite (`git merge`, `rebase`, `pull`,
`cherry-pick`, `revert`, `am`, `apply`, `read-tree`, `checkout-index`) or commit
(`git add -A`/`.`, `git commit -a`, or a plain `git commit` while out-of-scope
paths are staged) a sibling writing node's work (#4097).

The guard is active only for a bound child session while at least one other
non-`read_only`, non-`fanout` node in the same DAG run has an open attempt.
With no other writing node out, or for the parent's own session or an unbound
session, nothing is blocked here, except for a `read_only` node: it stays held
when it is the only one out, because uncommitted work of finished nodes is still
there to lose. Read-only git commands (`status`, `diff`,
`log`, `stash list`, `stash show`, `apply --check`, `fetch`) and path-limited
staging/commits within the node's own write scope continue to pass, as do
`add -A`/`-u`, `clean -f` and `reset` when every path they name is inside that
scope. A node without a write scope may name any path that neither lies in a
sibling's scope nor contains one. In a linked worktree of the repository every
node's scope also counts from that worktree's root, as it does for a file write
(#4120).

A heredoc body is data, not commands, unless the command also runs a shell,
`eval`, `source` or an expansion that could execute it. A script, an alias,
`xargs` input and a command held in a variable are not read.
"""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, Final

from . import dag_run
from .dag_workspace import _comparable, _covered, _inside, staged_paths

_MAX_SHELL_DEPTH: Final = 3
_SEPARATORS: Final = frozenset({"&&", "||", "|", "|&", ";", ";;", ";&", ";;&", "&", "(", ")", "\n"})
_REDIRECT: Final = re.compile(r"^&?[<>]+[&|]?$")
_OPERATOR_RUN: Final = re.compile(r"^[();<>|&\n]+$")
_OPERATOR: Final = re.compile(r"&?[<>]+[&|]?|&&|\|\||\|&|;;&|;;|;&|[;&|()\n]")
_ASSIGNMENT: Final = re.compile(r"^([A-Za-z_][A-Za-z_0-9]*)\+?=(.*)$")
_WINDOWS_EXE: Final = re.compile(r"\.(?:exe|cmd|bat|com)$", re.IGNORECASE)
_SHELLS: Final = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
_KEYWORDS: Final = frozenset({"if", "then", "elif", "else", "while", "until", "do", "!", "{"})
# The words that open a group of commands, and the one that closes each.
_GROUPS: Final[Mapping[str, str]] = {
    "{": "}", "if": "fi", "while": "done", "until": "done", "for": "done", "select": "done", "case": "esac",
}
# A shell's long options whose value is the next word; bash also takes its own with one dash.
_SHELL_LONG_VALUE_OPTION: Final = re.compile(r"--?(?:rcfile|init-file)|--emulate")
# What may follow a bundled `o`/`O` as its value: one word, never an option or the command string.
_SHELL_OPTION_NAME: Final = re.compile(r"[^-+\s]\S*")
# Any of these in a command may run a heredoc's body, also behind a wrapper this module does not know.
_BODY_RUNNERS: Final = _SHELLS | {"ash", "csh", "fish", "su", "sudo", "tcsh"}
# The next piece of shell text outside and inside double quotes, as far as finding a heredoc needs it.
_BARE_PIECE: Final = re.compile(
    r"""\\.|'[^']*'|"|\$?\(|\)|<<<|<<(?P<tabs>-?)[ \t]*(?P<word>(?:'[^'\n]*'|"[^"\n]*"|\\.|[^\s'"\\;&|()<>])+)"""
    r"""|(?P<comment>(?<![^\s;&|()])\#[^\n]*)|.""",
    re.DOTALL,
)
_QUOTED_PIECE: Final = re.compile(r"\\.|\$\(|.", re.DOTALL)

_WRAPPERS: Final[Mapping[str, frozenset[str]]] = {
    "env": frozenset({"-u", "--unset", "-C", "--chdir", "-a", "--argv0"}),
    "command": frozenset(),
    "builtin": frozenset(),
    "exec": frozenset({"-a"}),
    "nohup": frozenset(),
    "time": frozenset({"-f", "--format", "-o", "--output"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "timeout": frozenset({"-s", "--signal", "-k", "--kill-after"}),
    "sudo": frozenset({
        "-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt",
        "-C", "--close-from", "-D", "--chdir", "-U", "--other-user", "-r", "--role", "-t", "--type",
    }),
    "stdbuf": frozenset({"-i", "-o", "-e"}),
}
_WRAPPER_POSITIONALS: Final[Mapping[str, int]] = {"timeout": 1}

_GIT_GLOBAL_VALUE: Final = frozenset({
    "-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env", "--list-cmds",
})
_GIT_READ_ONLY: Final = frozenset({
    "annotate", "blame", "cat-file", "check-attr", "check-ignore", "check-mailmap", "check-ref-format",
    "cherry", "count-objects", "describe", "diff", "diff-files", "diff-index", "diff-tree",
    "for-each-ref", "grep", "help", "log", "ls-files", "ls-remote", "ls-tree", "merge-base",
    "name-rev", "range-diff", "reflog", "rev-list", "rev-parse", "shortlog", "show", "show-branch",
    "show-ref", "status", "symbolic-ref", "var", "verify-commit", "verify-pack", "verify-tag",
    "version", "whatchanged",
})
_STASH_READ_ONLY: Final = frozenset({"list", "show"})
_STASH_VALUE_FLAGS: Final = frozenset({"-m", "--message", "--pathspec-from-file"})

_CLEAN_VALUE_FLAGS: Final = frozenset({"-e", "--exclude"})
_ADD_VALUE_FLAGS: Final = frozenset({"--chmod", "--pathspec-from-file"})
_COMMIT_VALUE_FLAGS: Final = frozenset({
    "-m", "--message", "-F", "--file", "-C", "--reuse-message", "-c", "--reedit-message",
    "--fixup", "--squash", "--author", "--date", "-t", "--template", "--cleanup",
    "--pathspec-from-file", "--trailer",
})
# Git PARSE_OPT_OPTARG commit flags accept only an attached value (`-S<keyid>`,
# `--gpg-sign=<keyid>`, `-u<mode>`, `--untracked-files=<mode>`), never the next token.
_COMMIT_OPTIONAL_VALUE_FLAGS: Final = frozenset({
    "-u", "--untracked-files", "-S", "--gpg-sign",
})
_CHECKOUT_VALUE_FLAGS: Final = frozenset({
    "-b", "-B", "--orphan", "--conflict", "--pathspec-from-file", "-U", "--unified",
    "--inter-hunk-context",
})
_RESTORE_VALUE_FLAGS: Final = frozenset({
    "-s", "--source", "--conflict", "--pathspec-from-file",
})
_RESET_VALUE_FLAGS: Final = frozenset({"--pathspec-from-file"})
_RM_VALUE_FLAGS: Final = frozenset({"--pathspec-from-file"})
_HELP_FLAGS: Final = frozenset({"-h", "--help"})
# These follow a commit, tree, mailbox or patch, not the paths a node may touch, so nothing confines them to a scope.
# Each maps to the options that make it only report, the options that change nothing about that, and those of the latter
# that take a value. Any other option may write or take the next word: `--apply`, `--build-fake-ancestor`, a negation
# (`--no-check`), an abbreviation (`--app`), `--index` and `-3` (beside `--check` they put a deleted file back).
_GIT_WHOLE_TREE: Final[Mapping[str, tuple[tuple[str, ...], frozenset[str], frozenset[str]]]] = {
    "am": (("--show-current-patch",), frozenset(), frozenset()),
    "apply": (
        ("--check", "--stat", "--numstat", "--summary"),
        frozenset({
            "-N", "--intent-to-add", "-R", "--reverse", "--reject", "--recount", "--unidiff-zero", "--allow-empty",
            "--ignore-whitespace", "--ignore-space-change", "-z", "-q", "--quiet", "-v", "--verbose",
        }),
        frozenset({"-p", "-C", "--directory", "--exclude", "--include", "--whitespace"}),
    ),
    "checkout-index": ((), frozenset(), frozenset()),
    "cherry-pick": ((), frozenset(), frozenset()),
    "merge": ((), frozenset(), frozenset()),
    # Not even `--dry-run`: where `pull.rebase` is set it refreshes the shared index. `git fetch` passes.
    "pull": ((), frozenset(), frozenset()),
    "read-tree": (("--dry-run", "-n"), frozenset({"-m", "-u", "-i", "-v", "--reset"}), frozenset()),
    "rebase": ((), frozenset(), frozenset()),
    "revert": ((), frozenset(), frozenset()),
}

_DYNAMIC_OR_BROAD: Final = ("$", "`")
_GLOB_CHARS: Final = frozenset("*?[")
_WHOLE_DOT_SPECS: Final = frozenset({".", "./", ".\\", "/", "\\"})


def active_writing_siblings(record: Mapping[str, Any], node: Mapping[str, Any]) -> list[str]:
    """Other nodes in this run that can write to the shared checkout and have an open attempt."""
    if record.get("cancelled_at") is not None:
        return []
    states = dag_run.derive(record, (), 0.0) if record.get("repairs") else {}
    node_id = str(node.get("id", ""))
    siblings: list[str] = []
    for other in record.get("nodes") or []:
        other_id = str(other.get("id", ""))
        if other_id == node_id or other.get("read_only") is True:
            continue
        attempts = other.get("attempts") or []
        if not attempts:
            continue
        latest = attempts[-1]
        if latest.get("lane") == "fanout":
            continue
        if latest.get("lane") == "parent" and states and states.get(other_id, {}).get("state") == "superseded":
            continue
        if dag_run.attempt_open(latest):
            siblings.append(other_id)
    return siblings


def shared_git_directive(
    *,
    command: str,
    cwd: str,
    workdir: str,
    record: Mapping[str, Any],
    node: Mapping[str, Any],
    active_siblings: Iterable[str],
    worktree_root: Callable[[str, str, str], str | None],
    run_command: Callable[..., Mapping[str, object]] | None = None,
) -> dict[str, str] | None:
    """Return a `block` directive when ``command`` risks a sibling writer's checkout state, else None."""
    if not command or "git" not in command.lower():
        return None
    siblings = [str(s) for s in active_siblings if str(s)]
    read_only = node.get("read_only") is True
    if not siblings and not read_only:
        return None
    pinned = record.get("workspace_root")
    base_raw = pinned if isinstance(pinned, str) and pinned else cwd
    base = _comparable(base_raw)
    start_cwd = os.path.join(cwd, os.path.expanduser(workdir)) if workdir else cwd
    own_scope = [str(entry) for entry in node.get("write_scope") or []]
    sibling_scopes = [
        str(entry)
        for other in record.get("nodes") or []
        if str(other.get("id", "")) in set(siblings)
        for entry in other.get("write_scope") or []
    ]
    remote_backend = bool(record.get("backend"))

    def scopes_at(folder: str) -> list[list[str]]:
        """The node's own scope and its siblings', for git run in ``folder``."""
        root = worktree_root(os.path.join(os.path.realpath(folder), ".git"), os.path.realpath(base_raw), base)
        return [scope + [os.path.join(root, entry) for entry in scope] if root else scope
                for scope in (own_scope, sibling_scopes)]

    reason = _inspect_command(
        command,
        start_cwd=start_cwd,
        base=base,
        scopes_at=scopes_at,
        read_only=read_only,
        remote_backend=remote_backend,
        run_command=run_command,
        depth=0,
    )
    if reason is None:
        return None
    return {
        "action": "block",
        "message": _refusal_message(
            reason=reason,
            run=str(record.get("run", "")),
            node=node,
            siblings=siblings,
            own_scope=own_scope,
            read_only=read_only,
        ),
    }


_WIN_DRIVE_BACKSLASH: Final = re.compile(r"[A-Za-z]:\\")
_SHELL_ESCAPE_TARGETS: Final = frozenset({' ', '\t', '"', "'", ';', '&', '|', '<', '>', '(', ')', '\n', '\r'})


def _preserve_windows_backslashes(command: str, *, force: bool = False) -> str:
    """Double path backslashes before POSIX ``shlex`` so Windows paths (e.g. ``C:\\Users\\...``) survive intact."""
    if not force and not _WIN_DRIVE_BACKSLASH.search(command):
        return command
    out: list[str] = []
    in_single = False
    in_double = False
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if ch == "'" and not in_double:
            in_single = not in_single
            out.append(ch)
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            out.append(ch)
            i += 1
            continue
        if ch == "\\" and not in_single:
            if i + 1 < n and command[i + 1] in _SHELL_ESCAPE_TARGETS:
                # Preserve real quote/operator escapes (`\"`, `\ `).
                out.append(ch)
                out.append(command[i + 1])
                i += 2
                continue
            out.append("\\\\")
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _tokenize(command: str, *, windows_paths: bool | None = None, keep_bodies: bool = False) -> list[str]:
    joined = command.replace("\\\r\n", "").replace("\\\n", "")
    # shlex eats the command-separating newline after a comment, even with
    # newline punctuation enabled. Strip only real shell comments ourselves.
    if "#" in joined or "<<" in joined:
        joined = _shell_text(joined, keep_bodies=keep_bodies)
    use_win = (os.name == "nt") if windows_paths is None else windows_paths
    prepared = _preserve_windows_backslashes(joined, force=use_win)
    lexer = shlex.shlex(prepared, posix=True, punctuation_chars=";&|()\n<>")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:
        return []


def _shell_text(command: str, *, keep_bodies: bool) -> str:
    """Retain command boundaries and unquoted heredoc expansions, skipping literal data."""
    out: list[str] = []
    still_open: list[str] = []  # `"` and `(`, innermost last
    pending: list[re.Match[str]] = []
    index = 0
    while index < len(command):
        quoted = still_open[-1:] == ['"']
        match = (_QUOTED_PIECE if quoted else _BARE_PIECE).match(command, index)
        assert match is not None
        piece = match[0]
        index = match.end()
        if not quoted and match["comment"]:
            continue
        out.append(piece)
        if piece == '"' and quoted or piece == ")" and still_open and not quoted:
            still_open.pop()
        elif piece in ('"', "$(") or piece == "(" and not quoted:
            still_open.append(piece[-1])
        elif not quoted and not keep_bodies and match["word"]:
            pending.append(match)
        elif piece == "\n" and not quoted:
            for opener in pending:
                delimiter = re.sub(r"['\"\\]", "", opener["word"])
                tabs = r"\t*" if opener["tabs"] else ""
                end = re.compile(rf"^{tabs}{re.escape(delimiter)}$", re.MULTILINE).search(command, index)
                if end is None:
                    return _shell_text(command, keep_bodies=True)  # Unterminated: judge every line.
                if delimiter == opener["word"]:
                    body = command[index:end.start()]
                    run = re.search(r"\$\(.*\)", body, re.DOTALL)
                    if run:
                        out.append(f": {run[0]}\n")
                    for backtick in re.findall(r"`([^`]*)`", body):
                        out.append(f": $({backtick})\n")
                index = end.end() + 1
            pending = []
    return "".join(out)


def _may_run_heredoc(tokens: list[str]) -> bool:
    for _control, words in _split_segments(tokens):
        head = _unwrap_segment(words)[1][:1]
        if any(_basename(word) in _BODY_RUNNERS for word in words) or any(
                word in ("eval", "source", ".") or word.startswith(_DYNAMIC_OR_BROAD) for word in head):
            return True
    return False


def _split_segments(tokens: list[str]) -> list[tuple[str, list[str]]]:
    """Return the commands as ``("", words)`` and the operators between them as ``(operator, [])``, without redirections."""
    items: list[tuple[str, list[str]]] = []
    current: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if token in _SEPARATORS or (_OPERATOR_RUN.match(token) and not _REDIRECT.match(token)):
            if current:
                items.append(("", current))
                current = []
            ops = _OPERATOR.findall(token)
            for operator in ops:
                # A pipeline or list goes on over the line breaks after its operator.
                goes_on = operator == "\n" and items and items[-1][0] in ("|", "|&", "&&", "||")
                if not goes_on and not _REDIRECT.match(operator):
                    items.append((operator, []))
            if ops and _REDIRECT.match(ops[-1]):
                index += 1
            continue
        if _REDIRECT.match(token):
            if current and current[-1].isdigit():
                current.pop()
            index += 1
            continue
        current.append(token)
    if current:
        items.append(("", current))
    return items


def _basename(token: str) -> str:
    name = token.replace("\\", "/").rsplit("/", 1)[-1]
    return _WINDOWS_EXE.sub("", name).lower()


def _unwrap_segment(words: list[str]) -> tuple[dict[str, str], list[str]]:
    """Strip leading shell keywords, env assignments and transparent command wrappers."""
    env_vars: dict[str, str] = {}
    index = 0
    while index < len(words):
        if words[index] in _KEYWORDS:
            index += 1
            continue
        match = _ASSIGNMENT.match(words[index])
        if match:
            env_vars[match.group(1)] = match.group(2)
            index += 1
            continue
        name = _basename(words[index])
        if name not in _WRAPPERS:
            return env_vars, words[index:]
        value_opts = _WRAPPERS[name]
        index += 1
        positionals_needed = _WRAPPER_POSITIONALS.get(name, 0)
        while index < len(words):
            token = words[index]
            if token == "--":
                index += 1
                break
            if name == "env" and _ASSIGNMENT.match(token):
                m = _ASSIGNMENT.match(token)
                assert m is not None
                env_vars[m.group(1)] = m.group(2)
                index += 1
                continue
            if token.startswith("-") and token != "-":
                flag, has_eq, _val = token.partition("=")
                index += 1
                if flag in value_opts and not has_eq and index < len(words):
                    index += 1
                continue
            if positionals_needed > 0:
                positionals_needed -= 1
                index += 1
                continue
            break
    return env_vars, []


def _cd_step(current_cwd: str, args: list[str], previous_cwd: str | None = None) -> tuple[str, str | None]:
    """The ``(cwd, previous_cwd)`` after ``cd <args>``; keeps ``previous_cwd`` when the target is empty or dynamic."""
    target = "~"  # A bare `cd` goes home.
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--":
            index += 1
            if index < len(args):
                target = args[index]
            break
        if token.startswith("-") and token != "-":
            index += 1
            continue
        target = token
        break
    if target == "-":
        return (previous_cwd, current_cwd) if previous_cwd else (current_cwd, None)
    if not target or any(ch in target for ch in _DYNAMIC_OR_BROAD):
        return current_cwd, previous_cwd
    return os.path.normpath(os.path.join(current_cwd, os.path.expanduser(target))), current_cwd


def _apply_cd(current_cwd: str, args: list[str], previous_cwd: str | None = None) -> str:
    """The folder after ``cd <args>``; ``current_cwd`` when the target cannot be told."""
    return _cd_step(current_cwd, args, previous_cwd)[0]


class _Folders:
    """The folder each command of one shell line runs in, and the one before it (for ``cd -``).

    A subshell keeps its ``cd`` to itself: ``( )``, and every part of a pipeline,
    also when that part is a whole ``{ }``, ``if``, loop or ``case``. Only zsh and
    ksh run the last part in the shell itself.
    """

    def __init__(self, cwd: str, previous: str | None, shell: str) -> None:
        self.now = (cwd, previous)
        self._runs_last_part = shell in ("zsh", "ksh")
        self._part = self.now  # where the current part of a pipeline started
        self._piped = False
        # The closing word of each open group, and what was so when it opened.
        self._open: list[tuple[str, tuple[str, str | None], tuple[str, str | None], bool]] = []

    def cd(self, args: list[str]) -> None:
        cwd, previous = self.now
        self.now = _cd_step(cwd, args, previous)

    def operator(self, operator: str) -> None:
        if operator == "(":
            self._enter(")")
        elif operator == ")":
            closer = self._open[-1][0] if self._open else ""
            if closer == ")":
                self.now = self._open[-1][1]
                self._leave(")")
            elif closer == "esac":  # It ends a pattern, and the `|` in `a|b)` made no pipeline.
                self._part, self._piped = self.now, False
        else:
            piped = operator in ("|", "|&")
            if piped or (self._piped and not self._runs_last_part):
                self.now = self._part
            self._part, self._piped = self.now, piped

    def keywords(self, words: list[str]) -> None:
        """Follow the words before a command that open or close a group."""
        for word in words:
            if word in _GROUPS:
                self._enter(_GROUPS[word])
            elif word in _GROUPS.values():
                self._leave(word)
            elif word not in _KEYWORDS and word != "time":
                return

    def _enter(self, closer: str) -> None:
        self._open.append((closer, self.now, self._part, self._piped))
        self._part, self._piped = self.now, False

    def _leave(self, closer: str) -> None:
        for depth in reversed(range(len(self._open))):
            if self._open[depth][0] == closer:
                _closer, _now, self._part, self._piped = self._open[depth]
                del self._open[depth:]
                return


def _nested_shell_command(args: list[str], shell: str = "sh") -> str | None:
    """The command string of ``<shell> -c '<string>'``, or None when it takes no ``-c``.

    It is the first word after all options, not the one after ``-c``
    (``bash -c -e '<string>'``). In zsh and ksh the rest of a bundle after ``o``
    is an option name, and only a last ``o`` takes the next word. Elsewhere each
    ``o``/``O`` takes one (``-euo pipefail``); `sh` may be any of them, so a
    word that cannot be an option name is not skipped there.
    """
    has_command = False
    index = 0
    while index < len(args) and args[index][:1] in ("-", "+"):
        token = args[index]
        index += 1
        if token in ("-", "--"):
            break
        if _SHELL_LONG_VALUE_OPTION.fullmatch(token):
            index += 1
            continue
        if token.startswith("--"):
            has_command = has_command or token == "--command"
            continue
        values = token.count("o") + token.count("O")
        if shell in ("zsh", "ksh"):
            token, takes_name, name = token.partition("o")
            values = 1 if takes_name and not name else 0
        has_command = has_command or "c" in token
        for _ in range(values):
            if index < len(args) and _SHELL_OPTION_NAME.fullmatch(args[index]):
                index += 1
    return args[index] if has_command and index < len(args) else None


def _inspect_command(
    command: str,
    *,
    start_cwd: str,
    base: str,
    scopes_at: Callable[[str], list[list[str]]],
    read_only: bool,
    remote_backend: bool,
    run_command: Callable[..., Mapping[str, object]] | None,
    depth: int,
    previous_cwd: str | None = None,
    shell: str = "bash",
) -> str | None:
    if depth > _MAX_SHELL_DEPTH or "git" not in command.lower():
        return None
    tokens = _tokenize(command)
    if "<<" in command and _may_run_heredoc(tokens):
        tokens = _tokenize(command, keep_bodies=True)
        if not tokens:
            return "cannot confine a shell-executed heredoc with ambiguous quoting to your scope"
    if not tokens:
        return None
    folders = _Folders(start_cwd, previous_cwd, shell)
    for control, words in _split_segments(tokens):
        if control:
            folders.operator(control)
            continue
        folders.keywords(words)
        segment_cwd, previous_cwd = folders.now
        env_vars, cmd_words = _unwrap_segment(words)
        if not cmd_words:
            continue
        exe = _basename(cmd_words[0])
        if exe == "cd":
            folders.cd(cmd_words[1:])
            continue
        if exe in _SHELLS or exe == "eval":
            nested = " ".join(cmd_words[1:]) if exe == "eval" else _nested_shell_command(cmd_words[1:], exe)
            if nested:
                reason = _inspect_command(
                    nested,
                    start_cwd=segment_cwd,
                    base=base,
                    scopes_at=scopes_at,
                    read_only=read_only,
                    remote_backend=remote_backend,
                    run_command=run_command,
                    depth=depth + 1,
                    previous_cwd=previous_cwd,
                    shell=shell if exe == "eval" else exe,
                )
                if reason is not None:
                    return reason
            continue
        if exe == "git":
            reason = _inspect_git(
                cmd_words[1:],
                env_vars=env_vars,
                segment_cwd=segment_cwd,
                base=base,
                scopes_at=scopes_at,
                read_only=read_only,
                remote_backend=remote_backend,
                run_command=run_command,
            )
            if reason is not None:
                return reason
    return None


def _parse_git_global(args: list[str], env_vars: Mapping[str, str], segment_cwd: str) -> tuple[str, list[str], str, list[str]]:
    """Consume git global options; return ``(effective_cwd, target_dirs, subcmd, subcmd_args)``."""
    effective_cwd = segment_cwd
    targets: list[str] = []
    if env_vars.get("GIT_WORK_TREE"):
        targets.append(os.path.join(effective_cwd, os.path.expanduser(env_vars["GIT_WORK_TREE"])))
    if env_vars.get("GIT_DIR"):
        targets.append(os.path.join(effective_cwd, os.path.expanduser(env_vars["GIT_DIR"])))
    index = 0
    while index < len(args):
        token = args[index]
        if token in ("-h", "--help", "-v", "--version"):
            return effective_cwd, targets, "help", []
        if not token.startswith("-") or token == "-":
            return effective_cwd, targets, token.lower(), args[index + 1:]
        if token == "--":
            index += 1
            if index < len(args):
                return effective_cwd, targets, args[index].lower(), args[index + 1:]
            return effective_cwd, targets, "", []
        flag, has_eq, attached = token.partition("=")
        if flag in _GIT_GLOBAL_VALUE:
            if has_eq:
                value = attached
                index += 1
            elif index + 1 < len(args):
                value = args[index + 1]
                index += 2
            else:
                return effective_cwd, targets, "", []
            if flag == "-C":
                effective_cwd = os.path.normpath(os.path.join(effective_cwd, os.path.expanduser(value)))
            elif flag in ("--work-tree", "--git-dir"):
                targets.append(os.path.join(effective_cwd, os.path.expanduser(value)))
            continue
        # Attached short global options `-C<dir>` / `-c<k=v>` without space.
        if token.startswith("-C") and len(token) > 2:
            value = token[2:]
            effective_cwd = os.path.normpath(os.path.join(effective_cwd, os.path.expanduser(value)))
            index += 1
            continue
        if token.startswith("-c") and len(token) > 2:
            index += 1
            continue
        index += 1
    return effective_cwd, targets, "", []


def _touches_workspace(effective_cwd: str, extra_targets: Iterable[str], base: str) -> bool:
    candidates = [effective_cwd, *extra_targets]
    for raw in candidates:
        if any(ch in raw for ch in _DYNAMIC_OR_BROAD):
            return True
        resolved = _comparable(raw)
        if _inside(resolved, base) or _inside(base, resolved):
            return True
    return False


def _parse_subcmd_args(
    args: list[str],
    *,
    valued: frozenset[str] = frozenset(),
    optional_valued: frozenset[str] = frozenset(),
) -> tuple[set[str], list[str], list[str], bool]:
    """Parse git subcommand options, separating operands before and after ``--``."""
    flags: set[str] = set()
    before_dd: list[str] = []
    after_dd: list[str] = []
    saw_dd = False
    index = 0
    while index < len(args):
        token = args[index]
        index += 1
        if token == "--":
            saw_dd = True
            after_dd.extend(args[index:])
            break
        if token.startswith("--") and len(token) > 2:
            flag, has_eq, _ = token.partition("=")
            flags.add(flag)
            if flag in valued and not has_eq and index < len(args):
                index += 1
            continue
        if token.startswith("-") and len(token) > 1:
            for pos, ch in enumerate(token[1:], 1):
                short = "-" + ch
                flags.add(short)
                if short in valued:
                    if pos == len(token) - 1 and index < len(args):
                        index += 1
                    break
                if short in optional_valued:
                    break
            continue
        before_dd.append(token)
    return flags, before_dd, after_dd, saw_dd


def _meets_scope(spec: str, *, effective_cwd: str, scopes: list[str], base: str) -> bool:
    """True when ``spec`` and an entry of ``scopes`` share a file: either one may lie inside the other."""
    path = os.path.join(effective_cwd, os.path.expanduser(spec))
    target = _comparable(path)
    if _covered(target, scopes, base):
        return True
    may_be_folder = os.path.isdir(path)
    if not os.path.lexists(path):
        # A deleted folder is still in the index. On a remote backend this disk knows no path at all;
        # there a suffix tells a file, as in `dag_core`'s overlap check.
        may_be_folder = os.path.isdir(effective_cwd) or not os.path.splitext(path)[1]
    for entry in scopes:
        literal, *wildcard = re.split(r"[*?]", entry, maxsplit=1)
        root = _comparable(os.path.join(base, os.path.expanduser(os.path.dirname(literal) if wildcard else entry)))
        # A glob entry's `*` crosses `/`, so it may match below any folder under its literal part.
        if _inside(root, target) or (wildcard and _inside(target, root) and may_be_folder):
            return True
    return False


def _pathspec_allowed(
    spec: str,
    *,
    effective_cwd: str,
    base: str,
    own_scope: list[str],
    sibling_scopes: list[str],
    read_only: bool,
) -> bool:
    """True when ``spec`` stays inside the node's own write scope or, without one, clear of every sibling's."""
    if read_only or not spec:
        return False
    stripped = spec.strip()
    if stripped in _WHOLE_DOT_SPECS or stripped.startswith(":"):
        return False
    if any(ch in stripped for ch in _DYNAMIC_OR_BROAD):
        return False
    if any(ch in stripped for ch in _GLOB_CHARS):
        # Allow a wildcard only when its static parent prefix is already inside a scoped directory.
        static_prefix = os.path.dirname(re.split(r"[*?\[]", stripped, maxsplit=1)[0])
        if not static_prefix:
            return False
        prefix_target = _comparable(os.path.join(effective_cwd, os.path.expanduser(static_prefix)))
        if not _inside(prefix_target, base) or prefix_target == base:
            return False
        if own_scope:
            return _covered(prefix_target, own_scope, base)
        return not _meets_scope(static_prefix, effective_cwd=effective_cwd, scopes=sibling_scopes, base=base)
    target = _comparable(os.path.join(effective_cwd, os.path.expanduser(stripped)))
    if not _inside(target, base):
        # Relative `..` escaping above workspace root is unsafe in git commands on this repo.
        return False
    if target == base:
        return False
    if own_scope:
        return _covered(target, own_scope, base)
    return not _meets_scope(stripped, effective_cwd=effective_cwd, scopes=sibling_scopes, base=base)


def _implicit_pathspecs(operands: list[str], effective_cwd: str) -> list[str]:
    """Without `--`, do not silently discard a possible path as a revision."""
    if not operands:
        return []
    if not os.path.lexists(os.path.join(effective_cwd, operands[0])):
        # A lone name can move HEAD. In a list, a missing file may still
        # be tracked. Require `--` for ambiguous branch names.
        if len(operands) == 1:
            return []
        if re.fullmatch(r"HEAD(?:[~^][0-9]*)*", operands[0]):
            return operands[1:]
    return operands


def _staged_outside_scope(
    *,
    effective_cwd: str,
    base: str,
    own_scope: list[str],
    sibling_scopes: list[str],
    read_only: bool,
    remote_backend: bool,
    run_command: Callable[..., Mapping[str, object]] | None,
) -> list[str]:
    if remote_backend or run_command is None:
        return []
    probe_dir = Path(effective_cwd)
    if not probe_dir.is_dir():
        probe_dir = Path(base)
    staged = staged_paths(probe_dir, run_command)
    if not staged:
        return []
    outside: list[str] = []
    for abs_path in staged:
        target = _comparable(abs_path)
        if not _inside(target, base):
            continue
        if read_only:
            outside.append(os.path.relpath(target, base).replace(os.sep, "/"))
            continue
        if own_scope:
            if not _covered(target, own_scope, base):
                outside.append(os.path.relpath(target, base).replace(os.sep, "/"))
        elif _covered(target, sibling_scopes, base):
            outside.append(os.path.relpath(target, base).replace(os.sep, "/"))
    return outside


def _inspect_git(
    args: list[str],
    *,
    env_vars: Mapping[str, str],
    segment_cwd: str,
    base: str,
    scopes_at: Callable[[str], list[list[str]]],
    read_only: bool,
    remote_backend: bool,
    run_command: Callable[..., Mapping[str, object]] | None,
) -> str | None:
    effective_cwd, extra_targets, subcmd, sub_args = _parse_git_global(args, env_vars, segment_cwd)
    if not subcmd or subcmd in _GIT_READ_ONLY:
        return None
    if not _touches_workspace(effective_cwd, extra_targets, base):
        return None
    own_scope, sibling_scopes = scopes_at(effective_cwd)

    if subcmd in _GIT_WHOLE_TREE:
        reports, harmless, valued = _GIT_WHOLE_TREE[subcmd]
        flags, _before_dd, _after_dd, _saw_dd = _parse_subcmd_args(sub_args, valued=valued)
        reporting = _HELP_FLAGS.union(reports)
        if flags & reporting and flags <= reporting | harmless | valued:
            return None
        hint = f" (`git {subcmd} {reports[0]}` alone only reports)" if reports else ""
        return f"`git {subcmd}` rewrites the shared checkout, index or branch and cannot be confined to your scope{hint}"

    if subcmd == "stash":
        flags, _before_dd, _after_dd, _saw_dd = _parse_subcmd_args(sub_args, valued=_STASH_VALUE_FLAGS)
        if flags & {"-h", "--help"}:
            return None
        first = sub_args[0].lower() if sub_args else ""
        if first in _STASH_READ_ONLY:
            return None
        action = first if first and not first.startswith("-") else "push"
        return f"`git stash {action}` mutates the shared checkout and stash"

    if subcmd == "reset":
        flags, before_dd, after_dd, saw_dd = _parse_subcmd_args(sub_args, valued=_RESET_VALUE_FLAGS)
        if flags & {"-h", "--help"}:
            return None
        if flags & {"--hard", "--merge", "--keep"}:
            return "`git reset --hard` (or `--merge`/`--keep`) discards working-tree changes across the shared checkout"
        if read_only:
            return "`git reset` mutates the shared checkout from a read-only node"
        if flags & {"--pathspec-from-file", "-p", "--patch"}:
            return "`git reset` with interactive or file-sourced pathspecs cannot be confined to your scope"
        specs = after_dd
        if not saw_dd and own_scope:
            specs = _implicit_pathspecs(before_dd, effective_cwd)
        if specs:
            bad = [
                spec for spec in specs
                if not _pathspec_allowed(
                    spec, effective_cwd=effective_cwd, base=base, own_scope=own_scope,
                    sibling_scopes=sibling_scopes, read_only=read_only,
                )
            ]
            if bad:
                return f"`git reset` touches paths outside your scope ({', '.join(bad[:4])})"
            return None
        return "`git reset` without own-scope pathspecs alters the shared index or HEAD"

    if subcmd == "clean":
        flags, before_dd, after_dd, _saw_dd = _parse_subcmd_args(sub_args, valued=_CLEAN_VALUE_FLAGS)
        if flags & {"-h", "--help", "-n", "--dry-run"}:
            return None
        if flags & {"-f", "--force", "-i", "--interactive"}:
            specs = [*before_dd, *after_dd]
            if read_only or not own_scope or not specs or flags & {"-i", "--interactive"}:
                return "`git clean -f` removes untracked files across the shared checkout"
            bad = [
                spec for spec in specs
                if not _pathspec_allowed(
                    spec, effective_cwd=effective_cwd, base=base, own_scope=own_scope,
                    sibling_scopes=sibling_scopes, read_only=read_only,
                )
            ]
            if bad:
                return f"`git clean -f` touches paths outside your scope ({', '.join(bad[:4])})"
        return None

    if subcmd == "switch":
        flags, _before_dd, _after_dd, _saw_dd = _parse_subcmd_args(sub_args)
        if flags & {"-h", "--help"}:
            return None
        return "`git switch` switches branches across the shared checkout"

    if subcmd == "checkout":
        flags, before_dd, after_dd, saw_dd = _parse_subcmd_args(sub_args, valued=_CHECKOUT_VALUE_FLAGS)
        if flags & {"-h", "--help"}:
            return None
        if read_only:
            return "`git checkout` mutates the shared checkout from a read-only node"
        if flags & {"-b", "-B", "--orphan", "--detach", "--pathspec-from-file", "-p", "--patch"}:
            return "`git checkout` changes the shared branch or whole checkout"
        specs = after_dd if saw_dd else _implicit_pathspecs(before_dd, effective_cwd)
        if not specs:
            return "`git checkout` without own-scope pathspecs affects the shared checkout"
        bad = [
            spec for spec in specs
            if not _pathspec_allowed(
                spec, effective_cwd=effective_cwd, base=base, own_scope=own_scope,
                sibling_scopes=sibling_scopes, read_only=read_only,
            )
        ]
        if bad:
            return f"`git checkout` touches paths outside your scope ({', '.join(bad[:4])})"
        return None

    if subcmd == "restore":
        flags, before_dd, after_dd, _saw_dd = _parse_subcmd_args(sub_args, valued=_RESTORE_VALUE_FLAGS)
        if flags & {"-h", "--help"}:
            return None
        if read_only:
            return "`git restore` mutates the shared checkout from a read-only node"
        if flags & {"--pathspec-from-file", "-p", "--patch"}:
            return "`git restore` with interactive or file-sourced pathspecs cannot be confined to your scope"
        specs = [*before_dd, *after_dd]
        if not specs:
            return "`git restore` with no own-scope pathspecs affects the shared checkout"
        bad = [
            spec for spec in specs
            if not _pathspec_allowed(
                spec, effective_cwd=effective_cwd, base=base, own_scope=own_scope,
                sibling_scopes=sibling_scopes, read_only=read_only,
            )
        ]
        if bad:
            return f"`git restore` touches paths outside your scope ({', '.join(bad[:4])})"
        return None

    if subcmd == "add":
        flags, before_dd, after_dd, _saw_dd = _parse_subcmd_args(sub_args, valued=_ADD_VALUE_FLAGS)
        if flags & {"-h", "--help", "-n", "--dry-run"}:
            return None
        if read_only:
            return "`git add` mutates the shared index from a read-only node"
        specs = [*before_dd, *after_dd]
        whole_tree = flags & {"-A", "--all", "-u", "--update", "--no-ignore-removal"}
        if (whole_tree and not (specs and own_scope)) or flags & {
                "-i", "--interactive", "-p", "--patch", "-e", "--edit", "--pathspec-from-file"}:
            return "`git add -A`/`-u` stages changes across the whole shared checkout"
        if not specs:
            return "`git add` without own-scope pathspecs stages outside your scope"
        bad = [
            spec for spec in specs
            if not _pathspec_allowed(
                spec, effective_cwd=effective_cwd, base=base, own_scope=own_scope,
                sibling_scopes=sibling_scopes, read_only=read_only,
            )
        ]
        if bad:
            return f"`git add` stages paths outside your scope ({', '.join(bad[:4])})"
        return None

    if subcmd == "commit":
        flags, before_dd, after_dd, _saw_dd = _parse_subcmd_args(
            sub_args, valued=_COMMIT_VALUE_FLAGS, optional_valued=_COMMIT_OPTIONAL_VALUE_FLAGS,
        )
        if flags & {"-h", "--help", "--dry-run"}:
            return None
        if read_only:
            return "`git commit` mutates the shared repository from a read-only node"
        if flags & {"-a", "--all"}:
            return "`git commit -a` commits tracked changes across the entire shared checkout"
        if flags & {"-i", "--include", "--interactive", "-p", "--patch", "--pathspec-from-file"}:
            return "`git commit` with `--include`/interactive/file-sourced pathspecs can commit outside your scope"
        specs = [*before_dd, *after_dd]
        if specs:
            bad = [
                spec for spec in specs
                if not _pathspec_allowed(
                    spec, effective_cwd=effective_cwd, base=base, own_scope=own_scope,
                    sibling_scopes=sibling_scopes, read_only=read_only,
                )
            ]
            if bad:
                return f"`git commit` names paths outside your scope ({', '.join(bad[:4])})"
            return None
        # Plain `git commit` commits whatever is currently staged in the shared index.
        outside_staged = _staged_outside_scope(
            effective_cwd=effective_cwd,
            base=base,
            own_scope=own_scope,
            sibling_scopes=sibling_scopes,
            read_only=read_only,
            remote_backend=remote_backend,
            run_command=run_command,
        )
        if outside_staged:
            shown = ", ".join(outside_staged[:4])
            more = f" (+{len(outside_staged) - 4} more)" if len(outside_staged) > 4 else ""
            return f"`git commit` would commit staged paths outside your scope ({shown}{more})"
        return None

    if subcmd in ("rm", "mv"):
        flags, before_dd, after_dd, _saw_dd = _parse_subcmd_args(
            sub_args, valued=_RM_VALUE_FLAGS if subcmd == "rm" else frozenset(),
        )
        if flags & {"-h", "--help", "-n", "--dry-run"}:
            return None
        if read_only:
            return f"`git {subcmd}` mutates the shared checkout from a read-only node"
        specs = [*before_dd, *after_dd]
        if not specs:
            return f"`git {subcmd}` without own-scope pathspecs affects the shared checkout"
        bad = [
            spec for spec in specs
            if not _pathspec_allowed(
                spec, effective_cwd=effective_cwd, base=base, own_scope=own_scope,
                sibling_scopes=sibling_scopes, read_only=read_only,
            )
        ]
        if bad:
            return f"`git {subcmd}` touches paths outside your scope ({', '.join(bad[:4])})"
        return None

    return None


def _refusal_message(
    *,
    reason: str,
    run: str,
    node: Mapping[str, Any],
    siblings: list[str],
    own_scope: list[str],
    read_only: bool,
) -> str:
    node_id = str(node.get("id", ""))
    active_list = ", ".join(siblings)
    if read_only:
        beside = f", while sibling writing node(s) ({active_list}) are active in this shared checkout" if siblings else ""
        return (
            f"OMH blocked this git command for read-only DAG node {node_id} in run {run}: {reason}{beside}. "
            "Use read-only git (`git status`, `git diff`, `git log`, `git stash list`, `git stash show`) "
            "and write findings into your handoff report; only a writing node may stage its own files with "
            "`git add -- <own paths>`. To try another state, use a copy outside this checkout and spell its path out."
        )
    scope_note = f" (your scope: {', '.join(own_scope)})" if own_scope else ""
    return (
        f"OMH blocked this git command for DAG node {node_id} in run {run}: {reason}, "
        f"while sibling writing node(s) ({active_list}) are active in this shared checkout{scope_note}. "
        "Stage and commit only your own scope paths by name (`git add -- <own paths>`, then `git commit`), "
        "or restore only your own files with `git checkout -- <own paths>` / `git restore -- <own paths>`."
    )
