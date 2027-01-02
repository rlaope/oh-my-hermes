"""Shared fixture parent inside the run-owned temporary directory (issue #1731).

A killed interpreter -- a cancelled suite, a SIGKILL, a CI timeout -- never
runs a `TemporaryDirectory` finalizer or an `addCleanup` callback, so temp
dirs scattered across the system temp directory accumulate invisibly.
Measured on the owner's machine on 2026-09-19: 2,926
`omh-worktree-diagnostic-*` dirs from `tests/test_fanout_worktree_diagnostics.py`
and 494 `omh-test-home-*` dirs from `tests/_local_package.py`, both created
with a bare `TemporaryDirectory(prefix=...)` in the system temp directory
with no shared, discoverable parent.

The run-owned parent comes from `_run_temp`; `omh-test-tmp` groups fixtures
inside it. Normal test runs no longer scan or sweep any shared directory.
The explicit legacy sweep below remains covered by its existing tests.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import tempfile
from tempfile import TemporaryDirectory
import time
from typing import TypeVar

_Project = TypeVar("_Project")

_PARENT_NAME = "omh-test-tmp"
_STALE_AFTER_SECONDS = 24 * 60 * 60

def test_temp_root() -> Path:
    """Group test fixtures inside the run-owned temp directory."""
    root = Path(tempfile.gettempdir()) / _PARENT_NAME
    root.mkdir(parents=True, exist_ok=True)
    return root


def make_test_tempdir(prefix: str) -> "TemporaryDirectory[str]":
    """A `TemporaryDirectory` under the run-local fixture parent."""
    return TemporaryDirectory(prefix=prefix, dir=str(test_temp_root()))


@contextmanager
def temporary_root(*, resolve: bool = False) -> Iterator[Path]:
    """Expose a Path for the lifetime of a standard TemporaryDirectory."""
    with TemporaryDirectory() as name:
        root = Path(name)
        yield root.resolve() if resolve else root


@contextmanager
def temporary_path(name: str, *, resolve: bool = False) -> Iterator[Path]:
    """Yield an uncreated child inside a fresh standard temporary directory."""
    with TemporaryDirectory() as directory:
        path = Path(directory) / name
        yield path.resolve() if resolve else path


@contextmanager
def temporary_profile_workspace(build: Callable[..., _Project]) -> Iterator[tuple[Path, _Project]]:
    """Keep the root next to a profile built with explicitly named homes."""
    with temporary_root() as root:
        yield root, build(omh_home=root / ".omh", hermes_home=root / ".hermes")


@contextmanager
def temporary_profile_paths(build: Callable[..., _Project]) -> Iterator[_Project]:
    """Construct a profile by keyword without resolving either home."""
    with temporary_root() as root:
        yield build(omh_home=root / ".omh", hermes_home=root / ".hermes")


@contextmanager
def temporary_homes() -> Iterator[tuple[Path, Path, Path]]:
    """Provide a fresh directory and its two uncreated home paths."""
    with temporary_root() as root:
        yield root, root / ".omh", root / ".hermes"


@contextmanager
def temporary_project(build: Callable[[Path], _Project]) -> Iterator[_Project]:
    """Build a test's own fixture in a fresh directory and keep it alive through the check."""
    with temporary_root() as root:
        yield build(root)


@contextmanager
def temporary_project_from_name(build: Callable[[str], _Project]) -> Iterator[_Project]:
    """Keep the original directory string for builders that take a name instead of a Path."""
    with TemporaryDirectory() as name:
        yield build(name)


@contextmanager
def temporary_omh_workspace(resolve: Callable[[Path, Path], _Project]) -> Iterator[tuple[Path, _Project]]:
    """Expose the scratch root alongside its resolved OMH and Hermes homes."""
    with temporary_root() as root:
        yield root, resolve(root / ".omh", root / ".hermes")


@contextmanager
def temporary_omh_paths(resolve: Callable[[Path, Path], _Project]) -> Iterator[_Project]:
    """Use the caller's resolver for isolated sibling OMH and Hermes homes."""
    with temporary_root() as root:
        yield resolve(root / ".omh", root / ".hermes")


def _sweep(root: Path, *, stale_after_seconds: float = _STALE_AFTER_SECONDS) -> None:
    """Best-effort removal of entries under `root` older than the bound.

    Exposed (leading underscore, imported directly in tests) so
    `tests/test_test_temp_root.py` can exercise it with an artificially aged
    entry instead of waiting on the real 24h bound.
    """
    now = time.time()
    try:
        entries = list(os.scandir(root))
    except OSError:
        return
    for entry in entries:
        try:
            if entry.is_symlink():
                continue  # never follow a symlink out of the parent
            if not entry.is_dir(follow_symlinks=False):
                continue
            age = now - entry.stat(follow_symlinks=False).st_mtime
        except OSError:
            continue  # raced with another sweeper or the owner; ignore and move on
        if age < stale_after_seconds:
            continue  # stay off anything younger than the bound
        shutil.rmtree(entry.path, ignore_errors=True)


try:
    import _run_temp  # noqa: F401  (private temp directory for this run)
except ImportError:
    from . import _run_temp  # noqa: F401  (private temp directory for this run)
