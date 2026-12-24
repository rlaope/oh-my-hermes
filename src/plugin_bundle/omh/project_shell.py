"""Whether a shell command or a file edit changes files of a project, for a chat that gives such work to a worker (`main_session`).

This routes work, it guards nothing. A project is a git repository. A command counts only when a writer from the short lists below, or a
redirect, names a path inside one, so a job outside is never held up. What is not read passes: a script, `python -c`, `make`,
`find -delete`, `xargs`, a download, a path held in a variable. docs/INSTALLATION.md says so too.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import os
from pathlib import Path
import re

from .dag_shared_git import (
    _GIT_READ_ONLY, _KEYWORDS, _MAX_SHELL_DEPTH, _OPERATOR_RUN, _REDIRECT, _SHELLS, _STASH_READ_ONLY, _basename, _may_run_heredoc,
    _nested_shell_command, _parse_git_global, _shell_text, _tokenize, _unwrap_segment)

_TAKES = frozenset({"rm", "rmdir", "unlink", "mv"})  # each path it names goes away, a link itself and not what it points to
_LAST = frozenset({"mv", "cp", "ln", "install", "rsync", "touch", "mkdir", "truncate", "chmod", "chown"})  # it writes to the one named last
_IN_PLACE = {"sed": re.compile(r"-[nErsuz]*i.*|--in-place.*", re.DOTALL), "perl": re.compile(r"-[pnlaw0]*i.*", re.DOTALL)}
_IN_PLACE["gsed"] = _IN_PLACE["sed"]
_GIT = frozenset({"add", "am", "apply", "checkout", "cherry-pick", "clean", "commit", "merge", "mv", "pull", "push", "rebase", "reset",
                  "restore", "revert", "rm", "stash", "switch"}) - _GIT_READ_ONLY
_PACKAGES = {**dict.fromkeys(("npm", "pnpm", "yarn", "bun"), frozenset({"install", "i", "ci", "add", "remove", "uninstall", "update", "upgrade"})),
             **dict.fromkeys(("uv", "poetry", "cargo"), frozenset({"add", "remove"}))}
_ELSEWHERE = ("-g", "--global", "--prefix", "-C", "--dir", "--cwd", "--location", "--directory", "--project", "--manifest-path")
# Hermes' tokenizer drops quotes, so an operator inside them is hidden first: `grep ">" notes.txt` writes nothing.
_QUOTED = re.compile(r"""\\.|'[^']*'|"(?:\\.|[^"\\])*\"""", re.DOTALL)
_HIDE = {ord(char): 0xE000 + at for at, char in enumerate("<>|&;()")}
_SHOW = {hidden: char for char, hidden in _HIDE.items()}
_ARITHMETIC = re.compile(r"\(\([^()]*\)\)")
_REMOTE = re.compile(r"[\w.@-]{2,}:")
# The headers of a patch as Hermes reads them (`tools/builtin/files/tool.py`).
_HEADER = re.compile(r"^\*\*\*\s*(Update|Add|Delete)\s+File:\s*(.+)$", re.MULTILINE)
_MOVE = re.compile(r"^\*\*\*\s*Move\s+File:\s*(.+?)\s*->\s*(.+)$", re.MULTILINE)


def changed_project(command: object, cwd: str | Path | None, *not_projects: Path) -> Path | None:
    """The git repository whose files `command`, run in `cwd`, changes; None when none is seen to."""
    if not isinstance(command, str) or not command.strip():
        return None
    return project_of(_written(command, str(cwd) if cwd else None, 0), *not_projects)


def project_of(paths: Iterable[str], *not_projects: Path) -> Path | None:
    """The git repository one of these absolute paths is in."""
    skipped = {os.path.realpath(folder) for folder in (Path.home(), *not_projects)}  # dotfiles in git are no project
    return next(filter(None, (_project(path, skipped) for path in paths)), None)


def edited(args: Mapping[str, object]) -> list[tuple[str, bool]]:
    """Each path a `write_file` or `patch` call names, and whether it takes a link itself (delete, move); none when they cannot be read."""
    path, body = args.get("path"), args.get("patch")
    if not isinstance(path, str | None) or not isinstance(body, str | None):
        return []
    named = [(path, False)] if path else []
    named += [(found[2].strip(), found[1] == "Delete") for found in _HEADER.finditer(body or "")]
    return named + [(end.strip(), True) for found in _MOVE.finditer(body or "") for end in found.groups()]


