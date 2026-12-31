"""What a card needs beyond its contract when a person's chat writes it (`main_session: free`)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
import re
import shlex
import tempfile
import time
from typing import Any, Final

from . import card_contract, check_command, kanban_lifecycle, open_goals, outcome_card, runtime_paths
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
    """Why the card's checks could not tell finished work from none, or ""."""
    place, until = Path(str(folder or "")).resolve(), time.monotonic() + _SECONDS
    checks = [check["argv"] for check in card_contract.read(body)[1]]
    if not folder or not checks or not place.is_dir() or card_contract.stays_open(body):  # what is to be kept so may hold today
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
    if (left := until - time.monotonic()) <= 0:
        return None
    run = kanban_lifecycle.run_check(argv, workdir=where, timeout=left)
    code, output = run["exit_code"], str(run["output"])
    module = argv[argv.index("-m") + 1] if "-m" in argv[:-1] else ""
    if run["outcome"] != "exited" or (module and output.rstrip().endswith(f"No module named {module}")):
        return None  # too slow, or this machine cannot run it
    return code == 0 and not evidence_tool._no_tests_ran(list(argv), code, output)


def _not_there_yet(argv: Sequence[str], place: Path) -> bool:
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
    root = next((folder for folder in (place, *place.parents) if (folder / ".git").exists()), place)
    with tempfile.TemporaryDirectory(prefix="omh-card-") as folder:
        copy = Path(folder) / root.name
        made = evidence_tool.run_verification_command(["git", "clone", "--quiet", "--shared", "--", str(root), str(copy)], workdir=root,
                                                      timeout=max(0, until - time.monotonic()), settings=_BARE_GIT)
        inside = copy / place.relative_to(root)
        if made["exit_code"] != 0 or not inside.is_dir():
            return False
        for packages in (at / name for at in {root, place} for name in (".venv", "node_modules")):
            link = copy / packages.relative_to(root)
            if packages.is_dir() and not link.exists():
                link.symlink_to(packages, target_is_directory=True)
        return any(_passes(argv, inside, until) is False for argv in checks)


def resume_triage(conn: Any, task: str, *, person_bound: bool) -> bool:
    """Resume one card on a person's revision or bound answer, never on an automatic sweep."""
    from hermes_cli import kanban_db

    if (specify := getattr(kanban_db, "specify_triage_task", None)) is not None:
        return specify(conn, task)  # stable Hermes
    from hermes_cli.kanban_triage.promote import specify_triage_task

    # Hermes parks repeated questions until a person intervenes. Its own
    # promotion records the recovery and still gates on unfinished parents.
    return specify_triage_task(conn, task, allow_loop_parked=person_bound)


