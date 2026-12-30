"""Read-only, profile-scoped messenger history. Never attach to a chat or mark it read."""

from __future__ import annotations

from collections import OrderedDict
from hashlib import blake2s
from heapq import merge
import json
import math
from pathlib import Path
import re
import sqlite3
import stat
from threading import RLock

from omh.tui import profile_sessions as stores
from omh.tui.stock_session_projection import project_stock_row

from chat_media import scrub
from prompt_hints import split_reply


# Hermes core and known bundled messaging adapters. Never infer an external
# conversation just because a local session happens to contain a chat ID.
_PLATFORMS = (
    "slack", "discord", "telegram", "whatsapp", "whatsapp_cloud", "signal", "matrix",
    "mattermost", "email", "sms", "bluebubbles", "google_chat", "irc", "line", "teams",
    "simplex", "feishu", "dingtalk", "wecom", "wechat", "qqbot", "imessage", "zulip",
)
_SESSIONS = 2500
_THREADS = 1500
_PAGE = 80
_MAX_TEXT = 16384
_MAX_PAGE_TEXT = 240000
_ERROR = "This conversation is unavailable. Refresh the gateway view."


def _key(*parts):
    return blake2s(json.dumps(parts, ensure_ascii=True).encode(), digest_size=16).hexdigest()


def _value(value):
    if isinstance(value, str):
        return value.strip()
    return str(value) if type(value) is int else ""


def _label(value, size=120):
    return " ".join(_value(value).split())[:size]


def _platform_ids(platform, origin):
    """Copy complete messenger IDs only. Internal session and route keys are unrelated."""
    chat = _value(origin.get("chat_id"))
    thread = _value(origin.get("thread_id"))
    if platform == "slack":
        chat_pattern, thread_pattern = r"[CDG][A-Z0-9]{2,30}", r"[0-9]{10,12}\.[0-9]{6}"
    elif platform == "discord":
        chat_pattern = thread_pattern = r"[1-9][0-9]{0,19}"
        if not thread and origin.get("chat_type") == "thread":
            thread = chat  # Discord threads are channels.
    elif platform == "telegram":
        chat_pattern, thread_pattern = r"-?[1-9][0-9]{0,19}|@[A-Za-z][A-Za-z0-9_]{3,31}", r"[1-9][0-9]{0,15}"
    else:
        chat_pattern = thread_pattern = r"(?!.*://)[A-Za-z0-9!@#$%&*+._:~=/\-]{1,256}"
    return {"chat_id": chat if re.fullmatch(chat_pattern, chat) else "",
            "thread_id": thread if re.fullmatch(thread_pattern, thread) else ""}


def _obj(raw):
    try:
        value = json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _link(platform, origin, last_message):
    """Build only fixed HTTPS destinations from platform identifiers, never stored URLs."""
    chat = _value(origin.get("chat_id"))
    kind = _value(origin.get("chat_type"))
    thread = _value(origin.get("thread_id"))
    scope = _value(origin.get("scope_id") or origin.get("guild_id") or origin.get("team_id"))
    message = _value(last_message or origin.get("message_id"))
    if platform == "slack" and re.fullmatch(r"[CDG][A-Z0-9]{2,30}", chat):
        if re.fullmatch(r"T[A-Z0-9]{2,30}", scope):
            base = f"https://app.slack.com/client/{scope}/{chat}"
            if re.fullmatch(r"[0-9]{10,12}\.[0-9]{6}", thread):
                return f"{base}/thread/{chat}-{thread}", "thread"
            if re.fullmatch(r"[0-9]{10,12}\.[0-9]{6}", message):
                return f"{base}/{message}", "message"
            return base, "channel"
    if platform == "discord":
        guild = "@me" if kind == "dm" and not scope else scope
        channel = thread or chat
        if ((guild == "@me" or re.fullmatch(r"[1-9][0-9]{0,19}", guild))
                and re.fullmatch(r"[1-9][0-9]{0,19}", channel)):
            base = f"https://discord.com/channels/{guild}/{channel}"
            # An auto-created thread's triggering message belongs to the *parent*.
            if thread or kind == "thread":
                return base, "thread"
            if re.fullmatch(r"[1-9][0-9]{0,19}", message):
                return f"{base}/{message}", "message"
            return base, "channel"
    if platform == "telegram" and kind != "dm":
        if re.fullmatch(r"-100[1-9][0-9]{0,15}", chat):
            base = f"https://t.me/c/{chat[4:]}"
        elif re.fullmatch(r"@[A-Za-z][A-Za-z0-9_]{3,31}", chat):
            base = f"https://t.me/{chat[1:]}"
        else:
            return "", ""
        if re.fullmatch(r"[1-9][0-9]{0,15}", message):
            return f"{base}/{message}", "message"
        if re.fullmatch(r"[1-9][0-9]{0,15}", thread):
            return f"{base}/{thread}", "thread"
        if chat.startswith("@"):
            return base, "channel"
    return "", ""


