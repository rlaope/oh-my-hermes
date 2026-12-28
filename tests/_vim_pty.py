"""Real Vim PTY journeys share a disposable gateway profile and VT reader."""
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

from _tui_gateway_replay import Scenario, materialize, recorded_answer, replay_env, spans
from _vt_screen import VTScreen

REPO = Path(__file__).resolve().parents[1]
MAIN = ("import os; from omh.tui.app import main; "
        "raise SystemExit(main(os.environ, fetch_latest=lambda: '', contain_faults=False))")


def vim_profile(root, *, submit=True, clipboard=None):
    answers = [
        ("config.get", {"result": {"config": {"display": {"vim_mode": True}}}}),
        ("config.get", {"result": {"mtime": 100.0}}),
        ("commands.catalog", recorded_answer("session", "commands_catalog")),
        ("session.list", recorded_answer("session", "session_list")),
        ("model.options", recorded_answer("parity", "model_options")),
    ]
    if clipboard is not None:
        answers.extend((
            ("clipboard.paste", {"result": {"attached": True, "path": str(clipboard), "name": clipboard.name}}),
            ("image.detach", {"result": {"detached": True}}),
            ("image.render", {"error": {"code": -32000, "message": "preview unavailable in replay"}}),
        ))
    if submit:
        answers.append(("prompt.submit", {"result": {"accepted": True}}))
    materialize(root, Scenario("session", spans("session", "startup", "create"), answers=tuple(answers)))
    home = root / "profile"
    home.mkdir()
    (home / "config.yaml").write_text("display:\n  vim_mode: true\n", encoding="utf-8")
    env = replay_env(root)
    env.update(HOME=str(root), HERMES_HOME=str(home), OMH_HOME=str(root / "omh"),
               HERMES_CWD=str(root), TERM="xterm-256color", TERM_PROGRAM="Apple_Terminal",
               PYTHONPATH=os.pathsep.join((str(REPO), str(REPO / "tests"))),
               OMH_NO_TUI="0", OMH_TUI_KEYBOARD="legacy")
    if submit:
        env.update(PYTHONDONTWRITEBYTECODE="1", OMH_TUI_UPDATE_CHECK="0")
    return env


class Terminal:
    def __init__(self, master, width, height):
        self.master = master
        self.screen = VTScreen(rows=height, cols=width)
        self.raw = bytearray()
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")

    def mode(self, name):
        return self.screen.cursor_visible and name in self.screen.line(-1)

    def pump(self, seconds=0.12, *, until=None):
        """Shorten a wait only after the requested transition is visible.

        A repaint alone can be unrelated to the input. Silent keys, pending
        prefixes and unchanged screens keep their original observation window.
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
                break
            try:
                chunk = os.read(self.master, 65536)
            except OSError:
                break
            if not chunk:
                break
            self.raw.extend(chunk)
            self.screen.feed(self.decoder.decode(chunk))


def start_session(env, slave, *, submit=True):
    command = [sys.executable, "-B", "-c", MAIN] if submit else [sys.executable, "-c", MAIN]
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
def vim_terminal(root, width, height, *, submit=True):
    import pty
    import termios

    env = vim_profile(root, submit=submit)
    master, slave = pty.openpty()
    try:
        termios.tcsetwinsize(slave, (height, width))
        terminal = Terminal(master, width, height)
        child = start_session(env, slave, submit=submit)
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
