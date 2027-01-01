"""Shared discovery rules and bounded reads for static analysis."""
from __future__ import annotations

from fnmatch import fnmatchcase
import os
from pathlib import Path
import re
import stat

MAX_SOURCE_BYTES = 512 * 1024
_SECRET = re.compile(r"(?:^|[._-])(?:secrets?|credentials?|keys?|id_rsa|id_ed25519|pem|p12|pfx)(?:[._-]|$)", re.I)


def sensitive(name: str) -> bool:
    return name.lower().startswith(".env") or bool(_SECRET.search(name))


class BinarySource(ValueError):
    """Excluded rather than a parser error."""


def read_source(path: Path, *, errors: str = "strict") -> str:
    return read_source_bytes(path).decode("utf-8-sig", errors).replace("\r\n", "\n").replace("\r", "\n")


def read_source_bytes(path: Path) -> bytes:
    # The scanner starts at a canonical root. Refuse even an in-tree link,
    # including a redirected directory or a Windows junction.
    try:
        # Most directories have no .gitignore or go.mod. Check the leaf first
        # so a missing manifest costs one lookup, not a full parent walk.
        if not stat.S_ISREG(path.lstat().st_mode) or path.resolve(strict=True) != path:
            raise OSError("not a regular repository file")
    except RuntimeError as exc:
        raise OSError("unresolvable source") from exc
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise OSError("not a regular repository file")
        data = stream.read(MAX_SOURCE_BYTES + 1)
    if len(data) > MAX_SOURCE_BYTES or b"\0" in data:
        raise BinarySource("not bounded text")
    return data


# (base depth, directory only, negated, segments). Bare names match at
# any depth. A leading slash anchors even a single name to its ignore file.
Rule = tuple[int, bool, bool, tuple[str, ...]]


class IgnoreRules:
    """Match bare literals in one lookup and test only globs that can override them."""

    def __init__(self, rules: list[Rule]) -> None:
        self.rules = rules
        self._files: dict[str, tuple[int, bool]] = {}
        self._directories: dict[str, tuple[int, bool]] = {}
        self._patterns: list[tuple[int, Rule]] = []
        for index, rule in enumerate(rules):
            depth, dirs_only, negated, pattern = rule
            if depth == -1 and not any(char in pattern[0] for char in "*?["):
                self._directories[pattern[0]] = index, not negated
                if not dirs_only:
                    self._files[pattern[0]] = index, not negated
            else:
                self._patterns.append((index, rule))
        self._patterns.reverse()

    def ignored(self, parts: tuple[str, ...], directory: bool) -> bool:
        name = parts[-1]
        literal = self._directories if directory else self._files
        cutoff, excluded = literal.get(name, (-1, False))
        for index, (depth, dirs_only, negated, pattern) in self._patterns:
            if index < cutoff:
                break
            if dirs_only and not directory:
                continue
            matched = fnmatchcase(name, pattern[0]) if depth == -1 else _matches(parts[depth:], pattern)
            if matched:
                return not negated
        return excluded


def ignore_rules(directory: str, depth: int, inherited: IgnoreRules) -> IgnoreRules:
    try:
        text = read_source(Path(directory) / ".gitignore")
    except FileNotFoundError:
        return inherited
    rules = []
    for line in text.splitlines():
        line = line.rstrip()
        if not line or line.startswith("#"):
            continue
        pattern = line.removeprefix("!").removesuffix("/")
        if not pattern:
            continue
        pattern = pattern.replace(r"\ ", " ").replace(r"\#", "#").replace(r"\!", "!")
        rules.append((depth if "/" in pattern else -1, line.endswith("/"), line.startswith("!"),
                      tuple(pattern.removeprefix("/").split("/"))))
    return IgnoreRules(inherited.rules + rules) if rules else inherited


def _matches(parts: tuple[str, ...], pattern: tuple[str, ...]) -> bool:
    if len(parts) != len(pattern) and "**" not in pattern:
        return False
    # Advance a set of positions instead of backtracking on repeated **.
    positions = {0}
    for i, token in enumerate(pattern):
        if token == "**":
            # A trailing slash-star-star matches contents, not the parent.
            start = min(positions) + int(i == len(pattern) - 1)
            positions = set(range(start, len(parts) + 1))
        else:
            positions = {i + 1 for i in positions if i < len(parts) and fnmatchcase(parts[i], token)}
        if not positions:
            return False
    return len(parts) in positions
