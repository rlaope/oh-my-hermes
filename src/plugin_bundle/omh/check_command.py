"""Which command may be a check, and what OMH itself starts for it.

One rule: a check runs what the project holds. It names a program or a file of the project, never code
written in the command, and OMH's own run of it fetches, installs and publishes nothing.

Two callers ask. A contract an operator registers (`validate_verification_argv`) may name any program except
the kinds refused here. A card's check (`judge(..., card=True)`) is often written by a model, so it may name
only programs this module knows, or a file inside the project. What such a script then does is the project's own
business: `make test`, `./check.sh` or a package's test script may still install or fetch.
"""

from __future__ import annotations

from collections.abc import Sequence
import os
from pathlib import Path
import re
import shlex
import shutil
from typing import Final, NamedTuple

_SHELLS: Final = frozenset({"sh", "bash", "zsh", "dash", "fish", "ksh", "csh", "tcsh", "pwsh", "powershell", "cmd"})
# These install, publish, or fetch what they run.
_FETCHERS: Final = frozenset({"pip", "uv", "uvx", "npm", "npx", "pnpm", "pnpx", "yarn", "bunx", "pipx", "twine", "ensurepip",
                              "brew", "apt", "apt-get"})
_FILE_CHANGERS: Final = frozenset({"rm", "rmdir", "mv", "cp", "chmod", "chown", "dd", "tee", "ln", "mktemp"})
# Programs that run their arguments as another program (`env sh -c ...`) would carry any of the others past this list.
_WRAPPERS: Final = frozenset({"env", "xargs", "nohup", "nice", "timeout", "time", "command", "exec", "stdbuf", "busybox",
                              "script", "watch", "caffeinate", "setsid"})
_FORBIDDEN: Final = _SHELLS | _FETCHERS | _FILE_CHANGERS | _WRAPPERS | {
    "gh", "hub", "glab", "tea", "sudo", "su", "doas", "curl", "wget", "http", "ssh", "scp", "sftp", "rsync", "nc", "ncat"}
_GIT_WRITES: Final = frozenset({
    "push", "pull", "fetch", "remote", "merge", "rebase", "commit", "reset", "clean", "checkout", "switch", "cherry-pick", "revert",
    "tag", "branch", "stash", "add", "rm", "mv", "am", "apply", "init", "clone", "worktree", "gc", "prune", "config", "bisect"})
_INSTALL_VERBS: Final = frozenset({"install", "i", "ci", "add", "remove", "uninstall", "update", "upgrade", "publish", "upload",
                                   "sync", "login", "yank", "get"})
# Options that hold code, or install or publish on their own.
_REFUSED_OPTIONS: Final = {"cargo": ("--config",), "go": ("-exec", "-toolexec", "-vettool"), "make": ("--eval", "-E"),
                           "git": ("--open-files-in-pager", "--config", "--exec-path", "--output"),
                           "mypy": ("--install-types",), "pytest": ("--pastebin",), "eslint": ("--init",), "jest": ("--init",)}
# Per interpreter: the option letters that take code, and those that take a value.
_INTERPRETERS: Final = {"python": ("c", "WX"), "node": ("ep", "rC"), "ruby": ("e", "CEFIXr:"), "perl": ("eE", "FIMm:")}
_REMOTE: Final = re.compile(r"(?:^|=)(?:data:|https?://)", re.IGNORECASE)
_SHELL_METACHAR_RE: Final = re.compile(r"[\n\r;&|`$<>(){}]")

# What a card may name. Test tools come from the project first: `.venv`, then `node_modules`, then the machine.
TOOLS: Final = frozenset({"pytest", "coverage", "ruff", "mypy", "black", "flake8", "pylint", "jest", "vitest", "mocha", "playwright",
                          "tsc", "eslint", "prettier", "rspec", "phpunit"})
_TOOL_DIRS: Final = (".venv/bin", "node_modules/.bin")
_MODULES: Final = frozenset({"unittest", "doctest", "compileall", "py_compile"})
_READERS: Final = frozenset({"git", "grep", "test", "diff", "cmp", "ls"})
_MACHINE: Final = _READERS | {"python", "node", "npm", "pnpm", "yarn", "uv", "make", "cargo", "go"}
KNOWN: Final = TOOLS | _MACHINE
_CARD_VERBS: Final = {
    "git": frozenset({"grep", "diff", "status", "log", "show", "ls-files", "ls-tree", "rev-parse", "cat-file", "merge-base"}),
    "cargo": frozenset({"test", "check", "clippy", "build", "fmt", "nextest"}), "go": frozenset({"test", "vet", "build"})}
