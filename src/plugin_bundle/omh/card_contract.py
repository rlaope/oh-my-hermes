"""What a Kanban card must say before it starts, read from the card's own body.

Off unless the profile that works the card sets ``plugins.entries.omh.settings.card_contract: on``, or
``main_session: free`` without a ``card_contract`` of its own: that chat judges results by their checks.
A card then needs five fields (goal, constraints, done when, evidence, known facts), and "done when"
must hold a command in code marks. This module only reads text; `kanban_lifecycle` runs the command
and refuses the start or the close.
"""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
from typing import Any, Final

from . import check_command, runtime_paths
from .kanban_board_reader import _PROFILE_ID_RE, hermes_root

SETTING: Final = "card_contract"
GOAL: Final = "omh_goal"  # the board event only a person's chat writes; no card inherits it
OUTCOME: Final = "omh_outcome"  # the events of a goal with a number (`outcome_card`)
_FIELDS: Final = {
    "goal": r"goal", "constraints": r"constraints?", "done when": r"done[ _-]when",
    "evidence": r"evidence", "known facts": r"known(?:[ _-]facts)?|facts",
}
_FIELD_NAMES: Final = "|".join(_FIELDS.values())
# A field starts at `Goal:`, `**Goal:**`, `**Goal**` or `## Goal`. Any other heading or bold `**Label:**`
# ends the field above it; a bold When/Then does not, since those lines belong to "done when".
_LABEL: Final = re.compile(
    rf"\s*(?:(?:[-*+]|\d+[.)])\s+)?(?:#{{1,6}}\s+[*_]*(?P<heading>[^:*_]+)[*_]*:?[*_]*"
    rf"|\*\*(?P<known>{_FIELD_NAMES})\*\*\s*:?"
    rf"|\*\*(?!(?:given|when|then|and|but)\b)(?P<bold>[^:*]+)(?::\*\*|\*\*\s*(?::|$))"
    rf"|(?P<plain>{_FIELD_NAMES})\s*:)", re.IGNORECASE)
_STAYS_OPEN: Final = re.compile(r"^[ \t#*]*stays open[ \t*]*:[ \t*]*(.*?)[ \t*]*$", re.IGNORECASE | re.MULTILINE)
_FENCE: Final = re.compile(r"\s*(?:```|~~~)")
_FENCED: Final = re.compile(r"^[ \t]*(`{3,}|~{3,}).*?(?:^[ \t]*\1|\Z)", re.MULTILINE | re.DOTALL)
_CODE: Final = re.compile(r"`([^`\n]+)`")
_CANNOT_FAIL: Final = frozenset({"true", ":", "echo", "printf"})
# What makes a git command answer with its exit code. Any other only prints, and passes whatever the work did.
_GIT_ANSWERS: Final = {"grep": "grep", "diff": "--exit-code --quiet --check", "ls-files": "--error-unmatch", "rev-parse": "--verify",
                       "cat-file": "-e", "merge-base": "--is-ancestor"}
_COMMAND_WORDS: Final = check_command.ONE_WORD | {"test", "run", "check"}
_CHECK_TIMEOUT_SECONDS: Final = 1800
_STEP: Final = re.compile(r"\s*(?:\d+[.)]|step\s+\d+)\s", re.IGNORECASE)
_PLAN: Final = re.compile(r"\W*(?:steps|approach|design|architecture|implementation(?: plan| steps)?)\W*", re.IGNORECASE)
_SHORT_CARD_CHARS: Final = 2000
_DRIVE: Final = re.compile(r"(?<!\S)[A-Za-z]:\\\S+")  # a bare Windows path, whose backslashes a shell would take out


def enabled(hermes_home: str | Path, assignee: object = "") -> bool:
    """The switch of the profile that works the card; the caller's own when no such profile exists."""
    name = str(assignee or "").strip().lower()
    home = Path(hermes_home)
    if _PROFILE_ID_RE.fullmatch(name):
        root = hermes_root(hermes_home)
        named = root if name == "default" else root / "profiles" / name
        home = named if named.is_dir() else home
    value = setting(home, SETTING)
    return setting(home, "main_session") == "free" if value is None else value in {"1", "true", "on", "yes"}


