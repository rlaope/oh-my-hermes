"""Local process boundary for the opt-in opencode and Codex repo skill listings."""

from __future__ import annotations

from io import BufferedReader
import json
import os
import selectors
import time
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
    return _run(project, executable, mode="opencode")


def run_codex_version(project: Path, executable: str) -> tuple[int, BoundedDiagnosticCapture]:
    return _run(project, executable, mode="codex_version")


def run_codex_listing(project: Path, executable: str) -> tuple[int, BoundedDiagnosticCapture]:
    return _run(project, executable, mode="codex_listing")


def _codex_exchange(process: subprocess.Popen[bytes], project: Path, deadline: float) -> bytes:
    """Keep stdin open through both replies. Share one byte and time budget with EOF draining."""
    assert process.stdin is not None and process.stdout is not None
    initialize = {"id": 1, "method": "initialize", "params": {
        "clientInfo": {"name": "omh", "version": "1"},
        "capabilities": {"optOutNotificationMethods": ["remoteControl/status/changed"]},
    }}
    listing = {"id": 2, "method": "skills/list", "params": {"cwds": [str(project)], "forceReload": True}}
    output = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        for messages in ((initialize,), ({"method": "initialized"}, listing)):
            request = b"".join(json.dumps(message).encode() + b"\n" for message in messages)
            # A small fixed request must fit atomically. Never block on an unresponsive reader.
            os.set_blocking(process.stdin.fileno(), False)
            if os.write(process.stdin.fileno(), request) != len(request):
                raise OSError("incomplete Codex request")
            start = len(output)
            while True:
                left = deadline - time.monotonic()
                if left <= 0 or not selector.select(left):
                    raise TimeoutError
                chunk = os.read(process.stdout.fileno(), min(65536, OUTPUT_LIMIT + 1 - len(output)))
                output.extend(chunk)
                if not chunk or len(output) > OUTPUT_LIMIT:
                    return bytes(output)
                if b"\n" in chunk:
                    break
            if output.find(b"\n", start) != len(output) - 1:
                raise OSError("unexpected Codex frame")
    return bytes(output)


def _run(project: Path, executable: str, *, mode: str) -> tuple[int, BoundedDiagnosticCapture]:
    arguments = {
        "opencode": ("debug", "skill"),
        "codex_version": ("--version",),
        "codex_listing": ("app-server", "--listen", "stdio://"),
    }[mode]
    environment = _environment(project / "home")
    if mode != "opencode":
        environment["CODEX_HOME"] = str(project / "home/.codex")
        Path(environment["CODEX_HOME"]).mkdir()
    fence = prepare_diagnostic_analyzer_fence(project, executable, environment)
    command = fence.command((executable, *arguments))
    if command is None or fence.allow_network:
        raise ProbeUnavailable
    process, owner = start_owned_process(
        command,
        cwd=project,
        env=fence.command_environment(environment),
        stdin=subprocess.PIPE if mode == "codex_listing" else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    prefix = b""
    deadline = time.monotonic() + TIMEOUT_SECONDS
    drainer = None
    try:
        if not isinstance(process.stdout, BufferedReader):
            raise OSError("host listing pipe unavailable")
        if mode == "codex_listing":
            prefix = _codex_exchange(process, project, deadline)
            process.stdin.close()
        reader = DiagnosticPipeDrainer(process.stdout, max_bytes=max(0, OUTPUT_LIMIT - len(prefix)), name=mode)
        reader.start()
        drainer = reader
        try:
            status = process.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError from exc
    finally:
        clean = owner.terminate(signal.SIGTERM)
        if process.stdin is not None:
            process.stdin.close()
        if drainer is None and process.stdout is not None:
            process.stdout.close()
        output = drainer.finish(1) if drainer is not None else None
    if not clean or output is None:
        raise OSError("host process cleanup failed")
    return status, BoundedDiagnosticCapture(prefix[:OUTPUT_LIMIT] + output.data, output.truncated or len(prefix) > OUTPUT_LIMIT)