# One word in code marks is usually a name (`users`, `test`), also when a program is called that.
ONE_WORD: Final = frozenset({"pytest", "make", "tox", "nox", "ctest", "rspec", "jest", "vitest", "phpunit", "mocha"})
OWN_SCRIPT: Final = "./check.sh"

# How OMH starts the package tools, so that a missing dependency fails the check instead of being installed by it.
_PACKAGE_RUNNERS: Final = {
    "npm": ("--no-update-notifier",),
    "pnpm": ("--config.verify-deps-before-run=false", "--config.pm-on-fail=ignore", "--config.manage-package-manager-versions=false"),
    "yarn": ()}
_TEST_SCRIPT: Final = re.compile(r"test(?::[\w:.-]+)?")
_UV_RUN: Final = ("run", "--no-sync", "--offline", "--no-python-downloads", "--")
# `uv run` options a person may write. They only steer the install step OMH leaves out, so OMH drops them.
_UV_PLAIN: Final = frozenset({"--no-sync", "--offline", "--frozen", "--locked", "--no-python-downloads", "--dev", "--no-dev",
                              "--all-extras", "--all-groups", "-q", "--quiet"})
_UV_VALUED: Final = frozenset({"--group", "--extra", "--package"})
# For the text to write instead: what stands before the program in `npx -p jest jest` or `uv tool run --with x ruff`.
_RUN_VERBS: Final = frozenset({"run", "tool", "exec", "dlx", "x"})
_TAKES_VALUE: Final = _UV_VALUED | {"--with", "-w", "--with-editable", "--with-requirements", "--python", "-p", "--from"}
_ENVIRONMENT: Final = {"cargo": {"CARGO_NET_OFFLINE": "true", "RUSTUP_AUTO_INSTALL": "0"}, "go": {"GOPROXY": "off", "GONOPROXY": "none"}}


class Refusal(NamedTuple):
    reason: str
    never: bool = False  # nobody writes this one as a check, so prose may mention it


def program(word: str) -> str:
    """`/usr/bin/Python3.12` is `python`, `pip3.11` is `pip`."""
    name = re.sub(r"(?<=[a-z])\d[\d.]*t?$", "", re.sub(r"\.(?:exe|cmd)$", "", Path(word).name.lower()))
    return {"nodejs": "node", "pypy": "python"}.get(name, name)


def validate_verification_argv(argv: Sequence[str]) -> str | None:
    """Why OMH will not run this command of a registered contract, or None."""
    refusal = judge(argv)
    return refusal.reason if refusal else None


def judge(argv: Sequence[str], *, card: bool = False) -> Refusal | None:
    if not argv:
        return Refusal("empty_command")
    for token in argv:
        if not isinstance(token, str) or not token or any(ord(ch) < 32 or ord(ch) == 127 for ch in token):
            return Refusal("invalid_control_character")
        if _SHELL_METACHAR_RE.search(token):
            return Refusal("shell_metacharacters_not_allowed")
    name, shown, rest = program(argv[0]), Path(argv[0]).name.lower(), list(argv[1:])
    if _REMOTE.match(argv[0]):
        return Refusal("remote_code_not_allowed")
    if inner := _inner(name, rest):
        return judge(inner, card=card)
    if name in _PACKAGE_RUNNERS and _package_script(name, rest):
        return None
    if name in _FORBIDDEN:
        return Refusal(f"forbidden_program:{shown}", name in _FILE_CHANGERS or (name in _FETCHERS and rest[:1] != [] and rest[0] in _INSTALL_VERBS))
    if name == "git" and (not rest or rest[0].startswith("-")):
        # The verb must come first: a global option before it (`-c k=v`, `-C <dir>`, `--git-dir=...`) both hides
        # the verb from the check below and can retarget or reconfigure git.
        return Refusal("forbidden_git_option")
    if name == "git" and rest[0].lower() in _GIT_WRITES:
        return Refusal(f"forbidden_git_verb:{rest[0].lower()}", True)
    if name in ("cargo", "go") and _INSTALL_VERBS - {"i", "ci", "sync"} & set(rest[:1] if rest and rest[0][0] not in "-+" else rest):
        return Refusal(f"forbidden_program:{shown}", True)
    if _refused_option(name, rest):
        return Refusal(f"forbidden_{'git_' if name == 'git' else ''}option")
    if name == "coverage" and rest[:1] == ["run"]:
        name, rest = "python", rest[1:]
    if name in _INTERPRETERS:
        kind, words = _reads(name, rest)
        if kind == "remote":
            return Refusal("remote_code_not_allowed")
        if kind == "code":
            return Refusal(f"inline_code_not_allowed:{shown}")
        if kind == "module":
            module = program(words[0].split(".")[0]) if words else ""
            if module in _FETCHERS and (module != "pip" or words[1:2] not in (["check"], ["list"], ["show"], ["freeze"])):
                return Refusal(f"forbidden_program:{module}", words[1:2] != [] and words[1] in _INSTALL_VERBS)
            if module in {"timeit", "pdb"}:
                return Refusal(f"inline_code_not_allowed:{shown}")
            if module in TOOLS:
                return judge([module, *words[1:]], card=card)
            if card and module not in _MODULES:
                return Refusal("not a test module OMH knows")
        elif card and kind == "none" and (name == "python" or (all(word[0] == "-" for word in rest) and "--test" not in rest)):
            return Refusal("names no file of the project")
    return _card_refusal(argv[0], name, rest) if card else None


