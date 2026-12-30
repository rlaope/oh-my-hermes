"""One explicitly selected read-only SSH reader. No outbound connections at startup."""

from __future__ import annotations

from contextlib import suppress
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import secrets
import shlex
import shutil
import subprocess
import threading
import zlib

from gateway_monitor import GatewayMonitor, MONITOR_READS as LOCAL_READS
from gateway_reader import READ_FIELDS


MONITOR_READS = LOCAL_READS | {"gateway.machine.open"}
_ALIAS = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}")
_FAILED = "Cannot read this machine. Check the trusted SSH host, key and OMH installation."
_LIMIT = 8 * 1024 * 1024
_MODULES = ("attachments", "chat_media", "desktop_runtime", "environment", "prompt_hints",
            "gateway_archive", "gateway_profiles", "gateway_monitor", "gateway_reader")


@lru_cache(maxsize=1)
def _reader_command():
    """Bundle only shipped sources. No alias, request, local paths or user settings enter this program."""
    files = {key: Path(__file__).with_name(key + ".py").read_text(encoding="utf-8") for key in _MODULES}
    packed = zlib.compress(json.dumps(files).encode(), 9)
    # This fixed program runs in the remote OMH interpreter, entirely in memory.
    # Nothing received from SSH is evaluated on this computer.
    program = f"""import sys,types,hashlib,zlib,json
data = sys.stdin.buffer.read({len(packed)})
if hashlib.sha256(data).hexdigest() != "{hashlib.sha256(packed).hexdigest()}":
    sys.exit(1)
for name,source in json.loads(zlib.decompress(data)).items():
    module = sys.modules[name] = types.ModuleType(name)
    exec(compile(source, name + ".py", "exec"), module.__dict__)
sys.modules["gateway_reader"].serve()
"""
    command = ('root="$HOME/.local/share/omh"; py="$root/current/venv/bin/python"; '
               '[ -x "$py" ] || py="$root/venv/bin/python"; [ -x "$py" ] || py=python3; '
               'exec "$py" -IBu -c ' + shlex.quote(program))
    return "sh -c " + shlex.quote(command), packed


def _ssh(alias):
    if not isinstance(alias, str) or not _ALIAS.fullmatch(alias):
        raise ValueError("Enter a host or SSH alias without options, ports or a username.")
    client = shutil.which("ssh")
    if not client:
        raise ValueError("Install OpenSSH to read another machine.")
    options = ("BatchMode=yes", "ConnectTimeout=5", "ConnectionAttempts=1", "StrictHostKeyChecking=yes",
               "UpdateHostKeys=no", "ForwardAgent=no", "ForwardX11=no", "ClearAllForwardings=yes",
               "PermitLocalCommand=no", "RemoteCommand=none", "ControlMaster=no", "ControlPath=none",
               "ServerAliveInterval=5", "ServerAliveCountMax=1", "RequestTTY=no")
    args = [client, "-T", *("-o" + opt for opt in options), "--", alias, _reader_command()[0]]
    # An SSH config may use SendEnv or a proxy helper. Keep local provider
    # credentials and Hermes profile overrides out of that process entirely.
    keys = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_CTYPE", "TMPDIR", "XDG_RUNTIME_DIR",
            "SSH_AUTH_SOCK", "SYSTEMROOT", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "PROGRAMDATA",
            "WINDIR", "TEMP", "TMP", "COMSPEC")
    env = {k: os.environ[k] for k in keys if k in os.environ}
    return subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            env={**env, "SSH_ASKPASS_REQUIRE": "never"})


class _Reader:
    def __init__(self, alias):
        self.token = secrets.token_hex(16)
        self.process = _ssh(alias)
        self.startup = _reader_command()[1]

    def interrupt(self):
        if self.process.poll() is None:
            with suppress(OSError):
                self.process.kill()

    def close(self):
        self.interrupt()
        proc = self.process
        with suppress(OSError, subprocess.TimeoutExpired):
            proc.wait(timeout=2)
        # A stalled exchange may still have buffered input after interruption.
        for pipe in (proc.stdin, proc.stdout):
            if pipe is not None:
                with suppress(OSError, ValueError):
                    pipe.close()

    def read(self, method, params):
        from gateway_projection import project

        fields = READ_FIELDS[method]
        data = {k: params[k] for k in fields if k in params}
        if any(v is not None and not isinstance(v, bool) and not (
                isinstance(v, str) and len(v) <= 128) for v in data.values()):
            raise ValueError("Invalid gateway query.")
        line = self.startup + json.dumps({"method": method, "params": data}).encode() + b"\n"
        self.startup = b""
        reply = queue.Queue(1)

        def exchange():
            try:
                self.process.stdin.write(line)
                self.process.stdin.flush()
                reply.put(self.process.stdout.readline(_LIMIT + 1))
            except (OSError, ValueError):
                reply.put(b"")

        # Bound both writing and reading even if a host stops responding.
        threading.Thread(target=exchange, daemon=True).start()
        try:
            raw = reply.get(timeout=12)
            if len(raw) > _LIMIT or not raw.endswith(b"\n"):
                raise ValueError()
            frame = json.loads(raw)
            if frame == {"error": True}:
                raise LookupError()
            result = frame["result"]
            if not isinstance(result, dict):
                raise ValueError()
            return project(method, result)
        except (queue.Empty, AttributeError, KeyError, TypeError, ValueError, RecursionError):
            self.close()
            raise ValueError(_FAILED) from None


class MachineMonitor:
    """The bridge serializes reads. A lost remote handle must never select the local archive."""

    def __init__(self, environment):
        self.local = GatewayMonitor(environment)
        self.reader = None
        self.stopping = threading.Event()

    def stop(self):
        # The archive worker owns close and wait. On adapter EOF interrupt a
        # stalled exchange before joining that worker, including a racing open.
        self.stopping.set()
        reader = self.reader
        if reader:
            reader.interrupt()

    def close(self):
        reader, self.reader = self.reader, None
        try:
            if reader:
                reader.close()
        finally:
            self.local.read("gateway.close", {})

    def read(self, method, params):
        if method == "gateway.close":
            self.close()
            return {}
        if self.stopping.is_set():
            raise ValueError("The desktop adapter is closing.")
        if method == "gateway.machine.open":
            self.close()
            try:
                self.reader = _Reader(params.get("alias"))
                if self.stopping.is_set():
                    raise ValueError("The desktop adapter is closing.")
                first = self.reader.read("gateway.snapshot", {})
                return {"machine": self.reader.token, "snapshot": first}
            except (OSError, LookupError, ValueError) as error:
                self.close()
                if isinstance(error, ValueError):
                    raise
                raise ValueError(_FAILED) from None
        if "machine" not in params:
            return self.local.read(method, params)
        if method not in READ_FIELDS or not self.reader or params["machine"] != self.reader.token:
            raise ValueError("Reconnect to the selected machine.")
        try:
            return self.reader.read(method, params)
        except LookupError:
            raise ValueError("This item is unavailable on the selected machine.") from None
        except ValueError:
            self.close()
            raise