def worker(home: Path, config_text: str | None = None) -> str:
    """Who works the cards this home's chat files: the person's `kanban.default_assignee`, else the profile itself."""
    try:
        text = (home / "config.yaml").read_text(encoding="utf-8") if config_text is None else config_text
        named = str(runtime_paths.config_scalar_text(text, ("kanban", "default_assignee")) or "").strip().lower()
    except (OSError, UnicodeDecodeError, runtime_paths.RuntimeBindingError):
        named = ""
    own = home.name if home.parent.name == "profiles" and home.name != "omh-tui" else "default"  # the terminal's own profile
    return named if _PROFILE_ID_RE.fullmatch(named) else own


def setting(home: Path, name: str) -> str | None:
    try:
        value = runtime_paths.plugin_setting_text((home / "config.yaml").read_text(encoding="utf-8"), name)
    except (OSError, UnicodeDecodeError, runtime_paths.RuntimeBindingError):
        return ""
    return value if value is None else value.strip().lower()


def stays_open(body: object) -> str:
    """What the line `Stays open:` says, or ""."""
    line = _STAYS_OPEN.search(_FENCED.sub("", str(body or "")))
    said = line[1].strip("`. ").lower() if line else ""
    return "" if said in {"no", "none", "n/a", "-"} else said


def is_outcome(conn: sqlite3.Connection, task: str) -> bool:
    """For good, whatever its text says by now."""
    return bool(conn.execute("SELECT 1 FROM task_events WHERE task_id = ? AND kind = ?", (task, OUTCOME)).fetchone())


def goal(conn: sqlite3.Connection, task: str, body: object) -> str:
    """The same for a card that is a goal (`open_goals`): a person's chat wrote it (`GOAL`), and its profile still chooses that."""
    until = stays_open(body) if not is_outcome(conn, task) else "no end"  # OMH ends it
    made = conn.execute("SELECT payload FROM task_events WHERE task_id = ? AND kind = ?", (task, GOAL)).fetchone() if until else None
    return until if made and setting(Path(json.loads(made[0])["home"]), "main_session") == "free" else ""


def opened_by_omh(hermes_home: str | Path, board: str, key: object) -> bool:
    """A card of a recorded Persistent goal or Outcome, which those features judge in their own code.

    The key alone proves nothing, since any caller can write one; the record sits in the home of the chat that asked.
    """
    text = str(key or "")
    outcome = re.fullmatch(r"omh-outcome-([0-9a-f]{16})-\d+(?:-[0-9a-f]{16})?", text)
    if outcome:
        record = f"runtime/persistent/outcomes/{outcome[1]}.json"
    elif text.startswith("omh-persistent-"):
        record = f"omh-persistent/{hashlib.sha256(f'{board}{chr(0)}{text}'.encode()).hexdigest()}.json"
    else:
        return False
    root = hermes_root(hermes_home)
    return any((home / record).is_file() for home in (root, *root.glob("profiles/*")))


def _sections(body: str) -> dict[str, list[tuple[bool, str]]]:
    """Each field's lines, as (inside a code fence, text)."""
    found: dict[str, list[tuple[bool, str]]] = {}
    field, fenced = None, False
    for line in body.splitlines():
        if _FENCE.match(line):
            fenced = not fenced
            continue
        label = None if fenced else _LABEL.match(line)
        if label:
            name = next(value for value in label.groupdict().values() if value).strip()
            field = next((key for key, names in _FIELDS.items() if re.fullmatch(names, name, re.IGNORECASE)), None)
            line = line[label.end():]
        if field:
            found.setdefault(field, []).append((fenced, line))
    return found


