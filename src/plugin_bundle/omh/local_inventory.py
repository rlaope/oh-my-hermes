"""Compare a turn's explicit file edits with their pre-edit bytes.

This ledger belongs to one turn. It stores only paths, digests and edit state,
never file contents. Unknown writes disable argument repair. The host's own
mutation list remains the source of truth when checking the final report.
"""

from __future__ import annotations

from collections.abc import Callable
import hashlib
import json
import os
import re
import stat
import threading

from .local_deliverable import (
    _MAX_BYTES, _MAX_PATHS, _object, _readable, _reject_constant, _relative,
    read_workspace_text, relative_path,
)

_MAX_FILES = 32


def _digest(root: str, path: str) -> bytes | None:
    try:
        text = read_workspace_text(root, path)
    except FileNotFoundError:
        # A missing workspace does not prove that a file was absent.
        if not stat.S_ISDIR(os.stat(root, follow_symlinks=False).st_mode):
            raise ValueError("missing workspace")
        return None
    # The secure reader decodes binary input without newline conversion.
    return hashlib.sha256(text.encode("utf-8")).digest()


class NetInventory:
    def __init__(self) -> None:
        self._root: str | None = None
        self._original: dict[str, bytes | None] = {}
        self._pending: dict[str, bytes | None] = {}
        self._edited: set[str] = set()
        self._failed: dict[str, bytes | None] = {}
        self._failures_checked = False
        self._complete = True
        # Per turn only. Never perform these reads under the session registry lock.
        self._lock = threading.Lock()

    def invalidate(self) -> None:
        """Stop taking baselines once a write might have escaped observation."""
        with self._lock:
            self._complete = False

    def before(self, root: str, path: str) -> bool:
        """Record the first baseline and report whether tracking is reliable."""
        with self._lock:
            if not self._complete:
                return False
            self._failures_checked = False
            try:
                name = relative_path(root, path)
                if self._root is None:
                    self._root = root
                if self._root != root or name in self._pending:
                    self._complete = False
                    return False
                if name not in self._original and len(self._original) >= _MAX_FILES:
                    self._complete = False
                    return False
                before = _digest(root, name)
                if name in self._failed and self._failed[name] != before:
                    self._complete = False
                    return False
                self._original.setdefault(name, before)
                self._pending[name] = before
                return True
            except (OSError, ValueError):
                self._complete = False
                return False

    def after(self, root: str, path: str, *, success: bool = True) -> None:
        """Only a paired, successful tool result can contribute an edit."""
        with self._lock:
            try:
                name = relative_path(root, path)
                if self._root != root or name not in self._pending:
                    self._complete = False
                    return
                before = self._pending.pop(name)
                if success:
                    self._edited.add(name)
                    self._failed.pop(name, None)
                elif _digest(root, name) == before:
                    # A failed retry might follow a successful edit. Verify
                    # against this attempt, not against the turn's first bytes.
                    self._failed[name] = before
                else:
                    self._complete = False
            except (OSError, ValueError):
                self._complete = False

    def covers(self, root: str, paths: list[str]) -> bool:
        """Use the latest complete comparison. Never read paths from claims."""
        with self._lock:
            return bool(self._root is not None and self._root == root and self._complete and not self._pending
                        and (not self._failed or self._failures_checked)
                        and isinstance(paths, list) and len(paths) <= _MAX_FILES
                        and all(isinstance(p, str) and p in self._original for p in paths))

    def net_paths(self, root: str, observed: object = None) -> frozenset[str] | None:
        """Subtract only proven byte-for-byte restorations from observed writes.

        Without a host list, require a complete history with no pending edits.
        Recheck current bytes even after a tool succeeded. A later edit can
        restore a file or change it again.
        """
        with self._lock:
            self._failures_checked = False
            if observed is None:
                if not self._complete or self._pending or not self._original or self._root != root:
                    return None
                paths = self._edited.copy()
                # Even an omitted failed attempt can hide a partial mutation.
                compare = self._edited | self._failed.keys()
            else:
                if (not isinstance(observed, (list, tuple, set, frozenset))
                        or len(observed) > _MAX_PATHS or not isinstance(root, str) or not os.path.isabs(root)):
                    return None
                try:
                    paths = {relative_path(root, p) for p in observed}
                except ValueError:
                    return None
                if self._root != root:
                    return frozenset(paths)
                compare = (paths & self._edited) - self._pending.keys()
            for name in compare:
                try:
                    current = _digest(root, name)
                    if observed is None and name in self._failed and current != self._failed[name]:
                        self._complete = False
                        return None
                    if current == self._original[name]:
                        paths.discard(name)
                except (OSError, ValueError):
                    if observed is None:
                        return None
            self._failures_checked = observed is None
            return frozenset(paths)


_WHITESPACE = re.compile(r"[ \t\r\n]*")


def _safe_paths(paths: list | frozenset) -> bool:
    return len(paths) <= _MAX_FILES and all(
        isinstance(p, str) and re.fullmatch(r"[\w./-]{1,255}", p) and _readable(_relative(p))
        for p in paths
    )


def repair_report(
    content: str, expected: frozenset[str], *, covers: Callable[[list[str]], bool] | None = None,
) -> str | None:
    """Replace only an existing top-level JSON path array. Preserve other bytes."""
    # Bound nesting before decoding regardless of the host recursion limit.
    # Counting brackets inside strings can conservatively leave a report alone.
    if (not isinstance(content, str) or len(content) > _MAX_BYTES
            or content.count("[") + content.count("{") > 256
            or not isinstance(expected, frozenset)):
        return None
    decoder = json.JSONDecoder(object_pairs_hook=_object, parse_constant=_reject_constant)
    try:
        if len(content.encode("utf-8")) > _MAX_BYTES or not _safe_paths(expected):
            return None
        obj = decoder.decode(content)
        if not isinstance(obj, dict):
            return None
        claimed = obj.get("changed_paths")
        if (not isinstance(claimed, list) or not _safe_paths(claimed)
                or len(set(claimed)) != len(claimed) or set(claimed) == expected
                or (covers is not None and not covers(claimed))):
            return None
        # The complete document has already been validated, including duplicate
        # keys. Walk only top-level members, skipping nested values as one unit.
        pos = content.index("{") + 1
        for key in obj:
            _, end = decoder.raw_decode(content, _WHITESPACE.match(content, pos).end())
            start = _WHITESPACE.match(content, content.index(":", end) + 1).end()
            _, end = decoder.raw_decode(content, start)
            if key == "changed_paths":
                repaired = content[:start] + json.dumps(sorted(expected)) + content[end:]
                return repaired if len(repaired.encode("utf-8")) <= _MAX_BYTES else None
            pos = content.index(",", end) + 1
    except (ValueError, RecursionError):
        return None
    return None