def _stamp(home):
    """A heartbeat may update the WAL. A reader can update SHM, so ignore its mtime."""
    if home.is_symlink():
        raise OSError("Linked profile")
    stamp = []
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            info = (home / ("state.db" + suffix)).lstat()
        except FileNotFoundError:
            if not suffix:
                return None
            stamp.append(None)
            continue
        if not stat.S_ISREG(info.st_mode):
            raise OSError("Linked store")
        stamp.append((info.st_dev, info.st_ino, info.st_size, 0 if suffix == "-shm" else info.st_mtime_ns))
    return tuple(stamp)


def _routes(db):
    """Read an older store's routes at most once, and only if origin data is missing."""
    columns = stores._columns(db, "gateway_routing")
    if not {"session_key", "entry_json"} <= columns:
        return {}
    order = "ORDER BY updated_at DESC" if "updated_at" in columns else ""
    routes = {}
    for key, raw in db.execute(f"""
        SELECT session_key, substr(entry_json,1,32768) FROM gateway_routing {order} LIMIT ?
    """, (_SESSIONS,)):
        entry = _obj(raw)
        sid, origin = entry.get("session_id"), entry.get("origin")
        if isinstance(sid, str) and isinstance(origin, dict):
            routes.setdefault(sid, (key, origin))
    return routes


def _visible_session(columns):
    # An SSH host may predate the shared helper. Keep its archive queries as
    # restrictive as current OMH, both when indexing and when reopening a thread.
    visible = getattr(stores, "visible_session", None)
    if visible is not None:
        return visible(columns)
    clause = "".join(f" AND COALESCE(s.{flag}, 0) = 0" for flag in ("hidden", "archived") if flag in columns)
    if "model_config" in columns:
        clause += (" AND json_extract(CASE WHEN json_valid(s.model_config) THEN s.model_config ELSE '{}' END, "
                   "'$._delegate_from') IS NULL")
    return clause


def _sessions(db, profile, ids=None):
    columns = stores._columns(db, "sessions")
    fields = ["s.id", "s.source"]
    for name, size in (("session_key", 2048), ("origin_json", 16384), ("title", 256),
                       ("display_name", 128), ("model", 192), ("chat_id", 257),
                       ("chat_type", 32), ("thread_id", 257), ("created_source", 64)):
        fields.append(f"substr(s.{name},1,{size}) AS {name}" if name in columns else f"NULL AS {name}")
    sources = (*_PLATFORMS, "gateway")
    where = f"s.source IN ({','.join('?' for _ in sources)})"
    params = list(sources)
    if "created_source" in columns:
        # A local resume changes source. The original messenger still owns the conversation.
        where = (f"({where} OR (s.source IN ('local','cli','desktop','tui') AND "
                 f"s.created_source IN ({','.join('?' for _ in sources)})))")
        params.extend(sources)
    where += _visible_session(columns)
    if ids:
        where += f" AND s.id IN ({','.join('?' for _ in ids)})"
        params.extend(ids)
    order = next((f"s.{n}" for n in ("last_activity_at", "started_at") if n in columns), "s.id")
    sql = f"SELECT {','.join(fields)} FROM sessions s WHERE {where} ORDER BY {order} DESC, s.id DESC LIMIT ?"
    routes = None
    for row in db.execute(sql, (*params, _SESSIONS + 1)):
        origin = _obj(row["origin_json"])
        if not origin.get("chat_id") and not row["chat_id"]:
            if routes is None:
                routes = _routes(db)
            route_key, saved = routes.get(row["id"], (None, {}))
            if not row["session_key"] or row["session_key"] == route_key:
                origin = {**saved, **origin}
        platform = row["created_source"] or row["source"]
        if platform == "gateway":
            platform = origin.get("platform")
        if (platform not in _PLATFORMS or row["source"] not in (platform, "gateway", "local", "cli", "desktop", "tui")
                or origin.get("platform") not in (None, "", platform)):
            continue
        for name in ("chat_id", "chat_type", "thread_id"):
            if not origin.get(name) and row[name]:
                origin[name] = row[name]
        if platform == "discord" and origin.get("chat_type") != "dm" and not origin.get("thread_id"):
            origin["thread_id"] = origin.get("prospective_thread_id")
        chat = _value(origin.get("chat_id"))
        thread = _value(origin.get("thread_id"))
        scope = _value(origin.get("scope_id") or origin.get("guild_id") or origin.get("team_id"))
        # Discord thread IDs are channel IDs. Older entries may store the parent as chat_id.
        channel_id = thread if thread and platform == "discord" else chat
        # Hermes can isolate participants even inside a thread. Preserve that
        # identity across resets, and keep unkeyed legacy sessions separate.
        identity = row["session_key"]
        if not identity or len(identity) >= 2048:
            identity = ("session", row["id"])
        route = (scope, channel_id, thread, identity)
        yield _key(profile, platform, route), platform, row, origin


