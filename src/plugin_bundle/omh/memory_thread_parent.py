"""Read the parent channel of a Discord thread Hermes auto-created.

Hermes' ``gateway/session_recovery.py`` serializes the whole ``SessionSource``
into ``sessions.origin_json`` in the INSERT that creates the session row. The
Discord adapter in ``plugins/platforms/discord/adapter.py`` sets
``parent_chat_id`` for thread messages and ``auto_thread_created`` when it
opens a thread from a channel message. Only those auto-created threads can
widen their memory scope: ``message.create_thread`` makes a public thread in
the parent channel; a thread opened another way may be private.

Hermes does not pass ``parent_chat_id`` to memory providers at ``initialize``:
``agent/agent_init_params.py`` omits it from ``_GATEWAY_IDENTITY_PARAMS``. This
bounded, read-only lookup recovers that missing anchor without caching it,
writing Hermes state, or reading message text. A WAL store missing either
sidecar gives no parent: even a read-only SQLite open can create those files.
An unusable store gives no parent rather than widening a scope on uncertain
evidence.

Stdlib only; Hermes loads this bundle without the OMH package installed.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3

from .memory_session_lens import SURFACE_OPERATOR_CONSOLE, lens_surface_class, read_session_lens
from .sqlite_readonly import connect_readonly

_SAFE_SESSION_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_DISCORD_SNOWFLAKE = re.compile(r"[1-9][0-9]{16,19}")
_BUSY_TIMEOUT_SECONDS = 0.2
# Peer bots, relays and cron jobs write into the "Bot Chat". Hermes finds it by that title, which can stand on another segment
# of the chat; a rename leaves only the request that made it (`follow_profile_config`, which no other terminal chat has).
_NOT_THE_BOT_CHAT = """ AND NOT EXISTS (
    WITH RECURSIVE kin(id) AS (SELECT ?1 UNION SELECT CASE WHEN s.id = kin.id THEN s.parent_session_id ELSE s.id END
        FROM kin JOIN sessions s ON s.id = kin.id OR s.parent_session_id = kin.id)
    SELECT 1 FROM kin LEFT JOIN sessions s ON s.id = kin.id LEFT JOIN state_meta m ON m.key = 'gateway.local_policy.v1:' || kin.id
    WHERE s.title LIKE 'Bot Chat%' OR json_extract(json_extract(m.value, '$.policy.request_json'), '$.follow_profile_config'))"""


def session_origin(hermes_home: str | Path, session_id: object, only: str = "") -> dict[str, object]:
    """Where a session was opened, as Hermes stored it, its `source` and what created it; empty on doubt."""
    if not isinstance(session_id, str) or not _SAFE_SESSION_ID.fullmatch(session_id):
        return {}
    try:
        path = Path(hermes_home) / "state.db"
        if not path.is_file():
            return {}
        if not all(path.with_name(path.name + suffix).is_file() for suffix in ("-wal", "-shm")):
            # A mode=ro WAL open can create missing sidecars. Do not use
            # immutable=1 on a live store, which would ignore committed WAL rows.
            descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
            try:
                header = os.read(descriptor, 20)
            finally:
                os.close(descriptor)
            if b"\x02" in header[18:20]:
                return {}
        connection = connect_readonly(path, timeout=_BUSY_TIMEOUT_SECONDS)
        try:
            found = connection.execute("SELECT * FROM sessions WHERE id = ?1" + only, (session_id,))
            row = dict(zip((column[0] for column in found.description), found.fetchone() or ()))
        finally:
            connection.close()
        stored = row.get("origin_json")
        origin = {} if stored is None else json.loads(stored) if isinstance(stored, str) else None
    except (sqlite3.Error, OSError, TypeError, ValueError, RecursionError):
        return {}
    return {**origin, "source": row.get("source"), "created_source": row.get("created_source")} if row and isinstance(origin, dict) else {}


def filing_access(omh_home: str | Path, hermes_home: str | Path, session_id: object) -> dict[str, object]:
    """What the turn that files a card may read, as its memory provider published it (`memory_session_lens`): its worker gets that, no more.

    Empty for the Bot Chat and where no provider said it; only the terminal, whose agent Hermes puts away after each turn while its board
    files on, always reads as a console. No other console counts: Hermes relabels a terminal's session `local` after a turn, and the
    desktop's and an editor's too, so what created it tells them apart."""
    origin, lens = session_origin(hermes_home, session_id, _NOT_THE_BOT_CHAT), read_session_lens(omh_home, str(session_id or "")) or {}
    terminal = ((origin.get("created_source") or origin.get("source")) in ("cli", "tui") and origin.get("source") in ("cli", "tui", "local")
                and origin.get("platform") in (None, "local"))
    access = lens_surface_class(lens) if lens else SURFACE_OPERATOR_CONSOLE
    if access == SURFACE_OPERATOR_CONSOLE and not terminal:
        return {}
    return {"surface_class": access, "channel_scope": lens.get("channel_scope"), "hermes_home": os.path.realpath(hermes_home)} if origin else {}


def auto_thread_parent_channel(hermes_home: str | Path, session_id: object) -> str | None:
    """Return an auto-created Discord thread's distinct parent, or None on doubt."""
    return _parent_channel(session_origin(hermes_home, session_id))


def _parent_channel(origin: dict[str, object]) -> str | None:
    if origin.get("platform") != "discord" or origin.get("chat_type") != "thread":
        return None
    if origin.get("auto_thread_created") is not True:
        return None
    parent = origin.get("parent_chat_id")
    if not isinstance(parent, str) or not _DISCORD_SNOWFLAKE.fullmatch(parent):
        return None
    return parent if parent != origin.get("chat_id") else None