def change(home: Path, board: Any, task: str, title: str, body: str, *, can_return: Callable[[Any], bool],
           can_release: Callable[[Any], bool]) -> str:
    """Put the person's new wish on a card and let it run again, or say why not."""
    from hermes_cli import kanban_db, kanban_db_connect
    from hermes_cli.profiles import current_profile_name, profile_exists

    lock = kanban_db_connect._dispatch_tick_lock  # private: a Hermes without it fails here, before anything changed
    gone = "There is no such open task. File what the person wants as a new one with kanban_create."
    with kanban_db_connect.connect_closing(board=board) as conn:
        card = kanban_db.get_task(conn, task)
        if card is None or card.status == "archived":
            return gone
        missing = "No confirmed return route. Leave this card unchanged and ask whether to start a new task here."
        if not can_return(conn):
            return missing
        if card.idempotency_key:
            return "This card did not change: another part of OMH wrote it and closes it by its own check. Tell the person."
        if (card_contract.is_outcome(conn, task) or "metric" in outcome_card.lines(body)) and (
                outcome_card.state(conn, task).ended or outcome_card.lines(card.body) != outcome_card.lines(body)):
            return ("This card did not change: the person said yes to the metric, target and budget of an Outcome, and one that ended stays "
                    "ended. Stop an open one with kanban_block; propose the new one with kanban_create.")
        if (until := card_contract.goal(conn, task, card.body)) and not card_contract.stays_open(body):
            body = f"Stays open: {until}\n{body}"  # only a stop ends a goal
        elif not until and card_contract.stays_open(body) and card.created_by != current_profile_name() and profile_exists(card.created_by or ""):
            return "This card did not change: another profile filed it, so it cannot become a goal here. File the goal with kanban_create."
        if card_contract.stays_open(body) and not open_goals.loop_ready(home):
            return open_goals.LOOP_REQUIRED
        problem = card_contract.read(body)[0] or already_passes(body, card.workspace_path)
        if not problem.startswith("missing") and not card_contract.enabled(home, card.assignee):
            problem = ""
        if problem or not title:
            return (f"OMH did not change this card: {problem or 'missing a line `Title: ...` above it'}. `body` has to be the whole card as "
                    "it reads now. If the person only answers a worker's question, call kanban_unblock; to drop the task, kanban_block.")
        with kanban_db.write_txn(conn):
            # A slow check can outlive the subscription. The edit event renews activity in this same transaction.
            if not can_return(conn):
                return missing
            current = kanban_db.get_task(conn, task)
            if current is None or current.status == "archived":
                return gone
            # A worker may have blocked again during the check. Older writers can
            # also leave a parked card in ready/review until Hermes reconciles it.
            is_parked = getattr(kanban_db, "is_loop_parked", None)
            person_bound = False
            if is_parked is not None and is_parked(conn, task):
                if current.status != "triage" or card.status != "triage":
                    return "Hermes put this card on hold. Check it with kanban_show before requesting a revision."
                if not can_release(conn):
                    return f"This card is held. Ask the person to send '{task}: <change>' before revising it."
                person_bound = True
            kanban_lifecycle.unpin_card(omh_home=runtime_paths.plugin_home(), hermes_home=home, board=board, task_id=task)
            if not conn.execute("UPDATE tasks SET title = ?, body = ?, last_failure_error = NULL "  # with that error Hermes holds it back
                                "WHERE id = ? AND status != 'archived'", (title, body, task)).rowcount:
                return gone
            kanban_db._append_event(conn, task, "edited", {"fields": ["title", "body"]})
        adopt(conn, task, home)
        kanban_db.notify_task_updated(conn, task, ["title", "body"], board=board)
        until, stopped = time.monotonic() + _TICK, False
        while not stopped:  # a dispatcher tick in between takes the stop for a crash and starts a worker that loses the card as well
            with lock(kanban_db.kanban_db_path(board=board)) as alone:
                if stopped := alone or time.monotonic() > until:
                    kanban_db.reclaim_task(conn, task)  # stops a worker; without one it does nothing
            time.sleep(0 if stopped else 0.05)
        steps = {"blocked": kanban_db.unblock_task, "scheduled": kanban_db.unblock_task, "triage": resume_triage,
                 "review": kanban_db.reopen_review_task, "done": _reopen}
        while step := steps.pop(kanban_db.get_task(conn, task).status, None):  # a reviewer's question goes back to review first
            if step is resume_triage:
                if not step(conn, task, person_bound=person_bound):
                    return "The card was edited but could not leave triage. Check its current status with kanban_show."
            else:
                step(conn, task)
        with kanban_db.write_txn(conn):  # else an earlier link to a pull request holds it back for a day
            kanban_db._append_event(conn, task, "review_reopened", None)
    return ""


def adopt(conn: Any, task: str, home: Path, first: dict[str, Any] | None = None) -> None:
    """A card this chat wrote is a goal from now on, when it says `Stays open:`, and an Outcome with its first number."""
    from hermes_cli import kanban_db

    body = kanban_db.get_task(conn, task).body
    if card_contract.stays_open(body) and not card_contract.goal(conn, task, body):
        with kanban_db.write_txn(conn):
            kanban_db._append_event(conn, task, card_contract.GOAL, {"home": str(home)})
            if first is not None:
                kanban_db._append_event(conn, task, card_contract.OUTCOME, {"run": 0, **first, "ended": "", "tokens": {0: 0}, "done": outcome_card.done_when(body)})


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
