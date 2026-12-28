from __future__ import annotations

from contextlib import contextmanager, nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
from subprocess import CompletedProcess
import sys
from unittest import TestCase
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


def cli_homes(omh_home: Path | str, hermes_home: Path | str) -> list[str]:
    """Keep both explicit home overrides in their original order."""
    return ["--omh-home", str(omh_home), "--hermes-home", str(hermes_home)]


def fanout_dispatch_args(fanout_id: str, goal_file: str, repository: str, *options: str) -> list[str]:
    return [
        "coding", "fanout", "dispatch", fanout_id,
        "--goal-file", goal_file, "--repo-root", repository, *options,
    ]


def checkout_capture_args(source_path: str, *options: str) -> list[str]:
    return [
        "capture-file", "--package-id", "checkout-qa", "--capture-id", "desktop",
        "--source-path", source_path, *options,
    ]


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


def assert_cli_ok(case: TestCase, result: tuple[int, str, str]) -> str:
    """Check the command status, retaining stderr as the failure diagnostic."""
    status, stdout, stderr = result
    case.assertEqual(status, 0, stderr)
    return stdout


def assert_cli_json(case: TestCase, result: tuple[int, str, str]):
    import json

    return json.loads(assert_cli_ok(case, result))


def assert_cli_clean(case: TestCase, result: tuple[int, str, str], *, expected_status: int = 0) -> str:
    """Check stderr first for commands reporting their outcome on stdout."""
    status, stdout, stderr = result
    case.assertEqual(stderr, "")
    case.assertEqual(status, expected_status)
    return stdout


def assert_cli_clean_json(case: TestCase, result: tuple[int, str, str], *, expected_status: int = 0):
    import json

    return json.loads(assert_cli_clean(case, result, expected_status=expected_status))


def assert_cli_error(case: TestCase, result: tuple[int, str, str], *, expected_status: int | None = None) -> str:
    """Check for a specific error status or any nonzero exit, then return stderr."""
    status, _, stderr = result
    if expected_status is None:
        case.assertNotEqual(status, 0)
    else:
        case.assertEqual(status, expected_status)
    return stderr


def cli_entry(argv: list[str], entry=main, **env: str) -> CompletedProcess[str]:
    """Capture an entry point's real return or argparse exit with its streams."""
    stdout, stderr = StringIO(), StringIO()
    with (
        patch.dict(os.environ, env),
        patch.object(sys, "argv", ["omh", *argv]),
        patch("omh.commands.common._json_pretty_requested", False),
        redirect_stdout(stdout),
        redirect_stderr(stderr),
    ):
        try:
            code = entry()
        except SystemExit as exc:
            if not isinstance(exc.code, int):
                raise
            code = exc.code
    return CompletedProcess(argv, code, stdout.getvalue(), stderr.getvalue())


def turn_omh_on(base: list[str]) -> None:
    """`omh apply --profile` in every bot profile of the home `base` names: setup and update never turn OMH on there."""
    profiles = Path(base[base.index("--hermes-home") + 1]) / "profiles"
    for profile in sorted(profiles.iterdir()) if profiles.is_dir() else ():
        if profile.name != "omh-tui" and ((profile / "SOUL.md").is_file() or (profile / "config.yaml").is_file()):
            status, stdout, stderr = run_cli([*base, "apply", "--profile", profile.name])
            assert status == 0, stdout + stderr
