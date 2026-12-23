"""What a card needs beyond its contract when a person's chat writes it (`main_session: free`).

`head`: the lines above a card that are for OMH, not for the worker: the acknowledgement and a new title.
`already_passes`: the command of a card has to fail on the project as it is, or OMH would confirm work nobody did.
`change`: the person's new wish replaces the card's text and check in whatever state the card is; whoever works on the
old wish is stopped first.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
import re
import shlex
import tempfile
import time
from typing import Any, Final

from . import card_contract, check_command, kanban_lifecycle, runtime_paths
from .tools import evidence_tool

# Hermes ends a tool hook after 30 seconds: 12 to try a check, 5 to wait for a dispatcher tick, and a worker may take 6 to stop.
_SECONDS: Final = 12.0
_TICK: Final = 5.0
_HEAD: Final = re.compile(r"[\s#*]*(reply|title)[*\s]*:[*\s]*(.*?)[*\s]*", re.IGNORECASE)
_CODE_FILE: Final = re.compile(r"[^:]+\.(?:py|[cm]?[jt]sx?|rb|php|go|rs|sh)")
# For the copy: a folder of this machine and nothing else, without anybody's git settings or hooks.
_BARE_GIT: Final = {"GIT_ALLOW_PROTOCOL": "file", "GIT_NO_LAZY_FETCH": "1", "GIT_LFS_SKIP_SMUDGE": "1",
                    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}


def first(text: str, sentences: int) -> str:
    return " ".join(re.split(r"(?<=[.!?。])\s+(?=[^a-z])", text)[:sentences])


def head(body: object) -> tuple[str, str, str]:
    """(the acknowledgement, cut to two sentences; the title; the card without those lines)."""
    found, lines = {"reply": "", "title": ""}, body.splitlines() if isinstance(body, str) else []
    while lines and ((line := _HEAD.fullmatch(lines[0])) or (any(found.values()) and not lines[0].strip())):
        if line:
            found[line[1].lower()] = line[2]
        lines.pop(0)
    return first(found["reply"], 2), found["title"], "\n".join(lines)


def already_passes(body: object, folder: object) -> str:
    """Why the card's checks could not tell finished work from none, or "". One nobody saw fail is taken as passing."""
    place, until = Path(str(folder or "")), time.monotonic() + _SECONDS
    checks = [check["argv"] for check in card_contract.read(body)[1]]
    if not folder or not checks or not place.is_dir():
        return ""
    fails, unknown = False, []
    for argv in checks:
        script = place / argv[0]
        if argv[0][:2] == "./" and not _CODE_FILE.fullmatch(argv[0]) and (script.suffix or not script.is_file()):
            return f"`{argv[0]}` in code marks is a script OMH would run, and there is none; leave the marks off what is no command"
        if check_command.program(argv[0]) in check_command.READERS:
            passed = _passes(argv, place, until)
            if passed:
                return (f"`{shlex.join(argv)}` passes today, before any work. A look at files has to fail now and pass once the work is "
                        "right; what has to be gone, or to stay as it is, belongs in a new test")
            fails = fails or passed is False
        elif _not_there_yet(argv, place):
            fails = True
        else:
            unknown.append(argv)
    if fails or (unknown and _one_fails_in_a_copy(unknown, place, until)):
        return ""
    return (f"`{shlex.join(checks[0])}` passes today, before any work, or nobody could see it fail. Name a command that fails now and passes "
            "once the work is right: a new test by its name, like `pytest tests/test_login.py::test_old_token_is_refused`, or a new file")


def _passes(argv: Sequence[str], where: Path, until: float) -> bool | None:
    run = kanban_lifecycle.run_check(argv, workdir=where, timeout=max(1.0, until - time.monotonic()))
    code, output = run["exit_code"], str(run["output"])
    module = argv[argv.index("-m") + 1] if "-m" in argv[:-1] else ""
    if run["outcome"] != "exited" or (module and output.rstrip().endswith(f"No module named {module}")):
        return None  # too slow, or this machine cannot run it
    return code == 0 and not evidence_tool._no_tests_ran(list(argv), code, output)