def _card_refusal(head: str, name: str, rest: list[str]) -> Refusal | None:
    """The narrower half of the rule: programs OMH knows, files inside the project."""
    if "/" in head and _outside(head):
        return Refusal("outside the project")
    if name not in KNOWN:
        installed = {"node_modules", ".venv"} & set(head.split("/"))
        return None if "/" in head and not installed else Refusal("not a test program OMH knows")
    if name in _CARD_VERBS and rest[:1] and rest[0] not in _CARD_VERBS[name]:
        return Refusal(f"not a check of {name}")
    if name in TOOLS and any(word.startswith("install") or word in _INSTALL_VERBS for word in rest[:1]):
        return Refusal(f"forbidden_program:{name}", True)
    if name == "make" and any(re.match(r"[^-]\w*[:+?]*=", word) for word in rest):
        return Refusal("a make variable is code from the card")
    if name not in _READERS and any(_outside(word) for word in rest):
        return Refusal("outside the project")
    return None


def _outside(word: str) -> bool:
    path = re.sub(r"^(?:--?[\w-]+=|-\w)", "", word)
    return path[:1] in ("/", "~") or path[:5].lower() == "file:" or ".." in path.split("/") or bool(_REMOTE.search(word))


def _refused_option(name: str, rest: list[str]) -> bool:
    """Long options also in the shortened form most programs accept (`--open=sh`)."""
    if name == "git" and any("alias." in word or "core." in word for word in rest):
        return True
    if name == "git" and rest[:1] == ["grep"] and any(re.match(r"-[^-ef]*O", word) for word in rest):
        return True
    words = [word.split("=")[0] for word in rest if word[0] == "-"]
    return any(word.lstrip("-") == option.lstrip("-") or (word[:2] == "--" and len(word) > 3 and option.startswith(word))
               or (len(option) == 2 and word.startswith(option))
               for option in _REFUSED_OPTIONS.get(name, ()) for word in words)


def _reads(name: str, rest: list[str]) -> tuple[str, list[str]]:
    """What an interpreter is told to run: "remote", "code", "module", "file" or "none", and the words from there on."""
    code, valued = _INTERPRETERS[name]
    value_next = False
    for index, word in enumerate(rest):
        if _REMOTE.search(word):
            return "remote", []
        if word == "-":
            return "code", []
        if word[0] != "-":
            if not value_next:
                return "file", rest[index:]
            value_next = False
            continue
        if re.search(r"\s", word) or word.split("=")[0] in {"--eval", "--print"}:
            return "code", []
        # The word after a long option may be its value, so the reading goes on behind it.
        value_next = word[:2] == "--" and "=" not in word
        for at, letter in enumerate(word[1:] if word[1] != "-" else "", 2):
            if name == "python" and letter == "m":
                return "module", [word[at:], *rest[index + 1:]] if word[at:] else rest[index + 1:]
            if letter in code:
                return "code", []
            if letter in valued:
                value_next = at == len(word)
                break
    return "none", []


def _package_script(name: str, rest: list[str]) -> list[str]:
    """The test script and its arguments, or [] when the command is anything else. npm keeps options before `--` for itself."""
    words = rest[1:] if rest[:1] == ["run"] else rest
    own = bool(words) and _TEST_SCRIPT.fullmatch(words[0]) and (name != "npm" or words[1:2] in ([], ["--"]))
    return words if own else []


def _inner(name: str, rest: list[str]) -> list[str]:
    """The command a runner starts, or []. `npx jest` is the project's own jest: OMH looks it up itself, so nothing is fetched."""
    if name == "npx":
        return rest if rest and rest[0] in TOOLS else []
    return _uv_command(rest) if name == "uv" else []