def _messages(db, columns, ids, before=None, limit=32):
    """Seek the newest visible candidates using Hermes' (session_id,timestamp) index."""
    if 1 < len(ids) <= 32:
        # A single IN query can sort entire transcripts before applying LIMIT.
        # Merge the indexed streams for short continuation chains instead.
        return merge(*(_messages(db, columns, (sid,), before, limit) for sid in ids),
                     key=lambda row: (row["timestamp"], row["id"]), reverse=True)
    where = [f"session_id IN ({','.join('?' for _ in ids)})", "role IN ('user','assistant')",
             "content IS NOT NULL", "content != ''", "timestamp IS NOT NULL"]
    args = list(ids)
    if before is not None:
        where.append("(timestamp,id) < (?,?)")
        args.extend(before)
    if "active" in columns:
        where.append("(active=1 OR compacted=1)" if "compacted" in columns else "active=1")
    for name, clause in (
        ("display_kind", "coalesce(display_kind,'') IN ('','steer','message','text','skill_invocation')"),
        ("_compressed_summary", "coalesce(_compressed_summary,0)=0"),
        ("tool_calls", "(tool_calls IS NULL OR tool_calls IN ('','[]','null'))"),
        ("tool_call_id", "coalesce(tool_call_id,'')=''"),
        ("tool_name", "coalesce(tool_name,'')=''"),
        ("display_metadata", "length(coalesce(display_metadata,'')) <= 16384"),
        ("display_metadata", """coalesce(json_extract(
            CASE WHEN json_valid(display_metadata) THEN display_metadata END, '$.model_only'), 0) = 0"""),
    ):
        if name in columns:
            where.append(clause)
    # substr(TEXT) stops at the NUL in Hermes' \0json: multimodal encoding.
    fields = ["id", "timestamp", "role", "substr(cast(content AS blob),1,65537) AS body"]
    for name in ("display_kind", "display_metadata", "platform_message_id", "message_uid"):
        fields.append(f"substr({name},1,16384) AS {name}" if name in columns else f"NULL AS {name}")
    return db.execute(f"""
        SELECT {','.join(fields)} FROM messages WHERE {' AND '.join(where)}
        ORDER BY timestamp DESC, id DESC LIMIT ?
    """, (*args, limit))


def _project(row):
    at = row["timestamp"]
    if not isinstance(at, (int, float)) or not math.isfinite(at) or at < 0:
        return None
    metadata = _obj(row["display_metadata"])
    if metadata.get("compaction_inflight_task_restatement"):
        return None
    body = (row["body"] or b"").decode("utf-8", "replace")
    projected = project_stock_row(row["id"], row["role"], body, row["display_kind"], metadata)
    if not projected:
        return None
    text = projected.text
    if projected.role == "assistant":
        text = split_reply(text)[0]
    else:
        if text.startswith("[Thread context — prior messages in this thread"):
            text = text.partition("\n[End of thread context]")[2]
        text = text.partition("<omh-context>\n[System note: automated OMH context,")[0]
    text = scrub(text).strip()
    if not text:
        return None
    if len(text) > _MAX_TEXT:
        text = text[:_MAX_TEXT] + "…"
    return text, _label(metadata.get("sender_name") or metadata.get("author"), 80)


