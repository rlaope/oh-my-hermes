"""Explicit, read-only local history during a gateway outage."""

from __future__ import annotations

from pathlib import Path
import secrets
import sqlite3

from omh.tui import profile_sessions as stores

from protocol import history, text


# Exclude external origins even when the current row was saved by a local client.
_LOCAL = "('cli', 'tui', 'desktop', 'local')"


def _local_filter(db):
    columns = stores._columns(db, "sessions")
    clause = f"lower(s.source) IN {_LOCAL} AND " + stores._eligibility(columns)
    if "created_source" in columns:
        clause += f" AND lower(coalesce(nullif(s.created_source, ''), s.source)) IN {_LOCAL}"
    return clause, columns


class LocalHistory:
    """No gateway, task controller, durable app cache or write methods."""

    def __init__(self, environment, profile, cwd):
        if not isinstance(profile, str) or profile not in environment.profiles:
            raise ValueError("Choose a registered Hermes profile.")
        entry = environment.profiles[profile]
        self.details = {
            "profile": profile, "cwd": str(cwd), "offline": True, "capabilities": [],
            "model": entry["model"], "provider": entry["provider"], "omh": entry["omh"],
        }
        self.env = {**environment.env, "HERMES_HOME": entry["home"]}
        self.home = Path(entry["home"])
        self.inventory = stores.Inventory()

    def close(self):
        self.inventory = stores.Inventory()

    def _list(self):
        with stores._store(self.home) as (db, identity):
            clause, columns = _local_filter(db)
            activity = "coalesce(s.last_activity_at,s.started_at)" if "last_activity_at" in columns else "s.started_at"
            records = db.execute(f"""
                SELECT s.id, substr(s.title, 1, 240), s.source, {activity}, s.message_count
                FROM sessions s WHERE {clause}
                ORDER BY 4 DESC, s.id DESC LIMIT 501
                """, stores._NOISE).fetchall()
        result = []
        inventory = stores.Inventory()
        for index, (sid, title, source, updated, count) in enumerate(records[:500]):
            handle = "history-" + secrets.token_hex(16)
            inventory._targets[handle] = (self.details["profile"], self.home, sid, identity)
            result.append({"id": handle, "title": title or f"Conversation {index + 1}", "source": source,
                           "updated": updated, "message_count": count, "resumable": False, "status": "idle"})
        self.inventory = inventory
        return {"sessions": result, "truncated": len(records) > 500}

    def _transcript(self, handle):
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
        return {"history": history(result), "read_only": True, "older": bool(result.get("older"))}

    def read(self, method, params):
        try:
            if method == "session.list":
                return self._list()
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
