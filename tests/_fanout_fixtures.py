"""Shared real Git worktrees and stand-in agent results for dispatch tests."""

from __future__ import annotations

from pathlib import Path
import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from omh.system.paths import OmhPaths


def _git(repo: Path, *argv: str) -> str:
    completed = subprocess.run(["git", *argv], cwd=str(repo), check=True, capture_output=True, text=True)
    return completed.stdout.strip()


def _make_repo(root: Path, name: str = "repo", *, gitignore_lines: list[str] | None = None) -> tuple[Path, str]:
    repo = root / name
    repo.mkdir()
    _git(repo, "init", "-q")
    # Track one file so moving it produces a rename Git actually detects.
    (repo / "seed.txt").write_text("seed\n", encoding="utf-8")
    _git(repo, "add", "seed.txt")
    if gitignore_lines:
        (repo / ".gitignore").write_text("\n".join(gitignore_lines) + "\n", encoding="utf-8")
        _git(repo, "add", ".gitignore")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
    return repo, _git(repo, "rev-parse", "HEAD")


class _FakeCompleted:
    def __init__(self, returncode: int, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _ready(paths: OmhPaths, profile: str, **kwargs: object) -> dict[str, object]:
    return {"status": "ready", "profile": profile}
