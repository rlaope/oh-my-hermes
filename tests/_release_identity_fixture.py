"""Git responses for the release identity and revision-binding suites."""

from __future__ import annotations

from types import SimpleNamespace

COMMIT = "a" * 40
TREE = "b" * 40
OTHER_COMMIT = "c" * 40
OTHER_TREE = "d" * 40


def fake_git_runner(*, commit: str = COMMIT, tree: str = TREE, porcelain: str = "", fail: bool = False):
    def runner(command, **kwargs):
        if fail:
            raise OSError("git is not available")
        args = list(command)
        if args[-2:] == ["rev-parse", "HEAD"]:
            return SimpleNamespace(returncode=0, stdout=commit + "\n", stderr="")
        if args[-2:] == ["rev-parse", "HEAD^{tree}"]:
            return SimpleNamespace(returncode=0, stdout=tree + "\n", stderr="")
        if "status" in args:
            return SimpleNamespace(returncode=0, stdout=porcelain, stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="unexpected command")

    return runner
