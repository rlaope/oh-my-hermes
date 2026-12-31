"""`omh_denial/v1`: one machine-readable account of a refused tool call, added where `pre_tool_call` returns.

Hermes keeps only `action` and `message` of a directive, so the account travels inside the message. It describes
a refusal and never changes one: an `approve` directive, or anything that is not a block, comes back untouched.
"""

from __future__ import annotations

from collections.abc import Mapping
import json
from typing import Any, Final

from .pr_delivery import TURN_ON_COMMAND

SCHEMA_VERSION: Final = "omh_denial/v1"
TAG: Final = f"[{SCHEMA_VERSION}]"
KEY: Final = "omh_denial"
MAX_REASON_CHARS: Final = 200
# Refusals that hold in every session and that no command lifts for the bot: the person's own settings.
_PERSONS_ALONE: Final = (
    "Only the person turns the PR delivery grant on or off",
    "Only the person sets or clears the standing default dag-ulw build owner",
)
_UNATTENDED_ONLY: Final = "[OMH PR delivery] Nobody can answer"


def _object(text: str) -> dict[str, Any] | None:
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _stamped(message: str) -> bool:
    last = message.rpartition("\n")[2]
    return last.startswith(f"{TAG} ") and (_object(last[len(TAG) + 1:]) or {}).get("schema_version") == SCHEMA_VERSION


def _reason(message: str) -> str:
    """The first sentence; the message holds the rest, and no command is repeated here."""
    first = " ".join(message.split()).split(". ", 1)[0].replace(TURN_ON_COMMAND, "the grant command")
    return first[:MAX_REASON_CHARS]


def stamp(directive: dict[str, Any], *, gate: str, session_mode: str) -> dict[str, Any]:
    """The block directive with its account added; anything else, and an already stamped block, as given."""
    if not isinstance(directive, Mapping) or directive.get("action") != "block":
        return directive
    message = str(directive.get("message") or "")
    body = _object(message)
    if (body is not None and KEY in body) or _stamped(message):
        return directive
    mode = "unattended" if session_mode == "unattended" else "attended"  # in doubt, offer no unlock
    text = str((body or {}).get("error") or (body or {}).get("message") or message)
    persons_alone = any(mark in message for mark in _PERSONS_ALONE)
    # The grant governs only unattended sessions, so an attended one is never told to turn it on.
    unlock = TURN_ON_COMMAND if mode == "unattended" and not persons_alone and TURN_ON_COMMAND in message else "none"
    applies_to = "all" if persons_alone else "unattended" if message.startswith(_UNATTENDED_ONLY) else mode
    record = {"schema_version": SCHEMA_VERSION, "gate": str(gate or "unknown"), "applies_to": applies_to,
              "session_mode": mode, "unlock_command": unlock, "reason": _reason(text)}
    try:
        stamped = json.dumps({**body, KEY: record}, ensure_ascii=False, sort_keys=True) if body is not None else (
            f"{message}\n{TAG} {json.dumps(record, ensure_ascii=False, separators=(',', ':'))}")
    except (TypeError, ValueError, RecursionError):
        return directive  # a raise here would reach Hermes as "no directive" and run the refused call
    return {**directive, "message": stamped}


__all__ = ["KEY", "SCHEMA_VERSION", "TAG", "stamp"]
