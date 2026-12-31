"""Whether a shell command or a file edit changes files of a project, for a chat that gives such work to a worker (`main_session`).

This routes work, it guards nothing. A project is a git repository. A command counts only when a writer from the short lists below, or a
redirect, names a path inside one, so a job outside is never held up; `gh pr merge` and the like change its history. What is not read
passes: a script, `python -c`, `make`, `find -delete`, `xargs`, a download, a path held in a variable, all that comes after the first `_READ`
characters. docs/INSTALLATION.md says so too.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import os
from pathlib import Path
import re
import shlex

from .dag_shared_git import (
    _GIT_READ_ONLY, _KEYWORDS, _MAX_SHELL_DEPTH, _OPERATOR_RUN, _REDIRECT, _SHELLS, _STASH_READ_ONLY, _basename, _may_run_heredoc,
    _nested_shell_command, _parse_git_global, _shell_text, _tokenize, _unwrap_segment)

# Reading takes time that grows with the square of the length. Whoever writes a file that long names it at the start, and the rest is a script.
_READ = 50_000
_TAKES = frozenset({"rm", "rmdir", "unlink", "mv"})  # each path it names goes away, a link itself and not what it points to
_LAST = frozenset({"mv", "cp", "ln", "install", "rsync", "touch", "mkdir", "truncate", "chmod", "chown"})  # it writes to the one named last
_IN_PLACE = {"sed": re.compile(r"-[nErsuz]*i.*|--in-place.*", re.DOTALL), "perl": re.compile(r"-[pnlaw0]*i.*", re.DOTALL)}
_IN_PLACE["gsed"] = _IN_PLACE["sed"]
_GIT = frozenset({"add", "am", "apply", "checkout", "cherry-pick", "clean", "commit", "merge", "mv", "pull", "rebase", "reset",
                  "restore", "revert", "rm", "stash", "switch"}) - _GIT_READ_ONLY
_GIT_PARTS = {"worktree": frozenset({"add", "move", "remove", "prune", "repair"}),
              "submodule": frozenset({"add", "init", "deinit", "update", "sync", "set-url", "set-branch", "absorbgitdirs"})}
_GIT_LISTS = frozenset({"-l", "--list", "-v", "-vv", "--contains", "--no-contains", "--points-at", "--merged", "--no-merged", "--sort", "--format"})
_GH = frozenset({"merge", "checkout", "update-branch"})
_PACKAGES = {**dict.fromkeys(("npm", "pnpm", "yarn", "bun"), frozenset({"install", "i", "ci", "add", "remove", "uninstall", "update", "upgrade"})),
             "uv": frozenset({"add", "remove", "sync", "lock"}), "poetry": frozenset({"add", "remove", "install", "lock", "update"}),
             "cargo": frozenset({"add", "remove"})}
_ELSEWHERE = ("-g", "--global", "--prefix", "-C", "--dir", "--cwd", "--location", "--directory", "--project", "--manifest-path")
_TARGET = re.compile(r"--target-directory(?:=(.*))?|-[A-Za-z]*?t(.*)", re.DOTALL)  # of cp, mv, ln and install: the folder, or the next word is it
_RSYNC_VALUES = frozenset({"-e", "-f", "-B", "-T", "-M", *(f"--{name}" for name in (
    "exclude", "include", "exclude-from", "include-from", "files-from", "filter", "rsh", "rsync-path", "chmod", "chown", "max-size", "min-size", "bwlimit",
    "timeout", "port", "password-file", "link-dest", "compare-dest", "copy-dest", "partial-dir", "temp-dir", "suffix", "out-format", "info"))})
# Hermes' tokenizer drops quotes, so an operator inside them is hidden first: `grep ">" notes.txt` writes nothing. A comment goes.
_QUOTED = re.compile(r"""\\.|'[^']*'|"(?:\\.|[^"\\])*\"|(?<![^\s;&|()])\#[^\n]*""", re.DOTALL)
_HIDE = {ord(char): 0xE000 + at for at, char in enumerate("<>|&;()")}
_SHOW = {hidden: char for char, hidden in _HIDE.items()}
_ARITHMETIC = re.compile(r"\(\([^()]*\)\)")
_REMOTE = re.compile(r"[\w.@-]{2,}:")
# The headers of a patch as Hermes reads them (`tools/builtin/files/tool.py`).
_HEADER = re.compile(r"\*\*\*\s*(Update|Add|Delete|Move)\s+File:(.*)", re.DOTALL)


