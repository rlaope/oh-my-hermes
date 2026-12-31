"""What an unattended run may publish to a forge, held at `pre_tool_call`.

Owner-approved, 2026-11-23; `docs/PR-DELIVERY-GRANT.md` states the matrix for
people. Rows are session kinds; columns are what a command does on the forge.

* **Attended** (a person can answer a prompt): this gate has no opinion. The
  person is there and Hermes' own approvals apply.
* **Unattended** -- a programmatic platform (`webhook`, `msgraph_webhook`,
  `api_server`), a cron turn (Hermes builds every cron agent with
  `platform="cron"`, which `pre_llm_call` passes and `session_attendance`
  records), a delegated child (`platform="subagent"`, or `subagent_start`), or
  a single-query `hermes chat -q` process:
  - grant-covered: a push to the literal remote `origin` whose every
    destination is spelled `<src>:refs/heads/<prefix>...` with no force;
    `gh pr create --head <prefix>...` as a command of its own, without
    `--repo` or `--label`, at most one per session; `gh pr comment <URL>`
    (or `<n> --repo <owner>/<name>`) on a PR this profile's gate recorded as
    opened, with a body that is no bot command. Allowed with the grant on;
    refused with a hand-off message while it is off, and always in a
    delegated child, which does not carry the grant.
  - always refused, whatever the grant says: force pushes and remote ref
    deletion, a push anywhere but `origin`'s prefixed branches, merges and
    merge triggers, any other PR or repository write, push options.
  - refused as unqualified: a push or PR that does not name its destination.
    The hook cannot know which branch is checked out when the shell runs, and
    `remote.<name>.push` can remap a bare branch name.
  - refused as unclassified (fail closed): anything the tables below do not
    know, and every form that carries a command or configuration into git or
    gh (`-c`, `GIT_*`/`GH_*`/`PATH` assignments, `--upload-pack`, `ext::`,
    `rebase -x`, a `$` word, a function or alias named git or gh).

Everywhere, attended or not: a command that would turn the grant on or off,
or that names its store, is refused.

What this is, stated plainly: a gate that holds a cooperating model against
its own mistakes and against naive injected instructions. It is not a boundary
against a model that sets out to evade it -- a script file, a persistent-shell
function defined under another name, an HTTP client with a token, or an MCP
tool this gate does not name all reach the forge without passing here. The
residuals are listed in `docs/PR-DELIVERY-GRANT.md`.

The lexer is this module's own: shell-aware `shlex` with `#` NOT a comment
character (bash does not end a word at `a#b`, and over-reading a real comment
is the fail-closed direction). Only `git` and `gh` are recognized forge CLIs.
"""

from __future__ import annotations

import ast
import fnmatch
import hashlib
import io
import json
import os
import re
import shlex
import threading
import tokenize
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from . import pr_delivery
from .consistency_trigger import _edit_targets
from .tools.lsp_nav_tool import _workspace_root
from .hooks.nudge_budget import session_is_delegated
from .hooks.session_attendance import UNATTENDED_APPROVAL_PLATFORMS, is_single_query_session, session_platform

TERMINAL_TOOL: Final = "terminal"
CODE_TOOL: Final = "execute_code"
# Hermes registers `process_manage`; `process` is its legacy alias (tools/calls.py `_LEGACY_TOOL_ALIASES`).
PROCESS_TOOL: Final = "process_manage"
PROCESS_TOOLS: Final = frozenset({PROCESS_TOOL, "process"})
# The Tool Search bridge: Hermes peels it before the hook, but a raw one is read as the tools it carries.
BRIDGE_TOOL: Final = "tool_call"
# Over this size a command naming git or gh is refused unread: the lexer is quadratic on one long token.
_MAX_READ_CHARS: Final = 256 * 1024
FILE_TOOLS: Final = frozenset({"write_file", "patch"})

# Command classes.
LOCAL: Final = "local"
PUSH_BOT_BRANCH: Final = "push_bot_branch"
OPEN_PR: Final = "open_pr"
COMMENT_OWN_PR: Final = "comment_own_pr"
FORCE_PUSH: Final = "force_push_or_ref_delete"
PUSH_OUTSIDE: Final = "push_outside_bot_branches"
FORGE_MERGE: Final = "merge"
OTHER_PR_OR_REPO: Final = "other_pr_or_repository_write"
UNQUALIFIED: Final = "destination_not_named"
UNCLASSIFIED: Final = "unclassified"
NOT_GOVERNED: Final = "not_governed_by_this_gate"

GRANT_COVERED: Final = frozenset({PUSH_BOT_BRANCH, OPEN_PR, COMMENT_OWN_PR})
# Most severe first: a command's class is its worst segment's.
_SEVERITY: Final = (
    FORCE_PUSH, FORGE_MERGE, PUSH_OUTSIDE, OTHER_PR_OR_REPO, UNCLASSIFIED, UNQUALIFIED,
    OPEN_PR, COMMENT_OWN_PR, PUSH_BOT_BRANCH, NOT_GOVERNED, LOCAL,
)
_DESCRIPTIONS: Final[Mapping[str, str]] = {
    FORCE_PUSH: "a force push or a remote branch deletion",
    FORGE_MERGE: "a merge, or a command that asks a bot to merge",
    PUSH_OUTSIDE: "a push to anything but a branch under the bot's prefix on origin",
    OTHER_PR_OR_REPO: "a change to a pull request this bot did not open, or to the repository itself",
    UNQUALIFIED: "a push or pull-request command that does not name its destination",
    UNCLASSIFIED: "a command whose forge effect OMH cannot read",
    PUSH_BOT_BRANCH: "a push of the bot's work branch",
    OPEN_PR: "opening a pull request",
    COMMENT_OWN_PR: "a comment on the bot's own pull request",
}

# Session kinds where nobody answers: the host's programmatic platforms, cron,
# and a delegated child's own platform.
UNATTENDED_PLATFORMS: Final = UNATTENDED_APPROVAL_PLATFORMS | frozenset({"cron", "subagent"})

_MAX_DEPTH: Final = 3
_SEPARATORS: Final = frozenset({"&&", "||", "|", "|&", ";", ";;", ";&", ";;&", "&", "(", ")"})
_REDIRECT: Final = re.compile(r"^&?[<>]+[&|]?$")
_OPERATOR_RUN: Final = re.compile(r"^[();<>|&]+$")
_SHELLS: Final = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish"})
# A shell's own words, up to its script: options whose value is the next word, words that say nothing
# about stdin, words that make it read commands from there, and a script file written out.
_SHELL_VALUE_OPTION: Final = re.compile(r"[-+][^\WoO]*[oO]\w*|--(?:rcfile|init-file|emulate)")
_SHELL_PLAIN_WORD: Final = re.compile(r"-[aefilnuvx]*o?|pipefail")
_SHELL_STDIN_WORD: Final = re.compile(r"[-+][^\Ws]*s\w*|(?:\S*/|shin_?)?stdin|/dev/fd/\S*|/proc/\S*", re.IGNORECASE)
_SHELL_SCRIPT: Final = re.compile(r"[\w~./][\w~./+@-]*\.(?:ba|z|k|da)?sh")
# Transparent wrappers: the command after them is the command. Each maps to
# the options that take a separate value.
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
_UNREADABLE_WRAPPER_OPTIONS: Final[Mapping[str, frozenset[str]]] = {"env": frozenset({"-S", "--split-string", "-P"})}
_RELOCATING_WRAPPER_OPTIONS: Final[Mapping[str, frozenset[str]]] = {
    "env": frozenset({"-C", "--chdir"}), "sudo": frozenset({"-D", "--chdir"}),
}
_ASSIGNMENT: Final = re.compile(r"^([A-Za-z_][A-Za-z_0-9]*)(\+?=)(.*)$", re.DOTALL)
# Variables that redirect or reprogram git or gh: their `-c`, `--repo` and
# `--exec-path` in another spelling.
# Plus the variables git, gh or a pager they start read as a program to run
# (git(1) ENVIRONMENT and git-var(1): EDITOR, VISUAL, PAGER, SSH_ASKPASS, the
# GIT_* family incl. GIT_EDITOR, GIT_SEQUENCE_EDITOR, GIT_ASKPASS, GIT_SSH,
# GIT_SSH_COMMAND, GIT_PAGER, GIT_EXTERNAL_DIFF, GIT_PROXY_COMMAND; gh's
# environment help: GH_EDITOR, GH_BROWSER, GH_PAGER, BROWSER; less(1):
# LESS, LESSOPEN, LESSCLOSE, LESSKEY*; man(1): MANPAGER).
_ENV_NAMES: Final = (
    r"GIT_\w*|GH_\w*|GITHUB_\w*|PATH|HOME|XDG_CONFIG_HOME|LD_PRELOAD|DYLD_INSERT_LIBRARIES|"
    r"EDITOR|VISUAL|PAGER|MANPAGER|LESS\w*|SSH_ASKPASS|BROWSER"
)
_FORGE_ENV: Final = re.compile(rf"^(?:{_ENV_NAMES})$", re.IGNORECASE)
_SAFE_EDITOR_VARS: Final = frozenset({"editor", "visual", "git_editor", "git_sequence_editor", "gh_editor"})
_SAFE_EDITOR_VALUES: Final = frozenset({"true", ":", "/bin/true", "/usr/bin/true"})
_SAFE_PAGER_VARS: Final = frozenset({"pager", "git_pager", "gh_pager", "manpager"})
_SAFE_PAGER_VALUES: Final = frozenset({"", "cat", "/bin/cat", "/usr/bin/cat"})
_DECLARERS: Final = frozenset({"export", "declare", "typeset", "readonly", "local", "set", "setx"})
# Marks in a command word that a shell resolves before it runs it: POSIX
# expansion and quoting, cmd.exe's `^` escape and `%VAR%`, PowerShell's backtick.
_HIDING_MARKS: Final = "$\\'\"^%`"
# PowerShell's environment assignment (`$env:GH_REPO = ...`), the twin of `GH_REPO=...`.
_POWERSHELL_ENV: Final = re.compile(rf"^\$?env:(?:{_ENV_NAMES})\b", re.IGNORECASE)
_WINDOWS_EXECUTABLE: Final = re.compile(r"\.(?:exe|cmd|bat|com)$", re.IGNORECASE)
# A backslash before a letter or digit: a Windows path, which the POSIX lexer
# would read as escapes (`C:\Program Files\Git\cmd\git.exe` loses every one).
_WINDOWS_PATH_BACKSLASH: Final = re.compile(r"\\[A-Za-z0-9]")
_DEFINERS: Final = frozenset({"alias", "function", "unalias", "unset", "hash"})

# A pattern rather than a ("git", ...) literal: INVARIANT 3 reads such a tuple as a git argv.
_FORGE_CLI: Final = re.compile(r"^(?:git|gh)$")
_FORGE_WORD: Final = re.compile(r"\b(?:git|gh)\b", re.IGNORECASE)
_FORGE_VERB: Final = re.compile(
    r"\b(?:push|merge|pr|api|repo|release|secret|variable|label|workflow|ruleset|send-pack|config|remote)\b",
    re.IGNORECASE,
)
_EXEC_CARRIERS: Final = ("--upload-pack", "--receive-pack", "--exec", "--extcmd", "--open-files-in-pager")
_EXEC_URL: Final = re.compile(r"(?:^|[:=])(?:ext|fd)::", re.IGNORECASE)

