"""Google's agy as the foreground agent, from `omh --antigravity` or `/antigravity`. Never a Hermes provider."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager, suppress
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from typing import BinaryIO, TYPE_CHECKING

from ..install.generation_hold import hold_running_generation
from ..maintenance.hermes_resume import NOTHING_SAID_LINE
from ..paths import OmhPaths
from .agent_switch import Link, resolve
from .antigravity_accounts import MAIN, claim, has_login, manage, root, verify
from .antigravity_session import PROMPT, AgentError, Frame, NotQueued
from .launch import exit_on_signals
from .terminal import Terminal, terminal_blocker

if TYPE_CHECKING:
    from .agent_sync import Sync

MAX_FRAME = 8 * 1024 * 1024


class Disconnected(AgentError):
    """A transport failure, not a malformed frame or an account error."""


# What agy and its tools need from the terminal: the OS login, a desktop, the network. Not Hermes' environment or
# any provider key; agy signs in with its own.
PASSED_ENV = ("HOME", "USER", "LOGNAME", "SHELL", "PATH", "TERM", "LANG", "LC_ALL", "TMPDIR", "TMP", "TEMP",
              "DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME",
              "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT",
              "USERPROFILE", "APPDATA", "LOCALAPPDATA", "HOMEDRIVE", "HOMEPATH",
              "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy",
              "SSL_CERT_FILE", "SSL_CERT_DIR", "SSH_AUTH_SOCK")


def decode(line: bytes) -> Frame:
    if line.endswith(b"\n") and len(line) <= MAX_FRAME:
        try:
            frame = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):
            pass
        else:
            if isinstance(frame, dict) and frame.get("jsonrpc") == "2.0":
                has_id = type(frame.get("id")) in (int, str)
                if "method" in frame:
                    if (isinstance(frame["method"], str) and (has_id or "id" not in frame)
                            and "result" not in frame and "error" not in frame):
                        return frame
                elif has_id and (("result" in frame) != ("error" in frame)):
                    return frame
    raise AgentError("Invalid or oversized ACP message from agy. Nothing was retried.")


def _inline_bytes(frame: Frame) -> int:
    """Count only base64 belonging to inline media, never arbitrary text, URIs or tool results."""
    from .antigravity_input import INLINE_LIMIT, MAX_ATTACHMENTS
    from .antigravity_media import MEDIA_LIMIT

    params = frame.get('params')
    if frame.get('method') != PROMPT or not isinstance(params, dict):
        return 0
    blocks = params.get('prompt')
    if not isinstance(blocks, list) or not blocks:
        return 0
    if len(blocks) > 1 + MAX_ATTACHMENTS:  # one text block, followed by attachments
        raise NotQueued('Too many attachments. Nothing sent.')
    total = encoded = 0
    for item in blocks[1:]:
        if not isinstance(item, dict) or item.get('type') not in ('image', 'audio'):
            continue
        data, mime = item.get('data'), item.get('mimeType')
        if (not isinstance(data, str) or not data or len(data) % 4 or len(data) > 4 * ((MEDIA_LIMIT + 2) // 3)
                or not isinstance(mime, str) or not mime.startswith(item['type'] + '/')
                or not re.fullmatch(r'[a-zA-Z0-9+/]+={0,2}', data)):
            raise NotQueued('Invalid or oversized inline media. Nothing sent.')
        size = len(data) // 4 * 3 - data.endswith('=') - data.endswith('==')
        total += size
        if size > MEDIA_LIMIT or total > INLINE_LIMIT:
            raise NotQueued('Inline media exceeds the per-item or combined limit. Nothing sent.')
        encoded += len(data)
    return encoded


def check_outbound(frame: Frame) -> None:
    """Validate before admitting a turn and at the pipe. Avoid a second large serialization.

    The editor reserves 256 KiB. Leave half for escaped Sync context and JSON
    framing. Count the first 128 KiB of media against the ordinary frame so
    small prompts keep the same limit and even padded lines stay below 48 MiB.
    """
    from .antigravity_input import ENVELOPE_RESERVE

    inline = _inline_bytes(frame)
    if inline:
        params = frame['params']
        blocks = [dict(item, data='') if n and isinstance(item, dict) and item.get('type') in ('image', 'audio')
                  else item for n, item in enumerate(params['prompt'])]
        frame = dict(frame, params=dict(params, prompt=blocks))
    try:
        size = len(json.dumps(frame, separators=(',', ':'), allow_nan=False)) + inline + 1
    except (TypeError, ValueError, RecursionError):
        raise NotQueued('Invalid ACP prompt. Nothing sent.') from None
    if size > MAX_FRAME + max(0, inline - ENVELOPE_RESERVE // 2):
        raise NotQueued('Message too large for this terminal. It was not sent.')


class Wire:
    """Keep the terminal responsive even if agy stops reading a large paste."""

    def __init__(self, executable: str = "") -> None:
        self.executable = executable
        self.incoming: queue.Queue[Frame | AgentError] = queue.Queue(64)
        self.outgoing: queue.Queue[bytes | None] = queue.Queue(16)
        self._large = threading.BoundedSemaphore(1)
        self.closed = threading.Event()

    def send(self, frame: Frame) -> None:
        check_outbound(frame)
        data = json.dumps(frame, separators=(",", ":"), allow_nan=False).encode() + b"\n"
        large = len(data) > MAX_FRAME
        if large and not self._large.acquire(blocking=False):
            raise NotQueued('Another large prompt is still being written. Nothing retried.')
        try:
            self.outgoing.put_nowait(data)
        except queue.Full:
            if large:
                self._large.release()
            raise NotQueued("Antigravity is not reading requests. Nothing was retried.") from None

    def _deliver(self, item: Frame | AgentError) -> None:
        while not self.closed.is_set():
            try:
                self.incoming.put(item, timeout=0.1)
                return
            except queue.Full:
                continue

    def read(self, stream: BinaryIO) -> None:
        try:
            with stream:
                while not self.closed.is_set():
                    line = stream.readline(MAX_FRAME + 1)
                    if not line:
                        break
                    self._deliver(decode(line))
        except AgentError as error:
            self._deliver(error)
            return
        except OSError:
            pass
        self._deliver(Disconnected("Antigravity disconnected. Check `agy acp --help`. Nothing was retried."))

    def write(self, stream: BinaryIO) -> None:
        try:
            with stream:
                while (data := self.outgoing.get()) is not None:
                    try:
                        stream.write(data)
                        stream.flush()
                    finally:
                        if len(data) > MAX_FRAME:
                            self._large.release()
                        del data
        except OSError:
            self._deliver(Disconnected("Antigravity closed its input. Nothing was retried."))


@contextmanager
def connected(executable: str, cwd: Path | None = None, *, gemini_dir: Path | None = None,
              probe: Path | None = None, hooks: Sync | None = None):
    argv = [executable, "acp", "--process-per-session"]
    if probe is not None:
        # The disposable check must not discover the person's home, desktop bus, workspace or agy settings.
        cwd, gemini_dir = probe, probe / "profile"
        env = {"HOME": str(probe), "TMPDIR": str(probe), "PATH": os.environ.get("PATH", os.defpath),
               "DBUS_SESSION_BUS_ADDRESS": "unix:path=/dev/null"}
        argv += ["--log-file", str(probe / "check.log")]
    else:
        env = {key: os.environ[key] for key in PASSED_ENV if key in os.environ}
    env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
    if hooks is not None:
        from .antigravity_hooks import hooks_ready

        link = hooks.link
        if (not link.hooks or link.account != MAIN or link.extra_dirs or link.cwd != cwd or probe or gemini_dir
                or hooks.visit.actor != 'antigravity' or hooks.current().chat != link.agy or not hooks_ready(link.cwd)):
            raise AgentError('Hook visit not authorized for this chat.')
        env.update(OMH_AGY_HOOKS='1', OMH_AGY_VISIT=hooks.visit.name, OMH_HOME=str(link.paths.omh_home),
                   HERMES_HOME=str(link.paths.hermes_home))
    if gemini_dir is not None:
        env["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"] = "true"
        argv += ["--gemini-dir", str(gemini_dir)]
    wire = Wire(executable)
    process = subprocess.Popen(argv, env=env, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL)
    workers = []
    try:
        for target, stream in ((wire.write, process.stdin), (wire.read, process.stdout)):
            worker = threading.Thread(target=target, args=(stream,), daemon=True)
            worker.start()
            workers.append(worker)
        yield wire
    finally:
        wire.closed.set()
        # A stalled reader must not block teardown. Only the writer closes its stdin handle.
        with suppress(queue.Full):
            wire.outgoing.put_nowait(None)
        for stop in (process.terminate, process.kill):
            try:
                process.wait(timeout=1)
                break
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    stop()
        process.wait(timeout=3)
        for worker in workers:
            worker.join(timeout=0.5)


def _check_storage(executable: str, cancel: Callable[[], bool]) -> str:
    # Never point an unverified process at a named folder, even for sign-out.
    with tempfile.TemporaryDirectory(prefix="omh-agy-probe-") as directory:
        empty = Path(directory).resolve()
        with connected(executable, probe=empty) as wire:
            return verify(wire, empty, cancel)


def visit(terminal: Terminal, link: Link) -> bool:
    """Whether agy opened, once the person has left it. Borrows the terminal: no second raw-mode owner."""
    try:
        return _visits(terminal, link)
    finally:
        # A declined offer or startup error may never reach the branch editor.
        link.side_draft = ''


def _visits(terminal: Terminal, link: Link) -> bool:
    while _visit(terminal, link):
        if not link.next_session and not link.open_new:
            return True
        # Drop the previous visit's process, account lock, MCP grant, sync and context before
        # offering another. An inline visit still returns to the original live Hermes terminal.
        if link.open_new:
            target = Link(link.paths, link.cwd, account=link.account)
        else:
            target = resolve(link.paths, link.cwd, 'agy:' + link.next_session, account=link.account)
        link.open_new = False
        link.next_session = link.context = ''
        link.workflow = ''
        link.returning = False
        link.sync = link.hooks = False
        if link.shell:
            link.hermes = target.hermes
        elif not link.keeps_owner(target):
            link.hermes = None
            link.detached = True
        elif link.pending_pair:
            # Keep the replacement choice, but do not move the saved pair until first use.
            link.agy = target.agy
            continue
        link.pending_pair = ''
        link.agy = target.agy
        link.replaces = link.unlinked = None
    return False


def _visit(terminal: Terminal, link: Link) -> bool:
    from .antigravity_view import account_wait, choose_bridge, interact

    executable = shutil.which("agy")
    if not executable or not os.path.isabs(executable) or (os.name == "nt" and not executable.lower().endswith(".exe")):
        raise AgentError("Install Google's Antigravity CLI (agy) on PATH.")
    named = link.account != MAIN
    if named:
        root()  # refuse unsupported systems before offering a named login
    notice = ""
    try:
        while (choice := choose_bridge(terminal, link, executable, notice)) is not None:
            if link.hooks and not named and choice is True:
                from .agent_sync import ERRORS, Sync

                # Only an already bound pair can grant access before SessionStart.
                grant = Sync(link, 'antigravity')
                try:
                    try:
                        grant.open()
                        grant.current()
                    except ERRORS:
                        raise AgentError('No active paired visit for hooks. Choose Sync without hooks first.') from None
                    with connected(executable, link.cwd, hooks=grant) as wire:
                        interact(terminal, wire, link, True, active_sync=grant)
                    return True
                finally:
                    grant.close()
                    link.hooks = False
            if not named:
                with connected(executable, link.cwd) as wire:
                    interact(terminal, wire, link, choice)
                return True
            with account_wait(terminal, link, "Checking isolated storage") as cancel:
                checked_version = _check_storage(executable, cancel)
            signing_in = choice == "login"
            with claim(link.account, signing_in=signing_in) as gemini:
                if isinstance(choice, bool):
                    with connected(executable, link.cwd, gemini_dir=gemini) as wire:
                        interact(terminal, wire, link, choice, checked_version=checked_version)
                    return True
                # A sign-in change can outlive a failed confirmation. Do not offer old drafts to it.
                link.capabilities.pop(link.scope, None)
                link.side_draft = ''
                for key in list(link.drafts):
                    if key[0] == link.scope:
                        del link.drafts[key]
                action = "Finish Google sign-in in your browser" if signing_in else "Signing out"
                with account_wait(terminal, link, action) as cancel:
                    with connected(executable, gemini.parent, gemini_dir=gemini) as wire:
                        manage(wire, signing_in, cancel, checked_version)
                if has_login(gemini) != signing_in:
                    raise AgentError(f"Could not confirm the login change for {link.account}. No chat opened.")
                notice = "Signed in" if signing_in else "Signed out"
        return False
    except (OSError, subprocess.TimeoutExpired) as error:
        raise AgentError("Lost the terminal or agy process. Check `agy acp --help` and retry.") from error


def run(paths: OmhPaths, resume: str | None, *, other: Path | None = None, account: str = MAIN,
        shell: tuple[str, ...] = ("omh", "--antigravity")) -> int | Link:
    """agy in this terminal, then the exit code; or the link to follow back once the person asked for Hermes."""
    reason = terminal_blocker(sys.stdin, sys.stdout, os.environ)
    if reason:
        print(f"omh: --antigravity needs an interactive terminal: {reason}.", file=sys.stderr)
        return 2
    if not os.path.isabs(shutil.which("agy") or ""):
        print("omh: install Google's Antigravity CLI (agy) on PATH.", file=sys.stderr)
        return 2

    try:
        link = resolve(paths, Path.cwd(), resume, other=other, account=account)
        link.shell = shell
        with exit_on_signals(), hold_running_generation(), Terminal(environ=os.environ) as terminal:
            opened = visit(terminal, link)
    except AgentError as error:
        print(f"omh: {error}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        return 130
    except (OSError, subprocess.TimeoutExpired):
        print("omh: lost the terminal or agy process. Check `agy acp --help` and retry.", file=sys.stderr)
        return 1
    if opened and (link.hermes or link.agy):
        print(f"Resume: {link.way_back}")
    elif opened and not link.returning:
        print(NOTHING_SAID_LINE)
    return link if link.returning else 0