# The terminal on a turn no person started: a short list of commands that read, so what it cannot parse does not run.
_SHELL = re.compile(
    r"""(?P<word>'[^']*'|"(?:[^"$`\\]|\\[^$`\n])*")|(?P<sink>(?<!\S)(?:[12]?>[ \t]*/dev/null|2>&1)(?![^\s;|&]))"""
    r"""|(?P<cut>&&|\|\|?|;)|(?P<bad>(?<![^\s|;&])[*?\[]|[&<>()`$\\{}#\n\r'"])|(?P<plain>.)""", re.DOTALL)
_LOOKERS = frozenset("basename cat cd cmp cut diff dirname du echo head jq ls nl pwd readlink realpath stat tail tr wc which".split())
_GIT_LOOKS = frozenset("blame cat-file describe diff grep log ls-files ls-tree merge-base rev-list rev-parse shortlog show status".split())
_GIT_BRANCH_FLAGS = frozenset("-a --all -r --remotes -v -vv --verbose --show-current --merged --no-merged --no-color".split())


def reads_only(command: object) -> bool:
    """Whether every part of `command` is a known local read; pipes and `&&` join parts, nothing may be written or substituted. A word may not
    start with a glob, which could expand to a file named like a flag."""
    if not isinstance(command, str):
        return False
    parts = [""]
    for piece in _SHELL.finditer(command.strip()):
        if piece.lastgroup == "bad":
            return False
        if piece.lastgroup == "cut":
            parts.append("")
        else:
            parts[-1] += " " if piece.lastgroup == "sink" else piece.group()
    try:
        return all(_looks(shlex.split(part)) for part in parts)
    except ValueError:
        return False


def _git_writes(rest: list[str]) -> bool:
    return any(len(word) > 2 and "--output".startswith(word.partition("=")[0]) for word in rest)


