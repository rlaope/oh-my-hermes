"""Inspect an explicitly requested JSON file against this turn's observed writes.

The host owns the mutation list. It may include a deleted file or a repeated
write. A matching report does not establish test coverage or correctness.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
import re
import stat
from typing import BinaryIO, NamedTuple

from .host_observation import PLUGIN_HOST_SENSITIVE_PATTERNS

_MAX_BYTES = 65_536
_MAX_PATHS = 256
_SENSITIVE = re.compile(
    r"(?:^|[./_-])(?:env|id_rsa|id_ed25519|credentials?|secrets?|tokens?|passwords?|"
    r"api[_-]?keys?|auth|private[_-]?keys?)(?:$|[./_-])", re.I,
)
# A literal destination in an imperative. A mention, example or question
# about a JSON file should not add a new requirement to a turn.
_START = r"(?:^[ \t]*|[.!?][ \t]+)"
_DEST = r"(?P<quote>[`\"']?)(?P<path>[\w./-]{1,500}\.json)(?P=quote)"
_EN = re.compile(
    _START + r"(?:please +)?(?:write|save) +"
    r"(?:the +)?(?:(?:final +)?(?:machine +)?(?:answer|result|report|output) +as +)?"
    r"json +to +" + _DEST + r"(?= *[.,!](?:\s|$)| *$| +in the (?:working directory|workspace)\b)", re.I | re.M,
)
_KO = re.compile(
    _START + r"(?:결과(?:를|물을)? *|답변을 *)?(?:json(?:으로|을)? +)?"
    + _DEST + r"(?:에|로) *(?:json으로 *)?(?:저장|작성)(?:해(?: *줘요?| *주세요| *주십시오)?|하세요)?[.! \t]*$",
    re.I | re.M,
)
_CHANGED = re.compile(
    _START + r"(?:return +json +with|include) +`?changed_paths\b|"
    r"\bchanged_paths`?(?:를|을)? *포함(?:해|하여|해서|$)", re.I | re.M,
)


@dataclass(frozen=True)
class Deliverable:
    path: str
    changed_paths: bool


def _relative(name: object) -> str:
    """Validate an unambiguous relative path without expanding or normalizing it."""
    if (not isinstance(name, str) or not name or len(name) > 512 or not name.isprintable()
            or any(c in name for c in "\\:%") or name.startswith("~")):
        raise ValueError("unsupported path")
    parts = name.split("/")
    if len(parts) > 24 or any(not s or s.endswith((".", " ")) or s.startswith(" ") for s in parts):
        raise ValueError("ambiguous path")
    return name


def validate_workspace_relative(name: object) -> str:
    """Reject references to repository metadata in a declared output."""
    path = _relative(name)
    if ".git" in path.casefold().split("/"):
        raise ValueError("unsupported deliverable path")
    return path


def _readable(name: str) -> bool:
    return (name.lower().endswith((".py", ".pyi", ".json"))
            and not any(s.startswith(".") for s in name.split("/")[:-1])
            and not _SENSITIVE.search(name))


def safe_hint_path(path: str, *, requested_report: bool = False) -> bool:
    """Limit file names repeated in model guidance to ordinary public paths."""
    try:
        _relative(path)
    except ValueError:
        return False
    # The user may explicitly request a dotfile for the report. Never
    # discover or advertise hidden source files by walking the project.
    leaf = path.split("/")[-1]
    allowed = not leaf.startswith(".") or (requested_report and leaf.endswith(".json") and not leaf.startswith(".."))
    return bool(_readable(path) and allowed
                and re.fullmatch(r"[\w./-]{1,140}", path, re.ASCII)
                and not re.search(r"sk-|hf_|github_pat_|[a-zA-Z0-9]{40,}", path, re.I)
                and not any(word in path.casefold() for word in PLUGIN_HOST_SENSITIVE_PATTERNS))


def instruction_lines(text: str) -> Iterator[str]:
    """Ignore Markdown quotations, indented examples and matched or open code fences."""
    fence = ""
    for line in text.splitlines():
        stripped = line.lstrip()
        if fence:
            marker = stripped.rstrip()
            if len(marker) >= len(fence) and not marker.strip(fence[0]):
                fence = ""
            continue
        if start := re.match(r"^(?:`{3,}|~{3,})", stripped):
            fence = start[0]
        elif not stripped.startswith(">") and not line.startswith(("    ", "\t")):
            yield line


def parse_deliverable(text: object) -> Deliverable | None:
    """Keep only an unambiguous destination and the explicit inventory requirement."""
    if not isinstance(text, str) or len(text) > _MAX_BYTES:
        return None
    if not re.search(r"\.json", text, re.I):
        return None
    text = "\n".join(instruction_lines(text))
    paths = {m["path"] for pattern in (_EN, _KO) for m in pattern.finditer(text)}
    if len(paths) != 1:
        return None
    try:
        name = _relative(paths.pop())
    except ValueError:
        return None
    if not _readable(name):
        return None
    return Deliverable(name, bool(_CHANGED.search(text)))


def relative_path(root: str, name: str) -> str:
    """Turn a host mutation path into a lexical workspace-relative name."""
    if not isinstance(root, str) or not os.path.isabs(root) or not isinstance(name, str):
        raise ValueError("missing workspace or path")
    prefix = root.rstrip("/") + "/"
    if name.startswith(prefix):
        name = name[len(prefix):]
    return _relative(name.removeprefix("./"))


@contextmanager
def _parent(root: str, relative: str) -> Iterator[tuple[int, str]]:
    """Open the workspace and each descendant directory without following links."""
    if (not isinstance(root, str) or not os.path.isabs(root)
            or not getattr(os, "O_NOFOLLOW", 0) or not getattr(os, "O_DIRECTORY", 0)
            or os.open not in os.supports_dir_fd or os.stat not in os.supports_dir_fd
            or os.stat not in os.supports_follow_symlinks or os.path.realpath(root) != root):
        raise ValueError("safe workspace access unavailable")
    *parts, leaf = _relative(relative).split("/")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        for part in parts:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd, leaf
    finally:
        os.close(fd)


def _check_file(info: os.stat_result) -> None:
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("not a single regular file")


class WorkspaceFileStamp(NamedTuple):
    device: int
    inode: int
    size: int
    mtime_ns: int
    ctime_ns: int


def workspace_file_stamp(root: str, relative: str) -> WorkspaceFileStamp:
    """Identify a regular file through its current workspace name without following links."""
    with _parent(root, relative) as (directory, leaf):
        info = os.stat(leaf, dir_fd=directory, follow_symlinks=False)
        return _file_stamp(info)


def _file_stamp(info: os.stat_result) -> WorkspaceFileStamp:
    _check_file(info)
    return WorkspaceFileStamp(info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@contextmanager
def open_workspace_file(root: str, relative: str, stamp: WorkspaceFileStamp) -> Iterator[BinaryIO]:
    """Reject replacement of a file or any ancestor link before or during a read."""
    with _parent(root, relative) as (directory, leaf):
        if _file_stamp(os.stat(leaf, dir_fd=directory, follow_symlinks=False)) != stamp:
            raise ValueError("workspace file changed")
        fd = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        if _file_stamp(os.fstat(fd)) != stamp:
            raise ValueError("workspace file changed")
        yield stream
        if _file_stamp(os.fstat(fd)) != stamp or workspace_file_stamp(root, relative) != stamp:
            raise ValueError("workspace file changed")


def read_workspace_text(root: str, relative: str) -> str:
    """Bounded UTF-8 read of a named workspace source or report. Never scan."""
    if not _readable(_relative(relative)):
        raise ValueError("unsupported workspace file")
    stamp = workspace_file_stamp(root, relative)
    with open_workspace_file(root, relative, stamp) as stream:
        if stamp.size > _MAX_BYTES:
            raise ValueError("oversize workspace file")
        data = stream.read(_MAX_BYTES + 1)
        if len(data) > _MAX_BYTES:
            raise ValueError("oversize workspace file")
    return data.decode("utf-8")


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate JSON key")
    return value


def _reject_constant(_: str) -> None:
    raise ValueError("non-finite JSON number")


def inspect_deliverable(spec: Deliverable, root: str | None, changed_paths: object) -> tuple[str, ...]:
    """Compare a requested report only when the host saw a write to that exact path."""
    if (not isinstance(spec, Deliverable) or not isinstance(root, str) or not os.path.isabs(root)
            or not isinstance(changed_paths, (list, tuple, set, frozenset)) or len(changed_paths) > _MAX_PATHS):
        return ("scope_unchecked",)
    try:
        name = _relative(spec.path)
        if not name.lower().endswith(".json") or not _readable(name):
            return ("scope_unchecked",)
        observed = {relative_path(root, p) for p in changed_paths}
    except ValueError:
        return ("scope_unchecked",)
    if name not in observed:
        return ("deliverable_unobserved",)
    observed.remove(name)
    try:
        raw = read_workspace_text(root, name)
    except FileNotFoundError:
        return ("deliverable_missing",)
    except UnicodeDecodeError:
        return ("deliverable_invalid",)
    except (OSError, ValueError):
        return ("scope_unchecked",)
    try:
        data = json.loads(raw, object_pairs_hook=_object, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return ("deliverable_invalid",)
    if not isinstance(data, dict) or not data:
        return ("deliverable_invalid",)
    if not spec.changed_paths:
        return ()
    # A report-only request can legitimately observe zero other writes.
    claimed = data.get("changed_paths")
    if (not isinstance(claimed, list) or len(claimed) != len(observed)
            or any(not isinstance(p, str) for p in claimed) or set(claimed) != observed):
        return ("scope_mismatch",)
    for path in observed:
        try:
            with _parent(root, path) as (directory, leaf):
                _check_file(os.stat(leaf, dir_fd=directory, follow_symlinks=False))
        except FileNotFoundError:
            continue  # The host can report a deleted file.
        except (OSError, ValueError):
            return ("scope_unchecked",)
    return ()


_MESSAGES = {
    "deliverable_unobserved": "Write the requested JSON file with a file tool before stopping.",
    "deliverable_missing": "The requested JSON file is missing. Write it before stopping.",
    "deliverable_invalid": "Replace the requested file with one non-empty UTF-8 JSON object without prose.",
    "scope_mismatch": "List every file you changed once in changed_paths, using workspace-relative paths. "
                      "Exclude the JSON report itself.",
    "scope_unchecked": "The file or change list could not be checked safely. Verify it or report the limitation.",
}


def explain(issues: tuple[str, ...]) -> str:
    """Return static guidance without echoing paths or file contents."""
    return " ".join(_MESSAGES.get(code, _MESSAGES["scope_unchecked"]) for code in issues)
