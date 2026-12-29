"""Vim profiles and terminal sessions with a disposable gateway."""
from __future__ import annotations

from contextlib import contextmanager
import os

from _tui_gateway_replay import Scenario, materialize, recorded_answer, replay_env, spans
from _tui_pty import MAIN, REPO, terminal_session

# The replay names no skills. Settle the launch card before comparing Vim frames.
VIM_MAIN = "import omh.tui.app as app; app.SKILLS_WAIT_SECONDS = 0; " + MAIN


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


@contextmanager
def vim_terminal(root, width, height, *, submit=True):
    env = vim_profile(root, submit=submit)
    with terminal_session(env, width, height, submit=submit, main=VIM_MAIN) as session:
        yield session