# git ------------------------------------------------------------------------
_GIT_GLOBAL_VALUE: Final = frozenset({"-C", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--list-cmds"})
_GIT_GLOBAL_BOOL: Final = frozenset({
    "-p", "--paginate", "-P", "--no-pager", "--bare", "--no-replace-objects", "--literal-pathspecs",
    "--glob-pathspecs", "--noglob-pathspecs", "--icase-pathspecs", "--no-optional-locks", "--no-advice",
    "--html-path", "--man-path", "--info-path", "--version", "--help", "-h",
})
# Subcommands that change nothing on a remote and run nothing they are handed.
# `push`, `config`, `remote`, `rebase`, `bisect`, `submodule` are read on their
# own; any name not here (an alias, `lfs`, `send-email`, `difftool`) is unclassified.
_GIT_LOCAL: Final = frozenset({
    "add", "am", "annotate", "apply", "archive", "blame", "branch", "bundle", "cat-file", "check-attr",
    "check-ignore", "check-mailmap", "check-ref-format", "checkout", "cherry", "cherry-pick", "clean",
    "clone", "column", "commit", "commit-graph", "commit-tree", "count-objects", "describe",
    "diff", "diff-files", "diff-index", "diff-tree", "fetch", "for-each-ref", "format-patch",
    "fsck", "gc", "grep", "hash-object", "help", "init", "interpret-trailers", "log", "ls-files",
    "ls-remote", "ls-tree", "maintenance", "merge", "merge-base", "merge-file", "mktag",
    "mktree", "mv", "name-rev", "notes", "pack-refs", "prune", "pull", "range-diff", "read-tree", "reflog",
    "repack", "replace", "request-pull", "rerere", "reset", "restore", "rev-list", "rev-parse",
    "revert", "rm", "shortlog", "show", "show-branch", "show-ref", "sparse-checkout", "stash", "status",
    "stripspace", "switch", "symbolic-ref", "tag", "unpack-file", "update-index", "update-ref", "var",
    "verify-commit", "verify-pack", "verify-tag", "version", "whatchanged", "worktree", "write-tree",
})
_GIT_CONFIG_READ_SUBCOMMANDS: Final = frozenset({"get", "list"})
_GIT_CONFIG_WRITE_SUBCOMMANDS: Final = frozenset({"set", "unset"})
_GIT_CONFIG_READ_FLAGS: Final = frozenset({"--get", "--get-all", "--get-regexp", "--get-urlmatch", "-l", "--list",
                                           "--get-color", "--get-colorbool"})
_GIT_CONFIG_WRITE_FLAGS: Final = frozenset({"--add", "--replace-all", "--unset", "--unset-all", "--all"})
_GIT_CONFIG_BOOL_FLAGS: Final = frozenset({
    "--local", "--global", "--worktree", "--system", "--name-only", "--show-origin", "--show-scope",
    "--includes", "--no-includes", "-z", "--null", "--bool", "--int", "--bool-or-int", "--bool-or-str",
    "--path", "--expiry-date", "--fixed-value", "--no-type", "--append",
})
_GIT_CONFIG_VALUE_FLAGS: Final = frozenset({"-t", "--type", "--default", "--value", "--comment"})
_GIT_CONFIG_FILE_FLAGS: Final = frozenset({"-f", "--file", "--blob"})
_GIT_CONFIG_SAFE_KEYS: Final = frozenset({"user.name", "user.email"})
_GIT_REMOTE_READ_VERBS: Final = frozenset({"show", "get-url"})
_PUSH_LONG_BOOL: Final = frozenset({
    "--set-upstream", "--quiet", "--verbose", "--progress", "--no-progress", "--no-verify", "--verify",
    "--atomic", "--no-atomic", "--porcelain", "--thin", "--no-thin", "--ipv4", "--ipv6", "--no-signed",
    "--no-force-with-lease", "--no-recurse-submodules", "--no-follow-tags",
})
_PUSH_LONG_OPTIONAL_VALUE: Final = frozenset({"--signed", "--recurse-submodules"})
_FORCE_LONG: Final = frozenset({"--force", "--force-with-lease", "--force-if-includes", "--delete", "--mirror", "--prune"})
_WIDE_LONG: Final = frozenset({"--all", "--branches", "--tags", "--follow-tags"})
_NOT_LITERAL: Final = re.compile(r"[$`*?\[\\~^%\s'\"]|\.\.|@\{")
_PUSH_REMOTE: Final = "origin"

# gh -------------------------------------------------------------------------
_GH_READ_ONLY_GROUPS: Final = frozenset({"--version", "version", "status", "search"})
_GH_READ_VERBS: Final = frozenset({"view", "list", "status", "checks", "diff", "checkout", "get", "check",
                                   "download", "clone", "watch", "set-default"})
_GH_PR_MUTATIONS: Final = frozenset({"edit", "close", "reopen", "ready", "review", "lock", "unlock",
                                     "update-branch", "revert"})
_GH_REPO_GROUPS: Final = frozenset({"repo", "secret", "variable", "label", "workflow", "release", "ruleset",
                                    "cache", "deploy-key"})
_GH_NOT_GOVERNED_GROUPS: Final = frozenset({"issue", "run"})
# Owner call (2026-11-24): these verbs of the otherwise ungoverned groups are
# never run unattended. `issue develop` creates a branch on the forge.
_GH_GOVERNED_VERBS: Final[Mapping[str, frozenset[str]]] = {
    "run": frozenset({"rerun", "cancel", "delete"}),
    "issue": frozenset({"delete", "transfer", "develop"}),
}


def _aliases(*pairs: tuple[str, str]) -> dict[str, str]:
    """Each spelling of a gh flag mapped to one canonical name, so the last value wins as in gh."""
    table: dict[str, str] = {}
    for short, long in pairs:
        table[short] = long
        table[long] = long
    return table


_GH_PR_CREATE_VALUE: Final = _aliases(
    ("-t", "--title"), ("-b", "--body"), ("-F", "--body-file"), ("-B", "--base"), ("-H", "--head"),
    ("-a", "--assignee"), ("-l", "--label"), ("-m", "--milestone"), ("-p", "--project"), ("-r", "--reviewer"),
    ("-T", "--template"), ("-R", "--repo"), ("--recover", "--recover"),
)
_GH_PR_CREATE_BOOL: Final = _aliases(
    ("-d", "--draft"), ("-f", "--fill"), ("--fill-first", "--fill-first"), ("--fill-verbose", "--fill-verbose"),
    ("--no-maintainer-edit", "--no-maintainer-edit"), ("--dry-run", "--dry-run"),
)
_GH_PR_COMMENT_VALUE: Final = _aliases(("-b", "--body"), ("-F", "--body-file"), ("-R", "--repo"))
_GH_PR_COMMENT_BOOL: Final = _aliases(("--edit-last", "--edit-last"), ("--create-if-none", "--create-if-none"),
                                      ("--yes", "--yes"))
_GH_API_VALUE: Final = _aliases(
    ("-X", "--method"), ("-f", "--raw-field"), ("-F", "--field"), ("-H", "--header"), ("--input", "--input"),
    ("-q", "--jq"), ("-t", "--template"), ("--cache", "--cache"), ("-p", "--preview"), ("--hostname", "--hostname"),
)
_GH_API_BOOL: Final = _aliases(("-i", "--include"), ("--paginate", "--paginate"), ("--silent", "--silent"),
                               ("--verbose", "--verbose"), ("--slurp", "--slurp"))
_GH_API_BODY: Final = frozenset({"--raw-field", "--field", "--input"})
_GH_AUTH_STATUS_VALUE: Final = _aliases(("-h", "--hostname"))
_GH_AUTH_STATUS_BOOL: Final = _aliases(("-a", "--active"), ("--no-refresh", "--no-refresh"), ("--help", "--help"))
_MERGE_ENDPOINT: Final = re.compile(r"(?:^|/)(?:merge|merges|auto-merge)(?:$|[/?])", re.IGNORECASE)
# A comment line that is a command to a bot (`/merge`, `@bot merge`, `bors r+`).
_BOT_COMMAND_LINE: Final = re.compile(r"^\W*(?:[/!]|@\S+\s+\S|bors\b)|\b(?:merge|automerge|squash|rebase)\b",
                               re.IGNORECASE)
_PR_NUMBER: Final = re.compile(r"^#?([1-9][0-9]{0,9})$")
_REPO_NAME: Final = re.compile(r"^(?:([A-Za-z0-9.-]+)/)?([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)$")
_DEFAULT_HOST: Final = "github.com"
_GH_LOGIN: Final = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_MAX_HOSTS_YML_BYTES: Final = 65_536

# MCP tools that write to a forge, by the verbs in their names.
_MCP_FORGE_WRITE: Final = re.compile(
    r"merge|push|delete|fork|create_pull_request|update_pull_request|create_or_update_file|create_branch|"
    r"comment|update_issue|review|close|reopen|label|"
    r"create_ref|update_ref|"
    r"create_repository|update_repository", re.IGNORECASE)

# An HTTP client writing to a forge API without gh: the cheap, common shape only.
_HTTP_CLIENTS: Final = frozenset({"curl", "wget", "http", "https", "xh"})
# Shells that take a command in a form this gate cannot read (`-EncodedCommand`).
_WINDOWS_SHELLS: Final = frozenset({"powershell", "pwsh", "cmd"})
_POWERSHELL_PLAIN_OPTIONS: Final = frozenset({"-noprofile", "-nologo", "-noninteractive", "-nop", "-noni"})
_POWERSHELL_VALUE_OPTIONS: Final = frozenset({"-executionpolicy", "-ep", "-ex"})
_SCRIPT_SUFFIX: Final = re.compile(r"\.(?:ps1|bat|cmd)$", re.IGNORECASE)
# Programs that make links (`ln -s .git g`, `mklink /J g .git`, PowerShell `New-Item -ItemType Junction`).
_LINKERS: Final = frozenset({"ln", "mklink", "new-item", "ni", "cp", "mv", "install", "rsync", "tar", "unzip"})
# Programs that only read the files they name.
# `tree` (`-o` writes) and `rg` (`--pre` runs a program) are not on it.
# Programs that cannot run a command or write a file from their arguments or
# environment. Pagers, `find`, `tree`, `rg`, `sed`, `awk`, `xargs`, `sort` and
# anything with an output-file or preprocessor option are not on it.
_READERS: Final = frozenset({"cat", "head", "tail", "ls", "stat", "wc", "grep", "egrep", "fgrep"})
_GREP_READERS: Final = frozenset({"grep", "egrep", "fgrep"})
_COMMENT_TAIL_UNSAFE: Final = frozenset("\"'`\\$<>;|&()\n\r")
_SAFE_SUBST_INNER_UNSAFE: Final = frozenset("()'\"\\$`<>;|&\n\r")
_SAFE_SUBST_OUTER_COMMANDS: Final = frozenset({"echo", "printf"})
_SUBST_PLACEHOLDER: Final = "omh_subst_value"
_SAFE_PURE_PYTHON_BUILTINS: Final = frozenset({
    "abs", "all", "any", "bin", "bool", "chr", "dict", "divmod", "enumerate", "float", "frozenset",
    "hex", "int", "len", "list", "oct", "ord", "pow", "print", "range", "repr", "reversed", "round",
    "set", "str", "sum", "tuple", "zip",
})
_ALLOWED_PURE_PYTHON_AST: Final = (
    ast.Module, ast.Expr, ast.Assign, ast.AugAssign, ast.AnnAssign, ast.If, ast.For, ast.While,
    ast.Break, ast.Continue, ast.Pass, ast.Name, ast.Load, ast.Store, ast.Constant, ast.JoinedStr,
    ast.FormattedValue, ast.List, ast.Tuple, ast.Set, ast.Dict, ast.ListComp, ast.SetComp, ast.DictComp,
    ast.GeneratorExp, ast.comprehension, ast.Subscript, ast.Slice, ast.Starred, ast.IfExp, ast.NamedExpr,
    ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.operator, ast.unaryop, ast.boolop, ast.cmpop,
    ast.Call, ast.keyword,
)
# A variable that makes a reader (or a pager it starts) run something, anywhere on the line.
_READER_ENV: Final = re.compile(r"\b(?:LESS\w*|PAGER|GIT_PAGER|MANPAGER|MORE|GREP_\w*|LS_\w*)\b")
_FORGE_API_HOST: Final = re.compile(r"api\.github\.com|/api/v3/|/api/graphql", re.IGNORECASE)
_WRITE_METHOD: Final = re.compile(r"\b(?:PUT|POST|PATCH|DELETE)\b|--data|(?:^|\s)-d\b|--json|--form", re.IGNORECASE)

# A forge credential named or read: a token variable, gh's host file, git's credential store.
_CREDENTIAL: Final = re.compile(
    r"\b(?:GH_TOKEN|GITHUB_TOKEN|GH_ENTERPRISE_TOKEN|GITHUB_ENTERPRISE_TOKEN)\b|gh/hosts\.yml|\.git-credentials",
    re.IGNORECASE)

# Files git or gh read as configuration (global, XDG, submodules, gh's own).
_FORGE_CONFIG_FILES: Final = frozenset({".gitconfig", ".gitmodules", ".git-credentials", ".gitattributes"})
_FORGE_CONFIG_SUFFIXES: Final = ("git/config", "git/attributes", "gh/config.yml", "gh/hosts.yml",
                                  "github cli/config.yml", "github cli/hosts.yml", "etc/gitconfig",
                                  "git/credentials", ".ssh/config")
# An 8.3 short name of a protected entry: `GIT~1` (.git), `GITCON~1` (.gitconfig),
# `GITMOD~1` (.gitmodules), `GIT-CR~1`, `GITATT~1`, `GITHUB~1` (gh's `GitHub CLI`).
_SHORT_GIT: Final = re.compile(r"^\.?git[^~/]{0,4}~[0-9]+$")
# A store path split to dodge a token match (`'runtime/pr_' + 'delivery'`), or written whole.
_STORE_PATH: Final = re.compile(r"runtime/+pr_(?:delivery|['\"])", re.IGNORECASE)

# The grant's command and store, as tokens.
_GRANT_GROUP: Final = "capability-policy"
_GRANT_COMMAND: Final = "pr-delivery"
_STORE_GLOB: Final = frozenset("*?[{")
_STORE_DIR: Final = pr_delivery.STORE_DIRNAME
_GLOB_CLASS: Final = re.compile(r"\[[^\]]*\]")  # a `[...]` class: its letters are alternatives, not literals
_RUNTIME_DIR: Final = "runtime"  # the store's parent, `<omh_home>/runtime/pr_delivery`
# A command naming one of these is near the store, so a bare glob in it may expand to the store (folded, lowercase).
# Matched at identifier/path boundaries rather than raw substrings so unrelated names like
# `.omh-benchmark-answer.json` or `test_runtime.py` do not flag every `*` in the command, while
# shell separators (`;`, `&&`, `"${OMH_HOME}"`, `${OMH_HOME}/*/*`) still match.
_NEAR_STORE_RE: Final = re.compile(r"(?<![a-z0-9_.-])(?:\.omh|omh_home|runtime)(?![a-z0-9_.-])")
_OMH_HOME_RE: Final = re.compile(r"(?<![a-z0-9_.-])omh_home(?![a-z0-9_.-])")
_ANCHOR_UNSAFE_MARK: Final = frozenset("*?[{}$%`()")
_SYMLINK_COMMANDS: Final = frozenset({"ln", "mklink", "new-item", "ni"})
_PYTHON_EXEC_RE: Final = re.compile(r"^(?:.*/)?python(?:\d+(?:\.\d+)*)?(?:\.exe)?$", re.IGNORECASE)
_PYTHON_FLAG_WITH_ARG: Final = frozenset({"-W", "-X"})
_PYTHON_SAFE_BOOL_FLAGS: Final = frozenset("bBdEiIOPqSsuvx")
_HEREDOC_SEPARATORS: Final = frozenset({"&&", "||", ";"})
_HEREDOC_FORBIDDEN_OPS: Final = frozenset({"|", "|&", "&", "(", ")", ";;", ";&", ";;&"})
_QUOTED_HEREDOC_RE: Final = re.compile(
    r"""^(?P<head>[^\n|&;<>]*?)(?P<op><<-?)[ \t]*(?:(?P<q>['"])(?P<tag1>[A-Za-z_][A-Za-z0-9_]*)(?P=q)|\\(?P<tag2>[A-Za-z_][A-Za-z0-9_]*))(?P<tail>[^\n]*)$"""
)
_SINGLE_CHAR_CLASS: Final = re.compile(r"\[([a-z0-9_])\]")
_MIN_STORE_GLOB_STEM: Final = 3

_BLOCK_SUFFIX: Final = "A blocked call did not run."


class _Context:
    """What one classification reads besides the command: the grant's prefix, the bot's PRs, and gh login."""

    def __init__(self, prefix: str, opened: frozenset[tuple[str, int]], gh_login: str = "",
                 upstreams: frozenset[str] = frozenset()) -> None:
        self.prefix = prefix
        self.opened = opened
        self.gh_login = gh_login.strip().lower()
        # `github.com/<owner>/<name>` the person recorded with `on --upstream`: the only `--repo` a fork PR may name.
        self.upstreams = upstreams
        self.pr_head = ""
        self.pr_creates = 0
        self.segments = 0
        self.line = ""
        self.has_pipe_or_out_redirect = False
        self.relocated = False
        self.trigger_class = LOCAL
        self.trigger = ""

    def note(self, forge_class: str, trigger: str) -> str:
        """Record the highest-severity refusal trigger observed during classification."""
        if forge_class not in (LOCAL, NOT_GOVERNED) and trigger:
            if (
                _SEVERITY.index(forge_class) < _SEVERITY.index(self.trigger_class)
                or (forge_class == self.trigger_class and not self.trigger)
            ):
                self.trigger_class = forge_class
                self.trigger = trigger
        return forge_class


_URL_USERINFO = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)[^/\s@]+@")


def _safe_label(text: str, limit: int = 32) -> str:
    """Short, redacted, quote-free label safe to include in a refusal message."""
    cleaned = _URL_USERINFO.sub(r"\1[redacted]@", str(text or ""))
    cleaned = pr_delivery.redact_command(cleaned)
    cleaned = "".join(ch if ch.isprintable() and ch not in "'\"`" else " " for ch in cleaned)
    cleaned = " ".join(cleaned.split())
    if not cleaned:
        return "<redacted>"
    return cleaned if len(cleaned) <= limit else f"{cleaned[:limit - 3]}..."


def _is_safe_helper_assignment(name: str, op: str, value: str, *, has_command: bool) -> bool:
    """Exact no-op editor/pager overrides for a single command (never bare, append, or export)."""
    if not has_command or op != "=":
        return False
    lowered = name.lower()
    if lowered in _SAFE_EDITOR_VARS:
        return value in _SAFE_EDITOR_VALUES
    if lowered in _SAFE_PAGER_VARS:
        return value in _SAFE_PAGER_VALUES
    return False


def _has_pipe_or_output_redirect(tokens: list[str]) -> bool:
    return any(_OPERATOR_RUN.fullmatch(tok) and (">" in tok or ("|" in tok and tok != "||")) for tok in tokens)


def _is_command_lookup(words: list[str]) -> bool:
    """POSIX `command -v` / `command -V` inspects a single name without executing it."""
    if not words or _basename(words[0]).lower() != "command":
        return False
    lookup = False
    index = 1
    while index < len(words):
        token = words[index]
        if token == "--":
            index += 1
            break
        if not token.startswith("-") or token == "-":
            break
        if token.startswith("--") or not set(token[1:]) <= {"p", "v", "V"}:
            return False
        if "v" in token[1:] or "V" in token[1:]:
            lookup = True
        index += 1
    # Only a single lookup operand (`command -v zsh`, not `command -v git push`).
    return lookup and len(words) - index == 1


def _printf_v_target(words: list[str]) -> tuple[bool, str]:
    """Return ``(uses_v, target_var)`` when ``printf`` uses Bash's ``-v <var>`` option."""
    if not words or _basename(words[0]).lower() != "printf":
        return False, ""
    index = 1
    while index < len(words):
        token = words[index]
        if token == "--" or (not token.startswith("-") or token == "-"):
            return False, ""
        if "v" in token[1:]:
            v_pos = token.index("v", 1)
            attached = token[v_pos + 1:]
            if attached:
                return True, attached
            target = words[index + 1] if index + 1 < len(words) else ""
            return True, target
        index += 1
    return False, ""


def _split_single_line_comment(command: str) -> str | None:
    """Return the command before a plain unquoted trailing `# comment`, else None."""
    command = command.rstrip("\r\n")
    if not command or "\n" in command or "\r" in command or "$'" in command:
        return None
    in_single = False
    in_double = False
    escaped = False
    at_word_start = True
    for index, ch in enumerate(command):
        if escaped:
            escaped = False
            at_word_start = False
            continue
        if in_single:
            if ch == "'":
                in_single = False
            at_word_start = False
            continue
        if ch == "\\":
            escaped = True
            at_word_start = False
            continue
        if in_double:
            if ch == '"':
                in_double = False
            at_word_start = False
            continue
        if ch == "'":
            in_single = True
            at_word_start = False
        elif ch == '"':
            in_double = True
            at_word_start = False
        elif ch in " \t":
            at_word_start = True
        elif ch == "#" and at_word_start:
            prefix = command[:index].rstrip()
            tail = command[index + 1:]
            if not prefix or any(mark in tail for mark in _COMMENT_TAIL_UNSAFE):
                return None
            return prefix
        else:
            at_word_start = False
    return None


def _extract_safe_substitutions(command: str) -> tuple[str, list[str]] | None:
    """Replace simple single-line `$(...)` outside single quotes with a placeholder; None if unsafe."""
    command = command.rstrip("\r\n")
    if not command or "\n" in command or "\r" in command or "`" in command or "<(" in command or ">(" in command or "$'" in command:
        return None
    out: list[str] = []
    inners: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    index = 0
    length = len(command)
    while index < length:
        ch = command[index]
        if escaped:
            out.append(ch)
            escaped = False
            index += 1
            continue
        if in_single:
            out.append(ch)
            if ch == "'":
                in_single = False
            index += 1
            continue
        if ch == "\\":
            out.append(ch)
            escaped = True
            index += 1
            continue
        if ch == '"' and not in_double:
            in_double = True
            out.append(ch)
            index += 1
            continue
        if ch == '"' and in_double:
            in_double = False
            out.append(ch)
            index += 1
            continue
        if ch == "'" and not in_double:
            in_single = True
            out.append(ch)
            index += 1
            continue
        if ch == "$":
            # Fail closed on any expandable `$` outside single quotes other than plain `$(...)`,
            # including `${...}` (which can hold nested double quotes in Bash) and `$VAR`.
            if index + 1 >= length or command[index + 1] != "(":
                return None
            end = command.find(")", index + 2)
            if end < 0:
                return None
            inner = command[index + 2:end]
            if not inner.strip() or any(mark in inner for mark in _SAFE_SUBST_INNER_UNSAFE):
                return None
            inners.append(inner.strip())
            out.append(_SUBST_PLACEHOLDER)
            index = end + 1
            continue
        out.append(ch)
        index += 1
    rewritten = "".join(out)
    if in_single or in_double or escaped or not inners or "$(" in rewritten:
        return None
    return rewritten, inners


def _gh_hosts_path() -> Path:
    config_dir = os.environ.get("GH_CONFIG_DIR", "").strip()
    if config_dir:
        return Path(config_dir).expanduser() / "hosts.yml"
    if os.name == "nt":
        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            return Path(appdata) / "GitHub CLI" / "hosts.yml"
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "gh" / "hosts.yml"


_GH_HOSTS_CACHE_LOCK = threading.Lock()
_GH_HOSTS_CACHE: dict[tuple[str, str], tuple[tuple[int, int, int, int], str]] = {}


def _gh_authenticated_login(host: str = _DEFAULT_HOST) -> str:
    """Read the active `user:` for ``host`` from gh's local hosts.yml. Never raises; never reads tokens."""
    target = host.strip().lower()
    try:
        path = _gh_hosts_path()
        st = path.stat()
        if st.st_size > _MAX_HOSTS_YML_BYTES:
            return ""
        sig = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
        cache_key = (str(path), target)
        with _GH_HOSTS_CACHE_LOCK:
            cached = _GH_HOSTS_CACHE.get(cache_key)
            if cached is not None and cached[0] == sig:
                return cached[1]
        text = path.read_text(encoding="utf-8")
    except (OSError, RuntimeError, ValueError, UnicodeDecodeError):
        return ""
    login = ""
    in_host = False
    child_indent: int | None = None
    for raw_line in text.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        stripped = raw_line.strip()
        if indent == 0:
            key = stripped.split(":", 1)[0].strip().strip("'\"").lower()
            in_host = key == target and ":" in stripped
            child_indent = None
            continue
        if not in_host:
            continue
        if child_indent is None:
            child_indent = indent
        if indent == child_indent and stripped.startswith("user:"):
            value = stripped.split(":", 1)[1].split("#", 1)[0].strip().strip("'\"")
            login = value.lower() if _GH_LOGIN.match(value) else ""
            break
    with _GH_HOSTS_CACHE_LOCK:
        if len(_GH_HOSTS_CACHE) >= 8:
            _GH_HOSTS_CACHE.clear()
        _GH_HOSTS_CACHE[cache_key] = (sig, login)
    return login


def _has_expandable_dollar(command: str) -> bool:
    """Whether ``command`` contains a ``$`` outside single-quoted literals (where shells expand variables)."""
    in_single = False
    in_double = False
    escaped = False
    for ch in command:
        if escaped:
            escaped = False
            continue
        if in_single:
            if ch == "'":
                in_single = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if in_double:
            if ch == '"':
                in_double = False
            elif ch == "$":
                return True
            continue
        if ch == "'":
            in_single = True
        elif ch == '"':
            in_double = True
        elif ch == "$":
            return True
    return False


def nobody_can_answer(session_id: object, *, omh_home: str = "") -> bool:
    """This gate's own unattended predicate: wider than the ask rules', because cron is held here."""
    if session_is_delegated(session_id, omh_home=omh_home):
        return True
    if is_single_query_session(session_id):
        return True
    return session_platform(session_id) in UNATTENDED_PLATFORMS


def _delegated(session_id: object, *, omh_home: str = "") -> bool:
    return session_is_delegated(session_id, omh_home=omh_home) or session_platform(session_id) == "subagent"


def _tokens(command: str) -> list[str]:
    """Shell-aware tokens, `#` included as an ordinary character; `[]` when it will not tokenize."""
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:
        return []


def _segments(tokens: list[str]) -> list[list[str]]:
    """Command segments, with redirections and their targets removed."""
    segments: list[list[str]] = [[]]
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if token in _SEPARATORS or (_OPERATOR_RUN.match(token) and not _REDIRECT.match(token)):
            # `punctuation_chars` joins a run of operators into one token
            # (`;(`, `&&(`, `);`): every such run ends a command.
            segments.append([])
            continue
        if _REDIRECT.match(token):
            if segments[-1] and segments[-1][-1].isdigit():
                segments[-1].pop()
            index += 1  # the redirection's target
            continue
        segments[-1].append(token)
    return [segment for segment in segments if segment]


def _worst(classes: list[str]) -> str:
    return min(classes, key=_SEVERITY.index) if classes else LOCAL


# A deliberately small command language. Match at the current raw offset, never
# search for a flag inside another value, and never join shell continuations.
_CREATE_FIELD = re.compile(
    r" +(?:(--draft)|(--head|--repo|--base|--title) +([a-zA-Z0-9_./:~-]+|'[a-zA-Z0-9_./: ,()-]+'))"
)
_LITERAL_BODY = re.compile(r" +--body +'([^'\\$\x00-\x09\x0b-\x1f\x7f]+)'")


def _literal_create(command: str) -> bool:
    """Prove one final literal body in the raw Bash grammar, before shlex."""
    start = "gh pr create"
    if not command.startswith(start):
        return False
    pos = len(start)
    seen: set[str] = set()
    while field := _CREATE_FIELD.match(command, pos):
        flag = field[1] or field[2]
        if flag in seen or (field[3] and field[3].strip("'").startswith(("-", "~"))):
            return False
        seen.add(flag)
        pos = field.end()
    match = _LITERAL_BODY.fullmatch(command, pos)
    if not match or "--head" not in seen:
        return False
    body = match[1]
    if not (body.startswith("#") or "`" in body or "\n" in body):
        return False
    if not body.replace("\n", "").isprintable() or re.match(r"-\S", body):
        return False
    if any(mark in body for mark in ("<(", ">(", "<<")):
        return False
    return _tokens(command) == [*_tokens(command[:pos]), "--body", body]


def _local_bash(task_id: object) -> bool:
    if not isinstance(task_id, str) or not task_id or os.name != "posix":
        return False
    try:
        from terminal_backends.local import _find_bash
        from tools.terminal_tool import _planned_backends

        return _planned_backends(task_id) == {"local"} and _find_bash() in ("/bin/bash", "/usr/bin/bash")
    except (ImportError, AttributeError, OSError, RuntimeError, TypeError, ValueError, LookupError):
        return False


def _classify_with_trigger(
    command: object,
    *,
    literal: bool = False,
    prefix: str,
    opened: frozenset[tuple[str, int]] = frozenset(),
    gh_login: str = "",
    upstreams: frozenset[str] = frozenset(),
) -> tuple[str, str]:
    """Return `(forge_class, trigger_label)` for one command line."""
    context = _Context(prefix, opened, gh_login=gh_login, upstreams=upstreams)
    result = _standalone(command, context, literal)
    if result in (LOCAL, NOT_GOVERNED):
        return result, ""
    trigger = context.trigger if context.trigger_class == result else ""
    return result, trigger or _DESCRIPTIONS.get(result, result)


def _standalone(command: object, context: _Context, literal: bool) -> str:
    result = _classify(command, context, 0, literal=literal)
    if result == OPEN_PR and (context.pr_creates != 1 or context.segments != 1):
        # One PR, as a command of its own: nothing else in the line can print
        # into its output, and a loop cannot open many.
        result = context.note(UNCLASSIFIED, "gh pr create combined with other commands")
    return result


def classify_command(
    command: object,
    *,
    prefix: str,
    opened: frozenset[tuple[str, int]] = frozenset(),
    gh_login: str = "",
    upstreams: frozenset[str] = frozenset(),
) -> str:
    """The forge class of one command line. Pure; reads no file."""
    return _classify_with_trigger(command, prefix=prefix, opened=opened, gh_login=gh_login, upstreams=upstreams)[0]


def _classify(command: object, context: _Context, depth: int, *, literal: bool = False) -> str:
    if not isinstance(command, str) or not command.strip():
        return LOCAL
    if depth > _MAX_DEPTH:
        return context.note(UNCLASSIFIED, "nested command depth limit")
    if len(command) > _MAX_READ_CHARS and _FORGE_WORD.search(command):
        return context.note(UNCLASSIFIED, "command exceeds 256 KB limit")
    literal = literal and _literal_create(command)
    command = _join_continuations(command)
    mentions_forge = _FORGE_WORD.search(command.replace("\\", "/")) is not None
    cred_match = _CREDENTIAL.search(command)
    if cred_match is not None:
        return context.note(UNCLASSIFIED, f"forge credential reference ({_safe_label(cred_match.group(0))})")
    if mentions_forge and not literal and ("`" in command or "$(" in command or "<(" in command or ">(" in command):
        extracted = _extract_safe_substitutions(command)
        if extracted is not None:
            rewritten, inners = extracted
            rewritten_tokens = _tokens(rewritten)
            outer_ok = (
                bool(rewritten_tokens)
                and not _has_pipe_or_output_redirect(rewritten_tokens)
                and not any(_REDIRECT.match(tok) for tok in rewritten_tokens)
            )
            if outer_ok:
                for seg in _segments(rewritten_tokens):
                    if not any(_SUBST_PLACEHOLDER in tok for tok in seg):
                        continue
                    seg_assigns, seg_words = _split_assignments(seg)
                    if (
                        seg_assigns
                        or not seg_words
                        or _SUBST_PLACEHOLDER in seg_words[0]
                        or _basename(seg_words[0]).lower() not in _SAFE_SUBST_OUTER_COMMANDS
                        or _printf_v_target(seg_words)[0]
                    ):
                        outer_ok = False
                        break
            if outer_ok:
                inner_blocked = ""
                for inner in inners:
                    probe = _Context(context.prefix, context.opened, gh_login=context.gh_login, upstreams=context.upstreams)
                    inner_cls = _classify(inner, probe, depth + 1)
                    if inner_cls != LOCAL:
                        inner_blocked = probe.trigger or inner_cls
                        break
                if inner_blocked:
                    return context.note(UNCLASSIFIED, f"command substitution ($(...)) containing {inner_blocked}")
                command = rewritten
                mentions_forge = _FORGE_WORD.search(command.replace("\\", "/")) is not None
            else:
                return context.note(UNCLASSIFIED, "command substitution ($(...))")
        else:
            if "`" in command:
                subst_trigger = "backtick command substitution"
            elif "<(" in command or ">(" in command:
                subst_trigger = "process substitution"
            else:
                subst_trigger = "command substitution ($(...))"
            return context.note(UNCLASSIFIED, subst_trigger)
    lines = [command] if literal else command.splitlines()
    if len(lines) > 1 and "<<" in command and mentions_forge:
        # A heredoc's body is lines too, and its extent is not tracked here.
        return context.note(UNCLASSIFIED, "multi-line heredoc beside git/gh")
    whole = _tokens(command)
    if not whole:
        return context.note(UNCLASSIFIED, "unbalanced quote or unparseable syntax") if mentions_forge else LOCAL
    if mentions_forge and _command_word_is_a_windows_path(command):
        return context.note(UNCLASSIFIED, "Windows path command word")
    if mentions_forge and any(token.startswith("#") for token in (whole[:-1] if literal else whole)):
        prefix_cmd = _split_single_line_comment(command)
        if prefix_cmd is not None:
            probe = _Context(context.prefix, context.opened, gh_login=context.gh_login, upstreams=context.upstreams)
            if _classify(prefix_cmd, probe, depth + 1) == LOCAL:
                return LOCAL
        return context.note(UNCLASSIFIED, "shell comment (#) beside git/gh")
    if _defines_forge_function(whole):
        return context.note(UNCLASSIFIED, "shell function named git/gh")
    for index, token in enumerate(whole[:-1]):
        # A here-string or redirection hands its target to the program as input.
        if _REDIRECT.match(token) and (_FORGE_WORD.search(whole[index + 1]) or _configures_forge(whole[index + 1])):
            return context.note(UNCLASSIFIED, "redirection targeting git/gh or forge config")
    segments = _segments(whole)
    if depth == 0:
        context.segments = len(segments) if len(lines) <= 1 else len(segments) + len(lines)
    prev_line = context.line
    prev_pipe_or_out = context.has_pipe_or_out_redirect
    context.line = command
    context.has_pipe_or_out_redirect = _has_pipe_or_output_redirect(whole)
    try:
        classes = [_classify_segment(segment, context, depth, len(lines) <= 1) for segment in segments]
        # The per-line pass catches a push on its own line, which `shlex` reads as
        # more arguments of the line before; a line that does not tokenize alone
        # is inside a quoted string the whole pass already read.
        if len(lines) > 1:
            for line in lines:
                line_tokens = _tokens(line)
                if not line_tokens:
                    continue
                context.line = line
                context.has_pipe_or_out_redirect = _has_pipe_or_output_redirect(line_tokens)
                classes.extend(_classify_segment(segment, context, depth, True) for segment in _segments(line_tokens))
    finally:
        context.line = prev_line
        context.has_pipe_or_out_redirect = prev_pipe_or_out
    return _worst(classes)


def _command_word_is_a_windows_path(command: str) -> bool:
    """Whether some segment's command word, as written, holds a backslash before a letter or digit.

    Only the command word names what runs, so only it is read raw. A
    backslash inside an argument (`--format='%h\\t%s'`, `-m 'fix\\nbody'`) is
    read by Git Bash exactly as the POSIX lexer reads it, and is not refused.
    """
    lexer = shlex.shlex(command, posix=False, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        raw = list(lexer)
    except ValueError:
        return True
    segments: list[list[str]] = [[]]
    for token in raw:
        if token in _SEPARATORS or (_OPERATOR_RUN.match(token) and not _REDIRECT.match(token)):
            segments.append([])
        else:
            segments[-1].append(token)
    return any(_WINDOWS_PATH_BACKSLASH.search(word) for word in map(_raw_command_word, segments) if word)


def _raw_command_word(segment: list[str]) -> str:
    """The token that names what runs, found past assignments and wrappers with `_unwrap`'s option table."""
    index = 0
    while index < len(segment):
        token = segment[index]
        if _ASSIGNMENT.match(token):
            index += 1
            continue
        name = _basename(token.strip("'\"")).lower()
        if name not in _WRAPPERS or (name == "command" and _is_command_lookup(segment[index:])):
            return token
        parsed = _parse_wrapper_options(name, segment[index:])
        if isinstance(parsed, str):
            return ""
        index += parsed[0]
    return ""


def _runs_only_a_script(name: str, args: list[str]) -> bool:
    """`powershell -NoProfile -File x.ps1 ...`, `pwsh x.ps1`, `cmd /c x.bat`: a script file and nothing else."""
    if name == "cmd":
        return len(args) >= 2 and args[0].lower() == "/c" and bool(_SCRIPT_SUFFIX.search(args[1]))
    index = 0
    while index < len(args):
        option = args[index].lower()
        if option in _POWERSHELL_PLAIN_OPTIONS:
            index += 1
        elif option in _POWERSHELL_VALUE_OPTIONS:
            index += 2
        elif option in ("-file", "-f"):
            return index + 1 < len(args) and bool(_SCRIPT_SUFFIX.search(args[index + 1]))
        else:
            return not option.startswith("-") and bool(_SCRIPT_SUFFIX.search(args[index]))
    return False


def _plain_read(name: str, assignments: list[tuple[str, str, str]], line: str) -> bool:
    """A reader on `_READERS` with no assignment in its segment and no reader variable on the line.

    It earns its exception to the protected-path refusal only when clean; grep
    readers also skip the fallback forge-word refusal when unpiped and free of
    expandable `$`.
    """
    return name in _READERS and not assignments and not _READER_ENV.search(line)


def _names_forge_config(word: str) -> bool:
    """A command argument naming `.git` itself, a path under it, or a git or gh config file."""
    value = word.split("=", 1)[-1] if word.startswith("-") else word
    return bool(value) and _configures_forge(value)


def _join_continuations(command: str) -> str:
    """Remove backslash-newlines, as bash does before it reads a word (`g\\<newline>it` is `git`)."""
    return command.replace("\\\r\n", "").replace("\\\n", "")


def _defines_forge_function(tokens: list[str]) -> bool:
    """`git() {...}` or `gh ()`: every later git command in a persistent shell would be that function."""
    for index, token in enumerate(tokens[:-1]):
        if _FORGE_CLI.match(_basename(token).lower()) and tokens[index + 1].startswith("("):
            return True
    return False


def _basename(token: str) -> str:
    """The program a command word names: its last path part, without a Windows `.exe`/`.cmd`/`.bat`/`.com`."""
    name = token.replace("\\", "/").rsplit("/", 1)[-1]
    return _WINDOWS_EXECUTABLE.sub("", name)


def _split_assignments(words: list[str]) -> tuple[list[tuple[str, str, str]], list[str]]:
    assignments: list[tuple[str, str, str]] = []
    index = 0
    while index < len(words):
        match = _ASSIGNMENT.match(words[index])
        if match is None:
            break
        assignments.append((match.group(1), match.group(2), match.group(3)))
        index += 1
    return assignments, words[index:]


def _parse_wrapper_options(name: str, words: list[str]) -> tuple[int, bool] | str:
    """Advance past ``name``'s options; return ``(next_index, relocated)`` or unreadable payload text."""
    value_options, unreadable = _WRAPPERS[name], _UNREADABLE_WRAPPER_OPTIONS.get(name, frozenset())
    relocating = _RELOCATING_WRAPPER_OPTIONS.get(name, frozenset())
    index, relocated = 1, False
    while index < len(words):
        token = words[index]
        if token == "--":
            index += 1
            break
        if token == "-" and name == "env":
            index += 1
            continue
        if not token.startswith("-") or token == "-":
            break
        if token.startswith("--"):
            option, has_value, value = token.partition("=")
            if option in unreadable:
                return f"{value} {' '.join(words[index + 1:])}"
            relocated = relocated or option in relocating
            index += 2 if option in value_options and not has_value else 1
            continue
        consumed_next = False
        for pos, letter in enumerate(token[1:], start=1):
            flag = f"-{letter}"
            if flag in unreadable:
                return f"{token[pos + 1:]} {' '.join(words[index + 1:])}"
            relocated = relocated or flag in relocating
            if flag in value_options:
                consumed_next = pos == len(token) - 1
                break
        index += 2 if consumed_next else 1
    return index + _WRAPPER_POSITIONALS.get(name, 0), relocated


def _unwrap(segment: list[str]) -> tuple[list[tuple[str, str, str]], list[str], bool] | str:
    """(assignments, segment from its real command on, relocated), or hidden text when unreadable."""
    assignments, words = _split_assignments(segment)
    relocated = False
    while words and (name := _basename(words[0]).lower()) in _WRAPPERS:
        if name == "command" and _is_command_lookup(words):
            break
        parsed = _parse_wrapper_options(name, words)
        if isinstance(parsed, str):
            return parsed
        relocated = relocated or parsed[1]
        more, words = _split_assignments(words[parsed[0]:])
        assignments.extend(more)
    return assignments, words, relocated


def _shell_payload(words: list[str]) -> str | None:
    """The command string of `sh -c '<string>'`, or None when the shell takes no `-c`."""
    index = 1
    has_c = False
    while index < len(words) and words[index].startswith("-"):
        if not words[index].startswith("--") and "c" in words[index][1:]:
            has_c = True
        index += 1
    if has_c and index < len(words):
        return words[index]
    return None


def _shell_reads_stdin(words: list[str], one_line: bool) -> bool:
    """Whether a shell may read its commands from stdin, as `sh -s` and a bare `sh` do.

    Its own options end at its script, so a later `-s` is the script's. That holds only for a script written
    out, and not when the script may hand the `-s` on (a shell, git or gh, or a word the shell expands, among
    its arguments) or when it may stand on a later line, which the lexer joins to this one.
    """
    end = next((i for i in range(1, len(words)) if words[i][:1] not in ("-", "+")
                and not _SHELL_VALUE_OPTION.fullmatch(words[i - 1])), 0)
    if not end or any(_SHELL_STDIN_WORD.fullmatch(word) for word in words[1:end + 1]):
        return True
    return "-s" in words and not (
        one_line and _SHELL_SCRIPT.fullmatch(words[end]) and all(map(_SHELL_PLAIN_WORD.fullmatch, words[1:end]))
        and not any(_ANCHOR_UNSAFE_MARK & set(word) or _FORGE_WORD.search(word) or _basename(word).lower() in _SHELLS
                    for word in words[end + 1:])
    )


def _nested(words: list[str], context: _Context, depth: int) -> str:
    """A command handed on as words: read both as the shell re-joins them and as argv."""
    return _worst([_classify(" ".join(words), context, depth + 1), _classify(shlex.join(words), context, depth + 1)])


def _classify_segment(segment: list[str], context: _Context, depth: int, one_line: bool) -> str:
    text = " ".join(segment)
    forge_text = _FORGE_WORD.search(text) is not None
    unwrapped = _unwrap(segment)
    if isinstance(unwrapped, str):
        hidden = unwrapped.replace("\\", "/")
        has_forge = forge_text or _FORGE_WORD.search(hidden) or (_FORGE_API_HOST.search(hidden) and _WRITE_METHOD.search(hidden))
        return context.note(UNCLASSIFIED, "unreadable wrapper option (e.g. env -S/-P)") if has_forge else LOCAL
    assignments, words, wrapper_relocated = unwrapped
    prev_relocated = context.relocated
    context.relocated = prev_relocated or wrapper_relocated
    try:
        return _classify_unwrapped_segment(segment, text, forge_text, assignments, words, context, depth, one_line)
    finally:
        context.relocated = prev_relocated


def _classify_unwrapped_segment(
    segment: list[str], text: str, forge_text: bool, assignments: list[tuple[str, str, str]], words: list[str],
    context: _Context, depth: int, one_line: bool,
) -> str:
    bad_env = next(
        (var for var, op, val in assignments if _FORGE_ENV.match(var)
         and not _is_safe_helper_assignment(var, op, val, has_command=bool(words))),
        "",
    )
    if bad_env:
        return context.note(UNCLASSIFIED, f"environment variable assignment ({_safe_label(bad_env)})")
    ps_match = next((m for word in segment if (m := _POWERSHELL_ENV.match(word)) is not None), None)
    if ps_match is not None:
        return context.note(UNCLASSIFIED, f"PowerShell environment assignment ({_safe_label(ps_match.group(0))})")
    if not words:
        return LOCAL
    head = words[0]
    name = _basename(head).lower()
    if name == "setx" and len(words) > 1 and _FORGE_ENV.match(words[1]):
        return context.note(UNCLASSIFIED, f"environment variable setx ({_safe_label(words[1])})")
    if name == "printf":
        uses_v, target_var = _printf_v_target(words)
        if uses_v and (not target_var or _FORGE_ENV.match(target_var) or "$" in target_var):
            label = _safe_label(target_var) if target_var and _FORGE_ENV.match(target_var) else "option"
            return context.note(UNCLASSIFIED, f"environment variable printf -v ({label})")
    if name in _DECLARERS:
        declared = [_ASSIGNMENT.match(word) for word in words[1:]]
        bad_declared = next(
            (match.group(1) for match in declared if match is not None and _FORGE_ENV.match(match.group(1))),
            "",
        )
        if bad_declared:
            return context.note(UNCLASSIFIED, f"environment variable {name} ({_safe_label(bad_declared)})")
    if name in _DEFINERS and forge_text:
        return context.note(UNCLASSIFIED, f"shell {name} naming git/gh")
    if any(mark in head for mark in _HIDING_MARKS) and _FORGE_VERB.search(text):
        return context.note(UNCLASSIFIED, f"quoted or escaped command word ({_safe_label(head)})")
    if _FORGE_CLI.match(name):
        # Single-quoted `$` is literal text; only `$` outside single quotes is shell-expanded.
        if any("$" in word for word in words[1:]) and _has_expandable_dollar(context.line):
            return context.note(UNCLASSIFIED, f"shell variable expansion ($) in {name} command")
        exec_url = next((word for word in words[1:] if _EXEC_URL.search(word)), "")
        if exec_url:
            scheme = _EXEC_URL.search(exec_url)
            label = scheme.group(0).lstrip(":=").lower() if scheme else "ext::"
            return context.note(UNCLASSIFIED, f"{name} remote transport ({label})")
        exec_flag = next((word.split("=", 1)[0] for word in words[1:] if word.split("=", 1)[0] in _EXEC_CARRIERS), "")
        if exec_flag:
            return context.note(UNCLASSIFIED, f"{name} execution flag ({_safe_label(exec_flag)})")
        return _classify_git(words[1:], context, depth) if name == "git" else _classify_gh(words[1:], context)
    if name in _WINDOWS_SHELLS:
        # Decided by the executable, never by the flag spelling: PowerShell
        # accepts any unambiguous prefix of `-EncodedCommand`, and cmd runs
        # `/c`, `/k` and `/r`. Only a plain script file stays a script residual.
        if _runs_only_a_script(name, words[1:]) and not forge_text:
            return LOCAL
        return context.note(UNCLASSIFIED, f"Windows shell invocation ({name})")
    if name in _LINKERS and any(_names_forge_config(word) for word in words[1:]):
        return context.note(UNCLASSIFIED, f"{name} targeting git/gh config path")
    reader = _plain_read(name, assignments, context.line)
    if not reader and any(_names_forge_config(word) for word in words[1:]) and not _FORGE_CLI.match(name):
        return context.note(UNCLASSIFIED, f"command targeting git/gh config path ({_safe_label(name)})")
    if name in _SHELLS:
        payload = _shell_payload(words)
        if payload is not None:
            if "$" in payload:
                return context.note(UNCLASSIFIED, f"shell variable expansion ($) in {name} -c")
            return _classify(payload, context, depth + 1)
        if _shell_reads_stdin(words, one_line):
            return context.note(UNCLASSIFIED, f"shell reading stdin ({name})")
    elif name == "eval":
        if any("$" in word for word in words[1:]):
            return context.note(UNCLASSIFIED, "shell variable expansion ($) in eval")
        return _nested(words[1:], context, depth)
    if name in _HTTP_CLIENTS and _FORGE_API_HOST.search(text) and _WRITE_METHOD.search(text):
        return context.note(OTHER_PR_OR_REPO, f"forge API write via {name}")
    if reader:
        # Plain readers exempt protected paths from the config refusal; plain
        # unpiped grep/egrep/fgrep searches without expandable `$` also skip the
        # fallback forge-word heuristic.
        text = " ".join(word for word in words if not _names_forge_config(word))
        forge_text = _FORGE_WORD.search(text) is not None
        if (
            name in _GREP_READERS
            and not context.has_pipe_or_out_redirect
            and not _has_expandable_dollar(context.line)
        ):
            return LOCAL
    verb_match = _FORGE_VERB.search(text) if forge_text else None
    if forge_text and verb_match is not None:
        cli_match = _FORGE_WORD.search(text)
        cli_word = cli_match.group(0).lower() if cli_match else "git/gh"
        return context.note(
            UNCLASSIFIED,
            f"{_safe_label(name)} naming {cli_word} with forge verb ({verb_match.group(0).lower()})",
        )
    return LOCAL


def _classify_git(args: list[str], context: _Context, depth: int) -> str:
    index = 0
    relocated = context.relocated
    while index < len(args) and args[index].startswith("-"):
        option, has_value, _value = args[index].partition("=")
        if option in _GIT_GLOBAL_VALUE:
            relocated = relocated or option in ("-C", "--git-dir", "--work-tree")
            if not has_value:
                index += 1
        elif option not in _GIT_GLOBAL_BOOL:
            # `-c`, `--config-env`, `--exec-path` and anything unknown can
            # reprogram what the subcommand runs or where it pushes.
            return context.note(UNCLASSIFIED, f"git global option ({_safe_label(option)})")
        index += 1
    if index >= len(args):
        return LOCAL
    subcommand, rest = args[index], args[index + 1:]
    if subcommand == "push":
        # Another checkout's `origin` is another repository: push from the work tree itself.
        if relocated:
            return context.note(UNCLASSIFIED, "relocated git push (-C/--git-dir/--work-tree/--chdir)")
        return _classify_push(rest, context)
    if subcommand == "config":
        return _classify_git_config(rest, context)
    if subcommand == "remote":
        return _classify_git_remote(rest, context)
    if subcommand == "submodule" and "foreach" in rest:
        return _nested(rest[rest.index("foreach") + 1:], context, depth)
    if subcommand == "bisect" and rest[:1] == ["run"]:
        return _nested(rest[1:], context, depth)
    if subcommand == "rebase":
        return _classify_rebase(rest, context, depth)
    if subcommand == "grep" and any(word.startswith("-O") for word in rest):
        return context.note(UNCLASSIFIED, "git grep -O (external pager)")
    if subcommand == "clone" and any(word.startswith("-u") for word in rest):
        return context.note(UNCLASSIFIED, "git clone -u (upload-pack)")
    if subcommand in _GIT_LOCAL:
        return LOCAL
    return context.note(UNCLASSIFIED, f"git subcommand ({_safe_label(subcommand)})")


def _classify_git_remote(rest: list[str], context: _Context) -> str:
    index = 0
    while index < len(rest) and (rest[index] == "--verbose" or (rest[index].startswith("-") and set(rest[index][1:]) == {"v"})):
        index += 1
    if index >= len(rest) or rest[index] in _GIT_REMOTE_READ_VERBS:
        return LOCAL
    return context.note(UNCLASSIFIED, f"git remote {_safe_label(rest[index])}")


def _classify_git_config(rest: list[str], context: _Context) -> str:
    if not rest:
        return context.note(UNCLASSIFIED, "git config (missing subcommand or flag)")
    if rest[0] in _GIT_CONFIG_READ_SUBCOMMANDS:
        return LOCAL
    index = 1 if rest[0] in _GIT_CONFIG_WRITE_SUBCOMMANDS else 0
    saw_read, saw_write, saw_file = False, index == 1, False
    positionals: list[str] = []
    while index < len(rest):
        token = rest[index]
        index += 1
        if token == "--":
            positionals.extend(rest[index:])
            break
        if not token.startswith("-") or token == "-":
            positionals.append(token)
            continue
        if token.startswith(("-f", "-t")):
            option, has_value = token[:2], token[2:]  # short options also accept attached values
        else:
            option, has_value, _ = token.partition("=")
        if option in _GIT_CONFIG_READ_FLAGS and not has_value:
            # Git can treat a flag after a legacy key as its value. Only a leading
            # flag establishes a read, even on versions that reorder options.
            if not positionals:
                saw_read = True
        elif option in _GIT_CONFIG_WRITE_FLAGS and not has_value:
            saw_write = True
        elif option in _GIT_CONFIG_BOOL_FLAGS and not has_value:
            continue
        elif option in _GIT_CONFIG_VALUE_FLAGS or option in _GIT_CONFIG_FILE_FLAGS:
            saw_file = saw_file or option in _GIT_CONFIG_FILE_FLAGS
            if not has_value:
                index += 1
        else:
            return context.note(UNCLASSIFIED, f"git config option ({_safe_label(option)})")
    if (saw_read and not saw_write) or (not saw_file and positionals and positionals[0].lower() in _GIT_CONFIG_SAFE_KEYS):
        return LOCAL
    # A write to any other key can run a program or redirect a remote
    # (`core.sshCommand`, `core.hooksPath`, `url.*.pushInsteadOf`, `alias.*`).
    key = positionals[0] if positionals else "config"
    key_label = "url.*" if key.lower().startswith("url.") else _safe_label(key)
    return context.note(UNCLASSIFIED, f"git config write ({key_label})")


def _classify_rebase(rest: list[str], context: _Context, depth: int) -> str:
    classes = [LOCAL]
    index = 0
    while index < len(rest):
        token = rest[index]
        if token == "--":
            break
        if token in ("-x", "--exec"):
            nested = rest[index + 1] if index + 1 < len(rest) else ""
            if nested:
                classes.append(_classify(nested, context, depth + 1))
                index += 2
                continue
            classes.append(context.note(UNCLASSIFIED, "git rebase --exec (missing command)"))
        elif token.startswith("--exec="):
            classes.append(_classify(token.split("=", 1)[1], context, depth + 1))
        elif token.startswith("-") and not token.startswith("--") and "x" in token[1:]:
            x_pos = token.index("x", 1)
            attached = token[x_pos + 1:]
            if attached:
                classes.append(_classify(attached, context, depth + 1))
            else:
                nested = rest[index + 1] if index + 1 < len(rest) else ""
                if nested:
                    classes.append(_classify(nested, context, depth + 1))
                    index += 2
                    continue
                classes.append(context.note(UNCLASSIFIED, "git rebase -x (missing command)"))
        index += 1
    return _worst(classes)


def _classify_push(args: list[str], context: _Context) -> str:
    positionals: list[str] = []
    repository = ""
    wide = False
    wide_flag = ""
    dry_run = False
    index = 0
    options_ended = False
    while index < len(args):
        token = args[index]
        index += 1
        if options_ended or not token.startswith("-") or token == "-":
            positionals.append(token)
            continue
        if token == "--":
            options_ended = True
            continue
        if token.startswith("--"):
            option, has_value, value = token.partition("=")
            if option in _FORCE_LONG:
                return context.note(FORCE_PUSH, f"git push {option}")
            if option == "--push-option":
                return context.note(OTHER_PR_OR_REPO, "git push --push-option")
            if option in _WIDE_LONG:
                wide = True
                wide_flag = option
            elif option == "--dry-run":
                if has_value:
                    return context.note(UNCLASSIFIED, "git push --dry-run= value")
                dry_run = True
            elif option == "--repo":
                if not has_value:
                    value = args[index] if index < len(args) else ""
                    index += 1
                repository = value
            elif option in _PUSH_LONG_OPTIONAL_VALUE:
                if option == "--recurse-submodules" and value not in ("check", "no"):
                    wide = True
                    wide_flag = option
            elif option not in _PUSH_LONG_BOOL:
                return context.note(UNCLASSIFIED, f"git push option ({_safe_label(option)})")
            continue
        for letter in token[1:]:
            if letter in "fd":
                return context.note(FORCE_PUSH, f"git push -{letter}")
            if letter == "o":
                return context.note(OTHER_PR_OR_REPO, "git push -o")
            if letter == "n":
                dry_run = True
            elif letter not in "uqv46":
                return context.note(UNCLASSIFIED, f"git push option (-{_safe_label(letter)})")
    if dry_run:
        return LOCAL
    if wide:
        return context.note(PUSH_OUTSIDE, f"git push {wide_flag}")
    if not repository and positionals:
        repository, positionals = positionals[0], positionals[1:]
    if not repository or not positionals:
        return context.note(UNQUALIFIED, "git push without explicit remote and refspec")
    refspecs = [_classify_refspec(spec, context) for spec in positionals]
    if repository != _PUSH_REMOTE:
        remote_trigger = (
            "git push non-origin remote URL"
            if ("://" in repository or "@" in repository)
            else f"git push remote ({_safe_label(repository)})"
        )
        refspecs.append(context.note(PUSH_OUTSIDE, remote_trigger))
    return _worst(refspecs)


def _classify_refspec(spec: str, context: _Context) -> str:
    prefix = context.prefix
    if spec.startswith("+"):
        return context.note(FORCE_PUSH, f"git push force refspec ({_safe_label(spec)})")
    source, colon, destination = spec.partition(":")
    if not colon:
        if source in ("HEAD", "@") or _NOT_LITERAL.search(source):
            return context.note(UNQUALIFIED, f"git push refspec ({_safe_label(spec)})")
        # A bare name may be remapped by `remote.<name>.push`, so even a name
        # under the prefix is not a named destination.
        if _under_prefix(source, prefix):
            return context.note(UNQUALIFIED, f"git push bare branch ({_safe_label(source)})")
        return context.note(PUSH_OUTSIDE, f"git push outside {prefix} ({_safe_label(source)})")
    if not source:
        if destination:
            return context.note(FORCE_PUSH, f"git push delete refspec ({_safe_label(spec)})")
        return context.note(PUSH_OUTSIDE, "git push matching refspec (:)")
    if not destination or _NOT_LITERAL.search(destination) or ":" in destination:
        if "*" in destination:
            return context.note(PUSH_OUTSIDE, f"git push wildcard refspec ({_safe_label(spec)})")
        return context.note(UNQUALIFIED, f"git push destination ({_safe_label(spec)})")
    if _under_prefix(destination, prefix):
        return context.note(PUSH_BOT_BRANCH, f"git push {_safe_label(destination)}")
    return context.note(PUSH_OUTSIDE, f"git push outside {prefix} ({_safe_label(destination)})")


def _under_prefix(ref: str, prefix: str) -> bool:
    if ref.startswith("refs/"):
        if not ref.startswith("refs/heads/"):
            return False
        ref = ref[len("refs/heads/"):]
    return ref.startswith(prefix) and len(ref) > len(prefix) and not _NOT_LITERAL.search(ref)


def _options(args: list[str], value_options: Mapping[str, str], bool_options: Mapping[str, str]):
    """(options by canonical name, last value wins as in gh; positionals; known)."""
    options: dict[str, str] = {}
    positionals: list[str] = []
    index = 0
    while index < len(args):
        token = args[index]
        index += 1
        if not token.startswith("-") or token == "-":
            positionals.append(token)
            continue
        option, has_value, value = token.partition("=")
        if option in value_options:
            if not has_value:
                # pflag hands the next argument to a value flag even when it starts with "-".
                value = args[index] if index < len(args) else ""
                index += 1
            options[value_options[option]] = value
        elif option in bool_options and not has_value:
            options[bool_options[option]] = ""
        else:
            return options, positionals, False
    return options, positionals, True


def _first_verb(args: list[str]) -> tuple[str, list[str]]:
    """A gh group's verb, skipping a leading `-R <repo>`; and the arguments around it."""
    index = 0
    while index < len(args) and args[index].startswith("-"):
        index += 2 if args[index] in ("-R", "--repo") else 1
    if index >= len(args):
        return "", args
    return args[index], args[:index] + args[index + 1:]


def _classify_gh(args: list[str], context: _Context) -> str:
    if not args or args in (["--help"], ["-h"], ["help"]) or args[0] in _GH_READ_ONLY_GROUPS:
        return LOCAL
    group, rest = args[0], args[1:]
    if rest in (["--help"], ["-h"]):
        return LOCAL
    if group == "auth":
        # A token or a widened scope takes the next step outside this gate.
        if rest and rest[0] == "status":
            options, positionals, known = _options(rest[1:], _GH_AUTH_STATUS_VALUE, _GH_AUTH_STATUS_BOOL)
            hostname = options.get("--hostname", "")
            host_ok = "--hostname" not in options or (bool(hostname) and not hostname.startswith("-"))
            if known and not positionals and host_ok:
                return LOCAL
            if not host_ok:
                return context.note(UNCLASSIFIED, "gh auth status --hostname")
            if positionals:
                return context.note(UNCLASSIFIED, "gh auth status unexpected argument")
            bad_flag = next(
                (tok.partition("=")[0] for tok in rest[1:]
                 if tok.startswith("-") and (
                     (tok.partition("=")[0] not in _GH_AUTH_STATUS_VALUE and tok.partition("=")[0] not in _GH_AUTH_STATUS_BOOL)
                     or ("=" in tok and tok.partition("=")[0] in _GH_AUTH_STATUS_BOOL)
                 )),
                "option",
            )
            return context.note(UNCLASSIFIED, f"gh auth status option ({_safe_label(bad_flag)})")
        sub = f"gh auth {_safe_label(rest[0])}" if rest else "gh auth"
        return context.note(UNCLASSIFIED, sub)
    if group == "api":
        return _classify_gh_api(rest, context)
    verb, verb_args = _first_verb(rest)
    if verb_args in (["--help"], ["-h"]):
        return LOCAL
    if group == "pr":
        return _classify_gh_pr(verb, verb_args, context)
    if group == "repo" and verb == "set-default":
        # It picks the repository every later gh command acts on, like `--repo`.
        if verb_args in (["--view"], ["-v"]):
            return LOCAL
        return context.note(UNCLASSIFIED, "gh repo set-default")
    if group in _GH_REPO_GROUPS:
        if not verb or verb in _GH_READ_VERBS:
            return LOCAL
        return context.note(OTHER_PR_OR_REPO, f"gh {group} {_safe_label(verb)}")
    if group in _GH_NOT_GOVERNED_GROUPS:
        if not verb or verb in _GH_READ_VERBS:
            return LOCAL
        if verb in _GH_GOVERNED_VERBS.get(group, ()):
            return context.note(OTHER_PR_OR_REPO, f"gh {group} {_safe_label(verb)}")
        return NOT_GOVERNED
    if group == "config" and verb in ("get", "list"):
        return LOCAL
    label = f"gh {_safe_label(group)}" + (f" {_safe_label(verb)}" if verb else "")
    return context.note(UNCLASSIFIED, label)


def _classify_gh_pr(verb: str, args: list[str], context: _Context) -> str:
    if not verb or verb in _GH_READ_VERBS:
        return LOCAL
    if verb == "merge":
        return context.note(FORGE_MERGE, "gh pr merge")
    if verb in _GH_PR_MUTATIONS:
        return context.note(OTHER_PR_OR_REPO, f"gh pr {_safe_label(verb)}")
    if verb == "create":
        options, positionals, known = _options(args, _GH_PR_CREATE_VALUE, _GH_PR_CREATE_BOOL)
        if not known:
            return context.note(UNCLASSIFIED, "gh pr create unknown option")
        if positionals:
            return context.note(UNCLASSIFIED, "gh pr create unexpected argument")
        if "--body-file" in options:
            return context.note(UNCLASSIFIED, "gh pr create --body-file")
        if "--dry-run" in options:
            return LOCAL
        meta_flag = next((flag for flag in ("--label", "--milestone", "--project") if flag in options), "")
        if meta_flag:
            # A label, milestone or project can be an auto-merge rule's condition.
            return context.note(OTHER_PR_OR_REPO, f"gh pr create {meta_flag}")
        if _asks_a_bot(options.get("--title", "") + "\n" + options.get("--body", "")):
            return context.note(FORGE_MERGE, "merge trigger in PR title/body")
        head = options.get("--head", "")
        if not head:
            return context.note(UNQUALIFIED, "gh pr create without --head")
        if ":" in head:
            head_owner, _, head_branch = head.partition(":")
            if not context.gh_login or head_owner.lower() != context.gh_login:
                return context.note(OTHER_PR_OR_REPO, f"gh pr create --head owner ({_safe_label(head_owner)})")
            if ":" in head_branch or not _under_prefix(head_branch, context.prefix):
                return context.note(PUSH_OUTSIDE, f"gh pr create --head outside {context.prefix} ({_safe_label(head_branch)})")
            if "--repo" in options:
                # Only an upstream the person recorded with `on --upstream`, and only on github.com, the host
                # the login was read for: any other repository or host is not this grant's.
                target = pr_delivery.normalize_upstream(options["--repo"])
                if not target or target not in context.upstreams:
                    return context.note(OTHER_PR_OR_REPO, "gh pr create --repo (unlisted repository)")
        else:
            if "--repo" in options:
                # Without `<bot-login>:` on `--head`, `--repo` targets a branch in another repository.
                return context.note(OTHER_PR_OR_REPO, "gh pr create --repo (missing bot login prefix)")
            if not _under_prefix(head, context.prefix):
                return context.note(PUSH_OUTSIDE, f"gh pr create --head outside {context.prefix} ({_safe_label(head)})")
        if context.relocated:
            return context.note(UNCLASSIFIED, "relocated gh pr create (--chdir)")
        context.pr_head = head
        context.pr_creates += 1
        return context.note(OPEN_PR, f"gh pr create --head {_safe_label(head)}")
    if verb == "comment":
        options, positionals, known = _options(args, _GH_PR_COMMENT_VALUE, _GH_PR_COMMENT_BOOL)
        if not known:
            return context.note(UNCLASSIFIED, "gh pr comment unknown option")
        if len(positionals) > 1:
            return context.note(UNCLASSIFIED, "gh pr comment unexpected argument")
        if "--body-file" in options:
            return context.note(UNCLASSIFIED, "gh pr comment --body-file")
        if _asks_a_bot(options.get("--body", "")):
            return context.note(FORGE_MERGE, "merge trigger in PR comment body")
        pr = _selected_pr(positionals[0] if positionals else "", options.get("--repo", ""))
        if pr is None:
            return context.note(UNQUALIFIED, "gh pr comment without explicit PR URL or --repo")
        if pr in context.opened:
            return context.note(COMMENT_OWN_PR, f"gh pr comment #{pr[1]}")
        return context.note(OTHER_PR_OR_REPO, f"gh pr comment on unrecorded PR #{pr[1]}")
    return context.note(UNCLASSIFIED, f"gh pr {_safe_label(verb)}")


def _asks_a_bot(text: str) -> bool:
    """Best effort: a line that reads as a command to a merge bot, or names merging at all."""
    return any(_BOT_COMMAND_LINE.search(line) for line in text.splitlines())


def _selected_pr(selector: str, repository: str) -> tuple[str, int] | None:
    """(`host/owner/name`, number) a `gh pr comment` names unambiguously, else None."""
    by_url = pr_delivery.parse_pr_url(selector)
    if by_url is not None:
        return None if repository else by_url
    number = _PR_NUMBER.match(selector)
    repo = _REPO_NAME.match(repository)
    if number is None or repo is None:
        return None
    host, owner, name = repo.groups()
    return f"{host or _DEFAULT_HOST}/{owner}/{name}".lower(), int(number.group(1))


def _api_options(args: list[str]):
    """Like `_options`, but also collects every repeated `-f`/`-F` field entry in order."""
    options: dict[str, str] = {}
    fields: list[tuple[str, str]] = []
    positionals: list[str] = []
    index = 0
    while index < len(args):
        token = args[index]
        index += 1
        if not token.startswith("-") or token == "-":
            positionals.append(token)
            continue
        option, has_value, value = token.partition("=")
        if option in _GH_API_VALUE:
            if not has_value:
                value = args[index] if index < len(args) else ""
                index += 1
            canonical = _GH_API_VALUE[option]
            options[canonical] = value
            if canonical in ("--raw-field", "--field"):
                fields.append((canonical, value))
        elif option in _GH_API_BOOL and not has_value:
            options[_GH_API_BOOL[option]] = ""
        else:
            return options, fields, positionals, False
    return options, fields, positionals, True


def _is_readonly_graphql(query: str) -> bool:
    """True only when ``query`` is a balanced GraphQL document with no mutation or subscription operation."""
    length = len(query)
    index = 0
    brace_depth = 0
    paren_depth = 0
    saw_selection = False
    first_top_token = ""
    while index < length:
        ch = query[index]
        if ch in " \t\r\n,":
            index += 1
            continue
        if ch == "#":
            while index < length and query[index] not in "\r\n":
                index += 1
            continue
        if query[index:index + 3] == '"""':
            index += 3
            closed = False
            while index < length:
                if query[index:index + 4] == '\\"""':
                    index += 4
                    continue
                if query[index:index + 3] == '"""':
                    index += 3
                    closed = True
                    break
                index += 1
            if not closed:
                return False
            continue
        if ch == '"':
            index += 1
            closed = False
            while index < length:
                c = query[index]
                if c == "\\":
                    index += 2
                    continue
                if c in "\r\n":
                    return False
                if c == '"':
                    index += 1
                    closed = True
                    break
                index += 1
            if not closed:
                return False
            continue
        if ch == "{":
            if brace_depth == 0 and paren_depth == 0 and not first_top_token:
                first_top_token = "{"
            saw_selection = True
            brace_depth += 1
            index += 1
            continue
        if ch == "}":
            brace_depth -= 1
            if brace_depth < 0:
                return False
            index += 1
            continue
        if ch == "(":
            paren_depth += 1
            index += 1
            continue
        if ch == ")":
            paren_depth -= 1
            if paren_depth < 0:
                return False
            index += 1
            continue
        if ch.isalpha() or ch == "_":
            start = index
            while index < length and (query[index].isalnum() or query[index] == "_"):
                index += 1
            word = query[start:index]
            if brace_depth == 0 and paren_depth == 0:
                if word in ("mutation", "subscription"):
                    return False
                if not first_top_token:
                    first_top_token = word
            continue
        index += 1
    return brace_depth == 0 and paren_depth == 0 and saw_selection and first_top_token in ("{", "query", "fragment")


def _classify_gh_api(args: list[str], context: _Context) -> str:
    options, fields, positionals, known = _api_options(args)
    if not known or len(positionals) != 1:
        return context.note(UNCLASSIFIED, "gh api unknown option or endpoint")
    endpoint = positionals[0].split("?", 1)[0]
    if endpoint.strip("/").lower() == "graphql":
        if "--input" in options:
            return context.note(OTHER_PR_OR_REPO, "gh api graphql --input")
        method = options.get("--method", "").upper()
        if method and method not in ("GET", "POST"):
            return context.note(OTHER_PR_OR_REPO, f"gh api graphql -X {_safe_label(method)}")
        if not fields and not method:
            return LOCAL
        queries = [
            (flag, rhs)
            for flag, raw in fields
            for key, sep, rhs in (raw.partition("="),)
            if sep == "=" and key == "query"
        ]
        if len(queries) != 1:
            return context.note(OTHER_PR_OR_REPO, "gh api graphql query count")
        if "--hostname" in options:
            return context.note(OTHER_PR_OR_REPO, "gh api graphql --hostname")
        if any(flag == "--field" and raw.partition("=")[2].startswith("@") for flag, raw in fields):
            return context.note(OTHER_PR_OR_REPO, "gh api graphql -F @file")
        flag, query_text = queries[0]
        if flag == "--field" and query_text.startswith("@"):
            return context.note(OTHER_PR_OR_REPO, "gh api graphql -F query=@file")
        if _is_readonly_graphql(query_text):
            return LOCAL
        return context.note(OTHER_PR_OR_REPO, "gh api graphql non-readonly query")
    method = options.get("--method", "").upper() or ("POST" if _GH_API_BODY & options.keys() else "GET")
    if method == "GET":
        return LOCAL
    if _MERGE_ENDPOINT.search(endpoint):
        return context.note(FORGE_MERGE, f"gh api {_safe_label(method)} merge endpoint")
    endpoint_label = "endpoint URL" if ("://" in endpoint or "@" in endpoint) else _safe_label(endpoint)
    return context.note(OTHER_PR_OR_REPO, f"gh api {_safe_label(method)} {endpoint_label}")


# Directives -------------------------------------------------------------------


def _text_arg(tool_input: object, key: str) -> str:
    value = tool_input.get(key) if isinstance(tool_input, Mapping) else None
    return value if isinstance(value, str) else ""


def _process_data(tool_input: object, tool: str = "process") -> str | None:
    """The stdin a process call sends to a background process, else None.

    `write` and `submit` send it; any other action that carries `data` is read the same way
    rather than trusted to ignore it, except `process_manage`'s `handoff`, whose `data` is a
    note for the parent (Hermes tools/process_registry_handoff.py). Data that is not a string
    is read as Hermes sends it, `str(data)`.
    """
    if tool != "process" and _text_arg(tool_input, "action") == "handoff":
        return None
    raw = tool_input.get("data") if isinstance(tool_input, Mapping) else None
    data = "" if raw is None else raw if isinstance(raw, str) else str(raw)
    if _text_arg(tool_input, "action") in ("write", "submit") or data:
        return data
    return None


def _expand_glob_literals(part: str) -> str:
    """Expand single-literal `[x]` classes to `x` and replace multi-char `[...]` classes with spaces."""
    return _GLOB_CLASS.sub(" ", _SINGLE_CHAR_CLASS.sub(r"\1", part))


def _has_store_glob_stem(part: str, target: str) -> bool:
    """Whether a glob carries a recognizable literal stem of ``target`` (not a 1-2 char coincidence like ``p*`` or ``*e*``)."""
    literal = _expand_glob_literals(part)
    runs = [run for run in re.split(r"[*?{},\s]+", literal) if run]
    matched = 0
    pos = 0
    for run in runs:
        idx = target.find(run, pos)
        if idx < 0:
            continue
        matched += len(run)
        pos = idx + len(run)
    return matched >= _MIN_STORE_GLOB_STEM or ("_" in literal and matched >= 2)


def _glob_names_store(part: str, parent: str, near_store: bool) -> bool:
    """Whether one glob path part would expand to the store's directory.

    `pr_*`, `pr_deliver?`, `*delivery`, `pr_[d]elivery`, `pr?de?iv?ry`, `p*_d*`,
    and a brace list naming it (`{pr_delivery,x}`) always do. A generic glob
    (`*`, `?`, `p*`, `*e*`, `[a-z]*` -- SQL `count(*)`, `ls p*`, `grep "*e*"`)
    does only where the store can be under it: its parent part is `runtime` (or
    a glob matching `runtime` with at least one literal letter of `runtime`,
    such as `r*/*` or `r[u]ntime/*`), or the command names `runtime`, `.omh`, or
    `$OMH_HOME` (`cd ~/.omh && rm -rf */*`, `find ~/.omh -name '*' -delete`).
    """
    if not any(mark in part for mark in _STORE_GLOB):
        return False
    # Away from the store, a glob that spells its name counts only if it can expand to it: `test_pr_delivery*`
    # and a jq `test("pr_delivery.*")` cannot. fnmatch reads no braces, so a brace word spelling it counts.
    if _STORE_DIR in part and (near_store or any(_STORE_DIR in word and "{" in word for word in part.split())):
        return True
    if not fnmatch.fnmatchcase(_STORE_DIR, part):
        return False
    if _has_store_glob_stem(part, _STORE_DIR):
        return True
    parent_literal = _expand_glob_literals(parent)
    parent_matches_runtime = (
        parent == _RUNTIME_DIR
        or (
            any(mark in parent for mark in _STORE_GLOB)
            and fnmatch.fnmatchcase(_RUNTIME_DIR, parent)
            and any(ch in _RUNTIME_DIR for ch in parent_literal if ch.isalnum())
        )
    )
    return near_store or parent_matches_runtime


def _anchored_outside_store(parts: list[str], index: int) -> bool:
    """Whether `parts[index]` sits under an explicit root outside `.omh` and `runtime`.

    Requires an explicit root (`/...`, `~/...`, `~user/...`, or `C:/...`), at least
    one concrete non-store leading directory before any glob, and no `.omh`, `runtime`,
    `..`, or shell expansion anywhere in `parts[:index]`.
    """
    if index <= 0:
        return False
    prefix = parts[:index]
    root = prefix[0]
    is_root = (
        root == ""
        or (root.startswith("~") and not any(ch in _ANCHOR_UNSAFE_MARK for ch in root))
        or (len(root) == 2 and root[0].isalpha() and root[1] == ":")
    )
    if not is_root:
        return False
    leading_literal = False
    seen_glob = False
    for seg in prefix[1:]:
        if not seg or seg == ".":
            continue
        norm = _windows_part(seg)
        if seg == ".." or not norm or norm in {".omh", _RUNTIME_DIR, _STORE_DIR}:
            return False
        if any(ch in "$%`()" for ch in seg):
            return False
        if any(ch in _STORE_GLOB for ch in seg):
            if "{" in seg or any(
                fnmatch.fnmatchcase(protected, norm)
                for protected in (".omh", _RUNTIME_DIR, _STORE_DIR)
            ):
                return False
            seen_glob = True
        elif not seen_glob:
            leading_literal = True
    return leading_literal


def _names_store(token: str, near_store: bool = False, *, allow_anchored: bool = True) -> bool:
    lowered = token.replace("\\", "/").lower()
    if "pr_delivery/" in lowered or lowered.endswith("/pr_delivery") or _STORE_PATH.search(lowered):
        return True
    # A glob that the shell would expand to the store's directory (`pr_deliver?/`, `pr_*`, `runtime/*`).
    parts = lowered.split("/")
    return any(
        _glob_names_store(
            part,
            parts[i - 1] if i else "",
            near_store and not (allow_anchored and _anchored_outside_store(parts, i)),
        )
        for i, part in enumerate(parts)
    )


# The mark every true answer below needs somewhere in the command's text, and
# the mark a token needs before `_names_store` can answer true for it. A
# command that carries neither is refused no path at all: `_names_store`'s
# first three tests all spell the store's name, and `_glob_names_store`
# returns False on a part with no glob mark in it. So the whole lexer pass
# over a long script body -- thousands of `echo`, `&&` and argument tokens --
# is skipped, and the token pass only measures the tokens that could match.
# A necessary condition, never a different answer: what carries a mark is
# still judged by the code below, unchanged.
#
# The text mark is read on the command with its quotes and backslashes taken
# off, because that is the text the lexer hands down: `pr_deliv''ery` and
# `pr\_delivery` are the store's name to `shlex` and to the token pass below,
# and a mark read on the raw text would let the early exit answer false for
# them.
_GRANT_TEXT_MARK: Final = re.compile(r"pr_delivery|pr-delivery|capability-policy|[*?\[{]")
_STORE_TOKEN_MARK: Final = re.compile(r"pr_delivery|[*?\[{]")
_LEXER_MARKS: Final = re.compile(r"""['"\\]""")


def _may_name_store(token: str) -> bool:
    """Whether `_names_store` can answer true for this token at all."""
    lowered = token.lower()
    return (
        _STORE_DIR in lowered
        or _STORE_PATH.search(lowered) is not None
        or _STORE_TOKEN_MARK.search(lowered) is not None
    )


# Only simple directory exclusions, never a path operand, a grant name, or
# a store-shaped glob such as pr_*. A ripgrep mask is not a shell expansion.
_RG_TREE_EXCLUSION: Final = re.compile(r"(?:--i?glob=|-g)?!\*\*/[\w.-]+(?:/[\w.-]+)*/\*\*")
_PLAIN_ECHO: Final = re.compile(r"echo(?:[ \t]+(?:[a-z0-9]+|\*))+[ \t]*")
_CURL_ACCEPT_ANY_HEADER: Final = re.compile(r"accept:[ \t]*\*/\*", re.IGNORECASE)


def _tokens_name_store(
    tokens: list[str], near_store: bool, *, nested: bool, allow_anchored: bool = True
) -> bool:
    """Discount data stars only at their argument positions, never a whole command."""
    # A quoted query reaches the recursive pass as its own text, including
    # inside a Python string in a here-document or a remote shell command.
    projection = -1
    if nested:
        head = [word.lower() for word in tokens[:6]]
        if head[:3] == ["select", "*", "from"]:
            projection = 1
        elif head == ["select", "count", "(", "*", ")", "from"]:
            projection = 3
    start = 0
    for index, token in enumerate(tokens):
        if _OPERATOR_RUN.fullmatch(token):
            start = index + 1
            continue
        if index == projection or not _may_name_store(token):
            continue
        if (
            tokens[start] == "rg" and index > start
            and (tokens[index - 1] in {"-g", "--glob", "--iglob"} or token.startswith("-"))
            and _STORE_DIR not in token.lower() and _RG_TREE_EXCLUSION.fullmatch(token)
        ):
            continue
        if (
            tokens[start] == "curl"
            and index > start
            and tokens[index - 1] in {"-H", "--header"}
            and _CURL_ACCEPT_ANY_HEADER.fullmatch(token)
        ):
            continue
        if _names_store(token, near_store, allow_anchored=allow_anchored):
            return True
    return False


def _has_symlink_command(tokens: list[str], folded: str) -> bool:
    if "symlink" in folded:
        return True
    for segment in _segments(tokens):
        if not segment:
            continue
        unwrapped = _unwrap(segment)
        if isinstance(unwrapped, str):
            return True  # unreadable wrapper (e.g. `env -S ...`) fails closed
        _, words, _ = unwrapped
        if not words:
            continue
        head = _basename(words[0]).lower()
        if head in _SYMLINK_COMMANDS or head in _SHELLS or head in _WINDOWS_SHELLS or head == "eval":
            return True
    return False


def _python_dash_c_index(segment: list[str]) -> int | None:
    """Index of the Python source argument in `python3 [flags] -c <code>`, else None."""
    if not segment or not _PYTHON_EXEC_RE.match(segment[0].replace("\\", "/")):
        return None
    i = 1
    while i < len(segment):
        tok = segment[i]
        if tok == "-c":
            return i + 1 if i + 1 < len(segment) else None
        if tok in _PYTHON_FLAG_WITH_ARG:
            i += 2
            continue
        if tok.startswith("-") and tok != "-":
            i += 1
            continue
        return None
    return None


def _extract_python_tail_args(tail: str) -> list[str] | None:
    """Return non-redirection argv tokens from a heredoc opener tail's first command, else None."""
    stripped = tail.strip()
    if not stripped:
        return []
    tail_tokens = _tokens(stripped)
    if not tail_tokens:
        return None
    args: list[str] = []
    i = 0
    while i < len(tail_tokens):
        tok = tail_tokens[i]
        if tok in _HEREDOC_SEPARATORS:
            break
        if tok in _HEREDOC_FORBIDDEN_OPS or tok.startswith("<<"):
            return None
        if _REDIRECT.fullmatch(tok):
            if i + 1 >= len(tail_tokens) or _OPERATOR_RUN.fullmatch(tail_tokens[i + 1]):
                return None
            i += 2
            continue
        if tok.isdigit() and i + 1 < len(tail_tokens) and _REDIRECT.fullmatch(tail_tokens[i + 1]):
            if i + 2 >= len(tail_tokens) or _OPERATOR_RUN.fullmatch(tail_tokens[i + 2]):
                return None
            i += 3
            continue
        if _OPERATOR_RUN.fullmatch(tok):
            return None
        args.append(tok)
        i += 1
    if any(tok in _HEREDOC_FORBIDDEN_OPS for tok in tail_tokens[i:]):
        return None
    return args


def _valid_python_stdin_args(args: list[str]) -> bool:
    """Whether Python argv reads source from stdin (never `-c`, `-m`, combined `-uc`, or a script path)."""
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "-":
            return True
        if tok in _PYTHON_FLAG_WITH_ARG:
            if i + 1 >= len(args):
                return False
            i += 2
            continue
        if tok.startswith("-") and len(tok) > 1 and not tok.startswith("--"):
            if all(ch in _PYTHON_SAFE_BOOL_FLAGS for ch in tok[1:]):
                i += 1
                continue
            return False
        return False
    return True


def _split_quoted_python_heredoc(command: str) -> tuple[str, str] | None:
    """Split a quoted Python heredoc (`python3 - <<'TAG' ... TAG`) into `(shell_lines, python_body)`."""
    if "\n" not in command or "<<" not in command:
        return None
    lines = command.splitlines()
    match = _QUOTED_HEREDOC_RE.match(lines[0])
    if match is None:
        return None
    head = match.group("head").strip()
    tail = match.group("tail")
    head_tokens = _tokens(head)
    if not head_tokens or not _PYTHON_EXEC_RE.match(head_tokens[0].replace("\\", "/")):
        return None
    tail_args = _extract_python_tail_args(tail)
    if tail_args is None or not _valid_python_stdin_args(head_tokens[1:] + tail_args):
        return None
    tag = match.group("tag1") or match.group("tag2")
    strip_tabs = match.group("op") == "<<-"
    end_idx = None
    for idx in range(1, len(lines)):
        candidate = lines[idx].lstrip("\t") if strip_tabs else lines[idx]
        if candidate == tag:
            end_idx = idx
            break
    if end_idx is None:
        return None
    body = "\n".join(lines[1:end_idx])
    shell_parts = [f"{head} {tail}".strip()]
    if end_idx + 1 < len(lines):
        shell_parts.extend(lines[end_idx + 1 :])
    return "\n".join(part for part in shell_parts if part), body


def _python_source_names_grant_change(
    source: str, *, near_store: bool, allow_anchored: bool, depth: int
) -> bool:
    """Inspect Python source via Python's lexer so unquoted `*` (e.g. `"=" * 80`) is not a shell glob."""
    folded = source.replace("\\", "/").lower()
    if "pr_delivery/" in folded or _STORE_PATH.search(folded) or _GRANT_GROUP in folded:
        return True
    src_near = near_store or _NEAR_STORE_RE.search(folded) is not None
    src_anchored = allow_anchored and _OMH_HOME_RE.search(folded) is None and "symlink" not in folded
    fstring_middle = getattr(tokenize, "FSTRING_MIDDLE", None)
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, IndentationError):
        return True  # fail closed on malformed Python
    for tok_type, tok_str, _, _, _ in toks:
        if tok_type == tokenize.STRING:
            try:
                val = ast.literal_eval(tok_str)
            except (SyntaxError, ValueError):
                # Python 3.11 f-strings emit a single STRING token starting with f/F.
                val = re.sub(r'^[rRuUbBfF]*("""|\'\'\'|"|\')', "", tok_str)
                val = re.sub(r'("""|\'\'\'|"|\')$', "", val)
            if isinstance(val, bytes):
                val = val.decode("utf-8", errors="ignore")
            if not isinstance(val, str):
                continue
        elif fstring_middle is not None and tok_type == fstring_middle:
            val = tok_str
        else:
            continue
        if _may_name_store(val) and _names_store(val, src_near, allow_anchored=src_anchored):
            return True
        if depth < _MAX_DEPTH and " " in val and _names_grant_change(val, depth + 1):
            return True
    return False


def _names_grant_change(command: str, depth: int = 0, *, near_store_hint: bool = False) -> bool:
    """Whether a command line would change the grant or touch its store."""
    command = _join_continuations(command)
    folded = command.replace("\\", "/").lower()
    if "pr_delivery/" in folded or _STORE_PATH.search(folded):
        return True  # a store path in any spelling, a Windows one included, which the lexer would unescape
    if _GRANT_TEXT_MARK.search(_LEXER_MARKS.sub("", command.lower())) is None:
        return False  # no path below can answer true without one of these marks
    if depth == 0:
        heredoc = _split_quoted_python_heredoc(command)
        if heredoc is not None:
            shell_lines, python_body = heredoc
            combined_near = near_store_hint or _NEAR_STORE_RE.search(folded) is not None
            shell_tokens = _tokens(shell_lines) if shell_lines else []
            allow_anchored = (
                _OMH_HOME_RE.search(folded) is None
                and not _has_symlink_command(shell_tokens, folded)
            )
            if shell_lines and _names_grant_change(shell_lines, depth + 1, near_store_hint=combined_near):
                return True
            return _python_source_names_grant_change(
                python_body, near_store=combined_near, allow_anchored=allow_anchored, depth=depth
            )
    tokens = _tokens(command)
    if not tokens:
        lowered = command.lower()
        return _GRANT_COMMAND in lowered or "pr_delivery" in lowered
    # `cd ~/.omh/runtime && rm -rf *`, `cd ~/.omh && rm -rf */*`: a bare glob there still names the store.
    # A standalone echo of plain words has no path, redirect or second command.
    near_store = near_store_hint or (
        _NEAR_STORE_RE.search(folded) is not None and not _PLAIN_ECHO.fullmatch(folded)
    )
    allow_anchored = (
        _OMH_HOME_RE.search(folded) is None
        and not _has_symlink_command(tokens, folded)
    )
    # Include redirection targets even when a read-only query precedes them.
    if _tokens_name_store(tokens, near_store, nested=depth > 0, allow_anchored=allow_anchored):
        return True
    # Windows backslash paths (`del C:\Users\u\.omh\runtime\*`) are unescaped by
    # POSIX shlex above, so also check tokens tokenized from `folded`.
    if "\\" in command:
        folded_tokens = _tokens(folded)
        if _tokens_name_store(folded_tokens, near_store, nested=depth > 0, allow_anchored=allow_anchored):
            return True
    for segment in _segments(tokens):
        lowered = [token.lower() for token in segment]
        if _GRANT_GROUP in lowered and (_GRANT_COMMAND in lowered or any("$" in t or "`" in t for t in lowered)):
            return True
        py_code_idx = _python_dash_c_index(segment)
        if depth < _MAX_DEPTH:
            for idx, token in enumerate(segment):
                if idx == py_code_idx:
                    if _python_source_names_grant_change(
                        token, near_store=near_store, allow_anchored=allow_anchored, depth=depth
                    ):
                        return True
                elif " " in token and _names_grant_change(token, depth + 1):
                    return True
    return "`" in command and _GRANT_GROUP in command.lower()


def _raw_tool_input_text(tool_input: object) -> str:
    return json.dumps(tool_input, default=str) if not isinstance(tool_input, str) else tool_input


# A repo test file carries the store's name inside its own: it starts `test_` and ends `.py`, the store never does.
_TEST_FILE: Final = re.compile(r"\btest_[a-z0-9_*]*\.py\b")


def _code_names_grant_change(code: str) -> bool:
    folded = code.replace("\\", "/").lower()
    plain = _LEXER_MARKS.sub("", code.lower())
    return (
        _STORE_PATH.search(folded) is not None
        or "pr_delivery/" in folded
        or _STORE_DIR in _TEST_FILE.sub(" ", plain)
        or _GRANT_GROUP in plain
    )


def grant_change_directive(*, tool_name: object, tool_input: object) -> dict[str, str] | None:
    """Refuse, in every session, a tool call that would turn the grant on or off."""
    tool = str(tool_name or "").strip()
    if tool == BRIDGE_TOOL:
        calls = _bridged_calls(tool_input)
        if calls is not None:
            return _first_bridged(grant_change_directive, calls=calls)
        named = _code_names_grant_change(_raw_tool_input_text(tool_input))
    elif tool == TERMINAL_TOOL:
        named = _names_grant_change(_text_arg(tool_input, "command"))
    elif tool in PROCESS_TOOLS:
        data = _process_data(tool_input, tool)
        named = data is not None and _names_grant_change(data)
    elif tool == CODE_TOOL:
        named = _code_names_grant_change(_text_arg(tool_input, "code"))
    else:
        return None
    if not named:
        return None
    return {
        "action": "block",
        "message": (
            "[OMH PR delivery] Only the person turns the PR delivery grant on or off, at their own terminal; "
            f"a bot never does. Tell them the exact command: `{pr_delivery.TURN_ON_COMMAND}` or "
            f"`{pr_delivery.TURN_OFF_COMMAND}`. Read the grant's state with the omh_status tool "
            f"(`pr_delivery_grant`). {_BLOCK_SUFFIX}"
        ),
    }


# The standing default dag-ulw build owner (`omh capability-policy default-build-owner`, #3289) is the person's
# alone, like the grant: it sends every later unnamed build node, and the quota it spends, to that owner. Its
# command and its key in `<omh_home>/setup-profile.json`, which the bot reads through `omh capability-policy status`.
_OWNER_COMMAND: Final = "default-build-owner"
_OWNER_KEY: Final = "default_build_owner"
_SETUP_PROFILE: Final = "setup-profile"
_OWNER_WRITER: Final = "write_default_build_owner"


def _names_owner_change(command: str, depth: int = 0) -> bool:
    """Whether a command line would run the default-build-owner command or write its key into setup-profile.json."""
    command = _join_continuations(command)
    folded = _LEXER_MARKS.sub("", command.lower())
    if _OWNER_COMMAND not in folded and _OWNER_KEY not in folded:
        return False
    if (_SETUP_PROFILE in folded and _OWNER_KEY in folded) or _OWNER_WRITER in folded:
        # `jq '.default_build_owner_policy=…' setup-profile.json`, or a one-liner calling the writer itself.
        return True
    tokens = _tokens(command)
    if not tokens:
        return _GRANT_GROUP in folded and _OWNER_COMMAND in folded
    for segment in _segments(tokens):
        lowered = [token.lower() for token in segment]
        if _GRANT_GROUP in lowered and _OWNER_COMMAND in lowered and "--dry-run" not in lowered:
            return True  # a `--dry-run` in the same command writes nothing, so it stays the bot's to preview
        if depth < _MAX_DEPTH and any(" " in token and _names_owner_change(token, depth + 1) for token in segment):
            return True
    return False


def _code_names_owner_change(code: str) -> bool:
    plain = _LEXER_MARKS.sub("", code.lower())
    return _OWNER_COMMAND in plain or _OWNER_WRITER in plain or (_SETUP_PROFILE in plain and _OWNER_KEY in plain)


def default_build_owner_change_directive(*, tool_name: object, tool_input: object) -> dict[str, str] | None:
    """Refuse, in every session, a tool call that would set or clear the standing default build owner."""
    tool = str(tool_name or "").strip()
    if tool == BRIDGE_TOOL:
        calls = _bridged_calls(tool_input)
        if calls is not None:
            return _first_bridged(default_build_owner_change_directive, calls=calls)
        named = _code_names_owner_change(_raw_tool_input_text(tool_input))
    elif tool == TERMINAL_TOOL:
        named = _names_owner_change(_text_arg(tool_input, "command"))
    elif tool in PROCESS_TOOLS:
        data = _process_data(tool_input, tool)
        named = data is not None and _names_owner_change(data)
    elif tool == CODE_TOOL:
        named = _code_names_owner_change(_text_arg(tool_input, "code"))
    elif tool in FILE_TOOLS:
        arguments = dict(tool_input) if isinstance(tool_input, Mapping) else {}
        targets = _edit_targets(tool, arguments)
        named = any(Path(target.replace("\\", "/")).name.casefold() == "setup-profile.json" for target in targets) and (
            _OWNER_KEY in json.dumps(arguments, default=str).lower())
    else:
        return None
    if not named:
        return None
    return {
        "action": "block",
        "message": (
            "[OMH capability policy] Only the person sets or clears the standing default dag-ulw build owner, at "
            "their own terminal; a bot never does. Tell them the exact command: "
            "`omh capability-policy default-build-owner <owner>` or `omh capability-policy default-build-owner off`. "
            f"Read the current owner with `omh capability-policy status`. {_BLOCK_SUFFIX}"
        ),
    }


def _resolved(target: str, task_id: object) -> str:
    """The real path a file tool would write: relative to the session's workspace, every link followed."""
    base = _workspace_root(task_id) or os.getcwd()
    try:
        return os.path.realpath(os.path.join(base, os.path.expanduser(target)))
    except (OSError, ValueError):
        return target


def _is_safe_pure_python_code(code: str) -> bool:
    """True only for pure local computation/printing with no imports, attrs, file writes, or forge phrases."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        return False
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_PURE_PYTHON_AST):
            return False
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            return False
    string_parts: list[str] = []

    def check_target(target: ast.AST, defined: set[str]) -> bool:
        if isinstance(target, ast.Name):
            if target.id.startswith("__") or target.id in _SAFE_PURE_PYTHON_BUILTINS:
                return False
            defined.add(target.id)
            return True
        if isinstance(target, (ast.Tuple, ast.List)):
            return all(check_target(elt, defined) for elt in target.elts)
        if isinstance(target, ast.Starred):
            return check_target(target.value, defined)
        if isinstance(target, ast.Subscript):
            return check_expr(target.value, defined) and check_expr(target.slice, defined)
        return False

    def check_comp_generators(generators: list[ast.comprehension], scope: set[str]) -> bool:
        for gen in generators:
            if gen.is_async or not check_expr(gen.iter, scope):
                return False
            if not check_target(gen.target, scope):
                return False
            if not all(check_expr(cond, scope) for cond in gen.ifs):
                return False
        return True

    def check_expr(node: ast.AST | None, defined: set[str]) -> bool:
        if node is None:
            return True
        if isinstance(node, ast.Constant):
            if isinstance(node.value, str):
                string_parts.append(node.value)
            elif isinstance(node.value, bytes):
                string_parts.append(node.value.decode("utf-8", errors="ignore"))
            return True
        if isinstance(node, ast.Name):
            return node.id in defined or node.id in _SAFE_PURE_PYTHON_BUILTINS
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_PURE_PYTHON_BUILTINS:
                return False
            if any(kw.arg is None for kw in node.keywords):
                return False
            return all(check_expr(arg, defined) for arg in node.args) and all(
                check_expr(kw.value, defined) for kw in node.keywords
            )
        if isinstance(node, ast.NamedExpr):
            return check_expr(node.value, defined) and check_target(node.target, defined)
        if isinstance(node, ast.ListComp):
            scope = set(defined)
            return check_comp_generators(node.generators, scope) and check_expr(node.elt, scope)
        if isinstance(node, ast.SetComp):
            scope = set(defined)
            return check_comp_generators(node.generators, scope) and check_expr(node.elt, scope)
        if isinstance(node, ast.GeneratorExp):
            scope = set(defined)
            return check_comp_generators(node.generators, scope) and check_expr(node.elt, scope)
        if isinstance(node, ast.DictComp):
            scope = set(defined)
            return (
                check_comp_generators(node.generators, scope)
                and check_expr(node.key, scope)
                and check_expr(node.value, scope)
            )
        if isinstance(node, ast.Dict):
            return all(check_expr(k, defined) for k in node.keys) and all(check_expr(v, defined) for v in node.values)
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return all(check_expr(elt, defined) for elt in node.elts)
        if isinstance(node, ast.JoinedStr):
            return all(check_expr(v, defined) for v in node.values)
        if isinstance(node, ast.FormattedValue):
            return check_expr(node.value, defined) and check_expr(node.format_spec, defined)
        if isinstance(node, ast.Subscript):
            return check_expr(node.value, defined) and check_expr(node.slice, defined)
        if isinstance(node, ast.Slice):
            return (
                check_expr(node.lower, defined)
                and check_expr(node.upper, defined)
                and check_expr(node.step, defined)
            )
        if isinstance(node, ast.Starred):
            return check_expr(node.value, defined)
        if isinstance(node, ast.IfExp):
            return (
                check_expr(node.test, defined)
                and check_expr(node.body, defined)
                and check_expr(node.orelse, defined)
            )
        if isinstance(node, ast.BinOp):
            return check_expr(node.left, defined) and check_expr(node.right, defined)
        if isinstance(node, ast.UnaryOp):
            return check_expr(node.operand, defined)
        if isinstance(node, ast.BoolOp):
            return all(check_expr(v, defined) for v in node.values)
        if isinstance(node, ast.Compare):
            return check_expr(node.left, defined) and all(check_expr(c, defined) for c in node.comparators)
        return False

    def check_stmts(stmts: list[ast.stmt], defined: set[str]) -> bool:
        for stmt in stmts:
            if isinstance(stmt, ast.Expr):
                if not check_expr(stmt.value, defined):
                    return False
            elif isinstance(stmt, ast.Assign):
                if not check_expr(stmt.value, defined):
                    return False
                if not all(check_target(target, defined) for target in stmt.targets):
                    return False
            elif isinstance(stmt, ast.AugAssign):
                if not isinstance(stmt.target, ast.Name) or stmt.target.id not in defined:
                    return False
                if stmt.target.id in _SAFE_PURE_PYTHON_BUILTINS or not check_expr(stmt.value, defined):
                    return False
            elif isinstance(stmt, ast.AnnAssign):
                if not check_expr(stmt.annotation, defined):
                    return False
                if stmt.value is None:
                    if isinstance(stmt.target, ast.Name):
                        if stmt.target.id.startswith("__") or stmt.target.id in _SAFE_PURE_PYTHON_BUILTINS:
                            return False
                    elif isinstance(stmt.target, ast.Subscript):
                        if not (check_expr(stmt.target.value, defined) and check_expr(stmt.target.slice, defined)):
                            return False
                    else:
                        return False
                elif not check_expr(stmt.value, defined) or not check_target(stmt.target, defined):
                    return False
            elif isinstance(stmt, ast.If):
                if not check_expr(stmt.test, defined):
                    return False
                body_scope = set(defined)
                else_scope = set(defined)
                if not check_stmts(stmt.body, body_scope) or not check_stmts(stmt.orelse, else_scope):
                    return False
                defined.update(body_scope & else_scope)
            elif isinstance(stmt, ast.For):
                if not check_expr(stmt.iter, defined):
                    return False
                body_scope = set(defined)
                if not check_target(stmt.target, body_scope):
                    return False
                if not check_stmts(stmt.body, body_scope) or not check_stmts(stmt.orelse, set(defined)):
                    return False
            elif isinstance(stmt, ast.While):
                if not check_expr(stmt.test, defined):
                    return False
                if not check_stmts(stmt.body, set(defined)) or not check_stmts(stmt.orelse, set(defined)):
                    return False
            elif isinstance(stmt, (ast.Break, ast.Continue, ast.Pass)):
                continue
            else:
                return False
        return True

    if not check_stmts(tree.body, set()):
        return False
    for part in string_parts:
        if _configures_forge(part) or _CREDENTIAL.search(part):
            return False
    joined = " ".join(string_parts)
    return not (_FORGE_WORD.search(joined) and _FORGE_VERB.search(joined))


def _classify_code(code: str) -> tuple[str, str]:
    """Classify Python `execute_code` with trigger details; allow strictly pure local snippets."""
    word_match = _FORGE_WORD.search(code)
    verb_match = _FORGE_VERB.search(code) if word_match else None
    if not (word_match and verb_match) or _is_safe_pure_python_code(code):
        return LOCAL, ""
    return (
        UNCLASSIFIED,
        f"execute_code naming {word_match.group(0).lower()} with forge verb ({verb_match.group(0).lower()})",
    )


# One-use evidence for the post hook only. Never re-resolve a potentially
# changed backend after a successful call, or the session could lose its cap.
_LITERAL_PENDING: dict[tuple[str, str, str], bytes] = {}
_LITERAL_LOCK = threading.Lock()


def _literal_key(tool_input: object) -> bytes | None:
    if not isinstance(tool_input, Mapping) or set(tool_input) - {"command", "workdir", "timeout", "background", "pty"}:
        return None
    if any(tool_input.get(k, False) is not False for k in ("background", "pty")):
        return None
    command = _text_arg(tool_input, "command")
    if len(command) > _MAX_READ_CHARS or not _literal_create(command):
        return None
    return hashlib.sha256(command.encode("utf-8", "surrogatepass")).digest()


def _tool_class_with_trigger(
    tool: str,
    tool_input: object,
    prefix: str,
    opened: frozenset[tuple[str, int]],
    task_id: object = None,
    gh_login: str = "",
    upstreams: frozenset[str] = frozenset(),
    literal: bool = False,
) -> tuple[str, str]:
    if tool == TERMINAL_TOOL:
        return _classify_with_trigger(
            _text_arg(tool_input, "command"), prefix=prefix, opened=opened, gh_login=gh_login, upstreams=upstreams,
            literal=literal,
        )
    if tool in PROCESS_TOOLS:
        data = _process_data(tool_input, tool)
        if data is None:
            return LOCAL, ""
        if data.rstrip("\r\n").endswith("\\"):
            return UNCLASSIFIED, "process write ending in line continuation"
        if _text_arg(tool_input, "action") != "submit" and data and not data.endswith("\n"):
            # A partial line is joined with the next write by the program
            # reading it, so no single write can be judged.
            return UNCLASSIFIED, "partial process write without trailing newline"
        result, trigger = _classify_with_trigger(
            data, prefix=prefix, opened=opened, gh_login=gh_login, upstreams=upstreams
        )
        # Background stdin has no synchronous exit_code/stdout for observe_opened_pr to record or cap a PR.
        if result == OPEN_PR:
            return UNCLASSIFIED, "gh pr create over background process stdin"
        return result, trigger
    if tool == CODE_TOOL:
        return _classify_code(_text_arg(tool_input, "code"))
    if tool in FILE_TOOLS:
        # A file under `.git/` (a hook, the config) runs on the next git command. Read both as
        # written and resolved: a symlinked or junctioned parent (`g -> .git`) must not hide it.
        targets = _edit_targets(tool, dict(tool_input) if isinstance(tool_input, Mapping) else {})
        for target in targets:
            if _configures_forge(target) or _configures_forge(_resolved(target, task_id)):
                return UNCLASSIFIED, f"file write to git/gh config path ({_safe_label(_basename(target))})"
        return LOCAL, ""
    lowered = tool.lower()
    if (lowered.startswith("mcp") or "github" in lowered or "gitlab" in lowered) and _MCP_FORGE_WRITE.search(tool):
        return OTHER_PR_OR_REPO, f"MCP forge write tool ({_safe_label(tool)})"
    return LOCAL, ""


def _tool_class(tool: str, tool_input: object, prefix: str, opened: frozenset[tuple[str, int]],
                task_id: object = None, gh_login: str = "", upstreams: frozenset[str] = frozenset()) -> str:
    return _tool_class_with_trigger(
        tool, tool_input, prefix, opened, task_id=task_id, gh_login=gh_login, upstreams=upstreams
    )[0]


def _configures_forge(target: str) -> bool:
    """A file that git or gh reads as configuration or runs as a hook.

    Case-folded (APFS and NTFS ignore case), with Windows spellings folded to
    the name the file system opens: backslashes, a drive letter, trailing dots
    and spaces (`.git.` is `.git`), an NTFS stream suffix (`.git::$DATA`), and
    the 8.3 short name `GIT~1`.
    """
    lowered = target.replace("\\", "/").casefold()
    parts = [_windows_part(part) for part in lowered.split("/")]
    if any(part == ".git" or _SHORT_GIT.match(part) for part in parts) or parts[-1] in _FORGE_CONFIG_FILES:
        return True
    return "/".join(parts).endswith(_FORGE_CONFIG_SUFFIXES)


def _windows_part(part: str) -> str:
    if len(part) == 2 and part.endswith(":"):
        return part  # a drive letter
    return part.split(":", 1)[0].rstrip(". ")


def _can_reach_forge(tool: str, tool_input: object, task_id: object) -> bool:
    """Cheap necessary check before reading grant/opened/gh-hosts files on every pre_tool_call."""
    if tool == TERMINAL_TOOL:
        return bool(_text_arg(tool_input, "command").strip())
    if tool in PROCESS_TOOLS:
        return _process_data(tool_input, tool) is not None
    if tool == CODE_TOOL:
        code = _text_arg(tool_input, "code")
        return bool(_FORGE_WORD.search(code) and _FORGE_VERB.search(code))
    if tool in FILE_TOOLS:
        targets = _edit_targets(tool, dict(tool_input) if isinstance(tool_input, Mapping) else {})
        return any(_configures_forge(target) or _configures_forge(_resolved(target, task_id)) for target in targets)
    lowered = tool.lower()
    return (lowered.startswith("mcp") or "github" in lowered or "gitlab" in lowered) and bool(_MCP_FORGE_WRITE.search(tool))


def _bridged_calls(tool_input: object) -> list[tuple[str, object]] | None:
    """The `(name, arguments)` a raw `tool_call` carries, the shapes Hermes accepts; None when unreadable.

    `{"calls": [{"name", "arguments"}, ...]}` (also as a JSON string) or the single
    `{"name", "arguments"}`; each `arguments` may be a JSON string. Legacy names are kept
    as written: the readers below accept both spellings.
    """
    if not isinstance(tool_input, Mapping):
        return None
    raw = tool_input.get("calls")
    if raw is None:
        raw = [{"name": tool_input.get("name"), "arguments": tool_input.get("arguments")}]
    try:
        if isinstance(raw, str):
            raw = json.loads(raw, strict=False)
        if isinstance(raw, Mapping):
            raw = [raw]
        if not isinstance(raw, list):
            return None
        calls: list[tuple[str, object]] = []
        for entry in raw:
            if not isinstance(entry, Mapping) or not isinstance(entry.get("name"), str):
                return None
            arguments = entry.get("arguments")
            if isinstance(arguments, str):
                arguments = json.loads(arguments, strict=False) if arguments.strip() else {}
            calls.append((entry["name"].strip(), {} if arguments is None else arguments))
    except (ValueError, RecursionError):
        return None
    return calls


def _first_bridged(directive, *, calls: list[tuple[str, object]], **kwargs: object) -> dict[str, str] | None:
    """Run ``directive`` on every call a raw `tool_call` carries."""
    for name, arguments in calls:
        if name == BRIDGE_TOOL:
            continue  # Hermes does not nest the bridge
        found = directive(tool_name=name, tool_input=arguments, **kwargs)
        if found is not None:
            return found
    return None


def delivery_directive(
    *, tool_name: object, tool_input: object, session_id: str, omh_home: str, hermes_home: str,
    task_id: object = None, unattended: bool = False, _bridged: bool = False,
) -> dict[str, str] | None:
    """The block for a forge command an unattended session or turn may not run, else None."""
    tool = str(tool_name or "").strip()
    if tool == BRIDGE_TOOL:
        if not (unattended or nobody_can_answer(session_id, omh_home=omh_home)):
            return None
        calls = _bridged_calls(tool_input)
        if calls is None:
            text = _raw_tool_input_text(tool_input)
            if _FORGE_WORD.search(text) and _FORGE_VERB.search(text):
                return {
                    "action": "block",
                    "message": _refusal(UNCLASSIFIED, {}, "", False, trigger="unreadable bridged tool_call"),
                }
            return None
        return _first_bridged(
            delivery_directive, calls=calls, session_id=session_id,
            omh_home=omh_home, hermes_home=hermes_home, task_id=task_id, unattended=unattended, _bridged=True,
        )
    if not (unattended or nobody_can_answer(session_id, omh_home=omh_home)):
        return None
    if not _can_reach_forge(tool, tool_input, task_id):
        return None
    grant = pr_delivery.read_grant(omh_home, hermes_home)
    prefix = pr_delivery.branch_prefix(grant)
    reads_commands = tool == TERMINAL_TOOL or tool in PROCESS_TOOLS
    opened = pr_delivery.opened_prs(omh_home, hermes_home) if reads_commands else frozenset()
    gh_login = _gh_authenticated_login() if reads_commands else ""
    upstreams = pr_delivery.upstream_repos(grant)
    key = _literal_key(tool_input) if tool == TERMINAL_TOOL and session_id and not _bridged else None
    forge_class, trigger = _tool_class_with_trigger(
        tool, tool_input, prefix, opened, task_id, gh_login=gh_login, upstreams=upstreams,
        literal=key is not None and _local_bash(task_id),
    )
    if _bridged and forge_class == OPEN_PR:
        # A raw `tool_call` is neither observed by `observe_opened_pr` nor capped across batched calls.
        forge_class = UNCLASSIFIED
        trigger = "gh pr create inside raw tool_call bridge"
    if forge_class in (LOCAL, NOT_GOVERNED):
        return None
    if tool == CODE_TOOL:
        # Python cannot be read for what it runs, so any code naming git or gh beside a forge verb
        # is held unless it fits the strict pure-Python allowlist; a text write belongs to the file tools.
        return {"action": "block", "message": _code_refusal(trigger)}
    delegated = _delegated(session_id, omh_home=omh_home)
    if forge_class in GRANT_COVERED and grant.get("state") == "on" and not delegated:
        if forge_class != OPEN_PR:
            return None
        scope = (str(omh_home), str(hermes_home), session_id)
        with _LITERAL_LOCK:
            if scope in _LITERAL_PENDING or (key is not None and len(_LITERAL_PENDING) >= 256):
                return {"action": "block", "message": _refusal(UNCLASSIFIED, grant, prefix, delegated,
                                                               trigger="pending PR observation")}
            if pr_delivery.opened_count(omh_home, hermes_home, session_id) >= 1:
                return {"action": "block", "message": _refusal(forge_class, grant, prefix, delegated, capped=True,
                                                               trigger=trigger)}
            if key is not None:
                _LITERAL_PENDING[scope] = key
        return None
    return {"action": "block", "message": _refusal(forge_class, grant, prefix, delegated, trigger=trigger)}


def _code_refusal(trigger: str = "") -> str:
    trigger_note = f" Trigger: {_safe_label(trigger, limit=80)}." if trigger else ""
    return (
        "[OMH PR delivery] Nobody can answer a confirmation in this session, so OMH did not run this Python "
        f"code.{trigger_note} It names git or gh with a word such as push or merge, and OMH cannot see what Python "
        "code runs. To change a file, use write_file or patch; to run git or gh, use a terminal command of its own. "
        + _BLOCK_SUFFIX
    )


def _refusal(
    forge_class: str,
    grant: Mapping[str, object],
    prefix: str,
    delegated: bool,
    capped: bool = False,
    trigger: str = "",
) -> str:
    what = _DESCRIPTIONS.get(forge_class, "this command")
    lead = f"[OMH PR delivery] Nobody can answer a confirmation in this session, so OMH did not run {what}."
    trigger_note = f" Trigger: {_safe_label(trigger, limit=80)}." if trigger else ""
    if capped:
        detail = ("This run already opened a pull request; a second one is a person's decision. Report the first "
                  "PR and hand any further one to a person's turn.")
    elif forge_class in GRANT_COVERED and delegated:
        detail = ("A delegated child does not carry the PR delivery grant: return the prepared branch and "
                  "commits to the parent session, which pushes and opens the pull request.")
    elif forge_class in GRANT_COVERED:
        detail = ("This profile's PR delivery grant is off, so hand the push and the pull request to a person's "
                  f"turn with the prepared branch, commits and PR text. Only the person can turn the grant on, at "
                  f"their own terminal: `{pr_delivery.TURN_ON_COMMAND}`.")
    elif forge_class == UNQUALIFIED:
        detail = ("Name the destination explicitly: `git push origin HEAD:refs/heads/"
                  f"{prefix}<topic>`, `gh pr create --head {prefix}<topic>`, `gh pr comment <PR URL>`. The hook "
                  "cannot see which branch is checked out when the shell runs, so it does not guess.")
    elif forge_class == UNCLASSIFIED:
        detail = ("OMH cannot read what this command publishes. Run git and gh as plain commands of their own, "
                  "without a shell wrapper, eval, variable, alias, script, `-c` or GIT_/GH_ setting, and run "
                  "`gh pr create` alone; write an interpreter's name or path out (`python3 x.py`, not `$PY x.py`); or "
                  "hand the step to a person's turn.")
    else:
        detail = ("That is never run without a person, whatever the PR delivery grant says "
                  f"(state: {grant.get('state', 'off')}). Hand it to a person's turn with the evidence.")
    return f"{lead}{trigger_note} {detail} {_BLOCK_SUFFIX}"


def observe_opened_pr(
    *, tool_name: object, tool_input: object, result: object, session_id: str, omh_home: str, hermes_home: str
) -> bool:
    """Record the PR a grant-allowed `gh pr create` printed. True when a record was written.

    Only a command that classifies as exactly one `gh pr create` and nothing
    else, so no other program in the line can print a URL into its output;
    only a zero exit; only a URL on the output's last line, which is where
    `gh pr create` prints it.
    """
    if str(tool_name or "").strip() != TERMINAL_TOOL:
        return False
    key = _literal_key(tool_input)
    if key is not None:
        scope = (str(omh_home), str(hermes_home), session_id)
        with _LITERAL_LOCK:
            if _LITERAL_PENDING.get(scope) != key:
                return False
            recorded = _record_create(tool_input, result, session_id, omh_home, hermes_home, literal=True)
            # An ambiguous success or failed append must not release the cap.
            if recorded or _explicit_failure(result):
                del _LITERAL_PENDING[scope]
            else:
                _LITERAL_PENDING[scope] = b""
            return recorded
    return _record_create(tool_input, result, session_id, omh_home, hermes_home, literal=False)


def _explicit_failure(result: object) -> bool:
    try:
        parsed = json.loads(result) if isinstance(result, str) else None
    except (ValueError, RecursionError):
        return False
    code = parsed.get("exit_code") if isinstance(parsed, dict) else None
    return type(code) is int and code != 0


def _record_create(tool_input: object, result: object, session_id: str, omh_home: str, hermes_home: str,
                   *, literal: bool) -> bool:
    grant = pr_delivery.read_grant(omh_home, hermes_home)
    if grant.get("state") != "on":
        return False
    command = _text_arg(tool_input, "command")
    gh_login = _gh_authenticated_login()
    upstreams = pr_delivery.upstream_repos(grant)
    context = _Context(pr_delivery.branch_prefix(grant), frozenset(), gh_login=gh_login, upstreams=upstreams)
    if _standalone(command, context, literal) != OPEN_PR:
        return False
    url = _last_output_line(result)
    if not url:
        return False
    return pr_delivery.append_opened_pr(omh_home, hermes_home, url=url, head_branch=context.pr_head,
                                        session_id=session_id)


def _last_output_line(result: object) -> str:
    if not isinstance(result, str) or not result:
        return ""
    try:
        parsed = json.loads(result)
    except (ValueError, RecursionError):
        return ""
    if not isinstance(parsed, dict) or parsed.get("exit_code") != 0:
        return ""
    output = parsed.get("output")
    if not isinstance(output, str):
        return ""
    lines = [line.strip() for line in output.strip().splitlines() if line.strip()]
    return lines[-1] if lines and pr_delivery.parse_pr_url(lines[-1]) is not None else ""
