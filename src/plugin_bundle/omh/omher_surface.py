"""The one line a turn sent from the omher app gets: `MEDIA:` lines render there.

omher creates its main chat and threads with `session.create` and no `source`,
so Hermes' canonical owner files them under its default `cli` surface and the
agent's system prompt carries the plain-terminal hint ("MEDIA:/path tags are
NOT intercepted here ... deliver a file by stating its absolute path"). omher
does render whole `MEDIA:/absolute/path` lines as images, players and file
cards, so the bot obeyed a hint that is wrong for that window.

The omher bridge names itself on each gateway connection
(`client.capabilities` with `client: {"name": "omher", ...}`); Hermes stamps
every turn submitted over that connection with the label, and plugins read it
through `hermes_cli.plugin_session.turn_client()`. Only such a turn gets the
line, so a CLI, TUI or Desktop turn of the same session, a messaging turn, a
delegated child and a Hermes without `turn_client` get nothing.

Stdlib only and no `omh` import: Hermes loads this directory with its own
interpreter.
"""

from __future__ import annotations

from importlib import import_module

OMHER_CLIENT_NAME = "omher"
MEDIA_LINE = (
    "This chat is the omher desktop app: write MEDIA:/absolute/path on its own line to show an image or file "
    "inline; local paths must be absolute. This replaces the terminal note that MEDIA tags print as text."
)


def omher_turn() -> bool:
    """Whether the running turn came from the omher app (its connection's announced client label)."""
    try:
        turn_client = import_module("hermes_cli.plugin_session").turn_client
    except (ImportError, AttributeError):
        return False  # outside Hermes, or a Hermes older than turn_client: no label to read
    try:
        client = turn_client()
    except (ImportError, AttributeError, LookupError, RuntimeError):
        return False  # a host that cannot answer here; the turn simply gets no omher line
    return isinstance(client, dict) and client.get("name") == OMHER_CLIENT_NAME


def media_instruction(*, parent_session_id: object = None) -> str:
    """`MEDIA_LINE` for the person's own omher turn, else "" (a fork or delegated child names a parent)."""
    if str(parent_session_id or "").strip():
        return ""
    return MEDIA_LINE if omher_turn() else ""