def read(body: object) -> tuple[str, list[dict[str, Any]]]:
    """(what is missing in one line, or ""; the checks "done when" names)."""
    found = _sections(str(body or ""))
    missing = [field for field in _FIELDS
               if all(text.strip(" \t*_:-.?").lower() in {"", "tbd", "todo"} for _, text in found.get(field, []))]
    checks: list[dict[str, Any]] = []
    refused = mentioned = prints = ""
    for fenced, text in found.get("done when", []):
        for code in [text] if fenced else _CODE.findall(text):
            code = _DRIVE.sub(lambda path: path[0].replace("\\", "/"), code.strip().removeprefix("$ "))
            try:
                argv = shlex.split(code, comments=fenced)
            except ValueError:
                argv = code.split()
            if argv and _only_prints(argv):
                prints = prints or f"`{code}` passes whatever the work did; name a command that fails until the work is done"
                continue
            if not argv or _cannot_fail(argv) or (len(argv) == 1 and argv[0] not in check_command.ONE_WORD and argv[0][:2] != "./"):
                continue
            if not (fenced or argv[0][:2] == "./" or argv[0] in check_command.TOOLS or shutil.which(argv[0])
                    or any(word[0:1] == "-" or word in _COMMAND_WORDS for word in argv[1:])
                    or (argv[0] in check_command.KNOWN and any("." in word for word in argv[1:]))):
                continue  # a phrase in code marks
            refusal = check_command.judge(argv, card=True)
            if refusal and refusal.never and not fenced:
                mentioned = mentioned or f"OMH cannot run `{code}` ({refusal.reason})"
            elif refusal:
                refused = refused or f"OMH cannot run `{code}` ({refusal.reason}); {_instead(argv)}"
            elif not check_command.installed(argv[0]):
                refused = refused or f"OMH cannot run `{code}` (no program {argv[0]} here); install {argv[0]} or name another check"
            elif all(check["argv"] != argv for check in checks):
                checks.append({"check_id": shlex.join(argv), "tier": "integration", "argv": argv,
                               "timeout_s": _CHECK_TIMEOUT_SECONDS})
    problems = [f"missing {', '.join(missing)}"] if missing else []
    if refused or (mentioned and not checks):
        problems.append(refused or mentioned)
    elif not checks and "done when" not in missing:
        problems.append(prints or "done when names no command that can run here; put one in code marks, like `python3 -m unittest`")
    return "; ".join(problems), checks


def _cannot_fail(argv: list[str]) -> bool:
    """`echo ok`, and a `test` that looks at no file."""
    name = check_command.program(argv[0])
    return name in _CANNOT_FAIL or (name == "test" and not any(re.fullmatch(r"-[a-hprsuwxLOGSN]", word) for word in argv[1:]))


def _only_prints(argv: list[str]) -> bool:
    if check_command.program(argv[0]) != "git" or check_command.judge(argv, card=True):
        return False  # a refused one says so itself
    return not set(_GIT_ANSWERS.get(argv[1], "").split()) & set(argv[1:])


def _instead(argv: list[str]) -> str:
    text = check_command.write_instead(argv)
    return f"put it in a committed script and write `{text}`" if text == check_command.OWN_SCRIPT else f"write `{text}`"


def hint(body: object) -> str:
    """Advice for a card that prescribes the work or runs long; never a refusal."""
    text = str(body or "")
    lines = text.splitlines()
    steps = sum(1 for line in lines if _STEP.match(line) and not _LABEL.match(line) and "when" not in line.lower())
    if steps < 3 and len(text) <= _SHORT_CARD_CHARS and not any(_PLAN.fullmatch(line) for line in lines):
        return ""
    return ("Keep a card to goal, behaviour and completion criteria. The worker chooses the steps, "
            "so leave them out of the next one.")


def annotate_created(tool_name: object, args: object, result: object, hermes_home: object) -> str | None:
    """A created card's result with `hint` under its own key, or None to leave it as it is."""
    if tool_name != "kanban_create" or not isinstance(args, Mapping) or not isinstance(result, str):
        return None
    advice = hint(args.get("body"))
    try:
        if not advice or not enabled(runtime_paths.plugin_home(hermes_home or None, hermes=True), args.get("assignee")):
            return None
        payload = json.loads(result)
    except (ValueError, OSError, RuntimeError):  # RuntimeBindingError included
        return None
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        return None
    return json.dumps({**payload, "omh_card_hint": advice}, ensure_ascii=False)
