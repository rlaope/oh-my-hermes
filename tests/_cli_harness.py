from __future__ import annotations

from contextlib import contextmanager, nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import sys
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()
from omh.cli import main


@contextmanager
def _redirect_stdin(stream):
    previous = sys.stdin
    sys.stdin = stream
    try:
        yield
    finally:
        sys.stdin = previous


def run_cli(args: list[str], *, output_json: bool = True, stdin_text: str = "", agent="answered") -> tuple[int, str, str]:
    """One command in this process. `omh setup` never reaches the developer's own Hermes: `agent` is what its test message came to, or a stand-in for the call."""
    ask = agent if callable(agent) else lambda *_: {"status": agent, "message": "a scripted answer"}
    asked = patch("omh.commands.setup._ask_agent", ask) if "setup" in args else nullcontext()
    stdout = StringIO()
    stderr = StringIO()
    stdin = StringIO(stdin_text)
    previous_output = os.environ.get("OMH_OUTPUT")
    if output_json:
        os.environ["OMH_OUTPUT"] = "json"
    else:
        os.environ.pop("OMH_OUTPUT", None)
    with asked, _redirect_stdin(stdin), redirect_stdout(stdout), redirect_stderr(stderr):
        try:
            status = main(args)
        finally:
            if previous_output is None:
                os.environ.pop("OMH_OUTPUT", None)
            else:
                os.environ["OMH_OUTPUT"] = previous_output
    return status, stdout.getvalue(), stderr.getvalue()


def turn_omh_on(base: list[str]) -> None:
    """`omh apply --profile` in every bot profile of the home `base` names: setup and update never turn OMH on there."""
    profiles = Path(base[base.index("--hermes-home") + 1]) / "profiles"
    for profile in sorted(profiles.iterdir()) if profiles.is_dir() else ():
        if profile.name != "omh-tui" and ((profile / "SOUL.md").is_file() or (profile / "config.yaml").is_file()):
            status, stdout, stderr = run_cli([*base, "apply", "--profile", profile.name])
            assert status == 0, stdout + stderr
