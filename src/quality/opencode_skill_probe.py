"""Local process boundary for the opt-in opencode repo skill listing."""

from __future__ import annotations

from io import BufferedReader
import os
from pathlib import Path
import signal
import subprocess

from ..coding.fanout_confinement import prepare_diagnostic_analyzer_fence
from ..coding.local_diagnostic_capture import BoundedDiagnosticCapture, DiagnosticPipeDrainer
from ..coding.local_diagnostic_process_owner import start_owned_process

OUTPUT_LIMIT = 2 * 1024 * 1024
TIMEOUT_SECONDS = 30.0


class ProbeUnavailable(OSError):
    """No process may run without the write and network fence."""


def _environment(home: Path) -> dict[str, str]:
    """Build a fresh environment without provider, proxy, Git or host configuration."""
    temp = home / "tmp"
    temp.mkdir(parents=True)
    return {
        "PATH": os.defpath,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "TMPDIR": str(temp),
        "TEMP": str(temp),
        "TMP": str(temp),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_DATA_HOME": str(home / ".local/share"),
        "XDG_STATE_HOME": str(home / ".local/state"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "OPENCODE_DISABLE_AUTOUPDATE": "1",
        "OPENCODE_DISABLE_DEFAULT_PLUGINS": "1",
        "OPENCODE_DISABLE_MODELS_FETCH": "1",
        "GIT_CONFIG_NOSYSTEM": "1",
    }


def run_listing(project: Path, executable: str) -> tuple[int, BoundedDiagnosticCapture]:
    """Run only the fixed listing in a disposable project, with no unconfined fallback."""
    environment = _environment(project / "home")
    fence = prepare_diagnostic_analyzer_fence(project, executable, environment)
    command = fence.command((executable, "debug", "skill"))
    if command is None or fence.allow_network:
        raise ProbeUnavailable
    process, owner = start_owned_process(
        command,
        cwd=project,
        env=fence.command_environment(environment),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    drainer = None
    try:
        if not isinstance(process.stdout, BufferedReader):
            raise OSError("opencode listing pipe unavailable")
        reader = DiagnosticPipeDrainer(process.stdout, max_bytes=OUTPUT_LIMIT, name="opencode-skill-list")
        reader.start()
        drainer = reader
        try:
            status = process.wait(timeout=TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError from exc
    finally:
        clean = owner.terminate(signal.SIGTERM)
        output = drainer.finish(1) if drainer is not None else None
    if not clean or output is None:
        raise OSError("opencode process cleanup failed")
    return status, output
