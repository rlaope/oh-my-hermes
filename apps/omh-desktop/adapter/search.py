"""Read-only full-text search across eligible local sessions in the active Hermes profile."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3

from omh.tui import profile_sessions as stores

from chat_media import scrub, visible_text
from environment import project_fields
from offline import _local_filter
from protocol import _CONTEXT, _NAME_PREFIX, session_label, text

_MAX_QUERY = 200
_MAX_RESULTS = 40
_SNIPPET_LEN = 180


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _clean_searchable(role: str, raw: object) -> str:
    content = raw
    if isinstance(content, str) and content.startswith("["):
        try:
            parsed = json.loads(content)
            if isinstance(parsed, list):
                content = parsed
        except ValueError:
            pass
    if isinstance(content, list):
        content = visible_text(content)
    if not isinstance(content, str):
        return ""
    if role == "user":
        prefix, marker, body = content.rpartition(_CONTEXT)
        if marker and body.rstrip().endswith("</omh-context>"):
            content = prefix
        content = session_label(content)
    return scrub(content)


def _snippet(body: str, query: str) -> str:
    compact = " ".join(body.split())
    if not compact:
        return ""
    pos = compact.casefold().find(query.casefold())
    if pos < 0:
        return compact[:_SNIPPET_LEN] + ("…" if len(compact) > _SNIPPET_LEN else "")
    half = (_SNIPPET_LEN - len(query)) // 2
    start = max(0, pos - max(half, 36))
    end = min(len(compact), start + _SNIPPET_LEN)
    if end - start < _SNIPPET_LEN and start > 0:
        start = max(0, end - _SNIPPET_LEN)
    chunk = compact[start:end]
    return ("…" if start > 0 else "") + chunk + ("…" if end < len(compact) else "")


def search_sessions(
    home: Path,
    env: dict[str, str],
    raw_query: object,
    *,
    limit: int = 30,
    handle_for=None,
) -> dict:
    """Search eligible local sessions' titles and visible user/assistant messages."""
    query = text(raw_query, _MAX_QUERY).strip()
    if len(query) < 2 and query.isascii():
        return {"query": query, "results": [], "truncated": False}
    cap = max(1, min(int(limit) if isinstance(limit, int) else 30, _MAX_RESULTS))
    pattern = f"%{_escape_like(query)}%"
    try:
        with stores._store(home) as (db, identity):
            clause, s_cols = _local_filter(db)
            m_cols = stores._columns(db, "messages")
            if not {"session_id", "role", "content"}.issubset(m_cols):
                return {"query": query, "results": [], "truncated": False}
            activity = (
                "coalesce(s.last_activity_at, s.started_at)"
                if "last_activity_at" in s_cols
                else "s.started_at"
            )
            directory = "CASE WHEN length(s.cwd) <= 4096 THEN s.cwd END" if "cwd" in s_cols else "NULL"
            m_filters = ["m.role IN ('user', 'assistant')", "m.content IS NOT NULL"]
            if "display_kind" in m_cols:
                m_filters.append("coalesce(m.display_kind, '') != 'hidden'")
            if "_compressed_summary" in m_cols:
                m_filters.append("coalesce(m._compressed_summary, 0) = 0")
            if "active" in m_cols:
                m_filters.append("coalesce(m.active, 1) = 1")
            msg_where = " AND ".join(m_filters)
            order_col = "m.id DESC" if "id" in m_cols else "rowid DESC"
            # Scan bounded message matches first, then fill with title matches.
            msg_rows = db.execute(
                f"""
                SELECT s.id, substr(s.title, 1, 240), {activity}, {directory},
                       m.role, substr(m.content, 1, 16384)
                FROM messages m
                JOIN sessions s ON s.id = m.session_id
                WHERE {clause} AND {msg_where} AND m.content LIKE ? ESCAPE '\\'
                ORDER BY 3 DESC, {order_col}
                LIMIT 240
                """,
                (*stores._NOISE, pattern),
            ).fetchall()
            title_rows = db.execute(
                f"""
                SELECT s.id, substr(s.title, 1, 240), {activity}, {directory}
                FROM sessions s
                WHERE {clause} AND s.title LIKE ? ESCAPE '\\'
                ORDER BY 3 DESC, s.id DESC
                LIMIT 80
                """,
                (*stores._NOISE, pattern),
            ).fetchall()
    except FileNotFoundError:
        return {"query": query, "results": [], "truncated": False}
    except (OSError, sqlite3.Error):
        return {"query": query, "results": [], "truncated": False}

    results = []
    seen = set()
    q_fold = query.casefold()
    truncated = False

    def add(sid, raw_title, updated, cwd, role, snippet_text):
        nonlocal truncated
        if sid in seen:
            return
        mapped_id = handle_for(sid, identity) if handle_for else sid
        if not mapped_id:
            return
        if len(results) >= cap:
            truncated = True
            return
        seen.add(sid)
        clean_title = session_label(raw_title or "") or "Conversation"
        results.append({
            "session_id": mapped_id,
            "title": clean_title,
            "role": role,
            "snippet": snippet_text,
            "updated": updated,
            **project_fields(env, cwd),
        })

    for sid, raw_title, updated, cwd, role, raw_content in msg_rows:
        if sid in seen:
            continue
        cleaned = _clean_searchable(role, raw_content)
        if not cleaned or q_fold not in cleaned.casefold():
            continue
        # Ensure we didn't only match the private preferred-name note.
        if _NAME_PREFIX in str(raw_content) and q_fold not in cleaned.casefold():
            continue
        add(sid, raw_title, updated, cwd, role, _snippet(cleaned, query))

    for sid, raw_title, updated, cwd in title_rows:
        clean_title = session_label(raw_title or "")
        if not clean_title or q_fold not in clean_title.casefold():
            continue
        add(sid, clean_title, updated, cwd, "title", _snippet(clean_title, query))

    return {"query": query, "results": results, "truncated": truncated}