def _project(path: str, skipped: set[str]) -> Path | None:
    place = Path(os.path.realpath(os.path.dirname(path)), os.path.basename(path))  # a link counts where it stands
    root = next((folder for folder in (place, *place.parents) if (folder / ".git").exists()), None)
    # A notes vault kept in git is somebody's notes, not a project.
    return None if root is None or str(root) in skipped or (root / ".obsidian").is_dir() else root


def _place(word: str, cwd: str | None) -> str | None:
    """Where a path in the command points; None when that cannot be told."""
    path = os.path.expanduser(re.sub(r"^\$(?:HOME\b|\{HOME\})", "~", word))
    if not path or "$" in path or "`" in path or _REMOTE.match(path):
        return None
    return path if os.path.isabs(path) else cwd and os.path.normpath(os.path.join(cwd, path))


def _through(path: str | None) -> list[str | None]:
    """What is written goes through a link, so both ends count."""
    return [path, os.path.realpath(path)] if path else []


def _written(command: str, cwd: str | None, depth: int) -> list[str]:
    if depth > _MAX_SHELL_DEPTH:
        return []
    runs = "<<" in command and _may_run_heredoc(_tokenize(command))
    text = _shell_text(command.replace("\\\n", ""), keep_bodies=runs)
    text = _QUOTED.sub(lambda quoted: quoted[0].translate(_HIDE), _ARITHMETIC.sub("0", text))
    found: list[str | None] = []
    outer: list[str | None] = []
    words: list[str] = []
    targets: list[str] = []
    tokens = iter([*_tokenize(text, keep_bodies=runs), "\n"])
    for token in tokens:
        if _REDIRECT.match(token):
            target = next(tokens, "").translate(_SHOW)
            if words and words[-1].isdigit():
                words.pop()
            if ">" in token and not (token.endswith("&") and re.fullmatch(r"\d+|-", target)):
                targets.append(target)
            continue
        if not _OPERATOR_RUN.match(token):
            words.append(token.translate(_SHOW))
            continue
        if "[[" not in words:  # there `>` compares
            found += [end for target in targets for end in _through(_place(target, cwd))]
        cwd = _run(words, cwd, depth, found)
        words, targets = [], []
        for char in token:
            if char == "(":
                outer.append(cwd)
            elif char == ")" and outer:
                cwd = outer.pop()
    return [path for path in found if path]


def _run(words: list[str], cwd: str | None, depth: int, found: list[str | None]) -> str | None:
    """Add what one simple command changes to `found`; return the folder the next one runs in."""
    env, words = _unwrap_segment(words)
    if not words or words[0] in _KEYWORDS:
        return cwd
    name, args = _basename(words[0]), words[1:]
    paths = [word for word in args if not word.startswith("-")]
    if name in ("cd", "pushd"):
        return _place(paths[0], cwd) if paths else None if args or name == "pushd" else str(Path.home())
    if name == "popd":
        return None
    if name in _SHELLS or name == "eval":
        nested = " ".join(args) if name == "eval" else _nested_shell_command(args)
        found += _written(nested, cwd, depth + 1) if nested else []
    elif name in _TAKES | _LAST | {"tee"} or name in _IN_PLACE and any(map(_IN_PLACE[name].fullmatch, args)):
        found += [_place(path, cwd) for path in paths] if name in _TAKES else []
        if name not in _TAKES - _LAST:
            found += [end for path in (paths if name == "tee" else paths[-1:]) for end in _through(_place(path, cwd))]
    elif name == "patch":
        found.append(cwd)
    elif name == "git":
        folder, trees, verb, rest = _parse_git_global(args, env, cwd or "$")
        if verb in _GIT and not (verb == "stash" and rest[:1] and rest[0] in _STASH_READ_ONLY):
            found += [_place(place, cwd) for place in trees or [folder]]
    elif paths and paths[0] in _PACKAGES.get(name, ()) and not any(word.partition("=")[0] in _ELSEWHERE for word in args):
        found.append(cwd)
    return cwd
