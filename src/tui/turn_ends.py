"""How the last turn of each session ended, as this OMH home's TUIs saw it: what a resume reads to go on by itself.

Hermes keeps no cause for an interrupted turn: its `message.complete` says only
`interrupted`, and the placeholder row it stores is hidden from the history a
resume returns. So an interrupt Hermes made itself (a sleep past the turn's
lease) and the person's own Esc look the same from a stored session. The TUI
that saw the turn end knows which it was (`App._arm_auto_continue`), and writes
it here under the session's stored id:

* `TURN_OPEN`: a turn started and its end was not seen (the TUI quit or lost
  the gateway first);
* `TURN_STOPPED`: the person asked for the stop (Esc, `/stop`, a prompt in busy
  mode `interrupt`), written as they ask, so a TUI that quits before the end
  still says so;
* `TURN_INTERRUPTED`: Hermes interrupted a turn this TUI had submitted;
* `TURN_DONE`: anything else (a completed turn, an error, another client's).

Kept in `<omh_home>/tui/turn-ends.json`, the newest `MAX_SESSIONS` sessions.
A file that cannot be read is left as it is. It may hold a stop, so every
session reads as stopped until the file is moved away. A stop never waits for
the file: when it is busy or broken, the stop is kept in a file of its own
(`_own_stops`), with its time and turn in the name. A stop gives way only to a
later stop or the start of a later turn, in the record and beside it. How the
stopped turn ended is no news, and neither is its start told late by another
window: where Hermes names its turns, that is the same turn. Only a start brings
a new turn: any other end that names none is of the turn the record has.
"""

from __future__ import annotations

from pathlib import Path
import secrets
from typing import Any

from ..system.hashutil import sha256_text
from ..system.local_store import locked_json_update, read_json_object_result

TURN_ENDS_SCHEMA = "omh_tui_turn_ends/v1"
TURN_OPEN = "open"
TURN_STOPPED = "stopped"
TURN_INTERRUPTED = "interrupted"
TURN_DONE = "done"
TURN_ENDS = (TURN_OPEN, TURN_STOPPED, TURN_INTERRUPTED, TURN_DONE)
MAX_SESSIONS = 128


def turn_ends_path(omh_home: Path) -> Path:
    return Path(omh_home) / "tui" / "turn-ends.json"


def _own_stops(omh_home: Path, stored_id: str) -> dict[Path, float]:
    """The stops of `stored_id` beside the record, with their times. Only a folder that is missing holds none."""
    prefix = f"stopped-{sha256_text(stored_id)}-at"
    try:
        return {path: float(path.name.removeprefix(prefix).partition("-")[0])
                for path in turn_ends_path(omh_home).parent.iterdir() if path.name.startswith(prefix)}
    except FileNotFoundError:
        return {}


def _entries(record: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The kept entries, oldest first (a list: the JSON writer sorts an object's keys, which would lose the order)."""
    if record is None or record.get("schema_version") != TURN_ENDS_SCHEMA:
        return []
    sessions = record.get("sessions")
    if not isinstance(sessions, list):
        return []
    return [entry for entry in sessions if isinstance(entry, dict) and isinstance(entry.get("id"), str)]


def _entry(record: dict[str, Any] | None, stored_id: str) -> dict[str, Any]:
    return next((entry for entry in reversed(_entries(record)) if entry["id"] == stored_id), {})


def read_turn_end(omh_home: Path, stored_id: str) -> str | None:
    """How `stored_id`'s last turn ended (one of `TURN_ENDS`); None when no TUI of this home wrote it.

    A stop moves from its own file into the record, never back: looked for in that order, it is always found.
    """
    if not stored_id:
        return None
    try:
        if _own_stops(omh_home, stored_id):
            return TURN_STOPPED
    except OSError:  # a folder that cannot be listed may hold one
        return TURN_STOPPED
    record, error = read_json_object_result(turn_ends_path(omh_home))
    if error is not None:
        return TURN_STOPPED
    end = _entry(record, stored_id).get("end")
    return end if end in TURN_ENDS else None


def record_turn_end(omh_home: Path, stored_id: str, end: str, at: float, turn: str = "") -> bool:
    """Write `end` of `turn` (Hermes' id of it, if any) for `stored_id` as its newest entry; whether it was written (an
    unwritable home loses it)."""
    if not stored_id or end not in TURN_ENDS:
        return False
    turn = turn and sha256_text(turn)

    def ends_stop(stopped_at: float, stopped: str) -> bool:
        return stopped_at < at and (end == TURN_STOPPED or end == TURN_OPEN and not (turn and turn in stopped))

    def of(record: dict[str, Any] | None) -> str:
        return turn if turn or end == TURN_OPEN else str(_entry(record, stored_id).get("turn") or "")

    def change(record: dict[str, Any]) -> dict[str, Any]:
        new = _entry(record, stored_id)
        if new.get("end") != TURN_STOPPED or not isinstance(new.get("at"), (int, float)) or ends_stop(new["at"], str(new.get("turn"))):
            new = {"id": stored_id, "end": end, "at": at, "turn": of(record)}
        return {"schema_version": TURN_ENDS_SCHEMA,
                "sessions": [*(entry for entry in _entries(record) if entry["id"] != stored_id), new][-MAX_SESSIONS:]}

    try:
        stops = _own_stops(omh_home, stored_id)
        locked_json_update(turn_ends_path(omh_home), change, timeout_seconds=0.0 if end == TURN_STOPPED else 1.0)
        for stop, stopped_at in stops.items():
            if ends_stop(stopped_at, stop.name):
                stop.unlink(missing_ok=True)
    except OSError:
        if end != TURN_STOPPED:
            return False
        path = turn_ends_path(omh_home)
        stop = f"stopped-{sha256_text(stored_id)}-at{at}-{of(read_json_object_result(path)[0])}-{secrets.token_hex(6)}"
        try:
            path.with_name(stop).touch()
        except OSError:
            return False
    return True
