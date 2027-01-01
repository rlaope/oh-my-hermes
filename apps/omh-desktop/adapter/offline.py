"""Explicit, read-only local history during a gateway outage."""

from __future__ import annotations

from pathlib import Path
import secrets
import sqlite3
import threading

from omh.tui import profile_sessions as stores

from chat_media import Media
from environment import project_fields
from protocol import history, session_label, text


# Exclude external origins even when the current row was saved by a local client.
_LOCAL = "('cli', 'tui', 'desktop', 'local')"


def _local_filter(db):
    columns = stores._columns(db, "sessions")
    clause = f"lower(s.source) IN {_LOCAL} AND " + stores._eligibility(columns)
    if "created_source" in columns:
        clause += f" AND lower(coalesce(nullif(s.created_source, ''), s.source)) IN {_LOCAL}"
    return clause, columns


def stored_folders(home, ids):
    """Fill older picker replies from just the visible, local session IDs they named."""
    if not ids:
        return {}
    try:
        with stores._store(home) as (db, _):
            clause, columns = _local_filter(db)
            if "cwd" not in columns:
                return {}
            # The native picker returns one page at a time. Bound the query even
            # on older owners that ignore the page limit.
            keys = ids[:500]
            marks = ",".join("?" for _ in keys)
            return dict(db.execute(f"""
                SELECT s.id, s.cwd FROM sessions s
                WHERE s.id IN ({marks}) AND {clause} AND length(s.cwd) <= 4096
                """, (*keys, *stores._NOISE)))
    except (OSError, sqlite3.Error):
        # A missing, linked, busy or incompatible store must not block live history.
        return {}


class LocalHistory:
    """No gateway, task controller, durable app cache or write methods."""

    def __init__(self, environment, profile):
        if not isinstance(profile, str) or profile not in environment.profiles:
            raise ValueError("Choose a registered Hermes profile.")
        entry = environment.profiles[profile]
        self.details = {
            "profile": profile, "cwd": "", "offline": True, "capabilities": [],
            "model": entry["model"], "provider": entry["provider"], "omh": entry["omh"],
        }
        self.env = {**environment.env, "HERMES_HOME": entry["home"]}
        self.home = Path(entry["home"])
        self.media = Media(self.home)
        self._lock = threading.RLock()
        self.inventory = stores.Inventory()

    def close(self):
        with self._lock:
            self.inventory = stores.Inventory()

    def _list(self):
        with stores._store(self.home) as (db, identity):
            clause, columns = _local_filter(db)
            activity = "coalesce(s.last_activity_at,s.started_at)" if "last_activity_at" in columns else "s.started_at"
            directory = "CASE WHEN length(s.cwd) <= 4096 THEN s.cwd END" if "cwd" in columns else "NULL"
            records = db.execute(f"""
                SELECT s.id, substr(s.title, 1, 240), s.source, {activity}, s.message_count, {directory}
                FROM sessions s WHERE {clause}
                ORDER BY 4 DESC, s.id DESC LIMIT 501
                """, stores._NOISE).fetchall()
        with self._lock:
            existing = {target: handle for handle, target in self.inventory._targets.items()}
            result = []
            inventory = stores.Inventory()
            for index, (sid, title, source, updated, count, cwd) in enumerate(records[:500]):
                target = (self.details["profile"], self.home, sid, identity)
                handle = existing.get(target) or ("history-" + secrets.token_hex(16))
                inventory._targets[handle] = target
                result.append({"id": handle, "title": session_label(title) or f"Conversation {index + 1}",
                               "source": source,
                               "updated": updated, "message_count": count, "resumable": False, "status": "idle",
                               **project_fields(self.env, cwd)})
            self.inventory = inventory
        return {"sessions": result, "truncated": len(records) > 500}

    def _transcript(self, handle):
        with self._lock:
            inventory = self.inventory
            target = inventory._targets.get(handle)
        if target is None:
            raise ValueError("Choose a conversation from local history.")
        _, _, sid, identity = target
        with stores._store(self.home) as (db, current):
            clause, _ = _local_filter(db)
            if current != identity or not db.execute(
                f"SELECT 1 FROM sessions s WHERE s.id = ? AND {clause}", (sid, *stores._NOISE)
            ).fetchone():
                raise ValueError("This conversation is no longer available in local history.")
        result = inventory.transcript(self.env, handle)
        if result.get("problem"):
            raise ValueError(result["problem"])
        return {"history": history(result, self.media, handle), "read_only": True, "older": bool(result.get("older"))}

    def _search(self, params):
        from search import search_sessions

        with self._lock:
            by_target = {
                (sid, identity): handle
                for handle, (_, _, sid, identity) in self.inventory._targets.items()
            }
        if not by_target:
            self._list()
            with self._lock:
                by_target = {
                    (sid, identity): handle
                    for handle, (_, _, sid, identity) in self.inventory._targets.items()
                }
        return search_sessions(
            self.home,
            self.env,
            params.get("query"),
            limit=params.get("limit", 30),
            handle_for=lambda sid, identity: by_target.get((sid, identity)),
        )

    def read(self, method, params):
        try:
            if method == "session.list":
                return self._list()
            if method == "session.search":
                return self._search(params)
            if method in ("media.read", "media.video"):
                handle = text(params.get("session_id"), 512)
                with self._lock:
                    known = handle in self.inventory._targets
                if not known:
                    raise ValueError("Choose a conversation from local history.")
                ref = text(params.get("ref"), 4096)
                if method == "media.video":
                    return self.media.read_video(handle, ref)
                return self.media.read(handle, ref)
            if method == "session.transcript":
                return self._transcript(text(params.get("session_id"), 512))
        except FileNotFoundError:
            if method == "session.list":
                return {"sessions": []}
            raise ValueError("This local history is no longer available.") from None
        except (OSError, sqlite3.Error):
            raise ValueError("This profile's local history cannot be opened safely.") from None
        raise ValueError("Local history is read-only. Reconnect to Hermes to continue.")

    handle = read