def _looks(words: list[str]) -> bool:
    if words[:1] == ["rtk"]:  # an output filter that rewrites the command before it runs
        words = ["cat" if words[1:2] == ["read"] else "".join(words[1:2]), *words[2:]]
    if not words:
        return False
    head, rest = words[0], words[1:]
    if head in _LOOKERS:
        return True
    if head in ("rg", "grep", "egrep", "fgrep"):  # `rtk grep` runs rg
        return not any(word.startswith(("--pre", "--hostname-bin")) for word in rest)
    if head == "find":
        return not {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"} & set(rest)
    if head == "sort":
        return not any(word.startswith(("--o", "--co")) or re.match(r"-[^-]*o", word) for word in rest)
    if head == "sed":
        return rest[:1] == ["-n"] and bool(re.fullmatch(r"\d+(,\d+)?p", "".join(rest[1:2]))) and not any(w.startswith("-") for w in rest[2:])
    if head != "git":
        return False
    while rest[:1] in (["-C"], ["--no-pager"], ["--no-optional-locks"]):
        rest = rest[2:] if rest[0] == "-C" else rest[1:]
    verb, rest = "".join(rest[:1]), rest[1:]
    if verb in _GIT_LOOKS:  # git reads a shortened long option as the whole one
        return not _git_writes(rest) and not (verb == "grep" and any(word.startswith("--op") or re.match(r"-[^-]*O", word) for word in rest))
    if verb == "branch":
        return set(rest) <= _GIT_BRANCH_FLAGS
    if verb == "remote":
        return rest in ([], ["-v"]) or rest[:1] == ["get-url"]
    return verb in ("worktree", "stash") and rest[:1] == ["list"] and not _git_writes(rest[1:])


def changed_project(command: object, cwd: str | Path | None, *not_projects: Path) -> Path | None:
    """The git repository whose files `command`, run in `cwd`, changes; None when none is seen to."""
    if not isinstance(command, str) or not command.strip():
        return None
    return project_of(_written(command, str(cwd) if cwd else None, 0), *not_projects)


def written(command: object, cwd: str | Path | None) -> list[str]:
    """Every path `command`, run in `cwd`, is seen to change."""
    if not isinstance(command, str) or not command.strip():
        return []
    return _written(command, str(cwd) if cwd else None, 0)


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
    for header in filter(None, map(_HEADER.match, (body or "").split("\n"))):
        ends = header[2].split("->", 1) if header[1] == "Move" else [header[2]]
        named += [(end.strip(), header[1] in ("Delete", "Move")) for end in ends]
    return named


def _project(path: str, skipped: set[str]) -> Path | None:
    place = Path(os.path.realpath(os.path.dirname(path)), os.path.basename(path))  # a link counts where it stands
    root = next((folder for folder in (place, *place.parents) if os.path.exists(folder / ".git")), None)
    if root is None or str(root) in skipped or root.name.startswith(".") and str(root.parent) == os.path.realpath(Path.home()):
        return None  # a hidden folder right in the home folder is a program's, such as ~/.oh-my-zsh
    # A notes vault kept in git is somebody's notes, and Homebrew's own folder is a program's.
    return None if os.path.isdir(root / ".obsidian") or os.path.isdir(root / "Cellar") and os.path.exists(root / "bin" / "brew") else root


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
    command = command.replace("\\\n", "")
    text = _start(_shell_text(command if "<<" in command and not runs else _start(command), keep_bodies=runs))  # what a file gets is dropped first
    text = _QUOTED.sub(lambda quoted: "" if quoted[0][0] == "#" else quoted[0].translate(_HIDE), _ARITHMETIC.sub("0", text))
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


def _start(text: str) -> str:
    return text if len(text) <= _READ else text[:_READ].rsplit(None, 1)[0]  # no path cut in two


def _run(words: list[str], cwd: str | None, depth: int, found: list[str | None]) -> str | None:
    """Add what one simple command changes to `found`; return the folder the next one runs in."""
    env, words = _unwrap_segment(words)
    if not words or words[0] in _KEYWORDS:
        return cwd
    name, args = _basename(words[0]), words[1:]
    if name == "rsync":
        args = [word for before, word in zip(["", *args], args) if before not in _RSYNC_VALUES]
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
            into = (_target(args) if name in ("cp", "mv", "ln", "install") else []) or _operands(name, args, paths)
            found += [end for path in into for end in _through(_place(path, cwd))]
    elif name == "patch":
        found.append(cwd)
    elif name == "git":
        folder, trees, verb, rest = _parse_git_global(args, env, cwd or "$")
        if _git_changes(verb, rest):
            found += [_place(place, cwd) for place in trees or [folder]]
    elif name == "gh":
        if paths[:1] == ["pr"] and paths[1:2] and paths[1] in _GH and not any(re.match(r"-R|--repo\b", word) for word in args):
            found.append(cwd)
    elif (name == "yarn" and not args or paths and paths[0] in _PACKAGES.get(name, ())) and not any(
            word.partition("=")[0] in _ELSEWHERE for word in args):
        found.append(cwd)
    return cwd


def _operands(name: str, args: list[str], paths: list[str]) -> list[str]:
    """What a writer changes among its operands: all of them for most, the destination for a copy."""
    if name in ("tee", "touch", "mkdir", "truncate"):
        flags = {"tee": (), "touch": ("-t", "-r", "-d"), "mkdir": ("-m",), "truncate": ("-s", "-r")}[name]
        return [word for before, word in zip(["", *args], args) if before not in flags and not word.startswith("-")]
    if name in ("chmod", "chown"):
        moded = any(word.startswith("--reference") for word in args) or name == "chmod" and any(
            re.fullmatch(r"-[rwxXstugo]+(?:,[augo]*[+=-][rwxXstugo]*)*", word) for word in args
        )  # `chmod -x f` carries its mode among the flags
        return paths if moded else paths[1:]
    if name in _IN_PLACE:
        named = [word for before, word in zip(["", *args], args)
                 if not re.fullmatch(r"-[a-zA-Z]*[ef]|--(?:expression|file)", before) and word and not word.startswith("-")]
        script = any(re.fullmatch(r"-[a-zA-Z]*[ef].*|--(?:expression|file)(?:=.*)?", word) for word in args)
        return named if script else named[1:]
    return paths[-1:]


def _target(args: list[str]) -> list[str]:
    """The folder `cp -t` and its like name."""
    for at, word in enumerate(args):
        if named := _TARGET.fullmatch(word):
            return [named[1] or named[2]] if named[1] or named[2] else args[at + 1:at + 2]
    return []


def _git_changes(verb: str | None, rest: list[str]) -> bool:
    """Whether it changes the files or the history of the repository; a listing does not."""
    if verb in _GIT_PARTS:
        return bool(rest) and rest[0] in _GIT_PARTS[verb]
    if verb in ("tag", "branch"):
        return any(not word.startswith("-") for word in rest) and not any(word.partition("=")[0] in _GIT_LISTS for word in rest)
    return verb in _GIT and not (verb == "stash" and rest[:1] and rest[0] in _STASH_READ_ONLY)