def _index(home, profile):
    threads, targets = {}, {}
    with stores._store(home) as (db, identity):
        db.row_factory = sqlite3.Row
        columns = stores._columns(db, "messages")
        truncated = False
        for n, (key, platform, session, origin) in enumerate(_sessions(db, profile)):
            if n == _SESSIONS:
                truncated = True
                break
            sid = session["id"]
            for message in _messages(db, columns, (sid,)):
                projected = _project(message)
                if projected:
                    break
            else:
                continue
            targets.setdefault(key, []).append(sid)
            if key in threads and message["timestamp"] <= threads[key]["updated"]:
                continue
            channel = _label(origin.get("chat_name") or session["display_name"])
            title = _label(session["title"] or origin.get("auto_thread_initial_name") or channel)
            url, link_kind = _link(platform, origin, message["platform_message_id"])
            threads[key] = {
                "id": key, "profile": profile, "platform": platform,
                **_platform_ids(platform, origin),
                "kind": _label(origin.get("chat_type"), 32) or "chat", "channel": channel,
                "thread": bool(origin.get("thread_id") or origin.get("chat_type") == "thread"),
                "title": title or _label(projected[0], 80), "preview": _label(projected[0], 220),
                "updated": message["timestamp"], "model": _label(session["model"], 192),
                "url": url, "link_kind": link_kind,
            }
    for key, entry in threads.items():
        entry["count"] = len(targets[key])  # Session segments. Hermes message_count includes tool calls.
    return identity, threads, targets, truncated


class GatewayArchive:
    """Only thin previews are cached. All transcript reads revalidate their profile and origin."""

    def __init__(self, homes: dict[str, Path]):
        self._homes = {name: Path(home) for name, home in homes.items()}
        self._lock = RLock()
        self._cache = {}
        self._targets = {}
        self._cursors = OrderedDict()

    def snapshot(self):
        with self._lock:
            threads = []
            self._targets = {}
            issues, truncated = 0, False
            for profile, home in self._homes.items():
                try:
                    stamp = _stamp(home)
                    if stamp is None:
                        self._cache.pop(profile, None)
                        continue
                    if self._cache.get(profile, (None,))[0] != stamp:
                        self._cache[profile] = (stamp, _index(home, profile))
                    identity, entries, targets, cut = self._cache[profile][1]
                except (OSError, sqlite3.Error, ValueError, OverflowError):
                    self._cache.pop(profile, None)
                    issues += 1
                    continue
                truncated |= cut
                for key, thread in entries.items():
                    self._targets[key] = (profile, identity, targets[key], thread["url"])
                    threads.append(thread.copy())
            threads.sort(key=lambda t: (-t["updated"], t["id"]))
            return {"threads": threads[:_THREADS], "issues": issues, "truncated": truncated or len(threads) > _THREADS}

    def history(self, id, before=None):
        with self._lock:
            target = self._targets.get(id) if isinstance(id, str) else None
            if not target:
                raise ValueError(_ERROR)
            profile, original, ids, url = target
            start, recent = None, ()
            if before is not None:
                cursor = self._cursors.get((id, before)) if isinstance(before, str) else None
                if cursor is None:
                    raise ValueError("This page expired. Reopen the conversation.")
                start, recent = cursor
            try:
                with stores._store(self._homes[profile]) as (db, identity):
                    db.row_factory = sqlite3.Row
                    if original != identity:
                        raise ValueError(_ERROR)
                    current = [s["id"] for key, _, s, _ in _sessions(db, profile, ids) if key == id]
                    if set(ids) != set(current):
                        raise ValueError(_ERROR)
                    return self._page(db, id, current, start, recent, profile, url)
            except (OSError, sqlite3.Error, OverflowError) as exc:
                raise ValueError(_ERROR) from exc

    def _page(self, db, key, ids, start, recent, profile, url):
        messages, seen = [], set(recent)
        size, cursor, previous = 0, None, None
        rows = _messages(db, stores._columns(db, "messages"), ids, start, _PAGE * 4 + 1)
        for i, row in enumerate(rows):
            if len(messages) >= _PAGE or i == _PAGE * 4 or size >= _MAX_PAGE_TEXT:
                cursor = _key(key, previous)
                self._cursors[(key, cursor)] = (previous, tuple(m["id"] for m in messages))
                if len(self._cursors) > 512:
                    self._cursors.popitem(last=False)
                break
            previous = (row["timestamp"], row["id"])
            projected = _project(row)
            if not projected:
                continue
            message_id = _key(key, row["role"], row["platform_message_id"] or row["message_uid"] or row["id"])
            if message_id in seen:
                continue
            seen.add(message_id)
            text, author = projected
            size += len(text)
            messages.append({"id": message_id, "role": row["role"], "text": text, "at": row["timestamp"],
                             "author": profile if row["role"] == "assistant" else author or "User"})
        return {"messages": messages[::-1], "before": cursor, "url": url}