def _not_there_yet(argv: Sequence[str], place: Path) -> bool:
    """The check names a script, a test file or a test of the project that the work has yet to write."""
    if script := check_command.project_file(argv):
        return not (place / script).exists()
    for word in argv[1:]:
        path, *names = word.partition("[")[0].split("::")
        if word[:1] != "-" and _CODE_FILE.fullmatch(path):
            if not (place / path).exists():
                return True
            text = (place / path).read_text(encoding="utf-8", errors="replace") if names else ""
            if not all(re.search(rf"\b{re.escape(name)}\b", text) for name in names):
                return True
    return False


def _one_fails_in_a_copy(checks: Sequence[Sequence[str]], place: Path, until: float) -> bool:
    """Run what is left on the last commit, in a copy, since a check may write files."""
    with tempfile.TemporaryDirectory(prefix="omh-card-") as folder:
        copy = Path(folder) / place.name
        made = evidence_tool.run_verification_command(["git", "clone", "--quiet", "--shared", "--", str(place), str(copy)], workdir=place,
                                                      timeout=max(1.0, until - time.monotonic()), settings=_BARE_GIT)
        if made["exit_code"] != 0:
            return False
        for name in (".venv", "node_modules"):
            if (place / name).is_dir() and not (copy / name).exists():
                (copy / name).symlink_to(place / name, target_is_directory=True)
        return any(_passes(argv, copy, until) is False for argv in checks)


def change(home: Path, board: Any, task: str, title: str, body: str) -> str | None:
    """Put the person's new wish on a card and let it run again, or say why not. None for a card another part of OMH
    wrote and closes itself.

    Text and check change first, so a worker that ends in between cannot close the card with the old ones; its run is
    over once Hermes takes the card back."""
    from hermes_cli import kanban_db, kanban_db_connect, kanban_db_dispatch

    with kanban_db_connect.connect_closing(board=board) as conn:
        card = kanban_db.get_task(conn, task)
        if card is None or card.status == "archived":
            return "There is no such open task. File what the person wants as a new one with kanban_create."
        if card.idempotency_key:
            return None
        problem = card_contract.read(body)[0] or already_passes(body, card.workspace_path)
        if not problem.startswith("missing") and not card_contract.enabled(home, card.assignee):
            problem = ""
        if problem or not title:
            return (f"OMH did not change this card: {problem or 'missing a line `Title: ...` above it'}. `body` has to be the whole card as "
                    "it reads now. If the person only answers a worker's question, call kanban_unblock; to drop the task, kanban_block.")
        kanban_db.edit_task(conn, task, title=title, body=body, board=board)
        kanban_lifecycle.unpin_card(omh_home=runtime_paths.plugin_home(), hermes_home=home, board=board, task_id=task)
        until, stopped = time.monotonic() + _TICK, False
        while not stopped:  # a dispatcher tick in between takes the stop for a crash and starts a worker that loses the card as well
            with kanban_db_connect._dispatch_tick_lock(kanban_db.kanban_db_path(board=board)) as alone:
                if stopped := alone or time.monotonic() > until:
                    kanban_db.reclaim_task(conn, task)  # stops a worker; without one it does nothing
            time.sleep(0 if stopped else 0.05)
        again = {"review": kanban_db.reopen_review_task, "blocked": kanban_db.unblock_task, "triage": kanban_db.specify_triage_task,
                 "done": _reopen}.get(kanban_db.get_task(conn, task).status)
        if again:
            again(conn, task)
        # A comment that links a pull request makes Hermes hold the card back for a day, unless it was handed on since.
        if kanban_db_dispatch.check_respawn_guard(conn, task) == "active_pr":
            with kanban_db.write_txn(conn):
                kanban_db._append_event(conn, task, "review_reopened", None)
    return ""


def _reopen(conn: Any, task: str) -> None:
    """`done` back to `ready`, the way Hermes' dashboard does it; Hermes has no call for it."""
    from hermes_cli import kanban_db

    with kanban_db.write_txn(conn):
        conn.execute("UPDATE tasks SET status = 'ready', completed_at = NULL WHERE id = ? AND status = 'done'", (task,))
        kanban_db._append_event(conn, task, "status", {"status": "ready"})  # without it Hermes holds the card back for an hour
    kanban_db.invalidate_descendants_for_parent_reopen(conn, task, author="omh")


def comment(words: str) -> str:
    """What the next worker reads beside the changed card, without a link Hermes would take for an open pull request."""
    return re.sub(r"https?://(?=github\.com/)", "", f"The person changed their wish: {words}\n\nThe card says what counts now. What an "
                  "earlier attempt left and the card no longer asks for has to go.", flags=re.IGNORECASE)
