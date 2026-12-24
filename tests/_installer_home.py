"""Keeps the installers under test out of the home of whoever runs the tests."""
from __future__ import annotations

import os
import subprocess


class InstallerNeedsItsOwnHome(subprocess.Popen):
    """Refuses to start an installer that would see the home of whoever runs the tests."""

    RUNNER = {name: os.environ.get(name) for name in ("HOME", "USERPROFILE")}

    def __init__(self, args, *rest, env=None, **options):
        words = [args] if isinstance(args, (str, os.PathLike)) else args
        # `git check-attr` names the installers and starts none.
        if words[0] != "git" and any(str(word).endswith(("install.sh", "install.ps1")) for word in words):
            for name, runner in self.RUNNER.items():
                if not (env or {}).get(name) or env[name] == runner:
                    raise AssertionError(f"give this installer its own {name}: {args}")
        super().__init__(args, *rest, env=env, **options)


def own_home(folder):
    """The environment for an installer whose home is `folder`/home."""
    return {**os.environ, "HOME": str(folder / "home"), "USERPROFILE": str(folder / "home")}