def _uv_command(rest: list[str]) -> list[str]:
    """The command inside `uv run`, or [] when the call could do more than run it."""
    words = rest[1:] if rest[:1] == ["run"] else []
    while words and words[0][0] == "-":
        option, words = words[0], words[1:]
        if option == "--":
            break
        if option in ("-m", "--module"):
            return ["python", "-m", *words]
        if option in _UV_VALUED:
            words = words[1:]
        elif option not in _UV_PLAIN and option.split("=")[0] not in _UV_VALUED:
            return []
    # uv installs what a `.py` file asks for in its header; python does not read it.
    return ["python", *words] if words and words[0].lower().endswith(".py") else words


def project_file(argv: Sequence[str]) -> str:
    """The file of the project this check starts, or "" when it starts an installed program."""
    name, rest = program(argv[0]), list(argv[1:])
    if inner := _inner(name, rest):
        return project_file(inner)
    if name in _INTERPRETERS:
        kind, words = _reads(name, rest)
        return words[0] if kind == "file" else ""
    return argv[0] if "/" in argv[0] and program(argv[0]) not in KNOWN else ""


def installed(word: str) -> bool:
    """Whether this machine has the program. A test tool may still come from the project."""
    return "/" in word or program(word) in TOOLS or bool(shutil.which(word)) or (word == "python" and bool(shutil.which("python3")))


def started(argv: Sequence[str], workdir: Path) -> tuple[list[str], dict[str, str]]:
    """The command OMH starts for a check, and the settings it adds."""
    command, settings = _without_install(list(argv))
    if program(command[0]) in TOOLS and "/" not in command[0]:
        found = (workdir / folder / command[0] for folder in _TOOL_DIRS)
        command[0] = next((str(path) for path in found if os.access(path, os.X_OK)), command[0])
    elif command[0] == "python" and not shutil.which("python"):
        command[0] = "python3"
    return command, settings


def _without_install(argv: list[str]) -> tuple[list[str], dict[str, str]]:
    name, rest = program(argv[0]), argv[1:]
    if inner := _inner(name, rest):
        command, settings = _without_install(inner)
        return [argv[0], *_UV_RUN, *command] if name == "uv" else command, settings
    if name in _PACKAGE_RUNNERS and (script := _package_script(name, rest)):
        return [argv[0], *_PACKAGE_RUNNERS[name], "run", *script], {"COREPACK_ENABLE_NETWORK": "0"}
    return argv, dict(_ENVIRONMENT.get(name, {}))


def skips_install(argv: Sequence[str]) -> bool:
    """Whether OMH left out an install step this program normally does or offers."""
    return program(argv[0]) in {"uv", *_PACKAGE_RUNNERS, *_ENVIRONMENT}


def write_instead(argv: Sequence[str]) -> str:
    """The text to write for a check a card may not name; a committed script when nothing nearer passes."""
    name, rest = program(argv[0]), list(argv[1:])
    tries: list[list[str]] = []
    if any(_SHELL_METACHAR_RE.search(word) for word in argv):
        # `npm ci && npm test`: the install step is the worker's. Any other first half would be lost without a word.
        parts = [shlex.split(part) for part in shlex.join(argv).split(" '&&' ")]
        kept = [part for part in parts if not ((refusal := judge(part)) and refusal.never)]
        name, rest, tries = "", [], kept if len(kept) == 1 else []
    if name in _SHELLS and rest and rest[0][:1] not in ("", "-") and not _outside(rest[0]):
        tries.append([rest[0] if rest[0].startswith("./") else f"./{rest[0]}", *rest[1:]])
    elif name == "npm" and (words := rest[1:] if rest[:1] == ["run"] else rest):
        tries.append([*argv[:len(argv) - len(words) + 1], "--", *words[1:]])
    if name in _FETCHERS:
        while rest and (rest[0] in _RUN_VERBS or rest[0][:1] == "-"):
            rest = rest[2 if rest[0] in _TAKES_VALUE else 1:]
        if name in ("uv", "uvx"):
            tries.append(["uv", "run", *rest])
        elif rest and rest[0] in TOOLS:  # a package's own script is no program: `npm -s test --run` is not `test --run`
            tries.append(rest)
    fits = (words for words in tries if words and (len(words) > 1 or words[0] in ONE_WORD or words[0][:2] == "./")
            and judge(words, card=True) is None and installed(words[0]))
    return shlex.join(next(fits, [OWN_SCRIPT]))
