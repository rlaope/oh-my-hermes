"""Real TUI sessions over a PTY with a replay gateway and a VT reader."""
from __future__ import annotations

import codecs
from contextlib import contextmanager, nullcontext, suppress
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time

from _tui_gateway_replay import client_frames, replay_env
from _vt_screen import VTScreen

REPO = Path(__file__).resolve().parents[1]
MAIN = ("import os; from omh.tui.app import main; "
        "raise SystemExit(main(os.environ, fetch_latest=lambda: '', contain_faults=False))")


class Terminal:
    def __init__(self, master, width, height):
        self.master = master
        self.screen = VTScreen(rows=height, cols=width)
        self.raw = bytearray()
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")

    def mode(self, name):
        return self.screen.cursor_visible and name in self.screen.line(-1)

    def pump(self, seconds=0.12, *, until=None, full_window=False):
        """Shorten a wait only after the requested transition is visible.

        A repaint alone can be unrelated to the input. Silent keys, pending
        prefixes and unchanged screens keep their original observation window.
        DAG checks also retry an empty select until the full deadline.
        """
        if until and until():
            until = None
        start = len(self.raw)
        deadline = time.monotonic() + seconds
        while (remaining := deadline - time.monotonic()) > 0:
            if until and until():
                opened = self.raw.rfind(b"\x1b[?2026h", start)
                closed = self.raw.rfind(b"\x1b[?2026l", start)
                if closed >= opened:
                    remaining = min(remaining, 0.03)
            if not select.select([self.master], [], [], remaining)[0]:
                if full_window:
                    continue
                break
            try:
                chunk = os.read(self.master, 65536)
            except OSError:
                break
            if not chunk:
                break
            self.raw.extend(chunk)
            self.screen.feed(self.decoder.decode(chunk))


def start_session(env, slave, *, submit=True, main=MAIN):
    command = [sys.executable, "-B", "-c", main] if submit else [sys.executable, "-c", main]
    return subprocess.Popen(command, cwd=REPO, env=env, stdin=slave, stdout=slave, stderr=slave,
                            start_new_session=True)


def terminate_group(child, *, allow_missing_on_kill=False):
    with suppress(ProcessLookupError):
        os.killpg(child.pid, signal.SIGTERM)
    try:
        child.wait(timeout=4)
    except subprocess.TimeoutExpired:
        with suppress(ProcessLookupError) if allow_missing_on_kill else nullcontext():
            os.killpg(child.pid, signal.SIGKILL)
        child.wait(timeout=4)


@contextmanager
def terminal_session(env, width, height, *, submit=True, main=MAIN):
    import pty
    import termios

    master, slave = pty.openpty()
    try:
        termios.tcsetwinsize(slave, (height, width))
        terminal = Terminal(master, width, height)
        child = start_session(env, slave, submit=submit, main=main)
        try:
            os.close(slave)
            slave = None
            yield terminal, child
        finally:
            if child.poll() is None:
                terminate_group(child)
            else:
                child.wait(timeout=4)
    finally:
        os.close(master)
        if slave is not None:
            os.close(slave)


class DagSession:
    def __init__(self, test, root, terminal, child):
        self.test = test
        self.root = root
        self.terminal = terminal
        self.child = child

    def text(self) -> str:
        return "\n".join(self.terminal.screen.lines())

    def diagnostic(self) -> str:
        screen = self.text()
        methods = [frame.get("method") for frame in client_frames(self.root)]
        raw = self.terminal.raw.decode("utf-8", "replace")[-3000:]
        return f"SCREEN:\n{screen}\nRPC: {methods!r}\nRAW: {raw}"

    def sent(self, method: str) -> list[dict]:
        return [frame["params"] for frame in client_frames(self.root) if frame.get("method") == method]

    def send(self, data: bytes) -> None:
        os.write(self.terminal.master, data)
        self.terminal.pump(0.25, full_window=True)

    def wait_for(self, found, what: str, seconds: float = 20.0) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.terminal.pump(full_window=True)
            if found():
                return
            if self.child.poll() is not None:
                break
        self.test.fail(f"never saw {what}\n{self.diagnostic()}")


@contextmanager
def dag_terminal(test, home, width, height, *, resume=None):
    root = home.omh.parent
    env = replay_env(root)
    env.update(HOME=str(root), HERMES_HOME=str(home.hermes), OMH_HOME=str(home.omh), HERMES_CWD=str(root))
    if resume is not None:
        env["HERMES_TUI_RESUME"] = resume
    env.update(TERM="xterm-256color", TERM_PROGRAM="Apple_Terminal",
               PYTHONPATH=os.pathsep.join((str(REPO), str(REPO / "tests"))), PYTHONDONTWRITEBYTECODE="1",
               OMH_TUI_UPDATE_CHECK="0", OMH_NO_TUI="0", OMH_TUI_KEYBOARD="legacy")
    with terminal_session(env, width, height) as (terminal, child):
        yield DagSession(test, root, terminal, child)
